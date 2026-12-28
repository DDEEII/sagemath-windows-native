"""Exercise Ctrl+C in a private, hidden Windows console and check end-to-end status."""

import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path


def private_console(exe, root):
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    handler_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

    @handler_type
    def handler(event):
        return event == 0

    k.SetConsoleCtrlHandler.argtypes = (handler_type, wintypes.BOOL)
    k.GetConsoleProcessList.argtypes = (ctypes.POINTER(wintypes.DWORD), wintypes.DWORD)
    k.GenerateConsoleCtrlEvent.argtypes = (wintypes.DWORD, wintypes.DWORD)
    if not k.SetConsoleCtrlHandler(handler, True):
        raise ctypes.WinError(ctypes.get_last_error())
    processes = (wintypes.DWORD * 8)()
    if (
        k.GetConsoleProcessList(processes, len(processes)) != 1
        or processes[0] != os.getpid()
    ):
        raise RuntimeError("Ctrl+C test requires a private console")
    flag = root / "ready.txt"
    if flag.exists():
        flag.unlink()
    command = """import os,sys,pathlib,time
try:
    pathlib.Path(sys.argv[1]).write_text(str(os.getpid()),encoding="ascii")
    time.sleep(8)
except KeyboardInterrupt:
    sys.exit(73)
sys.exit(2)
"""
    child = subprocess.Popen([str(exe), "-python", "-c", command, str(flag)], cwd=root)
    try:
        for _ in range(100):
            if flag.exists() and flag.stat().st_size > 0:
                break
            if child.poll() is not None:
                raise RuntimeError(f"Child exited early with status {child.returncode}")
            time.sleep(0.05)
        expected = {os.getpid(), child.pid, int(flag.read_text(encoding="ascii"))}
        count = k.GetConsoleProcessList(processes, len(processes))
        if count != 3 or set(processes[:count]) != expected:
            raise RuntimeError(
                "Unrecognized process in private console. Aborting test."
            )
        time.sleep(0.05)
        if not k.GenerateConsoleCtrlEvent(0, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        status = child.wait(timeout=10)
        if status != 73:
            raise RuntimeError(f"Expected 73 after KeyboardInterrupt, got {status}")
        (root / "ctrl-c-ok.txt").write_text(
            "Child caught KeyboardInterrupt. Wrapper returned 73.\n", encoding="utf8"
        )
    finally:
        if child.poll() is None:
            child.wait(timeout=12)


def test(exe):
    import tempfile

    here = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix="ctrl-", dir=here) as temp:
        root = Path(temp)
        env = os.environ.copy()
        env.update(
            PYTHONDONTWRITEBYTECODE="1",
            DOT_SAGE=str(root / "dotsage"),
            HOME=str(root),
            USERPROFILE=str(root),
            APPDATA=str(root / "appdata"),
            LOCALAPPDATA=str(root / "localdata"),
            MPLCONFIGDIR=str(root / "mpl"),
            IPYTHONDIR=str(root / "ipython"),
        )
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = subprocess.SW_HIDE
        # On Windows a venv python.exe is a redirector that stays attached
        # to the console. Start the stdlib-only controller directly so the
        # exact PID checks above still guard every Ctrl+C broadcast.
        controller = getattr(sys, "_base_executable", None) or sys.executable
        p = subprocess.run(
            [controller, "-I", "-S", "-B", str(Path(__file__).resolve()), str(exe), str(root)],
            cwd=root,
            env=env,
            creationflags=subprocess.CREATE_NEW_CONSOLE,
            startupinfo=info,
            timeout=25,
            capture_output=True,
        )
        if p.returncode != 0:
            raise RuntimeError((p.returncode, p.stdout, p.stderr))
        print((root / "ctrl-c-ok.txt").read_text(encoding="utf8"), end="")


if __name__ == "__main__":
    exe = Path(sys.argv[1]).resolve(strict=True)
    if len(sys.argv) == 3:
        private_console(exe, Path(sys.argv[2]))
    else:
        test(exe)
