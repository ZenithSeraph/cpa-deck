"""Local owner enrollment for an existing split schedule. No web session or job dispatch."""

from contextlib import ExitStack
from hashlib import sha256
import hmac
import os
from pathlib import Path
import re
import secrets
import time

from .. import __version__, maintenance_window as window, schedules, update_agent, update_setup
from . import daily, maintenance as m, owner_policy, price_jobs, settings
from .maintenance import Rejected, encode, ensure


def request(phase, data):
    ensure(phase in ("preview", "apply") and type(data) is dict, "invalid")
    required = {"schema", "ownerMemberId"}
    if phase == "apply":
        required.add("ticket")
    ensure(
        required < set(data) <= required | {"timing", "prices", "deck"}
        and type(data["schema"]) is int
        and data["schema"] == 1
        and isinstance(data["ownerMemberId"], str)
        and re.fullmatch(r"member-[a-f0-9]{32}", data["ownerMemberId"])
        and ("prices" not in data or type(data["prices"]) is bool),
        "invalid",
    )
    if "deck" in data:
        option = data["deck"]
        ensure(set(data) == required | {"deck"} and type(option) is dict, "invalid")
        if set(option) == {"at"}:
            update_setup.validate_time(option["at"])
        else:
            ensure(
                set(option) == {"mode"} and option["mode"] in ("manual", "check", "upgrade"),
                "invalid",
            )
    if "timing" in data:
        timing = data["timing"]
        ensure(
            type(timing) is dict
            and set(timing) in ({"timezone", "times"}, {"timezone", "times", "window"})
            and type(timing["times"]) is dict
            and "deck" not in timing["times"],
            "invalid",
        )
    return {key: val for key, val in data.items() if key != "ticket"}


def operator(cfg, binding):
    """Use the already activated config, never call settings.activate a second time."""
    path = Path(binding)
    record = update_agent.read_binding(path)
    ensure(
        record["profile"] == "managed"
        and record["config"] == cfg.source
        and set(record["timers"]) == set(schedules.COMPONENTS)
        and record["timers"]["deck"] == schedules.DECK_TIMER,
        "incompatible",
    )
    return update_agent.Agent(path, record, cfg)


def check_clock(agent, actual, expected):
    keys = ("times", "timezone", "deckActive")
    ensure(all(actual[k] == expected[k] for k in keys), "changed")
    active = [k for k in agent.timers if k != "deck" or actual["deckActive"]]
    ensure(schedules.verified_future(actual, active), "review")
    ensure(all(actual["nextAt"][k] > time.time() + 60 for k in active), "busy")


def propose(agent, data, state, rows, prices):
    cfg = agent.cfg
    before = bool(prices.get("grant"))
    enable = data.get("prices", before)
    if "prices" in data:
        ensure(price_jobs.configured(cfg), "unavailable")
    # The owner can withdraw a price grant even when a timer is unavailable.
    if "timing" not in data and "deck" not in data and not enable:
        return {}, {}, before != enable
    current = agent.effective()
    tz, clocks = schedules.managed_clock(cfg)
    check_clock(
        agent,
        current,
        dict(
            times={**current["times"], **clocks},
            timezone=schedules.canonical_zone(tz),
            deckActive=bool(state.get("mode")),
        ),
    )
    draft = data.get("timing", dict(timezone=current["timezone"], times={}))
    if "deck" in data:
        draft = dict(timezone=current["timezone"], times={"deck": data["deck"]["at"]})
    ensure(
        schedules.canonical_zone(draft["timezone"]) == current["timezone"]
        and draft["times"].keys() <= current["times"].keys(),
        "invalid",
    )
    reserve = dict(current["reserve"])
    if enable:
        ensure(rows and "prices" in agent.timers, "unavailable")
        if before:
            grant = prices["grant"]
            price_jobs.verify_grant(cfg, rows, grant, grant["actor"])
        reserve["prices"] = window.reserve(cfg, "prices")
    else:
        reserve.pop("prices", None)
    desired = schedules.validate(
        dict(draft, times={**current["times"], **draft["times"]}),
        dict(current, reserve=reserve),
        allow_unchanged=True,
    )
    window.verify_change(cfg, {}, desired)
    ensure(
        state.get("mode") != "upgrade" or agent.hook_allowed(state, desired["window"]),
        "window_unsupported",
    )
    return current, desired, before != enable


