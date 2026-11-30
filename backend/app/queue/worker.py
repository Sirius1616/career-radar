"""Durable queue worker entrypoint."""

from app.queue import ensure_schema, get_queue_app
from app.queue import handlers as _handlers  # noqa: F401


def main() -> None:
    ensure_schema()
    get_queue_app().run_worker(wait=True, listen_notify=True, queues=["default"])


if __name__ == "__main__":
    main()
