"""Tests that keep the guided-workflow catalog in step with the real CLI."""

from __future__ import annotations

import argparse
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from spatial_vtk.cli import build_parser
from spatial_vtk.gui import files as gui_files
from spatial_vtk.gui import guide
from spatial_vtk.gui import project as gui_project
from spatial_vtk.gui.forms import command_tree

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_CONFIG = REPO_ROOT / "data" / "examples" / "configuration" / "example_spatial_vtk_config.yaml"


@pytest.fixture(scope="module")
def tree():
    return command_tree(build_parser())


@pytest.fixture
def project(tmp_path):
    """A small project written by the setup wizard's own code."""

    stations = tmp_path / "stations.csv"
    pd.DataFrame({"station": ["AAA", "BBB"], "network": ["CI", "CI"], "lat": [34.0, 34.5], "lon": [-118.0, -117.5]}).to_csv(stations, index=False)
    events = tmp_path / "events.csv"
    pd.DataFrame({"event_id": ["ev1"], "event_lat": [34.2], "event_lon": [-117.8], "depth_km": [8.0], "magnitude": [4.5]}).to_csv(events, index=False)
    (tmp_path / "observed" / "ev1").mkdir(parents=True)
    (tmp_path / "synthetics" / "model_a" / "ev1").mkdir(parents=True)
    text = gui_project.render_config(
        name="test project",
        root_dir=tmp_path,
        inputs={
            "station_metadata": str(stations),
            "event_metadata": str(events),
            "observed_template": str(tmp_path / "observed" / "{event_id}" / "{station}.npz"),
            "synthetic_template": str(tmp_path / "synthetics" / "{model}" / "{event_id}" / "{station}.npz"),
        },
        bounds=(-119.0, -117.0, 33.5, 35.0),
        models=["model_a"],
    )
    config_path = gui_project.write_config(tmp_path / "spatial_vtk_config.yaml", text)
    return config_path, gui_project.load_project(config_path)


# --- catalog matches the CLI -------------------------------------------------


def test_step_and_task_keys_are_unique():
    assert [step.number for step in guide.STEPS] == list(range(1, len(guide.STEPS) + 1))
    keys = [task.key for step in guide.STEPS for task in step.tasks]
    assert len(keys) == len(set(keys))
    assert all("," not in key for key in keys)


def test_every_task_command_exists_and_accepts_project_arguments(tree):
    for task in guide.TASK_BY_KEY.values():
        for command in task.commands:
            assert command.path in tree, f"{task.key}: unknown command {' '.join(command.path)}"
            options = {option for action in tree[command.path]._actions for option in action.option_strings}
            assert {"--config", "--run-scenario"} <= options, task.key
            for item in command.args:
                if item.startswith("--"):
                    assert item in options, f"{task.key}: {item} is not an option of {' '.join(command.path)}"
            for flag, _source in command.file_args:
                assert flag in options, f"{task.key}: {flag}"


def test_every_task_option_matches_its_parser_action(tree):
    for task in guide.TASK_BY_KEY.values():
        for option in task.options:
            parser = tree[task.commands[option.command].path]
            actions = [action for action in parser._actions if option.flag in action.option_strings]
            assert actions, f"{task.key}: {option.flag} is not an option of its command"
            action = actions[0]
            is_flag = isinstance(action, (argparse._StoreTrueAction, argparse.BooleanOptionalAction))
            assert is_flag == (option.kind == "bool"), f"{task.key}: {option.flag}"
            if option.kind == "multi":
                assert isinstance(action, argparse._AppendAction), f"{task.key}: {option.flag}"


def test_default_task_commands_parse(project):
    config_path, cfg = project
    parser = build_parser()
    for task in guide.TASK_BY_KEY.values():
        for argv in guide.build_task_commands(task, config_path=config_path, run_scenario="quick", cfg=cfg):
            namespace = parser.parse_args(argv)
            assert namespace.config == str(config_path)
            assert namespace.run_scenario == "quick"


