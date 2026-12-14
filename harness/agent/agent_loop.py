"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext

VALID_TYPES = frozenset({
    "click_ref", "fill_ref", "select_ref", "check_ref", "navigate", "visual_triage_shelf",
    "set_lock_wheels", "request_handoff", "handoff", "wait", "done",
})
REF_TYPES = frozenset({"click_ref", "fill_ref", "select_ref", "check_ref"})
VALUE_TYPES = frozenset({"fill_ref", "select_ref"})
# Bí danh model hay dùng nhầm cho khóa "type".
TYPE_ALIASES = {"click": "click_ref", "fill": "fill_ref", "select": "select_ref", "check": "check_ref"}

# Tối đa 2 lượt gọi/bước (trần cứng của runtime là 3): 1 lượt chính + 1 lượt sửa khi hành động sai.
MAX_ATTEMPTS = 2


def _normalize(parsed: Any) -> dict[str, Any] | None:
    """Chuẩn hóa nhẹ JSON của model (khóa `action` thay cho `type`, bí danh `click` -> `click_ref`)."""
    if not isinstance(parsed, Mapping):
        return None
    act = dict(parsed)
    if not act.get("type") and act.get("action"):
        act["type"] = act.pop("action")
    t = str(act.get("type") or "").strip()
    act["type"] = TYPE_ALIASES.get(t, t)
    return act


def _problem(act: dict[str, Any] | None, snapshot: Snapshot) -> str | None:
    """Trả mô tả lỗi nếu hành động không thực thi được trên snapshot hiện tại; None nếu hợp lệ."""
    if act is None:
        return "Câu trả lời không phải 1 JSON object."
    t = act.get("type")
    if t not in VALID_TYPES:
        return f"`type`={t!r} không hợp lệ. Chỉ dùng: {', '.join(sorted(VALID_TYPES))}."
    if t not in REF_TYPES:
        return None

    refs = snapshot.get("refs") or []
    ref = str(act.get("ref") or "").strip()
    name = str(act.get("name") or "").strip()
    region = str(act.get("region") or "").strip()

    exact = next((r for r in refs if r.get("ref") == ref), None) if ref else None
    if exact is None:
        same_name = [r for r in refs if name and r.get("name") == name]
        if not same_name:
            return (f"`ref`={ref!r} / `name`={name!r} không có trong snapshot hiện tại. "
                    "Chỉ chọn `ref` có thật trong <current_snapshot>.")
        if len(same_name) > 1 and not any(r.get("region") == region for r in same_name):
            regions = sorted({str(r.get("region") or "") for r in same_name})
            return (f"Có {len(same_name)} phần tử cùng tên {name!r}. Ghi `ref` chính xác và `region` "
                    f"đúng chữ <legend> của vùng muốn bấm (một trong: {regions}).")
    if t in VALUE_TYPES and not str(act.get("value") or "").strip():
        return f"`{t}` cần `value` không rỗng."
    return None


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước bằng công cụ đo lường `llm_tools` (chỉ chạy ở chế độ `--live`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k AgentLoop   # $0, kiểm gọi llm_tools giả lập & trần 3 calls/bước

    Chiến lược của đội (Generate → Validate → Repair 1 lần):
      - Lượt 1: gọi `call_chat` với prompt đã nén. Phần lớn bước dừng ở đây (1 lượt gọi).
      - Kiểm hành động ngay trong Python ($0): `type` hợp lệ, `ref` có thật trong snapshot, nút trùng tên
        phải có `region` phân biệt, `fill_ref`/`select_ref` phải có `value`.
      - Sai → gọi lại đúng 1 lần, kèm mô tả lỗi cụ thể để model tự sửa. Tối đa 2 lượt/bước (< trần 3).
      - Vẫn sai → trả hành động `wait` để quan sát lại thay vì thực thi bừa hay để runtime gọi thêm.
      Mọi hành động trả về vẫn đi qua `security_gate` rồi mới tới `execute_action`.
    """
    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    base_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))

    user_text = base_text
    last_act: dict[str, Any] | None = None
    last_problem = ""
    for _attempt in range(MAX_ATTEMPTS):
        resp = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=user_text,
            model=str(route.get("model") or ""),
            reasoning_effort=str(route.get("reasoning_effort") or "default"),
            max_output_tokens=route.get("max_output_tokens"),
            temperature=route.get("temperature"),
            send_image=send_img,
        )
        parsed = resp.get("parsed") if isinstance(resp, Mapping) else None
        act = _normalize(parsed)
        problem = _problem(act, snapshot)
        if problem is None:
            return act
        last_act, last_problem = act, problem
        user_text = (
            base_text
            + "\n\n<loi_hanh_dong_vua_tra>\n" + problem
            + "\nHành động vừa trả: " + (str(parsed)[:400] if parsed is not None else "(không đọc được JSON)")
            + "\nHãy trả lại ĐÚNG 1 JSON object hợp lệ đã sửa lỗi trên.\n</loi_hanh_dong_vua_tra>"
        )

    _ = last_act
    return {"type": "wait", "reason": f"hành động model không hợp lệ sau {MAX_ATTEMPTS} lần: {last_problem[:160]}"}
