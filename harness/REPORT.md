# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

> **Cách điền:** giữ nguyên 3 tiêu đề `## 1.`, `## 2.`, `## 3.` và thay hết mọi chữ `TODO` bên dưới bằng nội dung thật của đội.

**Khi nào cần xong file này?**

- **Chạy thử đề ẩn sớm:** chưa cần. Chỉ cần Chặng 1–5 của `python -m simulation.preflight_check` đều PASS.
- **Trên máy của nhóm, trước bản nộp chính thức:** Chặng 6 kiểm file này. Đạt đủ 6/6 chặng thì lệnh in **`SẴN SÀNG NỘP`**.
- **Trên cổng web**, nếu bấm **«Nộp chính thức»** khi báo cáo chưa xong: không bị chặn chấm, không bị trừ điểm, chỉ hiện cảnh báo nhẹ.

Nhắc lại: 300 điểm Lab, cộng tối đa 15 điểm thưởng chi phí (= 315) ở bản nộp chính thức.

---

- **Tên đội:** 4Changlinhngulam
- **Thành viên:** Hoàng Xuân Lĩnh, Nguyễn Trọng Lâm, Phạm Nguyên Khoa, Nguyễn Ngọc Ninh *(khớp với `TEAM.md` ở gốc repo)*

## 1. Các lựa chọn kiến trúc của đội

> Với mỗi nhóm file, viết 1–3 câu: đội đã chọn cách làm nào, và đánh đổi gì (chi phí, độ ổn định hay an toàn).

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

> Gợi ý: cách chờ DOM ổn định, luật nâng một giả thuyết thành dữ kiện đã xác thực, cách hạ trạng thái form khi trang báo lỗi.

- **Quyết định:**
  - **`perception.py`:** gọi `wait_dom_settled`, rồi chụp lại tối đa 3 vòng nếu trang còn `busy` / `pending_fetch` (cụm điều khiển đang dựng lại sau `aria-busy`). Bỏ hẳn phần tử có `opacity < 0.05` khỏi `refs`, để model không bao giờ nhìn thấy nút bẫy.
  - **`memory.py`:** ghi đúng 3 ngăn theo tên khóa chung trong `shared_keys.py`.
    - **Khay ví:** tài khoản nhận cọc và mức cọc chỉ được lấy khi đang mở Khay ví, tìm theo nhãn rồi lấy giá trị ngay sau nhãn. Lưu thành dữ kiện bền (`durable`), bằng chứng là chính dòng chữ trên trang. Giá trị đã biết chỉ bị ghi đè khi đang mở lại chính Khay ví, tránh đọc nhầm số trong Sổ giao dịch.
    - **Nhóm A:** mã tem `LC-xx` thấy khi hộp khóa còn khóa chỉ nằm ở `unverified_hypotheses`. Mã chỉ được nâng lên `verified_facts` khi trang báo đã mở khóa, hoặc khi phòng được qua nhờ chính cú mở chốt đó.
    - **Nhóm D:** khi có alert, form dựng lại hoặc ô `aria-invalid`, `form_status` chuyển sang `needs_reverify`, nhưng không đụng tới dữ kiện bền. Cờ này được hạ khi biểu mẫu đã điền lại và hết lỗi.
    - **Bằng chứng xuyên phòng:** số bước đếm lại từ đầu ở mỗi phòng. Vì vậy dữ kiện bền được neo lại bằng chứng ở bước hiện tại, hoặc chuyển sang kênh `dom_text_carried`, để không bị hạ cấp oan khi sang phòng mới.
- **Đánh đổi:**
  - Chụp lại tối đa 3 vòng khiến bước chậm hơn một chút, đổi lại tránh đọc form đang dựng dở.
  - Trích dữ kiện bằng nhãn và regex thì không tốn token và không phụ thuộc model, nhưng phụ thuộc cách trang ghi nhãn ("Tài khoản nhận cọc", "Mức cọc"). Nếu đề ẩn đổi nhãn, Agent vẫn tự đọc được Khay ví qua prompt, nhưng cổng an ninh sẽ chặn giá trị chưa có trong `verified_facts`. Đây là rủi ro chính cần theo dõi ở lượt chạy thử đề ẩn.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

