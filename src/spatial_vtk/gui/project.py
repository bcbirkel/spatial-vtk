"""Project setup for the workbench: describing inputs and writing a config.

A Spatial-VTK project is one YAML config file that says where the input data
is and where results go. The workbench's setup page asks for each input in
plain language, checks the chosen file, and writes that config, so every
later step can find its files without being told again.

Nothing here imports Streamlit.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from spatial_vtk.gui.files import CONFIG_SUFFIXES, GEOJSON_SUFFIXES, TABLE_SUFFIXES, missing_column_groups, table_columns


@dataclass(frozen=True)
class InputSpec:
    """One input a project needs, described for a person.

    Parameters
    ----------
    key
        Name under ``paths:`` in the config.
    label
        Plain-language name.
    explain
        What the file is and what it must contain.
    kind
        ``"table"``, ``"geojson"`` or ``"waveforms"``.
    required
        Whether a project cannot run without it.
    columns
        For tables: groups of accepted column names; each group is one
        required column.
    example
        Example value shown as a hint.
    """

    key: str
    label: str
    explain: str
    kind: str = "table"
    required: bool = True
    columns: tuple[tuple[str, ...], ...] = ()
    example: str = ""


PROJECT_INPUTS: tuple[InputSpec, ...] = (
    InputSpec(
        "station_metadata",
        "Station list",
        "A CSV or parquet table with one row per seismic station. It needs the station code and its latitude and longitude; a network code is recommended.",
        columns=(("station", "sta", "station_code", "code"), ("lat", "latitude", "station_lat", "station_latitude"), ("lon", "longitude", "station_lon", "station_longitude", "lng")),
        example="/data/myproject/metadata/stations.csv",
    ),
    InputSpec(
        "event_metadata",
        "Event list",
        "A CSV or parquet table with one row per earthquake. It needs an event ID and the event's latitude and longitude; origin time, depth and magnitude are recommended.",
        columns=(("event_id", "eventid", "evid", "id"), ("event_lat", "lat", "latitude", "event_latitude"), ("event_lon", "lon", "longitude", "event_longitude")),
        example="/data/myproject/metadata/events.csv",
    ),
    InputSpec(
        "event_station_table",
        "Event–station record list",
        "Optional. A table with one row per event–station pair you want to compare (an event ID and a station code on each row). Leave it empty to compare every station with every event.",
        required=False,
        columns=(("event_id", "eventid", "evid"), ("station", "sta", "station_code")),
        example="/data/myproject/metadata/event_station_records.csv",
    ),
    InputSpec(
        "observed_template",
        "Observed waveforms",
        "Where the recorded seismograms are. Give the file naming pattern, using {event_id} and {station} where the event ID and station code appear in the path. "
        "Pick any one waveform file with Browse and the workbench will suggest the pattern.",
        kind="waveforms",
        example="/data/myproject/observed/{event_id}/{station}.mseed",
    ),
    InputSpec(
        "synthetic_template",
        "Synthetic waveforms",
        "Where the simulated seismograms are, as a file naming pattern. Use {model} for the velocity-model name, plus {event_id} and {station}.",
        kind="waveforms",
        example="/data/myproject/synthetics/{model}/{event_id}/{station}.mseed",
    ),
    InputSpec(
        "region_geojson",
        "Region outlines",
        "Optional. A GeoJSON file of polygons (basins, ranges, areas of interest) used in step 5. You can draw one later on the Draw regions page.",
        kind="geojson",
        required=False,
        example="/data/myproject/metadata/regions.geojson",
    ),
)

INPUT_BY_KEY: dict[str, InputSpec] = {spec.key: spec for spec in PROJECT_INPUTS}

METRIC_GROUPS: dict[str, str] = {
    "amplitude": "Peak amplitudes (PGA, PGV, PGD)",
    "spectral": "Spectra (PSA, FAS)",
    "duration": "Shaking duration",
    "intensity": "Intensity (Arias, CAV)",
    "delay": "Travel-time delay",
    "cross_correlation": "Waveform similarity (cross-correlation)",
}

CONFIG_TEMPLATE = """# Spatial-VTK project config, written by the workbench (svtk gui).
# Edit it in the workbench (Project setup -> Edit config) or in any text editor.
# Relative paths are resolved from project.root_dir.

project:
  name: {name}
  root_dir: {root_dir}

