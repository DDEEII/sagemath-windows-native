"""Provide a sequential job queue for Singular on native Windows without fork.

Sage's bundled Singular 4.4.1 is built without functional shared semaphores
and cannot create ssi:fork links. Tasks are queued by startTasks and run
in the current process when polled or waited for. A timeout is checked
between tasks. It cannot interrupt a running Singular computation.
"""
import argparse
from pathlib import Path
from sage_version import component_args

MARKER = "// SageMath Windows: in-process Singular task queue"


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f'Unexpected Singular library contents near {old[:80]!r}')
    return text.replace(old, new)


def patch_resources(text):
    text = replace_once(text, '''  if(system("cpu")>0)
  {
    int sem_cores = semaphore(system("--cpus")-1);
    int NCORES = system("semaphore", "get_value", sem_cores)+1;
  }
  else
  {
    int sem_cores = 0;
    int NCORES = 0;
  }''', '''    // A negative semaphore ID indicates execution inside the caller.
    int sem_cores = -1;
    int NCORES = 1;''')
    text = replace_once(text, '''    /* change the value of the semaphore */''', '''    if (sem_cores < 0 && n != 0) {
        ERROR("This build of Singular supports one in-process worker.");
    }

    /* change the value of the semaphore */''')
    return replace_once(text, '''    sem_cores = semaphore(n-1);''', '''    if (sem_cores < 0) {
        return(oldvalues);
    }
    sem_cores = semaphore(n-1);''')


def patch_tasks(text):
    text = replace_once(text, '''    int sem_leaves = semaphore(system("--cpus")+10);
    exportto(Tasks, sem_leaves);
    // the number of processes waiting for sem_cores with low priority
    int sem_queue = semaphore(2);''', '''    int sem_leaves = -1;
    int sem_queue = -1;
    if (sem_cores >= 0) {
        sem_leaves = semaphore(system("--cpus")+10);
        sem_queue = semaphore(2);
    }
    exportto(Tasks, sem_leaves);''')
    text = replace_once(text, '''    int pid = system("pid");
    link l(pid) = "ssi:fork";''', '''    // On Windows a started task stays queued until pollTask or waitTasks.
    if (sem_cores < 0) {
        return();
    }
    int pid = system("pid");
    link l(pid) = "ssi:fork";''')
    text = replace_once(text, '''    write(tasks[t.index].links[2], 0);
    write(tasks[t.index].links[2], tasks[t.index].id);''', '''    if (sem_cores >= 0) {
        write(tasks[t.index].links[2], 0);
        write(tasks[t.index].links[2], tasks[t.index].id);
    }''')
    text = replace_once(text, '''    /* sort the tasks */''', '''    if (sem_cores < 0) {
        // Preserve task order and reuse finished results on repeated waits.
        int done = 0;
        list ready;
        for (i = 1; i <= nargs; i++) {
            if (tasks[T[i].index].state == "completed") {
                done++;
            }
        }
        for (i = 1; i <= nargs && done < N; i++) {
            if (timeout > 0 && rtimer-starting_time >= timeout) {
                break;
            }
            if (tasks[T[i].index].state == "started") {
                done = done + pollTask(T[i]);
            }
        }
        for (i = 1; i <= nargs; i++) {
            if (tasks[T[i].index].state == "completed") {
                ready[size(ready)+1] = i;
            }
        }
        system("--ticks-per-sec", oldtimerresolution);
        return(ready);
    }

    /* sort the tasks */''')
    return replace_once(text, '''    // tasks[t.index].state == "started"
    write(tasks[t.index].links[2], 2);''', '''    // tasks[t.index].state == "started"
    if (sem_cores < 0) {
        // Use the same command and argument expansion as startTasks_grandchild.
        int index = t.index;
        def result;
        execute("result = "+tasks[index].command+"("
            +argsToString("tasks[index].arguments", size(tasks[index].arguments))
            +");");
        tasks[index].result = result;
        tasks[index].id = 0;
        tasks[index].state = "completed";
        return(1);
    }
    write(tasks[t.index].links[2], 2);''')


def patch_modular(text):
    for expr in ('max(1, system("semaphore", "get_value",\n                    sem_cores)+1)',
                 'max(1, system("semaphore", "get_value", sem_cores)+1)'):
        text = replace_once(text, expr, 'getcores()')
    return text


def apply(source, dest):
    files = {}
    for name, patch in [('resources.lib', patch_resources), ('tasks.lib', patch_tasks),
                        ('modular.lib', patch_modular)]:
        data = (source / name).read_bytes()
        text = data.decode('latin-1').replace('\r\n', '\n')
        if MARKER not in text:
            text = MARKER + '\n' + patch(text)
        files[name] = text.encode('latin-1')
    dest.mkdir(exist_ok=True, parents=True)
    for name, data in files.items():
        path = dest / name
        if not path.exists() or path.read_bytes() != data:
            path.write_bytes(data)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, default=None)
    parser.add_argument('--dest', type=Path, help='Stage the modified .lib files in a separate directory')
    args = component_args(parser)
    base = args.runtime / 'share/singular/LIB'
    apply(base, args.dest or base)
