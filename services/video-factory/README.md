# Video Factory — dựng Shorts 1080x1920 trên server (T010)

Container riêng, **không mạng, không key**, chỉ đọc/ghi volume `/packages`; nhận
`render.request` do Ops ghi và trả `video.mp4`, `captions.srt`, `report.json` cùng
`render.done` hoặc `render.failed`. Ops (có mạng) gọi LLM vai trò `motion` để lập kế
hoạch cảnh JSON rồi dựng `composition.html` bằng code của Video Factory; worker trong đây
kiểm tra tĩnh rồi gọi HyperFrames.

```
script.yaml + scene durations ──(Ops: LLM motion + code dựng)──> composition.html + render.request
                                              │
                    container video-factory (network_mode: none)
                      TTS theo câu → timing → checker tĩnh → HyperFrames → ffmpeg audio mix/mux
                                              │
                     video.mp4 + captions.srt + report.json + render.done | render.failed
```

## Thành phần

| File | Việc |
|---|---|
| `static_check.py` | Allowlist thẻ/thuộc tính của kit; chặn thuộc tính lặp/`on*`, inline `<script>`, `<meta>`/`<form>`/`<base>`/SVG/iframe/object/embed, URL ngoài sau HTML-unescape + percent-decode, `@import`/`image-set()`/CSS escape, font ngoài; `data-duration` hữu hạn và `--start`/`--d` khớp timeline (dung sai 0,2 giây) |
| `timing.py` | Timeline cảnh/câu từ narration + thời lượng TTS; sinh `captions.srt` mức câu |
| `tts.py` | Giao diện `tts(text, voice) -> WAV + duration`; `SilentTTS` cho test; `VieNeuTTS` gọi SDK `vieneu` (v3 Turbo, ONNX CPU) nạp lười, model lấy từ `VIENEU_MODEL_DIR` mount chỉ đọc |
| `voice_poc.py` | POC T008: cùng đoạn văn mẫu, adapter VieNeu/Kokoro/tự thu âm, đo WAV thật + RTF + RSS, ghi `report.md`/`report.json` ngoài repo |
| `renderer.py` | `hyperframes render <thư mục dựng> -o ...` qua subprocess danh sách tham số; thư mục dựng phải có `index.html`, `HYPERFRAMES_RENDER_LOCK=off` và `TMPDIR` trên volume gói; tổng deadline 900 giây; ffmpeg trộn/ghép audio; injectable cho test |
| `audio_mixer.py` | Đọc manifest audio ngoài repo, chọn nhạc theo `video.mood`, đặt hiệu ứng ở đầu cảnh theo timeline TTS, tạo lệnh FFmpeg duck nhạc/hiệu ứng dưới lời kể và chuẩn hoá loudness hai lượt về -14 LUFS / -1.5 dBTP |
| `protocol.py` | Hợp đồng file, ghi nguyên tử, từ chối symlink/đường dẫn thoát gói, marker `.render.inprogress` |
| `worker.py` | Vòng lặp một yêu cầu/lần: lượt giọng (cổng `scene_script.py` + nhãn AI trước TTS, đo WAV thật, lưu `voice/` + `voice.json`) và lượt dựng (dùng lại giọng đã lưu, hình–tiếng lệch ≤ 0,2 giây), copy input vào thư mục dựng riêng rồi kiểm tra/dựng bản copy, ghi report, `render.done` sau cùng |
| `presets.py` + `kit/presets/` | 3 preset dự phòng (thẻ chữ, ảnh zoom, clip trong khung) |
| `scene_templates.py` | Bộ dựng cảnh xác định từ kế hoạch JSON (T052 phase 1, beat T070): `catalog()`, `validate_scene_plan()`, `render_scene()`, `build_document()`; 10 template kit x 30 biến thể bố cục, slot chữ được escape/cắt giới hạn, timing + mốc beat chỉ từ tham số; cỡ chữ tự co (`fit_font_size`) trong khoảng min/max và số dòng tối đa |
| `layout_check.py` | Đo hộp bố cục bằng Chrome headless (T084): mỗi dòng chữ và khối phải nằm trong vùng an toàn Shorts, không chồng nhau, không bị cắt; phần `check_boxes` là hình học thuần chạy ở mọi nơi |
| `kit/` | Khung HTML 1080x1920, CSS biến thương hiệu, animation keyframes, 10 cảnh mẫu, vùng an toàn `.scene-safe`/`.scene-body`, cột nội dung 792px, 30 class biến thể `tpl-<template>--<variant>` và các lớp `fit-*` cho chữ tự co |

## Kế hoạch cảnh JSON (T052 phase 1)

Thay vì bắt model viết tay cả `composition.html`, Ops gửi một **kế hoạch** (JSON mode):

```json
{
  "scenes": [
    {"id": "s1", "template": "kinetic-quote", "variant": "left",
     "slots": {"kicker": "HỒ SƠ ĐẦU TIÊN", "lines": ["Thành phố đã bán", "cầu thang"]},
     "beats": [{"slot": "lines", "sentence": 2, "effect": "line-reveal"}]},
    {"id": "s2", "template": "custom", "reason": "ý này cần bố cục riêng",
     "html": "<section class=\"scene clip\" data-scene-id=\"s2\">...</section>"}
  ]
}
```

`scene_templates.py` kiểm tra rồi dựng cảnh template bằng code:

- `catalog()` — 10 template (2–3 biến thể mỗi template, tổng 30): `big-number`,
  `clip-in-frame`, `illustrated-narrator` (kèm mood), `kinetic-quote`, `map`,
  `news-image-zoom`, `split-compare`, `sticker-pop`, `timeline`, `transition`. Mỗi
  template khai báo slot (`text`, `text_list`, `emphasis`, `asset`) với giới hạn ký tự
  và cờ bắt buộc; đây là dữ liệu Ops đưa vào prompt thay cho toàn bộ kit. Khối `beats`
  trong danh mục khai báo lược đồ beat, trần 6 beat mỗi cảnh và 8 tên hiệu ứng
  (`fade-up`, `pop`, `slide-left`, `slide-right`, `zoom-in`, `pan`, `line-reveal`,
  `highlight`) ánh xạ sang class CSS `fx-*` của kit.
- `validate_scene_plan(plan, scene_ids, assets, *, sentence_counts=None)` — trả
  `(scenes, errors)`; mỗi lỗi là `{"scene_id", "code", "message"}` nên Ops chỉ sửa hoặc
  thay preset đúng cảnh sai. Id cảnh phải khớp kịch bản, đúng thứ tự, không lặp;
  template/variant/slot phải có trong danh mục; asset phải nằm trong danh sách của gói
  và đúng loại ảnh/clip. `beats` là tùy chọn: mỗi beat gắn `slot` (slot chữ/ảnh của
  template, không phải `emphasis`) với `sentence` 1-based trong cảnh và `effect` trong
  danh mục; tối đa 6 beat, mỗi slot một beat. Số câu để chọn nằm trong danh sách
  `sentences` của từng mục `<thoi-luong>` (số `n`, chữ `text` từ `voice.json`, mốc
  `start_s` trong cảnh). `sentence_counts` là số câu đo được của từng cảnh (từ
  `voice.json`); thiếu nó thì beats bị từ chối với `beat_no_timing`, và mọi beat sai
  (kể cả beats trên cảnh `custom`) là `beat_invalid`.
