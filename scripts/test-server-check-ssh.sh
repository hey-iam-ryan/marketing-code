#!/usr/bin/env bash
# Kiểm thử scripts/server-check-ssh.sh bằng bản sao repo trong thư mục tạm và stub sshpass/ssh:
#   - transport local (runner self-hosted): chạy script kiểm tra giả NGAY TẠI CHỖ, không cần SSH_*,
#     không sshpass, không docker, không vào server thật;
#   - transport ssh (mặc định): vẫn đi qua sshpass với host key nghiêm ngặt, script chép qua stdin.
# Cũng kiểm tra tên kiểm tra mới prompt-ab: dispatch, hai thư mục AB_BRIEFS_DIR/AB_REPO_DIR đi qua
# transport local, và cách scripts/server-prompt-ab-check.sh từ chối danh sách brief sai định dạng
# (chạy phần kiểm tra tham số, không gọi docker). Với docker giả, script thật kiểm tra container
# dùng một lần, volume chỉ đọc, env-file 600 đúng allowlist, NEW==OLD, release unknown/revision,
# bible của NEW lấy từ ref còn OLD dùng bản release (và fallback khi ref thiếu tệp), cùng cách báo
# cáo escape/cắt ngắn văn bản model; không chạy container thật hay gọi model.
# Dùng: bash scripts/test-server-check-ssh.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# Bản sao repo tối thiểu: SRC của script là thư mục cha của chính nó, nên script kiểm tra được thay
# bằng stub (không chạy docker, không đọc trạng thái thật của máy). Stub ghi `env` vào đường dẫn
# nhúng sẵn lúc tạo file, vì env của job KHÔNG được đi qua transport local.
REPO="$TMP/repo"
mkdir -p "$REPO/scripts"
cp "$ROOT/scripts/server-check-ssh.sh" "$REPO/scripts/"
CHECK_ENV_FILE="$TMP/check-env.txt"
cat >"$REPO/scripts/server-voice-check.sh" <<STUB
#!/usr/bin/env bash
env | sort >"$CHECK_ENV_FILE"
printf 'voice-check args=%s deploy_dir=%s\n' "\$*" "\${DEPLOY_DIR:-}" >>"$TMP/args"
printf '=====REPORT-BEGIN=====\n### voice ok\n=====REPORT-END=====\n'
STUB
cat >"$REPO/scripts/server-hardware-check.sh" <<'STUB'
#!/usr/bin/env bash
printf '=====REPORT-BEGIN=====\n### hardware fail\n=====REPORT-END=====\n'
exit 3
STUB
cat >"$REPO/scripts/server-prompt-ab-check.sh" <<STUB
#!/usr/bin/env bash
printf 'prompt-ab args=%s briefs=%s repo=%s\n' "\$*" "\${AB_BRIEFS_DIR:-}" "\${AB_REPO_DIR:-}" >>"$TMP/args"
printf '=====REPORT-BEGIN=====\n### prompt-ab ok\n=====REPORT-END=====\n'
STUB
chmod +x "$REPO/scripts/"*.sh
mkdir -p "$TMP/home"

# ssh/sshpass bị cấm ở transport local: nếu bị gọi thì ghi log và thoát 99.
FORBIDDEN="$TMP/forbidden"; mkdir -p "$FORBIDDEN"
for c in ssh sshpass; do
  cat >"$FORBIDDEN/$c" <<STUB
#!/usr/bin/env bash
printf '%s\n' "\$*" >>"$TMP/forbidden.log"
exit 99
STUB
  chmod +x "$FORBIDDEN/$c"
done

# sshpass giả cho transport ssh: ghi argv, đòi có SSHPASS (không in giá trị), đọc script từ stdin
# rồi in báo cáo giả.
BIN="$TMP/bin"; mkdir -p "$BIN"
cat >"$BIN/sshpass" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$STUB_LOG"
[ -n "${SSHPASS:-}" ] || { echo "stub: SSHPASS trống" >&2; exit 9; }
cat >"$STUB_STDIN"
printf '=====REPORT-BEGIN=====\n### ssh fake ok\n=====REPORT-END=====\n'
STUB
chmod +x "$BIN/sshpass"

PATH_BASE="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
REAL_PYTHON="$(command -v python3)"
PASS=0
FAIL=0
ok()  { PASS=$((PASS + 1)); echo "PASS: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL: $1"; sed 's/^/    /' "$TMP/out" 2>/dev/null || true; }

# HOME=$TMP để mọi DEPLOY_DIR dưới đây nằm dưới $HOME; PACKAGES_ROOT/TELEGRAM_BOT_TOKEN giả lập
# env của job (biến settings.env + secret) để chứng minh transport local không chuyển chúng đi.
run_local() {  # $@ = tham số cho script kiểm tra
  : >"$TMP/args"; : >"$TMP/forbidden.log"; : >"$CHECK_ENV_FILE"
  env -i PATH="$FORBIDDEN:$PATH_BASE" HOME="$TMP" \
    PACKAGES_ROOT=/khong-duoc-lot VIDEO_FACTORY_DIR=/khong-duoc-lot TELEGRAM_BOT_TOKEN=fake-secret-token \
    DEPLOY_TRANSPORT=local DEPLOY_DIR="$TMP/deploy" REPORT_FILE="$TMP/report.md" \
    bash "$REPO/scripts/server-check-ssh.sh" "$@" >"$TMP/out" 2>&1
}

