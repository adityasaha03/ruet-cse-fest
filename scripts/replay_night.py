"""Replay the published fixture against an actual running service."""
import asyncio,argparse,json,time
from pathlib import Path
import httpx

async def replay(url,fixture):
    data=json.loads(Path(fixture).read_text()); rows=data['deliveries']; waves=data['waves']; results={}; sent=set()
    async with httpx.AsyncClient(base_url=url.rstrip('/'),timeout=8) as client:
        assert (await client.get('/health')).json()=={'status':'ok'}
        async def send(row):
            seq=row['event']['seq']; t=time.monotonic(); response=await client.post('/decide',json=row['event']); actual=response.json(); expected=row['body']
            keys=set(expected)-{'explanation'}; ok=response.status_code==row['status'] and all(k in actual and actual[k]==expected[k] for k in keys) and ('explanation' not in expected or isinstance(actual.get('explanation'),str) and bool(actual['explanation']))
            if 'facts' not in expected and actual.get('facts'):ok=False
            results[seq]=(ok,round((time.monotonic()-t)*1000,2),actual)
        for i,row in enumerate(rows):
            if i in sent: continue
            if row['wave']=='ooo':
                block=row['block']; ordered=waves[block]['order']; group={r['event']['seq']:(j,r) for j,r in enumerate(rows) if r.get('block')==block and r['wave']=='ooo'}
                tasks=[]
                for seq in ordered:
                    j,r=group[seq];sent.add(j);tasks.append(asyncio.create_task(send(r)));await asyncio.sleep(.025)
                await asyncio.gather(*tasks)
            else: await send(row);sent.add(i)
    for seq,(ok,ms,body) in sorted(results.items()): print(f'seq={seq}: {"PASS" if ok else "FAIL"} {ms:.2f} ms {body["decision"] if "decision" in body else body}')
    print(f'{sum(x[0] for x in results.values())}/{len(rows)} deliveries matched')
    if len(results)!=len(rows) or not all(x[0] for x in results.values()): raise SystemExit(1)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('base_url');p.add_argument('--fixture',default=str(Path(__file__).resolve().parents[1]/'tests/fixtures/Night_Watch_Night_0.json'));a=p.parse_args();asyncio.run(replay(a.base_url,a.fixture))
