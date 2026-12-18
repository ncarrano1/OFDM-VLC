/*
 * ofdm_vlc rev A: STM32H750VBT6 (LQFP-100) pin map.
 *
 * Single source of truth for the firmware. Every row mirrors docs/pinout.md (checked against DS12556 Rev 8
 * Tables 7/8) and the KiCad netlist; tools/check_pins.py cross-checks this table against both.
 *
 * Columns: name, port letter, pin, mode, alternate function, output speed (0 low .. 3 very high),
 *          pull (NONE/UP/DOWN), initial output level.
 */
#ifndef BOARD_H
#define BOARD_H

#include "stm32h7xx.h"

#define BOARD_PINS(X)                                                                                  \
    /* USB 2.0 HS: OTG_HS ULPI to the USB3300 (AF10, very high speed) */                               \
    X(ULPI_CK,      A,  5, AF,  10, 3, NONE, 0)   /* 60 MHz from USB3300 CLKOUT */                     \
    X(ULPI_D0,      A,  3, AF,  10, 3, NONE, 0)                                                        \
    X(ULPI_D1,      B,  0, AF,  10, 3, NONE, 0)                                                        \
    X(ULPI_D2,      B,  1, AF,  10, 3, NONE, 0)                                                        \
    X(ULPI_D3,      B, 10, AF,  10, 3, NONE, 0)                                                        \
    X(ULPI_D4,      B, 11, AF,  10, 3, NONE, 0)                                                        \
    X(ULPI_D5,      B, 12, AF,  10, 3, NONE, 0)                                                        \
    X(ULPI_D6,      B, 13, AF,  10, 3, NONE, 0)                                                        \
    X(ULPI_D7,      B,  5, AF,  10, 3, NONE, 0)                                                        \
    X(ULPI_STP,     C,  0, AF,  10, 3, NONE, 0)                                                        \
    X(ULPI_DIR,     C,  2, AF,  10, 3, NONE, 0)   /* PC2_C pad: SYSCFG_PMCR.PC2SO must be 0 */        \
    X(ULPI_NXT,     C,  3, AF,  10, 3, NONE, 0)   /* PC3_C pad: SYSCFG_PMCR.PC3SO must be 0 */        \
    X(USB_PHY_RST,  E,  4, OUT,  0, 0, NONE, 1)   /* USB3300 RESET, active high: held until MCO1 runs */\
    /* Clock to the USB3300 */                                                                          \
    X(MCO1,         A,  8, AF,   0, 3, NONE, 0)   /* HSE 24 MHz /1 -> R7 33R -> USB3300 XI */          \
    /* TX: MS9708 DAC */                                                                                \
    X(DAC_D0,       D,  0, OUT,  0, 2, NONE, 0)   /* PD0..PD7 = GPIOD->ODR[7:0], one DMA byte write */ \
    X(DAC_D1,       D,  1, OUT,  0, 2, NONE, 0)                                                        \
    X(DAC_D2,       D,  2, OUT,  0, 2, NONE, 0)                                                        \
    X(DAC_D3,       D,  3, OUT,  0, 2, NONE, 0)                                                        \
    X(DAC_D4,       D,  4, OUT,  0, 2, NONE, 0)                                                        \
    X(DAC_D5,       D,  5, OUT,  0, 2, NONE, 0)                                                        \
    X(DAC_D6,       D,  6, OUT,  0, 2, NONE, 0)                                                        \
    X(DAC_D7,       D,  7, OUT,  0, 2, NONE, 0)                                                        \
    X(DAC_CLK,      E,  5, AF,   4, 3, NONE, 0)   /* TIM15_CH1 -> R11 33R -> MS9708 CLOCK */           \
    X(DAC_SLEEP,    C, 13, OUT,  0, 0, NONE, 1)   /* MS9708 SLEEP, high = power down (LEDs at keep-alive) */ \
    /* RX: MS9280 ADC on the DCMI (AF13). DCMI_Dn <- MS9280 bit, see docs/pinout.md bit swap */        \
    X(ADC_CLK,      D, 12, AF,   2, 3, NONE, 0)   /* TIM4_CH1 -> R12 33R -> MS9280 CLK and PA6 */       \
    X(DCMI_PIXCLK,  A,  6, AF,  13, 0, NONE, 0)   /* same net as ADC_CLK */                             \
    X(DCMI_D0,      C,  6, AF,  13, 0, NONE, 0)   /* <- MS9280 D9 */                                   \
    X(DCMI_D1,      C,  7, AF,  13, 0, NONE, 0)   /* <- D8 */                                          \
    X(DCMI_D2,      C,  8, AF,  13, 0, NONE, 0)   /* <- D7 */                                          \
    X(DCMI_D3,      C,  9, AF,  13, 0, NONE, 0)   /* <- D6 */                                          \
    X(DCMI_D4,      C, 11, AF,  13, 0, NONE, 0)   /* <- D4 */                                          \
    X(DCMI_D5,      B,  6, AF,  13, 0, NONE, 0)   /* <- D0 */                                          \
    X(DCMI_D6,      B,  8, AF,  13, 0, NONE, 0)   /* <- D1 */                                          \
    X(DCMI_D7,      B,  9, AF,  13, 0, NONE, 0)   /* <- D2 */                                          \
    X(DCMI_D8,      C, 10, AF,  13, 0, NONE, 0)   /* <- D5 */                                          \
    X(DCMI_D9,      C, 12, AF,  13, 0, NONE, 0)   /* <- D3 */                                          \
    X(DCMI_VSYNC,   B,  7, AF,  13, 0, NONE, 0)   /* driven by RX_GATE (PB4) */                         \
    X(DCMI_HSYNC,   A,  4, AF,  13, 0, NONE, 0)   /* 10 k pull-down R8: held at the data-valid level */ \
    X(RX_GATE,      B,  4, OUT,  0, 0, NONE, 1)   /* -> PB7: high = VSYNC active (blanking) */          \
    X(ADC_STBY,     E,  6, OUT,  0, 0, NONE, 0)   /* MS9280 STBY, low = running (10 k pull-down R67) */ \
    /* Analog inputs (ADC1) */                                                                          \
    X(PD_DC,        A,  0, AN,   0, 0, NONE, 0)   /* ADC1_INP16: TIA DC level, received power */        \
    X(USB_CC1,      A,  1, AN,   0, 0, NONE, 0)   /* ADC1_INP17: Type-C CC1 across 5.1 k Rd */          \
    X(USB_CC2,      A,  2, AN,   0, 0, NONE, 0)   /* ADC12_INP14: Type-C CC2 */                         \
    /* Status LEDs (GPIO -> 1 k -> LED -> GND: active high) */                                          \
    X(LED1,         E,  2, OUT,  0, 0, NONE, 1)   /* status / heartbeat */                              \
    X(LED2,         E,  3, OUT,  0, 0, NONE, 1)   /* USB link / streaming activity */

