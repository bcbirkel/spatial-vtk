"""The guided workflow: steps, tasks, and the files each one reads and creates.

This module is the workbench's script. It lists every task of the validation
workflow in the order a person does them, in plain language, together with the
``svtk`` command that performs it. The workbench resolves each task's input
and output files from the project config, so nobody has to know which file a
command wants or what a command is called.

Nothing here imports Streamlit, so the catalog is covered by ordinary tests:
every command, option and output key named below is checked against the real
``svtk`` parser and output registry.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

# --------------------------------------------------------------------------- data model


@dataclass(frozen=True)
class FileRef:
    """A file a task reads or creates, described for a person.

    Parameters
    ----------
    label
        Plain-language name, such as ``"Cleaned station list"``.
    source
        Where the path comes from: ``"config:paths.<key>"`` (several keys
        separated by ``|`` mean "the first one that is set"),
        ``"output:<kind>:<registry key>"``, ``"preprocessed:<name>"`` or
        ``"spatial:metrics_table"``.
    optional
        Optional files never block a task and are not needed for "done".
    note
        Short extra explanation shown under the path.
    """

    label: str
    source: str
    optional: bool = False
    note: str = ""


@dataclass(frozen=True)
class Option:
    """One setting a person can change before running a task.

    Parameters
    ----------
    flag
        ``svtk`` option the value is sent with, such as ``"--bounds"``.
    label, help
        Plain-language label and explanation.
    kind
        ``"choice"``, ``"multi"`` (repeated flag), ``"text"``, ``"int"``,
        ``"float"`` or ``"bool"``.
    default
        Starting value. For ``"multi"`` a tuple; ``None`` means "leave it to
        the config".
    choices
        Fixed choices for ``"choice"`` and ``"multi"``.
    choices_from
        Take the choices from the project instead: ``"bounds"``,
        ``"metrics"``, ``"models"`` or ``"components"``.
    command
        Index of the task command that receives the option.
    """

    flag: str
    label: str
    help: str = ""
    kind: str = "text"
    default: Any = None
    choices: tuple[str, ...] = ()
    choices_from: str = ""
    command: int = 0

    @property
    def key(self) -> str:
        """Return a stable key for widget state."""

        return f"{self.command}:{self.flag}"


@dataclass(frozen=True)
class Command:
    """One ``svtk`` command of a task.

    Parameters
    ----------
    path
        Subcommand path, such as ``("io", "prepare-stations")``.
    args
        Fixed arguments always sent.
    file_args
        ``(flag, FileRef.source)`` pairs sent when that file resolves.
    """

    path: tuple[str, ...]
    args: tuple[str, ...] = ()
    file_args: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Task:
    """One thing a person does in a step.

    Parameters
    ----------
    key
        Stable identifier used for job records and widget keys.
    title
        What the task does, as an instruction ("Clean up the station list").
    what
        One or two sentences on what happens and why it matters.
    commands
        ``svtk`` commands run in order.
    reads, creates
        Files the task needs and files it writes.
    options
        Settings worth showing; everything else is under "Advanced".
    optional
        Optional tasks do not count toward a step being complete.
    slow
        Marks tasks that can take long on large datasets.
    """

    key: str
    title: str
    what: str
    commands: tuple[Command, ...]
    reads: tuple[FileRef, ...] = ()
    creates: tuple[FileRef, ...] = ()
    options: tuple[Option, ...] = ()
    optional: bool = False
    slow: bool = False


@dataclass(frozen=True)
class Step:
    """One page of the guided workflow."""

    key: str
    number: int
    title: str
    icon: str
    summary: str
    intro: str
    tasks: tuple[Task, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class ResolvedFile:
    """A :class:`FileRef` resolved against a project config."""

    label: str
    display: str
    path: Path | None
    exists: bool
    optional: bool = False
    is_pattern: bool = False
    note: str = ""
    modified: float | None = None


@dataclass(frozen=True)
class TaskStatus:
    """Where a task stands.

    ``state`` is ``"running"``, ``"done"``, ``"failed"``, ``"ready"`` or
    ``"blocked"``; ``message`` explains it in a sentence.
    """

    state: str
    message: str
    missing: tuple[str, ...] = ()


# --------------------------------------------------------------------------- shared file references

STATIONS_IN = FileRef("Your station list", "config:paths.station_metadata", note="A table with one row per station: station code, network, latitude and longitude.")
EVENTS_IN = FileRef("Your event list", "config:paths.event_metadata", note="A table with one row per earthquake: event ID, origin time, latitude, longitude, depth and magnitude.")
RECORDS_IN = FileRef("Your event–station record list", "config:paths.event_station_table", optional=True, note="One row per event–station pair you want to compare. If you have none, it is built from the station and event lists.")
OBSERVED_IN = FileRef("Observed waveform files", "config:paths.observed_template|paths.observed_root", note="The recorded seismograms.")
SYNTHETIC_IN = FileRef("Synthetic waveform files", "config:paths.synthetic_template|paths.synthetic_root", note="The simulated seismograms, one set per velocity model.")
REGIONS_IN = FileRef("Your region outlines (GeoJSON)", "config:paths.region_geojson", note="Polygons such as basins or mountain ranges. Draw them on the 'Draw regions' page if you have none.")

STATIONS = FileRef("Cleaned station list", "output:table:prepared_stations")
EVENTS = FileRef("Cleaned event list", "output:table:prepared_events")
RECORDS = FileRef("Event–station record list", "output:table:event_station_records")
PRE_RECORDS = FileRef("Record list pointing at the processed waveforms", "preprocessed:event_station_path")
PRE_TRACES = FileRef("List of every processed trace", "preprocessed:trace_metadata_path")
PRE_MANIFEST = FileRef("Processing log (one row per file)", "preprocessed:manifest_path")
QC_TRACES = FileRef("QC result for every trace", "output:table:qc_trace_summary")
QC_INVENTORY = FileRef("QC inventory", "output:table:qc_inventory")
QC_OVERLAP = FileRef("QC inventory for records with both observed and synthetic data", "output:table:qc_inventory_overlap")
QC_RETENTION = FileRef("How many comparison pairs passed QC", "output:table:qc_metric_pair_retention")
METRIC_ROWS = FileRef("Raw metric results", "output:table:metric_rows")
METRICS_LONG = FileRef("Metric table (one row per measurement)", "output:table:metrics_long")
SPATIAL_METRICS = FileRef("Metric table used for spatial statistics", "spatial:metrics_table")
STATION_BIAS = FileRef("Average residual at each station", "output:table:station_bias")
CORRIDORS = FileRef("Corridor table", "output:table:corridors")

COMMON_METRICS = ("PGA", "PGV", "PGD", "PSA", "FAS")
RESIDUAL_TRANSFORMS = ("log2_residual", "ln_residual", "residual")
SCORE_TRANSFORMS = ("anderson_2004_gof", "olsen_mayhew_gof")
# Choice lists that always have a value: no "(use my config)" entry.
REQUIRED_CHOICES = ("bounds", "residuals", "scores")
# Every map is drawn on the Esri World Imagery basemap unless a person turns it off.
BASEMAP_SOURCE = "Esri.WorldImagery"
BASEMAP_ARGS = ("--basemap", "true", "--basemap-source", BASEMAP_SOURCE)

BOUNDS = Option("--bounds", "Map area", "Which named map window from your config to draw.", kind="choice", choices_from="bounds")


def _figure(key: str) -> FileRef:
    """Return a reference to one registered figure output."""

    return FileRef("Figure", f"output:figure:{key}")


# --------------------------------------------------------------------------- the workflow

STEPS: tuple[Step, ...] = (
    Step(
        "prepare",
        1,
        "Prepare your data",
        ":material/input:",
        "Tidy the station and event lists and filter the waveforms once, so every later step reads the same clean inputs.",
        "Spatial-VTK starts from four things you already have: a **station list**, an **event list**, your **observed** "
        "recordings and your **synthetic** (simulated) seismograms. This step checks and standardises them. "
        "Run the tasks from top to bottom; each one tells you which of your files it reads and what it creates.",
        (
            Task(
                "prepare_stations",
                "Clean up the station list",
                "Reads your station table and rewrites it with the standard column names every later step expects "
                "(station, network, latitude, longitude). Your original file is not changed.",
                (Command(("io", "prepare-stations")),),
                reads=(STATIONS_IN,),
                creates=(STATIONS,),
            ),
            Task(
                "prepare_events",
                "Clean up the event list",
                "Does the same for your earthquake table: standard names for event ID, origin time, location, depth and magnitude.",
                (Command(("io", "prepare-events")),),
                reads=(EVENTS_IN,),
                creates=(EVENTS,),
            ),
            Task(
                "prepare_records",
                "List the event–station records to compare",
                "Builds the list of event–station pairs (one row per earthquake recorded at one station) and works out "
                "where each observed and synthetic waveform file is. This list drives everything that follows.",
                (Command(("io", "prepare-event-stations")),),
                reads=(RECORDS_IN, STATIONS, EVENTS, OBSERVED_IN, SYNTHETIC_IN),
                creates=(RECORDS,),
            ),
            Task(
                "preprocess_waveforms",
                "Filter and resample the waveforms",
                "Applies the filter and sampling rate from your config (waveforms → preprocessing) to every observed and "
                "synthetic record and saves processed copies. Doing it once here means QC and metrics all use identical data.",
                (Command(("io", "preprocess-waveforms")),),
                reads=(RECORDS, OBSERVED_IN, SYNTHETIC_IN),
                creates=(PRE_RECORDS, PRE_TRACES, PRE_MANIFEST),
                options=(
                    Option("--overwrite", "Redo files that were already processed", "Turn on after changing the filter settings in your config.", kind="bool", default=True),
                    Option("--continue-on-error", "Keep going if a file cannot be read", "Problem files are listed in the processing log instead of stopping the run.", kind="bool", default=False),
                ),
                slow=True,
            ),
            Task(
                "context_map",
                "Check the map of stations and events",
                "Draws your stations and earthquakes on a map. Look at it before going further: it is the quickest way "
                "to catch swapped latitude/longitude or a missing network.",
                (Command(("visualize", "context", "station-event-context"), args=BASEMAP_ARGS),),
                reads=(STATIONS, EVENTS),
                creates=(_figure("station_event_context"),),
                options=(BOUNDS,),
                optional=True,
            ),
        ),
    ),
    Step(
        "qc",
        2,
        "Quality control",
        ":material/fact_check:",
        "Check every trace automatically and keep only the records good enough to compare.",
        "Not every recording is usable: some are too short, too noisy, or missing a synthetic partner. This step tests "
        "each trace against the thresholds in your config (qc → automatic) and records which ones pass and why the "
        "others failed. Later steps only use records that pass.",
        (
            Task(
                "qc_build",
                "Check every trace",
                "Measures record length, signal-to-noise ratio and timing for each observed and synthetic trace, and "
                "marks each one pass or fail with a reason.",
                (Command(("qc", "build"), args=("--verbose",), file_args=(("--event-stations", "preprocessed:event_station_path"),)),),
                reads=(PRE_RECORDS,),
                creates=(QC_TRACES, QC_INVENTORY, QC_OVERLAP),
                slow=True,
            ),
            Task(
                "qc_summaries",
                "Summarise what passed and what was dropped",
                "Counts how many records survive QC per station and event, and tallies the reasons for the ones that were dropped.",
                (Command(("qc", "summaries"), args=("--overwrite", "--verbose")),),
                reads=(QC_TRACES, QC_INVENTORY),
                creates=(
                    QC_RETENTION,
                    FileRef("Pass rate for each event–station pair", "output:table:qc_event_station_pair_retention"),
                    FileRef("Which records have observed and synthetic data", "output:table:qc_availability"),
                    FileRef("Records left after QC", "output:table:post_qc_records"),
                    FileRef("Reasons records were dropped", "output:table:qc_drop_causes"),
                ),
            ),
            Task(
                "qc_retention_figure",
                "Plot how much data passed",
                "A bar chart of the share of comparison pairs that passed QC, so you can see at a glance whether the thresholds are too strict.",
                (Command(("visualize", "qc", "retention-summary")),),
                reads=(QC_RETENTION,),
                creates=(_figure("retention_summary"),),
                optional=True,
            ),
            Task(
                "qc_station_event_figure",
                "Plot pass rates by station and event",
                "Shows which stations and which earthquakes lose the most records, to spot a bad station or a poorly recorded event.",
                (Command(("visualize", "qc", "event-station-retention")),),
                reads=(FileRef("Pass rate for each event–station pair", "output:table:qc_event_station_pair_retention"),),
                creates=(_figure("event_station_retention"),),
                optional=True,
            ),
            Task(
                "qc_manual_queue",
                "Make a list of traces to review by eye",
                "Exports the traces worth a manual look into a review queue. You can open it in the QC dashboard on the Dashboards page.",
                (Command(("qc", "manual-queue")),),
                reads=(QC_TRACES,),
                creates=(FileRef("Manual review queue", "output:table:manual_review_queue"),),
                options=(Option("--component", "Component", "Limit the queue to one component, or leave empty for all.", kind="choice", choices=("", "Z", "R", "T", "N", "E")),),
                optional=True,
            ),
        ),
    ),
    Step(
        "metrics",
        3,
        "Calculate metrics",
        ":material/functions:",
        "Measure how well each synthetic matches its recording: amplitudes, spectra, durations and timing.",
        "A **metric** is one number that describes a seismogram (peak acceleration, spectral acceleration at a period, "
        "duration…). This step computes each metric for the observed and the synthetic record and stores their "
        "difference, the **residual**. Which metrics, components, period bands and velocity models are used comes "
        "from the *metrics* section of your config.",
        (
            Task(
                "metric_inventories",
                "List the waveforms to measure",
                "Builds one list of observed traces and one of synthetic traces from the processed waveforms.",
                (Command(("metrics", "inventories"), args=("--overwrite",)),),
                reads=(PRE_TRACES,),
                creates=(
                    FileRef("Observed traces to measure", "output:table:observed_metric_inventory"),
                    FileRef("Synthetic traces to measure", "output:table:synthetic_metric_inventory"),
                ),
            ),
            Task(
                "metric_plan",
                "Plan the calculation",
                "Works out every measurement to make (each record × metric × component × period band × model), skips "
                "records that failed QC, and writes the plan. Nothing is calculated yet.",
                (Command(("metrics", "plan"), args=("--manifest",)),),
                reads=(
                    FileRef("Observed traces to measure", "output:table:observed_metric_inventory"),
                    FileRef("Synthetic traces to measure", "output:table:synthetic_metric_inventory"),
                    FileRef("QC inventory for records with both observed and synthetic data", "output:table:qc_inventory_overlap", optional=True),
                ),
                creates=(FileRef("Calculation plan", "output:table:metric_manifest"),),
                options=(
                    Option("--require-source-overlap", "Only plan records that have both observed and synthetic data", kind="bool", default=True),
                    Option(
                        "--batch-count",
                        "Number of batches",
                        "Leave at 1 to run everything on this computer. On a cluster, set it to the number of array tasks you want.",
                        kind="int",
                        default=1,
                    ),
                ),
            ),
            Task(
                "metric_estimate",
                "Estimate how long it will take",
                "Counts the planned measurements and estimates run time and memory, so you can decide whether to run here or on a cluster.",
                (Command(("metrics", "estimate")),),
                reads=(FileRef("Calculation plan", "output:table:metric_manifest"),),
                creates=(FileRef("Run-time estimate", "output:table:metric_task_estimate"),),
                optional=True,
            ),
            Task(
                "metric_cache",
                "Get the waveforms ready",
                "Makes compact copies of exactly the traces the plan needs, so the calculation does not re-read large waveform files.",
                (Command(("metrics", "cache-waveforms"), args=("--verbose",)),),
                reads=(FileRef("Calculation plan", "output:table:metric_manifest"),),
                creates=(FileRef("Calculation plan with ready-to-use waveforms", "output:table:metric_manifest_cached"),),
                slow=True,
            ),
            Task(
                "metric_run",
                "Calculate the metrics",
                "Runs the plan on this computer and merges the results into one table. This is the long part of the "
                "workflow. For a large dataset, use 'Write a cluster script' below instead and come back to this task "
                "afterwards with its Advanced options.",
                (Command(("metrics", "run-batch"), args=("--batch-index", "0")), Command(("metrics", "merge-batches"))),
                reads=(FileRef("Calculation plan with ready-to-use waveforms", "output:table:metric_manifest_cached"),),
                creates=(METRIC_ROWS,),
                slow=True,
            ),
            Task(
                "metric_slurm",
                "Write a cluster script instead (SLURM)",
                "For large datasets: writes a SLURM array script that runs each batch of the plan as its own cluster job, "
                "using the settings in the *compute → slurm* section of your config. Submit it with sbatch, then merge the results.",
                (Command(("metrics", "slurm")),),
                reads=(FileRef("Calculation plan with ready-to-use waveforms", "output:table:metric_manifest_cached"),),
                options=(Option("--submit", "Also submit it with sbatch now", "Only works when the workbench runs on the cluster login node.", kind="bool", default=False),),
                optional=True,
            ),
            Task(
                "metric_outputs",
                "Build the results tables",
                "Turns the raw results into the tables every map, figure and dashboard reads: one row per measurement "
                "with station and event details attached, plus compact summaries for the dashboards.",
                (Command(("metrics", "outputs"), args=("--format", "parquet")),),
                reads=(METRIC_ROWS, STATIONS, EVENTS),
                creates=(
                    METRICS_LONG,
                    FileRef("Metric table with station and event details", "output:table:metrics_enriched"),
                    FileRef("Dashboard data", "output:dashboard:metrics_dashboard"),
                    FileRef("Dashboard summaries", "output:dashboard:dashboard_summaries"),
                ),
                options=(
                    Option("--residual-column", "Residual to report", "The residual used everywhere downstream. The list shows the residuals your config calculates (metrics → transforms).", kind="choice", default="log2_residual", choices_from="residuals"),
                    Option("--score-column", "Goodness-of-fit score to report", "The score used everywhere downstream. The list shows the scores your config calculates (metrics → transforms).", kind="choice", default="anderson_2004_gof", choices_from="scores"),
                ),
            ),
            Task(
                "metric_distance_figure",
                "Plot residuals against distance",
                "A first look at the results: does the misfit grow or shrink with distance from the earthquake?",
                (Command(("plot", "metrics", "residuals-vs-distance"), args=("--y-col", "log2_residual", "--group-col", "metric", "--fit", "lowess", "--no-connect-points")),),
                reads=(METRICS_LONG,),
                creates=(_figure("residuals_vs_distance"),),
                optional=True,
            ),
        ),
    ),
    Step(
        "spatial",
        4,
        "Spatial statistics",
        ":material/scatter_plot:",
        "Find out where the model does well or badly: station bias, spatial correlation, clusters and patterns.",
        "Residuals at nearby stations are usually related. This step separates the part of the misfit that belongs to "
        "each **station** from the part that belongs to each **event**, measures how residuals correlate with "
        "distance, groups stations that behave alike, and extracts the dominant spatial patterns. Settings come from "
        "the *spatial* section of your config.",
        (
            Task(
                "spatial_summaries",
                "Run the spatial statistics",
                "Computes station bias, event-centred residuals, Moran's I (is the misfit spatially clustered?), "
                "correlation by distance, station clusters, PCA spatial modes and geology contrasts.",
                (Command(("spatial", "summaries"), args=("--verbose",)),),
                reads=(SPATIAL_METRICS, STATIONS),
                creates=(
                    STATION_BIAS,
                    FileRef("Residuals with each event's average removed", "output:table:event_centered_residuals"),
                    FileRef("Spatial clustering test (Moran's I)", "output:table:morans_i"),
                    FileRef("Residual correlation by station separation", "output:table:distance_bin_correlations"),
                    FileRef("Station clusters", "output:table:clusters"),
                    FileRef("PCA station scores", "output:table:pca_station_scores"),
                    FileRef("Geology contrasts", "output:table:geology_contrasts", optional=True),
                ),
                options=(
                    Option("--metric", "Metric", "Which metric to analyse. Leave empty to use the one(s) in your config, or type 'all'.", kind="choice", choices_from="metrics"),
                    Option("--no-resume", "Recalculate from scratch", "Ignore saved progress from an earlier run.", kind="bool", default=False),
                ),
                slow=True,
            ),
            Task(
                "spatial_derived",
                "Build the extra tables for overview figures",
                "Adds hold-out prediction tests, spatially contiguous clusters and pattern-similarity scores used by some of the figures in step 6.",
                (Command(("spatial", "derived-outputs"), args=("--verbose",)),),
                reads=(SPATIAL_METRICS, STATION_BIAS),
                creates=(
                    FileRef("Hold-out predictions", "output:table:block_holdout_predictions"),
                    FileRef("Spatially contiguous clusters", "output:table:redcap_clusters"),
                    FileRef("Pattern-similarity anomalies", "output:table:pattern_similarity_station_anomalies", optional=True),
                ),
                options=(Option("--metric", "Metric", "Leave empty to use your config.", kind="choice", choices_from="metrics"),),
                optional=True,
            ),
            Task(
                "station_bias_map",
                "Map the station bias",
                "Colours each station by its average residual. Coherent patches of one colour are where the velocity model is systematically off.",
                (Command(("map", "spatial", "station-bias"), args=("--value-col", "mean_centered", *BASEMAP_ARGS)),),
                reads=(STATION_BIAS,),
                creates=(_figure("station_residual_map"),),
                options=(BOUNDS,),
                optional=True,
            ),
        ),
    ),
    Step(
        "regions",
        5,
        "Regions and corridors",
        ":material/polyline:",
        "Compare results between regions you care about, such as inside and outside a basin.",
        "This step needs **region outlines**: a GeoJSON file of polygons (basins, mountain ranges, any area of "
        "interest). If you do not have one, draw it on the **Draw regions** page and point your config at it. "
        "The step summarises residuals by region and builds **corridors**, the bands across a region boundary used "
        "to study paths that cross it.",
        (
            Task(
                "geojson_summaries",
                "Summarise residuals by region",
                "Labels every station and event with the region it falls in and averages the residuals for each region.",
                (Command(("spatial", "geojson-summaries"), args=("--verbose",)),),
                reads=(REGIONS_IN, METRICS_LONG),
                creates=(FileRef("Residual summary for each region", "output:table:geojson_region_summaries"),),
            ),
            Task(
                "corridors",
                "Build the boundary corridors",
                "Lays out corridors along each region boundary (size and spacing come from spatial → corridors in your "
                "config) and lists the stations and events inside each one.",
                (Command(("spatial", "corridors"), args=("--verbose",)),),
                reads=(REGIONS_IN, STATIONS, EVENTS),
                creates=(CORRIDORS,),
            ),
            Task(
                "corridor_map",
                "Map the corridors",
                "Draws the corridors with their stations and events so you can check they sit where you intended.",
                (Command(("map", "spatial", "corridor"), args=BASEMAP_ARGS),),
                reads=(CORRIDORS,),
                creates=(_figure("corridor_map"),),
                options=(BOUNDS,),
                optional=True,
            ),
        ),
    ),
)

STEP_BY_KEY: dict[str, Step] = {step.key: step for step in STEPS}
TASK_BY_KEY: dict[str, Task] = {task.key: task for step in STEPS for task in step.tasks}

# --------------------------------------------------------------------------- figure gallery

FIGURE_FAMILIES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("Study area and data coverage", ("visualize", "context"), "Where your stations and earthquakes are, and how much data each has."),
    ("Quality control", ("visualize", "qc"), "What passed QC, what was dropped and why."),
    ("Waveforms", ("visualize", "waveforms"), "Observed and synthetic seismograms side by side."),
    ("Metric results", ("plot", "metrics"), "Residuals and scores against distance, depth, period, region and model."),
    ("Maps of results", ("map", "spatial"), "Station bias, residuals, clusters and patterns on a map."),
    ("Spatial statistics", ("plot", "spatial"), "Correlation with distance, clustering quality, PCA and azimuth plots."),
)

# Options shown first on the figure page, with plain-language labels.
FIGURE_MAIN_OPTIONS: dict[str, tuple[str, str]] = {
    "bounds": ("Map area", "Named map window from your config."),
    "metric": ("Metric", "The metrics found in the input table."),
    "model": ("Velocity model", "Leave empty for all models."),
    "passband": ("Period band", "Leave empty for all bands."),
    "components": ("Components", "For waveform figures: Z, R, T."),
    "value_col": ("Value to plot", "The numeric columns of the input table."),
    "title": ("Figure title", "Leave empty for the default title."),
}


# Which column of a figure's input table lists the values an option can take.
FIGURE_VALUE_COLUMNS: dict[str, tuple[str, ...]] = {
    "metric": ("metric",),
    "passband": ("passband", "band"),
    "bin_label": ("bin_label", "passband", "band"),
    "model": ("model",),
    "component": ("component",),
    "components": ("component",),
    "mode": ("mode",),
}
FIGURE_NUMERIC_COLUMN_OPTIONS = ("value_col", "score_col", "y_col")
FIGURE_ANY_COLUMN_OPTIONS = ("x_col", "group_col", "color_col", "indep", "colorby")
FIGURE_FIXED_CHOICES: dict[str, tuple[str, ...]] = {"fit": ("linear", "lowess")}
FIGURE_FREE_OPTIONS = ("title", "scale", "time_limit_s", "max_records", "max_traces", "sidecar_rows")


def figure_option_choices(dest: str, *, table: str | Path | None, cfg: Any, selected: Mapping[str, Any] | None = None) -> list[str] | None:
    """Return the values a figure option can take, read from real data.

    Parameters
    ----------
    dest
        Option name, such as ``"metric"`` or ``"value_col"``.
    table
        The figure's input table, or ``None`` when it does not exist yet.
    cfg
        Loaded project config, used for models, components and regions.
    selected
        Values already chosen for other options (``compare_to`` lists the
        categories of the chosen ``indep`` column).

    Returns
    -------
    list of str or None
        Choices to offer. An empty list means "nothing to choose from yet";
        ``None`` means the option is free-form (a title, a number).
    """

    from spatial_vtk.gui.files import column_values, table_profile

    if dest in FIGURE_FREE_OPTIONS:
        return None
    if dest in FIGURE_FIXED_CHOICES:
        return list(FIGURE_FIXED_CHOICES[dest])
    profile = table_profile(table)
    if dest in FIGURE_NUMERIC_COLUMN_OPTIONS:
        return list(profile.numeric)
    if dest in FIGURE_ANY_COLUMN_OPTIONS:
        return list(profile.columns)
    if dest == "mode":
        modes = [name[: -len("_score")] for name in profile.columns if name.endswith("_score")]
        if modes:
            return modes
    if dest in FIGURE_VALUE_COLUMNS:
        for column in FIGURE_VALUE_COLUMNS[dest]:
            if column in profile.columns:
                values = column_values(table, column)
                if values:
                    return values
        if dest == "model":
            return project_choices("models", cfg)
        if dest in ("component", "components"):
            return project_choices("components", cfg)
        return []
    if dest == "dep":
        metrics = column_values(table, "metric") if "metric" in profile.columns else []
        return [*metrics, *[name for name in profile.numeric if name not in metrics]]
    if dest in ("station_regions", "event_regions"):
        return region_names(cfg)
    if dest == "compare_to":
        column = str((selected or {}).get("indep") or "")
        if column and column in profile.columns:
            return column_values(table, column)
        return region_names(cfg)
    return None


def region_names(cfg: Any) -> list[str]:
    """Return the names of the regions in the project's GeoJSON file."""

    resolved = resolve_ref(REGIONS_IN, cfg)
    if not resolved.exists or resolved.path is None:
        return []
    try:
        import json

        features = json.loads(resolved.path.read_text(encoding="utf-8")).get("features") or []
        names = [str((feature.get("properties") or {}).get("name") or "").strip() for feature in features]
        return sorted({name for name in names if name})
    except Exception:
        return []


