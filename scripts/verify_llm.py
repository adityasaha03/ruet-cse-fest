"""Opt-in real credential/AST verification; never print credentials."""
import asyncio
import json
import os
import time
from dataclasses import replace
from app import compiler
from app.llm_providers import configured_providers, COOLDOWN

RULE="If the monetary value of this operation reaches or exceeds 1234 taka, hold it as card testing and keep checking the rest."
EXPECTED={"when":{"fact":"event.amount","op":"gte","value":1234},"then":{"decision":"HOLD","reason":"CARD_TESTING","freeze":False},"stop":False}

async def main():
    providers=configured_providers()
    if not providers: raise SystemExit("No providers configured")
    if not {"gemini","groq"} <= {p.name for p in providers}: raise SystemExit("Configure Gemini and Groq for redundancy verification")
    saved=compiler.configured_providers
    failures=0
    for p in providers:
        for i,key in enumerate(p.keys,1):
            COOLDOWN.clear()
            compiler.configured_providers=lambda: [replace(p,keys=(key,))]
            t=time.monotonic()
            try:
                result=await compiler.remote_compile(RULE,asyncio.get_running_loop().time()+7)
                assert result==EXPECTED
                print(f"{p.name} credential {i}: PASS ({time.monotonic()-t:.2f}s)")
            except Exception:
                failures+=1
                print(f"{p.name} credential {i}: FAIL")
    compiler.configured_providers=saved
    if failures: raise SystemExit(1)

if __name__=="__main__": asyncio.run(main())
