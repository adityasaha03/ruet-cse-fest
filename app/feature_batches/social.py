"""M4 features and local memo phrase parsing; shared engine handles evaluation."""
import re
from ..contracts import CompileError

MEMO_NAMES = ("last_memo", "last_out_memo")


def register_memo_features(add):
    add("last_memo", "account_id", "TRANSFER", None, "latest", "memo")
    add("last_out_memo", "account_id", "TRANSFER MFS_CASHOUT", None, "latest", "memo")


_HIST = re.compile(r"\b(?:last|latest|previous|prior|most recent|earlier)\b")
_MEMO = re.compile(r"\b(?:memo|customer note|customer wrote)\b")
_TRANSFER = re.compile(r"\btransfers?\b")
_CASH = re.compile(r"\b(?:mfs )?cash[- ]?outs?\b")
_OUT = re.compile(r"\boutgoing (?:payment|transaction|memo|transfer)s?\b")
_OTHER = re.compile(r"\b(?:card (?:payment|transaction|charge)|bill payment|salary credit|remittance)s?\b")
_WINDOW = re.compile(r"\b(?:last|past|previous|preceding) \d+ (?:minutes?|hours?|days?)\b|\b\d+ minutes? (?:before|prior to)\b")


def memo_fact(s):
    if not _MEMO.search(s):
        return None
    if not _HIST.search(s) and not _WINDOW.search(s):
        return None  # current memo uses the existing mapping
    if _WINDOW.search(s) or _OTHER.search(s):
        raise CompileError("unsupported historical memo scope")
    if _TRANSFER.search(s) and _CASH.search(s):
        return "f.last_out_memo"
    if _OUT.search(s) and not _CASH.search(s):
        if _TRANSFER.search(s) and not re.search(r"\boutgoing (?:payment|transaction|memo)s?\b", s):
            return "f.last_memo"
        return "f.last_out_memo"
    if _TRANSFER.search(s) and not _CASH.search(s):
        return "f.last_memo"
    raise CompileError("ambiguous historical memo; requires semantic parser")


# The base compiler protects double-quoted literals before calling these helpers.
_TOKEN = r"§q\d+§"
_JOIN = r"(?:\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+)"
_LITERAL_LIST = _TOKEN + r"(?:" + _JOIN + _TOKEN + r")*"
_LIST = re.compile(r"\bcontains any of these,? ignoring case\s*:?\s*(?:" + _LITERAL_LIST + r"|(?:the )?empty list(?: of values)?)")
_LIST_VALUE = re.compile(_LITERAL_LIST)
_TYPE_OR = re.compile(r"\b(?:transfers?|(?:mfs )?cash[- ]?outs?)\s+or\s+(?:transfers?|(?:mfs )?cash[- ]?outs?)\b")


def quoted_memo_values(s, values):
    """Preserve exact literals, including Oxford-comma lists and empty strings."""
    if not _LIST_VALUE.fullmatch(s):
        return None
    return [values[int(i)] for i in re.findall(r"§q(\d+)§", s)]


def split_memo_list_group(s, split_top):
    """Split only unambiguous conjunctions outside protected literal lists.

    Returns (group, restored child clauses), or None to use existing leaf parser.
    The caller recursively parses child clauses using the shared compiler.
    """
    saved = []

    def mask(m):
        token = f"§memo_mask{len(saved)}§"
        saved.append((token, m.group(0)))
        return token

    masked = _LIST.sub(mask, s)
    if not saved:
        return None
    masked = _TYPE_OR.sub(mask, masked)
    def restore(part):
        for token, original in reversed(saved):
            part = part.replace(token, original)
        return part

    prefix = re.match(r"^(?:either\s+|any one of these\s*:\s*)", masked)
    if prefix:
        return "any", [restore(p) for p in split_top(masked[prefix.end():], r"\s+or\s+|\s*;\s*")]
    prefix = re.match(r"^(?:both\s+|all of these\s*:\s*)", masked)
    if prefix:
        return "all", [restore(p) for p in split_top(masked[prefix.end():], r",\s*and\s+|\s+and\s+|\s*;\s*")]
    parts = split_top(masked, r",\s*and\s+|\s+and\s+|\s*;\s*|,\s+(?=(?:it\b|the\b|their\b|either\b|this\b))")
    if len(parts) > 1:
        return "all", [restore(p) for p in parts]
    parts = split_top(masked, r"\s+or\s+")
    if len(parts) > 1:
        return "any", [restore(p) for p in parts]
    return None
