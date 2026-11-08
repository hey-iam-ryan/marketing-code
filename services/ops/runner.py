"""Vòng lặp Ops; cấu hình nền tảng chỉ được thêm khi có nguồn nội dung thật."""
from __future__ import annotations

import logging
import signal
import time
from pathlib import Path
from typing import Callable, Iterable, Protocol

from ops_queue import OpsQueue, Platform

HEARTBEAT = Path('/tmp/ops-heartbeat')
INTERVAL_SECONDS = 10


class StopCondition(Protocol):
    def is_set(self) -> bool: ...
    def wait(self, timeout: float) -> object: ...


class SignalStop:
    """Signal handler chỉ đổi cờ; không lấy khóa có thể gây deadlock."""
    def __init__(self) -> None:
        self.stopped = False

    def is_set(self) -> bool:
        return self.stopped

    def wait(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while not self.stopped:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(remaining, 0.1))

    def request_stop(self, _signum: int, _frame: object) -> None:
        self.stopped = True


def run_loop(
    bindings: Iterable[tuple[OpsQueue, Platform, Callable[[str], str | None]]],
    stop: StopCondition,
    heartbeat: Path = HEARTBEAT,
    interval: float = INTERVAL_SECONDS,
    clock: Callable[[], float] = time.time,
) -> None:
    """Mỗi hàng đợi chỉ gắn một nền tảng: publish_due chưa lọc theo tài khoản."""
    bindings = tuple(bindings)
    while not stop.is_set():
        heartbeat.touch()
        for queue, platform, current_hash_of in bindings:
            if stop.is_set():
                break
            try:
                queue.publish_due(clock(), platform, current_hash_of)
            except Exception:
                # Ngoại lệ từ client có thể chứa token hoặc nội dung: không ghi chi tiết.
                logging.error('Lượt xử lý nền tảng thất bại; sẽ thử lại')
        stop.wait(interval)


def main(heartbeat: Path = HEARTBEAT) -> None:
    stop = SignalStop()
    signal.signal(signal.SIGTERM, stop.request_stop)
    signal.signal(signal.SIGINT, stop.request_stop)
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    logging.info('Ops bắt đầu; chưa cấu hình nền tảng')
    run_loop((), stop, heartbeat)
    logging.info('Ops đã dừng')


if __name__ == '__main__':
    main()
