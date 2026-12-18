/* ADC1: received-light DC level (PD_DC, PA0) and the USB Type-C CC voltages (PA1, PA2). */
#ifndef SENSE_H
#define SENSE_H

#include <stdint.h>

typedef struct {
    uint16_t pd_dc_mv;     /* TIA output DC level: 1980 mV dark, lower = more light ((1980 - mV) / 4.7 = uA) */
    uint16_t cc1_mv;
    uint16_t cc2_mv;
    uint8_t power_class;   /* OVLC_PWR_* */
} sense_t;

extern volatile sense_t g_sense;

void sense_init(void);
void sense_measure_all(void);   /* blocking, ~1 ms: used at boot */
void sense_poll(void);          /* non-blocking round robin, call from the main loop */

#endif /* SENSE_H */
