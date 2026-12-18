/* Clocks, power, MCO1, caches, SysTick and delays. */
#ifndef SYSTEM_H
#define SYSTEM_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint16_t dev_id;        /* DBGMCU_IDCODE[11:0]: 0x450 for STM32H742/743/750/753 */
    uint16_t rev_id;        /* 0x1003 = rev Y (400 MHz max), 0x2003 = rev V (480 MHz) */
    bool hse_ok;            /* 24 MHz crystal started */
    bool cpu_480;           /* VOS0 + 480 MHz (rev V); else 400 MHz (rev Y) or 64 MHz HSI fallback */
    uint32_t sysclk_hz;
    uint32_t hclk_hz;
    uint32_t timer_clk_hz;  /* APB1/APB2 timer kernel clock: TIM4 and TIM15 */
} clock_info_t;

extern clock_info_t g_clk;

/* Supply (LDO), voltage scaling, HSE, PLL1, bus dividers, flash wait states, MCO1 = HSE/1, HSI48 for the
 * USB kernel clock, SysTick 1 kHz, I-cache, DWT cycle counter. Returns false if the HSE did not start
 * (the MCU then stays on HSI 64 MHz so SWD and the LEDs still work). */
bool system_clock_init(void);

uint32_t millis(void);
void delay_cycles(uint32_t cycles);
void delay_us(uint32_t us);
void delay_ms(uint32_t ms);
static inline uint32_t cycles_now(void) { return *(volatile uint32_t *)0xE0001004u; } /* DWT->CYCCNT */

void system_uid(uint32_t uid[3]);

#endif /* SYSTEM_H */
