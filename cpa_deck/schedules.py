"""Read effective calendars. Only edit explicitly bound systemd timers, never config files."""

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from zoneinfo import ZoneInfo

from . import clock_guard, maintenance_window as window
from .managed.settings import trusted, validate_timezone
from .managed.maintenance import ensure, encode, unique
from .managed.recovery import sync

COMPONENTS = ("cpa", "keeper", "billing", "deck")
CLOCKS = (*COMPONENTS, "prices")
SYSTEM = Path("/etc/systemd/system")
DECK_TIMER = "cpa-deck-update.timer"
SUFFIX = "90-cpa-deck-clock.conf"
HHMM = r"(?:[01]\d|2[0-3]):[0-5]\d"
STAMP = HHMM + r":[0-5]\d"


def canonical_zone(zone):
    """Match systemd's UTC spelling to the IANA name used in saved schedules."""
    return "Etc/UTC" if zone == "UTC" else zone


def atomic(path, body, mode=0o600):
    trusted(path.parent, directory=True)
    if os.path.lexists(path):
        trusted(path)
    with tempfile.NamedTemporaryFile(delete=False, dir=path.parent) as handle:
        draft = Path(handle.name)
        try:
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            draft.chmod(mode)
            os.replace(draft, path)
            sync(path.parent)
        finally:
            draft.unlink(missing_ok=True)


def saved(folder):
    path = folder / "clocks.json"
    if not os.path.lexists(path):
        return {}
    trusted(path, private=True)
    data = json.loads(path.read_bytes(), object_pairs_hook=unique)
    validate_timezone(data["timezone"])
    ensure(
        set(data["times"]) <= set(CLOCKS)
        and window.valid(data.get("window", ""))
        and all(re.fullmatch(STAMP, t, re.ASCII) for t in data["times"].values()),
        "review",
    )
    return data


def managed_clock(cfg):
    folder = Path(cfg.paths.jobs)
    ensure(not os.path.lexists(folder / "clocks.pending"), "review")
    site = getattr(cfg, "site", None)
    data = saved(folder)
    times = dict(getattr(site, "maintenance_times", {}))
    if getattr(site, "price_time", ""):
        times["prices"] = site.price_time
    times.update(data.get("times", {}))
    return data.get("timezone", getattr(site, "timezone", "Etc/UTC")), times


def proposed(times):
    """Keep untouched schedules. Resolve rounding collisions in five-minute steps."""
    result = {}
    for key in CLOCKS:
        if key not in times:
            continue
        hour, minute, second = map(int, times[key].split(":"))
        rounded = ((hour * 3600 + minute * 60 + second + 150) // 300) * 5
        while (clock := f"{rounded // 60 % 24:02d}:{rounded % 60:02d}") in result.values():
            rounded += 5
        result[key] = clock
    return result


def validate(body, current, *, allow_unchanged=False):
    keys = {"timezone", "times"}
    ensure(
        type(body) is dict
        and set(body) in (keys, keys | {"window"} if "window" in current else keys),
        "invalid",
    )
    zone, raw = body["timezone"], body["times"]
    try:
        validate_timezone(zone)
    except ValueError:
        ensure(False, "invalid")
    zone = canonical_zone(zone)
    ensure(type(raw) is dict and raw.keys() == current["times"].keys() and raw, "invalid")
    times = {}
    for key, value in raw.items():
        ensure(type(value) is str, "invalid")
        if value == current["times"][key]:
            times[key] = value
        else:
            ensure(re.fullmatch(HHMM, value, re.ASCII) and int(value[3:]) % 5 == 0, "invalid")
            times[key] = value + ":00"
    active = {k: v for k, v in times.items() if k != "deck" or current.get("deckActive", True)}
    ensure(len(set(active.values())) == len(active), "invalid")
    desired = dict(timezone=zone, times=times)
    period = body.get("window", current.get("window", ""))
    ensure(window.valid(period), "invalid")
    if "window" in current:
        desired["window"] = period
        for name, minutes in current["reserve"].items():
            if name in active:
                ensure(window.fits(period, active[name], minutes), "window")
    ensure(
        allow_unchanged
        or times != current["times"]
        or zone != current["timezone"]
        or period != current.get("window", ""),
        "changed",
    )
    return desired


def run(*args):
    return (
        subprocess.run(
            args,
            capture_output=True,
            check=True,
            timeout=20,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "TZ": "UTC"},
        )
        .stdout.decode("utf8")
        .strip()
    )


