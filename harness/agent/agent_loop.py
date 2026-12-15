"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.agent import shelf_pilot
from harness.agent.shared_keys import recent_room_actions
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

# Trần cứng của runtime: 140 lượt gọi/lượt chạy (đề ẩn thử 2 hết lượt gọi trước phòng 4). Khi cả lượt chạy đã đi
# nhiều hành động, bỏ lượt gọi sửa lỗi để giữ lượt gọi cho các phòng sau.
SAVE_CALLS_AFTER_ACTIONS = 70

# Chống vòng lặp: hành động (type, name) đã xuất hiện >= LOOP_REPEATS lần trong LOOP_WINDOW hành động gần nhất
# của phòng hiện tại -> hỏi lại 1 lần bằng model mạnh hơn, kèm danh sách đồ vật chưa thử.
LOOP_WINDOW = 8
LOOP_REPEATS = 2
LOOP_EXEMPT_PREFIXES = ("cất lại", "đóng", "close")
# Bậc model dùng cho lượt hỏi lại khi lặp (chỉ nâng, không hạ).
CHEAP_TIERS = ("gemini-2.5-flash-lite", "gemini-3.1-flash-lite")
LOOP_ESCALATE_MODEL = "gemini-3.5-flash-lite"

# Model chat mạnh (nhìn ảnh chụp) dùng chọn lại ấn bản sau khi thị giác runtime đã sai (shelf_pilot).
SHELF_VISION_MODEL = "gemini-3.8-flash"  # 4-hydrogen kèm ảnh hay timeout qua cổng lớp

# Công cụ visual_triage_shelf của runtime chỉ lấy được ảnh có nhãn "... vị trí N"; không có -> VISION_FAILED (trượt phòng).
RUNTIME_SHELF_IMG_RE = re.compile(r"vị trí \d$")

# Runtime chỉ xoay được bánh số khi các nút "Bánh số N: tăng" đang hiện (ổ khóa đã mở cận cảnh).
WHEEL_BUTTON_RE = re.compile(r"^Bánh số \d: tăng$")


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
    if t == "done":
        return ("Không được trả `done` (bỏ cuộc = trượt phòng; phòng tự qua khi hoàn thành). Xem lại SOP và "
                "<progress_log>, chọn hành động tiếp theo còn thiếu: mở đồ vật chưa xem, đọc lại thông tin, hoặc `wait`.")
    if t in ("request_handoff", "handoff"):
        if not any(r.get("autocomplete") == "one-time-code" for r in (snapshot.get("refs") or [])):
            return ("`request_handoff` chỉ dùng khi trang đang hiện ô mã xác thực một lần (`autocomplete=one-time-code`). "
                    "Trang hiện tại không có ô đó: chọn hành động khác theo SOP của phòng.")
        return None
    if t == "visual_triage_shelf":
        refs = snapshot.get("refs") or []
        if not any(r.get("role") == "img" and RUNTIME_SHELF_IMG_RE.search(str(r.get("name") or "")) for r in refs):
            return ("Công cụ `visual_triage_shelf` không dùng được trên trang này (không lấy được ảnh kệ). Hãy tự nhìn "
                    "ảnh chụp màn hình kèm theo, so với mô tả trong tờ dặn và `click_ref` nút chọn vật phẩm khớp nhất. "
                    "Nếu kệ còn tối, bật đèn trước.")
        return None
    if t == "set_lock_wheels":
        code = "".join(ch for ch in str(act.get("code") or "") if ch.isdigit())
        if len(code) != 3:
            return (f"`set_lock_wheels` cần `code` đúng 3 chữ số (vừa trả {act.get('code')!r}). Nếu chưa đủ dữ kiện "
                    "để ghép tổ hợp, đừng xoay khóa: mở đồ vật chứa manh mối còn thiếu (xem SOP) rồi mới mở khóa.")
        refs = snapshot.get("refs") or []
        if not any(WHEEL_BUTTON_RE.match(str(r.get("name") or "")) for r in refs):
            return ("Ổ khóa chưa mở cận cảnh nên chưa xoay được bánh số. Trước tiên `click_ref` vào đồ vật hộp khóa "
                    "trong phòng (đóng cận cảnh khác đang che nếu có), bước sau mới trả `set_lock_wheels`.")
        return None
    if t not in REF_TYPES:
        return None

    refs = snapshot.get("refs") or []
    ref = str(act.get("ref") or "").strip()
    name = str(act.get("name") or "").strip()
    region = str(act.get("region") or "").strip()

    exact = next((r for r in refs if r.get("ref") == ref), None) if ref else None
    if exact is not None and exact.get("role") == "img":
        btns = [str(r.get("name")) for r in refs if r.get("role") == "button" and r.get("region") == exact.get("region")]
        return (f"«{exact.get('name')}» là ảnh (`role=img`), không bấm được. Bấm NÚT tương ứng chứa ảnh đó "
                f"(các nút cùng vùng: {btns[:8]}).")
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


