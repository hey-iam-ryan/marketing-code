---
title: "Giao diện tiếng Anh, skill marketing cho Hermes, trend toàn cầu và lịch đăng theo giờ"
description: "Tám quyết định Giám đốc chốt ngày 2026-11-18 (AI Director tạm bỏ); ưu tiên tăng view, chia việc 1 tuần cho 4 người"
status: in-progress
priority: P1
effort: "~1 ngày nghiên cứu (00, 00b), ~4 ngày code, 2 việc nghiên cứu giao Hậu"
tags: [i18n, prompts, hermes-skills, trends, scheduling, tiktok, x]
created: 2026-11-18
---

# Giao diện tiếng Anh, skill marketing, trend toàn cầu, lịch đăng

## Quyết định của Giám đốc (2026-11-18)

1. **Giao diện chuyển sang tiếng Anh.** Hermes nhận và trả lời tiếng Việt hoặc tiếng Anh theo ngôn ngữ người nhắn.
   Prompt gửi cho model làm video viết bằng tiếng Anh vì chính xác hơn. Lời kể, giọng đọc và caption của kênh
   B52 Blast **vẫn là tiếng Việt** vì hệ thống TTS đang dùng giọng Việt.
2. **AI Director tạm bỏ.**
3. **MCP TikTok** giao Hậu (`tranhau2005`) nghiên cứu.
4. **Skill marketing và copywriting** cho Hermes, dùng `ak-copywriting` và nhóm skill marketing của AgentKit làm
   tài liệu tham khảo (viết lại qua playbook ở phase 00b, không chép nguyên văn).
5. **Bắt trend tốt hơn**, không chỉ ở Việt Nam.
6. **Nghiên cứu và dựng nền tảng X** giao Hậu.
7. **Lịch đăng theo giờ** dựa trên nghiên cứu khung giờ dễ viral.
8. **Tab Pipeline trên dashboard Hermes** (chốt giao diện 2026-11-18): giao diện build trên Hermes **toàn bộ bằng
   tiếng Anh**, nằm trong nhóm Plugins dưới Kanban, có Flow, Steps, UML, Timeline, Checks, Audit; chỉ đọc.

## Bản xem trước
- Tổng quan plan: https://claude.ai/artifact/WHVV2L6xEvR2Ty5KrR1jB9
- Tab Pipeline (đã chốt, tiếng Anh, theo giao diện Hermes): https://claude.ai/artifact/51ESqEJ1U52j86THsuZWUN

## Hiện trạng đã kiểm (không đoán)

