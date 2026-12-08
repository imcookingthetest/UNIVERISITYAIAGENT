"""Contatori di quota per provider (giorno UTC) e limite di frequenza. Si ferma prima del limite, mai oltre."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Callable


class QuotaExceeded(Exception):
    def __init__(self, provider: str, unit: str, wait_s: float):
        super().__init__(f"{provider}: quota '{unit}' esaurita")
        self.provider, self.unit, self.wait_s = provider, unit, wait_s


def utc_day(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")


def seconds_to_utc_midnight(now: float) -> float:
    return 86400 - (now % 86400)


class Quota:
    def __init__(self, db, limits: dict[str, dict[str, float]], clock: Callable[[], float] = time.time, safety: float = 0.9):
        """limits: {provider: {unit: limite_giornaliero}}. safety: frazione del limite che si consente di usare."""
        self.db, self.limits, self.clock, self.safety = db, limits, clock, safety

    def used(self, provider: str, unit: str) -> float:
        r = self.db.one("SELECT used FROM quota_usage WHERE day=? AND provider=? AND unit=?",
                        (utc_day(self.clock()), provider, unit))
        return r["used"] if r else 0.0

    def check(self, provider: str, cost: dict[str, float], ceiling: float | None = None) -> None:
        """ceiling: frazione più bassa per gli stadi meno importanti (es. revisione), così la quota resta alla scrittura."""
        frac = min(self.safety, ceiling) if ceiling is not None else self.safety
        for unit, amount in cost.items():
            limit = self.limits.get(provider, {}).get(unit)
            if limit is not None and self.used(provider, unit) + amount > limit * frac:
                raise QuotaExceeded(provider, unit, seconds_to_utc_midnight(self.clock()))

    def spend(self, provider: str, cost: dict[str, float]) -> None:
        day = utc_day(self.clock())
        with self.db.tx() as conn:
            for unit, amount in cost.items():
                conn.execute("INSERT INTO quota_usage(day,provider,unit,used) VALUES(?,?,?,?)"
                             " ON CONFLICT(day,provider,unit) DO UPDATE SET used=used+excluded.used",
                             (day, provider, unit, amount))

    def snapshot(self) -> list[dict]:
        out = []
        for provider, units in self.limits.items():
            for unit, limit in units.items():
                u = self.used(provider, unit)
                out.append({"provider": provider, "unit": unit, "used": round(u, 2), "limit": limit,
                            "percent": round(100 * u / limit, 1) if limit else 0})
        return out
