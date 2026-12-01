Workbench (GUI)
===============

The workbench is a browser interface for the whole Spatial-VTK workflow. It
runs on your own computer, or on a cluster login node you reach through SSH,
and every button builds the same ``svtk`` command you could type yourself. A
run started from the workbench therefore writes exactly the files the command
line writes, and you can copy any command into a script or SLURM job.

Start the Workbench
-------------------

.. code-block:: bash

   cd my-project
   svtk gui --workspace . --config spatial-vtk.yaml --show

``--workspace`` is the project folder. Jobs run there, relative paths in the
forms are resolved there, and job records are kept in a hidden
``.svtk_gui/`` folder inside it. ``--config`` is optional; you can also pick a
config on the Project page. Without ``--show`` the server starts without
opening a browser and prints its address. Add ``--wait`` to keep the command
in the foreground until you stop the server with Ctrl+C.

On a Cluster
------------

The workbench listens on ``127.0.0.1`` by default, so only your own account on
that machine can reach it. Keep it that way on shared machines, because the
workbench can run commands. Forward the port from your laptop instead:

.. code-block:: bash

   # on the cluster
   svtk gui --workspace /project/my-run --port 8500 --wait

   # on your laptop, in another terminal
   ssh -N -L 8500:127.0.0.1:8500 you@cluster.example.edu

Then open ``http://127.0.0.1:8500`` in your laptop's browser.

Pages
-----

Project
   Choose the workspace and config file, and see what is already there.

1 · Ingest, 2 · Quality control, 3 · Metrics & residuals, 5 · Figures & maps
   Each page lists the matching ``svtk`` commands. Pick one, fill in the form
   (required fields are marked with ``*``; optional ones are folded away), and
   the equivalent command appears underneath. **Run in background** starts it
   as a job; **Write SLURM script** saves a batch script you submit with
   ``sbatch``.

4 · Spatial statistics
   Runs public functions from ``spatial_vtk.spatial.calculate`` through
   ``svtk call``. Table arguments take a CSV or parquet path; other values are
   read as YAML, so lists look like ``[a, b]``. Results that hold several
   tables are written as ``<name>_<part>.csv``.

Regions & corridors
   Draw polygons, rectangles, lines and markers on a map with your stations,
   events and any reference GeoJSON shown underneath. Save them as GeoJSON
   that the polygon and corridor functions read directly (see below).

Explore results
   Preview tables, figures and GeoJSON in the workspace, or open the existing
   QC and metrics dashboards inside the workbench.

Jobs
   Lists every job with its status and log, refreshing every few seconds.
   Running jobs can be cancelled. Jobs keep running if you close the browser,
   and their records survive a server restart.

Saved GeoJSON Properties
------------------------

Every feature saved from the Regions & corridors page carries:

``name``, ``long_name``
   The name you typed, or ``<feature_type>_<n>``.
``short_name``
   A file-safe version of the name.
``feature_type``
   ``region``, ``corridor`` or ``annotation``. Lines drawn as corridors are
   buffered into polygons of the width you choose (total width, in km,
   measured in a local equal-distance projection with flat ends); other lines
   and markers are kept as annotations for context.
``region_type``
   The value you typed, ``drawn`` by default, or ``annotation``.
``corridor_width_km``
   Only on buffered corridors.
``source``
   Always ``svtk-gui``.

When you save into an existing file, features with the same name are
replaced and the others are kept. After saving, the page reloads the file with
:func:`spatial_vtk.spatial.calculate.geojson.load_geojson_polygons` and lists
the polygons Spatial-VTK will read.

Several People on One Server
----------------------------

Each browser session keeps its own workspace and config choice. The
workbench applies the config with :func:`spatial_vtk.config.use_config`, which
is scoped to the session, rather than the process-wide
:func:`spatial_vtk.config.activate`, so two people can use different configs on
one server without affecting each other.
