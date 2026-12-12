"""Locate free horizontal space between task buttons and the system tray."""

import ctypes as C
from ctypes import wintypes as W
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import threading
import time
import uuid


@dataclass(frozen=True)
class TaskbarSpace:
    left: int
    top: int
    right: int
    bottom: int

    def place(self, width, height):
        if width > self.right - self.left or height > self.bottom - self.top:
            return None
        return self.right - width, (self.top + self.bottom - height) // 2, width, height


def free_space(bounds, bar, dpi, tray_left, buttons):
    """Coordinates are physical desktop pixels, including negative monitor origins."""
    left, top, right, bottom = bar
    x1, y1, x2, y2 = bounds
    scale = dpi / 96
    # Exclude vertical bars and the thin visible strip of an auto-hidden bar.
    if left < x1 or right > x2 or top < y1 or bottom > y2 or right - left <= bottom - top:
        return None
    if bottom - top < round(22 * scale):
        return None
    start = left
    end = tray_left if tray_left is not None and left < tray_left < right else right
    for kind, (x, y, x_end, y_end) in buttons:
        if not (left <= x < x_end <= right and y < bottom and y_end > top):
            continue
        if kind.startswith("SystemTray.") or kind == "TrayNotifyWnd":
            end = min(end, x)
        elif kind.startswith("Taskbar.TaskList") or kind in ("ToggleButton", "Start"):
            start = max(start, x_end)
    if end == right:
        # Windows 11 may briefly expose no clock during an Explorer restart.
        end -= round(130 * scale)
    gap = round(4 * scale)
    return TaskbarSpace(start + gap, top, end - gap, bottom)


# Windows 11 draws the secondary clock in XAML without a child HWND. Read
# just class names and bounds in one UI Automation cache request. These COM
# method slots follow UIAutomationClient.h and require no Python COM package.
_ptr = C.c_void_p
_out = C.POINTER(_ptr)
INT = C.c_int
_ole = C.OleDLL("ole32")
_free_string = C.WinDLL("oleaut32").SysFreeString
_free_string.argtypes = [_ptr]
_free_string.restype = None
_release = C.WINFUNCTYPE(W.ULONG)(2, "Release")
_element = C.WINFUNCTYPE(C.HRESULT, W.HWND, _out)(6, "ElementFromHandle")
_cache = C.WINFUNCTYPE(C.HRESULT, _out)(20, "CreateCacheRequest")
_true = C.WINFUNCTYPE(C.HRESULT, _out)(21, "CreateTrueCondition")
_add_property = C.WINFUNCTYPE(C.HRESULT, INT)(3, "AddProperty")
_find_all = C.WINFUNCTYPE(C.HRESULT, INT, _ptr, _ptr, _out)(8, "FindAllBuildCache")
_count = C.WINFUNCTYPE(C.HRESULT, C.POINTER(INT))(3, "get_Length")
_item = C.WINFUNCTYPE(C.HRESULT, INT, _out)(4, "GetElement")
_class_name = C.WINFUNCTYPE(C.HRESULT, _out)(62, "get_CachedClassName")
_offscreen = C.WINFUNCTYPE(C.HRESULT, C.POINTER(W.BOOL))(70, "get_CachedIsOffscreen")
_bounds = C.WINFUNCTYPE(C.HRESULT, C.POINTER(W.RECT))(75, "get_CachedBoundingRectangle")


@contextmanager
def _interface(method, *args):
    pointer = _ptr()
    method(*args, C.byref(pointer))
    if not pointer:
        raise OSError("Missing UI Automation interface")
    try:
        yield pointer
    finally:
        _release(pointer)


def _button_bounds(items, index):
    with _interface(_item, items, index) as item:
        hidden = W.BOOL()
        _offscreen(item, C.byref(hidden))
        if hidden:
            return None
        rect, name = W.RECT(), _ptr()
        _bounds(item, C.byref(rect))
        _class_name(item, C.byref(name))
        if not name:
            return None
        try:
            return C.wstring_at(name), (rect.left, rect.top, rect.right, rect.bottom)
        finally:
            _free_string(name)


def _taskbar_buttons(hwnd):
    clsid = uuid.UUID("FF48DBA4-60EF-4201-AA87-54103EEF594E").bytes_le
    iid = uuid.UUID("30CBE57D-D9D0-452A-AB13-7AC5AC4825EE").bytes_le
    with ExitStack() as stack:
        _ole.CoInitializeEx(None, 0)
        stack.callback(C.windll.ole32.CoUninitialize)
        automation = stack.enter_context(_interface(_ole.CoCreateInstance, clsid, None, 1, iid))
        bar = stack.enter_context(_interface(_element, automation, hwnd))
        condition = stack.enter_context(_interface(_true, automation))
        cache = stack.enter_context(_interface(_cache, automation))
        _add_property(cache, 30001)  # UIA_BoundingRectanglePropertyId
        _add_property(cache, 30012)  # UIA_ClassNamePropertyId
        _add_property(cache, 30022)  # UIA_IsOffscreenPropertyId
        items = stack.enter_context(_interface(_find_all, bar, 4, condition, cache))  # Descendants
        count = INT()
        _count(items, C.byref(count))
        positions = []
        for index in range(count.value):
            try:
                button = _button_bounds(items, index)
            except OSError:
                continue  # Explorer removed a button during the query.
            if button:
                positions.append(button)
        return positions


class TaskbarProbe:
    """Keep calls into Explorer off the Tk thread, allowing one request at a time."""

    def __init__(self):
        self._result = None
        self._worker = None

    def _read(self, key):
        try:
            positions = _taskbar_buttons(key[0])
        except OSError:
            positions = []
        self._result = key, positions, time.monotonic()

    def buttons(self, hwnd, rect):
        key = hwnd, rect
        result = self._result
        current = result is not None and result[0] == key
        if not current or time.monotonic() - result[2] >= 4:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._read, args=(key,), daemon=True)
                self._worker.start()
        return result[1] if current else []
