Guided Workbench
================

``svtk gui`` opens a browser-based workbench that walks through the validation
workflow one step at a time. You do not need to know any ``svtk`` command:
each task is described in plain language, shows the files it reads and the
files it creates as full paths (with a found / missing mark), and has one Run
button.

.. code-block:: bash

   svtk gui
   svtk gui --config /path/to/spatial_vtk_config.yaml --run-scenario tutorial

The workbench needs the dashboard dependencies (``pip install "spatial-vtk[dashboard]"``).


Project setup
-------------

Everything starts from a project: one config file that says where your data is
and where results go. The **Project setup** page offers three ways in:

* **Start a new project** asks for each input in turn (station list, event
  list, observed and synthetic waveforms, optional record list and region
  outlines). **Browse** opens a folder-by-folder file chooser that always shows
  the full path. Each chosen table is checked for the columns it needs, a
  single waveform file is turned into a ``{event_id}``/``{station}`` pattern,
  and the map area is filled in from the station list. The answers are saved
  as a config file in the project folder.
* **Open an existing project** takes any Spatial-VTK config.
* **Try the example** opens the five-event tutorial project when running from
  a source checkout.

With a project open, the page lists every input with its resolved path and
whether it exists, summarises the main settings, lets you pick a run scenario,
edit the config (validated before saving), and points at the next task to do.


Workflow steps
--------------

1. **Prepare your data**: clean the station and event lists, list the
   event-station records, filter and resample the waveforms.
2. **Quality control**: check every trace and summarise what passed.
3. **Calculate metrics**: plan, run and merge the metric calculation and
   build the results tables.
4. **Spatial statistics**: station bias, spatial correlation, clusters and
   PCA modes.
5. **Regions and corridors**: summarise residuals by region and build
   boundary corridors.
6. **Maps and figures**: choose a figure by what it shows; the page says which
   table it reads and whether that table exists yet.
7. **Explore in dashboards**: start the QC and metrics dashboards.

Every task card shows a status (ready, waiting on an earlier task, running,
done, failed) and the log of its last run. **Run all remaining tasks** runs a
whole step in order and stops at the first failure. The sidebar tracks
progress through the steps.

Tasks run as background jobs, so the page stays usable during long runs. Job
records and logs are kept in ``<project folder>/.svtk_gui/jobs`` and listed on
the **Run history** page.


Advanced settings and clusters
------------------------------

Each task runs the same ``svtk`` command a terminal user would type, with the
project's ``--config`` and ``--run-scenario``. Turning on **Advanced settings**
on a card shows that exact command, every other option of the command, and a
form that writes a SLURM batch script for the task instead of running it
locally. On a cluster, start the workbench on a login node with
``svtk gui --no-show`` and reach it through SSH port forwarding; keep the
address on ``127.0.0.1`` because the workbench can run commands.


Tools
-----

* **Draw regions**: draw polygons or corridor lines over your stations and
  events and save them as GeoJSON for step 5.
* **Files**: browse the project folder with full paths and preview tables,
  figures and text files.
* **Run history**: every job the workbench started, with its log.
