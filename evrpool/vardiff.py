"""Per-connection share difficulty aimed at one share every `target` seconds."""
import time
from collections import deque


class VarDiff:
    def __init__(self, start: float, minimum: float = 1.0, maximum: float = 1e9, target: float = 20.0,
                 retarget_shares: int = 20, retarget_time: float = 180.0, up_step: float = 2.0,
                 down_step: float = 0.8, ema_alpha: float = 0.3, idle_after: float = 120.0,
                 idle_drop: float = 0.5):
        self.min, self.max, self.target = minimum, maximum, target
        self.retarget_shares, self.retarget_time = retarget_shares, retarget_time
        self.up_step, self.down_step, self.ema_alpha = up_step, down_step, ema_alpha
        self.idle_after, self.idle_drop = idle_after, idle_drop
        self.difficulty = min(max(start, minimum), maximum)
        self.shares: deque = deque(maxlen=120)
        self.ema: float | None = None
        self.last_retarget = time.time()

    def record(self, now: float | None = None) -> float | None:
        """A share at the current difficulty arrived. Returns the new difficulty, or None."""
        now = now or time.time()
        if self.shares:
            delta = now - self.shares[-1]
            self.ema = delta if self.ema is None else self.ema_alpha * delta + (1 - self.ema_alpha) * self.ema
        self.shares.append(now)
        n = len(self.shares)
        if n < 2 or (n < self.retarget_shares and now - self.last_retarget < self.retarget_time):
            return None
        span = self.shares[-1] - self.shares[0]
        if span <= 0:
            return None
        avg = span / (n - 1)
        interval = 0.5 * avg + 0.5 * self.ema if self.ema is not None else avg
        ratio = min(self.up_step, max(self.down_step, self.target / interval))
        return self._set(self.difficulty * ratio, now)

    def idle_check(self, now: float | None = None) -> float | None:
        """No share for a long time: the difficulty is too high for this miner. Lower it."""
        now = now or time.time()
        last = self.shares[-1] if self.shares else self.last_retarget
        if now - last > max(self.idle_after, 6 * self.target) and self.difficulty > self.min:
            return self._set(self.difficulty * self.idle_drop, now)
        return None

    def cap(self, network_diff: float) -> float | None:
        """A share above the network difficulty would be a block anyway; stay below it."""
        if network_diff and self.difficulty > network_diff * 0.9:
            return self._set(network_diff * 0.9, time.time(), force=True)
        return None

    def _set(self, value: float, now: float, force: bool = False) -> float | None:
        value = min(max(value, self.min), self.max)
        if not force and abs(value - self.difficulty) / self.difficulty < 0.05:
            return None
        if value == self.difficulty:
            return None
        self.difficulty = value
        self.last_retarget = now
        self.shares.clear()
        self.ema = None
        return value
