"""Tạo Issue thẻ nội dung qua GitHub REST cho Planner (T020).

Chỉ chạy khi người vận hành gọi ``--apply``. Token chỉ đọc theo **tên** biến
``PLANNER_GITHUB_TOKEN`` trong ``ops.env`` ngoài repo; không token nào đi vào log,
``repr`` hay thông điệp lỗi. Mọi lời gọi mạng đi qua ``content.http.Transport`` tiêm
được, nên test không cần mạng và mặc định dry-run không gọi hàm ở đây.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Sequence

from content.http import DEFAULT_TIMEOUT_SECONDS, HttpError, Transport, fetch_bytes
from planner.cards import KanbanCard, validate_labels

GITHUB_API_URL = "https://api.github.com"
GITHUB_API_VERSION = "2022-11-28"
PLANNER_USER_AGENT = "marketing-code-planner/1.0"
MAX_BODY_CHARS = 65_536
MAX_TITLE_CHARS = 256

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class PlannerGitHubError(Exception):
    """Không tạo được Issue; thông điệp không chứa token hay thân phản hồi."""


@dataclass(frozen=True)
class CreatedIssue:
    number: int
    title: str


def validate_repo(repo: str) -> str:
    """Kiểm tra ``owner/repo`` của repo nội dung."""
    if not isinstance(repo, str) or not repo.strip():
        raise ValueError("PLANNER_REPO chưa được đặt (ví dụ owner/marketing-hq)")
    value = repo.strip()
    if not _REPO_RE.fullmatch(value):
        raise ValueError("PLANNER_REPO phải có dạng owner/repo")
    return value


def create_issue(
    transport: Transport,
    *,
    repo: str,
    token: str,
    card: KanbanCard,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> CreatedIssue:
    """Tạo một Issue trong repo nội dung; trả số Issue vừa tạo."""
    if not callable(transport):
        raise TypeError("transport phải là hàm gọi được")
    target = validate_repo(repo)
    if not isinstance(token, str) or not token.strip():
        raise PlannerGitHubError(
            "thiếu PLANNER_GITHUB_TOKEN (đặt trong ops.env ngoài repo, quyền 600)"
        )
    if not isinstance(card, KanbanCard):
        raise TypeError("card phải là KanbanCard")
    validate_labels(card.labels)
    if len(card.title) > MAX_TITLE_CHARS:
        raise ValueError(f"tiêu đề Issue vượt {MAX_TITLE_CHARS} ký tự")
    if len(card.body) > MAX_BODY_CHARS:
        raise ValueError(f"thân Issue vượt {MAX_BODY_CHARS} ký tự")

    payload = {
        "title": card.title,
        "body": card.body,
        "labels": list(card.labels),
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token.strip()}",
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": PLANNER_USER_AGENT,
        "X-GitHub-Api-Version": GITHUB_API_VERSION,
    }
    url = f"{GITHUB_API_URL}/repos/{target}/issues"
    try:
        body = fetch_bytes(
            transport,
            "POST",
            url,
            headers=headers,
            data=data,
            timeout=timeout,
        )
    except HttpError as exc:
        raise PlannerGitHubError(f"không tạo được Issue: {exc}") from None
    try:
        response = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise PlannerGitHubError("GitHub trả phản hồi không phải JSON hợp lệ") from None
    number = response.get("number") if isinstance(response, dict) else None
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        raise PlannerGitHubError("GitHub không trả số Issue hợp lệ")
    return CreatedIssue(number=number, title=card.title)


def create_issues(
    transport: Transport,
    *,
    repo: str,
    token: str,
    cards: Sequence[KanbanCard],
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[CreatedIssue, ...]:
    """Tạo lần lượt từng thẻ; lỗi dừng và giữ các Issue đã tạo trước đó."""
    if isinstance(cards, (str, bytes)) or not isinstance(cards, Sequence):
        raise TypeError("cards phải là danh sách KanbanCard")
    created: list[CreatedIssue] = []
    for card in cards:
        created.append(
            create_issue(
                transport,
                repo=repo,
                token=token,
                card=card,
                timeout=timeout,
            )
        )
    return tuple(created)


def issue_payload(card: KanbanCard) -> dict[str, Any]:
    """Payload JSON của một thẻ; tách riêng để test không cần mạng."""
    if not isinstance(card, KanbanCard):
        raise TypeError("card phải là KanbanCard")
    validate_labels(card.labels)
    return {
        "title": card.title,
        "body": card.body,
        "labels": list(card.labels),
    }


__all__ = [
    "CreatedIssue",
    "GITHUB_API_URL",
    "PlannerGitHubError",
    "create_issue",
    "create_issues",
    "issue_payload",
    "validate_repo",
]
