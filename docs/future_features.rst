Future Features
===============

This page tracks planned package additions that are not part of the current
public migration milestone.

Interactive GeoJSON and Corridor Drawing
----------------------------------------

Done in the workbench's Regions & corridors page (see :doc:`workbench`),
using ``streamlit-folium`` rather than ``leafmap`` so no extra dependency is
needed. Still open:

* A notebook entry point that opens the same drawing map inside Jupyter.
* Editing the geometry of features already saved in a GeoJSON file (today
  you can replace a feature by saving a new one with the same name).
