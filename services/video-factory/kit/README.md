# Kit thiết kế của Video Factory

Bộ đồ nghề cho LLM vai trò `motion` viết composition HTML 1080x1920, và cho preset
dự phòng. Không có CDN, không tải gì lúc runtime. JavaScript duy nhất được phép là
Lottie player đóng sẵn trong image (`kit/vendor/lottie.min.js`); ngoài nó, mọi script
đều bị `static_check` chặn.

| File | Dùng để |
|---|---|
| `base.html` | Khung HTML gốc; `<main>` gốc giữ `data-composition-id`/`data-start="0"`/`data-no-timeline`/`data-width`/`data-height`/`data-duration`, cảnh là `<section class="scene clip" data-scene-id=... data-start=... data-duration=...>` |
| `styles.css` | Biến màu/font thương hiệu, layout thẻ chữ, khung ảnh/clip, bản đồ, timeline, sticker, so sánh và số lớn |
| `animations.css` | Helper thuần CSS: `anim-fade-up`, `anim-zoom`, `anim-pop`, `anim-wipe`, `.word-reveal`, `.emphasis-marker`, `.emphasis-underline`, `.scene-progress`, `.cta-lockup` |
| `scenes/*.html` | 10 mẫu đầy đủ: `news-image-zoom`, `clip-in-frame`, `map`, `timeline`, `sticker-pop`, `transition`, `kinetic-quote`, `big-number`, `split-compare`, `character-reaction` |
| `presets/*.html` | 3 preset cố định (thẻ chữ, ảnh zoom, clip trong khung); placeholder `{{TEN}}` do `presets.py` điền |
| `media-manifest.json` | Nguồn, giấy phép, URL và sha256 của từng nhân vật/biểu cảm/Lottie; worker dùng để ghi `report.json` |
| `animations/*.json` | 3 hoạt hình Lottie tự soạn (vòng sáng, lấp lánh, chấm gõ), text nhỏ commit trong repo |
| `illustrations/`, `vendor/` | **Không commit**: image tải SVG nhân vật/biểu cảm, file giấy phép và Lottie player lúc build |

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
  `data:` URI và neo `#`. Nhân vật dùng `kit/illustrations/...`, Lottie dùng
  `kit/animations/*.json`.
- Đường dẫn được percent-decode lặp, từ chối ký tự điều khiển/khoảng trắng, chuẩn hóa
  `posixpath.normpath`; `%2e%2e`, `../` và đường dẫn ra ngoài kit/gói bị từ chối.

## Allowlist của checker

Đây là allowlist, không phải blacklist. Không `<meta>`, `<form>`/`formaction`, `<base>`,
SVG, `<iframe>`/`<object>`/`<embed>`/`<frame>`, `<canvas>`, `<template>`. Không inline
`<script>` và không thuộc tính `on*`. `<script src>` chỉ được trỏ đúng
`kit/vendor/lottie.min.js` (hoặc `/opt/video-factory/kit/vendor/lottie.min.js`); mọi file
script khác trong kit, URL ngoài và inline script đều bị chặn. Không thuộc tính lạ trên
thẻ; thuộc tính lặp bị từ chối.

Không dùng `<meta charset>`: worker thêm BOM UTF-8 khi copy composition vào thư mục
dựng riêng nên tiếng Việt vẫn đúng. Animation chính bằng CSS keyframes; Lottie chỉ nạp
JSON cục bộ qua `data-lottie="kit/animations/<tên>.json"` (URL ngoài, `assets/`, đường
dẫn thoát kit và file không phải `.json` bị chặn). Không `fetch`,
`XMLHttpRequest`, `WebSocket`, `EventSource`, `sendBeacon`, `import()`, `@import`,
`image-set()`/`url()` ra ngoài, URL `http(s)`/`//host` hay scheme lạ. CSS escape
(`\HH..`, `\char`) được giải mã trước khi kiểm tra.

## Nhân vật minh họa và Lottie

Mỗi cảnh có thể có **một** nhân vật làm người kể hoặc nhân vật phản ứng, **một** biểu cảm
nhỏ và **một** hoạt hình Lottie. Danh sách chính xác nằm trong `media-manifest.json`; prompt
`motion` đọc manifest và chỉ cho phép đúng các id/class/đường dẫn đó.

