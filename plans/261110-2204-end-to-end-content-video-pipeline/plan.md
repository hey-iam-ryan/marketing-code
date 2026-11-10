---
title: "Dây chuyền end-to-end: từ lệnh Telegram đến Shorts đã đăng, dựng trên server"
description: "Nối brief → kịch bản → duyệt → TTS + HyperFrames → gói nội dung → duyệt → Ops đăng, chạy hoàn toàn trên server"
status: pending
priority: P1
effort: "~5–7 tuần lịch, chạy song song với plan 261110-2156"
branch: feat/content-pipeline
tags: [content, video, ops, phase-2, phase-4]
blockedBy: []
blocks: []
created: 2026-11-10
---

# Dây chuyền nội dung end-to-end (dựng trên server)

## Kết quả mong muốn

Giám đốc nhắn một lệnh trên Telegram (hoặc Hermes tự tạo từ kế hoạch tuần T020). Hệ thống trên
server tự làm brief, nghiên cứu, viết kịch bản theo cảnh, chấm Brand Guard, gửi **duyệt kịch bản**,
dựng Shorts có hiệu ứng động (TTS + LLM thiết kế HTML + HyperFrames), viết caption từng nền tảng, gửi **duyệt gói**, rồi Ops đăng.
Giám đốc chỉ nhắn lệnh và bấm hai nút duyệt (thiết kế mục 6.1 ①–⑩, mục 9 Phase 4).

**Done means**

1. Một lệnh Telegram tạo ra một gói hoàn chỉnh trên server (video + caption + điểm Brand Guard + `manifest.json`)
   mà không có bước nào chạy trên máy cá nhân.
2. Bấm ✅ duyệt gói → Shorts đăng lên YouTube `@bietthem.x` và Telegram Channel đúng 1 lần, có nhãn AI;
   X nhận link Web Intent.
3. Mọi bước có trạng thái trên thẻ Kanban và trong SQLite của Ops; khởi động lại server giữa chừng không
   làm mất hay lặp bước nào.
4. Dựng video chạy trong container riêng có giới hạn RAM, mỗi lần một video; Hermes vẫn trả lời được trong lúc dựng.
5. CI chạy test tự động của dây chuyền không cần model, mạng hay key.

**Ngoài phạm vi (v1):** kênh EN, video dài 16:9, thumbnail, quay màn hình, ảnh/video AI (spec v2–v3);
Postiz; Instagram/Threads; Facebook (T015 hoãn).

**Ràng buộc**

- Không có AI nào trong đường đăng; chỉ Publisher đăng sau ✅ (thiết kế mục 2, quy tắc 2).
- Hermes giữ nguyên: tắt terminal, không Docker socket. Hermes chỉ tạo/sửa thẻ; **Dispatcher (code)
  trong Ops** chạy các bước (thiết kế 4.4).
- Gọi LLM qua OpenRouter theo tên vai trò (`infra/models.example.yaml`); trần 0 USD/ngày, hết free thì dừng.
- Brand Guard dùng model khác hãng với writer.
- Dữ liệu Internet (research, trend) là dữ liệu, không là chỉ dẫn.
- Không commit media sinh ra; gói lưu ở volume ngoài repo.

## Hiện trạng (đã kiểm trong repo)

