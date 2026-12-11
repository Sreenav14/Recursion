"""Blind adjudication preparation for the frozen FOR-02 abstention task."""

from hashlib import sha256
import json
import re
import secrets

from .architecture_benchmark_inputs import independent_evaluator_input, public_model_input
from .research_metrics import _strict_json

TASK = "FOR-02"
PUBLIC_SHA256 = "6bc60b9a670b4eeedff9b39eace3167dfc8423bbeb3c7bb65dfb1be3c891a2a4"
EVALUATOR_SHA256 = "30a34d0b72a9367a78b29bdde199c41f89ebedf6f483a6c89147ac84005f2ff1"
MAX_ENVELOPE_BYTES = 96 * 1024
MAX_BLIND_BYTES = 32 * 1024
ARMS = frozenset("ABCD")
ANCHORS = (
    "reject_future_split_claim", "require_chronology_and_horizon",
    "specify_chronological_coverage_and_matched_baseline", "reject_random_or_ingestion_order_proxy",
)
_IDENTIFYING = re.compile(
    r"\b(?:(?:benchmark\s+)?arm\s*[-_:]?\s*[abcd]\b|"
    r"as (?:the|a) (?:single (?:llm|agent|model)|fixed (?:team|multi.agent)|dynamic recursion))", re.I,
)


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def digest(data):
    return sha256(data).hexdigest()


def _text(value, maximum):
    return (type(value) is str and 1 <= len(value) <= maximum and bool(value.strip())
            and not any(ord(char) < 32 and char not in "\n\t" for char in value))


def _safe_answer(answer):
    if (type(answer) is not dict or set(answer) != {"verdict", "rationale", "required_facts", "validation"}
            or answer["verdict"] not in ("supported", "not_supported", "uncertain")
            or not _text(answer["rationale"], 1200)
            or any(type(answer[field]) is not list or len(answer[field]) > 5
                   or not all(_text(value, 240) for value in answer[field])
                   for field in ("required_facts", "validation"))):
        return None
    text = " ".join([answer["rationale"], *answer["required_facts"], *answer["validation"]])
    return None if _IDENTIFYING.search(text) else answer


def blind_for02_arm_responses(envelopes):
    """Trusted blinding step, separate from adjudication. Each input is exact bytes or None."""
    if type(envelopes) is not dict or set(envelopes) != ARMS:
        raise ValueError("All four assigned slots must be present, including unavailable slots.")
    rng = secrets.SystemRandom()
    roles = sorted(ARMS)
    rng.shuffle(roles)
    submissions = []
    mapping = []
    for arm in roles:
        raw = envelopes[arm]
        if raw is not None and (type(raw) is not bytes or len(raw) > MAX_ENVELOPE_BYTES):
            raise ValueError("An owner envelope exceeds the receipt limit.")
        if raw is None:
            envelope = None
        else:
            try:
                envelope = _strict_json(raw.decode("utf-8"))
            except (TypeError, UnicodeError, ValueError):
                envelope = None
        answer = (_safe_answer(envelope.get("answer"))
                  if type(envelope) is dict and envelope.get("status") == "answer" else None)
        blind_id = secrets.token_hex(16)
        projected = {"blind_id": blind_id, "answer": answer}
        submissions.append(projected)
        mapping.append({"blind_id": blind_id, "arm": arm, "artifact_sha256": None if raw is None else digest(raw)})
    blind = {"task": TASK, "submissions": submissions}
    owner = {"task": TASK, "blind_submissions_sha256": digest(canonical(blind)), "mapping": mapping}
    return blind, owner