def accepted_figure_options(function_path: str) -> set[str] | None:
    """Return the keyword arguments a plotting function accepts.

    ``None`` means the function takes ``**kwargs`` (or cannot be inspected),
    so every option may apply.
    """

    import importlib
    import inspect

    try:
        module_name, _, attr = function_path.rpartition(".")
        signature = inspect.signature(getattr(importlib.import_module(module_name), attr))
    except Exception:
        return None
    if any(parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in signature.parameters.values()):
        return None
    return set(signature.parameters)


def command_option_choices(dest: str, cfg: Any) -> list[str] | None:
    """Return known choices for a workflow command option, or ``None``."""

    from spatial_vtk.config.metric_catalog import ALL_METRIC_GROUPS, ALL_METRICS

    metrics = (cfg.section("metrics") or {}) if cfg is not None else {}
    if dest == "metric_group":
        return ["all", *ALL_METRIC_GROUPS]
    if dest == "metric":
        return ["all", *ALL_METRICS]
    if dest in ("component", "components"):
        return list(dict.fromkeys([*project_choices("components", cfg), "Z", "R", "T", "N", "E"]))
    if dest == "model":
        return project_choices("models", cfg)
    if dest in ("passband", "band"):
        return [f"{_plain_number(band[0])}-{_plain_number(band[1])}" for band in (metrics.get("passbands") or []) if isinstance(band, (list, tuple)) and len(band) == 2]
    if dest == "transform":
        return [*RESIDUAL_TRANSFORMS, *SCORE_TRANSFORMS]
    if dest == "output_mode":
        return ["observed", "synthetic", "residual", "gof", "full"]
    if dest == "delay_method":
        return ["phasenet_cycle", "bounded", "legacy"]
    if dest in ("residual_column",):
        return project_choices("residuals", cfg)
    if dest in ("score_column",):
        return project_choices("scores", cfg)
    if dest == "selector":
        return ["all", *region_names(cfg)]
    return None


