"""CI only (r3): run a command as a Basic User and wait for it (the Windows shards' test step).

Production runs the suite as a managed account that is no administrator, and its Windows refuses a path through a
junction an ordinary account made (Redirection Guard, WinError 448). The runner's account is an administrator, and
a junction it makes is trusted. `runas /trustlevel:0x20000` starts a process with the same user but the
Administrators group deny-only: what it may do is what an ordinary account may, and a junction it makes is refused
(the job's probe shows both). runas neither waits nor passes output back, so this script hands the child its
environment, working folder and command in a file, starts it, streams its output files and returns its exit status.

    python as_basic_user.py --stdout FILE [--stderr FILE] [--timeout MINUTES] -- COMMAND [ARG ...]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def child(job_file: str) -> int:
    """The Basic User side: run the command with the job's environment and folder, record its exit status."""
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    status = 1
    try:
        with open(job["stdout"], "wb") as out, open(job["stderr"], "wb") as err:
            status = subprocess.run(job["argv"], cwd=job["cwd"], env=job["env"], stdout=out,
                                    stderr=err if job["stderr"] != job["stdout"] else subprocess.STDOUT).returncode
    except Exception as exc:   # noqa: BLE001  (the parent reads the status file only)
        Path(job["stderr"]).write_text(f"as_basic_user: {exc!r}\n", encoding="utf-8")
    finally:
        Path(job["status"]).write_text(str(status), encoding="ascii")
    return status


def main(argv: list[str]) -> int:
    if argv[:1] == ["--child"]:
        return child(argv[1])
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--stdout", required=True)
    parser.add_argument("--stderr")
    parser.add_argument("--timeout", type=float, default=60.0, help="minutes")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("no command")
    work = Path(tempfile.mkdtemp(prefix="as-basic-user-", dir=os.environ.get("RUNNER_TEMP")))
    stdout = str(Path(args.stdout).resolve())
    stderr = str(Path(args.stderr).resolve()) if args.stderr else stdout
    job = {"argv": command, "cwd": os.getcwd(), "env": dict(os.environ), "stdout": stdout, "stderr": stderr,
           "status": str(work / "status")}
    # The child may write only where its user may: this account's administrator rights are deny-only there, so
    # its folders get an explicit grant, and its output files are made by the child itself (none left from before).
    user = f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"
    for folder in {work, Path(stdout).parent, Path(stderr).parent}:
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.run(["icacls", str(folder), "/grant", f"{user}:(OI)(CI)M", "/Q"], check=True, capture_output=True)
    for name in {stdout, stderr}:
        Path(name).unlink(missing_ok=True)
    (work / "job.json").write_text(json.dumps(job), encoding="utf-8")
    launcher = work / "run.cmd"
    launcher.write_text(f'@"{sys.executable}" "{Path(__file__).resolve()}" --child "{work / "job.json"}"\r\n',
                        encoding="mbcs")
    started = subprocess.run(["runas", "/trustlevel:0x20000", str(launcher)], capture_output=True, text=True)
    if started.returncode:
        print(f"runas failed ({started.returncode}): {started.stdout}{started.stderr}", file=sys.stderr)
        return 1
    deadline = time.monotonic() + args.timeout * 60
    shown = 0
    status_file = Path(job["status"])
    while True:
        done = status_file.is_file()
        if args.stderr is None:   # one merged output: shown here as it grows
            try:
                with open(stdout, "rb") as stream:
                    stream.seek(shown)
                    chunk = stream.read()
                shown += len(chunk)
                sys.stdout.write(chunk.decode("cp1252", errors="replace"))
                sys.stdout.flush()
            except OSError:
                pass
        if done:
            break
        if time.monotonic() > deadline:
            print(f"as_basic_user: no exit status after {args.timeout:g} minutes", file=sys.stderr)
            return 1
        time.sleep(2)
    if args.stderr and Path(stderr).is_file():
        sys.stderr.write(Path(stderr).read_bytes().decode("cp1252", errors="replace"))
    return int(status_file.read_text(encoding="ascii").strip() or 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
