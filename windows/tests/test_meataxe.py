"""Run with Sage's Python. Optionally pass the stage/ overlay to test before install."""
from pathlib import Path
import importlib.util
import os
import sys
from pickle import dumps, loads

if len(sys.argv) == 2:
    prefix = Path(sys.argv[1]).resolve()
    sage = prefix / "lib/python3.14/site-packages/sage"
    dll_dir = os.add_dll_directory(str(prefix / "bin"))
    os.environ["MTXLIB"] = str(prefix / "share/meataxe")

    class MeatAxe:
        def find_spec(self, fullname, path, target=None):
            matrix_space = prefix.parent / "matrix_space.py"
            if fullname == "sage.matrix.matrix_space" and matrix_space.exists():
                return importlib.util.spec_from_file_location(fullname, matrix_space)
            if fullname in ("sage.libs.meataxe", "sage.matrix.matrix_gfpn_dense"):
                package, name = fullname.split(".")[1:]
                binary = next((sage / package).glob(name + ".*.pyd"))
                return importlib.util.spec_from_file_location(fullname, binary)
    sys.meta_path.insert(0, MeatAxe())

from sage.all import GF, MatrixSpace, matrix
from sage.features.meataxe import Meataxe
from sage.matrix.matrix_gfpn_dense import Matrix_gfpn_dense
from sage import env
print("MTXLIB", env.MTXLIB)
assert Meataxe().is_present()
for order in (3, 9, 25, 27, 49, 125, 169, 243, 251):
    K = GF(order, "a")
    a = K.gen()
    M = MatrixSpace(K, 3, implementation="meataxe")
    A = M([[1, a, 0], [0, 1, a], [0, 0, 1]])
    assert isinstance(A, Matrix_gfpn_dense)
    if K.degree() > 1:
        default = matrix(K, [[1, a, 0], [0, 1, a], [0, 0, 1]])
        assert isinstance(default, Matrix_gfpn_dense) and default == A
    assert A.rank() == 3
    assert A * A.inverse() == M.one()
    assert A + A == M([[2, 2*a, 0], [0, 2, 2*a], [0, 0, 2]])
    assert A * A == M([[1, 2*a, a*a], [0, 1, 2*a], [0, 0, 1]])
    assert A.echelon_form() == M.one()
    assert loads(dumps(A)) == A
    print(order, type(A).__name__, "OK", flush=True)
print("MeatAxe:", sys.modules["sage.libs.meataxe"].__file__)
print("Matrix:", sys.modules["sage.matrix.matrix_gfpn_dense"].__file__)
