"""Unit tests: python -m unittest discover -s tests (needs aiohttp installed)."""
import asyncio
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from evrpool import consensus as c  # noqa: E402
from evrpool.settings import Settings  # noqa: E402
from evrpool.stats import Stats  # noqa: E402
from evrpool.stratum import Session, StratumError, StratumServer  # noqa: E402
from evrpool.template import Job, Templates, merkle_branch  # noqa: E402

DEVFUND = "eHNUGzw8ZG9PGC8gKtnneyMaQXQTtAUm98"  # one of the mainnet miner dev fund addresses


def b58check(version: int, payload: bytes) -> str:
    raw = bytes([version]) + payload
    raw += c.dsha256(raw)[:4]
    n = int.from_bytes(raw, "big")
    s = ""
    while n:
        n, r = divmod(n, 58)
        s = c.B58[r] + s
    return "1" * (len(raw) - len(raw.lstrip(b"\0"))) + s


ADDR = b58check(33, bytes(range(20)))  # an E... address


class Consensus(unittest.TestCase):
    def test_keccak_and_seed(self):
        self.assertEqual(c.keccak256(b"").hex(), "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")
        self.assertEqual(c.seed_hash(11999), bytes(32))
        # Epoch 1 seed, as ethash computes it: Keccak-256 of 32 zero bytes
        self.assertEqual(c.seed_hash(12000).hex(), "290decd9548b62a8d60345a988386fc84ba6bc95484008f6362f93160ef3e563")

    def test_genesis(self):
        """Mainnet genesis: the hash the node asserts at start-up (chainparams.cpp)."""
        h80 = c.header_input(4, bytes(32), bytes.fromhex("c191c775b10d2af1fcccb4121095b2a018f1bee84fa5efb568fcddd383969262")[::-1],
                             1667072172, "1e00ffff", 0)
        self.assertEqual(c.final_hash(c.header_hash(h80), 1777396, bytes(32)).hex(),
                         "0000007b11d0481b2420a7c656ef76775d54ab5b29ee7ea250bc768535693b05")

    def test_mainnet_block_2000000(self):
        """A mined block, with its mix hash, as getblock shows it."""
        h80 = c.header_input(0x30000000, bytes.fromhex("00000000047804451de2c987db66b1e35a602d16f6074be4dff24c4a7472c92f")[::-1],
                             bytes.fromhex("5f96db53347e3c64cf0cc818ee2a1aef79e02eb0fa56da4981805131663961dc")[::-1],
                             1788025230, "1c09dd3a", 2000000)
        hh = c.header_hash(h80)
        self.assertEqual(hh.hex(), "3741aa7b07dc7ddefb8b92799bd30911eb4cc53b31f8f4ac3f711bbaa66cb236")
        mix = bytes.fromhex("6c53cee71a94af4309400f2c799f700caa88e202ecc7c3f182be769e873bfdf1")
        self.assertEqual(c.final_hash(hh, 0xd188800003ba9aae, mix).hex(),
                         "00000000096530c1cfdaba8ddb9630d5e2c8d0c984b15db0ea614783aebefe99")

    def test_addresses(self):
        self.assertEqual(c.address_script(ADDR, "main"), b"\x76\xa9\x14" + bytes(range(20)) + b"\x88\xac")
        self.assertEqual(c.address_script(DEVFUND, "main")[:2], b"\xa9\x14")
        for bad, net in [(ADDR, "regtest"), (b58check(0, bytes(20)), "main"), (ADDR[:-1] + ("2" if ADDR[-1] != "2" else "3"), "main"),
                         ("", "main"), ("0OIl", "main")]:
            with self.assertRaises(ValueError):
                c.address_script(bad, net)

    def test_script_height(self):
        self.assertEqual(c.script_height(16), b"\x60")
        self.assertEqual(c.script_height(17), b"\x01\x11")
        self.assertEqual(c.script_height(128), b"\x02\x80\x00")
        self.assertEqual(c.script_height(2148229), bytes([3]) + (2148229).to_bytes(3, "little"))

    def test_merkle(self):
        for n in range(0, 12):
            txids = [c.dsha256(bytes([i])) for i in range(n)]
            cb = c.dsha256(b"coinbase")
            root = cb
            for sib in merkle_branch(txids):
                root = c.dsha256(root + sib)
            self.assertEqual(root, c.merkle_root([cb] + txids), n)

    def test_coinbase_witness(self):
        commitment = bytes.fromhex("6a24aa21a9ed") + bytes(32)
        full, txid = c.coinbase(2148229, b"/t/", b"\0\1", [(900, b"\x51")], commitment)
        stripped, txid2 = c.coinbase(2148229, b"/t/", b"\0\1", [(900, b"\x51"), (0, commitment)], None)
        self.assertEqual(txid, txid2)
        self.assertEqual(full[4:6], b"\x00\x01")
        self.assertEqual(full[-38:], b"\x01\x20" + bytes(32) + bytes(4))
        self.assertEqual(len(full), len(stripped) + 2 + 34)
        c.coinbase(2148229, b"/evrmore-solo/" + b"x" * 32 + b"/", b"\0\1", [(1, b"\x51")], None)
        with self.assertRaises(ValueError):
            c.coinbase(2148229, b"x" * 95, b"\0\1", [(1, b"\x51")], None)


