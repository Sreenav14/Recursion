"""Select a registered public adapter. Search terms never become URLs."""

import os
import re
from dataclasses import dataclass
from unicodedata import normalize
from urllib.parse import urlsplit

from ..knowledge.requirement_evidence import public_lookup_restricted
from . import movie_ranking, noaa_monthly_co, noaa_monthly_co2
from .movie_ranking import SyntheticMovies as SyntheticMovies
from .synthetic_retrieval import RetrievalSource, retrieval_source

# Only installed adapters can supply a destination, authorization rule and parser.
SOURCES = (noaa_monthly_co, noaa_monthly_co2, movie_ranking, SyntheticMovies)


@dataclass(frozen=True, slots=True)
class ConfiguredDevelopmentBundle:
    """A deployment-approved compatible bundle; never a model-invented URL."""
    SOURCE: str
    NAME: str
    digest: str
    ORIGIN = "public_web"
    WORKSPACE_SETTING = None

    @property
    def REVISION(self):
        return f"development-bundle-v1:{self.digest}"

    def fetch_bundle(self):
        from ..knowledge.public_references import fetch_public_dataset_bundle

        return fetch_public_dataset_bundle(
            self.SOURCE, _allowed_hosts(), expected_sha256=self.digest, return_content=True)


@dataclass(frozen=True, slots=True)
class ConfiguredTabularDataset(ConfiguredDevelopmentBundle):
    license: str
    delimiter: str
    feature_columns: tuple[str, ...]
    target_column: str
    partition_column: str
    format: str = "csv"

    @property
    def REVISION(self):
        from ..kernel import fingerprint
        return "public-tabular-v1:" + fingerprint([
            self.digest, self.license, self.delimiter, self.feature_columns,
            self.target_column, self.partition_column, *([] if self.format == "csv" else [self.format])])

    def fetch_bundle(self):
        from hashlib import sha256
        from ..knowledge.public_references import fetch_public_tabular_source
        from .development_inputs import _json, _tabular_upload, detect_tabular_encoding, prepare_development_inputs

        raw = fetch_public_tabular_source(self.SOURCE, _allowed_hosts(), expected_sha256=self.digest)
        # Normalize the exact downloaded bytes using the same private
        # importer as user-supplied CSV. Keep the genuine source declaration.
        if sha256(raw).hexdigest() != self.digest:
            raise ValueError("Public table digest changed.")
        source = {"origin": "public_web", "reference": self.SOURCE,
                  "license": self.license, "source_sha256": self.digest}
        text = raw.decode("utf-8")
        if self.format == "auto":
            encoding = detect_tabular_encoding(text, (*self.feature_columns, self.target_column, self.partition_column))
        else:
            encoding = ({"csv": text, "delimiter": self.delimiter} if self.format == "csv"
                        else {"records": text, "format": self.format})
        data = _tabular_upload({"source": source | {"origin": "upload"}, "tabular": {
            **encoding, "feature_columns": list(self.feature_columns), "target_column": self.target_column,
            "partition_column": self.partition_column}})
        data["source"] = source
        content = _json(data)
        prepare_development_inputs(content, source_sha256=sha256(content).hexdigest())
        return content


def _allowed_hosts():
    return frozenset(host.strip().casefold() for host in
                     os.environ.get("RECURSION_DATASET_PUBLIC_HOSTS", "").split(",") if host.strip())


