"""Streamlit entry point for the guided Spatial-VTK workbench (``svtk gui``).

The workbench is a walk-through, not a command launcher. A project is one
config file; once it is open, every step page lists its tasks in order, in
plain language, and for each task shows

* what it does and why,
* the files it reads and the files it creates, as full paths with a found /
  missing mark, and
* one Run button.

Each task runs the matching ``svtk`` command as a background job with the
project's ``--config`` and ``--run-scenario``, so results are identical to the
command line. The catalog of steps and tasks lives in
:mod:`spatial_vtk.gui.guide`; this file only draws it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
from typing import Any

import pandas as pd
import streamlit as st

from spatial_vtk.gui import files as gui_files
from spatial_vtk.gui import guide
from spatial_vtk.gui import project as gui_project
from spatial_vtk.gui.forms import FieldSpec, build_argv, command_tree, fields_for_parser, format_command
from spatial_vtk.gui.jobs import JobStore, write_slurm_script

STATE_STYLE = {
    "done": ("Done", ":material/check_circle:", "green"),
    "running": ("Running", ":material/progress_activity:", "blue"),
    "failed": ("Failed", ":material/error:", "red"),
    "ready": ("Ready to run", ":material/play_circle:", "orange"),
    "blocked": ("Waiting on an earlier task", ":material/lock:", "gray"),
}
JOB_ICONS = {"running": "⏳", "succeeded": "✅", "failed": "❌", "cancelled": "⏹️", "lost": "❔"}
PAGES: dict[str, Any] = {}


# --------------------------------------------------------------------------- session state


def _apply_pending() -> None:
    """Apply values chosen in a dialog before any widget is drawn."""

    for key, value in st.session_state.pop("_pending", {}).items():
        st.session_state[key] = value


def _set_later(key: str, value: Any) -> None:
    """Set a widget value on the next run (widgets cannot be changed in place)."""

    st.session_state.setdefault("_pending", {})[key] = value


def _config_path() -> str:
    """Return the open project's config path ('' when no project is open)."""

    if "config_path" not in st.session_state:
        st.session_state["config_path"] = os.environ.get("SVTK_GUI_CONFIG", "")
        st.session_state["run_scenario"] = os.environ.get("SVTK_GUI_RUN_SCENARIO", "")
    return st.session_state["config_path"]


def _scenario() -> str:
    """Return the selected run scenario ('' for none)."""

    _config_path()
    return st.session_state.get("run_scenario", "")


def _open_project(path: str | Path, scenario: str = "") -> None:
    """Make ``path`` the open project."""

    st.session_state["config_path"] = str(Path(path).expanduser().resolve())
    st.session_state["run_scenario"] = scenario


@st.cache_resource(show_spinner=False)
def _load_cfg(path: str, scenario: str, mtime: float) -> Any:
    """Load a config once per file version."""

    return gui_project.load_project(path, scenario or None)


def _project() -> tuple[Any | None, str]:
    """Return ``(config, error)`` for the open project."""

    path = _config_path()
    if not path:
        return None, ""
    try:
        return _load_cfg(path, _scenario(), Path(path).stat().st_mtime), ""
    except Exception as exc:
        return None, f"Could not open {path}: {exc}"


def _workspace(cfg: Any | None) -> Path:
    """Return the folder where job logs are kept."""

    override = os.environ.get("SVTK_GUI_WORKSPACE")
    if override:
        return Path(override)
    if cfg is not None:
        return Path(cfg.root_dir)
    return Path.home()


def _jobs(cfg: Any | None) -> JobStore:
    """Return the job store for the open project."""

    return JobStore(_workspace(cfg))


def _latest_jobs(store: JobStore) -> dict[str, Any]:
    """Map each task key to the newest job that included it."""

    latest: dict[str, Any] = {}
    for job in store.list():
        for key in str(job.task).split(","):
            if key and key not in latest:
                latest[key] = job
    return latest


@st.cache_resource(show_spinner=False)
def _parser_index() -> dict[tuple[str, ...], list[FieldSpec]]:
    """Build (once per server) the field list of every ``svtk`` command."""

    from spatial_vtk.cli import build_parser

    return {path: fields_for_parser(sub) for path, sub in command_tree(build_parser()).items()}


@st.cache_resource(show_spinner=False)
def _dashboard_processes() -> dict[str, Any]:
    """Dashboards started from the workbench, shared by all sessions."""

    return {}


# --------------------------------------------------------------------------- file browser


@st.dialog("Choose a file", width="large")
def _browse_dialog(target_key: str, start: str, suffixes: tuple[str, ...] | None, pick: str, title: str) -> None:
    """Folder-by-folder browser that always shows full paths."""

    st.markdown(f"**{title}**")
    chosen = _browser_panel(f"browse.{target_key}", start, suffixes, pick=pick, height=380)
    if chosen is not None:
        _set_later(target_key, str(chosen))
        st.rerun()


def _browser_panel(state_key: str, start: str | Path, suffixes: tuple[str, ...] | None, *, pick: str = "file", height: int = 380) -> Path | None:
    """Draw the browser and return the path the person picked, if any."""

    folder = Path(st.session_state.setdefault(state_key, str(gui_files.start_folder(start))))
    if not folder.is_dir():
        folder = gui_files.start_folder(folder)
        st.session_state[state_key] = str(folder)
    top = st.columns([1, 6])
    if top[0].button("Up", icon=":material/arrow_upward:", key=f"{state_key}.up", disabled=folder.parent == folder, width="stretch"):
        st.session_state[state_key] = str(folder.parent)
        st.rerun(scope="fragment")
    typed = top[1].text_input("Folder", value=str(folder), key=f"{state_key}.typed.{folder}", label_visibility="collapsed", help="Type or paste a folder path and press Enter.")
    if typed and typed != str(folder):
        target = Path(typed).expanduser()
        if target.is_file() and pick == "file":
            return target.resolve()
        if target.is_dir():
            st.session_state[state_key] = str(target.resolve())
            st.rerun(scope="fragment")
        st.error("That folder does not exist.")
    folders, entries, truncated = gui_files.list_directory(folder, suffixes=suffixes)
    search = st.text_input("Filter", key=f"{state_key}.filter", placeholder="Type part of a name to filter this folder", label_visibility="collapsed")
    if search:
        folders = [item for item in folders if search.lower() in item.name.lower()]
        entries = [item for item in entries if search.lower() in item.name.lower()]
    picked: Path | None = None
    with st.container(height=height):
        if not folders and not entries:
            st.caption("Nothing to show in this folder" + (f" (looking for {', '.join(suffixes)})." if suffixes else "."))
        for item in folders:
            if st.button(item.name, icon=":material/folder:", key=f"{state_key}.d.{item.path}", width="stretch"):
                st.session_state[state_key] = str(item.path)
                st.rerun(scope="fragment")
        for item in entries if pick == "file" else []:
            row = st.columns([5, 3])
            if row[0].button(item.name, icon=":material/description:", key=f"{state_key}.f.{item.path}", width="stretch", type="tertiary"):
                picked = item.path
            row[1].caption(item.detail)
    if truncated:
        st.caption("This folder has more files than are listed. Use the filter box.")
    st.caption(f"Full path: `{folder}`")
    if pick == "folder" and st.button("Use this folder", type="primary", key=f"{state_key}.usefolder"):
        return folder
    return picked


