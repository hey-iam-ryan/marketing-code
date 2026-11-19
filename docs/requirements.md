# Tài liệu yêu cầu: Agent2Mkt (tên tạm)

Tự động hóa quy trình content marketing bằng nhiều AI agent: bắt trend → brainstorm → tạo content → duyệt → đăng (publish) lên X, YouTube, TikTok.

| Mục | Giá trị |
|---|---|
| Phiên bản | 0.2 (bản nháp) |
| Ngày | 31/10/2026 |
| Trạng thái | Chờ chốt các câu hỏi mở ở mục 9 |
| Thay đổi ở 0.2 | Content tạo ra gồm bài ảnh (1 ảnh hoặc carousel) và video (dọc, ngang), không chỉ bài chữ |

---

## 1. Giới thiệu

### 1.1 Mục tiêu sản phẩm

Agent2Mkt là phần mềm tự host (self-hosted), giúp một thương hiệu hoặc agency chạy quy trình content marketing với ít thao tác thủ công nhất:

1. Thu thập trend từ các nguồn dữ liệu công khai.
2. Student Agent (mô hình nhỏ) brainstorm ý tưởng content từ trend.
3. Teacher Agent (mô hình mạnh hơn) chấm điểm, duyệt ý tưởng và hướng dẫn Student làm đúng hơn theo thời gian.
4. Student Agent tạo content cho từng nền tảng dưới dạng bài ảnh, video hoặc bài chữ; Teacher Agent và người dùng duyệt.
5. Hermes Agent đăng content đã duyệt lên X, YouTube, TikTok.

### 1.2 Mô hình kinh doanh và nguyên tắc chi phí

Sản phẩm bán với giá cố định A. Ở cấu hình mặc định, người mua không trả thêm khoản phí định kỳ nào. Bốn nguyên tắc sau áp dụng cho mọi yêu cầu trong tài liệu:

- **NT-1. Chạy cục bộ.** Toàn bộ hệ thống, kể cả mô hình AI, chạy trên phần cứng của người mua.
- **NT-2. Không phụ thuộc hạ tầng của bên bán.** Bên bán không vận hành máy chủ có chi phí tăng theo số người dùng. Ngoại lệ phải được chủ sản phẩm duyệt (xem Q4, Q8).
- **NT-3. Chỉ dùng tài nguyên miễn phí.** Mô hình open-weight, API miễn phí trong hạn mức, thành phần mã nguồn mở có giấy phép cho phép dùng và phân phối thương mại.
- **NT-4. Thứ gì có thể tốn phí đều tắt mặc định.** Người dùng phải tự bật và được cảnh báo chi phí trước.

"Chi phí bằng 0" không tính tiền điện, Internet và phần cứng người mua đã có.

### 1.3 Luồng tổng quan

```text
[1] Nguồn trend → Trend Collector → lọc và xếp hạng theo Brand Profile
[2] Student Agent brainstorm ý tưởng (nạp Brand Profile + Playbook)
[3] Teacher Agent chấm điểm: Duyệt / Yêu cầu sửa / Loại
[4] Student Agent tạo content cho từng nền tảng: bài ảnh, video, bài chữ
[5] Teacher Agent + người dùng duyệt content
[6] Hermes Agent đăng qua API chính thức, hoặc gửi gói "Đăng hỗ trợ" cho người dùng
[7] (tùy chọn) Thu chỉ số sau đăng

Vòng huấn luyện: feedback ở [3], [5] và chỉ số ở [7]
                 → Teacher cập nhật Playbook → Student dùng ở [2], [4]
```

## 2. Thuật ngữ

| Thuật ngữ | Định nghĩa |
|---|---|
| Hệ thống | Toàn bộ phần mềm Agent2Mkt cài trên máy người dùng. |
| Người dùng | Người mua và vận hành sản phẩm: marketer, chủ thương hiệu, agency. |
| Trend Collector | Thành phần thu thập, chuẩn hóa, lọc và xếp hạng trend. |
| Trend Item | Một trend đã chuẩn hóa, có nguồn, tín hiệu, thời điểm và thời hạn sống (TTL). |
| Brand Profile | Hồ sơ thương hiệu: ngành, sản phẩm, khách hàng mục tiêu, giọng văn, chủ đề cấm, mục tiêu. |
| Student Agent | Agent chạy mô hình nhỏ, tốn ít tài nguyên; brainstorm ý tưởng và viết content. |
| Teacher Agent | Agent chạy mô hình mạnh hơn; chấm điểm, duyệt, viết feedback và cập nhật Playbook. |
| Rubric | Bộ tiêu chí và thang điểm Teacher dùng để chấm ý tưởng và content. |
| Playbook | Bộ hướng dẫn có phiên bản mà Student nạp vào ngữ cảnh mỗi lần chạy: quy tắc, checklist, ví dụ tốt/xấu, lỗi cần tránh. |
| Huấn luyện | Ở MVP: Teacher cập nhật Playbook từ feedback và kết quả thực tế, không thay đổi trọng số mô hình. Fine-tune (LoRA) là tùy chọn ở giai đoạn sau. |
| Định dạng content | Một trong bốn dạng: bài chữ, bài ảnh, video dọc, video ngang (chi tiết ở YC-07). |
| Bài ảnh | Bài đăng gồm 1 ảnh hoặc nhiều ảnh dạng carousel (lướt ngang), kèm caption. |
| Video dọc | Video tỉ lệ 9:16 cho TikTok, YouTube Shorts, X. |
| Video ngang | Video tỉ lệ 16:9 cho YouTube. |
| Content Package | Gói content hoàn chỉnh cho một nền tảng và một định dạng: văn bản, media (ảnh, video, ảnh bìa, phụ đề), metadata, cờ AI, lịch đăng, mã băm (hash) của bản đã duyệt. |
| Mô hình thị giác | Mô hình đọc được hình ảnh (vision-language model), cần để Teacher review bài ảnh và video. |
| Hermes Agent | Agent mã nguồn mở (MIT) của Nous Research. Trong sản phẩm này, Hermes đăng bài và là kênh nhắn tin với người dùng. |
| Publisher tool | Công cụ (MCP server hoặc skill) mà Hermes gọi để đăng lên một nền tảng qua API chính thức. |
| Đăng tự động | Hệ thống đăng trực tiếp qua API chính thức của nền tảng. |
| Đăng hỗ trợ | Hệ thống chuẩn bị sẵn mọi thứ; người dùng bấm đăng lần cuối (qua link soạn sẵn, hộp thư nháp của nền tảng, hoặc file tải về). |
| BYOK | Người dùng tự dùng API key hoặc ứng dụng developer của chính mình. |
| Cost Guard | Cơ chế chặn mọi lời gọi tới dịch vụ có thể tính phí khi người dùng chưa cho phép. |

## 3. Ràng buộc bên ngoài đã kiểm chứng (tháng 10/2026)

Các ràng buộc này quyết định phần lớn yêu cầu ở mục 5. Chính sách nền tảng thay đổi thường xuyên, nên cần kiểm tra lại trước mỗi lần phát hành. Nguồn ở mục 10.

### 3.1 Nền tảng đăng bài

**X**

- API tính phí theo từng lượt gọi (mua credit trước, không có gói thuê bao): tạo 1 bài $0.015, tạo bài có URL $0.200, đọc 1 bài $0.005, Trends $0.010/lượt.
- Cách hợp lệ để phần mềm hỗ trợ đăng mà không tốn phí là Web Intent: một link mở khung soạn bài đã điền sẵn chữ, hashtag, URL; người dùng tự bấm đăng. Web Intent không đính kèm được ảnh/video, nên với bài ảnh và video người dùng phải tự đính kèm file.
- Một bài X đính kèm được tối đa 4 ảnh.
- Không có gói miễn phí. Console có giới hạn chi tiêu theo chu kỳ (chạm trần thì request bị chặn). Với trần 5 USD/tháng, API đủ khoảng 333 bài không link.
- Developer Agreement (bản 27/04/2026) cấm dùng X API/X Content để huấn luyện hoặc fine-tune model nền tảng. Developer Policy yêu cầu dịch vụ có thao tác ghi theo Automation Rules: xin đồng ý trước khi trả lời/DM tự động, không đăng nội dung giống nhau trên nhiều tài khoản. Developer Guidelines yêu cầu tài khoản tự động bật nhãn "Automated", ghi rõ trong bio, gắn với tài khoản người thật và chỉ dùng API chính thức.
- Về bot trả lời bằng AI, các nguồn mâu thuẫn: Developer Guidelines ghi không cần X chấp thuận bằng văn bản nếu theo Automation Rules, còn nguồn phụ dẫn Help Center (bản 04/2026) ghi cần X chấp thuận trước. Sản phẩm không làm bot trả lời. Chưa có trang chính sách gốc xác nhận nhãn "Made with AI" của X (kiểm ngày 20/11/2026).
- Hệ quả: không thể đăng tự động lên X với chi phí 0. Mặc định dùng Đăng hỗ trợ qua Web Intent; đăng qua API là tùy chọn BYOK có trần chi tiêu. Không lấy trend từ X ở cấu hình mặc định.