def _plain_number(value: Any) -> str:
    """Format a number without a trailing ``.0``."""

    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return str(int(number)) if number.is_integer() else str(number)


def figure_title(name: str) -> str:
    """Turn a figure command name into a readable title."""

    words = name.replace("-", " ").split()
    upper = {"qc": "QC", "pca": "PCA", "psa": "PSA", "vs30": "Vs30", "redcap": "REDCAP"}
    if not words:
        return name
    words[0] = words[0].capitalize()
    return " ".join(upper.get(word.lower(), word) for word in words)


# --------------------------------------------------------------------------- resolving files


def resolve_ref(ref: FileRef, cfg: Any) -> ResolvedFile:
    """Resolve one file reference against a loaded project config.

    Parameters
    ----------
    ref
        File reference from the catalog.
    cfg
        :class:`spatial_vtk.config.SpatialVTKConfig`.

    Returns
    -------
    ResolvedFile
        Full path (or waveform file pattern), and whether it exists.
    """

    kind, _, rest = ref.source.partition(":")
    path: Path | None = None
    display = ""
    is_pattern = False
    try:
        if kind == "config":
            path, display, is_pattern = _resolve_config_path(cfg, rest.split("|"))
        elif kind == "output":
            output_kind, _, key = rest.partition(":")
            from spatial_vtk.config.outputs import resolve_output_path

            path = Path(resolve_output_path(key, kind=output_kind, cfg=cfg, create_parent=False))
        elif kind == "preprocessed":
            from spatial_vtk.io import preprocessed_waveform_metadata_paths

            path = Path(getattr(preprocessed_waveform_metadata_paths(config=cfg), rest))
        elif kind == "spatial":
            path = _spatial_metrics_table(cfg)
    except Exception:
        path = None
    if path is None and not display:
        return ResolvedFile(ref.label, "Not set in your config", None, False, ref.optional, False, ref.note)
    exists = _pattern_exists(display) if is_pattern else bool(path is not None and path.exists())
    modified = None
    if path is not None and exists and not is_pattern:
        try:
            modified = path.stat().st_mtime
        except OSError:
            modified = None
    return ResolvedFile(ref.label, display or str(path), path, exists, ref.optional, is_pattern, ref.note, modified)


