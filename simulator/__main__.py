"""Run a standalone registrar or pair it with the unmodified web application."""

import argparse
import tempfile
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

from .server import make_target, sample_config


def preview(path):
    from shiep.config import write_config
    from shiep.webui.app import make_app

    async def registrar(app):
        async with TestServer(make_target()) as target:
            origin = str(target.make_url("/")).rstrip("/")
            write_config(path, sample_config(origin))
            print(f"Local registrar at {origin}. Settings reset on exit. Use sample cookies only.")
            yield

    app = make_app(path)
    app.cleanup_ctx.append(registrar)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web", action="store_true", help="Open the Web UI with a temporary configuration")
    parser.add_argument("--port", type=int, help="Listening port (8766, or 8765 with --web)")
    args = parser.parse_args()
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if args.web:
        with tempfile.TemporaryDirectory() as directory:
            app = preview(Path(directory) / "config.toml")
            web.run_app(
                app, host="127.0.0.1", port=args.port or 8765, handler_cancellation=True, access_log=None
            )
    else:
        web.run_app(make_target(), host="127.0.0.1", port=args.port or 8766)


if __name__ == "__main__":
    main()
