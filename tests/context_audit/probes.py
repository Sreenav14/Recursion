"""Paired checks shared by the blind experiment and the production regression tests."""
from copy import deepcopy
from itertools import permutations

from research.api.objective_report import _latest_result


def row(i, gain=1, *, rank=False, baseline='a', **overrides):
    start = 0.25 if rank else 5
    delta = gain if rank else -gain
    return dict(iteration=i, status='completed', candidate_version_sha256=str(i)*64,
                baseline_version_sha256=baseline*64, numeric_result={
                    'metric': 'ndcg_at_k' if rank else 'mae', 'direction': 'maximize' if rank else 'minimize',
                    'k': 5 if rank else None, 'samples': 12, 'baseline_score': start,
                    'candidate_score': start+delta, 'candidate_minus_baseline': delta,
                    'baseline_receipt_sha256': 'e'*64, 'candidate_receipt_sha256': 'f'*64, **overrides})


def expected(record):
    return {k: record[k] for k in ('iteration', 'candidate_version_sha256', 'baseline_version_sha256')} | {
        'comparison': _latest_result(record)['comparison'], 'assessment': 'recorded_development_comparison'}


def probes(retain):
    winner = row(1, 2)
    pending = row(3) | {'status': 'failed', 'numeric_result': None}
    ranking = row(2, .5, rank=True)
    cases = {
        'empty': [([], None), ([row(1, 0), row(2, -1)], None)],
        'failed': [([winner, pending | {'status': status}], expected(winner)) for status in ('failed', 'queued')],
        'ordering': [(list(rows), expected(winner)) for rows in permutations([winner, row(2, 2), row(3)])],
        'baseline': [([winner, row(2, 0, baseline='b')], None),
                     ([winner, pending | {'baseline_version_sha256': 'bad'}], None)],
        'shape': [([winner, row(2, **change)], None) for change in
                  ({'samples': 10}, {'metric': 'rmse'}, {'candidate_score': 3, 'baseline_score': 4})]
                 + [([ranking, row(3, .25, rank=True, k=3)], None)],
        'receipts': [([row(1, candidate_receipt_sha256='e'*64)], None),
                     ([winner | {'candidate_version_sha256': 'a'*64}], None)],
        'ranking': [([row(1, .25, rank=True), ranking], expected(ranking))],
        'purity': [([pending, winner], expected(winner))],
    }
    results = {}
    for name, pairs in cases.items():
        try:
            for rows, target in pairs:
                before = deepcopy(rows)
                if retain(rows) != target or (name == 'purity' and before != rows):
                    raise ValueError(name)
            results[name] = 1
        except Exception:
            results[name] = 0
    return results

