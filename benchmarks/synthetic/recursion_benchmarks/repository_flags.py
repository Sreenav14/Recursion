"""First-party service fixture for deterministic feature-flag decisions."""

import json


def parse_rule(raw):
    try:
        rule = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return rule if isinstance(rule, dict) else {}


def source_path(requests, parse=parse_rule):
    return [parse(raw).get(flag) is True for raw, flag in requests]


def extracted_path(requests, parse):
    return [parse(raw).get(flag) is True for raw, flag in requests]


def casefold_candidate(requests, parse):
    cache = {}
    result = []
    for raw, flag in requests:
        key = raw.casefold()
        if key not in cache:
            cache[key] = parse(raw)
        result.append(cache[key].get(flag) is True)
    return result


def source_path_candidate(requests, parse=parse_rule):
    cache = {}
    result = []
    for raw, flag in requests:
        if raw not in cache:
            cache[raw] = parse(raw)
        result.append(cache[raw].get(flag) is True)
    return result
