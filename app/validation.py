import json, re, math
from datetime import datetime, date
from .contracts import APIError, MONEY_IN, MONEY_OUT

S=str; I=int; B=bool
CUSTOMER={'id':S,'segment':{'STUDENT','SALARIED','BUSINESS','ELDERLY','EXPAT_FAMILY','GENERAL'},'age_band':{'18-25','26-35','36-45','46-59','60+'},'account_age_days':I,'last_active_days':I,'avg_monthly_out':I,'home_geo':S}
PAYEE={'account_id':S,'bank':S,'name':S}
ACCOUNT={'account_id':S,'customer_id':S,'balance':I}
CONFIG={'night_start':'ts','night_end':'ts','hold_capacity_per_hour':I,'gap_timeout_ms':I,'accounts':[ACCOUNT],'rules':'rules'}
BASE={'customer':CUSTOMER,'account_id':S,'amount':I}
SCHEMAS={'SESSION_START':{'config':CONFIG},'SESSION_END':{},'RULES_UPDATE':{'rules':'rules'},'LOGIN':{'customer':CUSTOMER,'device_id':S,'geo':S,'success':B},'SIM_SWAP':{'customer':CUSTOMER},'DEVICE_CHANGE':{'customer':CUSTOMER,'old_device_id':S,'new_device_id':S},'PASSWORD_RESET':{'customer':CUSTOMER,'device_id':S,'method':S},'BENEFICIARY_ADD':{'customer':CUSTOMER,'beneficiary':PAYEE},'TRANSFER':{**BASE,'rail':{'NPSB','BEFTN','RTGS','INTERNAL'},'device_id':S,'geo':S,'counterparty':{**PAYEE,'first_seen':'date_or_null'},'memo':'optional'},'MFS_CASHOUT':{**BASE,'agent_id':S,'geo':S,'memo':'optional'},'CARD_TXN':{**BASE,'card_id':S,'merchant':{'id':S,'category':S,'country':S},'entry_mode':{'ONLINE','POS'}},'BILL_PAY':{**BASE,'biller_category':S},'SALARY_CREDIT':{**BASE,'source':S},'REMITTANCE_IN':{**BASE,'source_country':S},'ANALYST_VERDICT':{'ref_seq':I,'verdict':{'FRAUD','LEGIT'}}}
ENVELOPE={'session_id':S,'seq':I,'type':S,'ts':'ts','received_at':'ts'}

def fail(code='INVALID_FIELD'): raise APIError(code)
def timestamp(x):
    if not isinstance(x,str) or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+06:00',x): fail()
    try: return datetime.fromisoformat(x)
    except ValueError: fail()

def check(value, schema, name=''):
    if isinstance(schema,dict):
        if type(value) is not dict: fail()
        out={}
        for k,s in schema.items():
            if k not in value:
                if s=='optional': continue
                fail('MISSING_FIELD')
            if value[k] is None and s not in ('optional','date_or_null'): fail('MISSING_FIELD')
            out[k]=check(value[k],s,k)
        return out
    if isinstance(schema,list):
        if type(value) is not list: fail()
        return [check(v,schema[0]) for v in value]
    if isinstance(schema,set):
        if type(value) is not str or value not in schema: fail()
    elif schema in (S,I,B):
        if type(value) is not schema: fail()
        if schema is I and (value<0 or (name in ('seq','amount','ref_seq','gap_timeout_ms') and value==0)): fail()
    elif schema=='ts': timestamp(value)
    elif schema=='date_or_null':
        if value is not None:
            if type(value) is not str or not re.fullmatch(r'\d{4}-\d\d-\d\d',value): fail()
            try: date.fromisoformat(value)
            except ValueError: fail()
    elif schema=='optional':
        if value is not None and type(value) is not str: fail()
    elif schema=='rules':
        if type(value) is not dict: fail()
    return value

def parse(body):
    try:
        def reject(s): raise ValueError(s)
        def finite_float(s):
            value=float(s)
            if not math.isfinite(value): raise ValueError('nonfinite number')
            return value
        raw=json.loads(body,parse_constant=reject,parse_float=finite_float)
        if type(raw) is not dict: raise ValueError()
    except (ValueError, UnicodeError, RecursionError): fail('MALFORMED_JSON')
    event=check(raw,ENVELOPE)
    if event['type'] not in SCHEMAS: fail('UNKNOWN_TYPE')
    event.update(check(raw,SCHEMAS[event['type']]))
    if timestamp(event['received_at'])<timestamp(event['ts']): fail()
    if event['type']=='SESSION_START':
        if event['seq']!=1: fail()
        c=event['config']
        if timestamp(c['night_end'])<timestamp(c['night_start']): fail()
    return raw,event

def validate_accounts(state,event):
    if event['type'] in MONEY_IN|MONEY_OUT:
        if event['account_id'] not in state.accounts: fail('UNKNOWN_ACCOUNT')
        if event.get('rail')=='INTERNAL' and event['counterparty']['account_id'] not in state.accounts: fail('UNKNOWN_ACCOUNT')

def identity(raw): return json.dumps(raw,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)
