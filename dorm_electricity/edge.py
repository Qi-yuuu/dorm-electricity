"""Install the native messaging bridge and launch Microsoft Edge."""

import json
import os
import struct
import subprocess
import sys
import tempfile
import winreg
from pathlib import Path

from .config import app_dir
from .store import handle_message

EXTENSION_ID = "djogcienambmbpfgacajmdjabpbpepjc"
ORIGIN = f"chrome-extension://{EXTENSION_ID}/"
HOST = "cn.ecnu.dorm_electricity"
EXTENSIONS_URL = "edge://extensions/"
EDGE_HOST_KEY = rf"Software\Microsoft\Edge\NativeMessagingHosts\{HOST}"
_PREVIOUS_HOST_KEY = rf"Software\Google\Chrome\NativeMessagingHosts\{HOST}"


def _write_directory(directory):
    # MSIX can merge a real, existing directory with private copies of its
    # files. Only the physical path of a newly created file identifies where
    # this process will actually write the SQLite database and extension.
    fd, name = tempfile.mkstemp(dir=directory, prefix="session-", suffix=".tmp")
    os.close(fd)
    marker = Path(name)
    try:
        return marker.resolve(strict=True).parent
    finally:
        marker.unlink(missing_ok=True)


def use_desktop_session(background):
    """Keep Explorer, Edge's native host and the UI in the same AppData view."""
    directory = app_dir()
    directory.mkdir(parents=True, exist_ok=True)
    physical = _write_directory(directory)
    packages = Path(os.environ.get("LOCALAPPDATA", directory.parent)) / "Packages"
    if not (physical.is_relative_to(packages) and "localcache" in physical.as_posix().lower().split("/")):
        return False
    if "--desktop-session" in sys.argv:
        raise OSError("Windows 仍在使用应用的私有目录。请从资源管理器双击 DormElectricity.exe。")
    args = [] if getattr(sys, "frozen", False) else [str(Path(__file__).resolve().parents[1] / "run.py")]
    args.append("--desktop-session")
    if "--restore-window" in sys.argv:
        args.append("--restore-window")
    if background:
        args.append("--background")
    env = dict(os.environ, ECNU_DESKTOP_EXE=sys.executable, ECNU_DESKTOP_ARGS=subprocess.list2cmdline(args),
               PYINSTALLER_RESET_ENVIRONMENT="1")
    # Ask the existing desktop shell to launch it, preserving the normal user's
    # registry and filesystem view even if our parent was a packaged app.
    script = ("$ErrorActionPreference='Stop'; "
              "$shell=New-Object -ComObject Shell.Application; "
              "$desktop=$shell.Windows().FindWindowSW(0,0,8,0,1); "
              "$desktop.Document.Application.ShellExecute($env:ECNU_DESKTOP_EXE,"
              "$env:ECNU_DESKTOP_ARGS,'','open',1)")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    completed = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
                               creationflags=subprocess.CREATE_NO_WINDOW, env=env)
    if completed.returncode:
        raise OSError("无法从 Windows 桌面启动程序。请从资源管理器双击 DormElectricity.exe。")
    return True


def _write_changed(path, data):
    if path.is_file() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp_path = Path(temp.name)
        try:
            temp.write(data)
            temp.flush()
        except BaseException:
            temp.close()
            temp_path.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def _remove_previous_registration(manifest):
    # Older versions wrote the same manifest into a second browser's registry.
    # Remove only our own default value, preserving custom paths and siblings.
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PREVIOUS_HOST_KEY, 0,
                            winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            target, kind = winreg.QueryValueEx(key, "")
            if kind != winreg.REG_SZ or not isinstance(target, str):
                return
            path = Path(target)
            if not path.is_absolute() or path.resolve() != manifest.resolve():
                return
            winreg.DeleteValue(key, "")
            children, values, _ = winreg.QueryInfoKey(key)
            if children == 0 and values == 0:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, _PREVIOUS_HOST_KEY)
    except (FileNotFoundError, PermissionError):
        # A missing or locked legacy registration should not prevent Edge startup.
        pass


