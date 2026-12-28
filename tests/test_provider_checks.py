"""Offline checks for the two delegated provider-form actions."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import ssl
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import Mock, patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from cpa_deck.managed import provider_checks as checks


class ProviderFormTests(unittest.TestCase):
    def test_provider_templates_are_exact_and_bounded(self):
        key = "sample-value"
        bearer = {"Authorization": "Bearer " + key}
        chat = {
            "model": "sample",
            "messages": [{"role": "user", "content": "Hi"}],
            "stream": False,
            "max_tokens": 5,
        }
        inputs = [
            ("chat", "api.deepseek.com/v1/chat/completions", bearer, chat),
            ("chat", "api.deepseek.com/chat/completions", bearer, chat),
            *[
                (
                    "responses",
                    host + "/v1/responses",
                    bearer,
                    {"model": "sample", "stream": False, "input": "Hi"},
                )
                for host in ("api.openai.com", "api.x.ai")
            ],
            (
                "claude",
                "api.anthropic.com/v1/messages",
                {"x-api-key": key, "anthropic-version": "2023-06-01"},
                {"max_tokens": 8, "model": "sample", "messages": chat["messages"]},
            ),
            (
                "gemini",
                "generativelanguage.googleapis.com/v1beta/models/sample:generateContent",
                {"x-goog-api-key": key},
                {
                    "contents": [{"parts": [{"text": "Hi"}]}],
                    "generationConfig": {"maxOutputTokens": 8},
                },
            ),
        ]
        for kind, url, headers, data in inputs:
            req = {
                "method": "POST",
                "url": "https://" + url,
                "header": {**headers, "Content-Type": "application/json"},
                "data": json.dumps(data),
            }
            mode, supplied, request = checks.prepare(req, "management-example", json.loads)
            self.assertEqual((mode, supplied), (kind, key))
            if mode == "responses":
                data = dict(data, max_output_tokens=16, store=False)
            self.assertEqual(json.loads(request["data"]), data)
            for invalid in (
                dict(req, url=req["url"] + "?alternate=1"),
                dict(req, authIndex="unrelated"),
                dict(req, header={**req["header"], "X-Extra": "x"}),
                dict(req, data=json.dumps(dict(data, stream=True))),
            ):
                with self.assertRaises(ValueError):
                    checks.prepare(invalid, "management-example", json.loads)
        for host in ("api.deepseek.com", "api.openai.com", "api.x.ai", "api.moonshot.cn"):
            req = {"url": "https://" + host + "/v1/models", "method": "GET", "header": bearer}
            self.assertEqual(
                checks.prepare(req, "management-example", json.loads), ("models", key, req)
            )
        self.assertRaises(ValueError, checks.prepare, req, key, json.loads)
        self.assertRaises(
            ValueError,
            checks.prepare,
            dict(req, header={"Authorization": "Bearer ops-portal-session"}),
            key,
            json.loads,
        )

    def test_deck_routes_do_not_open_the_native_relay_or_cross_api_prefixes(self):
        from cpa_deck.managed import deck_providers as providers

        for kind in ("glm", "glmGlobal", "deepseekCodex"):
            form = providers._form(kind, "fixture-entered", "demo")
            with self.assertRaises(checks.UnsupportedEndpoint):
                checks.prepare(form, "example", json.loads)
            _, _, request = checks.prepare(form, "example", json.loads, deck=True)
            self.assertEqual(form["url"], request["url"])
            for bad in ("?foo=1", "/extra", "#", "%2F"):
                with self.assertRaises(ValueError):
                    checks.prepare(
                        dict(form, url=form["url"] + bad), "example", json.loads, deck=True
                    )

        key = "bound-example"
        base = checks.GLM
        url = base + "/models"
        row = {"keys": [{"api-key": key}], "base-url": base + "/"}
        config = {"api-keys": {"openai-compatibility": [row]}}
        checks.check_origin(config, url, key, base=base)
        for change in (
            {"base-url": base.replace("/paas/", "/coding/paas/")},
            {"base-url": base + "/subpath"},
            {"headers": {"User-Agent": "fixture"}},
            {"proxy-url": "https://example.com"},
        ):
            config["api-keys"]["openai-compatibility"] = [{**row, **change}]
            with self.assertRaises(ValueError):
                checks.check_origin(config, url, key, base=base)

    def test_native_model_lists_use_their_own_headers_and_routes(self):
        for kind, url, headers in [
            (
                "claude-models",
                "https://api.anthropic.com/v1/models",
                {"x-api-key": "demo", "anthropic-version": "2023-06-01"},
            ),
            (
                "gemini-models",
                "https://generativelanguage.googleapis.com/v1beta/models",
                {"x-goog-api-key": "demo"},
            ),
        ]:
            with self.subTest(kind):
                call = {"method": "GET", "url": url, "header": headers}
                self.assertEqual(
                    checks.prepare(call, "management", json.loads), (kind, "demo", call)
                )
                for wrong in (
                    dict(call, header={"Authorization": "Bearer demo"}),
                    dict(call, url=url + "?alternate=1"),
                ):
                    with self.assertRaises(ValueError):
                        checks.prepare(wrong, "management", json.loads)

    def test_minimal_response_and_address_checks(self):
        text = {"type": "text", "text": "synthetic"}
        output = dict(type="message", role="assistant", content=[dict(text, type="output_text")])
        for kind, field, valid in (
            ("chat", "choices", dict(message=dict(content="synthetic"), finish_reason="stop")),
            ("claude", "content", text),
            ("responses", "output", output),
            ("gemini", "candidates", dict(content=dict(parts=[text]), finishReason="STOP")),
        ):
            with self.subTest(kind=kind):
                data = {"status_code": 200, "body": {field: [valid], "error": None}}
                self.assertEqual(checks.result(kind, data, (), json.loads)["body"], {})
                for field_name, value in (("ok", False), ("success", 0)):
                    failure = dict(data, body={field: [valid], field_name: value})
                    with self.assertRaises(ValueError):
                        checks.result(kind, failure, (), json.loads)
                for bad in ([], [None], [{}], [valid, None], ["synthetic"]):
                    data["body"] = {field: bad}
                    with self.assertRaises(ValueError):
                        checks.result(kind, data, (), json.loads)
        for kind, body in (
            ("responses", {"status": "failed", "output": [output]}),
            (
                "responses",
                {"output": [dict(output, content=[*output["content"], dict(type="refusal")])]},
            ),
            ("chat", {"choices": [dict(message=dict(content="text", refusal="blocked"))]}),
            ("responses", {"status": "cancelled", "output": [output]}),
            ("responses", {"status": "incomplete", "output": [output]}),
            ("responses", {"output": [dict(output, status="incomplete")]}),
            ("responses", {"output": [dict(type="reasoning")]}),
            ("responses", {"output": [dict(output, content=[{"type": "refusal"}])]}),
            ("responses", {"output": [output], "error": {"message": "private"}}),
            ("responses", {"output": [output], "incomplete_details": {"reason": "limit"}}),
            ("chat", {"choices": [dict(message=dict(reasoning_content="hidden"))]}),
            ("chat", {"choices": [dict(text="reply", finish_reason="content_filter")]}),
            ("claude", {"content": [dict(type="thinking", thinking="hidden")]}),
            ("claude", {"content": [text], "stop_reason": "refusal"}),
            ("gemini", {"candidates": [dict(content=dict(parts=[text]), finishReason="SAFETY")]}),
            ("gemini", {"candidates": [dict(content=dict(parts=[dict(text, thought=True)]))]}),
        ):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                checks.result(kind, dict(status_code=200, body=body), (), json.loads)
        data = {"status_code": 200, "body": {"data": [{"id": "model-a", "other": "not sent"}]}}
        self.assertEqual(
            checks.result("models", data, (), json.loads)["body"], {"data": [{"id": "model-a"}]}
        )
        with self.assertRaises(ValueError):
            checks.result("models", data, ("model-a",), json.loads)
        with patch.object(socket, "getaddrinfo") as addresses:
            for ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1", "ff02::1", "192.0.2.1"):
                addresses.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, 443))]
                with self.assertRaises(ValueError):
                    checks._endpoint("api.example.com")

    def test_model_lists_never_override_explicit_failure_status(self):
        for kind in ("models", "claude-models", "gemini-models"):
            data = (
                {"models": [{"name": "models/alpha"}]}
                if kind == "gemini-models"
                else {"data": [{"id": "alpha"}]}
            )
            for extra in ({}, {"status": "ok"}, {"status": "success"}, {"status": 200}):
                reply = checks.result(
                    kind, {"status_code": 200, "body": {**data, **extra}}, (), json.loads
                )
                self.assertEqual(reply["body"], data)
            for status in ("failed", " ERROR ", "cancelled", "incomplete", 503, "429"):
                with self.subTest(kind=kind, status=status), self.assertRaises(ValueError):
                    checks.result(
                        kind,
                        {"status_code": 200, "body": dict(data, status=status)},
                        (),
                        json.loads,
                    )

    def test_slots_released_on_denial_or_interruption(self):
        with patch.object(checks, "_request", side_effect=TimeoutError) as send:
            with self.assertRaises(PermissionError):
                checks.exchange({}, Mock(side_effect=PermissionError))
            send.assert_not_called()
            for _ in range(6):
                with self.assertRaises(TimeoutError):
                    checks.exchange({}, Mock())
            self.assertEqual(send.call_count, 6)


class LocalProviderTransport(unittest.TestCase):
    """Real TLS and HTTP framing with a private test CA, no public DNS or external calls."""

    @classmethod
    def setUpClass(cls):
        cls.name = "api.example.com"
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cls.name)])
        now = datetime.now(timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(cls.name)]), critical=False)
            .sign(key, hashes.SHA256())
        )
        cls.server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        pem = serialization.Encoding.PEM
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "temporary.pem"
            path.write_bytes(
                cert.public_bytes(pem)
                + key.private_bytes(
                    pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
                )
            )
            cls.server.load_cert_chain(path)
        cls.client.load_verify_locations(cadata=cert.public_bytes(pem).decode("ascii"))

    def send(self, reply, method="GET", *, deny=False):
        observed = []
        with socket.socket() as listener:
            listener.settimeout(4)
            listener.bind(("127.0.0.1", 0))
            listener.listen()

            def serve():
                with listener.accept()[0] as sock:
                    sock.settimeout(3)
                    try:
                        stream = self.server.wrap_socket(sock, server_side=True)
                    except (ConnectionError, ssl.SSLError):
                        # A revoked caller closes as soon as TLS completes.
                        if deny:
                            return
                        raise
                    with stream as tls:
                        data = b""
                        while b"\r\n\r\n" not in data:
                            try:
                                part = tls.recv(4096)
                            except ConnectionError:
                                if deny:
                                    return
                                raise
                            if not part:
                                return
                            data += part
                        observed.append(data.split(b"\r\n", 1)[0])
                        tls.sendall(b"HTTP/1.1 " + reply)

            thread = Thread(target=serve, daemon=True)
            thread.start()
            authorize = Mock(side_effect=[None, PermissionError()] if deny else None)
            req = {
                "method": method,
                "url": "https://" + self.name + "/v1/models",
                "header": {"Authorization": "Bearer sample-value"},
            }
            with (
                patch.object(
                    checks,
                    "_endpoint",
                    return_value=(
                        socket.AF_INET,
                        socket.SOCK_STREAM,
                        0,
                        "",
                        listener.getsockname(),
                    ),
                ),
                patch.object(ssl, "create_default_context", return_value=self.client),
                patch.dict(os.environ, HTTPS_PROXY="http://proxy.example.com"),
            ):
                try:
                    return checks.exchange(req, authorize)
                finally:
                    thread.join(5)
                    self.assertFalse(thread.is_alive())
                    self.assertEqual(
                        observed, [] if deny else [method.encode() + b" /v1/models HTTP/1.1"]
                    )
                    self.assertEqual(authorize.call_count, 2)

    def test_https_reads_one_response_and_never_follows_a_redirect(self):
        for frame in (
            b"Content-Length: 2\r\nConnection: close\r\n\r\n{}",
            b"Transfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n",
            b"Connection: close\r\n\r\n{}",
        ):
            self.assertEqual(self.send(b"200 OK\r\n" + frame), {"status_code": 200, "body": "{}"})
        for code in (301, 302, 303, 307, 308, 429):
            raw = str(code).encode() + b" Other\r\nLocation: /next\r\nContent-Length: 0\r\n\r\n"
            self.assertEqual(self.send(raw), {"status_code": code})
        with self.assertRaises(PermissionError):
            self.send(b"", deny=True)
        for size in (3, 131073):
            with self.assertRaises(ValueError):
                self.send(
                    b"200 OK\r\nContent-Length: " + str(size).encode() + b"\r\n\r\n{}", "POST"
                )
