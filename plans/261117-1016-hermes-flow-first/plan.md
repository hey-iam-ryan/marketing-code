---
title: "Ưu tiên luồng Hermes, cải thiện năng lực dựng video sau"
description: "Hoàn thiện luồng Giám đốc nhắn Hermes → thẻ → kịch bản → duyệt → dựng → duyệt gói → đăng trong một topic; dồn việc nâng chất lượng video sang sau khi luồng được nghiệm thu"
status: in-progress
priority: P1
effort: "~3–4 ngày code (OpenCode + Max), 1 lần nghiệm thu thật với Giám đốc"
branch: "fix/dispatcher-step-logs, feat/department-narrator, feat/delegated-approval, (T055), feat/hermes-intake-guardrails"
tags: [hermes, telegram, ops, dispatcher, approvals, ux]
blocks: [T019, T036]
created: 2026-11-17
---

# Ưu tiên luồng Hermes, cải thiện năng lực dựng video sau

## Quyết định của Giám đốc (2026-11-17)

Tập trung vào **luồng Hermes** trước: Giám đốc chỉ nói chuyện với Trưởng phòng (Hermes) và bấm nút; mọi bước
còn lại chạy và tự báo tiến độ. **Năng lực dựng video** (hình AI, motion, review từng frame, chính sách hình ảnh)
làm sau, khi luồng đã được nghiệm thu.

## Hiện trạng có bằng chứng (17/11/2026)

- `vn-0204` (#307) đi trọn từ thẻ tới **đã đăng** sau khi Giám đốc duyệt gói lúc 10:23: hàng `ops` sent 3,
  `youtube-main` sent 2, thẻ `tt:xong`. Luồng chạy được, nhưng hai lỗi làm mất gần một ngày:
  - Hermes tạo thẻ "long-form 4–5 phút" vượt năng lực hệ thống (chỉ có Shorts); lỗi chỉ lộ ra ở bước kiểm tra gói
    sau khi dựng xong (`QA-DURATION`), thử 5 lần rồi dừng. Giới hạn Shorts đã nâng lên 180 giây (#314).
  - Hermes báo "kẹt ở `script_approved`" (#308) vì đọc trạng thái bản nháp kịch bản, không đọc trạng thái job
    Dispatcher; lỗi bước chỉ ghi ở mức DEBUG nên log trống. Đang sửa ở PR #317.
- Gói `vn-0202` (#281) chờ duyệt 17 giờ không ai nhắc; Giám đốc bỏ gói, thẻ đã đóng, Dispatcher chuyển `rejected`.
- Hai luồng tin (Hermes chat và bot Publisher gửi nút ở topic khác) làm Giám đốc khó theo dõi (plan
  `261116-1101-living-marketing-department`).

## Phase

| # | Phase | Người | Trạng thái |
|---|---|---|---|
| 01 | [Đóng các PR đang mở của luồng Hermes](phase-01-finish-open-prs.md) | Ryan/OpenCode | in-progress |
| 02 | [Một topic, Trưởng phòng nói như trưởng phòng](phase-02-single-topic.md) | Max (T055) | pending |
| 03 | [Hermes nhận việc đúng năng lực và báo tiến độ đúng](phase-03-hermes-intake-guardrails.md) | Ryan/OpenCode (T066) | pending |
| 04 | [Nghiệm thu luồng thật](phase-04-acceptance-run.md) | Giám đốc + Ryan | pending |

Phase 02 và 03 chạy song song sau phase 01 (khác file: T055 chủ yếu cấu hình topic và `SOUL.md`/skill phần giọng
trưởng phòng; T066 sửa phần nhận việc và tool trạng thái). Phase 04 cần cả ba phase trước.

## Để sau (không dùng sức Ryan/OpenCode cho tới khi phase 04 đạt)

T062 hình AI mọi cảnh (Hậu), T052 motion (Max), T063/#311 review từng frame, T045 hình hoạt hình (Vuong), T035
thử 5 video unlisted, T057 bot riêng từng nhân viên (Vuong, tùy chọn). Người đang làm cứ tiếp tục; orchestrator
không giao thêm worker cho nhóm việc này.

## Tiêu chí hoàn thành

- [ ] Giám đốc nhắn một lệnh tự nhiên cho Hermes và thấy trọn luồng trong **một topic**: thẻ, kịch bản, nút duyệt,
  lời nhân viên từng bước, link đã đăng
- [ ] Hermes từ chối hoặc hỏi lại trước khi tạo thẻ vượt năng lực (định dạng, độ dài, nguồn); không có thẻ nào chỉ
  lỗi sau khi dựng xong vì lý do Hermes kiểm được từ đầu
- [ ] Hỏi "video X tới đâu rồi" thì Hermes trả lời từ trạng thái job Dispatcher, đúng với Server check `dispatcher`
- [ ] Bước kẹt hoặc lỗi được báo cho Giám đốc trong chuỗi của video, kèm lý do ngắn, trong vòng một tick
- [ ] Nghiệm thu T036: 3 Shorts từ lệnh Telegram tới đã đăng, đo thời gian Giám đốc bỏ ra mỗi video

## Ngoài phạm vi

- Đổi luật duyệt: chỉ Publisher đăng sau khi Giám đốc duyệt (hoặc ủy quyền ở T058).
- Nhắc duyệt định kỳ: chưa làm (Giám đốc chưa chọn ngày 17/11).
- Nâng chất lượng hình, motion, giọng đọc.

## Câu hỏi còn mở

- Lần nghiệm thu phase 04 đăng ở chế độ riêng tư hay công khai? Mặc định đề xuất: YouTube riêng tư + kênh Telegram
  thử, đổi sang công khai khi Giám đốc hài lòng.
