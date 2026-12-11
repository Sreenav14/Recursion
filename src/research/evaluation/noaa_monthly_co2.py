"""Prepare NOAA's Mauna Loa monthly carbon dioxide means (ppm)."""
import csv
import math
import re
import unicodedata

from .noaa_monthly_co import _fetch_monthly, package_monthly_observations


SOURCE = "https://gml.noaa.gov/webdata/ccgg/trends/co2/co2_mm_mlo.csv"
NAME = "NOAA Mauna Loa monthly carbon dioxide"


def supports_objective(objective):
    text = unicodedata.normalize("NFKC", objective).casefold()
    return ("noaa" in text and "mauna loa" in text and "forecast" in text and "month" in text
            and bool(re.search(r"\b(?:co2|carbon dioxide)\b", text)))


def fetch_bundle():
    return prepare_bundle(_fetch_monthly(SOURCE))


def prepare_bundle(raw):
    if not 0 < len(raw) <= 256 * 1024:
        raise ValueError("Unexpected NOAA source size.")
    lines = raw.decode("utf-8-sig").splitlines()
    rows = csv.DictReader(line for line in lines if line.strip() and not line.lstrip().startswith("#"))
    if rows.fieldnames is None or rows.fieldnames[:4] != ["year", "month", "decimal date", "average"]:
        raise ValueError("Expected NOAA Mauna Loa monthly CO2 mean CSV columns.")
    values, seen = {}, set()
    for row in rows:
        if None in row or any(value is None for value in row.values()):
            raise ValueError("Incomplete Mauna Loa CO2 observation.")
        year, month, value = int(row["year"]), int(row["month"]), float(row["average"])
        index = year * 12 + month - 1
        if not 1958 <= year <= 2100 or not 1 <= month <= 12 or index in seen or not math.isfinite(value):
            raise ValueError("Invalid or duplicate Mauna Loa observation month.")
        seen.add(index)
        if value in (-99.99, -999.99):
            continue
        if not 200 <= value <= 1000:
            raise ValueError("Mauna Loa CO2 mean is outside the expected ppm range.")
        values[index] = value
    return package_monthly_observations(raw, values, source=SOURCE)