import asyncio, copy, json
from pathlib import Path
from datetime import datetime,timedelta
import httpx,pytest
from app.main import create_app
from app.compiler import local_compile,validate_ast
from app.contracts import NightState,CompileError
from app.evaluator import compare,condition,evaluate
from app.features import feature
from app.keywords import STAGE1,FEATURES,BUILTINS,KEYWORDS,EVENT_FIELDS
from app.facts import builtin

FIX=json.loads((Path(__file__).parent/'fixtures/Night_Watch_Night_0.json').read_text())
BASE=FIX['deliveries'][0]['event']; CUSTOMER=FIX['deliveries'][1]['event']['customer']; TRANSFER=FIX['deliveries'][5]['event']; START=datetime.fromisoformat(BASE['ts'])

def rules(*texts,decision='APPROVE',reason='NONE'):
    return {'version':'test','default':{'decision':decision,'reason':reason},'rules':[{'id':f'R{i}','priority':i,'enabled':True,'text':t} for i,t in enumerate(texts)]}
def event(seq,typ,sid='S-test',seconds=None,**fields):
    ts=(START+timedelta(seconds=seconds if seconds is not None else seq)).isoformat()
    return {'session_id':sid,'seq':seq,'type':typ,'ts':ts,'received_at':ts,**fields}
def start(sid='S-test',r=None,balance=80000,cap=5,gap=1500):
    c=copy.deepcopy(BASE['config']); c['rules']=r or rules(); c['accounts'][0]['balance']=balance; c['hold_capacity_per_hour']=cap; c['gap_timeout_ms']=gap
    c['accounts'].append({'account_id':'A-2','customer_id':'C-2','balance':20000})
    return event(1,'SESSION_START',sid,config=c)
def transfer(seq,sid='S-test',**kw):
    fields={k:copy.deepcopy(v) for k,v in TRANSFER.items() if k not in ('session_id','seq','ts','received_at','type')}; fields.update(kw)
    seconds=fields.pop('seconds',None); return event(seq,'TRANSFER',sid,seconds,**fields)
def login(seq,sid='S-test',success=False,seconds=None,customer=CUSTOMER,device_id='D-ff02'):
    return event(seq,'LOGIN',sid,seconds,customer=customer,device_id=device_id,geo='Dhaka',success=success)
def client():return httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()),base_url='http://test')
async def send(c,e):
    r=await c.post('/decide',json=e); return r.status_code,r.json()

@pytest.mark.asyncio
async def test_night0():
    async with client() as c:
        assert (await c.get('/health')).json()=={'status':'ok'}
        rows=FIX['deliveries']; actual={}
        for i in (0,1):actual[i]=await send(c,rows[i]['event'])
        future=asyncio.create_task(send(c,rows[3]['event'])); await asyncio.sleep(.02)
        assert not future.done(); actual[2]=await send(c,rows[2]['event']); actual[3]=await future
        for i in (4,5,6):actual[i]=await send(c,rows[i]['event'])
        for i,(status,body) in actual.items():
            assert status==rows[i]['status']; expected=rows[i]['body']; assert {k:v for k,v in body.items() if k!='explanation'}=={k:v for k,v in expected.items() if k!='explanation'}
            if 'explanation' in expected: assert body['explanation']

@pytest.mark.parametrize('a,op,b,expected',[(None,'neq',1,False),(None,'not_in',[],False),(None,'is_missing',0,True),(True,'eq',1,False),(True,'neq',1,False),('1','gte',1,False),(1,'gte',1,True),(1,'gt',1,False),(1,'lt',2,True),(1,'lte',1,True),('x','in',[],False),('x','not_in',[],True),('A','eq','a',False),(' x','eq','x',False),('CAFÉ','contains_any',['cafe\u0301'],True),('','contains_any',[''],True),(1,'contains_any',['1'],False),(True,'in',[1],False),(2**50,'gt',2**40,True),(None,'eq',None,False)])
def test_operators(a,op,b,expected): assert compare(a,op,b)==expected

def test_condition_groups():
    assert condition({'all':[]},{},{}) is True
    assert condition({'any':[]},{},{}) is False
    assert condition({'not':{'fact':'unknown.test','op':'neq','value':2}},{},{}) is True

