"""Check both native GP entry points without Sage's PATH setup."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def verify(root):
    root = root.resolve()
    env = dict(os.environ, PATH=str(Path(os.environ['SystemRoot']) / 'System32'))
    env.pop('PARI_DATADIR', None)
    flags = ['--fast', '--quiet', '--emacs']
    with tempfile.TemporaryDirectory(prefix='gp launch test ') as tmp:
        script = Path(tmp) / '示例 + 5 🎓.gp'
        script.write_text('print(22+5)\n', encoding='ascii')
        for name in ('gp.exe', 'gp-2.17.exe'):
            path = root / 'bin' / name

            def run(argv, source='', **overrides):
                return subprocess.run([path, *argv], cwd=tmp, env={**env, **overrides},
                                      input=source, capture_output=True, encoding="utf-8", timeout=10)

            p = run(['--version-short'])
            assert (p.returncode, p.stdout.strip(), p.stderr) == (0, '2.17.3', ''), p
            p = run([*flags, script], '1+1\n2+3\ndefault(datadir)\nquit(17)\n')
            assert p.returncode == 17 and not p.stderr, p
            assert p.stdout.splitlines() == [
                '27', '2', '5', '"' + (root / 'share/pari').as_posix() + '"'], p
            p = run(flags, 'default(datadir)\n', PARI_DATADIR=tmp)
            assert p.returncode == 0 and p.stdout.strip() == '"' + Path(tmp).as_posix() + '"', p
            p = run([*flags, '--default', 'datadir=D:/test dir'], 'default(datadir)\n',
                    PARI_DATADIR=tmp)
            assert p.returncode == 0 and p.stdout.strip() == '"D:/test dir"', p
            p = run(flags, '1/0\n')
            assert '***' in p.stderr and '1/0' in p.stderr, p
            print(name, 'version, pipes, script, data directory and exit status OK')


if __name__ == '__main__':
    verify(Path(sys.argv[1]) if len(sys.argv) == 2 else Path(sys.prefix))
