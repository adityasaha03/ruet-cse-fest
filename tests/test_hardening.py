"""M6 integration and failure injection, using the actual API and engine."""
import asyncio
import copy
import json
import logging
import time

import httpx
import pytest

from app import compiler
from app.contracts import CompileError
from test_nightwatch import CUSTOMER, client, event, login, rules, send, start, transfer

def card(seq,**kw):
    data=dict(customer=CUSTOMER,account_id="A-113",amount=100,card_id="K1",
              merchant={"id":"M","category":"RETAIL","country":"BD"},entry_mode="ONLINE")
    data.update(kw)
    return event(seq,"CARD_TXN",**data)

@pytest.mark.asyncio
async def test_mixed_night_all_five_reasons_and_facts_despite_stop():
    bank=rules(
        "If the customer inactivity is at least 90 days, hold it as a dormant reactivation and keep checking the rest.",
        "If the number of outgoing payments of the same account in the last 10 minutes is at least 1, approve it with no fraud reason and keep checking the rest.",
        "If the number of card payments on this card in the last 5 minutes is at least 1, decline it as card testing and keep checking the rest.",
        "If the memo contains any of these ignoring case: \"bonus\", hold it as a social engineering scam and keep checking the rest.",
        "If the latest successful login of this customer is missing or null, hold it as an account takeover and keep checking the rest.",
        "If the total amount of outgoing payments of the same account in the last 30 minutes is at least 100, decline it as mule activity and keep checking the rest.",
        "If the amount is at least 1, approve it with no fraud reason and don't check any further rules.",
        "If the maximum amount of card payments on this card in the last 120 minutes including this payment is at least 1, decline it as card testing and keep checking the rest.",
        "If the amount is at least 1, decline it as an account takeover and freeze the account and keep checking the rest.",
    )
    bank["rules"][-1]["enabled"]=False
    dormant={**CUSTOMER,"last_active_days":120}
    async with client() as c:
        assert (await send(c,start(r=bank)))[0]==200
        status,b=await send(c,transfer(2,amount=100,customer=dormant,memo="BONUS"))
        assert status==200 and b["decision"]=="HOLD"
        assert b["matched_rules"]==["R0","R3","R4","R6"]
        assert b["reason_codes"]==["DORMANT_REACTIVATION","SOCIAL_ENGINEERING_SCAM","ACCOUNT_TAKEOVER"]
        assert b["facts"]["f.card_max_120m"] is None
        assert b["balance_after"]==79900
        status,b=await send(c,card(3,customer=dormant))
        assert status==200 and b["decision"]=="DECLINE" and b["reason_codes"]==["MULE_ACTIVITY"]
        assert b["matched_rules"]==["R0","R1","R4","R5","R6"]
        assert b["facts"]["f.card_max_120m"]==100 and b["facts"]["f.card_cnt_5m"]==0
        status,b=await send(c,card(4,customer=dormant))
        assert status==200 and b["decision"]=="DECLINE"
        assert b["reason_codes"]==["CARD_TESTING","MULE_ACTIVITY"]
        assert b["matched_rules"]==["R0","R1","R2","R4","R5","R6"]
        assert b["facts"]["f.card_cnt_5m"]==1 and b["balance_after"]==79900
        assert not b["actions"]

@pytest.mark.asyncio
async def test_multi_gap_invalid_retry_and_old_duplicate():
    async with client() as c:
        assert (await send(c,start(gap=35)))[0]==200
        first=transfer(4,amount=10); second=transfer(7,amount=20)
        a,b=await asyncio.gather(send(c,first),send(c,second))
        assert a[1]["balance_after"]==79990 and b[1]["balance_after"]==79970
        for seq in (2,3,5,6):
            assert await send(c,transfer(seq))==(409,{"error":"STALE_SEQ"})
        invalid=transfer(8,amount=True)
        assert await send(c,invalid)==(400,{"error":"INVALID_FIELD"})
        valid=transfer(8,amount=30); result=await send(c,valid)
        assert result[1]["balance_after"]==79940
        assert await send(c,valid)==result
        assert await send(c,first)==a
        st=c._transport.app.state.manager.sessions["S-test"].state
        assert [e["seq"] for e in st.history]==[1,4,7,8]