def ticket(agent, actor, digest, value=None):
    now = int(time.time())
    if value is None:
        prefix = f"{now}." + secrets.token_hex(16)
        return prefix + "." + agent.ticket(actor, ["owner-schedule", digest], prefix), now + 120
    ensure(
        isinstance(value, str) and re.fullmatch(r"[0-9]{10}\.[a-f0-9]{32}\.[a-f0-9]{64}", value),
        "invalid",
    )
    stamp, nonce, mac = value.split(".")
    expected = agent.ticket(actor, ["owner-schedule", digest], stamp + "." + nonce)
    ensure(0 <= now - int(stamp) <= 120 and hmac.compare_digest(mac, expected), "changed")
    return nonce


def deck_policy(agent, state, phase, payload, data, context):
    """One policy decision. Retiming, installing and checking are separate operations."""
    actor = data["ownerMemberId"]
    target = data["deck"]["mode"]
    action = {"manual": "disable_daily", "check": "enable_check", "upgrade": "enable_daily"}[target]
    agent.authorize(actor)
    view = agent.view(state, locked=True)
    row, clock = view["item"], view["schedule"]
    previous = state.get("mode") or "manual"
    changed = target != previous or bool(clock and clock["deckActive"] != (target != "manual"))
    ensure(not state.get("clockOnly"), "disabled")
    if target != "manual":
        ensure(clock, "unavailable")
        check_clock(agent, clock, clock)
        ensure(not schedules.conflicts(clock), "clock_conflict")
        ensure(
            window.fits(clock["window"], clock["times"]["deck"], clock["reserve"]["deck"]),
            "clock_window",
        )
        if target == "upgrade":
            ensure(agent.hook_allowed(state, clock["window"]), "window_unsupported")
    ensure(not changed or action in row["actions"], "changed")
    digest = sha256(encode([data, context, row["expected"], clock])).hexdigest()
    reply = dict(
        ok=True,
        schema=1,
        changed=changed,
        previous=dict(mode=previous),
        proposed=dict(mode=target),
        at=row["daily"]["at"],
        timezone=row["daily"]["timezone"],
        window=(clock or {}).get("window", ""),
        deckActive=bool(clock and clock["deckActive"]),
    )
    if phase == "preview":
        proof, expires = ticket(agent, actor, digest)
        return dict(reply, ticket=proof, expires=expires)
    ensure(payload["ticket"] is not None, "invalid")
    nonce = ticket(agent, actor, digest, payload["ticket"])
    if not changed:
        return reply
    ensure(
        owner_policy.verify_owner(agent.cfg, actor) == context["roster"] and agent.state() == state,
        "changed",
    )
    agent.authorize(actor)
    agent.operation(state, actor, action, nonce, source="local-root", proof=digest)
    try:
        agent.set_mode(state, actor, action, clock, source="local-root")
        agent.finish(state)
    except Exception as exc:
        agent.finish(state, update_agent.reason(exc))
        raise
    return dict(reply, deckActive=target != "manual")


