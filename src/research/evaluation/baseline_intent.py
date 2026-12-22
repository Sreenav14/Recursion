"""Keep explicit comparison targets separate from inferred loss functions."""
import re

from .reference_manifests import SEASONAL_LAG, PERSISTENCE, POPULARITY, _ALLOWED_PERIOD_MAX


_REFERENCE_NOUN = r"(?:baseline|comparator|reference model)"
_TARGET_INTRO = re.compile(
    r"\b(?:compar(?:e[ds]?|ing|ison)\b[^.?!\n]{0,100}?\b(?:against|with|to)"
    r"|benchmark(?:s|ed|ing)?\b[^.?!\n]{0,100}?\s+against|versus|vs\.?|relative to"
    r"|beat|outperform|improve (?:on|over))\s+"
    r"(?!(?:the |a )?(?:held[- ]out |test |validation |development )(?:data|set|observations|labels)\b)(?=\S)"
    rf"|\b{_REFERENCE_NOUN}\s*(?:=|:|is\b|(?:must|should)\s+be\b)\s*",
    re.IGNORECASE,
)
_REFERENCE_DIRECTIVE = re.compile(
    rf"\b(?:use|choose|select|prefer|adopt|require)\s+([^.!?;\n]{{1,120}}?)"
    rf"\s+(?:(?:as|for)\s+(?:the |a |an )?)?{_REFERENCE_NOUN}\b",
    re.IGNORECASE,
)
# This suffix describes scoring, not fitting on a new subset or combining methods.
_SCORING_COHORT_SUFFIX = (
    r"(?: on (?:the )?(?:frozen (?:development (?:cohort|split|cases|observations|data)|observations)"
    r"|latest (?:[1-9][0-9]?|1[01][0-9]|120) (?:available )?months))?"
)
_REFERENCE_MENTION = re.compile(
    rf"\b(?:as (?:the |a |an )?|for (?:the |a |an )?|seasonal |persistence |existing |provided |specified |previous )"
    rf"{_REFERENCE_NOUN}\b",
    re.IGNORECASE,
)


_REFERENCE_METHOD = (
    r"(?:seasonal[- ]lag|(?:item |interaction |rating )counts?|item popularity|"
    r"baseline|comparator|reference(?: model)?|popularity|previous|persistence|"
    r"last (?:valid )?(?:training )?observation)"
)
_EXCLUDED_REFERENCE = re.compile(
    rf"\b(?:no|not|never|without|avoid|exclude|instead of|don['\u2019]t)\b[^.!?;\n]*\b{_REFERENCE_METHOD}\b"
    rf"|\b{_REFERENCE_METHOD}\b\s*(?:must|should|may|can)\s+not\s+(?:be\s+)?(?:use[ds]?|select(?:ed)?)\b",
    re.IGNORECASE,
)
_ALTERNATE_COMPARISON = re.compile(
    r"\binstead\s+(?:use|choose|select|prefer|adopt|require)\s+([^.!?;\n]{1,120}?)\s+for (?:the )?comparison\b",
    re.IGNORECASE,
)


def _comparison_text(objective, answers, constraints):
    parts = [objective, *(constraints or ())]
    for item in answers or ():
        parts.append(item.get("answer") if isinstance(item, dict) else getattr(item, "answer", None))
    return "\n".join(parts) if all(isinstance(value, str) for value in parts) else None


def _conditional_reference(text):
    # Match conditions governing the comparator, not an independent later
    # instruction about what to do after the measured comparison.
    for clause in re.split(r"[.!?;\n]", text):
        introductions = [match.start() for pattern in (_TARGET_INTRO, _REFERENCE_DIRECTIVE, _ALTERNATE_COMPARISON)
                         if (match := pattern.search(clause)) is not None]
        if introductions and re.search(r"\b(?:if|unless|when|provided that|in case)\b",
                                      clause[:min(introductions)], re.IGNORECASE):
            return True
        for pattern in (_REFERENCE_DIRECTIVE, _ALTERNATE_COMPARISON):
            for match in pattern.finditer(clause):
                tail = clause[match.end():].lstrip(" ,:")
                if re.match(r"^(?:(?:and|but)\s+only\s+|only\s+)?"
                            r"(?:if|unless|when|provided that|in case|once)\b", tail, re.IGNORECASE):
                    return True
    return False


def requires_selected_reference(objective: str, answers=None, constraints=None) -> bool:
    """Keep an explicit comparator separate from an inferred reference."""
    text = _comparison_text(objective, answers, constraints)
    if text is None or _EXCLUDED_REFERENCE.search(text) or _conditional_reference(text):
        return True
    targets = _explicit_targets(text)
    if _REFERENCE_MENTION.search(text):
        return True
    return bool(targets) and not _canonical_training_median(text, targets)


