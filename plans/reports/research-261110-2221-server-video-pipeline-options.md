# Nghiên cứu: cách dựng Shorts kể chuyện trên server, ít token, chi phí thấp

Thời điểm: 2026-11-10 22:21 (Asia/Saigon). Bối cảnh: kênh "Biết Thêm" kể chuyện lạ có thật, hình ảnh tin tức
thật (plan `261110-2211`), dựng hoàn toàn trên server (plan `261110-2204`), trần LLM 0 USD/ngày.

## Kết luận

**Dùng ffmpeg làm bộ dựng chính, không dùng Remotion cho v1.** Thể loại kể chuyện bằng ảnh/clip tin tức chủ yếu
là: ảnh zoom/pan chậm, cắt clip, khung nhận diện, phụ đề, lời kể. ffmpeg làm hết những việc này mà không cần
Chrome, tốn ít RAM, không phí giấy phép. Đồ họa (thẻ chữ, bản đồ, timeline, khung) dựng thành ảnh PNG từ template
HTML chụp một lần, hoặc bằng Pillow. Giọng: **VieNeu-TTS** chạy CPU (kiểm lại giấy phép bản dùng). Phụ đề: lấy
thẳng từ văn bản đã biết và độ dài từng câu âm thanh, không cần nhận dạng giọng nói. LLM chỉ dùng ở 3 chỗ
(viết kịch bản, Brand Guard, caption) — khoảng **13K token/video (ước tính)**.

## Mục lục

1. So sánh bộ dựng
2. Giọng đọc tiếng Việt
3. Phụ đề
4. Token và chi phí
5. Kiến trúc đề xuất
6. Chính sách YouTube ảnh hưởng thế nào
7. Bước tiếp theo

## 1. So sánh bộ dựng

Mọi framework "code → video" (Remotion, HyperFrames, Revideo) đều chụp từng khung bằng Chrome headless rồi ghép
bằng ffmpeg. ffmpeg đứng riêng thì bỏ được Chrome nhưng không có mô hình soạn cảnh.

| Tiêu chí | Remotion | HyperFrames | Revideo | ffmpeg trực tiếp + PNG template |
|---|---|---|---|---|
| Giấy phép | Miễn phí cho cá nhân và công ty ≤ 3 nhân viên; từ 4 người cần Company License (~25 USD/seat/tháng theo nguồn thứ ba) | Apache 2.0, không phí render | MIT | LGPL/GPL (công cụ CLI), không phí |
| Chrome headless | Có | Có, tối thiểu ~4 GB RAM | Có | Không (chỉ khi chụp PNG template, vài giây) |
| RAM ước tính | Vài GB | ≥ 4 GB/render, tăng theo số worker | Vài GB | Vài trăm MB – ~1 GB |
| Hợp với ảnh zoom + clip + chữ | Tốt | Tốt | Tốt | Tốt (`zoompan`, `trim`, `overlay`, phụ đề ASS) |
| Hợp với animation đồ họa phức tạp | Rất tốt | Tốt | Tốt | Kém (chỉ ảnh tĩnh/chuyển động đơn giản) |
| Độ chín | Cao nhất, nhiều tài liệu | Mới (ra 3/2026), có skill cho agent | Kho công khai có dấu hiệu chậm cập nhật | Rất chín |

Nhận xét thẳng:

- **Remotion:** nhóm hiện có 4 thành viên trên repo → nhiều khả năng phải trả phí (Q8). Mạnh ở animation,
  nhưng thể loại này không cần nhiều animation.
- **HyperFrames:** giấy phép sạch, hợp agent, nhưng 4 GB RAM mỗi lần render cạnh Hermes (2 GB) và Ops (512 MB)
  là quá nặng nếu server nhỏ; cũng chưa có số đo 1080x1920.
- **Revideo:** giấy phép tốt nhưng phần phát triển chính chuyển sang sản phẩm thương mại Midrender; rủi ro bảo trì.
- **ffmpeg trực tiếp:** đủ cho v1 và nhẹ nhất. Nếu sau này cần animation đồ họa (v2), thêm HyperFrames **chỉ cho
  các cảnh đồ họa**, xuất clip rồi ffmpeg ghép — không đổi kiến trúc.

## 2. Giọng đọc tiếng Việt

