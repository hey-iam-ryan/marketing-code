---
phase: 2
title: "Việc của từng người và thứ tự merge PR"
status: done
owner: devops-king-max, tranhau2005, vuongnguyen-se; Claude điều phối
---

# Phase 02 — Việc của người và PR

## Việc của người (song song với phase 01)

| # | Việc | Người | Xong khi | Mở khóa |
|---|---|---|---|---|
| H1 | T019 dry-run 1 tuần (#27) — `ready` vì T014/T016/T017 đã xong | devops-king-max | Chạy đủ 7 ngày, báo cáo sự cố và số bài vào #27 | T020, T021 → T024, T033 |
| H2 | T028 video thử trên server (#80) — dùng `services/video-factory/` vừa merge | Hậu + Vuong | Số đo CPU/RAM đỉnh/thời gian/số request ghi vào #80, Giám đốc chấm đạt/không | T010; nếu không đạt áp D4 |
| H3 | T008 chọn giọng (#16) | Vuong | Chọn 1 giọng, ghi giấy phép (theo D3) vào #16 | T010 |
| H4 | Chạy thật: T030 (10 ứng viên → top 5), T032 (OpenRouter, `MODEL_WRITER_VN`/`MODEL_REVIEWER` khác hãng), bật `REPORT_*` cho T022 | Hậu | Điểm, số request, ảnh báo cáo ghi vào #85, #86, #30 | T030, T032, T022 → `xong` |
| H5 | Nối container video-factory vào `infra/docker-compose.yml` — **đã có** (#115 Vuong, sửa ở #117, #119) | devops-king-max kiểm tra trên server | PR compose + `verify-hermes.sh` đạt, Hermes vẫn trả lời khi dựng | T010 trên server |

## Thứ tự merge PR

1. **#107** (devops-king-max, sửa mâu thuẫn T015/T019/T027/T029): merge trước, chỉ đổi tài liệu task.
2. **#111** (vuongnguyen-se, tick AC, T034 → `xong`): cùng sửa `tasks/T029`, nên rebase lên main sau #107 rồi merge.
3. **#114** (T023 analyst): review AI + Claude như các PR trước, merge khi CI đạt; sửa `tasks/T023` nên không đụng #107/#111.

## Tiêu chí xong

- [x] H1–H5 có comment giao việc với "xong khi" trong Issue tương ứng (2026-11-12: H1 #27, H2 #80, H3 #16,
  H4 #85 #86 #30, H5 #18). T032 đã chạy thật đạt; còn chờ review/merge PR #120.
- [x] #107, #111, #114 merge, không conflict, `roadmap.py check` đạt trên main (2026-11-12).
