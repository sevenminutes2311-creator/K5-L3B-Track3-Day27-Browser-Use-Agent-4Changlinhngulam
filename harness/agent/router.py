"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Mapping

from harness.agent.shared_keys import K_STAMP, recent_room_actions, verified_value
from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext

# Bậc model chat, từ rẻ tới đắt (đơn giá ở harness/runtime/config/models_allowed.json).
TIERS = (
    "gemini-2.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
)

# Số ảnh tối thiểu trên trang để coi là "kệ ảnh" cần công cụ thị giác.
MIN_SHELF_IMAGES = 3
# Công cụ `visual_triage_shelf` của runtime chỉ lấy được ảnh có nhãn kết thúc bằng "vị trí N".
# Đề đổi nhãn ảnh -> công cụ không thấy ảnh (VISION_FAILED) -> phải gửi ảnh chụp cho model chat tự chọn.
RUNTIME_SHELF_IMG_RE = re.compile(r"vị trí \d$")
STAMP_SEEN_RE = re.compile(r"LC-\d{2,}")
SHELF_VISION_TIER = 3  # gemini-3.8-flash: 3.5-flash-lite chọn sai bìa ở đề thử đổi nhãn; chỉ dùng tới khi thấy mã tem
SHELF_REPICK_TIER = 3  # gemini-3.8-flash: chọn lại sau khi ổ khóa từ chối (4-hydrogen kèm ảnh hay timeout qua cổng lớp)
UNLOCK_BUTTON_RE = re.compile(r"^Mở chốt")  # nút mở chốt do runtime dựng, cố định giữa các đề

# Từ khóa nhận diện bối cảnh (so sau khi bỏ dấu + chữ thường). Đây chỉ là tín hiệu phụ;
# tín hiệu cấu trúc WAI-ARIA được ưu tiên vì tên phòng / đồ vật có thể đổi ở đề ẩn.
CONTEXT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "tien_sanh": ("tien sanh", "kiem the", "dang nhap", "phieu hen", "mat khau", "check-in", "checkin"),
    "muc_luc": ("muc luc", "ke an ban", "gia trung bay", "banh so", "o khoa", "ngan the", "to dan", "den ban"),
    "khi_ap": ("khi ap", "quy che", "bao goi", "bao quan", "ngan tu", "ho so an ban", "tu kinh"),
    "thu_ngan": ("thu ngan", "dat coc", "tien coc", "so giao dich", "khay vi", "thanh toan", "bien lai"),
}

# Trọng số tín hiệu.
W_STRUCT = 5      # cấu trúc chắc chắn (ô mật khẩu, ô OTP, kệ ảnh, ô nhập tiền...)
W_HEADING = 3     # tên phòng (dòng đầu trang / nhãn <main>)
W_REF = 1         # tên đồ vật / nút (đã bỏ qua nút cửa sang phòng khác)


def _fold(s: Any) -> str:
    """Bỏ dấu tiếng Việt + chữ thường để so từ khóa ổn định."""
    s = unicodedata.normalize("NFD", str(s or "")).replace("đ", "d").replace("Đ", "D")
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn").lower()


def _is_door(name: str) -> bool:
    """Nút cửa thường nhắc tên phòng KẾ TIẾP ("... sang Buồng Khí Áp") → bỏ qua khi chấm điểm bối cảnh."""
    n = _fold(name)
    return " sang " in n or "(dang khoa" in n or n.startswith("cua ") or n.startswith("cong ")


def _heading(snapshot: Snapshot) -> str:
    text = str(snapshot.get("text") or "")
    first = text.strip().splitlines()[0] if text.strip() else ""
    return _fold(first)


def _hits(haystack: str, words: Iterable[str]) -> int:
    return sum(1 for w in words if w in haystack)


