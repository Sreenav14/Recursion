"""Keep explicit comparison targets separate from inferred loss functions."""
import re


def requires_selected_reference(objective: str, answers=None, constraints=None) -> bool:
    """Do not substitute a constant predictor for a requested comparison.

    A named reference needs separate selection and verification. A metric alone
    still permits a proposed constant baseline for an otherwise open task.
    """
    parts = [objective, *(constraints or ())]
    for item in answers or ():
        parts.append(item.get("answer") if isinstance(item, dict) else getattr(item, "answer", None))
    if any(not isinstance(value, str) for value in parts):
        return True
    text = "\n".join(parts)
    return bool(re.search(
        r"\b(?:compar(?:e[ds]?|ing|ison)\b[^.?!\n]{0,100}?\b(?:against|with|to)|versus|vs\.?|relative to)\s+"
        r"(?!(?:the |a )?(?:held[- ]out |test |validation |development )(?:data|set|observations|labels))\S"
        r"|\b(?:baseline|comparator|reference model)\s*(?:=|:|is\b|must\b|should\b)"
        r"|\b(?:as (?:the |a )?|seasonal |persistence |existing |provided |specified |previous )"
        r"(?:baseline|comparator|reference model)\b",
        text, re.IGNORECASE,
    ))
