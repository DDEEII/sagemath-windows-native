"""Check shortg's native external merge sort, including low-memory multi-pass mode."""
from pathlib import Path
import os, subprocess, sys, tempfile
base = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(sys.prefix)
bindir = base / 'bin'
def run(name, args, data=b''):
    p = subprocess.run([bindir / ('nauty-'+name+'.exe'), *args], input=data, capture_output=True, check=True, timeout=30)
    return p.stdout.splitlines(), p.stderr
simple = b'BG\nBW\nBO\nB?\nBw\nBO\n'
assert run('shortg', ['-q'], simple)[0] == [b'B?',b'BG',b'BW',b'Bw']
assert run('shortg', ['-qd'], simple)[0] == [b'BG']
assert run('shortg', ['-qdk'], simple)[0] == [b'BG',b'BO',b'BO']
assert run('shortg', ['-qk'], simple)[0] == [b'B?',b'BG',b'BW',b'Bw']
assert b'4 graphs produced' in run('shortg', ['-u'], simple)[1]
assert b'1   3   6' in run('shortg', ['-qvk'], simple)[1]
all_graphs = run('geng',['7'])[0]
assert len(all_graphs)==1044
input_data = b'\n'.join(all_graphs*4)+b'\n'
labels = sorted(run('labelg',['-q'],b'\n'.join(all_graphs)+b'\n')[0])
with tempfile.TemporaryDirectory(prefix='graph sort ') as temp:
    args = ['-q','-Z1K','-T'+temp]
    assert run('shortg',args,input_data)[0]==labels
    assert run('shortg',args+['-d'],input_data)[0]==labels
    assert len(run('shortg',args+['-dk'],input_data)[0])==4*1044
    assert run('shortg',args+['-k'],input_data)[0]==run('shortg',['-qk'],input_data)[0]
    assert not list(Path(temp).iterdir())
print('Native shortg passed deduplication, graph labels, aliases, counts, original representatives, duplicate-only mode and multi-pass sorting of 4,176 records using a 1 KiB run limit.')
