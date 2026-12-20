"""Pure-Python controller for Parsec Virtual Display Driver (v0.45).

Attaches a temporary virtual display (optionally pinned to the NVIDIA RTX 5070 Ti
LUID via VDD_IOCTL_SET_RENDER_ADAPTER), sets its resolution/refresh rate (e.g.
3440x1440 @ 144 Hz), maintains the <100ms heartbeat ping in a background thread,
and cleanly removes the display on exit.
"""
from __future__ import annotations

import contextlib
import ctypes
import struct
import threading
import time
from ctypes import wintypes
from typing import Iterator

# {00b41627-04c4-429e-a26e-0265cf50c8fa}
class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


VDD_ADAPTER_GUID = GUID(
    0x00B41627,
    0x04C4,
    0x429E,
    (ctypes.c_ubyte * 8)(0xA2, 0x6E, 0x02, 0x65, 0xCF, 0x50, 0xC8, 0xFA),
)

VDD_IOCTL_ADD = 0x0022E004
VDD_IOCTL_REMOVE = 0x0022A008
VDD_IOCTL_UPDATE = 0x0022A00C
VDD_IOCTL_VERSION = 0x0022E010
VDD_IOCTL_SET_RENDER_ADAPTER = 0x0022A014

DIGCF_PRESENT = 0x00000002
DIGCF_DEVICEINTERFACE = 0x00000010

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x00000080
FILE_FLAG_NO_BUFFERING = 0x20000000
FILE_FLAG_OVERLAPPED = 0x40000000
FILE_FLAG_WRITE_THROUGH = 0x80000000
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("InterfaceClassGuid", GUID),
        ("Flags", wintypes.DWORD),
        ("Reserved", ctypes.c_size_t),
    ]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("DeviceName", wintypes.WCHAR * 32),
        ("DeviceString", wintypes.WCHAR * 128),
        ("StateFlags", wintypes.DWORD),
        ("DeviceID", wintypes.WCHAR * 128),
        ("DeviceKey", wintypes.WCHAR * 128),
    ]


class POINTL(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32),
        ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD),
        ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD),
        ("dmPosition", POINTL),
        ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", ctypes.c_short),
        ("dmDuplex", ctypes.c_short),
        ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short),
        ("dmCollate", ctypes.c_short),
        ("dmFormName", wintypes.WCHAR * 32),
        ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD),
        ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD),
        ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD),
        ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD),
        ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD),
    ]


DM_PELSWIDTH = 0x00080000
DM_PELSHEIGHT = 0x00100000
DM_DISPLAYFREQUENCY = 0x00400000
CDS_UPDATEREGISTRY = 0x00000001
DISP_CHANGE_SUCCESSFUL = 0


def _open_vdd_handle() -> int:
    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
    setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
    setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.POINTER(GUID),
        wintypes.DWORD,
        ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
    ]
    setupapi.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL
    setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE

    dev_info = setupapi.SetupDiGetClassDevsW(
        ctypes.byref(VDD_ADAPTER_GUID), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    )
    if not dev_info or dev_info == INVALID_HANDLE_VALUE:
        raise RuntimeError("Parsec VDD device interface not found")

    try:
        idx = 0
        while True:
            if_data = SP_DEVICE_INTERFACE_DATA()
            if_data.cbSize = ctypes.sizeof(if_data)
            if not setupapi.SetupDiEnumDeviceInterfaces(
                dev_info, None, ctypes.byref(VDD_ADAPTER_GUID), idx, ctypes.byref(if_data)
            ):
                break
            idx += 1

            req = wintypes.DWORD(0)
            setupapi.SetupDiGetDeviceInterfaceDetailW(
                dev_info, ctypes.byref(if_data), None, 0, ctypes.byref(req), None
            )
            if req.value == 0:
                continue
            buf = ctypes.create_string_buffer(req.value)
            # SP_DEVICE_INTERFACE_DETAIL_DATA_W.cbSize is 8 on x64
            struct.pack_into("<I", buf, 0, 8)
            if not setupapi.SetupDiGetDeviceInterfaceDetailW(
                dev_info, ctypes.byref(if_data), buf, req.value, ctypes.byref(req), None
            ):
                continue
            path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
            handle = kernel32.CreateFileW(
                path,
                GENERIC_READ | GENERIC_WRITE,
                FILE_SHARE_READ | FILE_SHARE_WRITE,
                None,
                OPEN_EXISTING,
                FILE_ATTRIBUTE_NORMAL | FILE_FLAG_NO_BUFFERING | FILE_FLAG_OVERLAPPED | FILE_FLAG_WRITE_THROUGH,
                None,
            )
            if handle and handle != INVALID_HANDLE_VALUE:
                return int(handle)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(dev_info)

    raise RuntimeError("Failed to open Parsec Virtual Display Driver handle")