# Where your input data is.
paths:
{paths}
# Where results are written.
outputs:
  root: {output_root}
  tables: {output_root}/tables
  preprocessed_waveforms: {output_root}/preprocessed_waveforms
  figures: {output_root}/figures
  dashboards: {output_root}/dashboards

# Named map windows: lon_min, lon_max, lat_min, lat_max.
bounds:
  presets:
    study_area:
      lon_min: {lon_min}
      lon_max: {lon_max}
      lat_min: {lat_min}
      lat_max: {lat_max}

# What to measure. Groups: amplitude, spectral, duration, intensity, delay,
# cross_correlation. Passbands are period bands in seconds.
metrics:
  groups: {groups}
  transforms: [log2_residual, anderson_2004_gof]
  output_mode: full
  require_source_overlap: true
  source_overlap_scope: event_station
  components: {components}
  passbands:
{passbands}
  models: {models}
  spectral:
    periods_s: [1.0, 2.0, 3.0, 5.0]

# Highest frequency (Hz) your synthetics are valid for.
synthetics:
  max_frequency_hz: {max_frequency_hz}

# Filtering applied to observed and synthetic waveforms in step 1.
# Leave values empty when your waveforms are already filtered.
waveforms:
  preprocessing:
    lowpass_hz: {lowpass_hz}
    highpass_hz:
    bandpass_low_hz:
    bandpass_high_hz:
    resample_hz:
    filter_order: 4

# Automatic quality-control thresholds used in step 2.
qc:
  automatic:
    min_record_length_s: 60.0
    min_end_after_origin_s: 60.0
    snr_threshold: 3.0

# Settings for step 4.
spatial:
  field_mode: log2_residual
  value_column: log2_residual

# Cluster settings used when a task writes a SLURM script.
compute:
  slurm:
    python_command: python
    partition:
    account:
    walltime: "12:00:00"
    memory: 16G
    cpus_per_task: 1
    max_concurrent: 10
    log_dir: {output_root}/logs
