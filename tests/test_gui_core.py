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

from spatial_vtk.cli import build_parser
from spatial_vtk.gui.drawing import (
    buffer_line_km,
    check_geojson_for_spatial_vtk,
    drawn_features_to_collection,
    save_feature_collection,
)
from spatial_vtk.gui.forms import build_argv, command_tree, fields_for_parser, format_command
from spatial_vtk.gui.jobs import JobStore, write_slurm_script


# --- forms -----------------------------------------------------------------


def test_command_tree_covers_cli():
    tree = command_tree(build_parser())
    assert ("io", "prepare-stations") in tree
    assert ("metrics", "plan") in tree
    assert ("map", "spatial", "station-bias") in tree


def test_build_argv_round_trips_through_parser():
    parser = build_parser()
    tree = command_tree(parser)
    path = ("metrics", "run-batch")
    fields = fields_for_parser(tree[path])
    argv = build_argv(path, fields, {"batch_index": 3, "config": "project.yaml"})
    namespace = parser.parse_args(argv)
    assert namespace.batch_index == 3
    assert namespace.config.endswith("project.yaml")
    assert format_command(argv).startswith("svtk metrics run-batch")


def test_build_argv_reports_missing_required_fields():
    tree = command_tree(build_parser())
    fields = fields_for_parser(tree[("metrics", "run-batch")])
    with pytest.raises(ValueError, match="Fill in the required fields"):
        build_argv(("metrics", "run-batch"), fields, {})


def test_every_command_builds_a_form():
    for sub in command_tree(build_parser()).values():
        fields_for_parser(sub)


def test_gui_command_is_registered():
    namespace = build_parser().parse_args(["gui", "--config", "project.yaml", "--run-scenario", "tutorial", "--port", "8600", "--no-show"])
    assert namespace.config.endswith("project.yaml")
    assert namespace.run_scenario == "tutorial"
    assert namespace.port == 8600
    assert namespace.address == "127.0.0.1"
    assert namespace.no_show is True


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


def test_job_store_runs_commands_in_order_and_stops_on_failure(tmp_path):
    store = JobStore(tmp_path)
    job = store.start(commands=[["--version"], ["no-such-command"], ["--version"]], label="chain", task="a,b")
    finished = _wait_for(store, job.job_id)
    assert finished.status == "failed"
    assert finished.current == 1
    log = store.log(job.job_id)
    assert log.count("$ svtk") == 2
    assert store.latest_for_task("a,b").job_id == job.job_id


def test_write_slurm_script_with_several_commands(tmp_path):
    path = write_slurm_script(["qc", "build"], tmp_path / "run.sbatch", commands=[["qc", "build"], ["qc", "summaries"]])
    text = path.read_text(encoding="utf-8")
    assert text.index("svtk qc build") < text.index("svtk qc summaries")


def test_runner_module_is_importable():
    import importlib

    assert importlib.import_module("spatial_vtk.gui.runner")
    assert sys.executable
