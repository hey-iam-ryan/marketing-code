---
phase: 03
title: "Bước tìm góc kể trước khi viết"
status: pending
---

# Phase 03: bước tìm góc kể

## Mục tiêu
Trước khi viết, chọn **một góc kể** cho chuyện, thay vì kể lại theo thứ tự bài báo.

## Việc (TDD)
- Bước mới trong dây chuyền chữ (trước writer, trong `content/`): từ facts đã kiểm chứng, đề xuất 5 góc theo
  thư viện mẫu: "kết quả trước, nguyên nhân sau", "ai cũng tin X nhưng…", "một vật/con số kể cả chuyện",
  "ngôi thứ hai: nếu bạn là…", "đếm ngược cú lật". Mỗi góc ghi hook (chi tiết có nguồn), cú lật, câu kết.
- Chấm góc bằng rubric phase 01; chọn góc điểm cao nhất; ghi `video.angle` vào `script.yaml`/manifest.
- Giám đốc có thể đổi góc qua `revise_script` (ghi chú dạng "kể theo góc 3").
- Hạn mức: tối đa 1 request thêm mỗi video; lỗi thì writer chạy như cũ.

## Kiểm
Test với LLM giả: 5 góc hợp schema, góc chọn có hook trỏ tới fact có nguồn, lỗi bước góc không chặn writer.
