import asyncio
import json
import logging
import httpx
import pytest
from app import compiler
from app.contracts import CompileError
from app import llm_providers as routing

RULE="If the monetary value of this operation reaches or exceeds 1234 taka, hold it as card testing and keep checking the rest."
AST={"when":{"fact":"event.amount","op":"gte","value":1234},"then":{"decision":"HOLD","reason":"CARD_TESTING","freeze":False},"stop":False}

@pytest.fixture(autouse=True)
def clean(monkeypatch):
    routing.COOLDOWN.clear()
    routing.ROTATION.clear()
    for name in ("LLM_PROVIDERS_JSON","LLM_API_KEY","LLM_MODEL","GEMINI_API_KEYS","GEMINI_API_KEY","GEMINI_MODEL","DEEPSEEK_API_KEYS","DEEPSEEK_API_KEY","DEEPSEEK_MODEL","GROQ_API_KEYS","GROQ_API_KEY","GROQ_MODEL","OPENAI_API_KEYS","OPENAI_API_KEY","OPENAI_MODEL"):
        monkeypatch.delenv(name,raising=False)
    monkeypatch.setenv("ENABLE_LLM_COMPILER","true")
    yield
    routing.COOLDOWN.clear()
    routing.ROTATION.clear()

def groups(monkeypatch, independent=False):
    value=[{"provider":"gemini","model":"flash","keys":["fake-g1","fake-g2"]}]
    if independent: value.append({"provider":"gemini","model":"flash","quota_scope":"authorized-separate-quota","keys":["fake-g3"]})
    value.append({"provider":"groq","model":"oss","keys":["fake-r1","fake-r2"]})
    monkeypatch.setenv("LLM_PROVIDERS_JSON",json.dumps(value))

def http_failure(status,headers=None):
    return httpx.HTTPStatusError("test",request=httpx.Request("POST","https://example.test"),response=httpx.Response(status,headers=headers))

@pytest.mark.asyncio
@pytest.mark.parametrize("status,expected",[(401,["fake-g1","fake-g2"]),(403,["fake-g1","fake-g2"]),(429,["fake-g1","fake-r1"]),(503,["fake-g1","fake-r1"]),(400,["fake-g1","fake-r1"])])
async def test_routes_by_failure(monkeypatch,status,expected):
    groups(monkeypatch)
    calls=[]
    async def attempt(p,k,budget):
        calls.append(k)
        if len(calls)==1: raise http_failure(status)
        return AST
    assert await routing.route(routing.configured_providers(),asyncio.get_running_loop().time()+5,attempt)==AST
    assert calls==expected

@pytest.mark.asyncio
async def test_distinct_authorized_scope_and_circuit(monkeypatch):
    groups(monkeypatch,True); calls=[]
    async def attempt(p,k,budget):
        calls.append(k)
        if k=="fake-g1": raise http_failure(429,{"retry-after":"90"})
        return AST
    for _ in range(2):
        assert await routing.route(routing.configured_providers(),asyncio.get_running_loop().time()+5,attempt)==AST
    assert calls==["fake-g1","fake-g3","fake-g3"]

@pytest.mark.asyncio
async def test_timeout_switches_and_respects_deadline(monkeypatch):
    groups(monkeypatch)
    monkeypatch.setattr(routing,"ATTEMPT_SECONDS",.04)
    calls=[]
    async def attempt(p,k,budget):
        calls.append(k)
        if p.name=="gemini": await asyncio.sleep(10)
        return AST
    assert await routing.route(routing.configured_providers(),asyncio.get_running_loop().time()+.5,attempt)==AST
    assert calls==["fake-g1","fake-r1"]
    routing.COOLDOWN.clear()
    with pytest.raises(CompileError):
        await routing.route(routing.configured_providers(),asyncio.get_running_loop().time()-.01,attempt)

