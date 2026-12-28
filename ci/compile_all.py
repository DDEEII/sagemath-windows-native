"""Compile the complete Sage Meson extension plan with Windows UCRT64 GCC.

The stage supplies CPython, Cython and third-party dependencies. The build never
uses a staged Sage extension as an input. A partial run is diagnostic only.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import time
import traceback

import pefile

if __package__:
    from .extensions import discover, generator_inputs, interpreter_generator
else:
    from extensions import discover, generator_inputs, interpreter_generator

SITE = Path("lib/python3.14/site-packages")
FIXES = Path(__file__).resolve().parent / "compiler/fixes"
RC_BOOTSTRAP = "8510e60731529f1c4d3d2e9f67b594e39384d74293fb25ac252f62ea28ced8c5"
DIRECTIVES = ("auto_pickle=False,autotestdict=False,binding=True,c_api_binop_methods=True,"
              "cdivision=True,cpow=True,embedsignature=True,fast_getattr=True")
CYTHON = ("import sys; sys.path.insert(0,sys.argv.pop(1)); "
          "from Cython.Compiler.Main import setuptools_main; "
          "sys.path.pop(0); setuptools_main()")
DLLS = {
    "py_dep": ["libpython3.14.dll"], "cypari2": ["libpari.dll"],
    "fflas": ["libfflas-1.dll", "libffpack-1.dll", "libfflas_c-1.dll", "libffpack_c-1.dll"],
    "m4rie": ["libm4rie-1.dll", "libm4ri-2.dll"],
    "blas": ["libopenblas.dll"], "gsl": ["libgsl-28.dll", "libgslcblas-0.dll"],
    "zlib": ["libz-1.dll"], "png": ["libpng16-16.dll"],
    "singular": ["libfactory-4-4-1.dll", "libpolys-4-4-1.dll", "libSingular-4-4-1.dll",
                 "libomalloc-0-9-6.dll", "libsingular_resources-4-4-1.dll", "libgf2x-3.dll",
                 "libgivaro-9.dll", "libntl-45.dll"],
    "singular_factory": ["libfactory-4-4-1.dll"], "lcalc": ["libLfunction-2.dll"],
    "ecl": ["ecl.dll"],
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_plan(source, plan):
    """Verify the complete Meson recipe even when invoked outside ci/build.py."""
    if plan.get("blockers") or plan.get("status", "passed") != "passed":
        raise ValueError("The extension plan has unresolved review items")
    expected = discover(source)
    for key in ("schema_version", "abi", "generated_files"):
        if plan.get(key) != expected[key]:
            raise ValueError(f"Extension plan differs from the current checkout: {key}")
    modules = plan["modules"]
    if len(modules) != len(expected["modules"]):
        raise ValueError("Extension plan does not cover all Meson targets")
    for recipe, item in zip(expected["modules"], modules):
        if any(item.get(key) != value for key, value in recipe.items()) or item.get("overlay") != recipe.get("overlay"):
            raise ValueError(f"Extension plan differs from Meson for {recipe['name']}")


def audit(path, name):
    with pefile.PE(str(path), fast_load=True) as pe:
        pe.parse_data_directories(directories=[0, 1, 13])
        imports = {entry.dll.decode("ascii").lower()
                   for key in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT")
                   for entry in getattr(pe, key, [])}
        init = ("PyInit_" + name.split(".")[-1]).encode()
        if pe.FILE_HEADER.Machine != 0x8664 or init not in {e.name for e in pe.DIRECTORY_ENTRY_EXPORT.symbols}:
            raise ValueError(f"Expected Windows AMD64 extension exporting {init!r}")
        if "libpython3.14.dll" not in imports or imports.intersection({"msys-2.0.dll", "cygwin1.dll", "libgap.so.11"}):
            raise ValueError(f"Unexpected DLL imports for {name}: {imports}")
        return sorted(imports)


class Build:
    def __init__(self, args):
        self.args = args
        self.work, self.source, self.rt = args.work, args.source, args.runtime
        self.tc = self.work / "ucrt/ucrt64"
        self.bin, self.site = self.rt / "bin", self.rt / SITE
        self.base = self.work / "fullcc"
        self.deps = self.base / "full-deps/include"
        if args.scratch:
            self.base /= args.scratch
        self.src = self.base / "src"
        self.out = self.base / "stage"
        self.report = (self.base if args.no_install else self.work) / "full-build.json"
        self.plan = json.loads(args.plan.read_text(encoding="utf-8"))
        validate_plan(self.source, self.plan)
        self.suffix = self.plan["abi"]["suffix"]
        self.env = dict(os.environ, PATH=str(self.tc / "bin") + os.pathsep + os.environ["PATH"],
                        PYTHONDONTWRITEBYTECODE="1", TEMP=str(self.base / "temp"), TMP=str(self.base / "temp"))
        for key in ("PYTHONPATH", "PYTHONHOME", "CPATH", "LIBRARY_PATH", "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH"):
            self.env.pop(key, None)
        self.libs = {p.name.split("-")[0].removeprefix("lib").removesuffix(".dll"): [p.name]
                     for p in self.bin.glob("*.dll")}
        self.libs.update(DLLS)
        # The export directory of an older GAP binary advertises libgap.so.11.
        # Its DEF file selects the patched libgap.dll also loaded by the launcher.
        self.libs["gap"] = [self.base / "libgap.dll.a"]
        self.patched = set()

    def prepare(self):
        for part in ("temp", "logs", "code", "stage", "src"):
            (self.base / part).mkdir(exist_ok=True, parents=True)
        # The Meson source tree contains namespace packages. Mirror just Cython
        # inputs and supply package markers so sage.cpython cannot mask cpython.
        for p in (self.source / "src/sage").rglob("*"):
            if (p.suffix in {".pyx", ".pxd", ".pxi"} or p.name == "eclsig.h") and p.is_file():
                dest = self.base / p.relative_to(self.source)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, dest)
        for folder in [self.src / "sage", *(self.src / "sage").rglob("*")]:
            if folder.is_dir():
                (folder / "__init__.py").touch()
        gen = self.src / "sage/ext/interpreters"
        gen.mkdir(parents=True, exist_ok=True)
        # The generator uses just all.py as its cache stamp. A reused build
        # directory may contain stale or incomplete outputs from a previous run.
        (gen / "all.py").unlink(missing_ok=True)
        entry = interpreter_generator(self.source)
        if generator_inputs(entry, self.source) != self.plan.get("generator_inputs"):
            raise ValueError("Interpreter generator inputs changed since planning")
        subprocess.run([sys.executable, "-B", entry, gen], check=True, env=self.env)
        for item in self.plan["generated_files"]:
            generated = self.base / item
            if generated.is_relative_to(gen):
                if not generated.is_file():
                    raise FileNotFoundError(generated)
                self.patched.add(generated)
        for m in self.plan["modules"]:
            path = self.base / m["source"]
            if m.get("overlay"):
                shutil.copyfile(self.source / m["overlay"], path)
                self.patched.add(path)
            patch = FIXES / (m["name"] + ".py")
            if patch.is_file():
                hooks = runpy.run_path(str(patch))
                for method, target in (("patch", path), ("patch_pxd", path.with_suffix(".pxd"))):
                    if method in hooks:
                        text = hooks[method](target.read_text(encoding="utf-8"))
                        target.write_text(text, encoding="utf-8", newline="\n")
                        self.patched.add(target)
                if "patch_includes" in hooks:
                    self.patched.update(hooks["patch_includes"](self.src))

    def gap_import_library(self):
        # The supplied .def lacks DATA annotations, so reconstruct these from
        # executable section boundaries to import GAP globals correctly.
        defs = self.base / "libgap.def"
        rows = ["LIBRARY libgap.dll", "EXPORTS"]
        with pefile.PE(str(self.bin / "libgap.dll"), fast_load=True) as pe:
            pe.parse_data_directories(directories=[0])
            for ent in pe.DIRECTORY_ENTRY_EXPORT.symbols:
                if ent.name is not None:
                    section = pe.get_section_by_rva(ent.address)
                    code = section.Characteristics & 0x20000000
                    rows.append(ent.name.decode("ascii") + ("" if code else " DATA"))
        defs.write_text("\n".join(rows) + "\n", encoding="ascii")
        subprocess.run([self.tc / "bin/dlltool.exe", "-d", defs, "-l", self.libs["gap"][0]],
                       cwd=self.base, env=self.env, check=True)

    def compile(self, m):
        name = m["name"]
        module = Path(*name.split("."))
        cpp = m["language"] == "cpp"
        code = (self.base / "code" / module).with_suffix("." + m["language"])
        path = self.base / m["source"]
        rel = SITE / module.with_suffix(self.suffix)
        dest = self.out / rel
        log = self.base / "logs" / (name + ".log")
        result = dict(name=name, source=m["source"], output=rel.as_posix(), status="failed",
                      language=m["language"], log=log.relative_to(self.work).as_posix())
        start = time.monotonic()
        with log.open("w", encoding="utf-8") as f:
            def run(cmd):
                print(subprocess.list2cmdline(cmd), file=f, flush=True)
                status = subprocess.run(cmd, env=self.env, cwd=self.src, stdout=f, stderr=subprocess.STDOUT)
                if status.returncode:
                    raise RuntimeError(f"{Path(cmd[0]).name} exited with code {status.returncode}")
            try:
                code.parent.mkdir(parents=True, exist_ok=True)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.unlink(missing_ok=True)
                result["source_sha256"] = sha(path)
                cy_args = m["cython_args"] or ["--module-name", name]
                run([self.tc / "bin/python.exe", "-I", "-B", "-c", CYTHON, self.site, "-3",
                     *(["--cplus"] if cpp else []), *cy_args, "-I", ".", "-I", self.site / "Cython/Includes",
                     "-I", self.site, "--embed-positions", "-X", DIRECTIVES, "-o", code,
                     path.relative_to(self.src).as_posix()])
                result["generated_sha256"] = sha(code)
                self.link(m, code, dest, result, run)
                result["imports"] = audit(dest, name)
                result.update(status="built", sha256=sha(dest), bytes=dest.stat().st_size)
            except Exception as error:
                result["error"] = str(error)
                traceback.print_exc(file=f)
        result["seconds"] = round(time.monotonic() - start, 3)
        return result

    def link(self, m, code, dest, result, run):
        name = m["name"]
        cpp = m["language"] == "cpp"
        src, site, work = self.source / "src", self.site, self.work
        brial = work / "pbori/brial-1.2.15"
        inc = [self.base / "code", self.deps, self.tc / "include/python3.14",
               site / "cysignals", site / "memory_allocator", work / "matrices/include", work / "poly/include",
               work / "poly/include/singular", self.rt / "tools/ucrt64/include/singular", work / "ginac/include", work / "launcher/include",
               work / "optional", work / "optional/ucrt64/include", work / "graphs/ucrt64/include",
               work / "meataxe/ucrt64/include", work / "eclib/eclib-20250627/libsrc",
               brial / "libbrial/include", brial / "groebner/include", self.rt,
               self.src, (self.base / m["source"]).parent, src, (self.source / m["source"]).parent,
               *[self.source / p for p in m["include_dirs"]],
               *[src / "sage" / p for p in ("cpython", "ext", "libs", "libs/ntl", "libs/flint", "libs/gmp",
                   "libs/gsl", "libs/singular", "rings", "rings/finite_rings", "rings/polynomial", "symbolic", "symbolic/ginac")],
               self.rt / "tools/ucrt64/include", self.tc / "include", site / "cypari2", site / "gmpy2"]
        libs = [self.bin / n for dep in m["dependencies"] for n in self.libs.get(dep, [])]
        libs.extend(self.bin / n for n in ("libgmp-10.dll", "libflint-24.dll", "libmpfr-6.dll"))
        extra = [self.source / p for p in m["extra_sources"]]
        flags = []
        for root, target in ((self.source, "sage-source"), (self.work, "build"), (self.rt, "runtime"),
                             (FIXES.parent, "compiler")):
            for spelling in dict.fromkeys((str(root), root.as_posix())):
                flags.append(f"-ffile-prefix-map={spelling}={target}")
        if name == "sage.symbolic.expression":
            archive = work / "ginac/libpynac.a"
            result["ginac_sha256"] = sha(archive)
            extra = ["-Wl,--whole-archive", archive, "-Wl,--no-whole-archive"]
        if name == "sage.libs.sirocco":
            extra.append(work / "optional/ucrt64/lib/libsirocco.a")
        if name == "sage.libs.coxeter3.coxeter":
            extra.extend(sorted((work / "optional/obj").glob("cox-*.o")))
        if name.startswith("sage.libs.eclib."):
            flags += ["-DFLINT=1"]
        if "fflas" in m["dependencies"]:
            libs.append(self.bin / "libgomp-1.dll")
        if "openmp" in m["dependencies"]:
            flags += ["-fopenmp"]
        header = FIXES / (name + ".h")
        if header.is_file():
            flags += ["-include", header]
        run([self.tc / "bin" / ("g++.exe" if cpp else "gcc.exe"), "-std=gnu++17" if cpp else "-std=gnu17",
             "-O" + self.args.optimize, "-g0", "-DNDEBUG", "-DSING_NDEBUG", "-DOM_NDEBUG",
             "-Wa,-mbig-obj", "-fno-strict-aliasing", "-fwrapv", "-shared", "-s", "-Wl,--no-insert-timestamp",
             *m["compile_args"], *flags, *["-I" + str(i) for i in dict.fromkeys(inc)],
             code, *extra, *dict.fromkeys(libs), *m["link_args"], "-o", dest])

    def install(self, rows):
        for r in rows:
            path = self.rt / r["output"]
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.out / r["output"], path)
            if sha(path) != r["sha256"]:
                raise RuntimeError(f"Installation digest mismatch: {path}")
        for p in self.patched:
            dest = self.site / p.relative_to(self.src)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dest)
        bootstrap = self.site / ("sage/_bootstrap" + self.suffix)
        if bootstrap.exists() and sha(bootstrap) == RC_BOOTSTRAP:
            bootstrap.unlink()
            return True
        return False

    def execute(self):
        modules = self.plan["modules"]
        if self.args.only:
            modules = [m for m in modules if m["name"] in self.args.only]
            if len(modules) != len(set(self.args.only)):
                raise ValueError("Unknown module in --only")
        if not modules or len(modules) != len({m["name"] for m in modules}):
            raise ValueError("Empty or duplicate module list")
        data = dict(schema_version=1, total=len(modules), success=False, built=0, failed=0,
                    installed=False, modules=[], plan_sha256=sha(self.args.plan))
        def write():
            temp = self.report.with_suffix(".tmp")
            temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            for attempt in range(31):
                try:
                    temp.replace(self.report)
                    break
                except PermissionError:
                    if attempt == 30:
                        raise
                    time.sleep(0.1)
        self.report.parent.mkdir(exist_ok=True, parents=True)
        write()
        try:
            self.prepare()
            if any("gap" in m["dependencies"] for m in modules):
                self.gap_import_library()
            with concurrent.futures.ThreadPoolExecutor(max_workers=self.args.jobs) as pool:
                futures = [pool.submit(self.compile, m) for m in modules]
                for i, future in enumerate(concurrent.futures.as_completed(futures), 1):
                    r = future.result()
                    data["modules"].append(r)
                    data[r["status"]] += 1
                    if i % 10 == 0 or r["status"] == "failed" or i == len(modules):
                        print(f"{i}/{len(modules)} {r['name']} {r['status']}  built={data['built']} failed={data['failed']}", flush=True)
                        write()
            data["modules"].sort(key=lambda r: r["name"])
            if data["failed"]:
                return 1
            if not self.args.no_install:
                data["removed_unneeded_bootstrap"] = self.install(data["modules"])
                data["installed"] = True
            data["success"] = True
            write()
            if data["installed"]:
                subprocess.run([sys.executable, "-B", self.source / "windows/refresh_metadata.py",
                                "--source", self.source, "--runtime", self.rt, "--report", self.report], check=True)
            return 0
        except Exception as error:
            data.update(success=False, error=str(error))
            raise
        finally:
            if not data["success"]:
                write()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "work", "runtime", "plan"):
        parser.add_argument("--" + name, required=True, type=lambda s: Path(s).resolve())
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--optimize", choices=["0", "1", "2", "3"], default="1")
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--no-install", action="store_true")
    parser.add_argument("--scratch", help="Separate diagnostic directory name below work/fullcc")
    args = parser.parse_args()
    if (args.only or args.scratch) and not args.no_install:
        parser.error("Use --no-install for partial or diagnostic builds")
    if args.scratch and not args.scratch.isidentifier():
        parser.error("Invalid diagnostic folder name")
    return Build(args).execute()


if __name__ == "__main__":
    sys.exit(main())
