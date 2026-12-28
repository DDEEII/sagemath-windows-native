"""Build the matching Singular resource library with Windows drive-letter support."""
# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
from sage_version import SOURCE, component_args
import argparse
import hashlib
import os
import re
import shutil
import subprocess


def build(runtime, toolchain, dest, ginac, source=None):
    tcbin = toolchain / 'bin'
    binary = 'libsingular_resources-4-4-1.dll'
    upstream = ginac / 'Singular'
    version = subprocess.check_output(['git', '-C', upstream, 'rev-parse', 'HEAD'], text=True).strip()
    if version != 'fc93f43aefd9c6fa6a606ce46eb9f34864d8baee':
        raise ValueError('Expected the pinned Singular 4.4.1 sources')
    env = dict(os.environ, PATH=os.pathsep.join([str(tcbin), os.environ['PATH']]))
    stage = dest / 'singular-resources'
    stage.mkdir(exist_ok=True, parents=True)
    (dest / 'factory').mkdir(exist_ok=True)
    shutil.copyfile(upstream / 'factory/globaldefs.h', dest / 'factory/globaldefs.h')
    for name in ('feFopen.cc', 'feFopen.h', 'feResource.cc', 'feResource.h',
                 'fegetopt.c', 'fegetopt.h', 'omFindExec.h', 'omFindExec.c'):
        data = (upstream / 'resources' / name).read_text(encoding='latin-1')
        if name == 'feResource.h':
            data = data.replace("const char fePathSep = ':'", "const char fePathSep = ';'")
        if name == 'feResource.cc':
            data = data.replace('X_OK', 'F_OK')
            data = data.replace('#define MAXRESOURCELEN 5*MAXPATHLEN', '#define MAXRESOURCELEN 65536')
            data = data.replace('  // Remove unnecessary .. and //',
                                '''  for (fn = fname; *fn; ++fn) if (*fn == 92) *fn = '/';
  // Remove unnecessary .. and //''')
        if name == 'feFopen.cc':
            # fevoices calls fseek/ftell for each line of script files. In
            # text mode UCRT may reread a line when a file has LF endings.
            data = data.replace('#if (defined(__CUGWIN__))', '#if defined(_WIN32) || defined(__CUGWIN__)')
        if name == 'omFindExec.c':
            data = data.replace("(fname[0] == '/')", "(fname[0] == '/' || fname[0] == 92 || (fname[0] && fname[1] == ':'))")
            data = data.replace("*p != ':'", "*p != ';'")
            data = data.replace('        while (*p &&', '''        if (strcspn(p, ";") + strlen(name) + 2 > sizeof(tbuf)) {
          p += strcspn(p, ";");
          if (!*p) break;
          p++;
          continue;
        }
        while (*p &&''')
        (stage / name).write_text(data, encoding='latin-1', newline='\n')
    (stage / 'singular_resourcesconfig.h').write_text('''#pragma once
#define PREFIX ""
#define BIN_DIR ""
#define LIB_DIR ""
#define DATA_TO_HTML_DIR "%D/doc/singular/html"
#define HAVE_UNISTD_H 1
#define STDC_HEADERS 1
#define HAVE_GETCWD 1
''', encoding='ascii')
    with (stage / 'build.log').open('wb') as log:
        def run(*args):
            subprocess.run(args, env=env, cwd=stage, check=True, stdout=log, stderr=subprocess.STDOUT)
        run(tcbin/'gcc.exe', '-O2', '-std=gnu17', '-c', 'fegetopt.c', 'omFindExec.c')
        run(tcbin/'g++.exe', '-O2', '-std=c++17', '-g0', '-shared', '-s',
            '-Wl,--no-insert-timestamp', '-Wl,--export-all-symbols',
            'feFopen.cc', 'feResource.cc', 'fegetopt.o', 'omFindExec.o', '-o', dest / binary)

    def exports(path):
        table = subprocess.check_output([tcbin/'objdump.exe','-p',path.name],cwd=path.parent,env=env)
        return set(re.findall(rb'\+base\[\s*\d+\]\s+[0-9a-f]{4}\s+(\S+)', table))

    before = exports(runtime / 'bin' / binary)
    after = exports(dest / binary)
    if before != after or len(after) != 25:
        raise RuntimeError(f'Export differences: {before ^ after}, total {len(after)}')
    print(hashlib.sha256((dest / binary).read_bytes()).hexdigest(), dest / binary)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key, default in dict(source=SOURCE, runtime=None,
                             toolchain='work/ucrt/ucrt64', dest='work/launcher',
                             ginac='work/ginac').items():
        parser.add_argument('--' + key, type=Path, default=Path(default) if default is not None else None)
    build(**{k: v.resolve() for k, v in vars(component_args(parser)).items()})
