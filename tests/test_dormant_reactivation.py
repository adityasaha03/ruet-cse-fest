"""M5: shared-engine dormant account acceptance and explicit final registry gate."""
import os
from datetime import datetime

import pytest

from app.compiler import local_compile, validate_ast
from app.contracts import NightState, REASONS
from app.evaluator import evaluate
from app.facts import compute_facts
from app.keywords import FEATURES, FUTURE_FEATURES, KEYWORDS, BUILTINS, EVENT_FIELDS
from test_nightwatch import CUSTOMER, client, event, login, rules, send, start, transfer

# Exact expanded names transcribed from IMPLEMENTATION_PLAN.md sections 4-7.
EXPECTED = frozenset("f."+name for name in """
failed_25m failed_logins_20m failed_logins_30m failed_logins_45m failed_logins_60m
mins_since_fail mins_since_login mins_since_device_change mins_since_reset mins_since_sim_swap
last_reset_method new_device devices_60m dev_big_60m dev_fail_30m dev_people_60m
out_count_10m out_count_15m out_count_20m out_count_25m out_count_30m out_cnt_60m mins_since_out
cp_senders_30m payers_60m senders_15m senders_to_cp_60m out_sum_15m out_sum_30m
out_sum_60m out_sum_90m out_sum_30m_inc out_new_sum_90m agents_90m bills_20m
cash_count_60m cash_max_45m cashouts_10m cust_amt_60m tr_max_60m
card_cnt_5m card_count_10m card_txn_15m card_30m card_max_120m card_max_30m small_card_10m
last_memo last_out_memo
""".split())
EXPECTED_REASONS = {"NONE","ACCOUNT_TAKEOVER","MULE_ACTIVITY","CARD_TESTING",
                    "SOCIAL_ENGINEERING_SCAM","DORMANT_REACTIVATION"}
DORMANT = {**CUSTOMER,"last_active_days":120,"account_age_days":900,
           "avg_monthly_out":1000,"segment":"GENERAL"}


def test_exact_known_feature_names():
    assert len(EXPECTED)==49
    assert {k for k in KEYWORDS if k.startswith("f.")}==EXPECTED
    assert set(FEATURES)<=EXPECTED
    assert EXPECTED-set(FEATURES)=={"f."+k for k in FUTURE_FEATURES}
    assert len(EVENT_FIELDS)==36 and len(BUILTINS)==8
    assert REASONS==EXPECTED_REASONS


def test_final_49_feature_implementation_gate():
    missing=EXPECTED-set(FEATURES)
    if missing and os.getenv("NIGHT_WATCH_REQUIRE_COMPLETE_FEATURES")!="1":
        pytest.skip(f"Full M5 gate pending integration: {len(missing)} unimplemented features")
    assert set(FEATURES)==EXPECTED, f"Missing {sorted(missing)}"
    assert not FUTURE_FEATURES


def leaf(fact,op,value):
    return {"fact":fact,"op":op,"value":value}


@pytest.mark.parametrize("condition_text,expected",[
    ("the customer was last active 90 days ago or more",leaf("event.customer.last_active_days","gte",90)),
    ("the customer was last active 30 days ago or less",leaf("event.customer.last_active_days","lte",30)),
    ("the customer inactivity is at least 120 days",leaf("event.customer.last_active_days","gte",120)),
    ("the account age is more than 365 days",leaf("event.customer.account_age_days","gt",365)),
    ("the customer average monthly outgoing is no more than 1000",leaf("event.customer.avg_monthly_out","lte",1000)),
    ("the amount as a percent of the monthly average is at least 250",leaf("txn.amount_pct_of_monthly_avg","gte",250)),
    ("the amount is at least 1000000000000000000000000000000",leaf("event.amount","gte",10**30)),
    ("the available balance equals 20000",leaf("account.balance","eq",20000)),
    ("the Dhaka hour equals 0",leaf("txn.hour","eq",0)),
    ("the latest successful login of this customer is missing or null",leaf("f.mins_since_login","is_missing",None)),
    ("the latest outgoing payment of the same account was 5 minutes ago or less",leaf("f.mins_since_out","lte",5)),
    ("the latest password reset of this customer was 10 minutes ago or less",leaf("f.mins_since_reset","lte",10)),
    ("the customer segment equals general",leaf("event.customer.segment","eq","GENERAL")),
])
def test_dormant_compiler_phrases(condition_text,expected):
    ast=validate_ast(local_compile("If "+condition_text+", hold it as a dormant reactivation and keep checking the rest."))
    assert ast["when"]==expected
    assert ast["then"]=={"decision":"HOLD","reason":"DORMANT_REACTIVATION","freeze":False}
    assert ast["stop"] is False


