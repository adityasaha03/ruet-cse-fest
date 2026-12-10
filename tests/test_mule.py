"""Order 2 acceptance tests. Expected values are independent of registry metadata."""
import asyncio
import copy
import pytest
from app.compiler import local_compile, validate_ast
from app.contracts import NightState
from app.features import feature
from app.keywords import STAGE1, STAGE2, FEATURES, FUTURE_FEATURES
from test_nightwatch import CUSTOMER, event, transfer, login, start, rules, client, send

C2={**CUSTOMER,'id':'C-2'}
P={'account_id':'X-1','bank':'External','name':'Payee','first_seen':None}
P2={**P,'account_id':'X-2'}
KNOWN={**P,'first_seen':'2026-12-01'}
A='A-113'; B='A-2'; C='A-3'
NOW=7200

def tr(seq,seconds=NOW,account_id=A,customer=CUSTOMER,amount=100,counterparty=P,**kw):
    return transfer(seq,seconds=seconds,account_id=account_id,customer=copy.deepcopy(customer),amount=amount,counterparty=copy.deepcopy(counterparty),**kw)

def cash(seq,seconds=NOW,account=A,customer=CUSTOMER,amount=100,agent='agent1',sid='S-test'):
    return event(seq,'MFS_CASHOUT',sid,seconds,customer=customer,account_id=account,amount=amount,agent_id=agent,geo='Dhaka')

def bill(seq,seconds=NOW,account=A,amount=100,customer=CUSTOMER):
    return event(seq,'BILL_PAY',seconds=seconds,customer=customer,account_id=account,amount=amount,biller_category='GAS')

def card(seq,seconds=NOW,account=A,amount=100):
    return event(seq,'CARD_TXN',seconds=seconds,customer=CUSTOMER,account_id=account,amount=amount,card_id='card',merchant={'id':'merchant','category':'GROCERY','country':'BD'},entry_mode='POS')

PHRASES={
 'cp_senders_30m':'the number of different sender accounts among transfers to the same payee in the 30 minutes before this event including the current event',
 'payers_60m':'the number of distinct sending accounts among earlier transfers to the same payee in the 60 minutes before this event excluding the current event',
 'senders_15m':'the number of different accounts that sent transfers to this payee in the last 15 minutes including this transfer',
 'senders_to_cp_60m':'the number of distinct sender accounts among transfers to the same payee in the last 60 minutes including this one',
 'out_sum_30m_inc':'the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 30 minutes before this event including the current event',
 'out_new_sum_90m':'the sum of amounts of earlier transfers from the same account to new payees in the last 90 minutes',
 'agents_90m':'the number of different agents among MFS cash-outs of the same account in the 90 minutes before this event including this cash-out',
 'bills_20m':'the number of earlier bill payments of the same account in the 20 minutes before this event',
 'cash_count_60m':'the number of earlier MFS cash-outs of the same customer in the 60 minutes before this event',
 'cash_max_45m':'the largest amount among earlier MFS cash-outs of the same account in the 45 minutes before this event',
 'cashouts_10m':'the number of earlier MFS cash-outs of the same account in the 10 minutes before this event',
 'cust_amt_60m':'the sum of amounts over earlier transfers or logins of the same customer in the 60 minutes before this event',
 'tr_max_60m':'the largest amount among earlier transfers of the same account in the 60 minutes before this event',
 **{f'out_sum_{n}m':f'the sum of amounts of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the {n} minutes before this event' for n in (15,30,60,90)}
}

def text(phrase,threshold=2,decision='hold',end='keep checking the rest'):
    return f'If {phrase} is at least {threshold}, {decision} it as mule activity and {end}.'

@pytest.mark.parametrize('key,phrase',PHRASES.items())
def test_compiler_each_feature(key,phrase):
    ast=validate_ast(local_compile(text(phrase,7)))
    assert ast=={'when':{'fact':'f.'+key,'op':'gte','value':7},'then':{'decision':'HOLD','reason':'MULE_ACTIVITY','freeze':False},'stop':False}

