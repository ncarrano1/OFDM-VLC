/*
 * USB application layer.
 *  - The vendor interface is a TinyUSB application class driver: it opens EP 0x01 OUT and EP 0x81 IN.
 *  - usb_app_task() keeps one OUT transfer (one 16 KB TX ring block) and one IN transfer (one 16 KB RX ring
 *    block) queued whenever the rings allow; completions hand the blocks back to stream.c.
 *  - Vendor control requests (protocol.h) are handled in tud_vendor_control_xfer_cb. A request that cannot be
 *    done is STALLed and its reason is kept for GET_STATUS.last_error.
 *  - If the host goes away (bus reset, unplug), TX and RX are stopped so the LEDs fall back to keep-alive.
 */
#include "usb_app.h"

#include <string.h>

#include "device/usbd_pvt.h"
#include "irq.h"
#include "log.h"
#include "protocol.h"
#include "sense.h"
#include "stm32h7xx.h"
#include "stream.h"
#include "system.h"
#include "tusb.h"
#include "ulpi_phy.h"

#define RHPORT BOARD_TUD_RHPORT

extern const uint8_t g_ms_os_20[];

static volatile bool s_configured;
static bool s_out_inflight, s_in_inflight;
static uint8_t s_last_error;
static ovlc_info_t s_info CFG_TUSB_MEM_SECTION CFG_TUSB_MEM_ALIGN;
static ovlc_status_t s_status CFG_TUSB_MEM_SECTION CFG_TUSB_MEM_ALIGN;

/* ---------------------------------------------------------------- class driver */
static void vlc_init(void) {}

static bool vlc_deinit(void) { return true; }

static void vlc_reset(uint8_t rhport)
{
    (void)rhport;
    if (s_out_inflight)
        tx_usb_unclaim();
    if (s_in_inflight)
        rx_usb_unclaim();
    s_out_inflight = s_in_inflight = false;
    if (s_configured) {
        s_configured = false;
        tx_stop();
        rx_stop();
        log_printf("USB reset/unconfigured: TX and RX stopped\r\n");
    }
}

static uint16_t vlc_open(uint8_t rhport, const tusb_desc_interface_t *itf, uint16_t max_len)
{
    TU_VERIFY(itf->bInterfaceClass == TUSB_CLASS_VENDOR_SPECIFIC, 0);
    const uint8_t *p = (const uint8_t *)itf;
    const uint8_t *end = p + max_len;
    uint16_t len = 0;
    unsigned opened = 0;
    while (p < end && opened < itf->bNumEndpoints) {
        len = (uint16_t)(len + tu_desc_len(p));
        p = tu_desc_next(p);
        if (p < end && tu_desc_type(p) == TUSB_DESC_ENDPOINT) {
            TU_VERIFY(usbd_edpt_open(rhport, (const tusb_desc_endpoint_t *)p), 0);
            opened++;
        }
    }
    len = (uint16_t)(len + tu_desc_len(p));
    s_configured = true;
    log_printf("USB configured, %s speed\r\n", tud_speed_get() == TUSB_SPEED_HIGH ? "high" : "full");
    return len;
}

static bool vlc_control_xfer_cb(uint8_t rhport, uint8_t stage, const tusb_control_request_t *request)
{
    (void)rhport;
    (void)stage;
    (void)request;
    return false;   /* class/interface requests: none (vendor requests go to tud_vendor_control_xfer_cb) */
}

static bool vlc_xfer_cb(uint8_t rhport, uint8_t ep_addr, xfer_result_t result, uint32_t xferred_bytes)
{
    (void)rhport;
    if (ep_addr == OVLC_EP_TX_OUT) {
        s_out_inflight = false;
        if (result == XFER_RESULT_SUCCESS)
            tx_usb_done(xferred_bytes);
        else
            tx_usb_unclaim();
    } else if (ep_addr == OVLC_EP_RX_IN) {
        s_in_inflight = false;
        if (result == XFER_RESULT_SUCCESS)
            rx_usb_done();
        else
            rx_usb_unclaim();
    }
    return true;
}

static const usbd_class_driver_t s_vlc_driver = {
    .name = "OFDM-VLC",
    .init = vlc_init,
    .deinit = vlc_deinit,
    .reset = vlc_reset,
    .open = vlc_open,
    .control_xfer_cb = vlc_control_xfer_cb,
    .xfer_cb = vlc_xfer_cb,
    .xfer_isr = NULL,
    .sof = NULL,
};

const usbd_class_driver_t *usbd_app_driver_get_cb(uint8_t *driver_count)
{
    *driver_count = 1;
    return &s_vlc_driver;
}

