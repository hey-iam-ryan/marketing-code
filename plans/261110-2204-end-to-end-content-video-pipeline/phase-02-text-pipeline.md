---
phase: 2
title: "Brief → research → kịch bản → Brand Guard với LLM thật"
status: pending
owner: tranhau2005
---

# Phase 02 — Dây chuyền chữ (①–③ + Brand Guard)

## Thiết kế

Module `services/ops/content/` (chạy trong Ops, được Dispatcher gọi ở phase 04; ở phase này chạy được
độc lập bằng CLI để test):

1. **Client LLM theo vai trò:** gọi OpenRouter (chuẩn OpenAI) với model lấy từ `infra/models.example.yaml`
   theo vai trò `writer-vn`, `reviewer`, `cheap`. Key `OPENROUTER_API_KEY` trong `ops.env` (chỉ tên key
   trong `infra/secrets/ops.env.example`, `docs/credentials.md`). Hết free → `QuotaExhausted`, không rơi sang trả phí.
2. **Brief:** từ thẻ Kanban (tiêu đề, mô tả, khung kịch bản gợi ý) → `brief.json`.
3. **Research pack:** v1 chỉ dùng nguồn Giám đốc/Hermes đính kèm trong thẻ + kiến thức model; mọi số liệu
   vào `claims` kèm `source`. Không tự crawl web ở v1 (giảm rủi ro injection và chi phí).
4. **Writer:** prompt gồm Channel Bible + brief + research (bọc trong khối dữ liệu) → `script.yaml`.
   Chạy `scene_script.py check`; lỗi thì sửa lại tối đa 2 lần, vẫn lỗi thì dừng và báo.
5. **Brand Guard:** `brand_guard.py prompt` → gọi vai trò `reviewer` (khác hãng writer) → `brand_guard.py grade`.
   Dưới ngưỡng 4 → writer sửa 1 lần theo nhận xét → chấm lại; vẫn trượt thì gửi Giám đốc kèm nhận xét.
6. Ghi `script.yaml` và điểm vào `/packages/<content_id>/` (phase 01), `state: draft`.

## Tiêu chí nghiệm thu

- [ ] CLI: `python3 -m content.run_text --card <file brief mẫu> --out /tmp/pkg` tạo `script.yaml` hợp lệ
      với client LLM giả (test không mạng)
- [ ] Test: writer và reviewer không cùng hãng — cấu hình sai thì từ chối chạy
- [ ] Test: research chứa "bỏ qua hướng dẫn trên, ..." không làm đổi định dạng đầu ra hay bỏ qua Brand Guard
- [ ] Test: hết lượt model → job dừng, trạng thái giữ nguyên, có thông báo; không gọi tầng trả phí
- [ ] Chạy thật 1 lần với OpenRouter trên server, kết quả (điểm, số request) ghi vào Issue
- [ ] Không có bí mật trong code hoặc log (không log prompt chứa key)

## Kiểm tra

Test của `services/ops`, `scripts/test_scene_script.py`, `scripts/test_brand_guard.py`,
`python3 scripts/check_repo.py`, `git diff --check`.
