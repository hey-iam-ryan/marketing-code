# Audit bằng chứng T052, T063, T070 — 19/11/2026

Phạm vi: ba task `tasks/T052-*.md` (#265), `tasks/T063-*.md` (#311), `tasks/T070-*.md` (#364).
Chỉ audit tiêu chí còn để trống; không sửa `tasks/`, code hay tài liệu khác. Kết luận chỉ dựa trên
code đang có trên `main`, test chạy được, PR/CI đã hợp nhất, hoặc bản ghi chạy thật; không dựa vào
ý định hay bình luận.

Kết quả nhanh: **chỉ T052 có tiêu chí code chưa tick**. Năm tiêu chí đầu của T052 đã đạt và có thể
tick ngay. Tiêu chí cuối của T052, tiêu chí cuối của T063 và tiêu chí cuối của T070 đều là bài
chạy thật; chưa tìm thấy bản ghi nào trong repo/Issue nên để **NEEDS REAL RUN**. T063 và T070 không còn
tiêu chí code nào chưa tick.

Truy vết hợp nhất (tất cả đã là tổ tiên của `HEAD` `c420d90`):

- T052: PR #264, merge `2571c745f8`, 15/11/2026. Task chỉ được thêm số Issue #265 sau đó, các ô
  nghiệm thu không được cập nhật.
- T063: PR #319 (`068a4ae2ca`), #324 (`03533a22d0`), #335 (`6e7739154d`).
- T070: PR #367 (`2c093fac25`), #369 (`7262978dc5`), #370 (`fb759f24ce`).

## Cách kiểm chứng

Chạy bằng `python3.13.14`. `python3.13` trên máy không có PyYAML; để chạy các test cần `yaml`
(qua `worker.py`), tôi đặt `PYTHONPATH` tới bản PyYAML 6.0.3 thuần Python đã có trong user site
của python3.9, không cài gì. Nếu không có bước này, `test_motion`, `test_worker`, `test_voice_pass`
và các test import `worker` sẽ lỗi `ModuleNotFoundError: yaml`; đó là lỗi môi trường, không phải
lỗi sản phẩm.

Kết quả chạy:

- `services/ops`: 2414 test OK, 7 skipped.
- `services/video-factory`: 327 test OK, 1 skipped.
- `scripts`: 316 test, 4 fail ở `test_server_image_bench` vì macOS không có `/proc`; cùng loại lỗi
  đã ghi trong PR #369/#370 và không liên quan T052/T063/T070. CI Linux của `main` (run
  `44524137150`, commit `c420d90`) đạt toàn bộ.
- Các module đích: `content.test_motion` 96 OK; `content.test_llm` 71 OK;
  `tests.test_scene_templates` 61 OK; `tests.test_static_check` 69 OK;
  `tests.test_worker` 46 OK; `content.test_frame_review` 38 OK;
  `content.test_render_director` 51 OK; `test_video_reviews` 94 OK.
- Các test được nêu đích danh trong báo cáo chạy riêng: 18 OK (14 test Ops + 4 test Video Factory).
- Repo variables đang đặt: `MOTION_LLM_PROVIDER=opencode-go`, `MODEL_MOTION=deepseek-v4.1-flash`,
  `FRAME_REVIEW_ENABLED=1`, `FRAME_REVIEW_NOTES_ENABLED=1`,
  `MODEL_FRAME_REVIEW=deepseek-v4.1-flash`, `RENDER_DIRECTOR_ENABLED=1`,
  `RENDER_DIRECTOR_NOTES_ENABLED=1`. Các lần Deploy sau các mốc này đều thành công. Audit không
  chạy lệnh nào lên server.

## T052 — Motion JSON plan + deepseek-v4.1-flash

Sáu tiêu chí đều còn `[ ]` trong file task. Năm tiêu chí đầu đã được PR #264 hiện thực và có test;
tiêu chí 6 là bài chạy thật.

