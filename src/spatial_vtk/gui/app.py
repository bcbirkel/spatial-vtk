"""Streamlit entry point for the Spatial-VTK workbench (``svtk gui``).

Every page is a thin layer over existing package code:

* workflow pages build forms from the ``svtk`` argument parser and run the
  equivalent ``svtk`` command as a background job (or write it to a SLURM
  script), so results are identical to the command line;
* the spatial-statistics page runs public functions through ``svtk call``;
* the explore page embeds the existing QC and metrics dashboards;
* the regions page saves drawn shapes as GeoJSON the corridor and polygon
  helpers read directly.

Session-specific settings (workspace, config) live in ``st.session_state`` and
are applied with :func:`spatial_vtk.config.use_config`, never as process-wide
globals, so several people can share one workbench server safely.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from spatial_vtk.cli import build_parser
from spatial_vtk.gui.forms import (
    FieldSpec,
    build_argv,
    build_call_argv,
    command_tree,
    fields_for_function,
    fields_for_parser,
    format_command,
    subcommand_help_map,
)
from spatial_vtk.gui.jobs import JobStore, write_slurm_script
from spatial_vtk.gui.workflow import SPATIAL_FUNCTIONS, WORKFLOW_STEPS, WorkflowStep, commands_for_step

DATA_SUFFIXES = {".csv", ".parquet", ".pq", ".json", ".geojson", ".yaml", ".yml", ".png", ".jpg", ".jpeg", ".svg", ".pdf", ".html", ".h5", ".asdf", ".mseed", ".sac"}
TABLE_SUFFIXES = {".csv", ".parquet", ".pq"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".svg"}
MAX_LISTED_FILES = 400


# --------------------------------------------------------------------------- state


def _workspace() -> Path:
    """Return the session's workspace folder."""

    if "workspace" not in st.session_state:
        st.session_state["workspace"] = str(Path(os.environ.get("SVTK_GUI_WORKSPACE", ".")).expanduser().resolve())
    return Path(st.session_state["workspace"])


def _config_path() -> str:
    """Return the session's config file path ('' when none is chosen)."""

    if "config_path" not in st.session_state:
        st.session_state["config_path"] = os.environ.get("SVTK_GUI_CONFIG", "")
    return st.session_state["config_path"]


@st.cache_resource(show_spinner=False)
def _parser_index() -> tuple[dict[tuple[str, ...], list[FieldSpec]], dict[tuple[str, ...], str]]:
    """Build (once per server) the field specs for every ``svtk`` command."""

    parser = build_parser()
    tree = command_tree(parser)
    return {path: fields_for_parser(sub) for path, sub in tree.items()}, subcommand_help_map(parser)


def _jobs() -> JobStore:
    """Return the job store for the current workspace."""

    return JobStore(_workspace())


def _workspace_files(suffixes: set[str] | None = None) -> list[str]:
    """List data files under the workspace (relative paths, newest first)."""

    return _list_data_files(str(_workspace()), tuple(sorted(suffixes or DATA_SUFFIXES)))


@st.cache_data(ttl=10, show_spinner=False)
def _list_data_files(root_text: str, suffixes: tuple[str, ...], max_scanned: int = 50_000) -> list[str]:
    """Walk ``root_text`` once, skipping hidden folders, and cache briefly.

    The scan stops after ``max_scanned`` entries so a workspace holding a large
    waveform archive stays responsive.
    """

    root = Path(root_text)
    wanted = set(suffixes)
    found: list[tuple[float, str]] = []
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(name for name in dirnames if not name.startswith(".") and name != "__pycache__")
        for filename in filenames:
            scanned += 1
            if filename.startswith(".") or Path(filename).suffix.lower() not in wanted:
                continue
            path = Path(dirpath) / filename
            try:
                found.append((path.stat().st_mtime, str(path.relative_to(root))))
            except OSError:
                continue
        if scanned >= max_scanned:
            break
    return [name for _mtime, name in sorted(found, reverse=True)[:MAX_LISTED_FILES]]


# --------------------------------------------------------------------------- forms


def _render_fields(fields: list[FieldSpec], key: str, *, prefill: dict[str, Any] | None = None) -> dict[str, Any]:
    """Draw one widget per field and return the entered values."""

    prefill = prefill or {}
    values: dict[str, Any] = {}
    required = [spec for spec in fields if spec.required]
    optional = [spec for spec in fields if not spec.required]
    for spec in required:
        values[spec.dest] = _widget(spec, f"{key}.{spec.dest}", prefill.get(spec.dest))
    if optional:
        with st.expander(f"Optional settings ({len(optional)})", expanded=False):
            for spec in optional:
                values[spec.dest] = _widget(spec, f"{key}.{spec.dest}", prefill.get(spec.dest))
    return values


