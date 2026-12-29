"""Root-owned, socket-activated updater. Runs outside the service being replaced."""

import argparse
from contextlib import contextmanager, nullcontext
from datetime import date, datetime
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import stat
import sys
import time
from zoneinfo import ZoneInfo

from . import __version__, release_feed as feed, schedules, update_install as install, updates
from . import maintenance_window as window
from .managed import daily, maintenance as m, settings
from .managed.daily import acquire
from .managed.maintenance import Rejected, encode, ensure
from .managed.recovery import walk
from .managed.settings import trusted

DEFAULT = "/etc/cpa-deck/update-agent.json"
ACTIONS = (
    "check",
    "upgrade",
    "enable_manual",
    "enable_check",
    "enable_daily",
    "disable_daily",
    "schedule",
)
POLICIES = {"enable_check": "check", "enable_daily": "upgrade", "disable_daily": ""}
HEX = r"[0-9a-f]{64}"
DEFAULT_STATE = "/var/lib/cpa-deck-updater"


def read(path):
    ensure(trusted(path, private=True).st_size <= 65536, "review")
    value = json.loads(path.read_bytes(), object_pairs_hook=m.unique)
    ensure(type(value) is dict, "review")
    return value


def owner(config):
    # The web user's database is always opened as that user, never as root.
    import sqlite3
    from contextlib import closing
    from .config import load
    from .state import owner_address

    path = load(config).state / "deck.sqlite3"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        return updates.identity(owner_address(db))


def current_owner(config, python=None):
    output = (
        install.run(
            "runuser",
            "-u",
            "cpa-deck",
            "--",
            python or sys.executable,
            "-I",
            "-B",
            "-m",
            "cpa_deck.update_agent",
            "owner",
            "--config",
            config,
            timeout=6,
        )
        .decode()
        .strip()
    )
    ensure(re.fullmatch(HEX, output), "forbidden")
    return output


def authorized(binding, cfg, actor, assertion=None):
    """Verify Access independently on confirmation, then re-read grants at each boundary."""
    try:
        if binding["profile"] == "managed":
            if assertion is not None:
                from .managed.portal_auth import PortalAuth

                user = PortalAuth(cfg.site.issuer, cfg.site.audience, cfg.paths.roster).principal(
                    assertion
                )
                ensure(
                    user
                    and user["memberId"] == actor
                    and user["globalAdmin"] is True
                    and user["enabled"] is True
                )
            ensure(settings.load(cfg.source) == cfg and m.allowed(actor))
        else:
            if assertion is not None:
                from .auth import Access

                address = Access(cfg).verify(assertion)
                ensure(updates.identity(address) == actor)
            ensure(binding["owner"] == actor == current_owner(binding["config"]))
    except Exception:
        raise Rejected("forbidden") from None


def reason(exc):
    if isinstance(exc, Rejected) and str(exc) in (*m.REASONS, "invalid", "restored"):
        return str(exc)
    if isinstance(exc, feed.ReleaseError):
        return "incompatible"
    return "failed"


@contextmanager
def exclusive(folder):
    import fcntl

    with (folder / "updater.lock").open("ab") as fp:
        try:
            fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Rejected("busy") from None
        yield


def held(folder):
    try:
        with exclusive(folder):
            return False
    except Rejected:
        return True


@contextmanager
def preparing(folder, job_id):
    """Discard only this attempt's incomplete download before handing it to an installer."""
    ensure(re.fullmatch(r"[0-9a-f]{32}", job_id), "invalid")
    target = folder / job_id
    target.mkdir(mode=0o700)
    created = target.lstat()
    try:
        yield target
    except Exception:
        try:
            ensure(os.path.samestat(created, target.lstat()), "review")
            shutil.rmtree(target)
        except OSError:
            raise Rejected("review") from None
        raise


def download_identity(folder):
    """An external installer may use the handoff directory for recovery material."""
    ensure(stat.S_ISDIR(folder.lstat().st_mode) and not folder.is_mount(), "review")

    # Compare the exact inventory including inode, size and write time. No
    # point-in-time backup, changed tree or replaced directory may be pruned.
    def identity(path):
        info = path.lstat()
        return (
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mode,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )

    return identity(folder), {p: identity(p) for p, _ in walk(folder)}