# prompt-ab cần thêm AB_BRIEFS/AB_BRIEFS_DIR/AB_REPO_DIR; $1 = danh sách Issue, $2/$3 = hai thư mục,
# phần còn lại là tham số cho script kiểm tra.
run_local_ab() {
  local briefs="$1" briefs_dir="$2" repo_dir="$3"
  shift 3
  : >"$TMP/args"; : >"$TMP/forbidden.log"; : >"$CHECK_ENV_FILE"
  env -i PATH="$FORBIDDEN:$PATH_BASE" HOME="$TMP" \
    DEPLOY_TRANSPORT=local DEPLOY_DIR="$TMP/deploy" REPORT_FILE="$TMP/report.md" \
    AB_BRIEFS="$briefs" AB_BRIEFS_DIR="$briefs_dir" AB_REPO_DIR="$repo_dir" \
    bash "$REPO/scripts/server-check-ssh.sh" prompt-ab "$@" >"$TMP/out" 2>&1
}

# 1. Local: không cần SSH_*/SSHPASS, chạy script tại chỗ, truyền tham số và DEPLOY_DIR, ghi báo cáo.
if run_local voice check-1 120 1 \
   && grep -q "voice ok" "$TMP/report.md" \
   && grep -q "args=check-1 120 1 deploy_dir=$TMP/deploy" "$TMP/args" \
   && [ ! -s "$TMP/forbidden.log" ] \
   && grep -q "transport local" "$TMP/out"; then
  ok "local: chạy tại chỗ, đủ tham số, không SSH"; else bad "local: chạy tại chỗ"; fi

# 1b. Môi trường sạch: kiểm tra thấy HOME/DEPLOY_DIR, KHÔNG thấy secret hay biến settings.env của job.
if [ -s "$CHECK_ENV_FILE" ] \
   && grep -q "^HOME=$TMP$" "$CHECK_ENV_FILE" \
   && grep -q "^DEPLOY_DIR=$TMP/deploy$" "$CHECK_ENV_FILE" \
   && ! grep -qE '^(PACKAGES_ROOT|VIDEO_FACTORY_DIR|TELEGRAM_BOT_TOKEN)=' "$CHECK_ENV_FILE"; then
  ok "local: kiểm tra chạy trong môi trường sạch (không lộ secret/biến settings.env)"; else bad "local: môi trường sạch"; fi

# 1b2. youtube: kiểm tra Python (REMOTE_RUNNER=python3) được dispatch qua transport local.
cat >"$REPO/scripts/youtube_status.py" <<'STUB'
import sys
print("=====REPORT-BEGIN=====")
print("### youtube ok " + " ".join(sys.argv[1:]))
print("=====REPORT-END=====")
STUB
chmod +x "$REPO/scripts/youtube_status.py"
if run_local youtube check-yt 120 0 \
   && grep -q "youtube ok check-yt 120 0" "$TMP/report.md" \
   && [ ! -s "$TMP/forbidden.log" ]; then
  ok "youtube: dispatch bằng python3, chạy tại chỗ, không SSH"; else bad "youtube: dispatch"; fi

# 1c. prompt-ab: tên kiểm tra mới được dispatch và hai thư mục đi qua transport local.
mkdir -p "$TMP/ab-briefs" "$TMP/ab-repo"
if run_local_ab "346,347,360,332,345" "$TMP/ab-briefs" "$TMP/ab-repo" check-ab 120 1 \
   && grep -q "prompt-ab args=check-ab 120 1 briefs=$TMP/ab-briefs repo=$TMP/ab-repo" "$TMP/args" \
   && grep -q "prompt-ab ok" "$TMP/report.md" \
   && [ ! -s "$TMP/forbidden.log" ]; then
  ok "prompt-ab: dispatch, chuyển thư mục brief và repo"; else bad "prompt-ab: dispatch"; fi

# 1c2. Kiểm tra khác không bị ảnh hưởng bởi AB_* của job: chỉ prompt-ab kiểm tra và chuyển các
# đường dẫn này.
: >"$CHECK_ENV_FILE"
if env -i PATH="$FORBIDDEN:$PATH_BASE" HOME="$TMP" DEPLOY_TRANSPORT=local \
   DEPLOY_DIR="$TMP/deploy" REPORT_FILE="$TMP/report.md" \
   AB_BRIEFS_DIR=relative AB_REPO_DIR=relative AB_WARNINGS_FILE=relative \
   bash "$REPO/scripts/server-check-ssh.sh" voice check-ab2 120 1 >"$TMP/out" 2>&1 \
   && grep -q "voice ok" "$TMP/report.md" \
   && [ -s "$CHECK_ENV_FILE" ] \
   && ! grep -qE '^(AB_BRIEFS_DIR|AB_REPO_DIR|AB_WARNINGS_FILE)=' "$CHECK_ENV_FILE"; then
  ok "local: kiểm tra khác bỏ qua AB_* tương đối và không nhận AB_*"; else bad "local: kiểm tra khác bỏ qua AB_*"; fi

