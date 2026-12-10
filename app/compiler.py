"""English -> restricted AST. Local grammar first; optional async API fallback.
No arbitrary code or transaction data reaches the compiler.
"""
import asyncio, json, os, re, unicodedata, logging
from collections import OrderedDict
from weakref import WeakKeyDictionary
from copy import deepcopy
import httpx
from .contracts import CompileError, DECISIONS, REASONS
from .keywords import KEYWORDS, FEATURES, FUTURE_FEATURES
from .feature_batches.card import link_card_fact, card_threshold_text
from .feature_batches.social import memo_fact, quoted_memo_values, split_memo_list_group

log=logging.getLogger(__name__)
CACHE=OrderedDict()
CACHE_LIMIT=2048
INFLIGHT={}
SEM=WeakKeyDictionary()
CACHE_VERSION="stage6-v1"
OPS={'eq','neq','gt','gte','lt','lte','in','not_in','contains_any','is_missing'}
REASON_TEXT={'account takeover':'ACCOUNT_TAKEOVER','mule activity':'MULE_ACTIVITY','social engineering scam':'SOCIAL_ENGINEERING_SCAM','card testing':'CARD_TESTING','dormant reactivation':'DORMANT_REACTIVATION','no fraud reason':'NONE'}

# Preserve every literal; normalize grammar only.
def protect(text):
    values=[]
    def sub(m):
        values.append(m.group(0)[1:-1]); return f'§q{len(values)-1}§'
    text=re.sub(r'"[^"\n]*"',sub,text)
    return re.sub(r'\s+',' ',text.replace('’',"'").replace('‘',"'").lower()).strip(),values

def outcome(s):
    matches=list(re.finditer(r'\b(approve|hold|decline)\s+it\b',s))
    if len(matches)!=1: raise CompileError('outcome missing/ambiguous')
    decision=matches[0].group(1).upper()
    # Reason phrase only near the action, not keywords inside the condition.
    tail=s[matches[0].end():]
    reasons=[v for k,v in REASON_TEXT.items() if re.search(r'(?:as (?:an? )?|with )'+re.escape(k)+r'\b',tail)]
    if len(reasons)!=1: raise CompileError('reason missing/ambiguous')
    stop="don't check any further rules" in s; cont='keep checking the rest' in s
    if stop==cont: raise CompileError('stop missing/ambiguous')
    freeze='freeze the account' in s
    if freeze and decision!='DECLINE': raise CompileError('invalid freeze')
    return {'decision':decision,'reason':reasons[0],'freeze':freeze},stop

def window_of(s):
    m=re.search(r'\b(\d+)\s+minutes?\s+(?:before|preceding|prior to)',s) or re.search(r'\b(?:last|past|previous|preceding)\s+(\d+)\s+minutes?\b',s)
    return int(m.group(1)) if m else None


