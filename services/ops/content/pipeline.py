"""Pipeline T030: lấy N ứng viên → chấm bằng vai trò ``cheap`` → lọc fact ≥ 2 nguồn → top K."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from content.corroborate import Evidence, evidence_for
from content.factcheck import Fact, verified_facts
from content.policy import is_verification_source
from content.scoring import CandidateScore, OpenRouterClient, score_candidates
from content.sources import Candidate, SourceError, fetch_candidates
from content.textutil import clean_text

if TYPE_CHECKING:
    from content.trends import TrendConfig

DEFAULT_CANDIDATES = 10
DEFAULT_TOP = 5
# Điểm chất kể (0–5) cộng thẳng vào điểm kênh (1–5): một chuyện vừa vặn kênh nhưng
# không có nhân vật/cú lật vẫn phải xếp dưới một chuyện kể được.
STORY_WEIGHT = 1.0


@dataclass(frozen=True)
class Story:
    """Một chuyện đã qua chấm điểm và kiểm chứng fact.

    ``score`` là điểm phù hợp kênh (1–5), ``story_score`` là chất kể (0–5);
    ``final_score`` = ``score`` + ``STORY_WEIGHT`` × ``story_score`` + trọng số xu hướng ×
    ``trend_score``. ``hook_detail`` là chi tiết lạ nhất **đã có nguồn** trong ``facts``.
    ``trend_sources`` chỉ để Giám đốc biết tín hiệu đến từ đâu.
    """

    id: str
    candidate: Candidate
    score: int
    story_score: int
    hook_detail: str
    reason: str
    facts: tuple[Fact, ...]
    trend_score: float = 0.0
    trend_sources: tuple[str, ...] = ()
    final_score: float = 0.0

    def as_dict(self, rank: int) -> dict[str, object]:
        return {
            "rank": rank,
            "id": self.id,
            "title": self.candidate.title,
            "summary": self.candidate.summary,
            "url": self.candidate.url,
            "publisher": self.candidate.publisher,
            "score": self.score,
            "story_score": self.story_score,
            "hook_detail": self.hook_detail,
            "trend_score": round(self.trend_score, 3),
            "trend_sources": list(self.trend_sources),
            "final_score": round(self.final_score, 3),
            "reason": self.reason,
            "facts": [
                {"text": fact.text, "sources": list(fact.sources)} for fact in self.facts
            ],
        }


@dataclass(frozen=True)
class StoryRun:
    """Kết quả một lượt tìm chuyện; ``warnings`` không làm hỏng lượt chạy."""

    candidates_seen: int
    stories: tuple[Story, ...]
    warnings: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "candidates_seen": self.candidates_seen,
            "warnings": list(self.warnings),
            "stories": [story.as_dict(index + 1) for index, story in enumerate(self.stories)],
        }


def _items(
    candidates: Sequence[Candidate], evidence: Sequence[tuple[Evidence, ...]]
) -> list[dict[str, object]]:
    return [
        {
            "id": f"c{index + 1}",
            "title": candidate.title,
            "summary": candidate.summary,
            "url": candidate.url,
            "publisher": candidate.publisher,
            "evidence": [
                {"url": item.url, "title": item.title, "snippet": item.snippet}
                for item in evidence[index]
            ],
        }
        for index, candidate in enumerate(candidates)
    ]


def _pick_hook(proposed: str, facts: Sequence[Fact]) -> str:
    """Chọn hook: hook model khai nếu đúng một fact đã kiểm, ngược lại fact nhiều nguồn nhất."""
    cleaned = clean_text(proposed)
    for fact in facts:
        if fact.text == cleaned:
            return fact.text
    return max(facts, key=lambda fact: len(fact.sources)).text


def source_stories(
    transport,
    client: OpenRouterClient,
    *,
    limit: int = DEFAULT_CANDIDATES,
    top: int = DEFAULT_TOP,
    rss_feeds: Sequence[str] | None = None,
    include_wikipedia: bool = True,
    day: date | None = None,
    language: str = "en",
    timeout: float = 20.0,
    attempts: int = 2,
    trend_config: "TrendConfig | None" = None,
    environ: Mapping[str, str] | None = None,
    gdelt_enabled: bool = True,
    feed_budget_seconds: float = 90,
) -> StoryRun:
    """Chạy trọn một lượt; chỉ trả ``Story`` đã qua schema và fact check.

    ``trend_config`` bật nguồn xu hướng; trọng số của nó chỉ đổi thứ hạng, **không** thay
    điều kiện 2 nguồn độc lập.
    """
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("limit phải là số nguyên >= 1")
    if not isinstance(top, int) or isinstance(top, bool) or top < 1:
        raise ValueError("top phải là số nguyên >= 1")
    trend_weight = (
        float(trend_config.weight)
        if trend_config is not None and trend_config.enabled
        else 0.0
    )

    fetched = fetch_candidates(
        transport,
        limit=limit,
        rss_feeds=rss_feeds,
        include_wikipedia=include_wikipedia,
        day=day,
        language=language,
        timeout=timeout,
        trend_config=trend_config,
        environ=environ,
        feed_budget_seconds=feed_budget_seconds,
    )
    candidates = list(fetched.candidates)
    warnings = list(fetched.warnings)
    if not candidates:
        return StoryRun(candidates_seen=0, stories=(), warnings=tuple(warnings))

    evidence = []
    for index, candidate in enumerate(candidates):
        try:
            candidate_warnings: list[str] = []
            evidence.append(evidence_for(transport, candidate, language=language, timeout=timeout,
                                         pool=fetched.pool, gdelt_enabled=gdelt_enabled,
                                         warnings=candidate_warnings))
            warnings.extend(f"nguồn đối chiếu cho c{index + 1}: {warning}" for warning in candidate_warnings)
        except SourceError as exc:
            warnings.append(f"nguồn đối chiếu cho c{index + 1}: {exc}")
            evidence.append(())
    no_evidence = [f"c{index + 1}" for index, items in enumerate(evidence) if not items]
    if no_evidence:
        warnings.append(
            f"{len(no_evidence)} ứng viên không có URL đối chiếu ({', '.join(no_evidence)}); "
            "các ứng viên này không thể đủ 2 nguồn"
        )
    items = _items(candidates, evidence)
    scores = score_candidates(client, items, attempts=attempts)
    by_id: Mapping[str, CandidateScore] = {
        candidate_score.id: candidate_score for candidate_score in scores
    }
    missing = len(candidates) - len(by_id)
    if missing > 0:
        warnings.append(f"model không chấm {missing} ứng viên; các ứng viên đó bị bỏ qua")

    scored: list[Story] = []
    dropped_no_fact = 0
    for index, candidate in enumerate(candidates):
        identifier = f"c{index + 1}"
        if identifier not in by_id:
            continue
        candidate_score = by_id[identifier]
        score = candidate_score.score
        story_score = candidate_score.story_score
        # URL trend (watch YouTube, permalink Reddit, Google Trends explore) chỉ là tín hiệu
        # chủ đề: không vào allow-list và không phải host neo của fact.
        candidate_url = (
            candidate.url if is_verification_source(candidate.url) else None
        )
        allowed_sources = [
            *(url for url in (candidate.url,) if is_verification_source(url)),
            *(item.url for item in evidence[index] if is_verification_source(item.url)),
        ]
        checked = verified_facts(
            candidate_score.facts,
            candidate_url=candidate_url,
            allowed_sources=allowed_sources,
        )
        if not checked:
            dropped_no_fact += 1
            continue
        trend_score = max(0.0, min(1.0, float(candidate.trend_score)))
        scored.append(
            Story(
                id=identifier,
                candidate=candidate,
                score=score,
                story_score=story_score,
                hook_detail=_pick_hook(candidate_score.hook, checked),
                reason=candidate_score.reason,
                facts=checked,
                trend_score=trend_score,
                trend_sources=candidate.trend_sources,
                final_score=round(
                    score + STORY_WEIGHT * story_score + trend_weight * trend_score, 3
                ),
            )
        )

    if dropped_no_fact:
        warnings.append(
            f"bỏ {dropped_no_fact} ứng viên không còn tình tiết đủ 2 nguồn khác tên miền "
            "trong danh sách nguồn đã lấy và có host trùng nguồn ứng viên"
        )
    scored.sort(
        key=lambda story: (
            -story.final_score,
            -story.story_score,
            -story.score,
            int(story.id[1:]),
        )
    )
    return StoryRun(
        candidates_seen=len(candidates),
        stories=tuple(scored[:top]),
        warnings=tuple(warnings),
    )
