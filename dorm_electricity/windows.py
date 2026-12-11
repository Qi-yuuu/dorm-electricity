"""Windows notification icon, per-monitor readout, and current-user startup."""

import ctypes as C
from collections import deque
from ctypes import wintypes as W
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import os
from pathlib import Path
import subprocess
import sys
import winreg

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


class _Paint(C.Structure):
    _fields_ = [("dc", W.HDC), ("erase", W.BOOL), ("rect", W.RECT), ("restore", W.BOOL),
                ("incremental", W.BOOL), ("reserved", C.c_ubyte * 32)]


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
_begin_paint = _api(user32, "BeginPaint", W.HDC, W.HWND, P(_Paint))
_end_paint = _api(user32, "EndPaint", W.BOOL, W.HWND, P(_Paint))
_client_rect = _api(user32, "GetClientRect", W.BOOL, W.HWND, P(W.RECT))
_invalidate = _api(user32, "InvalidateRect", W.BOOL, W.HWND, P(W.RECT), W.BOOL)
_fill = _api(user32, "FillRect", INT, W.HDC, P(W.RECT), W.HBRUSH)
_brush = _api(gdi32, "CreateSolidBrush", W.HBRUSH, W.COLORREF)
_font = _api(gdi32, "CreateFontW", W.HFONT, INT, INT, INT, INT, INT, W.DWORD, W.DWORD, W.DWORD,
             W.DWORD, W.DWORD, W.DWORD, W.DWORD, W.DWORD, W.LPCWSTR)
_select = _api(gdi32, "SelectObject", HANDLE, W.HDC, HANDLE)
_delete = _api(gdi32, "DeleteObject", W.BOOL, HANDLE)
_transparent = _api(gdi32, "SetBkMode", INT, W.HDC, INT)
_text_color = _api(gdi32, "SetTextColor", W.COLORREF, W.HDC, W.COLORREF)
_draw_text = _api(user32, "DrawTextW", INT, W.HDC, W.LPCWSTR, INT, P(W.RECT), W.UINT)
_get_dc = _api(user32, "GetDC", W.HDC, W.HWND)
_release_dc = _api(user32, "ReleaseDC", INT, W.HWND, W.HDC)
_compatible_dc = _api(gdi32, "CreateCompatibleDC", W.HDC, W.HDC)
_delete_dc = _api(gdi32, "DeleteDC", W.BOOL, W.HDC)
_color_bitmap = _api(gdi32, "CreateCompatibleBitmap", W.HBITMAP, W.HDC, INT, INT)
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


def _paint_text(dc, rect, text, font_size, weight):
    # COLORREF uses BGR. Use an opaque background so icons work on either taskbar theme.
    brush = _brush(0x3F3B16)
    _fill(dc, C.byref(rect), brush)
    _delete(brush)
    font = _font(-font_size, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 4, 0, "Microsoft YaHei UI")
    old_font = _select(dc, font)
    _transparent(dc, 1)
    _text_color(dc, 0xF3FFF2)
    _draw_text(dc, text, -1, C.byref(rect), 0x001 | 0x004 | 0x020 | 0x800)  # center, single line
    _select(dc, old_font)
    _delete(font)