| Hạng mục | Bằng chứng | Hệ quả cho plan |
|---|---|---|
| Chuỗi giao diện | Khoảng 1.700 chuỗi tiếng Việt viết cứng trong `services/ops`, nhiều nhất ở `approvals.py` (~420) và `dispatcher.py` (~310). `kanban-mirror/mirror.py` có ~180 chuỗi | Đổi theo từng cụm file và sửa test cùng PR. Tin duyệt làm sau cùng vì rủi ro cao nhất |
| Hermes | `infra/hermes/SOUL.md:13` ghi "Viết tiếng Việt". Skill `truong-phong` có ~630 dòng tiếng Việt | Viết lại bằng tiếng Anh, thêm quy tắc "trả lời theo ngôn ngữ người nhắn" |
| Prompt làm video | `WRITER_SYSTEM_PROMPT_TEMPLATE` (`content/text_pipeline.py:131`), `CAPTION_SYSTEM_PROMPT` (`content/captions.py:95`), `MOTION_*` (`content/motion.py:543,612`), `render_director.py:141`. Còn có prompt trong `frame_review.py`, `scoring.py`, `analyst/proposals.py` | Chuyển sang tiếng Anh, giữ một câu ràng buộc bắt buộc đầu ra tiếng Việt |
| Trend | `content/trends.py` đã lấy trend **toàn cầu**: YouTube mostPopular, Google Trends RSS, Reddit và RSS báo. `STORY_TREND_REGIONS=US,GB,VN,IN,JP,KR` đang bật trong `infra/settings.env.example:275-281` | Không viết lại từ đầu. Đo chất lượng thật trên server trước, sau đó mới thêm nguồn hoặc nước |
| Skill Hermes | Compose chỉ mount `skills/truong-phong` chỉ đọc (`infra/docker-compose.yml:108`). Toolset hiện có: skills, todo, mcp-github, mcp-ops, kanban | Skill mới cần thêm mount, `skills.external_dirs` và test mount |
| Copy của video | Copy thật do prompt của Ops viết, không phải Hermes | Skill cho Hermes giúp brainstorm và tạo thẻ. Quy tắc hook/CTA cô đọng phải đưa vào prompt writer/caption mới tác động tới video |
| Số video đã làm | Tổng cộng 15 Issue `loai:noi-dung`; 6 thẻ ở `tt:xong`, 3 ở `tt:bi-chan` (kiểm 2026-11-18) | Mẫu rất nhỏ. Chỉ số "tăng 10%" phải tính theo từng video với số video tối thiểu, và số lượng video đều đặn cũng là đòn bẩy view |
| Số liệu Shorts | Analyst thu views, `averageViewPercentage`, `averageViewDuration`. "Viewed vs swiped away" chỉ thấy trong YouTube Studio, chưa thấy nguồn xác nhận có trong Analytics API | Phase 00 ghi chỉ số này tay từ Studio mỗi tuần, không xây code cho nó |
| A/B tiêu đề | "Test & compare" của YouTube không áp dụng cho Shorts (theo các nguồn thứ cấp) | Tiêu đề chỉ so bằng chấm mù ở phase 02 |
| Lịch đăng | `youtube_channel.py` chỉ đặt `privacyStatus`, chưa có `publishAt`. Facebook Page chưa hẹn giờ. D13 để Postiz cho sau Phase 4 | Dùng hẹn giờ có sẵn của nền tảng (YouTube `status.publishAt`, Facebook `scheduled_publish_time`). Không dựng hàng đợi riêng |

## Mục tiêu ưu tiên (Giám đốc chốt 2026-11-18): video nhiều view hơn

Trong 2 tuần tới, ưu tiên những việc tác động trực tiếp tới lượt xem và tỉ lệ xem hết: hook/copy, trend, giờ đăng.
Giao diện tiếng Anh làm phần nhẹ trước, phần nặng (tin Ops, tin duyệt) để sau. Mọi thay đổi đo so với số liệu nền.

## Các phase (theo thứ tự làm)

| # | Phase | Nhân viên AI thay đổi | Rủi ro | Phụ thuộc |
|---|---|---|---|---|
| 00 | [Số liệu nền trước khi đổi](phase-00-baseline-metrics.md) | Analyst, kanban-mirror | Thấp | — |
| 00c | [Gỡ thẻ đang bị chặn](phase-00c-unblock-cards.md) | Dispatcher (thẻ chạy lại) | Thấp | — |
| 00b | [Hook playbook từ Shorts viral cùng ngách](phase-00b-hook-playbook.md) | (nghiên cứu, chưa đổi server) | Thấp | — |
| 02 | [Prompt tiếng Anh, đầu ra tiếng Việt, hook/tiêu đề tốt hơn](phase-02-english-prompts-vietnamese-output.md) | Copywriter, Motion Designer, Kiểm frame, Đạo diễn dựng, Hermes | Cao (chất lượng nội dung) | 00, 00b |
| 03 | [Skill marketing + copywriting cho Hermes](phase-03-hermes-marketing-copywriting-skills.md) | Hermes | Trung bình | 00b, 02 |
| 04 | [Trend toàn cầu: đo rồi mở rộng](phase-04-global-trend-capture.md) | Trend Scout/Planner, Analyst | Thấp–trung bình | 00 |
| 05 | [Lịch đăng theo giờ (bản nhỏ)](phase-05-scheduled-publishing.md) | Publisher | Cao (luồng đăng) | 02 |
| 07 | [Tab Pipeline trên dashboard Hermes (tiếng Anh)](phase-07-hermes-pipeline-tab.md) | Dispatcher, Video Factory (ghi thêm nhật ký bước); dashboard Hermes | Trung bình | 00 |
| 01 | [Giao diện tiếng Anh + Hermes song ngữ](phase-01-english-ui-bilingual-hermes.md) | Hermes, Ops, kanban-mirror | Phần nhẹ thấp, tin duyệt cao | — |
| 06 | [Việc của Hậu: TikTok, X](phase-06-hau-tiktok-x-research.md) | (Hậu nghiên cứu) | Thấp (nghiên cứu) | — |

