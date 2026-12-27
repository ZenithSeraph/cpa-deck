"""Verify a human Access application assertion, never an email header or a cookie."""

import base64
import json
import re
from threading import Lock
import time
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler

import jwt

from .cpa_api import read_reply
from .config import check, email


class RefuseRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs), "duplicate field")
    return obj


def parse(raw):
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    check(type(data) is dict)
    return data


def fetch(issuer):
    client = build_opener(ProxyHandler({}), RefuseRedirects())
    with client.open(issuer + "/cdn-cgi/access/certs", timeout=4) as response:
        check(response.status == 200)
        raw = read_reply(response, 131072)
        check(len(raw) <= 131072)
        return parse(raw)["keys"]


class Access:
    def __init__(self, config):
        self.issuer = config.issuer
        self.audience = config.audience
        self.keys = {}
        self.lock = Lock()
        self.expires = self.refresh_after = 0.0

    def key(self, kid):
        with self.lock:
            now = time.monotonic()
            if now < self.expires and kid in self.keys:
                return self.keys[kid]
            check(now >= self.refresh_after)
            self.refresh_after = now + 10
            keys = {}
            for item in fetch(self.issuer):
                if (
                    item.get("kty") != "RSA"
                    or item.get("alg", "RS256") != "RS256"
                    or item.get("use", "sig") != "sig"
                ):
                    continue
                name = item["kid"]
                check(name not in keys and type(name) is str)
                key = jwt.algorithms.RSAAlgorithm.from_jwk(item)
                check(key.key_size >= 2048)
                keys[name] = key
            self.keys, self.expires = keys, now + 300
            return keys[kid]

    def verify(self, assertion):
        check(
            isinstance(assertion, str)
            and len(assertion) <= 16384
            and re.fullmatch(r"[\w-]+\.[\w-]+\.[\w-]+", assertion, re.ASCII)
        )
        head, payload, _ = assertion.split(".")
        header, claims = (
            parse(base64.urlsafe_b64decode(x + "=" * (-len(x) % 4))) for x in (head, payload)
        )
        check(
            header.get("alg") == "RS256"
            and not (header.keys() & {"crit", "jwk", "jku", "x5u", "b64"})
        )
        kid = header["kid"]
        check(isinstance(kid, str) and 1 <= len(kid) <= 128)
        check(all(type(claims[name]) is int for name in ("exp", "iat", "nbf")))
        check(max(claims["iat"], claims["nbf"]) < claims["exp"])
        signed = jwt.decode(
            assertion,
            self.key(kid),
            algorithms=["RS256"],
            issuer=self.issuer,
            audience=self.audience,
            leeway=0,
            options={"require": ["iss", "aud", "sub", "email", "exp", "nbf", "iat", "type"]},
        )
        check(
            signed["type"] == "app"
            and signed["sub"].strip()
            and not any(k in signed for k in ("common_name", "service_token_id"))
        )
        return email(signed["email"])