/* Pins the firmware never reconfigures (listed so tools/check_pins.py sees every used pad):
 *   PA13 SWDIO (J2 pin 4), PA14 SWCLK (J2 pin 2), NRST (J2 pin 1), BOOT0 (10 k pull-down), PH0/PH1 HSE crystal.
 * Nick's SWD header J2 (2x5 1.27 mm): 1 NRST, 2 SWCLK, 3 NC, 4 SWDIO, 5 GND, 6 GND, 7 3V3, 8 3V3, 9 NC, 10 NC.
 * This is NOT the ARM 10-pin Cortex Debug layout: use a custom cable (firmware/README.md). */

/* ADC1 channels */
#define ADC_CH_PD_DC   16u
#define ADC_CH_CC1     17u
#define ADC_CH_CC2     14u

/* DMA assignment (DMAMUX1 request IDs from RM0433 Table 121 / stm32h7xx DMA_REQUEST_*) */
#define DMAREQ_TIM15_UP  106u   /* DMA1 stream 0 = DMAMUX1 channel 0: DAC byte writes */
#define DMAREQ_DCMI      75u    /* DMA2 stream 1 = DMAMUX1 channel 9: DCMI -> RAM */

/* Pin handles generated from the table: PIN_<name>_PORT, PIN_<name>_PIN */
#define GPIO_PORT_OF(letter) GPIO##letter
#define BOARD_PIN_ENUM(name, port, pin, mode, af, speed, pull, init) PINIDX_##name,
enum { BOARD_PINS(BOARD_PIN_ENUM) PINIDX_COUNT };
#undef BOARD_PIN_ENUM

#define PIN_PORT(name)   (board_pin_port(PINIDX_##name))
#define PIN_NUM(name)    (board_pin_num(PINIDX_##name))
#define PIN_SET(name)    (PIN_PORT(name)->BSRR = 1u << PIN_NUM(name))
#define PIN_CLR(name)    (PIN_PORT(name)->BSRR = 1u << (PIN_NUM(name) + 16u))
#define PIN_READ(name)   ((PIN_PORT(name)->IDR >> PIN_NUM(name)) & 1u)

GPIO_TypeDef *board_pin_port(unsigned idx);
unsigned board_pin_num(unsigned idx);
void board_gpio_init(void);
void board_gpio_set_af(unsigned idx, unsigned af);

#endif /* BOARD_H */
