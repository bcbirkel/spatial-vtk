"""Smoke tests that render every workbench page with Streamlit's AppTest."""

from __future__ import annotations

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from spatial_vtk.gui import app_entrypoint  # noqa: E402

PAGES = [
    "page_project",
    "step:ingest",
    "step:qc",
    "step:metrics",
    "page_spatial",
    "step:figures",
    "page_regions",
    "page_explore",
    "page_jobs",
]


def _render_page(page_name: str, workspace: str) -> None:
    import os

    os.environ["SVTK_GUI_WORKSPACE"] = workspace
    from spatial_vtk.gui import app
    from spatial_vtk.gui.workflow import WORKFLOW_STEPS

    if page_name.startswith("step:"):
        key = page_name.split(":", 1)[1]
        step = next(item for item in WORKFLOW_STEPS if item.key == key)
        app.make_step_page(step)()
    else:
        getattr(app, page_name)()


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    (tmp_path / "spatial-vtk.yaml").write_text("project:\n  root_dir: .\n", encoding="utf-8")
    monkeypatch.setenv("SVTK_GUI_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("SVTK_GUI_CONFIG", raising=False)
    return tmp_path


def test_workbench_main_renders(workspace):
    at = AppTest.from_file(str(app_entrypoint()), default_timeout=60)
    at.run()
    assert not at.exception, [item.value for item in at.exception]


@pytest.mark.parametrize("page_name", PAGES)
def test_workbench_page_renders(workspace, page_name):
    at = AppTest.from_function(_render_page, args=(page_name, str(workspace)), default_timeout=60)
    at.run()
    assert not at.exception, [item.value for item in at.exception]


def _by_label(elements, prefix):
    return next(item for item in elements if item.label.startswith(prefix))


def test_ingest_form_runs_job_and_writes_slurm_script(workspace):
    import time

    import pandas as pd

    from spatial_vtk.gui.jobs import JobStore

    pd.DataFrame({"stationcode": ["sta1"], "station_latitude": [34.0], "station_longitude": [-118.0]}).to_csv(workspace / "stations.csv", index=False)
    at = AppTest.from_function(_render_page, args=("step:ingest", str(workspace)), default_timeout=60)
    at.run()
    _by_label(at.text_input, "Input").input("stations.csv")
    _by_label(at.text_input, "Output").input("prepared/stations.csv")
    at.run()
    assert [item.value for item in at.code] == ["svtk io prepare-stations --input stations.csv --output prepared/stations.csv"]

    _by_label(at.button, "Write script").click().run()
    script = workspace / "slurm" / "io-prepare-stations.sbatch"
    assert script.exists()
    assert "svtk io prepare-stations --input stations.csv" in script.read_text(encoding="utf-8")

    _by_label(at.button, "Run in background").click().run()
    assert not at.exception
    store = JobStore(workspace)
    (job,) = store.list()
    deadline = time.time() + 60
    while store.get(job.job_id).status == "running" and time.time() < deadline:
        time.sleep(0.2)
    assert store.get(job.job_id).status == "succeeded", store.log(job.job_id)
    assert (workspace / "prepared" / "stations.csv").exists()


def test_explore_page_embeds_existing_dashboards(workspace):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from test_streamlit_dashboard_apps import _metric_rows, _qc_rows

    from spatial_vtk.visualize.dashboard.tables import build_dashboard_summaries

    _qc_rows().to_csv(workspace / "trace_summary.csv", index=False)
    summary_root = workspace / "dashboard_summaries"
    summary_root.mkdir()
    for name, frame in build_dashboard_summaries(_metric_rows(), hex_dist=10.0, hex_az=45.0).items():
        frame.to_parquet(summary_root / f"{name}.parquet")

    for view, state in (("QC dashboard", {"explore.trace_summary": "trace_summary.csv"}), ("Metrics dashboard", {"explore.summary_root": "dashboard_summaries"})):
        at = AppTest.from_function(_render_page, args=("page_explore", str(workspace)), default_timeout=60)
        at.session_state["explore.view"] = view
        for key, value in state.items():
            at.session_state[key] = value
        at.run()
        assert not at.exception, (view, [item.value for item in at.exception])
        assert not at.error, (view, [item.value for item in at.error])
        assert len(at.sidebar.children) > 0, view
