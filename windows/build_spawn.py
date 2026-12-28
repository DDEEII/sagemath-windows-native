from pathlib import Path
from sage_version import SOURCE, component_args
import argparse
import hashlib
import os
import shutil
import subprocess
import zipfile

import gap_manifest

FILENAME = "pari-2.17.3-ha074758_0_single.conda"
URL = "https://conda.anaconda.org/conda-forge/win-64/" + FILENAME
SHA256 = "747d39765fb6d2f7f45ace02b295177680c727901ca21be4cc2298c80822022e"


def build(source, runtime, toolchain, dest):
    src = source / "src"
    rel = Path("lib/python3.14/site-packages")
    site = runtime / rel
    tcbin = toolchain / "bin"
    target = dest / "stage" / rel / "sage/interfaces"
    target.mkdir(exist_ok=True, parents=True)
    for filename in ["expect.py", "quit.py", "sagespawn_windows.pyx"]:
        shutil.copy2(src / "sage/interfaces" / filename, target / filename)
    gp = dest / "stage/libexec/pari-gp"
    gp.mkdir(exist_ok=True, parents=True)
    pkg = dest / FILENAME
    if not pkg.exists():
        if os.environ.get("SAGE_WINDOWS_OFFLINE") == "1":
            raise RuntimeError(f"Offline cache missing or invalid: {pkg}")
        subprocess.run(["curl.exe", "-fsSL", "--retry", "3", URL, "-o", pkg], check=True)
    if hashlib.sha256(pkg.read_bytes()).hexdigest() != SHA256:
        raise RuntimeError("Unexpected PARI package checksum")
    with zipfile.ZipFile(pkg) as zf:
        for member in zf.namelist():
            if not (member.startswith("pkg-") and member.endswith(".tar.zst")):
                continue
            archive = Path(zf.extract(member, dest))
            subprocess.run(["tar.exe", "-xf", archive, "-C", gp, "--strip-components", "2",
                            "Library/bin/gp.exe", "Library/bin/libpari.dll", "info/licenses/COPYING"],
                           check=True)
    # CreateProcessW preserves the command line, but the original GP runtime
    # converts argv and data paths using the system code page. Enable UTF-8
    # in the child process too, including when a directory contains emoji.
    gap_manifest.build(gp / "gp.exe", dest / "gp-utf8.exe", gp=True)
    (dest / "gp-utf8.exe").replace(gp / "gp.exe")
    env = dict(os.environ, PATH=os.pathsep.join([str(tcbin), os.environ["PATH"]]))
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)

    def run(*cmd):
        subprocess.run(cmd, env=env, cwd=src, check=True)

    launcher = dest / "stage/bin/gp.exe"
    launcher.parent.mkdir(exist_ok=True, parents=True)
    run(tcbin / "gcc.exe", "-std=c17", "-O2", "-municode", "-Wall", "-Wextra",
        "-s", "-Wl,--no-insert-timestamp", Path(__file__).resolve().with_name("gp_launcher.c"),
        "-o", launcher)
    shutil.copy2(launcher, launcher.with_name("gp-2.17.exe"))

    code = dest / "sagespawn.c"
    pyd = target / "sagespawn.cp314-mingw_x86_64_ucrt_gnu.pyd"
    run(tcbin / "python.exe", "-I", "-B", "-c",
        "import sys; sys.path.insert(0,sys.argv.pop(1)); "
        "from Cython.Compiler.Main import setuptools_main; "
        "sys.argv.pop(0); setuptools_main()",
        site, "-3", "--module-name", "sage.interfaces.sagespawn", "-I", ".",
        "--embed-positions", "-X", "binding=True,embedsignature=True,auto_pickle=False",
        "-o", code, "sage/interfaces/sagespawn_windows.pyx")
    run(tcbin / "gcc.exe", "-std=c17", "-O2", "-g0", "-DNDEBUG", "-fno-strict-aliasing",
        "-shared", "-Wl,--no-insert-timestamp", "-s", "-I" + str(toolchain / "include/python3.14"),
        code, runtime / "bin/libpython3.14.dll", "-o", pyd)
    for binary in [pyd, gp / "gp.exe", gp / "libpari.dll", launcher]:
        imports = subprocess.check_output([tcbin / "objdump.exe", "-p", binary], env=env).lower()
        if b"msys-2.0.dll" in imports or b"cygwin1.dll" in imports:
            raise RuntimeError("Unexpected POSIX emulation dependency")
        print(hashlib.sha256(binary.read_bytes()).hexdigest(), binary.relative_to(dest / 'stage'), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build the Win64 subprocess extension and isolated GP runtime")
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--runtime", type=Path, default=None)
    parser.add_argument("--toolchain", type=Path, default=Path("work/ucrt/ucrt64"))
    parser.add_argument("--dest", type=Path, default=Path("work/spawn"))
    build(**{k: v.resolve() for k, v in vars(component_args(parser)).items()})
