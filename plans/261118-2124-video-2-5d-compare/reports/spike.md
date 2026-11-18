# Spike Blender headless trên GPU1

Ngày 2026-11-18, Blender 4.2.17 LTS, container một lần không mạng,
rootfs chỉ đọc và GPU1 được cấp riêng; độ phân giải 720 × 1280, 8 mẫu.
Image cơ sở dùng tarball chính thức đã kiểm tra SHA-256.

- EEVEE tạo ảnh trong 20,58 giây nhưng báo `EGL_BAD_MATCH`; bộ nhớ GPU1 giữ
  nguyên 18.188 MiB ở mọi mẫu 1 giây. Không có bằng chứng EEVEE dùng GPU1,
  nên không đạt yêu cầu GPU và chọn Cycles CUDA.
- Cycles CUDA chọn thiết bị CUDA, tạo ảnh trong 1,81 giây. VRAM tổng GPU1 đo
  mỗi giây từ 18.188 MiB nền lên đỉnh 20.011 MiB; đây là tổng trên GPU dùng
  chung, không phải số đo riêng cho tiến trình. Blender báo đỉnh 728,01 MiB.

Image đầy đủ cũng đã build, import faster-whisper và render Cycles qua Compose;
chưa kiểm tra video của một gói. Log tạm trên host: `/tmp/video25d-eevee.log`,
`/tmp/video25d-cycles.log` và các file `*-vram.log` tương ứng.
