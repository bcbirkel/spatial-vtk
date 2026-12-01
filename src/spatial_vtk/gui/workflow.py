"""Workbench page layout: which ``svtk`` commands belong to which step.

The order follows the tutorial notebooks (ingest, QC, metrics, spatial
statistics, maps/figures, dashboards). Steps list command-path prefixes rather
than individual commands, so new CLI subcommands appear in the right step
without editing this file.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class WorkflowStep:
    """One workbench step.

    Parameters
    ----------
    key
        Stable identifier used in URLs and widget keys.
    title
        Page title.
    icon
        Material icon name shown in the sidebar.
    summary
        One-sentence description shown at the top of the page.
    command_prefixes
        ``svtk`` command paths (or prefixes) offered on this page.
    """

    key: str
    title: str
    icon: str
    summary: str
    command_prefixes: tuple[tuple[str, ...], ...] = field(default_factory=tuple)


WORKFLOW_STEPS: tuple[WorkflowStep, ...] = (
    WorkflowStep(
        "ingest",
        "1 · Ingest & prepare",
        ":material/input:",
        "Normalize station and event metadata, build observed/synthetic inventories, and preprocess waveforms.",
        (("io",),),
    ),
    WorkflowStep(
        "qc",
        "2 · Quality control",
        ":material/fact_check:",
        "Build QC inventories (locally or on SLURM), export manual review queues, and plot retention diagnostics.",
        (("qc",), ("visualize", "qc")),
    ),
    WorkflowStep(
        "metrics",
        "3 · Metrics & residuals",
        ":material/functions:",
        "Plan metric tasks, run them locally or as a SLURM array, merge batches and write standard outputs.",
        (("metrics",), ("plot", "metrics")),
    ),
    WorkflowStep(
        "figures",
        "5 · Maps & figures",
        ":material/map:",
        "Make context, waveform, spatial and map figures from any table the earlier steps wrote.",
        (("visualize", "context"), ("visualize", "waveforms"), ("plot", "spatial"), ("map",)),
    ),
)

# Public functions offered on the spatial-statistics page (run via ``svtk call``).
SPATIAL_FUNCTIONS: tuple[str, ...] = (
    "spatial_vtk.spatial.calculate.normalize_metrics_table",
    "spatial_vtk.spatial.calculate.build_metric_field",
    "spatial_vtk.spatial.calculate.center_field_by_event",
    "spatial_vtk.spatial.calculate.summarize_station_bias",
    "spatial_vtk.spatial.calculate.build_distance_bin_summary",
    "spatial_vtk.spatial.calculate.build_directional_distance_bin_summary",
    "spatial_vtk.spatial.calculate.compute_global_morans_i",
    "spatial_vtk.spatial.calculate.evaluate_spatial_block_holdouts",
    "spatial_vtk.spatial.calculate.build_station_feature_table",
    "spatial_vtk.spatial.calculate.run_residual_feature_clustering",
    "spatial_vtk.spatial.calculate.assign_redcap_clusters",
    "spatial_vtk.spatial.calculate.compute_pca_spatial_modes",
    "spatial_vtk.spatial.calculate.pattern_similarity",
    "spatial_vtk.spatial.calculate.build_path_table",
    "spatial_vtk.spatial.calculate.summarize_residuals_by_path_bin",
    "spatial_vtk.spatial.calculate.classify_paths_with_geojson",
    "spatial_vtk.spatial.calculate.add_geojson_metadata_to_metrics",
    "spatial_vtk.spatial.calculate.summarize_metrics_by_geojson",
    "spatial_vtk.spatial.calculate.select_events_in_corridors",
    "spatial_vtk.spatial.calculate.summarize_corridor_event_counts",
    "spatial_vtk.spatial.calculate.bootstrap_contrast_table",
    "spatial_vtk.spatial.calculate.run_geology_spatial_tests",
)


def commands_for_step(step: WorkflowStep, available: list[tuple[str, ...]]) -> list[tuple[str, ...]]:
    """Return the available command paths that belong to ``step``, in CLI order.

    ``list`` helper commands of the plotting registries are left out because
    the GUI already lists every figure.
    """

    out = []
    for path in available:
        if path[-1] == "list":
            continue
        if any(path[: len(prefix)] == prefix for prefix in step.command_prefixes):
            out.append(path)
    return out


__all__ = ["SPATIAL_FUNCTIONS", "WORKFLOW_STEPS", "WorkflowStep", "commands_for_step"]
