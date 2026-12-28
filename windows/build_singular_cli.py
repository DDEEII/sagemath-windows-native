"""Rebuild Singular 4.4.1's native Windows command-line frontend.

Run build_ginac.py and build_polynomials.py first to prepare the pinned
Singular sources, Factory headers and Windows-specific header tree.
The two accompanying local files are singular_win32.cpp and utf8.manifest.
"""
# SPDX-License-Identifier: GPL-2.0-or-later
import argparse
import hashlib
import os
from pathlib import Path
from sage_version import component_args
import shutil
import subprocess


def build(runtime, toolchain, dest, ginac, poly, manifest, source=None):
    scripts = Path(__file__).resolve().parent
    manifest = manifest or scripts / 'utf8.manifest'
    tcbin = toolchain / 'bin'
    bindir = runtime / 'bin'
    dest.mkdir(exist_ok=True, parents=True)
    inc = poly / 'include'
    sg = ginac / 'Singular/Singular'
    version = subprocess.check_output(['git', '-C', sg, 'rev-parse', 'HEAD'], text=True).strip()
    if version != 'fc93f43aefd9c6fa6a606ce46eb9f34864d8baee':
        raise ValueError('Expected the Singular 4.4.1 checkout prepared by build_ginac.py')
    env = dict(os.environ, PATH=os.pathsep.join([str(tcbin), os.environ['PATH']]))
    local = dest / 'cli-include/Singular'
    local.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(sg/'feOpt.inc', local/'feOpt.inc')
    opt = (sg/'feOpt.h').read_text(encoding='utf-8')
    (local/'feOpt.h').write_text(opt.replace('((long)(feOptSpec', '((intptr_t)(feOptSpec'), encoding='utf-8')
    text = (sg / 'tesths.cc').read_text(encoding='utf-8')
    text = text.replace('extern void siInit(char *);', '''extern void siInit(char *);
extern "C" char *sage_singular_location();
extern "C" char *sage_singular_pipe_read(const char *, char *, int);
extern "C" void sage_singular_binary_file(FILE *);
static bool open_windows_file(char *path)
{
  if (newFile(path)) return true;
  sage_singular_binary_file(currentVoice->files);
  return false;
}''')
    text = text.replace('siInit(argv[0]);','''char *location = sage_singular_location();
  if (!location) {
    fputs("Singular: could not locate Windows installation\\n", stderr);
    return 1;
  }
  siInit(location);''')
    text = text.replace('long cpus=(long)feOptValue(FE_OPT_CPUS);', 'intptr_t cpus=(intptr_t)feOptValue(FE_OPT_CPUS);')
    text = text.replace('newFile(argv[i]);', 'open_windows_file(argv[i]);').replace('newFile(buf);','open_windows_file(buf);')
    text = text.replace('  if (fe_optind < argc)', '''  currentVoice=feInitStdin(NULL);
  if (currentVoice->sw == BI_file && fe_fgets_stdin != fe_fgets_dummy) {
    currentVoice->sw = BI_stdin;
    fe_fgets_stdin = sage_singular_pipe_read;
  }
  if (fe_optind < argc)''')
    text = text.replace('''  else
  {
    currentVoice=feInitStdin(NULL);
  }

  // before scripts''', '''  // before scripts''')
    main = dest / 'tesths.cc'
    main.write_text(text,encoding='utf-8',newline='\n')
    incs = [local, local.parent, inc, inc/'singular', inc/'singular/Singular', ginac/'include']
    libs = [bindir / f for f in ('libSingular-4-4-1.dll', 'libpolys-4-4-1.dll',
                                  'libfactory-4-4-1.dll','libsingular_resources-4-4-1.dll',
                                  'libomalloc-0-9-6.dll','libgmp-10.dll')]
    rc = dest/'singular-utf8.rc'
    rc.write_text('1 24 "'+manifest.as_posix()+'"\n',encoding='utf-8')
    subprocess.run([tcbin/'windres.exe','-i',rc,'-o',dest/'singular-utf8.o'],env=env,check=True)
    cmd=[tcbin/'g++.exe','-std=c++17','-O2','-g0','-s','-fno-delete-null-pointer-checks',
         '-DNDEBUG','-DSING_NDEBUG','-DOM_NDEBUG','-DVERSION="4.4.1"','-DVERSION_DATE="Jan 2025"',
         '-Wl,--no-insert-timestamp', *['-I'+str(i) for i in incs],
         main, scripts/'singular_win32.cpp', dest/'singular-utf8.o', *libs, '-o', dest/'Singular.exe']
    with (dest/'build-singular-cli.log').open('wb') as log:
        subprocess.run(cmd,env=env,check=True,stdout=log,stderr=subprocess.STDOUT)
    binary = dest / 'Singular.exe'
    imports = subprocess.check_output([tcbin/'objdump.exe','-p',binary],env=env).lower()
    if not b'libsingular-4-4-1.dll' in imports or any(x in imports for x in (b'cygwin1.dll', b'msys-2.0.dll')):
        raise RuntimeError('Unexpected imports in Singular.exe')
    print(hashlib.sha256(binary.read_bytes()).hexdigest(), binary)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, help='Sage checkout (accepted for the common build driver)')
    parser.add_argument('--manifest', type=Path, help='Override the bundled UTF-8 application manifest')
    for key, default in dict(runtime=None,
                             toolchain='work/ucrt/ucrt64', dest='work/launcher',
                             ginac='work/ginac', poly='work/poly').items():
        parser.add_argument('--'+key,type=Path,default=Path(default) if default is not None else None)
    build(**{k: v.resolve() if v else v for k, v in vars(component_args(parser)).items()})
