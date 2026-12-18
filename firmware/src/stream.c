/*
 * TX and RX sample streaming. See stream.h for the signal paths.
 *
 * Ring bookkeeping uses free-running block counters; block index = counter % ring size. Each counter has one
 * writer (the main loop or one DMA interrupt), so no locks are needed.
 *
 * TX ring:  played <= dma_q <= filled <= fill_q <= played + TX_BLOCKS
 *   fill_q  OUT transfers queued (main)        filled  OUT transfers completed (main)
 *   dma_q   blocks handed to the DMA (ISR)     played  blocks the DAC finished (ISR)
 * RX ring:  released <= send_q <= captured <= dma_q <= released + RX_BLOCKS
 *   dma_q   blocks handed to the DMA (ISR)     captured blocks the DCMI finished (ISR)
 *   send_q  IN transfers queued (main)         released blocks free again (main)
 *
 * DAC latch timing. TIM15 runs in PWM mode 2: DAC_CLK is low for CNT < CCR1 and rises at CNT = CCR1 ("phase").
 * The DMA request is the update event (CNT = 0), so a byte written L ns after the update is latched by the
 * next period's rising edge as long as  phase*t + 1.5 ns < L < T + phase*t - 2 ns  (MS9708 = AD9708: setup 2 ns,
 * hold 1.5 ns; t = 1 / 240 MHz). With phase = 2 at 10 MSPS that window is 10..106 ns, wide enough for any
 * DMA latency under bus load. The automatic phase centres the window on an assumed 50 ns latency; measure it
 * with the SQUARE pattern and set it with OVLC_REQ_SET_DAC_PHASE if needed (firmware/README.md).
 */
#include "stream.h"

#include <string.h>

#include "board.h"
#include "irq.h"
#include "log.h"
#include "protocol.h"
#include "sense.h"
#include "system.h"

#define TXB OVLC_TX_BLOCK_BYTES
#define TXN OVLC_TX_BLOCKS
#define RXB OVLC_RX_BLOCK_BYTES
#define RXN OVLC_RX_BLOCKS
#define TX_PREFILL   4u      /* blocks queued before the DAC starts (6.5 ms at 10 MSPS) */
#define DAC_WAKE_MS  10u     /* MS9708 wake-up from SLEEP, generous */

#define AXI_BUF __attribute__((aligned(32), section(".axisram_bss")))
static uint8_t s_tx_ring[TXN][TXB] AXI_BUF;
static uint8_t s_tx_idle[TXB] AXI_BUF;
static uint8_t s_tx_pattern[TXB] AXI_BUF;
static uint8_t s_rx_ring[RXN][RXB] AXI_BUF;
static uint8_t s_rx_trash[RXB] AXI_BUF;

volatile tx_stats_t g_tx_stats;
volatile rx_stats_t g_rx_stats;

static uint32_t s_div = 24u, s_div_min = 12u, s_div_max = 48u;

typedef enum { TX_OFF = 0, TX_WAKING, TX_ARMED, TX_RUNNING } tx_state_t;

static struct {
    volatile tx_state_t state;
    uint8_t source;
    uint8_t idle_code;
    uint32_t phase;              /* 0 = automatic */
    uint32_t wake_until;
    volatile uint32_t fill_q, filled, dma_q, played;
    volatile int8_t slot_blk[2]; /* ring index, or -1 for the idle / pattern block */
    bool out_busy;
    bool short_seen;
} tx = { .idle_code = 128u };

static struct {
    volatile bool on;
    bool rising;
    volatile uint32_t dma_q, captured, send_q, released, load_seq;
    volatile int8_t slot_blk[2];
    volatile uint8_t slot_seq[2];
    volatile bool disc;
    bool in_busy;
} rx;

static const uint8_t s_sine64[64] = {
    128, 138, 148, 157, 166, 175, 184, 191, 199, 205, 211, 216, 220, 224, 226, 228,
    228, 228, 226, 224, 220, 216, 211, 205, 199, 191, 184, 175, 166, 157, 148, 138,
    128, 118, 108,  99,  90,  81,  72,  65,  57,  51,  45,  40,  36,  32,  30,  28,
     28,  28,  30,  32,  36,  40,  45,  51,  57,  65,  72,  81,  90,  99, 108, 118,
};

