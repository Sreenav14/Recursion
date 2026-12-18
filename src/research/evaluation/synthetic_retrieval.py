"""Reproducible, development-only ranking tasks over changing records."""
from dataclasses import dataclass
from hashlib import sha256
import json
import random
import re

from .research_metrics import MAX_PUBLIC_INPUT_BYTES


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


@dataclass(frozen=True)
class RetrievalSource:
    seed: str
    dimensions: tuple[str, ...]
    ORIGIN = "synthetic"
    REVISION = "temporal-retrieval-v1"

    @property
    def SOURCE(self):
        return f"recursion:{self.REVISION}:{self.seed}"

    @property
    def NAME(self):
        return f"Synthetic retrieval scenarios · {self.seed[:10]}"

    def fetch_bundle(self):
        rng = random.Random(self.seed)
        schema = {
            "format": self.REVISION, "dimensions": self.dimensions,
            "columns": ["id", "turn", "author", "subject", "field", "value", "action"],
            "rule": "Retrieve the latest confirmed setting for each requested field. Proposals and repeats do not change it.",
            "scope": "Simulated development sessions only",
        }
        fields = ["fact"]
        if "constraints" in self.dimensions:
            fields.append("constraint")
        if "decisions" in self.dimensions:
            fields.append("decision")
        sessions, queries, cases = {}, [], []
        agents = 5 if "multi_agent" in self.dimensions else 1
        for index in range(6):
            session = f"s{index}"
            subjects = [f"topic-{n}" for n in range(6)]
            events = [(subject, field) for subject in subjects for field in fields]
            rng.shuffle(events)
            current = {}
            records = []
            ids = rng.sample(range(1000, 9999), 84)
            for turn, ident in enumerate(ids):
                if turn and turn % len(events) == 0:
                    rng.shuffle(events)
                subject, field = events[turn % len(events)]
                key = (subject, field)
                action = "confirm"
                value = f"v{rng.randrange(10000)}"
                if key in current:
                    if "repetition" in self.dimensions and turn % 5 == 0:
                        action, value = "repeat", current[key][1]
                    elif "conflicts" in self.dimensions and turn % 3 == 0:
                        action = "propose"
                record = [str(ident), turn, f"agent-{rng.randrange(agents)}", subject, field, value, action]
                records.append(record)
                if action == "confirm":
                    current[key] = (record[0], value)
            sessions[session] = records
            for subject in subjects:
                query = {"sample_id": f"{session}-{subject}", "candidate_ids": sorted(row[0] for row in records)}
                queries.append({**query, "session": session, "subject": subject, "fields": fields})
                cases.append({**query, "target": {current[subject, field][0]: 1 for field in fields}})
        features = {"origin": self.ORIGIN, "schema": schema, "sessions": sessions, "development": queries}
        if len(_encode(features)) > MAX_PUBLIC_INPUT_BYTES:
            raise ValueError("Generated retrieval inputs exceed the evaluator budget.")
        source = {"origin": self.ORIGIN, "reference": self.SOURCE, "license": "Generated development examples",
                  "source_sha256": sha256(_encode(sessions)).hexdigest()}
        return _encode({"source": source, "features": features, "feature_schema": schema, "development_cases": cases})


def requests_simulated_histories(instructions, *, anchored=False):
    """Recognize the existing legacy generation verbs and resource aliases."""
    match = re.match if anchored else re.search
    return bool(match(r"\b(?:(?:generate|create|construct|use)\s+(?:\w+\s+){0,5}(?:synthetic|simulated)\s+"
                     r"(?:\w+\s+){0,4}(?:data|datasets?|scenarios?|cases|examples|histories|sessions?|records?)"
                     r"|(?:create|generate|construct)\s+(?:\w+\s+){0,5}test scenarios?"
                     r"|(?:simulate|synthesize)\s+(?:\w+\s+){0,4}(?:datasets?|histories|sessions?|records?))\b",
                     instructions))


def retrieval_source(instructions, limits):
    """Only explicit user requests can opt into simulated histories."""
    if not re.search(r"\b(?:retriev\w*|context compression|memory selection)\b", instructions):
        return None
    if not re.search(r"\b(?:memor(?:y|ies)|histories|sessions?|event logs?|records?)\b", instructions):
        return None
    if not requests_simulated_histories(instructions):
        return None
    if re.search(r"\b(?:real|real-world|existing|private|proprietary|production|uploaded|provided|only use|use only)\b"
                 r"|\b(?:no|not|avoid|never|without|do not|don['’]t)\b[^.\n]{0,70}"
                 r"\b(?:generat\w*|creat\w*|synthetic|simulat\w*|datasets?|scenarios?|synthesiz\w*)\b", limits):
        return None
    dimensions = tuple(name for name, pattern in (
        ("multi_agent", r"multi[- ]agent|other agents"),
        ("repetition", r"repeat|repetit|duplicat"),
        ("conflicts", r"conflict|contradict"),
        ("constraints", r"constraint|restriction"),
        ("decisions", r"decision"),
    ) if re.search(pattern, instructions))
    return RetrievalSource(sha256(limits.encode()).hexdigest(), dimensions)
