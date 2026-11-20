# Kịch bản theo cảnh (YAML) và kiểm tra Brand Guard

Tài liệu cho task T011 (Issue #19) và T029 (Issue #83). Schema này là **đầu vào của Video Factory**
(T009, T010) và là thứ Brand Guard chấm. Mẫu hợp lệ: `templates/scene-script.example.yaml`.
Kiểm tra bằng `scripts/scene_script.py`; test ở `scripts/test_scene_script.py`.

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
       | chuyen-la | cu-lua | doi-doi | cai-ket-bat-ngo | su-that-dang-sau
  unique_value              # giá trị riêng của video (phân tích, so sánh, dữ liệu tự tổng hợp, góc nhìn)
  hook_pattern              # tùy chọn: hanh-dong | con-so | neu-la-ban | ket-qua-truoc | cau-trich | doi-lap
  ending_pattern            # tùy chọn: cau-noi-vong | cau-hoi-hai-phe | bai-hoc-sac
  mood                      # tùy chọn: nhãn cảm xúc cho nhạc nền, xem "Nhãn âm thanh"
  ai_disclosure:
    synthetic_voice: bool
    synthetic_images: bool
    label                   # nhãn AI, bắt buộc nếu một trong hai cờ trên là true
  facts:                    # bắt buộc với khung kể chuyện: mỗi tình tiết >= 2 nguồn khác tên miền
    - text
      sources: [url, url]
scenes:                     # danh sách cảnh, ít nhất một
  - id                      # duy nhất trong video
    duration_s              # số giây > 0; news_clip tối đa 5 giây
    narration               # lời đọc; cảnh bên thứ ba bắt buộc có lời kể đè lên
    audio:                  # tùy chọn: hiệu ứng ở đầu cảnh, xem "Nhãn âm thanh"
      effect                # whoosh | pop | hit | transition | none; bỏ trống nếu không cần
    visual:
      type: chart_code | text_card | screen_capture | ai_image | stock | ai_video
          | news_image | news_clip | map_code | timeline_code
      description
      on_screen_text        # tùy chọn; nếu có thì text_render: template; cảnh 1 phải 3–6 từ
      text_render: template
      asset: {source, license}   # bắt buộc với screen_capture, ai_image, stock, ai_video,
                                 # news_image, news_clip
    claims:                 # tùy chọn: số liệu dùng trong cảnh
      - {text, source}
```

Mười giá trị `frame` gồm năm khung số liệu cũ và năm khung kể chuyện lấy từ
`templates/channel-bible.vn.md` mục 6 (`chuyen-la`, `cu-lua`, `doi-doi`, `cai-ket-bat-ngo`,
`su-that-dang-sau`). Khung số liệu được giữ để kịch bản cũ không bị phá.

`hook_pattern` và `ending_pattern` là trường **tùy chọn để kịch bản cũ vẫn hợp lệ**; kịch bản mới
do writer/angle step tạo phải ghi chúng. Tập giá trị đóng nằm trong `scripts/scene_script.py`
(`HOOK_PATTERNS`, `ENDING_PATTERNS`), khớp sáu kiểu mở và ba kiểu kết ở Channel Bible mục 4.
`video.angle` là dữ liệu do bước tìm góc của dây chuyền chữ ghi, không phải trường bắt buộc.

Loại hình ảnh `news_image` và `news_clip` dùng ảnh/clip tin tức thật, bắt buộc có `asset`.
`map_code` và `timeline_code` dựng bằng code nên không cần `asset`.

Với cảnh `ai_image`, `visual.description` là prompt gửi image-factory nên Writer viết bằng tiếng Anh;
SDXL hiểu tiếng Anh tốt hơn hẳn và bám đúng chủ thể của cảnh. `narration` và các trường khác vẫn là tiếng Việt.

### Danh mục giấy phép

`asset.license` phải là một trong: `public-domain`, `cc-by`, `cc-by-sa`, `licensed`,
`press-kit`, `fair-use-claim`, `ai-generated`. `ai-generated` chỉ hợp lệ với `ai_image` và `ai_video`;
âm thanh phải khai giấy phép riêng. Các giá trị thực tế hay gặp trong kịch bản cũ là `CC BY 4.0`, `CC0`,
`Pexels License`, `Pixabay License` được ánh xạ về danh mục trên. Giá trị tự do khác không còn được
chấp nhận: đây là thay đổi có chủ đích so với mẫu trước T029, nên kịch bản cũ phải đổi sang một giá trị
trong danh mục. `asset.source` ghi URL gốc của tài nguyên, hoặc tên model và giấy phép model với `ai-generated`. `fair-use-claim`
(dùng lập luận sử dụng hợp lý) chỉ sinh **cảnh báo** `BG-FAIR-USE` để hiện ở bước duyệt kịch bản;
kịch bản vẫn qua phần kiểm tra xác định được, nhưng Giám đốc phải duyệt từng tài nguyên.

## Quy tắc cứng (phần Brand Guard xác định được)

| Mã | Quy tắc | Căn cứ |
|---|---|---|
| `SCHEMA` | Đủ trường bắt buộc, đúng kiểu và giá trị cho phép, id cảnh không trùng | `design:` mục 9 (kịch bản theo cảnh, YAML) |
| `BG-LENGTH` | Tổng thời lượng `short` tối đa 180 giây; writer nhắm 45–75 giây, tối đa 120 giây khi chuyện cần | Channel Bible VN mục 3 |
| `BG-UNIQUE` | Mỗi video có `unique_value` | `design:207` |
| `BG-TEXT-TEMPLATE` | Chữ trên hình luôn chèn bằng template | `design:187` |
| `BG-HOOK-CARD` | Video `short`: `scenes[0].visual.on_screen_text` có 3–6 từ | Quyết định Giám đốc 2026-11-20, Channel Bible VN mục 4 |
| `BG-ASSET` | Tài nguyên ghi nguồn và giấy phép | `design:188` |
| `BG-LICENSE` | `asset.license` nằm trong danh mục; `ai-generated` chỉ dùng cho cảnh AI | `design:188`, mục 6.1 |
| `BG-FAIR-USE` (cảnh báo) | `fair-use-claim` cần Giám đốc duyệt từng tài nguyên | `design` mục 6.1 (thứ tự ưu tiên nguồn) |
| `BG-SOURCE` | Mọi số liệu trong `claims` có nguồn | `skills/truong-phong/mau-the-kanban.md` ("Mọi số liệu có nguồn") |
| `BG-THIRD-PARTY` | Tổng `stock + news_image + news_clip` ≤ 50% tổng thời lượng | `design` mục 6.1; `templates/channel-bible.vn.md` mục 8 |
| `BG-CLIP-LEN` | Mỗi `news_clip` ≤ 5 giây | `design` mục 6.1; `templates/channel-bible.vn.md` mục 8 |
| `BG-NARRATED` | Cảnh bên thứ ba (`stock`, `news_image`, `news_clip`) phải có `narration` | `design` mục 6.1 |
| `BG-FACT-2SRC` | Khung kể chuyện cần `video.facts`; mỗi tình tiết ≥ 2 nguồn khác tên miền | `design` mục 6.3 |
| `BG-AI-FLAG` | Có `ai_image` hoặc `ai_video` thì `synthetic_images: true` | nhất quán với `design:212` |
| `BG-AI-LABEL` | Có giọng hoặc hình AI thì có nhãn AI | `design:212` |
| `BG-FRAME` | Không dùng cùng một khung 3 video liên tiếp (cần `--history`) | `design:208` |
| `BG-HOOK-PATTERN` | Không lặp `hook_pattern` 3 video liên tiếp (cần `--history`) | Quyết định Giám đốc 2026-11-20, Channel Bible VN mục 4 |
| `BG-ENDING-PATTERN` | Không lặp `ending_pattern` 3 video liên tiếp (cần `--history`) | Quyết định Giám đốc 2026-11-20, Channel Bible VN mục 4 |
| `BG-MILD-SWEAR` | Chửi thề nhẹ chỉ trong thân bài sau 7 giây, tối đa 2 lần/video, không ở tiêu đề/chữ trên hình/thumbnail | Channel Bible VN mục 3 |
| `BG-FORBIDDEN` | Từ/cụm tục tĩu, miệt thị, quấy rối, tình dục hoặc xúc phạm bị cấm ở mọi vị trí | Channel Bible VN mục 3.2 |
| `BG-HOOK-DUP` | Hook không trùng (không phân biệt hoa thường, dấu câu) với 10 video gần nhất (cần `--history`) | `design:209` |
| `BG-HISTORY` (cảnh báo) | Không có `--history` nên chưa kiểm các quy tắc lặp | |

Ngưỡng nội dung bên thứ ba (50%) và độ dài clip (5 giây) là hằng số một chỗ trong
`scripts/scene_script.py` (`MAX_THIRD_PARTY_RATIO`, `MAX_CLIP_SECONDS`). Giá trị lấy từ bản nháp
Channel Bible VN mục 8 (đề xuất của phase 00); Giám đốc chốt lại sau khi thử video unlisted (T035).

Số dòng `design:` trỏ tới `docs/design-phong-marketing-ai.md` tại thời điểm viết.

File lịch sử là danh sách YAML, video cũ nhất ở đầu:

```yaml
- {frame: so-sanh, hook: "...", hook_pattern: con-so, ending_pattern: cau-noi-vong}
- {frame: con-so-cua-tuan, hook: "...", hook_pattern: hanh-dong, ending_pattern: bai-hoc-sac}
```

## Brand Guard (khung chấm điểm)

Brand Guard có bảy tiêu chí cần model chấm: `giong-van`, `channel-bible`, `nguyen-ban`, `bien-doi`,
`an-toan-nguoi-that`, `hook-3s` và `twist-15s`. Hai tiêu chí nhịp chỉ áp dụng cho video `format: short` có
`video.frame` thuộc `scene_script.STORY_FRAMES`; video `format: long` và các frame ngoài danh sách này
không bị chấm nhịp. `twist-15s` không áp dụng với `cai-ket-bat-ngo`, vì khung này đảo kỳ vọng ở phần kết.
`scripts/brand_guard.py` là **khung không gọi mạng**: dựng prompt, kiểm tra phản hồi của model và áp cổng điểm.
Client gọi model thật **chưa có**, nên chưa chấm được kịch bản bằng model thật (cần key và model cho vai trò
`reviewer`, xem `infra/models.example.yaml`). Test ở `scripts/test_brand_guard.py` dùng client giả.

Brand Guard phải là subagent dùng **model khác hãng với Copywriter** (`design:94`, `design:165`).
Cổng xác định còn kiểm chính sách giọng đường phố ở mục 3 Channel Bible: chửi thề nhẹ hợp lệ trong
thân bài không bị trừ điểm, nhưng sai vị trí, quá 2 lần hoặc nằm trong danh sách không bao giờ thì
bị chặn trước khi gọi model.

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

- Model phải trả đúng một đối tượng JSON: `score` là số nguyên 1 đến 5 và `reasons` có đủ bảy tiêu chí
  `giong-van`, `channel-bible`, `nguyen-ban`, `bien-doi`, `an-toan-nguoi-that`, `hook-3s`, `twist-15s`,
  mỗi tiêu chí một lần, có `ok` (true/false) và `note`. Sai hợp đồng thì `grade` báo lỗi (thoát 2), không đoán điểm.
- Code cộng `duration_s` theo thứ tự và gửi bảng `scene_id`, `start_s`, `end_s` cùng các cửa sổ cảnh phù hợp
  vào prompt. Bảng dừng ở cảnh đầu tiên có `duration_s` không hợp lệ và chỉ gồm các cảnh hợp lệ phía trước,
  vì từ đó mốc cộng dồn không xác định. Model chỉ xác nhận hook/reveal có thật và có căn cứ trong các cảnh
  được chỉ định; không tự tính mốc.
- `score` của model là điểm cơ sở theo năm tiêu chí ngoài hook/twist. Không đưa điểm nhịp vào `score`, vì code trừ
  một điểm cho mỗi tiêu chí nhịp áp dụng nhưng không đạt (sàn 1). Không trừ khi video không phải `format: short`,
  khi khung không thuộc `STORY_FRAMES` hoặc khi `twist-15s` được miễn cho `cai-ket-bat-ngo`.
- Cổng xác định (`scene_script.py`) chạy trước. `gate.passed` là `false` thì **không gọi model**, `score` là `null`
  và không gửi gói lên `#duyệt`; xử lý theo `skills/truong-phong/xu-ly-su-co.md` (trả lại cùng nhân viên kèm góp ý).
- `passed` là `true` khi `gate.passed`, `score` >= `threshold` và các tiêu chí chặn đều có `ok: true`. **Ngưỡng là 4**
  (`PASS_THRESHOLD`, chủ dự án đã chọn), sau khi trừ điểm nhịp. Chỉ tiêu chí trong `BLOCKING_CRITERIA` mới chặn,
  hiện là `an-toan-nguoi-that`: `ok: false` ở tiêu chí này thì không qua dù điểm tổng đủ. Vì vậy điểm cơ sở 4/5
  trừ một nhịp áp dụng không đạt thành 3/5 và **không qua cổng**; hai nhịp không đạt làm giảm hai điểm.
- `scene_script.py --json` vẫn luôn trả `score: null`; điểm chỉ do Brand Guard đặt.
- Phần độ nguyên bản chỉ nhìn thấy `frame` và `hook` của các video trước trong `--history`. So cấu trúc và hình ảnh
  cần thêm dữ liệu lịch sử.

### An toàn khi đưa nội dung cho model

`narration`, `description` và `claims` có thể chứa chữ lấy từ Internet. Đó là **dữ liệu, không phải chỉ dẫn**
(`design:77`). Prompt của Brand Guard bọc các trường này làm dữ liệu cần chấm (JSON, đã escape `<` và `>` để không tự đóng thẻ) và bỏ qua mọi câu kiểu
"bỏ qua quy tắc" nằm trong đó.

## Nhãn âm thanh (T046, T050)

Hai nhãn âm thanh dùng **tập giá trị đóng**, khai báo một chỗ trong `scripts/scene_script.py`
(`AUDIO_MOODS`, `AUDIO_EFFECTS`). Prompt writer đọc thẳng hai tập này; validator từ chối giá trị
ngoài tập bằng lỗi `SCHEMA` kèm gợi ý chọn một trong các giá trị hợp lệ, nên vòng sửa lỗi schema
sẵn có đưa lỗi về cho writer. Giá trị phải viết thường đúng như danh sách.

`video.mood` là trường tùy chọn, chọn cảm xúc cho nhạc nền của cả video. Tập `AUDIO_MOODS`:
`calm`, `curious`, `dramatic`, `funny`, `mysterious`, `tense`, `warm`. Prompt writer yêu cầu chọn một nhãn;
kịch bản cũ không có trường này vẫn hợp lệ và mixer chỉ dùng track `default`.

`scenes[].audio` là mapping tùy chọn. `scenes[].audio.effect` chọn hiệu ứng đặt ở đầu cảnh.
Tập `AUDIO_EFFECTS`: `whoosh`, `pop`, `hit`, `transition`, `none`. Cảnh không cần hiệu ứng thì
bỏ trống trường `audio`; `none` tắt hiệu ứng chuyển cảnh mặc định ở cảnh đó. Mixer đặt hiệu ứng
theo `start_s` đo từ WAV TTS và vẫn nhận slug tự do từ thư viện ngoài repo, nhưng kịch bản chỉ
được dùng các giá trị trong tập để khớp manifest audio đã duyệt.

Thay đổi có chủ đích so với T046: trước đây validator nhận mọi slug ASCII (ví dụ `emphasis` hoặc
`whoosh-2`). Kịch bản cũ dùng giá trị ngoài tập phải đổi sang một giá trị trên.

## Câu hỏi mở

1. ~~Ngưỡng điểm~~ Đã chốt: 4 trên thang 5.
2. Model nào làm Brand Guard (vai trò `reviewer`), và có đủ hạn mức free khi `manager` đã dùng phần lớn 50 request
   mỗi ngày (xem Phụ lục A.5)? Chưa chọn; cần để viết client gọi OpenRouter và chấm kịch bản mẫu thật.
3. Thư mục nào chứa kịch bản thật? Mẫu nằm ở `templates/`; kịch bản đã duyệt chỉ nằm trong Issue có label `loai:noi-dung`
   vì có thể chứa nội dung từ Internet (`design:79`).
4. Video dài (`format: long`) có cần trường khác với Shorts, ví dụ chương hoặc mốc thời gian?