class FakeWriter:
    def __init__(self):
        self.lines = []

    def write(self, b):
        self.lines.append(b)

    async def drain(self):
        pass

    def get_extra_info(self, _):
        return ("127.0.0.1", 1)

    def close(self):
        pass


class FakeRpc:
    def __init__(self):
        self.submitted = []

    async def call(self, method, *params, timeout=30):
        if method == "submitblock":
            self.submitted.append(params[0])
            return None
        raise AssertionError(method)


class Shares(unittest.TestCase):
    MIX = bytes(range(32))

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.settings = Settings(os.path.join(self.dir, "s.json"), 1.0)
        self.stats = Stats(os.path.join(self.dir, "p.json"))
        self.rpc = FakeRpc()
        self.templates = Templates(self.rpc, self.settings, "main")
        self.pool = StratumServer(self.templates, self.stats, self.settings, "main", 1e-15)

    def job(self, jid, target=1, txs=()):
        j = Job(id=jid, height=2148229 + int(jid, 16), prev_hash=f"{int(jid, 16):064x}", version=0x30000000, bits="1c09dd3a",
                target=target, ntime=1797000000, value=2_000_000_000_000, devfund=(200_000_000_000, c.address_script(DEVFUND, "main")),
                witness_commitment=bytes.fromhex("6a24aa21a9ed") + bytes(32), tag=b"/evrmore-solo/", seed=bytes(32),
                txs=list(txs), branch=[], clean=True)
        self.templates.jobs[jid] = j
        self.templates.current = j
        return j

    def session(self, diff="1e-15"):
        w = FakeWriter()
        s = Session(self.pool, None, w, bytes.fromhex("0001"))
        asyncio.run(s.authorize(ADDR + ".rig", f"d={diff}"))
        return s

    def notify(self, s, job):
        asyncio.run(s.send_job(job))
        return s.work[job.id].work.header_hash

    def submit(self, s, jid, hh, nonce):
        return asyncio.run(s.submit("w", jid, f"0x{nonce:016x}", "0x" + hh.hex(), "0x" + self.MIX.hex()))

    def test_bad_address(self):
        s = Session(self.pool, None, FakeWriter(), b"\0\1")
        with self.assertRaises(StratumError) as e:
            asyncio.run(s.authorize("not-an-address.rig", "x"))
        self.assertEqual(e.exception.code, 24)

    def test_notify(self):
        s = self.session()
        j = self.job("1")
        hh = self.notify(s, j)
        sent = [line.decode() for line in s.writer.lines]
        self.assertIn('"mining.set_target"', sent[-2])
        self.assertIn(f'["1","{hh.hex()}","{"00" * 32}"', sent[-1])
        # Two connections on the same address work on different headers
        other = Session(self.pool, None, FakeWriter(), bytes.fromhex("0002"))
        asyncio.run(other.authorize(ADDR + ".rig2", "d=1"))
        self.assertNotEqual(self.notify(other, j), hh)

    def test_unknown_job_and_duplicate(self):
        s = self.session()
        with self.assertRaises(StratumError) as e:
            self.submit(s, "ff", bytes(32), 1)
        self.assertEqual(e.exception.code, 21)
        j = self.job("1")
        hh = self.notify(s, j)
        self.assertTrue(self.submit(s, "1", hh, 7))
        with self.assertRaises(StratumError) as e:
            self.submit(s, "1", hh, 7)
        self.assertEqual(e.exception.code, 22)
        self.assertEqual(s.worker.accepted, 1)

    def test_low_difficulty_and_grace(self):
        s = self.session("1e6")
        j = self.job("1")
        hh = self.notify(s, j)
        with self.assertRaises(StratumError) as e:
            self.submit(s, "1", hh, 1)
        self.assertEqual(e.exception.code, 23)
        self.assertEqual(s.worker.rejected, 1)
        # After a rise from a low difficulty, shares meeting the old one still count for a while
        s2 = self.session()
        hh2 = self.notify(s2, j)
        s2.vardiff.difficulty = 1e6
        asyncio.run(s2.send_job(j))
        self.assertTrue(self.submit(s2, "1", hh2, 2))
        s2.work["1"].changed_at = time.time() - 60
        with self.assertRaises(StratumError):
            self.submit(s2, "1", hh2, 3)

    def test_block_submitted_with_own_payout_and_devfund(self):
        s = self.session()
        j = self.job("1", target=(1 << 256) - 1, txs=["01000000000000000000"])
        hh = self.notify(s, j)
        self.assertTrue(self.submit(s, "1", hh, 0xD188800003BA9AAE))
        block = bytes.fromhex(self.rpc.submitted[0])
        header120 = block[:120]
        self.assertEqual(c.header_hash(header120[:80]), hh)
        self.assertEqual(int.from_bytes(header120[80:88], "little"), 0xD188800003BA9AAE)
        self.assertEqual(header120[88:], self.MIX[::-1])
        self.assertEqual(block[120], 2)  # coinbase and one transaction
        miner = (1_800_000_000_000).to_bytes(8, "little") + b"\x19" + c.address_script(ADDR, "main")
        fund = (200_000_000_000).to_bytes(8, "little") + b"\x17" + c.address_script(DEVFUND, "main")
        self.assertIn(miner + fund, block)
        self.assertTrue(block.endswith(bytes.fromhex("01000000000000000000")))
        self.assertEqual(self.stats.blocks[0]["status"], "pending")
        self.assertEqual(self.stats.blocks[0]["value"], 1_800_000_000_000)
        self.assertEqual(self.stats.blocks[0]["hash"], c.final_hash(hh, 0xD188800003BA9AAE, self.MIX).hex())

    def test_late_share_on_previous_job(self):
        """A share for job 1's header sent with job 2's id is credited to job 1."""
        s = self.session()
        old = self.job("1")
        hh_old = self.notify(s, old)
        new = self.job("2")
        self.notify(s, new)
        self.assertTrue(self.submit(s, "2", hh_old, 5))
        self.assertEqual((s.worker.accepted, s.worker.rejected), (1, 0))
        with self.assertRaises(StratumError):
            self.submit(s, "2", bytes(32), 6)