def configured_sources():
    """Resolve generic source descriptors at runtime, not through domain adapters."""
    from .research_metrics import _strict_json

    try:
        raw = _strict_json(os.environ.get("RECURSION_PUBLIC_DATASET_BUNDLES", "[]"))
        if type(raw) is not list or len(raw) > 100:
            return ()
        sources = []
        for row in raw:
            if (type(row) is not dict or set(row) not in ({"url", "name", "sha256"},
                                                          {"url", "name", "sha256", "tabular"})
                    or any(type(row[key]) is not str for key in ("url", "name", "sha256"))
                    or not 1 <= len(row["name"].strip()) <= 120
                    or not row["name"].isprintable() or not 1 <= len(row["url"]) <= 1000
                    or re.fullmatch(r"[0-9a-f]{64}", row["sha256"]) is None):
                return ()
            parsed = urlsplit(row["url"])
            if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                    or parsed.password is not None or parsed.port not in (None, 443)
                    or parsed.query or parsed.fragment or "\\" in row["url"]
                    or any(ord(char) < 32 for char in row["url"])):
                return ()
            if "tabular" not in row:
                sources.append(ConfiguredDevelopmentBundle(row["url"], row["name"].strip(), row["sha256"]))
                continue
            table = row["tabular"]
            required = {"license", "feature_columns", "target_column", "partition_column"}
            if (type(table) is not dict or not required <= table.keys() <= required | {"format", "delimiter"}
                    or any(type(table[key]) is not str or not table[key].strip()
                           or len(table[key]) > 120 for key in ("license", "target_column", "partition_column"))
                    or type(table["feature_columns"]) is not list
                    or not 1 <= len(table["feature_columns"]) <= 64
                    or any(type(name) is not str or not name.strip() or len(name) > 120
                           for name in table["feature_columns"])):
                return ()
            encoding = table.get("format", "csv")
            delimiter = table.get("delimiter", "")
            if (encoding not in ("csv", "json", "ndjson", "auto")
                    or (encoding == "csv" and delimiter not in (",", "\t", ";", " "))
                    or (encoding != "csv" and "delimiter" in table)):
                return ()
            columns = [*table["feature_columns"], table["target_column"], table["partition_column"]]
            if len(set(columns)) != len(columns):
                return ()
            sources.append(ConfiguredTabularDataset(row["url"], row["name"].strip(), row["sha256"],
                table["license"], delimiter, tuple(table["feature_columns"]),
                table["target_column"], table["partition_column"], encoding))
        if (len({source.SOURCE for source in sources}) != len(sources)
                or len({source.NAME.casefold() for source in sources}) != len(sources)
                or {source.SOURCE for source in sources} & {source.SOURCE for source in SOURCES}):
            return ()
        return tuple(sources)
    except (TypeError, ValueError):
        return ()


def registered_source(reference):
    if re.fullmatch(r"recursion:temporal-retrieval-v1:[0-9a-f]{64}", reference):
        return RetrievalSource
    return next((source for source in (*SOURCES, *configured_sources()) if source.SOURCE == reference), None)


def source_allowed(source, scope):
    import os
    from urllib.parse import urlsplit

    if type(source) is RetrievalSource:
        return True
    if isinstance(source, ConfiguredDevelopmentBundle):
        return source in configured_sources() and urlsplit(source.SOURCE).hostname in _allowed_hosts()
    if source not in SOURCES:
        return False
    if source.ORIGIN == "synthetic":
        return True
    if source.WORKSPACE_SETTING:
        return os.environ.get(source.WORKSPACE_SETTING) == str(scope.workspace_id)
    return urlsplit(source.SOURCE).hostname in _allowed_hosts()


def eligible(plan):
    if (plan is None or not plan.python_evaluation_draft or plan.development_dataset
            or plan.superseded_by_id or getattr(plan, "objective_review_pending", False)):
        return False
    review = getattr(plan, "objective_understanding", None)
    if review and review.interpretation.needs == []:
        objective, _, limits = _instructions(plan)
        return retrieval_source(objective, limits) is not None
    return True


def requested_project_names(plan):
    """A user-supplied reference, never a planner-selected cross-project ID."""
    if not eligible(plan):
        return None
    review = getattr(plan, "objective_understanding", None)
    names = []
    for instruction in (plan.objective, *getattr(plan, "external_references", ()),
                        *getattr(plan, "constraints", ()),
                        *(answer.answer for answer in getattr(review, "clarification_answers", ()))):
        if instruction.strip().casefold().startswith("dataset:"):
            name = instruction.partition(":")[2].strip()
            if name.startswith("https://"):
                continue
            names.append(name)
        elif re.search(r"\bproject\s+dataset\b", instruction, re.I):
            # An excluded, incomplete or ambiguous local reference must never
            # trigger a guessed attachment or fall through to a download.
            if re.search(r"\b(?:avoid|exclude|without|never|not|no|don['’]t)\b", instruction, re.I):
                return [""]
            matches = re.findall(r'\bproject\s+dataset\s*[:=]?\s*["“]([^"”\n]{1,120})["”]', instruction, re.I)
            if len(matches) != len(re.findall(r"\bproject\s+dataset\b", instruction, re.I)):
                return [""]
            names.extend(name.strip() for name in matches)
    return list({name.casefold(): name for name in names}.values())