/* ================================================================ shared */
void stream_init(void)
{
    uint32_t tclk = g_clk.timer_clk_hz;
    s_div_min = (tclk + OVLC_RATE_MAX_KHZ * 1000u - 1u) / (OVLC_RATE_MAX_KHZ * 1000u);
    s_div_max = tclk / (OVLC_RATE_MIN_KHZ * 1000u);
    s_div = (tclk + OVLC_RATE_DEFAULT_KHZ * 500u) / (OVLC_RATE_DEFAULT_KHZ * 1000u);

    RCC->APB2ENR |= RCC_APB2ENR_TIM15EN;
    RCC->APB1LENR |= RCC_APB1LENR_TIM4EN;
    RCC->AHB1ENR |= RCC_AHB1ENR_DMA1EN | RCC_AHB1ENR_DMA2EN;
    RCC->AHB2ENR |= RCC_AHB2ENR_DCMIEN;
    (void)RCC->AHB2ENR;

    memset(s_tx_idle, tx.idle_code, TXB);
    tx.slot_blk[0] = tx.slot_blk[1] = -1;
    rx.slot_blk[0] = rx.slot_blk[1] = -1;

    NVIC_SetPriority(DMA1_Stream0_IRQn, 4);
    NVIC_SetPriority(DMA2_Stream1_IRQn, 4);
    NVIC_SetPriority(DCMI_IRQn, 5);
    NVIC_EnableIRQ(DMA1_Stream0_IRQn);
    NVIC_EnableIRQ(DMA2_Stream1_IRQn);
    NVIC_EnableIRQ(DCMI_IRQn);
}

uint32_t stream_divider(void) { return s_div; }
uint32_t stream_div_min(void) { return s_div_min; }
uint32_t stream_div_max(void) { return s_div_max; }
uint32_t stream_rate_hz(void) { return g_clk.timer_clk_hz / s_div; }

int stream_set_rate_khz(uint32_t khz)
{
    if (tx.state != TX_OFF || rx.on)
        return OVLC_ERR_BUSY;
    if (khz < OVLC_RATE_MIN_KHZ || khz > OVLC_RATE_MAX_KHZ)
        return OVLC_ERR_RANGE;
    uint32_t hz = khz * 1000u;
    uint32_t div = (g_clk.timer_clk_hz + hz / 2u) / hz;
    if (div < s_div_min)
        div = s_div_min;
    if (div > s_div_max)
        div = s_div_max;
    s_div = div;
    return OVLC_OK;
}

/* ================================================================ TX */
static inline void dac_bus_write(uint8_t code) { *(volatile uint8_t *)&GPIOD->ODR = code; }

uint32_t tx_phase(void)
{
    if (tx.phase)
        return tx.phase < s_div - 2u ? tx.phase : s_div - 2u;
    /* centre the latch window on ~50 ns of DMA latency */
    int32_t est = (int32_t)(g_clk.timer_clk_hz / 20000000u) - (int32_t)(s_div / 2u);
    if (est < 2)
        est = 2;
    if (est > (int32_t)s_div - 2)
        est = (int32_t)s_div - 2;
    return (uint32_t)est;
}

int tx_set_phase(uint32_t ticks)
{
    if (ticks != 0u && (ticks < 2u || ticks > 46u))
        return OVLC_ERR_RANGE;
    tx.phase = ticks;
    if (tx.state != TX_OFF)
        TIM15->CCR1 = tx_phase();   /* preloaded: takes effect at the next update */
    return OVLC_OK;
}

void tx_set_idle(uint8_t code)
{
    tx.idle_code = code;
    memset(s_tx_idle, code, TXB);
}

uint8_t tx_idle(void) { return tx.idle_code; }
bool tx_is_on(void) { return tx.state != TX_OFF; }
bool tx_dma_running(void) { return tx.state == TX_RUNNING; }
bool tx_is_waking(void) { return tx.state == TX_WAKING; }
uint8_t tx_source(void) { return tx.source; }

static void tim15_config(void)
{
    TIM15->CR1 = 0;
    TIM15->DIER = 0;
    TIM15->PSC = 0;
    TIM15->ARR = s_div - 1u;
    TIM15->CCR1 = tx_phase();
    TIM15->CCMR1 = (7u << TIM_CCMR1_OC1M_Pos) | TIM_CCMR1_OC1PE;   /* PWM mode 2 */
    TIM15->CCER = TIM_CCER_CC1E;
    TIM15->BDTR = TIM_BDTR_MOE;                                     /* TIM15 has a break unit: main output on */
    TIM15->CR1 = TIM_CR1_ARPE;
    TIM15->CNT = 0;
    TIM15->EGR = TIM_EGR_UG;
    TIM15->SR = 0;
}