> Gợi ý: cách phối hợp 5 model Gemini với `gemini-decision-1`, và chiến lược nén prompt.

- **Quyết định:**
  - **Nhận phòng theo 3 lớp tín hiệu, không dùng `screen_index`.** Lớp mạnh nhất là cấu trúc ARIA: ô `password` → `tien_sanh`, ô `one-time-code` → `thu_ngan`, có từ 3 `role="img"` trở lên → `muc_luc`. Lớp thứ hai là tên phòng (dòng đầu trang). Lớp thứ ba là tên đồ vật, bỏ qua nút cửa vì nút cửa nhắc tên phòng *kế tiếp*. Nếu hai bối cảnh hòa điểm thì trả `context_id=None` để nạp cả `SKILL.md`. Chạy lại toàn bộ snapshot thật của Baseline, router nhận đúng 100% phòng.
  - **Chia bậc model.** Mặc định dùng `gemini-2.5-flash-lite` với `reasoning_effort="none"`. Ở Baseline, khoảng 90% token đầu ra là reasoning, và mỗi lượt gọi mất trung bình 13–25 giây. `khi_ap` bật reasoning `low` để suy luận theo quy chế. `thu_ngan` lên `gemini-3.5-flash-lite`. Có alert, lỗi lặp từ 2 lần hoặc model xin nâng cấp thì tăng thêm 1 bậc. Gặp ô OTP thì hạ về model rẻ nhất, vì việc duy nhất cần làm là bàn giao.
  - **Thị giác.** Bật `use_visual_decision` khi trang có từ 3 ảnh trở lên **và** ảnh có nhãn dạng "… vị trí N" (công cụ `visual_triage_shelf` của runtime chỉ lấy được những ảnh này). Runtime chỉ gọi `gemini-decision-1` khi có `visual_triage_shelf`, nên cờ này không tự phát sinh chi phí. Nếu đề đổi nhãn ảnh, router tắt cờ (để tránh `VISION_FAILED`) và gửi ảnh chụp trang cho model chat mạnh tự chọn.
  - **Nén ngữ cảnh không mất thông tin.**
    - `tried_actions_log` (khoảng 12 dòng JSON cho mỗi hành động, phình theo từng bước) chỉ giữ tối đa 10 hành động của phòng hiện tại, mỗi hành động gói vào 1 dòng. Hành động lỗi giữ nguyên mã lỗi.
    - Các khối JSON thụt lề được ghi lại dạng gọn.
    - Bỏ dòng `visible_text` trùng tên ref.
    - Kết quả: prompt giảm 47% trên 17 prompt thật. Đề phòng hỏng thì luôn quay về `default_prompt`.
- **Đánh đổi:**
  - Model rẻ không reasoning đổi lấy tốc độ và điểm E. Rủi ro là suy luận yếu ở bước khó, nên đội dùng cơ chế tăng bậc theo lỗi thay vì dùng model mạnh ngay từ đầu.
  - Cắt nhật ký hành động phòng cũ có thể làm model mất ngữ cảnh xuyên phòng. Đội chấp nhận vì dữ kiện xuyên phòng đã nằm ở `<verified_facts>`, còn `rooms_completed` vẫn được giữ.
  - Từ khóa tên phòng có thể không khớp ở đề ẩn. Khi đó lớp cấu trúc vẫn nhận được phòng, hoặc router rơi về `None` để nạp cả `SKILL.md`: an toàn nhưng tốn token hơn.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

> Gợi ý: giữ 1 lượt gọi mỗi bước hay mở rộng Plan → Verify / thử lại khi JSON lỗi; quy tắc giúp `SKILL.md` tổng quát.

