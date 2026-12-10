"""Opt-in real credential and end-to-end verification; never print credentials."""
import asyncio
import copy
import json
import time
import uuid
from pathlib import Path
from datetime import datetime,timedelta
from dataclasses import replace
import httpx
from app import compiler
from app.main import create_app
from app.contracts import CompileError
from app.llm_providers import configured_providers, COOLDOWN

RULE="If the monetary value of this operation reaches or exceeds 1234 taka, hold it as card testing and keep checking the rest."
EXPECTED={"when":{"fact":"event.amount","op":"gte","value":1234},"then":{"decision":"HOLD","reason":"CARD_TESTING","freeze":False},"stop":False}

async def verify_one():
    try:
        compiler.local_compile(RULE)
    except CompileError: pass
    else: raise AssertionError("verification rule no longer triggers fallback")
    compiler.CACHE.pop((compiler.CACHE_VERSION,RULE),None)
    rows=json.loads((Path(__file__).resolve().parents[1]/"tests/fixtures/Night_Watch_Night_0.json").read_text())["deliveries"]
    start=copy.deepcopy(rows[0]["event"])
    sid="verify-"+uuid.uuid4().hex
    start["session_id"]=sid
    start["config"]["rules"]={"version":"verify","default":{"decision":"APPROVE","reason":"NONE"},
        "rules":[{"id":"VERIFY","priority":0,"enabled":True,"text":RULE}]}
    app=create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test",timeout=8) as c:
        response=await c.post("/decide",json=start)
        assert response.status_code==200
        st=app.state.manager.sessions[sid].state
        compiled=st.ruleset["rules"][0]
        assert {k:compiled[k] for k in EXPECTED}==EXPECTED
        for seq,amount,decision in [(2,1233,"APPROVE"),(3,1234,"HOLD")]:
            e=copy.deepcopy(rows[5]["event"])
            ts=(datetime.fromisoformat(start["ts"])+timedelta(seconds=seq)).isoformat()
            e.update(session_id=sid,seq=seq,ts=ts,received_at=ts,amount=amount)
            r=await c.post("/decide",json=e)
            assert r.status_code==200 and r.json()["decision"]==decision
        assert st.balances[e["account_id"]]==start["config"]["accounts"][0]["balance"]-2467

async def main():
    providers=configured_providers()
    if not {"gemini","deepseek"} <= {p.name for p in providers}: raise SystemExit("Configure Gemini and DeepSeek for redundancy verification")
    saved=compiler.configured_providers
    failures=0
    try:
        for p in providers:
            for i,key in enumerate(p.keys,1):
                COOLDOWN.clear()
                compiler.configured_providers=lambda: [replace(p,keys=(key,))]
                t=time.monotonic()
                try:
                    await verify_one()
                    print(f"{p.name} credential {i}: PASS ({time.monotonic()-t:.2f}s)")
                except Exception:
                    failures+=1
                    print(f"{p.name} credential {i}: FAIL")
    finally:
        compiler.configured_providers=saved
    if failures: raise SystemExit(1)

if __name__=="__main__": asyncio.run(main())
