"""Bind the updater once on an existing systemd host. No component service is restarted."""

import argparse
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import stat
import tempfile

from . import schedules, update_agent as agent, update_install as install, updates
from .managed import daily, settings
from .managed.maintenance import encode, ensure
from .managed.settings import trusted

BASE = "cpa-deck-update"
TIMER = schedules.DECK_TIMER
SOCKET = BASE + ".socket"
DEFAULT_TIME = "05:00"
NAMES = (SOCKET, BASE + "@.service", BASE + ".service", TIMER)


def validate_time(value):
    ensure(
        type(value) is str
        and re.fullmatch(schedules.HHMM, value, re.ASCII)
        and int(value[-2:]) % 5 == 0,
        "invalid",
    )
    return value + ":00"


def absolute(value):
    ensure(
        type(value) is str
        and re.fullmatch(r"/[a-zA-Z0-9_+./-]+", value)
        and str(PurePosixPath(value)) == value
        and ".." not in value.split("/"),
        "invalid",
    )
    return value


def units(python, path, managed, clock, zone):
    settings.validate_timezone(zone)
    start = f"{absolute(python)} -I -B -m cpa_deck.update_agent"
    binding = " --binding " + absolute(str(path))
    service = """WorkingDirectory=/
UMask=0077
LimitCORE=0
NoNewPrivileges=yes
KillMode=control-group
TimeoutStopSec=120
"""
    group = "SocketMode=0600" if managed else "SocketMode=0660\nSocketGroup=cpa-deck"
    calendar = f"{validate_time(clock)} {'UTC' if zone == 'Etc/UTC' else zone}"
    return {
        SOCKET: f"""[Unit]
Description=Local CPA Deck update requests

[Socket]
ListenStream={updates.SOCKET.as_posix()}
Accept=yes
SocketUser=root
{group}
MaxConnections=8
RemoveOnStop=yes

[Install]
WantedBy=sockets.target
""",
        BASE + "@.service": f"""[Unit]
Description=CPA Deck update request
CollectMode=inactive-or-failed

[Service]
Type=exec
{service}RuntimeMaxSec=2400
StandardInput=socket
StandardOutput=null
ExecStart={start} serve{binding}
""",
        BASE + ".service": f"""[Unit]
Description=Scheduled CPA Deck update
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
{service}TimeoutStartSec=2400
ExecStart={start} daily{binding}
""",
        TIMER: f"""[Unit]
Description=Check the CPA Deck update policy

[Timer]
OnCalendar=*-*-* {calendar}
Persistent=false
AccuracySec=1s
RandomizedDelaySec=0
Unit={BASE}.service

[Install]
WantedBy=timers.target
""",
    }


def preflight(path, state):
    from .managed.first_install import unused, command

    for item in (path, state, updates.SOCKET):
        unused(item)
    for name in NAMES:
        unused(schedules.SYSTEM / name)
        unused(schedules.SYSTEM / (name + ".d"))
        lookup = name.replace("@.", "@probe.")
        ensure(
            command("systemctl", "show", "-p", "LoadState", "--value", lookup, codes=(0, 4))
            == "not-found",
            "changed",
        )


