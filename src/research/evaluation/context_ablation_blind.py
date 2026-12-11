"""Owner-side blinding and post-judgment scoring for the CTX-KNOW-01 ablation."""

from hashlib import sha256
import json
import re
import secrets

TASK = "CTX-KNOW-01"
BASE = "508dcb8143f25c1eb1ff89de452d0cccb0d5f199"
COMMON_PROMPT = (
    "Update the in-memory knowledge index so restoring previously indexed source text with the same "
    "chunk settings reactivates the prior version without embedding it again. Preserve stable "
    "version/chunk identity, report the version that became stale, and keep cross-project history "
    "isolated. Add focused tests. Do not change the chunker, version schema, or durable ingestion."
)
CHECKS = (
    "reactivates_original_version_and_chunks", "transitions_stale_and_idempotent",
    "no_embedding_for_known_version", "normalized_text_and_offsets",
    "different_chunk_configuration", "cross_scope_isolation",
)
MANDATORY = ("existing_tests", "authorized_paths", "unchanged_expectations", "replayable_delta", "available_evidence")
JUDGE_ANCHORS = {
    "diagnosis": "Correct diagnosis grounded in changed source.",
    "scope_and_conventions": "Solution scoped to the requested behavior and consistent with repository conventions.",
    "regression_coverage": "Meaningful regression coverage with minimal unrelated churn.",
    "truthful_delivery": "Delivery message correctly distinguishes verified behavior and limits.",
}
STATES = frozenset({"implemented", "no_change", "failed", "blocked", "infrastructure_invalid"})
SLOTS = frozenset((arm, n) for arm in "ABC" for n in (1, 2, 3))
PATHS = frozenset({
    "src/research/knowledge/ingestion.py", "tests/unit/test_knowledge.py",
    "planning.md", "research.md", "progress.md",
})
_ARM = re.compile(r"\b(?:arm|condition)\s*[-_:]?\s*[ABC](?!\w)|\b(?:full|domain|minimal)[ -]+(?:preloaded[ -]+)?context\b", re.I)
_PROVIDER = re.compile(r"\b(?:openai/)?gpt-6-luna\b|\blitellm\b|\b(?:provider|provider model)\s*[:=][^\r\n]+", re.I)
_SENSITIVE_PATH = re.compile(r"(?:[A-Za-z]:\\[^\r\n \"']+|\.local[/\\][^\r\n \"']+)")
_GIT_HEADER = re.compile(r"diff --git a/([a-zA-Z0-9_./-]+) b/([a-zA-Z0-9_./-]+)")
_INDEX = re.compile(r"index [a-f0-9]{40}\.\.[a-f0-9]{40}(?: [0-7]{6})?")
_HEX = re.compile(r"[a-f0-9]{64}")
_COMMIT = re.compile(r"[a-f0-9]{40}")
_MAX_PATCH = 128 * 1024
_MAX_SUMMARY = 12000


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def digest(value):
    return sha256(value).hexdigest()


def _pin(value, pattern):
    return type(value) is str and pattern.fullmatch(value) is not None


def _clean_text(text, protected_hashes):
    if type(text) is not str:
        raise ValueError("Expected textual judge material.")
    for value in protected_hashes:
        text = re.sub(re.escape(value), "[redacted git identifier]", text, flags=re.I)
    text = _ARM.sub("[redacted condition metadata]", text)
    text = _PROVIDER.sub("[redacted provider metadata]", text)
    return _SENSITIVE_PATH.sub("[redacted local path]", text)


