<!-- Sinh tự động bởi `python3 scripts/roadmap.py render`. Không sửa tay: sửa streams/ và tasks/. -->
# Roadmap

Tiến độ chung: 65/87 task xong.

## S1 — Phase 1: Telegram + Hermes (#2) — xong

Tiến độ: 9/10

| ID | Việc | Trạng thái | Chờ | Issue |
|---|---|---|---|---|
| T001 | POC: Gateway Telegram của Hermes có hỗ trợ Topics trong group không | xong | T006 | #3 |
| T002 | POC: Hermes sửa được field GitHub Projects bằng fine-grained token không | xong | T006 | #4 |
| T003 | POC: Khóa skill truong-phong ở chế độ chỉ đọc với Hermes (Q15) | xong | T006 | #5 |
| T004 | POC: Video đăng qua YouTube API từ project chưa audit có bị khóa riêng tư không (Q5) | xong | — | #6 |
| T005 | POC: Claude Code / Codex chạy qua GitHub tốn gì, có hợp điều khoản gói cá nhân không (Q10) | xong | — | #7 |
| T006 | [Hậu] Dựng Hermes: Docker, model, label, khai báo key, deploy | xong | — | #12 |
| T007 | [Ryan] Chuẩn bị nội dung song song (kênh YouTube, chủ đề, thu âm giọng, CapCut) | xong | — | #13 |
| T025 | Script kiểm chứng ràng buộc an toàn của Hermes sau deploy | xong | — | #51 |
| T043 | Khôi phục skill truong-phong trên Hermes: tìm nguyên nhân mount/quét skill và giữ quy tắc trong SOUL | xong | — | #201 |
| T073 | [Ryan] Skill copywriting và marketing cho Hermes, dựng từ hook playbook | cho-duyet | T072 | #375 |

## S2 — Phase 2: AI xử lý nội dung (đăng tay) (#8) — dang-lam

Tiến độ: 24/31

| ID | Việc | Trạng thái | Chờ | Issue |
|---|---|---|---|---|
| T008 | POC giọng đọc: VieNeu vs Kokoro vs tự thu âm | xong | — | #16 |
| T009 | Viết spec Video Factory v1 | xong | — | #17 |
| T010 | Xây Video Factory v1 (HyperFrames, dựng trên server) | xong | T009, T008, T028, T029, T031, T037 | #18 |
| T011 | Định nghĩa schema kịch bản theo cảnh (YAML) và Brand Guard | xong | — | #19 |
| T012 | Ghi nhật ký thời gian sau mỗi video vào Issue | xong | — | #20 |
| T026 | Ghi quyết định hướng kênh kể chuyện và chính sách hình ảnh vào thiết kế | xong | — | #81 |
| T027 | Điền Channel Bible VN cho kênh kể chuyện | xong | T026 | #82 |
| T028 | Video thử trên server: HyperFrames + VieNeu + LLM thiết kế hiệu ứng | xong | — | #80 |
| T029 | Schema kịch bản và Brand Guard cho thể loại kể chuyện | xong | T026, T027 | #83 |
| T030 | Nguồn chuyện, kiểm chứng 2 nguồn và tài nguyên có giấy phép | xong | T029 | #85 |
| T032 | Dây chuyền chữ: brief → kịch bản → Brand Guard với LLM thật | xong | T027, T029, T031 | #86 |
| T034 | Caption từng nền tảng, QA tự động và nhãn AI | xong | T031, T010 | #88 |
| T035 | Thử 5 video unlisted và chốt chính sách hình ảnh | inbox | T030, T010, T032 | #89 |
| T037 | Tải model VieNeu v3 Turbo vào volume trên server và mount vào video-factory | xong | T008 | #155 |
| T042 | LLM motion thiết kế cảnh đa dạng: hướng dẫn thiết kế và thành phần chuyển động trong kit | xong | — | #193 |
| T044 | Nhân vật vẽ sẵn và hoạt hình Lottie trong kit video, chạy offline | xong | — | #213 |
| T045 | Hình minh họa hoạt hình do AI tạo bằng model mở trên server | xong | — | #214 |
| T046 | Nhạc nền và hiệu ứng âm thanh có giấy phép trong video | xong | — | #215 |
| T047 | Nhịp kể: hook 3 giây, twist trước giây 15, đổi cảnh 2–4 giây | xong | — | #216 |
| T048 | Nâng trần token mặc định khi chấm chuyện lên 16000 | xong | T030 | #219 |
| T050 | Prompt viết kịch bản sinh video.mood và scene.audio.effect cho nhạc nền | xong | — | #233 |
| T052 | Motion: kế hoạch cảnh JSON + HTML tự do, chạy OpenCode Go deepseek-v4.1-flash | dang-lam | — | #265 |
| T059 | [Ryan] Nguồn xu hướng toàn cầu cho chọn chuyện | xong | — | #290 |
| T062 | [Hậu] Hình AI cho mọi cảnh có thể và bật SDXL trong luồng dựng | xong | — | #294 |
| T063 | Review video cuối theo từng frame bằng deepseek-v4.1-flash, lưu nhận xét vào SQLite | dang-lam | — | #311 |
| T070 | Đạo diễn dựng deepseek-v4.1-flash: quan sát frame, đúng trình tự, motion linh động | dang-lam | — | #364 |
| T072 | [Ryan] Prompt làm video bằng tiếng Anh, lời kể tiếng Việt, hook theo playbook và công cụ revise_script | xong | — | #374 |
| T074 | [Vuong] Mở rộng nguồn trend theo số đo và đề xuất thẻ từ bình luận của kênh | inbox | T059 | #376 |
| T079 | [Vuong] Số liệu nền view và 3 dòng view trên thẻ ghim Kanban | ready | — | #381 |
| T080 | [Vuong] Pipeline video 2.5D chỉ để so sánh nội bộ với Video Factory | xong | — | #394 |
| T081 | Đa dạng nguồn chuyện uy tín, giảm phụ thuộc Wikipedia | dang-lam | — | #418 |

