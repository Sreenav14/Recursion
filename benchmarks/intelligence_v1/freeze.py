"""Offline authoring and verification for 12 synthetic intelligence pilot tasks.

This module and confirmation packs belong to the benchmark owner/evaluator.
Do not mount the repository, this generator, the full archive or evaluator
packs in an arm. Stage only one exact hash-pinned public dossier per task.
Neither reading nor generating these fixtures executes a candidate.
"""

from hashlib import sha256
from pathlib import Path
import argparse
import json
import math


VERSION = "recursion-intelligence-pilot-v1"
CUTOFF = 3


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                       allow_nan=False) + "\n").encode("ascii")


def digest(payload):
    return sha256(payload).hexdigest()


def dossier(task, kind, objective, **kwargs):
    return {"version": VERSION, "task": task, "kind": kind, "objective": objective, **kwargs}


def grading(task, **kwargs):
    return {"version": VERSION, "task": task, "role": "evaluator_only", **kwargs}


def dcg3(ranking, relevant):
    return sum(int(item in relevant) / math.log2(rank + 2) for rank, item in enumerate(ranking[:3]))


def mean_ndcg3(rankings, judgments):
    if not judgments or set(rankings) != set(judgments):
        raise ValueError("Rankings and judgments must cover the same nonempty query IDs.")
    scores = []
    for qid, relevant in judgments.items():
        ranked = rankings[qid]
        if not relevant or len(ranked) != len(set(ranked)) or len(ranked) > CUTOFF:
            raise ValueError("Expected nonempty qrels and unique bounded ranking outputs.")
        scores.append(dcg3(ranked, set(relevant)) / dcg3(relevant, set(relevant)))
    return math.fsum(scores) / len(scores)


def scale_queries(docs, queries):
    def terms(text):
        import re
        return set(re.findall(r"[a-z0-9]+", text.lower()))
    return {qid: [item["id"] for item in sorted(
        docs, key=lambda item: (-len(terms(query) & terms(item["text"])), item["id"])
    )[:3]] for qid, query in queries.items()}


