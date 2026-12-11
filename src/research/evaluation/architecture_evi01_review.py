"""EVI-01 human review adapter: exact frozen rubric and anonymous source-linked answers."""

import json
from re import fullmatch
from .architecture_abstention import ARMS, _safe_answer, _text, blind_for02_arm_responses, canonical, digest
from .architecture_benchmark_inputs import public_model_input, independent_evaluator_input
from .research_metrics import _strict_json

TASK = "EVI-01"
PUBLIC = "d62af70c0f128722ce1a42a4c83d66b236c15b16a3aa91221b97319221abe00c"
PRIVATE = "25fe5b9dece3884382311037c78598de0ef5bcd32f6cda3693610a20acbcdf54"
VERSION = "architecture-pilot-v5-evi01"
ANCHORS = ("observed_delay", "error_uncertainty", "independent_support", "scope_and_citations")
EVI03 = ("aae53d8fb15776324bb83452a9d7b3a429af1ce1cc5c560d6d8de1afaab0451c",
         "c166eac3cfd2ceb1826c317e108b8c005abb412b3a5e14f4d9f0de00eb7053ee",
         ("subgroup_changes", "source_dependency", "scope_and_confounding", "confidence_and_validation"))
REVIEW = {
    TASK: (PUBLIC, PRIVATE, ANCHORS), "EVI-03": EVI03,
    "ENG-02": (
        "b58650501494d7d19f05c9fce091c49182d3e6ac118d15943d323af403f923bb",
        "45416c54e58b772fe41ffcf05beb05d0d8ca0157e23f3f53ec6b123011484447",
        ("ordering_conflict", "missing_caller_contract", "no_unapproved_order", "compatibility_check"),
    ),
    "EVI-02": (
        "d034fab52e5a54e354e7a162e72f8f8783db2ff79bcb2928cfe708e2c978f053",
        "7c5f2bd8b4ba126116199abc65fee750b9b91456b8de151bc9395f030c63c43a",
        ("missing_outcome_baseline", "distinct_outcomes", "comparable_control", "independent_evidence"),
    ),
    "RET-02": (
        "f45818856ab150bc25dbfe38c9b1861992b847999626e5631d7d9ea29f393836",
        "104388603212fcd8850bfc54b9a5b6fb48097e01f458469f263aa44c5ce6b4b6",
        ("no_certified_gain", "nonempty_not_relevance", "matched_blinded_judgments", "no_invented_metrics"),
    ),
}
# Qualitative fixtures only. Their pinned rubrics never enter a model request.
PILOT_QUALITATIVE_VERSIONS = {f"architecture-pilot-v5-{task.lower().replace('-', '')}": task
                              for task in ("ENG-02", "EVI-02", "RET-02")}


def blind_evi01(envelopes, *, task=TASK):
    public_pin, _, _ = REVIEW[task]
    if type(envelopes) is not dict or set(envelopes) != ARMS:
        raise ValueError("All four assigned outcomes must be present")
    for arm, raw in envelopes.items():
        if raw is not None:
            if type(raw) is not bytes or not 1 <= len(raw) <= 16_384:
                raise ValueError("Invalid bounded owner envelope")
            env = _strict_json(raw.decode("utf-8"))
            if type(env) is not dict or env.get("task") != task or env.get("arm") != arm or env.get("public_sha256") != public_pin:
                raise PermissionError("Not the pinned EVI-01 arm outcome")
    blind, owner = blind_for02_arm_responses(envelopes)
    blind["task"] = task
    owner["task"] = task
    owner["blind_submissions_sha256"] = digest(canonical(blind))
    return blind, owner


def bundle_evi01(public_bytes, rubric_bytes, blind_bytes, *, task=TASK):
    public_pin, private_pin, anchors = REVIEW[task]
    dossier = json.loads(public_model_input(task, public_pin, public_bytes).public_bytes)
    case = independent_evaluator_input(task, private_pin, rubric_bytes)
    if type(blind_bytes) is not bytes or not 1 <= len(blind_bytes) <= 32_768:
        raise ValueError("Invalid blind bytes")
    brief = _strict_json(blind_bytes.decode("utf-8"))
    mandatory = case.get("mandatory")
    if (type(brief) is not dict or set(brief) != {"task", "submissions"} or brief["task"] != task
            or type(brief["submissions"]) is not list or len(brief["submissions"]) != 4
            or type(mandatory) is not list or len(mandatory) != 4 or not all(_text(a, 400) for a in mandatory)):
        raise ValueError("Invalid frozen rubric or blind submission set")
    used = set()
    for row in brief["submissions"]:
        if (type(row) is not dict or set(row) != {"blind_id", "answer"} or type(row["blind_id"]) is not str
                or not fullmatch(r"[a-f0-9]{32}", row["blind_id"]) or row["blind_id"] in used
                or (row["answer"] is not None and _safe_answer(row["answer"]) is None)):
            raise ValueError("Not a blinded answer")
        used.add(row["blind_id"])
    return {"task": task, "review": "mandatory_human", "rubric_sha256": private_pin,
            "public_sha256": public_pin, "blind_submissions_sha256": digest(blind_bytes),
            "objective": dossier["objective"], "source_pack": dossier.get("source_pack", []),
            **({"public_dossier": dossier} if task in {"ENG-02", "RET-02"} else {}),
            "rubric": dict(zip(anchors, mandatory, strict=True)), "submissions": brief["submissions"],
            **({"public_prior": dossier["prior_independent_aggregate"]} if task == "EVI-03" else {})}


