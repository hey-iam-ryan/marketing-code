---
id: T028
title: "Video thử trên server: HyperFrames + VieNeu + LLM thiết kế hiệu ứng"
stream: S2
issue: 80
status: ready
wait: []
---
## Mục tiêu và đầu ra
Làm 1 video 50–60 giây cho một câu chuyện thật: VieNeu-TTS theo câu, LLM vai trò `motion` (model free) viết composition HTML từ bộ đồ nghề tối thiểu, HyperFrames dựng trong container `network_mode: none` trên server, trong lúc Hermes + Ops đang chạy. Đo và ghi kết quả vào Issue.

## Tiêu chí nghiệm thu
- [ ] Ghi CPU/RAM/kiến trúc/đĩa trống của server, RAM đỉnh, thời gian TTS và dựng, số request/token, số lần sửa
- [ ] Dựng ≤ 15 phút, ≤ 2 lần sửa, ≤ 6 request LLM; Hermes vẫn trả lời Telegram khi dựng
- [ ] Xác nhận giấy phép bản VieNeu (0.5B Apache 2.0) và thư viện animation
- [ ] Giám đốc đánh giá đạt/không đạt so với video mẫu
- [ ] Không commit media; không bí mật trong code

## Ghi chú
Sẵn sàng từ 2026-11-12: service `video-factory` đã có trong `infra/docker-compose.yml` (profile `video`, #115),
subprocess HyperFrames nhận đủ biến `HYPERFRAMES_*` (#117), Ops và Video Factory ghi chung kho gói qua nhóm
`content` GID 10010 (#119). Cần xác minh trên server: cache trình duyệt chỉ đọc, quyền của volume
`content-data` sau khi Ops khởi động lại.

Người làm: Hậu (server) + Vuong (video). Không đạt thì Giám đốc chọn: nâng server / dựng trên cloud / nạp tiền cho vai trò `motion` / preset là chính.

Nguồn: `plans/261110-2204-end-to-end-content-video-pipeline/phase-00-gates.md` (G1, G2), `plans/reports/research-261110-2221-server-video-pipeline-options.md`.