def _canonical_training_median(text, targets):
    """A proven importer recipe may satisfy this exact constant MAE comparator.

    This recognizes intent only. The existing caller must still obtain a
    trusted, dataset-version-bound scalar receipt and independent approval.
    """
    if (not re.search(r"\b(?:mae|mean absolute error)\b", text, re.I)
            or re.search(r"\b(?:rmse|root mean square(?:d)? error|ndcg|recall)\b", text, re.I)
            or re.search(r"\b(?:no|not|never|without|avoid|exclude|instead of)\b[^.!?\n]*\bmedian\b", text, re.I)):
        return False
    return all(re.fullmatch(
        rf"(?:the |a |an )?(?:(?:already )?approved CPU[- ]only Python runtime,\s*)?"
        rf"(?:(?:already )?approved |frozen |existing )*(?:constant )?"
        rf"(?:training[- ]target median|training[- ]only median|training[- ]set[- ]median|median of (?:the )?training targets)"
        rf"(?: {_REFERENCE_NOUN})?"
        r"(?: (?:using|by) (?:independently scor(?:ed|ing) )?(?:mae|mean absolute error)"
        r"(?: on (?:the )?(?:(?:frozen |held[- ]out |unseen )?(?:development|validation)"
        r" (?:cohort|records|cases|data|set)|same (?:[1-9][0-9]{0,2}|1000) "
        r"(?:development|validation) (?:records|cases)))?)?",
        target.strip(), re.I) is not None for target in targets)


def _explicit_targets(text):
    targets = []
    for directive in (_REFERENCE_DIRECTIVE, _ALTERNATE_COMPARISON):
        for match in directive.finditer(text):
            tail = re.split(r"[.!?\n;]", text[match.end():], maxsplit=1)[0].lstrip(" ,:")
            # Keep attached modifiers after "as the baseline"; dropping them
            # would turn a modified comparator into an unqualified built-in.
            # A separate reporting instruction does not alter the comparator.
            qualified = re.match(
                r"^(?:on|using|over|from|with|by|for|after|before|when|if|unless|but|"
                r"trained|fitted|adjusted|weighted|smoothed|restricted|limited|excluding|including)\b",
                tail, re.I)
            targets.append(" ".join(filter(None, (match[1], tail if qualified else ""))))
    for match in _TARGET_INTRO.finditer(text):
        tail = text[match.end():].lstrip()
        clause = re.split(r"[.!?\n;]", tail, maxsplit=1)[0]
        # A request to choose suitable comparisons names no specific method.
        # Keep lists, named comparators and explicit qualifications unresolved.
        if re.fullmatch(rf"(?:a |an )?(?:suitable|appropriate|relevant|reasonable) {_REFERENCE_NOUN}s?"
                        r"(?:,\s+and\s+(?:iteratively\s+)?(?:improve|refine|report|evaluate|document)\b.*)?",
                        clause.strip(), re.I):
            continue
        # "Simple training-only" constrains fit provenance, not the algorithm.
        # Allow only a bounded scoring clause, not an unrestricted "using ..."
        # tail that could name a model or additional training restriction.
        if re.fullmatch(rf"(?:a |an |the )?(?:simple )?training[- ]only {_REFERENCE_NOUN}"
                        r"(?: (?:using|by) (?:independently scored )?(?:mae|rmse|mean absolute error|root mean square error)"
                        r"(?: on (?:unseen |held[- ]out )?(?:development|validation) (?:records|data|cases|set))?"
                        r"(?:, keeping (?:complete )?(?:[a-z][a-z-]{0,23} ){0,2}groups separate across training and development)?)?",
                        clause.strip(), re.I):
            continue
        targets.append(clause)
    return targets


def generated_reference_intent(objective: str, answers=None, constraints=None, *, ranking: bool):
    """Resolve a narrow supported comparator or leave an explicit choice unresolved."""
    text = _comparison_text(objective, answers, constraints)
    if text is None or _EXCLUDED_REFERENCE.search(text) or _conditional_reference(text):
        return None
    targets = _explicit_targets(text)
    if not targets:
        return (POPULARITY, None) if ranking and not _REFERENCE_MENTION.search(text) else None
    allowed = (
        (r"(?:training(?:[- ]only)? )?(?:item )?popularity(?:[- ]based)?(?: (?:baseline|ranker|comparator))?",
         POPULARITY, None),
        (r"(?:same month (?:of |in |from )?(?:the )?(?:previous|prior|last) year|"
         r"(?:previous|prior|last)[- ]year(?:['’]s)? same month)",
         SEASONAL_LAG, 12),
        (r"(?:last (?:training )?observation|most recent training observation|last observed training value)",
         PERSISTENCE, None),
    )
    selected = set()
    for target in targets:
        clause = re.sub(r"^(?:the |a |an )", "", target.strip(), flags=re.IGNORECASE)
        choice = next(
            ((method, period) for target, method, period in allowed
             if (method == POPULARITY) == ranking
             and re.fullmatch(target + _SCORING_COHORT_SUFFIX, clause.strip(), re.IGNORECASE)),
            None,
        )
        if (choice is None and not ranking
                and re.fullmatch(r"constant persistence using (?:the )?last valid training observation", clause, re.I)):
            # Frozen training rows were already validated; this is the
            # canonical last-observation recipe, not a new filter or method.
            choice = PERSISTENCE, None
        if choice is None and not ranking:
            seasonal = re.fullmatch(
                r"([1-9][0-9]{0,2})[- ]months? seasonal lag"
                + _SCORING_COHORT_SUFFIX, clause.strip(), re.I)
            if seasonal is not None:
                period = int(seasonal.group(1))
                if period <= _ALLOWED_PERIOD_MAX:
                    choice = SEASONAL_LAG, period
        if choice is None:
            return None
        selected.add(choice)
    return next(iter(selected)) if len(selected) == 1 else None
