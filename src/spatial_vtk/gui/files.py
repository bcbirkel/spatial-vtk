"""File-system helpers for the workbench: browsing folders and peeking at tables.

The workbench always shows full paths. These helpers list one folder at a
time, so browsing stays fast even next to a large waveform archive, and they
read only the header of a table to check its columns.

Nothing here imports Streamlit.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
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