@pytest.mark.parametrize('phrase,key',[
 ('the total amount of earlier transfers, MFS cash-outs, card payments or bill payments of this account in the last 17 minutes','unknown.out_sum_17m'),
 ('the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of this account in the last 60 minutes including this event','unknown.out_sum_60m_inc'),
 ('the number of different sending accounts among earlier transfers to the same payee in the last 30 minutes excluding this event','unknown.payee_senders_30m'),
 ('the number of earlier MFS cash-outs of this customer in the last 10 minutes','unknown.customer_cash_count_10m'),
 ('the number of earlier MFS cash-outs of this account in the last 60 minutes','unknown.account_cash_count_60m'),
 ('the number of distinct agents from MFS cash-outs of this account in the last 90 minutes excluding this event','unknown.agents_90m'),
])
def test_undefined_features_are_not_nearest_match(phrase,key):
    ast=validate_ast(local_compile(text(phrase))); assert ast['when']['fact']==key

@pytest.mark.parametrize('phrase,key',[
 ('the sum of amounts of earlier transfers of the same account whose payee first payment date is missing or null in the last 90 minutes','out_new_sum_90m'),
 ('the total amount of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of this account in the last 30 minutes, the current event also counts','out_sum_30m_inc'),
 ('the number of different sending accounts among transfers to this payee in the last 60 minutes, including this one','senders_to_cp_60m'),
])
def test_phrase_variants(phrase,key):
    assert validate_ast(local_compile(text(phrase)))['when']=={'fact':'f.'+key,'op':'gte','value':2}


def test_registry_and_stage_boundary():
    assert set(PHRASES)=={k[2:] for k in STAGE2}
    assert len(STAGE1)==23 and len(STAGE2)==17 and not STAGE1 & STAGE2
    assert (STAGE1 | STAGE2) <= set(FEATURES)
    later={"f."+k for k in ("card_30m card_cnt_5m card_count_10m card_txn_15m card_max_120m card_max_30m small_card_10m last_memo last_out_memo").split()}
    implemented=set(FEATURES)-(STAGE1|STAGE2)
    reserved={"f."+k for k in FUTURE_FEATURES}
    assert implemented | reserved == later
    assert not set(FEATURES) & reserved

@pytest.mark.parametrize('name,expected',[
 ('cp_senders_30m',3),('payers_60m',3),('senders_15m',2),('senders_to_cp_60m',4),
])
def test_payee_distinct_exact_boundary(name,expected):
    st=NightState('S-test',{}); cur=tr(12,account_id=C)
    st.history=[tr(2,NOW-3601,account_id='expired'),tr(3,NOW-3600,account_id='old'),tr(4,NOW-1800,account_id=A),tr(5,NOW-900,account_id=B),tr(6,NOW-1,account_id=B),tr(7,NOW,account_id=B),tr(8,NOW-1,account_id='other-payee',counterparty=P2),tr(9,NOW+1,account_id='future')]
    assert feature('f.'+name,st,cur)==expected
    missing=cash(13); assert feature('f.'+name,st,missing) is None
    cur['account_id']=B
    assert feature('f.'+name,st,cur)==expected-(name!='payers_60m')
    assert feature('f.'+name,NightState('s',{}),cur)==(0 if name=='payers_60m' else 1)