def mule_feature(s):
    """Resolve only recognizable table-defined aggregate descriptions.

    In particular, distinguish same payee vs same account/customer, and
    previous-only vs current-inclusive. Return a missing keyword for a
    recognizable but undefined window/inclusion, not a nearest match.
    """
    w=window_of(s)
    if w is None: return None
    distinct=bool(re.search(r'\b(?:different|distinct|unique|separate)\b',s))
    total=bool(re.search(r'\b(?:sum|total|combined|aggregate)\b',s))
    largest=bool(re.search(r'\b(?:largest|maximum|highest|biggest)\b',s))
    count=bool(re.search(r'\b(?:number|count|times|made|sent|received|at least|more than|or more)\b',s))
    current=bool(re.search(r'\b(?:includ(?:e|es|ed|ing)|count(?:s|ing)?|plus|as well as)\s+(?:the |this )?(?:current (?:event|payment|transfer|transaction|cash-out|one)|this (?:event|payment|transfer|transaction|cash-out|one)|this one)\b|\b(?:current event|this (?:event|one|transfer|payment|transaction|cash-out))\s+(?:also |too )?counts?\b|\b(?:including|counting)\s+this\b',s))
    excluded=bool(re.search(r'\b(?:exclud(?:e|es|ed|ing)|not counting|without)\s+(?:the |this )?(?:current (?:event|payment|transfer|transaction|cash-out|one)|this (?:event|payment|transfer|transaction|cash-out|one)|this one)\b|\b(?:current event|this (?:event|one|transfer|payment|transaction|cash-out))\s+(?:does not count|is excluded)\b',s))
    if current and excluded: raise CompileError('ambiguous current-event inclusion')
    payee=bool(re.search(r'\b(?:payees?|counterpart(?:y|ies)|recipients?|beneficiar(?:y|ies)|destination accounts?)\b',s))
    customer=bool(re.search(r'\b(?:same|this|current|the) customer\b|\bcustomer.s\b',s))
    account=bool(re.search(r'\b(?:same|this|current|the|source|sender) account\b|\baccount.s\b',s))
    transfer=bool(re.search(r'\btransfers?\b',s))
    cash=bool(re.search(r'\b(?:mfs cash[- ]?outs?|cash[- ]?outs?)\b',s))
    bills=bool(re.search(r'\bbill payments?\b|\bbills\b',s))
    outgoing='outgoing payment' in s or (transfer and cash and 'card' in s and bills)
    def known(name): return 'f.'+name if 'f.'+name in FEATURES else 'unknown.'+name
    if payee and distinct and (transfer or re.search(r'\b(?:senders?|payers?|sending accounts?)\b',s)) and re.search(r'\b(?:senders?|payers?|accounts?|account_id)\b',s):
        if w==60: return known('senders_to_cp_60m' if current else 'payers_60m')
        if w in (15,30) and current: return known('senders_15m' if w==15 else 'cp_senders_30m')
        return f'unknown.payee_senders_{w}m'+('_inc' if current else '')
    if distinct and cash and 'agent' in s and account:
        return known('agents_90m') if w==90 and current else f'unknown.agents_{w}m'+('_inc' if current else '')
    if total and transfer and account and payee and re.search(r'\b(?:new|never paid|never previously paid|first_seen|first (?:payment|paid)|first seen)\b',s):
        return known('out_new_sum_90m') if w==90 and not current else f'unknown.out_new_sum_{w}m'+('_inc' if current else '')
    if total and outgoing:
        if account and not customer: return known(f'out_sum_{w}m'+('_inc' if current else ''))
        if customer and not account: return f'unknown.customer_out_sum_{w}m'+('_inc' if current else '')
        raise CompileError('unresolved outgoing sum grouping')
    if total and transfer and 'login' in s and customer and not outgoing:
        return known('cust_amt_60m') if w==60 and not current else f'unknown.cust_amt_{w}m'+('_inc' if current else '')
    if not outgoing and cash and not transfer and not bills:
        if largest and account: return known('cash_max_45m') if w==45 and not current else f'unknown.cash_max_{w}m'+('_inc' if current else '')
        if count and not (distinct or total or largest):
            if customer and not account: return known('cash_count_60m') if w==60 and not current else f'unknown.customer_cash_count_{w}m'+('_inc' if current else '')
            if account: return known('cashouts_10m') if w==10 and not current else f'unknown.account_cash_count_{w}m'+('_inc' if current else '')
    if not outgoing and bills and account and not transfer and not cash and count and not (total or largest or distinct):
        return known('bills_20m') if w==20 and not current else f'unknown.bills_{w}m'+('_inc' if current else '')
    if transfer and not (cash or bills or outgoing or payee or 'login' in s) and largest and account:
        return known('tr_max_60m') if w==60 and not current else f'unknown.tr_max_{w}m'+('_inc' if current else '')
    return None


