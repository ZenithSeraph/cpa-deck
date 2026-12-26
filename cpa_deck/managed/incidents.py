"""Bounded, passive observations of CPA's own HTTP completions, one journal per pool."""

import json
import os
import re
import selectors
import subprocess
import time
from contextlib import contextmanager
from datetime import datetime

from . import ops_runtime as ops

DAY = 86_400
WINDOW = 300
FRESH = 180
STAGES = {"pending", "backfill", "catchup", "failed", "stale", "empty", "current"}
MAX_CASES = 24
PAGE = 1024
MAX_BYTES = 1024 * 1024
MAX_LINE = 32 * 1024
BUDGET = 3
# Match the logger's envelope first, never a status or URL inside an error body.
_HEADER = re.compile(
    r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] \[[0-9a-fA-F]{8}\] "
    r"\[(?:info |warn |error|debug)\] \[[\w./-]{1,128}:\d{1,8}\] +([2-5]\d\d) +\| +[^|\r\n]{1,36}\| +"
)
_POST = re.compile(
    r'[^|\s"]{1,128} +\| +POST +"/v1/(?:responses(?:/compact)?|chat/completions|messages|completions)/?" *'
)
_CURSOR = re.compile(r"[A-Za-z0-9;=:_+./-]{1,512}")


def retry_delay(text):
    """Keep only an unambiguous native wait, in seconds."""
    if not text.startswith("upstream execution failed: "):
        return None
    _, sep, payload = text.partition(" err=")
    if not sep or not payload.startswith("{"):
        return None
    try:
        headers = json.loads(payload)["error"]["headers"]
        numbers = []
        for name, value in headers.items():
            name = name.lower()
            if name not in ("retry-after", "retry-after-ms"):
                continue
            if not re.fullmatch(r"[0-9]{1,9}", str(value)):
                return None
            numbers.append(int(value) if name == "retry-after" else (int(value) + 999) // 1000)
        if numbers and 0 < min(numbers) <= max(numbers) <= DAY and max(numbers) - min(numbers) <= 1:
            return max(numbers)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        pass
    return None


def parse(message):
    if not isinstance(message, str) or "\n" in message or "\r" in message:
        return None, None
    match = _HEADER.match(message)
    if not match:
        return None, None
    if _POST.fullmatch(message, match.end()):
        return int(match[1]), None
    return None, retry_delay(message[match.end() :])


def journal(unit, cursor, since, until, timeout, *, newest=False):
    """Read one bounded page. Only a sustained backlog needs newest-first order."""
    if not re.fullmatch(r"[a-z][a-z0-9]{1,19}\.service", unit) or (
        cursor and not _CURSOR.fullmatch(cursor)
    ):
        raise ValueError
    cmd = [
        "/usr/bin/journalctl",
        "--quiet",
        "--no-pager",
        "--output=json",
        "--output-fields=MESSAGE,_SYSTEMD_UNIT,_TRANSPORT",
        *([f"--lines={PAGE + 1}", "--reverse"] if newest else [f"--lines=+{PAGE + 2}"]),
        f"--cursor={cursor}" if cursor else f"--since=@{since}",
        f"--until=@{until}",
        "_SYSTEMD_UNIT=" + unit,
        "_TRANSPORT=stdout",
    ]
    end = time.monotonic() + timeout
    # Leave room for an exceptional metadata-only read should a single
    # record (even the inclusive anchor) be larger than the page.
    reserve = 4096
    lines, truncated, used = _page(cmd, end, MAX_BYTES - reserve)
    if not truncated or len(lines) > int(bool(cursor)):
        return lines, truncated
    meta_cmd = [
        "--output-fields=_SYSTEMD_UNIT,_TRANSPORT"
        if arg.startswith("--output-fields=")
        else ("--lines=1" if newest else "--lines=+2")
        if arg.startswith("--lines=")
        else arg
        for arg in cmd
    ]
    meta, cut, _ = _page(meta_cmd, end, reserve)
    if cut or not meta:
        raise ValueError
    if newest:
        return meta[:1], True
    if cursor and not lines:
        # Oversize anchor. Verify overlap and resume *at* its successor,
        # without sacrificing the first normal request after the gap.
        if _record(meta[0], unit)[0] != cursor or len(meta) == 1:
            return meta[:1], False
        target = _record(meta[1], unit)[0]
        resume = [f"--cursor={target}" if a.startswith("--cursor=") else a for a in cmd]
        lines, truncated, _ = _page(resume, end, MAX_BYTES - reserve - used)
        if lines and _record(lines[0], unit)[0] == target:
            return meta[:1] + lines, truncated
        if not truncated:
            raise ValueError
    # A verified row without MESSAGE advances the cursor and breaks streaks.
    return meta[: 1 + int(bool(cursor))], True


def _page(cmd, end, limit):
    if time.monotonic() >= end or limit <= 0:
        raise TimeoutError
    buf = bytearray()
    with subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL
    ) as proc:
        try:
            with selectors.DefaultSelector() as poll:
                poll.register(proc.stdout, selectors.EVENT_READ)
                while len(buf) < limit:
                    left = end - time.monotonic()
                    if left <= 0 or not poll.select(left):
                        raise TimeoutError
                    chunk = os.read(proc.stdout.fileno(), min(65536, limit - len(buf)))
                    if not chunk:
                        if proc.wait(timeout=max(0.01, end - time.monotonic())):
                            raise OSError
                        break
                    buf.extend(chunk)
                    if len(buf) >= 2 * MAX_LINE and b"\n" not in buf:
                        limit = len(buf)
        finally:
            if proc.poll() is None:
                proc.kill()
    # Never commit a partial JSON record or retain an unbounded result.
    used = len(buf)
    truncated = used == limit
    if truncated:
        del buf[buf.rfind(b"\n") + 1 :]
    elif buf and not buf.endswith(b"\n"):
        raise ValueError
    return buf.splitlines(), truncated, used


