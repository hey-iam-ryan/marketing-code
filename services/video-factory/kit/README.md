# Kit thiết kế của Video Factory

Bộ đồ nghề cho LLM vai trò `motion` viết composition HTML 1080x1920, và cho preset
dự phòng. Runtime không dùng CDN. Khi cần Lottie, chỉ được nạp đúng runner đã đóng gói
trong image; runner và tài nguyên đều được copy trước khi container chạy offline.

| File | Dùng để |
|---|---|
| `base.html` | Khung HTML gốc; `<main>` gốc giữ `data-composition-id`/`data-start="0"`/`data-no-timeline`/`data-width`/`data-height`/`data-duration`, cảnh là `<section class="scene clip" data-scene-id=... data-start=... data-duration=...>` |
| `styles.css` | Biến màu/font thương hiệu, layout thẻ chữ, khung ảnh/clip, bản đồ, timeline, sticker, so sánh và số lớn; hợp đồng vùng an toàn `.scene-safe`/`.scene-body`, cột nội dung 792px, 30 class biến thể `tpl-<template>--<variant>` và các lớp `fit-*` cho chữ tự co (T052/T084) |
| `animations.css` | Helper thuần CSS: `anim-fade-up`, `anim-zoom`, `anim-pop`, `anim-wipe`, `.word-reveal`, `.emphasis-marker`, `.emphasis-underline`, `.scene-progress`, `.cta-lockup` và 8 hiệu ứng beat `fx-*` (`fx-fade-up`, `fx-pop`, `fx-slide-left`, `fx-slide-right`, `fx-zoom-in`, `fx-pan`, `fx-line-reveal`, `fx-highlight`) |
| `scenes/*.html` | 10 mẫu đầy đủ: `news-image-zoom`, `clip-in-frame`, `map`, `timeline`, `sticker-pop`, `transition`, `kinetic-quote`, `big-number`, `split-compare`, `illustrated-narrator` |
| `presets/*.html` | 3 preset cố định (thẻ chữ, ảnh zoom, clip trong khung); placeholder `{{TEN}}` do `presets.py` điền |
| `asset-manifest.json` | Nguồn, giấy phép, phiên bản và checksum nguồn của tài nguyên nhân vật/Lottie; worker kiểm tra rồi ghi vào `report.json` |
| `build-lottie-runner.js` | Ghép JSON Lottie đã kiểm tra vào runner seekable khi build image; file build bị gỡ khỏi image |

## Quy ước composition

- Khung gốc: `<main id="composition" data-composition-id="main" data-start="0"
  data-no-timeline data-width="1080" data-height="1920" data-duration="<tổng>"
  data-total-duration="<tổng>">`.
  `data-duration` trên `<main>` là độ dài video mà HyperFrames dựng; thiếu nó video
  bị coi là 0 giây. `data-total-duration` là bản sao tương thích cho kit cũ.
  `data-start="0"` và `data-no-timeline` (thuộc tính boolean, viết trống giá trị) khai
  báo composition **không có timeline GSAP**: thiếu chúng, lint của HyperFrames 0.9.26
  báo lỗi và bước dựng chờ `window.__timelines` tới 45 giây trước khi tiếp tục (video
  11,5 giây đã mất 66 giây để dựng trên server).
- Mỗi cảnh: `<section class="scene clip" data-scene-id="s1" data-start="0"
  data-duration="4.0" style="--start: 0s; --d: 4.0s;">`. `clip` là class HyperFrames
  dùng để đặt cảnh vào timeline; `data-start` là mốc bắt đầu cộng dồn, `data-duration`
  bằng `--d`; checker chặn nếu lệch quá 0,2 giây.
- Tổng `data-duration` của các cảnh khớp `data-duration` của `<main>` và tổng thời lượng
  **WAV thật** của TTS (dung sai 0,2 giây); worker đo lại WAV và dừng với
  `timing_drift` nếu lệch.