def _resolve_config_path(cfg: Any, dotted_keys: Sequence[str]) -> tuple[Path | None, str, bool]:
    """Resolve the first configured key; waveform templates stay as patterns."""

    for dotted in dotted_keys:
        section, _, name = dotted.partition(".")
        raw = (cfg.section(section) or {}).get(name)
        if raw in (None, ""):
            continue
        text = str(raw)
        if "{" in text.replace("{root_dir}", "").replace("{config_dir}", ""):
            prefix, _, tail = text.partition("{" + _first_placeholder(text) + "}")
            base = cfg.path_from_value(prefix) if prefix else Path(cfg.root_dir)
            pattern = str(base) + ("/" if prefix.endswith("/") and not str(base).endswith("/") else "") + "{" + _first_placeholder(text) + "}" + tail
            return None, pattern, True
        return Path(cfg.path(dotted)), "", False
    return None, "", False


def _first_placeholder(text: str) -> str:
    """Return the first ``{name}`` placeholder that is not a root folder."""

    import re

    for name in re.findall(r"\{([^{}]+)\}", text):
        if name not in {"root_dir", "config_dir"}:
            return name
    return ""


def _pattern_exists(pattern: str) -> bool:
    """Return whether the fixed folder at the start of a file pattern exists."""

    prefix = pattern.split("{", 1)[0]
    folder = Path(prefix) if prefix.endswith("/") else Path(prefix).parent
    return folder.is_dir()