- `render_scene(entry, *, scene_id, start_s, duration_s, assets, sentence_offsets=None)` —
  một `<section class="scene clip scene-safe">`; thân cảnh là `.scene-body` cộng đúng một
  modifier `.tpl-<template>--<variant>`. Mọi chữ được HTML-escape (`quote=True`) và cắt
  theo `max_chars`; không chuỗi model nào vào thuộc tính/CSS. Timing (`data-start`,
  `data-duration`, `--start`, `--d`) chỉ đến từ tham số đo TTS. Với beats, phần tử của
  slot nhận thêm class `fx-<effect>` và `style="--beat: <giây>s"`; mốc là phần tử
  `sentence - 1` của `sentence_offsets` (mốc bắt đầu từng câu trong cảnh, do Ops cộng
  dồn từ thời lượng câu trong `voice.json`), định dạng 3 chữ số thập phân và kẹp còn
  `max(0, duration_s - BEAT_ANIMATION_S)` — `BEAT_ANIMATION_S` = 0,6 giây, độ dài hiệu
  ứng dài nhất trong `kit/animations.css`, nên hiệu ứng của beat chạy hết trong cảnh.
  Slot lồng nhau nhận mốc hiệu lực `max(con, cha)` — hiện chỉ
  `news-image-zoom` lồng `caption` trong khối ảnh của slot `asset`, nên chú thích không
  hiện sớm hơn ảnh còn ẩn. Không có beats thì HTML giống hệt trước T070; cảnh có beats
  mà thiếu `sentence_offsets` (hoặc mốc ngắn hơn câu cao nhất) là `SceneTemplateError`,
  không đoán mốc — Ops coi đó là `template_render` và đi vòng sửa/preset.
- `build_document(sections, total_s)` — ghép bằng `presets.build_shell`; nạp đúng một
  `kit/lottie-runner.js` khi có cảnh `illustrated-narrator` dùng Lottie.

Cảnh `custom` chỉ được kiểm tra hình dạng ở đây; HTML tự do của nó vẫn đi qua
`static_check` và vòng sửa cảnh của Ops (`services/ops/content/motion.py`). Ops còn chặn
trước các vi phạm ảnh hưởng ra ngoài section: allowlist thẻ (chỉ `<section>` ngoài cùng,
thẻ chữ/ảnh của kit, `<source>` trực tiếp trong `<video>`), markup khai báo `<!`/`<?`, `id`,
class lạ, lồng `<section>`, thuộc tính thời gian trên phần tử con, `position: fixed`,
`!important`, `<video>` thiếu `muted` — để cảnh đó bị coi là lỗi kế hoạch thay vì lọt vào
composition.

## Vùng an toàn và bố cục cảnh (T084)

Mọi cảnh template dùng **một hợp đồng bố cục** trong `kit/styles.css` (biến CSS ở
`:root`, class `.scene-safe` / `.scene-body`):

| Vùng | Pixel trên khung 1080x1920 | Ghi chú |
|---|---|---|
| Trên | 288 px (15%) | thanh Shorts + tai thỏ/status bar |
| Dưới | 480 px (25%) | title, kênh, mô tả, progress bar |
| Trái | 96 px (8,9%) | lề chữ |
| Phải | 192 px (17,8%) | cột like/comment/share |
| Cột nội dung | 792 px, căn giữa hộp an toàn (tâm x=492) | một cột cho cả 30 biến thể |

Số liệu đối chiếu ngày **2026-11-20**: Google Ads "universal safe zone" cho video dọc
(Shorts) là 288/672/48/192 px. TikTok In-Feed trên file mẫu 720x1280 là 240/660/120/120 px,
cột nút phải 300 px từ y=840; nhân 1,5 khi quy về 1080x1920 được 360/990/180 px. Bản
672 px dưới của Google là cho quảng cáo có CTA; UI organic mà Giám đốc thấy chiếm khoảng
10–14% trên, 20–25% dưới và 12–15% phải (SocialKit/Reformat, đọc cùng ngày). Kit chọn
**288/480/96/192** cho YouTube Shorts: né thanh trên và cột nút phải, chừa đáy 25% theo
UI organic và giữ vùng dựng dùng được. Khung này không phủ hết UI TikTok in-feed (TikTok
cần đáy sâu hơn); bản TikTok-first phải tăng đáy theo số quy đổi ở trên.

`.scene-safe` căn giữa nhóm nội dung theo chiều dọc trong hộp; `.scene-body` là cột
792 px dùng `--layout-gap` chung. Biến thể `tpl-*` chỉ đổi căn chữ/bố cục bên trong,
không đổi cột và không dùng `margin: auto` để đẩy khối lệch tâm.

### Chữ tự co

`render_scene` chọn cỡ chữ trong khoảng min/max của từng lớp (`fit-title`,
`fit-quote`, `fit-caption`, `fit-support`, `fit-label`, `fit-value`, `fit-event`,
`fit-sticker`, `fit-compare`) và ghi `--fit: <px>` cùng trần `--fit-lines: <n>`;
CSS đọc `--fit`, còn `overflow-wrap: anywhere` tách từ dài. Bảng ước lượng độ rộng ký tự bảo thủ cho chữ
hoa/dấu tiếng Việt, nên chữ dài xuống dòng trong hộp thay vì tràn sang cột UI. Vùng
minh họa (`character-stage`, `preset-image`, `map-grid`, clip) và caption là hai phần
tử riêng, không chồng lên nhau; nhãn bản đồ nằm ngoài hình tròn.

### Kiểm tra bố cục

`layout_check.py` đo bằng đúng Chrome mà HyperFrames dùng: tắt animation, đo
`getBoundingClientRect` của từng dòng chữ/khối rồi báo `OUTSIDE_SAFE_AREA`,
`OVERLAP`, `CLIPPED_TEXT` hoặc `TOO_MANY_LINES`. Chạy 30 biến thể với chữ tiếng Việt
dài:

```sh
cd services/video-factory
python3 layout_check.py                 # cần Chrome/Chromium; --chrome <path> nếu lạ
python3 -m unittest tests.test_layout_check -v
```

Test tự bỏ qua phần Chrome khi máy không có trình duyệt; phần hình học thuần và hợp
đồng CSS vẫn chạy ở mọi nơi. Trong image video-factory (Dockerfile cài headless shell),
`tests/test_layout_check.py` chạy đủ 30 biến thể. CI tải font Be Vietnam Pro bản ghim
(cùng commit/sha256 với Dockerfile) vào `services/video-factory/fonts/` trước khi chạy
test nên Chrome đo đúng font production; probe đặt `<base>` về thư mục kit nên `../fonts/`
trong CSS được tải. Máy không có font đo bằng DejaVu/fallback và bảng ước lượng đã chừa
10% cho fallback rộng hơn. Đặt `VIDEO_FACTORY_CHROME` nếu Chrome nằm ngoài các đường dẫn
mặc định.


## Giao thức file

Ba lượt trên cùng thư mục gói (chi tiết: `docs/video-factory-spec.md` mục 3.1):

1. **Giọng:** Ops ghi `voice.request` (version 1, ghim `script_hash`). Worker TTS từng câu, lưu
   `voice/sentence-NN.wav` + `voice.json` (thời lượng thật từng câu/cảnh), rồi ghi `voice.done` hoặc
   `voice.failed`. Yêu cầu giọng được xử lý trước yêu cầu dựng.
2. **Motion (Ops):** đọc `voice.json`, LLM `motion` lập **kế hoạch cảnh JSON** (template + biến thể +
   slot, hoặc cảnh `custom`, kèm `beats` tùy chọn); code dựng `composition.html` theo thời lượng thật và
   cộng dồn thời lượng câu cho mốc `--beat` (preset nếu kế hoạch/
   cảnh lỗi, model lỗi, hết hạn mức hoặc thiếu key), ghi `scene_plan.json` (kế hoạch đã chuẩn hóa +
   mốc câu + `composition_sha256`) rồi ghi `render.request` ghim cùng digest. Chỉ đường toàn preset
   `run_preset` (không có client motion, hết hạn mức) mới không có `scene_plan.json`; khi model chạy
   nhưng một cảnh lỗi và rơi về preset **từng cảnh** thì kế hoạch vẫn có cảnh đó với `kind: preset`.
3. **Dựng:** worker dùng lại WAV đã lưu (không khớp digest/giọng → `voice_stale`); gói không có lượt giọng
   thì TTS ngay trong lượt dựng.
