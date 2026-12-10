"""Deadline-bounded OpenAI-compatible provider routing. No secrets in logs."""
import asyncio
import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx
from .contracts import CompileError

log=logging.getLogger(__name__)
ENDPOINTS={"gemini":"https://generativelanguage.googleapis.com/v1beta/openai",
           "deepseek":"https://api.deepseek.com",
           "groq":"https://api.groq.com/openai/v1",
           "openai":"https://api.openai.com/v1"}
COOLDOWN={}
ROTATION={}
MAX_ATTEMPTS=5
ATTEMPT_SECONDS=2.4
MIN_SECONDS=.15

@dataclass(frozen=True)
class Provider:
    name: str
    scope: str
    model: str
    base: str
    keys: tuple=field(repr=False)

def configured_providers():
    raw=os.getenv("LLM_PROVIDERS_JSON","").strip()
    if not raw:
        groups=[]
        for name in ("gemini","deepseek","groq","openai"):
            model=os.getenv(name.upper()+"_MODEL","").strip()
            keys=os.getenv(name.upper()+"_API_KEYS","") or os.getenv(name.upper()+"_API_KEY","")
            if model and keys: groups.append(dict(provider=name,model=model,keys=keys.split(",")))
        if not groups and os.getenv("LLM_API_KEY") and os.getenv("LLM_MODEL"):
            groups=[dict(provider="legacy",model=os.environ["LLM_MODEL"],keys=[os.environ["LLM_API_KEY"]],
                         base_url=os.getenv("LLM_BASE_URL",ENDPOINTS["openai"]))]
    else:
        try: groups=json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CompileError(f"invalid provider configuration: JSON syntax at line {exc.lineno}, column {exc.colno} ({exc.msg})") from None
        except (ValueError,TypeError): raise CompileError("invalid provider configuration") from None
    if not isinstance(groups,list) or len(groups)>12: raise CompileError("invalid provider configuration")
    result=[]
    seen=set()
    for g in groups:
        if not isinstance(g,dict): raise CompileError("invalid provider configuration")
        name=g.get("provider"); model=g.get("model"); scope=g.get("quota_scope",name)
        keys=g.get("keys"); base=g.get("base_url") or (ENDPOINTS.get(name) if isinstance(name,str) else None)
        if (not isinstance(name,str) or name not in (*ENDPOINTS,"legacy") or
            not isinstance(model,str) or not model.strip() or not isinstance(scope,str) or
            not scope.strip() or not isinstance(keys,list) or len(keys)>12 or
            any(not isinstance(k,str) or not k.strip() for k in keys) or not keys or
            not isinstance(base,str)):
            raise CompileError("invalid provider configuration")
        url=urlsplit(base)
        if url.scheme!="https" or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise CompileError("invalid provider endpoint")
        # Built-in providers are pinned to their official endpoint: never forward their keys elsewhere.
        if name in ENDPOINTS and base.rstrip("/")!=ENDPOINTS[name]:
            raise CompileError("invalid provider endpoint")
        unique=[]
        for key in keys:
            key=key.strip()
            if key not in seen:
                unique.append(key); seen.add(key)
        if unique: result.append(Provider(name,scope,model,base.rstrip("/"),tuple(unique)))
    return result

def fingerprint(key):
    return hashlib.sha256(key.encode()).hexdigest()

def blocked(token):
    until=COOLDOWN.get(token,0)
    if until<=time.monotonic():
        COOLDOWN.pop(token,None)
        return False
    return True

def cool(token,seconds):
    COOLDOWN[token]=max(COOLDOWN.get(token,0),time.monotonic()+seconds)

def retry_seconds(response):
    try: return min(3600,max(1,float(response.headers.get("retry-after","60"))))
    except (TypeError,ValueError): return 60

def invalid_credential(response):
    if response.status_code in (401,403): return True
    if response.status_code!=400: return False
    # Gemini can report invalid API keys as HTTP 400 with a typed ErrorInfo.
    try:
        error=response.json().get("error",{})
        return error.get("status")=="UNAUTHENTICATED" or any(
            isinstance(detail,dict) and detail.get("reason") in
            ("API_KEY_INVALID","API_KEY_EXPIRED","API_KEY_NOT_FOUND")
            for detail in error.get("details",[]))
    except (ValueError,TypeError,AttributeError): return False

def rotating_keys(provider):
    """Reserve the next starting position before any await (single event loop)."""
    group=(provider.name,provider.scope,provider.model,provider.base,
           tuple(fingerprint(key) for key in provider.keys))
    start=ROTATION.get(group,0)%len(provider.keys)
    ROTATION[group]=(start+1)%len(provider.keys)
    return provider.keys[start:]+provider.keys[:start]

async def route(providers,deadline,attempt):
    """Round-robin healthy keys and fail over between authorized quota scopes.

    429 cools the whole configured quota scope, not merely a key. The default
    scope is provider-wide; only declare genuinely independent authorized quotas.
    Provider outage cools the model/endpoint, then tries an independent provider.
    """
    loop=asyncio.get_running_loop()
    attempts=0
    for p in providers:
        quota=("quota",p.name,p.scope)
        outage=("outage",p.name,p.model,p.base)
        if blocked(quota) or blocked(outage): continue
        for key in rotating_keys(p):
            if blocked(quota) or blocked(outage): break
            credential=("key",fingerprint(key))
            if blocked(credential): continue
            remaining=deadline-loop.time()
            if remaining<MIN_SECONDS or attempts>=MAX_ATTEMPTS:
                raise CompileError("LLM fallback deadline/attempt budget")
            attempts+=1
            # Keep time for another eligible route when possible.
            budget=min(ATTEMPT_SECONDS,max(MIN_SECONDS,remaining-.05))
            try:
                async with asyncio.timeout(budget):
                    result=await attempt(p,key,budget)
                log.info("compiler_provider_success provider=%s",p.name)
                return result
            except httpx.HTTPStatusError as exc:
                status=exc.response.status_code
                log.warning("compiler_provider_http_failure provider=%s status=%s",p.name,status)
                if invalid_credential(exc.response):
                    cool(credential,300)
                    continue
                if status==429:
                    cool(quota,retry_seconds(exc.response))
                    break
                if status>=500 or status in (408,):
                    cool(outage,15)
                    break
                # Bad request/model/format should not burn all credentials.
                cool(outage,15)
                break
            except (TimeoutError,httpx.RequestError):
                log.warning("compiler_provider_unavailable provider=%s",p.name)
                cool(outage,15)
                break
            except (CompileError,ValueError,TypeError,KeyError,IndexError,AttributeError):
                log.warning("compiler_provider_invalid_output provider=%s",p.name)
                break
    raise CompileError("all configured LLM providers unavailable")
