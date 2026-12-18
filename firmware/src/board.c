/* GPIO configuration generated from the BOARD_PINS table in board.h. */
#include "board.h"

enum { MODE_IN = 0u, MODE_OUT = 1u, MODE_AF = 2u, MODE_AN = 3u };
enum { PULL_NONE = 0u, PULL_UP = 1u, PULL_DOWN = 2u };

typedef struct {
    GPIO_TypeDef *port;
    uint8_t pin, mode, af, speed, pull, init;
} pin_cfg_t;

#define BOARD_PIN_CFG(name, port_, pin_, mode_, af_, speed_, pull_, init_) \
    { GPIO##port_, pin_, MODE_##mode_, af_, speed_, PULL_##pull_, init_ },
static const pin_cfg_t s_pins[PINIDX_COUNT] = { BOARD_PINS(BOARD_PIN_CFG) };
#undef BOARD_PIN_CFG

GPIO_TypeDef *board_pin_port(unsigned idx) { return s_pins[idx].port; }
unsigned board_pin_num(unsigned idx) { return s_pins[idx].pin; }

void board_gpio_set_af(unsigned idx, unsigned af)
{
    const pin_cfg_t *p = &s_pins[idx];
    volatile uint32_t *afr = &p->port->AFR[p->pin >> 3];
    unsigned sh = (p->pin & 7u) * 4u;
    *afr = (*afr & ~(0xFu << sh)) | ((af & 0xFu) << sh);
}

static void pin_apply(const pin_cfg_t *p)
{
    GPIO_TypeDef *g = p->port;
    unsigned n = p->pin, sh2 = n * 2u;
    if (p->mode == MODE_OUT)  /* set the level before the pin starts driving */
        g->BSRR = p->init ? (1u << n) : (1u << (n + 16u));
    g->OTYPER &= ~(1u << n);                                           /* push-pull */
    g->OSPEEDR = (g->OSPEEDR & ~(3u << sh2)) | ((uint32_t)p->speed << sh2);
    g->PUPDR = (g->PUPDR & ~(3u << sh2)) | ((uint32_t)p->pull << sh2);
    if (p->mode == MODE_AF) {
        volatile uint32_t *afr = &g->AFR[n >> 3];
        unsigned sh4 = (n & 7u) * 4u;
        *afr = (*afr & ~(0xFu << sh4)) | ((uint32_t)p->af << sh4);
    }
    g->MODER = (g->MODER & ~(3u << sh2)) | ((uint32_t)p->mode << sh2);
}

void board_gpio_init(void)
{
    RCC->AHB4ENR |= RCC_AHB4ENR_GPIOAEN | RCC_AHB4ENR_GPIOBEN | RCC_AHB4ENR_GPIOCEN | RCC_AHB4ENR_GPIODEN |
                    RCC_AHB4ENR_GPIOEEN | RCC_AHB4ENR_GPIOHEN;
    (void)RCC->AHB4ENR;
    for (unsigned i = 0; i < PINIDX_COUNT; i++)
        pin_apply(&s_pins[i]);
}
