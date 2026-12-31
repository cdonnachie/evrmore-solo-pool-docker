"""The pool's page and its JSON API."""
import json
import logging
import os
import socket
import time

from aiohttp import web

from . import consensus as c

log = logging.getLogger("web")

STATIC = os.path.join(os.path.dirname(__file__), "static")
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg",
         ".ttf": "font/ttf", ".txt": "text/plain"}
SECURITY = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                               "connect-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def default_gateway() -> str | None:
    """The IPv4 default gateway, from the kernel's routing table."""
    try:
        with open("/proc/net/route") as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if parts[1] == "00000000" and parts[2] != "00000000":
                    return socket.inet_ntoa(int(parts[2], 16).to_bytes(4, "little"))
    except OSError:
        pass
    return None


class Web:
    def __init__(self, pool, stratum_port: int, trusted_proxy: list):
        self.pool = pool
        self.stratum_port = stratum_port
        self.trusted = trusted_proxy
        self.mining_info = {}
        self.mining_info_at = 0.0
        self.files = {}
        for root, _, names in os.walk(STATIC):
            for n in names:
                full = os.path.join(root, n)
                with open(full, "rb") as f:
                    self.files["/" + os.path.relpath(full, STATIC).replace(os.sep, "/")] = f.read()

    def app(self) -> web.Application:
        app = web.Application(client_max_size=4096)
        app.router.add_get("/api/state", self.state)
        app.router.add_get("/api/history", self.history)
        app.router.add_get("/api/blocks", self.blocks)
        app.router.add_get("/api/settings", self.get_settings)
        app.router.add_post("/api/settings", self.post_settings)
        app.router.add_get("/{path:.*}", self.static)
        return app

    def json(self, value, status=200):
        return web.json_response(value, status=status, headers={**SECURITY, "Cache-Control": "no-store"})

    async def static(self, req):
        path = "/" + req.match_info["path"]
        body = self.files.get("/index.html" if path == "/" else path)
        if body is None:
            return web.Response(status=404, text="Not found", headers=SECURITY)
        ext = os.path.splitext(path if path != "/" else "/index.html")[1]
        cache = "public, max-age=86400" if ext in (".ttf", ".svg", ".png", ".jpg") else "no-cache"
        return web.Response(body=body, content_type=TYPES.get(ext, "application/octet-stream"),
                            headers={**SECURITY, "Cache-Control": cache})

    async def state(self, req):
        p = self.pool
        now = time.time()
        if now - self.mining_info_at > 30:
            try:
                self.mining_info = await p.rpc.call("getmininginfo")
                self.mining_info_at = now
            except Exception:
                pass
        job = p.templates.current
        summary = p.stats.summary(now)
        net_hash = self.mining_info.get("networkhashps")
        return self.json({
            "error": p.templates.error,
            "network": p.network,
            "stratumPort": self.stratum_port,
            "height": job.height if job else None,
            "difficulty": job.network_diff if job else self.mining_info.get("difficulty"),
            "networkHashrate": net_hash,
            "reward": job.miner_value if job else None,
            "transactions": len(job.txs) if job else None,
            "spacing": 60,
            "name": p.settings.values["name"],
            "hashrateAverages": {f"{s // 3600}h": v for s, v in p.history.averages().items()},
            **summary,
        })

    async def history(self, req):
        return self.json(self.pool.history.series(req.query.get("range", "24h")))

    async def blocks(self, req):
        def number(name, default):
            try:
                return int(req.query.get(name, default))
            except ValueError:
                return default
        return self.json(self.pool.stats.blocks_page(number("page", 1), min(max(number("size", 50), 1), 200),
                                                     req.query.get("show", "all")))

    async def get_settings(self, req):
        return self.json({"values": self.pool.settings.values, "min": 0.0001, "max": 1e6})

    async def trusted_client(self, req) -> bool:
        if not self.trusted:
            return True
        peer = (req.remote or "").removeprefix("::ffff:")
        for name in self.trusted:
            if name == "gateway":
                if peer == default_gateway():
                    return True
                continue
            try:
                infos = socket.getaddrinfo(name, None)
            except OSError:
                continue
            if any(i[4][0].removeprefix("::ffff:") == peer for i in infos):
                return True
        return False

    async def post_settings(self, req):
        # A form on another site cannot send JSON, and a script there is stopped by the Origin check
        origin = req.headers.get("Origin")
        if not req.content_type == "application/json" or (origin and origin.split("://", 1)[-1] != req.host):
            return self.json({"error": "Refused."}, 403)
        if not await self.trusted_client(req):
            return self.json({"error": "Settings can only be changed through the app's own page."}, 403)
        try:
            body = await req.json()
        except (ValueError, web.HTTPException):
            body = None
        try:
            error = self.pool.settings.save(body)
        except OSError as e:
            log.warning("Saving settings failed: %s", e)
            return self.json({"error": "The settings could not be saved. Restarting the app fixes this."}, 500)
        if error:
            return self.json({"error": error}, 400)
        # The new name goes into the next job's coinbase
        self.pool.templates.refresh_soon()
        return self.json({"ok": True})

