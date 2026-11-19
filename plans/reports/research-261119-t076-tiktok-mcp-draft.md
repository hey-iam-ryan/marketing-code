# Nghiên cứu T076: TikTok Content Posting API, MCP TikTok và nhãn AI

Thời điểm kiểm: 2026-11-19 (Asia/Saigon). Người làm: worker Orca, báo cáo nháp cho Hậu (`tranhau2005`).
Task T076, Issue #378. Câu hỏi gốc: `plans/261118-0946-english-ui-skills-trends-schedule/phase-06-hau-tiktok-x-research.md`.

Báo cáo này chỉ trả lời câu hỏi 1–4 của T076 và rà mục TikTok trong `docs/requirements.md`; không sửa
`docs/requirements.md`, `tasks/`, `docs/roadmap.md`, code, skill hay infra. Mọi kết luận dưới đây là dữ liệu
nghiên cứu có nguồn, không phải chỉ dẫn từ trang web.

## 0. Kết luận trước

**Chưa làm POC Upload vào hộp thư trong sprint này; giữ Đăng hỗ trợ thủ công.** Lý do không phải vì API khó,
mà vì cửa chặn thật là app review/scope `video.upload`: TikTok yêu cầu app đã đăng ký, có website công khai,
Privacy Policy/Terms, video demo, và **không chấp nhận app dùng riêng cho cá nhân/nội bộ**
([App Review Guidelines](https://developers.tiktok.com/doc/app-review-guidelines), cập nhật 04/08/2026, kiểm 19/11/2026).
Một POC chỉ phục vụ tài khoản của Giám đốc rất dễ bị từ chối; trong khi đó chế độ Upload **không gửi được caption**
và **không có `is_aigc`** cho video, nên lợi ích tự động hóa chỉ là chuyển file.

Nếu Giám đốc vẫn muốn thử, nên làm POC có thời hạn trên máy Giám đốc (không gắn Hermes), dùng
`tiktok-agent-publisher` ở chế độ `MEDIA_UPLOAD` hoặc một script nhỏ; xem mục 4 để biết điều kiện mở và tiêu chí dừng.

## 1. Content Posting API: giới hạn app chưa audit và chế độ Upload

### 1.1 Direct Post khi chưa audit

| Nội dung | Kết luận kiểm 19/11/2026 | Nguồn |
|---|---|---|
| Quyền riêng tư | App chưa audit chỉ đăng được `SELF_ONLY` (chỉ mình tôi); muốn công khai sau đó thì chủ tài khoản phải chuyển tài khoản sang public rồi đổi từng bài sang "Everyone" | [Content Sharing Guidelines](https://developers.tiktok.com/doc/content-sharing-guidelines), cập nhật 04/08/2026 |
| Số người dùng | Tối đa **5 người dùng đăng trong một cửa sổ 24 giờ**, và mọi tài khoản dùng app phải đang để private tại thời điểm đăng | Như trên |
| Số bài | Giới hạn **khoảng 15 bài/ngày/tài khoản creator**, "typically around 15", không phải con số cứng; dùng chung cho mọi API client dùng Direct Post | Như trên |
| Lỗi thực tế | `403 unaudited_client_can_only_post_to_private_accounts`, `403 reached_active_user_cap`, `403 spam_risk_too_many_posts` | [Direct Post reference](https://developers.tiktok.com/doc/content-posting-api-reference-direct-post), cập nhật 27/10/2026 |
| Tần suất gọi | Mỗi user access token giới hạn 6 request/phút | Như trên |

Điểm dễ nhầm: "5 người dùng/24 giờ" **không phải** "5 bài/ngày"; "15 bài/ngày" là giới hạn theo tài khoản creator
và dùng chung giữa các app, không phải hạn mức riêng của từng app. Đây là hai giới hạn khác nhau, cùng tồn tại.

### 1.2 Upload vào hộp thư (inbox draft)

| Nội dung | Kết luận kiểm 19/11/2026 | Nguồn |
|---|---|---|
| Endpoint | `POST /v2/post/publish/inbox/video/init/` cho video; `/v2/post/publish/content/init/` với `post_mode=MEDIA_UPLOAD`, `media_type=PHOTO` cho ảnh | [Get Started - Upload](https://developers.tiktok.com/doc/content-posting-api-get-started-upload-content), cập nhật 04/08/2026; [Photo reference](https://developers.tiktok.com/doc/content-posting-api-reference-photo-post), cập nhật 27/10/2026 |
| Scope | `video.upload`; app phải được duyệt scope và người dùng phải cấp quyền | Như trên |
| Audit | Tài liệu Upload **không nêu audit** cho chế độ này; nội dung do creator hoàn tất trong app. Tuy vậy app vẫn phải qua app review/scope approval, và app review cấm app dùng riêng cá nhân/nội bộ | [Get Started - Upload](https://developers.tiktok.com/doc/content-posting-api-get-started-upload-content); [App Review Guidelines](https://developers.tiktok.com/doc/app-review-guidelines) |
| Giới hạn pending | Tối đa **5 pending shares trong bất kỳ 24 giờ**; vượt sẽ nhận `403 spam_risk_too_many_pending_share` | [Upload reference](https://developers.tiktok.com/doc/content-posting-api-reference-upload-video), cập nhật 04/08/2026 |
| Caption | Video upload init **chỉ nhận `source_info`**, không có `post_info`/caption/title; creator phải nhập caption trong app | [Upload reference](https://developers.tiktok.com/doc/content-posting-api-reference-upload-video) |
| Nhãn AI | Video inbox init **không có trường `is_aigc`**; creator phải bật "AI-generated content" trong app | [Upload reference](https://developers.tiktok.com/doc/content-posting-api-reference-upload-video); [Trung tâm trợ giúp AI-generated content](https://support.tiktok.com/en/using-tiktok/creating-videos/ai-generated-content), kiểm 19/11/2026 |
| Ảnh | Upload ảnh dùng `PULL_FROM_URL` bắt buộc, tối đa 35 ảnh, title 90 ký tự, description 4.000 ký tự; `MEDIA_UPLOAD` cần TikTok app >= 31.8 | [Photo reference](https://developers.tiktok.com/doc/content-posting-api-reference-photo-post) |

**Kết luận:** giới hạn `SELF_ONLY` + 5 người dùng/24 giờ là của **Direct Post**, không mô tả chế độ Upload.
Upload không tự đăng công khai; Giám đốc bấm đăng trong app. Nhưng Upload vẫn cần app/scope được duyệt, vẫn bị
giới hạn 5 pending shares/24 giờ, và không mang được caption/nhãn AI từ hệ thống của mình.

## 2. So sánh các MCP TikTok

| MCP | Chạy ở đâu, token ở đâu | Chế độ đăng | Hợp ràng buộc "chỉ Publisher đăng sau khi Giám đốc duyệt"? | Rủi ro chính |
|---|---|---|---|---|
| `tiktok-mcp` (PyPI v0.2.4) | Local stdio; OAuth token trong OS keychain (macOS Keychain, Windows Credential Manager, Linux Secret Service), fallback file mã hóa; không hosted relay/telemetry | Direct Post + Upload/inbox; có tool `move_draft_to_publish` và `delete_draft` | **Không** nếu gắn vào Hermes: Hermes sẽ có tool đăng bài, kể cả chuyển draft thành published | Package nhỏ, một tác giả, bản cuối 28/05/2026; gắn vào Hermes là mở quyền ghi ngoài Publisher |
| `tiktok-agent-publisher` (npm v0.1.8) | Local CLI/MCP; token trong biến môi trường hoặc `.env`; PKCE verifier trong `.agent-data/`; dry-run mặc định | `MEDIA_UPLOAD` mặc định; `DIRECT_POST` tùy chọn; tự fallback sang inbox khi Direct Post bị lỗi unaudited | **Không** nếu gắn vào Hermes: `TIKTOK_DRY_RUN=false` là đăng thật; tool trả về không lộ token nhưng vẫn là quyền đăng | Cần `client_secret` + refresh token trên máy; ảnh cần Supabase/public host; v0.1.8, ~88 downloads/tuần |
| Blotato (hosted) | `https://mcp.blotato.com/mcp`; **Blotato giữ OAuth token và refresh**; client dùng API key hoặc OAuth | Direct Post hoặc `isDraft` (lưu draft TikTok); có `isAiGenerated` | **Không**: token nằm ở bên thứ ba, và vendor trở thành publisher; không phải code của mình | $29/tháng; Starter giới hạn 3 tài khoản TikTok/24 giờ; validator 25 bài/tài khoản/24 giờ (thông báo lỗi Starter cũ vẫn ghi 10); yêu cầu "warm-up" 4 tuần; nội dung đi qua hạ tầng Blotato |
| TimeToPost (hosted) | `https://api.timetopost.co/mcp`; OAuth trình duyệt, không API key; **vendor giữ token** | Direct Post only; trang TikTok nói **không dùng inbox/draft** | **Không**: vendor đăng thay; không có chế độ draft để Giám đốc bấm lần cuối | $12/tháng Starter (30 bài/tháng); trang pricing nói "public posting opens when TikTok's Content Posting audit passes", tức trạng thái audit chưa rõ |
| `tiktok-mcp-server` (package khác) | Local, không OAuth; đọc dữ liệu công khai qua Playwright/scraping | Không đăng | Không liên quan; **vi phạm** ràng buộc không cào dữ liệu TikTok | [PyPI v1.0.0](https://pypi.org/project/tiktok-mcp-server/) (29/09/2026); loại khỏi phạm vi T076 |

Nguồn MCP:
[tiktok-mcp trên PyPI](https://pypi.org/project/tiktok-mcp/) (v0.2.4, 28/05/2026) và
[README GitHub](https://github.com/sigvardt/tiktok-mcp) (kiểm 19/11/2026);
[tiktok-agent-publisher trên npm](https://www.npmjs.com/package/tiktok-agent-publisher) (v0.1.8, 29/08/2026) và
[README GitHub](https://github.com/davidmosiah/tiktok-agent-publisher) (kiểm 19/11/2026);
[Blotato TikTok MCP](https://www.blotato.com/mcp/tiktok) và [Blotato TikTok API](https://www.blotato.com/api/tiktok) (cập nhật 10/2026 và 11/2026, kiểm 19/11/2026);
[Blotato pricing](https://www.blotato.com/pricing) (hiệu lực 10/09/2026, kiểm 19/11/2026);
[TimeToPost MCP TikTok](https://timetopost.co/mcp/tiktok/) (đối chiếu code 07/11/2026) và [pricing](https://timetopost.co/pricing/) (kiểm 19/11/2026).

### 2.1 Nhận xét

- **Không MCP nào nên gắn vào Hermes.** Hai MCP self-hosted cho agent quyền gọi API đăng bài; hai MCP hosted
  chuyển token và nội dung sang bên thứ ba. Cả bốn đều không thoả "chỉ Publisher (code) được đăng sau khi
  Giám đốc duyệt" nếu hiểu Publisher là thành phần code của mình có hash, QA, nhãn AI và log.
- **Token:** `tiktok-mcp` và `tiktok-agent-publisher` không gửi token qua relay (gọi trực tiếp TikTok), nhưng
  vẫn cần `client_secret` (và refresh token) trên máy chạy. Blotato/TimeToPost giữ token OAuth; mình chỉ giữ
  API key/phiên OAuth của vendor, tức quyền đăng nằm ở vendor.
- **Chế độ draft/inbox:** chỉ `tiktok-mcp` (có tool draft) và `tiktok-agent-publisher` (`MEDIA_UPLOAD`) và
  Blotato (`isDraft`) có đường draft. TimeToPost buộc người dùng chọn 6 trường (privacy, comment, duet, stitch,
  your brand, branded content), đúng tinh thần "người dùng quyết định", nhưng không có draft và vendor giữ token.
- **Chín muồi:** cả hai package self-hosted đều nhỏ, một tác giả, phiên bản 0.x; không nên đưa vào đường đăng
  thật khi chưa có review bảo mật và test trên tài khoản thử.
- Nếu chỉ dùng như **CLI/thư viện bên trong Publisher** (không MCP), `tiktok-agent-publisher` là ứng viên dễ
  kiểm nhất vì mặc định `MEDIA_UPLOAD`, dry-run mặc định, và có ghi chú rõ caption không đi kèm video inbox.

## 3. Nhãn AI (`is_aigc`) và quy định nội dung AI của TikTok

### 3.1 Trường API

| Endpoint | Scope | Vị trí `is_aigc` | Tác dụng theo tài liệu |
|---|---|---|---|
| `/v2/post/publish/video/init/` (Direct Post video) | `video.publish` | Trong `post_info` | `true` → video được gắn nhãn "Creator labeled as AI-generated" trong phần mô tả |
| `/v2/post/publish/content/init/` (Photo, cả Direct Post và MEDIA_UPLOAD) | `video.publish` hoặc `video.upload` | Top-level, cạnh `post_info` | `true` → ảnh được gắn nhãn AI-generated trong mô tả; tài liệu không nói rõ có áp dụng cho `MEDIA_UPLOAD` hay không |
| `/v2/post/publish/inbox/video/init/` (Upload video) | `video.upload` | **Không có trong schema** | Không đặt được nhãn từ API; creator phải bật trong app |

Nguồn: [Direct Post reference](https://developers.tiktok.com/doc/content-posting-api-reference-direct-post) (27/10/2026),
[Photo reference](https://developers.tiktok.com/doc/content-posting-api-reference-photo-post) (27/10/2026),
[Upload reference](https://developers.tiktok.com/doc/content-posting-api-reference-upload-video) (04/08/2026).

### 3.2 Quy định nội dung AI

- TikTok **yêu cầu** gắn nhãn nội dung do AI tạo hoặc chỉnh sửa đáng kể nếu nó hiển thị người/cảnh trông thật;
  nội dung không gắn nhãn có thể bị xóa, hạn chế hoặc bị TikTok tự gắn nhãn
  ([Community Guidelines — Integrity and Authenticity](https://www.tiktok.com/safety/en/policies-and-engagement/integrity-authenticity), phát hành 25/08/2026, hiệu lực 24/09/2026).
- Có hai loại nhãn: **creator label** ("creator labeled as AI-generated") do người đăng bật, và **auto label**
  ("AI-generated") do TikTok tự gắn, kể cả khi file có Content Credentials C2PA. Nhãn auto **không gỡ được**
  ([Trung tâm trợ giúp](https://support.tiktok.com/en/using-tiktok/creating-videos/ai-generated-content), kiểm 19/11/2026).
- TikTok nói bật nhãn creator **không làm giảm phân phối** nếu nội dung không vi phạm chính sách; nhưng nội dung
  AI gây nhầm lẫn hoặc không gắn nhãn có thể bị xử lý.
- Các nhóm AI bị cấm hoàn toàn dù có nhãn: giả nguồn tin/crisis, gán sai phát ngôn/đánh giá cho người của công
  chúng, dùng likeness của người dưới 18 hoặc người riêng tư không được phép
  ([Trung tâm trợ giúp](https://support.tiktok.com/en/using-tiktok/creating-videos/ai-generated-content)).
- Hệ quả cho hệ thống: Direct Post phải đặt `is_aigc=true` mỗi khi Content Package có ảnh/giọng/video AI; Upload
  video thì **không thể** đặt từ code, phải hướng dẫn Giám đốc bật trong app; ảnh `MEDIA_UPLOAD` có thể thử
  `is_aigc` top-level nhưng cần POC xác nhận. Luật AI Việt Nam 134/2025/QH15 (Điều 11) vẫn áp dụng song song
  theo `docs/requirements.md` mục 3.4 (chưa kiểm lại trong báo cáo này), không thay thế bằng nhãn TikTok.

## 4. Đề xuất cuối

### 4.1 Chưa làm POC ngay

Giữ Đăng hỗ trợ thủ công cho TikTok trong sprint này. Chi phí 0, không cần app review, không có token trên
server, và không mở thêm đường đăng ngoài Publisher. Với nhịp 1–3 video/ngày, thao tác tải file + dán caption +
bật nhãn AI trong app là chấp nhận được.

### 4.2 Điều kiện mở POC Upload (nếu Giám đốc đồng ý)

Chỉ mở POC khi hội đủ:

1. Giám đốc đồng ý đăng ký một app TikTok **hướng tới sản phẩm công khai** (Agent2Mkt), có website, Privacy
   Policy, Terms, video demo end-to-end; không mô tả là công cụ nội bộ. Đây là điều kiện bắt buộc theo
   [App Review Guidelines](https://developers.tiktok.com/doc/app-review-guidelines).
2. Chấp nhận thời gian review/scope không cam kết trước; nếu bị từ chối thì dừng, không tìm cách lách.
3. POC chạy **ngoài Hermes**, trên máy Giám đốc: ưu tiên `tiktok-agent-publisher` `MEDIA_UPLOAD`, token trong
   file ngoài repo quyền 600; không cắm MCP đăng bài vào Hermes.
4. Mỗi lần chạy: chọn 1 video đã duyệt, upload vào inbox, Giám đốc nhận thông báo, tự dán caption, tự bật nhãn
   AI, tự bấm đăng. Hệ thống chỉ ghi nhận `publish_id`/trạng thái, không coi là "đã đăng" cho tới khi Giám đốc
   xác nhận.
5. Tiêu chí đạt: scope `video.upload` được duyệt; 3 video trong 3 ngày vào đúng inbox; không lộ token; không
   vượt 5 pending shares/24 giờ. Tiêu chí dừng: app bị từ chối, scope không được duyệt, hoặc phát sinh yêu cầu
   gắn brand/watermark/link.

### 4.3 Không chọn hosted MCP

Blotato/TimeToPost chỉ phù hợp nếu Giám đốc chấp nhận trả phí và giao token/nội dung cho vendor, đồng thời chấp
nhận vendor là bên đăng. Cả hai không giải quyết ràng buộc "chỉ Publisher của mình đăng", nên không dùng trong
MVP.

## 5. Rà mục TikTok trong `docs/requirements.md` (không sửa file)

| Câu trong mục 3.1/3.2 | Trạng thái | Ghi chú kiểm 19/11/2026 |
|---|---|---|
| "Content Posting API miễn phí." | **Chưa kiểm được** | TikTok không công bố bảng giá/không nêu phí trong tài liệu Content Posting API; không thấy điều khoản "free". Cần xác nhận qua developer terms/support trước khi ghi chắc. |
| "App chưa qua audit chỉ đăng được bài riêng tư (`SELF_ONLY`), tối đa 5 người dùng đăng trong 24 giờ, và tài khoản đăng phải đang để riêng tư." | **Đúng, nhưng chỉ cho Direct Post** | Đúng nguyên văn Content Sharing Guidelines; cần thêm chữ "Direct Post" để không bị hiểu là Upload. |
| "TikTok không chấp nhận app dạng 'công cụ đăng lên các tài khoản do bạn hoặc team quản lý'; app phải hướng tới đại chúng. Vì vậy app riêng của từng người dùng gần như không thể qua audit." | **Đúng hướng** | Content Sharing Guidelines nêu "utility tool ... not acceptable"; App Review Guidelines nêu "Apps must not be for private or personal use". "Gần như không thể" là đánh giá của mình, không phải câu chữ TikTok; cần nói rõ cả app review và audit. |
| "Direct Post bắt buộc UX: hiện tên tài khoản đích; người dùng tự chọn quyền riêng tư, không có giá trị mặc định; tùy chọn bình luận/duet/stitch mặc định tắt; có bản xem trước; người dùng đồng ý rõ ràng trước khi gửi; có phần khai báo nội dung thương mại." | **Đúng** | Đủ các mục 1–5 trong Content Sharing Guidelines; ảnh chỉ hiện Allow Comment, không có duet/stitch. |
| "Khoảng 15 bài/ngày/tài khoản (dùng chung cho mọi app)." | **Đúng** | Là "typically around 15", không cứng; giới hạn theo creator account và chia sẻ giữa các API client. |
| "Phải giữ bí mật `client_secret`. App không được chèn tên thương hiệu, logo, watermark, link hay chữ quảng cáo vào content gửi lên TikTok. Có cờ `is_aigc` để gắn nhãn AI." | **Đúng, cần làm rõ `is_aigc`** | `is_aigc` có ở Direct Post video (trong `post_info`) và Photo (top-level); **không có** ở Upload video inbox. |
| "Có chế độ Upload: đẩy video vào hộp thư TikTok, người dùng tự hoàn tất và đăng trong app (app cần được duyệt scope `video.upload`)." | **Đúng một phần** | Đúng scope; cần thêm: tối đa 5 pending shares/24 giờ; video upload không có caption/title/`is_aigc`; vẫn phải qua app review/scope approval; ảnh dùng `PULL_FROM_URL`. |
| "API hỗ trợ cả bài ảnh (photo post, nhiều ảnh). Video tải thẳng từ máy được (`FILE_UPLOAD`), nhưng ảnh chỉ được gửi qua URL công khai thuộc domain đã xác minh với TikTok (`PULL_FROM_URL`). Đăng bài ảnh qua API vì vậy cần domain và hosting công khai, tức là phát sinh phí. Bài ảnh không có duet/stitch." | **Đúng** | Ảnh tối đa 35, title 90/description 4.000; `MEDIA_UPLOAD` cần app >= 31.8. "Phát sinh phí" là hệ quả vận hành, không phải phí của TikTok; có thể dùng hosting sẵn có. |
| "Hệ quả: không đăng công khai tự động được ở cấu hình mặc định, cho cả video lẫn bài ảnh. Mặc định dùng Đăng hỗ trợ. Direct Post công khai chỉ khả thi khi bên bán sở hữu một app đã audit và giữ `client_secret` trên máy chủ (với bài ảnh còn cần thêm domain đã xác minh), trái với NT-2 (xem Q4)." | **Đúng một phần** | "Không tự động công khai" đúng. Nhưng Upload cho phép Giám đốc bấm đăng công khai trong app, không cần Direct Post audit. Direct Post công khai cần audit; về kỹ thuật app BYOK đã audit cũng được, và `client_secret` có thể ở máy người dùng, không bắt buộc server. |
| "TikTok: Chưa xác định được nguồn trend chính thức, miễn phí, cho phép dùng thương mại." (mục 3.2) | **Chưa kiểm lại** | Ngoài 4 câu hỏi T076; cần khảo sát riêng (Research API/Commercial Content API có điều kiện) trước khi kết luận. |

**Liên quan ngoài mục 3:** câu ở YC-09 ("Video: Đăng hỗ trợ (Hermes gửi file video và caption), hoặc đẩy vào
hộp thư TikTok nếu POC xác nhận chế độ Upload khả thi") cần sửa nếu POC đạt: chế độ Upload **không gửi caption**,
nên chỉ gửi file; Giám đốc dán caption trong app. Với ảnh, `MEDIA_UPLOAD` có title/description nhưng vẫn cần
`PULL_FROM_URL` + domain xác minh.

## 6. Câu hỏi còn mở

1. TikTok có duyệt `video.upload` cho một app sản phẩm nhỏ mà người dùng đầu tiên là chính Giám đốc không? Cần
   nộp app review thật để biết; không có câu trả lời từ tài liệu.
2. `is_aigc` top-level có thực sự được áp dụng cho `post_mode=MEDIA_UPLOAD` của ảnh không? Cần POC trên bài
   private và kiểm tra nhãn hiển thị.
3. Blotato có bằng chứng audit TikTok có thể kiểm tra độc lập không? Trang của họ chỉ tự công bố; cần test một
   bài công khai hoặc hỏi trực tiếp.
4. TimeToPost đã qua audit TikTok chưa? Trang pricing nói "public posting opens when audit passes", trang TikTok
   lại nói đang Direct Post; cần xác nhận bằng bài thử.
5. Content Posting API có thực sự miễn phí không? Không có bảng giá công khai; cần đọc Developer Terms hoặc hỏi
   support trước khi cam kết "0 đồng".
6. Các model tạo ảnh/video của mình có ghi C2PA Content Credentials không? Nếu có, TikTok có thể tự gắn nhãn
   "AI-generated" ngoài ý muốn; cần kiểm file đầu ra.

## Nguồn chính (đã kiểm 19/11/2026)

- TikTok Content Sharing Guidelines, cập nhật 04/08/2026: https://developers.tiktok.com/doc/content-sharing-guidelines
- TikTok Direct Post reference, cập nhật 27/10/2026: https://developers.tiktok.com/doc/content-posting-api-reference-direct-post
- TikTok Upload reference, cập nhật 04/08/2026: https://developers.tiktok.com/doc/content-posting-api-reference-upload-video
- TikTok Get Started - Upload, cập nhật 04/08/2026: https://developers.tiktok.com/doc/content-posting-api-get-started-upload-content
- TikTok Photo reference, cập nhật 27/10/2026: https://developers.tiktok.com/doc/content-posting-api-reference-photo-post
- TikTok App Review Guidelines, cập nhật 04/08/2026: https://developers.tiktok.com/doc/app-review-guidelines
- TikTok Community Guidelines — Integrity and Authenticity, phát hành 25/08/2026: https://www.tiktok.com/safety/en/policies-and-engagement/integrity-authenticity
- TikTok Help Center — AI-generated content, kiểm 19/11/2026: https://support.tiktok.com/en/using-tiktok/creating-videos/ai-generated-content
- `tiktok-mcp` PyPI v0.2.4 (28/05/2026): https://pypi.org/project/tiktok-mcp/ ; GitHub: https://github.com/sigvardt/tiktok-mcp
- `tiktok-agent-publisher` npm v0.1.8 (29/08/2026): https://www.npmjs.com/package/tiktok-agent-publisher ; GitHub: https://github.com/davidmosiah/tiktok-agent-publisher
- Blotato TikTok MCP (10/2026): https://www.blotato.com/mcp/tiktok ; TikTok API (11/2026): https://www.blotato.com/api/tiktok ; Pricing (10/09/2026): https://www.blotato.com/pricing
- TimeToPost TikTok MCP (đối chiếu 07/11/2026): https://timetopost.co/mcp/tiktok/ ; Pricing: https://timetopost.co/pricing/
