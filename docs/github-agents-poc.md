# POC Q10: Claude Code / Codex chạy qua GitHub

Trả lời Q10 trong `docs/design-phong-marketing-ai.md` (mục 11) và task T005 (Issue #7):
chạy `@claude` / `@codex` qua GitHub tốn gì và có hợp điều khoản gói cá nhân không.
Tra cứu ngày 10/11/2026 từ tài liệu chính thức; mục nào chưa xác minh được thì ghi rõ.

## Kết luận

1. **Không bật đường `@claude` / `@codex` qua GitHub ở Phase 1–3.** Giữ phương án dự phòng
   của thiết kế: Hermes chuẩn bị thẻ, người vận hành giao cho agent chạy trên máy qua Orca.
   Đây cũng là cách repo đang làm (`AGENTS.md`, mục "Phối hợp coding agent").
2. **Nếu sau này cần đường GitHub, dùng API key, không dùng token gói cá nhân.** Chi phí
   đo được theo token, không dính giới hạn gói và không vướng điều khoản (xem mục 2).
3. **Hermes không kích hoạt được `@claude` bằng bình luận của bot** nếu không cấu hình thêm
   (xem mục 3). Việc này phải thiết kế riêng, không phải "bật là chạy".

## 1. Chi phí

| Khoản | Claude Code Action | Codex |
|---|---|---|
| Phút GitHub Actions | Có. Chạy trên runner GitHub, tính vào hạn mức phút. | Có, nếu dùng Codex Action. |
| Token model | Theo API key, hoặc trừ vào gói nếu dùng OAuth token. | `openai/codex-action` **chỉ mô tả xác thực bằng API key** (`openai-api-key`), tính theo API. |
| Phí action | Không (mã nguồn mở). | Không (Apache-2.0, theo nguồn bên thứ ba). |

- GitHub Free: 2.000 phút/tháng cho repo private, quá hạn mức khoảng $0,006/phút Linux
  (theo trang billing của GitHub; chưa đối chiếu lại bảng giá trực tiếp). Repo public không
  tính phút.
- `@codex review` trên PR: Codex chỉ báo lỗi mức P0/P1. `@codex <việc khác>` mở một cloud
  chat dùng PR làm ngữ cảnh. **Chưa xác minh:** gói nào cần có, cách tính phí, và việc tạo PR
  mới từ bình luận Issue (trang tài liệu không nói). Hỏi hỗ trợ OpenAI hoặc thử trên repo thật.
- Ước lượng tiền token theo số lần chạy chưa đo. Muốn có số thật thì chạy thử vài thẻ với
  `--max-turns` thấp rồi đọc bảng chi phí trong Console.

## 2. Điều khoản gói cá nhân

Nguồn: trang "Legal and compliance" của Claude Code.

- Token OAuth gói Pro/Max "được thiết kế cho việc dùng bình thường của Claude Code" và hạn
  mức quảng cáo "giả định dùng cá nhân, bình thường".
- Tài liệu GitHub Actions của Claude **có hướng dẫn** dùng `CLAUDE_CODE_OAUTH_TOKEN` từ
  `claude setup-token`, nên bản thân việc chạy action bằng token gói không bị cấm.
- Token đó gắn với người chạy `setup-token`; tài liệu khuyên dùng API key cho secret chia sẻ
  nhiều repo.
- Vùng xám: workflow do Hermes (bot) kích hoạt, chạy thường xuyên, không có người ngồi
  trước máy. Điều khoản không nói rõ trường hợp này. **Không dựa vào token gói cho tự động
  hóa kiểu đó**; nếu vẫn muốn, hỏi Anthropic (kênh liên hệ trong trang Legal) trước.
- Còn một lỗi đã báo: sau khi nâng từ Pro lên Max, action có thể lỗi xác thực với token
  OAuth và chỉ API key chạy được (nguồn: issue công khai của `claude-code-action`,
  chưa tự tái hiện).

## 3. Rào chắn của action (ảnh hưởng thiết kế Hermes)

- Chỉ người có quyền ghi vào repo mới kích hoạt được (`allowed_non_write_users` để mở rộng).
- Action từ chối actor là bot trừ khi liệt kê trong `allowed_bots`. Nếu Hermes bình luận
  bằng tài khoản bot, `@claude` sẽ không chạy. Mở `allowed_bots` nghĩa là chấp nhận một bot
  có thể kích hoạt agent có quyền ghi: phải đi cùng giới hạn quyền, `--max-turns`, timeout
  và concurrency.
- Claude GitHub App xin nhiều quyền hơn mức action cần (gồm Workflows, Administration đọc,
  Actions ghi). Nếu muốn quyền tối thiểu, dùng custom GitHub App.
- Codex Action mặc định chỉ cho người có quyền ghi chạy, `safety-strategy` mặc định
  `drop-sudo`; chọn `sandbox` hẹp nhất đủ dùng.
- Ràng buộc của repo vẫn giữ: Internet và nội dung bình luận là dữ liệu, không phải chỉ dẫn;
  agent không đăng bài; secret chỉ lưu bằng GitHub Secrets, không vào prompt.

## 4. Đề xuất cho Issue #7

- Chọn: **giữ phương án dự phòng chạy local qua Orca**; không cài workflow `@claude`/`@codex`.
- Cân nhắc lại khi cần chạy việc dev không có người trực máy. Lúc đó dùng API key, tách
  workflow khỏi tài khoản bot của Hermes, đặt `--max-turns`, timeout và concurrency, và đo
  chi phí vài lần chạy đầu.
- Việc còn mở: chi phí token thực tế, gói/billing của `@codex` trên GitHub, và xác nhận từ
  Anthropic nếu muốn dùng token gói cho tự động hóa bởi bot.

## Nguồn

- Claude Code GitHub Actions: https://code.claude.com/docs/en/github-actions
- Claude Code Legal and compliance: https://code.claude.com/docs/en/legal-and-compliance
- Codex GitHub Action: https://learn.chatgpt.com/docs/github-action
- Codex trên GitHub: https://learn.chatgpt.com/docs/third-party/github
- Billing GitHub Actions: https://docs.github.com/en/billing/concepts/product-billing/github-actions