def _widget(spec: FieldSpec, key: str, prefill: Any) -> Any:
    """Draw the widget for one field."""

    label = spec.label + (" *" if spec.required else "")
    help_text = spec.help or None
    default = prefill if prefill not in (None, "") else spec.default
    if spec.kind == "bool":
        return st.checkbox(label, value=bool(default), key=key, help=help_text)
    if spec.kind == "choice":
        options = list(spec.choices)
        if not spec.required:
            options = ["", *options]
        index = options.index(str(default)) if default is not None and str(default) in options else 0
        return st.selectbox(label, options, index=index, key=key, help=help_text, format_func=lambda value: value or "(default)")
    if spec.kind == "int":
        text = st.text_input(label, value="" if default is None else str(default), key=key, help=help_text)
        return _number(text, int, spec.label)
    if spec.kind == "float":
        text = st.text_input(label, value="" if default is None else str(default), key=key, help=help_text)
        return _number(text, float, spec.label)
    if spec.kind in ("list", "repeat"):
        hint = "One value per line." + (f" {help_text}" if help_text else "")
        text = st.text_area(label, value="" if default is None else "\n".join(map(str, default)) if isinstance(default, (list, tuple)) else str(default), key=key, help=hint, height=80)
        return [line.strip() for line in text.splitlines() if line.strip()]
    if spec.kind in ("path", "table"):
        return _path_input(label, key, default, help_text, tables_only=spec.kind == "table")
    return st.text_input(label, value="" if default is None else str(default), key=key, help=help_text)


def _path_input(label: str, key: str, default: Any, help_text: str | None, *, tables_only: bool = False) -> str:
    """Text box for a path, with a picker for files already in the workspace."""

    if key not in st.session_state and default not in (None, ""):
        st.session_state[key] = str(default)
    columns = st.columns([4, 1])
    with columns[0]:
        value = st.text_input(label, key=key, help=(help_text or "") + " Paths are relative to the workspace.")
    with columns[1]:
        with st.popover("Browse", width="stretch"):
            files = _workspace_files(TABLE_SUFFIXES if tables_only else None)
            if not files:
                st.caption("No data files in the workspace yet.")
            else:
                choice = st.selectbox("Workspace files", ["", *files], key=f"{key}.__pick")
                if choice and st.button("Use this file", key=f"{key}.__use"):
                    st.session_state[key] = choice
                    st.rerun()
    return value


def _number(text: str, cast, label: str):
    """Parse a numeric text box, showing an error instead of raising."""

    if not str(text).strip():
        return None
    try:
        return cast(str(text).strip())
    except ValueError:
        st.error(f"{label} must be a number.")
        return None


def _run_controls(argv: list[str] | None, *, key: str, label: str) -> None:
    """Show the equivalent command plus Run / SLURM buttons."""

    if argv is None:
        return
    st.markdown("**Equivalent command**")
    st.code(format_command(argv), language="bash")
    run_col, slurm_col = st.columns(2)
    with run_col:
        if st.button("Run in background", type="primary", key=f"{key}.run", width="stretch"):
            job = _jobs().start(argv, label=label)
            st.success(f"Started job {job.job_id}. Follow it on the Jobs page.")
    with slurm_col:
        with st.popover("Write SLURM script", width="stretch"):
            _slurm_form(argv, key=key, label=label)


