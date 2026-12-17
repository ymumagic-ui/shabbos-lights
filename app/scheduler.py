"""Decides what should happen when, and makes it happen.

Weekday rule:  {"id","name","devices":[mac],"action":"on"|"off","brightness":int|None,
                "time":"HH:MM" or "sunset-20", "days":[0..6] (0=Mon), "enabled":bool}
Shabbos rules (run on every Shabbos and Yom Tov):
  event: {"type":"event", ...same as above but "roles":["erev","middle","last"] instead of days}
  loop:  {"type":"loop","id","name","devices","interval_min":10,"action":"off"|"on",
          "brightness": int|None, "start": time on the Erev day, "end": time on the last day,
          "enabled"}
         Keeps the devices off (or on): checks every interval and switches back any
         that someone changed.
A rule's "devices" may also hold "group:<id>", meaning every light in that group.
Weekday rules pause from settings.mode_start on Erev until settings.mode_end on
the last day. Shabbos rules ignore that window; they run exactly at their own times.
"""
import asyncio
import datetime as dt
import logging
import re
from collections import deque
from zoneinfo import ZoneInfo

from astral import LocationInfo
from astral.sun import sun

from .hebcal import blocks_between

log = logging.getLogger("scheduler")

TIME_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*$")
SUN_RE = re.compile(r"^\s*(sunset|sunrise)\s*(?:([+-])\s*(\d+))?\s*$", re.I)
TICK_SECONDS = 5


def check_time_spec(spec):
    m = TIME_RE.match(spec or "")
    if m:
        if int(m.group(1)) < 24 and int(m.group(2)) < 60:
            return
    elif SUN_RE.match(spec or ""):
        return
    raise ValueError(f"'{spec}' is not a time. Use e.g. 19:30, sunset, or sunset-18")


