#include "leds.h"

#include "board.h"
#include "system.h"

static uint32_t s_last_activity, s_activity_until;

void leds_poll(bool error, bool usb_configured, uint32_t activity_counter)
{
    uint32_t t = millis();
    if (t < 300u) {                       /* lamp test */
        PIN_SET(LED1);
        PIN_SET(LED2);
        return;
    }
    bool led1 = error ? ((t / 125u) & 1u) : ((t % 1000u) < 80u);
    if (led1)
        PIN_SET(LED1);
    else
        PIN_CLR(LED1);

    if (activity_counter != s_last_activity) {
        s_last_activity = activity_counter;
        s_activity_until = t + 60u;
    }
    bool led2 = usb_configured;
    if ((int32_t)(s_activity_until - t) > 0)
        led2 = ((t / 30u) & 1u) != 0u;    /* flicker while streaming */
    if (led2)
        PIN_SET(LED2);
    else
        PIN_CLR(LED2);
}

void leds_fault_loop(void)
{
    for (;;) {
        PIN_SET(LED1);
        PIN_CLR(LED2);
        for (volatile uint32_t i = 0; i < 4000000u; i++) {
        }
        PIN_CLR(LED1);
        PIN_SET(LED2);
        for (volatile uint32_t i = 0; i < 4000000u; i++) {
        }
    }
}
