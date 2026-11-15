---
title: "Dựng video theo giọng trước: giọng → motion → dựng"
description: "Nối Ops và worker Video Factory để kịch bản đã duyệt tự thành video trên server, với thời lượng lấy từ giọng thật"
status: done
priority: P1
effort: "~3 ngày code + 1 lần chạy server"
branch: feat/voice-first-render
tags: [video-factory, ops, t010, t028]
blockedBy: ["PR #131 (worker import trên Windows)", "PR #153 (SDK VieNeu trong image)"]
blocks: [T010, T028]
created: 2026-11-14
---

# Dựng video theo giọng trước

## Thuật ngữ

- **Worker**: chương trình `services/video-factory/worker.py`, chạy trong container `video-factory` trên server,
  **không mạng, không key**. Việc của nó: tạo giọng từng câu, kiểm tra thời lượng, dựng video bằng HyperFrames, ghi
  kết quả vào thư mục gói `/packages/<id>/`. (Khác với "worker" OpenCode trong `AGENTS.md`.)
- **Ops**: service luôn chạy, có mạng và key. Trong luồng video: nhận kịch bản đã duyệt, gọi LLM vai trò `motion`
  (`services/ops/content/motion.py`) để thiết kế hiệu ứng thành `composition.html`, gửi yêu cầu dựng.
- Hai bên chỉ nói chuyện qua file trong thư mục gói dùng chung.

## Vấn đề (đã kiểm trong code, 2026-11-14)

1. `motion.py` cần thời lượng từng cảnh **đo từ WAV thật** (không fallback `duration_s`), nhưng chỉ worker có giọng
   (VieNeu chạy trong container không mạng). Không có đường nào đưa thời lượng đo được từ worker về Ops.
2. Không chỗ nào gọi `motion.py`: `VideoFactoryRenderStep.start` (`services/ops/dispatcher.py`) chỉ ghi
   `render.request` và đòi `composition.html` có sẵn (README Ops, mục Giới hạn còn lại).
3. Worker dừng với `timing_drift` khi giọng một cảnh lệch `duration_s` **trong kịch bản** quá 0,2 giây
   (`timing.Timeline.drifts`). Giọng thật hầu như không bao giờ rơi trong 0,2 giây quanh số viết tay, nên lần chạy
   VieNeu thật sẽ hỏng ở đây. Gói thử T028 chỉ qua vì thời lượng kịch bản được chép từ TTS im lặng.

## Quyết định (Vuong đề xuất, nhóm đồng ý 2026-11-14)

Ba lượt, giọng trước:

```
Kịch bản đã duyệt
  → [worker] lượt giọng: tạo WAV từng câu, lưu vào gói, ghi thời lượng đo được
  → [Ops]    lượt motion: motion.py thiết kế composition khớp thời lượng đó (lỗi/hết quota → preset, D4)
  → [worker] lượt dựng: dùng lại đúng WAV đã lưu (không tạo giọng lại), kiểm tra hình–tiếng ≤ 0,2 giây, dựng
  → video.mp4 + captions.srt + report.json → Ops đóng gói, Giám đốc duyệt gói
```

- **Quy tắc 0,2 giây áp giữa giọng và composition** (đồng bộ hình–tiếng, đúng tiêu chí T010), không áp giữa giọng
  và `duration_s` của kịch bản.
- **`duration_s` trong kịch bản là kế hoạch.** Lệch so với giọng thật được ghi vào `report.json` để người duyệt
  thấy; chỉ chặn khi tổng thời lượng giọng vượt giới hạn định dạng (`short`: 60 giây theo Channel Bible). Không sửa `script.yaml` đã duyệt (giữ
  digest đã ghim khi Giám đốc duyệt).
- Bỏ: chạy TTS trong Ops (đưa model ~2 GB vào container luôn chạy, giới hạn 512 MB, worker vẫn phải tạo lại giọng);
  ghi đè thời lượng vào kịch bản (phá digest đã duyệt).

## Phase

| # | Phase | Người | Trạng thái |
|---|---|---|---|
| [01](phase-01-protocol-and-spec.md) | Hợp đồng file lượt giọng + đổi quy tắc thời lượng trong spec | Vuong | xong (spec/README cập nhật sau #153) |
| [02](phase-02-worker-voice-pass.md) | Worker: lượt giọng, lượt dựng dùng lại WAV, kiểm tra hình–tiếng | Vuong | xong |
| [03](phase-03-ops-voice-motion-render.md) | Ops: bước dựng chạy giọng → motion (preset dự phòng) → dựng | Vuong | xong |
| [04](phase-04-server-run.md) | Chạy thật trên server với VieNeu (T028) | Hậu + Vuong | xong: T037 (#155), T028 (#80, Giám đốc duyệt) |

Thứ tự: PR #144 (adapter VieNeu) đã merge 14/11. Phase 01 sửa `docs/video-factory-spec.md` và README Video Factory,
trùng file với PR #153 (SDK trong image), nên bắt đầu phần code phase 01 trước và sửa spec/README sau khi #153
merge; phase 02 sửa `worker.py`, chờ PR #131 merge. 01 + 02 một PR; 03 PR riêng; 04 sau khi T037 xong.
Toàn bộ phase 01–03 test được bằng TTS giả và LLM giả, không cần server.

## Done means

- Một gói `script_approved` đi hết luồng tự động với TTS giả + LLM giả trong test: lượt giọng → composition →
  `render.done`, không ai chép file tay.
- Giọng thật lệch `duration_s` kịch bản vài giây vẫn dựng được; `report.json` ghi lệch từng cảnh.
- Composition lệch giọng > 0,2 giây vẫn bị chặn trước khi dựng.
- Lượt dựng không tạo giọng lại; WAV của digest kịch bản khác không bao giờ được dùng.
- LLM `motion` lỗi hoặc hết quota → composition preset, video vẫn xong, `preset_scenes` ghi đủ.
- `docs/video-factory-spec.md` và README hai service mô tả đúng luồng mới; test `services/ops`,
  `services/video-factory`, `check_repo.py`, `git diff --check` đạt.

## Ngoài phạm vi

SDK VieNeu trong image (PR #153); tải model vào volume trên server và mount vào video-factory (T037); chọn giọng (T008); đổi state machine của Dispatcher; đăng video.

## Rủi ro

- VieNeu không tất định: chạy lại cho WAV khác → đã xử lý bằng cách lượt dựng dùng lại WAV đã lưu.
- WAV lưu trong gói tăng dung lượng `/packages`; gói hết hạn đã bị xóa media theo `PACKAGE_RETENTION_DAYS`.
- Lượt giọng chiếm container trong lúc Ops chờ: worker xử lý tuần tự, một gói một lần như hiện tại.