Song song được: 00c, 00, 00b làm ngay, độc lập; 02 với 04 (khác file); phần nhẹ của 01 (SOUL và skill Hermes) chen vào bất cứ lúc nào.
Phần nặng của 01 (tin Ops, tin duyệt) làm sau 2 tuần ưu tiên view. 07 chạy song song với 02 (khác file): bước
probe và phần ghi nhật ký bước của Ops làm trước, giao diện sau. 06 giao Hậu khi bắt đầu triển khai.

## Nhân viên AI trên Hermes (server)

Plan này thay đổi đội nhân viên AI chạy trên server, do Hermes điều hành qua Telegram và board Kanban
**Phòng Marketing**. Cách viết code và review (PR, CI, Deploy) theo `AGENTS.md`, không nằm trong plan này.

| Nhân viên | Chạy ở đâu | Model chọn qua | Phase thay đổi |
|---|---|---|---|
| **Hermes** · Trưởng phòng | Container Hermes, profile `default`, bot Telegram duy nhất | `HERMES_INFERENCE_MODEL` | 01 (song ngữ), 03 (skill copywriting, marketing), 02 (gọi `revise_script`) |
| **Copywriter** · viết kịch bản, caption | Ops | `TEXT_LLM_PROVIDER` | 00b (playbook), 02 (prompt tiếng Anh, hook, `revise_script`) |
| **Motion Designer** | Ops | `MOTION_LLM_PROVIDER` | 02 (prompt tiếng Anh) |
| **Kiểm frame** | Ops | `FRAME_REVIEW_LLM_PROVIDER` | 02 (prompt tiếng Anh) |
| **Đạo diễn dựng** | Ops | `RENDER_DIRECTOR_LLM_PROVIDER` | 02 (prompt tiếng Anh) |
| **Trend Scout / Planner** | Ops | code, không gọi model | 04 (đo nguồn, thêm nước, đề xuất từ bình luận) |
| **Analyst** | Ops | code | 00 (số liệu nền, view lên Kanban), 04 (bình luận) |
| **Publisher** | Ops | code | 05 (hẹn giờ `publishAt`) |
| **Dispatcher + kanban-mirror** | Ops, mirror | code | 00 (thẻ ghim view), 01 (tiêu đề tiếng Anh), 07 (nhật ký bước con, kết quả cổng) |
| **Dashboard Hermes** | Container Hermes | — | 07 (tab Pipeline tiếng Anh, chỉ đọc) |

Mọi vai dùng model qua một `OPENCODE_API_KEY` hoặc OpenRouter; đổi model của một vai chỉ cần sửa một biến.

**Giao việc cho từng nhân viên qua Hermes:** dùng công cụ `mcp-ops` thay cho profile. Phase 02 thêm
`revise_script(content_id, note)`: Giám đốc nhắn Hermes "bảo Copywriter viết lại hook thẻ #346", Hermes gọi công
cụ, Ops chạy lại vai Copywriter bằng code, kết quả qua Brand Guard và gửi nút duyệt như cũ.

**Không tách Hermes thành nhiều profile trong đợt này** (trang Profiles chỉ có `default`). Mỗi profile là agent
riêng có cấu hình, bộ nhớ, skill riêng, và chạy gateway cần **bot Telegram riêng** (trái D3: chỉ một bot là
Hermes); profile không có terminal/file/code_execution nên không gọi được Video Factory; tốn thêm hạn mức model
free; và chỉ có ích khi bật bộ điều phối Kanban của Hermes, đã tắt theo quyết định 17/11.

## Skill AgentKit dùng ở từng phase

Skill AgentKit chỉ dùng khi lập kế hoạch và nghiên cứu, không cài lên Hermes. Nhiều skill ghi
`license: Proprietary` (ví dụ `ak-copywriting`), nên **không chép nguyên văn vào repo**: mọi quy tắc đưa vào
prompt hoặc skill Hermes được viết lại bằng lời của dự án.