def calendars(units):
    """Read the bound timers together, keyed by verified unit ID, never display order."""
    units = tuple(units)
    for unit in units:
        ensure(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}\.timer", unit), "protected")
    fields = "Id,LoadState,ActiveState,UnitFileState,Unit,Job,TimersCalendar,TimersMonotonic,NextElapseUSecRealtime"
    text = run("systemctl", "show", "--no-pager", "--property=" + fields, *units)
    records = {}
    local_zone = None
    for group in re.split(r"\n\s*\n", text.strip()):
        data = unique([row.split("=", 1) for row in group.splitlines() if "=" in row])
        unit = data.get("Id")
        ensure(unit in units and unit not in records, "protected")
        clock, zone, nxt = parse_calendar(unit, data)
        if not zone:
            if local_zone is None:
                local_zone = run("timedatectl", "show", "--property=Timezone", "--value")
            zone = local_zone
        zone = canonical_zone(zone)
        validate_timezone(zone)
        records[unit] = (clock, zone, nxt, data["ActiveState"] == "active")
    ensure(set(records) == set(units), "unavailable")
    return records


def parse_calendar(unit, data):
    ensure(data.get("LoadState") == "loaded" and not data.get("TimersMonotonic"), "unavailable")
    ensure(data.get("Job", "") in ("", "0"), "busy")
    status = (data.get("ActiveState"), data.get("UnitFileState"))
    ensure(
        status[0] == "active" or unit == DECK_TIMER and status == ("inactive", "disabled"),
        "unavailable",
    )
    if unit == DECK_TIMER and status[0] == "active":
        ensure(status[1] == "enabled", "unavailable")
    ensure(data.get("Unit") == unit.removesuffix(".timer") + ".service", "protected")
    clocks = re.findall("OnCalendar=([^;}]+)", data.get("TimersCalendar", ""))
    ensure(len(clocks) == 1, "incompatible")
    match = re.fullmatch(
        r"\*-\*-\* (" + STAMP + r")(?: ([A-Za-z0-9_+./-]{1,64}))?", clocks[0].strip(), re.ASCII
    )
    ensure(match, "incompatible")
    nxt = 0
    raw = data.get("NextElapseUSecRealtime", "")
    if re.fullmatch(r"[A-Za-z]+ [0-9-]+ [0-9:]+ UTC", raw):
        from datetime import datetime, timezone

        nxt = int(
            datetime.fromisoformat(raw.split(" ", 1)[1][:-4])
            .replace(tzinfo=timezone.utc)
            .timestamp()
        )
    return match[1], match[2], nxt if status[0] == "active" else 0


def actual(timers):
    ensure(
        timers and set(timers) <= set(CLOCKS) and len(set(timers.values())) == len(timers),
        "invalid",
    )
    records = calendars(timers.values())
    reading = {key: records[name] for key, name in timers.items()}
    zones = {r[1] for r in reading.values()}
    ensure(len(zones) == 1, "incompatible")
    zone = zones.pop()
    times = {k: v[0] for k, v in reading.items()}
    return dict(
        timezone=zone,
        times=times,
        suggested=proposed(times),
        nextAt={k: v[2] for k, v in reading.items()},
        deckActive=bool("deck" in reading and reading["deck"][3]),
    )


def conflicts(clock):
    """A disabled Deck slot is only a preference, not a running task."""
    times = clock["times"]
    return "deck" in times and any(v == times["deck"] for k, v in times.items() if k != "deck")


def next_daily(zone, clock, now):
    """Find the first real local occurrence, accounting for DST gaps and folds."""
    hour, minute, second = map(int, clock.split(":"))
    start = datetime.fromtimestamp(now, zone).replace(
        tzinfo=None, hour=hour, minute=minute, second=second, microsecond=0
    )
    for offset in range(3):
        local = start + timedelta(days=offset)
        for fold in (0, 1):
            stamp = int(local.replace(tzinfo=zone, fold=fold).timestamp())
            if stamp > now and datetime.fromtimestamp(stamp, zone).replace(tzinfo=None) == local:
                return stamp
    return None


def verified_future(status, keys):
    zone = ZoneInfo(status["timezone"])
    now = time.time()
    for key in keys:
        stamp = status["nextAt"].get(key, 0)
        if stamp <= now + 5 or stamp != next_daily(zone, status["times"][key], now):
            return None
    return status


def set_deck_timer(timers, preview, enable):
    """Only the package's own timer may follow a policy change."""
    ensure(timers.get("deck") == DECK_TIMER, "protected")
    if not enable:
        # Revoking a grant must also work if an unrelated calendar is unreadable.
        run("systemctl", "disable", "--now", DECK_TIMER)
        ensure(not calendars([DECK_TIMER])[DECK_TIMER][3], "review")
        return
    before = actual(timers)
    ensure(
        preview and all(before[k] == preview[k] for k in ("times", "timezone", "deckActive")),
        "changed",
    )
    ensure(not conflicts(before), "invalid")
    if before["deckActive"]:
        return

    def checked():
        after = actual(timers)
        ensure(
            after["deckActive"] and all(before[k] == after[k] for k in ("times", "timezone")),
            "changed",
        )
        return verified_future(after, ("deck",))

    with clock_guard.protected(run, [DECK_TIMER]) as (begin, settled):
        begin()
        try:
            run("systemctl", "enable", "--now", DECK_TIMER)
            settled(checked)
        except Exception:
            run("systemctl", "disable", "--now", DECK_TIMER)
            settled(lambda: not calendars([DECK_TIMER])[DECK_TIMER][3])
            raise
    ensure(checked(), "review")


