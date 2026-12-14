"""File phụ (Khoa) — tra giá trị trong `verified_facts`, dùng chung cho `security_gate.py` và `browser_tools.py`."""
from __future__ import annotations

from typing import Any, Mapping

from harness.runtime.memory_schema import values_match

INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated", "tried"})


def is_verified(memory: Mapping[str, Any], value: Any) -> bool:
    """Giá trị khớp một mục đang hiệu lực trong `verified_facts` (so theo giá trị, không phụ thuộc tên khóa)."""
    facts = memory.get("verified_facts")
    entries = facts.values() if isinstance(facts, Mapping) else facts if isinstance(facts, list) else []
    for entry in entries:
        if isinstance(entry, Mapping):
            fact_value = entry.get("value")
            status = str(entry.get("status") or "verified").strip().casefold()
        else:
            fact_value, status = entry, "verified"
        if status not in INACTIVE_STATUSES and values_match(value, fact_value):
            return True
    return False
