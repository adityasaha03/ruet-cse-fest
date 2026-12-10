import asyncio,logging
from dataclasses import dataclass
from .contracts import NightState,APIError
from .validation import identity,validate_accounts
from .pipeline import apply_event
from .compiler import prefetch
from copy import deepcopy

log=logging.getLogger(__name__)
@dataclass
class Pending:
    event: dict
    ident: str
    future: asyncio.Future
    deadline: float
    prefetch_task: asyncio.Task | None = None

class Session:
    def __init__(self,event):
        c=event['config']; self.state=NightState(event['session_id'],c)
        self.state.accounts={a['account_id']:a['customer_id'] for a in c['accounts']}
        self.state.balances={a['account_id']:a['balance'] for a in c['accounts']}
        self.next_seq=1; self.pending={}; self.cache={}; self.wake=asyncio.Event(); self.task=None; self.gap=None
    async def submit(self,raw,event):
        seq=event['seq']; ident=identity(raw)
        validate_accounts(self.state,event)
        if seq in self.cache:
            old,status,body=self.cache[seq]
            if old!=ident: raise APIError('PAYLOAD_MISMATCH',409)
            return status,body
        if seq<self.next_seq: raise APIError('STALE_SEQ',409)
        if seq in self.pending:
            p=self.pending[seq]
            if p.ident!=ident: raise APIError('PAYLOAD_MISMATCH',409)
        else:
            loop=asyncio.get_running_loop(); p=Pending(event,ident,loop.create_future(),loop.time()+7.2)
            self.pending[seq]=p; self.wake.set()
            if event['type']=='RULES_UPDATE': p.prefetch_task=asyncio.create_task(prefetch(event['rules'],deadline=p.deadline))
            if self.task is None or self.task.done(): self.task=asyncio.create_task(self.run())
        return await asyncio.shield(p.future)
    async def run(self):
        loop=asyncio.get_running_loop()
        while self.pending:
            p=self.pending.get(self.next_seq)
            if p is None:
                if self.gap is None: self.gap=loop.time()+self.state.config['gap_timeout_ms']/1000
                delay=self.gap-loop.time()
                if delay>0:
                    self.wake.clear()
                    try: await asyncio.wait_for(self.wake.wait(),delay)
                    except asyncio.TimeoutError: pass
                    continue
                self.next_seq=min(self.pending); self.gap=None; continue
            seq=self.next_seq; self.gap=None
            if loop.time()>=p.deadline:
                self.pending.pop(seq); self.next_seq+=1
                if p.prefetch_task: p.prefetch_task.cancel()
                p.future.set_result((503,{'error':'REQUEST_DEADLINE'})); continue
            # Financial mutation is short and non-awaiting. Snapshot mutable fields
            # so an unexpected processing exception cannot leave a partial ledger.
            st=self.state
            backup=(st.balances.copy(),deepcopy(st.holds),st.frozen.copy(),st.hold_used.copy(),st.confirmed_fraud.copy(),st.ruleset,st.default,len(st.history))
            try:
                status,body=await apply_event(st,p.event,deadline=p.deadline)
            except Exception:
                log.exception('Unexpected processing failure: %s/%s',self.state.session_id,seq)
                st.balances,st.holds,st.frozen,st.hold_used,st.confirmed_fraud,st.ruleset,st.default,histlen=backup
                del st.history[histlen:]; st.events_by_seq.pop(seq,None)
                status,body=500,{'error':'INTERNAL_ERROR'}
            self.cache[seq]=(p.ident,status,body); self.pending.pop(seq); self.next_seq+=1
            if p.prefetch_task and not p.prefetch_task.done(): p.prefetch_task.cancel()
            p.future.set_result((status,body))

class SessionManager:
    def __init__(self): self.sessions={}
    async def submit(self,raw,event):
        sid=event['session_id']; session=self.sessions.get(sid)
        if session is None:
            if event['type']!='SESSION_START': raise APIError('UNKNOWN_SESSION')
            session=Session(event); self.sessions[sid]=session
        return await session.submit(raw,event)
