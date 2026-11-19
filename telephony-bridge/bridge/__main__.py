import asyncio
import logging
import os
import sys

import aiohttp
from aiohttp import web

from bridge.app import BridgeApp, health_app
from bridge.ari import AriClient
from bridge.backend import BackendClient
from bridge.config import ConfigError, load_config


async def _serve() -> None:
    config = load_config()
    async with aiohttp.ClientSession() as http:
        ari = AriClient(
            http, config.ari_url, config.ari_username, config.ari_password, config.ari_app
        )
        backend = BackendClient(http, config.backend_url, config.bridge_secret)
        bridge = BridgeApp(config, ari, backend, http)
        runner = web.AppRunner(health_app(bridge))
        await runner.setup()
        await web.TCPSite(runner, config.health_host, config.health_port).start()
        try:
            await bridge.run()
        finally:
            await runner.cleanup()


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        asyncio.run(_serve())
    except ConfigError as exc:
        sys.exit(f"Configuration error: {exc}")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