def _path_field(label: str, key: str, *, default: str = "", help_text: str | None = None, suffixes: tuple[str, ...] | None = None, pick: str = "file", start: str | Path | None = None, placeholder: str = "") -> str:
    """Text box for a full path with a Browse button next to it."""

    if key not in st.session_state:
        st.session_state[key] = default
    columns = st.columns([6, 1], vertical_alignment="bottom")
    value = columns[0].text_input(label, key=key, help=help_text, placeholder=placeholder)
    if columns[1].button("Browse", key=f"{key}.browse", icon=":material/folder_open:", width="stretch"):
        st.session_state.pop(f"browse.{key}", None)
        _browse_dialog(key, str(value or start or Path.home()), suffixes, pick, label)
    return str(value or "").strip()


# --------------------------------------------------------------------------- small display helpers


def _file_lines(items: list[guide.ResolvedFile], *, creating: bool = False) -> None:
    """List files with a found/missing mark and the full path."""

    if not items:
        st.caption("Nothing." if not creating else "This task only writes a log.")
        return
    for item in items:
        if item.exists:
            icon = ":green[:material/check_circle:]"
            state = f"updated {gui_files.format_time(item.modified)}" if item.modified else "found"
        elif creating:
            icon, state = ":gray[:material/radio_button_unchecked:]", "not created yet"
        elif item.optional:
            icon, state = ":gray[:material/remove_circle_outline:]", "not provided (optional)"
        else:
            icon, state = ":red[:material/cancel:]", "missing"
        kind = " (file pattern)" if item.is_pattern else ""
        st.markdown(f"{icon} **{item.label}**{kind} · {state}  \n`{item.display}`")
        if item.note and not creating:
            st.caption(item.note)


def _figures_from_log(log: str) -> list[Path]:
    """Return the image files a job reported writing, in log order."""

    found: list[Path] = []
    for line in log.splitlines():
        token = line.strip().rsplit(": ", 1)[-1].strip()
        if not token.lower().endswith(gui_files.IMAGE_SUFFIXES):
            continue
        path = Path(token).expanduser()
        if path.is_file() and path not in found:
            found.append(path)
    return found


def _show_figures(paths: list[Path], labels: dict[Path, str] | None = None) -> None:
    """Show figures full width, each captioned with its full path."""

    for path in paths:
        label = (labels or {}).get(path)
        st.image(str(path), caption=f"{label}: {path}" if label else str(path))


def _preview_file(path: Path) -> None:
    """Show a table, image or text file."""

    suffix = path.suffix.lower()
    try:
        if path.is_dir():
            folders, entries, _ = gui_files.list_directory(path)
            st.caption(f"Folder with {len(folders)} sub-folder(s) and {len(entries)} file(s).")
        elif suffix in gui_files.TABLE_SUFFIXES:
            frame = pd.read_parquet(path) if suffix in {".parquet", ".pq"} else pd.read_csv(path, nrows=2000)
            st.caption(f"{len(frame):,} rows{' (first 2,000)' if suffix == '.csv' and len(frame) == 2000 else ''} × {len(frame.columns)} columns · `{path}`")
            st.dataframe(frame.head(500), width="stretch", height=260)
        elif suffix in gui_files.IMAGE_SUFFIXES:
            st.image(str(path), caption=str(path))
        elif suffix in {".json", ".geojson"}:
            st.json(json.loads(path.read_text(encoding="utf-8")), expanded=False)
        elif suffix in {".yaml", ".yml", ".txt", ".log", ".slurm", ".sbatch", ".sh"}:
            st.code(path.read_text(encoding="utf-8", errors="replace")[:20000])
        else:
            st.caption(f"No preview for {suffix or 'this'} files. `{path}`")
    except Exception as exc:
        st.warning(f"Could not preview {path.name}: {exc}")


def _need_project() -> Any | None:
    """Return the open project, or explain how to open one."""

    cfg, error = _project()
    if cfg is None:
        st.warning(error or "No project is open yet. A project tells the workbench where your data is.")
        st.page_link(PAGES["setup"], label="Go to Project setup", icon=":material/arrow_forward:")
    return cfg


