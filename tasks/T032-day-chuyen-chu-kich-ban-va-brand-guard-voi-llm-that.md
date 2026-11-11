---
id: T032
title: "Dây chuyền chữ: brief → kịch bản → Brand Guard với LLM thật"
stream: S2
issue: 86
status: cho-duyet
wait: [T027, T029, T031]
---
## Mục tiêu và đầu ra
Client LLM theo vai trò qua OpenRouter (`writer-vn`, `reviewer` khác hãng, `cheap`); brief → kịch bản YAML → `scene_script.py check` → Brand Guard → ghi vào gói `state: draft`. Hết lượt free thì dừng, không rơi sang trả phí.

## Tiêu chí nghiệm thu
- [ ] Test với client LLM giả: tạo `script.yaml` hợp lệ
- [ ] Test: writer và reviewer cùng hãng → từ chối chạy
- [ ] Test: dữ liệu chứa prompt injection không bỏ qua Brand Guard
- [ ] Test: hết lượt → job dừng, giữ trạng thái, có thông báo
- [ ] Chạy thật 1 lần trên server, ghi điểm và số request vào Issue; không bí mật trong code/log

Nguồn: `plans/261110-2204-end-to-end-content-video-pipeline/phase-02-text-pipeline.md`.