# 1d. prompt-ab: danh sách briefs sai (không phải 1–5 số Issue cách nhau dấu phẩy) bị chặn trước
# khi chạy kiểm tra.
for briefs in "346," "346,347,360,332,345,999" "346 347" "abc" "" "346,,347"; do
  if run_local_ab "$briefs" "$TMP/ab-briefs" "$TMP/ab-repo" tag 120 1; then
    bad "prompt-ab: briefs '$briefs' vẫn chạy"
  elif grep -q "AB_BRIEFS" "$TMP/out" && [ ! -s "$TMP/args" ]; then
    ok "prompt-ab: từ chối briefs '$briefs'"; else bad "prompt-ab: briefs '$briefs'"; fi
done

# 1e. server-prompt-ab-check.sh: thư mục brief sai định dạng bị từ chối trước khi gọi docker.
AB_SCRIPT="$ROOT/scripts/server-prompt-ab-check.sh"
[ -f "$AB_SCRIPT" ] || { echo "FAIL: thiếu scripts/server-prompt-ab-check.sh"; exit 1; }
AB_BRIEFS="$TMP/ab-real-briefs"
AB_REPO="$TMP/ab-real-repo"
mkdir -p "$AB_BRIEFS" "$AB_REPO/services/ops/content" "$AB_REPO/templates" "$TMP/ab-empty-repo"
printf '# mã mới\n' >"$AB_REPO/services/ops/content/text_pipeline.py"
printf '# ref bible\n' >"$AB_REPO/templates/channel-bible.vn.md"
ab_check() {  # $1 = thư mục brief; chạy phần kiểm tra tham số của script thật
  env -i PATH="$PATH_BASE" HOME="$TMP" AB_BRIEFS_DIR="$1" AB_REPO_DIR="$AB_REPO" \
    bash "$AB_SCRIPT" tag 120 1 >"$TMP/out" 2>&1
}
printf 'content_id: vn-1\n' >"$AB_BRIEFS/brief-a.yaml"
rc=0; ab_check "$AB_BRIEFS" || rc=$?
if [ "$rc" = "2" ] && grep -q "brief-<số Issue>.yaml" "$TMP/out"; then
  ok "prompt-ab: tên brief sai bị từ chối"; else bad "prompt-ab: tên brief sai (rc=$rc)"; fi