def _free_port(preferred: int) -> int:
    """Return ``preferred`` if it is free, otherwise the next free port."""

    for port in range(preferred, preferred + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if probe.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return preferred


# --------------------------------------------------------------------------- generic option widgets


def _field_widget(spec: FieldSpec, key: str, cfg: Any, *, label: str | None = None, help_text: str | None = None, choices: list[str] | None = None, empty_hint: str = "") -> Any:
    """Draw the widget for one command option.

    When ``choices`` is given the option is a dropdown of those values (an
    empty list draws a disabled dropdown that says why). Free text is used
    only for options that have no set of valid values, such as a title.
    """

    label = label or spec.label
    help_text = help_text or spec.help or None
    default = spec.default
    many = spec.kind in ("list", "repeat")
    if choices is None and spec.dest == "bounds":
        choices = guide.project_choices("bounds", cfg)
    if choices is None and spec.kind != "bool" and not spec.choices:
        choices = guide.command_option_choices(spec.dest, cfg)
    if choices is not None:
        if not choices:
            st.selectbox(label, [empty_hint or "No options available yet"], key=f"{key}.empty", help=help_text, disabled=True)
            return [] if many else None
        if many:
            return st.multiselect(label, choices, key=key, help=help_text, placeholder="All")
        options = ["", *[item for item in choices if item != ""]]
        index = options.index(str(default)) if default is not None and str(default) in options else 0
        return st.selectbox(label, options, index=index, key=key, help=help_text, format_func=lambda value: value or "(not set)")
    if spec.kind == "bool":
        return st.checkbox(label, value=bool(default), key=key, help=help_text)
    if spec.kind == "choice":
        options = ["", *spec.choices]
        index = options.index(str(default)) if default is not None and str(default) in options else 0
        return st.selectbox(label, options, index=index, key=key, help=help_text, format_func=lambda value: value or "(default)")
    if spec.kind in ("int", "float"):
        text = st.text_input(label, value="" if default is None else str(default), key=key, help=help_text)
        if not text.strip():
            return None
        try:
            return (int if spec.kind == "int" else float)(text.strip())
        except ValueError:
            st.error(f"{label} must be a number.")
            return None
    if many:
        text = st.text_input(label, value="", key=key, help=((help_text or "") + " Separate several values with commas.").strip())
        return [part.strip() for part in text.split(",") if part.strip()]
    if spec.kind == "path":
        return _path_field(label, key, default="" if default is None else str(default), help_text=help_text, start=getattr(cfg, "root_dir", None))
    return st.text_input(label, value="" if default is None else str(default), key=key, help=help_text)


def _option_widget(option: guide.Option, key: str, cfg: Any) -> Any:
    """Draw the widget for one curated task option."""

    help_text = option.help or None
    if option.kind == "bool":
        return st.checkbox(option.label, value=bool(option.default), key=key, help=help_text)
    if option.kind in ("choice", "multi"):
        choices = guide.option_choices(option, cfg)
        if option.kind == "multi":
            return st.multiselect(option.label, choices, default=list(option.default or ()), key=key, help=help_text)
        if option.choices_from not in guide.REQUIRED_CHOICES and "" not in choices:
            choices = ["", *choices]
        if not choices:
            return st.text_input(option.label, value=str(option.default or ""), key=key, help=help_text)
        index = choices.index(str(option.default)) if option.default is not None and str(option.default) in choices else 0
        return st.selectbox(option.label, choices, index=index, key=key, help=help_text, format_func=lambda value: value or "(use my config)")
    if option.kind == "int":
        return int(st.number_input(option.label, value=int(option.default or 0), min_value=0, step=1, key=key, help=help_text))
    if option.kind == "float":
        return float(st.number_input(option.label, value=float(option.default or 0.0), key=key, help=help_text))
    return st.text_input(option.label, value=str(option.default or ""), key=key, help=help_text)


# --------------------------------------------------------------------------- task cards


def _advanced_extra_args(task: guide.Task, cfg: Any, key: str) -> list[str]:
    """Draw every remaining option of a task's first command; return extra args."""

    command = task.commands[0]
    used = {"config", "run_scenario"} | {option.flag.lstrip("-").replace("-", "_") for option in task.options}
    fixed = {item.lstrip("-").replace("-", "_") for item in command.args if item.startswith("--")} | {flag.lstrip("-").replace("-", "_") for flag, _ in command.file_args}
    fields = [spec for spec in _parser_index().get(command.path, []) if spec.dest not in used | fixed and spec.option]
    st.caption("These are all the other settings of this command. Leave them empty to use your config.")
    values = {}
    columns = st.columns(2)
    for index, spec in enumerate(fields):
        with columns[index % 2]:
            values[spec.dest] = _field_widget(spec, f"{key}.adv.{spec.dest}", cfg)
    try:
        return build_argv((), fields, values)
    except ValueError:
        return []


def _slurm_form(commands: list[list[str]], cfg: Any, key: str, label: str) -> None:
    """Collect cluster settings and write a batch script for a task."""

    slurm = ((cfg.section("compute") or {}).get("slurm") or {}) if cfg is not None else {}
    setup_default = "\n".join(str(line) for line in (slurm.get("environment_setup") or ["conda activate spatial-vtk"]))
    name = st.text_input("Job name", value=f"svtk-{label}"[:40], key=f"{key}.sl.name")
    cols = st.columns(3)
    time_limit = cols[0].text_input("Time limit", value=str(slurm.get("walltime") or "04:00:00"), key=f"{key}.sl.time")
    mem = cols[1].text_input("Memory", value=str(slurm.get("memory") or "8G"), key=f"{key}.sl.mem")
    cpus = cols[2].number_input("CPUs", min_value=1, value=int(slurm.get("cpus_per_task") or 1), key=f"{key}.sl.cpus")
    cols = st.columns(2)
    partition = cols[0].text_input("Partition (optional)", value=str(slurm.get("partition") or ""), key=f"{key}.sl.part")
    account = cols[1].text_input("Account (optional)", value=str(slurm.get("account") or ""), key=f"{key}.sl.acct")
    setup = st.text_area("Lines to run first", value=setup_default, key=f"{key}.sl.setup", help="For example: module load, conda activate.")
    out = st.text_input("Save the script as", value=str(_workspace(cfg) / "slurm" / f"{name}.sbatch"), key=f"{key}.sl.out")
    if st.button("Write script", key=f"{key}.sl.write"):
        try:
            path = write_slurm_script(commands[0], out, commands=commands, job_name=name, time=time_limit, mem=mem, cpus=int(cpus), partition=partition or None, account=account or None, setup_lines=setup.splitlines(), workdir=_workspace(cfg))
        except ValueError as exc:
            st.error(str(exc))
            return
        st.success(f"Wrote `{path}`. Submit it with: `sbatch {path}`")


def _task_card(task: guide.Task, number: int, cfg: Any, store: JobStore, latest: dict[str, Any]) -> None:
    """Draw one task: explanation, files, options, Run button, log, results."""

    job = latest.get(task.key)
    status = guide.task_status(task, cfg, job)
    label, icon, color = STATE_STYLE[status.state]
    key = f"task.{task.key}"
    with st.container(border=True):
        head = st.columns([5, 2], vertical_alignment="center")
        head[0].markdown(f"#### {number}. {task.title}" + ("  :gray[· optional]" if task.optional else ""))
        with head[1]:
            st.badge(label, icon=icon, color=color)
        st.write(task.what)
        if status.state not in ("done", "ready", "running") or "changed" in status.message:
            st.caption(status.message)
        reads_col, creates_col = st.columns(2)
        with reads_col:
            st.markdown("**Reads**")
            _file_lines(guide.resolve_files(task.reads, cfg))
        creates = guide.resolve_files(task.creates, cfg)
        with creates_col:
            st.markdown("**Creates**")
            _file_lines(creates, creating=True)
        values: dict[str, Any] = {}
        if task.options:
            option_cols = st.columns(min(len(task.options), 2))
            for index, option in enumerate(task.options):
                with option_cols[index % len(option_cols)]:
                    values[option.key] = _option_widget(option, f"{key}.opt.{option.key}", cfg)
        advanced = st.toggle("Advanced settings", key=f"{key}.advanced", help="Every other setting of this command, the exact command line, and a cluster script.")
        extra_args: list[str] = []
        if advanced:
            extra_args = _advanced_extra_args(task, cfg, key)
        commands = guide.build_task_commands(task, config_path=_config_path(), run_scenario=_scenario() or None, cfg=cfg, values=values, extra_args=extra_args)
        if advanced:
            st.markdown("**This task runs**")
            st.code("\n".join(format_command(argv) for argv in commands), language="bash")
            with st.expander("Write a cluster (SLURM) script instead of running here"):
                _slurm_form(commands, cfg, key, task.key.replace("_", "-"))
        buttons = st.columns([2, 2, 4])
        if status.state == "running":
            if buttons[0].button("Stop", key=f"{key}.stop", icon=":material/stop_circle:", width="stretch"):
                store.cancel(job.job_id)
                st.rerun()
        else:
            blocked = status.state == "blocked" and not advanced
            run_label = "Run again" if status.state == "done" else "Try again" if status.state == "failed" else "Run"
            if buttons[0].button(run_label, key=f"{key}.run", type="secondary" if status.state == "done" else "primary", icon=":material/play_arrow:", disabled=blocked, width="stretch"):
                store.start(commands=commands, label=task.title, task=task.key)
                st.rerun()
            if status.state == "blocked":
                buttons[2].caption("Run the earlier task(s) first" + (", or turn on Advanced settings to run anyway." if not advanced else "."))
            elif task.slow and status.state != "done":
                buttons[2].caption("This can take a while on a large dataset. You can keep using the workbench while it runs.")
        if job is not None:
            with st.expander(f"Log of the last run · {job.status}", expanded=status.state in ("running", "failed")):
                st.code(store.log(job.job_id, tail_lines=60) or "(no output yet)", language="text")
        existing = [item for item in creates if item.exists and item.path is not None]
        labels = {item.path: item.label for item in existing if item.path.suffix.lower() in gui_files.IMAGE_SUFFIXES}
        figures = list(labels)
        if job is not None and job.status == "succeeded" and str(job.task) == task.key:
            figures += [path for path in _figures_from_log(store.log(job.job_id, tail_lines=None)) if path not in figures]
        _show_figures(figures, labels)
        tables = [item for item in existing if item.path.suffix.lower() not in gui_files.IMAGE_SUFFIXES]
        if tables and st.toggle("Show results", key=f"{key}.results"):
            choice = st.selectbox("Result", tables, format_func=lambda item: item.label, key=f"{key}.result_pick", label_visibility="collapsed")
            _preview_file(choice.path)


def _auto_refresh(body, running: bool) -> None:
    """Run ``body`` as a fragment that refreshes while jobs are running."""

    def wrapped() -> None:
        still_running = body()
        if st.session_state.get("_was_running") and not still_running:
            st.session_state["_was_running"] = False
            st.rerun()
        st.session_state["_was_running"] = bool(still_running)

    st.fragment(wrapped, run_every=2 if running else None)()


def make_step_page(step: guide.Step):
    """Create the page function for one guided step."""

    def page() -> None:
        st.title(f"Step {step.number} · {step.title}")
        cfg = _need_project()
        if cfg is None:
            return
        st.markdown(step.intro)
        store = _jobs(cfg)

        def body() -> bool:
            latest = _latest_jobs(store)
            done, total = guide.step_progress(step, cfg, latest)
            statuses = {task.key: guide.task_status(task, cfg, latest.get(task.key)) for task in step.tasks}
            running = any(status.state == "running" for status in statuses.values())
            top = st.columns([5, 3], vertical_alignment="center")
            top[0].progress(done / total if total else 1.0, text=f"{done} of {total} required tasks done")
            remaining = [task for task in step.tasks if not task.optional and statuses[task.key].state != "done"]
            first_blocked = bool(remaining) and statuses[remaining[0].key].state == "blocked"
            if top[1].button(
                "Run all remaining tasks",
                key=f"step.{step.key}.runall",
                icon=":material/fast_forward:",
                disabled=running or not remaining or first_blocked,
                help="Runs every required task of this step that is not done yet, in order, and stops if one fails.",
                width="stretch",
            ):
                commands = [argv for task in remaining for argv in guide.build_task_commands(task, config_path=_config_path(), run_scenario=_scenario() or None, cfg=cfg)]
                store.start(commands=commands, label=f"Step {step.number}: {step.title}", task=",".join(task.key for task in remaining))
                st.rerun()
            if first_blocked:
                st.info(f"This step needs results from an earlier step. {statuses[remaining[0].key].message}")
            for number, task in enumerate(step.tasks, start=1):
                _task_card(task, number, cfg, store, latest)
            if total and done == total:
                following = next((item for item in guide.STEPS if item.number == step.number + 1), None)
                st.success("This step is complete.")
                st.page_link(PAGES[following.key] if following else PAGES["figures"], label=f"Continue to step {following.number}: {following.title}" if following else "Continue to step 6: Maps and figures", icon=":material/arrow_forward:")
            return running

        latest_now = _latest_jobs(store)
        _auto_refresh(body, any(guide.task_status(task, cfg, latest_now.get(task.key)).state == "running" for task in step.tasks))

    page.__name__ = f"page_{step.key}"
    return page


# --------------------------------------------------------------------------- project setup


def page_setup() -> None:
    """Open, create or review a project."""

    st.title("Project setup")
    cfg, error = _project()
    if error:
        st.error(error)
    if cfg is None:
        st.markdown(
            "Welcome. Spatial-VTK compares **simulated** earthquake ground motion with **recordings** and shows where on the map "
            "the simulation does well or badly. This workbench walks you through it step by step.\n\n"
            "Everything starts from a **project**: one settings file (a *config*) that says where your data is and where results should go. "
            "You set it up once here; after that, every step finds its files by itself."
        )
        tabs = st.tabs(["Start a new project", "Open an existing project", "Try the example"])
        with tabs[0]:
            _new_project_form()
        with tabs[1]:
            st.write("Choose a Spatial-VTK config file (`.yaml`) you already have.")
            path = _path_field("Config file", "setup.open_path", suffixes=gui_files.CONFIG_SUFFIXES, placeholder="/full/path/to/spatial_vtk_config.yaml")
            if st.button("Open project", type="primary", disabled=not path):
                if Path(path).expanduser().is_file():
                    _open_project(path)
                    st.rerun()
                st.error(f"File not found: {path}")
        with tabs[2]:
            example = gui_project.bundled_example_config()
            if example is None:
                st.info("The example data ships with the source checkout of Spatial-VTK, not with the installed package. Clone the repository to try it.")
            else:
                st.write("A small ready-made project: five Los Angeles basin earthquakes with observed and simulated waveforms. Good for learning the steps before using your own data.")
                st.caption(f"Config: `{example}`")
                if st.button("Open the example project", type="primary"):
                    _open_project(example, "tutorial")
                    st.rerun()
        return
    _project_overview(cfg)


def _project_overview(cfg: Any) -> None:
    """Show the open project: inputs, settings, and what to do next."""

    store = _jobs(cfg)
    latest = _latest_jobs(store)
    project = cfg.section("project") or {}
    st.subheader(str(project.get("name") or "Project"))
    st.markdown(f"Config file: `{_config_path()}`  \nProject folder: `{cfg.root_dir}`")
    scenarios = gui_project.scenario_names(_config_path())
    cols = st.columns([3, 2, 2], vertical_alignment="bottom")
    if scenarios:
        options = ["", *scenarios]
        current = _scenario() if _scenario() in options else ""
        chosen = cols[0].selectbox("Run scenario", options, index=options.index(current), format_func=lambda value: value or "(none: use the main settings)", help="A scenario is a named set of overrides inside your config, for example a small test run.")
        if chosen != _scenario():
            st.session_state["run_scenario"] = chosen
            st.rerun()
    if cols[2].button("Close project", icon=":material/logout:", width="stretch"):
        st.session_state["config_path"] = ""
        st.session_state["run_scenario"] = ""
        st.rerun()

    upcoming = guide.next_task(cfg, latest)
    with st.container(border=True):
        st.markdown("**What to do next**")
        if upcoming is None:
            st.write("Every required task is done. Make maps and figures, or explore the results in the dashboards.")
            st.page_link(PAGES["figures"], label="Go to step 6: Maps and figures", icon=":material/arrow_forward:")
        else:
            step, task = upcoming
            st.write(f"Step {step.number}, **{step.title}** → *{task.title}*.")
            st.page_link(PAGES[step.key], label=f"Go to step {step.number}", icon=":material/arrow_forward:")

    st.subheader("Your input data")
    st.caption("These come from the `paths` section of your config. Every step reads them from here, so you never pick files again.")
    problems = 0
    for spec in gui_project.PROJECT_INPUTS:
        sources = f"config:paths.{spec.key}"
        if spec.kind == "waveforms":
            sources += f"|paths.{spec.key.replace('_template', '_root')}"
        resolved = guide.resolve_ref(guide.FileRef(spec.label, sources, optional=not spec.required), cfg)
        with st.container(border=True):
            _file_lines([resolved])
            st.caption(spec.explain)
            if resolved.exists and resolved.path is not None and spec.kind == "table":
                level, message = gui_project.check_input(spec, resolved.path)
                (st.warning if level == "warning" else st.caption)(message)
            elif not resolved.exists and spec.required:
                problems += 1
    if problems:
        st.error(f"{problems} required input(s) are missing. Fix the paths with **Edit config** below before running step 1.")

    st.subheader("Settings")
    metrics = cfg.section("metrics") or {}
    bounds = guide.map_areas(cfg)
    summary = {
        "Results folder": str(guide.resolve_ref(guide.FileRef("", "output:table:prepared_stations"), cfg).path.parent.parent) if guide.resolve_ref(guide.FileRef("", "output:table:prepared_stations"), cfg).path else "",
        "Velocity models": ", ".join(map(str, metrics.get("models") or [])) or "(not set)",
        "Metric groups": ", ".join(map(str, metrics.get("groups") or metrics.get("metrics") or [])) or "(default)",
        "Components": ", ".join(map(str, metrics.get("components") or [])) or "(default)",
        "Period bands (s)": ", ".join("–".join(str(v) for v in band) for band in (metrics.get("passbands") or [])) or "(default)",
        "Map areas": ", ".join(f"{name} [{', '.join(str(v) for v in box)}]" for name, box in bounds.items()) or "(none)",
    }
    st.dataframe(pd.DataFrame({"Setting": list(summary), "Value": list(summary.values())}), hide_index=True, width="stretch")
    with st.expander("Edit config"):
        st.caption("This is the whole settings file. Change a path or a setting, then save. The file is checked before it is written.")
        text = st.text_area("Config", value=Path(_config_path()).read_text(encoding="utf-8"), height=420, key=f"setup.edit.{Path(_config_path()).stat().st_mtime}", label_visibility="collapsed")
        if st.button("Save config", type="primary"):
            try:
                gui_project.write_config(_config_path(), text, overwrite=True)
                st.success("Saved.")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))


