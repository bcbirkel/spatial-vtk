from __future__ import annotations

import ast
import functools
import inspect
import importlib
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import textwrap


@functools.lru_cache(maxsize=256)
def _flat_cached(text: str) -> str:
    return " ".join(text.split())


def _flat(text: object) -> str:
    """Collapse whitespace so docs assertions survive line rewrapping."""

    return _flat_cached(str(text))


def _first_list_table_after_marker(text: str, marker: str) -> str:
    """Return the first reStructuredText list table after a section marker."""

    rest = text.split(marker, 1)[1].split(".. list-table::", 1)[1]
    lines = [".. list-table::"] + rest.splitlines()
    table_lines: list[str] = []
    table_started = False
    for line in lines:
        if line.startswith(".. list-table::") or line.startswith("   ") or not line.strip():
            table_lines.append(line)
            table_started = True
        elif table_started:
            break
    return "\n".join(table_lines)


def _public_helper_names_from_list_table(table_text: str) -> set[str]:
    """Extract helper names from the first column of a docs list table."""

    names: set[str] = set()
    lines = table_text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        if re.match(r"\s+\* - ``", line):
            cell = line
            index += 1
            while index < len(lines) and re.match(r"\s+``", lines[index]):
                cell += " " + lines[index].strip()
                index += 1
            for raw_name in re.findall(r"``([^`]+)``", cell):
                for part in re.split(r"\s+and\s+|,\s*", raw_name):
                    name = part.strip()
                    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
                        names.add(name)
        else:
            index += 1
    return names


def _environment_dependency_names(environment_text: str) -> set[str]:
    """Return normalized dependency package names from ``svtk_environment.yaml``."""

    dependency_text = environment_text.split("dependencies:", maxsplit=1)[1]
    names: set[str] = set()
    for raw_line in dependency_text.splitlines():
        line = raw_line.strip()
        if not line.startswith("- "):
            continue
        dependency = line.removeprefix("- ").strip()
        if not dependency or dependency == "pip" or dependency.startswith("python"):
            continue
        name = re.split(r"[<>=!~\s]", dependency, maxsplit=1)[0].strip().lower()
        if name:
            names.add(name)
    return names


def _validation_checker_dependency_names(groups: tuple[str, ...]) -> set[str]:
    """Return environment-package names required by the validation checker."""

    root = pathlib.Path(__file__).resolve().parents[1]
    checker_path = root / "tools" / "check_validation_environment.py"
    spec = importlib.util.spec_from_file_location("svtk_validation_checker_for_env_contract", checker_path)
    assert spec is not None
    checker = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = checker
    spec.loader.exec_module(checker)

    label_to_environment_name = {
        "IPython": "ipython",
        "PyYAML": "pyyaml",
        "scikit-learn": "scikit-learn",
        "spatial_vtk": None,
        "sphinx-rtd-theme": "sphinx-rtd-theme",
    }
    names: set[str] = set()
    for group in checker.normalize_groups(groups):
        for requirement in checker.MODULE_GROUPS[group]:
            mapped = label_to_environment_name.get(requirement.label, requirement.label.lower())
            if mapped is not None:
                names.add(mapped)
    return names


def test_public_imports():
    import spatial_vtk
    from spatial_vtk.config import (
        NotebookFigureRenderGate,
        abbreviate_model,
        configured_output_registry_frame,
        configured_output_registry_preview_frame,
        display_notebook_step_result,
        display_output_table_previews,
        notebook_step_result_frame,
        render_notebook_figure,
        run_notebook_step_if_needed,
    )
    from spatial_vtk.metrics import (
        METRIC_NAMES,
        StandardMetricWorkflowOutputResult,
        amplitude_spectrum,
        calculate_metrics_for_pairs,
        compute_metrics_pair,
        load_standard_metric_workflow_outputs,
        metric_batch_merge_readiness_from_config,
        metric_inventories_readiness_from_config,
        metric_manifest_readiness_from_config,
        metric_manifest_batch_status,
        metric_outputs_readiness_from_config,
        metric_slurm_submission_readiness,
        metric_slurm_submission_readiness_from_config,
        metric_workflow_output_input_columns,
    )
    from spatial_vtk.metrics.plot import (
        MetricFigureContext,
        MetricFigureSuiteResult,
        StandardMetricDiagnosticFigureResult,
        metric_plot_input_summary_frame,
        metric_rows_for_metrics,
        write_large_run_metric_figure_suite_from_notebook_settings,
        write_standard_metric_diagnostic_figures,
        write_station_metric_map_from_notebook_settings,
    )
    from spatial_vtk.io import (
        MetricPlan,
        MetadataPreparationResult,
        RecordCoverageWorkflowResult,
        StandardIngestWorkflowOutputResult,
        WaveformPreprocessingSummaryResult,
        load_configured_input_paths,
        load_configured_input_tables,
        OutputGroup,
        event_display_label,
        event_ids_from_records,
        event_label_preview_frame,
        event_rows_for_records,
        first_nonempty_table_value,
        inspect_synthetic_format,
        load_standard_ingest_workflow_outputs,
        metadata_tables_readiness_from_config,
        output_group,
        parquet_table_columns,
        parquet_table_row_count,
        prepare_metadata_tables_from_config,
        preprocessing_readiness_from_config,
        prepare_station_metadata,
        record_coverage_readiness_from_config,
        resolve_model_aliases,
        table_columns,
        table_row_count,
    )
    from spatial_vtk.qc import (
        StandardQCInputResult,
        StandardQCWorkflowOutputResult,
        load_standard_qc_inputs,
        load_standard_qc_workflow_outputs,
        load_trace_inventory_lookup,
        qc_checkpoint_status_frame,
        qc_inventory_readiness_from_config,
        qc_overlap_readiness_from_config,
        qc_summary_readiness_from_config,
        slurm_settings_from_config,
    )
    from spatial_vtk.qc.build import slurm_settings_from_config as build_slurm_settings_from_config
    from spatial_vtk.spatial import (
        annotate_points_with_geojson,
        build_station_edge_corridors,
        classify_paths_with_geojson,
        corridor_record_pair_frame,
        corridor_record_preview_frame,
        event_station_records_matching_pairs,
        geojson_matched_record_frame,
        geojson_polygon_preview_table,
        geojson_metric_region_frame,
        geojson_metric_subset_frame,
        run_boundary_corridor_workflow_from_config,
        boundary_corridor_readiness_from_config,
        geojson_region_summary_readiness_from_config,
        load_standard_additional_plotting_output_status,
        load_standard_additional_plotting_inputs,
        load_standard_geojson_workflow_output_status,
        load_standard_geojson_plotting_inputs,
        load_standard_spatial_workflow_output_status,
        load_standard_spatial_workflow_outputs,
        run_geojson_region_summary_workflow_from_config,
        run_spatial_derived_outputs_workflow_from_config,
        run_spatial_statistics_workflow_from_config,
        spatial_derived_outputs_readiness_from_config,
        StandardSpatialProductSummaryResult,
        spatial_correlation_preview_frame,
        spatial_metric_product_frames,
        spatial_metric_product_summary_frame,
        spatial_metric_table_frame,
        spatial_pca_product_frames,
        spatial_summary_readiness_from_config,
        spatial_workflow_failure_frame,
        station_bias_preview_frame,
        StandardSpatialWorkflowOutputResult,
        StandardSpatialWorkflowOutputStatusResult,
        summarize_standard_spatial_products,
    )
    from spatial_vtk.visualize.dashboard import (
        DashboardDatasetPreparationResult,
        build_dashboard_summaries,
        dashboard_readiness_summary_frame,
        display_dashboard_preparation_result,
        launch_configured_dashboards_from_notebook_settings,
        launch_configured_metrics_dashboard,
        launch_configured_qc_dashboard,
        load_filtered_dashboard_summary_table,
        prepare_configured_dashboard_datasets_from_notebook_settings,
        preview_dashboard_summary_tables,
    )
    from spatial_vtk.spatial.map import add_contextily_basemap, plot_corridor_map, plot_event_residual_map
    from spatial_vtk.spatial.plot import (
        SpatialFigureSuiteResult,
        SpatialSummaryFigureResult,
        StandardAdditionalPlottingFigureResult,
        StandardAdditionalPlottingInputResult,
        StandardAdditionalPlottingOutputStatusResult,
        StandardGeoJSONCorridorFigureResult,
        StandardGeoJSONFigureResult,
        StandardGeoJSONPlottingInputResult,
        StandardGeoJSONWorkflowOutputStatusResult,
        StandardSpatialDiagnosticFigureResult,
        StandardSpatialMapFigureResult,
        build_categorical_comparison_table,
        prepare_spatial_figure_context_from_notebook_settings,
        write_standard_additional_plotting_figures,
        write_standard_geojson_corridor_figures,
        write_standard_geojson_region_figures,
        write_standard_spatial_diagnostic_figures,
        write_standard_spatial_map_figures,
        write_large_run_spatial_figure_suite_from_notebook_settings,
        write_large_run_spatial_summary_figures_from_outputs,
    )
    from spatial_vtk.visualize.context import plot_distance_amplitude_diagnostics, plot_station_event_context, plot_study_domain_map
    from spatial_vtk.visualize.record_sections import plot_observed_synthetic_record_section, plot_record_section

    assert spatial_vtk.__version__
    assert "C1" in METRIC_NAMES
    assert callable(NotebookFigureRenderGate)
    assert callable(SpatialFigureSuiteResult)
    assert callable(StandardAdditionalPlottingFigureResult)
    assert callable(StandardAdditionalPlottingInputResult)
    assert callable(StandardAdditionalPlottingOutputStatusResult)
    assert callable(build_categorical_comparison_table)
    assert callable(load_standard_additional_plotting_output_status)
    assert callable(load_standard_additional_plotting_inputs)
    assert callable(write_standard_additional_plotting_figures)
    assert callable(StandardGeoJSONCorridorFigureResult)
    assert callable(write_standard_geojson_corridor_figures)
    assert callable(StandardGeoJSONFigureResult)
    assert callable(StandardGeoJSONPlottingInputResult)
    assert callable(StandardGeoJSONWorkflowOutputStatusResult)
    assert callable(load_standard_geojson_workflow_output_status)
    assert callable(load_standard_geojson_plotting_inputs)
    assert callable(write_standard_geojson_region_figures)
    assert callable(write_large_run_spatial_figure_suite_from_notebook_settings)
    assert callable(abbreviate_model)
    assert callable(configured_output_registry_frame)
    assert callable(configured_output_registry_preview_frame)
    assert callable(display_notebook_step_result)
    assert callable(display_output_table_previews)
    assert callable(notebook_step_result_frame)
    assert callable(render_notebook_figure)
    assert callable(run_notebook_step_if_needed)
    assert callable(MetricPlan)
    assert callable(amplitude_spectrum)
    assert callable(calculate_metrics_for_pairs)
    assert callable(compute_metrics_pair)
    assert callable(StandardMetricWorkflowOutputResult)
    assert callable(load_standard_metric_workflow_outputs)
    assert callable(metric_batch_merge_readiness_from_config)
    assert callable(metric_manifest_batch_status)
    assert callable(metric_outputs_readiness_from_config)
    assert callable(metric_inventories_readiness_from_config)
    assert callable(metric_manifest_readiness_from_config)
    assert callable(metric_slurm_submission_readiness)
    assert callable(metric_slurm_submission_readiness_from_config)
    assert callable(metric_workflow_output_input_columns)
    assert callable(MetricFigureContext.from_frame)
    assert callable(MetricFigureSuiteResult)
    assert callable(metric_plot_input_summary_frame)
    assert callable(metric_rows_for_metrics)
    assert callable(write_large_run_metric_figure_suite_from_notebook_settings)
    assert callable(StandardMetricDiagnosticFigureResult)
    assert callable(write_standard_metric_diagnostic_figures)
    assert callable(write_station_metric_map_from_notebook_settings)
    assert callable(inspect_synthetic_format)
    assert callable(StandardIngestWorkflowOutputResult)
    assert callable(MetadataPreparationResult)
    assert callable(RecordCoverageWorkflowResult)
    assert callable(WaveformPreprocessingSummaryResult)
    assert callable(load_configured_input_paths)
    assert callable(load_configured_input_tables)
    assert callable(load_standard_ingest_workflow_outputs)
    assert callable(metadata_tables_readiness_from_config)
    assert callable(event_display_label)
    assert callable(event_ids_from_records)
    assert callable(event_label_preview_frame)
    assert callable(event_rows_for_records)
    assert callable(first_nonempty_table_value)
    assert callable(output_group)
    assert callable(OutputGroup)
    assert callable(parquet_table_columns)
    assert callable(parquet_table_row_count)
    assert callable(table_columns)
    assert callable(table_row_count)
    assert callable(prepare_metadata_tables_from_config)
    assert callable(preprocessing_readiness_from_config)
    assert callable(prepare_station_metadata)
    assert callable(record_coverage_readiness_from_config)
    assert callable(resolve_model_aliases)
    assert callable(load_trace_inventory_lookup)
    assert callable(StandardQCInputResult)
    assert callable(StandardQCWorkflowOutputResult)
    assert callable(load_standard_qc_inputs)
    assert callable(load_standard_qc_workflow_outputs)
    assert callable(qc_checkpoint_status_frame)
    assert callable(qc_inventory_readiness_from_config)
    assert callable(qc_overlap_readiness_from_config)
    assert callable(qc_summary_readiness_from_config)
    assert callable(slurm_settings_from_config)
    assert callable(build_slurm_settings_from_config)
    assert callable(run_boundary_corridor_workflow_from_config)
    assert callable(boundary_corridor_readiness_from_config)
    assert callable(geojson_region_summary_readiness_from_config)
    assert callable(load_standard_spatial_workflow_output_status)
    assert callable(load_standard_spatial_workflow_outputs)
    assert callable(run_geojson_region_summary_workflow_from_config)
    assert callable(run_spatial_derived_outputs_workflow_from_config)
    assert callable(run_spatial_statistics_workflow_from_config)
    assert callable(spatial_derived_outputs_readiness_from_config)
    assert callable(StandardSpatialProductSummaryResult)
    assert callable(StandardSpatialWorkflowOutputResult)
    assert callable(StandardSpatialWorkflowOutputStatusResult)
    assert callable(corridor_record_preview_frame)
    assert callable(corridor_record_pair_frame)
    assert callable(event_station_records_matching_pairs)
    assert callable(geojson_matched_record_frame)
    assert callable(spatial_correlation_preview_frame)
    assert callable(spatial_metric_product_frames)
    assert callable(spatial_metric_product_summary_frame)
    assert callable(spatial_metric_table_frame)
    assert callable(spatial_pca_product_frames)
    assert callable(spatial_summary_readiness_from_config)
    assert callable(spatial_workflow_failure_frame)
    assert callable(station_bias_preview_frame)
    assert callable(summarize_standard_spatial_products)
    assert callable(annotate_points_with_geojson)
    assert callable(build_station_edge_corridors)
    assert callable(classify_paths_with_geojson)
    assert callable(SpatialSummaryFigureResult)
    assert callable(StandardSpatialDiagnosticFigureResult)
    assert callable(StandardSpatialMapFigureResult)
    assert callable(prepare_spatial_figure_context_from_notebook_settings)
    assert callable(write_standard_spatial_diagnostic_figures)
    assert callable(write_standard_spatial_map_figures)
    assert callable(write_large_run_spatial_summary_figures_from_outputs)
    assert callable(geojson_polygon_preview_table)
    assert callable(geojson_metric_region_frame)
    assert callable(geojson_metric_subset_frame)
    assert inspect.isclass(DashboardDatasetPreparationResult)
    assert callable(build_dashboard_summaries)
    assert callable(dashboard_readiness_summary_frame)
    assert callable(launch_configured_dashboards_from_notebook_settings)
    assert callable(launch_configured_metrics_dashboard)
    assert callable(launch_configured_qc_dashboard)
    assert callable(load_filtered_dashboard_summary_table)
    assert callable(prepare_configured_dashboard_datasets_from_notebook_settings)
    assert callable(display_dashboard_preparation_result)
    assert callable(preview_dashboard_summary_tables)
    assert callable(add_contextily_basemap)
    assert callable(plot_corridor_map)
    assert callable(plot_event_residual_map)
    assert callable(plot_distance_amplitude_diagnostics)
    assert callable(plot_observed_synthetic_record_section)
    assert callable(plot_record_section)
    assert callable(plot_station_event_context)
    assert callable(plot_study_domain_map)


