from .contracts import MONEY_OUT
from .validation import SCHEMAS, ENVELOPE
from dataclasses import dataclass
from .feature_batches.card import CARD_NAMES, register_card_features
from .feature_batches.social import MEMO_NAMES, register_memo_features

EVENT_FIELDS=set()
def walk(schema,prefix='event.'):
    for k,v in schema.items():
        if k in ('config','rules'): continue
        if isinstance(v,dict): walk(v,prefix+k+'.')
        else: EVENT_FIELDS.add(prefix+k)
for schema in SCHEMAS.values(): walk(schema)
EVENT_FIELDS.add('event.type')
BUILTINS=set('account.balance txn.hour txn.geo_is_home txn.amount_pct_of_monthly_avg counterparty.is_new counterparty.first_seen_days counterparty.confirmed_fraud counterparty.mins_since_beneficiary_add'.split())
@dataclass(frozen=True)
class Feature:
    key: str
    types: frozenset
    window: int | None
    aggregate: str
    value: str='amount'
    filter_key: str | None=None
    filter_op: str='eq'
    filter_value: object=None
    include_current: bool=False

FEATURES={}
def add(name,key,types,window,aggregate='count',value='amount',filter_key=None,filter_op='eq',filter_value=None,include_current=False):
    FEATURES['f.'+name]=Feature(key,frozenset(types.split() if isinstance(types,str) else types),window,aggregate,value,filter_key,filter_op,filter_value,include_current)
C='customer.id'; A='account_id'; D='device_id'; P='counterparty.account_id'; K='card_id'; L='LOGIN'; T='TRANSFER'; M='MFS_CASHOUT'
add('failed_25m',C,L,25,filter_key='success',filter_value=False)
for n in (20,30,45,60): add(f'failed_logins_{n}m',C,L,n,filter_key='success',filter_value=False)
for name,typ,success in [('fail',L,False),('login',L,True),('device_change','DEVICE_CHANGE',None),('reset','PASSWORD_RESET',None),('sim_swap','SIM_SWAP',None)]:
    add('mins_since_'+name,C,typ,None,'minutes_since',filter_key='success' if success is not None else None,filter_value=success)
add('last_reset_method',C,'PASSWORD_RESET',None,'latest','method')
add('new_device',C,'DEVICE_CHANGE',None,'latest','new_device_id')
add('devices_60m',C,L,60,'distinct','device_id')
add('dev_big_60m',D,T+' '+M,60,filter_key='amount',filter_op='gte',filter_value=10000)
add('dev_fail_30m',D,L,30,filter_key='success',filter_value=False)
add('dev_people_60m',D,L+' '+T,60,'distinct',C)
for n in (10,15,20,25,30): add(f'out_count_{n}m',A,MONEY_OUT,n)
add('out_cnt_60m',A,MONEY_OUT,60)
add('mins_since_out',A,MONEY_OUT,None,'minutes_since')
STAGE1=frozenset(FEATURES)
# Order 2 — Mule activity: exactly the published RL keyword definitions.
for name,window,current in [('cp_senders_30m',30,True),('payers_60m',60,False),('senders_15m',15,True),('senders_to_cp_60m',60,True)]:
    add(name,P,T,window,'distinct',A,include_current=current)
for n in (15,30,60,90): add(f'out_sum_{n}m',A,MONEY_OUT,n,'sum')
add('out_sum_30m_inc',A,MONEY_OUT,30,'sum',include_current=True)
add('out_new_sum_90m',A,T,90,'sum',filter_key='counterparty.first_seen',filter_op='is_missing')
add('agents_90m',A,M,90,'distinct','agent_id',include_current=True)
add('bills_20m',A,'BILL_PAY',20)
add('cash_count_60m',C,M,60)
add('cash_max_45m',A,M,45,'max')
add('cashouts_10m',A,M,10)
add('cust_amt_60m',C,T+' '+L,60,'sum')
add('tr_max_60m',A,T,60,'max')
STAGE2=frozenset(FEATURES)-STAGE1
register_card_features(add)
STAGE3=frozenset('f.'+name for name in CARD_NAMES)
register_memo_features(add)
STAGE4=frozenset('f.'+name for name in MEMO_NAMES)
# Reserve only the nine remaining published features for subsequent milestones.
FUTURE_FEATURES=set('card_30m card_cnt_5m card_count_10m card_txn_15m card_max_120m card_max_30m small_card_10m last_memo last_out_memo'.split())
FUTURE_FEATURES.difference_update(CARD_NAMES)
FUTURE_FEATURES.difference_update(MEMO_NAMES)
KEYWORDS=EVENT_FIELDS|BUILTINS|set(FEATURES)|{'f.'+k for k in FUTURE_FEATURES}
