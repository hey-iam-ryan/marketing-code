#!/usr/bin/env python3
"""Kiểm tra cấu hình dashboard Hermes qua Tailscale trước khi deploy.

Chỉ dùng thư viện chuẩn, không source settings.env thành mã shell và không in giá trị
bí mật. Đầu ra là các dòng TAB: ``OK\tnhãn`` hoặc ``FAIL\tnhãn\tlý do`` để
scripts/deploy.sh và scripts/verify-hermes.sh dùng chung một logic.

Dùng:
    python3 scripts/dashboard_config.py --settings /path/settings.env \
        --secrets-dir /path/shared/secrets
    python3 scripts/dashboard_config.py --settings /path/settings.env --runtime

Mã thoát 0 khi mọi mục đạt, 1 khi có mục lỗi (trừ --runtime luôn thoát 0 nếu đọc được).
"""
from __future__ import annotations

import argparse
import ipaddress
import os
import re
import stat
import sys
from pathlib import Path

TAILNET = ipaddress.ip_network("100.64.0.0/10")
# Đúng tập truthy của s6 dashboard (docker/s6-rc.d/dashboard/run):
# 1|true|TRUE|True|yes|YES|Yes. "on" không được s6 hiểu là bật nên bị từ chối.
FALSY = {"", "0", "false", "no", "off"}
DASHBOARD_PROFILE = "dashboard"

KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
USERNAME_KEY = "HERMES_DASHBOARD_BASIC_AUTH_USERNAME"
PASSWORD_KEY = "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD"
PASSWORD_HASH_KEY = "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD_HASH"
SECRET_KEY = "HERMES_DASHBOARD_BASIC_AUTH_SECRET"


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def parse_env_file(path: Path) -> dict[str, str]:
    """Đọc file dạng KEY=VALUE, không thực thi, không nội suy."""
    values: dict[str, str] = {}
    text = path.read_text(encoding="utf-8")
    # Chỉ tách theo \n như Compose; str.splitlines() còn tách \v, \f, U+2028...
    for raw in text.split("\n"):
        line = raw.rstrip("\r").strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not KEY_RE.match(key):
            continue
        values[key] = _unquote(value)
    return values


def parse_secret_file(path: Path) -> dict[str, str]:
    """Đọc ``secrets/dashboard.env`` đúng semantics ``format: raw`` của Compose.

    Compose được khai báo ``format: raw`` cho file này (xem infra/docker-compose.yml):
    không nội suy ``$``, không cắt ``#``, không bỏ nháy, không trim khoảng trắng và
    không hiểu ``export``. Vì vậy giá trị ở đây được giữ nguyên văn sau dấu ``=``
    đầu tiên; chỉ bỏ ký tự ``\\r`` của file CRLF và bỏ qua dòng trống/comment.
    Key chứa khoảng trắng bị Compose từ chối, nên cũng bị bỏ qua (fail-closed khi
    khoá bắt buộc biến mất).
    """
    values: dict[str, str] = {}
    text = path.read_text(encoding="utf-8")
    # Chỉ tách theo \n như Compose; str.splitlines() còn tách \v, \f, U+2028...
    for raw in text.split("\n"):
        line = raw.rstrip("\r")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        # Compose trim khoảng trắng của key nhưng giữ nguyên văn value.
        key = key.strip()
        if not KEY_RE.match(key):
            continue
        values[key] = value
    return values


def parse_bool(raw: str) -> bool | None:
    # Khớp đúng tập truthy của s6 dashboard; không lower() để "tRuE"/"yEs" bị từ chối
    # thay vì deploy rồi rollback. strip() khớp cách .env/Compose trim hai đầu.
    value = raw.strip()
    if value in {"1", "true", "TRUE", "True", "yes", "YES", "Yes"}:
        return True
    if value.lower() in FALSY:
        return False
    return None


def parse_profiles(raw: str) -> set[str]:
    """Tách COMPOSE_PROFILES đúng như Compose: chỉ dấu phẩy, strip từng phần.

    Khoảng trắng không thay được dấu phẩy: ``video dashboard`` là MỘT tên profile
    không tồn tại, không phải hai profile.
    """
    return {part.strip() for part in (raw or "").split(",") if part.strip()}


