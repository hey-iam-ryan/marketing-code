# Nghiên cứu: chính sách X, nhãn AI và Publisher X (T077)

Thời điểm kiểm: **2026-11-19**. Người soạn: worker OpenCode, cho Hậu (`tranhau2005`), Issue **#379**.
Đây là **bản nháp** để chủ việc quyết định; không sửa `tasks/`, `docs/roadmap.md`, `docs/requirements.md`,
code, skill hay infra. Mọi kết luận dưới đây kèm link và ngày kiểm; chỗ không kiểm được ghi rõ.

## Kết luận

1. **Giữ Web Intent cho kênh EN; chưa dựng Publisher X bằng API.** Ở quy mô 1–3 bài/ngày, API chỉ tốn
   khoảng **0,47–1,40 USD/tháng**, nhưng nó biến tài khoản thành "automated account" (nhãn + bio + liên kết
   người vận hành), đụng lệnh cấm **tự động đăng về trending topics**, và kéo theo nghĩa vụ phạm vi
   pay-per-use. Web Intent giữ người bấm đăng, nên tránh cả ba rủi ro này với chi phí 0.
2. **Làm 6 việc nhỏ với Web Intent** (mục 5): bắt link dạng domain trần, đếm ký tự theo trọng số X,
   mã hóa `%20`, chặn kênh không phải EN, nhắc nhãn "Made with AI", và gắn khung giờ EN (16:00–19:00 ET,
   ưu tiên Thứ Năm/Sáu theo phase 05).
3. **Nếu Giám đốc duyệt chi phí**, chỉ nên chạy spike 1 tháng với trần 5 USD, tắt auto-recharge, không đọc
   metrics định kỳ, không reply/quote/mention; điều kiện cụ thể ở mục 6.
4. **Ba phát hiện chính sách quan trọng nhất**: (a) tự động đăng về trending topics bị cấm; (b) AI reply bot
   cần chấp thuận trước bằng văn bản; (c) tài liệu chính thức của X **mâu thuẫn nhau** về việc có cần chấp
   thuận cho reply do AI sinh hay không.

## 1. Automation Rules và Developer Agreement hiện hành

Automation Rules (Help Center) ghi "Updated April 2026"; nguồn thứ cấp nói bản tiếng Nhật vẫn là bản 2017 nên
chỉ bản tiếng Anh có giá trị. Các dòng áp dụng trực tiếp:

| Hành vi | Quy định hiện hành | Nguồn |
|---|---|---|
| Đăng bài tự động của chính tài khoản | Được, "for entertainment, informational, or novelty purposes", nếu không trùng lặp/spam | Automation Rules, mục II.B |
| Tự động đăng về trending topics | **Cấm**: "You may not automatically post about trending topics on X, or use automation to attempt to influence or manipulate trending topics." | Automation Rules, mục I.A |
| Reply/mention tự động | Chỉ khi người nhận đã opt-in (đã reply bài bạn hoặc DM bạn trước); tối đa 1 reply/lần; phải có cách opt-out; **cấm** reply chỉ dựa trên tìm từ khóa | Automation Rules, mục II.B.2 |
| AI reply bot | Cần **chấp thuận trước, bằng văn bản và rõ ràng** của X | Automation Rules, mục II.B.3 |
| Like, ẩn reply, bulk follow, thêm List hàng loạt | Cấm tự động | Automation Rules, mục I.A và II.D |
| DM tự động | Chỉ sau khi người dùng DM bạn trước; có opt-out | Automation Rules, mục II.C |
| Automation ngoài API (script trình duyệt, scraping) | **Cấm**, có thể khóa vĩnh viễn | Automation Rules (Don't) và Developer Guidelines |

Từ **23/02/2026**, API self-serve còn chặn ở tầng kỹ thuật: "Replies via the API are only permitted if the
replying account has been explicitly summoned by the original post's author" (tác giả gốc @mention hoặc quote
bài của bạn). Reply vào bài của chính mình vẫn được, nên thread tự nối vẫn chạy. Việc này không ảnh hưởng
T077 vì mình không làm reply bot, nhưng phải ghi để sau này không thêm tính năng trả lời.

Developer Agreement (bản **27/04/2026**) có 4 điều ảnh hưởng thiết kế:

- Điều II.A: giấy phép dùng API là **revocable**, chỉ trong phạm vi "as explicitly approved by X"; mô tả use
  case khi đăng ký là **ràng buộc**, đổi mục đích phải xin duyệt lại.
