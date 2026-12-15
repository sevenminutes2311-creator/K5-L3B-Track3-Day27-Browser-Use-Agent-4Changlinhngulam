"""Mô-đun phụ của [6] — Lái tự động phần ổ khóa ở phòng kệ ấn bản, $0 không gọi LLM (`harness/agent/shelf_pilot.py`).

Vì sao cần: mỗi cú bấm bánh số tính là 1 bước (trần 60 bước/phòng). Runtime chỉ xoay "tăng" nên tổ hợp như 789
tốn 24 bước; chỉ cần chọn nhầm ấn bản 1 lần là lần mở khóa thứ hai hết bước (đề ẩn thử 2: "hết số bước").

Việc làm (chỉ đọc chữ trên trang + nhật ký hành động hạ tầng, không đọc data-* hay gọi API phiên):
  - Đọc bánh số hiện tại từ chữ của tấm cận cảnh ổ khóa, xoay theo chiều NGẮN NHẤT (tăng hoặc giảm, ≤ 5 nấc/bánh).
  - Tổ hợp = chữ số "Ngăn kệ số" + 2 chữ số mã tem của ấn bản vừa mở cận cảnh ("vị trí k" … "LC-xx").
  - Ghi nhớ tổ hợp đã bị ổ khóa từ chối -> không thử lại; ấn bản đó coi như chọn sai.
  - Chọn lại: lần đầu hỏi lại công cụ thị giác kèm danh sách ô đã sai; sau đó thử lần lượt các ô chưa thử.
Trạng thái nhỏ (mã tem theo vị trí, mô tả trong tờ dặn) lưu trong `memory["shelf_pilot"]` (Working Memory, sống theo lượt chạy).
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.agent.memory import _promote_stamp

WHEEL_RE = re.compile(r"^Bánh số (\d): (tăng|giảm)$")
UNLOCK_RE = re.compile(r"^Mở chốt")
CLOSE_PREFIX = "Cất lại:"
# Chữ của tấm cận cảnh ổ khóa: "▲ 0 1 … 9 <giá trị> ▼" cho từng bánh.
WHEEL_VALUE_RE = re.compile(r"0\s+1\s+2\s+3\s+4\s+5\s+6\s+7\s+8\s+9\s+(\d)\s+▼")
# Chữ của tấm cận cảnh ấn bản: "… · vị trí 6\nLC-62".
BOOK_STAMP_RE = re.compile(r"vị trí (\d)\s*\n?\s*LC-(\d{2,})")
DRAWER_RE = re.compile(r"ngăn\s+kệ\s+số\s*:?\s*(\d)\b", re.IGNORECASE)
SHELF_BUTTON_RE = re.compile(r"vị trí (\d)$")
ROOM_REGION = "Căn phòng"
LOCK_PROP_RE = re.compile(r"kho[áa]|hộp", re.IGNORECASE)
DOOR_RE = re.compile(r"\bsang\b|đang kho[áa]|^cửa|^cổng", re.IGNORECASE)
SLOT_NUMBER_RE = re.compile(r"(\d)\s*$")
REQUEST_RE = re.compile(r"(?:lấy giúp|nhờ bạn|rút giúp|tìm giúp)[^\n]*:\s*\n*(.+)", re.IGNORECASE)
RUNTIME_SHELF_IMG_RE = re.compile(r"vị trí \d$")
VISION_CHAT = "_vision_chat"  # hành động nội bộ: agent_loop hỏi model chat mạnh kèm ảnh chụp kệ (không trả ra runtime)
VISION_RESULT_RE = re.compile(r"vision_shelf_result\W+SLOT_(\d)")
SLOT_COUNT = 6
STATE_KEY = "shelf_pilot"
# Số lần hỏi lại công cụ thị giác (kèm danh sách ô sai) trước khi chuyển sang thử lần lượt.
MAX_RETRIAGE = 2
# Số lần hỏi model chat mạnh nhìn ảnh chụp kệ: 1 khi có thị giác runtime (đã hỏi 2 lần), 2 khi nhãn ảnh lạ.
MAX_VISION_CHAT_RUNTIME = 1
# Pilot lặp cùng 1 hành động (không phải xoay bánh) từ chừng này lần mà không tiến triển -> tự tắt.
LOOP_LIMIT = 3
MAX_VISION_CHAT_NO_RUNTIME = 2


def _refs(snapshot: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]


def _click(ref: Mapping[str, Any], reason: str) -> dict[str, Any]:
    return {
        "type": "click_ref",
        "ref": str(ref.get("ref") or ""),
        "name": str(ref.get("name") or ""),
        "role": str(ref.get("role") or "button"),
        "region": str(ref.get("region") or ""),
        "reason": "[shelf_pilot] " + reason,
    }


def _state(memory: Any) -> dict[str, Any]:
    if not isinstance(memory, dict):
        return {}
    st = memory.get(STATE_KEY)
    if not isinstance(st, dict):
        st = {"stamps": {}, "drawer": "", "request": "", "last_pos": 0, "retriage": 0, "failed_codes": []}
        memory[STATE_KEY] = st
    return st


def action_log(memory: Any) -> list[Mapping[str, Any]]:
    mem = memory if isinstance(memory, Mapping) else {}
    prog = mem.get("progress_log")
    log = prog.get("tried_actions_log") if isinstance(prog, Mapping) else None
    if not isinstance(log, list):
        log = mem.get("tried_actions_log")
    return [a for a in (log or []) if isinstance(a, Mapping)]


def _drawer_from_memory(memory: Any) -> str:
    vf = memory.get("verified_facts") if isinstance(memory, Mapping) else None
    entry = vf.get("drawer_digit") if isinstance(vf, Mapping) else None
    val = str(entry.get("value") or "") if isinstance(entry, Mapping) else ""
    return val if len(val) == 1 and val.isdigit() else ""


def observe(snapshot: Mapping[str, Any], memory: Any) -> dict[str, Any]:
    """Cập nhật trạng thái từ chữ trang hiện tại (mã tem theo vị trí, chữ số ngăn kệ, mô tả tờ dặn, mã đã sai)."""
    st = _state(memory)
    if not st:
        return st
    text = str(snapshot.get("text") or "")
    m = BOOK_STAMP_RE.search(text)
    if m:
        st["stamps"][m.group(1)] = m.group(2)
        st["last_pos"] = int(m.group(1))
    d = DRAWER_RE.search(text) or None
    if d:
        st["drawer"] = d.group(1)
    elif not st.get("drawer"):
        st["drawer"] = _drawer_from_memory(memory)
    if st.get("request_src") != "slip" and any(str(r.get("name") or "").startswith(CLOSE_PREFIX) for r in _refs(snapshot)):
        q = REQUEST_RE.search(text)
        if q and len(q.group(1).strip()) >= 20:
            st["request"], st["request_src"] = q.group(1).strip(), "slip"
        elif not st.get("request") and read_wheels(snapshot) is None and not BOOK_STAMP_RE.search(text):
            st["request"] = request_from_text(text)
    log = action_log(memory)
    last = log[-1] if log else None
    last_name = str((last or {}).get("name") or "")
    wheels = read_wheels(snapshot)
    # Đồ vật vừa bấm làm hiện ổ khóa -> nhớ tên để tự mở lại ổ khóa khi thử ấn bản khác.
    if wheels is not None and last_name and not (
        WHEEL_RE.match(last_name) or UNLOCK_RE.search(last_name) or last_name.startswith(CLOSE_PREFIX)
    ):
        st["lock_opener"] = last_name
    # Bước trước vừa bấm "Mở chốt" mà vẫn còn ở phòng kệ (thấy kệ / ổ khóa) -> tổ hợp đó bị từ chối.
    if last is not None and UNLOCK_RE.search(last_name) and int(last.get("step") or -1) != st.get("seen_unlock_step"):
        st["seen_unlock_step"] = int(last.get("step") or -1)
        code = "".join(str(w) for w in wheels) if wheels is not None else str(st.get("pending_code") or "")
        still_here = wheels is not None or bool(_shelf_buttons(snapshot))
        if still_here and len(code) == 3 and code not in st["failed_codes"]:
            st["failed_codes"].append(code)
        pilot_code = str(st.get("pending_code") or "")
        st["pending_code"] = ""
        if not still_here and len(pilot_code) == 3 and isinstance(memory, dict):
            # Khóa mở bằng tổ hợp pilot vừa xoay -> mã tem đúng = 2 chữ số cuối. Ghi thẳng thành dữ kiện bền
            # (memory.py chỉ lấy mã tem NHÌN THẤY GẦN NHẤT, có thể là của cuốn khác vì pilot không xem lại cận cảnh).
            stamp = "LC-" + pilot_code[1:]
            _promote_stamp(memory, stamp, int(last.get("step") or 0), stamp, "action_result")
            st["unlocked_stamp"] = stamp
    return st


def read_wheels(snapshot: Mapping[str, Any]) -> list[int] | None:
    vals = WHEEL_VALUE_RE.findall(str(snapshot.get("text") or ""))
    return [int(v) for v in vals] if len(vals) == 3 else None


def _shelf_buttons(snapshot: Mapping[str, Any]) -> dict[int, Mapping[str, Any]]:
    """Nút ô trên kệ, nhận theo CẤU TRÚC (đề có thể đổi tên nút): nút cùng vùng với >= 3 ảnh, tên kết thúc bằng số ô."""
    refs = _refs(snapshot)
    counts: dict[str, int] = {}
    for r in refs:
        if r.get("role") == "img":
            reg = str(r.get("region") or "")
            counts[reg] = counts.get(reg, 0) + 1
    shelf_regions = {reg for reg, n in counts.items() if n >= 3}
    out: dict[int, Mapping[str, Any]] = {}
    for r in refs:
        if r.get("role") != "button" or str(r.get("region") or "") not in shelf_regions:
            continue
        m = SLOT_NUMBER_RE.search(str(r.get("name") or ""))
        if m:
            out[int(m.group(1))] = r
    return out


def _code_for(st: Mapping[str, Any], pos: int) -> str:
    drawer = str(st.get("drawer") or "")
    stamp = str((st.get("stamps") or {}).get(str(pos)) or "")
    return drawer + stamp if len(drawer) == 1 and len(stamp) == 2 else ""


def _distance(a: str, b: str) -> int:
    """Số nấc xoay ít nhất để đổi tổ hợp a -> b (mỗi bánh xoay chiều ngắn hơn)."""
    if len(a) != 3 or len(b) != 3:
        return 0
    return sum(min((int(y) - int(x)) % 10, (int(x) - int(y)) % 10) for x, y in zip(a, b))


def _nearest_known(st: Mapping[str, Any], current: str) -> int:
    """Ô đã biết mã tem, chưa sai, có tổ hợp gần tổ hợp hiện tại nhất (0 nếu không còn)."""
    bad = failed_positions(st)
    known = [int(p) for p in (st.get("stamps") or {}) if int(p) not in bad and _code_for(st, int(p))]
    return min(known, key=lambda p: (_distance(current, _code_for(st, p)), p)) if known else 0


def target_code(st: Mapping[str, Any]) -> str:
    """Tổ hợp = chữ số ngăn kệ + 2 chữ số mã tem của ấn bản đang thử (pilot chọn) hoặc vừa mở cận cảnh gần nhất."""
    return _code_for(st, int(st.get("candidate") or 0)) or _code_for(st, int(st.get("last_pos") or 0))


def failed_positions(st: Mapping[str, Any]) -> set[int]:
    drawer = str(st.get("drawer") or "")
    failed = set(st.get("failed_codes") or [])
    # Mã tem không phải đúng 2 chữ số (vd. mã mồi kiểu tiền tố "LC-890") không ghép được tổ hợp 3 bánh -> loại luôn.
    return {int(p) for p, s in (st.get("stamps") or {}).items()
            if drawer + str(s) in failed or len(str(s)) != 2}


def lock_step(snapshot: Mapping[str, Any], st: Mapping[str, Any], wanted: str = "") -> dict[str, Any] | None:
    """Ổ khóa đang mở cận cảnh: xoay 1 nấc về phía tổ hợp (chiều ngắn nhất) hoặc bấm mở chốt; None nếu không lái được."""
    refs = _refs(snapshot)
    wheels = read_wheels(snapshot)
    buttons = {}
    for r in refs:
        m = WHEEL_RE.match(str(r.get("name") or ""))
        if m and r.get("role") == "button":
            buttons[(int(m.group(1)), m.group(2))] = r
    if wheels is None or len(buttons) < 6:
        return None
    code = target_code(st) or wanted
    if len(code) != 3 or not code.isdigit():
        return None
    failed = set(st.get("failed_codes") or [])
    if code in failed and isinstance(st, dict):
        # Còn cuốn đã biết mã tem mà chưa thử -> ở nguyên trong ổ khóa, xoay sang tổ hợp đó (khỏi đóng/mở lại).
        alt = _nearest_known(st, "".join(str(w) for w in wheels))
        if alt:
            st["candidate"] = alt
            code = _code_for(st, alt)
    if code in failed:
        close = next((r for r in refs if str(r.get("name") or "").startswith(CLOSE_PREFIX)), None)
        return _click(close, f"tổ hợp {code} đã bị từ chối → đóng ổ khóa, chọn ấn bản khác") if close else None
    for i, (cur, tgt) in enumerate(zip(wheels, (int(c) for c in code)), start=1):
        diff = (tgt - cur) % 10
        if diff:
            direction = "tăng" if diff <= 5 else "giảm"
            return _click(buttons[(i, direction)], f"xoay bánh số {i}: {cur} → {tgt} ({direction})")
    unlock = next((r for r in refs if UNLOCK_RE.search(str(r.get("name") or "")) and r.get("role") == "button"), None)
    if unlock is None:
        return None
    if isinstance(st, dict):
        st["pending_code"] = code
    return _click(unlock, f"3 bánh số đã ở {code} → mở chốt")


def _next_candidate(snapshot: Mapping[str, Any], st: dict[str, Any], shelf: Mapping[int, Any],
                    prompt: str) -> int | dict[str, Any] | None:
    """Ô kế tiếp cần thử, theo thứ tự: kết quả thị giác runtime còn hiệu lực → hỏi thị giác runtime (kèm ô đã sai)
    → hỏi model chat mạnh nhìn ảnh chụp → lần lượt các ô chưa thử."""
    bad = failed_positions(st)
    refs = _refs(snapshot)
    runtime_vision = any(
        r.get("role") == "img" and RUNTIME_SHELF_IMG_RE.search(str(r.get("name") or "")) for r in refs
    )
    m = VISION_RESULT_RE.search(prompt)
    if m and int(m.group(1)) in shelf and int(m.group(1)) not in bad:
        return int(m.group(1))
    vc = int(st.get("vision_chat_slot") or 0)
    if vc in shelf and vc not in bad:
        return vc
    if runtime_vision and st.get("request") and int(st.get("retriage") or 0) < MAX_RETRIAGE:
        st["retriage"] = int(st.get("retriage") or 0) + 1
        wrong = ", ".join(f"SLOT_{p}" for p in sorted(bad))
        note = (f"\n\nLƯU Ý: đã thử và ổ khóa từ chối các ô {wrong} — đó KHÔNG phải vật phẩm cần tìm, hãy chọn một "
                "SLOT khác khớp nhất với mô tả.") if bad else ""
        return {
            "type": "visual_triage_shelf",
            "query": str(st["request"]) + note,
            "reason": "[shelf_pilot] hỏi thị giác chọn ấn bản" + (f" (loại ô đã sai {wrong})" if bad else ""),
        }
    limit = MAX_VISION_CHAT_RUNTIME if runtime_vision else MAX_VISION_CHAT_NO_RUNTIME
    if int(st.get("vision_chat_count") or 0) < limit:
        return {"type": VISION_CHAT, "bad": sorted(bad), "request": str(st.get("request") or "")}
    known = {int(k) for k in (st.get("stamps") or {})}
    order = [p for p in sorted(shelf) if p not in bad and p in known] + [
        p for p in sorted(shelf) if p not in bad and p not in known]
    return order[0] if order else None


def _closeup_open(refs: list[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    return next((r for r in refs if str(r.get("name") or "").startswith(CLOSE_PREFIX)), None)


def takeover_step(snapshot: Mapping[str, Any], st: dict[str, Any], prompt: str = "") -> dict[str, Any] | None:
    """Sau lần mở khóa sai đầu tiên: pilot tự lái — chọn ô kế tiếp, đọc mã tem, mở ổ khóa (xoay do lock_step)."""
    if len(str(st.get("drawer") or "")) != 1:
        return None  # chưa đọc chữ số ngăn kệ: để model mở ngăn thẻ
    refs = _refs(snapshot)
    shelf = _shelf_buttons(snapshot)
    if len(shelf) < 3:
        return None  # kệ chưa sáng (chưa bật đèn): để model làm
    if not st.get("failed_codes") and not st.get("request") and not int(st.get("last_pos") or 0):
        return None  # chưa đọc tờ dặn: để model mở tờ dặn
    bad = failed_positions(st)
    cand = int(st.get("candidate") or 0)
    if cand == 0 or cand in bad:
        last = int(st.get("last_pos") or 0)
        if len(st.get("failed_codes") or []) >= 2:
            # Đã sai >= 2 lần: xem hết mã tem các ô còn lại (mỗi ô 2 bước), rồi mở khóa MỘT lần và thử các tổ hợp
            # theo thứ tự xoay ít nấc nhất (lock_step tự chuyển tổ hợp ngay trong ổ khóa).
            unseen = [p for p in sorted(shelf) if str(p) not in (st.get("stamps") or {})]
            if unseen:
                open_cu = _closeup_open(refs)
                if open_cu is not None:
                    return _click(open_cu, "đóng cận cảnh để xem mã tem ô kế tiếp")
                return _click(shelf[unseen[0]], f"đã sai {len(st['failed_codes'])} lần → xem mã tem ô {unseen[0]}")
            cand = _nearest_known(st, str((st.get("failed_codes") or [""])[-1]))
            if not cand:
                return None
        elif last and last not in bad and _code_for(st, last):
            cand = last  # model đã tự mở cận cảnh một ô mới chưa thử -> thử luôn ô đó
        else:
            open_cu = _closeup_open(refs)
            if open_cu is not None:
                return _click(open_cu, "đóng cận cảnh để nhìn cả kệ trước khi chọn ô kế tiếp")
            nxt = _next_candidate(snapshot, st, shelf, prompt)
            if isinstance(nxt, dict):
                return nxt
            if not nxt:
                return None
            cand = int(nxt)
        st["candidate"] = cand
    close = _closeup_open(refs)
    # Không cần xem lại cận cảnh trước khi mở khóa: khi khóa mở, observe() tự ghi mã tem đúng (từ tổ hợp) vào bộ nhớ.
    if not _code_for(st, cand):
        if close is not None:
            return _click(close, "đóng cận cảnh trước khi mở ấn bản kế tiếp")
        return _click(shelf[cand], f"mở cận cảnh ấn bản vị trí {cand} để đọc mã tem (các ô đã sai: {sorted(bad)})")
    if close is not None:
        return _click(close, f"đã có mã tem ô {cand} → đóng cận cảnh, mở ổ khóa")
    opener = str(st.get("lock_opener") or "")
    lock = next((r for r in refs if r.get("name") == opener and r.get("role") == "button"), None) if opener else None
    if lock is None:
        # Chưa từng mở ổ khóa: đoán đồ vật hộp/ổ khóa trong phòng (bỏ qua cửa sang phòng khác).
        cands = [r for r in refs if r.get("role") == "button" and r.get("region") == ROOM_REGION
                 and LOCK_PROP_RE.search(str(r.get("name") or ""))
                 and not DOOR_RE.search(str(r.get("name") or ""))]
        lock = cands[0] if len(cands) == 1 else None
    if lock is None:
        return None
    return _click(lock, f"mở ổ khóa để thử tổ hợp {_code_for(st, cand)} (ấn bản vị trí {cand})")


def pilot(snapshot: Mapping[str, Any], memory: Any, prompt: str = "") -> dict[str, Any] | None:
    """Gọi đầu mỗi bước: trả hành động không cần LLM nếu đang ở đoạn lái được; None = để LLM quyết định."""
    st = observe(snapshot, memory)
    if not st or st.get("off"):
        return None
    act = lock_step(snapshot, st, str(st.get("wanted") or "")) or takeover_step(snapshot, st, prompt)
    if act is not None and _looping(st, act):
        st["off"] = True  # pilot đang lặp không tiến triển -> tắt hẳn, trả quyền cho model (an toàn hơn hết 60 bước)
        return None
    return act


def _looping(st: dict[str, Any], act: Mapping[str, Any]) -> bool:
    """Cùng một hành động pilot (trừ xoay bánh) lặp >= LOOP_LIMIT lần mà không có tiến triển (mã tem mới / tổ hợp bị thử)."""
    progress = (len(st.get("stamps") or {}), len(st.get("failed_codes") or []), int(st.get("vision_chat_count") or 0),
                int(st.get("retriage") or 0))
    if st.get("progress") != list(progress):
        st["progress"] = list(progress)
        st["recent"] = []
    name = str(act.get("name") or act.get("type") or "")
    if WHEEL_RE.match(name):
        return False
    recent = list(st.get("recent") or []) + [name]
    st["recent"] = recent[-8:]
    return recent.count(name) >= LOOP_LIMIT


def wanted_code(memory: Any, code: str) -> None:
    """LLM trả `set_lock_wheels`: ghi tổ hợp model muốn khi pilot chưa tự suy được."""
    st = _state(memory)
    if st and len(code) == 3 and code.isdigit():
        st["wanted"] = code


def set_vision_slot(memory: Any, slot: int) -> None:
    """agent_loop ghi kết quả hỏi model chat nhìn ảnh chụp kệ (0 = không đọc được)."""
    st = _state(memory)
    if st:
        st["vision_chat_count"] = int(st.get("vision_chat_count") or 0) + 1
        st["vision_chat_slot"] = int(slot or 0)


def request_from_text(text: str) -> str:
    """Mô tả vật phẩm trong tờ dặn khi câu mở đầu bị đổi: dòng dài nhất nói về bìa / ấn bản / cuốn."""
    lines = [ln.strip() for ln in text.splitlines() if len(ln.strip()) >= 40]
    lines = [ln for ln in lines if re.search(r"bìa", ln, re.IGNORECASE) and "LC-" not in ln
             and not re.search(r"mỗi vật phẩm|chốt|bánh số|ngăn k", ln, re.IGNORECASE)]
    return max(lines, key=len) if lines else ""
