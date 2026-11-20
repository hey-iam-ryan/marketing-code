# Chặn context phiên Telegram của Hermes phình vô hạn (v0.22.5)

## Bối cảnh

Phiên Telegram bắt đầu 2026-11-05 ("Get today weather") vẫn đang được dùng: 268.774 / 1.000.000 token
context, 51,8 triệu token đã tính phí. Mỗi tin nhắn của Giám đốc gửi lại toàn bộ context này, làm cạn
quota tuần OpenCode Go (deepseek-v4.1-flash bị rate-limit ~69 giờ) và fallback miễn phí trả HTTP 429.
Nguyên nhân: ngưỡng nén mặc định là 50% cửa sổ (500.000 token với model 1M), nên phiên 268K chưa từng
được nén, trong khi core v0.22.5 không có cơ chế tự reset phiên gateway theo thời gian.

## (a) Các khóa tồn tại trong v0.22.5

| Khóa | Ý nghĩa | Nguồn |
|---|---|---|
| `compression.threshold_tokens` | Trần token tuyệt đối; nén ở mức thấp hơn giữa ngưỡng tỷ lệ và trần này, bị kẹp theo cửa sổ model | `hermes_cli/config_defaults.py#L600-L607`, `agent/agent_init.py#L1536-L1540`, `agent/context_compressor.py#L2673-L2676` |
| `compression.idle_compact_after_seconds` | Nén trước khi trả lời nếu phiên vừa quay lại sau ≥ N giây im lặng; bỏ qua nếu context đã ≤ ngưỡng × `target_ratio` | `hermes_cli/config_defaults.py#L706-L710`, `agent/agent_init.py#L1549-L1551`, `agent/turn_context_compaction.py#L144-L185` |
| `compression.proactive_prune_tokens` | Dọn/summary kết quả tool cũ không gọi LLM khi context vượt N token, bảo vệ `protect_last_n` | `hermes_cli/config_defaults.py#L624-L629`, `agent/agent_init.py#L1564-L1565` |
| `compression.threshold` | Ngưỡng tỷ lệ (mặc định 0,50); model dưới 512K bị nâng sàn lên 0,75 | `hermes_cli/config_defaults.py#L600-L603`, `agent/context_compressor.py#L2762-L2766` |
| `agent.gateway_timeout` | Timeout một lượt khi agent hoàn toàn im lặng (mặc định 1800s), **không** tạo phiên mới | `hermes_cli/config_defaults.py#L86-L88` |

Tài liệu người dùng xác nhận cùng ngữ nghĩa: `website/docs/user-guide/configuration.md#L1067` (trần token),
`#L1069` (idle compaction), `#L1071` (proactive prune).

### Không có khóa tự reset phiên gateway

v0.22.5 **không** còn reset phiên gateway theo idle/daily trong core: `website/docs/user-guide/sessions.md#L1037-L1043`
ghi rõ phiên không reset sau thời gian im lặng hay mốc ngày, core bỏ qua `session_reset`, và chỉ `/new` hoặc
`/reset` mới tạo phiên mới. `website/docs/developer-guide/gateway-session-lifecycle.md#L298-L300` và `#L658`
cũng khẳng định thời gian không xoay phiên. Muốn reset theo giờ phải cài plugin
`hermes-session-reset-policy`; việc cài đặt nằm ngoài phạm vi lần này nên repo chỉ dùng các khóa `compression`
có sẵn để chặn chi phí, còn ranh giới phiên vẫn do Giám đốc chủ động bằng `/new`.

## (b) Giá trị đã chọn trong `infra/hermes/config.example.yaml`

```yaml
compression:
  threshold_tokens: 64000
  proactive_prune_tokens: 48000
```

- `threshold_tokens: 64000`: nén khi context vượt 64K thay vì chờ 500K. Với `tail_mode: lean`, đuôi giữ lại
  bị kẹp ở 10K–25K token (2,5% cửa sổ), nên sau nén context thường còn ~25–35K; trước lần nén kế tiếp cao
  nhất là 64K. Đây là trần chi phí mỗi lượt, không phụ thuộc model 1M.
- Không đặt `idle_compact_after_seconds`: review đối chiếu `gateway/run.py` thấy gateway đặt lại mốc hoạt động mỗi lượt trước khi xét nén, nên khóa này không có tác dụng với Telegram (ban đầu đặt 21600, đã gỡ)
  trước lượt trả lời đầu tiên, thay vì gửi lại nguyên lịch sử cũ. Bỏ qua khi context đã ≤ 12,8K
  (64.000 × `target_ratio` 0,20), nên phiên nhỏ không bị nén vô ích.
- `proactive_prune_tokens: 48000`: dọn kết quả tool cũ bằng đường tất định, không gọi LLM, sớm hơn 16K so với
  lần nén đầy đủ; đúng khuyến nghị trong tài liệu.

Không đổi `compression.threshold`, model/provider, auxiliary, skill hay SOUL.

