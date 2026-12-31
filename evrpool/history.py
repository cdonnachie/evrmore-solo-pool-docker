"""Five-minute totals per worker for the Charts tab, kept for 7 days in a JSON file."""
import json
import logging
import os
import time

log = logging.getLogger("history")

STEP = 300
KEEP = 7 * 86400
RANGES = {"24h": (86400, 900), "7d": (KEEP, 7200)}  # span, bucket shown
MAX_SERIES = 5  # workers drawn by name; the rest are added up as "Other"


class History:
    def __init__(self, path: str):
        self.path = path
        # {step start: {"net": network difficulty, "w": {worker: [work, accepted, rejected, best]}}}
        self.steps: dict[int, dict] = {}
        # [start, end] of each run of the pool, so hashrate is shares over the time it ran
        self.runs: list[list[float]] = []
        try:
            with open(path) as f:
                data = json.load(f)
            self.steps = {int(k): v for k, v in data.get("steps", {}).items()}
            self.runs = data.get("runs", [])
        except FileNotFoundError:
            pass
        except (ValueError, OSError, AttributeError) as e:
            log.warning("Could not read %s (%s); starting with no history", path, e)
        now = time.time()
        self.runs.append([now, now])

    def _covered(self, start: float, end: float) -> float:
        """Seconds between start and end that the pool was running."""
        self.runs[-1][1] = time.time()
        return sum(max(0.0, min(end, b) - max(start, a)) for a, b in self.runs)

    def record(self, worker: str, assigned: float, actual: float, accepted: bool, net_diff: float | None):
        t = int(time.time()) // STEP * STEP
        step = self.steps.setdefault(t, {"net": net_diff, "w": {}})
        if net_diff:
            step["net"] = net_diff
        w = step["w"].setdefault(worker, [0.0, 0, 0, 0.0])
        if accepted:
            w[0] += assigned
            w[1] += 1
            w[3] = max(w[3], actual)
        else:
            w[2] += 1

    def save(self):
        now = time.time()
        cutoff = now - KEEP - STEP
        self.steps = {t: s for t, s in self.steps.items() if t >= cutoff}
        # A crash loses at most the time since the last save from the current run
        self.runs[-1][1] = now
        self.runs = [r for r in self.runs[:-1] if r[1] >= cutoff] + self.runs[-1:]
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump({"runs": self.runs, "steps": self.steps}, f, separators=(",", ":"))
            os.replace(tmp, self.path)
        except OSError as e:
            log.warning("Could not save %s: %s", self.path, e)

    def averages(self, spans=(3600, 6 * 3600, 86400)) -> dict:
        """Pool hashrate over each span, counting only the time the pool was running; None when
        there are no shares in it. The span starts on a 5-minute step, so it is up to 5 minutes longer."""
        now = time.time()
        out = {}
        for span in spans:
            start = int(now - span) // STEP * STEP
            work = sum(w[0] for t, s in self.steps.items() if t >= start for w in s["w"].values())
            seconds = self._covered(start, now)
            out[span] = work * 2**32 / seconds if work and seconds >= 60 else None
        return out

    def series(self, range_name: str) -> dict:
        span, bucket = RANGES.get(range_name, RANGES["24h"])
        end = (int(time.time()) // bucket + 1) * bucket  # the current bucket, still filling
        start = end - span
        n = span // bucket
        totals: dict[str, float] = {}
        for t, s in self.steps.items():
            if start <= t < end:
                for name, w in s["w"].items():
                    totals[name] = totals.get(name, 0.0) + w[0]
        named = [k for k, _ in sorted(totals.items(), key=lambda kv: -kv[1])[:MAX_SERIES]]
        buckets = [{"t": start + i * bucket, "work": {k: 0.0 for k in named}, "other": 0.0,
                    "accepted": 0, "rejected": 0, "best": None, "net": None} for i in range(n)]
        for t, s in self.steps.items():
            if not start <= t < end:
                continue
            b = buckets[(t - start) // bucket]
            if s.get("net"):
                b["net"] = s["net"]
            for name, w in s["w"].items():
                if name in b["work"]:
                    b["work"][name] += w[0]
                else:
                    b["other"] += w[0]
                b["accepted"] += w[1]
                b["rejected"] += w[2]
                if w[1] and (b["best"] is None or w[3] > b["best"]):
                    b["best"] = w[3]
        out = []
        for b in buckets:
            # Hashrate over the part of the bucket the pool was running: the current bucket is
            # still under way, and restarts leave gaps
            seconds = max(1.0, self._covered(b["t"], b["t"] + bucket))
            out.append({
                "t": b["t"],
                "hashrate": {k: v * 2**32 / seconds for k, v in b["work"].items()},
                "other": b["other"] * 2**32 / seconds,
                "accepted": b["accepted"], "rejected": b["rejected"], "best": b["best"], "net": b["net"],
            })
        return {"range": range_name, "bucket": bucket, "workers": named, "buckets": out}
