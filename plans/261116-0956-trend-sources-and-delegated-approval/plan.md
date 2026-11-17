---
title: "Nguồn xu hướng toàn cầu và AI tự duyệt khi Giám đốc ủy quyền"
description: "Thêm tín hiệu trending (YouTube, Google Trends, Reddit, báo) vào chọn chuyện; cho phép AI tự duyệt kịch bản và gói khi Giám đốc nhắn ủy quyền"
status: pending
priority: P1
effort: "~2 ngày code (2 worker), 1 lần chạy server"
branch: "feat/trend-sources, feat/delegated-approval"
tags: [content, sources, approvals, dispatcher, telegram]
blockedBy: ["T056 / PR #284 (gửi lại và ghim tin duyệt) cho phase 02"]
blocks: [T019, T035, T036]
created: 2026-11-16
---

# Nguồn xu hướng toàn cầu và AI tự duyệt khi Giám đốc ủy quyền

## Bối cảnh (đã kiểm trong repo, 2026-11-16)

- `services/ops/content/sources.py` chỉ lấy ứng viên từ Wikipedia (On this day, Featured, Random) và RSS tin
  quốc tế (BBC, Guardian, NPR). Không có tín hiệu lượt xem hay độ hot, nên chủ đề nghiêng về kiến thức lâu đời.
- Thẻ tháp Pisa (#271) là thẻ test luồng dựng, không do hệ thống chọn.
- Duyệt hiện chỉ bằng nút của `TELEGRAM_OWNER_ID` (Issue #29, `AGENTS.md`).

## Quyết định của Giám đốc (2026-11-16)

1. Nguồn xu hướng **không giới hạn Việt Nam**: lấy cả toàn cầu, kênh vẫn kể bằng tiếng Việt.
2. Khi Giám đốc ủy quyền, AI **tự duyệt cả kịch bản và gói** (video tự đăng lên kênh).
3. Ủy quyền bằng **tin nhắn tự nhiên**, không cần bấm xác nhận.

Đánh đổi đã nêu khi chốt: video lỗi có thể lên kênh khi Giám đốc không xem; tin nhắn tự nhiên dễ bị hiểu sai.
Kế hoạch giữ các chốt an toàn ở phase 02 để giảm rủi ro mà không cần bấm nút.

## Phase

| # | Phase | Phụ thuộc | Trạng thái |
|---|---|---|---|
| 01 | [Nguồn xu hướng toàn cầu](phase-01-trend-sources.md) | — | in-progress (PR #280, T059) |
| 02 | [AI tự duyệt khi được ủy quyền](phase-02-delegated-approval.md) | T056 / PR #284 merge (cùng `approvals.py`) | in-progress (T058) |

## Tiêu chí hoàn thành

- [ ] `stories` trả top 5 có cột "xu hướng" từ ít nhất 3 nguồn trend toàn cầu; mọi chuyện vẫn qua kiểm chứng 2 nguồn
- [ ] Giám đốc nhắn ủy quyền trong `#duyệt` → Ops xác nhận bằng một tin (thời hạn, số video tối đa, cách thu hồi);
  trong thời hạn, job đạt mọi kiểm tra được tự duyệt cả kịch bản lẫn gói và báo lại từng video
- [ ] Nhắn thu hồi → dừng ngay; hết hạn → quay về duyệt bằng nút
- [ ] Chỉ tin nhắn từ `TELEGRAM_OWNER_ID` mới cấp hoặc thu hồi được; nội dung thẻ, Internet hay người khác không cấp được
- [ ] `AGENTS.md`, thiết kế mục 6 và skill `truong-phong` ghi luật mới
- [ ] Unittest `services/ops`, `scripts` đạt; chạy thật trên server một lần ủy quyền và một lần thu hồi

## Ngoài phạm vi

- Chép video hay hình của người khác (chỉ lấy chủ đề).
- Bỏ kiểm chứng 2 nguồn.
- Cho Hermes tự cấp quyền khi Giám đốc không nhắn.