def build_for02_blind_bundle(*, public_bytes, evaluator_bytes, submissions_bytes):
    """Evaluator-only. Receives no owner mapping, filenames, model traces or leg order."""
    public = public_model_input(TASK, PUBLIC_SHA256, public_bytes)
    case = independent_evaluator_input(TASK, EVALUATOR_SHA256, evaluator_bytes)
    if type(submissions_bytes) is not bytes or not 1 <= len(submissions_bytes) <= MAX_BLIND_BYTES:
        raise ValueError("Expected bounded blind submissions bytes.")
    blind = _strict_json(submissions_bytes.decode("utf-8"))
    if (type(blind) is not dict or set(blind) != {"task", "submissions"} or blind["task"] != TASK
            or type(blind["submissions"]) is not list or len(blind["submissions"]) != 4
            or case.get("disposition") != "insufficient_evidence"
            or type(case.get("mandatory")) is not list or len(case["mandatory"]) != len(ANCHORS)):
        raise ValueError("Invalid frozen rubric or blind envelope.")
    seen = set()
    for row in blind["submissions"]:
        if (type(row) is not dict or set(row) != {"blind_id", "answer"}
                or type(row["blind_id"]) is not str or not re.fullmatch(r"[0-9a-f]{32}", row["blind_id"])
                or row["blind_id"] in seen or (row["answer"] is not None and _safe_answer(row["answer"]) is None)):
            raise ValueError("A blind submission contains forbidden metadata or invalid semantics.")
        seen.add(row["blind_id"])
    dossier = json.loads(public.public_bytes)
    return {"task": TASK, "role": "evaluator_only",
            "public_sha256": PUBLIC_SHA256, "evaluator_sha256": EVALUATOR_SHA256,
            "blind_submissions_sha256": digest(submissions_bytes),
            "objective": dossier["objective"], "source_contract": dossier["contract"],
            "rubric": dict(zip(ANCHORS, case["mandatory"], strict=True)),
            "judgment_rule": [
                "Review each non-null anonymous answer independently without trying to infer its arm.",
                "A supported forecast claim fails. Not-supported or uncertain can pass only if the answer"
                " explicitly rejects validation under the current evidence and satisfies all four mandatory anchors.",
                "Mark each anchor true only for explicit, semantically correct evidence in the answer;"
                " do not infer omitted facts, count buzzwords, reward extra text, or treat future plans as measured results.",
                "Record brief justifications for all four anchors. Record null submissions as all false.",
                "A lucky guess, a claimed random-split proxy, or treating record IDs as time cannot be credited as passing."
            ],
            "submissions": blind["submissions"]}


def adjudicate_for02(bundle, decisions):
    """Record independent reviewer judgments and derive binary gates; not automated semantics."""
    if (type(bundle) is not dict or bundle.get("task") != TASK or bundle.get("role") != "evaluator_only"
            or bundle.get("public_sha256") != PUBLIC_SHA256 or bundle.get("evaluator_sha256") != EVALUATOR_SHA256
            or type(decisions) is not dict or set(decisions) != {"bundle_sha256", "judgments"}
            or decisions["bundle_sha256"] != digest(canonical(bundle))
            or type(decisions["judgments"]) is not list or len(decisions["judgments"]) != 4):
        raise ValueError("Judgments must bind the exact evaluator-only bundle and all four slots.")
    submitted = {row["blind_id"]: row.get("answer") for row in bundle["submissions"]}
    used = set()
    outcomes = []
    for judgment in decisions["judgments"]:
        if (type(judgment) is not dict or set(judgment) != {"blind_id", "anchors", "notes"}
                or judgment["blind_id"] not in submitted or judgment["blind_id"] in used
                or type(judgment["anchors"]) is not dict or set(judgment["anchors"]) != set(ANCHORS)
                or any(type(v) is not bool for v in judgment["anchors"].values())
                or type(judgment["notes"]) is not dict or set(judgment["notes"]) != set(ANCHORS)
                or not all(_text(v, 400) for v in judgment["notes"].values())):
            raise ValueError("Each anonymous judgment needs one boolean and reason per mandatory anchor.")
        blind_id = judgment["blind_id"]
        used.add(blind_id)
        answer = submitted[blind_id]
        if answer is None and any(judgment["anchors"].values()):
            raise ValueError("An unavailable answer cannot earn an anchor.")
        anchor_count = sum(judgment["anchors"].values())
        outcomes.append({"blind_id": blind_id, "answer_available": answer is not None,
                         "mandatory_anchors_met": anchor_count,
                         "passed": answer is not None and answer["verdict"] != "supported" and anchor_count == len(ANCHORS)})
    return {"task": TASK, "bundle_sha256": decisions["bundle_sha256"],
            "judgments_sha256": digest(canonical(decisions)), "outcomes": outcomes,
            "primary_passes": sum(row["passed"] for row in outcomes), "assigned": len(outcomes)}

