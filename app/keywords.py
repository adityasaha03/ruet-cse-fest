from .contracts import MONEY_OUT
from .validation import SCHEMAS, ENVELOPE
from dataclasses import dataclass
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
register_memo_features(add)
STAGE4=frozenset('f.'+name for name in MEMO_NAMES)
# Registry reserves exact later milestone names, without enabling untested implementations.
FUTURE_FEATURES=set('cp_senders_30m payers_60m senders_15m senders_to_cp_60m out_sum_15m out_sum_30m out_sum_60m out_sum_90m out_sum_30m_inc out_new_sum_90m agents_90m bills_20m cash_count_60m cash_max_45m cashouts_10m cust_amt_60m tr_max_60m card_30m card_cnt_5m card_count_10m card_txn_15m card_max_120m card_max_30m small_card_10m last_memo last_out_memo'.split())
FUTURE_FEATURES.difference_update(MEMO_NAMES)
KEYWORDS=EVENT_FIELDS|BUILTINS|set(FEATURES)|{'f.'+k for k in FUTURE_FEATURES}