# Canonical fact linking: local grammar deliberately refuses unsupported paraphrases.
def fact_for(s):
    s=s.strip(' ,.:;')
    historical_memo=memo_fact(s)
    if historical_memo is not None: return historical_memo
    mule=mule_feature(s)
    if mule is not None: return mule
    if 'transfer to a payee' in s and ('never paid' in s or 'new payee' in s): return 'counterparty.is_new'
    if 'payee' in s or 'beneficiary' in s or 'counterparty' in s:
        if ('never paid' in s or 'payee is new' in s or 'new payee' in s or 'payee was new' in s or 'whether the payee is new' in s): return 'counterparty.is_new'
        if 'confirmed' in s and ('fraud' in s or 'fraudster' in s): return 'counterparty.confirmed_fraud'
        if ('minutes' in s or 'mins' in s) and ('added' in s or 'beneficiary add' in s): return 'counterparty.mins_since_beneficiary_add'
        if 'days' in s and ('first paid' in s or 'first payment' in s): return 'counterparty.first_seen_days'
        if 'first paid' in s or 'first payment' in s: return 'event.counterparty.first_seen'
        if 'bank' in s: return 'event.counterparty.bank'
        if 'name' in s: return 'event.counterparty.name'
        if 'account' in s: return 'event.counterparty.account_id'
    window_match=re.search(r'\b(\d+)\s+minutes?\s+(?:before|preceding|prior to)',s) or re.search(r'\b(?:last|past|previous|preceding)\s+(\d+)\s+minutes?\b',s)
    w=int(window_match.group(1)) if window_match else None
    is_device=bool(re.search(r'(?:same|this|current|the) device\b|on (?:that|this|the) device',s))
    is_fail=bool(re.search(r'failed (?:to log in|logins?|login attempts?)|unsuccessful logins?|logins? (?:that )?failed',s))
    if w is not None:
        if is_fail:
            if is_device: return 'f.dev_fail_30m' if w==30 else f'unknown.dev_fail_{w}m'
            return 'f.failed_25m' if w==25 else f'f.failed_logins_{w}m' if w in (20,30,45,60) else f'unknown.failed_logins_{w}m'
        if 'different' in s or 'distinct' in s or 'unique' in s:
            if is_device and ('customers' in s or 'people' in s): return 'f.dev_people_60m' if w==60 else f'unknown.dev_people_{w}m'
            if ('devices' in s or 'device ids' in s) and ('login' in s or 'log in' in s): return 'f.devices_60m' if w==60 else f'unknown.devices_{w}m'
        if is_device and ('10000' in s or 'large' in s or 'big' in s) and ('transfer' in s or 'cash-out' in s): return 'f.dev_big_60m' if w==60 else f'unknown.dev_big_{w}m'
        if 'outgoing payment' in s or all(x in s for x in ('transfer','cash','card','bill')):
            if 'sum' in s or 'total amount' in s or 'combined amount' in s:
                if ('including' in s or 'current' in s) and w==30: return 'f.out_sum_30m_inc'
                return f'f.out_sum_{w}m' if w in (15,30,60,90) else f'unknown.out_sum_{w}m'
            return 'f.out_cnt_60m' if w==60 else f'f.out_count_{w}m' if w in (10,15,20,25,30) else f'unknown.out_count_{w}m'
    card_fact=link_card_fact(s,w)
    if card_fact is not None: return card_fact
    if w is not None and ('number of' in s or 'count' in s or 'sum of' in s or 'largest' in s or 'maximum' in s):
        raise CompileError('unresolved windowed feature')
    if ('latest' in s or 'last' in s or 'ago' in s or 'since' in s or 'minutes' in s):
        if 'sim' in s and ('swap' in s or 'replac' in s): return 'f.mins_since_sim_swap'
        if 'reset' in s:
            if 'method' in s or 'how ' in s: return 'f.last_reset_method'
            return 'f.mins_since_reset'
        if 'device' in s and ('change' in s or 'replacement' in s or 'moved' in s):
            if ('id' in s or 'new device' in s) and 'minutes' not in s and 'ago' not in s: return 'f.new_device'
            return 'f.mins_since_device_change'
        if is_fail: return 'f.mins_since_fail'
        if 'successful login' in s or 'logged in successfully' in s: return 'f.mins_since_login'
        if 'outgoing payment' in s: return 'f.mins_since_out'
    if 'risk score' in s: return 'unknown.risk_score'
    if ('percent' in s or '%' in s) and ('monthly' in s or 'average' in s): return 'txn.amount_pct_of_monthly_avg'
    if ('home' in s or 'usual' in s) and ('geo' in s or 'city' in s or 'district' in s or 'location' in s):
        if 'whether' in s or 'matches' in s or 'same' in s or 'is home' in s or 'usual location' in s: return 'txn.geo_is_home'
        return 'event.customer.home_geo'
    if 'balance' in s or 'could still spend' in s: return 'account.balance'
    if 'hour' in s and ('dhaka' in s or 'clock' in s or 'transaction' in s): return 'txn.hour'
    if 'account' in s and ('opened' in s or 'account age' in s): return 'event.customer.account_age_days'
    if 'last active' in s or 'inactive' in s or 'inactivity' in s: return 'event.customer.last_active_days'
    if 'monthly' in s and ('average' in s or 'avg' in s): return 'event.customer.avg_monthly_out'
    if 'age band' in s or 'aged ' in s or 'age group' in s: return 'event.customer.age_band'
    if 'segment' in s or 'elderly customer' in s or 'student customer' in s: return 'event.customer.segment'
    if 'memo' in s or 'customer wrote' in s or 'customer note' in s: return 'event.memo'
    if 'merchant' in s:
        if 'country' in s: return 'event.merchant.country'
        if 'category' in s or 'sells' in s: return 'event.merchant.category'
        return 'event.merchant.id'
    if 'rail' in s or 'sent by' in s: return 'event.rail'
    if 'entry mode' in s or 'point of sale' in s or 'card was used' in s: return 'event.entry_mode'
    if 'biller' in s or 'kind of bill' in s: return 'event.biller_category'
    if 'amount' in s or 'taka' in s: return 'event.amount'
    if 'event type' in s or 'type of event' in s: return 'event.type'
    if 'agent' in s and ('id' in s or 'agent who' in s): return 'event.agent_id'
    if 'card' in s and ('identifier' in s or 'card id' in s or 'card used' in s): return 'event.card_id'
    if 'country' in s and 'remittance' in s: return 'event.source_country'
    if 'salary' in s and ('source' in s or 'paid' in s): return 'event.source'
    if 'login' in s and ('whether' in s or 'success' in s or 'worked' in s): return 'event.success'
    if 'old device' in s: return 'event.old_device_id'
    if 'new device' in s: return 'event.new_device_id'
    if 'reset' in s and 'method' in s: return 'event.method'
    if 'earlier event' in s and ('seq' in s or 'sequence' in s): return 'event.ref_seq'
    if 'verdict' in s: return 'event.verdict'
    if 'device' in s: return 'event.device_id'
    if 'geo' in s or 'city' in s or 'district' in s or 'location' in s: return 'event.geo'
    if 'customer' in s and ('identifier' in s or 'customer id' in s): return 'event.customer.id'
    if 'account' in s and ('identifier' in s or 'account id' in s): return 'event.account_id'
    raise CompileError('unresolved fact: '+s[:160])