## S3 — Phase 3: Tích hợp nền tảng (service Ops) (#9) — dang-lam

Tiến độ: 12/21

| ID | Việc | Trạng thái | Chờ | Issue |
|---|---|---|---|---|
| T013 | Dựng service Ops: hàng đợi SQLite, khóa chống trùng, /pause | xong | — | #21 |
| T014 | Kết nối đăng YouTube qua API | xong | T013 | #22 |
| T015 | Kết nối đăng Facebook Page | bi-chan | T013 | #23 |
| T016 | Kết nối đăng Telegram Channel và X qua Web Intent | xong | T013 | #24 |
| T017 | Báo trước khi token hết hạn | xong | T013 | #25 |
| T018 | Đưa service Ops lên server 24/7 đang chạy Hermes | xong | T013 | #26 |
| T019 | Chạy dry-run 1 tuần | ready | T014, T016, T017 | #27 |
| T038 | Nối Telegram Channel vào runner Ops để đăng gói đã duyệt | xong | — | #137 |
| T039 | CI cập nhật env của Ops trên server khi deploy (merge, không ghi đè) | xong | — | #147 |
| T040 | Công cụ dựng gói thử chỉ có chữ cho dry-run Telegram (T019 giai đoạn A) | xong | — | #152 |
| T060 | [Vuong] Thống nhất tên tài khoản đích và kiểm khớp khi deploy | xong | — | #291 |
| T071 | [Ryan] Hermes song ngữ: SOUL và skill tiếng Anh (01a); giao diện Ops tiếng Anh sau 2 tuần (01b) | dang-lam | — | #373 |
| T075 | [Max] Hẹn giờ đăng YouTube bằng publishAt (bản nhỏ) | dang-lam | T072 | #377 |
| T076 | [Hậu] Nghiên cứu MCP TikTok và đăng hỗ trợ | xong | — | #378 |
| T078 | [Max] Tab Pipeline trên dashboard Hermes (Flow, Steps, UML, Timeline, Checks, Audit) | dang-lam | — | #380 |
| T082 | [Hậu] POC đẩy video vào hộp thư TikTok | dang-lam | — | #431 |
| T083 | Tab Tasks trên dashboard Hermes: task dev còn lại theo người | xong | — | — |
| T084 | Kết quả Đạo diễn dựng trên tab Pipeline của dashboard Hermes | xong | — | — |
| T085 | [Hậu] Xin Giám đốc cho phép chạy POC hộp thư TikTok | ready | — | — |
| T086 | [Hậu] Tạo app TikTok for Developers với scope video.upload | ready | — | — |
| T087 | [Hậu] Tạo tài khoản TikTok thử nhận video vào hộp thư | ready | — | — |

