"""Check that GAP's time-limited group searches terminate in both kernels."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


GAP_CODE = r'''
start := Runtime();;
for i in [1..3000000] do square := i^2; od;
elapsed := Runtime() - start;;
Print(elapsed, "\n");
Print(StringFile("line breaks.txt") = "alpha\nbeta\ngamma", "\n");
Print(StringFile("empty.txt") = "", "\n");
if elapsed > 0 then
    G := FreeGroup(2);;
    a := G.1;; b := G.2;;
    H := G / [a^2, b^2, a*b*a*b];;
    Print(Order(GeneratorsOfGroup(H)[1]), "\n");
fi;
QUIT;
'''


def check_libgap():
    from sage.all import libgap

    start = int(libgap.Runtime())
    assert libgap.eval('IsBound(SAGE_GAP_TEST_USER_CONFIG)').sage() is True
    libgap.eval('for i in [1..3000000] do square := i^2; od')
    elapsed = int(libgap.Runtime()) - start
    assert elapsed > 0, elapsed
    assert libgap.StringFile('line breaks.txt').sage() == 'alpha\nbeta\ngamma'
    assert libgap.StringFile('empty.txt').sage() == ''
    group = libgap.FreeGroup(2)
    a, b = group.GeneratorsOfGroup()
    quotient = group / libgap([a**2, b**2, a*b*a*b])
    assert quotient.GeneratorsOfGroup()[0].Order() == libgap(2)
    print(f'libgap advanced {elapsed} ms, generator order 2', flush=True)


def test_gap_timer():
    with tempfile.TemporaryDirectory(prefix='gap timer ') as folder:
        (Path(folder) / 'line breaks.txt').write_bytes(b'alpha\r\nbeta\ngamma')
        (Path(folder) / 'empty.txt').write_bytes(b'')
        # A pre-existing user root shadows the installation's gap.ini.
        user = Path(folder) / '.gap'
        user.mkdir()
        (user / 'gap.ini').write_bytes(b'SAGE_GAP_TEST_USER_CONFIG := true;\r\n')
        (user / 'history').write_bytes(b'Size(SymmetricGroup(3));\r\n')
        (Path(folder) / '.gap_hist').write_bytes(b'CyclicGroup(9);\r\n')
        check_both(folder)


def check_both(folder):
    # The command-line launcher owns a child kernel. Stop both on a timeout.
    exe = Path(sys.prefix) / 'bin/gap.exe'
    env = dict(os.environ, HOME=folder, USERPROFILE=folder)
    with subprocess.Popen([exe, '-A', '-q', '-r', '-b', '-T'], text=True, cwd=folder,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env) as proc:
        try:
            stdout, stderr = proc.communicate(GAP_CODE, timeout=60)
        except subprocess.TimeoutExpired:
            subprocess.run(['taskkill.exe', '/PID', str(proc.pid), '/T', '/F'],
                           capture_output=True, timeout=10)
            raise
        output = stdout.splitlines()
        assert proc.returncode == 0 and not stderr, (proc.returncode, stdout, stderr)
        assert len(output) == 4 and int(output[0]) > 0, output
        assert output[1:] == ['true', 'true', '2'], output
    print(f'GAP CLI advanced {output[0]} ms, generator order 2', flush=True)
    # Keep the in-process GAP execution bounded if the kernel regresses.
    subprocess.run([sys.executable, '-B', '-P', Path(__file__).resolve(), '--libgap'],
                   check=True, timeout=90, cwd=folder, env=env)


if __name__ == '__main__':
    if sys.argv[1:] == ['--libgap']:
        check_libgap()
    else:
        test_gap_timer()
