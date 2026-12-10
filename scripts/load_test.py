"""Live HTTP ordered-burst and concurrent mixed/duplicate session smoke tests."""
import argparse, asyncio, json, time, uuid
from copy import deepcopy
from datetime import datetime,timedelta
from pathlib import Path
import httpx
from replay_night import latency_summary

async def run(url):
    rows=json.loads((Path(__file__).resolve().parents[1]/'tests/fixtures/Night_Watch_Night_0.json').read_text())['deliveries']; template=rows[0]['event']; sample=rows[5]['event']
    async with httpx.AsyncClient(base_url=url.rstrip('/'),timeout=8) as c:
        async def init():
            start=deepcopy(template); sid='load-'+uuid.uuid4().hex; start['session_id']=sid; start['config']['accounts'][0]['balance']=10000; start['config']['rules']={'version':'load','default':{'decision':'APPROVE','reason':'NONE'},'rules':[]}
            r=await c.post('/decide',json=start); assert r.status_code==200
            return sid,datetime.fromisoformat(start['ts'])
        def payload(sid,begin,seq,amount=1000):
            e=deepcopy(sample); ts=(begin+timedelta(seconds=seq)).isoformat(); e.update(session_id=sid,seq=seq,ts=ts,received_at=ts,amount=amount)
            return e
        async def one(e):
            t=time.monotonic(); r=await c.post('/decide',json=e); r.raise_for_status()
            return r.json(),(time.monotonic()-t)*1000
        sid,begin=await init()
        result=await asyncio.gather(*(one(payload(sid,begin,s)) for s in reversed(range(2,32))))
        approved=sum(b['decision']=='APPROVE' for b,_ in result); declined=sum(b['decision']=='DECLINE' for b,_ in result); last=result[0][0]['balance_after']
        for seq,(body,_) in zip(reversed(range(2,32)),result):
            assert body['decision']==('APPROVE' if seq<=11 else 'DECLINE')
            assert body['balance_after']==max(0,10000-(seq-1)*1000)
        print(f'{len(result)} requests, {approved} APPROVE, {declined} DECLINE, final balance {last}, '+latency_summary([ms for _,ms in result]))
        assert (approved,declined,last)==(10,20,0)
        sessions=await asyncio.gather(*(init() for _ in range(3)))
        events=[]
        for seq in reversed(range(2,10)):
            for sid,begin in sessions: events.append(payload(sid,begin,seq,amount=700))
        for sid,begin in sessions:
            events.extend([payload(sid,begin,2,700),payload(sid,begin,9,700)])
        mixed=await asyncio.gather(*(one(e) for e in events))
        seen={}
        for e,(body,_) in zip(events,mixed):
            assert body['decision']=='APPROVE' and body['balance_after']==10000-(e['seq']-1)*700
            key=e['session_id'],e['seq']
            if key in seen: assert body==seen[key]
            seen[key]=body
        assert len(events)==30 and len(seen)==24
        print('30 mixed requests, 3 concurrent sessions, 6 duplicate deliveries, final balances 4400 each, '+latency_summary([ms for _,ms in mixed]))
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('base_url'); args=p.parse_args(); asyncio.run(run(args.base_url))