def deck_timer(clock, zone):
    """The generated base unit is also the read-only fallback on single-timer sites."""
    validate_timezone(zone)
    ensure(re.fullmatch(STAMP, clock, re.ASCII), "invalid")
    calendar = f"{clock} {'UTC' if zone == 'Etc/UTC' else zone}"
    return f"""[Unit]
Description=Check the CPA Deck update policy

[Timer]
OnCalendar=*-*-* {calendar}
Persistent=false
AccuracySec=1s
RandomizedDelaySec=0
Unit=cpa-deck-update.service

[Install]
WantedBy=timers.target
""".encode()


def dropin(clock, zone):
    validate_timezone(zone)
    ensure(re.fullmatch(STAMP, clock, re.ASCII), "invalid")
    value = "UTC" if zone == "Etc/UTC" else zone
    return (
        "# Managed by CPA Deck\n[Timer]\nOnCalendar=\nOnCalendar=*-*-* "
        + clock
        + " "
        + value
        + "\nAccuracySec=1s\nRandomizedDelaySec=0\n"
    ).encode()


def apply(timers, folder, preview, desired, *, confirm=None):
    # The caller owns the scheduling and component locks. Site-selected unit names
    # originate in the root-owned binding and never in a browser request.
    before = actual(timers)
    ensure(all(before[k] == preview[k] for k in ("times", "timezone", "deckActive")), "changed")
    pending = folder / "clocks.pending"
    ensure(not os.path.lexists(pending), "review")
    old = saved(folder)
    changes = {}
    for key, name in timers.items():
        if (
            before["times"][key] == desired["times"][key]
            and before["timezone"] == desired["timezone"]
        ):
            continue
        parent = SYSTEM / (name + ".d")
        parent.mkdir(exist_ok=True, mode=0o755)
        trusted(parent, directory=True)
        path = parent / SUFFIX
        previous = None
        if os.path.lexists(path):
            trusted(path)
            previous = path.read_bytes()
            ensure(previous == dropin(before["times"][key], before["timezone"]), "changed")
        changes[name] = (path, previous, dropin(desired["times"][key], desired["timezone"]))
    if not changes and confirm is None:
        ensure("window" in desired and desired["window"] != preview.get("window"), "changed")
        atomic(folder / "clocks.json", encode(desired))
        return

    active = {
        k: name
        for k, name in timers.items()
        if name in changes and (k != "deck" or before["deckActive"])
    }
    # Leave the natural execution window alone, even on the original calendar.
    ensure(all(before["nextAt"].get(k, 0) > time.time() + 60 for k in active), "busy")
    next_file = folder / "clocks.json"
    snapshot = encode(
        dict(
            previous=old,
            before=before,
            proposed=desired,
            replaced=[k for k, (_, v, _) in changes.items() if v is not None],
        )
    )
    written = []
    failure = None

    def readback(plan):
        after = actual(timers)
        ensure(after["deckActive"] == before["deckActive"], "changed")
        ensure(all(after[k] == plan[k] for k in ("times", "timezone")), "changed")
        return verified_future(after, active)

    def restart(plan):
        if changes:
            run("systemctl", "daemon-reload")
        if active:
            run("systemctl", "restart", *active.values())
        return settled(lambda: readback(plan))

    with clock_guard.protected(run, list(active.values())) as (begin, settled):
        atomic(pending, snapshot)
        try:
            begin()
            for path, previous, content in changes.values():
                try:
                    atomic(path, content, 0o644)
                finally:
                    # A directory sync can fail after the new file is visible.
                    if path.exists() and path.read_bytes() == content:
                        written.append((path, previous, content))
            restart(desired)
            atomic(next_file, encode(dict(**desired, changed=int(time.time()))))
            # Commit a local owner's matching policy while the clocks are still
            # guarded. A failed final check must restore the previous calendars.
            if confirm is not None:
                confirm()
        except Exception as exc:
            failure = exc
            begin()
            for path, previous, content in reversed(written):
                trusted(path)
                ensure(path.read_bytes() == content, "review")
                if previous is None:
                    path.unlink()
                    sync(path.parent)
                else:
                    atomic(path, previous, 0o644)
            restart(before)
            if old:
                atomic(next_file, encode(old))
            elif next_file.exists():
                trusted(next_file, private=True)
                next_file.unlink()
                sync(folder)
    after = readback(before if failure else desired)
    ensure(after and pending.read_bytes() == snapshot, "review")
    pending.unlink()
    sync(folder)
    if failure:
        raise failure
    return after


def claimed_today(record, day, zone):
    if record.get("day", -1) >= day:
        return True
    stamp = record.get("claimedAt")
    if not stamp:
        return False
    from datetime import datetime, date

    return (datetime.fromtimestamp(stamp, ZoneInfo(zone)).date() - date(1970, 1, 1)).days >= day
