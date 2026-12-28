"""Run under the Windows Sage Python. No __main__ guard is necessary."""
import contextlib
import io
import os
import time
from sage.all import Integer, QQ, matrix, parallel, fork, set_random_seed, ZZ


def decorate(offset):
    @parallel(2)
    def local(n, extra=1):
        print('worker', n)
        time.sleep(0.15)
        return n * n + offset + extra, os.getpid()
    return local


local = decorate(Integer(3))
assert local(2)[0] == 8
capture = io.StringIO()
with contextlib.redirect_stdout(capture):
    out = list(local([Integer(2), ((Integer(3),), {'extra': 4})]))
assert sorted(int(v[0]) for _, v in out) == [8, 16], out
assert len({v[1] for _,v in out}) == 2 and all(v[1] != os.getpid() for _,v in out)
assert 'worker 2' in capture.getvalue() and 'worker 3' in capture.getvalue(), capture.getvalue()
print('PASS closure, kwargs, independent workers, output', flush=True)


@parallel
def compute(m):
    return m * m


A = matrix(QQ, [[1, 2], [3, 4]])
assert list(compute([A]))[0][1] == A*A
assert list(compute([])) == []
print('PASS Sage matrix and empty input', flush=True)


class Helper:
    @parallel('multiprocessing', ncpus=2)
    def plus(self, x):
        return x + 1


assert sorted(y for _, y in Helper().plus(x for x in (2, 4))) == [3, 5]
assert sorted(y for _, y in parallel(2)(lambda x:x**2)([4, 5])) == [16, 25]
print('PASS methods, multiprocessing, generator and lambda', flush=True)


@parallel(2, timeout=1.5)
def slow(x):
    if x:
        time.sleep(30)
    return x


start = time.monotonic()
assert sorted(slow([0,1])) == [(((0,),{}),0), (((1,),{}),'NO DATA (timed out)')]
assert time.monotonic() - start < 8
print('PASS individual wall timeout and input shape', flush=True)


@parallel(2)
def fail(x):
    if x:
        time.sleep(30)
    raise ValueError('child exception')


start = time.monotonic()
try:
    list(fail([0,1]))
except ValueError as e:
    assert str(e) == 'child exception' and 'in fail' in str(e.__cause__)
else:
    raise AssertionError('missing exception')
assert time.monotonic() - start < 8
print('PASS child exception and prompt cleanup', flush=True)


@fork
def isolated():
    return os.getpid()


assert isolated()!=os.getpid()
assert fork(lambda: os._exit(5))() == 'NO DATA'
print('PASS @fork and abrupt child exit', flush=True)


@parallel(2)
def randomized(n):
    return ZZ.random_element(x=0, y=n)


set_random_seed(42)
assert len({v for _,v in randomized([1000000,1000000])}) == 1
set_random_seed(42)
reseeded=parallel(2,reseed_rng=True)(randomized.func)
assert len({v for _,v in reseeded([1000000,1000000])}) == 2
print('PASS shared initial seed and per-worker reseeding', flush=True)
