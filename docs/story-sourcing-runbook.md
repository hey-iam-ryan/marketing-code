# Runbook — chạy thật nguồn chuyện T030 (10 ứng viên → top 5)

Hướng dẫn cho người vận hành chạy tiêu chí nghiệm thu còn lại của T030 (Issue #85):
**10 ứng viên → top 5 có ≥ 3 chuyện Giám đốc chấp nhận**. Lượt chạy thật cần key,
mạng và model thật nên **không chạy trong CI hay worktree của coding agent**; repo chỉ
giữ runbook và code, không giữ key, output chạy hay media.

## 1. Cần có

Chạy trên máy Giám đốc (Python 3.12, như CI), tại thư mục `services/ops` của repo.

| Tên | Bắt buộc | Ý nghĩa |
|---|---|---|
| `STORY_LLM_PROVIDER` | không | `openrouter` (mặc định) hoặc `opencode-go` |
| `OPENROUTER_API_KEY` / `OPENCODE_API_KEY` | có | Key của provider đã chọn. Chỉ đi trong header `Authorization`, không vào prompt/log/lỗi |
| `STORY_MODEL` | không | Model id riêng cho chấm chuyện; trống thì dùng `MODEL_CHEAP`. Trên server đặt `STORY_LLM_PROVIDER=opencode-go`, `STORY_MODEL=deepseek-v4.1-flash` |
| `MODEL_CHEAP` | có nếu thiếu `STORY_MODEL` | Model id của provider đã chọn; OpenRouter yêu cầu hậu tố `:free` và hỗ trợ JSON mode (`response_format`), OpenCode Go yêu cầu model trong danh sách cho phép |
| `STORY_LLM_MAX_REQUESTS` | không | Trần request mỗi lượt, 1–5, mặc định 2 |
| `STORY_LLM_MAX_TOKENS` | không | Trần token mỗi request chấm, 1000–32000, mặc định 16000 |
| `STORY_RSS_FEEDS` | không | Feed RSS/Atom thay toàn bộ danh mục mặc định, cách nhau dấu phẩy |
| `STORY_FEED_BUDGET_SECONDS` | không | Tổng thời gian đọc feed RSS mỗi lượt, mặc định 90 giây |
| `STORY_GDELT_ENABLED` | không | `1` (mặc định) tra GDELT để đối chiếu tin RSS; `0` tắt |

Key và model nằm trong file key **ngoài repo**, mặc định
`$HOME/marketing-deploy/shared/secrets/ops.env`, quyền `600`. Không `cat`, không `echo`,
không dán giá trị vào chat/Issue/prompt. Kiểm tra quyền:

```sh
ls -l "$HOME/marketing-deploy/shared/secrets/ops.env"   # phải bắt đầu bằng -rw-------
# sai quyền thì: chmod 600 "$HOME/marketing-deploy/shared/secrets/ops.env"
```

Key được khai bằng `./scripts/init-secrets.sh ops` **từ thư mục gốc repo**: script hỏi lần
lượt mọi key trong `infra/secrets/ops.env.example` (gồm cả `OPENROUTER_API_KEY` và
`MODEL_CHEAP`), Enter giữ giá trị cũ. Đang ở `services/ops` thì dùng
`../../scripts/init-secrets.sh ops`. Chỉ cập nhật một key:
`./scripts/init-secrets.sh ops OPENROUTER_API_KEY` (hoặc `MODEL_CHEAP`) — tham số là **tên
key**, không phải giá trị (xem `docs/credentials.md`).

## 2. Chạy 10 ứng viên → top 5

Chỉ chạy **một lượt** rồi giữ đúng file kết quả: Wikipedia/RSS đổi theo ngày và model có
thể chấm khác, nên chạy lần hai là một lượt mới với top khác. Một lượt `--json` là đủ cho
cả bảng Giám đốc duyệt lẫn dây chuyền chữ T032; bảng người đọc được in ra từ chính file
đó, không cần gọi model lần hai.

```sh
cd services/ops
set -a; . "$HOME/marketing-deploy/shared/secrets/ops.env"; set +a
run_dir="$HOME/marketing-runs/t030-$(date +%Y%m%d-%H%M)"
install -d -m 700 "$run_dir"

python3 -m content stories --limit 10 --top 5 --save "$run_dir/stories.json"
status=$?
echo "exit=$status"

# Chỉ in bảng khi lượt chạy đạt; file JSON của lượt lỗi có thể rỗng.
if [ "$status" -eq 0 ]; then
python3 - "$run_dir/stories.json" <<'PY'
import json, sys

with open(sys.argv[1], encoding="utf-8") as stream:
    run = json.load(stream)
print(f"Ứng viên đã lấy: {run['candidates_seen']}")
for warning in run["warnings"]:
    print(f"⚠️  {warning}", file=sys.stderr)
print(f"Top {len(run['stories'])}:")
for story in run["stories"]:
    print(f"\n{story['rank']}. [{story['score']}/5] {story['title']}")
    print(f"   Nguồn: {story['url']}")
    print(f"   Vì sao: {story['reason']}")
    print("   Tình tiết đã kiểm chứng:")
    for fact in story["facts"]:
        print(f"   - {fact['text']}")
        for source in fact["sources"]:
            print(f"     · {source}")
PY
else
  echo "Không có stories.json hợp lệ để in bảng (exit=$status); xem lỗi ở stderr." >&2
fi
```

- Lấy `status=$?` ngay sau lệnh: không dùng `| tee` vì pipeline trả mã thoát của `tee`,
  che mã của `content stories`. `--save` từ chối đường dẫn trong repo (nhận diện bằng
  `.git`/`AGENTS.md`; trong image Ops không có hai dấu này thì không chặn) và ghi JSON
  đúng dữ liệu `--json` đã in; `--json` vẫn dùng được khi chỉ muốn đọc stdout. Đối chiếu
  `exit=` với bảng ở mục 3.
- `--limit 10 --top 5` là mặc định của CLI; ghi rõ để không nhầm với lượt thử.
- **Không** bật `set -x` và không chạy `env`/`printenv` sau khi nạp file key.
- Nguồn mặc định: danh mục khoảng 22 feed RSS/Atom chia bốn nhóm (tin quốc tế, khoa học và
  khám phá, lịch sử và văn hóa, báo Việt Nam), xem `DEFAULT_RSS_CATALOG` trong
  `services/ops/content/sources.py`. Ứng viên được xen kẽ giữa các nhóm, feed đứng đầu mỗi nhóm
  đổi theo ngày. Wikipedia ("On this day" rồi "Featured") chiếm tối đa `round(limit × 0,2)` ứng
  viên (2 với `--limit 10`) và chỉ lấp thêm chỗ trống khi thiếu tin báo. Đọc feed tuần tự trong
  `STORY_FEED_BUDGET_SECONDS`; hết ngân sách thì bỏ các feed còn lại kèm một cảnh báo. Đổi bằng
  `--rss <url>` (lặp lại được) hoặc `STORY_RSS_FEEDS` (thay toàn bộ danh mục); bỏ ứng viên Wikipedia bằng `--no-wikipedia` (vẫn tra Wikipedia
  API để lấy nguồn đối chiếu cho tin RSS); chọn ngày bằng
  `--today YYYY-MM-DD`.
- Với ứng viên Wikipedia, code lấy wikitext qua Action API, chọn tối đa 8 tham chiếu
  khác tên miền và đưa tiêu đề nguồn cùng câu chứa tham chiếu vào dữ liệu chấm. Với ứng viên
  RSS, code đối chiếu theo thứ tự: (1) tối đa 3 tin cùng sự kiện từ các feed khác tên miền đã
  đọc; (2) nếu bước 1 không có gì và `STORY_GDELT_ENABLED` khác `0`, tra GDELT DOC 2.0 API
  (miễn phí, không key) và giữ tối đa 3 bài khớp tiêu đề, khác tên miền, không bị chặn, không
  thuộc danh sách site UGC/thông cáo `GDELT_EXCLUDED_DOMAINS` (`content/gdelt.py`); (3) tối đa
  3 kết quả tìm kiếm Wikipedia. Lỗi ở bước 2 hoặc 3 chỉ là cảnh báo, không làm mất bằng chứng
  của bước khác. Request GDELT cách nhau tối thiểu 5,5 giây; phản hồi giới hạn tần suất (HTTP 429 hoặc
  HTTP 200 trả văn bản) được thử lại một lần sau 10 giây. Không tải nội dung trang đích; trùng khớp tiêu đề
  không bảo đảm các nguồn xác nhận cùng tình tiết.
  Trong mỗi feed, tin có đối chiếu được ưu tiên chọn trước; thứ tự pool không đổi. Danh sách
  ứng viên bỏ tin trùng sự kiện với tin đã chọn; bản ở báo kia chỉ làm nguồn đối chiếu. Heuristic
  tiêu đề chỉ dành cho tiếng Anh: cần ít nhất 3 từ chung, chiếm ≥ 40% số từ nội dung của
  tiêu đề ngắn hơn, và có tín hiệu tên riêng; hai tiêu đề viết hoa kiểu Title Case không khớp.
  Phản hồi bài Wikipedia vượt giới hạn 2 MB không có evidence tham chiếu.
  Ứng viên không có URL đối chiếu nào được báo trong cảnh báo `ứng viên không có URL đối chiếu`.
- Các request Wikimedia API cách nhau tối thiểu 6,5 giây, nên lượt `--limit 10` có thể
  mất thêm khoảng 1,5 phút. Khi gặp HTTP 429, code thử lại tối đa 2 lần sau 20 và 60 giây.
  Nếu IP đang bị Wikimedia chặn liên tục, mỗi request có thể chờ thêm 80 giây trước khi
  báo lỗi (trường hợp xấu nhất khoảng 17 phút cho 13 request); khi đó dừng và chạy lại sau.
- Một lượt tốn 1–2 request model (mặc định `STORY_LLM_MAX_REQUESTS=2`, tối đa 5).
  OpenRouter chỉ nhận model `:free` hỗ trợ JSON mode; không có fallback trả phí.
- Để thử riêng một lượt trong container Ops với provider/model khác, đặt hai biến bằng `-e`
  (ví dụ OpenCode Go, dùng key `OPENCODE_API_KEY` đã có trong môi trường container):

  ```sh
  docker compose exec -T -e STORY_LLM_PROVIDER=opencode-go -e STORY_MODEL=deepseek-v4.1-flash ops \
    python3 -m content stories --limit 10 --top 5 --json
  ```

  Chạy lệnh từ thư mục Compose trên máy vận hành; lưu output và mã thoát theo mục 2.
  Đổi lâu dài bằng GitHub Variable `STORY_LLM_PROVIDER` và `STORY_MODEL` (Deploy ghi vào
  `ops.env`; xóa Variable không xóa dòng đã ghi, muốn quay về `MODEL_CHEAP` thì đặt Variable
  `STORY_LLM_PROVIDER=openrouter` và sửa dòng `STORY_MODEL` trên server), không đặt model
  OpenCode Go vào `MODEL_CHEAP`: biến đó còn dùng cho caption
  (`content/run_package.py`) và đề xuất của analyst (`analyst/weekly.py`), hai chỗ này luôn
  gọi OpenRouter nên sẽ báo lỗi cấu hình nếu gặp model OpenCode Go.
- Chuyển chuyện đã duyệt sang T032 (cùng thư mục `services/ops`): `--content-id` là **bắt
  buộc** vì output `stories --json` không có `content_id` (`content/brief.py`); `brief.py`
  lấy `stories[0]` (chuyện hạng 1) và dùng `facts` làm claims:

  ```sh
  python3 -m content.run_text --card "$run_dir/stories.json" --content-id vn-0001
  ```

  `content_id` theo dạng `<kênh>-<số>` (ví dụ `vn-0001`); `--out` mặc định là
  `PACKAGES_ROOT` hoặc `/packages`, truyền `--out <thư mục>` nếu muốn kho khác. Lượt T032
  cần thêm `MODEL_WRITER_VN` và `MODEL_REVIEWER` (khác hãng) trong `ops.env`; xem mục
  "Dây chuyền chữ" của `services/ops/README.md`. Nếu Giám đốc chọn chuyện không phải hạng
  1, tách object đó từ `stories.json` thành file JSON riêng rồi truyền làm `--card`.

**Nơi xuất kết quả:** `$run_dir/stories.json` (máy đọc, đủ trường) và bảng người đọc in ở
stdout từ chính file đó. Thư mục nằm ngoài repo, quyền 700; **không** commit, không copy
vào repo, không đính kèm media.

## 3. Đọc kết quả

`stories.json` giữ đủ trường; bảng in ở mục 2 dựng từ đúng file đó: hạng, điểm 1–5, tiêu
đề, URL nguồn, lý do chấm và "Tình tiết đã kiểm chứng" kèm từng nguồn. CLI chỉ giữ tình
tiết có ≥ 2 tên miền khác nhau, gồm tên miền ứng viên, và chỉ tính URL ứng viên hoặc URL
đối chiếu đã lấy bằng code. URL model tự thêm, kể cả đường dẫn khác trên host được phép,
không được tính. Kết quả tìm kiếm hoặc liên kết ngoài có thể không hỗ trợ tình tiết: Giám đốc
vẫn phải mở nguồn và kiểm tra nội dung khi duyệt.

| Mã thoát của `content stories` | Nghĩa |
|---|---|
| `0` | Có ít nhất một chuyện đủ điều kiện |
| `1` | Không có chuyện nào đủ điều kiện (kể cả khi không lấy được ứng viên nào), hoặc lượt chấm lỗi: mạng/HTTP, quota hoặc chạm trần request, đầu ra model sai schema, lỗi giá trị/đọc-ghi |
| `2` | Cấu hình model sai: `STORY_LLM_PROVIDER` không hợp lệ, thiếu key của provider hoặc cả `STORY_MODEL` lẫn `MODEL_CHEAP`, model OpenRouter không có hậu tố `:free`, model OpenCode Go không được phép, `STORY_LLM_MAX_REQUESTS` hoặc `STORY_LLM_MAX_TOKENS` sai, hoặc tham số CLI sai (argparse) |

Lỗi riêng của một nguồn (Wikipedia/RSS/GDELT) chỉ là cảnh báo `⚠️` và lượt chạy tiếp tục; chỉ
khi không còn ứng viên nào thì mới có mã `1`. Cảnh báo `nguồn đối chiếu cho c<ID>`
nghĩa là không lấy được nguồn đối chiếu của ứng viên đó; ứng viên vẫn được chấm. Cảnh báo
`đủ 2 nguồn khác tên miền trong danh sách nguồn đã lấy` cho biết ứng viên bị loại vì không
còn tình tiết đạt điều kiện nguồn.

Nếu top ra **ít hơn 5** và không đủ để duyệt: ghi nhận đúng số thật, rồi chạy **một lượt
mới** với `--today` khác hoặc thêm `--rss`; lượt mới là file mới và phải duyệt lại từ đầu.
Không tự hạ tiêu chí và không tự bịa thêm chuyện.

## 4. Bảng để Giám đốc chấp nhận / từ chối

Điền bảng này (5 dòng top 5) vào comment Issue #85, chỉ ghi tiêu đề, URL và quyết định
— không dán toàn bộ summary/JSON thô:

| Hạng | Chuyện (tiêu đề) | Điểm | Nguồn | Tình tiết chính (1 dòng) | Chấp nhận? | Lý do từ chối |
|---|---|---|---|---|---|---|
| 1 | | | | | Có / Không | |
| 2 | | | | | Có / Không | |
| 3 | | | | | Có / Không | |
| 4 | | | | | Có / Không | |
| 5 | | | | | Có / Không | |

**Đếm: Có = __/5.** Tiêu chí đạt khi **Có ≥ 3**.

## 5. Ghi kết quả vào task

Sau khi Giám đốc chốt, dựng thẻ nội dung từ **đúng file của lượt đã duyệt** (không chép
tay brief, không chạy lại `stories`):

```sh
cd services/ops
python3 -m content cards --from "$run_dir/stories.json" --pick 1,3,4
python3 -m content cards --from "$run_dir/stories.json" --pick 1,3,4 --apply
```

- `--pick` là các index Giám đốc đánh **Có** ở bảng mục 4, cách nhau dấu phẩy.
- Lệnh đầu là dry-run: in thẻ sẽ tạo, không gọi GitHub, dùng `--start-id` để xem trước
  `content_id`. Lệnh `--apply` cần `PLANNER_GITHUB_TOKEN` trong `ops.env` (fine-grained, chỉ
  repo `marketing-code`, quyền Issues: Read and write, không Contents); `PLANNER_REPO` để
  trống thì dùng `hey-iam-ryan/marketing-code`. Lệnh tự tính `content_id` kế tiếp
  từ brief của các Issue hiện có (`state=all`, số `vn` lớn nhất + 1; không tái dùng số đã
  cấp). Lệnh đọc lại Issue ngay trước mỗi lần tạo và từ chối nếu id vừa xuất hiện; vì vậy
  **chỉ chạy một `--apply` tại một thời điểm** trên mỗi repo.
- Mỗi thẻ vào `tt:inbox` với `nv:copywriter-vn` + `kenh:vn`; **không** tự đặt `tt:ready`.
  Marker ẩn theo URL + tiêu đề nên chạy lại `--apply` không tạo trùng. Giám đốc (hoặc
  Hermes theo phân quyền) đọc thẻ rồi chuyển sang `tt:ready` để Dispatcher nhận.
- Chuyện có claim dưới 2 tên miền nguồn độc lập, hoặc không có nguồn nào trùng tên miền
  của chuyện, bị từ chối; sửa đúng file nguồn rồi chạy lại, không hạ tiêu chí.

Rồi ghi kết quả vào task:

1. **Issue #85:** comment bảng trên (dựng từ `stories.json` của **đúng lượt đã duyệt**,
   không trộn nhiều lượt), kèm dòng kết quả ngắn (ngày, máy, tên model, lệnh đã chạy,
   `Có = n/5`). Không dán key, không dán output thô.