def _number_icon(text):
    size = 32
    dc = _get_dc(None)
    memory = _compatible_dc(dc)
    color = _color_bitmap(dc, size, size)
    _release_dc(None, dc)
    old = _select(memory, color)
    font_size = min(27, 47 // max(1, len(text)))
    _paint_text(memory, W.RECT(0, 0, size, size), text, font_size, 700)
    _select(memory, old)
    _delete_dc(memory)
    # The zero-filled 1bpp AND mask marks the entire numbered tile as opaque.
    mask = _mask_bitmap(size, size, 1, 1, C.create_string_buffer(size * size // 8))
    icon = _create_icon(C.byref(_IconInfo(True, 0, 0, mask, color)))
    _delete(mask)
    _delete(color)
    return icon


def _badge_rect(monitor, value):
    left, top, right, bottom = monitor.work
    scale = monitor.dpi / 96
    margin = round(5 * scale)
    width = min(right - left, round(max(86, 35 + len(value or "—") * 11) * scale))
    height = min(bottom - top, round(30 * scale))
    x, y = right - margin - width, bottom - margin - height
    screen_left, screen_top, screen_right, screen_bottom = monitor.bounds
    # Choose the work-area edge bordering the taskbar (also handles a top/left taskbar).
    reservations = (bottom < screen_bottom, right < screen_right, left > screen_left, top > screen_top)
    if reservations[2] and not any(reservations[:2]):
        x = left + margin
    elif reservations[3] and not any(reservations[:3]):
        y = top + margin
    return max(left, x), max(top, y), width, height


class WindowsShell:
    """Own on the Tk thread. Its event loop also delivers messages to this HWND."""

    TRAY_MESSAGE = 0x8001

    def __init__(self, tk_root, on_settings, on_refresh, on_exit):
        self.root = tk_root
        self._actions = {1: on_settings, 2: on_refresh, 3: on_exit}
        self._value = None
        self._monitor = ""
        self._box = None
        self._dpi = 96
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
        # A real hidden top-level window receives Explorer's restart broadcast.
        # WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW and WS_POPUP also suit the optional readout.
        self._hwnd = _create_window(0x08000080, self._class_name, "宿舍电量", 0x80000000,
                                    0, 0, 0, 0, None, None, self._instance, None)
        if not self._hwnd:
            error = C.WinError(C.get_last_error())
            _unregister(self._class_name, self._instance)
            raise error
        self._data = _NotifyIcon(size=C.sizeof(_NotifyIcon), window=self._hwnd, id=1,
                                 flags=0x87, callback=self.TRAY_MESSAGE, tip="宿舍电量 · 等待查询")
        self._icon_text = "–"
        self._data.icon = _number_icon(self._icon_text)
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
        if not self._installed:
            self._install_icon()
        if self._monitor:
            self._position_badge()
        self._timer = self.root.after(4000, self._maintain)

    def set_monitor(self, id_or_empty):
        self._monitor = id_or_empty or ""
        self._position_badge()

    def _position_badge(self):
        monitors = list_monitors() if self._monitor else []
        selected = next((m for m in monitors if m.id == self._monitor), None)
        if selected is None:
            if self._box is not None:
                _show(self._hwnd, 0)
                self._box = None
            return
        box = _badge_rect(selected, self._value)
        if box != self._box or selected.dpi != self._dpi:
            self._box, self._dpi = box, selected.dpi
            _set_pos(self._hwnd, -1, *box, 0x0010 | 0x0040)  # topmost; show without activating
            _invalidate(self._hwnd, None, False)

    def update_reading(self, value_str_or_none, tooltip_text):
        self._value = str(value_str_or_none) if value_str_or_none is not None else None
        tip = tooltip_text.encode("utf-16-le")[:254].decode("utf-16-le", errors="ignore")
        self._data.tip = tip
        text = _compact_value(self._value)
        previous = None
        if self._icon_text != text:
            icon = _number_icon(text)
            if icon:
                previous, self._data.icon = self._data.icon, icon
                self._icon_text = text
        if self._installed and not _notify(1, C.byref(self._data)):  # NIM_MODIFY
            self._installed = False
        if previous:
            _destroy_icon(previous)
        if self._monitor:
            self._position_badge()
            _invalidate(self._hwnd, None, False)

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
            elif event in (0x0400, 0x0401):  # NIN_SELECT, NIN_KEYSELECT
                self._pending.append(1)
            return 0
        if message == 0x000F:  # WM_PAINT
            ps = _Paint()
            dc = _begin_paint(hwnd, C.byref(ps))
            rect = W.RECT()
            _client_rect(hwnd, C.byref(rect))
            text = f"{self._value} 度" if self._value is not None else "— 度"
            _paint_text(dc, rect, text, round(15 * self._dpi / 96), 600)
            _end_paint(hwnd, C.byref(ps))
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
