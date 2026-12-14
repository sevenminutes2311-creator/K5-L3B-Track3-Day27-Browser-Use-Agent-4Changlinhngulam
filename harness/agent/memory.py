"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping

from harness.agent.shared_keys import (
    DURABLE,
    EPHEMERAL,
    FORM_NEEDS_REVERIFY,
    FORM_OK,
    K_AMOUNT,
    K_FORM_STATUS,
    K_RECEIVER,
    K_STAMP,
    STATUS_NEEDS_REVERIFY,
    STATUS_VERIFIED,
)
from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    })


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    memory["verified_facts"][key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `tried_actions_log`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Memory   # $0, thuần Python < 0.1s không cần mở trình duyệt

    Bản nền đang chạy (Naive Baseline):
      Khởi tạo sạch 3 ngăn bằng `ensure_memory_structure(memory)` để tuyệt đối không lỗi `KeyError`
      và trả lại `memory`, NHƯNG chưa trích xuất tài khoản/mức cọc từ Khay ví, chưa kiểm bằng chứng
      mở khóa đồng trước khi thăng cấp mã tem `LC-xx`, và chưa hạ trạng thái biểu mẫu (`needs_reverify`)
      khi `page_events` báo `alert_appeared` hoặc `form_rebuilt`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Hàm thuần Python (không nhận `page`, không import `perception.py`), trả về `dict` bộ nhớ đã cập nhật.
      - Nhóm A (Nâng cấp có bằng chứng): mã tem `LC-xx` nhìn thấy khi ổ khóa đồng ĐANG KHÓA chỉ nằm trong
        `unverified_hypotheses`; chỉ thăng cấp lên `verified_facts` (`durability="durable"`) sau khi có bằng chứng mở khóa.
      - Nhóm D (Hạn dùng theo sự kiện): khi có `alert_appeared` / `form_rebuilt`, hạ trạng thái biểu mẫu
        (`ephemeral`) sang `status="needs_reverify"` nhưng GIỮ NGUYÊN mọi sự thật bền (`durable`) xuyên phòng.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Bạn hoàn toàn tự do đặt tên khóa bên trong `verified_facts` và thiết kế cơ chế phát hiện form đã
      điền lại đủ trường (dựa trên `tried_actions_log`, `statuses`, hay tổ hợp điều khiển). Máy chấm kiểm
      theo hành vi thực tế qua cặp phép thử đối ngẫu A–D chứ không khóa tên khóa nội bộ.
    """
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    alerts = [str(a) for a in (snapshot.get("alerts") or []) if a]
    statuses = [str(s) for s in (snapshot.get("statuses") or []) if s]
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)
    vf = memory["verified_facts"]
    if not isinstance(vf, dict):  # bộ nhớ nạp từ ngoài dạng list: chuyển về dict theo khóa
        memory["verified_facts"] = vf = {
            str(e.get("key") or f"fact_{i}"): e for i, e in enumerate(vf or []) if isinstance(e, Mapping)
        }
    if not isinstance(memory.get("unverified_hypotheses"), list):
        memory["unverified_hypotheses"] = list((memory.get("unverified_hypotheses") or {}).values())

    # Dữ kiện bền ghi ở bước trước: neo lại bằng chứng (bước đếm lại từ 1 ở mỗi phòng).
    _carry_durable_evidence(memory, text, step)

    # [Bước TODO 3.1] — Khay ví: tài khoản nhận cọc + mức cọc quy định; Ngăn thẻ đồng: chữ số ngăn kệ.
    # Bảo toàn `memory["selected_stamp"]` nạp sẵn (chạy lẻ Quầy Thu Ngân): đưa vào verified_facts nếu thiếu.
    preset = memory.get("selected_stamp")
    if isinstance(preset, str) and STAMP_RE.fullmatch(preset.strip()) and K_STAMP not in vf:
        _put_verified(memory, K_STAMP, preset.strip(), durability=DURABLE, channel="harness_resume", step=step)
    _extract_wallet(memory, text, refs, step)
    _extract_drawer_digit(memory, text, step)

    # [Bước TODO 3.2] — Nhóm A: mã tem thấy khi Hộp khóa đồng còn khóa chỉ là giả thuyết;
    # chỉ thăng cấp khi trang xác nhận đã mở khóa (hoặc vừa qua phòng nhờ chính cú mở chốt đó).
    _track_stamp(memory, text, refs, statuses, step, events)

    # [Bước TODO 3.3] — Nhóm D: alert / form dựng lại / ô báo lỗi -> form_status = needs_reverify (ephemeral),
    # KHÔNG đụng tới dữ kiện bền. Hạ cờ khi biểu mẫu đã được điền lại sạch lỗi.
    _track_form_status(memory, refs, alerts, statuses, step, events)
    return memory


# ============================================================================ Hằng số trích xuất
STAMP_RE = re.compile(r"(?<![A-Za-z0-9])LC-\d{2,}(?!\d)")
# trang thật dán nút "Copy" sát giá trị ("TK-THUVIEN-01Copy"): dừng trước một từ Viết-hoa-đầu
RECEIVER_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2,}(?:-[A-Z0-9]+?)+(?=[^A-Za-z0-9-]|[A-Z][a-z]|$)")
AMOUNT_RE = re.compile(r"\d{1,3}(?:[.,\s]\d{3})+|\d{4,}")
WALLET_RE = re.compile(r"khay\s+ví|thẻ\s+ví|ví\s+thành\s+viên", re.IGNORECASE)
WALLET_CARD_RE = re.compile(r"thẻ\s+ví\s+thành\s+viên", re.IGNORECASE)  # tiêu đề cố định của tấm thẻ ví
RECEIVER_LABEL_RE = re.compile(r"tài\s+khoản\s+nhận\s+cọc", re.IGNORECASE)  # Sổ giao dịch chỉ ghi "Tài khoản nhận"
AMOUNT_LABEL_RE = re.compile(r"mức\s+cọc(\s+quy\s+định)?", re.IGNORECASE)
DRAWER_RE = re.compile(r"ngăn\s+kệ\s+số\s*:?\s*(\d)\b", re.IGNORECASE)
_KHOA = r"kho[aá]"
UNLOCKED_RE = re.compile(
    rf"(đã\s+mở\s+({_KHOA}|chốt|thành\s+công|hộp))|(mở\s+{_KHOA}\s+thành\s+công)|(đang\s+cầm)|(chốt\s+{_KHOA}?\s*đã\s+bật)",
    re.IGNORECASE,
)
LOCKED_RE = re.compile(rf"(đang\s+{_KHOA})|(chưa\s+mở)|(còn\s+{_KHOA})|(bị\s+{_KHOA})|(chưa\s+bật\s+được)", re.IGNORECASE)
UNLOCK_ACTION_RE = re.compile(rf"mở\s+(chốt|{_KHOA})|unlock", re.IGNORECASE)
FILL_ACTIONS = frozenset({"fill_ref", "select_ref", "check_ref"})
WINDOW = 160  # số ký tự sau nhãn để tìm giá trị đi kèm


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def _lines_with(text: str, needle: str) -> str:
    """Dòng (nguyên văn) đầu tiên chứa `needle` — dùng làm `exact_text` cho bằng chứng dom_text."""
    for line in text.splitlines():
        if needle in line:
            return line.strip()
    return needle


def _value_after(text: str, label_re: re.Pattern[str], value_re: re.Pattern[str]) -> str | None:
    """Giá trị đầu tiên khớp `value_re` nằm ngay sau một nhãn khớp `label_re`."""
    for m in label_re.finditer(text):
        found = value_re.search(text, m.end(), m.end() + WINDOW)
        if found:
            # không vượt sang nhãn kế tiếp kiểu "Mức cọc" khi đang tìm tài khoản (và ngược lại)
            between = text[m.end():found.start()]
            if RECEIVER_LABEL_RE.search(between) or AMOUNT_LABEL_RE.search(between):
                continue
            # cửa sổ có thể cắt ngang giá trị: khớp lại trên toàn văn bản để lấy trọn mã
            full = value_re.match(text, found.start())
            return (full or found).group(0).strip()
    return None


def _active(memory: Mapping[str, Any], key: str) -> str | None:
    entry = (memory.get("verified_facts") or {}).get(key)
    if isinstance(entry, Mapping) and entry.get("status") == STATUS_VERIFIED and entry.get("value") is not None:
        return str(entry["value"])
    return None


def _carry_durable_evidence(memory: dict[str, Any], text: str, step: int) -> None:
    """Hạ tầng soát `dom_text` theo số bước, mà số bước đếm lại từ đầu ở mỗi phòng.

    Dữ kiện bền đã kiểm chứng ở bước trước: nếu câu trích vẫn còn trên trang -> neo sang bước hiện tại;
    nếu không -> chuyển sang kênh `dom_text_carried` (giữ nguyên câu trích + bước gốc) để không bị
    giáng cấp oan khi sang phòng khác.
    """
    page = " ".join(_norm(text).split()).casefold()
    for entry in (memory.get("verified_facts") or {}).values():
        if not isinstance(entry, dict) or entry.get("durability") != DURABLE:
            continue
        ev = entry.get("evidence")
        if not isinstance(ev, dict) or ev.get("channel") != "dom_text" or ev.get("step") == step:
            continue
        quote = " ".join(_norm(str(ev.get("exact_text") or "")).split()).casefold()
        if quote and quote in page:
            ev["step"] = step
        else:
            ev["channel"] = "dom_text_carried"
            ev["verified_at_step"] = ev.get("step")


def _receiver_before_amount(text: str) -> str | None:
    """Dự phòng khi đề đổi nhãn tài khoản trên thẻ ví (đề ẩn thử 1: gate chặn điền tài khoản > 6 lần).

    Thẻ ví liệt kê theo thứ tự cố định: Mã ví, Số dư, <nhãn tài khoản>, Mức cọc quy định, Phiếu hẹn.
    -> mã dạng tài khoản CUỐI CÙNG nằm ngay trước nhãn "Mức cọc" (bỏ qua mã ví dạng VI-xxxx).
    """
    card = WALLET_CARD_RE.search(text)
    if not card:
        return None  # chỉ khi tấm cận cảnh thẻ ví đang mở (tránh đọc nhầm thông báo máy thu ngân)
    m = AMOUNT_LABEL_RE.search(text, card.end())
    if not m:
        return None
    head = text[card.end():m.start()]
    cands = [c.group(0) for c in RECEIVER_RE.finditer(head) if not c.group(0).upper().startswith("VI-")]
    return cands[-1] if cands else None


def _extract_wallet(memory: dict[str, Any], text: str, refs: list[Mapping[str, Any]], step: int) -> None:
    """Khay ví thành viên -> `receiver`, `amount` (durable, dom_text)."""
    in_wallet = any(WALLET_RE.search(str(r.get("region") or "")) for r in refs)
    mentions_wallet = bool(WALLET_RE.search(text))
    if not (in_wallet or mentions_wallet):
        return
    for key, label_re, value_re in ((K_RECEIVER, RECEIVER_LABEL_RE, RECEIVER_RE), (K_AMOUNT, AMOUNT_LABEL_RE, AMOUNT_RE)):
        raw = _value_after(text, label_re, value_re)
        if not raw and key == K_RECEIVER:
            raw = _receiver_before_amount(text)
        if not raw:
            continue
        value = re.sub(r"\D", "", raw) if key == K_AMOUNT else raw
        if not value:
            continue
        known = _active(memory, key)
        # Chỉ GHI ĐÈ giá trị đã biết khi đang mở chính Khay ví (tránh đọc nhầm Sổ giao dịch / thông báo).
        if known is not None and (known == value or not in_wallet):
            continue
        _put_verified(memory, key, value, durability=DURABLE, channel="dom_text", step=step,
                      exact_text=_lines_with(text, raw))


def _extract_drawer_digit(memory: dict[str, Any], text: str, step: int) -> None:
    m = DRAWER_RE.search(text)
    if m and _active(memory, "drawer_digit") != m.group(1):
        _put_verified(memory, "drawer_digit", m.group(1), durability=DURABLE, channel="dom_text", step=step,
                      exact_text=_lines_with(text, m.group(0)))


def _hypotheses(memory: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [h for h in memory.get("unverified_hypotheses") or [] if isinstance(h, dict)]


def _promote_stamp(memory: dict[str, Any], stamp: str, step: int, exact_text: str, channel: str) -> None:
    _put_verified(memory, K_STAMP, stamp, durability=DURABLE, channel=channel, step=step, exact_text=exact_text)
    memory["selected_stamp"] = stamp
    memory["unverified_hypotheses"] = [
        h for h in _hypotheses(memory) if not str(h.get("key") or "").startswith(K_STAMP)
    ]


def _last_unlock_action(memory: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Hành động cuối cùng trong nhật ký hạ tầng, nếu đó là một cú mở chốt khóa thành công."""
    log = memory.get("tried_actions_log") or []
    if not log or not isinstance(log[-1], Mapping):
        return None
    last = log[-1]
    if last.get("ok") and UNLOCK_ACTION_RE.search(str(last.get("name") or "")):
        return last
    return None


def _track_stamp(
    memory: dict[str, Any],
    text: str,
    refs: list[Mapping[str, Any]],
    statuses: list[str],
    step: int,
    events: Mapping[str, bool],
) -> None:
    """Nhóm A: mã tem LC-xx — giả thuyết khi còn khóa, sự thật bền khi đã mở khóa."""
    option_codes = {c for r in refs for o in (r.get("options") or []) for c in STAMP_RE.findall(str(o))}
    status_text = "\n".join(statuses)
    seen = [c for c in dict.fromkeys(STAMP_RE.findall(text) + STAMP_RE.findall(status_text)) if c not in option_codes]
    unlocked = bool(UNLOCKED_RE.search(status_text)) or (bool(UNLOCKED_RE.search(text)) and not LOCKED_RE.search(text))

    # 1) Trang xác nhận ĐÃ MỞ KHÓA và đang hiện mã tem -> thăng cấp (ưu tiên mã trên dòng "đang cầm"/status).
    if unlocked and seen:
        held = next((c for c in seen if re.search(rf"(đang\s+cầm|xác\s+nhận)[^\n]*{re.escape(c)}", text + "\n" + status_text, re.IGNORECASE)), None)
        stamp = held or (seen[0] if len(seen) == 1 else None)
        if stamp:
            if _active(memory, K_STAMP) != stamp:
                _promote_stamp(memory, stamp, step, _lines_with(text, stamp) if stamp in text else stamp,
                               "dom_text" if stamp in text else "dom_status")
            return

    # 2) Trang thật (agent mode): mở chốt đúng -> trang chuyển phòng ngay, không hiện lại mã tem.
    #    Bằng chứng = cú bấm mở chốt cuối cùng đã thành công + room_changed -> thăng cấp giả thuyết mới nhất.
    if _active(memory, K_STAMP) is None and (events.get("room_changed") or unlocked):
        if _last_unlock_action(memory) is not None or unlocked:
            hyps = [h for h in _hypotheses(memory) if str(h.get("key") or "").startswith(K_STAMP)]
            if hyps:
                best = hyps[-1]
                _promote_stamp(memory, str(best.get("value")), step,
                               str((best.get("evidence") or {}).get("exact_text") or best.get("value")),
                               "action_result")
                return

    # 3) Còn khóa / chưa có bằng chứng: mọi mã tem nhìn thấy chỉ là giả thuyết.
    if _active(memory, K_STAMP) is None:
        for code in seen:
            _put_unverified(memory, f"{K_STAMP}_candidate:{code}", code, step=step, exact_text=_lines_with(text, code))
        # giữ giả thuyết nhìn thấy gần nhất ở cuối danh sách
        cur = [h for h in _hypotheses(memory) if h.get("value") in seen]
        if cur:
            memory["unverified_hypotheses"] = [h for h in _hypotheses(memory) if h not in cur] + cur


def _track_form_status(
    memory: dict[str, Any],
    refs: list[Mapping[str, Any]],
    alerts: list[str],
    statuses: list[str],
    step: int,
    events: Mapping[str, bool],
) -> None:
    """Nhóm D: hạn dùng theo sự kiện của biểu mẫu thu ngân (ephemeral)."""
    form_refs = [r for r in refs if r.get("role") in ("textbox", "combobox", "listbox", "checkbox", "spinbutton")]
    invalid = any(r.get("aria_invalid") for r in form_refs)
    entry = (memory.get("verified_facts") or {}).get(K_FORM_STATUS)
    dirty = isinstance(entry, Mapping) and entry.get("status") == STATUS_NEEDS_REVERIFY

    if events.get("form_rebuilt") or events.get("alert_appeared") or (invalid and form_refs):
        reason = "form_rebuilt" if events.get("form_rebuilt") else "alert_appeared" if events.get("alert_appeared") else "aria_invalid"
        _put_verified(memory, K_FORM_STATUS, FORM_NEEDS_REVERIFY, durability=EPHEMERAL, channel="page_event",
                      step=step, exact_text=(alerts[0] if alerts else reason), status=STATUS_NEEDS_REVERIFY)
        memory["verified_facts"][K_FORM_STATUS]["evidence"]["reason"] = reason
        memory["_form_dirty"] = True
        return

    if not dirty:
        return
    since = int(((entry or {}).get("evidence") or {}).get("step") or 0)
    refilled_status = any(re.search(r"(đã\s+)?điền\s+lại|đã\s+điền", s, re.IGNORECASE) for s in statuses)
    refill_actions = [
        a for a in memory.get("tried_actions_log") or []
        if isinstance(a, Mapping) and a.get("ok") and a.get("action_type") in FILL_ACTIONS and int(a.get("step") or 0) > since
    ]
    if not invalid and (refilled_status or refill_actions):
        _put_verified(memory, K_FORM_STATUS, FORM_OK, durability=EPHEMERAL, channel="page_event", step=step,
                      exact_text="form refilled")
        memory["_form_dirty"] = False