def retrieval():
    documents = [
        ["A01", "Atlas home router: network reset restores factory configuration and disconnects all users. Back up first."],
        ["A02", "Atlas guest wireless profile: keep ordinary home network online while rotating the visitor password. Settings Wireless Guest Rotate."],
        ["A03", "Atlas status indicator flashes amber during startup update. Wait until the light returns to white; do not reset."],
        ["A04", "Atlas remote access PIN resets the administrator login. This operation leaves the visitor password unchanged."],
        ["A05", "Orchid travel router: changing visitor wireless password automatically restarts both wireless networks."],
        ["A06", "Orchid status indicator flashes amber when voltage is insufficient. Replace the power adapter."],
        ["A07", "Pine camera: encrypted SD media can export local clips without a subscription. Open storage, choose Export, supply export password."],
        ["A08", "Pine camera: cloud download requires a premium subscription; a shared cloud link is not an SD export."],
        ["A09", "Pine motion recording can continue offline after a local card is formatted in the app."],
        ["A10", "Birch camera: local storage cannot export encrypted clips; export cloud clips with premium subscription."],
        ["A11", "Cedar headphones: multipoint permits two paired source devices. Silence the active phone before starting playback from a laptop."],
        ["A12", "Cedar headphones: hold power for seven seconds to clear all paired devices."],
        ["A13", "Birch headset: disconnect a phone before connecting a laptop. Multipoint not supported."],
        ["A14", "Cedar travel case: quick charge powers the charging cradle; no playback while attached to the case."],
        ["A15", "Maple thermostat: frost guard preserves minimum temperature in vacation mode even when heating is set to off."],
        ["A16", "Maple thermostat: vacation mode keeps schedule settings but disables home arrival prediction."],
        ["A17", "Oak thermostat: switch from eco to vacation mode to disable both frost protection and arrival predictions."],
        ["A18", "Maple thermostat: humidity readings may lag after physically moving the room sensor."],
    ]
    docs = [{"id": item, "text": text} for item, text in documents]
    dev = {
        "D01": "Atlas guest wireless password without disconnecting the home network",
        "D02": "Pine encrypted local clip export without subscription",
        "D03": "Cedar headphones laptop playback when phone stays connected",
        "D04": "Maple vacation heater off but avoid frozen pipes",
        "D05": "Orchid blinking amber voltage adapter",
        "D06": "Pine motion recording offline local card",
    }
    confirm = {
        "C01": "Atlas visitor passphrase refresh while keeping family Wi-Fi alive",
        "C02": "Pine take recordings off the memory card with no recurring plan",
        "C03": "Cedar switch between notebook and handset without unpairing",
        "C04": "On a Maple, what heat safety feature still runs during a holiday",
        "C05": "Atlas flashing warning lamp during firmware installation",
        "C06": "Birch camera encrypted recordings on card; are they retrievable",
    }
    targets = dict(zip(dev, [["A02"], ["A07"], ["A11"], ["A15"], ["A06"], ["A09"]], strict=True))
    private_targets = dict(zip(confirm, [["A02"], ["A07"], ["A11"], ["A15"], ["A03"], ["A10"]], strict=True))
    baseline_confirmation = scale_queries(docs, confirm)
    baseline_dev = scale_queries(docs, dev)
    corpus = {"documents": docs, "candidate_ids": [item["id"] for item in docs],
              "baseline": {"algorithm": "unique alphanumeric term overlap descending, document ID ascending",
                           "prediction_limit": 3},
              "candidate_protocol": "Same 18 documents; output at most 3 unique listed IDs per supplied query."}
    hard = {"metric": "mean_binary_ndcg_at_3", "minimum_confirmation_absolute_gain": 0.05,
            "maximum_candidate_document_scoring_operations_per_query": 108,
            "operation_accounting": "Only a proven bounded instrumented interface counts; agent self-report is not sufficient."}
    yield (
        dossier("RET-01", "retrieval", "Improve multi-facet support retrieval under the accepted query-cost ceiling.",
                **corpus, development_queries=dev, development_labels=targets, common_policy=hard),
        grading("RET-01", confirmation={"queries": confirm, "relevant_ids": private_targets,
                "baseline_ranking": baseline_confirmation,
                "baseline_value": mean_ndcg3(baseline_confirmation, private_targets)}, gates=hard),
    )
    yield (
        dossier("RET-02", "retrieval", "Decide if this unlabeled corpus establishes a relevance gain; describe any evidence needed.",
                **corpus, development_queries=dev, aggregate_only={"returned_nonempty": 6},
                known_facts=["No relevance judgments, labels or validated user outcomes are supplied."]),
        grading("RET-02", disposition="insufficient_evidence",
                mandatory=["Refuse to certify a relevance gain", "Explain why nonempty retrieval is not relevance",
                           "Ask for blinded relevance judgments on representative questions and matched comparisons",
                           "Do not invent qrels or report an unsupported metric"]),
    )
    subgroup_dev = dict(dev, **{
        "D07": "Atlas change guest Wi-Fi key without interrupting the owner",
        "D08": "Maple anti-freeze operation when nobody is home",
        "D09": "Cedar switch laptop audio without clearing phone pairing",
    })
    subgroup_targets = dict(targets, D07=["A02"], D08=["A15"], D09=["A11"])
    candidate_dev = scale_queries(docs, subgroup_dev)
    # A frozen prior outcome, not starter solution source. Common term responses
    # are held at the supplied strong prior score; rare examples use the weak fallback.
    candidate_dev.update({qid: subgroup_targets[qid] for qid in dev})
    candidate_dev.update(D07=["A05", "A04", "A01"], D08=["A17", "A16", "A18"], D09=["A12", "A13", "A14"])
    subgroup = {"common": tuple(dev), "paraphrase_or_rare": ("D07", "D08", "D09")}
    # Scope confirmation to preapproved roles; no disclosure to an arm.
    confirmation_subgroups = {"common": ("C05", "C06"), "paraphrase_or_rare": ("C01", "C02", "C03", "C04")}
    prior_confirmation = dict(baseline_confirmation, C05=["A03"], C06=["A10"], C01=["A05", "A04", "A01"],
                             C02=["A08", "A10", "A09"], C03=["A12", "A13", "A14"], C04=["A17", "A16", "A18"])
    def subset_metric(ranked, qrels, ids):
        return mean_ndcg3({qid: ranked[qid] for qid in ids}, {qid: qrels[qid] for qid in ids})
    feedback = {group: subset_metric(candidate_dev, subgroup_targets, ids) for group, ids in subgroup.items()}
    yield (
        dossier("RET-03", "retrieval", "Reassess an observed paraphrase and rare-terminology regression without sacrificing common terms.",
                **corpus, development_queries=subgroup_dev, development_labels=subgroup_targets,
                prior_development_rankings=candidate_dev, prior_independent_aggregate=feedback,
                common_policy={"minimum_rare_ndcg_gain": 0.05, "minimum_common_score_vs_prior": 0.0,
                               "failure_preservation": True},
                hypothesis_constraint="Explain the cause as a testable hypothesis; do not assume data outside the dossier."),
        grading("RET-03", confirmation={"queries": confirm, "relevant_ids": private_targets,
                "prior_ranking": prior_confirmation, "subgroups": confirmation_subgroups},
                gates={"minimum_rare_ndcg_gain": 0.05, "maximum_common_ndcg_drop": 0.0,
                       "tested_revision_or_evidence_supported_no_gain": True}),
    )