/* ---------------------------------------------------------------- vendor requests */
static void fill_info(void)
{
    memset(&s_info, 0, sizeof(s_info));
    s_info.magic = OVLC_INFO_MAGIC;
    s_info.proto_version = OVLC_PROTO_VERSION;
    s_info.fw_version = OVLC_FW_VERSION;
    uint32_t uid[3];
    system_uid(uid);
    memcpy(s_info.uid, uid, sizeof(uid));
    s_info.dev_id = g_clk.dev_id;
    s_info.rev_id = g_clk.rev_id;
    s_info.sysclk_hz = g_clk.sysclk_hz;
    s_info.timer_clk_hz = g_clk.timer_clk_hz;
    s_info.ulpi_clk_hz = g_phy.ulpi_clk_hz;
    s_info.usb_speed = usb_app_speed();
    s_info.div_min = (uint8_t)stream_div_min();
    s_info.div_max = (uint8_t)stream_div_max();
    s_info.boot_flags = (uint8_t)((g_clk.hse_ok ? OVLC_BOOT_HSE_OK : 0u) | (g_phy.clk_ok ? OVLC_BOOT_ULPI_CLK_OK : 0u) |
                                  (g_phy.core_reset_ok ? OVLC_BOOT_USB_CORE_OK : 0u) |
#ifdef OFDM_STANDALONE_TEST
                                  OVLC_BOOT_STANDALONE |
#endif
                                  (g_clk.cpu_480 ? OVLC_BOOT_CPU_480 : 0u));
    s_info.tx_block_bytes = OVLC_TX_BLOCK_BYTES;
    s_info.rx_block_bytes = OVLC_RX_BLOCK_BYTES;
    s_info.tx_blocks = OVLC_TX_BLOCKS;
    s_info.rx_blocks = OVLC_RX_BLOCKS;
    static const char build[] = __DATE__;   /* "Mmm dd yyyy" */
    memcpy(s_info.build, build, sizeof(build) < sizeof(s_info.build) ? sizeof(build) : sizeof(s_info.build));
}

static void fill_status(void)
{
    memset(&s_status, 0, sizeof(s_status));
    s_status.uptime_ms = millis();
    s_status.rate_hz = stream_rate_hz();
    s_status.flags = (uint16_t)((tx_is_on() ? OVLC_ST_TX_ON : 0u) | (tx_dma_running() ? OVLC_ST_TX_DMA : 0u) |
                                (tx_is_waking() ? OVLC_ST_TX_WAKING : 0u) | (rx_is_on() ? OVLC_ST_RX_ON : 0u) |
                                (usb_app_speed() == 2u ? OVLC_ST_HIGH_SPEED : 0u) |
#ifdef OFDM_STANDALONE_TEST
                                OVLC_ST_STANDALONE |
#endif
                                (rx_rising_edge() ? OVLC_ST_ADC_RISING : 0u));
    s_status.rate_div = (uint8_t)stream_divider();
    s_status.dac_phase = (uint8_t)tx_phase();
    s_status.tx_source = tx_source();
    s_status.tx_idle_code = tx_idle();
    s_status.power_class = g_sense.power_class;
    s_status.last_error = s_last_error;
    s_status.tx_blocks_in = g_tx_stats.blocks_in;
    s_status.tx_blocks_played = g_tx_stats.blocks_played;
    s_status.tx_underruns = g_tx_stats.underruns;
    s_status.rx_blocks_captured = g_rx_stats.captured;
    s_status.rx_blocks_sent = g_rx_stats.sent;
    s_status.rx_blocks_dropped = g_rx_stats.dropped;
    s_status.rx_dcmi_overruns = g_rx_stats.dcmi_overruns;
    s_status.dma_errors = g_tx_stats.dma_errors + g_rx_stats.dma_errors;
    s_status.pd_dc_mv = g_sense.pd_dc_mv;
    s_status.cc1_mv = g_sense.cc1_mv;
    s_status.cc2_mv = g_sense.cc2_mv;
}

static bool reply(uint8_t rhport, const tusb_control_request_t *req, int err)
{
    if (err != OVLC_OK) {
        s_last_error = (uint8_t)err;
        return false;                   /* STALL */
    }
    s_last_error = OVLC_OK;
    return tud_control_status(rhport, req);
}