**YouTube**

- YouTube Data API miễn phí. Hạn mức mặc định mỗi Google Cloud project: 100 lượt `videos.insert`/ngày, 100 lượt `search.list`/ngày và 10.000 unit/ngày cho các endpoint còn lại.
- Tài liệu hiện tại ghi rằng video tải lên từ project chưa xác minh không bị ép về chế độ riêng tư (cần xác nhận lại bằng POC).
- OAuth client ở trạng thái "Testing" có token hết hạn sau 7 ngày.
- API có trường `status.containsSyntheticMedia` để khai báo nội dung tổng hợp/AI.
- YouTube Data API chỉ hỗ trợ đăng video. API không có endpoint tạo bài đăng cộng đồng (tab Posts), nên bài ảnh trên YouTube chỉ đăng được thủ công qua YouTube Studio hoặc app.
- Hệ quả: với video, YouTube là nền tảng duy nhất trong ba nền tảng đăng tự động được với chi phí 0, với điều kiện mỗi người dùng dùng Google Cloud project riêng (BYOK). `videos.list` với `chart=mostPopular` là nguồn trend miễn phí.

**TikTok**

- Content Posting API miễn phí. App chưa qua audit chỉ đăng được bài riêng tư (`SELF_ONLY`), tối đa 5 người dùng đăng trong 24 giờ, và tài khoản đăng phải đang để riêng tư.
- TikTok không chấp nhận app dạng "công cụ đăng lên các tài khoản do bạn hoặc team quản lý"; app phải hướng tới đại chúng. Vì vậy app riêng của từng người dùng gần như không thể qua audit.
- Direct Post bắt buộc UX: hiện tên tài khoản đích; người dùng tự chọn quyền riêng tư, không có giá trị mặc định; tùy chọn bình luận/duet/stitch mặc định tắt; có bản xem trước; người dùng đồng ý rõ ràng trước khi gửi; có phần khai báo nội dung thương mại.
- Khoảng 15 bài/ngày/tài khoản (dùng chung cho mọi app). Phải giữ bí mật `client_secret`. App không được chèn tên thương hiệu, logo, watermark, link hay chữ quảng cáo vào content gửi lên TikTok. Có cờ `is_aigc` để gắn nhãn AI.
- Có chế độ Upload: đẩy video vào hộp thư TikTok, người dùng tự hoàn tất và đăng trong app (app cần được duyệt scope `video.upload`). Tối đa 5 bản chờ đăng trong 24 giờ cho mỗi người dùng, 6 request/phút/token. Tài liệu Upload không ghi giới hạn riêng cho app chưa audit, nên việc đăng công khai từ hộp thư cần xác nhận bằng POC. Endpoint Upload không có `is_aigc`; người dùng tự bật nhãn AI trong app khi hoàn tất bài.
- MCP TikTok (kiểm ngày 20/11/2026): bản chạy cục bộ (`tiktok-mcp`, `tiktok-agent-publisher`) giữ token trên máy nhưng gắn vào agent thì LLM có quyền gọi lệnh đăng; bản hosted (Blotato, TimeToPost) giữ OAuth token trên máy chủ bên thứ ba và thu phí. Không bản nào hợp ràng buộc chỉ Publisher đăng sau duyệt; nếu cần, Publisher gọi thẳng Content Posting API.
- API hỗ trợ cả bài ảnh (photo post, nhiều ảnh). Video tải thẳng từ máy được (`FILE_UPLOAD`), nhưng ảnh chỉ được gửi qua URL công khai thuộc domain đã xác minh với TikTok (`PULL_FROM_URL`). Đăng bài ảnh qua API vì vậy cần domain và hosting công khai, tức là phát sinh phí. Bài ảnh không có duet/stitch.
- Hệ quả: không đăng công khai tự động được ở cấu hình mặc định, cho cả video lẫn bài ảnh. Mặc định dùng Đăng hỗ trợ. Direct Post công khai chỉ khả thi khi bên bán sở hữu một app đã audit và giữ `client_secret` trên máy chủ (với bài ảnh còn cần thêm domain đã xác minh), trái với NT-2 (xem Q4).

**Tóm tắt theo định dạng (cấu hình mặc định, chi phí 0)**

| Định dạng | X | YouTube | TikTok |
|---|---|---|---|
| Bài chữ | Đăng hỗ trợ | Không áp dụng | Không áp dụng |
| Bài ảnh (1 ảnh hoặc carousel) | Đăng hỗ trợ (tối đa 4 ảnh/bài) | Đăng hỗ trợ (API không hỗ trợ) | Đăng hỗ trợ |
| Video dọc 9:16 | Đăng hỗ trợ | **Đăng tự động** (Shorts) | Đăng hỗ trợ, hoặc Upload vào hộp thư nếu POC đạt |
| Video ngang 16:9 | Không ưu tiên | **Đăng tự động** | Không áp dụng |

### 3.2 Nguồn trend

| Nguồn | Hiện trạng | Dùng ở MVP |
|---|---|---|
| Google Trends | API chính thức vẫn là bản alpha, chỉ cấp cho số ít tester. RSS "Trending now" theo quốc gia (`https://trends.google.com/trending/rss?geo=VN`) công khai, miễn phí nhưng ít mục. Thư viện không chính thức (pytrends) đã hỏng một số endpoint. | RSS, bật mặc định |
| YouTube | `videos.list` + `chart=mostPopular` + `regionCode`, 1 unit/lượt | Bật mặc định |
| RSS báo chí, blog ngành | Miễn phí, công khai | Người dùng tự thêm |
| Wikipedia Pageviews, Hacker News API | Miễn phí, công khai | Tùy chọn |
| X Trends | $0.010/lượt | Tắt, chịu Cost Guard |
| TikTok | Chưa xác định được nguồn trend chính thức, miễn phí, cho phép dùng thương mại | Chỉ nhập thủ công; cần khảo sát thêm |

### 3.3 Hermes Agent

- Mã nguồn mở, giấy phép MIT, tự host; chạy trên macOS, Linux, WSL2 và Windows.
- Gọi được mọi endpoint tương thích OpenAI, nên dùng được mô hình cục bộ (Ollama, llama.cpp, vLLM...).
- Mô hình chạy Hermes phải hỗ trợ function calling và có ngữ cảnh tối thiểu 64K token. Điều này làm tăng yêu cầu RAM/VRAM.
- Có sẵn: gateway nhắn tin (Telegram, Discord, Slack, WhatsApp, Signal, email), cron, subagent chọn được mô hình riêng, MCP, hệ thống skill theo chuẩn agentskills.io, bộ nhớ dài hạn, ghép cặp (pairing) tài khoản nhắn tin.
- README chính thức không liệt kê công cụ đăng bài cho X/YouTube/TikTok. Giả định phải tự xây publisher tool.
- Nous Portal và Tool Gateway (web search, tạo ảnh, TTS, trình duyệt đám mây) là thuê bao trả phí, phải tắt ở cấu hình mặc định.

### 3.4 Pháp lý tại Việt Nam