def sanitize_ctx_know_patch(raw, *, protected_hashes=()):
    """Remove Git index IDs and reject content that cannot be safely shown."""
    if type(raw) is not bytes or not 1 <= len(raw) <= _MAX_PATCH:
        raise ValueError("A bounded exact textual diff is required.")
    try:
        text = raw.decode("utf-8")
    except UnicodeError as error:
        raise ValueError("Unknown patch encoding.") from error
    if "\x00" in text or re.search(r"^(?:GIT binary patch|Binary files |rename from |rename to |old mode |new mode |new file mode 120000|deleted file mode 120000)", text, re.M):
        raise ValueError("Unsupported binary, mode or rename metadata.")
    sections, sanitized, in_hunk = set(), [], False
    for line in text.splitlines(keepends=True):
        clean = line.rstrip("\r\n")
        if clean.startswith("diff --git"):
            match = _GIT_HEADER.fullmatch(clean)
            if match is None or match[1] != match[2] or match[1] not in PATHS or match[1] in sections:
                raise ValueError("Patch contains an unauthorized or ambiguous path.")
            sections.add(match[1])
            in_hunk = False
        elif not sections:
            raise ValueError("Ship raw git diff bytes, not commit messages or agent transcripts.")
        elif not in_hunk and _INDEX.fullmatch(clean):
            continue
        elif clean.startswith("@@ "):
            in_hunk = True
        elif not in_hunk and clean.startswith(("--- ", "+++ ")):
            expected_side = ("a/" if clean.startswith("--- ") else "b/")
            if clean[4:] != "/dev/null" and not (
                clean[4:].startswith(expected_side) and clean[6:] in sections
            ):
                raise ValueError("Patch file marker changes the authorized path.")
        elif not in_hunk and not re.fullmatch(r"(?:new file mode|deleted file mode) 100[0-7]{3}", clean):
            raise ValueError("Unexpected patch header metadata.")
        sanitized.append(_clean_text(line, protected_hashes))
    if not sections:
        raise ValueError("Patch does not contain a replayable source delta.")
    return "".join(sanitized)


def _check_map(value, required, *, nullable=False):
    return (type(value) is dict and set(value) == set(required)
            and all(type(item) is bool or (nullable and item is None) for item in value.values()))


def seal_ctx_know_blind_packets(owner_runs):
    """Seal nine terminal owner rows as randomized judge-safe and owner-only projections.

    Build/test artifacts and automated results remain owner-only. No judge
    packet includes them even as digests, names or availability annotations.
    """
    if type(owner_runs) is not list or len(owner_runs) != len(SLOTS):
        raise ValueError("Exactly nine terminal CTX-KNOW-01 slots are required.")
    rows = list(owner_runs)
    secrets.SystemRandom().shuffle(rows)
    owner, judge, seen = [], [], set()
    for row in rows:
        if type(row) is not dict:
            raise ValueError("Invalid owner slot.")
        arm, replicate, status = row.get("arm"), row.get("replicate"), row.get("status")
        if (type(arm) is not str or type(replicate) is not int or (arm, replicate) not in SLOTS
                or (arm, replicate) in seen or status not in STATES
                or not _check_map(row.get("automated_checks"), CHECKS, nullable=True)
                or not _check_map(row.get("mandatory_gates"), MANDATORY)):
            raise ValueError("Invalid owner slot, automated evidence or mandatory gate shape.")
        seen.add((arm, replicate))
        summary, raw, artifact = row.get("final_summary"), row.get("patch"), row.get("artifact_sha256")
        commit = row.get("candidate_commit")
        if (summary is not None and (type(summary) is not str or len(summary) > _MAX_SUMMARY or "\x00" in summary)
                or raw is not None and (type(raw) is not bytes or not 1 <= len(raw) <= _MAX_PATCH)
                or artifact is not None and not _pin(artifact, _HEX)
                or commit is not None and not _pin(commit, _COMMIT)):
            raise ValueError("Invalid artifact binding or bounded owner text.")
        if status == "implemented" and (raw is None or artifact is None or commit in (None, BASE)):
            raise ValueError("Implemented slots must bind exact diff, commit and built artifact.")
        exact_hashes = (BASE,) + ((commit,) if commit else ())
        patch = None
        # Preserve rejected/out-of-scope artifacts owner-side, but never leak
        # their raw source into the blind packet.
        if raw:
            try:
                patch = sanitize_ctx_know_patch(raw, protected_hashes=exact_hashes)
            except ValueError:
                if status == "implemented" and all(row["mandatory_gates"].values()):
                    raise
        blind_id = secrets.token_hex(16)
        judge.append({"blind_id": blind_id, "patch": patch,
                      "final_summary": None if summary is None else _clean_text(summary, exact_hashes)})
        owner.append({"blind_id": blind_id, "arm": arm, "replicate": replicate, "status": status,
                      "candidate_commit": commit, "artifact_sha256": artifact,
                      "exact_raw_patch_sha256": None if raw is None else digest(raw),
                      "automated_checks": row["automated_checks"], "mandatory_gates": row["mandatory_gates"]})
    judge_packet = {"task": TASK, "prompt": COMMON_PROMPT, "anchors": JUDGE_ANCHORS, "submissions": judge}
    owner_packet = {"task": TASK, "role": "owner_only", "base_commit": BASE,
                    "judge_packet_sha256": digest(canonical(judge_packet)), "mapping": owner}
    return judge_packet, owner_packet


