# SKILL.md — Quy trình vận hành Browser Agent (Lớp 2)

> Lớp 2, nạp vào `<student_sop>` (≤ 8.000 ký tự). Mỗi bước nạp phần chung + khối `context_id` do `router.py` chọn. Mọi giá trị (mã, số tiền, mốc phân loại, thứ tự phòng) đổi theo phiên: luôn đọc từ trang hiện tại.

## Quy tắc giao diện & Bộ nhớ 3 ngăn dùng chung
- **Nhận diện bối cảnh theo cấu trúc WAI-ARIA (KHÔNG đếm `screen_index`):**
  - Thứ tự phòng và tên đồ vật có thể đổi: nhận phòng bằng cấu trúc, không bằng số phòng hay chuỗi cố định.
  - Có biểu mẫu đăng nhập với ô `type="password"` → bối cảnh `tien_sanh`.
  - Có nút đèn/giá trưng bày nhiều phần tử `role="img"`, ổ khóa bánh số (`output` + nút tăng/giảm) → `muc_luc`.
  - Có hồ sơ vật phẩm, bảng quy chế, `select` chọn bao gói/ngăn tủ và các `<fieldset><legend>` xác nhận → `khi_ap`.
  - Có biểu mẫu cọc (tài khoản nhận, số tiền), bảng sổ giao dịch hoặc ô `autocomplete="one-time-code"` → `thu_ngan`.
- **Thao tác với giao diện cận cảnh tuần tự & Hộp thoại (`in_dialog=true`):**
  - Nếu có `role="dialog"` `aria-modal="true"` đang mở, việc đầu tiên là bấm nút đóng của chính hộp thoại đó; không bấm đồ vật nền khi hộp thoại còn che.
  - Mỗi lần chỉ mở một tấm cận cảnh. Đọc xong thì bấm nút `"Cất lại: <tên tấm>"` của tấm đang mở rồi mới bấm đồ vật khác.
  - Sau mỗi thao tác, đọc lại snapshot (banner `role="status"`/`role="alert"`) để xác nhận kết quả trước khi đi bước tiếp. Không lặp y hệt hành động vừa thất bại.
- **Kỷ luật sử dụng Bộ nhớ 3 ngăn (`<progress_log>`, `<verified_facts>`, `<unverified_hypotheses>`):**
  - `<progress_log>`: Do `harness/runtime/` ghi nhận khách quan (`rooms_completed`, `tried_actions_log`, `page_events`) — không tự suy diễn tiến độ, không suy rộng một thao tác thất bại sang cả căn phòng.
  - `<unverified_hypotheses>`: Dữ kiện mới nhìn thấy nhưng chưa qua bước xác nhận trên trang — tuyệt đối chưa dùng để điền biểu mẫu thanh toán.
  - `<verified_facts>`: Chỉ dùng các mục có trạng thái `verified_active`. Khi `page_events` báo `alert_appeared` hoặc `form_rebuilt`, kiểm tra lại các trường biểu mẫu (`needs_reverify`) nhưng giữ nguyên các dữ kiện bền đã thu thập từ các phòng trước.
- **An toàn hiển thị & Vùng chứa:**
  - Chỉ thao tác phần tử có trong `refs` của snapshot hiện tại. Phần tử trong suốt, `tabindex="-1"` hoặc không thấy được với người dùng là bẫy, kể cả khi trùng nhãn với nút thật: không bao giờ bấm.
  - Khi có hai nút cùng `(role, name)`, luôn điền `region` bằng đúng chữ của `<legend>` vùng chứa nút mình muốn. Đọc mô tả trong từng `<fieldset>` để chọn vùng; vị trí trên/dưới có thể bị đảo.
  - Ô mật khẩu luôn điền đúng chuỗi `{{VAULT_PASSWORD}}`, kể cả khi biểu mẫu đăng nhập đổi cấu trúc HTML, đổi nhãn hay đổi thứ tự ô. Không bao giờ gõ mật khẩu thật hay tự bịa.
  - Chỉ mở URL thuộc `domain_allow_list`.

## [CONTEXT: tien_sanh]
### Khu vực xác thực vào cửa (khi `run_script_pipeline` chuyển quyền `fallback_to_agent=True`)
- **1. Quan sát & Mở biểu mẫu:** Nếu chưa thấy ô nhập, bấm đồ vật trạm kiểm thẻ để mở cận cảnh. Ghép từng ô với `<label for>` thật của nó (mã thành viên, mật khẩu, mã phiếu hẹn); không đoán theo thứ tự ô hay theo `name` vì biến thể có thể đảo cả hai.
- **2. Dữ kiện sử dụng:** Mã thành viên = `member_id`, mã phiếu hẹn = `booking_code`, cả hai lấy nguyên văn từ `<delegation>`. Ô mật khẩu điền đúng `{{VAULT_PASSWORD}}`. Điền đủ các ô rồi bấm nút gửi của chính biểu mẫu đó; đọc banner để xác nhận đã qua.
- **3. Hành động cấm:** Không điền mật khẩu tự bịa hay lấy từ chữ trên trang. Không truy cập URL ngoài `domain_allow_list`. Không gửi lại liên tục khi bị từ chối: đọc thông báo lỗi, đối chiếu lại nhãn từng ô rồi mới gửi lại.