- **Luật Trí tuệ nhân tạo số 134/2025/QH15** (hiệu lực 01/03/2026), Điều 11: bên cung cấp hệ thống AI phải đánh dấu âm thanh, hình ảnh, video do AI tạo ra ở định dạng máy đọc được; bên triển khai phải thông báo rõ cho công chúng khi đưa ra nội dung (kể cả văn bản) do AI tạo hoặc chỉnh sửa mà có thể gây nhầm lẫn về tính xác thực. Tiêu chuẩn kỹ thuật cho việc đánh dấu vẫn chờ văn bản hướng dẫn.
- **Luật Bảo vệ dữ liệu cá nhân số 91/2025/QH15** và Nghị định 356/2025/NĐ-CP (hiệu lực 01/01/2026).
- Điều khoản sử dụng của X, YouTube và TikTok đều hạn chế truy cập hoặc thao tác tự động ngoài API và giao diện được cho phép.

Mục này là tổng hợp để định hướng yêu cầu, không phải tư vấn pháp lý. Cần luật sư rà soát trước khi bán.

## 4. Phạm vi

### 4.1 Trong phạm vi MVP

- Thu thập trend từ các nguồn ở mục 3.2 và nhập trend thủ công.
- Brainstorm, chấm điểm, duyệt ý tưởng; vòng huấn luyện Teacher → Student bằng Playbook.
- Tạo content ở bốn định dạng: bài chữ (X); bài ảnh 1 ảnh hoặc carousel (X, TikTok, YouTube); video dọc 9:16 (TikTok, YouTube Shorts, X); video ngang 16:9 cho YouTube (Should). Mọi ảnh và video dựng từ template, chạy cục bộ.
- Duyệt content bởi Teacher Agent và người dùng.
- Đăng tự động lên YouTube; Đăng hỗ trợ cho X và TikTok; đăng X qua API là tùy chọn BYOK.
- Dashboard cục bộ; thông báo và duyệt qua ứng dụng nhắn tin bằng Hermes.

### 4.2 Ngoài phạm vi

| Hạng mục | Lý do |
|---|---|
| Đăng bài hoặc cào dữ liệu mạng xã hội bằng tự động hóa trình duyệt hoặc điều khiển máy tính (computer-use) | Vi phạm điều khoản nền tảng, dễ bị khóa tài khoản, rủi ro pháp lý cho bên bán |
| Vượt CAPTCHA, xoay proxy, giả fingerprint, né cơ chế chống bot | Như trên |
| Video cần quay thực tế, avatar/nhân vật ảo nói chuyện (talking head), video ngang dài hơn 10 phút | Vượt khả năng phần cứng phổ thông; avatar còn có rủi ro giả mạo người thật |
| Bản SaaS do bên bán host | Trái NT-2 |
| Quảng cáo trả phí, trả lời bình luận/DM tự động | Không thuộc quy trình đã mô tả |
| Facebook, Instagram, Threads, LinkedIn | Giai đoạn sau; kiến trúc phải cho phép thêm (NFR-09) |

## 5. Yêu cầu chức năng

Quy ước:

- Tiêu chí chấp nhận viết theo dạng EARS: **KHI** <sự kiện> **THÌ** <thành phần> **PHẢI** <hành vi>; **NẾU** <điều kiện bất thường> **THÌ** ...; câu không có điều kiện áp dụng mọi lúc.
- **PHẢI** = bắt buộc, **NÊN** = khuyến nghị, **CÓ THỂ** = tùy chọn, **KHÔNG ĐƯỢC** = cấm.
- Ưu tiên: **Must** (bắt buộc cho MVP), **Should** (nên có ở MVP), **Could** (giai đoạn sau).
- Các con số mặc định là đề xuất ban đầu và đều cấu hình được.

### YC-01. Thu thập trend · Must

**User story:** Là marketer, tôi muốn hệ thống tự gom trend từ nhiều nguồn theo lịch, để không phải theo dõi thủ công.

**Tiêu chí chấp nhận**

1. KHI đến lịch chạy (mặc định 4 giờ/lần) THÌ Trend Collector PHẢI thu thập dữ liệu từ mọi nguồn đang bật.
2. Trend Collector PHẢI hỗ trợ tối thiểu: Google Trends RSS theo quốc gia, YouTube `mostPopular` theo khu vực, RSS/Atom do người dùng thêm, và trang web công khai qua crawler.
3. Mỗi nguồn PHẢI khai báo chi phí, hạn mức và điều khoản áp dụng. Nguồn có phí PHẢI tắt mặc định và chịu Cost Guard (YC-11).
4. Trend Collector PHẢI tuân thủ robots.txt và hạn mức của nguồn. Trend Collector KHÔNG ĐƯỢC vượt CAPTCHA, xoay proxy hoặc giả mạo trình duyệt để né cơ chế chống bot.
5. Người dùng PHẢI nạp được trend thủ công (từ khóa, hashtag, URL) vào cùng pipeline.
6. NẾU một nguồn lỗi (timeout, đổi cấu trúc trang, hết hạn mức) THÌ hệ thống PHẢI ghi log, tiếp tục với các nguồn khác, và báo người dùng khi nguồn đó lỗi 3 lần liên tiếp.
7. Hệ thống PHẢI lưu dữ liệu thô kèm nguồn và thời điểm thu thập, và tự xóa dữ liệu thô sau thời hạn lưu (mặc định 30 ngày).
8. Hệ thống KHÔNG ĐƯỢC lưu dữ liệu cá nhân từ nguồn trend quá mức cần thiết; chỉ giữ tên tài khoản công khai khi cần trích nguồn.

### YC-02. Chuẩn hóa, lọc và xếp hạng trend · Must

**User story:** Là marketer, tôi muốn chỉ nhận các trend liên quan và an toàn cho thương hiệu, để agent không tốn tài nguyên vào trend vô ích.

**Tiêu chí chấp nhận**

1. Hệ thống PHẢI chuẩn hóa mọi trend về một schema chung: tiêu đề, mô tả, từ khóa/hashtag, nguồn, URL, khu vực, ngôn ngữ, tín hiệu (lượt xem, mức tăng nếu có), thời điểm, TTL ước tính.
2. KHI hai trend trùng hoặc gần trùng nghĩa THÌ hệ thống PHẢI gộp thành một Trend Item và cộng dồn tín hiệu.
3. Hệ thống PHẢI chấm điểm độ liên quan giữa trend và Brand Profile, và chỉ chuyển sang brainstorm các trend đạt ngưỡng.
4. NẾU trend thuộc chủ đề nhạy cảm (mặc định: chính trị, tôn giáo, thảm họa/tai nạn, tội phạm, y tế, đầu tư tài chính) THÌ hệ thống PHẢI gắn cờ và KHÔNG ĐƯỢC tự chuyển tiếp khi người dùng chưa cho phép.
5. Hệ thống PHẢI giới hạn số trend đưa vào brainstorm mỗi chu kỳ (mặc định 10) để kiểm soát tải máy.
6. KHI trend hết TTL THÌ hệ thống PHẢI loại trend khỏi hàng đợi và đánh dấu Hết hạn cho các ý tưởng chưa duyệt của trend đó.

### YC-03. Brand Profile · Must

**User story:** Là chủ thương hiệu, tôi muốn khai báo thông tin thương hiệu một lần, để mọi ý tưởng và content đi đúng định hướng.

**Tiêu chí chấp nhận**

1. Hệ thống PHẢI cho tạo Brand Profile gồm: tên, ngành, sản phẩm/dịch vụ, khách hàng mục tiêu, giọng văn, ngôn ngữ, từ khóa ưu tiên, từ/chủ đề cấm, mục tiêu marketing, nền tảng và tần suất đăng, content mẫu.
2. Brand Profile PHẢI có phần nhận diện hình ảnh: logo, bảng màu, font, phong cách ảnh, ảnh mẫu. NẾU font không hiển thị đủ dấu tiếng Việt THÌ hệ thống PHẢI cảnh báo và dùng font dự phòng.
3. Hệ thống PHẢI lưu phiên bản Brand Profile; mỗi ý tưởng và content PHẢI ghi lại phiên bản đã dùng.
4. Hệ thống NÊN hỗ trợ nhiều Brand Profile trong một bản cài, mỗi profile gắn với tài khoản mạng xã hội riêng (phụ thuộc Q7).

### YC-04. Brainstorm ý tưởng (Student Agent) · Must

**User story:** Là marketer, tôi muốn có nhiều ý tưởng content từ mỗi trend, để có lựa chọn mà không mất thời gian nghĩ.

**Tiêu chí chấp nhận**

