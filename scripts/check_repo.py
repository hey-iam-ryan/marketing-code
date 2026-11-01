#!/usr/bin/env python3
"""Kiểm tra cấu trúc repo: skill hợp lệ, YAML hợp lệ, không có dấu hiệu bí mật.

Chạy: python3 scripts/check_repo.py   (thoát mã 1 nếu có lỗi)
"""
import pathlib
import re
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
errors: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)
    print(f"::error::{msg}")


def check_skill(skill_dir: pathlib.Path) -> None:
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.exists():
        err(f"{skill_dir}: thiếu SKILL.md")
        return
    text = skill_md.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        err(f"{skill_md}: thiếu frontmatter YAML (--- ... ---)")
        return
    meta = yaml.safe_load(m.group(1)) or {}
    if meta.get("name") != skill_dir.name:
        err(f"{skill_md}: 'name' phải bằng tên thư mục '{skill_dir.name}'")
    if not meta.get("description"):
        err(f"{skill_md}: thiếu 'description'")
    # Mọi file .md được nhắc trong skill phải tồn tại cạnh SKILL.md
    for ref in sorted(set(re.findall(r"`([\w\-]+\.md)`", text))):
        if ref in {"SKILL.md", "design-phong-marketing-ai.md"}:
            continue
        if not (skill_dir / ref).exists():
            err(f"{skill_md}: nhắc tới `{ref}` nhưng file không tồn tại")
    if skill_dir.name == "truong-phong" and not re.search(r"^## Phase hiện tại: \*\*[1-4]\*\*", text, re.M):
        err(f"{skill_md}: thiếu dòng '## Phase hiện tại: **N**' (N = 1..4)")


def check_yaml() -> None:
    for path in list(ROOT.glob("infra/**/*.yml")) + list(ROOT.glob("infra/**/*.yaml")) + list(ROOT.glob(".github/**/*.yml")):
        try:
            yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            err(f"{path.relative_to(ROOT)}: YAML lỗi: {e}")


SECRET_PATTERNS = [
    r"github_pat_[A-Za-z0-9_]{20,}",
    r"gh[pousr]_[A-Za-z0-9]{30,}",
    r"sk-or-v1-[A-Za-z0-9]{20,}",      # OpenRouter
    r"sk-[A-Za-z0-9]{32,}",             # OpenAI-style
    r"gsk_[A-Za-z0-9]{30,}",            # Groq
    r"AIza[0-9A-Za-z\-_]{35}",          # Google API key
    r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b",  # Telegram bot token
]


def check_secrets() -> None:
    for path in ROOT.rglob("*"):
        if not path.is_file() or ".git" in path.parts:
            continue
        if path.name == ".env" or path.suffix in {".png", ".jpg", ".mp4", ".wav", ".mp3"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for pat in SECRET_PATTERNS:
            if re.search(pat, text):
                err(f"{path.relative_to(ROOT)}: có chuỗi giống token/key ({pat}). Xóa và thu hồi key đó.")


def main() -> int:
    skills = [p for p in (ROOT / "skills").iterdir() if p.is_dir()] if (ROOT / "skills").exists() else []
    for s in skills:
        check_skill(s)
    check_yaml()
    check_secrets()
    if errors:
        print(f"\n❌ {len(errors)} lỗi")
        return 1
    print(f"✅ OK: {len(skills)} skill, YAML hợp lệ, không thấy bí mật")
    return 0


if __name__ == "__main__":
    sys.exit(main())