def _vdd_ioctl(handle: int, code: int, payload: bytes = b"") -> int:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateEventW.restype = wintypes.HANDLE
    kernel32.DeviceIoControl.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(OVERLAPPED),
    ]
    kernel32.DeviceIoControl.restype = wintypes.BOOL
    kernel32.GetOverlappedResultEx.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(OVERLAPPED),
        ctypes.POINTER(wintypes.DWORD),
        wintypes.DWORD,
        wintypes.BOOL,
    ]
    kernel32.GetOverlappedResultEx.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    in_buf = bytearray(32)
    in_buf[: min(32, len(payload))] = payload[:32]
    in_c = (ctypes.c_ubyte * 32)(*in_buf)
    out_val = wintypes.DWORD(0)
    transferred = wintypes.DWORD(0)

    ov = OVERLAPPED()
    ov.hEvent = kernel32.CreateEventW(None, True, False, None)
    try:
        kernel32.DeviceIoControl(
            wintypes.HANDLE(handle),
            code,
            in_c,
            32,
            ctypes.byref(out_val),
            4,
            None,
            ctypes.byref(ov),
        )
        ok = kernel32.GetOverlappedResultEx(
            wintypes.HANDLE(handle), ctypes.byref(ov), ctypes.byref(transferred), 5000, False
        )
        if not ok:
            return -1
        return int(out_val.value)
    finally:
        if ov.hEvent:
            kernel32.CloseHandle(ov.hEvent)


def get_nvidia_adapter_luid() -> bytes | None:
    """Query DXGI for the primary NVIDIA GPU LUID (8 bytes little-endian)."""
    dxgi = ctypes.WinDLL("dxgi")
    iid_factory1 = GUID(
        0x770AAE78,
        0xF26F,
        0x4DBA,
        (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87),
    )
    factory = ctypes.c_void_p()
    hr = dxgi.CreateDXGIFactory1(ctypes.byref(iid_factory1), ctypes.byref(factory))
    if hr != 0 or not factory.value:
        return None

    class DXGI_ADAPTER_DESC1(ctypes.Structure):
        _fields_ = [
            ("Description", wintypes.WCHAR * 128),
            ("VendorId", wintypes.UINT),
            ("DeviceId", wintypes.UINT),
            ("SubSysId", wintypes.UINT),
            ("Revision", wintypes.UINT),
            ("DedicatedVideoMemory", ctypes.c_size_t),
            ("DedicatedSystemMemory", ctypes.c_size_t),
            ("SharedSystemMemory", ctypes.c_size_t),
            ("AdapterLuidLow", wintypes.DWORD),
            ("AdapterLuidHigh", wintypes.LONG),
            ("Flags", wintypes.UINT),
        ]

    # IDXGIFactory1 vtable: QueryInterface(0), AddRef(1), Release(2), ..., EnumAdapters1(12)
    vtbl = ctypes.cast(ctypes.c_void_p.from_address(factory.value).value, ctypes.POINTER(ctypes.c_void_p))
    enum_adapters1 = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(
        vtbl[12]
    )
    release_factory = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtbl[2])

    try:
        idx = 0
        while True:
            adapter = ctypes.c_void_p()
            if enum_adapters1(factory, idx, ctypes.byref(adapter)) != 0:
                break
            idx += 1
            avtbl = ctypes.cast(ctypes.c_void_p.from_address(adapter.value).value, ctypes.POINTER(ctypes.c_void_p))
            # IDXGIAdapter1::GetDesc1 is slot 10
            get_desc1 = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(DXGI_ADAPTER_DESC1))(avtbl[10])
            release_ad = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(avtbl[2])
            desc = DXGI_ADAPTER_DESC1()
            try:
                if get_desc1(adapter, ctypes.byref(desc)) == 0 and desc.VendorId == 0x10DE:
                    return struct.pack("<Il", desc.AdapterLuidLow, desc.AdapterLuidHigh)
            finally:
                release_ad(adapter)
    finally:
        release_factory(factory)
    return None


def find_active_parsec_displays() -> list[str]:
    user32 = ctypes.WinDLL("user32")
    found: list[str] = []
    i = 0
    while True:
        dd = DISPLAY_DEVICEW()
        dd.cb = ctypes.sizeof(dd)
        if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
            break
        i += 1
        # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP = 0x1
        if "Parsec" in dd.DeviceString and (dd.StateFlags & 0x1):
            found.append(dd.DeviceName)
    return found