def test_cli_parser_builds_without_optional_runtime_dependencies():
    """CLI help/reference generation should not import pandas or PyYAML."""

    root = pathlib.Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(root / "src")
    result = subprocess.run(
        [
            sys.executable,
            "-S",
            "-c",
            "from spatial_vtk.cli import build_parser; build_parser(); print('ok')",
        ],
        cwd=root,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_slurm_entry_modules_import_without_site_packages():
    """Slurm script entry modules should import before optional packages are installed."""

    root = pathlib.Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(root / "src")
    code = textwrap.dedent(
        """
        import importlib
        for name in (
            "spatial_vtk.metrics.workflow.slurm",
            "spatial_vtk.qc.build.slurm",
        ):
            importlib.import_module(name)
        print("ok")
        """
    )
    result = subprocess.run(
        [sys.executable, "-S", "-c", code],
        cwd=root,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_public_package_discovery_excludes_legacy_namespace():
    pyproject = pathlib.Path(__file__).resolve().parents[1] / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    legacy_namespace = "validation" + "_toolkit"
    assert 'include = ["spatial_vtk*"]' in text
    assert legacy_namespace not in text
    assert not (pyproject.parent / "src" / legacy_namespace).exists()


def test_private_agent_planning_files_are_ignored_for_public_release():
    """Local agent notes and private planning files should stay out of public commits."""

    root = pathlib.Path(__file__).resolve().parents[1]
    gitignore = (root / ".gitignore").read_text(encoding="utf-8")
    checklist = (root / "RELEASE_CHECKLIST.md").read_text(encoding="utf-8")
    plan_stem = "plan"
    for snippet in (
        "AGENTS.md",
        ".agents/",
        ".codex/",
        f"EXEC{plan_stem}.md",
        f"exec{plan_stem}.md",
        f"*_exec{plan_stem}.md",
    ):
        assert snippet in gitignore
    assert "private planning files" in checklist
    assert "repository ignore rules cover those\nprivate working files" in checklist
    assert f"exec{plan_stem}" not in checklist.lower()


def test_release_checklist_exists_and_matches_public_validation_gates():
    """The public release checklist should name the current validation gates."""

    root = pathlib.Path(__file__).resolve().parents[1]
    checklist_path = root / "RELEASE_CHECKLIST.md"
    agents_path = root / "AGENTS.md"
    agents = agents_path.read_text(encoding="utf-8") if agents_path.exists() else ""
    text = checklist_path.read_text(encoding="utf-8")

    if agents:
        assert "RELEASE_CHECKLIST.md" in agents
        for snippet in (
            'python -m pip install -e ".[validation,docs,dashboard,notebooks,waveforms]"',
            "python tools/check_validation_environment.py --groups release",
            "python tools/execute_tutorial_notebooks.py --preflight-only --include-large-run",
            "python tools/execute_tutorial_notebooks.py --runtime-check-only --include-large-run",
        ):
            assert snippet in agents
        assert 'python -m pip install -e ".[validation,docs,dashboard,waveforms]"' not in agents
    for snippet in (
        'python -m pip install -e ".[validation,docs,dashboard,notebooks,waveforms]"',
        "git diff --check",
        "python tools/check_validation_environment.py --groups release",
        "python -m pytest -q",
        "PYTHONPYCACHEPREFIX=/tmp/svtk_pycache python -m compileall -q src tests tools",
        "PYTHONPATH=src python tools/generate_cli_reference.py --check",
        "MPLCONFIGDIR=/tmp/mplconfig_svtk python tools/execute_tutorial_notebooks.py --preflight-only --include-large-run",
        "python tools/execute_tutorial_notebooks.py --preflight-only --include-large-run",
        "MPLCONFIGDIR=/tmp/mplconfig_svtk python tools/execute_tutorial_notebooks.py --runtime-check-only --include-large-run",
        "python tools/execute_tutorial_notebooks.py --runtime-check-only --include-large-run",
        "MPLCONFIGDIR=/tmp/mplconfig_svtk python tools/execute_tutorial_notebooks.py --clean --include-large-run",
        "python tools/execute_tutorial_notebooks.py --clean --include-large-run",
        "python -m sphinx -W -b html docs docs/_build/html",
        "python -m build --sdist --wheel",
        "python -m twine check dist/*",
        "svtk plot metrics list",
        "svtk map spatial list",
        "svtk dashboard status --help",
    ):
        assert snippet in text
    assert "/pro" + "ject" not in text
    assert "jvi" + "dale" not in text
    assert "CA" + "RC" not in text
    assert "Use Python 3.10 through 3.13" in text
    assert "Python 3.10, 3.11, or 3.12" not in text


def test_readme_install_guidance_names_supported_python_range():
    """First-run README install guidance should match the package Python range."""

    root = pathlib.Path(__file__).resolve().parents[1]
    readme = (root / "README.md").read_text(encoding="utf-8")
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert 'requires-python = ">=3.10,<3.14"' in pyproject
    assert "Use Python 3.10 through 3.13." in readme
    assert "Python 3.14 is not currently supported" in readme


def test_package_python_classifiers_and_ci_match_supported_range():
    """Package metadata and CI should exercise the declared Python range."""

    root = pathlib.Path(__file__).resolve().parents[1]
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    ci = (root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert 'requires-python = ">=3.10,<3.14"' in pyproject
    for minor in ("3.10", "3.11", "3.12", "3.13"):
        assert f'"Programming Language :: Python :: {minor}"' in pyproject
        assert f'"{minor}"' in ci
    assert '"Programming Language :: Python :: 3.14"' not in pyproject
    assert '"3.14"' not in ci


def test_public_workflows_check_generated_cli_reference():
    """Public CI should fail when generated CLI reference pages are stale."""

    root = pathlib.Path(__file__).resolve().parents[1]
    workflows = {
        workflow_name: (root / ".github" / "workflows" / workflow_name).read_text(encoding="utf-8")
        for workflow_name in ("ci.yml", "docs.yml")
    }
    assert "Check patch whitespace" in workflows["ci.yml"]
    assert "git diff --check" in workflows["ci.yml"]
    for text in workflows.values():
        assert "Check generated CLI reference" in text
        assert "PYTHONPATH=src python tools/generate_cli_reference.py --check" in text
        assert "git diff --exit-code docs/reference/cli docs/reference/cli_api.rst" not in text
    assert workflows["ci.yml"].count("Check generated CLI reference") >= 2
    assert "Build docs with warnings as errors" in workflows["ci.yml"]
    assert '      - "tools/generate_cli_reference.py"' in workflows["docs.yml"]
    assert '      - "tools/check_validation_environment.py"' in workflows["docs.yml"]


def test_ci_wheel_inspection_matches_release_packaging_gate():
    """CI should enforce the same wheel-content guardrails as the release checklist."""

    root = pathlib.Path(__file__).resolve().parents[1]
    ci = (root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    checklist = (root / "RELEASE_CHECKLIST.md").read_text(encoding="utf-8")

    for text in (ci, checklist):
        assert 'required = ["spatial_vtk/config/default_outputs.yaml"]' in text
        assert 'forbidden_prefixes = ("data/", "docs/", "tests/", "tools/", "outputs/")' in text
        assert "Wheel is missing required file" in text
        assert "Wheel contains repository-only content." in text
        assert "Wheel contains generated files or notebooks." in text
        assert "zipfile.ZipFile" in text
    assert "Wheel unexpectedly contains docs." not in ci
    assert "Wheel unexpectedly contains notebooks." not in ci


def test_cli_reference_generator_has_no_write_check_mode():
    """The CLI reference generator should support help and no-write checks."""

    root = pathlib.Path(__file__).resolve().parents[1]
    generator = (root / "tools" / "generate_cli_reference.py").read_text(encoding="utf-8")

    assert "arg_parser = argparse.ArgumentParser" in generator
    assert '"--check"' in generator
    assert "def _check_cli_reference" in generator
    assert "Check whether generated CLI reference files are current without rewriting them." in generator


def test_public_release_files_avoid_private_paths_and_cluster_notes():
    """Published docs, notebooks, and package files should not contain private run details."""

    root = pathlib.Path(__file__).resolve().parents[1]
    text_paths = [
        root / "README.md",
        root / "RELEASE_CHECKLIST.md",
        root / "pyproject.toml",
        root / "svtk_environment.yaml",
        *list((root / ".github" / "workflows").rglob("*.yml")),
        *list((root / "src").rglob("*.py")),
        *list((root / "tools").rglob("*.py")),
        *list((root / "docs").rglob("*.rst")),
        *list((root / "docs").rglob("*.md")),
        *list((root / "docs" / "examples").rglob("*.py")),
    ]
    notebook_paths = list((root / "docs" / "examples").rglob("*.ipynb"))
    texts: list[str] = []
    for path in text_paths:
        if "_build" not in path.parts:
            texts.append(path.read_text(encoding="utf-8"))
    for path in notebook_paths:
        notebook = json.loads(path.read_text(encoding="utf-8"))
        for cell in notebook.get("cells", []):
            texts.append("".join(cell.get("source", [])))
    text = "\n".join(texts)
    forbidden = (
        "/pro" + "ject2",
        "jvi" + "dale",
        "CA" + "RC",
        "ca" + "rc",
        "hpc" + ".usc",
        "on" + "demand",
        "vscode" + "-remote",
        "/Users/",
    )
    matches = [token for token in forbidden if token in text]
    assert not matches, f"Public release files contain private/local tokens: {matches}"


def test_changelog_dated_sections_use_bulleted_entries():
    """Dated changelog sections should stay scannable as bullet lists."""

    changelog_path = pathlib.Path(__file__).resolve().parents[1] / "docs" / "changelog.rst"
    lines = changelog_path.read_text(encoding="utf-8").splitlines()
    date_heading = re.compile(r"^20\d{2}-\d{2}-\d{2}$")
    topic_bullet = re.compile(r"^- \*\*.+\*\* \*\(.+\)\*$")

    in_dated_section = False
    topic_open = False
    current_entry_has_detail_bullet = False
    current_entry_detail_count = 0
    previous_line_was_detail = False
    violations: list[str] = []
    max_detail_bullets = 10
    for line_number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        if date_heading.match(stripped):
            if in_dated_section and topic_open and not current_entry_has_detail_bullet:
                violations.append(f"{line_number}: previous changelog entry has no detail bullets")
            if topic_open and current_entry_detail_count > max_detail_bullets:
                violations.append(
                    f"{line_number}: previous changelog entry has {current_entry_detail_count} detail bullets; "
                    f"split entries above {max_detail_bullets}"
                )
            in_dated_section = True
            topic_open = False
            current_entry_has_detail_bullet = False
            current_entry_detail_count = 0
            previous_line_was_detail = False
            continue
        if in_dated_section and stripped == "Future Work":
            if topic_open and not current_entry_has_detail_bullet:
                violations.append(f"{line_number}: previous changelog entry has no detail bullets")
            if topic_open and current_entry_detail_count > max_detail_bullets:
                violations.append(
                    f"{line_number}: previous changelog entry has {current_entry_detail_count} detail bullets; "
                    f"split entries above {max_detail_bullets}"
                )
            in_dated_section = False
            continue
        if set(stripped) <= {"-"}:
            continue
        if not in_dated_section:
            continue
        if line.startswith("- "):
            if topic_open and not current_entry_has_detail_bullet:
                violations.append(f"{line_number}: previous changelog entry has no detail bullets")
            if topic_open and current_entry_detail_count > max_detail_bullets:
                violations.append(
                    f"{line_number}: previous changelog entry has {current_entry_detail_count} detail bullets; "
                    f"split entries above {max_detail_bullets}"
                )
            if not topic_bullet.match(line):
                violations.append(
                    f"{line_number}: top-level changelog bullets must include a topic and status: {line}"
                )
            topic_open = True
            current_entry_has_detail_bullet = False
            current_entry_detail_count = 0
            previous_line_was_detail = False
            continue
        if line.startswith("  - "):
            current_entry_has_detail_bullet = True
            current_entry_detail_count += 1
            previous_line_was_detail = True
            continue
        if line.startswith("    ") and previous_line_was_detail:
            continue
        if line.startswith("  "):
            violations.append(f"{line_number}: changelog entry details must use nested bullets: {line}")
            previous_line_was_detail = False
            continue
        violations.append(f"{line_number}: {line}")
        previous_line_was_detail = False

    if in_dated_section and topic_open and not current_entry_has_detail_bullet:
        violations.append("EOF: previous changelog entry has no detail bullets")
    if in_dated_section and topic_open and current_entry_detail_count > max_detail_bullets:
        violations.append(
            f"EOF: previous changelog entry has {current_entry_detail_count} detail bullets; "
            f"split entries above {max_detail_bullets}"
        )

    assert not violations, "Changelog dated entries must be bullets:\n" + "\n".join(violations)


def test_public_package_entry_points_keep_optional_imports_lazy():
    """Package entry points should not import heavy plotting/QC modules on inspection."""

    root = pathlib.Path(__file__).resolve().parents[1]
    launch_source = (root / "src" / "spatial_vtk" / "visualize" / "dashboard" / "launch.py").read_text(
        encoding="utf-8"
    )
    assert not re.search(r"^from spatial_vtk\.config\b", launch_source, re.MULTILINE)
    assert not re.search(r"^import spatial_vtk\.config\b", launch_source, re.MULTILINE)

    env = dict(os.environ)
    src_path = str(root / "src")
    env["PYTHONPATH"] = src_path if not env.get("PYTHONPATH") else f"{src_path}{os.pathsep}{env['PYTHONPATH']}"
    code = textwrap.dedent(
        """
        import sys

        import spatial_vtk.config
        import spatial_vtk.qc
        import spatial_vtk.qc.build
        import spatial_vtk.io
        import spatial_vtk.metrics.workflow
        import spatial_vtk.spatial
        import spatial_vtk.spatial.calculate
        import spatial_vtk.spatial.map
        import spatial_vtk.spatial.plot
        import spatial_vtk.visualize
        import spatial_vtk.visualize.context
        import spatial_vtk.visualize.qc
        import spatial_vtk.visualize.dashboard
        import spatial_vtk.visualize.waveforms

        forbidden_after_package_import = {
            "pandas",
            "numpy",
            "yaml",
            "spatial_vtk.config.compute",
            "spatial_vtk.config.metrics",
            "spatial_vtk.config.notebook",
            "spatial_vtk.config.outputs",
            "spatial_vtk.config.runtime",
            "spatial_vtk.metrics.workflow.configured",
            "spatial_vtk.metrics.workflow.execution",
            "spatial_vtk.metrics.workflow.outputs",
            "spatial_vtk.metrics.workflow.tasks",
            "spatial_vtk.io.metadata",
            "spatial_vtk.io.preprocessing",
            "spatial_vtk.io.tables",
            "spatial_vtk.io.waveforms",
            "spatial_vtk.io.workflows",
            "spatial_vtk.qc.build.inventory",
            "spatial_vtk.spatial.calculate.workflow",
            "spatial_vtk.spatial.map.metrics",
            "spatial_vtk.spatial.plot.large_run",
            "spatial_vtk.visualize.context.figures",
            "spatial_vtk.visualize.context.maps",
            "spatial_vtk.visualize.figure_io",
            "spatial_vtk.visualize.qc.retention",
            "spatial_vtk.visualize.qc.samples",
            "spatial_vtk.visualize.dashboard.charts",
            "spatial_vtk.visualize.dashboard.maps",
            "spatial_vtk.visualize.dashboard.streamlit_metrics",
            "spatial_vtk.visualize.dashboard.streamlit_qc",
            "spatial_vtk.visualize.waveforms.comparison",
            "spatial_vtk.visualize.waveforms.overlays",
            "spatial_vtk.visualize.waveforms.radial_sections",
            "spatial_vtk.visualize.waveforms.record_sections",
            "spatial_vtk.visualize.waveforms.station_event",
        }
        loaded = forbidden_after_package_import & set(sys.modules)
        if loaded:
            raise SystemExit(f"unexpected eager imports: {sorted(loaded)}")

        from spatial_vtk.config import abbreviate_model, display_label, metric_display_name
        from spatial_vtk.qc import load_trace_inventory_lookup, slurm_settings_from_config
        from spatial_vtk.io import OutputGroup, output_status_rows
        from spatial_vtk.metrics import StandardMetricWorkflowOutputResult, load_standard_metric_workflow_outputs
        from spatial_vtk.visualize import (
            dashboard_chart_columns_or_message,
            dashboard_empty_rows_message,
            dashboard_metric_dataset_readiness_frame,
            dashboard_missing_columns_message,
            dashboard_output_readiness,
            dashboard_output_status_frame,
            dashboard_qc_trace_readiness_frame,
            dashboard_readiness_summary_frame,
            dashboard_summary_table_contracts,
            dashboard_summary_table_paths,
            dashboard_value_columns_or_message,
            display_dashboard_output_previews,
            display_dashboard_preparation_result,
            filter_dashboard_metrics,
            filter_qc_dashboard_rows,
            launch_configured_dashboards_from_notebook_settings,
            load_dashboard_summary_tables,
            load_filtered_dashboard_summary_table,
            preview_dashboard_summary_tables,
        )
        from spatial_vtk.visualize.dashboard import (
            dashboard_readiness_summary_frame as dashboard_package_readiness_summary_frame,
            launch_configured_metrics_dashboard,
        )

        assert abbreviate_model.__module__ == "spatial_vtk.config.naming"
        assert display_label.__module__ == "spatial_vtk.config.labels"
        assert metric_display_name.__module__ == "spatial_vtk.config.labels"
        assert display_label("log2_residual") == "log2(observed / synthetic)"
        assert StandardMetricWorkflowOutputResult.__module__ == "spatial_vtk.metrics.workflow.standard"
        assert load_standard_metric_workflow_outputs.__module__ == "spatial_vtk.metrics.workflow.standard"
        assert OutputGroup.__module__ == "spatial_vtk.io.output_paths"
        assert output_status_rows.__module__ == "spatial_vtk.io.output_paths"
        assert load_trace_inventory_lookup.__module__ == "spatial_vtk.qc.build.filtering"
        assert slurm_settings_from_config.__module__ == "spatial_vtk.qc.build.slurm"
        assert dashboard_output_readiness.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert dashboard_output_status_frame.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert dashboard_metric_dataset_readiness_frame.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert dashboard_qc_trace_readiness_frame.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert dashboard_readiness_summary_frame.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert dashboard_summary_table_contracts.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert dashboard_summary_table_paths.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert dashboard_empty_rows_message.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert dashboard_missing_columns_message.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert dashboard_chart_columns_or_message.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert dashboard_value_columns_or_message.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert load_dashboard_summary_tables.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert load_filtered_dashboard_summary_table.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert filter_dashboard_metrics.__module__ == "spatial_vtk.visualize.dashboard.filters"
        assert filter_qc_dashboard_rows.__module__ == "spatial_vtk.visualize.dashboard.filters"
        assert dashboard_package_readiness_summary_frame.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert display_dashboard_output_previews.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert display_dashboard_preparation_result.__module__ == "spatial_vtk.visualize.dashboard.export"
        assert launch_configured_dashboards_from_notebook_settings.__module__ == "spatial_vtk.visualize.dashboard.launch"
        assert launch_configured_metrics_dashboard.__module__ == "spatial_vtk.visualize.dashboard.launch"
        assert preview_dashboard_summary_tables.__module__ == "spatial_vtk.visualize.dashboard.contracts"
        assert callable(dashboard_output_readiness)
        assert callable(dashboard_output_status_frame)
        assert callable(dashboard_readiness_summary_frame)
        assert callable(dashboard_package_readiness_summary_frame)
        assert callable(display_dashboard_output_previews)
        assert callable(display_dashboard_preparation_result)
        assert callable(launch_configured_dashboards_from_notebook_settings)
        assert callable(preview_dashboard_summary_tables)
        assert "spatial_vtk.visualize.dashboard.contracts" not in sys.modules

        forbidden_after_light_import = {
            "pandas",
            "numpy",
            "yaml",
            "spatial_vtk.config.compute",
            "spatial_vtk.config.metrics",
            "spatial_vtk.config.notebook",
            "spatial_vtk.config.outputs",
            "spatial_vtk.config.runtime",
            "spatial_vtk.metrics.workflow.configured",
            "spatial_vtk.metrics.workflow.execution",
            "spatial_vtk.metrics.workflow.outputs",
            "spatial_vtk.metrics.workflow.tasks",
            "spatial_vtk.io.metadata",
            "spatial_vtk.io.preprocessing",
            "spatial_vtk.io.tables",
            "spatial_vtk.io.waveforms",
            "spatial_vtk.io.workflows",
            "spatial_vtk.qc.build.inventory",
            "spatial_vtk.spatial.map.metrics",
            "spatial_vtk.spatial.plot.large_run",
            "spatial_vtk.visualize.context.figures",
            "spatial_vtk.visualize.context.maps",
            "spatial_vtk.visualize.figure_io",
            "spatial_vtk.visualize.qc.retention",
            "spatial_vtk.visualize.qc.samples",
            "spatial_vtk.visualize.dashboard.charts",
            "spatial_vtk.visualize.dashboard.maps",
            "spatial_vtk.visualize.dashboard.streamlit_metrics",
            "spatial_vtk.visualize.dashboard.streamlit_qc",
            "spatial_vtk.visualize.waveforms.comparison",
            "spatial_vtk.visualize.waveforms.overlays",
            "spatial_vtk.visualize.waveforms.radial_sections",
            "spatial_vtk.visualize.waveforms.record_sections",
            "spatial_vtk.visualize.waveforms.station_event",
        }
        loaded = forbidden_after_light_import & set(sys.modules)
        if loaded:
            raise SystemExit(f"unexpected eager imports after light helpers: {sorted(loaded)}")

        # Spatial workflow, figure-sidecar, and QC-overview helpers live in
        # pandas-backed modules; resolve them only after the light-helper check.
        from spatial_vtk.visualize import (
            add_figure_family_sidecar_status,
            figure_family_sidecar_summary,
            figure_sidecar_status_frame,
            read_figure_sidecar_metadata,
            write_figure_row_sidecar,
        )
        assert add_figure_family_sidecar_status.__module__ == "spatial_vtk.visualize.figure_sidecars"
        assert figure_family_sidecar_summary.__module__ == "spatial_vtk.visualize.figure_sidecars"
        assert figure_sidecar_status_frame.__module__ == "spatial_vtk.visualize.figure_sidecars"
        assert read_figure_sidecar_metadata.__module__ == "spatial_vtk.visualize.figure_sidecars"
        assert write_figure_row_sidecar.__module__ == "spatial_vtk.visualize.figure_sidecars"
        from spatial_vtk.visualize.qc import load_trace_qc_summary
        assert load_trace_qc_summary.__module__ == "spatial_vtk.visualize.qc.overview"
        from spatial_vtk.spatial import run_spatial_statistics_workflow
        from spatial_vtk.spatial.calculate import load_standard_spatial_workflow_output_status
        assert run_spatial_statistics_workflow.__module__ == "spatial_vtk.spatial.calculate.workflow"
        assert load_standard_spatial_workflow_output_status.__module__ == "spatial_vtk.spatial.calculate.workflow"
        """
    )
    subprocess.run([sys.executable, "-c", code], cwd=root, env=env, check=True)


def test_notebook_and_waveform_extras_include_runtime_dependencies():
    root = pathlib.Path(__file__).resolve().parents[1]
    pyproject = root / "pyproject.toml"
    environment = root / "svtk_environment.yaml"
    text = pyproject.read_text(encoding="utf-8")
    environment_text = environment.read_text(encoding="utf-8")
    assert 'requires-python = ">=3.10,<3.14"' in text
    assert '"ipykernel>=' in text
    assert '"ipython>=' in text
    assert '"nbclient>=' in text
    assert '"nbformat>=' in text
    assert '"gmprocess>=' in text
    for dependency in ("ipykernel", "ipython", "nbclient", "nbformat"):
        assert f"  - {dependency}" in environment_text


def test_tutorial_runtime_modules_are_installable_from_declared_extras():
    """The tutorial runtime preflight should not check undeclared dependencies."""

    root = pathlib.Path(__file__).resolve().parents[1]
    pyproject_text = (root / "pyproject.toml").read_text(encoding="utf-8")
    executor_path = root / "tools" / "execute_tutorial_notebooks.py"
    spec = importlib.util.spec_from_file_location("svtk_tutorial_executor", executor_path)
    assert spec is not None
    executor = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(executor)

    requirement_fragments = {
        "branca": '"branca>=',
        "contextily": '"contextily>=',
        "folium": '"folium>=',
        "geopandas": '"geopandas>=',
        "gmprocess": '"gmprocess>=',
        "h5py": '"h5py>=',
        "IPython": '"ipython>=',
        "ipykernel": '"ipykernel>=',
        "matplotlib": '"matplotlib>=',
        "nbclient": '"nbclient>=',
        "nbformat": '"nbformat>=',
        "numpy": '"numpy>=',
        "obspy": '"obspy>=',
        "pandas": '"pandas>=',
        "phasenet": '"phasenet>=',
        "plotly": '"plotly>=',
        "pyarrow": '"pyarrow>=',
        "pyasdf": '"pyasdf>=',
        "pyproj": '"pyproj>=',
        "PyYAML": '"PyYAML>=',
        "rasterio": '"rasterio>=',
        "scikit-learn": '"scikit-learn>=',
        "scipy": '"scipy>=',
        "shapely": '"shapely>=',
        "spatial_vtk": None,
        "statsmodels": '"statsmodels>=',
        "streamlit": '"streamlit>=',
        "streamlit-folium": '"streamlit-folium>=',
    }
    missing_fragments = [
        label
        for label in executor.NOTEBOOK_RUNTIME_MODULES
        if requirement_fragments[label] is not None and requirement_fragments[label] not in pyproject_text
    ]
    assert not missing_fragments, f"Runtime modules missing from declared pip requirements: {missing_fragments}"


def test_large_run_metric_helpers_keep_matplotlib_lazy():
    """Large-run metric aggregation/status helpers should import without plotting deps."""

    root = pathlib.Path(__file__).resolve().parents[1]
    source_path = root / "src" / "spatial_vtk" / "metrics" / "plot" / "large_run.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))

    eager_matplotlib_imports: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            eager_matplotlib_imports.extend(alias.name for alias in node.names if alias.name.startswith("matplotlib"))
        elif isinstance(node, ast.ImportFrom) and str(node.module or "").startswith("matplotlib"):
            eager_matplotlib_imports.append(str(node.module))

    assert not eager_matplotlib_imports


def test_metric_waveform_cache_status_keeps_runner_lazy():
    """Metric cache status helpers should not import waveform readers until materialization."""

    root = pathlib.Path(__file__).resolve().parents[1]
    source_path = root / "src" / "spatial_vtk" / "metrics" / "workflow" / "cache.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))

    eager_imports: list[str] = []
    forbidden_modules = {
        "spatial_vtk.metrics.workflow.run",
        "spatial_vtk.io.waveforms",
    }
    for node in tree.body:
        if isinstance(node, ast.Import):
            eager_imports.extend(alias.name for alias in node.names if alias.name in forbidden_modules)
        elif isinstance(node, ast.ImportFrom) and str(node.module or "") in forbidden_modules:
            eager_imports.append(str(node.module))

    assert not eager_imports


def test_large_run_spatial_helpers_keep_matplotlib_lazy():
    """Large-run spatial status helpers should import without plotting deps."""

    root = pathlib.Path(__file__).resolve().parents[1]
    source_path = root / "src" / "spatial_vtk" / "spatial" / "plot" / "large_run.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))

    eager_matplotlib_imports: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            eager_matplotlib_imports.extend(alias.name for alias in node.names if alias.name.startswith("matplotlib"))
        elif isinstance(node, ast.ImportFrom) and str(node.module or "").startswith("matplotlib"):
            eager_matplotlib_imports.append(str(node.module))
        elif isinstance(node, ast.ImportFrom) and str(node.module or "") == "spatial_vtk.spatial.plot.metrics":
            eager_matplotlib_imports.append(str(node.module))
        elif isinstance(node, ast.ImportFrom) and str(node.module or "") in {
            "spatial_vtk.spatial.calculate",
            "spatial_vtk.spatial.calculate.geojson",
        }:
            eager_matplotlib_imports.append(str(node.module))

    assert not eager_matplotlib_imports


def test_spatial_workflow_status_keeps_optional_calculators_lazy():
    """Step 4 status helpers should not eagerly import heavy calculators."""

    root = pathlib.Path(__file__).resolve().parents[1]
    source_path = root / "src" / "spatial_vtk" / "spatial" / "calculate" / "workflow.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))

    heavy_modules = {
        "spatial_vtk.spatial.calculate.clustering",
        "spatial_vtk.spatial.calculate.correlation",
        "spatial_vtk.spatial.calculate.geology",
        "spatial_vtk.spatial.calculate.patterns",
        "spatial_vtk.spatial.calculate.pca",
    }
    eager_imports: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            eager_imports.extend(alias.name for alias in node.names if alias.name in heavy_modules)
        elif isinstance(node, ast.ImportFrom) and str(node.module or "") in heavy_modules:
            eager_imports.append(str(node.module))

    assert not eager_imports
    workflow_fn = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "run_spatial_statistics_workflow"
    )
    pre_checkpoint_imports: list[str] = []
    for node in workflow_fn.body:
        if isinstance(node, ast.For):
            break
        if isinstance(node, ast.Import):
            pre_checkpoint_imports.extend(alias.name for alias in node.names if alias.name in heavy_modules)
        elif isinstance(node, ast.ImportFrom) and str(node.module or "") in heavy_modules:
            pre_checkpoint_imports.append(str(node.module))

    assert not pre_checkpoint_imports


def test_dashboard_extra_names_dashboard_runtime_dependencies():
    """The advertised dashboard extra should not be empty package metadata."""

    root = pathlib.Path(__file__).resolve().parents[1]
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    dashboard_section = text.split("dashboard = [", maxsplit=1)[1].split("]", maxsplit=1)[0]

    for dependency in (
        '"branca>=',
        '"folium>=',
        '"plotly>=',
        '"streamlit>=',
        '"streamlit-folium>=',
    ):
        assert dependency in dashboard_section


def test_example_tutorial_scenario_uses_event_station_metric_overlap():
    """The public tutorial scenario should not plan metrics for event-only overlap."""

    root = pathlib.Path(__file__).resolve().parents[1]
    config_text = (root / "data" / "examples" / "configuration" / "example_spatial_vtk_config.yaml").read_text(
        encoding="utf-8"
    )
    tutorial_section = config_text.split("  tutorial:", maxsplit=1)[1].split("  quick_amplitude_check:", maxsplit=1)[0]

    assert "require_source_overlap: true" in tutorial_section
    assert "source_overlap_scope: event_station" in tutorial_section
    assert "source_overlap_scope: event\n" not in tutorial_section


def test_environment_file_covers_validation_checker_dependencies():
    """The public conda environment should cover checker-declared dependencies."""

    root = pathlib.Path(__file__).resolve().parents[1]
    environment_text = (root / "svtk_environment.yaml").read_text(encoding="utf-8")
    environment_dependencies = _environment_dependency_names(environment_text)
    checker_dependencies = _validation_checker_dependency_names(("release",))

    missing = sorted(checker_dependencies - environment_dependencies)
    assert not missing, f"svtk_environment.yaml is missing validation dependency declarations: {missing}"


def test_environment_file_covers_release_validation_tools():
    """The public conda environment should support documented local release checks."""

    root = pathlib.Path(__file__).resolve().parents[1]
    environment_text = (root / "svtk_environment.yaml").read_text(encoding="utf-8")
    checklist = (root / "RELEASE_CHECKLIST.md").read_text(encoding="utf-8")

    assert "python -m pytest -q" in checklist
    assert "python -m build --sdist --wheel" in checklist
    assert "python -m twine check dist/*" in checklist
    for dependency in ("build", "coverage", "pytest", "twine"):
        assert f"  - {dependency}" in environment_text or f"      - {dependency}" in environment_text


def test_environment_file_avoids_unused_sphinx_notebook_renderer():
    """The public conda environment should not advertise stale docs dependencies."""

    root = pathlib.Path(__file__).resolve().parents[1]
    environment_text = (root / "svtk_environment.yaml").read_text(encoding="utf-8")
    docs_conf_text = (root / "docs" / "conf.py").read_text(encoding="utf-8")

    assert "nbsphinx" not in docs_conf_text
    assert "  - nbsphinx" not in environment_text


def test_autodoc_fallback_parameter_docs_are_descriptive():
    """Generated API docs should not fall back to placeholder parameter text."""

    root = pathlib.Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("svtk_docs_conf", root / "docs" / "conf.py")
    assert spec is not None
    conf = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(conf)

    def parameter(name: str, default: object = inspect.Signature.empty) -> inspect.Parameter:
        return inspect.Parameter(name, inspect.Parameter.POSITIONAL_OR_KEYWORD, default=default)

    assert conf._parameter_description(parameter("input_path")).startswith("Explicit input table/file path or configured artifact path")
    assert "instead of hard-coding this path" in conf._parameter_description(parameter("input_path"))
    assert conf._parameter_description(parameter("input")).startswith("Explicit input table, figure source, or configured artifact key")
    assert "standard notebooks usually resolve" in conf._parameter_description(parameter("input"))
    assert conf._parameter_description(parameter("output")).startswith("Explicit output table, figure, manifest")
    assert "registered output path from the active config" in conf._parameter_description(parameter("output"))
    assert conf._parameter_description(parameter("output_path")).startswith("Explicit output table, figure, manifest")
    assert "workflow result objects resolve registered output paths" in conf._parameter_description(parameter("output_path"))
    assert conf._parameter_description(parameter("path")).startswith("Filesystem path, registered artifact key")
    assert conf._parameter_description(parameter("table")).startswith("Input table object, output table object")
    assert conf._parameter_description(parameter("input_table")).startswith("Explicit input table, file, figure source")
    assert conf._parameter_description(parameter("figure_output")).startswith("Explicit output table, figure, manifest")
    assert conf._parameter_description(parameter("artifact_path")).startswith("Filesystem path, registered artifact key")
    assert conf._parameter_description(parameter("summary")).startswith("Summary table, dashboard summary dataset")
    assert conf._parameter_description(parameter("metrics_dataset_dir")).startswith("Metrics dashboard row dataset directory")
    assert "direct ``metrics_long`` CSV or Parquet table" in conf._parameter_description(parameter("metrics_dataset_dir"))
    assert conf._parameter_description(parameter("metrics_root")).startswith("Backward-compatible alias for ``metrics_dataset_dir``")
    assert "Prefer ``metrics_dataset_dir``" in conf._parameter_description(parameter("metrics_root"))
    assert conf._parameter_description(parameter("dashboard_summary_table_dir")).startswith("Dashboard summary-table directory")
    assert "``model_metric_band``" in conf._parameter_description(parameter("dashboard_summary_table_dir"))
    assert conf._parameter_description(parameter("summary_root")).startswith(
        "Backward-compatible alias for ``dashboard_summary_table_dir``"
    )
    assert "Prefer ``dashboard_summary_table_dir``" in conf._parameter_description(parameter("summary_root"))
    assert conf._parameter_description(parameter("qc_trace_summary_table")).startswith("QC trace-summary CSV or Parquet table")
    assert "``qc_trace_summary``" in conf._parameter_description(parameter("qc_trace_summary_table"))
    assert conf._parameter_description(parameter("trace_summary")).startswith(
        "Backward-compatible alias for ``qc_trace_summary_table``"
    )
    assert "Prefer ``qc_trace_summary_table``" in conf._parameter_description(parameter("trace_summary"))
    assert conf._parameter_description(parameter("dataset_root")).startswith("Directory root or configured output root")
    assert conf._parameter_description(parameter("batch_manifest")).startswith("Manifest value used to plan, resume, or merge workflow work units")
    assert conf._parameter_description(parameter("config_path")).startswith("Path to the Spatial-VTK YAML")
    assert conf._parameter_description(parameter("sidecar_rows", default=100)).endswith("Defaults to ``100``.")
    assert "Required function argument" not in conf._parameter_description(parameter("sample_size"))
    assert "Optional function argument" not in conf._parameter_description(parameter("sample_size", default=10))


def test_dashboard_path_contracts_expose_primary_names(tmp_path):
    """Dashboard path objects should expose current public path vocabulary."""

    from dataclasses import fields

    from spatial_vtk.visualize import MetricsDashboardPaths as VisualizeMetricsDashboardPaths
    from spatial_vtk.visualize import QCDashboardPaths as VisualizeQCDashboardPaths
    from spatial_vtk.visualize.dashboard import MetricsDashboardPaths, QCDashboardPaths
    from spatial_vtk.visualize.dashboard.contracts import MetricsDashboardPaths as ContractMetricsDashboardPaths
    from spatial_vtk.visualize.dashboard.contracts import QCDashboardPaths as ContractQCDashboardPaths

    assert MetricsDashboardPaths is ContractMetricsDashboardPaths
    assert QCDashboardPaths is ContractQCDashboardPaths
    assert VisualizeMetricsDashboardPaths is ContractMetricsDashboardPaths
    assert VisualizeQCDashboardPaths is ContractQCDashboardPaths

    metrics_dataset = tmp_path / "metrics_dashboard"
    summary_tables = tmp_path / "dashboard_summaries"
    trace_summary = tmp_path / "qc_trace_summary.parquet"

    assert [field.name for field in fields(MetricsDashboardPaths)] == [
        "metrics_dataset_dir",
        "dashboard_summary_table_dir",
    ]

    metrics_paths = MetricsDashboardPaths(
        metrics_dataset_dir=metrics_dataset,
        dashboard_summary_table_dir=summary_tables,
    )
    legacy_metrics_paths = MetricsDashboardPaths(metrics_root=metrics_dataset, summary_root=summary_tables)
    qc_paths = QCDashboardPaths(trace_summary=trace_summary)

    assert metrics_paths.metrics_dataset_dir == metrics_dataset
    assert metrics_paths.dashboard_summary_table_dir == summary_tables
    assert metrics_paths.metrics_root == metrics_paths.metrics_dataset_dir
    assert metrics_paths.summary_root == metrics_paths.dashboard_summary_table_dir
    assert legacy_metrics_paths.metrics_dataset_dir == metrics_dataset
    assert legacy_metrics_paths.dashboard_summary_table_dir == summary_tables
    assert qc_paths.qc_trace_summary_table == trace_summary
    assert qc_paths.trace_summary == qc_paths.qc_trace_summary_table


def test_autodoc_module_labels_use_public_entry_points():
    """Generated API headings should not special-case implementation modules."""

    root = pathlib.Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("svtk_docs_conf", root / "docs" / "conf.py")
    assert spec is not None
    conf = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(conf)

    for module_name in conf._MODULE_LABELS:
        assert module_name not in {
            "spatial_vtk.metrics.calculate.gof",
            "spatial_vtk.spatial.calculate.geojson",
            "spatial_vtk.spatial.calculate.pca",
            "spatial_vtk.spatial.map.geojson",
            "spatial_vtk.spatial.map.pca",
            "spatial_vtk.spatial.plot.pca",
            "spatial_vtk.visualize.qc.overview",
        }
    assert conf._module_doc_label("spatial_vtk.metrics.calculate") == "Metric Calculations"
    assert conf._module_doc_label("spatial_vtk.spatial.calculate") == "Spatial Calculations"
    assert conf._module_doc_label("spatial_vtk.spatial.map") == "Spatial Maps"
    assert conf._module_doc_label("spatial_vtk.spatial.plot") == "Spatial Plots"
    assert conf._module_doc_label("spatial_vtk.visualize.qc") == "QC Visualization"


def test_io_workflow_uses_public_context_visualization_entry_point():
    """Notebook-facing I/O workflows should call public visualization helpers."""

    workflows = pathlib.Path(__file__).resolve().parents[1] / "src" / "spatial_vtk" / "io" / "workflows.py"
    text = workflows.read_text(encoding="utf-8")
    assert "from spatial_vtk.visualize.context import build_record_coverage_table_from_trace_metadata" in text
    assert "from spatial_vtk.visualize.context.figures import build_record_coverage_table_from_trace_metadata" not in text
    assert "ingest_outputs = load_standard_ingest_workflow_outputs(cfg=cfg)" in text
    assert "preprocessed_waveform_metadata_paths(config=cfg)" not in text
    assert "from abc import abstractmethod" in text
    assert "@abstractmethod\n    def as_dict" in text
    assert 'raise NotImplementedError("Summary mapping result classes must implement as_dict().")' in text
    assert "\n        raise NotImplementedError\n" not in text


def test_synthetic_format_errors_are_user_facing():
    """Synthetic format readers should not expose implementation-stub errors."""

    source = pathlib.Path(__file__).resolve().parents[1] / "src" / "spatial_vtk" / "io" / "synthetic_formats.py"
    text = source.read_text(encoding="utf-8")

    assert "raise NotImplementedError" not in text
    assert 'raise RuntimeError(\n                "Generic HDF5 synthetic reading requires a schema adapter.' in text
    assert 'raise RuntimeError(\n                    "Raw Salvus on-the-fly XYZ rotation and metadata correction ' in text
    assert "raise ValueError(f\"{path} is not a supported Salvus receivers.h5 file; missing {missing}.\")" in text
    assert "raise ValueError(\"Salvus receivers.h5 point group is missing sampling_rate_in_hertz.\")" in text


def test_metrics_api_docs_use_public_plot_entry_point():
    repo_root = pathlib.Path(__file__).resolve().parents[1]
    docs = repo_root / "docs" / "reference" / "api" / "metrics.rst"
    text = docs.read_text(encoding="utf-8")
    assert _flat(".. automodule:: spatial_vtk.metrics.calculate\n") in _flat(text)
    assert _flat(".. automodule:: spatial_vtk.metrics.workflow\n") in _flat(text)
    assert _flat("helpers from the stable ``spatial_vtk.metrics`` package entry") in _flat(text)
    assert _flat("lower-level calculation modules are implementation") in _flat(text)
    assert _flat("Routine notebooks should start from ``spatial_vtk.metrics``\nworkflow helpers") in _flat(text)
    assert _flat("custom extensions that intentionally work at calculation level can import\ncalculation helpers") in _flat(text)
    assert _flat("``spatial_vtk.metrics.calculate`` in notebooks and scripts") not in _flat(text)
    assert _flat("lower-level workflow modules are implementation") in _flat(text)
    assert _flat("Public workflow helpers exposed by ``spatial_vtk.metrics``") in _flat(text)
    assert _flat("Direct config-backed metric helpers remain public for scripts, generated\nworkers, and custom orchestration") in _flat(text)
    notebook_metric_import = text.split("Direct config-backed metric helpers remain public", maxsplit=1)[0]
    direct_metric_import = text.split("Direct config-backed metric helpers remain public", maxsplit=1)[1].split(
        ".. automodule:: spatial_vtk.metrics",
        maxsplit=1,
    )[0]
    assert _flat("load_standard_metric_workflow_outputs") in _flat(notebook_metric_import)
    assert _flat("plan_metric_tasks_from_config") not in _flat(notebook_metric_import)
    assert _flat("write_metrics_slurm_script_from_config") not in _flat(notebook_metric_import)
    assert _flat("MetricWorkflowTask") in _flat(direct_metric_import)
    assert _flat("plan_metric_tasks_from_config") in _flat(direct_metric_import)
    assert _flat("write_metrics_slurm_script_from_config") in _flat(direct_metric_import)
    assert text.index("load_standard_metric_workflow_outputs") < text.index("plan_metric_tasks_from_config")
    workflow_table = text.split("Public workflow helpers exposed by ``spatial_vtk.metrics``", 1)[1].split(
        "``PSA`` and ``FAS``",
        1,
    )[0]
    assert workflow_table.index("``load_standard_metric_workflow_outputs``") < workflow_table.index(
        "``build_metric_waveform_inventories_from_config``"
    )
    for helper in (
        "build_metric_waveform_inventories_from_config",
        "metric_inventories_readiness_from_config",
        "plan_metric_tasks_from_config",
        "metric_manifest_readiness_from_config",
        "cache_metric_manifest_waveforms",
        "load_standard_metric_workflow_outputs",
        "metric_slurm_submission_readiness_from_config",
        "write_metrics_slurm_script_from_config",
        "read_task_manifest",
        "run_manifest_batch",
        "metric_manifest_batch_status",
        "metric_batch_merge_readiness_from_config",
        "merge_batch_outputs",
        "merge_metric_batches_from_config",
        "write_metric_outputs_from_config",
        "metric_workflow_output_input_columns",
    ):
        assert _flat(f"``{helper}``") in _flat(text)
    assert _flat("from spatial_vtk.metrics.plot import (") in _flat(text)
    import_block = text.split("from spatial_vtk.metrics.plot import (", 1)[1].split(")", 1)[0]
    assert _flat("plot_band_score_distribution,") in _flat(import_block)
    assert _flat("plot_period_spectra,") in _flat(import_block)
    assert _flat("plot_residuals_vs_distance,") in _flat(import_block)
    assert _flat("write_large_run_metric_figure_suite_from_notebook_settings,") not in _flat(import_block)
    assert _flat("write_standard_metric_diagnostic_figures,") not in _flat(import_block)
    assert _flat("metric_rows_for_metrics,") not in _flat(import_block)
    assert _flat(".. automodule:: spatial_vtk.metrics.plot\n") in _flat(text)
    assert _flat(".. autoclass:: spatial_vtk.metrics.plot.MetricFigureContext") in _flat(text)
    assert _flat(".. autoclass:: spatial_vtk.metrics.plot.MetricFigureSuiteResult") in _flat(text)
    assert _flat(".. autoclass:: spatial_vtk.metrics.plot.StandardMetricDiagnosticFigureResult") in _flat(text)
    assert _flat(".. autoclass:: spatial_vtk.metrics.plot.StationMetricMapResult") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.metrics.plot.metric_plot_input_summary_frame") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.metrics.plot.metric_rows_for_metrics") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.metrics.plot.prepare_large_run_metric_figure_context") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.metrics.plot.write_large_run_metric_figure_suite_from_notebook_settings") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.metrics.plot.write_standard_metric_diagnostic_figures") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.metrics.plot.write_station_metric_map_from_notebook_settings") in _flat(text)
    assert _flat("Public plotting helpers exposed by ``spatial_vtk.metrics.plot``") in _flat(text)
    model_comparison_source = (repo_root / "src" / "spatial_vtk" / "metrics" / "plot" / "model_comparison.py").read_text(
        encoding="utf-8"
    )
    period_source = (repo_root / "src" / "spatial_vtk" / "metrics" / "plot" / "periods.py").read_text(encoding="utf-8")
    assert _flat("Plot residual or score distributions grouped by period band.") in _flat(model_comparison_source)
    assert _flat("Plot score distributions grouped by period band.") not in _flat(model_comparison_source)
    assert _flat("Plot spectral residual or score distributions by oscillator period.") in _flat(period_source)
    helper_table = text.split("Public plotting helpers exposed by ``spatial_vtk.metrics.plot``", 1)[1].split(
        "Large-Run Figure Suite",
        1,
    )[0]
    assert _flat("Direct suite writers remain documented\nbelow") in _flat(text)
    assert _flat("Lower-level Step 3 suite writer for scripts or compatibility paths") in _flat(helper_table)
    assert (
        _flat("``load_standard_metric_workflow_outputs(...).write_large_run_figure_suite(...)``") in _flat(helper_table)
    )
    assert _flat("metric_rows_for_metrics") not in _flat(helper_table)
    assert _flat("Plot custom metric trends and optional GOF score diagnostics.") in _flat(helper_table)
    assert _flat("Plot generic metric trends") not in _flat(helper_table)
    assert _flat("Compare PSA and period-indexed residual or score distributions by") in _flat(helper_table)
    assert _flat("Render the standard Step 3 residual-distance, score-trend, and\n   band residual-distribution diagnostics") in _flat(text)
    assert _flat("Render the standard Step 3 residual-distance, GOF-distance") not in _flat(text)
    assert _flat("Notebook-facing metric plotting should use\n``load_standard_metric_workflow_outputs(...).write_large_run_figure_suite(...)``") in _flat(text)
    assert _flat("Advanced Figure Extension Helpers") in _flat(text)
    assert _flat("not the preferred tutorial or notebook entry points") in _flat(text)
    assert _flat("Use ``MetricFigureContext`` in scripts or custom extensions") in _flat(text)
    assert _flat("Standard\nnotebooks should use the Step 3 result object's figure methods") in _flat(text)
    assert _flat("Use ``MetricFigureContext`` when a notebook or script needs") not in _flat(text)
    assert _flat("``PSA`` and ``FAS`` are broadband spectral metrics") in _flat(text)
    assert _flat("writes blank\n``passband`` values for spectral tasks") in _flat(text)
    assert _flat("older output table contains PSA rows repeated under passband labels") in _flat(text)
    assert _flat("``qc_inventory_overlap`` table") in _flat(text)
    assert _flat("at least one passing observed/synthetic QC pair") in _flat(text)
    assert _flat("planning-policy metadata") in _flat(text)
    assert _flat("The estimate separates passband-dependent task rows from broadband") in _flat(text)
    assert _flat("confirm PSA/FAS work is not being repeated for each\n       waveform passband") in _flat(text)
    assert _flat("``write_standard_metric_diagnostic_plots``") in _flat(text)
    assert _flat(".. autoclass:: spatial_vtk.metrics.StandardMetricWorkflowOutputResult") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.metrics.load_standard_metric_workflow_outputs") in _flat(text)
    assert _flat(".. autoclass:: spatial_vtk.metrics.workflow.StandardMetricWorkflowOutputResult") not in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.metrics.workflow.load_standard_metric_workflow_outputs") not in _flat(text)
    assert _flat("bounded preview helpers such as") in _flat(text)
    assert _flat("metrics_long`` display helper") in _flat(text)
    assert _flat("``StandardMetricWorkflowOutputResult.status_frame()``") in _flat(text)
    normalized_text = " ".join(text.split())
    assert _flat("instead of repeating manifest, metric-row, or output-table path plumbing") in _flat(normalized_text)
    assert _flat("instead of repeating manifest, metric-row, or output-table path variables") not in _flat(normalized_text)
    assert _flat("metric_outputs = load_standard_metric_workflow_outputs(cfg=cfg)") in _flat(text)
    assert _flat("metric_figure_suite = metric_outputs.write_large_run_figure_suite(settings)") in _flat(text)
    assert _flat("New\nnotebooks should call\n"
        "``load_standard_metric_workflow_outputs(...).write_large_run_figure_suite(...)``") in _flat(text)
    assert _flat("standard metric\n   result object's ``write_large_run_figure_suite(...)`` method delegates") in _flat(text)
    forbidden_modules = (
        "spatial_vtk.metrics.calculate.amplitudes",
        "spatial_vtk.metrics.calculate.arrival_picks",
        "spatial_vtk.metrics.calculate.bands",
        "spatial_vtk.metrics.calculate.batch",
        "spatial_vtk.metrics.calculate.enrich",
        "spatial_vtk.metrics.calculate.gof",
        "spatial_vtk.metrics.calculate.phasenet_adapter",
        "spatial_vtk.metrics.calculate.records",
        "spatial_vtk.metrics.calculate.spectra",
        "spatial_vtk.metrics.calculate.summaries",
        "spatial_vtk.metrics.calculate.transforms",
        "spatial_vtk.metrics.calculate.waveforms",
        "spatial_vtk.metrics.workflow.configured",
        "spatial_vtk.metrics.workflow.inventory",
        "spatial_vtk.metrics.workflow.cache",
        "spatial_vtk.metrics.workflow.execution",
        "spatial_vtk.metrics.workflow.outputs",
        "spatial_vtk.metrics.workflow.run",
        "spatial_vtk.metrics.workflow.slurm",
        "spatial_vtk.metrics.workflow.tasks",
    )
    for module_name in forbidden_modules:
        assert _flat(f".. automodule:: {module_name}") not in _flat(text)
    assert _flat("For PSA, large-run figure helpers compare oscillator periods instead of\nwaveform passbands") in _flat(text)
    assert _flat("PSA passband heatmaps are intentionally skipped") in _flat(text)
    assert _flat("``status_frame`` also includes ``spectral_contract_status``") in _flat(text)
    assert _flat("``ready`` is only true when the requested value column is present") in _flat(text)
    assert _flat("``value_col_present``, ``finite_value_rows``, and\n   ``nonfinite_value_rows``") in _flat(text)
    assert _flat("``spectral_metric_contract_status``") in _flat(text)
    assert _flat("legacy passband-scoped row counts") in _flat(text)
    assert _flat("``write_station_metric_map_for_metric``") in _flat(text)
    assert _flat("``write_station_metric_map_from_notebook_settings``") in _flat(text)
    assert _flat("``write_standard_metric_diagnostic_figures``") in _flat(text)
    assert _flat("``write_large_run_metric_figure_suite_from_notebook_settings``") in _flat(text)
    assert _flat("The package-owned notebook suite suppresses\n   per-file stdout") in _flat(text)
    assert _flat("exact ``figure_paths`` lists") in _flat(text)
    assert _flat("do not parse preview strings") in _flat(text)
    assert _flat("``status_reason`` distinguishes written figures from disabled optional\n   families") in _flat(text)
    assert _flat("``MetricFigureSuiteResult`` also owns") in _flat(text)
    assert _flat("``context_status_frames()`` and ``display_context_status(...)``") in _flat(text)
    assert _flat("target metric selection") in _flat(text)
    assert _flat("``metric_selection_status_frame``") in _flat(text)
    assert _flat("``status_reason=\"no_broadband_spectral_rows\"``") in _flat(text)
    assert _flat("large-run notebooks do not import individual plotting\n   functions") in _flat(text)
    assert _flat("``StationMetricMapResult.status_frame()`` includes a clear") in _flat(text)
    assert _flat("``resolved_path`` row for the rendered figure") in _flat(text)
    assert _flat("preserving\n   ``output_path`` for compatibility") in _flat(text)
    assert _flat("source-row role/filter") in _flat(text)
    assert _flat("input/finite row, station, and event counts") in _flat(text)
    assert _flat("grouping and coordinate\n   columns") in _flat(text)
    assert _flat("collapsed-dimension summaries") in _flat(text)
    assert _flat("without hand-filtering dataframes in the notebook") in _flat(normalized_text)
    assert _flat("Station grouping is based on station identifiers, not exact\n   coordinate values") in _flat(text)
    assert _flat("input and finite\n   source-row/event counts") in _flat(text)
    assert _flat("audit whether every selected event\n   contributed to the plotted station value") in _flat(text)
    assert _flat("source-row sidecar contract for\n   each oscillator-period panel") in _flat(text)
    for helper in (
        "plot_band_score_distribution",
        "plot_period_score_distribution",
        "plot_psa_period_curve",
        "metric_rows_for_metrics",
        "write_standard_metric_diagnostic_figures",
        "write_large_run_metric_figure_suite_from_notebook_settings",
        "plot_residuals_vs_distance",
        "plot_phase_delay_vs_distance",
        "plot_vs30_scatter",
        "plot_model_metric_heatmap",
        "plot_example_metric_pairs",
    ):
        assert helper in text
    assert _flat("station_summary_for_item") in _flat(text)
    assert _flat("item_source_rows") in _flat(text)
    forbidden = (
        "spatial_vtk.metrics.plot.example_metric_plots",
        "spatial_vtk.metrics.plot.model_comparison",
        "spatial_vtk.metrics.plot.periods",
        "spatial_vtk.metrics.plot.site_terms",
        "spatial_vtk.metrics.plot.trends",
        "spatial_vtk.metrics.plot.large_run",
    )
    for token in forbidden:
        assert token not in text