ENUMS={'transfer':'TRANSFER','transfers':'TRANSFER','card payment':'CARD_TXN','card payments':'CARD_TXN','mfs cash-out':'MFS_CASHOUT','mfs cash-outs':'MFS_CASHOUT','bill payment':'BILL_PAY','bill payments':'BILL_PAY','salary credit':'SALARY_CREDIT','incoming remittance':'REMITTANCE_IN','elderly':'ELDERLY','elderly customers':'ELDERLY','student':'STUDENT','students':'STUDENT','salaried':'SALARIED','business':'BUSINESS','expat family':'EXPAT_FAMILY','general':'GENERAL','online':'ONLINE','pos':'POS','point of sale':'POS','npsb':'NPSB','beftn':'BEFTN','rtgs':'RTGS','internal':'INTERNAL','fraud':'FRAUD','legit':'LEGIT','aged 60 or more':'60+'}

def val(s,values):
    s=s.strip(' .,:;'); s=re.sub(r'^(?:the )?(?:number|string|boolean)\s+','',s)
    m=re.fullmatch(r'§q(\d+)§',s)
    if m: return values[int(m.group(1))]
    s=re.sub(r'\s*(?:taka|minutes?|times|days|percent|%)$','',s).strip()
    if re.fullmatch(r'-?\d+',s): return int(s)
    if s in ('true','false','null'): return {'true':True,'false':False,'null':None}[s]
    if s in ENUMS: return ENUMS[s]
    if s in ('18-25','26-35','36-45','46-59','60+'): return s
    raise CompileError('unresolved value: '+s[:100])

