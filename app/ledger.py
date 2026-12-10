def apply_money(state,event,decision):
    a=event['account_id']; amount=event['amount']; target=event['counterparty']['account_id'] if event.get('rail')=='INTERNAL' else None
    if decision=='APPROVE':
        state.balances[a]-=amount
        if target is not None: state.balances[target]+=amount
    elif decision=='HOLD':
        state.balances[a]-=amount
        state.holds[event['seq']]={'account_id':a,'amount':amount,'credit_to':target,'open':True}
        hour=event['ts'][:13]; state.hold_used[hour]=state.hold_used.get(hour,0)+1

def verdict(state,event):
    seq=event['ref_seq']; old=state.events_by_seq.get(seq); hold=state.holds.get(seq)
    if old is None: return
    if event['verdict']=='FRAUD' and old['type']=='TRANSFER': state.confirmed_fraud.add(old['counterparty']['account_id'])
    if not hold or not hold['open']: return
    if event['verdict']=='FRAUD': state.balances[hold['account_id']]+=hold['amount']
    elif hold['credit_to'] is not None: state.balances[hold['credit_to']]+=hold['amount']
    hold['open']=False
