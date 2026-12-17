"""Web server: the phone screens talk to this, and it runs the scheduler."""
import asyncio
import datetime as dt
import json
import logging
import os
import threading
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .devices import DeviceManager
from .scheduler import Scheduler, check_time_spec
from .store import Store, new_id

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("app")

DATA = os.environ.get("DATA_FILE", str(Path(__file__).resolve().parent.parent / "data.json"))
store = Store(DATA)
devices = DeviceManager(store)


def notify(title, body):
    topic = store.settings.get("ntfy_topic")
    if not topic:
        return

    def send():
        try:
            payload = json.dumps({"topic": topic, "title": title, "message": body})
            req = urllib.request.Request(
                "https://ntfy.sh/",
                data=payload.encode(),
                headers={"Content-Type": "application/json"},
            )
            urllib.request.urlopen(req, timeout=15)
        except Exception as e:  # noqa: BLE001
            log.warning("Notification failed: %s", e)

    threading.Thread(target=send, daemon=True).start()


scheduler = Scheduler(store, devices, notify)


@asynccontextmanager
async def lifespan(app):
    try:
        n = await devices.discover()
        scheduler.record(f"Found {n} Kasa devices on the network")
    except Exception as e:  # noqa: BLE001
        scheduler.record(f"Device search failed: {e}", "error")
    task = asyncio.create_task(scheduler.run())
    yield
    task.cancel()


app = FastAPI(lifespan=lifespan)
STATIC = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/manifest.json")
def manifest():
    return FileResponse(STATIC / "manifest.json")


# ---------- state ----------
def public_settings():
    s = dict(store.settings)
    s["kasa_password"] = "********" if s.get("kasa_password") else ""
    return s


@app.get("/api/state")
def state():
    return {
        "settings": public_settings(),
        "devices": store.data["devices"],
        "groups": store.data["groups"],
        "weekday_rules": store.data["weekday_rules"],
        "shabbos_rules": store.data["shabbos_rules"],
        "now": scheduler.now().isoformat(timespec="seconds"),
        "mode": current_mode(),
    }


def current_mode():
    now = scheduler.now()
    blocks = scheduler.blocks(now.date() - dt.timedelta(days=4), now.date() + dt.timedelta(days=1))
    b = scheduler.in_mode(now, blocks)
    if b:
        _, end = scheduler.mode_window(b)
        return {"active": True, "title": b.title, "until": end.isoformat()}
    return {"active": False}


# ---------- devices ----------
@app.get("/api/devices/status")
async def devices_status():
    async def one(mac):
        try:
            return mac, {"reachable": True, **await devices.status(mac)}
        except Exception as e:  # noqa: BLE001
            return mac, {"reachable": False, "error": str(e)}

    results = await asyncio.gather(*(one(m) for m in store.data["devices"]))
    return dict(results)


@app.post("/api/devices/discover")
async def devices_discover():
    n = await devices.discover()
    scheduler.record(f"Found {n} Kasa devices on the network")
    return {"found": n}


@app.post("/api/devices/{mac}/set")
async def device_set(mac: str, body: dict = Body(...)):
    if mac not in store.data["devices"]:
        raise HTTPException(404, "Unknown device")
    try:
        await devices.set(mac, bool(body.get("on")), body.get("brightness"))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Couldn't reach the switch: {e}")
    return await devices.status(mac)


@app.patch("/api/devices/{mac}")
def device_edit(mac: str, body: dict = Body(...)):
    dev = store.data["devices"].get(mac)
    if not dev:
        raise HTTPException(404, "Unknown device")
    if "name" in body:
        dev["name"] = str(body["name"]).strip() or dev["name"]
    if "enabled" in body:
        dev["enabled"] = bool(body["enabled"])
    store.save()
    return dev


@app.delete("/api/devices/{mac}")
def device_delete(mac: str):
    store.data["devices"].pop(mac, None)
    for g in store.data["groups"]:
        g["devices"] = [m for m in g["devices"] if m != mac]
    for kind in ("weekday_rules", "shabbos_rules"):
        for r in store.data[kind]:
            r["devices"] = [m for m in r["devices"] if m != mac]
    store.save()
    return {"ok": True}


