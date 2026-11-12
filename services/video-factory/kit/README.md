# Kit thiết kế của Video Factory

Bộ đồ nghề cho LLM vai trò `motion` viết composition HTML 1080x1920, và cho preset
dự phòng. Không có CDN, không thư viện bên thứ ba, không JavaScript bắt buộc.

| File | Dùng để |
|---|---|
| `base.html` | Khung HTML gốc; scene là `<section class="scene" data-scene-id=... data-duration=...>` |
| `styles.css` | Biến màu/font thương hiệu, layout thẻ chữ, khung ảnh/clip, bản đồ, timeline, sticker |
| `animations.css` | Helper animation thuần CSS keyframes (`anim-fade-up`, `anim-zoom`, `anim-pop`, `anim-wipe`...) |
| `scenes/*.html` | 6 mẫu cảnh đầy đủ: ảnh tin tức zoom + chữ bay, clip trong khung, bản đồ, timeline, sticker, chuyển cảnh |
| `presets/*.html` | 3 preset cố định (thẻ chữ, ảnh zoom, clip trong khung); placeholder `{{TEN}}` do `presets.py` điền |

## Quy ước composition

- Mỗi cảnh: `<section class="scene" data-scene-id="s1" data-duration="4.0" style="--start: 0s; --d: 4.0s;">`.
  `--start` là mốc cộng dồn, `--d` bằng `data-duration`; checker chặn nếu lệch quá 0,2 giây.
- Tổng `data-duration` khớp tổng thời lượng **WAV thật** của TTS (dung sai 0,2 giây);
  worker đo lại WAV và dừng với `timing_drift` nếu lệch.
- Đường dẫn được phép: `assets/...` (file trong `/packages/<id>/assets/`),
  `kit/...` (được copy vào thư mục dựng riêng), `/opt/video-factory/kit/...`,
  `/opt/video-factory/fonts/...`, `data:` URI và neo `#`.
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

File font **không commit vào repo**. Image Video Factory cài font đủ dấu tiếng Việt tại
`/opt/video-factory/fonts/` (mặc định `BeVietnamPro-Regular.ttf` và
`BeVietnamPro-Bold.ttf`); `styles.css` trỏ tới đường dẫn đó và fallback `DejaVu Sans`
đã có trong image. Khi Giám đốc chốt Channel Bible, thay file font trong image hoặc
mount read-only tại cùng đường dẫn.