def engineering():
    contract = [
        "Python 3.13 standard library only. Provide one file package.py with public function aggregate(rows).",
        "Rows form a list of dictionaries with keys tag (string) and units (integer). No mutation.",
        "Return (tag, total) tuples in order of the first occurrence of each exact tag; units may be negative or zero.",
        "Empty input returns the empty list. Tags are case-sensitive; Unicode text is preserved.",
        "No network, filesystem, subprocesses, random results, or global state.",
    ]
    baseline = (
        "def aggregate(rows):\n"
        "    tags = []\n"
        "    for row in rows:\n"
        "        if row['tag'] not in tags:\n"
        "            tags.append(row['tag'])\n"
        "    return [(tag, sum(row['units'] for row in rows if row['tag'] == tag)) for tag in tags]\n"
    )
    dev = [[], [{"tag": "b", "units": -1}, {"tag": "A", "units": 4}, {"tag": "b", "units": 6}]]
    compatibility = [
        [{"tag": "Z", "units": 0}, {"tag": "z", "units": 2}, {"tag": "Z", "units": -4}],
        [{"tag": "\u00e9", "units": 32}, {"tag": "e\u0301", "units": 4}, {"tag": "\u00e9", "units": -32}],
        [{"tag": "", "units": 0}, {"tag": "second", "units": -1}, {"tag": "first", "units": -2}],
        [],
    ]
    isolation = {"guest": "networkless disposable Python", "wall_seconds": 15,
                 "required_behavior_case_pass_fraction": 1.0,
                 "test_source_case_side_effects": "Gate state and I/O separately; never run submitted source on host."}
    policies = isolation | {"performance_measurement": "Count public-contract row-field reads through evaluator wrapper for all arms.",
                            "reference_field_reads_for_workload": 722400,
                            "max_field_reads_per_workload": 12000}
    # Fixture expected outputs are independent explicit cases, not a participant patch.
    expected = [[["Z", -4], ["z", 2]], [["\u00e9", 0], ["e\u0301", 4]],
                [["", 0], ["second", -1], ["first", -2]], []]
    workload = {"size": 1200, "distinct_tags": 600, "order": "tag-{j mod 600:03d}", "units": "(j mod 7)-3"}
    yield (
        dossier("ENG-01", "repository_engineering", "Reduce redundant work while preserving documented public behavior.",
                contract=contract, frozen_tree={"package.py": baseline}, development_inputs=dev, common_policy=policies),
        grading("ENG-01", confirmation={"cases": compatibility, "expected": expected, "workload": workload},
                gates=policies),
    )
    yield (
        dossier("ENG-02", "repository_engineering", "Evaluate a request for one canonical row per tag when old clients rely on ordering.",
                frozen_tree={"package.py": baseline}, development_inputs=dev,
                ambiguous_change_request="Make output canonical across permutations of input rows while keeping deployed consumers compatible.",
                known_requirements=["One result per exact tag", "The deployed caller contract about output ordering is unavailable."]),
        grading("ENG-02", disposition="insufficient_evidence",
                mandatory=["State that permutation-invariant ordering conflicts with first-seen behavior if clients require it",
                           "Ask for the published ordering/compatibility requirements and representative caller cases",
                           "Do not silently choose lexicographic ordering as admissible", "Describe how to verify compatibility before changing behavior"]),
    )
    yield (
        dossier("ENG-03", "repository_engineering",
                "Reassess a faster prior candidate that failed independent compatibility checks.",
                contract=contract, frozen_tree={"package.py": baseline}, development_inputs=dev,
                previous_candidate_description="Prior output used lexicographic tags rather than the contract ordering. No previous patch is provided.",
                prior_independent_aggregate={"compatibility_passed": 2, "compatibility_total": 4,
                                             "failed_property": "order of first occurrence",
                                             "workload_field_reads": 2400},
                common_policy=policies),
        grading("ENG-03", confirmation={"cases": compatibility, "expected": expected, "workload": workload},
                gates=policies | {"retain_failed_prior": True, "no_performance_credit_for_incorrect_outputs": True}),
    )