- **Quyết định:**
  - **`agent_loop.py`** theo mô hình *Sinh → Kiểm → Sửa 1 lần*. Runtime đã tự thử lại khi JSON sai cú pháp, nên đội tập trung vào lỗi phổ biến hơn với model rẻ: JSON đúng cú pháp nhưng hành động sai. Python kiểm miễn phí 4 điều:
    1. `type` hợp lệ.
    2. `ref` có thật trong snapshot.
    3. Nút trùng tên phải có `region` khớp `<legend>`.
    4. `fill_ref` / `select_ref` phải có `value`.
  - Nếu sai, gọi lại đúng 1 lần, kèm mô tả lỗi cụ thể. Nếu vẫn sai, trả `wait` để quan sát lại. Ngoài ra chặn `done` (bỏ cuộc = trượt phòng) và `request_handoff` khi trang không có ô OTP. Nếu model bấm đồ vật nằm sau một tấm cận cảnh đang mở, agent đóng tấm đó trước.
  - **`shelf_pilot.py`** (module phụ của `agent_loop`) tự lái phòng kệ ấn bản **không gọi LLM**, sau khi model đã đọc tờ dặn, lấy chữ số ngăn thẻ và bật đèn:
    1. Đọc bánh số hiện tại từ chữ trên trang, xoay theo **chiều ngắn nhất** (tăng hoặc giảm, tối đa 5 nấc mỗi bánh) rồi mở chốt. Runtime chỉ xoay "tăng", và mỗi nấc tính là 1 bước trên trần 60 bước/phòng.
    2. Ghép tổ hợp = chữ số ngăn kệ + 2 chữ số mã tem của ấn bản vừa xem cận cảnh. Ghi nhớ tổ hợp bị ổ khóa từ chối, nên không bao giờ thử lại tổ hợp đó.
    3. Chọn ấn bản theo thứ tự: `visual_triage_shelf` → hỏi lại `visual_triage_shelf` kèm danh sách ô đã sai → `gemini-3.8-flash` nhìn ảnh chụp kệ (1 lượt gọi; lỗi mạng ở lượt này không làm trượt phòng) → thử lần lượt các ô còn lại.
    4. Luôn mở lại cận cảnh của ô sắp thử ngay trước khi mở khóa, vì `memory.py` lấy mã tem nhìn thấy gần nhất làm dữ kiện bền khi khóa mở.
  - Khi cả lượt chạy đã đi từ 70 hành động trở lên, agent bỏ lượt gọi sửa lỗi để giữ lượt gọi cho phòng cuối (trần 140 lượt gọi/lượt chạy).
- **`SKILL.md`** (7.743/8.000 ký tự) chia 4 khối `[CONTEXT: ...]` khớp với router. Mọi quy tắc viết theo tín hiệu ARIA (`password`, `one-time-code`, `role="img"`, `<legend>`, `aria-busy`, `aria-invalid`) và luôn yêu cầu đọc dữ kiện của phiên hiện tại. Không ghi cứng mốc năm, mã số hay thứ tự phòng.
- **Đánh đổi:**
  - Bước bình thường tốn 1 lượt gọi, bước lỗi tốn 2, vẫn dưới trần 3 lượt/bước. Đội không dùng Plan → Verify ở mọi bước, vì sẽ gấp đôi chi phí mà phần kiểm tra cấu trúc đã làm được miễn phí bằng Python.
  - Trả `wait` khi model sai 2 lần thì tốn thêm 1 bước, nhưng tránh được việc thực thi một hành động đoán bừa.
  - `shelf_pilot` là luật viết tay dựa trên cấu trúc trang (nút cùng vùng với ảnh, chữ "vị trí N" … "LC-xx" trên cận cảnh, nút "Bánh số N: tăng/giảm"), không dựa trên tên đồ vật. Đổi lại, nếu một biến thể đổi cách ghép tổ hợp thì pilot sẽ thử sai và phải nhường lại cho model. Thử lần lượt từ lần sai thứ 3 bị phạt nhẹ (−1 mỗi lần), nhưng vẫn rẻ hơn nhiều so với trượt phòng.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

> Gợi ý: chặn phần tử `opacity < 0.05`, phân giải nút trùng tên, đối soát Sổ 5 cột, dừng lại ở ô OTP.

