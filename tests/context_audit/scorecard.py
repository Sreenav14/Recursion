"""Recompute the registered decision from the public, unblinded measurements."""
from collections import defaultdict
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).parent
results = json.loads((ROOT / "results.json").read_bytes())
groups = defaultdict(list)
for trial in results:
    assert len(trial['checks']) == 8 and set(trial['checks'].values()) <= {0, 1}
    assert trial['judge'] in (0, 1, 2)
    assert trial['total'] == sum(trial['checks'].values()) + trial['judge']
    groups[trial['condition']].append(trial)
assert set(groups) == set("ABC") and all(len(g) == 3 for g in groups.values())
winner = 'C'
for name in 'CBA':
    group = groups[name]
    score = median(t['total'] for t in group)
    tokens = median(sum(step['input_tokens'] for step in t['usage']) for t in group)
    print(name, 'median', score, 'median input tokens', tokens)
    if score >= median(t['total'] for t in groups[winner]) + 2 and all(
            sum(t['checks'][key] for t in group) >= sum(t['checks'][key] for t in groups[winner])
            for key in group[0]['checks']):
        winner = name
print('Keep', winner)