def leaf(s,values):
    s=s.strip(' ,.:;')
    if 'empty list of conditions' in s: return {'all' if 'all' in s else 'any':[]}
    mule=mule_feature(s)
    if mule is None and 'never paid before' in s and 'payee' in s and not re.search(r'\b(?:equals|equal to|something other than|true|false|missing)\b',s): return {'fact':'counterparty.is_new','op':'eq','value':True}
    if re.fullmatch(r"(?:it(?:'s| is) |this is |the event is )?(?:a )?(transfer|card payment|mfs cash-out|bill payment)",s):
        return {'fact':'event.type','op':'eq','value':ENUMS[re.search(r'(transfer|card payment|mfs cash-out|bill payment)$',s).group()]}
    if 'is missing or null' in s and not (mule and 'out_new_sum' in mule and not s.endswith('is missing or null')): return {'fact':mule or fact_for(s.rsplit('is missing or null',1)[0]),'op':'is_missing','value':None}
    for phrase,op in [('contains any of these, ignoring case','contains_any'),('contains any of these ignoring case','contains_any'),('is one of','in'),('is none of','not_in')]:
        if phrase in s:
            left,right=s.split(phrase,1); key=fact_for(left); right=right.strip(' :')
            if 'empty list' in right: arr=[]
            else:
                right=re.sub(r'^these\s*:\s*','',right)
                quoted=quoted_memo_values(right,values) if op=='contains_any' else None
                arr=quoted if quoted is not None else [val(x,values) for x in re.split(r',\s*|\s+and\s+|\s+or\s+',right) if x.strip()]
            return {'fact':key,'op':op,'value':arr}
    for phrase,op in [('is not equal to','neq'),('is something other than','neq'),('is equal to','eq'),('equals','eq')]:
        if phrase in s:
            left,right=s.split(phrase,1); return {'fact':fact_for(left),'op':op,'value':val(right,values)}
    # Numeric boundary phrases may occur anywhere in the predicate. Do not treat
    # fixed 10000 device filter as a rule threshold if another comparator exists.
    patterns=[(r'\b(?:at least)\s+(-?\d+)\b','gte'),(r'\bno more than\s+(-?\d+)\b','lte'),(r'\b(?<!no )more than\s+(-?\d+)\b','gt'),(r'\bless than\s+(-?\d+)\b','lt'),(r'(?<!\w)(-?\d+)\s*(?:taka\s+|minutes?\s+(?:ago\s+)?|times?\s+|days?\s+(?:ago\s+)?|percent\s+)?or more\b','gte'),(r'(?<!\w)(-?\d+)\s*(?:taka\s+|minutes?\s+(?:ago\s+)?|times?\s+|days?\s+(?:ago\s+)?|percent\s+)?or less\b','lte')]
    candidates=[]
    numeric_text=card_threshold_text(s)
    for pat,op in patterns:
        for m in re.finditer(pat,numeric_text): candidates.append((m.start(),m,op))
    if candidates:
        # Avoid counting overlapping 'more than' and 'no more than' patterns.
        candidates.sort(key=lambda x:x[0]); _,m,op=candidates[0]
        if len(candidates)>1 and '10000' in s and 'device' in s:
            other=[c for c in candidates if c[1].group(1)!='10000'];
            if other: _,m,op=other[0]
        return {'fact':fact_for(s),'op':op,'value':int(m.group(1))}
    m=re.search(r'\b(?:is|are|was|were)\s+(true|false|§q\d+§|npsb|beftn|rtgs|internal|online|pos|elderly|student|salaried|business|general)\s*$',s)
    if m: return {'fact':fact_for(s[:m.start()]),'op':'eq','value':val(m.group(1),values)}
    if 'sent by ' in s: return {'fact':'event.rail','op':'eq','value':val(s.split('sent by ')[1],values)}
    if 'elderly customer' in s: return {'fact':'event.customer.segment','op':'eq','value':'ELDERLY'}
    raise CompileError('unresolved condition: '+s[:160])

def split_top(s,pattern):
    depth=0; mask=[]
    for ch in s:
        if ch=='(': depth+=1
        mask.append(ch if depth==0 else '~')
        if ch==')': depth-=1
    chunks=[]; pos=0
    for m in re.finditer(pattern,''.join(mask)):
        chunks.append(s[pos:m.start()]); pos=m.end()
    chunks.append(s[pos:]); return chunks