@pytest.mark.parametrize('text,expected',[
 ('If the amount is at least 50000 Taka, decline it as an account takeover and freeze the account and don\'t check any further rules.',('event.amount','gte',50000)),
 ('If the amount is 50000 Taka or less, hold it as an account takeover and keep checking the rest.',('event.amount','lte',50000)),
 ('If the customer\'s SIM was swapped 35 minutes ago or less, hold it as an account takeover and keep checking the rest.',('f.mins_since_sim_swap','lte',35)),
 ('If the customer has failed to log in more than 3 times in the 20 minutes before this event, hold it as an account takeover and keep checking the rest.',('f.failed_logins_20m','gt',3)),
 ('If the customer has failed to log in 1 or more times in the 25 minutes before this event, hold it as an account takeover and keep checking the rest.',('f.failed_25m','gte',1)),
 ('If the customer has failed to log in at least 2 times in the 17 minutes before this event, hold it as an account takeover and keep checking the rest.',('unknown.failed_logins_17m','gte',2)),
 ('If whether the payee is new equals the number 1, hold it as an account takeover and keep checking the rest.',('counterparty.is_new','eq',1)),
 ('If the memo contains any of these, ignoring case: "approve", "cash and bonus", "টাকা", hold it as an account takeover and keep checking the rest.',('event.memo','contains_any',['approve','cash and bonus','টাকা'])),
 ('If the memo is not equal to " Cash ", approve it with no fraud reason and keep checking the rest.',('event.memo','neq',' Cash ')),
 ('If the memo is missing or null, hold it as an account takeover and keep checking the rest.',('event.memo','is_missing',None)),
 ('If the memo is one of "x", "y", hold it as an account takeover and keep checking the rest.',('event.memo','in',['x','y'])),
 ('If the memo is none of these: "x", hold it as an account takeover and keep checking the rest.',('event.memo','not_in',['x'])),
 ('If the amount is less than 5, approve it with no fraud reason and keep checking the rest.',('event.amount','lt',5)),
 ('Decline it as an account takeover when the amount is no more than 50000. Once that matches, don\'t check any further rules.',('event.amount','lte',50000)),
])
def test_compiler(text,expected):
    ast=validate_ast(local_compile(text)); w=ast['when']; assert (w['fact'],w['op'],w['value'])==expected

@pytest.mark.parametrize('name',sorted(STAGE1))
def test_feature_each(name):
    spec=FEATURES[name]; now=transfer(20,seconds=4000); state=NightState('x',{})
    def row(typ,seconds,seq):
        e=transfer(seq,seconds=seconds); e['type']=typ; e.update({'success':spec.filter_value if spec.filter_key=='success' else True,'amount':10000,'method':'SMS_OTP','new_device_id':'D-new'})
        return e
    typ=sorted(spec.types)[0]; edge=4000-(spec.window*60 if spec.window else 60)
    state.history=[row(typ,edge-1,2),row(typ,edge,3),row(typ,3990,4)]
    if spec.aggregate=='count':expected=2
    elif spec.aggregate=='distinct':expected=1
    elif spec.aggregate=='latest':expected='SMS_OTP' if spec.value=='method' else 'D-new'
    else:expected=0
    assert feature(name,state,now)==expected
    # Current event excluded; all features require the current grouping key.
    empty=NightState('x',{}); assert feature(name,empty,now)==(0 if spec.aggregate in ('count','distinct') else None)
    if spec.key=='customer.id': now.pop('customer')
    else:now.pop(spec.key)
    assert feature(name,state,now) is None

def test_registry(): assert (len(STAGE1),len(BUILTINS),len(EVENT_FIELDS),len(KEYWORDS))==(23,8,36,93)

