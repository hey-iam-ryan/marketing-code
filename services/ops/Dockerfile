FROM python:3.12.8-slim

RUN groupadd --system ops \
    && groupadd --gid 10010 content \
    && useradd --system --gid ops --groups content --home-dir /app ops \
    && mkdir -p /app /data /packages \
    && chown ops:ops /app /data \
    && chown ops:content /packages \
    && chmod 2775 /packages
WORKDIR /app
COPY --chown=ops:ops ops_queue.py runner.py telegram_channel.py token_expiry.py x_intent.py facebook_page.py youtube_channel.py package.py reports.py approvals.py dispatcher.py ./
# Thẻ GitHub của Dispatcher (T033) dùng lại helper Planner; chỉ các tệp không cần
# PyYAML/model. Dispatcher tự tắt (một dòng log) khi image thiếu content.brief/PyYAML;
# các bước chữ/đóng gói báo 🔴 nếu thiếu phần còn lại (T019/phase 06 bổ sung).
COPY --chown=ops:ops planner/__init__.py planner/labels.py planner/github.py ./planner/
COPY --chown=ops:ops content/__init__.py content/http.py ./content/
USER ops
CMD ["python", "-u", "runner.py"]