def parse_request(data):
    ensure(type(data) is dict, "invalid")
    phase, action = data.get("phase"), data.get("action")
    expected = {"action", "component", "scope", "expected", "phase"}
    if action == "schedule":
        expected.add("timing")
    if phase == "apply":
        expected.add("ticket")
    ensure(
        phase in ("preview", "apply")
        and set(data) == expected
        and action in ACTIONS
        and data["component"] == "deck"
        and data["scope"] == "all"
        and type(data["expected"]) is str
        and re.fullmatch(HEX, data["expected"]),
        "invalid",
    )
    return {key: data[key] for key in expected - {"phase", "ticket"}}


def day_number(now, zone):
    return (datetime.fromtimestamp(now, ZoneInfo(zone)).date() - date(1970, 1, 1)).days


def prior_scheduled_success(state, last):
    """Keep the previous confirmed run distinct from pending work and manual checks."""
    if last.get("status") not in ("running", "failed", "interrupted", "skipped"):
        return None
    before = last.get("created") or last.get("updated")
    if type(before) is not int or not 0 < before <= time.time():
        return None
    history = state.get("history")
    jobs = history[-12:] if isinstance(history, list) else []
    # A midnight skip can leave the previous successful operation in job.
    jobs.append(state.get("job"))
    # A new scheduled job does not replace the last receipt until it finishes.
    # That receipt can outlive the bounded history of manual operations.
    receipt = state.get("scheduled")
    if isinstance(receipt, dict) and receipt is not last:
        jobs.append({"scheduled": True, **receipt})
    latest = None
    for job in jobs:
        if not isinstance(job, dict) or job.get("scheduled") is not True:
            continue
        if last.get("id") and last["id"] == job.get("id"):
            continue
        start, end = job.get("created"), job.get("updated")
        result, action = job.get("result"), job.get("action")
        if (
            job.get("component") == "deck"
            and job.get("scope") == "all"
            and job.get("status") == "succeeded"
            and not job.get("reason")
            and action in ("check", "upgrade")
            and result in ("unchanged", "available" if action == "check" else "updated")
            and type(start) is int
            and type(end) is int
            and 0 < start <= end < before
            and (not latest or end > latest["at"])
        ):
            latest = dict(at=end, result=result)
    return latest