@pytest.mark.asyncio
async def test_validation_and_duplicates():
    async with client() as c:
        for body in ['{','[]','NaN','{"a":Infinity}']:
            r=await c.post('/decide',content=body); assert (r.status_code,r.json())==(400,{'error':'MALFORMED_JSON'})
        assert await send(c,transfer(2))==(400,{'error':'UNKNOWN_SESSION'})
        assert (await send(c,start()))[0]==200
        for field,value,code in [('amount',True,'INVALID_FIELD'),('amount',1.0,'INVALID_FIELD'),('amount',0,'INVALID_FIELD'),('rail','WRONG','INVALID_FIELD'),('account_id','missing','UNKNOWN_ACCOUNT'),('customer',None,'MISSING_FIELD'),('ts','2026-13-01T01:00:00+06:00','INVALID_FIELD'),('type','BAD','UNKNOWN_TYPE')]:
            e=transfer(2);e[field]=value; assert await send(c,e)==(400,{'error':code})
        e=transfer(2);del e['counterparty']['first_seen']; assert await send(c,e)==(400,{'error':'MISSING_FIELD'})
        e=transfer(2,amount=1000,extra='ignored'); first=await send(c,e); assert first[1]['balance_after']==79000
        assert await send(c,e)==first
        assert await send(c,{**e,'amount':2000})==(409,{'error':'PAYLOAD_MISMATCH'})
        end=event(3,'SESSION_END'); await send(c,end); assert await send(c,e)==first

@pytest.mark.asyncio
async def test_rush_and_isolation():
    async with client() as c:
        await asyncio.gather(send(c,start(balance=10000)),send(c,start('other',balance=30000)))
        tasks=[asyncio.create_task(send(c,transfer(i,amount=1000))) for i in reversed(range(2,32))]
        other=asyncio.create_task(send(c,transfer(2,'other',amount=1000)))
        results=await asyncio.gather(*tasks); assert sum(b['decision']=='APPROVE' for _,b in results)==10
        assert sum(b['decision']=='DECLINE' for _,b in results)==20
        assert results[0][1]['balance_after']==0; assert (await other)[1]['balance_after']==29000

@pytest.mark.asyncio
async def test_gap_duplicate_pending_and_cancel():
    async with client() as c:
        await send(c,start(gap=60)); e=transfer(4,amount=1000)
        first=asyncio.create_task(send(c,e)); await asyncio.sleep(.005)
        second=asyncio.create_task(send(c,e)); await asyncio.sleep(.005); first.cancel()
        with pytest.raises(asyncio.CancelledError): await first
        assert await send(c,{**e,'amount':2000})==(409,{'error':'PAYLOAD_MISMATCH'})
        status,body=await second; assert status==200 and body['balance_after']==79000
        assert await send(c,transfer(2))==(409,{'error':'STALE_SEQ'})
        assert await send(c,transfer(3))==(409,{'error':'STALE_SEQ'})
        assert await send(c,e)==(status,body)

@pytest.mark.asyncio
async def test_ledger_hold_verdict_capacity_internal():
    async with client() as c:
        await send(c,start(r=rules(decision='HOLD',reason='ACCOUNT_TAKEOVER'),cap=1))
        p={'account_id':'A-2','bank':'bank','name':'other','first_seen':None}
        _,b=await send(c,transfer(2,amount=5000,rail='INTERNAL',counterparty=p));assert b['decision']=='HOLD' and b['balance_after']==75000
        await send(c,event(3,'ANALYST_VERDICT',ref_seq=2,verdict='FRAUD'))
        await send(c,event(4,'ANALYST_VERDICT',ref_seq=2,verdict='FRAUD'))
        _,b=await send(c,transfer(5,amount=1000,rail='INTERNAL',counterparty=p));assert b['balance_after']==79000 and b['reason_codes']==['HOLD_CAPACITY_EXCEEDED']
        _,b=await send(c,transfer(6,seconds=3600,amount=2000,rail='INTERNAL',counterparty=p));assert b['decision']=='HOLD'
        await send(c,event(7,'ANALYST_VERDICT',seconds=3601,ref_seq=6,verdict='LEGIT'))
        await send(c,event(8,'ANALYST_VERDICT',seconds=3602,ref_seq=6,verdict='LEGIT'))
        state=c._transport.app.state.manager.sessions['S-test'].state
        assert state.balances=={'A-113':77000,'A-2':23000}; assert state.confirmed_fraud=={'A-2'}