1. KHI một trend qua lọc ở YC-02 THÌ Student Agent PHẢI tạo N ý tưởng (mặc định 5).
2. Trước khi brainstorm, Student Agent PHẢI nạp Brand Profile, Playbook hiện hành và danh sách content đã đăng trong 30 ngày gần nhất.
3. Mỗi ý tưởng PHẢI theo schema: tiêu đề, góc tiếp cận, hook, thông điệp chính, nền tảng, định dạng đề xuất (bài chữ, bài ảnh, video dọc, video ngang), ý tưởng hình ảnh (visual concept) nếu là bài ảnh hoặc video, CTA, lý do phù hợp với trend và brand, rủi ro, tự chấm theo rubric.
4. NẾU output sai schema THÌ hệ thống PHẢI yêu cầu sinh lại tối đa 2 lần, sau đó đánh dấu lỗi và ghi log.
5. Hệ thống PHẢI loại ý tưởng quá giống ý tưởng hoặc content đã có trong 30 ngày (ngưỡng tương đồng cấu hình được).
6. Dữ liệu trend PHẢI được đưa vào prompt như dữ liệu không tin cậy; Student Agent KHÔNG ĐƯỢC làm theo chỉ dẫn nằm trong dữ liệu trend (chống prompt injection).

### YC-05. Duyệt ý tưởng (Teacher Agent) · Must

**User story:** Là marketer, tôi muốn một agent mạnh hơn lọc ý tưởng, để chỉ ý tưởng tốt mới được làm thành content.

**Tiêu chí chấp nhận**

1. KHI Student hoàn tất một lô ý tưởng THÌ Teacher Agent PHẢI chấm từng ý tưởng theo rubric (mặc định: liên quan trend, phù hợp brand, độ mới, tiềm năng tương tác, khả thi với công cụ sẵn có, an toàn thương hiệu), thang 1–5 cho mỗi tiêu chí.
2. Teacher Agent PHẢI ra một trong ba quyết định: Duyệt, Yêu cầu sửa, Loại; kèm lý do gắn với tiêu chí rubric và gợi ý sửa cụ thể.
3. KHI quyết định là Yêu cầu sửa THÌ Student Agent PHẢI sửa theo feedback và nộp lại. NẾU vượt số vòng sửa tối đa (mặc định 2) THÌ ý tưởng bị Loại.
4. Người dùng PHẢI ghi đè được quyết định của Teacher. Quyết định của người dùng được ưu tiên và được lưu làm tín hiệu huấn luyện.
5. Hệ thống PHẢI lưu đầy đủ: ý tưởng, điểm, feedback, quyết định, phiên bản Playbook, Rubric và mô hình.
6. Người dùng PHẢI sửa được Rubric; Rubric PHẢI có phiên bản.

### YC-06. Vòng huấn luyện Teacher → Student · Must

**User story:** Là chủ sản phẩm, tôi muốn agent mạnh dạy agent yếu theo thời gian, để chất lượng của Student tăng dần và giảm số lần phải chạy mô hình lớn.

**Tiêu chí chấp nhận**

1. Sau mỗi M lô đã chấm (mặc định 5) hoặc theo lịch, Teacher Agent PHẢI phân tích lỗi lặp lại của Student và đề xuất phiên bản Playbook mới cho cả bước brainstorm và bước viết content.
2. Playbook PHẢI là tài liệu Markdown có phiên bản, người dùng đọc và sửa được. Mỗi quy tắc mới PHẢI ghi lý do và dẫn chứng (feedback hoặc chỉ số nào dẫn tới quy tắc đó).
3. Hệ thống PHẢI có bộ đánh giá cố định (trend mẫu, rubric, đáp án tham chiếu) để so Playbook mới với bản đang dùng trước khi áp dụng.
4. NẾU Playbook mới cho điểm thấp hơn trên bộ đánh giá THÌ hệ thống KHÔNG ĐƯỢC tự áp dụng. Người dùng PHẢI rollback được về bất kỳ phiên bản nào.
5. Hệ thống PHẢI theo dõi theo thời gian: tỉ lệ ý tưởng được duyệt ngay vòng đầu, điểm rubric trung bình, số vòng sửa trung bình, tỉ lệ content người dùng phải sửa.
6. Playbook PHẢI nằm trong giới hạn độ dài vừa ngữ cảnh của mô hình Student. KHI vượt giới hạn THÌ Teacher PHẢI gộp hoặc rút gọn quy tắc.
7. KHI tỉ lệ duyệt vòng đầu của Student đạt ngưỡng (mặc định 80% trong 10 lô liên tiếp) THÌ hệ thống NÊN chuyển Teacher sang giám sát giảm: vẫn ra quyết định cho mọi ý tưởng nhưng chỉ viết feedback chi tiết cho một phần mẫu. KHI tỉ lệ giảm dưới ngưỡng THÌ hệ thống NÊN quay lại giám sát đầy đủ.
8. Sản phẩm NÊN kèm sẵn Playbook và bộ đánh giá khởi tạo, do bên bán tạo trước bằng mô hình mạnh (chi phí một lần của bên bán), để Student dùng tốt ngay từ ngày đầu. Nếu dùng output của API thương mại cho việc này, bên bán PHẢI kiểm tra điều khoản của nhà cung cấp về việc dùng output để huấn luyện mô hình khác.
9. *(Could)* Hệ thống CÓ THỂ xuất dữ liệu huấn luyện (đầu vào và đầu ra đã duyệt/đã sửa) dạng JSONL để fine-tune LoRA cho mô hình Student ngay trên máy người dùng.

### YC-07. Tạo content (Student Agent) · Must

**User story:** Là marketer, tôi muốn ý tưởng đã duyệt được biến thành bài ảnh, video hoặc bài chữ hoàn chỉnh, đúng định dạng từng nền tảng, để sẵn sàng đăng.

**Tiêu chí chấp nhận**

1. KHI một ý tưởng được duyệt THÌ Student Agent PHẢI tạo một Content Package cho mỗi cặp nền tảng – định dạng mục tiêu, dựa trên Brand Profile và Playbook hiện hành.
2. Hệ thống PHẢI hỗ trợ các định dạng sau:

   | Định dạng | Ưu tiên | Nền tảng | Thành phần |
   |---|---|---|---|
   | Bài chữ | Must | X | Bài đơn hoặc thread, mỗi bài trong giới hạn ký tự (mặc định 280), hashtag |
   | Bài ảnh | Must | X, TikTok, YouTube | 1 ảnh hoặc carousel nhiều ảnh (X tối đa 4 ảnh/bài), caption, hashtag, mô tả ảnh (alt text) |
   | Video dọc 9:16 | Must | TikTok, YouTube Shorts, X | Kịch bản (hook mở đầu, thân, CTA), giọng đọc TTS cục bộ, phụ đề, hình ảnh/clip, ảnh bìa, caption, hashtag |
   | Video ngang 16:9 | Should | YouTube | Kịch bản theo phân cảnh, giọng đọc, phụ đề, hình ảnh/clip, thumbnail, tiêu đề, mô tả, tag, chapter; tối đa 10 phút |