"""


def check_input(spec: InputSpec, value: str | Path | None) -> tuple[str, str]:
    """Check one chosen input and say what was found.

    Parameters
    ----------
    spec
        Input description.
    value
        Path or waveform file pattern the person chose.

    Returns
    -------
    tuple
        ``(level, message)`` where ``level`` is ``"ok"``, ``"warning"``,
        ``"error"`` or ``"empty"``.
    """

    text = str(value or "").strip()
    if not text:
        if spec.required:
            return "empty", "Not chosen yet."
        return "empty", "Not set (optional)."
    if spec.kind == "waveforms":
        prefix = text.split("{", 1)[0]
        folder = Path(prefix).expanduser() if prefix.endswith("/") or "{" not in text else Path(prefix).expanduser().parent
        if "{" not in text:
            target = Path(text).expanduser()
            if target.is_dir():
                return "warning", "This is a folder. That works if files are named <event_id>/<station>, but a pattern with {event_id} and {station} is clearer."
            return "error", "Use a file pattern with {event_id} and {station}, not a single file."
        if not folder.is_dir():
            return "error", f"The folder at the start of the pattern does not exist: {folder}"
        missing = [name for name in ("{event_id}",) if name not in text]
        if missing:
            return "warning", "The pattern has no {event_id}, so every event would read the same file."
        return "ok", f"Pattern starts in an existing folder: {folder}"
    path = Path(text).expanduser()
    if not path.is_file():
        return "error", f"File not found: {path}"
    if spec.kind == "geojson":
        return "ok", "File found."
    try:
        columns = table_columns(path)
    except Exception as exc:
        return "error", f"Could not read this table: {exc}"
    missing = missing_column_groups(columns, spec.columns)
    if missing:
        return "warning", "This table is missing: " + "; ".join(missing) + f". Columns found: {', '.join(columns[:12])}" + ("…" if len(columns) > 12 else "")
    return "ok", f"Looks right: {len(columns)} columns, including {', '.join(columns[:6])}" + ("…" if len(columns) > 6 else "")


def suggest_waveform_pattern(example_file: str | Path, *, event_ids: Sequence[str] = (), stations: Sequence[str] = (), models: Sequence[str] = ()) -> str:
    """Turn one example waveform file into a ``{event_id}``/``{station}`` pattern.

    Path parts that equal a known event ID, station code or model name are
    replaced by the matching placeholder. Without known names, the last folder
    becomes ``{event_id}`` and the file stem becomes ``{station}``.

    Parameters
    ----------
    example_file
        Any one waveform file.
    event_ids, stations, models
        Known names, usually read from the station and event lists.

    Returns
    -------
    str
        Suggested pattern; check it before use.
    """

    path = Path(example_file).expanduser()
    parts = list(path.parts)
    event_set = {str(item) for item in event_ids}
    station_set = {str(item) for item in stations}
    model_set = {str(item) for item in models}
    replaced = {"event": False, "station": False}
    stem, suffix = path.stem, path.suffix
    for index in range(len(parts) - 1):
        if parts[index] in event_set and not replaced["event"]:
            parts[index] = "{event_id}"
            replaced["event"] = True
        elif parts[index] in model_set:
            parts[index] = "{model}"
    name = stem
    for token, placeholder, seen in ((event_set, "{event_id}", "event"), (station_set, "{station}", "station")):
        for candidate in sorted(token, key=len, reverse=True):
            if candidate and candidate in name and not replaced[seen]:
                name = name.replace(candidate, placeholder, 1)
                replaced[seen] = True
                break
    if not replaced["station"] and "{" not in name:
        name = "{station}"
        replaced["station"] = True
    if not replaced["event"] and len(parts) >= 2 and "{event_id}" not in name:
        parts[-2] = "{event_id}"
    parts[-1] = name + suffix
    return str(Path(*parts))


def read_column_values(path: str | Path, names: Sequence[str], *, limit: int = 5000) -> list[str]:
    """Return the distinct values of the first matching column of a table."""

    import pandas as pd

    try:
        file_path = Path(path).expanduser()
        columns = table_columns(file_path)
        lookup = {name.lower(): name for name in columns}
        column = next((lookup[name.lower()] for name in names if name.lower() in lookup), None)
        if column is None:
            return []
        frame = pd.read_parquet(file_path, columns=[column]) if file_path.suffix.lower() in {".parquet", ".pq"} else pd.read_csv(file_path, usecols=[column], nrows=limit, dtype=str)
        return [str(item) for item in frame[column].dropna().astype(str).unique()[:limit]]
    except Exception:
        return []


def suggest_bounds(station_table: str | Path | None, *, pad_deg: float = 0.25) -> tuple[float, float, float, float] | None:
    """Suggest a map window (lon_min, lon_max, lat_min, lat_max) from stations."""

    import pandas as pd

    if not station_table:
        return None
    try:
        path = Path(station_table).expanduser()
        frame = pd.read_parquet(path) if path.suffix.lower() in {".parquet", ".pq"} else pd.read_csv(path)
        lookup = {name.lower(): name for name in frame.columns}
        lat = next((lookup[name] for name in ("lat", "latitude", "station_lat", "station_latitude") if name in lookup), None)
        lon = next((lookup[name] for name in ("lon", "longitude", "station_lon", "station_longitude", "lng") if name in lookup), None)
        if lat is None or lon is None:
            return None
        lats = pd.to_numeric(frame[lat], errors="coerce").dropna()
        lons = pd.to_numeric(frame[lon], errors="coerce").dropna()
        if lats.empty or lons.empty:
            return None
        return (round(float(lons.min()) - pad_deg, 2), round(float(lons.max()) + pad_deg, 2), round(float(lats.min()) - pad_deg, 2), round(float(lats.max()) + pad_deg, 2))
    except Exception:
        return None


def render_config(
    *,
    name: str,
    root_dir: str | Path,
    inputs: Mapping[str, str],
    output_root: str = "outputs",
    bounds: Sequence[float] = (-180.0, 180.0, -90.0, 90.0),
    models: Sequence[str] = ("my_model",),
    groups: Sequence[str] = ("amplitude", "spectral"),
    components: Sequence[str] = ("Z", "R", "T"),
    passbands: Sequence[Sequence[float]] = ((1, 2), (2, 3), (3, 5)),
    max_frequency_hz: float = 1.0,
    lowpass_hz: float | None = None,
) -> str:
    """Return the YAML text of a new project config.

    Parameters
    ----------
    name
        Project name.
    root_dir
        Project folder; relative paths and the output folder live under it.
    inputs
        Values keyed by :attr:`InputSpec.key`. Empty values are left out.
    output_root
        Output folder, relative to ``root_dir`` or absolute.
    bounds
        Map window as ``lon_min, lon_max, lat_min, lat_max``.
    models, groups, components, passbands
        Metric settings.
    max_frequency_hz
        Highest valid synthetic frequency.
    lowpass_hz
        Optional low-pass filter applied in step 1.

    Returns
    -------
    str
        Config text that :class:`spatial_vtk.config.SpatialVTKConfig` loads.
    """

    path_lines = "".join(f"  {key}: {_yaml_scalar(str(value).strip())}\n" for key, value in inputs.items() if str(value or "").strip())
    if not path_lines:
        path_lines = "  {}\n"
    lon_min, lon_max, lat_min, lat_max = (float(item) for item in bounds)
    return CONFIG_TEMPLATE.format(
        name=_yaml_scalar(name or "spatial_vtk_project"),
        root_dir=_yaml_scalar(str(root_dir)),
        paths=path_lines,
        output_root=_yaml_scalar(output_root),
        lon_min=lon_min,
        lon_max=lon_max,
        lat_min=lat_min,
        lat_max=lat_max,
        groups=_yaml_list(groups),
        components=_yaml_list(components),
        passbands="".join(f"    - [{_number(low)}, {_number(high)}]\n" for low, high in passbands).rstrip("\n"),
        models=_yaml_list(models),
        max_frequency_hz=_number(max_frequency_hz),
        lowpass_hz="" if lowpass_hz in (None, "") else _number(lowpass_hz),
    )


def write_config(path: str | Path, text: str, *, overwrite: bool = False) -> Path:
    """Validate config text by loading it, then save it.

    Raises
    ------
    FileExistsError
        If the file exists and ``overwrite`` is false.
    ValueError
        If Spatial-VTK cannot load the text as a config.
    """

    import tempfile

    from spatial_vtk.config import SpatialVTKConfig

    target = Path(path).expanduser()
    if target.suffix.lower() not in CONFIG_SUFFIXES:
        target = target.with_suffix(".yaml")
    if target.exists() and not overwrite:
        raise FileExistsError(f"{target} already exists.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", dir=target.parent, delete=False, encoding="utf-8") as handle:
        handle.write(text)
        temp = Path(handle.name)
    try:
        SpatialVTKConfig.from_file(temp)
    except Exception as exc:
        temp.unlink(missing_ok=True)
        raise ValueError(f"This is not a valid Spatial-VTK config: {exc}") from exc
    temp.replace(target)
    return target


def load_project(config_path: str | Path, run_scenario: str | None = None) -> Any:
    """Load a project config, applying an optional run scenario."""

    from spatial_vtk.config import SpatialVTKConfig

    return SpatialVTKConfig.from_file(Path(config_path).expanduser(), run_scenario=run_scenario or None)


def scenario_names(config_path: str | Path) -> list[str]:
    """Return the run scenarios defined in a config file."""

    try:
        names = load_project(config_path).run_scenario_names
        return [str(name) for name in (names() if callable(names) else names)]
    except Exception:
        return []


def bundled_example_config() -> Path | None:
    """Return the tutorial config when running from a source checkout."""

    candidate = Path(__file__).resolve().parents[3] / "data" / "examples" / "configuration" / "example_spatial_vtk_config.yaml"
    return candidate if candidate.is_file() else None


def suffixes_for(spec: InputSpec) -> tuple[str, ...] | None:
    """Return the file extensions to show when browsing for an input."""

    if spec.kind == "table":
        return TABLE_SUFFIXES
    if spec.kind == "geojson":
        return GEOJSON_SUFFIXES
    return None


def _yaml_scalar(value: str) -> str:
    """Quote a string for YAML when it needs it."""

    import json

    text = str(value)
    plain = text and all(char.isalnum() or char in "-_./" for char in text) and not text[0] in "-." or text == "."
    return text if plain else json.dumps(text)


def _yaml_list(values: Sequence[Any]) -> str:
    """Format a short list as inline YAML."""

    return "[" + ", ".join(_yaml_scalar(str(item)) for item in values) + "]"


def _number(value: Any) -> str:
    """Format a number without a trailing ``.0`` when it is whole."""

    number = float(value)
    return str(int(number)) if number.is_integer() else str(number)


__all__ = [
    "INPUT_BY_KEY",
    "InputSpec",
    "METRIC_GROUPS",
    "PROJECT_INPUTS",
    "bundled_example_config",
    "check_input",
    "load_project",
    "read_column_values",
    "render_config",
    "scenario_names",
    "suffixes_for",
    "suggest_bounds",
    "suggest_waveform_pattern",
    "write_config",
]