rm -f "$AB_BRIEFS"/*.yaml
for n in 1 2 3 4 5 6; do printf 'content_id: vn-%s\n' "$n" >"$AB_BRIEFS/brief-$n.yaml"; done
rc=0; ab_check "$AB_BRIEFS" || rc=$?
if [ "$rc" = "2" ] && grep -q "Tối đa 5 brief" "$TMP/out"; then
  ok "prompt-ab: quá 5 brief bị từ chối"; else bad "prompt-ab: quá 5 brief (rc=$rc)"; fi

rm -f "$AB_BRIEFS"/*.yaml
rc=0; ab_check "$AB_BRIEFS" || rc=$?
if [ "$rc" = "2" ] && grep -q "Không có tệp brief" "$TMP/out"; then
  ok "prompt-ab: thư mục brief rỗng bị từ chối"; else bad "prompt-ab: brief rỗng (rc=$rc)"; fi

printf 'content_id: vn-1\n' >"$AB_BRIEFS/brief-1.yaml"
head -c 65537 /dev/zero | tr '\0' 'a' >>"$AB_BRIEFS/brief-1.yaml"
rc=0; ab_check "$AB_BRIEFS" || rc=$?
if [ "$rc" = "2" ] && grep -q "64 KB" "$TMP/out"; then
  ok "prompt-ab: brief quá 64 KB bị từ chối"; else bad "prompt-ab: brief quá 64 KB (rc=$rc)"; fi

rc=0
env -i PATH="$PATH_BASE" HOME="$TMP" AB_BRIEFS_DIR=relative AB_REPO_DIR="$AB_REPO" \
  bash "$AB_SCRIPT" tag 120 1 >"$TMP/out" 2>&1 || rc=$?
if [ "$rc" = "2" ] && grep -q "AB_BRIEFS_DIR" "$TMP/out"; then
  ok "prompt-ab: AB_BRIEFS_DIR tương đối bị từ chối"; else bad "prompt-ab: AB_BRIEFS_DIR (rc=$rc)"; fi

rc=0
env -i PATH="$PATH_BASE" HOME="$TMP" AB_BRIEFS_DIR="$AB_BRIEFS" AB_REPO_DIR="$TMP/ab-empty-repo" \
  bash "$AB_SCRIPT" tag 120 1 >"$TMP/out" 2>&1 || rc=$?
if [ "$rc" = "2" ] && grep -q "text_pipeline.py" "$TMP/out"; then
  ok "prompt-ab: AB_REPO_DIR thiếu mã mới bị từ chối"; else bad "prompt-ab: AB_REPO_DIR (rc=$rc)"; fi

rc=0
env -i PATH="$PATH_BASE" HOME="$TMP" AB_BRIEFS_DIR="$AB_BRIEFS" AB_REPO_DIR=relative \
  bash "$AB_SCRIPT" tag 120 1 >"$TMP/out" 2>&1 || rc=$?
if [ "$rc" = "2" ] && grep -q "AB_REPO_DIR" "$TMP/out"; then
  ok "prompt-ab: AB_REPO_DIR tương đối bị từ chối"; else bad "prompt-ab: AB_REPO_DIR tương đối (rc=$rc)"; fi

rc=0
env -i PATH="$PATH_BASE" HOME="$TMP" AB_BRIEFS_DIR="$AB_BRIEFS" AB_REPO_DIR="$AB_REPO" \
  AB_WARNINGS_FILE=relative \
  bash "$AB_SCRIPT" tag 120 1 >"$TMP/out" 2>&1 || rc=$?
if [ "$rc" = "2" ] && grep -q "AB_WARNINGS_FILE" "$TMP/out"; then
  ok "prompt-ab: AB_WARNINGS_FILE tương đối bị từ chối"; else bad "prompt-ab: AB_WARNINGS_FILE (rc=$rc)"; fi

# 1f. server-prompt-ab-check.sh với docker giả: kiểm tra image dùng một lần, volume, env-file và
# thứ tự A/B không lộ đáp án. Không chạy container thật và không gọi model.
FAKE_BIN="$TMP/fake-docker"
mkdir -p "$FAKE_BIN"
cat >"$FAKE_BIN/docker" <<'PY'
#!/usr/bin/env python3
import os
import shutil
import subprocess
import sys

args = sys.argv[1:]
log_path = os.environ["FAKE_DOCKER_LOG"]
with open(log_path, "a", encoding="utf-8") as handle:
    handle.write(" ".join(args) + "\n")
if not args:
    sys.exit(0)
if args[0] == "compose":
    print("ops-fake")
elif args[0] == "inspect":
    fmt = args[2] if len(args) > 2 else ""
    if "Config.Env" in fmt:
        print(open(os.environ["FAKE_OPS_ENV_FILE"], encoding="utf-8").read(), end="")
    elif "com.docker.compose.project.working_dir" in fmt:
        print(os.environ.get("FAKE_WORKING_DIR", ""))
    elif "org.opencontainers.image.revision" in fmt:
        print(os.environ.get("FAKE_REVISION", ""))
    elif ".Image" in fmt:
        print("sha256:fakeopsimage")
    else:
        print("")
elif args[0] == "cp":
    shutil.copytree(os.environ["FAKE_IMAGE_CONTENT"], args[2], dirs_exist_ok=True)
elif args[0] == "run":
    mount = ""
    for index, arg in enumerate(args):
        if arg == "--env-file" and index + 1 < len(args):
            source = args[index + 1]
            shutil.copyfile(source, os.environ["FAKE_ENV_CAPTURE"])
            with open(os.environ["FAKE_ENV_MODE"], "w", encoding="utf-8") as handle:
                handle.write(oct(os.stat(source).st_mode & 0o777))
        if arg == "-v" and index + 1 < len(args):
            parts = args[index + 1].rsplit(":", 2)
            if len(parts) >= 2 and parts[1] == "/work":
                mount = parts[0]
    if mount and os.path.isdir(mount):
        for root, _, files in os.walk(mount):
            for name in files:
                if name in ("env", "ops-env.raw") or name.endswith(".raw"):
                    with open(log_path, "a", encoding="utf-8") as handle:
                        handle.write(f"MOUNT-LEAK {os.path.join(root, name)}\n")
                elif name == "channel-bible.vn.md":
                    rel = os.path.relpath(os.path.join(root, name), mount)
                    with open(log_path, "a", encoding="utf-8") as handle:
                        handle.write(f"BIBLE-COPY {rel}\n")
    report = sys.stdin.buffer.read()
    report_path = os.environ["FAKE_REPORT_SCRIPT"]
    with open(report_path, "wb") as handle:
        handle.write(report)
    env = {
        "PATH": os.environ["FAKE_PIPELINE_BIN"] + ":" + os.environ["FAKE_PATH_BASE"],
        "HOME": os.environ.get("FAKE_REPORT_HOME") or os.environ.get("HOME", ""),
        "LD_LIBRARY_PATH": os.environ.get("LD_LIBRARY_PATH", ""),
        "PROMPT_AB_WORK": mount,
        "PROMPT_AB_APP_ROOT": os.environ["FAKE_APP_ROOT"],
    }
    python = os.environ.get("FAKE_PYTHON") or sys.executable
    extra = args[args.index("-") + 1:] if "-" in args else args[-2:]
    proc = subprocess.run(
        [python, report_path, *extra],
        env=env, capture_output=True, text=True,
    )
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    sys.exit(proc.returncode)
elif args[0] == "rm":
    pass
PY
chmod +x "$FAKE_BIN/docker"
cat >"$FAKE_BIN/timeout" <<'STUB'
#!/usr/bin/env bash
shift
exec "$@"
STUB
chmod +x "$FAKE_BIN/timeout"

# Dây chuyền chữ giả: mỗi lượt ghi một script.yaml có văn bản "độc" (đóng </details>, dấu báo cáo,
# dòng rất dài) để kiểm tra báo cáo escape/cắt ngắn và không lộ đáp án ngoài <details>.
FAKE_PIPELINE_BIN="$TMP/fake-pipeline-bin"
mkdir -p "$FAKE_PIPELINE_BIN"
cat >"$FAKE_PIPELINE_BIN/python3" <<STUB
#!/usr/bin/env bash
out=""
bible=""
prev=""
for arg in "\$@"; do
  [ "\$prev" = "--out" ] && out="\$arg"
  [ "\$prev" = "--bible" ] && bible="\$arg"
  prev="\$arg"
done
[ -n "\$out" ] || exit 1
[ -f "\$bible" ] && exists=yes || exists=no
printf '%s bible=%s exists=%s\n' "\$PWD" "\$bible" "\$exists" >>"$TMP/bible.log"
mkdir -p "\$out/vn-1"
long="\$(printf 'x%.0s' {1..600})"
{
  printf 'video:\n'
  printf '  title: "%s"\n' '</details> =====REPORT-END===== <b>EVIL</b>'
  printf '  hook: "%s"\n' '<script>alert(1)</script>'
  printf 'scenes:\n'
  printf '  - narration: "%s </details>"\n' "\$long"
} >"\$out/vn-1/script.yaml"
printf '%s\n' '{"content_id": "vn-1", "brand_guard": {"score": 4, "threshold": 4}, "writer_attempts": 1, "requests": {"writer-vn": 2, "reviewer": 1}}'
STUB
chmod +x "$FAKE_PIPELINE_BIN/python3"
FAKE_APP_ROOT="$TMP/fake-app"
mkdir -p "$FAKE_APP_ROOT/scripts" "$FAKE_APP_ROOT/templates"
printf '# app scene\n' >"$FAKE_APP_ROOT/scripts/scene_script.py"
printf '# app guard\n' >"$FAKE_APP_ROOT/scripts/brand_guard.py"
printf '# app bible\n' >"$FAKE_APP_ROOT/templates/channel-bible.vn.md"

AB_RUN_BRIEFS="$TMP/ab-run-briefs"
mkdir -p "$AB_RUN_BRIEFS"
printf 'content_id: vn-1\n' >"$AB_RUN_BRIEFS/brief-346.yaml"
AB_WARNINGS="$TMP/ab-warnings.md"
printf -- 'Issue #999: thiếu label loai:noi-dung.\n' >"$AB_WARNINGS"
AB_DEPLOY="$TMP/ab-deploy"
mkdir -p "$AB_DEPLOY/current/infra" "$AB_DEPLOY/current/scripts" "$AB_DEPLOY/current/templates"
printf '# old scene\n' >"$AB_DEPLOY/current/scripts/scene_script.py"
printf '# old guard\n' >"$AB_DEPLOY/current/scripts/brand_guard.py"
printf '# old bible\n' >"$AB_DEPLOY/current/templates/channel-bible.vn.md"
FAKE_IMAGE_SAME="$TMP/fake-image-same"
FAKE_IMAGE_DIFF="$TMP/fake-image-diff"
mkdir -p "$FAKE_IMAGE_SAME" "$FAKE_IMAGE_DIFF"
cp "$AB_REPO/services/ops/content/text_pipeline.py" "$FAKE_IMAGE_SAME/"
printf '# prompt khác\n' >"$FAKE_IMAGE_DIFF/text_pipeline.py"
FAKE_OPS_ENV_FILE="$TMP/fake-ops-env.txt"
printf '%s\n' 'TEXT_LLM_PROVIDER=openrouter' 'MODEL_WRITER_VN=vendor/writer:free' \
  'MODEL_REVIEWER=other/reviewer:free' 'TEXT_LLM_MAX_REQUESTS=4' \
  'OPENROUTER_API_KEY=sk-or-test-secret' 'GITHUB_TOKEN=gh-test-secret' \
  'TELEGRAM_BOT_TOKEN=tg-test-secret' 'YOUTUBE_CLIENT_SECRET=yt-test-secret' \
  'FACEBOOK_PAGE_TOKEN=fb-test-secret' >"$FAKE_OPS_ENV_FILE"
FAKE_OPS_ENV_OPENCODE="$TMP/fake-ops-env-opencode.txt"
printf '%s\n' 'TEXT_LLM_PROVIDER=opencode-go' 'MODEL_WRITER_VN=deepseek-v4.1-flash' \
  'MODEL_REVIEWER=kimi-k3' 'OPENCODE_API_KEY=oc-test-secret' \
  'OPENROUTER_API_KEY=sk-or-test-secret' 'GITHUB_TOKEN=gh-test-secret' \
  'TELEGRAM_BOT_TOKEN=tg-test-secret' >"$FAKE_OPS_ENV_OPENCODE"
FAKE_OPS_ENV_BOGUS="$TMP/fake-ops-env-bogus.txt"
printf '%s\n' 'TEXT_LLM_PROVIDER=bogus' 'OPENROUTER_API_KEY=sk-or-test-secret' \
  >"$FAKE_OPS_ENV_BOGUS"

run_ab_fake() {  # $1 = content image; $2 = working_dir label; $3 = revision; $4 = tệp env của ops; $5 = repo của ref
  local image="$1" working_dir="$2" revision="${3:-}" ops_env="${4:-$FAKE_OPS_ENV_FILE}" \
    repo_dir="${5:-$AB_REPO}"
  : >"$TMP/docker.log"; : >"$TMP/bible.log"
  rm -f "$TMP/env.capture" "$TMP/env.mode"
  env -i PATH="$FAKE_BIN:$PATH_BASE" HOME="$TMP" LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}" DEPLOY_DIR="$AB_DEPLOY" \
    AB_BRIEFS_DIR="$AB_RUN_BRIEFS" AB_REPO_DIR="$repo_dir" AB_WARNINGS_FILE="$AB_WARNINGS" \
    FAKE_DOCKER_LOG="$TMP/docker.log" FAKE_REPORT_SCRIPT="$TMP/report-inner.py" \
    FAKE_PIPELINE_BIN="$FAKE_PIPELINE_BIN" FAKE_APP_ROOT="$FAKE_APP_ROOT" \
    FAKE_PATH_BASE="$PATH_BASE" FAKE_PYTHON="$REAL_PYTHON" FAKE_REPORT_HOME="$HOME" \
    FAKE_ENV_CAPTURE="$TMP/env.capture" FAKE_ENV_MODE="$TMP/env.mode" \
    FAKE_IMAGE_CONTENT="$image" FAKE_OPS_ENV_FILE="$ops_env" \
    FAKE_WORKING_DIR="$working_dir" FAKE_REVISION="$revision" \
    bash "$AB_SCRIPT" tag 120 1 >"$TMP/out" 2>&1
}

if run_ab_fake "$FAKE_IMAGE_SAME" "/srv/marketing-deploy/releases/abc1234def/infra"; then
  bad "prompt-ab: NEW==OLD vẫn chạy"
elif grep -q "ref has the same prompts as the deployed release; run it on the prompt branch" "$TMP/out" \
     && ! grep -q "^run " "$TMP/docker.log"; then
  ok "prompt-ab: NEW==OLD dừng trước khi chạy container"; else bad "prompt-ab: NEW==OLD"; fi

if run_ab_fake "$FAKE_IMAGE_DIFF" "/srv/marketing-deploy/releases/abc1234def/infra"; then
  if grep -q -- "--rm" "$TMP/docker.log" \
     && grep -q -- "--user" "$TMP/docker.log" \
     && grep -q "sha256:fakeopsimage" "$TMP/docker.log" \
     && grep -q -- ":/app/scripts/scene_script.py:ro" "$TMP/docker.log" \
     && grep -q -- ":/app/scripts/brand_guard.py:ro" "$TMP/docker.log" \
     && grep -q -- ":/app/templates/channel-bible.vn.md:ro" "$TMP/docker.log" \
     && grep -q -- "--env-file" "$TMP/docker.log" \
     && ! grep -qE ':/packages|:/data' "$TMP/docker.log" \
     && ! grep -q "^MOUNT-LEAK" "$TMP/docker.log" \
     && grep -q "abc1234" "$TMP/docker.log" \
     && [ "$(cat "$TMP/env.mode")" = "0o600" ] \
     && grep -q '^TEXT_LLM_PROVIDER=openrouter$' "$TMP/env.capture" \
     && grep -q '^MODEL_WRITER_VN=vendor/writer:free$' "$TMP/env.capture" \
     && grep -q '^MODEL_REVIEWER=other/reviewer:free$' "$TMP/env.capture" \
     && grep -q '^OPENROUTER_API_KEY=sk-or-test-secret$' "$TMP/env.capture" \
     && ! grep -qE '^(GITHUB_TOKEN|TELEGRAM_BOT_TOKEN|YOUTUBE_CLIENT_SECRET|FACEBOOK_PAGE_TOKEN)=' "$TMP/env.capture" \
     && ! grep -q "sk-or-test-secret" "$TMP/out"; then
    ok "prompt-ab: container một lần, volume chỉ đọc, env-file 600 đúng allowlist"; else
    bad "prompt-ab: container một lần/env-file"
  fi

  # Bible: NEW nhận bản sao templates/channel-bible.vn.md của ref cạnh mã mới; OLD giữ bible của
  # release; header nói rõ nguồn mà không hé ánh xạ A/B.
  if [ "$(grep -c ' bible=' "$TMP/bible.log")" = "2" ] \
     && grep -q " bible=$FAKE_APP_ROOT/templates/channel-bible.vn.md exists=yes$" "$TMP/bible.log" \
     && grep -qE " bible=.*/new/channel-bible.vn.md exists=yes$" "$TMP/bible.log" \
     && grep -q '^BIBLE-COPY new/channel-bible.vn.md$' "$TMP/docker.log" \
     && grep -q "bible: OLD dùng bản của release đang chạy, NEW dùng templates/channel-bible.vn.md của ref" "$TMP/out"; then
    ok "prompt-ab: NEW dùng bible của ref, OLD dùng bible của release"; else
    bad "prompt-ab: bible của NEW/OLD"
  fi

  # Văn bản model trong báo cáo: </details> và dấu báo cáo bị escape/thay, mỗi lời kể bị cắt ngắn,
  # đáp án chỉ nằm sau <details>.
  if [ "$(grep -c '</details>' "$TMP/out")" = "1" ] \
     && grep -q '&lt;/details&gt;' "$TMP/out" \
     && grep -q '===== REPORT =====' "$TMP/out" \
     && ! grep -q '</details> =====REPORT-END=====' "$TMP/out" \
     && [ "$(grep -c '^=====REPORT-END=====$' "$TMP/out")" = "1" ] \
     && grep -q '^\*\*Brief bị bỏ qua:\*\*$' "$TMP/out" \
     && grep -q '^- Issue #999: thiếu label loai:noi-dung\.$' "$TMP/out" \
     && awk '/^  [0-9]+\. /{ if (length($0) > 520) exit 1 }' "$TMP/out" \
     && awk '/^<details>/{seen=1} /^\| 1 \(#346\) \|/{ if (!seen) exit 1; found=1 } END{exit !found}' "$TMP/out"; then
    ok "prompt-ab: báo cáo escape/cắt ngắn văn bản model, đáp án trong <details>"; else
    bad "prompt-ab: vệ sinh báo cáo"
  fi
