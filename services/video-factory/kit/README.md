# Kit thiết kế của Video Factory

Bộ đồ nghề cho LLM vai trò `motion` viết composition HTML 1080x1920, và cho preset
dự phòng. Runtime không dùng CDN. Khi cần Lottie, chỉ được nạp đúng runner đã đóng gói
trong image; runner và tài nguyên đều được copy trước khi container chạy offline.

| File | Dùng để |
|---|---|
| `base.html` | Khung HTML gốc; `<main>` gốc giữ `data-composition-id`/`data-start="0"`/`data-no-timeline`/`data-width`/`data-height`/`data-duration`, cảnh là `<section class="scene clip" data-scene-id=... data-start=... data-duration=...>` |
| `styles.css` | Biến màu/font thương hiệu, layout thẻ chữ, khung ảnh/clip, bản đồ, timeline, sticker, so sánh và số lớn |
| `animations.css` | Helper thuần CSS: `anim-fade-up`, `anim-zoom`, `anim-pop`, `anim-wipe`, `.word-reveal`, `.emphasis-marker`, `.emphasis-underline`, `.scene-progress`, `.cta-lockup` |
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