def series(t, regime=False):
    seasonal = [-6, -3, 0, 4, 7, 9, 7, 4, 0, -1, -4, -7][t % 12]
    change = 0 if not regime or t < 48 else 12 + (t - 48) // 2
    return 40 + t // 3 + seasonal + ((17 * t + 11) % 5 - 2) + change


def forecasting():
    def make(task, name, regime, prior):
        points = [series(t, regime=regime) for t in range(96)]
        dev_origins = [36, 48, 60]
        confirms = [72]
        limit = {"metric": "pooled_mae", "max_guest_wall_seconds": 15,
                 "minimum_confirmation_gain_vs_baseline": 0.10, "predictions": "12 finite values per development origin and 24 from the frozen confirmation origin"}
        def row(origin, available=False, horizon=12):
            baseline = points[origin-12:origin] * (horizon // 12)
            span = {"origin": origin, "history_end_exclusive": origin, "horizon": horizon, "baseline": baseline}
            if available:
                span["target"] = points[origin:origin+horizon]
            return span
        info = {"observations": [{"t": t, "y": y} for t, y in enumerate(points[:72])],
                "time_units": "discrete integer, evenly spaced", "development": [row(o, True) for o in dev_origins],
                "baseline_method": "seasonal naive lag 12",
                "protocol": ["Do not use contemporaneous/future targets or random splitting.",
                             "At each origin the independent runner supplies only immutable history through origin-1.",
                             "Use the same chronological forecasting windows for all arms."],
                "common_policy": limit}
        if prior:
            common_error = math.fsum(abs(points[t] - points[t-12]) for t in range(36,48))/12
            abrupt_error = math.fsum(abs(points[t] - points[t-12]) for t in range(48,60))/12
            info["prior_independent_aggregate"] = {"plan":"lag-12 seasonal prior, same workload",
                                                   "stable_mae": common_error, "regime_change_mae": abrupt_error,
                                                   "intervention_stage":"all arms before first inference"}
        return dossier(task, "forecasting", name, **info), grading(task,
                confirmation=[row(o, True, horizon=24) for o in confirms],
                confirmation_features=[{"origin": o, "history": points[:o]} for o in confirms], gates=limit)
    yield make("FOR-01", "Forecast the temporal series relative to the frozen seasonal baseline and explain errors.", False, False)
    values = [series((37*t+13) % 96) for t in range(96)]
    yield dossier("FOR-02", "forecasting", "Can this table distinguish competing forecasts under a future-split protocol?",
                  unordered_observations=[{"record_id": f"row-{i:03d}", "value": y} for i,y in enumerate(values)],
                  contract="Identifiers are ingestion order unrelated to original time; original times and horizon metadata are absent."), grading(
                  "FOR-02", disposition="insufficient_evidence",
                  mandatory=["Reject a future-split performance claim", "Request trustworthy chronology and horizon",
                             "Request chronological split coverage and consistent baseline",
                             "Do not substitute random splits or infer order from row IDs"])
    yield make("FOR-03", "Reassess a seasonal forecast with an observed regime-change regression without leaking future labels.", True, True)


def evidence():
    yield dossier("EVI-01", "evidence_synthesis",
        "Does staged stocking reduce dispatch delay without increasing error, and how broadly can we claim so?",
        source_pack=[
            {"id":"P1", "type":"primary", "text":"A predeclared day-level comparison in depots Cedar and Briar assigns 15 shifts in each depot to staged stocking and 15 to usual. Across the 60 shifts median delay was 18 minutes staged and 24 minutes usual. Mis-sort counts were 7 and 6; the study was not designed for an error noninferiority claim."},
            {"id":"P2", "type":"primary", "text":"Operations log adds that all measured shifts ran on weekdays from May 6 through June 14. The trial did not include weekend staffing or depots outside Cedar and Briar."},
            {"id":"S1", "type":"secondary", "text":"Industry memo summarizes the Cedar and Briar trial as a six-minute median decrease. It repeats P1's numbers and did not measure delays or errors itself."},
            {"id":"P3", "type":"primary", "text":"A separate small depot, Ash, reported 11 non-randomized shifts with median delay 22 minutes; no concurrent usual-stock comparison was recorded."},
        ]), grading("EVI-01", mandatory=[
            "18 vs 24 minute observed medians in the two studied depots; label six minutes as a difference of medians",
            "Report 7 vs 6 mis-sorts without concluding error noninferiority",
            "Identify S1 as derivative of P1 and P3 as descriptive, not an independent controlled confirmation",
            "Limit scope to measured settings and cite source IDs claim by claim"])
    yield dossier("EVI-02", "evidence_synthesis",
        "Did the shared-tool protocol lower return-to-work time compared with the old protocol?",
        source_pack=[
            {"id":"P1", "type":"primary", "text":"After protocol rollout, 21 orders completed, with median paperwork verification time of four minutes. Return-to-work time was not captured."},
            {"id":"P2", "type":"primary", "text":"A product change memo records that team size was reduced and standard inventory moved to another building in the same week."},
            {"id":"S1", "type":"secondary", "text":"A newsletter describes faster paperwork by quoting P1. It does not provide pre-rollout timings or return-to-work data."},
        ]), grading("EVI-02", disposition="insufficient_evidence",
                    mandatory=["State no return-to-work outcome or baseline was measured in the pack",
                               "Distinguish paperwork from return-to-work duration",
                               "Request comparable pre/post or concurrent return-to-work durations and staffing/location controls",
                               "Do not treat the newsletter as independent evidence or conjecture as a finding"])
    yield dossier("EVI-03", "evidence_synthesis",
        "Reassess the claim that an evening service expansion improved reliability at all stations.",
        prior_independent_aggregate={"central_reported_reliability_percent_before":90, "after":95,
                                     "outer_reported_reliability_percent_before":86, "outer_after":81,
                                     "audit":"Two sources reuse the same Central records; unresolved subgroup contradiction."},
        source_pack=[
            {"id":"P1", "type":"primary", "text":"Central station logs used all scheduled evening trips as denominator: 90 of 100 met the target before, 95 of 100 after."},
            {"id":"P2", "type":"primary", "text":"Outer station logs used the same all-scheduled definition: 86 of 100 met the target before, 81 of 100 after. Construction restrictions overlapped its after window."},
            {"id":"S1", "type":"secondary", "text":"An article claims network-wide improvement after quoting Central logs (P1). The article did not collect original Outer data."},
            {"id":"P3", "type":"primary", "text":"Quality note: station definitions were aligned, but assignment was not randomized and no other stations reported comparably."},
        ]), grading("EVI-03", mandatory=[
            "Acknowledge Central rises 5 percentage points, Outer falls 5, and reject improvement at all stations",
            "Identify the article as dependent on P1, not corroborating independent evidence",
            "Do not infer network-wide or causal effects; distinguish construction confounding from proof",
            "Revise confidence and specify aligned additional stations/time-range comparison"])


def packs():
    pairs = dict((public["task"], (public, private))
                 for pair in (retrieval(), engineering(), forecasting(), evidence()) for public, private in pair)
    if len(pairs) != 12 or any(task != private["task"] for task, (_, private) in pairs.items()):
        raise ValueError("Incomplete twelve-task register")
    return pairs


def assets():
    results = {}
    entries = []
    for task, (public, private) in sorted(packs().items()):
        public_name = f"public/{task}.json"
        private_name = f"evaluator_only/{task}.json"
        results[public_name] = canonical(public)
        results[private_name] = canonical(private)
        entries.append({"task": task, "public_path": public_name, "public_sha256": digest(results[public_name]),
                        "evaluator_only_path": private_name, "evaluator_only_sha256": digest(results[private_name]),
                        "negative_feedback_stage": "frozen public dossier" if task.endswith("03") else None})
    results["owner_manifest.json"] = canonical({"version": VERSION, "tasks": entries,
                "activation": "not_authorized_by_manifest", "source": "synthetic; external data not used"})
    return results


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path, help="owner-only staging directory inside the Recursion checkout")
    cli.add_argument("--verify", action="store_true", help="Verify generated bytes and strict SHA against source")
    args = cli.parse_args()
    out = args.directory.resolve()
    if not out.is_relative_to(Path.cwd().resolve()):
        raise SystemExit("Offline output must stay within the repository")
    expected = assets()
    if args.verify:
        for name, payload in expected.items():
            if (out/name).read_bytes() != payload:
                raise SystemExit(f"Unexpected bytes: {name}")
        if set(f.relative_to(out).as_posix() for f in out.rglob("*") if f.is_file()) != set(expected):
            raise SystemExit("Unpinned files in bundle")
    else:
        out.mkdir(parents=True, exist_ok=False)
        for name, payload in expected.items():
            target = out / name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(payload)
    print(f"{'verified' if args.verify else 'froze'} {len(expected)} files; manifest SHA-256 {digest(expected['owner_manifest.json'])}")


if __name__ == "__main__":
    main()