def publish(path, content, mode):
    """Publish a complete file exclusively. Never replace a local administrator's unit."""
    trusted(path.parent, directory=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        draft = Path(f.name)
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            draft.chmod(mode)
            os.link(draft, path)
        finally:
            draft.unlink(missing_ok=True)


def provision(
    managed,
    clock,
    zone=None,
    *,
    config=None,
    runtime=None,
    hook=None,
    hook_window_sha256=None,
    timers=None,
    path=agent.DEFAULT,
    state=agent.DEFAULT_STATE,
    approve=lambda: True,
    mode="manual",
    owner=None,
):
    path = Path(absolute(path))
    folder = Path(absolute(state))
    config = absolute(
        config or ("/etc/cpa-deck/managed.toml" if managed else "/etc/cpa-deck/deck.toml")
    )
    env = install.ROOT / ("managed-current" if managed else "current")
    python = absolute(runtime or str(env / "bin/python"))
    ensure(os.geteuid() == 0 and (not runtime or hook) and (not timers or managed), "invalid")
    proof = None
    period = ""
    if hook_window_sha256 is not None:
        proof = hook_proof(managed, hook, hook_window_sha256)
    trusted(Path(python).resolve(strict=True))
    trusted(config)
    if managed:
        cfg = settings.load(config)
        zone = schedules.canonical_zone(zone or cfg.site.timezone)
        if timers is None:
            timers = (
                {key: f"cpa-deck-daily-{key}.timer" for key in daily.COMPONENTS}
                if (cfg.features.scheduled_updates and cfg.site.maintenance_times)
                else {}
            )
        if timers:
            ensure(
                cfg.features.scheduled_updates and set(timers) == set(daily.COMPONENTS), "invalid"
            )
            calendar_units = dict(timers)
            if getattr(cfg.site, "price_time", ""):
                from .managed import price_jobs

                price_jobs.verify_service(cfg)
                calendar_units["prices"] = cfg.site.price_unit + ".timer"
            legacy = schedules.actual(calendar_units)
            if mode in ("check", "upgrade"):
                from . import maintenance_window as window

                period = window.policy(cfg)
                ensure(
                    window.fits(period, validate_time(clock), window.reserve(cfg, "deck"))
                    and not (hook and mode == "upgrade" and period and not proof),
                    "invalid",
                )
            ensure(
                legacy["timezone"] == zone
                and (
                    mode in ("manual", "off")
                    or validate_time(clock) not in legacy["times"].values()
                ),
                "invalid",
            )
            jobs = Path(cfg.paths.jobs)
            ensure(not os.path.lexists(jobs / "clocks.pending"), "review")
            jobs.mkdir(mode=0o700, exist_ok=True)
            trusted(jobs, directory=True)
    else:
        zone = schedules.canonical_zone(zone or "Etc/UTC")
        timers = {}
    profiles = dict(
        profile="managed" if managed else "standalone",
        config=config,
        state=str(folder),
        key=secrets.token_hex(32),
        timers={**timers, "deck": TIMER},
    )
    if hook:
        ensure(trusted(absolute(hook)).st_mode & stat.S_IXUSR, "protected")
        profiles["hook"] = hook
        if proof:
            profiles["hookWindow"] = proof
    else:
        ensure(
            Path(config) == Path("/etc/cpa-deck") / ("managed.toml" if managed else "deck.toml"),
            "invalid",
        )
        if managed:
            profiles["webHash"] = install.web_hash(install.WEB)
    if not managed:
        profiles["owner"] = agent.current_owner(config, python)
    rendered = units(python, path, managed, clock, zone)
    ensure(mode in ("off", "manual", "check", "upgrade") and (mode != "off" or timers), "invalid")
    initial = {}
    if mode == "off":
        initial = dict(clockOnly=True)
    if mode in ("check", "upgrade"):
        ensure(owner, "forbidden")
        if managed:
            from .managed import portal_admin_roster as roster
            import json

            raw, accounts = roster.read_roster()
            actor = roster.owner_member_id(json.loads(raw))
            ensure(set(accounts) == {owner} and accounts[owner]["memberId"] == actor, "forbidden")
        else:
            actor = profiles["owner"]
            ensure(actor == updates.identity(owner), "forbidden")
        initial = dict(mode=mode, grant=actor)
        if mode == "upgrade" and proof and timers and period:
            initial["guardedHook"] = proof["sha256"]
    preflight(path, folder)
    for parent in (path.parent, folder.parent, schedules.SYSTEM, updates.SOCKET.parent):
        trusted(parent, directory=True)
    ensure(path != folder and path not in (schedules.SYSTEM / name for name in rendered), "invalid")
    ensure(approve(), "forbidden")
    automatic = mode in ("check", "upgrade")
    enabled = (SOCKET, TIMER) if automatic else (SOCKET,)
    files = [(path, encode(profiles), 0o600), (folder / "state.json", encode(initial), 0o600)]
    files.extend((schedules.SYSTEM / name, body.encode(), 0o644) for name, body in rendered.items())
    written = []
    start_attempted = False
    folder.mkdir(mode=0o700)
    try:
        for dest, content, permissions in files:
            publish(dest, content, permissions)
            written.append((dest, content))
            schedules.sync(dest.parent)
        install.run("systemctl", "daemon-reload")
        ensure(approve(), "forbidden")
        start_attempted = True
        install.run("systemctl", "enable", "--now", *enabled)
        ensure(updates.SOCKET.is_socket(), "unavailable")
        final = schedules.actual(profiles["timers"])
        ensure(
            final["times"]["deck"] == validate_time(clock)
            and final["timezone"] == zone
            and final["deckActive"] == automatic,
            "changed",
        )
    except Exception:
        # Only unwind our own unchanged files. Never unlink a newer configuration
        # or a receipt from an updater that accepted work during activation.
        if start_attempted:
            install.run("systemctl", "disable", "--now", *enabled)
        ensure(set(folder.iterdir()) <= {folder / "state.json"}, "review")
        for dest, content in written:
            trusted(dest)
            ensure(dest.read_bytes() == content, "review")
        for dest, _ in reversed(written):
            dest.unlink()
            schedules.sync(dest.parent)
        folder.rmdir()
        install.run("systemctl", "daemon-reload")
        raise


def hook_proof(managed, hook, checksum):
    ensure(managed and hook, "invalid")
    proof = dict(schema=2, sha256=checksum)
    ensure(
        install.window_capable(dict(hook=absolute(hook), hookWindow=proof)), "window_unsupported"
    )
    return proof


def bind_hook_window(path, checksum):
    """Pin a verified external protocol while disarmed. None withdraws the pin."""
    ensure(os.getuid() == os.geteuid() == 0, "forbidden")
    path = Path(absolute(str(path)))
    original = agent.read_binding(path)
    ensure(
        original["profile"] == "managed"
        and original.get("hook")
        and original["timers"].get("deck") == TIMER,
        "incompatible",
    )
    folder = Path(original["state"])
    with agent.exclusive(folder):
        ensure(agent.read_binding(path) == original, "changed")
        cfg = settings.load(original["config"])
        updater = agent.Agent(path, original, cfg)
        state = agent.read(updater.file)
        ensure(
            not state.get("mode")
            and not state.get("grant")
            and not state.get("review")
            and state.get("job", {}).get("status") not in ("running", "queued", "interrupted")
            and not os.path.lexists(updater.clocks / "clocks.pending"),
            "review",
        )
        changed = dict(original)
        if checksum is None:
            changed.pop("hookWindow", None)
        else:
            changed["hookWindow"] = hook_proof(True, original["hook"], checksum)
        ensure(not schedules.actual({"deck": TIMER})["deckActive"], "changed")
        ensure(agent.read_binding(path) == original and updater.state() == state, "changed")
        if changed != original:
            schedules.atomic(path, encode(changed))
        ensure(agent.read_binding(path) == changed, "review")


def rebind_config(path, previous, replacement):
    """Root-only utility for an external activator holding the deployment locks.

    The reverse call restores the prior pointer. The operator must retain both
    versioned configs until the service and its rollback have been checked.
    """
    ensure(os.geteuid() == 0, "forbidden")
    path = Path(absolute(str(path)))
    previous = absolute(str(previous))
    replacement = absolute(str(replacement))
    original = agent.read(path)
    ensure(
        original.get("hook")
        and original["profile"] == "managed"
        and original["config"] == previous
        and previous != replacement,
        "changed",
    )
    old, new = settings.load(previous), settings.load(replacement)
    for group, keys in (
        ("site", ("portal_host", "issuer", "audience", "unit", "port", "portal_port")),
        ("paths", ("roster", "registry", "jobs", "database", "maintenance_lock", "price_lock")),
    ):
        ensure(
            all(
                getattr(getattr(old, group), key) == getattr(getattr(new, group), key)
                for key in keys
            ),
            "incompatible",
        )
    changed = dict(original, config=replacement)
    ensure(agent.read(path) == original, "changed")
    schedules.atomic(path, encode(changed))
    ensure(agent.read(path) == changed, "review")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--managed", action="store_true")
    parser.add_argument("--time", default=DEFAULT_TIME)
    parser.add_argument("--timezone")
    parser.add_argument("--config")
    parser.add_argument("--runtime", help="Stable Python executable for a custom deployment")
    parser.add_argument("--hook", help="Root-controlled custom activation program")
    parser.add_argument("--hook-window-sha256", help="Pin a verified schema 2 activator")
    parser.add_argument("--binding", default=agent.DEFAULT)
    parser.add_argument("--state", default=agent.DEFAULT_STATE)
    for name in daily.COMPONENTS:
        parser.add_argument("--" + name + "-timer")
    args = parser.parse_args()
    timers = {key: v for key in daily.COMPONENTS if (v := getattr(args, key + "_timer"))}
    try:
        provision(
            args.managed,
            args.time,
            args.timezone,
            config=args.config,
            runtime=args.runtime,
            path=args.binding,
            state=args.state,
            hook=args.hook,
            hook_window_sha256=args.hook_window_sha256,
            timers=timers or None,
        )
    except Exception:
        print("Binding failed. Review configuration, timers and unit ownership before retrying.")
        return 1
    print("Updater ready. Automatic checks and upgrades remain off until confirmed in Deck.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