static void tx_load_slot(unsigned slot)
{
    const uint8_t *addr;
    int8_t blk = -1;
    if (tx.source != OVLC_TX_SRC_USB) {
        addr = s_tx_pattern;
    } else if (tx.dma_q != tx.filled) {
        blk = (int8_t)(tx.dma_q % TXN);
        addr = s_tx_ring[blk];
        tx.dma_q = tx.dma_q + 1u;
    } else {
        addr = s_tx_idle;
        if (tx.state == TX_RUNNING)
            g_tx_stats.underruns = g_tx_stats.underruns + 1u;
    }
    tx.slot_blk[slot] = blk;
    if (slot == 0u)
        DMA1_Stream0->M0AR = (uint32_t)addr;
    else
        DMA1_Stream0->M1AR = (uint32_t)addr;
}

static void tx_dma_disable(void)
{
    TIM15->DIER &= ~TIM_DIER_UDE;
    DMA1_Stream0->CR &= ~DMA_SxCR_EN;
    while (DMA1_Stream0->CR & DMA_SxCR_EN) {
    }
    DMA1->LIFCR = 0x3Du;                                   /* stream 0: FEIF, DMEIF, TEIF, HTIF, TCIF */
}

static void tx_dma_start(void)
{
    DMA_Stream_TypeDef *s = DMA1_Stream0;
    tx_dma_disable();
    s->PAR = (uint32_t)&GPIOD->ODR;                         /* byte writes land in ODR[7:0] */
    s->NDTR = TXB;                                          /* items of PSIZE = bytes */
    s->FCR = DMA_SxFCR_DMDIS | (3u << DMA_SxFCR_FTH_Pos);   /* FIFO on: memory reads run ahead of requests */
    s->CR = (1u << DMA_SxCR_DIR_Pos) | DMA_SxCR_MINC |      /* memory -> peripheral */
            (0u << DMA_SxCR_PSIZE_Pos) | (2u << DMA_SxCR_MSIZE_Pos) |   /* byte to GPIO, words from RAM */
            (3u << DMA_SxCR_PL_Pos) | DMA_SxCR_DBM | DMA_SxCR_CIRC | DMA_SxCR_TCIE | DMA_SxCR_TEIE;
    DMAMUX1_Channel0->CCR = DMAREQ_TIM15_UP;
    tx_load_slot(0u);
    tx_load_slot(1u);
    s->CR |= DMA_SxCR_EN;
    TIM15->SR = 0;
    TIM15->DIER |= TIM_DIER_UDE;                            /* first byte at the next update event */
}

static void build_pattern(uint8_t src, uint16_t param)
{
    switch (src) {
    case OVLC_TX_SRC_RAMP:
        for (unsigned i = 0; i < TXB; i++)
            s_tx_pattern[i] = (uint8_t)i;
        break;
    case OVLC_TX_SRC_CONST:
        memset(s_tx_pattern, param & 0xFFu, TXB);
        break;
    case OVLC_TX_SRC_TONE: {
        unsigned period = 4u;
        while (period * 2u <= (param & 0xFFu) && period < 128u)
            period *= 2u;
        unsigned step = 64u / period;
        for (unsigned i = 0; i < TXB; i++)
            s_tx_pattern[i] = s_sine64[((i % period) * step) & 63u];
        break;
    }
    default: /* SQUARE */
        for (unsigned i = 0; i < TXB; i++)
            s_tx_pattern[i] = (i & 1u) ? 0xFFu : 0x00u;
        break;
    }
}

int tx_start(uint8_t source, uint16_t param, bool force)
{
    if (tx.state != TX_OFF)
        return OVLC_ERR_BUSY;
    if (source > OVLC_TX_SRC_SQUARE)
        return OVLC_ERR_RANGE;
    if (!force && g_sense.power_class < OVLC_PWR_1A5)
        return OVLC_ERR_POWER;
    tx.source = source;
    if (source != OVLC_TX_SRC_USB)
        build_pattern(source, param);
    /* Drop anything queued from an earlier session, but keep a pending OUT transfer as the first block. */
    tx.played = tx.dma_q = tx.filled;
    tx.short_seen = false;
    tx.slot_blk[0] = tx.slot_blk[1] = -1;
    dac_bus_write(tx.idle_code);
    PIN_CLR(DAC_SLEEP);                 /* wake the DAC; the clock latches the idle code meanwhile */
    tim15_config();
    TIM15->CR1 |= TIM_CR1_CEN;
    tx.wake_until = millis() + DAC_WAKE_MS;
    tx.state = TX_WAKING;
    log_printf("TX start: source %u, %lu Hz, DAC phase %lu ticks\r\n", (unsigned)source,
               (unsigned long)stream_rate_hz(), (unsigned long)tx_phase());
    return OVLC_OK;
}