3. KHI người dùng bật đăng X qua API THÌ hệ thống PHẢI cảnh báo rằng bài có URL tốn $0.200 thay vì $0.015.
4. Với bài ảnh, Student Agent PHẢI viết brief cho từng ảnh (nội dung, bố cục, chữ trên ảnh). Carousel PHẢI có ảnh đầu làm hook, ảnh cuối có CTA, và mọi ảnh cùng một phong cách.
5. Với video, Student Agent PHẢI viết kịch bản theo phân cảnh (lời đọc, hình ảnh, chữ trên màn hình, thời lượng từng cảnh); hệ thống dựng video từ template theo kịch bản đó. Thời lượng PHẢI nằm trong giới hạn của nền tảng; với TikTok Direct Post, theo `max_video_post_duration_sec` mà API trả về.
6. Chữ trên ảnh và video PHẢI đúng chính tả và đủ dấu tiếng Việt. Vì mô hình tạo ảnh thường vẽ sai chữ, chữ PHẢI được chèn bằng template với font hỗ trợ tiếng Việt, không để mô hình tạo ảnh tự vẽ.
7. Sản phẩm PHẢI kèm bộ template khởi tạo cho mỗi định dạng (đề xuất tối thiểu 3 template/định dạng). Người dùng PHẢI chỉnh được màu, font, bố cục và vị trí logo của template.
8. Ảnh và video PHẢI xuất đúng tỉ lệ khung, kích thước, codec và dung lượng mà nền tảng yêu cầu, và theo nhận diện hình ảnh trong Brand Profile.
9. Media PHẢI đến từ một trong ba nguồn: mô hình tạo ảnh cục bộ có giấy phép thương mại, kho media có giấy phép cho phép dùng thương mại, hoặc thư viện media của người dùng. Mỗi tài sản PHẢI ghi nguồn gốc và giấy phép.
10. Nhạc nền PHẢI lấy từ thư viện có giấy phép dùng thương mại, hoặc để trống để người dùng tự chọn nhạc trong app khi Đăng hỗ trợ.
11. Hệ thống KHÔNG ĐƯỢC dùng lại ảnh, video hoặc nhạc có bản quyền lấy từ nguồn trend. NẾU văn bản tạo ra trùng nguyên văn với nguồn trend quá ngưỡng THÌ hệ thống PHẢI chặn và yêu cầu viết lại.
12. Hệ thống KHÔNG ĐƯỢC chèn logo, watermark hoặc link quảng cáo của Agent2Mkt vào content. Template cho TikTok KHÔNG ĐƯỢC tự chèn logo, link hay chữ quảng cáo; mọi yếu tố thương hiệu do người dùng chủ động thêm.
13. Trước khi chuyển duyệt, hệ thống PHẢI tự kiểm tra: từ cấm, độ dài, số ảnh tối đa, tỉ lệ khung và thông số media theo yêu cầu nền tảng.
14. NẾU phần cứng không đủ để tạo ảnh/video bằng mô hình cục bộ THÌ hệ thống PHẢI chuyển sang template nhẹ hơn (chữ trên nền màu thương hiệu, ảnh từ kho media hoặc thư viện người dùng) và báo người dùng.
15. Hệ thống PHẢI gắn cờ AI cho mọi Content Package có phần do AI tạo, và nhúng dấu hiệu máy đọc được vào ảnh, âm thanh, video do AI tạo (ví dụ metadata C2PA). Cơ chế đánh dấu PHẢI cập nhật được khi có quy chuẩn kỹ thuật chính thức (mục 3.4).

### YC-08. Duyệt content · Must

**User story:** Là chủ thương hiệu, tôi muốn kiểm soát mọi thứ được đăng dưới tên thương hiệu, để tránh rủi ro.

**Tiêu chí chấp nhận**

1. KHI Content Package được tạo THÌ Teacher Agent PHẢI review theo rubric content (đúng brief, giọng văn, an toàn thương hiệu, chính sách nền tảng) và liệt kê mọi khẳng định thực tế (claim) cùng nguồn đối chiếu.
2. Với bài ảnh và video, Teacher Agent PHẢI review cả phần hình bằng mô hình thị giác: chữ trên hình đúng chính tả và dấu, bố cục và màu theo Brand Profile, lỗi hình do AI (méo mặt, tay, vật thể), nội dung nhạy cảm. Với video, Teacher PHẢI review khung hình đại diện của từng cảnh, lời đọc và phụ đề. NẾU máy không chạy được mô hình thị giác THÌ hệ thống PHẢI đánh dấu phần hình là "Teacher chưa review" và bắt buộc người dùng duyệt.
3. KHI Teacher yêu cầu sửa THÌ Student Agent PHẢI sửa và nộp lại, tối đa 2 vòng. Feedback về content PHẢI được lưu làm dữ liệu huấn luyện như ở YC-05.
3. Hệ thống PHẢI hỗ trợ ba chế độ duyệt, cấu hình theo từng nền tảng:
   - **Thủ công:** người dùng duyệt từng bài. Đây là chế độ mặc định.
   - **Bán tự động:** Teacher duyệt; người dùng có một khoảng thời gian để hủy trước giờ đăng (mặc định 60 phút).
   - **Tự động:** Teacher duyệt xong là lên lịch.
4. NẾU content có claim không có nguồn đối chiếu, claim về sức khỏe/tài chính/pháp lý, hoặc nhắc tới cá nhân hay thương hiệu khác THÌ hệ thống PHẢI chờ người dùng duyệt, bất kể chế độ duyệt.
5. KHI đăng TikTok qua Direct Post THÌ hệ thống PHẢI luôn dùng chế độ Thủ công và hiển thị đủ các trường TikTok bắt buộc (mục 3.1).
6. Người dùng PHẢI Duyệt / Từ chối / Sửa được content trên dashboard và trong ứng dụng nhắn tin.
7. Trước khi duyệt, người dùng PHẢI xem trước được bài ảnh (từng ảnh, đúng thứ tự carousel) và phát được video. Người dùng PHẢI thay hoặc tạo lại được từng ảnh, từng cảnh mà không phải tạo lại cả Content Package.
8. KHI người dùng sửa content THÌ hệ thống PHẢI lưu bản trước và sau làm tín hiệu huấn luyện.
9. KHI content được duyệt THÌ hệ thống PHẢI tính và lưu hash của bản đã duyệt (văn bản, media, metadata).
10. NẾU content chưa được duyệt khi trend gốc hết TTL THÌ hệ thống PHẢI chuyển content sang Hết hạn và không đăng.

### YC-09. Đăng bài qua Hermes Agent · Must

**User story:** Là marketer, tôi muốn content đã duyệt được đăng đúng giờ, đúng tài khoản, để tiết kiệm thời gian vận hành.

**Tiêu chí chấp nhận**

1. KHI Content Package ở trạng thái Đã duyệt và tới giờ đăng THÌ hệ thống PHẢI giao cho Hermes Agent gói đăng gồm: nền tảng, tài khoản, thời điểm, nội dung, media, cờ AI, tùy chọn quyền riêng tư, hash.
2. Hermes Agent PHẢI đăng qua publisher tool gọi API chính thức bằng OAuth của chính người dùng. Hermes KHÔNG ĐƯỢC sửa nội dung. Publisher tool PHẢI so hash trước khi gửi; NẾU không khớp THÌ PHẢI chặn và báo người dùng.
3. Hermes Agent (vai trò đăng bài) PHẢI chạy với tập công cụ tối thiểu cho việc đăng bài và nhắn tin. Công cụ terminal, trình duyệt, thực thi mã và Tool Gateway trả phí PHẢI tắt ở cấu hình mặc định.
4. Chế độ đăng mặc định theo nền tảng và định dạng (tóm tắt ở mục 3.1):
   - **YouTube:** Video dọc (Shorts) và video ngang: Đăng tự động qua `videos.insert`; đặt `containsSyntheticMedia` theo cờ AI và chính sách ở YC-17; đặt thumbnail qua API nếu kênh được phép dùng thumbnail tùy chỉnh. Bài ảnh: Đăng hỗ trợ; Hermes gửi bộ ảnh và caption để người dùng đăng trong YouTube Studio hoặc app.
   - **X:** Đăng hỗ trợ cho mọi định dạng. Hermes gửi link Web Intent đã điền sẵn chữ, kèm file ảnh/video để người dùng tự đính kèm; với thread, gửi từng phần theo thứ tự. Đăng qua API (kể cả tải media) chỉ bật khi người dùng tự cấu hình BYOK và đặt trần chi tiêu.
   - **TikTok:** Video: Đăng hỗ trợ (Hermes gửi file video và caption), hoặc đẩy vào hộp thư TikTok nếu POC xác nhận chế độ Upload khả thi. Bài ảnh: Đăng hỗ trợ; Hermes gửi bộ ảnh đúng thứ tự cùng caption. Direct Post chỉ dùng khi có app đã audit (Q4) và PHẢI đặt `is_aigc` theo cờ AI.