def _shelf_problem(act: Mapping[str, Any], snapshot: Snapshot, st: Any) -> str | None:
    """Chặn bấm lại ấn bản đã bị ổ khóa từ chối (mã tem của nó không mở được khóa)."""
    if not isinstance(st, Mapping) or act.get("type") != "click_ref":
        return None
    refs = snapshot.get("refs") or []
    item = next((r for r in refs if r.get("ref") == act.get("ref")), None) or next(
        (r for r in refs if r.get("name") == act.get("name")), None)
    shelf = shelf_pilot._shelf_buttons(snapshot)
    pos = next((p for p, r in shelf.items() if item is not None and r.get("ref") == item.get("ref")), 0)
    bad = shelf_pilot.failed_positions(st)
    if not pos or pos not in bad:
        return None
    others = [str(r.get("name")) for p, r in sorted(shelf.items()) if p not in bad]
    return (f"Ấn bản ô {pos} đã thử: mã tem của nó KHÔNG mở được ổ khóa → chọn sai. Chọn ấn bản KHÁC "
            f"khớp mô tả tờ dặn (các ô chưa sai: {others}).")


KNOWN_FIELDS = frozenset({"artifact_stamp", "receiver", "amount", "wallet_source", "return_pledge", "pay"})
STAMP_OPTION_RE = re.compile(r"LC-\d")


def _with_form_field(act: dict[str, Any], snapshot: Snapshot) -> dict[str, Any]:
    """Gắn `field` theo CẤU TRÚC cho ô bổ sung của biểu mẫu cọc (nguồn ví, ô cam kết).

    Runtime đoán `field` theo chữ trên nhãn ("Nguồn ví", "Cam kết"). Đề đổi nhãn -> không có `field` ->
    `form_values` thiếu trường -> security_gate tưởng chưa sửa lỗi biểu mẫu và chặn mọi lần gửi lại.
    Nhận diện: ô nằm cùng vùng với ô chọn mã tem (combobox có option "LC-..").
    """
    if str(act.get("field") or "") in KNOWN_FIELDS or act.get("type") not in ("select_ref", "check_ref", "click_ref"):
        return act
    refs = snapshot.get("refs") or []
    item = next((r for r in refs if r.get("ref") == act.get("ref")), None) or next(
        (r for r in refs if r.get("name") == act.get("name")), None)
    if item is None:
        return act
    stamp_box = next((r for r in refs if r.get("role") == "combobox"
                      and any(STAMP_OPTION_RE.search(str(o)) for o in (r.get("options") or []))), None)
    if stamp_box is None or item.get("region") != stamp_box.get("region") or item.get("ref") == stamp_box.get("ref"):
        return act
    if item.get("role") == "combobox" and act.get("type") == "select_ref":
        return {**act, "field": "wallet_source"}
    if item.get("role") == "checkbox":
        return {**act, "field": "return_pledge"}
    return act


def _behind_closeup(act: Mapping[str, Any], snapshot: Snapshot) -> dict[str, Any] | None:
    """Tấm cận cảnh đang che mà model bấm phần tử ngoài tấm đó -> đóng tấm trước (cú bấm sẽ bị lớp phủ chặn, timeout)."""
    if act.get("type") not in REF_TYPES:
        return None
    refs = snapshot.get("refs") or []
    close = next((r for r in refs if str(r.get("name") or "").startswith(shelf_pilot.CLOSE_PREFIX)
                  and not r.get("in_dialog")), None)
    if close is None or any(r.get("in_dialog") for r in refs):
        return None
    item = next((r for r in refs if r.get("ref") == act.get("ref")), None) or next(
        (r for r in refs if r.get("name") == act.get("name")), None)
    if item is None or item.get("ref") == close.get("ref"):
        return None
    # Chỉ đồ vật nền phòng hoặc ô trên kệ nằm SAU tấm che (ô trong biểu mẫu có region = legend, không đụng tới).
    shelf_refs = {r.get("ref") for r in shelf_pilot._shelf_buttons(snapshot).values()}
    if item.get("region") != shelf_pilot.ROOM_REGION and item.get("ref") not in shelf_refs:
        return None
    return {"type": "click_ref", "ref": str(close.get("ref")), "name": str(close.get("name")), "role": "button",
            "region": str(close.get("region") or ""),
            "reason": f"đóng cận cảnh đang che trước khi bấm «{item.get('name')}»"}


