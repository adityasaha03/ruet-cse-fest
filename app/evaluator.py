import unicodedata
from .contracts import EvalResult,path
from .keywords import KEYWORDS

def eq(a,b): return type(a) is type(b) and a==b

def compare(a,op,b=None):
    if op=='is_missing': return a is None
    if a is None: return False
    if op in ('eq','neq'): return type(a) is type(b) and (a==b if op=='eq' else a!=b)
    if op in ('gt','gte','lt','lte'):
        if type(a) is not int or type(b) is not int: return False
        return {'gt':a>b,'gte':a>=b,'lt':a<b,'lte':a<=b}[op]
    if op in ('in','not_in'):
        if not isinstance(b,list): return False
        hit=any(eq(a,x) for x in b); return hit if op=='in' else not hit
    if op=='contains_any':
        if not isinstance(a,str) or not isinstance(b,list) or any(type(x) is not str for x in b): return False
        norm=lambda s:unicodedata.normalize('NFC',s).lower()
        return any(norm(x) in norm(a) for x in b)
    return False

def leaves(node):
    if 'fact' in node: yield node['fact']
    elif 'not' in node: yield from leaves(node['not'])
    else:
        for c in node.get('all',node.get('any',[])): yield from leaves(c)

def condition(node,event,facts):
    if 'all' in node: return all(condition(c,event,facts) for c in node['all'])
    if 'any' in node: return any(condition(c,event,facts) for c in node['any'])
    if 'not' in node: return not condition(node['not'],event,facts)
    key=node['fact']; v=None
    if key in KEYWORDS: v=path(event,key[6:]) if key.startswith('event.') else facts.get(key)
    return compare(v,node['op'],node.get('value'))

def combine(matches,default):
    if not matches: return EvalResult(default['decision'],[default['reason']],[])
    # Unconfirmed policy, deliberately isolated: winning-decision reasons only.
    decision=max((r['then']['decision'] for r in matches),key=['APPROVE','HOLD','DECLINE'].index)
    codes=list(dict.fromkeys(r['then']['reason'] for r in matches if r['then']['decision']==decision))
    if len(codes)>1 and 'NONE' in codes: codes.remove('NONE')
    return EvalResult(decision,codes,[r['id'] for r in matches],decision=='DECLINE' and any(r['then']['decision']=='DECLINE' and r['then'].get('freeze',False) for r in matches))

def evaluate(ruleset,default,event,facts):
    matches=[]
    for rule in sorted((ruleset or {}).get('rules',[]),key=lambda r:(r['priority'],r['id'])):
        if rule['enabled'] and condition(rule['when'],event,facts):
            matches.append(rule)
            if rule['stop']: break
    return combine(matches,default)