def parse_condition(s,values):
    s=s.strip(' ,.:;'); s=re.sub(r'^(?:if |when |provided that |where )','',s).strip()
    s=re.sub(r'^(?:the following )?(?:two|three|four|five|\d+) (?:things|conditions)(?: come together| are met| hold true)?\s*:\s*','',s)
    # Parentheses surrounding a whole logical expression (not descriptions of outgoing payments).
    if s.startswith('(') and s.endswith(')'):
        depth=0; whole=True
        for i,ch in enumerate(s):
            if ch=='(': depth+=1
            elif ch==')': depth-=1
            if depth==0 and i<len(s)-1: whole=False; break
        if whole: return parse_condition(s[1:-1],values)
    if s.startswith('it is not the case that '): return {'not':parse_condition(s[len('it is not the case that '):],values)}
    memo_group=split_memo_list_group(s,split_top)
    if memo_group is not None:
        group,parts=memo_group
        return {group:[parse_condition(p,values) for p in parts]}
    if 'empty list of conditions' in s or 'empty list of values' in s: return leaf(s,values)
    if 'contains any of these' in s or 'is one of' in s or 'is none of' in s:
        # Lists contain conjunctions; a mixed list and predicate needs explicit parsing.
        # If not clearly isolated, delegate rather than drop a condition.
        intro=re.search(r'contains any of these(?:,? ignoring case)?|is one of|is none of',s)
        if intro and re.search(r'\b(?:equals|is equal to|at least|more than|less than|is missing or null)\b',s[:intro.start()]):
            raise CompileError('compound list expression needs semantic parser')
        # Unambiguous standalone list (the remaining list elements are handled by leaf).
        return leaf(s,values)
    s=re.sub(r'\band on top of both of those\s+','and ',s)
    prefix_any=re.match(r'^(?:either\s+|any one of these\s*:\s*)',s)
    prefix_all=re.match(r'^(?:both\s+|all of these\s*:\s*)',s)
    if prefix_any: return _group(s[prefix_any.end():],values,'any')
    if prefix_all: return _group(s[prefix_all.end():],values,'all')
    return _group(s,values)

def _group(s,values,group=None):
    s=s.strip(' ,.:;'); s=re.sub(r'\band on top of both of those\s+','and ',s)
    s=re.sub(r',\s*(?=(?:the )?current event (?:also counts|does not count))',' ',s)
    s=re.sub(r'\band\s+(?=(?:the )?current event (?:also counts|does not count))',' ',s)
    # Protect event-type alternatives inside a feature description. These are
    # not logical predicates, e.g. earlier logins or transfers of a device.
    s=re.sub(r'\b(logins?|transfers?|mfs cash-outs?|card payments?|bill payments?)\s+or\s+(logins?|transfers?|mfs cash-outs?|card payments?|bill payments?)\b',lambda m:m.group(1)+' §typesor§ '+m.group(2),s)
    s=re.sub(r'\b(transfers?|(?:mfs )?cash[- ]?outs?)\s+or\s+(transfers?|(?:mfs )?cash[- ]?outs?)\b',lambda m:m.group(1)+' §typesor§ '+m.group(2),s)
    # protect the lexical ORs from boolean splitting
    s=re.sub(r'\bor more\b','§gte§',s); s=re.sub(r'\bor less\b','§lte§',s); s=s.replace('missing or null','missing §null§')
    unmask=lambda x:x.replace('§gte§','or more').replace('§lte§','or less').replace('§null§','or null').replace('§typesor§','or')
    # Outer AND before embedded either; explicit either is scoped to its own group.
    if group=='any':
        parts=split_top(s,r'\s+or\s+|\s*;\s*')
        if len(parts)>1:return {'any':[parse_condition(unmask(x),values) for x in parts]}
    else:
        parts=split_top(s,r',\s*and\s+|\s+and\s+|\s*;\s*|,\s+(?=(?:it\b|the\b|their\b|either\b|this\b))')
        if len(parts)>1:return {'all':[parse_condition(unmask(x),values) for x in parts]}
    if group=='all':
        return {'all':[leaf(unmask(s),values)]}
    if group=='any': return {'any':[leaf(unmask(s),values)]}
    parts=split_top(s,r'\s+or\s+')
    if len(parts)>1:return {'any':[parse_condition(unmask(x),values) for x in parts]}
    return leaf(unmask(s),values)

