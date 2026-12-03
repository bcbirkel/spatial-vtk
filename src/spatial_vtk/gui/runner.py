"""Run one workbench job and record its log and exit code.

Usage (internal): ``python -m spatial_vtk.gui.runner <job_dir>``. The job
folder must contain ``job.json`` written by :class:`spatial_vtk.gui.jobs.JobStore`.
A job holds one or more ``svtk`` commands; they run in order and the job stops
at the first command that fails.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import shlex
import signal
import subprocess
import sys


def _update(job_path: Path, **changes) -> None:
    """Rewrite ``job.json`` atomically with ``changes`` applied."""

    job = json.loads(job_path.read_text(encoding="utf-8"))
    job.update(changes)
    tmp = job_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(job, indent=2), encoding="utf-8")
    tmp.replace(job_path)


def main(argv: list[str] | None = None) -> int:
    """Execute the job described in ``<job_dir>/job.json``."""

    args = sys.argv[1:] if argv is None else argv
    job_dir = Path(args[0])
    job_path = job_dir / "job.json"
    job = json.loads(job_path.read_text(encoding="utf-8"))
    commands = job.get("commands") or [job["argv"]]
    state = {"child": None, "stopped": None}

    def forward(signum, _frame):
        state["stopped"] = signum
        if state["child"] is not None:
            state["child"].send_signal(signum)

    signal.signal(signal.SIGTERM, forward)
    signal.signal(signal.SIGINT, forward)
    returncode = 0
    with (job_dir / "output.log").open("w", encoding="utf-8") as log:
        for index, command in enumerate(commands):
            if state["stopped"] is not None:
                returncode = -int(state["stopped"])
                break
            _update(job_path, current=index)
            log.write(("\n" if index else "") + "$ " + shlex.join(["svtk", *command]) + "\n")
            log.flush()
            child = subprocess.Popen(
                [sys.executable, "-m", "spatial_vtk.cli", *command],
                cwd=job["cwd"],
                stdout=log,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
            )
            state["child"] = child
            returncode = child.wait()
            state["child"] = None
            if returncode != 0:
                break
    _update(job_path, returncode=int(returncode), finished_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
