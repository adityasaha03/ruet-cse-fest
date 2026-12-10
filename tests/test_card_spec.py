"""Independent M3 metadata tests, not a replacement for engine acceptance."""
import pytest

from app.feature_batches.card import CARD_FEATURE_SPECS, small_card_amount


@pytest.mark.parametrize("key,window,agg,current,value,empty", [
    ("f.card_cnt_5m", 5, "count", False, None, 0),
    ("f.card_count_10m", 10, "count", False, None, 0),
    ("f.card_txn_15m", 15, "count", False, None, 0),
    ("f.card_30m", 30, "count", False, None, 0),
    ("f.card_max_120m", 120, "max", True, "amount", None),
    ("f.card_max_30m", 30, "max", False, "amount", None),
    ("f.small_card_10m", 10, "count", False, None, 0),
])
def test_card_metadata(key, window, agg, current, value, empty):
    spec, = [s for s in CARD_FEATURE_SPECS if s["key"] == key]
    assert spec == dict(key=key, group_path="card_id", event_types=("CARD_TXN",),
                        window_minutes=window, aggregate=agg, include_current=current,
                        value_path=value, empty_value=empty,
                        filter=small_card_amount if key == "f.small_card_10m" else None)


def test_exact_registry_size():
    assert len(CARD_FEATURE_SPECS) == 7


@pytest.mark.parametrize("event,expected", [
    ({"amount": 1}, True), ({"amount": 99}, True), ({"amount": 100}, True),
    ({"amount": 101}, False), ({"amount": 0}, False), ({"amount": -1}, False),
    ({"amount": True}, False), ({"amount": 100.0}, False),
    ({"amount": "100"}, False), ({"amount": None}, False), ({}, False),
])
def test_small_card_filter(event, expected):
    assert small_card_amount(event) is expected
