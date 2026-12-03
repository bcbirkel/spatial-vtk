"""Resolve site-specific paths for project workflow tools.

Project tools in this directory used to hard-code cluster paths.  They now
resolve paths in two ways:

- Paths inside this repository resolve relative to the checkout root, so a
  tool run from the cluster checkout behaves exactly as before.
- Paths outside the repository (shared data, conda environments, mesh and
  synthetic inventories, scratch space) are built from environment variables:

  ``SVTK_SITE_ROOT``
      Shared project/group directory that holds data, environments, meshes,
      and synthetic inventories.
  ``SVTK_SCRATCH_ROOT``
      Per-user scratch directory (for example model checkpoints).

When a variable is unset, the returned path starts with a readable
placeholder such as ``<SVTK_SITE_ROOT not set>`` so the eventual
"file not found" error names the variable to set.  Every tool still accepts
explicit command-line paths, which take precedence over these defaults.
"""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

SITE_ROOT_ENV = "SVTK_SITE_ROOT"
SCRATCH_ROOT_ENV = "SVTK_SCRATCH_ROOT"


def _env_root(name: str) -> Path:
    value = os.environ.get(name, "").strip()
    return Path(value).expanduser() if value else Path(f"<{name} not set>")


def repo_path(*parts: str) -> Path:
    """Return a path inside this repository checkout."""

    return REPO_ROOT.joinpath(*parts)


def site_path(*parts: str) -> Path:
    """Return a path under ``$SVTK_SITE_ROOT``."""

    return _env_root(SITE_ROOT_ENV).joinpath(*parts)


def scratch_path(*parts: str) -> Path:
    """Return a path under ``$SVTK_SCRATCH_ROOT``."""

    return _env_root(SCRATCH_ROOT_ENV).joinpath(*parts)


__all__ = ["REPO_ROOT", "repo_path", "scratch_path", "site_path"]