- HyperFrames tự quy đổi animation CSS của từng cảnh về mốc `data-start` của cảnh đó,
  nên `animation-delay` trong kit là tương đối so với đầu cảnh, **không** cộng
  `--start` lần nữa.
- Đường dẫn được phép: `assets/...` (file trong `/packages/<id>/assets/`),
  `kit/...` và `fonts/...` (tương đối; worker copy kit và font thương hiệu vào thư mục
  dựng), `/opt/video-factory/kit/...` và `/opt/video-factory/fonts/...` (composition cũ),
  `data:` URI và neo `#`.
- Đường dẫn được percent-decode lặp, từ chối ký tự điều khiển/khoảng trắng, chuẩn hóa
  `posixpath.normpath`; `%2e%2e`, `../` và đường dẫn ra ngoài kit/gói bị từ chối.

## Hiệu ứng beat theo câu (T070 slice 1)

Tám class `fx-*` trong `animations.css` cho phép một phần tử hiện đúng lúc câu lời kể
được đọc. Model `motion` chỉ chọn **tên hiệu ứng** trong danh mục; code của
`scene_templates.py` ghi `style="--beat: <giây>s"` từ timeline câu đo bằng TTS, nên
không có giá trị thời gian nào do model sinh.

| Class | Dùng khi | Nhịp |
|---|---|---|
| `fx-fade-up` | câu mới trượt nhẹ lên | 0,55 giây |
| `fx-pop` | punchline/sticker bật ra | 0,6 giây |
| `fx-slide-left` | dòng chữ vào từ bên phải | 0,55 giây |
| `fx-slide-right` | dòng chữ vào từ bên trái | 0,55 giây |
| `fx-zoom-in` | ảnh/khối phóng nhẹ vào | 0,6 giây |
| `fx-pan` | ảnh pan chậm khi xuất hiện | 0,6 giây |
| `fx-line-reveal` | dòng chữ mở dần như wipe | 0,6 giây |
| `fx-highlight` | nhấn chữ bằng dải màu nền | 0,6 giây |

- Cả 8 class dùng `animation-delay: var(--beat, 0s)` và `animation-fill-mode: both`;
  keyframe 0% đặt `opacity: 0` nên phần tử **ẩn từ đầu cảnh cho tới beat** của nó.
- `--beat` là giây tính từ đầu cảnh, đúng bằng `animation-delay` mà HyperFrames đã quy
  đổi về `data-start` của cảnh — **không** cộng thêm `--start`, không đặt lại
  `animation-delay`/`--beat` bằng tay trong HTML cảnh.
- Hiệu ứng ngắn (≤ 0,6 giây) để cảnh 2–3 giây vẫn hiện xong; mọi thứ thuần CSS
  keyframes trong file này, không JavaScript, không tài nguyên ngoài.
- Khi một phần tử có beat, class `fx-*` thay thế hiệu ứng `delay-N` của kit trên chính
  phần tử đó (một animation, không chồng hai) — đây là thiết kế của beat, không phải lỗi.
- `scene_templates.py` kẹp `--beat` còn `duration_s - 0,6` giây (`BEAT_ANIMATION_S`,
  bằng hiệu ứng dài nhất ở trên) nên beat trên câu cuối ngắn vẫn chạy hết hiệu ứng.

## Bộ dựng cảnh từ kế hoạch JSON (T052 phase 1)

`scene_templates.py` (cạnh `presets.py`) dựng cảnh bằng code thay vì để model viết tay
HTML. Model chỉ trả **kế hoạch**: mỗi cảnh chọn một trong 10 template của kit, một
biến thể bố cục và chữ cho các slot; module kiểm tra kế hoạch rồi dựng `<section>`.

- **Danh mục:** `catalog()` liệt kê từng template (2–3 biến thể, slot kiểu `text`,
  `text_list`, `emphasis`, `asset`, giới hạn ký tự, bắt buộc hay không, một dòng
  "dùng khi nào"). Đây là thứ Ops đưa vào prompt, nhỏ hơn nhiều so với dump cả kit.
  30 biến thể: `big-number` (center, left, compact), `clip-in-frame` (full, framed,
  side), `illustrated-narrator` (card, tight, full) + mood, `kinetic-quote` (left,
  center, right), `map` (focus-center, focus-left, focus-right), `news-image-zoom`
  (full, split, inset), `split-compare` (split, stacked, asym), `sticker-pop`
  (tilt-left, tilt-right, flat), `timeline` (vertical, compact, boxed), `transition`
  (wipe, card, cta).