@pytest.mark.parametrize('name,expected',[
 ('out_sum_15m',600),('out_sum_30m',1000),('out_sum_60m',1500),('out_sum_90m',2100),('out_sum_30m_inc',1700),('out_new_sum_90m',1300),('tr_max_60m',500),('bills_20m',1),('cashouts_10m',1),('cash_max_45m',200),('agents_90m',1),('cash_count_60m',2),('cust_amt_60m',1600),
])
def test_aggregate_independent_values(name,expected):
    st=NightState('S-test',{}); cur=tr(30,amount=700)
    st.history=[tr(2,NOW-5401,amount=9000),tr(3,NOW-5400,amount=600),tr(4,NOW-3600,amount=500,counterparty=KNOWN),tr(5,NOW-1800,amount=400),tr(6,NOW-900,amount=300),cash(7,NOW-600,amount=200),bill(8,NOW-1,amount=100),cash(9,NOW-1,account=B,amount=900),tr(10,NOW-1,account_id=B,amount=400),login(11,seconds=NOW-2),event(12,'SALARY_CREDIT',seconds=NOW-1,customer=CUSTOMER,account_id=A,amount=9999,source='employer'),tr(13,NOW+1,amount=9999)]
    # New payees: 600+400+300 = 1300; account sum includes all prior eligible outgoing attempts.
    # customer sum is 500+400+300+400; a login has no amount.
    assert feature('f.'+name,st,cur)==expected
    if name.startswith('cash_max') or name.startswith('tr_max'): empty=None
    elif name=='out_sum_30m_inc': empty=700
    else: empty=0
    assert feature('f.'+name,NightState('s',{}),cur)==empty
    del cur['customer' if name in ('cash_count_60m','cust_amt_60m') else 'account_id']
    assert feature('f.'+name,st,cur) is None


def test_inclusive_agent_and_ineligible_current_and_missing_values():
    st=NightState('s',{}); st.history=[cash(2,NOW-5401,agent='expired'),cash(3,NOW-5400,agent='first'),cash(4,NOW-1,agent='first'),cash(5,NOW-1,account=B,agent='other'),cash(6,NOW-1,agent='second')]
    assert feature('f.agents_90m',st,cash(7,agent='third'))==3
    assert feature('f.agents_90m',st,cash(7,agent='first'))==2
    assert feature('f.agents_90m',st,tr(7))==2
    assert feature('f.cash_max_45m',st,cash(7,amount=9000))==100
    assert feature('f.out_sum_30m_inc',st,event(8,'SALARY_CREDIT',seconds=NOW,account_id=A,amount=9999,customer=CUSTOMER,source='e'))==200
    row=tr(9,NOW-2,amount=99); del row['counterparty']['first_seen']; st.history.append(row)
    row2=tr(10,NOW-2,amount=999); del row2['amount']; st.history.append(row2)
    assert feature('f.out_new_sum_90m',st,tr(11))==99
    # Type-sensitive distinct aggregation (validated event IDs are strings).
    st.history=[cash(1,NOW-1,agent='1'),cash(2,NOW-1,agent=1),cash(3,NOW-1,agent=True)]
    assert feature('f.agents_90m',st,tr(4))==3


def get_state(c,sid='S-test'): return c._transport.app.state.manager.sessions[sid].state

def with_third(s):
    s['config']['accounts'].append({'account_id':C,'customer_id':'C-3','balance':20000}); return s

@pytest.mark.asyncio
async def test_mule_three_senders_live_rules_update_and_isolation():
    # A held and a declined attempt still count; an invalid attempt and duplicates do not.
    first_rule='If the amount is equal to 1000, decline it as mule activity and keep checking the rest.'
    second_rule='If the amount is equal to 2000, hold it as mule activity and keep checking the rest.'
    rule=text(PHRASES['senders_to_cp_60m'],3,'decline',"don't check any further rules")
    audit=text(PHRASES['payers_60m'],99)
    async with client() as c:
        assert (await send(c,with_third(start(r=rules(first_rule,second_rule)))))[0]==200
        assert (await send(c,with_third(start('other',r=rules(rule,audit)))))[0]==200
        e=tr(2,seconds=0,amount=1000); answer=await send(c,e); assert answer[1]['decision']=='DECLINE'; assert await send(c,e)==answer
        invalid=tr(3,seconds=300,amount=2000,account_id='unknown'); assert await send(c,invalid)==(400,{'error':'UNKNOWN_ACCOUNT'})
        assert (await send(c,tr(3,seconds=300,amount=2000,account_id=B,customer=C2)))[1]['decision']=='HOLD'
        assert (await send(c,event(4,'RULES_UPDATE',seconds=301,rules=rules(rule,audit,text(PHRASES['cp_senders_30m'],99),text(PHRASES['senders_15m'],99)))))[0]==200
        e3=tr(5,seconds=600,amount=3000,account_id=C,customer={**CUSTOMER,'id':'C-3'})
        b=(await send(c,e3))[1]; assert b['decision']=='DECLINE'; assert b['reason_codes']==['MULE_ACTIVITY']; assert b['matched_rules']==['R0']; assert b['balance_after']==20000
        assert b['facts']=={'f.payers_60m':2,'f.senders_to_cp_60m':3,'f.cp_senders_30m':3,'f.senders_15m':3}
        assert get_state(c).balances=={A:80000,B:18000,C:20000}
        other=(await send(c,{**e3,'seq':2,'session_id':'other'}))[1]; assert other['decision']=='APPROVE' and other['facts']=={'f.payers_60m':0,'f.senders_to_cp_60m':1}

