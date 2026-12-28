"""Offline fixtures for ci/dependencies.py. No checkout, downloads or compiler."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
import dependencies as deps


class DependenciesTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.site = self.root / "runtime/lib/python3.14/site-packages"
        self.lock = self.root / "lock.json"
        self.out = self.root / "report.json"
        self.args = ["--source", str(self.root), "--lock", str(self.lock), "--out", str(self.out)]
        self.packages = [self.pin("python", "3.14.11-1"), self.pin("gmp", "6.3.0-2"),
                         self.pin("python-numpy", "2.4.1-1")]
        self.cache = [dict(stage="bootstrap", path="files/" + item["filename"],
                           sha256=item["sha256"]) for item in self.packages]
        self.write_locks()
        self.put("build/pkgs/gmp/type", "standard")
        self.put("build/pkgs/gmp/package-version.txt", "6.3.0.p1")
        self.put("build/pkgs/gmp/dependencies", "| $(PYTHON)\nignored comment")
        self.put("build/pkgs/numpy/type", "standard")
        self.put("build/pkgs/numpy/version_requirements.txt", "numpy >=2.3")
        self.put("meson.build", "project('Sage', ['c', 'cpp'], default_options: ['cpp_std=c++17'])")
        self.put("meson.options", "option('extra', type: 'feature', value: 'auto')")
        self.meson = (
            "msg = '''\ndependency('embedded')\n'''\n"
            "# dependency('comments')\n"
            "dep = dependency(\n  ['gmp', 'other'], # quoted fallback\n"
            "  version: ['>=6', '<7'],\n)\n"
            "dep2 = cc.find_library('maybe', required: get_option('extra'))\n"
            "if not is_windows\n  dependency('excluded')\nendif\n"
        )
        self.put("src/meson.build", self.meson)
        self.project = (
            "[project]\nname='sage'\nrequires-python='>=3.13, <3.16'\n"
            "dependencies=['numpy>=2.3', \"posixlib; sys_platform != 'win32'\"]\n"
            "[project.optional-dependencies]\ndocs=['optional']\n"
            "[external]\nhost-requires=['pkg:generic/gmp']\n"
        )
        self.put("pyproject.toml", self.project)
        self.run_gate(0, "--freeze")
        self.original = self.lock.read_bytes()

    def pin(self, package, version):
        return dict(name=package, version=version, sha256="a" * 64,
                    filename=f"{deps.UCRT}{package}-{version}-any.pkg.tar.zst")

    def put(self, relative, data):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf8")

    def write_locks(self):
        self.put("windows/ucrt64.lock.json", json.dumps(dict(packages=self.packages)))
        self.put("windows/windows-cache.json", json.dumps(dict(archives=self.cache)))

    def run_gate(self, expected, *options):
        with redirect_stdout(io.StringIO()) as stream:
            code = deps.main(self.args + list(options))
        self.assertEqual(expected, code, stream.getvalue())
        if "--freeze" not in options:
            self.assertEqual(self.original, self.lock.read_bytes())
        return deps.load(self.out)

    def test_clean_and_deterministic(self):
        first = self.run_gate(0)
        self.assertEqual(first, self.run_gate(0))
        self.assertEqual([], first["changes"])
        self.assertEqual(2, first["summary"]["inactive"])
        self.assertEqual(2, first["summary"]["optional"])
        self.assertNotIn("embedded", str(first["inventory"]))
        self.assertNotIn("comments", str(first["inventory"]))
        self.assertNotIn("ignored comment", str(first["inventory"]))
        self.assertEqual("gmp", first["resolution"]["src/meson.build/dependency/gmp"]["provider"])

    def test_source_patch_and_satisfied_minimum(self):
        self.put("build/pkgs/gmp/package-version.txt", "6.3.1")
        self.put("pyproject.toml", self.project.replace("numpy>=2.3", "numpy>=2.4"))
        self.assertEqual(2, len(self.run_gate(0)["changes"]))

    def test_optional_changes_and_removal(self):
        self.put("build/pkgs/demo/type", "optional")
        self.put("build/pkgs/demo/requirements.txt", "demo>=1.3")
        self.put("pyproject.toml", self.project.replace("'numpy>=2.3', ", ""))
        self.put("src/meson.build", self.meson + "dependency('new', required: false)\n")
        changes = self.run_gate(0)["changes"]
        self.assertEqual({"removed", "added"}, {d["action"] for d in changes})

    def test_spkg_major_and_new_build_edge(self):
        self.put("build/pkgs/gmp/package-version.txt", "7.0.0")
        self.put("build/pkgs/gmp/dependencies", "foo | newtool")
        errors = "\n".join(self.run_gate(1)["blockers"])
        for term in ("major", "foo", "newtool"):
            self.assertIn(term, errors)

    def test_spkg_text_links_without_git(self):
        self.put("VERSION.txt", "6.3.0.p1\n")
        self.put("build/pkgs/gmp/package-version.txt", "../../../VERSION.txt")
        self.assertEqual([], self.run_gate(0)["changes"])
        self.put("build/pkgs/gmp/checksums.ini", "sha256 = " + "f" * 64)
        for package, parent in (("alias", "gmp"), ("copy", "alias")):
            for name in ("dependencies", "package-version.txt", "checksums.ini"):
                self.put(f"build/pkgs/{package}/{name}", f"../{parent}/{name}")
        inventory = self.run_gate(0, "--freeze")["inventory"]["spkgs"]
        self.original = self.lock.read_bytes()
        for package in ("alias", "copy"):
            self.assertEqual("6.3.0.p1", inventory[package]["version"])
            self.assertEqual("f" * 64, inventory[package]["sha256"])
            self.assertEqual(["$(PYTHON)"], inventory[package]["order_only"])
        self.put("build/pkgs/gmp/dependencies", "newtool")
        self.assertIn("build/pkgs/copy: new depends dependency newtool",
                      str(self.run_gate(1)["blockers"]))

    def test_spkg_rejects_invalid_links(self):
        for ref in ("../../../../outside", "../gmp/checksums.ini", "../../../VERSION.txt",
                    r"..\..\outside", "/absolute", "C:/outside", "//server/share"):
            with self.subTest(ref=ref):
                self.put("build/pkgs/gmp/dependencies", ref)
                self.assertIn("invalid SPKG reference", str(self.run_gate(2)["blockers"]))
        self.put("build/pkgs/gmp/dependencies", "../missing/dependencies")
        self.assertEqual("error", self.run_gate(2)["status"])
        self.put("build/pkgs/gmp/dependencies", "../numpy/dependencies")
        self.put("build/pkgs/numpy/dependencies", "../gmp/dependencies")
        self.assertIn("cyclic SPKG reference", str(self.run_gate(2)["blockers"]))

    def test_spkg_native_links(self):
        path = self.root / "build/pkgs/numpy/dependencies"
        try:
            path.symlink_to("../gmp/dependencies")
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are unavailable")
        row = self.run_gate(0)["inventory"]["spkgs"]["numpy"]
        self.assertEqual(["$(PYTHON)"], row["order_only"])
        path.unlink()
        path.symlink_to("../../../meson.build")
        self.assertIn("invalid SPKG reference", str(self.run_gate(2)["blockers"]))

    def test_unknown_new_standard_package(self):
        self.put("build/pkgs/unresolved/type", "standard")
        self.assertIn("unresolved", str(self.run_gate(1)["blockers"]))

    def test_sage_tool_self_reference_is_scoped_to_its_own_recipe(self):
        self.put("VERSION.txt", "11.0")
        for name in ("sage-docbuild", "sage-setup"):
            package = name.replace("-", "_")
            self.put(f"src/{package}/__init__.py", "")
            self.put(f"pkgs/{name}/pyproject.toml", f"[project]\nname='{name}'\ndynamic=['version']\n"
                     "[tool.setuptools.dynamic]\nversion={file=['VERSION.txt']}\n")
            self.put(f"pkgs/{name}/VERSION.txt", "11.0")
            self.put(f"build/pkgs/{package}/package-version.txt", "../../../VERSION.txt")
            self.put(f"build/pkgs/{package}/type", "standard")
            self.put(f"build/pkgs/{package}/version_requirements.txt", f"{name} ~= 11.0rc2")
        self.run_gate(0, "--freeze")
        self.original = self.lock.read_bytes()
        self.put("VERSION.txt", "11.1.beta0")
        for name in ("sage-docbuild", "sage-setup"):
            package = name.replace("-", "_")
            self.put(f"pkgs/{name}/VERSION.txt", "11.1.beta0")
            self.put(f"build/pkgs/{package}/version_requirements.txt", f"{name} ~= 11.0")
        report = self.run_gate(0)
        self.assertEqual(report["summary"]["required_source_compatible"], 2)
        prefix = "build/pkgs/sage_docbuild/version_requirements.txt"
        evidence = report["resolution"][prefix + "/sage-docbuild"]
        self.assertEqual(evidence["versions"], ["11.1.beta0"])
        self.assertEqual(evidence["provider"], "pkgs/sage-docbuild")
        self.put("pyproject.toml", self.project.replace("numpy>=2.3", "sage-docbuild~=11.0"))
        self.assertIn("pyproject.toml/dependencies/sage-docbuild", str(self.run_gate(1)["blockers"]))
        self.put("pyproject.toml", self.project)
        for req in ("sage-docbuild ~= 12.0", "sage-docbuild[extra] ~= 11.0", "unknown ~= 11.0"):
            with self.subTest(req=req):
                self.put(prefix, req)
                self.assertIn(prefix, str(self.run_gate(1)["blockers"]))
        self.put(prefix, "sage-docbuild ~= 11.0")
        self.put("pkgs/sage-docbuild/VERSION.txt", "11.0")
        self.assertIn("does not match", str(self.run_gate(1)["blockers"]))
        self.put("pkgs/sage-docbuild/VERSION.txt", "11.1.beta0")
        self.put("build/pkgs/sage_docbuild/package-version.txt", "11.1.beta0")
        self.assertIn("does not match", str(self.run_gate(1)["blockers"]))

    def test_windows_markers_and_new_extra(self):
        self.put("pyproject.toml", self.project.replace("!= 'win32'", "== 'win32'")
                 .replace("numpy>=2.3", "numpy[fancy]>=2.3"))
        errors = str(self.run_gate(1)["blockers"])
        self.assertIn("posixlib", errors)
        self.assertIn("extra", errors)

    def test_unsatisfied_constraints(self):
        self.put("pyproject.toml", self.project.replace(">=3.13", ">=3.15")
                 .replace("numpy>=2.3", "numpy>=2.6"))
        self.put("src/meson.build", self.meson.replace("<7", "<6.3"))
        self.put("build/pkgs/numpy/version_requirements.txt", "numpy !=2.4.1")
        errors = str(self.run_gate(1)["blockers"])
        for term in ("requires-python", "pyproject.toml/dependencies/numpy",
                     "version_requirements.txt", "meson.build/dependency/gmp"):
            self.assertIn(term, errors)

    def test_meson_enabled_optional_and_dynamic(self):
        self.put("meson.options", "option('extra', type: 'feature', value: 'enabled')")
        self.put("src/meson.build", self.meson + "dependency(new_var)\n")
        errors = str(self.run_gate(1)["blockers"])
        self.assertIn("maybe", errors)
        self.assertIn("new-var", errors)

    def test_meson_modules_and_external_constraint(self):
        self.put("src/meson.build", self.meson + "py.find_installation(modules: ['numpy','abcxyz'])\n")
        self.put("pyproject.toml", self.project.replace("generic/gmp", "generic/gmp >=7.0"))
        errors = str(self.run_gate(1)["blockers"])
        self.assertIn("generic/gmp", errors)
        self.assertIn("abcxyz", errors)
        self.assertNotIn("find_installation/numpy", errors)

    def test_python_and_compiler_abi(self):
        self.packages[0] = self.pin("python", "3.15.0-1")
        self.cache[0]["path"] = self.packages[0]["filename"]
        self.write_locks()
        self.put("meson.build", "project('Sage', ['c', 'cpp'], default_options: ['cpp_std=c++20'])")
        errors = str(self.run_gate(1)["blockers"])
        self.assertIn("CPython ABI", errors)
        self.assertIn("cpp_std=c++20", errors)

    def test_wheel_tags_and_architecture(self):
        self.cache.extend(dict(stage="bootstrap", sha256="c" * 64, path=f"demo-1.0-{tag}.whl")
                          for tag in ("cp39-abi3-win_amd64", "py3-none-any", "cp314-cp314-win_amd64"))
        self.write_locks()
        self.run_gate(0, "--freeze")
        self.cache.extend(dict(stage="bootstrap", sha256="c" * 64, path=f"bad-1.0-{tag}.whl")
                          for tag in ("cp314-cp314-win_arm64", "cp313-cp313-win_amd64"))
        self.write_locks()
        self.assertEqual(2, len(self.run_gate(1, "--freeze")["blockers"]))

    def test_conflicting_pin(self):
        self.cache[0]["sha256"] = "b" * 64
        self.write_locks()
        self.assertIn("conflicting SHA-256", str(self.run_gate(1)["blockers"]))

    def test_cache_change_invalidates_measured_metadata(self):
        self.put("runtime/lib/python3.14/site-packages/widget-1.dist-info/METADATA",
                 "Name: widget\nVersion: 1\n")
        self.put("pyproject.toml", self.project.replace("numpy>=2.3", "widget>=1"))
        self.run_gate(0, "--freeze", "--runtime", str(self.root / "runtime"))
        self.original = self.lock.read_bytes()
        self.run_gate(0)
        self.cache.append(dict(path="native.7z", stage="runtime", sha256="c" * 64))
        self.write_locks()
        report = self.run_gate(1)
        self.assertIn("Refresh observations", str(report["blockers"]))
        self.assertEqual(0, report["summary"]["observed_python"])

    def test_unverified_baseline_and_changed_requirement(self):
        self.put("src/meson.build", self.meson + "dependency('legacy')\n")
        self.run_gate(0, "--freeze")
        self.original = self.lock.read_bytes()
        self.assertEqual(1, self.run_gate(0)["summary"]["required_unverified"])
        self.put("src/meson.build", self.meson + "dependency('legacy', version: '>=2')\n")
        self.assertIn("legacy", str(self.run_gate(1)["blockers"]))

    def test_malformed_input(self):
        self.put("src/meson.build", "dependency('missing'")
        self.assertEqual("error", self.run_gate(2)["status"])
        self.put("src/meson.build", self.meson)
        self.put("pyproject.toml", "project = [")
        self.assertEqual("error", self.run_gate(2)["status"])


if __name__ == "__main__":
    unittest.main()