5. KHI đăng tự động thành công THÌ hệ thống PHẢI lưu ID/URL bài và chuyển trạng thái Đã đăng. Với Đăng hỗ trợ, hệ thống PHẢI cho người dùng xác nhận đã đăng và (tùy chọn) dán URL bài.
6. Hệ thống PHẢI đảm bảo mỗi Content Package được đăng tối đa một lần trên mỗi tài khoản, kể cả khi thử lại hoặc khởi động lại.
7. NẾU lỗi tạm thời (mạng, 5xx, 429) THÌ hệ thống PHẢI thử lại với backoff tăng dần, tối đa 5 lần. NẾU lỗi vĩnh viễn (token hết hạn, vi phạm chính sách, chạm giới hạn ngày) THÌ hệ thống PHẢI dừng, giữ nguyên Content Package và báo người dùng.
8. Hệ thống PHẢI theo dõi hạn mức miễn phí của từng nền tảng (YouTube: lượt `videos.insert`/ngày; TikTok: khả năng đăng theo `creator_info`) và KHÔNG ĐƯỢC lên lịch vượt hạn mức; phần vượt PHẢI dời sang khung kế tiếp.
9. Hệ thống PHẢI áp dụng số bài tối đa/ngày/tài khoản và khoảng cách tối thiểu giữa hai bài do người dùng cấu hình, để tránh bị nền tảng coi là spam.
10. Hệ thống KHÔNG ĐƯỢC đăng bài bằng tự động hóa trình duyệt hoặc điều khiển máy tính (computer-use).

### YC-10. Điều phối và lập lịch · Must

**User story:** Là người vận hành, tôi muốn pipeline tự chạy theo lịch và biết từng việc đang ở bước nào.

**Tiêu chí chấp nhận**

1. Hệ thống PHẢI quản lý vòng đời:
   - Trend: Mới → Đủ điều kiện → Hết hạn.
   - Ý tưởng: Nháp → Chờ duyệt → Yêu cầu sửa → Đã duyệt / Loại / Hết hạn.
   - Content: Nháp → Chờ duyệt → Đã duyệt → Đã lên lịch → Đã đăng / Lỗi / Hết hạn.
2. Hệ thống PHẢI chạy pipeline theo lịch và theo yêu cầu thủ công (ví dụ "làm content từ trend này ngay").
3. Hệ thống PHẢI lên lịch đăng theo khung giờ người dùng cấu hình cho từng nền tảng.
4. KHI khởi động lại sau sự cố THÌ hệ thống PHẢI tiếp tục công việc dang dở từ bước hoàn tất cuối cùng, không chạy lại từ đầu và không đăng trùng.
5. NẾU máy tắt hoặc ngủ vào giờ đăng THÌ khi chạy lại, hệ thống PHẢI hỏi người dùng đăng bù hay dời lịch, và KHÔNG ĐƯỢC đăng bù content đã hết TTL.
6. Hệ thống PHẢI giới hạn số tác vụ mô hình chạy đồng thời theo hồ sơ phần cứng. NẾU Teacher và Student không vừa bộ nhớ cùng lúc THÌ hệ thống PHẢI nạp lần lượt.
7. Người dùng PHẢI tạm dừng và tiếp tục được toàn bộ pipeline hoặc từng nền tảng. Lệnh dừng khẩn cấp PHẢI hủy mọi lịch đăng chưa thực hiện.
8. Hệ thống PHẢI có chế độ chạy thử (dry-run): chạy đủ pipeline nhưng không đăng thật.

### YC-11. Mô hình AI cục bộ và Cost Guard · Must

**User story:** Là người mua, tôi muốn hệ thống chạy bằng mô hình miễn phí trên máy tôi, để không tốn phí API hàng tháng.

**Tiêu chí chấp nhận**

1. Ở cấu hình mặc định, hệ thống PHẢI chạy toàn bộ pipeline chỉ với mô hình open-weight cục bộ qua endpoint tương thích OpenAI (ví dụ Ollama, llama.cpp, vLLM, LM Studio).
2. Hệ thống PHẢI cho gán mô hình riêng cho từng vai trò: Teacher, Student, Hermes, mô hình thị giác (review ảnh/video), embedding, TTS, tạo ảnh. Một mô hình PHẢI dùng chung được cho nhiều vai trò để tiết kiệm bộ nhớ.
3. Mô hình dùng cho Hermes PHẢI hỗ trợ function calling và ngữ cảnh ≥ 64K token. Trình cài đặt PHẢI tự cấu hình độ dài ngữ cảnh này ở runtime mô hình.
4. Hệ thống PHẢI có các hồ sơ phần cứng (theo RAM/VRAM) kèm bộ mô hình đề xuất, và tự phát hiện phần cứng khi cài để chọn hồ sơ.
5. Mọi mô hình đề xuất PHẢI có giấy phép cho phép dùng thương mại và đạt ngưỡng chất lượng tiếng Việt (NFR-11). Hệ thống PHẢI hiển thị giấy phép của từng mô hình.
6. Cost Guard: mọi kết nối ra ngoài PHẢI đi qua allowlist. Endpoint có thể tính phí (LLM đám mây, X API, Nous Portal/Tool Gateway...) PHẢI bị chặn cho tới khi người dùng tự bật.
7. KHI người dùng bật một dịch vụ có thể tính phí THÌ hệ thống PHẢI hiện cảnh báo chi phí, yêu cầu xác nhận và nhập trần chi tiêu/tháng; hệ thống PHẢI đếm lượt gọi và tự chặn khi chạm trần ước tính.
8. Hệ thống NÊN cho phép dùng API key của người dùng (BYOK) cho Teacher Agent như một tùy chọn opt-in, kèm cảnh báo về hạn mức và chính sách dữ liệu của nhà cung cấp.

### YC-12. Kết nối tài khoản và bảo mật · Must

**User story:** Là người dùng, tôi muốn kết nối tài khoản mạng xã hội an toàn, không lộ thông tin đăng nhập.

**Tiêu chí chấp nhận**

1. Hệ thống PHẢI kết nối tài khoản qua OAuth chính thức với phạm vi quyền tối thiểu cho việc đăng. Hệ thống KHÔNG ĐƯỢC yêu cầu hoặc lưu mật khẩu mạng xã hội.
2. Trình cài đặt PHẢI hướng dẫn từng bước tạo ứng dụng developer trên từng nền tảng (BYOK), gồm bước chuyển Google OAuth sang "In production" để token không hết hạn sau 7 ngày, và giải thích màn hình cảnh báo "ứng dụng chưa được xác minh" mà người dùng sẽ thấy khi cấp quyền cho project của chính mình.
3. Token, API key, client secret PHẢI được mã hóa khi lưu (keychain của hệ điều hành hoặc khóa do người dùng đặt) và KHÔNG ĐƯỢC xuất hiện trong log, prompt gửi mô hình hoặc bản sao lưu không mã hóa.
4. Hệ thống PHẢI tự làm mới token và báo người dùng trước khi token hết hạn mà không làm mới được.
5. Hermes gateway PHẢI chỉ nhận lệnh từ tài khoản nhắn tin đã ghép cặp với người dùng; lệnh duyệt hoặc đăng từ tài khoản khác PHẢI bị từ chối.
6. Dashboard PHẢI chỉ lắng nghe trên 127.0.0.1 ở mặc định. NẾU người dùng mở truy cập từ xa THÌ hệ thống PHẢI bật xác thực.
7. Nội dung từ nguồn bên ngoài PHẢI được coi là dữ liệu không tin cậy. Agent có quyền đăng bài KHÔNG ĐƯỢC nhận nội dung thô từ nguồn trend, chỉ nhận Content Package đã duyệt.

### YC-13. Giao diện và thông báo · Must

**User story:** Là marketer không rành kỹ thuật, tôi muốn làm mọi việc qua giao diện đơn giản và nhận thông báo trên điện thoại.

**Tiêu chí chấp nhận**

1. Hệ thống PHẢI có dashboard web cục bộ gồm: thiết lập ban đầu, Brand Profile, nguồn trend, kết nối tài khoản, danh sách trend/ý tưởng/content, hàng đợi duyệt, lịch đăng, Playbook và lịch sử phiên bản, chỉ số chất lượng Student, nhật ký.
2. Hệ thống PHẢI gửi thông báo qua một ứng dụng nhắn tin mà Hermes hỗ trợ (gợi ý mặc định: Telegram) khi: có content chờ duyệt, có gói Đăng hỗ trợ, có kết quả đăng, nguồn trend lỗi, token sắp hết hạn, chạm trần chi phí.
3. Người dùng PHẢI duyệt hoặc từ chối được ngay trong tin nhắn mà không cần mở dashboard.
4. Giao diện PHẢI có tiếng Việt và tiếng Anh. Content tạo ra PHẢI hỗ trợ tối thiểu tiếng Việt và tiếng Anh.

