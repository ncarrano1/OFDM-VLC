/* USB3300 bring-up: reference clock, reset, ULPI pad switches, clock check, OTG_HS core reset check. */
#ifndef ULPI_PHY_H
#define ULPI_PHY_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t ulpi_clk_hz;   /* measured on PA5 with TIM2_ETR, 0 = no clock */
    bool clk_ok;            /* within 1 % of 60 MHz */
    bool core_reset_ok;     /* OTG_HS soft reset finished (it cannot without the PHY clock) */
} ulpi_phy_status_t;

extern ulpi_phy_status_t g_phy;

/* Close the PC2_C/PC3_C analog switches (ULPI DIR/NXT), enable the OTG_HS + ULPI clocks, release the USB3300
 * reset (MCO1 is already running), wait for CLKOUT, measure it and try an OTG core reset with a timeout.
 * Returns true when the USB stack can be started safely (core_reset_ok). */
bool ulpi_phy_start(void);

#endif /* ULPI_PHY_H */
