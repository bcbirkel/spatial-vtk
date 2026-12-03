"""Guided Spatial-VTK workbench (``svtk gui``).

The workbench walks through the validation workflow one step at a time: set
up a project, prepare the data, run quality control, calculate metrics, run
the spatial statistics, and make maps and figures. Each task explains what it
does, shows the files it reads and the files it creates (with full paths and
whether they exist yet), and runs the same ``svtk`` command a terminal user
would type, so results are identical to the command line.

The helpers in :mod:`spatial_vtk.gui.guide`, :mod:`spatial_vtk.gui.files`,
:mod:`spatial_vtk.gui.project`, :mod:`spatial_vtk.gui.jobs` and
:mod:`spatial_vtk.gui.drawing` do not import Streamlit.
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
    config_path: str | Path | None = None,
    run_scenario: str | None = None,
    workspace: str | Path | None = None,
    server_address: str = "127.0.0.1",
    server_port: int = 8500,
    show: bool = True,
    extra_args: list[str] | None = None,
) -> subprocess.Popen[Any]:
    """Start the workbench as a Streamlit server and return the process.

    Parameters
    ----------
    config_path
        Config file to open. When omitted, the workbench starts on its setup
        page, where a config can be chosen or created.
    run_scenario
        Named ``run_scenarios`` overlay to select at start.
    workspace
        Folder for job logs. Defaults to the config's project root.
    server_address, server_port
        Where Streamlit listens. Keep the address on ``127.0.0.1`` on shared
        machines and reach it through SSH port forwarding: the workbench can
        run commands.
    show
        Whether to open a browser window.
    extra_args
        Extra Streamlit command-line arguments.
    """

    from spatial_vtk.visualize.dashboard.launch import _require_streamlit, build_streamlit_command

    _require_streamlit()
    env = os.environ.copy()
    if config_path is not None:
        env["SVTK_GUI_CONFIG"] = str(Path(config_path).expanduser().resolve())
    if run_scenario:
        env["SVTK_GUI_RUN_SCENARIO"] = str(run_scenario)
    if workspace is not None:
        env["SVTK_GUI_WORKSPACE"] = str(Path(workspace).expanduser().resolve())
    command = build_streamlit_command(
        app_entrypoint(),
        server_address=server_address,
        server_port=server_port,
        show=show,
        extra_args=["--browser.gatherUsageStats", "false", *(extra_args or [])],
    )
    return subprocess.Popen(command, env=env)


__all__ = ["app_entrypoint", "launch_gui"]
