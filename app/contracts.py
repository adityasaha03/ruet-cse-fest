from dataclasses import dataclass, field
from typing import Any

class APIError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code); self.code=code; self.status=status

class CompileError(Exception):
    pass

@dataclass
class NightState:
    session_id: str
    config: dict
    accounts: dict = field(default_factory=dict)
    balances: dict = field(default_factory=dict)
    ruleset: dict | None = None
    default: dict = field(default_factory=lambda: {'decision':'APPROVE','reason':'NONE'})
    history: list = field(default_factory=list)
    events_by_seq: dict = field(default_factory=dict)
    holds: dict = field(default_factory=dict)
    frozen: set = field(default_factory=set)
    hold_used: dict = field(default_factory=dict)
    confirmed_fraud: set = field(default_factory=set)

@dataclass
class EvalResult:
    decision: str
    reason_codes: list[str]
    matched_rules: list[str]
    freeze: bool = False

MONEY_IN = {'SALARY_CREDIT','REMITTANCE_IN'}
MONEY_OUT = {'TRANSFER','MFS_CASHOUT','CARD_TXN','BILL_PAY'}
DECISIONS = {'APPROVE','HOLD','DECLINE'}
REASONS = {'NONE','ACCOUNT_TAKEOVER','MULE_ACTIVITY','SOCIAL_ENGINEERING_SCAM','CARD_TESTING','DORMANT_REACTIVATION'}

def path(obj, key):
    for part in key.split('.'):
        if not isinstance(obj, dict): return None
        obj = obj.get(part)
    return obj
