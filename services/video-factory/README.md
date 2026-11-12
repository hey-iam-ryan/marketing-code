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
| `static_check.py` | Chặn URL mạng, `fetch`/`XMLHttpRequest`/`WebSocket`/`EventSource`/`sendBeacon`, `import()`, iframe/object/embed, script/font/stylesheet ngoài kit, `@import`, đường dẫn ra ngoài gói; kiểm tra `data-duration` từng cảnh khớp TTS (dung sai 0,2 giây) |
| `timing.py` | Timeline cảnh/câu từ narration + thời lượng TTS; sinh `captions.srt` mức câu |
| `tts.py` | Giao diện `tts(text, voice) -> WAV + duration`; `SilentTTS` cho test; `VieNeuTTS` là stub báo lỗi (T008 chưa chốt engine thật) |
| `renderer.py` | `hyperframes render -c ... -o ...` qua subprocess danh sách tham số, timeout 900 giây; ffmpeg ghép narration; injectable cho test |
| `protocol.py` | Hợp đồng file, ghi nguyên tử, từ chối symlink/đường dẫn thoát gói, marker `.render.inprogress` |
| `worker.py` | Vòng lặp một video/lần: cổng `scene_script.py` trước TTS, kiểm tra tĩnh trước render, ghi report, `render.done` sau cùng |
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
`render.failed` có `reason`, `failing_scenes`, `errors`; Ops dùng để sửa cảnh
(tối đa 2 lần) rồi ghi request mới. Chỉ `render.done` là hoàn tất: file dở dang
không bao giờ được tính. Container bị tắt giữa chừng để lại `.render.inprogress`;
lần chạy sau phát hiện và **dựng lại**, không dùng file cũ.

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
image. User phi root `vf`; runtime **không cần mạng**. Font thương hiệu không nằm trong
repo: mount read-only vào `/opt/video-factory/fonts/` (mặc định tìm
`BeVietnamPro-Regular.ttf`/`BeVietnamPro-Bold.ttf`, fallback `DejaVu Sans`).

## Compose (PR sau sẽ nối vào `infra/docker-compose.yml`)

```yaml
  video-factory:
    build:
      context: ../..
      dockerfile: services/video-factory/Dockerfile
    restart: unless-stopped
    network_mode: none
    mem_limit: ${VIDEO_FACTORY_MEM_LIMIT:-4g}
    cpus: ${VIDEO_FACTORY_CPUS:-1.5}
    read_only: true
    tmpfs:
      - /tmp:size=512m
    volumes:
      - content-data:${PACKAGES_ROOT:-/packages}
      - ${VIDEO_FACTORY_FONTS_DIR:-./fonts}:/opt/video-factory/fonts:ro
    security_opt:
      - no-new-privileges:true
    # Không ports, không docker socket, không env key.
```

`mem_limit` chốt theo số đo G1/T028; đây là giá trị tạm.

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
- Chưa nối service vào compose/CI deploy; PR sau.
- Checker là lớp phòng thủ tĩnh, không thay sandbox mạng của container.