| Phương án | Chạy CPU | Giấy phép | Ghi chú |
|---|---|---|---|
| **VieNeu-TTS v3 Turbo** | Có, ~10× nhanh hơn thời gian thực (benchmark ViTTS-Bench) | Apache 2.0 (bản 0.5B); **một biến thể 0.3B là CC BY-NC** | Benchmark độc lập xếp tốt nhất tổng thể (WER 3.3%); có clone giọng |
| F5-TTS Vietnamese | Chậm hơn | Phi thương mại | Loại vì giấy phép |
| viXTTS | Có | — | WER cao hơn, độ giống giọng không ổn định theo giọng mẫu |
| edge-tts (giọng Microsoft) | Không cần máy, gọi dịch vụ | **Không chính thức**, chưa có điều khoản cho dùng server/thương mại | Chỉ dùng thử, không dùng sản xuất |
| ZeroTTS, V-TTS | Có, rất nhanh (số liệu của tác giả) | Cần kiểm | Chưa có so sánh độc lập |

Đề xuất: T008 so **VieNeu-TTS v3 Turbo (đúng bản Apache 2.0)** với một giọng dự phòng, đo trên chính server.
Thể loại kể chuyện dựa nhiều vào nhịp và cảm xúc giọng → nghe thử là tiêu chí chính, không chỉ WER.

## 3. Phụ đề

Video Factory **đã biết chính xác văn bản** (lời kể trong kịch bản), nên không cần nhận dạng giọng nói:

1. Sinh âm thanh **theo từng câu**; độ dài file = thời gian câu → phụ đề mức câu chính xác.
2. Chia câu thành cụm 3–6 âm tiết, thời gian chia theo số âm tiết (tiếng Việt mỗi âm tiết gần đều nhau) → phụ đề
   nhảy theo cụm kiểu Shorts.
3. Xuất ASS (font đủ dấu, viền, vị trí) và đốt vào video bằng ffmpeg/libass.

Chỉ khi muốn "karaoke từng từ" chính xác mới thêm faster-whisper (`small`, int8, CPU) để căn thời gian; chưa có
benchmark căn từ tiếng Việt nên cần tự đo.

## 4. Token và chi phí

| Bước | LLM? | Ước tính token |
|---|---|---|
| Chấm ứng viên chuyện (`cheap`) | Có | ~2K/lô 10 chuyện |
| Viết kịch bản (`writer-vn`) | Có | ~4K vào + 1.5K ra |
| Brand Guard (`reviewer`) | Có | ~5K vào + 0.5K ra |
| Caption 3 nền tảng (`cheap`) | Có | ~1.5K vào + 0.3K ra |
| TTS, đồ họa, dựng, phụ đề, QA, hash | **Không** | 0 |

Tổng ~13K token/video (ước tính, đo lại khi chạy). Với model free trên OpenRouter, giới hạn là **số request/ngày**
(thiết kế: 50 request/ngày khi chưa nạp) chứ không phải token: ~3–5 request/video → đủ cho vài video/ngày nếu
Hermes không dùng hết lượt. Cách giữ ít token: prompt có Channel Bible rút gọn, research đưa vào dạng
`facts` ngắn, writer trả đúng YAML, sửa lỗi bằng thông báo cụ thể từ `scene_script.py` (không gửi lại toàn bộ).

Máy chủ: không cần GPU. Chi phí cố định là 0 nếu server hiện tại đủ RAM; không có phí giấy phép theo phương án đề xuất.

## 5. Kiến trúc đề xuất

```text
script.yaml (đã duyệt)
   │
   ├─ TTS theo câu (VieNeu, CPU) ──> wav từng câu + thời lượng
   ├─ Đồ họa: template HTML/Pillow ──> PNG (thẻ chữ, bản đồ, timeline, khung nhận diện)
   ├─ Tài nguyên: ảnh/clip có giấy phép trong /packages/<id>/assets/
   │
   ├─ ffmpeg theo cảnh: zoompan ảnh | trim+crop clip ≤ 5s | overlay khung | âm lời kể
   ├─ ffmpeg ghép cảnh + nhạc nền nhỏ + phụ đề ASS
   └─ video.mp4 (1080x1920) + captions.srt + report.json  → manifest.json
```

Container `video-factory`: Python + ffmpeg + VieNeu (+ Chromium chỉ để chụp PNG nếu dùng template HTML).
Mỗi lần một video; đặt `mem_limit` theo số đo G1.

## 6. Chính sách YouTube ảnh hưởng thế nào

- Chính sách "inauthentic content" (đổi tên từ "repetitious" ngày 15/7/2025, làm rõ ngày 16/7/2026) nhắm vào nội dung
  **chung chung, lặp lại, theo template**, và nội dung tái sử dụng không có góc nhìn riêng. Không cấm AI hay kênh không mặt.
