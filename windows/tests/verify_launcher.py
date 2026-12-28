"""Exercise a staged or unpacked Sage Windows distribution with a clean PATH.

Use a system Python. Optional --interrupt requires test_ctrl_c.py alongside.
For Unicode relocation tests, pass the path of a copy installed under a name
containing spaces, CJK and/or non-BMP characters.
"""

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path


def verify(root, scratch, interrupt, expect_version=None):
    env = dict(
        os.environ,
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONHOME="X:\\invalid-home",
        PYTHONPATH="X:\\invalid-path",
        PYTHONNOUSERSITE="",
        PYTHONUTF8="0",
        PYTHONIOENCODING="cp1252",
        PATH=os.environ["WINDIR"] + "\\System32;" + os.environ["WINDIR"],
        DOT_SAGE=str(scratch / "用户数据"),
        HOME=str(scratch),
        USERPROFILE=str(scratch),
        APPDATA=str(scratch / "appdata"),
        LOCALAPPDATA=str(scratch / "localdata"),
        MPLCONFIGDIR=str(scratch / "mpl"),
        IPYTHONDIR=str(scratch / "ipython"),
    )
    (scratch / "用户数据").mkdir()
    sage = root / "sage.exe"
    gap = root / "bin/gap.exe"

    def invoke(exe, *args, stdin="", status=0):
        p = subprocess.run(
            [str(exe), *args],
            cwd=scratch,
            env=env,
            input=stdin,
            encoding="utf-8",
            capture_output=True,
            timeout=120,
        )
        if p.returncode != status or p.stderr:
            raise RuntimeError((exe.name, args, p.returncode, p.stdout, p.stderr))
        print(exe.name, args[0], p.returncode, ascii(p.stdout.strip()), flush=True)
        return p.stdout

    argv = [
        "中文 空格",
        'quote"here',
        "",
        'two\\\\"slashes"  ',
        "trailing backslash \\",
        "*",
        "\t",
        "𐌀",
        "a&b %PATH% | <>! ^",
    ]
    assert (
        json.loads(
            invoke(
                sage,
                "--python",
                "-c",
                "import json,sys;print(json.dumps(sys.argv[1:]))",
                *argv,
            )
        )
        == argv
    )
    assert (
        invoke(
            sage,
            "-python",
            "-c",
            'import os,sys,ctypes; assert not os.getenv("PYTHONHOME") and not os.getenv("PYTHONPATH"); '
            "assert sys.flags.no_user_site and sys.flags.utf8_mode; assert ctypes.windll.kernel32.GetACP()==65001; "
            "print(input())",
            stdin="中文输入\n",
        )
        == "中文输入\n"
    )
    invoke(sage, "--python", "-c", "import sys;sys.exit(37)", status=37)
    actual = invoke(sage, "--version").strip()
    versions = json.loads(invoke(
        sage, "--python", "-c",
        "import json; from importlib.metadata import version as dist; "
        "from sage.config import VERSION; from sage.version import version; "
        "print(json.dumps([VERSION, version, dist('sagemath')]))",
    ))
    assert actual and versions[:2] == [actual, actual], (actual, versions)
    if expect_version is not None:
        assert actual == expect_version, (actual, expect_version)
    marker = root / "share/sage/windows-build.json"
    if marker.is_file():
        source = json.loads(marker.read_bytes())["source"]
        assert actual == source["sage_version"]
        assert versions[2] == source["distribution_version"]
        kernel = root / "share/jupyter/kernels/sagemath/kernel.json"
        assert json.loads(kernel.read_bytes())["display_name"] == "SageMath " + actual
    script = scratch / "中文 示例.sage"
    script.write_text('print("脚本",3^5)\n', encoding="utf-8")
    assert invoke(sage, str(script)).strip() == "脚本 243"
    code = """
R = PolynomialRing(QQ,"x,y")
x,y = R.gens()
assert list(R.ideal(x*y-1,x-y).groebner_basis()) == [y^2-1,x-y]
for K in (GF(2^17,"a",impl="ntl"), GF(3^3,"b",impl="givaro")):
    a = K.gen()
    R = PolynomialRing(K,"x,y")
    x,y = R.gens()
    assert ((a*x+y)^3)[x^3] == a^3
assert SymmetricGroup(5).character_table().nrows() == 7
print("Sage checks passed")
"""
    assert invoke(sage, "-c", code).strip() == "Sage checks passed"
    for mode in ("0", "1"):
        result = invoke(
            sage,
            "--python",
            "-X",
            "utf8=" + mode,
            "-c",
            "import sys; from sage.all import *; from sage.libs.gap.util import kernel_info; "
            'print(kernel_info()[2]); print(sys.flags.utf8_mode,libgap.eval("Size(SymmetricGroup(6))"))',
        )
        assert result.splitlines() == [root.as_posix() + "/share/gap/", mode + " 720"]
    systemfile = root / "lib/python3.14/site-packages/sage/ext_data/gap/kernel-info.g"
    kernel = invoke(gap, "--systemfile", str(systemfile)).splitlines()
    assert kernel == [
        "4.16.1",
        "x86_64-w64-mingw32-default64-kv11",
        root.as_posix() + "/share/gap/",
    ]
    assert (
        invoke(
            gap,
            "-A",
            "-q",
            "-r",
            "-c",
            'Print("测试 ",Size(SymmetricGroup(5)),"\\n");QUIT;',
        ).strip()
        == "测试 120"
    )
    invoke(gap, "-A", "-q", "-r", "-c", "QuitGap(37);", status=37)
    if interrupt:
        from test_ctrl_c import test

        test(sage)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("--interrupt", action="store_true")
    parser.add_argument("--expect-version")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(
        prefix="sage-launch-", dir=Path.cwd()
    ) as temp:
        verify(args.runtime.resolve(strict=True), Path(temp), args.interrupt, args.expect_version)
    print("Windows launcher checks passed.")