- **Markup:** mỗi cảnh là `<section class="scene clip scene-safe" data-scene-id=...
  data-start=... data-duration=... style="--start: ...; --d: ...;">`. Thân cảnh là
  `.scene-body` cộng class gốc của kit (nếu có) và đúng một modifier
  `.tpl-<template>--<variant>`; biến thể chỉ đổi CSS nên markup giống nhau. Không còn
  class `layout-*`.
- **Vùng an toàn (T084):** `.scene-safe` chừa 288px trên (15%), 480px dưới (25%),
  96px trái và 192px phải (cột nút 17,8%); hộp còn lại là 96..888 x 288..1440.
  `.scene-body` là **một** cột 792px (`--layout-column-width`) căn giữa hộp an toàn
  (tâm x=492, lệch trái 48px để né cột nút phải) và căn giữa nhóm nội dung theo chiều
  dọc. Mọi biến thể chỉ đổi căn chữ/bố cục bên trong cột.
- **Chữ tự co:** `scene_templates.py` chọn cỡ chữ trong min/max và ghi `--fit`; CSS
  dùng các lớp `.fit-title`, `.fit-quote`, `.fit-caption`, `.fit-support`, `.fit-label`,
  `.fit-value`, `.fit-event`, `.fit-sticker`, `.fit-compare`. Không đặt cỡ chữ cố
  định trong modifier biến thể. Các lớp chữ dùng chung khác: `.tpl-kicker`,
  `.tpl-caption`, `.tpl-support`, `.headline`, `.big-number-value`, `.compare-value`,
  `.timeline-event`.
- **Kiểm tra:** `python3 layout_check.py` đo 30 biến thể bằng Chrome headless; test
  `tests/test_layout_check.py` báo lỗi khi hộp ra ngoài vùng an toàn, chồng nhau hoặc
  bị cắt.
- **An toàn dữ liệu:** mọi chuỗi model gửi được HTML-escape (`quote=True`) và cắt theo
  `max_chars`; id cảnh chỉ nhận `[A-Za-z0-9_-]`; asset phải nằm trong danh sách của gói
  và đúng loại ảnh/clip; không có placeholder `{{TEN}}` nào được thay thế. Timing
  (`data-start`, `data-duration`, `--start`, `--d`) chỉ lấy từ tham số đo TTS.
- **Tài liệu:** `build_document` dùng lại `presets.build_shell`; tài liệu có cảnh
  `illustrated-narrator` (dùng `data-lottie-src`) được nạp đúng một
  `<script src="kit/lottie-runner.js">`.

## Allowlist của checker

Đây là allowlist, không phải blacklist. Không `<meta>`, `<form>`/`formaction`, `<base>`,
SVG, `<iframe>`/`<object>`/`<embed>`/`<frame>`, `<canvas>`, `<template>`. Không inline
`<script>` và không thuộc tính `on*`; đúng một `<script src="kit/lottie-runner.js">`
không có thuộc tính `type` được phép. Mọi script khác, kể cả đường dẫn khác trong kit,
và thẻ script lặp đều bị chặn. `data-lottie-src` chỉ được trỏ đúng
`kit/animations/mood-sparkle.json`. Không thuộc tính lạ trên thẻ; thuộc tính lặp bị từ chối.

Không dùng `<meta charset>`: worker thêm BOM UTF-8 khi copy composition vào thư mục
dựng riêng nên tiếng Việt vẫn đúng. Motion chủ yếu dùng CSS keyframes; Lottie chỉ dành
cho chi tiết phản ứng ngắn trong mẫu nhân vật. Không `fetch`,
`XMLHttpRequest`, `WebSocket`, `EventSource`, `sendBeacon`, `import()`, `@import`,
`image-set()`/`url()` ra ngoài, URL `http(s)`/`//host` hay scheme lạ. CSS escape
(`\HH..`, `\char`) được giải mã trước khi kiểm tra.

