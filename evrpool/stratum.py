"""Stratum for EvrProgPoW GPU miners, in the form KAWPOW miners speak it. Each connection is paid
to the address in its username (ADDRESS.worker).

  mining.subscribe   -> [null, extranonce]; the extranonce also starts each nonce the miner tries
  mining.set_target  <- the share target
  mining.notify      <- [job id, header hash, seed hash, share target, clean, height, bits]
  mining.submit      -> [worker, job id, nonce, header hash, mix hash]
"""
import asyncio
import json
import logging
import time
from collections import deque

from . import consensus as c
from .rpc import RpcError
from .vardiff import VarDiff

log = logging.getLogger("stratum")

MAX_LINE = 16384
MAX_CONNECTIONS = 256
EXTRANONCE_SIZE = 2


class StratumError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _hex(value, size: int) -> bytes:
    s = str(value).lower()
    if s.startswith("0x"):
        s = s[2:]
    b = bytes.fromhex(s)
    if len(b) != size:
        raise ValueError
    return b


class SessionWork:
    """A connection's header on a job and the share difficulty it was last sent with. Shares
    found under the previous, lower difficulty still count for a few seconds after a rise: they
    were on their way when the new target went out."""
    GRACE = 15.0

    def __init__(self, work, diff: float):
        self.work, self.diff = work, diff
        self.previous, self.changed_at = diff, 0.0

    def set(self, diff: float):
        if diff != self.diff:
            self.previous, self.diff, self.changed_at = self.diff, diff, time.time()

    def assigned(self, share_diff: float) -> float:
        """The difficulty this share is held to."""
        if share_diff < self.diff and time.time() - self.changed_at < self.GRACE:
            return min(self.diff, self.previous)
        return self.diff