@pytest.mark.asyncio
async def test_freeze_and_history():
    rule='If the amount is at least 5000, decline it as an account takeover, freeze the account, and don\'t check any further rules.'
    async with client() as c:
        await send(c,start(r=rules(rule)))
        _,b=await send(c,transfer(2,amount=5000)); assert b['actions']==[{'type':'FREEZE','account_id':'A-113'}]
        _,b=await send(c,transfer(3,amount=1)); assert b['reason_codes']==['ACCOUNT_FROZEN'] and 'facts' not in b
        _,b=await send(c,event(4,'SALARY_CREDIT',customer=CUSTOMER,account_id='A-113',amount=100,source='employer'));assert b['balance_after']==80100 and b['decision']=='APPROVE'
        state=c._transport.app.state.manager.sessions['S-test'].state; assert len(state.history)==4

@pytest.mark.asyncio
async def test_compilation_failure_and_update(monkeypatch):
    monkeypatch.delenv('LLM_API_KEY',raising=False)
    bad=rules('uncompilable text',decision='HOLD')
    async with client() as c:
        s=start(r=bad);assert await send(c,s)==(422,{'error':'COMPILATION_FAILED'}); assert await send(c,s)==(422,{'error':'COMPILATION_FAILED'})
        assert (await send(c,transfer(2,amount=1)))[1]['decision']=='HOLD'
        await send(c,event(3,'RULES_UPDATE',rules=rules()))
        assert await send(c,event(4,'RULES_UPDATE',rules=bad))==(422,{'error':'COMPILATION_FAILED'})
        assert (await send(c,transfer(5,amount=1)))[1]['decision']=='APPROVE'

@pytest.mark.asyncio
async def test_history_update_and_ato_positive_negative():
    r='If the customer\'s SIM was swapped 60 minutes ago or less, and it\'s a transfer to a payee they have never paid before, and the amount is at least 50000, then decline it as an account takeover, freeze the account, and don\'t check any further rules.'
    async with client() as c:
        await send(c,start()); await send(c,login(2,seconds=10)); await send(c,event(3,'SIM_SWAP',seconds=20,customer=CUSTOMER)); await send(c,event(4,'RULES_UPDATE',seconds=21,rules=rules(r)))
        _,b=await send(c,transfer(5,seconds=30,amount=1));assert b['decision']=='APPROVE' and b['facts']['f.mins_since_sim_swap']==0
        _,b=await send(c,transfer(6,seconds=40,amount=50000));assert b['decision']=='DECLINE' and b['actions']

@pytest.mark.parametrize('key,value',[('account.balance',80000),('txn.hour',22),('txn.geo_is_home',False),('txn.amount_pct_of_monthly_avg',50),('counterparty.is_new',True),('counterparty.first_seen_days',None),('counterparty.confirmed_fraud',False),('counterparty.mins_since_beneficiary_add',None)])
def test_builtin(key,value):
    st=NightState('s',{},balances={'A-113':80000}); assert builtin(key,st,transfer(2))==value

@pytest.mark.asyncio
async def test_all_event_types_and_builtins_history():
    async with client() as c:
        await send(c,start())
        seq=2
        events=[('DEVICE_CHANGE',{'customer':CUSTOMER,'old_device_id':'d1','new_device_id':'d2'}),('PASSWORD_RESET',{'customer':CUSTOMER,'device_id':'d2','method':'SMS_OTP'}),('BENEFICIARY_ADD',{'customer':CUSTOMER,'beneficiary':{'account_id':'X-771','bank':'B','name':'P'}}),('LOGIN',{'customer':CUSTOMER,'device_id':'d2','geo':'Dhaka','success':True}),('SIM_SWAP',{'customer':CUSTOMER}),('MFS_CASHOUT',{'customer':CUSTOMER,'account_id':'A-113','amount':20,'geo':'Dhaka','agent_id':'agent'}),('CARD_TXN',{'customer':CUSTOMER,'account_id':'A-113','amount':30,'card_id':'card','merchant':{'id':'m','category':'GROCERY','country':'BD'},'entry_mode':'POS'}),('BILL_PAY',{'customer':CUSTOMER,'account_id':'A-113','amount':40,'biller_category':'GAS'}),('REMITTANCE_IN',{'customer':CUSTOMER,'account_id':'A-113','amount':50,'source_country':'AE'}),('SALARY_CREDIT',{'customer':CUSTOMER,'account_id':'A-113','amount':60,'source':'employer'}),('ANALYST_VERDICT',{'ref_seq':99,'verdict':'FRAUD'})]
        for typ,fields in events:
            status,body=await send(c,event(seq,typ,seconds=seq*60,**fields)); assert status==200; seq+=1
        st=c._transport.app.state.manager.sessions['S-test'].state
        e=transfer(seq,seconds=seq*60)
        assert st.balances['A-113']==80020
        assert builtin('counterparty.mins_since_beneficiary_add',st,e)==seq-4
        assert feature('f.new_device',st,e)=='d2'; assert feature('f.last_reset_method',st,e)=='SMS_OTP'
        assert feature('f.mins_since_login',st,e)==seq-5
        assert feature('f.out_count_10m',st,e)==3
        assert feature('f.failed_logins_45m',st,e)==0
        e['counterparty']['first_seen']='2026-12-01'; assert builtin('counterparty.first_seen_days',st,e)==9
        e['customer']['avg_monthly_out']=0; assert builtin('txn.amount_pct_of_monthly_avg',st,e)==1500000
        assert (await send(c,event(seq,'SESSION_END',seconds=seq*60)))[0]==200

