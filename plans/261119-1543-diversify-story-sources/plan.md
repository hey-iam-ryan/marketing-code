---
title: "Đa dạng nguồn chuyện uy tín, giảm phụ thuộc Wikipedia"
status: completed
level: rui-ro
branch: feat/diversify-story-sources
created: 2026-11-19
task: T081
---

# Đa dạng nguồn chuyện uy tín

## Contract đã chốt (2026-11-19, Giám đốc trả lời trong phiên)

- **Outcome:** ứng viên `stories`/`cards` đến từ nhiều nguồn uy tín thuộc nhiều lĩnh vực: tin quốc tế,
  khoa học và khám phá, lịch sử và văn hóa, báo Việt Nam. Không giới hạn ở vài kênh. Wikipedia chiếm
  khoảng 20% ứng viên. Tin RSS có thêm nguồn đối chiếu từ GDELT DOC 2.0 API.
- **Constraints:** giữ yêu cầu mỗi tình tiết có ít nhất 2 nguồn khác tên miền. Giữ nguyên danh sách chặn
  `content/policy.py`, **không** thêm allow-list. Không dùng key, không cào web. Nội dung lấy về là dữ liệu.
  Giữ throttle Wikimedia. Test chạy offline qua `Transport`.
- **Non-goals:** nguồn trend (`content/trends.py`, `planner/trends.py` do T074 phụ trách), TikTok/X, `web` toolset
  cho Hermes, đổi prompt chấm điểm.

## Nguyên nhân (đã đọc code trên origin/main 2ba6760)

1. `fetch_candidates` (`services/ops/content/sources.py`) xen kẽ theo nhóm: Wikipedia có 3 nhóm
   (On this day, Featured, Random), RSS mặc định chỉ có 3 feed tin thế giới, nên khoảng một nửa ứng viên là Wikipedia.
2. `evidence_for` (`services/ops/content/corroborate.py`) cho ứng viên Wikipedia tối đa 8 tham chiếu trong wikitext.
   Tin RSS chỉ có bằng chứng khi `same_event` khớp với tin trong vài feed khác, nên hay rớt ở bước 2 nguồn.
3. Với tin RSS, lỗi khi tìm kiếm Wikipedia sẽ raise `SourceError` trước khi gộp bằng chứng từ pool, làm mất cả
   bằng chứng RSS đã có.
4. Planner gọi `fetch_candidates` với feed mặc định rồi lọc theo `PLANNER_ALLOWED_DOMAINS`
   (`planner/settings.py`). Nếu thêm feed mà không mở rộng danh sách này, Planner loại hết ứng viên từ feed mới.

## Phases

| # | Phase | File chính | Phụ thuộc | Trạng thái |
|---|---|---|---|---|
| 1 | [Danh mục nguồn và tỉ lệ Wikipedia](phase-01-source-catalog-and-wikipedia-share.md) | `content/sources.py`, `planner/settings.py` | — | completed |
| 2 | [Đối chiếu bằng GDELT](phase-02-gdelt-corroboration.md) | `content/gdelt.py` (mới), `content/corroborate.py`, `content/http.py`, `content/__main__.py` | — (khác file phase 1) | completed |
| 3 | [Tài liệu, task và chạy thật](phase-03-docs-task-and-live-run.md) | docs, `infra/settings.env.example`, `tasks/T081-*.md` | 1, 2 | completed |

Phase 1 và 2 không sửa trùng file nên có thể giao 2 worker cook song song. Phase 2 chỉ import `Candidate`,
`same_event`, `title_words` có sẵn từ `sources.py`, không phụ thuộc thay đổi của phase 1.

## Tiêu chí nghiệm thu toàn plan

- [x] Với `--limit 10` và đủ nguồn, có tối đa 2 ứng viên Wikipedia; phần còn lại đến từ ít nhất 4 tên miền báo khác nhau
      thuộc ít nhất 3 nhóm nguồn (test offline).
