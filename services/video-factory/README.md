# Video Factory — dựng Shorts 1080x1920 trên server (T010)

Container riêng, **không mạng, không key**, chỉ đọc/ghi volume `/packages`; nhận
`render.request` do Ops ghi và trả `video.mp4`, `captions.srt`, `report.json` cùng
`render.done` hoặc `render.failed`. Ops (có mạng) gọi LLM vai trò `motion` để viết
`composition.html`; worker trong đây kiểm tra tĩnh rồi gọi HyperFrames.

```
script.yaml + scene durations ──(Ops: LLM motion)──> composition.html + render.request
                                              │
                    container video-factory (network_mode: none)
                      TTS theo câu → timing → checker tĩnh → HyperFrames → ffmpeg mux
                                              │
                     video.mp4 + captions.srt + report.json + render.done | render.failed
```

## Thành phần

| File | Việc |
|---|---|
| `static_check.py` | Allowlist thẻ/thuộc tính của kit; chặn thuộc tính lặp/`on*`, inline `<script>`, `<meta>`/`<form>`/`<base>`/SVG/iframe/object/embed, URL ngoài sau HTML-unescape + percent-decode, `@import`/`image-set()`/CSS escape, font ngoài; `data-duration` hữu hạn và `--start`/`--d` khớp timeline (dung sai 0,2 giây) |
| `timing.py` | Timeline cảnh/câu từ narration + thời lượng TTS; sinh `captions.srt` mức câu |
| `tts.py` | Giao diện `tts(text, voice) -> WAV + duration`; `SilentTTS` cho test; `VieNeuTTS` là stub báo lỗi (T008 chưa chốt engine thật) |
| `renderer.py` | `hyperframes render -c ... -o ...` qua subprocess danh sách tham số, timeout 900 giây; ffmpeg ghép narration; injectable cho test |
| `protocol.py` | Hợp đồng file, ghi nguyên tử, từ chối symlink/đường dẫn thoát gói, marker `.render.inprogress` |
| `worker.py` | Vòng lặp một video/lần: cổng `scene_script.py` + nhãn AI trước TTS, đo WAV thật, chặn drift > 0,2 giây, copy input vào thư mục dựng riêng rồi kiểm tra/dựng bản copy, ghi report, `render.done` sau cùng |
| `presets.py` + `kit/presets/` | 3 preset dự phòng (thẻ chữ, ảnh zoom, clip trong khung) |
| `kit/` | Khung HTML 1080x1920, CSS biến thương hiệu, animation keyframes, 6 cảnh mẫu |

## Giao thức file

`render.request` (Ops ghi, version 1):

```json
{
  "version": 1,
  "content_id": "vn-0001",
  "composition": "composition.html",
  "script": "script.yaml",
  "voice": "vieneu-default",
  "scene_durations": {"s1": 4.0},
  "motion": {"model": "<model>:free", "requests": 1, "tokens": 1200, "tokens_estimated": true},
  "repairs": 0,
  "preset_scenes": []
}
```

Worker ghi, theo thứ tự: `timing.json` (chẩn đoán), `video.mp4`, `captions.srt`,
`report.json` (mỗi file qua tên tạm rồi `os.replace`), cuối cùng `render.done`.
`render.failed` có `reason` (`script_gate`, `static_check`, `timing_drift`, ...),
`failing_scenes`, `errors`; Ops dùng để sửa cảnh (tối đa 2 lần) rồi ghi request mới.
Chỉ `render.done` là hoàn tất: file dở dang không bao giờ được tính; request mới hơn
`render.done` cũ vẫn được dựng lại. Container bị tắt giữa chừng để lại
`.render.inprogress`; lần chạy sau dọn tệp tạm còn sót và **dựng lại**, không dùng file cũ.

Thời lượng: Ops phải truyền `scene_durations` đo từ WAV thật của đúng engine TTS vào
`content/motion.py` (không fallback `duration_s` trong kịch bản); worker đo lại WAV,
dựng timeline và dừng với `timing_drift` nếu lệch quá 0,2 giây. Composition được copy
cùng `assets/`/`kit/` vào thư mục dựng riêng, kiểm tra và dựng trên bản copy (chống
TOCTOU khi Ops ghi đè file).

`report.json` gồm thời lượng từng cảnh/câu, lệch (drift), `repairs`,
`preset_scenes`, `motion.requests/tokens`, tỷ lệ nội dung bên thứ ba, tài nguyên
theo giấy phép, cảnh `fair-use-claim`, và hợp đồng với package QA (T034):
`ai_disclosure`, `assets[{source,license,scene_id}]`, `scenes[{id,duration_s}]`,
`video.file`, `subtitles.file`.

## Chạy test (CI, không mạng/model/ffmpeg)

```sh
python3 -m unittest discover -s services/video-factory -p 'test_*.py'
```

Test dùng TTS giả sinh WAV im lặng và renderer giả; không cần HyperFrames, Chrome,
ffmpeg, key hay mạng.

Thử cục bộ một gói (không dùng cho video thật):

```sh
python3 services/video-factory/worker.py --packages /tmp/packages --tts fake \
  --fake-renderer --once
```

## Image

Build từ **repo root** (cần `scripts/scene_script.py` để chạy cổng):

```sh
docker build -f services/video-factory/Dockerfile -t marketing/video-factory:0.1.0 .
```

Base `node:22.20.0-bookworm-slim`, Python 3 + PyYAML, ffmpeg, Debian font dự phòng,
`hyperframes@0.9.26` và Chrome headless shell (`hyperframes browser ensure`) cài trong
image. User phi root `vf`, `HOME=/home/vf`; Chrome/HyperFrames cache bake tại
`/opt/video-factory/browser-cache` (chỉ đọc lúc runtime, không tải lại). Runtime
**không cần mạng**. Font thương hiệu không nằm trong repo: mount read-only vào
`/opt/video-factory/fonts/` (mặc định tìm `BeVietnamPro-Regular.ttf`/
`BeVietnamPro-Bold.ttf`, fallback `DejaVu Sans`).