@pytest.mark.asyncio
async def test_official_gap_and_independent_session():
    async with client() as c:
        await send(c,start()); await send(c,start('other'))
        t=asyncio.get_running_loop().time(); delayed=asyncio.create_task(send(c,transfer(3,amount=100)))
        await asyncio.sleep(.02); assert not delayed.done()
        assert (await send(c,transfer(2,'other',amount=50)))[1]['balance_after']==79950
        assert not delayed.done(); status,body=await delayed
        elapsed=asyncio.get_running_loop().time()-t
        assert 1.45<=elapsed<3 and status==200 and body['balance_after']==79900
        assert await send(c,transfer(2))==(409,{'error':'STALE_SEQ'})

@pytest.mark.asyncio
async def test_concurrent_start():
    async with client() as c:
        e=start(); answers=await asyncio.gather(*(send(c,e) for _ in range(12))); assert all(x==answers[0] for x in answers)
        st=c._transport.app.state.manager.sessions['S-test'].state
        assert len(st.history)==1

@pytest.mark.asyncio
async def test_prefetch_does_not_activate_early():
    async with client() as c:
        await send(c,start()); r=rules('If the amount is at least 1, decline it as an account takeover and keep checking the rest.')
        update=asyncio.create_task(send(c,event(3,'RULES_UPDATE',rules=r)));await asyncio.sleep(.025)
        assert not update.done()
        assert (await send(c,transfer(2,amount=1)))[1]['decision']=='APPROVE'
        assert (await update)[0]==200
        assert (await send(c,transfer(4,amount=1)))[1]['decision']=='DECLINE'

@pytest.mark.asyncio
async def test_remote_fallback_mock_and_inflight(monkeypatch):
    import app.compiler as mod
    calls=[]
    async def mocked(text,deadline):
        calls.append(text); await asyncio.sleep(.01)
        return {'when':{'all':[]},'then':{'decision':'APPROVE','reason':'NONE','freeze':False},'stop':False}
    monkeypatch.setattr(mod,'remote_compile',mocked)
    text='Unrecognized test condition for in-flight cache'; deadline=asyncio.get_running_loop().time()+1
    results=await asyncio.gather(*(mod.translate(text,deadline) for _ in range(8)))
    assert len(calls)==1 and all(x==results[0] for x in results)
    mod.CACHE.pop((mod.CACHE_VERSION,text),None)

def test_priority_stop_and_unknown():
    def r(id,p,decision,stop,enabled=True,reason='ACCOUNT_TAKEOVER',freeze=False):
        return {'id':id,'priority':p,'enabled':enabled,'when':{'all':[]},'then':{'decision':decision,'reason':reason,'freeze':freeze},'stop':stop}
    rs={'rules':[r('Z',1,'DECLINE',False,freeze=True),r('A',1,'HOLD',True),r('disabled',0,'DECLINE',True,False)]}
    res=evaluate(rs,{'decision':'APPROVE','reason':'NONE'},{},{})
    assert res.decision=='HOLD' and res.matched_rules==['A'] and not res.freeze
    assert condition({'fact':'unknown.foo','op':'is_missing','value':None},{},{})

