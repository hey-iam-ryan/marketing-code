# Video 2.5D để so sánh nội bộ

> **Chỉ so sánh nội bộ, không dùng cho nội dung đăng.** Bộ script gốc của bên thứ ba
> không kèm giấy phép, nên service này chỉ để đo và đối chiếu kỹ thuật với Video
> Factory. Không nối vào Ops/`render.request`, không đưa vào luồng duyệt/đăng, không
> xuất bản video tạo ra.

Service một lần (one-shot) dựng MP4 1080x1920 30 fps kiểu 2.5D — nhân vật cắt giấy 2D
trong set 3D Blender, Freestyle, phụ đề 1–2 chữ — từ **cùng gói** Video Factory đã
`render.done`: `script.yaml`, `voice.json`, `voice/sentence-NN.wav` và (nếu có)
`video.mp4`. Mục đích là so sánh thời gian dựng, tài nguyên và hình ảnh với Video
Factory trên cùng một gói, không chấm điểm tự động.

## Nguồn và giấy phép

Kỹ thuật dựng được chuyển thể từ bộ `2.5D_scripts` của bên thứ ba, lưu **ngoài repo**
(chỉ đọc) tại `/home/haukun/marketing-deploy/shared/ref/2.5D_scripts/`. Bộ nguồn không
kèm giấy phép; repo không sao chép nguyên file. Các file trong `video25d/` là bản viết
lại tổng quát: bỏ shot list viết cứng theo từng tập, bỏ phụ thuộc thư mục
`growkaz-stickman-studio` và font `C:/Windows/Fonts`, dùng font Linux có giấy phép OFL
(`fonts-noto-core`). Giữ lại cách dựng set, nhân vật PIL, vật liệu emission + alpha,
bóng tiếp xúc, Freestyle, camera theo marker, render on twos và phụ đề ASS 1–2 chữ.

Vì lý do giấy phép, kết quả của service này chỉ dùng để so sánh nội bộ. Quyết định
2026-11-18: **không đăng video 2.5D**; muốn dùng cho nội dung công khai phải có giấy
phép của bộ script gốc hoặc thay toàn bộ phần chuyển thể bằng code có giấy phép rõ ràng.

## Kiến trúc

```
gói Video Factory (ro)             container video-2-5d (network none, GPU1)          thư mục compare (rw)
script.yaml, voice.json,  ──>  words.py (faster-whisper, khớp chữ kịch bản)  ──>
voice/*.wav, video.mp4         shots.py (shot list theo câu, ~2 s, cắt sớm 0,12 s)
                               chars.py / textures.py (PIL, font Linux)
                               blender/scene.py (set + host + camera theo marker)
                               Blender render Cycles CUDA 720x1280, on twos
                               compose.py (upscale 1080x1920, thẻ chữ on_screen_text)
                               final.py (30 fps, ASS, audio lấy từ video.mp4)  ──> video-2-5d.mp4, report.json
host: scripts/compare_video_pipelines.py ─ docker compose run + lấy mẫu nvidia-smi ─> side-by-side.mp4, compare.json, compare.md
```

| File | Việc |
|---|---|
| `video25d/package.py` | Đọc gói chỉ đọc, từ chối symlink/đường dẫn thoát gói; lấy câu chữ từ `narration` của `script.yaml` |
| `video25d/words.py` | Word timestamps bằng faster-whisper offline, khớp với chữ kịch bản (difflib); fallback chia đều theo âm tiết |
| `video25d/shots.py` | Shot list xác định theo `content_id`: mỗi câu 1–3 shot ~2 s, mốc cắt sớm 0,12 s |
| `video25d/chars.py`, `textures.py` | Nhân vật cắt giấy và vật liệu bằng PIL, ghi PNG vào `work/` |
| `video25d/blender/scene.py` | Dựng set, host, đèn, Freestyle, camera theo marker; render `frame_step=2` |
| `video25d/compose.py` | Upscale 1080x1920, chèn thẻ chữ `visual.on_screen_text`, thanh tiến độ cảnh |
| `video25d/final.py` | Ghép 30 fps, phụ đề ASS 1–2 chữ, H.264 CRF 18, `+faststart` |
| `video25d/run.py` | Điều phối, deadline tổng, đo thời gian từng bước, ghi `report.json` |
| `spike_eevee.py` | Phép thử engine headless của phase 01 (giữ làm bằng chứng, không dùng trong pipeline) |