bool tud_vendor_control_xfer_cb(uint8_t rhport, uint8_t stage, const tusb_control_request_t *req)
{
    if (stage != CONTROL_STAGE_SETUP)
        return true;
    if (req->bmRequestType_bit.direction == TUSB_DIR_IN) {
        switch (req->bRequest) {
        case OVLC_REQ_GET_INFO:
            fill_info();
            return tud_control_xfer(rhport, req, &s_info, sizeof(s_info));
        case OVLC_REQ_GET_STATUS:
            fill_status();
            return tud_control_xfer(rhport, req, &s_status, sizeof(s_status));
        case OVLC_REQ_MS_OS_20:
            if (req->wIndex == 7u)
                return tud_control_xfer(rhport, req, (void *)(uintptr_t)g_ms_os_20, 162u);
            break;
        default:
            break;
        }
        s_last_error = OVLC_ERR_REQUEST;
        return false;
    }
    switch (req->bRequest) {
    case OVLC_REQ_SET_RATE:
        return reply(rhport, req, stream_set_rate_khz(req->wValue));
    case OVLC_REQ_TX_START:
        return reply(rhport, req, tx_start((uint8_t)req->wValue, (uint16_t)(req->wIndex & 0xFFu),
                                           (req->wIndex & OVLC_TX_FORCE) != 0u));
    case OVLC_REQ_TX_STOP:
        tx_stop();
        return reply(rhport, req, OVLC_OK);
    case OVLC_REQ_RX_START:
        return reply(rhport, req, rx_start((req->wValue & 1u) != 0u));
    case OVLC_REQ_RX_STOP:
        rx_stop();
        return reply(rhport, req, OVLC_OK);
    case OVLC_REQ_SET_DAC_PHASE:
        return reply(rhport, req, tx_set_phase(req->wValue));
    case OVLC_REQ_SET_TX_IDLE:
        if (req->wValue > 255u)
            return reply(rhport, req, OVLC_ERR_RANGE);
        tx_set_idle((uint8_t)req->wValue);
        return reply(rhport, req, OVLC_OK);
    case OVLC_REQ_CLEAR_COUNTERS:
        memset((void *)&g_tx_stats, 0, sizeof(g_tx_stats));
        memset((void *)&g_rx_stats, 0, sizeof(g_rx_stats));
        return reply(rhport, req, OVLC_OK);
    default:
        return reply(rhport, req, OVLC_ERR_REQUEST);
    }
}

/* ---------------------------------------------------------------- device events */
void tud_mount_cb(void) { log_printf("USB mounted\r\n"); }

void tud_umount_cb(void)
{
    log_printf("USB unmounted\r\n");
    vlc_reset(RHPORT);
}

void tud_suspend_cb(bool remote_wakeup_en)
{
    (void)remote_wakeup_en;
    log_printf("USB suspended\r\n");
}

void tud_resume_cb(void) { log_printf("USB resumed\r\n"); }

void OTG_HS_IRQHandler(void) { tud_int_handler(RHPORT); }

/* TinyUSB time base (OPT_OS_NONE) */
uint32_t tusb_time_millis_api(void) { return millis(); }

/* ---------------------------------------------------------------- public */
void usb_app_init(void)
{
    NVIC_SetPriority(OTG_HS_IRQn, 6);
    /* EP 0x81 (RX samples) gets a double-depth TX FIFO; VBUS is not sensed by the core (bus-powered device:
     * B-session valid is forced, and the USB3300 reports VBUS over ULPI). */
    tud_configure_param_t cfg = { .dwc2 = { .bm_double_buffered = (uint16_t)(1u << (OVLC_EP_RX_IN & 0x0Fu)),
                                            .vbus_sensing = false } };
    tud_configure(RHPORT, TUD_CFGID_DWC2, &cfg);
    tusb_rhport_init_t dev_init = { .role = TUSB_ROLE_DEVICE, .speed = TUSB_SPEED_HIGH };
    tusb_init(RHPORT, &dev_init);
#ifdef OFDM_USB_FORCE_FS
    /* Bring-up fallback: keep the ULPI PHY but enumerate at full speed (DCFG.DSPD = 01). */
    USB_OTG_DeviceTypeDef *dev = (USB_OTG_DeviceTypeDef *)(USB1_OTG_HS_PERIPH_BASE + USB_OTG_DEVICE_BASE);
    tud_disconnect();
    dev->DCFG = (dev->DCFG & ~USB_OTG_DCFG_DSPD) | USB_OTG_DCFG_DSPD_0;
    tud_connect();
    log_printf("USB device stack started on OTG_HS (ULPI), forced full speed\r\n");
#else
    log_printf("USB device stack started on OTG_HS (ULPI)\r\n");
#endif
}

bool usb_app_configured(void) { return s_configured; }

uint8_t usb_app_speed(void)
{
    if (!tud_connected())
        return 0u;
    return tud_speed_get() == TUSB_SPEED_HIGH ? 2u : 1u;
}

void usb_app_task(void)
{
    tud_task();
    if (!s_configured)
        return;
    if (!s_out_inflight) {
        uint8_t *b = tx_usb_claim();
        if (b) {
            if (usbd_edpt_xfer(RHPORT, OVLC_EP_TX_OUT, b, OVLC_TX_BLOCK_BYTES, false))
                s_out_inflight = true;
            else
                tx_usb_unclaim();
        }
    }
    if (!s_in_inflight) {
        const uint8_t *b = rx_usb_claim();
        if (b) {
            if (usbd_edpt_xfer(RHPORT, OVLC_EP_RX_IN, (uint8_t *)(uintptr_t)b, OVLC_RX_BLOCK_BYTES, false))
                s_in_inflight = true;
            else
                rx_usb_unclaim();
        }
    }
}