else
  bad "prompt-ab: container một lần (rc=$?)"
fi

# 1f2. Ref không có templates/channel-bible.vn.md: NEW dùng bible của release như OLD, header ghi rõ.
AB_REPO_NO_BIBLE="$TMP/ab-repo-no-bible"
mkdir -p "$AB_REPO_NO_BIBLE/services/ops/content"
printf '# mã mới\n' >"$AB_REPO_NO_BIBLE/services/ops/content/text_pipeline.py"
if run_ab_fake "$FAKE_IMAGE_DIFF" "/srv/marketing-deploy/releases/abc1234def/infra" "" \
   "$FAKE_OPS_ENV_FILE" "$AB_REPO_NO_BIBLE"; then
  if [ "$(grep -c " bible=$FAKE_APP_ROOT/templates/channel-bible.vn.md exists=yes$" "$TMP/bible.log")" = "2" ] \
     && ! grep -q '^BIBLE-COPY ' "$TMP/docker.log" \
     && grep -q "bible: OLD và NEW cùng dùng bản của release đang chạy vì ref không có templates/channel-bible.vn.md" "$TMP/out"; then
    ok "prompt-ab: ref thiếu bible thì NEW dùng bible của release, header ghi rõ"; else
    bad "prompt-ab: fallback bible của ref"
  fi