| # | Tiêu chí (rút gọn) | Kết luận | Bằng chứng |
|---|---|---|---|
| 1 | `MOTION_LLM_PROVIDER` chọn provider cho `motion`; `MODEL_MOTION=deepseek-v4.1-flash` qua OpenCode Go với JSON mode; đi qua deploy vào `ops.env` | **MET** | `services/ops/content/llm.py:40` khai báo biến; `:56-70` provider `opencode-go` dùng `OPENCODE_API_KEY`, allowlist có `deepseek-v4.1-flash`; `:711-732` chọn provider riêng cho `motion`, mặc định `openrouter`; `:747-750` lấy key/model theo provider. `services/ops/content/motion.py:70` đặt `JSON_MODE`, `:1395` và `:1445` gửi `response_format=JSON_MODE`. Deploy: `.github/workflows/deploy.yml:152-154`, `infra/secrets/ops.env.example:45-50`, `scripts/write-ops-env.sh:23-27`. Test: `content.test_llm` 71 OK — `MotionProviderTest.test_motion_provider_selects_opencode_go` (đúng URL OpenCode, key, model, JSON mode), `test_motion_provider_does_not_change_the_text_chain`, `test_opencode_motion_requires_the_opencode_key`, `test_an_empty_motion_provider_env_defaults_to_openrouter` (transport giả, không gọi mạng thật). Đường deploy kiểm bằng code; audit không đọc trực tiếp `ops.env` trên server. |
| 2 | Bộ dựng cảnh xác định từ JSON: 10 template, mỗi template 2–3 biến thể, escape mọi chữ, HTML luôn đạt `static_check` | **MET** | `services/video-factory/scene_templates.py:133-283` khai báo đúng 10 template, mỗi template 3 biến thể; `catalog()` ở `:295`; `render_scene()` ở `:1423` chỉ dựng cảnh đã validate; `_rich()` ở `:970-1008` escape bằng `html.escape(..., quote=True)`. Test: `tests.test_scene_templates` 61 OK — `CatalogTest.test_catalog_is_small_json_and_covers_the_ten_kit_scenes` (khẳng định 2–3 biến thể), `RenderMatrixTest.test_every_template_variant_renders_and_passes_the_checker`, `test_hostile_slot_text_stays_in_text`; `tests.test_static_check` 69 OK. |
| 3 | Prompt JSON gọn (catalog + slot, không dump kit); parse/validate; cảnh template dựng bằng code; cảnh `custom` kiểm tra và sửa tối đa 2 lần rồi preset | **MET** | `motion.py:696-718` dựng prompt chỉ với kịch bản, timeline, tài nguyên và `catalog`, không có file kit; `:1341-1470` parse/validate và một lượt sửa kế hoạch; `:1581` vòng sửa HTML cho cảnh `custom` dùng chung trần `MAX_REPAIRS=2` (`:69`); `:1620-1637` cảnh lỗi đi preset. Test: `content.test_motion` 96 OK — `MotionPromptTest.test_plan_prompt_carries_the_catalog_and_not_the_kit_files`, `MotionTest.test_mixed_template_and_custom_plan_records_both_kinds`, `test_custom_scene_still_failing_falls_back_to_preset`, `test_repairs_are_shared_between_plan_and_html_and_the_cap_holds`. |
| 4 | Kế hoạch không hợp lệ được sửa một lần, vẫn hỏng thì cảnh đó dùng preset; hết hạn mức không ghi file dở | **MET** | `motion.py:1420-1470` chỉ một lượt sửa kế hoạch (không lặp); `:1477-1490` xóa cảnh còn lỗi khỏi bản đã dựng để đi preset; `:1894-1932` chỉ chạm đĩa sau khi mọi lời gọi model xong, nên `QuotaExhausted` không để lại `composition.html`/`render.request`. Test: `MotionTest.test_broken_json_is_repaired_once`, `test_broken_json_twice_falls_back_to_presets`, `test_invalid_entry_is_repaired_by_the_plan_repair`, `test_missing_entry_is_repaired_by_the_plan_repair`, `test_invalid_entry_still_bad_falls_back_to_preset`, `test_quota_on_the_plan_repair_leaves_no_files`, `test_quota_on_first_request_leaves_no_files`; validate slot ở `tests.test_scene_templates.ValidatePlanTest.test_slot_type_and_limit_errors`; cả `content.test_motion` 96 OK. |
| 5 | `render.request`/`report.json` ghi số cảnh template/custom/preset; test với LLM giả; unittest ba bộ đều đạt | **MET** | `motion.py:1829-1834` ghi `template_scenes`/`custom_scenes`, `:1921` ghi `preset_scenes`; `services/video-factory/worker.py:840-852` chép khối `motion` vào `report.json`, `:871` chép `preset_scenes`. Test: `MotionTest.test_all_template_plan_writes_the_composition_and_request` (assert cả ba danh sách), `tests.test_worker.HappyPathTest.test_preset_and_repair_counts_are_reported` (46 OK). Bộ đầy đủ: ops 2414 OK, video-factory 327 OK; `scripts` chỉ 4 lỗi macOS nêu trên; CI Linux của `main` đạt. |
| 6 | Render thử trên server bằng deepseek-v4.1-flash, Giám đốc xem video thấy cảnh đa dạng hơn bản trước | **NEEDS REAL RUN** | Không tìm thấy bản ghi chạy thật trong repo/Issue #265; task vẫn `dang-lam`. Code và biến cấu hình đã sẵn sàng như các dòng 1–5. |

Bước chạy thật tối thiểu cho tiêu chí 6:

1. Chạy Server check `render` với gói được giữ:
   `gh workflow run server-check.yml -f check=render -f keep_package=true -f issue=265`
   (hoặc chọn Server check → `render`, bật `keep_package`).
2. Đọc `report.json` của gói `check-<N>` (báo cáo workflow in ra, hoặc
   `docker compose --profile video exec -T ops cat /packages/check-<N>/report.json`). Điều kiện
   đạt: `motion.model == "deepseek-v4.1-flash"`, `motion.requests >= 1`,
   `motion.template_scenes` có ít nhất một id.
3. Tải `video.mp4` theo hướng dẫn trong báo cáo Server check (lệnh `docker cp` có sẵn) và để Giám
   đốc xem, so với video render-check gần nhất trước 15/11 (nếu không còn bản cũ, so với video gần
   nhất dùng cùng template).
4. Kết quả chứng minh: báo cáo cho thấy model OpenCode Go thật sự được gọi và có cảnh template; Giám
   đốc xác nhận cảnh đa dạng hơn bản trước. Nếu `motion.requests == 0` hoặc toàn preset thì chưa
   đạt: kiểm tra `MOTION_LLM_PROVIDER`/`OPENCODE_API_KEY` trong container (không in giá trị key).

## T063 — Review frame cuối và lưu nhận xét

Tám tiêu chí đầu đã `[x]`. Chỉ còn tiêu chí cuối chưa tick.

| # | Tiêu chí (rút gọn) | Kết luận | Bằng chứng |
|---|---|---|---|
| 9 | Chạy thật trên server cho một video, Giám đốc xem nhận xét thấy hữu ích | **NEEDS REAL RUN** | Cấu hình đã bật và đã deploy: repo variables `FRAME_REVIEW_ENABLED=1`, `FRAME_REVIEW_NOTES_ENABLED=1`, `MODEL_FRAME_REVIEW=deepseek-v4.1-flash`; đường deploy ở `.github/workflows/deploy.yml:158,162`, `infra/secrets/ops.env.example:55-68`. Code chạy review sau khi gói `packaged`: `services/ops/content/run_package.py:452-468`; lưu DB ở `services/ops/video_reviews.py:135-163`. Test: `content.test_frame_review` 38 OK, `test_video_reviews` 94 OK. Không tìm thấy bản ghi chạy thật hay xác nhận của Giám đốc trong repo/Issue #311; task vẫn `dang-lam` và ghi rõ còn bài chạy thật. |

Bước chạy thật tối thiểu cho tiêu chí 9 (không có Server check riêng cho frame review; review nằm
trong luồng đóng gói thật):

1. Xác nhận công tắc trong container Ops (chỉ đọc, không in key):
   `cd ~/marketing-deploy/current/infra && docker compose --profile video exec -T ops printenv FRAME_REVIEW_ENABLED FRAME_REVIEW_NOTES_ENABLED MODEL_FRAME_REVIEW`
   — kỳ vọng `1`, `1`, `deepseek-v4.1-flash`.
2. Để một thẻ nội dung thật đi hết bước đóng gói bình thường (Dispatcher/Telegram). Review chạy sau
   `packaged` và trước yêu cầu duyệt; câu `Kiểm hình: ...` nằm trong tin `packaged` ở topic
   `#duyệt`.
3. Giám đốc đọc câu đó trước khi duyệt và xác nhận nhận xét hữu ích.
4. Kiểm chứng dữ liệu đã lưu bằng truy vấn chỉ đọc:

   ```sh
   docker compose --profile video exec -T ops python3 - <<'PY'
   import sqlite3
   con = sqlite3.connect("file:/data/video-reviews.db?mode=ro", uri=True)
   for row in con.execute(
       "SELECT content_id, status, avg_score, frames_reviewed, frames_skipped, "
       "datetime(created_at, 'unixepoch') FROM video_reviews ORDER BY id DESC LIMIT 5"
   ):
       print(row)
   PY
   ```
5. Kết quả chứng minh: có hàng `video_reviews` với `status='ok'` và `frames_reviewed > 0` cho video
   vừa đóng gói, và Giám đốc xác nhận câu tóm tắt hữu ích. Nếu DB đã có hàng của các video thật gần
   đây thì chỉ còn thiếu bước 3; không cần chạy lại video.

## T070 — Đạo diễn dựng quan sát frame và motion linh động

Tám tiêu chí đầu đã `[x]`. Chỉ còn tiêu chí cuối chưa tick.

