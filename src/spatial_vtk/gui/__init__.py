"""Spatial-VTK workbench: a Streamlit GUI over the ``svtk`` command line.

Every action in the workbench builds an ``svtk`` command, so a run started from
the GUI writes the same files as the same command typed in a terminal. The
pure-Python helpers in :mod:`spatial_vtk.gui.forms`, :mod:`spatial_vtk.gui.jobs`
and :mod:`spatial_vtk.gui.drawing` do not need Streamlit.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
from typing import Any


def app_entrypoint() -> Path:
    """Return the path of the Streamlit entrypoint for the workbench."""

    return Path(__file__).resolve().parent / "app.py"


def launch_gui(
    *,
    workspace: str | Path = ".",
    config_path: str | Path | None = None,
    server_address: str = "127.0.0.1",
    server_port: int = 8500,
    show: bool = True,
    extra_args: list[str] | None = None,
) -> subprocess.Popen[Any]:
    """Start the workbench as a Streamlit server and return the process.

    ``workspace`` is the folder where jobs run and where relative paths are
    resolved. Keep ``server_address`` on ``127.0.0.1`` on shared machines: the
    workbench can run commands, so reach it through SSH port forwarding.
    """

    from spatial_vtk.visualize.dashboard.launch import _require_streamlit, build_streamlit_command

    _require_streamlit()
    env = os.environ.copy()
    env["SVTK_GUI_WORKSPACE"] = str(Path(workspace).expanduser().resolve())
    if config_path is not None:
        env["SVTK_GUI_CONFIG"] = str(Path(config_path).expanduser().resolve())
    command = build_streamlit_command(app_entrypoint(), server_address=server_address, server_port=server_port, show=show, extra_args=["--browser.gatherUsageStats", "false", *(extra_args or [])])
    return subprocess.Popen(command, env=env)


__all__ = ["app_entrypoint", "launch_gui"]
