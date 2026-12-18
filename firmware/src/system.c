/*
 * Clock tree (RM0433 section 8, DS12556):
 *   HSE 24 MHz crystal -> PLL1: /M=2 -> 12 MHz -> xN=80 -> VCO 960 MHz -> /P=2 -> SYSCLK 480 MHz (rev V, VOS0)
 *   HCLK (AXI/AHB) 240 MHz, APB1..4 120 MHz, timer kernel clocks 240 MHz -> 240 MHz / 24 = 10.000 MSPS.
 *   Rev Y parts (400 MHz max): /M=3 -> 8 MHz x100 -> 800 MHz /2 = 400 MHz, timers 200 MHz.
 *   MCO1 = HSE / 1 on PA8 -> USB3300 XI (the PHY's only reference clock).
 *   HSI48 -> USB kernel clock (only the internal FS PHY uses it; set anyway so the core never lacks a clock).
 */
#include "irq.h"
#include "system.h"

#include "stm32h7xx.h"

uint32_t SystemCoreClock = 64000000u;  /* CMSIS names, read by anything that wants the core clock */
uint32_t SystemD2Clock = 64000000u;

clock_info_t g_clk;
static volatile uint32_t s_ms;

void SysTick_Handler(void) { s_ms++; }
uint32_t millis(void) { return s_ms; }

void delay_cycles(uint32_t n)
{
    uint32_t t0 = DWT->CYCCNT;
    while ((DWT->CYCCNT - t0) < n) {
    }
}

void delay_us(uint32_t us)
{
    uint32_t per_us = SystemCoreClock / 1000000u;
    while (us > 1000u) {          /* keep the cycle count far from 32-bit overflow */
        delay_cycles(1000u * per_us);
        us -= 1000u;
    }
    delay_cycles(us * per_us);
}

void delay_ms(uint32_t ms)
{
    while (ms--)
        delay_us(1000u);
}

static bool wait_bits(volatile uint32_t *reg, uint32_t mask, uint32_t want, uint32_t timeout_us)
{
    uint32_t t0 = DWT->CYCCNT, lim = timeout_us * (SystemCoreClock / 1000000u);
    while ((*reg & mask) != want) {
        if ((DWT->CYCCNT - t0) > lim)
            return false;
    }
    return true;
}

void system_uid(uint32_t uid[3])
{
    const volatile uint32_t *u = (const volatile uint32_t *)UID_BASE;
    uid[0] = u[0];
    uid[1] = u[1];
    uid[2] = u[2];
}

static void finish(uint32_t sysclk, uint32_t hclk, uint32_t timclk)
{
    g_clk.sysclk_hz = sysclk;
    g_clk.hclk_hz = hclk;
    g_clk.timer_clk_hz = timclk;
    SystemCoreClock = sysclk;
    SystemD2Clock = hclk;
    SysTick_Config(sysclk / 1000u);   /* 1 ms tick, lowest priority */
    SCB_EnableICache();               /* D-cache stays off: every DMA buffer is coherent without maintenance */
}