| Phase | Skill (dùng lúc lập kế hoạch, không chạy trên server) | Dùng để |
|---|---|---|
| 00 | `ak-analytics` | Định nghĩa KPI và mẫu báo cáo nền |
| 00b | `ak-marketing-research`, `ak-competitor`, `ak-youtube`, `ak-marketing-psychology` | Chọn kênh cùng ngách, đọc transcript và bình luận, gắn mẫu hook vào cơ chế tâm lý |
| 02 | `ak-copywriting`, `ak-ab-test-setup` | Công thức tiêu đề/caption; thiết kế bài chấm mù |
| 03 | Playbook của 00b | Nguồn nội dung cho skill Hermes |
| 05 | `ak-ab-test-setup`, `ak-predict`, `ak-scenario` | Thiết kế thử khung giờ; soi rủi ro và sinh ca biên thành test trước khi code |
| Sau 2 tuần | `ak-creativity`, `ak-motion-video`, `ak-elevenlabs` | Brief phong cách hình ảnh cho Video Factory; giọng bản xứ cho kênh EN |

Không dùng: `ak-video` (dựng bằng Veo trả phí, trái hướng chi phí 0 và kiểm soát từng cảnh), `ak-marketing-ideas`
(thiên về SaaS), lệnh `ak content` (đăng bài vượt qua Publisher, trái quy định repo).

**Đòn bẩy view dễ bị bỏ sót: số lượng video.** Kênh mới có ít video; thuật toán Shorts cần đăng đều để thử
nội dung với người xem. Mục tiêu đi kèm trong 2 tuần: đăng đều 1 video/ngày, dựa trên các task chạy thật đang
có (T036 3 Shorts E2E, T019 tuần chạy thử). Plan này không làm thay các task đó, nhưng số liệu chỉ có ý nghĩa
khi đủ video.

**Đổi lịch ưu tiên khi:** số liệu nền cho thấy tỉ lệ xem hết tốt nhưng ít lượt hiển thị. Khi đó đưa 04 và 05 lên
trước 02.

## Rà soát lần cuối (2026-11-18): chỗ trùng và xung đột với việc đang mở

| Việc đang mở | Liên quan | Xử lý trong plan |
|---|---|---|
| T059 / #290 (Ryan) Nguồn xu hướng toàn cầu, `tt:cho-duyet`, còn thiếu "chạy thật `stories --limit 10 --top 5` trên server" | Phase 04 | Bước đo của phase 04 chạy đúng lệnh đó và đóng tiêu chí cuối của T059; phase 04 chỉ mở rộng sau khi T059 xong. Không tạo việc trùng |
| T055 / #287 (Max) Gom một topic, sửa `skills/truong-phong/` và `infra/hermes/SOUL.md` | Phase 01a, 02 (`revise_script` thêm hướng dẫn skill), 03 | Cùng file: một người giữ SOUL và skill trong tuần này (Ryan), làm tuần tự; T055 rebase sau hoặc gộp phần skill vào PR của Ryan. Thống nhất với Max trước khi bắt đầu |
| T023 / #31 (Vuong) Analyst và vòng tự học | Phase 00 (số liệu nền, view lên Kanban), 04 bước 3 (bình luận) | Giao Vuong, người đang giữ Analyst, để tránh hai người sửa `services/ops/analyst` |
| T057 / #288 (Vuong) Bot riêng cho từng nhân viên, chỉ gửi tin | Quyết định không tách profile Hermes | Không mâu thuẫn: bot của T057 chỉ gửi, không đọc hay duyệt; Hermes vẫn là bot duy nhất nhận lệnh. Để ngoài tuần này |
| T036 / #90, T019 / #89 (Max, Ryan) Chạy thật E2E | Đòn bẩy "1 video/ngày", phase 05 | Phase 05 không đổi luồng duyệt; video chạy thật trong tuần dùng luôn prompt mới sau khi 02 merge |

## Ranh giới file trong tuần (tránh conflict)

Mỗi file chỉ một người sửa trong tuần này. Ai cần chạm file của người khác thì làm sau khi PR kia merge, hoặc nhờ
chủ file thêm.

