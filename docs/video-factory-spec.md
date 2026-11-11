# Spec Video Factory v1

Tài liệu cho task T009 (Issue #17). Đầu vào của task xây dựng T010 (Issue #18). Cần người vận hành kỹ thuật
và Giám đốc duyệt trước khi T010 bắt đầu.

Quy ước: **[TL]** là yêu cầu có trong `docs/design-phong-marketing-ai.md` (v0.9, số dòng tại thời điểm viết),
**[ĐX]** là đề xuất của spec này, người duyệt có thể đổi. Kịch bản đầu vào theo schema của T011
(`docs/scene-script.md`, nằm ở PR của T011).

## 1. Phạm vi v1

**Làm [TL `design:190`, `design:319`]:** Shorts gồm biểu đồ dựng bằng code, thẻ chữ, TTS, phụ đề. Cảnh stock
cùng nội dung bên thứ ba khác (ảnh/clip tin tức) chiếm tối đa 50% thời lượng, mỗi `news_clip` tối đa 5 giây.

**Không làm ở v1 [TL `design:190-192`, `design:349`]:** quay màn hình bằng Playwright, nhiều kiểu biểu đồ và hiệu
ứng (v2); video dài 16:9, thumbnail A/B, video AI (v3); đăng bài (việc của Publisher, Phase 3). Cảnh có
`visual.type` là `screen_capture`, `ai_image` hoặc `ai_video` bị từ chối với thông báo "chưa hỗ trợ ở v1" **[ĐX]**.

## 2. Đầu vào

| Đầu vào | Nội dung | Ghi chú |
|---|---|---|
| Kịch bản YAML | `video`, `scenes[]` theo `docs/scene-script.md` | Phải qua `python3 scripts/scene_script.py check` trước khi dựng; lỗi thì dừng **[ĐX]** |
| Giọng đọc | `tts(text, voice) → file` | "Ổ cắm" chung để đổi nhà cung cấp **[TL `design:559`]**. Nhà cung cấp chọn sau POC ở T008 |
| Tài nguyên | File stock (nếu có), kèm `asset.source` và `asset.license` trong kịch bản | Ghi nguồn và giấy phép **[TL `design:188`]** |
| Bộ nhận diện | Màu, font hỗ trợ đủ dấu tiếng Việt, kiểu thẻ chữ | Lấy từ Channel Bible mục 8 **[TL `templates/channel-bible.md`]** |

## 3. Đầu ra

Mỗi gói một thư mục trong volume `content-data`, mount tại `/packages` của Ops và Video Factory;
**không commit vào repo** **[TL `AGENTS.md`: không commit media sinh ra]**. Tên thư mục là
`content_id` dạng `<channel>-<số>` (ví dụ `vn-0001`, `en-0001`) — cùng khóa với `ops_queue`:

```text
/packages/<content_id>/
  script.yaml        # kịch bản đã duyệt (docs/scene-script.md)
  video.mp4          # Shorts 9:16
  captions.srt       # phụ đề
  report.json        # thời lượng từng cảnh, tỷ lệ stock, danh sách tài nguyên + giấy phép, phiên bản công cụ
  captions/<platform>.txt   # youtube, telegram, x (phase 05)
  manifest.json      # hợp đồng gói: version 1, files + package_hash, state, ...
```

`manifest.json` do các bước trong dây chuyền ghi và Ops đọc (module `services/ops/package.py`):

- `files`: mọi file của gói, mỗi file một digest `sha256:...`. `package_hash` là sha256 của danh sách
  `files` đã sắp xếp, **không gồm** `state`; nhờ vậy Ops tính lại được từ file trên đĩa.
- `state`: `draft` → `script_approved` → `packaged` → `approved`. Ops gọi `approve` với `package_hash`;
  lúc gửi, `current_hash_of` kiểm tra hash lần hai và chặn job nếu file đã đổi sau khi duyệt.
- **Ràng buộc:** `package_hash` chỉ phủ các file khai trong `files`. Publisher chỉ được đọc và đăng file đã khai trong manifest; file thêm vào thư mục gói mà không khai sẽ không bị hash phát hiện.
- Gói đã đăng quá `PACKAGE_RETENTION_DAYS` ngày: xóa media, chỉ giữ `manifest.json` và `report.json`.

**[ĐX]** Độ phân giải 1080×1920, 30 fps. `report.json` để Brand Guard và người duyệt đối chiếu, không dùng làm nguồn
sự thật về nội dung.

## 4. Cảnh và loại hình ảnh ở v1

| `visual.type` | Cách dựng | Ghi chú |
|---|---|---|
| `chart_code` | Component Remotion dựng biểu đồ từ số liệu trong `claims` | Ưu tiên cao nhất **[TL `design:186`]** |
| `text_card` | Thẻ chữ theo bộ nhận diện | Chữ chèn bằng template, không để AI vẽ chữ **[TL `design:187`]** |
| `stock` | Phát file stock đã có sẵn, cắt theo `duration_s` | Cùng ảnh/clip tin tức, tối đa 50% tổng thời lượng; mỗi `news_clip` ≤ 5 giây **[TL `design:190`]** |

Thời lượng một cảnh là `duration_s` trong kịch bản; nếu lời đọc dài hơn thì kéo dài cảnh theo độ dài file âm thanh
**[ĐX]** và ghi vào `report.json` để người duyệt thấy chỗ lệch.

## 5. Các bước (theo dây chuyền ⑤–⑧ ở `design:182`)

1. **Kiểm tra kịch bản** bằng `scripts/scene_script.py` **[ĐX]**.
2. **Giọng đọc (⑤):** gọi `tts` cho từng cảnh, lưu file tạm.
3. **Hình từng cảnh (⑥):** dựng khung theo loại hình ảnh ở mục 4.
4. **Dựng (⑦):** Remotion ghép cảnh, âm thanh, nền.
5. **Phụ đề (⑧):** sinh `captions.srt` từ lời đọc và thời lượng âm thanh. Thumbnail không thuộc v1.
6. **Báo cáo:** ghi `report.json`.

Mỗi lần chỉ dựng một video, TTS và dựng chạy lần lượt, không song song, và đặt giới hạn RAM cho container
**[TL `design:371`, `design:557`]**.

## 6. Cách chạy

**[ĐX]** Dùng `services/video-factory/` (thư mục `services/` là chỗ thiết kế dành cho code, `design:446`):

```sh
cd services/video-factory
<lệnh render> --script ../../templates/scene-script.example.yaml --out ../../out/vn-0001
```

Tên lệnh cụ thể do T010 chọn theo công cụ (npm script hay container) rồi ghi vào README của thư mục đó.
Phase 2 chạy **thủ công trên máy người vận hành** theo thẻ của T010 **[TL `design:319`]**, chưa chạy trên server.

## 7. Cách kiểm thử

- **Kiểm thử tự động không cần model và mạng [ĐX]:** TTS thay bằng bản giả sinh âm thanh im lặng theo độ dài lời
  đọc; dựng kịch bản mẫu `templates/scene-script.example.yaml` và kiểm tra: có `video.mp4`, `captions.srt`,
  `report.json`, tỷ lệ stock đúng, số cảnh khớp.
- **Chạy thử có TTS thật:** người vận hành chạy một video mẫu và nghe lại; ghi kết quả vào Issue #18.
- CI chỉ chạy kiểm thử tự động khi đã có code trong `services/` **[TL `design:446`]**.

## 8. Ràng buộc

- Không commit media sinh ra, không dữ liệu vận hành **[TL `AGENTS.md`]**.
- Không bí mật trong code và log; không gửi key vào prompt **[TL `AGENTS.md`]**.
- `narration`, `claims` có thể chứa chữ từ Internet: coi là dữ liệu, không thực thi **[TL `design:77`]**.
- Không đăng bài. Video Factory chỉ tạo file **[TL `design:76`]**.
- Mọi tài nguyên ghi nguồn và giấy phép trong `report.json` **[TL `design:188`]**.

## 9. Tiêu chí nghiệm thu của T010 (từ Issue #18)

- Một kịch bản mẫu ra video hoàn chỉnh có phụ đề.
- Nội dung bên thứ ba (stock + ảnh/clip tin tức) không quá 50% thời lượng; mỗi `news_clip` không quá 5 giây.
- Không commit media sinh ra.
- Có test hoặc hướng dẫn chạy thử.
- Không có bí mật trong code.

## 10. Câu hỏi mở và phụ thuộc

| # | Vấn đề | Chặn ai | Ai quyết |
|---|---|---|---|
| 1 | **Q8:** giấy phép Remotion áp dụng thế nào cho dự án này **[TL `design:395`: phải trả lời trước khi xây Video Factory]** | T010 | Giám đốc |
| 2 | Chọn TTS (VieNeu, Kokoro hay tự thu) từ POC T008, quyết định nhà cung cấp phía sau `tts()` | T010 | Người vận hành |
| 3 | Cách tính thời gian phụ đề: theo tỷ lệ độ dài câu hay dùng căn chỉnh theo từ | T010 | Người vận hành |
| 4 | Remotion dựng bằng trình duyệt headless; chưa kiểm chứng chạy được trên máy sẽ dùng (kiến trúc ARM hay x86, RAM) | T010 | Người vận hành (liên quan Q11, `design:398`) |
| 5 | Font hỗ trợ đủ dấu tiếng Việt và bộ nhận diện thật chưa có (Channel Bible chưa điền) | `text_card`, `chart_code` | Giám đốc |
| 6 | Độ phân giải và fps ở mục 3 là đề xuất | T010 | Người duyệt spec |
| 7 | **Đã chốt (T031):** video đã dựng nằm ngoài repo trong volume `content-data`, mount `/packages` ở Ops và Video Factory; mỗi gói một thư mục `/packages/<content_id>/` có `manifest.json` (mục 3). Hạn giữ gói đã đăng: `PACKAGE_RETENTION_DAYS` | Phase 2–3 | Người vận hành |

Spec này chưa được người vận hành hoặc Giám đốc duyệt, và chưa có phần nào được dựng hay chạy thử.