@pytest.mark.asyncio
async def test_remote_rate_limit_update_failure_is_cached_and_isolated(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY","fake-test-key")
    monkeypatch.setenv("LLM_MODEL","fake-test-model")
    calls=[]
    async def fail(text,deadline):
        calls.append(text); await asyncio.sleep(.03)
        raise CompileError("provider 429")
    monkeypatch.setattr(compiler,"remote_compile",fail)
    async with client() as c:
        await send(c,start())
        await send(c,start("other"))
        bad=event(2,"RULES_UPDATE",rules=rules("unsupported rate limit test"))
        task=asyncio.create_task(send(c,bad))
        await asyncio.sleep(.005)
        assert (await send(c,transfer(2,"other",amount=100)))[1]["balance_after"]==79900
        assert not task.done()
        assert await task==(422,{"error":"COMPILATION_FAILED"})
        n=len(calls); assert n>=1
        assert await send(c,bad)==(422,{"error":"COMPILATION_FAILED"})
        assert len(calls)==n
        assert (await send(c,transfer(3,amount=100)))[1]["balance_after"]==79900
        assert (await send(c,event(4,"RULES_UPDATE",rules=rules())))[0]==200

@pytest.mark.asyncio
async def test_provider_deadline_cancels_hanging_translation(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY","fake-test-key")
    cancelled=asyncio.Event()
    async def slow(text,deadline):
        try: await asyncio.sleep(10)
        finally: cancelled.set()
    monkeypatch.setattr(compiler,"remote_compile",slow)
    deadline=asyncio.get_running_loop().time()+.04
    with pytest.raises(CompileError):
        await compiler.translate("unsupported timeout unique phrase",deadline)
    await asyncio.wait_for(cancelled.wait(),.5)
    await asyncio.sleep(0)
    assert not any(k[1][1]=="unsupported timeout unique phrase" for k in compiler.INFLIGHT)

@pytest.mark.asyncio
@pytest.mark.parametrize("payload",["[]","null","123"])
async def test_provider_non_object_is_compile_failure(monkeypatch,payload):
    monkeypatch.setenv("LLM_API_KEY","fake")
    monkeypatch.setenv("LLM_MODEL","fake")
    class FakeClient:
        def __init__(self,**kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def post(self,*a,**kw):
            return httpx.Response(200,json={"choices":[{"message":{"content":payload}}]},request=httpx.Request("POST","https://example.test"))
    monkeypatch.setattr(compiler.httpx,"AsyncClient",FakeClient)
    with pytest.raises(CompileError):
        await compiler.remote_compile("If the amount is at least 1, hold it as card testing and keep checking the rest.",asyncio.get_running_loop().time()+1)

@pytest.mark.asyncio
async def test_unexpected_partial_ledger_mutation_rolled_back(monkeypatch):
    import app.pipeline as pipeline
    original=pipeline.apply_money
    def broken(st,e,decision):
        original(st,e,decision)
        st.confirmed_fraud.add("should-not-survive")
        raise RuntimeError("injected ledger failure")
    async with client() as c:
        await send(c,start())
        monkeypatch.setattr(pipeline,"apply_money",broken)
        bad=transfer(2,amount=100)
        assert await send(c,bad)==(500,{"error":"INTERNAL_ERROR"})
        st=c._transport.app.state.manager.sessions["S-test"].state
        assert st.balances["A-113"]==80000 and not st.confirmed_fraud
        assert [e["seq"] for e in st.history]==[1]
        assert await send(c,bad)==(500,{"error":"INTERNAL_ERROR"})
        monkeypatch.setattr(pipeline,"apply_money",original)
        assert (await send(c,transfer(3,amount=100)))[1]["balance_after"]==79900

@pytest.mark.asyncio
async def test_validation_nested_and_nonfinite_unknown_extra():
    async with client() as c:
        await send(c,start())
        bad=transfer(2); bad["customer"]={**CUSTOMER,"segment":"BAD"}
        assert await send(c,bad)==(400,{"error":"INVALID_FIELD"})
        bad=transfer(2); del bad["counterparty"]["name"]
        assert await send(c,bad)==(400,{"error":"MISSING_FIELD"})
        bad=transfer(2); bad["counterparty"]["first_seen"]="2026-02-30"
        assert await send(c,bad)==(400,{"error":"INVALID_FIELD"})
        raw=json.dumps(transfer(2))[:-1]+',"extra":1e999}'
        response=await c.post("/decide",content=raw)
        assert (response.status_code,response.json())==(400,{"error":"MALFORMED_JSON"})
        valid=transfer(2,amount=1,memo=None,unknown_extra={"data":True})
        assert (await send(c,valid))[1]["balance_after"]==79999
        st=c._transport.app.state.manager.sessions["S-test"].state
        assert "unknown_extra" not in st.history[-1]

@pytest.mark.asyncio
async def test_structured_log_omits_raw_memo(caplog):
    caplog.set_level(logging.INFO,logger="app.sequencer")
    async with client() as c:
        await send(c,start())
        await send(c,transfer(2,amount=1,memo="private-secret-memo"))
    rows=[json.loads(r.message.removeprefix("event_processed ")) for r in caplog.records if r.message.startswith("event_processed ")]
    assert rows[-1]["seq"]==2 and rows[-1]["status"]==200 and rows[-1]["decision"]=="APPROVE"
    assert rows[-1]["queue_wait_ms"]>=0 and rows[-1]["processing_ms"]>=0
    assert "private-secret-memo" not in caplog.text

def test_replay_typed_comparison_and_duplicate_discrepancies():
    from scripts.replay_night import typed_equal,discrepancies,latency_summary
    assert not typed_equal({"x":True},{"x":1})
    assert not typed_equal([1],[1.0])
    assert typed_equal({"x":[True,None]},{"x":[True,None]})
    row={"status":200,"body":{"decision":"APPROVE","facts":{"x":1},"explanation":"sample"}}
    assert discrepancies(200,{"decision":"APPROVE","facts":{"x":True},"explanation":"valid"},row)
    assert not discrepancies(200,{"decision":"APPROVE","facts":{"x":1},"explanation":"valid"},row)
    assert latency_summary([1,2,3,4])=="p50=2.00 ms p95=4.00 ms max=4.00 ms"
