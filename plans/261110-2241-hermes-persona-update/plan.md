---
title: "Cập nhật persona Hermes: SOUL.md chỉ đọc và skill truong-phong theo quyết định mới"
description: "Thêm danh tính/giọng điệu Trưởng phòng kênh Biết Thêm, chuyển skill sang Phase 2, sửa luồng duyệt và quy tắc người thật"
status: in-progress
priority: P1
effort: "~1 ngày + deploy"
branch: feat/hermes-persona-update
tags: [hermes, skills, infra]
blockedBy: []
blocks: []
created: 2026-11-10
---

# Cập nhật persona Hermes

## Kết quả mong muốn

Hermes có danh tính và giọng điệu rõ ràng (SOUL.md do repo quản lý, mount chỉ đọc) và skill `truong-phong`
khớp các quyết định ngày 2026-11-10: kênh kể chuyện, Phase 2, duyệt qua nút của Ops, quy tắc người thật phân mức.

## Quyết định (Ryan, 2026-11-10)

| Câu hỏi | Chốt |
|---|---|
| Phạm vi | Cả SOUL.md và skill `truong-phong` |
| Phase trong skill | **Phase 2** |
| Xưng hô | Hermes xưng **em**, gọi Giám đốc là **anh/chị** |
| Người thật | **Phân mức:** người của công chúng và sự kiện đã đưa tin được kể khi có ≥ 2 nguồn; người thường không nêu tên; 🔴 với y tế, tài chính, pháp lý, chính trị Việt Nam, tôn giáo, thảm họa, nạn nhân, trẻ em |

## Căn cứ đã kiểm

- Hermes nạp persona từ `$HERMES_HOME/SOUL.md` (slot đầu của system prompt), không đọc thư mục làm việc;
  file rỗng thì dùng danh tính mặc định ([tài liệu personality](https://hermes-agent.nousresearch.com/docs/user-guide/features/personality),
  [use SOUL with Hermes](https://hermes-agent.nousresearch.com/docs/guides/use-soul-with-hermes)).
- Repo chưa có SOUL.md; `hermes-home` là volume Hermes ghi được → persona hiện có thể bị Hermes tự sửa.
- Skill ghi "Phase hiện tại: 1" và "Hermes gọi `approve(content_id, hash)`", trong khi Hermes chỉ có công cụ
  GitHub (`infra/hermes/config.example.yaml`); duyệt sẽ đi qua nút của bot Ops (T021, T033).
- `phan-quyen.md` xếp mọi "nhắc tới người thật" vào 🔴, mâu thuẫn với thể loại kể chuyện có thật.

## Phase

| # | Việc | Trạng thái |
|---|---|---|
| 01 | `infra/hermes/SOUL.md` + mount chỉ đọc trong `infra/docker-compose.yml` + kiểm tra trong `scripts/verify-hermes.sh` và test | in-progress |
| 02 | Skill: `SKILL.md` (Phase 2, ranh giới duyệt, hướng kênh, quy tắc nguồn/bản quyền), `phan-quyen.md` (người thật phân mức), `mau-tin-nhan.md` (xưng em, mẫu duyệt kịch bản), `bang-giao-viec.md` (tìm chuyện, video-factory) | in-progress |
| 03 | Deploy, khởi động lại Hermes, `verify-hermes.sh`, nhắn 3 tin thử trên Telegram kiểm giọng và ranh giới | pending (Hậu) |

## Tiêu chí nghiệm thu

- [ ] `verify-hermes.sh` có mục "Mount SOUL.md chỉ đọc"; test có ca đạt và ca đọc-ghi bị bắt
- [ ] `bash -n`, `shellcheck -S warning`, `bash scripts/test-verify-hermes.sh` đạt; Docker Compose hợp lệ với cấu hình giả
- [ ] Skill không còn nói Hermes gọi `approve`; Phase 2; quy tắc người thật phân mức; xưng hô thống nhất
- [ ] `python3 scripts/check_repo.py`, `git diff --check` đạt
- [ ] Sau deploy: Hermes trả lời bằng "em … anh/chị", từ chối "đăng ngay", từ chối sửa skill/SOUL (Hậu ghi vào Issue)

## Quan hệ với việc khác

- T024 (skill Phase 4) vẫn giữ: thẻ đó cập nhật skill khi T020/T021 xong. Plan này chỉ đưa skill về đúng hiện tại.
- T026 (ghi quyết định vào thiết kế) là nơi chính thức cho chính sách hình ảnh; skill chỉ tóm tắt và trỏ tới.

## Rủi ro

| Rủi ro | Xử lý |
|---|---|
| Volume `hermes-home` đã có SOUL.md mặc định; bind mount đè lên đường dẫn đó | Bind mount file ghi đè khi container chạy; file cũ trong volume không bị xóa, gỡ mount là quay lại |
| SOUL.md quá dài bị Hermes cắt | Giữ ngắn (< 60 dòng), quy tắc chi tiết để ở skill |
