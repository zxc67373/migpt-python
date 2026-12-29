"""启动入口：uvicorn 绑定 127.0.0.1:8005。"""

from __future__ import annotations

import logging
import logging.handlers

import uvicorn

from app import app
from config import get_settings


def setup_logging(level: str, log_dir) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    handlers = [
        logging.StreamHandler(),
        logging.handlers.TimedRotatingFileHandler(
            log_dir / "migpt.log", when="midnight", backupCount=14, encoding="utf-8"
        ),
    ]
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), format=fmt, handlers=handlers)
    logging.getLogger("miservice").setLevel(logging.WARNING)


def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level, settings.log_path)
    uvicorn.run(app, host=settings.host, port=settings.port, log_config=None)


if __name__ == "__main__":
    main()
