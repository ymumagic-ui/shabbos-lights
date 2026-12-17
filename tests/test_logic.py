import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

from app.hebcal import blocks_between
from app.scheduler import Scheduler
from app.store import Store

TZ = ZoneInfo("America/New_York")


def test_blocks_pesach_2027_three_days():
    blocks = blocks_between(dt.date(2027, 4, 18), dt.date(2027, 4, 26), israel=False)
    b = [b for b in blocks if b.erev == dt.date(2027, 4, 21)][0]
    assert b.days == [dt.date(2027, 4, 22), dt.date(2027, 4, 23), dt.date(2027, 4, 24)]
    assert b.title == "Pesach + Shabbos"
    assert b.role(dt.date(2027, 4, 21)) == "erev"
    assert b.role(dt.date(2027, 4, 23)) == "middle"
    assert b.role(dt.date(2027, 4, 24)) == "last"


def test_rosh_hashana_2027_shabbos_sunday():
    blocks = blocks_between(dt.date(2027, 9, 28), dt.date(2027, 10, 5), israel=False)
    rh = [b for b in blocks if "Rosh Hashana" in b.title][0]
    assert rh.erev == dt.date(2027, 10, 1)
    assert rh.last == dt.date(2027, 10, 3)


def test_plain_shabbos():
    blocks = blocks_between(dt.date(2026, 12, 14), dt.date(2026, 12, 20), israel=False)
    assert [(b.erev, b.days) for b in blocks] == [(dt.date(2026, 12, 18), [dt.date(2026, 12, 19)])]


def make(tmp_path):
    store = Store(str(tmp_path / "d.json"))
    store.data["devices"] = {
        "A": {"name": "Kids", "enabled": True},
        "B": {"name": "Dining", "enabled": True},
    }
    return store


def test_weekday_paused_during_shabbos(tmp_path):
    store = make(tmp_path)
    store.settings["mode_start"] = "15:00"
    store.settings["mode_end"] = "21:00"
    store.data["weekday_rules"] = [
        {"id": "w", "devices": ["B"], "action": "on", "time": "18:00", "days": list(range(7))}
    ]
    store.data["shabbos_rules"] = [
        {"id": "s", "type": "event", "devices": ["B"], "action": "off", "time": "23:30", "roles": ["erev", "middle"]}
    ]
    s = Scheduler(store, None, lambda *a: None)
    start = dt.datetime(2026, 12, 17, 0, 0, tzinfo=TZ)   # Thursday
    end = dt.datetime(2026, 12, 21, 0, 0, tzinfo=TZ)
    occ = [(w.strftime("%a %H:%M"), r["id"]) for w, r, _ in s.occurrences(start, end)]
    assert occ == [
        ("Thu 18:00", "w"),
        # Fri 18:00 and Sat 18:00 skipped: Shabbos mode
        ("Fri 23:30", "s"),
        ("Sun 18:00", "w"),
    ]
    # Skipping this Shabbos brings the weekday rules back
    store.data["overrides"]["2026-12-18"] = {"skip": True}
    occ = [(w.strftime("%a %H:%M"), r["id"]) for w, r, _ in s.occurrences(start, end)]
    assert occ == [("Thu 18:00", "w"), ("Fri 18:00", "w"), ("Sat 18:00", "w"), ("Sun 18:00", "w")]


def test_sunset_spec(tmp_path):
    s = Scheduler(make(tmp_path), None, lambda *a: None)
    t = s.resolve(dt.date(2026, 12, 18), "sunset-18")
    assert t.tzinfo is not None
    assert dt.time(16, 0) < t.time() < dt.time(16, 20)  # Dec candle lighting in NYC ~4:13


class FakeDevs:
    def __init__(self):
        self.on = {"A": True, "B": True}
        self.calls = []

    async def force_off(self, mac):
        was = self.on[mac]
        self.on[mac] = False
        self.calls.append(mac)
        return was


def test_keep_off_loop(tmp_path):
    store = make(tmp_path)
    store.data["shabbos_rules"] = [
        {"id": "L", "type": "loop", "devices": ["A"], "interval_min": 10, "start": "16:00", "end": "20:00"}
    ]
    devs = FakeDevs()
    s = Scheduler(store, devs, lambda *a: None)

    async def go():
        t = dt.datetime(2026, 12, 18, 15, 55, tzinfo=TZ)
        while t < dt.datetime(2026, 12, 19, 20, 30, tzinfo=TZ):
            await s.run_loops(t)
            await asyncio.sleep(0)
            t += dt.timedelta(seconds=5)

    asyncio.run(go())
    # 16:00 Fri through 19:50 Sat, every 10 min = 28 hours * 6 = 168 checks
    assert len(devs.calls) == 168
    assert set(devs.calls) == {"A"}


