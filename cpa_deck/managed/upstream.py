"""Bound retry pressure on local service credentials, separately for each pool and service."""

from contextlib import contextmanager
from email.utils import parsedate_to_datetime
import threading
import time
from urllib.error import HTTPError


class PausedConnection(RuntimeError):
    pass


def retry_delay(value):
    try:
        if str(value).strip().isdigit():
            seconds = int(value)
        else:
            seconds = parsedate_to_datetime(value).timestamp() - time.time()
        return min(86400, max(1, seconds))
    except (AttributeError, OverflowError, TypeError, ValueError, OSError):
        return 60


class ServiceGate:
    def __init__(self):
        self._locks = {}
        self._until = {}
        self._guard = threading.Lock()

    def _result(self, key, code, headers):
        if code in (401, 403):
            self._until[key] = float("inf")
        elif code == 429:
            self._until[key] = time.monotonic() + retry_delay((headers or {}).get("Retry-After"))

    @contextmanager
    def attempt(self, service, port, *, timeout=-1):
        # Serialise only the upstream call, never a whole Keeper polling session.
        key = service, int(port)
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        if not lock.acquire(timeout=timeout):
            raise BlockingIOError("Local service busy")
        try:
            if time.monotonic() < self._until.get(key, 0):
                raise PausedConnection("check the local service before retrying")
            try:
                yield lambda code, headers: self._result(key, code, headers)
            except HTTPError as error:
                self._result(key, error.code, error.headers)
                raise
        finally:
            lock.release()


gate = ServiceGate()
