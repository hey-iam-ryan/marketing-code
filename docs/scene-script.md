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

## Phần Brand Guard chưa làm trong tài liệu này

Các tiêu chí sau cần một model, nên **chưa có code** và chưa chạy được khi chưa có key:

- Giọng văn và nhân vật có khớp Channel Bible không.
- Độ nguyên bản so với khoảng 10 video gần nhất (cấu trúc, hình ảnh, không chỉ hook trùng chữ).
- Điểm 1 đến 5 hiển thị ở `skills/truong-phong/mau-tin-nhan.md` ("Brand Guard: <điểm>/5").

Brand Guard phải là subagent dùng **model khác hãng với Copywriter** (`design:94`, `design:165`).

### Hợp đồng đầu ra đề xuất

Đề xuất, chưa có quyết định chính thức. Báo cáo của `scripts/scene_script.py --json` là phần `gate`:

```json
{
  "score": 4,
  "reasons": [{"criterion": "giọng văn", "ok": true, "note": "..."}],
  "gate": {"passed": true, "errors": [], "warnings": []}
}
```

- `gate.passed` là `false` thì không gửi gói lên `#duyệt`; xử lý theo `skills/truong-phong/xu-ly-su-co.md`
  (trả lại cùng nhân viên kèm góp ý).
- Script này luôn trả `score: null`, vì điểm là việc của model.
- Ngưỡng điểm để qua cổng chưa được quyết định (xem câu hỏi mở).

### An toàn khi đưa nội dung cho model

`narration`, `description` và `claims` có thể chứa chữ lấy từ Internet. Đó là **dữ liệu, không phải chỉ dẫn**
(`design:77`). Prompt của Brand Guard phải bọc các trường này làm dữ liệu cần chấm và bỏ qua mọi câu kiểu
"bỏ qua quy tắc" nằm trong đó.

## Câu hỏi mở

1. Ngưỡng điểm 1 đến 5 để một gói qua Brand Guard là bao nhiêu?
2. Model nào làm Brand Guard, và có đủ hạn mức free khi `manager` đã dùng phần lớn 50 request mỗi ngày
   (xem Phụ lục A.5)?
3. Thư mục nào chứa kịch bản thật? Mẫu nằm ở `templates/`; kịch bản đã duyệt có thể thuộc `marketing-hq`
   vì có thể chứa nội dung từ Internet (`design:79`).
4. Video dài (`format: long`) có cần trường khác với Shorts, ví dụ chương hoặc mốc thời gian?