class BlockPages(unittest.TestCase):
    def stats(self):
        return Stats(os.path.join(tempfile.mkdtemp(), "pool.json"))

    def test_pages_newest_first(self):
        stats = self.stats()
        w = stats.worker("addr.rig", "addr")
        for h in range(1, 138):
            stats.block(w, h, "%064x" % h, 100, "pending", None)
        p1 = stats.blocks_page(1, 50)
        self.assertEqual((p1["page"], p1["pages"], p1["total"], len(p1["blocks"])), (1, 3, 137, 50))
        self.assertEqual(p1["blocks"][0]["height"], 137)
        p3 = stats.blocks_page(3, 50)
        self.assertEqual([b["height"] for b in p3["blocks"]], list(range(37, 0, -1)))
        # Out of range pages are clamped
        self.assertEqual(stats.blocks_page(99, 50)["page"], 3)
        self.assertEqual(stats.blocks_page(0, 50)["page"], 1)
        empty = self.stats().blocks_page(1, 50)
        self.assertEqual((empty["page"], empty["pages"], empty["blocks"]), (1, 1, []))

    def test_best_share_keeps_its_jobs_network_difficulty(self):
        stats = self.stats()
        w = stats.worker("addr.rig", "addr")
        stats.share(w, 0.004, 0.299, True, 100, 0.31)
        stats.share(w, 0.004, 0.1, True, 109, 0.2867)
        self.assertEqual((stats.best_since_block["difficulty"], stats.best_since_block["networkDifficulty"]), (0.299, 0.31))

    def test_filter_on_and_off_the_chain(self):
        stats = self.stats()
        w = stats.worker("addr.rig", "addr")
        statuses = ["pending", "stale", "mature", "orphaned", "stale", "rejected", "mature"] * 20
        for h, status in enumerate(statuses):
            stats.block(w, h, "%064x" % h, 100, status, None)
        chain = stats.blocks_page(1, 50, "chain")
        self.assertEqual(chain["counts"], {"all": 140, "chain": 60, "off": 80})
        self.assertEqual((chain["total"], chain["pages"]), (60, 2))
        self.assertTrue(all(b["status"] in ("pending", "mature") for b in chain["blocks"]))
        off = stats.blocks_page(2, 50, "off")
        self.assertEqual((off["total"], len(off["blocks"])), (80, 30))
        self.assertTrue(all(b["status"] in ("stale", "orphaned", "rejected") for b in off["blocks"]))
        self.assertEqual(stats.blocks_page(1, 50, "bogus")["show"], "all")

    def test_earned(self):
        stats = self.stats()
        w = stats.worker("addr.rig", "addr")
        for h, status in enumerate(["pending", "mature", "stale", "rejected", "mature"]):
            stats.block(w, h, "%064x" % h, 100, status, None)
        self.assertEqual(stats.summary(0)["earned"], {"pending": 100, "mature": 200})

    def test_blocks_by_worker(self):
        stats = self.stats()
        a, b = stats.worker("addr.a", "addr"), stats.worker("addr.b", "addr")
        a.connections = b.connections = 1
        for h, (w, status) in enumerate([(a, "mature"), (a, "pending"), (b, "mature"), (b, "stale"), (a, "orphaned")]):
            stats.block(w, h, "%064x" % h, 100, status, None)
        stats.blocks[-1]["time"] -= 2 * 86400  # the first block found, two days ago
        now = stats.blocks[0]["time"]
        rows = stats.blocks_by_worker(now)
        self.assertEqual([r["worker"] for r in rows], ["addr.a", "addr.b"])
        self.assertEqual(rows[0]["counts"], {"1h": 1, "6h": 1, "12h": 1, "24h": 1, "7d": 2, "all": 2})
        self.assertEqual((rows[0]["earned"], rows[1]["counts"]["all"]), (200, 1))
        self.assertEqual({w["name"]: w["blocks"] for w in stats.summary(now)["workers"]}, {"addr.a": 2, "addr.b": 1})



