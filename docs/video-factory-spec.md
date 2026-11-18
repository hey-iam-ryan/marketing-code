# Spec Video Factory v1

Tài liệu cho T009 (Issue #17), cập nhật theo quyết định 2026-11-10 (T010, Issue #18): **dựng trên
server**, **HyperFrames thay Remotion**, **LLM vai trò `motion` thiết kế hiệu ứng mỗi video**.
Đầu vào là kịch bản theo schema T011/T029 (`docs/scene-script.md`). Cập nhật 2026-11-14: **giọng trước**,
ba lượt giọng → motion → dựng (plan `plans/261114-1022-voice-first-render-flow/`), đã chạy thật ở T028.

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
  voice.request      # Ops ghi: yêu cầu lượt giọng, ghim digest kịch bản (version 1)
  voice/             # worker ghi: sentence-NN.wav, một file mỗi câu
  voice.json         # worker ghi: digest kịch bản, giọng, thời lượng thật từng câu/cảnh
  voice.done         # worker ghi CUỐI CÙNG của lượt giọng
  voice.failed       # worker ghi khi lượt giọng lỗi: reason, errors
  composition.html   # Ops ghi: code dựng từ kế hoạch cảnh của LLM motion theo voice.json (hoặc preset), 1080x1920
  scene_plan.json    # Ops ghi: kế hoạch cảnh đã chuẩn hóa + mốc câu cho Đạo diễn dựng (không thuộc package_hash)
  director.json      # Ops ghi: kết quả vòng Đạo diễn dựng cho bản dựng hiện tại (không thuộc package_hash)
  render.request     # Ops ghi: yêu cầu dựng (version 1), ghim cùng digest
  timing.json        # worker ghi: start/end từng cảnh/câu, lệch so với kế hoạch
  video.mp4          # worker ghi
  captions.srt       # worker ghi: phụ đề mức câu
  report.json        # worker ghi: số đo, giấy phép, sửa/preset, motion request/token
  render.done        # worker ghi CUỐI CÙNG khi mọi file đã xong
  render.failed      # worker ghi khi lỗi: reason, failing_scenes, errors
  manifest.json      # hợp đồng gói (mục 3.2)
```

### 3.1 Giao thức Ops ↔ Video Factory

Một video đi qua **ba lượt** trên cùng thư mục gói. Bước dựng của Dispatcher
(`VideoFactoryRenderStep` trong `services/ops/dispatcher.py`) điều phối; state machine của Dispatcher
không đổi.

1. **Lượt giọng (worker):** Ops ghi `voice.request` ghim `script_hash` (`sha256:` của `script.yaml`).
   Worker chạy cổng kịch bản, TTS từng câu, đo **độ dài WAV thật**, lưu `voice/sentence-NN.wav` +
   `voice.json`, rồi ghi `voice.done` (hoặc `voice.failed`). Worker xử lý yêu cầu giọng trước yêu cầu dựng.
2. **Lượt motion (Ops, có mạng):** khi có `voice.done`, Ops kiểm tra `voice.json` khớp digest, gọi vai trò
   LLM `motion` lập **kế hoạch cảnh JSON** (template + biến thể + slot, hoặc cảnh `custom`, kèm `beats`
   tùy chọn) với thời lượng thật và danh sách câu (số, chữ, mốc) của `voice.json`; code của Video Factory
   (`scene_templates.py`) dựng `composition.html` và cộng dồn thời lượng câu cho mốc `--beat`, ghi
   `scene_plan.json` (kế hoạch đã chuẩn hóa + mốc câu + `composition_sha256`), rồi Ops ghi
   `render.request` ghim cùng digest.
   Model lỗi, hết hạn mức, thiếu key/model, hoặc đã gọi `MAX_MOTION_ATTEMPTS` (3) lần cho cùng cặp digest
   kịch bản + digest `voice.json` → **preset cho mọi cảnh** (D4, 0 USD), lý do ghi ở
   `render.request.motion.reason`; chỉ đường `run_preset` này mới không có `scene_plan.json`. Khi model
   chạy nhưng một cảnh lỗi và code rơi về preset **từng cảnh**, kế hoạch vẫn được ghi và cảnh đó có
   `kind: preset` (Đạo diễn bỏ qua cảnh preset).
3. **Lượt dựng (worker):** dùng lại giọng đã lưu nếu `voice.json` khớp digest `script.yaml` và giọng được
   yêu cầu; không khớp hoặc thiếu WAV → `voice_stale`, không bao giờ ghép composition với giọng khác. Gói
   không có lượt giọng (gói thử làm tay) thì TTS ngay trong lượt dựng. Worker kiểm tra tĩnh **trên bản
   copy** (gồm hình–tiếng lệch ≤ 0,2 giây) rồi mới gọi renderer từ bản copy trong thư mục dựng riêng
   (chống TOCTOU khi Ops ghi đè file giữa lúc kiểm tra và dựng).
4. **Lượt Đạo diễn dựng (Ops, tùy chọn, `RENDER_DIRECTOR_ENABLED`):** sau `render.done`, Đạo diễn xem
   contact sheet từng cảnh template dựng từ chính video đó (mốc câu từ `scene_plan.json`, mốc cảnh từ
   `report.json`) và có thể đề xuất beat. Nếu đề xuất hợp lệ và khác beat hiện tại, Ops ghi nguyên tử
   `composition.html` + `scene_plan.json` + `render.request` mới hơn `render.done` (cùng
   `script_hash`/`voice_digest`, thêm khối `director`) + `director.json` + ba bản sao
   `*.pre-director.*` rồi trả `pending` để worker dựng lại; nếu không đổi gì thì `director.json`
   `status: "ok"` và bản dựng giữ nguyên. Hạn cứng **một** vòng cho mỗi cặp (digest kịch bản, digest
   `voice.json`); mọi lỗi (thiếu ffmpeg/key/model, mạng, quota, hết ngân sách, JSON hỏng hai lần, thiếu
   kế hoạch, kế hoạch lệch composition, `static_check` trượt) ghi `status: "skipped"` + `reason` và
   **không** chặn bước dựng. Lượt dựng lại mà lỗi thì Ops trả composition/kế hoạch/yêu cầu trước Đạo
   diễn về (yêu cầu mang `director_reverted`, `director.json` `status: "reverted"`) và worker dựng lại
   bản cũ đúng một lần; lỗi tiếp theo là lỗi bình thường, không vòng lặp. Lượt dựng lại không tính vào
   hạn mức motion và không gọi lại model motion. Mỗi vòng Đạo diễn còn ghi một hàng vào DB review của
   T063 (schema v4: `video_director_reviews` + `video_director_scenes`, bảng riêng vì không có điểm 1–5);
   bật `RENDER_DIRECTOR_NOTES_ENABLED` (mặc định tắt) để lượt motion sau ghép một khối
   `<loi-trinh-tu-lap-lai>` gồm lỗi trình tự lặp lại của đúng kênh vào prompt. Lỗi DB chỉ là một dòng
   WARNING, không đổi trạng thái dựng.

- Worker ghi `video.mp4`, `captions.srt`, `report.json` bằng tên tạm và `os.replace`; chỉ sau đó mới ghi
  `render.done`. File dở dang không bao giờ được tính là xong.
- Lỗi: `voice.failed`/`render.failed` gồm `reason` (`script_gate`, `bad_script`, `too_long`,
  `tts_unavailable`, `static_check`, `voice_stale`, `render_error`, `bad_request`, `worker_error`...),
  `failing_scenes` và `errors`. Trong lượt motion, kế hoạch sai được gửi sửa **một** lần (chỉ các entry
  lỗi); cảnh `custom` trượt kiểm tra tĩnh được gửi sửa **chỉ đoạn HTML của cảnh đó**. Tổng số lần sửa
  (kế hoạch + HTML) tối đa 2 và tổng request trong trần của vai trò; vẫn lỗi thì cảnh đó dùng preset.
- Thử lại sau lỗi: lỗi **lúc dựng** (renderer, timeout, hết bộ nhớ) giữ `composition.html` +
  `render.request`, lần sau chỉ dựng lại. Lỗi composition/kịch bản (`static_check`, `bad_script`) bỏ
  composition và viết lại theo giọng đã lưu; `voice_stale` bỏ cả giọng và làm lại lượt giọng. Digest kịch
  bản mới bỏ mọi file giọng/dựng cũ.
- Container bị tắt giữa chừng để lại marker `.render.inprogress` (marker **không** bị xóa khi interrupt);
  lần chạy sau phát hiện, dọn tệp tạm `.tmp`/`.render-video-*`/`.render-work-*` còn sót và **dựng lại**
  yêu cầu, không dùng file dở. `render.done` cũ không che `render.request` mới hơn (so mtime).
- Mọi đường dẫn phải nằm trong gói; symlink bị từ chối. Hết hạn mức LLM (`QuotaExhausted`) thì Ops dừng
  trước khi ghi `composition.html`/`render.request`, nên không có file dở.

`voice.request` version 1 (chỉ `version` là bắt buộc; `script` mặc định `script.yaml`, `voice` mặc định
`vieneu-default`):

```json
{"version": 1, "content_id": "vn-0001", "script": "script.yaml",
 "voice": "vieneu-default", "script_hash": "sha256:<hex>"}
```

`render.request` version 1:

```json
{
  "version": 1,
  "content_id": "vn-0001",
  "composition": "composition.html",
  "script": "script.yaml",
  "script_hash": "sha256:<hex>",
  "voice": "vieneu-default",
  "assets": ["assets/s2-news.jpg"],
  "scene_durations": {"s1": 4.0},
  "motion": {"role": "motion", "model": "<model>:free", "requests": 1,
             "tokens": 1200, "tokens_estimated": true,
             "template_scenes": ["s1", "s3"], "custom_scenes": [],
             "beat_scenes": ["s1"]},
  "repairs": 0,
  "preset_scenes": []
}
```

Bản dựng lại sau Đạo diễn dựng mang thêm khối `director` (khóa `motion` giữ nguyên, không tính
thêm lượt motion):

```json
"director": {"role": "render-director", "model": "deepseek-v4.1-flash",
             "prompt_version": "render-director-v1", "requests": 4,
             "scenes_reviewed": 3, "scenes_changed": 1,
             "issues": [{"scene_id": "s1", "labels": ["hien_som"], "sequence_ok": false}]}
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
`motion.requests/tokens`, `motion.template_scenes`/`motion.custom_scenes`/`motion.beat_scenes`, khối
`director` (model, prompt_version, requests, scenes_reviewed, scenes_changed, issues; rỗng khi không qua
Đạo diễn), tỷ lệ nội dung bên thứ ba và cảnh `fair-use-claim`.
`kit_assets[]` ghi nguồn, giấy phép, phiên bản, hash nguồn và `shipped_sha256` của tài
nguyên kit mà composition dùng (nhân vật Open Peeps, animation Lottie, runner). Worker đọc
`kit/asset-manifest.json`, kiểm tra tệp trong kit tồn tại và hash nguồn khớp, rồi dừng
trước khi gọi TTS nếu manifest thiếu mục hoặc tệp lệch. T046 bổ sung
`audio` gồm `mood`, `mixed`, `warnings` và `files[]`; mỗi file được trộn có `kind`, `file`,
`source`, `license` và thông tin cảnh/thời điểm nếu là hiệu ứng. Package QA kiểm tra nguồn và
giấy phép trong `audio.files` như với `assets[]`.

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

Thời lượng một cảnh trong kịch bản là `duration_s`, chỉ là **kế hoạch**; thời lượng thật là tổng các câu
TTS đo từ WAV. Giọng thật hầu như không khớp kế hoạch tới 0,2 giây, nên lệch kế hoạch **không** dừng dựng:
`report.json` ghi `planned_s`, `duration_s`, `drift_s` từng cảnh và `max_drift_s`. Ngưỡng **0,2 giây** áp
cho **hình và tiếng**: composition phải khớp thời lượng giọng đã lưu (kiểm tra tĩnh, lỗi `static_check`).
Luồng số: Ops lấy `scene_durations` từ `voice.json` (WAV thật của đúng engine worker dùng), truyền vào
`motion.py`, không fallback về `duration_s`. Giới hạn độ dài: cổng kịch bản chặn kế hoạch `short` quá 180
giây (`BG-LENGTH`, theo Channel Bible "kể trong tối đa 3 phút, ưu tiên ngắn gọn"); giọng thật quá giới hạn thì lượt giọng dừng
với `too_long`.

## 5. Các bước (⑤–⑧)

1. **Cổng kịch bản:** `scripts/scene_script.py` (validate; clip > 5 giây, nội dung bên thứ ba vượt
   ngưỡng hoặc `short` quá 180 giây → dừng trước khi TTS/render) **[ĐX]**.
2. **Giọng đọc (⑤, lượt giọng của worker):** `tts` từng câu, lưu WAV; worker đo `wav_duration` (không tin
   số engine tự báo), từ chối `nan`/`inf`/`<= 0`, ghi `voice.json`.
3. **Thiết kế hiệu ứng (Ops, có mạng):** LLM vai trò `motion` nhận kịch bản, thời lượng cảnh **từ
   `voice.json`**, danh sách câu của từng cảnh (số, chữ, mốc bắt đầu trong cảnh), danh sách asset local
   và danh mục template (`scene_templates.catalog()`, không dump toàn bộ kit) dưới dạng dữ liệu
   JSON-escape; trả **một kế hoạch cảnh JSON** (template + biến thể +
   slot, hoặc cảnh `custom` HTML, kèm `beats` tùy chọn theo câu). Code của Video Factory dựng
   `composition.html` từ kế hoạch, ghi lại `data-start`/`data-duration`/`--start`/`--d` theo đúng thời
   lượng giọng và mốc `--beat` của từng beat từ thời lượng câu trong `voice.json`.
4. **Kiểm tra tĩnh (Ops + worker):** allowlist thẻ/thuộc tính của kit; chặn thuộc tính lặp và `on*`,
   không inline `<script>` (chỉ `<script src>` trong kit), không `<meta>`/`<form>`/`<base>`/SVG/
   iframe/object/embed, `url()`/`src`/`href`/`srcset` ngoài kit/gói sau HTML-unescape và percent-decode
   lặp, `@import`/`image-set()`/CSS escape, font ngoài; `data-duration` hữu hạn và `--start`/`--d` khớp
   timeline; tổng `data-duration` khớp giọng đã lưu (≤ 0,2 giây); `section` mang
   `data-start`/`data-duration` mà thiếu `data-scene-id` là lỗi (cảnh lậu, không được kiểm thời lượng).
   Trong vùng một cảnh không được có chú thích/`<!DOCTYPE>`/CDATA/`<?` (trình duyệt đóng bogus comment
   ở `>` đầu tiên nên `<![CDATA[ > <audio>` là thẻ thật) và không có `html`/`head`/`body`/`title`/`main`
   (HTML5 parser gộp thuộc tính vào khung thật). Cảnh `custom` còn bị Ops chặn trước ở mức section của
   nó: allowlist thẻ (chỉ `<section>` ngoài cùng, thẻ chữ/ảnh của kit, `<source>` trực tiếp trong
   `<video>`), không `<!`/`<?`, không `id`, class lạ, lồng `<section>`, thuộc tính thời gian trên phần tử
   con, `position: fixed`, `!important`, `<video>` phải `muted` không `controls`. Kế hoạch sai được gửi sửa một lần
   (chỉ các entry lỗi); cảnh `custom` trượt kiểm tra tĩnh được gửi sửa chỉ HTML của cảnh đó. Tổng số lần
   sửa tối đa 2, sau đó cảnh lỗi dùng preset (kể cả id cảnh lạ: rebuild preset toàn bộ).
5. **Dựng (⑥–⑦, lượt dựng của worker, dùng lại WAV đã lưu):** worker gọi HyperFrames (`hyperframes render <thư mục dựng> -o video.mp4`, thư mục
   dựng chứa `index.html`, `HYPERFRAMES_RENDER_LOCK=off`, `TMPDIR` trên volume gói) trong container
   `network_mode: none`; ffmpeg ghép narration và kiểm định dạng.
6. **Phụ đề (⑧):** sinh `captions.srt` mức câu từ narration + thời lượng TTS; không nhận dạng giọng nói.
7. **Báo cáo:** ghi `report.json` rồi `render.done`. Mỗi lần một yêu cầu; giọng và dựng tuần tự, có
   timeout và `mem_limit` **[TL `design:371`, `design:557`]**.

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
trên server và mount chỉ đọc (xem README mục “Model VieNeu trên server”). Model thật đã chạy trong
container ở T037 (workflow Server check) và T028 (video đầy đủ).

## 7. Cách kiểm thử

- **Tự động, không model/mạng/ffmpeg:** TTS giả sinh WAV im lặng; renderer giả; kiểm tra checker chặn
  từng mẫu mạng, HTML lỗi 3 lần → preset (video vẫn xong, `report.json` ghi rõ), restart giữa render →
  dựng lại, hình–tiếng lệch ≤ 0,2 giây, giọng lệch kế hoạch vẫn dựng, `too_long`, cổng chặn clip > 5
  giây, prompt injection trong narration không đổi cách xử lý đầu ra. Luồng ba lượt chạy bằng bước dựng
  Ops thật + worker thật trên cùng kho gói (`services/ops/content/test_voice_first_flow.py`; chỉ TTS,
  renderer, model `motion` là giả). Chạy:
  `python3 -m unittest discover -s services/video-factory -p 'test_*.py'` và
  `python3 -m unittest discover -s services/ops -p 'test_*.py'`.
- **Cách ly mạng:** kiểm tra thủ công bằng Docker (`VIDEO_FACTORY_DOCKER_TEST=1 ...`), xem README; trên
  server thử một composition gọi mạng phải bị chặn.
- **Giọng thật trên server:** workflow **Server check** (`.github/workflows/server-check.yml`) chạy một
  lượt giọng VieNeu trên gói thử tạm, báo thời gian, RAM đỉnh và việc ghi vào thư mục model; xem README.
- **Video thật trên server:** workflow **Server check** (`.github/workflows/server-check.yml`) chọn
  `render` dựng trọn dây chuyền giọng → motion → dựng cho gói thử từ
  `templates/scene-script.example.yaml` bằng đúng bước dựng của Dispatcher
  (`scripts/server-render-check.sh`); báo cáo có kích thước, thời lượng, `report.json` (kit, audio,
  cảnh, warnings) và đường dẫn `video.mp4` trên server, để Giám đốc xem video T028 mà không cần luồng
  Telegram. Dây chuyền thật đã dựng video T028 (#80) qua Dispatcher; Giám đốc nghe và duyệt.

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
| 2 | ~~TTS thật~~ **Đã chốt D3 (2026-11-13): VieNeu-TTS v3 Turbo, SDK `vieneu==3.8.4`, ONNX CPU, Apache-2.0**; model chạy thật trên server (T037, 2026-11-14), T008 chốt làm giọng chính | — | Giám đốc |
| 3 | ~~Cách tính thời gian phụ đề~~ **Đã chốt: TTS theo câu + SRT mức câu**, dung sai 0,2 giây | — | T010 |
| 4 | ~~HyperFrames trên server: RAM, thời gian, số lần sửa~~ **Đã đo ở T028** (#80): dựng 321 s, RAM đỉnh 650 MB, 1 request `motion`, 0 lần sửa; lượt giọng RAM đỉnh 1359 MiB (T037, #155) | — | T028 |
| 5 | Font đủ dấu tiếng Việt và bộ nhận diện thật | `text_card` | Giám đốc/Channel Bible |
| 6 | Độ phân giải/fps: 1080×1920, 30 fps | — | Người duyệt spec (giữ nguyên) |
| 7 | **Đã chốt (T031):** gói trong volume `content-data`, `/packages/<content_id>/`, manifest version 1; hạn giữ `PACKAGE_RETENTION_DAYS` | Phase 2–3 | Người vận hành |
| 8 | Nối service `video-factory` vào compose, đo và chốt `mem_limit` | Deploy | PR hạ tầng sau/T028 |
