# Research T076 (#378) và T077 (#379): TikTok MCP và chính sách X

Ngày kiểm mọi nguồn: **2026-11-20**. Bản nháp nghiên cứu cho phase 06 của
`plans/261118-0946-english-ui-skills-trends-schedule/`. Tóm tắt đã đưa vào mục 3.1 của
`docs/requirements.md`.

## Kết luận nhanh

- **TikTok (T076):** Nên làm **POC Upload vào hộp thư** (`video.upload`, endpoint inbox), tự viết
  client nhỏ trong Ops, không dùng MCP. Direct Post vẫn bị khóa ở `SELF_ONLY` khi app chưa audit, và
  TikTok nói rõ không duyệt app kiểu "công cụ đăng lên tài khoản của bạn/team".
- **X (T077):** Giữ **Web Intent** làm mặc định. API trả theo lượt ($0.015/bài) nên 5 USD/tháng đủ
  khoảng 333 bài không link, vừa trần D12. Publisher X qua API khả thi về giá nhưng cần Giám đốc
  duyệt chi phí, và có thể buộc bật nhãn "Automated" trên kênh EN (cần quyết định).

## T076: TikTok

### 1. Content Posting API hiện nay

| Câu hỏi | Trả lời | Nguồn |
|---|---|---|
| App chưa audit có bị giới hạn `SELF_ONLY`? | Có: "Unaudited API Clients can only post contents in `SELF_ONLY` viewership". Tài khoản đăng phải đang để riêng tư, nếu không trả lỗi `unaudited_client_can_only_post_to_private_accounts` | [Content Sharing Guidelines](https://developers.tiktok.com/doc/content-sharing-guidelines) (cập nhật 2026-08-04), [Direct Post reference](https://developers.tiktok.com/doc/content-posting-api-reference-direct-post) |
| 5 người dùng / 24 giờ? | Có: "Unaudited API Clients can allow up to 5 users to post in a 24 hour window" | Content Sharing Guidelines |
| ~15 bài/ngày? | Có: "typically around 15 posts per day/creator account", dùng chung mọi app Direct Post | Content Sharing Guidelines |
| Upload (hộp thư) cần gì? | Scope `video.upload`, `POST /v2/post/publish/inbox/video/init/`, nguồn `FILE_UPLOAD` (từ máy) hoặc `PULL_FROM_URL` (domain đã xác minh). Tối đa **5 bản chờ (pending share) / 24 giờ**, vượt thì 403 `spam_risk_too_many_pending_share`. 6 request/phút/token. Người dùng bấm thông báo trong app để hoàn tất và đăng | [Upload video reference](https://developers.tiktok.com/doc/content-posting-api-reference-upload-video) |
| Upload có bị giới hạn khi chưa audit? | Trang Upload **không** nêu giới hạn riêng cho app chưa audit; giới hạn `SELF_ONLY` chỉ ghi ở Direct Post. Scope `video.upload` vẫn phải qua app review (khác audit). Cần POC xác nhận | Upload reference; [App review guidelines](https://developers.tiktok.com/docs/zh-Hans/app-review-guidelines) |
| Loại app bị từ chối | "A utility tool to help upload contents to the account(s) you or your team manages" bị liệt kê là không chấp nhận, nên app riêng gần như không qua audit Direct Post | Content Sharing Guidelines |

Khớp với `docs/requirements.md` mục 3.1 hiện tại; điểm mới cần thêm là giới hạn 5 pending share/24h
và việc Upload không ghi giới hạn audit.

### 2. So sánh MCP

| MCP | Chạy ở đâu | Giữ token ở đâu | Chế độ đăng | Hợp "chỉ Publisher đăng sau duyệt"? |
|---|---|---|---|---|
| [`tiktok-mcp`](https://pypi.org/project/tiktok-mcp/) ([repo](https://github.com/sigvardt/tiktok-mcp)), v0.2.4, 2026-05-28 | Cục bộ, không relay | Keychain hệ điều hành; app tự đăng ký | "Draft-first upload", ghi bị chặn trừ khi bật `TIKTOK_MCP_ALLOW_WRITES` | Không, nếu gắn vào Hermes: LLM giữ quyền gọi tool đăng. Chỉ đọc được làm tham khảo. Keychain khó dùng trong container headless |
| [`tiktok-agent-publisher`](https://github.com/davidmosiah/tiktok-agent-publisher) (MIT, tạo 2026-05) | Cục bộ, npx/stdio | `.env`/biến môi trường, dry-run mặc định | Direct Post (cần xác nhận) và inbox upload | Không, cùng lý do; repo nhỏ, chưa có release |
| [Blotato](https://www.blotato.com/mcp/tiktok) | Hosted `mcp.blotato.com` | **Blotato giữ OAuth token** | Đăng thẳng qua app đã audit của Blotato | Không: bên thứ ba giữ token, trả phí từ $29/tháng, trái NT-2 và Cost Guard |
| [TimeToPost](https://timetopost.co/mcp/tiktok/) | Hosted | Bên thứ ba giữ token | Chỉ Direct Post, "does not use the TikTok inbox" | Không: như trên, từ $12/tháng |

Kết luận: không MCP nào hợp ràng buộc. Nếu làm, Publisher trong Ops gọi thẳng endpoint inbox (vài
chục dòng `httpx`), token trong file ngoài repo quyền 600, chỉ chạy sau khi gói đã duyệt.

### 3. Nhãn AI

- API: `is_aigc` (bool, tùy chọn) trên Direct Post, "Set to true if the video is AI generated
  content" ([Direct Post reference](https://developers.tiktok.com/doc/content-posting-api-reference-direct-post)).
  Endpoint Upload **không có** `is_aigc`; khi dùng hộp thư, Giám đốc phải tự bật "AI-generated
  content" trong app trước khi đăng.
- Chính sách: TikTok yêu cầu gắn nhãn nội dung AI có hình ảnh, âm thanh, video chân thực và có thể
  tự gắn nhãn không gỡ được. Chưa đọc được trang Community Guidelines gốc; nguồn phụ:
  [TechCrunch 2025-08-15](https://techcrunch.com/2025/08/15/tiktoks-new-guidelines-add-subtle-changes-for-live-creators-ai-content-and-more/),
  [magichour](https://magichour.ai/blog/tiktok-ai-generated-content-labels). Cần đọc lại trang gốc
  khi viết PR.
- Luật AI Việt Nam 134/2025/QH15 Điều 11 (đã có trong requirements) vẫn yêu cầu đánh dấu.

### 4. Đề xuất

POC Upload vào hộp thư, một lần, với tài khoản thử và app sandbox:
1. Tạo app, xin scope `video.upload`, OAuth PKCE, lưu token ngoài repo (600).
2. Gửi 1 video đã duyệt bằng `FILE_UPLOAD`, kiểm tra nó vào hộp thư và Giám đốc đăng công khai được
   không (đây là câu hỏi chưa có tài liệu xác nhận).
3. Ghi kết quả vào Issue. Nếu bị ép riêng tư hay review từ chối scope thì giữ Đăng hỗ trợ (gửi file
   qua Telegram) và dừng.

## T077: X

### 1. Developer Agreement và Automation Rules

- [Developer Agreement](https://docs.x.com/developer-terms/agreement), "Last Updated: April 27, 2026":
  cấm dùng X API/X Content để "fine-tune or train a foundation or frontier model".
- [Developer Policy](https://docs.x.com/developer-terms/policy): dịch vụ có thao tác ghi phải theo
  Automation Rules; xin đồng ý trước khi trả lời/DM tự động; không đăng nội dung giống nhau trên nhiều
  tài khoản; bot qua API phải nói rõ là bot và ai chịu trách nhiệm.
- [Developer Guidelines](https://docs.x.com/developer-guidelines): tài khoản tự động phải bật nhãn
  **"Automated"**, ghi trong bio, gắn với tài khoản người thật, chỉ dùng API chính thức (cấm browser
  automation). Đăng nội dung theo lịch được phép.
- Trang [Automation rules](https://help.x.com/en/rules-and-policies/x-automation) chặn truy cập tự
  động (403), chưa đọc trực tiếp được.

### 2. Bot trả lời AI: nguồn mâu thuẫn

- Developer Guidelines (đọc 2026-11-20), mục "AI-Generated Content & Replies": "**No written approval
  from X is needed** as long as you follow X's automation rules", vẫn cấm mention không mời, phải gắn
  nhãn, không giả người.
- Nguồn phụ dẫn Help Center bản "Updated April 2026" ghi bot trả lời AI "requires prior written and
  explicit approval from X" ([OpenTweet](https://opentweet.io/how-to/x-api-rules-for-ai-agents-2026),
  [Blotato research](https://www.blotato.com/research/social-media-automation-rulebook)).
- Plan đang ghi "cần X chấp thuận trước". Không ảnh hưởng thực tế vì task đã loại bot trả lời, nhưng
  báo cáo chính thức nên ghi cả hai nguồn.

### 3. Giá API so với trần 5 USD/tháng (D12)

Theo [X API pricing](https://docs.x.com/x-api/getting-started/pricing): trả theo lượt, không gói
thuê bao, không gói miễn phí.

| Thao tác | Giá |
|---|---|
| Tạo bài | $0.015 |
| Tạo bài có URL | $0.200 |
| Media metadata | $0.005 (trang không ghi giá upload media riêng) |
| Đọc bài / đọc dữ liệu của chính mình | $0.005 / $0.001 |

- 5 USD ≈ **333 bài không link/tháng** (~11 bài/ngày). Một bài có link ăn 4% trần, nên giữ chặn URL
  như `x_intent.py` đang làm.
- Có **spending limit** theo chu kỳ (chạm thì chặn request) và tặng $20 credit khi nạp lần đầu. Đặt
  spending limit = 5 USD trên Console là lớp chặn thứ hai, ngoài trần trong code.

### 4. Nhãn nội dung AI trên X

Chưa có trang chính sách gốc xác nhận nhãn "Made with AI" đã ra mắt. Tin tháng 3/2026: creator có
doanh thu đăng video AI về xung đột vũ trang không gắn nhãn bị tạm dừng chia doanh thu 90 ngày
([Engadget](https://www.engadget.com/social-media/x-to-require-ai-labels-on-armed-conflict-videos-from-paid-creators-citing-times-of-war-183631400.html)).
Không ảnh hưởng kênh EN; vẫn nên ghi chú "AI" trong caption theo Luật 134/2025.

### 5. Hướng dựng

- **Mặc định (không tốn phí):** cải thiện `services/ops/x_intent.py`: gửi link soạn sẵn đúng khung
  giờ phase 05 cho kênh EN. Endpoint `https://x.com/intent/post?text=` vẫn dùng, không đính media.
  Lưu ý đếm 280 ký tự hiện theo code point; X tính CJK/emoji nặng hơn, cân nhắc dùng
  `twitter-text` weighting.
- **Nếu Giám đốc duyệt chi phí:** Publisher X qua `POST /2/tweets` + upload media, OAuth 2.0 user
  context, token ngoài repo 600, trần chi tiêu trong code + spending limit trên Console, chỉ đăng gói
  đã duyệt (cùng cơ chế hash ghim như YouTube). Không bot trả lời. Review hai lớp vì chạm luồng đăng.

## Câu hỏi còn mở

1. Upload vào hộp thư TikTok từ app chưa audit có cho Giám đốc đăng **công khai** không? Chỉ POC mới
   trả lời được.
2. Đăng qua X API theo lịch có buộc kênh EN bật nhãn "Automated" không? Guidelines áp dụng cho
   "automated accounts (bots)"; Publisher đăng bài người đã duyệt có thể không tính là bot, nhưng cần
   Giám đốc chấp nhận rủi ro hoặc hỏi X.
3. Help Center và Developer Guidelines của X mâu thuẫn về việc bot trả lời AI cần chấp thuận trước.
4. Chưa đọc được trang chính sách AI gốc của TikTok và Help Center X (bị chặn truy cập tự động); cần
   mở bằng trình duyệt khi viết PR.