def _slurm_form(argv: list[str], *, key: str, label: str) -> None:
    """Collect SLURM settings and write a batch script for ``argv``."""

    defaults = st.session_state.setdefault("slurm_defaults", {"time": "04:00:00", "mem": "8G", "cpus": 1, "partition": "", "account": "", "setup": "conda activate spatial-vtk"})
    name = st.text_input("Job name", value=label.replace(" ", "-")[:40] or "svtk", key=f"{key}.sl.name")
    time_limit = st.text_input("Time limit", value=defaults["time"], key=f"{key}.sl.time")
    mem = st.text_input("Memory", value=defaults["mem"], key=f"{key}.sl.mem")
    cpus = st.number_input("CPUs", min_value=1, value=int(defaults["cpus"]), key=f"{key}.sl.cpus")
    partition = st.text_input("Partition (optional)", value=defaults["partition"], key=f"{key}.sl.part")
    account = st.text_input("Account (optional)", value=defaults["account"], key=f"{key}.sl.acct")
    setup = st.text_area("Setup lines", value=defaults["setup"], key=f"{key}.sl.setup", help="Run before the command, e.g. module load / conda activate.")
    out = st.text_input("Script path", value=f"slurm/{name}.sbatch", key=f"{key}.sl.out")
    if st.button("Write script", key=f"{key}.sl.write"):
        try:
            path = write_slurm_script(argv, _workspace() / out, job_name=name, time=time_limit, mem=mem, cpus=int(cpus), partition=partition or None, account=account or None, setup_lines=setup.splitlines(), workdir=_workspace())
        except ValueError as exc:
            st.error(str(exc))
            return
        defaults.update({"time": time_limit, "mem": mem, "cpus": int(cpus), "partition": partition, "account": account, "setup": setup})
        st.success(f"Wrote {path.relative_to(_workspace())}. Submit it with: sbatch {path.relative_to(_workspace())}")


# --------------------------------------------------------------------------- pages


def page_project() -> None:
    """Workspace and config selection, plus a quick status overview."""

    st.title("Spatial-VTK workbench")
    st.write("Each step below runs the same `svtk` commands as the command line, so you can switch between the GUI, scripts and SLURM at any point.")
    workspace = st.text_input("Workspace folder", value=str(_workspace()), help="Inputs are read from here and outputs are written here.")
    if workspace != str(_workspace()):
        path = Path(workspace).expanduser()
        if path.is_dir():
            st.session_state["workspace"] = str(path.resolve())
            st.rerun()
        else:
            st.error("That folder does not exist.")
    configs = [name for name in _workspace_files({".yaml", ".yml"})]
    current = _config_path()
    options = ["", *configs] if current in ("", *configs) else ["", current, *configs]
    chosen = st.selectbox("Spatial-VTK config", options, index=options.index(current), format_func=lambda value: value or "(none: commands use their own defaults)")
    if chosen != current:
        st.session_state["config_path"] = chosen
        st.rerun()
    if chosen:
        try:
            from spatial_vtk.config import SpatialVTKConfig, use_config

            config = SpatialVTKConfig.from_file(_workspace() / chosen)
            with use_config(config):
                st.caption(f"Config loaded from {chosen}. It is filled in automatically wherever a command takes --config.")
                with st.expander("Show config"):
                    st.code(Path(_workspace() / chosen).read_text(encoding="utf-8"), language="yaml")
        except Exception as exc:  # show the loader's own message
            st.error(f"Could not load config: {exc}")
    st.divider()
    jobs = _jobs().list()
    running = [job for job in jobs if job.status == "running"]
    failed = [job for job in jobs if job.status == "failed"]
    cols = st.columns(3)
    cols[0].metric("Data files in workspace", len(_workspace_files()))
    cols[1].metric("Jobs running", len(running))
    cols[2].metric("Jobs failed", len(failed))
    st.subheader("Workflow")
    for step in WORKFLOW_STEPS:
        st.markdown(f"- **{step.title}**: {step.summary}")
    st.markdown("- **4 · Spatial statistics**: station bias, correlation with distance, clustering, PCA modes, GeoJSON region summaries.")
    st.markdown("- **Regions & corridors**: draw study regions and path corridors on a map and save them as GeoJSON.")
    st.markdown("- **Explore results**: browse output tables and figures, and open the QC and metrics dashboards.")


def make_step_page(step: WorkflowStep):
    """Create the page function for one CLI-backed workflow step."""

    def page() -> None:
        st.title(step.title)
        st.caption(step.summary)
        fields_by_path, help_by_path = _parser_index()
        commands = commands_for_step(step, list(fields_by_path))
        if not commands:
            st.info("No commands available for this step.")
            return
        labels = {path: f"{' '.join(path)} — {help_by_path.get(path, '')}" for path in commands}
        path = st.selectbox("Command", commands, format_func=labels.get, key=f"{step.key}.command")
        fields = fields_by_path[path]
        prefill = {"config": _config_path()} if _config_path() else {}
        key = f"{step.key}.{'.'.join(path)}"
        values = _render_fields(fields, key, prefill=prefill)
        try:
            argv = build_argv(path, fields, values)
        except ValueError as exc:
            st.info(str(exc))
            argv = None
        _run_controls(argv, key=key, label=" ".join(path))

    page.__name__ = f"page_{step.key}"
    return page