class HistoryTests(unittest.TestCase):
    def test_series_and_reload(self):
        from evrpool.history import History
        path = os.path.join(tempfile.mkdtemp(), "h.json")
        h = History(path)
        for i in range(7):  # seven workers: five named, two folded into Other
            h.record(f"addr.w{i}", 100.0 * (i + 1), 500.0, True, 9e6)
        h.record("addr.w0", 100.0, 3.0, False, 9e6)
        h.save()
        s = History(path).series("24h")
        self.assertEqual(s["bucket"], 900)
        self.assertEqual(len(s["buckets"]), 96)
        self.assertEqual(s["workers"], ["addr.w6", "addr.w5", "addr.w4", "addr.w3", "addr.w2"])
        last = s["buckets"][-1]
        self.assertEqual((last["accepted"], last["rejected"]), (7, 1))
        self.assertEqual(last["best"], 500.0)
        self.assertEqual(last["net"], 9e6)
        self.assertGreater(last["other"], 0)

    def test_averages_count_only_running_time(self):
        import time
        from evrpool.history import History, STEP
        h = History(os.path.join(tempfile.mkdtemp(), "h.json"))
        now = time.time()
        h.runs = [[now - 2 * 3600, now]]  # up for the last 2 hours only
        h.record("addr.rig", 1000.0, 1000.0, True, None)
        old = int(now - 1.5 * 3600) // STEP * STEP
        h.steps[old] = {"net": None, "w": {"addr.rig": [5000.0, 1, 0, 1.0]}}
        a = h.averages()
        start = int(now - 3600) // STEP * STEP
        self.assertAlmostEqual(a[3600], 1000.0 * 2**32 / (now - start), delta=a[3600] * 0.01)
        # 6 h and 24 h divide by the 2 hours the pool ran, not the whole span
        self.assertAlmostEqual(a[6 * 3600], 6000.0 * 2**32 / 7200, delta=a[6 * 3600] * 0.01)
        self.assertEqual(a[6 * 3600], a[86400])
        self.assertIsNone(History(os.path.join(tempfile.mkdtemp(), "e.json")).averages()[3600])


if __name__ == "__main__":
    unittest.main()
