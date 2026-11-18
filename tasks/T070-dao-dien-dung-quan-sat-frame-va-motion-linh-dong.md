---
id: T070
title: "Đạo diễn dựng deepseek-v4.1-flash: quan sát frame, đúng trình tự, motion linh động"
stream: S2
issue: 364
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
Thêm một vai trò LLM mới, **Đạo diễn dựng** (`render_director`), chạy OpenCode Go
`deepseek-v4.1-flash` (vision, đã xác nhận ở T063). Vai trò này đứng giữa bước motion (T052) và
lượt dựng cuối của Video Factory, làm hai việc:

1. **Quan sát trình tự:** xem bảng frame xem trước (contact sheet) của từng cảnh cùng câu lời kể
   tương ứng, phát hiện chỗ hình và lời lệch nhau: phần tử hiện trước khi câu được đọc, chữ/ảnh của
   câu sau lộ ra ở câu trước, cảnh đứng yên quá lâu, chuyển cảnh gãy.
2. **Làm HTML linh động hơn:** đề xuất "nhịp" (beat) cho từng cảnh: phần tử nào xuất hiện ở câu nào,
   dùng hiệu ứng nào trong bộ từ vựng cho phép (vào/ra, zoom/pan ảnh, nhấn chữ, chuyển cảnh).

Phân vai theo `AGENTS.md`: **code** sắp thứ tự và tính mốc thời gian (từ `voice.json`), dựng HTML,
cắt frame, áp đề xuất, kiểm tra tĩnh; **LLM** chỉ chấm hình và chọn trong danh mục cố định. Thứ tự
cảnh luôn khớp thứ tự kịch bản; Đạo diễn không đổi thứ tự cảnh, không viết HTML/CSS/JS tự do, không
sửa lời kể, không tự đăng và không thay bước duyệt của Giám đốc.

Luồng:

```
kế hoạch cảnh JSON (T052) ─> code thêm beat mặc định theo timeline câu ─> dựng (một lượt, không nháp)
  ─> sau render.done: cắt frame theo mốc câu (dùng lại bộ cắt của T063) ─> Đạo diễn trả JSON chỉnh beat
  ─> code validate + áp (tối đa 1 vòng) ─> static_check ─> nếu có đổi: một render.request mới
```

## Tiêu chí nghiệm thu
- [x] **Beat theo câu (code, không LLM):** kế hoạch cảnh có thêm trường tùy chọn `beats`, mỗi beat gắn
      một slot với một câu của cảnh; mốc `animation-delay` tính từ timeline câu trong `voice.json`,
      tương đối với đầu cảnh. Không có `beats` thì dựng y như hiện nay (giữ tương thích T052)
- [x] **Bộ từ vựng motion có allowlist:** thêm vào `kit/animations.css` các class hiệu ứng mới (vd pan
      ảnh, zoom vào vùng, reveal từng dòng, nhấn chữ theo câu, chuyển cảnh wipe/slide), khai báo trong
      `scene_templates.catalog()`. Model chỉ chọn tên hiệu ứng; mọi giá trị thời gian/kích thước do
      code sinh. HTML dựng ra luôn đạt `static_check` (không inline script, không URL ngoài)
- [x] **Quan sát frame của bản dựng thật + cắt frame:** không thêm lượt dựng nháp vào Video Factory
      (quyết định 17/11/2026: Đạo diễn xem frame của **bản dựng bình thường**, chỉ khi đổi beat mới
      ghi **một** `render.request` mới hơn `render.done`; không có chi phí dựng thêm khi Đạo diễn vừa
      ý). Code cắt frame theo **mốc bắt đầu/giữa mỗi câu** (`start_câu + min(0,7; độ_dài_câu/2)`, sau
      hiệu ứng beat 0,6 giây), ghép contact sheet theo thứ tự thời gian, có trần số frame (6 ô) và số
      ảnh gửi model (1 ảnh/cảnh, tối đa 8 cảnh). Frame chỉ nằm trong thư mục tạm của job
- [x] **Đạo diễn trả JSON schema cố định** mỗi cảnh: `scene_id`, `sequence_ok` (bool),
      `issues` (nhãn cố định: `hien_som`, `lo_cau_sau`, `canh_dung_yen`, `chuyen_canh_gay`,
      `chu_de_hinh`, `khac`), `beats` đề xuất (slot → câu → hiệu ứng trong danh mục). JSON hỏng hỏi
      lại 1 lần; vẫn hỏng hoặc đề xuất sai danh mục thì giữ beat mặc định của code cho cảnh đó
