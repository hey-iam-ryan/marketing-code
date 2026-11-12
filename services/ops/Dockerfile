FROM python:3.12.8-slim

RUN groupadd --system ops \
    && groupadd --gid 10010 content \
    && useradd --system --gid ops --groups content --home-dir /app ops \
    && mkdir -p /app /data /packages \
    && chown ops:ops /app /data \
    && chown ops:content /packages \
    && chmod 2775 /packages
WORKDIR /app
COPY --chown=ops:ops ops_queue.py runner.py telegram_channel.py token_expiry.py x_intent.py facebook_page.py youtube_channel.py package.py reports.py approvals.py ./
USER ops
CMD ["python", "-u", "runner.py"]