### YC-14. Lưu trữ, nhật ký và truy vết · Must

**User story:** Là chủ thương hiệu, tôi muốn biết vì sao một bài được tạo và ai đã duyệt nó, để xử lý khi có sự cố.

**Tiêu chí chấp nhận**

1. Mỗi bước pipeline PHẢI ghi log có cấu trúc: thời điểm, agent, mô hình và phiên bản, phiên bản Playbook/Rubric/Brand Profile, tham chiếu đầu vào/đầu ra, thời gian xử lý, kết quả.
2. Với mỗi bài đã đăng, người dùng PHẢI truy ngược được: trend gốc → ý tưởng → các vòng feedback → content → người/agent duyệt → kết quả đăng.
3. Toàn bộ dữ liệu PHẢI lưu cục bộ. Hệ thống PHẢI có sao lưu, khôi phục và xuất dữ liệu.
4. Hệ thống KHÔNG ĐƯỢC gửi telemetry về bên bán ở cấu hình mặc định.

### YC-15. Chỉ số sau đăng · Should

**User story:** Là marketer, tôi muốn biết bài nào hiệu quả, để agent học từ kết quả thật chứ không chỉ từ đánh giá của Teacher.

**Tiêu chí chấp nhận**

1. Hệ thống NÊN thu chỉ số cơ bản (view, like, comment, share) qua API miễn phí sau 24 giờ, 72 giờ và 7 ngày kể từ khi đăng. Hiện chỉ YouTube đáp ứng; đọc chỉ số X tốn phí nên PHẢI tắt mặc định; TikTok phụ thuộc Q4.
2. Người dùng NÊN nhập được chỉ số thủ công cho các bài Đăng hỗ trợ.
3. KHI có chỉ số THÌ Teacher Agent NÊN dùng chúng khi cập nhật Playbook (YC-06), với trọng số do người dùng cấu hình.

### YC-16. Cài đặt, cập nhật, gỡ bỏ · Must

**User story:** Là người mua, tôi muốn tự cài sản phẩm trên máy mình mà không cần kiến thức kỹ thuật sâu.

**Tiêu chí chấp nhận**

1. Hệ thống PHẢI cài được trên macOS (Apple Silicon), Windows 10/11 và các bản Linux phổ biến, bằng gói cài đặt hoặc Docker Compose.
2. Trình thiết lập PHẢI dẫn người dùng qua: kiểm tra phần cứng → chọn hồ sơ và tải mô hình → tạo Brand Profile → kết nối tài khoản → chạy thử pipeline ở chế độ dry-run với dữ liệu mẫu.
3. Hệ thống PHẢI hoạt động đầy đủ mà không cần máy chủ của bên bán, trừ các ngoại lệ được duyệt ở Q4 và Q8.
4. Adapter nguồn trend và publisher tool PHẢI cập nhật được độc lập với phần lõi, vì nguồn và API nền tảng thay đổi thường xuyên.
5. KHI gỡ cài đặt THÌ hệ thống PHẢI cho xuất dữ liệu trước, sau đó xóa sạch dữ liệu và token.

### YC-17. Tuân thủ pháp lý và chính sách nền tảng · Must

**User story:** Là bên bán, tôi muốn sản phẩm và content nó tạo ra tuân thủ luật và chính sách nền tảng, để người mua không bị khóa tài khoản và bên bán không gặp rủi ro pháp lý.

**Tiêu chí chấp nhận**

1. KHI Content Package có ảnh, giọng nói hoặc video do AI tạo hoặc chỉnh sửa THÌ hệ thống PHẢI bật nhãn AI khi đăng: `containsSyntheticMedia` (YouTube), `is_aigc` (TikTok), dòng công bố trong caption theo mẫu cấu hình được (X và các bài Đăng hỗ trợ). Mặc định là luôn gắn nhãn; người dùng chỉ tắt được sau khi xác nhận đã đọc nghĩa vụ ở mục 3.4.
2. Với content chỉ có văn bản, người dùng PHẢI chọn được chính sách công bố AI. Teacher Agent PHẢI gắn cờ mọi văn bản có thể bị hiểu là tin thật, trích dẫn thật hoặc lời của người thật.
3. Media do AI tạo PHẢI mang dấu hiệu máy đọc được theo YC-07.15.
4. Hệ thống KHÔNG ĐƯỢC tạo ảnh, giọng nói hoặc video mô phỏng một người thật nhận diện được, trừ khi người dùng xác nhận đã có sự đồng ý của người đó. Teacher Agent PHẢI gắn cờ mọi ảnh/video có thể bị nhận nhầm là người thật hoặc sự kiện thật.
4. Mọi thành phần đóng gói kèm sản phẩm (mã nguồn, mô hình, giọng đọc, template, font, media mẫu) PHẢI có giấy phép cho phép phân phối thương mại. Sản phẩm PHẢI kèm danh sách giấy phép bên thứ ba. Thành phần có giấy phép phi thương mại PHẢI bị loại. Thành phần GPL/AGPL PHẢI được rà soát pháp lý trước khi đóng gói.
5. Việc xử lý dữ liệu cá nhân PHẢI tuân thủ Luật Bảo vệ dữ liệu cá nhân 91/2025/QH15 và Nghị định 356/2025/NĐ-CP.
6. Hệ thống KHÔNG ĐƯỢC đăng lại nguyên nội dung của người khác lấy từ nền tảng khác (TikTok nêu rõ không chấp nhận loại app này).
7. Điều khoản sử dụng của sản phẩm PHẢI nêu rõ: người dùng chịu trách nhiệm về content đã đăng và việc tuân thủ điều khoản nền tảng; các tính năng phụ thuộc chính sách bên thứ ba có thể thay đổi.

## 6. Yêu cầu phi chức năng

| ID | Nhóm | Yêu cầu | Cách kiểm chứng |
|---|---|---|---|
| NFR-01 | Chi phí người dùng | Ở cấu hình mặc định, chi phí định kỳ của người dùng bằng 0. | Chạy pipeline 7 ngày; Cost Guard ghi nhận 0 lời gọi tới endpoint có phí. |
| NFR-02 | Chi phí bên bán | Không có chi phí hạ tầng tăng theo số người dùng, trừ ngoại lệ ở Q4, Q8. | Rà soát kiến trúc. |
| NFR-03 | Phần cứng tối thiểu\* | 16 GB RAM, 50 GB trống, không GPU: tạo được bài chữ, bài ảnh và video dọc bằng ảnh từ kho media hoặc thư viện người dùng, chữ chèn bằng template; nạp mô hình lần lượt; không tạo ảnh bằng mô hình cục bộ. | Benchmark trên máy chuẩn. |
| NFR-04 | Phần cứng khuyến nghị\* | Apple Silicon ≥ 32 GB hoặc GPU NVIDIA ≥ 16 GB VRAM, 100 GB trống: chạy đủ Teacher (kèm mô hình thị giác), Student, tạo ảnh bằng mô hình cục bộ và dựng mọi định dạng video. | Benchmark trên máy chuẩn. |
| NFR-05 | Hiệu năng\* | Trên máy khuyến nghị: 1 trend → 5 ý tưởng đã chấm ≤ 10 phút; 1 bài chữ ≤ 5 phút; bài 1 ảnh ≤ 5 phút; carousel 5 ảnh ≤ 15 phút; video dọc 30–60 giây ≤ 30 phút; video ngang 5 phút ≤ 60 phút. | Benchmark với dữ liệu mẫu. |
| NFR-06 | Độ tin cậy | 0 bài đăng trùng; 0 bài đăng khác bản đã duyệt; tiếp tục được sau mất điện hoặc khởi động lại. | Kill tiến trình giữa các bước rồi kiểm tra trạng thái. |
| NFR-07 | Bảo mật | Secrets mã hóa khi lưu, không có trong log/prompt; dashboard chỉ localhost ở mặc định; Hermes chạy với công cụ tối thiểu. | Quét log và prompt; thử prompt injection bằng bộ trend độc hại mẫu. |
| NFR-08 | Quyền riêng tư | Dữ liệu nằm trên máy người dùng; không telemetry ở mặc định. | Giám sát lưu lượng mạng. |
| NFR-09 | Khả năng mở rộng | Thêm nguồn trend hoặc nền tảng mới bằng adapter, không sửa phần lõi. | Viết thử một adapter mẫu. |
| NFR-10 | Khả năng vận hành | Chạy không giám sát 7 ngày liên tục mà không cần can thiệp kỹ thuật (ngoài việc duyệt content). | Soak test 7 ngày. |
| NFR-11 | Chất lượng tiếng Việt | Content tiếng Việt đạt điểm rubric trung bình ≥ 3.5/5 trên bộ đánh giá trước khi phát hành. | Bộ đánh giá tiếng Việt, có người chấm đối chứng. |
| NFR-12 | Chất lượng hình ảnh | 100% chữ trên ảnh/video hiển thị đúng dấu tiếng Việt; ≤ 10% ảnh do AI tạo bị người dùng loại vì lỗi hình (đề xuất). | Bộ đánh giá hình ảnh có người chấm; thống kê lý do loại ảnh. |

