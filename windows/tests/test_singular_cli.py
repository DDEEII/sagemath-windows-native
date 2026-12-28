"""Check Singular startup, script positions and native pipe input."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def test_singular_cli(runtime=None):
    root = Path(runtime or sys.prefix).resolve()
    binary = root / 'bin/Singular.exe'
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith('SINGULAR')}

    def check(opts, code, expected):
        result = subprocess.run([binary, '-q', '-t', '--no-rc', *opts], env=env,
                                input=code + b'quit;\n', stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, check=True, timeout=10)
        actual = result.stdout.decode('utf-8', errors='replace').splitlines()
        assert actual == expected, (opts, actual[:20])

    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / '测试 input.sing'
        for sep in (b'\n', b'\r\n'):
            code = sep.join([b'int aa=2;', b'print(aa*3);', b'print(aa*5);', b''])
            script.write_bytes(code)
            check([], code, ['6', '10'])
            check(['-c', 'print(3+2);'], code, ['5', '6', '10'])
            check([script], b'print(aa*2);\nprint(aa*3);\n', ['6', '10', '4', '6'])
            nested = ('<"' + script.as_posix() + '";\nprint(aa*5);\n').encode('utf-8')
            check([], nested, ['6', '10', '10'])
    check(['--dump-versiontuple'], b'', ['4.4.1'])
    check([], b'LIB "modular.lib";\nprint(getcores());\n', ['1'])


if __name__ == '__main__':
    test_singular_cli(*sys.argv[1:])
    print('Singular script and pipe checks passed')
