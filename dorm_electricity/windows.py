"""Windows notification icon, per-monitor readout, and current-user startup."""

import ctypes as C
from collections import deque
from contextlib import contextmanager
from ctypes import wintypes as W
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import os
from pathlib import Path
import struct
import subprocess
import sys
import time
import winreg

from .taskbar import TaskbarProbe, free_space

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "ECNUDormElectricity"


def get_autostart():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, APP_NAME)
        return True
    except FileNotFoundError:
        return False


def set_autostart(enabled):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, access=winreg.KEY_SET_VALUE) as key:
        if enabled:
            executable = Path(sys.executable)
            args = [str(executable)]
            if not getattr(sys, "frozen", False):
                args = [str(executable.with_name("pythonw.exe")), str(Path(__file__).resolve().parents[1] / "run.py")]
            args.append("--background")
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(args))
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass


user32 = C.WinDLL("user32", use_last_error=True)
gdi32 = C.WinDLL("gdi32", use_last_error=True)
shell32 = C.WinDLL("shell32", use_last_error=True)
kernel32 = C.WinDLL("kernel32", use_last_error=True)
shcore = C.WinDLL("shcore", use_last_error=True)
P = C.POINTER
HANDLE = W.HANDLE
INT = C.c_int
LONG_PTR = C.c_ssize_t


def _api(dll, name, result, *arguments):
    func = getattr(dll, name)
    func.restype = result
    func.argtypes = arguments
    return func


def enable_dpi_awareness():
    """Call before creating any windows, including the Tk root."""
    try:
        set_awareness = _api(user32, "SetProcessDpiAwarenessContext", W.BOOL, HANDLE)
        set_awareness(-4)  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
    except AttributeError:
        _api(shcore, "SetProcessDpiAwareness", W.LONG, INT)(2)


class _MonitorInfo(C.Structure):
    _fields_ = [("size", W.DWORD), ("bounds", W.RECT), ("work", W.RECT),
                ("flags", W.DWORD), ("device", W.WCHAR * 32)]


@dataclass(frozen=True)
class Monitor:
    id: str
    label: str
    primary: bool
    bounds: tuple[int, int, int, int]
    work: tuple[int, int, int, int]
    dpi: int


_monitor_proc = C.WINFUNCTYPE(W.BOOL, W.HMONITOR, W.HDC, P(W.RECT), W.LPARAM)
_enum_monitors = _api(user32, "EnumDisplayMonitors", W.BOOL, W.HDC, P(W.RECT), _monitor_proc, W.LPARAM)
_monitor_info = _api(user32, "GetMonitorInfoW", W.BOOL, W.HMONITOR, P(_MonitorInfo))
_monitor_dpi = _api(shcore, "GetDpiForMonitor", W.LONG, W.HMONITOR, INT, P(W.UINT), P(W.UINT))


def _rect_tuple(rect):
    return (rect.left, rect.top, rect.right, rect.bottom)


def list_monitors():
    monitors = []

    @_monitor_proc
    def collect(handle, dc, rect, data):
        info = _MonitorInfo(size=C.sizeof(_MonitorInfo))
        if _monitor_info(handle, C.byref(info)):
            dpi_x, dpi_y = W.UINT(96), W.UINT(96)
            if _monitor_dpi(handle, 0, C.byref(dpi_x), C.byref(dpi_y)) != 0:
                dpi_x.value = 96
            primary = bool(info.flags & 1)
            left, top, right, bottom = _rect_tuple(info.bounds)
            screen = info.device.rsplit("\\", 1)[-1]
            label = f"{'主屏' if primary else '副屏'} {screen}（{right-left} × {bottom-top}）"
            monitors.append(Monitor(info.device, label, primary, _rect_tuple(info.bounds),
                                    _rect_tuple(info.work), dpi_x.value))
        return True

    _enum_monitors(None, None, collect, 0)
    return sorted(monitors, key=lambda m: (not m.primary, m.id))


_enum_proc = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
_enum_windows = _api(user32, "EnumWindows", W.BOOL, _enum_proc, W.LPARAM)
_is_visible = _api(user32, "IsWindowVisible", W.BOOL, W.HWND)
_class_name = _api(user32, "GetClassNameW", INT, W.HWND, W.LPWSTR, INT)
_window_pid = _api(user32, "GetWindowThreadProcessId", W.DWORD, W.HWND, P(W.DWORD))
_open_process = _api(kernel32, "OpenProcess", HANDLE, W.DWORD, W.BOOL, W.DWORD)
_image_path = _api(kernel32, "QueryFullProcessImageNameW", W.BOOL, HANDLE, W.DWORD, W.LPWSTR, P(W.DWORD))
_close_handle = _api(kernel32, "CloseHandle", W.BOOL, HANDLE)