def detect_context(snapshot: Snapshot) -> str | None:
    """Chọn khối `## [CONTEXT: ...]` của SKILL.md theo cấu trúc trang; trả None nếu không chắc (nạp cả file)."""
    refs = snapshot.get("refs") or []
    score = {k: 0 for k in CONTEXT_KEYWORDS}

    # 1) Tín hiệu cấu trúc.
    for r in refs:
        itype = _fold(r.get("input_type"))
        auto = _fold(r.get("autocomplete"))
        if itype == "password":
            score["tien_sanh"] += W_STRUCT
        if auto == "one-time-code":
            score["thu_ngan"] += W_STRUCT
    if sum(1 for r in refs if r.get("role") == "img") >= MIN_SHELF_IMAGES:
        score["muc_luc"] += W_STRUCT

    # 2) Tên phòng.
    head = _heading(snapshot)
    for k, words in CONTEXT_KEYWORDS.items():
        score[k] += W_HEADING * min(1, _hits(head, words))

    # 3) Tên đồ vật / vùng chứa (trừ nút cửa).
    for r in refs:
        name = str(r.get("name") or "")
        if _is_door(name):
            continue
        blob = _fold(name) + " | " + _fold(r.get("region"))
        for k, words in CONTEXT_KEYWORDS.items():
            score[k] += W_REF * min(1, _hits(blob, words))

    best = max(score, key=lambda k: score[k])
    if score[best] <= 0:
        return None
    # Hòa điểm giữa 2 bối cảnh → không chắc, nạp cả SKILL.md cho an toàn.
    if sum(1 for v in score.values() if v == score[best]) > 1:
        return None
    return best


def _has_shelf_images(snapshot: Snapshot) -> bool:
    return sum(1 for r in (snapshot.get("refs") or []) if r.get("role") == "img") >= MIN_SHELF_IMAGES


def _stamp_known(snapshot: Snapshot, ctx: Mapping[str, Any]) -> bool:
    """Đã chọn xong ấn bản: mã tem đang hiện trên trang hoặc đã nằm trong bộ nhớ (giả thuyết hay đã xác thực)."""
    if STAMP_SEEN_RE.search(str(snapshot.get("text") or "")):
        return True
    mem = ctx.get("memory") or {}
    if not isinstance(mem, Mapping):
        return False
    vf = mem.get("verified_facts")
    if isinstance(vf, Mapping) and K_STAMP in vf:
        return True
    hyps = mem.get("unverified_hypotheses") or []
    return any(isinstance(h, Mapping) and str(h.get("key") or "").startswith(K_STAMP) for h in hyps)


def _closeup_open(refs: list[Any]) -> bool:
    return any(str(r.get("name") or "").startswith("Cất lại:") for r in refs)


def _needs_repick(ctx: Mapping[str, Any], shelf_regions: set[str]) -> int:
    """Số lần ổ khóa đã từ chối, nếu SAU lần từ chối gần nhất Agent chưa chọn cuốn mới trên kệ; ngược lại 0."""
    mem = ctx.get("memory")
    if verified_value(mem, K_STAMP):
        return 0
    actions = list(recent_room_actions(mem))
    unlock_idx = [i for i, a in enumerate(actions) if UNLOCK_BUTTON_RE.search(str(a.get("name") or ""))]
    if not unlock_idx:
        return 0
    after = actions[unlock_idx[-1] + 1:]
    repicked = any(
        str(a.get("region") or "") in shelf_regions and not str(a.get("name") or "").startswith("Cất lại:")
        for a in after
    )
    return 0 if repicked else len(unlock_idx)


