"""USB wire protocol shared with the firmware.

Mirrors firmware/src/protocol.h exactly; tests/test_protocol.py parses that header and checks every constant
and struct size against this module. Also holds the RX sample-format helpers: the ADC<->DCMI bit-order LUTs
(the board wires the MS9280 bits to the DCMI in a swapped order, docs/pinout.md) and the RX block-tag decoder.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import List, Tuple

import numpy as np

# ---------------------------------------------------------------- constants (protocol.h)
USB_VID = 0x1209
USB_PID = 0x0001
PROTO_VERSION = 1
FW_VERSION = 0x0100
INFO_MAGIC = 0x434C564F

EP_TX_OUT = 0x01
EP_RX_IN = 0x81
TX_BLOCK_BYTES = 16384
RX_BLOCK_BYTES = 16384
RX_BLOCK_SAMPLES = RX_BLOCK_BYTES // 2
TX_BLOCKS = 8
RX_BLOCKS = 16

RATE_MIN_KHZ = 5000
RATE_MAX_KHZ = 20000
RATE_DEFAULT_KHZ = 10000

REQ_GET_INFO = 0x01
REQ_GET_STATUS = 0x02
REQ_SET_RATE = 0x10
REQ_TX_START = 0x11
REQ_TX_STOP = 0x12
REQ_RX_START = 0x13
REQ_RX_STOP = 0x14
REQ_SET_DAC_PHASE = 0x15
REQ_SET_TX_IDLE = 0x16
REQ_CLEAR_COUNTERS = 0x17
REQ_MS_OS_20 = 0x7E

TX_SRC_USB = 0
TX_SRC_RAMP = 1
TX_SRC_CONST = 2
TX_SRC_TONE = 3
TX_SRC_SQUARE = 4
TX_FORCE = 0x8000
TX_SRC_NAMES = {TX_SRC_USB: "usb", TX_SRC_RAMP: "ramp", TX_SRC_CONST: "const",
                TX_SRC_TONE: "tone", TX_SRC_SQUARE: "square"}

OK = 0
ERR_BUSY = 1
ERR_RANGE = 2
ERR_POWER = 3
ERR_REQUEST = 4
ERR_NAMES = {OK: "ok", ERR_BUSY: "busy (TX or RX running)", ERR_RANGE: "argument out of range",
             ERR_POWER: "host advertises < 1.5 A (use force)", ERR_REQUEST: "unknown request"}

PWR_UNKNOWN = 0
PWR_DEFAULT = 1
PWR_1A5 = 2
PWR_3A0 = 3
PWR_NAMES = {PWR_UNKNOWN: "unknown (no Rp)", PWR_DEFAULT: "default USB (500 mA)",
             PWR_1A5: "1.5 A", PWR_3A0: "3.0 A"}

BOOT_HSE_OK = 0x01
BOOT_ULPI_CLK_OK = 0x02
BOOT_USB_CORE_OK = 0x04
BOOT_STANDALONE = 0x08
BOOT_CPU_480 = 0x10

ST_TX_ON = 0x0001
ST_TX_DMA = 0x0002
ST_TX_WAKING = 0x0004
ST_RX_ON = 0x0008
ST_HIGH_SPEED = 0x0010
ST_ADC_RISING = 0x0020
ST_STANDALONE = 0x0040

INFO_SIZE = 64
STATUS_SIZE = 64

_INFO_FMT = "<IHH3IHHIIIBBBBHHBBH16s"
_STATUS_FMT = "<IIH6B8I3H5H"
assert struct.calcsize(_INFO_FMT) == INFO_SIZE
assert struct.calcsize(_STATUS_FMT) == STATUS_SIZE

# bmRequestType for vendor requests to the device
RT_VENDOR_OUT = 0x40
RT_VENDOR_IN = 0xC0


@dataclass
class DeviceInfo:
    magic: int
    proto_version: int
    fw_version: int
    uid: Tuple[int, int, int]
    dev_id: int
    rev_id: int
    sysclk_hz: int
    timer_clk_hz: int
    ulpi_clk_hz: int
    usb_speed: int
    div_min: int
    div_max: int
    boot_flags: int
    tx_block_bytes: int
    rx_block_bytes: int
    tx_blocks: int
    rx_blocks: int
    build: str

    @classmethod
    def unpack(cls, raw: bytes) -> "DeviceInfo":
        if len(raw) < INFO_SIZE:
            raise ValueError(f"GET_INFO returned {len(raw)} bytes, expected {INFO_SIZE}")
        v = struct.unpack(_INFO_FMT, bytes(raw[:INFO_SIZE]))
        info = cls(magic=v[0], proto_version=v[1], fw_version=v[2], uid=(v[3], v[4], v[5]), dev_id=v[6],
                   rev_id=v[7], sysclk_hz=v[8], timer_clk_hz=v[9], ulpi_clk_hz=v[10], usb_speed=v[11],
                   div_min=v[12], div_max=v[13], boot_flags=v[14], tx_block_bytes=v[15], rx_block_bytes=v[16],
                   tx_blocks=v[17], rx_blocks=v[18], build=v[20].split(b"\0", 1)[0].decode("ascii", "replace"))
        if info.magic != INFO_MAGIC:
            raise ValueError(f"bad GET_INFO magic 0x{info.magic:08X}")
        return info

    def pack(self) -> bytes:
        return struct.pack(_INFO_FMT, self.magic, self.proto_version, self.fw_version, *self.uid, self.dev_id,
                           self.rev_id, self.sysclk_hz, self.timer_clk_hz, self.ulpi_clk_hz, self.usb_speed,
                           self.div_min, self.div_max, self.boot_flags, self.tx_block_bytes, self.rx_block_bytes,
                           self.tx_blocks, self.rx_blocks, 0, self.build.encode("ascii")[:16])

    @property
    def serial(self) -> str:
        """Same string as the USB serial-number descriptor: the 96-bit UID as 24 hex digits."""
        return "".join(f"{w:08X}" for w in self.uid)

    @property
    def speed_name(self) -> str:
        return {1: "full speed (12 Mb/s)", 2: "high speed (480 Mb/s)"}.get(self.usb_speed, "unknown")

    def describe(self) -> List[str]:
        rev = {0x1003: "Y", 0x2003: "V"}.get(self.rev_id, f"0x{self.rev_id:04X}")
        flags = [n for b, n in ((BOOT_HSE_OK, "HSE"), (BOOT_ULPI_CLK_OK, "ULPI clock"),
                                (BOOT_USB_CORE_OK, "USB core"), (BOOT_STANDALONE, "standalone build"),
                                (BOOT_CPU_480, "480 MHz")) if self.boot_flags & b]
        return [
            f"firmware      {self.fw_version >> 8}.{self.fw_version & 0xFF} (protocol {self.proto_version}), built {self.build}",
            f"serial        {self.serial}",
            f"MCU           dev 0x{self.dev_id:03X} rev {rev}, SYSCLK {self.sysclk_hz / 1e6:.0f} MHz, "
            f"timers {self.timer_clk_hz / 1e6:.0f} MHz",
            f"USB           {self.speed_name}, ULPI clock measured {self.ulpi_clk_hz / 1e6:.3f} MHz",
            f"boot checks   {', '.join(flags) if flags else 'none passed'}",
            f"sample rates  {self.timer_clk_hz / self.div_max / 1e6:.2f} .. {self.timer_clk_hz / self.div_min / 1e6:.2f} MSPS "
            f"(divider {self.div_min}..{self.div_max})",
            f"rings         TX {self.tx_blocks} x {self.tx_block_bytes} B, RX {self.rx_blocks} x {self.rx_block_bytes} B",
        ]


@dataclass
class DeviceStatus:
    uptime_ms: int
    rate_hz: int
    flags: int
    rate_div: int
    dac_phase: int
    tx_source: int
    tx_idle_code: int
    power_class: int
    last_error: int
    tx_blocks_in: int
    tx_blocks_played: int
    tx_underruns: int
    rx_blocks_captured: int
    rx_blocks_sent: int
    rx_blocks_dropped: int
    rx_dcmi_overruns: int
    dma_errors: int
    pd_dc_mv: int
    cc1_mv: int
    cc2_mv: int

    @classmethod
    def unpack(cls, raw: bytes) -> "DeviceStatus":
        if len(raw) < STATUS_SIZE:
            raise ValueError(f"GET_STATUS returned {len(raw)} bytes, expected {STATUS_SIZE}")
        v = struct.unpack(_STATUS_FMT, bytes(raw[:STATUS_SIZE]))
        return cls(*v[:20])

    def pack(self) -> bytes:
        return struct.pack(_STATUS_FMT, self.uptime_ms, self.rate_hz, self.flags, self.rate_div, self.dac_phase,
                           self.tx_source, self.tx_idle_code, self.power_class, self.last_error, self.tx_blocks_in,
                           self.tx_blocks_played, self.tx_underruns, self.rx_blocks_captured, self.rx_blocks_sent,
                           self.rx_blocks_dropped, self.rx_dcmi_overruns, self.dma_errors, self.pd_dc_mv,
                           self.cc1_mv, self.cc2_mv, 0, 0, 0, 0, 0)

    @property
    def tx_on(self) -> bool:
        return bool(self.flags & ST_TX_ON)

    @property
    def rx_on(self) -> bool:
        return bool(self.flags & ST_RX_ON)

    @property
    def photocurrent_ua(self) -> float:
        """Estimated DC photocurrent (signal + ambient) from the TIA DC level: (1.98 V - V) / 4.7 k."""
        return max(0.0, (1980.0 - self.pd_dc_mv) / 4.7)

    def describe(self) -> List[str]:
        names = [n for b, n in ((ST_TX_ON, "TX on"), (ST_TX_DMA, "DAC streaming"), (ST_TX_WAKING, "DAC waking"),
                                (ST_RX_ON, "RX on"), (ST_HIGH_SPEED, "high speed"),
                                (ST_ADC_RISING, "ADC rising edge"), (ST_STANDALONE, "standalone"))
                 if self.flags & b]
        return [
            f"state         {', '.join(names) if names else 'idle'}; TX source {TX_SRC_NAMES.get(self.tx_source, self.tx_source)}",
            f"sample rate   {self.rate_hz / 1e6:.4f} MSPS (divider {self.rate_div}), DAC phase {self.dac_phase} ticks, "
            f"idle code {self.tx_idle_code}",
            f"USB power     {PWR_NAMES.get(self.power_class, self.power_class)} (CC1 {self.cc1_mv} mV, CC2 {self.cc2_mv} mV)",
            f"received DC   {self.pd_dc_mv} mV at TIA out = {self.photocurrent_ua:.2f} uA photocurrent",
            f"TX blocks     in {self.tx_blocks_in}, played {self.tx_blocks_played}, underruns {self.tx_underruns}",
            f"RX blocks     captured {self.rx_blocks_captured}, sent {self.rx_blocks_sent}, "
            f"dropped {self.rx_blocks_dropped}, DCMI overruns {self.rx_dcmi_overruns}",
            f"errors        DMA {self.dma_errors}, last request: {ERR_NAMES.get(self.last_error, self.last_error)}",
            f"uptime        {self.uptime_ms / 1000:.1f} s",
        ]


# ---------------------------------------------------------------- RX sample format
# MS9280 bit k is wired to DCMI bit DCMI_BIT_FOR_ADC_BIT[k] (docs/pinout.md, Phase 4 bit swap).
DCMI_BIT_FOR_ADC_BIT = (5, 6, 7, 9, 4, 8, 3, 2, 1, 0)


def _build_luts() -> Tuple[np.ndarray, np.ndarray]:
    adc_from_dcmi = np.zeros(1024, dtype=np.int16)
    dcmi_from_adc = np.zeros(1024, dtype=np.uint16)
    for w in range(1024):
        adc = 0
        for k, m in enumerate(DCMI_BIT_FOR_ADC_BIT):
            adc |= ((w >> m) & 1) << k
        adc_from_dcmi[w] = adc
        dcmi_from_adc[adc] = w
    return adc_from_dcmi, dcmi_from_adc


ADC_FROM_DCMI, DCMI_FROM_ADC = _build_luts()

RX_TAG_SEQ_SHIFT = 10
RX_TAG_SEQ_MASK = 0x1F
RX_TAG_DISCONTINUITY = 0x8000
RX_SEQ_MODULO = 32


def encode_rx_block(adc_codes: np.ndarray, seq: int, discontinuity: bool = False) -> np.ndarray:
    """What the board sends for one RX block: DCMI-order words, tag in the first sample (used by the simulator)."""
    if adc_codes.shape != (RX_BLOCK_SAMPLES,):
        raise ValueError("an RX block is exactly RX_BLOCK_SAMPLES samples")
    words = DCMI_FROM_ADC[np.clip(adc_codes, 0, 1023).astype(np.int64)].astype(np.uint16)
    words[0] |= np.uint16(((seq % RX_SEQ_MODULO) << RX_TAG_SEQ_SHIFT) | (RX_TAG_DISCONTINUITY if discontinuity else 0))
    return words


def decode_rx_blocks(raw: np.ndarray, expected_seq: int) -> Tuple[np.ndarray, List[bool], int]:
    """Decode whole RX blocks as read from EP 0x81.

    raw: uint16 words, a whole number of blocks. expected_seq: sequence number the next block should carry
    (0 right after RX_START), or -1 if unknown. Returns (adc_codes int16, gap_before per block, next_seq).
    A block has gap_before=True when its discontinuity bit is set or its sequence number is not the expected one.
    """
    raw = np.asarray(raw, dtype=np.uint16)
    if raw.size % RX_BLOCK_SAMPLES:
        raise ValueError("decode_rx_blocks needs whole blocks")
    nblk = raw.size // RX_BLOCK_SAMPLES
    gaps: List[bool] = []
    seq = expected_seq
    for b in range(nblk):
        tag = int(raw[b * RX_BLOCK_SAMPLES])
        s = (tag >> RX_TAG_SEQ_SHIFT) & RX_TAG_SEQ_MASK
        gaps.append(bool(tag & RX_TAG_DISCONTINUITY) or (seq >= 0 and s != seq))
        seq = (s + 1) % RX_SEQ_MODULO
    codes = ADC_FROM_DCMI[(raw & 0x3FF).astype(np.int64)]
    return codes, gaps, seq


# ---------------------------------------------------------------- analog conversions (design notes, rev A values)
ADC_MID_CODE = 512            # VMID 1.65 V
ADC_VOLTS_PER_CODE = 1.0 / 1024.0   # 1 Vpp span (1.15 .. 2.15 V)
RX_TRANSIMPEDANCE_OHM = 374e3       # photocurrent -> ADC input, in band (7.5 kHz .. 6.3 MHz), inverting
LED_MA_AT_CODE0 = 2.0               # keep-alive current per LED at DAC code 0
LED_MA_AT_CODE255 = 53.2            # per LED at full scale (RSET 8.2 k, 110 ohm, 18 k keep-alive)
N_LEDS = 4


def led_current_ma(code) -> np.ndarray:
    """Per-LED current for a DAC code (linear V-to-I driver)."""
    c = np.asarray(code, dtype=np.float64)
    return LED_MA_AT_CODE0 + (LED_MA_AT_CODE255 - LED_MA_AT_CODE0) * c / 255.0


def isense_mv(code) -> np.ndarray:
    """Voltage expected at TP5 (ISENSE = mean emitter voltage, 10 ohm per LED) for a DAC code."""
    return 10.0 * led_current_ma(code)
