---
title: "Chia việc cho nhóm: phòng ban sống, tự duyệt, xu hướng"
created: 2026-11-16
---

# Chia việc cho nhóm

## Căn cứ (git log 7 ngày, ngày 2026-11-16)

| Người | GitHub | Vùng làm nhiều nhất |
|---|---|---|
| Max | `devops-king-max` | `services/video-factory`, `services/ops`, workflow CI |
| Hậu | `tranhau2005` | `services/ops`, `infra/docker-compose.yml`, MCP Ops, chạy server |
| Vuong | `vuongnguyen-se` | `services/image-factory`, `services/video-factory`, giọng đọc |
| Ryan (orchestrator + OpenCode) | `hey-iam-ryan` | luồng duyệt, nguồn chuyện, review |

Nguyên tắc: mỗi file nóng chỉ một người sửa tại một thời điểm, để không lặp lại chuyện T044/T046 bị làm hai lần.
**Nhận việc trước khi làm:** gán mình vào Issue và chuyển `status: dang-lam`.

## Bảng chia

| Task | Người | Phụ thuộc | File chính (chỉ người này sửa) |
|---|---|---|---|
| T054 Người kể chuyện phòng ban | Hậu | — | module mới trong `services/ops/`, điểm gọi trong `runner.py` |
| T055 Gom về một topic | Max | T054, T056 | `skills/truong-phong/`, `infra/hermes/SOUL.md`, cấu hình topic |
| T056 Gửi lại và ghim tin duyệt | Ryan (OpenCode, đang làm) | — | `approvals.py`, `mcp_server.py` |
| T057 Bot riêng cho nhân viên | Vuong | T054 | phần chọn bot của module T054, `docs/credentials.md` |
| T058 AI tự duyệt khi ủy quyền | Ryan (OpenCode) | T056 | `approvals.py`, `dispatcher.py` |
| T059 Nguồn xu hướng (PR #280) | Ryan (OpenCode, đang sửa) | — | `content/trends.py`, `sources.py`, `pipeline.py` |
| T060 Thống nhất tên tài khoản đích | Vuong | — | `content/brief.py`, `infra/settings.env.example`, `scripts/check-deploy-config.sh` |
| T061 Dọn lỗi nhỏ báo cáo sáng | Hậu | — | `services/ops/dev_progress.py` |
| T052 Motion JSON plan (đang làm) | Max | — | `services/ops/content/motion.py`, kit video |
| T045 AI hoạt hình (đang làm) | Vuong | — | `services/image-factory/` |
| T062 Hình AI mọi cảnh, bật SDXL | Hậu | — | `scripts/scene_script.py`, prompt writer trong `text_pipeline.py`, phần lượt hình trong `dispatcher.py`, `video-factory/protocol.py` |
| T019, T035, T036 chạy thật | Giám đốc + Hậu (server) | T056 | không code |

## Thứ tự để nhanh nhất

```mermaid
flowchart LR
  T056 --> T055
  T056 --> T058
  T054 --> T055
  T054 --> T057
  T060
  T061
  T059
```

Làm song song ngay: T054 (Hậu), T060 (Vuong), T061 (Hậu sau T054 hoặc xen kẽ), T056 và T059 (OpenCode),
T052 (Max), T045 (Vuong). Khi T054 và T056 merge: T055 (Max), T057 (Vuong), T058 (OpenCode).

## Quy trình mỗi task

Nhánh `<type>/<mô-tả>` từ `main`, TDD, PR có `Refs: #<issue>`; review theo `AGENTS.md` (luồng duyệt: hai lượt);
merge xong thì theo dõi Deploy.