def _spatial_metrics_table(cfg: Any) -> Path:
    """Return the metric table the spatial step reads for this config."""

    from spatial_vtk.config.outputs import resolve_output_path

    value = (cfg.section("spatial") or {}).get("metrics_table")
    if value:
        text = str(value)
        resolved = cfg.path(text) if text.startswith(("paths.", "outputs.")) else cfg.path_from_value(text)
        if resolved is not None:
            return Path(resolved)
    return Path(resolve_output_path("metrics_long", kind="table", cfg=cfg, create_parent=False))


def resolve_files(refs: Iterable[FileRef], cfg: Any) -> list[ResolvedFile]:
    """Resolve several file references."""

    return [resolve_ref(ref, cfg) for ref in refs]


# --------------------------------------------------------------------------- status


def task_status(task: Task, cfg: Any, latest_job: Any | None = None) -> TaskStatus:
    """Work out whether a task is running, done, failed, ready or blocked.

    Parameters
    ----------
    task
        Catalog task.
    cfg
        Loaded project config.
    latest_job
        Newest :class:`spatial_vtk.gui.jobs.Job` started by this task, if any.

    Returns
    -------
    TaskStatus
        State plus a one-sentence explanation.
    """

    job_state = getattr(latest_job, "status", None)
    creates = [item for item in resolve_files(task.creates, cfg) if not item.optional]
    reads = [item for item in resolve_files(task.reads, cfg) if not item.optional]
    if job_state == "running":
        # A run can cover several tasks; the ones already finished have fresh outputs.
        if len(str(getattr(latest_job, "task", "")).split(",")) > 1 and _outputs_newer_than_job(creates, latest_job):
            return TaskStatus("done", "Done.")
        return TaskStatus("running", "Running now, or waiting its turn in the current run.")
    missing = tuple(item.label for item in reads if not item.exists)
    outputs_exist = bool(creates) and all(item.exists for item in creates)
    if not creates:
        outputs_exist = job_state == "succeeded"
    if job_state in ("failed", "cancelled", "lost") and not _outputs_newer_than_job(creates, latest_job):
        if job_state == "failed":
            return TaskStatus("failed", "The last run stopped with an error. Open the log below to see why.")
        if not outputs_exist:
            return TaskStatus("blocked" if missing else "ready", "The last run was stopped before it finished.", missing)
    if outputs_exist:
        newest_input = max((item.modified or 0.0 for item in reads), default=0.0)
        oldest_output = min((item.modified or 0.0 for item in creates), default=0.0)
        if creates and newest_input > oldest_output + 1.0:
            return TaskStatus("done", "Done, but an input has changed since. Run it again to bring the results up to date.")
        return TaskStatus("done", "Done.")
    if missing:
        return TaskStatus("blocked", "Waiting for: " + ", ".join(missing) + ".", missing)
    return TaskStatus("ready", "Ready to run.")