def _add(counts, code, n=1):
    name = str(code)
    counts[name] = counts.get(name, 0) + n


def _break(state, at):
    # A gap invalidates pending streaks. Do not resolve a previous incident.
    state["gap"] = at
    state.pop("probes", None)
    state.pop("wait", None)
    state.pop("good", None)
    state.pop("confirmed", None)
    if state.get("cases"):
        case = state["cases"][-1]
        case.pop("tail", None)
        if "recovered" not in case:
            case["partial"] = True


def _sample(state, at, code, wait):
    cases = state.setdefault("cases", [])
    case = cases[-1] if cases else None
    if wait:
        state["wait"] = [at, wait]
        if (
            case
            and not case.get("partial")
            and not case.get("recovered")
            and at - case["end"] <= WINDOW
        ):
            case["wait"] = state["wait"]
    if not code:
        return
    state["lastSample"] = at
    if 200 <= code < 300:
        state.setdefault("good", []).append(at)
        state["good"] = state["good"][-3:]
        if len(state["good"]) == 3:
            state["confirmed"] = state["good"][0]
    else:
        state.pop("good", None)
        state.pop("confirmed", None)
    # Keep the intervening distribution briefly. A second cluster after a
    # short success streak belongs to the same incident, even across pages.
    if case and case.get("recovered") and "tail" in case:
        if at - case["end"] <= WINDOW:
            _add(case["tail"], code)
        else:
            case.pop("tail")
    if case and not case.get("partial") and not case.get("recovered"):
        if code >= 500:
            for key, count in case.pop("tail", {}).items():
                _add(case["codes"], key, count)
            _add(case["codes"], code)
            case.update(end=at, successes=0)
            case.pop("streakAt", None)
            if state.get("wait") and at - state["wait"][0] <= WINDOW:
                case["wait"] = state["wait"]
        else:
            _add(case.setdefault("tail", {}), code)
            case["successes"] = min(case["successes"] + 1, 3) if 200 <= code < 300 else 0
            if case["successes"] >= 3:
                if case.get("repeated") and at - case["end"] < WINDOW:
                    case.setdefault("streakAt", at)
                    state.pop("confirmed", None)
                    return
                case["recovered"] = at
                state.pop("wait", None)
        return

    # At most two candidate starts. Count all responses *between* failures,
    # excluding the later recovery streak from the incident denominator.
    probes = [p for p in state.get("probes", []) if at - p["start"] <= WINDOW]
    if code >= 500:
        probes.append(dict(start=at, codes={}))
    for candidate in probes:
        _add(candidate["codes"], code)
    if len(probes) == 3:
        if case and case.get("recovered") and "tail" in case:
            for key, count in case.pop("tail").items():
                _add(case["codes"], key, count)
            case.update(end=at, successes=0, repeated=True)
            case.pop("recovered")
            case.pop("wait", None)
            # If the first recovery was already published, record the
            # relapse once. Further flaps cannot close it on a quiet timer.
            if case.pop("resolved", False):
                case.pop("active", None)
        else:
            case = dict(probes[0], end=at, successes=0)
            cases.append(case)
        if state.get("wait") and at - state["wait"][0] <= WINDOW:
            case["wait"] = state["wait"]
        if len(cases) > MAX_CASES:
            state["limited"] = cases.pop(0)["end"]
        probes = []
    state["probes"] = probes