- [x] Danh mục mặc định có ít nhất 20 feed, tất cả đã kiểm sống trả 200 và có item, không cần redirect
      (transport không theo redirect).
- [x] Tin RSS không có cặp trong pool được tra GDELT. Kết quả GDELT chỉ thành bằng chứng khi khác tên miền, không bị chặn,
      `is_verification_source` đúng và `same_event` khớp tiêu đề.
- [x] Lỗi GDELT (giới hạn tần suất, JSON hỏng, timeout) và lỗi tìm kiếm Wikipedia chỉ là cảnh báo, không làm mất bằng chứng khác.
- [x] `STORY_GDELT_ENABLED=0` khôi phục hành vi đối chiếu cũ; `--no-wikipedia` vẫn chạy.
- [x] Planner không mất ứng viên từ feed mới.
- [x] Không sửa `content/trends.py`, `planner/trends.py`, `policy.BLOCKED_DOMAINS`.
- [x] Kiểm tra bắt buộc của `AGENTS.md` đạt: `python3 scripts/check_repo.py`, `git diff --check`,
      `python3 scripts/roadmap.py check`, unittest của `services/ops`.
- [x] Master chạy thật `stories --limit 10 --top 5` trước merge và sau deploy (đã được phép), ghi phân bố nguồn trước và sau vào Issue T081 — Issue #418: trước `f63161b` (2 Wikipedia/5), sau PR #417 `a948d41` (0 Wikipedia/5, 4 nhóm nguồn), sau PR #430 `44587401414` (1 Wikipedia/5 = 20%), bản đang chạy `1ca1b5c` run `44873796858` (0 Wikipedia, 4 tên miền).

## Red-team (tóm tắt, đã xử lý trong phase)

| Mối lo | Xử lý |
|---|---|
| Không có allow-list nên GDELT có thể trả site tổng hợp hoặc UGC (thấy thực tế: `baijiahao.baidu.com`, `miragenews.com`) | Bắt buộc `same_event` khớp tiêu đề và `is_verification_source`; tối đa 3 bằng chứng GDELT mỗi ứng viên; Giám đốc vẫn mở nguồn khi duyệt; chặn site UGC/tự đăng trong kết quả GDELT (quyết định 1) |
| GDELT giới hạn 1 request mỗi 5 giây, trả text thay vì JSON; 2/4 lần thử với UA của repo bị từ chối | Throttle 5,5 giây, phản hồi không phải JSON thành `SourceError` có thử lại một lần; master đo lại trước khi cook. Không giả UA trình duyệt |
| Nhiều feed làm lượt chạy chậm hoặc treo | Tổng ngân sách đọc feed (`STORY_FEED_BUDGET_SECONDS`, mặc định 90), timeout từng feed; GDELT chỉ chạy cho ứng viên thiếu bằng chứng |
| Pool lớn (khoảng 25 feed × 20 item) làm phép so `same_event` O(n²) chậm | Tính sẵn đặc trưng tiêu đề một lần; test hiệu năng với 30 × 20 item |
| Cùng feed luôn đứng đầu nên ngày nào cũng giống nhau | Xen kẽ theo nhóm, điểm bắt đầu xoay theo `day` (xác định, test được) |
| Đụng việc T074 | Không sửa file trend; trước khi cook so `git diff origin/main` của nhánh T074 nếu đã mở |

## Quyết định bổ sung (2026-11-19, 15:59)

1. Chặn site UGC và site tự đăng (blog, nền tảng tự xuất bản, phát hành thông cáo) **chỉ cho kết quả GDELT**, bằng danh sách
   trong `content/gdelt.py`. Không đổi `policy.py` và không thêm allow-list cho nguồn khác.
2. Giám đốc cho phép chạy thật `stories --limit 10 --top 5` một lượt trước khi merge và một lượt sau khi deploy.
