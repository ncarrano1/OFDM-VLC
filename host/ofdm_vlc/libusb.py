"""Minimal ctypes binding to libusb-1.0: just what the ofdm_vlc host needs.

No pyusb dependency. The shared library is searched in this order:
  1. $OFDM_VLC_LIBUSB (full path to a libusb-1.0 shared library)
  2. ctypes.util.find_library("usb-1.0")
  3. the usual Homebrew / MacPorts / Linux / Windows locations
  4. the universal (x86_64 + arm64) copy shipped inside STM32CubeProgrammer on macOS
A library of the wrong CPU architecture (e.g. Homebrew's arm64 libusb from an x86_64 Python) is skipped.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import glob
import os
import sys
import threading
from dataclasses import dataclass
from typing import List, Optional

LIBUSB_SUCCESS = 0
LIBUSB_ERROR_IO = -1
LIBUSB_ERROR_INVALID_PARAM = -2
LIBUSB_ERROR_ACCESS = -3
LIBUSB_ERROR_NO_DEVICE = -4
LIBUSB_ERROR_NOT_FOUND = -5
LIBUSB_ERROR_BUSY = -6
LIBUSB_ERROR_TIMEOUT = -7
LIBUSB_ERROR_OVERFLOW = -8
LIBUSB_ERROR_PIPE = -9
LIBUSB_ERROR_INTERRUPTED = -10
LIBUSB_ERROR_NO_MEM = -11
LIBUSB_ERROR_NOT_SUPPORTED = -12
LIBUSB_ERROR_OTHER = -99

SPEED_NAMES = {0: "unknown", 1: "low", 2: "full", 3: "high", 4: "super", 5: "super+"}


class UsbError(OSError):
    """A libusb call failed. .code is the libusb error number (negative)."""

    def __init__(self, code: int, what: str):
        self.code = code
        super().__init__(code, f"{what}: {error_name(code)}")


class LibusbNotFound(RuntimeError):
    pass


class _DeviceDescriptor(ctypes.Structure):
    _fields_ = [("bLength", ctypes.c_uint8), ("bDescriptorType", ctypes.c_uint8), ("bcdUSB", ctypes.c_uint16),
                ("bDeviceClass", ctypes.c_uint8), ("bDeviceSubClass", ctypes.c_uint8),
                ("bDeviceProtocol", ctypes.c_uint8), ("bMaxPacketSize0", ctypes.c_uint8),
                ("idVendor", ctypes.c_uint16), ("idProduct", ctypes.c_uint16), ("bcdDevice", ctypes.c_uint16),
                ("iManufacturer", ctypes.c_uint8), ("iProduct", ctypes.c_uint8), ("iSerialNumber", ctypes.c_uint8),
                ("bNumConfigurations", ctypes.c_uint8)]


def _candidates() -> List[str]:
    out: List[str] = []
    env = os.environ.get("OFDM_VLC_LIBUSB")
    if env:
        out.append(env)
    found = ctypes.util.find_library("usb-1.0")
    if found:
        out.append(found)
    if sys.platform == "darwin":
        out += ["/opt/homebrew/lib/libusb-1.0.0.dylib", "/usr/local/lib/libusb-1.0.0.dylib",
                "/opt/local/lib/libusb-1.0.0.dylib"]
        out += sorted(glob.glob("/Applications/STMicroelectronics/STM32Cube/STM32CubeProgrammer/"
                                "STM32CubeProgrammer.app/Contents/Resources/bin/libusb-1.0*.dylib"))
        out += sorted(glob.glob("/Applications/STMicroelectronics/**/libusb-1.0.0.dylib", recursive=True))
    elif sys.platform.startswith("linux"):
        out += ["libusb-1.0.so.0", "/usr/lib/x86_64-linux-gnu/libusb-1.0.so.0", "/usr/lib/libusb-1.0.so.0"]
    elif sys.platform == "win32":
        out += ["libusb-1.0.dll"]
    seen, uniq = set(), []
    for c in out:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq


_lib = None
_lib_path = None
_lib_lock = threading.Lock()


def _load() -> ctypes.CDLL:
    global _lib, _lib_path
    with _lib_lock:
        if _lib is not None:
            return _lib
        errors = []
        for path in _candidates():
            try:
                lib = ctypes.CDLL(path)
            except OSError as e:
                errors.append(f"{path}: {e}")
                continue
            _declare(lib)
            _lib, _lib_path = lib, path
            return lib
        raise LibusbNotFound("libusb-1.0 not found for this Python's CPU architecture. Set OFDM_VLC_LIBUSB to a "
                             "libusb-1.0 shared library that matches it.\n  " + "\n  ".join(errors[-6:]))


def library_path() -> Optional[str]:
    _load()
    return _lib_path


def _declare(lib: ctypes.CDLL) -> None:
    P, I, U = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint
    lib.libusb_init.argtypes = [ctypes.POINTER(P)]
    lib.libusb_init.restype = I
    lib.libusb_exit.argtypes = [P]
    lib.libusb_exit.restype = None
    lib.libusb_get_device_list.argtypes = [P, ctypes.POINTER(ctypes.POINTER(P))]
    lib.libusb_get_device_list.restype = ctypes.c_ssize_t
    lib.libusb_free_device_list.argtypes = [ctypes.POINTER(P), I]
    lib.libusb_free_device_list.restype = None
    lib.libusb_get_device_descriptor.argtypes = [P, ctypes.POINTER(_DeviceDescriptor)]
    lib.libusb_get_device_descriptor.restype = I
    lib.libusb_get_bus_number.argtypes = [P]
    lib.libusb_get_bus_number.restype = ctypes.c_uint8
    lib.libusb_get_device_address.argtypes = [P]
    lib.libusb_get_device_address.restype = ctypes.c_uint8
    lib.libusb_get_device_speed.argtypes = [P]
    lib.libusb_get_device_speed.restype = I
    lib.libusb_open.argtypes = [P, ctypes.POINTER(P)]
    lib.libusb_open.restype = I
    lib.libusb_close.argtypes = [P]
    lib.libusb_close.restype = None
    lib.libusb_get_device.argtypes = [P]
    lib.libusb_get_device.restype = P
    lib.libusb_get_string_descriptor_ascii.argtypes = [P, ctypes.c_uint8, ctypes.c_char_p, I]
    lib.libusb_get_string_descriptor_ascii.restype = I
    lib.libusb_claim_interface.argtypes = [P, I]
    lib.libusb_claim_interface.restype = I
    lib.libusb_release_interface.argtypes = [P, I]
    lib.libusb_release_interface.restype = I
    lib.libusb_clear_halt.argtypes = [P, ctypes.c_ubyte]
    lib.libusb_clear_halt.restype = I
    lib.libusb_control_transfer.argtypes = [P, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint16,
                                            ctypes.c_void_p, ctypes.c_uint16, U]
    lib.libusb_control_transfer.restype = I
    lib.libusb_bulk_transfer.argtypes = [P, ctypes.c_ubyte, ctypes.c_void_p, I, ctypes.POINTER(I), U]
    lib.libusb_bulk_transfer.restype = I
    lib.libusb_error_name.argtypes = [I]
    lib.libusb_error_name.restype = ctypes.c_char_p


def error_name(code: int) -> str:
    try:
        return _load().libusb_error_name(code).decode()
    except Exception:  # library missing: still give a readable message
        return f"libusb error {code}"


@dataclass
class UsbDeviceEntry:
    vid: int
    pid: int
    bus: int
    address: int
    speed: str
    serial: str
    product: str
    manufacturer: str


class Context:
    """A libusb context. One per process is enough (see default_context())."""

    def __init__(self):
        self.lib = _load()
        self._ctx = ctypes.c_void_p()
        rc = self.lib.libusb_init(ctypes.byref(self._ctx))
        if rc != 0:
            raise UsbError(rc, "libusb_init")

    def close(self) -> None:
        if self._ctx:
            self.lib.libusb_exit(self._ctx)
            self._ctx = ctypes.c_void_p()

    def _devices(self):
        lst = ctypes.POINTER(ctypes.c_void_p)()
        n = self.lib.libusb_get_device_list(self._ctx, ctypes.byref(lst))
        if n < 0:
            raise UsbError(int(n), "libusb_get_device_list")
        return lst, [lst[i] for i in range(n)]

    def list(self, vid: int, pid: int) -> List[UsbDeviceEntry]:
        lst, devs = self._devices()
        out = []
        try:
            for dev in devs:
                d = _DeviceDescriptor()
                if self.lib.libusb_get_device_descriptor(dev, ctypes.byref(d)) != 0:
                    continue
                if d.idVendor != vid or d.idProduct != pid:
                    continue
                entry = UsbDeviceEntry(vid, pid, self.lib.libusb_get_bus_number(dev),
                                       self.lib.libusb_get_device_address(dev),
                                       SPEED_NAMES.get(self.lib.libusb_get_device_speed(dev), "?"), "", "", "")
                h = ctypes.c_void_p()
                if self.lib.libusb_open(dev, ctypes.byref(h)) == 0:
                    try:
                        entry.serial = self._string(h, d.iSerialNumber)
                        entry.product = self._string(h, d.iProduct)
                        entry.manufacturer = self._string(h, d.iManufacturer)
                    finally:
                        self.lib.libusb_close(h)
                out.append(entry)
        finally:
            self.lib.libusb_free_device_list(lst, 1)
        return out

    def _string(self, h, index: int) -> str:
        if not index:
            return ""
        buf = ctypes.create_string_buffer(256)
        n = self.lib.libusb_get_string_descriptor_ascii(h, index, buf, 256)
        return buf.raw[:n].decode("ascii", "replace") if n > 0 else ""

    def open(self, vid: int, pid: int, serial: Optional[str] = None) -> "DeviceHandle":
        lst, devs = self._devices()
        try:
            candidates = []
            for dev in devs:
                d = _DeviceDescriptor()
                if self.lib.libusb_get_device_descriptor(dev, ctypes.byref(d)) != 0:
                    continue
                if d.idVendor == vid and d.idProduct == pid:
                    candidates.append((dev, d.iSerialNumber))
            if not candidates:
                raise UsbError(LIBUSB_ERROR_NO_DEVICE, f"no USB device {vid:04x}:{pid:04x}")
            last_err = None
            for dev, iserial in candidates:
                h = ctypes.c_void_p()
                rc = self.lib.libusb_open(dev, ctypes.byref(h))
                if rc != 0:
                    last_err = UsbError(rc, "libusb_open")
                    continue
                s = self._string(h, iserial)
                if serial and s.upper() != serial.upper():
                    self.lib.libusb_close(h)
                    continue
                return DeviceHandle(self, h, s, SPEED_NAMES.get(self.lib.libusb_get_device_speed(dev), "?"))
            if last_err:
                raise last_err
            raise UsbError(LIBUSB_ERROR_NOT_FOUND, f"no device with serial {serial}")
        finally:
            self.lib.libusb_free_device_list(lst, 1)


_default_ctx: Optional[Context] = None
_ctx_lock = threading.Lock()


def default_context() -> Context:
    global _default_ctx
    with _ctx_lock:
        if _default_ctx is None:
            _default_ctx = Context()
        return _default_ctx


class DeviceHandle:
    """An open device. Control and bulk transfers release the GIL while they wait."""

    def __init__(self, ctx: Context, handle: ctypes.c_void_p, serial: str, speed: str):
        self.ctx, self.lib, self._h = ctx, ctx.lib, handle
        self.serial, self.speed = serial, speed
        self._claimed: List[int] = []

    def claim(self, interface: int = 0) -> None:
        rc = self.lib.libusb_claim_interface(self._h, interface)
        if rc != 0:
            raise UsbError(rc, f"claim interface {interface}")
        self._claimed.append(interface)

    def close(self) -> None:
        if self._h:
            for i in self._claimed:
                self.lib.libusb_release_interface(self._h, i)
            self._claimed = []
            self.lib.libusb_close(self._h)
            self._h = ctypes.c_void_p()

    def control_in(self, request_type: int, request: int, value: int, index: int, length: int,
                   timeout_ms: int = 1000) -> bytes:
        buf = ctypes.create_string_buffer(length)
        n = self.lib.libusb_control_transfer(self._h, request_type, request, value & 0xFFFF, index & 0xFFFF,
                                             ctypes.cast(buf, ctypes.c_void_p), length, timeout_ms)
        if n < 0:
            raise UsbError(n, f"control IN request 0x{request:02x}")
        return buf.raw[:n]

    def control_out(self, request_type: int, request: int, value: int, index: int, data: bytes = b"",
                    timeout_ms: int = 1000) -> int:
        buf = ctypes.create_string_buffer(bytes(data), len(data)) if data else None
        ptr = ctypes.cast(buf, ctypes.c_void_p) if buf is not None else None
        n = self.lib.libusb_control_transfer(self._h, request_type, request, value & 0xFFFF, index & 0xFFFF,
                                             ptr, len(data), timeout_ms)
        if n < 0:
            raise UsbError(n, f"control OUT request 0x{request:02x}")
        return n

    def bulk_read_into(self, endpoint: int, buf, timeout_ms: int) -> int:
        """Read into a writable buffer (bytearray / numpy array). Returns bytes received; a timeout returns
        the partial count instead of raising."""
        n = ctypes.c_int(0)
        cbuf = (ctypes.c_char * len(buf)).from_buffer(buf)
        rc = self.lib.libusb_bulk_transfer(self._h, endpoint, ctypes.cast(cbuf, ctypes.c_void_p), len(buf),
                                           ctypes.byref(n), timeout_ms)
        if rc not in (0, LIBUSB_ERROR_TIMEOUT):
            raise UsbError(rc, f"bulk read EP 0x{endpoint:02x}")
        return n.value

    def bulk_write(self, endpoint: int, data, timeout_ms: int) -> int:
        """Write bytes / a C-contiguous numpy array. Returns bytes sent (partial on timeout)."""
        mv = memoryview(data).cast("B")
        n = ctypes.c_int(0)
        if mv.readonly:
            cbuf = ctypes.create_string_buffer(mv.tobytes(), len(mv))
        else:
            cbuf = (ctypes.c_char * len(mv)).from_buffer(mv)
        rc = self.lib.libusb_bulk_transfer(self._h, endpoint, ctypes.cast(cbuf, ctypes.c_void_p), len(mv),
                                           ctypes.byref(n), timeout_ms)
        if rc not in (0, LIBUSB_ERROR_TIMEOUT):
            raise UsbError(rc, f"bulk write EP 0x{endpoint:02x}")
        return n.value

    def clear_halt(self, endpoint: int) -> None:
        self.lib.libusb_clear_halt(self._h, endpoint)