def _outputs_newer_than_job(creates: Sequence[ResolvedFile], job: Any) -> bool:
    """Return whether every output was written after the job started.

    A job can run several tasks in a row. When a later task fails, the tasks
    before it still wrote their outputs during the job, so they count as done.
    """

    from datetime import datetime

    started = getattr(job, "created_at", None)
    if not started or not creates or not all(item.exists and item.modified for item in creates):
        return False
    try:
        started_ts = datetime.fromisoformat(started).timestamp()
    except ValueError:
        return False
    return all((item.modified or 0.0) >= started_ts - 1.0 for item in creates)


def step_progress(step: Step, cfg: Any, latest_jobs: Mapping[str, Any] | None = None) -> tuple[int, int]:
    """Return ``(done, total)`` over the required tasks of a step."""

    latest_jobs = latest_jobs or {}
    required = [task for task in step.tasks if not task.optional]
    done = sum(task_status(task, cfg, latest_jobs.get(task.key)).state == "done" for task in required)
    return done, len(required)


def next_task(cfg: Any, latest_jobs: Mapping[str, Any] | None = None) -> tuple[Step, Task] | None:
    """Return the first required task that is not done yet, if any."""

    latest_jobs = latest_jobs or {}
    for step in STEPS:
        for task in step.tasks:
            if not task.optional and task_status(task, cfg, latest_jobs.get(task.key)).state != "done":
                return step, task
    return None


