"""Tests for the Streamlit-free parts of the Spatial-VTK workbench."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time

import pandas as pd
import pytest
from pyproj import Geod
from shapely.geometry import shape

from spatial_vtk.cli import _table_parts, build_parser, main
from spatial_vtk.gui.drawing import (
    buffer_line_km,
    check_geojson_for_spatial_vtk,
    drawn_features_to_collection,
    save_feature_collection,
)
from spatial_vtk.gui.forms import (
    build_argv,
    build_call_argv,
    command_tree,
    fields_for_function,
    fields_for_parser,
    format_command,
)
from spatial_vtk.gui.jobs import JobStore, write_slurm_script
from spatial_vtk.gui.workflow import SPATIAL_FUNCTIONS, WORKFLOW_STEPS, commands_for_step


# --- forms -----------------------------------------------------------------


def test_command_tree_covers_cli():
    tree = command_tree(build_parser())
    assert ("config", "find") in tree
    assert ("metrics", "plan") in tree
    assert ("gui",) in tree


def test_build_argv_round_trips_through_parser():
    parser = build_parser()
    tree = command_tree(parser)
    fields = fields_for_parser(tree[("config", "show")])
    values = {spec.dest: None for spec in fields}
    values.update({"config": "project.yaml", "section": "metrics", "json": True})
    argv = build_argv(("config", "show"), fields, values)
    namespace = parser.parse_args(argv)
    assert namespace.config == "project.yaml"
    assert namespace.section == "metrics"
    assert namespace.json is True
    assert format_command(argv).startswith("svtk config show")


def test_build_argv_reports_missing_required_fields():
    tree = command_tree(build_parser())
    fields = fields_for_parser(tree[("io", "prepare-stations")])
    required = [spec for spec in fields if spec.required]
    assert required, "prepare-stations should have required fields"
    with pytest.raises(ValueError, match="Fill in the required fields"):
        build_argv(("io", "prepare-stations"), fields, {})


def test_every_workflow_command_builds_forms():
    tree = command_tree(build_parser())
    available = list(tree)
    for step in WORKFLOW_STEPS:
        commands = commands_for_step(step, available)
        assert commands, f"no commands found for step {step.key}"
        for path in commands:
            fields_for_parser(tree[path])


def test_spatial_function_forms_and_call_argv():
    import importlib

    for dotted in SPATIAL_FUNCTIONS:
        module_name, _, attr = dotted.rpartition(".")
        function = getattr(importlib.import_module(module_name), attr)
        fields_for_function(function)
    from spatial_vtk.spatial.calculate import summarize_station_bias

    fields = fields_for_function(summarize_station_bias)
    table_fields = [spec for spec in fields if spec.kind == "table"]
    assert [spec.dest for spec in table_fields] == ["field_df"]
    argv = build_call_argv(
        "spatial_vtk.spatial.calculate.summarize_station_bias",
        fields,
        {"field_df": "field.csv", "min_events_per_station": 3},
        output="bias.csv",
    )
    assert argv[:2] == ["call", "spatial_vtk.spatial.calculate.summarize_station_bias"]
    assert ["--table", "field_df=field.csv"] == argv[2:4]
    assert "min_events_per_station=3" in argv
    assert argv[-2:] == ["--output", "bias.csv"]


# --- CLI additions -----------------------------------------------------------


def test_call_accepts_table_arguments(tmp_path, capsys):
    source = tmp_path / "frame.csv"
    pd.DataFrame({"a": [1, 2]}).to_csv(source, index=False)
    out = tmp_path / "copy.csv"
    assert main(["call", "spatial_vtk.cli._table_parts", "--table", f"result={source}", "--output", str(out)]) == 0
    # _table_parts returns {} for a single DataFrame; the command still succeeds and writes a JSON-ish file.
    assert out.exists()


def test_table_parts_splits_results():
    frame = pd.DataFrame({"a": [1]})
    assert list(_table_parts((frame, frame))) == ["1", "2"]
    assert list(_table_parts({"x": frame})) == ["x"]
    assert _table_parts(frame) == {}
    assert _table_parts(("not", "tables")) == {}


def test_gui_command_is_registered():
    namespace = build_parser().parse_args(["gui", "--workspace", "/tmp/ws", "--port", "8600"])
    assert namespace.workspace == "/tmp/ws"
    assert namespace.port == 8600
    assert namespace.address == "127.0.0.1"


# --- jobs --------------------------------------------------------------------


def _wait_for(store: JobStore, job_id: str, timeout: float = 60.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = store.get(job_id)
        if job.status != "running":
            return job
        time.sleep(0.2)
    raise AssertionError("job did not finish in time")


def test_job_store_runs_svtk_command(tmp_path):
    store = JobStore(tmp_path)
    config = tmp_path / "spatial-vtk.yaml"
    config.write_text("project:\n  root_dir: .\n", encoding="utf-8")
    job = store.start(["config", "find", "--config", str(config)], label="find config")
    finished = _wait_for(store, job.job_id)
    assert finished.status == "succeeded", store.log(job.job_id)
    assert str(config) in store.log(job.job_id)
    assert [item.job_id for item in store.list()] == [job.job_id]


def test_job_store_reports_failure(tmp_path):
    store = JobStore(tmp_path)
    job = store.start(["call", "spatial_vtk.no_such_function"])
    finished = _wait_for(store, job.job_id)
    assert finished.status == "failed"
    assert finished.returncode not in (None, 0)


def test_job_store_cancel(tmp_path):
    import subprocess

    from spatial_vtk.gui.jobs import Job

    store = JobStore(tmp_path)
    process = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        job = Job(job_id="manual", argv=["sleep"], label="sleep", cwd=str(tmp_path), created_at="now", pid=process.pid)
        (store.root / job.job_id).mkdir()
        store._write(job)
        assert store.get("manual").status == "running"
        assert store.cancel("manual")
        assert process.wait(timeout=10) == -15
        assert not store.cancel("manual")
    finally:
        if process.poll() is None:
            process.kill()


def test_write_slurm_script(tmp_path):
    path = write_slurm_script(
        ["metrics", "run", "--config", "my project.yaml"],
        tmp_path / "run.sbatch",
        job_name="svtk-metrics",
        time="02:00:00",
        partition="main",
        cpus=8,
        mem="16G",
        setup_lines=["module load conda"],
    )
    text = Path(path).read_text(encoding="utf-8")
    assert text.startswith("#!/bin/bash")
    assert "#SBATCH --job-name=svtk-metrics" in text
    assert "#SBATCH --cpus-per-task=8" in text
    assert "module load conda" in text
    assert "svtk metrics run --config 'my project.yaml'" in text


def test_write_slurm_script_rejects_unsafe_values(tmp_path):
    with pytest.raises(ValueError):
        write_slurm_script(["config", "find"], tmp_path / "bad.sbatch", job_name="x\n#SBATCH --account=other")


# --- drawing -----------------------------------------------------------------

POLYGON = {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[-118.5, 34.0], [-118.0, 34.0], [-118.0, 34.4], [-118.5, 34.4], [-118.5, 34.0]]]}}
LINE = {"type": "Feature", "properties": {}, "geometry": {"type": "LineString", "coordinates": [[-118.5, 34.0], [-117.5, 34.0]]}}


def test_drawn_region_properties():
    collection = drawn_features_to_collection([POLYGON], feature_type="region", names=["San Fernando Valley"])
    (feature,) = collection["features"]
    props = feature["properties"]
    assert props["name"] == "San Fernando Valley"
    assert props["feature_type"] == "region"
    assert props["short_name"]
    assert props["source"] == "svtk-gui"


def test_corridor_buffer_has_requested_width():
    collection = drawn_features_to_collection([LINE], feature_type="corridor", corridor_width_km=20)
    (feature,) = collection["features"]
    polygon = shape(feature["geometry"])
    assert polygon.geom_type == "Polygon"
    minx, miny, maxx, maxy = polygon.bounds
    width_km = Geod(ellps="WGS84").inv(-118.0, miny, -118.0, maxy)[2] / 1000
    assert width_km == pytest.approx(20, rel=0.02)
    # Flat caps: the corridor does not extend past the line's ends.
    assert minx == pytest.approx(-118.5, abs=0.01)
    assert maxx == pytest.approx(-117.5, abs=0.01)


def test_lines_without_width_become_annotations():
    collection = drawn_features_to_collection([LINE], feature_type="corridor")
    assert collection["features"][0]["properties"]["feature_type"] == "annotation"


def test_buffer_rejects_bad_width():
    from shapely.geometry import LineString

    with pytest.raises(ValueError):
        buffer_line_km(LineString([(0, 0), (1, 0)]), 0)


def test_save_merges_by_name_and_loads(tmp_path):
    path = tmp_path / "regions.geojson"
    first = drawn_features_to_collection([POLYGON], names=["A"])
    save_feature_collection(first, path)
    second = drawn_features_to_collection([POLYGON, POLYGON], names=["A", "B"])
    save_feature_collection(second, path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert sorted(item["properties"]["name"] for item in saved["features"]) == ["A", "B"]
    assert sorted(check_geojson_for_spatial_vtk(path)) == ["A", "B"]


def test_runner_module_is_importable():
    import importlib

    assert importlib.import_module("spatial_vtk.gui.runner")
    assert sys.executable


def test_repeated_table_options_parse_on_every_command():
    """``--table`` used ``default=()``, which argparse cannot append to."""

    parser = build_parser()
    tree = command_tree(parser)
    checked = 0
    for path, sub in tree.items():
        options = {option for action in sub._actions for option in action.option_strings}
        if "--table" not in options:
            continue
        required = [action for action in sub._actions if action.required and action.option_strings and action.option_strings[0] != "--table"]
        argv = list(path)
        for action in required:
            argv.extend([action.option_strings[0], "x.csv"])
        positionals = [action for action in sub._actions if not action.option_strings and action.nargs not in ("?", "*")]
        argv.extend("x" for _ in positionals)
        namespace = parser.parse_args([*argv, "--table", "a=1.csv", "--table", "b=2.csv"])
        assert namespace.table == ["a=1.csv", "b=2.csv"]
        checked += 1
    assert checked > 1