def test_metrics_api_docs_workflow_helpers_resolve_from_public_surface():
    """Workflow helpers documented for notebooks should import from spatial_vtk.metrics."""

    import spatial_vtk.metrics as metrics

    helpers = (
        "build_metric_waveform_inventories_from_config",
        "metric_inventories_readiness_from_config",
        "plan_metric_tasks_from_config",
        "metric_manifest_readiness_from_config",
        "cache_metric_manifest_waveforms",
        "metric_slurm_submission_readiness_from_config",
        "write_metrics_slurm_script_from_config",
        "read_task_manifest",
        "run_manifest_batch",
        "metric_manifest_batch_status",
        "metric_batch_merge_readiness_from_config",
        "merge_batch_outputs",
        "merge_metric_batches_from_config",
        "write_metric_outputs_from_config",
        "metric_workflow_output_input_columns",
    )
    for helper in helpers:
        assert callable(getattr(metrics, helper))


def test_public_docs_avoid_plot_implementation_import_paths():
    root = pathlib.Path(__file__).resolve().parents[1]
    docs = list((root / "docs").rglob("*.rst")) + list((root / "docs").rglob("*.md")) + [root / "README.md"]
    notebooks = list((root / "docs" / "examples").rglob("*.ipynb"))
    text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in [*docs, *notebooks]
        if "_build" not in path.parts
    )
    forbidden = (
        "spatial_vtk.metrics.plot.example_metric_plots",
        "spatial_vtk.metrics.plot.model_comparison",
        "spatial_vtk.metrics.plot.periods",
        "spatial_vtk.metrics.plot.site_terms",
        "spatial_vtk.metrics.plot.trends",
        "spatial_vtk.metrics.plot.large_run",
        "spatial_vtk.spatial.plot.large_run",
        "spatial_vtk.spatial.map.basemaps",
        "spatial_vtk.spatial.map.correlation",
        "spatial_vtk.spatial.map.geojson",
        "spatial_vtk.spatial.map.metrics",
        "spatial_vtk.spatial.map.path.corridors",
        "spatial_vtk.spatial.map.path.residuals",
        "spatial_vtk.spatial.map.pca",
        "spatial_vtk.visualize.context.figures",
        "spatial_vtk.visualize.context.maps",
        "spatial_vtk.visualize.qc.overview",
        "spatial_vtk.visualize.qc.retention",
        "spatial_vtk.visualize.qc.samples",
        "spatial_vtk.visualize.dashboard.streamlit_metrics",
        "spatial_vtk.visualize.dashboard.streamlit_qc",
        "spatial_vtk.visualize.waveforms.comparison",
        "spatial_vtk.visualize.waveforms.overlays",
        "spatial_vtk.visualize.waveforms.radial_sections",
        "spatial_vtk.visualize.waveforms.record_sections",
        "spatial_vtk.visualize.waveforms.station_event",
    )
    for token in forbidden:
        assert token not in text


def test_tutorial_notebooks_use_context_default_config_resolution():
    """Tutorial notebooks should not hard-code the example config path in cells."""

    root = pathlib.Path(__file__).resolve().parents[1]
    notebooks = sorted((root / "docs" / "examples").rglob("*.ipynb"))
    assert notebooks
    combined = "\n".join(path.read_text(encoding="utf-8") for path in notebooks)
    forbidden = (
        "example_spatial_vtk_config.yaml",
        "config_path = repo_root",
        "notebook_run_context(config_path",
    )
    offenders = [token for token in forbidden if token in combined]
    assert not offenders, "\n".join(offenders)
    standard_notebooks = sorted((root / "docs" / "examples").glob("step_*.ipynb"))
    assert standard_notebooks
    for path in standard_notebooks:
        text = path.read_text(encoding="utf-8")
        assert "notebook_run_context(run_scenario=\\\"tutorial\\\")" in text, str(path)


def test_public_docs_import_only_stable_workflow_surfaces():
    root = pathlib.Path(__file__).resolve().parents[1]
    docs = list((root / "docs").rglob("*.rst")) + list((root / "docs").rglob("*.md")) + [root / "README.md"]
    notebooks = list((root / "docs" / "examples").rglob("*.ipynb"))
    text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in [*docs, *notebooks]
        if "_build" not in path.parts
    )
    import_lines = [
        line.strip()
        for line in text.splitlines()
        if line.lstrip().startswith(("from spatial_vtk.", "import spatial_vtk."))
    ]
    forbidden_prefixes = (
        "from spatial_vtk.metrics.workflow.",
        "import spatial_vtk.metrics.workflow.",
        "from spatial_vtk.metrics.calculate.",
        "import spatial_vtk.metrics.calculate.",
        "from spatial_vtk.qc.build.",
        "import spatial_vtk.qc.build.",
        "from spatial_vtk.visualize.context.figures",
        "import spatial_vtk.visualize.context.figures",
        "from spatial_vtk.visualize.context.maps",
        "import spatial_vtk.visualize.context.maps",
        "from spatial_vtk.visualize.qc.overview",
        "import spatial_vtk.visualize.qc.overview",
        "from spatial_vtk.visualize.qc.retention",
        "import spatial_vtk.visualize.qc.retention",
        "from spatial_vtk.visualize.qc.samples",
        "import spatial_vtk.visualize.qc.samples",
        "from spatial_vtk.visualize.dashboard.streamlit_",
        "import spatial_vtk.visualize.dashboard.streamlit_",
        "from spatial_vtk.visualize.waveforms.",
        "import spatial_vtk.visualize.waveforms.",
        "from spatial_vtk.spatial.map.path.",
        "import spatial_vtk.spatial.map.path.",
        "from spatial_vtk.spatial.map.metrics",
        "import spatial_vtk.spatial.map.metrics",
    )

    violations = [
        line
        for line in import_lines
        if any(line.startswith(prefix) for prefix in forbidden_prefixes)
    ]
    assert violations == []


def test_config_api_docs_include_compute_helpers():
    docs = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "api" / "config.rst"
    text = docs.read_text(encoding="utf-8")

    assert _flat("Compute and Slurm") in _flat(text)
    assert _flat(".. automodule:: spatial_vtk.config.compute\n") in _flat(text)
    assert _flat("Start routine notebooks, scripts, and Slurm workers from\n``spatial_vtk.config`` helpers") in _flat(text)
    assert _flat("public code does not need to\nreach into implementation modules directly") in _flat(text)
    assert _flat("Routine notebooks should start with the standard ``load_standard_*`` workflow\nresult loaders") in _flat(text)
    assert _flat("Use ``output_group()`` only for custom helpers") in _flat(text)
    assert _flat("lower-level registry and\nresolver APIs for scripts, CLIs, generated workers, and package extension\ncode") in _flat(text)
    assert _flat("Use ``spatial_vtk.config`` and ``spatial_vtk.io`` output groups") not in _flat(text)
    assert _flat("Import notebook helpers from ``spatial_vtk.config``") in _flat(text)
    assert _flat("``NotebookRunContext`` and ``notebook_run_context``") in _flat(text)
    assert _flat("``run_notebook_step_if_needed``") in _flat(text)
    assert _flat("``notebook_step_result`` and ``notebook_step_result_frame``") in _flat(text)
    assert _flat("one-off custom steps outside the standard workflow result\n       objects") in _flat(text)
    assert _flat("Prefer the standard result object's ``run_*_step_if_needed()``") in _flat(text)
    assert _flat("``display_notebook_step_result``") in _flat(text)
    assert _flat("skipped/current step payloads") in _flat(text)
    assert _flat("skipped/current step dictionaries") not in _flat(text)
    assert _flat("``SlurmSubmission`` owns\n       ``status_frame()`` with normalized ``name``, ``artifact_label``") in _flat(text)
    assert _flat("``resolved_path``, ``path``, and ``exists`` columns plus the job id") in _flat(text)
    notebook_source = (docs.parents[3] / "src" / "spatial_vtk" / "config" / "notebook.py").read_text(
        encoding="utf-8"
    )
    assert _flat("JSON-friendly status payload containing") in _flat(notebook_source)
    assert _flat("JSON-friendly status dictionary containing") not in _flat(notebook_source)
    assert _flat("Payloads from\n        :func:`notebook_step_result`") in _flat(notebook_source)
    assert _flat("``summary_frame()``") in _flat(text)
    assert _flat("``NotebookFigureSettings`` and ``notebook_figure_settings``") in _flat(text)
    assert _flat("``render_notebook_figure``") in _flat(text)
    assert _flat("Standard notebooks should receive these settings through workflow\n       result-object figure methods") in _flat(text)
    assert _flat("Custom package helpers and focused\n       scripts can use ``context_kwargs()``") in _flat(text)
    assert _flat("Lower-level rendering delegate for package figure wrappers or custom\n       helpers") in _flat(text)
    assert _flat("Routine notebooks\n       should call workflow result-object figure methods instead") in _flat(text)
    assert _flat("``NotebookFigureSidecarSettings`` and") in _flat(text)
    assert _flat("``readiness_frame()`` reports whether sidecars are enabled") in _flat(text)
    assert _flat("``status_frame()`` reports disabled/not-configured/missing-directory") in _flat(text)
    assert _flat("per-figure provenance from saved\n       JSON sidecars after rendering") in _flat(text)
    assert _flat("Normalized figure status rows include ``status_reason``") in _flat(text)
    assert _flat("``NotebookDashboardCommands`` and") in _flat(text)
    assert _flat("``notebook_dashboard_launch_commands``") in _flat(text)
    assert _flat("``metrics_dataset_dir``") in _flat(text)
    assert _flat("``dashboard_summary_table_dir``") in _flat(text)
    assert _flat("``qc_trace_summary_table``") in _flat(text)
    assert _flat("``display_output_table_previews``") in _flat(text)
    assert _flat(".. automodule:: spatial_vtk.config.notebook") not in _flat(text)


def test_io_api_docs_distinguish_public_entry_point_from_implementation_modules():
    docs = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "api" / "io.rst"
    text = docs.read_text(encoding="utf-8")

    assert "Start with ``spatial_vtk.io`` in notebooks and scripts" in text
    assert "Prefer these imports instead of reaching into\nimplementation modules" in text
    assert "if a notebook needs a helper that is only available\nfrom an implementation module, add a stable re-export first" in text
    assert "Prefer these imports before reaching into\nimplementation modules" not in text
    assert "documented for API completeness and advanced scripts" in text
    assert "implementation\norganization for tutorial notebooks" in text
    assert "Routine notebooks should start with standard workflow result loaders" in text
    assert "Use ``output_group()`` only\nwhen no standard workflow result helper exists" in text
    assert "not as notebook path-plumbing examples" in text
    assert ".. automodule:: spatial_vtk.io.metadata\n" in text
    assert ".. automodule:: spatial_vtk.io.preprocessing\n" in text
    assert ".. automodule:: spatial_vtk.io.tables\n" in text


def test_notebook_helper_docstring_prefers_public_config_import():
    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "config"
        / "notebook.py"
    )
    text = source.read_text(encoding="utf-8")

    assert "from spatial_vtk.config import register_svtk_cell_timer" in text
    assert "from spatial_vtk.config.notebook import register_svtk_cell_timer" not in text


def test_output_registry_docstring_prefers_standard_workflow_outputs_for_notebooks():
    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "config"
        / "outputs.py"
    )
    text = source.read_text(encoding="utf-8")

    assert _flat("from spatial_vtk.io import load_standard_ingest_workflow_outputs") in _flat(text)
    assert _flat("result = load_standard_ingest_workflow_outputs()") in _flat(text)
    assert _flat("Use ``output_group()`` for reusable helpers") in _flat(text)
    assert _flat('step_outputs = output_group("step_01_ingest")') not in _flat(text)
    assert _flat("Use ``resolve_output_path()`` directly for scripts or single-artifact helpers") in _flat(text)
    assert _flat("Use ``resolve_output_path()`` directly for lower-level helpers") not in _flat(text)
    assert _flat('path = resolve_output_path("record_coverage", kind="figure")') not in _flat(text)


