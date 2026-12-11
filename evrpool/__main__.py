"""Evrmore solo pool: python -m evrpool. Configured from the environment."""
import asyncio
import logging
import os
import signal

from aiohttp import web

from .history import History
from .rpc import Rpc
from .settings import Settings
from .stats import Stats
from .stratum import StratumServer
from .template import Templates
from .web import Web


class Pool:
    pass


def env(name: str, default: str) -> str:
    return os.environ.get(name, default)


async def watch_blocks(pool):
    """Follows the blocks the pool found as the chain grows."""
    tip = None
    while True:
        await asyncio.sleep(15)
        height = pool.templates.chain.get("blocks")
        if height is not None and height != tip:
            tip = height
            await pool.stats.check_blocks(pool.rpc, height)


async def save_often(pool):
    """Worker totals and chart history, written every 5 minutes."""
    while True:
        await asyncio.sleep(300)
        pool.stats.save()
        pool.history.save()


async def main():
    logging.basicConfig(level=env("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    data = env("DATA_DIR", "/data")
    os.makedirs(data, exist_ok=True)
    # Only mainnet mines with EvrProgPoW; Evrmore's testnet and regtest use SHA256d
    network = env("NETWORK", "main")
    if network != "main":
        raise SystemExit("NETWORK must be main: Evrmore mines with EvrProgPoW only on mainnet")

    pool = Pool()
    pool.network = network
    pool.rpc = Rpc(env("RPC_HOST", "127.0.0.1"), int(env("RPC_PORT", "8819")), env("RPC_USER", ""), env("RPC_PASS", ""))
    pool.settings = Settings(os.path.join(data, "settings.json"), float(env("START_DIFFICULTY", "0.5")))
    pool.history = History(os.path.join(data, "history.json"))
    pool.stats = Stats(os.path.join(data, "pool.json"), pool.history)
    pool.templates = Templates(pool.rpc, pool.settings, network, ntime_roll=int(env("NTIME_ROLL", "60")),
                               max_txs=int(env("MAX_TXS", "10000")))
    stratum_port = int(env("STRATUM_PORT", "54321"))
    stratum = StratumServer(pool.templates, pool.stats, pool.settings, network, float(env("MIN_DIFFICULTY", "0.0001")))
    trusted = [s.strip() for s in env("TRUSTED_PROXY", "").split(",") if s.strip()]
    site = Web(pool, int(env("STRATUM_PUBLIC_PORT", str(stratum_port))), trusted)

    runner = web.AppRunner(site.app(), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(env("WEB_PORT", "3000"))).start()
    logging.getLogger("web").info("Page on port %s", env("WEB_PORT", "3000"))

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    tasks = [asyncio.create_task(t) for t in (pool.templates.run(), stratum.serve("0.0.0.0", stratum_port), watch_blocks(pool),
                                              save_often(pool))]
    await stop.wait()
    for t in tasks:
        t.cancel()
    pool.stats.save()
    pool.history.save()
    await pool.rpc.close()
    await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