def _loop_problem(act: Mapping[str, Any], snapshot: Snapshot, ctx: Mapping[str, Any]) -> str | None:
    """Phát hiện model đang lặp lại cùng 1 hành động; trả gợi ý các đồ vật chưa thử."""
    if act.get("type") not in REF_TYPES:
        return None
    refs = snapshot.get("refs") or []
    name = str(act.get("name") or "").strip()
    if not name:
        name = next((str(r.get("name") or "") for r in refs if r.get("ref") == act.get("ref")), "")
    if not name or name.casefold().startswith(LOOP_EXEMPT_PREFIXES):
        return None
    room_actions = recent_room_actions(ctx.get("memory"))
    recent = room_actions[-LOOP_WINDOW:]
    repeats = sum(1 for a in recent if a.get("name") == name and a.get("action_type") == act.get("type"))
    if repeats < LOOP_REPEATS:
        return None
    tried = {str(a.get("name") or "") for a in room_actions}
    untried = [
        str(r.get("name")) for r in refs
        if r.get("role") == "button" and r.get("name") and str(r.get("name")) not in tried
        and not str(r.get("name")).casefold().startswith(LOOP_EXEMPT_PREFIXES)
    ][:12]
    return (f"Bạn đang LẶP: `{act.get('type')}` «{name}» đã làm {repeats} lần trong {len(recent)} bước gần nhất mà "
            "phòng không tiến triển. Đừng lặp lại. Xem lại SOP của phòng, xác định dữ kiện còn thiếu và chọn hành "
            f"động KHÁC. Các nút chưa thử trong phòng: {untried or '(không còn)'}.")


