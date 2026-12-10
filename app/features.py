from datetime import datetime,timedelta
from .keywords import FEATURES
from .contracts import path
from .evaluator import compare

def feature(name,state,event):
    spec=FEATURES.get(name)
    if spec is None: return None
    key=path(event,spec.key)
    if key is None: return None
    now=datetime.fromisoformat(event['ts']); floor=now-timedelta(minutes=spec.window) if spec.window is not None else None
    rows=[]
    for e in state.history+([event] if spec.include_current else []):
        if e['type'] not in spec.types or not compare(path(e,spec.key),'eq',key): continue
        t=datetime.fromisoformat(e['ts'])
        if t>now or (floor is not None and t<floor): continue
        if spec.filter_key and not compare(path(e,spec.filter_key),spec.filter_op,spec.filter_value): continue
        rows.append(e)
    if spec.aggregate=='count': return len(rows)
    if spec.aggregate=='minutes_since': return int((now-datetime.fromisoformat(rows[-1]['ts'])).total_seconds()//60) if rows else None
    if spec.aggregate=='latest': return path(rows[-1],spec.value) if rows else None
    values=[path(e,spec.value) for e in rows if path(e,spec.value) is not None]
    if spec.aggregate=='distinct': return len({(type(v),v) for v in values})
    if spec.aggregate=='sum': return sum(values)
    if spec.aggregate=='max': return max(values,default=None)
    raise ValueError(spec.aggregate)
