"""Install the public Singular and Factory headers for Cython, from a pinned checkout."""

import argparse
from pathlib import Path
import shutil
import tempfile

import build_ginac
import build_polynomials


def stage(work, dest, source=None):
    """Regenerate headers with the same ABI settings as Sage's polynomial modules."""
    source = source or Path(__file__).resolve().parents[1]
    singular = work / "ginac/Singular"
    if not (singular / "COPYING").is_file():
        raise FileNotFoundError(
            f"Run compile_native.py to prepare the Singular checkout: {singular}"
        )
    dest.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        inc = Path(tmp)
        build_ginac.factory_headers(singular, inc)
        build_polynomials.headers(source, singular, inc)
        for folder in ("factory", "omalloc", "singular"):
            for path in (inc / folder).rglob("*.h"):
                target = dest / "include" / path.relative_to(inc)
                target.parent.mkdir(exist_ok=True, parents=True)
                shutil.copy2(path, target)
    for name, folder in [("Singular", singular), ("Factory", singular / "factory")]:
        licenses = dest / "share/licenses" / name
        licenses.mkdir(exist_ok=True, parents=True)
        shutil.copy2(folder / "COPYING", licenses / "COPYING")
        (licenses / "SOURCE.txt").write_text(
            f"{build_ginac.SINGULAR_URL}\n{build_ginac.SINGULAR_COMMIT}\n"
            "Win64 header settings from windows/build_ginac.py and windows/build_polynomials.py\n",
            encoding="utf-8",
            newline="\n",
        )
    print("Staged Singular and Factory development headers in", dest, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, default=Path("work"))
    parser.add_argument("--dest", type=Path, default=Path("work/cython/tools/ucrt64"))
    parser.add_argument("--source", type=Path)
    opt = parser.parse_args()
    stage(opt.work.resolve(), opt.dest.resolve(), opt.source)
