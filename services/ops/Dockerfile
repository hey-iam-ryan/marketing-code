FROM python:3.12.8-slim

# ffprobe: bước đóng gói chạy QA video.mp4 bằng code (content/package_qa.py).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# PyYAML: content.brief/text_pipeline đọc brief và script YAML lúc chạy bước;
# mcp: server MCP kịch bản nháp (mcp_server.py).
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

RUN groupadd --system ops \
    && groupadd --gid 10010 content \
    && useradd --system --gid ops --groups content --home-dir /app ops \
    && mkdir -p /app /data /packages /approval-requests /ops-status /kanban-intake/requests /kanban-intake/results \
    && chown ops:ops /app /data /approval-requests /ops-status /kanban-intake \
    && chown -R ops:ops /kanban-intake \
    && chown ops:content /packages \
    && chmod 2775 /kanban-intake /kanban-intake/requests /kanban-intake/results \
    && chmod 2775 /packages
WORKDIR /app
COPY --chown=ops:ops ops_queue.py publish_slots.py runner.py telegram_channel.py telegram_topics.py token_expiry.py x_intent.py facebook_page.py youtube_channel.py oauth_refresh.py package.py reports.py dev_progress.py approvals.py approval_resend.py dispatcher.py department_narrator.py kanban_intake.py ops_status.py script_review.py script_drafts.py trend_stories.py video_reviews.py mcp_server.py ./
# Thẻ GitHub của Dispatcher (T033) dùng lại helper Planner; chỉ các tệp không cần
# PyYAML/model. trends.py + settings.py: bộ lọc injection/quarantine mà Analyst dùng cho
# ý tưởng từ bình luận (T074).
COPY --chown=ops:ops planner/__init__.py planner/card_types.py planner/labels.py planner/github.py planner/settings.py planner/trends.py ./planner/
# Dây chuyền chữ/đóng gói của Dispatcher import các module này lúc chạy bước; không
# chép test_*.py. scripts/scene_script.py, scripts/brand_guard.py và
# templates/channel-bible.vn.md nằm ngoài build context (services/ops) nên compose
# mount chỉ đọc vào /app.
COPY --chown=ops:ops content/__init__.py content/__main__.py content/assets.py content/brief.py content/captions.py content/cards.py content/corroborate.py content/domains.py content/factcheck.py content/frame_review.py content/gdelt.py content/http.py content/llm.py content/motion.py content/package_paths.py content/package_qa.py content/pipeline.py content/policy.py content/prompt_rules.py content/render_director.py content/run_package.py content/run_text.py content/scoring.py content/sources.py content/story_rubric.py content/text_pipeline.py content/textutil.py content/trends.py ./content/
# Analyst (T023/T079): Ops chạy `collect` mỗi giờ khi ANALYST_ENABLED bật, và `comment-ideas`
# mỗi tuần khi ANALYST_COMMENT_IDEAS_ENABLED bật (T074); không chép test_*.py.
COPY --chown=ops:ops analyst/__init__.py analyst/__main__.py analyst/collector.py analyst/comments.py analyst/metrics.py analyst/proposals.py analyst/scoring.py analyst/settings.py analyst/store.py analyst/weekly.py ./analyst/
USER ops
CMD ["python", "-u", "runner.py"]