def _expire(state, floor):
    state["cases"] = [r for r in state.get("cases", []) if r["end"] >= floor]
    state["good"] = [t for t in state.get("good", []) if t >= floor]
    for key in ("gap", "shortened", "limited", "lastSample", "confirmed"):
        if state.get(key, 0) < floor:
            state.pop(key, None)
    if state.get("wait") and state["wait"][0] < floor:
        state.pop("wait")
    state["probes"] = [p for p in state.get("probes", []) if p["start"] >= floor]


def _record(raw, unit):
    row = json.loads(raw)
    if (
        not isinstance(row, dict)
        or row.get("_SYSTEMD_UNIT") != unit
        or row.get("_TRANSPORT") != "stdout"
        or not _CURSOR.fullmatch(row.get("__CURSOR", ""))
        or not re.fullmatch(r"[0-9]{1,18}", row.get("__REALTIME_TIMESTAMP", ""))
    ):
        raise ValueError
    # An oversize or suppressed message is a gap. A verified cursor lets
    # subsequent records make progress without counting through the gap.
    return (
        row["__CURSOR"],
        int(row["__REALTIME_TIMESTAMP"]),
        row.get("MESSAGE") if len(raw) <= MAX_LINE else None,
    )


def _backlogged(state, now):
    """Detect a sustained backlog without increasing the journal read budget."""
    read = state.get("readAt")
    pace = state.pop("pace", None)
    if (
        not state.get("until")
        or not state.get("cursor")
        or state.get("failed")
        or read is None
        or not 0 < now - read <= FRESH
    ):
        return False
    position = state["position"] // 1_000_000
    # Compare event time advanced to wall time between successful pages.
    # A single dense page or a long pause between polls is not overload.
    if pace:
        start, first, intervals = pace
        elapsed = read - start
        covered = position - first
        if 0 <= covered <= elapsed:
            intervals += 1
            if intervals >= 5 and elapsed >= WINDOW and read - position >= WINDOW:
                return True
            state["pace"] = [start, first, intervals]
            return False
    state["pace"] = [read, position, 0]
    return False


