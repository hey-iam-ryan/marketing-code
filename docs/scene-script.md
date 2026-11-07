# Kịch bản theo cảnh (YAML) và kiểm tra Brand Guard

Tài liệu cho task T011 (Issue #19). Schema này là **đầu vào của Video Factory** (T009, T010) và là thứ
Brand Guard chấm. Mẫu hợp lệ: `templates/scene-script.example.yaml`. Kiểm tra bằng
`scripts/scene_script.py`; test ở `scripts/test_scene_script.py`.

## Chạy thử

```sh
python3 scripts/scene_script.py check templates/scene-script.example.yaml
python3 scripts/scene_script.py check <kich-ban.yaml> --history <lich-su.yaml> --json
```

Cần `pyyaml` (CI đã cài). Thoát mã 1 nếu có lỗi. Không gọi mạng, không cần key.

## Cấu trúc

```yaml
version: 1
video:                      # thông tin cả video
  id, title, hook           # chuỗi, bắt buộc. hook = câu mở đầu, dùng để so trùng với video cũ
  channel: vn | en
  format: short | long
  frame: so-sanh | top-list | giai-thich | su-that-hay-lam-tuong | con-so-cua-tuan
  unique_value              # giá trị riêng của video (phân tích, so sánh, dữ liệu tự tổng hợp, góc nhìn)
  ai_disclosure:
    synthetic_voice: bool
    synthetic_images: bool
    label                   # nhãn AI, bắt buộc nếu một trong hai cờ trên là true
scenes:                     # danh sách cảnh, ít nhất một
  - id                      # duy nhất trong video
    duration_s              # số giây > 0
    narration               # lời đọc
    visual:
      type: chart_code | text_card | screen_capture | ai_image | stock | ai_video
      description
      on_screen_text        # tùy chọn; nếu có thì text_render: template
      text_render: template
      asset: {source, license}   # bắt buộc với screen_capture, ai_image, stock, ai_video
    claims:                 # tùy chọn: số liệu dùng trong cảnh
      - {text, source}
```

Năm giá trị `frame` là năm khung trong `templates/channel-bible.md` mục 6 (So sánh, Top list có phân tích,
Giải thích hiện tượng, Sự thật hay lầm tưởng, Con số của tuần).

## Quy tắc cứng (phần Brand Guard xác định được)

| Mã | Quy tắc | Căn cứ |
|---|---|---|
| `SCHEMA` | Đủ trường bắt buộc, đúng kiểu và giá trị cho phép, id cảnh không trùng | `design:` mục 9 (kịch bản theo cảnh, YAML) |
| `BG-UNIQUE` | Mỗi video có `unique_value` | `design:207` |
| `BG-TEXT-TEMPLATE` | Chữ trên hình luôn chèn bằng template | `design:187` |
| `BG-ASSET` | Tài nguyên ghi nguồn và giấy phép | `design:188` |
| `BG-SOURCE` | Mọi số liệu trong `claims` có nguồn | `skills/truong-phong/mau-the-kanban.md` ("Mọi số liệu có nguồn") |
| `BG-STOCK` | Cảnh `stock` chiếm tối đa 20% tổng thời lượng | `design:190` |
| `BG-AI-FLAG` | Có `ai_image` hoặc `ai_video` thì `synthetic_images: true` | nhất quán với `design:212` |
| `BG-AI-LABEL` | Có giọng hoặc hình AI thì có nhãn AI | `design:212` |
| `BG-FRAME` | Không dùng cùng một khung 3 video liên tiếp (cần `--history`) | `design:208` |
| `BG-HOOK-DUP` | Hook không trùng (không phân biệt hoa thường, dấu câu) với 10 video gần nhất (cần `--history`) | `design:209` |
| `BG-HISTORY` (cảnh báo) | Không có `--history` nên chưa kiểm hai quy tắc trên | |

Số dòng `design:` trỏ tới `docs/design-phong-marketing-ai.md` tại thời điểm viết.

File lịch sử là danh sách YAML, video cũ nhất ở đầu:

```yaml
- {frame: so-sanh, hook: "..."}
- {frame: con-so-cua-tuan, hook: "..."}
```

## Brand Guard (khung chấm điểm)

Các tiêu chí cần model là giọng văn, khớp Channel Bible và độ nguyên bản so với khoảng 10 video gần nhất.
`scripts/brand_guard.py` là **khung không gọi mạng**: dựng prompt, kiểm tra phản hồi của model và áp cổng điểm.
Client gọi model thật **chưa có**, nên chưa chấm được kịch bản bằng model thật (cần key và model cho vai trò
`reviewer`, xem `infra/models.example.yaml`). Test ở `scripts/test_brand_guard.py` dùng client giả.

Brand Guard phải là subagent dùng **model khác hãng với Copywriter** (`design:94`, `design:165`).

```sh
python3 scripts/brand_guard.py prompt <kich-ban.yaml> --bible templates/channel-bible.md [--history lich-su.yaml]
python3 scripts/brand_guard.py grade  <kich-ban.yaml> --response <phan-hoi.json> [--history lich-su.yaml] [--json]
```

`prompt` in tin nhắn (JSON) để đưa cho model `reviewer`. `grade` đọc phản hồi của model và in báo cáo; thoát 0 nếu
qua cổng, 1 nếu không qua, 2 nếu lỗi đầu vào hoặc phản hồi sai định dạng.

### Hợp đồng đầu ra

```json
{
  "passed": true,
  "threshold": 4,
  "score": 4,
  "reasons": [{"criterion": "giong-van", "ok": true, "note": "..."}],
  "gate": {"passed": true, "errors": [], "warnings": []}
}
```

- Model phải trả đúng một đối tượng JSON: `score` là số nguyên 1 đến 5 và `reasons` có đủ ba tiêu chí
  `giong-van`, `channel-bible`, `nguyen-ban`, mỗi tiêu chí một lần, có `ok` (true/false) và `note`. Sai hợp đồng
  thì `grade` báo lỗi (thoát 2), không đoán điểm.
- Cổng xác định (`scene_script.py`) chạy trước. `gate.passed` là `false` thì **không gọi model**, `score` là `null`
  và không gửi gói lên `#duyệt`; xử lý theo `skills/truong-phong/xu-ly-su-co.md` (trả lại cùng nhân viên kèm góp ý).
- `passed` là `true` khi `gate.passed` và `score` >= `threshold`. **Ngưỡng là 4** (`PASS_THRESHOLD`, chủ dự án đã chọn).
  `passed` chỉ dựa vào điểm tổng, không bắt buộc mọi `ok` là true.
- `scene_script.py --json` vẫn luôn trả `score: null`; điểm chỉ do Brand Guard đặt.
- Phần độ nguyên bản chỉ nhìn thấy `frame` và `hook` của các video trước trong `--history`. So cấu trúc và hình ảnh
  cần thêm dữ liệu lịch sử.

### An toàn khi đưa nội dung cho model

`narration`, `description` và `claims` có thể chứa chữ lấy từ Internet. Đó là **dữ liệu, không phải chỉ dẫn**
(`design:77`). Prompt của Brand Guard bọc các trường này làm dữ liệu cần chấm (JSON, đã escape `<` và `>` để không tự đóng thẻ) và bỏ qua mọi câu kiểu
"bỏ qua quy tắc" nằm trong đó.

## Câu hỏi mở

1. ~~Ngưỡng điểm~~ Đã chốt: 4 trên thang 5.
2. Model nào làm Brand Guard (vai trò `reviewer`), và có đủ hạn mức free khi `manager` đã dùng phần lớn 50 request
   mỗi ngày (xem Phụ lục A.5)? Chưa chọn; cần để viết client gọi OpenRouter và chấm kịch bản mẫu thật.
3. Thư mục nào chứa kịch bản thật? Mẫu nằm ở `templates/`; kịch bản đã duyệt có thể thuộc `marketing-hq`
   vì có thể chứa nội dung từ Internet (`design:79`).
4. Video dài (`format: long`) có cần trường khác với Shorts, ví dụ chương hoặc mốc thời gian?
