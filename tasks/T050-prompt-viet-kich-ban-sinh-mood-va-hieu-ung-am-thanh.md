---
id: T050
title: "Prompt viết kịch bản sinh video.mood và scene.audio.effect cho nhạc nền"
stream: S2
issue: 233
status: xong
wait: []
---
## Mục tiêu và đầu ra
T046 trộn nhạc và hiệu ứng theo `video.mood` và `scenes[].audio.effect`, nhưng prompt viết
kịch bản chưa sinh hai trường này nên video luôn dùng nhạc mặc định. Cho writer chọn mood
theo cảm xúc chuyện và hiệu ứng theo cảnh, từ một tập giá trị đóng khớp manifest audio.

## Tiêu chí nghiệm thu
- [x] Tập mood và tập hiệu ứng đóng được ghi trong `docs/scene-script.md` và khớp ví dụ manifest ở README video-factory
- [x] Prompt writer yêu cầu `video.mood` từ tập đó và cho phép `scenes[].audio.effect` (hoặc `none`); cảnh không cần hiệu ứng thì bỏ trống
- [x] Mood hoặc hiệu ứng ngoài tập đóng bị gate báo lỗi kèm gợi ý sửa, writer được sửa lại qua vòng sửa lỗi schema sẵn có
- [x] Brand Guard không đổi điểm vì mood/hiệu ứng; test với LLM giả
- [x] Chạy đủ unittest `scripts`, `services/ops` và `services/video-factory`
- [x] Giám đốc xác nhận tập mood phù hợp kênh trước khi tải thư viện nhạc (T046): thêm `mysterious` ngày 2026-11-15

## Ghi chú
Tách từ T046 (không làm trong PR đó). Không đổi mixer; chỉ đổi prompt, schema và tài liệu.
Bằng chứng: AC1 — `docs/scene-script.md` mục "Nhãn âm thanh" và manifest mẫu trong
`services/video-factory/README.md`; AC2 — test prompt trong `content/test_text_pipeline.py`;
AC3 — `test_optional_video_mood_must_be_in_the_closed_vocabulary`,
`test_optional_scene_audio_effect_must_be_in_the_closed_vocabulary` và hai test vòng sửa lỗi;
AC4 — `test_audio_labels_do_not_change_the_score` (scripts) và
`test_audio_labels_do_not_change_the_brand_guard_score` (ops); AC5 — unittest ba thư mục đều OK.
AC6 để mở: cần Giám đốc xác nhận tập mood trước khi tải thư viện nhạc.
