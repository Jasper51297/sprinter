"""OpenStreetMap -> station artefacts (per-complex walking paths between platforms).

Pipeline (each step is a module with its own CLI):

1. ``download``: fetch the Geofabrik Netherlands extract once into ``data/raw/osm/`` and record
   its sha256 and replication timestamp.
2. ``extract``: clip that extract, with pyosmium, to the elements within ``CLIP_RADIUS_M`` of
   each target complex (one small ``.osm.pbf`` per complex). The targets (``targets``) are
   every complex with two or more platforms in the fixture snapshot.
3. ``survey``: what OSM maps per complex (platform refs, pedestrian network, gates, gaps).
4. ``build``: pedestrian graph -> NS stop boards per rail platform (``boards``) -> candidate
   paths per ordered platform pair -> plausibility gates (``quality``) -> ``StationArtefact``
   JSON in ``data/stations/``, then the readable tables ``transfer-times.csv``,
   ``coverage.csv`` and ``stop-boards.csv`` (``tables``).

Map data © OpenStreetMap contributors, ODbL 1.0. The artefacts are a derived database.
"""