# --------------------------------------------------------------------------- commands


def option_choices(option: Option, cfg: Any) -> list[str]:
    """Return the choices for an option, from the catalog or the project."""

    if option.choices:
        return list(option.choices)
    return project_choices(option.choices_from, cfg)


def project_choices(name: str, cfg: Any) -> list[str]:
    """Return project-specific choices: map areas, metrics, models, components."""

    try:
        if name == "bounds":
            return [str(item) for item in map_areas(cfg)]
        metrics = cfg.section("metrics") or {}
        if name == "models":
            return [str(item) for item in (metrics.get("models") or [])]
        if name == "components":
            return [str(item) for item in (metrics.get("components") or ["Z", "R", "T"])]
        if name in ("residuals", "scores"):
            known = RESIDUAL_TRANSFORMS if name == "residuals" else SCORE_TRANSFORMS
            transforms = metrics.get("transforms") or []
            transforms = [transforms] if isinstance(transforms, str) else [str(item) for item in transforms]
            configured = [item for item in transforms if item in known]
            return configured or list(known)
        if name == "metrics":
            from spatial_vtk.gui.files import column_values

            computed = column_values(_spatial_metrics_table(cfg), "metric")
            if computed:
                return ["all", *computed]
            chosen = metrics.get("metrics") or (cfg.section("spatial") or {}).get("metric") or []
            chosen = [chosen] if isinstance(chosen, str) else list(chosen)
            return list(dict.fromkeys([*map(str, chosen), *COMMON_METRICS]))
    except Exception:
        pass
    if name == "metrics":
        return list(COMMON_METRICS)
    if name == "residuals":
        return list(RESIDUAL_TRANSFORMS)
    if name == "scores":
        return list(SCORE_TRANSFORMS)
    return []


