# Video 2.5D để so sánh nội bộ

Service thử nghiệm chỉ dùng để so sánh nội bộ, không đăng video. Kỹ thuật được
chuyển thể từ bộ `2.5D_scripts` của bên thứ ba (các script Blender và Tập 2);
bộ nguồn không kèm giấy phép, không sao chép nguyên file vào repo.

Image không chứa model. Tải model faster-whisper `small` một lần trên host có
mạng vào thư mục riêng, sau khi đã build image:

```sh
mkdir -p /home/haukun/marketing-deploy/shared/models/whisper
docker run --rm --user "$(id -u):$(id -g)" \
  -e HF_HUB_OFFLINE=0 -e HF_HUB_DISABLE_XET=1 -e HF_HOME=/tmp/huggingface \
  -v /home/haukun/marketing-deploy/shared/models/whisper:/models \
  marketing/video-2-5d:0.1.0 \
  python -c 'from huggingface_hub import snapshot_download; snapshot_download("Systran/faster-whisper-small", local_dir="/models")'
```

Container dựng thông thường không có mạng và mount model chỉ đọc. EEVEE không
xác nhận được GPU trên server; phép thử Cycles CUDA được ghi trong báo cáo spike.