@pytest.mark.asyncio
async def test_confirmed_payee_verdict_and_nonretroactive_balances():
    r='If whether the payee is confirmed fraudulent equals true, decline it as mule activity, freeze the account and don\'t check any further rules.'
    async with client() as c:
        await send(c,start()); a=tr(2,seconds=60,amount=1000); before=await send(c,a); assert before[1]['decision']=='APPROVE'
        await send(c,event(3,'RULES_UPDATE',seconds=61,rules=rules(r)))
        second=await send(c,tr(4,seconds=62,amount=2000)); assert second[1]['facts']=={'counterparty.confirmed_fraud':False}
        await send(c,event(5,'ANALYST_VERDICT',seconds=63,ref_seq=2,verdict='FRAUD'))
        b=(await send(c,tr(6,seconds=64,account_id=B,customer=C2)))[1]; assert b['facts']=={'counterparty.confirmed_fraud':True}; assert b['decision']=='DECLINE' and b['actions']==[{'type':'FREEZE','account_id':B}]
        assert await send(c,a)==before; assert get_state(c).balances=={A:77000,B:20000}
        assert get_state(c).frozen=={B}
        # An external confirmed-fraud payee does not freeze the destination.
        assert P['account_id'] in get_state(c).confirmed_fraud

@pytest.mark.asyncio
@pytest.mark.parametrize('verdict,final_source,final_dest',[('LEGIT',65000,35000),('FRAUD',80000,20000)])
async def test_mule_internal_hold_release_capture_no_synthetic_history(verdict,final_source,final_dest):
    r='If the amount is at least 15000, hold it as mule activity and keep checking the rest.'
    p={**P,'account_id':B}
    async with client() as c:
        await send(c,start(r=rules(r)))
        e=tr(2,seconds=60,amount=15000,counterparty=p,rail='INTERNAL'); b=(await send(c,e))[1]; assert b['balance_after']==65000 and b['decision']=='HOLD'
        st=get_state(c); assert st.balances[B]==20000
        await send(c,event(3,'ANALYST_VERDICT',seconds=61,ref_seq=2,verdict=verdict)); await send(c,event(4,'ANALYST_VERDICT',seconds=62,ref_seq=2,verdict=verdict))
        assert st.balances=={A:final_source,B:final_dest}; assert len(st.history)==4
        assert feature('f.out_sum_30m',st,tr(5,seconds=63,account_id=B,customer=C2))==0
        assert feature('f.out_sum_30m',st,tr(5,seconds=63))==15000
        assert st.confirmed_fraud==({B} if verdict=='FRAUD' else set())