def test_every_output_reference_is_registered(project):
    _config_path, cfg = project
    from spatial_vtk.config import configured_output_registry_frame

    registry = configured_output_registry_frame(cfg=cfg, include_paths=False)
    known = {(str(row.kind), str(row.key)) for row in registry.itertuples()}
    for task in guide.TASK_BY_KEY.values():
        for ref in (*task.reads, *task.creates):
            kind, _, rest = ref.source.partition(":")
            if kind == "output":
                output_kind, _, key = rest.partition(":")
                assert (output_kind, key) in known, f"{task.key}: {ref.source}"
            resolved = guide.resolve_ref(ref, cfg)
            assert resolved.display, f"{task.key}: {ref.source} did not resolve"


def test_figure_options_offer_values_from_the_input_table(project, tmp_path):
    _config_path, cfg = project
    table = tmp_path / "metrics_long.parquet"
    pd.DataFrame(
        {
            "station": ["AAA", "BBB", "AAA"],
            "metric": ["PGA", "PGV", "PGA"],
            "passband": ["1-2 sec", "2-3 sec", "1-2 sec"],
            "model": ["model_a", "model_a", "model_b"],
            "component": ["Z", "R", "Z"],
            "log2_residual": [0.1, -0.2, 0.3],
            "distance_km": [10.0, 20.0, 30.0],
        }
    ).to_parquet(table)

    def choices(dest, **kwargs):
        return guide.figure_option_choices(dest, table=table, cfg=cfg, **kwargs)

    assert choices("metric") == ["PGA", "PGV"]
    assert choices("passband") == ["1-2 sec", "2-3 sec"]
    assert choices("model") == ["model_a", "model_b"]
    assert choices("components") == ["R", "Z"]
    assert choices("value_col") == ["log2_residual", "distance_km"]
    assert "station" in choices("group_col") and "station" not in choices("y_col")
    assert choices("dep")[:2] == ["PGA", "PGV"]
    assert choices("compare_to", selected={"indep": "station"}) == ["AAA", "BBB"]
    assert choices("fit") == ["linear", "lowess"]
    assert choices("title") is None
    # Before the table exists there is nothing to choose, never a free-text box.
    assert guide.figure_option_choices("metric", table=None, cfg=cfg) == []
    assert guide.figure_option_choices("value_col", table=None, cfg=cfg) == []
    assert guide.figure_option_choices("model", table=None, cfg=cfg) == ["model_a"]


def test_every_common_figure_option_is_a_dropdown_or_deliberately_free(project):
    import spatial_vtk.cli as cli

    _config_path, cfg = project
    for dest in cli.COMMON_FIGURE_OPTION_KEYS - {"connect_points"}:
        result = guide.figure_option_choices(dest, table=None, cfg=cfg)
        assert result is not None or dest in guide.FIGURE_FREE_OPTIONS, dest


def test_figures_only_offer_options_their_function_accepts():
    import spatial_vtk.cli as cli

    accepted = guide.accepted_figure_options(cli.METRICS_PLOT_COMMANDS["example-metric-pairs"].function)
    assert accepted is not None
    assert "metric" not in accepted and "model" not in accepted
    assert guide.accepted_figure_options("spatial_vtk.no_such.function") is None


def test_command_options_have_known_choices(project):
    _config_path, cfg = project
    assert "amplitude" in guide.command_option_choices("metric_group", cfg)
    assert "PGA" in guide.command_option_choices("metric", cfg)
    assert guide.command_option_choices("passband", cfg) == ["1-2", "2-3", "3-5"]
    assert guide.command_option_choices("model", cfg) == ["model_a"]
    assert guide.command_option_choices("output_mode", cfg)[-1] == "full"
    assert guide.command_option_choices("figure_output", cfg) is None


def test_guided_maps_ask_for_the_imagery_basemap():
    for key in ("context_map", "station_bias_map", "corridor_map"):
        args = guide.TASK_BY_KEY[key].commands[0].args
        assert args[-4:] == ("--basemap", "true", "--basemap-source", "Esri.WorldImagery"), key


def test_figure_families_exist_in_cli(tree):
    for _title, prefix, _what in guide.FIGURE_FAMILIES:
        assert any(path[: len(prefix)] == prefix for path in tree), prefix
    assert guide.figure_title("qc-drop-cause") == "QC drop cause"
    assert guide.figure_title("station-event-context") == "Station event context"


# --- resolving files and status ----------------------------------------------


