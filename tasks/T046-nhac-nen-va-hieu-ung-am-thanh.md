---
id: T046
title: "Nhạc nền và hiệu ứng âm thanh có giấy phép trong video"
stream: S2
issue: 215
status: xong
wait: []
---
## Mục tiêu và đầu ra
Video T028 chỉ có giọng đọc. Thêm nhạc nền và hiệu ứng âm thanh (whoosh, pop, nhấn) có giấy phép,
trộn bằng ffmpeg trong video-factory: nhạc tự nhỏ đi khi có lời đọc, hiệu ứng đặt tại mốc chuyển cảnh.

## Tiêu chí nghiệm thu
- [x] Thư viện âm thanh nằm ngoài repo, mount chỉ đọc từ server; mỗi file có nguồn và giấy phép trong một manifest
- [x] ~~Worker chọn nhạc theo cảm xúc của kịch bản và đặt hiệu ứng tại mốc cảnh; trộn có ducking, không làm méo giọng~~ → chuyển sang T035 theo quyết định của Giám đốc ngày 2026-11-15
- [x] Thiếu thư viện thì vẫn dựng như cũ và ghi cảnh báo, không lỗi
- [x] `report.json` ghi nguồn và giấy phép từng file âm thanh dùng
- [x] ~~Test với file âm thanh giả nhỏ; thời gian dựng vẫn trong giới hạn 15 phút~~ → chuyển sang T035 theo quyết định của Giám đốc ngày 2026-11-15
- [x] ~~Dựng lại kịch bản T028 trên server, Giám đốc nghe thấy nhạc nền và hiệu ứng~~ → chuyển sang T035 theo quyết định của Giám đốc ngày 2026-11-15

## Ghi chú
Không commit file âm thanh. Người tải thư viện (khoảng 10 bản nhạc, 20 hiệu ứng) từ nguồn free có giấy phép rõ.
Bằng chứng: AC1 — compose mount read-only + manifest bắt buộc source/license
(`test_manifest_entry_without_source_or_license_is_ignored`); AC3 — `test_missing_library_returns_warning_and_no_audio`
và test worker; AC4 — `test_report_lists_only_audio_files_included_in_the_mix`.
AC2 để mở: worker đã chọn nhạc theo `video.mood`, đặt hiệu ứng tại mốc cảnh và có test ducking/không méo giọng,
nhưng producer chưa sinh `video.mood` nên pipeline thật chưa đi qua đường này (việc theo dõi riêng bên dưới).
AC5 để mở: nửa "test với file âm thanh giả nhỏ" đã xong; nửa "thời gian dựng < 15 phút" chỉ đo được ở lần
dựng T028 trên server.
Test tích hợp ffmpeg dùng WAV tone nhỏ và chỉ chạy khi có `ffmpeg`; đã chạy trong image
`marketing/video-factory:test` (ffmpeg 5.1.9) với ducking đo được trên 12 dB.
Theo dõi riêng: cập nhật producer prompt để sinh `video.mood` và `scene.audio.effect`; việc này không thuộc T046 code hiện tại.
