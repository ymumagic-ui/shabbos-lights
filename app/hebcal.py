"""Works out which days are Shabbos or Yom Tov, grouped into 'blocks'.

A block is a run of back-to-back Shabbos/Yom Tov days, e.g. a plain Shabbos
(Fri night - Sat), a two-day Yom Tov, or Yom Tov running into Shabbos.
Each civil date around a block has a role:
  erev   - the day before the block starts (Friday / Erev Yom Tov)
  middle - a Shabbos/Yom Tov day that is not the last one
  last   - the final day (Shabbos day / last day of Yom Tov)
"""
import datetime as dt
from dataclasses import dataclass, field
from functools import lru_cache

from pyluach import dates

NAMES = {"Succos": "Sukkos", "Shmini Atzeres": "Shemini Atzeres"}


@lru_cache(maxsize=4096)
def yomtov_name(day: dt.date, israel: bool):
    heb = dates.GregorianDate(day.year, day.month, day.day).to_heb()
    name = heb.festival(israel=israel, include_working_days=False)
    return NAMES.get(name, name) if name else None


def holy_name(day: dt.date, israel: bool):
    name = yomtov_name(day, israel)
    if name:
        return name
    if day.weekday() == 5:
        return "Shabbos"
    return None


@dataclass
class Block:
    erev: dt.date
    days: list = field(default_factory=list)
    names: list = field(default_factory=list)

    @property
    def key(self):
        return self.erev.isoformat()

    @property
    def last(self):
        return self.days[-1]

    @property
    def title(self):
        unique = []
        for n in self.names:
            if n not in unique:
                unique.append(n)
        return " + ".join(unique)

    def role(self, day):
        if day == self.erev:
            return "erev"
        if day == self.last:
            return "last"
        if day in self.days:
            return "middle"
        return None


def blocks_between(start: dt.date, end: dt.date, israel: bool):
    """All blocks whose dates (erev through last day) overlap start..end."""
    blocks = []
    day = start - dt.timedelta(days=5)
    stop = end + dt.timedelta(days=5)
    current = None
    while day <= stop:
        name = holy_name(day, israel)
        if name:
            if current is None:
                current = Block(erev=day - dt.timedelta(days=1))
            current.days.append(day)
            current.names.append(name)
        elif current is not None:
            blocks.append(current)
            current = None
        day += dt.timedelta(days=1)
    if current is not None:
        blocks.append(current)
    return [b for b in blocks if b.last >= start and b.erev <= end]
