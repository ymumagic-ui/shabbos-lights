"""Saves everything (settings, devices, schedules) in one JSON file."""
import copy
import json
import os
import threading
import uuid

DEFAULTS = {
    "settings": {
        "location_name": "Inwood, NY",
        "latitude": 40.6221,
        "longitude": -73.7468,
        "timezone": "America/New_York",
        "israel": False,
        # When the Shabbos/Yom Tov plan takes over from the weekday schedule,
        # and when the weekday schedule comes back. "HH:MM" or "sunset+/-minutes".
        "mode_start": "sunset-30",
        "mode_end": "sunset+60",
        # Pre-Shabbos check sent to the phone on Erev Shabbos / Erev Yom Tov.
        "precheck_time": "12:00",
        "ntfy_topic": "",
        # Only needed if some switches have newer firmware that requires them.
        "kasa_username": "",
        "kasa_password": "",
    },
    "devices": {},          # mac -> {name, host, model, enabled}
    "groups": [],           # [{id, name, devices:[mac]}]; rules can list "group:<id>"
    "weekday_rules": [],    # see scheduler.py for the format
    "shabbos_rules": [],
    "overrides": {},        # block key (erev date) -> {"skip": bool}
}


class Store:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.data = copy.deepcopy(DEFAULTS)
        if os.path.exists(path):
            with open(path) as f:
                saved = json.load(f)
            for key, value in saved.items():
                if key == "settings":
                    self.data["settings"].update(value)
                else:
                    self.data[key] = value

    def save(self):
        with self.lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)

    @property
    def settings(self):
        return self.data["settings"]


def new_id():
    return uuid.uuid4().hex[:8]