def prepare_bridge():
    directory = app_dir()
    extension = directory / "extension"
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    source = root / "extension"
    if not (source / "manifest.json").is_file():
        raise FileNotFoundError("找不到随程序提供的 Edge 扩展。")
    for path in source.rglob("*"):
        if path.is_file():
            _write_changed(extension / path.relative_to(source), path.read_bytes())
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable)
    else:
        executable = directory / "native.cmd"
        # Edge accepts a batch host for running the app from a source checkout.
        # Switch cmd.exe to UTF-8 before it reads the paths on the following line.
        quoted = subprocess.list2cmdline([sys.executable, str(root / "run.py")]).replace("%", "%%")
        launcher = "@echo off\r\nchcp 65001 >nul\r\n" + quoted + " %*\r\n"
        _write_changed(executable, launcher.encode("utf-8"))
    manifest = directory / "native-host.json"
    contents = {"name": HOST, "description": "ECNU dorm electricity reader", "path": str(executable),
                "type": "stdio", "allowed_origins": [ORIGIN]}
    _write_changed(manifest, json.dumps(contents, ensure_ascii=False, indent=2).encode("utf-8"))
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, EDGE_HOST_KEY, 0, winreg.KEY_WRITE) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest))
    _remove_previous_registration(manifest)
    return extension.resolve(strict=True)


def _launch_edge(url):
    candidates = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as key:
                candidates.append(Path(winreg.QueryValueEx(key, "")[0].strip('"')))
        except OSError:
            pass
    for variable in ("ProgramFiles", "LOCALAPPDATA", "ProgramFiles(x86)"):
        if os.environ.get(variable):
            candidates.append(Path(os.environ[variable]) / "Microsoft/Edge/Application/msedge.exe")
    for executable in candidates:
        if executable.name.casefold() == "msedge.exe" and executable.is_file():
            subprocess.Popen([str(executable), url], close_fds=True,
                             env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))
            return
    raise FileNotFoundError("找不到 Microsoft Edge。请安装 Microsoft Edge 后再试。")


def launch_query(token):
    _launch_edge(f"{ORIGIN}query.html#{token}")


def show_installation():
    _launch_edge(EXTENSIONS_URL)


def show_background_settings():
    _launch_edge(f"{ORIGIN}background.html")


def _pipe(handle_id, mode):
    # Windowed PyInstaller/pythonw has no sys.stdin/sys.stdout. Edge supplies
    # redirected Win32 handles. Open a duplicate so the original remains valid.
    import _winapi
    import msvcrt

    proc = _winapi.GetCurrentProcess()
    original = _winapi.GetStdHandle(handle_id)
    duplicate = _winapi.DuplicateHandle(proc, original, proc, 0, False, _winapi.DUPLICATE_SAME_ACCESS)
    access = os.O_RDONLY if mode == "rb" else os.O_WRONLY
    return os.fdopen(msvcrt.open_osfhandle(duplicate, access | os.O_BINARY), mode)


def native_main():
    if len(sys.argv) < 2 or sys.argv[1] != ORIGIN:
        return
    with _pipe(-10, "rb") as incoming, _pipe(-11, "wb") as outgoing:
        header = incoming.read(4)
        if len(header) != 4:
            return
        length, = struct.unpack("<I", header)
        if not 0 < length <= 32_768:
            return
        raw = incoming.read(length)
        if len(raw) != length:
            return
        try:
            response = handle_message(json.loads(raw.decode("utf-8")))
        except (ValueError, OSError):
            response = {"ok": False}
        body = json.dumps(response, ensure_ascii=False).encode("utf-8")
        outgoing.write(struct.pack("<I", len(body)) + body)
        outgoing.flush()