@pytest.mark.asyncio
async def test_capacity_rollover_midnight_and_frozen_credit():
    r='If the amount is at least 1, hold it as mule activity and keep checking the rest.'
    async with client() as c:
        await send(c,start(r=rules(r),cap=1)); a=tr(2,seconds=5397,amount=1000)
        assert (await send(c,a))[1]['decision']=='HOLD'
        await send(c,event(3,'ANALYST_VERDICT',seconds=5398,ref_seq=2,verdict='LEGIT'))
        b=(await send(c,tr(4,seconds=5399,amount=1000)))[1]; assert b['decision']=='APPROVE' and b['reason_codes']==['HOLD_CAPACITY_EXCEEDED'] and b['matched_rules']==['R0']
        b=(await send(c,tr(5,seconds=5400,amount=1000)))[1]; assert b['decision']=='HOLD'; assert b['balance_after']==77000
        freeze='If the amount is at least 1, decline it as mule activity, freeze the account and don\'t check any further rules.'
        await send(c,event(6,'RULES_UPDATE',seconds=5401,rules=rules(freeze))); await send(c,tr(7,seconds=5402,account_id=B,customer=C2));
        b=(await send(c,event(8,'REMITTANCE_IN',seconds=5403,customer=C2,account_id=B,amount=500,source_country='AE')))[1]; assert b['decision']=='APPROVE' and b['balance_after']==20500
        await send(c,event(9,'RULES_UPDATE',seconds=5404,rules=rules())); p={**P,'account_id':B}
        b=(await send(c,tr(10,seconds=5405,amount=100,counterparty=p,rail='INTERNAL')))[1]; assert b['decision']=='APPROVE'; assert get_state(c).balances[B]==20600
        assert (await send(c,tr(11,seconds=5406,amount=100,account_id=B,customer=C2)))[1]['reason_codes']==['ACCOUNT_FROZEN']
        assert (await send(c,tr(12,seconds=5407,amount=999999,counterparty=p,rail='INTERNAL')))[1]['reason_codes']==['INSUFFICIENT_FUNDS']
        assert await send(c,tr(13,seconds=5408,rail='INTERNAL'))==(400,{'error':'UNKNOWN_ACCOUNT'})
        # Self transfer is permitted by schema and conserves available balance.
        p={**P,'account_id':A}; balance=get_state(c).balances[A]
        assert (await send(c,tr(13,seconds=5408,amount=5,counterparty=p,rail='INTERNAL')))[1]['balance_after']==balance

@pytest.mark.parametrize('phrase,key,op,value',[
 ('3 or more different accounts have sent transfers to the same payee in the 30 minutes before this one, including this transfer','cp_senders_30m','gte',3),
 ('the sum of earlier transfers to payees that this account has never paid before in the last 90 minutes is at least 2000','out_new_sum_90m','gte',2000),
 ('the sum of amounts over the earlier transfers or logins of this customer in the last 60 minutes is missing or null','cust_amt_60m','is_missing',None),
 ('the number of distinct sending accounts to the same payee over the last 15 minutes, counting the current transfer too, is at least 3','senders_15m','gte',3),
 ('the payee has received transfers from at least 3 distinct accounts in the last 15 minutes counting this one','senders_15m','gte',3),
 ('the account has made at least 2 bill payments in the last 20 minutes','bills_20m','gte',2),
 ('the total amount of transfers, MFS cash-outs, card payments or bill payments of this account in the last 30 minutes is at least 6000','out_sum_30m','gte',6000),
])
def test_natural_paraphrases(phrase,key,op,value):
    ast=validate_ast(local_compile(f'If {phrase}, hold it as mule activity and keep checking the rest.'))
    assert ast['when']=={'fact':'f.'+key,'op':op,'value':value}


def test_nested_mule_and_outcome_first():
    p=f"Hold it as mule activity when both {PHRASES['out_sum_30m_inc']} is at least 6000 and {PHRASES['cashouts_10m']} is at least 2. Once that matches, keep checking the rest."
    assert validate_ast(local_compile(p))['when']=={'all':[{'fact':'f.out_sum_30m_inc','op':'gte','value':6000},{'fact':'f.cashouts_10m','op':'gte','value':2}]}