def _new_project_form() -> None:
    """Ask for each input in plain language and write a config."""

    st.write("Answer the questions below. Use **Browse** to find each file; the workbench checks it and tells you if something is missing.")
    st.markdown("##### 1. Name and location")
    name = st.text_input("Project name", value="my_validation_project", key="new.name")
    root = _path_field("Project folder", "new.root", default=str(Path.home()), pick="folder", help_text="Results are written inside this folder. The settings file is saved here too.")
    st.markdown("##### 2. Your data")
    inputs: dict[str, str] = {}
    levels: dict[str, str] = {}
    for spec in gui_project.PROJECT_INPUTS:
        with st.container(border=True):
            st.markdown(f"**{spec.label}**" + ("" if spec.required else " :gray[· optional]"))
            st.caption(spec.explain)
            value = _path_field(spec.label, f"new.in.{spec.key}", suffixes=gui_project.suffixes_for(spec), start=root, placeholder=spec.example)
            if spec.kind == "waveforms" and value and "{" not in value and Path(value).expanduser().is_file():
                suggestion = gui_project.suggest_waveform_pattern(
                    value,
                    event_ids=gui_project.read_column_values(inputs.get("event_metadata", ""), ("event_id", "eventid", "evid", "id")),
                    stations=gui_project.read_column_values(inputs.get("station_metadata", ""), ("station", "sta", "station_code", "code")),
                    models=[item.strip() for item in st.session_state.get("new.models", "").split(",") if item.strip()],
                )
                st.info(f"You picked one file. Suggested pattern for all files:\n\n`{suggestion}`")
                if st.button("Use this pattern", key=f"new.in.{spec.key}.suggest"):
                    _set_later(f"new.in.{spec.key}", suggestion)
                    st.rerun()
            level, message = gui_project.check_input(spec, value)
            {"ok": st.success, "warning": st.warning, "error": st.error, "empty": st.caption}[level](message)
            inputs[spec.key] = value
            levels[spec.key] = level
    st.markdown("##### 3. What to measure")
    cols = st.columns(2)
    models = cols[0].text_input("Velocity model name(s)", value="my_model", key="new.models", help="The name used for {model} in the synthetic waveform pattern. Separate several with commas.")
    groups = cols[1].multiselect("Metric groups", list(gui_project.METRIC_GROUPS), default=["amplitude", "spectral"], format_func=lambda item: gui_project.METRIC_GROUPS[item], key="new.groups")
    cols = st.columns(3)
    components = cols[0].multiselect("Components", ["Z", "R", "T", "N", "E"], default=["Z", "R", "T"], key="new.components")
    bands_text = cols[1].text_input("Period bands (seconds)", value="1-2, 2-3, 3-5", key="new.bands", help="Each band as low-high, separated by commas.")
    max_freq = cols[2].number_input("Highest valid synthetic frequency (Hz)", value=1.0, min_value=0.01, key="new.maxfreq", help="Simulations are only accurate up to some frequency. Shorter periods are not compared.")
    st.markdown("##### 4. Map area")
    suggested = gui_project.suggest_bounds(inputs.get("station_metadata")) if levels.get("station_metadata") in ("ok", "warning") else None
    if suggested and st.session_state.get("new.bounds_from") != inputs.get("station_metadata"):
        for bound_key, bound_value in zip(("lon_min", "lon_max", "lat_min", "lat_max"), suggested):
            st.session_state[f"new.{bound_key}"] = bound_value
        st.session_state["new.bounds_from"] = inputs.get("station_metadata")
    st.caption("Filled in from your station list once you choose it. Adjust if you want a wider or narrower map." if suggested else "Choose a station list above and this is filled in for you.")
    cols = st.columns(4)
    bounds = [cols[i].number_input(label, value=default, key=f"new.{key}", format="%.2f") for i, (label, key, default) in enumerate((("West (lon)", "lon_min", -180.0), ("East (lon)", "lon_max", 180.0), ("South (lat)", "lat_min", -90.0), ("North (lat)", "lat_max", 90.0)))]
    st.markdown("##### 5. Save")
    config_file = str(Path(root or Path.home()) / "spatial_vtk_config.yaml")
    st.caption(f"The project settings will be saved to `{config_file}` and results will go to `{Path(root or Path.home()) / 'outputs'}`.")
    missing = [spec.label for spec in gui_project.PROJECT_INPUTS if spec.required and levels[spec.key] in ("empty", "error")]
    if missing:
        st.info("Still needed: " + ", ".join(missing) + ".")
    overwrite = Path(config_file).exists() and st.checkbox("A settings file already exists in this folder. Replace it.", key="new.overwrite")
    if st.button("Create project", type="primary", disabled=bool(missing) or not root or (Path(config_file).exists() and not overwrite)):
        try:
            passbands = [tuple(float(part) for part in band.strip().split("-")) for band in bands_text.split(",") if band.strip()]
            text = gui_project.render_config(
                name=name,
                root_dir=root,
                inputs=inputs,
                bounds=bounds,
                models=[item.strip() for item in models.split(",") if item.strip()] or ["my_model"],
                groups=groups or ["amplitude"],
                components=components or ["Z", "R", "T"],
                passbands=passbands or [(1, 2)],
                max_frequency_hz=max_freq,
            )
            _open_project(gui_project.write_config(config_file, text, overwrite=bool(overwrite)))
            st.rerun()
        except (ValueError, FileExistsError) as exc:
            st.error(str(exc))


