# Kit thiết kế của Video Factory

Bộ đồ nghề cho LLM vai trò `motion` viết composition HTML 1080x1920, và cho preset
dự phòng. Không có CDN, không thư viện bên thứ ba, không JavaScript bắt buộc.

| File | Dùng để |
|---|---|
| `base.html` | Khung HTML gốc; `<main>` gốc giữ `data-composition-id`/`data-start="0"`/`data-no-timeline`/`data-width`/`data-height`/`data-duration`, cảnh là `<section class="scene clip" data-scene-id=... data-start=... data-duration=...>` |
| `styles.css` | Biến màu/font thương hiệu, layout thẻ chữ, khung ảnh/clip, bản đồ, timeline, sticker, so sánh và số lớn |
| `animations.css` | Helper thuần CSS: `anim-fade-up`, `anim-zoom`, `anim-pop`, `anim-wipe`, `.word-reveal`, `.emphasis-marker`, `.emphasis-underline`, `.scene-progress`, `.cta-lockup` |
| `scenes/*.html` | 9 mẫu đầy đủ: `news-image-zoom`, `clip-in-frame`, `map`, `timeline`, `sticker-pop`, `transition`, `kinetic-quote`, `big-number`, `split-compare` |
| `presets/*.html` | 3 preset cố định (thẻ chữ, ảnh zoom, clip trong khung); placeholder `{{TEN}}` do `presets.py` điền |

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
`<script>` và không thuộc tính `on*`; chỉ `<script src>` trỏ vào kit (kit hiện không có
JavaScript). Không thuộc tính lạ trên thẻ; thuộc tính lặp bị từ chối.

Không dùng `<meta charset>`: worker thêm BOM UTF-8 khi copy composition vào thư mục
dựng riêng nên tiếng Việt vẫn đúng. Animation chỉ bằng CSS keyframes. Không `fetch`,
`XMLHttpRequest`, `WebSocket`, `EventSource`, `sendBeacon`, `import()`, `@import`,
`image-set()`/`url()` ra ngoài, URL `http(s)`/`//host` hay scheme lạ. CSS escape
(`\HH..`, `\char`) được giải mã trước khi kiểm tra.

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