def local_compile(text):
    s,values=protect(text); then,stop=outcome(s)
    m=re.search(r'\b(?:approve|hold|decline) it\b',s)
    if m.start()==0:
        cond=re.split(r'\b(?:when|if)\b',s,maxsplit=1)
        if len(cond)!=2: raise CompileError('no condition')
        cond=cond[1]
        cond=re.split(r'\.\s*(?:once that matches|then|and don\'t|and keep)',cond,maxsplit=1)[0]
        cond=re.split(r',?\s+and\s+(?:don\'t check any further rules|keep checking the rest)',cond,maxsplit=1)[0]
    else:
        cond=s[:m.start()].strip(' ,.;'); cond=re.sub(r'\bthen\s*$','',cond).strip(' ,.;')
    return {'when':parse_condition(cond,values),'then':then,'stop':stop}

def validate_ast(obj):
    if not isinstance(obj,dict) or set(obj)!={'when','then','stop'} or type(obj['stop']) is not bool: raise CompileError('invalid AST')
    t=obj['then']
    if not isinstance(t,dict) or set(t)!={'decision','reason','freeze'} or t['decision'] not in DECISIONS or t['reason'] not in REASONS or type(t['freeze']) is not bool or (t['freeze'] and t['decision']!='DECLINE'): raise CompileError('invalid outcome')
    def visit(n,depth):
        if depth>5 or not isinstance(n,dict): raise CompileError('invalid nesting')
        if set(n)=={'not'}: visit(n['not'],depth+1); return
        if set(n) in ({'all'},{'any'}):
            a=next(iter(n.values()))
            if not isinstance(a,list): raise CompileError('invalid group')
            for c in a: visit(c,depth+1)
            return
        if set(n)!={'fact','op','value'} or type(n['fact']) is not str or n['op'] not in OPS: raise CompileError('invalid leaf')
        if n['fact'] not in KEYWORDS and not n['fact'].startswith('unknown.'): raise CompileError('invalid keyword')
        v=n['value']
        if n['op'] in ('gt','gte','lt','lte') and type(v) is not int: raise CompileError('invalid numeric value')
        if n['op'] in ('in','not_in','contains_any') and not isinstance(v,list): raise CompileError('invalid array value')
        if n['op']=='contains_any' and any(type(x) is not str for x in v): raise CompileError('invalid substring value')
        if isinstance(v,(dict,float)) or (isinstance(v,list) and any(type(x) not in (str,int,bool,type(None)) for x in v)): raise CompileError('invalid value')
    visit(obj['when'],1); return obj

async def remote_compile(text,deadline):
    if os.getenv('ENABLE_LLM_COMPILER','true').lower() in ('false','0','no'): raise CompileError('LLM fallback disabled')
    key=os.getenv('LLM_API_KEY'); model=os.getenv('LLM_MODEL')
    if not key or not model: raise CompileError('LLM fallback not configured')
    base=os.getenv('LLM_BASE_URL','https://api.openai.com/v1').rstrip('/')
    remaining=deadline-asyncio.get_running_loop().time()
    if remaining<0.2: raise CompileError('compilation deadline')
    definitions={k:vars(v)|{'types':sorted(v.types)} for k,v in FEATURES.items()}
    prompt='Translate only the supplied English rule into JSON {when,then:{decision,reason,freeze},stop}. Conditions are {fact,op,value}, {all:[...]}, {any:[...]}, {not:...}. Operators '+', '.join(sorted(OPS))+'. Exact numeric thresholds; preserve quoted strings and types; no invented conditions; undefined features use unknown.*. Do not infer purpose from reason. Keywords: '+json.dumps(sorted(KEYWORDS))+'; implemented feature definitions (all 49): '+json.dumps(definitions)+'. All feature windows inclusive, current excluded unless defined. Built-ins: balance pre-event; hour Dhaka; geo_is_home exact; amount_pct_of_monthly_avg floor(amount*100/max(1,avg_monthly_out)); counterparty is_new means never paid; first_seen_days calendar; confirmed_fraud prior analyst; mins_since_beneficiary_add same customer/payee. Reason codes '+str(sorted(REASONS))+'. “don\'t check any further rules” means stop true. No other output.'
    try:
        async with httpx.AsyncClient(timeout=min(remaining,5.5)) as c:
            r=await c.post(base+'/chat/completions',headers={'Authorization':'Bearer '+key},json={'model':model,'messages':[{'role':'system','content':prompt},{'role':'user','content':json.dumps({'rule_text':text},ensure_ascii=False)}],'response_format':{'type':'json_object'}})
            r.raise_for_status(); result=json.loads(r.json()['choices'][0]['message']['content'])
        s,literals=protect(text); then,stop=outcome(s)
        if not isinstance(result,dict): raise CompileError('provider returned non-object AST')
        if result.get('then')!=then or result.get('stop')!=stop: raise CompileError('outcome mismatch')
        ast=validate_ast(result)
        def collect(node):
            if 'fact' in node:
                v=node['value']; return v if isinstance(v,list) else [v]
            if 'not' in node: return collect(node['not'])
            return [x for ch in node.get('all',node.get('any',[])) for x in collect(ch)]
        values=collect(ast['when'])
        if any(v not in values for v in literals): raise CompileError('quoted literal missing from AST')
        return ast
    except (httpx.HTTPError,ValueError,KeyError,TypeError,IndexError,AttributeError) as e:
        log.warning('compiler_provider_failure kind=%s',type(e).__name__)
        raise CompileError('LLM compilation failed') from e

