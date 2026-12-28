"""Regress the Win64 map/ideal overlay with real primary decompositions."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import os
import sys
import subprocess


_SOURCE = b'''
ring R=0,(x,y),dp;
poly p = x2+2xy+3y2;
map F=R,y,x;
map G=F;
map H=G(F);
if (F(p) != y2+2xy+3x2 || G(p) != F(p) || H(p) != p) { ERROR("composition"); }
map A=R,x;
if (A(p) != x2) { ERROR("missing variable"); }
ideal I=x*y,x^2;
LIB "primdec.lib";
list s=primdecSY(I);
list g=primdecGTZ(I);
if (size(s)!=2 || size(g)!=2) { ERROR("components"); }
ideal J=intersect(s[1][1],s[2][1]);
if (size(reduce(J,std(I))) || size(reduce(I,std(J)))) { ERROR("intersection"); }
ring B=0,(a,b,c),lp;
map P=R,c+a,b;
map Q=P;
map S=imap(R,F);
if (P(p)!=Q(p) || P(p)!=(a+b+c)^2+2*b^2) { ERROR("different ring"); }
ring K=127,(u,v),dp;
map T=R,u+v,v;
if (T(p)!=u^2+4uv+6*v^2) { ERROR("change field"); }
print("SINGULAR_MAPS_OK");
quit;
'''


def test_singular_maps(runtime=None, repeat=16):
    binary = Path(runtime or sys.prefix).resolve() / 'bin/Singular.exe'
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith('SINGULAR')}

    def run(seed):
        p = subprocess.run([binary, '-q', '-t', '--no-rc', '--random=' + str(seed)],
                           env=env, input=_SOURCE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=20, check=True)
        assert p.stdout.splitlines() == [b'SINGULAR_MAPS_OK'], (seed, p.stdout[:1500])

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(run, range(int(repeat))))


if __name__ == '__main__':
    test_singular_maps(*sys.argv[1:])
    print('Singular maps, composition, primary decomposition and reconstruction passed')