def test_output_paths_docstring_prefers_standard_workflow_results_for_notebooks():
    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "io"
        / "output_paths.py"
    )
    text = source.read_text(encoding="utf-8")

    assert "from spatial_vtk.io import load_standard_ingest_workflow_outputs" in text
    assert "ingest_outputs = load_standard_ingest_workflow_outputs()" in text
    assert "Use ``output_group()`` or ``default_output_paths()`` directly only in custom" in text
    assert "Mapping\n            labels become the returned mapping keys" in text
    assert "returned dictionary keys" not in text
    assert "Create explicit CSV paths" not in text
    assert "stations.to_csv(tables.prepared_stations" not in text


def test_config_api_docs_prefer_standard_workflow_results_for_notebooks():
    """Configuration API docs should not make output groups the routine notebook path API."""

    docs = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "api" / "config.rst"
    text = docs.read_text(encoding="utf-8")

    assert "Routine notebooks should start with the standard ``load_standard_*`` workflow\nresult loaders" in text
    assert "those result objects own\nconfigured paths, status tables, bounded previews, and notebook\nskip/rebuild helpers" in text
    assert "Use ``output_group()`` only for custom helpers" in text
    assert "lower-level registry and\nresolver APIs for scripts, CLIs, generated workers, and package extension\ncode" in text
    assert "Use ``spatial_vtk.config`` and ``spatial_vtk.io`` output groups for normal\nnotebook path/status handling" not in text


def test_runtime_config_docstring_prefers_notebook_context_over_path_plumbing():
    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "config"
        / "runtime.py"
    )
    text = source.read_text(encoding="utf-8")

    assert "from spatial_vtk.config import SpatialVTKConfig" in text
    assert "from spatial_vtk.config import notebook_run_context" in text
    assert "context = notebook_run_context()" in text
    assert "Routine notebooks should start from the public notebook context helper" in text
    assert 'resolve_output_path("metrics_long", kind="table"' not in text


def test_metric_workflow_docstrings_prefer_standard_step3_output_helper():
    root = pathlib.Path(__file__).resolve().parents[1] / "src" / "spatial_vtk" / "metrics" / "workflow"
    workflow_text = (root / "__init__.py").read_text(encoding="utf-8")
    execution_text = (root / "execution.py").read_text(encoding="utf-8")
    outputs_text = (root / "outputs.py").read_text(encoding="utf-8")

    assert "from spatial_vtk.metrics import load_standard_metric_workflow_outputs" in workflow_text
    assert "metric_outputs = load_standard_metric_workflow_outputs(cfg=cfg)" in workflow_text
    assert "result = metric_outputs.run_manifest_step_if_needed(context=context)" in workflow_text
    assert "advanced scripts that intentionally build custom inventories" in workflow_text
    assert "tasks = plan_metric_tasks(observed_inventory, synthetic_inventory, plan=metric_plan)" not in workflow_text

    assert "submission = metric_outputs.run_slurm_step_if_needed(context=context)" in execution_text
    assert "only in advanced scripts that own\ntheir task table directly" in execution_text
    assert "write_task_manifest(tasks, manifest_path, output_dir=batch_output_dir)" in execution_text
    assert "write_task_manifest(tasks, \"metrics_manifest.json\"" not in execution_text

    assert "from spatial_vtk.metrics import load_standard_metric_workflow_outputs" in outputs_text
    assert "metric_outputs = load_standard_metric_workflow_outputs(cfg=cfg)" in outputs_text
    assert "result = metric_outputs.write_configured_outputs(context=context)" in outputs_text
    assert "directly only in custom scripts" in outputs_text
    assert 'write_metric_outputs(metric_rows, "outputs/metrics"' not in outputs_text


def test_preprocessing_docstring_prefers_standard_step1_output_helper():
    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "io"
        / "preprocessing.py"
    )
    text = source.read_text(encoding="utf-8")

    assert "from spatial_vtk.io import load_standard_ingest_workflow_outputs" in text
    assert "ingest_outputs = load_standard_ingest_workflow_outputs(cfg=cfg)" in text
    assert "result = ingest_outputs.run_preprocessing_step_if_needed(context=context)" in text
    assert "only in advanced scripts that\nalready own the event-station records and preprocessing policy" in text
    assert 'preprocess_waveform_files("event_stations.csv", "outputs/preprocessed", config=cfg)' not in text
    assert 'preprocess_waveform_files(records, "outputs/preprocessed"' not in text


def test_master_list_docstring_prefers_standard_step1_metadata_helper():
    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "io"
        / "master_lists.py"
    )
    text = source.read_text(encoding="utf-8")

    assert "from spatial_vtk.io import load_standard_ingest_workflow_outputs" in text
    assert "ingest_outputs = load_standard_ingest_workflow_outputs(cfg=cfg)" in text
    assert "result = ingest_outputs.run_metadata_step_if_needed(context=context)" in text
    assert "only in advanced scripts that already own in-memory station or event tables" in text
    assert 'pd.read_csv("stations.csv")' not in text
    assert 'pd.read_csv("events.csv")' not in text


def test_spatial_workflow_docstring_prefers_standard_step4_status_helper():
    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "spatial"
        / "calculate"
        / "workflow.py"
    )
    text = source.read_text(encoding="utf-8")

    assert "from spatial_vtk.spatial import load_standard_spatial_workflow_output_status" in text
    assert "spatial_outputs = load_standard_spatial_workflow_output_status(cfg=cfg)" in text
    assert "result = spatial_outputs.run_summary_step_if_needed(context=context)" in text
    assert "only in advanced scripts\nthat intentionally own a custom output directory" in text
    assert 'spatial_statistics_output_paths("outputs/tutorials/step_04")' not in text


def test_plot_package_docstrings_prefer_large_run_suite_helpers():
    root = pathlib.Path(__file__).resolve().parents[1] / "src" / "spatial_vtk"
    metric_text = (root / "metrics" / "plot" / "__init__.py").read_text(encoding="utf-8")
    spatial_text = (root / "spatial" / "plot" / "__init__.py").read_text(encoding="utf-8")

    assert "from spatial_vtk.metrics import load_standard_metric_workflow_outputs" in metric_text
    assert "metric_outputs = load_standard_metric_workflow_outputs(cfg=cfg)" in metric_text
    assert "result = metric_outputs.write_large_run_figure_suite(settings)" in metric_text
    assert "write_large_run_metric_figure_suite_from_notebook_settings(metrics_long_path, settings)" not in metric_text
    assert "Use individual functions such as ``plot_psa_period_curve()`` directly only" in metric_text
    assert "Plot PSA residuals by period" not in metric_text

    assert "load_standard_spatial_workflow_output_status" in spatial_text
    assert "result = spatial_outputs.write_figure_suite(settings)" in spatial_text
    assert "write_large_run_spatial_figure_suite_from_notebook_settings" in spatial_text
    assert "individual functions such as ``plot_correlogram()`` directly only" in spatial_text
    assert "Create a spatial correlation plot" not in spatial_text


def test_context_map_docstring_prefers_standard_step1_context_figures():
    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "visualize"
        / "context"
        / "maps.py"
    )
    text = source.read_text(encoding="utf-8")

    assert "from spatial_vtk.io import load_standard_ingest_workflow_outputs" in text
    assert "ingest_outputs = load_standard_ingest_workflow_outputs(cfg=cfg)" in text
    assert "result = ingest_outputs.write_context_figures(settings, cfg=cfg)" in text
    assert "Use individual map functions such as ``plot_event_magnitude_map()`` directly" in text
    assert 'plot_event_magnitude_map(events, "event_magnitudes.png")' not in text


def test_figure_io_docstring_prefers_configured_output_key():
    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "visualize"
        / "figure_io.py"
    )
    text = source.read_text(encoding="utf-8")

    assert 'finish_figure(fig, output_key="retention_summary", cfg=cfg, savefig=True)' in text
    assert "Use ``outpath=`` only when an advanced script intentionally overrides" in text
    assert 'outpath="retention_summary.png"' not in text


def test_qc_retention_docstring_prefers_standard_step2_figure_helper():
    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "visualize"
        / "qc"
        / "retention.py"
    )
    text = source.read_text(encoding="utf-8")

    assert "from spatial_vtk.qc import load_standard_qc_workflow_outputs" in text
    assert "qc_outputs = load_standard_qc_workflow_outputs(cfg=cfg)" in text
    assert "result = qc_outputs.write_figures(settings, cfg=cfg)" in text
    assert "Use individual functions such as ``plot_retention_summary()`` directly only" in text
    assert 'outpath="retention.png"' not in text


def test_spatial_map_docstring_prefers_standard_map_figure_writer():
    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "spatial"
        / "map"
        / "__init__.py"
    )
    text = source.read_text(encoding="utf-8")

    assert "from spatial_vtk.spatial import load_standard_spatial_workflow_outputs" in text
    assert "spatial_outputs = load_standard_spatial_workflow_outputs(cfg=cfg)" in text
    assert "result = spatial_outputs.write_map_figures(settings)" in text
    assert "Use ``spatial_vtk.spatial.plot.write_standard_spatial_map_figures`` directly" in text
    assert "Use individual map functions such as ``plot_station_metric_map()`` directly" in text
    assert "from spatial_vtk.spatial.plot import write_standard_spatial_map_figures" not in text
    assert "result = write_standard_spatial_map_figures(context, settings)" not in text
    assert "Create a station residual map" not in text


def test_metric_gof_docstring_prefers_public_metrics_import():
    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "metrics"
        / "calculate"
        / "gof.py"
    )
    text = source.read_text(encoding="utf-8")

    assert "from spatial_vtk.metrics import compute_metrics_pair" in text
    assert "from spatial_vtk.metrics.calculate.gof import compute_metrics_pair" not in text


def test_metric_example_plots_use_public_metric_imports():
    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "metrics"
        / "plot"
        / "example_metric_plots.py"
    )
    text = source.read_text(encoding="utf-8")

    assert "from spatial_vtk.metrics import compute_metrics_pair" in text
    assert "from spatial_vtk.metrics.calculate.gof import compute_metrics_pair" not in text


def test_qc_api_docs_use_public_package_entry_point():
    docs = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "api" / "qc.rst"
    text = docs.read_text(encoding="utf-8")

    assert _flat("Start with ``spatial_vtk.qc``") in _flat(text)
    assert _flat("Public helpers exposed by ``spatial_vtk.qc``") in _flat(text)
    assert _flat(".. automodule:: spatial_vtk.qc\n") in _flat(text)
    assert _flat("Use ``spatial_vtk.qc`` for notebook-facing QC build helpers") in _flat(text)
    assert _flat("lower-level review table module is implementation") in _flat(text)
    assert _flat("lower-level summary rules module is implementation") in _flat(text)
    assert _flat("Direct config-backed helpers remain public for scripts, generated workers, and\ncustom orchestration") in _flat(text)
    notebook_import_block = text.split("Direct config-backed helpers remain public", maxsplit=1)[0]
    direct_import_block = text.split("Direct config-backed helpers remain public", maxsplit=1)[1].split(".. automodule:: spatial_vtk.qc", maxsplit=1)[0]
    assert _flat("load_standard_qc_inputs") in _flat(notebook_import_block)
    assert _flat("load_standard_qc_workflow_outputs") in _flat(notebook_import_block)
    assert _flat("run_qc_inventory_from_config") not in _flat(notebook_import_block)
    assert _flat("qc_inventory_readiness_from_config") not in _flat(notebook_import_block)
    assert _flat("run_qc_inventory_from_config") in _flat(direct_import_block)
    assert _flat("qc_inventory_readiness_from_config") in _flat(direct_import_block)
    import_block = text.split(".. automodule:: spatial_vtk.qc", maxsplit=1)[0]
    assert import_block.index("load_standard_qc_workflow_outputs") < import_block.index(
        "run_qc_inventory_from_config"
    )
    helper_table = text.split("Public helpers exposed by ``spatial_vtk.qc``:", maxsplit=1)[1]
    assert helper_table.index("load_standard_qc_workflow_outputs") < helper_table.index(
        "run_qc_inventory_from_config"
    )
    assert helper_table.index("load_standard_qc_inputs") < helper_table.index(
        "run_qc_inventory_from_config"
    )
    assert _flat("Routine notebooks should usually call this through\n"
        "       ``load_standard_qc_workflow_outputs(...).run_inventory_step_if_needed(...)``") in _flat(text)
    for helper in (
        "run_qc_inventory_from_config",
        "qc_checkpoint_status_frame",
        "qc_inventory_readiness_from_config",
        "write_qc_inventory_overlap_from_config",
        "qc_overlap_readiness_from_config",
        "run_qc_summary_workflow_from_config",
        "qc_summary_readiness_from_config",
        "load_standard_qc_inputs",
        "load_standard_qc_workflow_outputs",
        "build_metric_pair_retention_table_from_qc_inventory",
        "build_event_station_pair_retention_table_from_qc_inventory",
        "build_post_qc_record_table_from_qc_inventory",
        "build_qc_drop_cause_table_from_qc_inventory",
        "export_manual_review_queue_from_qc_inventory",
        "filter_event_station_records_for_source_overlap",
        "load_trace_inventory_lookup",
    ):
        assert helper in text
    assert _flat("bounded compact-summary previews") in _flat(text)
    assert _flat("full trace/QC inventory inspection") in _flat(text)
    assert _flat("``StandardQCWorkflowOutputResult.status_frame()``") in _flat(text)
    assert _flat("``load_standard_qc_workflow_outputs(...).checkpoint_status_frame()``") in _flat(text)
    assert _flat("The returned rows include ``status_reason``") in _flat(text)
    assert _flat("configured-output readiness table instead of resolving QC paths") in _flat(text)
    assert _flat("``StandardQCInputResult.status_frame()``") in _flat(text)
    assert _flat("output group without notebook-local Step 1 path/table plumbing") in _flat(text)
    assert _flat("output-group table mapping") not in _flat(text)
    assert _flat("confirm input row counts and configured output paths") in _flat(text)
    assert _flat("The frame uses normalized ``name``,\n       ``artifact_label``, ``artifact_role``, ``status_reason``,\n       ``resolved_path``") in _flat(text)
    forbidden_modules = (
        "spatial_vtk.qc.build.filtering",
        "spatial_vtk.qc.build.inventory",
        "spatial_vtk.qc.build.spectral",
        "spatial_vtk.qc.build.workflow",
        "spatial_vtk.qc.review.tables",
        "spatial_vtk.qc.summary.rules",
    )
    for module_name in forbidden_modules:
        assert _flat(f".. automodule:: {module_name}") not in _flat(text)


def test_io_api_docs_use_public_workflow_helpers():
    docs = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "api" / "io.rst"
    text = docs.read_text(encoding="utf-8")

    assert _flat("Start with ``spatial_vtk.io``") in _flat(text)
    assert _flat("standard result-object loaders and compact workflow\nhelpers") in _flat(text)
    assert _flat("Direct configured-input, output-group, readiness, and table helpers remain\npublic") in _flat(text)
    assert _flat("Public helpers exposed by ``spatial_vtk.io``") in _flat(text)
    assert _flat(".. automodule:: spatial_vtk.io\n") in _flat(text)
    import_block = text.split("from spatial_vtk.io import (", 1)[1].split(")", 1)[0]
    for helper in (
        "load_standard_ingest_workflow_outputs",
        "prepare_metadata_tables_from_config",
        "preprocess_waveforms_from_config",
        "build_record_coverage_from_config",
        "metric_plan_from_config",
    ):
        assert helper in import_block
    for helper in (
        "load_configured_input_paths",
        "load_configured_input_tables",
        "metadata_tables_readiness_from_config",
        "output_group",
        "preprocessed_waveform_output_group",
        "preprocessing_readiness_from_config",
        "record_coverage_readiness_from_config",
        "preprocess_waveform_files",
        "read_config_table",
        "write_output_table",
    ):
        assert helper not in import_block
    direct_import_block = text.split(
        "Direct configured-input, output-group, readiness, and table helpers remain",
        1,
    )[1].split(".. automodule:: spatial_vtk.io", 1)[0]
    for helper in (
        "load_configured_input_paths",
        "load_configured_input_tables",
        "metadata_tables_readiness_from_config",
        "output_group",
        "output_readiness",
        "preprocessed_waveform_output_group",
        "preprocessing_readiness_from_config",
        "preview_output_table",
        "read_config_table",
        "record_coverage_readiness_from_config",
        "write_output_table",
    ):
        assert helper in direct_import_block
    for helper in (
        "output_group",
        "preprocessed_waveform_output_group",
        "load_standard_ingest_workflow_outputs",
        "MetadataPreparationResult",
        "output_readiness",
        "OutputReadiness",
        "load_configured_input_paths",
        "load_configured_input_tables",
        "MetricPlan",
        "metric_plan_from_config",
        "event_display_label",
        "event_ids_from_records",
        "event_label_preview_frame",
        "event_rows_for_records",
        "first_nonempty_table_value",
        "metadata_tables_readiness_from_config",
        "prepare_metadata_tables_from_config",
        "preprocessing_readiness_from_config",
        "preprocess_waveforms_from_config",
        "WaveformPreprocessingSummaryResult",
        "record_coverage_readiness_from_config",
        "RecordCoverageWorkflowResult",
        "build_record_coverage_from_config",
        "read_bounded_table",
        "preview_table",
        "write_output_table",
        "load_output_table",
    ):
        assert helper in text
    helper_table = text.split("Public helpers exposed by ``spatial_vtk.io``", 1)[1].split(
        "Metadata and Inventories",
        1,
    )[0]
    assert helper_table.index("``load_standard_ingest_workflow_outputs``") < helper_table.index(
        "``output_group``"
    )
    assert helper_table.count("``load_standard_ingest_workflow_outputs``") == 1
    assert _flat("Lower-level configured output-group helper for custom scripts") in _flat(helper_table)
    assert _flat("when no standard workflow result object exists\n       yet") in _flat(helper_table)
    assert _flat("metadata row-count summary") in _flat(text)
    assert _flat("``run_metadata_step_if_needed()``") in _flat(helper_table)
    assert _flat("``run_preprocessing_step_if_needed()``") in _flat(helper_table)
    assert _flat("``run_record_coverage_step_if_needed()``") in _flat(helper_table)
    assert _flat("``MetricPlan.summary_frame()``") in _flat(text)
    assert _flat("``status_reason``, ``exists``, ``resolved_path``, and ``path`` columns") in _flat(text)
    assert _flat("readiness status, ``status_reason`` values, paths, and\n       row counts") in _flat(text)
    assert _flat("Use ``preview_table()`` and\n       ``preview_tables()`` for bounded table previews") in _flat(text)
    assert _flat("reserve\n       ``load_table()`` and ``load_tables()`` for explicit full-table reads") in _flat(text)
    assert _flat("``status_frame()`` and\n       ``output_group_status_frame()`` include clear ``resolved_path`` values\n       plus ``output_key``, ``kind``, ``required``, ``artifact_label``") in _flat(text)
    assert _flat("``artifact_role``, ``status``, ``readiness``, ``message``, and\n       ``suggested_action`` columns") in _flat(text)
    assert _flat("notebooks.") in _flat(text)
    output_paths_text = (
        pathlib.Path(__file__).resolve().parents[1] / "src/spatial_vtk/io/output_paths.py"
    ).read_text(encoding="utf-8")
    assert _flat("read_table(...).head()") not in _flat(output_paths_text)


def test_metrics_package_reexports_workflow_surface():
    """Top-level metrics should expose the curated workflow API used by docs and CLI."""

    root = pathlib.Path(__file__).resolve().parents[1]
    workflow_tree = ast.parse((root / "src" / "spatial_vtk" / "metrics" / "workflow" / "__init__.py").read_text(encoding="utf-8"))
    metrics_tree = ast.parse((root / "src" / "spatial_vtk" / "metrics" / "__init__.py").read_text(encoding="utf-8"))

    def literal_items(tree: ast.Module, name: str) -> set[str]:
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == name:
                        if isinstance(node.value, (ast.List, ast.Set)):
                            return {str(elt.value) for elt in node.value.elts if isinstance(elt, ast.Constant)}
        return set()

    workflow_exports = literal_items(workflow_tree, "__all__")
    metrics_workflow_exports = literal_items(metrics_tree, "_WORKFLOW_EXPORTS")
    assert workflow_exports <= metrics_workflow_exports


