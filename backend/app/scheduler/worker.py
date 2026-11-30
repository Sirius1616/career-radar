"""APScheduler worker entrypoint for data-driven workflows."""

import signal
import threading

from app.scheduler.service import Scheduler


def main() -> None:
    scheduler = Scheduler()
    stop = threading.Event()

    def request_stop(_signum: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    scheduler.start()
    try:
        while not stop.wait(1):
            pass
    finally:
        scheduler.shutdown()


if __name__ == "__main__":
    main()