- Điều III.A(e): không được "provide use of the X API on a service bureau, rental or managed services basis",
  không được đưa token/key của mình cho bên thứ ba. Điều này đụng thẳng hướng bán Agent2Mkt dạng SaaS.
- Điều III.L và III.M: Pay-Per-Use chỉ dành cho "hobbyists, commercial prototyping, initial development,
  early-stage X product integrations, and supporting applications with a limited number of end-users"; vượt
  phạm vi phải lên **Enterprise**.
- Điều VII.F: Paid Service gắn với **một tài khoản X**, không chuyển được sang tài khoản khác.

Developer Policy bổ sung: dịch vụ có write action **phải** theo Automation Rules; app đăng thay người dùng phải
"show exactly what will be published" trước khi đăng (Web Intent đáp ứng đúng câu này); bot dùng API phải nói
rõ là bot và ai chịu trách nhiệm.

## 2. Bài do AI viết, bot trả lời AI và nhãn nội dung AI

**Bài viết do AI sinh (text)**: X không có quy định cấm và **không bắt buộc** gắn nhãn cho text. Luật chơi
nằm ở hành vi: không spam, không trùng lặp, không tự động đăng về trend, không mạo danh người thật.

**Nhãn "Made with AI"**: có từ 03/03/2026, chủ yếu là toggle tự nguyện trong composer (Content disclosure),
gắn được trước hoặc sau khi đăng. X cũng tự gắn nhãn khi phát hiện ảnh/video AI (báo cáo 03/2026; nhãn tự
gắn thì người dùng không tắt được), và đang thử nhãn AI chi tiết hơn (công bố 11/11/2026). Trang Media
Literacy Action Plan (07/2026) nói X đã mở rộng nhãn cho "manipulated and AI-generated media", gồm "Made with
AI", để người dùng EU nhận diện nội dung tổng hợp. X **không** đặt nghĩa vụ gắn nhãn cho mọi bài AI; nhưng Luật
AI Việt Nam (Điều 11, hiệu lực 01/03/2026, theo `docs/requirements.md:142`) vẫn yêu cầu công bố khi nội dung
có thể gây nhầm lẫn, nên với ảnh/video AI trông như thật thì nên gắn.

**Qua API**: `POST /2/tweets` có trường `made_with_ai` (boolean), mô tả "Disclose that the tweet contains
AI-generated media". Đây là **media**, không phải nhãn cho text; và **Web Intent không có tham số này** — người
đăng phải tự bật toggle. Đây là lý do phải nhắc Giám đốc trong tin duyệt (mục 5).

**Bot trả lời AI — tài liệu X mâu thuẫn**: Automation Rules nói rõ "the deployment or operation of any AI reply
bot requires prior written and explicit approval from X". Nhưng cùng trang Developer Guidelines, mục
"AI-Generated Content & Replies", lại viết "**No written approval from X is needed** as long as you follow X's
automation rules and these Developer Guidelines", trong khi danh sách "Do" ở cuối trang lại ghi "Get approval
for AI-generated replies". Một nhân viên X trên forum ngày 05/10/2026 cũng khẳng định reply do AI sinh "need
prior approval from X before you deploy them". **Kết luận an toàn**: coi như bắt buộc chấp thuận trước; T077
không làm bot trả lời nên không cần hành động, chỉ ghi nhận và hỏi lại X nếu sau này đổi phạm vi.

## 3. Giá, gói và hạn mức API so với trần 5 USD/tháng (D12)

X API v2 hiện là **pay-per-usage, mua credit trước, không có gói thuê bao cho đăng ký mới**. Bảng giá chính
thức (đọc 2026-11-19):

| Hạng mục | Đơn giá | Ghi chú |
|---|---|---|
| Post: Create | **0,015 USD/lượt** | Bài text thường |
| Post: Create (with URL) | **0,200 USD/lượt** | Gấp 13,3 lần; D12 cấm link trong bài nên không dùng |
| Post: Create (summoned) | 0,010 USD/lượt | Bài có @mention/quote được "summon" |
| Posts: Read | 0,005 USD/resource | Đọc bài người khác |
| Owned Reads (bài của chính mình) | **0,001 USD/resource** | Rẻ hơn 5 lần; dùng cho metrics kênh nhà |
| Trends | 0,010 USD/lượt | Nên tiếp tục tắt mặc định |
| DM/User interaction | 0,015 USD/lượt | Không dùng |

