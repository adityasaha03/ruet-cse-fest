"""Live HTTP burst smoke test, with a fresh synthetic night each invocation."""
import argparse, asyncio, json, time, uuid
from copy import deepcopy
from datetime import datetime,timedelta
from pathlib import Path
import httpx

async def run(url):
    rows=json.loads((Path(__file__).resolve().parents[1]/'tests/fixtures/Night_Watch_Night_0.json').read_text())['deliveries']; start=deepcopy(rows[0]['event']); sample=deepcopy(rows[5]['event'])
    sid='load-'+uuid.uuid4().hex; start['session_id']=sid; start['config']['accounts'][0]['balance']=10000; start['config']['rules']={'version':'load','default':{'decision':'APPROVE','reason':'NONE'},'rules':[]}
    begin=datetime.fromisoformat(start['ts'])
    async with httpx.AsyncClient(base_url=url.rstrip('/'),timeout=8) as c:
        response=await c.post('/decide',json=start); assert response.status_code==200
        async def one(seq):
            e=deepcopy(sample); ts=(begin+timedelta(seconds=seq)).isoformat(); e.update(session_id=sid,seq=seq,ts=ts,received_at=ts,amount=1000); t=time.monotonic(); r=await c.post('/decide',json=e); r.raise_for_status(); return r.json(),(time.monotonic()-t)*1000
        result=await asyncio.gather(*(one(s) for s in reversed(range(2,32))))
        approved=sum(b['decision']=='APPROVE' for b,_ in result); declined=sum(b['decision']=='DECLINE' for b,_ in result); last=result[0][0]['balance_after']
        print(f'{len(result)} requests, {approved} APPROVE, {declined} DECLINE, final balance {last}, max latency {max(ms for _,ms in result):.2f} ms')
        assert (approved,declined,last)==(10,20,0)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('base_url');args=p.parse_args();asyncio.run(run(args.base_url))