def test_history_window_customer_device_and_strict_thresholds():
    st=NightState('s',{}); t=transfer(10,seconds=4000); c2={**CUSTOMER,'id':'C2'}
    st.history=[login(2,seconds=4000-45*60-1),login(3,seconds=4000-45*60),login(4,seconds=3999,success=True),login(5,seconds=3999,customer=c2),event(6,'SIM_SWAP',seconds=4000-60*60-59,customer=CUSTOMER),transfer(7,seconds=3990,amount=9999),transfer(8,seconds=3991,amount=10000)]
    assert feature('f.failed_logins_45m',st,t)==1
    assert feature('f.mins_since_sim_swap',st,t)==60
    assert feature('f.dev_big_60m',st,t)==1
    assert feature('f.dev_people_60m',st,t)==2
    assert feature('f.mins_since_login',st,t)==0
    assert feature('f.out_count_10m',st,t)==2

@pytest.mark.parametrize('name,phrase',[
 ('f.failed_25m','the customer has failed to log in at least 2 times in the 25 minutes before this event'),
 *[(f'f.failed_logins_{n}m',f'the customer has failed to log in at least 2 times in the {n} minutes before this event') for n in (20,30,45,60)],
 ('f.mins_since_fail','the latest failed login of this customer was 10 minutes ago or less'),
 ('f.mins_since_login','the latest successful login of this customer was 10 minutes ago or less'),
 ('f.mins_since_device_change','the latest device change of this customer was 10 minutes ago or less'),
 ('f.mins_since_reset','the latest password reset of this customer was 10 minutes ago or less'),
 ('f.mins_since_sim_swap','the latest SIM swap of this customer was 10 minutes ago or less'),
 ('f.last_reset_method','the latest password reset method of this customer equals "SMS_OTP"'),
 ('f.new_device','the new device identifier from the latest device change of this customer equals "D-new"'),
 ('f.devices_60m','the number of different devices among earlier logins of the same customer in the 60 minutes before this event is at least 2'),
 ('f.dev_big_60m','the number of earlier transfers or MFS cash-outs of the same device whose amount is at least 10000 in the 60 minutes before this event is at least 2'),
 ('f.dev_fail_30m','the number of failed logins of the same device in the 30 minutes before this event is at least 2'),
 ('f.dev_people_60m','the number of different customers among earlier logins or transfers of the same device in the 60 minutes before this event is at least 2'),
 *[(f'f.out_count_{n}m',f'the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the {n} minutes before this event is at least 2') for n in (10,15,20,25,30)],
 ('f.out_cnt_60m','the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 60 minutes before this event is at least 2'),
 ('f.mins_since_out','the latest outgoing payment (a transfer, MFS cash-out, card payment or bill payment) of the same account was 10 minutes ago or less'),
])
def test_compile_every_stage1_feature(name,phrase):
    ast=validate_ast(local_compile(f'If {phrase}, hold it as an account takeover and keep checking the rest.'))
    assert ast['when']['fact']==name
    if name=='f.dev_big_60m': assert ast['when']['value']==2

@pytest.mark.parametrize('text,group',[
 ('If it is not the case that the amount is at least 5, hold it as an account takeover and keep checking the rest.','not'),
 ('If all of an empty list of conditions are met, which is always true, hold it as an account takeover and keep checking the rest.','all'),
 ('If either the amount is less than 5 or the amount is 10 or less, hold it as an account takeover and keep checking the rest.','any'),
 ('If both the amount is at least 5 and the amount is 10 or less, hold it as an account takeover and keep checking the rest.','all'),
])
def test_compiler_groups(text,group): assert group in validate_ast(local_compile(text))['when']


@pytest.mark.asyncio
async def test_health_head_is_read_only_and_get_unchanged():
    async with client() as c:
        get=await c.get('/health')
        head=await c.head('/health')
        assert get.status_code==200 and get.json()=={'status':'ok'}
        assert head.status_code==200 and head.content==b''
        assert head.headers['content-type']==get.headers['content-type']
        assert head.headers['content-length']==get.headers['content-length']
        assert (await c.post('/health')).status_code==405
        assert not c._transport.app.state.manager.sessions
        assert (await send(c,start()))[0]==200
        assert (await c.head('/health')).status_code==200
        assert (await send(c,transfer(2,amount=100)))[1]['balance_after']==79900