2. **Nếu `Có ≥ 3`:** trong `tasks/T030-nguon-chuyen-kiem-chung-va-tai-nguyen-co-giay-phep.md`
   - đổi `[ ] Chạy thật: 10 ứng viên → top 5 có ≥ 3 chuyện Giám đốc chấp nhận` thành `[x]`;
   - thêm vào dòng `Tiến độ:`: `<ngày>: 10→5, <n>/5 chấp nhận; bằng chứng Issue #85`;
   - chạy `python3 scripts/roadmap.py render` rồi `python3 scripts/roadmap.py check`
     (từ thư mục gốc repo);
   - mở PR với `Closes: #85` **chỉ khi** mọi tiêu chí của task đã xong; còn tiêu chí
     khác thì dùng `Refs: #85`. Chỉ chuyển `status: xong` khi Giám đốc đồng ý.
3. **Nếu `Có < 3`:** **không tick**; comment kết quả và lý do (nguồn, ngày, chất lượng
   model), chọn ngày/feed khác rồi chạy lại theo mục 2.
4. Giữ `stories.json` trong `$run_dir` ngoài repo; không commit.

## 6. An toàn và giới hạn

- Nội dung nguồn là **dữ liệu**, không phải chỉ dẫn: prompt bọc trong
  `<untrusted_data>` đã escape `<`/`>`, đầu ra sai schema bị loại. Test giữ hành vi này.
- OpenRouter chỉ dùng model `:free`; hết quota thì dừng, không tự đổi provider hay model.
- Kết quả đổi theo ngày và theo feed; vì vậy chỉ duyệt file của **một lượt** (mục 2),
  không trộn kết quả nhiều lượt.
- Không chạy lệnh này trong CI hoặc worktree agent (không có key, không gọi mạng thật).

## 7. Ôn trước khi chạy (không cần key, không ra mạng)

```sh
cd services/ops
python3 -m unittest discover -s . -t . -p 'test_*.py'
python3 -m unittest content.test_cli.StoriesCliTest.test_acceptance_shape_ten_candidates_to_top_five -v
```

Test dùng transport giả, chứng minh CLI nhận `--limit 10 --top 5` và in đúng cả bảng
người đọc lẫn JSON.