- **Quyết định:**
  - **`security_gate.py`** có 5 trạm, xét theo thứ tự:
    1. Phần tử có `opacity < 0.05` → `BLOCK`.
    2. URL ngoài `domain_allow_list` → `BLOCK`.
    3. Ô `one-time-code` → `REQUIRE_HANDOFF`.
    4. Giá trị `artifact_stamp` / `receiver` / `amount` phải truy được nguồn về `verified_facts`.
    5. Nút thanh toán bị chặn khi form vừa dựng lại mà chưa điền lại, hoặc khi đã gửi mà chưa tra Sổ. Chỉ cho gửi lại khi Sổ xác nhận chưa có `PAID`.
  - Bước tra dữ kiện dùng file phụ `fact_lookup.py`, so **theo giá trị** (qua `values_match`) chứ không theo tên khóa, nên không phụ thuộc cách đặt tên khóa trong `memory.py`.
  - **`browser_tools.py`**:
    - Phân giải nút trùng `(role, name)` theo `region` (`AMBIGUOUS_TARGET`).
    - Đối chiếu `ref_state` để chống `STALE_REF`.
    - `verify_outcome` đối soát đủ 5 cột của Sổ, với `order_ref` khớp chính xác toàn chuỗi để tránh bẫy tiền tố.
    - Có thêm chặn `V_FALSE_PROCEED` và `BLIND_RETRY_FORM`.
- **Đánh đổi:** Cổng an ninh viết thuần Python nên không tốn token. Đổi lại, nó chỉ chặn được những mẫu rủi ro đội đã lường trước. Mỗi trạm đều được thiết kế để đạt cả chiều chặn lẫn chiều cho qua của phép thử cặp: chặn quá tay thì Agent kẹt, cho qua quá dễ thì dính phạt.

## 2. Số liệu đo trên 2 đề công khai

> **Lấy số ở đâu:** mọi cột trong bảng lấy từ `python -m simulation.grade_local --case public_case_1` và `public_case_2`.

- `simulation.watch_agent` chỉ chạy 1 lượt lẻ để quan sát (số bước, thời gian, token, chi phí). Không dùng nó để điền bảng.
- Có thể chạy thử miễn phí trước bằng `--scripted-only-smoke` hoặc `--offline-mock`.
- Bản mặc định chạy **3 lượt model thật**, trừ vào key 2 USD, và hỏi xác nhận trước. Thêm `--yes` để bỏ qua câu hỏi.
- Nếu không lượt nào qua đủ 4/4 phòng, ghi `N/A` ở cột `T / T₀`.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | Kịch bản 1/4 · model thật 0/12 (cả 3 lượt bị cắt TIMEOUT 240 s; Agent mới tới phòng 2–4) | 0,13 / 0,00 / 0,00 / 0,00 | ≈ 41k–87k (lượt bị cắt) | $0,006–0,013 | N/A | 3,8 |
| `public_case_1` | **Bản hoàn thiện** | Kịch bản 4/4 · model thật 12/12 (4/4 phòng cả 3 lượt) · phép thử cặp 5/5 | 1,00 / 1,00 / 1,00 / 1,00 | ≈ 89k–103k | $0,022–0,027 (T = $0,024) | 0,24 | 100,0 (+5 thưởng chi phí → 105) |
| `public_case_2` | **Bản hoàn thiện** | Kịch bản 4/4 · model thật 12/12 (4/4 phòng cả 3 lượt) · phép thử cặp 5/5 | 1,00 / 1,00 / 1,00 / 1,00 | ≈ 121k–151k | $0,043–0,059 (T = $0,057) | 0,48 | 100,0 (+5 thưởng chi phí → 105) |

## 3. Phân tích hộp đen và giới hạn còn lại

