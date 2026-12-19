"""Read effective calendars. Only edit explicitly bound systemd timers, never config files."""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from zoneinfo import ZoneInfo

from .managed.settings import trusted, validate_timezone
from .managed.maintenance import ensure, encode, unique
from .managed.recovery import sync

COMPONENTS = ("cpa", "keeper", "billing", "deck")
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
        set(data["times"]) <= set(COMPONENTS)
        and all(re.fullmatch(STAMP, t, re.ASCII) for t in data["times"].values()),
        "review",
    )
    return data


def managed_clock(cfg):
    folder = Path(cfg.paths.jobs)
    ensure(not os.path.lexists(folder / "clocks.pending"), "review")
    site = getattr(cfg, "site", None)
    data = saved(folder)
    return data.get("timezone", getattr(site, "timezone", "Etc/UTC")), data.get(
        "times", getattr(site, "maintenance_times", {})
    )


def proposed(times):
    """Keep untouched schedules. Resolve rounding collisions in five-minute steps."""
    result = {}
    for key in COMPONENTS:
        if key not in times:
            continue
        hour, minute, second = map(int, times[key].split(":"))
        rounded = ((hour * 3600 + minute * 60 + second + 150) // 300) * 5
        while (clock := f"{rounded // 60 % 24:02d}:{rounded % 60:02d}") in result.values():
            rounded += 5
        result[key] = clock
    return result


def validate(body, current):
    ensure(type(body) is dict and set(body) == {"timezone", "times"}, "invalid")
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
    ensure(len(set(times.values())) == len(times), "invalid")
    ensure(times != current["times"] or zone != current["timezone"], "changed")
    return dict(timezone=zone, times=times)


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
    fields = "Id,LoadState,ActiveState,UnitFileState,Unit,TimersCalendar,TimersMonotonic,NextElapseUSecRealtime"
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
        timers and set(timers) <= set(COMPONENTS) and len(set(timers.values())) == len(timers),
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
    if before["deckActive"]:
        return
    try:
        run("systemctl", "enable", "--now", DECK_TIMER)
        after = actual(timers)
        ensure(
            after["deckActive"] and all(before[k] == after[k] for k in ("times", "timezone")),
            "changed",
        )
    except Exception:
        run("systemctl", "disable", "--now", DECK_TIMER)
        raise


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


def apply(timers, folder, preview, desired):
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
    ensure(changes, "changed")

    def restart(plan):
        run("systemctl", "daemon-reload")
        active = [name for name in changes if name != DECK_TIMER or before["deckActive"]]
        if active:
            run("systemctl", "restart", *active)
        after = actual(timers)
        ensure(after["deckActive"] == before["deckActive"], "changed")
        ensure(all(after[k] == plan[k] for k in ("times", "timezone")), "changed")
        return after

    atomic(
        pending,
        encode(
            dict(
                previous=old,
                before=before,
                proposed=desired,
                replaced=[k for k, (_, v, _) in changes.items() if v is not None],
            )
        ),
    )
    written = []
    try:
        for path, previous, content in changes.values():
            atomic(path, content, 0o644)
            written.append((path, previous, content))
        after = restart(desired)
        atomic(folder / "clocks.json", encode(dict(**desired, changed=int(time.time()))))
    except Exception:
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
            atomic(folder / "clocks.json", encode(old))
        elif (folder / "clocks.json").exists():
            (folder / "clocks.json").unlink()
        pending.unlink()
        sync(folder)
        raise
    pending.unlink()
    sync(folder)
    return after


def claimed_today(record, day, zone):
    if record.get("day", -1) >= day:
        return True
    stamp = record.get("claimedAt")
    if not stamp:
        return False
    from datetime import datetime, date

    return (datetime.fromtimestamp(stamp, ZoneInfo(zone)).date() - date(1970, 1, 1)).days >= day