def edge_window_open() -> bool | None:
    """Check visible Microsoft Edge windows, including minimized ones."""
    found = False
    unknown = False
    name = C.create_unicode_buffer(128)

    @_enum_proc
    def inspect(hwnd, _):
        nonlocal found, unknown
        if not _is_visible(hwnd) or not _class_name(hwnd, name, len(name)) or name.value != "Chrome_WidgetWin_1":
            return True
        # Chromium browsers and Electron apps share a window class. Check the process
        # image without reading any window titles or page contents.
        pid = W.DWORD()
        _window_pid(hwnd, C.byref(pid))
        handle = _open_process(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            unknown = True
            return True
        try:
            image = C.create_unicode_buffer(32768)
            length = W.DWORD(len(image))
            if _image_path(handle, 0, image, C.byref(length)):
                found = Path(image.value).name.casefold() == "msedge.exe"
            else:
                unknown = True
        finally:
            _close_handle(handle)
        return not found

    completed = _enum_windows(inspect, 0)
    if found:
        return True
    return False if completed and not unknown else None


_window_proc = C.WINFUNCTYPE(LONG_PTR, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class _WindowClass(C.Structure):
    _fields_ = [("style", W.UINT), ("proc", _window_proc), ("class_extra", INT),
                ("window_extra", INT), ("instance", HANDLE), ("icon", HANDLE),
                ("cursor", HANDLE), ("background", HANDLE), ("menu", W.LPCWSTR),
                ("class_name", W.LPCWSTR)]


class _NotifyIcon(C.Structure):
    _fields_ = [("size", W.DWORD), ("window", W.HWND), ("id", W.UINT), ("flags", W.UINT),
                ("callback", W.UINT), ("icon", W.HICON), ("tip", W.WCHAR * 128),
                ("state", W.DWORD), ("state_mask", W.DWORD), ("info", W.WCHAR * 256),
                ("version", W.UINT), ("title", W.WCHAR * 64), ("info_flags", W.DWORD),
                ("guid", C.c_ubyte * 16), ("balloon_icon", W.HICON)]


class _IconInfo(C.Structure):
    _fields_ = [("is_icon", W.BOOL), ("x", W.DWORD), ("y", W.DWORD),
                ("mask", W.HBITMAP), ("color", W.HBITMAP)]


_instance = _api(kernel32, "GetModuleHandleW", HANDLE, W.LPCWSTR)
_register = _api(user32, "RegisterClassW", W.ATOM, P(_WindowClass))
_unregister = _api(user32, "UnregisterClassW", W.BOOL, W.LPCWSTR, HANDLE)
_create_window = _api(user32, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR,
                      W.DWORD, INT, INT, INT, INT, W.HWND, HANDLE, HANDLE, W.LPVOID)
_default_proc = _api(user32, "DefWindowProcW", LONG_PTR, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_destroy_window = _api(user32, "DestroyWindow", W.BOOL, W.HWND)
_load_cursor = _api(user32, "LoadCursorW", HANDLE, HANDLE, HANDLE)
_registered_message = _api(user32, "RegisterWindowMessageW", W.UINT, W.LPCWSTR)
_post = _api(user32, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_set_pos = _api(user32, "SetWindowPos", W.BOOL, W.HWND, W.HWND, INT, INT, INT, INT, W.UINT)
_show = _api(user32, "ShowWindow", W.BOOL, W.HWND, INT)
_foreground = _api(user32, "SetForegroundWindow", W.BOOL, W.HWND)
_notify = _api(shell32, "Shell_NotifyIconW", W.BOOL, W.DWORD, P(_NotifyIcon))
_find_window = _api(user32, "FindWindowExW", W.HWND, W.HWND, W.HWND, W.LPCWSTR, W.LPCWSTR)
_window_rect = _api(user32, "GetWindowRect", W.BOOL, W.HWND, P(W.RECT))
_window_long = _api(user32, "GetWindowLongW", W.LONG, W.HWND, INT)
_window_at = _api(user32, "WindowFromPoint", W.HWND, W.POINT)
_ancestor = _api(user32, "GetAncestor", W.HWND, W.HWND, W.UINT)
_update_layer = _api(user32, "UpdateLayeredWindow", W.BOOL, W.HWND, W.HDC, P(W.POINT), P(W.SIZE),
                     W.HDC, P(W.POINT), W.COLORREF, W.LPCVOID, W.DWORD)
_font = _api(gdi32, "CreateFontW", W.HFONT, INT, INT, INT, INT, INT, W.DWORD, W.DWORD, W.DWORD,
             W.DWORD, W.DWORD, W.DWORD, W.DWORD, W.DWORD, W.LPCWSTR)
_select = _api(gdi32, "SelectObject", HANDLE, W.HDC, HANDLE)
_delete = _api(gdi32, "DeleteObject", W.BOOL, HANDLE)
_transparent = _api(gdi32, "SetBkMode", INT, W.HDC, INT)
_text_color = _api(gdi32, "SetTextColor", W.COLORREF, W.HDC, W.COLORREF)
_draw_text = _api(user32, "DrawTextW", INT, W.HDC, W.LPCWSTR, INT, P(W.RECT), W.UINT)
_get_dc = _api(user32, "GetDC", W.HDC, W.HWND)
_release_dc = _api(user32, "ReleaseDC", INT, W.HWND, W.HDC)
_copy_pixels = _api(gdi32, "BitBlt", W.BOOL, W.HDC, INT, INT, INT, INT, W.HDC, INT, INT, W.DWORD)
_compatible_dc = _api(gdi32, "CreateCompatibleDC", W.HDC, W.HDC)
_delete_dc = _api(gdi32, "DeleteDC", W.BOOL, W.HDC)
_dib = _api(gdi32, "CreateDIBSection", W.HBITMAP, W.HDC, W.LPCVOID, W.UINT, P(W.LPVOID), HANDLE, W.DWORD)
_flush = _api(gdi32, "GdiFlush", W.BOOL)
_mask_bitmap = _api(gdi32, "CreateBitmap", W.HBITMAP, INT, INT, W.UINT, W.UINT, W.LPVOID)
_create_icon = _api(user32, "CreateIconIndirect", W.HICON, P(_IconInfo))
_destroy_icon = _api(user32, "DestroyIcon", W.BOOL, W.HICON)
_create_menu = _api(user32, "CreatePopupMenu", HANDLE)
_append_menu = _api(user32, "AppendMenuW", W.BOOL, HANDLE, W.UINT, W.WPARAM, W.LPCWSTR)
_track_menu = _api(user32, "TrackPopupMenu", INT, HANDLE, W.UINT, INT, INT, INT, W.HWND, P(W.RECT))
_destroy_menu = _api(user32, "DestroyMenu", W.BOOL, HANDLE)
_cursor_pos = _api(user32, "GetCursorPos", W.BOOL, P(W.POINT))


def _compact_value(value):
    if value is None:
        return "–"
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            return "–"
        if abs(number) >= 1000:
            return "1k+" if number > 0 else "−k"
        if -1 < number < 0:
            return "−0"
        return str(int(number))
    except (ValueError, InvalidOperation):
        return "–"


def _light_taskbar():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return bool(winreg.QueryValueEx(key, "SystemUsesLightTheme")[0])
    except OSError:
        return False


def _taskbar_space(monitor, probe):
    name = "Shell_TrayWnd" if monitor.primary else "Shell_SecondaryTrayWnd"
    hwnd = None
    rect = W.RECT()
    while hwnd := _find_window(None, hwnd, name, None):
        # Explorer drops the bar's topmost style while a fullscreen app covers it.
        if not _is_visible(hwnd) or not _window_long(hwnd, -20) & 0x8:
            continue
        if not _window_rect(hwnd, C.byref(rect)):
            continue
        bar = _rect_tuple(rect)
        if not (monitor.bounds[0] <= bar[0] < monitor.bounds[2] and
                monitor.bounds[1] <= bar[1] < monitor.bounds[3]):
            continue
        tray_left = None
        for control in ("TrayNotifyWnd", "ClockButton", "TrayClockWClass"):
            child = _find_window(hwnd, None, control, None)
            if child and _is_visible(child) and _window_rect(child, C.byref(rect)):
                tray_left = rect.left
                break
        buttons = probe.buttons(hwnd, bar)
        space = free_space(monitor.bounds, bar, monitor.dpi, tray_left, buttons)
        if space:
            return hwnd, space
    return None


@contextmanager
def _drawing_font(dc, face, size, weight=400):
    # Grayscale antialiasing avoids ClearType colour fringes on transparent pixels.
    font = _font(-size, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 4, 0, face)
    previous = _select(dc, font)
    try:
        yield
    finally:
        _select(dc, previous)
        _delete(font)


@contextmanager
def _surface(width, height):
    # Top-down 32-bit BI_RGB bitmap. Draw a white coverage mask on black.
    header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
    dc = _compatible_dc(None)
    bits = W.LPVOID()
    bitmap = _dib(dc, header, 0, C.byref(bits), None, 0)
    if not bitmap:
        _delete_dc(dc)
        raise C.WinError(C.get_last_error())
    old = _select(dc, bitmap)
    try:
        C.memset(bits, 0, width * height * 4)
        _transparent(dc, 1)
        _text_color(dc, 0xFFFFFF)
        pixels = (C.c_uint32 * (width * height)).from_address(bits.value)
        yield dc, pixels, old
    finally:
        _select(dc, old)
        _delete(bitmap)
        _delete_dc(dc)


def _apply_alpha(pixels, light, background=0):
    # UpdateLayeredWindow and CreateIconIndirect take premultiplied BGRA.
    _flush()
    ink = 24 if light else 255
    for index, pixel in enumerate(pixels):
        alpha = pixel & 0xFF
        gray = ink * alpha // 255
        pixels[index] = (max(alpha, background) << 24) | (gray * 0x010101)


def _background_is_light(box, fallback):
    # Translucent taskbars may show very different wallpapers on each display.
    # Sample the two empty margins so the text cannot influence its own colour.
    x, y, width, height = box
    with _surface(width, height) as (dc, pixels, _):
        screen = _get_dc(None)
        if not screen:
            return fallback
        try:
            if not _copy_pixels(dc, 0, 0, width, height, screen, x, y, 0x00CC0020):  # SRCCOPY
                return fallback
        finally:
            _release_dc(None, screen)
        _flush()
        levels = []
        for row in (1, height - 2):
            for column in range(2, width - 2, 4):
                rgb = pixels[row * width + column]
                red, green, blue = rgb >> 16 & 255, rgb >> 8 & 255, rgb & 255
                levels.append((red * 299 + green * 587 + blue * 114) // 1000)
        average = sum(levels) / len(levels)
        return average >= (122 if fallback else 142)


def _number_icon(text, light):
    size = 32
    with _surface(size, size) as (dc, pixels, old):
        rect = W.RECT(0, 0, size, size)
        with _drawing_font(dc, "Segoe UI", min(27, 49 // len(text)), 600):
            _draw_text(dc, text, -1, C.byref(rect), 0x25)
        _apply_alpha(pixels, light)
        # CreateIconIndirect requires both bitmaps to be detached from a DC.
        bitmap = _select(dc, old)
        mask = _mask_bitmap(size, size, 1, 1, C.create_string_buffer(size * size // 8))
        try:
            return _create_icon(C.byref(_IconInfo(True, 0, 0, mask, bitmap)))
        finally:
            _delete(mask)


def _readout_parts(value, dpi):
    scale = dpi / 96
    face = "Segoe Fluent Icons" if sys.getwindowsversion().build >= 22000 else "Segoe MDL2 Assets"
    return (
        ("\ue945", face, round(16 * scale)),
        (value if value is not None else "—", "Segoe UI", round(12 * scale)),
        ("度", "Microsoft YaHei UI", round(12 * scale)),
    )


@lru_cache(maxsize=16)
def _readout_layout(value, dpi):
    scale = dpi / 96
    x = round(5 * scale)
    parts = []
    dc = _compatible_dc(None)
    try:
        for text, face, size in _readout_parts(value, dpi):
            with _drawing_font(dc, face, size):
                rect = W.RECT()
                _draw_text(dc, text, -1, C.byref(rect), 0x420)  # DT_CALCRECT | DT_SINGLELINE
            parts.append((text, face, size, x, x + rect.right))
            x += rect.right + round(3 * scale)
    finally:
        _delete_dc(dc)
    return x + round(2 * scale), round(26 * scale), parts


def _draw_readout(hwnd, box, parts, light):
    x, y, width, height = box
    with _surface(width, height) as (dc, pixels, _):
        for text, face, size, start, end in parts:
            with _drawing_font(dc, face, size):
                rect = W.RECT(start, 0, end, height)
                _draw_text(dc, text, -1, C.byref(rect), 0x25)  # Center a single line.
        # Alpha 1 keeps gaps between glyphs clickable without a visible tile.
        _apply_alpha(pixels, light, background=1)
        blend = (C.c_ubyte * 4)(0, 0, 255, 1)  # AC_SRC_OVER, AC_SRC_ALPHA
        return _update_layer(hwnd, None, W.POINT(x, y), W.SIZE(width, height),
                             dc, W.POINT(), 0, blend, 2)  # ULW_ALPHA


class WindowsShell:
    """Own on the Tk thread. Its event loop also delivers messages to this HWND."""

    TRAY_MESSAGE = 0x8001

    def __init__(self, tk_root, on_settings, on_refresh, on_exit):
        self.root = tk_root
        self._actions = {1: on_settings, 2: on_refresh, 3: on_exit}
        self._value = None
        self._monitor = ""
        self._probe = TaskbarProbe()
        self._readout = None
        self._light = _light_taskbar()
        self._contrast_check = 0
        self._timer = None
        self._input_timer = None
        self._pending = deque()
        self._installed = False
        self._closed = False
        self._taskbar_created = _registered_message("TaskbarCreated")
        self._proc = _window_proc(self._handle)
        self._class_name = f"ECNU.Electricity.{os.getpid()}.{id(self)}"
        self._instance = _instance(None)
        wc = _WindowClass(proc=self._proc, instance=self._instance, cursor=_load_cursor(None, 32512),
                          class_name=self._class_name)
        if not _register(C.byref(wc)):
            raise C.WinError(C.get_last_error())
        # WS_EX_NOACTIVATE | WS_EX_LAYERED | WS_EX_TOOLWINDOW. This top-level
        # popup also receives Explorer's restart broadcast when hidden.
        self._hwnd = _create_window(0x08080080, self._class_name, "宿舍电量", 0x80000000,
                                    0, 0, 0, 0, None, None, self._instance, None)
        if not self._hwnd:
            error = C.WinError(C.get_last_error())
            _unregister(self._class_name, self._instance)
            raise error
        self._data = _NotifyIcon(size=C.sizeof(_NotifyIcon), window=self._hwnd, id=1,
                                 flags=0x87, callback=self.TRAY_MESSAGE, tip="宿舍电量 · 等待查询")
        self._icon_key = ("–", self._light)
        self._data.icon = _number_icon(*self._icon_key)
        self._maintain()
        self._dispatch_actions()

    def _dispatch_actions(self):
        # Tcl's Windows event pump can invoke a native WndProc while _tkinter
        # has released its thread state. Only enter Tk from this Tcl timer.
        while self._pending and not self._closed:
            self._actions[self._pending.popleft()]()
        if not self._closed:
            self._input_timer = self.root.after(160, self._dispatch_actions)

    def _install_icon(self):
        if _notify(0, C.byref(self._data)):  # NIM_ADD, then NIM_SETVERSION
            self._installed = True
            self._data.version = 4
            _notify(4, C.byref(self._data))

    def _maintain(self):
        try:
            light = _light_taskbar()
            if self._light != light:
                self._light = light
                self._update_icon()
            if not self._installed:
                self._install_icon()
            if self._monitor:
                self._position_readout()
        finally:
            self._timer = self.root.after(1000, self._maintain)

    def set_monitor(self, id_or_empty):
        self._monitor = id_or_empty or ""
        self._position_readout()

    def _hide_readout(self):
        if self._readout is not None:
            _show(self._hwnd, 0)
            self._readout = None

    def _position_readout(self):
        monitors = list_monitors() if self._monitor else []
        selected = next((m for m in monitors if m.id == self._monitor), None)
        target = _taskbar_space(selected, self._probe) if selected else None
        if target is None:
            self._hide_readout()
            return
        taskbar, space = target
        width, height, parts = _readout_layout(self._value, selected.dpi)
        box = space.place(width, min(height, space.bottom - space.top))
        if not box:
            self._hide_readout()
            return
        moved = self._readout is None or self._readout[:2] != (taskbar, box)
        light = self._light if moved else self._readout[-1]
        if moved or time.monotonic() >= self._contrast_check:
            light = _background_is_light(box, light)
            self._contrast_check = time.monotonic() + 4
        state = taskbar, box, selected.dpi, self._value, light
        if state != self._readout:
            if not _draw_readout(self._hwnd, box, parts, light):
                self._hide_readout()
                return
            self._readout = state
        else:
            # Explorer can move the taskbar above the strip after a click.
            # Only raise it over the taskbar itself, never over other popups.
            x, y, w, h = box
            top = _window_at(W.POINT(x + w // 2, y + h // 2))
            if _is_visible(self._hwnd) and _ancestor(top, 2) != taskbar:
                return
        _set_pos(self._hwnd, -1, 0, 0, 0, 0, 0x0053)  # Show topmost without activating or resizing.

    def update_reading(self, value_str_or_none, tooltip_text):
        self._value = str(value_str_or_none) if value_str_or_none is not None else None
        tip = tooltip_text.encode("utf-16-le")[:254].decode("utf-16-le", errors="ignore")
        self._data.tip = tip
        self._update_icon()
        if self._monitor:
            self._position_readout()

    def notify_low_power(self, value: str, threshold: str, *, preview: bool = False) -> bool:
        """Return whether Windows accepted the alert. System settings control its visibility."""
        if self._closed:
            return False
        # Keep NIF_INFO off the persistent icon: refreshing its tooltip must
        # never replay an alert or include the room number in a notification.
        alert = _NotifyIcon(
            size=C.sizeof(_NotifyIcon), window=self._data.window, id=self._data.id,
            flags=0x10,  # NIF_INFO
            title="低电量提醒预览" if preview else "宿舍电量不足",
            info=(f"示例电量 {value} 度，低于提醒值 {threshold} 度。实际读数未改变。" if preview else
                  f"剩余 {value} 度，低于提醒值 {threshold} 度。请及时购电。"),
            info_flags=1 if preview else 2,  # NIIF_INFO or NIIF_WARNING
        )
        if self._installed:
            if _notify(1, C.byref(alert)):  # NIM_MODIFY
                return True
            # A rejected alert need not mean the tray icon was lost. Never
            # try to add a duplicate if ordinary icon updates still work.
            if _notify(1, C.byref(self._data)):
                return False
        # Explorer might have restarted before the maintenance timer ran.
        self._installed = False
        self._install_icon()
        return self._installed and bool(_notify(1, C.byref(alert)))

    def _update_icon(self):
        key = _compact_value(self._value), self._light
        previous = None
        if self._icon_key != key:
            icon = _number_icon(*key)
            if icon:
                previous, self._data.icon = self._data.icon, icon
                self._icon_key = key
        if self._installed and not _notify(1, C.byref(self._data)):  # NIM_MODIFY
            self._installed = False
        if previous:
            _destroy_icon(previous)

    def _menu(self):
        menu = _create_menu()
        if not menu:
            return
        try:
            title = f"剩余 {self._value} 度" if self._value is not None else "尚无电量读数"
            _append_menu(menu, 0x1, 0, title)
            _append_menu(menu, 0x800, 0, None)
            for i, name in ((2, "立即查询"), (1, "设置"), (3, "退出")):
                _append_menu(menu, 0, i, name)
            point = W.POINT()
            _cursor_pos(C.byref(point))
            _foreground(self._hwnd)
            choice = _track_menu(menu, 0x0102, point.x, point.y, 0, self._hwnd, None)
            _post(self._hwnd, 0, 0, 0)
        finally:
            _destroy_menu(menu)
        if choice in self._actions:
            self._pending.append(choice)

    def _handle(self, hwnd, message, wparam, lparam):
        if message == self._taskbar_created:
            self._installed = False  # The maintenance timer restores it after Explorer is ready.
            return 0
        if message == self.TRAY_MESSAGE:
            event = lparam & 0xFFFF
            if event == 0x007B:  # WM_CONTEXTMENU
                self._menu()
            elif event in (0x0400, 0x0401, 0x0405):  # NIN_SELECT, NIN_KEYSELECT, NIN_BALLOONUSERCLICK
                self._pending.append(1)
            return 0
        if message == 0x0202:  # WM_LBUTTONUP on the readout
            self._pending.append(1)
            return 0
        if message == 0x007B:
            self._menu()
            return 0
        return _default_proc(hwnd, message, wparam, lparam)

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.root.after_cancel(self._timer)
        self.root.after_cancel(self._input_timer)
        _notify(2, C.byref(self._data))  # NIM_DELETE
        _destroy_window(self._hwnd)
        _unregister(self._class_name, self._instance)
        if self._data.icon:
            _destroy_icon(self._data.icon)
