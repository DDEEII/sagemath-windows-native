"""Repair the zero Runtime() stub in the portable Windows GAP 4.16.1 kernel.

The replacement measures elapsed milliseconds, not process CPU usage. The
kernel's RUNTIMES() is left intact because its fields specifically report
user, system and child CPU times. Only install the workaround on the pinned
kernel pair and only activate it if a CPU-bound probe sees no progress.
"""

import argparse
import hashlib
from pathlib import Path


LIBGAP_SHA = '003f47a1ad600670cde5abd32af9c0d283c1849d3ef83219a1c9269700d377d6'
GAP_SHA = 'c970baeb34385a8e201d6a74056a4924e5638de6fce6fa8c66a3c2f00f09ac14'
INIT_SHA = '98311c2586d72d81f8d5c2c40daee0ff41816f1b8b868527661362b300218758'
ANCHOR = b'# This provides a substitute for the function Runtime(), for use'
MARKER = '# SageMath Windows GAP 4.16.1 elapsed-time fallback'
FIX = MARKER + r'''
# Runtime() is a zero stub in the original native kernel. Timed searches
# (e.g. IsomorphismPermGroupOrFailFpGroup) would otherwise never finish.
# As in GAP's Emscripten port, use elapsed milliseconds when CPU time is
# unavailable. Do not mislabel wall-clock data as CPU time in RUNTIMES().
CallAndInstallPostRestore(function()
    local start, i, now;
    if Runtime() <> 0 then return; fi;
    start := NanosecondsSinceEpoch();
    if start < 0 then return; fi;
    # Run long enough to distinguish a coarse Windows CPU tick from a stub.
    for i in [1..1000000] do
        if Runtime() <> 0 then return; fi;
        now := NanosecondsSinceEpoch();
        if now - start >= 50000000 then break; fi;
    od;
    if Runtime() = 0 and now > start then
        MakeReadWriteGlobal("Runtime");
        Runtime := function()
            return QUO_INT(NanosecondsSinceEpoch() - start, 1000000);
        end;
        MakeReadOnlyGlobal("Runtime");
    fi;
end);
'''


def install(runtime):
    root = Path(runtime)
    # A user GAP root can shadow the installation's gap.ini. Put the fix in
    # the shared library initialization, preserving all user preferences.
    path = root / 'share/gap/lib/init.g'
    data = path.read_bytes()
    block = FIX.encode('ascii') + b'\n'
    for name, digest in [('libgap.dll', LIBGAP_SHA), ('gap-real.exe', GAP_SHA)]:
        with (root / 'bin' / name).open('rb') as file:
            if hashlib.file_digest(file, 'sha256').hexdigest() != digest:
                raise ValueError(f'Unrecognized GAP kernel, check native timers first: {name}')
    if block not in data:
        if hashlib.sha256(data).hexdigest() != INIT_SHA or data.count(ANCHOR) != 1:
            raise ValueError(f'Unexpected GAP library initialization in {path}')
        path.write_bytes(data.replace(ANCHOR, block + ANCHOR))
    # Migrate prefixes assembled with an earlier version of the port.
    old_path = root / 'share/gap/gap.ini'
    if old_path.is_file():
        old = old_path.read_bytes()
        suffix = b'\n' + FIX.encode('ascii')
        if old.endswith(suffix):
            old_path.write_bytes(old.removesuffix(suffix))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    install(parser.parse_args().runtime)
