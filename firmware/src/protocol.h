/*
 * ofdm_vlc USB protocol: firmware <-> host.
 *
 * This header is the single definition of the wire protocol. host/ofdm_vlc/protocol.py mirrors it, and
 * host/tests/test_protocol.py parses this file to check that every constant and struct size still match.
 *
 * Device: USB 2.0 High-Speed, one vendor-class interface (class 0xFF), two bulk endpoints.
 *   EP 0x01 OUT  TX samples, host -> board: one uint8 MS9708 DAC code per sample.
 *   EP 0x81 IN   RX samples, board -> host: one little-endian uint16 per sample, in blocks of
 *                OVLC_RX_BLOCK_BYTES. Bits 9:0 hold the raw DCMI word (the MS9280 bits in the board's
 *                swapped order, see docs/pinout.md; the host undoes it with a 1024-entry LUT).
 *                The FIRST sample of every block also carries a tag:
 *                  bits 14:10  block sequence number, mod 32 (counts every block of capture time,
 *                              including blocks the board had to drop, so a jump shows a gap)
 *                  bit  15     discontinuity: samples were lost just before this block
 *                Bits 15:10 of every other sample are zero.
 *   EP0 vendor requests below (bmRequestType 0x40 for OUT/no data, 0xC0 for IN, recipient device).
 *   A request that cannot be done is STALLed; GET_STATUS.last_error then says why.
 */
#ifndef OVLC_PROTOCOL_H
#define OVLC_PROTOCOL_H

#include <stdint.h>

#define OVLC_USB_VID            0x1209u   /* pid.codes */
#define OVLC_USB_PID            0x0001u   /* pid.codes test PID: private testing only */
#define OVLC_PROTO_VERSION      1u
#define OVLC_FW_VERSION         0x0100u   /* 1.0 */
#define OVLC_INFO_MAGIC         0x434C564Fu /* "OVLC" little-endian */

#define OVLC_EP_TX_OUT          0x01u
#define OVLC_EP_RX_IN           0x81u
#define OVLC_TX_BLOCK_BYTES     16384u    /* DAC samples per TX ring block (1 byte each) */
#define OVLC_RX_BLOCK_BYTES     16384u    /* 8192 ADC samples per RX block (2 bytes each) */
#define OVLC_TX_BLOCKS          8u        /* TX ring depth: 13 ms at 10 MSPS */
#define OVLC_RX_BLOCKS          16u       /* RX ring depth: 13 ms at 10 MSPS */

#define OVLC_RATE_MIN_KHZ       5000u
#define OVLC_RATE_MAX_KHZ       20000u
#define OVLC_RATE_DEFAULT_KHZ   10000u

/* Vendor requests (bRequest) */
#define OVLC_REQ_GET_INFO       0x01u  /* IN  64 B ovlc_info_t */
#define OVLC_REQ_GET_STATUS     0x02u  /* IN  64 B ovlc_status_t */
#define OVLC_REQ_SET_RATE       0x10u  /* wValue = sample rate in kHz (5000..20000); TX and RX must be off */
#define OVLC_REQ_TX_START       0x11u  /* wValue = OVLC_TX_SRC_*, wIndex = param | OVLC_TX_FORCE */
#define OVLC_REQ_TX_STOP        0x12u
#define OVLC_REQ_RX_START       0x13u  /* wValue bit 0: 1 = DCMI samples on the rising ADC_CLK edge */
#define OVLC_REQ_RX_STOP        0x14u
#define OVLC_REQ_SET_DAC_PHASE  0x15u  /* wValue = TIM15 ticks from the DMA write to the DAC latch edge, 0 = auto */
#define OVLC_REQ_SET_TX_IDLE    0x16u  /* wValue = DAC code played between bursts and on underrun (0..255) */
#define OVLC_REQ_CLEAR_COUNTERS 0x17u
#define OVLC_REQ_MS_OS_20       0x7Eu  /* Microsoft OS 2.0 descriptor set (wIndex 7): WinUSB on Windows */

/* TX sources (OVLC_REQ_TX_START wValue) */
#define OVLC_TX_SRC_USB         0u     /* stream from EP 0x01 */
#define OVLC_TX_SRC_RAMP        1u     /* sawtooth 0..255, period 256 samples */
#define OVLC_TX_SRC_CONST       2u     /* constant code = param[7:0] */
#define OVLC_TX_SRC_TONE        3u     /* sine around code 128, +-100 codes, period = param[7:0] samples (power of 2, 4..128) */
#define OVLC_TX_SRC_SQUARE      4u     /* 0x00 / 0xFF alternating every sample: DAC bus timing check */
#define OVLC_TX_FORCE           0x8000u /* wIndex bit 15: start even if the host did not advertise >= 1.5 A */

/* Errors (ovlc_status_t.last_error) */
#define OVLC_OK                 0u
#define OVLC_ERR_BUSY           1u     /* TX or RX running */
#define OVLC_ERR_RANGE          2u     /* argument out of range */
#define OVLC_ERR_POWER          3u     /* TX refused: host advertises < 1.5 A (use OVLC_TX_FORCE to override) */
#define OVLC_ERR_REQUEST        4u     /* unknown request */

