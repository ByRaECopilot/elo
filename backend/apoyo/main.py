import logging

from apoyo.app import create_app


def _configure_logging() -> None:
    """Uvicorn solo configura sus propios loggers: sin esto los `apoyo.*` de nivel INFO no llegan a `docker logs`."""
    root = logging.getLogger("apoyo")
    if root.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    root.propagate = False


_configure_logging()
app = create_app()
