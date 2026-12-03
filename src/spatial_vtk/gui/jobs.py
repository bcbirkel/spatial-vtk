"""Background jobs and SLURM scripts for the Spatial-VTK workbench.

Long steps (metric runs, QC inventories, waveform preprocessing) must not run
inside a Streamlit script run: Streamlit reruns the page on every click, and a
blocking call would freeze the browser. Each job therefore runs as its own
``svtk`` process through :mod:`spatial_vtk.gui.runner`, which records its log
and exit code under ``<workspace>/.svtk_gui/jobs/<job_id>/``. Because state
lives on disk, jobs survive page reloads and are visible from every page.

Nothing here imports Streamlit, so it is covered by ordinary tests.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import uuid
from typing import Mapping, Sequence

GUI_STATE_DIRNAME = ".svtk_gui"


@dataclass
class Job:
    """One background job: one ``svtk`` command, or several run in order.

    Parameters
    ----------
    job_id
        Unique identifier (also the job folder name).
    argv
        Arguments after the ``svtk`` program name (the first command).
    commands
        Every command of the job, in run order. A later command only starts
        when the one before it succeeded.
    task
        Key of the guided task that started the job, or ``""``.
    current
        Index of the command that is running or that ran last.
    label
        Short description shown in the GUI.
    cwd
        Working directory the command runs in.
    created_at
        ISO timestamp when the job was started.
    pid
        Runner process id, once started.
    returncode
        Exit code once finished; ``None`` while running.
    finished_at
        ISO timestamp when the command exited.
    """

    job_id: str
    argv: list[str]
    label: str
    cwd: str
    created_at: str
    pid: int | None = None
    returncode: int | None = None
    finished_at: str | None = None
    commands: list[list[str]] = field(default_factory=list)
    task: str = ""
    current: int = 0

    @property
    def status(self) -> str:
        """Return ``running``, ``succeeded``, ``failed`` or ``cancelled``."""

        if self.returncode is None:
            return "running" if _pid_alive(self.pid) else "lost"
        if self.returncode == 0:
            return "succeeded"
        if self.returncode in (-signal.SIGTERM, 128 + signal.SIGTERM, -signal.SIGINT):
            return "cancelled"
        return "failed"


class JobStore:
    """Start, list, read and cancel workbench jobs stored under a workspace.

    Parameters
    ----------
    workspace
        Project folder; job records live in ``<workspace>/.svtk_gui/jobs``.
    """

    def __init__(self, workspace: str | Path) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.root = self.workspace / GUI_STATE_DIRNAME / "jobs"
        self.root.mkdir(parents=True, exist_ok=True)

    def start(
        self,
        argv: Sequence[str] | None = None,
        *,
        commands: Sequence[Sequence[str]] | None = None,
        label: str = "",
        task: str = "",
        env: Mapping[str, str] | None = None,
    ) -> Job:
        """Start one or more ``svtk`` commands in the background.

        Pass ``argv`` for a single command or ``commands`` for several that
        run one after another and stop at the first failure.
        """

        chain = [[str(item) for item in command] for command in (commands or ([argv] if argv else []))]
        if not chain or not all(chain):
            raise ValueError("A job needs at least one non-empty command.")
        argv = chain[0]

        created = datetime.now(timezone.utc)
        job_id = created.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        job_dir = self.root / job_id
        job_dir.mkdir(parents=True)
        job = Job(job_id=job_id, argv=[str(item) for item in argv], label=label or " ".join(argv[:2]), cwd=str(self.workspace), created_at=created.isoformat(timespec="seconds"), commands=chain, task=task)
        self._write(job)
        run_env = dict(os.environ if env is None else env)
        run_env.setdefault("MPLBACKEND", "Agg")
        process = subprocess.Popen(
            [sys.executable, "-m", "spatial_vtk.gui.runner", str(job_dir)],
            cwd=str(self.workspace),
            env=run_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        job.pid = process.pid
        self._write(job)
        return job

    def get(self, job_id: str) -> Job:
        """Load one job record from disk."""

        payload = json.loads((self.root / job_id / "job.json").read_text(encoding="utf-8"))
        return Job(**payload)

    def list(self) -> list[Job]:
        """Return all jobs, newest first."""

        jobs = []
        for path in sorted(self.root.glob("*/job.json"), reverse=True):
            try:
                jobs.append(Job(**json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError, TypeError):
                continue
        return jobs

    def latest_for_task(self, task: str) -> Job | None:
        """Return the newest job started by one guided task, or ``None``."""

        return next((job for job in self.list() if job.task == task), None)

    def log(self, job_id: str, *, tail_lines: int | None = 200) -> str:
        """Return the combined stdout/stderr log of a job (optionally the tail)."""

        path = self.root / job_id / "output.log"
        if not path.exists():
            return ""
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        if tail_lines is not None:
            lines = lines[-tail_lines:]
        return "\n".join(lines)

    def cancel(self, job_id: str) -> bool:
        """Ask a running job to stop. Returns ``True`` if a signal was sent."""

        job = self.get(job_id)
        if job.returncode is not None or not _pid_alive(job.pid):
            return False
        try:
            os.killpg(int(job.pid), signal.SIGTERM)
        except (OSError, TypeError):
            return False
        return True

    def _write(self, job: Job) -> None:
        """Persist one job record atomically."""

        path = self.root / job.job_id / "job.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(job), indent=2), encoding="utf-8")
        tmp.replace(path)


def write_slurm_script(
    argv: Sequence[str],
    output_path: str | Path,
    *,
    job_name: str = "svtk",
    time: str = "04:00:00",
    partition: str | None = None,
    account: str | None = None,
    cpus: int = 1,
    mem: str = "8G",
    setup_lines: Sequence[str] = (),
    workdir: str | Path | None = None,
    commands: Sequence[Sequence[str]] | None = None,
) -> Path:
    """Write a SLURM batch script that runs one or more ``svtk`` commands.

    Parameters
    ----------
    argv
        Arguments after the ``svtk`` program name.
    commands
        Several commands to run in order instead of ``argv``; the script
        stops at the first one that fails.
    output_path
        Script path to write.
    job_name, time, partition, account, cpus, mem
        Standard ``#SBATCH`` settings; ``partition`` and ``account`` are
        omitted when empty.
    setup_lines
        Shell lines run before the command, for example ``module load`` or
        ``conda activate spatial-vtk``.
    workdir
        Directory to ``cd`` into before running; defaults to the script's
        folder.

    Returns
    -------
    pathlib.Path
        Path of the written script.
    """

    path = Path(output_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    directives = [
        f"#SBATCH --job-name={_slurm_token(job_name)}",
        f"#SBATCH --time={_slurm_token(time)}",
        f"#SBATCH --cpus-per-task={int(cpus)}",
        f"#SBATCH --mem={_slurm_token(mem)}",
        f"#SBATCH --output={_slurm_token(job_name)}-%j.out",
    ]
    if partition:
        directives.append(f"#SBATCH --partition={_slurm_token(partition)}")
    if account:
        directives.append(f"#SBATCH --account={_slurm_token(account)}")
    run_dir = Path(workdir).expanduser() if workdir else path.parent.resolve()
    body = [
        "#!/bin/bash",
        *directives,
        "",
        "set -euo pipefail",
        *[str(line) for line in setup_lines if str(line).strip()],
        f"cd {shlex.quote(str(run_dir))}",
        "export MPLBACKEND=Agg",
        *[shlex.join(["svtk", *[str(item) for item in command]]) for command in (commands or [argv])],
        "",
    ]
    path.write_text("\n".join(body), encoding="utf-8")
    path.chmod(0o755)
    return path


def _slurm_token(value: object) -> str:
    """Reject characters that would break an ``#SBATCH`` line."""

    text = str(value).strip()
    if not text or any(char.isspace() or char in "'\"`$;&|<>" for char in text):
        raise ValueError(f"Invalid SLURM setting: {value!r}")
    return text


def _pid_alive(pid: int | None) -> bool:
    """Return whether a process id is still running."""

    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A finished child that has not been reaped is a zombie: treat as not alive.
    try:
        stat = Path(f"/proc/{int(pid)}/stat").read_text()
        return stat.split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


__all__ = ["GUI_STATE_DIRNAME", "Job", "JobStore", "write_slurm_script"]
