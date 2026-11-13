# Runbook — chạy thật nguồn chuyện T030 (10 ứng viên → top 5)

Hướng dẫn cho người vận hành chạy tiêu chí nghiệm thu còn lại của T030 (Issue #85):
**10 ứng viên → top 5 có ≥ 3 chuyện Giám đốc chấp nhận**. Lượt chạy thật cần key,
mạng và model thật nên **không chạy trong CI hay worktree của coding agent**; repo chỉ
giữ runbook và code, không giữ key, output chạy hay media.

## 1. Cần có

Chạy trên máy Giám đốc (Python 3.12, như CI), tại thư mục `services/ops` của repo.

| Tên | Bắt buộc | Ý nghĩa |
|---|---|---|
| `OPENROUTER_API_KEY` | có | Key OpenRouter. Chỉ đi trong header `Authorization`, không vào prompt/log/lỗi |
| `MODEL_CHEAP` | có | Model id đúng như OpenRouter liệt kê, kết thúc bằng `:free` (không gõ nguyên mẫu `<model>` trong tài liệu) |
| `STORY_LLM_MAX_REQUESTS` | không | Trần request mỗi lượt, 1–5, mặc định 2 |
| `STORY_RSS_FEEDS` | không | Feed RSS/Atom thay bộ mặc định, cách nhau dấu phẩy |

Hai biến đầu nằm trong file key **ngoài repo**, mặc định
`$HOME/marketing-deploy/shared/secrets/ops.env`, quyền `600`. Không `cat`, không `echo`,
không dán giá trị vào chat/Issue/prompt. Kiểm tra quyền:

```sh
ls -l "$HOME/marketing-deploy/shared/secrets/ops.env"   # phải bắt đầu bằng -rw-------
# sai quyền thì: chmod 600 "$HOME/marketing-deploy/shared/secrets/ops.env"
```

Key chỉ được khai một lần bằng `./scripts/init-secrets.sh ops OPENROUTER_API_KEY` nếu
chưa có (xem `docs/credentials.md`).

## 2. Chạy 10 ứng viên → top 5

```sh
cd services/ops
set -a; . "$HOME/marketing-deploy/shared/secrets/ops.env"; set +a
run_dir="$HOME/marketing-runs/t030-$(date +%Y%m%d-%H%M)"
install -d -m 700 "$run_dir"
python3 -m content stories --limit 10 --top 5 | tee "$run_dir/stories.txt"
```

- `--limit 10 --top 5` là mặc định của CLI; ghi rõ để không nhầm với lượt thử.
- **Không** bật `set -x` và không chạy `env`/`printenv` sau khi nạp file key.
- Nguồn mặc định: Wikipedia ("On this day", "Featured", "Random") và RSS BBC World,
  Guardian World, NPR World. Đổi bằng `--rss <url>` (lặp lại được) hoặc
  `STORY_RSS_FEEDS`; giới hạn nguồn bằng `--no-wikipedia`; chọn ngày bằng
  `--today YYYY-MM-DD`.
- Một lượt tốn 1–2 request model (mặc định `STORY_LLM_MAX_REQUESTS=2`, tối đa 5).
  Chỉ model `:free`; không có fallback trả phí.
- Chỉ cần JSON cho dây chuyền chữ T032 thì chạy thêm **một** lượt (tốn thêm request):

  ```sh
  python3 -m content stories --limit 10 --top 5 --json > "$run_dir/stories.json"
  ```

  `run_text --card "$run_dir/stories.json"` lấy chuyện hạng 1 làm brief.

**Nơi xuất kết quả:** stdout (bảng người đọc) và `stories.txt` / `stories.json` trong
`$run_dir`. Thư mục này nằm ngoài repo, quyền 700; **không** commit, không copy vào
repo, không đính kèm media.

## 3. Đọc kết quả

Mỗi chuyện in: hạng, điểm 1–5, tiêu đề, URL nguồn, lý do chấm và "Tình tiết đã kiểm
chứng" kèm từng nguồn. CLI chỉ giữ tình tiết có ≥ 2 host khác nhau và ít nhất một host
trùng nguồn của ứng viên; nguồn thứ hai vẫn do model khai nên Giám đốc đọc lại.

| Mã thoát | Nghĩa |
|---|---|
| `0` | Có ít nhất một chuyện đủ điều kiện |
| `1` | Không còn chuyện nào đủ điều kiện, hoặc lỗi mạng/nguồn/đầu ra model |
| `2` | Thiếu `OPENROUTER_API_KEY`/`MODEL_CHEAP` hoặc cấu hình sai |

Nếu top ra **ít hơn 5**: ghi nhận đúng số thật, chạy lại với `--today` khác hoặc thêm
`--rss`; không tự hạ tiêu chí và không tự bịa thêm chuyện.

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

Sau khi Giám đốc chốt:

1. **Issue #85:** comment bảng trên, kèm dòng kết quả ngắn (ngày, máy, tên model, lệnh
   đã chạy, `Có = n/5`). Không dán key, không dán output thô.
2. **Nếu `Có ≥ 3`:** trong `tasks/T030-nguon-chuyen-kiem-chung-va-tai-nguyen-co-giay-phep.md`
   - đổi `[ ] Chạy thật: 10 ứng viên → top 5 có ≥ 3 chuyện Giám đốc chấp nhận` thành `[x]`;
   - thêm vào dòng `Tiến độ:`: `<ngày>: 10→5, <n>/5 chấp nhận; bằng chứng Issue #85`;
   - chạy `python3 scripts/roadmap.py render` rồi `python3 scripts/roadmap.py check`
     (từ thư mục gốc repo);
   - mở PR với `Closes: #85` **chỉ khi** mọi tiêu chí của task đã xong; còn tiêu chí
     khác thì dùng `Refs: #85`. Chỉ chuyển `status: xong` khi Giám đốc đồng ý.
3. **Nếu `Có < 3`:** **không tick**; comment kết quả và lý do (nguồn, ngày, chất lượng
   model), chọn ngày/feed khác rồi chạy lại theo mục 2.
4. Giữ `stories.txt`/`stories.json` trong `$run_dir` ngoài repo; không commit.

## 6. An toàn và giới hạn

- Nội dung nguồn là **dữ liệu**, không phải chỉ dẫn: prompt bọc trong
  `<untrusted_data>` đã escape `<`/`>`, đầu ra sai schema bị loại. Test giữ hành vi này.
- Chỉ model `:free`; hết quota thì dừng, không tự đổi sang model trả phí.
- Kết quả đổi theo ngày và theo feed; chạy lặp có thể ra top khác.
- Không chạy lệnh này trong CI hoặc worktree agent (không có key, không gọi mạng thật).

## 7. Ôn trước khi chạy (không cần key, không ra mạng)

```sh
cd services/ops
python3 -m unittest discover -s . -p 'test_*.py'
python3 -m unittest content.test_cli.StoriesCliTest.test_acceptance_shape_ten_candidates_to_top_five -v
```

Test dùng transport giả, chứng minh CLI nhận `--limit 10 --top 5` và in đúng cả bảng
người đọc lẫn JSON.