else
  bad "prompt-ab: fallback bible của ref (rc=$?)"
fi

if run_ab_fake "$FAKE_IMAGE_DIFF" "" ""; then
  if grep -qE " unknown (ref|deployed)$" "$TMP/docker.log"; then
    ok "prompt-ab: release không rõ thì ghi unknown"; else bad "prompt-ab: release unknown"; fi
else
  bad "prompt-ab: release unknown (rc=$?)"
fi

if run_ab_fake "$FAKE_IMAGE_DIFF" "" "fedcba98765"; then
  if grep -qE " fedcba9 (ref|deployed)$" "$TMP/docker.log"; then
    ok "prompt-ab: release lấy từ label revision của image"; else bad "prompt-ab: release theo revision"; fi
else
  bad "prompt-ab: release theo revision (rc=$?)"
fi

if run_ab_fake "$FAKE_IMAGE_DIFF" "/srv/marketing-deploy/releases/abc1234def/infra" "" \
   "$FAKE_OPS_ENV_OPENCODE"; then
  if grep -q '^TEXT_LLM_PROVIDER=opencode-go$' "$TMP/env.capture" \
     && grep -q '^OPENCODE_API_KEY=oc-test-secret$' "$TMP/env.capture" \
     && ! grep -q '^OPENROUTER_API_KEY=' "$TMP/env.capture" \
     && ! grep -q 'oc-test-secret' "$TMP/out"; then
    ok "prompt-ab: provider opencode-go chỉ nhận OPENCODE_API_KEY"; else
    bad "prompt-ab: key theo provider opencode-go"
  fi