class Agent:
    def __init__(self, path, binding, cfg):
        self.path, self.binding, self.cfg = path, binding, cfg
        self.managed = binding["profile"] == "managed"
        self.folder = Path(binding["state"])
        self.clocks = (
            Path(cfg.paths.jobs)
            if self.managed and set(binding["timers"]) == set(schedules.COMPONENTS)
            else self.folder
        )
        self.timers = dict(binding["timers"])
        self.split = self.managed and set(self.timers) == set(schedules.COMPONENTS)
        if self.split and getattr(cfg.site, "price_time", ""):
            self.timers["prices"] = cfg.site.price_unit + ".timer"
        self.file = self.folder / "state.json"
        self.config_hash = sha256(Path(binding["config"]).read_bytes()).hexdigest()

    def state(self):
        return read(self.file) if os.path.lexists(self.file) else {}

    def persist(self, state):
        schedules.atomic(self.file, encode(state))

    def authorize(self, actor, token=None):
        ensure(
            read(self.path) == self.binding
            and sha256(Path(self.binding["config"]).read_bytes()).hexdigest() == self.config_hash,
            "changed",
        )
        authorized(self.binding, self.cfg, actor, token)

    def set_mode(self, state, actor, action, clock, *, source="web"):
        """Apply one confirmed policy. A timer alone never authorizes installation."""
        mode = POLICIES[action]
        was_active = bool(state.get("mode") and clock and clock["deckActive"])
        if not mode:
            state.update(mode="", grant="")
            state.pop("grantSource", None)
            state.pop("guardedHook", None)
            self.persist(state)
        else:
            ensure(clock and not schedules.conflicts(clock), "clock_conflict")
            ensure(
                window.fits(
                    clock.get("window", ""),
                    clock["times"]["deck"],
                    clock.get("reserve", {}).get("deck", 1),
                ),
                "clock_window",
            )
            if mode == "upgrade" and clock.get("window"):
                ensure(install.window_capable(self.binding), "window_unsupported")
        schedules.set_deck_timer(self.timers, clock, bool(mode))
        if mode:
            if not was_active:
                state["enabledAt"] = int(time.time())
            state.update(mode=mode, grant=actor, grantSource=source)
            if mode == "upgrade" and clock.get("window") and self.binding.get("hook"):
                state["guardedHook"] = self.binding["hookWindow"]["sha256"]
            else:
                state.pop("guardedHook", None)

    def hook_allowed(self, state, period):
        """A guarded grant can never silently fall back to a legacy installer."""
        if "guardedHook" in state:
            return bool(
                period
                and self.binding.get("hook")
                and install.window_capable(self.binding)
                and self.binding["hookWindow"]["sha256"] == state["guardedHook"]
            )
        if state.get("mode") == "upgrade" and period and self.binding.get("hook"):
            return False
        return not period or install.window_capable(self.binding)

    def locks(self):
        return daily.exclusive(self.cfg) if self.managed else nullcontext()

    def effective(self):
        ensure(not os.path.lexists(self.clocks / "clocks.pending"), "review")
        if "prices" in self.timers:
            from .managed import price_jobs

            price_jobs.verify_service(self.cfg)
        clock = schedules.actual(self.timers)
        if self.split:
            from .managed import pool_registry

            zone, saved = schedules.managed_clock(self.cfg)
            ensure(
                schedules.canonical_zone(zone) == clock["timezone"]
                and all(clock["times"].get(k) == v for k, v in saved.items()),
                "changed",
            )
            count = len(pool_registry.active_pools())
            active = {key[0] for key, rule in daily.rules(self.cfg).items() if daily.active(rule)}
            if "prices" in self.timers and price_jobs.enabled(self.cfg):
                active.add("prices")
            active.add("deck")
            clock.update(
                window=window.policy(self.cfg),
                reserve={k: window.reserve(self.cfg, k, count) for k in active},
            )
        return clock

    def view(self, state, *, locked=False):
        previous = state.get("job")
        job = m.public_job(previous)
        running = job and job["status"] == "running"
        if running:
            job.pop("result", None)
            if not locked and not held(self.folder):
                job.update(status="interrupted", reason="review")
        problem = ""
        try:
            # Progress reads only need the durable receipt during long activations.
            clock = None if running else self.effective()
        except Exception:
            clock = None
            problem = "schedule_unavailable"
        mode = state.get("mode", "")
        # A service stopped outside Deck must not look like an active upgrade policy.
        # Keep the stored grant intact until an administrator confirms a change.
        drift = clock is not None and clock["deckActive"] != bool(mode)
        effective_mode = "" if drift or problem else mode
        if drift:
            problem = "timer_mismatch"
        release = state.get("release")
        candidate = ""
        checked = state.get("checked", 0)
        if release and 0 <= time.time() - checked <= 86400:
            new, current = feed.version(release["version"]), feed.version(__version__)
            if new > current:
                if new[0] == current[0]:
                    candidate = release["version"]
                else:
                    problem = "candidate_incompatible"
        enabled = ["check"]
        if candidate and not state.get("review"):
            enabled.append("upgrade")
        blockers = []
        if clock and not state.get("review"):
            if schedules.conflicts(clock):
                blockers.append("clock_conflict")
            if not window.fits(
                clock.get("window", ""),
                clock["times"]["deck"],
                clock.get("reserve", {}).get("deck", 1),
            ):
                blockers.append("window" if clock["deckActive"] else "clock_window")
            can_check = not blockers
            if not self.hook_allowed(state, clock.get("window")):
                blockers.append("window_unsupported")
            if blockers:
                problem = problem or blockers[0]
            elif effective_mode != "upgrade":
                enabled.append("enable_daily")
            if can_check and effective_mode != "check":
                enabled.append("enable_check")
            enabled.append("schedule")
        if mode or drift:
            enabled.append("disable_daily")
        if state.get("clockOnly"):
            enabled = ["enable_manual"] + (["schedule"] if clock else [])
            problem = "disabled"
        if running:
            enabled = []
            if job["status"] == "interrupted":
                problem = "review"
        if state.get("review"):
            problem = "review"
            enabled = []
        if problem == "review":
            effective_mode = ""
        times = clock and {
            k: clock[k]
            for k in ("timezone", "times", "deckActive", "window", "reserve")
            if k in clock
        }
        expected = feed.fingerprint(
            [__version__, self.binding, self.config_hash, state, times, candidate, blockers]
        )
        last = state.get("scheduled", {})
        # Project the in-flight attempt only when it is explicitly scheduled.
        # Do not copy a result or version from yesterday or write a receipt here.
        if (
            running
            and previous.get("scheduled") is True
            and job.get("component") == "deck"
            and job.get("scope") == "all"
            and job.get("action") in ("check", "upgrade")
        ):
            last = job
        row = dict(
            component="deck",
            scope="all",
            current=__version__,
            candidate=candidate,
            actions=enabled,
            expected=expected,
            checked=checked,
            automatic=True,
            reason=problem,
            healthy=problem != "review",
            daily=dict(
                updates=effective_mode == "upgrade",
                checkOnly=effective_mode == "check",
                blockers=blockers,
                enabledAt=state.get("enabledAt", 0) if effective_mode else 0,
                status=last.get("result") or last.get("status", ""),
                startedAt=last.get("created", 0),
                updated=last.get("updated", 0),
                reason=last.get("reason", ""),
                at=clock["times"]["deck"] if clock else "",
                timezone=clock["timezone"] if clock else "",
                expected=expected,
                revoke=expected,
            ),
        )
        if previous_success := prior_scheduled_success(state, last):
            row["daily"]["lastSuccess"] = previous_success
        run_version = last.get("runVersion")
        if run_version:
            try:
                feed.version(run_version)
            except feed.ReleaseError:
                pass
            else:
                row["daily"]["runVersion"] = run_version
        return dict(ok=True, item=row, schedule=clock, job=job)

    def ticket(self, actor, request, prefix):
        return hmac.digest(
            bytes.fromhex(self.binding["key"]), encode([actor, request, prefix]), "sha256"
        ).hex()

    def operation(self, state, actor, action, job_id, **extra):
        now = int(time.time())
        if old := state.get("job"):
            state["history"] = [*state.get("history", [])[-11:], old]
        state["job"] = dict(
            id=job_id,
            component="deck",
            scope="all",
            action=action,
            actor=actor,
            created=now,
            updated=now,
            status="running",
            reason="",
            **extra,
        )
        self.persist(state)

    def finish(self, state, error=""):
        job = state["job"]
        job.update(
            status="skipped"
            if (error == "window" or (error == "busy" and job.get("notStarted")))
            and not job.get("activation")
            else "failed"
            if error
            else "succeeded",
            updated=int(time.time()),
            reason=error,
        )
        if error:
            job.pop("result", None)
        if job.get("scheduled"):
            # The next process can run a different version from the one that
            # actually performed the scheduled check.
            state["scheduled"] = dict(m.public_job(job), runVersion=__version__)
        revoked = job.get("scheduled") and error == "forbidden"
        if error and (job.get("activation") or (error == "review" and job["action"] == "upgrade")):
            state["review"] = True
        if revoked or state.get("review"):
            state.update(mode="", grant="")
            state.pop("grantSource", None)
            state.pop("guardedHook", None)
        if revoked:
            state.pop("release", None)
        self.persist(state)
        if revoked:
            # Withdraw authority first. A failed timer stop is visible as a mismatch,
            # and even a later role restoration cannot silently restart this grant.
            try:
                schedules.set_deck_timer(self.timers, None, False)
            except Exception:
                print("Deck grant withdrawn. Check the local update timer.", file=sys.stderr)
        return not error or job["status"] == "skipped"

    def execute(self, state, actor, action, scheduled=False, reply=None):
        # The receipt is durable before the HTTP response. A lost client never resubmits work.
        job = state["job"]
        announced = False

        def verify():
            self.authorize(actor)
            if scheduled and state.get("grantSource") == "local-root":
                from .managed import owner_policy

                ensure(self.managed, "forbidden")
                owner_policy.verify_owner(self.cfg, actor)

        try:
            with acquire(self.locks, scheduled):
                verify()
                if reply:
                    reply(202, dict(ok=True, job=m.public_job(job)))
                    announced = True
                deadline = window.guard(self.cfg, "deck") if scheduled else None
                if scheduled and action == "upgrade":
                    ensure(self.hook_allowed(state, deadline), "window_unsupported")
                if action == "check" or scheduled:
                    state.pop("release", None)
                    release = feed.latest("deck")
                    verify()
                    state.update(release=release, checked=int(time.time()))
                    current, new = feed.version(__version__), feed.version(release["version"])
                    if action == "check" or new <= current:
                        job["result"] = "available" if new > current else "unchanged"
                        return self.finish(state)
                    ensure(new[0] == current[0], "candidate_incompatible")
                ensure(not state.get("review"), "review")
                release = state["release"]
                with preparing(self.folder, job["id"]) as target:
                    prepared = install.fetch(release, target, self.managed)
                    verify()
                    hook = self.binding.get("hook")
                    if self.managed:
                        from .managed import lifecycle

                        lifecycle.idle()
                    if scheduled:
                        ensure(window.guard(self.cfg, "deck") == deadline, "changed")
                        if hook and deadline is not None:
                            ensure(install.window_capable(self.binding), "window_unsupported")
                            downloads = download_identity(target)
                            job["switchBy"] = deadline
                # From this point the directory may contain a backup or a live
                # handoff. Preserve it even if activation cannot be confirmed.
                job.update(
                    activation=True, version=release["version"], digest=feed.fingerprint(release)
                )
                self.persist(state)
                if not hook:

                    def before_stop():
                        # Staging can take minutes. Never borrow a later window,
                        # even if the clock jumped or the local plan changed.
                        ensure(window.guard(self.cfg, "deck") == deadline, "window")

                    binding = dict(self.binding)
                    if "webHash" in state:
                        binding["webHash"] = state["webHash"]
                    updated = install.builtin(
                        binding,
                        self.cfg,
                        target,
                        prepared,
                        release,
                        verify,
                        **({"before_stop": before_stop} if scheduled and self.managed else {}),
                    )
                    if updated:
                        state["webHash"] = updated
            if hook:
                # An external switcher must own its locks, recheck idleness and verify rollback.
                verify()
                if deadline is None:
                    install.external(hook, target, release, job["id"])
                else:
                    skipped = install.external(
                        hook,
                        target,
                        release,
                        job["id"],
                        switch_by=deadline,
                        proof=self.binding.get("hookWindow"),
                    )
                    if skipped:
                        ensure(skipped in ("busy", "window"), "review")
                        ensure(download_identity(target) == downloads, "review")
                        shutil.rmtree(target)
                        job.pop("activation")
                        job["notStarted"] = True
                        return self.finish(state, skipped)
            state.pop("release", None)
            job["result"] = "updated"
            return self.finish(state)
        except Exception as exc:
            issue = reason(exc)
            if scheduled and issue == "busy" and not job.get("activation"):
                # The updater lock is held and this exact attempt was never handed off.
                job["notStarted"] = True
            if action == "upgrade" and not job.get("activation"):
                state.pop("release", None)
            completed = self.finish(state, issue)
            if reply and not announced:
                reply(403 if issue == "forbidden" else 409, dict(ok=False, error=issue))
            return completed

    def call(self, actor, data, token, reply):
        if data is None:
            reply(200, self.view(self.state()))
            return True
        request = parse_request(data)
        action = request["action"]
        with exclusive(self.folder):
            state = self.state()
            previous = state.get("job", {})
            self.authorize(actor, token if data["phase"] == "apply" else None)
            if data["phase"] == "apply":
                ticket = data["ticket"]
                ensure(
                    type(ticket) is str
                    and re.fullmatch(r"[0-9]{10}\.[a-f0-9]{32}\.[a-f0-9]{64}", ticket),
                    "invalid",
                )
                stamp, job_id, signature = ticket.split(".")
                ensure(
                    0 <= time.time() - int(stamp) <= 120
                    and hmac.compare_digest(
                        self.ticket(actor, request, stamp + "." + job_id), signature
                    ),
                    "changed",
                )
                if previous.get("id") == job_id:
                    reply(200, dict(ok=True, job=m.public_job(previous)))
                    return True
            ensure(previous.get("status") != "running", "review")
            view = self.view(state, locked=True)
            ensure(
                request["expected"] == view["item"]["expected"]
                and action in view["item"]["actions"],
                "changed",
            )
            if action == "schedule":
                desired = schedules.validate(request["timing"], view["schedule"])
                window.verify_change(self.cfg, view["schedule"], desired)
                ensure(
                    state.get("mode") != "upgrade"
                    or self.hook_allowed(state, desired.get("window")),
                    "window_unsupported",
                )
            if data["phase"] == "preview":
                job_id = secrets.token_hex(16)
                prefix = f"{int(time.time())}.{job_id}"
                reply(
                    200,
                    dict(
                        **view,
                        jobId=job_id,
                        ticket=prefix + "." + self.ticket(actor, request, prefix),
                    ),
                )
                return True
            self.operation(state, actor, action, job_id)
            if action in ("check", "upgrade"):
                return self.execute(state, actor, action, reply=reply)
            try:
                if action == "schedule":
                    with self.locks():
                        self.authorize(actor)
                        current = self.effective()
                        ensure(
                            all(
                                current.get(k) == view["schedule"].get(k)
                                for k in ("times", "deckActive", "timezone", "window", "reserve")
                            ),
                            "changed",
                        )
                        window.verify_change(self.cfg, current, desired)
                        ensure(
                            state.get("mode") != "upgrade"
                            or self.hook_allowed(state, desired.get("window")),
                            "window_unsupported",
                        )
                        applied = schedules.apply(self.timers, self.clocks, current, desired)
                else:
                    self.authorize(actor)
                    if action == "enable_manual":
                        state.pop("clockOnly", None)
                    else:
                        self.set_mode(state, actor, action, view["schedule"])
                self.finish(state)
            except Exception as exc:
                self.finish(state, reason(exc))
                raise
            response = dict(ok=True, job=m.public_job(state["job"]))
            if action == "schedule" and isinstance(applied, dict):
                response["displayTimeZone"] = applied["timezone"]
            reply(200, response)
            return True

    def scheduled(self):
        started = int(time.time())
        with acquire(lambda: exclusive(self.folder), True):
            state = self.state()
            ensure(state.get("job", {}).get("status") != "running", "review")
            mode = state.get("mode", "")
            if not mode:
                return True
            ensure(not state.get("review") and mode in ("check", "upgrade"), "review")
            timers = self.effective()
            ensure(timers["deckActive"] and not schedules.conflicts(timers), "changed")
            zone = timers["timezone"]
            now = int(time.time())
            day = day_number(now, zone)
            if schedules.claimed_today(state, day, zone):
                return state.get("scheduled", {}).get("status") != "failed"
            if day_number(started, zone) != day:
                if not schedules.claimed_today(state, day_number(started, zone), zone):
                    state["scheduled"] = dict(status="skipped", reason="day_changed", updated=now)
                    self.persist(state)
                return True
            actor = state["grant"]
            state.update(day=day, claimedAt=now)
            self.operation(state, actor, mode, secrets.token_hex(16), scheduled=True)
            return self.execute(state, actor, mode, scheduled=True)


