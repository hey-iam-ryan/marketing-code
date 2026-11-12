---
id: T029
title: "Schema kịch bản và Brand Guard cho thể loại kể chuyện"
stream: S2
issue: 83
status: cho-duyet
wait: [T026, T027]
---
## Mục tiêu và đầu ra
Mở rộng `scripts/scene_script.py` và `scripts/brand_guard.py`: khung kể chuyện, loại cảnh `news_image`, `news_clip`, `map_code`, `timeline_code`, danh mục giấy phép, quy tắc `BG-THIRD-PARTY`, `BG-CLIP-LEN`, `BG-NARRATED`, `BG-FACT-2SRC` thay `BG-STOCK`; Brand Guard thêm tiêu chí `bien-doi` và `an-toan-nguoi-that`.

## Tiêu chí nghiệm thu
- [ ] Mỗi quy tắc mới có test đạt và trượt
- [ ] Kịch bản cũ hợp lệ vẫn qua `check` (trừ quy tắc stock đã thay)
- [ ] 3 kịch bản thử theo Channel Bible (T027) qua `scene_script.py check`; Brand Guard ≥ 4 cho ≥ 2/3
- [ ] `docs/scene-script.md` và `templates/scene-script.example.yaml` cập nhật
- [ ] `python3 -m unittest discover -s scripts -p 'test_*.py'` đạt; không bí mật trong code

Nguồn: `plans/261110-2211-storytelling-channel-direction/phase-01-schema-and-brand-guard.md`.