def page_spatial() -> None:
    """Run spatial-statistics functions through ``svtk call``."""

    import importlib

    st.title("4 · Spatial statistics")
    st.caption("Run any spatial-statistics function on tables from earlier steps. Each run is an `svtk call` command, so it can also go into a script or SLURM job.")
    function_path = st.selectbox("Function", SPATIAL_FUNCTIONS, format_func=lambda value: value.rsplit(".", 1)[-1].replace("_", " "))
    module_name, func_name = function_path.rsplit(".", 1)
    function = getattr(importlib.import_module(module_name), func_name)
    doc = (function.__doc__ or "").strip().split("\n\n")[0]
    if doc:
        st.caption(doc)
    fields = fields_for_function(function)
    key = f"spatial.{func_name}"
    values = _render_fields(fields, key)
    st.caption("Table arguments take a CSV or parquet path. Other values are read as YAML, so lists look like [a, b] and booleans like true.")
    output = st.text_input("Save result to", value=f"outputs/spatial/{func_name}.csv", key=f"{key}.output", help="Tuples or result objects holding several tables are written as <name>_<part>.csv.")
    try:
        argv = build_call_argv(function_path, fields, values, output=output or None)
    except ValueError as exc:
        st.info(str(exc))
        argv = None
    _run_controls(argv, key=key, label=func_name)


def page_regions() -> None:
    """Draw regions and corridors on a map and save them as GeoJSON."""

    import folium
    from folium.plugins import Draw
    from streamlit_folium import st_folium

    from spatial_vtk.gui.drawing import FEATURE_TYPES, check_geojson_for_spatial_vtk, drawn_features_to_collection, save_feature_collection
    from spatial_vtk.visualize.dashboard.maps import BASEMAPS

    st.title("Regions & corridors")
    st.caption("Draw polygons for study regions, or lines to buffer into path corridors. Saved files work directly with the GeoJSON and corridor functions.")
    with st.sidebar:
        st.header("Map layers")
        stations_path = _path_input("Stations table (optional)", "regions.stations", None, "Needs lat/lon columns.", tables_only=True)
        events_path = _path_input("Events table (optional)", "regions.events", None, "Needs lat/lon columns.", tables_only=True)
        reference_path = _path_input("Reference GeoJSON (optional)", "regions.reference", None, "Faults, basins or existing regions to trace.")
        basemap = st.selectbox("Basemap", list(BASEMAPS), index=list(BASEMAPS).index("Esri Terrain") if "Esri Terrain" in BASEMAPS else 0)
    points = []
    for label, path, color in (("Station", stations_path, "#1f77b4"), ("Event", events_path, "#d62728")):
        frame = _read_points(path)
        if frame is not None:
            points.append((label, frame, color))
    center = [34.05, -118.25]
    all_points = pd.concat([frame for _label, frame, _color in points], ignore_index=True) if points else None
    if all_points is not None and not all_points.empty:
        center = [float(all_points["lat"].mean()), float(all_points["lon"].mean())]
    spec = BASEMAPS[basemap]
    fmap = folium.Map(location=center, zoom_start=8, tiles=None, control_scale=True)
    folium.TileLayer(tiles=spec["tiles"], attr=spec.get("attr") or basemap, name=basemap).add_to(fmap)
    for label, frame, color in points:
        layer = folium.FeatureGroup(name=f"{label}s")
        for row in frame.itertuples(index=False):
            folium.CircleMarker([row.lat, row.lon], radius=3 if label == "Station" else 5, color=color, fill=True, fill_opacity=0.8, tooltip=str(getattr(row, "name", ""))).add_to(layer)
        layer.add_to(fmap)
    if reference_path:
        try:
            ref = json.loads((_workspace() / reference_path).read_text(encoding="utf-8"))
            folium.GeoJson(ref, name="Reference", style_function=lambda _f: {"color": "#555", "weight": 1.5, "fillOpacity": 0.05}).add_to(fmap)
        except Exception as exc:
            st.warning(f"Could not draw reference GeoJSON: {exc}")
    Draw(export=False, draw_options={"polyline": True, "polygon": True, "rectangle": True, "circle": False, "circlemarker": False, "marker": True}, edit_options={"edit": True, "remove": True}).add_to(fmap)
    folium.LayerControl().add_to(fmap)
    result = st_folium(fmap, height=560, use_container_width=True, returned_objects=["all_drawings"], key="regions.map")
    drawings = (result or {}).get("all_drawings") or []
    st.write(f"{len(drawings)} shape(s) drawn.")
    feature_type = st.radio("Save drawn shapes as", FEATURE_TYPES, horizontal=True, help="Regions and corridors are polygons the analysis uses; annotations are kept for context only.")
    width = None
    if feature_type == "corridor":
        width = st.number_input("Corridor width for drawn lines (km)", min_value=0.1, value=10.0, step=1.0)
    region_type = st.text_input("Region type", value="drawn", help="Stored in region_type; for example basin, range, corridor.")
    names_text = st.text_area("Names, one per shape in drawing order", value="", height=80)
    out_path = st.text_input("GeoJSON file", value="inputs/regions/drawn_regions.geojson")
    merge = st.checkbox("Add to this file if it exists (shapes with the same name are replaced)", value=True)
    if st.button("Save GeoJSON", type="primary", disabled=not drawings):
        collection = drawn_features_to_collection(drawings, feature_type=feature_type, names=[line for line in names_text.splitlines()], region_type=region_type or "drawn", corridor_width_km=width)
        path = save_feature_collection(collection, _workspace() / out_path, merge=merge)
        try:
            names = check_geojson_for_spatial_vtk(path)
            st.success(f"Saved {len(collection['features'])} feature(s) to {out_path}. Polygons Spatial-VTK will read: {', '.join(names) or 'none'}.")
        except Exception as exc:
            st.warning(f"Saved to {out_path}, but Spatial-VTK's loader reported: {exc}")


