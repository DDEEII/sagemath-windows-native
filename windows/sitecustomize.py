"""Initialize the bundled Win64 libraries before Python imports any extensions."""
from pathlib import Path
import os
import sys

_root = Path(sys.prefix)
_bin = _root / 'bin'
_dll_dirs = [os.add_dll_directory(str(directory)) for directory in
             (_bin, _root/'lib', Path(__file__).parent/'pywin32_system32') if directory.is_dir()]
if str(_bin).casefold() not in os.environ.get('PATH', '').casefold().split(os.pathsep):
    os.environ['PATH'] = str(_bin) + os.pathsep + os.environ.get('PATH','')
os.environ['SAGE_LOCAL'] = str(_root)
os.environ['SAGE_ROOT'] = str(_root)
os.environ['SAGE_SRC'] = str(Path(__file__).parent)
os.environ.setdefault('SAGE_GAP_MEMORY', '512m')
# Resolve this installation's Sage kernel before older per-user kernels.
# Do not change files or settings in the user's other Jupyter installations.
_data = str(_root / 'share/jupyter')
_paths = [p for p in os.environ.get('JUPYTER_PATH', '').split(os.pathsep) if p]
os.environ['JUPYTER_PATH'] = os.pathsep.join([_data] + [p for p in _paths if p != _data])
os.environ.setdefault('JUPYTER_PREFER_ENV_PATH', '1')
_ecl = _root/'lib/ecl-26.5.5'
os.environ['ECLDIR'] = _ecl.as_posix() + '/'
os.environ['MAXIMA_PREFIX'] = _root.as_posix()
os.environ['MAXIMA_FAS'] = (_ecl/'maxima.fas').as_posix()
os.environ['PARI_DATADIR'] = (_root/'share/pari').as_posix()
os.environ['MTXLIB'] = str(_root/'share/meataxe')
os.environ['TCL_LIBRARY'] = str(_root/'lib/tcl8.6')
os.environ['TK_LIBRARY'] = str(_root/'lib/tk8.6')
