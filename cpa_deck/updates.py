"""Small local client for the optional, separately supervised Deck updater."""

from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import stat
import struct

from . import __version__
from .site_time import DisplayZone

SOCKET = Path("/run/cpa-deck-update.sock")
LIMIT = 32768
_DISPLAY = DisplayZone()


def identity(email):
    return sha256(email.encode()).hexdigest()


def bound():
    if os.name != "posix":
        return False
    try:
        info = SOCKET.lstat()
        return (
            stat.S_ISSOCK(info.st_mode)
            and info.st_uid == 0
            and stat.S_IMODE(info.st_mode) == (0o600 if not os.geteuid() else 0o660)
            and os.access(SOCKET, os.W_OK)
        )
    except OSError:
        return False


def _binding():
    if not bound():
        return None
    try:
        info = SOCKET.lstat()
        return info.st_dev, info.st_ino, info.st_ctime_ns
    except OSError:
        return None


def display_zone(config):
    return _DISPLAY.current(config, _binding)


def peer(sock):
    return struct.unpack(
        "3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    )[1]


def receive(sock):
    from .managed import maintenance as m

    with sock.makefile("rb") as stream:
        raw = stream.readline(LIMIT + 1)
    m.ensure(raw.endswith(b"\n") and len(raw) <= LIMIT, "invalid")
    value = json.loads(raw, object_pairs_hook=m.unique)
    m.ensure(type(value) is dict, "invalid")
    return value


def exchange(profile, actor, data, token=""):
    from .managed import maintenance as m

    m.ensure(bound())
    raw = (
        m.encode(
            dict(
                profile=profile,
                actor=actor,
                data=data,
                version=__version__,
                assertion=token if data and data.get("phase") == "apply" else "",
            )
        )
        + b"\n"
    )
    m.ensure(len(raw) <= LIMIT, "invalid")
    binding, revision = _binding(), _DISPLAY.revision
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(12 if data else 5)
        sock.connect(str(SOCKET))
        m.ensure(peer(sock) == 0, "forbidden")
        sock.sendall(raw)
        reply = receive(sock)
    m.ensure(reply["code"] in (200, 202, 400, 403, 409, 503) and type(reply["body"]) is dict)
    if binding and reply["code"] == 200 and reply["body"].get("ok") is True:
        committed = reply["body"].pop("displayTimeZone", None)
        if binding == _binding():
            if committed:
                _DISPLAY.observe(binding, committed, None)
            elif data is None:
                clock = reply["body"].get("schedule") or {}
                _DISPLAY.observe(binding, clock.get("timezone"), revision)
    return reply["code"], reply["body"]


def dashboard(profile, actor, result=None):
    response = dict(ok=True, pools=[], items=[], job=None) if result is None else dict(result)
    row = dict(component="deck", scope="all", current=__version__, actions=[], reason="unbound")
    if (response.get("job") or {}).get("status") in ("queued", "running"):
        return response
    if bound():
        from .managed import maintenance as m

        try:
            code, info = exchange(profile, actor, None)
            m.ensure(code == 200 and info.get("ok") is True)
            row = info["item"]
            response["schedule"] = info.get("schedule")
            response["deckJob"] = info.get("job")
        except Exception:
            row["reason"] = "unavailable"
    response["items"] = [row, *response["items"]]
    if profile == "managed" and response.get("schedule") and not response.get("componentError"):
        from .maintenance_window import summary
        import time

        response["dailySummary"] = summary(
            response["items"], response["schedule"], int(time.time())
        )
    return response


def command(profile, actor, data, token):
    from .managed import maintenance as m

    try:
        m.ensure(type(data) is dict and data.get("component") == "deck", "invalid")
        return exchange(profile, actor, data, token)
    except m.Rejected as exc:
        reason = str(exc)
        return {"forbidden": 403, "invalid": 400}.get(reason, 503), dict(ok=False, error=reason)
    except Exception:
        return 503, dict(ok=False, error="unavailable")
