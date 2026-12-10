import asyncio,logging,json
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
    arrived: float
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
            log.debug('event_cache_hit session=%s seq=%s',self.state.session_id,seq)
            return status,body
        if seq<self.next_seq: raise APIError('STALE_SEQ',409)
        if seq in self.pending:
            p=self.pending[seq]
            if p.ident!=ident: raise APIError('PAYLOAD_MISMATCH',409)
        else:
            loop=asyncio.get_running_loop(); arrived=loop.time(); p=Pending(event,ident,loop.create_future(),arrived+7.2,arrived)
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
                new_seq=min(self.pending)
                log.info('gap_skip session=%s from_seq=%s to_seq=%s',self.state.session_id,self.next_seq,new_seq-1)
                self.next_seq=new_seq; self.gap=None; continue
            seq=self.next_seq; self.gap=None
            if loop.time()>=p.deadline:
                self.pending.pop(seq); self.next_seq+=1
                if p.prefetch_task: p.prefetch_task.cancel()
                body={'error':'REQUEST_DEADLINE'}
                self.cache[seq]=(p.ident,503,body)
                log.warning('event_deadline session=%s seq=%s',self.state.session_id,seq)
                p.future.set_result((503,body)); continue
            # Financial mutation is short and non-awaiting. Snapshot mutable fields
            # so an unexpected processing exception cannot leave a partial ledger.
            st=self.state
            started=loop.time()
            backup=(st.balances.copy(),deepcopy(st.holds),st.frozen.copy(),st.hold_used.copy(),st.confirmed_fraud.copy(),st.ruleset,st.default,len(st.history))
            try:
                status,body=await apply_event(st,p.event,deadline=p.deadline)
            except Exception:
                log.exception('Unexpected processing failure: %s/%s',self.state.session_id,seq)
                st.balances,st.holds,st.frozen,st.hold_used,st.confirmed_fraud,st.ruleset,st.default,histlen=backup
                del st.history[histlen:]; st.events_by_seq.pop(seq,None)
                status,body=500,{'error':'INTERNAL_ERROR'}
            elapsed=round((loop.time()-started)*1000,2)
            log.info('event_processed %s',json.dumps({'session_id':st.session_id,'seq':seq,'event_type':p.event['type'],'active_version':(st.ruleset or {}).get('version'),'status':status,'decision':body.get('decision'),'matched_rules':body.get('matched_rules',[]),'error':body.get('error'),'queue_wait_ms':round((started-p.arrived)*1000,2),'processing_ms':elapsed,'compile_ms':elapsed if p.event['type'] in ('SESSION_START','RULES_UPDATE') else None},ensure_ascii=True,separators=(',',':')))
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
