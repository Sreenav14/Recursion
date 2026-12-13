"""Keep explicit comparison targets separate from inferred loss functions."""
import re

from .reference_manifests import SEASONAL_LAG, PERSISTENCE, POPULARITY, _ALLOWED_PERIOD_MAX


_COMPARISON = re.compile(
    r"\b(?:compar(?:e[ds]?|ing|ison)\b[^.?!\n]{0,100}?\b(?:against|with|to)|versus|vs\.?|relative to)\s+"
    r"(?!(?:the |a )?(?:held[- ]out |test |validation |development )(?:data|set|observations|labels))(?=\S)"
    r"|\b(?:baseline|comparator|reference model)\s*(?:=|:|is\b|must\b|should\b)\s*"
    r"|\b(?:as (?:the |a )?|seasonal |persistence |existing |provided |specified |previous )"
    r"(?:baseline|comparator|reference model)\b",
    re.IGNORECASE,
)


def _comparison_text(objective, answers, constraints):
    parts = [objective, *(constraints or ())]
    for item in answers or ():
        parts.append(item.get("answer") if isinstance(item, dict) else getattr(item, "answer", None))
    return "\n".join(parts) if all(isinstance(value, str) for value in parts) else None


def requires_selected_reference(objective: str, answers=None, constraints=None) -> bool:
    """Keep an explicit comparator separate from an inferred reference."""
    text = _comparison_text(objective, answers, constraints)
    return text is None or _COMPARISON.search(text) is not None


def generated_reference_intent(objective: str, answers=None, constraints=None, *, ranking: bool):
    """Resolve a narrow supported comparator or leave an explicit choice unresolved."""
    text = _comparison_text(objective, answers, constraints)
    if text is None:
        return None
    if re.search(r"\b(?:no|not|never|without|avoid|exclude|instead of)\b[^.!?\n]*"
                 r"\b(?:baseline|comparator|reference|popularity|previous|last observation)\b", text, re.IGNORECASE):
        return None
    matches = list(_COMPARISON.finditer(text))
    if not matches:
        return (POPULARITY, None) if ranking else None
    allowed = (
        (r"(?:training(?:[- ]only)? )?(?:item )?popularity(?:[- ]based)?(?: (?:baseline|ranker|comparator))?",
         POPULARITY, None),
        (r"(?:same month (?:of|in) (?:the )?(?:previous|prior) year|(?:previous|prior)[- ]year same month)",
         SEASONAL_LAG, 12),
        (r"(?:last (?:training )?observation|most recent training observation|last observed training value)",
         PERSISTENCE, None),
    )
    selected = set()
    for match in matches:
        tail = text[match.end():].lstrip()
        clause = re.split(r"[.!?\n;]", tail, maxsplit=1)[0]
        clause = re.sub(r"^(?:the |a |an )", "", clause, flags=re.IGNORECASE)
        choice = next(
            ((method, period) for target, method, period in allowed
             if (method == POPULARITY) == ranking
             and re.fullmatch(target + r"(?: (?:on|using|as) (?!.*\b(?:or|versus|vs\.?|against)\b).+)?",
                              clause.strip(), re.IGNORECASE)),
            None,
        )
        if choice is None and not ranking:
            seasonal = re.fullmatch(
                r"([1-9][0-9]{0,2})[- ]months? seasonal lag"
                r"(?: (?:on|using|as) (?!.*\b(?:or|versus|vs\.?|against)\b).+)?",
                clause.strip(), re.I)
            if seasonal is not None:
                period = int(seasonal.group(1))
                if period <= _ALLOWED_PERIOD_MAX:
                    choice = SEASONAL_LAG, period
        if choice is None:
            return None
        selected.add(choice)
    return next(iter(selected)) if len(selected) == 1 else None
