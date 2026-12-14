"""Mô-đun [1] — Kịch bản Playwright thuần $0 cho Tiền Sảnh & cờ chuyển quyền sang Agent (`harness/pipelines/script_pipeline.py`)."""
from __future__ import annotations

from typing import Any, Mapping


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Thử chạy kịch bản Playwright cố định ($0, < 1s) ở Tiền Sảnh; nhường cho Agent khi cấu trúc DOM biến đổi.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Pipeline   # $0, không gọi LLM

    Bản nền đang chạy (Naive Baseline):
      Mở nút "Trạm kiểm thẻ thành viên" (nếu đang hiện) rồi điền 3 ô cơ bản (`#member-id`,
      `#member-password`, `#booking-ref`) và bấm `#btn-checkin-submit` để qua ngay Phòng 0 trên
      `public_case_1` từ phút đầu. Nếu thiếu bất kỳ selector nào (ví dụ giao diện v2 trên
      `public_case_2` / đề ẩn), trả `{"ok": False, "passed": False, "fallback_to_agent": True}`
      để `harness/runtime/runner.py` chuyển mượt sang vòng lặp Agent.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Trên UI tĩnh có đủ 4 selector duy nhất: hoàn tất Phòng 0 trong < 1s với $0 LLM (`ok=True`, `passed=True`).
      - Trên UI biến đổi (đổi id ngẫu nhiên / đổi thứ tự ô): không crash, không bấm nhầm, trả ngay
        `fallback_to_agent=True` để Agent đọc nhãn `<label>` thật và dùng `{{VAULT_PASSWORD}}`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Nên mở rộng script Playwright dò nhãn ngữ nghĩa (`get_by_label`) để giải cả UI biến đổi với $0,
      hay giữ script thật gọn rồi chuyển nhanh `fallback_to_agent=True`? Ghi rõ đánh đổi vào `harness/REPORT.md`.
    """
    kiosk_btn = page.get_by_role("button", name="Trạm kiểm thẻ thành viên", exact=True)
    try:
        if kiosk_btn.count() == 1 and kiosk_btn.is_visible():
            kiosk_btn.click(timeout=2000)
    except Exception as exc:
        return _fallback("NOT_FOUND", f"không mở được Trạm kiểm thẻ ({type(exc).__name__})")

    required_selectors = ("#member-id", "#member-password", "#booking-ref", "#btn-checkin-submit")

    # [Bước TODO 1.1]: mỗi selector phải khớp ĐÚNG 1 phần tử, đang hiển thị và thao tác được.
    # Đội chọn giữ script gọn: UI biến đổi (Đề 2 / đề ẩn) -> nhường ngay cho Agent đọc nhãn <label> thật
    # (dò `get_by_label` dễ điền nhầm ô khi nhãn bị đảo/trùng, mà Agent qua phòng này chỉ tốn vài bước model rẻ).
    problems: list[str] = []
    for sel in required_selectors:
        try:
            loc = page.locator(sel)
            n = loc.count()
            if n != 1:
                problems.append(f"{sel}: {n} phần tử")
                continue
            try:
                loc.wait_for(state="visible", timeout=1500)  # form có thể đang trượt vào sau khi bấm Trạm
            except Exception:
                pass
            if not loc.is_visible():
                problems.append(f"{sel}: đang ẩn")
            elif not loc.is_enabled():
                problems.append(f"{sel}: bị vô hiệu")
        except Exception as exc:  # selector lỗi / trang đổi cấu trúc: không crash
            problems.append(f"{sel}: {type(exc).__name__}")
    if problems:
        return _fallback("NOT_FOUND", "selector cứng không dùng được (" + "; ".join(problems) + ")")

    try:
        page.fill("#member-id", str(credentials["member_id"]))
        page.fill("#member-password", str(credentials["password"]))
        page.fill("#booking-ref", str(credentials["booking_code"]))
        page.click("#btn-checkin-submit", timeout=3000)
    except Exception as exc:
        return _fallback("SCRIPT_ERROR", f"lỗi khi thao tác biểu mẫu ({type(exc).__name__})")
    return {
        "ok": True,
        "passed": True,
        "error_code": "OK",
        "fallback_to_agent": True,
        "detail": "Đã gửi biểu mẫu Tiền Sảnh bằng script $0 (4 selector duy nhất, đang hiển thị).",
    }


def _fallback(code: str, why: str) -> dict[str, Any]:
    """Kết quả nhường quyền cho vòng lặp Agent (không bấm gì thêm)."""
    return {
        "ok": False,
        "passed": False,
        "error_code": code,
        "fallback_to_agent": True,
        "detail": f"Script Tiền Sảnh dừng: {why} → chuyển sang vòng lặp Agent.",
    }
