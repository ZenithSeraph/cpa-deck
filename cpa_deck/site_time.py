"""One display time zone per Deck installation, independent of the viewer's device."""

import os
import re
from pathlib import Path
import threading
import time

from .managed.settings import trusted, validate_timezone

UTC = "Etc/UTC"


def _name(zone):
    if zone in (UTC, "UTC"):
        return UTC
    validate_timezone(zone)
    return zone


def _unit(path, template):
    trusted(path)
    if path.stat().st_size > 2048:
        raise ValueError
    raw = path.read_bytes()
    match = re.search(rb"^OnCalendar=\*-\*-\* (\S+) (\S+)$", raw, re.M)
    if not match:
        raise ValueError
    clock, zone = (part.decode("ascii") for part in match.groups())
    zone = _name(zone)
    if template(clock, zone) != raw:
        raise ValueError
    return zone


def _initial_timer():
    # A low-privilege server cannot open the updater's private journal. Only
    # recognize Deck's own base unit and optional unambiguous override at boot.
    from . import schedules

    base = schedules.SYSTEM / schedules.DECK_TIMER
    zone = _unit(base, schedules.deck_timer)
    folder = base.with_name(base.name + ".d")
    if os.path.lexists(folder):
        trusted(folder, directory=True)
        names = {p.name for p in folder.iterdir() if p.name.endswith(".conf")}
        if names:
            if names != {schedules.SUFFIX}:
                raise ValueError
            zone = _unit(folder / schedules.SUFFIX, schedules.dropin)
    return zone


def _clock_stamp(folder):
    if os.path.lexists(folder / "clocks.pending"):
        raise ValueError
    try:
        info = (folder / "clocks.json").lstat()
    except FileNotFoundError:
        return None
    if info.st_size > 65536:
        raise ValueError
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _managed(config):
    from . import schedules

    folder = Path(config.paths.jobs)
    stamp = _clock_stamp(folder)
    # When absent at the first check, don't consume a first save that could
    # be rolled back (and the file deleted) before the second check.
    zone = _name(config.site.timezone if stamp is None else schedules.managed_clock(config)[0])
    if _clock_stamp(folder) != stamp:
        raise ValueError
    return zone


class DisplayZone:
    """Cache local reads and accept committed changes from the existing trusted channel."""

    def __init__(self):
        self.lock = threading.Lock()
        self.binding = self.zone = self.config = None
        self.next_read = self.revision = 0

    def current(self, config, binding):
        site = getattr(config, "site", config)
        scheduled = getattr(getattr(config, "features", None), "scheduled_updates", False)
        split = scheduled and bool(site.maintenance_times)
        now = time.monotonic()
        with self.lock:
            if now < self.next_read and self.config is config:
                return self.zone or UTC
            self.config = config
            self.next_read = now + 5
            try:
                key = ("jobs", config.paths.jobs) if split else binding()
                if self.binding != key:
                    self.binding = key
                    self.zone = None
                    self.revision += 1
                if split:
                    self.zone = _managed(config)
                elif key is None:
                    self.zone = _name(site.timezone)
                elif self.zone is None:
                    self.zone = _initial_timer()
            except Exception:
                # A pending edit, an unreadable clock or a malformed zone must
                # never take down usage data or change a maintenance schedule.
                pass
            return self.zone or UTC

    def observe(self, binding, zone, revision):
        # A dashboard opened before another save cannot undo the newer result.
        if binding is None or not zone:
            return
        try:
            zone = _name(zone)
        except ValueError:
            return
        with self.lock:
            if revision is not None and self.revision != revision:
                return
            if self.binding and self.binding[0] == "jobs":
                self.next_read = 0
                return
            self.binding, self.zone = binding, zone
            self.revision += 1