# --------------------------------------------------------------------------- figures


def page_figures() -> None:
    """Choose a figure by what it shows, set a few options, and make it."""

    st.title("Step 6 · Maps and figures")
    cfg = _need_project()
    if cfg is None:
        return
    st.markdown("Pick what you want to see. Each figure reads a table an earlier step created; the page tells you which one and whether it is there.")
    import spatial_vtk.cli as cli

    groups = {("plot", name): commands for name, commands in cli.PLOT_COMMAND_GROUPS.items()}
    groups.update({("map", name): commands for name, commands in cli.MAP_COMMAND_GROUPS.items()})
    groups.update({("visualize", name): commands for name, commands in cli.VISUALIZE_COMMAND_GROUPS.items()})
    families = [item for item in guide.FIGURE_FAMILIES if item[1] in groups]
    family = st.radio("What kind of figure?", families, format_func=lambda item: item[0], captions=[item[2] for item in families], key="fig.family")
    commands = groups[family[1]]
    name = st.selectbox("Figure", list(commands), format_func=lambda item: f"{guide.figure_title(item)} — {commands[item].help}", key=f"fig.name.{family[0]}")
    spec = commands[name]
    path = (*family[1], name)
    key = "fig." + ".".join(path)
    store = _jobs(cfg)
    task_key = "figure:" + "/".join(path)

    def body() -> bool:
        job = _latest_jobs(store).get(task_key)
        running = getattr(job, "status", None) == "running"
        reads = [guide.FileRef(f"Table '{spec.input_key}'", f"output:table:{spec.input_key}")] if spec.input_key else []
        reads += [guide.FileRef(f"Table '{value}'", f"output:table:{value}", optional=True) for value in (spec.table_alias_defaults or {}).values()]
        output = guide.resolve_ref(guide.FileRef("Figure", f"output:figure:{spec.output_key}"), cfg)
        with st.container(border=True):
            st.markdown(f"#### {guide.figure_title(name)}")
            st.write(spec.help)
            reads_col, creates_col = st.columns(2)
            with reads_col:
                st.markdown("**Reads**")
                resolved_reads = guide.resolve_files(reads, cfg)
                _file_lines(resolved_reads)
                if not reads:
                    st.caption("No standard table: set the input under More settings.")
            with creates_col:
                st.markdown("**Creates**")
                _file_lines([output], creating=True)
            all_fields = [item for item in _parser_index().get(path, []) if item.dest not in {"config", "run_scenario"} and item.option]
            # Only offer the options this figure's function understands.
            accepted = guide.accepted_figure_options(spec.function)
            optional_keys = cli.COMMON_FIGURE_OPTION_KEYS | {"bounds"}
            is_map = any(item.dest == "basemap" for item in all_fields) and (accepted is None or "add_basemap" in accepted)
            fields = [
                item
                for item in all_fields
                if item.dest not in {"basemap", "no_basemap", "basemap_source"} and (accepted is None or item.dest not in optional_keys or item.dest in accepted)
            ]
            # Dropdowns list what is really in the table this figure reads.
            chosen_input = str(st.session_state.get(f"{key}.input_table") or "").strip()
            table = Path(chosen_input).expanduser() if chosen_input else (resolved_reads[0].path if resolved_reads else None)
            table = table if table is not None and table.is_file() else None
            hint = "Shown once the input table exists" if spec.input_key or chosen_input else "This figure has no input table"
            main = [item for item in fields if item.dest in guide.FIGURE_MAIN_OPTIONS]
            main.sort(key=lambda item: list(guide.FIGURE_MAIN_OPTIONS).index(item.dest))
            values: dict[str, Any] = {}

            def draw(item: FieldSpec, label: str | None = None, help_text: str | None = None) -> None:
                choices = guide.project_choices("bounds", cfg) if item.dest == "bounds" else guide.figure_option_choices(item.dest, table=table, cfg=cfg, selected=values)
                values[item.dest] = _field_widget(item, f"{key}.{item.dest}", cfg, label=label, help_text=help_text, choices=choices, empty_hint=hint)

            columns = st.columns(3)
            for index, item in enumerate(main):
                label, help_text = guide.FIGURE_MAIN_OPTIONS[item.dest]
                with columns[index % 3]:
                    draw(item, label, help_text)
            basemap = is_map and st.checkbox("Draw the satellite basemap (Esri World Imagery)", value=True, key=f"{key}.basemap", help="Map tiles are downloaded the first time an area is drawn, then reused from a local cache.")
            if st.toggle("More settings", key=f"{key}.more"):
                columns = st.columns(2)
                # ``indep`` is drawn before ``compare_to`` so the comparison list can follow it.
                rest = sorted((item for item in fields if item.dest not in guide.FIGURE_MAIN_OPTIONS), key=lambda item: item.dest == "compare_to")
                for index, item in enumerate(rest):
                    with columns[index % 2]:
                        draw(item)
            try:
                argv = build_argv(path, fields, values)
                if is_map:
                    argv += list(guide.BASEMAP_ARGS) if basemap else ["--no-basemap"]
                argv += guide.project_args(_config_path(), _scenario() or None)
            except ValueError as exc:
                st.info(str(exc))
                argv = None
            missing = [item.label for item in resolved_reads if not item.exists and not item.optional]
            if missing:
                st.warning("Not available yet: " + ", ".join(missing) + ". Run the step that creates it first, or choose a different input under More settings.")
            buttons = st.columns([2, 2, 4])
            if running:
                if buttons[0].button("Stop", key=f"{key}.stop", icon=":material/stop_circle:", width="stretch"):
                    store.cancel(job.job_id)
                    st.rerun()
            elif buttons[0].button("Make this figure", key=f"{key}.run", type="primary", icon=":material/image:", disabled=argv is None, width="stretch"):
                store.start(argv, label=guide.figure_title(name), task=task_key)
                st.rerun()
            if argv is not None and st.session_state.get(f"{key}.more"):
                st.code(format_command(argv), language="bash")
            if job is not None:
                with st.expander(f"Log of the last run · {job.status}", expanded=job.status in ("running", "failed")):
                    st.code(store.log(job.job_id, tail_lines=60) or "(no output yet)", language="text")
            shown = [Path(values["figure_output"]).expanduser() if values.get("figure_output") else output.path]
            if job is not None and job.status == "succeeded":
                shown = _figures_from_log(store.log(job.job_id, tail_lines=None)) + shown
            _show_figures(list(dict.fromkeys(item for item in shown if item is not None and item.is_file())))
        return running

    _auto_refresh(body, getattr(_latest_jobs(store).get(task_key), "status", None) == "running")
    figure_dir = guide.resolve_ref(guide.FileRef("", "output:figure:station_event_context"), cfg).path
    if figure_dir is not None and figure_dir.parent.is_dir():
        _, images, _ = gui_files.list_directory(figure_dir.parent, suffixes=(".png", ".jpg", ".jpeg"))
        if images:
            st.subheader("Figures made so far")
            st.caption(f"Saved in `{figure_dir.parent}`")
            columns = st.columns(3)
            for index, entry in enumerate(sorted(images, key=lambda item: item.modified, reverse=True)[:30]):
                with columns[index % 3]:
                    st.image(str(entry.path), caption=f"{entry.name} · {gui_files.format_time(entry.modified)}")