Cách tính với trần **5 USD/tháng**:

| Nhịp đăng | Bài/tháng | Chi phí bài | Còn lại cho đọc |
|---|---|---|---|
| 1 bài/ngày | 30 | **0,45 USD** | 4,55 USD |
| 2 bài/ngày | 60 | **0,90 USD** | 4,10 USD |
| 3 bài/ngày | 90 | **1,35 USD** | 3,65 USD |
| 10 bài/ngày | 300 | 4,50 USD | 0,50 USD |
| Trần lý thuyết | **333 bài** | 5,00 USD | 0 |

Đọc metrics: nếu mỗi ngày đọc lại toàn bộ 90 bài của tháng, trong 28 ngày, thì 90 × 28 = 2.520 owned reads ≈
**2,52 USD**, tức ăn một nửa ngân sách. Vì vậy v1 **không đọc metrics định kỳ**, hoặc chỉ đọc 1 lần/tuần.
Nếu đọc bằng giá thường 0,005 USD/resource thì cùng khối lượng là **12,60 USD**, vượt trần.

Hạn mức kỹ thuật (không phải chi phí):

- `POST /2/tweets`: 10.000 request/24 giờ mỗi app, **100 request/15 phút mỗi user**.
- Media upload: 500 request/15 phút mỗi user; một bài tối đa **4 ảnh**, 1 GIF, hoặc 1 video.
- Text tối đa **280 ký tự** trừ khi tài khoản có X Premium.
- Post reads bị trần **3 triệu/tháng** ở gói pay-per-use.
- Khử trùng lặp trong **24 giờ UTC**: đọc cùng một resource hai lần chỉ tính tiền một lần.
- Trang Create Post **không có tham số hẹn giờ**; nếu dùng API, Ops phải tự giữ lịch và gọi đúng giờ.
- Quote post (`quote_tweet_id`) **chỉ có ở Enterprise**, không có ở self-serve.

Ba điều kiện đi kèm trần 5 USD: (1) đặt **spending limit 5 USD** trong Developer Console (chặn theo chu kỳ
tháng); (2) **tắt auto-recharge** để credit cạn là dừng; (3) theo dõi `GET /2/usage/tweets` và cảnh báo ở 80%.
Credit có thể âm nhẹ; khi âm, request bị chặn tới khi nạp bù.

## 4. Hiện trạng Web Intent trong repo

`services/ops/x_intent.py` (77 dòng) chỉ dựng URL, không gọi mạng, không giữ token. Hành vi hiện tại:

- Endpoint `https://x.com/intent/post`, `MAX_TEXT_LENGTH = 280`, đếm **code point**
  (`services/ops/x_intent.py:21-23,57`).
- Chặn nội dung có `http://`, `https://`, `www.` bằng regex
  (`services/ops/x_intent.py:30,46-48,59`).
- Mã hóa bằng `urlencode` mặc định (dấu cách thành `+`) (`services/ops/x_intent.py:61`).
- `build_intent(content_id, text)` không biết kênh, không biết media, không biết nhãn AI
  (`services/ops/x_intent.py:64-77`).
- **Chưa nối vào luồng duyệt/đăng**: không file nào trong `approvals.py`, `runner.py`, `dispatcher.py` import
  `x_intent`; chỉ test, README và `docs/dry-run-t019.md` nhắc tới. Đây là khoảng trống lớn nhất so với câu
  "Ops gửi link soạn sẵn" của phase 06.
- Test hiện có 12 ca (`services/ops/test_x_intent.py`), phủ Unicode, ký tự đặc biệt, 280/281, rỗng, link.

Hai điểm tài liệu cần chủ việc biết (không sửa trong task này):

- `docs/design-phong-marketing-ai.md:220` viết "gửi link đã điền sẵn chữ **kèm file media**". Web Intent
  **không đính kèm media**; `docs/requirements.md:88` mới là câu đúng. Cần sửa design doc ở task khác.
- Từ khoảng **22/04/2026**, Web Intent yêu cầu **đăng nhập X**; người chưa đăng nhập thấy "Page doesn't
  exist". Tin duyệt phải nhắc điều này, nếu không Giám đốc mở link trên máy mới sẽ tưởng link hỏng.

## 5. Sáu cải tiến nhỏ cho Web Intent (kênh EN)

Tất cả đều sửa được trong `x_intent.py` + test, không chạm luồng đăng, không cần token.

