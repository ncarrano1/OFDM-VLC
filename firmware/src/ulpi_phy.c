/*
 * USB3300 bring-up.
 *
 * - The USB3300 has no crystal: MCO1 (HSE 24 MHz /1, PA8) drives its XI (datasheet 6.3: 0..3.3 V on XI, XO open).
 *   USB_PHY_RST (PE4, active high, internal pull-down in the PHY) is held high by board_gpio_init until MCO1 runs.
 * - ULPI DIR and NXT reach the MCU only through the PC2_C / PC3_C pads (LQFP-100), which connect to the PC2/PC3
 *   GPIO logic through analog switches: SYSCFG_PMCR.PC2SO/PC3SO = 0 closes them (DS12556 Table 7 note 4).
 * - The OTG_HS core soft reset completes only with the 60 MHz ULPI clock running. TinyUSB waits for it with no
 *   timeout, so we try a reset here first, with a timeout, and only start the USB stack if it finishes.
 * - ULPI_CK (PA5) is measured once with TIM2 in external-clock mode 2 (PA5 AF1 = TIM2_ETR, prescaler /8) before
 *   PA5 is returned to AF10. The number goes to the RTT log and GET_INFO.
 */
#include "ulpi_phy.h"

#include "board.h"
#include "log.h"
#include "system.h"

ulpi_phy_status_t g_phy;

static uint32_t measure_ulpi_clk(void)
{
    RCC->APB1LENR |= RCC_APB1LENR_TIM2EN;
    (void)RCC->APB1LENR;
    board_gpio_set_af(PINIDX_ULPI_CK, 1u);                       /* PA5 -> TIM2_ETR */
    TIM2->CR1 = 0;
    TIM2->SMCR = (3u << TIM_SMCR_ETPS_Pos) | TIM_SMCR_ECE;       /* ETR / 8, external clock mode 2 */
    TIM2->PSC = 0;
    TIM2->ARR = 0xFFFFFFFFu;
    TIM2->EGR = TIM_EGR_UG;
    TIM2->CNT = 0;
    TIM2->CR1 = TIM_CR1_CEN;
    delay_us(10000u);                                            /* 10 ms gate */
    uint32_t n = TIM2->CNT;
    TIM2->CR1 = 0;
    TIM2->SMCR = 0;
    RCC->APB1LENR &= ~RCC_APB1LENR_TIM2EN;
    board_gpio_set_af(PINIDX_ULPI_CK, 10u);                      /* back to OTG_HS_ULPI_CK */
    return n * 8u * 100u;                                        /* counts x prescaler / 10 ms */
}

static bool otg_core_reset(void)
{
    USB_OTG_GlobalTypeDef *g = USB1_OTG_HS;
    uint32_t lim = 20u * (SystemCoreClock / 1000u);              /* 20 ms */
    uint32_t t0 = cycles_now();
    g->GUSBCFG &= ~(USB_OTG_GUSBCFG_PHYSEL | USB_OTG_GUSBCFG_TSDPS | USB_OTG_GUSBCFG_ULPIFSLS);  /* ULPI PHY */
    while (!(g->GRSTCTL & USB_OTG_GRSTCTL_AHBIDL)) {
        if (cycles_now() - t0 > lim)
            return false;
    }
    g->GRSTCTL |= USB_OTG_GRSTCTL_CSRST;
    t0 = cycles_now();
    while (g->GRSTCTL & USB_OTG_GRSTCTL_CSRST) {
        if (cycles_now() - t0 > lim)
            return false;
    }
    delay_us(10u);
    return (g->GRSTCTL & USB_OTG_GRSTCTL_AHBIDL) != 0u;
}

bool ulpi_phy_start(void)
{
    /* DIR/NXT pads: close the analog switches (SYSCFG clock enabled in system_clock_init) */
    SYSCFG->PMCR &= ~(SYSCFG_PMCR_PC2SO | SYSCFG_PMCR_PC3SO);

    /* OTG_HS (USB1) and its ULPI clock */
    RCC->AHB1ENR |= RCC_AHB1ENR_USB1OTGHSEN | RCC_AHB1ENR_USB1OTGHSULPIEN;
    (void)RCC->AHB1ENR;

    /* MCO1 has been running since board_gpio_init; give the PHY 1 ms of clock in reset, then release it.
     * USB3300: CLKOUT (60 MHz) starts once its PLL locks. */
    delay_ms(1u);
    PIN_CLR(USB_PHY_RST);
    delay_ms(10u);

    g_phy.ulpi_clk_hz = measure_ulpi_clk();
    g_phy.clk_ok = g_phy.ulpi_clk_hz > 59400000u && g_phy.ulpi_clk_hz < 60600000u;
    log_printf("ULPI_CK %lu.%03lu MHz (%s)\r\n", (unsigned long)(g_phy.ulpi_clk_hz / 1000000u),
               (unsigned long)((g_phy.ulpi_clk_hz / 1000u) % 1000u), g_phy.clk_ok ? "ok" : "NOT 60 MHz");

    g_phy.core_reset_ok = otg_core_reset();
    log_printf("OTG_HS core reset %s\r\n", g_phy.core_reset_ok ? "ok" : "TIMEOUT (no ULPI clock?)");
    return g_phy.core_reset_ok;
}