## Yêu cầu

- Docker + Docker Compose và NVIDIA Container Toolkit trên host; service dùng **GPU1**
  (`VIDEO_2_5D_GPU`, mặc định `1`) vì GPU0 do service khác giữ.
- Image `marketing/video-2-5d:0.1.0` build từ `services/video-2-5d/Dockerfile`
  (Blender 4.2.17 LTS tải lúc build, có kiểm tra SHA-256; ffmpeg; font Noto).
- Model faster-whisper `small` trên host tại `/srv/marketing/models/whisper`
  (`WHISPER_MODEL_HOST_DIR`, mount chỉ đọc). Image không chứa model; tải một lần trên
  host có mạng **sau khi đã build image** (đổi đường dẫn nếu operator đặt model chỗ khác):

```sh
mkdir -p /srv/marketing/models/whisper
docker run --rm --user "$(id -u):$(id -g)" \
  -e HF_HUB_OFFLINE=0 -e HF_HUB_DISABLE_XET=1 -e HF_HOME=/tmp/huggingface \
  -v /srv/marketing/models/whisper:/models \
  marketing/video-2-5d:0.1.0 \
  python -c 'from huggingface_hub import snapshot_download; snapshot_download("Systran/faster-whisper-small", local_dir="/models")'
```

Không commit model, media hay file `.env` vào repo.

## Cách chạy so sánh

Trên host, từ thư mục repo (không cần quyền root):

```sh
cd <thư-mục-repo>
docker compose -f infra/docker-compose.yml --profile video-2-5d build video-2-5d
python3 scripts/compare_video_pipelines.py vn-0201
```

Lệnh cần gói đã `render.done` trong volume `marketing_content-data` (gói được mount
`:ro`), chạy container `--rm` với `network_mode: none` và rootfs chỉ đọc, lấy mẫu
`nvidia-smi` + `docker stats` mỗi giây, rồi ghép bản cạnh nhau. `content_id` phải khớp
`^[a-z0-9][a-z0-9-]{0,63}$`; thư mục kết quả phải trống. Biến môi trường tùy chọn
(đặt trong `infra/settings.env` hoặc export trước khi chạy):

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `VIDEO_2_5D_GPU` | `1` | GPU dùng để render và lấy mẫu VRAM |
| `VIDEO_2_5D_DEADLINE_S` | `3600` | Deadline tổng của lượt dựng trong container |
| `VIDEO_2_5D_MEM_LIMIT` | `4g` | Trần RAM của container (`mem_limit`), gồm cả `tmpfs` `/tmp` |
| `WHISPER_MODEL_HOST_DIR` | `/srv/marketing/models/whisper` | Thư mục model faster-whisper trên host, mount chỉ đọc |
| `VIDEO_2_5D_OUT_HOST_DIR` | `/srv/marketing/compare` | Thư mục kết quả trên host |
| `VIDEO_2_5D_UID`, `VIDEO_2_5D_GID` | user chạy lệnh | Quyền ghi thư mục kết quả |

Container bị giới hạn thêm `cap_drop: [ALL]` và `pids_limit: 512`; Blender + ffmpeg
không cần capability nào ngoài bộ mặc định của user thường.

Kết quả trong `$VIDEO_2_5D_OUT_HOST_DIR/<content_id>/`:

- `video-2-5d.mp4` — bản 2.5D 1080x1920 30 fps;
- `video-factory.mp4` — bản sao `video.mp4` của gói (chỉ đọc, không sửa gói);
- `side-by-side.mp4` — ghép cạnh nhau 1080x960 (mỗi bên 540x960, giữ nguyên chiều cao
  nguồn), nhãn "Video Factory" và "2.5D", audio của Video Factory;