| # | Việc | Vì sao | Test cần thêm |
|---|---|---|---|
| 1 | Chuẩn hóa NFC/NFKC, bỏ ký tự vô hình (Cf, zero-width) **trước** khi kiểm link; thêm regex bắt domain trần (`a.vn`, `bit.ly/x`, `x.com/foo`) | Regex hiện tại bỏ sót domain không có scheme/www, và có thể bị né bằng ký tự fullwidth/zero-width. Lọt link là vi phạm D12 (link để ở bio); nếu sau này đăng qua API, bài có link tốn 0,200 USD thay vì 0,015 USD | `a.vn`, `bit.ly/x`, `ｈｔｔｐｓ://x`, `ht\u200btp://x` đều bị chặn; câu có "e.g." không bị chặn nhầm |
| 2 | Đổi `urlencode` sang `quote_via=quote` để dấu cách thành `%20` | Tài liệu X dùng `%20`; một số trình duyệt/app đọc `+` thành dấu cộng, làm sai nội dung đã duyệt | URL không còn `+` cho dấu cách; dấu `+` thật trong text vẫn thành `%2B` |
| 3 | Đếm **trọng số X** thay vì code point, hoặc đặt `MAX_TEXT_LENGTH = 275` và từ chối nếu vượt | X cân emoji/CJK nặng 2; 280 emoji sẽ bị X từ chối dù code point = 280. Thư viện X dùng để đếm là `twitter-text` | 280 ASCII đạt; 281 ASCII lỗi; 141 emoji lỗi; chuỗi Việt + 1 emoji đạt |
| 4 | Thêm tham số `channel="en"` bắt buộc, lỗi nếu khác `en` | D11: X chỉ dùng cho kênh EN. API hiện tại không có gì ngăn gọi cho `vn-0001` | `build_intent(..., channel="vn")` ném `IntentError`; `channel="en"` chạy |
| 5 | Trả thêm `needs_ai_label` và `max_images` trong `IntentLink`; tin duyệt nhắc "bật Made with AI" và "tối đa 4 ảnh" | Web Intent không có tham số nhãn AI và không đính kèm media; manifest đã có `ai_disclosure.synthetic_images` (`services/ops/package.py:326-333`) để quyết định nhắc hay không | `needs_ai_label=True` khi manifest có `synthetic_images=true`; media quá 4 ảnh bị cảnh báo |
| 6 | Thêm `slot_hint`/`publish_after`: tính khung EN 16:00–19:00 `America/New_York`, ưu tiên Thứ Năm/Sáu; ghi khung vào tin duyệt và vào `ops_queue` để không gửi lại link cũ | Phase 05 đặt khung EN nhưng đợt này chỉ làm YouTube; X cần nhắc đúng giờ thay vì để Giám đốc tự nhớ. Ghi khóa `(content_id, slot)` tránh gửi 2 link gây đăng 2 lần | Đổi giờ UTC→ET đúng mùa; 15:59 ET chọn 16:00 cùng ngày; gửi lại cùng slot trả "đã gửi trước đó" |

Ghi chú thiết kế cho #6: dùng `zoneinfo` (Python 3.12 trong `services/ops/Dockerfile`), không thêm thư viện;
cấu hình `PUBLISH_SLOTS_EN` và `PUBLISH_TIMEZONE_EN=America/New_York`, không đặt biến thì giữ hành vi hiện tại.
Không cần LLM cho việc chọn khung giờ.

Endpoint: docs chính thức ghi `x.com/intent/tweet`; code dùng `x.com/intent/post` và cả hai đều trả 307 về trang
đăng nhập khi chưa đăng nhập (kiểm 2026-11-19; `twitter.com/intent/tweet` 301 sang `x.com/intent/tweet`). Giữ
`/intent/post`, thêm test khẳng định host là `x.com`.

## 6. Có nên dựng Publisher X bằng API ngay không?

**Không, ở thời điểm này.** Bảng đánh đổi:

| Yếu tố | Web Intent (hiện tại) | API Publisher |
|---|---|---|
| Chi phí | 0 USD | 0,45–1,40 USD/tháng ở nhịp 1–3 bài/ngày |
| Người bấm đăng | Giám đốc | Máy, sau khi Giám đốc duyệt |
| Nhãn "Automated account" | Không cần (người thực hiện hành vi) | **Phải bật**, kèm bio và liên kết tài khoản người; nhãn này X còn ghi "currently in testing", menu có thể không có |
| Tự động đăng về trend | Không phải automation | Có rủi ro bị đọc là vi phạm lệnh cấm trend topics, vì toàn bộ pipeline chạy từ trend |
| Ràng buộc pháp lý | Nhẹ hơn (vẫn theo X Rules) | Mô tả use case ràng buộc; pay-per-use chỉ cho prototype/early-stage; bán SaaS nhiều khách phải Enterprise; cấm service-bureau |
| Công sức | Đã có, chỉ cần nối | Developer account, app, OAuth 2.0 user token (`tweet.write`, `users.read`, `tweet.read`), refresh token, lưu file 600 ngoài repo, spending limit, kill switch |
| Rủi ro đăng đôi | Không (người bấm) | Có; phải thêm idempotency và đối soát |
| Lợi ích thật | Đủ cho 1–3 bài/ngày | Đăng đúng giờ kể cả khi Giám đốc bận; gắn `made_with_ai` tự động; lấy metrics rẻ |

Điều kiện để **mở lại quyết định** (đề xuất, Giám đốc chốt):

1. Kênh EN đã có **≥ 8–12 bài** đăng qua Web Intent và có ít nhất 4 tuần số liệu.
2. Giám đốc duyệt rõ chi phí, chấp nhận nhãn Automated + bio, và chấp nhận rằng X có thể gắn nhãn AI tự động.
3. Có developer account + app; token lưu ngoài repo quyền 600; có quy trình refresh và thu hồi.
4. Đặt **spending limit 5 USD**, **tắt auto-recharge**, `GET /2/usage/tweets` cảnh báo 80%.
5. v1 API chỉ đăng bài text/ảnh đã duyệt, không reply, không quote, không @mention, không trend topics,
   `made_with_ai` lấy từ `ai_disclosure`, tối đa 4 ảnh, không đọc metrics hoặc chỉ đọc tuần.
6. Có kill switch và tiêu chí dừng: vượt 5 USD, 403 liên tiếp, hay X cảnh báo chính sách là tắt ngay.

Nếu đủ 6 điều kiện, làm **spike 1 tháng**: 1 bài/ngày, tổng dự kiến 0,45 USD + 0,03 USD đọc bài nhà, rồi
quyết định giữ hay bỏ. Không làm bot trả lời trong mọi trường hợp (phase 06 đã chốt).

## 7. Đối chiếu `docs/requirements.md` mục 3 (X)

Không sửa file; bảng dưới chỉ để chủ việc cập nhật sau.

| Câu trong requirements (dòng) | Trạng thái | Ghi chú |
|---|---|---|
| API tính phí theo lượt, mua credit trước, không gói thuê bao (87) | **Đúng, cần thêm** | Đúng cho đăng ký mới; changelog 23/02/2026 vẫn nhắc "legacy Free, Basic, Pro" cho tài khoản cũ |
| Tạo 1 bài 0,015 USD (87) | **Đúng** | Thêm mức 0,010 USD cho bài "summoned" |
| Bài có URL 0,200 USD (87) | **Đúng** | Lý do mạnh nhất để giữ D12 "không link trong bài" |
| Đọc 1 bài 0,005 USD (87) | **Đúng, cần thêm** | Bài của chính mình là Owned Reads 0,001 USD; khử trùng lặp 24 giờ |
| Trends 0,010 USD/lượt (87) | **Đúng** | Giữ tắt mặc định |
| Web Intent điền sẵn chữ, hashtag, URL; người dùng bấm đăng (88) | **Đúng, thiếu điều kiện** | Từ ~22/04/2026 phải đăng nhập X; chưa đăng nhập thấy "Page doesn't exist" |
| Web Intent không đính kèm được ảnh/video (88) | **Đúng theo tài liệu, chưa thử thực tế** | Docs chỉ có `text`, `url`, `hashtags`, `via`, `related`, `in_reply_to`; không có tham số media. Muốn chắc: thử 1 lần với tài khoản thật |
| Một bài tối đa 4 ảnh (89) | **Đúng** | Create Post: 4 ảnh, 1 GIF hoặc 1 video |
| Không thể đăng tự động lên X với chi phí 0 (90) | **Đúng** | Chỉ Web Intent là 0 đồng, nhưng có người bấm |
| Đăng qua API là tùy chọn BYOK có trần chi tiêu (90) | **Đúng, thiếu ràng buộc** | Pay-per-use chỉ cho hobby/prototype/early-stage/limited end-users; SaaS nhiều khách phải Enterprise; cấm service-bureau; hệ quả có thể là mỗi khách cần app + token riêng |
| Không lấy trend từ X ở cấu hình mặc định (128) | **Đúng** | Thêm lý do chính sách: tự động đăng về trend topics bị cấm, không chỉ là chi phí |
| "Điều khoản X hạn chế truy cập/thao tác tự động ngoài API" (144) | **Đúng, mạnh hơn** | Developer Guidelines: non-API automation "results in permanent suspension" |

