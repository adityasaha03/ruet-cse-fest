"""M3 card feature metadata; adapt to the shared FeatureSpec at integration.

No independent history engine: M0 owns filtering by time, group and event type,
current-event inclusion and aggregation. group_path is relative to the event.
"""


def small_card_amount(event):
    """The fixed rule-language filter; not a fraud decision threshold."""
    amount = event.get("amount")
    return type(amount) is int and 0 < amount <= 100


def _spec(key, minutes, aggregate="count", include_current=False, predicate=None):
    return {
        "key": key,
        "group_path": "card_id",
        "event_types": ("CARD_TXN",),
        "window_minutes": minutes,
        "include_current": include_current,
        "filter": predicate,
        "aggregate": aggregate,
        "value_path": "amount" if aggregate == "max" else None,
        "empty_value": None if aggregate == "max" else 0,
    }


CARD_FEATURE_SPECS = (
    _spec("f.card_cnt_5m", 5),
    _spec("f.card_count_10m", 10),
    _spec("f.card_txn_15m", 15),
    _spec("f.card_30m", 30),
    _spec("f.card_max_120m", 120, "max", include_current=True),
    _spec("f.card_max_30m", 30, "max"),
    _spec("f.small_card_10m", 10, predicate=small_card_amount),
)
