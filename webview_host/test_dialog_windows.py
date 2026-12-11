"""Optional Windows GUI regression. Requires pywin32 and cryptography.

All test windows live on a private non-input desktop. Button messages target
only the host started for the synthetic HTTPS fixture.
"""
import ctypes
from ctypes import wintypes
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

import win32con
import win32event
import win32gui
import win32job
import win32process

from test_host import ROOT, check


user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                       wintypes.LPARAM, wintypes.UINT, wintypes.UINT, ctypes.c_void_p]


def window_text(hwnd):
    buffer = ctypes.create_unicode_buffer(3000)
    user32.SendMessageTimeoutW(hwnd, win32con.WM_GETTEXT, len(buffer), ctypes.addressof(buffer),
                               win32con.SMTO_ABORTIFHUNG, 700, None)
    return buffer.value


def inspect_notice(pid, expected_text, choice):
    until = time.monotonic() + 10
    while time.monotonic() < until:
        matches = []

        def top(hwnd, _):
            if (win32process.GetWindowThreadProcessId(hwnd)[1] == pid and win32gui.IsWindowVisible(hwnd)
                    and win32gui.GetWindowText(hwnd) in ("学校页面提示", "核对用电查询须知")):
                matches.append(hwnd)
            return True

        win32gui.EnumWindows(top, None)
        if matches:
            assert len(matches) == 1
            children = []
            win32gui.EnumChildWindows(matches[0], lambda hwnd, _: children.append(hwnd) or True, None)
            buttons = {window_text(h): h for h in children if "button" in win32gui.GetClassName(h).lower()}
            if choice in buttons:
                assert any(window_text(h) == expected_text for h in children)
                assert set(buttons) == ({"确定"} if choice == "确定" else {"是，继续查询", "否，停止查询"})
                win32gui.PostMessage(buttons[choice], win32con.BM_CLICK, 0, 0)
                return
        time.sleep(0.04)
    raise AssertionError("The isolated host did not present the expected notice")


def private_desktop():
    name = "DormDialogTest" + uuid.uuid4().hex
    user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPVOID,
                                      wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID]
    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    desktop = user32.CreateDesktopW(name, None, None, 0, 0x1ff, None)
    if not desktop:
        raise ctypes.WinError(ctypes.get_last_error())
    job = win32job.CreateJobObject(None, name)
    limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
    try:
        with tempfile.TemporaryFile(dir=ROOT / "build") as log, open(os.devnull, "rb") as null:
            si = win32process.STARTUPINFO()
            si.lpDesktop = "winsta0\\" + name
            si.dwFlags = win32con.STARTF_USESTDHANDLES | win32con.STARTF_USESHOWWINDOW
            si.wShowWindow = win32con.SW_HIDE
            for f in (null, log):
                os.set_inheritable(f.fileno(), True)
            si.hStdInput = msvcrt.get_osfhandle(null.fileno())
            si.hStdOutput = si.hStdError = msvcrt.get_osfhandle(log.fileno())
            args = [sys.executable, str(Path(__file__).resolve()), name]
            env = dict(os.environ, PYTHONIOENCODING="utf-8")
            p, thread, _, _ = win32process.CreateProcess(sys.executable, subprocess.list2cmdline(args),
                                                        None, None, True, win32con.CREATE_SUSPENDED,
                                                        env, str(ROOT), si)
            try:
                win32job.AssignProcessToJobObject(job, p)
                win32process.ResumeThread(thread)
                if win32event.WaitForSingleObject(p, 55000) != 0:
                    raise TimeoutError("Isolated test timed out")
                log.seek(0)
                print(log.read().decode("utf-8"))
                if win32process.GetExitCodeProcess(p):
                    raise AssertionError("Private desktop checks failed")
            finally:
                thread.Close()
                p.Close()
    finally:
        job.Close()
        user32.CloseDesktop(desktop)


def current_desktop():
    user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
    user32.GetThreadDesktop.restype = wintypes.HANDLE
    user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                                 wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    name = ctypes.create_unicode_buffer(128)
    needed = wintypes.DWORD()
    handle = user32.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId())
    if not user32.GetUserObjectInformationW(handle, 2, name, ctypes.sizeof(name), ctypes.byref(needed)):
        raise ctypes.WinError(ctypes.get_last_error())
    return name.value


if __name__ == "__main__":
    if len(sys.argv) == 1:
        private_desktop()
    else:
        assert sys.argv[1].startswith("DormDialogTest") and current_desktop() == sys.argv[1]
        with tempfile.TemporaryDirectory(dir=ROOT / "build", prefix="webview-dialog-test-") as directory:
            check(Path(directory), inspect_notice)
            time.sleep(1)
