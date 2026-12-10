"""Typed HTTP replay, fresh sessions, and per-delivery latency/discrepancy reporting."""
import asyncio
import argparse
import copy
import json
import math
import time
import uuid
from pathlib import Path
import httpx


def typed_equal(a,b):
    if type(a) is not type(b): return False
    if isinstance(a,dict): return a.keys()==b.keys() and all(typed_equal(a[k],b[k]) for k in a)
    if isinstance(a,list): return len(a)==len(b) and all(typed_equal(x,y) for x,y in zip(a,b))
    return a==b


def latency_summary(values):
    if not values: return "no samples"
    values=sorted(values)
    def pct(p): return values[max(0,math.ceil(p*len(values))-1)]
    return f"p50={pct(.5):.2f} ms p95={pct(.95):.2f} ms max={values[-1]:.2f} ms"


def discrepancies(status,body,row):
    expected=row["body"]; errors=[]
    if status!=row["status"]: errors.append(f"status expected {row['status']}, got {status}")
    if not isinstance(body,dict): return errors+["response not an object"]
    for k,val in expected.items():
        if k=="explanation":
            if not isinstance(body.get(k),str) or not body[k].strip(): errors.append("missing explanation")
        elif k not in body and k=="balance_after" and val is None: continue
        elif k not in body and k=="facts" and val=={}: continue
        elif k not in body or not typed_equal(body[k],val):
            errors.append(f"{k}: expected {val!r}, got {body.get(k)!r}")
    for k in body.keys()-expected.keys():
        if k=="facts" and body[k]=={}: continue
        if k=="balance_after" and body[k] is None: continue
        errors.append(f"unexpected field {k}")
    return errors


async def replay(url,fixture,*,fresh=True):
    data=json.loads(Path(fixture).read_text())
    rows=copy.deepcopy(data["deliveries"]); waves=data["waves"]; results={}; sent=set()
    if fresh:
        mapping={}
        for row in rows:
            e=row["event"]; sid=e["session_id"]
            if sid not in mapping: mapping[sid]="replay-"+uuid.uuid4().hex
            e["session_id"]=mapping[sid]
    async with httpx.AsyncClient(base_url=url.rstrip("/"),timeout=8) as client:
        health=await client.get("/health")
        assert health.status_code==200 and health.json()=={"status":"ok"}
        async def send(i,row):
            t=time.monotonic()
            try:
                response=await client.post("/decide",json=row["event"]); actual=response.json()
                errors=discrepancies(response.status_code,actual,row)
            except (httpx.HTTPError,ValueError) as e:
                actual={}; errors=[type(e).__name__]
            results[i]=(errors,(time.monotonic()-t)*1000,actual)
        for i,row in enumerate(rows):
            if i in sent: continue
            if row["wave"]=="ooo":
                block=row["block"]; ordered=waves[block]["order"]
                group={}
                for j,r in enumerate(rows):
                    if j not in sent and r.get("block")==block and r["wave"]=="ooo":
                        group.setdefault(r["event"]["seq"],[]).append((j,r))
                tasks=[]
                for seq in ordered:
                    j,r=group[seq].pop(0); sent.add(j)
                    tasks.append(asyncio.create_task(send(j,r))); await asyncio.sleep(.025)
                await asyncio.gather(*tasks)
            else: await send(i,row); sent.add(i)
    for i,(errors,ms,body) in sorted(results.items()):
        print(f"delivery={i+1} seq={rows[i]['event']['seq']}: {'FAIL' if errors else 'PASS'} {ms:.2f} ms {body.get('decision',body)}")
        for error in errors: print("  "+error)
    passed=sum(not x[0] for x in results.values())
    print(f"{passed}/{len(rows)} deliveries matched")
    print("Latency "+latency_summary([x[1] for x in results.values()]))
    if len(results)!=len(rows) or passed!=len(rows): raise SystemExit(1)


if __name__=="__main__":
    p=argparse.ArgumentParser(); p.add_argument("url",nargs="?"); p.add_argument("--base-url")
    p.add_argument("--fixture",default=str(Path(__file__).resolve().parents[1]/"tests/fixtures/Night_Watch_Night_0.json"))
    p.add_argument("--original-session-ids",action="store_true")
    a=p.parse_args(); url=a.base_url or a.url
    if not url: p.error("provide base URL")
    asyncio.run(replay(url,a.fixture,fresh=not a.original_session_ids))
