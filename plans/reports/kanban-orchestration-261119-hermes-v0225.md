# Tắt điều phối Kanban của Hermes bằng config (v0.22.5)

## Bối cảnh

Quyết định D4 (2026-11-17) biến board "Phòng Marketing" thành bề mặt điều khiển: Giám đốc hoặc Hermes tạo thẻ, Giám đốc kéo sang Ready, còn Ops đọc board và làm việc. Hermes không được nhận, reclaim hay khởi chạy agent cho thẻ. Compose đã đặt `HERMES_KANBAN_DISPATCH_IN_GATEWAY=false`, nhưng pill trên đầu trang Kanban vẫn hiện "Orchestration: Auto" vì `infra/hermes/config.example.yaml` không có mục `kanban:`; Hermes dùng mặc định `auto_decompose: true`. Như vậy toàn bộ việc chặn điều phối đang phụ thuộc vào một biến môi trường duy nhất.

## (a) "Orchestration: Auto" nghĩa là gì và được đặt ở đâu

"Orchestration: Auto" là pill ở đầu trang Kanban, không phải thuộc tính của từng board. Mã dashboard đọc `settings.auto_decompose` rồi hiển thị `Orchestration: ` cộng `Auto` hoặc `Manual`; bấm vào pill sẽ gửi `PUT /orchestration` với `{auto_decompose: !autoOn}` và Hermes ghi giá trị đó vào `kanban.auto_decompose` trong `config.yaml`
([dist/index.js#L1909-L1935](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/plugins/kanban/dashboard/dist/index.js#L1909-L1935),
[plugin_api.py#L1634-L1694](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/plugins/kanban/dashboard/plugin_api.py#L1634-L1694)).
Auto nghĩa là mỗi tick, dispatcher trong gateway chạy decomposer LLM cho các thẻ đang ở Triage để sinh cây thẻ con; Manual nghĩa là thẻ nằm nguyên ở Triage cho tới khi người vận hành bấm Decompose hoặc chạy `hermes kanban decompose`
([kanban.md#L800-L836](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/website/docs/user-guide/features/kanban.md#L800-L836),
[kanban-tutorial.md#L25](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/website/docs/user-guide/features/kanban-tutorial.md#L25)).

Đây là cấu hình toàn cục trong `config.yaml`, không có khóa tương ứng trong `board.json`. Metadata của board v0.22.5 chỉ có `name`, `description`, `icon`, `color`, `default_workdir`, `project_id`, `archived`; không có trường orchestration hay dispatch
([kanban_db_boards.py#L38-L53](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/hermes_cli/kanban_db_boards.py#L38-L53)).
Vì vậy không thể đặt riêng cho `phong-marketing`; muốn pill hiện Manual thì phải đặt `kanban.auto_decompose: false` cho cả home.

## (b) `HERMES_KANBAN_DISPATCH_IN_GATEWAY=false` chặn được gì

Biến môi trường này chặn dispatcher nhúng trong gateway: `_kanban_dispatcher_boot` đọc biến trước khi đọc config, gặp `0/false/no/off` thì trả `None`, watcher kết thúc và không có tick nào chạy. Một dispatcher quét tất cả board trong cùng một tick, nên tắt nó là tắt cho mọi board
([kanban_watchers.py#L214-L234](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/gateway/kanban_watchers.py#L214-L234)).
Tài liệu biến môi trường cũng ghi rõ đây là runtime override của `kanban.dispatch_in_gateway`, dùng khi muốn một tiến trình dispatcher riêng sở hữu board
([environment-variables.md#L133](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/website/docs/reference/environment-variables.md#L133)).
Vì gateway là nơi duy nhất chạy dispatcher nhúng, biến này đủ để chặn claim, reclaim và spawn trong luồng bình thường.

Tuy nhiên biến này không chặn mọi đường dispatch. Nút "Nudge dispatcher" trên dashboard gọi thẳng `POST /dispatch` và `dispatch_once` mà không kiểm tra `dispatch_in_gateway`
([plugin_api.py#L1269-L1275](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/plugins/kanban/dashboard/plugin_api.py#L1269-L1275));
lệnh `hermes kanban dispatch` bên ngoài cũng vậy. Vì thế cần thêm chốt chặn ở tầng claim: `kanban.dispatch_profiles: []` là fail-closed, home này không nhận thẻ cho bất kỳ assignee nào. Hàm `_profile_exists_fn` áp allowlist này cho cả lane ready và review, mọi đường dispatch đều đi qua đó, và config đọc lỗi cũng trả về allowlist rỗng thay vì mở rộng quyền
([kanban_db_dispatch.py#L1700-L1769](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/hermes_cli/kanban_db_dispatch.py#L1700-L1769),
[kanban_db_dispatch.py#L2390](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/hermes_cli/kanban_db_dispatch.py#L2390)).
Riêng lane review còn có công tắc độc lập `kanban.review_dispatch`; đặt `false` để dispatcher không tự mở review
([kanban_db_dispatch.py#L1822-L1830](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/hermes_cli/kanban_db_dispatch.py#L1822-L1830)).

Cần phân biệt: `auto_decompose` chỉ chạy bên trong tick của dispatcher, nên khi dispatcher đã tắt thì nó cũng không chạy. Nhưng pill vẫn đọc config và hiện Auto vì mặc định là `true`, tạo cảm giác hệ thống vẫn điều phối. Đặt `auto_decompose: false` vừa sửa đúng hiển thị, vừa là lớp chặn thứ hai nếu ai đó bật lại dispatcher.

## (c) Các khóa config tắt dispatch/orchestration

Trong `config.yaml`, dưới mục `kanban:` toàn cục
([config_defaults.py#L1907-L1958](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/hermes_cli/config_defaults.py#L1907-L1958),
[kanban.md#L320-L338](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/website/docs/user-guide/features/kanban.md#L320-L338)):

- `dispatch_in_gateway: false` — không chạy dispatcher nhúng trong gateway.
- `review_dispatch: false` — không tự claim và spawn profile cho cột review.
- `auto_decompose: false` — pill chuyển sang Manual, không chạy decomposer LLM cho thẻ Triage.
- `dispatch_profiles: []` — fail-closed, không claim thẻ cho bất kỳ assignee nào kể cả khi dispatcher bị bật lại hoặc chạy từ CLI/dashboard.

Không có khóa per-board trong v0.22.5. `board.json` chỉ là metadata hiển thị, nên mọi thứ phải đặt ở cấp home.

## Thay đổi trong repo

`infra/hermes/config.example.yaml` có thêm mục `kanban:` với bốn khóa trên và comment giải thích; biến `HERMES_KANBAN_DISPATCH_IN_GATEWAY=false` trong compose vẫn giữ nguyên. `scripts/hermes_policy.py` đọc thêm mục `kanban` và kiểm hai nhóm: dispatcher (gateway và review) phải tắt, đồng thời orchestration phải tắt và `dispatch_profiles` phải rỗng. `scripts/test_hermes_policy.py` thêm các ca cho config bật, thiếu khóa, thiếu cả mục `kanban`, `dispatch_profiles` khác rỗng và dạng block list. Vì đầu ra của policy tăng từ ba lên năm dòng, `scripts/test-verify-hermes.sh` được cập nhật số dòng đạt mong đợi (12→14, 19→21, 10→12); không đổi logic kiểm tra.

## Giới hạn còn lại

`kanban.auto_subscribe_on_create` (mặc định `true`) vẫn có thể đánh thức phiên đã tạo thẻ khi thẻ kết thúc; đây là cơ chế thông báo, không phải dispatch hay spawn worker, và không nằm trong phạm vi thay đổi lần này. Nếu sau này muốn Hermes hoàn toàn thụ động với kết quả thẻ thì có thể đặt `auto_subscribe_on_create: false` và `notify_in_gateway: false`, nhưng phải cân nhắc vì nó ảnh hưởng luồng thông báo chứ không chỉ điều phối. Ngoài ra, người có quyền sửa `config.yaml` và bỏ biến môi trường vẫn có thể bật lại dispatcher; các khóa trên chỉ là defence in depth, không thay thế kiểm soát quyền ghi config.

## Kiểm tra đã chạy

Đã chạy `python3 -m unittest discover -s scripts -p 'test_hermes_policy.py'` (21 test đạt), `python3 scripts/hermes_policy.py --config infra/hermes/config.example.yaml` (5 dòng OK, mã thoát 0), `python3 scripts/check_repo.py` (đạt), `bash scripts/test-verify-hermes.sh` (30 ca đạt), `bash -n scripts/test-verify-hermes.sh` và `git diff --check` (sạch). Không chạy Docker hay deploy.