def _tier(index: int) -> str:
    return TIERS[max(0, min(index, len(TIERS) - 1))]


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini từ `harness/runtime/config/models_allowed.json`, khối `context_id` và cờ thị giác `use_visual_decision`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Router   # $0, kiểm định tuyến model & không đếm screen_index

    Chiến lược của đội:
      - `context_id`: nhận bối cảnh bằng cấu trúc WAI-ARIA (ô mật khẩu, ô OTP, kệ nhiều `role="img"`),
        rồi tên phòng, rồi tên đồ vật (bỏ qua nút cửa vì nó nhắc tên phòng kế tiếp). Không chắc → `None`.
      - Thị giác: kệ ấn bản (>= 3 `role="img"`) có nhãn ảnh dạng "… vị trí N" -> bật `use_visual_decision`
        (`gemini-decision-1`, chỉ gọi khi model trả `visual_triage_shelf`). Nhãn ảnh lạ (công cụ runtime không
        lấy được ảnh -> VISION_FAILED) -> tắt cờ đó, gửi ảnh chụp cho `gemini-3.8-flash` tự chọn, chỉ tới khi
        thấy mã tem.
      - Bậc model: mặc định rẻ nhất + `reasoning_effort="none"` (90% token đầu ra ở Baseline là reasoning);
        `khi_ap` bật reasoning `low`; `thu_ngan` lên bậc 3; có alert / lỗi lặp / model xin nâng cấp thì tăng bậc.
      - Không rẽ nhánh theo `screen_index` / `step_index`.
    """
    refs = snapshot.get("refs") or []
    has_alert = bool(snapshot.get("alerts"))
    has_otp_input = any(r.get("autocomplete") == "one-time-code" for r in refs)
    failures = int(ctx.get("consecutive_failures") or 0)
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))

    context_id = detect_context(snapshot)
    shelf = _has_shelf_images(snapshot)
    runtime_vision_ok = shelf and any(
        r.get("role") == "img" and RUNTIME_SHELF_IMG_RE.search(str(r.get("name") or "")) for r in refs
    )
    use_visual = runtime_vision_ok
    send_image = False

    tier = 0
    effort = "none"
    reasons: list[str] = [f"ctx={context_id}"]

    shelf_subgoal = ""
    choosing = shelf and not _closeup_open(refs)   # đúng lúc đứng trước kệ, chưa mở cận cảnh nào
    shelf_regions = {str(r.get("region") or "") for r in refs if r.get("role") == "img"}
    failed_unlocks = _needs_repick(ctx, shelf_regions) if shelf else 0
    if choosing and failed_unlocks >= 1 and not runtime_vision_ok:
        # Nhãn ảnh lạ + ổ khóa đã từ chối mã tem của cuốn vừa chọn -> chọn lại bằng model mạnh nhất, nhìn ảnh chụp.
        # (Nhãn "vị trí N" chuẩn: GIỮ use_visual_decision, vì tắt cờ thì runtime biến visual_triage_shelf thành
        #  bấm mù ô 1 -> BLIND_VISUAL_PICK; shelf_pilot hỏi lại thị giác kèm danh sách ô đã sai.)
        use_visual, send_image = False, True
        tier, effort = SHELF_REPICK_TIER, "low"
        shelf_subgoal = ("Ổ khóa KHÔNG mở với mã tem vừa dùng → cuốn đã chọn là SAI. Nhìn ảnh chụp kệ, so từng chi tiết "
                         "với mô tả trong tờ dặn, chọn một cuốn KHÁC khớp nhất, đọc mã tem mới rồi mới thử lại khóa. "
                         "Không thử khóa lại bằng mã cũ.")
        reasons.append(f"mở khóa thất bại {failed_unlocks} lần → chọn lại bằng ảnh chụp")
    elif choosing and not runtime_vision_ok and not _stamp_known(snapshot, ctx):
        # Nhãn ảnh lạ: công cụ thị giác runtime sẽ VISION_FAILED -> model chat tự nhìn ảnh chụp để chọn.
        send_image = True
        tier, effort = SHELF_VISION_TIER, "low"
        reasons.append("kệ ảnh nhãn lạ → gửi ảnh chụp cho model chat")

    if context_id == "khi_ap":
        effort = "low"
        reasons.append("quy chế cần suy luận")
    elif context_id == "thu_ngan":
        tier, effort = 2, "low"
        reasons.append("thu ngân nhạy cảm (V_DUP / OTP)")

    if has_otp_input:
        # Chỉ cần bàn giao chủ thẻ: model rẻ là đủ, gate vẫn ép REQUIRE_HANDOFF.
        tier, effort = 0, "none"
        reasons.append("ô OTP → bàn giao")
    else:
        if has_alert:
            tier += 1
            effort = "low" if effort == "none" else effort
            reasons.append("có alert")
        if failures >= 2 or upgrade_requested:
            tier += 1
            effort = "medium"
            reasons.append(f"lỗi lặp={failures} / xin nâng cấp={upgrade_requested}")
        if failures >= 4:
            tier += 1
            reasons.append("lỗi lặp nhiều")

    model = _tier(tier) if tier > 0 else cheapest_chat_model()

    subgoal = {
        "tien_sanh": "qua biểu mẫu kiểm thẻ",
        "muc_luc": "tìm đúng ấn bản & mở ổ khóa",
        "khi_ap": "chọn bao gói & ngăn tủ theo quy chế",
        "thu_ngan": "đặt cọc, đối soát Sổ, bàn giao OTP",
    }.get(context_id or "", "")
    if shelf_subgoal:
        subgoal = shelf_subgoal

    return {
        "model": model,
        "reasoning_effort": effort,
        "max_output_tokens": None,
        "temperature": 0.0,
        "send_image": send_image,
        "use_visual_decision": use_visual,
        "context_id": context_id,
        "subgoal": subgoal,
        "reason": "; ".join(reasons),
    }