class Scheduler:
    def __init__(self, store, devices, notifier):
        self.store = store
        self.devices = devices
        self.notify = notifier
        self.events = deque(maxlen=500)
        self.loop_next = {}  # (rule id, block key) -> next run datetime
        self.failures = {}  # mac -> consecutive failures (to avoid spamming alerts)

    # ---------- time helpers ----------
    @property
    def tz(self):
        return ZoneInfo(self.store.settings["timezone"])

    def now(self):
        return dt.datetime.now(self.tz)

    def resolve(self, day, spec):
        """Turn a time spec on a given date into an exact moment."""
        check_time_spec(spec)
        m = TIME_RE.match(spec)
        if m:
            return dt.datetime.combine(
                day, dt.time(int(m.group(1)), int(m.group(2))), tzinfo=self.tz
            )
        m = SUN_RE.match(spec)
        s = self.store.settings
        loc = LocationInfo("home", "", s["timezone"], s["latitude"], s["longitude"])
        times = sun(loc.observer, date=day, tzinfo=self.tz)
        base = times[m.group(1).lower()]
        minutes = int(m.group(3) or 0) * (-1 if m.group(2) == "-" else 1)
        return (base + dt.timedelta(minutes=minutes)).replace(second=0, microsecond=0)

    # ---------- calendar ----------
    def blocks(self, start, end, include_skipped=False):
        s = self.store.settings
        result = blocks_between(start, end, s["israel"])
        if include_skipped:
            return result
        skips = self.store.data["overrides"]
        return [b for b in result if not skips.get(b.key, {}).get("skip")]

    def mode_window(self, block):
        s = self.store.settings
        return self.resolve(block.erev, s["mode_start"]), self.resolve(
            block.last, s["mode_end"]
        )

    def in_mode(self, moment, blocks):
        for b in blocks:
            start, end = self.mode_window(b)
            if start <= moment < end:
                return b
        return None

    # ---------- what should happen ----------
    def occurrences(self, start, end):
        """All on/off events with start < time <= end, sorted by time."""
        out = []
        first, last = start.date() - dt.timedelta(days=1), end.date()
        blocks = self.blocks(first, last)
        day = first
        while day <= last:
            for rule in self.store.data["weekday_rules"]:
                if not rule.get("enabled", True) or day.weekday() not in rule["days"]:
                    continue
                when = self.resolve(day, rule["time"])
                if start < when <= end and not self.in_mode(when, blocks):
                    out.append((when, rule, "Weekday"))
            for b in blocks:
                role = b.role(day)
                if not role:
                    continue
                for rule in self.store.data["shabbos_rules"]:
                    if rule.get("type") != "event" or not rule.get("enabled", True):
                        continue
                    if role in rule["roles"]:
                        when = self.resolve(day, rule["time"])
                        if start < when <= end:
                            out.append((when, rule, b.title))
            day += dt.timedelta(days=1)
        out.sort(key=lambda x: x[0])
        return out

    def loop_windows(self, block):
        out = []
        for rule in self.store.data["shabbos_rules"]:
            if rule.get("type") == "loop" and rule.get("enabled", True):
                out.append(
                    (
                        rule,
                        self.resolve(block.erev, rule["start"]),
                        self.resolve(block.last, rule["end"]),
                    )
                )
        return out

    # ---------- doing it ----------
    def record(self, text, level="info"):
        self.events.appendleft(
            {"time": self.now().isoformat(timespec="seconds"), "text": text, "level": level}
        )
        getattr(log, level if level != "error" else "error")(text)

    def name(self, mac):
        return self.store.data["devices"].get(mac, {}).get("name", mac)

    def expand(self, items):
        """Turn a list of lights and "group:<id>" entries into a list of lights."""
        groups = {g["id"]: g for g in self.store.data.get("groups", [])}
        out = []
        for item in items:
            if item.startswith("group:"):
                members = groups.get(item[6:], {}).get("devices", [])
            else:
                members = [item]
            out.extend(m for m in members if m not in out)
        return out

    def label(self, items):
        groups = {g["id"]: g["name"] for g in self.store.data.get("groups", [])}
        return [groups.get(i[6:], "?") if i.startswith("group:") else self.name(i) for i in items]

    def enabled_macs(self, macs):
        devs = self.store.data["devices"]
        return [m for m in self.expand(macs) if devs.get(m, {}).get("enabled", True) and m in devs]

    async def apply(self, rule, label, retries=6):
        action = rule["action"]
        bright = rule.get("brightness") if action == "on" else None
        for mac in self.enabled_macs(rule["devices"]):
            asyncio.create_task(self._apply_one(mac, action, bright, rule, label, retries))

    async def _apply_one(self, mac, action, bright, rule, label, retries):
        text = f"{self.name(mac)} {action}" + (f" {bright}%" if bright else "")
        for attempt in range(retries):
            try:
                await self.devices.set(mac, action == "on", bright)
                self.record(f"{label}: {text} ({rule.get('name') or 'rule'})")
                self._ok(mac)
                return
            except Exception as e:  # noqa: BLE001
                if attempt == retries - 1:
                    self.record(f"FAILED {label}: {text}: {e}", "error")
                    self._failed(mac)
                    return
                await asyncio.sleep(30)

    def _ok(self, mac):
        self.failures.pop(mac, None)

    def _failed(self, mac):
        self.failures[mac] = self.failures.get(mac, 0) + 1
        if self.failures[mac] == 1:
            self.notify(
                "Light not responding",
                f"{self.name(mac)} isn't responding. Its schedule may not run.",
            )

    async def run_loops(self, now):
        today = now.date()
        for b in self.blocks(today - dt.timedelta(days=4), today):
            for rule, start, end in self.loop_windows(b):
                if not (start <= now < end):
                    continue
                key = (rule["id"], b.key)
                interval = dt.timedelta(minutes=float(rule.get("interval_min") or 10))
                if now < self.loop_next.get(key, start):
                    continue
                self.loop_next[key] = now + interval
                for mac in self.enabled_macs(rule["devices"]):
                    asyncio.create_task(self._enforce(mac, rule))

    async def _enforce(self, mac, rule):
        keep_on = rule.get("action") == "on"
        word = "on" if keep_on else "off"
        try:
            if keep_on:
                changed = await self.devices.force_on(mac, rule.get("brightness"))
            else:
                changed = await self.devices.force_off(mac)
            if changed:
                self.record(f"Turned {word} {self.name(mac)} ({rule.get('name') or 'keep-' + word + ' loop'})")
            self._ok(mac)
        except Exception as e:  # noqa: BLE001
            log.warning("Keep-%s check failed for %s: %s", word, mac, e)
            if self.failures.get(mac, 0) < 1:
                self.record(f"{self.name(mac)} not responding to keep-{word} check: {e}", "warning")
            self._failed(mac)

    async def restore(self, now):
        """After a restart during Shabbos/Yom Tov, put each light back where it should be."""
        blocks = self.blocks(now.date() - dt.timedelta(days=4), now.date())
        block = self.in_mode(now, blocks)
        if not block:
            return
        start, _ = self.mode_window(block)
        latest = {}
        for when, rule, label in self.occurrences(start - dt.timedelta(hours=12), now):
            if rule.get("type") == "event":
                for mac in self.expand(rule["devices"]):
                    latest[mac] = (rule, label)
        if latest:
            self.record(f"Started during {block.title}: restoring {len(latest)} lights")
        for mac, (rule, label) in latest.items():
            one = dict(rule, devices=[mac])
            await self.apply(one, f"Restore ({label})")

    async def precheck(self, now, last):
        s = self.store.settings
        for b in self.blocks(now.date(), now.date() + dt.timedelta(days=1)):
            when = self.resolve(b.erev, s["precheck_time"])
            if last < when <= now:
                await self.send_check(b)

    async def send_check(self, block):
        bad = []
        macs = self.enabled_macs(list(self.store.data["devices"]))
        for mac in macs:
            try:
                await self.devices.status(mac)
            except Exception:  # noqa: BLE001
                bad.append(self.name(mac))
        n_events = len(
            [r for r in self.store.data["shabbos_rules"] if r.get("enabled", True)]
        )
        if bad:
            title = f"⚠️ {block.title}: {len(bad)} light(s) not responding"
            body = "Not responding: " + ", ".join(bad) + ". Check them before candle lighting."
        else:
            title = f"✅ {block.title} plan ready"
            body = f"All {len(macs)} lights responding. {n_events} Shabbos rules active."
        self.record(f"Pre-Shabbos check: {title}. {body}")
        self.notify(title, body)

    async def run(self):
        now = self.now()
        try:
            await self.restore(now)
        except Exception as e:  # noqa: BLE001
            self.record(f"Restore failed: {e}", "error")
        last = now
        while True:
            await asyncio.sleep(TICK_SECONDS)
            now = self.now()
            try:
                # If the clock jumps (e.g. the computer was asleep), don't replay
                # more than 10 minutes of missed events.
                start = max(last, now - dt.timedelta(minutes=10))
                for when, rule, label in self.occurrences(start, now):
                    await self.apply(rule, label)
                await self.run_loops(now)
                await self.precheck(now, start)
            except Exception as e:  # noqa: BLE001
                self.record(f"Scheduler error: {e}", "error")
            last = now
