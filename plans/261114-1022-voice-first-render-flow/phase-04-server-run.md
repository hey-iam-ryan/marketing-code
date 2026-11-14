---
phase: 4
title: "Chạy thật trên server (T028)"
status: pending
owner: tranhau2005, vuongnguyen-se
---

# Phase 04 — Chạy thật

Điều kiện: phase 01–03 merge và deploy; SDK VieNeu trong image (PR #153) và model VieNeu v3 Turbo tải vào volume trên server, mount vào video-factory (T037); Giám đốc đã chọn
giọng (T008).

## Việc

1. Một kịch bản thật 50–60 giây đi từ duyệt kịch bản tới `render.done` hoàn toàn trên server.
2. Ghi vào #80 theo tiêu chí T028: CPU/RAM đỉnh, thời gian lượt giọng và lượt dựng, số request/token `motion`, số lần
   sửa, cảnh dùng preset, lệch kế hoạch; Hermes vẫn trả lời Telegram trong lúc dựng.
3. Giám đốc xem video, chấm đạt/không; không đạt áp D4.

## Không làm

Không đăng video; không commit media.