4. **Đạo diễn dựng (Ops, tùy chọn):** khi `RENDER_DIRECTOR_ENABLED` bật, sau `render.done` Đạo diễn xem
   contact sheet từng cảnh template (dựng từ chính video đó) và có thể đổi beat. Nếu đổi, Ops ghi
   **một** `render.request` mới hơn `render.done` (cùng `script_hash`/`voice_digest`, thêm khối
   `director`) cùng `composition.html`/`scene_plan.json`/`director.json` và ba bản sao
   `*.pre-director.*` nguyên tử; worker dựng lại đúng yêu cầu đó. Tối đa một vòng cho mỗi cặp (digest
   kịch bản, digest `voice.json`). Lượt dựng lại lỗi thì Ops trả composition/kế hoạch/yêu cầu trước
   Đạo diễn về (yêu cầu mới nhất mang `director_reverted`, `director.json` `status: "reverted"`) và
   worker dựng lại bản cũ đúng **một** lần; bản đã khôi phục mà lỗi tiếp thì là lỗi bình thường.

`render.request` (Ops ghi, version 1):

```json
{
  "version": 1,
  "content_id": "vn-0001",
  "composition": "composition.html",
  "script": "script.yaml",
  "script_hash": "sha256:<hex>",
  "voice": "vieneu-default",
  "scene_durations": {"s1": 4.0},
  "motion": {"role": "motion", "model": "<model>:free", "requests": 1,
             "tokens": 1200, "tokens_estimated": true,
             "template_scenes": ["s1", "s3"], "custom_scenes": [],
             "beat_scenes": ["s1"]},
  "repairs": 0,
  "preset_scenes": []
}
```

Bản dựng lại sau Đạo diễn dựng mang thêm khối `director` (khóa `motion` giữ nguyên, không
tính thêm lượt motion):

```json
"director": {"role": "render-director", "model": "deepseek-v4.1-flash",
             "prompt_version": "render-director-v2", "requests": 4,
             "scenes_reviewed": 3, "scenes_changed": 1,
             "issues": [{"scene_id": "s1", "labels": ["hien_som"], "sequence_ok": false}]}
```

`scene_plan.json` (Ops ghi, không thuộc `manifest.files`/`package_hash`) giữ per scene:
`id`, `kind` (`template`/`custom`/`preset`), `template`, `variant`, `slots`, `beats`,
`start_s`, `duration_s` và `sentences[]` (`n`, `text`, `start_s`, `duration_s`); cảnh
custom/preset không có slot/beat, và `composition_sha256` ghim đúng composition đã ghi (Đạo
diễn dựng chỉ áp beat khi digest còn khớp, lệch thì `plan_stale`). `director.json` ghi kết
quả vòng Đạo diễn (`status` `ok`/`changed`/`skipped`/`reverted`, `reason` khi bỏ qua hoặc
khi khôi phục, `render_request_sha256`, `script_hash`, `voice_digest`, số cảnh xem/đổi, nhãn
lỗi) và cũng không thuộc hash gói. Lô đổi beat còn ghi ba bản sao trước Đạo diễn
(`composition.pre-director.html`, `scene_plan.pre-director.json`,
`render.request.pre-director`), cũng bị loại khỏi `manifest.files`/`package_hash`; chúng bị
xoá khi khôi phục hoặc khi Ops `reset()` gói.

Worker ghi, theo thứ tự: `timing.json` (chẩn đoán), `video.mp4`, `captions.srt`,
`report.json` (mỗi file qua tên tạm rồi `os.replace`), cuối cùng `render.done`.
`render.failed`/`voice.failed` có `reason` (`script_gate`, `static_check`, `too_long`, `voice_stale`, ...),
`failing_scenes`, `errors`; Ops dùng để sửa cảnh (tối đa 2 lần) rồi ghi request mới.
Chỉ `render.done` là hoàn tất: file dở dang không bao giờ được tính; request mới hơn
`render.done` cũ vẫn được dựng lại. Container bị tắt giữa chừng để lại
`.render.inprogress`; lần chạy sau dọn tệp tạm còn sót và **dựng lại**, không dùng file cũ.

Thời lượng: Ops truyền `scene_durations` từ `voice.json` (WAV thật của đúng engine TTS) vào
`content/motion.py` (không fallback `duration_s` trong kịch bản). `duration_s` của kịch bản chỉ
là kế hoạch: lệch được ghi vào `report.json`, không dừng dựng. Ngưỡng 0,2 giây áp cho
composition so với giọng đã lưu (kiểm tra tĩnh, `static_check`); giọng thật quá giới hạn của
định dạng (`short` ≤ 180 giây) dừng với `too_long`. Composition được copy
cùng `assets/`/`kit/` vào thư mục dựng riêng, kiểm tra và dựng trên bản copy (chống
TOCTOU khi Ops ghi đè file).

`report.json` gồm thời lượng từng cảnh/câu, lệch (drift), `repairs`,
`preset_scenes`, `motion.requests/tokens` cùng `motion.template_scenes`/`motion.custom_scenes`
(số cảnh dựng từ template vs. HTML custom) và `motion.beat_scenes` (cảnh thật sự dựng
với beat; cảnh bị preset hoặc bị override ảnh không còn trong danh sách), khối `director`
(bản dựng lại sau Đạo diễn dựng: `model`, `prompt_version`, `requests`, `scenes_reviewed`,
`scenes_changed`, `issues`; bản dựng không qua Đạo diễn có khối rỗng), tỷ lệ nội dung
bên thứ ba, tài nguyên
theo giấy phép, cảnh `fair-use-claim`, và hợp đồng với package QA (T034):
`ai_disclosure`, `assets[{source,license,scene_id}]`, `scenes[{id,duration_s}]`,
`video.file`, `subtitles.file`. `ai_images` ghi hình AI đã dùng; `ai_image_fallbacks` ghi cảnh dùng preset
và lý do từ `images.json` (`budget`, `prompt_rejected`, `generation_failed`, `image_timeout`) hoặc `missing`
khi không có kết quả hình. Key cộng thêm `audio` ghi mood, trạng thái trộn,
cảnh báo, `files[{kind,file,source,license,license_name,title,attribution,...}]` cho từng
track/hiệu ứng thật sự được đưa vào video và `loudness` với số đo đầu ra của lượt chuẩn hoá
(`integrated_lufs`, `true_peak_dbtp`, `mode`, cùng mức đích `target_lufs` /
`target_true_peak_dbtp`). `loudness: null` nghĩa là lượt chuẩn hoá thất bại và video
ghép lời kể gốc.

Muốn biết audio có thật sự vào video hay không, đọc `report.json` của gói: `audio.mixed`
phải là `true`, `audio.files` phải có track/hiệu ứng, và `audio.warnings` phải rỗng
hoặc chỉ còn cảnh báo đã biết. Khi `audio.mixed` là `false` thì video chỉ có lời kể,
kể cả khi manifest có nhạc; đừng kết luận thư viện đã được dùng nếu chỉ thấy file nhạc
trong manifest.

## Thư viện nhạc nền và hiệu ứng (T046)

Thư viện do người vận hành tải **ngoài repo** và mount read-only tại
`/opt/video-factory/audio`. Compose lấy thư mục host từ
`VIDEO_FACTORY_AUDIO_HOST_DIR` (mặc định `/srv/marketing/audio`) và truyền đường dẫn
container qua `VIDEO_FACTORY_AUDIO_DIR`. Nếu thư mục hoặc manifest chưa có, worker
ghi cảnh báo và dựng chỉ với lời kể như trước; thư mục host rỗng được phép để container
vẫn khởi động. Không tải audio lúc build/runtime và không commit media vào repo.

Manifest `manifest.json` phiên bản 1 khai báo một `source` và `license` cho từng
file. `file` là đường dẫn tương đối bên trong mount, không được là symlink hoặc thoát
khỏi thư viện. Các trường tùy chọn `title`, `attribution` và `license_name` (tên giấy
phép hiển thị, ví dụ `CC BY 4.0`) đi theo asset vào `report.json`; thiếu chúng thì dòng
ghi công dùng tên file và `Unknown`. `mood` của track nhạc dùng đúng tập `AUDIO_MOODS` trong
`scripts/scene_script.py`: `calm`, `curious`, `dramatic`, `funny`, `mysterious`, `tense`, `warm`; ngoài ra manifest có thể khai thêm
track `default` (chỉ dùng cho manifest, kịch bản không được ghi `default`).
`kind` của hiệu ứng dùng các tên trong `AUDIO_EFFECTS`: `whoosh`, `pop`, `hit`,
`transition` (`none` chỉ là giá trị kịch bản để tắt hiệu ứng, không phải file); mixer vẫn
nhận `emphasis` như bí danh của `hit` và `whoosh` như bí danh của `transition` cho thư
viện cũ. Kịch bản chỉ được dùng các giá trị trong hai tập này; gate `scene_script.py`
báo lỗi kèm gợi ý khi gặp nhãn khác.

