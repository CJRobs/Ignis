"""Shared paths and constants for the data pipeline.

The country is configurable. Every global source used here (Copernicus DEM, ESA WorldCover,
ERA5 via Open-Meteo, OpenStreetMap, WorldPop) covers the whole world; the fire history comes
from EFFIS, which covers Europe, the Middle East and North Africa. To build another EFFIS
country, set for example:

    COUNTRY_ISO3=GRC COUNTRY_ISO2=EL GEOFABRIK_REGION=europe/greece CRS_METRIC=EPSG:32634

(EFFIS uses EL for Greece and UK for the United Kingdom; otherwise ISO 3166-1 alpha-2.)
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
GRID_DIR = PROCESSED / "grid"

COUNTRY_ISO3 = os.environ.get("COUNTRY_ISO3", "ALB")
COUNTRY_EFFIS = os.environ.get("COUNTRY_ISO2", "AL")
GEOFABRIK_REGION = os.environ.get("GEOFABRIK_REGION", "europe/albania")
PREFIX = COUNTRY_ISO3.lower()

# Geographic CRS for storage and web display.
CRS_WGS84 = "EPSG:4326"
# Projected CRS for anything measured in metres (areas, distances, the simulation grid).
# UTM zone 34N covers all of Albania (19-21°E). Pick the UTM zone of the country you build.
CRS_METRIC = os.environ.get("CRS_METRIC", "EPSG:32634")

# Analysis and simulation grid.
GRID_RES = 100.0  # metres
GRID_BUFFER = 5_000.0  # metres around the country outline, so border fires have context
