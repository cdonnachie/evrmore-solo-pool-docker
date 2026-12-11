"""Settings changed on the pool's page, kept in a JSON file and applied without a restart."""
import json
import logging
import os
import re

log = logging.getLogger("settings")

NAME_RE = re.compile(r"^[A-Za-z0-9 ._-]{0,32}$")
DEFAULTS = {"name": "", "startDifficulty": 0.5}
# Difficulty 0.5 is about 20 seconds a share for a 100 MH/s GPU; vardiff moves it from there
START_MIN, START_MAX = 0.0001, 1e6


class Settings:
    def __init__(self, path: str, default_start: float):
        self.path = path
        self.values = dict(DEFAULTS, startDifficulty=default_start)
        try:
            with open(path) as f:
                saved = json.load(f)
            if self.validate(saved) is None:
                self.values.update({k: saved[k] for k in DEFAULTS})
        except FileNotFoundError:
            pass
        except (ValueError, OSError) as e:
            log.warning("Could not read %s (%s); using the defaults", path, e)

    @staticmethod
    def validate(v) -> str | None:
        if not isinstance(v, dict):
            return "Expected the settings as JSON."
        name = v.get("name")
        if not isinstance(name, str) or not NAME_RE.match(name):
            return "The name may have up to 32 letters, digits, spaces, dots, dashes and underscores."
        d = v.get("startDifficulty")
        if not isinstance(d, (int, float)) or isinstance(d, bool) or not START_MIN <= d <= START_MAX:
            return f"The starting difficulty must be a number from {START_MIN:g} to {START_MAX:g}."
        return None

    def save(self, v: dict) -> str | None:
        error = self.validate(v)
        if error:
            return error
        values = {"name": v["name"].strip(), "startDifficulty": float(v["startDifficulty"])}
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(values, f)
        os.replace(tmp, self.path)
        self.values = values
        return None

    def coinbase_tag(self) -> bytes:
        name = self.values["name"]
        return f"/evrmore-solo/{name}/".encode() if name else b"/evrmore-solo/"

    def start_difficulty(self) -> float:
        return self.values["startDifficulty"]
