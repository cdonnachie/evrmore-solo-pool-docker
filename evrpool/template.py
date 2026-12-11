"""Block templates from the node, turned into stratum jobs.

A job is shared by every miner. Each connection gets its own header hash for it: the coinbase
pays the connection's address and carries its extranonce, so no two connections work on the same
header, and the merkle branch from the coinbase is the same for every coinbase."""
import asyncio
import logging
import time
from dataclasses import dataclass, field

from . import consensus as c
from .rpc import RpcError

log = logging.getLogger("template")

JOBS_KEPT = 10


def merkle_branch(txids_le: list) -> list:
    """Sibling hashes from the coinbase (index 0) to the root, given the other txids in order."""
    branch = []
    level = [None] + list(txids_le)
    while len(level) > 1:
        if len(level) & 1:
            level.append(level[-1])
        branch.append(level[1])
        level = [None] + [c.dsha256(level[i] + level[i + 1]) for i in range(2, len(level), 2)]
    return branch


@dataclass
class Work:
    """One connection's header on a job."""
    header80: bytes
    header_hash: bytes
    coinbase: bytes


@dataclass
class Job:
    id: str
    height: int
    prev_hash: str  # as the node shows it
    version: int
    bits: str
    target: int
    ntime: int
    value: int  # the whole coinbase: subsidy and fees
    devfund: tuple | None  # (value, script) the coinbase must pay, or None
    witness_commitment: bytes | None
    tag: bytes
    seed: bytes
    txs: list  # raw transactions, hex
    branch: list  # merkle branch, bytes
    clean: bool
    issued_at: float = field(default_factory=time.time)

    @property
    def network_diff(self) -> float:
        return c.target_to_diff(self.target)

    @property
    def miner_value(self) -> int:
        return self.value - (self.devfund[0] if self.devfund else 0)

    def work(self, script: bytes, extranonce: bytes) -> Work:
        outputs = [(self.miner_value, script)]
        if self.devfund:
            outputs.append(self.devfund)
        cb, txid = c.coinbase(self.height, self.tag, extranonce, outputs, self.witness_commitment)
        root = txid
        for sib in self.branch:
            root = c.dsha256(root + sib)
        h80 = c.header_input(self.version, bytes.fromhex(self.prev_hash)[::-1], root, self.ntime, self.bits, self.height)
        return Work(h80, c.header_hash(h80), cb)

    def block(self, work: Work, nonce: int, mix_hash: bytes) -> bytes:
        return (c.block_header(work.header80, nonce, mix_hash) + c.var_int(1 + len(self.txs)) + work.coinbase
                + b"".join(bytes.fromhex(t) for t in self.txs))


class Templates:
    def __init__(self, rpc, settings, network: str, ntime_roll: int = 60, max_txs: int = 10000):
        self.rpc = rpc
        self.settings = settings
        self.network = network
        self.ntime_roll = ntime_roll
        self.max_txs = max_txs
        self.jobs: dict[str, Job] = {}
        self.current: Job | None = None
        self.counter = 0
        self.listeners = []  # async callables taking the new job
        self.error: str | None = None
        self.chain: dict = {}
        self._seed: tuple[int, bytes] | None = None
        self._refresh = asyncio.Event()

    def job(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def refresh_soon(self):
        self._refresh.set()

    def seed(self, height: int) -> bytes:
        epoch = height // c.EPOCH_LENGTH
        if self._seed is None or self._seed[0] != epoch:
            self._seed = (epoch, c.seed_hash(height))
        return self._seed[1]

    async def _make_job(self) -> Job:
        t = await self.rpc.call("getblocktemplate", {"rules": ["segwit"]})
        txs = t["transactions"]
        value = int(t["coinbasevalue"])
        fund = (t.get("coinbasetxn") or {}).get("minerdevfund") or {}
        fund_value = int(fund.get("minimumvalue", 0))
        if self.max_txs and len(txs) > self.max_txs and all("fee" in tx for tx in txs[self.max_txs:]):
            # Leave the rest for the next block; their fees leave the coinbase with them, and the
            # dev fund is 10% of what is left, as the node's GetMinerDevFundAmount works it out
            value -= sum(int(tx["fee"]) for tx in txs[self.max_txs:])
            txs = txs[:self.max_txs]
            fund_value = 10 * value // 100
        devfund = None
        if fund.get("addresses"):
            devfund = (fund_value, c.address_script(fund["addresses"][0], self.network))
        commitment = t.get("default_witness_commitment")
        new_block = self.current is None or self.current.prev_hash != t["previousblockhash"]
        self.counter += 1
        return Job(
            id=format(self.counter, "x"),
            height=t["height"],
            prev_hash=t["previousblockhash"],
            version=t["version"],
            bits=t["bits"],
            target=int(t["target"], 16),
            ntime=max(int(time.time()), t.get("mintime", 0)),
            value=value,
            devfund=devfund,
            witness_commitment=bytes.fromhex(commitment) if commitment else None,
            tag=self.settings.coinbase_tag(),
            seed=self.seed(t["height"]),
            txs=[tx["data"] for tx in txs],
            branch=merkle_branch([bytes.fromhex(tx["txid"])[::-1] for tx in txs]),
            clean=new_block,
        )

    async def _publish(self, job: Job):
        self.current = job
        self.jobs[job.id] = job
        for old in sorted(self.jobs, key=lambda k: int(k, 16))[:-JOBS_KEPT]:
            del self.jobs[old]
        log.info("Job %s: height %d, %d transactions%s", job.id, job.height, len(job.txs), ", clean" if job.clean else "")
        for listener in self.listeners:
            await listener(job)

    async def run(self):
        """Keeps a current job: a new one at each new block (checked every second), each
        ntime_roll seconds for new transactions and time, and when asked to."""
        last_job_at = 0.0
        while True:
            try:
                info = await self.rpc.call("getblockchaininfo")
                self.chain = info
                best = info["bestblockhash"]
                if info.get("initialblockdownload"):
                    self.error = "The node is still synchronising; mining starts once it has caught up."
                elif (self.current is None or best != self.current.prev_hash or self._refresh.is_set()
                        or time.time() - last_job_at >= self.ntime_roll):
                    self._refresh.clear()
                    await self._publish(await self._make_job())
                    last_job_at = time.time()
                    self.error = None
            except RpcError as e:
                self.error = str(e)
                log.warning("Node: %s", e)
                await asyncio.sleep(4)
            except Exception:
                log.exception("Template update failed")
                self.error = "Block templates cannot be built; the log says why."
                await asyncio.sleep(4)
            try:
                await asyncio.wait_for(self._refresh.wait(), 1.0)
            except asyncio.TimeoutError:
                pass
