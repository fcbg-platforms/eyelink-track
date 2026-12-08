"""Read keypresses from the keyboard devices, whatever window has the focus (macOS).

Counterpart of the evdev reader of ``keyboard.py``: IOKit's HID manager, read through
ctypes (no extra package). The devices are read, not seized, so the task still receives
the keys. Reading a keyboard-type device (the Mac's keyboard, a trigger box that types
keys) needs the Input Monitoring permission (System Settings > Privacy & Security), given
to the app the program is started from (e.g. Terminal).
"""

from __future__ import annotations

import ctypes
import time

from .logs import logger

_HINT_PERMISSION = (
    "Give the app this program runs from (e.g. Terminal) the Input Monitoring "
    "permission: System Settings > Privacy & Security > Input Monitoring"
)
_CF = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
_IOKIT = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
_SYSTEM = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
_POINTER = ctypes.c_void_p
_UTF8 = 0x08000100  # kCFStringEncodingUTF8
_SINT32 = 3  # kCFNumberSInt32Type
_NOT_PERMITTED = -536870174  # kIOReturnNotPermitted (0xE00002E2)
_PAGE_GENERIC_DESKTOP = 0x01
_USAGE_KEYBOARD, _USAGE_KEYPAD = 0x06, 0x07
_PAGE_KEYBOARD = 0x07  # HID usage page of the keys

# HID usages of the keys of page 0x07 (physical keys, as for evdev)
_SPECIAL = {
    "return": (0x28, 0x58),
    "enter": (0x28, 0x58),
    "escape": (0x29,),
    "tab": (0x2B,),
    "space": (0x2C,),
}
_VALUE_CALLBACK = ctypes.CFUNCTYPE(None, _POINTER, ctypes.c_int32, _POINTER, _POINTER)


class _Timebase(ctypes.Structure):
    _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]