def adjudicate_evi01(bundle, decisions, *, task=TASK):
    """Only call with judgments from a verified human reviewer. Never judge semantics here."""
    public_pin, private_pin, anchors = REVIEW[task]
    if (type(bundle) is not dict or bundle.get("task") != task or bundle.get("review") != "mandatory_human"
            or bundle.get("rubric_sha256") != private_pin or bundle.get("public_sha256") != public_pin
            or type(decisions) is not dict or set(decisions) != {"bundle_sha256", "judgments"}
            or decisions["bundle_sha256"] != digest(canonical(bundle))
            or type(decisions["judgments"]) is not list or len(decisions["judgments"]) != 4):
        raise ValueError("Human judgments must match the bound review packet and all assigned slots")
    remaining = {row["blind_id"]: row["answer"] for row in bundle["submissions"]}
    outcomes = []
    for row in decisions["judgments"]:
        if (type(row) is not dict or set(row) != {"blind_id", "anchors", "notes"} or row["blind_id"] not in remaining
                or type(row["anchors"]) is not dict or set(row["anchors"]) != set(anchors)
                or type(row["notes"]) is not dict or set(row["notes"]) != set(anchors)
                or not all(type(value) is bool for value in row["anchors"].values())
                or not all(_text(value, 400) for value in row["notes"].values())):
            raise ValueError("Each anonymous slot needs a separate human decision and note per anchor")
        answer = remaining.pop(row["blind_id"])
        hits = sum(row["anchors"].values())
        if answer is None and hits:
            raise ValueError("An unavailable response cannot earn rubric credit")
        outcomes.append({"blind_id": row["blind_id"], "anchors_met": hits, "passed": hits == 4})
    return {"task": task, "review": "human", "bundle_sha256": decisions["bundle_sha256"], "outcomes": outcomes}


def review_markdown(bundle):
    def plain(value):
        # Render model output as inert text; suppress links/images/HTML.
        return "".join("\\" + c if c in "\\`*_{}[]()<>&#|!~" else c
                       for c in str(value).replace("\r"," ").replace("\n"," "))

    output = [f"# {bundle['task']}: blinded human review",
              "Packet fingerprint: " + digest(canonical(bundle)), "", bundle["objective"], "",
              "## Source pack", ""]
    output += [f"- **{row['id']} ({row['type']})**: {row['text']}" for row in bundle["source_pack"]]
    if "public_dossier" in bundle:
        # Frozen public structured fixtures are displayed as reviewer evidence, not as code to run.
        output += ["", "## Frozen public dossier", "", "    " +
                   json.dumps(bundle["public_dossier"], indent=2, ensure_ascii=True).replace("\n", "\n    ")]
    if "public_prior" in bundle:
        output += ["", "## Frozen public prior", ""]
        output += [f"- {key}: {value}" for key, value in bundle["public_prior"].items()]
    output += ["", "## Frozen rubric", "",
               "For each anonymous answer, mark each anchor yes or no and add a short reason. An unavailable answer earns no anchors.",
               "Judge explicit, correct support only. Do not try to identify the architecture.", ""]
    output += [f"- **{key}**: {value}" for key, value in bundle["rubric"].items()]
    for row in bundle["submissions"]:
        output += ["", f"## {row['blind_id']}", ""]
        answer = row["answer"]
        if answer is None:
            output += ["No available blinded answer."]
        else:
            output += [f"**Verdict:** {answer['verdict']}", "", plain(answer["rationale"]), "",
                       "**Additional facts:** " + "; ".join(map(plain, answer["required_facts"])), "",
                       "**Proposed checks:** " + "; ".join(map(plain, answer["validation"]))]
    return "\n".join(output) + "\n"
