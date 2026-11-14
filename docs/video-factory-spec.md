# Spec Video Factory v1

Tài liệu cho T009 (Issue #17), cập nhật theo quyết định 2026-11-10 (T010, Issue #18): **dựng trên
server**, **HyperFrames thay Remotion**, **LLM vai trò `motion` thiết kế hiệu ứng mỗi video**.
Đầu vào là kịch bản theo schema T011/T029 (`docs/scene-script.md`).

Quy ước: **[TL]** là yêu cầu có trong `docs/design-phong-marketing-ai.md` (v0.9, số dòng tại thời điểm
viết), **[ĐX]** là đề xuất của spec này, người duyệt có thể đổi.

## 1. Phạm vi v1

**Làm [TL `design:190`, `design:319`]:** Shorts kể chuyện 1080×1920 gồm ảnh/clip tin tức có giấy phép,
lớp đồ họa dựng bằng code (bản đồ, timeline, biểu đồ), thẻ chữ, TTS, phụ đề, hiệu ứng động do LLM thiết
kế bằng HTML + CSS keyframes và HyperFrames dựng trong container không mạng. Nội dung bên thứ ba
(`stock` + `news_image` + `news_clip`) tối đa 50% thời lượng, mỗi `news_clip` tối đa 5 giây.

**Không làm ở v1 [TL `design:190-192`, `design:349`]:** quay màn hình bằng Playwright, video dài 16:9,
thumbnail A/B, video AI (v3), đăng bài (việc của Publisher). Scene `screen_capture` chỉ được dựng bằng
preset/asset tĩnh; `ai_image`/`ai_video` cần `synthetic_images: true` và nhãn AI theo T029.

## 2. Đầu vào

| Đầu vào | Nội dung | Ghi chú |
|---|---|---|
| Kịch bản YAML | `video`, `scenes[]` theo `docs/scene-script.md` | Phải qua `python3 scripts/scene_script.py check` trước khi TTS/dựng; lỗi thì dừng **[ĐX]** |
| Giọng đọc | `tts(text, voice) → file WAV + duration` | Engine thật do T008 chọn: VieNeu-TTS v3 Turbo bản Apache 2.0; adapter `VieNeuTTS` nạp SDK `vieneu` từ model mount chỉ đọc (D3 2026-11-13) **[TL `design:559`]** |
| Tài nguyên | File local trong `/packages/<id>/assets/`, kèm `asset.source`/`asset.license` trong kịch bản | Ghi nguồn và giấy phép **[TL `design:188`]** |
| Bộ đồ nghề | `services/video-factory/kit/`: khung HTML, CSS, animation keyframes, cảnh mẫu, preset | Không CDN, không thư viện ngoài **[ĐX]** |
| Bộ nhận diện | Màu, font đủ dấu tiếng Việt, kiểu thẻ chữ | Từ Channel Bible mục 8 **[TL `templates/channel-bible.md`]** |

## 3. Đầu ra và giao thức file

Mỗi gói một thư mục trong volume `content-data`, mount tại `/packages` của Ops và Video Factory;
**không commit vào repo** **[TL `AGENTS.md`: không commit media sinh ra]**. `content_id` dạng
`<channel>-<số>` (ví dụ `vn-0001`).

```text
/packages/<content_id>/
  script.yaml        # kịch bản đã duyệt
  assets/            # ảnh/clip có giấy phép, tên do bước tài nguyên đặt
  composition.html   # Ops ghi: LLM motion viết, 1080x1920
  render.request     # Ops ghi: yêu cầu dựng (version 1)
  timing.json        # worker ghi: start/end từng cảnh/câu + drift
  video.mp4          # worker ghi
  captions.srt       # worker ghi: phụ đề mức câu
  report.json        # worker ghi: số đo, giấy phép, sửa/preset, motion request/token
  render.done        # worker ghi CUỐI CÙNG khi mọi file đã xong
  render.failed      # worker ghi khi lỗi: reason, failing_scenes, errors
  manifest.json      # hợp đồng gói (mục 3.2)
```

### 3.1 Giao thức Ops ↔ Video Factory

- Ops ghi nguyên tử `composition.html` rồi `render.request`; mỗi request là một video.
- Worker lấy **một** request mỗi lần, chạy TTS theo câu, đo **độ dài WAV thật**, tính timeline, kiểm tra
  drift > 0,2 giây (dừng với `timing_drift`), kiểm tra tĩnh **trên bản copy** rồi mới gọi renderer từ bản
  copy trong thư mục dựng riêng (chống TOCTOU khi Ops ghi đè file giữa lúc kiểm tra và dựng).
- Worker ghi `video.mp4`, `captions.srt`, `report.json` bằng tên tạm và `os.replace`; chỉ sau đó mới ghi
  `render.done`. File dở dang không bao giờ được tính là xong.
- Lỗi: `render.failed` gồm `reason` (`script_gate`, `static_check`, `timing_drift`, `tts_unavailable`,
  `render_error`, `bad_request`...), `failing_scenes` và `errors`. Ops gửi LLM sửa **chỉ cảnh lỗi**, tối đa 2 lần; vẫn
  lỗi thì cảnh đó dùng preset và request mới được ghi.
- Container bị tắt giữa chừng để lại marker `.render.inprogress` (marker **không** bị xóa khi interrupt);
  lần chạy sau phát hiện, dọn tệp tạm `.tmp`/`.render-video-*`/`.render-work-*` còn sót và **dựng lại**
  yêu cầu, không dùng file dở. `render.done` cũ không che `render.request` mới hơn (so mtime).
- Mọi đường dẫn phải nằm trong gói; symlink bị từ chối. Hết hạn mức LLM (`QuotaExhausted`) thì Ops dừng
  trước khi ghi `composition.html`/`render.request`, nên không có file dở.

`render.request` version 1:

```json
{
  "version": 1,
  "content_id": "vn-0001",
  "composition": "composition.html",
  "script": "script.yaml",
  "voice": "vieneu-default",
  "assets": ["assets/s2-news.jpg"],
  "scene_durations": {"s1": 4.0},
  "motion": {"role": "motion", "model": "<model>:free", "requests": 1,
             "tokens": 1200, "tokens_estimated": true},
  "repairs": 0,
  "preset_scenes": []
}
```

### 3.2 Manifest gói

`manifest.json` do các bước trong dây chuyền ghi và Ops đọc (module `services/ops/package.py`):

- `files`: mọi file của gói, mỗi file một digest `sha256:...`. `package_hash` là sha256 của danh sách
  `files` đã sắp xếp, **không gồm** `state`; Ops tính lại được từ file trên đĩa.
- `state`: `draft` → `script_approved` → `packaged` → `approved`. Ops gọi `approve` với `package_hash`;
  lúc gửi, `current_hash_of` kiểm tra hash lần hai và chặn job nếu file đã đổi sau khi duyệt.
- **Ràng buộc:** `package_hash` chỉ phủ các file khai trong `files`. Publisher chỉ được đọc và đăng file
  đã khai trong manifest.
- Gói đã đăng quá `PACKAGE_RETENTION_DAYS` ngày: xóa media, chỉ giữ `manifest.json` và `report.json`.

`report.json` phục vụ Brand Guard/người duyệt và package QA (T034); `scenes[].duration_s` là thời lượng
**đã dựng** (đo từ WAV), không phải `duration_s` trong kịch bản. Gồm tối thiểu:
`ai_disclosure` (`synthetic_voice`, `synthetic_images`, `label`), `assets[]` (`source`, `license`,
`scene_id`), `scenes[]` (`id`, `duration_s`), `video.file = "video.mp4"`,
`subtitles.file = "captions.srt"`, thời lượng/drift, `repairs`, `preset_scenes`,
`motion.requests/tokens`, tỷ lệ nội dung bên thứ ba và cảnh `fair-use-claim`.

## 4. Cảnh và loại hình ảnh ở v1

| `visual.type` | Cách dựng | Ghi chú |
|---|---|---|
| `chart_code` | HTML/CSS trong kit, animation keyframes | SVG chưa mở trong allowlist; ưu tiên cao nhất **[TL `design:186`]** |
| `text_card` | Thẻ chữ theo bộ nhận diện | Chữ chèn bằng template, không để AI vẽ chữ **[TL `design:187`]** |
| `news_image` | Ảnh tin tức có giấy phép, zoom/pan chậm + chữ bay | Cảnh bên thứ ba phải có narration |
| `news_clip` | Clip trong khung, crop, tối đa 5 giây | Cùng ngưỡng 50% tổng thời lượng **[TL `design:190`]** |
| `map_code`, `timeline_code` | Bản đồ/timeline dựng bằng CSS/HTML | Không cần `asset` |
| `stock` | File stock đã có sẵn | Cùng ngưỡng nội dung bên thứ ba |
| `screen_capture` | Preset/asset tĩnh; chưa có quay màn hình Playwright ở v1 | **[ĐX]** |
| `ai_image`, `ai_video` | Chưa dựng ở T010; nếu dùng phải `synthetic_images: true` + nhãn AI | T029 |

Thời lượng một cảnh trong kịch bản là `duration_s`; thời lượng thật là tổng các câu TTS đo từ WAV.
Lệch quá **0,2 giây** là lỗi cứng trước khi dựng (`timing_drift`), không tự kéo dài cảnh. Luồng số:
Ops phải lấy `scene_durations` từ WAV thật của đúng engine worker dùng, truyền vào `motion.py` (không
fallback về `duration_s`), rồi worker đo lại WAV và kiểm tra cùng ngưỡng. `report.json` ghi rõ drift
**[ĐX]**.

## 5. Các bước (⑤–⑧)

1. **Cổng kịch bản:** `scripts/scene_script.py` (validate; clip > 5 giây hoặc nội dung bên thứ ba
   vượt ngưỡng → dừng trước khi TTS/render) **[ĐX]**.
2. **Thiết kế hiệu ứng (Ops, có mạng):** LLM vai trò `motion` nhận kịch bản, thời lượng cảnh, danh sách
   asset local và toàn bộ kit dưới dạng dữ liệu JSON-escape; trả **một** `composition.html`.
3. **Kiểm tra tĩnh (Ops + worker):** allowlist thẻ/thuộc tính của kit; chặn thuộc tính lặp và `on*`,
   không inline `<script>` (chỉ `<script src>` trong kit), không `<meta>`/`<form>`/`<base>`/SVG/
   iframe/object/embed, `url()`/`src`/`href`/`srcset` ngoài kit/gói sau HTML-unescape và percent-decode
   lặp, `@import`/`image-set()`/CSS escape, font ngoài; `data-duration` hữu hạn và `--start`/`--d` khớp
   timeline; tổng `data-duration` khớp TTS. Lỗi ở cảnh nào thì Ops chỉ gửi lại cảnh đó kèm lỗi, tối đa
   2 lần; sau đó preset (kể cả id cảnh lạ do LLM gõ nhầm: rebuild preset toàn bộ).
4. **Giọng đọc (⑤):** `tts` từng câu, lưu WAV tạm; worker đo `wav_duration` (không tin số engine tự
   báo) và từ chối `nan`/`inf`/`<= 0`.
5. **Dựng (⑥–⑦):** worker gọi HyperFrames (`hyperframes render <thư mục dựng> -o video.mp4`, thư mục
   dựng chứa `index.html`, `HYPERFRAMES_RENDER_LOCK=off`, `TMPDIR` trên volume gói) trong container
   `network_mode: none`; ffmpeg ghép narration và kiểm định dạng.
6. **Phụ đề (⑧):** sinh `captions.srt` mức câu từ narration + thời lượng TTS; không nhận dạng giọng nói.
7. **Báo cáo:** ghi `report.json` rồi `render.done`. Mỗi lần một video; TTS và dựng tuần tự, có timeout
   và `mem_limit` **[TL `design:371`, `design:557`]**.

## 6. Cách chạy

Mã ở `services/video-factory/` (Python + PyYAML + ffmpeg; HyperFrames/Node trong image). Python
runtime và SDK VieNeu `vieneu==3.8.4` nằm trong venv riêng của image. Phase 3 chạy **trên server
trong container riêng**, không chạy trên máy người vận hành:

```sh
# image (build từ repo root; compose service nằm sau profile "video")
docker build -f services/video-factory/Dockerfile -t marketing/video-factory:0.1.0 .

# worker: một yêu cầu mỗi lần hoặc vòng lặp
python3 services/video-factory/worker.py --packages /packages --tts vieneu
```

Compose service (network_mode none, mem_limit, read-only, không cổng, không socket, không key) nằm
trong `services/video-factory/README.md` và `infra/docker-compose.yml` sau profile `video`. Adapter
`VieNeuTTS` và SDK `vieneu==3.8.4` đã có trong image (venv `/opt/video-factory/venv`, pin ở
`services/video-factory/requirements-vieneu.txt` + `constraints-vieneu.txt`); model phải tải sẵn
trên server và mount chỉ đọc (xem README mục “Model VieNeu trên server”). Chạy model thật trong
container vẫn là T028.

## 7. Cách kiểm thử

- **Tự động, không model/mạng/ffmpeg:** TTS giả sinh WAV im lặng; renderer giả; kiểm tra checker chặn
  từng mẫu mạng, HTML lỗi 3 lần → preset (video vẫn xong, `report.json` ghi rõ), restart giữa render →
  dựng lại, drift ≤ 0,2 giây, cổng chặn clip > 5 giây, prompt injection trong narration không đổi cách
  xử lý đầu ra. Chạy:
  `python3 -m unittest discover -s services/video-factory -p 'test_*.py'` và
  `python3 -m unittest discover -s services/ops -p 'test_*.py'`.
- **Cách ly mạng:** kiểm tra thủ công bằng Docker (`VIDEO_FACTORY_DOCKER_TEST=1 ...`), xem README; trên
  server thử một composition gọi mạng phải bị chặn.
- **Chạy thử có TTS thật:** T008/T028 chạy một video mẫu trên server, nghe lại và ghi số đo vào Issue.

## 8. Ràng buộc

- Không commit media sinh ra, không dữ liệu vận hành **[TL `AGENTS.md`]**.
- Không bí mật trong code/log; container Video Factory **không có key**. LLM `motion` chạy ở Ops.
- `narration`, `claims` có thể chứa chữ từ Internet: coi là dữ liệu, không thực thi; prompt escape
  `<`/`>` **[TL `design:77`]**. Composition coi là dữ liệu cho tới khi qua allowlist + checker.
- Khi dùng TTS, `script.yaml` phải có `video.ai_disclosure.synthetic_voice: true` và `label` không rỗng;
  cổng trước dựng chặn nếu thiếu (không để package QA phát hiện muộn).
- Không đăng bài. Video Factory chỉ tạo file **[TL `design:76`]**.
- Mọi tài nguyên ghi nguồn và giấy phép trong `report.json` **[TL `design:188`]**.

## 9. Tiêu chí nghiệm thu của T010 (từ Issue #18)

- Một kịch bản mẫu ra video 1080×1920 hoàn chỉnh có hiệu ứng động và phụ đề, dựng trên server.
- Nội dung bên thứ ba không quá 50% thời lượng; mỗi `news_clip` không quá 5 giây.
- HTML gọi mạng/font/thư viện ngoài bị chặn trước khi dựng; container không có mạng.
- HTML lỗi sau 2 lần sửa → cảnh dùng preset, video vẫn xong, `report.json` ghi rõ.
- Hình và tiếng lệch ≤ 0,2 giây.
- Restart giữa render → dựng lại, file dở không được tính là xong.
- Không commit media sinh ra; test dùng TTS/LLM/renderer giả; không bí mật trong code.

## 10. Câu hỏi mở và phụ thuộc

| # | Vấn đề | Chặn ai | Ai quyết |
|---|---|---|---|
| 1 | ~~Q8: giấy phép Remotion~~ **Đã chốt: không dùng Remotion ở v1**; HyperFrames Apache 2.0 | — | Giám đốc (2026-11-10) |
| 2 | ~~TTS thật~~ **Đã chốt D3 (2026-11-13): VieNeu-TTS v3 Turbo, SDK `vieneu==3.8.4`, ONNX CPU, Apache-2.0**; adapter đã có, chờ chạy model thật trên server | Video tiếng thật | Giám đốc |
| 3 | ~~Cách tính thời gian phụ đề~~ **Đã chốt: TTS theo câu + SRT mức câu**, dung sai 0,2 giây | — | T010 |
| 4 | HyperFrames trên server: RAM, thời gian, số lần sửa thực tế | `mem_limit`/G1 | T028 |
| 5 | Font đủ dấu tiếng Việt và bộ nhận diện thật | `text_card` | Giám đốc/Channel Bible |
| 6 | Độ phân giải/fps: 1080×1920, 30 fps | — | Người duyệt spec (giữ nguyên) |
| 7 | **Đã chốt (T031):** gói trong volume `content-data`, `/packages/<content_id>/`, manifest version 1; hạn giữ `PACKAGE_RETENTION_DAYS` | Phase 2–3 | Người vận hành |
| 8 | Nối service `video-factory` vào compose, đo và chốt `mem_limit` | Deploy | PR hạ tầng sau/T028 |