## Compose

Service `video-factory` nằm trong `infra/docker-compose.yml` với `profiles: ["video"]`: lệnh
`docker compose up -d --build` của `scripts/deploy.sh` **không** build hay khởi động nó. Chạy thử trên
server (từ `infra/`):

```sh
docker compose --profile video build video-factory
docker compose --profile video run --rm video-factory python3 -u worker.py --once --tts fake
```

Lệnh `--once` ở trên **chỉ kiểm tra khởi động và đường dẫn**: kho gói còn trống nên chưa dựng gói nào
và chưa chạy HyperFrames. Muốn thử dựng thật, chuẩn bị một gói có `render.request`, `script.yaml`,
`composition.html` rồi gắn thư mục thử của máy chủ thay cho volume dùng chung (thư mục phải ghi được
bởi uid 10001, xem "Quyền ghi kho gói" bên dưới):

```sh
mkdir -p ~/vf-trial && sudo chown 10001 ~/vf-trial
docker compose --profile video run --rm -v ~/vf-trial:/packages video-factory \
  python3 -u worker.py --once --tts fake
```

Cấu hình: `network_mode: none`, rootfs chỉ đọc, `/tmp` và `HOME` là tmpfs, không cổng, không Docker
socket, không key, `restart: "no"` (worker thoát có chủ đích không được lặp vô hạn). Volume gắn tại
`/packages` (cố định, không theo `PACKAGES_ROOT` của Ops). Giới hạn mặc định vừa máy nhỏ qua biến môi
trường: `VIDEO_FACTORY_MEM_LIMIT` (6g), `VIDEO_FACTORY_CPUS` (2; Docker từ chối giá trị lớn hơn số CPU
của máy), `VIDEO_FACTORY_SHM_SIZE` (2g, Chrome cần hơn 64 MB mặc định). Trên server dùng chung có nhiều
tài nguyên, đặt lớn hơn khi chạy thử, ví dụ `VIDEO_FACTORY_CPUS=8 VIDEO_FACTORY_MEM_LIMIT=8g`. Chốt
lại theo số đo T028. Build context là repo root; `Dockerfile.dockerignore` chỉ cho vào những file mà
Dockerfile COPY (cần BuildKit, mặc định của Compose v2). Font thương hiệu chưa được mount, nên dùng
DejaVu dự phòng trong image; khi có font, gắn thư mục chỉ đọc vào `/opt/video-factory/fonts`.

`read_only: true` yêu cầu tmpfs cho `HOME` và `/tmp`: Chrome ghi profile/cache tạm vào
`HOME`, còn Chrome/HyperFrames binary đã bake trong image tại
`/opt/video-factory/browser-cache` (chỉ đọc). Nếu T028 đo thấy HyperFrames cần ghi thêm
trong cache, đổi `HYPERFRAMES_CACHE_DIR` sang tmpfs và chạy `hyperframes browser ensure`
trong entrypoint (vì không có mạng nên phải copy cache từ image trước).

## Kiểm tra cách ly mạng (thủ công, cần Docker)

Test tự động bỏ qua nếu không đặt biến môi trường. Chạy:

```sh
VIDEO_FACTORY_DOCKER_TEST=1 python3 -m unittest \
  services/video-factory/tests/test_network_isolation.py -v
```

Kiểm tra container `--network none` không mở được kết nối ra ngoài. Trên server còn
kiểm tra thật: `docker compose exec video-factory python3 -c "..."` phải thất bại, và
một composition cố tình gọi mạng phải bị checker chặn trước render.

## Giới hạn còn lại

- VieNeu-TTS thật chưa tích hợp (T008); `VieNeuTTS` cố ý báo lỗi.
- Chưa đo HyperFrames/RAM/thời gian trên server (T028); `mem_limit` tạm.
- Service đã có trong compose nhưng chỉ chạy khi gọi profile `video`; chưa đưa vào CI deploy.
- Checker là lớp phòng thủ tĩnh, không thay sandbox mạng của container.
- Cache Chrome/HyperFrames bake dưới `/opt/video-factory/browser-cache` là read-only; runtime có thể cần chỗ ghi lock/temp trong cache, phải xác minh ở lần chạy server T028.
- `/tmp` là tmpfs 512 MB và `TMPDIR` được truyền cho HyperFrames. tmpfs tính vào `mem_limit`: nếu khung hình tạm nằm ở `/tmp`, một video 60 giây có thể làm đầy nó. Đo mức dùng `/tmp` ở T028 trước khi tăng.
- `shm_size` chỉ có tác dụng nếu Chrome dùng `/dev/shm`; với cờ `--disable-dev-shm-usage` thì `/tmp` mới chịu tải.
- Quyền ghi kho gói chưa giải quyết: Ops chạy bằng user hệ thống `ops`, worker bằng uid 10001, nên worker không ghi được vào thư mục gói do Ops tạo (quyền mặc định 755). Cần nhóm dùng chung có GID cố định ở cả hai image, thư mục gói ghi được theo nhóm (setgid, `umask 002`) và test phân quyền, **trước khi** Ops và worker dùng chung kho (T033, T036). Thử T028 bằng thư mục máy chủ như trên thì không gặp lỗi này.
- Chưa kiểm tra Chrome sandbox với `no-new-privileges` và user phi root; nếu lỗi, ghi vào T028 rồi nới cấu hình.