- Hệ quả cho kiến trúc trên: template nhận diện cố định là được, nhưng **kịch bản, nhịp cảnh và hình ảnh phải khác nhau
  mỗi video**; lời kể và góc nhìn riêng phải là phần chính. Brand Guard tiêu chí `bien-doi` (plan 2211 phase 01) trực
  tiếp phục vụ điều này. Phần lớn nguồn ở đây là blog, cần đối chiếu trang chính sách chính thức của YouTube.

## 7. Bước tiếp theo

1. Sửa plan E2E phase 03 và plan 2211 phase 03: bộ dựng = ffmpeg + PNG template; Remotion bỏ khỏi v1
   (gỡ cổng Q8 khỏi đường găng, vẫn ghi nhận cho v2 nếu cần).
2. G1 đo server bằng pipeline ffmpeg + VieNeu (nhẹ hơn nhiều so với đo Remotion).
3. T008: thêm VieNeu v3 Turbo bản Apache 2.0, đo trên server, nghe thử giọng kể chuyện.
4. Cập nhật `docs/video-factory-spec.md` mục 5–6 (công cụ dựng) qua PR.

## Câu hỏi còn mở

1. Giấy phép chính xác của bản VieNeu sẽ dùng (một số fork/biến thể là CC BY-NC) — cần đọc repo gốc.
2. Số đo RAM/thời gian thật trên server của Hậu (chưa có).
3. Bảng giá Remotion hiện hành chỉ có từ nguồn thứ ba — chỉ quan trọng nếu sau này quay lại Remotion.

## Nguồn

- [Remotion License (GitHub)](https://github.com/remotion-dev/remotion/blob/main/LICENSE.md)
- [Remotion docs: license](https://remotion.dev/docs/license), [license FAQ](https://www.remotion.dev/docs/license/faq.md), [pricing](https://www.remotion.dev/docs/license/pricing)
- [Is Remotion Free? (2026)](https://autoae.online/blog/is-remotion-free)
- [HyperFrames vs Remotion (Wireflow)](https://www.wireflow.ai/blog/hyperframes-vs-remotion)
- [Remotion alternatives in 2026 (snapcn)](https://snapcn.dev/remotion-alternatives)
- [varg vs Remotion vs Hyperframes](https://docs.varg.ai/comparisons/varg-vs-remotion-vs-hyperframes)
- [HyperFrames review (DEV Community)](https://dev.to/andrew-ooo/hyperframes-review-heygens-html-to-video-for-ai-agents-170i)
- [Install HyperFrames on Linux](https://computingforgeeks.com/install-hyperframes-linux/)
- [HyperFrames producer package](https://hyperframes.heygen.com/packages/producer)
- [Revideo docs](https://docs.re.video/), [Revideo on Best of JS](https://bestofjs.org/projects/revideo)
- [VieNeu-TTS (pnnbao97)](https://github.com/pnnbao97/VieNeu-TTS), [VieNeu-TTS (duongden)](https://github.com/duongden/VieNeu-TTS)
- [F5-TTS-Vietnamese](https://github.com/nguyenthienhy/F5-TTS-Vietnamese), [V-TTS](https://github.com/tronghieuit/v-tts)
- [ZeroTTS](https://zeroweight.ai/blog/zero-tts), [Zero-Shot TTS for Vietnamese (ACL 2025)](https://aclanthology.org/2025.acl-short.81.pdf)
- [faster-whisper word timestamps](https://knightli.com/en/2026/05/01/faster-whisper-speech-to-text/), [karaoke subtitles from words](https://theneuralbase.com/faster-whisper/learn/intermediate/building-karaoke-subtitles-from-words/)
- [edge-tts README](https://cdn.jsdelivr.net/npm/@andresaya/edge-tts@1.8.0/README.md), [openai-edge-tts](https://www.sourcepulse.org/projects/1828398)
- [TechCrunch: YouTube clarifies policies around AI slop (7/2026)](https://techcrunch.com/2026/07/20/youtube-clarifies-policies-around-ai-slop-and-upsetting-videos/)
- [YouTube Inauthentic Content Policy (faceless.my)](https://faceless.my/youtube/youtube-inauthentic-content-policy-faceless-ai-2026/)
- [YouTube Shorts AI content rules (Instavar)](https://instavar.com/playbooks/distribution/youtube-shorts-ai-content-rules-monetization-2026)
