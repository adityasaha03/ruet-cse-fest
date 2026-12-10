"""M3 registry definitions and narrow local English phrase linking."""
import re


CARD_NAMES = (
    "card_cnt_5m", "card_count_10m", "card_txn_15m", "card_30m",
    "card_max_120m", "card_max_30m", "small_card_10m",
)


def register_card_features(add):
    """Use M0's shared registry; no independent aggregation engine."""
    for name, window in zip(CARD_NAMES[:4], (5, 10, 15, 30)):
        add(name, "card_id", "CARD_TXN", window)
    add("card_max_120m", "card_id", "CARD_TXN", 120, "max", include_current=True)
    add("card_max_30m", "card_id", "CARD_TXN", 30, "max")
    add("small_card_10m", "card_id", "CARD_TXN", 10,
        filter_key="amount", filter_op="lte", filter_value=100)


_ACTIVITY = re.compile(r"\bcard (?:payments?|transactions?|charges?|purchases?)\b")
_GROUP = re.compile(r"\b(?:same|this|that|current|the) card\b|\bcard's\b|\bper card\b")
_MAX = re.compile(r"\b(?:maximum|largest|highest|biggest)\b")
_COUNT = re.compile(r"\b(?:number of|count of|count|how many)\b")
_INCLUDE = re.compile(r"\b(?:including|counting|with) (?:the )?(?:current|this) (?:event|payment|transaction|charge|purchase|card payment|card transaction)\b")
_EXCLUDE = re.compile(r"\b(?:excluding|not including|without) (?:the )?(?:current|this) (?:event|payment|transaction|charge|purchase|card payment|card transaction)\b")
# Restrict amount-filter recognition to descriptive phrases, not the rule threshold.
_FILTER = re.compile(
    r"\b(?:of|with an amount of|worth)\s+(?:(?P<op>at most|no more than|less than|at least|more than)\s+)?"
    r"(?P<amount>\d+)\s*taka(?:\s+(?P<suffix>or less|or more))?\b"
)
_SMALL = re.compile(r"\b(?:small|low-value|low value) card (?:payments?|transactions?|charges?|purchases?)\b")


def card_amount_filter(s):
    if not (_ACTIVITY.search(s) and _GROUP.search(s)):
        return None
    return _FILTER.search(s)


def card_threshold_text(s):
    """Exclude a descriptive fixed amount filter from rule threshold extraction."""
    match = card_amount_filter(s)
    if match:
        return s[:match.start()] + " " + s[match.end():]
    return s


def link_card_fact(s, window):
    """Return an exact historical key; defer unsupported paraphrases to fallback."""
    if window is None or not _ACTIVITY.search(s) or not _GROUP.search(s):
        return None
    excluded = bool(_EXCLUDE.search(s))
    included = bool(_INCLUDE.search(s)) and not excluded
    # Do not reinterpret an explicit alternative filter as the ordinary count.
    amount_filter = card_amount_filter(s)
    small = bool(_SMALL.search(s) or amount_filter)
    if small:
        if not _COUNT.search(s) or _MAX.search(s):
            return None
        if amount_filter:
            fixed = (int(amount_filter["amount"]) == 100 and
                     ((amount_filter["op"] in ("at most", "no more than") and not amount_filter["suffix"])
                      or (amount_filter["op"] is None and amount_filter["suffix"] == "or less")))
            if not fixed:
                return f"unknown.card_filtered_count_{window}m"
        elif not _SMALL.search(s):
            return None
        return "f.small_card_10m" if window == 10 and not included else f"unknown.small_card_{window}m"
    if _MAX.search(s):
        if window == 120 and not excluded:
            return "f.card_max_120m"
        if window == 30 and not included:
            return "f.card_max_30m"
        return f"unknown.card_max_{window}m"
    if _COUNT.search(s):
        names = {5: "card_cnt_5m", 10: "card_count_10m", 15: "card_txn_15m", 30: "card_30m"}
        return "f." + names[window] if window in names and not included else f"unknown.card_count_{window}m"
    return None
