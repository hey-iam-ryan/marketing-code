# Hermes không trả lời sau reasoning

## Kết quả

Nguyên nhân trực tiếp đã được khoanh vùng ở phản hồi từ model/provider OpenRouter: model trả `content` rỗng và reasoning không có ý nghĩa; Hermes hết các lượt phục hồi nhưng không có model dự phòng để chuyển sang. Cấu hình trong repo nay cho phép người vận hành chọn model dự phòng OpenRouter qua `HERMES_FALLBACK_MODEL`, không cố định tên model trong cấu hình. Đây là cơ chế giảm gián đoạn, không sửa lỗi của model hoặc bảo đảm model dự phòng luôn hoạt động.

## Bằng chứng ngày 11/11/2026

Các kết quả thử trực tiếp và log server dưới đây do điều phối viên cung cấp; phiên thay đổi cấu hình này không truy cập server hay credentials:

- Model `nvidia/nemotron-3-ultra-550b-a55b:free` qua provider Nvidia trả `finish_reason=stop`, `content` rỗng và reasoning nhiễu trong cả hội thoại thường và yêu cầu gọi công cụ; hai lượt có lần lượt 46 và 10 token reasoning. Log container lúc 22:25 cho thấy Hermes thử prefill thinking-only hai lần và thử lại phản hồi rỗng ba lần, cuối cùng trả rỗng; không có dòng chuyển sang fallback vì chưa cấu hình.
- `google/gemma-4-31b-it:free` lúc 22:17 trả nội dung và gọi công cụ đúng; lúc 22:31 log Hermes ghi nhận `RateLimitError` HTTP 429 do Google AI Studio giới hạn upstream sau ba lần thử.
- Lúc 22:33, một yêu cầu gọi công cụ cho mỗi model cho kết quả: `nvidia/nemotron-3.5-super-vl:free` gọi `list_issues` đúng với reasoning mạch lạc; `baidu/ernie-5.5-flash-preview:free` trả 429 upstream; `thinkingmachines/inkling-2-small:free` trả 403 do giới hạn agentic harness. Đây chỉ là kết quả tại thời điểm thử, không bảo đảm tính sẵn có sau này.
- Theo thông tin điều phối viên cung cấp, model chính trên server hiện là `nvidia/nemotron-3.5-super-vl:free` và dự kiến dùng `google/gemma-4-31b-it:free` dự phòng. Không thay đổi server trong nhiệm vụ này.

## Cơ chế Hermes v0.22.5

- [config.py:1539–1565,1583–1590](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/hermes_cli/config.py#L1539-L1590) mở rộng đệ quy `${VAR}` trong giá trị YAML. [config_effective.py:36–39](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/hermes_cli/config_effective.py#L36-L39) và [run_config_loaders.py:519–555](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/gateway/run_config_loaders.py#L519-L555) cho thấy gateway đọc cấu hình đã mở rộng trước khi lấy chuỗi fallback.
- Compose luôn truyền `HERMES_FALLBACK_MODEL`, kể cả chuỗi rỗng. Khi rỗng, [fallback_config.py:104–115](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/hermes_cli/fallback_config.py#L104-L115) bỏ mục thiếu model; [config.py:989–995,1091–1102](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/hermes_cli/config.py#L989-L995) chỉ ghi cảnh báo. Nếu chạy cấu hình ngoài Compose mà không đặt biến, upstream giữ nguyên placeholder chưa mở rộng; do đó phải truyền biến rỗng nếu muốn tắt.
- [turn_empty_response.py:224–255,270–294](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/agent/turn_empty_response.py#L224-L294) thử phục hồi reasoning-only/rỗng rồi kích hoạt fallback nếu còn trong chuỗi.
- [error_classifier.py:1025–1028,1096–1110](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/agent/error_classifier.py#L1096-L1110) nhận diện `RateLimitError` và 429 từ upstream OpenRouter; [turn_recovery.py:1910–1947](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/agent/turn_recovery.py#L1910-L1947) kích hoạt fallback khi đủ điều kiện. Ngoại lệ gồm lỗi 429 bọc lỗi giới hạn output, giới hạn gói và trường hợp credential pool có thể phục hồi.

## Thay đổi và kiểm tra

`infra/hermes/config.example.yaml` đặt `fallback_model` với provider OpenRouter và model từ biến môi trường; Compose truyền biến này và `infra/settings.env.example` giải thích điều kiện `:free`, gọi công cụ, ngữ cảnh ≥ 64K và cách tắt. Tài liệu thiết kế chỉ rõ cách chọn hai model. Người vận hành phải tự kiểm tra cả hai model còn miễn phí và dùng được; fallback có thể thất bại nếu model dự phòng cũng lỗi hoặc hết hạn mức.

Dùng mã Python tải từ tag v0.22.5 và cấu hình repo với giá trị giả, kiểm tra trước thay đổi cho thấy không có fallback; sau thay đổi, hàm nạp cấu hình gateway tạo đúng chuỗi dự phòng, còn biến rỗng tạo chuỗi rỗng và không có lỗi cấu hình nghiêm trọng. `python3 scripts/check_repo.py`, `git diff --check` và `docker compose config -q` với biến giả đều đạt; Compose cũng truyền biến rỗng khi chưa cấu hình. Chưa thử chuyển model thực tế qua API hay khởi động gateway; không deploy hoặc gửi Telegram.

## Vận hành

Trong `settings.env` ngoài repo, chọn `HERMES_INFERENCE_MODEL` và `HERMES_FALLBACK_MODEL` là hai model OpenRouter `:free` khác nhau, đã thử gọi công cụ với ngữ cảnh ≥ 64K. Sau khi cấu hình mới được triển khai theo quy trình được phép, tạo lại container Hermes để nhận biến và kiểm tra phiên mới cùng một yêu cầu chỉ đọc; nếu đã có override model theo phiên, xác nhận model đang dùng. Giữ trần 0 USD; khi cả hai model hoặc hạn mức chung đều lỗi thì dừng và chờ hoặc chọn model `:free` khác.
