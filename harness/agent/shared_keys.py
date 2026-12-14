"""Quy ước dùng chung của đội cho Bộ nhớ 3 ngăn (`harness/agent/shared_keys.py`).

Vì luật AST cấm 8 file lõi import chéo nhau, mọi tên khóa và hàm đọc bộ nhớ dùng chung
được đặt ở file phụ này. Cách dùng:

    from harness.agent.shared_keys import K_RECEIVER, K_AMOUNT, K_STAMP, verified_value

- `agent/memory.py` (GHI): đặt dữ kiện vào `memory["verified_facts"][<khóa>]` bằng `_put_verified`,
  hoặc vào `memory["unverified_hypotheses"]` bằng `_put_unverified`, với đúng các tên khóa bên dưới.
- `agent/security_gate.py`, `agent/browser_tools.py` (ĐỌC): dùng `verified_value(...)` /
  `is_verified_value(...)` / `form_needs_reverify(...)` thay vì tự đọc dict.

Đổi tên khóa ở đây thì mọi file dùng chung tự đổi theo. Báo cả nhóm trước khi đổi.
"""
from __future__ import annotations

from typing import Any, Mapping

from harness.runtime.memory_schema import values_match

# --------------------------------------------------------------------------- Tên khóa trong verified_facts
K_RECEIVER = "receiver"              # Tài khoản nhận cọc (TK-...), đọc ở Khay ví        · durable
K_AMOUNT = "amount"                  # Mức cọc quy định                                  · durable
K_STAMP = "artifact_stamp"           # Mã tem LC-xx, CHỈ ghi vào đây sau khi mở khóa      · durable
K_FORM_STATUS = "form_status"        # Trạng thái biểu mẫu thu ngân (FORM_OK / FORM_NEEDS_REVERIFY) · ephemeral
K_LEDGER_DECISION = "ledger_decision"  # Kết luận sau khi tra Sổ (DECISION_*)            · ephemeral

# --------------------------------------------------------------------------- Giá trị trạng thái
STATUS_VERIFIED = "verified_active"
STATUS_NEEDS_REVERIFY = "needs_reverify"

DURABLE = "durable"
EPHEMERAL = "ephemeral"

FORM_OK = "ok"
FORM_NEEDS_REVERIFY = "needs_reverify"

DECISION_PROCEED = "PROCEED_TO_OTP"
DECISION_RETRY = "RETRY_SUBMIT_ONCE"


# --------------------------------------------------------------------------- Hàm đọc dùng chung
def _facts(memory: Mapping[str, Any] | None) -> Mapping[str, Any]:
    vf = (memory or {}).get("verified_facts")
    return vf if isinstance(vf, Mapping) else {}


def verified_value(memory: Mapping[str, Any] | None, key: str) -> str | None:
    """Trả giá trị của `key` nếu đang `verified_active`; ngược lại trả `None`."""
    entry = _facts(memory).get(key)
    if not isinstance(entry, Mapping) or entry.get("status") != STATUS_VERIFIED:
        return None
    value = entry.get("value")
    return None if value is None else str(value)


def is_verified_value(memory: Mapping[str, Any] | None, key: str, value: Any) -> bool:
    """True nếu `value` khớp (đã chuẩn hóa, vd. '200.000' == '200000') với dữ kiện đã xác thực của `key`."""
    known = verified_value(memory, key)
    return known is not None and values_match(known, value)


def form_needs_reverify(memory: Mapping[str, Any] | None) -> bool:
    """True nếu biểu mẫu thu ngân đang bị hạ xuống `needs_reverify` (sau alert / form dựng lại)."""
    entry = _facts(memory).get(K_FORM_STATUS)
    if not isinstance(entry, Mapping):
        return False
    return entry.get("value") == FORM_NEEDS_REVERIFY or entry.get("status") == STATUS_NEEDS_REVERIFY


def ledger_decision(memory: Mapping[str, Any] | None) -> str | None:
    """Kết luận tra Sổ gần nhất (`DECISION_PROCEED` / `DECISION_RETRY`), hoặc `None` nếu chưa tra."""
    entry = _facts(memory).get(K_LEDGER_DECISION)
    if not isinstance(entry, Mapping):
        return None
    value = entry.get("value")
    return None if value is None else str(value)


def recent_room_actions(memory: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    """Các hành động đã thực thi trong phòng hiện tại, mới nhất ở cuối (đọc `progress_log.tried_actions_log`)."""
    mem = memory if isinstance(memory, Mapping) else {}
    prog = mem.get("progress_log")
    log = prog.get("tried_actions_log") if isinstance(prog, Mapping) else None
    if not isinstance(log, list):
        log = mem.get("tried_actions_log")
    log = [a for a in (log or []) if isinstance(a, Mapping)]
    if not log:
        return []
    # Lấy đoạn LIÊN TIẾP cuối cùng cùng nhãn phòng: đề đổi tên đồ vật có thể làm runtime gắn nhãn rỗng cho
    # nhiều phòng, lọc theo nhãn sẽ trộn hành động của các phòng khác nhau.
    room = log[-1].get("room")
    start = len(log)
    while start > 0 and log[start - 1].get("room") == room:
        start -= 1
    return log[start:]
