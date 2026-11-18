# So sánh pipeline trên gói `vn-0201` — 2026-11-18

Lượt chạy thật, chỉ so sánh nội bộ; **không dùng cho nội dung đăng**. Nhánh
`feat/video-2-5d-compare`, commit `da64774`. Lệnh:

```sh
python3 scripts/compare_video_pipelines.py vn-0201
```

Thời điểm chạy: bắt đầu 23:04, kết thúc 23:41 (giờ server). Log host:
`/tmp/video25d-compare.log` (chỉ một dòng kết thúc, không có lỗi). Kết quả trong
`/home/haukun/marketing-deploy/shared/compare/vn-0201/`.

## Kết quả

| Chỉ số | Video Factory | 2.5D |
|---|---|---|
| File | `video-factory.mp4` | `video-2-5d.mp4` |
| Độ phân giải | 1080×1920 | 1080×1920 |
| fps | 30 | 30 |
| Độ dài | 37,467 s | 37,44 s |
| Dung lượng | 2.662.032 byte (2,7 MB) | 12.414.541 byte (12,4 MB) |
| Thời gian dựng | không có số đo trong gói | 2.199,31 s (~36,7 phút) |
| Engine | `hyperframes` | `CYCLES_CUDA` |

- `side-by-side.mp4`: 1080×960, 30 fps, 37,467 s, 4.275.798 byte; mỗi bên 540×960,
  nhãn "Video Factory" / "2.5D", audio của Video Factory.
- Audio của 2.5D: 37,440 s, lấy từ `video.mp4` của gói; lệch hình–tiếng 0,0067 s
  (ngưỡng cho phép 0,2 s). Lệch với Video Factory 0,027 s.
- `compare.json` và `report.json` đều có `"internal_comparison_only": true`;
  `package_unchanged: true` (hash gói trước/sau giống nhau).
- 25 shot, 562 frame PNG (render on twos), 1080×1920 30 fps ở đầu ra.

Thời gian từng bước trong container (`report.json`):

| Bước | Giây |
|---|---|
| `words` (faster-whisper + khớp chữ) | 83,74 |
| `assets` (nhân vật, vật liệu) | 0,107 |
| `render` (Blender Cycles CUDA 720×1280) | 2.096,076 |
| `compose` (upscale 1080×1920, thẻ chữ, 15 fps) | 7,065 |
| `final` (30 fps, ASS, mux audio) | 10,798 |

Tài nguyên đo trong lúc chạy: GPU1 nền 18.292 MiB, đỉnh tổng 20.119 MiB (GPU dùng
chung với `image-factory-gpu1`, nên đây không phải số đo riêng của tiến trình);
RAM container đỉnh 2.035.814.498 byte (~1,9 GiB). Blender báo đỉnh riêng 728,01 MiB
trong spike phase 01.

## Nhận xét

- Pipeline chạy trọn một gói thật, không lỗi, không đổi gói gốc; đủ 5 file như phase 03
  yêu cầu.
- Phần lớn thời gian là render Blender (2.096/2.199 s); các bước ffmpeg/Whisper không
  đáng kể. Đây là chi phí chính nếu so sánh với Video Factory.
- Gói `vn-0201` không có `report.json`/`timing.json` của Video Factory nên cột thời
  gian dựng bên đó ghi "không có", đúng thiết kế.
- Chất lượng hình do Giám đốc xem trực tiếp trong `side-by-side.mp4`; báo cáo này không
  chấm điểm tự động.

## Giới hạn

Chỉ so sánh nội bộ vì bộ script gốc không kèm giấy phép; không đăng video, không nối
vào Ops/`render.request`, không gửi thông báo. Không có key hay dữ liệu vận hành trong
báo cáo này.