def _ipv4_problem(raw: str, allow_cidr: bool = False) -> str:
    """Trả lý do ngắn nếu giá trị không phải IPv4 tailnet dùng được, rỗng nếu hợp lệ."""
    value = raw.strip()
    if not value:
        return "trống"
    if "*" in value:
        return "không được dùng wildcard"
    if "/" in value:
        if not allow_cidr:
            return "không được dùng CIDR"
        # CIDR chỉ hợp lệ khi nằm trọn trong tailnet (vd. chính 100.64.0.0/10 để cho cả tailnet).
        try:
            network = ipaddress.IPv4Network(value, strict=True)
        except ValueError:
            return "CIDR không hợp lệ"
        if not network.subnet_of(TAILNET):
            return "CIDR ngoài 100.64.0.0/10"
        return ""
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError:
        return "không phải IPv4"
    if address not in TAILNET:
        return "ngoài 100.64.0.0/10"
    if address in {TAILNET.network_address, TAILNET.broadcast_address}:
        return "là địa chỉ mạng/broadcast của tailnet"
    return ""


class Checker:
    def __init__(self) -> None:
        self.lines: list[tuple[str, str, str]] = []

    def ok(self, label: str) -> None:
        self.lines.append(("OK", label, ""))

    def fail(self, label: str, reason: str) -> None:
        self.lines.append(("FAIL", label, reason))

    @property
    def failed(self) -> bool:
        return any(status == "FAIL" for status, _, _ in self.lines)


def check_dashboard(
    settings_path: Path,
    secrets_dir: Path | None = None,
    mode: str | None = None,
) -> list[tuple[str, str, str]]:
    """Trả danh sách (trạng thái, nhãn, lý do) cho cấu hình dashboard."""
    check = Checker()
    try:
        settings = parse_env_file(settings_path)
    except OSError:
        check.fail("Dashboard: đọc settings.env", "không đọc được file settings.env")
        return check.lines

    raw_flag = settings.get("HERMES_DASHBOARD", "")
    flag_enabled = parse_bool(raw_flag)
    if flag_enabled is None:
        check.fail(
            "Dashboard: giá trị HERMES_DASHBOARD hợp lệ",
            "chỉ nhận 1/true/yes (bật) hoặc 0/false/no/off (tắt); "
            "không nhận giá trị khác như 'on'",
        )
        return check.lines

    profiles = parse_profiles(settings.get("COMPOSE_PROFILES", ""))
    dash_profile = DASHBOARD_PROFILE in profiles
    intent = flag_enabled or dash_profile

    if not intent:
        check.ok("Dashboard tắt (không cần IP hay key)")
        return check.lines

    if flag_enabled and not dash_profile:
        check.fail(
            "Dashboard: flag và profile nhất quán",
            "HERMES_DASHBOARD đang bật nhưng COMPOSE_PROFILES thiếu dashboard",
        )
    elif dash_profile and not flag_enabled:
        check.fail(
            "Dashboard: flag và profile nhất quán",
            "COMPOSE_PROFILES có dashboard nhưng HERMES_DASHBOARD chưa bật",
        )
    else:
        check.ok("Dashboard: flag và profile nhất quán")

    bind_problem = _ipv4_problem(settings.get("HERMES_DASHBOARD_BIND_IP", ""))
    if bind_problem:
        check.fail("Dashboard: bind IPv4 thuộc tailnet", f"HERMES_DASHBOARD_BIND_IP {bind_problem}")
    else:
        check.ok("Dashboard: bind IPv4 thuộc tailnet")

    allowed_reasons: list[str] = []
    allowed_values: list[str] = []
    for index in range(1, 5):
        key = f"HERMES_DASHBOARD_ALLOWED_IP_{index}"
        raw = settings.get(key, "")
        # Khoá trống được bỏ qua: chấp nhận 1–4 IP, không bắt buộc đủ bốn hay điền liên tiếp.
        if not raw.strip():
            continue
        problem = _ipv4_problem(raw, allow_cidr=True)
        if problem:
            allowed_reasons.append(f"{key} {problem}")
            continue
        allowed_values.append(raw.strip())
    if not allowed_values and not allowed_reasons:
        allowed_reasons.append(
            "cần ít nhất một IP trong HERMES_DASHBOARD_ALLOWED_IP_1..4"
        )
    if len(set(allowed_values)) != len(allowed_values):
        allowed_reasons.append("các IP allowlist phải riêng biệt")
    if allowed_reasons:
        check.fail("Dashboard: 1–4 IP allowlist hợp lệ và riêng biệt", "; ".join(allowed_reasons))
    else:
        check.ok("Dashboard: 1–4 IP allowlist hợp lệ và riêng biệt")

    selected_mode = (mode or settings.get("SECRETS_MODE") or "file").strip().lower()
    if selected_mode not in {"file", "bitwarden"}:
        check.fail(
            "Dashboard: credentials đủ và quyền file đúng",
            "SECRETS_MODE phải là file hoặc bitwarden",
        )
        return check.lines
    if selected_mode == "bitwarden":
        check.ok("Dashboard: credentials do Bitwarden quản lý (bỏ qua file)")
        return check.lines

    if secrets_dir is None:
        check.fail("Dashboard: credentials đủ và quyền file đúng", "thiếu thư mục secrets")
        return check.lines

    secret_path = Path(secrets_dir) / "dashboard.env"
    reasons: list[str] = []
    try:
        dir_mode = stat.S_IMODE(os.stat(secrets_dir).st_mode)
    except OSError:
        dir_mode = None
    if dir_mode != 0o700:
        reasons.append("shared/secrets phải có quyền 700")
    try:
        file_mode = stat.S_IMODE(os.stat(secret_path).st_mode)
    except OSError:
        reasons.append("thiếu dashboard.env (tạo bằng: ./scripts/init-secrets.sh dashboard)")
        file_mode = None
    if file_mode is not None and file_mode != 0o600:
        reasons.append("dashboard.env phải có quyền 600")
    if secret_path.exists():
        try:
            secrets = parse_secret_file(secret_path)
        except OSError:
            secrets = {}
            reasons.append("không đọc được dashboard.env")
        missing = [name for name in (USERNAME_KEY, SECRET_KEY) if not secrets.get(name)]
        if not (secrets.get(PASSWORD_KEY) or secrets.get(PASSWORD_HASH_KEY)):
            missing.append(f"{PASSWORD_KEY} hoặc {PASSWORD_HASH_KEY}")
        if missing:
            reasons.append("thiếu: " + ", ".join(missing))
    if reasons:
        check.fail("Dashboard: credentials đủ và quyền file đúng", "; ".join(reasons))
    else:
        check.ok("Dashboard: credentials đủ và quyền file đúng")
    return check.lines


