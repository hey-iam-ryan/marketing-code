---
phase: 1
title: "Hợp đồng gói nội dung: manifest.json, kho lưu, hash"
status: pending
owner: devops-king-max (phía Ops) + vuongnguyen-se (phía Video Factory)
---

# Phase 01 — Hợp đồng gói nội dung

Đây là ranh giới chung của cả dây chuyền; làm trước và nhỏ nhất có thể.

## Thiết kế

Kho gói: volume `content-data` mount vào Ops và video-factory tại `/packages`. Mỗi gói một thư mục:

```text
/packages/<content_id>/
  script.yaml        # kịch bản đã duyệt (schema docs/scene-script.md)
  video.mp4          # 1080x1920
  captions.srt
  report.json        # của Video Factory (spec mục 3)
  captions/<platform>.txt   # youtube, telegram, x (phase 05)
  manifest.json
```

`manifest.json` (đề xuất, chốt trong PR):

```json
{
  "version": 1,
  "content_id": "vn-0001",
  "channel": "vn",
  "format": "short",
  "state": "draft | script_approved | packaged | approved",
  "files": {"video.mp4": "sha256:...", "captions.srt": "sha256:...", "captions/youtube.txt": "sha256:..."},
  "ai_disclosure": {"synthetic_voice": true, "synthetic_images": false, "label": "..."},
  "brand_guard": {"score": 4, "passed": true},
  "targets": ["youtube-main", "telegram-channel", "x-intent"],
  "package_hash": "sha256:..."
}
```

- `package_hash` = sha256 của danh sách `files` đã sắp xếp (không gồm `state`), để `current_hash_of`
  của Ops tính lại được và phát hiện file bị đổi sau khi duyệt.
- `content_id` theo dạng `<channel>-<số>`; cũng là khóa `ops_queue` (cặp với account).

## Việc cần làm

1. Module `services/ops/package.py`: đọc/ghi/kiểm tra manifest, tính `package_hash`, liệt kê gói.
   Chỉ thư viện chuẩn, không mạng.
2. `current_hash_of(content_id)` cho `ops_queue.publish_due` dùng `package.py`.
3. Thêm volume `content-data` vào `infra/docker-compose.yml`; đường dẫn qua biến môi trường mẫu
   trong `infra/settings.env.example`.
4. Hạn giữ gói: gói `sent` quá `PACKAGE_RETENTION_DAYS` thì xóa media, giữ `manifest.json` và `report.json`.
5. Cập nhật `docs/video-factory-spec.md` mục 3 và 10 (#7): đầu ra ghi vào `/packages/<id>/`, có manifest.

## Tiêu chí nghiệm thu

- [ ] Test: hash ổn định theo thứ tự file; đổi 1 byte video → hash khác; thiếu file → lỗi rõ ràng
- [ ] Test: manifest `channel: en` hợp lệ mà không sửa code (extension trace)
- [ ] Test: `publish_due` chặn khi file đổi sau duyệt (dùng lại cơ chế hash lần 2)
- [ ] Compose hợp lệ với cấu hình giả; không bí mật trong code

## Kiểm tra

`python3 -m unittest discover -s services/ops -p 'test_*.py'`, `python3 scripts/check_repo.py`,
`git diff --check`, kiểm Docker Compose theo `.github/workflows/ci.yml`.