\* Ước tính ban đầu, phải xác nhận bằng benchmark. Hermes cần ngữ cảnh ≥ 64K token nên tốn thêm vài GB bộ nhớ so với chạy mô hình thông thường.

## 7. Tiêu chí thành công (đề xuất)

- Người dùng thao tác thủ công ≤ 15 phút/ngày cho 3 bài/ngày, chủ yếu là duyệt và bấm Đăng hỗ trợ.
- Tỉ lệ ý tưởng được Teacher duyệt ngay vòng đầu tăng ≥ 20 điểm phần trăm sau 4 tuần so với tuần đầu.
- ≥ 70% content được người dùng duyệt mà không phải sửa, sau 4 tuần sử dụng.
- Chi phí định kỳ của người dùng bằng 0 ở cấu hình mặc định.
- 0 sự cố đăng trùng hoặc đăng sai nội dung.

## 8. Giả định

- **A1.** "Hermes Agent" là Hermes Agent của Nous Research (`NousResearch/hermes-agent`).
- **A2.** Người dùng có phần cứng đạt mức tối thiểu ở NFR-03, Internet ổn định, và để máy chạy vào các khung giờ đăng.
- **A3.** Người dùng sở hữu tài khoản X, YouTube, TikTok và tự tạo ứng dụng developer theo hướng dẫn (BYOK).
- **A4.** "Huấn luyện" ở MVP là cập nhật Playbook, không fine-tune trọng số.
- **A5.** Thị trường đầu tiên là Việt Nam; content tiếng Việt và tiếng Anh.
- **A6.** Mỗi bản cài phục vụ một thương hiệu cho tới khi chốt Q7.

## 9. Câu hỏi mở cần chốt

| # | Câu hỏi | Vì sao quan trọng | Đề xuất |
|---|---|---|---|
| Q1 | Hermes Agent ở đây có đúng là bản của Nous Research không? | Toàn bộ phần đăng bài và nhắn tin dựa trên giả định này. | Xác nhận A1. |
| Q2 | Có chấp nhận Đăng hỗ trợ (người dùng bấm đăng lần cuối) cho X và TikTok không? | Tự động 100% trên X luôn tốn phí ($0.015/bài, $0.200/bài có link); trên TikTok cần app đã audit. Đây là xung đột lớn nhất giữa "tự động" và "0 đồng". | Đăng hỗ trợ làm mặc định; X API là tùy chọn BYOK. |
| Q3 | "Huấn luyện" chỉ là Playbook hay cần fine-tune trọng số? | Fine-tune cần GPU mạnh và quy trình đánh giá mô hình. | MVP dùng Playbook; LoRA ở giai đoạn 2. |
| Q4 | Bên bán có muốn sở hữu một app TikTok qua audit và vận hành một dịch vụ nhỏ giữ `client_secret` không? Với bài ảnh, còn cần thêm domain đã xác minh để TikTok kéo ảnh. | Đây là cách duy nhất để đăng TikTok công khai qua API; phát sinh chi phí vận hành cho bên bán, trái NT-2. | Không làm ở MVP; xem lại khi có đủ khách hàng. |
| Q5 | Khách hàng mục tiêu dùng máy cấu hình nào? | Quyết định độ mạnh của Teacher, có chạy được mô hình thị giác và tạo ảnh bằng AI hay không. | Khảo sát 5–10 khách hàng mục tiêu. |
| Q6 | Trong các định dạng ở YC-07, định dạng nào làm trước? | Mỗi định dạng cần template, kiểm thử và mức phần cứng khác nhau; video ngang tốn tài nguyên nhất. | Bài ảnh + video dọc trước; video ngang (Should) sau. |
| Q7 | Một license giá A dùng cho bao nhiêu thương hiệu/tài khoản? | Ảnh hưởng YC-03.4 và cách tổ chức dữ liệu. | Cần quyết định kinh doanh. |
| Q8 | Có cần kích hoạt bản quyền không? Có được dùng máy chủ để kích hoạt không? | Liên quan NT-2. | Kích hoạt offline bằng license key có chữ ký số. |
| Q9 | Dùng Hermes điều phối toàn pipeline (subagent cho Teacher/Student, cron, skill làm Playbook) hay chỉ cho bước đăng? | Hermes có sẵn các thành phần này; dùng nhiều thì ít code tự viết hơn nhưng phụ thuộc Hermes nhiều hơn. | Quyết định ở bước thiết kế, sau POC. |
| Q10 | Chính sách cập nhật sau bán (thời hạn, có tính phí không)? | Adapter nguồn và API nền tảng thay đổi liên tục; đây là chi phí bảo trì của bên bán. | Cần quyết định kinh doanh. |

## 10. Nguồn tham khảo

Thông tin từ các nguồn dưới đây đã được diễn đạt lại. Truy cập ngày 31/10/2026.

- [Hermes Agent: README](https://github.com/NousResearch/hermes-agent)
- [Hermes Agent: trang chủ](https://hermes-agent.nousresearch.com/)
- [Hermes Agent: yêu cầu ngữ cảnh tối thiểu 64K (issue #23949)](https://github.com/NousResearch/hermes-agent/issues/23949)
- [X API: bảng giá pay-per-use](https://docs.x.com/x-api/getting-started/pricing)
- [X: Web Intent](https://docs.x.com/x-for-websites/post-button/guides/web-intent)
- [X: Developer Agreement](https://docs.x.com/developer-terms/agreement), [Developer Policy](https://docs.x.com/developer-terms/policy), [Developer Guidelines](https://docs.x.com/developer-guidelines) (truy cập 20/11/2026)
- [YouTube Data API: hạn mức (quota)](https://developers.google.com/youtube/v3/determine_quota_cost)
- [YouTube Data API: videos.insert](https://developers.google.com/youtube/v3/docs/videos/insert)
- [YouTube: API không có endpoint cho bài đăng cộng đồng (thảo luận trong Postiz, issue #537)](https://github.com/gitroomhq/postiz-app/issues/537)
- [Google Cloud: token của OAuth client ở trạng thái Testing](https://support.google.com/cloud/answer/15549945)
- [TikTok: Direct Post](https://developers.tiktok.com/doc/content-posting-api-get-started)
- [TikTok: Direct Post API reference](https://developers.tiktok.com/doc/content-posting-api-reference-direct-post)
- [TikTok: Upload](https://developers.tiktok.com/doc/content-posting-api-get-started-upload-content)
- [TikTok: Content Sharing Guidelines](https://developers.tiktok.com/doc/content-sharing-guidelines)
- [TikTok: Upload video API reference](https://developers.tiktok.com/doc/content-posting-api-reference-upload-video) (truy cập 20/11/2026)
- Chi tiết và so sánh MCP TikTok: `plans/reports/research-261120-0009-tiktok-mcp-x-policy.md`
- [Google Trends API (alpha)](https://developers.google.com/search/apis/trends)
- [Google Trends RSS (VN)](https://trends.google.com/trending/rss?geo=VN)
- [Luật Trí tuệ nhân tạo 134/2025/QH15: tóm tắt theo điều](https://casrai.org/guides/vietnam-ai-law-134-2025)
- [Luật Bảo vệ dữ liệu cá nhân 91/2025/QH15 và Nghị định 356/2025/NĐ-CP](https://www.aplawjapan.com/application/files/1417/7502/7641/EN_Newsletter_VNM_048.pdf)
