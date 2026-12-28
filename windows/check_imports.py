"""Load each native Sage extension from a Windows installation after importing sage.all.

Run on Windows with any ordinary Python 3.10+ interpreter. Example:
  python check_imports.py path/to/SageMath-win64 --output imports.json
Each batch runs with a fresh private user profile and clean PATH. Abnormal exits
are isolated by splitting the affected batch and retrying in child processes.
Only loading and file identity are tested, not the extension's mathematical APIs.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import importlib
import json
import os
import platform
from pathlib import Path
import subprocess
import sys
import time
import traceback


def child():
    config = json.loads(Path("targets.json").read_text(encoding="utf8"))
    root = Path(config["root"])
    with Path("events.jsonl").open("w", encoding="utf8") as f:
        def emit(**row):
            print(json.dumps(row, ensure_ascii=False), file=f, flush=True)
        try:
            import sage.all
            import sage.version
            if sys.platform != "win32" or not Path(sage.all.__file__).resolve().is_relative_to(root):
                raise ImportError("Unexpected platform or Sage installation")
            emit(step="ready", version=sage.version.version, python=platform.python_version(),
                 arch=platform.machine())
        except BaseException:
            emit(step="startup_failed", error=traceback.format_exc())
            return 2
        for name, file in config["items"]:
            emit(step="start", name=name)
            cached = name in sys.modules
            try:
                obj = importlib.import_module(name)
                if not (root / file).samefile(obj.__file__):
                    raise ImportError(f"Incorrect extension origin: {obj.__file__}")
            except BaseException as e:
                emit(step="failed", name=name, error=f"{type(e).__name__}: {e}", trace=traceback.format_exc())
            else:
                emit(step="passed", name=name, preloaded=cached)
        emit(step="complete")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path, default=Path("imports.json"))
    parser.add_argument("--jobs", type=int, default=2, choices=[1,2])
    parser.add_argument("--batch", type=int, default=64)
    parser.add_argument("--timeout", type=int, default=90)
    parser.add_argument("--only", nargs="+")
    options = parser.parse_args()
    root = options.root.resolve()
    launcher = root / "python.bat"
    if not launcher.is_file() or options.batch <= 0 or options.timeout <= 0:
        parser.error("Require a Windows Sage installation, positive timeout and batch size")
    out = options.output.resolve()
    parent = out.parent / (out.stem+"-logs")
    parent.mkdir(exist_ok=True, parents=True)
    pyds = {}
    for site in sorted(root.glob("lib/python*/site-packages")):
        for p in sorted((site/"sage").rglob("*.pyd")):
            mod = ".".join((*p.relative_to(site).parent.parts, p.name.split(".",1)[0]))
            if mod.endswith(".__init__"):
                mod = mod[:-9]
            if mod in pyds:
                raise ValueError("Ambiguous native module: " + mod)
            pyds[mod] = p.relative_to(root).as_posix()
    if options.only:
        pyds = {m: pyds[m] for m in options.only}
    if not pyds:
        raise ValueError("No Sage native extensions found")
    system = Path(os.environ["SystemRoot"])
    cmd = system / "System32/cmd.exe"

    def run(items, tag):
        wd = parent / tag
        wd.mkdir(parents=True, exist_ok=True)
        (wd/"targets.json").write_text(json.dumps(dict(root=str(root), items=items)), encoding="utf8")
        (wd/"events.jsonl").write_text("",encoding="utf8")
        env = {k:v for k,v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "WINDIR", "COMSPEC", "SYSTEMDRIVE", "PATHEXT", "PROCESSOR_ARCHITECTURE",
            "NUMBER_OF_PROCESSORS", "OS", "COMPUTERNAME", "USERNAME"}}
        env.update(PATH=os.pathsep.join(map(str,[system/"System32",system])),
                   PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTHONFAULTHANDLER="1",
                   PYTHONNOUSERSITE="1", PYTHONUNBUFFERED="1", MPLBACKEND="Agg",
                   OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
        for key, folder in [("USERPROFILE","home"),("HOME","home"),("APPDATA","home/AppData/Roaming"),
                            ("LOCALAPPDATA","home/AppData/Local"),("DOT_SAGE","sage"),
                            ("MPLCONFIGDIR","mpl"),("TEMP","temp"),("TMP","temp"),
                            ("IPYTHONDIR","ipython"),("MAXIMA_USERDIR","maxima"),("XDG_CACHE_HOME","cache")]:
            path=wd/folder
            path.mkdir(parents=True, exist_ok=True)
            env[key]=path.as_posix() if key=="MAXIMA_USERDIR" else str(path)
        start=time.perf_counter()
        timedout=False
        script=Path(__file__).resolve()
        with (wd/"console.log").open("wb") as log:
            proc=subprocess.Popen([cmd,"/d","/c","call",launcher,script,"--child"],cwd=wd,env=env,
                                  stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                proc.wait(timeout=options.timeout)
            except subprocess.TimeoutExpired:
                timedout=True
                subprocess.run([system/"System32/taskkill.exe","/T","/F","/PID",str(proc.pid)],
                               capture_output=True, timeout=10)
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=10)
        events=[]
        for line in (wd/"events.jsonl").read_text(encoding="utf8",errors="replace").splitlines():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                break
        batch=dict(id=tag,size=len(items),exit_code=proc.returncode,timeout=timedout,
                   seconds=round(time.perf_counter()-start,3))
        ready=next((e for e in events if e["step"]=="ready"),None)
        results={e["name"]:{k:v for k,v in e.items() if k not in ("name","trace")}
                 for e in events if e["step"] in ("passed","failed")}
        complete=bool(events and events[-1]["step"]=="complete" and proc.returncode==0 and not timedout)
        if ready:
            batch.update({k:v for k,v in ready.items() if k!="step"})
        print(tag, "checked",len(results),"of",len(items),"exit",proc.returncode,"failed",
              [m for m,v in results.items() if v["step"]=="failed"],flush=True)
        batches=[batch]
        if not complete:
            batch["abnormal"]=True
            batch["last_event"]=events[-1] if events else None
            batch["tail"]=(wd/"console.log").read_text(encoding="utf8",errors="replace")[-1500:]
            if len(items)>1 and ready:
                mid=len(items)//2
                results={}
                for extra, parts in [("a",items[:mid]),("b",items[mid:])]:
                    rows,tags=run(parts,tag+extra)
                    results.update(rows)
                    batches.extend(tags)
            else:
                results={m:dict(step="failed",error="Timeout" if timedout else f"Child abnormal exit in {tag}") for m,_ in items}
        return results,batches

    items=list(pyds.items())
    counts={}
    batches=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=options.jobs) as pool:
        futures=[pool.submit(run,items[i:i+options.batch],f"batch{i//options.batch+1:03d}")
                 for i in range(0,len(items),options.batch)]
        for f in concurrent.futures.as_completed(futures):
            results,meta=f.result()
            counts.update(results)
            batches.extend(meta)
            errors={m:row["error"] for m,row in counts.items() if row["step"]!="passed"}
            report=dict(total=len(pyds), passed=len(counts)-len(errors),failed=len(errors),
                        pending=len(pyds)-len(counts),abnormal_batches=sum(1 for b in batches if b.get("abnormal")),
                        errors=errors,batches=sorted(batches,key=lambda b:b["id"]),
                        modules=[dict(name=m,file=pyds[m],**counts[m]) for m in sorted(counts)])
            out.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print("Loaded", report["passed"], "of",len(pyds), "native Sage modules")
    for n,e in errors.items():
        print(n,e)
    return int(bool(errors or report["pending"] or report["abnormal_batches"]))


if __name__=="__main__":
    sys.exit(child() if sys.argv[1:]==["--child"] else main())
