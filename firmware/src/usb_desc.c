/*
 * USB descriptors: one vendor-class interface with bulk EP 0x01 OUT (TX samples) and EP 0x81 IN (RX samples).
 * High-speed config with 512-byte bulk packets and a full-speed one with 64-byte packets (the USB3300 falls back
 * to full speed if high-speed chirp fails; streaming is then limited to ~1 MB/s, enough for bring-up tests).
 * bcdUSB 2.10 + a BOS with a Microsoft OS 2.0 descriptor set: Windows binds WinUSB without a driver install.
 * The serial number is the STM32 96-bit unique ID (24 hex digits), so two boards are told apart.
 */
#include <string.h>

#include "protocol.h"
#include "system.h"
#include "tusb.h"

#define WINUSB_GUID_UTF16 \
    '{', 0, '0', 0, 'F', 0, '5', 0, '9', 0, '9', 0, '1', 0, '9', 0, '7', 0, '-', 0, 'C', 0, 'C', 0, '4', 0, 'E', 0, \
    '-', 0, '5', 0, '3', 0, '4', 0, 'A', 0, '-', 0, 'A', 0, 'F', 0, 'D', 0, 'D', 0, '-', 0, '1', 0, '6', 0, 'D', 0, \
    'C', 0, '0', 0, '3', 0, '2', 0, '8', 0, '2', 0, 'E', 0, '0', 0, '4', 0, '}', 0, 0, 0, 0, 0

static const tusb_desc_device_t s_device = {
    .bLength = sizeof(tusb_desc_device_t),
    .bDescriptorType = TUSB_DESC_DEVICE,
    .bcdUSB = 0x0210,
    .bDeviceClass = 0x00,
    .bDeviceSubClass = 0x00,
    .bDeviceProtocol = 0x00,
    .bMaxPacketSize0 = CFG_TUD_ENDPOINT0_SIZE,
    .idVendor = OVLC_USB_VID,
    .idProduct = OVLC_USB_PID,
    .bcdDevice = OVLC_FW_VERSION,
    .iManufacturer = 1,
    .iProduct = 2,
    .iSerialNumber = 3,
    .bNumConfigurations = 1,
};

const uint8_t *tud_descriptor_device_cb(void) { return (const uint8_t *)&s_device; }

#define CONFIG_TOTAL_LEN (9u + 9u + 7u + 7u)
#define VLC_CONFIG(ep_size)                                                                                     \
    /* configuration: 1 interface, bus powered, 500 mA */                                                       \
    9, TUSB_DESC_CONFIGURATION, U16_TO_U8S_LE(CONFIG_TOTAL_LEN), 1, 1, 0, 0x80, 250,                            \
    /* interface 0: vendor specific, 2 endpoints, string 4 */                                                   \
    9, TUSB_DESC_INTERFACE, 0, 0, 2, TUSB_CLASS_VENDOR_SPECIFIC, 0x00, 0x00, 4,                                 \
    7, TUSB_DESC_ENDPOINT, OVLC_EP_TX_OUT, TUSB_XFER_BULK, U16_TO_U8S_LE(ep_size), 0,                           \
    7, TUSB_DESC_ENDPOINT, OVLC_EP_RX_IN, TUSB_XFER_BULK, U16_TO_U8S_LE(ep_size), 0

static const uint8_t s_config_hs[] = { VLC_CONFIG(512) };
static const uint8_t s_config_fs[] = { VLC_CONFIG(64) };
static uint8_t s_other_speed[CONFIG_TOTAL_LEN];

const uint8_t *tud_descriptor_configuration_cb(uint8_t index)
{
    (void)index;
    return tud_speed_get() == TUSB_SPEED_HIGH ? s_config_hs : s_config_fs;
}

static const tusb_desc_device_qualifier_t s_qualifier = {
    .bLength = sizeof(tusb_desc_device_qualifier_t),
    .bDescriptorType = TUSB_DESC_DEVICE_QUALIFIER,
    .bcdUSB = 0x0210,
    .bDeviceClass = 0x00,
    .bDeviceSubClass = 0x00,
    .bDeviceProtocol = 0x00,
    .bMaxPacketSize0 = CFG_TUD_ENDPOINT0_SIZE,
    .bNumConfigurations = 1,
    .bReserved = 0,
};