| Loại | Id | File | Dùng khi |
|---|---|---|---|
| Nhân vật | `narrator` | `kit/illustrations/humaaans/standing-3.svg` | Mở đầu, giải thích |
| Nhân vật | `guide` | `kit/illustrations/humaaans/standing-9.svg` | Chỉ hướng, chuyển ý |
| Nhân vật | `excited` | `kit/illustrations/humaaans/standing-15.svg` | Cao trào, tin vui |
| Nhân vật | `curious` | `kit/illustrations/humaaans/standing-22.svg` | Câu hỏi, tò mò |
| Nhân vật | `skeptic` | `kit/illustrations/humaaans/sitting-2.svg` | Nghi ngờ, phản biện |
| Nhân vật | `listener` | `kit/illustrations/humaaans/sitting-4.svg` | Lắng nghe, cảnh trầm |
| Biểu cảm | `smile`, `thinking`, `surprised`, `sad` | `kit/illustrations/openmoji/*.svg` | Cảm xúc của câu kể |
| Lottie | `pulse-ring`, `sparkle`, `typing-dots` | `kit/animations/*.json` | Nhấn khoảnh khắc |

Cách dùng (xem mẫu đầy đủ `scenes/character-reaction.html`):

```html
<img class="character character--narrator" src="kit/illustrations/humaaans/standing-3.svg" alt="...">
<img class="reaction reaction--thinking" src="kit/illustrations/openmoji/1F914.svg" alt="...">
<div class="lottie lottie--spark" data-lottie="kit/animations/sparkle.json" data-lottie-loop data-lottie-speed="1"></div>
<script src="kit/vendor/lottie.min.js"></script>
```

`styles.css` đổi màu nhân vật bằng `filter` + biến `--char-hue`/`--char-glow` trỏ về
`--brand-accent` (hổ phách `#F59E0B`) và `--brand-accent-2` (xanh `#22D3EE`) của Channel
Bible; không sửa file SVG gốc. Biểu cảm OpenMoji giữ nguyên nét đen trên nền sáng.

### Giấy phép

| Nguồn | Giấy phép | Ghi chú |
|---|---|---|
| [Humaaans](https://github.com/Calinou/humaaans) (mirror của Pablo Stanley) | CC BY 4.0 | Phải ghi công; `report.json` mang attribution, thêm vào mô tả video khi đăng |
| [OpenMoji](https://github.com/hfg-gmuend/openmoji) | CC BY-SA 4.0 | Dùng nguyên file, không đổi giấy phép; ghi công OpenMoji |
| [lottie-web](https://github.com/airbnb/lottie-web) | MIT | Player đóng sẵn, không phải nội dung sáng tạo |

Open Peeps (CC0) và unDraw không được chọn: không có repository chính thức kèm file
`LICENSE` ở commit ghim để xác minh, còn unDraw hạn chế phân phối lại file gốc. Humaaans
dùng mirror `Calinou/humaaans` có `LICENSE.md` CC BY 4.0 và ghi công Pablo Stanley.

File SVG, Lottie player và file giấy phép **không commit**; `Dockerfile` tải ở đúng
commit, ghim URL + sha256 và `sha256sum -c` làm build fail nếu lệch. `report.json` mục
`illustrations` liệt kê file thật sự dùng kèm `source`, `license`, `license_file`,
`attribution`. Không dùng hình người trông như thật về người có thật.

### Thêm nhân vật hoặc biểu cảm

1. Chọn thư viện cho phép dùng thương mại và sửa đổi; đọc `LICENSE` tại đúng commit/tag.
2. Thêm mục vào `media-manifest.json`: `id`, `kind`, `css_class`, `path`,
   `download_url`, `sha256`, `description`, `use_when`; thêm source nếu là nguồn mới.
3. Thêm dòng `curl` + sha256 vào layer tải trong `Dockerfile` và file giấy phép tương ứng.
4. Thêm class trong `styles.css` (nhân vật dùng `--char-hue`/`--char-glow`) và cập nhật
   prompt nếu cách dùng thay đổi.
5. Chạy test Video Factory và Ops; build image để smoke check xác nhận file/hash/giấy phép.

### Thêm hoạt hình Lottie

1. Soạn JSON Lottie nhỏ (text, commit trong `kit/animations/`); không cần mạng, không
   nhúng ảnh raster.
2. Thêm mục `kind: "lottie"`, `source: "marketing-code"`, `license: "project-owned"` vào
   manifest, kèm class `lottie--<id>` trong `styles.css`.
3. Dùng `<div data-lottie="kit/animations/<tên>.json" data-lottie-loop>`; đặt đúng một
   `<script src="kit/vendor/lottie.min.js"></script>` ở cuối `<main>`.
4. `static_check` chỉ cho JSON dưới `kit/animations/`; không đổi player hoặc thêm script khác.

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