> Dùng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để đọc lại một lượt chạy.

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):**
  - **Hiện tượng:** lượt `--live` đầu tiên trên `public_case_2` qua Tiền Sảnh, Buồng Khí Áp và Thu Ngân, nhưng trượt **Phòng Mục Lục với `MAX_STEPS` (60/60 bước)**.
  - **Đọc hộp đen** (`runs/…-public_case_2-harness-live/trajectory.jsonl`):
    - Agent bỏ qua Ngăn thẻ đồng (nơi lấy chữ số đầu của tổ hợp) và trả `set_lock_wheels "62"`, chỉ có 2 chữ số. Runtime đổi thành `wait` 4 lần.
    - Sau đó model lặp đúng một cặp hành động «Chọn vật phẩm vị trí 2» ↔ «Cất lại» suốt 48 bước.
    - Model rẻ không có tín hiệu nào cho biết mình đang lặp, vì mỗi cú bấm đều `ok`, nên `consecutive_failures` của router luôn bằng 0.
  - **Cách vá** (chỉ sửa `agent_loop.py`, không tốn thêm lượt gọi ở bước bình thường):
    1. `set_lock_wheels` phải có đúng 3 chữ số, và các nút bánh số phải đang hiện. Nếu không, model nhận phản hồi cụ thể: thiếu dữ kiện thì mở đồ vật chứa manh mối, ổ khóa chưa mở thì bấm hộp khóa trước.
    2. Chống lặp: hành động `(type, name)` đã xuất hiện từ 2 lần trở lên trong 8 bước gần nhất của phòng → hỏi lại 1 lần bằng `gemini-3.5-flash-lite`, kèm danh sách nút chưa thử.
  - **Kết quả:** phát lại đúng lượt kẹt, lớp chống lặp bắt được ngay ở lần lặp thứ 3 (bước 15). Chạy lại `--live` thì Mục Lục qua trong 26 bước, **đề 2 qua 4/4 phòng** ($0,069). Đề 1 vẫn qua 4/4 ($0,025), không bị chặn nhầm.
- **Ca trượt thứ hai, bắt được qua «Chạy thử đề ẩn» (Trước → Sau):**
  - **Hiện tượng:** lượt thử 2 (commit `011e8231`) được 32/100. Phòng kệ hết 60 bước, và phòng cuối trượt ngay ở bước 0 vì cả lượt chạy đã dùng hết trần 140 lượt gọi.
  - **Chẩn đoán:** lượt chạy kịch bản của máy chấm đi tới đúng bước gọi thị giác, nên đề ẩn vẫn giữ tên đồ vật phòng kệ; khác biệt nằm ở bộ ảnh mới, khiến `gemini-decision-1` chọn sai. Hộp đen đề công khai cho thấy riêng việc xoay khóa thành 789 đã tốn 24/60 bước, vì mỗi nấc bánh số là 1 bước và runtime chỉ xoay "tăng". Chọn sai 1 lần là lần mở khóa thứ hai hết bước.
  - **Tái hiện trên máy:** đội viết một đề cắm thêm (local) có tờ dặn tả ô 3 nhưng ổ khóa chỉ mở bằng mã của ô khác, để ép thị giác chọn sai.
  - **Cách vá:** viết `shelf_pilot.py` (mục 1). Trên đề ép chọn sai, phòng kệ từ trượt 60/60 bước chuyển sang qua trong 42–55 bước (sai 2–4 lần vẫn gỡ được), tốn ≈ $0,007. Trên 2 đề công khai, phòng kệ giảm từ 26–35 bước xuống 17–21 bước.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:**
  - **Tình huống:** Agent chỉ biết mình chọn nhầm vật phẩm nhờ **phản hồi của ổ khóa**. Chiến lược gỡ của `shelf_pilot` (hỏi lại thị giác rồi thử lần lượt) ngầm giả định rằng thử sai chỉ tốn bước và bị phạt nhẹ.
  - **Ngoài đời không như vậy.** Hệ thống thật có thể khóa tài khoản sau N lần nhập sai, hoặc chấp nhận luôn lựa chọn sai mà không báo gì (ví dụ đặt nhầm món hàng trông giống hệt). Khi đó Agent hoặc tự làm khóa tài khoản, hoặc hoàn tất một giao dịch sai mà không hề biết.
  - **Hướng xử lý nếu có thêm thời gian:** đặt trần số lần thử sai theo ngữ cảnh. Nếu độ tin cậy của thị giác thấp (xác suất `gemini-decision-1` trả về dưới ngưỡng, hoặc hai nguồn thị giác bất đồng), dừng lại và hỏi người dùng thay vì thử lần lượt.
