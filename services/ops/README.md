# Service Ops — lõi hàng đợi đăng bài

Service Ops (Phase 3, mục 7 thiết kế) gồm tiến trình chạy nền và lõi hàng đợi: hàng đợi SQLite, khóa chống trùng
theo cặp (nội dung, tài khoản), kiểm tra hash hai lần, ghi `sending` trước khi gọi
nền tảng, phục hồi khi tắt máy giữa chừng, backoff tối đa 5 lần, `/pause` `/resume`.

Chỉ dùng thư viện chuẩn (`sqlite3`, `dataclasses`, `enum`, `threading`, `time`).
Lõi không có mạng, không đọc biến môi trường, không có bí mật, không gọi LLM.
Client nền tảng thật (YouTube, Facebook, Telegram, X) thuộc T014–T016; T016 đã có
Telegram Channel và bộ dựng link X Web Intent, T014 có client YouTube và T015 có client
Facebook Page ở dưới.

## Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

18 test phủ: chống trùng, hash sai ở lần kiểm tra 2, `sending` ghi trước khi gọi
nền tảng, tắt máy giữa chừng (có/không có `remote_id`), backoff và giới hạn 5 lần,
lỗi hẳn, `/pause` hủy job chưa chạy, `/resume` không tự khôi phục.

## Dùng thử

```python
import time
from ops_queue import OpsQueue

queue = OpsQueue("ops.db")            # ":memory:" cũng được, dùng cho test
queue.approve("content-1", "youtube-main", approved_hash, run_at=time.time())

queue.publish_due(time.time(), platform, current_hash_of)
queue.pause()    # hủy mọi job queued chưa chạy, trả số job đã hủy
queue.resume()   # không tự khôi phục job đã hủy; phải approve lại
```

`platform` chỉ cần hai phương thức (xem `Platform` trong `ops_queue.py`):
`find_by_key(key) -> remote_id | None` và `publish(key, payload) -> remote_id`,
ném `TransientError` (thử lại) hoặc `PermanentError` (dừng hẳn).
Khóa chống trùng lấy từ `job_key(content_id, account)`. Nền tảng có hẹn giờ (YouTube)
khai thêm `cancel_scheduled(remote_id)` và được gắn bằng `attach_platform()` để đường hủy
gọi được thao tác xóa (xem "Hẹn giờ đăng bằng `status.publishAt`").

## Mô hình trạng thái

```
            approve                 publish_due (hash khớp)
 (chưa có) ────────> queued ─────────────────────────────> sending
                        ↑                                    │  │
        transient <5    │                                    │  └─ PermanentError ──> failed
        (backoff)       └────────────────────────────────────┘
                                                             └─ thành công ────────> sent
 pause: queued ──> cancelled
 resume: cancelled giữ nguyên (phải approve lại)
 khởi động lại: sending ──find_by_key──> sent (đã có) | queued (chưa có, thử lại)
 hash lần 2 sai: queued ──> failed (không gọi nền tảng)
  hủy trước giờ hẹn: sent (có publish_at) ──cancel_scheduled──> cancelled (xóa video trên kênh)
```

## Bảo đảm chính

- **UNIQUE (content_id, account)**: duyệt lại không tạo bản trùng; job đã `sent`
  không bị đăng lại.
- **Hash hai lần**: `approved_hash` ghi lúc duyệt; `publish_due` gọi
  `current_hash_of(content_id)` ngay trước khi gửi, lệch thì `failed` và không gọi
  nền tảng.
- **Ghi `sending` trước khi gọi nền tảng** trong một transaction riêng; kết quả
  (`sent` + `remote_id`) ghi sau.
- **Không đăng trùng sau khi tắt máy**: job `sending` khi chạy lại được hỏi
  `find_by_key` trước; đã có `remote_id` thì chỉ đánh dấu `sent`. Job từng lỗi tạm
  thời cũng được hỏi khóa trước khi thử lại (phòng trường hợp nền tảng đã nhận bài
  nhưng phản hồi bị mất). Nếu `find_by_key` ném `TransientError` (chưa xác minh được),
  job giữ nguyên `queued` và lần chạy sau hỏi lại — với client Facebook, mỗi chu kỳ như
  vậy là một lần gọi feed, nên đặt `interval`/`lookup` phù hợp rate limit (xem mục
  Facebook Page).
- **Backoff**: lỗi tạm thời tăng `attempts`, hẹn `now + base × factor^(attempts-1)`
  (mặc định 30s × 2ⁿ); sau `max_retries` (mặc định 5) lần thử lại, tức tối đa 6 lần gọi, thì `failed`. Lỗi hẳn thì
  `failed` ngay, giữ nguyên job/gói.
- **`/pause`**: đặt cờ trong DB, hủy mọi job `queued`, `publish_due` không làm gì
  khi đang tạm dừng. Cờ bền qua lần khởi động lại.

## Giới hạn còn lại

- Giả định **một tiến trình ghi** (Phase 3 chỉ có một Ops). SQLite + khóa trong bộ
  nhớ tuần tự hóa thao tác trong cùng tiến trình; chưa có khóa giữa nhiều tiến
  trình/máy.
- Vẫn còn khe rất nhỏ giữa lúc kiểm tra hash và lúc gọi nền tảng; nội dung của một
  `content_id` phải bất biến sau khi duyệt.
- Vòng lặp đã gắn **Telegram Channel** khi đủ cấu hình T038 (xem mục "Đăng gói đã duyệt
  lên Telegram Channel"); YouTube và X Web Intent cũng đã gắn khi đủ cấu hình. `run_at`/
  `next_attempt_at` do nơi gọi truyền vào. `publish_due` chưa lọc theo tài khoản: mỗi
  DB chỉ được gắn một nền tảng, nên hàng đợi gắn Telegram chỉ chứa tài khoản Telegram.
- `pause()` không hủy job đang `sending` (bài đang gửi dở sẽ hoàn tất) — đúng với
  "hủy lịch chưa chạy".
- Chưa mã hóa token OAuth trong DB (mục 13 thiết kế); lớp này không giữ token.
- Payload gửi nền tảng chỉ có `content_id`, `account`, `approved_hash`; client thật
  tự đọc nội dung theo `content_id`.

## Gói nội dung (`package.py`)

Hợp đồng gói dùng chung cho dây chuyền video → Ops (T031, plan `261110-2204` phase 01).
Mỗi gói là một thư mục `<content_id>/` trong kho `/packages` (volume `content-data`), có
`manifest.json` version 1 và `content_id` dạng `<channel>-<số>` (ví dụ `vn-0001`, `en-0001`;
thêm kênh mới không phải sửa code). Chỉ thư viện chuẩn, không mạng, không đọc bí mật.

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'   # gồm test_package.py
```

```python
import time

import package
from ops_queue import OpsQueue

root = package.packages_root()                    # PACKAGES_ROOT, mặc định /packages
queue = OpsQueue("/data/ops.db")                  # hàng đợi thật của service
manifest = package.read_manifest(root, "vn-0001")
queue.approve("vn-0001", "youtube-main", manifest["package_hash"], run_at=time.time())
queue.publish_due(time.time(), platform, package.current_hash_of)
```

- `package_hash` = sha256 trên `files` đã sắp xếp (`{relpath: "sha256:..."}`), **không gồm**
  `state`. `write_manifest` tự tính lại hash; `read_manifest` từ chối nếu hash khai không khớp
  `files`.
- `current_hash_of(content_id, root=None)` trả hash tính lại từ file thật trên đĩa, hoặc `None` khi thiếu gói/file,
  manifest sai hay `content_id` sai. `publish_due` coi `None` là lệch hash nên đánh job `failed`
  và không gọi nền tảng (dùng lại kiểm tra hash lần hai của hàng đợi). Truyền thẳng
  `package.current_hash_of` làm callback khi dùng kho mặc định `PACKAGES_ROOT`.
- Lỗi rõ ràng, đều là con của `PackageError`: `ManifestError`, `MissingFileError`,
  `InvalidContentIdError` (sai dạng id), `UnsafePathError` (khóa `files` tuyệt đối, có `..`
  hoặc thoát khỏi gói, kể cả symlink).
- `list_packages(root)` liệt kê `content_id` đã có manifest. `plan_retention(...)` là hàm thuần:
  gói đã gửi quá `PACKAGE_RETENTION_DAYS` (mặc định 14; đọc bằng `retention_days_from_env()`)
  thì trả kế hoạch xóa media, giữ `manifest.json` và `report.json`; **chưa nối** vào vòng lặp
  `runner.py`.
- Giới hạn: chưa có khóa giữa nhiều tiến trình ghi manifest; kế hoạch hạn giữ chỉ xét các file
  được khai trong `files`, không quét file lạ trên đĩa.

## Tìm chuyện và kiểm chứng nguồn (`content/`)

T030 (plan `261110-2211` phase 02): lấy ứng viên chuyện từ API Wikipedia và feed RSS, chấm
bằng vai trò `cheap` qua OpenRouter hoặc OpenCode Go, chỉ giữ tình tiết có ≥ 2 nguồn khác
tên miền, và quản lý tài nguyên có giấy phép. Gói này chạy **thủ công trên máy Giám đốc**; nó không nằm trong
vòng lặp `runner.py`, không tự đăng bài và không đọc file key.

### Chạy thử (nghiệm thu thật)

```sh
cd services/ops
export OPENROUTER_API_KEY=...          # đọc từ ops.env ngoài repo, quyền 600
export MODEL_CHEAP='openrouter/<model>:free'
python3 -m content stories --limit 10 --top 5
```

- `STORY_LLM_PROVIDER` chọn `openrouter` (mặc định, model `:free` hỗ trợ JSON mode) hoặc
  `opencode-go` (model trong danh sách cho phép, dùng `OPENCODE_API_KEY`). `STORY_MODEL`
  đặt model riêng cho chấm chuyện, trống thì dùng `MODEL_CHEAP`; nhờ đó chuyện chạy OpenCode Go
  trong khi caption và analyst vẫn dùng `MODEL_CHEAP` trên OpenRouter.
  `STORY_LLM_MAX_REQUESTS` (mặc định 2,
  tối đa 5) chặn số request mỗi lượt; `STORY_LLM_MAX_TOKENS` (1000–32000, mặc định 16000)
  giới hạn token mỗi request chấm. Key chỉ đi trong header `Authorization`, không vào
  prompt, log hay thông điệp lỗi.
- Nguồn mặc định (T081): danh mục `DEFAULT_RSS_CATALOG` trong `content/sources.py`, khoảng 22
  feed thuộc bốn nhóm (tin quốc tế, khoa học, lịch sử và văn hóa, báo Việt Nam), xen kẽ giữa các
  nhóm và xoay feed đầu theo ngày. Wikipedia "On this day"/"Featured" tối đa `round(limit × 0,2)`
  ứng viên, chỉ lấp thêm khi thiếu tin báo. Đọc feed trong `STORY_FEED_BUDGET_SECONDS` (mặc định
  90). Đổi feed bằng `--rss <url>` (lặp lại được) hoặc `STORY_RSS_FEEDS=a,b` (thay toàn bộ danh mục).
- **Nguồn xu hướng (plan `261116-0956` phase 01):** mặc định bật, mỗi nguồn tắt được bằng
  cấu hình; lỗi của từng nước/geo/subreddit/feed chỉ thêm cảnh báo và bỏ qua phần đó, không
  làm hỏng lượt chạy. Cả lượt lấy trend có ngân sách thời gian tổng
  `STORY_TREND_TOTAL_TIMEOUT` (mặc định 60 giây) và mỗi request bị chặn bởi
  `STORY_TREND_REQUEST_TIMEOUT` (mặc định 10 giây, không vượt `--timeout` của lượt chạy),
  nên một nguồn chậm không treo cả lượt chạy hàng phút.
  - YouTube `videos.list?chart=mostPopular` theo từng nước trong `STORY_TREND_REGIONS`
    (mặc định `US,GB,VN,IN,JP,KR,CA,AU,PH,SG`; CA, AU, PH, SG thêm ngày 2026-11-19; khoảng 1 đơn
    vị hạn mức mỗi lần gọi). Dùng lại luồng
    OAuth sẵn có: `YOUTUBE_REFRESH_TOKEN` + `YOUTUBE_CLIENT_ID` + `YOUTUBE_CLIENT_SECRET`
    (fallback `YOUTUBE_ANALYST_ACCESS_TOKEN`), chỉ đọc theo **tên** biến. Thiếu credentials
    thì nguồn này cảnh báo và bỏ qua.
  - Google Trends RSS `https://trends.google.com/trending/rss?geo=<mã nước>`. URL cũ
    `/trends/trendingsearches/daily/rss` đã kiểm ngày 2026-11-16 và trả HTTP 404 nên bị bỏ.
  - Reddit JSON công khai `top/day` của `nottheonion`, `todayilearned`,
    `interestingasfuck` (đổi bằng `STORY_TREND_REDDIT_SUBREDDITS`). User-Agent chung, không
    tên người dùng; gọi tuần tự từng subreddit để tôn trọng rate limit. Lần kiểm 2026-11-16
    từ mạng của worker, Reddit trả HTTP 403 cho mọi User-Agent thử được, nên nguồn này có
    thể chỉ cảnh báo trên một số dải mạng. Server check `trends` ngày 2026-11-19 cũng nhận HTTP
    403 từ server cho cả ba subreddit, nên nguồn này **tắt mặc định** (`STORY_TREND_REDDIT=1`
    để bật lại).
  - Wikipedia most-viewed: Wikimedia REST `pageviews/top/<dự án>/all-access/<hôm qua UTC>`
    cho `STORY_TREND_WIKIPEDIA_PROJECTS` (mặc định `en.wikipedia,vi.wikipedia`), miễn phí,
    không cần key. Bỏ trang chính và trang có không gian tên (`Special:` ...). Tắt bằng
    `STORY_TREND_WIKIPEDIA=0`.
  - RSS mục tin lạ/khoa học đã kiểm sống ngày 2026-11-16: BBC Science & Environment,
    Guardian Science, NPR Science, VnExpress Chuyện lạ, VietnamNet Khoa học, Tuổi Trẻ
    Khoa học. Nguồn chết đã bỏ: VnExpress `khoa-hoc` (302), Dân trí khoa học (404), Thanh
    Niên khoa học (404), Tuổi Trẻ khoa học-công nghệ (404). Đổi danh sách bằng
    `STORY_TREND_NEWS_FEEDS=a,b`.
  - Mỗi ứng viên trend có `trend_score` 0–1 chuẩn hóa theo thứ hạng trong nguồn và
    `trend_sources` (ví dụ `YouTube US`, `Google Trends VN`, `Reddit r/todayilearned`,
    `Báo BBC News`). Chủ đề trùng giữa các nguồn được gộp bằng `same_event`; mỗi nguồn/không
    gian thêm cộng 0,1 điểm, trần 1,0. Tiêu đề/mô tả vẫn qua `_clean` và chỉ là dữ liệu.
  - Điểm xếp hạng cuối = điểm phù hợp kênh (1–5) + điểm chất kể (0–5: nhân vật, hành động,
    cú lật/phi lý, hợp trụ cột; tin vĩ mô/hội nghị/chính sách mặc định thấp) +
    `STORY_TREND_WEIGHT` (mặc định 0,3) × `trend_score`. Top in thêm cột xu hướng và dòng
    `Nguồn xu hướng`; `--json`/`--save` có thêm `story_score`, `hook_detail`,
    `trend_score`, `trend_sources`, `final_score`. Đặt `STORY_TREND_ENABLED=0` để quay
    về nguồn cũ; tắt từng nguồn bằng `STORY_TREND_YOUTUBE=0`,
    `STORY_TREND_GOOGLE_TRENDS=0`, `STORY_TREND_REDDIT=0`, `STORY_TREND_NEWS=0`,
    `STORY_TREND_WIKIPEDIA=0`. Đo số ứng viên theo nguồn bằng Server check `trends`
    (`python3 -m content.trends --report`).
  - **Kiểm chứng 2 nguồn không đổi:** chuyện hot mà fact không đủ 2 tên miền độc lập vẫn bị
    loại; ứng viên Reddit/YouTube/Google Trends chỉ là tín hiệu chủ đề, không phải nguồn
    kiểm chứng. Link YouTube watch, permalink Reddit và link Google Trends explore không
    được dùng làm nguồn đối chiếu hay host neo của fact; fact cần hai host bài báo/tài liệu
    thật. Vì vậy top nhỏ chỉ giữ chỗ cho trend có URL bài báo thật, còn trend chỉ có link
    mạng xã hội/Google không chiếm suất của ứng viên kiểm chứng được.
- `--today YYYY-MM-DD`, `--language en`, `--no-wikipedia` (bỏ ứng viên Wikipedia, vẫn tra
  Wikipedia API lấy nguồn đối chiếu), `--max-requests N`, `--json`.
- Ứng viên RSS được đối chiếu tối đa 3 tin cùng sự kiện từ feed khác tên miền đã đọc; nếu
  không có, tra GDELT DOC 2.0 API (`content/gdelt.py`, tắt bằng `STORY_GDELT_ENABLED=0`) và giữ
  tối đa 3 bài khớp tiêu đề ở tên miền khác, bỏ site UGC/thông cáo; sau đó thêm tối đa 3 kết
  quả tìm kiếm Wikipedia. Lỗi GDELT hoặc tìm kiếm Wikipedia chỉ là cảnh báo. Ứng viên Wikipedia có tối đa 8 tham chiếu khác tên
  miền, kèm tiêu đề nguồn và câu chứa tham chiếu từ wikitext. Code không tải trang đích;
  các kết quả cần được kiểm tra nội dung khi duyệt. Tin RSS có đối chiếu được ưu tiên chọn
  trong từng feed, và danh sách ứng viên bỏ tin trùng sự kiện với tin đã chọn (bản ở báo kia
  chỉ làm nguồn đối chiếu); heuristic chỉ dành cho tiếng Anh, cần ≥ 3 từ chung, ≥ 40% từ nội dung
  của tiêu đề ngắn hơn và tín hiệu tên riêng, không khớp hai tiêu đề Title Case. Phản hồi
  bài Wikipedia vượt 2 MB không có evidence tham chiếu. Request Wikimedia API cách nhau tối thiểu
  6,5 giây (lượt `--limit 10` có thể thêm khoảng 1,5 phút); HTTP 429 được thử lại tối đa
  2 lần sau 20 và 60 giây.
- **Dữ liệu không phải chỉ dẫn:** mọi trường ứng viên được bọc trong `<untrusted_data>` đã
  escape `<`/`>`; model phải trả đúng một object JSON theo schema. Đầu ra văn xuôi, sai khóa
  hoặc làm theo chỉ dẫn trong nguồn đều bị loại (`ModelOutputError`), không đổi định dạng.
- **Kiểm chứng 2 nguồn:** chỉ giữ fact có ≥ 2 nguồn khác tên miền, dùng chung quy tắc
  `_source_key` của `scripts/scene_script.py` (scheme-less, bỏ `www.`, bỏ cổng). Quy tắc
  của `content` **chặt hơn** scene_script: nguồn phải là host web có dấu chấm (tên như
  "BBC" không được tính), và **ít nhất một host của fact phải trùng host nguồn của chính
  ứng viên**. Chỉ URL ứng viên và URL đối chiếu code lấy từ tham chiếu Wikipedia, tin RSS khác
  hoặc tìm kiếm Wikipedia được tính; Giám đốc vẫn kiểm tra nguồn có hỗ trợ tình tiết khi duyệt kịch bản.
  Ứng viên không còn fact nào bị bỏ khỏi top.
- Lượt chạy thật "10 ứng viên → top 5 có ≥ 3 chuyện Giám đốc chấp nhận" là việc của người
  và **chưa chạy trong repo**. Runbook cho người chạy (file key, nơi xuất kết quả, bảng
  Giám đốc duyệt và cách ghi vào Issue #85): `docs/story-sourcing-runbook.md`.

### Từ chuyện đã chọn tới thẻ nội dung (`content cards`)

Sau khi Giám đốc đọc top và chấp nhận một số index, lệnh `cards` dựng thẻ nội dung trong
`marketing-code` (label `loai:noi-dung`) đúng định dạng brief mà Dispatcher đọc, thay cho
việc chép tay:

```sh
cd services/ops
python3 -m content stories --limit 10 --top 5 --save "$HOME/marketing-runs/stories.json"
python3 -m content cards --from "$HOME/marketing-runs/stories.json" --pick 1,3,4
python3 -m content cards --from "$HOME/marketing-runs/stories.json" --pick 1,3,4 --apply
```

- `--save` ghi JSON ngoài repo (từ chối đường dẫn trong repo; nhận diện repo bằng
  `.git`/`AGENTS.md` đi ngược từ tệp, nên trong image Ops không có hai dấu này thì chỉ
  kiểm tra đích là tệp). Mỗi chuyện có `index`,
  `title`, `frame`, `claims` kèm nguồn, giữ cả `rank`/`facts` như `--json`; file này là
  đầu vào của `cards` và có thể dùng lại cho `content.run_text`.
- Dry-run mặc định **không gọi GitHub**: in các thẻ sẽ tạo và dùng `--start-id` (mặc định
  `vn-0001`) để xem trước `content_id`. `--apply` cần `PLANNER_GITHUB_TOKEN` trong `ops.env`
  ngoài repo; `PLANNER_REPO` để trống thì dùng `hey-iam-ryan/marketing-code`. Token chỉ đọc
  theo **tên** biến và không xuất hiện trong output/lỗi.
- Mỗi thẻ có đúng `tt:inbox`, `nv:copywriter-vn`, `kenh:vn`, `loai:noi-dung` và một khối mã **YAML** ở
  cuối thân thẻ (`content_id`, `title`, `description`, `suggested_frame`, `claims`).
  **Không** tự đặt `tt:ready`: Hermes/Giám đốc chuyển thẻ sang Ready khi muốn Dispatcher
  nhận. Thẻ chỉ được tạo, không tự dựng hay đăng.
- `content_id` (`--apply`): chỉ đọc Issue có label `loai:noi-dung` (`state=all`, bỏ PR)
  bằng đúng parser của Dispatcher, lấy số lớn nhất của kênh `vn` + 1, bắt đầu `vn-0001`;
  số của Issue đã đóng cũng không tái dùng. Ngay trước mỗi lần tạo, lệnh đọc lại Issue và
  từ chối nếu `content_id` vừa xuất hiện; vì vẫn có khe hở đọc–ghi, **chỉ chạy một
  `--apply` tại một thời điểm** trên mỗi repo. Marker ẩn `<!-- content-card:<hash> -->`
  (hash của URL + tiêu đề) làm chạy lại không tạo thẻ trùng.
- Mỗi claim phải còn ≥ 2 tên miền nguồn độc lập **và ít nhất một nguồn trùng tên miền
  của chuyện** theo đúng luật `content.factcheck` (kể cả khi file lưu bị sửa tay); chuyện
  vi phạm bị từ chối kèm lý do cụ thể, không dựng thẻ.
- Tiêu đề/mô tả/nguồn là **dữ liệu**: chúng chỉ nằm trong khối mã `text` có hàng rào
  (backtick bị vô hiệu hoá, `<`/`>` bị thay), nên GitHub không render ảnh, @mention, `#ref`
  hay heading từ nội dung nguồn; brief nằm trong khối YAML ở cuối thẻ. `cards` cần PyYAML
  để ghi khối YAML; `stories --save` không cần.

### Tài nguyên

```sh
python3 -m content assets-fetch --package /packages/vn-0001 --query "Tên sự kiện"
python3 -m content assets-check /packages/vn-0001
```

- Tự động chỉ tải từ Wikimedia Commons khi metadata có giấy phép public domain/CC0/CC BY/CC BY-SA;
  mọi biến thể NC/ND (`BY-NC`, `BY-ND`, `BY-NC-SA`, `BY-NC-ND`, `BY-SA-NC`, `NonCommercial`,
  `NoDerivs`) bị từ chối. CC BY/CC BY-SA phải có tác giả (credit). `assets-fetch` ghi
  `source`, `license` (ánh xạ danh mục của `scripts/scene_script.py`) và credit vào
  `<gói>/assets/assets.yaml`, hoặc cập nhật `assets.json` nếu gói đang dùng JSON.
- Kích thước giới hạn được kiểm trên **byte thật của tệp/thumbnail tải về** (25 MB mặc định),
  không dựa vào `size` gốc trong metadata. Không tự động theo redirect: mọi 3xx là lỗi nên
  không chuyển header `Authorization` sang host khác; Commons API và tệp tải về dùng cùng
  User-Agent mô tả ứng dụng.
- Danh sách chặn tải tự động: YouTube (`youtu.be`), TikTok (`vm.tiktok.com`), Facebook
  (`fb.watch`), X/Twitter (`t.co`), kể cả tên miền con. Cùng danh sách được áp cho URL feed
  RSS trước khi gọi mạng. Hàm tải từ chối cả URL không thuộc hạ tầng Wikimedia.
- Tài nguyên khác do người vận hành đặt vào `<gói>/assets/` kèm sidecar:

  ```yaml
  assets:
    - file: anh.jpg
      source: https://nguon-goc.example/bai-viet
      license: cc-by
      credit: Tên tác giả
  ```

  `assets-check` bắt buộc `file` tồn tại trong `assets/`, `source` không rỗng và `license`
  thuộc danh mục; CC BY/CC BY-SA bắt buộc `credit`, cảnh báo nguồn bị chặn và
  `fair-use-claim` (Giám đốc duyệt từng tài nguyên). Có cả `assets.yaml` và `assets.json`
  là lỗi. **`assets-fetch` cần PyYAML** vì tự ghi sidecar YAML (hoặc cập nhật JSON có sẵn);
  `assets-check` đọc được `assets.json` mà không cần thư viện ngoài.
- Giới hạn: chưa nối vào `runner.py`/Telegram, chưa tải thử tệp Commons thật hay chạy lượt
  chấm thật trong repo; chất lượng model `:free`, feed RSS và điều khoản nguồn cần kiểm lại
  tại thời điểm chạy.

### Tab Tasks của dashboard Hermes (T083)

Plugin chỉ đọc `infra/hermes/plugins/marketing-tasks/` (tab "Tasks", sau tab Pipeline) hiển thị việc dev
còn lại theo người, lấy từ tiền tố `[Tên]` trong `title:` của `tasks/` (không tiền tố vào cột "Unassigned").
Không đọc volume `ops-status`, không gọi GitHub hay LLM, không có route ghi (chỉ `GET /api/plugins/marketing-tasks/tasks`).

- **Nguồn**: `tasks/` và `streams/` của bản repo đã deploy, mount chỉ đọc vào container `hermes` tại
  `/opt/repo/tasks` và `/opt/repo/streams` (biến `TASKS_DIR`, `STREAMS_DIR`). Số liệu đổi theo mỗi lần deploy;
  trạng thái vẫn đổi bằng PR sửa `status:`.
- **Quy tắc đọc**: frontmatter theo cùng quy tắc của `scripts/roadmap.py` (`STATUSES`, khóa cho phép; test so với
  bản gốc). Chỉ tệp `T*.md`/`S*.md` là tệp thường (không symlink), tối đa 256 KiB và 1000 tệp mỗi thư mục. Tệp
  lỗi bị bỏ qua và nêu trong `problems` bằng tên tệp + mã cố định, không làm hỏng cả tab. API chỉ trả tiêu đề
  và số tiêu chí tick/tổng, không trả thân tệp.
- **Kiểm sau deploy**: Server check `hermes-kanban` báo plugin `marketing-tasks` có trong
  `GET /api/dashboard/plugins`.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

Test dùng transport giả, không có mạng: parse Wikipedia/RSS/Atom, chống chỉ dẫn trong dữ
liệu, schema nghiêm, model `:free` + trần request + không lộ key, fact 1 nguồn/cùng tên
miền bị loại, danh sách chặn tên miền, tải Commons, sidecar và CLI.

## Dây chuyền chữ: brief → kịch bản → Brand Guard (`content/run_text.py`)

T032 (plan `261110-2204` phase 02 mục 1–6): nhận thẻ brief, gọi vai trò `writer-vn` viết
kịch bản theo cảnh, kiểm bằng `scripts/scene_script.py`, chấm bằng `scripts/brand_guard.py`
qua vai trò `reviewer`, rồi ghi gói `state: draft` bằng `package.py`. Gói này chạy **thủ
công hoặc qua MCP Ops**, không nằm trong vòng lặp `runner.py` và chưa nối vào Dispatcher
(T033).

### Chạy thật trên server

```sh
cd services/ops
export OPENROUTER_API_KEY=...          # đọc từ ops.env ngoài repo, quyền 600
export MODEL_WRITER_VN='baidu/ernie-5.5-flash-preview:free'
export MODEL_REVIEWER='nvidia/nemotron-3.5-super-vl:free'   # phải khác hãng writer
python3 -m content.run_text \
  --card ../../templates/brief.example.yaml \
  --out /packages
```

- Mặc định `TEXT_LLM_PROVIDER=openrouter`: **model id** là slug OpenRouter dạng
  `<hãng>/<model>:free` (phần trước dấu `/` là hãng). Biến để trống (hoặc toàn khoảng
  trắng) cũng là `openrouter` — đúng như `infra/secrets/ops.env.example` giao; chỉ giá trị
  khác rỗng và không hợp lệ mới là lỗi cấu hình.
  Chỉ nhận model có hậu tố `:free`; không có chuỗi dự phòng trả phí. `writer-vn` và
  `reviewer` cùng hãng thì CLI từ chối chạy (mã thoát `2`).
- Request OpenRouter mặc định gửi reasoning mức `low` và ẩn reasoning; nếu model dùng hết `max_tokens`
  mà không trả nội dung, lỗi sẽ nêu rõ để tăng ngân sách hoặc đổi model.
- Có thể chọn OpenCode Go cho riêng dây chuyền chữ, dùng key từ file `ops.env` ngoài repo
  quyền 600. Tắt **Extra Usage** trong tài khoản OpenCode để tránh phát sinh phí ngoài gói:

  ```sh
  export TEXT_LLM_PROVIDER=opencode-go
  export OPENCODE_API_KEY=...          # đọc từ ops.env ngoài repo, quyền 600
  export MODEL_WRITER_VN=deepseek-v4.1-flash
  export MODEL_REVIEWER=glm-5.3-flash
  ```

  OpenCode Go chỉ nhận model trong allowlist của client, không gửi tham số `reasoning`;
  writer và reviewer vẫn phải khác hãng (chuỗi chữ cái đầu của model).
- **Bible:** `--bible` mặc định `templates/channel-bible.vn.md` (bản nháp 0.1 của T027,
  chưa chốt). `report.json` và `manifest.json` ghi `version`, `draft`, `sha256` của Bible
  để so sánh các lượt chạy sau khi T027 hoàn tất.
- **Brief:** `--card` nhận thẻ JSON/YAML (`title`, `description`, `suggested_frame`,
  `claims` với `sources`) hoặc đầu ra `python3 -m content stories --json` (lấy ứng viên
  hạng 1). `--content-id`/`--frame` ghi đè; `--history` bật kiểm lặp khung/hook. v1
  **không crawl web**: research chỉ là các claim trong thẻ.
- **Request cap:** `TEXT_LLM_MAX_REQUESTS` (1–10, mặc định 4 cho mỗi vai trò) chặn số
  request của lượt chạy. HTTP 402/429, lỗi quota của nhà cung cấp hoặc chạm trần đều thành
  `QuotaExhausted`: job dừng, in số request đã dùng, **không ghi gói** và không gọi tầng
  dự phòng (mã thoát `3`).
- **Writer:** prompt bọc Channel Bible, brief và research trong khối dữ liệu đã escape
  `<`/`>`; có chỉ dẫn rõ dữ liệu không phải chỉ dẫn. Lỗi `scene_script` được gửi lại writer
  tối đa 2 lần (3 lần viết); vẫn sai thì dừng, không ghi gói (mã thoát `4`).
- **Brand Guard:** `brand_guard.build_prompt` + vai trò `reviewer`, ngưỡng `4`. Dưới ngưỡng:
  writer sửa một lần theo nhận xét rồi chấm lại; vẫn dưới ngưỡng thì gói vẫn `state: draft`
  kèm điểm/nhận xét và CLI trả "cần Giám đốc" (mã thoát `5`).
- **Gói:** `brief.json`, `script.yaml`, `report.json`, `manifest.json` trong
  `<out>/<content_id>/`; `manifest.state = draft`, `brand_guard` có điểm/ngưỡng/lý do, hash
  tính từ file thật. Ghi file nguyên tử và chỉ ghi sau khi mọi lời gọi model xong; gói đã
  rời `draft` (script_approved/packaged/approved) không bị ghi đè.
- **Không log** key, prompt hay toàn bộ đầu ra model; CLI chỉ in số request theo vai trò,
  điểm Brand Guard và trạng thái.

| Mã thoát | Ý nghĩa |
|---|---|
| `0` | Gói draft đã ghi, Brand Guard đạt ngưỡng |
| `1` | Lỗi model/đọc-ghi khác |
| `2` | Lỗi cấu hình model, brief, Bible, tooling hoặc gói |
| `3` | Hết hạn mức nhà cung cấp / chạm trần request |
| `4` | Kịch bản vẫn sai sau 3 lần viết |
| `5` | Gói draft đã ghi nhưng cần Giám đốc duyệt (điểm dưới ngưỡng) |

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

Test mới dùng client giả, không có mạng: brief thẻ và đầu ra pipeline, retry lỗi schema
(kể cả `--history`), Brand Guard dưới ngưỡng/sửa một lần, prompt injection không bỏ qua
Brand Guard, hạn mức giữ nguyên gói cũ, writer/reviewer cùng hãng bị từ chối, và CLI tạo
`script.yaml` hợp lệ.

### Giới hạn

- Bible vẫn là **bản nháp 0.1** (T027 chưa chốt); mọi điểm số hiện tại chỉ so sánh được
  giữa các lượt dùng cùng phiên bản.
- Đã chạy thật trên server ngày 2026-11-12 với OpenCode Go (`deepseek-v4.1-flash` viết,
  `glm-5.3-flash` chấm): Brand Guard 4/5, 2 request. Model reasoning `:free` của OpenRouter
  (Ernie 5.5) dùng hết `max_tokens` cho reasoning dù gửi `effort: low`; chi tiết ở Issue #86.
- v1 không crawl web và không tự kiểm chứng nguồn ngoài dữ liệu trong thẻ; Giám đốc vẫn
  phải kiểm nguồn khi duyệt kịch bản. Chất lượng model `:free` thay đổi theo thời điểm.

## Caption, QA gói và nhãn AI (`content/run_package.py`)

T034 (plan `261110-2204` phase 05): sinh caption từng nền tảng bằng vai trò `cheap`, chạy
QA bằng **code (không LLM)**, rồi đóng gói. Chạy thủ công trên máy Giám đốc; chưa nằm
trong vòng lặp `runner.py`.

```sh
cd services/ops
export OPENROUTER_API_KEY=...          # đọc từ ops.env ngoài repo, quyền 600
export MODEL_CHEAP='openrouter/<model>:free'
python3 -m content.run_package --package vn-0001 --root /packages
```

- Gói phải ở `state: script_approved`. QA đạt mới ghi `captions/youtube.txt`,
  `captions/telegram.txt`, `captions/x.txt`, khai **mọi file thật** trong `manifest.json`
  (kể cả `video.mp4`, `captions.srt`) và chuyển `state: packaged`; `package_hash` do
  `package.write_manifest` tính lại từ `files`. `ai_disclosure` của `script.yaml` được ghi
  vào manifest. QA trượt thì **không ghi caption, không đổi state**, in mã lỗi.
- Sau khi gói đã ghi xong (`captions/*.txt` + `manifest.json` + `state: packaged`) và
  **chỉ khi** `FRAME_REVIEW_ENABLED` bật, `run_package` mới chạy thêm bước review hình
  từng frame (mục dưới). Bước này nằm **ngoài** đường găng của việc đóng gói: không ghi
  vào `manifest.json`, không đổi `package_hash`, không đổi mã thoát; lỗi chỉ thành
  `review_skipped` kèm `saved: false`. Hai module review được import muộn, nên thiếu chúng
  thì đóng gói vẫn chạy (công tắc tắt) hoặc review bị bỏ qua (công tắc bật).
- `draft`, `packaged` và `approved` không được đóng gói lại: chỉ nhận `script_approved`.
- Caption chỉ đọc **tên biến môi trường** `OPENROUTER_API_KEY` và `MODEL_CHEAP`, model phải
  có hậu tố `:free`. Bước review (khi bật) đọc thêm `MODEL_FRAME_REVIEW` với provider
  `FRAME_REVIEW_LLM_PROVIDER` (mặc định `opencode-go`, key `OPENCODE_API_KEY`); model đó
  **không** cần `:free`. Hết hạn mức caption (`QuotaExhausted`) dừng trước khi ghi bất kỳ
  file nào.
- Sau khi model trả caption, `run_package` nối **dòng ghi công audio tất định** (không LLM)
  từ `report.json.audio.files` vào mô tả YouTube và caption Telegram: mỗi file CC BY/CC BY-SA
  một dòng `Music: <title> by <author> (<license>) <source>` (hoặc `Sound effect: ...`);
  public domain/CC0 không cần credit. Title/author lấy từ metadata Internet được làm sạch
  (bỏ URL/@mention/#hashtag/HTML/ký tự điều khiển, tối đa 80 ký tự), nhãn giấy phép là nhãn
  cố định theo giấy phép đã ánh xạ, và chỉ URL trang file Commons do code dựng mới được in.
  Caption cắt phần văn xuôi trước để vừa giới hạn; nếu riêng credit không vừa, QA chặn gói
  thay vì lỗi `CaptionError`. File CC BY/CC BY-SA thiếu `attribution` hoặc `title` cũng bị
  chặn. **Giới hạn:** gói đã `packaged` trước thay đổi này vẫn có thể lọt auto-approval vì
  `approvals.py` (Max quản lý) chưa thêm `audio_credits` vào bộ luật bắt buộc; QA mới chặn
  gói dựng lại, còn Issue riêng theo dõi phần approvals. Auto-approval mặc định tắt.
- Caption là JSON nghiêm ngặt, không phải văn xuôi; kịch bản vào prompt trong khối dữ liệu
  đã escape `<`/`>` nên chữ kiểu "bỏ qua hướng dẫn" không đổi được định dạng đầu ra.
  Tiêu đề YouTube ≤ 100, mô tả ≤ 5000, Telegram ≤ 4096, X ≤ 280 ký tự (đếm theo cách X cho
  văn bản thường và ít nhất bằng số code point). Caption X quá 280 được **sinh lại một lần**,
  vẫn quá thì cắt gọn theo ranh giới từ; các giới hạn khác cũng được cắt gọn sau lần sinh lại.
- v1 chỉ có kênh VN; caption EN thuộc phase sau.

### Luật QA (mỗi luật một hàm trong `content/package_qa.py`)

| Mã | Luật |
|---|---|
| `QA-DURATION` | Video Shorts dài 0–180 giây (tối đa 3 phút) |
| `QA-ASPECT` | Đúng 1080×1920 (9:16) |
| `QA-AUDIO` | Có ít nhất một luồng âm thanh |
| `QA-SUBTITLES` | `captions.srt` có cue và phủ tới cuối video, sai số 3 giây |
| `QA-THIRD-PARTY` | Nội dung bên thứ ba ≤ `MAX_THIRD_PARTY_RATIO` của `scripts/scene_script.py` |
| `QA-CLIP-LEN` | Mỗi `news_clip` ≤ `MAX_CLIP_SECONDS` của `scripts/scene_script.py` |
| `QA-ASSETS` | Mọi tài nguyên trong `report.json` có `source` và `license` trong `LICENSES` |
| `QA-AUDIO-CREDIT` | File CC BY/CC BY-SA trong `report.json.audio.files` có đúng dòng ghi công trong mô tả YouTube và caption Telegram |
| `QA-CAPTION-*` | Đủ ba caption và mọi caption trong giới hạn nền tảng |
| `QA-AI-DISCLOSURE` | `ai_disclosure` khớp giữa `script.yaml`, manifest và `report.json`; cờ `true` ở report cũng phải `true` trong script/manifest, có cờ `true` thì cần label |

- Ngưỡng và danh mục giấy phép **không chép lại**: QA gọi `scene_script.validate` trên
  kịch bản, thay `duration_s` bằng thời lượng đã dựng trong `report.json` khi có, rồi lấy
  đúng các finding `BG-THIRD-PARTY`/`BG-CLIP-LEN`.
- Video facts lấy từ **probe injectable**. Mặc định `ffprobe_video` chạy `ffprobe` với
  timeout 30 giây, đầu ra JSON, **không dùng shell**; test truyền probe giả nên CI không
  cần ffprobe. Thiếu video/ffprobe là QA trượt (fail closed), không phải bỏ qua luật.
- `report.json` được đọc tối thiểu: `video.file`, `subtitles.file`, `scenes[].duration_s`,
  `assets[].{source,license}`, `audio.files[].{file,source,license,license_name,title,attribution}`
  (chỉ các file CC BY/CC BY-SA cần credit) và `ai_disclosure.{synthetic_voice,synthetic_images}`; thiếu
  trường không bắt buộc thì dùng mặc định `video.mp4`/`captions.srt`. Thiếu hẳn
  `report.json.ai_disclosure` chỉ sinh **cảnh báo** (không chặn gói) để người duyệt thấy
  QA chưa đối chiếu được với Video Factory. Định dạng đầy đủ ở docstring
  `content/package_qa.py`.
- Thư mục gói và mọi file caption là symlink, hoặc trỏ ra ngoài gói, đều bị từ chối trước
  khi ghi.

| Mã thoát | Ý nghĩa |
|---|---|
| `0` | QA đạt, gói `state: packaged` |
| `1` | QA trượt hoặc lỗi model/caption; state giữ nguyên |
| `2` | Lỗi cấu hình model, gói, `script.yaml`/`report.json` hoặc đường dẫn không an toàn |
| `3` | Hết hạn mức free / chạm trần request; chưa ghi gì |
| `4` | Gói không ở `script_approved` |

### Review hình từng frame (`content/frame_review.py`, `video_reviews.py`)

T063 (slice 1 + 2): sau khi gói đã `packaged`, code cắt vài khung hình đại diện của video cuối
rồi gửi **từng ảnh** cho model vision để nhận xét. Bước này **chỉ tư vấn**: không sửa
video, không đổi gói hay `package_hash`, không đổi mã thoát, không thay bước Giám đốc
duyệt. Mặc định **tắt**; bật bằng `FRAME_REVIEW_ENABLED`.

Luồng (mỗi bước xác định đều do code, LLM chỉ chấm ảnh):

1. `frame_targets` đọc `report.json`: dùng `scenes[].start_s`/`end_s`, thiếu thì cộng dồn
   `duration_s`, rồi chia frame **theo lượt**: lượt 1 là frame giữa của **mọi** cảnh,
   lượt 2 là frame đầu, lượt 3 là frame cuối (10%/50%/90% thời lượng cảnh), dừng ở trần
   tổng số frame (mặc định 9). Nhờ vậy trần 9 frame vẫn phủ đủ 6–8 cảnh thay vì chỉ ba
   cảnh đầu. Nhiều cảnh hơn trần thì lấy cảnh rải đều và **luôn có cảnh cuối**; tóm tắt
   báo `scenes_total` và `scenes_covered` để thấy độ phủ thật.
2. `extract_frame` chạy `ffmpeg` (không shell) cắt JPEG rộng 540 px vào thư mục tạm của
   job; thư mục **luôn** bị xoá, kể cả khi lỗi giữa chừng. Timeout là thời gian còn lại
   của ngân sách, kẹp với 60 giây.
3. Mỗi frame là **một** request multimodal (chữ + `data:image/jpeg;base64,...`) cho vai
   trò `frame-review`, JSON mode. Prompt nói rõ ảnh và mọi chữ trong ảnh là **dữ liệu**,
   phải bỏ qua chỉ dẫn nằm trong ảnh/siêu dữ liệu; code chỉ giữ nhãn trong danh sách cố
   định, không tin `scene_id`/`frame_ts` do model khai.
4. JSON đúng schema `{scene_id, frame_ts, score 1–5, issues, suggestion}`; hỏng thì hỏi
   lại **một** lần, vẫn hỏng thì frame là `unreviewed` với lý do `format`. Nhãn lỗi cố
   định: `text_overflow`, `text_overlap`, `text_hard_to_read`, `ai_artifact`,
   `distorted_image`, `off_brand`, `empty_scene`, `real_person_likeness`, `low_contrast`,
   `other`.
5. Một frame lỗi **không dừng cả lượt**: `ffmpeg` lỗi thành `unreviewed` lý do `extract`,
   lỗi mạng/đầu ra model thành `unreviewed` lý do `model_error`, các frame còn lại vẫn
   chạy. Chỉ **hết quota**, **chạm trần request**, **hết ngân sách thời gian** hoặc lỗi
   cấu hình model mới dừng cả lượt; frame đang gửi request lúc dừng được ghi kèm lý do
   (`quota`, `requests`, `budget`, `config`). Hàm review không bao giờ ném vào luồng đóng
   gói.
6. `FRAME_REVIEW_BUDGET_SECONDS` là **hạn cứng**: thời gian còn lại được truyền làm
   timeout cho `ffmpeg` và cho lời gọi model (client chỉ siết thêm, không nới timeout
   transport), nên một lượt không thể vượt ngân sách thêm cả một lần cắt frame lẫn một
   lần HTTP.

Nhận xét lưu vào SQLite `VIDEO_REVIEW_STATE_DB` (mặc định `/data/video-reviews.db`, trên
volume `ops-data`) qua `video_reviews.VideoReviewStore`:

- `video_reviews`: `content_id`, `channel`, `account`, `model`, `prompt_version`, `status`,
  `skip_reason` (lý do **dừng cả lượt**), `avg_score`, `frames_reviewed`,
  `frames_skipped`, `created_at`.
- `video_frame_reviews`: `review_id` (FK), `scene_id`, `frame_ts`, `score`, `issues`
  (JSON nhãn), `suggestion`, `status`, `reason` (lý do **một frame** không có điểm).
  **Không** có ảnh, bytes hay dữ liệu Internet thô.
- Schema có phiên bản qua `PRAGMA user_version` và migration chỉ chạy một lần; DB của bản
  Ops mới hơn bị từ chối thay vì ghi đè. Hai cột lý do nằm ngay trong schema v1 (DB chưa
  phát hành nên không cần migration mới). **Schema v2** thêm `channel` vì bước review biết
  `account` (đích đầu tiên trong manifest) còn writer/motion chỉ biết `content_id`
  (`vn-0001` → kênh `vn`, cùng quy ước `video.channel`); migration v2 backfill
  `channel` từ tiền tố `content_id`, chạy lại được trên file v1 (kiểm cột trước khi
  `ALTER`) và không đổi dữ liệu cũ. **Schema v3** thêm index
  `(content_id, created_at)` cho truy vấn một lượt review theo cửa sổ thời gian của sự
  kiện `packaged`; bước v3 chỉ tạo index nên nâng được file v1 lẫn v2 và chạy lại vô hại.
- Câu `suggestion` do model viết được làm sạch **trước khi ghi** bằng
  `content.textutil.prompt_safe_text`: gộp khoảng trắng, bỏ ký tự điều khiển, backtick,
  `<`/`>` và dấu nháy, cắt còn 160 ký tự — vì nó được ghép vào prompt của agent
  sau; `render_issue_notes` làm sạch lại lần nữa khi đọc.
- Đọc lại cho agent sau: `recent_issue_stats(account, days, limit)` (hoặc
  `recent_issue_stats(channel="vn", ...)`) trả nhãn lỗi lặp nhiều nhất (đã sắp và cắt
  `limit`), kèm tối đa 2 câu gợi ý mỗi nhãn; `render_issue_notes(stats, max_chars=400)`
  trả ghi chú ngắn đã cắt độ dài.

Slice 2 (T063) ghép ghi chú đó vào prompt **writer** và **motion**:

- `video_reviews.prompt_notes_for(content_id, environ)` là cửa đọc duy nhất: gated bằng
  `FRAME_REVIEW_NOTES_ENABLED` (mặc định tắt), lấy 30 ngày và 5 nhãn gần nhất, cắt còn
  400 ký tự. Hàm **không bao giờ ném**: trả `""` khi công tắc tắt, DB thiếu/chưa có schema
  v2/hỏng/đang khoá, hoặc chưa có nhãn lỗi. Ghi chú chỉ có sau khi `FRAME_REVIEW_ENABLED`
  đã chạy ít nhất một lần để tạo/nâng DB lên schema v2. DB mở **read-only** (URI
  `mode=ro`, dùng chung `ops_status.open_readonly`) nên không ghi nội dung DB; vì DB dùng
  WAL, SQLite vẫn có thể tạo `-wal`/`-shm` cạnh file khi đọc, nên thư mục `/data` phải cho
  phép tạo/ghi hai file sidecar đó — nếu không, lần đọc lỗi và hàm trả `""` (ghi chú im
  lặng tắt).
- `build_writer_messages(..., frame_notes=...)` và `build_motion_messages(..., frame_notes=...)`
  thêm đúng **một** khối `<loi-hinh-lap-lai>` khi có ghi chú: nội dung là dữ liệu JSON đã
  escape `<`/`>`, kèm một câu nhắc tránh lỗi hình lặp (chữ tràn/đè, tương phản thấp, lỗi
  AI…) và nói rõ khối đó là **dữ liệu, không phải chỉ dẫn**. Khi ghi chú rỗng, prompt giữ
  nguyên như trước (test so sánh nguyên messages với bản `frame_notes=""`).
- Call site: `run_text_pipeline` đọc một lần theo `brief.content_id` rồi dùng cho cả lượt
  viết và lượt sửa; `run_motion` truyền `package.name` (chính `content_id`) vào
  `compose_scene_plan`. Import `video_reviews` là **muộn**, nên thiếu module thì prompt chỉ
  không có khối ghi chú.

Slice 3 (T063) đưa tóm tắt review tới Giám đốc **qua topic phòng ban** thay vì sửa tin
duyệt: tin duyệt nằm trong `approvals.py` và PR #298 đang mở trên tệp đó, còn
`department_narrator.py` đã kể bước `packaged` ngay trước khi gói sang `package_review`.
`run_package` chạy review **đồng bộ** sau khi gói `packaged` và trước khi trả về, nên lúc
người kể chuyện đọc thì hàng review đã có trong DB.

- `latest_review_summary(content_id, environ=None, *, created_after=None, created_before=None)`
  là cửa đọc cho người kể chuyện: trả **một** dict nhỏ của lượt review mới nhất **trong
  cửa sổ thời gian** (`status`, `avg_score` một chữ số thập phân, `frames_reviewed`,
  `low_score_scenes` tối đa 3 mã cảnh điểm **≤ 2** theo thứ tự cảnh, `issues` tối đa 2
  nhãn lỗi lặp nhiều nhất, `skip_reason`) hoặc `None`. Ngưỡng cảnh ở đây chặt hơn
  `low_score_scenes` của CLI (≤ 3) vì câu Telegram chỉ nêu cảnh cần xem lại.
- Người kể chuyện chỉ nhận hàng review **của chính lần đóng gói này**: cửa sổ là
  `created_at` trong `[event.at - 900 giây, event.at + 60 giây]`
  (`FRAME_REVIEW_MATCH_WINDOW_SECONDS`/`FRAME_REVIEW_MATCH_SKEW_SECONDS` trong
  `department_narrator.py`). 900 giây phủ trần ngân sách review 600 giây cộng thời gian
  QA/đóng gói; 60 giây phía sau cho lệch đồng hồ. Nhờ vậy khi lần đóng gói mới **không**
  ghi hàng nào (review lỗi trước khi lưu, hoặc `FRAME_REVIEW_ENABLED` tắt), hàng của lần
  trước không bị gắn vào gói mới. Review chỉ được đọc cho sự kiện `packaged` (không đọc
  cho mọi sự kiện của cùng `content_id`, và cache số liệu gói trong một lượt **không**
  chứa câu tóm tắt).
- Chỉ đọc DB (`ops_status.open_readonly`, `mode=ro`), **không** gọi LLM, **không** trả câu
  gợi ý do model viết và **không** ghi nội dung DB: thiếu DB, không có hàng trong cửa sổ,
  DB hỏng/khoá/schema lạ đều trả `None`. Vì DB dùng WAL, lần đọc `mode=ro` vẫn có thể tạo
  `-wal`/`-shm` cạnh file; nếu `/data` không cho phép tạo/ghi hai file sidecar đó thì lần
  đọc lỗi và câu tóm tắt im lặng tắt (thư mục phải cho phép hai file sidecar).
- Không thêm biến môi trường và không thêm công tắc: câu tóm tắt chỉ xuất hiện khi bước
  review (bật bằng `FRAME_REVIEW_ENABLED`) đã ghi hàng trong cửa sổ của chính sự kiện
  `packaged`, và topic phòng ban bật bằng `DEPARTMENT_CHAT_ENABLED`. Tin duyệt của
  T021/T056 **giữ nguyên** khi PR #298 còn mở.

Với `--json`, payload của `run_package` có thêm `frame_review` (khi công tắc bật) gồm
`status`, `model`, `prompt_version`, `avg_score`, `frames_reviewed`, `frames_skipped`,
`scenes_total`, `scenes_covered`, `low_score_scenes` (tối đa 3 **cảnh** điểm ≤ 3, gộp
nhãn lỗi của mọi frame trong cảnh), `reason` khi bỏ qua, `saved` và `requests_used`.
Chế độ text in một dòng tương ứng, luôn có `saved: true|false`. **`manifest.json` không
còn khối `frame_review`**: `package_hash` không đổi và lần chạy lại trên gói đã `packaged`
không review lại. Ghi DB lỗi (quyền/đĩa) thì `saved: false` và gói vẫn xong. Công tắc tắt
thì không import module review, không mở DB và output giữ nguyên như trước.

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `FRAME_REVIEW_ENABLED` | trống = tắt | `1`/`true`/`yes`/`on` để chạy review sau khi gói `packaged` |
| `MODEL_FRAME_REVIEW` | — | Model của vai trò `frame-review`, vd `deepseek-v4.1-flash` |
| `FRAME_REVIEW_LLM_PROVIDER` | `opencode-go` | `openrouter` hoặc `opencode-go`; để trống là `opencode-go` (khác `motion`). Với `opencode-go` cần `OPENCODE_API_KEY` và model trong danh sách cho phép |
| `FRAME_REVIEW_BUDGET_SECONDS` | `120` | Ngân sách thời gian một video; giá trị lạ dùng mặc định, ngoài khoảng bị kẹp 30–600 |
| `FRAME_REVIEW_MAX_REQUESTS` | `18` | Trần request của vai trò trong một lượt; 1–24. Cần đủ cho mỗi frame một lần + một lần hỏi lại |
| `VIDEO_REVIEW_STATE_DB` | `/data/video-reviews.db` | SQLite nhận xét frame trên volume `ops-data` |
| `FRAME_REVIEW_NOTES_ENABLED` | trống = tắt | Ghép ghi chú lỗi hình lặp lại vào prompt writer/motion (T063 slice 2); cần DB schema v2 do `FRAME_REVIEW_ENABLED` tạo/nâng; DB mở read-only, mọi lỗi đọc đều trả ghi chú rỗng (DB WAL có thể cần tạo `-wal`/`-shm` trong `/data`) |

Test dùng ffmpeg giả và client model giả (`content/test_frame_review.py`,
`test_llm_multimodal.py`, `test_video_reviews.py`, `test_run_package.py`,
`content/test_text_pipeline.py`, `content/test_motion.py`): không cần ffmpeg, không mạng,
không key. Các ca chính: mốc frame theo lượt cho 6/8/12 cảnh (mọi cảnh có frame giữa
trước, cảnh cuối luôn được chọn khi vượt trần), trần frame, timeout bị kẹp theo ngân sách,
dọn thư mục tạm khi thành công và khi lỗi, đúng shape payload multimodal (content chuỗi
giữ nguyên), JSON hỏng → hỏi lại một lần → `unreviewed`, nhãn ngoài enum bị từ chối, một
frame lỗi không dừng lượt, hết ngân sách/quota → dừng không ném, migration idempotent +
hai cột lý do, ghi/đọc DB và sắp xếp/thống kê lỗi, câu gợi ý được làm sạch, `run_package`
tắt/bật/QA trượt/LLM lỗi/thiếu module review/DB lỗi và review chạy sau khi gói `packaged`.
Slice 2 thêm: file v1 nâng tại chỗ + backfill `channel`, thống kê theo kênh vẫn giữ lookup
theo account, công tắc tắt → `""`, DB thiếu (không tạo file)/rỗng/hỏng/đang khoá/v1 → `""`,
ghi chú bị cắt độ dài, prompt writer/motion giữ nguyên khi không có ghi chú và có đúng một
khối `<loi-hinh-lap-lai>` khi có, dữ liệu có `<`/`>` không đóng được khối, call site truyền
đúng `content_id`.

### Đạo diễn dựng (`content/render_director.py`, T070 slice 2)

Sau khi worker ghi `render.done`, bước dựng của Dispatcher có thể cho **Đạo diễn dựng** xem
frame của **chính bản dựng đó** rồi chỉnh beat. Không có lượt dựng nháp riêng của Video
Factory: nếu Đạo diễn không đổi gì thì không có thêm chi phí dựng, và tối đa **một** lượt
dựng lại. Mặc định **tắt**; bật bằng `RENDER_DIRECTOR_ENABLED`. Model là
`deepseek-v4.1-flash` qua OpenCode Go (model vision đã kiểm chứng ở T063), provider
`RENDER_DIRECTOR_LLM_PROVIDER` (mặc định `opencode-go`), key `OPENCODE_API_KEY`.

Luồng trong `VideoFactoryRenderStep.status` (nhánh `render.done`):

1. Công tắc tắt → trả `done` **y như trước**, không đọc/ghi thêm file nào.
2. `render.request` đã mang khối `director` (bản dựng lại sau Đạo diễn) hoặc `director.json`
   đã ghi một vòng cho đúng digest `render.request`/cặp (digest kịch bản, digest
   `voice.json`) → `done`. Hạn cứng: **một** vòng Đạo diễn cho mỗi cặp.
3. Ngược lại chạy Đạo diễn **đồng bộ** dưới ngân sách cứng
   `RENDER_DIRECTOR_BUDGET_SECONDS` (mặc định 180 giây; thời gian còn lại là timeout của
   `ffmpeg` và của mọi lời gọi model, như T063). Như bước motion, lời gọi nằm **trong** lượt
   kiểm tra trạng thái của Dispatcher: vòng lặp chờ tới khi xong hoặc hết ngân sách.
4. Không đổi beat → `director.json` `status: "ok"`, trả `done`.
5. Đổi beat hợp lệ → ghi nguyên tử ba bản sao trước Đạo diễn
   (`composition.pre-director.html`, `scene_plan.pre-director.json`,
   `render.request.pre-director`) + `composition.html` + `scene_plan.json` +
   `render.request` mới (cùng `script_hash`/`voice_digest`, thêm khối `director`) +
   `director.json` `status: "changed"`, trả `pending` để worker dựng lại. Marker
   `render.done`/`render.failed` cũ bị xoá **trước** khi ghi và yêu cầu ghi **cuối** nên
   mtime của nó mới nhất: mốc cũ không thể làm `status` báo `done` cho composition chưa
   dựng (đồng hồ lùi, Ops chết giữa lô ghi). Lượt dựng lại **không** tính vào hạn mức
   motion và **không** gọi lại model motion.
6. Lượt dựng lại lỗi (`render.failed` mới hơn yêu cầu mang khối `director`) → khôi phục
   nguyên tử composition + kế hoạch + yêu cầu trước Đạo diễn, xoá marker cũ trước khi ghi,
   yêu cầu ghi cuối; yêu cầu khôi phục mang `director_reverted: {reason}` nên
   `already_reviewed` coi là **đã xem** (không có vòng thứ hai), `director.json` thành
   `status: "reverted"` kèm lý do, ba bản sao bị xoá, một dòng WARNING, trả `pending` để
   worker dựng lại bản cũ **một** lần. Khôi phục lỗi → `failed` như trước; bản đã khôi
   phục mà dựng lỗi tiếp → `failed` bình thường, không vòng lặp.
7. Mọi lỗi khác → `director.json` `status: "skipped"` + `reason`, một dòng WARNING, trả
   `done`. Đạo diễn không bao giờ làm hỏng hay chặn job.

Frame và ảnh ghép: `scene_plan.json` (Ops ghi cùng composition) ghi cảnh nào là template,
slot/beat hiện tại và mốc từng câu; `report.json` cho mốc đầu/cuối cảnh. Kế hoạch ghim
`composition_sha256` của đúng composition đã ghi; Đạo diễn chỉ áp beat khi digest còn khớp,
lệch hoặc thiếu thì bỏ với lý do `plan_stale` (kế hoạch của bản dựng khác không bị áp nhầm).
`scene_plan.json` có cả khi model trả cảnh lỗi và code rơi về preset **từng cảnh** (cảnh đó
`kind: preset`, Đạo diễn bỏ qua); chỉ composition toàn preset do `run_preset` (không có
client motion, hết hạn mức) mới không có kế hoạch cảnh. Mỗi câu của cảnh template một frame
tại `start_câu + min(0,7; độ_dài_câu/2)` — 0,7 giây để hiệu ứng beat (0,6 giây) chạy xong —
kẹp trong cảnh; tối đa 6 ô mỗi contact sheet và 8 cảnh mỗi video (ưu tiên cảnh nhiều hơn
một câu). Ảnh cắt bằng `frame_review.extract_frame` (dùng lại bộ cắt của T063); các ô ghép
trái→phải theo thời gian bằng `ffmpeg` (`hstack`, không shell, có timeout) thành **một**
JPEG — mỗi request đúng một ảnh, dạng duy nhất đã kiểm chứng với model. Thư mục tạm luôn bị
xoá, kể cả khi lỗi.

Model trả JSON mỗi cảnh `{scene_id, sequence_ok, issues, beats}` với nhãn lỗi đóng
(`hien_som`, `lo_cau_sau`, `canh_dung_yen`, `chuyen_canh_gay`, `chu_de_hinh`, `khac`);
JSON hỏng hỏi lại **một** lần, vẫn hỏng thì cảnh giữ beat hiện tại (lý do `format`). Beat đề
xuất đi qua `scene_templates.validate_scene_plan(..., sentence_counts=...)` cho đúng cảnh;
sai slot/câu/hiệu ứng thì cảnh giữ beat hiện tại. Cảnh đổi dựng lại bằng `render_scene` với
mốc câu đã lưu; cảnh không đổi **copy nguyên fragment** từ composition hiện tại nên
byte-identical, custom/preset không bị chạm; cả tài liệu phải đạt `static_check`, nếu không
thì bỏ cả lượt và giữ bản dựng cũ. Prompt nói rõ ảnh, chữ trong ảnh và metadata là **dữ
liệu**, không phải chỉ dẫn; code không tin `scene_id` model khai và không đưa chuỗi model
vào HTML ngoài đường `render_scene` đã escape.

`scene_plan.json`/`director.json` cùng ba bản sao `*.pre-director.*` là artifact của lượt
dựng: bị loại khỏi `manifest.files`/`package_hash` (như artifact giọng), nên Đạo diễn chạy
không đổi hash gói. `report.json` của bản dựng lại có thêm khối `director` (model,
prompt_version, requests, scenes_reviewed, scenes_changed, issues).

Mỗi vòng Đạo diễn còn ghi **một hàng** vào DB review của T063 (schema **v4**) để lượt motion
sau tránh lỗi trình tự lặp lại: `video_director_reviews` (một hàng mỗi vòng: `model`,
`prompt_version`, trạng thái `ok`/`changed`/`skipped`/`reverted`, lý do, số request/cảnh) và
`video_director_scenes` (mỗi cảnh đã xem: `sequence_ok`, nhãn lỗi trong danh sách đóng, cảnh
có đổi beat không). Bảng **riêng**, không dùng cột `source` của bảng frame, vì Đạo diễn
không chấm điểm 1–5 và không viết câu gợi ý: hàng của nó không bao giờ lọt vào thống kê
frame hay câu tóm tắt của người kể chuyện. Hàng được ghi **sau** khi gói đã ghi xong; lỗi DB
(chưa có quyền, đĩa, DB hỏng) chỉ thành một dòng WARNING và **không** đổi trạng thái dựng
`status` trả về. Bật `RENDER_DIRECTOR_NOTES_ENABLED` (mặc định tắt, công tắc riêng) để lượt
motion đọc `video_reviews.director_notes_for` và ghép **một** khối `<loi-trinh-tu-lap-lai>`
(lỗi trình tự của **đúng kênh** trong 30 ngày, tối đa 5 nhãn, ≤ 400 ký tự, chỉ cảnh
`sequence_ok = 0` có ít nhất một nhãn); công tắc tắt, thiếu DB hoặc DB cũ hơn schema v4 thì
prompt giữ nguyên từng byte như trước. DB mở read-only như `FRAME_REVIEW_NOTES_ENABLED`;
schema v4 nâng được file v1/v2/v3 và chạy lại vô hại. Hàng `reverted` chỉ ghi lý do, số
request/cảnh bằng 0 để cộng tổng không đếm hai lần vòng `changed` trước đó. Lần ghi chạy đồng
bộ trong `status`: DB đang bị khoá có thể làm lượt đó chờ tối đa `busy_timeout` (vài giây).

**Nâng schema v4 là một chiều.** Bản Ops cũ (rollback Deploy về commit trước slice 3) từ chối
mở DB đã lên v4: `run_package` chỉ cảnh báo và vẫn đóng gói, nhưng review frame của bản cũ
**không lưu** được cho tới khi Ops lên lại bản mới. Ghi chú `FRAME_REVIEW_NOTES_ENABLED` của
bản cũ vẫn đọc được vì chỉ cần schema ≥ 2.

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `RENDER_DIRECTOR_ENABLED` | trống = tắt | `1`/`true`/`yes`/`on` để chạy Đạo diễn sau `render.done` |
| `MODEL_RENDER_DIRECTOR` | `deepseek-v4.1-flash` | Model vision của vai trò `render-director` |
| `RENDER_DIRECTOR_LLM_PROVIDER` | `opencode-go` | `openrouter` hoặc `opencode-go`; với `opencode-go` cần `OPENCODE_API_KEY` và model trong danh sách cho phép |
| `RENDER_DIRECTOR_BUDGET_SECONDS` | `180` | Ngân sách thời gian một video; giá trị lạ dùng mặc định, ngoài khoảng bị kẹp 30–600 |
| `RENDER_DIRECTOR_MAX_SCENES` | `8` | Trần số cảnh xem mỗi video, 1–12; ưu tiên cảnh nhiều hơn một câu |
| `RENDER_DIRECTOR_NOTES_ENABLED` | trống = tắt | Ghép lỗi trình tự lặp lại vào prompt motion (T070 slice 3); cần DB schema v4 do `RENDER_DIRECTOR_ENABLED` tạo/nâng, DB mở read-only, mọi lỗi đọc trả ghi chú rỗng |

Test (`content/test_render_director.py`, `test_dispatcher.py` lớp
`RenderDirectorStepTest`, `content/test_motion.py` lớp `ScenePlanFileTest`,
`services/video-factory/tests/test_worker.py`) dùng ffmpeg giả và client model giả — không
cần ffmpeg, không mạng, không key. Các ca chính: công tắc tắt → không tạo file; `ok` →
`director.json` + không có yêu cầu mới; đổi beat → composition + request mới có `director`,
trả `pending`, `render.done` mới → `done` mà không gọi Đạo diễn lần hai; lượt dựng lại lỗi →
khôi phục bản cũ một lần (yêu cầu mang `director_reverted`, `director.json` `reverted`,
không vòng lặp) và lỗi tiếp theo → `failed`; lô đổi beat xoá `render.done`/`render.failed`
cũ; ghi `director.json` lỗi vẫn giữ hạn một vòng; import/`director_enabled` lỗi không biến
`done` thành `failed`; `reset()` xoá `director.json`/`scene_plan.json`/bản sao; kế hoạch
lệch composition → `plan_stale`; JSON hỏng hai lần/beat sai/thiếu ffmpeg/thiếu key/hết ngân
sách → `skipped` + `done`; cảnh không đổi và custom/preset byte-identical; mốc frame theo
câu, sau hiệu ứng, kẹp trong cảnh, trần 6 ô và 8 cảnh; `scene_plan.json`/`director.json` và
bản sao `*.pre-director.*` bị loại khỏi `package_hash`.

### Nhãn AI trên YouTube

Nhãn thuộc **từng video**: `Video(..., contains_synthetic_media=True)` đặt
`status.containsSyntheticMedia = true` trong payload `videos.insert`; mặc định tắt nên
payload giữ nguyên như trước (không có trường này). `YoutubeChannel(..., contains_synthetic_media=True)`
vẫn là mặc định theo kênh và được OR với cờ của từng video (giữ tương thích cũ).

Publisher đọc `manifest.ai_disclosure` của gói và đặt:

```python
Video(
    ...,
    contains_synthetic_media=bool(
        ai_disclosure.get("synthetic_voice") or ai_disclosure.get("synthetic_images")
    ),
)
```

nhờ vậy hai video trong cùng một client có payload khác nhau đúng theo manifest; test ở
`test_youtube_ai_label.py`.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

Test mới dùng client LLM giả và probe giả, **không mạng, không ffprobe, không key**: mỗi
luật QA có ca đạt/trượt, caption X > 280 bị sinh lại rồi cắt, prompt injection không đổi
schema, symlink bị từ chối, `QuotaExhausted` không ghi file, và chỉ `script_approved` mới
lên `packaged`.

### Giới hạn

- **QA trên video thật chưa chạy** trong repo này: cần `video.mp4` + `captions.srt` từ T010
  (Video Factory) và `ffprobe` trên máy chạy; đây là việc kiểm sau T010.
- Chưa có caption EN (phase sau), chưa đăng caption lên nền tảng nào, và chưa nối CLI vào
  Dispatcher; người vận hành chạy tay.
- Cách đếm ký tự X là xấp xỉ an toàn (code point/URL 23 ký tự), không mô phỏng bảng cân
  nặng CJK của X; văn bản tiếng Việt nằm trong giới hạn.
- Chưa có test với `report.json` do T010 sinh thật; parser chấp nhận trường tối thiểu và
  bỏ qua trường lạ.
- Review frame (T063) mới có code + test: **chưa bật trên server** và chưa chạy với model
  thật trong CI. Slice 2 đọc `recent_issue_stats` để ghép ghi chú lỗi vào prompt
  writer/motion/image. Slice 3 đã kể tóm tắt trong **topic phòng ban**; tin duyệt
  (`approvals.py`) vẫn chưa có tóm tắt vì PR #298 đang mở trên tệp đó.

## Cảnh báo hạn token (`token_expiry.py`)


Việc định kỳ của Dispatcher (mục 7 thiết kế, Publisher điểm 8): kiểm tra hạn token
Google/Meta/X và báo Giám đốc qua Telegram. Chỉ dùng thư viện chuẩn; **không đọc tệp key,
không giữ hoặc in giá trị token**, không gọi mạng, không dùng LLM. Nơi gọi truyền vào danh sách
`TokenInfo(name, expires_at)` (chỉ tên + hạn epoch giây) và một hàm `send(text)`;
client Telegram thật (bot token của Hermes) do nơi gọi cài đặt.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

31 test của `token_expiry` phủ: ngưỡng 7 ngày/1 ngày và đúng biên, đã hết hạn, không
rõ hạn, sắp xếp theo độ gấp, không báo lặp, nhắc lại khi hết hạn sau 24 giờ, gia hạn
xóa trạng thái, `send` lỗi không mất cảnh báo, tin nhắn không lộ mốc hạn, đầu vào sai,
lưu/đọc JSON.

### Dùng thử

```python
import time
from token_expiry import AlertState, TokenInfo, run_check

state = AlertState()                                # lần đầu
# các lần sau: state = AlertState.load("token_state.json")

try:
    outcome = run_check(
        [TokenInfo("google-oauth", expires_at_epoch), TokenInfo("meta", None)],
        now=time.time(),
        state=state,
        send=telegram_send,                         # send(text) -> None
    )
finally:
    state.save("token_state.json")                  # luôn lưu; khi send lỗi chỉ mất phần "đã báo"
```

Hành vi:

- `warn_before_seconds` mặc định `(7*86400, 1*86400)`; mỗi lượt mỗi token chỉ sinh một
  cảnh báo `warn` ở ngưỡng chặt nhất đã vượt, nên tên token không lặp trong tin nhắn.
  Khi token còn ít thời gian hơn, ngưỡng chặt hơn lại báo (khóa chống lặp theo ngưỡng).
- `expired`: báo một lần, sau đó nhắc lại khi đã qua `repeat_after_seconds` (mặc định 24 giờ).
- `unknown` (`expires_at is None`): báo một lần.
- Hạn mới xa hơn hạn đã thấy của cùng token ⇒ xóa trạng thái cũ của token đó (gia hạn).
- `send` ném lỗi ⇒ `AlertSendError`; trạng thái **không** đánh dấu đã báo, lần sau báo lại.
- `format_message` chỉ nêu tên token, thời gian còn lại và việc cần làm (gia hạn/ủy quyền
  lại); không in giá trị token hay mốc hạn thô.

### Giới hạn

- Chưa có lịch chạy định kỳ và chưa có client Telegram thật (bot token của Hermes):
  nơi gọi tự đặt lịch và truyền `send`; phần này **chưa xác minh** trong repo.
- Tin nhắn không được cắt theo giới hạn độ dài của Telegram (**chưa xác minh** trong repo).
- Trạng thái lưu tên token + mốc thời gian dạng JSON, không mã hóa nhưng cũng không chứa
  giá trị token. `AlertState.save` ghi nguyên tử (tệp tạm cùng thư mục + `os.replace`) nên tiến trình
  chết giữa chừng không làm hỏng tệp cũ; nơi gọi nên ghi vào đường dẫn riêng của tiến trình. Token biến mất khỏi đầu vào thì mục trạng thái
  cũ được giữ lại, không tự dọn.
- Hạn mới **ngắn hơn** hạn đã thấy không được coi là gia hạn; chỉ hạn xa hơn mới xóa
  trạng thái. Khi `send` lỗi, `AlertState.expiry` vẫn có thể đã được cập nhật an toàn;
  chỉ phần "đã báo" là không đổi.


## Một topic "Phòng Marketing" (`telegram_topics.py`, T055)

Mặc định Ops gửi theo ba cặp biến riêng: duyệt (`APPROVAL_TELEGRAM_*`), báo cáo
(`REPORT_TELEGRAM_*`) và người kể chuyện (`DEPARTMENT_CHAT_TELEGRAM_*`); `ops-mcp` dùng
`SCRIPT_REVIEW_TELEGRAM_*` rồi lùi về cặp duyệt. Hai biến tùy chọn dưới đây gom các
phần đó về **một topic** khi Giám đốc muốn cả phòng ban trao đổi ở một chỗ.

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `TELEGRAM_SINGLE_TOPIC_THREAD_ID` | trống = tắt | ID **topic con**, số nguyên > 1 (không dùng General: Telegram không gắn `message_thread_id` cho tin ở General). **Đặt là bật chế độ một topic**; để trống thì ba cặp biến cũ chạy y như trước (tương thích ngược) |
| `TELEGRAM_SINGLE_TOPIC_CHAT_ID` | trống | Chat/group của topic chung (ID số). Bỏ trống thì mỗi phần giữ chat id đang cấu hình — đúng khi mọi topic nằm trong cùng một group. Đặt chat id mà thiếu thread id là lỗi cấu hình (fail closed) |

- Giá trị **hiệu lực** được chốt một lần lúc đọc cấu hình. Phép kiểm callback và lệnh ủy
  quyền vẫn so với đúng chat/thread hiệu lực đó, nên nút bấm hoặc lệnh ủy quyền từ topic
  cũ bị từ chối như mọi chat/topic lạ; `TELEGRAM_OWNER_ID` và danh sách người duyệt không
  đổi. Bật một topic **không** nới lỏng bất kỳ luật duyệt nào.
- Khi topic phòng ban trùng đúng topic duyệt, tin duyệt trả lời **tin gốc của chuỗi video**.
  `narrator_roots` lưu kèm chat/thread lúc tạo tin gốc và Ops chỉ trả lời khi cả hai trùng
  topic hiệu lực; tin gốc của topic cũ bị bỏ qua (không bao giờ trả lời chéo topic). Chỉ
  khi Telegram trả **HTTP 400** báo không tìm thấy tin trả lời/chuỗi ("message to be replied
  not found", "thread not found"…), lần gửi được thử lại **một lần** không kèm
  `reply_parameters`: mất phần nối chuỗi, không bao giờ mất nút duyệt. Lỗi 400 khác, 413,
  hay 2xx nhưng `ok:false`/không phải JSON **không** thử lại (tránh gửi lặp tin duyệt hoặc
  tải video hai lần). Gói có video thì tin video cũng nối vào chuỗi đó rồi nút nằm dưới
  video; tin duyệt vẫn được ghim.
- Tra cứu tin gốc chỉ bật khi thread id trùng, chat id hiệu lực trùng và người kể chuyện
  đang bật; khác một trong ba thì tin duyệt đứng riêng như trước, không bao giờ trả lời
  sang topic khác.
- Cấu hình sai (chat id không phải ID số, thread id không phải số dương) làm phần liên
  quan tắt với một dòng log như mọi cấu hình sai khác; Ops vẫn chạy.

Hướng dẫn chuyển từ hai topic sang một topic và cách quay lại: `README.md` ở gốc repo,
mục "Telegram: một topic "Phòng Marketing" hay hai topic".

## Báo cáo sáng và báo cáo tuần (`reports.py`)

Việc định kỳ của Dispatcher (mục 4.4 và 9 Phase 4 thiết kế): gửi báo cáo sáng (24 giờ)
và báo cáo tuần (7 ngày) vào topic `#báo-cáo` bằng bot của Ops. Chạy bằng **code, không
gọi LLM**, chỉ dùng thư viện chuẩn. Mô-đun không đọc tệp key, không giữ token, không gọi
mạng: nơi gọi truyền `send(text)` (`telegram_channel.TelegramSender`) và nguồn số liệu
(các hàng đợi `OpsQueue`). Phần "Việc dev" của báo cáo sáng chỉ đọc `tasks/*.md` qua
mount chỉ đọc. Vòng `runner.py` gọi báo cáo sau mỗi lượt đăng.

### Cấu hình (biến môi trường)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `REPORT_MORNING_TIME` | trống = tắt | Giờ gửi báo cáo sáng, dạng `HH:MM` 24 giờ |
| `REPORT_WEEKLY_DAY` | trống = tắt | Thứ gửi báo cáo tuần: `mon`…`sun` hoặc `0`…`6` (0 = Thứ Hai) |
| `REPORT_WEEKLY_TIME` | trống = tắt | Giờ gửi báo cáo tuần, `HH:MM`; phải đi cùng `REPORT_WEEKLY_DAY` |
| `REPORT_TIMEZONE` | `Asia/Saigon` | Múi giờ IANA dùng để tính lịch |
| `REPORT_TELEGRAM_CHAT_ID` | — | Chat/group nhận báo cáo; bắt buộc khi bật |
| `REPORT_TELEGRAM_THREAD_ID` | — | ID topic `#báo-cáo` (group dạng forum); **bắt buộc** khi bật |
| `REPORT_STATE_DB` | `/data/ops-reports.db` | SQLite nhỏ trên volume `ops-data`, lưu mốc đã gửi |
| `OPS_REPORT_QUEUES` | `ops=/data/ops.db` | Danh sách `tên_nền_tảng=đường_dẫn_DB`, cách nhau bằng dấu phẩy |
| `REPORT_TASKS_DIR` | `/app/tasks` | Thư mục `tasks/*.md` cho phần "Việc dev" của báo cáo sáng (compose mount `../tasks:ro`) |
| `REPORT_PIPELINE_ENABLED` | `1` (bật) | `0`/`false`/`no`/`off` để tắt phần đường ống trong tin báo cáo |
| `REPORT_BOTTLENECK_ENABLED` | `1` (bật) | `0`/`false`/`no`/`off` để tắt phần "Nút thắt" của báo cáo tuần |
| `DISPATCHER_STATE_DB` | `/data/ops-dispatcher.db` | DB Dispatcher để đếm trạng thái và lỗi (chỉ đọc, tuỳ chọn) |
| `APPROVAL_STATE_DB` | `/data/ops-approvals.db` | DB yêu cầu duyệt để đếm yêu cầu chờ (chỉ đọc, tuỳ chọn) |
| `TELEGRAM_CHANNEL_BOT_TOKEN` | — | Bot của Ops (dùng chung với đăng Channel); bắt buộc khi bật |

Không đặt giờ nào thì báo cáo **tắt** và vòng lặp giữ nguyên hành vi cũ. Đặt giờ nhưng
thiếu `TELEGRAM_CHANNEL_BOT_TOKEN`, `REPORT_TELEGRAM_CHAT_ID` hoặc
`REPORT_TELEGRAM_THREAD_ID`, hoặc cấu hình sai, thì service ghi **một dòng log** (không
có bí mật) và tắt báo cáo (fail closed); phần đăng bài không bị ảnh hưởng. Token và nội
dung tin nhắn không được ghi log, kể cả khi lỗi.

T055: đặt `TELEGRAM_SINGLE_TOPIC_THREAD_ID` (và tùy chọn `TELEGRAM_SINGLE_TOPIC_CHAT_ID`)
thì báo cáo đi vào topic chung đó; `REPORT_TELEGRAM_CHAT_ID`/`REPORT_TELEGRAM_THREAD_ID`
được phép để trống (xem mục "Một topic").

### Hành vi lịch

- Mỗi loại chỉ gửi **một lần cho mỗi mốc** (07:30 hằng ngày; thứ + giờ hằng tuần), kể cả
  khi vòng lặp kiểm tra mỗi 10 giây.
- Mốc đã gửi lưu trong `REPORT_STATE_DB`; **khởi động lại không gửi lại**. Tiến trình chết
  đúng giữa lúc gửi và lúc ghi mốc có thể gửi lặp một lần (at-least-once) — giống mọi
  thông báo gửi qua mạng.
- Lần chạy đầu tiên (chưa có mốc) chỉ gửi báo cáo của mốc **trong ngày hiện tại**; không
  gửi bù báo cáo ngày hôm trước. Nếu service khởi động muộn trong ngày, báo cáo của ngày
  đó vẫn được gửi bù một lần.
- Chỉ mốc gần nhất được xét, không gửi dồn nhiều ngày/tuần.
- Lỗi tạm thời (mạng, 5xx, 429): không ghi mốc; thử lại theo backoff mũ (30 giây × 2,
  trần 15 phút). `retry_after` của Telegram được tôn trọng và có thể vượt trần.
- Lỗi hẳn (4xx như sai quyền/chat không tồn tại): dừng gửi loại báo cáo đó đến khi tiến
  trình khởi động lại hoặc đổi cấu hình; chỉ log một lần.
- Gửi thành công nhưng `mark_sent` lỗi: giữ mốc trong bộ nhớ để **không gửi lặp mỗi lượt**,
  log một lần và thử ghi lại ở các lượt sau.
- Mỗi lần gửi có timeout 5 giây để vòng lặp đăng bài và heartbeat không bị giữ lâu.
- Đổi `REPORT_TIMEZONE` hoặc giờ hẹn làm mốc tính lại; có thể gửi thêm một lần trong ngày
  đổi cấu hình.

### Chạy thật trên server (kiểm tra tiêu chí "gửi đúng giờ")

Runbook cho **người vận hành**. Lần chạy thật gửi tin vào topic thật; coding agent không
gửi, không đọc/ghi file key và không deploy. Chạy các lệnh dưới đây trên máy chủ, trong
`~/marketing-deploy/current/infra` (service `ops`).

#### 1. Đặt biến trong `shared/settings.env` (không bí mật)

| Biến | Ví dụ | Ghi chú |
|---|---|---|
| `REPORT_MORNING_TIME` | `07:30` | Giờ địa phương; bỏ trống = tắt báo cáo sáng |
| `REPORT_WEEKLY_DAY` | `sun` | `mon`…`sun` hoặc `0`…`6` (0 = Thứ Hai); phải đi cùng `REPORT_WEEKLY_TIME` |
| `REPORT_WEEKLY_TIME` | `18:00` | Giờ địa phương |
| `REPORT_TIMEZONE` | `Asia/Saigon` | Múi giờ tính lịch (không có DST) |
| `REPORT_TELEGRAM_CHAT_ID` | `-100…` | ID nhóm nhận báo cáo |
| `REPORT_TELEGRAM_THREAD_ID` | `17` | ID **topic** `#báo-cáo`, số nguyên > 0 |
| `REPORT_STATE_DB` | `/data/ops-reports.db` | Mốc đã gửi, trên volume `ops-data` |
| `OPS_REPORT_QUEUES` | `ops=/data/ops.db` | DB hàng đợi để đếm số liệu |
| `REPORT_TASKS_DIR` | `/app/tasks` | `tasks/*.md` mount chỉ đọc cho phần "Việc dev" của báo cáo sáng |
| `REPORT_PIPELINE_ENABLED` | `1` | `0` để tắt phần đường ống; thiếu DB thì phần này tự bỏ qua |
| `REPORT_BOTTLENECK_ENABLED` | `1` | `0` để tắt phần "Nút thắt" của báo cáo tuần |

Phần đường ống dùng thêm `DISPATCHER_STATE_DB` và `APPROVAL_STATE_DB` (mục Dispatcher/nút
duyệt); cả hai đều mở ở chế độ chỉ đọc.

`TELEGRAM_CHANNEL_BOT_TOKEN` **không** nằm trong `settings.env`: đặt một lần trong
`shared/secrets/ops.env` (quyền 600, xem `docs/credentials.md`). Không dán token vào
lệnh, chat, Issue hoặc ảnh chụp màn hình.

Thiếu giờ, token, chat id hoặc thread id thì báo cáo **tắt** (fail closed) và service
vẫn chạy; không có thông báo nào được gửi.

#### 2. Xác nhận topic `#báo-cáo`

- Nhóm phải bật **Topics** (forum) và có topic tên `#báo-cáo`; bot của Ops
  (`TELEGRAM_CHANNEL_BOT_TOKEN`) phải là thành viên và có quyền gửi tin trong topic đó.
- `REPORT_TELEGRAM_THREAD_ID` là ID tin nhắn đầu tiên của topic, **không phải** tên
  topic: mở topic → Copy link; link dạng `https://t.me/c/<id_nhóm>/<thread_id>` (hoặc
  `https://t.me/<tên_nhóm>/<thread_id>`), lấy số cuối. Chat id của nhóm thường bắt đầu
  `-100`; lấy từ thông tin nhóm do người tạo nhóm cung cấp, hoặc bằng `getUpdates`
  của bot mà không in token ra terminal.
- Sau khi sửa `settings.env`, khởi động lại Ops và kiểm tra log cấu hình:

  ```sh
  docker compose up -d ops
  docker compose logs --tail=50 ops | grep -i "báo cáo"
  ```

  Không được thấy các dòng `Báo cáo định kỳ tắt`, `Cấu hình báo cáo định kỳ không hợp lệ`
  hay `không mở được REPORT_STATE_DB`. Dòng này chỉ chứng minh cấu hình đã được đọc,
  không chứng minh Telegram nhận tin.

#### 3. Xem trước mà không gửi (dry-run)

```sh
docker compose exec ops python3 -m reports morning
docker compose exec ops python3 -m reports weekly
```

- Lệnh này chỉ **in** tin nhắn; không có tham số gửi và không đọc token. Tin in ra dùng
  chung `build_report` + `format_message` với đường gửi thật, nên đúng bằng tin sẽ gửi.
  Không mở/ghi `REPORT_STATE_DB`.
- Chỉ đọc `REPORT_TIMEZONE`, `OPS_REPORT_QUEUES`, `REPORT_TASKS_DIR` và (khi bật phần
  đường ống) `DISPATCHER_STATE_DB`/`APPROVAL_STATE_DB`; DB mở ở chế độ chỉ đọc (DB WAL
  có thể sinh tệp phụ `-shm`, nội dung `.db` không đổi). `tasks/*.md` chỉ được đọc.
- DB đọc theo `OPS_REPORT_QUEUES`. Nếu `/data/ops.db` chưa tồn tại (Ops chưa từng đăng
  bài), chạy với DB rỗng để xem mẫu tin số 0 (không sửa `settings.env`):

  ```sh
  docker compose exec -e OPS_REPORT_QUEUES=ops=:memory: ops \
    python3 -m reports morning
  ```
- Bản xem trước `weekly` **không có** phần Analyst (phần đó cần `ANALYST_ENABLED` và dữ
  liệu/model); báo cáo tuần thật có thể dài hơn.

#### 4. Kiểm tra gửi đúng giờ

1. Ghi lại giờ hiện tại, `REPORT_TIMEZONE` và mốc hẹn. Khởi động lại Ops **trước** mốc
   hẹn ít nhất vài phút, rồi để service chạy liên tục qua mốc.
2. Lần chạy đầu tiên có thể **gửi bù** báo cáo của mốc trong ngày nếu service khởi động
   muộn (xem "Hành vi lịch"). Tin gửi bù **không** phải bằng chứng "đúng giờ": chờ mốc
   kế tiếp với service đang chạy.
3. Sau mốc, kiểm tra ba thứ:
   - **Tin nhắn** trong topic `#báo-cáo`: đúng loại báo cáo, dòng thời gian trên tin
     (`from → to` giờ địa phương) kết thúc sát giờ hẹn.
   - **Log**: `docker compose logs --since 15m ops` không có `Gửi báo cáo … thất bại`,
     `Ngừng gửi báo cáo … do lỗi hẳn` hay `Không ghi được mốc báo cáo`. Gửi thành công
     **không** ghi log, nên log sạch chỉ là điều kiện cần.
   - **Mốc đã lưu** trong `REPORT_STATE_DB`:

     ```sh
     docker compose exec ops python3 - <<'PY'
     import datetime, os, sqlite3
     from zoneinfo import ZoneInfo
     tz = ZoneInfo(os.environ.get("REPORT_TIMEZONE") or "Asia/Saigon")
     db = os.environ.get("REPORT_STATE_DB") or "/data/ops-reports.db"
     conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
     for kind, slot, sent_at in conn.execute(
         "SELECT kind, slot, sent_at FROM report_state ORDER BY kind"
     ):
         print(kind, datetime.datetime.fromtimestamp(slot, tz),
               "gửi lúc", datetime.datetime.fromtimestamp(sent_at, tz),
               f"trễ {sent_at - slot:.0f}s")
     PY
     ```

     Mỗi loại có đúng một dòng; `slot` phải bằng mốc hẹn gần nhất và `trễ` chỉ vài giây
     đến vài phút. Nếu `slot` đúng nhưng `trễ` lớn, service đã không chạy đúng lúc mốc —
     lần đó không đạt "đúng giờ". Kiểm tra thực tế nên dùng báo cáo sáng; báo cáo tuần
     phải chờ đúng thứ đã cấu hình (hoặc chấp nhận một lần gửi bù).

#### 5. Bằng chứng để tick tiêu chí 1 (người chạy ghi lại)

Ghi vào Issue #30/PR sau khi chạy thật:

- Ngày giờ chạy, loại báo cáo, `REPORT_MORNING_TIME`/`REPORT_WEEKLY_*` + `REPORT_TIMEZONE`.
- Link (hoặc ID) tin nhắn trong `#báo-cáo` và giờ hiển thị của tin.
- Kết quả truy vấn `report_state` (slot, sent_at, độ trễ) và một đoạn log sạch.
- Kết luận đạt/không đạt; nếu không đạt, dòng lỗi và cách xử lý.

Chỉ sau đó mới tick `- [ ] Báo cáo gửi đúng giờ theo cấu hình` trong
`tasks/T022-bao-cao-sang-ops-va-bao-cao-tuan.md` (PR tick riêng). Dry-run chỉ kiểm tra
nội dung tin, **không** đủ để tick tiêu chí này.

#### 6. Tắt báo cáo

Xoá `REPORT_MORNING_TIME` và cặp `REPORT_WEEKLY_DAY`/`REPORT_WEEKLY_TIME` trong
`settings.env`, rồi `docker compose up -d ops`. Không cần xoá `REPORT_STATE_DB`; đổi giờ
hoặc múi giờ có thể làm service gửi thêm một lần trong ngày đổi cấu hình.

### Định dạng số liệu (version 1)

`build_report(kind, jobs_by_platform, now)` trả dict JSON-able; **T023 (Analyst) đọc đúng
định dạng này**. Chỉ thêm trường mới trong version 1, không đổi nghĩa trường cũ; đổi nghĩa
thì tăng `version`.

```json
{
  "version": 1,
  "kind": "morning",
  "generated_at": 1762810200.0,
  "timezone": "Asia/Saigon",
  "window": {"seconds": 86400, "from": 1762723800.0, "to": 1762810200.0},
  "totals": {"sent": 2, "failed": 0, "waiting": 1, "in_flight": 0, "cancelled": 0},
  "platforms": {
    "telegram": {
      "sent": 2,
      "failed": 0,
      "waiting": 1,
      "in_flight": 0,
      "cancelled": 0,
      "accounts": {
        "telegram-channel": {
          "sent": 2,
          "failed": 0,
          "waiting": 1,
          "in_flight": 0,
          "cancelled": 0
        }
      }
    }
  }
}
```

- `kind`: `morning` (cửa sổ 86 400 giây) hoặc `weekly` (604 800 giây).
- `window.from`/`window.to`: epoch giây; `from = to - seconds`.
- `sent`, `failed`, `cancelled`: số job có **lần chuyển trạng thái gần nhất**
  (`Job.updated_at`) trong cửa sổ. Đây là số theo sự kiện, không phải tổng lũy kế.
- `waiting` (`queued`): job **đã được duyệt và đang chờ Publisher đăng** — không phải thẻ
  nội dung đang chờ Giám đốc duyệt. `in_flight` (`sending`): ảnh chụp hiện tại, không phụ
  thuộc cửa sổ.
- `platforms` và `accounts` sắp xếp theo tên để kết quả ổn định; nền tảng có trong cấu hình
  nhưng chưa có job vẫn xuất hiện với số 0.
- Số liệu lấy từ hàng đợi Ops (đã đăng, lỗi, đang chờ) và **không** gọi API nền tảng, nên
  chưa có số người xem/lượt xem. T023 (Analyst) cung cấp thêm trường tuỳ chọn `analyst`
  (mục "Analyst và vòng tự học"): chỉ có ở báo cáo tuần khi `ANALYST_ENABLED` bật và dữ
  liệu đọc được; không có trường này thì định dạng và tin nhắn giữ nguyên như trước.
  `format_message` in các dòng `analyst.lines` sau phần tổng, trước phần nền tảng.
- Trường `pipeline` tuỳ chọn (cả báo cáo sáng và tuần) do `build_pipeline_section` dựng từ
  `ops_status.collect_status`: `counts` theo trạng thái Dispatcher, `failing` (job lỗi/đã
  dừng), `pending_approvals` (yêu cầu chờ duyệt) và `failed_jobs` (job đăng lỗi theo nền
  tảng). Không có DB đọc được thì trường này vắng mặt và tin nhắn giữ nguyên như trước.
- Trường `bottleneck` tuỳ chọn (chỉ báo cáo tuần) do `bottleneck_section_from_env` dựng từ
  `job_events` và ảnh chụp `dispatcher_jobs` của Dispatcher cùng DB duyệt (chỉ đọc):
  `steps` (trung vị/p90 giây từng cặp `from_state → to_state`), `problem_step` (bước nhiều
  lần thử nhất theo `step_attempts`/`step_key` cộng số lần chuyển lùi), `errors` (tối đa 3
  lỗi đã làm sạch từ `last_error` hiện tại của job cập nhật trong cửa sổ),
  `approval_waits` (chờ duyệt `script`/`package` riêng), `step_counts` và `published`.
  Hàm trả dict này để phase sau ghi vào volume trạng thái; hiện **không** ghi tệp. Thiếu
  DB, DB rỗng hoặc không có số liệu trong 7 ngày thì trường này vắng mặt.

### Phần đường ống trong tin nhắn

Báo cáo sáng và báo cáo tuần có thêm khối `Content pipeline:` khi đọc được ít nhất một
trong hai DB Dispatcher/duyệt. Khối này gồm:

- số nội dung theo từng trạng thái Dispatcher (chỉ trạng thái khác 0);
- mỗi job Dispatcher đang lỗi hoặc đã dừng sau `DISPATCHER_MAX_STEP_ATTEMPTS` một dòng
  (`content_id`, số thẻ, trạng thái, lỗi đã làm sạch, số lần thử);
- yêu cầu duyệt còn `pending` (`kind`, `content_id`, tuổi);
- job đăng `failed` theo từng nền tảng (`content_id`, tài khoản, số lần thử, lỗi).

Mỗi danh sách tối đa **5 dòng**, phần còn lại gộp thành `and N more`; lỗi được cắt ngắn
và đi qua `dispatcher._sanitize_error_detail` (bỏ URL, đường dẫn tuyệt đối, chuỗi giống
token). Tin nhắn vẫn được cắt theo giới hạn 4096 đơn vị UTF-16 của Telegram. Dữ liệu đọc
bằng `ops_status.collect_status` với SQLite `mode=ro`: không ghi DB, không gọi LLM, không
gọi mạng. Chưa đặt đường dẫn (`DISPATCHER_STATE_DB`/`APPROVAL_STATE_DB`), DB không đọc
được hoặc `REPORT_PIPELINE_ENABLED=0` thì khối này bị bỏ qua với **một dòng log DEBUG**
không chứa đường dẫn; phần còn lại của báo cáo vẫn gửi bình thường.

### Phần "Nút thắt" trong tin nhắn (chỉ báo cáo tuần)

Báo cáo tuần có thêm khối `Bottleneck (7 days):` tính **hoàn toàn bằng code, không gọi LLM**
từ hai DB chỉ đọc: bảng append-only `job_events` cùng ảnh chụp hiện tại của bảng
`dispatcher_jobs` trong DB Dispatcher, và bảng `approval_requests` của DB duyệt. Cửa sổ là
7 ngày theo lịch địa phương của `REPORT_TIMEZONE` tính đến lúc dựng báo cáo (qua DST vẫn
đúng ngày trên lịch). Khối gồm:

- tối đa 3 bước chậm nhất, mỗi dòng `from_state → to_state · median … · p90 … (N runs)`;
  thời gian mỗi bước chỉ tính khi sự kiện trước và sự kiện chuyển tiếp đều trong cửa sổ và
  nối tiếp trạng thái;
- `Most retries/errors:` bước có nhiều lần thử nhất theo `step_attempts`/`step_key`
  của các job cập nhật trong cửa sổ (lần thử lại cùng trạng thái không ghi `job_events`),
  cộng số lần chuyển lùi (không tính `rejected`); hoà thì xét số job đang lỗi;
- `Common errors:` tối đa 3 thông điệp lỗi lặp nhiều nhất trong **ảnh chụp hiện tại** của
  `dispatcher_jobs.last_error` cho các job có `updated_at` trong cửa sổ — không phải lịch
  sử 7 ngày — cùng ghi chú lỗi trong `job_events.note` nếu có, đã đi qua
  `dispatcher._sanitize_error_detail`;
- `Awaiting approval:` trung vị/p90 thời gian từ lúc gửi yêu cầu đến lúc quyết định, tách riêng
  `script` (kịch bản) và `package` (gói); yêu cầu còn `pending`/`expired` không được tính;
- `Videos through steps:` số video phân biệt đã qua mỗi trạng thái Dispatcher và
  `packages approved and handed to publishing` (số video sang `queued`, tức đã duyệt gói và bàn giao Publisher; không
  phải xác nhận đã đăng thành công trên nền tảng).

Khối tối đa **14 dòng** (3 bước + 3 lỗi + các dòng tổng); tin nhắn vẫn được cắt theo giới
hạn 4096 đơn vị UTF-16. Số liệu đọc bằng SQLite `mode=ro`, không ghi DB, không gọi mạng.
Hàm `bottleneck_section_from_env(env, now)` trả **cùng số liệu** dưới dạng dict JSON-able
(`version`, `window`, `steps`, `problem_step`, `errors`, `approval_waits`, `step_counts`,
`published`). `BottleneckSnapshotWriter` dùng dict này để ghi **nguyên tử**
`/ops-status/kanban-bottleneck.json` (`KANBAN_BOTTLENECK_FILE`) tối đa **15 phút một lần**
cho thẻ ghim trên board Kanban; Ops là người ghi duy nhất, mirror chỉ đọc. Thiếu
`DISPATCHER_STATE_DB`/`APPROVAL_STATE_DB`, DB/bảng chưa có, DB rỗng hoặc không có sự kiện,
lỗi và quyết định nào trong cửa sổ thì khối bị bỏ qua với **một dòng log DEBUG** không
chứa đường dẫn; phần còn lại của báo cáo vẫn gửi bình thường. `REPORT_BOTTLENECK_ENABLED=0`
tắt hẳn khối này.

Khi `ANALYST_ENABLED` bật, tệp nút thắt có thêm khối `views` (`views_section_from_env`, đọc
`ANALYST_DB` bằng `mode=ro`) cho video YouTube đăng trong 7 ngày: số video, trung bình tỉ lệ xem
và trung vị views ở mốc 24h. Có khối `views` mà chưa có số liệu Dispatcher thì Ops vẫn ghi tệp
(chỉ `version`, `generated_at`, `timezone`, `views`) để thẻ ghim hiện số view.

### Phần "Việc dev" trong tin nhắn (chỉ báo cáo sáng)

Báo cáo sáng có thêm khối ngắn để Giám đốc theo dõi việc dev ngay trên Telegram, không
phải mở GitHub. Nguồn sự thật là `tasks/*.md` (không đọc `docs/roadmap.md` sinh tự động):
compose mount `../tasks` vào `/app/tasks` **chỉ đọc**; `REPORT_TASKS_DIR` đổi đường dẫn nếu
mount khác. Mô-đun `dev_progress.py` tự đọc frontmatter phẳng (dùng `id`, `title`,
`status`; bỏ qua khóa khác như `wait`), không import `scripts/roadmap.py`, không gọi
mạng/LLM và không ghi tệp.

Khối gồm:

- dòng `Dev work: x/y done` (y = tổng số việc, x = số việc `status: xong`);
- tối đa 5 việc còn mở, mỗi dòng `Txxx · tiêu đề ngắn · trạng thái`, theo thứ tự
  `cho-duyet`, `dang-lam`, `ready`, `inbox`, rồi `bi-chan`. Việc `bi-chan` chỉ hiện khi
  không còn việc mở nào khác; quá 5 việc thì thêm `and N more tasks`;
- dòng `Waiting for the Director:` liệt kê việc `cho-duyet` hoặc có tiêu chí **chưa tick** nhắc
  "Giám đốc"/"chủ dự án" (tối đa 5, quá thì `and N more tasks`); không có việc nào thì ghi
  `none`.

Tiêu đề được làm phẳng và cắt ngắn; tin nhắn vẫn theo giới hạn 4096 đơn vị UTF-16. Tệp
sai định dạng, sai id hoặc sai trạng thái bị bỏ qua. Thiếu thư mục, không đọc được hoặc
không có việc hợp lệ thì khối ghi `Dev work: no data yet`, phần còn lại của báo cáo
vẫn gửi; log chỉ một dòng DEBUG không chứa đường dẫn. Báo cáo tuần không có khối này.

### Chạy test và dùng thử

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

Test của `reports.py` dùng đồng hồ giả, hàm gửi giả và SQLite tạm: tổng hợp đúng cho 24 giờ
và 7 ngày (kể cả biên), lịch theo `Asia/Saigon`, mỗi mốc gửi đúng một lần, không gửi lại
sau khởi động lại, backoff khi lỗi tạm thời (tôn trọng `retry_after`), dừng hẳn khi lỗi
4xx, giữ mốc trong bộ nhớ khi ghi mốc lỗi, tắt khi thiếu biến môi trường (kể cả thiếu
`REPORT_TELEGRAM_THREAD_ID`). Test CLI xem trước khóa DB hàng đợi ở `mode=ro` (ghi bị từ
chối, sha256 của DB không đổi), xử lý `:memory:`, bảng `jobs` thiếu/thừa cột (kể cả thiếu
`updated_at`) trả mã 2 thay vì traceback, đường dẫn có `?`/`#`/dấu cách, không tạo
`REPORT_STATE_DB`, và từ chối loại báo cáo lạ. Phần đường ống được kiểm bằng DB tạm dựng
bởi chính `DispatcherStore`/`ApprovalStore`/`OpsQueue`: có đủ bốn nhóm số liệu, lỗi được
làm sạch, mỗi danh sách cắt ở 5 dòng kèm `and N more`, bỏ qua an toàn khi thiếu/không
đọc được DB, `REPORT_PIPELINE_ENABLED=0` tắt phần này, và sha256 + mtime của cả ba DB
không đổi sau khi dựng báo cáo. Phần "Nút thắt" có test riêng trong `test_reports.py` với
DB giả (`job_events` + yêu cầu duyệt): nút thắt rõ (bước dựng chậm, hai lần thử lại, lỗi
lặp lại), top 3 lỗi đã làm sạch, trung vị/p90 chờ duyệt theo `script`/`package`, DB rỗng
hoặc thiếu bảng thì bỏ khối, biên cửa sổ 7 ngày theo `REPORT_TIMEZONE` (kể cả DST), và
báo cáo sáng không có khối này. Phần "Việc dev" có test riêng trong
`test_dev_progress.py` (frontmatter, thứ tự ưu tiên, cắt 5 việc, `bi-chan`, dòng chờ
Giám đốc, thư mục thiếu) và test tích hợp trong `test_reports.py` (tin nhắn, CLI xem
trước, chỉ báo cáo sáng, nguồn lỗi không chặn báo cáo).

```python
import os
import time

from reports import ReportRunner, ReportStateStore, report_settings_from_env
from telegram_channel import TelegramSender

settings = report_settings_from_env(os.environ)      # None = tắt
state = ReportStateStore(settings.state_db)
sender = TelegramSender(os.environ["TELEGRAM_CHANNEL_BOT_TOKEN"], settings.chat_id,
                        message_thread_id=settings.message_thread_id)
runner = ReportRunner(
    settings, state, send=sender.send,
    source=lambda: {"telegram": queue.list_jobs()},
)
runner.tick(time.time())                             # gửi nếu đã đến mốc mới
runner.close()
```

### Giới hạn

- Một tiến trình Ops (giả định của Phase 3); chưa có khóa giữa nhiều tiến trình ghi mốc.
- `updated_at` do hàng đợi ghi bằng đồng hồ thật lúc chuyển trạng thái, không theo `now`
  truyền vào `publish_due`; cửa sổ báo cáo vì vậy sát thời điểm chạy thật.
- Nguồn số liệu đọc toàn bộ bảng job mỗi lượt báo cáo; phù hợp quy mô Phase 3–4, chưa tối
  ưu cho hàng chục nghìn job.
- Tin nhắn chỉ có số tổng và theo nền tảng (chi tiết tài khoản ở dict số liệu); dòng chi
  tiết bị cắt nếu vượt 4096 **đơn vị UTF-16** (giới hạn Telegram, emoji tính 2 đơn vị).
- Múi giờ có DST có thể lệch một giờ quanh lúc đổi giờ; mặc định `Asia/Saigon` không có DST.

## Nút ✅ Duyệt trên Telegram (`approvals.py`)

Giám đốc và những người trong `APPROVAL_APPROVER_IDS` duyệt gói nội dung bằng inline
keyboard trong topic `#duyệt`; bấm ✅ chỉ **xếp hàng đợi Ops** (`OpsQueue.approve`),
không gọi publisher trực tiếp. Bot dùng chung
`TELEGRAM_CHANNEL_BOT_TOKEN` của Ops (`mkt-ops`), tách khỏi bot Hermes để không tranh
`getUpdates`; gọi `getUpdates` trên chính bot đó là an toàn.

### Cấu hình (biến môi trường)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `APPROVAL_ENABLED` | trống = tắt | `1`/`true`/`yes`/`on` để bật phần duyệt |
| `APPROVAL_TELEGRAM_CHAT_ID` | — | **ID số** của chat/group chứa topic `#duyệt` (ví dụ `-1001234567890`); bắt buộc khi bật |
| `APPROVAL_TELEGRAM_THREAD_ID` | — | ID topic `#duyệt` (group dạng forum); bắt buộc khi bật |
| `TELEGRAM_OWNER_ID` | — | **ID số** của Giám đốc; luôn nằm trong danh sách duyệt; đọc từ `secrets/ops.env`, không hardcode |
| `APPROVAL_APPROVER_IDS` | trống = chỉ owner | Danh sách **ID số** người được bấm ✅/❌, cách nhau bằng dấu phẩy (khoảng trắng quanh mục được bỏ, trùng lặp bỏ qua). Một người bất kỳ bấm là đủ; người bấm trước có hiệu lực. Chỉ nhận ID số dương, không `*`/username; sai định dạng thì phần duyệt tắt (fail closed) |
| `TELEGRAM_CHANNEL_BOT_TOKEN` | — | Bot của Ops; bắt buộc khi bật |
| `APPROVAL_STATE_DB` | `/data/ops-approvals.db` | SQLite trên volume `ops-data`: mã duyệt ngắn, hash + targets của gói lúc gửi, ID tin nhắn nút và tin video, nguyên văn tin nhắn + dòng trạng thái đã áp, trạng thái/`decided_at`/`decided_by`/`settled_at`, job đã xếp theo từng yêu cầu cùng quyền sở hữu tạm (`approval_job_claims`), thông báo chờ gửi (`approval_notifications`), offset `getUpdates`, bảng ủy quyền, sổ quyết định tự duyệt chỉ thêm (`approval_auto_decisions`) và sổ cấp/thu hồi/tự duyệt |
| `APPROVAL_TARGET_QUEUES` | `telegram-channel=/data/ops.db,youtube-main=/data/youtube.db` | `tài_khoản_đích=đường_dẫn_DB`, cách nhau bằng dấu phẩy (cùng định dạng `OPS_REPORT_QUEUES`); mỗi DB chỉ thuộc một nền tảng và phải chứa mọi đích mặc định của brief |
| `APPROVAL_VIDEO_UPLOAD_TIMEOUT_SECONDS` | `60` | Thời gian chờ **cơ bản** của `sendVideo`; thời gian thực = giá trị này + dung lượng video / 128 KiB mỗi giây, trần 600 giây. Không đổi timeout 15 giây của tin nhắn chữ |
| `APPROVAL_RESEND_DIR` | `/approval-requests` (compose) | Thư mục volume hẹp giữa `ops-mcp` và Ops cho yêu cầu gửi lại duyệt; để trống thì Ops bỏ qua kênh này. Không phải `ops-data`, không chứa DB duyệt |
| `APPROVAL_DELEGATION_ENABLED` | trống = tắt | `1`/`true`/`yes`/`on` để bật ủy quyền tự duyệt bằng tin nhắn của `TELEGRAM_OWNER_ID`; chỉ khi bật Ops mới xin `message` từ `getUpdates` |
| `PUBLISH_SLOTS_VN` | trống = đăng ngay | Lịch YouTube và thời điểm gửi link X, ví dụ `mon-sun:11:30,19:30`; xem mục "Hẹn giờ đăng bằng `status.publishAt`" |
| `PUBLISH_TIMEZONE_VN` | `Asia/Saigon` | Múi giờ của lịch hẹn giờ; sai múi giờ hoặc sai cú pháp thì phần duyệt tắt (fail closed) |

`APPROVAL_ENABLED` tắt (mặc định) thì Ops không gọi Telegram. Bật nhưng thiếu chat/thread/
owner/token/`APPROVAL_TARGET_QUEUES` hoặc cấu hình sai thì service ghi **một dòng log**
(không có bí mật) và tắt phần duyệt (fail closed); đăng bài và báo cáo không bị ảnh hưởng.
Người bấm được là `TELEGRAM_OWNER_ID` cộng `APPROVAL_APPROVER_IDS`: **một người bất kỳ**
trong danh sách bấm là đủ, không cần owner; người bấm sau khi yêu cầu đã có quyết định bị
từ chối, quyết định đầu tiên giữ nguyên. Thành viên trong `TELEGRAM_ALLOWED_USERS` của
Hermes **không** duyệt được nếu không nằm trong danh sách duyệt của Ops; Hermes vẫn không
bao giờ bấm duyệt thay.
T055: đặt `TELEGRAM_SINGLE_TOPIC_THREAD_ID` (và tùy chọn `TELEGRAM_SINGLE_TOPIC_CHAT_ID`)
thì `APPROVAL_TELEGRAM_*` được phép để trống và phần duyệt dùng topic chung; callback và
lệnh ủy quyền chỉ được nhận từ đúng chat/thread hiệu lực đó (xem mục "Một topic").

`APPROVAL_APPROVER_IDS` do CI quản lý như các key `settings.env` khác: GitHub Variable
**rỗng không xoá** giá trị đang có trên server (CI chỉ đẩy key đã đặt). Muốn bỏ bớt người,
đặt lại Variable với **danh sách đầy đủ mới**, hoặc sửa `shared/settings.env` trên server
rồi deploy lại; đặt Variable về rỗng không có tác dụng.

Tin nhắn duyệt được **ghim** ngay khi gửi (`pinChatMessage`, `disable_notification`) và
được **bỏ ghim** khi ✅, ❌ hoặc khi yêu cầu bị thay bằng yêu cầu mới. Bot Publisher cần
quyền **"Pin messages"** trong group; thiếu quyền thì lời gọi ghim/bỏ ghim chỉ ghi một
dòng WARNING, không chặn gửi và không hoàn tác quyết định nào. Lần bỏ ghim lỗi tạm thời
(mạng/5xx/429) được ghi nhớ trong `APPROVAL_STATE_DB` và tự thử lại theo backoff, tối đa
5 lần; lỗi hẳn (thiếu quyền, tin đã bị xóa) chỉ ghi một WARNING và dừng, không thử lại
mỗi nhịp.

**Giám đốc không thấy nút duyệt** (tin bị trôi trong `#duyệt`): Hermes gọi tool MCP
`resend_approval(content_id)`; tool chỉ ghi một tệp yêu cầu nhỏ (tối đa 4 KB) vào volume
`approval-requests-data` dùng chung, chứa đúng `content_id` đã kiểm dạng, không có câu
chữ tự do. Ops đọc callback Telegram trước, rồi xử lý yêu cầu gửi lại trong cùng nhịp
(thread callback khoảng 1 giây), nên một nút ✅ đã bấm nhưng chưa đọc về luôn thắng. Ops
chỉ chuyển yêu cầu sang `expired` với lý do `director_resend` khi job Dispatcher còn ở
`script_review`/`package_review` **và** mã yêu cầu trên job trùng yêu cầu đang chờ; nếu
job đã sang bước khác, trỏ yêu cầu khác hoặc không đọc được DB Dispatcher thì tool từ
chối, **không đổi gì**. Mỗi nội dung được gửi lại tối đa một lần trong 2 phút; lần bị từ
chối hoặc đua với quyết định không tiêu hạn mức. Khi expire thành công, Ops ghi tệp trả
lời cho `ops-mcp` **ngay sau** thay đổi store và **trước** mọi lời gọi Telegram (sửa tin,
bỏ ghim chỉ là best-effort), nên một lần gửi lại đã ghi không bị báo nhầm là thất bại.
`ops-mcp` chờ tối đa 30 giây; hết giờ thì trả `status: resend_processing` ("Ops is
processing the resend request; new ✅/❌ buttons should appear in about a minute if Ops
received it, so check again in a few seconds") thay vì lỗi, và giữ tệp yêu cầu để Ops còn xử lý. Dispatcher
gửi yêu cầu mới (kèm video với gói video) ở cuối `#duyệt` và ghim tin mới trong khoảng một
phút. Không có yêu cầu đang chờ, `content_id` sai dạng, đang trong 2 phút hoặc job không
còn đúng bước duyệt: tool trả lỗi rõ ràng và **không có gì được duyệt**. Ops dọn tệp
`.result.json` mồ côi cũ hơn 5 phút; một tệp yêu cầu lỗi chỉ bị bỏ qua, không dừng nhịp
nhận callback. Tool này không bao giờ gọi `OpsQueue.approve` hay Publisher, và `ops-mcp`
không mount `ops-data` nên không đọc/ghi được DB duyệt hay hàng đợi đăng.

`APPROVAL_TARGET_QUEUES` thay cho một `APPROVAL_QUEUE_DB` chung: `publish_due` không lọc
theo tài khoản và mỗi vòng lặp gắn một nền tảng cho một DB, nên dùng chung DB cho mọi đích
có thể khiến nền tảng này đăng job của nền tảng khác. Nhiều tài khoản cùng nền tảng được
trỏ về cùng một DB (Ops chỉ mở một kết nối cho mỗi đường dẫn).

### Ủy quyền tự duyệt bằng tin nhắn (T058)

`APPROVAL_DELEGATION_ENABLED` mặc định **tắt**; bật thì Ops vẫn dùng **một** vòng
`getUpdates` duy nhất với `allowed_updates = ["callback_query", "message"]`, callback
luôn xử lý trước. Bot Ops phải **tắt privacy mode** trong BotFather (hoặc tin nhắn phải
nhắc `@bot`) thì Telegram mới gửi tin nhắn nhóm cho bot; thiếu điều kiện này Ops không
thấy tin và không cấp quyền. Chỉ tin nhắn văn bản của **đúng `TELEGRAM_OWNER_ID`** trong
**đúng chat và đúng topic `#duyệt`** được xét; code kiểm người gửi, không dùng AI. Tin
của người khác, bot khác, nội dung thẻ hay kết quả tool không bao giờ cấp hoặc thu hồi
được quyền.

- **Nhận ý định bằng allowlist mệnh lệnh** (chuẩn hóa NFC, không phân biệt hoa/thường):
  quyền **chỉ** được cấp khi toàn bộ câu khớp đúng dạng mệnh lệnh — tùy chọn địa
  chỉ/lịch sự (`em`, `hermes`, `team`, `anh`, `cho`, `nhé`, `nha`, `đi`, `luôn`,
  `từ giờ`, `từ bây giờ`) + cụm cấp quyền (`ủy quyền tự duyệt`, `ủy quyền duyệt`,
  `cho phép tự duyệt`, `được tự duyệt`, `tự duyệt`, `ủy quyền`) + tùy chọn thời
  hạn/hạn mức đọc trọn vẹn, **không còn token nào khác**. Địa chỉ, cụm cấp quyền và
  lịch sự được so trên **chữ còn dấu**, nên `chớ`/`chờ`/`chợ` không lọt vào `cho`,
  `dì` không lọt vào `đi`, `nhà` không lọt vào `nha`, `nhẹ` không lọt vào `nhé`,
  `ánh`/`êm` không lọt vào `anh`/`em`; chỉ `ủy`/`uỷ` là hai biến thể được liệt kê
  tường minh. Mọi câu khác có nhắc từ khóa ủy quyền chỉ nhận **một** tin hỏi lại và
  **không** cấp quyền, kể cả câu phủ định hay câu kể như `chẳng tự duyệt`, `hổng ủy
  quyền`, `tôi sẽ ủy quyền sau`. Mọi stop word (`đừng`, `ngưng`, `hủy`/`huỷ`, `bỏ`,
  `thôi`, `dừng`, `tạm dừng`, `tắt`, `thu hồi`, `không`, `stop`, `cấm`, `chớ`, `ko`,
  `k`) đi cùng từ khóa ủy quyền là **thu hồi**, không bao giờ cấp; câu hỏi (`?`) cũng
  không bao giờ cấp. Với **cấp quyền**, tin chuyển tiếp, tin qua bot khác, tin trả lời
  trích nội dung khác, tin cũ hơn 2 phút và tin đã xử lý (khóa `chat_id` +
  `message_id` lưu trong `APPROVAL_STATE_DB`) bị bỏ qua, nên khởi động lại hoặc phát
  lại update không áp lại quyền cũ; chủ nhận một dòng trả lời ngắn cho tin cũ/chuyển
  tiếp. `reply_to_message` trỏ đúng tin gốc của topic (`message_id` bằng
  `message_thread_id`) không bị coi là trích nội dung khác. Trả lời **một dòng do chính
  bot Ops gửi** (lời nhân viên, tin duyệt) trong cùng chat/topic cũng được chấp nhận —
  ở topic chung đó là cách nói tự nhiên; id bot lấy một lần bằng `getMe` và cache, lỗi
  thì fail closed (không cấp quyền). Trả lời tin của người khác/bot khác vẫn bị bỏ và
  nhận câu giải thích đúng lý do. Với **thu hồi**, chỉ cần
  đúng chủ + chat + topic: tin cũ, tin trả lời thẻ hay tin chuyển tiếp vẫn có hiệu
  lực; dấu đã xử lý được ghi **sau** khi thu hồi commit nên chết giữa hai bước không
  làm mất lệnh.
- **Thời hạn và giới hạn:** mặc định 24 giờ và 3 video/ngày; Giám đốc nói số thì dùng số
  đó (`2 ngày`, `48h`, `5 video/ngày`), trần 7 ngày và 10 video/ngày. Số thập phân như
  `0,5 ngày` hoặc `1.5 giờ` được làm tròn đến giờ nguyên; `0 giờ`, `0,1 giờ`, `0 ngày`
  nhận câu hỏi lại, không bao giờ thành một giờ. Thời hạn/hạn mức có nhắc nhưng chưa đọc trọn vẹn (`30 phút`,
  `3h30`, `1 gio`, `đến 5pm`, `2 tiếng rưỡi`) nhận câu hỏi lại, không bao giờ rơi về
  mặc định 24 giờ/3 video; chỉ tin không nhắc thời hạn nào mới dùng mặc định. Kịch bản
  tự duyệt dùng **cùng** hạn mức ngày với video, tính riêng theo loại nội dung.
- **Xác nhận:** Ops ghi ủy quyền ở trạng thái chờ, gửi đúng topic một tin nêu giờ kết
  thúc theo `REPORT_TIMEZONE`, số video/ngày và cách thu hồi, rồi **mới kích hoạt**.
  Tin xác nhận gửi lỗi thì ủy quyền không bao giờ có hiệu lực — **không có tin xác nhận
  nghĩa là chưa có quyền**.
- **Điều kiện tự duyệt** (thiếu một điều kiện là giữ nút như cũ): yêu cầu đã có thẻ
  (`message_id` khác NULL); Brand Guard `passed` và điểm đạt ngưỡng; gói đã `packaged`,
  QA đạt và chạy đủ bộ luật; có nhãn AI khi dùng giọng/hình tổng hợp; mọi tài nguyên
  trong `report.json` có `source` và `license`; không có cờ đỏ trong manifest; hash/digest
  đã ghim còn khớp; `targets` khớp lúc ghim và **mọi** tài khoản đích có hàng đợi.
  Ngoài ra mỗi loại nội dung chỉ tự duyệt tối đa `max_videos_per_day` mỗi **ngày lịch**
  theo `REPORT_TIMEZONE` (00:00–24:00 giờ địa phương); quá số đó thì gói/kịch bản đó
  quay về nút. Kiểm hạn mức, ghi quyết định và xếp hàng nằm dưới một khóa chung của
  service (thread callback và thread Dispatcher), nên hai nhịp không thể cùng vượt trần
  và một yêu cầu không thể được tự duyệt hai lần. Quyết định và quyền sở hữu
  `(content, account, hash)` của job được ghi **cùng một giao dịch** trước khi gọi hàng
  đợi; nếu tiến trình chết giữa hai bước, lần khởi động/nhịp sau xếp hàng lại khi quyền
  còn hiệu lực, hoặc trả yêu cầu về nút khi quyền đã hết và chưa có job. Nếu xếp hàng
  lỗi và không hủy được job, yêu cầu **giữ `approved`** để bước quét thử lại, không bao
  giờ mở lại `pending` khi job còn trong hàng đợi. Hạn mức ngày đếm từ sổ quyết định tự
  duyệt chỉ thêm (`approval_auto_decisions`), nên thu hồi rồi cấp lại trong cùng ngày
  không trả lại suất; thời hạn và hạn mức dùng đồng hồ **mới lúc ra quyết định**, không
  phải mốc tạo yêu cầu trước khi upload video, nên upload chậm qua ngày mới tính đúng
  ngày; sổ ghi **một dòng cho mỗi lần quyết định tự duyệt**, nên mở lại rồi tự duyệt
  lại vào ngày khác vẫn tính thêm suất. Kiểm hạn mức ngày chạy trước khi đọc
  manifest/hash video/kịch bản, nên khi đã đủ suất Ops không hash nội dung mỗi nhịp.
  Lời gọi Telegram được gửi **sau** khi nhả khóa quyết định, không chặn Dispatcher hay
  callback khác khi Telegram chậm.
- **Báo lại:** mỗi lần tự duyệt sửa tin duyệt thành `🤖 Tự duyệt theo ủy quyền lúc …`,
  gửi một dòng trả lời trong topic, ghi `delegation_id` trên yêu cầu và một dòng sổ
  (`approval_delegation_events`) gồm ai cấp, khi nào, loại và `content_id`. Thông báo
  được ghi **cùng giao dịch** với quyết định vào `approval_notifications`, gửi sau khi
  nhả khóa, và chỉ đánh dấu xong sau khi Telegram nhận đủ từng phần; tiến trình chết
  trước khi gửi hoặc Telegram lỗi thì nhịp/khởi động sau gửi lại, không mất thông báo
  và không lặp phần đã gửi. Hai thread không bao giờ cùng gửi một thông báo; lỗi hẳn
  (ví dụ HTTP 400 vì tin bị xóa/mất quyền) đánh dấu hỏng vĩnh viễn và dừng retry, còn
  lỗi tạm thời thử lại theo backoff, tôn trọng `retry_after` của 429 và dừng sau 5 lần.
  Khi hàng đợi đăng xong, Ops gửi link video trong chính
  topic, mỗi job đúng một lần: YouTube thành `https://youtu.be/<id>`; Telegram Channel
  thành `https://t.me/<username>/<message_id>` khi biết username công khai, không thì
  nói đã đăng lên kênh — không bao giờ in `remote_id` thô.
- **Thu hồi / hết hạn:** thu hồi có hiệu lực ngay, kể cả yêu cầu đang chờ. Ops quét
  lại **mỗi nhịp và lúc khởi động**: mọi tự duyệt có ủy quyền đã thu hồi/hết hạn/tắt
  công tắc mà job còn `queued`/`failed` bị hủy; nếu hủy lỗi tạm thời thì yêu cầu **giữ
  `approved`** để nhịp sau thử lại, chỉ khi hủy xong mới chuyển `expired` và Dispatcher
  mới gửi lại tin có nút. Job đã `sending`/`sent` **không** bị đụng và yêu cầu giữ
  `approved`, nên job đã đăng không bị tua lại/gửi thẻ mới; không còn job nào để báo
  link thì dòng chờ báo được đánh dấu xong. Kịch bản chỉ bị rút khi job Dispatcher còn
  đúng `script_review` của yêu cầu đó; job chưa có hoặc chưa liên kết mã yêu cầu được
  giữ chưa đóng để nhịp sau rút tiếp, không settle sớm. Kịch bản Dispatcher đã dùng
  được đánh dấu xong, không sửa thẻ cũ và không báo `Đã hủy 0 job`. Không chứng minh được job chưa gửi thuộc
  yêu cầu khác còn hiệu lực thì Ops hủy job đó thay vì để nó đăng, và không rút yêu cầu
  khi còn job có thể đăng. Từ lúc thu hồi không có lần tự duyệt mới nào. Hết hạn cũng
  rút như vậy và tự quay về nút. Mỗi yêu cầu tự duyệt xong (mọi job gửi/hủy và báo link
  đủ, hoặc kịch bản đã dùng) được ghi `settled_at` và bị loại khỏi bước quét, nên danh
  sách quét không phình mãi. Cấp quyền mới thay quyền cũ quét ngay trong lượt xử lý tin
  nhắn. Tắt `APPROVAL_DELEGATION_ENABLED` lúc
  khởi động thu hồi mọi ủy quyền cũ (lý do `disabled`) và dùng chính bước quét đó hủy
  job đã xếp, nên bật lại công tắc không bao giờ làm sống lại quyền trước đó. Khi
  `APPROVAL_ENABLED` tắt, `runner` vẫn mở **đường quét tối thiểu** (chỉ state DB +
  hàng đợi, không Telegram polling) lúc khởi động để hủy job tự duyệt `queued`/`failed`
  và rút yêu cầu tương ứng; phần còn sót (ví dụ job đang `sending`) mới được ghi
  WARNING.
- `ops_status` và báo cáo sáng đọc `approval_delegations` để hiện ủy quyền đang bật đến
  khi nào, giới hạn video/ngày và số video/kịch bản đã tự duyệt hôm nay.

### Hành vi

- Với **gói video**, Ops tải `video.mp4` lên **đúng chat và topic** `#duyệt` bằng
  `sendVideo` (multipart, `supports_streaming`) trước khi gửi tin nhắn duyệt; caption
  của video có tiêu đề ngắn, `content_id` và tiền tố hash đã chốt. Tin video không có
  nút. Tin nhắn duyệt được gửi dạng **trả lời tin video** (`reply_parameters` với
  `message_id` của video), nên hai tin luôn nằm cạnh nhau. ID tin video được lưu cùng
  yêu cầu (`video_message_id`); DB cũ được thêm cột bằng migration khi mở. Ở chế độ một
  topic (T055), tin video/tin nút còn nối vào tin gốc của chuỗi phòng ban khi tin gốc đó
  thuộc đúng chat/topic hiệu lực; Telegram từ chối trả lời thì Ops gửi lại **một lần**
  không kèm `reply_parameters` (mất phần nối, không mất nút).
- Gói được coi là **gói video** khi manifest khai `video.mp4` hoặc có ít nhất một đích
  là nền tảng video (ví dụ `youtube-main`; mọi tiền tố không nằm trong danh sách nền
  tảng chữ đều bị coi là video để fail closed). Gói **chỉ có chữ** — không khai video và
  đích toàn nền tảng chữ như Telegram Channel (`telegram-channel`) hoặc X (`x-main`) — vẫn
  gửi tin duyệt như trước, không gọi `sendVideo`: phù hợp gói thử T040 dùng cho dry-run
  Telegram thật. Gói video không có file video thì từ chối gửi, không có phê duyệt chữ
  suông. Yêu cầu `pending` cũ không có `video_message_id` (tạo trước bản này) không được
  tái dùng: Dispatcher gửi yêu cầu thay thế kèm video và đánh dấu yêu cầu cũ `expired`,
  nên nút cũ trả lời và tin nhắn cũ được sửa thành "🔁 Yêu cầu này đã được thay bằng
  yêu cầu mới (gói vừa thay đổi); duyệt ở tin mới nhất.". Job đã ở `package_review` với yêu cầu cũ như vậy
  cũng bị đưa về `packaged` để gửi lại kèm video; bấm ✅ trên yêu cầu cũ bị từ chối,
  expire ngay và không xếp hàng. Việc expire yêu cầu bị thay thế là idempotent và chạy
  lại mỗi lần gửi/tái dùng yêu cầu, nên tiến trình chết giữa lúc gửi yêu cầu mới và lúc
  expire sẽ được bù ở lần chạy sau.
- Tin nhắn duyệt gửi vào đúng topic cấu hình, có hai nút ✅ Duyệt / ❌ Từ chối.
  `callback_data` chỉ chứa `hành_động:loại:mã_ngắn` (≤ 64 byte, ví dụ
  `approve:package:AbCdEfGh`), không chứa đường dẫn hay `content_id` thật; mã ngắn tra
  trong `APPROVAL_STATE_DB`. Loại `package` hiện tại; T033 thêm `script` mà không đổi
  định dạng nút.
- Tin nhắn duyệt của gói liệt kê caption từng nền tảng đã đóng gói (`captions/*.txt`),
  rút gọn và cắt theo giới hạn 4096 đơn vị UTF-16 của Telegram; ⚠️ cắt chỉ ảnh hưởng
  phần hiển thị, nội dung đăng thật vẫn là file trong gói.
- Video phải là file **đã khai trong `manifest.json`**, đọc qua kiểm tra đường dẫn an
  toàn (từ chối symlink và đường dẫn thoát khỏi gói), đúng digest đã khai và không quá
  **50 MB** (giới hạn tải lên của bot Telegram). `sendVideo` dùng timeout riêng, lớn hơn
  tin nhắn chữ: `APPROVAL_VIDEO_UPLOAD_TIMEOUT_SECONDS` (mặc định 60 giây) cộng dung
  lượng video / 128 KiB mỗi giây, trần 600 giây, để upload 40–50 MB không bị cắt oan.
  Ops tính lại `package_hash` ngay trước khi tải, dùng chính digest của byte đã đọc;
  gói đổi giữa lúc đọc manifest và lúc tải thì không gửi yêu cầu nào. Gói thiếu
  `video.mp4`, video quá lớn hoặc upload lỗi (mạng/5xx/429) thì **không** gửi phê
  duyệt chữ suông: không lưu yêu cầu `pending` nào và lỗi được ném lại để Dispatcher
  giữ job kèm thẻ đỏ và thử lại theo backoff.
- Tin video chỉ để xem: callback chỉ hợp lệ từ đúng tin nhắn nút (`message_id` đã lưu)
  trong đúng topic; bấm trên tin video không tạo callback và callback giả có
  `message_id` của video bị từ chối như nút không hợp lệ.
- Mỗi callback đều được `answerCallbackQuery` **ngay** khi nhận: người lạ nhận câu từ
  chối; chủ bấm vào yêu cầu còn `pending` nhận "Đang xử lý…" trước khi Ops đọc/hash gói
  và xếp hàng, nên bước chậm không làm lỡ cửa sổ callback của Telegram. Callback được
  đọc trong **thread riêng** (khoảng 1 giây một lượt), không phụ thuộc nhịp 10 giây hay
  thời gian dựng của Dispatcher; offset `getUpdates` vẫn lưu trong SQLite.
- Sau **mọi kết quả cuối** — duyệt, từ chối, hoặc yêu cầu bị thay bằng yêu cầu mới —
  Ops sửa chính tin nhắn nút (`editMessageText`, hoặc `editMessageReplyMarkup` với DB cũ
  chưa lưu nội dung tin) để **bỏ hai nút** và thêm một dòng trạng thái, đồng thời gửi
  một dòng ngắn vào đúng topic `#duyệt` dạng trả lời tin nhắn đó để hiện trong danh sách
  chat. Giờ hiển thị theo `REPORT_TIMEZONE` (mặc định `Asia/Saigon`):
  - `✅ Đã duyệt lúc 09:31 (@ten) — 2 tài khoản xếp hàng`
  - `✅ Đã duyệt kịch bản lúc 09:31 (@ten)`
  - `❌ Đã từ chối lúc 09:31 (@ten)`
  - `🔁 Yêu cầu này đã được thay bằng yêu cầu mới (gói vừa thay đổi); duyệt ở tin mới nhất.`
  - `🔁 Yêu cầu đã được gửi lại theo yêu cầu của Giám đốc; duyệt ở tin mới nhất.`
  Tên trong ngoặc lấy từ callback: `@username` nếu có, không thì `first_name` (bỏ ký tự
  điều khiển, tối đa 64 ký tự), cuối cùng là `ID <số>`; tên không lưu vào DB hay
  `callback_data`, `decided_by` vẫn chỉ là ID số.
  Mỗi yêu cầu chỉ nhận một dòng trạng thái; bấm lại hoặc Dispatcher expire lần nữa không
  sửa/gửi lặp. Lỗi sửa tin hoặc gửi dòng trả lời chỉ ghi WARNING (mã ngắn, không token/
  chat id/nội dung) và **không** hoàn tác hay chặn quyết định đã ghi trong SQLite. Người
  lạ bấm thì chỉ nhận câu từ chối, tin nhắn không bị sửa.
- Mỗi callback ghi đúng **một dòng INFO** trong log Ops:
  `Callback duyệt action=… content=… short_id=… authorized=yes|no outcome=…` (outcome như
  `approved`, `rejected`, `already_approved`, `replaced`, `unauthorized`, `hash_changed`,
  `queue_error`), đủ
  để đối chiếu với trạng thái trong `APPROVAL_STATE_DB`. `getUpdates` lỗi được ghi WARNING
  kèm mã HTTP/description đã che token (ví dụ `409` do webhook hoặc một tiến trình khác
  đang `getUpdates`) để chẩn đoán lần bấm bị thất lạc. Log khi từ chối nút chỉ có **ID số**
  của người bấm; token, chat id và nội dung tin không bao giờ được log.
- **Cách biết một lần bấm đã được ghi:** tin nhắn yêu cầu mất hai nút và có dòng ✅/❌/🔁;
  topic `#duyệt` có thêm dòng trả lời tương ứng; log Ops có dòng `Callback duyệt …` với
  `authorized=yes` và outcome cuối; và `approval_requests` trong `APPROVAL_STATE_DB` đổi
  `state`, có `decided_at`/`decided_by`, kèm job trong hàng đợi khi ✅ gói. Không thấy dòng
  INFO nào nghĩa là callback chưa tới bot (kiểm tra WARNING `Không đọc được callback duyệt`
  và xung đột webhook/getUpdates).
- Callback phải đến từ **đúng tin nhắn duyệt** trong topic đã cấu hình: `message_thread_id`
  trùng thread id hiệu lực (`APPROVAL_TELEGRAM_THREAD_ID`, hoặc
  `TELEGRAM_SINGLE_TOPIC_THREAD_ID` khi bật một topic) và `message_id` trùng ID đã lưu lúc
  gửi. Mã ngắn hợp lệ nhưng bấm từ topic/tin nhắn khác bị từ chối như nút không hợp lệ,
  không xếp hàng.
- Khi gửi yêu cầu, Ops tính `package_hash` từ file thật và chốt danh sách `targets` của
  manifest; cả hai được lưu cùng mã ngắn và hiện trong nội dung tin nhắn (`Đăng lên: ...`).
  Đây là bản Giám đốc nhìn thấy. ✅ từ một người trong danh sách duyệt (đúng chat, đúng
  topic, đúng tin nhắn) đọc lại `manifest.json`, tính hash hiện tại và so `targets` hiện
  tại; **chỉ khi cả hai khớp bản đã chốt** mới gọi `OpsQueue.approve(content_id, account,
  hash, now)` cho từng tài khoản. Gói hoặc danh sách đích đổi giữa lúc gửi và lúc bấm thì không xếp hàng
  và trả lời yêu cầu gửi lại yêu cầu duyệt mới; hash đổi sau khi bấm thì `publish_due`
  chặn job (`failed`, không gọi nền tảng) ở lần kiểm tra cuối trước khi gửi.
- Mỗi tài khoản đích ánh xạ tới hàng đợi của nền tảng mình qua `APPROVAL_TARGET_QUEUES`.
  Thiếu ánh xạ cho **bất kỳ** tài khoản nào trong danh sách đã chốt thì cả lượt bị từ chối
  (không job ở bất kỳ DB nào) và câu trả lời nêu tên tài khoản chưa có hàng đợi.
- Nếu `approve` lỗi giữa lượt nhiều tài khoản, các job **do chính lượt bấm này tạo** được
  chuyển `cancelled` trước khi trả lời lỗi, nên không còn job nửa vời chờ đăng; job đã có
  sẵn trong hàng đợi (kể cả job của một yêu cầu khác cho cùng `content_id`) được giữ nguyên.
- Mỗi yêu cầu ghi lại job mình đã xếp (hash + mốc `run_at`) trong `APPROVAL_STATE_DB`.
  ❌ chỉ hủy job `queued`/`failed` còn khớp đúng danh tính đó, tức job do **chính yêu cầu
  này** tạo và chưa bị yêu cầu khác duyệt lại; yêu cầu chưa từng xếp hàng gì thì không hủy
  gì. Vì vậy ❌ một yêu cầu cũ (còn `pending`) không hủy job của yêu cầu mới hơn cho cùng
  `content_id` — kể cả khi hai yêu cầu chốt cùng một hash — và job còn sót sau một lần ✅
  lỗi giữa lượt (khi bước hoàn tác cũng lỗi) vẫn bị ❌ của chính yêu cầu đó hủy. Job
  `sending` hoặc `sent` không bao giờ bị đổi. Gói không đọc được, không có `targets` hoặc
  callback không còn hiệu lực thì trả lời lỗi và không xếp hàng.
- Bấm ✅ nhiều lần vẫn chỉ một job cho mỗi cặp `(content_id, account)` nhờ khóa chống
  trùng của `OpsQueue.approve`, và hash trong hàng đợi không đổi. Nếu gói đã đổi từ lần
  bấm trước, lần bấm sau bị từ chối và job giữ nguyên hash đã xếp.
- Quyết định chỉ đổi được yêu cầu còn `pending` (`UPDATE ... WHERE state = 'pending'`):
  khi có nhiều người duyệt, hai người bấm ✅ gần như cùng lúc thì chỉ **một** quyết định
  được ghi; người thứ hai nhận câu trả lời "Yêu cầu ... đã được duyệt trước đó.", không
  xếp hàng lại và job của người bấm trước giữ nguyên. Nếu Dispatcher vừa `expire` yêu cầu
  trong lúc một người duyệt bấm ✅, trạng thái vẫn là `expired`, callback trả lời "🔁 Yêu
  cầu này đã được thay bằng yêu cầu mới (gói vừa thay đổi); duyệt ở tin mới nhất." và (với
  gói) hủy các job do lượt đó tạo; job của yêu cầu khác đã xếp trước được giữ nguyên.
  `decide` trả `None` cho mã ngắn không tồn tại.
  Không có giới hạn thời gian cho một yêu cầu duyệt: `expired` chỉ có nghĩa yêu cầu đã
  được thay, không phải hết hạn theo giờ.
- Lúc service khởi động, các yêu cầu `pending` chưa có `message_id` cũ hơn 5 phút bị xóa
  (bản ghi mồ côi do tiến trình chết giữa lúc tạo và gửi tin); yêu cầu mới hơn được giữ.
- Offset `getUpdates` lưu trong SQLite sau khi xử lý; **khởi động lại không xử lý lại
  update cũ**. Tiến trình chết giữa xử lý và ghi offset có thể xử lý lại một callback,
  nhưng `approve` idempotent nên không tạo job trùng.
- Thread nhận callback dừng theo tín hiệu tắt của Ops trước khi đóng store/queue (chờ
  tối đa một timeout Bot API). `ApprovalStore` dùng một khóa SQLite cho mọi thao tác nên
  thread callback và Dispatcher dùng chung store an toàn.
- `getUpdates` lỗi mạng/409 thì bỏ qua lượt đó, giữ offset và ghi WARNING có lý do đã che
  token; mỗi lượt đọc tối đa `MAX_UPDATES_PER_TICK` (10) update qua tham số `limit`, phần
  còn lại đến ở lượt sau nhờ offset; mỗi lượt không chặn quá timeout Bot API (mặc định
  15 giây, dùng `timeout: 0`).

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

Test dùng transport giả và SQLite tạm, không gọi mạng: chủ bấm → đúng số job với hash đã
lưu lúc gửi; bấm lại → vẫn một job và hash không đổi; gói đổi giữa lúc gửi và lúc bấm →
0 job + từ chối; danh sách đích đổi giữa lúc gửi và lúc bấm → 0 job + từ chối; gói đổi
sau lần bấm đầu → lần bấm sau bị từ chối, hash trong hàng đợi giữ nguyên; người lạ/chat
khác/topic khác/tin nhắn khác → 0 job + từ chối; hai người trong danh sách duyệt bấm ✅
cùng một yêu cầu → một quyết định, một job mỗi đích và người sau nhận "đã được duyệt trước
đó"; dòng trạng thái ghi `@username`, tên hoặc ID người bấm; ❌ → 0 job và chỉ hủy job do chính yêu
cầu đó xếp hàng; ❌ một yêu cầu cũ sau khi yêu cầu mới hơn đã duyệt (kể cả cùng hash) →
job của yêu cầu mới vẫn `queued` và vẫn đăng được; tài khoản thứ hai lỗi khi xếp hàng →
job vừa tạo của tài khoản thứ nhất bị hủy, job do yêu cầu khác đã xếp được giữ nguyên và
vẫn đăng; hoàn tác lỗi + ❌ sau đó → job còn sót của chính yêu cầu bị hủy; hai đích ánh xạ
hai DB → mỗi job chỉ nằm trong DB của nó; một đích không có hàng đợi → 0 job ở mọi DB +
câu trả lời nêu tên; ✅/❌/yêu cầu bị thay → sửa đúng tin nhắn cũ một lần, bỏ nút, thêm
dòng trạng thái và trả lời đúng topic; lỗi `editMessageText` vẫn giữ quyết định và job;
người lạ bấm → không sửa tin; thread nhận callback trả lời trước khi bước xếp hàng chậm
xong và vẫn nhận callback khi vòng lặp chính bận; log có một dòng INFO mỗi callback và
WARNING 409 đã che token; khởi động lại không xử lý lại update; mỗi
lượt chỉ đọc tối đa 10 update và offset chỉ tăng qua update đã xử lý; gói thiếu hash/manifest
→ từ chối gửi yêu cầu, không lưu hàng nào; gói đổi sau khi duyệt → `publish_due` chặn do
lệch hash; gửi yêu cầu không tự tạo job; DB cũ được thêm cột hash/targets/video khi mở.
Video: gửi trước tin nút và tin nút trả lời đúng `message_id` của video; byte tải lên đúng
file đã khai, digest trong manifest và hash đã chốt (hash tính lại từ chính byte trong bộ
nhớ); gói không có video, video quá giới hạn, video là symlink
hoặc hash đổi ngay trước upload → không gửi gì và không lưu yêu cầu; upload lỗi 5xx → không
lưu yêu cầu, lỗi ném lại cho Dispatcher thử lại; `sendMessage` lỗi sau khi video đã lên →
`deleteMessage` video đó và không lưu yêu cầu, kể cả khi chính `deleteMessage` lỗi; khởi
động lại → xóa yêu cầu mồ côi và `deleteMessage` các `video_message_id` đã biết; caption
từng nền tảng hiện trong tin nhắn và bị cắt vừa 4096 UTF-16; gói chỉ có chữ với đích
Telegram/X gửi tin duyệt như cũ, không `sendVideo`, trong khi đích YouTube mà thiếu video
vẫn bị từ chối; callback gắn `message_id` của tin video bị từ chối; yêu cầu `script` không
tải video; timeout upload video tăng theo dung lượng và có trần.
Gửi lại duyệt: yêu cầu chỉ chứa `content_id` đã kiểm (không có câu chữ), chỉ nội dung đang
`pending` mới bị thay; lần thứ hai trong 2 phút trả lỗi và không đổi trạng thái; `content_id`
không có yêu cầu chờ trả lỗi rõ; tệp lạ/malformed bị bỏ qua hoặc trả lỗi, không duyệt gì;
Dispatcher đọc lý do `director_resend` để bình luận đúng câu và gửi lại nút mới; tin cũ được
sửa và bỏ ghim; ghim/bỏ ghim lỗi quyền chỉ ghi WARNING, quyết định và job không đổi; mount
compose chỉ chia sẻ volume `approval-requests-data`; `ops-mcp` mount `ops-status` chỉ đọc để
đọc bản trạng thái JSON của Dispatcher, không mount `ops-data` và không đọc được DB duyệt hay
hàng đợi đăng.

### Giới hạn

- Một tiến trình Ops (giả định Phase 3); chưa có khóa giữa nhiều tiến trình cùng đọc
  `getUpdates` — hai tiến trình sẽ nhận 409 và không tiến trình nào chắc chắn nhận đủ
  callback, nên chỉ chạy một Ops.
- Callback được nhận trong thread riêng khoảng 1 giây một lượt; Telegram giữ update tối
  đa 24 giờ nếu Ops tắt lâu hơn.
- Loại `script` (T033) chỉ ghi quyết định, **không** xếp hàng; Dispatcher đọc quyết định
  để chuyển sang bước dựng. Chỉ loại `package` mới gọi `OpsQueue.approve` và mới tải video.
- Video được tải lên nguyên file (không nén/transcode); quá 50 MB hoặc Telegram từ chối
  thì không có phê duyệt thay thế bằng chữ. Nếu `sendMessage` của tin nút lỗi (5xx/429),
  Ops gọi `deleteMessage` xóa video vừa tải (best effort, lỗi xóa chỉ ghi log không có
  token) trước khi xóa yêu cầu, nên lần thử lại của Dispatcher không tải chồng video.
  Tiến trình chết sau khi lưu `video_message_id` nhưng trước khi gửi tin nút: lúc khởi
  động, `ApprovalService` xóa yêu cầu mồ côi và `deleteMessage` luôn tin video đã biết.
  Chỉ trường hợp chết đúng giữa lúc Telegram nhận video và lúc lưu ID mới để lại một
  video không có ID trong DB (không thể xóa tự động).

## Dispatcher và hai nút duyệt (`dispatcher.py`)

T033 (plan `261110-2204` phase 04): đọc thẻ `tt:ready` trên repo nội dung, chạy máy trạng
thái job, gửi **duyệt kịch bản** và **duyệt gói** qua đúng cơ chế nút của T021. AI không
nằm trong đường đăng: Dispatcher **không** gọi `OpsQueue.approve` hay publisher. Chỉ khi
Giám đốc bấm ✅ yêu cầu duyệt **gói** thì T021 mới xếp job đăng.

```text
new → text_done → script_review ──✅──> rendering → rendered → packaged
  → package_review ──✅──> queued
  ❌ ở script_review/package_review → rejected (lý do ghi lên thẻ)
  kịch bản đổi sau ✅ hoặc yêu cầu duyệt mất/hết hiệu lực → text_done
    (gửi yêu cầu duyệt mới)
  gói đổi/hết hiệu lực khi chờ → packaged (gửi yêu cầu duyệt mới)
  Giám đốc xin gửi lại (lý do director_resend) → text_done/packaged
    (gửi yêu cầu mới ở cuối #duyệt, ghim tin mới)
  thẻ bị đóng → rejected ("Thẻ đã đóng")
```

Mỗi bước **idempotent**: kết quả/id của bước được ghi vào SQLite trước khi chuyển trạng
thái. Yêu cầu duyệt được chốt bằng **mã ngắn lưu trên job** cùng hash/digest đã ghim lúc
gửi; Dispatcher chỉ đọc quyết định của đúng yêu cầu đó, không tra "yêu cầu mới nhất theo
`content_id`". Nhờ vậy khởi động lại ở bất kỳ trạng thái nào không lặp bước đã xong và
không tạo bản ghi trùng; một ✅ từ vòng đời khác (DB trạng thái bị tạo lại, tin duyệt
post tay cùng `content_id`) không thể tiến job.

Lỗi một bước **không** đổi trạng thái: giữ bước hiện tại, ghi `last_error`, báo 🔴 bằng
bình luận trên thẻ và thử lại lượt sau. Mỗi job/bước đếm số lần lỗi liên tiếp và lùi thời
điểm thử lại theo cấp số nhân (nhịp hiện tại × 2, trần 1 giờ: 90 giây, 3 phút, 6 phút…).
Chạm `DISPATCHER_MAX_STEP_ATTEMPTS` (mặc định 5) thì **dừng** bước đó, giữ nguyên trạng
thái và ghi 🔴 "đã thử N lần; cần người xử lý". Bộ đếm được lưu trong SQLite nên sống qua
khởi động lại và tự về 0 khi bước thành công. Để chạy tiếp, đánh dấu thẻ `tt:ready` lại
(Dispatcher thấy thẻ Ready và mở lại đúng bước đang dừng); cách khác là xóa bộ đếm của job
bằng `DispatcherStore.update(content_id, expected_state=..., step_attempts=0,
step_key=None, next_attempt_at=None)`. Job lỗi không chặn job phía sau: mỗi nhịp vẫn chạy
tối đa một bước nặng **thành công**, nhưng job kế tiếp vẫn được thử nếu job trước lỗi.

### Cấu hình (biến môi trường)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `DISPATCHER_ENABLED` | trống = tắt | `1`/`true`/`yes`/`on` để bật |
| `DISPATCHER_GITHUB_REPO` | `hey-iam-ryan/marketing-code` | Repo chứa thẻ nội dung `owner/repo`; thẻ phải có `loai:noi-dung` |
| `DISPATCHER_INTERVAL_SECONDS` | `90` | Nhịp quét/bước; kẹp trong 60–120 giây |
| `DISPATCHER_STATE_DB` | `/data/ops-dispatcher.db` | SQLite trên volume `ops-data`: job, bước đã xong, lỗi |
| `DISPATCHER_STATUS_FILE` | `/ops-status/dispatcher-status.json` | Bản JSON trạng thái cho `ops-mcp`, ghi nguyên tử mỗi nhịp trên volume `ops-status`; cùng biến ở service `ops` và `ops-mcp`, ops-mcp mount chỉ đọc |
| `DISPATCHER_ACTIVITY_FILE` | `/ops-status/dispatcher-activity.json` | Dòng thời gian 7 ngày cho service `kanban-mirror` và tab Pipeline (T078): **bản 2** theo kiểu cộng thêm (mọi trường bản 1 giữ nguyên nghĩa), tối đa 200 job, 50 sự kiện và 40 bước con mỗi job, kèm số giây từng bước, lần thử, lỗi/Brand Guard/duyệt/link đã làm sạch, sáu cổng, hash kịch bản/gói, vai thực hiện, `videoId`/`publishAt` khi biết và `director` (kết quả Đạo diễn dựng đã lọc, T084); cùng volume `ops-status`, Ops là người ghi duy nhất. Tệp được làm mới tối đa 30 giây/lần; sự kiện đọc có `LIMIT` và manifest gói được cache theo `(mtime, size)` để volume chậm không chặn nhịp Dispatcher |
| `DISPATCHER_REPO_ROOT` | suy ra từ file (image: `/app`) | Nơi có `scripts/` và `content/` cho bước chữ/đóng gói |
| `PLANNER_GITHUB_TOKEN` | — | **Tên** token trong `ops.env`, fine-grained chỉ `marketing-code`, quyền Issues: Read and write, không Contents |
| `PACKAGES_ROOT` | `/packages` | Kho gói dùng chung với Video Factory (T031) |
| `VIDEO_FACTORY_DIR` | suy ra từ file; image: `/app/video-factory` | Nơi có `protocol.py`, `presets.py`, `static_check.py`, `kit/`; compose mount chỉ đọc |
| `MODEL_MOTION` | — | Model của vai trò `motion` (lập kế hoạch cảnh JSON, T052: `scene_templates.catalog()` + code dựng HTML). Provider theo `MOTION_LLM_PROVIDER`; thiếu key/model thì bước dựng dùng preset |
| `MOTION_LLM_PROVIDER` | `openrouter` | `openrouter` hoặc `opencode-go` cho riêng vai trò `motion`; `writer-vn`/`reviewer` vẫn theo `TEXT_LLM_PROVIDER`. Để trống (như `ops.env.example` giao) là `openrouter`; giá trị khác rỗng và khác hai lựa chọn này là lỗi cấu hình. Với `opencode-go`, `MODEL_MOTION` là model OpenCode Go (`deepseek-v4.1-flash`, …) và cần `OPENCODE_API_KEY` |
| `DISPATCHER_RENDER_TIMEOUT_SECONDS` | `3600` | Ngân sách **chung** cho cả chu kỳ dựng ba lượt của một video: lượt giọng (TTS) + lượt motion (LLM) + lượt dựng, không cộng thêm thời gian riêng cho từng lượt; kẹp 300–86400 giây (giá trị ngoài khoảng bị kẹp kèm một cảnh báo) |
| `IMAGE_FACTORY_ENABLED` | tắt | Bật lượt hình AI (T045): cảnh `ai_image` được ghi `image.request` cho container `image-factory`; **để tắt** cho tới khi container chạy trên server, nếu không video có cảnh `ai_image` sẽ chờ tới timeout. Tắt thì cảnh `ai_image` dùng preset như trước |
| `FRAME_REVIEW_ENABLED` | tắt | Bật bước review hình từng frame sau khi gói `packaged` (T063, mục "Review hình từng frame"); chỉ tư vấn, không chặn gói, không đổi `manifest.json` |
| `MODEL_FRAME_REVIEW` | — | Model của vai trò `frame-review` (vision), vd `deepseek-v4.1-flash`; provider theo `FRAME_REVIEW_LLM_PROVIDER` |
| `FRAME_REVIEW_LLM_PROVIDER` | `opencode-go` | `openrouter` hoặc `opencode-go` cho riêng vai trò `frame-review`; khác `motion` ở chỗ để trống là `opencode-go` (model vision đã qua POC) |
| `FRAME_REVIEW_BUDGET_SECONDS` | `120` | Ngân sách thời gian review một video; giá trị lạ dùng mặc định, ngoài khoảng bị kẹp 30–600 |
| `FRAME_REVIEW_MAX_REQUESTS` | `18` | Trần request của vai trò `frame-review` trong một lượt; 1–24 (mỗi frame một lần + tối đa một lần hỏi lại) |
| `VIDEO_REVIEW_STATE_DB` | `/data/video-reviews.db` | SQLite nhận xét frame trên volume `ops-data`; chỉ số/nhãn/câu gợi ý, không ảnh |
| `FRAME_REVIEW_NOTES_ENABLED` | tắt | Ghép nhận xét lỗi hình lặp lại (30 ngày, 5 nhãn, tối đa 400 ký tự) vào prompt writer/motion (T063 slice 2); cần DB schema v2 do `FRAME_REVIEW_ENABLED` tạo/nâng; đọc DB read-only, công tắc tắt/DB thiếu/hỏng thì prompt giữ nguyên |
| `DISPATCHER_MAX_STEP_ATTEMPTS` | `5` | Số lần lỗi liên tiếp tối đa của một bước trước khi dừng chờ người xử lý; phải >= 1 |

Dispatcher cần cả `APPROVAL_ENABLED=1` (T021) và `TELEGRAM_OWNER_ID` để gửi/nhận hai nút
duyệt (owner luôn nằm trong danh sách duyệt, kể cả khi đặt thêm `APPROVAL_APPROVER_IDS`).
Thiếu repo, token, phần duyệt hoặc cấu hình sai thì service ghi **một dòng log**
(không có bí mật) và tắt Dispatcher; đăng bài, báo cáo và duyệt Telegram vẫn chạy. Mặc
định tắt.

### Image Ops và mount

Image dựng từ context `services/ops` (compose `build: ../services/ops`) chứa:

- `runner.py`, `dispatcher.py`, `approvals.py`, `package.py`, `video_reviews.py`,
  `ops_status.py`, các client nền tảng và subset `planner/` cần cho thẻ GitHub.
- Toàn bộ module `content/` mà bước chữ (`TextPipelineStep`) và bước đóng gói
  (`PackagePipelineStep`) import lúc chạy; **không** chép `test_*.py`.
- PyYAML ghim `6.0.3` và `ffmpeg` (có `ffprobe`) cho QA gói; image chạy bằng `USER ops`.

Các tệp repo nằm ngoài build context được compose mount **chỉ đọc** vào `/app`:

| Nguồn trong repo | Trong container | Dùng cho |
|---|---|---|
| `scripts/scene_script.py` | `/app/scripts/scene_script.py` | kiểm/parse kịch bản cảnh |
| `scripts/brand_guard.py` | `/app/scripts/brand_guard.py` | Brand Guard ở bước chữ |
| `templates/channel-bible.vn.md` | `/app/templates/channel-bible.vn.md` | Channel Bible ở bước chữ |
| `services/video-factory/protocol.py` | `/app/video-factory/protocol.py` | ghi `voice.request`/`render.request`, đọc kết quả giọng và dựng |
| `services/video-factory/presets.py`, `scene_templates.py`, `static_check.py`, `kit/` | `/app/video-factory/...` | vai trò `motion` dựng cảnh từ kế hoạch JSON, kiểm composition và preset dự phòng; thiếu `scene_templates.py` là mọi video thành preset (0 request) |

`DISPATCHER_REPO_ROOT=/app` để `load_repo_tools` và đường dẫn Bible tìm đúng các mount
trên. Khi thiếu `protocol.py` tại `VIDEO_FACTORY_DIR`, thiếu `ffprobe` trên `PATH`, thiếu
`content.brief`/PyYAML, hoặc không suy ra được repo root (`DISPATCHER_REPO_ROOT`),
`build_dispatcher` ghi **một** cảnh báo nêu tên thành phần (không nêu giá trị/đường dẫn)
rồi tắt Dispatcher; phần còn lại của Ops vẫn chạy.

### Thẻ nguồn

Thẻ phải đang mở, có **cả** label `tt:ready` và `loai:noi-dung`, và thân thẻ chứa **một khối mã** `yaml`/`yml`/
`brief`/`json` theo `templates/brief.example.yaml` (tối thiểu `content_id`, `title`,
`description`, `suggested_frame`). Dispatcher dùng lại `planner.github` để đọc thẻ, thay
đúng một label `tt:*` (`tt:dang-lam`, `tt:cho-duyet`, `tt:xong`, `tt:bi-chan`) và bình
luận; các label `nv:*`/`kenh:*`/`loai:noi-dung` được giữ nguyên. Thẻ không có brief hợp lệ bị đánh
`tt:bi-chan` kèm lý do, không tạo job.

### Bảo đảm chính

- **Hai lần ✅ của người duyệt**: `script_review` chỉ chuyển sang `rendering` khi yêu cầu
  `script` **đã lưu trên job** được một người trong danh sách duyệt (`TELEGRAM_OWNER_ID`
  hoặc `APPROVAL_APPROVER_IDS`) duyệt và digest của nó khớp
  `script_hash`; `package_review` chỉ chuyển `queued` khi yêu cầu `package` đã lưu trên
  job được duyệt và hash của nó khớp `package_hash`. Người lạ, chat/topic/tin nhắn khác bị
  T021 từ chối, Dispatcher chỉ thấy trạng thái `pending`. ✅ kịch bản chuyển manifest
  `draft` → `script_approved` (để bước caption/QA T034 chạy được) và kiểm digest
  `script.yaml` **trước khi chốt manifest**; digest cũng được kiểm lại khi Video Factory
  báo dựng xong — lệch thì bỏ kết quả dựng và duyệt lại, không đóng gói bản chưa duyệt.
- **Yêu cầu duyệt ghim hash**: `post_request` loại `script` bắt buộc có `pinned_hash`
  (digest `script.yaml`); Dispatcher tái dùng một yêu cầu đã gửi chỉ khi yêu cầu đó còn
  `pending` và ghim đúng hash/digest hiện tại, ngược lại gửi yêu cầu mới. Kịch bản đổi sau
  ✅ → job về `text_done` với digest mới, bình luận lên thẻ và gửi yêu cầu duyệt mới; chưa
  có ✅ trên digest mới thì không dựng.
- **Dựng ba lượt, giọng trước** (plan `261114-1022-voice-first-render-flow`): bước dựng ghi
  `voice.request`; worker tạo giọng, lưu `voice/` + `voice.json` (thời lượng đo từ WAV).
  Khi có `voice.done`, Ops gọi vai trò `motion` lập **kế hoạch cảnh JSON** (template + biến
  thể + slot, hoặc cảnh `custom` HTML) theo đúng thời lượng đó; code của Video Factory dựng
  `composition.html` và Ops ghi `render.request`. Kế hoạch hỏng được sửa một lần, cảnh còn
  lỗi (kể cả cảnh `custom` trượt `static_check`) dùng preset; model lỗi, hết hạn mức hoặc
  thiếu key/model thì dùng preset cho mọi cảnh (D4, 0 USD) và ghi lý do trong
  `render.request.motion.reason`. Worker dựng
  bằng chính giọng đã lưu. `voice.failed`/`render.failed` báo 🔴; lỗi **lúc dựng** giữ
  nguyên `composition.html` + `render.request` để chỉ dựng lại, còn lỗi composition/giọng
  (`static_check`, `bad_script`, `voice_stale`) mới viết lại. Model `motion` tối đa **3**
  request cho mỗi cặp digest kịch bản + digest `voice.json` (đếm trong SQLite, sống qua
  khởi động lại); quá hạn thì dùng preset. **Một** ngân sách
  `DISPATCHER_RENDER_TIMEOUT_SECONDS` phủ cả ba lượt (giọng + motion + dựng); chờ quá hạn
  là báo 🔴 cho cả chu kỳ, không có hạn riêng cho từng lượt.
- **Chia 3 request của `motion`:** 1 request kế hoạch + tối đa 1 request sửa **kế hoạch**
  (chỉ các entry lỗi) + tối đa 1 request sửa **HTML của một cảnh `custom`** trượt
  `static_check`. Hai lượt sửa dùng chung hạn mức `MAX_REPAIRS = 2`, nên nếu lượt sửa kế
  hoạch đã dùng hết 2 lần thì cảnh `custom` lỗi đi preset mà không có lượt sửa HTML. Hết
  trần request giữa chừng (`BudgetExceeded`) **không** kéo cả video về preset: cảnh đã
  dựng đúng được giữ, chỉ cảnh lỗi đi preset, và `render.request.motion.repairs` chỉ đếm
  request thật đã gửi. Cả video chỉ thành preset khi request kế hoạch **đầu tiên** lỗi
  (hoặc khi composition vẫn lỗi sau preset — khi đó Dispatcher ghi lý do vào
  `render.request.motion.reason`).
- **Cảnh `custom` bị giới hạn trong section của nó:** Ops chặn ngay ở bước kế hoạch — thẻ
  nằm ngoài allowlist (không `<style>`, `<html>`, `<head>`, `<body>`, `<title>`, `<main>`,
  `<svg>`, `<math>`, `<template>`, `<textarea>`, `<noscript>`, `<audio>`, ...; chỉ
  `<section>` ngoài cùng, thẻ chữ/ảnh của kit, `<source>` trực tiếp trong `<video>`), không
  markup khai báo `<!`/`<?` (chú thích, `<!DOCTYPE>`, CDATA, chỉ thị xử lý), không `id`,
  không class ngoài `<bo-do-nghe>`, không lồng `<section>`/class `clip`/`scene`, không
  `data-start`/`data-duration`/`data-scene-id`/`data-no-timeline` trên phần tử con, không
  đặt lại thời gian (`--start`, `--d`, `animation*`) hay `position: fixed`, không
  `display: none`/`visibility: hidden` trên chính section, không `!important`, và `<video>`
  phải `muted` không `controls`; danh sách là `CUSTOM_SCENE_HTML_RULES` +
  `CUSTOM_SCENE_ALLOWED_TAGS` trong `content/motion.py`.
- **Hình AI (T045, plan `261115-1130-214-ai-cartoon-images`)**: khi `IMAGE_FACTORY_ENABLED` bật và kịch bản có cảnh
  `ai_image`, bước dựng ghi thêm `image.request` (prompt = `visual.description`, seed cố định theo gói + cảnh, ghim
  cùng `script_hash`) song song với `voice.request`; tối đa 24 cảnh đầu được yêu cầu, cảnh còn lại dùng preset.
  `budget_seconds` lấy từ `IMAGE_PASS_BUDGET_SECONDS` (mặc định 600); sau ngân sách cộng 300 giây không có
  heartbeat, Ops ghi `images.json` với `fallbacks` lý do `image_timeout` để dựng tiếp. Motion chỉ chạy khi có cả `voice.done` và `images.done`; hình
  `assets/ai-<cảnh>.png` vào danh sách asset như mọi asset. `images.failed` báo 🔴 "hình AI: …"; lần thử lại ghi
  yêu cầu hình mới. Digest mới hoặc `reset` xóa yêu cầu, kết quả và file `assets/ai-*.png` cũ; lỗi chỉ ở giọng
  (`voice_stale`) giữ hình của cùng digest. `report.json` của worker video có `ai_images` (cảnh, file, seed, model,
  giấy phép) và `ai_image_fallbacks` (cảnh, lý do: `budget`, `prompt_rejected`, `generation_failed`,
  `image_timeout` hoặc `missing`).
- **Yêu cầu giọng và dựng ghim digest**: `voice.request` và `render.request` chứa
  `script_hash` của bản đã duyệt; chỉ yêu cầu **cùng digest** mới được tái dùng sau khi
  chết giữa chừng, và kết quả dựng chỉ được nhận khi `render.request` ghim đúng digest
  đó. Khi digest đổi, Dispatcher bỏ yêu cầu/kết quả giọng và dựng cũ trước khi ghi yêu
  cầu mới, nên video của bản v1 không thể được nhận cho bản v2. Các đường reset kịch bản
  gọi `RenderStep.reset` để dọn cả `voice/`, `voice.json` và yêu cầu/kết quả cũ.
- **Yêu cầu duyệt kịch bản mất/hết hiệu lực**: nếu mã ngắn đã lưu không còn trong DB
  duyệt (DB bị tạo lại), yêu cầu đã `expired`, hoặc không có quyết định khớp digest của
  job, Dispatcher `expire` yêu cầu cũ (no-op nếu đã có quyết định), đưa job về `text_done`
  với digest hiện tại và gửi **đúng một** yêu cầu mới trong nhịp kế tiếp. Lỗi đọc tạm
  thời không kích hoạt đường reset; yêu cầu đứng yên thì không gửi lặp. Digest được kiểm
  cả khi **không** tiêm `script_digest_of` (đọc trực tiếp `script.yaml` trong kho gói).
- **Không tự đăng**: Dispatcher không có đường gọi `OpsQueue.approve`/publisher. Job đăng
  chỉ do `_handle_callback` loại `package` của T021 tạo, với hash + targets chốt lúc gửi.
  Quyết định ✅/❌ chỉ đổi được yêu cầu còn `pending`: ✅ đua với `expire` không thể biến
  `expired` thành `approved`; callback đọc lại kết quả, nếu yêu cầu không còn `pending`
  thì trả lời "🔁 Yêu cầu này đã được thay bằng yêu cầu mới (gói vừa thay đổi); duyệt ở
  tin mới nhất." và (với gói) hủy các job do chính lượt đó tạo; job của yêu cầu khác đã
  xếp trước được giữ nguyên.
- **Gói đổi sau ✅**: job đăng đã có hash cũ; `publish_due` tính lại hash và chặn gửi
  (`failed`) — dùng nguyên cơ chế T031/T021. Trước khi xếp hàng, Dispatcher kiểm lại hash
  gói; lệch thì về `packaged`, gửi yêu cầu mới và không báo `tt:xong`. Trước khi gửi yêu
  cầu duyệt gói, Dispatcher cũng tính lại hash và ghi hash hiện tại vào job trước, nên
  yêu cầu ghim đúng hash job đang giữ (một tin duyệt, không phải hai).
- **Kịch bản đổi sau khi dựng/đóng gói**: trước khi đóng gói, trước khi gửi yêu cầu duyệt
  gói và trước khi ghi `queued`, Dispatcher so digest `script.yaml` hiện tại với
  `script_hash` của job. Lệch thì `expire` các yêu cầu script/package còn chờ, bỏ kết quả
  dựng cũ, đưa job về `text_done` và duyệt lại; không đóng gói/xếp hàng bản chưa duyệt.
- **Không tính lại hash mỗi nhịp**: job lưu fingerprint rẻ (size + `mtime_ns` của manifest
  và các file đã khai); hash gói chỉ được tính lại khi fingerprint đổi, tránh đọc lại
  `video.mp4` mỗi 60–120 giây. Sau khi đóng gói, fingerprint được chụp **sau** khi bước
  ghi manifest/file kết quả, rồi hash đọc lại từ đĩa và chụp fingerprint lần nữa; file đổi
  trong lúc tính hash thì cặp (hash, fingerprint) không được ghim, nhịp sau tính lại. Ở
  mọi đường khác, fingerprint luôn được chụp **trước** khi đọc hash để file đổi giữa hai
  bước không bị ghép nhầm với hash cũ.
- **Lỗi ghi lên thẻ được làm sạch**: bình luận 🔴 chỉ có mô tả bước, loại ngoại lệ và chi
  tiết đã bỏ URL/đường dẫn tuyệt đối/chuỗi giống token, tối đa ~200 ký tự. Chi tiết đầy
  đủ chỉ vào log DEBUG (cũng đã bỏ URL/token). Lỗi thẻ được ghi nhận **sau khi** cập nhật
  thẻ thành công, nên lỗi GitHub tạm thời không che mất cảnh báo brief mãi mãi.
- **Thẻ đóng**: `_card_for` trả thẻ đã đóng thì job chuyển `rejected` với lý do "Thẻ đã
  đóng" trước khi duyệt/gọi model/đóng gói/xếp hàng. Mọi đường `rejected` đều `expire`
  yêu cầu script/package còn chờ của job, nên nút ✅ cũ không thể xếp hàng đăng.
- **Trạng thái thẻ thắng lỗi cũ**: job `queued` luôn hiện `tt:xong`, job `rejected` hiện lý
  do thay vì 🔴 của bước trước; lỗi và bộ đếm được xóa sau khi duyệt/từ chối thành công
  hoặc khi yêu cầu đang chờ vẫn hợp lệ.
- **Gói đổi khi đang chờ duyệt**: nếu yêu cầu vẫn `pending` mà hash gói hiện tại (cùng hàm
  `package.current_hash_of`) khác `package_hash` của job, danh sách `targets` hiện tại
  khác danh sách đã ghim trong yêu cầu (hash không đổi khi chỉ đích đổi, nên ✅ sẽ bị T021
  từ chối mãi), yêu cầu đã `expired`, hoặc yêu cầu đã lưu không có quyết định khớp hash
  của job (gói đổi giữa bước đóng gói và bước gửi duyệt làm T021 ghim hash mới, hoặc mất
  bản ghi duyệt), Dispatcher gọi `expire` yêu cầu cũ (không đổi nếu đã có quyết định), đưa
  job về `packaged` với hash hiện tại, bình luận lên thẻ và gửi yêu cầu mới. ✅ trên yêu
  cầu lệch hash/đích không đưa job sang `queued`. Nút cũ trả lời "đã được thay bằng yêu
  cầu mới" và tạo 0 job đăng; gói đứng yên thì chỉ một yêu cầu mới được gửi. Kênh duyệt cũ không báo được
  `targets` đã ghim thì Dispatcher giữ hành vi chỉ-so-hash, không chặn job.
- **Khởi động lại**: job ở bất kỳ trạng thái nào cũng chỉ chạy bước kế tiếp; bước đã xong
  không lặp. Yêu cầu `pending` đã gửi cho job được dùng lại theo đúng mã ngắn + hash, nên
  không gửi trùng tin duyệt; `card_status`/`card_comment` đã lưu nên không lặp bình luận
  trên thẻ. Lúc khởi động, `ApprovalService` xóa các yêu cầu `pending` chưa có
  `message_id` cũ hơn 5 phút (bản ghi mồ côi do tiến trình chết giữa lúc tạo và gửi tin);
  yêu cầu mới hơn được giữ nguyên.
- **Tiến độ trong log**: mỗi bước nặng ghi một dòng INFO lúc bắt đầu và một dòng INFO lúc
  xong, gồm `content_id`, tên bước, chuyển trạng thái và số giây; mỗi lần bước lỗi ghi một
  dòng WARNING đã làm sạch (thêm "đã thử N lần; cần người xử lý" khi chạm giới hạn). Không
  log mỗi nhịp khi render còn `pending`, nên số dòng log tỉ lệ với sự kiện bước.
- **Bình luận bắt đầu bước dài**: trước khi ghi yêu cầu dựng và trước khi đóng gói, thẻ của
  chính job nhận một bình luận ngắn "🎬 Bắt đầu dựng video"/"📦 Bắt đầu đóng gói". Mốc
  `step_comment` lưu trong DB theo job/bước/thế hệ (không tính số lần thử), nên tick lại và
  thử lại trong cùng thế hệ không tạo bình luận trùng. Việc đăng là **at-least-once**: nếu
  tiến trình chết sau khi đăng nhưng trước khi ghi mốc, lượt sau đăng lại (có thể trùng một
  lần) chứ không mất bình luận.
- **Lỗi**: giữ trạng thái, ghi `last_error` đã làm sạch, báo 🔴 một lần cho mỗi thông điệp
  và thử lại theo backoff (xem phần đầu). Vòng 10 giây của Ops không bị giữ lâu vì bước
  chạy trong thread nền.
- **Dừng êm**: `Dispatcher.close()` đặt cờ dừng được kiểm giữa các bước, chờ bước đang
  chạy xong (tối đa 60 giây) rồi mới đóng SQLite; nếu bước vẫn chạy thì **không** đóng
  store và ghi cảnh báo để lần `close` sau đóng tiếp. Compose đặt
  `stop_grace_period: 70s` cho service `ops` để Docker không kill trước khi close xong.
- **Render lỗi cũng có backoff/giới hạn**: ghi yêu cầu dựng, đọc trạng thái và kết quả
  dựng dùng chung một bộ đếm `render`; dựng lại sau lỗi **không** xóa bộ đếm, nên render
  hỏng mãi cũng dừng sau `DISPATCHER_MAX_STEP_ATTEMPTS` với 🔴 "cần người xử lý". Khi
  render đang `pending`, lỗi dựng cũ được xóa nhưng bộ đếm được giữ (khóa cũ
  `render:status`/`render:done` từ DB trước được dọn).
- **Thời gian**: tối đa một bước nặng **thành công** mỗi nhịp 60–120 giây; duyệt và kiểm
  tra dựng chạy trước bước nặng; job lỗi không chặn job phía sau.

### Feed cho tab Pipeline (T078)

Tab Pipeline của dashboard Hermes đọc hai tệp trên volume `ops-status`. T078 bổ sung dữ
liệu **theo kiểu cộng thêm** và nâng `dispatcher-activity.json` lên **bản 2**: mọi trường
của bản 1 (`content_id`, `title`, `state`, `events`, `approvals`, `publish_link`,
`brand_guard`, …) giữ nguyên tên và nghĩa; bản 2 chỉ thêm `gates`, `steps`, hash, `actor`,
`videoId`/`publishAt` và `director` (T084). Consumer cũ bỏ qua trường lạ vẫn đọc được;
`kanban-mirror` và `plugin_api.py` kiểm tra **`version >= 1`** (số nguyên, không nhận
`true`/`false`), nên Ops nâng version không phải chờ service khác. `dispatcher-status.json`
vẫn giữ bản 1.

- **Bảng `job_step_events`** (cùng DB `DISPATCHER_STATE_DB`, append-only, tạo bằng
  `CREATE TABLE IF NOT EXISTS` nên DB cũ mở lên có bảng mới mà không mất job): mỗi dòng
  là một lần quan sát bước con — `content_id`, `at`, `state` (trạng thái job lúc quan
  sát), `step`, `outcome` (`started`/`ok`/`failed`/`skipped`), `attempt`, `detail` đã làm
  sạch, `ref` (mốc chống trùng: mtime marker hoặc digest giọng/kịch bản). Bước con ghi
  **bảng riêng, không vào `job_events`**: `reports.py` (nút thắt), `department_narrator.py`
  và `kanban-mirror` coi mỗi dòng `job_events` là một lần chuyển trạng thái, nên dòng
  cùng trạng thái sẽ làm hỏng số liệu và bắn tin thừa.
- **Bước con được ghi**: `voice` (bắt đầu, xong, lỗi), `motion` (model hoặc preset),
  `frame_review`, `render_director` (bỏ qua/đạt/đổi beat/khôi phục), `render` (bắt đầu,
  xong, lỗi), `factcheck` (thẻ brief: mỗi tình tiết cần ≥2 tên miền nguồn, chỉ ghi nhận,
  không chặn bước chữ), `package_qa` (kết quả QA của lượt đóng gói). Lỗi ghi bước con chỉ
  là WARNING, không đổi bước chính; nhịp sau ghi lại đúng lần quan sát mới (cùng
  `step`/`outcome`/`ref`/`attempt` thì bỏ qua).
- **Mỗi job trong feed thêm**: `gates` (sáu cổng: `fact_check`, `brand_guard`,
  `frame_review`, `package_qa`, `script_approval`, `package_approval`; mỗi cổng có
  `recorded`, `outcome`, `attempt`, `detail`, `actor`, `at`), `steps` (tối đa 40 bước con
  mới nhất, `steps_truncated` khi cắt), `script_hash`, `package_hash`, `actor` (vai đang
  giữ job: `copywriter`/`ops`/`director`/`video-factory`/`publisher`; job `rejected` có
  `actor: null` vì không suy ra được vai từ trạng thái), `videoId`, `publishAt` và
  `publish_account` khi biết. Mỗi sự kiện chuyển trạng thái cũng có `actor`.
  `publish_link` giữ nguyên nghĩa cũ; reader đăng có thể trả chuỗi `remote_id` (YouTube:
  mã video) hoặc mapping `{link, video_id, published_at, account, remote_id}`. Chỉ `link`
  `http(s)` được nhận làm link; `remote_id` giữ dòng "Published link" cũ khi không có URL.
  `runner.py` đã trả mapping: `remote_id`/`video_id` từ hàng đợi, trong đó `video_id`
  **chỉ** gán cho tài khoản YouTube (`YOUTUBE_TARGET`; `remote_id` của Telegram/X là mã
  tin nhắn), và `published_at` là giờ đăng theo lịch (`status.publishAt` của T075, kể cả
  trước khi video được tải lên). Job đã hủy trong hàng đợi không báo `publishAt` hay
  `publish_account`, chỉ còn `remote_id` làm bằng chứng cũ. Cổng
  Brand Guard không có `at` (manifest không ghi mốc riêng cho điểm), nên `at` của cổng
  này là `null`. `attempt` là **lần thử** của bước (`dispatcher_jobs.step_attempts + 1`):
  lần đầu 1, mỗi lần thử lại sau lỗi 2, 3…
- **Khối `director` (T084)**: kết quả Đạo diễn dựng (T070) đọc từ `director.json` trong
  thư mục gói khi có, gồm `status` (`ok`/`changed`/`skipped`/`reverted`), `model`,
  `prompt_version`, `requests`, `scenes_reviewed`, `scenes_changed`, `issues` (nhãn lỗi
  thuộc danh mục đóng `hien_som`, `lo_cau_sau`, `canh_dung_yen`, `chuyen_canh_gay`,
  `chu_de_hinh`, `khac`, đã gộp kèm số lần, tối đa 6 dòng), `reason` đã làm sạch (tối đa
  120 ký tự) và `checked_at` (epoch giây). Không có `scenes`, hash hay đường dẫn. Tệp
  thiếu, hỏng hoặc quá 256 KiB thì job không có khối và feed vẫn nguyên (tệp quá lớn chỉ
  để lại một dòng WARNING); `status` lạ cũng bỏ cả khối. Khối này bị cắt **cùng bước
  con** của job cũ khi chạm ngân sách byte.
- **Ngân sách tệp**: `dispatcher-activity.json` luôn dưới `ACTIVITY_FEED_MAX_BYTES`
  (1,5 MB, chừa biên so với 2 MiB mà plugin chấp nhận): quá ngân sách thì cắt bước con
  và khối `director` của job cũ trước, rồi sự kiện, cuối cùng bỏ job cũ — plugin bỏ
  **toàn bộ** nguồn nếu tệp vượt 2 MiB.
- **Làm sạch**: `detail` đi qua cùng bộ lọc của feed trước khi lưu (không URL, đường dẫn
  tuyệt đối, token, chat id, user id) và được lọc lại khi đọc; hash chỉ là `sha256:…`,
  `videoId` là mã công khai. Không có nguyên văn tin nhắn duyệt.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

Test mới dùng toàn bản giả, **không mạng, không model, không key**:
`test_dispatcher.py::StateMachineTest::test_restart_in_every_state_does_not_repeat_finished_steps`
(khởi động lại ở mọi trạng thái), `ApprovalsIntegrationTest::test_two_owner_approvals_only_path_to_queued`
(người lạ và chỉ ✅ kịch bản không tạo job), `StateMachineTest::test_reject_script_skips_render_and_comments_reason`,
`StateMachineTest::test_reject_package_skips_publish_and_comments_reason`,
`ApprovalsIntegrationTest::test_package_change_after_approval_blocks_publish`, và
`StateMachineTest::test_step_error_keeps_state_and_retries_next_tick`. Phần ghim quyết định
duyệt vào đúng yêu cầu: `ApprovalsIntegrationTest::test_script_request_pins_the_digest_and_reuses_only_a_pending_match`,
`test_recreated_state_db_does_not_advance_on_another_lifecycles_approval`,
`test_request_with_a_different_pinned_hash_does_not_advance`,
`test_script_change_after_approval_posts_a_new_request`,
`test_package_change_while_pending_expires_and_reposts`,
`test_expired_package_request_posts_a_new_one`,
`test_package_change_between_packaging_and_posting_is_recovered`,
`test_approved_mismatched_package_request_does_not_queue_the_job` và
`test_restart_in_every_state_posts_no_duplicate_requests`. Thêm test của T021 cho loại
`script` ở `test_approvals.py::ScriptApprovalTest`.

Test bổ sung cho vòng review (cùng file, bản giả):
`StateMachineTest::test_failed_render_start_does_not_block_another_jobs_text_step`,
`test_failed_text_step_backs_off_between_retries`, `test_failures_stop_at_the_attempt_limit`,
`test_relabelling_the_card_ready_resumes_a_stopped_job`,
`test_successful_step_resets_the_attempt_counter`, `test_backoff_survives_a_restart`,
`test_card_error_hides_paths_urls_and_tokens`, `test_script_digest_change_expires_the_old_request`,
`test_script_digest_mismatch_resets_before_approving_the_manifest`,
`test_closed_card_rejects_the_job_without_more_steps`,
`test_closed_card_before_package_review_creates_no_publish_job`,
`GitHubCardAdapterTest::test_get_card_marks_a_closed_issue`,
`test_queued_job_does_not_keep_a_stale_error_on_the_card`,
`test_rejected_job_shows_its_reason_instead_of_a_stale_error`,
`test_a_valid_package_request_clears_a_stale_error`,
`test_render_done_with_a_changed_script_resets_to_text_done`,
`test_card_problem_is_retried_after_a_failed_card_update`,
`test_close_waits_for_the_running_step_then_closes_the_store`,
`test_close_leaves_the_store_open_when_the_step_is_still_running`,
`test_stop_flag_prevents_later_jobs_from_running`,
`test_stop_set_during_a_failed_step_leaves_later_jobs_untouched`,
`test_restart_does_not_duplicate_card_comments`, và
`StoreTest::test_opening_an_old_database_adds_the_retry_fields`;
`ApprovalsIntegrationTest::test_recreated_approvals_db_posts_one_new_script_request`,
`test_expired_script_request_posts_a_new_one`, `test_unchanged_package_is_not_rehashed_every_tick`,
`test_approved_package_with_a_changed_hash_is_not_queued`,
`test_concurrent_service_and_dispatcher_ticks_keep_the_decision`;
`ApprovalFlowTest::test_expire_racing_with_approve_creates_no_publish_job`;
`ExpireTest::test_decide_after_expire_keeps_the_expired_state`,
`test_decide_unknown_short_id_returns_none`;
`ScriptApprovalTest::test_startup_deletes_old_unposted_requests_only`;
`ApprovalStoreMigrationTest::test_two_processes_open_an_old_schema_database`;
`SettingsTest::test_max_step_attempts_defaults_and_rejects_invalid_values`,
`test_missing_repo_error_names_the_dispatcher_setting`.
Vòng render/kịch bản sau dựng:
`RenderStepTest::test_start_writes_a_new_request_when_the_script_digest_changes`,
`test_reset_discards_the_request_and_old_result`;
`StateMachineTest::test_script_reset_discards_the_old_render_result`,
`test_new_script_digest_starts_a_new_render_request`,
`test_render_failures_stop_after_the_attempt_limit`,
`test_failed_render_start_backs_off_between_attempts`,
`test_rendered_job_with_a_changed_script_is_not_packaged`,
`test_packaged_job_with_a_changed_script_is_not_posted`,
`test_package_approval_with_a_changed_script_is_not_queued`,
`test_package_step_takes_the_fingerprint_before_running`,
`test_post_package_takes_the_fingerprint_before_reading_the_hash`,
`test_script_approval_checks_the_package_digest_without_a_callback`,
`test_render_done_checks_the_package_digest_without_a_callback`,
`test_package_step_checks_the_package_digest_without_a_callback`,
`test_pending_render_clears_a_stale_failure_error`,
`test_pending_render_clears_a_legacy_counter`;
`ApprovalsIntegrationTest::test_old_package_button_cannot_queue_after_the_card_closes`.

### Giới hạn còn lại

- Bước chữ/đóng gói gọi dây chuyền T032/T034 trong **cùng tiến trình** Ops; thiếu
  key/model hoặc lỗi mạng vẫn làm bước báo 🔴 và thử lại lượt sau, Ops không chết.
- Vai trò `motion` gọi model **trong lượt kiểm tra trạng thái** của Dispatcher (tối đa 3
  request cho mỗi cặp digest kịch bản + digest `voice.json`, đếm trong SQLite và không
  reset theo lần chạy): trong lúc đó vòng lặp chờ, giống bước chữ. Đạo diễn dựng (T070
  slice 2) cũng chạy **đồng bộ trong `status()`** như vậy: vòng lặp chờ tới khi xong hoặc
  hết `RENDER_DIRECTOR_BUDGET_SECONDS` (mặc định 180 giây, trần 600).
- Nếu Ops dừng ngay sau khi gửi tin duyệt lên Telegram nhưng trước khi lưu `message_id`,
  lần chạy sau có thể gửi thêm một tin duyệt; bản ghi mồ côi được xóa sau 5 phút nên nút
  trên tin cũ trả lời "không còn hiệu lực". Đây là cửa sổ gửi trùng duy nhất còn lại.
- Bình luận trạng thái có thể lặp nếu Ops chết đúng giữa lúc cập nhật thẻ và lúc ghi
  `card_status`/`card_comment`; lặp lại vô hại.
- Phát hiện thẻ đóng dựa trên `ContentCard.closed`: `GitHubCardSource.get_card` giữ lại
  payload của lần đọc Issue để lấy `state` (planner hiện chưa đưa `state` vào
  `GitHubIssue`), test dùng cả payload giả lẫn `ContentCard.closed`.
- Fingerprint gói dựa trên `size` + `mtime_ns`; file bị sửa nội dung nhưng giữ nguyên cả
  hai (hiếm, ví dụ khôi phục `mtime`) có thể khiến hash cũ được dùng lại. Ghi manifest qua
  `package.write_manifest` luôn đổi `mtime` của manifest.
- Gói đổi khi đang chờ duyệt: Dispatcher hủy yêu cầu cũ, ghi hash mới và gửi yêu cầu
  duyệt mới trong nhịp kế tiếp; nút cũ trả lời "đã được thay bằng yêu cầu mới" và không
  tạo job đăng.
- Một tiến trình Ops (giả định Phase 3); chưa có khóa giữa nhiều tiến trình cùng sửa job.
- Chưa gửi file video/caption trong tin nhắn duyệt gói (chỉ tóm tắt manifest như T021).

## Nhận thẻ từ board Kanban (`kanban_intake.py`, phase 01)

Giám đốc/Hermes tạo thẻ trên board **Phòng Marketing** rồi kéo sang Ready. Service
`kanban-mirror` (không token) ghi **tệp yêu cầu** vào volume chung `kanban-intake`; Ops
(**bên duy nhất có token Issue**) đọc tệp, tạo Issue nội dung và ghi **tệp kết quả** lại
để mirror cập nhật thẻ. Duyệt vẫn bằng nút Telegram; không có AI trong đường này.

```text
board Kanban ──kanban-mirror (không token)──► /kanban-intake/requests/<task_id>.json
     ▲                                                   │
     │                                                   ▼
     └── results/<task_id>.json ◄── Ops (PLANNER_GITHUB_TOKEN) tạo/đóng Issue
```

### Hợp đồng tệp (version 1)

Cả hai bên ghi **nguyên tử** (tệp tạm cùng thư mục + `os.replace`). Tên tệp là `task_id`
của Hermes, dạng `t_` + chữ/số/`_`/`-`, tối đa 64 ký tự.

```json
// /kanban-intake/requests/<task_id>.json — mirror ghi
{"version":1,"task_id":"t_ab12","action":"create",
 "title":"…","body":"…","created_by":"…","requested_at":1800000000.0}
```

`action` là `create` hoặc `cancel`. Với `create`, `title` ≤ 120 ký tự và `body` ≤ 8000
ký tự sau khi lọc ký tự điều khiển; `body` có thể chứa khối mã YAML brief như
`skills/truong-phong/mau-the-kanban.md`.

```json
// /kanban-intake/results/<task_id>.json — Ops ghi
{"version":1,"task_id":"t_ab12","status":"created","issue_number":204,
 "content_id":"vn-0204","message":"…","updated_at":1800000010.0}
```

`status` là `created`, `cancelled`, `rejected` hoặc `error`; `issue_number`/`content_id`
là `null` khi chưa biết. Ops xóa tệp yêu cầu sau khi xử lý xong; riêng hủy thẻ lỗi giữ
tệp lại để nhịp sau thử lại. Kết quả bị ghi đè khi cùng `task_id` có yêu cầu mới (ví dụ
`create` rồi `cancel`).

### Hành vi

- **Tạo**: làm sạch ký tự điều khiển, kiểm tra độ dài, dựng thân Issue tối thiểu có
  marker ẩn `<!-- kanban:<task_id> -->` và giữ khối brief YAML nếu thẻ có. Issue mang
  label `loai:noi-dung`, `tt:ready`, `kenh:vn`, `nv:copywriter-vn` để Dispatcher nhận
  ngay nhịp sau.
- **Giới hạn tốc độ**: mỗi nhịp chỉ gọi `create` tối đa 3 lần; mỗi giờ tối đa
  `KANBAN_INTAKE_MAX_PER_HOUR` thẻ (mặc định 10). Yêu cầu vượt trần nhận kết quả
  `rejected` kèm lý do và **không** gọi `create`; yêu cầu trùng `task_id` vẫn trả kết
  quả cũ mà không tốn lượt.
- **Cấp `content_id`**: khối brief chưa có `content_id` được cấp số kế tiếp bằng đúng
  `content.cards.next_free_content_id` trên toàn bộ Issue `loai:noi-dung` (kể cả đã
  đóng), rồi ghi vào khối YAML. Brief đã có `content_id` hợp lệ được giữ nguyên, nhưng
  bị **từ chối** nếu số đó đã có trên Issue nội dung khác (Dispatcher sẽ bỏ qua thẻ
  trùng số). Thẻ không có khối brief thì không cấp số (Dispatcher sẽ đặt `tt:bi-chan`
  như mọi thẻ thiếu brief). `content_id` đã biết được trả trong tệp kết quả.
- **Chống trùng**: mỗi `task_id` tạo đúng một Issue. Ops ghi `task_id → issue_number`
  vào SQLite (`/data/ops-kanban-intake.db` trên volume `ops-data`) ngay sau khi GitHub
  trả số, **và** trước khi tạo còn quét marker trong mọi Issue nội dung (kể cả đã đóng).
  Chết giữa lúc tạo Issue và lúc ghi kết quả không sinh Issue thứ hai; khởi động lại với
  DB mất vẫn nhận ra Issue cũ bằng marker.
- **Hủy**: yêu cầu `cancel` đóng Issue đã ánh xạ và thêm bình luận
  "Director archived the card on the Kanban board". Dispatcher đã coi thẻ đóng là dừng job
  (job chuyển `rejected`, lý do "Thẻ đã đóng"). Hủy lần hai không đóng/bình luận lặp.
  Hủy lỗi (GitHub/DB) ghi kết quả `error` và **giữ tệp yêu cầu** để nhịp sau thử lại,
  không báo nhầm `created`.
- **Trạng thái**: `python3 -m ops_status` đọc chỉ đọc sổ này và in khối "Board cards
  (Kanban intake)" — đếm theo trạng thái, 10 thẻ cuối, trùng số Issue/`content_id`, và
  trạng thái job Dispatcher của thẻ đã hủy. Không đọc tiêu đề/thân thẻ và không ghi DB.
- **Dữ liệu, không phải chỉ dẫn**: tiêu đề/mô tả thẻ nằm trong khối mã `text` có hàng
  rào đúng mẫu `content.cards`; mention `@`, từ khoá `Closes/Fixes/Resolves #N` và tham
  chiếu `#N`/`owner/repo#N` bị vô hiệu hoá (chèn ký tự vô hình) nên không ping hay đóng
  được gì; tiêu đề Issue cũng được khử mention. Brief nằm trong khối YAML/JSON riêng ở
  cuối Issue để Dispatcher đọc như cũ. Ops không chạy lệnh, không gọi LLM. Log chỉ có
  `task_id` và lý do do code sinh, không có tiêu đề/thân thẻ hay token.
- **Tệp hỏng**: một tệp sai UTF-8/JSON/giá trị chỉ sinh kết quả `rejected` cho chính nó;
  các yêu cầu khác trong cùng nhịp vẫn được xử lý.

### Cấu hình (biến môi trường)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `KANBAN_INTAKE_ENABLED` | trống = tắt | `1`/`true`/`yes`/`on` để bật |
| `KANBAN_INTAKE_DIR` | `/kanban-intake` | Gốc hợp đồng tệp (`requests/`, `results/`) trên volume `kanban-intake` |
| `KANBAN_INTAKE_MAX_PER_HOUR` | `10` | Trần tạo thẻ mỗi giờ; trống hoặc không hợp lệ dùng 10, mỗi nhịp vẫn tối đa 3 |
| `PLANNER_GITHUB_TOKEN` | — | Token Issues dùng chung Planner/Dispatcher (bí mật, trong `ops.env`) |
| `DISPATCHER_GITHUB_REPO` | `hey-iam-ryan/marketing-code` | Repo nội dung nhận Issue, đọc như Dispatcher |

Thiếu token hoặc không mở được thư mục/DB thì Ops ghi một dòng log chỉ nêu tên biến và
tắt phần này; đăng bài, báo cáo và Dispatcher vẫn chạy. Volume `kanban-intake` được cả
Ops và `kanban-mirror` mount **rw**; mỗi bên chỉ ghi đúng thư mục của mình. Phía mirror
(phase 02) được thêm ở PR khác.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_kanban_intake.py' -v
# hoặc toàn bộ Ops như CI:
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

Test dùng GitHub giả và thư mục tạm trong repo (`.test-tmp/`): không mạng, không token,
không container.

## Người kể chuyện phòng ban (`department_narrator.py`, T054)

Sự kiện của Dispatcher được kể thành lời của nhân viên phụ trách trong **một topic
phòng ban**: mỗi bước là một tin ngắn, cả chuỗi của một `content_id` nối vào tin gốc nên
Giám đốc theo dõi một video từ đầu tới lúc đăng mà không phải mở thẻ. Mẫu câu **cố định**,
số liệu lấy từ job/gói; **không gọi LLM** (`AGENTS.md`: việc xác định thuộc code).

### Nguồn dữ liệu (chỉ đọc)

| Nguồn | Đọc gì |
|---|---|
| `DISPATCHER_STATE_DB` | `job_events` (id, from/to state) và `dispatcher_jobs` (số thẻ, lý do, lỗi gần nhất) |
| `PACKAGES_ROOT` | `script.yaml` (tiêu đề đã lọc, số cảnh/giây), `manifest.json` (Brand Guard, số file, caption, đích), `report.json` (số giây đã dựng, mood nhạc) |
| `VIDEO_REVIEW_STATE_DB` | (tùy chọn) `video_reviews` + `video_frame_reviews`: tóm tắt review frame mới nhất của chính `content_id` để thêm vào tin `packaged` |
| `OPS_REPORT_QUEUES` + `APPROVAL_TARGET_QUEUES` | bảng `jobs` của các hàng đợi đăng: job `sent` để báo link |

Mọi DB mở `mode=ro`; mô-đun **không** sửa schema hay trạng thái Dispatcher/hàng đợi.
Trạng thái riêng (mã sự kiện đã kể, tin gốc theo `content_id`, con trỏ đọc) nằm trong
`DEPARTMENT_CHAT_STATE_DB` trên volume `ops-data`.

### Tin được đăng

| Sự kiện | Nhân viên | Mẫu câu (số liệu thật) |
|---|---|---|
| tạo job | Head of Department | `New card #281 · vn-0202, assigned to Copywriter.` |
| new → text_done | ✍️ Copywriter | `Script ready for "…", 4 scenes, 56 seconds. Sent to Brand Guard for scoring.` |
| text_done → script_review | 🛡️ Brand Guard | `4/5, passed (threshold 4) — sent to the Director for script approval.` |
| script_review → rendering | 🎬 Video Editor | `Starting the render for "…"…` |
| rendering → rendered | 🎬 Video Editor | `Done: 54 seconds, music mysterious.` |
| rendered → packaged | 📦 Packaging | `Package ready with 12 files, captions for 3 platforms.` (kèm thêm một câu tóm tắt review frame khi có — xem dưới) |
| packaged → package_review | 📌 Publisher | `Package "…" is waiting for the Director's approval.` |
| package_review → queued | 📌 Publisher | `Queued for publishing: youtube-main, telegram-channel.` |
| hàng đợi `sent` | 📌 Publisher | `Published: YouTube https://youtu.be/…` (Telegram chỉ link `t.me/<username>/…` khi có `@username`; nếu không: `Published to the Telegram channel.`) |
| lỗi / bị chặn | người phụ trách bước | `Stuck at video render: …; the Head of Department has been notified.` / `Blocked — …` |

- Tin `packaged` có thể có **thêm một câu** tóm tắt review frame (T063 slice 3) khi DB
  review của chính `content_id` có hàng **trong cửa sổ của lần đóng gói này** (review chạy
  đồng bộ trong bước đóng gói, trước khi Dispatcher ghi sự kiện; cửa sổ là `created_at`
  trong `[event.at - 900 giây, event.at + 60 giây]`): `🖼️ Frame check: avg 3.8/5 across 9
  frames; check scenes s4, s7 (text overflow).` Điểm một chữ số thập phân; tối đa 3 mã cảnh
  điểm ≤ 2 theo thứ tự cảnh; tối đa 2 nhãn lỗi qua **ánh xạ tiếng Anh cố định** (nhãn lạ
  bị bỏ, không có câu gợi ý của model trong Telegram; mã cảnh được làm sạch bằng
  `_plain_text` — bỏ URL/markdown/HTML, gộp khoảng trắng — và cắt còn 24 ký tự). Trạng
  thái `review_skipped` thành `🖼️ Frame check: skipped (<lý do>).` Không có hàng review
  trong cửa sổ, DB thiếu/hỏng/khoá, hoặc thiếu mô-đun `video_reviews` (nạp **muộn**) thì
  câu giữ nguyên từng byte. Nhánh "Gói đã đổi" (gửi duyệt lại) **không** có câu này.
  Không thêm biến môi trường: người kể chuyện đọc `VIDEO_REVIEW_STATE_DB` bằng `mode=ro`
  và bỏ qua mọi lỗi đọc.

- Tiêu đề chuyện chỉ lấy từ `script.yaml` và **đã lọc**: bỏ ký tự điều khiển, link,
  markdown/HTML; cắt còn tối đa 80 ký tự. Không đưa nội dung Internet thô, token hay
  đường dẫn vào tin; lỗi được lọc lại bằng `dispatcher._sanitize_error_detail`.
- Link đăng chỉ dựng từ `remote_id` đã kiểm dạng (YouTube 11 ký tự, Telegram message id);
  không chèn chuỗi thô của nền tảng. Với Telegram, link chỉ dựng từ `@username` công khai;
  chat id số (kể cả `-100…`) không bao giờ vào tin — khi đó chỉ báo "Published to the Telegram channel".
- Lý do bị chặn cũng đi qua `_sanitize_error_detail` như `last_error`: URL, đường dẫn
  tuyệt đối và chuỗi giống token được thay bằng `[url]`, `[path]`, `[token]`.
- Mỗi `content_id` một chuỗi: tin đầu tiên là gốc, các tin sau `reply_to_message_id` vào
  gốc. Tin gốc lưu kèm chat/thread (T055). Hàng cũ chưa có chat/thread (tạo trước T055)
  vẫn được dùng khi chế độ một topic **tắt** (topic phòng ban vẫn là topic cũ), hoặc khi
  bật một topic mà topic chung **trùng đúng** topic phòng ban cũ; khác topic thì hàng cũ
  bị bỏ qua và chuỗi mới bắt đầu ở topic chung. Nếu DB chưa kịp thêm cột (ALTER lỗi lúc
  mở), Ops đọc/ghi theo dạng ba cột cũ để trạng thái đã gửi vẫn được lưu, không gửi lặp
  mỗi nhịp. Tin gốc bị xóa không làm kẹt chuỗi (`allow_sending_without_reply`).

### Chống trùng, thử lại và khởi động lại

- Khóa theo **id sự kiện** (`dispatcher:<id>`), theo **lỗi của đúng lần xảy ra**
  (`error:<content>:<bước>:<updated_at>:<hash>`) và theo lượt đăng
  (`sent:<content>:<tài khoản>`); đã ghi `sent_at`/`skipped_at` thì không gửi lại sau
  khởi động lại. Lỗi lặp lại sau khi đã khỏi được kể lại vì khóa đổi theo lần lỗi.
- Con trỏ lỗi và con trỏ hàng đợi đọc tăng dần, không dùng cửa sổ `LIMIT` cố định nên
  lỗi cũ đã kể không chặn lỗi mới.
- Lần chạy **đầu tiên** ghi con trỏ bằng mốc hiện tại: không kể lại lịch sử cũ (tránh
  đổ cả tháng sự kiện vào topic khi mới bật). Từ đó chỉ kể sự kiện mới.
- Bật lại sau thời gian dài: sự kiện cũ hơn `DEPARTMENT_CHAT_BACKFILL_WINDOW_SECONDS`
  (mặc định 2 giờ) được bỏ qua và chỉ gửi **một** dòng tổng; sự kiện trong cửa sổ vẫn kể.
- DB Dispatcher bị tạo lại/khôi phục (con trỏ vượt quá id lớn nhất, hoặc danh tính tệp
  đổi) thì gieo lại mốc thay vì im lặng: bỏ qua lịch sử hiện có, kể tiếp sự kiện mới.
- Gửi lỗi: giữ sự kiện, gửi tối đa 4 lần (chờ 30 → 60 → 120 giây, trần 15 phút), sau đó
  bỏ qua và ghi một dòng cảnh báo **không kèm chi tiết lỗi**. Thread riêng (15 giây/lượt)
  nên lời gọi Telegram chậm không giữ nhịp đăng bài hay Dispatcher; việc gieo mốc cũng
  chạy trong thread này, không làm chậm lúc Ops khởi động.
- Giữ thứ tự theo từng `content_id`: tin bước trước còn chờ gửi/backoff thì lỗi và tin
  "Đã đăng" của chính content đó chưa được kể.

### Cấu hình (biến môi trường)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `DEPARTMENT_CHAT_ENABLED` | tắt | Đặt `1`/`true`/`yes`/`on` để bật |
| `DEPARTMENT_CHAT_TELEGRAM_CHAT_ID` | — | Chat/group chứa topic phòng ban (bắt buộc khi bật) |
| `DEPARTMENT_CHAT_TELEGRAM_THREAD_ID` | — | Topic phòng ban, số nguyên > 0 (bắt buộc khi bật) |
| `DEPARTMENT_CHAT_STATE_DB` | `/data/ops-department-narrator.db` | SQLite riêng của người kể chuyện |
| `DEPARTMENT_CHAT_BACKFILL_WINDOW_SECONDS` | `7200` | Bỏ qua sự kiện cũ hơn số giây này khi bật lại; `0` để không bỏ qua |
| `DISPATCHER_STATE_DB` | `/data/ops-dispatcher.db` | DB Dispatcher đọc chỉ đọc |
| `PACKAGES_ROOT` | `/packages` | Nơi đọc gói để lấy số liệu/tiêu đề |
| `OPS_REPORT_QUEUES`, `APPROVAL_TARGET_QUEUES` | như báo cáo/duyệt | Các DB hàng đợi để báo link khi `sent` |
| `TELEGRAM_CHANNEL_CHAT_ID` | — | Chỉ dùng để dựng link `t.me` khi đăng Telegram |
| `VIDEO_REVIEW_STATE_DB` | `/data/video-reviews.db` | Tùy chọn, chỉ đọc: DB nhận xét frame để thêm câu tóm tắt vào tin `packaged` (T063 slice 3) khi có hàng trong cửa sổ của chính sự kiện đó; thiếu/hỏng thì bỏ câu (đọc WAL `mode=ro` có thể tạo `-wal`/`-shm` cạnh file, cần `/data` cho phép) |

Dùng lại **bot Ops** (`TELEGRAM_CHANNEL_BOT_TOKEN`) và `sendMessage`; mô-đun **chỉ gửi**,
không mở `getUpdates` thứ hai. Thiếu token/chat/topic hoặc cấu hình sai thì phần này tắt
bằng một dòng log, Ops vẫn chạy.

### Bot riêng cho từng nhân viên (T057, tùy chọn)

Ba Secret tùy chọn trong `ops.env` cho nhân viên tên và ảnh đại diện riêng:
`DEPARTMENT_BOT_TOKEN_COPYWRITER` (✍️ Copywriter), `DEPARTMENT_BOT_TOKEN_BRAND_GUARD`
(🛡️ Brand Guard), `DEPARTMENT_BOT_TOKEN_VIDEO_EDITOR` (🎬 Video Editor). Mỗi bot tạo bằng
BotFather `/newbot` và thêm vào group phòng ban với quyền gửi tin.

- Tin của vai trò có token do bot đó gửi, cùng chat, topic và `reply_to` (chuỗi vẫn nối
  vào tin gốc; Telegram nhận `reply_to` giữa các bot trong một chat). Tiền tố
  "emoji Vai trò: " bị bỏ vì tên và ảnh của bot đã cho biết ai nói: `✍️ Copywriter: Script
  ready…` thành `Script ready…`.
- Vai trò không có token, và mọi vai trò khác (Head of Department, 📦 Packaging,
  📌 Publisher): bot Ops gửi nguyên tin kèm tiền tố như trước.
- Bot nhân viên gửi lỗi (vd chưa vào group, HTTP 400/403) hoặc không trả `message_id`: bot
  Ops gửi lại đúng tin đó kèm tiền tố; log chỉ ghi vai trò và tên lớp lỗi, không ghi token,
  chat id hay nội dung. Bot Ops cũng lỗi thì lượt thử lại/backoff của người kể chuyện giữ
  nguyên như trên.
- Bot nhân viên **chỉ** gọi `sendMessage`: không `getUpdates`, không nhận callback, không
  duyệt hay đăng. Chỉ `department_narrator.py` đọc các tên `DEPARTMENT_BOT_TOKEN_*`.
- Giới hạn: bot nhân viên đã gửi nhưng mất phản hồi (timeout) thì bot Ops gửi thay, nên
  topic có thể có hai bản của một tin.

`services/ops/test_department_staff_bots.py` phủ: chọn bot theo vai trò, thiếu token thì
Publisher nói thay kèm tiền tố, bot lỗi 403 thì Publisher gửi thay và log không lộ token/chat
id/nội dung, bot nhân viên chỉ gọi `sendMessage` và trả lời đúng tin gốc, chỉ mô-đun người kể
chuyện đọc tên biến, và Secret được nối vào `ops.env.example`, `deploy.yml`,
`check-deploy-config.sh` dạng tùy chọn.

T055: đặt `TELEGRAM_SINGLE_TOPIC_THREAD_ID` (và tùy chọn `TELEGRAM_SINGLE_TOPIC_CHAT_ID`)
thì lời nhân viên đi vào topic chung; `DEPARTMENT_CHAT_TELEGRAM_*` được phép để trống.
Khi topic chung trùng topic duyệt, tin duyệt nối vào tin gốc của chuỗi video do mô-đun
này ghi (xem mục "Một topic").

Bật trên server: đặt `DEPARTMENT_CHAT_ENABLED`, chat id và thread id trong
`settings.env` (CI quản lý qua Variable cùng tên; `DEPARTMENT_CHAT_STATE_DB` để trống
dùng mặc định), thêm bot Ops vào group và quyền gửi vào topic, rồi deploy. Gói đang chạy giữa lúc bật chỉ
được kể từ sự kiện kế tiếp; muốn xem lại lịch sử thì đọc `ops_status timeline` hoặc thẻ.

### Chạy test

`services/ops/test_department_narrator.py` phủ: cấu hình mặc định tắt/thiếu biến, lọc tiêu
đề, trọn vòng đời job `new → … → queued → sent` với hàm gửi giả (đúng 9 tin, một chuỗi trả
lời), sự kiện lỗi/bị chặn, không gửi lại sau khởi động lại, transport lỗi chỉ thử lại có
giới hạn và **không đổi byte nào** của DB Dispatcher; link Telegram chỉ dùng `@username`;
bỏ qua tồn đọng cũ khi bật lại và gieo lại khi DB nguồn bị tạo lại; thứ tự theo
`content_id`; quét lỗi bằng con trỏ và kể lại lỗi lặp; lọc lý do bị chặn; gieo mốc chạy
trong thread. Slice 3 (T063) thêm: tin `packaged` có câu tóm tắt khi DB review có hàng
**trong cửa sổ của lần đóng gói đó**, hàng của lần đóng gói trước không bị gắn vào gói mới,
review chỉ được đọc cho sự kiện `packaged` (cache số liệu gói không mang câu tóm tắt),
câu giữ **nguyên từng byte** khi thiếu DB/hàng/hỏng/thiếu mô-đun `video_reviews`, danh
sách cảnh bị cắt còn 3, `review_skipped` thành câu bỏ qua kèm lý do, nhánh "Gói đã đổi"
không có câu này, và mã cảnh độc hại được làm sạch (bỏ URL/markup, gộp khoảng trắng) rồi
cắt còn 24 ký tự trước khi vào tin.
`test_telegram_channel.py` phủ `reply_to_message_id`/`allow_sending_without_reply`.

### Giới hạn

- Không phải mọi lần thử lại đều có thể đúng một tin: nếu Ops chết sau khi Telegram nhận
  nhưng trước khi ghi `sent_at`, lần chạy sau có thể gửi lặp một tin. Lỗi transport và
  khởi động lại bình thường không lặp.
- Tin chỉ là chữ; chưa gửi file/nút duyệt trong chuỗi (nút duyệt vẫn ở topic duyệt của
  T021/T056). Phase 02 gom topic và phase 03 bot riêng sẽ tái dùng mẫu câu này.
- Câu tóm tắt review frame nằm ở **topic phòng ban**, chưa nằm trong tin duyệt
  (`approvals.py`, PR #298). DB review đọc lỗi thì tin `packaged` trông như chưa có review
  và không có cảnh báo riêng — giống mọi lỗi đọc nguồn khác của người kể chuyện.
- Chưa có lệnh kể lại lịch sử hoặc tắt riêng một `content_id`; muốn dừng thì tắt
  `DEPARTMENT_CHAT_ENABLED`.

## Analyst và vòng tự học (`analyst/`)

Analyst (T023, thiết kế mục 8 và mục 9 Phase 4) đọc số liệu YouTube đã đăng, xếp hạng
tuần, tính tiến độ ngưỡng kiếm tiền và đề xuất bài học cho Giám đốc duyệt. Toàn bộ phần
số liệu chạy **bằng code**; chỉ phần đề xuất gọi một lần model `cheap` (`:free`). Analyst
**không** đăng bài, **không** tự sửa Channel Bible/Playbook: đề xuất chỉ đi vào báo cáo
tuần T022 và hai tệp JSON + văn bản để Giám đốc áp dụng qua PR.

Gói `analyst/` (thư viện chuẩn):

| Tệp | Trách nhiệm |
|---|---|
| `metrics.py` | YouTube Data API (`videos.list`, `channels.list`) và YouTube Analytics API (`reports.query`); transport tiêm được |
| `collector.py` | Chọn video `sent` từ DB hàng đợi, chọn checkpoint đến hạn, ghi snapshot idempotent |
| `store.py` | SQLite: video, snapshot theo checkpoint, snapshot kênh, kết quả đề xuất theo tuần |
| `scoring.py` | Điểm, top/bottom, tiến độ kiếm tiền — tất định |
| `proposals.py` | Gọi vai trò `cheap`, kiểm tra JSON, áp luật ≥ 3 video và một thay đổi/tuần |
| `weekly.py` | Dựng section báo cáo tuần, ghi tệp đề xuất, tái dùng kết quả trong tuần |
| `__main__.py` | CLI `collect` / `weekly` |

### Checkpoint và tính bền

- Mỗi video đã đăng được thu ở **24 h, 72 h, 7 ngày, 28 ngày** sau `published_at`
  (`Job.updated_at` của job `sent`, lấy từ DB hàng đợi Ops).
- Mỗi checkpoint ghi **đúng một lần** (khóa chính `platform + video_id + checkpoint`).
  Chạy lại, khởi động lại hay chạy tay nhiều lần không tạo bản trùng.
- Tiến trình tắt qua mốc rồi bật lại vẫn thu bù mọi checkpoint đã quá hạn nhưng chưa ghi;
  checkpoint chưa tới hạn không bị thu sớm.
- Mỗi video chỉ gọi API **một lần mỗi lượt chạy**, dùng chung cho mọi checkpoint đang đến
  hạn hoặc đang chờ dữ liệu.
- Lỗi tạm thời (mạng, 408/5xx) **không** ghi checkpoint; lần chạy sau thử lại. 429 dừng
  lượt chạy và thử lại sau. Không thử lại trong cùng lượt.
- **Chỉ 403 thiếu scope/quyền** (`error.errors[].reason` là `forbidden` hoặc
  `insufficientPermissions`) mới ghi `unavailable` cho đúng nhóm số liệu (statistics,
  analytics, CTR, revenue độc lập). 403 quota/rate limit là lỗi tạm thời và dừng lượt.
- **401** (token hết hạn/không hợp lệ) dừng lượt chạy, không đánh dấu checkpoint, và ghi
  trạng thái `token_expired` để báo cáo tuần nêu rõ. 400/404/410 ghi `unavailable`.
- Khi một nhóm số liệu ghi `unavailable`, `statistics_reason`/`analytics_reason` lưu lý do
  ngắn đã làm sạch (giai đoạn, mã HTTP, `error.errors[].reason` hoặc `not in response`);
  `scripts/server-analyst-check.sh` in lý do này. DB cũ được thêm cột khi mở, hàng cũ để trống.
- Analytics trả 200 nhưng **không có dòng dữ liệu**: ghi `pending` và thử lại ở lượt sau
  (dữ liệu Analytics trễ 24–72 h). Quá mốc checkpoint kế tiếp mà vẫn rỗng thì chốt
  `no_data` và không thử lại. Snapshot `pending` không được dùng để xếp hạng.
- `videos.list` cung cấp tiêu đề; nếu 403 thì tiêu đề để trống và có thể bổ sung ở
  checkpoint sau.
- OAuth: nếu có đủ `YOUTUBE_REFRESH_TOKEN`, `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`
  thì `collect` đổi refresh token thành access token **một lần mỗi lượt chạy** qua
  `https://oauth2.googleapis.com/token`. Không có refresh token thì dùng
  `YOUTUBE_ANALYST_ACCESS_TOKEN` tĩnh; 401 sẽ hiện `token_expired` trong báo cáo tuần.

Nguồn video: mọi DB trong `ANALYST_QUEUES` (cùng định dạng `OPS_REPORT_QUEUES`), job
`state='sent'`, có `remote_id` an toàn, tài khoản bắt đầu bằng `youtube` (ví dụ
`youtube-main`). DB được mở **chỉ đọc**; DB không tồn tại bị bỏ qua, không tự tạo.

### Điểm xếp hạng (tài liệu hoá)

```text
score = 0.7 × giữ chân (%) + min(lượt xem, 1.000) / 10
```

- Mỗi trường lấy từ **snapshot mới nhất có trường đó** (bỏ snapshot `pending`), nên một
  lần đọc mới nhưng rỗng không che số cũ. Snapshot 72 h thắng khi cùng thời điểm chụp.
  Giữ chân là `averageViewPercentage`; không có giữ chân thì chỉ dùng phần lượt xem.
- Video không có cả lượt xem lẫn giữ chân bị loại khỏi xếp hạng.
- Điểm ghi kèm `score_version` trong section và tệp JSON.
- Sắp xếp giảm dần; hòa điểm thì nhiều lượt xem hơn trước, rồi `video_id` tăng dần.
- Top 3 và bottom 3 **không trùng nhau**; tuần có ít hơn 6 video thì bottom ngắn hơn.
- Điểm tối đa 170. Đổi công thức thì tăng `SCORE_VERSION` trong `scoring.py`.

Tiến độ kiếm tiền dùng ngưỡng YouTube Partner Program: **1.000 người đăng ký** và
**4.000 giờ xem** (Analytics API, 365 ngày gần nhất). Số người đăng ký lấy từ
`channels.list`; giờ xem lấy từ báo cáo kênh. Thiếu một nguồn thì phần đó ghi "chưa có".

### Đề xuất và chống học sai

Model `cheap` chỉ nhận số liệu và tiêu đề trong một khối dữ liệu JSON đã escape
(`json_data_text`); tiêu đề là **dữ liệu**, không phải chỉ dẫn. Đầu ra phải là đúng một
object JSON theo schema; văn xuôi, JSON thừa trường hoặc bị điều khiển đều bị loại.

Luật áp **trong code**, không phụ thuộc model:

- Quy tắc chỉ thành `candidate` khi có **≥ 3 video** trong tuần làm bằng chứng; mã video
  lạ không được tính.
- Mỗi tuần tối đa **một** quy tắc được đánh dấu `to-test`; chọn tất định theo số bằng
  chứng rồi thứ tự chữ. Kết quả tuần được lưu SQLite nên chạy lại không đổi lựa chọn.
- Thay đổi `to-test` được **lưu thành một trial** với tuần đánh giá kế tiếp. Trong lúc
  trial còn hiệu lực (kể cả tuần đánh giá), không cấp `to-test` mới; đề xuất mới chỉ thành
  `candidate` và báo cáo nêu thay đổi đang thử.
- Tuần đề xuất lấy từ **mốc báo cáo tuần đã lên lịch** (slot của T022), không lấy giờ chạy
  thực tế, nên báo cáo gửi muộn không làm lệch tuần.
- `QuotaExhausted` (hết hạn mức `:free`): bỏ đề xuất, **số liệu vẫn vào báo cáo**.
- Đề xuất không sửa tệp. Kết quả ghi `YYYY-MM-DD-proposals.json` (máy đọc) và
  `YYYY-MM-DD-proposals.txt` (văn bản tiếng Việt cho Giám đốc) trong
  `ANALYST_PROPOSALS_DIR`; Giám đốc sửa Channel Bible/Playbook qua PR.

Ví dụ một vòng học hoàn chỉnh (số liệu minh hoạ, không phải số thật):

1. `collect` thu được 5 video có checkpoint 72 h. Điểm lần lượt 33,6 / 28,2 / 25,5 /
   15,4 / 8,4.
2. `weekly` chọn top 3 và bottom 2 (tuần chỉ có 5 video), báo tiến độ
   `250/1.000 người đăng ký (25,0%)`, `20/4.000 giờ xem (0,5%)`.
3. Model đề xuất “mở đầu bằng câu hỏi” với bằng chứng 3 video → thành 1 `to-test`.
4. Giám đốc đọc tệp `.txt`, duyệt bằng PR sửa mục 3/6 Channel Bible; lần chạy sau vẫn
   giữ đúng một thay đổi của tuần đó.
5. Sau 3 video mới, hiệu ứng được đối chiếu ở checkpoint 72 h; nếu không tốt hơn, quy tắc
   không được lặp lại — đây là lý do luật ≥ 3 video tồn tại.

### Cấu hình (biến môi trường)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `ANALYST_ENABLED` | trống = tắt | `1`/`true`/`yes`/`on` để báo cáo tuần có phần Analyst |
| `ANALYST_DB` | `/data/analyst.db` | SQLite của Analyst (volume `ops-data`) |
| `ANALYST_QUEUES` | `OPS_REPORT_QUEUES` rồi `ops=/data/ops.db` | `tên=đường_dẫn` DB hàng đợi, cách nhau dấu phẩy |
| `ANALYST_PROPOSALS_DIR` | cạnh `ANALYST_DB` (`/data/analyst-proposals`) | Nơi ghi JSON + `.txt` cho Giám đốc |
| `REPORT_TIMEZONE` | `Asia/Saigon` | Múi giờ tuần và tên tệp |
| `YOUTUBE_ANALYST_ACCESS_TOKEN` | — | **Tên** access token OAuth chỉ đọc, trong `ops.env` ngoài repo |
| `YOUTUBE_REFRESH_TOKEN`, `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` | — | Bộ refresh token (tùy chọn) để `collect` tự đổi access token mỗi lượt |
| `ANALYST_MONETARY_REVENUE` | trống = tắt | `1`/`true` để đọc `estimatedRevenue` (cần scope monetary) |
| `ANALYST_COMMENT_IDEAS_ENABLED` | trống = tắt | `1`/`true` để Ops chạy `comment-ideas` mỗi tuần ISO (cần `ANALYST_ENABLED`) |
| `ANALYST_COMMENT_IDEAS_FILE` | `/ops-status/kanban-comment-ideas.json` | Tệp ý tưởng cho kanban-mirror; trùng `KANBAN_COMMENT_IDEAS_FILE` |
| `ANALYST_COMMENT_IDEAS_MIN_REQUESTS` | `2` | Số bình luận khác nhau tối thiểu cho một chủ đề (số nguyên ≥ 1) |
| `OPENROUTER_API_KEY`, `MODEL_CHEAP` | — | Đề xuất dùng vai trò `cheap`, chỉ model `:free` |

Scope cần cho token: `https://www.googleapis.com/auth/youtube.readonly` và
`https://www.googleapis.com/auth/yt-analytics.readonly`. Doanh thu cần thêm
`https://www.googleapis.com/auth/yt-analytics-monetary.readonly`; mặc định **tắt** nên
`revenue_status` là `unavailable`. Không dùng token đăng bài. CTR dùng metric
`videoThumbnailImpressionsClickRate` của Analytics API; nếu scope/gói kênh không trả về thì
ghi `unavailable`, không giữ checkpoint vì đây là chỉ số phụ.

Phần Analyst trong báo cáo **tắt mặc định**. Bật `ANALYST_ENABLED=1` mà thiếu DB thì
section được bỏ qua; lỗi Analyst không chặn báo cáo Ops. Chạy lại trong cùng tuần không
gọi model lần hai và không đổi quy tắc `to-test`.

### CLI (chạy tay)

Từ `services/ops`:

```sh
python3 -m analyst collect             # thu checkpoint đã đến hạn
python3 -m analyst collect --dry-run   # xem số video/checkpoint, không mạng, không ghi
python3 -m analyst weekly              # in báo cáo tuần + ghi đề xuất
python3 -m analyst weekly --dry-run    # chỉ in số liệu, không gọi model, không ghi
python3 -m analyst comment-ideas            # ý tưởng thẻ Triage từ bình luận (T074)
python3 -m analyst comment-ideas --dry-run  # số video sẽ đọc, không mạng, không ghi
```

`collect --dry-run` không cần token, **không tạo/không sửa bất kỳ tệp DB nào** (chỉ mở
DB hiện có ở chế độ chỉ đọc). Mã thoát `0` thành công, `2` thiếu cấu hình/token/DB, `3`
(`comment-ideas`) lỗi tạm thời, chưa ghi tệp. Không lệnh nào in token, client secret hay
giá trị key.

Scheduling: checkpoint và mốc tuần tính trong code, không có vòng LLM. `collect` chạy được
từ cron trên máy chủ (ví dụ mỗi giờ); `weekly` không cần chạy tay nếu bật
`ANALYST_ENABLED` vì báo cáo tuần T022 gọi section này đúng mốc Chủ nhật.

### Ý tưởng thẻ từ bình luận (T074 bước 3)

`analyst/comments.py` đề xuất tối đa **3 thẻ Triage mỗi tuần** từ bình luận trên video của
chính kênh. Code tất định, không gọi LLM:

- Chọn tối đa 20 video YouTube đã đăng trong 28 ngày (cùng hàng đợi `ANALYST_QUEUES` mà
  `collect` đọc), gọi `commentThreads.list` một trang cho mỗi video (`part=snippet`,
  `videoId=…`, `textFormat=plainText`, `maxResults=100`). Không gọi theo kênh, không đọc dữ
  liệu kênh khác; chỉ đọc `textDisplay`, bỏ tên và kênh của người bình luận.
- Một danh sách mẫu cố định tìm yêu cầu chủ đề: tiếng Việt ("kể thêm về X", "làm video về
  X", "còn vụ X thì sao", "hóng video về X") và tiếng Anh ("tell us more about X", "do a
  video on X", "what about X", "can you cover X"). Chỉ giữ cụm chủ đề tối đa 8 từ / 60 ký tự,
  không chép nguyên bình luận.
- Bình luận là **dữ liệu**: đi qua bộ lọc injection/URL của `planner/trends.py`
  (`_quarantine_reason`, allowlist rỗng nên mọi URL bị cách ly). Bình luận bị cách ly chỉ được
  đếm, không lưu chữ.
- Chủ đề được gộp theo NFKC + casefold, đếm số bình luận khác nhau; cần ít nhất
  `ANALYST_COMMENT_IDEAS_MIN_REQUESTS` (mặc định 2), giữ 3 chủ đề nhiều yêu cầu nhất.
- Kết quả ghi nguyên tử vào `ANALYST_COMMENT_IDEAS_FILE` (JSON `version: 1`: `week` dạng
  `2026-W47` theo `REPORT_TIMEZONE`, `generated_at`, `ideas[{key, topic, requests, videos}]`,
  `counts` và `unavailable`). `key` là hash của chủ đề đã chuẩn hóa + tuần ISO. kanban-mirror
  đọc tệp này và tạo thẻ ở Triage (`services/kanban-mirror/README.md`); Giám đốc vẫn là người
  kéo thẻ sang Ready.
- Lịch: khi `ANALYST_ENABLED` và `ANALYST_COMMENT_IDEAS_ENABLED` cùng bật, thread
  `AnalystCollector` chạy `comment-ideas` sau `collect` nếu tệp chưa có kết quả của tuần ISO
  hiện tại, nên mỗi tuần gọi API tối đa một lần kể cả sau restart. Rollback: đặt Variable về
  `0`, không cần deploy code.
- Lỗi: 403 thiếu scope (`insufficientPermissions`, `ACCESS_TOKEN_SCOPE_INSUFFICIENT`), tài
  khoản bị khóa (`authenticatedUserAccountSuspended`) và 4xx lâu dài khác ghi tệp với
  `unavailable` là mã lý do của API và không có ý tưởng, nên tuần đó không gọi lại. Video tắt
  bình luận (`commentsDisabled`) hoặc không còn (`videoNotFound`, 404) bị bỏ qua. 401, quota,
  429, 5xx và lỗi mạng không ghi tệp; nhịp giờ sau thử lại. Log chỉ có số đếm và khóa, không
  có chữ chủ đề.
- Scope: refresh token hiện có `youtube.readonly` + `yt-analytics.readonly`. Gọi
  `commentThreads.list` bằng OAuth có thể cần `youtube.force-ssl`; nếu tệp báo
  `insufficientPermissions` hoặc `ACCESS_TOKEN_SCOPE_INSUFFICIENT`, Giám đốc cấp lại OAuth
  (một lần đồng ý) kèm `youtube.force-ssl` rồi cập nhật `YOUTUBE_REFRESH_TOKEN`
  (`docs/credentials.md`).

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

Test của `analyst/` không gọi mạng: checkpoint và khởi động lại (mỗi video một lời gọi),
403 thiếu scope so với 403 quota, 401/429/5xx, Analytics `pending` → `no_data`, OAuth
refresh, CTR/revenue, chọn snapshot mới nhất có từng trường, top/bottom, luật ≥ 3 video,
một thay đổi/tuần và trial đang thử, tuần theo slot báo cáo, prompt injection trong tiêu
đề, section tắt khi chưa cấu hình, token không xuất hiện trong `repr`/lỗi/log, và
`collect --dry-run` không sửa DB. `analyst/test_comments.py` thử mẫu tiếng Việt/Anh, không
chép nguyên bình luận hay tên người bình luận, cách ly injection/URL, trần 3 và ngưỡng tối
thiểu, 403 thiếu scope và 403 tài khoản bị khóa thành `unavailable`, lỗi tạm thời không ghi
tệp, và lịch tối đa một lần mỗi tuần.

### Điểm mở rộng và giới hạn

- **Meta** (Facebook/Instagram/Threads) và **X** chưa thuộc PR này. Điểm mở rộng ở
  `PLATFORM_CHECKPOINTS`/`platform_of_account` (`collector.py`). **X chỉ đọc một lần sau
  7 ngày** vì mỗi lần đọc đều tính phí (mục 8 thiết kế); khai báo sẵn `("7d",)`.
- Bình luận của khán giả chỉ dùng cho ý tưởng thẻ Triage (mục "Ý tưởng thẻ từ bình luận" ở trên); Analyst không trả lời
  hay kiểm duyệt bình luận.
- Bảng điểm nền tảng 4 tuần (mục 8) chưa làm; cần số liệu Meta/X trước.
- Image Ops chép gói `analyst/` (`services/ops/Dockerfile`). Khi `ANALYST_ENABLED` bật, Ops
  chạy `collect` **mỗi giờ** trong một thread nền (`reports.AnalystCollector`, gọi đúng
  `python3 -m analyst collect`), khởi động từ nhịp của bộ ghi thẻ "Nút thắt"; mỗi lúc chỉ
  một lượt, lỗi chỉ ghi một dòng log và thử lại sau một giờ. Kết quả từng lượt nằm trong log
  Ops (`Analyst: ...`) và bảng `collector_runs`; Server check `analyst` đọc lại số liệu.
- Bật trên server: `ANALYST_ENABLED=1`, `ANALYST_DB=/data/analyst.db` và `ANALYST_QUEUES`
  trỏ tới DB hàng đợi YouTube thật, lấy đúng đường dẫn trong `APPROVAL_TARGET_QUEUES` của
  server (server hiện dùng `youtube-main=/data/ops-youtube.db`; mặc định compose là
  `/data/youtube.db`). Token OAuth của YouTube cần thêm scope
  `yt-analytics.readonly` để có tỉ lệ xem và thời lượng xem; thiếu scope thì vẫn có views.
- Một tiến trình ghi SQLite (giả định Phase 3); chưa có khóa giữa nhiều tiến trình.
- API có quota; `collect` chỉ gọi khi có checkpoint đến hạn nên số request tỉ lệ với số
  video mới, không theo nhịp vòng lặp. Sau 401/quota/429, lượt chạy sau (cron) mới thử
  lại; không có vòng thử lại trong cùng lượt.
- `videos.list` chỉ trả số liệu **hiện tại**, và YouTube Analytics có độ trễ. Nếu collector
  chạy muộn qua mốc, checkpoint bù ghi số liệu hiện tại chứ không dựng lại được lịch sử.
  Chạy `collect` đều (cron mỗi giờ) để các mốc 72 h/7 d/28 d sát thời điểm.
- **Chi phí trên mỗi video** và **gợi ý video VN đáng làm bản EN** (mục 8 thiết kế) chưa
  làm: cần dữ liệu chi phí sản xuất và số liệu xem theo khu vực/ngôn ngữ; ghi thành
  follow-up, chưa có trong PR này.
- Nút duyệt Telegram (T021) chưa có; duyệt hiện qua PR.

## Planner: trend và kế hoạch tuần (`planner/`)

Planner chuẩn bị cho T020 / Phase 4 ("Hermes tự lập kế hoạch tuần, phát hiện trend") nhưng
toàn bộ phần tính toán chạy **bằng code tất định, không thêm vòng gọi LLM**:

1. Lấy ứng viên từ `content.sources` (Wikipedia/RSS) hoặc fixture JSON.
2. Lọc/cách ly nội dung không an toàn, khử trùng với kế hoạch gần đây.
3. Xoay khung Channel Bible cho N slot, chèn mục định kỳ thứ Sáu nếu Bible có.
4. Dựng thẻ Kanban theo `skills/truong-phong/mau-the-kanban.md`.
5. Chỉ khi người vận hành gọi `--apply`: tạo Issue trong repo nội dung qua GitHub REST.

Mặc định là **dry-run**: in kế hoạch, thẻ và tin nhắn sẵn sàng cho `#duyệt`, không ghi
GitHub, không gửi Telegram. Planner **không đăng bài**, không tự đặt `tt:ready`, không
sửa Channel Bible và chưa được nối vào `runner.py`/Dockerfile.

### An toàn dữ liệu trend

Nội dung bên ngoài là **dữ liệu, không phải chỉ dẫn**:

- Mọi trường được dùng ở đâu đó (**tiêu đề, tóm tắt, URL, nhà xuất bản, khung**) đều
  qua NFKC và bỏ ký tự zero-width/bidi; tiêu đề/tóm tắt/nhà xuất bản qua `strip_html` +
  `clean_text`, còn URL qua bộ parse riêng. Kiểm tra injection cũng giải mã percent-encoding
  để bắt dạng fullwidth/zero-width/`%40claude`.
- Ứng viên có cụm từ giống prompt injection (`ignore previous`, "bỏ qua hướng dẫn",
  "đăng ngay", `@claude`/`@codex`/`@kiro`, thẻ giả `</untrusted_data>`) hoặc URL ngoài
  danh sách tên miền cho phép bị **cách ly**: không vào kế hoạch/thẻ, chỉ ghi lý do chung.
- URL được parse bằng `urllib.parse` sau chuẩn hoá; từ chối userinfo (`@`), backslash,
  scheme không phải http(s), host rỗng và cổng sai. Token URL-like trong tiêu đề/tóm tắt
  (Markdown link, URL trần, `www.`, domain trần, dạng percent-encoded) cũng bị đối chiếu
  allowlist.
- Trong thẻ, tiêu đề/tóm tắt/URL trend nằm trong **khối mã** giữa
  `<!-- BẮT ĐẦU DỮ LIỆU TREND ... -->` và `<!-- KẾT THÚC DỮ LIỆU TREND -->`; backtick
  trong dữ liệu bị thay thế nên không thể đóng khối, và GitHub không phân tích mention,
  issue ref hay link bên trong code. Hàng rào `trend_in_data_block` so khớp **đúng từng
  dòng đã render**, không tìm chuỗi con của tiêu đề (tiêu đề ngắn như "Chuyện lạ" có thể
  trùng nhãn khung "Chuyện lạ có thật"). Tiêu đề Issue không chứa dữ liệu trend.
- Tin nhắn `#duyệt` chỉ đặt dữ liệu trend trong các dòng trích dẫn `>`, không ghép dữ
  liệu thô vào câu chỉ dẫn.
- Planner không nêu tên người thường, không kiểm chứng thay Brand Guard và không tự tạo
  tình tiết: chỉ chuyển tiếp các trường nguồn.

### Tuần, khung và mục định kỳ

- Tuần ISO theo `PLANNER_TIMEZONE` (mặc định `Asia/Saigon`), bắt đầu Thứ Hai; dùng chung
  `analyst.weekly.week_start_epoch` với báo cáo tuần T022. Báo cáo chạy muộn vẫn tính
  đúng tuần nếu nơi gọi truyền `report_slot`.
- Số slot mặc định 3, cấu hình 1–5; cách xếp ngày:
  `1 → Thứ Hai`, `2 → Thứ Ba/Thứ Sáu`, `3 → Thứ Hai/Thứ Tư/Thứ Sáu`,
  `4 → Thứ Hai/Thứ Ba/Thứ Năm/Thứ Sáu`, `5 → Thứ Hai–Thứ Sáu`.
- Khung xoay vòng theo thứ tự Bible, không lặp cùng khung 3 slot liên tiếp. Slot thứ Sáu
  được gắn mục định kỳ của Bible VN: **"Tội phạm ngớ ngẩn nhất tuần"**, kèm khung gợi ý
  `cu-lua`; khung kịch bản của slot vẫn theo vòng xoay chung.
- Mỗi slot có `frame`, `trend` (tiêu đề/nguồn), `budget_usd`, `dependencies`. Slot thiếu
  ứng viên vẫn được giữ và ghi cảnh báo để Giám đốc thấy tuần còn thiếu gì.

### Nguồn Channel Bible

- Planner đọc trực tiếp `templates/channel-bible.vn.md` của repo `hey-iam-ryan/marketing-code`
  — cùng file Hermes đọc, không còn bản sao trong repo nội dung cũ. Đường dẫn mặc định tính
  theo thư mục làm việc (`/app/templates/channel-bible.vn.md` trong container có mount) và
  tự thử thêm gốc repo khi chạy từ `services/ops`.
- `load_bible_profile` lấy `Phiên bản` ở bảng đầu file (hiện `1.1`), mã khung ở mục 6
  (xoay vòng theo đúng thứ tự trong bảng) và mục định kỳ ở mục 7. Từ khóa ghép trend không
  có trong Bible nên ở lại code (`FRAME_KEYWORDS`), được
  `scripts/test_bible_single_source.py` ràng buộc với file.
- Thiếu hoặc hỏng file: Planner fail closed, dùng `DEFAULT_BIBLE` và ghi đúng **một** cảnh
  báo chỉ nêu tên file; kế hoạch vẫn chạy. Khung mới trong Bible mà Planner chưa có từ khóa
  cũng được coi là file không đọc được.

### Label và trạng thái thẻ

Mỗi thẻ do Planner dựng có **đúng một** `tt:*`, **đúng một** `nv:*`, **đúng một**
`kenh:*`; hàm `validate_labels` kiểm tra bất biến này và `KanbanCard` từ chối thẻ sai.

- Planner luôn dùng `tt:inbox`: thẻ chờ Giám đốc duyệt kế hoạch tuần. Việc viết kịch bản
  không nằm trong cột tự quyết của `phan-quyen.md`, nên builder từ chối `tt:ready`.
- Nhân viên mặc định `nv:copywriter-vn` (bảng giao việc: kịch bản VN); kênh `kenh:vn`.
- `--apply` chỉ tạo Issue; **không** đổi trạng thái, không bình luận, không giao việc.
- Mỗi thân thẻ có marker ẩn `<!-- planner:WEEKKEY:slotN -->`. `--apply` đọc Issue đang mở
  trong repo trước khi tạo; marker đã có thì bỏ qua, nên chạy lại sau lỗi một phần không
  tạo trùng. Kết quả in `Đã tạo · Bỏ qua · Lỗi`; có lỗi thì thoát mã `1`.

### Cấu hình (biến môi trường)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `PLANNER_SLOTS` | `3` | Số slot mỗi tuần (1–5; nên dùng 3–5) |
| `PLANNER_TIMEZONE` | `REPORT_TIMEZONE` rồi `Asia/Saigon` | Múi giờ tính tuần ISO |
| `PLANNER_SLOT_BUDGET_USD` | `0` | Ngân sách ước tính mỗi slot (USD) |
| `PLANNER_REPO` | `hey-iam-ryan/marketing-code` | Repo chứa thẻ nội dung `owner/repo`; thẻ tạo ra có `loai:noi-dung` |
| `PLANNER_GITHUB_TOKEN` | — | **Tên** token trong `ops.env` ngoài repo, quyền 600; fine-grained chỉ `marketing-code`, Issues: Read and write, không Contents |
| `PLANNER_RSS_FEEDS` | `STORY_RSS_FEEDS` rồi danh sách mẫu của `content` | Feed RSS cho `--fetch` |
| `PLANNER_ALLOWED_DOMAINS` | `wikipedia.org`, `wikimedia.org`, `bbc.co.uk`, `bbc.com`, `theguardian.com`, `npr.org` | Tên miền được phép trong nguồn/nội dung trend; thêm feed riêng vào đây |
| `PLANNER_CANDIDATES` | trống | Tệp JSON ứng viên cho dry-run offline |

Không biến nào chứa bí mật; token chỉ được đọc theo tên và không vào log/`repr`.

### CLI (chạy tay)

Từ `services/ops`:

```sh
python3 -m planner --candidates candidates.json   # dry-run offline: in kế hoạch + thẻ
python3 -m planner --fetch                        # lấy trend trực tiếp rồi dry-run
python3 -m planner --apply                        # tạo Issue trong PLANNER_REPO (mặc định marketing-code)
```

- Dry-run mặc định **không gọi mạng**: cần `--candidates`/`PLANNER_CANDIDATES`, hoặc thêm
  `--fetch` để lấy nguồn. `--fetch` mới gọi `content.sources`; `--apply` gọi GitHub.
- `--recent recent.json` nhận danh sách tiêu đề/URL đã lên kế hoạch để khử trùng.
- `--slots N` ghi đè số slot của tuần.
- `--apply` từ chối (mã thoát khác 0) khi thiếu `PLANNER_GITHUB_TOKEN`, và không in giá trị
  token; `PLANNER_REPO` để trống thì dùng `hey-iam-ryan/marketing-code`. Repo đích phải đã có
  các label `tt:inbox`, `nv:copywriter-vn`, `kenh:vn`, `loai:noi-dung` (GitHub không tự tạo label).
- `--apply` idempotent theo marker tuần+slot; đọc tối đa 50 trang Issue mở (100 Issue/trang)
  trước khi tạo. Chạm giới hạn mà chưa kiểm tra xong thì dừng, không tạo mù.
- Mã thoát: `0` thành công, `2` thiếu/sai cấu hình hoặc tệp đầu vào, `1` lỗi khi tạo Issue
  hoặc có ít nhất một thẻ lỗi.
- Tin nhắn cho `#duyệt` được in ra nhưng **không** được gửi; T021 mới là phần nút duyệt.

Fixture JSON tối thiểu:

```json
[
  {"title": "Một vụ lừa đảo kỳ lạ", "summary": "Kẻ gian bị bắt.",
   "url": "https://en.wikipedia.org/wiki/Scam", "publisher": "Wikipedia", "score": 4}
]
```

`score` là tuỳ chọn (1–5) và chỉ dùng để ưu tiên; Planner không gọi model.

### Chạy test

Từ gốc repo:

```sh
python3 -m unittest discover -s services/ops/planner -t services/ops -p 'test_*.py'
```

Test không gọi mạng: bất biến label và mã `nv:` khớp `bang-giao-viec.md`, injection ở
mọi trường (kể cả nhà xuất bản/URL, fullwidth/zero-width/percent), URL userinfo/backslash/
Markdown/domain trần bị cách ly, khử trùng, xoay khung + mục thứ Sáu, tuần Chủ nhật/Thứ Hai
theo `Asia/Saigon`, hàng rào dữ liệu theo đúng dòng, code fence vô hiệu hoá backtick,
dry-run không gọi HTTP, `--apply` idempotent qua marker và thoát khác 0 khi lỗi một phần,
không in token.

### Giới hạn

- Chưa nối vào `runner.py`/Dockerfile; chạy tay như `content/`, không tự chạy định kỳ.
- Bible đọc từ một file `templates/channel-bible.vn.md`; từ khóa ghép trend vẫn ở code và
  bị test CI ràng buộc với mục 6 của file.
- Chưa có kho trạng thái/khử trùng tự động giữa các tuần; truyền `--recent` từ kế hoạch cũ.
  Idempotency của `--apply` chỉ dựa trên marker trong Issue **đang mở**; Issue đã đóng sẽ
  không được tính.
- Chỉ tạo thẻ kịch bản VN (`nv:copywriter-vn`), chưa có thẻ EN, caption, thumbnail.
- **Chờ T019 dry-run trước khi dùng `--apply` thật**; PR T020 chưa merge và chưa đăng gì.

## Telegram Channel và X Web Intent (`telegram_channel.py`, `x_intent.py`)

Phần đăng bài của T016. Chỉ dùng thư viện chuẩn; **không** đọc tệp key hay biến môi
trường, không gọi mạng khi test. Bot token và chat_id do nơi gọi truyền vào (Phase 3 lấy
từ `ops.env` ngoài repo, quyền 600). Token không xuất hiện trong `repr`, `str` hay thông
điệp lỗi: mọi chỗ bị thay bằng `<bot-token>`. `TelegramSender` dùng cùng quy ước để gửi
một tin nhắn chữ tới chat/topic (`message_thread_id`) — đường gửi của báo cáo định kỳ.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

35 test của T016 phủ: gửi đúng nội dung đã duyệt, đọc nội dung theo `content_id`, chặn
nội dung rỗng/quá dài trước khi gọi mạng, phân loại 429/5xx/mạng là lỗi tạm thời và
4xx/`ok=false` là lỗi hẳn, không lộ token trong lỗi, `find_by_key` mặc định `None` (có
thể truyền `lookup`), dựng link X giữ nguyên Unicode và ký tự đặc biệt, chặn quá 280
ký tự/rỗng/có link, và chạy trọn một job qua `OpsQueue`.

### Dùng thử

```python
import time
from ops_queue import OpsQueue
from telegram_channel import TelegramChannel
from x_intent import build_intent

queue = OpsQueue("ops.db")
queue.approve("content-1", "telegram-channel", approved_hash, run_at=time.time())

channel = TelegramChannel(
    bot_token=ops_env["TELEGRAM_CHANNEL_BOT_TOKEN"],
    chat_id="@kenh_thu_nghiem",
    load_text=lambda content_id: store.read(content_id)["text"],
)
queue.publish_due(time.time(), channel, store.current_hash)

link = build_intent("content-1", "Bản EN đã duyệt")
print(link.url)   # mở trong trình duyệt, Giám đốc đính kèm media rồi bấm đăng
```

### Hành vi

- **Telegram**: gọi `sendMessage` bằng JSON, gửi **chữ thuần** (không `parse_mode` nên
  nội dung không bị hiểu là HTML/Markdown), tắt xem trước link, tối đa 4096 ký tự.
  `message_id` trả về được lưu làm `remote_id`.
- **Phân loại lỗi**: 429, 5xx và lỗi mạng/`timeout` ⇒ `TransientError` (hàng đợi thử
  lại có backoff); 4xx còn lại, phản hồi `ok=false`, thiếu `message_id`, nội dung rỗng
  hoặc quá dài ⇒ `PermanentError` (dừng, giữ gói). Khi 429, thông điệp ghi `retry_after`
  nếu Telegram trả về.
- **X Web Intent**: dựng `https://x.com/intent/post?text=<đã mã hóa>` từ đúng nội dung
  đã duyệt. Giới hạn 280 ký tự theo trọng số X sau chuẩn hóa NFC, tính chuỗi emoji
  là 2. Đây là kiểm tra sớm: cờ quốc gia và chuỗi ZWJ không hợp lệ có thể được tính
  khác trên X; bộ đếm trong ô soạn X là kết quả cuối cùng. Nội dung có `http://`,
  `https://` hoặc `www.` bị chặn theo D12 (bài X không đặt
  link, link để ở bio). Không tự đính kèm media: người duyệt tự đính tệp rồi bấm đăng.

### Giới hạn còn lại

- **Chưa đăng thử lên channel thật** và chưa bấm thử link X thật trong repo này; cần bot
  token + channel thử nghiệm và một lượt duyệt của Giám đốc (tiêu chí T016 còn mở).
- Telegram Bot API **không có tra cứu theo khóa chống trùng**, nên `find_by_key` mặc định
  trả `None`. Tiến trình chết đúng lúc đang gửi có thể đăng lặp một bài; muốn chắc chắn
  thì truyền `lookup` đọc từ một chỉ mục do nơi gọi duy trì.
- Chỉ đăng **một tin chữ**; media, album và chủ đề (topic) chưa hỗ trợ. Tin dài hơn 4096
  ký tự bị chặn, không tự cắt.
- X: Giám đốc tự đính media và đăng; không hỗ trợ thread hay tự đăng qua API.

### X Web Intent trong runner

Khai `X_INTENT_TARGET` (mặc định `x`) trong `APPROVAL_TARGET_QUEUES` với DB riêng,
`APPROVAL_ENABLED=1`, `TELEGRAM_CHANNEL_BOT_TOKEN`, `APPROVAL_TELEGRAM_CHAT_ID` và
`APPROVAL_TELEGRAM_THREAD_ID` theo cấu hình duyệt; `PACKAGES_ROOT` trỏ tới kho gói.
Khi đủ cấu hình, runner gửi vào topic duyệt link soạn từ `captions/x.txt`, nội dung
xem trước và tên media tương đối trong manifest. Giám đốc tự đính media rồi bấm đăng;
bài X không đặt link. Khi có `PUBLISH_SLOTS_VN`, link được gửi đến đúng khung đã chọn;
không đặt lịch thì gửi ngay. Bấm 🛑 Hủy hẹn giờ trước khung để hủy job X đang chờ;
lưu trữ thẻ sau khi duyệt không tự hủy job, giống YouTube/Telegram. Thiếu cấu hình tắt binding X
và ghi một dòng log; các phần khác vẫn chạy. Nếu Ops dừng qua giờ đã hẹn, link X
sẽ được gửi bù khi Ops chạy lại. Bộ đếm là kiểm tra sớm và có thể khác twitter-text
với một số ký tự như U+24DC; bộ đếm trong ô soạn X là kết quả cuối cùng. Nếu cấu hình
sai khiến hàng đợi X dùng chung DB với Telegram Channel, binding Telegram cũng bị tắt.

Telegram không hỗ trợ tra cứu theo khóa: job bị ngắt giữa lúc gửi hoặc cần thử lại sẽ
fail closed, người vận hành kiểm tra topic trước khi xử lý thủ công. Việc bấm đăng trên
X vẫn do Giám đốc kiểm soát và không có cơ chế chống bấm hai lần. Tin gồm URL mã hóa,
xem trước và tên media phải vừa giới hạn 4096 đơn vị UTF-16 của Telegram; nếu vượt,
job `failed` và không gửi một phần, kể cả khi caption đạt giới hạn X. Lỗi ghi mã gói
và độ dài tin theo đơn vị UTF-16, không ghi nội dung.

## Đăng gói đã duyệt lên Telegram Channel (`runner.py`, T038)

Nền tảng đầu tiên nối vào vòng lặp Ops: một gói đã duyệt trong `OpsQueue` đi trọn tới
`sent` mà không có đường nào khác gọi publisher. `build_telegram_channel()` dựng **một**
binding `(OpsQueue, TelegramChannel, current_hash_of)` và `main()` truyền binding đó vào
`run_loop`; không đủ cấu hình thì không có binding và Ops vẫn chạy heartbeat, báo cáo,
duyệt và Dispatcher.

- **Dùng chung hàng đợi với phần duyệt**: binding lấy đúng đối tượng `OpsQueue` mà
  `build_approvals()` mở cho tài khoản đích, không mở kết nối thứ hai trên cùng DB. Nhờ
  vậy job do nút ✅ xếp hàng cũng chính là job `publish_due` nhìn thấy.
- **`load_text`**: đọc thẳng `<PACKAGES_ROOT>/<content_id>/captions/telegram.txt` do
  `content.run_package` ghi (Ops không import `content.captions`). Sai `content_id`,
  thiếu file, symlink/thoát kho gói, không phải UTF-8 hoặc rỗng đều ném
  `PermanentError`: job `failed`, không gọi Telegram, không bao giờ đăng tin rỗng.
- **`current_hash_of`**: `package.current_hash_of(content_id, PACKAGES_ROOT)`, tức
  `package_hash` tính lại từ file thật; gói đổi sau khi duyệt thì job `failed` và không
  gọi mạng (kiểm tra hash lần hai của `publish_due`).
- **Khởi động lại (at-most-once, fail closed)**: job còn `sending` được
  `recover_inflight` hỏi `find_by_key` trước. Telegram Bot API không tra cứu được theo
  khóa, nên **production không truyền `lookup`**: binding gắn lookup mặc định ném
  `PermanentError`, `recover_inflight` đánh job `failed` và **không** tự đăng lại. Người
  vận hành kiểm tra kênh và đăng tay nếu cần. Truyền `lookup(key) -> message_id | None`
  thật (chỉ mục do nơi gọi duy trì) thì job tự về `sent` khi bài đã có; test
  `test_restart_while_sending_without_lookup_fails_closed` và
  `test_restart_while_sending_with_lookup_does_not_post_twice` chứng minh cả hai đường.

### Cấu hình (biến môi trường)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `TELEGRAM_CHANNEL_BOT_TOKEN` | — | Bot của Ops trong `secrets/ops.env`; bắt buộc để đăng |
| `TELEGRAM_CHANNEL_CHAT_ID` | — | Kênh đích (`@kenh_thu_nghiem` hoặc ID số `-100…`); không bí mật, bắt buộc để đăng |
| `TELEGRAM_CHANNEL_TARGET` | `telegram-channel` | Tên tài khoản đích trong `APPROVAL_TARGET_QUEUES` dùng để đăng lên kênh này |
| `APPROVAL_ENABLED` | trống = tắt | Cần bật để có hàng đợi dùng chung với nút ✅ |
| `APPROVAL_TARGET_QUEUES` | `telegram-channel=/data/ops.db` | Nguồn của hàng đợi Telegram; DB này chỉ được chứa tài khoản Telegram |
| `PACKAGES_ROOT` | `/packages` | Kho gói chứa `<content_id>/captions/telegram.txt` |

Thiếu `TELEGRAM_CHANNEL_BOT_TOKEN` hoặc `TELEGRAM_CHANNEL_CHAT_ID`, thiếu phần duyệt,
hoặc `TELEGRAM_CHANNEL_TARGET` không có trong `APPROVAL_TARGET_QUEUES`: Ops ghi **một
dòng log** chỉ nêu **tên biến** thiếu/không khớp (không có token, không có giá trị) và
chạy tiếp. Log lúc khởi động ghi rõ đã gắn Telegram Channel hay chưa.

### Chạy thử trên kênh thử

1. Tạo một **kênh Telegram riêng để thử** (không dùng kênh thật), thêm bot của Ops làm
   admin có quyền đăng bài.
2. Trong `shared/settings.env`: đặt `TELEGRAM_CHANNEL_CHAT_ID=@kenh_thu_nghiem` (hoặc ID
   số của kênh), `TELEGRAM_CHANNEL_TARGET=telegram-channel`, `APPROVAL_ENABLED=1`,
   `APPROVAL_TARGET_QUEUES=telegram-channel=/data/ops.db,youtube-main=/data/ops-youtube.db` (đủ hai đích
   mặc định của brief), `PACKAGES_ROOT=/packages`.
   Trong `shared/secrets/ops.env` (quyền 600): đặt `TELEGRAM_CHANNEL_BOT_TOKEN`. Chỉ
   ghi **tên** key vào Issue/chat/log, không dán giá trị.
3. Có một gói thật trong `PACKAGES_ROOT` với `captions/telegram.txt` (ví dụ
   `python3 -m content.run_package --package <content_id> --root <PACKAGES_ROOT>`) và
   duyệt gói bằng nút ✅ như bình thường — không gọi publisher từ tay.
4. Khởi động lại Ops và xem log: dòng "Ops bắt đầu; đã gắn Telegram Channel qua tài
   khoản telegram-channel" (không có token). Kiểm tra kênh thử có **đúng một** tin, rồi
   `OpsQueue.get(<content_id>, telegram-channel)` cho `state=sent` và `remote_id` là
   `message_id`.
5. Xóa tin trên kênh thử sau khi xác minh. Rollback: xóa `TELEGRAM_CHANNEL_CHAT_ID` rồi
   khởi động lại — Ops không gắn binding, job đã duyệt nằm nguyên trong hàng đợi.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

`test_runner_telegram.py` (19 test, transport giả, SQLite/temp dir) phủ: đủ cấu hình →
đúng một binding dùng lại `OpsQueue` của phần duyệt; thiếu token/chat id → không binding
+ đúng một dòng log + `main` vẫn gọi vòng lặp; job đã duyệt đăng đúng một lần; hash gói
lệch → `failed` và transport không được gọi; caption thật do `package.py` dựng, hash tính
từ file thật; thiếu/rỗng/hỏng UTF-8/symlink/sai `content_id` → `PermanentError`; khởi
động lại khi `sending` không có lookup → `failed`, không đăng lại; có `lookup` thật →
`sent`, không đăng lại; token không xuất hiện trong log.

### Giới hạn còn lại

- **Chỉ chữ**: chưa gửi media/album, chưa hỗ trợ topic; caption dài quá 4096 đơn vị
  UTF-16 bị `TelegramChannel` chặn (job `failed`), không tự cắt.
- **Một hàng đợi một nền tảng**: `publish_due` không lọc theo tài khoản, nên DB gắn
  Telegram chỉ được chứa tài khoản Telegram. YouTube đã gắn vào vòng lặp ở T053 (binding
  thứ hai, DB riêng); X Web Intent cũng dùng DB riêng. Facebook Page (T015) chưa gắn.
- **Không tra cứu được, nên fail closed**: Telegram Bot API không có khóa tra cứu. Job
  còn `sending` sau khi tiến trình chết giữa lúc gửi bị đánh `failed` (không tự đăng lại);
  người vận hành kiểm tra kênh và đăng tay nếu cần. Vì cùng lý do, một job đã lỗi tạm
  thời cũng **không tự thử lại** khi chưa có `lookup` thật — `publish_due` hỏi khóa trước
  khi thử lại và dừng hẳn thay vì có thể đăng trùng. Muốn tự động: truyền `lookup`.
- **Chưa đăng thử lên kênh thật trong repo này**; cần kênh thử + bot token + một lượt
  duyệt của Giám đốc. Gói không có `captions/telegram.txt` (ví dụ gói chỉ có text và
  chưa chạy `content.run_package`) sẽ `failed` thay vì đăng nội dung khác.

## Đăng gói đã duyệt lên YouTube (`runner.py`, T053)

Nền tảng thứ hai nối vào vòng lặp Ops (sau Telegram Channel ở T038): một gói đã duyệt có
đích `youtube-*` đi trọn tới `sent`, không có đường nào khác gọi publisher.
`build_youtube_channel()` dựng thêm **một** binding `(OpsQueue, _RefreshingYoutube,
current_hash_of)` và `main()` truyền cả hai binding vào `run_loop`; thiếu cấu hình thì
không có binding YouTube và Ops vẫn chạy heartbeat, báo cáo, duyệt, Dispatcher và Telegram.

**Scope OAuth phải cấp trong MỘT lần đồng ý**: `youtube.upload` (đăng video) +
`youtube.readonly` (cho `search.list`/`videos.list` của `find_by_key`; cũng là scope
Analyst cần) + `yt-analytics.readonly` (Analyst). `youtube.force-ssl` thay được
`youtube.upload` + `youtube.readonly`. Chỉ `youtube.upload` là **không đủ**: YouTube từ
chối `search.list`/`videos.list` với lỗi 403 `insufficientPermissions`, nên
`recover_inflight` không đối chiếu được và cơ chế chống đăng trùng thành vô dụng — một lần
tiến trình chết giữa upload sẽ dẫn tới video thứ hai. Vì `YOUTUBE_REFRESH_TOKEN` dùng chung
với Analyst, hãy cấp đủ cả ba scope trong cùng một consent (chi tiết:
`docs/credentials.md`). **T075 cần thêm `youtube.force-ssl`** (hoặc `youtube`) cho
`videos.delete`: `youtube.upload` + `youtube.readonly` không xóa được video đã hẹn, và
Ops sẽ báo đúng là không xóa được thay vì coi như đã hủy.

- **Dùng chung hàng đợi với phần duyệt**: binding lấy đúng đối tượng `OpsQueue` mà
  `build_approvals()` mở cho tài khoản đích, không mở kết nối thứ hai trên cùng DB.
- **Một DB một nền tảng**: `publish_due` không lọc job theo tài khoản, nên binding
  **từ chối** khi DB của `YOUTUBE_TARGET` trùng DB của **bất kỳ** tài khoản nào khác trong
  `APPROVAL_TARGET_QUEUES` (so đường dẫn thật; log nêu tên các tài khoản trùng) — nếu
  không, job của tài khoản này bị đẩy qua client của tài khoản kia, có khi đăng cùng một
  gói hai lần dưới hai khóa. Vì vậy `APPROVAL_TARGET_QUEUES` phải khai DB riêng, ví dụ
  `telegram-channel=/data/ops.db,youtube-main=/data/youtube.db`.
- **`load_video`**: đọc `<PACKAGES_ROOT>/<content_id>/video.mp4` **và**
  `captions/youtube.txt`, cả hai đều phải được khai trong `manifest.files` (tiêu đề/mô tả
  trở thành nội dung công khai nên phải nằm trong `package_hash`); **dòng đầu** của caption
  là tiêu đề, phần còn lại (đã cắt khoảng trắng) là mô tả, hashtag nằm trong mô tả. Nhãn AI
  lấy từ `manifest.ai_disclosure`: `synthetic_voice` **hoặc** `synthetic_images` bật
  `containsSyntheticMedia` cho **video đó**. Sai `content_id`, manifest thiếu/sai, một
  trong hai tệp không được khai, caption/video thiếu, symlink, thoát kho gói, hỏng UTF-8,
  rỗng, thiếu tiêu đề hoặc caption đã chứa dấu khóa `[ops-key:` đều ném `PermanentError`:
  job `failed`, không gọi mạng, không bao giờ tải một video rỗng.
- **Access token tự làm mới**: `YoutubeChannel` nhận token tĩnh, nên binding bọc trong
  `_RefreshingYoutube`: mỗi lượt `find_by_key`/`publish` lấy access token từ
  `_YoutubeTokens`, cache tới `expires_in - 300` giây rồi làm mới bằng refresh token qua
  helper dùng chung `oauth_refresh.refresh_access_token()` (Analyst dùng đúng helper này).
  Lỗi mạng, 408/429/5xx là `TransientError` (job thử lại theo backoff); 400/401
  `invalid_grant` và phản hồi sai là `PermanentError` (job dừng, cần cấp lại quyền).
  Token, client secret và refresh token không vào `repr`/`str`/log/`last_error`.
- **HTTP 401 của API**: token có thể bị thu hồi hoặc hết hạn sớm hơn `expires_in`; binding
  bỏ token đã cache, làm mới rồi thử lại **đúng một** lần. 401 thứ hai vẫn là lỗi hẳn
  (job `failed`). Lỗi 401 của chính token endpoint không thuộc đường này.
- **`current_hash_of`**: `package.current_hash_of(content_id, PACKAGES_ROOT)`, tức
  `package_hash` tính lại từ file thật (kể cả `video.mp4`); gói đổi sau khi duyệt thì job
  `failed` và không gọi mạng.
- **`find_by_key` thật, có giãn nhịp**: dùng `YoutubeChannel.find_by_key` (`search.list` +
  `videos.list`, dấu `[ops-key: …]`) nên job còn `sending` sau khi tiến trình chết được
  `recover_inflight` đối chiếu và **không** tải lên lần hai khi video đã có. Vì
  `search.list` chỉ có 100 lượt/ngày còn `recover_inflight` hỏi lại mỗi vòng 10 giây,
  cùng một khóa chỉ được tra mỗi 300 giây; sớm hơn thì binding ném `TransientError` mà
  **không** gọi API, job giữ nguyên trạng thái cho lần sau.
- **Lỗi token khi tra cứu là lỗi tạm thời**: nếu không lấy được access token trong
  `find_by_key`, chưa biết video có tồn tại hay không nên job **không** bị đánh `failed`
  (giữ `sending`/`queued`). Khi đăng thì giữ nguyên phân loại: lỗi hẳn dừng job.
- **Heartbeat trong lúc tải video**: `run_loop` chỉ touch heartbeat mỗi vòng lặp, còn
  healthcheck của compose đòi tuổi < 45 giây. Trong mỗi lời gọi YouTube, binding chạy một
  thread daemon touch lại file mỗi 10 giây và dừng ở `finally`; sau 900 giây liên tục
  (trần busy) thread tự dừng để một lời gọi treo thật vẫn làm container `unhealthy`.
  Nhờ vậy upload dài không còn báo unhealthy giữa mỗi lần đăng.

### Cấu hình (biến môi trường)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `YOUTUBE_CLIENT_ID` | — | OAuth client của Google Cloud (bí mật, `secrets/ops.env`); bắt buộc để đăng |
| `YOUTUBE_CLIENT_SECRET` | — | Client secret (bí mật, `secrets/ops.env`); bắt buộc để đăng |
| `YOUTUBE_REFRESH_TOKEN` | — | Refresh token cấp trong **một lần đồng ý**: `youtube.upload` + `youtube.readonly` (+ `yt-analytics.readonly`) (bí mật); bắt buộc để đăng |
| `YOUTUBE_TARGET` | `youtube-main` | Tên tài khoản đích trong `APPROVAL_TARGET_QUEUES` dùng để đăng video |
| `YOUTUBE_PRIVACY_STATUS` | `private` | `private`/`unlisted`/`public`; giá trị khác thì tắt binding |
| `YOUTUBE_ALLOW_PUBLIC` | trống = không | `1`/`true`/`yes`/`on` mới cho phép `public` (POC T004 chưa có kết luận) |
| `YOUTUBE_MAX_UPLOAD_BYTES` | `134217728` (128 MiB) | Trần dung lượng video một lần đọc vào RAM; số nguyên dương, sai thì tắt binding |
| `YOUTUBE_UPLOAD_TIMEOUT_SECONDS` | `120` | Timeout mỗi thao tác mạng với YouTube (giây); số dương, sai thì tắt binding |
| `APPROVAL_ENABLED` | trống = tắt | Cần bật để có hàng đợi dùng chung với nút ✅ |
| `APPROVAL_TARGET_QUEUES` | `telegram-channel=/data/ops.db,youtube-main=/data/youtube.db` | Nguồn của hàng đợi YouTube; DB của nó phải **khác** DB của mọi tài khoản khác |
| `PACKAGES_ROOT` | `/packages` | Kho gói chứa `<content_id>/video.mp4` và `captions/youtube.txt` |

Thiếu bất kỳ bí mật nào, thiếu phần duyệt, `YOUTUBE_TARGET` không có trong
`APPROVAL_TARGET_QUEUES`, DB trùng DB của tài khoản khác, `YOUTUBE_PRIVACY_STATUS` sai,
`public` khi chưa bật `YOUTUBE_ALLOW_PUBLIC`, hoặc `YOUTUBE_MAX_UPLOAD_BYTES` /
`YOUTUBE_UPLOAD_TIMEOUT_SECONDS` không phải số dương: Ops ghi **một dòng log** chỉ nêu
**tên biến** (không có token/giá trị) và chạy tiếp. Dòng log khởi động liệt kê các nền
tảng đã gắn, ví dụ "Ops bắt đầu; đã gắn Telegram Channel qua tài khoản telegram-channel và
YouTube qua tài khoản youtube-main".

### Hẹn giờ đăng bằng `status.publishAt` (T075)

Bật bằng `PUBLISH_SLOTS_VN` (ví dụ `mon-sun:11:30,19:30`); để trống thì Publisher giữ
nguyên hành vi cũ: duyệt xong là tải lên và video lên ngay theo `YOUTUBE_PRIVACY_STATUS`.

- **Chọn khung giờ** (`publish_slots.py`): chỉ chọn khung còn cách hiện tại ít nhất 15
  phút (đủ thời gian tải lên; YouTube đòi `publishAt` ở tương lai), bỏ qua khung đã có
  job khác chiếm và khung cách **mọi** video vừa đăng/hẹn trong 3 giờ qua dưới 3 giờ —
  kể cả video **đăng ngay** (không có `publish_at`) vừa lên. Vì vậy trần mỗi ngày bằng
  số khung **dùng được** sau luật 3 giờ, không phải một con số cứng: khai hai khung sát
  nhau thì chỉ khung đầu dùng được, phần còn lại dồn sang ngày sau. Hết 7 ngày mà không
  còn khung thì lần bấm ✅ **không** xếp hàng và trả lời rõ: yêu cầu vẫn `pending`, không
  bao giờ đăng ngay để thay cho lịch đã hứa.
- **Quy đổi giờ**: khung đọc theo `PUBLISH_TIMEZONE_VN` (mặc định `Asia/Saigon`) rồi gửi
  `status.publishAt` dạng RFC 3339 UTC (`2026-11-19T12:30:00Z` cho 19:30 giờ VN). Sai cú
  pháp, sai múi giờ hoặc giờ không hợp lệ làm `approval_settings_from_env()` ném
  `ValueError`: phần duyệt tắt hẳn thay vì lặng lẽ đăng ngay.
- **Payload**: `OpsQueue.approve(..., publish_at=<epoch>)` giữ thêm cột `publish_at`;
  `publish_due` gửi `payload["publish_at"]`. Client YouTube đặt
  `status.privacyStatus=private` **và** `status.publishAt` — hẹn giờ luôn là video riêng
  tư, YouTube tự công khai đúng mốc, nên access token hết hạn trước giờ đăng không ảnh
  hưởng gì (không có lời gọi nào lúc đó). Thiếu/sai dạng `publishAt` là `PermanentError`
  trước khi gọi mạng.
- **Job lỡ khung**: nếu tới lượt tải lên mà khung đã qua **hoặc còn dưới 15 phút** (Ops
  tắt giữa chừng, lỗi tạm thời được thử lại muộn), `_publish_at_for_delivery` dời job
  sang khung trống kế tiếp, ghi mốc mới vào DB rồi mới tải lên — không đăng ngay và không
  để YouTube từ chối `publishAt` đã qua/quá sát.
- **Tin duyệt**: tin yêu cầu có dòng `Lên lúc: 19:30 thứ Năm 19/11 (giờ VN)` (dự kiến, tính
  lúc gửi); sau khi duyệt, dòng trạng thái thêm `· Lên lúc …` với khung **thật** đã xếp,
  cho cả duyệt tay và tự duyệt. Lời báo link của gói tự duyệt ghi thêm
  `— hẹn lên lúc …` khi video chưa tới giờ.
- **Nút 🛑 Hủy hẹn giờ**: tin duyệt còn nút một dòng `🛑 Hủy hẹn giờ` trong suốt thời
  gian job đang chờ/hẹn giờ. **Chỉ `TELEGRAM_OWNER_ID`** bấm được (người trong
  `APPROVAL_APPROVER_IDS` vẫn ❌ được nhưng không thấy nút này tác dụng), và callback phải
  đến từ đúng tin duyệt trong đúng chat/topic. Nút còn tác dụng cả khi job mới `queued`
  (hủy cục bộ, chưa có video trên kênh) lẫn khi đã `sent` (xóa video trên YouTube). Nó
  biến mất sau khi hủy, khi video đã tới giờ đăng (nhịp quét gỡ bằng
  `editMessageReplyMarkup`, mốc lưu ở `cancel_button_until` nên khởi động lại vẫn gỡ
  đúng), hoặc khi không còn khung hẹn. Nút **chỉ** hủy job có `publish_at` (đã hẹn
  giờ); job đăng ngay không bao giờ bị nút này hủy, kể cả trong gói nhiều đích. Kết quả
  hỗn hợp được báo đủ: phần đã hủy vẫn ghi sổ và đổi dòng trạng thái (`(một phần)`), phần
  đã đăng/không xóa được nêu riêng — nhánh "đã đăng" không che mất lần xóa thành công.
- **Hủy trước giờ đăng**: nút 🛑, ❌ trên một yêu cầu đã tự duyệt, và **thu hồi tay** của
  Giám đốc đều đi qua `OpsQueue.cancel_scheduled()`: `DELETE /youtube/v3/videos` xóa video
  đã hẹn, chỉ khi nền tảng trả về bình thường (404 = đã không còn) job mới sang `cancelled`
  và một dòng được ghi vào `scheduled_cancellations` trong DB hàng đợi (append-only:
  content, account, video id, publish_at, lúc hủy, lý do; mỗi video tối đa một dòng kể cả
  khi bấm hai lần). Sát giờ hơn **5 phút** thì không xóa (video có thể đã lên).
  **Ủy quyền hết hạn thì KHÔNG xóa và KHÔNG hủy job hẹn giờ** (kể cả job còn `queued`,
  chưa tải lên): video đã duyệt vẫn lên đúng giờ và yêu cầu được đóng (`settle`) để bước
  quét thôi đọc lại mỗi nhịp; chỉ thu hồi tay mới xóa. Việc xóa chạy **ngoài**
  `_delegation_lock` (quét trong khóa, gọi mạng ngoài khóa, ghi sổ trong giao dịch ngắn;
  cả lời sửa dòng trạng thái cũng chỉ chạy sau khi nhả khóa) và có timeout riêng **15
  giây**, không dùng `YOUTUBE_UPLOAD_TIMEOUT_SECONDS`. Thu hồi sau khi yêu cầu đã đóng
  (`settled_at`,
  đã báo link) vẫn xóa được vì bước quét gồm yêu cầu đã đóng còn job hẹn giờ tương lai.
  Không bao giờ đánh dấu đã hủy khi video còn trên kênh.
- **Quyền OAuth cho việc hủy**: `videos.delete` cần scope **`youtube.force-ssl`** (hoặc
  `youtube`), thay cho `youtube.upload` + `youtube.readonly`; hai scope cũ **không đủ**.
  Thiếu scope thì lời gọi xóa là `PermanentError` và Ops trả lời trung thực: "Không xóa
  được video đã hẹn … video vẫn lên lúc HH:MM — cần scope youtube.force-ssl (hoặc youtube)
  cho videos.delete", nút 🛑 giữ nguyên để Giám đốc thử lại sau khi cấp scope.
- **Không đổi luồng duyệt**: vẫn chỉ Ops xếp hàng sau khi Giám đốc bấm ✅ hoặc ủy quyền hợp
  lệ; AI và Hermes không có đường nào đặt `publish_at`.
- **Triển khai**: đặt `PUBLISH_SLOTS_VN`/`PUBLISH_TIMEZONE_VN` trong `shared/settings.env`
  trên server rồi khởi động lại Ops (compose truyền hai biến với mặc định rỗng). Một giá
  trị sai làm **phần duyệt tắt hẳn** (fail closed): log có dòng "Duyệt Telegram tắt" và
  không có nút duyệt nào; sửa biến rồi khởi động lại. Rollback: bỏ `PUBLISH_SLOTS_VN` để
  quay về đăng ngay.
- **Giới hạn**: chỉ YouTube (Facebook hẹn giờ, nút "Đổi giờ", khung 21:00 và đề xuất khung
  của Analyst để sau). `/pause` hủy mọi job `queued` — job đã hẹn nhưng chưa tải lên cũng
  bị hủy và phải duyệt lại; video đã hẹn trên YouTube vẫn nằm trên kênh và phải xóa trong
  YouTube Studio nếu không dùng nút 🛑/❌/thu hồi ủy quyền. Lưu trữ thẻ trên board Kanban
  chưa nối vào đường hủy (việc tiếp theo).

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

`test_publish_slots.py` (30 test) phủ cú pháp lịch (khoảng thứ vòng qua Chủ Nhật, giờ
sai, trùng giờ, múi giờ lạ), chọn khung (khung đã qua, khung sát giờ, trần mỗi ngày,
khoảng cách tối thiểu, hết tầm nhìn), quy đổi RFC 3339 UTC và câu giờ tiếng Việt; phần
hẹn giờ trong `test_ops_queue.py`/`test_approvals.py`/`test_runner_youtube.py` phủ job
mang `publish_at`, dời khung khi lỡ giờ, hủy trước giờ (xóa video + sổ), sát giờ, lỗi
xóa, 401 khi xóa và "không đặt `PUBLISH_SLOTS_VN` thì đăng ngay như cũ".

`test_runner_youtube.py` (66 test, transport + đồng hồ giả, SQLite/temp dir) phủ: đủ cấu
hình → binding YouTube dùng lại `OpsQueue` của phần duyệt và `main` gắn **hai** binding
(đúng đường dẫn heartbeat); thiếu từng bí mật/thiếu hàng đợi/trùng DB của **bất kỳ** tài
khoản khác/`public` khi chưa cho phép/privacy sai/hai giới hạn sai → không binding + đúng
một dòng log; token cache tới `expires_in - 300`, thiếu `expires_in` thì làm mới mỗi lần,
429/5xx/mạng → `TransientError`, 400/401 → `PermanentError`, token không lộ trong
`str`/`repr`/log/`last_error`; 401 của API → bỏ cache, làm mới, thử lại một lần, 401 thứ
hai → `failed` (kèm test khóa định dạng thông điệp 401 của `YoutubeChannel`); tra cứu
cùng khóa bị giãn 300 giây và lỗi token khi tra cứu là `TransientError`; heartbeat được
touch trong lúc gọi chậm và **thôi** touch sau khi gọi xong/treo quá trần; trần dung lượng
và timeout từ env đi vào client; đọc `video.mp4` + caption thật (tiêu đề/mô tả/nhãn AI,
thiếu file, không khai trong manifest, caption chứa `[ops-key:`, symlink file **và** thư
mục, rỗng, hỏng UTF-8, sai `content_id`); đăng qua wrapper gửi đúng `privacyStatus`,
`containsSyntheticMedia`, `Authorization: Bearer` và byte video; lỗi làm mới token giữ job
`queued` để thử lại; và job `sending` sau khi "chết" giữa upload được đối chiếu thấy video
đã đăng → `sent` **không** mở phiên tải lên lần hai. `test_oauth_refresh.py` (6 test) phủ
phân loại lỗi của helper dùng chung, kể cả mã HTTP không phải số.

### Giới hạn còn lại

- **Chưa đăng thật lên YouTube trong repo này**: cần refresh token có scope
  `youtube.upload` + `youtube.readonly` (+ `yt-analytics.readonly` nếu dùng Analyst),
  project Google Cloud bật YouTube Data API v3 và một gói thật; đây là việc kiểm trên
  server, không phải test cục bộ.
- **Chưa có nhãn AI mức kênh**: `containsSyntheticMedia` chỉ đi theo từng video từ
  manifest; kênh không có cờ mặc định (giữ tương thích `YoutubeChannel`).
- **Mặc định không công khai**: `public` chỉ khi `YOUTUBE_ALLOW_PUBLIC=1`; POC T004 (Q5)
  vẫn chưa có kết luận về video từ project chưa audit.
- **`find_by_key` phụ thuộc chỉ mục tìm kiếm của YouTube** (độ trễ vài phút), nên một
  video vừa tải lên có thể chưa được thấy ngay; khi đó lần thử lại có thể tải lên lần hai
  nếu job đã lỗi tạm thời — cùng giới hạn đã ghi ở mục YouTube phía trên.
- **Giãn nhịp tra cứu là 300 giây mỗi khóa**: một job kẹt `sending` có thể mất tới 5 phút
  mới được đối chiếu lại; đây là giá để giữ hạn mức `search.list` 100 lượt/ngày.
- **Caption YouTube lấy nguyên dòng đầu làm tiêu đề**: caption do `content.run_package`
  ghi luôn đúng dạng; caption viết tay sai dạng sẽ `failed` thay vì đoán.

## Facebook Page (`facebook_page.py`)

Phần đăng bài của T015. Chỉ dùng thư viện chuẩn; **không** đọc tệp key hay biến môi
trường, không gọi mạng khi test. Page access token và `page_id` do nơi gọi truyền vào
(Phase 3 lấy từ `ops.env` ngoài repo, quyền 600); Meta App ở chế độ Development với Page
thử nghiệm là đủ. Token chỉ đi trong header `Authorization: Bearer …`, không nằm trong
URL hay body, không xuất hiện trong `repr`, `str` hay thông điệp lỗi: mọi chỗ bị thay
bằng `<page-token>`. Chỉ đăng **chữ** ở v1.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

54 test của T015 phủ: đăng đúng nội dung đã duyệt qua `POST /{page-id}/feed`, token chỉ
nằm trong header, giữ nguyên Unicode, đọc nội dung theo `content_id`, chặn payload thiếu
`content_id`/nội dung rỗng/quá dài trước khi gọi mạng, phân loại mã lỗi Graph (4/32/1/2/
17/341/613/80000–80006 ⇒ lỗi tạm thời; 190/200/100 và mã lạ ⇒ lỗi hẳn), HTTP 429/5xx (luôn
tạm thời, kể cả khi body có mã Graph như `190`) và lỗi mạng ⇒ lỗi tạm thời, phản hồi 2xx
thiếu/hỏng `id` ⇒ lỗi tạm thời và lượt sau chỉ tra `find_by_key`, feed sai hình dạng ⇒ lỗi
tạm thời (hàng đợi giữ job `queued`), lỗi đọc nội dung lạ ⇒ lỗi hẳn chỉ nêu tên kiểu,
`api_base` bắt buộc https (http chỉ cho localhost/`127.0.0.1` với transport giả), không lộ
token (kể cả tiền tố token khi thông điệp bị cắt 300 ký tự, và traceback/`__cause__` của
lỗi mạng), `find_by_key` dùng `lookup` hoặc đọc feed và so đúng chữ, và chạy trọn một job
(kể cả nhánh trùng khóa sau lỗi tạm thời) qua `OpsQueue`.

### Dùng thử

```python
import time
from ops_queue import OpsQueue
from facebook_page import FacebookPage

queue = OpsQueue("ops.db")
queue.approve("content-1", "facebook-main", approved_hash, run_at=time.time())

page = FacebookPage(
    page_token=ops_env["FB_PAGE_TOKEN"],
    page_id=ops_env["FB_PAGE_ID"],
    load_text=lambda content_id: store.read(content_id)["text"],
)
queue.publish_due(time.time(), page, store.current_hash)
```

### Hành vi

- Gọi `POST /{page-id}/feed` với JSON `{"message": <chữ đã duyệt>}`; `id` trả về
  (`{page-id}_{post-id}`) được lưu làm `remote_id`. Tối đa 63 206 ký tự, không tự cắt.
- **Phân loại lỗi**: mọi HTTP 5xx ⇒ `TransientError`, **bất kể** mã Graph trong body (lỗi
  hạ tầng/proxy không chứng minh Meta đã từ chối bài). Với HTTP không phải 5xx, đọc
  `error.code` của Graph API trước, vì Meta có thể trả HTTP 400 cho lỗi tạm thời. Mã `1`,
  `2` (sự cố tạm), `4`, `17`, `32`, `341`, `613` và `80000`–`80006` (giới hạn tần suất) ⇒
  `TransientError`; các mã còn lại (`190` token hết hạn/sai, `200` thiếu quyền, `100`
  tham số/nội dung bị từ chối, `368` bị chặn) ⇒ `PermanentError`. Không có `error.code`
  thì 429/5xx/lỗi mạng ⇒ tạm thời, 4xx còn lại ⇒ hẳn. Chỉ `error.message` (đã che token
  **trước khi** cắt 300 ký tự, nên không lộ tiền tố token ở mốc cắt) được đưa vào thông
  điệp, không in nguyên body. Lỗi mạng dùng `raise … from None`: traceback/`__cause__`
  không mang thông điệp gốc (có thể chứa token).
- **Phản hồi 2xx thiếu/hỏng `id`** ⇒ `TransientError`, không phải `PermanentError`: Graph
  API không có idempotency nên bài **có thể** đã đăng; lỗi tạm thời giữ job `queued` để
  lượt sau hỏi `find_by_key` trước khi gửi lại. 2xx mà body không đọc được cũng xử lý
  như vậy.
- **Lỗi đọc nội dung**: `load_text` ném bất kỳ exception nào (không chỉ `LookupError`) ⇒
  `PermanentError`, thông điệp chỉ nêu **tên kiểu** (`RuntimeError`, `KeyError`, …), không
  chứa thông điệp gốc. `find_by_key` vẫn trả `None` khi `LookupError` (nội dung chưa có
  thì không xác minh được; `publish` sẽ báo lỗi hẳn).
- **`api_base` phải là `https`** vì token Page đi trong header. Chỉ test cục bộ được dùng
  `http` với `localhost`/`127.0.0.1` **và** truyền `transport` giả; mọi trường hợp khác
  ném `ValueError` ngay khi khởi tạo.
- **Chống trùng**: Graph API không có khóa idempotency cho `/feed`. `find_by_key` dùng
  `lookup` nếu nơi gọi truyền vào; nếu không, đọc 25 bài gần nhất của Page
  (`fields=id,message`) và trả `id` của bài có **chữ giống hệt**. Khóa `job_key`
  (`account::content_id`) được tách để biết `content_id` cần đọc nội dung.
- **Không xác minh được thì không fail-open**: feed trả hình dạng bất ngờ (thiếu/không có
  list `data`), 2xx không đọc được, lỗi mạng hay 5xx ⇒ `find_by_key` ném
  `TransientError` thay vì trả `None`. `TransientError` từ `find_by_key` khiến hàng đợi
  **giữ nguyên job `queued` và hỏi lại `find_by_key` ở mỗi lượt**: không đăng trùng, nhưng
  mỗi chu kỳ `publish_due` lại gọi feed. Nơi gọi nên đặt `interval` của vòng lặp và/hoặc
  truyền `lookup` (chỉ mục nội bộ, không gọi Graph) phù hợp rate limit; lõi hàng đợi cố ý
  không đổi hành vi này (chấp nhận cho v1).
- Phiên bản Graph API mặc định `v24.0`; truyền `api_version` khi Meta ngừng phiên bản đó.

### Chạy thử trên Page thử nghiệm

1. Trong Meta for Developers, tạo **App ở chế độ Development**, gắn Page thử nghiệm và
   cấp quyền `pages_manage_posts` (thêm `pages_read_engagement` nếu muốn `find_by_key`
   đọc feed). Lấy **Page access token** trong Graph API Explorer.
2. Lưu token **ngoài repo**, ví dụ `infra/ops.env` với `chmod 600` chứa `FB_PAGE_ID` và
   `FB_PAGE_TOKEN` (hai tên key này có trong `infra/secrets/ops.env.example` và
   `docs/credentials.md`); không commit, không dán vào Issue/chat/log.
3. Chạy một job thật bằng đoạn mã ở mục "Dùng thử" trong tiến trình của bạn, với
   `load_text`/`current_hash_of` trỏ vào kho nội dung thật. **Không** chạy qua
   `runner.py`: vòng lặp mới gắn Telegram Channel (T038), chưa gắn Facebook Page.
   Mỗi lần chạy chỉ đăng khi hash khớp hash đã duyệt.
4. Kiểm tra bài trên Page thử nghiệm, rồi xóa bài thử sau khi xác minh. Lần chạy thử này
   vẫn cần một lượt duyệt của Giám đốc; AI không tự đăng.

### Giới hạn còn lại

- **Chưa đăng thử lên Page thật trong repo này** và chưa gọi Graph API thật: cần Page
  thử nghiệm + token + một lượt duyệt của Giám đốc (tiêu chí T015 còn mở).
- Graph API **không có khóa idempotency**. Cách so đúng chuỗi chữ có hai điểm yếu: hai
  gói nội dung khác nhau mà chữ giống nhau sẽ bị coi là một, và bài cũ hơn cửa sổ 25 bài
  (hoặc khác chữ do Page tự sửa) không thấy. Muốn chắc chắn, truyền `lookup` đọc từ chỉ
  mục của nơi gọi (ví dụ chính các job đã `sent` trong `ops.db`).
- Đọc feed cần `pages_read_engagement`. Thiếu quyền đó, `find_by_key` ném
  `PermanentError`; hàng đợi đánh job đang phục hồi là `failed` thay vì đăng lặp — an
  toàn nhưng phải xử lý tay.
- Khi feed không xác minh được (mạng, 5xx, hình dạng lạ), `find_by_key` ném
  `TransientError` và job nằm `queued` cho tới khi tra được: không đăng trùng, nhưng
  **gọi feed mỗi lượt** của vòng lặp. Đây là lựa chọn cho v1 (an toàn hơn fail-open);
  muốn giảm số lần gọi, tăng `interval` của vòng lặp hoặc truyền `lookup` đọc chỉ mục
  nội bộ thay vì gọi Graph. Lõi hàng đợi không đổi.
- Chỉ **một bài chữ**; media, album, link preview tùy biến và bài dài hơn 63 206 ký tự
  chưa hỗ trợ. Bài có URL vẫn được Graph API tự tạo preview.
- Token Page hết hạn hoặc sai quyền là lỗi hẳn: job `failed`, giữ gói, báo Giám đốc;
  lớp này không tự gia hạn token. Token lấy nhanh trong Graph API Explorer thường ngắn
  hạn, nên đổi sang token dài hạn (ngoài repo) trước khi chạy thật.

## YouTube (`youtube_channel.py`)

Client đăng video của T014, dùng YouTube Data API v3 qua **resumable upload**. Chỉ dùng
thư viện chuẩn; **không** đọc tệp key hay biến môi trường: nơi gọi truyền **access token
OAuth** vào (refresh token đọc ngoài repo, quyền 600) và tự làm mới token khi hết hạn.
Token không xuất hiện trong `repr`, `str` hay thông điệp lỗi: mọi chỗ bị thay bằng
`<oauth-token>`; URL phiên tải lên (chứa `upload_id`) cũng không được in ra lỗi.

**Mặc định `privacyStatus=private`** — đúng tiêu chí T014 là đăng thử một video riêng tư.
POC T004 (Q5: video đăng từ project Google Cloud **chưa audit** có bị khóa riêng tư không)
**chưa có kết luận**, nên client **chặn `public`** trừ khi nơi gọi bật rõ ràng
`allow_public=True`. Vì vậy repo này chưa đăng video công khai.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

Test của T014 chạy với transport giả, không gọi mạng và không cần token thật; phủ: tải
video riêng tư thành công (metadata, `privacyStatus`, `notifySubscribers`, dấu khóa,
`video_id`), token bị cắt khoảng trắng khi lưu, đọc nội dung theo `content_id`,
`find_by_key` tìm đúng bài đã đăng và bỏ qua **mọi** kết quả tìm mờ trong top-N (kể cả khi
dấu khóa nằm ở kết quả thứ N), khóa chống trùng chỉ nhận ký tự an toàn và không trùng tiền
tố `ops-key:`, chặn `public`, chặn nội dung không hợp lệ trước khi gọi mạng (thiếu tiêu đề,
tiêu đề/mô tả/tag quá dài kể cả **dấu phẩy nối tag**, tệp rỗng/không đọc được/quá lớn,
payload thiếu `content_id`), phân loại lỗi tạm thời (408, 429, 5xx, **403
`quotaExceeded`/`RESOURCE_EXHAUSTED`**, 308, `PUT` **404/410**, lỗi mạng/timeout) và lỗi
hẳn (400, 401, 403 sai quyền, 404 khi tra cứu, thiếu `Location`, thiếu `video id`, JSON
hỏng), ngoại lệ lạ từ `load_video`/đọc tệp thành `PermanentError`, token không lộ trong
`repr`/lỗi/**traceback và `__cause__`/`__context__`**, và chạy trọn một job qua `OpsQueue`
— kể cả trường hợp lỗi tạm thời rồi `find_by_key` thấy bài đã đăng nên **không tải lên lần
hai**, và trường hợp `load_video` ném lỗi lạ thì job `failed` chứ tiến trình không sập.

### Dùng thử (đăng một video riêng tư)

Chuẩn bị ngoài repo (không commit): access token OAuth của kênh, một tệp video ngắn, và
`content_id` đã duyệt. Google Cloud project phải bật YouTube Data API v3 và OAuth ở chế độ
"In production" (mục 7 thiết kế, ghi chú YouTube). Với đoạn mã dưới đây (chỉ `videos.insert`)
thì **`youtube.upload`** là đủ. Binding Publisher trong `runner.py` (T053) cần thêm
**`youtube.readonly`** — hoặc dùng **`youtube.force-ssl`** thay cho cả hai — vì nó còn tra
lại video đã đăng bằng `search.list`/`videos.list`; xem mục "Đăng gói đã duyệt lên YouTube".
Khai báo và cấp quyền theo `docs/credentials.md`.

```python
import time
from ops_queue import OpsQueue
from youtube_channel import Video, YoutubeChannel

queue = OpsQueue("ops.db")
queue.approve("content-1", "youtube-main", approved_hash, run_at=time.time())

channel = YoutubeChannel(
    access_token=access_token,                  # đọc từ ops.env ngoài repo, quyền 600
    load_video=lambda content_id: Video(        # nơi gọi đọc nội dung theo content_id
        file_path="/duong/dan/video-thu.mp4",
        title="Video thử riêng tư",
        description="Đăng thử qua Ops, chưa công khai.",
        tags=("thu-nghiem",),
    ),
    # privacy_status="private" là mặc định
)
queue.publish_due(time.time(), channel, current_hash_of)
```

Muốn đăng thì **chỉ chạy qua hàng đợi**: sau khi Giám đốc duyệt, gọi
`OpsQueue.approve("content-1", "youtube-main", approved_hash, run_at=…)` rồi để
`publish_due` gọi client. **Không** gọi thẳng `channel.publish(...)`: cách đó bỏ qua kiểm
tra hash hai lần, khóa chống trùng và trạng thái job của hàng đợi. Video sẽ hiện trong
YouTube Studio với chế độ **Riêng tư**.

### Hành vi

- **Hai bước resumable upload**: `POST /upload/youtube/v3/videos?uploadType=resumable`
  với metadata (`snippet.title/description/tags/categoryId`, `status.privacyStatus`,
  `selfDeclaredMadeForKids`), nhận `Location`, rồi `PUT` toàn bộ tệp lên `Location` đó và
  trả `id`. Tham số `notifySubscribers` mặc định `false` (video thử không đánh thức người
  đăng ký); nơi gọi bật bằng `notify_subscribers=True`.
- **Chống đăng trùng**: khóa `job_key(content_id, account)` được ghi vào cuối description
  dưới dạng `[ops-key: <khóa>]`. `find_by_key` gọi `search.list` với `forMine=true`, rồi
  `videos.list` để xác minh **đúng dấu khóa** trong description; kết quả tìm mờ không bị
  coi là trùng. Nhờ vậy job `sending` bị tắt máy giữa chừng hoặc job lỗi tạm thời được
  nhận ra là đã đăng thay vì tải lên lần hai.
- **Khóa chống trùng chỉ nhận ký tự an toàn** (chữ, số, `:`, `_`, `-`, `.`) và không
  được bắt đầu bằng `ops-key:` (trùng tiền tố dấu khóa); khóa khác bị `PermanentError`
  trước khi gọi mạng.
- **Phân loại lỗi**: 408, 429, 5xx, 403 với lý do hết hạn mức/tạm thời (`quotaExceeded`,
  `rateLimitExceeded`, `RESOURCE_EXHAUSTED`, `backendError`, …), `HTTP 308`, `PUT` trả
  **404/410** (phiên resumable upload đã mất) và lỗi mạng/timeout ⇒ `TransientError`
  (hàng đợi thử lại có backoff). 400/401/403 sai quyền, thiếu `Location`, thiếu
  `video id`, phản hồi không phải JSON ⇒ `PermanentError`. Ngoại lệ lạ từ `load_video`
  hoặc từ việc đọc tệp cũng thành `PermanentError` chỉ nêu **tên kiểu** (không nêu nội
  dung, không kèm ngoại lệ gốc) để thông điệp lỗi không mang token.
- **401 và hạn token**: access token OAuth của Google sống khoảng **1 giờ**. Client không
  tự làm mới; nơi gọi phải làm mới token rồi **tạo lại** `YoutubeChannel` với token mới
  (client giữ token lúc khởi tạo). 401 vẫn là `PermanentError` nên job chuyển `failed`;
  muốn đăng lại phải **duyệt lại** bằng `OpsQueue.approve`, không sửa trạng thái tay.
- **Payload** từ hàng đợi chỉ có `content_id`, `account`, `approved_hash`; client tự gọi
  `load_video(content_id)` để lấy `Video` (tệp + tiêu đề + mô tả + tag). Chỉ Publisher
  (code) gọi client này, và chỉ sau khi Giám đốc duyệt.

### Giới hạn còn lại

- **Chưa đăng video thật** trong repo này: cần access token của kênh và một lượt duyệt
  (tiêu chí T014 còn mở). POC T004 (Q5) **chưa có kết luận** ⇒ chưa đăng công khai.
- **Chưa audit project Google Cloud**: nếu Google khóa video riêng tư từ project chưa
  audit thì `video_id` vẫn trả về nhưng video có thể không xem được; đó chính là câu hỏi Q5.
- **Tải lại từ đầu**: khi gặp 308 hoặc lỗi mạng giữa lúc `PUT`, lần thử sau mở **phiên
  mới** và gửi lại toàn bộ tệp (không nối tiếp theo `Range`). Đúng nhưng tốn thời gian và
  hạn mức với video lớn; hàng đợi giới hạn tối đa 6 lần gọi.
- **Đọc cả tệp vào bộ nhớ** (`max_upload_bytes` mặc định 256 MiB) và transport nhận `bytes`;
  video dài/nặng cần transport phát trực tiếp, chưa hỗ trợ.
- **Description bị thêm dấu khóa** `[ops-key: …]` sau nội dung đã duyệt; tiêu đề/tag/mô tả
  vẫn là nội dung đã duyệt, chỉ thêm dòng dấu khóa ở cuối.
- `find_by_key` phụ thuộc **chỉ mục tìm kiếm của YouTube** (có độ trễ vài phút sau khi
  đăng), nên ngay sau khi tải lên thành công mà job chưa kịp ghi `sent` thì lần thử lại
  vẫn có thể đăng lặp. Chưa có chỉ mục cục bộ để bịt khe này. Mỗi lần tra tốn **100 đơn vị
  hạn mức** cho `search.list` (cộng 1 cho `videos.list`), nên chỉ tra khi cần chống trùng.
- **Giới hạn của tìm kiếm chống trùng**: `search.list` **token hóa** từ khóa (client gửi
  phần sau `::` của khóa, YouTube tách từ và có thể khớp một phần) và chỉ trả **top-N**
  kết quả mới nhất — N là `search_max_results`, mặc định 10, tối đa 50. Client chỉ xác
  minh dấu khóa trong N kết quả đó, nên bài đã đăng nằm ngoài top-N sẽ **không được tìm
  thấy** và có thể bị đăng lặp; tăng N làm tăng hạn mức phải trả. Xác minh dấu khóa chỉ
  chống **dương tính giả** (kết quả tìm mờ), không bù được **âm tính giả** này.
- Tổng độ dài tag được tính **cả dấu phẩy nối** (`len(",".join(tags))`), đúng như giới hạn
  500 ký tự của YouTube; tag bị cắt khoảng trắng và tag rỗng bị bỏ.
- Access token được **cắt khoảng trắng đầu/cuối** khi lưu; nơi gọi vẫn phải truyền token
  sạch và làm mới sau khoảng 1 giờ (xem mục Hành vi ở trên).
- Chưa hỗ trợ **thumbnail, phụ đề, playlist** và chưa đăng Shorts riêng — mọi video đi qua
  cùng một luồng `videos.insert`. Nhãn AI có từ T034: Publisher đặt
  `Video.contains_synthetic_media` từ `manifest.ai_disclosure` (giọng hoặc hình tổng hợp,
  mục 6.3 thiết kế).

## Đăng thử một bài bằng một lệnh (`scripts/ops-publish-trial.py`)

Lệnh cho Giám đốc chạy thử T014 (một video riêng tư) hoặc T015 (một bài chữ) **qua đúng
hàng đợi**. Mặc định là **dry-run**: kiểm tra đầu vào, in kế hoạch và hash nội dung,
**không gọi mạng, không tạo DB**.

```sh
python3 scripts/ops-publish-trial.py --platform youtube \
  --token-file ~/ops/youtube-token --video ~/ops/video-thu.mp4 --title "Video thử riêng tư"

python3 scripts/ops-publish-trial.py --platform facebook \
  --token-file ~/ops/fb-page-token --page-id 1234567890 --text "Bài thử trên Page thử nghiệm"
```

- Token đọc từ tệp **ngoài repo**, quyền không rộng hơn `600`; tệp nằm trong repo hoặc
  quyền rộng hơn bị từ chối. Script không đọc biến môi trường, không ghi token ở đâu và
  che token trong mọi thông điệp lỗi.
- `--db` mặc định ở thư mục tạm (`$TMPDIR/ops-publish-trial.db`) và bị từ chối nếu trỏ
  vào repo.
- DB phải **dành riêng cho đăng thử**: ở đường đăng thật (`--yes` + hash khớp), nếu DB
  còn job của nội dung khác chưa xong (`queued`/`sending`) thì script từ chối (mã thoát
  `2`, liệt kê `content_id` của các job đó) trước khi in kế hoạch, ghi DB hoặc gọi mạng —
  vì `publish_due` xử lý mọi job đến hạn còn loader trong script bỏ qua `content_id`.
  Không trỏ `--db` vào hàng đợi dịch vụ đang chạy.
- **Đăng thật** chỉ khi dán lại đúng hash mà dry-run in ra, kèm `--yes`:
  `… --yes --approved-hash <hash>`. Đây là bước duyệt của Giám đốc; hash lệch thì script
  dừng trước khi `approve`.
- Đường đăng dùng `OpsQueue.approve` rồi `publish_due`, nên vẫn giữ khóa chống trùng,
  kiểm tra hash hai lần và trạng thái job; kết quả in `state` và `remote_id`.
- YouTube **luôn riêng tư** (script không có cờ công khai); Facebook chỉ đăng chữ.
- Test: `python3 -m unittest discover -s scripts -p 'test_*.py'` — 21 test với transport
  giả, không gọi mạng. Lần chạy với token thật vẫn là việc của Giám đốc (tiêu chí
  T014/T015 còn mở).

## Trạng thái đường đăng (`ops_status.py`)

Lệnh chỉ đọc cho dry-run T019 (và sau này Hermes `/status`): xem Dispatcher, yêu cầu duyệt
và các hàng đợi đăng mà không phải viết SQL. Chạy trong `services/ops` hoặc trong container
Ops:

```sh
python3 -m ops_status
python3 -m ops_status --json
python3 -m ops_status timeline <content_id> [--json]
```

Nội dung in ra:

- **Dispatcher**: số job theo từng trạng thái; mỗi job đang chạy hoặc có `last_error` một
  dòng gồm `content_id`, số thẻ, trạng thái, tuổi trong trạng thái (`updated_at`), số phút
  trong trạng thái hiện tại (mốc chuyển trạng thái gần nhất trong `job_events`, DB cũ chưa
  có bảng sự kiện thì dùng `updated_at`), số lần thử và `last_error` đã làm sạch bằng
  `dispatcher._sanitize_error_detail` (bỏ URL, đường dẫn tuyệt đối, chuỗi giống token).
  Job `queued`/`rejected` chỉ hiện khi còn lỗi. Hàm `collect_dispatcher_jobs` trả cùng dữ
  liệu này cho tool MCP chỉ đọc của Hermes (mục "MCP kịch bản nháp").
- **Duyệt**: yêu cầu `pending` (loại, `content_id`, mã ngắn, tuổi) và số yêu cầu `expired`
  cùng số đã quyết định trong ngày địa phương. `expire` không ghi mốc thời gian nên số
  `expired` là tổng hiện tại, không phải "hôm nay".
- **Hàng đợi đăng**: số job theo trạng thái, cờ `paused` và các job `failed` kèm số lần
  thử, lần thử kế tiếp và `last_error` đã làm sạch. DB hàng đợi có dữ liệu T075 thì thêm
  khối **Scheduled** (job còn `publish_at` ở tương lai: `content_id`, tài khoản, giờ lên
  theo `REPORT_TIMEZONE`, trạng thái) và **Scheduled cancellations (7 days)** (sổ append-only
  `scheduled_cancellations`: `content_id`, lúc hủy, lý do đã làm sạch, kết quả hiện tại
  của job cùng content/tài khoản). DB cũ thiếu cột `publish_at`/bảng sổ thì khóa
  `scheduled` vắng mặt, không phải lỗi.
- **Board cards (Kanban intake)**: sổ `kanban_intake` đọc chỉ đọc, gồm số bản ghi theo
  trạng thái (hiện Ops chỉ ghi `created`/`cancelled`; thẻ bị từ chối do trần hay trùng chỉ có trong log;
  giá trị khác gộp `other`), tổng số, 10
  thẻ cập nhật gần nhất (`task_id`, số Issue, `content_id`, trạng thái, `created_at`,
  `updated_at` — không có tiêu đề/thân thẻ), số Issue hoặc `content_id` bị gán cho nhiều
  `task_id`, và trạng thái job Dispatcher của từng thẻ `cancelled` có `content_id` để thấy
  "lưu trữ thẻ" đã dừng job (`rejected`) hay job không còn (tối đa 10 thẻ). DB thiếu hiện `none yet`;
  DB hỏng hiện `cannot read the ledger` mà không làm hỏng phần còn lại.

### Cấu hình (biến môi trường)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `DISPATCHER_STATE_DB` | `/data/ops-dispatcher.db` | DB Dispatcher cần xem |
| `APPROVAL_STATE_DB` | `/data/ops-approvals.db` | DB yêu cầu duyệt |
| `KANBAN_INTAKE_STATE_DB` | `/data/ops-kanban-intake.db` | DB sổ nhận thẻ Kanban cần xem; Ops luôn ghi vào đường dẫn mặc định, chỉ đổi biến này khi đọc thử bản sao |
| `OPS_REPORT_QUEUES` | `ops=/data/ops.db` | Map `tên=đường_dẫn_DB` của hàng đợi đăng, cách nhau bằng dấu phẩy |
| `APPROVAL_TARGET_QUEUES` | — | Map `tài_khoản=đường_dẫn_DB`; DB nào chưa có trong `OPS_REPORT_QUEUES` được thêm theo tên tài khoản, cùng đường dẫn chỉ hiện một lần |
| `DISPATCHER_MAX_STEP_ATTEMPTS` | `5` | Ngưỡng "stopped after N attempts" của Dispatcher; phải là số nguyên >= 1 |
| `REPORT_TIMEZONE` | `Asia/Saigon` | Múi giờ tính "hôm nay" và in mốc thời gian |

Chỉ **tên** biến và đường dẫn DB được đọc; giá trị bí mật không được in. Lệnh không gọi
mạng, không đọc file key.

### Chỉ đọc

- Mọi SQLite mở bằng `file:<path>?mode=ro` với `uri=True` (đường dẫn được quote); không
  dựng `OpsQueue`/`DispatcherStore`/`ApprovalStore` (constructor của chúng migrate và bật
  WAL), không ghi bảng, không tạo DB khi thiếu. DB chưa có hiện `none yet`; bảng chưa có
  coi như rỗng.
- DB WAL có thể sinh tệp phụ `-shm` khi đọc; nội dung và mtime của tệp `.db` không đổi.
- DB sai schema (thiếu cột cần đọc), map/biến sai hoặc tham số dòng lệnh sai là lỗi cấu
  hình: in một dòng và trả mã 2.

### Mã thoát

| Mã | Ý nghĩa |
|---|---|
| `0` | Không có job lỗi hoặc đã dừng |
| `1` | Có job Dispatcher mang `last_error`/đã dừng sau `DISPATCHER_MAX_STEP_ATTEMPTS`, hoặc có job hàng đợi `failed` |
| `2` | Cấu hình sai, DB không mở/đọc được, hoặc tham số dòng lệnh sai |

### Định dạng `--json` (version 1)

`--json` in một object JSON-able, `ensure_ascii=False`:

```json
{
  "version": 1,
  "generated_at": 1762810200.0,
  "timezone": "Asia/Saigon",
  "failing": true,
  "dispatcher": {
    "present": true,
    "counts": {"new": 1, "text_done": 0, "script_review": 1},
    "jobs": [
      {
        "content_id": "vn-0001",
        "card_number": 12,
        "state": "script_review",
        "age_seconds": 7300.0,
        "step_attempts": 5,
        "stopped": true,
        "last_error": "bước chữ: [url] [path] [token]"
      }
    ]
  },
  "intake": {
    "present": true,
    "counts": {"created": 2, "cancelled": 1, "rejected": 0, "error": 0, "other": 0},
    "total": 3,
    "recent": [
      {"task_id": "t_ab12", "issue_number": 204, "content_id": "vn-0001",
       "state": "created", "created_at": 1762809000.0, "updated_at": 1762809000.0}
    ],
    "duplicates": {
      "issue_numbers": [{"issue_number": 204, "task_ids": ["t_ab12", "t_cd34"]}],
      "content_ids": [{"content_id": "vn-0001", "task_ids": ["t_ab12", "t_cd34"]}]
    },
    "cancelled": [
      {"task_id": "t_ef56", "issue_number": 205, "content_id": "vn-0002",
       "dispatcher_state": "rejected"}
    ]
  },
  "approvals": {
    "present": true,
    "pending": [
      {"short_id": "AbCdEfGh", "kind": "package", "content_id": "vn-0001",
       "age_seconds": 60.0}
    ],
    "expired": 2,
    "decided_today": 1
  },
  "queues": {
    "ops": {
      "present": true,
      "paused": false,
      "counts": {"queued": 1, "sending": 0, "sent": 4, "failed": 1, "cancelled": 0},
      "failed": [
        {"content_id": "vn-0002", "account": "telegram-channel", "attempts": 6,
         "next_attempt_at": 1762810000.0, "last_error": "[url]"}
      ],
      "scheduled": {
        "upcoming": [
          {"content_id": "vn-0001", "account": "youtube-main", "state": "sent",
           "publish_at": 1762813800.0}
        ],
        "cancellations": [
          {"content_id": "vn-0003", "account": "youtube-main",
           "publish_at": 1762813800.0, "cancelled_at": 1762809000.0,
           "reason": "cancel", "outcome": "cancelled"}
        ]
      }
    }
  }
}
```

- `counts` của Dispatcher luôn có đủ chín trạng thái; `counts` hàng đợi luôn có đủ năm
  trạng thái (kể cả 0). `queues` sắp theo tên; `failed` sắp theo `updated_at`.
- `counts` của `intake` luôn có đủ `created`, `cancelled`, `rejected`, `error`, `other`;
  `recent` sắp mới nhất trước và tối đa 10 dòng. `dispatcher_state` là `null` khi không
  tìm thấy job của `content_id` đã hủy. Chỉ thêm khóa `intake` nên `version` giữ nguyên 1.
- `scheduled` (T075) chỉ có khi DB hàng đợi có cột `jobs.publish_at` hoặc bảng
  `scheduled_cancellations`; DB cũ không có thì khóa này **vắng mặt**, không phải lỗi.
  `upcoming` sắp theo `publish_at` (epoch giây; in người đọc đổi sang `REPORT_TIMEZONE`)
  và bỏ job `cancelled`. `cancellations` là 7 ngày gần nhất, mới nhất trước; `outcome` là
  trạng thái job hiện tại của cùng `content_id`/`account`: `cancelled` (video không lên),
  `sent` (đã tải lên lại), `queued`/`sending`/`failed` (lần duyệt mới đang chạy),
  `missing` (không còn job). `reason` làm sạch như `last_error`. Khóa thêm vào nên
  `version` vẫn là 1.
- `age_seconds` là số giây kể từ lần chuyển trạng thái gần nhất, tính tại `generated_at`.
- `last_error` đã làm sạch; `null` khi không có. `next_attempt_at` là epoch giây.
- DB thiếu: `present: false` và các danh sách rỗng, **không** phải lỗi. `failing` là cờ
  quyết định mã thoát 1.

### Dòng thời gian một video (`ops_status timeline`)

Lệnh chỉ đọc dựng lại thời gian Giám đốc bỏ ra cho **một video** (T036) từ dữ liệu đã
ghi, để dán vào comment của Issue "Nhật ký thời gian"
(`skills/truong-phong/nhat-ky-thoi-gian.md`):

```sh
python3 -m ops_status timeline vn-0001
python3 -m ops_status timeline vn-0001 --json
```

Nội dung in ra:

- **Bước**: mỗi lần chuyển trạng thái trong `job_events` (append-only, ghi trong cùng
  giao dịch với job) kèm mốc bắt đầu và độ dài; mốc là lúc chuyển trạng thái thật, nên
  bước chạy lâu trong một nhịp vẫn có độ dài thật. Chỉ sự kiện tạo job (`from_state`
  rỗng) là mốc bắt đầu; bước `new → text_done` tính từ mốc đó. Chuyển tiếp khớp mã nhật
  ký thời gian được gắn nhãn `kich-ban` (new → text_done), `giong-doc+dung`
  (rendering → rendered), `caption` (rendered → packaged).
- **Lịch sử thiếu**: `job_events` chỉ có dữ liệu từ khi bảng được ghi, nên job tạo trước
  đó (hoặc do Ops cũ tạo trong lúc deploy) có thể bắt đầu bằng một chuyển trạng thái
  thường thay vì sự kiện tạo. Chuyển tiếp đầu tiên ấy vẫn hiện thành bước nhưng mốc bắt
  đầu là `no data yet` (`start_at: null` trong `--json`); chỗ đứt giữa hai sự kiện
  không nối tiếp trạng thái cũng vậy, thay vì lấy mốc của sự kiện trước. Các bước thiếu
  mốc không được gắn mã và không được cộng vào tổng theo mã; **Tổng** chỉ tính chuỗi sự
  kiện liền mạch cuối cùng.
- **Waiting for the Director**: hai dòng `script` và `package`, lấy đúng yêu cầu đã ghim trên
  job (không có thì yêu cầu mới nhất của loại đó), thời gian `created_at → decided_at`.
  Yêu cầu còn `pending`/`expired` hiện `no data yet`.
- **Đăng**: mỗi job của `content_id` trong các hàng đợi (`OPS_REPORT_QUEUES` và DB chỉ
  có trong `APPROVAL_TARGET_QUEUES`) kèm thời gian từ `run_at` đến lúc `sent`; job chưa
  gửi hiện trạng thái và `no data yet`. `remote_id` được làm sạch và giới hạn độ dài
  như các trường lỗi khác (bỏ URL, đường dẫn tuyệt đối, chuỗi giống token).
- **Nhật ký thời gian**: tổng theo mã `kich-ban`, `giong-doc+dung`, `caption`,
  `duyet-sua` (tổng hai lần chờ duyệt), `dang` (tổng thời gian đăng của các job `sent`),
  rồi **Total** thời gian thực từ đầu chuỗi sự kiện liền mạch cuối cùng đến mốc cuối cùng
  có số liệu. Tổng này gồm cả thời gian chờ giữa các nhịp Dispatcher nên có thể lớn hơn
  tổng các mã.
- Job tạo trước khi có `job_events`, DB/bảng chưa có, hoặc `content_id` không tồn tại:
  hiện `no data yet`, **không** phải lỗi (mã thoát `0`).

Lệnh dùng đúng `open_readonly` (`file:<path>?mode=ro`): không migrate, không tạo bảng
`job_events` trên DB cũ, không đổi byte/mtime của DB. Cấu hình DB và `REPORT_TIMEZONE`
giống lệnh trạng thái; `timeline` không có khái niệm `failing` nên chỉ trả `0` (đọc
được) hoặc `2` (cấu hình/DB/đối số sai).

`--json` (version 1) có các khóa `version`, `content_id`, `generated_at`, `timezone`,
`present`, `state`, `card_number`, `created_at`, `updated_at`, `steps` (mỗi bước
`from_state`, `to_state`, `start_at`, `end_at`, `duration_seconds`, `code`, `note`),
`approval_waits`, `publishes`, `codes`, `total_seconds`, `total_start`, `total_end`.
Mốc thời gian là epoch giây; `start_at`, `duration_seconds`, `codes`, `total_seconds` là
`null` khi chưa có số liệu.

### Chạy test

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
```

`test_ops_status.py` dựng DB tạm bằng chính `OpsQueue`/`DispatcherStore`/`ApprovalStore`
rồi kiểm tra văn bản, `--json`, mã thoát, DB thiếu, sanitize lỗi và bảo đảm chỉ đọc (byte +
mtime không đổi, ghi qua kết nối bị `sqlite3.OperationalError`). Phần dòng thời gian phủ
chu kỳ đầy đủ với đồng hồ cố định, hai lần chờ duyệt, thời gian đăng, job cũ không có
`job_events`, lịch sử bắt đầu giữa chừng, chỗ đứt giữa hai sự kiện, `--json` và việc
lệnh không sửa DB.

## Vận hành service Ops

Compose chạy `runner.py` bằng user không phải root, không mở port và không mount
Docker socket. Vòng lặp cập nhật `/tmp/ops-heartbeat` mỗi 10 giây; Docker đánh dấu
unhealthy khi heartbeat từ 45 giây trở lên. Deploy chỉ thành công khi Hermes và Ops
đều chạy và Ops healthy. Volume `ops-data` được dành cho dữ liệu bền vững về sau.

Volume `content-data` dùng chung với Video Factory. Image tạo nhóm `content` (GID 10010,
cố định trong Dockerfile) và `/packages` mode 2775 (setgid); lúc khởi động
`package.ensure_shared_store()` đặt umask 002, rồi trên kho gói và các thư mục gói cấp 1
do Ops sở hữu: chgrp sang nhóm chung và bật group rwx + setgid, để Video Factory ghi được
vào gói và Ops dọn được file của nó. Video Factory cũng sửa phần do `vf` sở hữu khi worker
khởi động. Lỗi từng mục được ghi log và bỏ qua, không chặn khởi động; trên CI/macOS không
có nhóm này thì bỏ qua bước chgrp. Nếu `PACKAGES_ROOT` trỏ vào thư mục không thuộc và
không ghi được bởi user Ops, service ghi một dòng cảnh báo.

Thiếu `ops.env` không cản khởi động; nếu có file, deploy đặt quyền 600 và không yêu
cầu key YouTube/Meta. Khi đủ cấu hình T038 (`TELEGRAM_CHANNEL_BOT_TOKEN`,
`TELEGRAM_CHANNEL_CHAT_ID` và `APPROVAL_TARGET_QUEUES`), vòng lặp đăng các job đã duyệt
lên Telegram Channel; khi đủ thêm cấu hình T053 (`YOUTUBE_CLIENT_ID`,
`YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN`, `YOUTUBE_TARGET` có hàng đợi riêng
trong `APPROVAL_TARGET_QUEUES`), vòng lặp cũng đăng video lên YouTube. Thiếu cấu hình của
nền tảng nào thì nền tảng đó không có binding, Ops vẫn ghi heartbeat và không đăng.
Chưa có nguồn hạn token phù hợp nên chưa lên lịch cảnh báo hạn token. Báo cáo sáng/tuần
đã nối vào vòng lặp nhưng chỉ gửi khi `settings.env` đặt giờ, chat id và thread id, và
`ops.env` có bot token; chưa xác minh với topic thật vì T019 (dry-run) chưa chạy. Trạng
thái healthy chỉ chứng minh tiến trình đang chạy, không chứng minh khả năng đăng, cảnh báo
token hoặc gửi báo cáo. Quy trình kiểm tra thật (biến, topic `#báo-cáo`, dry-run, bằng
chứng để tick T022): xem mục "Chạy thật trên server" ở phần Báo cáo phía trên.

### Chạy thử và xác minh sau deploy

Chạy test ở trên. Sau khi merge và CD hoàn tất, trên máy chủ tại thư mục
`~/marketing-deploy/current/infra`, dùng `docker compose ps` để xác nhận Hermes
đang chạy và Ops `healthy`; xem log Ops bằng `docker compose logs --tail=50 ops`.
Chỉ kiểm tra server sau khi deploy được cho phép. Khi chưa có nguồn nội dung thật,
không có bài nào được đăng trong lần thử này.

### Rollback và dừng Ops

- Nếu deploy mới không khởi động được hoặc healthcheck thất bại, `scripts/deploy.sh`
  tự trỏ `current` về release trước và khởi chạy lại release đó. Nếu không có release
  trước, cần người vận hành xử lý; bước khởi chạy rollback cũng có thể thất bại.
- Rollback thủ công: mở GitHub Actions → Deploy → Run workflow, nhập SHA hoặc tag của
  release tốt trước đó vào `ref`. Workflow chạy lại CI trước khi deploy release đó.
- Để dừng riêng Ops trên máy chủ, trong `~/marketing-deploy/current/infra` chạy
  `docker compose stop ops`; Hermes tiếp tục chạy, volume vẫn được giữ. Lệnh
  `docker compose up -d ops` khởi động lại Ops; deploy kế tiếp cũng có thể khởi động
  lại service. Trong khi Ops dừng, healthcheck của release này sẽ thất bại.

## MCP kịch bản nháp

`ops-mcp` cung cấp Streamable HTTP nội bộ `/mcp` cho Hermes. `list_briefs` liệt kê brief
hợp lệ, số file bỏ qua và `skipped_files` gồm `{"file": "<tên file>", "reason": "<lý do ngắn>"}`;
`list_script_drafts` liệt kê gói có kịch bản và báo cáo.
`list_dispatcher_jobs` đọc **bản trạng thái JSON** do Dispatcher (người ghi duy nhất) ghi
nguyên tử vào volume `ops-status` (đường dẫn chung `DISPATCHER_STATUS_FILE`, mặc định
`/ops-status/dispatcher-status.json`); `ops-mcp` mount volume này **chỉ đọc** tại
`/ops-status` và **không** mount `ops-data`, nên không thấy DB duyệt hay hàng đợi đăng.
Tool trả job đang chạy hoặc có lỗi: `content_id`, số thẻ, `state`, `active`,
`minutes_in_state`, `step_attempts`, `stopped` và `last_error` đã làm sạch. Bản trạng thái
được làm mới mỗi nhịp Dispatcher; nếu thiếu hoặc cũ quá 5 phút, tool trả `ok: false` kèm
`code`/`error` ("Ops chưa cập nhật trạng thái N phút; có thể Ops đang dừng") thay vì lỗi
nội bộ, và ops-mcp ghi một dòng WARNING. Lỗi đọc/parse tệp trả `code`
`status_snapshot_unreadable`/`status_snapshot_invalid`, không trả "Lỗi nội bộ". Tool dùng để
trả lời "video có đang được dựng/đóng gói không"; trạng thái `script_approved` của manifest
kịch bản chỉ nghĩa là kịch bản đã duyệt, không đổi trong lúc dựng/gói.
`create_script_draft(brief_id)` gọi model, tạo gói và gửi bản nháp cùng điểm Brand Guard vào
`#duyệt`. `send_script_draft(content_id)` gửi lại bản đã có mà không gọi model.
`revise_script(content_id, note)` viết lại kịch bản đang chờ duyệt theo góp ý của Giám đốc:
`note` là dữ liệu trong prompt Copywriter, đã lọc ký tự điều khiển và giới hạn 500 ký tự; chạy
lại cổng xác định và Brand Guard rồi ghi đè bản nháp cũ (chỉ khi gói còn `draft`). Tool chỉ nhận
job Dispatcher mà bản trạng thái đang hiện ở `script_review`: job thiếu khỏi bản trạng thái (kể cả
job vừa tạo chưa kịp vào bản trạng thái), job đã dừng/`rejected` hoặc ở trạng thái khác đều bị từ
chối trước khi gọi model; bản nháp cũ muốn sửa thì tạo thẻ mới. Tool không gửi tin: Dispatcher
thấy digest `script.yaml` đổi, hủy yêu cầu cũ và đăng nút mới ở nhịp kế tiếp. Nếu Giám đốc duyệt
bản đang có trong lúc model viết lại, tool báo lỗi `state` và giữ nguyên bản đã duyệt. Tool không
duyệt, không xếp hàng đăng. Trần viết lại là `SCRIPT_REVISE_DAILY_LIMIT` (1–50, mặc định 3) cho
mỗi `content_id` mỗi ngày.
`resend_approval(content_id)` xin Ops gửi lại **nút duyệt** đang chờ cho `content_id` (dạng
`<channel>-<số>`); tool chỉ ghi yêu cầu vào volume `approval-requests-data`, chờ tối đa 30
giây để Ops trả lời, rồi báo `resend_requested` (nút mới sẽ xuất hiện trong khoảng một
phút và được ghim khi Ops đăng), `resend_processing` (Ops đang xử lý, kiểm tra lại sau ít
giây) hoặc lỗi (`stage`, `detail`). Tool không duyệt và không xếp hàng đăng; Ops chỉ thay
yêu cầu `pending` khi job Dispatcher còn đúng bước duyệt và mã yêu cầu trùng, giới hạn 2
phút mỗi nội dung như mục nút duyệt ở trên.
`find_trending_stories(top=5, focus="mixed")` (chỉ đọc) chạy đúng dây chuyền của lệnh
`python3 -m content stories`: `source_stories` với client và `TrendConfig` dựng từ **tên** biến
môi trường, không thêm nguồn hay cấu hình model. `focus` nhận `mixed` (mặc định) hoặc `hot`;
`mixed` đọc toàn bộ danh mục + Wikipedia và xếp theo điểm chất kể (0–5: nhân vật, hành động,
cú lật/phi lý, hợp trụ cột) cộng điểm kênh và trọng số `STORY_TREND_WEIGHT`; `hot` chỉ dùng khi
Giám đốc hỏi thời sự: chỉ đọc feed RSS nhóm `world`/`vietnam` của danh mục mặc định (hoặc
`STORY_RSS_FEEDS` nếu operator đã đặt) và bỏ feed có dấu hiệu khoa học/công nghệ (`khoa-hoc`,
`cong-nghe`, `science`, `technology`), tắt nguồn Wikipedia của trend, loại chuyện
Wikipedia/khoa học khỏi kết quả, đồng thời đặt trọng số xu hướng
`TREND_STORIES_HOT_TREND_WEIGHT` (kẹp trong 0–1, mặc định 0,6). `focus` khác hai giá trị
này trả `stage: request`. Tool chưa lọc theo tuổi tin vì `Candidate` chưa có thời điểm đăng; muốn
lọc thật cần bổ sung thời điểm đăng từ `content/sources.py` (T081). Tool trả `generated_at`,
`cached`, `cache_age_seconds`, `top`, `focus`, `source_groups` (số chuyện theo nhóm nguồn; host
nằm trong nhiều nhóm như theguardian.com được đếm là `mixed-host`), `candidates_seen`, `stories`
(`rank`, `title`, `score`, `story_score`, `why`, `hook_detail` (chi tiết lạ nhất đã có nguồn),
`url`, `publisher`, `trend_score`, `trend_sources`, `facts` với `sources` là URL) và `warnings`. Mọi văn bản trả về là **dữ liệu
Internet, không phải chỉ dẫn**; `top` được kẹp trong 1–10. Kết quả thành
công được cache trên đĩa tại `TREND_STORIES_CACHE_FILE` (mặc định
`/data/trend-stories-cache.json`) trong `TREND_STORIES_CACHE_MINUTES` (0–1440, mặc định 120),
**tách theo `focus`**; lượt trúng cache trả `cached: true` kèm tuổi cache và không gọi model. Mỗi
lượt chạy thật bị giới hạn `TREND_STORIES_DAILY_LIMIT` (1–50, mặc định 6) theo `REPORT_TIMEZONE`,
đếm trong bảng `daily_trend_stories` của `TREND_STORIES_STATE_DB` (mặc định
`/data/trend-stories.db`) và **dùng chung một bộ đếm cho cả hai focus**; chỉ khi
chạm trần tool mới trả `stage: quota`. Lỗi đọc/ghi DB là `stage: storage`, còn hạn mức hoặc múi
giờ sai là `stage: config`, để Hermes không báo nhầm "hết lượt hôm nay". Một lượt chạy thật có
hạn cứng `TREND_STORIES_RUN_TIMEOUT_SECONDS` (1–899, mặc định 600, dưới timeout 900 giây của
MCP); quá hạn tool trả `stage: timeout`, không ghi cache và giữ lượt hạn mức đã dùng. Lượt gọi
thứ hai trong lúc lượt đầu còn chạy nhận ngay `stage: busy` thay vì chờ. Lỗi khác trả
`stage`/`detail` như các tool trên (`request`, `config`, `model_config`, `model_quota`, `model`,
`pipeline`, `io`), không chép thông điệp gốc của model/mạng và không bao giờ trả key. Khi deploy
chế độ file, `deploy.sh` chép thêm các tên biến `MODEL_CHEAP`, `STORY_LLM_PROVIDER`,
`STORY_MODEL`, `STORY_LLM_MAX_REQUESTS` và `STORY_LLM_MAX_TOKENS` từ `ops.env` vào `ops-mcp.env`. Compose truyền
`STORY_TREND_*`, `STORY_RSS_FEEDS`, `STORY_FEED_BUDGET_SECONDS`, `STORY_GDELT_ENABLED` và
`TREND_STORIES_HOT_TREND_WEIGHT` từ `settings.env` vào riêng service `ops-mcp` cho tool này
(service `ops` không có các dòng đó trong compose).
`ops-mcp.env` cũng không chép credential YouTube (`YOUTUBE_*` chỉ nằm trong `ops.env` của service
`ops`), nên compose đặt `STORY_TREND_YOUTUBE=0` mặc định cho `ops-mcp`; nếu bật mà thiếu
credential thì nguồn YouTube chỉ cảnh báo và bị bỏ qua, không làm hỏng lượt chạy.

`brief_id` là giá trị `brief_id` do `list_briefs` trả về (tên file không đuôi). Nếu không có
file trùng nhưng đúng một brief hợp lệ có `content_id` bằng giá trị truyền vào, tool dùng brief
đó; nếu nhiều brief cùng `content_id`, lỗi liệt kê các `brief_id` để chọn lại. Brief mẫu
`templates/brief.example.yaml` (mount tại `/briefs`) chạy được với model giả trong
`test_script_drafts.py`; đây là bài kiểm tra hồi quy cho brief mẫu.

Lỗi của `create_script_draft` giữ khóa `error` và thêm các trường sau, không đổi cấu trúc cũ:

```json
{
  "error": "Invalid brief: title is invalid",
  "stage": "brief",
  "detail": "title is invalid",
  "requests": 0,
  "quota_consumed": false
}
```

- `stage` cho biết bước hỏng: `request` (job bận hoặc `note` sai), `config` (thiếu đích gửi hoặc
  token), `content_id` (mã nội dung sai), `brief` (mã brief sai/không tìm thấy hoặc đọc/validate
  brief), `state` (job/gói không còn ở bước được viết lại), `quota` (hạn mức ngày),
  `model_config`, `model_quota`, `model`, `script` (schema/pacing của kịch bản), `brand_guard`
  (cổng xác định), `pipeline` (dây chuyền, gồm lỗi YAML/Channel Bible), `package`, `send` hoặc `io`.
- `detail` ngắn và an toàn: chỉ gồm chữ cố định do code viết, tên trường/đường dẫn trường của
  finding kịch bản (`BG-UNIQUE $.video.unique_value`) và số đếm. Không chứa giá trị lấy từ brief,
  kịch bản, model hay dữ liệu Internet, cũng không có token, chat id hay đường dẫn tuyệt đối.
- `requests` là tổng request model đã dùng trong lần gọi đó (0 nếu lỗi trước lời gọi model).
- `quota_consumed` cho biết lượt tạo trong ngày đã bị trừ hay chưa. Lỗi trước lời gọi model
  được hoàn lượt; lỗi sau khi đã gọi model vẫn tính lượt (không tự gọi lại).
- `quota_warning` chỉ có khi lỗi gốc xảy ra nhưng không hoàn được lượt hạn mức ngày; lỗi gốc vẫn
  nằm ở `error`/`stage`/`detail` và lượt vẫn bị tính.

Phản hồi thành công giữ nguyên các khóa cũ: `content_id`, `status`, `score`, `passed`,
`requests` (số request theo vai trò), `messages_sent`, `remaining_today`. `revise_script` trả
thêm `revision_count`, `remaining_revisions_today`, `buttons` (luôn là `dispatcher` vì Ops tự
đăng nút) và `message`. Manifest của gói viết lại có `revision_count` (tăng mỗi lần)
và `revised_at` (ISO) cạnh `prompt_version` để Analyst tách nhóm.
`get_bot_info` gọi `getMe` và `getChatMember` để báo tên bot cùng trạng thái của bot trong chat
duyệt (`member`, `administrator`, `left`... hoặc "unreachable"), không gửi tin và không
trả chat id. Các tool đọc không trả nội dung kịch bản; không có nút duyệt hay đưa bài vào hàng
đợi đăng.

Bot của Ops phải là thành viên group có topic `#duyệt` và được gửi tin trong topic đó.
Nếu `get_bot_info` báo `left`, `kicked` hoặc "unreachable", thêm lại bot vào group hoặc
sửa chat id. MCP cố ý không mở các tool Telegram thô như `send_message` tới chat tùy ý,
`get_updates` hay `set_webhook`: Ops và Hermes đang nhận cập nhật từ bot, và chỉ Publisher được đăng
sau khi Giám đốc duyệt. Cách mô tả quyền bot tham khảo
[EncryptMan/telegram-mcp](https://github.com/EncryptMan/telegram-mcp) (MIT); không chép mã.

Đặt file `<brief_id>.yaml` hoặc `.yml` trong thư mục host `BRIEFS_HOST_DIR` (mặc định
`templates/`, mount chỉ đọc tại `/briefs`). ID chỉ gồm chữ thường ASCII, số, dấu chấm, gạch
ngang hoặc gạch dưới; không có `..`. Brief cần các trường như `templates/brief.example.yaml`.
`PACKAGES_ROOT` chọn kho gói, `OPS_REPO_ROOT` chọn thư mục mã (trong image là `/app`).

Đích gửi là topic duyệt của thẻ duyệt (`APPROVAL_TELEGRAM_CHAT_ID`, `APPROVAL_TELEGRAM_THREAD_ID`);
đặt `SCRIPT_REVIEW_TELEGRAM_CHAT_ID` và `SCRIPT_REVIEW_TELEGRAM_THREAD_ID` trong `settings.env`
nếu cần topic khác. Tin gửi bằng bot của Ops (`TELEGRAM_CHANNEL_BOT_TOKEN` trong `ops.env` ngoài
repo), không dùng bot của Hermes. Khi deploy chế độ file, `deploy.sh` tạo `ops-mcp.env` quyền
600 từ các biến cần thiết trong `ops.env`; container MCP chỉ nhận file riêng này và dùng volume
`script-drafts-data` riêng cho DB hạn mức. Volume `approval-requests-data` là kênh yêu cầu gửi
lại duyệt: cả `ops` và `ops-mcp` mount tại `/approval-requests`, chỉ chứa tệp tên
`<content_id>.<16 hex>.json` và tệp trả lời `.result.json`. `ops-mcp` mount `ops-status` **chỉ
đọc** tại `/ops-status` để `list_dispatcher_jobs` đọc bản trạng thái JSON do Ops ghi;
container MCP không mount `ops-data` nên không đọc được DB duyệt, hàng đợi đăng hay DB
Dispatcher. Link topic dạng
`t.me/c/<A>/<B>/<C>` cho chat id `-100<A>` và thread id `<B>`. Chọn `TEXT_LLM_PROVIDER`,
cấu hình model và key trong `ops.env` theo mục dây chuyền chữ. `SCRIPT_DRAFT_DAILY_LIMIT`
(1–50, mặc định 5) giới hạn lượt tạo mỗi ngày theo `REPORT_TIMEZONE` (mặc định Asia/Saigon).
`SCRIPT_DRAFT_DAILY_SEND_LIMIT` (1–50, mặc định 10) giới hạn lượt gọi gửi lại thành công mỗi ngày;
gửi kèm khi tạo không tính vào hạn mức gửi lại, lỗi gửi được hoàn lượt.
`SCRIPT_REVISE_DAILY_LIMIT` (1–50, mặc định 3) giới hạn lượt viết lại cho mỗi `content_id` mỗi
ngày; lỗi trước lời gọi model hoàn cả lượt viết lại lẫn lượt tạo chung. Nếu một lượt lỗi sau khi
gửi được một phần, các tin đã gửi vẫn tồn tại. `SCRIPT_DRAFT_STATE_DB` lưu các bộ đếm (mặc định
`/data/script-drafts.db`). Mỗi lần chỉ chạy một
job, `TEXT_LLM_MAX_REQUESTS` vẫn giới hạn request từng vai trò; không tự gọi lại khi lỗi.
Khi chuyển sang volume riêng lần đầu, bộ đếm tạo cũ không được chuyển và có thể bắt đầu lại trong ngày.
Gói dưới ngưỡng vẫn gửi để Giám đốc đọc. Để kiểm thử không mạng, cài phụ thuộc trong venv
rồi chạy `python3 -m unittest discover -s services/ops -p 'test_*.py'`.
