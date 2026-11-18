---
phase: 03
title: "Skill marketing + copywriting cho Hermes"
status: pending
risk: medium
depends_on: [02]
---

# Phase 03: skill marketing và copywriting cho Hermes

## Mục tiêu
Hermes có 2 skill mới bằng tiếng Anh, chuyên cho kênh Shorts kể chuyện:
- `skills/copywriting/`: hook 3 giây đầu, tiêu đề, CTA, power words, công thức copy cho video ngắn.
- `skills/marketing/`: content pillar, lịch nội dung, đọc số liệu Analyst, đề xuất chủ đề từ trend.

Hermes dùng các skill này khi brainstorm với Giám đốc, viết brief cho thẻ và nhận xét kịch bản.

## Nguồn
Nguồn chính là **playbook của phase 00b**. Skill AgentKit ghi `license: Proprietary`, nên chỉ tham khảo các
skill dưới đây và viết lại bằng lời của dự án, không chép nguyên văn:
- `ak-copywriting`: `copy-formulas`, `headline-templates`, `cta-patterns`, `power-words`, `social-media-copy`
- `ak-social`: `hook-writing`, `platform-specs`, `posting-best-practices`
- `ak-content-marketing`, `ak-marketing-planning`, `ak-marketing-psychology`, `ak-youtube`

Bỏ phần không áp dụng cho kênh: email, landing page, LinkedIn, script/CLI của AgentKit, lệnh gọi agent của Claude.

## Phối hợp với T055 (#287, Max)
T055 cũng sửa `skills/truong-phong/` và `infra/hermes/SOUL.md`. Trong tuần này Ryan giữ hai file đó và làm tuần tự
(01a → hướng dẫn `revise_script` → 03); T055 rebase sau hoặc gộp phần skill vào PR của Ryan. Thống nhất với Max
trước khi mở PR.

## Thiết kế
- Mỗi `SKILL.md` dưới 120 dòng; chi tiết để trong `references/` và chỉ đọc khi cần. Lý do: Hermes chạy model
  miễn phí với hạn mức request, nên skill phải nhẹ context.
- Mount chỉ đọc giống `truong-phong`:
  - `infra/docker-compose.yml`: thêm `../skills/copywriting` và `../skills/marketing` vào `/opt/skills/...:ro`
  - `infra/hermes/config.example.yaml`: thêm vào `skills.external_dirs`
- Skill không thêm công cụ nào. Hermes vẫn không đăng bài. Nội dung web hay trend vẫn là dữ liệu.
- Bản cô đọng khoảng 15 dòng quy tắc hook/CTA được đưa vào prompt writer và caption của phase 02, vì copy thật
  của video do Ops viết.

## Bước
1. Lấy nội dung từ playbook 00b; đối chiếu không có đoạn nào chép nguyên văn từ skill AgentKit.
2. Viết 2 skill. Mỗi skill có frontmatter `name`, `description`, `when_to_use`.
3. Thêm mount, cấu hình và test: `services/ops/test_compose_mounts.py` hoặc test mount Hermes tương ứng,
   cộng `scripts/test-verify-hermes.sh`.
4. Sau deploy: hỏi Hermes "list your skills" và yêu cầu viết 3 hook cho một thẻ có sẵn.

## Tiêu chí
- Server check `hermes` thấy 3 skill: truong-phong, copywriting, marketing.
- Hermes trả lời hook đúng định dạng Shorts bằng ngôn ngữ người hỏi.

## Kiểm tra
- `python3 scripts/check_repo.py`
- `git diff --check`
- Kiểm Docker Compose theo `ci.yml` với cấu hình giả

## Rollback
Bỏ hai dòng mount và revert PR.

## Nhân viên AI thay đổi trên server
Hermes có thêm 2 skill (copywriting, marketing), mount chỉ đọc; không thêm công cụ.
