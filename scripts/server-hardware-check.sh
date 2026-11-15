#!/usr/bin/env bash
# Ghi phần cứng server cho quyết định tạo hình AI trên server (T045, Issue #214).
# Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh (gọi từ .github/workflows/server-check.yml)
# chép file này vào file tạm trên server rồi chạy `bash <file> <tag> <timeout_s> <keep>`.
#
# Chỉ đọc: CPU, RAM, đĩa, GPU (lspci, nvidia-smi nếu có), runtime GPU của Docker và RAM đang dùng của
# các container trong project compose này. Không in hostname, IP, đường dẫn home, biến môi trường hay
# container của project khác; không đổi gì trên server. In báo cáo Markdown giữa hai dòng đánh dấu.
set -uo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
have() { command -v "$1" >/dev/null 2>&1; }
field() { lscpu 2>/dev/null | awk -F: -v k="$1" '$1 == k { sub(/^[ \t]+/, "", $2); print $2; exit }'; }

cpu_model="$(field 'Model name')"
sockets="$(field 'Socket(s)')"
cores="$(field 'Core(s) per socket')"
threads="$(nproc 2>/dev/null || echo '?')"
arch="$(uname -m)"
flags="$(grep -m1 '^flags' /proc/cpuinfo 2>/dev/null || true)"
simd=""
for f in avx avx2 avx512f avx512_vnni amx_tile; do
  [[ " $flags " == *" $f "* ]] && simd="$simd $f"
done
load="$(cut -d' ' -f1-3 /proc/loadavg 2>/dev/null || echo '?')"

mem_line="$(free -m 2>/dev/null | awk '/^Mem:/ {printf "tổng %.1f GB, còn dùng được %.1f GB", $2/1024, $7/1024}')"
swap_line="$(free -m 2>/dev/null | awk '/^Swap:/ {printf "%.1f GB", $2/1024}')"
disk_line="$(df -h --output=size,avail "$DEPLOY_DIR" 2>/dev/null | awk 'NR==2 {print "tổng " $1 ", trống " $2}')"
docker_root="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"
docker_disk=""
[ -n "$docker_root" ] && docker_disk="$(df -h --output=avail "$docker_root" 2>/dev/null | awk 'NR==2 {print $1}')"

gpu_pci=""
if have lspci; then
  gpu_pci="$(lspci 2>/dev/null | grep -i -E 'vga|3d controller|display' | sed -E 's/^[0-9a-f:.]+ //' || true)"
else
  gpu_pci="(không có lệnh lspci)"
fi
nvidia=""
if have nvidia-smi; then
  nvidia="$(nvidia-smi --query-gpu=name,memory.total,memory.used,utilization.gpu,driver_version --format=csv,noheader 2>&1 | head -n 4)"
fi
runtimes="$(docker info --format '{{range $k, $v := .Runtimes}}{{$k}} {{end}}' 2>/dev/null || echo '?')"

# RAM đang dùng của các container trong project compose này (không liệt kê project khác).
used_mib=0
ours=""
if cd "$DEPLOY_DIR/current/infra" 2>/dev/null; then
  ids="$(docker compose --profile video ps -q 2>/dev/null || true)"
  if [ -n "$ids" ]; then
    # shellcheck disable=SC2086
    ours="$(docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' $ids 2>/dev/null \
      | awk '{ svc = $1; sub(/^marketing-/, "", svc); sub(/-[0-9]+$/, "", svc); v = $2; u = $2; gsub(/[0-9.]/, "", u); gsub(/[A-Za-z]/, "", v)
               m = 1; if (u == "KiB" || u == "kB") m = 1 / 1024; else if (u == "GiB" || u == "GB") m = 1024
               printf "%s %.0f\n", svc, v * m }')"
    used_mib="$(printf '%s\n' "$ours" | awk '{ s += $2 } END { printf "%.0f", s }')"
  fi
fi

echo "=====REPORT-BEGIN====="
cat <<EOF
### Phần cứng server (T045)

| Mục | Giá trị |
|---|---|
| CPU | ${cpu_model:-?} · ${sockets:-?} socket × ${cores:-?} nhân, ${threads} luồng · \`${arch}\` |
| Lệnh SIMD | ${simd:- không thấy AVX} |
| Tải trung bình (1/5/15 phút) | ${load} |
| RAM | ${mem_line:-?} · swap ${swap_line:-?} |
| Đĩa (thư mục deploy) | ${disk_line:-?} · thư mục Docker trống ${docker_disk:-?} |
| GPU (PCI) | $(printf '%s' "${gpu_pci:-không thấy}" | tr '\n' ';' | sed 's/;$//; s/;/<br>/g') |
| NVIDIA: tên, VRAM, đang dùng, tải, driver | $(if [ -n "$nvidia" ]; then printf '%s' "$nvidia" | tr '\n' ';' | sed 's/;$//; s/;/<br>/g'; else echo "không có nvidia-smi"; fi) |
| Runtime Docker | ${runtimes} |
| RAM project marketing đang dùng | ${used_mib} MiB |

<details><summary>RAM từng service (MiB)</summary>

\`\`\`
${ours:-không đọc được}
\`\`\`
</details>
EOF
echo "=====REPORT-END====="