def list_display_modes(device_name: str) -> list[tuple[int, int, int]]:
    user32 = ctypes.WinDLL("user32")
    modes: set[tuple[int, int, int]] = set()
    i = 0
    while True:
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(dm)
        if not user32.EnumDisplaySettingsW(device_name, i, ctypes.byref(dm)):
            break
        i += 1
        if dm.dmBitsPerPel == 32:
            modes.add((dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency))
    return sorted(modes)


def set_display_mode(device_name: str, width: int, height: int, hz: int) -> tuple[bool, int, int, int]:
    """Set mode to (width, height, hz) or closest available hz at (width, height)."""
    modes = list_display_modes(device_name)
    matching_wh = [m for m in modes if m[0] == width and m[1] == height]
    if not matching_wh:
        return False, 0, 0, 0
    chosen = min(matching_wh, key=lambda m: abs(m[2] - hz))

    user32 = ctypes.WinDLL("user32")
    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(dm)
    if not user32.EnumDisplaySettingsW(device_name, -1, ctypes.byref(dm)):  # ENUM_CURRENT_SETTINGS = -1
        return False, 0, 0, 0
    dm.dmPelsWidth = chosen[0]
    dm.dmPelsHeight = chosen[1]
    dm.dmDisplayFrequency = chosen[2]
    dm.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY
    rc = user32.ChangeDisplaySettingsExW(device_name, ctypes.byref(dm), None, CDS_UPDATEREGISTRY, None)
    return (rc == DISP_CHANGE_SUCCESSFUL), chosen[0], chosen[1], chosen[2]


@contextlib.contextmanager
def parsec_virtual_display(
    width: int = 3440,
    height: int = 1440,
    hz: int = 144,
    pin_nvidia_gpu: bool = True,
) -> Iterator[dict[str, object]]:
    """Attach a Parsec virtual display, configure mode, maintain heartbeat, and unplug on exit."""
    handle = _open_vdd_handle()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    vdd_minor = _vdd_ioctl(handle, VDD_IOCTL_VERSION)
    luid_pinned = False
    if pin_nvidia_gpu and vdd_minor >= 45:
        luid = get_nvidia_adapter_luid()
        if luid:
            rc = _vdd_ioctl(handle, VDD_IOCTL_SET_RENDER_ADAPTER, b"\x00" + luid)
            luid_pinned = rc != -1

    disp_idx = _vdd_ioctl(handle, VDD_IOCTL_ADD)
    if disp_idx < 0:
        kernel32.CloseHandle(wintypes.HANDLE(handle))
        raise RuntimeError(f"VDD_IOCTL_ADD failed (rc={disp_idx})")

    stop_evt = threading.Event()

    def _heartbeat() -> None:
        while not stop_evt.is_set():
            _vdd_ioctl(handle, VDD_IOCTL_UPDATE)
            stop_evt.wait(0.08)

    hb = threading.Thread(target=_heartbeat, daemon=True)
    hb.start()

    try:
        # Wait up to 5s for Windows to attach the new Parsec display
        dev_name = None
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            active = find_active_parsec_displays()
            if active:
                dev_name = active[-1]
                break
            time.sleep(0.15)

        if not dev_name:
            raise RuntimeError("Parsec virtual display added via IOCTL but did not appear as an active Windows display")

        ok, actual_w, actual_h, actual_hz = set_display_mode(dev_name, width, height, hz)
        modes = list_display_modes(dev_name)
        yield {
            "vdd_minor": vdd_minor,
            "display_index": disp_idx,
            "device_name": dev_name,
            "nvidia_luid_pinned": luid_pinned,
            "mode_set": ok,
            "width": actual_w,
            "height": actual_h,
            "hz": actual_hz,
            "available_3440_modes": [m for m in modes if m[0] == width and m[1] == height],
            "sample_modes": modes[-10:],
        }
    finally:
        stop_evt.set()
        hb.join(timeout=2.0)
        # 16-bit big-endian display index
        idx_be = bytes([(disp_idx & 0xFF), ((disp_idx >> 8) & 0xFF)])
        # Wait: parsec-vdd.h does ((index & 0xFF) << 8) | ((index >> 8) & 0xFF) stored in UINT16 little-endian -> [hi, lo]
        payload = struct.pack("<H", ((disp_idx & 0xFF) << 8) | ((disp_idx >> 8) & 0xFF))
        _vdd_ioctl(handle, VDD_IOCTL_REMOVE, payload)
        _vdd_ioctl(handle, VDD_IOCTL_UPDATE)
        kernel32.CloseHandle(wintypes.HANDLE(handle))