## Nhân vật minh họa và Lottie

`scenes/illustrated-narrator.html` là mẫu người kể chuyện tò mò, hóm hỉnh, tỉnh táo.
Hình Open Peeps là nét đen-trắng, còn sân khấu dùng đúng màu Channel Bible: xanh đen
`#0F172A`, hổ phách `#F59E0B`, trắng `#F8FAFC`. Các class `character-mood-curious`,
`character-mood-surprised`, `character-mood-humorous` và `character-mood-reassuring`
đổi dấu phản ứng; dùng như nhân vật hỗ trợ theo cảnh, không thêm tiểu sử hay nhận diện
như người thật.

Image tải SVG `peep-37.svg` từ Open Peeps lúc build theo upload revision bất biến
`5e5355ed4600809f5a8dad51` và SHA-256 ghi trong `Dockerfile`; hình được phát hành theo
CC0 1.0 Universal, cho phép sử dụng thương mại. Giấy phép đọc ngày 2026-11-15 tại
openpeeps.com (tác giả Pablo Stanley, "free for commercial and personal use") và bản
CC0 chính thức; file tải cùng ngày khớp đúng SHA-256 trong `Dockerfile`.
`licenses/OPEN_PEEPS-CC0-1.0.txt` giữ nguyên văn giấy phép. Không lưu SVG nhị phân/tài
nguyên tải về trong repo.

Trong repo **không có** `characters/peep-37.svg`, và `lottie-runner.js` trong repo không
kèm dữ liệu animation: cả hai chỉ tồn tại trong image đã build. Vì vậy dựng ngoài image
sẽ thiếu ảnh nhân vật và hiệu ứng Lottie. Worker kiểm tra tệp trong kit tồn tại và hash
nguồn khớp manifest trước khi gọi TTS; thiếu hoặc lệch là dừng với `bad_request`.

`lottie-runner.js` là runner do dự án viết, chỉ hỗ trợ Lottie JSON
`kit/animations/mood-sparkle.json`. Image build nhúng JSON đã kiểm tra vào runner; runner
đổi các keyframe tuyến tính thành CSS keyframes để HyperFrames seek được theo từng frame.
Không dùng timer, thời gian hệ thống, số ngẫu nhiên hoặc tải mạng. Cả runner lẫn JSON do
dự án tự tạo; chúng không có giấy phép bên thứ ba. Hash trong manifest là hash file nguồn
trong repo, trước khi image build nhúng animation. Composition chỉ được trỏ
`data-lottie-src` tới đúng JSON này và nạp đúng `kit/lottie-runner.js`.

## Font

File font **không commit vào repo**. Image Video Factory cài sẵn Be Vietnam Pro Regular
(400) và Bold (700) tại `/opt/video-factory/fonts/`, tải lúc build từ Google Fonts ở đúng
commit và kiểm sha256 trong `Dockerfile`; `OFL.txt` nằm cạnh font. Worker copy thư mục đó
vào `fonts/` trong thư mục dựng và `styles.css` trỏ tương đối `../fonts/...` (file CSS nằm
trong `kit/`), với `font-family: "Be Vietnam Pro", "DejaVu Sans", sans-serif`. Fallback
`DejaVu Sans` có sẵn trong image. `VIDEO_FACTORY_FONTS` trỏ tới thư mục dùng được, hoặc
thư mục mount read-only đè lên `/opt/video-factory/fonts/`, sẽ thắng font trong image;
biến rỗng hoặc trỏ sai thì worker cảnh báo một dòng và vẫn dùng font trong image (chỉ khi
cả hai đều thiếu mới fallback DejaVu). Muốn đổi font thương hiệu thì thay file/sha256
trong Dockerfile hoặc mount đè, không sửa file trong repo.