def _tail(unit, state, since, now, timeout):
    """Prefer the newest complete rows. Retain continuity only on exact overlap."""
    position = state["position"]
    lines, _ = journal(unit, None, max(since, position // 1_000_000), now, timeout, newest=True)
    retained = []
    for raw in lines[: PAGE + 1]:
        row = _record(raw, unit)
        if row[0] == state["cursor"]:
            return reversed(retained)
        if len(retained) == PAGE:
            break
        retained.append(row)
    # Missing anchor: avoid counting ambiguous ties or joining success
    # streaks across a skipped interval. Known incidents remain visible.
    _break(state, now)
    state["shortened"] = now
    for key in ("cursor", "position", "first", "lastSample"):
        state.pop(key, None)
    return (row for row in reversed(retained) if row[1] > position)


def advance(cfg, state, now, timeout):
    """Advance in journal order, reduce in event time, pin the upper bound across pages."""
    unit = cfg["slug"] + ".service"
    floor = max(now - DAY, int(datetime.fromisoformat(cfg["billingIntroducedAt"]).timestamp()))
    if state.get("readAt", 0) > now:
        state.clear()
        _break(state, now)
    _expire(state, floor)
    if state.get("until", now) < floor:
        _break(state, now)
        state["since"] = floor
        for key in ("cursor", "until", "pace", "through", "position", "first", "lastSample"):
            state.pop(key, None)
    # An idle pool can outlive its last cursor. A completed read already
    # covers the quiet interval. A paged read still needs its exact anchor.
    if state.get("cursor") and not state.get("until") and state["position"] // 1_000_000 < floor:
        state.pop("cursor", None)
        state["since"] = max(state.get("since", 0), state.get("through", 0))
    cursor = state.get("cursor")
    until = state.get("until", now)
    since = max(floor, state.get("since", 0))
    state.setdefault("installed", now)
    recent = _backlogged(state, now)
    state.pop("failed", None)
    if since >= until:
        return
    if recent:
        until, more = now, False
        records = _tail(unit, state, since, now, timeout)
    else:
        lines, more = journal(unit, cursor, since, until, timeout)
        if cursor:
            if not lines or _record(lines[0], unit)[0] != cursor:
                # Vacuumed or replaced anchor. Never re-count the last partial second.
                _break(state, now)
                state["since"] = state["position"] // 1_000_000 + 1
                state.pop("cursor")
                state.pop("until", None)
                state.pop("through", None)
                state["readAt"] = now
                return
            lines = lines[1:]
        more = more or len(lines) > PAGE
        records = (_record(raw, unit) for raw in lines[:PAGE])
    seen = {cursor}
    page = []
    for mark, at, message in records:
        if mark in seen:
            continue
        seen.add(mark)
        state["cursor"] = mark
        if (
            cursor
            and not page
            and state.get("until")
            and state.get("position", 0) <= at < floor * 1_000_000
        ):
            # A large batch can straddle the rolling cutoff. Retain progress
            # across same-second records, without counting expired rows.
            state["position"] = at
            continue
        if not since * 1_000_000 <= at <= until * 1_000_000:
            _reduce(state, page, now)
            page.clear()
            _break(state, now)
            state.setdefault("position", floor * 1_000_000)
        else:
            page.append((at, message))
    _reduce(state, page, now)
    state["readAt"] = now
    if more:
        state["until"] = until
    else:
        state.pop("pace", None)
        state.pop("until", None)
        state["through"] = until
        if not state.get("cursor"):
            state["since"] = until


def _reduce(state, page, now):
    for at, message in sorted(page, key=lambda item: item[0]):
        if at < state.get("position", 0):
            _break(state, now)
            continue
        state["position"] = at
        sec = at // 1_000_000
        if not isinstance(message, str):
            _break(state, sec)
            continue
        code, wait = parse(message)
        if code:
            state.setdefault("first", sec)
        _sample(state, sec, code, wait)


def _coverage(state, now, failed):
    """A completed page can still be minutes behind the current journal."""
    if failed or state.get("failed"):
        return "failed"
    through = state.get("through")
    read = state.get("readAt")
    if read is None:
        return "pending"
    if not now - FRESH <= read <= now or (through is not None and through > read):
        return "stale"
    if state.get("until"):
        return "catchup" if through is not None else "backfill"
    if through is None:
        return "pending"
    if now - through > FRESH:
        return "catchup"
    sample = state.get("lastSample")
    return "current" if sample is not None and now - DAY <= sample <= through else "empty"


def present(state, now, *, failed=False):
    """Only completed, recent coverage can confirm an incident's outcome."""
    floor = now - DAY
    stage = _coverage(state, now, failed)
    ready = stage == "current"
    history = []
    for item in reversed(state.get("cases", [])):
        if item["end"] < floor:
            continue
        codes = {
            k: n
            for k, n in item["codes"].items()
            if re.fullmatch("[2-5][0-9]{2}", k) and type(n) is int and n > 0
        }
        row = dict(
            start=item["start"],
            end=item["end"],
            codes=codes,
            requests=sum(codes.values()),
            failures=sum(n for k, n in codes.items() if k.startswith("5")),
            successes=item["successes"],
            repeated=bool(item.get("repeated")),
            historical=item["end"] < state.get("installed", 0),
            crossesWindow=item["start"] < floor,
        )
        if item.get("streakAt"):
            row["streakAt"] = item["streakAt"]
        if item.get("wait"):
            row.update(waitAt=item["wait"][0], retrySeconds=item["wait"][1])
        if not ready or item.get("partial"):
            row["status"] = "unknown"
        elif item.get("recovered"):
            row.update(recoveredAt=item["recovered"], status="recovered")
        elif item.get("repeated") and now < item["end"] + WINDOW:
            row["status"] = "active"
        elif (
            item["successes"]
            or now >= item["end"] + WINDOW
            or (item.get("wait") and now >= sum(item["wait"]))
        ):
            row["status"] = "waiting"
        else:
            row["status"] = "active"
        if row["repeated"] and row["status"] in ("active", "waiting"):
            row["verifyFrom"] = item["end"] + WINDOW
        history.append(row)
    result = dict(
        available=ready,
        coverage=stage,
        catchingUp=stage in ("backfill", "catchup"),
        hasGap=bool(state.get("gap")),
        shortened=bool(state.get("shortened")),
        partial=bool(
            state.get("gap") or state.get("limited") or any(c["crossesWindow"] for c in history)
        ),
        limited=bool(state.get("limited")),
        confirmedAt=state.get("confirmed") if ready else None,
        start=max(floor, state["first"]) if state.get("first") else None,
        through=state.get("through"),
        lastSample=state.get("lastSample"),
        cases=history,
    )
    # A position inside an unfinished page is only an approximate progress
    # indicator. A request timestamp is never evidence of complete coverage.
    through = state.get("through")
    if stage in ("backfill", "catchup") and state.get("until"):
        progress = state.get("position", 0) // 1_000_000
        if max(floor, through or 0) < progress <= state["until"] <= now:
            result["processedAt"] = progress // 60 * 60
    if through and through < now - FRESH:
        result["lagMinutes"] = (now - through + 30) // 60
    return result


def for_pool(history):
    """Allow only counts, times and enumerated states to cross a pool boundary."""

    def counters(row, keys):
        return {key: row[key] for key in keys if type(row.get(key)) is int and row[key] >= 0}

    result = {
        key: history.get(key) is True
        for key in ("available", "catchingUp", "partial", "limited", "hasGap", "shortened")
    }
    stage = history.get("coverage")
    if isinstance(stage, str) and stage in STAGES:
        result["coverage"] = stage
    result.update(
        counters(history, ("start", "through", "lastSample", "processedAt", "lagMinutes"))
    )
    result["cases"] = []
    for row in (history.get("cases") or [])[:MAX_CASES]:
        if not isinstance(row, dict) or not isinstance(row.get("codes"), dict):
            continue
        item = counters(
            row,
            (
                "start",
                "end",
                "requests",
                "failures",
                "successes",
                "waitAt",
                "retrySeconds",
                "streakAt",
                "verifyFrom",
                "recoveredAt",
            ),
        )
        item["codes"] = counters(
            row["codes"],
            (k for k in row["codes"] if isinstance(k, str) and re.fullmatch("[2-5][0-9]{2}", k)),
        )
        item["status"] = (
            row["status"] if row.get("status") in ("active", "recovered", "waiting") else "unknown"
        )
        item["crossesWindow"] = row.get("crossesWindow") is True
        item["repeated"] = row.get("repeated") is True
        item["historical"] = row.get("historical") is True
        result["cases"].append(item)
    return result


@contextmanager
def _database():
    # Optional history must not queue behind a long write or hold up jobs.
    if not ops.LOCK.acquire(timeout=0.04):
        raise TimeoutError
    try:
        with ops.db(timeout=0.04) as conn:
            yield conn
    finally:
        ops.LOCK.release()


def collect(cfg, now, timeout):
    scope = ops.pool_ref(cfg)
    with _database() as conn:
        row = conn.execute("SELECT payload FROM observations WHERE scope=?", (scope,)).fetchone()
    original = row[0] if row else None
    state = json.loads(original) if original else {}
    try:
        advance(cfg, state, now, timeout)
    except Exception:
        state = json.loads(original) if original else {}
        _expire(state, now - DAY)
        state["failed"] = True
        state["readAt"] = now
    # Compare and commit cursor, aggregates and transitions together. No journal
    # I/O inside the database lock. Rollback of a write also rolls back events.
    with _database() as conn:
        current = conn.execute(
            "SELECT payload FROM observations WHERE scope=?", (scope,)
        ).fetchone()
        if (current[0] if current else None) != original:
            return
        if _coverage(state, now, False) == "current":
            for case in state["cases"]:
                if case.get("partial") or case["end"] < state["installed"]:
                    continue
                for phase, stamp in (("active", case["end"]), ("resolved", case.get("recovered"))):
                    if not stamp or case.get(phase):
                        continue
                    ops._event(
                        conn,
                        "alert",
                        cfg["id"],
                        phase,
                        dict(
                            category="service",
                            title="CPA 请求异常",
                            observedAt=stamp,
                            poolRef=scope,
                        ),
                    )
                    case[phase] = True
        conn.execute(
            "INSERT OR REPLACE INTO observations VALUES (?,?,?)",
            (scope, now, json.dumps(state, separators=(",", ":"))),
        )


def snapshot(cfg):
    """Status reads only the bounded local summary. No screen initiates collection."""
    try:
        with _database() as conn:
            row = conn.execute(
                "SELECT payload FROM observations WHERE scope=?", (ops.pool_ref(cfg),)
            ).fetchone()
        if row:
            return present(json.loads(row[0]), int(time.time()))
    except Exception:
        return dict(available=False, coverage="failed", cases=[])
    return dict(available=False, coverage="pending", cases=[])


def poll(pools):
    """Round robin on the existing minute monitor, no new worker or timer."""
    if not pools:
        return
    now = int(time.time())
    end = time.monotonic() + BUDGET
    offset = (now // 60) % len(pools)
    try:
        with _database() as conn:
            conn.execute("DELETE FROM observations WHERE updated < ?", (now - DAY,))
    except Exception:
        return
    for cfg in pools[offset:] + pools[:offset]:
        remaining = end - time.monotonic()
        if remaining <= 0.01:
            break
        try:
            collect(cfg, now, min(0.8, remaining))
        except Exception:
            # Keep the last trusted position. Never publish subprocess output.
            continue
