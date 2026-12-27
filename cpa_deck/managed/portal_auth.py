"""Authenticate human Ops administrators using Cloudflare Access assertions."""

import base64
import binascii
import http.client
from hashlib import sha256
import json
import os
import re
import stat
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from ..cpa_api import read_reply
from .. import permissions

_ISSUER = re.compile(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.cloudflareaccess\.com")
_AUDIENCE = re.compile(r"[0-9a-f]{64}")
_MEMBER = re.compile(r"member-[0-9a-f]{32}")
_POOL = re.compile(r"[a-z][a-z0-9-]{0,63}")
_KEY_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")
_B64URL = re.compile(r"[a-zA-Z0-9_-]+")
_MAX_JSON_BYTES = 131072
_MAX_TOKEN_CHARS = 16384


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON field")
        obj[key] = value
    return obj


def _decode_object(raw):
    obj = json.loads(raw, object_pairs_hook=_unique_object)
    if not isinstance(obj, dict):
        raise ValueError("Expected JSON object")
    return obj


def _decode_b64(value):
    if not isinstance(value, str) or not _B64URL.fullmatch(value):
        raise ValueError("Invalid base64url")
    try:
        return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    except binascii.Error as exc:
        raise ValueError("Invalid base64url") from exc


def canonical_email(value):
    if not isinstance(value, str) or not 3 <= len(value) <= 254 or not value.isprintable():
        raise ValueError("Invalid email")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+", value):
        raise ValueError("Invalid email")
    # Roster keys have always been stored in lowercase. Casefold can merge
    # distinct addresses, for example a local part with ß and one with ss.
    normalized = value.lower()
    if len(normalized) > 254:
        raise ValueError("Invalid email")
    return normalized


class RosterError(ValueError):
    """Operator-facing messages must not identify an administrator."""


def owner_member_id(document):
    """Validate one explicit owner before resolving any session or scheduled grant."""
    owner = document.get("ownerMemberId") if isinstance(document, dict) else None
    if not isinstance(owner, str) or not _MEMBER.fullmatch(owner):
        raise RosterError("An explicit administrator owner is required")
    accounts = document.get("accounts")
    if not isinstance(accounts, dict):
        raise RosterError("Invalid administrator roster")
    seen = set()
    for address, row in accounts.items():
        if not isinstance(row, dict) or canonical_email(address) != address:
            raise RosterError("Check the administrator email addresses")
        member = row.get("memberId")
        if not isinstance(member, str) or not _MEMBER.fullmatch(member) or member in seen:
            raise RosterError("Each administrator needs a unique member identifier")
        seen.add(member)
        enabled, has_global = row.get("enabled", True), row.get("globalAdmin", False)
        if type(enabled) is not bool or type(has_global) is not bool:
            raise RosterError("Invalid administrator state")
        # Older releases kept the previous role on a revoked row. It grants no
        # access and can only be re-enabled with explicit pool assignments.
        if member != owner and enabled and has_global:
            raise RosterError(
                "Only the owner may be a global admin. Reassign or revoke other global admins "
                "on the previous release before upgrading."
            )
        if member == owner and not (enabled and has_global):
            raise RosterError("The designated owner must be an active global admin")
    if owner not in seen:
        raise RosterError("The designated owner is missing from the administrator roster")
    return owner


def _display_name(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or not value.isprintable():
        raise ValueError("Invalid display name")
    return value


def _subject(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 128:
        raise ValueError("Invalid Access subject")
    if not re.fullmatch(r"[a-zA-Z0-9_.:-]+", value):
        raise ValueError("Invalid Access subject")
    return value


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None


class RequestRoster:
    """Reuse the decoded row only within one request and only for identical bytes."""

    def __init__(self):
        self._source = None
        self._account = None

    def lookup(self, raw, email):
        source = email, sha256(raw).digest()
        if self._source != source:
            document = _decode_object(raw)
            owner_member_id(document)
            self._account = document["accounts"].get(email)
            self._source = source
        return self._account


class PortalAuth:
    """Verify Access tokens and resolve current, locally assigned Ops grants."""

    def __init__(self, issuer, audience, roster_path, *, opener=None):
        if not _ISSUER.fullmatch(issuer):
            raise ValueError("Expected an HTTPS Cloudflare Access team issuer")
        if not _AUDIENCE.fullmatch(audience):
            raise ValueError("Expected the Access application audience tag")
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding, rsa

        self._invalid_signature = InvalidSignature
        self._hash = hashes.SHA256()
        self._padding = padding.PKCS1v15()
        self._rsa = rsa
        self._issuer = issuer
        self._audience = audience
        self._roster_path = Path(roster_path)
        self._jwks_url = issuer + "/cdn-cgi/access/certs"
        self._opener = opener or urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect()
        )
        self._lock = threading.Lock()
        self._keys = {}
        self._expires = 0.0
        self._retry_after = 0.0

    def passkey_management_url(self, portal_host):
        # Ask Access for a fresh application login link without using the
        # administrator's cookies, assertion, or any credentials.
        request = urllib.request.Request(
            "https://" + portal_host + "/",
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/140 Safari/537.36",
            },
        )
        try:
            with self._opener.open(request, timeout=5):
                raise ValueError("Expected an Access login redirect")
        except urllib.error.HTTPError as response:
            with response:
                if response.code != 302:
                    raise ValueError("Access login unavailable") from response
                location = urlsplit(response.headers.get("Location", ""))
        if (
            "https://" + location.netloc != self._issuer
            or location.scheme != "https"
            or location.path != "/cdn-cgi/access/login/" + portal_host
            or location.fragment
        ):
            raise ValueError("Unexpected Access login origin")
        query = parse_qs(
            location.query, keep_blank_values=True, strict_parsing=True, max_num_fields=12
        )
        for field in ("kid", "meta"):
            values = query.get(field, [])
            if len(values) != 1 or not values[0] or len(values[0]) > 8192:
                raise ValueError("Missing Access application login context")
        query.update(redirect_url=["/"], passkey_management=["true"])
        return self._issuer + location.path + "?" + urlencode(query, doseq=True)

    def _roster_bytes(self):
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(self._roster_path, flags)
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_JSON_BYTES:
                raise ValueError("Invalid roster file")
            if os.name == "posix" and (info.st_uid != 0 or info.st_mode & 0o022):
                raise ValueError("Roster must be owned by root and protected from writes")
            raw = file.read(_MAX_JSON_BYTES + 1)
        if len(raw) > _MAX_JSON_BYTES:
            raise ValueError("Oversized roster")
        return raw

    def _account_principal(self, account, subject):
        if not isinstance(account, dict) or account.get("enabled", True) is not True:
            return None
        member_id = account.get("memberId")
        if not isinstance(member_id, str) or not _MEMBER.fullmatch(member_id):
            return None
        if "sub" in account and _subject(account["sub"]) != subject:
            return None
        global_admin = account.get("globalAdmin", False)
        try:
            roles, actions = permissions.managed_access(account)
        except ValueError:
            return None
        if type(global_admin) is not bool:
            return None
        if any(not isinstance(pool, str) or not _POOL.fullmatch(pool) for pool in roles):
            return None
        if not global_admin and "admin" not in roles.values():
            return None
        identity = _display_name(account.get("identity"))
        return {
            "peerId": member_id,
            "memberId": member_id,
            "identity": identity,
            "alias": _display_name(account.get("alias", identity)),
            "fullname": _display_name(account.get("fullname", identity)),
            "globalAdmin": global_admin,
            "poolRoles": dict(roles),
            "permissions": list(permissions.MANAGED) if global_admin else actions,
            "enabled": True,
            "accessMode": "https",
        }

    def _fetch_keys(self):
        with self._opener.open(self._jwks_url, timeout=4) as response:
            if response.status != 200:
                raise ValueError("Incomplete signing key response")
            raw = read_reply(response, _MAX_JSON_BYTES)
        if len(raw) > _MAX_JSON_BYTES:
            raise ValueError("Oversized signing key response")
        entries = _decode_object(raw).get("keys")
        if not isinstance(entries, list) or not 1 <= len(entries) <= 16:
            raise ValueError("Invalid signing keys")
        keys = {}
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("Invalid signing key")
            if (
                entry.get("kty") != "RSA"
                or entry.get("alg", "RS256") != "RS256"
                or entry.get("use", "sig") != "sig"
            ):
                continue
            kid = entry.get("kid")
            if not isinstance(kid, str) or not _KEY_ID.fullmatch(kid) or kid in keys:
                raise ValueError("Invalid signing key ID")
            modulus = int.from_bytes(_decode_b64(entry.get("n")), "big")
            exponent = int.from_bytes(_decode_b64(entry.get("e")), "big")
            if (
                not 2048 <= modulus.bit_length() <= 8192
                or not 3 <= exponent < 2**32
                or exponent % 2 == 0
            ):
                raise ValueError("Invalid RSA signing key")
            keys[kid] = self._rsa.RSAPublicNumbers(exponent, modulus).public_key()
        if not keys:
            raise ValueError("No usable signing keys")
        return keys

    def _key_for(self, kid):
        with self._lock:
            now = time.monotonic()
            if now < self._expires and kid in self._keys:
                return self._keys[kid]
            if now < self._retry_after:
                return None
            # A newly seen key ID triggers refresh, with a bound on refreshes
            # from untrusted requests. An expired cache cannot verify tokens.
            try:
                keys = self._fetch_keys()
            except (OSError, ValueError, RecursionError, http.client.HTTPException):
                self._retry_after = time.monotonic() + 15
                return None
            refreshed = time.monotonic()
            self._keys = keys
            self._expires = refreshed + 300
            self._retry_after = refreshed + 15
            return keys.get(kid)

    def principal(self, token, *, roster=None):
        if not isinstance(token, str) or not 1 <= len(token) <= _MAX_TOKEN_CHARS:
            return None
        try:
            encoded_header, encoded_claims, encoded_signature = token.split(".")
            header = _decode_object(_decode_b64(encoded_header))
            claims = _decode_object(_decode_b64(encoded_claims))
            signature = _decode_b64(encoded_signature)
            kid = header.get("kid")
            if header.get("alg") != "RS256" or "crit" in header or "b64" in header:
                return None
            if not isinstance(kid, str) or not _KEY_ID.fullmatch(kid):
                return None
            if claims.get("iss") != self._issuer or claims.get("type") != "app":
                return None
            # Access lists one application audience on a user assertion.
            if claims.get("aud") not in ([self._audience], self._audience):
                return None
            now = time.time()
            expires = claims.get("exp")
            issued = claims.get("iat")
            not_before = claims.get("nbf", issued)
            if any(type(value) is not int for value in (expires, issued, not_before)):
                return None
            if not 0 < issued < expires or not 0 < not_before < expires:
                return None
            if expires <= now or issued > now + 30 or not_before > now + 30:
                return None
            email = canonical_email(claims.get("email"))
            subject = _subject(claims.get("sub"))
            # Reopen the protected file, check the grant and verify the assertion
            # on every call, including after a wait. Only decoding is reusable.
            if roster is None:
                roster = RequestRoster()
            account = roster.lookup(self._roster_bytes(), email)
            principal = self._account_principal(account, subject)
            if principal is None:
                return None
            key = self._key_for(kid)
            if key is None:
                return None
            signed = (encoded_header + "." + encoded_claims).encode("ascii")
            key.verify(signature, signed, self._padding, self._hash)
            if expires <= time.time():
                return None
            principal["accessExpiresAt"] = expires
            principal["accessDurationSeconds"] = expires - issued
            return principal
        except (OSError, ValueError, RecursionError, self._invalid_signature):
            return None