else
  bad "prompt-ab: provider opencode-go (rc=$?)"
fi

if run_ab_fake "$FAKE_IMAGE_DIFF" "/srv/marketing-deploy/releases/abc1234def/infra" "" \
   "$FAKE_OPS_ENV_BOGUS"; then
  bad "prompt-ab: provider lạ vẫn chạy"
elif grep -q "TEXT_LLM_PROVIDER không hợp lệ" "$TMP/out" \
     && ! grep -q "^run " "$TMP/docker.log"; then
  ok "prompt-ab: provider lạ bị từ chối trước khi chạy container"; else bad "prompt-ab: provider lạ"; fi

# 2. Local: mã thoát của script kiểm tra được giữ nguyên, báo cáo vẫn ghi dù thất bại.
rc=0; run_local hardware tag 60 0 || rc=$?
if [ "$rc" = "3" ] && grep -q "hardware fail" "$TMP/report.md" && [ ! -s "$TMP/forbidden.log" ]; then
  ok "local: giữ mã thoát của kiểm tra"; else bad "local: mã thoát (nhận $rc)"; fi

# 3. Local: DEPLOY_DIR tương đối bị từ chối trước khi chạy kiểm tra.
: >"$TMP/args"
if env -i PATH="$FORBIDDEN:$PATH_BASE" HOME="$TMP" DEPLOY_TRANSPORT=local \
   DEPLOY_DIR=srv/app REPORT_FILE="$TMP/report.md" \
   bash "$REPO/scripts/server-check-ssh.sh" voice tag 60 0 >"$TMP/out" 2>&1; then
  bad "local: DEPLOY_DIR không hợp lệ vẫn chạy"