@pytest.mark.asyncio
async def test_invalid_ast_fails_over_and_no_keys_in_logs(monkeypatch,caplog):
    groups(monkeypatch); calls=[]
    class FakeClient:
        def __init__(self,**kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def post(self,url,headers,json):
            calls.append((url,headers["Authorization"]))
            payload={**AST,"then":{**AST["then"],"decision":"APPROVE"}} if "googleapis" in url else AST
            import json as js
            return httpx.Response(200,json={"choices":[{"message":{"content":js.dumps(payload)}}]},request=httpx.Request("POST",url))
    monkeypatch.setattr(compiler.httpx,"AsyncClient",FakeClient)
    caplog.set_level(logging.INFO)
    assert await compiler.remote_compile(RULE,asyncio.get_running_loop().time()+5)==AST
    assert [x[1] for x in calls]==["Bearer fake-g1","Bearer fake-r1"]
    assert not any(k in caplog.text for k in ("fake-g1","fake-r1"))

@pytest.mark.asyncio
async def test_all_fail_and_local_does_not_call_remote(monkeypatch):
    groups(monkeypatch)
    async def attempt(*a): raise http_failure(429)
    with pytest.raises(CompileError):
        await routing.route(routing.configured_providers(),asyncio.get_running_loop().time()+5,attempt)
    async def never(*a): raise AssertionError("local parser called remote")
    monkeypatch.setattr(compiler,"remote_compile",never)
    ast=await compiler.translate("If the amount is at least 987654321, hold it as card testing and keep checking the rest.",asyncio.get_running_loop().time()+1)
    assert ast["when"]["value"]==987654321

def test_configuration_legacy_and_duplicate_keys(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY","fake-legacy"); monkeypatch.setenv("LLM_MODEL","model")
    assert routing.configured_providers()[0].name=="legacy"
    monkeypatch.setenv("LLM_PROVIDERS_JSON",json.dumps([{"provider":"gemini","model":"flash","keys":["x","x","y"]}]))
    p=routing.configured_providers()[0]
    assert p.keys==("x","y") and "keys=" not in repr(p)
    monkeypatch.setenv("LLM_PROVIDERS_JSON",'[{"provider":"gemini","model":"flash","keys":["x"],"base_url":"https://example.org"}]')
    with pytest.raises(CompileError): routing.configured_providers()


@pytest.mark.asyncio
async def test_gemini_invalid_key_400_rotates_credentials(monkeypatch):
    groups(monkeypatch); calls=[]
    async def attempt(p,k,budget):
        calls.append(k)
        if k=="fake-g1":
            response=httpx.Response(400,json={"error":{"details":[{"reason":"API_KEY_INVALID"}]}})
            raise httpx.HTTPStatusError("bad key",request=httpx.Request("POST","https://example.test"),response=response)
        return AST
    for _ in range(2):
        assert await routing.route(routing.configured_providers(),asyncio.get_running_loop().time()+5,attempt)==AST
    assert calls==["fake-g1","fake-g2","fake-g2"]


def test_live_verification_rule_really_requires_fallback():
    with pytest.raises(CompileError):
        compiler.local_compile(RULE)


@pytest.mark.asyncio
async def test_round_robin_all_twelve_credentials_and_wrap(monkeypatch):
    keys=[f"test-key-{i}" for i in range(12)]
    monkeypatch.setenv("LLM_PROVIDERS_JSON",json.dumps([{"provider":"gemini","model":"flash","keys":keys}]))
    calls=[]
    async def attempt(p,k,budget):
        calls.append(k)
        return AST
    for _ in range(14):
        await routing.route(routing.configured_providers(),asyncio.get_running_loop().time()+5,attempt)
    assert calls==keys+keys[:2]

@pytest.mark.asyncio
async def test_round_robin_concurrent_reservations(monkeypatch):
    groups(monkeypatch)
    calls=[]
    async def attempt(p,k,budget):
        calls.append(k)
        await asyncio.sleep(.01)
        return AST
    await asyncio.gather(*(routing.route(routing.configured_providers(),asyncio.get_running_loop().time()+5,attempt) for _ in range(4)))
    assert calls==["fake-g1","fake-g2","fake-g1","fake-g2"]

@pytest.mark.asyncio
async def test_shared_quota_not_bypassed_by_rotation(monkeypatch):
    groups(monkeypatch)
    calls=[]
    async def attempt(p,k,budget):
        calls.append(k)
        if p.name=="gemini": raise http_failure(429)
        return AST
    for _ in range(3):
        await routing.route(routing.configured_providers(),asyncio.get_running_loop().time()+5,attempt)
    assert calls==["fake-g1","fake-r1","fake-r2","fake-r1"]

@pytest.mark.asyncio
async def test_deepseek_fallback_endpoint_and_nonthinking(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDERS_JSON",json.dumps([{"provider":"gemini","model":"flash","keys":["fake-g"]},{"provider":"deepseek","model":"deepseek-flash","keys":["fake-d1","fake-d2"]}]))
    calls=[]
    class FakeClient:
        def __init__(self,**kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def post(self,url,headers,json):
            calls.append((url,headers["Authorization"],json))
            req=httpx.Request("POST",url)
            if "googleapis" in url: return httpx.Response(429,request=req)
            import json as js
            return httpx.Response(200,json={"choices":[{"message":{"content":js.dumps(AST)}}]},request=req)
    monkeypatch.setattr(compiler.httpx,"AsyncClient",FakeClient)
    for _ in range(2):
        assert await compiler.remote_compile(RULE,asyncio.get_running_loop().time()+5)==AST
    assert [x[1] for x in calls]==["Bearer fake-g","Bearer fake-d1","Bearer fake-d2"]
    for url,_,payload in calls[1:]:
        assert url=="https://api.deepseek.com/chat/completions"
        assert payload["thinking"]=={"type":"disabled"}
        assert payload["response_format"]=={"type":"json_object"}


def test_invalid_json_diagnostic_does_not_reveal_secret(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDERS_JSON", '[{"keys":["private-example",]}]')
    with pytest.raises(CompileError) as err:
        routing.configured_providers()
    assert "JSON syntax at line 1, column" in str(err.value)
    assert "private-example" not in str(err.value)
