/* TinyUSB configuration: device only, OTG_HS (rhport 1) with the external USB3300 ULPI PHY, high speed. */
#ifndef TUSB_CONFIG_H
#define TUSB_CONFIG_H

#define CFG_TUSB_MCU               OPT_MCU_STM32H7
#define CFG_TUSB_OS                OPT_OS_NONE
#ifndef CFG_TUSB_DEBUG
#define CFG_TUSB_DEBUG             0
#endif

#define BOARD_TUD_RHPORT           1          /* OTG_HS = USB1_OTG_HS */
#define CFG_TUD_ENABLED            1
/* Always high-speed capable: TinyUSB then drives the ULPI PHY. (Limiting this to full speed would select the H7's
 * internal FS PHY, whose pins are not wired.) OFDM_USB_FORCE_FS instead sets DCFG.DSPD = "full speed on the HS PHY"
 * in usb_app_init(). */
#define CFG_TUD_MAX_SPEED          OPT_MODE_HIGH_SPEED

/* Slave mode (CPU copies FIFO data). Set OFDM_USB_DWC2_DMA to use the OTG_HS internal DMA instead:
 * every buffer is in AXI SRAM, which that DMA can reach, and the D-cache is off, so no cache maintenance. */
#ifdef OFDM_USB_DWC2_DMA
#define CFG_TUD_DWC2_DMA_ENABLE    1
#else
#define CFG_TUD_DWC2_DMA_ENABLE    0
#endif

/* TinyUSB's own buffers go to AXI SRAM too (DTCM is invisible to the USB DMA). */
#define CFG_TUSB_MEM_SECTION       __attribute__((section(".axisram_bss")))
#define CFG_TUSB_MEM_ALIGN         __attribute__((aligned(32)))

#define CFG_TUD_ENDPOINT0_SIZE     64

/* No built-in classes: the vendor interface is an application class driver (usb_app.c). */
#define CFG_TUD_CDC                0
#define CFG_TUD_MSC                0
#define CFG_TUD_HID                0
#define CFG_TUD_MIDI               0
#define CFG_TUD_VENDOR             0

#endif /* TUSB_CONFIG_H */