Giấy phép audio dùng cùng các giá trị chuẩn và alias với danh mục ở `scripts/scene_script.py`
(`public-domain`, `cc-by`, `cc-by-sa`, `licensed`, `press-kit`, `fair-use-claim`, cùng alias CC0/CC-BY phổ biến).
Giấy phép lạ vẫn giữ file trong kế hoạch nhưng worker ghi cảnh báo; Package QA kiểm tra lại
`report.json.audio.files` và chặn gói nếu nguồn hoặc giấy phép không hợp lệ.

Với file CC BY/CC BY-SA thật sự được trộn, `run_package` nối một dòng ghi công tất định
(``Music: <title> by <author> (<license>) <source>`` hoặc ``Sound effect: ...``) vào mô tả
YouTube và caption Telegram. Title/author lấy từ metadata Internet được làm sạch (bỏ
URL/@mention/#hashtag/HTML/ký tự điều khiển, tối đa 80 ký tự), nhãn giấy phép là nhãn cố
định theo giấy phép đã ánh xạ, và chỉ URL trang file Commons do code dựng mới được in.
Public domain/CC0 không cần dòng này. Package QA chặn gói nếu `report.json.audio.files` có
file CC BY/CC BY-SA mà thiếu đúng dòng ghi công trong YouTube hoặc Telegram, nên
auto-approval cũng không đi qua được; nếu riêng credit không vừa giới hạn nền tảng, QA
chặn thay vì làm hỏng lượt đóng gói. File CC BY/CC BY-SA thiếu `attribution` hoặc
`title` cũng bị chặn. Gói đã `packaged` trước thay đổi này còn lọt auto-approval cho tới
khi `approvals.py` thêm `audio_credits` vào bộ luật bắt buộc (Issue riêng, Max quản lý);
auto-approval mặc định tắt. **CC BY-SA chỉ dùng cho nhạc nền**: ShareAlike áp
cho chính file audio (và bản phối lại nó), không kéo theo video; builder từ chối CC BY-SA
cho hiệu ứng. Ưu tiên CC0/public domain hoặc CC BY; nếu chưa chắc về nghĩa vụ ShareAlike
thì không đưa file CC BY-SA vào catalog.

```json
{
  "version": 1,
  "music": [
    {
      "file": "music/curious.wav",
      "mood": "curious",
      "source": "https://audio.example/track",
      "license": "cc-by",
      "license_name": "CC BY 4.0",
      "title": "Curious Track",
      "attribution": "An Artist"
    }
  ],
  "effects": [
    {
      "file": "effects/whoosh.wav",
      "kind": "whoosh",
      "source": "https://audio.example/whoosh",
      "license": "CC-BY-4.0"
    },
    {
      "file": "effects/pop.wav",
      "kind": "pop",
      "source": "https://audio.example/pop",
      "license": "CC0-1.0"
    }
  ]
}
```

Worker khớp mood theo `video.mood`; không có nhãn thì chỉ chọn track `default`. Nếu không có track
khớp mood tường minh, worker thử `default`. Nhiều track cùng mood thì chọn track đầu
theo thứ tự tên file, ổn định giữa các lần dựng (chưa xoay vòng track). Mỗi cảnh sau cảnh đầu nhận hiệu ứng
`transition` (hoặc `whoosh`) tại `start_s` đo từ WAV TTS; `scene.audio.effect` có thể
chọn loại khác hoặc đặt `none`. Nhạc chạy ở mức thấp, được sidechain-compress khi có
lời kể với `level_sc=4`. Bảng đo review của graph gốc cho thấy ducking giảm dưới ~3 dB khi lời kể
dưới -25 dBFS (-27,1 dBFS → 1,04 dB; -23,1 dBFS → 3,64 dB), nên report cảnh báo từ mức đó trở xuống
hoặc khi không đo được. `level_sc=4` nâng sidechain 12 dB nên graph hiện tại còn duck mạnh hơn ở cùng
mức lời kể; ngưỡng cảnh báo vẫn giữ theo bảng đo đã duyệt vì mức TTS thật chưa đo.
Hiệu ứng được delay tới mốc cảnh; file thiếu, không đọc được hoặc nằm ngoài timeline bị bỏ riêng,
rồi toàn bộ mix qua limiter trước khi mux. Hiệu ứng dài bị cắt còn tối đa 1,5 giây với fade-out
0,25 giây, và duck theo sidechain dưới lời kể nên không che từ đầu tiên của cảnh; nhạc nền
fade-out 1,5 giây cuối thay vì bị `-t` cắt cứng.

Sau khi trộn (hoặc khi không có thư viện, với chính lời kể), renderer chạy hai lượt
`loudnorm` của ffmpeg: lượt đầu chỉ đo, lượt hai scale tuyến tính về **-14 LUFS integrated,
true peak -1.5 dBTP** (mức Shorts/Reels). Nhờ vậy video có hay không có nhạc đều cùng độ lớn;
số đo đầu ra nằm ở `report.json.audio.loudness`. Trên clip thử 48 kHz stereo tại máy phát
triển với ffmpeg 9.0.2, lượt đo + lượt chuẩn hoá tốn khoảng **0,4 giây cho clip 13 giây** và
**1,4 giây cho clip 60 giây** (dưới 3% thời lượng), không đáng kể so với ngân sách 900 giây;
máy chủ chậm hơn có thể lâu hơn.

Mọi lỗi audio tùy chọn — file hỏng, kế hoạch mix sai, ffmpeg trộn quá thời gian, hoặc lượt
chuẩn hoá loudness lỗi — chỉ ghi cảnh báo và quay về ghép lời kể (đã chuẩn hoá nếu lượt đó
thành công), không làm hỏng gói. Deadline tổng HyperFrames + trộn + chuẩn hoá + mux vẫn là
900 giây; hết deadline ở bước mux vẫn dừng render như trước.

Thư viện thật chưa được tải; `video.mood` và `scene.audio.effect` là metadata tùy
chọn ở gói script. Prompt writer (T050) đã sinh hai nhãn này từ tập đóng ở
`scripts/scene_script.py`; khi tải thư viện, đặt `mood`/`kind` trong manifest theo đúng
tập đó để nhạc và hiệu ứng khớp kịch bản.

### Dựng thư viện audio

Công cụ vận hành `scripts/build-audio-library.py` đọc catalog tiêu đề file Commons đã
commit tại `templates/audio-library.catalog.json` (đã đối chiếu ngày 2026-11-20), chỉ
nhận giấy phép public domain/CC0/CC BY/CC BY-SA, tải file vào `music/` + `effects/`,
và ghi `manifest.json` phiên bản 1. Mục không đạt giấy phép, host, đuôi file hoặc giới
hạn 20 MB bị báo lý do và bỏ qua; manifest chỉ liệt kê file đã nhận và lệnh trả mã 1
nếu có mục bị bỏ qua. Chạy lại an toàn: file cùng sha256 được giữ nguyên, manifest chỉ
đổi khi nội dung đổi; lỗi mạng tạm thời giữ file đã nhận của lần trước cho đúng vai trò,
còn nếu mọi mục bị từ chối thì manifest cũ bị xoá để không khai file không còn dùng được.
Không cần key và không commit file âm thanh.

Chạy từ bản deploy trên server (mặc định `$HOME/marketing-deploy/src`) và thử
`--dry-run` trước; dry-run chỉ in kế hoạch, không tải hay ghi gì:

```sh
cd "$HOME/marketing-deploy/src"
python3 scripts/build-audio-library.py \
  --catalog templates/audio-library.catalog.json \
  --out /srv/marketing/audio --dry-run
```

Thư mục `/srv/marketing/audio` có thể vẫn thuộc `root` (Compose tạo bằng
`create_host_path`), nên lần ghi thật cần `sudo` hoặc chown cho user vận hành trước:

```sh
sudo mkdir -p /srv/marketing/audio
sudo chown "$(id -un):$(id -gn)" /srv/marketing/audio   # hoặc giữ quyền root và dùng sudo
python3 scripts/build-audio-library.py \
  --catalog templates/audio-library.catalog.json \
  --out /srv/marketing/audio
```

Mount read-only thấy file mới ngay, nhưng nên khởi động lại container để chắc chắn;
nếu không, lần render kế tiếp vẫn đọc manifest mới:

```sh
cd "$HOME/marketing-deploy/infra"
docker compose --profile video restart video-factory
```

## POC giọng đọc (T008)

Bộ POC so **VieNeu-TTS v3 Turbo (Apache-2.0)**, **Kokoro** và **tự thu âm** trên cùng
một đoạn văn mẫu 18 câu (~55 giây, giọng kể "chuyện lạ có thật", không nêu tên
người thật). Mỗi engine tổng hợp từng câu; runner đo **thời lượng WAV thật** bằng
`wave`, thời gian tổng hợp, RTF (thời gian tổng hợp / thời lượng audio, nhỏ hơn là
nhanh hơn), peak RSS và thông số máy. Kết quả gồm WAV từng câu + `full.wav` +
`report.md` + `report.json`, luôn nằm **ngoài repo** (mặc định dưới volume
packages, script dùng `$HOME/voice-poc/out`).

Kokoro **không hỗ trợ tiếng Việt chính thức** (model card chỉ liệt kê 8 ngôn ngữ
en/es/fr/hi/it/ja/pt/zh), nên engine này bị bỏ qua có chủ đích, không import và
không tải model. Muốn thử bản cộng đồng (ví dụ Space `hugging-apps/kokoro-vietnamese`)
thì phải tự xác minh giấy phép và chất lượng — mục này **cần xác minh**.

### Chạy trên server (Hậu)

Điều kiện: Linux, Python >= 3.10, >= 4 GB đĩa trống (khuyến nghị 8 GB), >= 2 GB
RAM khả dụng (khuyến nghị tổng 8 GB), 2+ vCPU. Không cần GPU, không cần API key:
script mặc định bỏ `HF_TOKEN`/`HUGGING_FACE_HUB_TOKEN` khỏi môi trường (vì
`huggingface_hub` sẽ dùng nếu có); đặt `VOICE_POC_KEEP_HF_TOKEN=1` nếu thật sự cần
token để tải model. Script không tự đọc file key nào.
Ước tính tải: package + venv ~1 GB, model VieNeu v3 Turbo + tokenizer ~1 GB. Nếu VieNeu báo lỗi phiên âm, cài
thêm `espeak-ng` (`sudo apt-get install -y espeak-ng`); script sẽ cảnh báo khi thiếu.

```sh
# trên server, trong repo marketing-code
bash scripts/voice-poc.sh
```

Script tạo venv cách ly `$HOME/voice-poc/venv`, đặt `HF_HOME`/cache model,
`PIP_CACHE_DIR`, `XDG_CACHE_HOME` và `PYTHONDONTWRITEBYTECODE=1` ngoài repo trước khi
cài, pin `vieneu==3.8.4` trong `scripts/voice-poc-constraints.txt` (chưa pin dependency
bắc cầu vì chưa kiểm chứng trên server — rủi ro bản mới đổi hành vi), rồi chạy
`python -m voice_poc --engines vieneu,kokoro,recorded --device cpu`. Script **không**
chạy Docker, không chạm container Hermes/Ops, không cần key (mặc định bỏ `HF_TOKEN`).
Trước khi tải, script in
ước tính dung lượng, **dừng** nếu đĩa trống < 4 GB hoặc RAM khả dụng (`MemAvailable`)
< 2 GB (bỏ qua bằng `VOICE_POC_FORCE=1`), và yêu cầu xác nhận bằng `VOICE_POC_YES=1`
hoặc trả lời `y` khi chạy trong terminal.

Để không tranh CPU/IO với Hermes và Ops trên cùng server, script chạy bước Python dưới
`nice -n 19` và `ionice -c3` khi máy có hai lệnh này, đặt `OMP_NUM_THREADS`
(`VOICE_POC_THREADS`, mặc định 2) và truyền `--threads` cho VieNeu **chỉ khi** SDK nhận
tham số này; nếu SDK không nhận, `OMP_NUM_THREADS` thường **không** giới hạn thread
pool riêng của onnxruntime, script chỉ ghi `threads_passed: false` và vẫn cần theo dõi CPU.

Tự thu âm: đặt WAV vào `$HOME/voice-poc/recorded/` theo đúng thứ tự câu
(`01.wav` … `18.wav`, cùng đoạn văn mẫu), rồi chạy lại script. File `.wav`/`.WAV`
được sắp tự nhiên (1, 2, 10); POC bỏ qua `sentence-*.wav` và `full.wav` do lần chạy
trước sinh ra để không đọc nhầm output của chính nó. Đường dẫn ra và thư mục
thu âm chỉ nhận qua `VOICE_POC_OUT` / `VOICE_POC_RECORDED_DIR` (script từ chối cờ
`--out`/`--recorded-dir` để tránh đường dẫn tương đối lọt vào repo); có thể truyền
thêm tham số CLI khác, ví dụ:

```sh
bash scripts/voice-poc.sh --engines vieneu,recorded
VOICE_POC_OUT="$HOME/voice-poc/out-thu" bash scripts/voice-poc.sh --engines fake  # kiểm tra kit, WAV im lặng
```

Chỉ trên máy chủ khác có Python >= 3.10 và đã cài engine (không chạy trong container
`video-factory`: container không có mạng nên không tải được model/tokenizer, rootfs chỉ đọc nên
không ghi được cache hay kết quả, và POC cần so sánh cả Kokoro lẫn bản tự thu âm rồi ghi báo cáo
ra ngoài repo), có thể gọi trực tiếp:

```sh
cd services/video-factory
python3 -m voice_poc --engines vieneu,kokoro,recorded \
  --out /duong/dan/ngoai-repo --recorded-dir /duong/dan/wav --device cpu
```

Engine thiếu package/model → thoát mã khác 0 kèm lý do rõ; Kokoro và thư mục thu âm
rỗng chỉ bị **bỏ qua** và ghi lý do trong báo cáo. `--model-id` mặc định để trống
cho SDK chọn `pnnbao-ump/VieNeu-TTS-v3-Turbo` (Apache-2.0); chỉ truyền khi
muốn đổi model. SDK cũng tải tokenizer `OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX`
(Apache-2.0 theo model card, kiểm tra 2026-11-14; khớp bảng giấy phép bên dưới). **Không** dùng
biến thể 0.3B (CC BY-NC).
Nếu SDK báo cần giọng preset, chạy lại với `--voice "<tên giọng>"` (danh sách lấy từ
`vieneu.list_preset_voices()` trong tài liệu SDK); script truyền nguyên `--voice` xuống CLI.

### Giám đốc nghe và chốt

Tải thư mục kết quả về máy (ví dụ `scp -r <user>@<server>:$HOME/voice-poc/out ./voice-poc-out`),
mở `report.md`, nghe `full.wav` của từng engine (và từng câu nếu cần), rồi ghi lựa
chọn + lý do vào Issue #16. So sánh chính là **nghe**, không chỉ RTF/WER; các cột
số đo chỉ để loại phương án không chạy nổi trên server.

### Giấy phép

| Phương án | Giấy phép | Tiếng Việt | Nguồn |
|---|---|---|---|
| VieNeu-TTS v3 Turbo (mặc định SDK) | Apache-2.0 | Có (model gốc tiếng Việt) | [repo](https://github.com/pnnbao97/VieNeu-TTS), [model card](https://huggingface.co/pnnbao-ump/VieNeu-TTS-v3-Turbo), [PyPI](https://pypi.org/project/vieneu/) |
| Tokenizer `MOSS-Audio-Tokenizer-Nano-ONNX` (SDK tự tải) | Apache-2.0 (model card, kiểm tra 2026-11-14) | Dùng kèm VieNeu | [model card](https://huggingface.co/OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX) |
| VieNeu-TTS 0.3B | CC BY-NC 4.0 (phi thương mại) | Có | [repo](https://github.com/pnnbao97/VieNeu-TTS) — **không dùng** |
| Kokoro-82M | Apache-2.0 | **Không hỗ trợ chính thức** | [model card](https://huggingface.co/hexgrad/Kokoro-82M), [danh sách giọng/ngôn ngữ](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md), [GitHub](https://github.com/hexgrad/kokoro) |
| Tự thu âm | Của Giám đốc | Có | Không phụ thuộc model bên thứ ba |

Lưu ý: giấy phép model không thay cho điều khoản của dependency, giọng preset hoặc
quyền của người được clone giọng; trước khi dùng thương mại phải kiểm tra lại
model card/phiên bản thực tế — phần này **cần xác minh** ở bước chốt T008.

## Chạy test (CI, không mạng/model/ffmpeg)

```sh
python3 -m unittest discover -s services/video-factory -p 'test_*.py'
```

Test dùng TTS giả sinh WAV im lặng, file audio giả nhỏ trong thư mục tạm,
`module vieneu` giả inject qua `sys.modules`, renderer/FFmpeg runner giả; không cần
HyperFrames, Chrome, ffmpeg, model, key hay mạng.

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

Base `node:22.20.0-bookworm-slim`; Python runtime nằm trong venv riêng
`/opt/video-factory/venv` (root sở hữu, chỉ đọc lúc runtime) với `vieneu==3.8.4` và PyYAML
pin ở `requirements-vieneu.txt`, dependency bắc cầu pin trong `constraints-vieneu.txt` (sinh từ
image đã build); ffmpeg, Debian font dự phòng, `hyperframes@0.9.26` và Chrome
headless shell (`hyperframes browser ensure`) cài trong image. Venv không cài extra
CUDA/torch (chỉ `onnxruntime` CPU), `PATH` và `CMD` dùng python của venv. Model VieNeu
**không** nằm trong image: mount read-only khi chạy (mục “Model VieNeu trên server”).
User phi root `vf`, `HOME=/home/vf`; Chrome/HyperFrames cache bake tại
`/opt/video-factory/browser-cache` (chỉ đọc lúc runtime, không tải lại). Runtime
**không cần mạng**.

### Font thương hiệu (Be Vietnam Pro)

Image cài sẵn **Be Vietnam Pro** Regular (400) và Bold (700) tại
`/opt/video-factory/fonts/` theo Channel Bible mục 8 (giấy phép SIL OFL 1.1). Hai file
`.ttf` và `OFL.txt` được tải **lúc build** từ Google Fonts ở đúng commit
`c13390277dfb1fcc7415d84ef7ef9cfc1e52f8c1`; `Dockerfile` ghi sha256 từng file và
`sha256sum -c` làm build fail nếu lệch. `curl` chỉ được cài trong đúng layer tải font rồi
purge ngay nên runtime không có `curl`. Font **không** commit vào repo và runtime không
tải mạng. `kit/styles.css` dùng `font-family: "Be Vietnam Pro", "DejaVu Sans"`; worker
copy thư mục font vào `fonts/` của thư mục dựng nên Chrome nạp qua `@font-face`.
Fontconfig cũng nhận family này (`fc-list` thấy trong image), nhưng đường dựng chính vẫn
là file tương đối cạnh `index.html`. `fonts-dejavu-core` ở lại làm fallback.

Thứ tự ưu tiên khi chạy: (1) `VIDEO_FACTORY_FONTS` trỏ tới thư mục dùng được trong
container; (2) thư mục mount read-only **đè lên** `/opt/video-factory/fonts/` (mount
thắng nội dung image); (3) font bake trong image. Compose truyền
`VIDEO_FACTORY_FONTS: ${VIDEO_FACTORY_FONTS:-}`: biến rỗng dùng font trong image; biến
trỏ tới thư mục thiếu/sai thì worker ghi **một** dòng cảnh báo (chỉ tên thư mục, không
lộ đường dẫn host) rồi vẫn dùng font trong image, không rơi về DejaVu. Worker chỉ copy
file thường, bỏ qua symlink; chỉ khi cả override lẫn font image đều thiếu (máy dev,
image cũ) mới dựng với DejaVu. Mount `:ro` không phá `read_only: true` của compose.

### Nhân vật minh họa và Lottie

Kit có mẫu `scenes/illustrated-narrator.html`, lấy màu từ Channel Bible (`#0F172A`,
`#F59E0B`, `#F8FAFC`) và dùng một nhân vật Open Peeps phi thực tế. Hình `peep-37.svg`
được tải lúc image build từ Open Peeps theo upload revision `5e5355ed4600809f5a8dad51`;
SHA-256 được kiểm tra trong `Dockerfile`. [Open Peeps](https://www.openpeeps.com/) công bố
hình theo [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/), cho phép sử dụng thương mại (đọc ngày 2026-11-15). Nguyên văn giấy phép nằm trong
`kit/licenses/OPEN_PEEPS-CC0-1.0.txt`.

`kit/lottie-runner.js` là runner do dự án viết, được build nhúng animation Lottie đã
kiểm tra `kit/animations/mood-sparkle.json`; runner chuyển keyframe tuyến tính thành CSS
keyframes để HyperFrames seek theo từng frame. Runner chỉ hỗ trợ animation này, không
dùng timer, thời gian hệ thống, số ngẫu nhiên hay mạng. Chỉ file runner này được checker
cho phép. Cả runner lẫn JSON do dự án tự tạo. `report.json` ghi nguồn, giấy phép, phiên
bản, hash nguồn và `shipped_sha256` của mọi tài nguyên T044 được composition dùng trong
`kit_assets`; worker kiểm tra tệp trong kit tồn tại và hash nguồn khớp manifest trước khi
gọi TTS, thiếu hoặc lệch là dừng. Ảnh nhân vật và dữ liệu Lottie chỉ có trong image đã
build: repo không có `kit/characters/peep-37.svg` và runner trong repo không kèm dữ liệu
animation, nên dựng ngoài image sẽ thiếu ảnh và hiệu ứng.

Build cần mạng và phụ thuộc CDN Webflow của Open Peeps. URL dùng upload revision bất biến
và SHA-256 nên nội dung không đổi, nhưng nếu CDN gỡ file hoặc chặn request thì build fail.
Rủi ro đã chấp nhận: `curl` cài trong layer build không ghim phiên bản (purge ngay sau
đó), phụ thuộc CDN bên thứ ba, và request phải giả lập `Referer`/User-Agent trình duyệt
vì CDN chỉ trả file cho request giống trình duyệt — đây không phải kiểm soát truy cập và
có thể hỏng nếu CDN đổi chính sách. Khi cần bỏ phụ thuộc, tải SVG một lần rồi đưa vào kho
tài nguyên nội bộ (object storage/mirror do nhóm kiểm soát), đổi URL trong Dockerfile và
giữ nguyên SHA-256; không commit SVG vào repo.

Kiểm tra SDK có trong image (không cần model, không cần mạng):

```sh
docker run --rm --network none --read-only --user 10001 --tmpfs /tmp:size=64m \
  --entrypoint /opt/video-factory/venv/bin/python marketing/video-factory:0.1.0 -c \
  "import vieneu.v3turbo, vieneu._v3_turbo_engine.onnx_runtime_lite, vieneu_utils.phonemize_text, sea_g2p, onnxruntime; print('vieneu ok', onnxruntime.__version__)"
```

`--tmpfs /tmp` cần thiết vì onnxruntime/OpenMP tạo file tạm ngay khi import (rootfs chỉ đọc thì
abort); compose đã có `/tmp` tmpfs nên runtime không đổi. Đây đúng là chuỗi runtime ONNX/CPU mà
cổng build trong Dockerfile kiểm tra (thêm `onnx_denoiser`, `speaker.onnx_extractor`/
`speaker.fbank` và `kaldi_native_fbank` — wheel native mà SDK chỉ import trong hàm), nên lệnh
trên lặp lại được kiểm tra đó trên image đã build, không cần model và không cần mạng.

Dung lượng đo ngày 2026-11-14 (`linux/amd64`, base + Chrome + venv): image ~3,03 GB, riêng venv
~957 MB. Phần lớn dung lượng SDK là `gradio`/`librosa`/`scipy`/`pandas` do `vieneu` khai báo
dependency cứng; chưa cắt vì chưa xác minh được đường import nào dùng tới chúng (T028).

## Compose

Service `video-factory` nằm trong `infra/docker-compose.yml` với `profiles: ["video"]`: lệnh
`docker compose up -d --build` của `scripts/deploy.sh` **không** build hay khởi động nó. Chạy thử trên
server (từ `infra/`):

```sh
docker compose --profile video build video-factory
docker compose --profile video run --rm video-factory python3 -u worker.py --once --tts fake
```

Cấu hình: `network_mode: none`, rootfs chỉ đọc, `/tmp` (tmpfs 1g) và `HOME` là tmpfs, không cổng,
không Docker socket, không key, `restart: on-failure:3` (tự chạy lại sau reboot hoặc khi bị kill, tối đa 3 lần để lỗi khởi động không lặp vô hạn).
Giới hạn khởi đầu qua biến môi trường: `VIDEO_FACTORY_MEM_LIMIT` (4g), `VIDEO_FACTORY_CPUS` (1.5,
không được vượt số CPU của host), `VIDEO_FACTORY_SHM_SIZE` (1g, Chrome cần hơn 64 MB mặc định;
shm và tmpfs đều tính vào `mem_limit`, phải xác minh lại ở T028). Volume `content-data` mount cố
định tại `/packages` trong container này (Ops giữ đường dẫn riêng của nó). Cả Ops và Video Factory
dùng nhóm chung `content` (GID 10010, cố định trong Dockerfile): `/packages` trong image thuộc nhóm
đó với mode 2775 (setgid), nên thư mục gói mới thừa hưởng group và ghi được từ cả hai user. Volume
đã tồn tại trên server được **mỗi bên tự sửa phần do user của mình sở hữu** khi khởi động
(`ensure_shared_store`); nếu `/packages` không ghi được bởi user hiện tại, hai bên ghi một dòng
cảnh báo.

Thư viện audio mặc định lấy từ `/srv/marketing/audio` trên host (`VIDEO_FACTORY_AUDIO_HOST_DIR`)
và mount chỉ đọc tại `/opt/video-factory/audio`. Vì Compose tạo thư mục thiếu với `create_host_path: true`,
hãy tạo thư mục và giao quyền cho user chạy lệnh tải file trước khi khởi động. Cùng cơ chế đó,
gõ sai đường dẫn host sẽ **tạo một thư mục rỗng ở đường dẫn sai** thay vì báo lỗi: worker vẫn
khởi động, thư viện rỗng nên chỉ cảnh báo `audio library manifest unavailable` và render không
nhạc/hiệu ứng. Khi nghi ngờ, kiểm tra `report.json.audio.mixed`/`warnings` và sửa biến môi trường
rồi chạy lại gói.

```sh
sudo mkdir -p /srv/marketing/audio
sudo chown "$(id -un):$(id -gn)" /srv/marketing/audio
```

Thay đường dẫn trong hai lệnh nếu đặt `VIDEO_FACTORY_AUDIO_HOST_DIR` khác mặc định. Worker chỉ cần
quyền đọc; người vận hành cần quyền ghi để chép manifest và audio vào thư viện.

| Biến | Mặc định | Việc |
|---|---|---|
| `VIDEO_FACTORY_AUDIO_HOST_DIR` | `/srv/marketing/audio` | Thư mục audio trên host, mount read-only vào Video Factory; tạo và cấp quyền cho user vận hành trước khi khởi động |

Build context là repo root; `Dockerfile.dockerignore` chỉ cho vào những file mà Dockerfile COPY.
Font thương hiệu **đã có trong image** tại `/opt/video-factory/fonts/` (Be Vietnam Pro,
OFL), compose không mount font nhưng truyền `VIDEO_FACTORY_FONTS` từ môi trường host
(mặc định rỗng → dùng font trong image). Muốn đè bằng bộ font riêng: mount read-only vào
đúng `/opt/video-factory/fonts/` (xem volume mẫu bị comment trong compose) hoặc đặt
`VIDEO_FACTORY_FONTS` trỏ tới mount khác; biến trỏ sai thì worker cảnh báo một dòng và
vẫn dùng font trong image, không fallback DejaVu.

`read_only: true` yêu cầu tmpfs cho `HOME` và `/tmp`: Chrome ghi profile/cache tạm vào
`HOME`, còn Chrome/HyperFrames binary đã bake trong image tại
`/opt/video-factory/browser-cache` (chỉ đọc). Nếu T028 đo thấy HyperFrames cần ghi thêm
trong cache, đổi `HYPERFRAMES_CACHE_DIR` sang tmpfs và chạy `hyperframes browser ensure`
trong entrypoint (vì không có mạng nên phải copy cache từ image trước).

### Model VieNeu trên server (T010, D3)

`VieNeuTTS` trong `tts.py` dùng SDK chính thức `vieneu==3.8.4` ở backend ONNX/CPU
(Apache-2.0, quyết định D3 ngày 2026-11-13). SDK được import **lười** ở câu TTS đầu tiên;
container không có mạng nên model + tokenizer phải có sẵn và được mount **chỉ đọc**:

| Biến | Mặc định | Việc |
|---|---|---|
| `VIENEU_MODEL_HOST_DIR` | `/srv/marketing/models/vieneu` | Thư mục trên host chứa cache Hugging Face đã tải sẵn; nên đặt đường dẫn tuyệt đối, ngoài repo |
| `VIENEU_MODEL_DIR` | `/opt/video-factory/models/vieneu` | Đường dẫn mount trong container; adapter đọc biến này |
| `VIENEU_THREADS` | `2` | Số thread ONNX; compose cũng đặt `OMP_NUM_THREADS` cùng giá trị |

Trước khi import SDK, adapter đặt `HF_HUB_OFFLINE=1` và trỏ `HF_HOME` / `HF_HUB_CACHE`
(`HUGGINGFACE_HUB_CACHE` cho bản cũ) vào `VIENEU_MODEL_DIR`. Thiếu thư mục hay package thì worker dừng
với `TTSUnavailableError` nêu rõ setting/package (reason `tts_unavailable`), không tạo
video không tiếng. Lỗi SDK được ghi một dòng đã làm sạch ra stderr (loại exception +
basename, không full path) để còn chẩn đoán. `render.request.voice` được truyền nguyên làm
tên giọng preset của SDK; `vieneu-default`/`default`/rỗng dùng giọng mặc định.

Tải model một lần trên server (có mạng), ngoài repo. Cách gọn là dùng lại cache của POC
(`$HOME/voice-poc/cache/huggingface`), hoặc tải bằng `huggingface-cli` với cùng `HF_HOME`:

```sh
export VIENEU_MODEL_HOST_DIR="/srv/marketing/models/vieneu"
mkdir -p "$VIENEU_MODEL_HOST_DIR"   # có thể cần sudo rồi chown cho user chạy compose
HF_HOME="$VIENEU_MODEL_HOST_DIR" HF_HUB_OFFLINE=0 huggingface-cli download pnnbao-ump/VieNeu-TTS-v3-Turbo
HF_HOME="$VIENEU_MODEL_HOST_DIR" HF_HUB_OFFLINE=0 huggingface-cli download OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX
```

Cache phải giữ đúng layout `hub/` do Hugging Face tạo (adapter trỏ `HF_HUB_CACHE` vào
`<VIENEU_MODEL_DIR>/hub`). Nếu dùng lại cache POC, đặt
`VIENEU_MODEL_HOST_DIR="$HOME/voice-poc/cache/huggingface"`. Đặt trong `settings.env` (xem `infra/settings.env.example`):

```sh
VIENEU_MODEL_HOST_DIR=/srv/marketing/models/vieneu
VIENEU_MODEL_DIR=/opt/video-factory/models/vieneu
VIENEU_THREADS=2
```

Compose mount `${VIENEU_MODEL_HOST_DIR}` vào `${VIENEU_MODEL_DIR}` với `:ro` và
`create_host_path: false`: thiếu thư mục host thì compose báo lỗi thay vì tự tạo thư mục
rỗng thuộc root. Dockerfile cũng đặt sẵn `HF_HOME`, `HF_HUB_CACHE`, `HF_HUB_OFFLINE` để
thứ tự import không quan trọng. Hugging Face có thể vẫn cố tạo thư mục con/lock dưới cache
ngay cả khi model đã tải đủ; mount read-only sẽ chặn việc đó. Đã xác minh trên server
(T037, 2026-11-14): lượt giọng xong, không file nào bị ghi vào thư mục model.

**SDK trong image:** `vieneu==3.8.4` (đúng bản D3) cài trong venv `/opt/video-factory/venv`
qua `requirements-vieneu.txt` + `constraints-vieneu.txt`; bước build kiểm tra đúng phiên bản,
**không** có `torch`/CUDA và import **thật** chuỗi ONNX/CPU (`vieneu.v3turbo`, phonemizer
`vieneu_utils.phonemize_text` + `sea_g2p`, engine `onnxruntime`, `speaker`/`fbank`), nên thiếu
lib hệ thống hay wheel native hỏng là build fail ngay. Bước đó chạy với `HF_HUB_OFFLINE=1` và
`HF_HOME` tạm rồi kiểm tra thư mục này còn rỗng, để SDK không tải model trong lúc build.
Model + tokenizer vẫn phải có sẵn trên server (mục này) vì container không có mạng; thiếu model
thì `--tts vieneu` vẫn dừng ở `tts_unavailable`.

Ví dụ đường dẫn trên server (2026-11-14; đường dẫn, không phải bí mật):
`VIENEU_MODEL_HOST_DIR=$HOME/marketing-deploy/shared/models/vieneu`, layout `hub/`, ~2,1 GB,
VieNeu rev `61b85e3`, tokenizer rev `ceff0d0`. Đường dẫn thật đặt trong `settings.env` của từng
server, không commit.

Model thật đã chạy trong image trên server (T037, #155, workflow Server check): RAM đỉnh
container 1359 MiB, 7 câu trong 40 s gồm nạp model (hệ số thời gian thực ~2), không ghi vào
thư mục model; video đầy đủ đã dựng ở T028 (#80). Nếu sau này báo lỗi phiên âm thiếu
`espeak-ng`, bổ sung gói đó vào apt list của Dockerfile (như hướng dẫn POC ở trên).

## Kiểm tra cách ly mạng (thủ công, cần Docker)

Test tự động bỏ qua nếu không đặt biến môi trường. Chạy:

```sh
VIDEO_FACTORY_DOCKER_TEST=1 python3 -m unittest \
  services/video-factory/tests/test_network_isolation.py -v
```

Kiểm tra container `--network none` không mở được kết nối ra ngoài. Trên server còn
kiểm tra thật: `docker compose exec video-factory python3 -c "..."` phải thất bại, và
một composition cố tình gọi mạng phải bị checker chặn trước render.

## Kiểm tra giọng thật trên server (không cần SSH)

Workflow **Server check** (`.github/workflows/server-check.yml`, chạy tay ở tab Actions) chạy trên
runner self-hosted ngay trên server (transport local, không SSH, không cần secret SSH) và chạy
`scripts/server-voice-check.sh`:

1. kiểm tra `ops` và `video-factory` đang chạy, model mount chỉ đọc;
2. tạo gói thử tạm `check-<số lần chạy>` từ `templates/scene-script.example.yaml` rồi ghi
   `voice.request` — worker đang chạy tự làm lượt giọng như với Dispatcher, không render;
3. chờ `voice.done`/`voice.failed`, lấy mẫu RAM container mỗi 2 giây;
4. báo cáo: thời gian, RAM đỉnh, số câu, thời gian trung bình mỗi câu, thời lượng từng cảnh,
   có file nào bị ghi vào thư mục model không, và log worker; rồi xoá gói thử.

Nhập số Issue (vd `155`) để workflow comment báo cáo lên Issue đó. Không deploy, không đổi cấu
hình, không đọc `settings.env`; dùng chung concurrency group với deploy nên không chạy chồng.

## Kiểm tra dựng video thật trên server (không cần Telegram)

Cùng workflow **Server check**, chọn `render` → `scripts/server-render-check.sh` dựng trọn dây
chuyền cho gói thử (T028), để Giám đốc xem video thật (T044 chữ, T046 âm thanh, T047 nhịp) mà
không cần luồng Telegram:

1. tạo gói thử `check-<số lần chạy>` từ `templates/scene-script.render-check.yaml (chỉ chữ/code, không cần ảnh hay clip ngoài)`;
2. một lượt `ops python3 -` dùng đúng bước dựng của Dispatcher (`VideoFactoryRenderStep`):
   `start()` ghi `voice.request` ghim digest `script.yaml`, rồi `status()` được poll mỗi 3 giây —
   bước này tự ghi `composition.html` + `render.request` (model `motion` của Ops; thiếu key thì
   preset) và worker đang chạy dựng `video.mp4`;
3. báo cáo: trạng thái, thời gian, kích thước và thời lượng video (ffprobe trong container
   video-factory), `report.json` (kit assets, audio, số cảnh và thời lượng từng cảnh, warnings),
   40 dòng log worker, đường dẫn `/packages/<content_id>/video.mp4`;
4. chọn `keep_package` để giữ gói trên server và tải video bằng `docker cp`; mặc định xoá gói.

Một lượt dựng đầy đủ lâu hơn lượt giọng: đặt `timeout_seconds` cao (tối đa 1500). Không deploy,
không đọc `settings.env`, không chép gì ra khỏi server ngoài báo cáo.

## Giới hạn còn lại

- `mem_limit` vẫn là giá trị khởi đầu; số đo T028 (dựng RAM đỉnh 650 MB) và T037 (lượt giọng
  1359 MiB) cho thấy 4 GB đủ, chưa chốt giới hạn nhỏ hơn.
- Service chỉ chạy khi profile `video` được bật (server đặt `COMPOSE_PROFILES` trong `settings.env`,
  nên deploy build và khởi động nó). Workflow `.github/workflows/video-factory-image.yml` build image khi Dockerfile, requirements/
  constraints `*-vieneu.txt`, `*.py`, `kit/**` hoặc `scripts/scene_script.py` đổi, rồi chạy smoke
  check SDK và font Be Vietnam Pro trong image, nên lỗi wheel native/thiếu lib/checksum font lộ
  ngay ở PR thay vì lúc build tay/deploy.
- Font thương hiệu trong image chỉ có Regular/Bold (kit dùng 400/700); thêm weight hoặc italic
  phải thêm file, sha256 trong `Dockerfile` và `@font-face` trong kit. Video T028 dựng trước thay
  đổi này dùng DejaVu; cần dựng lại trên server để xác nhận Be Vietnam Pro hiển thị đúng.
- Checker là lớp phòng thủ tĩnh, không thay sandbox mạng của container.
- CI không cài ffmpeg nên test tích hợp trộn/chuẩn hoá audio (`skipUnless(shutil.which("ffmpeg"))`) chỉ
  chạy ở local/image; CI vẫn kiểm tra filter graph, lệnh loudnorm và các nhánh lỗi bằng unit test.
- Mixer vẫn giữ file có giấy phép lạ và chỉ ghi cảnh báo; Package QA (`report.json.audio.files`) là
  lớp chặn cuối, và manifest do người vận hành quản lý nên giấy phép chỉ đúng như khai báo.
- Cache Chrome/HyperFrames bake dưới `/opt/video-factory/browser-cache` là read-only; runtime có thể cần chỗ ghi lock/temp trong cache, phải xác minh ở lần chạy server T028.
