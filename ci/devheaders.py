"""Install the development headers for ci/compile_all.py into the work tree.

Only header inputs are staged. DLLs, the compiler, Cython and the CPython
development files come from the Windows runtime and UCRT64 build stages.
All downloads are pinned by byte length and SHA-256, including mirrors.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import tarfile
import tempfile
import urllib.request


HEADERS = Path(__file__).resolve().parent / "headers"
SUFFIXES = {
    ".h", ".hh", ".hpp", ".hxx", ".inl", ".inc", ".tcc", ".ipp",
    *(f".inl{i}" for i in range(2, 10)),
}
PARI_MACROS = ("long", "ulong", "labs", "LONG_MAX", "ULONG_MAX")
PUSH = "".join(f'#pragma push_macro("{k}")\n' for k in PARI_MACROS).encode()
POP = "".join(f'#pragma pop_macro("{k}")\n' for k in reversed(PARI_MACROS)).encode()
ABI_CHECK = b"""#ifdef __cplusplus
static_assert(
#else
_Static_assert(
#endif
sizeof(long) == 4 && BITS_IN_LONG == 64 && sizeof(*(GEN)0) == 8, "Unexpected PARI ABI");
"""
LINBOX_RNG = b"""#define _LINBOX_CONFIG_H 1
#include <stdint.h>
inline thread_local uint64_t sage_linbox_rng = 0x1234abcd330eULL;
inline void srand48(long seed) {
    sage_linbox_rng = ((uint64_t)(uint32_t)seed << 16) | 0x330e;
}
inline long lrand48(void) {
    sage_linbox_rng = (sage_linbox_rng * 0x5deece66dULL + 0xb) & 0xffffffffffffULL;
    return (long)(sage_linbox_rng >> 17);
}
"""


def install(path: Path, data: bytes) -> None:
    """Do not change the timestamp of headers with unchanged contents."""
    if path.is_file() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def fetch(spec: dict, work: Path, cache: Path, offline: bool) -> Path:
    def valid(data):
        return len(data) == spec["bytes"] and hashlib.sha256(data).hexdigest() == spec["sha256"]

    target = cache / spec["archive"]
    candidates = [target]
    if "existing" in spec:
        candidates.insert(0, work / spec["existing"])
    for path in candidates:
        if path.is_file() and path.stat().st_size == spec["bytes"] and valid(path.read_bytes()):
            return path
    if offline:
        raise RuntimeError(f"Offline cache missing or invalid: {target} (SHA-256 {spec['sha256']})")
    errors = []
    for url in spec["urls"]:
        try:
            with urllib.request.urlopen(url, timeout=90) as response:
                data = response.read(spec["bytes"] + 1)
            if not valid(data):
                raise ValueError("unexpected size or SHA-256")
        except (OSError, ValueError) as exc:
            errors.append(f"{url}: {exc}")
            continue
        install(target, data)
        return target
    raise RuntimeError("Cannot fetch " + spec["package"] + "\n" + "\n".join(errors))


def destination(pkg: str, name: PurePosixPath) -> str | None:
    """Upstream install layouts, restricted to headers included by the build."""
    s, base = name.as_posix(), name.name
    if pkg == "fplll" and s == "fplll/nr/matrix.cpp":
        return s  # included directly by the FPLLL template headers
    if name.suffix not in SUFFIXES:
        return None
    if pkg in ("linbox", "fflas_ffpack", "fplll") and s.startswith(pkg.replace("_", "-") + "/"):
        return s
    if pkg == "gap" and s.startswith("src/"):
        return "gap/" + s[4:]
    if pkg == "lrcalc" and s.startswith("src/"):
        return "lrcalc/" + base
    if pkg == "libbraiding" and s.startswith("lib/"):
        return base
    if pkg == "libhomfly" and s in ("lib/homfly.h", "lib/standard.h"):
        return base
    if pkg in ("iml", "glpk", "meataxe") and s == f"src/{pkg}.h":
        return base
    if pkg in ("rw", "ecm") and s == f"{pkg}.h":
        return base
    if pkg == "cliquer" and s.startswith("include/cliquer/"):
        return "cliquer/" + base
    if pkg == "planarity" and s.startswith("c/graphLib/"):
        return "planarity/" + s.removeprefix("c/graphLib/")
    if pkg == "lcalc" and s.startswith("src/libLfunction/"):
        return "lcalc/" + base
    if pkg == "symmetrica" and s in ("src/def.h", "src/symmetrica.h", "src/macro.h"):
        return "symmetrica/" + base
    if pkg == "gc" and s.startswith("include/"):
        return "gc/" + s[8:]
    if pkg == "libatomic_ops" and s.startswith("src/"):
        return s[4:]
    if pkg == "pari":
        if s.startswith("src/headers/"):
            return "pari/" + base
        if s == "src/mt/single.h":
            return "pari/parimt.h"
    if pkg == "givaro":
        if s == "givaro-config.h":
            return s
        if s.startswith("src/") and name.suffix in (".h", ".inl", ".hpp"):
            sub = next((d for d in ("gmp++", "recint") if d in name.parts), "givaro")
            return sub + "/" + base
    if pkg == "highs" and s in (
        "highs/interfaces/highs_c_api.h", "highs/lp_data/HighsCallbackStruct.h",
        "highs/util/HighsType.h", "highs/util/HighsInt.h",
    ):
        return s.removeprefix("highs/")
    if pkg == "coxeter3" and len(name.parts) == 1 and s != "directories.h":
        return "coxeter/" + base
    return None


def patch(name: str, data: bytes) -> bytes:
    """Make the pinned declarations match the Windows DLLs and UCRT."""
    # Upstream release tarballs contain LP64 configure output. Under LLP64
    # long is 32 bits but size_t and GMP limbs are still 64 bits.
    if name in {"givaro-config.h", "fflas-ffpack/config.h", "linbox/config.h"}:
        data = data.replace(b"_SIZEOF_LONG  8", b"_SIZEOF_LONG  __SIZEOF_LONG__")
    if name == "fflas-ffpack/fflas/fflas_helpers.inl":
        return data.replace(b"__FFLASFFPACK_SIZEOF_LONG == 4", b"__SIZEOF_SIZE_T__ == 4")
    if name == "linbox/blackbox/apply.h":
        return b"#include <gmp.h>\n" + data.replace(b"__LINBOX_SIZEOF_LONG", b"(GMP_LIMB_BITS / 8)")
    if name in {"givaro-config.h", "givaro/givconfig.h",
                "givaro/givrational.h", "givaro/modular-log16.inl"}:
        return b"typedef unsigned int uint;\n" + data
    if name == "givaro/givrandom.h":
        return data.replace(b"# include <sys/resource.h>", b"")
    if name == "iml.h":
        return b"#include <gmp.h>\n" + data
    if name == "fplll/defs.h":
        return b"#include <sys/time.h>\n" + data.replace(b"#define FPLLL_WITH_GETRUSAGE", b"")
    if name == "fplll/fplll_config.h":
        return data.replace(b"#define FPLLL_WITH_QD 1", b"")
    if name == "fflas-ffpack/utils/align-allocator.h":
        data = data.replace(b"#include <memory>", b"#include <memory>\n#include <malloc.h>")
        data = data.replace(b"err = posix_memalign(&p, (size_t) alignment, size*sizeof(T));",
                            b"p = _aligned_malloc(size*sizeof(T), (size_t)alignment); err = (p == nullptr);")
        data = data.replace(b"int rc = posix_memalign(&ptr, align, size);",
                            b"ptr = _aligned_malloc(size, align); int rc = (ptr == nullptr);")
        return data.replace(b"return free(ptr);", b"return _aligned_free(ptr);")
    if name == "fflas-ffpack/utils/fflas_memory.h":
        return data.replace(b"free(A);", b"_aligned_free(A);")
    if name == "gap/common.h":
        # The DLL does not export GAP's inline object accessors.
        data = data.replace(b"#define EXPORT_INLINE inline", b"#define EXPORT_INLINE static inline")
        return data.replace(b"enum { FALSE = 0, TRUE = 1 };",
                            b"#if !defined(TRUE) && !defined(FALSE)\nenum { FALSE = 0, TRUE = 1 };\n#endif")
    if name == "gap/libgap-api.h":
        return data.replace(b"_setjmp(*GAP_GetReadJmpError())", b"setjmp(*GAP_GetReadJmpError())")
    if name == "gap/trycatch.h":
        return data.replace(b"_setjmp(STATE(ReadJmpError))", b"setjmp(STATE(ReadJmpError))")
    if name == "linbox/config.h":
        return data.replace(b"#define _LINBOX_CONFIG_H 1", LINBOX_RNG)
    if name == "pari/pari.h":
        return PUSH + data
    if name == "pari/paripriv.h":
        return data + b"\n" + POP
    if name == "pari/parigen.h":
        # GEN words and deferred masks stay 64-bit after restoring LLP64 long.
        return (data.replace(b"1UL", b"1ULL").replace(b"~0x0UL", b"~0x0ULL")
                .replace(b"(long)", b"(int64_t)").replace(b"(ulong)", b"(pari_ulong)")
                .replace(b"(ulong*)", b"(pari_ulong*)"))
    if name == "coxeter/files.h":
        # Sage's build/pkgs/coxeter3/patches/files.h.patch.
        first = data.index(b"template <class H>\n  void printHeckeElt")
        return data[:first] + data[data.index(b"template <class H>", first + 1):]
    return data


def unpack(pkg: str, archive: Path, inc: Path) -> int:
    count = 0
    with tarfile.open(archive) as bundle:
        for entry in bundle:
            if not entry.isfile():
                continue
            original = PurePosixPath(entry.name)
            if original.is_absolute() or ".." in original.parts or "\\" in entry.name or ":" in entry.name:
                raise ValueError(f"Invalid archive path {entry.name!r}")
            name = original if pkg == "coxeter3" else PurePosixPath(*original.parts[1:])
            relative = destination(pkg, name)
            if relative is None:
                continue
            with bundle.extractfile(entry) as stream:
                install(inc / relative, patch(relative, stream.read()))
            count += 1
    if not count:
        raise RuntimeError(f"No headers found in {archive}")
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--offline", action="store_true", default=os.environ.get("SAGE_WINDOWS_OFFLINE") == "1")
    args = parser.parse_args()
    work, runtime = args.work.resolve(), args.runtime.resolve()
    dest = work / "fullcc/full-deps"
    inc, cache = dest / "include", dest / "cache"
    (dest / "lib").mkdir(parents=True, exist_ok=True)
    cypari = runtime / "lib/python3.14/site-packages/cypari2/cypari.h"
    if not cypari.is_file() or not (runtime / "ecl/ecl.h").is_file():
        parser.error("--runtime must contain the cypari2 and ECL development headers")
    specs = json.loads((HEADERS / "sources.json").read_text(encoding="utf-8"))
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        paths = list(pool.map(lambda spec: fetch(spec, work, cache, args.offline), specs))
    for spec, archive in zip(specs, paths):
        count = unpack(spec["package"], archive, inc)
        print(f"{spec['package']}: {count} verified inputs", flush=True)

    # Coxeter includes Sage's sage.h and the relocatable directories.h used
    # by windows/build_optional.py. The generated configuration files match
    # the pinned HiGHS, PARI and Lcalc builds.
    for src, target in (("dlfcn.h", "dlfcn.h"), ("inet.h", "arpa/inet.h"),
                        ("HConfig.h", "HConfig.h"), ("paricfg.h", "pari/paricfg.h"),
                        ("coxeter/sage.h", "coxeter/sage.h"),
                        ("coxeter/directories.h", "coxeter/directories.h")):
        install(inc / target, (HEADERS / src).read_bytes())
    install(inc / "lcalc/config.h", b"#pragma once\n#define PRECISION_DOUBLE 1\n")
    install(inc / "cypari.h", cypari.read_bytes() + b"\n" + POP + ABI_CHECK)
    for header in (runtime / "ecl").rglob("*.h"):
        install(inc / header.relative_to(runtime), header.read_bytes())
    print(f"Installed Windows development headers in {inc}")


if __name__ == "__main__":
    main()