def _function(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = list(arguments)
    return function


_CFStringCreateWithCString = _function(
    _CF,
    "CFStringCreateWithCString",
    _POINTER,
    _POINTER,
    ctypes.c_char_p,
    ctypes.c_uint32,
)
_CFStringGetCString = _function(
    _CF,
    "CFStringGetCString",
    ctypes.c_bool,
    _POINTER,
    ctypes.c_char_p,
    ctypes.c_long,
    ctypes.c_uint32,
)
_CFNumberGetValue = _function(
    _CF, "CFNumberGetValue", ctypes.c_bool, _POINTER, ctypes.c_long, _POINTER
)
_CFGetTypeID = _function(_CF, "CFGetTypeID", ctypes.c_ulong, _POINTER)
_CFStringGetTypeID = _function(_CF, "CFStringGetTypeID", ctypes.c_ulong)
_CFSetGetCount = _function(_CF, "CFSetGetCount", ctypes.c_long, _POINTER)
_CFSetGetValues = _function(
    _CF, "CFSetGetValues", None, _POINTER, ctypes.POINTER(_POINTER)
)
_CFRetain = _function(_CF, "CFRetain", _POINTER, _POINTER)
_CFRelease = _function(_CF, "CFRelease", None, _POINTER)
_CFRunLoopGetCurrent = _function(_CF, "CFRunLoopGetCurrent", _POINTER)
_CFRunLoopRunInMode = _function(
    _CF, "CFRunLoopRunInMode", ctypes.c_int32, _POINTER, ctypes.c_double, ctypes.c_bool
)
_DEFAULT_MODE = _POINTER.in_dll(_CF, "kCFRunLoopDefaultMode")

_IOHIDManagerCreate = _function(
    _IOKIT, "IOHIDManagerCreate", _POINTER, _POINTER, ctypes.c_uint32
)
_IOHIDManagerSetDeviceMatching = _function(
    _IOKIT, "IOHIDManagerSetDeviceMatching", None, _POINTER, _POINTER
)
_IOHIDManagerCopyDevices = _function(
    _IOKIT, "IOHIDManagerCopyDevices", _POINTER, _POINTER
)
_IOHIDDeviceOpen = _function(
    _IOKIT, "IOHIDDeviceOpen", ctypes.c_int32, _POINTER, ctypes.c_uint32
)
_IOHIDDeviceClose = _function(
    _IOKIT, "IOHIDDeviceClose", ctypes.c_int32, _POINTER, ctypes.c_uint32
)
_IOHIDDeviceScheduleWithRunLoop = _function(
    _IOKIT, "IOHIDDeviceScheduleWithRunLoop", None, _POINTER, _POINTER, _POINTER
)
_IOHIDDeviceUnscheduleFromRunLoop = _function(
    _IOKIT, "IOHIDDeviceUnscheduleFromRunLoop", None, _POINTER, _POINTER, _POINTER
)
_IOHIDDeviceGetProperty = _function(
    _IOKIT, "IOHIDDeviceGetProperty", _POINTER, _POINTER, _POINTER
)
_IOHIDDeviceRegisterInputValueCallback = _function(
    _IOKIT,
    "IOHIDDeviceRegisterInputValueCallback",
    None,
    _POINTER,
    _VALUE_CALLBACK,
    _POINTER,
)
_IOHIDValueGetElement = _function(_IOKIT, "IOHIDValueGetElement", _POINTER, _POINTER)
_IOHIDValueGetIntegerValue = _function(
    _IOKIT, "IOHIDValueGetIntegerValue", ctypes.c_long, _POINTER
)
_IOHIDValueGetTimeStamp = _function(
    _IOKIT, "IOHIDValueGetTimeStamp", ctypes.c_uint64, _POINTER
)
_IOHIDElementGetUsagePage = _function(
    _IOKIT, "IOHIDElementGetUsagePage", ctypes.c_uint32, _POINTER
)
_IOHIDElementGetUsage = _function(
    _IOKIT, "IOHIDElementGetUsage", ctypes.c_uint32, _POINTER
)
_mach_absolute_time = _function(_SYSTEM, "mach_absolute_time", ctypes.c_uint64)
_mach_timebase_info = _function(
    _SYSTEM, "mach_timebase_info", ctypes.c_int, ctypes.POINTER(_Timebase)
)


def key_codes(name: str) -> set[int]:
    """Return the HID usages (page 0x07) of a PsychoPy key name.

    The usages are physical keys, which is what a USB trigger box sends: "5" is the 5 key
    of the top row or of the keypad.
    """
    name = name.lower()
    if name in _SPECIAL:
        return set(_SPECIAL[name])
    if len(name) == 1 and name.isdigit():
        digit = int(name)
        top = 0x27 if digit == 0 else 0x1D + digit
        keypad = 0x62 if digit == 0 else 0x58 + digit
        return {top, keypad}
    if len(name) == 1 and "a" <= name <= "z":
        return {0x04 + ord(name) - ord("a")}
    raise ValueError(f"Unknown key {name!r} for the keyboard devices.")


def _property(handle, key: str):
    """A device property: a str, an int or None."""
    cf_key = _CFStringCreateWithCString(None, key.encode(), _UTF8)
    try:
        value = _IOHIDDeviceGetProperty(handle, cf_key)
    finally:
        _CFRelease(cf_key)
    if not value:
        return None
    if _CFGetTypeID(value) == _CFStringGetTypeID():
        buffer = ctypes.create_string_buffer(256)
        if _CFStringGetCString(value, buffer, len(buffer), _UTF8):
            return buffer.value.decode("utf-8", "replace")
        return None
    number = ctypes.c_int32()
    if _CFNumberGetValue(value, _SINT32, ctypes.byref(number)):
        return number.value
    return None


def _devices() -> list:
    """The handles of the HID devices that are keyboards or keypads."""
    manager = _IOHIDManagerCreate(None, 0)
    _IOHIDManagerSetDeviceMatching(manager, None)  # every device, filtered below
    devices = _IOHIDManagerCopyDevices(manager)
    if not devices:
        return []
    handles = (_POINTER * _CFSetGetCount(devices))()
    _CFSetGetValues(devices, handles)
    keyboards = []
    for handle in handles:
        if _property(handle, "PrimaryUsagePage") == _PAGE_GENERIC_DESKTOP and _property(
            handle, "PrimaryUsage"
        ) in (_USAGE_KEYBOARD, _USAGE_KEYPAD):
            keyboards.append(_CFRetain(handle))
    return keyboards


def _name(handle) -> str:
    return _property(handle, "Product") or "unknown"


def list_keyboards() -> list[tuple[str, str]]:
    """List the keyboard devices, as (id, name)."""
    return [(f"{_property(h, 'LocationID') or 0:#x}", _name(h)) for h in _devices()]


class GlobalKeyboard:
    """Watch keys on all keyboards (or one device), independently of window focus.

    Parameters
    ----------
    keys : list of str
        PsychoPy key names to watch, e.g. ``["t"]`` or ``["5"]``.
    device : str | None
        Restrict to the devices whose name contains this text, e.g. the trigger box.
        None reads every keyboard.
    """

    def __init__(self, keys: list[str], device: str | None = None) -> None:
        self._codes = {code: name for name in keys for code in key_codes(name)}
        timebase = _Timebase()
        _mach_timebase_info(ctypes.byref(timebase))
        self._seconds_per_tick = timebase.numer / timebase.denom / 1e9
        self._run_loop = _CFRunLoopGetCurrent()
        self._pending: list[tuple[str, float]] = []
        self._callback = _VALUE_CALLBACK(self._on_value)  # IOKit holds only the pointer
        self.devices = []
        for handle in _devices():
            if device is not None and device.lower() not in _name(handle).lower():
                continue
            status = _IOHIDDeviceOpen(handle, 0)  # 0: read, do not seize
            if status == _NOT_PERMITTED:
                self.close()
                raise RuntimeError(
                    f"IOKit would not open a keyboard. {_HINT_PERMISSION}."
                )
            if status != 0:
                continue
            _IOHIDDeviceRegisterInputValueCallback(handle, self._callback, None)
            _IOHIDDeviceScheduleWithRunLoop(handle, self._run_loop, _DEFAULT_MODE)
            self.devices.append(handle)
            logger.info("Reading keys from %s.", _name(handle))
        if not self.devices:
            what = "keyboard" if device is None else f"device matching {device!r}"
            raise RuntimeError(
                f"No readable {what}. {_HINT_PERMISSION}. "
                "List the keyboards with: eyetrack_record --list-keyboards"
            )
        self.last_event_time = None  # time.time clock, as the Linux reader

    def _on_value(self, context, result, sender, value) -> None:
        element = _IOHIDValueGetElement(value)
        if (
            _IOHIDElementGetUsagePage(element) != _PAGE_KEYBOARD
            or _IOHIDValueGetIntegerValue(value) != 1  # 1 = key down
        ):
            return
        name = self._codes.get(_IOHIDElementGetUsage(element))
        if name is not None:
            age = (_mach_absolute_time() - _IOHIDValueGetTimeStamp(value)) * (
                self._seconds_per_tick
            )
            self._pending.append((name, time.time() - age))

    def poll(self) -> list[str]:
        """Return the watched keys pressed since the last call, without waiting."""
        _CFRunLoopRunInMode(_DEFAULT_MODE, 0, False)
        pending, self._pending = self._pending, []
        if pending:
            self.last_event_time = pending[-1][1]
        return [name for name, _ in pending]

    def flush(self) -> None:
        """Discard the keys pressed so far."""
        self.poll()
        self.last_event_time = None

    def close(self) -> None:
        """Close the devices."""
        for handle in self.devices:
            _IOHIDDeviceUnscheduleFromRunLoop(handle, self._run_loop, _DEFAULT_MODE)
            _IOHIDDeviceClose(handle, 0)
        self.devices = []