# ---------- groups ----------
@app.put("/api/groups")
def save_groups(groups: list = Body(...)):
    cleaned = []
    for g in groups:
        name = str(g.get("name") or "").strip()
        if not name:
            raise HTTPException(400, "Every group needs a name")
        members = [m for m in g.get("devices", []) if m in store.data["devices"]]
        if not members:
            raise HTTPException(400, f"Group '{name}' has no lights")
        cleaned.append({"id": g.get("id") or new_id(), "name": name, "devices": members})
    # Rules that used a deleted group stop using it.
    alive = {"group:" + g["id"] for g in cleaned}
    for kind in ("weekday_rules", "shabbos_rules"):
        for r in store.data[kind]:
            r["devices"] = [d for d in r["devices"] if not d.startswith("group:") or d in alive]
    store.data["groups"] = cleaned
    store.save()
    return cleaned


@app.post("/api/groups/{gid}/set")
async def group_set(gid: str, body: dict = Body(...)):
    macs = scheduler.expand(["group:" + gid])
    if not macs:
        raise HTTPException(404, "Unknown group")

    async def one(mac):
        try:
            await devices.set(mac, bool(body.get("on")), body.get("brightness"))
            return None
        except Exception:  # noqa: BLE001
            return scheduler.name(mac)

    failed = [f for f in await asyncio.gather(*(one(m) for m in macs)) if f]
    if failed:
        raise HTTPException(502, "Couldn't reach: " + ", ".join(failed))
    return {"ok": True}


# ---------- rules ----------
def clean_rule(r, kind):
    r = dict(r)
    r.setdefault("id", new_id())
    r["name"] = str(r.get("name") or "").strip()
    r["enabled"] = bool(r.get("enabled", True))
    groups = {"group:" + g["id"] for g in store.data["groups"]}
    r["devices"] = [m for m in r.get("devices", []) if m in store.data["devices"] or m in groups]
    if not r["devices"]:
        raise HTTPException(400, f"'{r['name'] or 'A rule'}' has no lights selected")
    try:
        if r.get("type") == "loop":
            check_time_spec(r["start"])
            check_time_spec(r["end"])
            iv = float(r.get("interval_min") or 0)
            if not 0.25 <= iv <= 240:
                raise ValueError("Check interval must be between 0.25 and 240 minutes")
            r["interval_min"] = iv
            r["action"] = "on" if r.get("action") == "on" else "off"
            b = r.get("brightness")
            r["brightness"] = int(b) if b not in (None, "") and r["action"] == "on" else None
            if r["brightness"] is not None and not 1 <= r["brightness"] <= 100:
                raise ValueError("Brightness must be 1-100")
        else:
            check_time_spec(r["time"])
            if r.get("action") not in ("on", "off"):
                raise ValueError("Action must be on or off")
            b = r.get("brightness")
            r["brightness"] = int(b) if b not in (None, "") else None
            if r["brightness"] is not None and not 1 <= r["brightness"] <= 100:
                raise ValueError("Brightness must be 1-100")
            if kind == "weekday":
                r["days"] = sorted({int(d) for d in r.get("days", [])})
                if not r["days"]:
                    raise ValueError(f"'{r['name'] or 'A rule'}' has no days selected")
            else:
                r["type"] = "event"
                r["roles"] = [x for x in r.get("roles", []) if x in ("erev", "middle", "last")]
                if not r["roles"]:
                    raise ValueError(f"'{r['name'] or 'A rule'}' has no days selected")
    except (ValueError, KeyError, TypeError) as e:
        raise HTTPException(400, str(e))
    return r


@app.put("/api/rules/{kind}")
def save_rules(kind: str, rules: list = Body(...)):
    if kind not in ("weekday", "shabbos"):
        raise HTTPException(404)
    cleaned = [clean_rule(r, kind) for r in rules]
    store.data[f"{kind}_rules"] = cleaned
    store.save()
    scheduler.record(f"{kind.capitalize()} schedule saved ({len(cleaned)} rules)")
    return cleaned


