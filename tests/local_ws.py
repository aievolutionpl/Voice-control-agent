"""Loopback-only test WebSockets. All frames and clients are synthetic."""

import sys
from contextlib import asynccontextmanager
from functools import partial
from tempfile import TemporaryDirectory

from websockets.asyncio.client import connect, unix_connect
from websockets.asyncio.server import serve, unix_serve


@asynccontextmanager
async def local_server(handler):
    """Yield a connector that always dials this test server regardless of URI."""
    if sys.platform == "win32":
        # Windows asyncio lacks Unix sockets. Use an ephemeral loopback port,
        # disabling proxies and browser clients even for these offline tests.
        async with serve(handler, "127.0.0.1", 0, origins=[None]) as server:
            port = server.sockets[0].getsockname()[1]
            yield partial(connect, host="127.0.0.1", port=port, proxy=None)
    else:
        with TemporaryDirectory(dir="/tmp") as tmp:
            path = tmp + "/ws"
            async with unix_serve(handler, path):
                yield lambda uri: unix_connect(path, uri=uri)
