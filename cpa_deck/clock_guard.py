"""Keep a calendar edit from starting the associated oneshot, including during rollback."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import time

from .managed.settings import trusted
from .managed.maintenance import Rejected, ensure, unique

RUNTIME = Path("/run/systemd/system")
NAME = "zz-cpa-deck-retime.conf"


def conditions(run, service):
    # D-Bus exposes the type, trigger and negation separately. The human
    # systemctl output omits these fields on some systemd releases.
    label = "".join(
        c if c.isalnum() and (i or c.isalpha()) else f"_{ord(c):02x}" for i, c in enumerate(service)
    )
    raw = run(
        "busctl",
        "--system",
        "--json=short",
        "get-property",
        "org.freedesktop.systemd1",
        "/org/freedesktop/systemd1/unit/" + label,
        "org.freedesktop.systemd1.Unit",
        "Conditions",
    )
    parsed = json.loads(raw, object_pairs_hook=unique)
    ensure(parsed["type"] == "a(sbbsi)" and type(parsed["data"]) is list, "protected")
    return [entry[:4] for entry in parsed["data"]]


def inspect_services(run, services, guarded, initial=None):
    props = "Id,LoadState,ActiveState,Job,MainPID,ControlPID,InvocationID,ExecMainStartTimestampMonotonic,DropInPaths"
    info = run("systemctl", "show", "--no-pager", "--property=" + props, *services)
    started = {}
    idle = True
    for block in re.split(r"\n\s*\n", info.strip()):
        row = unique([line.split("=", 1) for line in block.splitlines() if "=" in line])
        service = row.get("Id")
        ensure(
            service in services and service not in started and row.get("LoadState") == "loaded",
            "protected",
        )
        idle &= row.get("ActiveState") in ("inactive", "failed")
        idle &= (
            row.get("Job", "") in ("", "0") and row.get("MainPID") == row.get("ControlPID") == "0"
        )
        started[service] = (
            row.get("ExecMainStartTimestampMonotonic", "0"),
            row.get("InvocationID", ""),
        )
        guard = str(services[service])
        ensure(
            (" " + guard + " " in " " + row.get("DropInPaths", "") + " ") == guarded, "protected"
        )
        if guarded:
            path = services[service]
            trusted(path)
            ensure(path.read_bytes() == content(path), "review")
            ensure(
                ["ConditionPathExists", False, True, guard] in conditions(run, service), "protected"
            )
    ensure(started.keys() == services.keys(), "unavailable")
    ensure(initial is None or started == initial, "review")
    return started, idle


def content(path):
    # A negated, non-trigger condition is ANDed with existing conditions. Nothing
    # runs if the manager recalculates a missed activation from LastTriggerUSec.
    return f"[Unit]\nConditionPathExists=!{path}\n".encode()


@contextmanager
def protected(run, timers):
    """Only touch exact service names derived from verified bound timers."""
    if not timers:
        yield lambda: None, lambda read: read()
        return
    trusted(RUNTIME, directory=True)
    services = {}
    for name in timers:
        ensure(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}\.timer", name), "protected")
        service = name.removesuffix(".timer") + ".service"
        services[service] = RUNTIME / (service + ".d") / NAME
    initial, idle = inspect_services(run, services, False)
    ensure(idle, "busy")
    files = []
    created = []
    ready = True

    def begin():
        nonlocal ready
        ready = False

    def settled(read):
        nonlocal ready
        end = time.monotonic() + 4
        while True:
            future = read()
            _, idle = inspect_services(run, services, True, initial)
            if future and idle:
                ready = True
                return future
            ensure(time.monotonic() < end, "review")
            time.sleep(0.1)

    try:
        for path in services.values():
            if not path.parent.exists():
                path.parent.mkdir(mode=0o755)
                created.append(path.parent)
            trusted(path.parent, directory=True)
            ensure(not os.path.lexists(path), "review")
            with path.open("xb") as fh:
                files.append(path)
                fh.write(content(path))
        run("systemctl", "daemon-reload")
        _, idle = inspect_services(run, services, True, initial)
        ensure(idle, "busy")
        yield begin, settled
        ensure(ready, "review")
    finally:
        # A failed rollback retains the runtime guard and the on-disk
        # marker in agreement. Recovery requires operator inspection.
        if files and ready:
            try:
                for path in files:
                    trusted(path)
                    ensure(path.read_bytes() == content(path), "review")
                for path in files:
                    path.unlink()
                for parent in created:
                    if not any(parent.iterdir()):
                        parent.rmdir()
                run("systemctl", "daemon-reload")
                _, idle = inspect_services(run, services, False, initial)
                ensure(idle, "review")
            except Exception:
                raise Rejected("review") from None
