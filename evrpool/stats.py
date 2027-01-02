"""What the page shows: workers, shares, best shares and blocks found. Blocks and best shares are
kept in a JSON file; the rest starts again with the pool."""
import json
import logging
import os
import time
from collections import deque

log = logging.getLogger("stats")

HASHRATE_WINDOW = 600  # seconds of shares behind the hashrate shown
MATURITY = 100  # confirmations before a coinbase can be spent
ON_CHAIN = ("pending", "mature")


class Worker:
    def __init__(self, name: str, address: str):
        self.name, self.address = name, address
        self.software = ""
        self.difficulty = 0.0
        self.accepted = self.rejected = 0
        self.best = 0.0
        self.last_share = 0.0
        self.first_seen = time.time()
        self.active_since = time.time()  # start of the current run of connections
        self.connections = 0
        self.disconnected_at = 0.0
        self.window: deque = deque()  # (time, assigned difficulty) of accepted shares

    def hashrate(self, now: float) -> float:
        while self.window and self.window[0][0] < now - HASHRATE_WINDOW:
            self.window.popleft()
        span = min(HASHRATE_WINDOW, now - self.active_since)
        if span < 30 or not self.window:
            return 0.0
        return sum(d for _, d in self.window) * 2**32 / span


class Stats:
    def __init__(self, path: str, history=None):
        self.path = path
        self.history = history
        self.workers: dict[str, Worker] = {}
        self.started = time.time()
        self.blocks: list[dict] = []
        self.best_since_block: dict | None = None
        self.best_ever: dict | None = None
        self._load()

    def _load(self):
        try:
            with open(self.path) as f:
                data = json.load(f)
            self.blocks = data.get("blocks", [])
            self.best_since_block = data.get("best_since_block")
            self.best_ever = data.get("best_ever")
            # Workers come back as offline, with their totals
            for d in data.get("workers", []):
                w = Worker(d["name"], d["address"])
                w.software, w.accepted, w.rejected, w.best = d.get("software", ""), d.get("accepted", 0), d.get("rejected", 0), d.get("best", 0.0)
                w.first_seen, w.last_share = d.get("firstSeen", w.first_seen), d.get("lastShare", 0.0)
                w.disconnected_at = d.get("disconnectedAt") or d.get("savedAt") or time.time()
                self.workers[w.name] = w
        except FileNotFoundError:
            pass
        except (ValueError, OSError) as e:
            log.warning("Could not read %s (%s); starting with no history", self.path, e)

    def save(self):
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w") as f:
                now = time.time()
                json.dump({"blocks": self.blocks, "best_since_block": self.best_since_block,
                           "best_ever": self.best_ever, "workers": [{
                               "name": w.name, "address": w.address, "software": w.software, "accepted": w.accepted,
                               "rejected": w.rejected, "best": w.best, "firstSeen": w.first_seen, "lastShare": w.last_share,
                               "disconnectedAt": w.disconnected_at or None, "savedAt": now,
                           } for w in self.workers.values() if w.connections or now - w.disconnected_at < 7 * 86400]}, f)
            os.replace(tmp, self.path)
        except OSError as e:
            log.warning("Could not save %s: %s", self.path, e)

    def worker(self, name: str, address: str) -> Worker:
        w = self.workers.get(name)
        if w is None or w.address != address:
            w = self.workers[name] = Worker(name, address)
        return w

    def share(self, w: Worker, assigned: float, actual: float, accepted: bool, height: int, net_diff: float | None = None):
        now = time.time()
        if self.history is not None:
            self.history.record(w.name, assigned, actual, accepted, net_diff)
        if not accepted:
            w.rejected += 1
            return
        w.accepted += 1
        w.last_share = now
        w.window.append((now, assigned))
        w.best = max(w.best, actual)
        # networkDifficulty: the share's own job, since difficulty changes every block
        record = {"difficulty": actual, "networkDifficulty": net_diff, "worker": w.name, "height": height, "time": int(now)}
        changed = False
        if not self.best_since_block or actual > self.best_since_block["difficulty"]:
            self.best_since_block = record
            changed = True
        if not self.best_ever or actual > self.best_ever["difficulty"]:
            self.best_ever = record
            changed = True
        if changed:
            self.save()

    def block(self, w: Worker, height: int, block_hash: str, value: int, status: str, reason: str | None):
        """status: pending (on the chain, maturing), stale (valid, off the chain) or rejected."""
        self.blocks.insert(0, {
            "height": height, "hash": block_hash, "worker": w.name, "address": w.address, "value": value,
            "time": int(time.time()), "status": status, "reason": reason,
            "confirmations": 0,
        })
        if status == "pending":
            self.best_since_block = None
        self.save()

    async def check_blocks(self, rpc, tip: int):
        """Follows found blocks until they mature or leave the chain."""
        changed = False
        for b in self.blocks:
            if b["status"] not in ("pending", "stale"):
                continue
            if b["height"] > tip:
                continue
            try:
                at_height = await rpc.call("getblockhash", b["height"])
            except Exception:
                return
            if at_height != b["hash"]:
                if b["status"] == "pending":
                    b["status"], changed = "orphaned", True
                continue
            if b["status"] == "stale":
                # The chain did build on it after all
                b["status"], b["reason"], changed = "pending", None, True
            confirmations = tip - b["height"] + 1
            if confirmations != b["confirmations"]:
                b["confirmations"], changed = confirmations, True
            if confirmations >= MATURITY:
                b["status"], changed = "mature", True
        if changed:
            self.save()

    def blocks_page(self, page: int, size: int, show: str = "all") -> dict:
        """One page of found blocks, newest first; page 1 is the newest. show is "chain"
        (confirming and mature), "off" (stale, orphaned, rejected) or "all"."""
        on = lambda b: b["status"] in ON_CHAIN
        counts = {"all": len(self.blocks), "chain": sum(map(on, self.blocks))}
        counts["off"] = counts["all"] - counts["chain"]
        if show not in counts:
            show = "all"
        blocks = self.blocks if show == "all" else [b for b in self.blocks if on(b) == (show == "chain")]
        pages = max(1, -(-len(blocks) // size))
        page = min(max(1, page), pages)
        start = (page - 1) * size
        return {"blocks": blocks[start:start + size], "page": page, "pages": pages, "size": size,
                "total": len(blocks), "show": show, "counts": counts}

    def blocks_by_worker(self, now: float) -> list[dict]:
        """Blocks on the chain per worker over the last hour, 6, 12 and 24 hours, 7 days and all
        time, most blocks first."""
        spans = {"1h": 3600, "6h": 6 * 3600, "12h": 12 * 3600, "24h": 86400, "7d": 7 * 86400}
        rows: dict[str, dict] = {}
        for b in self.blocks:
            if b["status"] not in ON_CHAIN:
                continue
            r = rows.setdefault(b["worker"], {"worker": b["worker"], "address": b["address"],
                                              "counts": {k: 0 for k in [*spans, "all"]}, "earned": 0, "last": 0})
            r["counts"]["all"] += 1
            r["earned"] += b["value"]
            r["last"] = max(r["last"], b["time"])
            for k, s in spans.items():
                if now - b["time"] < s:
                    r["counts"][k] += 1
        return sorted(rows.values(), key=lambda r: (-r["counts"]["all"], r["worker"]))

    def summary(self, now: float) -> dict:
        live = [w for w in self.workers.values() if w.connections > 0]
        by_worker = self.blocks_by_worker(now)
        found = {r["worker"]: r["counts"]["all"] for r in by_worker}
        recent = [w for w in self.workers.values() if w.connections == 0 and now - w.disconnected_at < 86400]
        row = lambda w: {
            "name": w.name, "address": w.address, "software": w.software, "difficulty": w.difficulty,
            "hashrate": w.hashrate(now), "accepted": w.accepted, "rejected": w.rejected, "best": w.best,
            "lastShare": int(w.last_share) or None, "since": int(w.first_seen), "online": w.connections > 0,
            "disconnectedAt": int(w.disconnected_at) or None, "blocks": found.get(w.name, 0),
        }
        return {
            "workers": [row(w) for w in sorted(live, key=lambda w: w.name)]
            + [row(w) for w in sorted(recent, key=lambda w: -w.disconnected_at)],
            "hashrate": sum(w.hashrate(now) for w in live),
            "accepted": sum(w.accepted for w in self.workers.values()),
            "rejected": sum(w.rejected for w in self.workers.values()),
            "bestSinceBlock": self.best_since_block,
            "bestEver": self.best_ever,
            # The list is cut to the latest 50; the count covers every block on the chain
            "blocks": self.blocks[:50],
            "blocksFound": sum(b["status"] in ON_CHAIN for b in self.blocks),
            "blocksByWorker": by_worker,
            "earned": {s: sum(b["value"] for b in self.blocks if b["status"] == s) for s in ON_CHAIN},
            "started": int(self.started),
        }