@pytest.mark.parametrize('name,window,kind,inc',[
 ('out_sum_15m',15,'sum',False),('out_sum_30m',30,'sum',False),('out_sum_60m',60,'sum',False),('out_sum_90m',90,'sum',False),('out_sum_30m_inc',30,'sum',True),('out_new_sum_90m',90,'new',False),('tr_max_60m',60,'max',False),('bills_20m',20,'bill',False),('cashouts_10m',10,'cash',False),('cash_max_45m',45,'cashmax',False),('agents_90m',90,'agent',True),('cash_count_60m',60,'cash',False),('cust_amt_60m',60,'sum',False),
])
def test_every_non_payee_window_edge(name,window,kind,inc):
    st=NightState('s',{}); edge=NOW-window*60
    def row(seq,t,n):
        if kind=='bill': return bill(seq,t,amount=n)
        if kind in ('cash','cashmax','agent'): return cash(seq,t,amount=n,agent=str(n))
        return tr(seq,t,amount=n)
    st.history=[row(1,edge-1,999),row(2,edge,10),row(3,NOW,20),row(4,NOW+1,888)]
    cur=row(5,NOW,30)
    expected=2 if kind in ('bill','cash') else 3 if kind=='agent' else 20 if kind in ('max','cashmax') else 60 if inc else 30
    assert feature('f.'+name,st,cur)==expected

@pytest.mark.asyncio
async def test_all_mule_facts_through_real_pipeline_with_four_outgoing_types():
    # Distinct independently calculated results for all 17 facts in one response.
    async with client() as c:
        await send(c,start()); await send(c,tr(2,seconds=0,amount=1000)); await send(c,cash(3,seconds=60,amount=2000)); await send(c,card(4,seconds=120,amount=3000)); await send(c,bill(5,seconds=180,amount=4000)); await send(c,login(6,seconds=181))
        await send(c,event(7,'SALARY_CREDIT',seconds=182,customer=CUSTOMER,account_id=A,amount=500,source='employer'))
        texts=[text(p,99999999) for p in PHRASES.values()]
        assert (await send(c,event(8,'RULES_UPDATE',seconds=183,rules=rules(*texts))))[0]==200
        e=tr(9,seconds=184,amount=5000)
        b=(await send(c,e))[1]; assert b['decision']=='APPROVE' and b['balance_after']==65500 and b['matched_rules']==[]
        assert b['facts']=={'f.cp_senders_30m':1,'f.payers_60m':1,'f.senders_15m':1,'f.senders_to_cp_60m':1,'f.out_sum_15m':10000,'f.out_sum_30m':10000,'f.out_sum_60m':10000,'f.out_sum_90m':10000,'f.out_sum_30m_inc':15000,'f.out_new_sum_90m':1000,'f.agents_90m':1,'f.bills_20m':1,'f.cash_count_60m':1,'f.cash_max_45m':2000,'f.cashouts_10m':1,'f.cust_amt_60m':1000,'f.tr_max_60m':1000}

@pytest.mark.asyncio
async def test_declined_transfer_fraud_verdict_and_out_of_order_mule():
    r='If the amount is equal to 1000, decline it as mule activity and keep checking the rest.'
    check='If whether the payee is confirmed fraudulent equals true, hold it as mule activity and keep checking the rest.'
    async with client() as c:
        await send(c,start(r=rules(r,check)))
        late=asyncio.create_task(send(c,event(3,'ANALYST_VERDICT',seconds=61,ref_seq=2,verdict='FRAUD')))
        await asyncio.sleep(.01); assert not late.done()
        d=(await send(c,tr(2,seconds=60,amount=1000)))[1]; assert d['decision']=='DECLINE' and d['balance_after']==80000
        assert (await late)[0]==200
        b=(await send(c,tr(4,seconds=62,account_id=B,customer=C2,amount=500)))[1]
        assert b['decision']=='HOLD' and b['facts']['counterparty.confirmed_fraud'] is True and b['balance_after']==19500
        assert get_state(c).balances[A]==80000

def test_new_payee_filter_missing_operator_is_not_outer_missing():
    phrase='the sum of amounts of earlier transfers of the same account whose payee first payment date is missing or null in the last 90 minutes'
    ast=validate_ast(local_compile(f'If {phrase} is missing or null, hold it as mule activity and keep checking the rest.'))
    assert ast['when']=={'fact':'f.out_new_sum_90m','op':'is_missing','value':None}

def test_outgoing_sum_customer_scope_not_mapped_to_account_scope():
    phrase='the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same customer in the last 30 minutes'
    assert validate_ast(local_compile(text(phrase)))['when']['fact']=='unknown.customer_out_sum_30m'