class Session:
    def __init__(self, pool, reader, writer, extranonce: bytes):
        self.pool, self.reader, self.writer = pool, reader, writer
        self.peer = writer.get_extra_info("peername")
        self.extranonce = extranonce
        self.script: bytes | None = None
        self.worker = None
        self.vardiff: VarDiff | None = None
        self.software = ""
        # Per job id: this connection's header and the share difficulty it was sent with
        self.work: dict = {}
        self.submitted: deque = deque(maxlen=500)
        self.last_activity = time.time()
        self.closed = False

    # --- sending ---
    async def send(self, obj: dict):
        if self.closed:
            return
        try:
            self.writer.write((json.dumps(obj, separators=(",", ":")) + "\n").encode())
            await asyncio.wait_for(self.writer.drain(), 10)
        except (ConnectionError, asyncio.TimeoutError, RuntimeError):
            self.close()

    async def notify(self, method: str, params: list):
        await self.send({"id": None, "method": method, "params": params})

    async def send_job(self, job, clean: bool | None = None):
        """Sends the job with this connection's header and its current share target."""
        if self.script is None:
            return
        if self.vardiff:
            self.vardiff.cap(job.network_diff)
        diff = self.vardiff.difficulty
        self.worker.difficulty = diff
        entry = self.work.get(job.id)
        if entry is None:
            entry = self.work[job.id] = SessionWork(job.work(self.script, self.extranonce), diff)
            for old in [k for k in self.work if k not in self.pool.templates.jobs]:
                del self.work[old]
        entry.set(diff)
        target = format(c.diff_to_target(diff), "064x")
        await self.notify("mining.set_target", [target])
        await self.notify("mining.notify", [
            job.id, entry.work.header_hash.hex(), job.seed.hex(), target,
            job.clean if clean is None else clean, job.height, job.bits,
        ])
        self.last_activity = time.time()

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self.writer.close()
            except Exception:
                pass

    # --- the connection ---
    async def run(self):
        try:
            while not self.closed:
                try:
                    line = await asyncio.wait_for(self.reader.readline(), 600)
                except (asyncio.TimeoutError, asyncio.LimitOverrunError, ValueError):
                    break
                if not line:
                    break
                try:
                    msg = json.loads(line)
                    if not isinstance(msg, dict):
                        raise ValueError
                except ValueError:
                    break
                await self.handle(msg)
        except ConnectionError:
            pass
        finally:
            self.close()
            self.pool.gone(self)

    async def handle(self, msg: dict):
        method, params, mid = msg.get("method"), msg.get("params") or [], msg.get("id")
        handler = {
            "mining.subscribe": self.subscribe,
            "mining.authorize": self.authorize,
            "mining.submit": self.submit,
            "mining.extranonce.subscribe": self.ignore,
            "eth_submitHashrate": self.ignore,
        }.get(method)
        try:
            if handler is None:
                raise StratumError(20, "Unknown method")
            result = await handler(*params) if isinstance(params, list) else await handler(**params)
            await self.send({"id": mid, "result": result, "error": None})
            if method == "mining.authorize" and result is True:
                await self.start_mining()
        except StratumError as e:
            await self.send({"id": mid, "result": None, "error": [e.code, str(e), None]})
        except TypeError:
            await self.send({"id": mid, "result": None, "error": [20, "Wrong parameters", None]})

    async def subscribe(self, software="", *_, **__):
        self.software = str(software)[:64]
        return [None, self.extranonce.hex()]

    async def ignore(self, *_, **__):
        return True

    async def authorize(self, username="", password="", *_, **__):
        username = str(username).strip()
        address, _, worker = username.partition(".")
        try:
            script = c.address_script(address, self.pool.network)
        except ValueError:
            raise StratumError(24, f"Log in with an Evrmore address, as ADDRESS.worker ({address or 'none given'} is not one)")
        name = f"{address}.{worker}" if worker else address
        self.script = script
        self.work.clear()
        self.worker = self.pool.stats.worker(name[:80], address)
        self.worker.software = self.software
        if self.worker.connections == 0:
            self.worker.active_since = time.time()
            # A new run: shares from before it would be divided by its short span
            self.worker.window.clear()
        self.worker.connections += 1
        # "d=0.5" in the password asks for a starting difficulty
        start = self.pool.settings.start_difficulty()
        for part in str(password).split(","):
            k, _, v = part.partition("=")
            if k.strip() == "d":
                try:
                    start = float(v)
                except ValueError:
                    pass
        self.vardiff = VarDiff(start, minimum=self.pool.min_difficulty)
        log.info("%s authorised from %s (%s)", name, self.peer[0] if self.peer else "?", self.software or "unknown miner")
        return True

    async def start_mining(self):
        job = self.pool.templates.current
        if job:
            await self.send_job(job, clean=True)

    async def keepalive(self):
        """Lowers the difficulty of a miner that has gone quiet, and keeps the line busy."""
        if self.vardiff is None:
            return
        lowered = self.vardiff.idle_check()
        job = self.pool.templates.current
        if job and (lowered or time.time() - self.last_activity > 45):
            await self.send_job(job, clean=False)

    # --- shares ---
    def _find(self, job_id: str, header_hash: bytes):
        """This connection's work the share was for: by job id, or, when a miner answers a
        notify late, by the header hash it sends back."""
        entry = self.work.get(job_id)
        if entry and entry.work.header_hash == header_hash:
            return job_id, entry
        for jid, e in self.work.items():
            if e.work.header_hash == header_hash:
                return jid, e
        return None, None

    async def submit(self, worker="", job_id="", nonce="", header_hash="", mix_hash="", *_, **__):
        if self.script is None:
            raise StratumError(24, "Not authorised")
        self.last_activity = time.time()
        try:
            nonce_b = _hex(nonce, 8)
            hh = _hex(header_hash, 32)
            mix = _hex(mix_hash, 32)
        except (ValueError, TypeError):
            raise StratumError(20, "Malformed share")
        nonce_i = int.from_bytes(nonce_b, "big")
        key = (hh, nonce_i)
        if key in self.submitted:
            raise StratumError(22, "Duplicate share")
        templates = self.pool.templates
        current = templates.current
        jid, entry = self._find(str(job_id), hh)
        job = templates.job(jid) if jid else None
        if job is None:
            self.pool.stats.share(self.worker, self.vardiff.difficulty, 0, False, 0, current.network_diff if current else None)
            raise StratumError(21, "Job not found (stale)")
        pow_hash = c.final_hash(hh, nonce_i, mix)
        value = int.from_bytes(pow_hash, "big")
        share_diff = c.DIFF1 / max(1, value)
        work, assigned = entry.work, entry.assigned(share_diff)
        is_block = value <= job.target
        if not is_block and share_diff < assigned * 0.999:
            self.pool.stats.share(self.worker, assigned, share_diff, False, job.height, job.network_diff)
            raise StratumError(23, f"Low difficulty share ({share_diff:.3g} < {assigned:.3g})")

        self.submitted.append(key)
        self.pool.stats.share(self.worker, assigned, share_diff, True, job.height, job.network_diff)
        if is_block:
            await self.pool.found_block(self, job, work, nonce_i, mix, pow_hash)
        if assigned == self.vardiff.difficulty and self.vardiff.record() and current:
            await self.send_job(current, clean=False)
        return True