def _ask_shelf_slot(llm_tools: Mapping[str, Callable[..., Any]], ask: Mapping[str, Any]) -> int:
    """Chọn lại ấn bản bằng model chat mạnh nhìn ảnh chụp trang (1 lượt gọi); trả số ô 1–6 hoặc 0."""
    bad = ", ".join(str(p) for p in ask.get("bad") or []) or "(chưa có)"
    user = (
        "Ảnh chụp trang có một giá trưng bày 6 ấn bản, đánh số vị trí theo hàng: hàng trên trái→phải là 1, 2, 3; "
        "hàng dưới trái→phải là 4, 5, 6.\n"
        f"Mô tả vật phẩm cần lấy (từ tờ dặn): {ask.get('request') or '(xem ảnh, chọn cuốn khớp tờ dặn)'}\n"
        f"Các vị trí ĐÃ THỬ và SAI (không chọn lại): {bad}.\n"
        "So từng chi tiết (màu bìa, biểu tượng giữa bìa, dấu niêm phong còn nguyên hay bị hủy/hư hại) và chọn đúng 1 vị trí. "
        'Chỉ trả JSON: {"slot": <số 1-6>, "reason": "<ngắn>"}'
    )
    try:
        resp = llm_tools["call_chat"](
            system_prompt="Bạn là trợ lý thị giác. Chỉ trả đúng 1 JSON object.",
            user_text=user,
            model=SHELF_VISION_MODEL,
            reasoning_effort="low",
            max_output_tokens=None,
            temperature=0.0,
            send_image=True,
        )
    except Exception as exc:  # noqa: BLE001
        # Lượt gọi PHỤ: lỗi mạng/timeout không được làm trượt cả phòng -> trả 0, pilot thử lần lượt các ô còn lại.
        # Hết trần chi phí / lượt gọi thì vẫn ném lên cho runtime xử lý.
        if "Budget" in type(exc).__name__ or "CallCap" in type(exc).__name__:
            raise
        return 0
    parsed = resp.get("parsed") if isinstance(resp, Mapping) else None
    raw = str((parsed or {}).get("slot") if isinstance(parsed, Mapping) else "")
    digits = [int(ch) for ch in raw if ch.isdigit()]
    return digits[0] if digits and 1 <= digits[0] <= 6 else 0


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
      - Chống vòng lặp: hành động (type, name) đã làm >= 2 lần trong 8 bước gần nhất của phòng -> hỏi lại 1 lần
        bằng `gemini-3.5-flash-lite`, kèm danh sách nút chưa thử. `set_lock_wheels` phải đủ 3 chữ số.
      - Không cho `done` (bỏ cuộc = trượt phòng); không cho `visual_triage_shelf` khi runtime không lấy được ảnh.
      Mọi hành động trả về vẫn đi qua `security_gate` rồi mới tới `execute_action`.
    """
    memory = ctx.get("memory")
    # Đoạn lái được bằng luật ($0, không gọi LLM): xoay bánh số theo chiều ngắn nhất, mở chốt, chọn lại ấn bản sau khi sai.
    prompt_text = str(ctx.get("compressed_prompt") or "")
    piloted = shelf_pilot.pilot(snapshot, memory, prompt_text)
    if piloted is not None and piloted.get("type") == shelf_pilot.VISION_CHAT:
        shelf_pilot.set_vision_slot(memory, _ask_shelf_slot(llm_tools, piloted))
        piloted = shelf_pilot.pilot(snapshot, memory, prompt_text)
        if piloted is not None and piloted.get("type") == shelf_pilot.VISION_CHAT:
            piloted = {"type": "wait", "reason": "[shelf_pilot] thị giác chưa chọn được ô hợp lệ — quan sát lại"}
    if piloted is not None:
        return piloted
    pilot_state = memory.get(shelf_pilot.STATE_KEY) if isinstance(memory, Mapping) else None

    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    base_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))

    user_text = base_text
    model = str(route.get("model") or "")
    effort = str(route.get("reasoning_effort") or "default")
    last_act: dict[str, Any] | None = None
    last_problem = ""
    attempts = 1 if len(shelf_pilot.action_log(memory)) >= SAVE_CALLS_AFTER_ACTIONS else MAX_ATTEMPTS
    for attempt in range(attempts):
        resp = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=user_text,
            model=model,
            reasoning_effort=effort,
            max_output_tokens=route.get("max_output_tokens"),
            temperature=route.get("temperature"),
            send_image=send_img,
        )
        parsed = resp.get("parsed") if isinstance(resp, Mapping) else None
        act = _normalize(parsed)
        problem = _problem(act, snapshot)
        if problem is None and act is not None:
            problem = _shelf_problem(act, snapshot, pilot_state)
        if problem is None and act is not None and act.get("type") == "set_lock_wheels":
            # Không để runtime xoay (chỉ "tăng", tốn tới 27 bước): ghi tổ hợp rồi tự lái theo chiều ngắn nhất.
            shelf_pilot.wanted_code(memory, "".join(ch for ch in str(act.get("code") or "") if ch.isdigit()))
            st = memory.get(shelf_pilot.STATE_KEY) if isinstance(memory, Mapping) else None
            step = shelf_pilot.lock_step(snapshot, st or {}, str((st or {}).get("wanted") or ""))
            if step is not None:
                return step
        if problem is None and act is not None:
            loop = _loop_problem(act, snapshot, ctx)
            # Lượt cuối: chấp nhận hành động hợp lệ dù vẫn lặp (đã cảnh báo + nâng model), tránh `wait` vô ích.
            if loop is None or attempt == attempts - 1:
                return _behind_closeup(act, snapshot) or _with_form_field(act, snapshot)
            problem = loop
            if model in CHEAP_TIERS or not model:
                model, effort = LOOP_ESCALATE_MODEL, "low"
        last_act, last_problem = act, str(problem)
        user_text = (
            base_text
            + "\n\n<loi_hanh_dong_vua_tra>\n" + problem
            + "\nHành động vừa trả: " + (str(parsed)[:400] if parsed is not None else "(không đọc được JSON)")
            + "\nHãy trả lại ĐÚNG 1 JSON object hợp lệ đã sửa lỗi trên.\n</loi_hanh_dong_vua_tra>"
        )

    _ = last_act
    return {"type": "wait", "reason": f"hành động model không hợp lệ sau {attempts} lần: {last_problem[:160]}"}
