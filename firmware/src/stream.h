/*
 * Sample streaming engines.
 *
 * TX: TIM15 -> DAC_CLK (PE5) and, on every update event, a DMA1 stream 0 byte write into GPIOD->ODR[7:0]
 *     (PD0..PD7 = MS9708 D0..D7). Double-buffer DMA over a ring of OVLC_TX_BLOCKS blocks filled by USB EP 0x01.
 * RX: TIM4 -> ADC_CLK (PD12) -> MS9280 CLK and DCMI_PIXCLK (PA6); DCMI 10-bit continuous capture; DMA2 stream 1
 *     double-buffer into a ring of OVLC_RX_BLOCKS blocks drained by USB EP 0x81.
 * Both use the same sample-rate divider: f = timer_clk / div (240 MHz / 24 = 10 MSPS).
 */
#ifndef STREAM_H
#define STREAM_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t blocks_in, blocks_played, underruns, dma_errors;
} tx_stats_t;

typedef struct {
    uint32_t captured, sent, dropped, dcmi_overruns, dma_errors;
} rx_stats_t;

extern volatile tx_stats_t g_tx_stats;
extern volatile rx_stats_t g_rx_stats;

/* ---- shared */
void stream_init(void);
uint32_t stream_divider(void);
uint32_t stream_div_min(void);
uint32_t stream_div_max(void);
uint32_t stream_rate_hz(void);
int stream_set_rate_khz(uint32_t khz);      /* OVLC_OK / OVLC_ERR_BUSY / OVLC_ERR_RANGE */
void stream_poll(void);                     /* main loop */

/* ---- TX */
int tx_start(uint8_t source, uint16_t param, bool force);
void tx_stop(void);
bool tx_is_on(void);
bool tx_dma_running(void);
bool tx_is_waking(void);
uint8_t tx_source(void);
void tx_set_idle(uint8_t code);
uint8_t tx_idle(void);
int tx_set_phase(uint32_t ticks);           /* 0 = automatic */
uint32_t tx_phase(void);
uint8_t *tx_usb_claim(void);                /* next ring block for an OUT transfer, or NULL */
void tx_usb_unclaim(void);                  /* the OUT transfer could not be queued */
void tx_usb_done(uint32_t len);             /* the OUT transfer completed with len bytes */

/* ---- RX */
int rx_start(bool rising_edge);
void rx_stop(void);
bool rx_is_on(void);
bool rx_rising_edge(void);
const uint8_t *rx_usb_claim(void);          /* next captured block for an IN transfer, or NULL */
void rx_usb_unclaim(void);
void rx_usb_done(void);

#endif /* STREAM_H */
