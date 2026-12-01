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

   svtk gui [-h] [--workspace WORKSPACE] [--config CONFIG] [--port PORT]
                [--address ADDRESS] [--show] [--wait]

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
   * - ``--workspace``
     - No
     - Default: ``.``
     - Value: ``workspace``. Project folder the GUI reads from and writes to.
   * - ``--config``
     - No
     - 
     - Value: ``config``. Optional Spatial-VTK config file to preselect.
   * - ``--port``
     - No
     - Default: ``8500``
     - Value: ``port``. Streamlit server port.
   * - ``--address``
     - No
     - Default: ``127.0.0.1``
     - Value: ``address``. Streamlit server address.
   * - ``--show``
     - No
     - Flag
     - Open the GUI in a browser when supported.
   * - ``--wait``
     - No
     - Flag
     - Keep this command running until the GUI server stops.