## (c) Tác động chi phí

- Context mỗi lượt hiện tại: 268.774 token, gửi lại toàn bộ mỗi tin nhắn.
- Sau thay đổi: chu kỳ context bị chặn trên ở 64K, điển hình ~25–35K ngay sau nén. Giảm ít nhất ~4 lần
  (trường hợp xấu nhất ngay trước khi nén lại) và thường ~7–10 lần so với hiện tại.
- Chi phí phát sinh: mỗi lần nén có một lần gọi model tóm tắt (auxiliary compression) và phá prompt-cache
  của prefix; nhưng một lần tóm tắt rẻ hơn nhiều so với gửi lại 200K+ token ở mọi lượt. `proactive_prune_tokens`
  không gọi LLM nên càng rẻ.
- Con số tuyệt đối còn phụ thuộc giá/cache của provider; mục tiêu của thay đổi là chặn trần token, không
  phải tính hóa đơn chính xác.

## Thay đổi trong repo

- `infra/hermes/config.example.yaml`: thêm mục `compression:` với ba khóa trên, kèm comment và link nguồn
  v0.22.5; không thêm khóa không tồn tại.
- `scripts/hermes_policy.py`: đọc thêm mục `compression` và kiểm ba nhóm: `threshold_tokens` phải là số
  nguyên dương ≤ 200.000; `enabled` để trống hoặc `true` (không được tắt nén); `proactive_prune_tokens`
  phải là số nguyên dương ≤ 100.000 và nhỏ hơn `threshold_tokens`. Từ chối số trong nháy, `null`, float,
  hậu tố đơn vị và giá trị 0/âm. Các kiểm tra toolset/Kanban giữ nguyên.
- `scripts/test_hermes_policy.py`: thêm 10 ca (thiếu mục, thiếu khóa, giá trị sai/0/âm/quá trần, giá trị đúng
  ở trần, prune không đứng trước threshold); cập nhật số dòng đầu ra 5 → 8.
- `scripts/test-verify-hermes.sh`: cập nhật số dòng đạt mong đợi 14→17, 21→24, 12→15 vì policy in thêm ba dòng;
  không đổi logic kiểm tra.

## Giám đốc cần làm ngay

1. Gửi `/new` (hoặc `/new ten-phien`) một lần trong đúng chat/topic Telegram đang dùng. Việc này cắt ngay
   context 268K; không cần chờ deploy và không mất quyền ủy quyền đã cấp (quyền lưu ngoài phiên).
2. Nếu muốn giữ tóm tắt của mạch cũ thay vì bỏ hẳn, gửi `/compress` trước rồi `/new`; nhưng `/new` là cách
   rẻ và chắc chắn nhất.
3. Sau khi deploy/restart để nạp config mới (config mount chỉ đọc), các phiên mới tự nén ở 64K và tự nén
   lại sau 6 giờ im lặng. Từ nay nên `/new` khi kết thúc một việc hoặc mỗi ngày: v0.22.5 không tự tạo phiên
   mới theo thời gian, và memory chỉ được lưu/đúc kết khi phiên thực sự kết thúc.

## Giới hạn còn lại

- `idle_compact_after_seconds` chỉ nén, không tạo phiên mới; không chạy memory distillation. Muốn tự reset
  theo giờ cần plugin `hermes-session-reset-policy` (không cài trong lần này).
- Nén làm mất chi tiết giữa phiên (tóm tắt + đuôi gần nhất); các quyết định quan trọng vẫn nên nằm trong
  Issue/kanban/memory thay vì chỉ trong hội thoại.
- Policy chỉ kiểm file mẫu trong repo; người có quyền sửa config trên server vẫn có thể bỏ giới hạn. Verify
  trên server sẽ phát hiện nếu file mẫu bị sửa, nhưng không thay thế kiểm soát quyền ghi.

## Kiểm tra đã chạy

Đã chạy `python3 -m unittest discover -s scripts -p 'test_hermes_policy.py'` (32 test đạt),
`python3 scripts/hermes_policy.py --config infra/hermes/config.example.yaml` (8 dòng OK, mã thoát 0),
`bash scripts/test-verify-hermes.sh` (30 ca đạt), `bash -n` cho hai script shell, `python3 scripts/check_repo.py`
và `git diff --check`. Không chạy Docker, không deploy, không đụng server.

## Cập nhật sau review

Review xác nhận ba khóa có trong v0.22.5 và Hermes khởi động an toàn với `HERMES_SKIP_CONFIG_MIGRATION=1`. Hai điểm: `idle_compact_after_seconds` không chạy trên gateway (đã gỡ), và bản tóm tắt khi nén dùng chính model chính (`auxiliary.compression` không đặt), nên vẫn tiêu hạn mức OpenCode Go nhưng ít hơn nhiều so với gửi lại 268K token mỗi lượt. Giám đốc vẫn nên gửi `/new` khi bắt đầu việc mới.
