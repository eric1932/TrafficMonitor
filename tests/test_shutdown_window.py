"""Exercise only a new TrafficMonitor process on a disposable Windows CI host.

No logoff/shutdown API or message broadcast is used. Every message goes to
the main dialog of a child process started in an empty portable directory.
"""
import ctypes as ct
from ctypes import wintypes as wt
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
ENDSESSION_CLOSEAPP = 1
user32 = ct.WinDLL("user32", use_last_error=True)
callback = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = (callback, wt.LPARAM)
user32.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
user32.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ct.c_int)
send = user32.SendMessageTimeoutW
send.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT,
                 ct.POINTER(ct.c_size_t))
send.restype = ct.c_ssize_t


def owner(hwnd):
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    return pid.value


def main_dialog(child):
    found = []

    @callback
    def visit(hwnd, _):
        if owner(hwnd) == child.pid:
            name = ct.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, name, len(name))
            if name.value == "TrafficMonitor_r7XZaS4p":
                found.append(hwnd)
        return True

    for _ in range(200):
        if child.poll() is not None:
            raise RuntimeError(f"TrafficMonitor exited at startup: {child.returncode:#x}")
        user32.EnumWindows(visit, 0)
        if found:
            return found[0]
        time.sleep(.1)
    raise TimeoutError("No main dialog in the test process")


def check(child, directory, baseline):
    hwnd = main_dialog(child)

    def message(msg, value, flags):
        if child.poll() is not None or not hwnd or owner(hwnd) != child.pid:
            raise RuntimeError("Lost the test process window")
        result = ct.c_size_t()
        ct.set_last_error(0)
        if not send(hwnd, msg, value, flags, 0x0002, 10000, ct.byref(result)):
            raise ct.WinError(ct.get_last_error())
        print(f"message={msg:#06x} wParam={value} lParam={flags:#010x} reply={result.value}",
              flush=True)
        return result.value

    backup = directory / "history_traffic.dat.bak"
    history = directory / "history_traffic.dat"
    if message(WM_QUERYENDSESSION, 0, ENDSESSION_CLOSEAPP) != int(not baseline):
        raise AssertionError("Unexpected ENDSESSION_CLOSEAPP vote")
    if baseline:
        print("Reproduced the veto in the unmodified MFC application")
        return
    message(WM_ENDSESSION, 0, ENDSESSION_CLOSEAPP)
    for flags in (0, 0x80000000, 0x80000001, 0x40000000, 0xc0000001):
        if message(WM_QUERYENDSESSION, 0, flags) != 1:
            raise AssertionError(f"Unexpected veto for {flags:#x}")
        message(WM_ENDSESSION, 0, flags)
    if backup.exists():
        raise AssertionError("A cancelled request created an exit backup")
    if message(WM_QUERYENDSESSION, 0, ENDSESSION_CLOSEAPP) != 1:
        raise AssertionError("Repeated close-app query failed")
    message(WM_ENDSESSION, 1, ENDSESSION_CLOSEAPP)
    if not backup.is_file() or not history.stat().st_size or backup.read_bytes() != history.read_bytes():
        raise AssertionError("Expected a nonempty history file and matching backup")
    print("Passed six query/cancellation cases and a confirmed end with a matching backup")


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("This test requires a GitHub-hosted Windows runner")
    source = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as scratch:
        folder = Path(scratch)
        exe = folder / "TrafficMonitor.exe"
        shutil.copy2(source / exe.name, exe)
        for dll in source.glob("*.dll"):
            shutil.copy2(dll, folder)
        (folder / "global_cfg.ini").write_text("[config]\nportable_mode = true\n", encoding="ascii")
        (folder / "config.ini").write_text(
            "[general]\ncheck_update_when_start = false\nhardware_monitor_item = 0\n"
            "[config]\nshow_task_bar_wnd = false\nhide_main_window = 1\nshow_notify_icon = true\n",
            encoding="ascii")
        child = subprocess.Popen([str(exe)], cwd=folder)
        try:
            check(child, folder, sys.argv[2] == "Baseline-x64")
        finally:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=10)


if __name__ == "__main__":
    main()
