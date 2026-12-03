"""Smoke tests that render every workbench page with Streamlit's AppTest."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("streamlit")
pytest.importorskip("streamlit_folium")
from streamlit.testing.v1 import AppTest  # noqa: E402

from spatial_vtk.gui import app_entrypoint  # noqa: E402
from spatial_vtk.gui import project as gui_project  # noqa: E402

PAGES = ["setup", "prepare", "qc", "metrics", "spatial", "regions-step", "figures", "dashboards", "regions", "files", "jobs"]


def _render_page(page_name: str) -> None:
    from spatial_vtk.gui import app, guide

    import streamlit as st

    app._apply_pending()
    app.PAGES.clear()
    names = ["setup", *[step.key for step in guide.STEPS], "figures", "dashboards", "draw", "files", "jobs"]
    for name in names:
        app.PAGES[name] = st.Page(lambda: None, title=name, url_path=name)
    step_key = "regions" if page_name == "regions-step" else page_name
    if step_key in guide.STEP_BY_KEY and page_name != "regions":
        app.make_step_page(guide.STEP_BY_KEY[step_key])()
    else:
        {"setup": app.page_setup, "figures": app.page_figures, "dashboards": app.page_dashboards, "regions": app.page_regions, "files": app.page_files, "jobs": app.page_jobs}[page_name]()


@pytest.fixture
def project(tmp_path, monkeypatch):
    stations = tmp_path / "stations.csv"
    pd.DataFrame({"station": ["AAA", "BBB"], "lat": [34.0, 34.5], "lon": [-118.0, -117.5]}).to_csv(stations, index=False)
    events = tmp_path / "events.csv"
    pd.DataFrame({"event_id": ["ev1"], "event_lat": [34.2], "event_lon": [-117.8]}).to_csv(events, index=False)
    (tmp_path / "observed").mkdir()
    text = gui_project.render_config(
        name="app test",
        root_dir=tmp_path,
        inputs={
            "station_metadata": str(stations),
            "event_metadata": str(events),
            "observed_template": str(tmp_path / "observed" / "{event_id}" / "{station}.npz"),
            "synthetic_template": str(tmp_path / "observed" / "{model}" / "{event_id}" / "{station}.npz"),
        },
        bounds=(-119.0, -117.0, 33.5, 35.0),
    )
    config_path = gui_project.write_config(tmp_path / "spatial_vtk_config.yaml", text)
    monkeypatch.setenv("SVTK_GUI_CONFIG", str(config_path))
    monkeypatch.delenv("SVTK_GUI_RUN_SCENARIO", raising=False)
    monkeypatch.setenv("SVTK_GUI_WORKSPACE", str(tmp_path))
    return tmp_path


def _text(at: AppTest) -> str:
    return "\n".join(str(element.value) for element in [*at.markdown, *at.caption, *at.title, *at.header, *at.subheader])


def test_workbench_starts_on_setup_without_a_project(tmp_path, monkeypatch):
    monkeypatch.delenv("SVTK_GUI_CONFIG", raising=False)
    monkeypatch.setenv("SVTK_GUI_WORKSPACE", str(tmp_path))
    at = AppTest.from_file(str(app_entrypoint()), default_timeout=120)
    at.run()
    assert not at.exception, [item.value for item in at.exception]
    assert "Project setup" in _text(at)
    assert any(tab.label == "Start a new project" for tab in at.tabs)


def test_workbench_opens_a_project(project):
    at = AppTest.from_file(str(app_entrypoint()), default_timeout=120)
    at.run()
    assert not at.exception, [item.value for item in at.exception]
    text = _text(at)
    assert "What to do next" in text
    assert str(project / "stations.csv") in text


@pytest.mark.parametrize("page_name", PAGES)
def test_workbench_page_renders(project, page_name):
    at = AppTest.from_function(_render_page, args=(page_name,), default_timeout=120)
    at.run()
    assert not at.exception, [item.value for item in at.exception]


@pytest.mark.parametrize("page_name", ["prepare", "figures", "dashboards", "regions", "files"])
def test_pages_ask_for_a_project_when_none_is_open(tmp_path, monkeypatch, page_name):
    monkeypatch.delenv("SVTK_GUI_CONFIG", raising=False)
    monkeypatch.setenv("SVTK_GUI_WORKSPACE", str(tmp_path))
    at = AppTest.from_function(_render_page, args=(page_name,), default_timeout=120)
    at.run()
    assert not at.exception, [item.value for item in at.exception]
    assert any("No project is open" in str(item.value) for item in at.warning)


def test_step_page_shows_full_paths_and_plain_language(project):
    at = AppTest.from_function(_render_page, args=("prepare",), default_timeout=120)
    at.run()
    assert not at.exception, [item.value for item in at.exception]
    text = _text(at)
    assert "Clean up the station list" in text
    assert str(project / "stations.csv") in text
    assert str(Path(project) / "outputs" / "tables" / "prepared_stations.csv") in text
    run_buttons = [button for button in at.button if button.label == "Run"]
    assert run_buttons and not run_buttons[0].disabled
    # The record-list task waits for the cleaned lists, so its Run button is off.
    assert any(button.disabled for button in run_buttons)


def test_advanced_settings_show_the_command(project):
    at = AppTest.from_function(_render_page, args=("prepare",), default_timeout=120)
    at.run()
    at.toggle(key="task.prepare_stations.advanced").set_value(True).run()
    assert not at.exception, [item.value for item in at.exception]
    assert any("svtk io prepare-stations" in str(block.value) for block in at.code)