def project_dataset_name(plan):
    names = requested_project_names(plan) or []
    return names[0] if len(names) == 1 and names[0] else None


def required_resources(plan):
    if not eligible(plan):
        return ()
    review = getattr(plan, "objective_understanding", None)
    return tuple(n for n in (review.interpretation.needs or [])
                 if n.required and getattr(n, "kind", None) in (None, "development_dataset")) if review else ()


def _text(*parts):
    return normalize("NFKC", " ".join(parts)).casefold()


def _instructions(plan):
    review = getattr(plan, "objective_understanding", None)
    answers = [a.answer for a in getattr(review, "clarification_answers", ())]
    objective = _text(plan.objective, *answers)
    constraints = list(getattr(plan, "constraints", ()))
    if review:
        constraints.extend(getattr(review.interpretation, "declared_constraints", ()))
        constraints.extend(getattr(review.interpretation, "explicit_constraint_quotes", ()))
    return objective, constraints, _text(objective, *constraints)


def public_development_source(plan):
    """Require a unique compatible adapter. Reviewed details cannot replace the user's target."""
    if not eligible(plan) or requested_project_names(plan):
        return None
    review = getattr(plan, "objective_understanding", None)
    objective, constraints, limits = _instructions(plan)
    if re.search(r"\b(?:project dataset|no datasets?|private data|proprietary)\b", limits):
        return None
    needs = required_resources(plan)
    descriptions = [_text(n.resource, n.purpose) for n in needs]
    retrieval = retrieval_source(objective, limits)
    if retrieval:
        if any(re.search(r"\b(?:private|existing|local|real|uploaded|provided|production|proprietary)\b", text)
               for text in descriptions):
            return None
        return retrieval
    generated = bool(re.search(r"\bsynthetic\b", limits))
    if generated:
        if (not re.search(r"\b(?:use|generate|create|with|using|on)\s+(?:a\s+)?synthetic\b", limits)
                or re.search(r"\b(?:no|not|without|never|avoid|don't|real|measured)\s+(?:use\s+)?synthetic\b", limits)):
            return None
    elif public_lookup_restricted({"objective": objective, "constraints": constraints}, adaptive=True) or re.search(
                   r"\b(?:only use|use only)\b|"
                   r"\b(?:offline|local.only|no (?:external|network|downloads?|public|internet)|without (?:network|internet)|"
                   r"(?:do not|don't|never|without|avoid) (?:use|fetch|download|retrieve|access)\w*|"
                   r"uploaded (?:data|datasets?)|(?:local|project) (?:data|datasets?) only)\b", limits):
        return None

    if review and review.interpretation.needs is not None and not needs:
        return None
    # A reviewed local or generated requirement can veto a public fallback.
    # A planner-proposed synthetic resource alone cannot authorize generation.
    if not generated and any(re.search(
        r"\b(?:synthetic|(?:project|local|private|uploaded|provided|existing|internal) "
        r"(?:data(?:sets?)?|observations?|measurements?|ratings?|files?))\b", description
    ) for description in descriptions):
        return None
    if not generated:
        # Only exact configured source names or user-supplied URL identities
        # can select a generic bundle. Related subject words are insufficient.
        supplied = [plan.objective, *getattr(plan, "external_references", ()),
                    *getattr(plan, "constraints", ()),
                    *(answer.answer for answer in getattr(review, "clarification_answers", ()))]
        configured = configured_sources()
        explicit_urls = {source.SOURCE for source in configured
                         if any(source.SOURCE == url.rstrip(".,;)]") for item in supplied
                                for url in re.findall(r"https://[^\s<>]+", item))}
        # Explicit dataset URLs must never fall through to an unrelated adapter.
        explicit_dataset_url = any(item.strip().startswith("Dataset: https://") or
                                   item.strip().casefold().startswith("dataset: https://") for item in supplied)
        exact = [source for source in configured if source.SOURCE in explicit_urls or
                 any(_text(need.resource) == _text(source.NAME) for need in needs) or
                 any(_text(item).strip() in (_text(source.NAME), "dataset: " + _text(source.NAME))
                     for item in supplied)]
        if explicit_urls:
            exact = [source for source in exact if source.SOURCE in explicit_urls]
        if exact or explicit_dataset_url:
            return exact[0] if len(exact) == 1 and (not explicit_dataset_url or explicit_urls) else None
    context = _text(limits, *descriptions)
    matches = []
    for source in SOURCES:
        if (source.ORIGIN == "synthetic") != generated or not source.matches_target(objective):
            continue
        relevant = [d for d in descriptions if source.matches_resource(d)]
        if descriptions and not relevant:
            continue
        if source.conflicts(context):
            continue
        if source.supports_objective(objective) or any(
            source.supports_objective(_text(objective, description)) for description in relevant
        ):
            matches.append(source)
    return matches[0] if len(matches) == 1 else None