# --------------------------------------------------------------------------- dashboards


def page_dashboards() -> None:
    """Open the interactive QC and metrics dashboards."""

    st.title("Step 7 · Explore in dashboards")
    cfg = _need_project()
    if cfg is None:
        return
    st.markdown("Dashboards are interactive pages for exploring results: filter by station, event, metric or model, and click through maps and tables. Each opens in a new browser tab.")
    processes = _dashboard_processes()
    for kind, title, what, needs, port in (
        ("qc", "QC dashboard", "Browse which traces passed or failed quality control and review flagged traces.", [guide.QC_TRACES], 8502),
        ("metrics", "Metrics dashboard", "Explore residuals and scores by station, event, path and model.", [guide.FileRef("Dashboard summaries", "output:dashboard:dashboard_summaries"), guide.FileRef("Dashboard data", "output:dashboard:metrics_dashboard")], 8501),
    ):
        process_key = f"{kind}:{_config_path()}:{_scenario()}"
        entry = processes.get(process_key)
        alive = entry is not None and entry["process"].poll() is None
        with st.container(border=True):
            st.markdown(f"#### {title}")
            st.write(what)
            st.markdown("**Needs**")
            resolved = guide.resolve_files(needs, cfg)
            _file_lines(resolved)
            ready = all(item.exists for item in resolved)
            if not ready:
                st.caption("Finish step 2 (quality control) first." if kind == "qc" else "Finish step 3 (the 'Build the results tables' task) first.")
            buttons = st.columns([2, 2, 4])
            if alive:
                buttons[0].link_button("Open dashboard", entry["url"], type="primary", icon=":material/open_in_new:", width="stretch")
                if buttons[1].button("Stop", key=f"dash.{kind}.stop", icon=":material/stop_circle:", width="stretch"):
                    entry["process"].terminate()
                    processes.pop(process_key, None)
                    st.rerun()
                st.caption(f"Running at {entry['url']}")
            elif buttons[0].button("Start dashboard", key=f"dash.{kind}.start", type="primary", disabled=not ready, icon=":material/play_arrow:", width="stretch"):
                from spatial_vtk.visualize.dashboard import launch as dashboard_launch

                launcher = dashboard_launch.launch_configured_qc_dashboard if kind == "qc" else dashboard_launch.launch_configured_metrics_dashboard
                chosen_port = _free_port(port)
                try:
                    process = launcher(config_path=_config_path(), run_scenario=_scenario() or None, server_port=chosen_port, show=False)
                except Exception as exc:
                    st.error(f"Could not start the dashboard: {exc}")
                else:
                    processes[process_key] = {"process": process, "url": f"http://127.0.0.1:{chosen_port}"}
                    st.rerun()


