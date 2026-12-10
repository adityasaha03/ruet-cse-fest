from .contracts import CompileError,MONEY_IN,MONEY_OUT
from .compiler import compile_ruleset
from .facts import compute_facts
from .evaluator import evaluate
from .ledger import apply_money,verdict

def ack(): return {'decision':'ACK','reason_codes':['NONE'],'matched_rules':[],'actions':[]}

async def apply_event(state,event,*,deadline):
    typ=event['type']; status=200; result=ack()
    if typ in ('SESSION_START','RULES_UPDATE'):
        raw=event['config']['rules'] if typ=='SESSION_START' else event['rules']
        try:
            compiled=await compile_ruleset(raw,deadline=deadline)
            state.ruleset=compiled; state.default=raw['default'].copy()
        except CompileError:
            if typ=='SESSION_START': state.default=raw['default'].copy()
            status=422; result={'error':'COMPILATION_FAILED'}
    elif typ=='ANALYST_VERDICT': verdict(state,event)
    elif typ in MONEY_IN|MONEY_OUT:
        a=event['account_id']; amount=event['amount']; facts=None; matches=[]; actions=[]
        if typ in MONEY_IN:
            decision='APPROVE'; reasons=['NONE']; state.balances[a]+=amount
        elif a in state.frozen: decision='DECLINE'; reasons=['ACCOUNT_FROZEN']
        elif state.balances[a]<amount: decision='DECLINE'; reasons=['INSUFFICIENT_FUNDS']
        else:
            facts=compute_facts(state,event); ev=evaluate(state.ruleset,state.default,event,facts)
            decision=ev.decision; reasons=ev.reason_codes; matches=ev.matched_rules
            if decision=='HOLD' and state.hold_used.get(event['ts'][:13],0)>=state.config['hold_capacity_per_hour']:
                decision='APPROVE'; reasons=['HOLD_CAPACITY_EXCEEDED']
            if decision=='DECLINE' and ev.freeze:
                state.frozen.add(a); actions=[{'type':'FREEZE','account_id':a}]
            apply_money(state,event,decision)
        result={'decision':decision,'reason_codes':reasons,'matched_rules':matches,'actions':actions,'balance_after':state.balances[a],'explanation':f'{decision}: '+', '.join(reasons)+(f'; matched {matches}' if matches else '')}
        if facts is not None: result['facts']=facts
    state.history.append(event); state.events_by_seq[event['seq']]=event
    return status,result