| # | Tiêu chí (rút gọn) | Kết luận | Bằng chứng |
|---|---|---|---|
| 9 | Chạy thật trên server cho một video, Giám đốc so sánh với bản không có Đạo diễn và thấy hình khớp lời hơn, chuyển động đa dạng hơn | **NEEDS REAL RUN** | Cấu hình đã bật và đã deploy: repo variables `RENDER_DIRECTOR_ENABLED=1`, `RENDER_DIRECTOR_NOTES_ENABLED=1`; `.github/workflows/deploy.yml:166,170`, `infra/secrets/ops.env.example:71-83`; model trống thì mặc định `deepseek-v4.1-flash` (`services/ops/content/render_director.py:89-90,326-334`). Code chạy trong bước dựng thật: `services/ops/dispatcher.py:4743-4759`, `content/render_director.py`, khối `director` được chép vào `report.json` ở `services/video-factory/worker.py:858-869`; DB dùng chung T063 (`test_video_reviews` 94 OK). Test: `content.test_render_director` 51 OK. Không tìm thấy bản ghi so sánh thật hay xác nhận của Giám đốc trong repo/Issue #364; task vẫn `dang-lam` và ghi rõ còn bài chạy thật. |

Bước chạy thật tối thiểu cho tiêu chí 9:

1. Chạy Server check `render` với Đạo diễn đang bật:
   `gh workflow run server-check.yml -f check=render -f keep_package=true -f issue=364`.
   Đọc `report.json` và `director.json` của gói `check-<N>`; điều kiện đạt: `director.scenes_reviewed > 0`
   và `director.json` có `status` `ok` hoặc `changed`. Nếu `scenes_reviewed == 0`, xem lý do trong
   `director.json` (`plan_stale`, ngân sách, quota...) — chưa phải bằng chứng đạt.
2. Tạo bản đối chứng không có Đạo diễn: đặt `RENDER_DIRECTOR_ENABLED=0`
   (`gh variable set RENDER_DIRECTOR_ENABLED --body 0`), chạy `gh workflow run deploy.yml` và chờ
   Deploy thành công; chạy lại Server check `render` với `keep_package=true` và một số run mới. Bản
   này phải không có khối `director` trong `report.json` và không có `director.json`.
3. Khôi phục `RENDER_DIRECTOR_ENABLED=1` và deploy lại.
4. Tải cả hai `video.mp4` (lệnh `docker cp` trong báo cáo Server check) và để Giám đốc so sánh.
5. Kết quả chứng minh: hai báo cáo khác nhau đúng theo công tắc (có/không khối `director`), và Giám
   đốc xác nhận bản có Đạo diễn khớp lời hơn, chuyển động đa dạng hơn. Chỉ một video có Đạo diễn mà
   không có bản đối chứng thì chưa đủ cho tiêu chí này.

## Status

Audit hoàn tất; báo cáo này là đầu ra duy nhất. Không sửa `tasks/`, code, docs hay cấu hình; không
chạy lệnh nào lên server.

## Summary

T052 có thể tick ngay tiêu chí 1–5 nhờ PR #264 và các test đã chạy; tiêu chí 6 cần một lần render
thật bằng deepseek-v4.1-flash và Giám đốc xem video. T063 và T070 không còn tiêu chí code nào chưa
tick; tiêu chí cuối của cả hai chỉ còn chờ chạy thật và xác nhận của Giám đốc, dù công tắc và model
đã bật trên server.

## Concerns

- Task T052 không được cập nhật sau PR #264, nên 5 tiêu chí đã đạt vẫn hiện `[ ]`; nên tick và ghi
  kèm PR/merge `2571c745f8`.
- Ghi chú T063 nhắc "PR #311", nhưng #311 là Issue; các PR thực tế là #319, #324, #335. Nên sửa câu
  chữ khi tick để tránh nhầm.
- PR #335 có lần check CI fail sau 3 giây (không có step), dù Deploy sau đó thành công và CI `main`
  hiện tại đạt. Không dùng lần check đó làm bằng chứng.
- PR #298 đã vào `main` (merge `25549a4`, 17/11). Ghi chú T063 còn hẹn "khi PR #298 vào main,
  gộp câu tóm tắt vào caption duyệt gói trong `approvals.py`"; việc đó giờ đã đến hạn, dù tiêu chí
  Telegram của T063 đã tick theo topic phòng ban. Nên mở việc riêng hoặc cập nhật câu chữ của T063.
- Chưa tìm thấy bản ghi chạy thật nào cho T052/T063/T070 trong repo hay Issue; các kết luận NEEDS REAL RUN
  là do thiếu bằng chứng, không phải do code thiếu.
- `scripts` có 4 lỗi `test_server_image_bench` khi chạy trên macOS (cần `/proc`); CI Linux đạt. Đây
  là giới hạn môi trường, không phải lỗi của ba task này.
- PyYAML không có trong `python3.13`; các test cần `yaml` chỉ chạy được khi trỏ `PYTHONPATH` tới bản
  PyYAML thuần Python của user site 3.9. Không cài gì và không sửa môi trường.