def _read_points(path: str) -> pd.DataFrame | None:
    """Read a table and return lat/lon/name columns, or ``None``."""

    if not path:
        return None
    try:
        file_path = _workspace() / path
        frame = pd.read_parquet(file_path) if file_path.suffix.lower() in {".parquet", ".pq"} else pd.read_csv(file_path)
    except Exception as exc:
        st.sidebar.warning(f"Could not read {path}: {exc}")
        return None
    lat = next((c for c in frame.columns if c.lower() in {"lat", "latitude", "station_lat", "event_lat", "station_latitude", "event_latitude"}), None)
    lon = next((c for c in frame.columns if c.lower() in {"lon", "lng", "longitude", "station_lon", "event_lon", "station_longitude", "event_longitude"}), None)
    name = next((c for c in frame.columns if c.lower() in {"station", "event_id", "name", "id"}), None)
    if lat is None or lon is None:
        st.sidebar.warning(f"{path} has no recognizable lat/lon columns.")
        return None
    out = pd.DataFrame({"lat": pd.to_numeric(frame[lat], errors="coerce"), "lon": pd.to_numeric(frame[lon], errors="coerce"), "name": frame[name].astype(str) if name else ""})
    return out.dropna(subset=["lat", "lon"]).head(5000)


def page_explore() -> None:
    """Browse outputs and open the existing dashboards inside the workbench."""

    st.title("Explore results")
    # One view per run: the QC and metrics dashboards both create sidebar
    # widgets with the same labels, so they cannot render side by side.
    view = st.segmented_control("View", ["Files", "QC dashboard", "Metrics dashboard"], default="Files", key="explore.view") or "Files"
    if view == "Files":
        files = _workspace_files()
        if not files:
            st.info("No outputs yet.")
        else:
            choice = st.selectbox("File", files)
            _preview(_workspace() / choice)
    elif view == "QC dashboard":
        trace_summary = _path_input("Trace-summary table", "explore.trace_summary", None, "Written by the QC step (qc_trace_summary).", tables_only=True)
        if trace_summary:
            from spatial_vtk.visualize.dashboard.streamlit_qc import _render_qc_dashboard
            from spatial_vtk.visualize.qc.overview import load_trace_qc_summary

            try:
                _render_qc_dashboard(load_trace_qc_summary(_workspace() / trace_summary), _session_config())
            except Exception as exc:
                st.error(str(exc))
    else:
        summary_root = st.text_input("Dashboard summary folder", key="explore.summary_root", help="Written by `svtk metrics outputs`.")
        metrics_root = st.text_input("Dashboard metrics folder (optional)", key="explore.metrics_root")
        if summary_root:
            from spatial_vtk.visualize.dashboard.contracts import load_dashboard_summary_tables, load_metric_long_table, validate_dashboard_tables
            from spatial_vtk.visualize.dashboard.streamlit_metrics import _render_metrics_dashboard

            try:
                summaries = validate_dashboard_tables(load_dashboard_summary_tables(_workspace() / summary_root))
                long_metrics = load_metric_long_table(_workspace() / metrics_root) if metrics_root else None
                _render_metrics_dashboard(summaries, long_metrics, _session_config())
            except Exception as exc:
                st.error(str(exc))


