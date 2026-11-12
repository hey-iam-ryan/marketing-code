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
- Tổng `data-duration` khớp tổng thời lượng TTS (dung sai 0,2 giây).
- Đường dẫn được phép: `assets/...` (file trong `/packages/<id>/assets/`),
  `/opt/video-factory/kit/...`, `/opt/video-factory/fonts/...`, `data:` URI và neo `#`.
- Animation chỉ bằng CSS keyframes. Không `fetch`, `XMLHttpRequest`, `WebSocket`,
  `EventSource`, `sendBeacon`, `import()`, `<iframe>`, `<script src>` ngoài kit,
  `@import`, URL `http(s)` hay `//host`.

## Font

File font **không commit vào repo**. Image Video Factory cài font đủ dấu tiếng Việt tại
`/opt/video-factory/fonts/` (mặc định `BeVietnamPro-Regular.ttf` và
`BeVietnamPro-Bold.ttf`); `styles.css` trỏ tới đường dẫn đó và fallback `DejaVu Sans`
đã có trong image. Khi Giám đốc chốt Channel Bible, thay file font trong image hoặc
mount read-only tại cùng đường dẫn.