| File / thư mục | Chủ trong tuần | Ghi chú |
|---|---|---|
| `infra/hermes/SOUL.md`, `skills/truong-phong/`, `skills/copywriting/`, `skills/marketing/` | Ryan | T055 (Max) rebase sau |
| `services/ops/content/` (hằng số prompt, `text_pipeline.py`, `captions.py`, `motion.py`, `render_director.py`, `frame_review.py`, `scoring.py`), ghi `prompt_version` vào manifest gói ở bước dựng gói | Ryan | Không sửa `package.py` |
| `services/ops/mcp_server.py`, `services/ops/script_drafts.py` (`revise_script`) | Ryan | `revise_script` dùng lại đường gửi nháp hiện có, **không** sửa `approvals.py` |
| `services/ops/dispatcher.py` (feed bước con, kết quả cổng, hash) | Max | Nếu 00c cần sửa cổng trong file này thì nhờ Max hoặc làm sau PR của Max |
| `infra/hermes/plugins/marketing-pipeline/`, mount mới trong `infra/docker-compose.yml`, `plugins.enabled` trong `infra/hermes/config.example.yaml` | Max | Ryan sửa `config.example.yaml` (skill mới, phase 03) **sau** khi PR 07 merge |
| `services/ops/approvals.py`, `youtube_channel.py`, `ops_queue.py`, `runner.py`, `package.py` (luồng đăng, `publishAt`) | Max | Phase 05 |
| `services/ops/analyst/` (kể cả prompt `proposals.py`), `services/ops/reports.py` (thẻ nút thắt), `services/kanban-mirror/mirror.py` | Vuong | Prompt `proposals.py` sang tiếng Anh do Vuong làm, không nằm trong PR 02 |
| `services/ops/content/trends.py`, `services/ops/planner/` | Vuong | Phase 04 |
| `scripts/server-*-check.sh`, `.github/workflows/server-check.yml` | Hậu | Probe 07 (`hermes-kanban`), đo trend 04 (`trends`) |
| `docs/requirements.md` (mục TikTok, X), `plans/reports/` của 06 | Hậu | |

**Hợp đồng giữa hai người:** `prompt_version` (Ryan ghi vào manifest gói) là trường Analyst (Vuong) đọc để tách
nhóm; tên trường và vị trí chốt trong PR 02, Vuong đọc theo đúng tên đó.

## Chia việc 1 tuần (Thứ Năm 19/11 – Thứ Tư 25/11)

**Kịp trong 1 tuần:** phần code và nghiên cứu của 00c, 00, 00b, 02, 03, 04, 07, 01a, 06 (báo cáo), và 05 nếu review
2 lớp xong trước Thứ Ba. **Không kịp và không nên ép:** phần nặng 01b (đã hẹn sau 2 tuần) và **kết quả đo view**
(cần ≥10 video mỗi nhóm, khoảng 2 tuần đăng đều). Tuần này đo được "đã giao", chưa đo được "đã tăng view".