# --------------------------------------------------------------------------- draw regions


def page_regions() -> None:
    """Draw regions and corridors on a map and save them as GeoJSON."""

    import folium
    from folium.plugins import Draw
    from streamlit_folium import st_folium

    from spatial_vtk.gui.drawing import FEATURE_TYPES, check_geojson_for_spatial_vtk, drawn_features_to_collection, save_feature_collection
    from spatial_vtk.visualize.dashboard.maps import BASEMAPS

    st.title("Draw regions")
    cfg = _need_project()
    if cfg is None:
        return
    st.markdown(
        "Step 5 compares results between **regions**. Draw them here: use the polygon tool on the left edge of the map for an area "
        "(a basin, a mountain range), or the line tool for a **corridor** (a band of a width you choose along the line). "
        "Your stations and earthquakes are shown so you can see what each shape contains."
    )
    region_ref = guide.resolve_ref(guide.REGIONS_IN, cfg)
    layers = []
    for label, refs, color in (("Station", (guide.STATIONS, guide.STATIONS_IN), "#4fc3f7"), ("Event", (guide.EVENTS, guide.EVENTS_IN), "#ff5252")):
        for ref in refs:
            resolved = guide.resolve_ref(ref, cfg)
            frame = _read_points(resolved.path) if resolved.exists and resolved.path is not None else None
            if frame is not None and not frame.empty:
                layers.append((label, frame, color, resolved.display))
                break
    st.caption("Showing: " + ("; ".join(f"{len(frame):,} {label.lower()}s from `{source}`" for label, frame, _color, source in layers) or "no stations or events yet (run step 1, or check the paths in Project setup)."))
    basemap = st.selectbox("Background map", list(BASEMAPS), index=list(BASEMAPS).index("Esri Imagery") if "Esri Imagery" in BASEMAPS else 0)
    center = [34.05, -118.25]
    if layers:
        points = pd.concat([frame for _label, frame, _color, _source in layers], ignore_index=True)
        center = [float(points["lat"].mean()), float(points["lon"].mean())]
    tiles = BASEMAPS[basemap]
    fmap = folium.Map(location=center, zoom_start=8, tiles=None, control_scale=True)
    folium.TileLayer(tiles=tiles["tiles"], attr=tiles.get("attr") or basemap, name=basemap).add_to(fmap)
    for label, frame, color, _source in layers:
        group = folium.FeatureGroup(name=f"{label}s")
        for row in frame.itertuples(index=False):
            folium.CircleMarker([row.lat, row.lon], radius=3 if label == "Station" else 5, color=color, fill=True, fill_opacity=0.9, tooltip=f"{label} {row.name}").add_to(group)
        group.add_to(fmap)
    if region_ref.exists and region_ref.path is not None:
        try:
            folium.GeoJson(json.loads(region_ref.path.read_text(encoding="utf-8")), name="Regions already in your project", style_function=lambda _f: {"color": "#ffd54f", "weight": 2, "fillOpacity": 0.08}).add_to(fmap)
        except Exception as exc:
            st.warning(f"Could not draw the existing regions file: {exc}")
    Draw(export=False, draw_options={"polyline": True, "polygon": True, "rectangle": True, "circle": False, "circlemarker": False, "marker": False}, edit_options={"edit": True, "remove": True}).add_to(fmap)
    folium.LayerControl().add_to(fmap)
    result = st_folium(fmap, height=560, use_container_width=True, returned_objects=["all_drawings"], key="regions.map")
    drawings = (result or {}).get("all_drawings") or []
    st.markdown(f"**{len(drawings)} shape(s) drawn.**" + ("" if drawings else " Draw at least one shape to save."))
    cols = st.columns(3)
    feature_type = cols[0].radio("Save the shapes as", FEATURE_TYPES, horizontal=True, help="A region is an area. A corridor is a band used for paths that cross a boundary.")
    width = cols[1].number_input("Corridor width for drawn lines (km)", min_value=0.1, value=10.0, step=1.0) if feature_type == "corridor" else None
    region_type = cols[2].text_input("Kind of region", value="basin", help="A label such as basin, mountains or valley. Step 4 can compare kinds.")
    names_text = st.text_area("Name each shape, one per line, in the order you drew them", value="", height=90, placeholder="LA Basin\nSan Gabriel Mountains")
    default_out = str(region_ref.path) if region_ref.path is not None else str(Path(cfg.root_dir) / "inputs" / "regions" / "drawn_regions.geojson")
    out_path = _path_field("Save to", "regions.out", default=default_out, suffixes=gui_files.GEOJSON_SUFFIXES, help_text="Shapes are added to the file if it exists; a shape with the same name replaces the old one.")
    if st.button("Save regions", type="primary", disabled=not drawings or not out_path):
        collection = drawn_features_to_collection(drawings, feature_type=feature_type, names=names_text.splitlines(), region_type=region_type or "drawn", corridor_width_km=width)
        saved = save_feature_collection(collection, Path(out_path).expanduser(), merge=True)
        try:
            names = check_geojson_for_spatial_vtk(saved)
            st.success(f"Saved {len(collection['features'])} shape(s) to `{saved}`. Regions in the file: {', '.join(names) or 'none'}.")
        except Exception as exc:
            st.warning(f"Saved to `{saved}`, but Spatial-VTK could not read it back: {exc}")
        if region_ref.path is None or Path(saved).resolve() != region_ref.path.resolve():
            st.info(f"To use this file in step 5, set `region_geojson: {saved}` under `paths:` in **Project setup → Edit config**.")


