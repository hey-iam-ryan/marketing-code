FROM python:3.12.8-slim

RUN groupadd --system ops && useradd --system --gid ops --home-dir /app ops \
    && mkdir -p /app /data /packages && chown ops:ops /app /data /packages
WORKDIR /app
COPY --chown=ops:ops ops_queue.py runner.py telegram_channel.py token_expiry.py x_intent.py facebook_page.py youtube_channel.py package.py reports.py ./
USER ops
CMD ["python", "-u", "runner.py"]
