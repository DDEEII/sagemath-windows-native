import os as _os
import sys as _sys
_SAGE_LOCAL = _os.environ.get('SAGE_LOCAL') or _sys.prefix
# In an editable install, these replace what (in a non-editable
# install) would have been the installation path. The cython()
# function needs them so that it can locate headers and such.
MESON_SOURCE_ROOT = _os.path.join(_SAGE_LOCAL, 'share', 'sage', 'src')
MESON_BUILD_ROOT = _os.path.join(_SAGE_LOCAL, 'share', 'sage', 'build')

from sage.version import version as VERSION

# The path to the standalone maxima executable.
MAXIMA = _os.path.join(_SAGE_LOCAL, 'bin', 'maxima.bat')

# Set this to the empty string if your ECL can load maxima without
# further prodding.
MAXIMA_FAS = _os.path.join(_SAGE_LOCAL, "lib", "ecl-26.5.5", "maxima.fas").replace("\\", "/")
MAXIMA_PREFIX = _os.environ.get('MAXIMA_PREFIX') or _SAGE_LOCAL

# Set this to the empty string if your ECL can load Kenzo without further prodding.
KENZO_FAS = _os.path.join(_SAGE_LOCAL, 'lib', 'ecl', 'kenzo.fas')

NTL_INCDIR = ""
NTL_LIBDIR = ""

# Path to the ecl-config script
ECL_CONFIG = ""

# Path to the nauty binaries; of the form "/path/to/" or "/path/to/nauty-"
SAGE_NAUTY_BINS_PREFIX = 'nauty-'

SAGE_ECMBIN = _os.path.join(_SAGE_LOCAL, 'bin', 'ecm.exe')

# for sage_setup.setenv
SAGE_ARCHFLAGS = "unset"
SAGE_PKG_CONFIG_PATH = ""

# Used in sage.repl.ipython_kernel.install
THREEJS_DIR = _os.path.join(_SAGE_LOCAL, 'share', 'threejs-sage')

# OpenMP flags, if available.
OPENMP_CFLAGS = "-fopenmp"
OPENMP_CLIB = ""
OPENMP_CXXFLAGS = "-fopenmp"
OPENMP_CXXLIB = ""

# build-time feature flags
defer_feature_checks = 1
bliss_enabled = 1
brial_enabled = 1
coxeter3_enabled = 1
eclib_enabled = 1
libbraiding_enabled = 1
libhomfly_enabled = 1
mcqd_enabled = 1
meataxe_enabled = 1
rankwidth_enabled = 1
sirocco_enabled = 1
tdlib_enabled = 1


def get_include_dirs():
    from sage.misc.superseded import deprecation
    deprecation(42525, "sage.config.get_include_dirs() has been moved to sage.misc.cython.get_include_dirs()")
    from sage.misc.cython import get_include_dirs as _gid
    return _gid()
