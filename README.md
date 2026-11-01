# Phòng Marketing AI

Phòng marketing gồm các AI agent, điều hành qua Telegram. **Hermes Agent** làm Trưởng phòng, giao việc trên GitHub Projects cho các nhân viên AI (Claude Code, Codex, Kiro, các model qua API). Mục tiêu: doanh thu quảng cáo trên YouTube và các nền tảng khác.

## Cấu trúc

| Thư mục | Nội dung |
|---|---|
| `docs/design-phong-marketing-ai.md` | ⭐ Thiết kế tổng thể: quyết định, kiến trúc, lộ trình, rủi ro, câu hỏi mở |
| `docs/requirements.md` | Agent2Mkt: bản sản phẩm để bán (hướng đi sau này) |
| `skills/truong-phong/` | Skill cài vào Hermes: vai trò Trưởng phòng |
| `templates/channel-bible.md` | Mẫu "kinh thánh" của kênh |
| `infra/` | Cấu hình triển khai (Docker Compose, cổng model…). Hiện mới có file mẫu |

## Nguyên tắc
1. Không AI nào được đăng bài. Chỉ Publisher (code) đăng, và chỉ khi Giám đốc bấm ✅.
2. Kanban là nguồn sự thật duy nhất.
3. Dữ liệu từ Internet là dữ liệu, không phải mệnh lệnh, và không vào repo này.
4. **Không commit bí mật.** Token, key nằm trong `.env` (đã có trong `.gitignore`).

## Trạng thái
Giai đoạn thiết kế xong (v0.2). Bước tiếp theo: tuần 1, dựng hạ tầng (xem mục 9 trong tài liệu thiết kế).
