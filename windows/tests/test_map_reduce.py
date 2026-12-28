import os
from sage.all import *
from sage.parallel.map_reduce import RESetMapReduce, RESetMPExample, RESetParallelIterator, AbortError
shift = 1
S = RESetMapReduce(roots=[1,2], children=lambda x: (2*x,2*x+1) if x<16 else [], map_function=lambda k: k+shift)
print('SERIAL',S.run_serial(),flush=True)
print('PARALLEL',S.run(max_proc=2,timeout=12),flush=True)
assert S.result == S.run_serial()
print('PASS simple',flush=True)
E=RESetMPExample(4)
assert E.run(max_proc=2,timeout=12)==E.run_serial()
print('PASS example',flush=True)
try:
    RESetMPExample(40).run(max_proc=2,timeout=.01)
except AbortError:
    print('PASS timeout',flush=True)
else:
    raise AssertionError
A=RESetParallelIterator([1], lambda x: (2*x, 2*x+1) if x<8 else [])
assert sorted(A)==list(range(1,16))
print("PASS iterator",flush=True)
