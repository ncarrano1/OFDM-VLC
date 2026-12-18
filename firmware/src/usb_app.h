/* USB device: TinyUSB on OTG_HS, vendor protocol (protocol.h) and the sample streaming pump. */
#ifndef USB_APP_H
#define USB_APP_H

#include <stdbool.h>
#include <stdint.h>

void usb_app_init(void);
void usb_app_task(void);          /* main loop: tud_task() + queue bulk transfers */
bool usb_app_configured(void);
uint8_t usb_app_speed(void);      /* 1 = full speed, 2 = high speed, 0 = not connected */

#endif /* USB_APP_H */