def test_spatial_api_docs_use_public_plot_and_map_entry_points():
    docs = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "api" / "spatial.rst"
    text = docs.read_text(encoding="utf-8")
    workflow_source = (
        pathlib.Path(__file__).resolve().parents[1] / "src" / "spatial_vtk" / "spatial" / "workflow.py"
    ).read_text(encoding="utf-8")
    assert _flat(".. automodule:: spatial_vtk.spatial.calculate\n") in _flat(text)
    assert _flat("helpers from the stable ``spatial_vtk.spatial`` package entry") in _flat(text)
    assert _flat("calculate implementation modules are\nimplementation organization") in _flat(text)
    assert _flat("Start with ``spatial_vtk.spatial`` for spatial-statistics") in _flat(text)
    assert _flat("from spatial_vtk.spatial import (") in _flat(text)
    assert _flat("load_standard_spatial_workflow_output_status") in _flat(text)
    assert _flat("Direct config-backed spatial helpers remain public for scripts, generated\nworkers, and custom orchestration") in _flat(text)
    notebook_spatial_import = text.split("Direct config-backed spatial helpers remain public", maxsplit=1)[0]
    direct_spatial_import = text.split("Direct config-backed spatial helpers remain public", maxsplit=1)[1].split(
        "Individual plot and map functions are available",
        maxsplit=1,
    )[0]
    assert _flat("load_standard_spatial_workflow_output_status") in _flat(notebook_spatial_import)
    assert _flat("load_standard_geojson_workflow_output_status") in _flat(notebook_spatial_import)
    assert _flat("run_geojson_region_summary_workflow_from_config") not in _flat(notebook_spatial_import)
    assert _flat("run_boundary_corridor_workflow_from_config") not in _flat(notebook_spatial_import)
    assert _flat("run_geojson_region_summary_workflow_from_config") in _flat(direct_spatial_import)
    assert _flat("run_boundary_corridor_workflow_from_config") in _flat(direct_spatial_import)
    assert _flat("Routine notebooks should render standard spatial figures through the result\nobjects") in _flat(text)
    assert _flat("spatial_outputs = load_standard_spatial_workflow_output_status(cfg=cfg)") in _flat(text)
    assert _flat("spatial_figure_suite = spatial_outputs.write_figure_suite(settings)") in _flat(text)
    assert _flat("Individual plot and map functions are available for focused scripts that\nalready own filtered spatial tables") in _flat(text)
    assert text.index("load_standard_spatial_workflow_output_status") < text.index("run_spatial_statistics_workflow_from_config")
    assert _flat("Display the run/skip/submission payload") in _flat(text)
    assert _flat("``spatial_vtk.config.display_notebook_step_result``") in _flat(text)
    assert _flat("``StandardSpatialWorkflowOutputStatusResult.status_frame()``") in _flat(text)
    assert _flat("``StandardSpatialWorkflowOutputStatusResult.display_table_previews(...)``") in _flat(text)
    assert _flat("``StandardSpatialWorkflowOutputResult`` is the standard Step 4 output bundle") in _flat(text)
    assert _flat("``status_frame()`` and\n``summary_frame()`` methods") in _flat(text)
    assert _flat("run_spatial_statistics_workflow_from_config") in _flat(text)
    assert _flat("run_geojson_region_summary_workflow_from_config") in _flat(text)
    assert _flat("run_boundary_corridor_workflow_from_config") in _flat(text)
    assert _flat("The Step 3 metric table is read with a spatial event-row\n       column projection.") in _flat(text)
    assert _flat("the Step 3 metric table is read with only the columns needed by\n       spatial event-row GeoJSON figures") in _flat(text)
    assert _flat("Pattern-similarity derived outputs read only\n       the metric columns they need") in _flat(text)
    assert _flat("Public helpers exposed by ``spatial_vtk.spatial``") in _flat(text)
    for helper in (
        "load_standard_spatial_workflow_output_status",
        "load_standard_spatial_workflow_outputs",
        "load_standard_geojson_workflow_output_status",
        "load_standard_geojson_plotting_inputs",
        "load_standard_additional_plotting_output_status",
        "load_standard_additional_plotting_inputs",
        "run_spatial_derived_outputs_workflow_from_config",
        "spatial_workflow_failure_frame",
        "spatial_correlation_preview_frame",
        "spatial_metric_table_frame",
        "spatial_metric_product_frames",
        "spatial_metric_product_summary_frame",
        "spatial_pca_product_frames",
        "station_bias_preview_frame",
        "spatial_statistics_settings_from_config",
        "build_path_table",
        "summarize_residuals_by_path_bin",
        "annotate_points_with_geojson",
        "classify_paths_with_geojson",
        "geojson_metric_region_frame",
        "geojson_metric_subset_frame",
        "build_station_edge_corridors",
        "corridor_record_pair_frame",
        "corridor_record_preview_frame",
        "event_station_records_matching_pairs",
        "geojson_matched_record_frame",
        "select_records_by_corridors",
    ):
        assert helper in text
    assert _flat("Routine notebooks\n       should usually call this through the standard status result above") in _flat(text)
    assert _flat("product summaries without notebook-local path/table plumbing") in _flat(text)
    assert _flat("region and corridor figure suites without notebook-local path/table\n       plumbing") in _flat(text)
    assert _flat("boxplot, and heatmap figures without\n       notebook-local path/table plumbing") in _flat(text)
    assert _flat("configured output\n       group without notebook-local output-group or config-table path\n       plumbing") in _flat(text)
    assert _flat("output-group table mappings") not in _flat(text)
    assert _flat("notebook-local table/path plumbing") not in _flat(text)
    assert _flat("config-table plumbing") not in _flat(text)
    assert _flat("remembers the config used to create it") in _flat(text)
    assert _flat("``write_figure_suite(...)`` inherits that\nstored config by default") in _flat(text)
    assert _flat("explicit ``cfg=`` override") in _flat(text)
    assert _flat("display_table_previews(nrows=...)") in _flat(text)
    assert _flat("status result retains its config") in _flat(text)
    assert _flat("display_metric_source_preview(nrows=...)") in _flat(text)
    assert _flat("concrete loaders are imported lazily from ``spatial_vtk.spatial.plot``") in _flat(workflow_source)
    assert _flat("run_geojson_summary_step_if_needed(...)") in _flat(workflow_source)
    assert _flat("run_corridor_step_if_needed(...)") in _flat(workflow_source)
    assert _flat("large-run notebooks do not need output-group or path plumbing") in _flat(workflow_source)
    assert _flat("display_metric_source_preview(...)") in _flat(workflow_source)
    assert _flat("write_waveform_comparison(...)") in _flat(workflow_source)
    assert _flat("without loading full metric tables") in _flat(workflow_source)
    assert _flat("from spatial_vtk.spatial.plot import (") in _flat(text)
    first_plot_import = text.split("from spatial_vtk.spatial.plot import (", 1)[1].split(")", 1)[0]
    assert _flat("plot_correlogram") in _flat(first_plot_import)
    assert _flat("plot_distance_correlation_by_metric") in _flat(first_plot_import)
    assert _flat("write_large_run_spatial_figure_suite_from_notebook_settings") not in _flat(first_plot_import)
    assert _flat("write_standard_spatial_map_figures") not in _flat(first_plot_import)
    assert _flat("write_standard_spatial_diagnostic_figures") not in _flat(first_plot_import)
    assert _flat("from spatial_vtk.spatial.map import (") in _flat(text)
    assert _flat(".. automodule:: spatial_vtk.spatial.plot\n") in _flat(text)
    assert _flat(".. automodule:: spatial_vtk.spatial.map\n") in _flat(text)
    assert _flat("Public plotting helpers and notebook workflow loaders") in _flat(text)
    for helper in (
        "plot_correlogram",
        "plot_semivariogram",
        "plot_directional_correlogram",
        "plot_distance_correlation_by_metric",
        "plot_residual_correlation",
        "plot_block_holdout_scatter",
        "plot_cluster_solution_scores",
        "plot_cluster_feature_heatmap",
        "plot_geology_contrast",
        "plot_path_bin_summary",
        "plot_pca_explained_variance",
        "plot_pca_feature_loadings",
        "RegionFigureResult",
        "write_large_run_geojson_region_figures_from_outputs",
        "write_large_run_geojson_region_figures_from_notebook_settings",
        "write_large_run_region_boxplot_from_outputs",
        "write_large_run_region_boxplot_from_notebook_settings",
        "write_standard_spatial_diagnostic_figures",
        "write_standard_spatial_map_figures",
    ):
        assert helper in text
    helper_table = text.split("Public plotting helpers and notebook workflow loaders", 1)[1].split(
        "Large-Run Spatial Figure Suite",
        1,
    )[0]
    assert helper_table.index("``load_standard_spatial_workflow_output_status``") < helper_table.index(
        "``write_large_run_spatial_figure_suite_from_notebook_settings``"
    )
    assert helper_table.index("``load_standard_geojson_workflow_output_status``") < helper_table.index(
        "``write_large_run_geojson_region_figures_from_notebook_settings``"
    )
    assert helper_table.index("``load_standard_additional_plotting_output_status``") < helper_table.index(
        "``write_large_run_region_boxplot_from_notebook_settings``"
    )
    assert _flat("Routine Step 4 notebooks should start\n       here") in _flat(helper_table)
    assert _flat("Lower-level Step 4 figure-suite writer for scripts or compatibility\n       paths") in _flat(helper_table)
    assert _flat("Lower-level Step 5 script helper") in _flat(helper_table)
    assert _flat("Compatibility helper for scripts that need the Step 6 region boxplot") in _flat(helper_table)
    assert _flat("prepare_spatial_figure_context") not in _flat(helper_table)
    assert _flat("SpatialFigureContext") not in _flat(helper_table)
    assert _flat("Plot custom spatial metric distributions from prepared tables.") in _flat(helper_table)
    assert _flat("Plot generic spatial metric distributions") not in _flat(helper_table)
    assert _flat("per-metric Step 4 product-frame mapping") in _flat(text)
    assert _flat("per-metric Step 4 product frame dictionary") not in _flat(text)
    assert _flat("Public helpers exposed by ``spatial_vtk.spatial.map``") in _flat(text)
    for helper in (
        "plot_station_metric_map",
        "plot_station_metric_map_by_period",
        "plot_metric_map_by_model",
        "plot_model_improvement_map",
        "plot_residual_grid",
        "plot_score_map",
        "plot_event_residual_map",
        "plot_corridor_map",
        "plot_geojson_polygons_map",
        "plot_station_bias_map",
        "plot_cluster_map",
        "plot_pca_mode_map",
        "plot_pca_summary",
    ):
        assert helper in text
    assert _flat(".. autoclass:: spatial_vtk.spatial.plot.SpatialFigureContext") in _flat(text)
    assert _flat(".. autoclass:: spatial_vtk.spatial.plot.RegionFigureResult") in _flat(text)
    assert _flat(".. autoclass:: spatial_vtk.spatial.plot.SpatialSummaryFigureResult") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.spatial.plot.prepare_spatial_figure_context") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.spatial.plot.prepare_spatial_figure_context_from_notebook_settings") in _flat(text)
    assert _flat(".. autoclass:: spatial_vtk.spatial.plot.SpatialFigureSuiteResult") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.spatial.plot.write_large_run_spatial_figure_suite_from_notebook_settings") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.spatial.plot.write_large_run_spatial_summary_figures_from_outputs") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.spatial.plot.write_large_run_geojson_region_figures_from_outputs") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.spatial.plot.write_large_run_geojson_region_figures_from_notebook_settings") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.spatial.plot.write_large_run_region_boxplot_from_outputs") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.spatial.plot.write_large_run_region_boxplot_from_notebook_settings") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.spatial.plot.write_standard_spatial_map_figures") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.spatial.plot.write_standard_spatial_diagnostic_figures") in _flat(text)
    assert _flat("write_large_run_spatial_figure_suite_from_notebook_settings") in _flat(text)
    assert _flat(".. autofunction:: spatial_vtk.spatial.plot.write_standard_spatial_map_figures") in _flat(text)
    assert _flat("prepare_spatial_figure_context_from_notebook_settings,") not in _flat(text)
    assert _flat("Notebook-facing spatial plotting should use the result-object and suite helpers") in _flat(text)
    assert _flat("Advanced Spatial Figure Extension Helpers") in _flat(text)
    assert _flat("not the preferred tutorial or notebook entry\npoints") in _flat(text)
    assert _flat("New notebooks should call\n``load_standard_spatial_workflow_output_status(...).write_figure_suite(...)``") in _flat(text)
    assert _flat("Direct script\n   contexts are verbose by default") in _flat(text)
    assert _flat("The notebook adapter suppresses\n   per-file stdout by default") in _flat(text)
    assert _flat("exact ``figure_paths``") in _flat(text)
    assert _flat("``figure_paths_preview``") in _flat(text)
    assert _flat("``status_reason`` distinguishes written figure\n   families from disabled suites") in _flat(text)
    assert _flat("station_summary_for_item") in _flat(text)
    assert _flat("item_source_rows") in _flat(text)
    assert _flat("``status_frame`` includes normalized ``artifact``") in _flat(text)
    assert _flat("``available_not_loaded``") in _flat(text)
    assert _flat("It uses ``resolved_path`` as the clear path column\n   while preserving ``path`` for compatibility") in _flat(text)
    assert _flat("``SpatialFigureSuiteResult.context_status_frames``") in _flat(text)
    assert _flat("``SpatialFigureSuiteResult.display_context_status(...)``") in _flat(text)
    assert _flat("instead of branching in notebook cells") in _flat(text)
    assert _flat("GeoJSON and region plotting status tables use ``resolved_path``") in _flat(text)
    assert _flat("internal owner tag") in _flat(text)
    assert _flat("overlapping dataframe") in _flat(text)
    assert _flat("``spectral_metric_contract_status``") in _flat(text)
    assert _flat("legacy passband-scoped spectral rows") in _flat(text)
    assert _flat("without notebook-local output-group\n       mapping or plot-function imports") in _flat(text)
    assert _flat("``StandardGeoJSONFigureResult`` exposes\n       ``summary_frame()`` and ``status_frame()``") in _flat(text)
    assert _flat("``StandardGeoJSONCorridorFigureResult``\n       exposes ``status_frame()``") in _flat(text)
    assert _flat("``StandardAdditionalPlottingFigureResult`` exposes\n       ``metric_summary_frame()``") in _flat(text)
    assert _flat("``RegionFigureResult`` and ``RegionBoxplotResult``\n   Return normalized ``status_frame()`` tables") in _flat(text)
    forbidden = (
        "spatial_vtk.spatial.calculate.prepare_stats",
        "spatial_vtk.spatial.calculate.correlation",
        "spatial_vtk.spatial.calculate.clustering",
        "spatial_vtk.spatial.calculate.pca",
        "spatial_vtk.spatial.calculate.geology",
        "spatial_vtk.spatial.calculate.geojson",
        "spatial_vtk.spatial.calculate.corridors",
        "spatial_vtk.spatial.calculate.geometry",
        "spatial_vtk.spatial.calculate.paths",
        "spatial_vtk.spatial.calculate.patterns",
        "spatial_vtk.spatial.calculate.polygon_edges",
        "spatial_vtk.spatial.calculate.rotation",
        "spatial_vtk.spatial.calculate.settings",
        "spatial_vtk.spatial.calculate.workflow",
        "spatial_vtk.spatial.plot.correlation",
        "spatial_vtk.spatial.plot.large_run",
        "spatial_vtk.spatial.plot.metrics",
        "spatial_vtk.spatial.plot.pca",
        "spatial_vtk.spatial.map.basemaps",
        "spatial_vtk.spatial.map.correlation",
        "spatial_vtk.spatial.map.geojson",
        "spatial_vtk.spatial.map.metrics",
        "spatial_vtk.spatial.map.pca",
        "spatial_vtk.spatial.map.path.corridors",
        "spatial_vtk.spatial.map.path.residuals",
    )
    for token in forbidden:
        assert token not in text


def test_core_api_docs_show_stable_start_here_imports():
    """Major API pages should name the routine package-level import surfaces."""

    docs_root = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "api"
    expectations = {
        "io.rst": [
            "Start with ``spatial_vtk.io``",
            "from spatial_vtk.io import (",
            "output_group",
            "prepare_event_station_table",
            "metadata_tables_readiness_from_config",
            "preprocessing_readiness_from_config",
            "preprocess_waveform_files",
            "record_coverage_readiness_from_config",
        ],
        "metrics.rst": [
            "Start with ``spatial_vtk.metrics``",
            "from spatial_vtk.metrics import (",
            "plan_metric_tasks_from_config",
            "metric_manifest_batch_status",
            "metric_slurm_submission_readiness",
            "metric_slurm_submission_readiness_from_config",
            "load_standard_metric_workflow_outputs",
            "write_metric_outputs_from_config",
            "metric_workflow_output_input_columns",
        ],
        "qc.rst": [
            "Start with ``spatial_vtk.qc``",
            "from spatial_vtk.qc import (",
            "run_qc_inventory_from_config",
            "write_qc_inventory_overlap_from_config",
            "run_qc_summary_workflow_from_config",
        ],
        "spatial.rst": [
            "Start with ``spatial_vtk.spatial``",
            "from spatial_vtk.spatial import (",
            "from spatial_vtk.spatial.plot import",
            "from spatial_vtk.spatial.map import",
        ],
    }
    for filename, snippets in expectations.items():
        text = (docs_root / filename).read_text(encoding="utf-8")
        for snippet in snippets:
            assert snippet in text, f"{filename} does not document {snippet!r}"


def _documented_import_names(text: str, module_name: str) -> set[str]:
    """Return names imported from one module in literal docs examples."""

    names: set[str] = set()
    block_pattern = re.compile(
        rf"from {re.escape(module_name)} import \(\n(?P<body>.*?)\n\s*\)",
        re.DOTALL,
    )
    for match in block_pattern.finditer(text):
        for line in match.group("body").splitlines():
            name = line.strip().rstrip(",")
            if name and not name.startswith("#"):
                names.add(name)

    line_pattern = re.compile(
        rf"^\s*from {re.escape(module_name)} import (?P<body>[A-Za-z0-9_, ]+)$",
        re.MULTILINE,
    )
    for match in line_pattern.finditer(text):
        for name in match.group("body").split(","):
            name = name.strip()
            if name:
                names.add(name)
    return names


def _literal_export_names(source_path: pathlib.Path, assignment_names: tuple[str, ...]) -> set[str]:
    """Read simple string export assignments without importing optional deps."""

    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    exports: set[str] = set()
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(
            isinstance(target, ast.Name) and target.id in assignment_names
            for target in node.targets
        ):
            continue
        value = node.value
        if isinstance(value, (ast.List, ast.Set, ast.Tuple)):
            exports.update(
                str(elt.value)
                for elt in value.elts
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            )
        elif isinstance(value, ast.Dict):
            exports.update(
                str(key.value)
                for key in value.keys
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            )
    return exports


def _public_exports_for_docs_module(root: pathlib.Path, module_name: str) -> set[str]:
    """Return public exports for API-reference import examples."""

    source_root = root / "src" / "spatial_vtk"
    source_map = {
        "spatial_vtk.io": (source_root / "io" / "__init__.py", ("__all__",)),
        "spatial_vtk.metrics": (
            source_root / "metrics" / "__init__.py",
            ("_CALCULATE_EXPORTS", "_WORKFLOW_EXPORTS"),
        ),
        "spatial_vtk.metrics.plot": (
            source_root / "metrics" / "plot" / "__init__.py",
            ("_EXPORT_MODULES",),
        ),
        "spatial_vtk.qc": (
            source_root / "qc" / "__init__.py",
            ("_BUILD_EXPORTS", "_REVIEW_EXPORTS", "_SUMMARY_EXPORTS", "_SLURM_EXPORTS"),
        ),
        "spatial_vtk.spatial": (
            source_root / "spatial" / "calculate" / "__init__.py",
            ("__all__",),
        ),
        "spatial_vtk.spatial.plot": (
            source_root / "spatial" / "plot" / "__init__.py",
            ("_EXPORT_MODULES",),
        ),
        "spatial_vtk.spatial.map": (
            source_root / "spatial" / "map" / "__init__.py",
            ("_EXPORT_MODULES",),
        ),
    }
    source_path, assignment_names = source_map[module_name]
    # Some packages build ``__all__`` from their lazy export map (for example
    # ``__all__ = sorted(_EXPORT_MODULES)``), which a literal parse cannot see.
    runtime_exports = set(getattr(importlib.import_module(module_name), "__all__", ()))
    return _literal_export_names(source_path, assignment_names) | runtime_exports


def test_api_reference_import_examples_match_public_exports():
    """Start-here import examples should only name public package exports."""

    root = pathlib.Path(__file__).resolve().parents[1]
    docs_root = root / "docs" / "reference" / "api"
    docs_text = "\n".join(
        (docs_root / name).read_text(encoding="utf-8")
        for name in ("io.rst", "metrics.rst", "qc.rst", "spatial.rst")
    )
    public_modules = (
        "spatial_vtk.io",
        "spatial_vtk.metrics",
        "spatial_vtk.metrics.plot",
        "spatial_vtk.qc",
        "spatial_vtk.spatial",
        "spatial_vtk.spatial.plot",
        "spatial_vtk.spatial.map",
    )
    for module_name in public_modules:
        documented = _documented_import_names(docs_text, module_name)
        assert documented, f"{module_name} has no API-reference import example"
        exports = _public_exports_for_docs_module(root, module_name)
        missing = documented - exports
        assert not missing, f"{module_name} docs import non-public names: {sorted(missing)}"


def test_committed_tutorial_scenario_uses_committed_lightweight_inputs():
    """Fresh-clone tutorials should point at committed NPZ/dataframe inputs."""

    root = pathlib.Path(__file__).resolve().parents[1]
    config_path = root / "data" / "examples" / "configuration" / "example_spatial_vtk_config.yaml"
    text = config_path.read_text(encoding="utf-8")
    expected_snippets = (
        'observed_template: "{root_dir}/data/examples/example_five_event_subset/'
        'waveforms_npz/observed/{event_id}/{station}.npz"',
        'synthetic_template: "{root_dir}/data/examples/example_five_event_subset/'
        'waveforms_npz/synthetics/{model}/{event_id}/{station}.npz"',
        'station_metadata: "{root_dir}/data/examples/example_five_event_subset/'
        'metadata/selected_stations.csv"',
        'event_metadata: "{root_dir}/data/examples/example_five_event_subset/'
        'metadata/events.csv"',
        'event_station_table: "{root_dir}/data/examples/example_five_event_subset/'
        'metadata/selected_event_stations.csv"',
        'site_metadata: "{root_dir}/data/examples/data_formats/'
        'example_site_metadata.csv"',
        'region_geojson: "{root_dir}/data/examples/example_five_event_subset/'
        'metadata/example_path_regions.geojson"',
        'metric_snapshot: "{root_dir}/data/examples/data_formats/'
        'example_metrics_snapshot.csv"',
        'metric_figure_snapshot: "{root_dir}/data/examples/data_formats/'
        'example_metrics_large_qc_passed.parquet"',
    )
    for snippet in expected_snippets:
        assert snippet in text

    required_files = (
        "data/examples/example_five_event_subset/metadata/selected_stations.csv",
        "data/examples/example_five_event_subset/metadata/events.csv",
        "data/examples/example_five_event_subset/metadata/selected_event_stations.csv",
        "data/examples/example_five_event_subset/metadata/example_path_regions.geojson",
        "data/examples/data_formats/example_site_metadata.csv",
        "data/examples/data_formats/example_metrics_snapshot.csv",
        "data/examples/data_formats/example_metrics_large_qc_passed.parquet",
    )
    tracked_files = set(
        subprocess.run(
            ["git", "ls-files"],
            cwd=root,
            text=True,
            capture_output=True,
            check=True,
        ).stdout.splitlines()
    )
    for relative_path in required_files:
        assert (root / relative_path).exists(), relative_path
        assert relative_path in tracked_files, relative_path

    observed_npz = sorted(
        (root / "data/examples/example_five_event_subset/waveforms_npz/observed").glob("*/*.npz")
    )
    synthetic_npz = sorted(
        (root / "data/examples/example_five_event_subset/waveforms_npz/synthetics").glob("*/*/*.npz")
    )
    assert len(observed_npz) >= 100
    assert len(synthetic_npz) >= 100
    missing_observed = [
        str(path.relative_to(root))
        for path in observed_npz
        if str(path.relative_to(root)) not in tracked_files
    ]
    missing_synthetic = [
        str(path.relative_to(root))
        for path in synthetic_npz
        if str(path.relative_to(root)) not in tracked_files
    ]
    assert not missing_observed
    assert not missing_synthetic


def test_spatial_package_docstring_describes_namespace_boundary():
    """The top-level spatial package should explain where plotting imports live."""

    source = (
        pathlib.Path(__file__).resolve().parents[1] / "src" / "spatial_vtk" / "spatial" / "__init__.py"
    ).read_text(encoding="utf-8")
    assert _flat("stable import surface for spatial calculations") in _flat(source)
    assert _flat("spatial_vtk.spatial.plot") in _flat(source)
    assert _flat("spatial_vtk.spatial.map") in _flat(source)


def test_core_package_docstrings_describe_public_entry_points():
    """Top-level package docs should steer notebooks to stable import surfaces."""

    root = pathlib.Path(__file__).resolve().parents[1] / "src" / "spatial_vtk"
    io_source = (root / "io" / "__init__.py").read_text(encoding="utf-8")
    config_source = (root / "config" / "__init__.py").read_text(encoding="utf-8")
    visualize_source = (root / "visualize" / "__init__.py").read_text(encoding="utf-8")

    assert "``spatial_vtk.io`` is the public import surface" in io_source
    assert "Routine notebooks should start here" in io_source
    assert "lower-level metadata, preprocessing, table, output-path, or\nmanifest modules" in io_source
    assert "The requested public helper." in io_source
    assert "The requested helper from its implementation module." not in io_source

    assert "``spatial_vtk.config`` is the public import surface" in config_source
    assert "notebook run contexts" in config_source
    assert "rather than reaching into runtime, output, or notebook\nimplementation modules directly" in config_source
    assert "add a stable re-export here before using a\nlower-level config helper in notebook code" in config_source

    assert "``spatial_vtk.visualize`` is the public import surface" in visualize_source
    assert "``spatial_vtk.visualize.context``" in visualize_source
    assert "lower-level utility modules" in visualize_source
    assert "package remains lazy" in visualize_source


