"""Exercise an in-process Singular task queue and modular.lib on native Win64."""
import os
from pathlib import Path
import subprocess
import sys


def test_singular_tasks(runtime=None, library_overlay=None):
    root = Path(runtime or sys.prefix).resolve()
    singular = root / 'bin/Singular.exe'
    libraries = root / 'share/singular/LIB'
    path = libraries.as_posix()
    if library_overlay:
        path = Path(library_overlay).resolve().as_posix() + ';' + path
    env = dict(os.environ, SINGULAR_DEFAULT_DIR=root.as_posix(),
               SINGULAR_EXECUTABLE=singular.as_posix(), SINGULARPATH=path,
               SINGULAR_BIN_DIR=singular.parent.as_posix())
    source = """
        LIB "modular.lib";
        if (getcores() != 1) { ERROR("unexpected worker count"); }
        ring R = 0, (x,y), dp;
        ideal I = x2-y, y2-1;
        task t1 = "std", list(I);
        task t2 = "slimgb", list(I);
        startTasks(t1, t2);
        if (getState(t1) != "started") { ERROR("start failed"); }
        stopTask(t1);
        if (getState(t1) != "stopped") { ERROR("stop failed"); }
        startTasks(t1);
        list ready = waitTasks(list(t1,t2),1);
        if (size(ready) != 1 || ready[1] != 1) { ERROR("wrong wait order"); }
        if (getState(t2) != "started") { ERROR("second task did not wait"); }
        if (pollTask(t2) != 1) { ERROR("poll failed"); }
        waitAllTasks(t1,t2);
        if (getState(t1) != "completed" || getState(t2) != "completed") {
            ERROR("wait failed");
        }
        if (string(getResult(t1)) != string(std(I)) || string(getResult(t2)) != string(slimgb(I))) {
            ERROR("incorrect ideal");
        }
        killTask(t1);
        killTask(t2);
        if (getState(t1) != "uninitialized") { ERROR("kill failed"); }
        list J = parallelWaitAll(list("std","slimgb"), list(list(I),list(I)));
        if (size(J) != 2 || string(J[1]) != string(std(I)) || string(J[2]) != string(slimgb(I))) {
            ERROR("incorrect batch result");
        }
        ideal G = modular("std",list(I));
        if (string(G) != string(std(I))) { ERROR("modular failed"); }
        print("SINGULAR_TASKS_OK");
        quit;
    """
    result = subprocess.run([singular, '-q', '-t', '--no-rc'], env=env,
                            input=(' '.join(source.split())+'\n').encode('ascii'),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            timeout=30, check=True)
    text = result.stdout.decode('utf-8', errors='replace')
    assert text.strip() == 'SINGULAR_TASKS_OK', text[:3000]


if __name__ == '__main__':
    test_singular_tasks(*sys.argv[1:])
    print('Singular task queue checks passed')
