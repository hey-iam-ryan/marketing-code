"""Tạo Issue thẻ nội dung qua GitHub REST cho Planner (T020).

Chỉ chạy khi người vận hành gọi ``--apply``. Token chỉ đọc theo **tên** biến
``PLANNER_GITHUB_TOKEN`` trong ``ops.env`` ngoài repo; không token nào đi vào log,
``repr`` hay thông điệp lỗi. Mọi lời gọi mạng đi qua ``content.http.Transport`` tiêm
được, nên test không cần mạng.

``apply_cards`` **idempotent**: trước khi tạo, đọc các Issue đang mở **có label
``loai:noi-dung``** trong repo và tìm marker ẩn ``<!-- planner:WEEKKEY:slotN -->`` trong
thân Issue. Marker đã có thì bỏ qua;
nhờ vậy lần chạy lại sau lỗi một phần không tạo thẻ trùng. Lỗi khi tìm marker được coi
là lỗi hẳn để không tạo trùng một cách mù quáng.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping, Sequence

from content.http import DEFAULT_TIMEOUT_SECONDS, HttpError, Transport, fetch_bytes
from planner.labels import CONTENT_LABEL, DEFAULT_CONTENT_REPO

if TYPE_CHECKING:  # pragma: no cover - chỉ để type checker, tránh nạp chuỗi nặng
    from planner.card_types import KanbanCard

GITHUB_API_URL = "https://api.github.com"
GITHUB_API_VERSION = "2022-11-28"
PLANNER_USER_AGENT = "marketing-code-planner/1.0"
MAX_BODY_CHARS = 65_536
MAX_TITLE_CHARS = 256
ISSUE_PAGE_SIZE = 100
MAX_ISSUE_PAGES = 50
MAX_RESPONSE_BYTES = 25 * 1024 * 1024

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class PlannerGitHubError(Exception):
    """Không tạo/đọc được Issue; thông điệp không chứa token hay thân phản hồi."""


@dataclass(frozen=True)
class CreatedIssue:
    number: int
    title: str


@dataclass(frozen=True)
class SkippedIssue:
    number: int
    marker: str


@dataclass(frozen=True)
class FailedIssue:
    marker: str
    reason: str


@dataclass(frozen=True)
class GitHubIssue:
    """Issue đang mở của repo nội dung (Dispatcher đọc thẻ Ready, T033)."""

    number: int
    title: str
    body: str
    labels: tuple[str, ...]

    def has_label(self, label: str) -> bool:
        return label in self.labels


@dataclass(frozen=True)
class ApplyReport:
    """Kết quả một lượt ``--apply``; ``failed`` khác rỗng thì CLI thoát khác 0."""

    created: tuple[CreatedIssue, ...]
    skipped: tuple[SkippedIssue, ...]
    failed: tuple[FailedIssue, ...]

    @property
    def ok(self) -> bool:
        return not self.failed

    def counts(self) -> tuple[int, int, int]:
        return len(self.created), len(self.skipped), len(self.failed)


def validate_repo(repo: str) -> str:
    """Kiểm tra ``owner/repo`` của repo nội dung."""
    if not isinstance(repo, str) or not repo.strip():
        raise ValueError(
            f"PLANNER_REPO chưa được đặt (ví dụ {DEFAULT_CONTENT_REPO})"
        )
    value = repo.strip()
    if not _REPO_RE.fullmatch(value):
        raise ValueError("PLANNER_REPO phải có dạng owner/repo")
    return value


def _require_token(token: str) -> str:
    if not isinstance(token, str) or not token.strip():
        raise PlannerGitHubError(
            "thiếu PLANNER_GITHUB_TOKEN (đặt trong ops.env ngoài repo, quyền 600)"
        )
    return token.strip()


def _headers(token: str, *, json_body: bool = False) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {_require_token(token)}",
        "User-Agent": PLANNER_USER_AGENT,
        "X-GitHub-Api-Version": GITHUB_API_VERSION,
    }
    if json_body:
        headers["Content-Type"] = "application/json; charset=utf-8"
    return headers


def _request_json(
    transport: Transport,
    method: str,
    url: str,
    *,
    token: str,
    data: bytes | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> Any:
    try:
        body = fetch_bytes(
            transport,
            method,
            url,
            headers=_headers(token, json_body=data is not None),
            data=data,
            timeout=timeout,
            max_bytes=MAX_RESPONSE_BYTES,
        )
    except HttpError as exc:
        raise PlannerGitHubError(f"{method} GitHub thất bại: {exc}") from None
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise PlannerGitHubError("GitHub trả phản hồi không phải JSON hợp lệ") from None


def create_issue(
    transport: Transport,
    *,
    repo: str,
    token: str,
    card: KanbanCard,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> CreatedIssue:
    """Tạo một Issue trong repo nội dung; trả số Issue vừa tạo."""
    from planner.card_types import KanbanCard, validate_labels

    if not callable(transport):
        raise TypeError("transport phải là hàm gọi được")
    target = validate_repo(repo)
    _require_token(token)
    if not isinstance(card, KanbanCard):
        raise TypeError("card phải là KanbanCard")
    validate_labels(card.labels)
    if len(card.title) > MAX_TITLE_CHARS:
        raise ValueError(f"tiêu đề Issue vượt {MAX_TITLE_CHARS} ký tự")
    if len(card.body) > MAX_BODY_CHARS:
        raise ValueError(f"thân Issue vượt {MAX_BODY_CHARS} ký tự")

    payload = issue_payload(card)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    url = f"{GITHUB_API_URL}/repos/{target}/issues"
    response = _request_json(transport, "POST", url, token=token, data=data, timeout=timeout)
    number = response.get("number") if isinstance(response, dict) else None
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        raise PlannerGitHubError("GitHub không trả số Issue hợp lệ")
    return CreatedIssue(number=number, title=card.title)


def find_existing_markers(
    transport: Transport,
    *,
    repo: str,
    token: str,
    markers: Sequence[str],
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, int]:
    """Tìm marker Planner trong các Issue **đang mở** của repo.

    Trả mapping ``marker -> số Issue``. Không đọc PR. Nếu chạm giới hạn trang mà chưa
    kiểm tra hết thì ném lỗi hẳn: thà không tạo còn hơn tạo trùng.
    """
    from planner.card_types import PLANNER_MARKER_RE

    target = validate_repo(repo)
    _require_token(token)
    if isinstance(markers, (str, bytes)) or not isinstance(markers, Sequence):
        raise TypeError("markers phải là danh sách marker")
    wanted = set()
    for marker in markers:
        if not isinstance(marker, str) or not PLANNER_MARKER_RE.fullmatch(marker):
            raise ValueError("marker Planner sai định dạng")
        wanted.add(marker)
    found: dict[str, int] = {}
    if not wanted:
        return found

    page = 1
    while wanted - found.keys():
        if page > MAX_ISSUE_PAGES:
            raise PlannerGitHubError(
                "đã chạm giới hạn trang Issue mở; không thể kiểm tra trùng an toàn"
            )
        query = urllib.parse.urlencode(
            {"state": "open", "per_page": ISSUE_PAGE_SIZE, "page": page}
        )
        url = f"{GITHUB_API_URL}/repos/{target}/issues?{query}"
        payload = _request_json(transport, "GET", url, token=token, timeout=timeout)
        if not isinstance(payload, list):
            raise PlannerGitHubError("GitHub không trả danh sách Issue hợp lệ")
        for item in payload:
            issue = _issue_from_payload(item)
            if issue is None or not issue.has_label(CONTENT_LABEL):
                continue
            for marker in wanted - found.keys():
                if marker in issue.body:
                    found[marker] = issue.number
        if len(payload) < ISSUE_PAGE_SIZE:
            break
        page += 1
    return found


def _issue_from_payload(payload: Mapping[str, Any]) -> GitHubIssue | None:
    """Đọc một Issue; bỏ PR, mục thiếu số/tên và trả ``None`` thay vì ném."""
    if not isinstance(payload, Mapping) or "pull_request" in payload:
        return None
    number = payload.get("number")
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        return None
    title = payload.get("title")
    body = payload.get("body")
    labels_raw = payload.get("labels")
    labels: list[str] = []
    if isinstance(labels_raw, list):
        for label in labels_raw:
            name = label.get("name") if isinstance(label, Mapping) else label
            if isinstance(name, str) and name.strip():
                labels.append(name.strip())
    return GitHubIssue(
        number=number,
        title=title if isinstance(title, str) else "",
        body=body if isinstance(body, str) else "",
        labels=tuple(labels),
    )


def validate_issue_number(number: object) -> int:
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        raise ValueError("số Issue phải là số nguyên >= 1")
    return number


def _issue_url(repo: str, number: int) -> str:
    return f"{GITHUB_API_URL}/repos/{repo}/issues/{number}"


def list_issues(
    transport: Transport,
    *,
    repo: str,
    token: str,
    state: str = "open",
    label: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[GitHubIssue, ...]:
    """Liệt kê Issue theo trạng thái, bỏ qua PR; dùng để quét thẻ và marker.

    ``state`` nhận ``open``/``closed``/``all``. Đọc ``all`` khi cần chống tạo trùng với
    thẻ đã đóng. Chạm giới hạn trang thì ném lỗi hẳn thay vì trả danh sách thiếu.
    """
    if not callable(transport):
        raise TypeError("transport phải là hàm gọi được")
    target = validate_repo(repo)
    _require_token(token)
    if state not in ("open", "closed", "all"):
        raise ValueError("state phải là 'open', 'closed' hoặc 'all'")
    if label is not None and (not isinstance(label, str) or not label.strip()):
        raise ValueError("label phải là chuỗi không rỗng")

    issues: list[GitHubIssue] = []
    page = 1
    while True:
        if page > MAX_ISSUE_PAGES:
            raise PlannerGitHubError(
                "đã chạm giới hạn trang Issue; không thể đọc hết Issue an toàn"
            )
        params = {
            "state": state,
            "per_page": ISSUE_PAGE_SIZE,
            "page": page,
        }
        if label is not None:
            params["labels"] = label.strip()
        query = urllib.parse.urlencode(params)
        url = f"{GITHUB_API_URL}/repos/{target}/issues?{query}"
        payload = _request_json(transport, "GET", url, token=token, timeout=timeout)
        if not isinstance(payload, list):
            raise PlannerGitHubError("GitHub không trả danh sách Issue hợp lệ")
        for item in payload:
            issue = _issue_from_payload(item)
            if issue is None:
                continue
            if label is not None and not issue.has_label(label.strip()):
                continue
            issues.append(issue)
        if len(payload) < ISSUE_PAGE_SIZE:
            return tuple(issues)
        page += 1


def list_issues_by_label(
    transport: Transport,
    *,
    repo: str,
    token: str,
    label: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[GitHubIssue, ...]:
    """Liệt kê Issue **đang mở** có label, bỏ qua PR; dùng cho thẻ Ready của Dispatcher."""
    if not isinstance(label, str) or not label.strip():
        raise ValueError("label phải là chuỗi không rỗng")
    return list_issues(
        transport,
        repo=repo,
        token=token,
        state="open",
        label=label,
        timeout=timeout,
    )


def get_issue(
    transport: Transport,
    *,
    repo: str,
    token: str,
    number: int,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> GitHubIssue:
    """Đọc một Issue đang mở; không đọc PR."""
    if not callable(transport):
        raise TypeError("transport phải là hàm gọi được")
    target = validate_repo(repo)
    _require_token(token)
    issue_number = validate_issue_number(number)
    payload = _request_json(
        transport,
        "GET",
        _issue_url(target, issue_number),
        token=token,
        timeout=timeout,
    )
    issue = _issue_from_payload(payload)
    if issue is None:
        raise PlannerGitHubError("GitHub không trả Issue hợp lệ (hoặc đây là PR)")
    return issue


def replace_issue_labels(
    transport: Transport,
    *,
    repo: str,
    token: str,
    number: int,
    labels: Sequence[str],
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[str, ...]:
    """Thay toàn bộ label của Issue bằng ``labels`` (giữ các label người gọi đã gộp)."""
    if not callable(transport):
        raise TypeError("transport phải là hàm gọi được")
    target = validate_repo(repo)
    _require_token(token)
    issue_number = validate_issue_number(number)
    if isinstance(labels, (str, bytes)) or not isinstance(labels, Sequence):
        raise TypeError("labels phải là danh sách chuỗi")
    values = list(dict.fromkeys(labels))
    if not values:
        raise ValueError("labels phải có ít nhất một giá trị")
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError("mỗi label phải là chuỗi không rỗng")

    data = json.dumps({"labels": values}, ensure_ascii=False).encode("utf-8")
    payload = _request_json(
        transport,
        "PUT",
        f"{_issue_url(target, issue_number)}/labels",
        token=token,
        data=data,
        timeout=timeout,
    )
    if not isinstance(payload, list):
        raise PlannerGitHubError("GitHub không trả danh sách label hợp lệ")
    return tuple(
        item.get("name")
        for item in payload
        if isinstance(item, Mapping) and isinstance(item.get("name"), str)
    )


def comment_issue(
    transport: Transport,
    *,
    repo: str,
    token: str,
    number: int,
    body: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> int:
    """Bình luận vào Issue; trả ID bình luận. Nội dung do nơi gọi kiểm soát."""
    if not callable(transport):
        raise TypeError("transport phải là hàm gọi được")
    target = validate_repo(repo)
    _require_token(token)
    issue_number = validate_issue_number(number)
    if not isinstance(body, str) or not body.strip():
        raise ValueError("nội dung bình luận phải là chuỗi không rỗng")
    if len(body) > MAX_BODY_CHARS:
        raise ValueError(f"bình luận vượt {MAX_BODY_CHARS} ký tự")

    data = json.dumps({"body": body}, ensure_ascii=False).encode("utf-8")
    payload = _request_json(
        transport,
        "POST",
        f"{_issue_url(target, issue_number)}/comments",
        token=token,
        data=data,
        timeout=timeout,
    )
    identifier = payload.get("id") if isinstance(payload, Mapping) else None
    if isinstance(identifier, bool) or not isinstance(identifier, int):
        raise PlannerGitHubError("GitHub không trả ID bình luận hợp lệ")
    return identifier


def close_issue(
    transport: Transport,
    *,
    repo: str,
    token: str,
    number: int,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> None:
    """Đóng một Issue (PATCH ``state=closed``); đóng lại Issue đã đóng là vô hại.

    Dùng cho yêu cầu lưu trữ thẻ trên board Kanban: Dispatcher coi thẻ đã đóng là dừng
    job. Không xóa, không sửa tiêu đề/thân/label.
    """
    if not callable(transport):
        raise TypeError("transport phải là hàm gọi được")
    target = validate_repo(repo)
    _require_token(token)
    issue_number = validate_issue_number(number)

    data = json.dumps({"state": "closed"}).encode("utf-8")
    payload = _request_json(
        transport,
        "PATCH",
        _issue_url(target, issue_number),
        token=token,
        data=data,
        timeout=timeout,
    )
    state = payload.get("state") if isinstance(payload, Mapping) else None
    if state != "closed":
        raise PlannerGitHubError("GitHub không trả Issue đã đóng hợp lệ")


def apply_cards(
    transport: Transport,
    *,
    repo: str,
    token: str,
    cards: Sequence[KanbanCard],
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> ApplyReport:
    """Tạo các thẻ còn thiếu, bỏ qua marker đã có, báo cáo created/skipped/failed."""
    from planner.card_types import KanbanCard

    if not callable(transport):
        raise TypeError("transport phải là hàm gọi được")
    target = validate_repo(repo)
    _require_token(token)
    if isinstance(cards, (str, bytes)) or not isinstance(cards, Sequence):
        raise TypeError("cards phải là danh sách KanbanCard")
    markers: list[str] = []
    for card in cards:
        if not isinstance(card, KanbanCard):
            raise TypeError("phần tử của cards phải là KanbanCard")
        if not card.marker:
            raise PlannerGitHubError("thẻ thiếu marker Planner; không thể chống trùng")
        markers.append(card.marker)
    if len(set(markers)) != len(markers):
        raise PlannerGitHubError("marker Planner bị trùng trong cùng kế hoạch")

    existing = find_existing_markers(
        transport,
        repo=target,
        token=token,
        markers=markers,
        timeout=timeout,
    )
    created: list[CreatedIssue] = []
    skipped: list[SkippedIssue] = []
    failed: list[FailedIssue] = []
    for card in cards:
        if card.marker in existing:
            skipped.append(
                SkippedIssue(number=existing[card.marker], marker=card.marker)
            )
            continue
        try:
            created.append(
                create_issue(
                    transport,
                    repo=target,
                    token=token,
                    card=card,
                    timeout=timeout,
                )
            )
        except (PlannerGitHubError, ValueError) as exc:
            failed.append(FailedIssue(marker=card.marker, reason=str(exc)))
    return ApplyReport(
        created=tuple(created),
        skipped=tuple(skipped),
        failed=tuple(failed),
    )


def create_issues(
    transport: Transport,
    *,
    repo: str,
    token: str,
    cards: Sequence[KanbanCard],
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[CreatedIssue, ...]:
    """Tạo lần lượt từng thẻ (không kiểm tra marker); giữ cho nơi gọi cũ."""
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
    from planner.card_types import KanbanCard, validate_labels

    if not isinstance(card, KanbanCard):
        raise TypeError("card phải là KanbanCard")
    validate_labels(card.labels)
    return {
        "title": card.title,
        "body": card.body,
        "labels": list(card.labels),
    }


__all__ = [
    "ApplyReport",
    "CreatedIssue",
    "FailedIssue",
    "GITHUB_API_URL",
    "GitHubIssue",
    "PlannerGitHubError",
    "SkippedIssue",
    "apply_cards",
    "close_issue",
    "comment_issue",
    "create_issue",
    "create_issues",
    "find_existing_markers",
    "get_issue",
    "issue_payload",
    "list_issues",
    "list_issues_by_label",
    "replace_issue_labels",
    "validate_issue_number",
    "validate_repo",
]