/* Power class from the Type-C CC voltage across the 5.1 k Rd */
#define OVLC_PWR_UNKNOWN        0u     /* no Rp seen on either CC pin */
#define OVLC_PWR_DEFAULT        1u     /* default USB power, 500 mA */
#define OVLC_PWR_1A5            2u
#define OVLC_PWR_3A0            3u

/* ovlc_info_t.boot_flags */
#define OVLC_BOOT_HSE_OK        0x01u
#define OVLC_BOOT_ULPI_CLK_OK   0x02u  /* ULPI CLK measured within 1 % of 60 MHz */
#define OVLC_BOOT_USB_CORE_OK   0x04u  /* OTG_HS core reset completed (needs the PHY clock) */
#define OVLC_BOOT_STANDALONE    0x08u  /* built with OFDM_STANDALONE_TEST */
#define OVLC_BOOT_CPU_480       0x10u  /* rev V part at 480 MHz (else rev Y at 400 MHz) */

/* ovlc_status_t.flags */
#define OVLC_ST_TX_ON           0x0001u /* TX enabled (any source) */
#define OVLC_ST_TX_DMA          0x0002u /* DAC samples flowing */
#define OVLC_ST_TX_WAKING       0x0004u /* DAC waking from sleep */
#define OVLC_ST_RX_ON           0x0008u
#define OVLC_ST_HIGH_SPEED      0x0010u
#define OVLC_ST_ADC_RISING      0x0020u
#define OVLC_ST_STANDALONE      0x0040u

#define OVLC_INFO_SIZE          64u
#define OVLC_STATUS_SIZE        64u

typedef struct __attribute__((packed)) {
    uint32_t magic;            /*  0 OVLC_INFO_MAGIC */
    uint16_t proto_version;    /*  4 */
    uint16_t fw_version;       /*  6 0xMMmm */
    uint32_t uid[3];           /*  8 STM32 96-bit unique ID */
    uint16_t dev_id;           /* 20 DBGMCU_IDCODE[11:0], 0x450 */
    uint16_t rev_id;           /* 22 DBGMCU_IDCODE[31:16]: 0x1003 rev Y, 0x2003 rev V */
    uint32_t sysclk_hz;        /* 24 */
    uint32_t timer_clk_hz;     /* 28 TIM4 / TIM15 kernel clock */
    uint32_t ulpi_clk_hz;      /* 32 ULPI CLK measured at boot, 0 = none */
    uint8_t  usb_speed;        /* 36 1 = full speed, 2 = high speed */
    uint8_t  div_min;          /* 37 smallest sample-rate divider (fastest rate) */
    uint8_t  div_max;          /* 38 */
    uint8_t  boot_flags;       /* 39 OVLC_BOOT_* */
    uint16_t tx_block_bytes;   /* 40 */
    uint16_t rx_block_bytes;   /* 42 */
    uint8_t  tx_blocks;        /* 44 */
    uint8_t  rx_blocks;        /* 45 */
    uint16_t reserved;         /* 46 */
    char     build[16];        /* 48 build date, NUL padded */
} ovlc_info_t;

typedef struct __attribute__((packed)) {
    uint32_t uptime_ms;          /*  0 */
    uint32_t rate_hz;            /*  4 actual sample rate = timer_clk_hz / rate_div */
    uint16_t flags;              /*  8 OVLC_ST_* */
    uint8_t  rate_div;           /* 10 */
    uint8_t  dac_phase;          /* 11 TIM15 ticks, DMA write -> DAC_CLK rising edge */
    uint8_t  tx_source;          /* 12 OVLC_TX_SRC_* */
    uint8_t  tx_idle_code;       /* 13 */
    uint8_t  power_class;        /* 14 OVLC_PWR_* */
    uint8_t  last_error;         /* 15 OVLC_ERR_* */
    uint32_t tx_blocks_in;       /* 16 TX blocks received over USB */
    uint32_t tx_blocks_played;   /* 20 */
    uint32_t tx_underruns;       /* 24 idle blocks played while streaming */
    uint32_t rx_blocks_captured; /* 28 */
    uint32_t rx_blocks_sent;     /* 32 */
    uint32_t rx_blocks_dropped;  /* 36 RX ring full: host not reading fast enough */
    uint32_t rx_dcmi_overruns;   /* 40 */
    uint32_t dma_errors;         /* 44 TX + RX DMA transfer errors */
    uint16_t pd_dc_mv;           /* 48 TIA DC output on PA0 (received light; 1980 mV = dark) */
    uint16_t cc1_mv;             /* 50 */
    uint16_t cc2_mv;             /* 52 */
    uint16_t reserved[5];        /* 54 */
} ovlc_status_t;

#ifndef __cplusplus
_Static_assert(sizeof(ovlc_info_t) == OVLC_INFO_SIZE, "ovlc_info_t size");
_Static_assert(sizeof(ovlc_status_t) == OVLC_STATUS_SIZE, "ovlc_status_t size");
#endif

#endif /* OVLC_PROTOCOL_H */