- [x] **Áp đề xuất có kiểm soát:** tối đa 1 vòng chỉnh rồi dựng bản cuối; không vòng lặp vô hạn.
      Ghi vào `render.request`/`report.json` số cảnh được chỉnh, nhãn lỗi và model/prompt_version
- [x] **Ngân sách và công tắc:** `RENDER_DIRECTOR_ENABLED` mặc định tắt, đi qua `deploy.yml`/
      `ops.env.example`/`check-deploy-config.sh`; ngân sách thời gian/số lần gọi mỗi video là hạn cứng;
      lỗi mạng/hết quota/hết giờ thì bỏ qua Đạo diễn, ghi `director.json` `status: "skipped"` + `reason`
      và dựng như cũ
- [x] **Lưu nhận xét:** kết quả quan sát ghi vào cùng DB review của T063 (bảng mới hoặc cột
      `source=director`, có migration), để `prompt_notes_for` đưa lỗi trình tự lặp lại vào prompt motion
- [x] **Test với LLM giả:** tính mốc beat từ timeline câu, validate/áp JSON, giữ mặc định khi JSON hỏng,
      bỏ qua khi lỗi/hết ngân sách, HTML có beat đạt `static_check`. Unittest `services/ops`,
      `services/video-factory`, `scripts` đều đạt
- [ ] Chạy thật trên server cho một video, Giám đốc so sánh với bản không có Đạo diễn và thấy hình
      khớp lời hơn, chuyển động đa dạng hơn

## Ghi chú
Slice 1 (17/11/2026, nhánh `feat/364-render-director-beats`): beat theo câu + bộ từ vựng
`fx-*` đã xong; test tiêu biểu `BeatValidateTest`, `BeatRenderTest`,
`BeatCatalogTest` (video-factory), `BeatMotionTest`,
`test_plan_prompt_explains_the_optional_beats` (ops), `VoiceSentenceDurationsTest`,
`ComposeBeatTimingTest` (dispatcher).

Slice 2 (17/11/2026, nhánh `feat/364-render-director-review`): Đạo diễn dựng chạy sau
`render.done`, xem contact sheet của chính bản dựng, đổi beat tối đa một vòng. Quyết định
thay cho "dựng nháp độ phân giải thấp": **không** thêm lượt dựng nháp; chỉ khi Đạo diễn đổi
beat thì Ops ghi một `render.request` mới hơn `render.done` (protocol sẵn có dựng lại yêu
cầu mới), nên không thêm pass dựng, không thêm state dispatcher và không tốn thêm lượt dựng
khi Đạo diễn vừa ý. Test tiêu biểu: `content/test_render_director.py` (`SwitchTest`,
`ClientTest`, `FrameTimesTest`, `PromptTest`, `ParseTest`, `ApplyTest`, `FailureTest`,
`LimitTest`, `RecordTest`), `test_dispatcher.py` lớp `RenderDirectorStepTest`,
`content/test_motion.py` lớp `ScenePlanFileTest`, `content/test_package_paths.py`,
`services/video-factory/tests/test_worker.py` (khối `director` trong `report.json`).
Còn lại của slice 3: lưu quan sát vào DB review của T063, prompt notes, và chạy thật trên
server.

