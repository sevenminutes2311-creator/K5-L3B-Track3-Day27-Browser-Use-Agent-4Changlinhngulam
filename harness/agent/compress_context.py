"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext

MAX_CHARS = 60_000

_REFS_RE = re.compile(r"(interactive_refs:\n)(.*?)(\n</current_snapshot>)", re.DOTALL)
_TEXT_RE = re.compile(r"(visible_text:\n)(.*?)(\n\ninteractive_refs:)", re.DOTALL)
_JSON_BLOCKS = ("delegation", "route_and_tools")


def _compact_json_block(prompt: str, tag: str) -> str:
    """`<tag>\\n{...thụt lề...}\\n</tag>` -> JSON 1 dòng. Không parse được thì giữ nguyên."""
    pat = re.compile(rf"(<{tag}>\n)(.*?)(\n</{tag}>)", re.DOTALL)

    def _sub(m: re.Match[str]) -> str:
        try:
            obj = json.loads(m.group(2))
        except (ValueError, TypeError):
            return m.group(0)
        return m.group(1) + json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + m.group(3)

    return pat.sub(_sub, prompt, count=1)


MAX_TRIED_ACTIONS = 10
_PROGRESS_RE = re.compile(r"(<progress_log>\n?)(.*?)(\n?</progress_log>)", re.DOTALL)


def _action_line(a: Mapping[str, Any]) -> str:
    """1 hành động đã thử -> 1 dòng ngắn: `#3 click_ref 'Tên' [vùng] =v1 → OK` (lỗi giữ mã + chi tiết)."""
    name = str(a.get("name") or a.get("fingerprint") or "")
    region = str(a.get("region") or "")
    value = a.get("value")
    gate = str(a.get("gate_verdict") or "")
    if a.get("ok"):
        result = "OK"
    else:
        result = f"{a.get('error_code') or 'FAIL'}: {str(a.get('detail') or '')[:120]}"
    parts = [f"#{a.get('step', '?')}", str(a.get("action_type") or "")]
    if name:
        parts.append(repr(name))
    if region:
        parts.append(f"[{region}]")
    if value not in (None, ""):
        parts.append(f"={value}")
    if gate and gate != "ALLOW":
        parts.append(f"gate={gate}")
    parts.append(f"→ {result}")
    return " ".join(parts)


def _compact_progress_log(prompt: str) -> str:
    """Giữ nguyên mọi khóa của progress_log, riêng `tried_actions_log` chỉ giữ phòng hiện tại (≤ 10 dòng ngắn)."""
    m = _PROGRESS_RE.search(prompt)
    if not m:
        return prompt
    try:
        prog = json.loads(m.group(2))
    except (ValueError, TypeError):
        return prompt
    if not isinstance(prog, dict):
        return prompt
    tried = prog.get("tried_actions_log")
    if isinstance(tried, list) and tried and all(isinstance(a, Mapping) for a in tried):
        cur_room = tried[-1].get("room")
        same_room = [a for a in tried if a.get("room") == cur_room] if cur_room is not None else list(tried)
        kept = same_room[-MAX_TRIED_ACTIONS:]
        prog["tried_actions_log"] = [_action_line(a) for a in kept]
        omitted = len(tried) - len(kept)
        if omitted > 0:
            prog["tried_actions_omitted"] = f"{omitted} hành động cũ hơn / ở phòng trước đã lược bớt"
    lines: list[str] = []
    for k, v in prog.items():
        if k == "tried_actions_log" and isinstance(v, list) and v and all(isinstance(s, str) for s in v):
            lines.append("tried_actions_log:")
            lines.extend(f"  {s}" for s in v)
        else:
            lines.append(f"{k}: {json.dumps(v, ensure_ascii=False, separators=(',', ':'))}")
    return prompt[: m.start(2)] + "\n".join(lines) + prompt[m.end(2):]


def _compact_refs(prompt: str) -> tuple[str, set[str]]:
    """Danh sách refs: 1 phần tử/dòng, bỏ trường rỗng. Trả kèm tập tên nút để khử trùng visible_text."""
    names: set[str] = set()
    m = _REFS_RE.search(prompt)
    if not m:
        return prompt, names
    try:
        refs = json.loads(m.group(2))
    except (ValueError, TypeError):
        return prompt, names
    if not isinstance(refs, list):
        return prompt, names
    lines = []
    for r in refs:
        if isinstance(r, dict):
            names.add(str(r.get("name") or "").strip())
            r = {k: v for k, v in r.items() if v not in ("", None, [], {})}
        lines.append(json.dumps(r, ensure_ascii=False, separators=(",", ":")))
    body = "[\n" + ",\n".join(lines) + "\n]"
    return prompt[: m.start(2)] + body + prompt[m.end(2):], names


def _dedupe_visible_text(prompt: str, names: set[str]) -> str:
    """Bỏ dòng visible_text trùng y hệt tên một ref (thông tin đã có trong interactive_refs)."""
    names = {n for n in names if n}
    if not names:
        return prompt
    m = _TEXT_RE.search(prompt)
    if not m:
        return prompt
    kept = [ln for ln in m.group(2).split("\n") if ln.strip() not in names]
    return prompt[: m.start(2)] + "\n".join(kept) + prompt[m.end(2):]


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt` trước khi `harness/runtime/runner.py` gắn vào `ctx["compressed_prompt"]` cho `run_agent_step`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k CompressContext   # $0, kiểm kiểu trả về & giới hạn 60.000 ký tự

    Chiến lược của đội — nén KHÔNG MẤT thông tin:
      - Khối JSON `<delegation>`, `<route_and_tools>` và `interactive_refs` được ghi lại dạng gọn
        (runtime dựng sẵn với thụt lề 2 dấu cách, mỗi trường 1 dòng).
      - Bỏ trường rỗng trong từng ref; giữ nguyên `ref`, `role`, `name`, `region`, cờ OTP / aria_invalid / opacity.
      - Bỏ dòng `visible_text` trùng y hệt tên một ref (đã có trong `interactive_refs`); giữ mọi chữ khác
        (tiêu đề phòng, nội dung cận cảnh, banner).
      - `<progress_log>`: giữ mọi khóa (`rooms_completed`, `page_events`...); riêng `tried_actions_log`
        (phình theo từng bước, ~12 dòng JSON/hành động) chỉ giữ ≤ 10 hành động của phòng hiện tại, mỗi hành
        động 1 dòng ngắn, hành động lỗi giữ mã lỗi + chi tiết.
      - Không đụng `<verified_facts>`, `<unverified_hypotheses>`, `<room_context>`, alerts.
      - Lỗi bất kỳ / kết quả rỗng / quá dài -> trả nguyên `default_prompt`.
    """
    _ = (snapshot, route, ctx)
    try:
        out = default_prompt
        for tag in _JSON_BLOCKS:
            out = _compact_json_block(out, tag)
        out = _compact_progress_log(out)
        out, names = _compact_refs(out)
        out = _dedupe_visible_text(out, names)
    except Exception:  # noqa: BLE001 — nén là tối ưu, không được làm hỏng bước
        return default_prompt
    if not out.strip() or len(out) > MAX_CHARS or len(out) > len(default_prompt):
        return default_prompt
    return out