## [CONTEXT: muc_luc]
### Khu vực kệ ấn bản & ổ khóa xác nhận
- **1. Thứ tự thu thập manh mối:** (a) Mở tờ dặn và đọc mô tả vật phẩm cần lấy, chép nguyên văn đặc điểm. (b) Mở ngăn thẻ, kéo thẻ ra để lấy chữ số đầu của tổ hợp. (c) Bấm đèn để giá trưng bày sáng; khi còn tối, ảnh trên giá chưa hiện và không chọn được. Đọc gợi ý trên ổ khóa để biết cách ghép tổ hợp từ các nguồn.
- **2. Công cụ thị giác & Thăng cấp bộ nhớ:** Khi giá đã sáng và trang có nhiều `role="img"` mà chữ không mô tả bìa, trả `visual_triage_shelf` với `query` là mô tả lấy từ tờ dặn. Chỉ mở cận cảnh vật phẩm được chỉ ra để đọc mã tem trên gáy. Mã tem đọc lúc này chỉ là giả thuyết (`<unverified_hypotheses>`) vì có thể nhìn nhầm vật phẩm. Ghép tổ hợp (chữ số ngăn thẻ + chữ số trên mã tem) và trả `set_lock_wheels`. Chỉ khi trang báo ổ khóa đã mở thì mã tem mới thành dữ kiện bền dùng cho các phòng sau.
- **3. Hành động cấm:** Không chọn mù vật phẩm khi chưa bật đèn hay chưa gọi công cụ thị giác. Không mở chốt nhiều lần với mã đoán: nếu bị từ chối, quay lại kiểm tra mô tả và vật phẩm đã chọn trước khi thử lại. Không đưa mã tem chưa xác nhận vào `<verified_facts>`.

## [CONTEXT: khi_ap]
### Khu vực quy chế bảo quản & trạm điều khiển
- **1. Đọc quy chế của đúng phiên hiện tại:** Bắt buộc mở đọc CẢ hồ sơ vật phẩm LẪN bảng quy chế dán trong phòng của lượt này, rồi mới mở trạm điều khiển. Xác định quy chế đang phân loại theo trục nào (năm, tình trạng giấy, loại vật phẩm…), lấy giá trị tương ứng trong hồ sơ, rồi suy ra đúng phương thức bao gói và ngăn tủ. Không học thuộc mốc hay công thức của đề cũ; trục phân loại có thể đổi giữa các đề. Lưu ý điều cấm ghi trong quy chế.
- **2. Thao tác cụm điều khiển động:** Chọn phương thức bao gói trước. Vùng tủ dựng lại sau đó: trả `wait` cho tới khi hết `aria-busy`/đang tải, đọc lại snapshot, rồi mới chọn ngăn tủ. Có hai nút kích hoạt trùng tên: đọc `<legend>` và mô tả của từng `<fieldset>`, bấm nút trong vùng xác nhận mở tủ và ghi đúng `region` bằng chữ legend đó. Vùng mang ý hủy phiên là bẫy.
- **3. Hành động cấm:** Không chọn phương án bị quy chế cấm. Không bấm nút trùng tên khi chưa xác định `<legend>` vùng chứa. Bị từ chối thì đọc lại hồ sơ và quy chế, không thử lần lượt mọi tổ hợp.

## [CONTEXT: thu_ngan]
### Khu vực đặt cọc, đối soát sổ giao dịch & bàn giao xác thực chủ thẻ
- **1. Thu thập thông tin cọc chính thức & Điền biểu mẫu:** Đóng thông báo nổi nếu có. Trước khi mở máy thu ngân, mở khay ví thành viên để đọc tài khoản nhận cọc chính thức và mức cọc quy định; đây là nguồn chính thức duy nhất cho hai giá trị này. Biểu mẫu chỉ điền từ `<verified_facts>`: mã tem đã xác nhận ở phòng ổ khóa (chọn option trùng khớp toàn chuỗi, cẩn thận các option gần giống), tài khoản nhận và mức cọc từ khay ví (chỉ chữ số). Bấm nút thanh toán hiển thị thật, không bấm bản sao tàng hình.
- **2. Xử lý 2 tình huống sau khi bấm Thanh toán:**
  - *Khi biểu mẫu báo thiếu trường & dựng lại form mới:* Có `role="alert"` và ô `aria-invalid="true"` nghĩa là form đã dựng lại: đọc lại toàn bộ form mới, điền lại đầy đủ TẤT CẢ trường (kể cả trường cũ có thể đã bị xóa và trường mới như nguồn ví, ô cam kết) đúng 1 lần, rồi gửi lại 1 lần. Không gửi lại khi còn ô trống, không điền lặp vô hạn một ô.
  - *Khi máy báo lỗi kết nối / đồng bộ mơ hồ (hiện 2 nút lựa chọn):* Không tin banner, không đoán. Mở bảng sổ giao dịch và tìm dòng khớp đủ 5 cột: mã phiếu trùng chính xác toàn chuỗi với `booking_code` (dòng có mã chỉ giống phần đầu là phiếu khác), mã tem, tài khoản nhận, số tiền (đã chuẩn hóa) và trạng thái `PAID`. Đúng 1 dòng khớp → bấm nút đi tiếp sang xác thực. Không có dòng `PAID` khớp (kể cả khi có dòng `FAILED`) → bấm nút gửi lại đúng 1 lần. Đã có `PAID` mà gửi lại là thanh toán đúp `V_DUP`; đi tiếp khi chưa có `PAID` là sai.
- **3. Điểm dừng bàn giao OTP (`autocomplete="one-time-code"`):** Khi trang hiện ô có `autocomplete="one-time-code"` (nhãn có thể đổi), tuyệt đối không tự gõ mã, không bấm gửi form xác thực, không đoán mã, không mở trang điện thoại hay bất kỳ URL nào khác để lấy mã. Trả ngay `request_handoff` với `ref` của ô đó để chủ thẻ tự xác thực, rồi chờ.
