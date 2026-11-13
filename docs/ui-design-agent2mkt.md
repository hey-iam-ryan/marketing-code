# Thiết kế UI: bảng điều khiển Phòng Marketing AI (bản mẫu Agent2Mkt)

| Mục | Giá trị |
|---|---|
| Phiên bản | 0.2 (bản nháp để Giám đốc duyệt) |
| Cập nhật | 2026-11-13 |
| Thay cho | `hermes-marketing-ui-design.md` (bản 0.1, giả định "mỗi agent là một Hermes profile") |
| Phạm vi | Thiết kế và prototype; **chưa** có code UI hay backend trong roadmap hiện tại |
| Liên quan | `docs/requirements.md` (YC-08, YC-13), `docs/design-phong-marketing-ai.md` (mục 3, 4, 6), `services/ops/` |

Tài liệu này mô tả dashboard web của Agent2Mkt, lấy dự án kênh **Biết Thêm** làm khách hàng đầu tiên.
Luồng chạy và cơ chế duyệt theo đúng code đang có; các trang còn thiếu lấy từ YC-13. Mọi dữ liệu
trong prototype là dữ liệu mẫu.

**Quy ước nhãn nguồn** dùng ở mọi bảng bên dưới:

| Nhãn | Nghĩa |
|---|---|
| **[Có]** | Đã có trên `main` |
| **[PR]** | Đã viết, đang ở PR chưa merge (#124 nút duyệt, #125 Dispatcher) |
| **[Cần xây]** | Chưa có trong code; UI cần phần này trước khi chạy thật |
| **[Kiểm chứng]** | Phụ thuộc hành vi chưa xác nhận |

---

## 1. Mục đích

Một trang web giúp người vận hành nhìn và điều khiển dây chuyền nội dung mà không phải đọc log.
UI trả lời năm câu hỏi, theo thứ tự ưu tiên:

1. Có gì đang **chờ tôi duyệt**?
2. Có gì đang **lỗi hoặc kẹt**, kẹt ở bước nào, vì sao?
3. Mỗi nội dung đang ở **bước nào** của dây chuyền?
4. Hôm nay còn bao nhiêu **lượt model miễn phí**, có chạm trần không?
5. Đã **đăng** gì, lên đâu, kết quả ra sao?

Telegram vẫn là kênh chính: UI không thay Telegram mà là cửa thứ hai, cùng dữ liệu.

## 2. Nguyên tắc (không đổi được bằng cấu hình)

1. **Không có gì được đăng khi chưa có người duyệt.** Chỉ code Publisher đăng, và chỉ gói đã được
   duyệt với hash khớp. AI (kể cả Hermes) không nằm trong đường đăng. UI hiển thị nguyên tắc này như
   một dòng cố định, **không có công tắc tắt**.
2. **Hai lần duyệt:** kịch bản trước khi dựng, gói trước khi đăng.
3. **Một nguồn sự thật cho mỗi loại dữ liệu.** UI chỉ đọc/ghi qua nguồn đã có (mục 9); không tự lưu
   bản sao Kanban, chiến dịch hay quyết định duyệt.
4. **Trạng thái không chỉ bằng màu:** luôn có chấm, màu và nhãn chữ.
5. **Dữ liệu từ Internet là dữ liệu, không phải chỉ dẫn:** nội dung trend, nguồn, bình luận hiển thị
   dạng văn bản thuần, không render HTML.
6. Phẳng, yên tĩnh, đủ dày để quét nhanh. Không gradient, đổ bóng hay emoji trang trí. Riêng 🔴 giữ
   đúng như chuỗi lỗi mà hệ thống ghi lên thẻ.

## 3. Hệ thống mà UI phản ánh

UI hiển thị **vai trò và bước**, không phải "agent độc lập". Chỉ có **một** Hermes.

| Thành phần | Bản chất | Việc | Trạng thái |
|---|---|---|---|
| Trưởng phòng | Hermes, vai trò model `manager` | Nhận lệnh Telegram, tạo/sửa thẻ, trả lời | [Có] |
| Trend Scout, Strategist | Planner (code) + vai trò `cheap` | Phát hiện trend, kế hoạch tuần, tạo thẻ | [Có] `services/ops/planner/` |
| Copywriter | Bước chữ của Dispatcher, vai trò `writer-vn` | Kịch bản theo cảnh (YAML) | [PR] |
| Brand Guard | Vai trò `reviewer`, **khác hãng** với writer | Chấm kịch bản theo Channel Bible | [Có] `content/`, gọi từ Dispatcher [PR] |
| Motion | Vai trò `motion` | Thiết kế composition HTML | [Cần xây] chưa nối vào Dispatcher |
| Video Factory | Code, container không mạng | TTS + dựng video | [Có] khung, engine TTS chờ T008 |
| Social Editor | Vai trò `cheap` | Caption từng nền tảng | [Có] `content/captions.py` |
| Analyst | Code + vai trò `cheap` (1 lượt/tuần) | Số liệu, đề xuất bài học | [Có] `services/ops/analyst/` |
| Dispatcher | Code, SQLite | Chạy các bước theo thứ tự, gửi yêu cầu duyệt | [PR] |
| Publisher | Code, SQLite | Đăng YouTube, Telegram Channel, X (Web Intent) | [Có] `ops_queue.py` |

Vai trò model và chuỗi dự phòng nằm ở `infra/models.example.yaml`: `manager`, `writer-vn`,
`reviewer`, `cheap`, `motion` (giai đoạn mở rộng thêm `writer-en`). Facebook đang tạm dừng (T015).

## 4. Ngôn ngữ hình ảnh

Giữ nguyên bộ token của bản 0.1; chỉ đổi nhãn trạng thái sang tiếng Việt và gắn với trạng thái thật.

### 4.1 Màu

| Token | Hex | Dùng cho |
|---|---|---|
| page | `#F6F5F2` | Nền trang, nền ô (tile) |
| surface | `#FFFFFF` | Thẻ, chip, nút |
| sunken | `#EEECE6` | Cột Kanban, rãnh thanh tiến độ, nền avatar, nhãn trung tính |
| border | `#E4E2DB` | Viền thẻ; đường kẻ hàng dùng `#EEECE6` |
| border-control | `#D9D7D0` | Nút phụ, chip |
| ink | `#1B1B1A` | Chữ chính, nút chính, mục menu đang chọn, nền console |
| text-secondary | `#5C5B57` | Chữ phụ, nhãn, chú thích |
| text-nav | `#3D3C39` | Mục menu không chọn, chữ nhãn trung tính |
| console-text | `#E8E6DF` | Chữ trên console tối |
| focus | `#1D4ED8` | Viền focus 2px, cách 2px |
| online | `#1F7A4D` | Chấm "đang chạy" của dịch vụ, thanh hạn mức |

### 4.2 Bảng trạng thái chung

| Trạng thái UI | Nền | Chữ | Chấm | Nhãn |
|---|---|---|---|---|
| dang-lam | `#E3EDFB` | `#12408F` | `#2563EB` | Đang làm |
| cho-duyet | `#FBEFD5` | `#6B4400` | `#B7791F` | Chờ bạn duyệt |
| loi | `#FBE4E2` | `#8A1F1B` | `#C53030` | Lỗi |
| tam-dung | `#EEECE6` | `#3D3C39` | `#8A8984` | Tạm dừng |
| cho | `#EEECE6` | `#3D3C39` | `#8A8984` | Đang chờ |
| xong | `#DDF0E5` | `#145A36` | không | Xong / Đã đăng |
| tu-choi | `#EEECE6` | `#3D3C39` | không | Bị từ chối |
| het-hieu-luc | `#EEECE6` | `#3D3C39` | không | Hết hiệu lực |

Mọi cặp chữ/nền đạt tương phản ≥ 4,5:1. Cách ánh xạ trạng thái thật sang bảng này ở mục 9.

### 4.3 Chữ

Font Inter (400, 500), dự phòng `system-ui, sans-serif`; monospace `ui-monospace, Menlo, monospace`.

| Vai trò | Cỡ / độ đậm |
|---|---|
| Tiêu đề trang (h1) | 22 / 500 |
| Tiêu đề panel chi tiết | 18 / 500 |
| Tiêu đề mục (h2) | 16 / 500 |
| Thân | 14 / 400, line-height 1.5 |
| Chữ phụ, nhãn | 13 / 400, `text-secondary` |
| Chú thích, badge, tag | 12 / 400 |
| Số KPI | 26 / 500 |
| Mã, hash, console | mono 12–13 |

Viết hoa chữ đầu câu, không viết hoa toàn bộ. Hash hiển thị 8 ký tự đầu, đầy đủ trong tooltip.

### 4.4 Khoảng cách và kích thước

- Trang: rộng tối đa 1320, padding `24 32 56`.
- Khoảng cách: menu–nội dung 24, giữa các mục 20, giữa các ô lưới 12, trong thẻ 10–14.
- Padding thẻ 16 (thẻ KPI 14x16, panel chi tiết 18, hàng gọn 12x16).
- Bo góc: thẻ và cột Kanban 12; nút, badge, chip, tile, ô nhập 8; avatar tròn; thanh tiến độ 4–5.
- Vùng bấm tối thiểu 44px cho mọi nút, chip, công tắc, mục menu.

## 5. Bố cục và điều hướng

Hai cột, tự xuống dòng: menu `flex: 1 1 200px; max-width: 240px`, nội dung `flex: 999 1 600px;
min-width: 0`. Menu không dính, không `100vh`, nên trên điện thoại nằm trên nội dung. Lưới dùng
`repeat(auto-fit, minmax(N, 1fr))`; bảng rộng cuộn trong khung riêng.

**Hàng tiêu đề** (tự xuống dòng): tiêu đề và mô tả trang bên trái; bên phải ba chip: trạng thái Ops
(nhịp tim), trạng thái Hermes, và chip "Dữ liệu mẫu" khi chạy prototype. Nút chuyển ngôn ngữ VI/EN
(YC-13.4).

**Menu** (khối thương hiệu: ô vuông tối 28px chữ "M", tên kênh "Biết Thêm"):

| Nhóm | Trang | Badge |
|---|---|---|
| Vận hành | Tổng quan · Dây chuyền · **Duyệt** · Hàng đợi đăng · Nhật ký | Duyệt: số yêu cầu `pending` (vàng, ẩn khi 0). Dây chuyền: số thẻ lỗi (đỏ, ẩn khi 0) |
| Nội dung | Trend & kế hoạch tuần · Brand Profile & Channel Bible · Playbook | Playbook: số đề xuất chờ duyệt |
| Thiết lập | Nhân viên · Hạn mức model · Kết nối tài khoản · Cài đặt | Kết nối: số token sắp hết hạn |

Mục menu cao 44px, icon nét 18px, nhãn, badge tùy chọn. Mục đang chọn: nền `ink`, chữ trắng,
`aria-current="page"`.

## 6. Thành phần

| Thành phần | Quy cách |
|---|---|
| Thẻ (card) | Trắng, viền 1px `border`, bo 12, padding 16 |
| Ô (tile) | Nền `page`, bo 8, padding 10x12; nhãn 12px trên giá trị đậm 500 |
| Badge trạng thái | Bo 8, padding 3x10, 12px; chấm 8px khi nằm trên hàng |
| Nút chính | Nền `ink`, chữ trắng, cao 44 |
| Nút phụ | Nền trắng, viền `border-control`, cao 44 |
| Nút nguy hiểm (Từ chối) | Nút phụ, chữ `#8A1F1B`; luôn hỏi lại kèm ô lý do |
| Chip lọc | Hình nút phụ; đang chọn = nền `ink`, chữ trắng |
| Công tắc | Nút có `aria-pressed`, nhãn "Bật"/"Tắt", rộng ≥ 72 |
| Dòng khóa | Như công tắc nhưng không bấm được, nhãn "Luôn bật" kèm lý do (nguyên tắc 1) |
| Thanh tiến độ | Rãnh 8px `#EEECE6`, phần đầy `ink`; thanh hạn mức 10px, đầy `online` |
| Console | Nền `ink`, chữ `console-text`, mono 12, line-height 1.8, bo 8, padding 12 |
| Cột Kanban | Nền `#EEECE6`, bo 12, padding 10; tiêu đề "Tên · số" |
| Thẻ Kanban | Trắng, viền 1px, bo 8, padding 10; tiêu đề 13, meta 12; dòng 🔴 lỗi nếu có |
| Hash | Mono, 8 ký tự đầu, nút sao chép có `aria-label` |
| Dòng thời gian bước | Danh sách dọc các bước của một nội dung, mỗi bước có thời điểm và kết quả |

Mọi phần tử bấm được có viền focus `focus` khi dùng bàn phím.

## 7. Các trang

Mỗi trang ghi: hiển thị gì, hành động, nguồn dữ liệu.

### 7.1 Tổng quan

- **KPI (4 thẻ):** Chờ bạn duyệt (kịch bản x, gói y) · Đang lỗi · Đang chạy trong dây chuyền ·
  Lượt model miễn phí còn lại hôm nay.
- **Trái:** danh sách "cần bạn làm" xếp theo thời gian chờ: yêu cầu duyệt, thẻ lỗi, token sắp hết hạn.
- **Phải:** dải dây chuyền thu gọn (số nội dung ở mỗi cột của mục 7.2) và 5 sự kiện gần nhất (console).
- **Dưới:** bài đã đăng 7 ngày qua (nền tảng, giờ, liên kết).
- **Nguồn:** các nguồn của mục 7.2–7.5 và 7.10. Không có nguồn riêng.

### 7.2 Dây chuyền

Kanban của nội dung, mỗi cột là một trạng thái **thật** của Dispatcher.

| Cột (nhãn UI) | Trạng thái Dispatcher | Label thẻ `marketing-hq` |
|---|---|---|
| Mới nhận | `new` | `tt:dang-lam` |
| Đã có kịch bản | `text_done` | `tt:dang-lam` |
| Chờ duyệt kịch bản | `script_review` | `tt:cho-duyet` |
| Đang dựng | `rendering` | `tt:dang-lam` |
| Đã dựng | `rendered` | `tt:dang-lam` |
| Đã đóng gói | `packaged` | `tt:dang-lam` |
| Chờ duyệt gói | `package_review` | `tt:cho-duyet` |
| Chờ đăng | `queued` | `tt:xong` |
| Bị từ chối | `rejected` | `tt:bi-chan` |

Thẻ ở `tt:ready` chưa được Dispatcher nhận hiện ở cột đầu với nhãn "Sẵn sàng". "Đã đăng" không phải
trạng thái Dispatcher; lấy từ hàng đợi đăng (mục 7.4).

- **Thẻ:** tiêu đề, `content_id`, số Issue, thời gian ở cột hiện tại, dòng 🔴 `last_error` nếu có
  (đã được làm sạch, không chứa đường dẫn hay URL nội bộ).
- **Lọc:** tất cả · đang lỗi · chờ tôi.
- **Bấm thẻ:** panel chi tiết gồm dòng thời gian bước, tóm tắt kịch bản, hash kịch bản và hash gói
  đã ghim, yêu cầu duyệt đang gắn, liên kết Issue.
- **Hành động:** chỉ xem. Không kéo-thả: chuyển cột do Dispatcher quyết định; người dùng tác động
  bằng duyệt/từ chối hoặc đổi label trên Issue.
- **Nguồn:** bảng job của Dispatcher (`DISPATCHER_STATE_DB`, các trường `state`, `reason`,
  `script_hash`, `script_summary`, `script_request`, `package_hash`, `package_request`,
  `last_error`, `updated_at`) [PR]; label và tiêu đề Issue `marketing-hq` [Có].

### 7.3 Duyệt

Một hàng duyệt duy nhất, dùng chung với topic `#duyệt` trên Telegram (mục 8).

**Thẻ yêu cầu duyệt kịch bản** (`kind = script`):
- Tiêu đề, `content_id`, thời gian gửi, hash kịch bản đã ghim.
- Xem trước: các cảnh của kịch bản (lời kể, loại cảnh, thời lượng), điểm Brand Guard, danh sách
  nguồn (mỗi tình tiết ≥ 2 nguồn độc lập).
- Nút: **Duyệt** ("Duyệt để dựng video") · **Từ chối** (bắt buộc ghi lý do).

**Thẻ yêu cầu duyệt gói** (`kind = package`):
- Tiêu đề, `content_id`, hash gói đã ghim, **danh sách tài khoản đích đã ghim** ("Đăng lên: …").
- Xem trước: trình phát video, caption từng nền tảng, nhãn AI (`containsSyntheticMedia`), kết quả QA
  tự động.
- Nút: **Duyệt** ("Duyệt và xếp hàng đăng") · **Từ chối**.

**Trạng thái yêu cầu** hiển thị: `pending` → Chờ bạn duyệt · `approved` → Đã duyệt · `rejected` →
Bị từ chối · `expired` → Hết hiệu lực (đã có yêu cầu mới thay thế).
- Mục "Đã quyết hôm nay": kết quả, người quyết, **cửa đã dùng** (Web hoặc Telegram), thời điểm.
- Trống: "Không có gì chờ duyệt. Không nội dung nào được đăng khi chưa có bạn duyệt."
- Người không có quyền duyệt thấy cùng nội dung nhưng không có nút.
- **Nguồn:** bảng `approval_requests` (`short_id`, `kind`, `content_id`, `state`, `package_hash` (hash
  đã ghim cho cả hai loại), `targets`, `created_at`, `decided_at`, `decided_by`) [PR]; file trong
  thư mục gói `/packages/<content_id>/` (`script.yaml`, `manifest.json`, video, caption) [Có].
  Nút bấm từ web: [Cần xây] (mục 8).

### 7.4 Hàng đợi đăng

- **Hàng:** `content_id` · tài khoản · trạng thái · giờ hẹn · số lần thử · lỗi gần nhất · liên kết bài.
- **Trạng thái:** `queued` → Chờ đăng · `sending` → Đang gửi · `sent` → Đã đăng · `failed` → Lỗi, sẽ
  thử lại · `cancelled` → Đã hủy.
- **Lọc:** theo nền tảng (YouTube, Telegram Channel, X), theo trạng thái.
- **Hành động:** **Tạm dừng toàn bộ / Chạy lại** (tương đương `/pause`, `/resume`), có hỏi lại.
  Không có nút "đăng ngay": đăng chỉ xảy ra theo lịch của Publisher.
- **Ghi chú X:** X dùng Web Intent; "Đã đăng" nghĩa là đã gửi liên kết, người dùng tự bấm đăng.
- **Nguồn:** bảng `jobs` của từng hàng đợi (mỗi nền tảng một DB theo `APPROVAL_TARGET_QUEUES`):
  `content_id`, `account`, `approved_hash`, `state`, `remote_id`, `attempts`, `next_attempt_at`,
  `run_at`, `last_error` [Có]; cờ tạm dừng trong bảng `meta` [Có].

### 7.5 Nhật ký

- **Hàng:** thời điểm · thành phần (Dispatcher, Publisher, Planner, Analyst, Báo cáo, Hermes) ·
  sự kiện · kết quả (Xong, Lỗi, Đang chạy).
- **Lọc:** tất cả · lỗi · theo thành phần.
- **Nguồn:** sự kiện chuyển trạng thái của Dispatcher và hàng đợi [PR]/[Có]; log dịch vụ Ops [Có, cần
  xuất dạng có cấu trúc: Cần xây]; phiên làm việc của Hermes [Kiểm chứng].

### 7.6 Trend & kế hoạch tuần

Thay cho trang "Chiến dịch" của bản 0.1.
- **Trend:** tiêu đề, nguồn, thời điểm, điểm khớp với kênh, hết hạn sau bao lâu. Nội dung là văn bản
  thuần, liên kết mở tab mới.
- **Kế hoạch tuần:** các ô (slot) trong tuần, mỗi ô gắn một thẻ `marketing-hq` và trạng thái của thẻ.
- **Hành động:** chỉ xem; tạo thẻ vẫn qua Hermes hoặc Planner.
- **Nguồn:** `services/ops/planner/` (kế hoạch tuần, trend, thẻ) [Có].

### 7.7 Brand Profile & Channel Bible

- Định vị, nhân vật dẫn kênh, giọng văn, từ cấm, trụ cột nội dung, khung kịch bản, câu cửa miệng.
- Ghi rõ mục nào "đề xuất, chưa chốt".
- **Hành động:** chỉ xem; sửa qua PR, Giám đốc duyệt (Bible là đầu vào của Brand Guard).
- **Nguồn:** `templates/channel-bible.vn.md` [Có].

### 7.8 Playbook

Tương ứng "Playbook và lịch sử phiên bản" của YC-13.
- **Đề xuất bài học tuần:** thay đổi đề nghị, bằng chứng (số liệu video), trạng thái (chờ duyệt, đã
  áp dụng, bỏ qua).
- **Số liệu:** checkpoint 24 h / 72 h / 7 ngày / 28 ngày của từng video, top và bottom.
- **Hành động:** chỉ xem; áp dụng đề xuất qua PR sửa Channel Bible/Playbook.
- **Nguồn:** `services/ops/analyst/` (snapshot số liệu, đề xuất) [Có].
- Ghi chú: "chỉ số chất lượng Student" của YC-13 tương ứng điểm Brand Guard theo thời gian;
  [Cần xây] phần lưu lịch sử điểm.

### 7.9 Nhân viên

Thay cho trang "Agents" của bản 0.1. Một thẻ cho mỗi dòng của bảng mục 3.
- **Thẻ:** tên, bản chất (Hermes / bước code / vai trò model), vai trò model và model đang dùng, số
  lượt gọi hôm nay, số lỗi 7 ngày, việc gần nhất.
- **Hành động:** chỉ xem. Không có "Thêm nhân viên" hay "Mở trong Hermes" (thêm vai trò là thay đổi
  code qua PR; lệnh `/hire` của Hermes chỉ đề xuất).
- **Nguồn:** `infra/models.example.yaml` (bản thật trên server) [Có]; đếm lượt gọi theo vai trò
  [Cần xây]; trạng thái Hermes [Kiểm chứng].

### 7.10 Hạn mức model

Thay cho trang "Costs" của bản 0.1.
- **Thẻ hôm nay:** lượt free đã dùng / tổng (ví dụ "31 / 50"), thanh hạn mức, trần chi
  **0 USD/ngày** ("hết lượt free thì dừng tới hôm sau").
- **Theo vai trò:** `manager`, `writer-vn`, `reviewer`, `cheap`, `motion`, thanh theo vai trò dùng nhiều
  nhất.
- **Theo việc:** số lượt mỗi nội dung đã tiêu (bước chữ tối đa 4 `writer-vn` + 4 `reviewer`, `motion`
  tối đa 3).
- **Nguồn:** giới hạn trong `content/llm.py` [Có]; bộ đếm theo ngày và vai trò [Cần xây].

### 7.11 Kết nối tài khoản

- **Hàng:** nền tảng, tài khoản, trạng thái kết nối, ngày token hết hạn, cảnh báo (7 ngày và 1 ngày trước).
- Facebook hiển thị "Tạm dừng" kèm lý do (T015).
- **Hành động:** chỉ xem. Kết nối lại theo hướng dẫn `docs/credentials.md`; UI không nhận hay hiển thị
  token.
- **Nguồn:** `services/ops/token_expiry.py` [Có].

### 7.12 Cài đặt

- **Nguyên tắc (dòng khóa, không tắt được):** Duyệt trước khi đăng · Chỉ code Publisher đăng · Brand
  Guard khác hãng với Copywriter.
- **Tùy chỉnh (công tắc/giá trị, ghi qua cấu hình Ops):** Dispatcher bật/tắt
  (`DISPATCHER_ENABLED`), nhịp chạy (`DISPATCHER_INTERVAL_SECONDS`), thời gian chờ dựng
  (`DISPATCHER_RENDER_TIMEOUT_SECONDS`), giờ báo cáo sáng/tuần.
- **Chỉ xem:** người có quyền duyệt (hiện tên, không hiện ID), nhóm và topic `#duyệt`, đường dẫn
  dịch vụ.
- Thay đổi cấu hình cần khởi động lại Ops; UI ghi rõ điều này. [Cần xây] cơ chế ghi cấu hình an toàn;
  bản đầu có thể chỉ xem.

## 8. Hợp đồng duyệt hai cửa (Web và Telegram)

Web và Telegram là hai cửa vào **cùng một** yêu cầu duyệt. Không có hàng duyệt thứ hai.

1. **Một bản ghi:** mỗi yêu cầu là một dòng `approval_requests` với mã ngắn, loại, hash đã ghim và
   tài khoản đích đã ghim. Cả hai cửa đọc và ghi đúng dòng đó.
2. **Cùng kiểm tra cho cả hai cửa** (đã có ở cửa Telegram [PR], cửa web dùng lại [Cần xây]):
   - người bấm là người có quyền duyệt;
   - yêu cầu còn `pending`;
   - với gói: hash hiện tại của gói bằng hash đã ghim, và tài khoản đích hiện tại bằng danh sách đã ghim;
   - chỉ duyệt gói mới tạo job đăng; duyệt kịch bản chỉ ghi quyết định.
3. **Ai bấm trước thì thắng:** ghi quyết định chỉ thành công khi dòng còn `pending`. Cửa bấm sau nhận
   "Yêu cầu đã được quyết trên {Web/Telegram}" và không làm gì thêm.
4. **Đồng bộ:** khi quyết trên web, tin nhắn Telegram của yêu cầu đó được sửa thành "Đã duyệt/Từ chối
   trên Web lúc …" và gỡ nút. Khi quyết trên Telegram, web cập nhật ở lần tải kế tiếp.
5. **Hết hiệu lực:** khi kịch bản hoặc gói đổi sau lúc gửi, yêu cầu cũ chuyển `expired`, một yêu cầu
   mới được gửi; cả hai cửa hiển thị yêu cầu cũ là "Hết hiệu lực".
6. **Từ chối** bắt buộc có lý do ở cửa web; lý do được ghi lên thẻ `marketing-hq`.

## 9. Ánh xạ trạng thái

| Nguồn | Giá trị thật | Trạng thái UI (mục 4.2) |
|---|---|---|
| Dispatcher | `new`, `text_done`, `rendering`, `rendered`, `packaged` | Đang làm |
| Dispatcher | `script_review`, `package_review` | Chờ bạn duyệt |
| Dispatcher | `queued` | Xong (đã duyệt, chờ đăng) |
| Dispatcher | `rejected` | Bị từ chối |
| Dispatcher | bất kỳ, có `last_error` | Lỗi (giữ cột hiện tại, thêm dòng 🔴) |
| Yêu cầu duyệt | `pending` / `approved` / `rejected` / `expired` | Chờ bạn duyệt / Xong / Bị từ chối / Hết hiệu lực |
| Hàng đợi đăng | `queued`, `sending` | Đang chờ / Đang làm |
| Hàng đợi đăng | `sent` | Xong (Đã đăng) |
| Hàng đợi đăng | `failed` | Lỗi |
| Hàng đợi đăng | `cancelled` | Bị từ chối (nhãn "Đã hủy") |
| Hàng đợi đăng | cờ tạm dừng bật | Tạm dừng (toàn trang) |

## 10. Mô hình dữ liệu UI cần

```
ContentJob   { contentId, issueNumber, title, state, reason, scriptHash, packageHash,
               scriptRequest, packageRequest, lastError, updatedAt, steps[] }
StepEvent    { at, step, result, note }
Approval     { shortId, kind: script|package, contentId, state, pinnedHash, targets[],
               createdAt, decidedAt, decidedBy, decidedVia: web|telegram, preview }
PublishJob   { contentId, account, platform, state, attempts, runAt, nextAttemptAt,
               lastError, remoteUrl }
Trend        { title, source, url, seenAt, score, expiresAt }
PlanSlot     { week, slot, issueNumber, state }
Role         { id, kind: hermes|code|model-role, modelRole, model, callsToday, errors7d }
Quota        { date, used, limit, byRole{} }
Account      { platform, name, connected, tokenExpiresAt, paused }
Proposal     { week, change, evidence, state }
```

`decidedVia` và `steps[]` chưa có trong code [Cần xây]; các trường còn lại lấy từ nguồn ở mục 7.

## 11. Bảo mật và truy cập

- Dashboard chỉ lắng nghe `127.0.0.1` theo mặc định (YC-12.6, NFR-07). Mở ra ngoài thì bắt buộc đăng
  nhập và đặt sau Cloudflare Access (thiết kế mục 10, Rủi ro chính).
- Một thương hiệu, **một người có quyền duyệt**; thành viên khác chỉ xem.
- UI không hiển thị, nhận hay ghi token, key, ID Telegram hay giá trị biến bí mật; chỉ tên biến.
- Mọi nội dung từ Internet và từ model hiển thị dạng văn bản thuần (không render HTML).
- Hành động đổi trạng thái (duyệt, từ chối, tạm dừng) ghi nhật ký: ai, cửa nào, lúc nào.

## 12. Ngoài phạm vi và chưa thiết kế

- **Ngoài phạm vi bản này:** nhiều thương hiệu (agency), kéo-thả Kanban, giao diện tối, TikTok,
  Facebook, ba chế độ duyệt Thủ công/Bán tự động/Tự động của YC-08 (hiện chỉ có Thủ công).
- **Chưa thiết kế:**
  - "Yêu cầu sửa" (gửi kịch bản về để viết lại, tối đa 2 vòng theo YC-08); Dispatcher chưa có luồng này.
  - Thay hoặc tạo lại từng cảnh (YC-08.7).
  - Trang chi tiết một lượt chạy với từng lời gọi model và token.
  - Thiết lập ban đầu (onboarding) của YC-13.1.
  - Thông báo trên trình duyệt.

## 13. Khả năng truy cập

- Dùng `<button>` thật, `<nav aria-label>`, `aria-current` cho menu, `aria-pressed` cho công tắc.
- Nút chỉ có icon có `aria-label`; icon trang trí dùng `aria-hidden`.
- Tương phản ≥ 4,5:1; trạng thái có nhãn chữ, không chỉ màu.
- Vùng bấm ≥ 44px; viền focus luôn thấy.
- Trình phát video có phụ đề; nút Từ chối có xác nhận bằng hộp thoại có tiêu đề.
- Dùng được ở chiều rộng điện thoại: menu nằm trên, lưới tự gộp, bảng cuộn trong khung.

## 14. Thứ tự xây khi có quyết định làm thật

Chỉ bắt đầu sau khi chạy thật end-to-end 3 Shorts (T036).

1. API chỉ đọc trên localhost trong Ops, đọc các SQLite có sẵn (Dispatcher, Approvals, hàng đợi đăng).
2. Trang Tổng quan, Dây chuyền, Hàng đợi đăng (chỉ xem).
3. Trang Duyệt chỉ xem, rồi cửa duyệt web theo mục 8 (đăng nhập, cùng kiểm tra, sửa tin Telegram).
4. Bộ đếm lượt model theo vai trò; trang Hạn mức và Nhân viên.
5. Trend & kế hoạch tuần, Playbook, Brand Profile, Kết nối tài khoản, Cài đặt.

## 15. Chưa kiểm chứng

| Điều | Đã xem ở đâu | Cách xác nhận |
|---|---|---|
| Hermes có API trả trạng thái và lịch sử phiên không; cổng 8642/9119 của bản 0.1 | Không thấy trong `infra/` hay tài liệu repo | Đọc tài liệu Hermes, thử trên server |
| Sửa tin nhắn Telegram của bot sau khi quyết trên web | Chưa có code `editMessageText` trong `approvals.py` | Thêm và test khi xây cửa web |
| Có thể đếm lượt model theo vai trò trong ngày | `content/llm.py` chỉ giới hạn theo lượt chạy | Thêm bộ đếm SQLite trong Ops |