def manage(cfg, phase, payload, binding):
    owner_policy.require_local(cfg)
    data = request(phase, payload)
    actor = data["ownerMemberId"]
    agent = operator(cfg, binding)
    from . import lifecycle as life, portal_admin_roster as roster

    with (
        update_agent.exclusive(agent.folder),
        daily.exclusive(cfg, reconcile=False),
        ExitStack() as stack,
    ):
        settings.trusted(roster.ROSTER.parent, directory=True)
        life.lock(stack, roster.ROSTER.parent / ".portal-admin.lock")
        roster_version = owner_policy.verify_owner(cfg, actor)
        life.idle()
        state = agent.state()
        ensure(not state.get("review") and not m.busy(state.get("job")), "review")
        rows = price_jobs.targets()
        path = price_jobs.state_file(cfg)
        prices = price_jobs.read(path)
        ensure(prices.get("last", {}).get("status") != "running", "review")
        rules = sorted(daily.rules(cfg).items())
        ensure(all(r.get("status") != "running" for _, r in rules), "review")
        previous = m.last(cfg)
        if "mode" in data.get("deck", {}):
            context = dict(
                roster=roster_version,
                rows=rows,
                prices=prices,
                rules=rules,
                previous=previous and previous["id"],
            )
            return deck_policy(agent, state, phase, payload, data, context)
        current, desired, change_price = propose(agent, data, state, rows, prices)
        prior = {k: current[k] for k in desired}
        change_time = prior != desired
        digest = sha256(
            encode(
                [
                    __version__,
                    agent.binding,
                    agent.config_hash,
                    state,
                    roster_version,
                    rows,
                    prices,
                    current,
                    desired,
                    data,
                    rules,
                    previous and previous["id"],
                ]
            )
        ).hexdigest()
        reply = dict(
            ok=True,
            schema=1,
            changed=change_time or change_price,
            previous=dict(**prior, prices=bool(prices.get("grant"))),
            proposed=dict(**desired, prices=data.get("prices", bool(prices.get("grant")))),
            pools=len(rows),
            deckActive=bool(state.get("mode")),
        )

        def verify():
            agent.authorize(actor)
            ensure(
                owner_policy.verify_owner(cfg, actor) == roster_version
                and price_jobs.targets() == rows
                and agent.state() == state
                and sorted(daily.rules(cfg).items()) == rules,
                "changed",
            )

        verify()
        if phase == "preview":
            proof, expires = ticket(agent, actor, digest)
            return dict(reply, ticket=proof, expires=expires)
        ensure(payload["ticket"] is not None, "invalid")
        nonce = ticket(agent, actor, digest, payload["ticket"])
        if not reply["changed"]:
            return reply
        job = dict(
            id=nonce,
            actor=actor,
            source="local-root",
            scope="all",
            proof=digest,
            created=int(time.time()),
            component="deck" if change_time else "prices",
            action="schedule"
            if change_time
            else "enable_prices"
            if data.get("prices")
            else "disable_prices",
            previous=reply["previous"],
            proposed=reply["proposed"],
        )

        def confirm():
            verify()
            if desired:
                if "prices" in agent.timers:
                    price_jobs.verify_service(cfg)
                check_clock(
                    agent,
                    schedules.actual(agent.timers),
                    dict(**desired, deckActive=current["deckActive"]),
                )
            ensure(price_jobs.read(path) == prices, "changed")
            if change_price:
                change = dict(job, action="enable_prices" if data["prices"] else "disable_prices")
                old = path.read_bytes() if path.exists() else None
                try:
                    price_jobs.set_policy(cfg, prices, rows, change)
                    saved = price_jobs.read(path)
                    ensure(
                        saved.get("change") == nonce and bool(saved.get("grant")) == data["prices"],
                        "review",
                    )
                except Exception:
                    # A directory sync may have failed after an atomic rename.
                    if price_jobs.read(path).get("change") == nonce:
                        if old is None:
                            path.unlink()
                            schedules.sync(path.parent)
                        else:
                            schedules.atomic(path, old)
                    raise

        m.record(cfg, job, "running")
        try:
            if change_time:
                schedules.apply(agent.timers, agent.clocks, current, desired, confirm=confirm)
            else:
                confirm()
        except Exception as exc:
            pending = os.path.lexists(agent.clocks / "clocks.pending")
            m.record(cfg, job, "failed", "review" if pending else daily.failure(exc))
            if pending:
                raise Rejected("review") from None
            raise
        m.record(cfg, job, "succeeded")
        return reply