def test_apply_and_restore_with_fake_devices(tmp_path, monkeypatch):
    monkeypatch.setenv("KASA_FAKE", "1")
    from app.devices import DeviceManager

    store = Store(str(tmp_path / "d.json"))
    devs = DeviceManager(store)
    s = Scheduler(store, devs, lambda *a: None)

    async def go():
        await devs.discover()
        dining = "AA:00:00:00:00:01"
        store.settings["mode_start"] = "15:00"
        store.settings["mode_end"] = "21:00"
        store.data["shabbos_rules"] = [
            {"id": "a", "type": "event", "devices": [dining], "action": "on", "brightness": 40, "time": "16:00", "roles": ["erev"]},
            {"id": "b", "type": "event", "devices": [dining], "action": "off", "time": "23:30", "roles": ["erev"]},
        ]
        # Computer restarts Friday 8pm: dining room should be put back on at 40%
        await s.restore(dt.datetime(2026, 12, 18, 20, 0, tzinfo=TZ))
        await asyncio.sleep(0.1)
        st = await devs.status(dining)
        assert st == {"on": True, "brightness": 40}
        # Restart at 11:45pm: should be off
        await s.restore(dt.datetime(2026, 12, 18, 23, 45, tzinfo=TZ))
        await asyncio.sleep(0.1)
        assert (await devs.status(dining))["on"] is False

    asyncio.run(go())


def test_keep_on_loop_with_group(tmp_path, monkeypatch):
    monkeypatch.setenv("KASA_FAKE", "1")
    from app.devices import DeviceManager

    store = Store(str(tmp_path / "d.json"))
    devs = DeviceManager(store)
    s = Scheduler(store, devs, lambda *a: None)
    kitchen, hallway = "AA:00:00:00:00:02", "AA:00:00:00:00:05"

    async def go():
        await devs.discover()
        store.data["groups"] = [{"id": "g1", "name": "Bathrooms", "devices": [kitchen, hallway]}]
        store.data["shabbos_rules"] = [
            {"id": "L", "type": "loop", "action": "on", "brightness": 50, "devices": ["group:g1"],
             "interval_min": 10, "start": "16:00", "end": "20:00"}
        ]
        assert s.expand(["group:g1", kitchen]) == [kitchen, hallway]
        assert s.label(["group:g1"]) == ["Bathrooms"]
        await s.run_loops(dt.datetime(2026, 12, 18, 16, 0, tzinfo=TZ))
        await asyncio.sleep(0.1)
        assert (await devs.status(kitchen))["on"] is True
        assert await devs.status(hallway) == {"on": True, "brightness": 50}
        # Someone turns the hallway off; within the next check it comes back on.
        await devs.set(hallway, False)
        await s.run_loops(dt.datetime(2026, 12, 18, 16, 5, tzinfo=TZ))  # too soon
        await asyncio.sleep(0.1)
        assert (await devs.status(hallway))["on"] is False
        await s.run_loops(dt.datetime(2026, 12, 18, 16, 10, tzinfo=TZ))
        await asyncio.sleep(0.1)
        assert (await devs.status(hallway))["on"] is True

    asyncio.run(go())


def test_multi_outlet_plug_is_two_devices(tmp_path, monkeypatch):
    monkeypatch.setenv("KASA_FAKE", "1")
    from app.devices import DeviceManager

    store = Store(str(tmp_path / "d.json"))
    devs = DeviceManager(store)

    async def go():
        await devs.discover()
        keys = store.data["devices"]
        assert "AA:00:00:00:00:07" not in keys
        assert keys["AA:00:00:00:00:07#1"]["name"] == "Porch Plug outlet 1"
        assert keys["AA:00:00:00:00:07#2"]["model"] == "HS107(US)"
        assert keys["AA:00:00:00:00:06"]["model"] == "EP10(US)"
        await devs.set("AA:00:00:00:00:07#2", True)
        assert (await devs.status("AA:00:00:00:00:07#2"))["on"] is True
        assert (await devs.status("AA:00:00:00:00:07#1"))["on"] is False

    asyncio.run(go())