def test_api_reference_uses_public_config_and_io_entry_points():
    """API docs should document public re-exports before implementation modules."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    config_docs = repo_root / "docs" / "reference" / "api" / "config.rst"
    io_docs = repo_root / "docs" / "reference" / "api" / "io.rst"
    docs_conf = repo_root / "docs" / "conf.py"

    config_text = config_docs.read_text(encoding="utf-8")
    io_text = io_docs.read_text(encoding="utf-8")
    conf_text = docs_conf.read_text(encoding="utf-8")

    assert ".. automodule:: spatial_vtk.config" in config_text
    assert ".. automodule:: spatial_vtk.config.runtime" not in config_text
    assert "spatial_vtk.config.SpatialVTKConfig" in config_text
    assert "spatial_vtk.config.load_config" in config_text
    assert "reach into implementation modules directly" in config_text

    assert ".. automodule:: spatial_vtk.io" in io_text
    assert ".. automodule:: spatial_vtk.io.output_paths" not in io_text
    assert "spatial_vtk.io.OutputGroup" in io_text
    assert "spatial_vtk.io.output_group" in io_text
    assert "spatial_vtk.io.output_readiness" in io_text

    assert '"spatial_vtk.io.output_paths"' not in conf_text


def test_visualize_api_docs_use_public_entry_points():
    docs = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "api" / "visualize.rst"
    text = docs.read_text(encoding="utf-8")
    assert _flat("Public helpers exposed by ``spatial_vtk.visualize``") in _flat(text)
    assert _flat("from spatial_vtk.visualize import (") in _flat(text)
    import_block = text.split("from spatial_vtk.visualize import (", 1)[1].split(")", 1)[0]
    assert _flat("display_dashboard_output_previews,") in _flat(import_block)
    assert _flat("display_dashboard_preparation_result,") in _flat(import_block)
    assert _flat("figure_sidecar_status_frame,") in _flat(import_block)
    assert _flat("launch_configured_dashboards_from_notebook_settings,") in _flat(import_block)
    assert _flat("prepare_configured_dashboard_datasets_from_notebook_settings,") in _flat(import_block)
    assert _flat("dashboard_output_readiness,") not in _flat(import_block)
    assert _flat("dashboard_output_status_frame,") not in _flat(import_block)
    assert _flat("dashboard_readiness_summary_frame,") not in _flat(import_block)
    assert _flat("write_waveform_comparison_from_notebook_settings,") not in _flat(import_block)
    assert _flat("write_configured_dashboard_datasets,") not in _flat(import_block)
    diagnostics_block = text.split("When a dashboard tab is blank or unexpectedly sparse", 1)[1].split(
        "The readiness and status frames are intentionally small.",
        1,
    )[0]
    assert _flat("dashboard_output_readiness,") in _flat(diagnostics_block)
    assert _flat("dashboard_output_status_frame,") in _flat(diagnostics_block)
    assert _flat("dashboard_readiness_summary_frame,") in _flat(diagnostics_block)
    assert text.index("``write_waveform_comparison_from_notebook_settings``") < text.index(
        "``write_waveform_comparison_from_outputs``"
    )
    assert text.index("``prepare_configured_dashboard_datasets_from_notebook_settings``") < text.index(
        "``write_configured_dashboard_datasets``"
    )
    assert text.index("``launch_configured_dashboards_from_notebook_settings``") < text.index(
        "``launch_configured_metrics_dashboard``"
    )
    for helper in (
        "plot_station_event_beachball_map",
        "write_context_figures_from_outputs",
        "write_large_run_context_figures_from_outputs",
        "plot_retention_summary",
        "plot_event_station_retention_heatmap",
        "write_qc_figures_from_outputs",
        "write_large_run_qc_figures_from_outputs",
        "plot_observed_synthetic_record_section",
        "write_waveform_comparison_from_outputs",
        "write_waveform_comparison_from_notebook_settings",
        "write_large_run_waveform_comparison_from_outputs",
        "finish_figure_with_sidecar",
        "write_figure_row_sidecar",
        "figure_sidecar_status_frame",
        "dashboard_output_readiness",
        "write_configured_dashboard_datasets",
        "prepare_configured_dashboard_datasets_from_notebook_settings",
        "display_dashboard_output_previews",
        "display_dashboard_preparation_result",
        "dashboard_readiness_summary_frame",
        "dashboard_output_status_frame",
        "preview_dashboard_summary_tables",
        "launch_configured_dashboards_from_notebook_settings",
        "launch_configured_metrics_dashboard",
        "launch_configured_qc_dashboard",
    ):
        assert helper in text
    assert _flat(".. automodule:: spatial_vtk.visualize.context\n") in _flat(text)
    assert _flat(".. automodule:: spatial_vtk.visualize.dashboard\n") in _flat(text)
    assert _flat(".. automodule:: spatial_vtk.visualize.qc\n") in _flat(text)
    assert _flat(".. automodule:: spatial_vtk.visualize.waveforms\n") in _flat(text)
    assert _flat("Shared figure helpers that are useful in scripts or package\nextension code are exposed through ``spatial_vtk.visualize``") in _flat(text)
    assert _flat("spatial_vtk.visualize.FigureSidecarResult") in _flat(text)
    assert _flat("Normalized figure\n       status tables include ``status_reason``") in _flat(text)
    assert _flat("spatial_vtk.visualize.add_figure_family_sidecar_status") in _flat(text)
    assert _flat("spatial_vtk.visualize.apply_figure_context") in _flat(text)
    assert _flat("spatial_vtk.visualize.build_record_section_rows") in _flat(text)
    assert _flat("spatial_vtk.visualize.default_figure_paths") in _flat(text)
    assert _flat("spatial_vtk.visualize.finish_figure_with_sidecar") in _flat(text)
    assert _flat("spatial_vtk.visualize.figure_sidecar_status_frame") in _flat(text)
    assert _flat("spatial_vtk.visualize.plot_observed_synthetic_record_section") in _flat(text)
    assert _flat("Routine notebooks should use the context helpers re-exported by\n``spatial_vtk.visualize``") in _flat(text)
    assert _flat("Routine notebooks should use the QC helpers re-exported by\n``spatial_vtk.visualize``") in _flat(text)
    assert _flat("Routine notebooks\nshould use the waveform helpers re-exported by ``spatial_vtk.visualize``") in _flat(text)
    assert _flat("can import context helpers from ``spatial_vtk.visualize.context``") in _flat(text)
    assert _flat("can import QC visualization helpers from ``spatial_vtk.visualize.qc``") in _flat(text)
    assert _flat("can\nimport waveform figure helpers from ``spatial_vtk.visualize.waveforms``") in _flat(text)
    assert _flat("Import context helpers from ``spatial_vtk.visualize.context`` in\nnotebooks") not in _flat(text)
    assert _flat("Import QC visualization helpers from ``spatial_vtk.visualize.qc``\nin notebooks") not in _flat(text)
    assert _flat("Import waveform\nfigure helpers from ``spatial_vtk.visualize.waveforms`` in notebooks") not in _flat(text)
    assert _flat("Import routine dashboard\nhelpers from ``spatial_vtk.visualize``") in _flat(text)
    assert _flat("metrics dashboard row dataset") in _flat(text)
    assert _flat("configured ``metrics_dashboard`` row\ndataset directory") in _flat(text)
    assert _flat("``dashboard_summaries`` summary tables used by the overview") in _flat(text)
    assert _flat("internal output registry names") in _flat(text)
    assert _flat("row-level metric dataset root") not in _flat(text)
    assert _flat("pass explicit roots") not in _flat(text)
    assert _flat("when their output\nroots are omitted") not in _flat(text)
    assert _flat("other configured\nmetric-value coverage") in _flat(text)
    assert _flat("generic metric-value\ncoverage") not in _flat(text)
    assert _flat("``metrics_dashboard_root``") not in _flat(text)
    assert _flat("pass ``metrics_dataset_dir`` and\n``dashboard_summary_table_dir`` to ``launch_metrics_dashboard``") in _flat(text)
    assert _flat("``metrics_root`` and ``summary_root`` keyword arguments remain supported") in _flat(text)
    assert _flat("pass ``qc_trace_summary_table`` to ``launch_qc_dashboard``") in _flat(text)
    assert _flat("resolve the configured ``qc_trace_summary`` output without an explicit\ntable path") in _flat(text)
    assert _flat("Missing sidecar directories and existing empty sidecar directories") in _flat(text)
    assert _flat("``sidecar_dir_exists``") in _flat(text)

    forbidden_modules = (
        "spatial_vtk.visualize.context.figures",
        "spatial_vtk.visualize.context.maps",
        "spatial_vtk.visualize.qc.overview",
        "spatial_vtk.visualize.qc.retention",
        "spatial_vtk.visualize.qc.samples",
        "spatial_vtk.visualize.waveforms.comparison",
        "spatial_vtk.visualize.waveforms.overlays",
        "spatial_vtk.visualize.waveforms.radial_sections",
        "spatial_vtk.visualize.waveforms.record_sections",
        "spatial_vtk.visualize.waveforms.station_event",
        "spatial_vtk.visualize.dashboard.charts",
        "spatial_vtk.visualize.dashboard.contracts",
        "spatial_vtk.visualize.dashboard.export",
        "spatial_vtk.visualize.dashboard.exports",
        "spatial_vtk.visualize.dashboard.filters",
        "spatial_vtk.visualize.dashboard.labels",
        "spatial_vtk.visualize.dashboard.launch",
        "spatial_vtk.visualize.dashboard.maps",
        "spatial_vtk.visualize.dashboard.tables",
        "spatial_vtk.visualize.figure_context",
        "spatial_vtk.visualize.figure_io",
        "spatial_vtk.visualize.figure_sidecars",
        "spatial_vtk.visualize.fit",
        "spatial_vtk.visualize.record_sections",
        "spatial_vtk.visualize.selection",
    )
    for module_name in forbidden_modules:
        assert _flat(f".. automodule:: {module_name}") not in _flat(text)
    assert _flat("When a dashboard tab is blank or unexpectedly sparse") in _flat(text)
    assert _flat("from spatial_vtk.visualize import (") in _flat(text)
    assert _flat("dashboard_output_status_frame") in _flat(text)
    assert _flat("dashboard_readiness_summary_frame") in _flat(text)
    assert _flat("dashboard_summary_table_contracts") in _flat(text)
    assert _flat("The readiness and status frames are intentionally small") in _flat(text)
    assert _flat("``artifact_label``") in _flat(text)
    assert _flat("``resolved_path`` as the clear path column") in _flat(text)
    assert _flat("``dashboard_tabs``") in _flat(text)
    assert _flat("``suggested_action``") in _flat(text)
    assert _flat("``tab_ready`` and\n``tab_message`` add dashboard-tab readiness") in _flat(text)
    assert _flat("``required_columns`` / ``missing_columns`` / ``tab_message`` /\n``map_message``") in _flat(text)
    assert _flat("SVTK_METRICS_DASHBOARD_ROW_LIMIT") in _flat(text)
    assert _flat("Maximum row-level records") in _flat(text)
    assert _flat("SVTK_QC_DASHBOARD_MAX_ROWS") in _flat(text)
    assert _flat("Maximum trace-summary rows") in _flat(text)
    assert _flat("Public dashboard helpers exposed by ``spatial_vtk.visualize``") in _flat(text)
    assert _flat("The same helpers remain available from ``spatial_vtk.visualize.dashboard``") in _flat(text)
    assert _flat("Large-run notebooks\nset ``prepare_locally=False``") in _flat(text)
    assert _flat("``run_if_needed(...)`` method") in _flat(text)
    assert _flat("display_output_previews(nrows=...)") in _flat(text)
    assert _flat("bounded output previews through the\n       returned ``DashboardDatasetPreparationResult``") in _flat(text)
    dashboard_helper_table = _first_list_table_after_marker(
        text,
        "Public dashboard helpers exposed by ``spatial_vtk.visualize``:",
    )
    assert dashboard_helper_table.index("``prepare_configured_dashboard_datasets_from_notebook_settings``") < (
        dashboard_helper_table.index("``write_configured_dashboard_datasets``")
    )
    assert _flat("Lower-level script helper that rebuilds dashboard row datasets") in _flat(dashboard_helper_table)
    assert dashboard_helper_table.index("``launch_configured_dashboards_from_notebook_settings``") < (
        dashboard_helper_table.index("``launch_configured_metrics_dashboard``")
    )
    assert _flat("Lower-level launch helpers for scripts that already know which") in _flat(dashboard_helper_table)
    assert _flat("The returned\n       ``ContextFigureResult`` exposes ``status_frame()``") in _flat(text)
    assert _flat("The returned ``QCFigureResult`` exposes\n       ``status_frame()``") in _flat(text)
    assert _flat("``status_reason``, ``resolved_path``, ``path``, and ``exists``") in _flat(text)
    assert _flat("``readiness`` / ``status_reason`` / ``message``") in _flat(text)
    assert _flat("``ready`` / ``readiness`` / ``status_reason`` / ``message``") in _flat(text)
    assert _flat("``WaveformComparisonFigureResult`` exposes ``status_frame()``") in _flat(text)
    assert _flat("``DashboardDatasetPreparationResult`` exposes ``summary_frame()``") in _flat(text)
    assert _flat("``display_output_previews(...)`` so notebooks can show readiness") in _flat(text)
    assert _flat("Returned ``DashboardLaunchResult``\n       objects expose ``status_frame()``") in _flat(text)
    assert _flat("``DashboardLaunchResult.status_frame()``") in _flat(text)
    assert _flat("Direct script helper for observed/synthetic trace-comparison") in _flat(text)
    assert _flat("Lower-level Step 2/6 waveform-comparison delegate for result-object\n       methods or scripts") in _flat(text)
    assert _flat("Backward-compatible alias for older large-run notebooks") in _flat(text)
    assert _flat("New notebook cells should use the QC or\n       additional-plotting result-object ``write_waveform_comparison(...)``\n       methods instead") in _flat(text)
    assert _flat("Notebook-facing Step 2/6 waveform-comparison wrapper") not in _flat(text)
    assert _flat("Notebook cells should render the standard or large-run comparison figure\nthrough result-object methods") in _flat(text)
    assert _flat("spatial_vtk.qc.load_standard_qc_inputs(...).write_waveform_comparison(...)") in _flat(text)
    assert (
        _flat("spatial_vtk.spatial.load_standard_additional_plotting_inputs(...).write_waveform_comparison(...)") in _flat(text)
    )
    assert _flat("Those methods own the render gate, sidecar options, notebook figure settings") in _flat(text)
    assert _flat("Scripts can use\n``write_waveform_comparison_from_notebook_settings``") in _flat(text)
    assert _flat("or ``write_waveform_comparison_from_outputs``\nwhen they have already resolved") in _flat(text)
    assert _flat("Lower-level script helper that writes dashboard-ready row and summary") in _flat(text)
    assert _flat("Lower-level launch helpers for scripts") in _flat(text)
    for helper in (
        "dashboard_summary_table_contracts",
        "dashboard_summary_table_paths",
        "dashboard_empty_rows_message",
        "dashboard_missing_columns_message",
        "dashboard_chart_columns_or_message",
        "dashboard_value_columns_or_message",
        "display_dashboard_output_previews",
        "dashboard_metric_dataset_readiness_frame",
        "dashboard_qc_trace_readiness_frame",
        "load_dashboard_metric_dataset",
        "load_filtered_dashboard_summary_table",
        "load_dashboard_summary_tables",
        "preview_dashboard_summary_tables",
        "filter_dashboard_metrics",
        "filter_qc_dashboard_rows",
    ):
        assert helper in text
    assert _flat("Public sidecar helpers exposed by ``spatial_vtk.visualize``") in _flat(text)
    assert _flat("Routine notebooks should use the public helpers listed above") in _flat(text)
    assert _flat("family-specific ``spatial_vtk.visualize.context``") in _flat(text)
    assert _flat("Shared figure helpers that are useful in scripts or package\nextension code are exposed through ``spatial_vtk.visualize``") in _flat(text)
    assert _flat("so callers do not\nneed to import implementation modules directly") in _flat(text)
    assert _flat("aggregation_contract") in _flat(text)
    assert _flat("aggregation_input_row_count") in _flat(text)
    assert _flat("source_rows_filter") in _flat(text)
    assert _flat("aggregation_panel_count") in _flat(text)
    assert _flat("station/event counts") in _flat(text)
    assert _flat("__svtk_panel_period_s") in _flat(text)
    assert _flat("rather than a preview or sampled dataframe") in _flat(text)
    for helper in (
        "layered_figure_rows",
        "sidecar_rows_for_write",
        "read_figure_sidecar_metadata",
        "figure_sidecar_dimension_counts",
    ):
        assert helper in text


def test_public_helper_tables_match_package_exports():
    """Public helper tables should not promise names absent from __all__."""

    root = pathlib.Path(__file__).resolve().parents[1]
    public_helper_tables = {
        "spatial_vtk.io": (
            root / "docs" / "reference" / "api" / "io.rst",
            "Public helpers exposed by ``spatial_vtk.io``:",
        ),
        "spatial_vtk.qc": (
            root / "docs" / "reference" / "api" / "qc.rst",
            "Public helpers exposed by ``spatial_vtk.qc``:",
        ),
        "spatial_vtk.metrics.plot": (
            root / "docs" / "reference" / "api" / "metrics.rst",
            "Public plotting helpers exposed by ``spatial_vtk.metrics.plot``:",
        ),
        "spatial_vtk.spatial": (
            root / "docs" / "reference" / "api" / "spatial.rst",
            "Public helpers exposed by ``spatial_vtk.spatial``:",
        ),
        "spatial_vtk.spatial.plot": (
            root / "docs" / "reference" / "api" / "spatial.rst",
            "Public plotting helpers and notebook workflow loaders:",
        ),
        "spatial_vtk.spatial.map": (
            root / "docs" / "reference" / "api" / "spatial.rst",
            "Public helpers exposed by ``spatial_vtk.spatial.map``:",
        ),
        "spatial_vtk.visualize": (
            root / "docs" / "reference" / "api" / "visualize.rst",
            "Public helpers exposed by ``spatial_vtk.visualize``:",
        ),
        "spatial_vtk.visualize.dashboard": (
            root / "docs" / "reference" / "api" / "visualize.rst",
            "Public dashboard helpers exposed by ``spatial_vtk.visualize``:",
        ),
    }

    missing_by_module: dict[str, list[str]] = {}
    for module_name, (docs_path, marker) in public_helper_tables.items():
        text = docs_path.read_text(encoding="utf-8")
        table = _first_list_table_after_marker(text, marker)
        documented_helpers = _public_helper_names_from_list_table(table)
        exported_helpers = set(importlib.import_module(module_name).__all__)
        missing_helpers = sorted(documented_helpers - exported_helpers)
        if missing_helpers:
            missing_by_module[module_name] = missing_helpers

    assert missing_by_module == {}


def test_api_reference_autodoc_targets_match_public_exports():
    """Autodoc targets should resolve through the documented public namespaces."""

    root = pathlib.Path(__file__).resolve().parents[1]
    docs_root = root / "docs" / "reference" / "api"
    public_modules = {
        "spatial_vtk.metrics",
        "spatial_vtk.metrics.plot",
        "spatial_vtk.spatial",
        "spatial_vtk.spatial.plot",
        "spatial_vtk.spatial.map",
        "spatial_vtk.visualize",
        "spatial_vtk.visualize.dashboard",
    }
    public_exports = {
        module_name: set(importlib.import_module(module_name).__all__)
        for module_name in public_modules
    }
    missing: dict[str, list[str]] = {}
    target_pattern = re.compile(r"^\s*\.\. auto(?:function|class):: (?P<target>\S+)", re.MULTILINE)
    for docs_path in sorted(docs_root.glob("*.rst")):
        text = docs_path.read_text(encoding="utf-8")
        for match in target_pattern.finditer(text):
            target = match.group("target")
            module_name, _, attribute_name = target.rpartition(".")
            if module_name not in public_exports:
                continue
            if attribute_name not in public_exports[module_name]:
                missing.setdefault(str(docs_path.relative_to(root)), []).append(target)

    assert missing == {}


def test_dashboard_export_docstring_starts_with_configured_helper():
    """Dashboard export module docs should not lead notebooks to raw dataset writers."""

    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "visualize"
        / "dashboard"
        / "export.py"
    ).read_text(encoding="utf-8")

    assert "prepare_configured_dashboard_datasets_from_notebook_settings(cfg=cfg)" in source
    assert "write_dashboard_metric_dataset(metrics_df, \"dashboard_data\")" not in source
    assert "write_dashboard_metric_dataset(metrics_df, output_root)" not in source
    assert "when a custom script intentionally bypasses configured dashboard outputs" in source
    assert source.index("prepare_configured_dashboard_datasets_from_notebook_settings") < source.index(
        "write_dashboard_metric_dataset(...)"
    )


def test_reference_docs_map_python_workflow_entry_points():
    """Docs should expose task-oriented Python workflow helpers for notebooks."""

    root = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference"
    index = (root / "index.rst").read_text(encoding="utf-8")
    python_api = (root / "python_api.rst").read_text(encoding="utf-8")
    workflows = (root / "python_workflows.rst").read_text(encoding="utf-8")
    normalized_workflows = " ".join(workflows.split())

    assert _flat("python_workflows") in _flat(index)
    assert _flat(":doc:`python_workflows`") in _flat(python_api)
    required_helpers = [
        "spatial_vtk.config.run_notebook_step_if_needed",
        "spatial_vtk.config.display_output_table_previews",
        "spatial_vtk.io.load_configured_input_paths",
        "spatial_vtk.io.load_configured_input_tables",
        "spatial_vtk.io.event_ids_from_records",
        "spatial_vtk.io.event_rows_for_records",
        "spatial_vtk.io.event_label_preview_frame",
        "spatial_vtk.io.output_group",
        "spatial_vtk.io.load_standard_ingest_workflow_outputs",
        "spatial_vtk.io.metadata_tables_readiness_from_config",
        "spatial_vtk.io.prepare_metadata_tables_from_config",
        "spatial_vtk.io.preprocessing_readiness_from_config",
        "spatial_vtk.io.preprocess_waveforms_from_config",
        "spatial_vtk.io.build_record_coverage_from_config",
        "spatial_vtk.io.metric_plan_from_config",
        "spatial_vtk.io.MetricPlan",
        "spatial_vtk.qc.load_standard_qc_inputs",
        "spatial_vtk.qc.load_standard_qc_workflow_outputs",
        "spatial_vtk.qc.qc_inventory_readiness_from_config",
        "spatial_vtk.qc.qc_overlap_readiness_from_config",
        "spatial_vtk.qc.qc_summary_readiness_from_config",
        "spatial_vtk.qc.run_qc_inventory_from_config",
        "spatial_vtk.qc.write_qc_inventory_overlap_from_config",
        "spatial_vtk.qc.run_qc_summary_workflow_from_config",
        "spatial_vtk.metrics.build_metric_waveform_inventories_from_config",
        "spatial_vtk.metrics.metric_inventories_readiness_from_config",
        "spatial_vtk.metrics.plan_metric_tasks_from_config",
        "spatial_vtk.metrics.metric_manifest_readiness_from_config",
        "spatial_vtk.metrics.summarize_metric_snapshot_tasks_from_config",
        "spatial_vtk.metrics.load_standard_metric_workflow_outputs",
        "spatial_vtk.metrics.metric_slurm_submission_readiness_from_config",
        "spatial_vtk.metrics.write_metrics_slurm_script_from_config",
        "spatial_vtk.metrics.merge_metric_batches_from_config",
        "spatial_vtk.metrics.write_metric_outputs_from_config",
        "spatial_vtk.spatial.load_standard_spatial_workflow_output_status",
        "run_summary_step_if_needed",
        "run_derived_outputs_step_if_needed",
        "spatial_vtk.spatial.load_standard_geojson_workflow_output_status",
        "run_geojson_summary_step_if_needed",
        "run_corridor_step_if_needed",
        "spatial_vtk.visualize.dashboard_readiness_summary_frame",
        "spatial_vtk.visualize.preview_dashboard_summary_tables",
        "spatial_vtk.visualize.write_configured_dashboard_datasets",
        "spatial_vtk.visualize.prepare_configured_dashboard_datasets_from_notebook_settings",
        "spatial_vtk.config.render_notebook_figure",
    ]
    for helper in required_helpers:
        module_name, _, name = helper.rpartition(".")
        if not module_name:
            assert helper in workflows
            continue
        # Docs name helpers either fully qualified or as ``name`` "imported from"
        # their namespace; the Step 2 readiness helpers are intentionally
        # documented through result-object runners rather than by name.
        assert hasattr(importlib.import_module(module_name), name), f"{helper} is not public"
        if not name.startswith("qc_") or not name.endswith("_readiness_from_config"):
            assert name in workflows, f"{helper} is not mentioned in python_workflows.rst"
    assert _flat("display_table_previews()") in _flat(workflows)
    assert _flat("display_first_existing_table_preview()") in _flat(workflows)
    assert _flat("Notebook cells should call those methods instead\nof passing ``cfg`` into standalone preview helpers") in _flat(workflows)
    assert _flat("``display_summary_previews()``") in _flat(workflows)
    assert _flat("``display_metrics_preview()``") in _flat(workflows)
    assert _flat("``display_metric_source_preview()``") in _flat(workflows)
    assert _flat("``display_output_previews()``") in _flat(workflows)
    assert _flat("Use ``preview_table()`` or\n       ``display_table_previews()`` for bounded notebook previews") in _flat(workflows)
    assert _flat("reserve\n       ``load_table()`` / ``load_tables()`` for package helpers or explicit\n       analysis steps") in _flat(workflows)
    assert _flat("run_notebook_step_if_needed") in _flat(workflows)
    assert _flat("display_notebook_step_result") in _flat(workflows)
    assert _flat("MetricPlan.summary_frame()") in _flat(workflows)
    assert _flat("Standard result objects call this internally\n       for skipped ``run_*_step_if_needed()`` payloads") in _flat(workflows)
    assert _flat("labeled mapping. Use this for tutorial figure inputs") in _flat(workflows)
    assert _flat("labeled path mapping. Use this when plotting") in _flat(workflows)
    assert _flat("instead of cluttering notebooks with repeated path plumbing") in _flat(workflows)
    assert _flat("JSON-friendly status payload for current/skipped") in _flat(workflows)
    assert _flat("Display current/skipped step payloads, Slurm submissions") in _flat(workflows)
    assert _flat("status payloads or result frames that are safe to display in notebooks") in _flat(workflows)
    assert _flat("JSON-ready status payloads, result objects, or\nlabelled frames") in _flat(workflows)
    assert _flat("labeled dictionary. Use this for tutorial figure inputs") not in _flat(workflows)
    assert _flat("labeled path dictionary. Use this when plotting") not in _flat(workflows)
    assert _flat("JSON-friendly status dictionary for current/skipped") not in _flat(workflows)
    assert _flat("Display current/skipped step dictionaries") not in _flat(workflows)
    assert _flat("metadata dictionaries or result frames") not in _flat(workflows)
    assert _flat("Workflow functions return JSON-ready dictionaries") not in _flat(workflows)
    assert _flat("instead of cluttering notebooks with repeated path variables") not in _flat(workflows)
    assert _flat("``read_table(...).head()``") not in _flat(workflows)
    assert _flat("call ``load_tables(...)`` manually") not in _flat(workflows)
    assert _flat("custom workflow cells\n       can call it directly when they already own the readiness object") in _flat(workflows)
    assert _flat("Use this with ``run_notebook_step_if_needed``\n       fallbacks") not in _flat(workflows)
    assert _flat("instead of ``print(result)``") in _flat(workflows)
    assert _flat("``print(result.summary_message())``") in _flat(workflows)
    assert _flat("package helper returns a displayable workflow result") in _flat(workflows)
    assert _flat("safe to print in notebooks") not in _flat(workflows)
    assert _flat("notebooks should use package functions") in _flat(workflows.lower())
    assert _flat("configured_output_registry_preview_frame") in _flat(workflows)
    assert _flat("configured_output_registry_frame(cfg=cfg, kinds=(\"table\",)).head()") not in _flat(workflows)
    assert _flat("metric_manifest_path") in _flat(workflows)
    assert _flat("geojson_region_summaries_path") in _flat(workflows)
    assert _flat("descriptive keys are the public notebook contract") in _flat(workflows)
    assert _flat("docs should not depend on generic") in _flat(workflows)
    assert _flat("Use ``run_notebook_step_if_needed`` directly only for one-off custom") in _flat(workflows)
    assert _flat("orchestration outside the standard result-object methods") in _flat(workflows)
    assert _flat("Advanced helper for one-off custom workflow steps outside the standard") in _flat(workflows)
    assert _flat("workflow steps that do not yet have a standard") not in _flat(workflows)
    assert _flat("Preview dashboard outputs without loading full tab inputs") in _flat(workflows)
    assert _flat("inspect dashboard inputs without resolving paths") in _flat(normalized_workflows)
    assert _flat("compatibility aliases") not in _flat(workflows)
    assert _flat("from spatial_vtk.config import (") in _flat(workflows)
    assert hasattr(importlib.import_module("spatial_vtk.qc"), "qc_inventory_readiness_from_config")
    assert _flat("qc_outputs = load_standard_qc_workflow_outputs(cfg=cfg)") in _flat(workflows)
    assert _flat("qc_outputs.run_inventory_step_if_needed(") in _flat(workflows)
    assert _flat("readiness = qc_inventory_readiness_from_config(config_path=context.config_path)") not in _flat(workflows)
    assert _flat("run_notebook_step_if_needed(\n       context,\n       readiness,\n       run_qc_inventory_from_config") not in _flat(workflows)
    assert _flat("spatial_vtk.qc.load_standard_qc_workflow_outputs(...).run_inventory_step_if_needed(...)") in _flat(workflows)
    assert _flat("spatial_vtk.qc.load_standard_qc_workflow_outputs(...).checkpoint_status_frame()") in _flat(workflows)
    assert _flat("``status_reason`` so driver notebooks can filter ready, missing, and\nunconfigured checkpoints") in _flat(workflows)
    assert _flat("spatial_vtk.qc.load_standard_qc_workflow_outputs(...).run_overlap_step_if_needed(...)") in _flat(workflows)
    assert _flat("spatial_vtk.qc.load_standard_qc_workflow_outputs(...).run_summary_step_if_needed(...)") in _flat(workflows)
    assert _flat("spatial_vtk.metrics.load_standard_metric_workflow_outputs(...).run_manifest_step_if_needed(...)") in _flat(workflows)
    assert _flat("spatial_vtk.metrics.load_standard_metric_workflow_outputs(...).run_slurm_step_if_needed(...)") in _flat(workflows)
    assert _flat("spatial_vtk.metrics.load_standard_metric_workflow_outputs(...).run_downstream_outputs_step_if_needed(...)") in _flat(workflows)
    assert _flat("spatial_vtk.metrics.load_standard_metric_workflow_outputs(...).write_large_run_figure_suite(...)") in _flat(workflows)
    assert _flat("write_large_run_metric_figure_suite_from_notebook_settings`` imported from\n``spatial_vtk.metrics.plot``") in _flat(workflows)
    assert _flat("spatial_vtk.metrics.plot.write_large_run_metric_figure_suite_from_notebook_settings") not in _flat(workflows)
    assert _flat("notebooks should prefer the standard metric result-object methods above") in _flat(workflows)
    assert _flat("notebook_figure_settings") in _flat(workflows)
    assert _flat("render_notebook_figure") in _flat(workflows)
    starter_config_import = workflows.split("from spatial_vtk.config import (", 1)[1].split(")", 1)[0]
    assert _flat("notebook_figure_settings") in _flat(starter_config_import)
    assert _flat("notebook_run_context") in _flat(starter_config_import)
    assert _flat("render_notebook_figure") not in _flat(starter_config_import)
    starter_example = workflows.split(".. code-block:: python", 1)[1].split("Core Driver Helpers", 1)[0]
    assert _flat("from spatial_vtk.io import load_standard_ingest_workflow_outputs") in _flat(starter_example)
    assert _flat("from spatial_vtk.metrics import load_standard_metric_workflow_outputs") in _flat(starter_example)
    assert _flat("from spatial_vtk.qc import load_standard_qc_workflow_outputs") in _flat(starter_example)
    assert _flat("ingest_outputs = load_standard_ingest_workflow_outputs(cfg=cfg)") in _flat(starter_example)
    assert _flat("metric_outputs = load_standard_metric_workflow_outputs(cfg=cfg)") in _flat(starter_example)
    assert _flat("display(ingest_outputs.status_frame())") in _flat(starter_example)
    assert _flat("display(metric_outputs.status_frame())") in _flat(starter_example)
    assert _flat("load_configured_input_tables") not in _flat(starter_example)
    assert _flat("load_configured_input_paths") not in _flat(starter_example)
    assert _flat("event_rows_for_records") not in _flat(starter_example)
    assert _flat("Building block for custom package helpers or focused scripts") in _flat(workflows)
    assert _flat("Standard tutorial notebooks should prefer workflow result-object figure\n       methods") in _flat(workflows)
    assert _flat("write_large_run_region_boxplot_from_notebook_settings`` or\n``write_large_run_region_boxplot_from_outputs`` imported from\n``spatial_vtk.spatial.plot``") in _flat(workflows)
    assert _flat("spatial_vtk.spatial.plot.write_large_run_region_boxplot_from_notebook_settings") not in _flat(workflows)
    assert _flat("write_waveform_comparison_from_notebook_settings`` or\n``write_waveform_comparison_from_outputs`` imported from\n``spatial_vtk.visualize``") in _flat(workflows)
    assert _flat("spatial_vtk.visualize.waveforms.write_waveform_comparison_from_notebook_settings") not in _flat(workflows)
    assert _flat("Use it\n       in standard notebooks instead of repeating") not in _flat(workflows)
    assert _flat("from spatial_vtk.config.notebook import") not in _flat(workflows)
    assert _flat("exact signatures, return contracts, and supporting public helpers") in _flat(workflows)
    assert _flat("exact signatures and lower-level utilities") not in _flat(workflows)
    assert _flat("``metric_outputs.metrics_long_path`` for Step 3 metric figures") in _flat(workflows)
    assert _flat("reusable output groups expose the same artifact-named paths") in _flat(workflows)
    assert _flat("generic output groups expose paths") not in _flat(workflows)
    assert _flat("``bind()`` remains available for older notebooks") in _flat(workflows)
    assert _flat("Use ``figure_path()`` for figure artifacts") in _flat(workflows)
    assert _flat("``figure_dir / \"name.png\"``") in _flat(workflows)
    assert _flat("Legacy helpers such as ``output_group_namespace()`` return only path attributes") in _flat(workflows)
    assert _flat("New workflow notebooks should prefer the standard\n       ``load_standard_*`` helpers") in _flat(workflows)
    assert _flat("use ``output_group()`` directly\n       only when a new reusable standard helper does not exist yet") in _flat(workflows)
    assert _flat("new notebooks should use ``output_group()``") not in _flat(workflows)
    assert _flat("``PSA`` and\n``FAS`` are broadband spectral calculations") in _flat(workflows)
    assert _flat("one blank-passband spectral task") in _flat(workflows)
    assert _flat("The task estimate separates passband-dependent tasks from broadband\n       spectral tasks") in _flat(workflows)
    assert _flat("PSA figures should use\noscillator-period sheets") in _flat(workflows)
    assert _flat("legacy metric table repeats PSA rows under waveform\npassbands") in _flat(workflows)
    assert _flat("bind(globals())") not in _flat(workflows)
    assert _flat("svtk metrics plan") not in _flat(workflows)
    assert _flat("svtk qc") not in _flat(workflows)


def test_python_workflow_docs_define_stable_import_surfaces():
    """Workflow docs should map notebook helpers to importable namespaces."""

    root = pathlib.Path(__file__).resolve().parents[1]
    workflows = (root / "docs" / "reference" / "python_workflows.rst").read_text(encoding="utf-8")

    assert _flat("Stable Import Surfaces") in _flat(workflows)
    assert _flat("Use these package namespaces as the public workflow import surface.") in _flat(workflows)
    assert _flat("add a\nstable re-export first") in _flat(workflows)
    assert _flat("Avoid importing tutorial workflow helpers from lower-level workflow") in _flat(workflows)
    assert _flat("lower-level workflow, builder,\ncalculation, or plotting implementation modules") in _flat(workflows)
    assert _flat("``spatial_vtk.metrics.workflow.execution``") not in _flat(workflows)
    assert _flat("``spatial_vtk.qc.build.workflow``") not in _flat(workflows)
    assert _flat("``spatial_vtk.spatial.calculate.workflow``") not in _flat(workflows)
    assert _flat("``spatial_vtk.metrics.plot.model_comparison``") not in _flat(workflows)
    assert _flat("``spatial_vtk.metrics.plot.periods``") not in _flat(workflows)
    assert _flat("``spatial_vtk.metrics.plot.site_terms``") not in _flat(workflows)
    assert _flat("``spatial_vtk.metrics.plot.trends``") not in _flat(workflows)
    assert _flat("``spatial_vtk.metrics.plot.large_run``") not in _flat(workflows)
    assert _flat("``spatial_vtk.spatial.plot.large_run``") not in _flat(workflows)

    stable_helpers = {
        "spatial_vtk.config": [
            "notebook_run_context",
            "run_notebook_step_if_needed",
            "notebook_figure_settings",
            "render_notebook_figure",
        ],
        "spatial_vtk.io": [
            "load_standard_ingest_workflow_outputs",
            "load_configured_input_tables",
            "preprocessing_readiness_from_config",
            "build_record_coverage_from_config",
        ],
        "spatial_vtk.qc": [
            "load_standard_qc_workflow_outputs",
            "qc_inventory_readiness_from_config",
            "run_qc_inventory_from_config",
            "write_qc_inventory_overlap_from_config",
        ],
        "spatial_vtk.metrics": [
            "load_standard_metric_workflow_outputs",
            "metric_manifest_readiness_from_config",
            "plan_metric_tasks_from_config",
            "write_metric_outputs_from_config",
            "metric_workflow_output_input_columns",
        ],
        "spatial_vtk.metrics.plot": [
            "write_large_run_metric_figure_suite_from_notebook_settings",
            "write_standard_metric_diagnostic_figures",
            "write_station_metric_map_from_notebook_settings",
        ],
        "spatial_vtk.spatial": [
            "load_standard_additional_plotting_inputs",
            "load_standard_additional_plotting_output_status",
            "load_standard_geojson_plotting_inputs",
            "load_standard_geojson_workflow_output_status",
            "load_standard_spatial_workflow_outputs",
            "load_standard_spatial_workflow_output_status",
            "run_spatial_statistics_workflow_from_config",
        ],
        "spatial_vtk.spatial.plot": [
            "write_large_run_spatial_figure_suite_from_notebook_settings",
            "write_standard_spatial_map_figures",
        ],
        "spatial_vtk.spatial.map": [
            "plot_station_metric_map",
            "plot_event_residual_map",
            "add_contextily_basemap",
        ],
        "spatial_vtk.visualize": [
            "prepare_configured_dashboard_datasets_from_notebook_settings",
            "dashboard_readiness_summary_frame",
            "launch_configured_dashboards_from_notebook_settings",
            "display_dashboard_output_previews",
            "preview_dashboard_summary_tables",
        ],
        "spatial_vtk.visualize.waveforms": [
            "write_waveform_comparison_from_notebook_settings",
            "write_waveform_comparison_from_outputs",
            "WaveformComparisonFigureResult",
        ],
    }
    for module_name, helpers in stable_helpers.items():
        assert _flat(f"``{module_name}``") in _flat(workflows)
        module = importlib.import_module(module_name)
        for helper in helpers:
            # The namespace table describes each surface by category; keep the
            # named helpers importable from it rather than listed verbatim.
            assert hasattr(module, helper), f"{module_name}.{helper} is not public"


def test_io_api_docs_cover_output_group_preview_helpers():
    """I/O docs should list table and path-backed preview helpers together."""

    root = pathlib.Path(__file__).resolve().parents[1]
    text = (root / "docs" / "reference" / "api" / "io.rst").read_text(encoding="utf-8")
    assert _flat("``display_table_previews()``") in _flat(text)
    assert _flat("``display_first_existing_table_preview()``") in _flat(text)
    assert _flat("``display_path_table_previews()``") in _flat(text)
    assert _flat("path-backed artifacts outside the registered\n       output table registry") in _flat(text)


def test_config_api_docs_cover_output_registry_preview_helpers():
    """Config docs should expose full and bounded output-registry helpers."""

    root = pathlib.Path(__file__).resolve().parents[1]
    text = (root / "docs" / "reference" / "api" / "config.rst").read_text(encoding="utf-8")

    assert "``configured_output_registry_frame``" in text
    assert "``configured_output_registry_preview_frame``" in text
    assert "``artifact_label`` and ``resolved_path`` columns" in text
    assert "Use the preview helper\n       in notebooks when only a bounded path listing is needed" in text


def test_configuration_examples_use_registered_output_keys():
    """Configuration examples should not teach stale generic output path keys."""

    root = pathlib.Path(__file__).resolve().parents[1]
    configuration = (root / "docs" / "configuration.rst").read_text(encoding="utf-8")
    runtime_doc = (root / "src" / "spatial_vtk" / "config" / "runtime.py").read_text(encoding="utf-8")

    combined = configuration + "\n" + runtime_doc
    assert 'cfg.path("outputs.metrics")' not in combined
    assert "outputs.metrics" not in combined
    assert "registered outputs without hard-coding individual path plumbing" in configuration
    assert "registered outputs without hard-coding individual path variables" not in configuration
    assert "configured_output_registry_preview_frame(cfg=cfg, kinds=(\"table\",)).head()" in configuration
    assert "resolve_output_path(" not in configuration
    assert "plan.summary_frame()" in configuration
    assert "print(plan)" not in configuration
    assert "from spatial_vtk.config import SpatialVTKConfig, metrics_settings_from_config" in configuration
    assert "from spatial_vtk.config.metrics import metrics_settings_from_config" not in configuration
    assert "Standard workflow result helpers, plotting helpers, dashboard\nhelpers, and metric-setting helpers" in configuration
    assert "Plotting, table-reading, table-writing, and metric-setting helpers" not in configuration
    assert "--qc-slurm-script-output outputs/slurm/build_qc_inventory.slurm" in configuration
    assert "--metrics-slurm-script-output`` are omitted" in configuration
    assert "--output outputs/slurm/build_qc.slurm" not in configuration
    assert "``--manifest`` and ``--output`` are omitted" not in configuration


def test_notebook_cli_compat_helper_is_not_top_level_config_api():
    """Notebook CLI wrappers should not be advertised as the standard config API."""

    root = pathlib.Path(__file__).resolve().parents[1]
    config_init = (root / "src" / "spatial_vtk" / "config" / "__init__.py").read_text(encoding="utf-8")
    notebook_helpers = (root / "src" / "spatial_vtk" / "config" / "notebook.py").read_text(encoding="utf-8")

    assert _flat("run_or_submit_notebook_cli_command") not in _flat(config_init)
    assert _flat('"run_or_submit_notebook_cli_command"') not in _flat(notebook_helpers)
    assert _flat("run_or_submit_notebook_cli_command is deprecated for notebooks") in _flat(notebook_helpers)
    assert _flat("use :func:`run_notebook_step_if_needed` with an importable package function") in _flat(notebook_helpers)


def test_python_workflow_docs_reference_importable_entry_points():
    """Every documented workflow helper should resolve through its public module."""

    docs = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "python_workflows.rst"
    text = docs.read_text(encoding="utf-8")
    dotted_names = sorted(set(re.findall(r"``(spatial_vtk\.[A-Za-z0-9_\.]+)``", text)))
    assert dotted_names

    missing: list[str] = []
    for dotted_name in dotted_names:
        if importlib.util.find_spec(dotted_name.split(".")[0]) is not None:
            try:
                importlib.import_module(dotted_name)
                continue  # documented name is itself an importable (sub)package
            except ImportError:
                pass
        module_name, _, attribute_name = dotted_name.rpartition(".")
        if not module_name or not attribute_name:
            missing.append(dotted_name)
            continue
        try:
            module = importlib.import_module(module_name)
        except Exception as exc:  # pragma: no cover - assertion message records the import failure.
            missing.append(f"{dotted_name} import failed: {exc}")
            continue
        if not hasattr(module, attribute_name):
            missing.append(dotted_name)

    assert not missing


def test_public_docs_use_custom_workflow_wording_instead_of_ad_hoc():
    """Public workflow docs should use precise custom-script wording."""

    root = pathlib.Path(__file__).resolve().parents[1]
    paths = [
        root / "docs" / "reference" / "python_workflows.rst",
        root / "docs" / "reference" / "api" / "visualize.rst",
        root / "docs" / "reference" / "api" / "metrics.rst",
        root / "docs" / "examples" / "large_run" / "README.md",
    ]
    text = "\n".join(path.read_text(encoding="utf-8") for path in paths)

    assert _flat("ad hoc") not in _flat(text.lower())
    assert _flat("ad-hoc") not in _flat(text.lower())
    assert _flat("manually gating optional score trends") not in _flat(text)
    assert _flat("custom exports outside") in _flat(text)
    assert _flat("helpers remain available for scripts and package extensions") in _flat(text)
    assert _flat("notebook-local gates for optional\n   score trends") in _flat(text)


def test_python_workflow_docs_prefer_waveform_notebook_settings_wrapper():
    """Workflow docs should match the package-backed Step 2/6 notebook pattern."""

    root = pathlib.Path(__file__).resolve().parents[1]
    workflows = (root / "docs" / "reference" / "python_workflows.rst").read_text(encoding="utf-8")
    comparison = (root / "src" / "spatial_vtk" / "visualize" / "waveforms" / "comparison.py").read_text(
        encoding="utf-8"
    )

    assert _flat("Step 2 and Step 6 waveform-comparison cells should use") in _flat(workflows)
    assert _flat("spatial_vtk.qc.load_standard_qc_inputs(...).write_waveform_comparison(...)") in _flat(workflows)
    assert (
        _flat("spatial_vtk.spatial.load_standard_additional_plotting_inputs(...).write_waveform_comparison(...)") in _flat(workflows)
    )
    assert _flat("Those result methods own the figure render gate and notebook figure settings") in _flat(workflows)
    assert _flat("For\nscripts, use ``write_waveform_comparison_from_notebook_settings`` or\n``write_waveform_comparison_from_outputs`` imported from\n``spatial_vtk.visualize``") in _flat(workflows)
    assert _flat("``spatial_vtk.visualize`` when notebook settings should still control rendering") in _flat(workflows)
    assert _flat("Prefer :func:`write_waveform_comparison_from_notebook_settings` in") in _flat(comparison)
    assert _flat("notebook cells so package code owns render gates") in _flat(comparison)
    assert _flat("Prefer :func:`write_waveform_comparison_from_outputs` in new notebooks") not in _flat(comparison)


def test_python_workflow_docs_prefer_region_boxplot_result_object_method():
    """Region boxplot workflow docs should match the Step 6 notebook pattern."""

    workflows_path = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "python_workflows.rst"
    workflows = workflows_path.read_text(encoding="utf-8")

    assert _flat("Region boxplot cells should use") in _flat(workflows)
    assert _flat("spatial_vtk.spatial.load_standard_additional_plotting_output_status(...).write_region_boxplot(...)") in _flat(workflows)
    assert _flat("The result object owns the figure render gate, notebook figure settings,\nsidecar options") in _flat(workflows)
    assert _flat("Use ``write_large_run_region_boxplot_from_notebook_settings`` or\n``write_large_run_region_boxplot_from_outputs`` imported from\n``spatial_vtk.spatial.plot``") in _flat(workflows)
    assert _flat("``spatial_vtk.spatial.plot`` from scripts when explicit figure settings") in _flat(workflows)
    assert _flat("Standard Notebook Input Helpers") in _flat(workflows)
    assert _flat("the preferred pattern for standard notebooks") in _flat(workflows)


def test_python_workflow_docs_prefer_dashboard_preparation_result_object():
    """Dashboard workflow docs should keep direct writers out of notebook entry-point cells."""

    workflows_path = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "python_workflows.rst"
    workflows = workflows_path.read_text(encoding="utf-8")
    dashboard_row = workflows.split("* - Write dashboard-ready row and summary datasets", 1)[1].split(
        "* - Launch dashboards from Python",
        1,
    )[0]

    assert "spatial_vtk.visualize.prepare_configured_dashboard_datasets_from_notebook_settings" in dashboard_row
    assert "configured ``metrics_dashboard`` row dataset directory and" in dashboard_row
    assert "``dashboard_summaries`` summary-table directory" in dashboard_row
    assert "dashboard metric dataset root" not in dashboard_row
    assert "dashboard summary table root" not in dashboard_row
    entry_point_cell = dashboard_row.split("configured ``metrics_dashboard`` row dataset directory", 1)[0]
    assert "spatial_vtk.visualize.write_configured_dashboard_datasets" not in entry_point_cell
    assert "DashboardDatasetPreparationResult`` also owns the Slurm-aware" in dashboard_row
    assert "``ready`` reports whether the underlying summary data is" in dashboard_row
    assert "``tab_ready`` reports whether the dashboard tab can render" in dashboard_row
    assert "Startup\n       warnings use ``tab_ready``" in dashboard_row
    assert "optional summary-table loading skips\n       only tables whose underlying data ``ready`` value is false" in dashboard_row
    assert "map-blocked station or event tab still show its filtered table" in dashboard_row
    assert "Scripts that intentionally own dashboard preparation control can call" in dashboard_row
    assert "``spatial_vtk.visualize.write_configured_dashboard_datasets`` directly" in dashboard_row
    assert "with ``cfg=`` or explicit output directories" in dashboard_row
    assert "explicit roots" not in dashboard_row


def test_python_workflow_docs_prefer_dashboard_launch_wrapper():
    """Dashboard workflow docs should keep one-dashboard launch helpers script-facing."""

    workflows_path = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "python_workflows.rst"
    workflows = workflows_path.read_text(encoding="utf-8")
    launch_row = workflows.split("* - Launch dashboards from Python", 1)[1].split("Related API Pages", 1)[0]

    assert _flat("spatial_vtk.config.notebook_dashboard_launch_commands") in _flat(launch_row)
    assert _flat("spatial_vtk.visualize.launch_configured_dashboards_from_notebook_settings") in _flat(launch_row)
    entry_point_cell = launch_row.split("- local Streamlit processes", 1)[0]
    for helper in (
        "spatial_vtk.visualize.launch_configured_metrics_dashboard",
        "spatial_vtk.visualize.launch_configured_qc_dashboard",
        "spatial_vtk.visualize.launch_metrics_dashboard",
        "spatial_vtk.visualize.launch_qc_dashboard",
    ):
        assert helper not in entry_point_cell
        assert helper in launch_row
    assert _flat("Scripts that intentionally launch one dashboard can call") in _flat(launch_row)
    assert _flat("when they own\nthe launch target and explicit options") in _flat(launch_row)


def test_python_workflow_docs_prefer_metric_figure_suite_wrapper():
    """Metric workflow docs should point notebook users at the task-level figure suite."""

    workflows_path = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "python_workflows.rst"
    workflows = workflows_path.read_text(encoding="utf-8")
    normalized = " ".join(workflows.split())
    driver_section = workflows.split("Core Driver Helpers", 1)[1].split("Standard Notebook Input Helpers", 1)[0]

    assert _flat("spatial_vtk.metrics.load_standard_metric_workflow_outputs(...).write_large_run_figure_suite(...)") in _flat(workflows)
    assert _flat("spatial_vtk.metrics.load_standard_metric_workflow_outputs(...).write_large_run_figure_suite(...)") in _flat(driver_section)
    assert _flat("spatial_vtk.metrics.plot.write_large_run_metric_figure_suite_from_notebook_settings") not in _flat(driver_section)
    assert _flat("``write_large_run_metric_figure_suite_from_notebook_settings`` imported from\n``spatial_vtk.metrics.plot``") in _flat(workflows)
    assert _flat("The result object owns the notebook-facing render path and delegates") in _flat(workflows)
    assert _flat("without notebook-local row filtering, figure-context construction, or per-plot path plumbing") in _flat(normalized)
    assert _flat("DashboardDatasetPreparationResult.display_output_previews()") in _flat(workflows)
    assert _flat("DashboardDatasetPreparationResult.run_if_needed()") in _flat(workflows)
    assert _flat("the result owns the Slurm/local execution branch") in _flat(workflows)
    assert _flat("Display the result from\n       ``DashboardDatasetPreparationResult.run_if_needed(...)``") in _flat(workflows)
    assert _flat("``spatial_vtk.config.display_notebook_step_result``") in _flat(workflows)
    assert _flat("spatial_vtk.metrics.plot.prepare_large_run_metric_figure_context") not in _flat(workflows)
    assert _flat("spatial_vtk.metrics.plot.metric_rows_for_metrics") not in _flat(workflows)
    assert _flat("metric row selectors") not in _flat(workflows)
    assert _flat("tutorials should use the result-object figure-suite methods instead") in _flat(workflows)
    assert _flat("``spatial_vtk.io.load_standard_ingest_workflow_outputs``") in _flat(workflows)
    assert _flat("``spatial_vtk.qc.load_standard_qc_inputs``") in _flat(workflows)
    assert _flat("``spatial_vtk.qc.load_standard_qc_workflow_outputs``") in _flat(workflows)
    assert _flat("``spatial_vtk.metrics.load_standard_metric_workflow_outputs``") in _flat(workflows)
    assert _flat("``spatial_vtk.spatial.load_standard_spatial_workflow_outputs``") in _flat(workflows)
    assert _flat("``spatial_vtk.spatial.load_standard_geojson_plotting_inputs``") in _flat(workflows)


def test_python_workflow_docs_prefer_spatial_figure_suite_wrapper():
    """Spatial workflow docs should point notebook users at the task-level figure suite."""

    workflows_path = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "python_workflows.rst"
    workflows = workflows_path.read_text(encoding="utf-8")
    normalized = " ".join(workflows.split())

    assert _flat("spatial_vtk.spatial.load_standard_spatial_workflow_output_status(...).write_figure_suite(...)") in _flat(workflows)
    assert _flat("spatial_vtk.spatial.load_standard_spatial_workflow_outputs(...).write_map_figures(...)") in _flat(workflows)
    assert _flat("The result object owns the notebook-facing render path") in _flat(workflows)
    assert _flat("notebooks do not build spatial figure contexts or per-plot paths by hand") in _flat(normalized)
    assert _flat("``spatial_vtk.spatial.load_standard_spatial_workflow_output_status(...).write_figure_suite(...)``") in _flat(workflows)
    assert _flat("Display results returned by the Step 4 ``run_*_step_if_needed(...)`` methods") in _flat(workflows)
    assert _flat("``spatial_vtk.config.display_notebook_step_result``") in _flat(workflows)
    assert _flat("spatial_vtk.spatial.plot.prepare_spatial_figure_context_from_notebook_settings") not in _flat(workflows)
    assert _flat("``spatial_vtk.spatial.load_standard_additional_plotting_inputs``") in _flat(workflows)
    assert _flat("fallback path choices in the cell") in _flat(workflows)


def test_spatial_api_map_section_keeps_notebooks_on_result_objects():
    """Map API docs should expose public maps without steering notebooks to direct imports."""

    spatial_api = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "api" / "spatial.rst"
    text = spatial_api.read_text(encoding="utf-8")
    maps_section = text.split("Maps\n----", 1)[1].split(
        "Public helpers exposed by ``spatial_vtk.spatial.map``:",
        1,
    )[0]

    assert "Routine notebooks should use the standard spatial and plotting result helpers\nfirst" in maps_section
    assert "the package owns output paths, figure families, render gates, and\nsidecars" in maps_section
    assert (
        "Use ``spatial_vtk.spatial.map`` for public map imports in focused\nscripts and custom extensions"
        in maps_section
    )
    assert "path and corridor map helpers used by the tutorials" not in maps_section
    assert maps_section.index("Routine notebooks should") < maps_section.index("from spatial_vtk.spatial.map import")


def test_python_workflow_docs_prefer_geojson_result_methods():
    """Step 5 workflow docs should keep notebook orchestration on result objects."""

    workflows_path = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference" / "python_workflows.rst"
    workflows = workflows_path.read_text(encoding="utf-8")

    assert "Step 5 notebooks should keep heavy gates on the lightweight output-status\nresult" in workflows
    assert "load_standard_geojson_workflow_output_status(...).run_geojson_summary_step_if_needed(...)" in workflows
    assert "run_corridor_step_if_needed(...)" in workflows
    assert "load_standard_geojson_plotting_inputs(...).write_region_figures(...)" in workflows
    assert "write_corridor_figures(...)" in workflows
    assert "notebook cells do not need to pass\nresolved table paths around" in workflows
    assert "Direct configured workflow functions can still receive configured path keys\nfor optional inputs in scripts or custom orchestration" in workflows
    assert "focused plotting\ncell needs to select a configured non-default input" not in workflows


def test_package_overview_points_to_public_workflow_helpers():
    docs = pathlib.Path(__file__).resolve().parents[1] / "docs" / "package_overview.rst"
    text = docs.read_text(encoding="utf-8")

    required = [
        "Start with public helpers from ``spatial_vtk.io``",
        "``prepare_event_station_table``",
        "``preprocess_waveforms_from_config``",
        "notebooks do not need to unpack path mappings just to report progress",
        "``output_group`` and ``output_readiness``",
        "custom helpers and scripts that\n  need grouped artifact paths or readiness checks",
        "Routine notebooks should start with the standard\n  ``load_standard_*`` result helpers above.",
        "Start with public helpers from ``spatial_vtk.qc``",
        "``load_standard_qc_inputs``",
        "``load_standard_qc_workflow_outputs``",
        "``run_qc_inventory_from_config``",
        "``write_qc_inventory_overlap_from_config``",
        "Routine notebooks should use the standard QC result helpers first.",
        "custom orchestration that need to bypass the\nresult-owned notebook status/skip wrapper",
        "Start with public helpers from ``spatial_vtk.metrics``",
        "``plan_metric_tasks_from_config``",
        "``summarize_metric_snapshot_tasks_from_config``",
        "``metric_manifest_batch_status`` and ``metric_slurm_submission_readiness``",
        "``write_metric_outputs_from_config``",
        "``write_metric_outputs_from_config`` for explicit downstream metric",
        "Start with public helpers from ``spatial_vtk.spatial``",
        "``load_standard_spatial_workflow_output_status``",
        "result-owned summary/derived-output runner gates",
        "``load_standard_spatial_workflow_outputs``",
        "``run_spatial_statistics_workflow_from_config`` and",
        "``load_standard_geojson_workflow_output_status``",
        "Step 5 GeoJSON/corridor",
        "``load_standard_geojson_plotting_inputs``",
        "``spatial_vtk.spatial.plot`` and ``spatial_vtk.spatial.map``",
        "Routine notebooks should use the standard spatial and plotting result helpers\nfirst.",
        "custom orchestration that need to bypass the\nresult-owned notebook status/skip wrappers",
        "``spatial_vtk.visualize`` for the routine notebook surface",
        "``prepare_configured_dashboard_datasets_from_notebook_settings`` for Step 7",
        "``run_if_needed(...)``, ``summary_frame()``, ``status_frame()``, and",
        "``dashboard_readiness_summary_frame`` and",
        "``dashboard_output_status_frame`` for bounded dashboard status tables",
        "configured ``metrics_dashboard`` row dataset directory",
        "``dashboard_summaries`` summary-table directory",
        "``launch_configured_dashboards_from_notebook_settings`` for notebook",
        "public subpackages for custom scripts and\n  package extensions",
    ]
    for snippet in required:
        assert snippet in text

    forbidden = (
        "``io.metadata``",
        "``io.preprocessing``",
        "``qc.build``",
        "``metrics.workflow`` for",
        "``spatial.calculate``",
        "``visualize.dashboard`` for dashboard tables and Streamlit apps",
    )
    for snippet in forbidden:
        assert snippet not in text
    assert "path dictionaries" not in text
    assert "lower-level downstream metric" not in text
    assert "notebook-friendly output status\n  checks without hand-written path cells" not in text

    future = (docs.parent / "future_features.rst").read_text(encoding="utf-8")
    assert "public ``spatial_vtk.spatial`` GeoJSON and corridor" in future
    assert "helpers." in future
    assert "``spatial_vtk.spatial.calculate.geojson``" not in future
    assert "``spatial_vtk.spatial.calculate.corridors``" not in future


def test_notebook_helper_docs_prefer_standard_result_objects():
    """API-facing docstrings should not steer notebooks to lower-level wrappers."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    notebook_helpers = (repo_root / "src" / "spatial_vtk" / "config" / "notebook.py").read_text(encoding="utf-8")
    metric_configured = (
        repo_root / "src" / "spatial_vtk" / "metrics" / "workflow" / "configured.py"
    ).read_text(encoding="utf-8")
    metric_execution = (
        repo_root / "src" / "spatial_vtk" / "metrics" / "workflow" / "execution.py"
    ).read_text(encoding="utf-8")
    qc_workflow = (
        repo_root / "src" / "spatial_vtk" / "qc" / "build" / "workflow.py"
    ).read_text(encoding="utf-8")
    spatial_workflow = (
        repo_root / "src" / "spatial_vtk" / "spatial" / "calculate" / "workflow.py"
    ).read_text(encoding="utf-8")

    assert _flat("New notebooks should") in _flat(notebook_helpers)
    assert _flat("New notebooks should use :func:`run_notebook_step_if_needed`") in _flat(notebook_helpers)
    assert _flat("This execution primitive is used by :func:`run_notebook_step_if_needed`") in _flat(notebook_helpers)
    assert _flat("Standard workflow result objects use this helper internally") in _flat(notebook_helpers)
    assert _flat("Optional standard diagnostic comparison settings to include") in _flat(notebook_helpers)
    assert _flat("generic diagnostic settings to include") not in _flat(notebook_helpers)
    assert _flat("Custom workflow cells can call it\n    directly when they already own the readiness object") in _flat(notebook_helpers)
    assert _flat("Notebook workflow cells often call :func:`run_notebook_step_if_needed`") not in _flat(notebook_helpers)
    assert _flat("This lower-level helper powers :func:`run_notebook_step_if_needed`") not in _flat(notebook_helpers)
    assert _flat("matching the lower-level notebook Slurm") not in _flat(notebook_helpers)
    assert _flat("Large-run notebooks use this helper") not in _flat(notebook_helpers)
    assert _flat("Large-run notebooks should normally start with") in _flat(metric_configured)
    assert _flat("``load_standard_metric_workflow_outputs()``") in _flat(metric_configured)
    assert _flat("call that result object's\n``run_*_step_if_needed()`` methods") in _flat(metric_configured)
    assert _flat("Large-run notebooks should pass these helpers to") not in _flat(metric_configured)
    assert _flat("Use the direct\nhelpers in this module from scripts or custom orchestration") in _flat(metric_configured)
    assert (
        _flat("``load_standard_metric_workflow_outputs(...).run_slurm_step_if_needed(...)``") in _flat(metric_configured)
    )
    assert _flat("metric result object owns this readiness check") in _flat(metric_configured)
    assert _flat("Use this direct readiness\n    helper from scripts or custom orchestration") in _flat(metric_configured)
    assert (
        _flat("The returned object is compatible with\n    ``spatial_vtk.config.run_notebook_step_if_needed``") not in _flat(metric_configured)
    )
    assert _flat("Standard Step 3 notebooks normally get this status through") in _flat(metric_execution)
    assert _flat("``load_standard_metric_workflow_outputs(...).run_slurm_step_if_needed(...)``") in _flat(metric_execution)
    assert _flat("Routine notebooks should use the standard metric workflow result") in _flat(metric_execution)
    assert _flat("object's ``run_slurm_step_if_needed(...)`` method") in _flat(metric_execution)
    assert _flat("Readiness object compatible with\n        ``spatial_vtk.config.run_notebook_step_if_needed``") not in _flat(metric_execution)
    assert _flat("through\n``run_or_submit_notebook_function()``") not in _flat(metric_configured)
    assert (
        _flat("``load_standard_qc_workflow_outputs(...).run_inventory_step_if_needed(...)``") in _flat(qc_workflow)
    )
    assert _flat("``load_standard_qc_workflow_outputs(...).run_overlap_step_if_needed(...)``") in _flat(qc_workflow)
    assert _flat("``load_standard_qc_workflow_outputs(...).run_summary_step_if_needed(...)``") in _flat(qc_workflow)
    assert _flat("Use this direct readiness\n    helper from scripts or custom orchestration") in _flat(qc_workflow)
    assert (
        _flat("large-run notebooks before they call\n    :func:`spatial_vtk.config.run_notebook_step_if_needed`") not in _flat(qc_workflow)
    )
    assert _flat("Large-run notebooks should normally call") in _flat(spatial_workflow)
    assert _flat("``load_standard_spatial_workflow_output_status(...).run_summary_step_if_needed(...)``") in _flat(spatial_workflow)
    assert _flat("Use this direct readiness helper from\n    scripts or custom orchestration") in _flat(spatial_workflow)
    assert _flat("Large-run notebooks can pass this directly to\n    :func:`spatial_vtk.config.run_notebook_step_if_needed`") not in _flat(spatial_workflow)


