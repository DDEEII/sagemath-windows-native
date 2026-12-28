"""Report decisions and copy only bounded failure diagnostics for Actions."""
import argparse
import json
import os
from pathlib import Path
import re


def annotation(level, message):
    value = str(message)[:1500].replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::{level}::{value}")


def summarize(root):
    reports, work = root / "reports", root / "work"
    lines = ["## Windows checks", ""]
    for name in ("extensions", "dependencies", "installed", "resolved", "tests/summary"):
        file = reports / (name + ".json")
        if not file.exists():
            continue
        data = json.loads(file.read_bytes())
        lines += [f"* {name} — {data['status']}"]
        if "summary" in data:
            lines.append("  " + ", ".join(f"{k}={v}" for k, v in data["summary"].items() if type(v) is int))
        for reason in data.get("blockers", [])[:20]:
            annotation("error", reason)
        for reason in data.get("warnings", [])[:5]:
            annotation("warning", reason)
        for stage in data.get("stages", []):
            lines.append(f"  * {stage['name']} — {stage['status']}")
            if stage["status"] != "passed":
                annotation("error", stage.get("error", stage["name"]))
    file = work / "full-build.json"
    if file.exists():
        build = json.loads(file.read_bytes())
        lines.append(f"* Built {build['built']} / {build['total']} Sage extensions, {build['failed']} failed")
        for row in [m for m in build["modules"] if m["status"] == "failed"][:30]:
            name = row["name"]
            annotation("error", f"Compilation failed for {name}")
            if re.fullmatch(r"sage(?:\.[A-Za-z0-9_]+)+", name):
                log = work / "fullcc/logs" / (name + ".log")
                if log.is_file() and not log.is_symlink() and log.resolve().is_relative_to(work.resolve()):
                    dest = reports / "failures" / log.name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(log.read_bytes()[-65536:])
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    message = summarize(parser.parse_args().root.resolve())
    print(message)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as file:
            file.write(message)
