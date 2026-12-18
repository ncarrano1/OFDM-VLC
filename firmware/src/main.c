/*
 * ofdm_vlc bring-up firmware for the STM32H750VBT6.
 *
 * Boot order (each step logs to RTT, see firmware/README.md):
 *   1. clocks: LDO, VOS0, HSE 24 MHz, PLL1 480 MHz, MCO1 = HSE/1 on PA8 (USB3300 reference)
 *   2. GPIO from the board.h table: LEDs on (lamp test), USB3300 held in reset, DAC asleep, RX_GATE high
 *   3. ADC1: Type-C CC voltages (host current advertisement) and the photodiode DC level
 *   4. TIM15/TIM4/DMA/DCMI streaming engines (idle until the host starts them)
 *   5. USB3300: release reset, measure ULPI CLK, OTG_HS core reset with a timeout, then TinyUSB
 *   6. main loop: USB task + transfer pump, stream state machines, ADC polling, LEDs, a status line every 5 s
 */
#include "board.h"
#include "leds.h"
#include "log.h"
#include "protocol.h"
#include "sense.h"
#include "stream.h"
#include "system.h"
#include "ulpi_phy.h"
#include "usb_app.h"

static const char *const s_pwr_names[] = { "unknown (no Rp)", "default USB 500 mA", "1.5 A", "3.0 A" };

int main(void)
{
    bool clk_ok = system_clock_init();
    board_gpio_init();
    log_init();

    log_printf("\r\n=== ofdm_vlc firmware %u.%u (protocol %u), built %s ===\r\n", OVLC_FW_VERSION >> 8,
               OVLC_FW_VERSION & 0xFFu, OVLC_PROTO_VERSION, __DATE__);
    log_printf("MCU dev 0x%03x rev 0x%04x (%s), SYSCLK %lu MHz, timers %lu MHz, HSE %s\r\n", (unsigned)g_clk.dev_id,
               (unsigned)g_clk.rev_id, g_clk.rev_id >= 0x2003u ? "V" : "Y",
               (unsigned long)(g_clk.sysclk_hz / 1000000u), (unsigned long)(g_clk.timer_clk_hz / 1000000u),
               g_clk.hse_ok ? "ok" : "FAILED (running on HSI, no USB)");

    sense_init();
    sense_measure_all();
    log_printf("USB-C CC1 %u mV, CC2 %u mV -> host offers %s; photodiode DC %u mV\r\n", (unsigned)g_sense.cc1_mv,
               (unsigned)g_sense.cc2_mv, s_pwr_names[g_sense.power_class & 3u], (unsigned)g_sense.pd_dc_mv);

    stream_init();
    log_printf("sample rate %lu Hz (divider %lu, range %lu..%lu)\r\n", (unsigned long)stream_rate_hz(),
               (unsigned long)stream_divider(), (unsigned long)stream_div_min(), (unsigned long)stream_div_max());

    bool usb_ok = clk_ok && ulpi_phy_start();
    if (usb_ok)
        usb_app_init();
    else
        log_printf("USB NOT started: fix the PHY clock first (README step 3)\r\n");

#ifdef OFDM_STANDALONE_TEST
    /* No host needed: DAC ramp for the ISENSE check and the ADC clock + DCMI running for probing. */
    log_printf("standalone test build: TX ramp + RX capture started\r\n");
    tx_start(OVLC_TX_SRC_RAMP, 0u, true);
    rx_start(false);
#endif

    uint32_t t_stat = 0;
    for (;;) {
        if (usb_ok)
            usb_app_task();
        stream_poll();
        sense_poll();
        /* The OTG core reset proves the ULPI clock runs; the frequency measurement is advisory (RTT log). */
        bool error = !clk_ok || !usb_ok;
        leds_poll(error, usb_ok && usb_app_configured(), g_tx_stats.blocks_played + g_rx_stats.sent);
        if (millis() - t_stat >= 5000u) {
            t_stat = millis();
            log_printf("[%lu s] usb %s | TX %s in %lu played %lu under %lu | RX %s cap %lu sent %lu drop %lu ovr %lu"
                       " | PD %u mV | dma err %lu\r\n",
                       (unsigned long)(t_stat / 1000u),
                       usb_app_configured() ? (usb_app_speed() == 2u ? "HS" : "FS") : "--",
                       tx_is_on() ? "on" : "off", (unsigned long)g_tx_stats.blocks_in,
                       (unsigned long)g_tx_stats.blocks_played, (unsigned long)g_tx_stats.underruns,
                       rx_is_on() ? "on" : "off", (unsigned long)g_rx_stats.captured, (unsigned long)g_rx_stats.sent,
                       (unsigned long)g_rx_stats.dropped, (unsigned long)g_rx_stats.dcmi_overruns,
                       (unsigned)g_sense.pd_dc_mv,
                       (unsigned long)(g_tx_stats.dma_errors + g_rx_stats.dma_errors));
        }
    }
}