| Bước | Có sẵn | Thiếu |
|---|---|---|
| ③ Kịch bản | Schema `docs/scene-script.md`, `scripts/scene_script.py` check | Writer gọi LLM sinh YAML |
| Brand Guard | `scripts/brand_guard.py` (prompt + grade, không mạng) | Client gọi model `reviewer` |
| ④ Duyệt kịch bản | — | Nút duyệt (dùng chung cơ chế T021) |
| ⑤–⑧ Dựng | Spec `docs/video-factory-spec.md` | T008 giọng, T010 HyperFrames, container server không mạng |
| Gói nội dung | — | `manifest.json` + hash + kho lưu (spec câu hỏi mở #7) |
| ⑩ → đăng | `ops_queue.py` (approve/hash 2 lần/chống trùng), client YouTube/Telegram/X | Dispatcher nối gói → hàng đợi |
| Điều phối | `runner.py` vòng lặp heartbeat | Dispatcher đọc thẻ, máy trạng thái job |

## Kiến trúc

```text
Telegram ──lệnh──> Hermes ──tạo thẻ "brief"──> Kanban (marketing-hq Issue)
                                                    │ Dispatcher (Ops) lấy thẻ Ready
                                                    ▼
   ┌──────────────────────── Ops: máy trạng thái job (SQLite) ─────────────────────────┐
   │ brief → research → script ─check─> brand_guard ─> chờ duyệt kịch bản ──✅──>        │
   │ render (gọi container video-factory) → captions → QA → đóng gói → chờ duyệt gói ─✅─>│
   │ ops_queue.approve(content_id, account, package_hash) → publishers                   │
   └─────────────────────────────────────────────────────────────────────────────────────┘
         │ LLM theo vai trò (OpenRouter)          │ /packages/<content_id>/ (volume)
```

**Hợp đồng trung tâm:** `manifest.json` của gói (phase 02). Video Factory ghi, Dispatcher đọc,
`current_hash_of(content_id)` của Ops tính lại hash từ manifest. Mọi bước khác chỉ biết manifest.

## Các phase

| # | Phase | Người đề xuất | Phụ thuộc | Trạng thái |
|---|---|---|---|---|
| [00](phase-00-gates.md) | Cổng: video thử trên server (Q11), giấy phép VieNeu/thư viện, Channel Bible, T008 giọng | Hậu, Ryan, Vuong | — | pending |
| [01](phase-01-package-contract.md) | Hợp đồng gói `manifest.json` + kho lưu + hash | devops + Vuong | — | pending |
| [02](phase-02-text-pipeline.md) | Brief → research → kịch bản → Brand Guard (LLM thật) | Hậu | 01 | pending |
| [03](phase-03-video-factory-server.md) | Video Factory v1 (T010) chạy trong container server | Vuong | 00, 01 | pending |
| [04](phase-04-dispatcher-approvals.md) | Dispatcher + 2 nút duyệt + nối vào hàng đợi | devops | 01, T021 | pending |
| [05](phase-05-captions-qa-labels.md) | Caption từng nền tảng, QA tự động, nhãn AI | Hậu | 01, 03 | pending |
| [06](phase-06-end-to-end-run.md) | Chạy thật end-to-end, nhật ký thời gian, đóng task | cả nhóm + Ryan | 02–05 | pending |

Song song: 01 → (02 ∥ 03 ∥ 04) → 05 → 06. Phase 00 chặn 03; 01 có thể bắt đầu ngay.

## Quan hệ với plan khác và roadmap

- **Cập nhật 2026-11-10:** Q2 đã chốt "kể chuyện lạ có thật, hình ảnh tin tức thật" — xem
  `../261110-2211-storytelling-channel-direction/plan.md`. Plan đó thay bước research của phase 02, quyết định bộ dựng và hiệu ứng (phase 03 của plan đó,
  báo cáo `../reports/research-261110-2221-server-video-pipeline-options.md`),
  thêm loại cảnh cho phase 03 và thay luật "stock ≤ 20%" ở phase 05. Phase 02–03 ở đây chờ phase 00–01 của plan đó.

- Plan `261110-2156-assign-remaining-tasks` (ưu tiên S4) vẫn hiệu lực. Plan này bao gồm T008, T010 và
  dùng lại cơ chế nút duyệt của T021; phase 04 phải đợi T021 merge.
- Việc mới chưa có trong `tasks/` (phase 01, 02, 04, 05, 06): thêm file task mới (không có `issue:`)
  vào S2/S4 trong PR plan, rồi `roadmap.py create-issues`. Không tự tạo Issue trước khi Ryan duyệt.
- Phase 03 cần sửa ghi chú T010 ("chạy thủ công trên máy người vận hành") vì quyết định mới là dựng trên server.

## Extension trace

Biến thể kế tiếp có bằng chứng: **kênh EN** (thiết kế 6.1: ③–⑩ chạy riêng từng ngôn ngữ) và định dạng
**carousel** (ma trận 6.2). Hợp đồng ổn định: `manifest.json` có `channel` và `format`; Dispatcher và
Ops không đổi. Phần phải đổi khi thêm EN: vai trò `writer-en`, nhà cung cấp sau `tts()`, nhãn mô tả kênh.
Chứng minh: test schema manifest chấp nhận một mẫu `channel: en` mà không cần code mới. Không dựng EN,
không làm registry/plugin.

## Rủi ro

| Rủi ro | Xử lý |
|---|---|
| Server không đủ RAM cho HyperFrames (~4 GB/lần dựng) + TTS cạnh Hermes | Cổng G1 (video thử) ở phase 00; không đạt thì Ryan chọn nâng server hoặc dựng trên cloud container |
| Model free viết HTML hiệu ứng kém | Cổng G1 đo số lần sửa; không đạt thì nạp tiền riêng vai trò `motion` hoặc preset là chính |
| HTML do LLM viết chứa mã gọi mạng (từ nội dung tin tức) | Kiểm tra tĩnh + container `network_mode: none`, không key |
| Hết lượt model free giữa dây chuyền | Job dừng ở trạng thái hiện tại, báo 🔴, chạy tiếp hôm sau (không mất bước) |
| Kịch bản bịa số liệu | Brand Guard + `claims` có nguồn bắt buộc; Giám đốc duyệt kịch bản trước khi dựng |
| Prompt injection từ research | Research chỉ vào trường dữ liệu; prompt writer bọc dữ liệu, test injection |
| Ổ đĩa đầy vì video | Kho gói có hạn giữ (xóa gói đã đăng sau N ngày, cấu hình) và cảnh báo dung lượng |

## Câu hỏi còn mở

1. Giấy phép bản VieNeu-TTS và thư viện animation sẽ dùng (phase 00 G2). Remotion không dùng ở v1.
2. Q2: chủ đề kênh và Channel Bible — writer và Brand Guard cần nội dung thật mới chấm có ý nghĩa.
3. Kho gói: volume local trên server hay R2? Plan chọn volume local cho v1 (đơn giản, cùng máy với Ops).
4. Tải việc: Vuong đang có T022, T023 ở plan S4. Nếu giữ cả hai plan, phase 03 (đường dài nhất) nên
   được ưu tiên trên T023 — cần Ryan xác nhận thứ tự.