void tx_stop(void)
{
    if (tx.state == TX_OFF)
        return;
    tx_dma_disable();
    dac_bus_write(0u);                  /* code 0 = LED keep-alive current */
    delay_us(5u);                       /* >= 25 DAC clocks at 5 MSPS latch it */
    TIM15->CR1 = 0;
    PIN_SET(DAC_SLEEP);                 /* DAC powered down: IOUTA = 0 */
    tx.played = tx.dma_q = tx.filled;   /* discard what was queued */
    tx.slot_blk[0] = tx.slot_blk[1] = -1;
    tx.state = TX_OFF;
    log_printf("TX stop: %lu blocks played, %lu underruns\r\n", (unsigned long)g_tx_stats.blocks_played,
               (unsigned long)g_tx_stats.underruns);
}

void DMA1_Stream0_IRQHandler(void)
{
    uint32_t isr = DMA1->LISR;
    DMA1->LIFCR = isr & 0x3Du;
    if (isr & (DMA_LISR_TEIF0 | DMA_LISR_DMEIF0))
        g_tx_stats.dma_errors = g_tx_stats.dma_errors + 1u;
    if (isr & DMA_LISR_TCIF0) {
        unsigned done = (DMA1_Stream0->CR & DMA_SxCR_CT) ? 0u : 1u;   /* CT = buffer now playing */
        if (tx.slot_blk[done] >= 0) {
            tx.played = tx.played + 1u;
            g_tx_stats.blocks_played = g_tx_stats.blocks_played + 1u;
        }
        tx_load_slot(done);
    }
}

uint8_t *tx_usb_claim(void)
{
    if (tx.out_busy || tx.state == TX_OFF || tx.source != OVLC_TX_SRC_USB)
        return NULL;
    if (tx.fill_q - tx.played >= TXN)
        return NULL;                    /* ring full: the DAC has not played enough yet */
    uint8_t *b = s_tx_ring[tx.fill_q % TXN];
    tx.fill_q = tx.fill_q + 1u;
    tx.out_busy = true;
    return b;
}

void tx_usb_unclaim(void)
{
    tx.fill_q = tx.fill_q - 1u;
    tx.out_busy = false;
}

void tx_usb_done(uint32_t len)
{
    tx.out_busy = false;
    if (tx.state == TX_OFF || tx.source != OVLC_TX_SRC_USB) {
        tx.filled = tx.fill_q;          /* TX is not streaming from USB: drop the data */
        if (tx.state == TX_OFF)
            tx.played = tx.dma_q = tx.filled;
        return;
    }
    uint8_t *b = s_tx_ring[(tx.fill_q - 1u) % TXN];
    if (len < TXB) {                    /* short packet: end of a burst; pad with the idle code */
        memset(b + len, tx.idle_code, TXB - len);
        tx.short_seen = true;
    }
    __DMB();
    tx.filled = tx.fill_q;
    g_tx_stats.blocks_in = g_tx_stats.blocks_in + 1u;
}

/* ================================================================ RX */
bool rx_is_on(void) { return rx.on; }
bool rx_rising_edge(void) { return rx.rising; }

static void tim4_config(void)
{
    TIM4->CR1 = 0;
    TIM4->PSC = 0;
    TIM4->ARR = s_div - 1u;
    TIM4->CCR1 = s_div / 2u;
    TIM4->CCMR1 = (6u << TIM_CCMR1_OC1M_Pos) | TIM_CCMR1_OC1PE;    /* PWM mode 1: high while CNT < CCR1 */
    TIM4->CCER = TIM_CCER_CC1E;
    TIM4->CR1 = TIM_CR1_ARPE;
    TIM4->CNT = 0;
    TIM4->EGR = TIM_EGR_UG;
    TIM4->SR = 0;
}

