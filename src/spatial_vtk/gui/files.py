"""File-system helpers for the workbench: browsing folders and peeking at tables.

The workbench always shows full paths. These helpers list one folder at a
time, so browsing stays fast even next to a large waveform archive, and they
read only the header of a table to check its columns.

Nothing here imports Streamlit.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Sequence

TABLE_SUFFIXES = (".csv", ".parquet", ".pq")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".svg")
CONFIG_SUFFIXES = (".yaml", ".yml")
GEOJSON_SUFFIXES = (".geojson", ".json")


@dataclass(frozen=True)
class Entry:
    """One file or folder in a directory listing."""

    name: str
    path: Path
    is_dir: bool
    size: int = 0
    modified: float = 0.0

    @property
    def detail(self) -> str:
        """Return size and modification date as short text."""

        if self.is_dir:
            return "folder"
        return f"{format_size(self.size)} · {format_time(self.modified)}"


def list_directory(folder: str | Path, *, suffixes: Sequence[str] | None = None, limit: int = 500) -> tuple[list[Entry], list[Entry], bool]:
    """List the sub-folders and matching files of one folder.

    Parameters
    ----------
    folder
        Folder to list.
    suffixes
        Keep only files with these extensions (lower-case, with the dot).
        ``None`` keeps every file.
    limit
        Maximum number of files returned.

    Returns
    -------
    tuple
        ``(folders, files, truncated)``. Hidden entries are skipped; both
        lists are sorted by name.
    """

    root = Path(folder).expanduser()
    wanted = {item.lower() for item in suffixes} if suffixes else None
    folders: list[Entry] = []
    files: list[Entry] = []
    truncated = False
    try:
        children = sorted(root.iterdir(), key=lambda item: item.name.lower())
    except OSError:
        return [], [], False
    for child in children:
        if child.name.startswith(".") or child.name == "__pycache__":
            continue
        try:
            if child.is_dir():
                folders.append(Entry(child.name, child, True))
            elif wanted is None or child.suffix.lower() in wanted:
                if len(files) >= limit:
                    truncated = True
                    continue
                stat = child.stat()
                files.append(Entry(child.name, child, False, stat.st_size, stat.st_mtime))
        except OSError:
            continue
    return folders, files, truncated


def start_folder(*candidates: str | Path | None) -> Path:
    """Return the first candidate that is (or sits in) an existing folder."""

    for candidate in candidates:
        if not candidate:
            continue
        path = Path(str(candidate).split("{", 1)[0]).expanduser()
        for option in (path, *path.parents):
            if option.is_dir():
                return option.resolve()
    return Path.home()


def format_size(size: int) -> str:
    """Format a byte count for people."""

    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def format_time(timestamp: float | None) -> str:
    """Format a modification time for people."""

    if not timestamp:
        return ""
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")


def table_columns(path: str | Path) -> list[str]:
    """Return the column names of a CSV or parquet table without loading it."""

    file_path = Path(path)
    if file_path.suffix.lower() in {".parquet", ".pq"}:
        import pyarrow.parquet as pq

        return [str(name) for name in pq.read_schema(file_path).names]
    import pandas as pd

    return [str(name) for name in pd.read_csv(file_path, nrows=0).columns]


@dataclass(frozen=True)
class TableProfile:
    """Column names of a table, and which of them hold numbers."""

    columns: tuple[str, ...] = ()
    numeric: tuple[str, ...] = ()


def table_profile(path: str | Path | None) -> TableProfile:
    """Return the columns of a table, or an empty profile if it cannot be read.

    Results are cached per file version, so pages can ask on every redraw.
    """

    if not path:
        return TableProfile()
    file_path = Path(path)
    try:
        return _table_profile(str(file_path), file_path.stat().st_mtime)
    except Exception:
        return TableProfile()


@lru_cache(maxsize=128)
def _table_profile(path_text: str, _mtime: float) -> TableProfile:
    """Read column names and numeric columns from a table header."""

    file_path = Path(path_text)
    if file_path.suffix.lower() in {".parquet", ".pq"}:
        import pyarrow as pa
        import pyarrow.parquet as pq

        schema = pq.read_schema(file_path)
        numeric = tuple(str(item.name) for item in schema if pa.types.is_integer(item.type) or pa.types.is_floating(item.type) or pa.types.is_decimal(item.type))
        return TableProfile(tuple(str(name) for name in schema.names), numeric)
    import pandas as pd

    sample = pd.read_csv(file_path, nrows=500)
    numeric = tuple(str(name) for name in sample.columns if pd.api.types.is_numeric_dtype(sample[name]) and not pd.api.types.is_bool_dtype(sample[name]))
    return TableProfile(tuple(str(name) for name in sample.columns), numeric)


def column_values(path: str | Path | None, column: str, *, limit: int = 300) -> list[str]:
    """Return the distinct values of one table column, sorted.

    Parameters
    ----------
    path
        CSV or parquet table.
    column
        Column to read. Only this column is loaded.
    limit
        Columns with more distinct values than this are treated as not
        being a list of categories, and ``[]`` is returned.

    Returns
    -------
    list of str
        Distinct non-empty values; ``[]`` when the table or column is missing.
    """

    if not path or not column:
        return []
    file_path = Path(path)
    try:
        return list(_column_values(str(file_path), file_path.stat().st_mtime, str(column), int(limit)))
    except Exception:
        return []


@lru_cache(maxsize=512)
def _column_values(path_text: str, _mtime: float, column: str, limit: int) -> tuple[str, ...]:
    """Read the distinct values of one column."""

    import pandas as pd

    file_path = Path(path_text)
    if file_path.suffix.lower() in {".parquet", ".pq"}:
        import pyarrow.compute as pc
        import pyarrow.parquet as pq

        values = pc.unique(pq.read_table(file_path, columns=[column]).column(column)).to_pylist()
    else:
        values = pd.read_csv(file_path, usecols=[column], dtype=str)[column].dropna().unique().tolist()
    clean = sorted({str(item).strip() for item in values if item is not None and str(item).strip() and str(item).strip().lower() != "nan"})
    return tuple(clean) if len(clean) <= limit else ()


def missing_column_groups(columns: Iterable[str], groups: Sequence[Sequence[str]]) -> list[str]:
    """Check a table header against required columns.

    Parameters
    ----------
    columns
        Column names found in the table.
    groups
        Each group lists accepted spellings of one required column; a group
        is satisfied when any of its names is present (case-insensitive).

    Returns
    -------
    list of str
        One readable entry (``"latitude (lat, station_lat, …)"``) per
        unsatisfied group.
    """

    present = {str(name).strip().lower() for name in columns}
    missing = []
    for group in groups:
        if not any(str(name).lower() in present for name in group):
            missing.append(f"{group[0]} (accepted names: {', '.join(group)})")
    return missing


__all__ = [
    "CONFIG_SUFFIXES",
    "Entry",
    "TableProfile",
    "column_values",
    "table_profile",
    "GEOJSON_SUFFIXES",
    "IMAGE_SUFFIXES",
    "TABLE_SUFFIXES",
    "format_size",
    "format_time",
    "list_directory",
    "missing_column_groups",
    "start_folder",
    "table_columns",
]
