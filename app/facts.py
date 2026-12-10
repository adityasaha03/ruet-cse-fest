from datetime import datetime,date
from .contracts import MONEY_OUT,path
from .keywords import BUILTINS,KEYWORDS
from .features import feature
from .evaluator import leaves

def builtin(key,state,e):
    if e['type'] not in MONEY_OUT: return None
    t=datetime.fromisoformat(e['ts']); c=e['customer']
    if key=='account.balance': return state.balances[e['account_id']]
    if key=='txn.hour': return t.hour
    if key=='txn.geo_is_home': return e['geo']==c['home_geo'] if 'geo' in e else None
    if key=='txn.amount_pct_of_monthly_avg': return e['amount']*100//max(1,c['avg_monthly_out'])
    if e['type']!='TRANSFER': return None
    p=e['counterparty']; first=p['first_seen']
    if key=='counterparty.is_new': return first is None
    if key=='counterparty.first_seen_days': return (t.date()-date.fromisoformat(first)).days if first is not None else None
    if key=='counterparty.confirmed_fraud': return p['account_id'] in state.confirmed_fraud
    if key=='counterparty.mins_since_beneficiary_add':
        for old in reversed(state.history):
            if old['type']=='BENEFICIARY_ADD' and path(old,'customer.id')==c['id'] and path(old,'beneficiary.account_id')==p['account_id']:
                return int((t-datetime.fromisoformat(old['ts'])).total_seconds()//60)
    return None

def compute_facts(state,event):
    keys={k for r in (state.ruleset or {}).get('rules',[]) if r['enabled'] for k in leaves(r['when']) if not k.startswith('event.') and k in KEYWORDS}
    return {k:builtin(k,state,event) if k in BUILTINS else feature(k,state,event) for k in sorted(keys)}
