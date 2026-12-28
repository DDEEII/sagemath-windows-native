"""Native Windows regression checks for Singular SSI files and pipe links."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile


def test_singular_links(runtime=None):
    binary = Path(runtime or sys.prefix).resolve() / 'bin' / 'Singular.exe'
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith('SINGULAR')}
    env['PATH'] = str(Path(sys.executable).parent) + os.pathsep + env['PATH']
    with tempfile.TemporaryDirectory() as work:
        def run(script):
            result = subprocess.run([binary, '-q', '-t', '--no-rc'], cwd=work, env=env,
                                    input=(script + '\nquit;\n').encode('utf-8'),
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    check=True, timeout=15)
            return result.stdout.decode('utf-8').splitlines()

        file_result = run(r'''
ring R=0,(x,y),dp;
poly f=x^2-y+1;
ideal I=x^2,x*y;
link s="ssi:w 测试 file.ssi";
write(s,-342,"Hello World",213,f,I);
close(s);
link t="ssi:r 测试 file.ssi";
open(t);
print(status(t,"read"));
print(read(t));
print(read(t));
print(read(t));
print(read(t));
print(read(t));
print(status(t,"read"));
close(t);
''')
        assert file_result == ['ready', '-342', 'Hello World', '213', 'x2-y+1', 'x2,', 'xy', 'not ready'], file_result
        serialized = (Path(work) / '测试 file.ssi').read_bytes()
        assert serialized.startswith(b'98 15 ') and b'\r\n' not in serialized, serialized[:100]

        # Windows text mode treats byte 0x1a as EOF. The following
        # record must still be readable after the binary payload.
        (Path(work) / 'raw.ssi').write_bytes(
            serialized.split(b'\n', 1)[0] + b'\n2 3 a\x1ab \n2 15 LineOne\nLineTwo \n1 2343 \n')
        raw_result = run('link t="ssi:r raw.ssi";\nprint(read(t));\nprint(read(t));\nprint(read(t));\nclose(t);')
        assert raw_result == ['a\x1ab', 'LineOne', 'LineTwo', '2343'], raw_result

        pipe_result = run(r'''
link p="|: echo hello";
print(read(p));
close(p);
link q="|: python -u -c \"print(input().upper());print(input()[::-1])\"";
write(q,"hello from singular");
print(read(q));
write(q,"abc");
print(read(q));
close(q);
''')
        assert pipe_result == ['hello', 'HELLO FROM SINGULAR', 'cba'], pipe_result

        for mode in ('fork', 'tcp', 'connect'):
            error_result = run(f'link t="ssi:{mode}";\nopen(t);\nprint(3+4);')
            assert f'ssi:{mode} is unavailable on Windows' in error_result[0], error_result
            assert error_result[-1] == '7', error_result


if __name__ == '__main__':
    test_singular_links(*sys.argv[1:])
    print('Singular SSI files and duplex pipe checks passed')