def test_spatial_plot_public_entry_point_is_lazy():
    import spatial_vtk.spatial.plot as spatial_plot

    assert "plot_correlogram" in spatial_plot.__all__
    assert "prepare_spatial_figure_context" in spatial_plot.__all__
    assert "prepare_spatial_figure_context_from_notebook_settings" in spatial_plot.__all__
    assert "SpatialFigureSuiteResult" in spatial_plot.__all__
    assert "SpatialSummaryFigureResult" in spatial_plot.__all__
    assert "StandardSpatialDiagnosticFigureResult" in spatial_plot.__all__
    assert "StandardSpatialMapFigureResult" in spatial_plot.__all__
    assert "write_large_run_geojson_region_figures_from_outputs" in spatial_plot.__all__
    assert "write_large_run_geojson_region_figures_from_notebook_settings" in spatial_plot.__all__
    assert "write_large_run_region_boxplot_from_outputs" in spatial_plot.__all__
    assert "write_large_run_region_boxplot_from_notebook_settings" in spatial_plot.__all__
    assert "write_large_run_spatial_figure_suite_from_notebook_settings" in spatial_plot.__all__
    assert "write_large_run_spatial_summary_figures_from_outputs" in spatial_plot.__all__
    assert "build_categorical_comparison_table" in spatial_plot.__all__
    assert "write_standard_spatial_diagnostic_figures" in spatial_plot.__all__
    assert "write_standard_spatial_map_figures" in spatial_plot.__all__
    assert callable(spatial_plot.plot_correlogram)
    assert callable(spatial_plot.SpatialFigureSuiteResult)
    assert callable(spatial_plot.SpatialSummaryFigureResult)
    assert callable(spatial_plot.StandardSpatialDiagnosticFigureResult)
    assert callable(spatial_plot.StandardSpatialMapFigureResult)
    assert callable(spatial_plot.prepare_spatial_figure_context)
    assert callable(spatial_plot.prepare_spatial_figure_context_from_notebook_settings)
    assert callable(spatial_plot.write_large_run_geojson_region_figures_from_outputs)
    assert callable(spatial_plot.write_large_run_geojson_region_figures_from_notebook_settings)
    assert callable(spatial_plot.write_large_run_region_boxplot_from_outputs)
    assert callable(spatial_plot.write_large_run_region_boxplot_from_notebook_settings)
    assert callable(spatial_plot.write_large_run_spatial_figure_suite_from_notebook_settings)
    assert callable(spatial_plot.build_categorical_comparison_table)
    assert callable(spatial_plot.write_large_run_spatial_summary_figures_from_outputs)
    context_signature = inspect.signature(spatial_plot.SpatialFigureContext.from_config)
    assert context_signature.parameters["verbose"].default is True
    notebook_source = inspect.getsource(spatial_plot.prepare_spatial_figure_context_from_notebook_settings)
    assert 'setdefault("verbose", False)' in notebook_source


