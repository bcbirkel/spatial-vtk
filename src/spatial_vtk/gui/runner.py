"""Run one workbench job and record its log and exit code.

Usage (internal): ``python -m spatial_vtk.gui.runner <job_dir>``. The job
folder must contain ``job.json`` written by :class:`spatial_vtk.gui.jobs.JobStore`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import signal
import subprocess
import sys


def main(argv: list[str] | None = None) -> int:
    """Execute the job described in ``<job_dir>/job.json``."""

    args = sys.argv[1:] if argv is None else argv
    job_dir = Path(args[0])
    job_path = job_dir / "job.json"
    job = json.loads(job_path.read_text(encoding="utf-8"))
    command = [sys.executable, "-m", "spatial_vtk.cli", *job["argv"]]
    with (job_dir / "output.log").open("w", encoding="utf-8") as log:
        log.write("$ svtk " + " ".join(job["argv"]) + "\n")
        log.flush()
        child = subprocess.Popen(command, cwd=job["cwd"], stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)

        def forward(signum, _frame):
            child.send_signal(signum)

        signal.signal(signal.SIGTERM, forward)
        signal.signal(signal.SIGINT, forward)
        returncode = child.wait()
    job = json.loads(job_path.read_text(encoding="utf-8"))
    job["returncode"] = int(returncode)
    job["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tmp = job_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(job, indent=2), encoding="utf-8")
    tmp.replace(job_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