const uint8_t *tud_descriptor_device_qualifier_cb(void) { return (const uint8_t *)&s_qualifier; }

const uint8_t *tud_descriptor_other_speed_configuration_cb(uint8_t index)
{
    (void)index;
    memcpy(s_other_speed, tud_speed_get() == TUSB_SPEED_HIGH ? s_config_fs : s_config_hs, CONFIG_TOTAL_LEN);
    s_other_speed[1] = TUSB_DESC_OTHER_SPEED_CONFIG;
    return s_other_speed;
}

/* ---------------------------------------------------------------- BOS + Microsoft OS 2.0 */
#define MS_OS_20_LEN 162u
#define MS_SET_HEADER 0x00u
#define MS_COMPATIBLE_ID 0x03u
#define MS_REG_PROPERTY 0x04u

const uint8_t g_ms_os_20[MS_OS_20_LEN] = {
    /* set header: length, type, Windows 8.1+, total length */
    U16_TO_U8S_LE(10), U16_TO_U8S_LE(MS_SET_HEADER), U32_TO_U8S_LE(0x06030000), U16_TO_U8S_LE(MS_OS_20_LEN),
    /* compatible ID: WINUSB */
    U16_TO_U8S_LE(20), U16_TO_U8S_LE(MS_COMPATIBLE_ID), 'W', 'I', 'N', 'U', 'S', 'B', 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    /* registry property DeviceInterfaceGUIDs (REG_MULTI_SZ) */
    U16_TO_U8S_LE(132), U16_TO_U8S_LE(MS_REG_PROPERTY), U16_TO_U8S_LE(7), U16_TO_U8S_LE(42),
    'D', 0, 'e', 0, 'v', 0, 'i', 0, 'c', 0, 'e', 0, 'I', 0, 'n', 0, 't', 0, 'e', 0, 'r', 0, 'f', 0, 'a', 0, 'c', 0,
    'e', 0, 'G', 0, 'U', 0, 'I', 0, 'D', 0, 's', 0, 0, 0,
    U16_TO_U8S_LE(80), WINUSB_GUID_UTF16,
};
TU_VERIFY_STATIC(sizeof(g_ms_os_20) == MS_OS_20_LEN, "MS OS 2.0 descriptor length");

#define BOS_TOTAL_LEN (TUD_BOS_DESC_LEN + TUD_BOS_MICROSOFT_OS_DESC_LEN)
static const uint8_t s_bos[] = {
    TUD_BOS_DESCRIPTOR(BOS_TOTAL_LEN, 1),
    TUD_BOS_MS_OS_20_DESCRIPTOR(MS_OS_20_LEN, OVLC_REQ_MS_OS_20),
};

const uint8_t *tud_descriptor_bos_cb(void) { return s_bos; }

/* ---------------------------------------------------------------- strings */
static uint16_t s_str[40];

const uint16_t *tud_descriptor_string_cb(uint8_t index, uint16_t langid)
{
    (void)langid;
    static const char *const strings[] = { NULL, "ofdm_vlc", "OFDM-VLC light SDR", NULL, "OFDM-VLC samples" };
    char serial[25];
    const char *s;
    unsigned n = 0;
    if (index == 0) {
        s_str[1] = 0x0409;
        n = 1;
    } else {
        if (index == 3) {
            uint32_t uid[3];
            system_uid(uid);
            static const char hex[] = "0123456789ABCDEF";
            for (unsigned w = 0; w < 3u; w++)
                for (unsigned d = 0; d < 8u; d++)
                    serial[w * 8u + d] = hex[(uid[w] >> (28u - 4u * d)) & 0xFu];
            serial[24] = '\0';
            s = serial;
        } else if (index < sizeof(strings) / sizeof(strings[0])) {
            s = strings[index];
        } else {
            return NULL;
        }
        for (; s[n] && n < 39u; n++)
            s_str[1u + n] = (uint8_t)s[n];
    }
    s_str[0] = (uint16_t)((TUSB_DESC_STRING << 8) | (2u * n + 2u));
    return s_str;
}
