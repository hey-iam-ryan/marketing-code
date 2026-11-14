---
id: T028
title: "Video thử trên server: HyperFrames + VieNeu + LLM thiết kế hiệu ứng"
stream: S2
issue: 80
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
Làm 1 video 50–60 giây cho một câu chuyện thật: VieNeu-TTS theo câu, LLM vai trò `motion` (model free) viết composition HTML từ bộ đồ nghề tối thiểu, HyperFrames dựng trong container `network_mode: none` trên server, trong lúc Hermes + Ops đang chạy. Đo và ghi kết quả vào Issue.

## Tiêu chí nghiệm thu
- [ ] Ghi CPU/RAM/kiến trúc/đĩa trống của server, RAM đỉnh, thời gian TTS và dựng, số request/token, số lần sửa
- [ ] Dựng ≤ 15 phút, ≤ 2 lần sửa, ≤ 6 request LLM; Hermes vẫn trả lời Telegram khi dựng
- [x] Xác nhận giấy phép bản VieNeu (0.5B Apache 2.0) và thư viện animation
- [ ] Giám đốc đánh giá đạt/không đạt so với video mẫu
- [ ] Không commit media; không bí mật trong code

## Kết quả đo lần 1 (2026-11-14, preset, chưa có LLM `motion`)
Gói thử `t028-0001` (10 cảnh, chuyện Einstein, nội dung thử không đăng), image `marketing-video-factory`
đang deploy (main 7d86565, HyperFrames 0.9.26), cùng giới hạn như compose: `--network none`, rootfs chỉ đọc,
1,5 CPU, RAM 4 GB. Hermes, Ops, Ops MCP chạy song song. Composition dựng bằng preset vì server **chưa đặt
`MODEL_MOTION`** (vai trò `motion` chỉ nhận model OpenRouter `:free`), nên phần LLM chưa đo.

| Hạng mục | Kết quả |
|---|---|
| Server | x86_64, 88 CPU, 409 GB RAM, đĩa `/` còn 146 GB (dùng 84%) trước và sau khi chạy |
| Giọng (VieNeu-TTS v3 Turbo, ONNX/CPU) | 10 cảnh, 53,84 s âm thanh trong 93 s (gồm nạp model); CPU TB 147%, RAM đỉnh 1,5 GB |
| Dựng (HyperFrames + Chrome headless) | 315 s cho video 53,87 s; CPU TB 115%, RAM đỉnh 612 MB |
| Tổng giọng + dựng | khoảng 6,8 phút (giới hạn 15 phút) |
| Đầu ra | MP4 1080x1920 h264 + aac, 3,2 MB; gói 8,2 MB |
| LLM | 0 request, 0 token, 0 lần sửa (preset) |
| Hermes khi dựng | container chạy bình thường, CPU TB 3% (đỉnh 48%), RAM 598 MB; chưa thử nhắn Telegram |

Giấy phép kiểm trong image và thư mục model trên server: model `pnnbao-ump/VieNeu-TTS-v3-Turbo` và
`OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX` đều Apache-2.0 (model card); SDK `vieneu` 3.8.4 Apache;
`onnxruntime` 1.32.0 MIT; `hyperframes` 0.9.26 Apache-2.0. Kit hiện chỉ dùng CSS, không kèm GSAP hay thư
viện animation khác. Lưu ý: bản đang dùng là v3 Turbo, không phải bản 0.5B ghi trong tiêu chí.

Còn lại: đặt `MODEL_MOTION` rồi đo lại số request/token/lần sửa; nhắn Hermes qua Telegram trong lúc dựng;
Giám đốc xem video và đánh giá. Font Be Vietnam Pro (Regular/Bold, giấy phép OFL) đã được bundle trong
image; lần đo 1 dựng bằng DejaVu nên cần dựng lại để xác nhận hiển thị đúng.

## Ghi chú
Sẵn sàng từ 2026-11-12: service `video-factory` đã có trong `infra/docker-compose.yml` (profile `video`, #115),
subprocess HyperFrames nhận đủ biến `HYPERFRAMES_*` (#117), Ops và Video Factory ghi chung kho gói qua nhóm
`content` GID 10010 (#119). Cần xác minh trên server: cache trình duyệt chỉ đọc, quyền của volume
`content-data` sau khi Ops khởi động lại.

Người làm: Hậu (server) + Vuong (video). Không đạt thì Giám đốc chọn: nâng server / dựng trên cloud / nạp tiền cho vai trò `motion` / preset là chính.

Nguồn: `plans/261110-2204-end-to-end-content-video-pipeline/phase-00-gates.md` (G1, G2), `plans/reports/research-261110-2221-server-video-pipeline-options.md`.