static void rx_load_slot(unsigned slot)
{
    const uint8_t *addr;
    int8_t blk;
    if (rx.dma_q - rx.released < RXN) {
        blk = (int8_t)(rx.dma_q % RXN);
        addr = s_rx_ring[blk];
        rx.dma_q = rx.dma_q + 1u;
    } else {                            /* ring full: the host is not reading fast enough */
        blk = -1;
        addr = s_rx_trash;
        g_rx_stats.dropped = g_rx_stats.dropped + 1u;
    }
    rx.slot_blk[slot] = blk;
    rx.slot_seq[slot] = (uint8_t)(rx.load_seq & 0x1Fu);
    rx.load_seq = rx.load_seq + 1u;
    if (slot == 0u)
        DMA2_Stream1->M0AR = (uint32_t)addr;
    else
        DMA2_Stream1->M1AR = (uint32_t)addr;
}

static void rx_dma_disable(void)
{
    DMA2_Stream1->CR &= ~DMA_SxCR_EN;
    while (DMA2_Stream1->CR & DMA_SxCR_EN) {
    }
    DMA2->LIFCR = 0x3Du << 6;                               /* stream 1 flags */
}

static void rx_dma_start(void)
{
    DMA_Stream_TypeDef *s = DMA2_Stream1;
    rx_dma_disable();
    s->PAR = (uint32_t)&DCMI->DR;
    s->NDTR = RXB / 4u;                                     /* 32-bit words: 2 samples each */
    s->FCR = DMA_SxFCR_DMDIS | (3u << DMA_SxFCR_FTH_Pos);
    s->CR = (0u << DMA_SxCR_DIR_Pos) | DMA_SxCR_MINC |      /* peripheral -> memory */
            (2u << DMA_SxCR_PSIZE_Pos) | (2u << DMA_SxCR_MSIZE_Pos) | (1u << DMA_SxCR_MBURST_Pos) |
            (3u << DMA_SxCR_PL_Pos) | DMA_SxCR_DBM | DMA_SxCR_CIRC | DMA_SxCR_TCIE | DMA_SxCR_TEIE;
    DMAMUX1_Channel9->CCR = DMAREQ_DCMI;                    /* channel 9 = DMA2 stream 1 */
    rx_load_slot(0u);
    rx_load_slot(1u);
    s->CR |= DMA_SxCR_EN;
}

int rx_start(bool rising_edge)
{
    if (rx.on)
        return OVLC_ERR_BUSY;
    rx.rising = rising_edge;
    PIN_SET(RX_GATE);                   /* VSYNC active = blanking while we set up */
    tim4_config();
    TIM4->CR1 |= TIM_CR1_CEN;           /* ADC clock on: fills the MS9280 pipeline (3 clocks) */

    rx.send_q = rx.captured;            /* forget blocks the host never fetched */
    if (!rx.in_busy)
        rx.released = rx.send_q;
    rx.dma_q = rx.captured;
    rx.load_seq = 0;
    rx.disc = false;
    rx_dma_start();

    /* DCMI: continuous grab, hardware sync, 10-bit. HSYNC is held low (R8) and HSPOL = 1, so it always reads
     * "data valid"; VSPOL = 1, so RX_GATE high = blanking. Frame start = RX_GATE falling edge. */
    DCMI->CR = 0;
    DCMI->CR = DCMI_CR_EDM_0 | DCMI_CR_VSPOL | DCMI_CR_HSPOL | (rising_edge ? DCMI_CR_PCKPOL : 0u);
    DCMI->ICR = DCMI_ICR_OVR_ISC | DCMI_ICR_ERR_ISC | DCMI_ICR_VSYNC_ISC | DCMI_ICR_LINE_ISC | DCMI_ICR_FRAME_ISC;
    DCMI->IER = DCMI_IER_OVR_IE;
    DCMI->CR |= DCMI_CR_ENABLE;
    DCMI->CR |= DCMI_CR_CAPTURE;
    delay_us(2u);
    rx.on = true;
    PIN_CLR(RX_GATE);                   /* VSYNC inactive: the frame starts and never ends */
    log_printf("RX start: %lu Hz, PIXCLK %s edge\r\n", (unsigned long)stream_rate_hz(),
               rising_edge ? "rising" : "falling");
    return OVLC_OK;
}

