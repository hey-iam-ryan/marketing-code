# Runbook dry-run T019 — một tuần đường đăng

Tài liệu cho người chạy (Giám đốc/Hậu). Đây là bản đầy đủ cho tuần chạy thật; bản chuẩn bị
ngắn trước đó ở `docs/dry-run-t019-runbook.md` vẫn dùng được để xem nhanh phạm vi.

Chỉ ghi **tên** biến. Không dán token, giá trị key, ID chat hay log thô vào Issue, chat,
ảnh chụp màn hình. Mọi lệnh dưới đây chạy trên server, trong thư mục
`~/marketing-deploy/current`, trừ khi có ghi chú khác.

## 1. Mục tiêu

Chạy đường đăng ở chế độ thử trong 7 ngày liên tiếp và thu bằng chứng cho bốn tiêu chí
T019 (Issue #27):

1. Một gói đi trọn từ lệnh đăng tới đã đăng, không trùng.
2. Tắt máy/khởi động lại giữa chừng không gây đăng trùng.
3. Có test hoặc hướng dẫn chạy thử.
4. Không có bí mật trong code, log hay Issue.

Chỉ Publisher (code) đăng, và chỉ sau khi Giám đốc duyệt. Hermes và coding agent không
tự đăng bài.

## 2. Phạm vi và hiện trạng kỹ thuật

| Nền tảng | Cách chạy trong dry-run | Trạng thái |
|---|---|---|
| Telegram Channel | Tự động: duyệt trong topic `#duyệt` → `OpsQueue` → `runner.py` đăng chữ | Đã gắn runner (T038, PR #140) |
| YouTube | Riêng tư, một video, qua `scripts/ops-publish-trial.py` | Client có (T014) nhưng **chưa gắn** vào vòng lặp `runner.py` |
| X | Web Intent: Ops dựng link, Giám đốc tự đính media rồi bấm đăng | Có bộ dựng link (T016) nhưng **chưa gắn** vào `runner.py` |
| Facebook | — | **Ngoài phạm vi** (T015 hoãn, quyết định D5) |

- **YouTube luôn riêng tư** (`privacyStatus=private`). D2 (audit API YouTube) còn chờ, nên
  dry-run **không** đăng công khai, không gỡ cờ riêng tư.
- Telegram Channel là đường tự động duy nhất. Vì vậy tiêu chí "một gói đi trọn" được
  chứng minh đầy đủ nhất trên Telegram; YouTube và X dùng đường thử riêng, vẫn qua đúng
  hàng đợi/duyệt và vẫn ghi bằng chứng.
- `publish_due` chưa lọc theo tài khoản. Hàng đợi `/data/ops.db` trong tuần này **chỉ** được
  chứa tài khoản `telegram-channel` (không trộn job YouTube/Facebook).

## 3. Phụ thuộc phải merge trước

Các bước dưới đây cần các PR sau **đã merge vào `main` và đã deploy**:

| Việc | PR / task | Cần cho bước |
|---|---|---|
| Nút ✅/❌ Duyệt trên Telegram | T021, PR #124 | Gửi và bấm duyệt gói Telegram |
| Dispatcher (kịch bản/gói tự động) | T033, PR #125 | Chỉ cần nếu Giám đốc chọn bật `DISPATCHER_ENABLED`; không bắt buộc cho đường duyệt tay |
| Gắn Telegram Channel vào runner | T038, PR #140 | Đăng job đã duyệt lên kênh |
| Client YouTube / Telegram + X | T014 (#22), T016 (#24), T017 (#25) | Đăng thử YouTube và dựng link X |

Kiểm tra nhanh trên server trước khi làm bất cứ bước nào:

```sh
cd ~/marketing-deploy/current
git log --oneline -5
test -f services/ops/approvals.py && echo "có approvals (T021)"
test -f services/ops/dispatcher.py && echo "có dispatcher (T033)"
grep -q "build_telegram_channel" services/ops/runner.py && echo "có binding Telegram (T038)"
```

Tại thời điểm viết runbook này (2026-11-14), `origin/main` đã có PR #124, #125 và #140.
Nếu bản deploy đang chạy cũ hơn, phải deploy lại `main` trước; không tiếp tục với bản cũ.

**Hai cờ mặc định TẮT.** Chỉ Giám đốc được đặt `APPROVAL_ENABLED=1` hoặc
`DISPATCHER_ENABLED=1`, và quyết định đó phải ghi vào Issue #27 (ngày, người quyết định,
lý do). Không bật Dispatcher chỉ để "đủ bộ" nếu đường duyệt tay đã đủ cho dry-run.

## 4. Điều kiện trước khi bắt đầu

- [ ] `~/marketing-deploy/shared/settings.env` và `shared/secrets/ops.env` tồn tại; file key
      quyền `600`, thư mục `shared/secrets` quyền `700`.
- [ ] Có **kênh Telegram riêng để thử** (không dùng kênh thật), bot Ops là admin và đăng được.
- [ ] Có group với Topics, topic `#duyệt`; bot Ops là thành viên và gửi được trong topic.
- [ ] `ops.env` có `TELEGRAM_CHANNEL_BOT_TOKEN`, `TELEGRAM_OWNER_ID` (ID số của Giám đốc).
      Nếu bật Dispatcher: thêm `PLANNER_GITHUB_TOKEN` (fine-grained chỉ `marketing-code`, Issues: Read and write, không Contents).
- [ ] `settings.env` có các tên biến ở mục 5.2; `PACKAGES_ROOT=/packages`;
      `APPROVAL_TARGET_QUEUES=telegram-channel=/data/ops.db`.
- [ ] Có ít nhất một gói thử `state: packaged` trong `/packages/<content_id>/`, có
      `captions/telegram.txt`, `captions/youtube.txt`, `captions/x.txt`, và `manifest.targets`
      chứa `telegram-channel`.
- [ ] Chạy `bash scripts/ops-preflight.sh` và xử lý hết mục ❌ (xem mục 5.5).
- [ ] Chạy test cục bộ dưới đây; tất cả phải đạt:

  ```sh
  cd ~/marketing-deploy/current
  python3 -m unittest discover -s services/ops -p 'test_*.py'
  python3 -m unittest discover -s scripts -p 'test_*.py'
  bash scripts/test-ops-preflight.sh
  ```

- [ ] Sao lưu DB trước khi sửa bất cứ thứ gì (lệnh ở mục 7.1).

## 5. Lệnh vận hành

### 5.1. Deploy

Cách chuẩn: merge PR vào `main`, đặt GitHub Variable `DEPLOY_ENABLED=true`, rồi chạy
workflow Deploy:

```sh
gh workflow run deploy.yml --repo hey-iam-ryan/marketing-code
gh run list --repo hey-iam-ryan/marketing-code --workflow deploy.yml --limit 3
```

Cách thủ công trên server (chỉ khi có checkout mã nguồn trong `~/marketing-deploy/src`):

```sh
cd ~/marketing-deploy/src
GITHUB_SHA="$(git rev-parse HEAD)" bash scripts/deploy.sh
```

`deploy.sh` chạy healthcheck; lỗi thì tự rollback về release trước. Sau khi deploy:

```sh
cd ~/marketing-deploy/current/infra
docker compose ps
docker compose logs --tail=50 ops
```

Không chạy deploy chỉ để kiểm tra tài liệu.

### 5.2. Bật/tắt cờ và cấu hình

Sửa **file cấu hình trên server**, không sửa `infra/.env` (đó là symlink do deploy tạo):

```sh
$EDITOR ~/marketing-deploy/shared/settings.env
```

Các dòng cần có cho Telegram (giá trị chỉ đặt trên server, không dán vào chat):

```text
PACKAGES_ROOT=/packages
APPROVAL_ENABLED=1
APPROVAL_TELEGRAM_CHAT_ID=<id số của group #duyệt>
APPROVAL_TELEGRAM_THREAD_ID=<id số của topic #duyệt>
APPROVAL_STATE_DB=/data/ops-approvals.db
APPROVAL_TARGET_QUEUES=telegram-channel=/data/ops.db
TELEGRAM_CHANNEL_CHAT_ID=<@kenh_thu_nghiem hoặc ID -100...>
TELEGRAM_CHANNEL_TARGET=telegram-channel
DISPATCHER_ENABLED=
DISPATCHER_GITHUB_REPO=
```

`TELEGRAM_CHANNEL_BOT_TOKEN` và `TELEGRAM_OWNER_ID` nằm trong `shared/secrets/ops.env`
(quyền 600), không nằm trong `settings.env`. Cập nhật một key mà không lộ giá trị:

```sh
cd ~/marketing-deploy/current
DEPLOY_DIR="$HOME/marketing-deploy" ./scripts/init-secrets.sh ops TELEGRAM_CHANNEL_BOT_TOKEN
DEPLOY_DIR="$HOME/marketing-deploy" ./scripts/init-secrets.sh ops TELEGRAM_OWNER_ID
```

Áp dụng cấu hình bằng cách tạo lại container (restart không nạp lại env):

```sh
cd ~/marketing-deploy/current/infra
docker compose up -d ops
docker compose logs --tail=50 ops | grep -E "Ops bắt đầu|Telegram|tắt|không hợp lệ"
```

Log đúng phải có dòng `Ops bắt đầu; đã gắn Telegram Channel qua tài khoản telegram-channel`.
Không được có `Đăng Telegram tắt`, `Duyệt Telegram tắt: APPROVAL_ENABLED chưa bật` hay
`Cấu hình duyệt Telegram không hợp lệ`.

Tắt sau dry-run: đặt `APPROVAL_ENABLED=` và `TELEGRAM_CHANNEL_CHAT_ID=` rồi
`docker compose up -d ops`. Giữ `DISPATCHER_ENABLED=` trống.

### 5.3. Gửi yêu cầu duyệt thủ công (khi Dispatcher tắt)

Đường duyệt tay dùng `ApprovalService.post_request` một lần trong container. Đây là API có
thật nhưng **chưa được chạy thử trên server** trước T019; nếu lỗi, dừng và ghi lại, không
sửa DB tay. Chỉ chạy khi `APPROVAL_ENABLED=1`.

```sh
cd ~/marketing-deploy/current/infra
docker compose exec -T ops python3 - <<'PY'
import os

from approvals import ApprovalService, ApprovalStore, approval_settings_from_env
from ops_queue import OpsQueue

settings = approval_settings_from_env(os.environ)
if settings is None:
    raise SystemExit("APPROVAL_ENABLED chưa bật")

by_path = {}
accounts = {}
store = ApprovalStore(settings.state_db)
try:
    for account, path in settings.target_queues.items():
        queue = by_path.setdefault(path, OpsQueue(path))
        accounts[account] = queue
    service = ApprovalService(
        settings,
        store,
        accounts,
        bot_token=os.environ["TELEGRAM_CHANNEL_BOT_TOKEN"],
        packages_root=os.environ.get("PACKAGES_ROOT"),
    )
    try:
        request = service.post_request("vn-0001")
        print("Đã gửi yêu cầu duyệt:", request.short_id)
    finally:
        service.close()
finally:
    for queue in by_path.values():
        queue.close()
PY
```

Thay `vn-0001` bằng `content_id` của gói thử. Kiểm tra gói trước khi gửi:

```sh
docker compose exec -T ops python3 - <<'PY'
import package

root = package.packages_root()
manifest = package.read_manifest(root, "vn-0001")
print("state:", manifest["state"])
print("targets:", manifest.get("targets"))
print("hash:", package.current_hash_of("vn-0001", root))
PY
```

Giám đốc bấm ✅ trên tin nhắn trong `#duyệt`. Người khác bấm phải bị từ chối và không tạo
job.

Nếu Giám đốc quyết định bật Dispatcher, đặt `DISPATCHER_ENABLED=1`, giữ
`APPROVAL_ENABLED=1`, rồi `docker compose up -d ops`. `DISPATCHER_GITHUB_REPO` để trống thì
dùng `hey-iam-ryan/marketing-code`; thẻ phải có **cả** `tt:ready` và `loai:noi-dung`, kèm
khối brief YAML; vẫn chỉ Giám đốc bấm được.

### 5.4. Pause / resume

`pause()` **hủy mọi job `queued`** chưa chạy. `resume()` chỉ bỏ cờ, **không** khôi phục job
đã hủy: phải duyệt lại. Không có CLI riêng, dùng Python trong container:

```sh
cd ~/marketing-deploy/current/infra

# Tạm dừng
docker compose exec -T ops python3 - <<'PY'
from ops_queue import OpsQueue

queue = OpsQueue("/data/ops.db")
try:
    print("Đã hủy job queued:", queue.pause())
finally:
    queue.close()
PY

# Bỏ tạm dừng
docker compose exec -T ops python3 - <<'PY'
from ops_queue import OpsQueue

queue = OpsQueue("/data/ops.db")
try:
    queue.resume()
    print("Đã bỏ tạm dừng; job đã hủy phải duyệt lại")
finally:
    queue.close()
PY
```

Pause không hủy job đang `sending`; bài đang gửi dở sẽ hoàn tất.

### 5.5. Đọc trạng thái hàng đợi (chỉ đọc)

Dùng lệnh trạng thái chỉ đọc của Ops (không cần viết SQL, không sửa DB):

```sh
cd ~/marketing-deploy/current/infra
docker compose exec -T ops python3 -m ops_status
docker compose exec -T ops python3 -m ops_status --json   # cho Hermes /status hoặc script
```

- Lệnh đọc `DISPATCHER_STATE_DB`, `APPROVAL_STATE_DB` và các hàng đợi trong
  `OPS_REPORT_QUEUES` / `APPROVAL_TARGET_QUEUES`; mọi DB mở bằng URI `mode=ro`, không
  migrate, không ghi. DB chưa tồn tại hiện `chưa có` và không phải lỗi.
- In: job Dispatcher theo trạng thái, job đang chạy/lỗi (tuổi trong trạng thái, `last_error`
  đã bỏ URL/đường dẫn/token); yêu cầu duyệt đang chờ, số hết hiệu lực và số đã quyết định
  hôm nay; từng hàng đợi đăng với cờ pause, số job theo trạng thái và job `failed` kèm số
  lần thử/lần thử kế tiếp.
- Mã thoát: `0` bình thường, `1` có job lỗi hoặc đã dừng sau số lần thử tối đa (dùng được
  trong script), `2` cấu hình hoặc DB không đọc được. `--json` in cùng dữ liệu ở dạng máy
  đọc (version 1).

- `queued`: đã duyệt, chờ Publisher đăng.
- `sending`: đang gửi (cửa sổ rất ngắn).
- `sent`: đã đăng; `remote_id` là `message_id` của Telegram.
- `failed`: lỗi hẳn hoặc hash lệch; đọc `last_error` (không chứa token).
- `cancelled`: bị `/pause` hoặc ❌ hủy.

Fallback khi cần xem trực tiếp một DB cụ thể (vẫn chỉ đọc, không dùng `sqlite3` ở chế độ ghi):
`sqlite3 "file:$HOME/ops/ops-crash-test.db?mode=ro" "SELECT state, count(*) FROM jobs GROUP BY state;"`.

### 5.6. Preflight (chỉ đọc)

```sh
cd ~/marketing-deploy/current
bash scripts/ops-preflight.sh
```

Mặc định đọc `$HOME/marketing-deploy/shared/settings.env` và
`shared/secrets/ops.env`, rồi:

- kiểm tra **sự có mặt** của các tên biến bắt buộc (không in giá trị);
- in trạng thái `APPROVAL_ENABLED` / `DISPATCHER_ENABLED` (bật/tắt);
- kiểm tra thư mục DB hàng đợi ghi được và cờ `paused` (đọc bằng `mode=ro`);
- khi `YOUTUBE_TARGET` (mặc định `youtube-main`) có hàng đợi trong `APPROVAL_TARGET_QUEUES`:
  đủ ba key YouTube trong `ops.env`, `APPROVAL_ENABLED` bật, DB không dùng chung với tài khoản
  khác, `YOUTUBE_PRIVACY_STATUS` hợp lệ (`public` cần `YOUTUBE_ALLOW_PUBLIC=1`) và giới hạn
  upload là số dương. Không có hàng đợi YouTube thì báo Publisher tắt, không phải lỗi;
- chỉ kiểm tra container Ops healthy nếu Docker sẵn sàng **và** Ops đang chạy sẵn. Không
  khởi động Docker/ứng dụng nào. Trên macOS mặc định bỏ qua Docker; đặt
  `OPS_PREFLIGHT_DOCKER=on` nếu thật sự muốn kiểm tra container đang chạy.

Chạy lại sau mỗi lần đổi `settings.env`. Trên máy dev chỉ kiểm tra file:
`bash scripts/ops-preflight.sh --settings ... --secrets ... --no-docker`. Test của script:
`bash scripts/test-ops-preflight.sh`.

## 6. Kế hoạch 7 ngày

Ghi kết quả mỗi ngày vào Issue #27 (mục 9), kể cả ngày không có sự cố.

### Ngày 0 — Chuẩn bị

1. Xác nhận phụ thuộc ở mục 3; deploy `main` mới nhất.
2. Tạo kênh/group/topic thử; thêm bot Ops làm admin.
3. Đặt cấu hình và secrets ở mục 5.2; chạy preflight; chạy test ở mục 4.
4. Chuẩn bị 3 gói thử: một gói Telegram (chữ), một video ngắn cho YouTube (riêng tư), một
   caption X. Không dùng nội dung thật chưa được duyệt.
5. Sao lưu DB (mục 7.1).

### Ngày 1 — Telegram: một gói đi trọn

1. Bật `APPROVAL_ENABLED=1`, giữ `DISPATCHER_ENABLED=` trống (trừ khi Giám đốc quyết định
   khác và đã ghi vào Issue #27).
2. Gửi yêu cầu duyệt thủ công (mục 5.3). Giám đốc bấm ✅.
3. Theo dõi `queued → sending → sent` (mục 5.5) và kênh thử.
4. **Đạt:** đúng một tin trên kênh, nội dung khớp `captions/telegram.txt`; job `sent` với
   `remote_id` là `message_id`; ghi giờ, `content_id`, `message_id`.

### Ngày 2 — Telegram: chống trùng và từ chối

1. Bấm ✅ lần nữa trên cùng yêu cầu: vẫn một job, không có tin thứ hai.
2. Gửi một yêu cầu mới cho gói khác, bấm ❌: không có job hoặc job `queued` bị hủy.
3. Nhờ một tài khoản không nằm trong danh sách người duyệt (`TELEGRAM_OWNER_ID` + `APPROVAL_APPROVER_IDS`) bấm ✅: bị từ chối, không có job.
4. Kiểm tra hash lần hai: `pause()` trước, duyệt gói thử, sửa một file trong gói, rồi
   `resume()`. Job phải `failed` với lỗi hash lệch, không có tin mới.
5. **Đạt:** không có bản trùng; mọi từ chối đều không tạo job.

### Ngày 3 — YouTube riêng tư

Chạy trên server, trong `~/marketing-deploy/current` (script nằm ngoài image Ops). Token
YouTube đọc từ file ngoài repo, quyền 600; DB phải riêng cho đăng thử.

```sh
cd ~/marketing-deploy/current
python3 scripts/ops-publish-trial.py --platform youtube \
  --token-file ~/ops/youtube-token \
  --video ~/ops/video-thu-t019.mp4 \
  --title "Video thử riêng tư T019" \
  --db ~/ops/ops-publish-trial.db
```

Lần đầu là **dry-run**: in kế hoạch và hash, không gọi mạng. Đối chiếu kế hoạch, rồi đăng
thật bằng cách dán lại đúng hash:

```sh
python3 scripts/ops-publish-trial.py --platform youtube \
  --token-file ~/ops/youtube-token \
  --video ~/ops/video-thu-t019.mp4 \
  --title "Video thử riêng tư T019" \
  --db ~/ops/ops-publish-trial.db \
  --yes --approved-hash <hash in ra ở lần dry-run>
```

Kiểm tra:

```sh
sqlite3 "file:$HOME/ops/ops-publish-trial.db?mode=ro" \
  "SELECT content_id, state, remote_id, last_error FROM jobs;"
```

**Đạt:** job `sent`, `remote_id` là `video_id`; video hiện **Riêng tư** trong YouTube Studio;
chạy lại đúng lệnh (không xóa DB) không tạo video thứ hai. Nếu Google khóa video riêng tư
vì project chưa audit (D2), ghi lại hiện tượng và **không** đổi sang công khai.

### Ngày 4 — X Web Intent

Dựng link từ đúng caption đã duyệt; lệnh chỉ in link, không gọi mạng, không đăng:

```sh
cd ~/marketing-deploy/current/infra
docker compose exec -T ops python3 - <<'PY'
from pathlib import Path

from x_intent import build_intent

content_id = "vn-0001"
text = Path("/packages", content_id, "captions/x.txt").read_text(encoding="utf-8")
link = build_intent(content_id, text)
print(link.url)
PY
```

Giám đốc mở link, tự đính media đã duyệt rồi bấm đăng trên X. Không dán link vào bài (D12);
link để ở bio. **Đạt:** bài trên X khớp caption đã duyệt, không có link trong bài, chỉ đăng
một lần; ghi URL bài và giờ đăng. Đây là đường thủ công: không có khóa chống trùng tự động,
nên người chạy phải tự xác nhận không bấm đăng hai lần.

### Ngày 5 — Tắt máy giữa chừng (crash test)

Chạy đầy đủ mục 7 trên gói thử. **Đạt:** sau khi khởi động lại, job thử `failed` với lỗi
không xác minh được, kênh không có tin mới; ít nhất một lần `docker compose restart ops`
khi job đang `queued` cũng không tạo tin trùng.

### Ngày 6 — Pause/resume và kiểm tra lại

1. `pause()` trước, rồi duyệt một gói thử: job được xếp `queued` nhưng `publish_due` không
   chạy, kênh không có tin.
2. `pause()` lần nữa: job `queued` đó phải thành `cancelled`.
3. `resume()`: job đã hủy **không** tự quay lại; duyệt lại thì đăng đúng một lần.
4. Chạy lại preflight; xác nhận DB không bị kẹt `sending`, không có job mồ côi.
5. **Đạt:** pause chặn đăng, pause lần hai hủy job chờ, resume không đăng bù, preflight sạch.

### Ngày 7 — Tổng kết

1. Đọc toàn bộ hàng đợi (mục 5.5), đếm job theo trạng thái.
2. Đối chiếu kênh thử/YouTube/X với số job `sent`; tìm bản trùng hoặc thiếu.
3. Ghi bảng kết quả và kết luận từng tiêu chí vào Issue #27 (mục 9).
4. Tắt cờ duyệt và kênh thử nếu Giám đốc không muốn giữ (mục 5.2); giữ nguyên dữ liệu.
5. Chỉ tick các tiêu chí còn lại của T019 trong một PR riêng, kèm bằng chứng. Không tick
   tiêu chí "một gói đi trọn" chỉ dựa trên test giả lập.

## 7. Crash test chi tiết

Mục tiêu: chứng minh job đang `sending` khi tiến trình chết không bị đăng lại. Cửa sổ
`sending` chỉ vài mili-giây nên không bắt bằng tay; dùng cùng mã phục hồi của service với
một job thử được đưa về `sending` có chủ đích.

> Chỉ làm trên **gói thử** và **job thử**. Không sửa job thật, không sửa DB khi Ops đang
> chạy. Không dùng `UPDATE` trực tiếp trên DB thật ngoài bài thử này.

### 7.1. Sao lưu DB (khi Ops còn chạy)

```sh
cd ~/marketing-deploy/current/infra
docker compose exec -T ops python3 - <<'PY'
import sqlite3

src = sqlite3.connect("file:/data/ops.db?mode=ro", uri=True)
dst = sqlite3.connect("/data/ops.db.before-crash-test")
src.backup(dst)
dst.close()
src.close()
print("Đã sao lưu /data/ops.db.before-crash-test")
PY
```

### 7.2. Chuẩn bị job thử

1. `pause()` trước (mục 5.4) để job mới không bị gửi ngay. `pause()` hủy job `queued` đang
   có; chỉ làm khi hàng đợi chỉ còn job thử hoặc đã chấp nhận duyệt lại.
2. Gửi yêu cầu duyệt thủ công cho gói thử (mục 5.3) và để Giám đốc bấm ✅. Job được xếp
   `queued` dù đang pause; `publish_due` không chạy khi cờ pause bật.
3. Kiểm tra đúng một job `queued`:

```sh
docker compose exec -T ops python3 - <<'PY'
import sqlite3

conn = sqlite3.connect("file:/data/ops.db?mode=ro", uri=True)
print(conn.execute(
    "SELECT content_id, state FROM jobs WHERE content_id = 'vn-9999'"
).fetchall())
PY
```

### 7.3. Dừng Ops và đưa job thử về `sending`

```sh
cd ~/marketing-deploy/current/infra
docker compose stop ops

docker compose run --rm --no-deps -T ops python3 - <<'PY'
import sqlite3
import time

content_id = "vn-9999"
conn = sqlite3.connect("/data/ops.db")
row = conn.execute(
    "SELECT content_id FROM jobs WHERE content_id = ?"
    " AND account = 'telegram-channel' AND state = 'queued'",
    (content_id,),
).fetchone()
if row is None:
    raise SystemExit("không có job queued của gói thử; approve gói thử trước")
conn.execute(
    "UPDATE jobs SET state = 'sending', updated_at = ?"
    " WHERE content_id = ? AND account = 'telegram-channel'",
    (time.time(), content_id),
)
conn.commit()
conn.close()
print("Đã đưa job thử sang sending (không có bài nào được gửi)")
PY

# Bỏ cờ pause trên DB để lần khởi động sau chạy recover_inflight (fail closed).
docker compose run --rm --no-deps -T ops python3 - <<'PY'
from ops_queue import OpsQueue

queue = OpsQueue("/data/ops.db")
try:
    queue.resume()
    print("Đã bỏ tạm dừng trước khi khởi động lại")
finally:
    queue.close()
PY
```

### 7.4. Khởi động lại và xác minh

```sh
docker compose start ops
sleep 20
docker compose logs --tail=50 ops

docker compose exec -T ops python3 - <<'PY'
import sqlite3

conn = sqlite3.connect("file:/data/ops.db?mode=ro", uri=True)
print(conn.execute(
    "SELECT state, attempts, last_error FROM jobs"
    " WHERE content_id = 'vn-9999' AND account = 'telegram-channel'"
).fetchone())
PY
```

**Kỳ vọng:** job `failed`, `last_error` nêu không xác minh được bài đã đăng hay chưa, và
kênh thử **không** có tin mới. Đây là fail-closed có chủ đích: Telegram Bot API không tra cứu
được theo khóa, nên Ops không đăng lại mù quáng. Người vận hành kiểm tra kênh và chỉ đăng
tay nếu cần.

Nếu job quay lại `queued` hoặc có tin mới, **dừng dry-run**, lưu log/DB, ghi sự cố vào Issue
#27 và không tick tiêu chí 2.

### 7.5. Thử restart thật khi job đang chờ

Ngoài mô phỏng trên, làm một lần thực tế: duyệt một gói thử, trong lúc job còn `queued` chạy
`docker compose restart ops` 2 lần, rồi để job đăng. **Kỳ vọng:** đúng một tin, không có
tin trùng; job `sent`. Đây là bằng chứng bổ sung cho tiêu chí "tắt máy giữa chừng".

## 8. "Pass" nghĩa là gì cho từng tiêu chí T019

| Tiêu chí | Bằng chứng tối thiểu | Không đạt khi |
|---|---|---|
| Một gói đi trọn từ lệnh đăng đến đã đăng, không trùng | Telegram: job `sent` + đúng một tin + bấm ✅ lại không thêm tin. YouTube: job `sent` + video riêng tư + chạy lại không tạo video thứ hai. X: link intent khớp caption + Giám đốc xác nhận đã đăng một lần | Có hai tin/video/bài cho cùng một gói; job `sent` nhưng kênh không có bài; phải sửa DB tay để job chạy |
| Tắt máy giữa chừng không gây đăng trùng | Job thử `sending` sau khởi động lại thành `failed`, kênh không có tin; restart khi `queued` vẫn một tin | Job `sending` tự đăng lại; có tin trùng sau restart; job kẹt `sending` vô hạn |
| Có test hoặc hướng dẫn chạy thử | Runbook này + `scripts/ops-preflight.sh` + `scripts/test-ops-preflight.sh` + test đơn vị của `services/ops` và `scripts/` | Không chạy được preflight/test; hướng dẫn không khớp lệnh thật |
| Không có bí mật trong code | `python3 scripts/check_repo.py` đạt; CI gitleaks đạt; Issue chỉ có tên biến/đường dẫn, không có token hay giá trị key | Có token trong repo/log/Issue/ảnh; preflight in giá trị biến |

Chỉ tick tiêu chí 3 bằng PR này (tài liệu + preflight + test). Ba tiêu chí còn lại chỉ tick
sau khi có bằng chứng chạy thật trong Issue #27.

## 9. Ghi kết quả vào Issue #27

Dùng một comment duy nhất hoặc thêm comment mỗi ngày; **không** dán token, ID chat, nội dung
key hay log thô có ID nhạy cảm.

```markdown
## Dry-run T019 — tuần <ngày bắt đầu> → <ngày kết thúc>

| Ngày | Nền tảng | content_id | Trạng thái cuối | Bằng chứng (không có token) | Ghi chú |
|---|---|---|---|---|---|
| 1 | Telegram | vn-0001 | sent | message_id ..., một tin trên kênh thử | |
| 3 | YouTube | trial-youtube-... | sent | video_id ..., chế độ Riêng tư | |
| 4 | X | vn-0001 | đã đăng tay | URL bài ..., khớp caption | |
| 5 | Telegram | vn-9999 | failed | không có tin mới sau restart | crash test |

- Tiêu chí 1: đạt/không đạt — lý do.
- Tiêu chí 2: đạt/không đạt — lý do.
- Tiêu chí 3: đạt (runbook + preflight + test).
- Tiêu chí 4: đạt/không đạt — check_repo/gitleaks.
- Sự cố và cách xử lý:
```

Gửi bằng:

```sh
gh issue comment 27 --repo hey-iam-ryan/marketing-code --body-file ~/t019-ket-qua.md
```

Không sửa `docs/roadmap.md` bằng tay và không tick tiêu chí trong Issue; trạng thái task nằm
ở `tasks/` và được chiếu qua `scripts/roadmap.py`.

## 10. Rollback

1. **Dừng đăng ngay:** chạy `pause()` (mục 5.4) để hủy job `queued`. Job đang `sending` sẽ
   hoàn tất; kiểm tra kênh.
2. **Tắt kênh thử:** đặt `TELEGRAM_CHANNEL_CHAT_ID=` và `APPROVAL_ENABLED=` trong
   `settings.env`, rồi `docker compose up -d ops`. Không gắn binding thì Ops chỉ chạy
   heartbeat, không đăng.
3. **Quay lại bản trước:** chạy workflow Deploy với `ref` là commit tốt trước đó
   (`gh workflow run deploy.yml -f ref=<sha>`), hoặc trỏ lại release cũ:

   ```sh
   cd ~/marketing-deploy
   ln -sfn "$HOME/marketing-deploy/releases/<sha-tốt>" current
   cd current/infra && docker compose up -d --build --force-recreate --remove-orphans
   ```

4. **Không xóa volume** `ops-data`/`content-data` và không xóa DB: đó là bằng chứng và dữ
   liệu vận hành. Nếu cần khôi phục DB, dùng bản sao ở mục 7.1 khi Ops đã dừng.
5. **YouTube/X:** xóa video riêng tư hoặc bài thử bằng tay trên nền tảng nếu Giám đốc yêu
   cầu; repo không tự xóa.
6. Ghi lại thời điểm rollback, lý do và ảnh hưởng vào Issue #27.

## 11. Giới hạn còn lại

- YouTube và X **chưa gắn** vào `runner.py`: không có job tự động cho hai nền tảng này. Muốn
  tự động hoàn toàn phải làm T014/T016 nối runner (ngoài phạm vi T019).
- Đường duyệt tay `ApprovalService.post_request` chưa được chạy thử trên server; nếu dùng
  Dispatcher thì cần bật cờ và token GitHub.
- Telegram không có chỉ mục `khóa → message_id`: job `sending` bị ngắt được đánh `failed`,
  không tự đăng lại. Đây là fail-closed, không phải đăng trùng.
- X Web Intent không có khóa chống trùng; việc không đăng hai lần do người vận hành kiểm.
- `publish_due` chưa lọc theo tài khoản: không trộn job của nền tảng khác vào `/data/ops.db`.
- Facebook ngoài phạm vi (D5); YouTube vẫn riêng tư (D2 chưa audit xong).