**Thiếu trong mục 3, nên bổ sung sau**: nhãn Automated + bio + liên kết tài khoản người khi dùng API; AI reply
bot cần chấp thuận trước; quote post chỉ ở Enterprise; text 280 trừ Premium; trần 3 triệu post reads/tháng;
khử trùng lặp 24 giờ; `made_with_ai` chỉ cho media và không có trong Web Intent; Create Post không hẹn giờ.

## 8. Giới hạn kiểm chứng

- `help.x.com` chặn truy cập tự động (403) và `x.com/.../x-automation` trả trang đăng nhập. Nội dung
  Automation Rules được đọc qua **trích nguyên văn do công cụ tìm kiếm trả về từ chính URL chính thức**, đối
  chiếu với 4 bản tóm tắt độc lập và thông báo của nhân viên X trên forum; không đọc bằng mắt qua trình duyệt.
- Chưa có tài khoản X để thử Web Intent thật, chưa thử `made_with_ai` qua API, chưa thử giới hạn ảnh. Muốn
  xác nhận: một lượt đăng thử bằng tài khoản thật, có Giám đốc duyệt. Giá và hạn mức có thể đổi; mọi con số ở
  mục 3 đã đọc ngày 2026-11-19 và nên kiểm lại trước khi bật API.

## 9. Câu hỏi mở

1. Giám đốc có chấp nhận kênh X EN mang nhãn "Automated account" và bio ghi bot không? Nếu không, API
   Publisher gần như bị loại.
2. Kênh EN sẽ đăng **text, ảnh, hay cả hai**? Nếu chỉ text, Web Intent đủ và rẻ hơn nhiều.
3. Có cần số liệu X hằng tuần cho Analyst không? Nếu có, phải tính thêm 1–3 USD/tháng cho reads.
4. Ai là người vận hành thật để ghi trong bio và liên kết tài khoản (điều kiện của nhãn Automated)?
5. Chấp nhận rủi ro "tự động đăng về trend topics", hay đổi quy trình thành người chọn trend và viết lại
   trước khi đăng qua API? Có cần hỏi X bằng văn bản về mâu thuẫn AI reply bot không?

## Nguồn (đọc 2026-11-19)

- Automation Rules, "Updated April 2026": https://help.x.com/en/rules-and-policies/x-automation
- Developer Guidelines: https://docs.x.com/developer-guidelines · Developer Policy: https://docs.x.com/developer-terms/policy
- Developer Agreement 27/04/2026: https://docs.x.com/developer-terms/agreement · Restricted uses: https://docs.x.com/developer-terms/restricted-use-cases
- Giá: https://docs.x.com/x-api/getting-started/pricing · Hạn mức: https://docs.x.com/x-api/fundamentals/rate-limits
- Create Post (`made_with_ai`): https://docs.x.com/x-api/posts/create-post
- Web Intent: https://docs.x.com/x-for-websites/post-button/guides/web-intent · Changelog: https://docs.x.com/changelog
- Web Intent cần đăng nhập (X staff, 04/2026): https://devcommunity.x.com/t/web-intent-shows-page-doesnt-exist-for-users-who-are-logged-out-of-x/263653
- AI reply cần chấp thuận (X staff, 05/10/2026): https://devcommunity.x.com/t/ai-generated-replies-in-x-chat-and-dms/277366
- Nhãn Automated "in testing": https://help.x.com/en/rules-and-policies/profile-labels · Cách bật: https://docs.x.com/fundamentals/developer-apps
- Nhãn "Made with AI": https://help.x.com/en/rules-and-policies/media-literacy-plan · Nhãn mở rộng đang thử: https://www.socialmediatoday.com/news/x-experiments-with-expanded-ai-transparency-labels/874461
- Thư viện đếm ký tự `twitter-text`: https://github.com/twitter/twitter-text