def runtime_values(settings_path: Path) -> dict[str, str]:
    """Giá trị không bí mật cho verify/healthcheck; không kiểm tra tính hợp lệ."""
    try:
        settings = parse_env_file(settings_path)
    except OSError:
        return {"enabled": "0", "bind_ip": "", "mode": "file"}
    flag = parse_bool(settings.get("HERMES_DASHBOARD", ""))
    profiles = parse_profiles(settings.get("COMPOSE_PROFILES", ""))
    enabled = bool(flag) or DASHBOARD_PROFILE in profiles
    return {
        "enabled": "1" if enabled else "0",
        "bind_ip": settings.get("HERMES_DASHBOARD_BIND_IP", ""),
        "mode": (settings.get("SECRETS_MODE") or "file").strip().lower(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kiểm tra cấu hình dashboard Hermes")
    parser.add_argument("--settings", required=True, type=Path)
    parser.add_argument("--secrets-dir", type=Path)
    parser.add_argument("--mode", choices=("file", "bitwarden"))
    parser.add_argument("--runtime", action="store_true", help="In enabled/bind_ip/mode, không kiểm tra")
    args = parser.parse_args(argv)

    if args.runtime:
        for key, value in runtime_values(args.settings).items():
            print(f"{key}={value}")
        return 0

    lines = check_dashboard(args.settings, args.secrets_dir, args.mode)
    for status, label, reason in lines:
        if status == "OK":
            print(f"OK\t{label}")
        else:
            print(f"FAIL\t{label}\t{reason}")
    return 1 if any(status == "FAIL" for status, _, _ in lines) else 0


if __name__ == "__main__":
    sys.exit(main())
