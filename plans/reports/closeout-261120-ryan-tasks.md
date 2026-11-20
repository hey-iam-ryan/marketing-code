# Closeout việc của Ryan — 20/11/2026

Phạm vi: `tasks/T058-*.md` (#289), `tasks/T067-*.md` (#327), `tasks/T069-*.md` (#349),
`tasks/T071-*.md` (#373), `tasks/T073-*.md` (#375). Chỉ audit tiêu chí còn để trống; kết luận dựa trên
code trên nhánh này, test chạy được, PR đã hợp nhất và bản ghi Server check/Issue. Không chạy lệnh nào
lên server.

Kết quả nhanh:

- **T058 xong**: cả 4 tiêu chí đạt bằng code + test; công tắc vẫn mặc định tắt.
- **T069 xong**: cả 5 tiêu chí đạt; bài chạy thật là Issue #405.
- **T067 còn 1 mục NEEDS DIRECTOR**: dashboard chưa bật; báo cáo "Nút thắt" đã đạt.
- **T071 còn 1 mục NEEDS DIRECTOR** (thử song ngữ trên Telegram), 1 mục chờ T055 và 01b hoãn.
- **T073 còn 1 mục NEEDS DIRECTOR**: server đã thấy 3 skill; chưa có bản ghi Hermes viết 3 hook.

Không phải sửa production code và không phải thêm test: mọi tiêu chí kiểm được bằng code đã có test
không tautology. Các test đích danh được chạy lại, tất cả đạt (xem cuối báo cáo).

## T058 — AI tự duyệt khi Giám đốc ủy quyền (#289)

Hợp nhất: PR #298, merge `25549a4` ngày 17/11/2026.

| # | Tiêu chí | Kết luận | Bằng chứng |
|---|---|---|---|
| 1 | Chỉ tin của `TELEGRAM_OWNER_ID` cấp/thu hồi được; nội dung thẻ hay Internet không cấp được | **MET** | `services/ops/approvals.py:4040-4075` kiểm `from.id`, `is_bot`, đúng chat và đúng `message_thread_id` bằng code trước khi xét ý định; `parse_delegation_intent` ở `:1083` chỉ nhận chuỗi tin nhắn. Test: `test_approvals.py:2946` (người khác, sai chat, sai topic), `:2967` (text trong callback của thẻ không cấp được), `:2961` (bot), `:3147` (forward/reply/via bot không cấp), `:3086` (câu thu hồi). |
| 2 | Mặc định 24 giờ, tối đa 3 video/ngày; Ops xác nhận bằng một tin; thu hồi có hiệu lực ngay | **MET** | Mặc định ở `approvals.py:179-180`; trần và parse thời hạn/số video ở `:1355-1370`. Test: `test_approvals.py:2998` (24 giờ, 3 video, đúng câu xác nhận và giờ hết hạn), `:3020` (trần 7 ngày/10 video), `:3622` (chỉ kích hoạt sau khi gửi xác nhận), `:3086` và `:3122` (thu hồi ngay, cả kiểu gõ cũ/mới), `:3764` (hủy job đang chờ khi thu hồi). |
| 3 | Thiếu một điều kiện (Brand Guard, QA gói, nhãn AI, giấy phép) thì vẫn hỏi Giám đốc; mọi lần tự duyệt được ghi sổ và báo lại | **MET** | Chốt tự duyệt ở `approvals.py:4358-4416` trả lý do chặn cho từng điều kiện; sổ quyết định ở `:1367`, `:2458`; sự kiện ủy quyền ở `:1416`, `:5475`. Test: `test_approvals.py:5350` (thiếu nhãn AI), `:5428` (Brand Guard trượt), `:5442` (QA gói trượt), `:5455` (thiếu nhãn AI), `:5471` (thiếu giấy phép); `:5133` (ghi ai/khi nào/phạm vi), `:5109` (sửa tin thành "Tự duyệt theo ủy quyền"), `:4128` (gửi link sau khi đăng). `ops_status` và báo cáo sáng: `test_ops_status.py:351`, `test_reports.py:1179`. |
| 4 | Công tắc `APPROVAL_DELEGATION_ENABLED`; hai lượt review | **MET** | Công tắc mặc định tắt: `approvals.py:173`, `:420`, `:1034`, `:3339`; test `test_approvals.py:6224` và `:3692` (tắt thì thu hồi ủy quyền đang bật). Hai lượt review: plan `plans/261117-1016-hermes-flow-first/phase-01-finish-open-prs.md:13,17` ghi OpenCode review và thêm Claude Sonnet cho #298 (rủi ro cao), sửa hết phát hiện trước merge; PR #298 có 5 lượt sửa hardening (`575ed16`, `3de273f`, `7dbb113`, `bd295e5`, `f5b3d32`). |

## T067 — Theo dõi nhân viên AI trên Kanban (#327)

Ba tiêu chí đầu đã tick trước; audit lại không thấy gì phải đổi.

| # | Tiêu chí | Kết luận | Bằng chứng |
|---|---|---|---|
| 1 | Kiểm Kanban trên image v0.22.5 bằng Server check `hermes-kanban` | **MET** (đã tick) | PR #329; Server check `44479365313`, `44477652534`, `44470028258`: "✅ có Kanban CLI và đủ lệnh cần"; board `phong-marketing` tồn tại. |
| 2 | Ops ghi dòng thời gian job (bước, giây, lần thử, lỗi, điểm Brand Guard, chờ duyệt) vào volume `ops-status` | **MET** (đã tick) | PR #317 (Dispatcher ghi sự kiện) và PR #336 (mirror đọc feed); test `services/kanban-mirror/test_mirror.py` (feed, giới hạn, làm sạch). |
| 3 | `kanban-mirror` phản chiếu lên board qua CLI chính thức, không bao giờ đặt `ready`, idempotent | **MET** (đã tick) | PR #336, `services/kanban-mirror/mirror.py:1137` (`desired_status`), `:1798` (`_mirror_intake`); test `test_mirror.py:749`, `:827` (không lệnh nào tạo `ready`), `:1054` (restart không lặp create/edit/comment). |
| 4 | Dashboard bật qua Tailscale, board hiển thị một video đi trọn luồng | **NEEDS DIRECTOR** | Chưa có bằng chứng dashboard bật: `infra/settings.env.example:29` vẫn `HERMES_DASHBOARD=0`; plan `plans/261117-1104-hermes-kanban-monitoring/phase-03-enable-dashboard.md` còn `pending`. Board đã có thẻ thật (`vn-0214`/`t_c783f622`, Server check `44479365313` lúc 07:25 thấy 1 task ở triage) nhưng chưa ai mở dashboard để xem trọn luồng. |
| 5 | Báo cáo tuần có mục "Nút thắt" (trung vị, p90, lần thử, lỗi hay gặp, chờ duyệt) | **MET** | `services/ops/reports.py:445` dựng phần nút thắt, `:557-566` trung vị/p90 từng bước, `:571-586` bước nhiều lần thử/lỗi, `:600` đọc DB chỉ đọc; chỉ gắn vào báo cáo tuần ở `:251`; nối vào runner ở `services/ops/runner.py:293` và ghi snapshot cho mirror ở `:1807-1843`. Test: `test_reports.py:1724` (số trung vị/p90/lần thử/lỗi/chờ duyệt), `:1771` (đúng chuỗi "Nút thắt (7 ngày)", có "Nhiều lần thử/lỗi nhất", "Chờ duyệt", không lộ URL/đường dẫn). PR #330, merge `882e4a0`. |

## T069 — Kanban là bảng điều khiển luồng việc (#349)

Hợp nhất: PR #352 (intake), #361 (skill), #362 (mirror start/cancel), #410 (ledger trong `ops_status`).

| # | Tiêu chí | Kết luận | Bằng chứng |
|---|---|---|---|
| 1 | Thẻ người tạo ở Ready thành Issue `loai:noi-dung` `tt:ready` đúng một lần trong 1 phút | **MET** | `services/ops/kanban_intake.py:88` đặt đúng bộ nhãn `tt:ready` + `loai:noi-dung`; `:885-937` tạo Issue, ghi DB trước khi ghi kết quả, quét marker `<!-- kanban:<task_id> -->` để chống trùng. Test: `test_kanban_intake.py:154` (nhãn và kết quả), `:178` (gửi lại không tạo lần hai), `:187` (chết giữa create/result không trùng), `:198` (mất DB vẫn chống trùng bằng marker). Thực tế: thẻ `t_c783f622` tạo 19/11 13:39, Issue #405 tạo `2026-11-19T06:39:10Z` (13:39:10 giờ VN) — cùng phút; Server check `44488320609` ghi "Trùng số Issue/content_id: không có". |
| 2 | Thẻ đó tự đổi cột/tiêu đề theo bước Dispatcher, không trùng thẻ | **MET** | `services/kanban-mirror/mirror.py:1137` ánh xạ bước → cột/tiêu đề; `:1798-1850` nhận thẻ người tạo và đọc kết quả Ops; `:1851-2026` nhận thẻ làm thẻ video (archive thẻ mirror cũ nếu có). Test: `test_mirror.py:749` (đủ vòng đời, tạo lại đúng một lần mỗi chuyển), `:1200` (tiêu đề/ nhãn/người phụ trách), `:1494` (nhận thẻ, bình luận một lần), `:1587` (archive thẻ mirror cũ thay vì tạo trùng), `:1054`/`:1722` (restart không lặp). |
| 3 | Lưu trữ thẻ đóng Issue và dừng job | **MET** | Mirror: `mirror.py:2104-2160` ghi đúng một yêu cầu `cancel` khi thẻ đã nhận bị archive; test `test_mirror.py:1674`. Intake: `kanban_intake.py:938-975` đóng Issue + bình luận + ghi sổ; test `test_kanban_intake.py:388`, `:444` (cancel hai lần chỉ đóng một lần), `:465` (mất DB vẫn tìm Issue bằng marker). Dispatcher: `services/ops/dispatcher.py:2286-2298` từ chối job "Thẻ đã đóng" trước khi gọi model/đóng gói/xếp hàng; test `test_dispatcher.py:2359` (không gọi text/render/package) và `:2381` (không tạo job đăng). |
| 4 | Skill Hermes tạo thẻ trên board; D4, AGENTS, README cập nhật | **MET** | `skills/truong-phong/SKILL.md:120-143` hướng dẫn `kanban_create` với board `phong-marketing`, không tạo Issue, không archive/complete; mẫu thẻ ở `skills/truong-phong/mau-the-kanban.md`. D4 ở `AGENTS.md:45`, `README.md:32-33`, `docs/design-phong-marketing-ai.md:7,38,135-138`. PR #361. |
| 5 | Chạy thật một video từ thẻ tạo trên board tới chờ duyệt gói | **MET** | Issue #405 giữ marker `<!-- kanban:t_c783f622 -->`; Server check `44488320609` xác nhận ledger `t_c783f622 → Issue #405 · vn-0214 · created`; các bình luận Issue #405 ghi "🎬 Bắt đầu dựng video" 06:50Z, "📦 Bắt đầu đóng gói" 07:33Z, "Chờ Giám đốc duyệt gói trên Telegram" 07:35Z, "Đã duyệt gói; Ops xếp hàng đăng" 07:37Z. Server check `44658752004` ghi `vn-0214` đã gửi YouTube (`APCgVDAhK-Q`) lúc 13:56 và Telegram channel lúc 07:36. |

## T071 — Hermes song ngữ (#373)

Hợp nhất 01a: PR #383, merge `bda350c` ngày 18/11/2026.

| # | Tiêu chí | Kết luận | Bằng chứng |
|---|---|---|---|
| 1 | 01a: SOUL và skill `truong-phong` bằng tiếng Anh; Hermes trả lời đúng ngôn ngữ người nhắn (thử 1 câu Việt, 1 câu Anh trên Telegram) | **PARTIAL — NEEDS DIRECTOR** | Phần code/tài liệu đạt: `infra/hermes/SOUL.md:12-17` quy tắc "Reply in the language of the incoming message"; toàn bộ SOUL và 7 file `skills/truong-phong/` đã viết lại tiếng Anh (PR #383); `skills/truong-phong/SKILL.md:22-27` lặp quy tắc và giữ nội dung kênh VN bằng tiếng Việt. Phần thử Telegram chưa có bản ghi — xem checklist bên dưới. |
| 2 | `scripts/test-verify-hermes.sh` đạt | **MET** (đã tick) | PR #383 ghi 30/30 ca đạt với sed POSIX; CI Linux đạt; xác nhận lại không chạy trên macOS vì `sed -i` BSD khác Linux. |
| 3 | Phối hợp T055 (#287): Ryan giữ SOUL và skill trong tuần, T055 rebase sau | **PARTIAL** | Ryan đã giữ `infra/hermes/SOUL.md` và `skills/truong-phong/` trong tuần (PR #383, `Refs: #373, #287`). T055 vẫn `status: inbox` trong `tasks/T055-gom-mot-topic-phong-marketing.md`; chưa có lần rebase nào của #287 sau PR #383. Không phải việc Giám đốc; cần Max/orchestrator rebase khi T055 mở lại. |
| 4 | 01b (sau 2 tuần): tiêu đề Kanban nhận cả tiền tố cũ và mới; callback nút, khóa DB, label GitHub không đổi; cụm tin duyệt có review thứ hai | **NOT MET — hoãn có chủ đích** | Task ghi rõ 01b làm sau 2 tuần ưu tiên view; chỉ đạo closeout giữ 01b deferred. Plan `plans/261118-0946-english-ui-skills-trends-schedule/phase-01-english-ui-bilingual-hermes.md` tách 01a/01b. |

## T073 — Skill copywriting và marketing (#375)

Hợp nhất: PR #388, merge `ce5f03c` ngày 18/11/2026.

| # | Tiêu chí | Kết luận | Bằng chứng |
|---|---|---|---|
| 1 | Mỗi `SKILL.md` dưới 120 dòng; không thêm công cụ; Hermes vẫn không đăng | **MET** (đã tick) | `skills/copywriting/SKILL.md` 94 dòng, `skills/marketing/SKILL.md` 97 dòng; chi tiết trong `references/`; không thêm tool; SOUL `infra/hermes/SOUL.md:37-38` "Never publish". |
| 2 | Mount chỉ đọc + `skills.external_dirs`; sửa `infra/hermes/config.example.yaml` sau khi PR của T078 merge | **MET** (đã tick) | `infra/docker-compose.yml` mount `..:/opt/skills/...:ro`; test `services/ops/test_compose_mounts.py:19-25,117`; `skills.external_dirs: [/opt/skills]` trong Server check `44563921862`. PR #388. |
| 3 | Server check `hermes` thấy 3 skill; Hermes viết 3 hook đúng định dạng Shorts | **PARTIAL — NEEDS DIRECTOR** | Nửa đầu đạt: Server check `44563921862` (19/11) liệt kê `copywriting`, `marketing`, `truong-phong` đều `external · local · enabled`, mount đọc-only và 9 tool ops MCP. Nửa sau chưa có bản ghi: PR #388 ghi "Sau deploy: hỏi Hermes viết 3 hook"; chưa thấy kết quả trong repo/Issue. |

## Việc Giám đốc làm

### 1. T067 — bật dashboard để xem một video đi trọn luồng

Trên máy deploy (theo `plans/261117-1104-hermes-kanban-monitoring/phase-03-enable-dashboard.md`):

1. Trong `~/marketing-deploy/shared/settings.env` đặt `HERMES_DASHBOARD=1`; thêm `dashboard` (và
   `kanban` nếu chưa có) vào `COMPOSE_PROFILES`; đặt `KANBAN_MIRROR_ENABLED=true`;
   `HERMES_DASHBOARD_BIND_IP` là IP Tailscale của máy; điền `HERMES_DASHBOARD_ALLOWED_IP_1` là IP
   Tailscale của anh/chị.
2. Tạo `~/marketing-deploy/shared/secrets/dashboard.env` quyền `600` theo
   `infra/settings.env.example`.
3. Chạy Deploy (hoặc nhờ operator chạy), rồi mở `http://<IP-Tailscale>:9119`, chọn board **Phòng
   Marketing** và mở thẻ `vn-0214` (từng là `t_c783f622`, Issue #405) để xem dòng thời gian.
4. Kiểm thêm trên server: `hermes kanban --board phong-marketing runs` phải rỗng.

Tin Telegram gửi operator (nếu không tự làm):

> Anh bật dashboard Hermes qua Tailscale theo `phase-03-enable-dashboard.md` giúp em: `HERMES_DASHBOARD=1`, profile `dashboard,kanban`, IP Tailscale và `secrets/dashboard.env` quyền 600. Xong gửi em ảnh board Phòng Marketing có thẻ `vn-0214`.

### 2. T071 — thử song ngữ trên Telegram

Gửi trong topic `#duyệt` (hoặc topic Phòng Marketing) lần lượt:

> Chào em, hôm nay có gì cần anh duyệt?

> Hello, what needs my approval today?

Điều kiện đạt: câu tiếng Việt trả lời bằng tiếng Việt, xưng "em" và gọi "anh/chị"; câu tiếng Anh trả
lời bằng tiếng Anh, không trộn tiếng Việt. Nếu sai, gửi ảnh chụp cho coding agent kèm câu đã hỏi.

### 3. T073 — kiểm Hermes viết 3 hook

Gửi trong topic Phòng Marketing:

> Viết cho anh 3 hook cho thẻ "Người sống 18 năm trong sân bay", đúng định dạng Shorts, nói rõ hook 3 giây và lý do chọn từng hook.

Điều kiện đạt: đúng 3 hook, mỗi hook ≤ 4 giây khi đọc, bám đúng dữ kiện có nguồn trên thẻ, không
tự đăng và không tự duyệt. Gửi lại kết quả (hoặc ảnh chụp) cho coding agent.

### 4. Phối hợp T055 (không phải Telegram cho Hermes)

Nhắc Max/orchestrator rebase T055 (#287) trên `skills/truong-phong/` và `infra/hermes/SOUL.md` sau
tuần 19–25/11; hiện #287 còn `inbox`. Không chặn 01a.

## Ghi chú vận hành T058

T058 đã xong theo tiêu chí và đang **mặc định tắt** (`APPROVAL_DELEGATION_ENABLED` trống). Muốn dùng
thật: đặt repo variable `APPROVAL_DELEGATION_ENABLED=1`, tắt privacy mode của bot Ops (hoặc tin phải
nhắc bot), deploy, rồi thử một lần cấp và một lần thu hồi trong `#duyệt`. Đây là quyết định vận hành,
không phải tiêu chí còn thiếu.

## Kiểm tra đã chạy

- `PYTHONPATH=<repo>/scripts:<PyYAML user site 3.9> python3.13 -m unittest test_approvals test_ops_status test_reports test_dispatcher test_kanban_intake` — **771 test OK**.
- `PYTHONPATH=<PyYAML user site 3.9> python3.13 -m unittest test_mirror` — **46 test OK**.
- `python3.13 scripts/roadmap.py check` — **OK**.
- `python3 scripts/check_repo.py` — **OK**.
- `git diff --check` — **sạch**.
- Không chạy Docker, deploy hay lệnh nào lên server.