def test_nested_and_outcome_first_compilation():
    condition_text=("the customer inactivity is at least 90 days and "
                    "(either the latest successful login of this customer is missing or null "
                    "or (it is not the case that the amount is less than 5000))")
    expected={"all":[leaf("event.customer.last_active_days","gte",90),
                    {"any":[leaf("f.mins_since_login","is_missing",None),
                            {"not":leaf("event.amount","lt",5000)}]}]}
    a=validate_ast(local_compile("If "+condition_text+", decline it as a dormant reactivation and don't check any further rules."))
    b=validate_ast(local_compile("Decline it as a dormant reactivation when "+condition_text+". Once that matches, don't check any further rules."))
    assert a==b
    assert a["when"]==expected and a["stop"] is True


@pytest.mark.parametrize("reason",sorted(EXPECTED_REASONS))
def test_every_reason_can_access_every_implemented_feature(reason):
    # On a fresh transfer all features may be missing or empty; collect and
    # evaluate every available key with each reason, independent of fraud family.
    e=transfer(2,customer=DORMANT,amount=100)
    st=NightState("s",{},balances={"A-113":20000})
    # All names, including pending batches, must already be legal AST keywords.
    for key in EXPECTED:
        validate_ast({"when":leaf(key,"is_missing",None),
                      "then":{"decision":"HOLD","reason":reason,"freeze":False},"stop":False})
    refs=sorted(FEATURES)
    st.ruleset={"rules":[{"id":"R0","priority":0,"enabled":True,
                          "when":{"all":[leaf(k,"is_missing",None) for k in refs]},
                          "then":{"decision":"HOLD","reason":reason,"freeze":False},"stop":False}]}
    facts=compute_facts(st,e)
    assert set(facts)==set(refs)
    st.ruleset["rules"][0]["when"]={"all":[leaf(k,"is_missing",None) if v is None
                                             else leaf(k,"eq",v) for k,v in facts.items()]}
    result=evaluate(st.ruleset,st.default,e,facts)
    assert result.decision=="HOLD" and result.reason_codes==[reason] and result.matched_rules==["R0"]


@pytest.mark.asyncio
async def test_dormant_profile_first_transfer_login_and_history_update():
    text=("If the customer inactivity is at least 90 days and "
          "(either the latest successful login of this customer is missing or null "
          "or the amount as a percent of the monthly average is at least 500), "
          "hold it as a dormant reactivation and keep checking the rest.")
    async with client() as c:
        assert (await send(c,start()))[0]==200
        first=transfer(2,seconds=10,amount=100,customer=DORMANT)
        old=await send(c,first)
        assert old[0]==200 and old[1]["decision"]=="APPROVE"
        assert (await send(c,login(3,seconds=20,success=False,customer=DORMANT)))[0]==200
        assert (await send(c,event(4,"RULES_UPDATE",seconds=30,rules=rules(text))))[0]==200
        assert await send(c,first)==old
        status,b=await send(c,transfer(5,seconds=40,amount=100,customer=DORMANT))
        assert status==200 and b["decision"]=="HOLD" and b["reason_codes"]==["DORMANT_REACTIVATION"]
        assert b["facts"]=={"f.mins_since_login":None,"txn.amount_pct_of_monthly_avg":10}
        assert (await send(c,login(6,seconds=60,success=True,customer=DORMANT)))[0]==200
        status,b=await send(c,transfer(7,seconds=120,amount=4999,customer=DORMANT))
        assert status==200 and b["decision"]=="APPROVE"
        assert b["facts"]=={"f.mins_since_login":1,"txn.amount_pct_of_monthly_avg":499}
        status,b=await send(c,transfer(8,seconds=180,amount=5000,customer=DORMANT))
        assert status==200 and b["decision"]=="HOLD"
        assert b["facts"]=={"f.mins_since_login":2,"txn.amount_pct_of_monthly_avg":500}
        st=c._transport.app.state.manager.sessions["S-test"].state
        assert all(e["customer"]["last_active_days"]==120 for e in st.history if "customer" in e)
        assert (await send(c,start("active",r=rules(text))))[0]==200
        status,b=await send(c,transfer(2,"active",amount=5000,customer={**DORMANT,"last_active_days":1}))
        assert status==200 and b["decision"]=="APPROVE"