def read_binding(path):
    binding = read(path)
    ensure(
        binding["profile"] in ("managed", "standalone") and re.fullmatch(HEX, binding["key"]),
        "invalid",
    )
    trusted(binding["state"], private=True, directory=True)
    config = binding["config"]
    trusted(config)
    return binding


def load(path):
    binding = read_binding(path)
    config = binding["config"]
    if binding["profile"] == "managed":
        cfg = settings.load(config)
        settings.activate(cfg)
    else:
        from .config import load as config_load

        cfg = config_load(config)
    return Agent(path, binding, cfg)


def serve(agent, sock):
    answered = False

    def reply(code, body):
        nonlocal answered
        if answered:
            return
        answered = True
        try:
            sock.sendall(encode(dict(code=code, body=body)) + b"\n")
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    try:
        import pwd

        sock.settimeout(8)
        uid = 0 if agent.managed else pwd.getpwnam("cpa-deck").pw_uid
        ensure(updates.peer(sock) == uid, "forbidden")
        request = updates.receive(sock)
        ensure(request.get("version") == __version__, "changed")
        ensure(
            set(request) == {"profile", "actor", "data", "assertion", "version"}
            and request["profile"] == agent.binding["profile"]
            and type(request["actor"]) is str
            and type(request["assertion"]) is str,
            "forbidden",
        )
        return agent.call(request["actor"], request["data"], request["assertion"], reply)
    except Exception as exc:
        code = reason(exc)
        reply(
            {"forbidden": 403, "invalid": 400, "failed": 503}.get(code, 409),
            dict(ok=False, error=code),
        )
        return not answered or code in ("invalid", "forbidden", "changed", "busy")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("serve", "daily", "owner"))
    parser.add_argument("--binding", type=Path, default=Path(DEFAULT))
    parser.add_argument("--config")
    args = parser.parse_args()
    try:
        if args.action == "owner":
            ensure(os.geteuid() != 0, "forbidden")
            print(owner(args.config))
            return 0
        ensure(os.geteuid() == 0, "forbidden")
        os.umask(0o077)
        agent = load(args.binding)
        if args.action == "serve":
            with socket.socket(fileno=0) as sock:
                ok = serve(agent, sock)
        else:
            ok = agent.scheduled()
        return 0 if ok else 1
    except Exception:
        print("Deck updater failed. Review the protected local receipt.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