def _session_config():
    """Load this session's config object, or ``None``."""

    if not _config_path():
        return None
    from spatial_vtk.config import SpatialVTKConfig

    try:
        return SpatialVTKConfig.from_file(_workspace() / _config_path())
    except Exception:
        return None


def _preview(path: Path) -> None:
    """Show a preview of one output file."""

    suffix = path.suffix.lower()
    st.caption(f"{path.stat().st_size / 1024:.1f} KB")
    try:
        if suffix in TABLE_SUFFIXES:
            frame = pd.read_parquet(path) if suffix in {".parquet", ".pq"} else pd.read_csv(path, nrows=5000)
            st.write(f"{len(frame):,} rows × {len(frame.columns)} columns" + (" (first 5,000 rows)" if suffix == ".csv" and len(frame) == 5000 else ""))
            st.dataframe(frame.head(1000), width="stretch")
        elif suffix in IMAGE_SUFFIXES:
            st.image(str(path), width="stretch")
        elif suffix in {".json", ".geojson"}:
            st.json(json.loads(path.read_text(encoding="utf-8")), expanded=False)
        elif suffix in {".yaml", ".yml"}:
            st.code(path.read_text(encoding="utf-8"), language="yaml")
        elif suffix == ".html":
            st.components.v1.html(path.read_text(encoding="utf-8"), height=600, scrolling=True)
        else:
            st.info("No preview for this file type.")
    except Exception as exc:
        st.error(f"Could not preview: {exc}")
    st.download_button("Download", data=path.read_bytes(), file_name=path.name)


def page_jobs() -> None:
    """List background jobs with live logs."""

    st.title("Jobs")
    _jobs_panel()


@st.fragment(run_every=3)
def _jobs_panel() -> None:
    """Refresh job status every few seconds without rerunning the page."""

    store = _jobs()
    jobs = store.list()
    if not jobs:
        st.info("No jobs yet. Start one from any workflow step.")
        return
    icons = {"running": "⏳", "succeeded": "✅", "failed": "❌", "cancelled": "⏹️", "lost": "❔"}
    for job in jobs[:50]:
        status = job.status
        with st.expander(f"{icons.get(status, '')} {job.label} · {status} · {job.created_at}", expanded=status in ("running", "failed") and job is jobs[0]):
            st.code(format_command(job.argv), language="bash")
            st.code(store.log(job.job_id) or "(no output yet)", language="text")
            if status == "running" and st.button("Cancel", key=f"cancel.{job.job_id}"):
                store.cancel(job.job_id)
            if status == "lost":
                st.caption("The process ended without recording an exit code (for example, the server restarted).")


# --------------------------------------------------------------------------- main


def main() -> None:
    """Build navigation and run the selected page."""

    st.set_page_config(page_title="Spatial-VTK workbench", page_icon=":material/public:", layout="wide")
    _workspace()
    _config_path()
    step_pages = {step.key: st.Page(make_step_page(step), title=step.title, icon=step.icon, url_path=step.key) for step in WORKFLOW_STEPS}
    pages = {
        "Project": [st.Page(page_project, title="Project", icon=":material/home:", url_path="project", default=True)],
        "Workflow": [
            step_pages["ingest"],
            step_pages["qc"],
            step_pages["metrics"],
            st.Page(page_spatial, title="4 · Spatial statistics", icon=":material/scatter_plot:", url_path="spatial"),
            step_pages["figures"],
        ],
        "Tools": [
            st.Page(page_regions, title="Regions & corridors", icon=":material/draw:", url_path="regions"),
            st.Page(page_explore, title="Explore results", icon=":material/dashboard:", url_path="explore"),
            st.Page(page_jobs, title="Jobs", icon=":material/terminal:", url_path="jobs"),
        ],
    }
    with st.sidebar:
        st.caption(f"Workspace: `{_workspace()}`")
        if _config_path():
            st.caption(f"Config: `{_config_path()}`")
    st.navigation(pages).run()


if __name__ == "__main__":
    main()