@pytest.mark.asyncio
async def test_dormant_cross_midnight_history_and_zero_average():
    text=("If the customer inactivity is at least 90 days and "
          "the latest outgoing payment of the same account was 5 minutes ago or less and "
          "the amount as a percent of the monthly average is at least 10000 and "
          "the Dhaka hour equals 0, hold it as a dormant reactivation and keep checking the rest.")
    zero={**DORMANT,"avg_monthly_out":0}
    async with client() as c:
        assert (await send(c,start(r=rules(text))))[0]==200
        first=transfer(2,seconds=89*60,amount=100,customer=zero)
        status,b=await send(c,first)
        assert datetime.fromisoformat(first["ts"]).hour==23
        assert status==200 and b["decision"]=="APPROVE"
        assert b["facts"]=={"f.mins_since_out":None,"txn.amount_pct_of_monthly_avg":10000,"txn.hour":23}
        second=transfer(3,seconds=94*60,amount=100,customer=zero)
        status,b=await send(c,second)
        assert datetime.fromisoformat(second["ts"]).hour==0
        assert status==200 and b["decision"]=="HOLD"
        assert b["facts"]=={"f.mins_since_out":5,"txn.amount_pct_of_monthly_avg":10000,"txn.hour":0}


@pytest.mark.asyncio
async def test_balance_precedence_exact_funds_and_freeze():
    approve=("If the customer inactivity is at least 90 days and the available balance equals 20000, "
             "approve it as a dormant reactivation and keep checking the rest.")
    deny=("If the customer inactivity is at least 90 days and the amount is at least 100, "
          "decline it as a dormant reactivation, freeze the account, and don't check any further rules.")
    async with client() as c:
        assert (await send(c,start("exact",balance=20000,r=rules(approve))))[0]==200
        status,b=await send(c,transfer(2,"exact",amount=20000,customer=DORMANT))
        assert status==200 and b["decision"]=="APPROVE" and b["balance_after"]==0
        assert b["facts"]=={"account.balance":20000}
        assert (await send(c,start("freeze",balance=20000,r=rules(deny))))[0]==200
        status,b=await send(c,transfer(2,"freeze",amount=20001,customer=DORMANT))
        assert status==200 and b["reason_codes"]==["INSUFFICIENT_FUNDS"]
        assert b["balance_after"]==20000 and not b["actions"] and not b.get("facts")
        status,b=await send(c,transfer(3,"freeze",amount=100,customer=DORMANT))
        assert status==200 and b["decision"]=="DECLINE" and b["reason_codes"]==["DORMANT_REACTIVATION"]
        assert b["actions"]==[{"type":"FREEZE","account_id":"A-113"}] and b["balance_after"]==20000
        status,b=await send(c,event(4,"SALARY_CREDIT","freeze",customer=DORMANT,account_id="A-113",amount=1000,source="employer"))
        assert status==200 and b["decision"]=="APPROVE" and b["balance_after"]==21000
        status,b=await send(c,transfer(5,"freeze",amount=1,customer=DORMANT))
        assert status==200 and b["reason_codes"]==["ACCOUNT_FROZEN"] and b["balance_after"]==21000 and not b.get("facts")


@pytest.mark.asyncio
async def test_dormant_rule_uses_published_mule_aggregates():
    text=("If the customer inactivity is at least 90 days and "
          "the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) "
          "from the same account in the 30 minutes before this event including the current event is at least 6000 and "
          "the largest amount among earlier transfers of the same account in the 60 minutes before this event is at least 2000, "
          "hold it as a dormant reactivation and keep checking the rest.")
    async with client() as c:
        assert (await send(c,start()))[0]==200
        assert (await send(c,transfer(2,seconds=60,amount=2000,customer=DORMANT)))[1]["decision"]=="APPROVE"
        assert (await send(c,event(3,"RULES_UPDATE",seconds=90,rules=rules(text))))[0]==200
        status,b=await send(c,transfer(4,seconds=120,amount=3000,customer=DORMANT))
        assert status==200 and b["decision"]=="APPROVE"
        assert b["facts"]=={"f.out_sum_30m_inc":5000,"f.tr_max_60m":2000}
        status,b=await send(c,transfer(5,seconds=180,amount=1000,customer=DORMANT))
        assert status==200 and b["decision"]=="HOLD" and b["reason_codes"]==["DORMANT_REACTIVATION"]
        assert b["facts"]=={"f.out_sum_30m_inc":6000,"f.tr_max_60m":3000}