class StratumServer:
    def __init__(self, templates, stats, settings, network: str, min_difficulty: float):
        self.templates, self.stats, self.settings = templates, stats, settings
        self.network, self.min_difficulty = network, min_difficulty
        self.sessions: set[Session] = set()
        self.counter = int(time.time()) & 0xFFFF  # extranonces differ across restarts
        templates.listeners.append(self.broadcast)

    async def serve(self, host: str, port: int):
        server = await asyncio.start_server(self.accept, host, port, limit=MAX_LINE)
        log.info("Stratum on port %d", port)
        asyncio.create_task(self._keepalive())
        async with server:
            await server.serve_forever()

    def _extranonce(self) -> bytes:
        used = {s.extranonce for s in self.sessions}
        for _ in range(1 << 16):
            self.counter = (self.counter + 1) & 0xFFFF
            en = self.counter.to_bytes(EXTRANONCE_SIZE, "big")
            if en not in used:
                return en
        raise RuntimeError("no extranonce free")

    async def accept(self, reader, writer):
        if len(self.sessions) >= MAX_CONNECTIONS:
            writer.close()
            return
        s = Session(self, reader, writer, self._extranonce())
        self.sessions.add(s)
        await s.run()

    def gone(self, s: Session):
        self.sessions.discard(s)
        if s.worker:
            s.worker.connections = max(0, s.worker.connections - 1)
            if s.worker.connections == 0:
                s.worker.disconnected_at = time.time()
            log.info("%s disconnected", s.worker.name)

    async def broadcast(self, job):
        await asyncio.gather(*(s.send_job(job) for s in list(self.sessions)), return_exceptions=True)

    async def _keepalive(self):
        while True:
            await asyncio.sleep(30)
            for s in list(self.sessions):
                try:
                    await s.keepalive()
                except Exception:
                    log.exception("Keepalive failed")

    async def found_block(self, session: Session, job, work, nonce: int, mix: bytes, pow_hash: bytes):
        block_hash = pow_hash.hex()
        block = job.block(work, nonce, mix)
        log.info("Block candidate at height %d from %s: %s", job.height, session.worker.name, block_hash)
        reason = None
        try:
            result = await self.templates.rpc.call("submitblock", block.hex(), timeout=60)
            if result is None or result == "duplicate":
                status = "pending"
            elif result in ("inconclusive", "duplicate-inconclusive", "inconclusive-not-best-prevblk"):
                # Valid, but another block at this height came first: it stays off the chain
                # unless the chain later builds on it
                status, reason = "stale", "Another block at this height came first."
            else:
                status, reason = "rejected", str(result)
        except RpcError as e:
            status, reason = "rejected", str(e)
        if status == "pending":
            log.info("Block %d accepted: %s", job.height, block_hash)
        else:
            log.warning("Block %d %s: %s", job.height, status, reason)
        self.stats.block(session.worker, job.height, block_hash, job.miner_value, status, reason)
        self.templates.refresh_soon()