void rx_stop(void)
{
    if (!rx.on)
        return;
    PIN_SET(RX_GATE);
    DCMI->CR &= ~DCMI_CR_CAPTURE;
    delay_us(2u);
    DCMI->CR &= ~DCMI_CR_ENABLE;
    DCMI->IER = 0;
    rx_dma_disable();
    TIM4->CR1 = 0;
    rx.dma_q = rx.captured;             /* the partly filled blocks in the DMA slots are discarded */
    rx.slot_blk[0] = rx.slot_blk[1] = -1;
    rx.on = false;
    log_printf("RX stop: %lu captured, %lu dropped, %lu DCMI overruns\r\n", (unsigned long)g_rx_stats.captured,
               (unsigned long)g_rx_stats.dropped, (unsigned long)g_rx_stats.dcmi_overruns);
}

void DMA2_Stream1_IRQHandler(void)
{
    uint32_t isr = DMA2->LISR;
    DMA2->LIFCR = isr & (0x3Du << 6);
    if (isr & (DMA_LISR_TEIF1 | DMA_LISR_DMEIF1))
        g_rx_stats.dma_errors = g_rx_stats.dma_errors + 1u;
    if (isr & DMA_LISR_TCIF1) {
        unsigned done = (DMA2_Stream1->CR & DMA_SxCR_CT) ? 0u : 1u;
        int8_t blk = rx.slot_blk[done];
        if (blk >= 0) {
            /* tag the first sample: bits 14:10 = block sequence, bit 15 = samples lost before this block */
            volatile uint16_t *p = (volatile uint16_t *)s_rx_ring[blk];
            p[0] = (uint16_t)((p[0] & 0x3FFu) | ((uint32_t)rx.slot_seq[done] << 10) | (rx.disc ? 0x8000u : 0u));
            rx.disc = false;
            __DMB();
            rx.captured = rx.captured + 1u;
            g_rx_stats.captured = g_rx_stats.captured + 1u;
        } else {
            rx.disc = true;             /* a block of time went to the trash buffer */
        }
        rx_load_slot(done);
    }
}

void DCMI_IRQHandler(void)
{
    uint32_t mis = DCMI->MISR;
    DCMI->ICR = mis;
    if (mis & DCMI_MIS_OVR_MIS) {
        /* The DCMI flushes its FIFO and waits for a new frame: pulse VSYNC to restart capture. */
        g_rx_stats.dcmi_overruns = g_rx_stats.dcmi_overruns + 1u;
        rx.disc = true;
        if (rx.on) {
            PIN_SET(RX_GATE);
            delay_us(1u);
            PIN_CLR(RX_GATE);
        }
    }
}

const uint8_t *rx_usb_claim(void)
{
    if (rx.in_busy || rx.send_q == rx.captured)
        return NULL;
    const uint8_t *b = s_rx_ring[rx.send_q % RXN];
    rx.send_q = rx.send_q + 1u;
    rx.in_busy = true;
    return b;
}

void rx_usb_unclaim(void)
{
    rx.send_q = rx.send_q - 1u;
    rx.in_busy = false;
}

void rx_usb_done(void)
{
    rx.in_busy = false;
    rx.released = rx.send_q;
    g_rx_stats.sent = g_rx_stats.sent + 1u;
}

/* ================================================================ main-loop work */
void stream_poll(void)
{
    switch (tx.state) {
    case TX_WAKING:
        if ((int32_t)(millis() - tx.wake_until) >= 0) {
            if (tx.source == OVLC_TX_SRC_USB) {
                tx.state = TX_ARMED;
            } else {
                tx.state = TX_RUNNING;
                tx_dma_start();
            }
        }
        break;
    case TX_ARMED:
        if (tx.filled - tx.dma_q >= TX_PREFILL || (tx.short_seen && tx.filled != tx.dma_q)) {
            tx.state = TX_RUNNING;
            tx_dma_start();
        }
        break;
    case TX_RUNNING:
        if (!(DMA1_Stream0->CR & DMA_SxCR_EN)) {   /* a transfer error disabled the stream: restart it */
            log_printf("TX DMA stopped by an error, restarting\r\n");
            tx.played = tx.dma_q;
            tx_dma_start();
        }
        break;
    default:
        break;
    }
    if (rx.on && !(DMA2_Stream1->CR & DMA_SxCR_EN)) {
        log_printf("RX DMA stopped by an error, restarting\r\n");
        rx.dma_q = rx.captured;
        rx.disc = true;
        rx_dma_start();
    }
}
