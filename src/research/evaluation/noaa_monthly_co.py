"""Prepare monthly Mauna Loa carbon monoxide observations for chronological evaluation."""
import json
import math
import re
from hashlib import sha256
from unicodedata import normalize

from ..kernel import fingerprint
from ..knowledge.public_references import _approved_connection
from .development_inputs import prepare_development_inputs
from .scalar_reference_proposal import scalar_reference_feature_schema

SOURCE = "https://gml.noaa.gov/aftp/data/trace_gases/co/flask/surface/txt/co_mlo_surface-flask_1_ccgg_month.txt"
NAME = "NOAA Mauna Loa monthly carbon monoxide"


ORIGIN = "public_web"
WORKSPACE_SETTING = None
REVISION = None


def matches_target(text):
    return bool(re.search(r"\b(?:co|carbon monoxide)\b", text) and re.search(r"\bforecast(?:s|ing)?\b", text))


def matches_resource(text):
    return bool(re.search(r"\b(?:observations?|measurements?|concentrations?|series|datasets?|data|noaa)\b", text))


def conflicts(text):
    return bool(re.search(r"\b(?:co2|carbon dioxide|no noaa|avoid noaa|without noaa)\b", text))


def supports_objective(objective):
    text = normalize("NFKC", objective).casefold()
    return (matches_target(text) and not conflicts(text) and "noaa" in text
            and "mauna loa" in text and "month" in text)


def fetch_bundle():
    return prepare_bundle(_fetch_monthly(SOURCE))


def _fetch_monthly(source):
    parsed, connection = _approved_connection(source, {"gml.noaa.gov"})
    with connection:
        connection.request("GET", parsed.path, headers={"Accept-Encoding": "identity"})
        response = connection.getresponse()
        if response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity":
            raise ValueError("NOAA monthly observations are unavailable.")
        raw = response.read(256 * 1024 + 1)
    return raw


def prepare_bundle(raw):
    if not 0 < len(raw) <= 256 * 1024:
        raise ValueError("Unexpected NOAA source size.")
    lines = raw.decode("utf-8").splitlines()
    header = "\n".join(line.lower() for line in lines if line.startswith("#"))
    # The surface-flask monthly file declares the series, not units. NOAA specifies
    # nmol/mol in /aftp/data/trace_gases/co/flask/surface/README_co_surface-flask_ccgg.html.
    fields = {line.strip() for line in header.splitlines()}
    documented = {
        "# contact_parameter: co ccgg (individual flasks)",
        "# description_site-code: mlo",
        "# description_project-abbr: ccg_surface",
        "# description_strategy-abbr: flask",
        "# data_fields: site year month value",
    } <= fields
    explicit = (re.search(r"carbon monoxide|\bco_mlo\b|co_mlo_surface", header)
                and re.search(r"ppb|nmol/mol|nmol mol|nanomol", header))
    if not (documented or explicit) or re.search(r"\bppm\b|carbon dioxide|contact_parameter: co2\b", header):
        raise ValueError("The NOAA source must identify carbon monoxide and its mole-fraction units.")
    values, seen = {}, set()
    for line in lines:
        if not line.strip() or line.startswith("#"):
            continue
        fields = line.split()
        if fields[:1] in (["site"], ["site_code"]):
            continue
        if len(fields) != 4 or fields[0] != "MLO":
            raise ValueError("Expected NOAA monthly site, year, month and value columns.")
        year, month, value = int(fields[1]), int(fields[2]), float(fields[3])
        index = year * 12 + month - 1
        if not 1900 <= year <= 2100 or not 1 <= month <= 12 or index in seen or not math.isfinite(value):
            raise ValueError("Invalid or duplicate observation month.")
        seen.add(index)
        if value > 0:
            values[index] = value
    return package_monthly_observations(raw, values, source=SOURCE)


def package_monthly_observations(raw, values, *, source):
    if len(values) < 36:
        raise ValueError("Insufficient monthly observations.")
    cutoff = max(values) - 12
    # Flask sampling can skip months. Preserve the entire target year, and
    # expose the age of the actual observation instead of imputing a reading.
    flask = source == SOURCE
    def observation_lag(index):
        if index - 12 in values:
            return 12
        if flask and index - 24 in values:
            return 24
        return None
    if any(index not in values or observation_lag(index) is None for index in range(cutoff + 1, cutoff + 13)):
        raise ValueError("The latest development year requires measured targets and seasonal observations.")
    training, development, cases = [], [], []
    for index, value in sorted(values.items()):
        lag = observation_lag(index)
        if lag is None:
            continue
        year, month = divmod(index, 12)
        features = [index, month+1, lag, values[index-lag]] if flask else [index, month+1, values[index-lag]]
        row = {"sample_id": f"{year}-{month+1:02d}", "features": features}
        if index <= cutoff:
            training.append(dict(row, target=value))
        else:
            development.append(row)
            cases.append({"sample_id": row["sample_id"], "target": value})
    if len(training) < 12:
        raise ValueError("Insufficient seasonal training examples.")
    body = json.dumps({"source": {"origin": "public_web", "reference": source,
        "license": "NOAA GML data use and attribution policy", "source_sha256": sha256(raw).hexdigest()},
        "feature_schema": scalar_reference_feature_schema(fingerprint(training)),
        "features": {"training": training, "development": development}, "development_cases": cases},
        allow_nan=False, sort_keys=True).encode()
    prepare_development_inputs(body, source_sha256=sha256(body).hexdigest())
    return body