elif grep -q "DEPLOY_DIR" "$TMP/out" && [ ! -s "$TMP/args" ]; then
  ok "local: DEPLOY_DIR không hợp lệ bị từ chối"; else bad "local: DEPLOY_DIR không hợp lệ"; fi

# 3b. '..', '.', '//', '/' cuối, chính $HOME và ngoài $HOME đều bị từ chối trước khi chạy kiểm tra.
for bad_dir in "$TMP/../x" "$TMP/./x" "$TMP//x" "$TMP/x/" "$TMP" "/tmp/ngoai-home"; do
  : >"$TMP/args"
  if env -i PATH="$FORBIDDEN:$PATH_BASE" HOME="$TMP" DEPLOY_TRANSPORT=local \
       DEPLOY_DIR="$bad_dir" REPORT_FILE="$TMP/report.md" \
       bash "$REPO/scripts/server-check-ssh.sh" voice tag 60 0 >"$TMP/out" 2>&1; then
    bad "local: từ chối DEPLOY_DIR '$bad_dir' (vẫn chạy)"
  elif ! grep -q "DEPLOY_DIR" "$TMP/out" || [ -s "$TMP/args" ]; then
    bad "local: từ chối DEPLOY_DIR '$bad_dir'"
  else
    ok "local: từ chối DEPLOY_DIR '$bad_dir'"
  fi
done

# 4. Transport lạ: từ chối, không chạy kiểm tra.
: >"$TMP/args"
if env -i PATH="$FORBIDDEN:$PATH_BASE" HOME="$TMP/home" DEPLOY_TRANSPORT=bogus \
   REPORT_FILE="$TMP/report.md" STUB_ARGS="$TMP/args" \
   bash "$REPO/scripts/server-check-ssh.sh" voice tag 60 0 >"$TMP/out" 2>&1; then
  bad "transport không hợp lệ vẫn chạy"
elif grep -q "DEPLOY_TRANSPORT" "$TMP/out" && [ ! -s "$TMP/args" ]; then
  ok "transport không hợp lệ: từ chối"; else bad "transport không hợp lệ"; fi

# 5. Kiểm tra không hỗ trợ và tham số lạ vẫn bị chặn trước khi vào transport (mã thoát 2).
rc=0; env -i PATH="$PATH_BASE" HOME="$TMP/home" \
  bash "$REPO/scripts/server-check-ssh.sh" bogus tag 60 0 >"$TMP/out" 2>&1 || rc=$?
if [ "$rc" = "2" ]; then ok "kiểm tra không hỗ trợ: thoát 2"; else bad "kiểm tra không hỗ trợ (nhận $rc)"; fi
rc=0; env -i PATH="$PATH_BASE" HOME="$TMP/home" \
  bash "$REPO/scripts/server-check-ssh.sh" voice Bad_ARG 60 0 >"$TMP/out" 2>&1 || rc=$?
if [ "$rc" = "2" ]; then ok "tham số lạ: thoát 2"; else bad "tham số lạ (nhận $rc)"; fi

# 6. Transport ssh vẫn như cũ: cần SSH_*, host key nghiêm ngặt, script chép qua stdin, không lộ mật khẩu.
: >"$TMP/log"
rc=0
env -i PATH="$BIN:$PATH_BASE" HOME="$TMP/home" \
  SSH_HOST=example.test SSH_USER=deploy SSHPASS=pw-secret-xyz SSH_PORT=2222 \
  SSH_KNOWN_HOSTS="example.test ssh-ed25519 AAAAfake" \
  REPORT_FILE="$TMP/report-ssh.md" STUB_LOG="$TMP/log" STUB_STDIN="$TMP/stdin.sh" \
  bash "$REPO/scripts/server-check-ssh.sh" voice tag 60 0 >"$TMP/out" 2>&1 || rc=$?
if [ "$rc" = "0" ] && grep -q -- "-p 2222" "$TMP/log" \
   && grep -q "StrictHostKeyChecking=yes" "$TMP/log" \
   && grep -q "UserKnownHostsFile=" "$TMP/log" \
   && grep -q "voice-check args" "$TMP/stdin.sh" \
   && grep -q "ssh fake ok" "$TMP/report-ssh.md" \
   && ! grep -q "pw-secret-xyz" "$TMP/log" "$TMP/out"; then
  ok "ssh: sshpass, host key nghiêm ngặt, script qua stdin"; else bad "ssh: transport ssh (rc=$rc)"; fi

# 7. Transport ssh thiếu SSH_HOST: dừng trước khi kết nối.
rc=0
env -i PATH="$BIN:$PATH_BASE" HOME="$TMP/home" REPORT_FILE="$TMP/report-ssh.md" \
  bash "$REPO/scripts/server-check-ssh.sh" voice tag 60 0 >"$TMP/out" 2>&1 || rc=$?
if [ "$rc" = "1" ] && grep -q "SSH_HOST" "$TMP/out"; then
  ok "ssh: thiếu SSH_HOST thì dừng"; else bad "ssh: thiếu SSH_HOST (nhận $rc)"; fi

echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