def test_inputs_resolve_to_full_paths(project):
    _config_path, cfg = project
    stations = guide.resolve_ref(guide.STATIONS_IN, cfg)
    assert stations.exists and stations.path.is_absolute()
    observed = guide.resolve_ref(guide.OBSERVED_IN, cfg)
    assert observed.is_pattern and observed.exists
    assert observed.display.endswith("{event_id}/{station}.npz")
    regions = guide.resolve_ref(guide.REGIONS_IN, cfg)
    assert not regions.exists and regions.path is None
    assert regions.display == "Not set in your config"


def test_task_status_follows_files_and_jobs(project):
    _config_path, cfg = project
    stations_task = guide.TASK_BY_KEY["prepare_stations"]
    records_task = guide.TASK_BY_KEY["prepare_records"]
    assert guide.task_status(stations_task, cfg).state == "ready"
    blocked = guide.task_status(records_task, cfg)
    assert blocked.state == "blocked"
    assert "Cleaned station list" in blocked.missing
    assert guide.task_status(stations_task, cfg, SimpleNamespace(status="running")).state == "running"
    assert guide.task_status(stations_task, cfg, SimpleNamespace(status="failed", created_at="2020-01-01T00:00:00+00:00")).state == "failed"

    output = guide.resolve_ref(guide.STATIONS, cfg).path
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("station,lat,lon\nAAA,34,-118\n", encoding="utf-8")
    assert guide.task_status(stations_task, cfg).state == "done"
    # A failure earlier than the output file does not hide a good result...
    assert guide.task_status(stations_task, cfg, SimpleNamespace(status="failed", created_at="2020-01-01T00:00:00+00:00")).state == "done"
    # ...but a failed run that started after the file was written does.
    assert guide.task_status(stations_task, cfg, SimpleNamespace(status="failed", created_at="2999-01-01T00:00:00+00:00")).state == "failed"
    assert guide.step_progress(guide.STEP_BY_KEY["prepare"], cfg)[0] == 1
    step, task = guide.next_task(cfg)
    assert (step.key, task.key) == ("prepare", "prepare_events")


def test_option_arguments(project):
    _config_path, cfg = project
    assert guide.option_args(guide.Option("--overwrite", "x", kind="bool"), True) == ["--overwrite"]
    assert guide.option_args(guide.Option("--overwrite", "x", kind="bool"), False) == []
    assert guide.option_args(guide.Option("--metric", "x", kind="multi"), ["PGA", "PGV"]) == ["--metric", "PGA", "--metric", "PGV"]
    assert guide.option_args(guide.Option("--bounds", "x"), "  ") == []
    assert guide.project_choices("bounds", cfg) == ["study_area"]
    assert guide.project_choices("models", cfg) == ["model_a"]
    assert guide.project_choices("residuals", cfg) == ["log2_residual"]
    assert guide.project_choices("scores", cfg) == ["anderson_2004_gof"]
    outputs = guide.TASK_BY_KEY["metric_outputs"]
    assert all(option.kind == "choice" for option in outputs.options)
    built = guide.build_task_commands(outputs, config_path="c.yaml", run_scenario=None, cfg=cfg)[0]
    assert built[built.index("--residual-column") + 1] == "log2_residual"
    assert built[built.index("--score-column") + 1] == "anderson_2004_gof"
    task = guide.TASK_BY_KEY["context_map"]
    argv = guide.build_task_commands(task, config_path="c.yaml", run_scenario=None, cfg=cfg)[0]
    assert argv[:3] == ["visualize", "context", "station-event-context"]
    assert argv[argv.index("--bounds") + 1] == "study_area"
    assert "--run-scenario" not in argv


# --- project setup -----------------------------------------------------------


def test_check_input_explains_problems(tmp_path):
    spec = gui_project.INPUT_BY_KEY["station_metadata"]
    assert gui_project.check_input(spec, "")[0] == "empty"
    assert gui_project.check_input(spec, tmp_path / "nope.csv")[0] == "error"
    bad = tmp_path / "bad.csv"
    pd.DataFrame({"name": ["a"], "x": [1.0]}).to_csv(bad, index=False)
    level, message = gui_project.check_input(spec, bad)
    assert level == "warning" and "station" in message and "lat" in message
    good = tmp_path / "good.csv"
    pd.DataFrame({"Station": ["a"], "Latitude": [1.0], "Longitude": [2.0]}).to_csv(good, index=False)
    assert gui_project.check_input(spec, good)[0] == "ok"
    waveforms = gui_project.INPUT_BY_KEY["observed_template"]
    assert gui_project.check_input(waveforms, str(tmp_path / "{event_id}" / "{station}.mseed"))[0] == "ok"
    assert gui_project.check_input(waveforms, str(tmp_path / "missing" / "{event_id}" / "{station}.mseed"))[0] == "error"