# ---------- calendar ----------
def block_info(b):
    start, end = scheduler.mode_window(b)
    return {
        "key": b.key,
        "title": b.title,
        "erev": b.erev.isoformat(),
        "days": [d.isoformat() for d in b.days],
        "mode_start": start.isoformat(),
        "mode_end": end.isoformat(),
        "skip": bool(store.data["overrides"].get(b.key, {}).get("skip")),
    }


@app.get("/api/calendar")
def calendar(days: int = 400):
    today = scheduler.now().date()
    blocks = scheduler.blocks(today, today + dt.timedelta(days=days), include_skipped=True)
    return [block_info(b) for b in blocks if b.last >= today]


@app.post("/api/calendar/{key}/skip")
def calendar_skip(key: str, body: dict = Body(...)):
    if body.get("skip"):
        store.data["overrides"][key] = {"skip": True}
    else:
        store.data["overrides"].pop(key, None)
    store.save()
    return {"ok": True}


@app.get("/api/calendar/{key}/preview")
def calendar_preview(key: str):
    erev = dt.date.fromisoformat(key)
    blocks = [b for b in scheduler.blocks(erev, erev + dt.timedelta(days=4), True) if b.key == key]
    if not blocks:
        raise HTTPException(404)
    b = blocks[0]
    tz = scheduler.tz
    start = dt.datetime.combine(b.erev, dt.time(0), tzinfo=tz)
    end = dt.datetime.combine(b.last + dt.timedelta(days=1), dt.time(6), tzinfo=tz)
    items = []
    if not block_info(b)["skip"]:
        for when, rule, label in scheduler.occurrences(start, end):
            if rule.get("type") != "event":
                continue
            items.append(
                {
                    "time": when.isoformat(),
                    "text": f"{rule['action'].upper()}"
                    + (f" {rule['brightness']}%" if rule.get("brightness") and rule["action"] == "on" else ""),
                    "devices": scheduler.label(rule["devices"]),
                    "rule": rule.get("name", ""),
                }
            )
        for rule, ls, le in scheduler.loop_windows(b):
            items.append(
                {
                    "time": ls.isoformat(),
                    "end": le.isoformat(),
                    "text": f"KEEP {'ON' if rule.get('action') == 'on' else 'OFF'}"
                    f" (every {rule['interval_min']:g} min) until",
                    "devices": scheduler.label(rule["devices"]),
                    "rule": rule.get("name", ""),
                }
            )
        items.sort(key=lambda x: x["time"])
    return {"block": block_info(b), "items": items}


# ---------- settings & log ----------
@app.put("/api/settings")
def save_settings(body: dict = Body(...)):
    s = store.settings
    for key in ("mode_start", "mode_end", "precheck_time"):
        if key in body:
            try:
                check_time_spec(body[key])
            except ValueError as e:
                raise HTTPException(400, str(e))
    for key in ("mode_start", "mode_end", "precheck_time", "ntfy_topic", "kasa_username", "location_name"):
        if key in body:
            s[key] = str(body[key]).strip()
    for key in ("latitude", "longitude"):
        if key in body:
            s[key] = float(body[key])
    if "israel" in body:
        s["israel"] = bool(body["israel"])
    if body.get("kasa_password") and body["kasa_password"] != "********":
        s["kasa_password"] = body["kasa_password"]
    store.save()
    return public_settings()


@app.post("/api/test-notification")
def test_notification():
    if not store.settings.get("ntfy_topic"):
        raise HTTPException(400, "Enter a notification topic first")
    notify("Test from Shabbos Lights", "Notifications are working.")
    return {"ok": True}


@app.post("/api/precheck")
async def run_precheck():
    today = scheduler.now().date()
    blocks = scheduler.blocks(today, today + dt.timedelta(days=8))
    if not blocks:
        raise HTTPException(404, "No upcoming Shabbos found")
    await scheduler.send_check(blocks[0])
    return {"ok": True, "log": list(scheduler.events)[:1]}


@app.get("/api/log")
def get_log():
    return list(scheduler.events)


@app.get("/api/backup")
def backup():
    data = json.loads(json.dumps(store.data))
    data["settings"]["kasa_password"] = ""
    return data