def map_areas(cfg: Any) -> dict[str, tuple[float, ...]]:
    """Return the named map windows of a project as ``name -> bounds``."""

    presets = getattr(cfg, "bounds_presets", None)
    presets = presets() if callable(presets) else presets
    return {str(name): tuple(box) for name, box in dict(presets or {}).items()}


def default_option_values(task: Task, cfg: Any) -> dict[str, Any]:
    """Return starting values for a task's options."""

    values: dict[str, Any] = {}
    for option in task.options:
        value = option.default
        if option.kind == "choice" and option.choices_from in REQUIRED_CHOICES:
            choices = option_choices(option, cfg)
            if choices and (value is None or str(value) not in choices):
                value = choices[0]
        values[option.key] = value
    return values


def build_task_commands(
    task: Task,
    *,
    config_path: str | Path,
    run_scenario: str | None,
    cfg: Any,
    values: Mapping[str, Any] | None = None,
    extra_args: Sequence[str] = (),
) -> list[list[str]]:
    """Build the ``svtk`` argument lists that run one task.

    Parameters
    ----------
    task
        Catalog task.
    config_path, run_scenario
        Project config and optional scenario, added to every command.
    cfg
        Loaded config, used to resolve file arguments.
    values
        Option values keyed by :attr:`Option.key`; missing keys use defaults.
    extra_args
        Extra arguments for the first command (from "Advanced").

    Returns
    -------
    list of list of str
        One argument list per command, without the ``svtk`` program name.
    """

    chosen = {**default_option_values(task, cfg), **dict(values or {})}
    commands: list[list[str]] = []
    for index, command in enumerate(task.commands):
        argv = [*command.path, *command.args]
        for flag, source in command.file_args:
            resolved = resolve_ref(FileRef("", source), cfg)
            if resolved.path is not None and resolved.exists:
                argv.extend([flag, str(resolved.path)])
        for option in task.options:
            if option.command == index:
                argv.extend(option_args(option, chosen.get(option.key)))
        if index == 0:
            argv.extend(str(item) for item in extra_args)
        argv.extend(project_args(config_path, run_scenario))
        commands.append(argv)
    return commands


def option_args(option: Option, value: Any) -> list[str]:
    """Return the command-line arguments for one option value."""

    if option.kind == "bool":
        return [option.flag] if value else []
    if value is None or (isinstance(value, str) and not value.strip()):
        return []
    if option.kind == "multi":
        items = [str(item) for item in (value if isinstance(value, (list, tuple)) else [value]) if str(item).strip()]
        return [part for item in items for part in (option.flag, item)]
    return [option.flag, str(value).strip()]


def project_args(config_path: str | Path, run_scenario: str | None) -> list[str]:
    """Return the ``--config`` / ``--run-scenario`` arguments for a project."""

    args = ["--config", str(config_path)]
    if run_scenario:
        args.extend(["--run-scenario", str(run_scenario)])
    return args


__all__ = [
    "BASEMAP_ARGS",
    "BASEMAP_SOURCE",
    "Command",
    "accepted_figure_options",
    "command_option_choices",
    "figure_option_choices",
    "region_names",
    "FIGURE_FAMILIES",
    "FIGURE_MAIN_OPTIONS",
    "FileRef",
    "Option",
    "ResolvedFile",
    "STEPS",
    "STEP_BY_KEY",
    "Step",
    "TASK_BY_KEY",
    "Task",
    "TaskStatus",
    "build_task_commands",
    "default_option_values",
    "figure_title",
    "map_areas",
    "next_task",
    "option_args",
    "option_choices",
    "project_args",
    "project_choices",
    "resolve_files",
    "resolve_ref",
    "step_progress",
    "task_status",
]
