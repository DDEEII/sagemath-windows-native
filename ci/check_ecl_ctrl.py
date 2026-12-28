"""Verify Ctrl+C while both Python and Lisp are running in a private console."""
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import tempfile

# Run on a separate process so the ECL call may hold the GIL during this test.
SEND = r"""
import ctypes, os, sys, time
k = ctypes.WinDLL("kernel32", use_last_error=True)
if not k.SetConsoleCtrlHandler(None, True):
    raise ctypes.WinError(ctypes.get_last_error())
time.sleep(0.7)
pids = (ctypes.c_ulong * 16)()
count = k.GetConsoleProcessList(pids, 16)
expect = {os.getpid(), os.getppid()}
if count != len(expect) or set(pids[:count]) != expect:
    raise RuntimeError("Unexpected process in private console, cancelling event")
if not k.GenerateConsoleCtrlEvent(0, 0):
    raise ctypes.WinError(ctypes.get_last_error())
"""

PROBE = r"""
import ctypes, os, subprocess, sys, time
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.SetErrorMode(0x8003)
pids = (ctypes.c_ulong * 16)()
if k.GetConsoleProcessList(pids, 16) != 1 or pids[0] != os.getpid():
    raise RuntimeError("Test requires its own console")
if not k.SetConsoleCtrlHandler(None, False):
    raise ctypes.WinError(ctypes.get_last_error())
from sage.all import ZZ, QQ, maxima_calculus
from sage.libs import ecl
print(ecl.__file__, flush=True)
for i in range(3):
    try:
        ecl.test_sigint_before_ecl_sig_on()
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError("Missed pending SIGINT")
    assert ecl.ecl_eval('(+ 4 5)').python() == 9
print("3 pending UCRT interrupts recovered", flush=True)
# Bounded computation, even if event delivery fails.
expr = '(loop with start = (get-internal-real-time) while (< (- (get-internal-real-time) start) (* internal-time-units-per-second 8)))'
for mode in ('Python', 'Lisp') * 2:
    with subprocess.Popen([sys.executable, '-I', '-B', '-c', sys.argv[1]]) as helper:
        start = time.monotonic()
        try:
            if mode == 'Lisp':
                ecl.ecl_eval(expr)
            else:
                while time.monotonic() - start < 8:
                    pass
        except KeyboardInterrupt as err:
            assert ('Console interrupt' in str(err)) == (mode == 'Lisp'), (mode, err)
            elapsed = time.monotonic() - start
            assert elapsed < 7, (mode, elapsed)
            print(mode, 'interrupted after', round(elapsed, 2), 's', str(err), flush=True)
        else:
            raise AssertionError(f'{mode} missed Ctrl+C')
        assert helper.wait(timeout=10) == 0
    assert ecl.ecl_eval('(+ 4 5)').python() == 9
assert int(maxima_calculus('integrate(x,x,0,6)').sage()) == 18
print("ECL restart and Maxima integral passed", flush=True)
"""


def test(runtime):
    env = dict(os.environ)
    for key in ('PYTHONPATH', 'PYTHONHOME', 'CONDA_PREFIX', 'SAGE_ROOT', 'SAGE_SRC', 'SAGE_LOCAL'):
        env.pop(key, None)
    env.update(PATH=str(Path(env['SYSTEMROOT'])/'System32') + os.pathsep + env['SYSTEMROOT'],
               PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', PYTHONUTF8='1',
               OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1')
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = subprocess.SW_HIDE
    with tempfile.TemporaryDirectory(prefix='console-') as tmp:
        for key in ('HOME', 'APPDATA', 'LOCALAPPDATA', 'USERPROFILE', 'DOT_SAGE', 'TEMP', 'TMP',
                    'IPYTHONDIR', 'MPLCONFIGDIR', 'XDG_CACHE_HOME', 'JUPYTER_CONFIG_DIR',
                    'JUPYTER_DATA_DIR', 'JUPYTER_RUNTIME_DIR', 'MAXIMA_USERDIR'):
            path = Path(tmp) / ('home' if key in ('HOME', 'USERPROFILE') else key.lower())
            path.mkdir(exist_ok=True)
            env[key] = path.as_posix() if key == 'MAXIMA_USERDIR' else str(path)
        result = subprocess.run([runtime/'bin/python3.exe', '-I', '-X', 'utf8', '-B', '-c', PROBE, SEND],
                                env=env, cwd=tmp, timeout=150, creationflags=subprocess.CREATE_NEW_CONSOLE,
                                startupinfo=info, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                encoding='utf8', errors='replace')
        print(result.stdout[:5000], flush=True)
        if result.returncode != 0:
            raise RuntimeError(f"Console test failed, status {result.returncode}")


if __name__ == '__main__':
    test(Path(sys.argv[1]).resolve(strict=True))