bool system_clock_init(void)
{
    /* DWT cycle counter: delays and timeouts (the Cortex-M7 DWT needs its lock access register opened) */
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->LAR = 0xC5ACCE55u;
    DWT->CYCCNT = 0;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;

    g_clk.dev_id = (uint16_t)(DBGMCU->IDCODE & 0xFFFu);
    g_clk.rev_id = (uint16_t)(DBGMCU->IDCODE >> 16);
    bool rev_v = g_clk.rev_id >= 0x2003u;

    /* 1. Supply configuration: LDO (DS12556: VCAP pins with 2.2 uF each). Write-once after reset. */
    PWR->CR3 = (PWR->CR3 & ~(PWR_CR3_SCUEN | PWR_CR3_LDOEN | PWR_CR3_BYPASS)) | PWR_CR3_LDOEN;
    (void)wait_bits(&PWR->CSR1, PWR_CSR1_ACTVOSRDY, PWR_CSR1_ACTVOSRDY, 10000u);

    /* 2. Voltage scaling: VOS1, then VOS0 through the overdrive bit (rev V only, needed above 400 MHz) */
    PWR->D3CR = (PWR->D3CR & ~PWR_D3CR_VOS) | PWR_D3CR_VOS;   /* VOS[1:0] = 11 = VOS1 */
    (void)wait_bits(&PWR->D3CR, PWR_D3CR_VOSRDY, PWR_D3CR_VOSRDY, 10000u);
    RCC->APB4ENR |= RCC_APB4ENR_SYSCFGEN;
    (void)RCC->APB4ENR;
    if (rev_v) {
        SYSCFG->PWRCR |= SYSCFG_PWRCR_ODEN;
        delay_cycles(1000u);
        (void)wait_bits(&PWR->D3CR, PWR_D3CR_VOSRDY, PWR_D3CR_VOSRDY, 10000u);
    }

    /* 3. HSE: 24 MHz crystal Y1 */
    RCC->CR |= RCC_CR_HSEON;
    g_clk.hse_ok = wait_bits(&RCC->CR, RCC_CR_HSERDY, RCC_CR_HSERDY, 100000u);
    if (!g_clk.hse_ok) {
        RCC->CR &= ~RCC_CR_HSEON;
        finish(64000000u, 64000000u, 64000000u);
        return false;
    }

    /* 4. MCO1 = HSE / 1 (MCO1[2:0] = 010 HSE, MCO1PRE = 0001 divide by 1). PA8 goes to AF0 in board_gpio_init. */
    RCC->CFGR = (RCC->CFGR & ~(RCC_CFGR_MCO1 | RCC_CFGR_MCO1PRE)) | (2u << RCC_CFGR_MCO1_Pos) |
                (1u << RCC_CFGR_MCO1PRE_Pos);

    /* 5. PLL1 from HSE */
    const uint32_t m = rev_v ? 2u : 3u, n = rev_v ? 80u : 100u, p = 2u, q = 4u, r = 2u;
    RCC->PLLCKSELR = (RCC->PLLCKSELR & ~(RCC_PLLCKSELR_PLLSRC | RCC_PLLCKSELR_DIVM1)) | RCC_PLLCKSELR_PLLSRC_HSE |
                     (m << RCC_PLLCKSELR_DIVM1_Pos);
    RCC->PLLCFGR = (RCC->PLLCFGR & ~(RCC_PLLCFGR_PLL1RGE | RCC_PLLCFGR_PLL1VCOSEL | RCC_PLLCFGR_PLL1FRACEN)) |
                   (3u << RCC_PLLCFGR_PLL1RGE_Pos) |      /* reference 8..16 MHz; VCOSEL 0 = wide VCO */
                   RCC_PLLCFGR_DIVP1EN | RCC_PLLCFGR_DIVQ1EN | RCC_PLLCFGR_DIVR1EN;
    RCC->PLL1DIVR = ((n - 1u) << RCC_PLL1DIVR_N1_Pos) | ((p - 1u) << RCC_PLL1DIVR_P1_Pos) |
                    ((q - 1u) << RCC_PLL1DIVR_Q1_Pos) | ((r - 1u) << RCC_PLL1DIVR_R1_Pos);
    RCC->PLL1FRACR = 0;
    RCC->CR |= RCC_CR_PLL1ON;
    if (!wait_bits(&RCC->CR, RCC_CR_PLL1RDY, RCC_CR_PLL1RDY, 10000u)) {
        finish(64000000u, 64000000u, 64000000u);
        return false;
    }

    /* 6. Flash: 4 wait states, WRHIGHFREQ = 2 (RM0433 Table 17: AXI clock up to 240 MHz) */
    FLASH->ACR = (FLASH->ACR & ~(FLASH_ACR_LATENCY | FLASH_ACR_WRHIGHFREQ)) | (4u << FLASH_ACR_LATENCY_Pos) |
                 (2u << FLASH_ACR_WRHIGHFREQ_Pos);
    while ((FLASH->ACR & FLASH_ACR_LATENCY) != (4u << FLASH_ACR_LATENCY_Pos)) {
    }

    /* 7. Bus dividers: core /1, AXI/AHB /2, APB1..4 /2 (timer clocks = 2 x APB) */
    RCC->D1CFGR = RCC_D1CFGR_D1CPRE_DIV1 | RCC_D1CFGR_HPRE_DIV2 | RCC_D1CFGR_D1PPRE_DIV2;
    RCC->D2CFGR = RCC_D2CFGR_D2PPRE1_DIV2 | RCC_D2CFGR_D2PPRE2_DIV2;
    RCC->D3CFGR = RCC_D3CFGR_D3PPRE_DIV2;

    /* 8. SYSCLK = PLL1P */
    RCC->CFGR = (RCC->CFGR & ~RCC_CFGR_SW) | RCC_CFGR_SW_PLL1;
    while ((RCC->CFGR & RCC_CFGR_SWS) != RCC_CFGR_SWS_PLL1) {
    }
    uint32_t sysclk = 24000000u / m * n / p;
    g_clk.cpu_480 = rev_v;

    /* 9. HSI48 as the USB kernel clock */
    RCC->CR |= RCC_CR_HSI48ON;
    (void)wait_bits(&RCC->CR, RCC_CR_HSI48RDY, RCC_CR_HSI48RDY, 10000u);
    RCC->D2CCIP2R = (RCC->D2CCIP2R & ~RCC_D2CCIP2R_USBSEL) | (3u << RCC_D2CCIP2R_USBSEL_Pos);

    finish(sysclk, sysclk / 2u, sysclk / 2u);
    return true;
}