| Người (GitHub) | Phase | Vì sao |
|---|---|---|
| **Ryan** `hey-iam-ryan` (Giám đốc; code qua orchestrator Claude + OpenCode) | 00c, 00b, 02 (prompt + `revise_script`), 03, 01a (SOUL + skill) | Giữ toàn bộ SOUL/skill và prompt để không xung đột; tự xem 30 video và chấm mù |
| **Max** `devops-king-max` | 07 (feed bước con, plugin, mount), 05 (publishAt) | Mạnh infra/deploy và đang chạy E2E (#89, #90) |
| **Vuong** `vuongnguyen-se` | 00 (số liệu nền, 3 dòng view trên Kanban), 04 (đo trend, đóng T059, thêm nguồn, đề xuất từ bình luận) | Đang giữ Analyst (T023) |
| **Hậu** `tranhau2005` | 06 (T076 TikTok, T077 X), chạy Server check cho probe của 07 và đo trend của 04 | Người vận hành server; việc nghiên cứu đã giao từ trước |

| Ngày | Ryan | Max | Vuong | Hậu |
|---|---|---|---|---|
| T5 19/11 | 00c gỡ thẻ chặn; bắt đầu 00b (xem video) | 07 probe (chỉ đọc) + thiết kế schema feed | 00 số liệu nền | Chạy probe 07, kiểm "Orchestration: Auto"; mở T076/T077 |
| T6 20/11 | 00b viết playbook → Giám đốc duyệt | 07 Ops ghi bước con, kết quả cổng, hash (TDD) | 04 đo trend + chạy `stories` thật (đóng T059) | T076 nghiên cứu |
| T7 21/11 | 02 PR đổi prompt + quy tắc hook | 07 `plugin_api.py` + test | 00 3 dòng view trên thẻ ghim | T077 nghiên cứu |
| CN 22/11 | 02 A/B dry-run 5 brief, chấm mù | 07 `dist/index.js` theo bản xem trước | 04 thêm nước/nguồn theo số đo | Nháp báo cáo T076 |
| T2 23/11 | 02 merge; `revise_script` PR; 01a | 05 thiết kế + test ca biên (sau khi 02 merge) | 04 đề xuất thẻ từ bình luận | Nháp báo cáo T077 |
| T3 24/11 | 03 skill copywriting/marketing (sửa `config.example.yaml` sau khi PR 07 merge buổi sáng) | 07 merge + deploy buổi sáng; 05 PR, review 2 lớp | Review chéo PR của Max | PR tài liệu T076/T077 |
| T4 25/11 | Dự phòng; chạy thật 1 video bằng prompt mới | 05 merge nếu đạt; chạy thật hẹn giờ 20 phút | Báo cáo tuần đầu (mốc so sánh) | Server check sau deploy |

**Điều kiện để kịp:** mỗi PR nhỏ, review trong 24 giờ; Giám đốc dành khoảng 2 giờ (xem 30 video, duyệt playbook,
chấm mù 5 cặp); không deploy cuối tuần nếu không có người trực. Nếu trượt, cắt theo thứ tự: 05 sang tuần sau →
03 rút gọn còn copywriting → 04 bước 3 sang tuần sau. Không cắt 00, 00b, 02.

## Task (Giám đốc cho chia việc ngày 2026-11-18; file trong `tasks/`, Issue do `roadmap-sync` tạo khi merge)

| Task | Phase | Stream |
|---|---|---|
| T071 Giao diện tiếng Anh: 01a (SOUL + skill, Hermes song ngữ) tuần này · Ryan; 01b (tiêu đề Kanban, tin Ops, báo cáo, tin duyệt) sau 2 tuần | 01 | S3 |
| T072 Prompt làm video bằng tiếng Anh, đầu ra tiếng Việt, `revise_script` · Ryan | 02 | S2 |
| T073 Skill marketing và copywriting cho Hermes · Ryan | 03 | S1 |
| T074 Mở rộng nguồn trend sau khi T059 xong, đề xuất từ bình luận · Vuong | 04 | S2 |
| T075 Lịch đăng theo giờ (YouTube publishAt, bản nhỏ) · Max | 05 | S3 |
| T076 Nghiên cứu MCP TikTok và đăng hỗ trợ (Hậu) | 06 | S3 |
| T077 Nghiên cứu chính sách X và dựng Publisher X (Hậu) | 06 | S4 |
| T078 Tab Pipeline trên dashboard Hermes (Flow, Steps, UML, Timeline, Checks, Audit) · Max | 07 | S3 |
| T079 Số liệu nền và view trên thẻ ghim Kanban · Vuong | 00 | S2 |

00c và 00b là việc của Giám đốc/orchestrator, không cần task riêng; kết quả ghi vào `plans/reports/`.

## Tiêu chí hoàn thành chung

- Có báo cáo số liệu nền. Sau khi có ít nhất 10 video làm bằng prompt mới, tỉ lệ xem trung bình của nhóm mới cao
  hơn nhóm cũ ít nhất 10%, và views 48 giờ trung vị tăng. Chưa đủ 10 video thì báo "chưa đủ mẫu", không kết luận.
- 3 thẻ đang bị chặn (#343, #270, #281) được gỡ hoặc đóng có lý do.
- Thẻ "📊 Nút thắt 7 ngày" có thêm 3 dòng view; Analyst đề xuất thẻ từ bình luận của kênh mỗi tuần.
- Giám đốc nhắn Hermes góp ý hook cho một thẻ và nhận lại kịch bản sửa kèm nút duyệt (công cụ `revise_script`).
- Dashboard Hermes có tab **Pipeline** bằng tiếng Anh, 6 tab chi tiết (Flow, Steps, UML, Timeline, Checks,
  Audit), chỉ đọc, khớp trạng thái thật của Dispatcher.
- Mỗi video ghi được phiên bản prompt (`prompt_version`) để Analyst so theo nhóm.
- SOUL và skill Hermes bằng tiếng Anh; Hermes trả lời đúng ngôn ngữ người nhắn. Tiêu đề Kanban, tin Ops, báo cáo
  và tin duyệt tiếng Anh là mốc sau 2 tuần (01b).
- Một video chạy thật từ thẻ tới gói: prompt tiếng Anh, lời kể và caption tiếng Việt, qua Brand Guard và QA như trước.
- Hermes có 2 skill mới, được nạp (thấy trong danh sách skill), và vẫn không có công cụ đăng.
- Báo cáo trend cho thấy tỉ lệ ứng viên theo từng nguồn và nước. Có ít nhất một thay đổi nguồn dựa trên số đo.
- Video YouTube đã duyệt được hẹn giờ qua `publishAt` đúng khung giờ cấu hình. Hủy thẻ trước giờ đăng thì video
  không lên.
- T071–T079 có file trong `tasks/`, Issue giao đúng người theo bảng chia việc.

## Ngoài phạm vi

- AI Director.
- Đổi giọng đọc hoặc ngôn ngữ video sang tiếng Anh (kênh EN là việc sau).
- Công tắc song ngữ cho giao diện (`UI_LANGUAGE`). Giám đốc chọn tiếng Anh "trước mắt"; chỉ thêm khi có nhu cầu thật.
- Tải hoặc cào dữ liệu TikTok/X (`docs/design-phong-marketing-ai.md` cấm tải tự động từ YouTube, TikTok, Facebook, X).
- Postiz và hàng đợi đăng riêng.
- Series hay phân đoạn định kỳ (ví dụ "Lừa đảo của tuần"): là quyết định nội dung trong Channel Bible, xem lại
  sau khi có playbook 00b.
- Tách Hermes thành nhiều profile (mỗi nhân viên một profile) và bật bộ điều phối Kanban của Hermes. Lý do:
  trùng dây chuyền Ops đang chạy bằng code; trái `AGENTS.md` ("việc định kỳ thuộc code") và quyết định 17/11
  (`HERMES_KANBAN_DISPATCH_IN_GATEWAY=false`); profile Hermes không có terminal/file/code_execution nên không gọi
  được Video Factory; tốn thêm hạn mức model free; mỗi gateway cần bot riêng (trái D3). Chỉ xem lại khi có việc
  cần agent tự quyết nhiều bước mà code không làm được, và khi đó tách đúng một profile, không mở gateway.
- Trong đợt này: `web` toolset cho Hermes (thêm đường prompt injection mà không thêm dữ liệu tốt hơn pipeline
  trend bằng code), hẹn giờ Facebook, nút "Đổi giờ", tự đổi khung giờ theo Analyst.
- Chép nguyên văn nội dung skill AgentKit (`license: Proprietary`).

## Câu hỏi còn mở

1. ~~Có được chép nội dung skill AgentKit vào repo không?~~ Đã xử lý: skill ghi `Proprietary`, nên viết lại bằng lời của dự án qua playbook ở phase 00b.
2. ~~Báo cáo sáng và narrator sang tiếng Anh?~~ Đã chốt: có, gộp vào phần nặng của phase 01 (sau 2 tuần). Riêng
   mục số liệu view mới trong báo cáo viết tiếng Anh ngay từ đầu.
3. ~~Nhắm khán giả Việt ở Mỹ?~~ Đã chốt: chưa. Chỉ thêm khung giờ tối nước Mỹ (khoảng 8–9 giờ sáng giờ VN) khi sau
   10 video theo giờ VN, Analyst thấy trên 15% view đến từ Mỹ.
4. ~~Analytics API có trả "viewed vs swiped away" không?~~ Chưa thấy nguồn xác nhận; phase 00 ghi tay từ Studio.
   Nếu tham chiếu API chính thức có chỉ số này thì chuyển sang Analyst.
5. ~~VidCap có miễn phí không?~~ Cần `VIDCAP_API_KEY` trả phí (`ak-youtube/scripts/vidcap.py:44`). Đã chốt: phase
   00b xem tay 30 video, chưa mua key; chỉ mua khi cần làm lại định kỳ.
6. ~~"Test & compare" cho Shorts?~~ Không áp dụng cho Shorts; tiêu đề so bằng chấm mù.