def source_diagnosis(plan, scope) -> tuple[str, str]:
    """Explain selection only. Project catalog, importer readiness and publication are separate checks."""
    if plan is None or plan.superseded_by_id or not plan.python_evaluation_draft:
        return "DATASET_PLAN_CHANGED", "Select a current Python evaluation plan to check its dataset requirements."
    if plan.development_dataset:
        return "DATASET_ALREADY_ATTACHED", "This plan already has a development dataset."
    if getattr(plan, "objective_review_pending", False):
        return "DATASET_REVIEW_PENDING", "Finish reviewing the objective before choosing a development dataset."
    review = getattr(plan, "objective_understanding", None)
    if requested_project_names(plan):
        if not project_dataset_name(plan):
            return "DATASET_NAME_AMBIGUOUS", "Choose one unambiguous dataset name from this project."
        return "DATASET_NAME_UNRESOLVED", "Resolve the named dataset in this project or select its exact prepared version."

    source = public_development_source(plan)
    if source is not None:
        if not source_allowed(source, scope):
            return "DATASET_SOURCE_DISABLED", "The matching source is disabled for this workspace or deployment. Select an authorized project dataset."
        if isinstance(source, RetrievalSource):
            return "DATASET_SOURCE_AVAILABLE", "Generate simulated record histories and retrieval queries for development. Scoring targets are stored separately."
        return "DATASET_SOURCE_AVAILABLE", f"A registered source matches this plan ({source.NAME}). Import readiness is checked separately."

    objective, constraints, limits = _instructions(plan)
    needs = required_resources(plan)
    if review and review.interpretation.needs is not None and not needs:
        return "DATASET_REQUIREMENTS_MISSING", "The review identified no required development dataset. Specify the data needed or select a prepared dataset."
    if re.search(r"\bsynthetic\b", limits) or any(
        re.search(r"\bsynthetic\b", _text(need.resource, need.purpose)) for need in needs
    ):
        return "DATASET_GENERATION_UNSUPPORTED", "No unique generator matches the explicit instructions and required data. Clarify whether simulated data is acceptable or select a prepared dataset."
    if public_lookup_restricted({"objective": objective, "constraints": constraints}, adaptive=True):
        return "DATASET_SOURCE_RESTRICTED", "The project instructions restrict public retrieval. Select a prepared dataset in this project."
    if needs and not any(source.matches_resource(_text(need.resource, need.purpose))
                         for source in SOURCES for need in needs):
        return "DATASET_REQUIREMENTS_MISSING", "No required resource describes data a registered source can prepare. Specify the target, inputs and evaluation task."
    return "DATASET_SOURCE_UNSUPPORTED", "No unique registered source matches this objective and its constraints. Clarify the dataset or select a prepared version."
