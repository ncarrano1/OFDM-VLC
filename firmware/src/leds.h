/*
 * Status LEDs (both red 0603, active high).
 *   LED1 (PE2) status:  short blink every second = running normally
 *                       fast blink (4 Hz)        = a boot check failed (HSE/PLL, or the OTG core reset: no ULPI clock): see the RTT log
 *   LED2 (PE3) link:    off = USB not configured, on = enumerated, flickers = samples streaming
 *   Both on            = boot lamp test (first 300 ms) / both alternating = CPU fault (HardFault etc.)
 */
#ifndef LEDS_H
#define LEDS_H

#include <stdbool.h>
#include <stdint.h>

void leds_poll(bool error, bool usb_configured, uint32_t activity_counter);
void leds_fault_loop(void) __attribute__((noreturn));

#endif /* LEDS_H */