Slice 3 (18/11/2026, nhánh `feat/364-render-director-notes`): quan sát của Đạo diễn được
lưu vào **cùng DB review của T063** ở schema **v4**, hai bảng **riêng**
`video_director_reviews` (một hàng mỗi vòng: model, prompt_version, trạng thái
`ok`/`changed`/`skipped`/`reverted`, lý do, số request/cảnh) và `video_director_scenes`
(mỗi cảnh đã xem: `sequence_ok`, nhãn lỗi đóng, cảnh có đổi beat không) — bảng riêng vì
Đạo diễn không có điểm 1–5, nên hàng của nó không lọt vào thống kê frame hay
`latest_review_summary`. Dispatcher ghi một hàng sau khi gói đã ghi xong (ok/changed/
skipped) và một hàng `reverted` khi trả bản dựng trước về; lỗi DB chỉ một dòng WARNING,
không đổi `RenderStatus`, không thử lại. Lượt motion đọc ghi chú qua
`video_reviews.director_notes_for` — **anh em** của `prompt_notes_for`, công tắc **riêng**
`RENDER_DIRECTOR_NOTES_ENABLED` (mặc định tắt), read-only, cần schema v4, chỉ đếm cảnh
`sequence_ok = 0` của đúng kênh trong 30 ngày (≤ 5 nhãn, ≤ 400 ký tự) — rồi ghép **một**
khối `<loi-trinh-tu-lap-lai>` vào prompt; không có ghi chú thì prompt giữ nguyên từng byte.
Test tiêu biểu: `test_video_reviews.py` (`DirectorMigrationTest`, `DirectorSaveTest`,
`DirectorNotesTest`), `test_dispatcher.py` lớp `RenderDirectorStepTest` (các ca
`test_*_round_is_saved_*`, `test_a_reverted_round_adds_one_reverted_row_without_scenes`,
`test_a_database_failure_keeps_*`, `test_switch_off_creates_no_database_file`),
`content/test_motion.py` (`MotionPromptTest` các ca `*_director_notes_*`,
`DirectorNotesWiringTest`), và `scripts/test-write-ops-env.sh` /
`scripts/test-check-deploy-config.sh` cho công tắc mới. Còn lại: chạy thật trên server.

Rà soát sau review (17/11/2026, cùng nhánh): lượt dựng lại sau Đạo diễn **không còn làm
hỏng job**. Lô đổi beat ghi thêm ba bản sao trước Đạo diễn (`composition.pre-director.html`,
`scene_plan.pre-director.json`, `render.request.pre-director`, đều bị loại khỏi
`package_hash`); nếu `render.failed` mới hơn yêu cầu mang khối `director` thì `status` khôi
phục nguyên tử composition + kế hoạch + yêu cầu cũ (yêu cầu mới nhất mang
`director_reverted: {reason}` nên `already_reviewed` coi là đã xem, `director.json` thành
`status: "reverted"`), xoá bản sao, ghi một dòng WARNING và trả `pending` để worker dựng lại
bản cũ **một** lần; khôi phục lỗi hoặc bản đã khôi phục dựng lỗi tiếp thì `failed` như
trước, không vòng lặp. Cùng lô ghi đó xoá `render.done`/`render.failed` cũ **trước** khi ghi
và ghi yêu cầu **cuối** nên mốc cũ không thể báo `done` cho composition chưa dựng. Hạn cứng
một vòng được ghi trong tiến trình **trước** khi gọi model, nên ghi `director.json` lỗi
không làm lượt sau gọi lại ffmpeg + model. Import và `director_enabled()` nằm trong `try`
nên lỗi import/cấu hình không biến `done` thành `failed` (công tắc tắt vẫn không đọc file).
`scene_plan.json` ghim `composition_sha256` của đúng composition đã ghi; Đạo diễn bỏ qua với
lý do `plan_stale` khi lệch hoặc thiếu (kế hoạch cũ vẫn an toàn). `reset()` xoá
`director.json`, `scene_plan.json` và ba bản sao, đồng thời quên hạn một vòng trong tiến
trình. Docs sửa lại câu "composition toàn preset không có `scene_plan.json`": chỉ đúng cho
đường `run_preset`; preset **từng cảnh** vẫn có kế hoạch với `kind: preset`. Test thêm:
khôi phục sau lỗi + lỗi tiếp theo, xoá marker cũ, một vòng khi ghi `director.json` lỗi,
import lỗi, `reset()`, `plan_stale` + digest mới, và `scene_plan.json`/`director.json`/bản
sao không vào `manifest.files`/`package_hash` (`test_run_package.py`).

Đã bỏ chờ T052/T063 (17/11/2026): code bộ dựng cảnh JSON (T052) và bộ cắt frame + DB review (T063)
đã vào `main`; hai task chỉ còn bài chạy thật trên server, không chặn slice 1. Slice 2 dùng lại
`frame_review.extract_frame` của T063. Chạm `services/` nên PR sẽ kích hoạt Deploy; thay đổi
không chạm luồng duyệt/đăng, nhưng sửa `static_check`/kit nên cần review OpenCode + tự review.
Model cố định `deepseek-v4.1-flash`; nếu vision không đủ cho contact sheet thì dừng và chờ Giám đốc
chọn model, không tự đổi. Slice 3 đã lưu nhận xét và ghép ghi chú vào prompt motion; chỉ còn chạy thật trên server.
