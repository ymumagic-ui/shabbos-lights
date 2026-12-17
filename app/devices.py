"""Talks to the Kasa switches over the home network (no TP-Link cloud)."""
import asyncio
import logging
import os
import random

log = logging.getLogger("devices")

TIMEOUT = 10


class FakeDevice:
    """Stand-in switch used for testing without real hardware (KASA_FAKE=1)."""

    def __init__(self, mac, alias, model, host):
        self.mac, self.alias, self.model, self.host = mac, alias, model, host
        self.is_on = False
        self.brightness = 100 if model.startswith("HS220") else None

    async def update(self):
        if os.environ.get("KASA_FAKE_FLAKY") and random.random() < 0.3:
            raise OSError("simulated network error")

    async def turn_on(self):
        self.is_on = True

    async def turn_off(self):
        self.is_on = False

    async def set_brightness(self, value):
        self.brightness = value
        self.is_on = True


FAKE = [
    ("AA:00:00:00:00:01", "Dining Room", "HS220(US)", "192.168.1.21"),
    ("AA:00:00:00:00:02", "Kitchen", "HS200(US)", "192.168.1.22"),
    ("AA:00:00:00:00:03", "Boys Room", "HS200(US)", "192.168.1.23"),
    ("AA:00:00:00:00:04", "Girls Room", "HS200(US)", "192.168.1.24"),
    ("AA:00:00:00:00:05", "Hallway", "HS220(US)", "192.168.1.25"),
]


class DeviceManager:
    def __init__(self, store):
        self.store = store
        self.fake = bool(os.environ.get("KASA_FAKE"))
        self.objects = {}  # mac -> kasa Device
        self.locks = {}
        self.fakes = {m: FakeDevice(m, a, mo, h) for m, a, mo, h in FAKE}

    def _credentials(self):
        from kasa import Credentials

        s = self.store.settings
        if s.get("kasa_username") and s.get("kasa_password"):
            return Credentials(s["kasa_username"], s["kasa_password"])
        return None

    def _lock(self, mac):
        return self.locks.setdefault(mac, asyncio.Lock())

    async def discover(self):
        """Find all Kasa devices on the network and remember them."""
        if self.fake:
            found = self.fakes
        else:
            from kasa import Discover

            found_by_ip = await Discover.discover(
                credentials=self._credentials(), discovery_timeout=5
            )
            found = {}
            for dev in found_by_ip.values():
                try:
                    await asyncio.wait_for(dev.update(), TIMEOUT)
                except Exception as e:  # noqa: BLE001
                    log.warning("Found %s but could not read it: %s", dev.host, e)
                    continue
                found[dev.mac.upper()] = dev
        devices = self.store.data["devices"]
        for mac, dev in found.items():
            entry = devices.setdefault(
                mac, {"name": dev.alias, "enabled": True}
            )
            entry["host"] = dev.host
            entry["model"] = dev.model
            entry.setdefault("name", dev.alias)
            self.objects[mac] = dev
        self.store.save()
        return len(found)

    async def _get(self, mac):
        if self.fake:
            return self.fakes[mac]
        dev = self.objects.get(mac)
        if dev is None:
            from kasa import Discover

            host = self.store.data["devices"][mac]["host"]
            dev = await asyncio.wait_for(
                Discover.discover_single(host, credentials=self._credentials()),
                TIMEOUT,
            )
            if dev.mac.upper() != mac:
                # The router gave this address to a different device.
                raise OSError("device moved to a new address")
            self.objects[mac] = dev
        return dev

    async def _with_device(self, mac, action):
        """Run action(dev); on failure, reconnect (rediscovering if needed) and retry once."""
        async with self._lock(mac):
            for attempt in range(2):
                try:
                    dev = await self._get(mac)
                    return await asyncio.wait_for(action(dev), TIMEOUT)
                except Exception as e:  # noqa: BLE001
                    self.objects.pop(mac, None)
                    if attempt == 0:
                        log.info("Retrying %s after error: %s", mac, e)
                        if not self.fake:
                            try:
                                await self.discover()
                            except Exception:  # noqa: BLE001
                                pass
                        continue
                    raise

    async def status(self, mac):
        async def read(dev):
            await dev.update()
            return {
                "on": bool(dev.is_on),
                "brightness": _brightness(dev),
            }

        return await self._with_device(mac, read)

    async def set(self, mac, on, brightness=None):
        async def write(dev):
            if on:
                if brightness is not None and _has_brightness(dev):
                    await _set_brightness(dev, int(brightness))
                await dev.turn_on()
            else:
                await dev.turn_off()

        await self._with_device(mac, write)

    async def force_off(self, mac):
        """Turn off only if on. Returns True if the light was found on."""

        async def run(dev):
            await dev.update()
            if dev.is_on:
                await dev.turn_off()
                return True
            return False

        return await self._with_device(mac, run)

    async def force_on(self, mac, brightness=None):
        """Turn on only if off. Returns True if the light was found off."""

        async def run(dev):
            await dev.update()
            if not dev.is_on:
                if brightness is not None and _has_brightness(dev):
                    await _set_brightness(dev, int(brightness))
                await dev.turn_on()
                return True
            return False

        return await self._with_device(mac, run)


def _has_brightness(dev):
    if isinstance(dev, FakeDevice):
        return dev.brightness is not None
    from kasa import Module

    light = dev.modules.get(Module.Light)
    return bool(light and light.has_feature("brightness"))


def _brightness(dev):
    if isinstance(dev, FakeDevice):
        return dev.brightness
    if not _has_brightness(dev):
        return None
    from kasa import Module

    return dev.modules[Module.Light].brightness


async def _set_brightness(dev, value):
    if isinstance(dev, FakeDevice):
        return await dev.set_brightness(value)
    from kasa import Module

    await dev.modules[Module.Light].set_brightness(value)
