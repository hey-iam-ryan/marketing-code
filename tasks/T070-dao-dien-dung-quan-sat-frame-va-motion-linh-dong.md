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
kế hoạch cảnh JSON (T052) ─> code thêm beat mặc định theo timeline câu ─> dựng nháp độ phân giải thấp
  ─> cắt frame theo mốc câu (dùng lại bộ cắt của T063) ─> Đạo diễn trả JSON chỉnh beat
  ─> code validate + áp (tối đa 1 vòng) ─> static_check ─> dựng bản cuối như hiện nay
```

## Tiêu chí nghiệm thu
- [x] **Beat theo câu (code, không LLM):** kế hoạch cảnh có thêm trường tùy chọn `beats`, mỗi beat gắn
      một slot với một câu của cảnh; mốc `animation-delay` tính từ timeline câu trong `voice.json`,
      tương đối với đầu cảnh. Không có `beats` thì dựng y như hiện nay (giữ tương thích T052)
- [x] **Bộ từ vựng motion có allowlist:** thêm vào `kit/animations.css` các class hiệu ứng mới (vd pan
      ảnh, zoom vào vùng, reveal từng dòng, nhấn chữ theo câu, chuyển cảnh wipe/slide), khai báo trong
      `scene_templates.catalog()`. Model chỉ chọn tên hiệu ứng; mọi giá trị thời gian/kích thước do
      code sinh. HTML dựng ra luôn đạt `static_check` (không inline script, không URL ngoài)
- [ ] **Dựng nháp + cắt frame:** Video Factory có chế độ nháp (vd 540x960, fps thấp) dùng chung
      composition; frame cắt theo **mốc bắt đầu/giữa mỗi câu**, ghép contact sheet theo thứ tự thời
      gian, có trần số frame và số ảnh gửi model. Frame chỉ nằm trong thư mục tạm của job
- [ ] **Đạo diễn trả JSON schema cố định** mỗi cảnh: `scene_id`, `sequence_ok` (bool),
      `issues` (nhãn cố định: `hien_som`, `lo_cau_sau`, `canh_dung_yen`, `chuyen_canh_gay`,
      `chu_de_hinh`, `khac`), `beats` đề xuất (slot → câu → hiệu ứng trong danh mục). JSON hỏng hỏi
      lại 1 lần; vẫn hỏng hoặc đề xuất sai danh mục thì giữ beat mặc định của code cho cảnh đó
- [ ] **Áp đề xuất có kiểm soát:** tối đa 1 vòng chỉnh rồi dựng bản cuối; không vòng lặp vô hạn.
      Ghi vào `render.request`/`report.json` số cảnh được chỉnh, nhãn lỗi và model/prompt_version
- [ ] **Ngân sách và công tắc:** `RENDER_DIRECTOR_ENABLED` mặc định tắt, đi qua `deploy.yml`/
      `ops.env.example`/`check-deploy-config.sh`; ngân sách thời gian/số lần gọi mỗi video là hạn cứng;
      lỗi mạng/hết quota/hết giờ thì bỏ qua Đạo diễn, ghi `director_skipped` và dựng như cũ
- [ ] **Lưu nhận xét:** kết quả quan sát ghi vào cùng DB review của T063 (bảng mới hoặc cột
      `source=director`, có migration), để `prompt_notes_for` đưa lỗi trình tự lặp lại vào prompt motion
- [ ] **Test với LLM giả:** tính mốc beat từ timeline câu, validate/áp JSON, giữ mặc định khi JSON hỏng,
      bỏ qua khi lỗi/hết ngân sách, HTML có beat đạt `static_check`. Unittest `services/ops`,
      `services/video-factory`, `scripts` đều đạt
- [ ] Chạy thật trên server cho một video, Giám đốc so sánh với bản không có Đạo diễn và thấy hình
      khớp lời hơn, chuyển động đa dạng hơn

## Ghi chú
Slice 1 (17/11/2026, nhánh `feat/364-render-director-beats`): beat theo câu + bộ từ vựng
`fx-*` đã xong; test tiêu biểu `BeatValidateTest`, `BeatRenderTest`,
`BeatCatalogTest` (video-factory), `BeatMotionTest`,
`test_plan_prompt_explains_the_optional_beats` (ops), `VoiceSentenceDurationsTest`,
`ComposeBeatTimingTest` (dispatcher). Slice 2–3 (dựng nháp, Đạo diễn, lưu nhận xét)
chưa làm.

Đã bỏ chờ T052/T063 (17/11/2026): code bộ dựng cảnh JSON (T052) và bộ cắt frame + DB review (T063)
đã vào `main`; hai task chỉ còn bài chạy thật trên server, không chặn slice 1. Slice 2 cần T063 chạy
thật để dùng lại bộ cắt frame. Việc dựng nháp tăng thời
gian dựng mỗi video; đo trên server và ghi vào PR. Chạm `services/` nên PR sẽ kích hoạt Deploy; thay đổi
không chạm luồng duyệt/đăng, nhưng sửa `static_check`/kit nên cần review OpenCode + tự review.
Model cố định `deepseek-v4.1-flash`; nếu vision không đủ cho contact sheet thì dừng và chờ Giám đốc
chọn model, không tự đổi. Nên chia slice: (1) beat theo câu + từ vựng motion, (2) dựng nháp + Đạo diễn,
(3) lưu nhận xét + chạy thật.
