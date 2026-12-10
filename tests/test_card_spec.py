"""M3 tests use the actual M0 aggregator, compiler and HTTP pipeline."""
from datetime import datetime, timedelta

import pytest
from app.contracts import NightState
from app.compiler import local_compile, validate_ast
from app.features import feature
from app.keywords import FEATURES, FUTURE_FEATURES, STAGE1, STAGE3
from app.feature_batches.card import CARD_NAMES
from test_nightwatch import client, event, rules, send, start, transfer, CUSTOMER

NOW = datetime.fromisoformat("2026-12-10T23:30:00+06:00")


def card(offset=0, amount=100, card_id="K1", **extra):
    return dict(type="CARD_TXN", card_id=card_id, amount=amount,
                ts=(NOW+timedelta(seconds=offset)).isoformat(), **extra)


@pytest.mark.parametrize("name,window,aggregate,include_current", [
    ("card_cnt_5m", 5, "count", False),
    ("card_count_10m", 10, "count", False),
    ("card_txn_15m", 15, "count", False),
    ("card_30m", 30, "count", False),
    ("card_max_120m", 120, "max", True),
    ("card_max_30m", 30, "max", False),
    ("small_card_10m", 10, "count", False),
])
def test_card_registry_and_exact_boundaries(name, window, aggregate, include_current):
    key = "f."+name
    spec = FEATURES[key]
    assert (spec.key, spec.types, spec.window, spec.aggregate, spec.include_current) == (
        "card_id", frozenset({"CARD_TXN"}), window, aggregate, include_current)
    if name == "small_card_10m":
        assert (spec.filter_key,spec.filter_op,spec.filter_value) == ("amount","lte",100)
    else:
        assert spec.filter_key is None
    st = NightState("s", {})
    st.history = [card(-window*60-1, 9999), card(-window*60, 100),
                  card(-1, 50), card(-1, 99, "K2"),
                  {**card(-1, 99), "type": "TRANSFER"}]
    now = card(amount=200)
    expected = (200 if include_current else 100) if aggregate == "max" else 2
    assert feature(key, st, now) == expected
    assert feature(key, NightState("other", {}), now) == (
        200 if include_current else None if aggregate == "max" else 0)
    assert feature(key, st, {"type":"TRANSFER","ts":now["ts"]}) is None


def test_card_features_together():
    st = NightState("s", {})
    st.history = [card(-600,100), card(-240,101), card(-120,50),
                  card(-60,999,"other"), {**card(-30,100),"type":"BILL_PAY"}]
    now = card(amount=1000)
    assert {key:feature(key,st,now) for key in STAGE3} == {
        "f.card_cnt_5m":2, "f.card_count_10m":3, "f.card_txn_15m":3,
        "f.card_30m":3, "f.card_max_120m":1000, "f.card_max_30m":101,
        "f.small_card_10m":2}
    assert STAGE3 == {"f."+name for name in CARD_NAMES}
    assert len(STAGE3) == 7 and not STAGE3 & STAGE1
    assert not set(CARD_NAMES) & FUTURE_FEATURES


@pytest.mark.parametrize("phrase,key,op,value", [
    ("the number of card payments on this card in the last 5 minutes is at least 2","f.card_cnt_5m","gte",2),
    ("the count of card transactions on the same card in the previous 10 minutes is more than 3","f.card_count_10m","gt",3),
    ("the number of card charges on that card in the 15 minutes before this event is at least 4","f.card_txn_15m","gte",4),
    ("the number of card payments on the current card in the last 30 minutes is no more than 5","f.card_30m","lte",5),
    ("the maximum amount of card payments on the same card in the last 120 minutes including this payment is at least 5000","f.card_max_120m","gte",5000),
    ("the largest amount of card payments on this card in the last 30 minutes is less than 4000","f.card_max_30m","lt",4000),
    ("the number of card payments of 100 Taka or less on this card in the last 10 minutes is at least 3","f.small_card_10m","gte",3),
    ("the number of card charges of no more than 100 Taka on this card in the last 10 minutes is more than 2","f.small_card_10m","gt",2),
    ("the count of small card payments on the same card in the last 10 minutes is at least 3","f.small_card_10m","gte",3),
    ("the number of card payments on this card in the last 17 minutes is at least 2","unknown.card_count_17m","gte",2),
    ("the number of card payments of 200 Taka or less on this card in the last 10 minutes is at least 2","unknown.card_filtered_count_10m","gte",2),
    ("the maximum amount of card payments on this card in the last 120 minutes excluding this payment is at least 2","unknown.card_max_120m","gte",2),
    ("the count of card payments on this card in the last 5 minutes including this payment is at least 2","unknown.card_count_5m","gte",2),
    ("the amount is at least 1000","event.amount","gte",1000),
    ("the merchant country equals \"BD\"","event.merchant.country","eq","BD"),
    ("the entry mode is online","event.entry_mode","eq","ONLINE"),
])
def test_card_compiler(phrase,key,op,value):
    ast=validate_ast(local_compile("If "+phrase+", hold it as card testing and keep checking the rest."))
    assert ast["when"] == {"fact":key,"op":op,"value":value}
    assert ast["then"]["reason"] == "CARD_TESTING"


def card_event(seq, seconds, amount=100, card_id="K1", sid="S-test"):
    return event(seq,"CARD_TXN",sid,seconds,customer=CUSTOMER,account_id="A-113",
                 amount=amount,card_id=card_id,merchant={"id":"M","category":"RETAIL","country":"BD"},
                 entry_mode="ONLINE")


@pytest.mark.asyncio
async def test_card_http_history_update_decline_duplicate_and_isolation():
    small_rule = ("If the number of card payments of 100 Taka or less on this card "
                  "in the last 10 minutes is at least 2, hold it as card testing and keep checking the rest.")
    deny_rule = ("If the amount is at least 100, decline it as card testing and keep checking the rest.")
    async with client() as c:
        assert (await send(c,start(r=rules(deny_rule))))[0] == 200
        first=card_event(2,10,100)
        status,b=await send(c,first)
        assert status==200 and b["decision"]=="DECLINE" and b["balance_after"]==80000
        assert await send(c,first)==(status,b)
        assert (await send(c,card_event(3,20,50)))[1]["balance_after"]==79950
        assert (await send(c,card_event(4,30,99,"K2")))[1]["balance_after"]==79851
        assert (await send(c,event(5,"RULES_UPDATE",seconds=40,rules=rules(small_rule))))[0]==200
        status,b=await send(c,card_event(6,50,1000))
        assert status==200 and b["decision"]=="HOLD" and b["balance_after"]==78851
        assert b["facts"]=={"f.small_card_10m":2} and b["reason_codes"]==["CARD_TESTING"]
        assert b["matched_rules"]==["R0"] and not b["actions"]
        status,b=await send(c,card_event(7,60,1000,"K2"))
        assert status==200 and b["decision"]=="APPROVE" and b["facts"]=={"f.small_card_10m":1}
        status,b=await send(c,transfer(8,seconds=70,amount=100))
        assert status==200 and b["decision"]=="APPROVE" and b["facts"]=={"f.small_card_10m":None}
        assert (await send(c,start("other",r=rules(small_rule))))[0]==200
        status,b=await send(c,card_event(2,50,1000,sid="other"))
        assert status==200 and b["decision"]=="APPROVE" and b["facts"]=={"f.small_card_10m":0}