def _read_points(path: Path) -> pd.DataFrame | None:
    """Read a table and return ``lat``/``lon``/``name`` columns, or ``None``."""

    try:
        frame = pd.read_parquet(path) if path.suffix.lower() in {".parquet", ".pq"} else pd.read_csv(path)
    except Exception:
        return None
    lookup = {str(column).lower(): column for column in frame.columns}
    lat = next((lookup[name] for name in ("lat", "latitude", "station_lat", "event_lat", "station_latitude", "event_latitude") if name in lookup), None)
    lon = next((lookup[name] for name in ("lon", "lng", "longitude", "station_lon", "event_lon", "station_longitude", "event_longitude") if name in lookup), None)
    name = next((lookup[item] for item in ("station", "event_id", "name", "id") if item in lookup), None)
    if lat is None or lon is None:
        return None
    out = pd.DataFrame({"lat": pd.to_numeric(frame[lat], errors="coerce"), "lon": pd.to_numeric(frame[lon], errors="coerce"), "name": frame[name].astype(str) if name else ""})
    return out.dropna(subset=["lat", "lon"]).head(5000)


# --------------------------------------------------------------------------- files and jobs


def page_files() -> None:
    """Browse project files with full paths and preview them."""

    st.title("Files")
    cfg = _need_project()
    if cfg is None:
        return
    st.markdown("Browse everything in your project folder. Click a file to preview it.")
    tables = guide.resolve_ref(guide.FileRef("", "output:table:prepared_stations"), cfg).path
    start = tables.parent.parent if tables is not None and tables.parent.parent.is_dir() else Path(cfg.root_dir)
    left, right = st.columns([2, 3])
    with left:
        st.fragment(_files_browser)(start)
    with right:
        chosen = st.session_state.get("files.selected")
        if chosen and Path(chosen).exists():
            st.markdown(f"**{Path(chosen).name}**")
            _preview_file(Path(chosen))
            if Path(chosen).is_file() and Path(chosen).stat().st_size < 200_000_000:
                st.download_button("Download", data=Path(chosen).read_bytes(), file_name=Path(chosen).name)
        else:
            st.caption("No file selected.")


def _files_browser(start: Path) -> None:
    """Browser used on the Files page; stores the selection and reruns."""

    picked = _browser_panel("files.browser", start, None, pick="file", height=520)
    if picked is not None:
        st.session_state["files.selected"] = str(picked)
        st.rerun()


def page_jobs() -> None:
    """List everything the workbench has run, with logs."""

    st.title("Run history")
    cfg, _ = _project()
    store = _jobs(cfg)
    st.caption(f"Logs are kept in `{store.root}`.")

    def body() -> bool:
        jobs = store.list()
        if not jobs:
            st.info("Nothing has been run yet. Start with step 1.")
            return False
        for job in jobs[:50]:
            with st.expander(f"{JOB_ICONS.get(job.status, '')} {job.label} · {job.status} · started {job.created_at.replace('T', ' ')[:19]}", expanded=job.status == "running"):
                st.code("\n".join(format_command(argv) for argv in (job.commands or [job.argv])), language="bash")
                st.code(store.log(job.job_id) or "(no output yet)", language="text")
                if job.status == "running" and st.button("Stop", key=f"cancel.{job.job_id}"):
                    store.cancel(job.job_id)
                if job.status == "lost":
                    st.caption("The process ended without recording a result (for example, the computer restarted).")
        return any(job.status == "running" for job in jobs)

    _auto_refresh(body, any(job.status == "running" for job in store.list()))


# --------------------------------------------------------------------------- main


def _sidebar(cfg: Any | None) -> None:
    """Show the open project and progress through the steps."""

    with st.sidebar:
        if cfg is None:
            st.caption("No project open.")
            return
        project = cfg.section("project") or {}
        st.markdown(f"**{project.get('name') or 'Project'}**" + (f"  \nScenario: `{_scenario()}`" if _scenario() else ""))
        latest = _latest_jobs(_jobs(cfg))
        lines = []
        for step in guide.STEPS:
            done, total = guide.step_progress(step, cfg, latest)
            running = any(guide.task_status(task, cfg, latest.get(task.key)).state == "running" for task in step.tasks)
            mark = ":blue[:material/progress_activity:]" if running else ":green[:material/check_circle:]" if done == total else ":gray[:material/radio_button_unchecked:]"
            lines.append(f"{mark} Step {step.number}: {done}/{total}")
        st.markdown("  \n".join(lines))
        st.caption(f"Config: `{_config_path()}`")


def main() -> None:
    """Build navigation and run the selected page."""

    st.set_page_config(page_title="Spatial-VTK workbench", page_icon=":material/public:", layout="wide")
    _apply_pending()
    cfg, _ = _project()
    PAGES.clear()
    PAGES["setup"] = st.Page(page_setup, title="Project setup", icon=":material/home:", url_path="setup", default=True)
    for step in guide.STEPS:
        PAGES[step.key] = st.Page(make_step_page(step), title=f"{step.number} · {step.title}", icon=step.icon, url_path=step.key)
    PAGES["figures"] = st.Page(page_figures, title="6 · Maps and figures", icon=":material/map:", url_path="figures")
    PAGES["dashboards"] = st.Page(page_dashboards, title="7 · Explore in dashboards", icon=":material/dashboard:", url_path="dashboards")
    PAGES["draw"] = st.Page(page_regions, title="Draw regions", icon=":material/draw:", url_path="draw-regions")
    PAGES["files"] = st.Page(page_files, title="Files", icon=":material/folder_open:", url_path="files")
    PAGES["jobs"] = st.Page(page_jobs, title="Run history", icon=":material/history:", url_path="jobs")
    navigation = st.navigation(
        {
            "Start here": [PAGES["setup"]],
            "Workflow": [*(PAGES[step.key] for step in guide.STEPS), PAGES["figures"], PAGES["dashboards"]],
            "Tools": [PAGES["draw"], PAGES["files"], PAGES["jobs"]],
        }
    )
    _sidebar(cfg)
    navigation.run()


if __name__ == "__main__":
    main()