async def _translate_uncached(text,deadline):
    try: result=validate_ast(local_compile(text))
    except (CompileError,ValueError,TypeError,KeyError,IndexError):
        loop=asyncio.get_running_loop()
        semaphore=SEM.get(loop)
        if semaphore is None: semaphore=SEM[loop]=asyncio.Semaphore(4)
        try:
            async with asyncio.timeout(max(0.001,deadline-loop.time())):
                async with semaphore:
                    try: result=await remote_compile(text,deadline)
                    except CompileError:
                        if deadline-loop.time()<1.5 or not os.getenv('LLM_API_KEY'): raise
                        result=await remote_compile(text,deadline)
        except TimeoutError as e:
            log.warning('compiler_deadline_exceeded')
            raise CompileError('translation deadline') from e
    CACHE[(CACHE_VERSION,text)]=deepcopy(result)
    CACHE.move_to_end((CACHE_VERSION,text))
    while len(CACHE)>CACHE_LIMIT: CACHE.popitem(last=False)
    return result

async def translate(text,deadline):
    key=(CACHE_VERSION,text)
    if key in CACHE:
        CACHE.move_to_end(key)
        log.debug('compiler_cache_hit')
        return deepcopy(CACHE[key])
    loop=asyncio.get_running_loop(); taskkey=(loop,key)
    task=INFLIGHT.get(taskkey)
    if task is None or task.done():
        task=asyncio.create_task(_translate_uncached(text,deadline)); INFLIGHT[taskkey]=task
        def cleanup(done):
            if INFLIGHT.get(taskkey) is done: INFLIGHT.pop(taskkey,None)
            if not done.cancelled(): done.exception()
        task.add_done_callback(cleanup)
    try: return deepcopy(await asyncio.wait_for(asyncio.shield(task),max(0.001,deadline-loop.time())))
    except asyncio.TimeoutError as e: raise CompileError('translation deadline') from e

async def compile_ruleset(raw,*,deadline):
    async def one(r):
        meta={k:r[k] for k in ('id','priority','enabled')}
        if not r['enabled']: return meta
        return {**meta,**await translate(r['text'],deadline)}
    try:
        remaining=deadline-asyncio.get_running_loop().time()
        rules=await asyncio.wait_for(asyncio.gather(*(one(r) for r in raw['rules'])),max(0.001,remaining))
        return {'version':raw['version'],'default':raw['default'].copy(),'rules':rules}
    except (asyncio.TimeoutError,CompileError,KeyError,TypeError,ValueError) as e: raise CompileError('ruleset compilation failed') from e

async def prefetch(raw,*,deadline):
    try: await compile_ruleset(raw,deadline=deadline)
    except CompileError: pass  # speculative work never changes bank state