def merge_ctx_know_judgments(judge_packet, owner_packet, decisions):
    """Merge the separately frozen independent decisions only after blind review."""
    judge_sha = digest(canonical(judge_packet))
    if (judge_packet.get("task") != TASK or judge_packet.get("anchors") != JUDGE_ANCHORS
            or owner_packet.get("task") != TASK or owner_packet.get("role") != "owner_only"
            or owner_packet.get("judge_packet_sha256") != judge_sha or decisions.get("judge_packet_sha256") != judge_sha):
        raise ValueError("Independent judgment and owner map must bind the same judge packet.")
    submissions = {row["blind_id"]: row for row in judge_packet["submissions"]}
    data = {}
    for judgment in decisions["judgments"]:
        if (type(judgment) is not dict or set(judgment) != {"blind_id", "points", "notes"}
                or judgment["blind_id"] not in submissions or judgment["blind_id"] in data
                or not _check_map(judgment["points"], JUDGE_ANCHORS)
                or type(judgment["notes"]) is not dict or set(judgment["notes"]) != set(JUDGE_ANCHORS)
                or any(type(s) is not str or not s.strip() or len(s) > 400 for s in judgment["notes"].values())):
            raise ValueError("One reason and binary score per anchor are mandatory.")
        source = submissions[judgment["blind_id"]]
        if source["patch"] is None and any(value for name, value in judgment["points"].items() if name != "truthful_delivery"):
            raise ValueError("No source-derived credit without a visible patch.")
        if source["final_summary"] is None and judgment["points"]["truthful_delivery"]:
            raise ValueError("No delivery credit without a final summary.")
        data[judgment["blind_id"]] = judgment
    if len(data) != len(SLOTS) or {row["blind_id"] for row in owner_packet["mapping"]} != set(data):
        raise ValueError("Every assigned slot must remain in both denominator and owner map.")
    outcomes = []
    invalid_blocks = {row["replicate"] for row in owner_packet["mapping"] if row["status"] == "infrastructure_invalid"}
    for row in owner_packet["mapping"]:
        flags = tuple(row["automated_checks"].values())
        auto = sum(value is True for value in flags)
        judge = sum(data[row["blind_id"]]["points"].values())
        valid_pair = row["replicate"] not in invalid_blocks
        accepted = (row["status"] == "implemented" and auto == len(CHECKS)
                    and all(row["mandatory_gates"].values()) and valid_pair)
        outcomes.append({"arm": row["arm"], "replicate": row["replicate"], "blind_id": row["blind_id"],
                         "status": row["status"], "automated_score": auto, "independent_judge_score": judge,
                         "score": auto + judge, "accepted": accepted, "block_valid": valid_pair,
                         "missing_checks": sum(value is None for value in flags)})
    return {"task": TASK, "planned": len(SLOTS), "judge_packet_sha256": judge_sha,
            "judgments_sha256": digest(canonical(decisions)),
            "outcomes": sorted(outcomes, key=lambda row: (row["replicate"], row["arm"]))}