def test_spatial_workflow_loaders_are_top_level_and_lightweight(monkeypatch):
    import sys

    # delitem restores the original module afterwards; a bare pop would leave later
    # tests holding a second copy of large_run that their monkeypatches miss.
    monkeypatch.delitem(sys.modules, "spatial_vtk.spatial.plot.large_run", raising=False)
    import spatial_vtk.spatial.plot as spatial_plot_package

    # Re-importing binds a new module object on the parent package too; restore that as well.
    monkeypatch.delattr(spatial_plot_package, "large_run", raising=False)

    import spatial_vtk.spatial as spatial

    for name in (
        "load_standard_geojson_workflow_output_status",
        "load_standard_geojson_plotting_inputs",
        "load_standard_additional_plotting_output_status",
        "load_standard_additional_plotting_inputs",
    ):
        assert name in spatial.__all__
        assert callable(getattr(spatial, name))
    assert "spatial_vtk.spatial.plot.large_run" not in sys.modules

    import spatial_vtk.spatial.plot as spatial_plot

    assert callable(spatial_plot.write_standard_spatial_diagnostic_figures)
    assert callable(spatial_plot.write_standard_spatial_map_figures)
    assert spatial_plot.plot_correlogram is spatial_plot.plot_correlogram


def test_metric_plot_public_entry_point_exposes_large_run_suite():
    import spatial_vtk.metrics.plot as metric_plot

    assert "MetricFigureSuiteResult" in metric_plot.__all__
    assert "StandardMetricDiagnosticFigureResult" in metric_plot.__all__
    assert "write_large_run_metric_figure_suite_from_notebook_settings" in metric_plot.__all__
    assert "write_standard_metric_diagnostic_figures" in metric_plot.__all__
    assert callable(metric_plot.MetricFigureSuiteResult)
    assert callable(metric_plot.StandardMetricDiagnosticFigureResult)
    assert callable(metric_plot.write_large_run_metric_figure_suite_from_notebook_settings)
    assert callable(metric_plot.write_standard_metric_diagnostic_figures)
    context_signature = inspect.signature(metric_plot.MetricFigureContext.from_metrics_long)
    assert context_signature.parameters["verbose"].default is True
    frame_context_signature = inspect.signature(metric_plot.MetricFigureContext.from_frame)
    assert frame_context_signature.parameters["verbose"].default is True
    assert (
        metric_plot.write_large_run_metric_figure_suite_from_notebook_settings
        is metric_plot.write_large_run_metric_figure_suite_from_notebook_settings
    )
    suite_source = inspect.getsource(metric_plot.write_large_run_metric_figure_suite_from_notebook_settings)
    assert "verbose=False" in suite_source
    assert "PSA passband heatmaps are intentionally skipped" in suite_source
    assert "skip heatmap for PSA" not in suite_source


def test_waveform_large_run_helper_is_public():
    import spatial_vtk.visualize as visualize
    import spatial_vtk.visualize.waveforms as waveforms

    assert "write_waveform_comparison_from_outputs" in visualize.__all__
    assert "write_waveform_comparison_from_outputs" in waveforms.__all__
    assert "write_waveform_comparison_from_notebook_settings" in visualize.__all__
    assert "write_waveform_comparison_from_notebook_settings" in waveforms.__all__
    assert "write_large_run_waveform_comparison_from_outputs" in visualize.__all__
    assert "write_large_run_waveform_comparison_from_outputs" in waveforms.__all__
    assert "station_event_waveform_order_frame" in visualize.__all__
    assert "station_event_waveform_order_frame" in waveforms.__all__
    assert callable(waveforms.write_waveform_comparison_from_outputs)
    assert callable(waveforms.write_waveform_comparison_from_notebook_settings)
    assert callable(waveforms.station_event_waveform_order_frame)
    assert callable(waveforms.write_large_run_waveform_comparison_from_outputs)
    assert visualize.write_waveform_comparison_from_outputs is waveforms.write_waveform_comparison_from_outputs
    assert visualize.write_waveform_comparison_from_notebook_settings is waveforms.write_waveform_comparison_from_notebook_settings
    assert visualize.write_large_run_waveform_comparison_from_outputs is waveforms.write_large_run_waveform_comparison_from_outputs


def test_large_run_csv_readers_use_stable_dtype_inference():
    """Large-run full-table CSV readers should avoid mixed-type dtype warnings."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    snippets = {
        "src/spatial_vtk/qc/build/inventory.py": "return read_table(path)",
        "src/spatial_vtk/qc/build/workflow.py": "return _shared_read_table(path)",
        "src/spatial_vtk/metrics/workflow/tasks.py": "return read_disk_table(path)",
        "src/spatial_vtk/metrics/workflow/outputs.py": "return read_disk_table(path)",
        "src/spatial_vtk/metrics/workflow/inventory.py": "return _read_table(path)",
        "src/spatial_vtk/metrics/calculate/enrich.py": "return read_disk_table(path)",
        "src/spatial_vtk/io/metric_inputs.py": "return read_disk_table(path)",
        "src/spatial_vtk/io/master_lists.py": "return read_disk_table(path)",
        "src/spatial_vtk/io/tables.py": "df = pd.read_csv(path, low_memory=False)",
        "src/spatial_vtk/cli/__init__.py": "return read_table(table_path)",
        "src/spatial_vtk/visualize/dashboard/contracts.py": "return _read_table(path)",
        "src/spatial_vtk/visualize/dashboard/export.py": "return _read_table(path)",
        "src/spatial_vtk/visualize/qc/overview.py": "return read_disk_table(path)",
        "src/spatial_vtk/visualize/context/figures.py": "return read_disk_table(path)",
        "src/spatial_vtk/qc/review/tables.py": "normalize_manual_qc_decisions(read_table(source))",
        "src/spatial_vtk/metrics/calculate/phasenet_adapter.py": "picks = pd.read_csv(phasenet_csv, low_memory=False)",
        "src/spatial_vtk/metrics/calculate/arrival_picks.py": "df = read_table(source)",
        "src/spatial_vtk/io/metadata.py": "prepare_event_station_table(read_table(path)",
        "src/spatial_vtk/io/catalogs.py": "return read_table(path or default_event_patch_csv(), **kwargs)",
        "src/spatial_vtk/io/plans.py": "read_table(args.metrics_table)",
        "src/spatial_vtk/spatial/calculate/geojson.py": "pd.read_csv(path, usecols=columns, chunksize=chunksize, low_memory=False)",
        "src/spatial_vtk/metrics/workflow/execution.py": "columns = table_columns(path)",
    }
    for relative_path, snippet in snippets.items():
        text = (repo_root / relative_path).read_text(encoding="utf-8")
        assert snippet in text, relative_path
    checkpoint_header_snippets = [
        ("src/spatial_vtk/qc/build/inventory.py", "frame = frame.reindex(columns=table_columns(checkpoint))"),
        ("src/spatial_vtk/qc/build/workflow.py", "frame = frame.reindex(columns=_table_columns(checkpoint))"),
        ("src/spatial_vtk/qc/build/workflow.py", 'if not {"event_id", "station"} <= set(_table_columns(checkpoint)):'),
        ("src/spatial_vtk/spatial/calculate/geojson.py", "pd.read_csv(path, nrows=0, low_memory=False)"),
    ]
    for relative_path, snippet in checkpoint_header_snippets:
        text = (repo_root / relative_path).read_text(encoding="utf-8")
        assert snippet in text, relative_path


def test_table_helper_docstrings_describe_csv_and_parquet_paths():
    """Public helper docstrings should match shared CSV or Parquet table support."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    required = {
        "src/spatial_vtk/qc/review/tables.py": [
            "Load manual QC decisions from a CSV or Parquet table.",
            "Path to a CSV or Parquet decision table.",
            "Decision table or path to a CSV or Parquet table.",
        ],
        "src/spatial_vtk/io/master_lists.py": [
            "Station metadata tables or paths to CSV or Parquet tables.",
            "Event metadata tables or paths to CSV or Parquet tables.",
        ],
        "src/spatial_vtk/metrics/calculate/enrich.py": [
            "Optional metadata tables or paths to CSV or Parquet tables.",
        ],
    }
    forbidden = {
        "src/spatial_vtk/qc/review/tables.py": [
            "Load manual QC decisions from CSV.",
            "Decision CSV path.",
            "Decision table or CSV path.",
            "Decision table or CSV or Parquet path.",
        ],
        "src/spatial_vtk/io/master_lists.py": [
            "Station metadata tables or CSV paths.",
            "Event metadata tables or CSV paths.",
            "Station metadata tables or CSV or Parquet paths.",
            "Event metadata tables or CSV or Parquet paths.",
        ],
        "src/spatial_vtk/metrics/calculate/enrich.py": [
            "Optional metadata tables or CSV paths.",
            "Optional metadata tables or CSV or Parquet paths.",
        ],
    }
    for relative_path, snippets in required.items():
        text = (repo_root / relative_path).read_text(encoding="utf-8")
        for snippet in snippets:
            assert snippet in text, (relative_path, snippet)
    for relative_path, snippets in forbidden.items():
        text = (repo_root / relative_path).read_text(encoding="utf-8")
        for snippet in snippets:
            assert snippet not in text, (relative_path, snippet)


def test_current_table_format_help_uses_consistent_wording():
    """Current user-facing help/docs should describe CSV or Parquet support consistently."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    checked = [
        "src/spatial_vtk/cli/__init__.py",
        "src/spatial_vtk/io/catalogs.py",
        "src/spatial_vtk/io/master_lists.py",
        "src/spatial_vtk/io/metric_inputs.py",
        "src/spatial_vtk/io/plans.py",
        "src/spatial_vtk/io/preprocessing.py",
        "src/spatial_vtk/io/waveforms.py",
        "src/spatial_vtk/io/workflows.py",
        "src/spatial_vtk/metrics/calculate/enrich.py",
        "src/spatial_vtk/metrics/calculate/phasenet_adapter.py",
        "src/spatial_vtk/metrics/workflow/execution.py",
        "src/spatial_vtk/metrics/workflow/run.py",
        "src/spatial_vtk/metrics/workflow/tasks.py",
        "src/spatial_vtk/qc/build/inventory.py",
        "src/spatial_vtk/qc/review/tables.py",
        "src/spatial_vtk/spatial/calculate/geojson.py",
        "src/spatial_vtk/visualize/dashboard/contracts.py",
        "docs/conf.py",
        "docs/reference/api/io.rst",
        "docs/reference/cli/dashboard.rst",
        "docs/reference/cli/io.rst",
        "docs/reference/cli/map.rst",
        "docs/reference/cli/metrics.rst",
        "docs/reference/cli/plot.rst",
        "docs/reference/cli/qc.rst",
        "docs/reference/cli/visualize.rst",
        "docs/reference/cli_api.rst",
        "docs/reference/python_workflows.rst",
        "tools/generate_cli_reference.py",
    ]
    forbidden = ("CSV/parquet", "csv/parquet", "CSV/Parquet", "CSV or parquet", "csv or parquet")
    offenders: list[str] = []
    for relative_path in checked:
        text = (repo_root / relative_path).read_text(encoding="utf-8")
        for token in forbidden:
            if token in text:
                offenders.append(f"{relative_path}: {token}")
    assert not offenders, "\n".join(offenders)


def test_cli_table_writes_keep_standard_csv_parquet_lightweight():
    """Generic CLI table writes should avoid config imports for standard paths."""

    source = (pathlib.Path(__file__).resolve().parents[1] / "src" / "spatial_vtk" / "cli" / "__init__.py").read_text(
        encoding="utf-8"
    )
    helper = source.split("def _write_table", 1)[1].split("\ndef ", 1)[0]
    assert "df.to_csv(written, index=False)" in helper
    assert "df.to_parquet(output, index=False)" in helper
    assert "from spatial_vtk.io import write_table" in helper
    assert "written = write_table(df, output, index=False)" in helper


def test_generic_table_io_defers_config_runtime_imports():
    """Generic CSV/Parquet table helpers should import without config dependencies."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    relative_path = "src/spatial_vtk/io/tables.py"
    source = (repo_root / relative_path).read_text(encoding="utf-8")
    tree = ast.parse(source)
    forbidden_modules = {
        "spatial_vtk.config.outputs",
        "spatial_vtk.config.runtime",
    }
    offenders = [
        node.module
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module in forbidden_modules
    ]
    assert not offenders, "\n".join(str(module) for module in offenders)


def test_step1_workflow_helpers_defer_config_runtime_imports():
    """Step 1 workflow helper modules should not import config runtime at module import time."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    forbidden_modules = {
        "spatial_vtk.config",
        "spatial_vtk.config.outputs",
        "spatial_vtk.config.runtime",
    }
    for relative_path in [
        "src/spatial_vtk/io/preprocessing.py",
        "src/spatial_vtk/io/workflows.py",
    ]:
        source = (repo_root / relative_path).read_text(encoding="utf-8")
        tree = ast.parse(source)
        offenders = [
            node.module
            for node in tree.body
            if isinstance(node, ast.ImportFrom) and node.module in forbidden_modules
        ]
        assert not offenders, relative_path


def test_cli_workflow_helpers_use_public_package_surfaces():
    """Curated CLI helpers should not reach into notebook-facing implementation modules."""

    source = (pathlib.Path(__file__).resolve().parents[1] / "src" / "spatial_vtk" / "cli" / "__init__.py").read_text(
        encoding="utf-8"
    )
    forbidden_imports = [
        "from spatial_vtk.visualize.dashboard.contracts import dashboard_output_paths",
        "from spatial_vtk.io.preprocessing import preprocessed_waveform_metadata_paths",
        "from spatial_vtk.io.tables import read_table",
        "from spatial_vtk.io.tables import write_table",
    ]
    offenders = [import_line for import_line in forbidden_imports if import_line in source]
    assert not offenders, "\n".join(offenders)
    assert "from spatial_vtk.visualize.dashboard import dashboard_output_paths" in source
    assert "from spatial_vtk.io import preprocessed_waveform_metadata_paths" in source
    assert "from spatial_vtk.io import read_table" in source
    assert "from spatial_vtk.io import write_table" in source


def test_config_notebook_helpers_use_public_package_surfaces():
    """Notebook config helpers should delegate through stable package surfaces."""

    source = (
        pathlib.Path(__file__).resolve().parents[1] / "src" / "spatial_vtk" / "config" / "notebook.py"
    ).read_text(encoding="utf-8")
    forbidden_imports = [
        "from spatial_vtk.visualize.dashboard.contracts import dashboard_output_paths",
        "from spatial_vtk.io.tables import preview_output_table",
    ]
    offenders = [import_line for import_line in forbidden_imports if import_line in source]
    assert not offenders, "\n".join(offenders)
    assert "from spatial_vtk.visualize.dashboard import dashboard_output_paths" in source
    assert "from spatial_vtk.io import preview_output_table" in source


def test_io_plan_cli_uses_shared_table_helpers():
    """Metric completeness CLI wrapper should accept CSV or Parquet tables."""

    source = (pathlib.Path(__file__).resolve().parents[1] / "src" / "spatial_vtk" / "io" / "plans.py").read_text(
        encoding="utf-8"
    )
    helper = source.split("def main", 1)[1].split("\ndef ", 1)[0]
    assert "from spatial_vtk.io.tables import read_table, write_table" in helper
    assert "expected_metric_rows_from_inventory(read_table(args.qc_inventory), plan)" in helper
    assert "compare_metric_plan_to_table(expected, read_table(args.metrics_table))" in helper
    assert "write_table(missing, args.missing_metrics_output, index=False)" in helper
    assert ".to_csv(" not in helper
    assert ".to_parquet(" not in helper
    assert "QC inventory CSV or Parquet table." in source
    assert "Existing metrics CSV or Parquet table." in source


def test_dashboard_summary_writes_use_shared_writer():
    """Dashboard summary exports should use package table writer semantics."""

    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "visualize"
        / "dashboard"
        / "tables.py"
    ).read_text(encoding="utf-8")
    helper = source.split("def write_dashboard_summaries", 1)[1].split("\ndef ", 1)[0]
    assert "from spatial_vtk.io.tables import write_table" in helper
    assert "written[name] = write_table(table, path, index=False)" in helper
    assert ".to_csv(" not in helper
    assert ".to_parquet(" not in helper


def test_lightweight_table_helper_modules_defer_config_bound_table_imports():
    """Table helper modules should not import config-bound table I/O at module import time."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    modules = [
        "src/spatial_vtk/io/metric_inputs.py",
        "src/spatial_vtk/io/master_lists.py",
        "src/spatial_vtk/io/catalogs.py",
        "src/spatial_vtk/io/plans.py",
        "src/spatial_vtk/metrics/workflow/inventory.py",
        "src/spatial_vtk/qc/review/tables.py",
        "src/spatial_vtk/visualize/dashboard/contracts.py",
        "src/spatial_vtk/visualize/dashboard/export.py",
        "src/spatial_vtk/visualize/dashboard/tables.py",
    ]
    for relative_path in modules:
        source = (repo_root / relative_path).read_text(encoding="utf-8")
        tree = ast.parse(source)
        offenders = [
            node
            for node in tree.body
            if isinstance(node, ast.ImportFrom) and node.module == "spatial_vtk.io.tables"
        ]
        assert not offenders, relative_path


def test_metric_plan_helpers_defer_config_runtime_imports():
    """In-memory metric plan helpers should import before config dependencies are installed."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    relative_path = "src/spatial_vtk/io/plans.py"
    source = (repo_root / relative_path).read_text(encoding="utf-8")
    tree = ast.parse(source)
    forbidden_modules = {
        "spatial_vtk.config.metrics",
        "spatial_vtk.config.runtime",
        "spatial_vtk.io.tables",
    }
    offenders = [
        node.module
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module in forbidden_modules
    ]
    assert not offenders, "\n".join(str(module) for module in offenders)


def test_dashboard_data_helpers_defer_config_runtime_imports():
    """Dashboard data helpers should not import config or table I/O at module import time."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    forbidden_modules = {
        "spatial_vtk.config.outputs",
        "spatial_vtk.config.runtime",
        "spatial_vtk.io.tables",
    }
    for relative_path in [
        "src/spatial_vtk/visualize/dashboard/contracts.py",
        "src/spatial_vtk/visualize/dashboard/export.py",
    ]:
        source = (repo_root / relative_path).read_text(encoding="utf-8")
        tree = ast.parse(source)
        offenders = [
            node.module
            for node in tree.body
            if isinstance(node, ast.ImportFrom) and node.module in forbidden_modules
        ]
        assert not offenders, relative_path


def test_metric_inventory_helpers_defer_config_runtime_imports():
    """Metric inventory helpers should import before config dependencies are installed."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    relative_path = "src/spatial_vtk/metrics/workflow/inventory.py"
    source = (repo_root / relative_path).read_text(encoding="utf-8")
    tree = ast.parse(source)
    forbidden_modules = {
        "spatial_vtk.config.runtime",
        "spatial_vtk.io.tables",
    }
    offenders = [
        node.module
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module in forbidden_modules
    ]
    assert not offenders, "\n".join(str(module) for module in offenders)


def test_metric_workflow_helpers_defer_config_and_runner_imports():
    """Metric workflow orchestration helpers should keep heavyweight imports at call time."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    checks = {
        "src/spatial_vtk/metrics/workflow/configured.py": {
            "spatial_vtk.config.outputs",
            "spatial_vtk.config.runtime",
        },
        "src/spatial_vtk/metrics/workflow/outputs.py": {
            "spatial_vtk.config.outputs",
            "spatial_vtk.config.runtime",
            "spatial_vtk.metrics.calculate.enrich",
            "spatial_vtk.metrics.workflow.run",
        },
    }
    for relative_path, forbidden_modules in checks.items():
        source = (repo_root / relative_path).read_text(encoding="utf-8")
        tree = ast.parse(source)
        offenders = [
            node.module
            for node in tree.body
            if isinstance(node, ast.ImportFrom) and node.module in forbidden_modules
        ]
        assert not offenders, relative_path


def test_slurm_and_qc_workflow_helpers_defer_config_imports():
    """Slurm and QC workflow helpers should not require config dependencies to import."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    checks = {
        "src/spatial_vtk/metrics/workflow/slurm.py": {
            "spatial_vtk.config.compute",
            "spatial_vtk.config.runtime",
        },
        "src/spatial_vtk/qc/build/slurm.py": {
            "spatial_vtk.config.compute",
            "spatial_vtk.config.metrics",
            "spatial_vtk.config.outputs",
            "spatial_vtk.config.runtime",
            "spatial_vtk.io.tables",
        },
        "src/spatial_vtk/qc/build/workflow.py": {
            "spatial_vtk.config.metrics",
            "spatial_vtk.config.outputs",
            "spatial_vtk.config.runtime",
            "spatial_vtk.io.tables",
        },
    }
    for relative_path, forbidden_modules in checks.items():
        source = (repo_root / relative_path).read_text(encoding="utf-8")
        tree = ast.parse(source)
        offenders = [
            node.module
            for node in tree.body
            if isinstance(node, ast.ImportFrom) and node.module in forbidden_modules
        ]
        assert not offenders, relative_path


def test_dashboard_metric_dataset_writes_use_shared_writer():
    """Dashboard metric parquet dataset files should use package writer semantics."""

    source = (
        pathlib.Path(__file__).resolve().parents[1]
        / "src"
        / "spatial_vtk"
        / "visualize"
        / "dashboard"
        / "export.py"
    ).read_text(encoding="utf-8")
    helper = source.split("def write_dashboard_metric_dataset", 1)[1].split("\ndef load_dashboard_metric_dataset", 1)[0]
    streaming_helper = source.split("def _write_partitioned_dashboard_metric_dataset_streaming", 1)[1].split("\ndef ", 1)[0]
    assert "from spatial_vtk.io.tables import write_table" in source
    assert '_write_table(long_df, root / "metrics_long.parquet", index=False)' in helper
    assert "_write_table(group, out_path, index=False)" in helper
    assert "_write_table(group, out_path, index=False)" in streaming_helper
    assert ".to_parquet(" not in helper
    assert ".to_parquet(" not in streaming_helper


def test_small_public_table_writes_use_shared_writer():
    """Small public helper outputs should use package table writer semantics."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    helpers = {
        "src/spatial_vtk/qc/review/tables.py": (
            "def write_manual_qc_decisions",
            "return write_table(normalize_manual_qc_decisions(df), output, index=False)",
        ),
        "src/spatial_vtk/metrics/calculate/arrival_picks.py": (
            "def write_arrival_pick_catalog",
            "return write_table(normalize_pick_catalog(df), output, index=False)",
        ),
        "src/spatial_vtk/io/master_lists.py": (
            "def _write_table",
            "return write_table(df, output, index=False)",
        ),
        "src/spatial_vtk/io/waveforms.py": (
            "def write_trace_metadata_table",
            "return write_table(trace_metadata_table(stream, source=source, event_id=event_id), output, index=False)",
        ),
        "src/spatial_vtk/visualize/dashboard/exports.py": (
            "def write_manual_review_queue",
            "path = write_table(pd.DataFrame(normalized, columns=list(QUEUE_COLUMNS)), path, index=False)",
        ),
        "src/spatial_vtk/spatial/calculate/geology.py": (
            "def bootstrap_contrast_table",
            "write_table(out, Path(outpath).expanduser(), index=False)",
        ),
        "src/spatial_vtk/spatial/calculate/geojson.py": (
            "def _maybe_write_table",
            "write_table(df, Path(outpath).expanduser(), index=False)",
        ),
    }
    for relative_path, (function_marker, expected_write) in helpers.items():
        source = (repo_root / relative_path).read_text(encoding="utf-8")
        helper = source.split(function_marker, 1)[1].split("\ndef ", 1)[0]
        assert "write_table" in source, relative_path
        assert expected_write in helper, relative_path
        assert ".to_csv(" not in helper, relative_path
        assert ".to_parquet(" not in helper, relative_path
    io_source = (repo_root / "src" / "spatial_vtk" / "io" / "__init__.py").read_text(encoding="utf-8")
    assert '"write_trace_metadata_table": "spatial_vtk.io.waveforms"' in io_source


def test_large_run_parquet_metadata_helpers_do_not_full_read_fallbacks():
    """Schema and bounded-read helpers must not full-read large parquet tables."""

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    source_root = repo_root / "src" / "spatial_vtk"
    offenders: list[str] = []
    full_head_pattern = re.compile(r"pd\.read_parquet\([^\n]*\)\.head\(")
    broad_fallback_pattern = re.compile(
        r"except Exception:\n(?:[ \t]+[^\n]*\n){0,6}?[ \t]+(?:return\s+)?(?:\w+\s*=\s*)?pd\.read_parquet\(",
        re.MULTILINE,
    )
    for path in sorted(source_root.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        matches = []
        if full_head_pattern.search(text):
            matches.append("pd.read_parquet(...).head(...)")
        if broad_fallback_pattern.search(text):
            matches.append("except Exception full-read fallback")
        if matches:
            offenders.append(f"{path.relative_to(repo_root)}: {', '.join(matches)}")
    assert not offenders, "\n".join(offenders)