## S4 — Phase 4: Tự động hóa toàn bộ (hệ thống tự đăng sau khi duyệt) (#10) — dang-lam

Tiến độ: 20/25

| ID | Việc | Trạng thái | Chờ | Issue |
|---|---|---|---|---|
| T020 | Hermes lập kế hoạch tuần và phát hiện trend | xong | T019 | #28 |
| T021 | Nút ✅ Duyệt trên Telegram gọi Ops để đăng | xong | T019 | #29 |
| T022 | Báo cáo sáng (Ops) và báo cáo tuần | xong | T019 | #30 |
| T023 | Analyst và vòng tự học | cho-duyet | T022 | #31 |
| T024 | Cập nhật skill truong-phong sang Phase 4 | xong | T021, T020 | #32 |
| T031 | Hợp đồng gói nội dung manifest.json, kho lưu và hash | xong | — | #84 |
| T033 | Dispatcher và hai nút duyệt (kịch bản, gói) nối vào hàng đợi đăng | xong | T031, T021 | #87 |
| T036 | Chạy thật end-to-end 3 Shorts từ lệnh Telegram tới đã đăng | inbox | T032, T033, T034, T035 | #90 |
| T041 | MCP Ops tạo và gửi kịch bản nháp | xong | — | #172 |
| T049 | Cầu nối chuyện đã chọn sang thẻ nội dung cho Dispatcher | xong | T030, T033 | #221 |
| T051 | MCP Ops báo rõ lỗi tạo kịch bản nháp và nhận content_id | xong | — | #253 |
| T053 | Nối YouTube vào runner Ops để đăng gói video đã duyệt | xong | T014, T038 | #274 |
| T054 | [Ryan] Người kể chuyện phòng ban: sự kiện Dispatcher thành lời nhân viên | xong | — | #285 |
| T055 | [Max] Gom mọi trao đổi về một topic và Trưởng phòng nói như trưởng phòng | cho-duyet | T054, T056 | #287 |
| T056 | [Ryan] Hermes gửi lại và ghim tin duyệt | xong | — | #286 |
| T057 | [Vuong] Bot riêng cho từng nhân viên (tùy chọn) | inbox | T054 | #288 |
| T058 | [Ryan] AI tự duyệt khi Giám đốc ủy quyền bằng tin nhắn | xong | T056 | #289 |
| T061 | [Hậu] Dọn lỗi nhỏ của mục Việc dev trong báo cáo sáng | xong | — | #292 |
| T064 | [Ryan] Nâng giới hạn Shorts lên 3 phút | xong | — | #315 |
| T065 | [Ryan] Cho mọi người trong danh sách duyệt bấm nút duyệt | xong | — | #325 |
| T066 | [Ryan] Hermes nhận việc đúng năng lực và báo kẹt cho Giám đốc | xong | — | #321 |
| T067 | [Ryan] Theo dõi nhân viên AI trên trang Kanban của Hermes | dang-lam | — | #327 |
| T068 | [Ryan] Dispatcher ghi tiến độ từng bước và Hermes đọc đúng trạng thái | xong | — | #328 |
| T069 | [Ryan] Kanban của Hermes làm bảng điều khiển luồng việc | xong | — | #349 |
| T077 | [Hậu] Nghiên cứu chính sách X và dựng Publisher X | xong | — | #379 |