- `report.json` — engine, thời gian từng bước, số shot/frame, độ dài, lệch audio–hình,
  nguồn audio, `ai_disclosure`; có `"internal_comparison_only": true`;
- `compare.json`, `compare.md` — thông số hai video (độ phân giải, fps, độ dài, dung
  lượng), thời gian dựng, VRAM/RAM đỉnh; cũng có `"internal_comparison_only": true`.

Trong thư mục kết quả chỉ giữ file trên cùng `words.json` (mốc thời gian dùng cho phụ
đề). `work/` (frame PNG, nhân vật, texture, `scene.json`, `sentences.json`; khoảng 500 MB
mỗi lượt), `picture.mp4` và `captions.ass` là trung gian nên bị xoá khi lượt dựng thành
công. Lượt dựng lỗi thì container xoá **toàn bộ** `/out/<content_id>` của lượt đó, vì
lần chạy sau yêu cầu thư mục kết quả trống; không có gì được ghi vào gói hay volume
`marketing_content-data`. Bước xoá chỉ chạy trên đường dẫn đã kiểm tra nằm ngay trong
`/out` (không phải symlink) và dùng `shutil.rmtree` không đi theo symlink bên trong.

`report.json` thiếu cờ `internal_comparison_only: true` thì lệnh so sánh từ chối chạy
tiếp. Gói gốc được băm trước/sau; nếu đổi, lệnh báo lỗi.

## Engine: Cycles CUDA thay EEVEE

Spike phase 01 (Blender 4.2.17 LTS, headless, GPU1) cho thấy EEVEE tạo được ảnh nhưng
báo `EGL_BAD_MATCH` và VRAM GPU1 giữ nguyên 18.188 MiB ở mọi mẫu — không có bằng chứng
EEVEE dùng GPU. Cycles CUDA chọn đúng thiết bị CUDA, render 1 frame 720x1280 8 sample
trong 1,81 giây, VRAM tổng GPU1 lên đỉnh 20.011 MiB (Blender báo đỉnh riêng 728,01 MiB).
Vì vậy pipeline dùng **Cycles CUDA**, không dùng EEVEE. Chi tiết:
`plans/261118-2124-video-2-5d-compare/reports/spike.md`.

## Giới hạn

- Chỉ để so sánh nội bộ; **không dùng cho nội dung đăng** do giấy phép bộ script gốc.
  Không có đường nối vào Ops, `render.request`, luồng duyệt hay Publisher.
- Không chấm chất lượng tự động; Giám đốc tự xem `side-by-side.mp4`.
- Hình render 720x1280 on twos rồi upscale 1080x1920, nên không nét bằng render native;
  phụ đề và thẻ chữ được vẽ ở bước compose/final.
- Chạy theo lượt trên GPU1 dùng chung; VRAM trong báo cáo là tổng của GPU, không phải
  số đo riêng cho tiến trình. Không chạy song song với lượt khác trên cùng GPU.
- Whisper có thể nghe sai chữ tiếng Việt; phụ đề luôn lấy chữ từ `narration` của kịch
  bản, chỉ lấy mốc thời gian từ Whisper, và fallback chia đều khi không khớp.
- Độ dài video lệch audio quá 0,2 giây thì lượt dựng thất bại; deadline mặc định 3600
  giây.
- Service không có mạng, không có key, không đọc biến môi trường chứa bí mật; output
  chỉ ghi vào thư mục compare, không ghi vào gói hay volume `marketing_content-data`.

## Kiểm tra

```sh
python3 -m unittest discover -s services/video-2-5d -p 'test_*.py'
python3 -m unittest discover -s scripts -p 'test_*.py'
python3 scripts/check_repo.py
git diff --check
HERMES_IMAGE=placeholder/hermes:ci docker compose -f infra/docker-compose.yml \
  --profile video-2-5d config -q
```

Unit test không cần Blender, GPU hay model; chúng chỉ kiểm tra đọc gói, khớp chữ,
shot list và phụ đề.
