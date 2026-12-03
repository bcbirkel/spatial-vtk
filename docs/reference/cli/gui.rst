.. _cli-svtk-gui:

svtk gui
========

Command Tree
------------

- :ref:`svtk gui <cli-svtk-gui>`

Command Details
---------------

.. rubric:: Usage

.. code-block:: bash

   svtk gui [-h] [--config PATH] [--run-scenario RUN_SCENARIO]
                [--workspace WORKSPACE] [--port PORT] [--address ADDRESS]
                [--no-show] [--no-wait]

.. rubric:: Parameters

.. list-table::
   :header-rows: 1
   :widths: 26 13 14 47

   * - Name
     - Required
     - Default / choices
     - Description
   * - ``-h``, ``--help``
     - No
     -
     - show this help message and exit
   * - ``--config``
     - No
     -
     - Filesystem path. Spatial-VTK config file to open. You can also choose or create one inside the workbench.
   * - ``--run-scenario``
     - No
     -
     - Named run_scenarios overlay to select when the workbench opens.
   * - ``--workspace``
     - No
     -
     - Directory path. Folder where the workbench keeps its job logs. Defaults to the config's project root.
   * - ``--port``
     - No
     - Default: ``8500``
     - Streamlit server port.
   * - ``--address``
     - No
     - Default: ``127.0.0.1``
     - Streamlit server address.
   * - ``--no-show``
     - No
     - Flag
     - Do not open a browser window.
   * - ``--no-wait``
     - No
     - Flag
     - Return immediately instead of waiting for the workbench to stop.