def test_suggest_waveform_pattern():
    assert gui_project.suggest_waveform_pattern("/data/obs/ev1/AAA.mseed", event_ids=["ev1"], stations=["AAA"]) == "/data/obs/{event_id}/{station}.mseed"
    assert gui_project.suggest_waveform_pattern("/data/syn/model_a/ev1/CI.AAA.sac", event_ids=["ev1"], stations=["AAA"], models=["model_a"]) == "/data/syn/{model}/{event_id}/CI.{station}.sac"
    assert gui_project.suggest_waveform_pattern("/data/obs/ev9/XYZ.npz") == "/data/obs/{event_id}/{station}.npz"


def test_new_project_config_loads_and_suggests_bounds(project, tmp_path):
    config_path, cfg = project
    assert cfg.section("project")["name"] == "test project"
    assert guide.map_areas(cfg)["study_area"] == (-119.0, -117.0, 33.5, 35.0)
    assert gui_project.suggest_bounds(tmp_path / "stations.csv") == (-118.25, -117.25, 33.75, 34.75)
    with pytest.raises(FileExistsError):
        gui_project.write_config(config_path, config_path.read_text(encoding="utf-8"))
    with pytest.raises(ValueError):
        gui_project.write_config(config_path, "project: [not, a, mapping", overwrite=True)
    assert gui_project.load_project(config_path) is not None


# --- file browser ------------------------------------------------------------


def test_list_directory_and_columns(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / ".hidden").mkdir()
    pd.DataFrame({"a": [1], "b": [2]}).to_csv(tmp_path / "t.csv", index=False)
    pd.DataFrame({"a": [1], "c": [2]}).to_parquet(tmp_path / "t.parquet")
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    folders, entries, truncated = gui_files.list_directory(tmp_path, suffixes=gui_files.TABLE_SUFFIXES)
    assert [item.name for item in folders] == ["sub"]
    assert [item.name for item in entries] == ["t.csv", "t.parquet"]
    assert not truncated and all(item.path.is_absolute() for item in entries)
    assert gui_files.table_columns(tmp_path / "t.parquet") == ["a", "c"]
    assert gui_files.missing_column_groups(["A", "b"], [("a",), ("lat", "latitude")]) == ["lat (accepted names: lat, latitude)"]
    assert gui_files.start_folder(tmp_path / "sub" / "missing" / "{event_id}") == (tmp_path / "sub").resolve()


# --- the metric inventory fix the guided workflow depends on -------------------


def test_metric_inventories_use_source_type_when_source_holds_a_path():
    from spatial_vtk.metrics.workflow.inventory import _metric_inventories_from_trace_metadata_frame

    metadata = pd.DataFrame(
        {
            "event_id": ["ev1", "ev1"],
            "source": ["/data/obs/ev1/AAA.pkl", "/data/syn/ev1/AAA.pkl"],
            "source_type": ["observed", "synthetic"],
            "station": ["AAA", "AAA"],
            "component": ["Z", "Z"],
            "input_file": ["/raw/obs.npz", "/raw/syn.npz"],
            "output_file": ["/data/obs/ev1/AAA.pkl", "/data/syn/ev1/AAA.pkl"],
        }
    )
    observed, synthetic = _metric_inventories_from_trace_metadata_frame(metadata, synthetic_model="model_a")
    assert len(observed) == 1 and len(synthetic) == 1


@pytest.mark.skipif(not EXAMPLE_CONFIG.is_file(), reason="example project not available")
def test_example_project_inputs_resolve():
    cfg = gui_project.load_project(EXAMPLE_CONFIG, "tutorial")
    for ref in (guide.STATIONS_IN, guide.EVENTS_IN, guide.RECORDS_IN, guide.REGIONS_IN):
        resolved = guide.resolve_ref(ref, cfg)
        assert resolved.exists, resolved.display
    assert "tutorial" in gui_project.scenario_names(EXAMPLE_CONFIG)
