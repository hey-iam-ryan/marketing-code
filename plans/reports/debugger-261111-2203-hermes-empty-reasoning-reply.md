# Hermes không trả lời sau reasoning

## Kết quả

Đã xác định nhánh xử lý trực tiếp của triệu chứng, nhưng chưa đủ bằng chứng xác định vì sao model hoặc provider trả về như vậy. Chưa có bản sửa cấu hình được chứng minh; đổi sang model `:free` khác là cách khoanh vùng và khôi phục có điều kiện, cần người vận hành thử trên server. Không thay đổi server, cấu hình runtime, credentials hay gửi tin Telegram trong lần điều tra này.

## Chuỗi nguyên nhân đã xác nhận

- Trong Hermes v0.22.5, nhánh kết thúc không có tool call đưa phản hồi vào phục hồi khi nội dung sau khi loại khối thinking không còn chữ hiển thị. Một số tuyến có thể đưa reasoning thành câu trả lời trước bước này, với điều kiện riêng; log đã cho thấy lần lỗi này đi vào phục hồi. Xem [turn_final_response.py:88–105,125–138](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/agent/turn_final_response.py#L88-L138).
- Khi có `reasoning`, `reasoning_content`, `reasoning_details` hoặc thẻ thinking nội tuyến, Hermes prefill tối đa hai lần; sau đó phản hồi không có chữ được thử lại theo ngân sách, rồi mới thử fallback nếu có. [turn_empty_response.py:224–255,270–294](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/agent/turn_empty_response.py#L224-L294) và [46–80](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/agent/turn_empty_response.py#L46-L80).
- Thông báo cuối được phát khi `_extract_reasoning` trên **phản hồi cuối** trả về giá trị khác rỗng; Hermes giữ reasoning ngoài câu trả lời và trả sentinel `(empty)`. Điều này không cho biết `finish_reason`, số token hay nội dung từng lần thử. [turn_empty_response.py:97–137](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/agent/turn_empty_response.py#L97-L137).
- Ngày 11/11/2026, [OpenRouter models API](https://openrouter.ai/api/v1/models) liệt kê `nvidia/nemotron-3-ultra-550b-a55b:free` với `tools`, `tool_choice`, `reasoning`, `include_reasoning`, `reasoning_effort`, `max_tokens`; context 1.000.000 và `top_provider.max_completion_tokens` 65.536, giá prompt/completion bằng 0. Metadata là khả năng được quảng bá, không đảm bảo provider hoặc lượt gọi cụ thể hoạt động.

## Giả thuyết theo mức ưu tiên

| Giả thuyết | Bằng chứng ủng hộ / giới hạn |
|---|---|
| Model/provider hoặc adapter gửi reasoning nhưng không có phần trả lời hiển thị | Phù hợp chính xác với nhánh cuối. Không có response API đã khử nhạy cảm để phân biệt model thật sự không sinh chữ với adapter hoặc streaming làm mất chữ. |
| Parser reasoning/tool-call phân loại sai hoặc mất nội dung | Mã upstream nêu trường hợp parser Nemotron phân loại câu trả lời thành reasoning ở context rất lớn; không có độ dài prompt, provider hay response của lượt lỗi để áp dụng kết luận đó. Tool-call sai cũng chưa được chứng minh. |
| Reasoning dùng hết giới hạn output | Có thể xảy ra, nhưng log không cho `finish_reason=length`, usage hoặc giới hạn thực tế của request. Giới hạn 65.536 trong catalog không chứng minh lượt lỗi chạm giới hạn. |

## Lựa chọn và đánh đổi

1. **Thử model `:free` khác**: nhỏ nhất để kiểm tra xem lỗi phụ thuộc model/tuyến hay không. Giả định model thay thế thực sự hoạt động với Hermes và công cụ; điều kiện thất bại đầu tiên là model hết sẵn có, không trả lời hoặc không gọi được công cụ. Ứng viên `google/gemma-4-31b-it:free` được catalog cùng ngày quảng bá có `tools`, context 262.144, completion tối đa 32.768 và giá 0, nhưng chưa được thử thực tế; cần thêm một model dự phòng `:free` đã kiểm tra theo B3.
2. **Giảm `agent.reasoning_effort`**: [cấu hình mẫu upstream](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/cli-config.yaml.example#L1327-L1335) có key này. Giả định lỗi do reasoning quá dài và provider thực thi mức yêu cầu; thất bại nếu parser làm mất chữ hoặc provider bỏ qua tham số. Chưa có usage/finish reason nên không đổi mặc định cho tất cả model.
3. **Cấu hình `fallback_model` tự động**: [schema upstream](https://github.com/NousResearch/hermes-agent/blob/v0.22.5/hermes_cli/config.py#L1091-L1102) nhận dict hoặc danh sách; nhánh empty có thể kích hoạt fallback sau retry. Giả định đã có model dự phòng free hoạt động; thất bại nếu cả hai model lỗi hoặc hết quota. Chưa cấu hình vì chưa kiểm chứng model dự phòng và retry vẫn tiêu tốn lượt free.

Không có bằng chứng chọn tăng `max_tokens`: không biết request có bị cắt vì giới hạn hay không, và metadata không xác nhận một key YAML phù hợp cho gateway. Phương án 1 được đề xuất như **thử nghiệm khôi phục**, không tuyên bố sửa tận gốc.

## Thay đổi và kiểm tra

Chỉ bổ sung báo cáo này; không đổi cấu hình mẫu vì chưa chứng minh được nguyên nhân gốc hoặc model dự phòng hoạt động. Đã đọc đúng tag upstream và catalog không cần key. `python3 scripts/check_repo.py` và `git diff --check` đạt; không cần kiểm tra Compose vì không đổi infra. Không chạy test model trực tiếp vì không truy cập credentials hay Docker socket của server.

## Các bước cho người vận hành server

1. Kiểm tra lại [catalog](https://openrouter.ai/api/v1/models) xem ứng viên còn `:free`, giá 0, có `tools` và context ≥ 64K; xác định hạn mức free còn dùng được. Tránh đưa thông tin nhạy cảm vào prompt.
2. Trước khi đổi, ghi riêng giá trị hiện tại của `HERMES_INFERENCE_MODEL` để rollback. Mở `~/marketing-deploy/shared/settings.env`, chỉ sửa dòng đó thành `HERMES_INFERENCE_MODEL=google/gemma-4-31b-it:free`; giữ nguyên các dòng khác và không chỉnh file secrets.
3. Tại `~/marketing-deploy/current/infra`, chạy `docker compose up -d --no-deps --force-recreate hermes` để Compose đọc lại biến và tạo lại riêng container Hermes. `infra/.env` của release được deploy tạo liên kết đến settings dùng chung; không in `docker compose config` vì có thể lộ dữ liệu nhạy cảm. Nếu shell đã export `HERMES_INFERENCE_MODEL`, bỏ biến shell đó trước để Compose dùng file.
4. Bắt đầu phiên Telegram mới, thử một câu hỏi ngắn rồi một yêu cầu an toàn có gọi công cụ chỉ đọc, ví dụ liệt kê Issue. Kiểm tra câu trả lời thực sự và tool call; ghi model, kết quả, số request, `finish_reason`/usage nếu có nguồn quan sát an toàn. Không thử hành động ghi khi chưa cần. Nếu đang có `/model` override theo phiên, xác nhận model thực tế của phiên.
5. Nếu không đạt, khôi phục dòng `HERMES_INFERENCE_MODEL` đã ghi và chạy lại lệnh ở bước 3. Nếu đạt, chọn và kiểm tra thêm một model `:free` dự phòng trước khi cân nhắc fallback tự động. Dừng khi hết hạn mức; không chuyển sang model trả phí.

## Câu hỏi chưa giải quyết

- Provider thực tế, `finish_reason`, output/reasoning token và giới hạn request của từng lần thử là gì? Cần kiểm tra bằng nguồn log hoặc trace đã loại bỏ nội dung nhạy cảm.
- Model cũ và ứng viên có tái hiện lỗi trên phiên mới, trong cả hội thoại đơn giản lẫn gọi công cụ không? Có session override hoặc đặc điểm prompt/context nào ảnh hưởng không?
