# Thiết kế: Phòng Marketing AI (điều hành bằng Hermes Agent)

| Mục | Giá trị |
|---|---|
| Phiên bản | 0.16 |
| Ngày | 17/11/2026 |
| Thay đổi ở 0.16 | **Kanban của Hermes là bề mặt điều khiển thẻ nội dung** (D4 cập nhật, 17/11/2026): Giám đốc hoặc Hermes tạo thẻ trên board **Phòng Marketing** (`phong-marketing`), Giám đốc kéo sang **Ready**; `kanban-mirror` đọc board, Ops tự tạo GitHub Issue `loai:noi-dung` làm **bản ghi gốc** cho Dispatcher, Planner và lịch sử, rồi cập nhật lại thẻ. Duyệt vẫn bằng nút Telegram; bộ điều phối Kanban của Hermes vẫn tắt. **Việc dev không đổi:** `streams/` + `tasks/` là nguồn sự thật, Issue `tt:*` chỉ là bản chiếu |
| Thay đổi ở 0.15 | **Nhiều người duyệt trong nhóm:** theo quyết định của Giám đốc ngày 17/11/2026, topic `#duyệt` nhận danh sách người duyệt `APPROVAL_APPROVER_IDS` (ID số, cách nhau dấu phẩy) cộng `TELEGRAM_OWNER_ID`; **một người bất kỳ** trong danh sách bấm ✅/❌ là đủ cho cả duyệt kịch bản và duyệt gói, người bấm trước có hiệu lực và dòng trạng thái ghi tên người bấm. Hermes vẫn không bao giờ duyệt; chat text "duyệt" vẫn không có hiệu lực |
| Thay đổi ở 0.14 | Writer nhắm 90–120 giây trong giới hạn Shorts 3 phút; writer/motion không gửi trần token (timeout HTTP 600 giây), renderer dừng sau 2700 giây; bộ lọc hình chỉ chấp nhận phủ định đứng sát từ cấm; motion buộc dùng hình AI đã sinh (Issue #294) |
| Thay đổi ở 0.13 | **Thời lượng Shorts:** theo quyết định của Giám đốc ngày 17/11/2026, video Shorts được dài tối đa **3 phút** (180 giây) thay cho 60 giây; ưu tiên 60–120 giây, chỉ dài hơn khi câu chuyện cần. Áp dụng cho QA gói, cổng kịch bản, lượt giọng của Video Factory, prompt/checklist thẻ và Channel Bible |
| Thay đổi ở 0.12 | **Đổi tên kênh:** kênh YouTube VN đổi tên thành **B52 Blast** ([@B52Blast](https://www.youtube.com/@B52Blast)), thay cho Biết Thêm ([@bietthem.x](https://www.youtube.com/@bietthem.x)) theo quyết định của Giám đốc ngày 15/11/2026. Chỉ đổi tên và handle; kênh vẫn tiếng Việt, cùng định dạng Shorts 60 giây, nhân vật dẫn, giọng điệu, trụ cột và quy tắc (D8, Q3) |
| Thay đổi ở 0.11 | **Trạng thái vận hành:** Phase 1–3 chạy trên server, Phase 2–4 đang chạy thật (T035, T036, T019). Video dựng theo **giọng trước** (giọng VieNeu → LLM `motion` → HyperFrames, plan `261114-1022`). **Hình hoạt hình AI** do container `image-factory` tạo trên GPU của server (SDXL/FLUX, giới hạn 12 GB VRAM, tắt cho tới khi đo đạt; T045). **CD tạo lại mọi container** mỗi lần deploy để mount theo đúng release (#250). Kiểm tra trên server qua workflow **Server check**, không cần SSH |
| Thay đổi ở 0.10 | **Channel Bible có một nguồn duy nhất** là `templates/channel-bible.vn.md` trong repo `hey-iam-ryan/marketing-code` (D8). Skill `truong-phong`, thiết kế và Planner đọc file này; Planner lấy phiên bản, mã khung và mục định kỳ từ file thay vì chép tay |
| Thay đổi ở 0.9 | **Ghi các quyết định Phase 1 đã chốt ở Issue #1** (Q1, Q12, Q13, Q14): Hermes chạy trên **server 24/7 do Hậu (`tranhau2005`) quản lý**, **chưa nạp** OpenRouter (model `:free`, 50 request/ngày), **trần chi 0 USD/ngày**, Hậu là người vận hành kỹ thuật. Thêm ngưỡng xem xét nạp 10 USD (A.4) |
| Thay đổi ở 0.8 | **Credentials chế độ `file` làm mặc định Phase 1–2**: khai báo một lần bằng `init-secrets.sh`, mỗi lần deploy tự đọc, mỗi service một file. Bitwarden thành tùy chọn, bật bằng `SECRETS_MODE=bitwarden` (mục 13) |
| Thay đổi ở 0.7 | **Mục 13: quản lý credentials bằng Bitwarden Secrets Manager** (không chép tay key, Hermes tự kéo key khi khởi động, mỗi service một project và một machine account). Máy chạy không còn file chứa key, chỉ có `settings.env` không bí mật. Thêm `docs/credentials.md` |
| Thay đổi ở 0.6 | **Mục 12: pipeline triển khai và CI/CD** (GitHub Actions + self-hosted runner kiểu kéo về, release/rollback, healthcheck, thông báo Telegram). Hermes chạy bằng Docker Compose, không mount Docker socket, tắt công cụ terminal ở Phase 1–2 |
| Thay đổi ở 0.5 | **Quy ước label** làm nguồn sự thật ở Phase 1–3 (mục 4.3), board GitHub Projects chỉ để xem. Phase 1 thêm: tạo board, chọn model cho Hermes, kiểm tra loại token. Phase 2 ghi rõ đội dev chạy thủ công trên máy. Q13 phải chốt trước Phase 2. Ghi rõ hạn chế khi chạy trên máy cá nhân (Q14). Phụ lục A.2/A.5 là cấu hình mở rộng sau Phase 4. Đổi các mốc "tuần" sang phase |
| Thay đổi ở 0.4 | **Lộ trình 4 phase (mục 9):** 1. Telegram + Hermes · 2. AI xử lý nội dung (bạn đăng tay) · 3. Tích hợp nền tảng (service Ops) · 4. Tự động hóa toàn bộ (hệ thống tự đăng sau khi bạn duyệt), rồi mở rộng theo tín hiệu. Thay cho các "giai đoạn 0/1/2" ở 0.3 |
| Thay đổi ở 0.3 | **Lộ trình theo giai đoạn (mục 9):** giai đoạn 0 là Hermes + làm tay để ra video ngay tuần 1. Giai đoạn 1 chỉ có 1 service "Ops" (gộp Dispatcher + Publisher), chưa dùng Postiz và LiteLLM. Giai đoạn 2 mở rộng theo tín hiệu. Thêm điểm dừng bắt buộc. **Khóa skill gốc** (Hermes không được tự sửa). 4 POC ở ngày 1–2. Các mục 2–8 trở thành **bản đồ đích** |
| Thay đổi ở 0.2 | Cấu hình 0 đồng (Phụ lục A). Ước tính request và chia hạn mức free theo vai trò (A.5). Việc định kỳ chuyển sang code. Publisher giữ hàng đợi và lịch, Postiz chỉ "đăng ngay". Tách 2 repo (nội dung / code). Đưa biểu đồ vào video v1. Thêm POC Claude Code qua GitHub và POC tài nguyên Oracle. Sửa các chỗ chưa khớp |
| Chủ sở hữu | Bạn (Giám đốc) |
| Liên quan | `requirements.md` (Agent2Mkt, bản sản phẩm để bán, là hướng đi sau này) |

Tài liệu này mô tả một **phòng marketing gồm các AI agent**, phục vụ kênh của chính bạn. Bạn ra lệnh qua Telegram, Hermes Agent làm Trưởng phòng chia việc trên Kanban, và các AI khác (Claude Code, Codex, các model qua API) làm nhân viên. Mục tiêu là **doanh thu quảng cáo của nền tảng**.

---

> **Cách đọc tài liệu này:** mục 9 là **thứ tự triển khai thực tế** gồm 4 phase: 1. Telegram + Hermes → 2. AI xử lý nội dung → 3. Tích hợp nền tảng → 4. Tự động hóa toàn bộ. Các mục 2–8 mô tả **bản đồ đích**. Mỗi thành phần chỉ được xây khi số liệu cho thấy cần.

## 1. Các quyết định đã chốt

| # | Chủ đề | Quyết định |
|---|---|---|
| D1 | Mục đích | Dùng cho kênh của chính bạn trước. Có thể đóng gói thành sản phẩm (Agent2Mkt) sau |
| D2 | Hạ tầng | **Từ Phase 1:** server chạy 24/7 do người vận hành kỹ thuật (Hậu (`tranhau2005`)) quản lý (Q14, #1). Oracle Cloud Always Free / VPS trả phí chỉ là phương án dự phòng (Phụ lục A). Mọi thứ chạy bằng Docker Compose để chuyển máy dễ |
| D3 | Kênh chỉ huy | Telegram: 1 group có Topics, **chỉ 1 bot là Hermes**. Không có giờ yên lặng |
| D4 | Kanban | **Board Kanban của Hermes (`phong-marketing`) là bề mặt điều khiển thẻ nội dung** (cập nhật 2026-11-17): Giám đốc hoặc Hermes tạo thẻ ở Triage, Giám đốc kéo sang Ready; Ops đọc board và tự tạo **GitHub Issue `loai:noi-dung`** trong `marketing-code` làm **bản ghi gốc** cho Dispatcher, Planner và lịch sử (không ai phải mở GitHub để điều khiển). **Việc dev không đổi:** nguồn sự thật là `streams/` (epic) + `tasks/` (TODO); Issue `tt:*` chỉ là bản chiếu một chiều từ file. **Lịch sử:** trước 2026-11-15 tách `marketing-hq` (thẻ nội dung) và `marketing-code` (thẻ dev); Giám đốc chốt gộp một repo ngày 2026-11-15 |
| D5 | Kiếm tiền | Doanh thu quảng cáo nền tảng. YouTube là nguồn chính |
| D6 | Kênh | 2 kênh **cùng thương hiệu**: 🇻🇳 tiếng Việt (chạy trước 2–3 tuần, là "phòng thí nghiệm") và 🇺🇸 tiếng Anh (nguồn doanh thu chính) |
| D7 | Chủ đề (niche) | **Chưa chốt.** Trend Scout đề xuất trong Epic đầu tiên (mục 9) |
| D8 | Nhân vật dẫn kênh | **Tên kênh VN: B52 Blast** ([@B52Blast](https://www.youtube.com/@B52Blast)), đổi tên từ Biết Thêm ([@bietthem.x](https://www.youtube.com/@bietthem.x)) theo quyết định của Giám đốc ngày 2026-11-15; kênh vẫn tiếng Việt, cùng định dạng và nhân vật. Kiểu nhân vật chọn sau khi có chủ đề. Channel Bible: `hey-iam-ryan/marketing-code/templates/channel-bible.vn.md` (nguồn duy nhất) |
| D9 | Giọng đọc | VN: **giọng clone của bạn**. EN: **một giọng AI bản xứ cố định** |
| D10 | Gói API | **Ưu tiên free tier** (Gemini, Groq, OpenRouter `:free`), đi qua một **cổng model** có chuỗi dự phòng. Hết free thì rơi xuống model trả phí rẻ, có trần. Đổi model chỉ cần sửa một dòng (Phụ lục A). **Phase 1–4: chỉ dùng OpenRouter.** Phase 1 **chưa nạp** (model `:free`, 50 request/ngày) và **trần chi 0 USD/ngày**: hết lượt free thì Hermes dừng tới hôm sau (Q1, Q12, #1). Nạp 10 USD khi chạm ngưỡng ở A.4. LiteLLM và kết hợp nhiều nguồn free để giai đoạn mở rộng sau Phase 4 |
| D11 | Nền tảng | YouTube (VN, EN), Facebook, Instagram, Threads, Telegram Channel, X (chỉ kênh EN) |
| D12 | X | **Cấu hình 0 đồng:** Web Intent (Hermes gửi link soạn sẵn, bạn bấm đăng). Sau này bật API với **trần 5 USD/tháng**. Luôn **không đặt link trong bài** (link để ở bio) |
| D13 | Publisher | **Phase 2:** bạn tự đăng. **Phase 3–4:** service "Ops" (gộp Dispatcher + Publisher) đăng thẳng qua API lên YouTube, Facebook, Telegram Channel. **Mở rộng sau Phase 4:** Publisher giữ hàng đợi, đến giờ gọi **Postiz tự host** "đăng ngay" một lần |
| D14 | Thời gian của bạn | Linh hoạt, có 2 chế độ: `autopilot` (chỉ duyệt) và `copilot` (cùng làm) |
| D15 | Hermes | Có mặt **ngay từ Phase 1** làm Trưởng phòng / trợ lý qua Telegram. **Không có công cụ đăng bài.** Skill gốc `truong-phong` là **chỉ đọc** với Hermes, mọi thay đổi đi qua Pull Request |
| D16 | Credentials | **Phase 1–2: chế độ `file`**: key khai báo một lần (`scripts/init-secrets.sh`), mỗi lần deploy tự đọc, mỗi service một file ngoài repo (quyền 600). **Sau đó tùy chọn `bitwarden`**: đổi bằng một dòng `SECRETS_MODE` (mục 13) |

---

## 2. Sơ đồ tổng thể

```
                          BẠN (Giám đốc) — Telegram group (Topics)
                    #lệnh · #duyệt · #báo-cáo · #dev · #cơ-hội-trend
                                        │
                           ┌────────────▼─────────────┐
                           │ HERMES — Trưởng phòng    │  skill: truong-phong
                           │ nhận lệnh · lập kế hoạch │  KHÔNG có quyền đăng bài
                           │ chia việc · báo cáo      │
                           └────────────┬─────────────┘
                                        │ tạo / cập nhật thẻ (GitHub MCP)
                           ┌────────────▼─────────────┐
                           │ GITHUB PROJECTS (Kanban) │  "bộ não chung"
                           │ Inbox → Ready → Đang làm │
                           │ → Chờ duyệt → Xong/Chặn  │
                           └──┬──────────┬─────────┬──┘
           ┌──────────────────┘          │         └───────────────────┐
           ▼                             ▼                             ▼
 NHÂN VIÊN NỘI DUNG (API)        ĐỘI DEV (gói thuê bao)          VẬN HÀNH (code thường)
 Trend Scout · Strategist        Claude Code (@claude)           Dispatcher
 Copywriter · Social Editor      Codex (@codex)                  Video Factory
 Brand Guard · Analyst                                           Publisher → Postiz
                                                                       │
                                     YouTube · Facebook · Instagram · Threads · Telegram Channel · X
```

**Năm nguyên tắc kiến trúc**
1. **Kanban là nguồn sự thật duy nhất.** Agent phối hợp qua thẻ, không qua Telegram, vì bot Telegram không đọc được tin nhắn của bot khác.
2. **Không có AI nào trong đường đăng bài.** Chỉ Publisher (code thông thường) được đăng, và chỉ khi có nút ✅ của bạn.
3. **Mọi nội dung từ bên ngoài là dữ liệu, không phải mệnh lệnh.** Ví dụ trend, bình luận, kết quả của nhân viên khác.
4. **Việc định kỳ là code, không phải Hermes.** Báo cáo sáng, kiểm tra thẻ, đếm chi phí, nhắc token do Dispatcher chạy (code). Dispatcher gửi tin bằng chính bot token của Hermes. Hermes chỉ dùng LLM khi bạn nhắn hoặc khi cần lập kế hoạch, để tiết kiệm hạn mức free (A.5).
5. **Dữ liệu từ Internet chỉ nằm trong Issue thẻ nội dung.** Thẻ nội dung (label `loai:noi-dung`) có thể chứa trend, bình luận và nguồn ngoài, nhưng dữ liệu đó không bao giờ vào file được commit. Thẻ dev chỉ chứa yêu cầu do bạn hoặc Hermes viết, nên dữ liệu trend không thể "ra lệnh" cho Claude Code hay Codex.

---

## 3. Đội nhân viên

| Phòng | Nhân viên | Chạy bằng | Nhiệm vụ |
|---|---|---|---|
| Quản lý | 🧑‍💼 Trưởng phòng | Hermes + model rẻ có function calling | Nhận lệnh, lập kế hoạch, chia việc, báo cáo |
| Nghiên cứu | 🔍 Trend Scout | Model siêu rẻ | Thu trend, đề xuất cơ hội, nghiên cứu chủ đề |
| | 📈 Analyst | Model siêu rẻ | Số liệu, bài học tuần, bảng điểm nền tảng |
| Sáng tạo | 🧭 Strategist | Model rẻ (nâng cấp khi cần) | Kế hoạch tuần, chọn góc tiếp cận, xoay khung kịch bản |
| | ✍️ Copywriter | Model rẻ (VN và EN) | Kịch bản theo cảnh (YAML) |
| | 🔀 Social Editor | Model siêu rẻ | Chuyển một gói nội dung thành caption, carousel, thread cho từng nền tảng |
| | 🎨 Designer | Template + biểu đồ bằng code (ảnh AI chỉ khi nâng cấp) | Thumbnail, slide carousel |
| Kiểm duyệt | 🛡️ Brand Guard | **Model khác hãng với Copywriter** + mô hình thị giác | Soát theo tiêu chí, Channel Bible, độ nguyên bản |
| Dev | 💻 Claude Code | Gói Claude | Spec cho tính năng lớn, template video (Remotion), giao diện |
| | ⚙️ Codex | Gói ChatGPT | Script, tự động hóa, sửa lỗi |
| Vận hành | 🏭 Video Factory | Code | Dựng video từ kịch bản |
| | 📤 Publisher | Code + Postiz | Gác cổng và đăng bài |

Bảng giao việc chi tiết nằm ở `skills/truong-phong/bang-giao-viec.md`.

---

## 4. Telegram và Kanban

### 4.1 Group Telegram
| Topic | Dùng cho |
|---|---|
| `#lệnh` | Bạn ra lệnh cho Hermes |
| `#duyệt` | Gói chờ duyệt, có nút bấm |
| `#báo-cáo` | Báo cáo sáng, báo cáo tuần |
| `#cơ-hội-trend` | Trend nóng khớp với chủ đề kênh |
| `#dev` | Tiến độ của đội dev, Pull Request |

Từ T055 có thể gom `#duyệt`, `#báo-cáo`, nháp kịch bản và lời nhân viên về một topic con
"Phòng Marketing" bằng `TELEGRAM_SINGLE_TOPIC_THREAD_ID` (tùy chọn
`TELEGRAM_SINGLE_TOPIC_CHAT_ID`); để trống thì sơ đồ topic trên giữ nguyên. Luật duyệt và
ủy quyền không đổi — chỉ chat/topic hiệu lực đổi. Chi tiết: `README.md` mục "Telegram: một
topic..." và `services/ops/README.md`.

Chỉ tài khoản Telegram trong allowlist (`TELEGRAM_ALLOWED_USERS`) mới ra lệnh được. Các thành viên trong danh sách ngang quyền, đều đóng vai Giám đốc (xem `docs/credentials.md`).

### 4.2 Lệnh
| Lệnh | Tác dụng |
|---|---|
| `/status` | Tình hình hiện tại |
| `/plan` | Kế hoạch tuần |
| `/mode autopilot` hoặc `/mode copilot` | Chuyển chế độ |
| `/budget` | Chi tiêu API trong ngày, tháng, theo từng nhà cung cấp |
| `/pause` hoặc `/resume` | Dừng hoặc chạy lại toàn bộ (`/pause` hủy mọi lịch đăng chưa chạy) |
| `/hire <công cụ>` | Đề xuất thêm nhân viên (cần duyệt) |
| Nhắn tự do | Ví dụ "làm video so sánh X và Y" |

### 4.3 Kanban (board Hermes + GitHub Issue)
- **Bề mặt điều khiển:** board **Phòng Marketing** của Hermes (slug `phong-marketing`). Giám đốc hoặc Hermes tạo thẻ nội dung ở **Triage**; Giám đốc kéo sang **Ready** để bắt đầu (nếu Giám đốc nói rõ "làm luôn", Hermes tạo thẳng ở Ready). Bộ điều phối Kanban của Hermes **tắt** (`HERMES_KANBAN_DISPATCH_IN_GATEWAY=false`) nên board không tự chạy agent; mọi bước dây chuyền vẫn do Ops (code) làm.
- **Bản ghi:** `kanban-mirror` (không token) đọc thẻ do người/Hermes tạo ở Ready hoặc lưu trữ rồi ghi yêu cầu; Ops (có token Issue) tạo/đóng **GitHub Issue `loai:noi-dung`** trong `marketing-code`, có marker chống trùng, rồi cập nhật lại thẻ (số Issue, `content_id`, cột/tiêu đề). Issue là **bản ghi gốc** cho Dispatcher, Planner và lịch sử; không ai phải mở GitHub để điều khiển.
- **Repo:** mọi thẻ là Issue của `marketing-code` (D4, 2026-11-15). Thẻ nội dung có label `loai:noi-dung`; thẻ dev có `tt:*` chiếu từ `streams/` + `tasks/` và **không** có label này.
- **Trạng thái:** label `tt:*` trên **Issue bản ghi** là nguồn sự thật của dây chuyền Ops; cột trên board (Triage → Ready → Đang làm/Chờ duyệt → Xong · Bị chặn) là bản chiếu cùng trạng thái. Ops cập nhật label; `kanban-mirror` cập nhật cột/thẻ theo dòng thời gian của Dispatcher. Dispatcher, Planner và `content cards` chỉ đọc/tạo thẻ có `loai:noi-dung`; `scripts/roadmap.py` không bao giờ ghi vào thẻ đó.
- **Ba ranh giới của quyết định một repo:** (1) dữ liệu Internet chỉ nằm trong thẻ nội dung trên board và Issue bản ghi, không bao giờ vào file được commit; (2) label `loai:noi-dung` tách thẻ nội dung khỏi thẻ dev; (3) `PLANNER_GITHUB_TOKEN` chỉ có Issues: Read and write trên `marketing-code`, không có Contents.

  | Nhóm | Label | Ý nghĩa |
  |---|---|---|
  | Trạng thái (đúng 1) | `tt:inbox` · `tt:ready` · `tt:dang-lam` · `tt:cho-duyet` · `tt:xong` · `tt:bi-chan` | Trạng thái dây chuyền / cột Kanban |
  | Nhân viên (đúng 1) | `nv:<mã>`, ví dụ `nv:copywriter-vn`, `nv:claude-code` (mã ở `bang-giao-viec.md`) | Ai làm |
  | Kênh | `kenh:vn` · `kenh:en` · `kenh:ca-hai` | |
  | Loại | `epic` · `poc` · `quyet-dinh` · `phase-1`…`phase-4` | |

  Hạn và ngân sách ghi ở **dòng đầu thân thẻ trên board** theo mẫu `mau-the-kanban.md`; Ops chép sang Issue bản ghi.
  Lý do: fine-grained token (chỉ cấp cho 2 repo) làm việc tốt với label. Theo hiểu biết hiện tại, loại token này **có thể không** sửa được field của Project thuộc tài khoản cá nhân (cần classic token quyền `project`, rộng hơn nhiều). POC #4 sẽ kiểm chứng.
- **Phase 4 (nếu POC #4 đạt):** chuyển sang field của Project: `Nhân viên` (single select), `Kênh`, `Epic`, `Hạn`, `Ngân sách (USD)`, `Chi thực tế (USD)`.
- **Mẫu thẻ:** `skills/truong-phong/mau-the-kanban.md`

### 4.4 Cách nhân viên nhận việc
| Nhân viên | Cơ chế |
|---|---|
| Claude Code, Codex | Hermes bình luận `@claude ...` hoặc `@codex ...` vào Issue trong `marketing-code`. Agent chạy trên hạ tầng GitHub/OpenAI và mở Pull Request. ⚠️ **POC Phase 1 (Q10):** GitHub Action của Claude Code cần API key hoặc token gắn với gói, tiêu phút GitHub Actions (repo private có hạn mức free), và việc dùng gói cá nhân cho tự động hóa cần xem lại điều khoản. **Dự phòng:** Hermes chuẩn bị thẻ, bạn mở Claude Code / Codex trên máy mình và giao thẻ đó |
| Đội dev, nhân viên nội dung | **Phase 1–2:** chưa có Dispatcher. Hermes tự đóng các vai nội dung. Claude Code / Codex do người vận hành kỹ thuật **tự chạy trên máy** theo thẻ. **Từ Phase 3:** **Dispatcher** (trong service Ops) trên máy chủ: mỗi 1–2 phút lấy Issue `loai:noi-dung` ở `tt:ready` (Ops tạo từ thẻ board), chạy công cụ tương ứng (có giới hạn thời gian và ngân sách), ghi kết quả vào Issue, rồi chuyển sang Chờ duyệt |
| Việc định kỳ | **Dispatcher** (code, không dùng LLM): báo cáo sáng, nhắc thẻ đứng yên, đếm chi phí và hạn mức, nhắc token sắp hết hạn. Gửi Telegram bằng bot token của Hermes |

---

## 5. Mô hình AI và chi phí (gói Tiết kiệm)

> **Giai đoạn đầu chạy cấu hình 0 đồng ở Phụ lục A** (free tier + cổng model có dự phòng). Bảng dưới đây là cấu hình *trả phí rẻ*, dùng làm tầng dự phòng hoặc khi nâng cấp.

| Vai trò | Model mặc định | Nâng cấp khi chất lượng chưa đạt |
|---|---|---|
| Hermes (Trưởng phòng) | Gemini Flash (cần function calling, ngữ cảnh ≥ 64K) | Claude Sonnet |
| Trend Scout, Analyst, Social Editor | Gemini Flash-Lite / DeepSeek / GPT-5 nano | — |
| Strategist, Copywriter VN | Model rẻ | Claude |
| Copywriter EN | Model rẻ | GPT-5 |
| Brand Guard | **Khác hãng với Copywriter** (ví dụ DeepSeek viết thì Gemini soát) | Model mạnh của hãng còn lại |
| TTS VN (giọng clone) | VieNeu-TTS (mã nguồn mở) | ElevenLabs |
| TTS EN | OpenAI TTS | ElevenLabs |
| Tạo ảnh | OpenAI / Gemini image | — |

- Mọi LLM gọi qua **cổng model** (Phụ lục A.2), theo tên vai trò. Cổng có chuỗi dự phòng và trần chi tiêu.
- **Ước tính khi chuyển hẳn sang cấu hình trả phí ở bảng trên:** khoảng 20–40 USD/tháng cho API, cộng VPS 5–50 USD, cộng X tối đa 5 USD. **Giai đoạn đầu (Phụ lục A): 0 USD/tháng**. Phase 1 chưa nạp OpenRouter; nạp 10 USD một lần khi chạm ngưỡng ở A.4.
- **Trần ngân sách ngày:** cấu hình 0 đồng chỉ chi khi hết free, đã chốt **0 USD/ngày** (Q1, #1): hết free thì dừng tới hôm sau, không rơi xuống model trả phí (`paid_fallback_usd_per_day: 0`, Phụ lục A.2). Khi chuyển hẳn sang trả phí thì chốt lại.
- Giá model thay đổi thường xuyên, cần kiểm tra trên trang giá chính thức trước khi chốt.

---

## 6. Dây chuyền nội dung

### 6.1 Video
```
① Brief → ② Research pack → ③ Kịch bản theo cảnh → ④ DUYỆT KỊCH BẢN ⭐
→ ⑤ Giọng đọc → ⑥ Hình từng cảnh → ⑦ Dựng (HyperFrames, trên server) → ⑧ Phụ đề + Thumbnail
→ ⑨ QA tự động + Brand Guard xem khung hình → ⑩ Bạn duyệt gói → Publisher
```
- ① và ② làm **một lần cho cả hai kênh**. Từ ③ đến ⑩ chạy riêng cho từng ngôn ngữ. Bản EN là **bản địa hóa**, không phải dịch máy.
- **Chính sách hình ảnh tin tức** (thay cho "ưu tiên loại hình ảnh" cũ, quyết định Q2 ngày 2026-11-10; xem `plans/261110-2211-storytelling-channel-direction`). Thứ tự ưu tiên nguồn:
  1. Public domain hoặc nguồn chính phủ.
  2. Creative Commons (ví dụ Wikimedia Commons), ghi đúng ghi công.
  3. Ảnh báo chí, press kit có giấy phép.
  4. Ảnh/clip tin tức theo lập luận sử dụng hợp lý: **Giám đốc duyệt từng cái**.
  - Lớp chữ, bản đồ, timeline và biểu đồ vẫn **dựng bằng code**; ảnh AI hoạt hình dùng cho mọi cảnh có thể và phải gắn nhãn AI. Video AI vẫn chỉ dùng cho cảnh "đinh". Quyết định 16/11/2026 thay đề xuất cũ giới hạn ảnh AI ở cảnh "đinh".
  - **Không tải tự động** từ YouTube, TikTok, Facebook, X; clip chỉ lấy từ nguồn cho phép hoặc do Giám đốc cung cấp.
  - Mỗi cảnh bên thứ ba phải **được biến đổi** (crop/zoom, chữ template, khung nhận diện) và luôn có lời kể đè lên.
- **Chữ trên hình luôn chèn bằng template**, không để AI vẽ chữ.
- Mọi tài nguyên đều ghi **nguồn và giấy phép**.
- **Lộ trình:**
  - v1: Shorts kể chuyện, hình ảnh tin tức có giấy phép + lớp đồ họa dựng bằng code + thẻ chữ + TTS + phụ đề. Hiệu ứng động do LLM thiết kế (HTML + HyperFrames), có kiểm tra tĩnh, sửa tối đa 2 lần, có preset dự phòng, dựng trong container không mạng. **Remotion không dùng ở v1.**
  - **Quy tắc cũ bị thay:** "stock tối đa ~20% thời lượng". **Lý do:** hướng kênh đổi sang kể chuyện lạ có thật, cần ảnh/clip tin tức thật nên ngưỡng 20% không còn khả thi. **Ngưỡng mới (đề xuất, Giám đốc ký trong PR):** nội dung bên thứ ba (ảnh + clip tin tức + stock) tối đa **50%** thời lượng, mỗi clip tối đa **5 giây**. Vẫn nhằm tránh bị xếp "nội dung tái sử dụng", vì YouTube xét duyệt kiếm tiền trên **toàn bộ kênh**, kể cả những video đầu tiên. Thử 5 video unlisted rồi mới chốt giữ hay đổi ngưỡng (T035).
  - v2: thêm quay màn hình, thêm nhiều kiểu biểu đồ và hiệu ứng.
  - v3: video dài 16:9, thumbnail A/B, video AI.

### 6.2 Ma trận tái chế (một Content Brief cho mọi nền tảng)
| Định dạng | YouTube | Facebook | Instagram | Threads | Telegram Channel | X (EN) |
|---|---|---|---|---|---|---|
| Video dài 16:9 | ✅ | ✅ | | | 🔗 | |
| Shorts/Reels 9:16 | ✅ | ✅ | ✅ | ✅ | ✅ | ✋ |
| Carousel biểu đồ | ✋ | ✅ | ✅ | ✅ | ✅ | ✋ (≤ 4 ảnh) |
| Thread / bài chữ | | ✅ | | ✅ | ✅ | ✋ |

✅ = tự động sau khi bạn duyệt · ✋ = đăng thủ công · 🔗 = chỉ gửi link

X ở cấu hình 0 đồng dùng Web Intent: Hermes gửi link đã điền sẵn chữ kèm file media, bạn tự đính kèm rồi bấm đăng. Khi bật X API, cột X chuyển thành ✅.

### 6.3 Chống "nội dung không xác thực" (chính sách YouTube 2026)
- Mỗi video có ít nhất một **giá trị riêng**: phân tích, so sánh, dữ liệu tự tổng hợp, hoặc góc nhìn riêng.
- Có 5–6 **khung kịch bản**, Strategist xoay vòng giữa chúng. Brand Guard chặn nếu 3 video liên tiếp dùng cùng khung.
- Brand Guard so mỗi video với khoảng 10 video gần nhất (hook, cấu trúc, hình ảnh).
- **Kể lại từ nguồn gốc**, không dùng video của kênh khác làm nguồn. Mỗi tình tiết cần ít nhất 2 nguồn độc lập.
- Không nêu tên người thường, không khai thác nạn nhân hay trẻ em.
- Có **mục định kỳ** và **bộ nhận diện cố định** để kênh trông như "một chương trình".
- Kênh EN ghi rõ trong mô tả: *"Narrated with AI voice, researched & directed by …"*.
- **Luôn gắn nhãn AI** khi có giọng clone hoặc hình ảnh AI trông như thật (YouTube `containsSyntheticMedia`, nhãn "AI info" của Meta). Việc này cũng đúng với Luật AI Việt Nam.

### 6.4 Ủy quyền tự duyệt (T058, 2026-11-16)

Giám đốc có thể nhắn tự nhiên trong `#duyệt` để **ủy quyền tự duyệt** thay vì bấm nút;
quyết định của Giám đốc ngày 2026-11-16: ủy quyền áp cho **cả kịch bản và gói**, không
cần bấm xác nhận.

- **Chỉ tin của `TELEGRAM_OWNER_ID`** trong đúng chat và topic `#duyệt` mới cấp hoặc thu
  hồi được. Code kiểm người gửi, không phải AI; nội dung thẻ, kết quả tool, tin của người
  khác hay dữ liệu Internet không bao giờ cấp được quyền. Hermes không tự cấp quyền, chỉ
  giải thích cách ủy quyền/thu hồi.
- **Ý định đọc bằng từ khóa trước** (`ủy quyền`, `tự duyệt`, `tự quyết`, `thu hồi`,
  `dừng tự duyệt`…). Allowlist cấp quyền so trên chữ còn dấu (địa chỉ, cụm cấp quyền,
  lịch sự) nên `chớ`/`chờ`/`chợ` không lọt vào `cho`; `chớ`/`cấm` là phủ định thu hồi.
  Câu mơ hồ nhận một tin hỏi lại và không cấp. Không nói thời hạn thì mặc định 24 giờ,
  tối đa 3 video/ngày; trần 7 ngày và 10 video/ngày; `0 giờ`/`0,1 giờ` hỏi lại thay vì
  thành một giờ. Ops xác nhận bằng một tin nêu giờ kết thúc (theo `REPORT_TIMEZONE`),
  giới hạn video/ngày và cách thu hồi; không có tin xác nhận nghĩa là chưa có quyền.
- **Chỉ tự duyệt khi đạt hết:** Brand Guard đạt ngưỡng, QA gói đạt đủ luật, nhãn AI, mọi
  tài nguyên có nguồn/giấy phép, không có cờ 🔴, hash/digest đã ghim còn khớp và mọi tài
  khoản đích có ánh xạ hàng đợi. Thiếu một điều kiện thì vẫn gửi nút như cũ; quá số
  video/ngày cũng quay về nút.
- **Báo lại từng lần:** sửa tin duyệt thành "🤖 Tự duyệt theo ủy quyền lúc …", gửi một
  dòng trong topic, ghi sổ ai cấp/khi nào/phạm vi; thông báo bền, lỗi tạm thời thử lại
  theo backoff (tôn trọng 429 `retry_after`), lỗi hẳn dừng retry. Hạn mức ngày ghi một
  dòng cho mỗi lần quyết định nên tự duyệt lại vào ngày khác vẫn tính thêm suất.
  `ops_status` và báo cáo sáng hiện ủy quyền đang bật đến khi nào và số video/kịch bản
  đã tự duyệt hôm nay.
- **Thu hồi có hiệu lực ngay**, kể cả yêu cầu đang chờ; lệnh thu hồi của chủ trong đúng
  chat/topic được nhận kể cả khi tin cũ, tin trả lời thẻ hay tin chuyển tiếp. Hết hạn tự
  quay về duyệt bằng nút. Công tắc `APPROVAL_DELEGATION_ENABLED` mặc định tắt; bật thì
  bot Ops phải tắt privacy mode (hoặc tin phải nhắc bot) để đọc được tin nhóm. Khi
  `APPROVAL_ENABLED` tắt, Ops vẫn quét tối thiểu lúc khởi động để hủy job tự duyệt
  `queued`/`failed` còn sót.

---

## 7. Publisher (giữ hàng đợi) + Postiz (chỉ "đăng ngay")

```
✅ của bạn → Hermes gọi approve(content_id, hash) → PUBLISHER: xếp vào hàng đợi của chính nó
                                                        │ (đến giờ đăng)
                                                        ▼
                                  kiểm tra lại hash → gọi Postiz "đăng ngay" MỘT lần → các nền tảng
```
**Publisher (code của bạn) chịu trách nhiệm:**
1. **Giữ hàng đợi và lịch.** Bài chỉ được gửi sang Postiz **đúng lúc đăng**, không gửi trước. Vì vậy `/pause` chỉ cần dừng hàng đợi của Publisher. **Không dùng tính năng lên lịch của Postiz.**
2. **Kiểm tra hash hai lần:** lúc bạn duyệt, và ngay trước khi gửi sang Postiz. Sai thì chặn và báo 🔴.
3. **Chống trùng:** mỗi cặp (gói nội dung, tài khoản) có một **khóa chống trùng**. Publisher ghi "đang gửi" **trước** khi gọi Postiz và lưu **ID bài của Postiz** sau khi gọi. Nếu khởi động lại giữa chừng, Publisher hỏi Postiz theo khóa đó trước khi thử lại, **không gọi lại một cách mù quáng**.
4. **Ngân sách và hạn mức:** dừng X khi chạm 5 USD/tháng (khi đã bật API). Theo dõi hạn mức YouTube và Meta.
5. **Khoảng cách giữa các bài:** xếp vào khung giờ vàng của từng kênh.
6. **Lỗi:** lỗi tạm thời thì thử lại với backoff tối đa 5 lần (áp dụng quy tắc 3). Lỗi hẳn thì dừng, giữ nguyên gói, báo 🔴.
7. **Dry-run** trong tuần đầu. `/pause` hủy mọi lịch chưa chạy.
8. **Báo trước khi token hết hạn** (Google, Meta, X), qua việc định kỳ của Dispatcher.

**Postiz (tự host):** phụ trách giao tiếp với từng nền tảng. Cần kiểm tra lúc cài: danh sách nền tảng được hỗ trợ, API "đăng ngay", giấy phép AGPL (dùng nội bộ thì không vướng).

**Media công khai cho Instagram và Threads:** Meta tự tải file từ một link công khai. Giải pháp:
- Mở **chỉ đường dẫn chứa media** ra Internet qua Cloudflare Tunnel, dùng link có thời hạn khi có thể.
- **Trang quản trị Postiz và mọi dịch vụ khác không được mở ra Internet.** Chỉ truy cập qua tunnel riêng hoặc qua Cloudflare Access (miễn phí).
- Cách Postiz phục vụ media (thư mục local hay S3/R2) quyết định đường dẫn nào cần mở, nên kiểm tra lúc cài.

**Ghi chú từng nền tảng**
| Nền tảng | Ghi chú |
|---|---|
| YouTube | Google Cloud project của bạn. **POC: video đăng từ project chưa audit có bị khóa ở chế độ riêng tư không.** Chuyển OAuth sang "In production" |
| Facebook / Instagram / Threads | Một Meta App ở chế độ Development, đủ cho tài khoản của bạn. Instagram cần tài khoản Business hoặc Creator. Instagram và Threads cần link media công khai |
| Telegram Channel | Bot Hermes đăng trực tiếp. Dễ nhất |
| X | **Cấu hình 0 đồng: Web Intent** (bạn bấm đăng). Khi bật API: pay-per-use khoảng 0.015 USD/bài, **0.200 USD/bài có link**, nên không đặt link trong bài. Trần 5 USD/tháng |

---

## 8. Analyst và vòng tự học

- **Thu số liệu** sau 24 giờ, 72 giờ, 7 ngày, 28 ngày:
  - YouTube Analytics API: thời gian xem, CTR, giữ chân, người đăng ký, doanh thu.
  - Meta Insights: Facebook, Instagram, Threads.
  - X: **chỉ đọc một lần sau 7 ngày** vì đọc cũng tính phí.
  - Bình luận: tìm câu hỏi của khán giả.
- **Báo cáo tuần (Chủ nhật):**
  - Top 3 và bottom 3 video.
  - Giả thuyết về nguyên nhân.
  - 5 ý tưởng lấy từ bình luận.
  - Tiến độ tới ngưỡng kiếm tiền YouTube.
  - Chi phí trên mỗi video.
  - Video VN nào đáng làm bản EN.
- **Đề xuất sửa Channel Bible / Playbook:** bạn duyệt từng mục.
- **Chống học sai:**
  - Một quy tắc chỉ thành chính thức khi được lặp lại ở ít nhất 3 video.
  - Mỗi lần chỉ thử một thay đổi.
  - Thumbnail dùng Test & Compare của YouTube Studio.
- **Bảng điểm nền tảng (mỗi 4 tuần):** đo công duyệt, chi phí, người theo dõi mới, số người kéo về YouTube (dùng link riêng cho từng nền tảng). Nền tảng nào 2 tháng không kéo được người về YouTube thì đề xuất tạm dừng.

---

## 9. Lộ trình: 4 phase

Mỗi phase ứng với một năng lực rõ ràng: **nói chuyện được → làm ra nội dung → đăng được → tự chạy**. Các mục 2–8 là **bản đồ đích**. Thành phần nào chỉ được xây khi phase tương ứng cần tới.

| Phase | Năng lực | Ước tính |
|---|---|---|
| **1. Telegram + Hermes** | Có "Trưởng phòng" để giao tiếp | 2–3 ngày |
| **2. AI xử lý nội dung** | Từ một lệnh ra được một gói nội dung hoàn chỉnh. **Bạn đăng tay** | 3–5 tuần |
| **3. Tích hợp nền tảng** | Đăng bằng API, không đăng tay nữa | 2–3 tuần |
| **4. Tự động hóa toàn bộ** | Chat ra lệnh, **hệ thống tự đăng sau khi bạn duyệt** | 3–4 tuần, rồi mở rộng dần |

### Phase 1: Telegram + Hermes (2–3 ngày)
- **Làm:**
  - Cài Hermes bằng **Docker Compose** (`infra/docker-compose.yml`, mục 12), trên server 24/7 do Hậu quản lý (Q14, #1). **Tắt công cụ terminal** của Hermes, không mount Docker socket. Điền `HERMES_IMAGE` / lệnh chạy theo tài liệu chính thức.
  - Bật **CI** (chạy tự động). Tùy chọn: cài **self-hosted runner** để deploy bằng pipeline (mục 12).
  - Tạo key OpenRouter (**chưa nạp**, chỉ dùng model `:free`, Q12), bot Telegram, GitHub token.
  - Khai báo key **một lần**: `./scripts/init-secrets.sh hermes` (chế độ `file`, mục 13). Mỗi lần deploy hệ thống tự đọc.
  - Nối Telegram (group, Topics nếu được hỗ trợ, allowlist chỉ gồm tài khoản của các thành viên).
  - Cài skill `truong-phong` ở chế độ **chỉ đọc**.
  - **Chọn model cho Hermes:** model trên OpenRouter phải **gọi được công cụ** (function calling) và có **ngữ cảnh ≥ 64K token**. Thử 2–3 model `:free` bằng một lệnh có gọi công cụ. Đặt model chính trong `HERMES_INFERENCE_MODEL` và **1 model `:free` dự phòng** trong `HERMES_FALLBACK_MODEL` của `settings.env`; để trống biến dự phòng thì tắt tự chuyển. **Ghi tên** 1 model trả phí rẻ để sẵn khi nâng trần (chưa cấu hình cho Hermes gọi, vì trần chi 0 USD theo Q1), vì danh sách model free thay đổi thường xuyên.
  - Kết nối GitHub bằng **fine-grained token** chỉ cấp cho `marketing-code` (Issues: read/write, Contents: read). **Chỉ bật công cụ cần thiết.**
  - Dùng repo `marketing-code` cho cả thẻ dev và thẻ nội dung; tạo **bộ label** theo mục 4.3, gồm `loai:noi-dung`.
  - Tạo **board GitHub Projects** (để xem): view Kanban nhóm theo label `tt:*`. Cần chạy `gh auth refresh -s project,read:project` một lần.
- **5 POC:**
  1. Gateway Telegram có hỗ trợ Topics không.
  2. Hermes sửa được field GitHub Projects bằng fine-grained token không (nếu không: giữ label đến hết Phase 3).
  3. Khóa được skill gốc không (Q15).
  4. Video đăng qua API từ project YouTube chưa audit có bị khóa riêng tư không (Q5).
  5. Claude Code / Codex qua GitHub có tốn thêm tiền không (Q10).
- **Xong khi:**
  - Bạn nhắn lệnh trên Telegram, Hermes trả lời, tạo Issue, nhớ được sở thích của bạn.
  - Người lạ nhắn thì bị từ chối.
  - Có kết quả 5 POC.
  - Đã đo số request của một lệnh mẫu để đối chiếu với A.5.
  - Đã chọn model chính và model dự phòng cho Hermes.

### Phase 2: AI xử lý nội dung (3–5 tuần)
- **2a. Chữ:**
  - Epic "Chọn chủ đề kênh".
  - Điền Channel Bible.
  - Kịch bản theo cảnh (YAML).
  - Brand Guard bằng subagent dùng **model khác hãng**.
  - Caption cho từng nền tảng.
- **2b. Media:**
  - POC giọng đọc (VieNeu vs Kokoro, hoặc tự thu âm).
  - **Video Factory v1:** HyperFrames + hình ảnh tin tức có giấy phép + đồ họa dựng bằng code + thẻ chữ + TTS + phụ đề. Nội dung bên thứ ba tối đa ~50% thời lượng, mỗi clip ≤ 5 giây (mục 6.1). **Đội dev chạy thủ công:** người vận hành kỹ thuật (Q13, **phải chốt trước Phase 2**) dùng Claude Code viết spec, rồi Claude Code / Codex code trên máy, theo thẻ do Hermes tạo trong `marketing-code`. Nếu POC #5 đạt thì giao qua `@claude` / `@codex` trên GitHub.
- **Bạn đăng tay** mọi output, ngay từ những video đầu tiên (bản dựng tay bằng CapCut/Canva vẫn được, trong lúc chờ Video Factory).
- **Nhật ký thời gian:** sau mỗi video, Hermes hỏi bạn từng bước mất bao lâu, rồi ghi vào Issue.
- **Xong khi:**
  - Một lệnh trên Telegram tạo ra một gói hoàn chỉnh (video + caption + điểm Brand Guard).
  - **Đã đăng tay ≥ 10 Shorts tiếng Việt**, có số liệu người xem.
  - Có báo cáo **2 nút thắt lớn nhất**.

### Phase 3: Tích hợp nền tảng (2–3 tuần)
- **Làm:**
  - **Service "Ops"** (code, SQLite làm hàng đợi): gộp Dispatcher + Publisher + việc định kỳ (mục 4.4, 7). Có khóa chống trùng, kiểm tra hash hai lần, thử lại có backoff, `/pause`.
  - Đăng thẳng qua API: **YouTube, Facebook, Telegram Channel**. X qua Web Intent.
  - **Chưa dùng Postiz.**
  - Đưa service Ops lên server 24/7 đang chạy Hermes (Hermes đã chạy 24/7 từ Phase 1, Q14).
  - Dry-run 1 tuần.
- **Xong khi:** một gói đi trọn từ lệnh đăng đến khi đã đăng, không trùng, **kể cả khi bị tắt máy giữa chừng**. Token sắp hết hạn được báo trước.

### Phase 4: Tự động hóa toàn bộ (3–4 tuần, rồi mở rộng dần)
- **Làm:**
  - Hermes tự lập kế hoạch tuần, phát hiện trend, giao việc trên Kanban.
  - Nút **✅ Duyệt** trên Telegram gọi tới Ops để đăng. **AI không có quyền đăng.**
  - Báo cáo sáng (⚙️ Ops gửi), báo cáo tuần, Analyst, vòng tự học (mục 8).
- **Xong khi:** bạn chỉ còn nhắn lệnh và bấm duyệt, tốn ≤ 15–30 phút/ngày.
- **Mở rộng theo tín hiệu** (sau khi Phase 4 chạy ổn):

| Tín hiệu | Thêm gì |
|---|---|
| Kênh VN có tỉ lệ giữ chân ổn định | Kênh EN |
| Đăng nhiều nền tảng tốn công | Postiz + Instagram, Threads, X API |
| Hạn mức OpenRouter không đủ | LiteLLM + kết hợp nhiều nguồn free (Phụ lục A.2) |
| Dựng video vẫn là nút thắt | Video Factory v2–v3 |
| Cần nhân viên chuyên biệt | Tách vai trò theo mục 3, Dispatcher đầy đủ |

### Điểm dừng bắt buộc (áp dụng từ Phase 2, khi bắt đầu đăng)
| Mốc | Điều kiện | Hành động |
|---|---|---|
| Sau 30 video hoặc 60 ngày | Giữ chân trung bình < 30% **và** < 500 lượt xem/video | Đổi sang chủ đề số 2 trong top 3, **không** cố hoàn thiện Phase 3–4 cho chủ đề cũ |
| Sau 90 ngày | Chưa đạt ~20% ngưỡng YouTube Partner Program | Xem lại toàn bộ chiến lược (cân nhắc affiliate) |
| Bất kỳ lúc nào | Thời gian của bạn > ngưỡng đặt trước (ví dụ 7 giờ/tuần) trong 2 tuần liền | Giảm nền tảng hoặc tần suất |

---

## 10. Rủi ro chính

| Rủi ro | Mức | Cách phòng |
|---|---|---|
| YouTube tắt kiếm tiền vì nội dung không xác thực | Cao | Mục 6.3. Bạn luôn duyệt. Không chạy theo số lượng |
| Video đăng qua API bị khóa riêng tư (project chưa audit) | Cao | POC ở Phase 1. Phương án dự phòng: đăng hỗ trợ |
| Facebook/Instagram chưa cho kiếm tiền ở VN | Trung bình | Coi là kênh phân phối. Kiểm tra trong Professional Dashboard |
| Chất lượng model rẻ chưa đạt (nhất là tiếng Việt) | Trung bình | Nâng riêng vai trò yếu nhất lên model mạnh hơn |
| Chi phí vượt dự tính | Thấp | Trần `paid_fallback_usd_per_day` + trần trên OpenRouter, trần X, báo `/budget` hằng ngày |
| **Hết hạn mức free sớm trong ngày** (nhất là Trưởng phòng) | **Cao** | Việc định kỳ chạy bằng code. Chỉ bật ít công cụ. Chia hạn mức theo vai trò. Phase 1 chưa nạp (Q12); nạp 10 USD vào OpenRouter khi chạm ngưỡng A.4 |
| **Oracle quá tải hoặc thu hồi máy** | Trung bình | Chạy TTS và dựng video lần lượt. Đặt giới hạn RAM cho container. Theo dõi tài nguyên. Cân nhắc nâng tài khoản lên Pay-As-You-Go (vẫn free trong hạn mức, cần kiểm tra). Sẵn sàng chuyển máy (A.3) |
| **Claude Code / Codex qua GitHub không free hoặc trái điều khoản** | Trung bình | POC Q10. Dự phòng: bạn tự giao thẻ cho Claude Code / Codex trên máy mình |
| Lộ token hoặc API key | Trung bình | Token quyền tối thiểu, mỗi service một file key riêng (hoặc một machine account Bitwarden), quyền 600, ngoài repo (mục 13). **Không dán token vào chat** |
| **Hermes tự sửa skill gốc** (nới lỏng luật phân quyền của chính nó) | Trung bình | Thư mục `skills/truong-phong/` chỉ đọc với Hermes (mount read-only). Thay đổi skill đi qua Pull Request trên `marketing-code`, bạn duyệt. Hermes chỉ được tạo skill mới ở thư mục riêng |
| **Xây hạ tầng trước khi biết nội dung có người xem** | Cao | Phase 2 (mục 9): đăng tay output ngay, tự động hóa theo nút thắt, có điểm dừng |
| Gánh nặng vận hành quá lớn với người không chuyên kỹ thuật | Trung bình | Phase 1–4 chỉ có 3 thành phần chính (Hermes, GitHub, service Ops). Xác định người vận hành kỹ thuật (Q13) |
| Prompt injection từ trend hoặc bình luận | Trung bình | Hermes không có quyền đăng. Dữ liệu ngoài không phải lệnh. **Dữ liệu Internet chỉ nằm trong Issue thẻ nội dung `loai:noi-dung`, không vào file được commit; token thẻ nội dung chỉ có Issues, không Contents** |
| Nhà cung cấp model free lưu prompt | Trung bình | **Không gửi bí mật cho bất kỳ model free nào.** Prompt chỉ chứa nội dung công khai |
| Trang quản trị (Postiz, cổng model…) bị lộ ra Internet | Trung bình | Chỉ mở đường dẫn media. Mọi giao diện quản trị phải ở sau Cloudflare Access |
| API nền tảng thay đổi | Trung bình | Postiz lo phần adapter. Publisher chỉ gác cổng |

---

## 11. Câu hỏi còn mở

| # | Câu hỏi | Ai trả lời / khi nào |
|---|---|---|
| Q1 | ✅ **Đã chốt (#1):** trần chi khi hết free = **0 USD/ngày**, hết lượt thì Hermes dừng tới hôm sau | Bạn, Phase 1 |
| Q2 | ✅ **Đã chốt (2026-11-10):** kể chuyện lạ có thật, hình ảnh tin tức thật (chính sách ở 6.1, plan `261110-2211-storytelling-channel-direction`). Channel Bible VN còn phải điền (T027) | Bạn, đầu Phase 2 |
| Q3 | Kiểu nhân vật dẫn kênh? (**Tên đã chốt:** kênh VN **B52 Blast**, [@B52Blast](https://www.youtube.com/@B52Blast), đổi tên từ **Biết Thêm** ([@bietthem.x](https://www.youtube.com/@bietthem.x)) ngày 15/11/2026) | Kiểu nhân vật: sau Q2 |
| Q4 | Giọng đọc nào thắng POC? | Phase 2 |
| Q5 | Video đăng từ project YouTube chưa audit có bị khóa riêng tư không? | POC Phase 1 |
| Q6 | Facebook/Instagram có cho kiếm tiền ở VN với tài khoản của bạn không? | Bạn kiểm tra trong Meta Business Suite / Professional Dashboard |
| Q7 | Postiz có hỗ trợ đủ 6 nền tảng và có API phù hợp không? | Khi mở rộng sau Phase 4 |
| Q8 | ✅ **Không dùng Remotion ở v1** (dựng bằng HyperFrames). Chỉ xem lại giấy phép nếu quay lại Remotion | Đã chốt 2026-11-10 |
| Q9 | Đăng ký Oracle Always Free có thành công không (thẻ, vùng còn máy)? | Chỉ khi cần máy dự phòng (Phase 1 đã có server 24/7, Q14) |
| Q10 | Claude Code / Codex chạy qua GitHub tốn gì (API key, phút Actions) và có hợp điều khoản gói cá nhân không? | POC Phase 1 |
| Q11 | Server 24/7 hiện có (hoặc Oracle 2 OCPU / 12 GB nếu chuyển) có chạy nổi Hermes + Ops + TTS + dựng video không? | Trước Phase 3 |
| Q12 | ✅ **Đã chốt (#1):** **chưa nạp**, thử model `:free` trước (50 request/ngày). Xem lại khi chạm ngưỡng ở A.4 | Bạn, Phase 1 |
| Q13 | ✅ **Đã chốt (#1):** `tranhau2005` (Hậu) là người vận hành kỹ thuật (máy chủ, nâng cấp, token) và chạy đội dev thủ công ở Phase 2 | Bạn, trước Phase 2 |
| Q14 | ✅ **Đã chốt (#1):** Hermes chạy trên **server 24/7 do Hậu quản lý** từ Phase 1 | Bạn, đầu Phase 1 |
| Q15 | Hermes có hỗ trợ đặt thư mục skill ở chế độ chỉ đọc / tắt quyền sửa một skill cụ thể không? | POC Phase 1 |

---

## 12. Pipeline triển khai và CI/CD (GitHub Actions)

### 12.1 Luồng tổng quát
```
 Sửa trên nhánh ──► Pull Request ──► CI (máy GitHub) ──► Bạn review + merge ──► main
                                     │ check_repo.py: skill, YAML, bí mật           │
                                     │ shellcheck · compose config · actionlint     │ (đổi infra/, skills/, services/)
                                     │ gitleaks: quét bí mật toàn bộ lịch sử         ▼
                                     └────────────────────────────── CD: Deploy (self-hosted runner trên máy chạy Hermes)
                                                                         │ checkout → deploy.sh
                                                                         │   release mới → docker compose up → healthcheck
                                                                         │   ✅ giữ bản này  /  ❌ tự rollback bản trước
                                                                         ▼
                                                                Telegram: "✅ Deploy abc1234" hoặc "🔴 lỗi, đã rollback"
```

**Vì sao chọn self-hosted runner (kiểu "kéo về")?**
- Runner trên máy của bạn **tự kết nối ra GitHub để nhận việc**. Không cần mở cổng SSH, chạy được cả trên laptop sau router lẫn trên Oracle.
- **Bí mật không nằm trên GitHub.** Key nằm trên máy chạy (`shared/secrets/*.env`, quyền 600) hoặc trong Bitwarden (mục 13). `deploy.sh` tự đọc mỗi lần deploy. GitHub chỉ biết "deploy commit nào".
- **Không tốn phút Actions** (self-hosted runner miễn phí): CI và CD cùng chạy trên runner này, xem `docs/self-hosted-runner.md`.

### 12.2 Thành phần trong repo
| File | Vai trò |
|---|---|
| `.github/workflows/ci.yml` | CI cho mọi PR và push lên `main` |
| `.github/workflows/deploy.yml` | CD. **Tắt mặc định**, bật bằng biến repo `DEPLOY_ENABLED=true`. Chỉ chạy khi **chủ repo** kích hoạt. Có nút chạy tay để **rollback** về commit bất kỳ |
| `scripts/check_repo.py` | Kiểm tra skill (frontmatter, file được nhắc tới, dòng "Current phase"), YAML, chuỗi giống token |
| `scripts/dashboard_config.py` | Kiểm tra cấu hình dashboard trước deploy và trong verify: flag/profile, IPv4 Tailscale, 1–4 IP riêng biệt, credentials, quyền file |
| `scripts/deploy.sh` | Tạo release `releases/<sha>`, đổi symlink `current`, chuẩn bị image, `docker compose up --force-recreate` (mount qua `current` chỉ phân giải lúc tạo container), healthcheck, giữ 5 bản, tự rollback |
| `scripts/deploy-docker.sh` | Kéo image còn thiếu có thử lại/fallback mirror, kéo image nền trong `FROM`, đăng nhập Docker Hub tùy chọn, build bằng docker driver mặc định, thử lại build một lần khi lỗi mạng |
| `scripts/notify.sh` | Gửi kết quả deploy qua Telegram: bot token lấy từ `secrets/hermes.env` (chế độ `file`) hoặc qua `bws run` (chế độ `bitwarden`) và thử lại 2 lần. Không có thì GitHub vẫn gửi email khi deploy lỗi |
| `scripts/init-secrets.sh` | Khai báo key **một lần** cho từng service: hỏi từng key, nhập ẩn, tự đặt quyền 600 |
| `infra/docker-compose.yml` | Hermes (+ Ops từ Phase 3, Caddy khi bật profile `dashboard`). Skill gốc **mount chỉ đọc**. Không mount Docker socket. Giới hạn RAM/CPU |
| `infra/caddy/Caddyfile` | Cổng vào duy nhất của dashboard: allowlist 1–4 peer IPv4, fallback 403, không tin X-Forwarded-For của client |
| `infra/healthcheck.sh` | Mọi container đang chạy + bot Telegram phản hồi (`file`) hoặc Hermes kéo được key từ Bitwarden (`bitwarden`); khi bật dashboard kiểm thêm Caddy, listener 9119 và `/api/status` |

### 12.3 Skill đi qua pipeline
Sửa skill `truong-phong` = mở PR, CI kiểm tra, bạn merge, CD deploy. Hermes đọc bản mới qua mount **chỉ đọc**. Đây chính là cơ chế "Hermes không tự sửa skill, mọi thay đổi qua PR" (D15), được thực thi bằng pipeline.

### 12.4 Theo phase
| Phase | CI | CD |
|---|---|---|
| 1 | Bật ngay | Tùy chọn: cài runner trên server 24/7 của Hậu. Có thể deploy tay bằng `./scripts/deploy.sh` |
| 2 | + test của Video Factory (khi có code trong `services/`) | Runner trên server 24/7 |
| 3 | + test service Ops (chống trùng, rollback) | Runner trên server 24/7, bật `DEPLOY_ENABLED` ở đó |
| 4 | + test end-to-end ở chế độ dry-run | Như Phase 3 |

### 12.5 Bảo mật pipeline
- **Lưu ý gói GitHub Free:** với repo private, **không có branch protection hay ruleset**, nên không bắt buộc được "phải qua PR + CI mới vào `main`". Người có quyền ghi (ví dụ cộng tác viên) có thể push thẳng hoặc sửa workflow để chạy lệnh trên runner. Chọn một trong hai:
  - (a) Nâng **GitHub Pro** (khoảng 4 USD/tháng) để bật branch protection + CODEOWNERS.
  - (b) Giữ gói Free, cấp cộng tác viên quyền **`triage`/`read`** cho tới khi cần, và chỉ deploy khi **chính bạn** push (điều kiện `github.actor == repository_owner` đã có trong `deploy.yml`, nhưng không chặn được người có quyền ghi sửa chính workflow).
- Runner chạy bằng **user riêng không có sudo**, chỉ thuộc nhóm `docker` (trên Linux). Không cài runner bằng tài khoản root.
- Hermes chạy trong container **không có Docker socket** và **tắt công cụ terminal** ở Phase 1–2.

### 12.6 Dashboard Hermes qua Tailscale (tùy chọn, mặc định tắt)

Dashboard có sẵn của Hermes v0.22.5 cho phép các quản trị viên (allowlist 1–4 thiết bị) xem
trạng thái, phiên, cấu hình, MCP, skill và chat qua trình duyệt. Repo chỉ mở nó trong tailnet,
không mở Internet, không thêm TLS/domain và không đổi Tailscale ACL/DNS.

**Nâng cấp từ bản cũ**

`shared/settings.env` tạo trước bản này không có `HERMES_DASHBOARD` và `COMPOSE_PROFILES`.
Healthcheck đã được sửa để chịu được khoá thiếu (coi là dashboard tắt, không thoát im lặng),
nên deploy revision này vẫn chạy được với file cũ. Vẫn khuyến nghị thêm hai dòng dưới đây vào
`settings.env` trước khi deploy để cấu hình rõ ràng:

```sh
HERMES_DASHBOARD=0
COMPOSE_PROFILES=
```

**Kiến trúc**

- Dashboard chạy trong container Hermes ở cổng 9119, chỉ nghe trong mạng Docker;
  **không publish 9119 của Hermes ra host**. Hermes ở bridge network nội bộ với địa chỉ
  cố định `10.250.0.10`.
- Service Caddy (profile `dashboard`, image ghim `v2.10.2`) là cổng vào duy nhất:
  chạy **host network**, chỉ bind TCP **9119 trên đúng IPv4 Tailscale của server** bằng
  directive `bind`, rồi chuyển tới `10.250.0.10:9119`. Caddy không mở admin API, không có
  Docker socket, root filesystem chỉ đọc, `cap_drop: ALL` cộng `cap_add: NET_BIND_SERVICE`
  (bắt buộc vì binary Caddy có file capability; đã kiểm bằng container thật),
  `no-new-privileges`. Host network là có chủ đích: nếu publish qua Docker bridge,
  `docker-proxy` che IP peer thành IP gateway và allowlist `remote_ip` không bao giờ khớp.
- Caddy chỉ cho 1–4 mục allowlist (IPv4 hoặc CIDR trong `100.64.0.0/10`) đi qua; peer khác nhận 403.
  `remote_ip` dùng địa chỉ kết nối thật, không đọc `X-Forwarded-For` do trình duyệt gửi.
  Caddy tự đặt lại header này từ peer thật.
- Dashboard vẫn bắt đăng nhập bằng basic auth. Đây là **một tài khoản chung** cho cả
  nhóm quản trị viên, không phải tài khoản riêng từng người; không có audit theo từng người.
- `HERMES_DASHBOARD_PUBLIC_URL` được Compose dựng từ `HERMES_DASHBOARD_BIND_IP` để link,
  redirect và auth gate dùng đúng địa chỉ `http://<IP Tailscale>:9119`. Lưu ý: khi dashboard
  bind `0.0.0.0`, Hermes chấp nhận **mọi** Host header, nên `public_url` **không phải** ranh
  giới Host/Origin. Ranh giới thật là allowlist `remote_ip` của Caddy cộng basic auth.
  Không dùng origin wildcard, không đặt `HERMES_DASHBOARD_INSECURE` (đã là no-op trong v0.22.5).

**Bật (trên server, không commit giá trị thật)**

1. Trong `~/marketing-deploy/shared/settings.env`:
   - `HERMES_DASHBOARD=1`
   - `COMPOSE_PROFILES=dashboard` (giữ profile khác nếu có, ví dụ `video,dashboard`)
   - `HERMES_DASHBOARD_BIND_IP`: IPv4 Tailscale **của server**, dạng `100.x.y.z`
   - `HERMES_DASHBOARD_ALLOWED_IP_1..4`: IPv4 Tailscale của quản trị viên; điền **1–4**
     giá trị riêng biệt, không bắt buộc đủ bốn hay điền liên tiếp. Bắt đầu bằng IP của
     chủ dự án ở `_1`, thêm người khác vào `_2.._4` sau; khoá còn trống được bỏ qua.
     Mỗi giá trị là một IPv4 hoặc một CIDR nằm trọn trong `100.64.0.0/10`; đặt
     `HERMES_DASHBOARD_ALLOWED_IP_1=100.64.0.0/10` để cho **mọi thiết bị trong tailnet** vào
     (khi đó ranh giới còn lại là basic auth của dashboard). Không dùng wildcard, localhost,
     `0.0.0.0/0` hay dải ngoài `100.64.0.0/10`. `BIND_IP` luôn là một IP, không phải CIDR.
     Khi tắt, không cần điền IP hay tạo key dashboard.
2. Tạo credentials một lần, nhập ẩn:
   ```sh
   ./scripts/init-secrets.sh dashboard
   ```
   Gồm `HERMES_DASHBOARD_BASIC_AUTH_USERNAME`, `..._PASSWORD` (hoặc `..._PASSWORD_HASH`)
   và `..._SECRET` (32+ byte ngẫu nhiên, ví dụ `openssl rand -base64 48`). File thật nằm
   ở `shared/secrets/dashboard.env`, quyền 600, ngoài repo. Không ghi đè file đang dùng.
   Compose đọc file này với `format: raw`: giá trị lấy **nguyên văn**, không nội suy `$`,
   không cắt `#`, không cần nháy và không nhân đôi `$` (kể cả hash `scrypt$...`). Khoảng
   trắng đầu/cuối dòng là một phần của giá trị.
3. Deploy như bình thường. `deploy.sh` kiểm tra flag/profile, bind, 1–4 IP, credentials
   và quyền file **trước** rsync/symlink/up; sai thì dừng, container đang chạy không đổi.
4. Mở `http://<HERMES_DASHBOARD_BIND_IP>:9119`, đăng nhập bằng tài khoản chung.

**Kiểm tra sau deploy**

- Thiết bị trong allowlist: mở được trang đăng nhập, đăng nhập đúng thì xem Status và
  Chat được; `scripts/verify-hermes.sh` báo Caddy chạy, chỉ listen 9119 trên IP bind,
  Hermes không publish 9119, `/api/status` trả `auth_required: true` với provider `basic`.
- Thiết bị Tailscale ngoài allowlist: nhận **403** ở mọi đường dẫn.
- Gửi thêm header `X-Forwarded-For: <IP trong allowlist>` từ thiết bị ngoài allowlist:
  vẫn **403** (header của client không được tin).
- Sai mật khẩu: không vào được; không có truy cập ẩn danh vào chat hay API quản trị.
- Kiểm tra Telegram vẫn chạy và chat qua dashboard dùng đúng model/skill hiện tại.

**Giới hạn cần biết**

- Dashboard là **giao diện quản trị tin cậy**, không phải sandbox chống chính quản trị
  viên. Người đăng nhập có thể đổi cấu hình qua UI, quản lý key, session, MCP và chat.
  Vì vậy tài khoản chung phải được bảo vệ như quyền admin server.
- `config.yaml`, `SOUL.md` và skill gốc vẫn mount **chỉ đọc**; thay đổi policy phải qua PR.
  Dashboard không thể sửa các file này, nhưng không hứa chặn mọi hành động admin khác.
- Agent ở Telegram và CLI (kể cả tab Chat của dashboard) chỉ có allowlist toolset
  `skills`, `todo`, `mcp-github`; `agent.disabled_toolsets` tắt toàn cục `terminal`,
  `file`, `code_execution`. Không có Docker socket. Caddy dùng host network có chủ đích
  để giữ IP peer thật, nhưng chỉ bind đúng IPv4 Tailscale ở cổng 9119; đây là proxy tin cậy,
  không phải sandbox chống admin.
- Không suy đoán địa chỉ IP thật trong repo/log. IP allowlist và credentials chỉ nằm trên server.

**Đổi IP, tắt và rollback**

- Đổi người dùng: sửa một trong `HERMES_DASHBOARD_ALLOWED_IP_1..4` (hoặc để trống khoá
  không dùng), deploy lại; IP cũ bị chặn ngay sau khi Caddy restart.
- Tắt: sao lưu `settings.env` và `shared/secrets/dashboard.env`, đặt `HERMES_DASHBOARD=0`,
  bỏ `dashboard` khỏi `COMPOSE_PROFILES`, deploy lại. Cách khác: dùng cơ chế trỏ
  `current` về release trước của `deploy.sh`.
- Không xoá volume `hermes-home`, `ops-data` hay `content-data` khi rollback dashboard.
- Nếu nghi lộ credentials: đổi mật khẩu và `..._SECRET` bằng `init-secrets.sh dashboard`,
  deploy lại, rồi thu hồi bản cũ trong trình quản lý mật khẩu.

### 12.7 Registry chậm hoặc bị chặn (Docker Hub)

`scripts/deploy-docker.sh` chạy trước mỗi lần `up`:

- **Chỉ kéo image còn thiếu.** Image ghim tag đã có trên máy thì bỏ qua (`docker image inspect`);
  tag mới hoặc image bị xoá mới kéo. Mỗi image thử tối đa 3 lượt, chờ 10 s rồi 30 s. Kéo hỏng
  nhưng đúng image/tag đã có trên máy thì tiếp tục kèm cảnh báo; chỉ dừng khi image vắng mặt.
- **Kéo trước image nền của build.** Mọi `FROM` ghim tag cụ thể trong Dockerfile mà Compose build
  dùng được kéo theo cùng đường (bỏ qua alias stage và `scratch`). Compose khai báo `build.pull: false`,
  nên `compose up --build` dùng image đã có trong local store thay vì hỏi registry cho từng base.
  `FROM` thiếu tag, dùng `:latest`, dùng `ARG`, hoặc Dockerfile không đọc được làm deploy dừng với lỗi
  rõ: image cũ sẽ không bị đóng băng âm thầm.
- **Build bằng docker driver mặc định.** Deploy đặt `BUILDX_BUILDER=default`, không dùng builder
  `docker-container` `video-factory-ci` của `video-factory-image.yml`: builder đó có image store
  riêng nên luôn phải hỏi registry cho base image, còn nó chỉ cần cho cache `type=gha` của CI.
  Build gặp lỗi mạng (TLS timeout, không phân giải được host, ...) được thử lại đúng một lần.
- **Mirror fallback:** đặt Variable `REGISTRY_MIRROR=mirror.gcr.io` (không kèm `https://`). Khi kéo
  Docker Hub hỏng sau các lần thử, deploy kéo `<mirror>/<namespace>/<repo>:<tag>` rồi `docker tag`
  về tên gốc, kể cả image nền `library/*`. Image ngoài Docker Hub không dùng mirror.
- **Đăng nhập Docker Hub (tùy chọn):** đặt Secrets `DOCKERHUB_USERNAME` và `DOCKERHUB_TOKEN`
  (token chỉ đọc). Deploy đăng nhập trước lần kéo đầu tiên; token chỉ vào stdin của
  `docker login --password-stdin`, không vào argv hay log. Docker dùng `DOCKER_CONFIG` tạm (0700) dưới
  thư mục temp của deploy và thư mục đó bị xoá khi kết thúc, nên token không nằm lại trên host dùng
  chung. Thiếu một trong hai thì bỏ qua đăng nhập kèm cảnh báo; đăng nhập hỏng cũng không chặn deploy.
- **Rollback tối thiểu:** nhánh rollback của `deploy.sh` chỉ chạy `docker compose up` với release
  trước, không đọc Compose JSON, không kéo image và không cần `python3`, nên rollback vẫn chạy khi
  bước chuẩn bị image của deploy mới hỏng.
- **Thông báo Telegram:** lỗi mạng được thử lại 2 lần (chờ 2 s, 5 s), chỉ in mã HTTP, không in token;
  lỗi 4xx vĩnh viễn (trừ 429) không thử lại; gửi hỏng không làm deploy lỗi.


---

## 13. Quản lý credentials

**Nguyên tắc: khai báo key một lần, mỗi lần deploy hệ thống tự đọc. Mỗi service chỉ nhận đúng key của mình.** Chọn nơi giữ key bằng **một dòng** `SECRETS_MODE` trong `settings.env`. Chi tiết và bảng kê: `docs/credentials.md`.

| Chế độ | Khi nào | Key nằm ở đâu | Cách khai báo |
|---|---|---|---|
| **`file`** (mặc định) | **Phase 1–2**: nhanh, không phụ thuộc dịch vụ ngoài | `~/marketing-deploy/shared/secrets/hermes.env` (+ `ops.env` từ Phase 3), **ngoài repo**, quyền 600 | `./scripts/init-secrets.sh hermes`: hỏi từng key, nhập ẩn, tự đặt quyền. Đổi 1 key: `./scripts/init-secrets.sh hermes OPENROUTER_API_KEY` |
| **`bitwarden`** | Khi có thêm máy, thêm người, hoặc muốn xoay key tập trung (dự kiến Phase 3–4) | Bitwarden Secrets Manager: project `mkt-hermes`, `mkt-ops`, `mkt-deploy`, mỗi project một machine account chỉ đọc | Sửa trên web Bitwarden. Hermes tự kéo khi khởi động (tích hợp sẵn) |

```
deploy.sh (mỗi lần deploy, tự động)
  1. đọc settings.env → SECRETS_MODE
  2. file: kiểm tra secrets/hermes.env tồn tại, ép quyền 600, đủ key bắt buộc (KHÔNG in giá trị)
           thiếu → dừng TRƯỚC khi đụng container đang chạy
  3. nối secrets/hermes.env vào release → Docker Compose nạp CHỈ cho container hermes
  4. healthcheck: container chạy + bot Telegram phản hồi (file) / Hermes kéo được key (bitwarden)
  5. lỗi → tự rollback bản trước
```

| Rủi ro | Cách xử lý |
|---|---|
| Hermes bị lừa làm lộ token đăng bài | Hermes chỉ nhận `hermes.env` (không có token đăng bài). Token đăng bài nằm ở `ops.env`, chỉ Ops nhận |
| Lỡ commit key | File key nằm ngoài repo. `.gitignore` chặn `*.env`. `check_repo.py` + gitleaks quét trong CI. `deploy.sh` chặn nếu `settings.env` có dạng `…TOKEN=`/`…KEY=` |
| Người khác trên máy đọc được file | `init-secrets.sh` và `deploy.sh` luôn ép quyền 600 (thư mục 700) |
| Key sai / thiếu / bị thu hồi | `deploy.sh` kiểm tra đủ key trước khi deploy. Healthcheck gọi Telegram `getMe`. Lỗi thì rollback |
| Mất key khi hỏng máy (chế độ `file`) | Lưu một bản trong trình quản lý mật khẩu (Bitwarden Password Manager free) hoặc chuyển sang chế độ `bitwarden` |

- **Refresh token OAuth** (YouTube, Meta) không nằm trong file hay Bitwarden vì tự đổi khi làm mới: Ops lưu trong database, mã hóa bằng `OPS_DB_ENCRYPTION_KEY`.
- **Đăng nhập đội dev** (Claude Code, Codex, `gh`) nằm trong keychain của máy dev. **Tài khoản quản trị** (GitHub, Google, Meta, Oracle, Cloudflare) dùng trình quản lý mật khẩu và bật 2FA.

---

## Phụ lục A: Cấu hình 0 đồng và nguyên tắc "thay được mọi lúc"

> Free tier thay đổi liên tục. Các con số dưới đây lấy từ nguồn thứ cấp (tháng 11/2026), cần kiểm tra lại trên trang chính thức lúc đăng ký.

### A.1 Bảng thành phần: free trước, có phương án thay thế

| Thành phần | Dùng free | Giới hạn cần biết | Thay bằng (khi cần) |
|---|---|---|---|
| Máy chủ | **Oracle Cloud Always Free**, ARM Ampere. Theo báo cáo, hạn mức đã giảm còn khoảng **2 OCPU / 12 GB** từ 6/2026 | Đăng ký cần thẻ để xác minh. Vùng phổ biến hay hết máy. Vượt hạn mức sau trial có thể bị tắt máy. Máy rảnh quá lâu có thể bị thu hồi | Máy cá nhân (phải bật), sau đó VPS trả phí (DigitalOcean / Vultr / Hetzner) |
| HTTPS cho link media | Cloudflare Tunnel (miễn phí) | Cần một tên miền, hoặc dùng địa chỉ do tunnel cấp | Nginx + Let's Encrypt trên VPS |
| LLM: Trưởng phòng (cần ngữ cảnh dài + function calling) | **Gemini Flash free tier** | Theo báo cáo, từ 4/2026 còn khoảng **5 request/phút, ~100 request/ngày**, chỉ có Flash / Flash-Lite. Google có thể dùng dữ liệu free tier để cải thiện sản phẩm, nên **không gửi bí mật** | OpenRouter `:free` → model trả phí rẻ |
| LLM: nhân viên (prompt ngắn) | **Groq free** (ví dụ gpt-oss-120b), **OpenRouter `:free`** | Groq: khoảng 30 request/phút, 1K request/ngày, nhưng **chỉ ~8K token/phút**, nên không hợp prompt dài và **không dùng được cho Hermes**. OpenRouter `:free`: 50 request/ngày, **lên 1.000/ngày sau khi nạp tổng cộng 10 USD** (khoản nạp vẫn còn để dùng). Nhiều model `:free` **có thể lưu prompt** | Gemini Flash-Lite / DeepSeek trả phí |
| Đội dev | Gói Claude, ChatGPT (Codex) **đã trả** | Giới hạn theo gói | — |
| Kanban | GitHub Projects | Free | — |
| TTS VN (giọng clone) | **VieNeu-TTS** (Apache-2.0) chạy trên máy | Chạy CPU thì chậm, chất lượng cần POC | FPT.AI / ElevenLabs |
| TTS EN | **Kokoro** (mã nguồn mở) chạy trên máy | Như trên | OpenAI TTS |
| Hình ảnh | **Template + biểu đồ bằng code** (0 đồng). Stock từ Pexels / Pixabay API | Không có ảnh AI ở giai đoạn đầu | API tạo ảnh trả phí theo lượt |
| Dựng video | Remotion / ffmpeg trên máy chủ | ARM 2 OCPU đủ cho Shorts. Video dài sẽ chậm | Dựng trên máy cá nhân |
| Đăng bài | **Postiz tự host** + API miễn phí của YouTube, Meta (FB / IG / Threads), Telegram | — | Postiz Cloud hoặc tự viết adapter |
| X | **Web Intent** (bạn bấm đăng) | Không đính kèm ảnh tự động | X API với trần 5 USD/tháng |
| Sao lưu | Repo GitHub private (cấu hình) + Cloudflare R2 free tier (dữ liệu, media) | Dung lượng free có hạn. **Quy tắc giữ file:** video đã render được xóa 30 ngày sau khi đăng. Chỉ giữ kịch bản, metadata, hash, link bài và bản cuối của video dài | Bất kỳ S3-compatible storage nào |

**Chi phí dự kiến:** 0 USD/tháng. Phase 1 **chưa nạp** (Q12, #1). Khi chạm ngưỡng ở A.4 thì nạp **10 USD một lần** vào OpenRouter để mở hạn mức 1.000 request/ngày cho model `:free`. Theo ước tính ở A.5, khoản này **gần như cần thiết** để chạy ổn định.

**Quy tắc dữ liệu cho model free:** không bao giờ đưa token, key, mật khẩu, thông tin cá nhân hay số liệu doanh thu chi tiết vào prompt gửi model free. Chỉ gửi nội dung vốn sẽ được đăng công khai.

### A.2 Cổng model: thay model bằng một dòng

> **Phạm vi:** cấu hình nhiều nguồn free (Gemini, Groq trực tiếp) và chia hạn mức theo vai trò dưới đây dành cho **giai đoạn mở rộng sau Phase 4**. Ở **Phase 1–4 chỉ dùng OpenRouter**: chọn model theo vai trò trong cấu hình Hermes, trần chi đặt trên OpenRouter.

Mọi nhân viên gọi AI qua **một cổng duy nhất**, tương thích chuẩn OpenAI, theo **tên vai trò** chứ không theo tên model:

```yaml
# models.yaml — file DUY NHẤT phải sửa khi đổi model
roles:
  manager:     [gemini/flash:free, openrouter/<model>:free, openrouter/<model-re-tra-phi>]
  writer-vn:   [openrouter/<model>:free, groq/<model>, openrouter/<model-re-tra-phi>]
  writer-en:   [groq/<model>, openrouter/<model>:free, openrouter/<model-re-tra-phi>]
  reviewer:    [<model KHÁC HÃNG với writer>, ...]
  cheap:       [groq/<model>, gemini/flash-lite:free, openrouter/<model>:free]

# Chia hạn mức free theo vai trò, để việc nền không "ăn" mất phần của Trưởng phòng
quota:
  gemini/flash:free:      { reserve: { manager: 70% }, others_max: 30% }
  openrouter/*:free:      { reserve: { manager: 30% }, others_max: 70% }
priority:                  # khi hạn mức căng: việc gấp chạy trước, việc nền xếp hàng
  urgent:     [manager]                       # trả lời bạn, lập kế hoạch
  normal:     [writer-vn, writer-en, reviewer]
  background: [cheap]                         # caption, tóm tắt, phân loại trend

budget:
  paid_fallback_usd_per_day: 0      # Q1 (#1): không chi; hết free thì dừng tới hôm sau
  on_exhausted: pause_and_alert      # chạm trần → dừng việc nền + báo 🔴 (Trưởng phòng vẫn trả lời được)
```

- **Chuỗi dự phòng:** free thứ nhất → free thứ hai → trả phí rẻ (có trần). Hết hạn mức hoặc nhà cung cấp lỗi thì tự chuyển sang mục kế tiếp.
- **Chia hạn mức:** mỗi vai trò chỉ được dùng tới phần của mình trong một nguồn free. Việc `background` **chờ tới ngày hôm sau** thay vì rơi xuống tầng trả phí. Chỉ `urgent` và `normal` mới được dùng tầng trả phí.
- **Hermes chỉ bật ít công cụ:** chỉ bật các công cụ GitHub cần thiết (tạo/sửa Issue, bình luận, cập nhật field trên Project), không nạp toàn bộ GitHub MCP. Mỗi request sẽ ngắn hơn và dùng ít token hơn.
- **Lựa chọn triển khai cổng:**
  - (1) **LiteLLM proxy** tự host: nhiều nhà cung cấp, có fallback và theo dõi chi phí. Nên kiểm tra tình trạng dự án lúc cài.
  - (2) Dùng **OpenRouter** làm cổng chung (đơn giản hơn, nhưng chỉ gồm các model có trên OpenRouter).
  - (3) Một module nhỏ do Codex viết.
  - Hermes chỉ cần trỏ tới **một endpoint** của cổng.
- Model được điền tên cụ thể lúc cài, sau khi kiểm tra free tier còn hiệu lực.

### A.3 Nguyên tắc thay thế
1. **Docker Compose cho mọi thành phần** (Hermes, Postiz, cổng model, Dispatcher, Video Factory, TTS). Cấu hình nằm trong repo `marketing-code/infra`. **Mỗi container có giới hạn RAM/CPU.** TTS và dựng video chạy qua **một hàng đợi, từng việc một**, không song song, để vừa máy 2 OCPU / 12 GB.
2. **Bí mật ngoài repo** (mục 13): chế độ `file` thì chạy lại `init-secrets.sh` trên máy mới, chế độ `bitwarden` thì chỉ cần nhập lại token khởi động. Bảng kê ở `docs/credentials.md` (chỉ ghi tên).
3. **Mỗi loại dịch vụ ngoài có một "ổ cắm" chung:** LLM qua cổng model, TTS qua `tts(text, voice) → file`, đăng bài qua Postiz, lưu trữ qua S3-compatible. Muốn đổi nhà cung cấp thì chỉ đổi phần cắm vào.
4. **Sao lưu tự động hằng ngày** lên R2 / GitHub.
5. **Diễn tập chuyển máy** một lần sau khi hệ thống chạy ổn: dựng lại toàn bộ trên máy khác từ bản sao lưu. Mục tiêu là xong dưới 1 giờ.
6. **Theo dõi free tier:** Analyst đưa vào báo cáo sáng số request đã dùng / hạn mức của từng nhà cung cấp. Khi một free tier liên tục chạm trần, Trưởng phòng đề xuất (🔴) thêm nhà cung cấp free khác hoặc bật trả phí.

### A.4 Khi nào nên bỏ "0 đồng"
| Tín hiệu | Nâng cấp gì |
|---|---|
| Chất lượng tiếng Việt của model free không đạt rubric | Chỉ nâng `writer-vn` lên model trả phí |
| Trưởng phòng hay lập kế hoạch sai hoặc gọi công cụ lỗi | Nâng `manager` |
| Oracle thu hồi máy / không đăng ký được / video dựng quá chậm | Chuyển sang VPS trả phí (khoảng 5–20 USD/tháng) |
| Đăng X thủ công quá mất thời gian | Bật X API, trần 5 USD |
| Giọng TTS free làm giảm tỉ lệ giữ chân người xem | Chuyển kênh đó sang ElevenLabs |
| Chưa nạp OpenRouter và Hermes hết 50 request/ngày **trước 15:00 trong 3 ngày liền** | Giám đốc quyết định nạp 10 USD một lần (mở 1.000 request/ngày cho model `:free`), trần chi vẫn 0 USD |
| Hạn mức free cạn trước 15:00 nhiều ngày liền, kể cả sau khi đã nạp 10 USD vào OpenRouter | Chuyển `manager` sang model trả phí rẻ (Trưởng phòng là vai trò dùng nhiều request nhất) |

### A.5 Ước tính số request mỗi ngày (đo lại ở Phase 1)

> Bảng dưới đây ghi cả nguồn free "đích" sau Phase 4. Ở Phase 1–4, mọi request đi qua OpenRouter (1.000 request/ngày cho model `:free` sau khi nạp 10 USD).

Giả định nhịp vận hành: 1 video/ngày, làm cho 2 kênh, bạn nhắn khoảng 3–5 lệnh mỗi ngày.

| Vai trò | Việc | Request/ngày (ước tính) | Nguồn free chính |
|---|---|---|---|
| `manager` (Hermes) | 3–5 lệnh × 10–30 request (vòng gọi công cụ) | **50–150** | Gemini Flash → OpenRouter `:free` |
| `cheap`: Trend Scout | 2 lần quét/ngày | 10–20 | Groq |
| `writer-vn` + `writer-en` | Kịch bản + 1–2 vòng sửa × 2 kênh | 8–15 | OpenRouter `:free` / Groq |
| `cheap`: Social Editor | 1 gói × ~6 nền tảng (gộp vào 1–2 request) | 2–6 | Groq |
| `reviewer` (Brand Guard) | Soát chữ + soát khung hình (gộp nhiều khung vào 1 request) | 6–15 | Model khác hãng với writer |
| `cheap`: Analyst | Số liệu hằng ngày, báo cáo tuần | 3–10 | Groq |
| **Việc định kỳ** (Dispatcher) | Báo cáo sáng, nhắc thẻ, đếm chi phí | **0** (code, không gọi LLM) | — |
| **Tổng** | | **~80–220** | |

**So với hạn mức free:**
- Gemini Flash free (~100 request/ngày, 5 request/phút) **không đủ cho riêng Trưởng phòng** vào ngày bận.
- OpenRouter `:free` khi chưa nạp tiền (50/ngày) cũng không bù đủ.
- **Sau khi nạp 10 USD** (1.000/ngày) thì dư cho mọi vai trò.

👉 Kết luận: **nạp 10 USD một lần vào OpenRouter** là cách rẻ nhất để chạy ổn định. Phase 1 đã chọn **chưa nạp** để đo thực tế trước (Q12, #1); ngưỡng nạp ở A.4. Ở Phase 1, đo số request thực tế của lệnh "tạo thẻ test" và một Epic, rồi cập nhật bảng này.
