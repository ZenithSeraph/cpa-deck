from copy import deepcopy
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric import rsa
import jwt

from cpa_deck.managed import settings
from tests.managed_support import config_text, configure, registry_row


def setUpModule():
    global cfg, server
    temp = TemporaryDirectory()
    unittest.addModuleCleanup(temp.cleanup)
    cfg = configure(temp.name)
    unittest.addModuleCleanup(setattr, settings, "_active", None)
    from cpa_deck.managed import server


class SettingsTests(unittest.TestCase):
    def test_startup_checks_member_state_before_starting_the_monitor(self):
        from dataclasses import replace
        from cpa_deck.managed import preflight, pool_registry

        tmp = Path(self.enterContext(TemporaryDirectory()))
        paths = replace(
            cfg.paths,
            database=str(tmp / "jobs.db"),
            key_meta=str(tmp / "members.json"),
            jobs=str(tmp),
        )
        Path(paths.database).touch()
        for item in (
            patch.object(preflight, "current", return_value=replace(cfg, paths=paths)),
            patch.object(preflight, "trusted"),
            patch.object(preflight, "validate_roster", return_value="example"),
            patch.object(preflight, "validate_task_owners"),
            patch.object(preflight, "proxy_tokens"),
            patch.object(preflight, "check_database"),
            patch.object(pool_registry, "load_registry", return_value=server.peer_policy.REGISTRY),
            patch.object(server, "CLIPROXY_STACKS", []),
            patch("builtins.print"),
        ):
            self.enterContext(item)
        for key in ("_issueTemplates", "_idleMembers", "_members"):
            Path(paths.key_meta).write_text(json.dumps({key: []}), encoding="utf-8")
            for startup in (True, False):
                with self.assertRaises(settings.ValidationError):
                    preflight.check(startup=startup)
        meta = {
            "_idleMembers": {},
            "_issueTemplates": {},
            "_operations": {"first": {"pool": "8317", "status": "reconcile_required"}},
        }
        Path(paths.key_meta).write_text(json.dumps(meta), encoding="utf-8")
        with self.assertRaisesRegex(settings.ValidationError, "outstanding"):
            preflight.check()
        preflight.check(startup=True)
        with (
            patch.object(server, "ManagedServer") as listener,
            patch.object(server.ops_runtime, "db"),
            patch.object(server, "start_quota_scheduler"),
            patch.object(server.ops_runtime, "start_monitor") as monitor,
        ):
            server.serve()
            monitor.assert_called_once()
            self.assertIs(monitor.call_args.kwargs["check_members"], server.reconcile_members)
            listener.return_value.__enter__.return_value.serve_forever.assert_called_once()

    def test_native_console_projection_preserves_only_intended_fields(self):
        from cpa_deck.managed.native_panel_config import render
        import yaml

        secret = secrets.token_hex(28)
        doc = {
            "config-version": 8,
            "server": {"host": secret, "port": 8317},
            "routing": {"strategy": "fill-first"},
            "management": {"allow-remote": False, "secret-key": secret},
            "access": {"api-keys": [secret]},
            "plugins": {"enabled": False, "private": secret},
        }
        for full in (True, False):
            body, meta = render(doc, full)
            self.assertNotIn(secret, body.decode() + meta)
            projected = yaml.safe_load(body)
            self.assertEqual(projected["routing"]["strategy"], "fill-first")
            self.assertEqual(json.loads(meta)["keyCount"], 1)
            self.assertEqual("server" in projected, full)
            self.assertEqual("management" in projected, full)
            if full:
                self.assertEqual(projected["plugins"], {"enabled": False})
        with self.assertRaises(ValueError):
            render({}, True)

    def test_setup_validates_first_pool_in_the_active_registry_context(self):
        from dataclasses import replace
        from cpa_deck.managed import seed

        new = replace(cfg, site=replace(cfg.site, existing_ports={}, bridge="192.0.2.1"))
        with patch.object(settings, "_active", new):
            self.assertEqual(seed.first_registry(new, "spruce")["pools"][0]["port"], 8400)
            for slug in ("root", "bad/name", "../pool", ""):
                with self.assertRaises(ValueError):
                    seed.first_registry(replace(new, public=settings.Public()), slug)

    def test_first_pool_writes_real_config_and_units_without_a_reference_pool(self):
        from dataclasses import replace
        import yaml
        from cpa_deck.managed import pool_service as svc, seed

        with TemporaryDirectory() as tmp:
            local = Path(tmp)
            paths = replace(
                cfg.paths,
                config_root="/config",
                data_root="/data",
                native_root="/native",
                keeper_root="/keeper",
                cpa_binary="/usr/local/bin/example-cpa",
            )
            site = replace(cfg.site, bridge="192.0.2.1", existing_ports={})
            new = replace(cfg, site=site, paths=paths)
            with (
                patch.object(settings, "_active", new),
                patch.object(svc, "P", paths),
                patch.object(svc, "S", site),
                patch.object(svc, "CONFIG", new),
                patch.object(svc, "ROOT", local),
                patch.object(svc, "BRIDGE", site.bridge),
                patch.object(svc.os, "chown", create=True),
                patch.object(svc, "_run") as run,
                patch.object(svc, "_artifacts", side_effect=AssertionError),
            ):
                pool = seed.first_registry(new, "spruce")["pools"][0]
                p = svc._Pool(pool)
                for path in (*p.dirs, *p.units):
                    self.assertTrue(path.is_relative_to(local))
                    path.parent.mkdir(parents=True, exist_ok=True)
                plugin = local / "plugin"
                page = local / "page"
                plugin.write_bytes(b"sample")
                page.write_bytes(b"<title>sample</title>")
                self.addCleanup(svc._pending.pop, p.slug, None)
                svc.provision(pool, seed=(plugin, page, seed.IMAGE, 0, 0))
                config = yaml.safe_load((p.config / "config.yaml").read_text())
                self.assertEqual(config["server"], dict(host="127.0.0.1", port=8400))
                self.assertTrue(config["management"]["disable-auto-update-panel"])
                self.assertEqual(len(config["access"]["api-keys"]), 1)
                self.assertTrue(config["plugins"]["enabled"])
                self.assertEqual(p.binary.read_bytes(), plugin.read_bytes())
                self.assertEqual(p.page.read_bytes(), page.read_bytes())
                container = json.loads(p.compose.read_text())["services"]["keeper"]
                self.assertEqual(
                    (container["image"], container["pull_policy"]), (seed.IMAGE, "never")
                )
                self.assertEqual(container["ports"], ["127.0.0.1:8410:8080"])
                self.assertIn("ExecStart=" + p.cpa_cmd, p.units[0].read_text())
                self.assertIn("ExecStart=" + p.relay_cmd, p.units[1].read_text())
                self.assertNotIn(config["access"]["api-keys"][0], p.units[0].read_text())
                run.assert_called_once_with(
                    "docker", "compose", "-f", str(p.compose), "config", "--quiet"
                )
                svc.commit_create(pool)

    def test_strict_features_and_example(self):
        base = config_text()

        def read(text):
            return settings.parse(text.encode(), "/etc/cpa-deck/managed.toml")

        self.assertFalse(any(vars(read(base).features).values()))
        for bad in [
            "port=0",
            "portal_port=18741",
            'bridge="127.0.0.1"',
            "[features]\nnative_write=true",
            "[features]\nquota_guard=true",
            "[features]\nhost=1",
            "[features]\nkeys=true",
            "[features]\nadmin=true",
            "[features]\nprices=true",
            "[features]\nactions=true",
            "[features]\ndiagnostics=true",
            "[paths]\nroster='/etc/../file'",
            "[paths]\ninternal_root='/var/www;include'",
            "[public]\nminimum=0",
            "[public]\naliases=true",
            "[public]\npools=['a/b']",
            "[gateway]\npublic_cache='bad;name'",
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                read(base + bad)
        example = (Path(__file__).resolve().parents[1] / "examples" / "managed.toml").read_text()
        with self.assertRaises(ValueError):
            read(example)
        read(
            example.replace(
                "replace-with-the-64-character-application-audience", secrets.token_hex(32)
            )
        )

    def test_system_health_excludes_unit_names_and_separates_maintenance(self):
        from dataclasses import replace

        names = ["example-background.service", "example-worker.service"]
        summary = server.build_service_summary([], [], names)
        with patch.object(server, "run_cmd", return_value=(True, "", "", "")):
            risks = server.get_recent_risk_summary(names)
        self.assertEqual(summary["failedUnits"], 2)
        self.assertNotIn("failedUnitNames", risks)
        self.assertNotIn("failedUnitNames", summary)
        row = dict(title="Billing", detail="Update check failed")
        with (
            patch.object(server, "P", replace(cfg.paths, maintenance_alerts="example")),
            patch.object(server, "read_text", return_value=json.dumps([row, row])),
        ):
            result = server.build_system_alerts(
                dict(
                    services=summary,
                    risks=risks,
                    network=dict(ok=True),
                    maintenance=dict(rebootRequired=True),
                )
            )
        self.assertEqual(
            [item["kind"] for item in result], ["host-note", "host-note", "maintenance"]
        )
        self.assertNotIn("example-worker", json.dumps(result))

    def test_credential_includes_are_private_new_and_independent(self):
        from contextlib import redirect_stdout
        from io import StringIO
        import os
        from cpa_deck.managed import preflight

        with TemporaryDirectory() as tmp, patch.object(preflight, "trusted") as trusted:
            root = Path(tmp)
            ops = root / "proxy.key"
            portal = root / "portal.key"
            from dataclasses import replace

            paths = replace(cfg.paths, ops_proof=str(ops), portal_proof=str(portal))
            trusted.return_value.st_mode = 0o600
            trusted.return_value.st_size = 64
            first, second = secrets.token_hex(32), secrets.token_hex(32)
            ops.write_text(first)
            portal.write_text(first)
            dest = root / "out"
            with patch.object(preflight, "current", return_value=replace(cfg, paths=paths)):
                with self.assertRaisesRegex(ValueError, "independent"):
                    preflight.render_includes(dest)
                self.assertFalse(dest.exists())
                portal.write_text(second)
                output = StringIO()
                with redirect_stdout(output):
                    preflight.render_includes(dest)
                with self.assertRaises(FileExistsError):
                    preflight.render_includes(dest)
                for path, header, token in (
                    (paths.proxy_include, "Proxy", first),
                    (paths.portal_include, "Portal", second),
                ):
                    include = dest / Path(path).name
                    self.assertEqual(
                        include.read_text(), f'proxy_set_header X-Ops-{header}-Proof "{token}";\n'
                    )
                    self.assertNotIn(token, output.getvalue())
                    if os.name == "posix":
                        self.assertEqual(include.stat().st_mode & 0o777, 0o600)

    def test_public_code_is_not_a_new_service_or_another_grant(self):
        from cpa_deck.managed import gateway, pool_registry as reg, peer_policy

        old = reg.load_registry()
        before = gateway.files(old)
        current = reg.registry_version(old)
        named, _ = reg.plan_change(old, "edit", "spruce", "Trial", display="North", code="spruce")
        self.assertEqual(gateway.files(named), before)
        new, item = reg.plan_change(
            named, "edit", "spruce", "Example", display="North", code="brook"
        )
        self.assertEqual(reg.registry_version(old), current)
        self.assertEqual(item["slug"], "spruce")
        self.assertEqual(item["name"], "SPRUCE")
        self.assertEqual(item["port"], 8317)
        self.assertEqual(item["retiredCodes"], ["spruce"])
        self.assertEqual(item["billingIntroducedAt"], old["pools"][0]["billingIntroducedAt"])
        self.assertEqual(new["pools"][1], old["pools"][1])
        after = gateway.files(new)
        api = after[Path(cfg.paths.gateway_api)].decode()
        self.assertIn("/api/brook/v1/", api)
        self.assertNotIn("/api/spruce/", api)
        self.assertIn('X-Ops-Pool "spruce"', api)
        self.assertIn("127.0.0.1:8317", api)
        self.assertEqual(
            before[Path(cfg.paths.gateway_portal)], after[Path(cfg.paths.gateway_portal)]
        )
        public = after[Path(cfg.paths.gateway_public)].decode()
        self.assertIn("/ops-public-api/brook/status", public)
        self.assertNotIn("/spruce/", public)
        self.assertNotIn("/ocean/", public)
        pools = peer_policy.active_directory(new)
        stacks, _, _ = server.pool_routes(pools)
        with (
            patch.object(peer_policy, "POOLS", pools),
            patch.object(server, "CLIPROXY_STACKS", stacks),
        ):
            self.assertEqual(stacks[0]["name"], "North")
            self.assertEqual(stacks[0]["unit"], "spruce")
            self.assertIsNone(server.stack_by_id("North"))
            self.assertIsNone(peer_policy.canonical_pool("brook"))
            self.assertTrue(
                peer_policy.can_admin(
                    {"globalAdmin": False, "poolRoles": {"spruce": "admin"}, "enabled": True},
                    "spruce",
                )
            )
            self.assertEqual(stacks[0]["apiExternalUrl"], "https://api.example.com/api/brook/v1")
            self.assertEqual(
                [p["publicSlug"] for p in server.public_pool_directory()["pools"]], ["brook"]
            )
            shown = server.public_stack_status(dict(id="8317"))
            self.assertEqual(shown["publicSlug"], "brook")
            for missing in ("spruce", "ocean"):
                with self.assertRaises(ValueError):
                    server.build_public_status_payload(missing)
            with (
                patch.object(server, "get_status_collection", return_value={"generatedAt": 123}),
                patch.object(server, "get_pool_usage", return_value={}),
            ):
                self.assertEqual(
                    server.build_public_status_payload("brook")["stacks"][0]["id"], "brook"
                )
        again, _ = reg.plan_change(new, "edit", "spruce", "", display="North", code="bay")
        for wrong in ("brook", "bay", "spruce", "admin", "x", "a/b", "https://example.com"):
            with self.assertRaises(ValueError):
                reg.plan_change(again, "edit", "ocean", "", display="South", code=wrong)
            with self.assertRaises(ValueError):
                reg.plan_change(again, "create", wrong)
        for wrong in (
            "North",
            "spruce",
            "8317",
            "<tag>",
            "contact@example.com",
            "\\n",
            "x" * 41,
            None,
        ):
            with self.assertRaises(ValueError):
                reg.plan_change(again, "edit", "ocean", "", display=wrong, code="lake")
        off, _ = reg.plan_change(again, "disable", "spruce")
        renamed, _ = reg.plan_change(off, "edit", "spruce", "", display="SPRUCE", code="spruce")
        self.assertEqual(gateway.files(off), gateway.files(renamed))
        on, _ = reg.plan_change(renamed, "enable", "spruce")
        self.assertEqual(gateway.files(on), before)
        self.assertEqual(on["pools"][0]["retiredCodes"], ["brook", "bay"])

    def test_old_management_templates_match_the_012_release(self):
        from dataclasses import replace
        from cpa_deck.managed import gateway, pool_registry as reg

        # Captured using the 0.12.0 renderer and the same two synthetic pools.
        old = reg.load_registry()
        new, _ = reg.plan_change(old, "edit", "spruce", "Example", display="North", code="brook")
        new, _ = reg.plan_change(new, "disable", "ocean")
        for data, enabled, disabled in (
            (
                old,
                "2776e9533b5b020e820b8d78d9cce58037e90fdc8fed87631fcdd06785c2e2f1",
                "85e6a06cccb8673cf8dc58ebf42c07fbde3f52d388399d3993c7f8cad3d23570",
            ),
            (
                new,
                "37b97a115612be36b5fdbf758fe12b900be96ab0294497b997fcf6e0601eab92",
                "0139e8bfd8bfe60eefeb04d07605a5cd80634841ce152f6b46a669b6a9e56549",
            ),
        ):
            for native, expected in ((True, enabled), (False, disabled)):
                modes = replace(cfg.features, native=native)
                with patch.object(gateway, "CONFIG", replace(cfg, features=modes)):
                    raw = gateway._portal(gateway._active(data), legacy=True)
                    self.assertEqual(sha256(raw).hexdigest(), expected)

    def test_management_page_locations_do_not_grant_native_or_export_extra_files(self):
        from dataclasses import replace
        from cpa_deck.managed import gateway, pool_registry as reg

        data, _ = reg.plan_change(
            reg.load_registry(), "edit", "spruce", "Example", display="North", code="brook"
        )
        data, _ = reg.plan_change(data, "disable", "ocean")
        for native in (True, False):
            modes = replace(cfg.features, native=native)
            with patch.object(gateway, "CONFIG", replace(cfg, features=modes)):
                view = gateway.files(data)
                portal = view[Path(cfg.paths.gateway_portal)].decode()
                previous = gateway._portal(gateway._active(data), legacy=True).decode()
            self.assertNotIn("/portal-home", previous)
            self.assertIn("/portal-entry;", previous)
            self.assertNotIn("workspace:spruce", previous)
            self.assertNotIn("workspace(?:", previous)
            self.assertNotIn("/portal-entry;", portal)
            self.assertIn("/portal-home;", portal)
            self.assertNotIn("/pools/brook/", portal)
            self.assertNotIn("/pools/ocean/", portal)
            self.assertNotIn("workspace:ocean", portal)
            self.assertIn('X-Ops-Portal-Scope "workspace:spruce"', portal)
            self.assertIn(
                "auth_request_set $cpa_deck_policy $upstream_http_x_deck_page_policy;", portal
            )
            self.assertNotIn("$cpa_deck_policy", previous)
            self.assertIn('X-Ops-Portal-Scope "pool:spruce"', portal)
            self.assertNotIn("/pools/spruce/admins.", portal)
            self.assertNotIn("/pools/spruce/upstream.", portal)
            self.assertNotIn("/ops/pools/spruce/app.js", portal)
            self.assertNotIn("/ops/app.js", portal)
            self.assertNotIn("location = /ops/", portal)
            self.assertNotIn("location = /ops ", portal)
            self.assertNotIn('location ~ "^/ops', portal)
            self.assertNotRegex(portal, r"/portal-workspace(?:[/?;\s]|$)")
            self.assertIn("location = /pools/portal-workspace.css {", portal)
            self.assertIn("location / { return 404; }", portal)
            self.assertIn("return 403 ", portal)
            self.assertNotIn("location = /pools/", view[Path(cfg.paths.gateway_public)].decode())
            self.assertNotIn("/pools/spruce/", view[Path(cfg.paths.gateway_api)].decode())

            def location(path):
                start = f"    location = {path} {{\n"
                self.assertEqual(portal.count(start), 1, path)
                return portal.split(start)[1].split("\n    }")[0]

            for prefix, scope in (
                ("/admin/", "global"),
                ("/pools/", "any"),
                ("/pools/spruce/", "workspace:spruce"),
            ):
                for name in ("", "styles.css", "pool-select.js" if scope == "any" else "app.js"):
                    block = location(prefix + name)
                    self.assertIn("^(GET|HEAD)$", block)
                    self.assertIn("auth_request " + gateway.auth_uri(scope) + ";", block)
                    self.assertIn(gateway.OPS_GZIP.rstrip("\n"), block.splitlines())
                    self.assertEqual("@deck_entry" in block, not name)
                    self.assertEqual("auth_request_set $cpa_deck_policy" in block, not name)
            for path in ("/", "/account/"):
                block = location(path)
                self.assertIn("proxy_pass_request_body off;", block)
                self.assertIn('proxy_set_header Authorization "";', block)
                self.assertIn('proxy_set_header Cookie "";', block)
                self.assertIn("^(GET|HEAD)$", block)
                self.assertIn("@deck_entry", block)
            self.assertNotIn("location = /ops-pool-api/spruce/workspace/", portal)
            self.assertIn(
                'if ($uri ~ "^/ops-pool-api/spruce/workspace(?:$|/(?!upstream[.](js|css)$))") '
                "{ return 404; }",
                portal,
            )
            self.assertNotIn("workspace/", location("/ops-pool-api/spruce/status"))
            self.assertIn("$cpa_deck_language;", location("/pools/spruce"))
            self.assertIn("/ops-api/account-security;", location("/account/"))
            self.assertNotIn("@deck_entry", location("/ops-pool-api/spruce/status"))
            native_path = "/pool-native/spruce/management.html"
            if native:
                original = location(native_path)
                self.assertIn("auth_request " + gateway.auth_uri("pool:spruce"), original)
                self.assertNotIn("@deck_entry", original)
            else:
                self.assertNotIn(native_path, portal)

    @unittest.skipUnless(__import__("os").name == "posix", "Linux lifecycle")
    def test_public_gateway_preserves_the_installed_generation(self):
        from dataclasses import replace
        from contextlib import redirect_stdout
        from io import StringIO
        from cpa_deck.managed import gateway, preflight, lifecycle as life, pool_registry as reg

        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        paths = replace(
            cfg.paths,
            gateway_api=str(root / "api"),
            gateway_portal=str(root / "portal"),
            gateway_public=str(root / "public"),
        )
        self.enterContext(patch.object(gateway, "P", paths))
        old = reg.load_registry()
        new, _ = reg.plan_change(old, "edit", "spruce", "Example", display="North", code="brook")
        public = Path(paths.gateway_public)
        current = gateway.files(old)
        block = gateway._ROBOTS_LOCATION.encode()
        self.assertEqual(current[public].count(block), 2)
        self.assertIn(b"location = /robots.txt", block)
        self.assertIn(b"default_type text/plain;", block)
        self.assertIn(b"^(GET|HEAD)$", block)
        self.assertIn(b'return 200 "User-agent: *\\nDisallow: /\\n";', block)
        self.assertNotIn(b"add_header", block)
        self.assertIn(b'X-Robots-Tag "noindex,', current[public])
        for path, body in current.items():
            self.assertEqual(b"robots.txt" in body, path == public)
        with patch.object(
            gateway, "CONFIG", replace(cfg, site=replace(cfg.site, public_host=None))
        ):
            self.assertNotIn(public, gateway.files(old))
        marker = root / "registry"
        self.enterContext(patch.object(reg, "REGISTRY_PATH", marker))
        self.enterContext(
            patch.object(reg, "load_registry", side_effect=lambda: json.loads(marker.read_bytes()))
        )
        self.enterContext(patch.object(preflight, "trusted"))
        idle = self.enterContext(patch.object(life, "idle"))
        self.enterContext(patch.object(life, "reload_ops"))
        cmd = self.enterContext(patch.object(life, "command"))
        for legacy in (False, True):
            marker.write_bytes(life.encode(old))
            for path, body in current.items():
                path.write_bytes(body.replace(block, b"") if legacy else body)
            original = public.read_bytes()
            result = StringIO()
            with redirect_stdout(result):
                preflight.validate_gateway(old)
            self.assertEqual(len(result.getvalue().splitlines()), len(current))
            self.assertIn(sha256(original).hexdigest(), result.getvalue())
            self.assertEqual(life.current(old)[public], original)
            for damaged in (original + b" ", current[public].replace(block, b"", 1)):
                public.write_bytes(damaged)
                with redirect_stdout(StringIO()), self.assertRaises(settings.ValidationError):
                    preflight.validate_gateway(old)
                with self.assertRaises(life.Conflict):
                    life.current(old)
            public.write_bytes(original)
            changed = original + b"# separate edit\n"
            idle.side_effect = lambda: public.write_bytes(changed)
            with self.assertRaises(life.Conflict):
                life.publish(old, new)
            idle.side_effect = None
            self.assertEqual(public.read_bytes(), changed)
            self.assertEqual(reg.load_registry(), old)
            public.write_bytes(original)
            cmd.side_effect = [None, OSError("reload"), None, None]
            with self.assertRaises(OSError):
                life.publish(old, new)
            self.assertEqual(public.read_bytes(), original)
            self.assertEqual(reg.load_registry(), old)
            cmd.side_effect = None
            life.publish(old, new)
            self.assertEqual(life.current(new)[public], original.replace(b"spruce", b"brook"))
            self.assertEqual(public.read_bytes().count(block), 0 if legacy else 2)
        with redirect_stdout(StringIO()):
            preflight.validate_gateway(new, root / "preview")
        self.assertEqual((root / "preview" / public.name).read_bytes(), gateway.files(new)[public])

    def gateway_cli(self, config):
        from cpa_deck.managed import __main__ as cli
        from cpa_deck.managed import gateway, preflight

        self.enterContext(patch.object(gateway, "P", config.paths))
        self.enterContext(patch.object(gateway, "CONFIG", config))
        self.enterContext(patch.object(preflight, "trusted"))
        self.enterContext(patch.object(cli, "load", return_value=config))
        self.enterContext(patch.object(cli, "activate"))
        self.enterContext(patch.object(cli, "sys", platform="linux"))
        self.enterContext(patch.object(cli.os, "umask"))
        self.enterContext(patch.dict(os.environ))
        output = self.enterContext(patch("builtins.print"))

        def run(*args):
            output.reset_mock()
            cli.run(["--config", "test.toml", *map(str, args)])
            return output

        return run

    def test_wizard_gateway_is_verified_and_previewed_without_api_or_public_vhosts(self):
        from dataclasses import replace
        from cpa_deck.managed import gateway, pool_registry as reg

        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        portal = root / "portal.conf"
        private = replace(
            cfg,
            paths=replace(cfg.paths, gateway_portal=str(portal), gateway_api=str(root / "api")),
            site=replace(cfg.site, portal_port=18743, public_host=""),
            features=replace(cfg.features, lifecycle=False),
        )
        run = self.gateway_cli(private)
        data = reg.load_registry()
        legacy = gateway._portal(gateway._active(data), legacy=True).replace(
            b"access_log /var/log/nginx/cpa-portal-access.log cpa_local_portal;", b"access_log off;"
        )
        portal.write_bytes(legacy)
        run("verify-gateway", "private").assert_called_once_with(
            "Gateway", portal.name, sha256(legacy).hexdigest()
        )
        preview = root / "preview"
        run("render-gateway", preview, "private")
        self.assertEqual(portal.read_bytes(), legacy)
        self.assertEqual(list(preview.iterdir()), [preview / portal.name])
        current = (preview / portal.name).read_bytes()
        self.assertIn(b"/portal-home;", current)
        self.assertIn(b"listen 127.0.0.1:18743;", current)
        self.assertNotIn(b"/var/log/", current)
        self.assertEqual(current, gateway.private_portal(data))
        portal.write_bytes(current)
        run("verify-gateway", "private").assert_called_once_with(
            "Gateway", portal.name, sha256(current).hexdigest()
        )
        for other in (
            replace(private, features=replace(private.features, lifecycle=True)),
            replace(private, site=replace(private.site, public_host="usage.example.com")),
            replace(private, site=replace(private.site, portal_port=18742)),
        ):
            with (
                patch.object(gateway, "CONFIG", other),
                self.assertRaises(settings.ValidationError),
            ):
                run("verify-gateway", "private")
        portal.write_bytes(legacy + b" ")
        with self.assertRaisesRegex(settings.ValidationError, "gateway mismatch"):
            run("render-gateway", root / "rejected", "private")
        self.assertFalse((root / "rejected").exists())
        self.assertFalse((root / "api").exists())

    def test_scoped_gateway_preview_checks_all_active_files_and_writes_only_one(self):
        from dataclasses import replace
        from cpa_deck.managed import gateway, pool_registry as reg

        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        api, portal, public = (root / name for name in ("api", "portal", "public"))
        paths = replace(
            cfg.paths, gateway_api=str(api), gateway_portal=str(portal), gateway_public=str(public)
        )
        run = self.gateway_cli(replace(cfg, paths=paths))
        data = reg.load_registry()
        fresh = gateway.files(data)
        installed = {
            api: fresh[api],
            portal: gateway._portal(gateway._active(data), legacy=True),
            public: fresh[public].replace(gateway._ROBOTS_LOCATION.encode(), b""),
        }
        for path, value in installed.items():
            path.write_bytes(value)

        def preview(folder, scope):
            return run("render-gateway", folder, scope)

        for key in (portal, public):
            destination = root / ("new-" + key.name)
            output = preview(destination, key.name)
            self.assertEqual(list(destination.iterdir()), [destination / key.name])
            self.assertEqual((destination / key.name).read_bytes(), fresh[key])
            output.assert_called_once_with("Gateway", key.name, sha256(fresh[key]).hexdigest())
            with self.assertRaises(settings.ValidationError):
                preview(destination, key.name)
        self.assertEqual({p: p.read_bytes() for p in installed}, installed)
        rejected = root / "rejected"
        for scope in ("api", "unknown", "../portal"):
            with self.assertRaises(settings.ValidationError):
                preview(rejected, scope)
        with (
            patch.object(gateway, "CONFIG", replace(cfg, site=replace(cfg.site, public_host=None))),
            self.assertRaises(settings.ValidationError),
        ):
            preview(rejected, "public")
        public.write_bytes(installed[public] + b" ")
        with self.assertRaisesRegex(settings.ValidationError, "gateway mismatch"):
            preview(rejected, "portal")
        self.assertFalse(rejected.exists())

    @unittest.skipUnless(__import__("os").name == "posix", "Linux lifecycle")
    def test_portal_and_public_layouts_migrate_independently(self):
        from contextlib import redirect_stdout
        from dataclasses import replace
        from io import StringIO
        from cpa_deck.managed import gateway, lifecycle as life, pool_registry as reg, preflight

        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        portal, public, marker = (root / name for name in ("portal", "public", "registry"))
        paths = replace(
            cfg.paths,
            gateway_api=str(root / "api"),
            gateway_portal=str(portal),
            gateway_public=str(public),
        )
        self.enterContext(patch.object(gateway, "P", paths))
        old = reg.load_registry()
        new, _ = reg.plan_change(old, "create", "garden")
        self.enterContext(patch.object(reg, "REGISTRY_PATH", marker))
        self.enterContext(
            patch.object(reg, "load_registry", side_effect=lambda: json.loads(marker.read_bytes()))
        )
        self.enterContext(patch.object(preflight, "trusted"))
        self.enterContext(patch.object(life, "idle"))
        self.enterContext(patch.object(life, "reload_ops"))
        run = self.enterContext(patch.object(life, "command"))
        for legacy in (True, False):
            for robots in (None, False, True):
                site = cfg.site if robots is not None else replace(cfg.site, public_host=None)
                with (
                    self.subTest(legacy=legacy, robots=robots),
                    patch.object(gateway, "CONFIG", replace(cfg, site=site)),
                ):
                    marker.write_bytes(life.encode(old))
                    original = gateway._portal(gateway._active(old), legacy=legacy)
                    mapping = gateway.files(old)
                    mapping[portal] = original
                    self.assertEqual(public in mapping, robots is not None)
                    if robots is False:
                        directive = gateway._ROBOTS_LOCATION.encode()
                        mapping[public] = mapping[public].replace(directive, b"")
                    for path, value in mapping.items():
                        path.write_bytes(value)
                    out = StringIO()
                    with redirect_stdout(out):
                        preflight.validate_gateway(old)
                    self.assertIn(sha256(original).hexdigest(), out.getvalue())
                    partial = (
                        original.replace(b"/portal-entry;", b"/portal-home;")
                        if legacy
                        else original.replace(b"workspace:spruce", b"pool:spruce")
                    )
                    for damaged in (partial, original + b" "):
                        portal.write_bytes(damaged)
                        with (
                            redirect_stdout(StringIO()),
                            self.assertRaises(settings.ValidationError),
                        ):
                            preflight.validate_gateway(old)
                        with self.assertRaises(life.Conflict):
                            life.current(old)
                    portal.write_bytes(original)
                    run.side_effect = [None, OSError("reload"), None, None]
                    with self.assertRaises(OSError):
                        life.publish(old, new)
                    self.assertEqual(life.current(old), mapping)
                    run.side_effect = None
                    life.publish(old, new)
                    after = life.current(new)
                    expected = gateway._portal(gateway._active(new), legacy=legacy)
                    self.assertEqual(after[portal], expected)
                    self.assertEqual(b"workspace:garden" in expected, not legacy)
                    self.assertEqual(b"/robots.txt" in after.get(public, b""), bool(robots))

    @unittest.skipUnless(__import__("os").name == "posix", "Linux lifecycle")
    def test_pool_edit_validates_owner_and_rolls_back_gateway_without_service_action(self):
        from cpa_deck.managed import lifecycle as life, pool_registry as reg
        from unittest.mock import Mock

        data = reg.load_registry()
        with TemporaryDirectory() as root:
            original = Path(root) / "registry"
            edge = Path(root) / "gateway"
            original.write_bytes(life.encode(data))
            edge.write_bytes(b"spruce")
            request = dict(
                slug="spruce",
                phase="apply",
                action="edit",
                code="brook",
                displayName="North",
                actor="owner",
                version=reg.registry_version(data),
                summary="",
            )

            def generate(registry):
                return {edge: registry["pools"][0].get("code", "spruce").encode()}

            with (
                patch.object(reg, "REGISTRY_PATH", original),
                patch.object(
                    reg,
                    "load_registry",
                    side_effect=lambda: reg.validate_registry(json.loads(original.read_bytes())),
                ),
                patch.object(life, "gateway", side_effect=generate),
                patch.object(life, "idle"),
                patch.object(life, "command") as cmd,
                patch.object(life, "reload_ops") as reload,
                patch.object(life, "service", Mock()) as service,
                patch("cpa_deck.managed.maintenance.allowed", return_value=False) as granted,
            ):
                with self.assertRaises(life.Conflict):
                    life.change(request)
                cmd.assert_not_called()
                granted.return_value = True
                cmd.side_effect = [None, OSError("reload"), None, None]
                with self.assertRaises(OSError):
                    life.change(request)
                self.assertEqual(reg.load_registry(), data)
                self.assertEqual(edge.read_bytes(), b"spruce")
                self.assertEqual(reload.call_args.args[0], data)
                cmd.side_effect = None
                life.change(request)
                self.assertEqual(edge.read_bytes(), b"brook")
                self.assertEqual(service.mock_calls, [])
                with self.assertRaises(life.Conflict):
                    life.change(request)

    @unittest.skipUnless(os.name == "posix", "Linux lifecycle")
    def test_summary_receipts_only_follow_completed_worker_edits(self):
        from cpa_deck.managed import lifecycle as life, pool_registry as reg
        from cpa_deck.managed import portal_admin_roster as roster, summary_receipts as log

        state = Path(self.enterContext(TemporaryDirectory())).resolve()
        path = state / "registry.json"
        path.write_bytes(life.encode(reg.load_registry()))
        journal = state / "summary-receipts.json"
        roster_path = state / "accounts.json"
        owner = "member-" + "1" * 32
        accounts = {"owner@example.com": dict(memberId=owner, globalAdmin=True)}
        roster_path.write_bytes(life.encode(dict(ownerMemberId=owner, accounts=accounts)))
        read_registry = reg.load_registry

        def run(slug, text, display=None):
            current = read_registry(path)
            request = dict(
                actor=owner,
                phase="apply",
                action="edit",
                slug=slug,
                code=slug,
                displayName=display or slug.upper(),
                summary=text,
                version=reg.registry_version(current),
            )
            job = dict(id=secrets.token_hex(12), status="queued", action="edit", request=request)
            life.JOB.write_bytes(life.encode(job))
            self.assertEqual(life.worker(job["id"]), 0)
            return job["id"]

        with (
            patch.object(life, "STATE", state),
            patch.object(life, "JOB", state / "job.json"),
            patch.object(life, "ROSTER", roster_path),
            patch.object(life, "LOCKS", [state / "maintenance.lock", state / "prices.lock"]),
            patch.object(reg, "REGISTRY_PATH", path),
            patch.object(reg, "load_registry", side_effect=lambda: read_registry(path)),
            patch.object(roster, "ROSTER", roster_path),
            patch.object(roster, "read_roster", side_effect=lambda: (roster_path.read_bytes(), {})),
            patch.object(life, "gateway", return_value={}),
            patch.object(life, "idle"),
            patch.object(life, "reload_ops") as reload,
            patch.object(life, "command") as command,
        ):
            run("spruce", "Initial note")
            self.assertFalse(journal.exists())
            original = path.read_bytes()
            base = log.digest(original)
            seed = life.encode(dict(schema=1, baseSha256=base, head=base, records=[]))
            life.atomic(journal, seed)
            first = run("spruce", "First note")
            middle = path.read_bytes()
            second = run("ocean", "Second note")
            raw = journal.read_bytes()
            rows = log.parse(raw, now=int(time.time()))["records"]
            self.assertEqual([row["requestId"] for row in rows], [first, second])
            self.assertEqual(rows[0]["beforeSha256"], base)
            self.assertEqual(rows[0]["afterSha256"], log.digest(middle))
            self.assertEqual(rows[1]["afterSha256"], log.digest(path.read_bytes()))
            self.assertEqual(rows[1]["afterVersion"], reg.registry_version(read_registry(path)))
            self.assertEqual(rows[1]["grantRef"], log.digest(roster_path.read_bytes()))
            self.assertEqual(rows[1]["actorRef"], log.digest(owner.encode()))
            self.assertEqual(rows[1]["poolRef"], log.pool_ref(read_registry(path)["pools"][1]))
            self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
            for private in (owner, "owner@example.com", "Second note", "spruce"):
                self.assertNotIn(private.encode(), raw)
            old = path.read_bytes()
            reload.side_effect = [OSError("synthetic failure"), None]
            new, _ = reg.plan_change(
                read_registry(path), "edit", "ocean", "Failed", code="ocean", display="OCEAN"
            )
            args = dict(request_id=secrets.token_hex(12), actor=owner, slug="ocean")
            with self.assertRaises(OSError):
                life.publish(read_registry(path), new, summary=args)
            self.assertEqual(path.read_bytes(), old)
            self.assertEqual(journal.read_bytes(), raw)
            reload.side_effect = None
            run("ocean", "Combined", "Harbor")
            self.assertEqual(journal.read_bytes(), raw)
            run("spruce", "Cannot bridge a gap")
            self.assertEqual(journal.read_bytes(), raw)
            command.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "Linux lifecycle")
    def test_summary_receipt_refuses_unsafe_files_and_changed_inputs(self):
        from cpa_deck.managed import lifecycle as life, pool_registry as reg
        from cpa_deck.managed import summary_receipts as log

        state = Path(self.enterContext(TemporaryDirectory())).resolve()
        path = state / "registry.json"
        journal = state / "summary-receipts.json"
        data = reg.load_registry()
        new, _ = reg.plan_change(
            data, "edit", "spruce", "New summary", code="spruce", display="SPRUCE"
        )
        before, after = life.encode(data), life.encode(new)
        base = log.digest(before)
        seed = life.encode(dict(schema=1, baseSha256=base, head=base, records=[]))
        args = dict(request_id=secrets.token_hex(12), actor="synthetic", slug="spruce")
        with (
            patch.object(reg, "REGISTRY_PATH", path),
            patch.object(log, "_grant", return_value=("a" * 64, 1)) as grant,
        ):
            path.write_bytes(before)
            life.atomic(journal, seed, 0o644)
            self.assertIsNone(log.prepare(journal, before, after, **args))
            life.atomic(journal, seed)
            link = state / "link"
            link.symlink_to(journal)
            self.assertIsNone(log.prepare(link, before, after, **args))
            (state / "hard").hardlink_to(journal)
            self.assertIsNone(log.prepare(journal, before, after, **args))
            life.atomic(journal, seed)
            self.assertIsNone(log.prepare(journal, before, after, **dict(args, slug="ocean")))
            self.assertIsNone(log.prepare(journal, before, after + b" ", **args))
            pending = log.prepare(journal, before, after, **args)
            self.assertIsNotNone(pending)
            log.finish(pending)
            self.assertEqual(journal.read_bytes(), seed)
            path.write_bytes(after)
            grant.return_value = ("a" * 64, 2)
            log.finish(pending)
            self.assertEqual(journal.read_bytes(), seed)
            grant.return_value = ("a" * 64, 1)
            life.atomic(journal, seed)
            log.finish(pending)
            self.assertEqual(journal.read_bytes(), seed)

    def test_pool_start_timeout_never_overwrites_the_worker_or_frees_a_live_queue(self):
        from subprocess import TimeoutExpired
        from cpa_deck.managed import lifecycle as life

        with (
            TemporaryDirectory() as root,
            patch.object(life, "STATE", Path(root)),
            patch.object(life, "JOB", Path(root) / "job.json") as path,
            patch.object(life, "atomic", lambda p, b: p.write_bytes(b)),
            patch.object(life, "lock"),
            patch.object(life, "command") as command,
        ):
            request = {"action": "disable", "slug": "ocean"}
            for status in ("queued", "running", "succeeded", "failed"):
                with self.subTest(status=status):
                    path.unlink(missing_ok=True)

                    def lost(*args, **kwargs):
                        if status != "queued":
                            life.record(json.loads(path.read_bytes()), status, "worker")
                        raise TimeoutExpired("systemd-run", 6)

                    command.side_effect = lost
                    result = life.submit(request)
                    self.assertEqual(result["status"], status)
                    self.assertNotIn("request", result)
                    saved = json.loads(path.read_bytes())
                    self.assertEqual(saved["status"], status)
                    self.assertEqual(saved["id"], result["id"])
                    if status in ("queued", "running"):
                        with self.assertRaises(life.Conflict):
                            life.submit(request)
            self.assertEqual(command.call_count, 4)
            command.side_effect = FileNotFoundError
            with self.assertRaises(FileNotFoundError):
                life.submit(request)
            self.assertEqual(json.loads(path.read_bytes())["status"], "failed")

    def test_pool_worker_rechecks_owner_for_each_action(self):
        from cpa_deck.managed import lifecycle as life, pool_registry as reg

        data = reg.load_registry()
        paused, _ = reg.plan_change(data, "disable", "ocean")
        for action, slug, directory in (
            ("create", "ridge", data),
            ("disable", "ocean", data),
            ("enable", "ocean", paused),
            ("edit", "spruce", data),
        ):
            changes = (
                dict(displayName="North", code="brook", summary="") if action == "edit" else {}
            )
            request = dict(
                action=action,
                slug=slug,
                actor="former",
                version=reg.registry_version(directory),
                **changes,
            )
            with (
                self.subTest(action=action),
                patch.object(reg, "load_registry", return_value=directory),
                patch("cpa_deck.managed.maintenance.allowed", return_value=False) as allowed,
                patch.object(life, "current") as gateway,
                patch.object(life.service, "preflight") as service,
            ):
                with self.assertRaises(life.Conflict):
                    life.change(request)
                allowed.assert_called_once_with("former")
                gateway.assert_not_called()
                service.assert_not_called()

    def test_pool_submission_binds_the_server_side_owner(self):
        from types import SimpleNamespace

        data = dict(
            action="disable",
            slug="ocean",
            phase="preview",
            version=server.pool_registry.registry_version(server.peer_policy.REGISTRY),
        )
        with patch.object(server.subprocess, "run") as worker:
            self.assertEqual(server.pool_management_change(data)[0], 403)
            self.assertEqual(
                server.pool_management_change(dict(data, actor="other"), "owner")[0], 400
            )
            worker.assert_not_called()
            worker.return_value = SimpleNamespace(returncode=0, stdout='{"ok":true,"message":"ok"}')
            self.assertEqual(server.pool_management_change(data, "owner")[0], 200)
            self.assertEqual(json.loads(worker.call_args.kwargs["input"])["actor"], "owner")
            self.assertNotIn("actor", data)

    def test_registry_and_rendering(self):
        from cpa_deck.managed import gateway, pool_registry as reg

        data = reg.load_registry()
        self.assertEqual(reg.active_pools(), data["pools"])
        for bad in [
            registry_row("ocean", 8317),
            registry_row("admin", 8403),
            registry_row("two", 8412),
        ]:
            with self.assertRaises(ValueError):
                reg.validate_registry(dict(version=1, pools=[*data["pools"], bad]))
        before = reg.registry_version(data)
        new, added = reg.plan_change(data, "create", "garden")
        self.assertNotEqual(reg.registry_version(new), before)
        self.assertEqual(added["port"], 8400)
        self.assertEqual(reg.registry_version(reg.load_registry()), before)
        view = gateway.files(data)
        self.assertEqual(view, gateway.files(data))
        portal = view[Path(cfg.paths.gateway_portal)].decode()
        self.assertIn("127.0.0.1:18742", portal)
        self.assertIn("/pool-native/ocean/", portal)
        self.assertNotIn("/_ops/", portal)
        public = view[Path(cfg.paths.gateway_public)].decode()
        self.assertNotIn("ocean", public)
        self.assertIn("spruce", public)
        self.assertNotIn("/ops-api/", public)
        self.assertNotIn("{P.", public)
        self.assertNotIn("0.0." + "0.0:", public)

    def test_managed_db_read_only_compatibility(self):
        from cpa_deck.managed import ops_runtime, preflight

        with ops_runtime.db() as db:
            db.execute(
                "insert into codex_quota_pauses values (?,?,?,?,?,?,?,?)",
                ("8317", "example", "hash", "sample", 1, "[]", "value", 0),
            )
        file = Path(ops_runtime.DB_PATH)
        before = file.read_bytes()
        with patch.object(preflight, "trusted"):
            preflight.check_database(file)
        self.assertEqual(before, file.read_bytes())
        with ops_runtime.db() as db:
            db.execute("delete from codex_quota_pauses where auth_index='example'")


def report(*, sparse=True, active=("alpha", "beta", "idle"), limit=None):
    """Two periods, duplicate labels, a historical key and a real zero-cost request."""

    def stat(n, cost, day=True):
        row = {"last_seen": "2026-01-07T12:15:00Z"}
        for h in (24, 72):
            count = n if day or h == 72 else 0
            row[f"requests_{h}h"] = count
            row[f"successes_{h}h"] = count
            row[f"total_tokens_{h}h"] = count * 20
            row[f"money_{h}h"] = (
                server.billing_usage.unknown(count)
                if cost is None and count
                else server.billing_usage.known(cost if count else 0)
            )
        return row

    rows = {"alpha": stat(2, 1), "beta": stat(1, 0, False), "past": stat(1, None)}
    models = {
        "blue": {"alpha": rows["alpha"], "past": rows["past"]},
        "gold": {"beta": rows["beta"]},
    }
    data = dict(available=True, stats=rows, modelStats=models, historicalKeys={})
    meta = {"8317": {server.key_id(k): {"alias": "same"} for k in ("alpha", "beta")}}
    with (
        patch.object(server, "sqlite_connect_ro", side_effect=OSError),
        patch.object(server, "billing_request", return_value={}),
        patch.object(server.billing_usage, "read_usage", return_value=data),
    ):
        return server.usage_key_summary(
            "",
            active,
            "8317",
            limit,
            meta,
            {24: "2026-01-08T00:00:00Z", 72: "2026-01-06T00:00:00Z"},
            sparse_models=sparse,
        )


class RankingTests(unittest.TestCase):
    def test_short_model_totals_require_a_complete_finite_recorded_cost(self):
        from cpa_deck.managed.rankings import _ranking_window

        full = server.billing_usage.known(0)
        window = dict(available=True, requests=1, successRate=100, money=full)
        self.assertEqual(_ranking_window(window), dict(requests=1, successRate=100, recordedUsd=0))
        missing = full.copy()
        del missing["amountUsd"]
        for cost in (
            missing,
            None,
            "unknown",
            dict(full, basis="current-reference-estimate"),
            dict(full, excludedRequests=1),
            dict(full, excludedRequests=False),
            dict(full, unpricedRequests=0.0),
            dict(full, unpricedRequests=False),
            dict(full, unpricedRequests=2),
            dict(full, complete=False),
            dict(full, currency="EUR"),
            *(dict(full, amountUsd=value) for value in (None, True, "", -1, 1e31, float("nan"))),
        ):
            original = dict(window, money=cost)
            self.assertIs(_ranking_window(original), original)

    def test_pool_ranking_projection_matches_the_full_whitelist(self):
        full = server.billing_usage.known(0.375)
        window = dict(available=True, requests=2, successRate=50, money=full)
        private = {"hidden": "not-for-the-pool"}
        row = dict(
            keyId="key", label="Example", alias="Account", memberId="member", usage24h=window
        )

        def project(item, abbreviated):
            group = dict(items=[item])
            usage = server.pool_key_usage(dict(modelUsage=[group]), summary=abbreviated)
            data = dict(cliproxyStacks=[dict(keyUsage=usage)])
            server.compact_status_rankings(data, summary=True)
            return usage["modelUsage"][0]["items"][0]

        for override in (
            None,
            private,
            2,
            window,
            dict(window, available=False),
            dict(window, requests=private),
            dict(window, successRate=[private]),
            dict(window, money=dict(full, amountUsd=private)),
            dict(window, money=dict(full, amountUsd="0.375")),
            dict(window, money=dict(full, amountUsd=10**30 + 1)),
            dict(window, money=dict(full, unpricedRequests=False)),
            dict(window, money=dict(full, unpricedRequests=0.0)),
            dict(window, money=dict(full, excludedRequests=False)),
            dict(window, money=dict(full, currency="EUR")),
            dict(window, money=server.money_usage.known(3)),
            dict(window, money=server.billing_usage.known(2, 1)),
        ):
            item = dict(row, usage72h=override, label=private, displayKey="Safe", note=private)
            expected = project(item, False)
            self.assertEqual(project(item, True), expected)
            self.assertNotIn("not-for-the-pool", str(expected))
            self.assertNotIn("memberId", expected)

        with patch.object(server, "pool_usage_window", wraps=server.pool_usage_window) as detailed:
            compact = project(dict(row, usage72h=window), True)
            self.assertEqual(compact["usage72h"]["recordedUsd"], 0.375)
            detailed.assert_not_called()

    def test_hostless_overview_reads_one_journal_and_keeps_holds_pool_local(self):
        meta = {
            "_operations": {"same": dict(pool="8317", status="running", startedAt=1)},
            "_limitOperations": {"same": dict(pool="8402", status="succeeded", startedAt=2)},
        }
        self.addCleanup(server.invalidate_status_cache)
        with (
            patch.object(server, "F", settings.Features()),
            patch.object(server, "load_key_meta", return_value=meta) as load,
            patch.object(server, "_pending_key_pools", wraps=server._pending_key_pools) as holds,
            patch.object(server.ops_runtime, "snapshot", side_effect=dict),
            patch.object(server, "get_pool_usage", return_value={"keyUsage": {}}),
            patch.object(server, "usage_identity_summary", return_value={}),
            patch.object(server, "read_config_snapshot", return_value={}),
            patch.object(server, "read_config_counts", return_value={}),
            patch.object(server, "read_api_key_state", return_value=dict(ok=True, items=[])),
        ):
            server.invalidate_status_cache()
            payload = server.collect_status_payload()
            load.assert_called_once_with(strict=True)
            holds.assert_called_once_with(meta)
            flags = {s["id"]: s["writePending"] for s in payload["cliproxyStacks"]}
            self.assertEqual(flags, {"8317": True, "8402": False})
            ops = payload["operations"]
            self.assertEqual(ops["keyOperationsUnresolved"], 1)
            self.assertEqual([row["pool"] for row in ops["keyOperations"]], ["8317", "8402"])
            for broken in ({"_operations": []}, OSError("unavailable")):
                server.invalidate_status_cache()
                load.side_effect = [broken]
                payload = server.collect_status_payload()
                self.assertTrue(all(s["writePending"] for s in payload["cliproxyStacks"]))
                self.assertFalse(payload["operations"]["keyOperationsAvailable"])

    def test_pool_and_limits_hold_on_unreadable_metadata_and_recover_on_a_warm_cache(self):
        cfg = server.stack_by_id("8317")
        server.invalidate_status_cache()
        self.addCleanup(server.invalidate_status_cache)
        with (
            TemporaryDirectory() as tmp,
            patch.object(server, "KEY_META_PATH", Path(tmp) / "members.json") as path,
            patch.object(server, "F", settings.Features()),
            patch.object(server.ops_runtime, "snapshot", side_effect=lambda *args: {}),
            patch.object(server, "get_pool_usage", return_value={"keyUsage": {}}),
            patch.object(server, "usage_identity_summary", return_value={}),
            patch.object(server, "read_config_snapshot", return_value={}) as read,
            patch.object(server, "read_config_counts", return_value={}),
            patch.object(server, "read_api_key_state", return_value=dict(ok=True, items=[])),
            patch.object(server, "load_key_meta", wraps=server.load_key_meta) as load,
        ):
            # An uninitialized site has no file yet. Neither valid first use nor
            # recovering the journal should require new service probes.
            first = server.build_pool_status_payload(cfg)
            load.assert_called_once_with(strict=True)
            self.assertFalse(first["cliproxyStacks"][0]["writePending"])
            self.assertTrue(first["operations"]["keyOperationsAvailable"])
            self.assertFalse(server.key_limits_payload(cfg, [])["writePending"])
            path.write_text("{", encoding="utf-8")
            blocked = server.build_pool_status_payload(cfg, since=first["snapshotId"])
            self.assertTrue(blocked["cliproxyStacks"][0]["writePending"])
            self.assertNotEqual(first["snapshotId"], blocked["snapshotId"])
            self.assertFalse(blocked["operations"]["keyOperationsAvailable"])
            self.assertTrue(server.key_limits_payload(cfg, [], {"records": {}})["writePending"])
            self.assertEqual(read.call_count, 1)
            self.assertFalse(first["cliproxyStacks"][0]["writePending"])
            cached = server.get_status_collection()["stacks"][cfg["id"]]
            self.assertFalse(cached["writePending"])
            overview = server.collect_status_payload(_for_cache=True)
            self.assertFalse(overview["operations"]["keyOperationsAvailable"])
            self.assertTrue(all(s["writePending"] for s in overview["cliproxyStacks"]))
            self.assertFalse(cached["writePending"])
            server.invalidate_status_cache()
            cold = server.build_pool_status_payload(cfg)
            self.assertTrue(cold["cliproxyStacks"][0]["writePending"])
            self.assertFalse(cold["operations"]["keyOperationsAvailable"])
            reads = read.call_count
            path.write_text("{}", encoding="utf-8")
            restored = server.build_pool_status_payload(cfg, since=cold["snapshotId"])
            self.assertFalse(restored["cliproxyStacks"][0]["writePending"])
            self.assertTrue(restored["operations"]["keyOperationsAvailable"])
            self.assertFalse(server.key_limits_payload(cfg, [])["writePending"])
            self.assertEqual(read.call_count, reads)
            self.assertNotIn(
                "cliproxyStacks",
                server.build_pool_status_payload(cfg, since=restored["snapshotId"]),
            )

    def test_pool_status_does_not_cache_a_journal_from_before_a_concurrent_write(self):
        cfg = server.stack_by_id("8317")
        self.addCleanup(server.invalidate_status_cache)

        def before_write(*, strict):
            self.assertTrue(strict)
            server.invalidate_status_cache()
            return {}

        with (
            patch.object(server, "load_key_meta", side_effect=before_write),
            patch.object(server, "build_cliproxy_stack") as build,
        ):
            with self.assertRaisesRegex(RuntimeError, "directory changed"):
                server.build_pool_status_payload(cfg)
            build.assert_not_called()
            self.assertFalse(server.get_status_collection()["stacks"])

    def test_model_signal_is_shared_without_repeating_private_probes(self):
        cfg = server.stack_by_id("8317")
        self.addCleanup(server.invalidate_status_cache)
        limited = dict(
            sourceAvailable=True,
            capacity=dict(available=True, totalAccounts=2, readyAccounts=0, limitedAccounts=2),
        )
        supporting = ("management-page", "keeper", "usage-page", "relay-unit", "relay-port")
        for fields, quota, expected in (
            (dict(models=dict(ok=True, count=1)), {}, "online"),
            (dict(models=dict(ok=True, count=1)), limited, "limited"),
            (dict(models=dict(ok=False, code=503)), limited, "abnormal"),
            (dict(models=dict(ok=False, code=401)), {}, "unknown"),
            (dict(models=dict(ok=False, code=None)), {}, "unknown"),
            (dict(tcp=dict(ok=False), systemd=dict(active="inactive")), {}, "abnormal"),
            (
                dict(tcp=dict(ok=False, error="failed"), systemd=dict(active="failed")),
                {},
                "unknown",
            ),
            (dict(emptyPool=True), {}, "empty"),
            (dict(quotaWaiting=True), {}, "limited"),
        ):
            server.invalidate_status_cache()
            item = dict(
                id=cfg["id"],
                ok=False,
                quotaSummary=quota,
                checks=[server.make_check(key, key, False) for key in supporting],
                **fields,
            )
            with (
                self.subTest(fields=fields, expected=expected),
                patch.object(server, "build_cliproxy_stack", return_value=item) as build,
                patch.object(server.incidents, "snapshot", return_value={}),
                patch.object(server, "read_billing_refresh", return_value={}),
                patch.object(server, "get_pool_usage", return_value=dict(quotaSummary=quota)),
            ):
                stack = server.get_pool_status(cfg)[0]
                self.assertEqual(stack["poolStatus"], expected)
                self.assertEqual(server.pool_business_stack(stack, cfg)["poolStatus"], expected)
                self.assertFalse(stack["ok"])  # maintenance safeguards still see the failure
                shown = server.build_public_status_payload("spruce")["stacks"][0]
                self.assertEqual(shown["poolStatus"], expected)
                self.assertTrue({"checks", "models", "capacity", "api"}.isdisjoint(shown))
                build.assert_called_once()
                replaced = dict(cfg, billingIntroducedAt="2030-01-01T00:00:00Z")
                self.assertEqual(server.public_pool_status(replaced, {}), "unknown")
                ref, stamp, signal = server.POOL_MODEL_SIGNALS[cfg["id"]]
                server.POOL_MODEL_SIGNALS[cfg["id"]] = (ref, stamp - 121, signal)
                self.assertEqual(server.public_pool_status(cfg, {}), "unknown")

    def test_pool_status_rechecks_slow_and_compact_replies_without_repeating_probes(self):
        cfg = server.stack_by_id("8317")
        self.addCleanup(server.invalidate_status_cache)
        for phase in ("probe", "compact", "alerts", "unrelated", "second_change"):
            with self.subTest(phase=phase):
                server.invalidate_status_cache()
                meta = {}
                since = None
                if phase == "compact":
                    context = server.get_status_collection()
                    context["stacks"][cfg["id"]] = dict(id=cfg["id"], writePending=False)
                    since = context["snapshotId"] + "-" + cfg["slug"]

                def invalidate():
                    if phase not in ("unrelated", "second_change"):
                        meta["_operations"] = {"example": dict(pool="8317", status="running")}
                    server.invalidate_status_cache()

                def read(*, strict):
                    self.assertTrue(strict)
                    if phase == "second_change" and load.call_count == 2:
                        server.invalidate_status_cache()
                    return deepcopy(meta)

                def probe(*args, **kwargs):
                    if phase == "probe":
                        invalidate()
                    return dict(id=cfg["id"], ok=True, writePending=False)

                def history(**kwargs):
                    if phase == "compact":
                        invalidate()
                    return {}

                def alerts(*args):
                    if phase in ("alerts", "unrelated", "second_change"):
                        invalidate()
                    return []

                with (
                    patch.object(server, "load_key_meta", side_effect=read) as load,
                    patch.object(server, "build_cliproxy_stack", side_effect=probe) as build,
                    patch.object(server, "operations_snapshot", side_effect=history),
                    patch.object(server, "build_alerts", side_effect=alerts),
                ):
                    if phase == "unrelated":
                        self.assertTrue(server.build_pool_status_payload(cfg)["ok"])
                    else:
                        with self.assertRaisesRegex(RuntimeError, "directory changed"):
                            server.build_pool_status_payload(cfg, since=since, _for_http=True)
                    self.assertEqual(load.call_count, 2)
                    self.assertEqual(build.call_count, 0 if phase == "compact" else 1)
                    self.assertFalse(server.get_status_collection()["stacks"])

    def test_cached_pool_is_shared_internally_but_isolated_on_every_response(self):
        cfg = server.CLIPROXY_STACKS[0]
        server.invalidate_status_cache()
        self.addCleanup(server.invalidate_status_cache)
        usage = report()

        def collect(*args, **kwargs):
            return dict(
                id=cfg["id"], ok=True, name=cfg["name"], checks=[], keyUsage=deepcopy(usage)
            )

        with (
            patch.object(server, "F", settings.Features()),
            patch.object(server, "CLIPROXY_STACKS", [cfg]),
            patch.object(server, "build_cliproxy_stack", side_effect=collect) as build,
            patch.object(server, "snapshot_action_state", return_value={}),
            patch.object(server, "operations_snapshot", return_value={}),
        ):
            for first_pool in (True, False):
                server.invalidate_status_cache()
                build.reset_mock()
                if first_pool:
                    server.build_pool_status_payload(cfg)
                full = server.build_status_payload()
                cached = server.STATUS_CACHE["payload"]["cliproxyStacks"][0]
                self.assertIs(server.get_status_collection()["stacks"][cfg["id"]], cached)
                for result in (
                    full,
                    server.build_pool_status_payload(cfg),
                    server.build_status_payload(),
                ):
                    projected = result["cliproxyStacks"][0]["keyUsage"]
                    self.assertEqual(projected, usage)
                    server.expand_model_rows(projected)
                    server.compact_status_rankings(result)
                    projected["modelUsage"][0]["items"][0]["usage24h"]["money"].clear()
                    self.assertEqual(cached["keyUsage"], usage)
                build.assert_called_once()
                old = full["snapshotId"]
                # A forced or expired snapshot cannot use the short response.
                new = server.build_status_payload(force=True, since=old)
                self.assertNotEqual(old, new["snapshotId"])
                self.assertIn("cliproxyStacks", new)
                server.STATUS_CACHE["expiresAt"] = time.monotonic() - 1
                server.get_status_collection()["builtAt"] -= server.STATUS_CACHE_TTL + 1
                expired = server.build_status_payload(since=new["snapshotId"])
                self.assertNotEqual(new["snapshotId"], expired["snapshotId"])
                self.assertEqual(build.call_count, 3)

    def test_sparse_models_keep_all_actual_events_and_restore_each_window(self):
        full, shared = report(sparse=False), report()
        self.assertIn("modelIdle", shared)
        self.assertEqual(sum(len(m["items"]) for m in shared["modelUsage"]), 3)
        for group in shared["modelUsage"]:
            self.assertEqual(group["activeItems"], 3)
            self.assertEqual(group["totalItems"], 3 + group["historyItems"])
        projected = server.pool_key_usage(shared)
        self.assertEqual(shared["usage72h"]["requests"], 4)
        self.assertEqual(shared["usage24h"]["requests"], 3)
        self.assertFalse(shared["usage72h"]["money"]["complete"])
        for value, expected in [(shared, full), (projected, server.pool_key_usage(full))]:
            server.expand_model_rows(value)
            self.assertEqual(value, expected)

    def test_http_output_does_not_copy_rows_or_mutate_shared_snapshots(self):
        cfg = server.CLIPROXY_STACKS[0]
        data = report()
        stack = dict(
            id=cfg["id"],
            name=cfg["name"],
            ok=True,
            checks=[],
            keyUsage=data,
            billingRefresh=dict(pending=["demo"]),
            quotaSummary=dict(accounts=[dict(label="first")]),
        )
        original = deepcopy(stack)
        server.invalidate_status_cache()
        self.addCleanup(server.invalidate_status_cache)
        with (
            patch.object(server, "F", settings.Features()),
            patch.object(server, "CLIPROXY_STACKS", [cfg]),
            patch.object(server, "build_cliproxy_stack", return_value=stack),
            patch.object(server, "operations_snapshot", side_effect=lambda **kw: {"events": [1]}),
            patch.object(server, "snapshot_action_state", return_value={}),
        ):
            for first_pool in (True, False):
                server.invalidate_status_cache()
                paths = [
                    (server.build_pool_status_payload, (cfg,)),
                    (server.build_status_payload, ()),
                ]
                for read, args in paths if first_pool else reversed(paths):
                    result = read(*args, _for_http=True)
                    selected = result["cliproxyStacks"][0]
                    self.assertEqual(selected["poolStatus"], "unknown")
                    usage = selected["keyUsage"]
                    self.assertIs(usage["items"][0], data["items"][0])
                    self.assertIsNot(usage["modelUsage"][0], data["modelUsage"][0])
                    server.compact_status_rankings(result)
                    usage["modelIdle"]["usage24h"]["money"].clear()
                    selected["billingRefresh"]["pending"].clear()
                    selected["quotaSummary"]["accounts"][0]["label"] = "changed"
                    result["operations"]["events"].clear()
                    self.assertEqual(stack, original)
                again = server.build_status_payload()
                self.assertEqual(again["cliproxyStacks"], [dict(original, poolStatus="unknown")])
                self.assertEqual(stack, original)
                self.assertEqual(again["operations"]["events"], [1])

    def test_failed_force_and_late_collection_never_replace_a_new_generation(self):
        cfg = server.CLIPROXY_STACKS[0]
        server.invalidate_status_cache()
        self.addCleanup(server.invalidate_status_cache)
        started, resume = Event(), Event()
        pending, results = [], []

        def build(*args, context, **kw):
            pending.append(context)
            if len(pending) == 2:
                raise OSError("unavailable")
            if len(pending) == 3:
                started.set()
                self.assertTrue(resume.wait(5))
            return dict(id=cfg["id"], ok=True, checks=[])

        with patch.object(server, "build_cliproxy_stack", side_effect=build):
            first = server.get_pool_status(cfg)[1]
            with self.assertRaises(OSError):
                server.get_pool_status(cfg, force=True)
            self.assertIs(server.get_pool_status(cfg)[1], first)
            self.assertFalse(first["scoped"])
            thread = Thread(target=lambda: results.append(server.get_pool_status(cfg, force=True)))
            thread.start()
            try:
                self.assertTrue(started.wait(5))
                server.invalidate_status_cache()
                next_context = server.get_status_collection()
            finally:
                resume.set()
                thread.join(5)
            self.assertEqual(len(results), 1)
            self.assertFalse(next_context["scoped"] or next_context["stacks"])
            self.assertIs(server.get_pool_status(cfg)[1], next_context)
            self.assertEqual([ctx["building"] for ctx in pending], [0] * 4)
            self.assertFalse(server.POOL_BUILD_LOCKS[cfg["id"]].locked())

    def test_no_inference_on_incomplete_inventory_or_limited_windows(self):
        for kwargs in (dict(active=None), dict(active=()), dict(limit=1), dict(limit=0)):
            self.assertEqual(report(**kwargs), report(sparse=False, **kwargs))
        with (
            patch.object(server, "sqlite_connect_ro", side_effect=OSError),
            patch.object(server.billing_usage, "read_usage", return_value={"available": False}),
        ):
            lost = server.usage_key_summary("", ["alpha"], meta={}, sparse_models=True)
        self.assertFalse(lost["available"])
        self.assertNotIn("modelIdle", lost)

    def test_tied_member_aliases_and_idle_keys_have_a_stable_order(self):
        rows = [dict(label="same", keyId=key) for key in ("b", "a", "d", "c")]
        for ordering in (rows, reversed(rows)):
            ranked = server.sorted_usage_items_for_window(list(ordering), "usage24h")
            self.assertEqual([r["keyId"] for r in ranked], ["a", "b", "c", "d"])
        for active in (("alpha", "beta", "past"), ("alpha", "beta")):
            data = report(active=active)
            for key in ("24h", "72h"):
                all_keys, current = data["usage" + key], data["activeUsage" + key]
                self.assertEqual(
                    all_keys["requests"] - current["requests"], int("past" not in active)
                )
                if "past" in active:
                    self.assertEqual(current, all_keys)
                    self.assertIsNot(current["money"], all_keys["money"])

    def test_projection_reuses_only_the_same_row_inside_the_same_group(self):
        a, b = report(), report()
        a["modelIdle"]["secret"] = "never-copy"
        a["items"][0]["secret"] = "never-copy"
        b["items"][0]["label"] = "other"
        with patch.object(server, "pool_key_row", wraps=server.pool_key_row) as fn:
            first = server.pool_key_usage(a)
            self.assertEqual(fn.call_count, 7)
        self.assertNotIn("never-copy", json.dumps(first))
        self.assertNotEqual(first, server.pool_key_usage(b))
        row = a["items"][0]
        # Two separate observations may have identical labels and key IDs.
        other = dict(row, label="different")
        projected = server.pool_key_usage(dict(items=[row], items72h=[other]))
        self.assertEqual(projected["items72h"][0]["label"], "different")
        prior = deepcopy(a)
        server.compact_status_rankings({"cliproxyStacks": [{"keyUsage": first}]})
        self.assertEqual(a, prior)

    def test_no_host_probes_build_the_directory_from_the_same_ledger_read(self):
        stack = server.CLIPROXY_STACKS[0]
        readings = report()
        server.invalidate_status_cache()
        self.addCleanup(server.invalidate_status_cache)
        with (
            patch.object(server, "F", settings.Features()),
            patch.object(server, "usage_key_summary", return_value=readings) as read,
            patch.object(server, "usage_quota_summary", return_value={}),
            patch.object(server, "usage_identity_summary", return_value={}),
            patch.object(server, "read_config_snapshot", return_value={}),
            patch.object(server, "read_config_counts", return_value={}),
            patch.object(server, "read_api_key_state", return_value=dict(ok=True, items=["alpha"])),
            patch.object(server, "load_key_meta", return_value={}),
        ):
            data = server.build_cliproxy_stack(stack)
            read.assert_called_once()
            self.assertEqual(data["keyDirectory"][0]["usage72h"]["requests"], 2)

    def test_direct_key_directory_reads_only_totals_and_matches_the_full_snapshot(self):
        stack = server.CLIPROXY_STACKS[0]
        keys = ["alpha", "idle"]
        readings = report()
        expected = server.key_directory_for_stack(stack, keys, readings, {})
        item = next(row for row in expected if row["id"] == server.key_id("alpha"))
        self.assertEqual(item["usage72h"]["requests"], 2)
        scope = server.billing_scope("alpha")

        def ledger(path, scopes, cutoffs, **kwargs):
            self.assertEqual(path, stack["billingDataFile"])
            self.assertEqual(set(scopes), {scope, server.billing_scope("idle")})
            self.assertEqual(set(cutoffs), {24, 72})
            self.assertFalse(kwargs["include_models"])
            return {
                "available": True,
                "stats": {
                    scopes[scope]: {
                        f"{field}_{hours}h": value
                        for hours in (24, 72)
                        for field, value in (
                            ("requests", 2),
                            ("successes", 2),
                            ("total_tokens", 40),
                            ("money", server.billing_usage.known(1)),
                        )
                    }
                },
            }

        with (
            patch.object(server, "sqlite_connect_ro") as keeper,
            patch.object(server, "billing_request") as http,
            patch.object(server, "summarize_key_usage_stats") as rank,
            patch.object(server.billing_usage, "read_usage", side_effect=ledger) as read,
        ):
            self.assertEqual(server.key_directory_for_stack(stack, keys, meta={}), expected)
            self.assertEqual(server.key_directory_for_stack(stack, [], meta={}), [])
            self.assertEqual(server.key_directory_for_stack(stack, keys, readings, {}), expected)
            read.assert_called_once()
            http.assert_not_called()
            keeper.assert_not_called()
            rank.assert_not_called()

    def test_unavailable_usage_in_key_directory_is_not_a_zero(self):
        stack = server.CLIPROXY_STACKS[0]
        with patch.object(server.billing_usage, "read_usage", return_value={"available": False}):
            row = server.key_directory_for_stack(stack, ["idle"], meta={})[0]
        for hours in (24, 72):
            self.assertEqual(row[f"usage{hours}h"], server.unknown_usage_window(hours))


class AccessTests(unittest.TestCase):
    fixed = ["providerAdd", "oauth", "refresh"]

    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.proofs = {
            k: secrets.token_urlsafe(48) for k in ("X-Ops-Proxy-Proof", "X-Ops-Portal-Proof")
        }
        cls.accounts = {}
        cls.app = server.ManagedServer(("127.0.0.1", 0), server.Handler)
        cls.worker = Thread(target=cls.app.serve_forever, daemon=True)
        cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.app.shutdown()
        cls.app.server_close()
        cls.worker.join(2)

    def setUp(self):
        self.accounts.clear()
        for name, pools in {
            "owner": [],
            "single": ["spruce"],
            "multi": ["spruce", "ocean"],
            "viewer": [],
        }.items():
            self.accounts[name + "@example.com"] = {
                "memberId": "member-" + secrets.token_hex(16),
                "identity": name,
                "globalAdmin": name == "owner",
                "poolRoles": dict.fromkeys(pools, "admin"),
            }

        self.document = dict(
            ownerMemberId=self.accounts["owner@example.com"]["memberId"], accounts=self.accounts
        )

        # The mocked document still has a real filesystem generation.
        path = Path(cfg.paths.roster)
        path.write_bytes(json.dumps(self.document).encode())
        self.addCleanup(path.unlink, missing_ok=True)

        def proof(addr, headers, *, header_name="X-Ops-Proxy-Proof", **kw):
            return addr == "127.0.0.1" and headers.get_all(header_name, []) == [
                self.proofs[header_name]
            ]

        for mocker in [
            patch.object(server, "trusted_ops_proxy", side_effect=proof),
            patch.object(
                server.PORTAL_AUTH, "_roster_bytes", new=lambda: json.dumps(self.document).encode()
            ),
            patch.object(server.PORTAL_AUTH, "_key_for", return_value=self.key.public_key()),
        ]:
            mocker.start()
            self.addCleanup(mocker.stop)

    def headers(self, name="single", **changes):
        now = int(time.time())
        claims = dict(
            iss=cfg.site.issuer,
            aud=[cfg.site.audience],
            iat=now - 120,
            exp=now + 900,
            type="app",
            sub="subject",
            email=name + "@example.com",
        )
        claims.update(changes)
        token = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "test"})
        return {
            **self.proofs,
            "Host": cfg.site.portal_host,
            "Origin": "https://" + cfg.site.portal_host,
            "X-Forwarded-Host": cfg.site.portal_host,
            "X-Forwarded-Proto": "https",
            "X-Real-IP": "127.0.0.1",
            "X-Ops-Access-Mode": "https",
            "Cf-Access-Jwt-Assertion": token,
        }

    def request(self, path, headers, method="GET", body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.app.server_port, timeout=4)
        try:
            conn.request(
                method,
                path,
                body=None if body is None else json.dumps(body),
                headers={"Content-Type": "application/json", **headers},
            )
            res = conn.getresponse()
            raw = res.read()
            return res.status, json.loads(raw) if raw else dict(res.getheaders())
        finally:
            conn.close()

    def test_account_portal_uses_only_the_validated_team_root(self):
        path = "/ops-api/account-security"
        for actor in ("owner", "single", "multi"):
            headers = self.headers(actor)
            self.assertTrue(
                self.request("/ops-access", headers)[1]["capabilities"]["accountSecurity"]
            )
            status, response = self.request(path, headers)
            self.assertEqual(status, 302)
            self.assertEqual(response["Location"], cfg.site.issuer + "/")
            self.assertEqual(response["Cache-Control"], "no-store")
            self.assertEqual(response["Referrer-Policy"], "no-referrer")
            self.assertNotIn("Set-Cookie", response)
            for invalid in (path + "?lang=en", path + "?redirect_url=elsewhere"):
                status, response = self.request(invalid, headers)
                self.assertEqual(status, 404)
                self.assertNotIn("Location", response)
        self.assertEqual(self.request(path, self.headers("viewer"))[0], 403)

    def test_account_portal_requires_a_current_grant(self):
        path = "/ops-api/account-security"
        headers = self.headers("single")

        def revoke():
            self.accounts["single@example.com"]["enabled"] = False
            return cfg.site.issuer + "/"

        with patch.object(server.PORTAL_AUTH, "account_portal_url", side_effect=revoke) as get:
            status, response = self.request(path, headers)
            self.assertEqual(status, 403)
            self.assertNotIn("Location", response)
            self.assertEqual(self.request(path, headers)[0], 403)
            get.assert_called_once_with()

    def test_current_management_entry_checks_role_and_only_forwards_language(self):
        targets = {"owner": "/admin/", "multi": "/pools/", "single": "/pools/spruce/"}
        for user, target in targets.items():
            headers = self.headers(user)
            del headers["Origin"]
            headers["Sec-Fetch-Site"] = "cross-site"
            for query in ("", "?lang=en", "?lang=zh", "?lang=fr", "?lang=en&next=/admin/"):
                status, response = self.request("/portal-home" + query, headers)
                self.assertEqual(status, 302)
                suffix = query if query in ("?lang=en", "?lang=zh") else ""
                self.assertEqual(response["Location"], target + suffix)
                self.assertEqual(response["Cache-Control"], "no-store")
            self.assertEqual(self.request("/ops-access", headers)[0], 403)
            self.assertEqual(self.request("/portal-home", headers, "POST", {})[0], 403)
            self.assertEqual(self.request("/portal-home", headers, body={})[0], 400)
            for proof in self.proofs:
                bad = {k: v for k, v in headers.items() if k != proof}
                self.assertEqual(self.request("/portal-home", bad)[0], 401)
        self.assertEqual(self.request("/portal-home", self.headers("viewer"))[0], 401)

    def test_workspace_authorization_is_not_authorization_for_original_panels(self):
        def allowed(headers, scope):
            url = "/portal-authorize"
            status, reply = self.request(url, {**headers, "X-Ops-Portal-Scope": scope})
            if status == 204 and (scope.startswith("workspace:") or scope in ("any", "global")):
                self.assertIn(server.workspace._preload(), reply["X-Deck-Page-Policy"])
            else:
                self.assertNotIn("X-Deck-Page-Policy", reply)
            return status

        with patch.object(server.peer_policy, "admin_pools", side_effect=AssertionError):
            for user, scopes in (
                ("owner", {"workspace:spruce", "workspace:ocean", "pool:spruce", "global", "any"}),
                ("multi", {"workspace:spruce", "workspace:ocean", "any"}),
                ("single", {"workspace:spruce", "any"}),
            ):
                headers = self.headers(user)
                for scope in (
                    "workspace:spruce",
                    "workspace:ocean",
                    "workspace:8317",
                    "workspace:SPRUCE",
                    "workspace:",
                    "workspace",
                    "workspace:spruce:extra",
                    "workspace:absent",
                    "global",
                    "pool:spruce",
                    "any",
                ):
                    expected = 204 if scope in scopes else 403
                    self.assertEqual(allowed(headers, scope), expected, scope)
                self.assertEqual(self.request("/portal-home", headers)[0], 302)
                self.assertEqual(self.request("/ops-api/account-security", headers)[0], 302)
                code, data = self.request("/ops-access", headers)
                self.assertEqual(code, 200)
                for pool in data["pools"]:
                    self.assertLessEqual(set(pool), {"id", "slug", "name", "role", "code"})
        headers = self.headers()
        ocean = server.peer_policy.POOLS["ocean"]
        with patch.object(server.peer_policy, "POOLS", {"ocean": ocean}):
            self.assertNotEqual(allowed(headers, "workspace:spruce"), 204)
        self.accounts["single@example.com"]["poolRoles"] = {"ocean": "admin"}
        self.assertEqual(allowed(headers, "workspace:spruce"), 403)
        self.assertEqual(allowed(headers, "workspace:ocean"), 204)
        self.assertEqual(self.request("/portal-home", headers)[1]["Location"], "/pools/ocean/")
        self.accounts["single@example.com"]["enabled"] = False
        self.assertNotEqual(allowed(headers, "workspace:ocean"), 204)

    def test_only_the_root_handler_can_choose_a_page(self):
        from cpa_deck.managed.boundary import landing_page

        for path in (
            "/ops",
            "/ops/",
            "/ops/index.html",
            "/ops/admins.html",
            "/ops/pools/",
            "/ops/pools/spruce/",
            "/ops/pools/spruce/index.html",
            "/ops-pool-api/spruce/workspace/",
            "/portal-workspace",
        ):
            self.assertIsNone(landing_page(path, "lang=en", True, ["spruce"]))
            for actor in ("owner", "single"):
                headers = self.headers(actor)
                del headers["Origin"]
                headers["Sec-Fetch-Site"] = "cross-site"
                status, reply = self.request(path + "?return=other", headers)
                self.assertIn(status, (403, 404), path)
                self.assertNotIn("Location", reply)

    def test_gateway_probe_requires_unauthorized_at_the_management_root(self):
        with (
            patch.object(server, "PORTAL_HOST", "admin.example.com"),
            patch.object(server, "run_cmd") as run,
        ):
            for code in (401, 200, 302, 403, 404):
                run.return_value = True, str(code), "", 0
                self.assertEqual(server.nginx_ops_probe(), {"ok": code == 401, "code": code})
                args = run.call_args.args[0]
                self.assertEqual(args[-1], f"http://127.0.0.1:{server.PORTAL_ORIGIN_PORT}/")
                self.assertIn("Host: admin.example.com", args)

    def test_security_link_is_same_origin_even_after_a_cross_site_sign_in(self):
        headers = self.headers()
        origin = headers.pop("Origin")
        path = "/ops-api/account-security"
        for extra, code in (
            ({}, 302),
            ({"Sec-Fetch-Site": "none"}, 302),
            ({"Sec-Fetch-Site": "same-origin", "Origin": origin}, 302),
            ({"Sec-Fetch-Site": "same-site"}, 403),
            ({"Sec-Fetch-Site": "cross-site"}, 403),
            ({"Origin": "https://other.example.com"}, 403),
        ):
            status, response = self.request(path, {**headers, **extra})
            self.assertEqual(status, code)
            expected = cfg.site.issuer + "/" if code == 302 else None
            self.assertEqual(response.get("Location"), expected)

    def test_language_stays_within_the_authorized_redirect(self):
        for user, prefix in [
            ("owner", "/ops/"),
            ("multi", "/ops/pools/"),
            ("single", "/ops/pools/"),
        ]:
            for query in [
                "lang=en",
                "lang=zh",
                "lang=fr",
                "lang=en&pool=ocean",
                "lang=%2F",
                "lang=zh&lang=en",
            ]:
                status, headers = self.request("/portal-entry?" + query, self.headers(user))
                self.assertEqual(status, 302)
                self.assertEqual(
                    headers["Location"],
                    prefix
                    + ("?" + query if query in ("lang=en", "lang=zh") else "")
                    + ("#enter" if user == "single" else ""),
                )
        viewer = self.headers("viewer")
        self.assertEqual(self.request("/portal-entry", viewer)[0], 401)
        self.assertEqual(self.request("/portal-entry?lang=en", viewer)[0], 401)

    def test_user_policy_and_immediate_revocation(self):
        for name, grants in [
            ("owner", ["spruce", "ocean"]),
            ("single", ["spruce"]),
            ("multi", ["spruce", "ocean"]),
        ]:
            code, out = self.request("/ops-access", self.headers(name))
            self.assertEqual(code, 200)
            self.assertEqual([x["slug"] for x in out["pools"]], grants)
            self.assertTrue(out["capabilities"]["managed"])
        h = self.headers()
        self.assertEqual(self.request("/portal-entry", h)[1]["Location"], "/ops/pools/#enter")
        self.assertEqual(self.request("/ops-access", self.headers("viewer"))[0], 403)
        self.accounts["single@example.com"]["enabled"] = False
        self.assertEqual(self.request("/ops-access", h)[0], 403)

    def test_add_admin_never_replaces_or_reactivates_an_existing_account(self):
        roster = server.portal_admin_roster
        member = "single@example.com"
        command = {
            "action": "Add",
            "email": member.upper(),
            "pools": ["ocean"],
            "global": False,
            "alias": "other",
            "fullname": "Example Account",
            "version": "a" * 64,
        }

        def apply(data, actor):
            return roster.propose(
                data,
                roster.portal_auth.canonical_email(data["email"]),
                self.accounts,
                ["spruce", "ocean"],
                self.accounts["owner@example.com"]["memberId"],
            )

        with patch.object(roster, "apply_change", side_effect=apply) as change:
            for enabled in (True, False):
                self.accounts[member]["enabled"] = enabled
                response = self.request("/ops-api/admins", self.headers("owner"), "POST", command)
                self.assertEqual(response[0], 409)
            self.assertEqual(change.call_count, 2)
            command["email"] = "another@example.com"
            response = self.request("/ops-api/admins", self.headers("owner"), "POST", command)
            self.assertEqual(response[0], 200)

    def test_only_owner_can_delete_an_explicitly_revoked_administrator(self):
        from dataclasses import replace

        roster = server.portal_admin_roster
        path, owner = "/ops-api/admins", self.headers("owner")
        email = "multi@example.com"
        member_id = self.accounts[email]["memberId"]
        self.accounts[email]["enabled"] = False
        self.accounts["viewer@example.com"]["poolRoles"] = {"spruce": "user"}
        original = deepcopy(self.document)

        def read():
            return json.dumps(self.document).encode(), deepcopy(self.accounts)

        def persist(previous, accounts):
            self.assertEqual(json.loads(previous), self.document)
            saved = json.loads(roster.roster_bytes(previous, accounts))
            self.accounts.clear()
            self.accounts.update(saved["accounts"])

        def submit(data, headers=owner):
            return self.request(path, headers, "POST", data)[0]

        with (
            patch.object(roster, "read_roster", side_effect=read),
            patch.object(roster, "apply_change", side_effect=roster.execute),
            patch.object(roster, "write_roster", side_effect=persist) as write,
        ):
            status, form = self.request(path, owner)
            self.assertEqual(status, 200)
            self.assertIs(form["canDeleteRevoked"], True)
            cmd = dict(action="Delete", email=email, version=form["version"])
            config = replace(server.CONFIG, features=replace(server.F, administrators=False))
            with (
                patch.object(server, "CONFIG", config),
                patch.object(server, "F", config.features),
                patch.object(settings, "_active", config),
            ):
                status, readonly = self.request(path, owner)
                self.assertEqual(status, 200)
                self.assertIs(readonly["canDeleteRevoked"], False)
                self.assertEqual(submit(cmd), 403)
                write.assert_not_called()
                self.assertEqual(self.document, original)
            for headers in (self.headers(), {**owner, "Origin": "https://other.example.com"}):
                self.assertEqual(submit(cmd, headers), 403)
            for address in ("owner", "single", "viewer"):
                with self.subTest(address=address):
                    self.assertEqual(submit(dict(cmd, email=address + "@example.com")), 400)
            for field in ("profile", "pools", "permissions", "global", "memberId", "emails"):
                with self.subTest(field=field):
                    self.assertEqual(submit({**cmd, field: []}), 400)
            self.assertEqual(submit(dict(cmd, email="unknown@example.com")), 409)
            with self.assertRaises(PermissionError):
                roster.execute(dict(cmd, phase="Apply", digest=cmd["version"]))
            self.accounts[email]["enabled"] = True
            self.assertEqual(submit(cmd), 409)
            self.accounts[email]["enabled"] = False
            write.assert_not_called()
            self.assertEqual(self.document, original)
            self.assertEqual(submit(cmd), 200)
            self.assertEqual(submit(cmd), 409)
            write.assert_called_once()
            original["accounts"].pop(email)
            self.assertEqual(self.document, original)
            _, fresh = self.request(path, owner)
            self.assertNotIn(email, {a["email"] for a in fresh["accounts"]})
            self.assertNotEqual(fresh["version"], cmd["version"])
            add = dict(
                action="Add",
                email=email,
                version=fresh["version"],
                pools=["spruce"],
                alias="orchid",
                fullname="Orchid",
                permissions=["issue"],
            )
            self.assertEqual(submit({**add, "global": False}), 200)
            self.assertNotEqual(self.accounts[email]["memberId"], member_id)
            self.assertEqual(
                self.accounts[email]["poolPolicy"]["assignments"],
                {"spruce": dict(profile="legacy", actions=["issue"])},
            )
            self.assertEqual(self.accounts[email]["poolPolicy"]["pools"], ["spruce"])
            self.assertEqual(submit(cmd), 409)
            self.assertEqual(write.call_count, 2)

    def test_delete_admin_does_not_retry_an_unconfirmed_roster_write(self):
        roster = server.portal_admin_roster
        path, owner = "/ops-api/admins", self.headers("owner")
        email = "single@example.com"
        self.accounts[email]["enabled"] = False
        with (
            patch.object(
                roster,
                "read_roster",
                side_effect=lambda: (json.dumps(self.document).encode(), deepcopy(self.accounts)),
            ),
            patch.object(roster, "apply_change", side_effect=roster.execute),
            patch.object(roster, "write_roster") as write,
        ):
            _, form = self.request(path, owner)
            cmd = dict(action="Delete", email=email, version=form["version"])
            self.assertEqual(self.request(path, owner, "POST", cmd)[0], 503)
            write.assert_called_once()
            self.assertIn(email, self.accounts)
            self.assertNotIn(email, write.call_args.args[1])

    def test_admin_edits_bind_the_same_pool_directory_as_the_form(self):
        from cpa_deck.managed import (
            peer_policy,
            pool_registry as reg,
            portal_admin_roster as roster,
        )

        path = "/ops-api/admins"
        headers = self.headers("owner")
        email = "multi@example.com"
        for account in self.accounts.values():
            account.update(alias=account["identity"], fullname=account["identity"])
        original = deepcopy(self.document)
        active = deepcopy(peer_policy.REGISTRY)
        paused = deepcopy(active)
        paused["pools"][1]["enabled"] = False

        def read():
            return json.dumps(self.document).encode(), self.accounts

        def directory(data, *, reload=True):
            tmp = file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(file)
            if reload:
                peer_policy.REGISTRY = reg.runtime_registry()
                peer_policy.POOLS = peer_policy.active_directory(peer_policy.REGISTRY)

        def form():
            code, body = self.request(path, headers)
            self.assertEqual(code, 200, body)
            self.assertNotIn("registry", body)
            self.assertRegex(body["version"], r"^[0-9a-f]{64}$")
            return body["version"]

        def save(version, **changes):
            body = {
                "version": version,
                "email": email,
                "action": "Set",
                "global": False,
                "pools": ["spruce"],
                "fullname": "New name",
                "permissions": ["issue"],
                "profile": "daily",
            }
            return self.request(path, headers, "POST", {**body, **changes})[0]

        with (
            TemporaryDirectory() as root,
            patch.object(reg, "REGISTRY_PATH", Path(root) / "pools.json") as file,
            patch.object(peer_policy, "REGISTRY", active),
            patch.object(peer_policy, "POOLS", peer_policy.POOLS),
            patch.object(roster, "read_roster", side_effect=read),
            patch.object(roster, "apply_change", side_effect=roster.execute),
            patch.object(roster, "write_roster") as write,
        ):
            directory(active)
            old = form()
            self.assertEqual(form(), old)
            snapshot = roster.ROSTER.read_bytes()
            candidate = roster.ROSTER.with_suffix(".new")
            candidate.write_bytes(snapshot)
            candidate.replace(roster.ROSTER)
            self.assertEqual(save(old), 409)
            old = form()
            self.assertEqual(save(sha256(read()[0]).hexdigest()), 409)
            self.assertEqual(save(None), 400)
            directory(paused, reload=False)
            self.assertEqual(self.request(path, headers)[0], 409)
            self.assertEqual(save(old), 409)
            directory(paused)
            self.assertEqual(save(old), 409)
            self.assertEqual(save(old, pools=["spruce", "ocean"]), 409)
            suspended = form()
            directory(active)
            self.assertEqual(save(suspended), 409)
            self.assertEqual(save(old), 409)  # Re-enabled while the original form was open.
            for rows in (
                [active["pools"][0]],
                [*active["pools"], registry_row("birch", 8403)],
                [active["pools"][0], dict(active["pools"][1], displayName="New name")],
            ):
                directory(active)
                stale = form()
                directory(dict(active, pools=rows))
                self.assertEqual(save(stale), 409)
            self.assertEqual(self.document, original)
            write.assert_not_called()
            directory(paused)
            self.assertEqual(save(form()), 200)
            self.assertEqual(self.accounts[email]["poolRoles"], {"spruce": "user", "ocean": "user"})
            assignments = self.accounts[email]["poolPolicy"]["assignments"]
            self.assertEqual(set(assignments), {"spruce", "ocean"})
            self.assertIn("resetCheck", assignments["ocean"]["actions"])
            self.assertNotIn("resetCheck", assignments["spruce"]["actions"])
            directory(active)
            self.assertEqual(save(form()), 200)
            self.assertEqual(self.accounts[email]["poolRoles"], {"spruce": "user"})
            self.assertEqual(write.call_count, 2)

    @unittest.skipUnless(__import__("os").name == "posix", "Linux lifecycle locks")
    def test_pool_switch_excludes_admin_writes_without_waiting_for_reload(self):
        from cpa_deck.managed import lifecycle as life, portal_admin_roster as roster

        with (
            TemporaryDirectory() as root,
            patch.object(life, "JOB", Path(root) / "job.json") as job,
            patch.object(life, "LOCKS", []),
            patch.object(life, "ROSTER", Path(root) / "admins.json"),
            patch.object(roster, "ROSTER", life.ROSTER),
            patch.object(roster, "execute", return_value=True) as execute,
            patch.object(life, "change") as change,
        ):

            def switching(_, *, request_id):
                self.assertEqual(request_id, "edit")
                with self.assertRaises(roster.RosterConflict):
                    roster.apply_change({"phase": "Apply"})
                execute.assert_not_called()

            change.side_effect = switching
            job.write_bytes(life.encode(dict(id="edit", status="queued", request={})))
            self.assertEqual(life.worker("edit"), 0)
            change.assert_called_once()
            self.assertTrue(roster.apply_change({"phase": "Apply"}))
            execute.assert_called_once()

    def test_paused_pool_keeps_saved_actions_but_revocation_removes_access(self):
        from cpa_deck import permissions
        from cpa_deck.managed import peer_policy, portal_admin_roster as roster

        email = "multi@example.com"
        owner = self.document["ownerMemberId"]
        self.accounts[email].update(alias="alex", fullname="Example Admin")
        active = {"spruce": {"id": "8317"}}
        paused = {"slug": "ocean", "enabled": False}
        with (
            patch.object(peer_policy, "REGISTRY", {"pools": [paused]}),
            patch.object(peer_policy, "POOLS", active),
        ):
            self.restrict("multi", "issue")
            change = {"action": "Set", "global": False, "pools": [], "poolPolicies": {}}
            saved = roster.propose(change, email, self.accounts, active, owner)
            self.assertEqual(roster.suspended_pools(saved), ["ocean"])
            peer = server.PORTAL_AUTH._account_principal(saved, "sample")
            self.assertEqual(set(peer["permissions"]), {"issue", *self.fixed})
            self.assertEqual(peer_policy.admin_pools(peer), [])
            paused["enabled"] = True
            active["ocean"] = {"id": "8318"}
            self.assertTrue(peer_policy.can_admin(peer, "ocean"))
            self.assertFalse(peer_policy.can_admin(peer, "spruce"))
            self.assertEqual(roster.suspended_pools(saved), [])

            paused["enabled"] = False
            del active["ocean"]
            self.accounts[email] = saved
            revoked = roster.propose({"action": "Remove"}, email, self.accounts, active, owner)
            self.assertEqual(roster.suspended_pools(revoked), [])
            self.assertIsNone(server.PORTAL_AUTH._account_principal(revoked, "sample"))
            self.accounts[email] = revoked
            change["pools"] = ["spruce"]
            del change["poolPolicies"]
            again = roster.propose(change, email, self.accounts, active, owner)
            self.assertEqual(
                permissions.pool_policies(again), permissions.daily_assignments(active)
            )
            self.assertEqual(again["poolRoles"], {"spruce": "user"})

    def test_repeated_checks_reread_the_roster_and_only_reuse_an_unchanged_row(self):
        from cpa_deck.managed import portal_auth

        auth = server.PORTAL_AUTH
        reader = portal_auth.RequestRoster()
        token = self.headers()["Cf-Access-Jwt-Assertion"]
        second = self.headers("multi")["Cf-Access-Jwt-Assertion"]
        principal = self.accounts["single@example.com"]
        with (
            patch.object(auth, "_roster_bytes", wraps=auth._roster_bytes) as read,
            patch.object(
                portal_auth, "owner_member_id", wraps=portal_auth.owner_member_id
            ) as parse,
            patch.object(auth, "_key_for", wraps=auth._key_for) as key,
        ):
            first = auth.principal(token, roster=reader)
            first["poolRoles"].clear()
            first["permissions"].clear()
            first["poolPermissions"]["spruce"].clear()
            again = auth.principal(token, roster=reader)
            self.assertEqual(again["poolRoles"], {"spruce": "admin"})
            self.assertIn("issue", again["permissions"])
            self.assertEqual((read.call_count, parse.call_count, key.call_count), (2, 1, 2))
            # Another request never depends on the previous request's row.
            self.assertEqual(auth.principal(token), again)
            self.assertEqual(parse.call_count, 2)
            other = auth.principal(second, roster=reader)
            self.assertNotEqual(other["memberId"], again["memberId"])
            self.assertEqual(set(other["poolRoles"]), {"spruce", "ocean"})
            self.restrict("single", "issue")
            self.assertEqual(
                auth.principal(token, roster=reader)["permissions"], ["issue", *self.fixed]
            )
            self.restrict("single", "guard")  # Same length, different grant.
            self.assertEqual(
                auth.principal(token, roster=reader)["permissions"], ["guard", *self.fixed]
            )
            principal["enabled"] = False
            self.assertIsNone(auth.principal(token, roster=reader))
            principal["enabled"] = True
            self.assertEqual(
                auth.principal(token, roster=reader)["permissions"], ["guard", *self.fixed]
            )
            self.accounts["owner@example.com"]["enabled"] = False
            self.assertIsNone(auth.principal(token, roster=reader))
            with patch.object(auth, "_roster_bytes", side_effect=OSError):
                self.assertIsNone(auth.principal(token, roster=reader))

    def test_one_owner_for_sessions_tasks_and_legacy_rosters(self):
        from cpa_deck.managed import maintenance, portal_admin_roster, preflight

        owner = self.document["ownerMemberId"]
        peer = self.accounts["multi@example.com"]
        token = self.headers("owner")

        def read():
            return json.dumps(self.document).encode(), self.accounts

        def valid():
            self.assertEqual(self.request("/ops-access", token)[1]["role"], "full-admin")
            self.assertTrue(maintenance.allowed(owner))
            self.assertFalse(maintenance.allowed(peer["memberId"]))

        def denied():
            self.assertEqual(self.request("/ops-access", token)[0], 403)
            self.assertEqual(self.request("/ops-access", self.headers("multi"))[0], 403)
            self.assertFalse(maintenance.allowed(owner))
            self.assertFalse(maintenance.allowed(peer["memberId"]))
            with self.assertRaises(settings.ValidationError) as exc:
                preflight.validate_roster({"pools": []})
            self.assertNotIn("@", str(exc.exception))
            self.assertNotIn(owner, str(exc.exception))

        with (
            patch.object(portal_admin_roster, "read_roster", side_effect=read),
            patch.object(preflight, "trusted"),
        ):
            valid()
            for extra in (
                dict(globalAdmin=True),
                dict(memberId=owner),
                dict(globalAdmin=1),
                dict(memberId=owner, enabled=False),
                dict(enabled="false"),
            ):
                with self.subTest(fields=extra), patch.dict(peer, extra):
                    denied()
            with patch.dict(self.document, ownerMemberId=peer["memberId"]):
                denied()
            with patch.dict(self.accounts["owner@example.com"], enabled=False):
                denied()
            with patch.dict(self.accounts, {"OWNER@example.com": dict(peer)}):
                denied()
            with patch.dict(peer, enabled=False, globalAdmin=True):
                valid()
                self.assertEqual(self.request("/ops-access", self.headers("multi"))[0], 403)
            valid()

    def test_only_pool_grants_and_owner_profile_edits_are_possible(self):
        from cpa_deck.managed import portal_admin_roster as roster

        def read():
            return json.dumps(self.document).encode(), self.accounts

        digest = roster.roster_version(read()[0], server.peer_policy.REGISTRY)
        other = "single@example.com"
        owner = "owner@example.com"
        data = dict(
            action="Set",
            email=other,
            alias="spruce",
            fullname="Sample Admin",
            pools=[],
            version=digest,
        )
        data["global"] = True

        def apply(command, actor):
            roster.execute(command, actor)

        with (
            patch.object(roster, "read_roster", side_effect=read),
            patch.object(roster, "apply_change", side_effect=apply),
            patch.object(roster, "write_roster") as write,
        ):
            for command in (
                data,
                dict(data, action="Add", email="new@example.com"),
                dict(data, email=owner, pools=["spruce"]),
                {**data, "global": False, "email": owner, "pools": ["spruce"]},
                dict(action="Remove", email=owner, version=digest),
                {**data, "global": False},
                {**data, "global": False, "pools": ["*"]},
            ):
                with self.subTest(command=command):
                    self.assertEqual(
                        self.request("/ops-api/admins", self.headers("owner"), "POST", command)[0],
                        400,
                    )
            with patch.dict(self.accounts[other], enabled=False, globalAdmin=True):
                self.assertEqual(
                    self.request(
                        "/ops-api/admins",
                        self.headers("owner"),
                        "POST",
                        dict(
                            data,
                            version=roster.roster_version(read()[0], server.peer_policy.REGISTRY),
                        ),
                    )[0],
                    400,
                )
            self.assertEqual(
                self.request("/ops-api/admins", self.headers("multi"), "POST", data)[0], 403
            )
            write.assert_not_called()
            proposal = dict(data, phase="Preview", email=owner)
            with self.assertRaises(PermissionError):
                roster.execute(proposal, self.accounts[other]["memberId"])
            actor = self.document["ownerMemberId"]
            changed = roster.execute(proposal, actor)["after"]
            self.assertEqual(changed["memberId"], actor)
            self.assertEqual(changed["fullname"], "Sample Admin")
            self.assertTrue(changed["globalAdmin"])
            access = {**proposal, "global": False, "email": other, "pools": roster.pools()}
            changed = roster.execute(access, actor)["after"]
            self.assertFalse(changed["globalAdmin"])
            self.assertEqual(set(changed["poolRoles"]), set(roster.pools()))
            self.assertNotIn("future", changed["poolRoles"])

    def restrict(self, name, *rights):
        from cpa_deck import permissions
        from cpa_deck.managed.portal_admin_roster import with_policy

        row = self.accounts[name + "@example.com"]
        roles = permissions.managed_roles(row)
        assigned = [slug for slug, role in roles.items() if role == "admin"]
        policy = dict(profile="legacy", actions=permissions.expand(rights))
        if not permissions.profile_allows("legacy", rights):
            policy = permissions.edit_policy(
                dict(profile="lead", permissions=permissions.actions_of(policy))
            )
        row.update(with_policy(row, assigned, policy))
        for key in permissions.LEGACY_FIELDS:
            row.pop(key, None)

    def historical(self, name, *rights):
        row = self.accounts[name + "@example.com"]
        row.update(poolRoles=dict.fromkeys(row["poolRoles"], "user"), poolActions=list(rights))

    def test_pool_defaults_apply_only_to_valid_assignments_after_first_upgrade(self):
        from cpa_deck import permissions as grants

        options = grants.catalogue()
        self.assertEqual(len(options["permissionOptions"]), 37)
        self.assertEqual(list(map(len, options["profiles"].values())), [2, 19, 37])
        self.assertEqual(len(grants.BASIC), 7)
        for profile in ("daily", "advanced", "lead", "legacy"):
            for saved in ([], ["oauth"], self.fixed):
                with self.subTest(profile=profile, saved=saved):
                    old = [] if profile == "legacy" else ["models", "test", "testSaved", "members"]
                    policy = dict(profile=profile, actions=[*saved, *old])
                    self.assertTrue(grants.valid_policy(policy, historical=True))
                    row = deepcopy(self.accounts["single@example.com"])
                    row.update(
                        poolRoles={"spruce": "user"}, poolPolicy=dict(policy, pools=["spruce"])
                    )
                    original = deepcopy(row)
                    auth = server.PORTAL_AUTH._account_principal
                    peer = auth(row, "sample")
                    self.assertEqual(peer["poolRoles"], {"spruce": "admin"})
                    self.assertEqual(set(peer["permissions"]), {*grants.BASIC, *grants.DAILY})
                    self.assertEqual(row, original)
                    self.assertIsNone(auth(dict(row, enabled=False), "sample"))
                    self.assertIsNone(auth(dict(row, deckActions=[]), "sample"))
                    for key in self.fixed:
                        with self.assertRaises(ValueError):
                            grants.edit_policy(dict(profile=profile, permissions=[key]), policy)
                    migrated = grants.current_policy(row, "spruce")
                    edited = grants.edit_policy(dict(permissions=["limits"]), migrated)
                    self.assertEqual(set(edited["actions"]), {*grants.BASIC, "limits"})
                    batch = dict(emails=["a"], profile="adjust", add=["issue"], remove=[])
                    plan = grants.batch_policies(batch, {"a": edited})["a"]
                    self.assertEqual(set(plan["actions"]), {*grants.BASIC, "limits", "issue"})
                    for key in self.fixed:
                        with self.assertRaises(ValueError):
                            grants.batch_policies(dict(batch, remove=[key]), {"a": policy})

    def test_daily_preset_is_an_explicit_owner_operation_and_does_not_revive_assignments(self):
        from cpa_deck import permissions as grants
        from cpa_deck.managed.owner_grants import plan

        active = registry_row("spruce", 8317)
        paused = dict(registry_row("ocean", 8402), enabled=False)
        registry = dict(pools=[active, paused])
        self.historical("multi", "guard", "deleteAccounts", "keyView")
        self.historical("single")
        self.accounts.update(
            old=dict(memberId="old", poolRoles={"spruce": "user"}, poolPermissions=["oauth"]),
            gone=dict(memberId="gone", poolRoles={"spruce": "admin"}, enabled=False),
            quiet=dict(memberId="quiet", poolRoles={"ocean": "admin"}),
            new=dict(
                memberId="new",
                poolRoles={"spruce": "user"},
                globalAdmin=False,
                poolPolicy=dict(
                    pools=["spruce"],
                    assignments={"spruce": grants.edit_policy({"profile": "lead"})},
                ),
            ),
            full=dict(memberId="full", poolRoles={"spruce": "admin"}),
            legacy=dict(
                memberId="legacy",
                poolRoles={"spruce": "user"},
                poolActions=list(grants.LEGACY_DAILY),
            ),
            ordinary=dict(memberId="ordinary", poolRoles={"spruce": "user"}),
            review=dict(
                memberId="review", poolRoles={"spruce": "user"}, poolActions=[], deckActions=[]
            ),
            mixed=dict(
                memberId="mixed", poolRoles={"spruce": "admin", "ocean": "user"}, deckActions=[]
            ),
        )
        before = deepcopy(self.document)
        result, summary = plan(self.accounts, self.document["ownerMemberId"], registry)
        self.assertEqual(self.document, before)
        self.assertEqual(summary["daily"], ["issue", "resetCheck"])
        self.assertEqual(set(self.fixed), set(grants.POOL_DEFAULTS))
        self.assertEqual(summary["basic"], list(grants.BASIC))
        self.assertEqual(len(grants.LEGACY_DAILY), 13)
        self.assertEqual(
            summary["skipped"],
            dict(owner=1, revoked=1, inactive=1, review=2, unassigned=2, unchanged=1),
        )
        self.assertNotIn("@", json.dumps(summary))
        self.assertEqual(
            summary["beforeRollback"],
            dict(
                converted=1,
                legacy=5,
                suspendedConverted=0,
                suspendedLegacy=1,
                unresolved=2,
                coverage="incomplete",
            ),
        )
        self.assertEqual(
            set(result), {"single@example.com", "multi@example.com", "old", "full", "legacy"}
        )
        self.assertEqual(sum(row["retained"] for row in summary["changes"]), 1)
        for email, row in result.items():
            self.assertEqual(grants.managed_roles(row), grants.managed_roles(self.accounts[email]))
            self.assertEqual(set(row["poolRoles"].values()), {"user"})
            stored = grants.current_policy(row)["actions"]
            self.assertEqual(set(stored), {*grants.DAILY, *grants.BASIC})
            self.assertNotIn("deckActions", row)
            for key in ("poolPermissions", "poolActions"):
                self.assertNotIn(key, row)
            for field in set(self.accounts[email]) - {
                "poolPermissions",
                "poolActions",
                "poolRoles",
            }:
                self.assertEqual(self.accounts[email][field], row[field])
        self.assertEqual(
            plan({**self.accounts, **result}, self.document["ownerMemberId"], registry)[0], {}
        )
        self.assertEqual(set(grants.managed_roles(self.accounts["mixed"]).values()), {"user"})

    def test_daily_tool_replaces_pre_upgrade_switches_once_even_without_visible_changes(self):
        from cpa_deck import permissions as grants
        from cpa_deck.managed.owner_grants import plan

        registry = dict(pools=[registry_row("spruce", 8317)])
        empty = dict(memberId="person", deckPools=["spruce"], deckActions=[])
        empty["poolRoles"] = {"spruce": "user"}
        changed, view = plan({"person": empty}, "owner", registry)
        self.assertEqual(view["changes"][0]["before"], len(grants.POOL_DEFAULTS))
        self.assertFalse(view["changes"][0]["readOnly"])
        self.assertEqual(
            set(grants.pool_grants(changed["person"])), set(grants.BASIC + grants.DAILY)
        )
        old = ["issue", "testSaved", "test", "members", "models"]
        for switches in ([], ["refresh"], list(grants.POOL_DEFAULTS)):
            with self.subTest(switches=switches):
                policy = dict(profile="daily", pools=["spruce"], actions=old + switches)
                row = dict(memberId="person", poolRoles={"spruce": "user"}, poolPolicy=policy)
                self.assertIn("person", plan({"person": row}, "owner", registry)[0])
                policy["actions"].append("limits")
                changes, preview = plan({"person": row}, "owner", registry)
                self.assertEqual(preview["changes"][0]["add"], ["resetCheck"])
                self.assertEqual(preview["changes"][0]["remove"], ["limits"])
                self.assertEqual(grants.current_policy(changes["person"]), grants.edit_policy({}))
                self.assertEqual(plan(changes, "owner", registry)[0], {})

    def test_rollback_scope_marks_conflicting_roles_and_unknown_pools_incomplete(self):
        from cpa_deck.managed.owner_grants import plan

        registry = dict(
            pools=[registry_row("spruce", 8317), dict(registry_row("ocean", 8402), enabled=False)]
        )
        rows = {}
        for i, (slug, role, extra) in enumerate(
            (
                ("spruce", "user", dict(poolPermissions=[])),
                ("spruce", "user", dict(poolActions=["issue"])),
                ("spruce", "admin", {}),
                ("ocean", "admin", {}),
                ("missing", "user", {}),
            )
        ):
            address = f"person{i}@example.com"
            rows[address] = dict(
                memberId=f"person{i}",
                poolRoles={slug: role},
                deckPools=[slug],
                deckActions=["issue"],
                **extra,
            )
        before = deepcopy(rows)
        changes, review = plan(rows, "owner", registry)
        self.assertEqual(rows, before)
        self.assertFalse(changes)
        self.assertNotIn("@", json.dumps(review))
        self.assertEqual(review["skipped"]["review"], 5)
        self.assertEqual(
            review["beforeRollback"],
            dict(
                converted=0,
                legacy=0,
                suspendedConverted=0,
                suspendedLegacy=0,
                unresolved=5,
                coverage="incomplete",
            ),
        )
        safe = plan({}, "owner", registry)[1]["beforeRollback"]
        self.assertEqual((safe["unresolved"], safe["coverage"]), (0, "classified"))

    def test_advanced_preset_requires_a_new_preview_and_keeps_old_grants(self):
        from cpa_deck import permissions
        from cpa_deck.managed import portal_admin_roster as roster

        route = "/ops-api/admins"
        owner = self.headers("owner")
        email = "single@example.com"
        old = [k for k in permissions.PRESETS["advanced"] if k not in {"deleteMember", "template"}]
        self.assertEqual(len(old), 17)
        self.assertEqual(len([*old, *self.fixed]), 20)
        self.assertIn("limits", old)
        self.preset("single", "advanced", *old)
        original = deepcopy(self.document)

        def read():
            return json.dumps(self.document).encode(), deepcopy(self.accounts)

        with (
            patch.object(roster, "read_roster", side_effect=read),
            patch.object(roster, "apply_change", side_effect=roster.execute),
            patch.object(roster, "write_roster") as write,
        ):
            with patch.object(permissions, "POLICY_REVISION", "deck-policy-v5"):
                previous = self.request(route, owner)[1]["version"]
            form = self.request(route, owner)[1]
            self.assertNotEqual(form["version"], previous)
            account = next(row for row in form["accounts"] if row["email"] == email)
            self.assertEqual(set(account["permissions"]), {*old, *permissions.BASIC})
            self.assertEqual(set(form["profiles"]["advanced"]), {*old, "template", "deleteMember"})
            cmd = dict(
                action="Batch",
                emails=[email],
                poolTargets={email: ["spruce"]},
                profile="advanced",
                add=[],
                remove=[],
                version=previous,
            )
            self.assertEqual(self.request(route, owner, "POST", cmd)[0], 409)
            write.assert_not_called()
            self.assertEqual(self.document, original)

    def test_profiles_round_trip_legacy_adjustments_scopes_and_rollback(self):
        from cpa_deck import permissions as grants
        from cpa_deck.managed import portal_admin_roster as roster

        registry = dict(
            pools=[registry_row("spruce", 8317), dict(registry_row("ocean", 8402), enabled=False)]
        )
        self.restrict("multi")
        multi = "multi@example.com"
        single = "single@example.com"
        self.preset("single", "advanced")
        actor = self.document["ownerMemberId"]

        def batch(profile, extra=(), removed=()):
            return roster._batch(
                dict(
                    profile=profile,
                    emails=[single, multi],
                    poolTargets={single: ["spruce"], multi: ["spruce"]},
                    add=list(extra),
                    remove=list(removed),
                ),
                self.accounts,
                ["spruce"],
                actor,
                registry,
            )

        changes = batch("adjust", ["deleteMember"], ["issue"])
        self.assertEqual(
            grants.current_policy(changes[multi], "spruce"),
            dict(profile="legacy", actions=["deleteMember"]),
        )
        self.assertEqual(grants.current_policy(changes[multi], "ocean")["actions"], [])
        self.assertEqual(set(changes[multi]["poolPolicy"]["pools"]), {"ocean", "spruce"})
        advanced = grants.current_policy(changes[single])
        self.assertEqual(advanced["profile"], "advanced")
        self.assertTrue({"limits", "deleteMember", "template"} <= set(advanced["actions"]))
        self.assertNotIn("issue", advanced["actions"])
        self.assertTrue(set(grants.BASIC) <= set(advanced["actions"]))
        self.accounts.update(changes)
        daily = batch("daily")
        self.assertEqual(set(daily), {multi, single})
        for person, row in daily.items():
            stored = grants.current_policy(row, "spruce")
            expected = grants.edit_policy(
                {"profile": "daily"}, grants.current_policy(self.accounts[person], "spruce")
            )
            self.assertEqual(stored, expected)
            self.assertEqual(
                set(grants.for_pool_admin(stored["actions"])), set(grants.DAILY + grants.BASIC)
            )
            self.assertEqual(grants.managed_roles(row), grants.managed_roles(self.accounts[person]))
            self.assertEqual(
                set(
                    grants.managed_roles(
                        {k: v for k, v in row.items() if k != "poolPolicy"}
                    ).values()
                ),
                {"user"},
            )
        stale = dict(action="Set", pools=["spruce"], permissions=[], **{"global": False})
        with self.assertRaises(ValueError):
            roster.propose(stale, single, self.accounts, ["spruce"], actor)
        for extras in (
            {"poolPermissions": []},
            {"deckPools": ["spruce"]},
            {"poolRoles": {"spruce": "admin"}},
        ):
            mixed = dict(daily[single], **extras)
            self.assertTrue(grants.needs_review(mixed))
            self.assertFalse(grants.pool_grants(mixed))
            self.assertNotIn("admin", grants.managed_roles(mixed).values())

    def test_daily_mixed_legacy_roles_never_promote_plain_users(self):
        from cpa_deck import permissions as grants
        from cpa_deck.managed import owner_grants, portal_admin_roster as roster

        registry = dict(pools=[registry_row("spruce", 8317), registry_row("ocean", 8402)])
        row = dict(memberId="person", poolRoles={"spruce": "admin", "ocean": "user"})
        changes, review = owner_grants.plan({"person": row}, "owner", registry)
        self.assertEqual(review["changes"][0]["active"], 1)
        converted = changes["person"]
        self.assertEqual(converted["poolPolicy"]["pools"], ["spruce"])
        self.assertEqual(grants.managed_roles(converted), row["poolRoles"])
        self.assertEqual(set(converted["poolRoles"].values()), {"user"})
        self.assertEqual(
            grants.managed_roles(
                roster.with_policy(converted, ["spruce"], grants.edit_policy({"permissions": []}))
            ),
            row["poolRoles"],
        )
        for fields in (
            {"deckPools": []},
            {"deckPools": ["spruce", "spruce"]},
            {"deckPools": ["unknown"]},
            {"deckPools": [False]},
            {"poolRoles": row["poolRoles"]},
            {"poolActions": ["issue"]},
        ):
            conflict = dict(converted, **fields)
            self.assertTrue(grants.needs_review(conflict))
            self.assertNotIn("admin", grants.managed_roles(conflict).values())
            self.assertEqual(grants.pool_grants(conflict), [])
        with self.assertRaises(roster.RosterConflict):
            roster.with_grants(converted, ["spruce"], [])
        for missing in ("pools", "assignments"):
            conflict = dict(
                converted,
                poolPolicy={k: v for k, v in converted["poolPolicy"].items() if k != missing},
            )
            self.assertTrue(grants.needs_review(conflict))
            self.assertNotIn("admin", grants.managed_roles(conflict).values())

    @unittest.skipUnless(os.name == "posix", "Uses the Linux roster lock")
    def test_local_daily_preset_requires_fresh_confirmation_for_exact_roster(self):
        from contextlib import nullcontext
        from cpa_deck.managed import (
            owner_grants as daily_grants,
            maintenance,
            peer_policy,
            portal_admin_roster as roster,
            pool_registry as registry,
        )
        from cpa_deck import permissions as grants

        owner = self.document["ownerMemberId"]
        payload = {"ownerMemberId": owner, "schema": 1}
        original = json.dumps(self.document).encode()
        with (
            TemporaryDirectory() as tmp,
            patch.object(daily_grants.os, "geteuid", return_value=0),
            patch.object(daily_grants.os, "getuid", return_value=0),
            patch.object(daily_grants.daily, "exclusive", return_value=nullcontext()),
            patch.object(settings, "load", return_value=cfg),
            patch.object(settings, "trusted"),
            patch("cpa_deck.managed.preflight.trusted"),
            patch.object(roster, "ROSTER", Path(tmp) / "roster") as file,
            patch.object(roster, "BACKUPS", Path(tmp) / "backups") as copies,
            patch.object(
                roster,
                "read_roster",
                side_effect=lambda: (file.read_bytes(), json.loads(file.read_bytes())["accounts"]),
            ),
            patch.object(registry, "REGISTRY_PATH", Path(tmp) / "registry") as catalog,
            patch.object(daily_grants.time, "time", return_value=1000) as clock,
        ):
            catalog.write_text(json.dumps(peer_policy.REGISTRY))
            file.write_bytes(original)
            file.chmod(0o600)

            def preview():
                result = daily_grants.run(cfg, "preview", payload)
                self.assertEqual(len(result["changes"]), 2)
                return {**payload, "issuedAt": result["issuedAt"], "digest": result["digest"]}

            def apply(fields):
                return daily_grants.run(cfg, "apply", fields)

            command = preview()
            for invalid in (
                payload,
                dict(command, digest="0" * 64),
                dict(command, schema=True),
                dict(command, ownerMemberId="other"),
                dict(command, emails=[]),
            ):
                with self.assertRaises(maintenance.Rejected):
                    apply(invalid)
            clock.return_value += 301
            with self.assertRaises(maintenance.Rejected):
                apply(command)
            command = preview()
            alt = file.with_suffix(".tmp")
            alt.write_bytes(catalog.read_bytes())
            alt.replace(catalog)
            with self.assertRaises(maintenance.Rejected):
                apply(command)
            command = preview()
            alt.write_bytes(original)
            alt.replace(file)
            with self.assertRaises(maintenance.Rejected):
                apply(command)
            self.assertEqual(file.read_bytes(), original)
            self.assertFalse(copies.exists())
            command = preview()
            self.assertEqual(apply(command)["written"], 2)
            with self.assertRaises(maintenance.Rejected):
                apply(command)
            (backup,) = copies.iterdir()
            self.assertEqual(backup.read_bytes(), original)
            saved = json.loads(file.read_bytes())["accounts"]
            for address in ("single@example.com", "multi@example.com"):
                current = grants.current_policy(self.accounts[address])
                expected = grants.edit_policy({"profile": "daily"}, current)
                self.assertEqual(grants.current_policy(saved[address]), expected)
            self.assertEqual(saved["owner@example.com"], self.accounts["owner@example.com"])
            self.assertEqual(daily_grants.run(cfg, "preview", payload)["changes"], [])

    def test_deck_legacy_identity_only_profiles_and_unassigned_users(self):
        from cpa_deck import permissions as grants
        from cpa_deck.managed import portal_admin_roster as roster

        path, headers = "/ops-api/admins", self.headers("owner")
        viewer = "viewer@example.com"
        self.accounts[viewer]["poolRoles"] = {"spruce": "user"}
        self.accounts["multi@example.com"]["enabled"] = False
        original = deepcopy(self.document)

        def read():
            return json.dumps(self.document).encode(), deepcopy(self.accounts)

        with (
            patch.object(roster, "read_roster", side_effect=read),
            patch.object(roster, "apply_change", side_effect=roster.execute),
            patch.object(roster, "write_roster") as write,
        ):
            status, body = self.request(path, headers)
            self.assertEqual(status, 200)
            rows = {row["email"]: row for row in body["accounts"]}
            self.assertEqual(rows[viewer]["alias"], "viewer")
            self.assertEqual(rows[viewer]["fullname"], "viewer")
            self.assertEqual(rows[viewer]["permissions"], [])
            self.assertEqual(rows["multi@example.com"]["permissions"], [])
            self.assertEqual(
                set(rows["single@example.com"]["permissions"]), set(grants.BASIC + grants.DAILY)
            )
            cmd = {
                "action": "Batch",
                "version": body["version"],
                "emails": [viewer],
                "profile": "adjust",
                "poolTargets": {viewer: ["spruce"]},
                "add": ["issue"],
                "remove": [],
            }
            self.assertEqual(self.request(path, headers, "POST", cmd)[0], 400)
            write.assert_not_called()
            # Simulate loss of readback after a replacement. This isn't a rejected write.
            cmd = {
                "action": "Set",
                "version": body["version"],
                "email": viewer,
                "global": False,
                "pools": ["ocean"],
            }
            self.assertEqual(self.request(path, headers, "POST", cmd)[0], 503)
            write.assert_called_once()
            intended = write.call_args.args[1][viewer]
            self.assertEqual(grants.current_policy(intended), grants.edit_policy({}))
            self.assertEqual(grants.managed_roles(intended), {"spruce": "user", "ocean": "admin"})
            self.assertEqual(self.document, original)

    def test_batch_preserves_each_profile_and_grants_without_partial_writes(self):
        from cpa_deck import permissions
        from cpa_deck.managed import portal_admin_roster as roster

        path = "/ops-api/admins"
        headers = self.headers("owner")
        first, second = "multi@example.com", "single@example.com"
        for item in self.accounts.values():
            item.update(alias=item["identity"], fullname=item["identity"])
        self.restrict("multi", "oauth", "issue")
        self.restrict("single", "refresh")
        before = deepcopy(self.document)
        assigned = before["accounts"][first]["poolPolicy"]["assignments"]
        self.assertIsNot(assigned["spruce"], assigned["ocean"])
        self.assertIsNot(assigned["spruce"]["actions"], assigned["ocean"]["actions"])

        def read():
            return json.dumps(self.document).encode(), self.accounts

        def form():
            code, data = self.request(path, headers)
            self.assertEqual(code, 200)
            self.assertTrue(data["batchPermissions"])
            return data["version"]

        def submit(**fields):
            return self.request(path, headers, "POST", {**cmd, **fields})[0]

        with (
            patch.object(roster, "read_roster", side_effect=read),
            patch.object(roster, "apply_change", side_effect=roster.execute),
            patch.object(roster, "write_roster") as write,
        ):
            cmd = dict(
                action="Batch",
                emails=[first, second],
                profile="adjust",
                poolTargets={first: ["spruce"], second: ["spruce"]},
                add=["limits", "concurrency"],
                remove=["issue"],
                version=form(),
            )
            self.assertEqual(self.request(path, self.headers("multi"), "POST", cmd)[0], 403)
            for invalid in (
                dict(emails=[first, "missing@example.com"]),
                dict(emails=[first, "owner@example.com"]),
                dict(emails=[first, "viewer@example.com"]),
                dict(emails=[first, first]),
                dict(emails=[first, first.upper()]),
                dict(emails=[first, {}]),
                dict(emails=[]),
                dict(add=["issue"]),
                dict(add=["notAnAction"]),
                dict(add=["oauth", "oauth"]),
                dict(add=["oauth"]),
                dict(remove=["refresh"]),
                dict(poolTargets={first: ["spruce"], second: ["ocean"]}),
                dict(poolTargets={first: ["spruce", "spruce"], second: ["spruce"]}),
                dict(poolTargets={first: ["ocean"]}),
                dict(add=["members"]),
                dict(add=["resumePaused"]),
                dict(add=[], remove=[]),
                dict(pools=["ocean"]),
                dict(alias="No"),
                dict(permissions=[]),
            ):
                self.assertEqual(submit(**invalid), 400, invalid)
            self.assertEqual(self.document, before)
            write.assert_not_called()
            self.assertEqual(submit(), 200)
            write.assert_called_once()
            self.assertEqual(submit(), 409)
            for address, retained in ((first, "oauth"), (second, "refresh")):
                expected = deepcopy(before["accounts"][address])
                expected["poolPolicy"]["assignments"]["spruce"]["actions"] = [
                    "limits",
                    "concurrency",
                    retained,
                ]
                self.assertEqual(self.accounts[address], expected)
                self.assertEqual(
                    permissions.current_policy(self.accounts[address], "spruce")["profile"],
                    "legacy",
                )
            self.assertEqual(
                permissions.current_policy(self.accounts[first], "ocean")["actions"],
                ["issue", "oauth"],
            )
            # An idempotent selection must not rewrite anyone.
            self.assertEqual(submit(version=form()), 200)
            write.assert_called_once()
            self.accounts[second]["enabled"] = False
            self.assertEqual(submit(version=form(), add=["revoke"]), 400)
            self.accounts[second].update(enabled=True, poolPermissions=["issue"])
            self.assertEqual(submit(version=form(), add=["revoke"]), 400)
            self.assertNotIn(
                "revoke", permissions.current_policy(self.accounts[first], "spruce")["actions"]
            )
            write.assert_called_once()

    def test_profile_editor_binds_the_pool_actor_and_authorization_through_apply(self):
        from dataclasses import replace
        from cpa_deck import permissions
        from cpa_deck.managed import lifecycle, portal_admin_roster as roster

        slug = "spruce"
        path = "/ops-pool-api/spruce/profile"
        headers = self.headers("multi")
        features = replace(server.F, lifecycle=True)
        email = "multi@example.com"
        row = self.accounts[email]
        row.update(
            roster.with_policies(
                row,
                {
                    "ocean": permissions.edit_policy({"profile": "daily"}),
                    slug: permissions.edit_policy({"profile": "lead"}),
                },
            )
        )
        read = dict(pool="8317", phase="read")
        job = dict(
            id=secrets.token_hex(12),
            slug=slug,
            action="edit",
            status="queued",
            message="accepted",
        )

        def post(body):
            return self.request(path, headers, "POST", body)

        with (
            patch.object(settings, "_active", replace(cfg, features=features)),
            patch.object(server, "F", features),
            patch.object(
                roster,
                "read_roster",
                side_effect=lambda: (json.dumps(self.document).encode(), self.accounts),
            ),
            patch.object(server.subprocess, "run") as worker,
            patch.object(lifecycle, "current"),
            patch.object(lifecycle, "idle"),
        ):
            self.assertTrue(self.request("/ops-access", headers)[1]["capabilities"]["poolEdit"])
            self.assertEqual(self.request(path, self.headers(), "POST", read)[0], 403)
            self.assertEqual(post(dict(read, pool="8402"))[0], 403)
            self.assertEqual(
                self.request(
                    "/ops-pool-api/ocean/profile", headers, "POST", dict(read, pool="8402")
                )[0],
                403,
            )
            code, reply = post(read)
            self.assertEqual(code, 200)
            self.assertEqual(set(reply["result"]), {"pool", "version", "displayName", "summary"})
            command = dict(
                reply["result"], phase="preview", displayName="North", summary="New name"
            )
            for extra in (dict(code="brook"), dict(actor="other"), dict(action="disable")):
                self.assertEqual(post({**command, **extra})[0], 400)
            worker.assert_not_called()
            worker.return_value.returncode = 0
            worker.return_value.stdout = '{"ok":true,"message":"ok"}'
            code, reply = post(command)
            self.assertEqual(code, 200)
            request = json.loads(worker.call_args.kwargs["input"])
            self.assertEqual(request["actor"], row["memberId"])
            self.assertEqual(request["code"], slug)
            self.assertEqual(lifecycle.plan(request)[2]["displayName"], "North")
            with self.assertRaises(lifecycle.Conflict):
                lifecycle.plan(dict(request, code="brook"))
            apply = dict(reply["result"], phase="apply")
            self.assertEqual(post(dict(apply, summary="Other"))[0], 409)
            row["alias"] = "Changed"
            self.assertEqual(post(apply)[0], 409)
            worker.assert_called_once()
            code, reply = post(command)
            self.assertEqual(code, 200)
            worker.return_value.stdout = json.dumps(dict(ok=True, job=job))
            code, reply = post(dict(reply["result"], phase="apply"))
            self.assertEqual(code, 202)
            self.assertEqual(reply["result"], dict(pool="8317", jobId=job["id"]))
            submitted = json.loads(worker.call_args.kwargs["input"])
            self.assertEqual(lifecycle.plan(submitted)[2]["summary"], "New name")
            row["enabled"] = False
            with self.assertRaises(lifecycle.Conflict):
                lifecycle.plan(submitted)
            self.assertIn(post(read)[0], (401, 403))

    def test_operation_grants_are_independent_for_each_person_and_pool(self):
        from cpa_deck import permissions
        from cpa_deck.managed import portal_admin_roster as roster

        for row in self.accounts.values():
            row.update(alias=row["identity"], fullname=row["identity"])
        path = "/ops-api/admins"
        headers = self.headers("owner")
        session = self.headers("multi")

        def read():
            return json.dumps(self.document).encode(), self.accounts

        def get():
            status, result = self.request(path, headers)
            self.assertEqual(status, 200, result)
            return result

        with (
            patch.object(roster, "read_roster", side_effect=read),
            patch.object(roster, "apply_change", side_effect=roster.execute),
            patch.object(roster, "write_roster"),
        ):
            data = get()
            self.assertEqual(data["permissionOptions"], list(permissions.ACTIONS))
            self.assertTrue(set(self.fixed).isdisjoint(data["permissionOptions"]))
            self.assertTrue(set(self.fixed) <= set(data["basicPermissions"]))
            cmd = dict(
                action="Set",
                email="multi@example.com",
                pools=["spruce", "ocean"],
                version=data["version"],
                poolPolicies={
                    "spruce": dict(profile="advanced", permissions=["limits", "routeView"]),
                    "ocean": dict(profile="daily", permissions=["issue"]),
                },
                **{"global": False},
            )
            for bad in (
                ["all"],
                ["owner"],
                ["test", "test"],
                {"spruce": []},
                True,
                None,
                [1],
                [""],
            ):
                invalid = {**cmd["poolPolicies"], "ocean": dict(profile="daily", permissions=bad)}
                self.assertEqual(
                    self.request(path, headers, "POST", dict(cmd, poolPolicies=invalid))[0], 400
                )
            for invalid in (
                {"poolPolicies": {"spruce": cmd["poolPolicies"]["spruce"]}},
                {"permissions": []},
                {"profile": "lead"},
                *(
                    {
                        "poolPolicies": {
                            **cmd["poolPolicies"],
                            "ocean": dict(profile="daily", permissions=[blocked]),
                        }
                    }
                    for blocked in permissions.NO_DAILY
                ),
            ):
                self.assertEqual(self.request(path, headers, "POST", {**cmd, **invalid})[0], 400)
            self.assertEqual(self.request(path, session, "POST", cmd)[0], 403)
            self.assertEqual(self.request(path, headers, "POST", cmd)[0], 200)
            self.assertEqual(self.request(path, headers, "POST", cmd)[0], 409)
            # Even assigning both current pools cannot grant global access.
            actor = self.accounts[cmd["email"]]
            self.assertEqual(actor["poolRoles"], {"spruce": "user", "ocean": "user"})
            access = self.request("/ops-access", session)[1]
            self.assertEqual(access["role"], "pool-admin")
            self.assertEqual(set(access["permissions"]), set(permissions.BASIC))
            self.assertEqual(
                set(access["poolPermissions"]["spruce"]),
                {"limits", "routeView", *permissions.BASIC},
            )
            self.assertEqual(set(access["poolPermissions"]["ocean"]), {"issue", *permissions.BASIC})
            self.assertEqual(
                set(self.request("/ops-access", self.headers())[1]["permissions"]),
                set(permissions.BASIC + permissions.DAILY),
            )
            self.assertEqual(self.request("/ops-api/operations", session)[0], 403)
            for slug in ("spruce", "ocean"):
                for action, required in permissions.ROUTES.items():
                    if required in access["poolPermissions"][slug]:
                        continue
                    with self.subTest(slug=slug, action=action):
                        code, _ = self.request(
                            f"/ops-pool-api/{slug}/{action}", session, "POST", {}
                        )
                        self.assertEqual(code, 403)
            current = get()
            saved = next(item for item in current["accounts"] if item["email"] == cmd["email"])
            self.assertEqual(set(saved["permissions"]), set(permissions.BASIC))
            self.assertEqual(
                saved["poolPolicies"], permissions.projected(permissions.pool_policies(actor))
            )
            self.assertEqual(set(saved["pools"]), {"spruce", "ocean"})
            old = dict(cmd, pools=["ocean"], version=current["version"])
            del old["poolPolicies"]
            self.assertEqual(self.request(path, headers, "POST", old)[0], 200)
            self.assertEqual(
                self.request("/ops-access", session)[1]["permissions"],
                access["poolPermissions"]["ocean"],
            )
            self.assertEqual(self.request("/ops-pool-api/spruce/status", session)[0], 403)
            self.assertEqual(
                self.request("/ops-pool-api/ocean/quota/guard", session, "POST", {})[0], 403
            )
            reassign = dict(old, pools=cmd["pools"], version=get()["version"])
            self.assertEqual(self.request(path, headers, "POST", reassign)[0], 200)
            self.assertEqual(
                set(self.request("/ops-access", session)[1]["poolPermissions"]["spruce"]),
                set(permissions.DAILY + permissions.BASIC),
            )
            self.assertEqual(
                self.request(
                    path,
                    headers,
                    "POST",
                    dict(action="Remove", email=cmd["email"], version=get()["version"]),
                )[0],
                200,
            )
            self.assertIn(self.request("/ops-access", session)[0], (401, 403))
            self.assertEqual(
                self.request(
                    path,
                    headers,
                    "POST",
                    dict(old, pools=["spruce"], version=get()["version"], profile="daily"),
                )[0],
                200,
            )
            latest = self.request("/ops-access", session)[1]
            self.assertEqual(set(latest["permissions"]), set(permissions.DAILY + permissions.BASIC))
            self.assertEqual([p["slug"] for p in latest["pools"]], ["spruce"])

    def test_older_selections_cannot_grant_advanced_actions_or_merge_conflicting_lists(self):
        from cpa_deck import permissions
        from cpa_deck.managed import portal_admin_roster as roster

        for item in self.accounts.values():
            item.update(alias=item["identity"], fullname=item["identity"])
        email = "multi@example.com"
        actor = self.accounts[email]
        old = ["members", "settings", "limits", "billing", "oauth", "accounts"]
        actor.update(poolRoles={"spruce": "user", "ocean": "user"}, poolPermissions=old)
        scope = self.headers("multi")
        path = "/ops-api/admins"
        owner = self.headers("owner")

        def read():
            return json.dumps(self.document).encode(), self.accounts

        def row():
            code, body = self.request(path, owner)
            self.assertEqual(code, 200, body)
            account = next(e for e in body["accounts"] if e["email"] == email)
            return account, body["version"]

        def assign(**kwargs):
            return self.request(
                path,
                owner,
                "POST",
                {
                    "version": row()[1],
                    "email": email,
                    "action": "Set",
                    "pools": ["ocean"],
                    "global": False,
                    **kwargs,
                },
            )[0]

        with (
            patch.object(roster, "read_roster", side_effect=read),
            patch.object(roster, "apply_change", side_effect=roster.execute),
            patch.object(roster, "write_roster"),
        ):
            actual = self.request("/ops-access", scope)[1]["permissions"]
            daily = set(permissions.BASIC + permissions.DAILY)
            self.assertEqual(set(actual), daily)
            self.assertEqual(assign(), 200)
            self.assertNotIn("poolPermissions", self.accounts[email])
            self.assertEqual(set(permissions.pool_grants(self.accounts[email])), daily)
            self.assertEqual(self.accounts[email]["poolRoles"], {"ocean": "user"})
            # A different selection made in 0.7.0 after rollback must not combine
            # with the newer list. The owner can repair just this account.
            self.accounts[email].update(poolPermissions=["revoke"], poolRoles={"spruce": "user"})
            self.assertIn(self.request("/ops-access", scope)[0], (401, 403))
            account, _ = row()
            self.assertEqual((account["enabled"], account["needsReview"]), (False, True))
            self.assertFalse(account["pools"] or account["permissions"])
            self.assertEqual(assign(), 400)
            self.assertEqual(assign(permissions=["issue"]), 400)
            self.assertEqual(assign(profile="daily", permissions=["issue"]), 200)
            self.assertEqual(
                set(self.request("/ops-access", scope)[1]["permissions"]),
                {"issue", *permissions.BASIC},
            )
            self.assertNotIn("poolPermissions", self.accounts[email])
            self.assertEqual(self.accounts[email]["poolRoles"], {"ocean": "user"})
            self.assertEqual(self.request("/ops-pool-api/spruce/status", scope)[0], 403)
            self.accounts[email]["enabled"] = False
            self.assertEqual(assign(), 200)
            self.assertEqual(set(self.request("/ops-access", scope)[1]["permissions"]), daily)
            self.assertEqual(assign(permissions=list(permissions.MANAGED)), 400)
            self.assertEqual(assign(permissions=list(permissions.DELEGATED)), 400)
            self.assertNotIn("poolActions", self.accounts[email])
            self.assertEqual(set(self.request("/ops-access", scope)[1]["permissions"]), daily)
            self.assertEqual(self.accounts[email]["poolRoles"], {"ocean": "user"})
        for field, value in (
            ("poolActions", None),
            ("poolActions", ["all"]),
            ("poolPermissions", ["exportAccounts"]),
        ):
            with self.assertRaises(ValueError):
                permissions.managed_roles({"poolRoles": {"spruce": "user"}, field: value})

    def deck_command(self, command, *, user="single", path="upstream", slug="spruce", headers=None):
        return self.request(
            f"/ops-pool-api/{slug}/{path}",
            {**self.headers(user), "X-Ops-Pool": slug, **(headers or {})},
            "POST",
            {"pool": "8317", **command},
        )

    def test_deck_workspace_is_bound_to_the_active_assignment(self):
        from cpa_deck.managed import workspace
        import gzip

        def asset(name, role="single", pool="spruce"):
            conn = http.client.HTTPConnection("127.0.0.1", self.app.server_port, timeout=4)
            headers = {**self.headers(role), "X-Ops-Pool": pool, "Accept-Encoding": "gzip"}
            try:
                conn.request("GET", "/ops-pool-api/spruce/workspace/" + name, headers=headers)
                response = conn.getresponse()
                raw = response.read()
                if response.getheader("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return response.status, dict(response.getheaders()), raw
            finally:
                conn.close()

        for role in ("owner", "single", "multi"):
            status, headers, page = asset("?lang=en", role)
            self.assertEqual(status, 200)
            self.assertIn("private, no-store", headers["Cache-Control"])
            self.assertIn(workspace._preload(), headers["Content-Security-Policy"])
            self.assertIn(b"app.js", page)
        for filename in workspace._FILES:
            status, headers, raw = asset(filename + "?v=0.10.0")
            self.assertEqual(status, 200)
            self.assertGreater(len(raw), 100)
            self.assertEqual(headers["Vary"], "Accept-Encoding")
            self.assertNotIn("@example.com", raw.decode())
        for name in ("admins.js", "app.js?token=demo", "?pool=ocean", "other", "index.html"):
            self.assertIn(asset(name)[0], {400, 403, 404})
        self.assertEqual(asset("app.js", "viewer")[0], 403)
        self.assertEqual(asset("upstream.js", pool="ocean")[0], 403)
        self.accounts["single@example.com"]["enabled"] = False
        self.assertEqual(asset("upstream.js")[0], 403)

    def preset(self, name, profile, *actions):
        from cpa_deck import permissions
        from cpa_deck.managed.portal_admin_roster import with_policy

        email = name + "@example.com"
        row = self.accounts[email]
        policy = permissions.edit_policy(
            dict(profile=profile, permissions=list(actions)) if actions else dict(profile=profile)
        )
        assigned = [p for p, role in permissions.managed_roles(row).items() if role == "admin"]
        self.accounts[email] = with_policy(row, assigned, policy)

    def test_fast_is_a_scoped_grant_not_inherited_from_older_accounts(self):
        from cpa_deck import permissions
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            read = {"action": "fast"}
            self.restrict("single", *permissions.DELEGATED)
            self.assertEqual(self.deck_command(read)[0], 403)
            old = [key for key in permissions.ACTIONS if key != "fast"]
            for profile, keys in (("daily", ()), ("advanced", ()), ("lead", old)):
                self.preset("single", profile, *keys)
                self.assertEqual(self.deck_command(read)[0], 403)
                access = self.request("/ops-access", self.headers("single"))[1]
                self.assertNotIn("fastControl", access["capabilities"])
            self.assertFalse(tools.native)
            self.preset("single", "lead")
            self.assertTrue(
                self.request("/ops-access", self.headers("single"))[1]["capabilities"][
                    "fastControl"
                ]
            )
            self.assertEqual(self.deck_command(read, slug="ocean")[0], 403)
            self.assertEqual(self.deck_command(read, user="viewer")[0], 403)
            self.assertFalse(tools.native)
            preview = self.deck_command(read)[1]["result"]
            self.assertEqual(set(preview), {"enabled", "version", "billing"})
            self.assertIs(preview["enabled"], False)
            self.assertIs(preview["billing"], True)
            save = dict(action="fastSet", enabled=True, version=preview["version"])
            self.assertEqual(self.deck_command(save, user="owner")[0], 409)
            with server.MUTATION_LOCK:
                self.assertEqual(self.deck_command(save)[0], 429)
                self.assertEqual(tools.generation, 0)
            self.assertEqual(self.deck_command(save)[0], 200)
            self.assertEqual(tools.payload, {"filter": []})
            self.assertEqual(self.deck_command(save)[0], 409)
            owner = self.deck_command(read, user="owner")[1]["result"]
            self.assertIs(owner["enabled"], True)
            self.assertEqual(
                self.deck_command(
                    dict(save, enabled=False, version=owner["version"]), user="owner"
                )[0],
                200,
            )
            self.preset("single", "daily", "fast")
            latest = self.deck_command(read)[1]["result"]
            tools.after_read = lambda: self.preset("single", "daily")
            self.assertEqual(self.deck_command(dict(save, version=latest["version"]))[0], 403)
            self.assertEqual(tools.generation, 2)
            self.assertIs(tools.billing_settings["codex_fast_mode_billing"], True)
            self.assertFalse(tools.probes)

    def test_fast_regrant_and_restored_pool_directory_retire_old_previews(self):
        from tests.pool_tools import PoolTools

        def replace(path, raw):
            other = path.with_suffix(".new")
            other.write_bytes(raw)
            other.replace(path)

        with PoolTools().running(server) as tools:
            roster = Path(cfg.paths.roster)
            registry = Path(cfg.paths.registry)
            read = {"action": "fast"}
            self.preset("single", "lead")
            original = json.dumps(self.document).encode()
            replace(roster, original)
            for target in (roster, registry):
                preview = self.deck_command(read)[1]["result"]
                save = dict(action="fastSet", enabled=True, version=preview["version"])
                if target == roster:
                    self.preset("single", "daily")
                    replace(roster, json.dumps(self.document).encode())
                    self.assertEqual(self.deck_command(save)[0], 403)
                    self.preset("single", "lead")
                    self.assertEqual(json.dumps(self.document).encode(), original)
                replace(target, original if target == roster else registry.read_bytes())
                self.assertEqual(self.deck_command(save)[0], 409)
                self.assertEqual(tools.generation, 0)
            latest = self.deck_command(read)[1]["result"]
            tools.after_read = lambda: replace(roster, original)
            self.assertEqual(self.deck_command(dict(save, version=latest["version"]))[0], 403)
            self.assertFalse(any(m != "GET" for m, _ in tools.native))

            # Even a byte-identical roster replacement after the PUT invalidates
            # the request. Never report success or send a second write.
            tools.after_read = None
            latest = self.deck_command(read)[1]["result"]
            tools.native.clear()
            tools.after_read = lambda: replace(roster, original) if tools.generation else None
            status, body = self.deck_command(dict(save, version=latest["version"]))
            self.assertEqual(status, 403)
            self.assertEqual([method for method, _ in tools.native], ["GET", "PUT"])
            self.assertEqual(tools.generation, 1)
            self.assertNotIn("version", body.get("result", {}))
            self.assertNotIn("enabled", body.get("result", {}))
            tools.after_read = None
            self.assertIs(self.deck_command(read)[1]["result"]["enabled"], True)
            self.assertEqual(tools.generation, 1)

    def test_provider_routes_are_tied_to_family_and_preserve_native_options(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            custom = deepcopy(tools.groups[tools.family][1])
            tools.official_groups()
            tools.groups[tools.family].append(custom)
            expected = {
                "moonshotCN": "https://api.moonshot.cn/v1",
                "glm": "https://open.bigmodel.cn/api/paas/v4",
                "glmGlobal": "https://api.z.ai/api/paas/v4",
                "deepseekCodex": "https://api.deepseek.com",
            }

            def listing():
                code, data = self.deck_command(dict(action="providers"))
                self.assertEqual(code, 200)
                result = data["result"]
                self.assertEqual(result["skipped"], 1)
                for hidden in ("fixture-", "other.example.com", "connection-pool", "websockets"):
                    self.assertNotIn(hidden, str(result))
                return {p["type"]: p["ref"] for p in result["providers"]}

            for role in ("daily", "advanced", "lead"):
                self.preset("single", role)
                seen = listing()
                self.assertEqual(set(seen), set(expected))
                for kind, ref in seen.items():
                    with self.subTest(kind=kind, role=role):
                        self.assertEqual(
                            self.deck_command(dict(action="providerReveal", ref=ref))[0],
                            200 if role == "lead" else 403,
                        )
                        if role != "lead":
                            self.assertEqual(
                                self.deck_command(dict(action="providerDelete", ref=ref))[0], 403
                            )
                            self.assertEqual(
                                self.deck_command(
                                    dict(action="providerEdit", ref=ref, key="", models=["other"])
                                )[0],
                                403,
                            )
                        self.assertEqual(
                            self.deck_command(dict(action="savedModels", ref=ref))[0], 200
                        )
                        base = expected[kind]
                        self.assertEqual(tools.probes[-1], ("GET", base + "/models"))
                        args = dict(action="savedTest", ref=ref, model=tools.model)
                        ticket = self.deck_command(args)[1]["result"]["ticket"]
                        args.update(ticket=ticket)
                        self.assertEqual(self.deck_command(args)[0], 200)
                        path = "/responses" if kind == "deepseekCodex" else "/chat/completions"
                        self.assertEqual(tools.probes[-1], ("POST", base + path))
                        self.assertEqual(self.deck_command(args)[0], 409)
            self.assertEqual(len(tools.probes), 3 * 2 * len(expected))
            self.assertEqual(tools.generation, 0)
            for kind in expected:
                family = "codex" if kind == "deepseekCodex" else tools.family
                want = deepcopy(tools.groups)
                change = dict(
                    action="providerEdit",
                    ref=listing()[kind],
                    key="replacement-" + kind,
                    models=[tools.model, "extra"],
                )
                self.assertEqual(self.deck_command(change)[0], 200)
                self.assertEqual(self.deck_command(change)[0], 409)
                want[family][0]["keys"][0]["api-key"] = change["key"]
                want[family][0]["models"].append({"name": "extra"})
                self.assertEqual(tools.groups, want)
                self.assertEqual(
                    self.deck_command(dict(action="providerDelete", ref=listing()[kind]))[0], 200
                )
                del want[family][0]
                self.assertEqual(tools.groups, want)
            self.assertEqual(tools.groups[tools.family], [custom])

    def test_deepseek_responses_requires_a_catalog_but_preserves_existing_keys(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            self.preset("single", "lead")
            tools.groups = {}

            def listing():
                return self.deck_command(dict(action="providers"))[1]["result"]

            command = dict(
                action="providerAdd",
                version=listing()["version"],
                type="deepseekCodex",
                key="sample-responses",
                name="",
                models=[],
            )
            self.assertEqual(self.deck_command(command)[0], 400)
            self.assertEqual(tools.generation, 0)
            self.assertEqual(self.deck_command(dict(command, models=["demo"]))[0], 200)
            ref = listing()["providers"][0]["ref"]
            for key in ("", "another-response"):
                change = dict(action="providerEdit", ref=ref, key=key, models=[])
                self.assertEqual(self.deck_command(change)[0], 400)
            self.assertEqual(tools.generation, 1)
            group = tools.groups["codex"][0]
            self.assertEqual(group["models"], [{"name": "demo"}])
            # A legacy empty catalog can still rotate or append a key.
            del group["models"]
            tools.generation += 1
            for action, fields in (
                ("providerEdit", dict(key="legacy-new", models=None)),
                ("providerAppend", dict(key="legacy-second")),
            ):
                ref = listing()["providers"][0]["ref"]
                self.assertEqual(self.deck_command(dict(action=action, ref=ref, **fields))[0], 200)
                self.assertNotIn("models", tools.groups["codex"][0])
            native = dict(command, type="codex", version=listing()["version"], key="native-demo")
            self.assertEqual(self.deck_command(native)[0], 200)
            self.assertNotIn("models", tools.groups["codex"][-1])
            self.assertFalse(tools.probes)

    def test_deepseek_append_uses_the_group_default_not_the_visible_key_override(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            for has_default in (False, True):
                default = [{"name": "group-route"}] if has_default else []
                own = [] if has_default else [{"name": "key-route"}]
                tools.groups = {
                    "codex": [
                        {
                            "base-url": "https://api.deepseek.com",
                            "models": default,
                            "keys": [{"api-key": "fixture-existing", "models": own}],
                        }
                    ]
                }
                tools.generation += 1
                for right in ("issue", "providerReplace", "limits"):
                    self.preset("single", "daily", right)
                    code, data = self.deck_command(dict(action="providers"))
                    self.assertEqual(code, 200)
                    result = data["result"]
                    row = result["providers"][0]
                    self.assertNotIn("modelGroups", result)
                    self.assertNotIn("group-route", str(data))
                    self.assertIs(row["groupHasModels"], has_default)
                    self.assertIs(row["ownModels"], True)
                cmd = dict(action="providerAppend", ref=row["ref"], key="fixture-extra")
                self.assertEqual(self.deck_command(cmd)[0], 200)
                group = tools.groups["codex"][0]
                self.assertEqual(group["models"], default)
                self.assertEqual(group["keys"][0]["models"], own)
                self.assertEqual(group["keys"][1], {"api-key": "fixture-extra"})
            self.assertFalse(tools.probes)

    def test_catalog_errors_and_empty_results_are_distinct_and_do_not_generate(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            self.restrict("single", "models")
            stored = self.deck_command(dict(action="providers"))[1]["result"]["providers"][0]
            self.assertEqual(stored["models"], [tools.model])
            self.assertNotIn(tools.provider, json.dumps(stored))
            for cmd in (
                dict(action="models", type="deepseek", key="sample-unlisted"),
                dict(action="savedModels", ref=stored["ref"]),
            ):
                for tools.rejection, reason in (
                    (401, "catalogDenied"),
                    (403, "catalogDenied"),
                    (404, "noCatalog"),
                    (405, "noCatalog"),
                    (429, "throttled"),
                    (503, "unavailable"),
                ):
                    code, answer = self.deck_command(cmd)
                    self.assertEqual(code, 502)
                    self.assertEqual(answer["result"], {"reason": reason})
                    self.assertNotIn(tools.private, str(answer))
                tools.rejection = None
                tools.model_ids = []
                code, answer = self.deck_command(cmd)
                self.assertEqual(code, 200)
                self.assertEqual(answer["result"], {"models": []})
            self.assertEqual([m for m, _ in tools.probes], ["GET"] * 14)
            self.assertEqual(tools.generation, 0)

    def test_provider_native_only_types_and_invalid_extensions_cannot_send_or_override(self):
        from tests.pool_tools import PoolTools
        from cpa_deck.managed import deck_providers as providers

        with PoolTools().running(server) as tools:
            self.preset("single", "lead")
            for name, (family, base, _) in providers._STORED.items():
                group = {"keys": [{"api-key": "private-sample"}]}
                if base:
                    group["base-url"] = base
                if family == tools.family:
                    group.update(name="Check", models=[{"name": "example"}])
                tools.groups = {family: [group]}
                query = self.deck_command(dict(action="providers"))[1]["result"]
                (row,) = query["providers"]
                self.assertEqual(row["type"], name)
                command = dict(
                    action="providerAdd",
                    type=name,
                    key="entry",
                    name="Other",
                    models=["demo"],
                    version=query["version"],
                )
                self.assertEqual(self.deck_command(command)[0], 400)
                for action in ("savedModels", "savedTest"):
                    args = dict(action=action, ref=row["ref"])
                    if action == "savedTest":
                        args.update(model="demo")
                    self.assertEqual(self.deck_command(args)[0], 403)
                self.assertEqual(
                    self.deck_command(
                        dict(
                            action="providerEdit", ref=row["ref"], key="fixture-update", models=None
                        )
                    )[0],
                    200,
                )
                self.assertEqual(tools.groups[family][0]["keys"][0]["api-key"], "fixture-update")
            tools.official_groups()
            original = deepcopy(tools.groups[tools.family][1])
            for bad in (
                {"connection-pool": {"proxy-url": "https://other.example.com"}},
                {"connection-pool": {"enabled": 1}},
                {"connection-pool": {"max-idle-conns-per-host": False}},
                {"connection-pool": {"idle-conn-timeout": ["invalid"]}},
                {"base_url": "https://open.bigmodel.cn/api/paas/v4"},
                {"headers": {"user-agent": "demo"}},
                {"account-id": {"key": "hidden"}},
                {"base-url": "https://open.bigmodel.cn/api/paas"},
                {"base-url": "https://open.bigmodel.cn/api/paas/v4?"},
                {"base-url": "https://open.bigmodel.cn.example.com/api/paas/v4"},
            ):
                tools.groups = {tools.family: [{**original, **bad}]}
                value = self.deck_command(dict(action="providers"))[1]["result"]
                self.assertEqual(value["providers"], [])
                self.assertEqual(value["skipped"], 1)
            self.assertFalse(tools.probes)

    def test_custom_key_is_not_a_write_target_or_a_reason_to_hide_its_sibling(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            self.preset("single", "lead")
            group = tools.groups[tools.family][0]
            private = {"api-key": "via-gateway", "proxy-url": "https://other.example.com"}
            group["keys"].insert(0, deepcopy(private))
            group["connection-pool"] = {"enabled": False}

            def sole():
                listing = self.deck_command(dict(action="providers"))[1]["result"]
                self.assertNotIn("via-gateway", str(listing))
                self.assertNotIn("other.example.com", str(listing))
                (item,) = listing["providers"]
                self.assertEqual((item["position"], item["count"]), (2, 2))
                self.assertTrue(item["modelsLocked"])
                return item["ref"]

            ref = sole()
            self.assertEqual(
                self.deck_command(dict(action="providerEdit", key="", models=["demo"], ref=ref))[0],
                403,
            )
            self.assertEqual(
                self.deck_command(dict(action="models", type="deepseek", key=private["api-key"]))[
                    0
                ],
                403,
            )
            self.assertFalse(tools.probes)
            self.assertEqual(
                self.deck_command(
                    dict(action="providerEdit", key="example-new", models=None, ref=ref)
                )[0],
                200,
            )
            self.assertEqual(self.deck_command(dict(action="providerDelete", ref=sole()))[0], 200)
            self.assertEqual(tools.groups[tools.family][0]["keys"], [private])
            self.assertEqual(tools.groups[tools.family][0]["connection-pool"], {"enabled": False})
            self.assertEqual(
                self.deck_command(dict(action="providers"))[1]["result"]["providers"], []
            )

    def test_provider_names_and_model_overrides_do_not_disclose_an_existing_key(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            self.preset("single", "daily")
            private = "fixture-secret-label"
            for extra in (
                {"name": private},
                {"models": [{"name": "prefix-" + private}]},
                {"keys": [{"api-key": "demo-public", "models": [private]}]},
            ):
                group = {"keys": [{"api-key": "demo-public"}], **extra}
                group["keys"].append({"api-key": private, "proxy-url": "https://other.example.com"})
                tools.groups = {"codex": [group]}
                code, reply = self.deck_command(dict(action="providers"))
                self.assertEqual(code, 200)
                self.assertNotIn(private, str(reply))
                self.assertEqual(reply["result"]["providers"], [])
            self.assertTrue(all(method == "GET" for method, _ in tools.native))

    def test_provider_custom_entries_help_owner_and_hide_raw_values(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            tools.groups[tools.family].pop(0)
            tools.groups.update(
                {
                    "interactions": [
                        {
                            "base-url": "https://other.example.com",
                            "keys": [{"api-key": "a-private-key"}] * 3,
                        }
                    ],
                    "codex": [
                        {
                            "keys": [{"api-key": "private-codex"}],
                            "disable-image-generation": "invalid",
                        }
                    ],
                    "claude": [
                        {
                            "keys": [
                                {"api-key": "irrelevant", "headers": {"x-api-key": "never-expose"}}
                            ]
                        }
                    ],
                }
            )
            self.preset("single", "daily")
            for actor in ("owner", "single"):
                code, value = self.deck_command(dict(action="providers"), user=actor)
                self.assertEqual(code, 200)
                reply = value["result"]
                for secret in (
                    "a-private-key",
                    "private-codex",
                    "other.example.com",
                    "never-expose",
                    "custom-example",
                ):
                    self.assertNotIn(secret, json.dumps(reply))
                self.assertFalse(reply["providers"])
                self.assertEqual(reply["skipped"], 4)
                if actor == "owner":
                    self.assertEqual(reply["nativeOnly"]["groups"], 3)
                    self.assertEqual(reply["nativeOnly"]["groupKeys"], 5)
                    self.assertEqual(reply["nativeOnly"]["individual"], 1)
                    self.assertEqual(reply["nativeOnly"]["target"], 2)
                else:
                    self.assertNotIn("nativeOnly", reply)
            self.assertFalse(tools.probes)
            self.assertEqual({method for method, _ in tools.native}, {"GET"})

    def test_per_key_model_overrides_and_native_mapping_preserve_credentials(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            own = [{"name": "separate", "alias": "my-alias"}]
            tools.groups["codex"] = [
                dict(
                    keys=[{"api-key": "protected-demo", "models": own}], models=[{"name": "base"}]
                ),
                dict(
                    keys=[
                        {"api-key": "second-demo", "models": []},
                        {"api-key": "third-demo", "models": None},
                    ],
                    models=["shared"],
                ),
            ]
            self.preset("single", "lead")
            records = self.deck_command({"action": "providers"})[1]["result"]
            a, b, c = [p for p in records["providers"] if p["type"] == "codex"]
            self.assertEqual(a["models"], ["separate"])
            self.assertEqual(b["models"], [])
            self.assertNotIn("ownModels", c)
            self.assertEqual(records["modelGroups"][c["modelGroup"]], ["shared"])
            self.assertTrue(all(r["modelsLocked"] for r in (a, b, c)))
            edit = dict(action="providerEdit", ref=a["ref"])
            self.assertEqual(self.deck_command(dict(edit, key="", models=["other"]))[0], 403)
            self.assertEqual(self.deck_command(dict(edit, key="new-sample", models=None))[0], 200)
            self.assertEqual(tools.groups["codex"][0]["keys"][0]["models"], own)
            self.assertEqual(tools.groups["codex"][0]["models"], [{"name": "base"}])

    def test_granular_provider_and_credit_controls_reject_unselected_actions_before_writes(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            original = deepcopy(tools.groups)
            for role in ("daily", "advanced", "lead"):
                self.preset("single", role)
                reply = self.deck_command({"action": "providers"})[1]["result"]
                ref = reply["providers"][0]["ref"]
                if role != "lead":
                    for op in (
                        dict(action="providerDelete"),
                        dict(action="providerReveal"),
                        dict(action="providerEdit", key="", models=["other"]),
                        dict(action="providerEdit", key="other-sample", models=["other"]),
                    ):
                        self.assertEqual(self.deck_command(dict(op, ref=ref))[0], 403)
                    acc = self.deck_command({"action": "accounts"})[1]["result"]["accounts"][0]
                    self.assertNotIn("priority", acc)
                    self.assertEqual("note" in acc, role == "advanced")
                    self.assertEqual(
                        self.deck_command(
                            dict(action="accountStatus", ref=acc["ref"], disabled=True)
                        )[0],
                        200 if role == "advanced" else 403,
                    )
                    self.assertEqual(
                        self.deck_command(
                            dict(action="accountStatus", ref=acc["ref"], disabled=False)
                        )[0],
                        403,
                    )
                    self.assertEqual(
                        self.deck_command(dict(action="accountDelete", ref=acc["ref"]))[0], 403
                    )
                    with patch.object(server, "update_quota_guard") as guard:
                        self.assertEqual(
                            self.deck_command(dict(action="disable-resume"), path="quota/guard")[0],
                            403,
                        )
                        guard.assert_not_called()
                cmd = dict(action="providerEdit", ref=ref, key="new-" + role, models=None)
                self.assertEqual(self.deck_command(cmd)[0], 403 if role == "daily" else 200)
                self.assertEqual(
                    tools.groups[tools.family][0]["models"], original[tools.family][0]["models"]
                )
            self.preset("single", "daily", "providerModels")
            ref = self.deck_command({"action": "providers"})[1]["result"]["providers"][0]["ref"]
            self.assertEqual(
                self.deck_command(dict(action="providerEdit", ref=ref, key="other", models=None))[
                    0
                ],
                403,
            )
            self.assertEqual(
                self.deck_command(dict(action="providerEdit", ref=ref, key="", models=["other"]))[
                    0
                ],
                200,
            )
            self.assertEqual(tools.groups[tools.family][0]["keys"][0]["api-key"], "new-lead")
            self.assertFalse(tools.probes)

    def test_deck_actions_are_personal_and_projection_excludes_client_secrets(self):
        from tests.pool_tools import PoolTools
        from cpa_deck.managed import deck_upstream

        with PoolTools().running(server) as tools:
            for command in ("accounts", "providers"):
                for user in ("single", "owner", "multi"):
                    status, result = self.deck_command(dict(action=command), user=user)
                    self.assertEqual(status, 200, result)
                    self.assertGreaterEqual(len(result["result"][command]), 1)
                    self.assertNotIn(tools.client, json.dumps(result))
                    self.assertNotIn(tools.provider, json.dumps(result))
                    self.assertNotIn("auth_index", json.dumps(result))
                self.assertEqual(self.deck_command(dict(action=command), user="viewer")[0], 403)
            self.restrict("single")
            status, data = self.deck_command(dict(action="providers"))
            self.assertEqual(status, 200)
            self.assertNotIn(tools.provider, json.dumps(data))
            prior = len(tools.native)
            for action in deck_upstream._ACTIONS:
                if action == "providers":
                    continue
                status, result = self.deck_command(dict(action=action))
                expected = 400 if action in {"providerAdd", "providerAppend"} else 403
                self.assertEqual(status, expected, (action, result))
                self.assertNotIn("secret", json.dumps(result))
            self.assertEqual(len(tools.native), prior)
            self.restrict("single", "models")
            for args in ({"pool": "8402"}, {"url": "https://example.com/"}, {"headers": {}}):
                self.assertIn(self.deck_command(dict(action="providers", **args))[0], (400, 403))
            for header in ({"X-Ops-Pool": "ocean"}, {"Origin": "https://example.com"}):
                self.assertEqual(
                    self.deck_command(dict(action="providers"), headers=header)[0], 403
                )
            self.assertEqual(self.deck_command(dict(action="providers"), slug="ocean")[0], 403)
            self.assertEqual(len(tools.native), prior)
            listed = self.deck_command(dict(action="providers"))[1]["result"]
            self.assertEqual(listed["skipped"], 1)
            self.assertEqual(listed["providers"][0]["suffix"], tools.provider[-4:])
            self.assertNotIn(tools.provider, json.dumps(listed))
            self.assertNotIn("custom-example", json.dumps(listed))
            ref = listed["providers"][0]["ref"]
            self.assertEqual(self.deck_command(dict(action="providerReveal", ref=ref))[0], 403)
            self.assertEqual(
                self.deck_command(dict(action="savedModels", ref=ref), user="multi")[0], 409
            )
            self.assertEqual(tools.probes, [])
            self.assertNotIn(tools.private, json.dumps(self.deck_command(dict(action="accounts"))))
            tools.after_read = lambda: self.accounts["single@example.com"].update(enabled=False)
            status, result = self.deck_command(dict(action="providers"))
            self.assertEqual(status, 403)
            self.assertNotIn("result", result)

    def test_existing_client_key_requires_a_current_directory_link(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            fields = dict(keyId=tools.key, memberId=tools.member, memberVersion=1)
            path = "keys/reveal"
            for rights in [[], ["issue"], ["revoke", "limits", "providers"]]:
                self.restrict("single", *rights)
                self.assertEqual(self.deck_command(fields, path=path)[0], 403)
            self.restrict("single", "keyView")
            code, body = self.deck_command(fields, path=path)
            self.assertEqual(code, 200, body)
            self.assertEqual(body["result"], dict(secret=tools.client))
            for change in ({"keyId": "0" * 18}, {"memberVersion": True}, {"memberId": None}):
                self.assertEqual(self.deck_command({**fields, **change}, path=path)[0], 409)
            tools.meta["_members"][tools.member]["version"] += 1
            self.assertEqual(self.deck_command(fields, path=path)[0], 409)
            tools.meta.clear()
            unlinked = dict(keyId=tools.key, memberId=None, memberVersion=None)
            self.assertEqual(
                self.deck_command(unlinked, path=path)[1]["result"]["secret"], tools.client
            )
            with patch.object(
                server,
                "read_api_keys",
                side_effect=lambda *_: (self.restrict("single"), [tools.client])[1],
            ):
                status, result = self.deck_command(unlinked, path=path)
                self.assertEqual(status, 403)
                self.assertNotIn(tools.client, json.dumps(result))
            self.assertFalse(tools.native or tools.probes)

    def test_deck_provider_saved_hand_and_model_permissions_do_not_imply_one_another(self):
        from cpa_deck.managed import deck_providers, deck_upstream
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            raw = dict(type="deepseek", key="sample-entered", model=tools.model)
            self.restrict("single", "test")
            status, listing = self.deck_command(dict(action="providers"))
            self.assertEqual(status, 200)
            entry = listing["result"]["providers"][0]
            self.assertEqual(entry["suffix"], tools.provider[-4:])
            self.assertNotIn(tools.provider, json.dumps(listing))
            ref = entry["ref"]
            for command in (
                dict(action="providerReveal", ref=ref),
                dict(action="providerDelete", ref=ref),
                dict(action="providerEdit", ref=ref, key="other-sample", models=None),
                dict(action="providerEdit", ref=ref, key="", models=["another-model"]),
            ):
                self.assertEqual(self.deck_command(command)[0], 403, command["action"])
            self.assertEqual(
                self.deck_command(dict(action="models", type="deepseek", key=raw["key"]))[0], 403
            )
            for wrong in (raw["key"], "test-" + raw["key"]):
                status, reply = self.deck_command(dict(raw, action="test", model=wrong))
                self.assertEqual(status, 400)
                self.assertNotIn(raw["key"], str(reply))
            self.assertFalse(tools.probes)
            for kind in deck_providers.TYPES:
                command = dict(action="test", **{**raw, "type": kind})
                before = len(tools.probes)
                code, reply = self.deck_command(command)
                self.assertEqual(code, 200, (kind, reply))
                self.assertEqual(len(tools.probes), before)
                command.update(reply["result"])
                self.assertEqual(self.deck_command(dict(command, model="example-2"))[0], 409)
                code, reply = self.deck_command(command)
                self.assertEqual(code, 200, (kind, reply))
                self.assertEqual(reply["result"], {"model": tools.model, "tested": True})
                self.assertEqual(self.deck_command(command)[0], 409)
                self.assertEqual(len(tools.probes), before + 1)
            self.restrict("single", "testSaved")
            item = self.deck_command(dict(action="providers"))[1]["result"]["providers"][0]
            self.assertEqual(item["models"], [tools.model])
            self.assertEqual(item["suffix"], tools.provider[-4:])
            self.assertNotIn(tools.provider, json.dumps(item))
            self.assertEqual(self.deck_command(dict(action="test", **raw))[0], 403)
            self.assertEqual(self.deck_command(dict(action="savedModels", ref=item["ref"]))[0], 403)
            args = dict(action="savedTest", ref=item["ref"], model=tools.model)
            for tools.rejection, reason in (
                (401, "refused"),
                (429, "throttled"),
                (408, "unconfirmed"),
                (503, "unconfirmed"),
            ):
                received = self.deck_command(args)[1]["result"]
                before = len(tools.probes)
                confirm = dict(args, ticket=received["ticket"])
                status, error = self.deck_command(confirm)
                self.assertEqual(status, 502)
                self.assertEqual(error["result"], {"reason": reason})
                self.assertNotIn(tools.private, json.dumps(error))
                self.assertEqual(self.deck_command(confirm)[0], 409)
                self.assertEqual(len(tools.probes), before + 1)
            tools.rejection = None
            self.restrict("single", "models")
            for kind in deck_providers.TYPES:
                code, reply = self.deck_command(dict(action="models", type=kind, key=raw["key"]))
                self.assertEqual(code, 200, (kind, reply))
                self.assertTrue(reply["result"]["models"])
            before = len(tools.probes)
            for key in (tools.client, "sample", "sample with spaces", tools.provider):
                status, result = self.deck_command(dict(action="models", type="gemini", key=key))
                self.assertIn(status, (400, 403))
            tools.before_transfer = lambda: setattr(tools, "generation", tools.generation + 1)
            self.assertEqual(
                self.deck_command(dict(action="models", type="deepseek", key=raw["key"]))[0], 409
            )
            tools.before_transfer = lambda: self.restrict("single")
            self.assertEqual(
                self.deck_command(dict(action="models", type="deepseek", key=raw["key"]))[0], 403
            )
            self.assertEqual(len(tools.probes), before)
            self.restrict("single", "test")
            command = dict(action="test", **raw)
            ticket = self.deck_command(command)[1]["result"]["ticket"]
            with patch.object(deck_upstream, "time") as timer:
                timer.monotonic.return_value = time.monotonic() + 100
                self.assertEqual(self.deck_command(dict(command, ticket=ticket))[0], 409)
            self.assertEqual(len(tools.probes), before)
            self.assertFalse(tools.saved or [row for row in tools.native if row[0] != "GET"])

    def test_same_named_provider_groups_are_distinct_without_exposing_keys(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            groups = tools.groups[tools.family]
            group = groups[0]
            other = deepcopy(group)
            other["keys"] = [{"api-key": "sample-second-credential"}]
            groups.append(other)
            # A legacy name can hold the value of a key in that group.
            groups.append(
                dict(
                    group,
                    name="incorrect-sample-paste",
                    keys=[{"api-key": "sample-paste"}, {"api-key": "another-key"}],
                )
            )
            self.restrict("single", "testSaved")
            result = self.deck_command(dict(action="providers"))[1]["result"]
            self.assertEqual(len(result["providers"]), 2)
            one, two = result["providers"]
            self.assertEqual([one["groupNumber"], two["groupNumber"]], [1, 2])
            self.assertNotEqual(one["ref"], two["ref"])
            self.assertEqual(one["suffix"], tools.provider[-4:])
            self.assertEqual(two["suffix"], other["keys"][0]["api-key"][-4:])
            for key in (tools.provider, other["keys"][0]["api-key"], "sample-paste"):
                self.assertNotIn(key, json.dumps(result))
            preview = dict(action="savedTest", ref=two["ref"], model=tools.model)
            ticket = self.deck_command(preview)[1]["result"]["ticket"]
            wrong = {**preview, "ref": one["ref"], "ticket": ticket}
            self.assertEqual(self.deck_command(wrong)[0], 409)
            self.assertEqual(tools.probes, [])
            self.assertEqual(self.deck_command(dict(preview, ticket=ticket))[0], 200)
            self.assertEqual(len(tools.probes), 1)
            self.restrict("single", "providers")
            provider_view = self.deck_command(dict(action="providers"))[1]["result"]
            self.assertEqual([r["groupNumber"] for r in provider_view["providers"]], [1, 2])
            ref = provider_view["providers"][0]["ref"]
            for name in (group["name"], tools.model):
                for action in ("providerAppend", "providerEdit"):
                    change = dict(action=action, ref=ref, key=name)
                    if action == "providerEdit":
                        change["models"] = None
                    self.assertEqual(self.deck_command(change)[0], 400)
            self.assertFalse(tools.saved)

    def test_shared_provider_model_list_is_sent_once_and_rotation_preserves_it(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            group = tools.groups[tools.family][0]
            group["keys"] = [{"api-key": f"example-credential-{n}"} for n in range(24)]
            group["models"] = [{"name": f"example-model-{n}"} for n in range(300)]
            original = deepcopy(group)
            self.restrict("single", "providers")
            code, reply = self.deck_command(dict(action="providers"))
            self.assertEqual(code, 200)
            data = reply["result"]
            rows = data["providers"]
            self.assertEqual(len(rows), 24)
            self.assertEqual(data["modelGroups"], [[item["name"] for item in group["models"]]])
            self.assertEqual({item["modelGroup"] for item in rows}, {0})
            self.assertEqual(json.dumps(data).count("example-model-299"), 1)
            self.assertNotIn("example-credential", json.dumps(data))
            change = dict(action="providerEdit", ref=rows[1]["ref"], models=None)
            for key in ("", "example-credential-1", "example-model-299"):
                self.assertEqual(self.deck_command(dict(change, key=key))[0], 400)
            self.assertFalse(any(method != "GET" for method, _ in tools.native))
            self.assertEqual(self.deck_command(dict(change, key="example-replaced"))[0], 200)
            original["keys"][1] = {"api-key": "example-replaced"}
            self.assertEqual(tools.groups[tools.family][0], original)
            self.assertEqual([m for m, _ in tools.native if m != "GET"], ["PUT"])
            self.restrict("single", "testSaved")
            limited = self.deck_command(dict(action="providers"))[1]["result"]
            self.assertEqual(limited["modelGroups"], data["modelGroups"])
            self.assertEqual({row["modelGroup"] for row in limited["providers"]}, {0})
            self.assertEqual(json.dumps(limited).count("example-model-299"), 1)
            self.assertNotIn("example-credential", json.dumps(limited))
            item = limited["providers"][1]
            self.assertEqual(item["suffix"], "aced")
            denied = dict(change, ref=item["ref"], key="example-another")
            self.assertEqual(self.deck_command(denied)[0], 403)
            self.assertEqual([m for m, _ in tools.native if m != "GET"], ["PUT"])

    def test_deck_provider_preserves_custom_neighbors_and_rejects_stale_rows(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            self.restrict("single", "providers")
            neighbor = deepcopy(tools.groups[tools.family][1])

            def listing():
                return self.deck_command(dict(action="providers"))[1]["result"]

            initial = listing()
            ref = initial["providers"][0]["ref"]
            reveal = dict(action="providerReveal", ref=ref)
            preview = self.deck_command(reveal)[1]["result"]
            self.assertEqual(set(preview), {"revealTicket"})
            reveal["ticket"] = preview["revealTicket"]
            self.assertEqual(
                self.deck_command(reveal)[1]["result"],
                dict(secret=tools.provider),
            )
            self.assertEqual(self.deck_command(reveal)[0], 409)
            cmd = dict(
                action="providerAdd",
                type="deepseek",
                key="sample-new",
                name="Day",
                models=[tools.model],
                version=initial["version"],
            )
            for changes in (
                {"url": "https://example.com/"},
                {"headers": {}},
                {"name": "Example"},
                {"name": "Day-" + cmd["key"]},
                {"models": [cmd["key"]]},
                {"type": "custom"},
                {"key": tools.client},
                {"key": tools.provider},
            ):
                self.assertIn(self.deck_command({**cmd, **changes})[0], (400, 403, 409))
                self.assertEqual(tools.generation, 0)
            self.assertEqual(self.deck_command(cmd)[0], 200)
            self.assertEqual(self.deck_command(cmd)[0], 409)
            self.assertEqual(self.deck_command(dict(action="providerDelete", ref=ref))[0], 409)
            self.assertEqual(tools.generation, 1)

            def last():
                return listing()["providers"][-1]["ref"]

            updated = dict(
                action="providerEdit", key="sample-edited", ref=last(), models=["example-2"]
            )
            self.assertEqual(self.deck_command(updated)[0], 200)
            self.assertEqual(
                self.deck_command(dict(action="providerAppend", ref=last(), key="sample-extra"))[0],
                200,
            )
            self.assertEqual(
                self.deck_command(dict(updated, key="", ref=last(), models=["example-3"]))[0], 403
            )
            self.assertEqual(self.deck_command(dict(action="providerDelete", ref=last()))[0], 200)
            self.assertEqual(tools.groups[tools.family][-1]["keys"], [{"api-key": "sample-edited"}])
            self.assertEqual(self.deck_command(dict(action="providerDelete", ref=last()))[0], 200)
            self.assertEqual(tools.groups[tools.family][1], neighbor)
            self.assertEqual(tools.generation, 5)
            self.assertFalse(tools.probes)
            self.restrict("single", "models")
            self.assertEqual(self.deck_command(dict(action="savedModels", ref=last()))[0], 200)
            self.assertEqual(len(tools.probes), 1)
            tools.groups[tools.family][0]["proxy-url"] = "https://example.com/"
            self.assertEqual(listing()["providers"], [])

    def test_deck_routing_checks_pool_grants_and_preserves_other_native_fields(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            view = dict(action="routeView")
            self.preset("single", "daily")
            self.assertEqual(self.deck_command(view)[0], 403)
            self.assertFalse(tools.native)
            self.preset("single", "advanced")
            response, body = self.deck_command(view)
            self.assertEqual(response, 200)
            self.assertEqual(len(body["result"]["routes"]), 3)
            change = dict(
                action="routeMode", version=body["result"]["version"], mode="weighted-round-robin"
            )
            old = deepcopy(tools.routing)
            self.assertEqual(self.deck_command(change)[0], 400)
            self.assertEqual(self.deck_command(dict(change, weights=[1, 1, 4]))[0], 409)
            change["weights"] = [1, 1, 1]
            self.assertEqual(self.deck_command(change, slug="ocean")[0], 403)
            self.assertEqual(self.deck_command(change)[0], 409)
            for index in range(2):
                reset = dict(change, action="routeLevel", index=index)
                reset.pop("weights")
                self.assertEqual(self.deck_command(reset, slug="ocean")[0], 403)
                self.assertEqual(self.deck_command(reset, user="owner")[0], 409)
                status, saved = self.deck_command(reset)
                self.assertEqual(status, 200)
                self.assertEqual(tools.files[index]["priority"], 0)
                change["version"] = saved["result"]["version"]
                self.assertEqual(self.deck_command(reset)[0], 409)
            self.assertFalse(tools.generation)
            self.assertEqual(self.deck_command(change)[0], 200)
            old["strategy"] = change["mode"]
            self.assertEqual(tools.routing, old)
            self.assertEqual(self.deck_command(change)[0], 409)
            self.assertEqual(tools.generation, 1)
            current = self.deck_command(view)[1]["result"]
            exclude = dict(
                action="routeWeight",
                ref=current["routes"][0]["ref"],
                version=current["version"],
                weight=0,
            )
            self.assertEqual(self.deck_command(exclude)[0], 403)
            self.assertNotIn("weight", tools.files[0])
            self.preset("single", "lead")
            self.assertEqual(self.deck_command(exclude)[0], 409)
            current = self.deck_command(view)[1]["result"]
            exclude.update(version=current["version"], ref=current["routes"][0]["ref"])
            self.assertEqual(self.deck_command(exclude)[0], 200)
            self.assertEqual(tools.files[0]["weight"], 0)

    def test_deck_route_order_binds_each_step_to_this_pool_actor_and_current_order(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            self.preset("single", "advanced", "routeView", "routePriority")
            tools.routing["strategy"] = "fill-first"
            view = dict(action="routeView")
            old = self.deck_command(view)[1]["result"]
            order = dict(action="routeOrder", version=old["version"], priorities=[1, 2, 3])
            self.assertEqual(self.deck_command(order, slug="ocean")[0], 403)
            self.assertEqual(self.deck_command(order, user="owner")[0], 409)
            tools.files.reverse()
            self.assertEqual(self.deck_command(order)[0], 409)
            self.assertFalse(any(method != "GET" for method, _ in tools.native))
            tools.files.reverse()
            original = deepcopy(tools.groups)
            status, body = self.deck_command(order)
            self.assertEqual(status, 200)
            current = self.deck_command(view)[1]["result"]
            self.assertEqual(body["result"], {"changed": True, "version": current["version"]})
            self.assertEqual([row["priority"] for row in current["routes"]], [1, 2, 0])
            self.assertEqual(tools.groups, original)
            self.assertEqual(self.deck_command(order)[0], 409)
            order["version"] = current["version"]
            status, body = self.deck_command(order)
            self.assertEqual(status, 200)
            current = self.deck_command(view)[1]["result"]
            self.assertEqual(body["result"], {"changed": True, "version": current["version"]})
            self.assertEqual([row["priority"] for row in current["routes"]], [1, 2, 3])
            original[tools.family][0]["priority"] = 3
            self.assertEqual(tools.groups, original)
            self.assertEqual([m for m, _ in tools.native if m != "GET"], ["PATCH", "PUT"])
            self.assertEqual(tools.routing["strategy"], "fill-first")

    def test_deck_weight_preparation_cannot_override_a_pause_or_activate_the_last_exclusion(self):
        from cpa_deck.managed import codex_quota_guard as guard
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            self.preset(
                "single", "advanced", "routeView", "routeWeight", "routeMode", "routeExclude"
            )
            tools.groups.clear()
            tools.files[0]["priority"] = 0
            paused = tools.files[1]
            paused["disabled"] = True
            view = dict(action="routeView")
            before = self.deck_command(view)[1]["result"]
            identity = dict(identity=paused["auth_index"], file_name=paused["name"])
            guard._record(tools.target, identity, [604800], int(time.time()))
            self.addCleanup(guard._forget, tools.target["id"], paused["auth_index"])
            current = self.deck_command(view)[1]["result"]
            self.assertTrue(current["routes"][1]["protected"])
            prepare = dict(action="routePrepare", version=before["version"], weights=[0, 1])
            self.assertEqual(self.deck_command(prepare)[0], 409)
            prepare["version"] = current["version"]
            self.assertEqual(self.deck_command(dict(prepare, weights=[0, 2]))[0], 403)
            self.assertFalse(any(method != "GET" for method, _ in tools.native))
            status, body = self.deck_command(prepare)
            self.assertEqual(status, 200)
            self.assertEqual(tools.files[0]["weight"], 0)
            self.assertNotIn("weight", paused)
            switch = dict(
                action="routeMode",
                mode="weighted-round-robin",
                weights=[0, 1],
                version=body["result"]["version"],
            )
            status, body = self.deck_command(switch)
            self.assertEqual(status, 403)
            self.assertEqual(body["result"], {"reason": "last"})
            self.preset("single", "lead")
            self.assertEqual(self.deck_command(switch)[0], 409)
            switch["version"] = self.deck_command(view)[1]["result"]["version"]
            status, body = self.deck_command(switch)
            self.assertEqual(status, 200)
            self.assertEqual(set(body["result"]), {"lastTicket"})
            self.assertEqual(tools.routing["strategy"], "round-robin")
            switch["ticket"] = body["result"]["lastTicket"]
            self.assertEqual(self.deck_command(dict(switch, weights=[2, 1]))[0], 409)
            self.assertEqual(self.deck_command(switch)[0], 200)
            self.assertEqual(self.deck_command(switch)[0], 409)
            self.assertEqual(tools.routing["strategy"], "weighted-round-robin")
            self.assertEqual([m for m, _ in tools.native if m != "GET"], ["PATCH", "PATCH"])
            self.assertIn(paused["auth_index"], guard.pauses(tools.target))
            self.assertEqual(paused["priority"], 1)

    def test_deck_weight_preparation_never_continues_after_an_unconfirmed_write(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            self.preset("single", "advanced")
            view = self.deck_command(dict(action="routeView"))[1]["result"]
            prepare = dict(action="routePrepare", weights=[4, 3, 2], version=view["version"])
            self.assertEqual(self.deck_command(prepare, slug="ocean")[0], 403)
            self.assertEqual(self.deck_command(prepare, user="owner")[0], 409)
            tools.mismatch = True
            status, body = self.deck_command(prepare)
            self.assertEqual(status, 502)
            self.assertEqual(body["result"], {"reason": "unconfirmed"})
            self.assertEqual([row.get("weight") for row in tools.files], [4, None])
            self.assertFalse(tools.generation)
            self.assertEqual(tools.routing["strategy"], "round-robin")
            self.assertEqual([m for m, _ in tools.native if m != "GET"], ["PATCH"])

    def test_account_test_rejects_plugin_drift_and_ambiguous_routes_before_post(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            self.preset("single", "daily")
            row = self.deck_command({"action": "accounts"})[1]["result"]["accounts"][0]
            command = dict(action="accountTest", ref=row["ref"])
            ticket = self.deck_command(command)[1]["result"]["ticket"]
            tools.plugin["artifact_sha256"] = "f" * 64
            self.assertEqual(self.deck_command(dict(command, ticket=ticket))[0], 409)
            routes = tools.plugin["management_routes"]
            for change in (
                dict(registered=False),
                dict(fused=True),
                dict(runtime_generation=None),
                dict(management_routes=routes[1:]),
                dict(management_routes=routes + routes),
            ):
                with patch.dict(tools.plugin, change):
                    status, result = self.deck_command(command)
                    self.assertEqual(status, 409)
                    self.assertEqual(result["result"], {"reason": "testUnavailable"})
            self.assertFalse(tools.saved)
            self.assertTrue(all(path.startswith("/v8/management/") for _, path in tools.native))

    def test_saved_test_rejects_contradictory_billing_evidence_without_retry(self):
        from tests.pool_tools import PoolTools

        with PoolTools().running(server) as tools:
            self.restrict("single", "testSaved")
            account = self.deck_command({"action": "accounts"})[1]["result"]["accounts"][0]
            args = dict(action="accountTest", ref=account["ref"])
            live = tools.exchange
            model = tools.model
            view = {"model": model, "models": [model, "backup"]}
            result = {"model": model, "latency_ms": 0}

            def exchange(method, path, *a, **kw):
                reply = live(method, path, *a, **kw)
                if "/credentials/test" not in path:
                    return reply
                return 200, {}, json.dumps(view if method == "GET" else result).encode()

            with patch.object(server.native_management, "_exchange", exchange):
                preview = self.deck_command(args)[1]["result"]
                confirmation = dict(args, ticket=preview["ticket"])
                for invalid in (None, False, 0, [], {}):
                    view["model"] = invalid
                    with self.subTest(model=invalid):
                        self.assertEqual(self.deck_command(confirmation)[0], 409)
                        self.assertEqual(tools.saved, [])
                del view["model"]
                self.assertEqual(self.deck_command(args)[1]["result"]["model"], model)
                view["model"] = ""
                self.assertEqual(self.deck_command(confirmation)[0], 200)
                self.assertEqual(len(tools.saved), 1)
                for field, value in (
                    ("status", "failed"),
                    ("success", False),
                    ("ok", 0),
                    ("auth_index", "another"),
                    ("authIndex", "another"),
                    ("latency_ms", False),
                    ("model", "backup"),
                ):
                    with self.subTest(field=field):
                        ticket = self.deck_command(args)[1]["result"]["ticket"]
                        saved = len(tools.saved)
                        with patch.dict(result, {field: value}):
                            command = dict(args, ticket=ticket)
                            status, body = self.deck_command(command)
                            self.assertEqual(status, 502)
                            self.assertEqual(body["result"], {"reason": "unconfirmed"})
                            self.assertEqual(self.deck_command(command)[0], 409)
                        self.assertEqual(len(tools.saved), saved + 1)
                for field, value in (("status", "failed"), ("ok", 0), ("auth_index", "another")):
                    with patch.dict(view, {field: value}):
                        self.assertEqual(self.deck_command(args)[0], 502)

    def test_deck_account_list_and_billable_check_select_one_current_credential(self):
        from tests.pool_tools import PoolTools
        from cpa_deck.managed import codex_quota_guard as guard

        with PoolTools().running(server) as tools:

            def first():
                return self.deck_command(dict(action="accounts"))[1]["result"]["accounts"][0]

            self.restrict("single", "models")
            ref = first()["ref"]
            self.assertEqual(
                self.deck_command(dict(action="accountModels", ref=ref))[1]["result"],
                {"models": [tools.model, "example-2"]},
            )
            self.assertEqual(self.deck_command(dict(action="accountTest", ref=ref))[0], 403)
            self.restrict("single", "testSaved")
            self.assertEqual(self.deck_command(dict(action="accountTest", ref=ref))[0], 409)
            account = first()
            self.assertNotIn("priority", account)
            args = dict(action="accountTest", ref=account["ref"])
            ticket = self.deck_command(args)[1]["result"]["ticket"]
            self.assertEqual(tools.saved, [])
            changed = dict(args, ticket=ticket)
            tools.files[0]["modtime"] = "2025-01-01T10:00:01Z"
            self.assertEqual(self.deck_command(changed)[0], 409)
            args["ref"] = first()["ref"]
            preview = self.deck_command(args)[1]["result"]
            args["ticket"] = preview["ticket"]
            tools.model = "example-changed"
            self.assertEqual(self.deck_command(args)[0], 409)
            tools.model = preview["model"]
            with patch.object(
                guard, "pauses", return_value={"old": {"name_hash": guard._digest(account["name"])}}
            ):
                self.assertEqual(self.deck_command(args)[0], 403)
            self.assertEqual(tools.saved, [])
            status, result = self.deck_command(args)
            self.assertEqual(status, 200)
            self.assertEqual(result["result"], {"tested": True, "model": tools.model})
            self.assertEqual(self.deck_command(args)[0], 409)
            self.assertEqual(tools.saved, [tools.files[0]["auth_index"]])
            self.assertEqual(len([p for m, p in tools.native if m == "POST"]), 1)
            self.assertFalse(tools.probes)

    def test_deck_account_edits_distinguish_manual_and_protected_pauses(self):
        from tests.pool_tools import PoolTools
        from cpa_deck.managed import codex_quota_guard as guard

        with PoolTools().running(server) as tools:
            cfg = tools.target
            first = tools.files[0]
            other = deepcopy(tools.files[1])

            def inventory():
                return self.deck_command(dict(action="accounts"))[1]["result"]

            self.restrict("single", "accounts")
            ref = inventory()["accounts"][0]["ref"]
            edit = dict(action="accountEdit", ref=ref, note="Training")
            self.assertEqual(self.deck_command(dict(edit, headers={}))[0], 400)
            self.assertEqual(self.deck_command(dict(edit, priority=3))[0], 400)
            self.assertEqual(self.deck_command(edit)[0], 200)
            self.assertEqual(self.deck_command(edit)[0], 409)
            self.assertEqual((first["note"], first["priority"]), ("Training", 1))
            ref = inventory()["accounts"][0]["ref"]
            self.assertEqual(self.deck_command(dict(action="accountDelete", ref=ref))[0], 403)
            self.assertEqual(
                self.deck_command(dict(action="accountStatus", ref=ref, disabled=True))[0], 200
            )
            self.assertTrue(first["disabled"])
            identity = dict(
                identity=first["auth_index"], file_name=first["name"], account_id="example"
            )
            first["id_token"] = {"chatgpt_account_id": identity["account_id"]}
            guard._record(cfg, identity, [604800], int(time.time()))
            self.addCleanup(guard._forget, cfg["id"], first["auth_index"])
            self.preset("single", "lead")
            pending = inventory()["accounts"][0]
            self.assertTrue(pending["protected"])
            self.assertNotIn("resume", pending)
            enable = dict(action="accountStatus", ref=pending["ref"], disabled=False)
            self.assertEqual(self.deck_command(enable)[0], 403)
            self.assertEqual(self.deck_command(dict(enable, resume="0" * 64))[0], 409)
            guard._version(cfg, identity, first["modtime"])
            for rights in (
                ["accounts"],
                ["deleteAccounts", "guard"],
                ["accountEnable", "guard"],
                ["accountEnable", "guardDisable"],
            ):
                self.restrict("single", *rights)
                item = inventory()["accounts"][0]
                self.assertTrue(item["protected"])
                self.assertNotIn("resume", item)
                self.assertEqual(
                    self.deck_command(dict(action="accountDelete", ref=item["ref"]))[0], 403
                )
                command = dict(action="accountStatus", ref=item["ref"], disabled=False)
                self.assertEqual(self.deck_command(command)[0], 403)
                self.assertEqual(self.deck_command(dict(command, resume="0" * 64))[0], 403)
                self.assertTrue(first["disabled"])
            self.preset("single", "lead")
            ready = inventory()["accounts"][0]
            command["ref"] = ready["ref"]
            self.assertEqual(self.deck_command(command)[0], 403)
            command["resume"] = ready["resume"]
            first["id_token"]["chatgpt_account_id"] = "replacement"
            self.assertNotIn("resume", inventory()["accounts"][0])
            self.assertEqual(self.deck_command(command)[0], 409)
            first["id_token"]["chatgpt_account_id"] = identity["account_id"]
            guard._version(cfg, identity, "2025-01-01T11:00:00Z")
            self.assertNotIn("resume", inventory()["accounts"][0])
            self.assertEqual(self.deck_command(command)[0], 409)
            self.assertTrue(first["disabled"])
            guard._version(cfg, identity, first["modtime"])
            tools.mismatch = True
            status, result = self.deck_command(command)
            self.assertEqual(status, 502)
            self.assertEqual(result["result"]["reason"], "unconfirmed")
            self.assertIn(first["auth_index"], guard.pauses(cfg["id"]))
            first["disabled"] = True
            tools.mismatch = False
            self.assertEqual(self.deck_command(command)[0], 200)
            self.assertNotIn(first["auth_index"], guard.pauses(cfg["id"]))
            self.restrict("single", "deleteAccounts")
            ref = inventory()["accounts"][0]["ref"]
            tools.files.append(dict(other, id=first["name"], name="competing.json"))
            self.assertGreater(inventory()["skipped"], 0)
            self.assertEqual(self.deck_command(dict(action="accountDelete", ref=ref))[0], 409)
            tools.files.pop()
            self.assertEqual(self.deck_command(dict(action="accountDelete", ref=ref))[0], 200)
            self.assertEqual(tools.files, [other])

    def test_even_explicit_legacy_permissions_do_not_open_any_official_panel(self):
        from cpa_deck import permissions
        from cpa_deck.managed import native_management as native

        h = {**self.headers(), "X-Ops-Pool": "spruce"}
        api = "/pool-native/spruce/v8/management"
        billing = api + native.BILLING_BASE
        keeper = "/ops-pool-api/spruce/keeper-native/api/v1/"
        cases = [
            ("exportAccounts", "GET", api + "/credentials/download?name=example.json", None),
            ("deleteAccounts", "DELETE", api + "/credentials?name=example.json", None),
            ("clearCooldown", "POST", api + "/routing/cooldown/reset", {}),
            ("testSaved", "POST", billing + "/credentials/test", {}),
            ("testSaved", "POST", billing + "/credentials/test-model", {}),
            ("resetLimits", "POST", billing + "/keys/reset", {}),
            ("resetLimits", "POST", billing + "/plans/reset", {}),
            ("limits", "POST", billing + "/keys/concurrency", {}),
            ("members", "POST", billing + "/keys/label", {}),
            ("deleteEvents", "DELETE", billing + "/events", None),
            ("deleteLogs", "DELETE", billing + "/plugin-logs", None),
            ("deleteLogs", "DELETE", api + "/observability/logs", None),
            ("viewLogs", "GET", billing + "/plugin-logs", None),
            ("providers", "POST", billing + "/ai-providers/note", {}),
            ("billing", "PUT", billing + "/prices", {}),
            ("resetStats", "POST", keeper + "usage/identities/7/stats/reset", None),
            ("members", "PATCH", keeper + "usage/identities/7", {"name": "Example"}),
            ("subscriptions", "DELETE", keeper + "usage/identities/7/subscription-billing", None),
            ("autoRefresh", "PUT", keeper + "quota/auto-refresh/settings", {}),
            ("deleteQuotaHistory", "DELETE", keeper + "quota/history/example/cycles/7", None),
            ("ranking", "POST", keeper + "ranking/sync", None),
            ("sessions", "DELETE", keeper + "auth/sessions/" + "a" * 64, None),
            (
                "recalculate",
                "POST",
                keeper + "pricing/recalculations",
                {"start_at": "2025-01-02T00:00:00Z", "config_revision": 1},
            ),
            ("billing", "PUT", keeper + "pricing/models", {}),
            ("reset", "POST", keeper + "quota/reset", {"auth_index": "example"}),
            ("refresh", "POST", keeper + "quota/refresh", {"auth_indexes": ["example"]}),
        ]
        with (
            patch.object(server, "read_env_value", return_value="sample-management"),
            patch.object(server, "load_key_meta", return_value={}),
            patch.object(native, "_exchange", return_value=(200, {}, b"{}")) as send,
            patch.object(
                server.keeper_native, "fetch", return_value=("application/json", b"{}")
            ) as fetch,
        ):
            for action, method, path, body in cases:
                with self.subTest(action=action, path=path):
                    for rights in (
                        [action],
                        list(permissions.MANAGED),
                        list(permissions.LEGACY_DAILY),
                        [],
                    ):
                        self.restrict("single", *rights)
                        result, _ = self.request(path, h, method, body)
                        self.assertEqual(result, 403)
            send.assert_not_called()
            fetch.assert_not_called()
            h = {**self.headers("owner"), "X-Ops-Pool": "spruce"}
            for path in (api + "/config", billing + "/credentials"):
                self.assertEqual(self.request(path, h)[0], 200)
            self.assertEqual(self.request(keeper + "pricing/models", h)[0], 200)
            fetch.assert_called_once()

            def revoke_owner(*args, **kwargs):
                self.accounts["owner@example.com"]["globalAdmin"] = False
                return 200, {}, b'{"private":"withheld"}'

            send.side_effect = revoke_owner
            status, reply = self.request(api + "/credentials/download?name=example.json", h)
            self.assertEqual(status, 403)
            self.assertNotIn("withheld", json.dumps(reply))

    def test_selecting_an_action_never_adds_another_action(self):
        from cpa_deck import permissions

        for options in (permissions.MANAGED, permissions.STANDALONE):
            self.assertEqual(len(options), len(set(options)))
            for option in options:
                grants = permissions.normalize([option], options)
                if options == permissions.MANAGED:
                    grants = permissions.managed_grants({"poolActions": grants})
                peer = {"permissions": grants}
                self.assertEqual(
                    [op for op in permissions.MANAGED if permissions.permits(peer, op)],
                    [option] if option in (*permissions.DELEGATED, "diagnostics") else [],
                )
        # Import can replace an existing credential, but never grants export.
        self.assertFalse(permissions.permits({"permissions": ["importAccounts"]}, "accounts"))
        self.assertFalse(permissions.permits({"permissions": ["issue"]}, "keyView"))
        self.assertTrue(
            set(permissions.ROUTES.values()) <= set(permissions.MANAGED) | set(permissions.ACTIONS)
        )

    def test_preflight_does_not_adopt_another_operators_grants(self):
        from dataclasses import replace
        from cpa_deck.managed import daily, preflight, price_jobs

        config = replace(
            cfg,
            features=replace(cfg.features, scheduled_updates=True),
            site=replace(cfg.site, price_time="02:00:00"),
        )
        owner = self.document["ownerMemberId"]
        old = self.accounts["multi@example.com"]["memberId"]
        enabled = dict(actor=owner)
        rule = dict(backups=enabled, updates=enabled, changedBy=old)
        state = dict(grant=enabled)
        with (
            patch.object(daily, "rules", return_value={"target": rule}),
            patch.object(price_jobs, "read", return_value=state),
        ):
            preflight.validate_task_owners(config, owner)
            for item, key in ((rule, "updates"), (rule, "backups"), (state, "grant")):
                with (
                    patch.dict(item, {key: dict(actor=old)}),
                    self.assertRaisesRegex(settings.ValidationError, "sole owner"),
                ):
                    preflight.validate_task_owners(config, owner)
                with patch.dict(item, {key: None}):
                    preflight.validate_task_owners(config, owner)

    def test_invalid_jwt_host_proof_and_origin(self):
        for changes in (
            dict(aud=["other"]),
            dict(iss="https://other.example.com"),
            dict(exp=int(time.time()) - 30),
            dict(type="service"),
            dict(sub=""),
        ):
            self.assertEqual(self.request("/ops-access", self.headers(**changes))[0], 403)
        h = self.headers()
        for key in [
            *self.proofs,
            "Cf-Access-Jwt-Assertion",
            "X-Ops-Access-Mode",
            "X-Forwarded-Proto",
            "X-Forwarded-Host",
            "Host",
        ]:
            self.assertEqual(self.request("/ops-access", {**h, key: "wrong"})[0], 403, key)
        for origin in ("https://other.example.com", "", "null"):
            self.assertEqual(
                self.request(
                    "/ops-api/members/update",
                    {**self.headers("owner"), "Origin": origin},
                    "POST",
                    {},
                )[0],
                403,
            )

    def test_pool_authorization_filters_replies(self):
        h = self.headers()
        for path in (
            "/ops-api/admins",
            "/ops-api/status",
            "/ops-api/keys?pool=8317",
            "/ops-pool-api/ocean/keys",
            "/ops-pool-api/ocean/operations",
            "/ops-pool-api/spruce/keys?pool=ocean",
            "/ops-pool-api/spruce/keys?pool=spruce&pool=8317",
            "/pool-native/ocean/v8/management/config",
            "/ops-pool-api/ocean/keeper-native/",
        ):
            self.assertIn(self.request(path, h)[0], (403, 404), path)
        for scope, code in [
            ("global", 403),
            ("pool:ocean", 403),
            ("pool:spruce", 403),
            ("any", 204),
        ]:
            self.assertEqual(
                self.request("/portal-authorize", {**h, "X-Ops-Portal-Scope": scope})[0], code
            )
        with patch.object(server, "create_member_api_key") as create:
            self.assertEqual(
                self.request("/ops-pool-api/spruce/keys/create", h, "POST", {"pool": "8402"})[0],
                403,
            )
            create.assert_not_called()

        def revoke(*args, **kw):
            self.accounts["single@example.com"]["enabled"] = False
            return dict(ok=True, secret="hidden", cliproxyStacks=[])

        with patch.object(server, "build_pool_status_payload", side_effect=revoke):
            code, response = self.request("/ops-pool-api/spruce/status?compact=1", h)
            self.assertEqual(code, 403)
            self.assertNotIn("hidden", str(response))

    def test_timing_requires_current_pool_on_both_sides_of_the_query(self):
        cfg = server.stack_by_id("spruce")
        other = server.stack_by_id("ocean")
        base = "/ops-pool-api/spruce/latency?pool="
        path = base + cfg["id"] + "&hours=24"
        single = self.headers()
        report = dict(
            available=True,
            total={"first": {"n": 1}, "duration": {"n": 1}, "scope": "private-data"},
            models=[],
            raw="private-data",
        )
        with patch.object(server.timing, "read", return_value=report) as read:
            for bad, headers in (
                (base + other["id"] + "&hours=24", self.headers("multi")),
                (path, self.headers("viewer")),
                (path + "&hours=72", single),
                (base + cfg["id"] + "&hours=48", single),
                (path.replace("/ops-pool-api/spruce", "/ops-api"), single),
                (path.replace("/ops-pool-api/", "/ops-public-api/"), single),
            ):
                self.assertGreaterEqual(self.request(bad, headers)[0], 400)
            read.assert_not_called()
            code, data = self.request(path, single)
            self.assertEqual(code, 200)
            self.assertEqual(data["latency"]["total"]["first"]["n"], 1)
            self.assertNotIn("private-data", str(data))
            self.assertEqual(read.call_args.args[:2], (cfg["billingDataFile"], 24))
            code, data = self.request(
                "/ops-api/latency?pool=" + other["id"] + "&hours=72", self.headers("owner")
            )
            self.assertEqual(code, 200)
            self.assertEqual(data["pool"], other["id"])

            def revoke(*args):
                self.accounts["single@example.com"]["poolRoles"] = {}
                return report

            read.side_effect = revoke
            code, data = self.request(path, single)
            self.assertEqual(code, 403)
            self.assertNotIn("latency", data)

    def test_directory_is_local_and_member_picker_avoids_the_ledger(self):
        identity = server.member_identity
        first, second, shared = [
            identity.selection({}, mode="new", alias_value=label, fullname_value="Example " + label)
            for label in ("alpha", "other", "both")
        ]
        a, b = secrets.token_hex(22), secrets.token_hex(22)
        meta = {
            "8317": {
                server.key_id(a): identity.key_fields(first),
                server.key_id(b): identity.key_fields(shared),
            },
            "8402": {"other": identity.key_fields(second), "shared": identity.key_fields(shared)},
        }
        for person in (first, second, shared):
            identity.install(meta, person)
        local = {"alpha": True, "both": False}

        def verify(path, actor, view, expected):
            status, reply = self.request(path + "?pool=8317" + view, self.headers(actor))
            self.assertEqual(status, 200)
            self.assertEqual({m["alias"]: m["canEditMember"] for m in reply["members"]}, expected)
            self.assertEqual("keys" in reply, view != "&view=members")
            self.assertNotIn("_members", reply)
            self.assertNotIn(a, str(reply))
            return reply

        owner = "/ops-api/keys"
        delegated = "/ops-pool-api/spruce/keys"
        with (
            patch.object(server, "load_key_meta", return_value=meta),
            patch.object(server, "read_api_keys", return_value=[a, b]) as keys,
            patch.object(
                server.billing_usage, "read_usage", return_value={"available": False}
            ) as ledger,
        ):
            verify(owner, "owner", "&view=members", local)
            verify(delegated, "single", "&view=members", local)
            self.assertEqual(
                self.request(owner + "?pool=8317&view=members", self.headers())[0], 403
            )
            self.assertEqual(keys.call_count, 2)
            ledger.assert_not_called()
            inventory = verify(owner, "owner", "&view=directory", local)
            self.assertEqual(inventory["view"], "directory")
            self.assertEqual(len(inventory["keys"]), 2)
            verify(owner, "owner", "", local)
            verify(delegated, "single", "&view=directory", local)
            self.assertEqual(ledger.call_count, 3)

    def _issuance_site(self):
        from io import BytesIO
        from types import SimpleNamespace
        from tests.support import MockCPA, PLUGINS, KEYS

        mock = MockCPA()

        def call(path, method="GET", data=None, headers=None):
            raw = json.dumps(data).encode()
            req = SimpleNamespace(
                path=path,
                command=method,
                rfile=BytesIO(raw),
                headers={
                    "Content-Length": str(len(raw)),
                    "Authorization": "Bearer " + mock.secret,
                    **(headers or {}),
                },
            )
            status, reply = mock.answer(req)
            if status != 200:
                raise RuntimeError("simulated disruption")
            return deepcopy(reply)

        def cpa(cfg, method="GET", keys=None, *, etag=None):
            tag = '"' + server.key_issuance.version(mock.keys) + '"'
            if method == "GET":
                return {"api-keys": mock.keys[:], "_configEtag": tag}
            self.assertEqual(etag, tag)
            mock.keys = keys[:]
            mock.trace.append((method, KEYS))
            return {}

        def billing(cfg, method, path, body=None, *, api=None):
            if path == PLUGINS:
                return call(path, method, body)
            endpoint, headers = api.request(method, path)
            return call(endpoint, method, body, headers)

        tmp = Path(self.enterContext(TemporaryDirectory()))
        for attr, value in dict(
            KEY_META_PATH=str(tmp / "members.json"),
            cpa_management_request=cpa,
            read_api_keys=lambda path: mock.keys[:],
            billing_request=billing,
            key_authorization_status=lambda cfg, key: 200 if key in mock.keys else 401,
            emit_event=lambda *a, **kw: None,
            directory_usage=lambda *a: (False, {}),
            BILLING_MEMBERSHIP_STATE={},
        ).items():
            self.enterContext(patch.object(server, attr, value))
        self.enterContext(patch.object(server.ops_runtime, "KEYS_CHANGED"))
        return mock

    def _profile(self, name, permissions=None):
        from cpa_deck.permissions import policy, PRESETS

        rights = policy(name, list(PRESETS[name]) if permissions is None else permissions)
        self.accounts["single@example.com"] = server.portal_admin_roster.with_policy(
            self.accounts["single@example.com"], ["spruce"], rights
        )

    def test_recheck_members_only_after_confirmed_inactivity(self):
        mock = self._issuance_site()
        identity = server.member_identity
        mid = "member-" + secrets.token_hex(16)
        member = dict(memberId=mid, fullname="Inactive Example", alias="elm", version=1)
        old = server.key_id(secrets.token_hex(21))
        meta = {"_members": {mid: member}, "8317": {old: dict(member)}, "8402": {old: dict(member)}}
        server.save_key_meta(meta)

        def read():
            return server.load_key_meta(strict=True)

        # A paused second pool keeps its own link. A failed, stale or pending
        # local read must never be sufficient to start or expire the clock.
        pool = server.stack_by_id("8317")
        self.enterContext(patch.object(server, "CLIPROXY_STACKS", [pool]))
        with patch.object(server, "cpa_api_key_snapshot", return_value=([], None)):
            server.reconcile_members()
        self.assertEqual(read(), meta)
        with patch.object(server, "cpa_api_key_snapshot", side_effect=TimeoutError):
            with self.assertRaises(RuntimeError):
                server.reconcile_members()
        self.assertEqual(read(), meta)
        server.reconcile_members()
        saved = read()
        since = saved["_idleMembers"]["8317"][mid]
        self.assertEqual(since, saved["8317"][old]["deletedAt"])
        with patch.object(server, "cpa_api_key_snapshot") as native:
            with patch.object(server.time, "time", return_value=since + identity.RETENTION - 1):
                server.reconcile_members()
            native.assert_not_called()
        deadline = since + identity.RETENTION
        pending = dict(saved, _operations={"one": {"pool": "8317", "status": "running"}})
        with patch.object(server.time, "time", return_value=deadline):
            server.save_key_meta(pending)
            server.reconcile_members()
            self.assertEqual(read(), pending)
            server.save_key_meta(saved)
            with patch.object(server, "read_api_keys", side_effect=[mock.keys[:], []]):
                server.reconcile_members()
            self.assertEqual(saved, read())
            server.reconcile_members()
        final = read()
        self.assertNotIn(mid, identity.idle_ids(final, "8317"))
        self.assertEqual(final["8317"][old]["removedAt"], deadline)
        self.assertEqual(final["8402"], meta["8402"])
        self.assertEqual(final["_members"], meta["_members"])

    def test_retired_member_removal_requires_a_fresh_grant_and_proof(self):
        mock = self._issuance_site()
        admin = self.headers()
        prefix = "/ops-pool-api/spruce/"
        self._profile("lead")
        member = server.member_identity.selection(
            {}, mode="new", alias_value="elm", fullname_value="Example Name"
        )
        mid = member["memberId"]
        key = mock.keys[0]
        kid = server.key_id(key)
        meta = {"_members": {mid: member}, "8317": {kid: dict(member)}}
        server.member_identity.retired(
            meta, "8317", kid, server.billing_usage.history_id(server.billing_scope(key)), 100
        )
        server.save_key_meta(meta)
        cmd = dict(
            pool="8317",
            requestId="retire-member",
            memberId=mid,
            expectedVersion=member["version"],
            inactiveSince=100,
        )

        def remove(**changes):
            return self.request(prefix + "members/delete", admin, "POST", dict(cmd, **changes))

        self.assertEqual(remove()[0], 409)
        mock.keys = [secrets.token_hex(22)]
        self.assertEqual(remove(inactiveSince=101)[0], 409)
        self.assertEqual(remove(pool="8402")[0], 400)
        self._profile("advanced", ["limits", "template"])
        self.assertEqual(remove()[0], 403)
        self._profile("advanced")
        snapshot = server.cpa_api_key_snapshot

        def withdraw(pool):
            data = snapshot(pool)
            self._profile("advanced", ["limits"])
            return data

        with patch.object(server, "cpa_api_key_snapshot", side_effect=withdraw):
            self.assertEqual(remove()[0], 403)
        self.assertEqual(server.load_key_meta(strict=True), meta)
        self._profile("advanced")
        self.assertEqual(remove()[0], 200)
        self.assertEqual(remove()[0], 409)
        final = server.load_key_meta(strict=True)
        self.assertNotIn(mid, final["_members"])
        self.assertIn("removedAt", final["8317"][kid])

    def test_issue_duplicate_profile_is_a_conflict_without_writes(self):
        mock = self._issuance_site()
        self._profile("daily")
        member = server.member_identity.selection(
            {}, mode="new", alias_value="elm", fullname_value="Example Name"
        )
        meta = {
            "_members": {member["memberId"]: member},
            "8317": {server.key_id(mock.keys[0]): server.member_identity.key_fields(member)},
        }
        server.save_key_meta(meta)
        admin = self.headers()
        prefix = "/ops-pool-api/spruce/"
        before = list(mock.keys)
        directory = self.request(prefix + "keys?pool=8317", admin)[1]
        body = dict(
            pool="8317",
            requestId="duplicate-name",
            memberMode="new",
            alias="different",
            fullname="example name",
            **{k: directory[k] for k in ("templateVersion", "configVersion")},
        )
        status, reply = self.request(prefix + "keys/create", admin, "POST", body)
        self.assertEqual((status, reply.get("code")), (409, "alias-in-use"))
        self.assertNotIn(member["memberId"], json.dumps(reply))
        self.assertEqual(before, mock.keys)
        self.assertEqual(server.load_key_meta(strict=True), meta)

    def test_native_link_and_single_key_are_local_and_preserve_billing(self):
        mock = self._issuance_site()
        original = deepcopy(mock.active)
        headers = self.headers()
        base = "/ops-pool-api/spruce/"
        read = base + "keys?pool=8317"
        self._profile("advanced")
        first = self.request(read, headers)[1]
        row = first["keys"][0]
        self.assertTrue(row["unlinked"])
        self.assertNotIn("canLinkMember", row)
        request = dict(
            pool="8317",
            keyId=row["id"],
            configVersion=first["configVersion"],
            memberMode="new",
            alias="birch",
            fullname="Example Birch",
            requestId="link-demo",
        )
        link = base + "members/link"
        self.assertEqual(self.request(link, headers, "POST", request)[0], 403)
        self._profile("lead")
        self.assertTrue(self.request(read, headers)[1]["keys"][0]["canLinkMember"])
        owner = self.request("/ops-api/keys?pool=8317", self.headers("owner"))[1]
        self.assertTrue(owner["keys"][0]["canLinkMember"])
        retired = {"8317": {row["id"]: {"deletedAt": 1}}}
        with patch.object(server, "load_key_meta", return_value=retired):
            held = self.request(read, headers)[1]
            self.assertNotIn("canLinkMember", held["keys"][0])
            attempt = dict(request, configVersion=held["configVersion"])
            self.assertEqual(self.request(link, headers, "POST", attempt)[0], 409)
        self.assertEqual(self.request(link, headers, "POST", dict(request, pool="8402"))[0], 403)
        stale = dict(request, configVersion="a" * 64)
        self.assertEqual(self.request(link, headers, "POST", stale)[0], 409)
        status, linked = self.request(link, headers, "POST", request)
        self.assertEqual(status, 200)
        changed = self.request(read, headers)[1]
        self.assertNotEqual(changed["configVersion"], first["configVersion"])
        self.assertEqual(changed["keys"][0]["memberId"], linked["memberId"])
        self.assertNotIn("canLinkMember", changed["keys"][0])
        self.assertEqual(self.request(link, headers, "POST", request)[0], 409)
        duplicate = dict(
            request,
            configVersion=changed["configVersion"],
            templateVersion=changed["templateVersion"],
            memberMode="existing",
            memberId=linked["memberId"],
            requestId="second-key",
        )
        del duplicate["keyId"]
        for user, prefix in (("owner", "/ops-api/"), ("single", base)):
            code, body = self.request(prefix + "keys/create", self.headers(user), "POST", duplicate)
            self.assertEqual((code, body["code"]), (409, "member-key"))
        self.assertEqual(len(mock.keys), 1)
        self.assertEqual(mock.active, original)
        self.assertFalse(mock.trace)

    def test_linking_an_idle_member_checks_the_old_and_the_new_scope(self):
        mock = self._issuance_site()
        self._profile("lead", ["linkMember", "revoke"])
        headers = self.headers()
        base = "/ops-pool-api/spruce/"
        person = server.member_identity.selection(
            {}, mode="new", alias_value="elm", fullname_value="Example Name"
        )
        mid = person["memberId"]
        past_key = secrets.token_hex(24)
        old_id, old = server.key_id(past_key), server.billing_scope(past_key)
        meta = {"_members": {mid: person}, "8317": {old_id: dict(person)}}
        server.member_identity.retired(
            meta, "8317", old_id, server.billing_usage.history_id(old), int(time.time())
        )
        server.save_key_meta(meta)
        directory = self.request(base + "keys?pool=8317", headers)[1]
        data = dict(
            pool="8317",
            keyId=directory["keys"][0]["id"],
            configVersion=directory["configVersion"],
            memberId=mid,
            memberMode="existing",
            alias=person["alias"],
            fullname=person["fullname"],
            requestId="link-idle",
        )

        def link():
            return self.request(base + "members/link", headers, "POST", data)

        self.assertEqual(link()[0], 403)
        self._profile("lead")
        mock.active[old] = dict(scope=old, in_config=False, concurrency_limit=3)
        self.assertEqual(link()[1]["code"], "continuity")
        mock.active[old]["concurrency_limit"] = 0
        target = mock.active[server.billing_scope(mock.keys[0])]
        target["current_concurrency"] = 1
        self.assertEqual(link()[1]["code"], "continuity")
        target["current_concurrency"] = 0
        self.assertEqual(server.load_key_meta(strict=True), meta)
        observed = deepcopy(meta)
        observed["8317"][old_id].pop("retiredByDeck")
        server.save_key_meta(observed)
        self.assertEqual(link()[1]["code"], "continuity")
        server.save_key_meta(meta)
        self.assertEqual(link()[1]["memberId"], mid)
        self.assertTrue(all(method == "GET" for method, _ in mock.trace))

    def test_key_requests_must_name_the_same_pool_as_the_url(self):
        mock = self._issuance_site()
        self._profile("lead")
        user = self.headers()
        base = "/ops-pool-api/spruce/"
        current = self.request(base + "keys?pool=8317", user)[1]
        version = current["templateVersion"]
        member = dict(
            memberMode="new",
            fullname="User",
            alias="sprout",
            configVersion=current["configVersion"],
            templateVersion=version,
        )
        for target in ("8402", None, "", "unassigned"):
            for action, extra in (
                ("keys/create", member),
                (
                    "keys/template",
                    dict(
                        templateVersion=version,
                        template=dict(amount=None, period=None, concurrency=3),
                    ),
                ),
                (
                    "keys/rotate",
                    dict(
                        keyId="unrelated",
                        templateVersion=version,
                        configVersion=current["configVersion"],
                    ),
                ),
                ("operations", dict(action="create")),
            ):
                command = dict(requestId="bad-scope", pool=target, **extra)
                with self.subTest(action=action, pool=target):
                    self.assertEqual(self.request(base + action, user, "POST", command)[0], 403)
        self.assertFalse(mock.trace)
        self.assertEqual(server.load_key_meta(strict=True), {})

    def test_issue_template_privacy_rotation_and_exact_receipts(self):
        mock = self._issuance_site()
        old = mock.keys[:]
        root, admin = self.headers("owner"), self.headers()
        prefix = "/ops-pool-api/spruce/"
        self._profile("daily")

        def read():
            status, v = self.request(prefix + "keys?pool=8317", admin)
            self.assertEqual(status, 200)
            self.assertNotIn("template", v)
            return {k: v[k] for k in ("templateVersion", "configVersion")}

        initial = read()
        rule = dict(amount="18.00", period="daily", concurrency=7)
        update = dict(
            pool="8317",
            requestId="new-template",
            templateVersion=initial["templateVersion"],
            template=rule,
        )
        self.assertEqual(self.request(prefix + "keys/template?pool=8317", admin)[0], 403)
        self.assertEqual(self.request(prefix + "keys/template", admin, "POST", update)[0], 403)
        self.assertEqual(self.request("/ops-api/keys/template", root, "POST", update)[0], 200)
        self.assertEqual(self.request("/ops-api/keys/template", root, "POST", update)[0], 409)
        create = dict(
            pool="8317",
            requestId="issue-demo",
            memberMode="new",
            fullname="Example Name",
            alias="elm",
        )
        self.assertEqual(
            self.request(prefix + "keys/create", admin, "POST", dict(create, **initial))[0], 409
        )
        create.update(read())
        self.assertEqual(
            self.request(prefix + "keys/create", admin, "POST", dict(create, override=rule))[0], 403
        )
        self.assertEqual(mock.keys, old)
        status, issued = self.request(prefix + "keys/create", admin, "POST", create)
        self.assertEqual(status, 200, issued.get("code"))
        self.assertEqual(mock.keys, old + [issued["apiKey"]])
        self.assertEqual(
            mock.active[server.billing_scope(issued["apiKey"])]["concurrency_limit"], 7
        )
        self.assertNotIn("apiKey", self.request(prefix + "keys/create", admin, "POST", create)[1])
        rotate = dict(pool="8317", requestId="rotate-demo", keyId=issued["keyId"], **read())
        self.assertEqual(self.request(prefix + "keys/rotate", admin, "POST", rotate)[0], 403)
        self._profile("advanced")
        self.assertEqual(
            self.request(prefix + "keys/template?pool=8317", admin)[1]["template"], rule
        )
        status, denied = self.request(prefix + "keys/rotate", admin, "POST", rotate)
        self.assertEqual((status, denied["code"]), (409, "continuity"))
        self.assertEqual(mock.keys, old + [issued["apiKey"]])
        old = mock.keys[:]
        unrestricted = dict(
            create,
            **read(),
            alias="other",
            fullname="Other Name",
            requestId="unlimited-example",
            override=server.issuance.UNLIMITED,
        )
        status, issued = self.request("/ops-api/keys/create", root, "POST", unrestricted)
        self.assertEqual(status, 200)
        rotate = dict(pool="8317", requestId="rotate-next", keyId=issued["keyId"], **read())
        status, new = self.request(prefix + "keys/rotate", admin, "POST", rotate)
        self.assertEqual(status, 200, new.get("code"))
        self.assertEqual(mock.keys, old + [new["apiKey"]])
        self.assertEqual(issued["memberId"], new["memberId"])
        raw = json.dumps(server.load_key_meta(strict=True))
        self.assertNotIn(issued["apiKey"], raw)
        self.assertNotIn(new["apiKey"], raw)
        receipt = dict(action="rotate", pool="8317", requestId="rotate-next")
        for route, user, action, expected in (
            (prefix, admin, "rotate", "succeeded"),
            (prefix, admin, "create", "unknown"),
            ("/ops-api/", root, "rotate", "unknown"),
        ):
            status, result = self.request(
                route + "operations", user, "POST", dict(receipt, action=action)
            )
            self.assertEqual((status, result["operationStatus"]), (200, expected))
            self.assertNotIn("apiKey", result)

    def test_unified_template_rechecks_billing_and_advances_only_the_issued_anchor(self):
        mock = self._issuance_site()
        self._profile("advanced")
        admin = self.headers()
        base = "/ops-pool-api/spruce/keys"
        path = base + "/template"
        read = path + "?pool=8317"
        initial = self.request(read, admin)[1]
        anchor = int(time.time()) + 3600
        rule = dict(amount="18.00", period="daily", concurrency=3, cycleAnchor=anchor)
        update = dict(
            pool="8317",
            requestId="cycle-template",
            templateVersion=initial["templateVersion"],
            template=rule,
        )
        self.assertEqual(self.request(path, admin, "POST", update)[0], 403)
        self.assertEqual(self.request(read, admin)[1], initial)
        self._profile("lead")
        promoted = self.request(read, admin)[1]
        self.assertNotEqual(promoted["accessRevision"], initial["accessRevision"])
        self.assertEqual(promoted, dict(initial, accessRevision=promoted["accessRevision"]))
        mock.billing_version = "1.3.9"
        status, error = self.request(path, admin, "POST", update)
        self.assertEqual(status, 409)
        self.assertEqual(error["code"], "billing-cycle")
        self.assertEqual(self.request(read, admin)[1], promoted)
        ordinary = dict(update, requestId="old-cycle", template=dict(rule))
        del ordinary["template"]["cycleAnchor"]
        self.assertEqual(self.request(path, admin, "POST", ordinary)[0], 409)
        self.assertEqual(self.request(read, admin)[1], promoted)
        mock.billing_version = "v1.4.13"
        status, saved = self.request(path, admin, "POST", dict(update, requestId="new-cycle"))
        self.assertEqual(status, 200)
        self.assertEqual(saved["template"], rule)
        self.assertNotEqual(saved["templateVersion"], initial["templateVersion"])
        self._profile("daily")
        directory = self.request(base + "?pool=8317", admin)[1]
        self.assertNotIn("template", directory)
        create = dict(
            pool="8317",
            requestId="cycle-issue",
            memberMode="new",
            fullname="Example Name",
            alias="elm",
            configVersion=directory["configVersion"],
            templateVersion=directory["templateVersion"],
        )
        issue = base + "/create"
        override = dict(create, override=dict(rule, cycleAnchor=anchor + 1))
        self.assertEqual(self.request(issue, admin, "POST", override)[0], 403)
        mock.billing_version = None
        self.assertEqual(self.request(issue, admin, "POST", create)[0], 409)
        self.assertFalse(any(method != "GET" for method, _ in mock.trace))
        mock.billing_version = "1.5.6"
        with patch.object(server.budget_cycle, "time") as clock:
            clock.time.return_value = anchor + 2 * 86400
            status, issued = self.request(issue, admin, "POST", dict(create, requestId="issue-now"))
        self.assertEqual(status, 200)
        record = mock.active[server.billing_scope(issued["apiKey"])]
        window = mock.plans[record["plan_id"]]["windows"][0]
        expected = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(anchor + 3 * 86400))
        self.assertEqual(window["cycle_anchor_at"], expected)
        self.assertEqual((window["period_seconds"], record["concurrency_limit"]), (86400, 3))
        self._profile("advanced")
        self.assertEqual(self.request(read, admin)[1]["template"], rule)

    def test_rotation_can_read_the_version_without_learning_or_overriding_limits(self):
        mock = self._issuance_site()
        self._profile("daily", ["issue", "revoke"])
        root, admin = self.headers("owner"), self.headers()
        prefix = "/ops-pool-api/spruce/"
        path = prefix + "keys?pool=8317&view=members"

        def read():
            status, data = self.request(path, admin)
            self.assertEqual(status, 200)
            self.assertEqual(data["pool"], "8317")
            self.assertNotIn("keys", data)
            self.assertNotIn("template", data)
            return {k: data[k] for k in ("templateVersion", "configVersion")}

        create = dict(
            pool="8317",
            requestId="issue-custom",
            memberMode="new",
            fullname="Example Name",
            alias="elm",
            **read(),
        )
        self.assertEqual(self.request(prefix + "keys/create", admin, "POST", create)[0], 403)
        status, issued = self.request("/ops-api/keys/create", root, "POST", create)
        self.assertEqual(status, 200)
        original = mock.keys[:]
        old = read()
        update = dict(
            pool="8317",
            requestId="update-template",
            templateVersion=old["templateVersion"],
            template=dict(amount="18.00", period="daily", concurrency=7),
        )
        self.assertEqual(self.request("/ops-api/keys/template", root, "POST", update)[0], 200)
        self.assertEqual(self.request(prefix + "keys/template?pool=8317", admin)[0], 403)
        current = read()
        self.assertNotEqual(old["templateVersion"], current["templateVersion"])
        self.assertEqual(old["configVersion"], current["configVersion"])
        url = prefix + "keys/rotate"
        cmd = dict(pool="8317", requestId="old-policy", keyId=issued["keyId"], **old)
        self.assertEqual(self.request(url, admin, "POST", cmd)[0], 409)
        cmd.update(current, requestId="new-policy")
        denied = dict(cmd, requestId="try-override", override=update["template"])
        self.assertEqual(self.request(url, admin, "POST", denied)[0], 409)
        self.assertEqual(mock.keys, original)
        status, result = self.request(url, admin, "POST", cmd)
        self.assertEqual(status, 200)
        self.assertNotIn("template", result)
        self.assertEqual(mock.keys, original[:-1] + [result["apiKey"]])
        self.assertEqual(
            mock.active[server.billing_scope(result["apiKey"])]["concurrency_limit"], 0
        )

    def test_departed_scope_is_not_active_and_bad_membership_never_triggers_sync(self):
        mock = self._issuance_site()
        cfg = server.stack_by_id("8317")
        sync = server.sync_pool_billing_membership
        active = server.billing_scope(mock.keys[0])
        past = server.billing_scope("unused")
        mock.active[past] = dict(scope=past, in_config=False)
        self.assertFalse(sync(cfg))
        for invalid in (0, None, "true"):
            mock.active[active]["in_config"] = invalid
            with self.assertRaises(ValueError):
                sync(cfg)
        self.assertFalse(any(m == "POST" for m, _ in mock.trace))
        mock.active[active]["in_config"] = False
        with self.assertRaises(RuntimeError):
            sync(cfg)
        self.assertEqual(sum(m == "POST" for m, _ in mock.trace), 1)
        mock.active[active]["in_config"] = True
        self.assertFalse(sync(cfg))

    def test_rotation_rechecks_live_limits_before_removing_the_old_key(self):
        mock = self._issuance_site()
        h = self.headers("owner")

        def version():
            row = self.request("/ops-api/keys?pool=8317", h)[1]
            return {k: row[k] for k in ("templateVersion", "configVersion")}

        create = dict(
            pool="8317",
            requestId="test-issue",
            memberMode="new",
            fullname="Example",
            alias="elm",
            **version(),
        )
        issued = self.request("/ops-api/keys/create", h, "POST", create)[1]
        rotate = dict(pool="8317", requestId="test-rotate", keyId=issued["keyId"], **version())
        before_replace = server.issuance.Provision.before_replace

        def change(provision):
            mock.active[server.billing_scope(issued["apiKey"])]["concurrency_limit"] = 8
            before_replace(provision)

        with patch.object(server.issuance.Provision, "before_replace", change):
            code, reply = self.request("/ops-api/keys/rotate", h, "POST", rotate)
        self.assertEqual((code, reply["code"]), (409, "continuity"))
        self.assertNotIn("apiKey", reply)
        self.assertIn(issued["apiKey"], mock.keys)
        self.assertEqual(len(mock.keys), 2)

    def test_managed_partial_issue_has_no_delivery_or_repeated_sync(self):
        mock = self._issuance_site()
        mock.reject_sync = True
        h = self.headers("owner")
        config = self.request("/ops-api/keys?pool=8317", h)[1]
        cmd = dict(
            pool="8317",
            requestId="issue-pending",
            memberMode="new",
            fullname="Example Name",
            templateVersion=config["templateVersion"],
            alias="elm",
        )
        self.assertEqual(self.request("/ops-api/keys/create", h, "POST", cmd)[0], 400)
        self.assertEqual(len(mock.keys), 1)
        cmd["configVersion"] = config["configVersion"]
        for _ in range(2):
            status, value = self.request("/ops-api/keys/create", h, "POST", cmd)
            self.assertIn(status, (409, 500))
            self.assertEqual(value["operationStatus"], "reconcile_required")
            self.assertNotIn("apiKey", value)
        self.assertEqual(len(mock.keys), 2)
        self.assertEqual(sum(m == "POST" for m, p in mock.trace), 1)
        self.assertTrue(server.pending_key_write(server.load_key_meta(strict=True), "8317"))

    def test_stale_member_cannot_be_selected_for_issue_or_edit_after_directory_read(self):
        member = server.member_identity.selection(
            {}, mode="new", alias_value="oak", fullname_value="Example Person"
        )
        mid = member["memberId"]
        key = secrets.token_hex(22)
        meta = {
            "_members": {mid: member},
            "8317": {server.key_id(key): server.member_identity.key_fields(member)},
        }
        self.restrict("single", "issue", "members")
        with (
            patch.object(server, "load_key_meta", side_effect=lambda **kw: deepcopy(meta)),
            patch.object(server, "read_api_keys", return_value=[key]),
            patch.object(server.billing_usage, "read_usage", return_value={"available": False}),
            patch.object(server, "save_key_meta") as save,
            patch.object(server, "cpa_api_key_snapshot") as native,
            patch.object(server, "cpa_management_request") as send,
        ):
            prefix = "/ops-pool-api/spruce/"
            status, reply = self.request(prefix + "keys", self.headers())
            self.assertEqual(status, 200)
            self.assertEqual(reply["keys"][0]["memberId"], mid)
            member["deletedAt"] = 123
            for base, user in ((prefix, "single"), ("/ops-api/", "owner")):
                headers = self.headers(user)
                status, fresh = self.request(base + "keys?pool=8317", headers)
                self.assertEqual(status, 200)
                self.assertIsNone(fresh["keys"][0]["memberId"])
                self.assertEqual(fresh["members"], [])
                for route, change in (
                    ("members/update", dict(expectedVersion=1, alias="new")),
                    ("keys/create", dict(memberMode="existing", alias="oak")),
                ):
                    data = dict(
                        requestId=secrets.token_hex(12),
                        pool="8317",
                        memberId=mid,
                        fullname="Example Person",
                        **change,
                    )
                    code, result = self.request(base + route, headers, "POST", data)
                    self.assertEqual(code, 400, (base, route, result))
                    self.assertNotIn(key, str(result))
            save.assert_not_called()
            native.assert_not_called()
            send.assert_not_called()

    def test_key_and_member_lists_share_one_snapshot_without_sharing_other_pools(self):
        identity = server.member_identity
        member = identity.selection({}, mode="new", alias_value="alpha", fullname_value="Example")
        other = identity.selection({}, mode="new", alias_value="ocean", fullname_value="Hidden")
        key = secrets.token_hex(22)
        kid = server.key_id(key)
        meta = {
            "8317": {kid: identity.key_fields(member)},
            "8402": {kid: identity.key_fields(other)},
        }
        identity.install(meta, member)
        identity.install(meta, other)

        def edit(*args, **kw):
            meta["_members"][member["memberId"]].update(alias="beta", version=2)
            return {}

        for path, actor in (
            ("/ops-api/keys?pool=8317", "owner"),
            ("/ops-pool-api/spruce/keys?pool=8317", "single"),
        ):
            meta["_members"][member["memberId"]] = dict(member)
            with (
                self.subTest(actor=actor),
                patch.object(server, "read_api_keys", return_value=[key]),
                patch.object(
                    server, "load_key_meta", side_effect=lambda **kw: deepcopy(meta)
                ) as read,
                patch.object(server.billing_usage, "read_usage", side_effect=edit),
            ):
                for name, revision in (("alpha", 1), ("beta", 2)):
                    meta["_operations"] = {
                        "private-operation": dict(
                            pool="8317" if revision == 2 else "8402", status="running"
                        )
                    }
                    read.reset_mock()
                    code, reply = self.request(path, self.headers(actor))
                    self.assertEqual(code, 200)
                    self.assertIs(reply["writePending"], revision == 2)
                    self.assertNotIn("private-operation", str(reply))
                    read.assert_called_once_with(strict=True)
                    item = reply["keys"][0]
                    members = {m["memberId"]: m for m in reply["members"]}
                    self.assertEqual((item["alias"], item["memberVersion"]), (name, revision))
                    person = members[item["memberId"]]
                    self.assertEqual((person["alias"], person["version"]), (name, revision))
                    self.assertNotIn(other["memberId"], members)
                    self.assertNotIn(key, str(reply))
                    self.assertNotIn("_members", reply)
                    self.assertEqual(
                        reply["accessRevision"],
                        self.request("/ops-access", self.headers(actor))[1]["accessRevision"],
                    )

    def test_banked_status_is_personal_without_adding_reads_for_viewers(self):
        from dataclasses import replace

        cfg = server.stack_by_id("spruce")
        ref = "a" * 64
        path = "/ops-pool-api/spruce/status"
        account = dict(label="cached", autoPaused=True, resetCredits=4, resetRef=ref)
        stack = dict(id=cfg["id"], quotaSummary=dict(accounts=[account]))
        shared = dict(
            ok=True, cached=True, snapshotId="unique", operations={}, cliproxyStacks=[stack]
        )
        with (
            patch.object(server, "F", replace(server.F, banked_reset=True)),
            patch.object(server, "build_pool_status_payload", return_value=shared),
            patch.object(server, "reset_client") as client,
        ):
            client.return_value.rows.side_effect = lambda: {
                ref: dict(autoPaused=True),
                "b" * 64: dict(file_name="directory-only", plan="pro"),
            }
            self.restrict("single", "reset")
            full = self.request(path + "?compact=2", self.headers())[1]
            self.assertIn("directory-only", str(full))
            self.assertIn(ref, str(full))
            poll = path + "?compact=2&since="
            self.assertTrue(self.request(poll + full["snapshotId"], self.headers())[1]["unchanged"])
            self.restrict("single", "guard")
            for uri in [path, path + "?compact=1", poll + full["snapshotId"]]:
                code, limited = self.request(uri, self.headers())
                self.assertEqual(code, 200)
                (row,) = limited["cliproxyStacks"][0]["quotaSummary"]["accounts"]
                self.assertEqual((row["label"], row["autoPaused"]), ("cached", True))
                for key in ("resetRef", "resetCredits", "nativeOnly", "resetUnavailable"):
                    self.assertNotIn(key, str(limited))
            self.assertTrue(
                self.request(poll + limited["snapshotId"], self.headers())[1]["unchanged"]
            )
            client.assert_called_once()
            self.restrict("single", "reset")
            self.assertIn(
                "directory-only", str(self.request(poll + limited["snapshotId"], self.headers())[1])
            )
            self.assertEqual(client.call_count, 2)
            self.assertEqual((account["resetRef"], account["resetCredits"]), (ref, 4))
            self.assertEqual(shared["snapshotId"], "unique")
            client.return_value.rows.side_effect = lambda: self.restrict("single") or {}
            code, late = self.request(path, self.headers())
            self.assertEqual(code, 403)
            self.assertNotIn("cached", str(late))

    def test_disabled_resets_never_expose_cached_or_native_reset_details(self):
        from dataclasses import replace

        account = dict(label="cached", autoPaused=True, resetCredits=4, resetRef="a" * 64)
        quota = dict(accounts=[account, dict(label="directory-only", nativeOnly=True)])
        stack = dict(id=server.stack_by_id("spruce")["id"], quotaSummary=quota)
        data = dict(ok=True, cached=True, operations={}, cliproxyStacks=[stack])
        with (
            patch.object(server, "F", replace(server.F, banked_reset=False)),
            patch.object(server, "build_pool_status_payload", return_value=data),
            patch.object(server, "reset_client") as client,
        ):
            for grants in ((), ("guard",), ("reset",)):
                self.restrict("single", *grants)
                for query in ("", "?compact=1", "?compact=2", "?compact=2&modelRows=summary"):
                    status, value = self.request(
                        "/ops-pool-api/spruce/status" + query, self.headers()
                    )
                    self.assertEqual(status, 200)
                    (row,) = value["cliproxyStacks"][0]["quotaSummary"]["accounts"]
                    self.assertTrue(row["autoPaused"])
                    self.assertNotIn("resetCredits", row)
                    self.assertNotIn("resetRef", row)
            client.assert_not_called()
            self.assertEqual(account["resetCredits"], 4)
            self.assertEqual(len(quota["accounts"]), 2)

    def test_pool_history_omits_owner_diagnostics_on_every_read(self):
        from dataclasses import replace
        from cpa_deck.permissions import DELEGATED

        base = "/ops-pool-api/spruce/"
        job = dict(pool="8317", id="owner-probe", kind="diagnostic", status="succeeded")
        notice = dict(pool="8317", id="quota", kind="quota_refresh", status="succeeded")
        timeline = dict(ok=True, jobs=[job], events=[job, notice], updatedAt=100)
        status = dict(
            ok=True, cached=True, operations=timeline, snapshotId="spruce", generatedAt=100
        )
        with (
            patch.object(server, "F", replace(server.F, diagnostics=True)),
            patch.object(server, "operations_snapshot", return_value=timeline),
            patch.object(server, "build_pool_status_payload", return_value=status),
        ):
            for owner in (False, True):
                headers = self.headers("owner" if owner else "single")
                if not owner:
                    self.restrict("single", *DELEGATED)
                for route in (
                    "operations",
                    "status",
                    "status?compact=1",
                    "status?compact=2",
                    "status?compact=2&since=spruce",
                ):
                    with self.subTest(owner=owner, route=route):
                        code, payload = self.request(base + route, headers)
                        self.assertEqual(code, 200)
                        history = payload if route == "operations" else payload["operations"]
                        self.assertEqual(
                            [j["id"] for j in history["jobs"]], ["owner-probe"] if owner else []
                        )
                        self.assertEqual(
                            [e["id"] for e in history["events"]],
                            ["owner-probe", "quota"] if owner else ["quota"],
                        )
            self.assertEqual(timeline["jobs"], [job])
            self.assertEqual(timeline["events"], [job, notice])

    def test_diagnostic_history_and_billable_runs_require_current_pool_grants(self):
        from dataclasses import replace
        from cpa_deck import permissions
        from cpa_deck.managed.portal_admin_roster import with_policies

        key = "multi@example.com"
        actor = self.headers("multi")
        features = replace(server.F, diagnostics=True)
        job = dict(
            id="sample-probe",
            pool="8317",
            kind="diagnostic",
            status="queued",
            summary="private",
            steps=[dict(label="private", detail="private", status="running")],
        )
        timeline = dict(ok=True, jobs=[job], events=[job])
        data = dict(pool="8317", requestId="example-probe")
        root = "/ops-pool-api/spruce/"

        def assignments(profile, **selection):
            self.accounts[key] = with_policies(
                self.accounts[key],
                dict(
                    spruce=permissions.edit_policy(dict(profile=profile, **selection)),
                    ocean=permissions.edit_policy(dict(profile="daily")),
                ),
            )

        with (
            patch.object(server, "F", features),
            patch.object(settings, "_active", replace(cfg, features=features)),
            patch.object(server, "operations_snapshot", return_value=timeline),
            patch.object(server.ops_runtime, "submit_diagnostic", return_value=job) as run,
        ):
            for profile, options, visible in (
                ("daily", {}, False),
                ("advanced", {}, True),
                ("lead", {"permissions": ["diagnosticRun"]}, False),
            ):
                assignments(profile, **options)
                code, result = self.request(root + "operations", actor)
                self.assertEqual(code, 200)
                self.assertEqual(bool(result["jobs"]), visible)
                self.assertEqual(bool(result["events"]), visible)
                self.assertNotIn("private", json.dumps(result))
                self.assertEqual(self.request(root + "diagnostics", actor, "POST", data)[0], 403)
            assignments("lead")
            other = "/ops-pool-api/ocean/diagnostics"
            self.assertEqual(self.request(other, actor, "POST", dict(data, pool="8402"))[0], 403)
            run.assert_not_called()
            code, result = self.request(root + "diagnostics", actor, "POST", data)
            self.assertEqual(code, 202)
            self.assertEqual(result["job"]["id"], job["id"])
            self.assertNotIn("private", json.dumps(result))
            run.assert_called_once_with(
                server.stack_by_id("spruce"), data["requestId"], server.read_api_keys
            )
            self.assertEqual(job["summary"], "private")

    def test_reset_notices_follow_authorized_status_only_without_changing_cached_data(self):
        data = dict(ok=True, cached=True, snapshotId="spruce", operations={}, generatedAt=20)
        url = "/ops-pool-api/spruce/status?compact=2&noticePool=8317"
        public = "/ops-public-api/spruce/status?compact=1"
        h, visitor = self.headers(), self._public_headers()
        feed = server.ResetNotices(server.ops_runtime.db)
        self.assertIsNone(server.RESET_NOTICES)
        by = int(time.time()) + 3600
        with (
            patch.object(server, "RESET_NOTICES", feed),
            patch.object(server.updates, "display_zone", return_value="Europe/Paris") as zone,
            patch.object(server, "build_status_payload", return_value=data),
            patch.object(server, "build_pool_status_payload", return_value=data),
            patch.object(server, "get_pool_usage", return_value={}),
            patch.object(feed, "refresh_if_due", wraps=feed.refresh_if_due) as refresh,
            patch("cpa_deck.reset_notice.HTTPSConnection") as transport,
        ):
            feed._finish(by)
            self.assertEqual(self.request(url, self.headers("viewer"))[0], 403)
            self.assertEqual(self.request("/ops-public-api/ocean/status", visitor)[0], 404)
            for path, headers in (("/ops-access", h), ("/ops-public-api/pools", visitor)):
                self.assertNotIn("codexReset", self.request(path, headers)[1])
            refresh.assert_not_called()
            for path, headers in (
                ("/ops-api/status?compact=2&noticePool=8317", self.headers("owner")),
                (url, h),
                (url + "&since=spruce", h),
                (public, visitor),
            ):
                code, result = self.request(path, headers)
                self.assertEqual(code, 200)
                self.assertEqual(result["displayTimeZone"], "Europe/Paris")
                self.assertEqual(set(result["codexReset"]), {"by", "validFor"})
                self.assertEqual(result["codexReset"]["by"], by)
                self.assertEqual("tibosay" in result, path != public)
            self.assertNotIn("codexReset", data)
            self.assertNotIn("tibosay", data)
            self.assertNotIn("displayTimeZone", data)
            zone.return_value = "America/New_York"
            feed._finish(None)
            poll = self.request(url + "&since=spruce", h)[1]
            self.assertTrue(poll["unchanged"])
            self.assertEqual(poll["displayTimeZone"], "America/New_York")
            self.assertNotIn("codexReset", poll)
            self.assertNotIn("codexReset", self.request(public, visitor)[1])
            transport.assert_not_called()

    def _cycle_limits(self, *, wrong_anchor=False):
        from tests.support import BILLING

        mock = self._issuance_site()
        self._profile("lead")
        headers = self.headers()
        path = "/ops-pool-api/spruce/keys/limits"
        record = mock.active[server.billing_scope(mock.keys[0])]
        record["concurrency_limit"] = 3
        anchor = int(time.time()) + 3600
        original = mock.answer

        def stamp(seconds):
            return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))

        def answer(req):
            result = original(req)
            if req.path == BILLING + "/plans" and req.command in ("POST", "PATCH"):
                window = mock.plans[record["plan_id"]]["windows"][0]
                if wrong_anchor:
                    window["cycle_anchor_at"] = stamp(anchor + 1)
                # Managed reads require Billing's balance and a live usage window.
                view = record["windows"][0]
                view.update(start_at=stamp(anchor - 86400), end_at=stamp(anchor))
                amount = view["dimensions"][0]
                amount["remaining"] = amount["limit"] - amount["used"]
            return result

        mock.answer = answer

        def read():
            status, data = self.request(path + "?pool=8317", headers)
            self.assertEqual(status, 200)
            return data

        def save(row, policy, request):
            cmd = dict(
                pool="8317",
                requestId=request,
                keyId=row["keyId"],
                expectedVersion=row["version"],
                policy=policy,
            )
            return self.request(path, headers, "POST", cmd)

        return mock, anchor, read, save

    def test_unified_limits_check_permissions_version_and_preserve_same_phase(self):
        mock, anchor, read, save = self._cycle_limits()
        policy = dict(enabled=True, amount="12.00", period="daily", cycleAnchor=anchor)
        initial = read()
        self.assertEqual(initial["pluginHealth"], dict(available=True, usdBudgets=True))
        row = initial["keys"][0]
        self._profile("daily")
        self.assertEqual(save(row, policy, "no-limits")[0], 403)
        self._profile("advanced")
        self.assertEqual(save(row, policy, "no-cycle")[0], 403)
        self._profile("lead")
        mock.billing_version = "1.3.9"
        self.assertEqual(read()["pluginHealth"], dict(available=True, usdBudgets=False))
        self.assertEqual(save(row, policy, "old-plugin")[0], 409)
        mock.billing_version = "1.5.6"
        for invalid, expected in ((True, 400), (anchor - 86400, 409), (anchor + 86400, 409)):
            with self.subTest(invalid=invalid):
                bad = dict(policy, cycleAnchor=invalid)
                self.assertEqual(save(row, bad, secrets.token_hex(16))[0], expected)
        self.assertFalse(any(method != "GET" for method, _ in mock.trace))
        status, saved = save(row, policy, "new-cycle")
        self.assertEqual(status, 200)
        first = saved["keys"][0]
        self.assertEqual(first["policy"], policy)
        self.assertEqual(first["usage"]["used"], "2")
        window = next(iter(mock.plans.values()))["windows"][0]
        # Billing can retain an earlier origin with the same reset phase.
        prior = time.strftime("%Y-%m-%dT%H:%M:%S.000+00:00", time.gmtime(anchor - 86400))
        window["cycle_anchor_at"] = prior
        current = read()["keys"][0]
        self.assertNotEqual(current["version"], first["version"])
        self.assertEqual(current["policy"]["cycleAnchor"], anchor - 86400)
        self.assertEqual(save(first, policy, "stale-phase")[0], 409)
        self.assertEqual(sum(method != "GET" for method, _ in mock.trace), 1)
        rolling = dict(enabled=True, amount="20.00", period="daily")
        for change in (dict(policy, amount="15.00"), rolling):
            status, saved = save(current, change, secrets.token_hex(16))
            self.assertEqual(status, 200)
            self.assertEqual(mock.submitted_window["cycle_anchor_at"], prior)
            self.assertEqual(mock.submitted_window["id"], window["id"])
            current = saved["keys"][0]
            self.assertEqual(current["policy"]["cycleAnchor"], anchor - 86400)
            for field in ("used", "periodStart", "periodEnd"):
                self.assertEqual(current["usage"][field], first["usage"][field])
        status, saved = save(current, dict(rolling, cycleAnchor=None), "independent")
        self.assertEqual(status, 200)
        self.assertNotIn("cycle_anchor_at", mock.submitted_window)
        self.assertEqual(saved["keys"][0]["policy"], rolling)
        self.assertEqual(saved["keys"][0]["concurrencyLimit"], 3)

    def test_unified_limit_wrong_anchor_stays_unconfirmed_without_repeating_write(self):
        mock, anchor, read, save = self._cycle_limits(wrong_anchor=True)
        row = read()["keys"][0]
        policy = dict(enabled=True, amount="12.00", period="daily", cycleAnchor=anchor)
        for _ in range(2):
            status, result = save(row, policy, "wrong-anchor")
            self.assertEqual(status, 409)
            self.assertEqual(result["operationStatus"], "reconcile_required")
            self.assertEqual(result["requestId"], "wrong-anchor")
        self.assertEqual(sum(method != "GET" for method, _ in mock.trace), 1)
        latest = read()
        self.assertTrue(latest["writePending"])
        self.assertEqual(latest["keys"][0]["policy"], dict(policy, cycleAnchor=anchor + 1))

    def test_batch_limits_require_the_same_live_grant_and_verify_each_result(self):
        path = "/ops-pool-api/spruce/keys/limits"
        owner = "/ops-api/keys/limits"
        self._profile("advanced", ["concurrency", "batchLimits"])
        h = self.headers()
        key = secrets.token_hex(24)
        sid = server.billing_scope(key)
        record = dict(scope=sid, in_config=True, concurrency_limit=2)
        member = server.member_identity.selection(
            {}, mode="new", alias_value="birch", fullname_value="Sample Member"
        )
        meta = {
            "_members": {member["memberId"]: member},
            "8317": {server.key_id(key): server.member_identity.key_fields(member)},
        }

        def snapshot(_):
            return dict(records={sid: dict(record)}, plans={})

        def apply(_, method, url, body):
            self.assertEqual((method, url), ("POST", "/keys/concurrency"))
            self.assertEqual(body["scope"], sid)
            record["concurrency_limit"] = body["concurrency_limit"]

        with (
            patch.object(server, "load_key_meta", return_value=meta),
            patch.object(server, "save_key_meta"),
            patch.object(server, "emit_event"),
            patch.object(server, "billing_snapshot", side_effect=snapshot),
            patch.object(server, "read_api_keys", return_value=[key]),
            patch.object(server, "cpa_api_keys", return_value=[key]),
            patch.object(server, "billing_request", side_effect=apply) as send,
        ):
            self.assertTrue(self.request("/ops-access", h)[1]["capabilities"]["batchLimits"])
            read = path + "?pool=8317"
            status, preview = self.request(read, h)
            self.assertEqual(status, 200)
            row = preview["keys"][0]
            cmd = dict(
                requestId=secrets.token_hex(16),
                pool="8317",
                policy=dict(concurrency=3),
                keyId=row["keyId"],
                batchVersion=preview["batchVersion"],
                expectedVersion=row["version"],
            )
            blank = dict(cmd, requestId="")
            self.assertEqual(self.request(path, h, "POST", blank)[0], 400)
            self.assertEqual(self.request(owner, self.headers("owner"), "POST", blank)[0], 400)
            self.assertEqual(self.request(owner, self.headers("owner"), "POST", cmd)[0], 409)
            self.assertEqual(self.request(path, h, "POST", dict(cmd, pool="8402"))[0], 403)
            self.restrict("single")
            self.assertEqual(self.request(path, h, "POST", cmd)[0], 403)
            self._profile("advanced", ["concurrency"])
            self.assertEqual(self.request(path, h, "POST", cmd)[0], 403)
            self._profile("advanced", ["concurrency", "batchLimits"])
            Path(cfg.paths.roster).write_bytes(json.dumps(self.document).encode() + b" ")
            code, stale = self.request(path, h, "POST", cmd)
            self.assertEqual(code, 409)
            self.assertEqual(stale["operationStatus"], "conflict")
            for field in ("requestId", "keyId", "pool"):
                self.assertEqual(stale[field], cmd[field])
            send.assert_not_called()
            cmd["batchVersion"] = self.request(read, h)[1]["batchVersion"]
            status, done = self.request(path, h, "POST", cmd)
            self.assertEqual(status, 200)
            self.assertEqual(done["requestId"], cmd["requestId"])
            self.assertFalse(done["replayed"])
            self.assertNotIn("keys", done)
            latest = self.request(read, h)[1]
            self.assertEqual(latest["keys"][0]["version"], done["nextVersion"])
            self.assertEqual(latest["keys"][0]["concurrencyLimit"], 3)
            replay = self.request(path, h, "POST", cmd)[1]
            self.assertTrue(replay["replayed"])
            self.assertNotIn("nextVersion", replay)
            self.assertNotIn("keys", replay)
            send.assert_called_once()

    def test_public_weekly_card_is_controlled_by_the_current_pool_without_notices(self):
        from dataclasses import replace

        route = "/ops-pool-api/spruce/quota/weekly"
        status = "/ops-pool-api/spruce/status?compact=2&noticePool=8317"
        global_status = "/ops-api/status?compact=2&noticePool="
        public = "/ops-public-api/spruce/status"
        admin, owner, visitor = self.headers(), self.headers("owner"), self._public_headers()
        self.restrict("single")
        snapshot = dict(ok=True, cached=True, snapshotId="weekly", operations={}, generatedAt=5)
        quota = dict(
            available=True,
            sourceAvailable=True,
            capacity=dict(available=True, totalAccounts=4, readyAccounts=0, limitedAccounts=4),
            windows=[
                dict(
                    key="rate_limit.primary_window",
                    windowSeconds=604800,
                    plan="plus",
                    remainingPct=67,
                    sampleCount=4,
                )
            ],
        )

        def published(suffix=""):
            code, data = self.request(public + suffix, visitor)
            self.assertEqual(code, 200)
            self.assertTrue({"weeklyVisibility", "tibosay", "codexReset"}.isdisjoint(data))
            return data["stacks"][0]

        with (
            TemporaryDirectory() as temp,
            patch.object(server.ops_runtime, "DB_PATH", str(Path(temp) / "weekly.db")),
            patch.object(server.ops_runtime, "_ready_path", None),
            patch.object(
                server, "WEEKLY_VISIBILITY", server.WeeklyVisibility(server.ops_runtime.db)
            ),
            patch.object(server, "build_pool_status_payload", return_value=snapshot),
            patch.object(server, "build_status_payload", return_value=snapshot),
            patch.object(server, "get_pool_usage", return_value=dict(quotaSummary=quota)),
            patch("cpa_deck.reset_notice.HTTPSConnection") as transport,
        ):
            self.assertIsNone(server.RESET_NOTICES)
            access = self.request("/ops-access", admin)[1]
            self.assertEqual(access["capabilities"]["weeklyPools"], ["spruce"])
            self.assertNotIn("weeklyVisibility", access["permissions"])
            self.assertNotIn("weeklyVisibility", self.request(global_status + "8402", owner)[1])
            row = self.request(status, admin)[1]["weeklyVisibility"]
            self.assertTrue(row["enabled"])
            self.assertEqual(published()["weeklyQuota"]["remainingPct"], 67)
            self.assertEqual(published()["poolStatus"], "limited")
            hide = dict(row, enabled=False)
            for actor in (visitor, self.headers("viewer"), dict(admin, Origin="https://x.invalid")):
                self.assertIn(self.request(route, actor, "POST", hide)[0], (403, 404))
            for bad in (route + "?pool=8317", route.replace("spruce", "ocean")):
                self.assertEqual(self.request(bad, admin, "POST", hide)[0], 403)
            self.assertEqual(self.request(route, owner, "POST", hide)[0], 409)
            self.assertEqual(self.request(route, admin, "POST", hide)[0], 200)
            self.assertEqual(self.request(route, admin, "POST", hide)[0], 409)
            same = self.request(status + "&since=weekly", admin)[1]
            self.assertTrue(same["unchanged"])
            self.assertFalse(same["weeklyVisibility"]["enabled"])
            self.assertNotIn("weeklyQuota", published())
            compact = published("?compact=1")
            self.assertNotIn("weeklyQuota", compact)
            self.assertEqual(compact["poolStatus"], "limited")
            self.assertNotIn("remainingPct", json.dumps(compact))
            self.assertNotIn("accountCount", json.dumps(compact))
            row = self.request(global_status + "8317", owner)[1]["weeklyVisibility"]
            show = dict(row, enabled=True)
            with patch.object(server, "PUBLIC", replace(server.PUBLIC, weekly=False)):
                self.assertNotIn("weeklyVisibility", self.request(status, admin)[1])
                self.assertEqual(self.request(route, owner, "POST", show)[0], 403)
            self.assertEqual(self.request(route, owner, "POST", show)[0], 200)
            self.assertEqual(
                published()["weeklyQuota"], dict(available=True, partial=False, remainingPct=67)
            )
            self.assertNotIn("weeklyVisibility", snapshot)
            transport.assert_not_called()

    def test_pool_notice_is_a_display_setting_for_all_current_admins_only(self):
        route = "/ops-pool-api/spruce/quota/notice"
        a = "/ops-pool-api/spruce/status?compact=2&noticePool=8317"
        b = "/ops-pool-api/ocean/status?compact=2&noticePool=8402"
        global_status = "/ops-api/status?compact=2&noticePool="
        public = "/ops-public-api/spruce/status?compact=1"
        admin, owner, visitor = self.headers(), self.headers("owner"), self._public_headers()
        self.assertNotIn("tibosay", self.request("/ops-access", admin)[1]["capabilities"])
        self.assertEqual(self.request(route, admin, "POST", {})[0], 403)
        data = dict(ok=True, cached=True, snapshotId="current", operations={}, generatedAt=20)
        self.restrict("single")
        feed = server.ResetNotices(server.ops_runtime.db)
        with (
            TemporaryDirectory() as temp,
            patch.object(server.ops_runtime, "DB_PATH", str(Path(temp) / "notice.db")),
            patch.object(server.ops_runtime, "_ready_path", None),
            patch.object(server, "RESET_NOTICES", feed),
            patch.object(server, "build_pool_status_payload", return_value=data),
            patch.object(server, "build_status_payload", return_value=data),
            patch.object(server, "get_pool_usage", return_value={}),
            patch.object(feed, "refresh_if_due") as trigger,
        ):
            feed._finish(int(time.time()) + 3600)
            for name in ("single", "multi", "owner"):
                access = self.request("/ops-access", self.headers(name))[1]
                self.assertTrue(access["capabilities"]["tibosay"])
                self.assertNotIn("tibosay", access["permissions"])
            row = self.request(a, admin)[1]["tibosay"]
            self.assertEqual(set(row), {"pool", "enabled", "version"})
            self.assertEqual(row["pool"], "8317")
            self.assertTrue(row["enabled"])
            disable = dict(row, enabled=False)
            for target, actor in (
                (b, admin),
                (a + "&noticePool=8317", admin),
                (a.replace("8317", "8402"), admin),
                (a, self.headers("viewer")),
            ):
                self.assertEqual(self.request(target, actor)[0], 403)
            for case, target, actor, change in (
                ("viewer", route, self.headers("viewer"), disable),
                ("public", route, visitor, disable),
                ("foreign", route, dict(admin, Origin="https://foreign.example.com"), disable),
                ("missing", route, {k: v for k, v in admin.items() if k != "Origin"}, disable),
                ("cross", route, {**admin, "Sec-Fetch-Site": "cross-site"}, disable),
                ("conflict", route, admin, dict(disable, pool="8402")),
                ("other", route.replace("spruce", "ocean"), admin, disable),
                ("global", "/ops-api/quota/notice", owner, disable),
                ("query", route + "?pool=8317", admin, disable),
            ):
                with self.subTest(case=case):
                    self.assertIn(self.request(target, actor, "POST", change)[0], (403, 404))
                    self.assertEqual(self.request(a, admin)[1]["tibosay"], row)
            for extra in (dict(url="bad"), dict(enabled=0), dict(version=None)):
                self.assertEqual(self.request(route, admin, "POST", dict(disable, **extra))[0], 400)
            self.assertEqual(self.request(route, owner, "POST", disable)[0], 409)
            self.assertEqual(self.request(route, admin, "POST", disable)[0], 200)
            self.assertEqual(self.request(route, admin, "POST", disable)[0], 409)
            trigger.reset_mock()
            for path, actor in (
                (a + "&since=current", admin),
                (global_status + "8317", owner),
                (public, visitor),
            ):
                code, result = self.request(path, actor)
                self.assertEqual(code, 200)
                self.assertNotIn("codexReset", result)
                if path != public:
                    self.assertFalse(result["tibosay"]["enabled"])
                else:
                    self.assertNotIn("tibosay", result)
            trigger.assert_not_called()
            self.assertIn("codexReset", self.request(b, self.headers("multi"))[1])
            trigger.assert_called_once()
            other = server.ops_runtime.pool_ref(server.stack_by_id("8402"))
            self.assertEqual(trigger.call_args.args[0], other)
            change = dict(self.request(global_status + "8317", owner)[1]["tibosay"], enabled=True)
            path = Path(cfg.paths.roster)
            replacement = Path(temp) / "roster"
            replacement.write_bytes(path.read_bytes())
            replacement.replace(path)
            self.assertEqual(self.request(route, owner, "POST", change)[0], 409)
            change = dict(self.request(global_status + "8317", owner)[1]["tibosay"], enabled=True)
            self.assertEqual(self.request(route, owner, "POST", change)[0], 200)
            self.assertIn("codexReset", self.request(public, visitor)[1])
            self.assertNotIn("tibosay", data)

    def test_status_grant_hint_is_per_request_even_if_pool_data_is_unchanged(self):
        data = dict(ok=True, cached=True, snapshotId="spruce", operations={}, generatedAt=20)
        url = "/ops-pool-api/spruce/status?compact=2"
        headers = self.headers()
        with patch.object(server, "build_pool_status_payload", return_value=data):
            first = self.request("/ops-access", headers)[1]["accessRevision"]
            self.assertEqual(self.request(url, headers)[1]["accessRevision"], first)
            self.assertNotEqual(
                self.request(url, self.headers("multi"))[1]["accessRevision"], first
            )
            self.restrict("single", "issue")
            poll = self.request(url + "&since=spruce", headers)[1]
            self.assertTrue(poll["unchanged"])
            self.assertNotEqual(poll["accessRevision"], first)
            self.assertEqual(
                poll["accessRevision"], self.request("/ops-access", headers)[1]["accessRevision"]
            )
            self.assertNotIn("permissions", poll)
            self.assertNotIn("accessRevision", data)
            self.assertNotIn("accessRevision", self.request(url[:-1] + "1", headers)[1])

    def test_scope_cache_and_actor_isolation(self):
        multi = self.headers("multi")
        with patch.object(
            server,
            "build_pool_status_payload",
            return_value=dict(
                ok=True,
                cached=True,
                snapshotId="mock-spruce",
                operations={},
                cliproxyStacks=[],
                generatedAt=20,
                uiRevision=server.UI_REVISION,
            ),
        ):
            path = "/ops-pool-api/spruce/status?compact=1&since="
            self.assertNotIn("unchanged", self.request(path + "mock-ocean", multi)[1])
            self.assertTrue(self.request(path + "mock-spruce", multi)[1]["unchanged"])
        with patch.object(server, "mutate_key_limit") as op:
            self.assertEqual(
                self.request("/ops-pool-api/ocean/keys/limits", self.headers(), "POST", {})[0], 403
            )
            op.assert_not_called()

    def test_only_the_managed_ranking_view_omits_repeated_model_row_details(self):
        original = report()
        history = next(g for g in original["modelUsage"] if g["model"] == "blue")
        # An incomplete amount must keep all of its quality signals.
        active = next(row for row in history["items"] if row["active"])
        active["usage72h"]["money"] = server.billing_usage.known(1, 2)
        before = deepcopy(original)
        stack = dict(id="8317", keyUsage=original)

        def build(*args, **kwargs):
            return dict(
                ok=True,
                snapshotId="test",
                cached=True,
                operations={},
                cliproxyStacks=[server._http_stack(stack)],
            )

        with (
            patch.object(server, "build_status_payload", side_effect=build),
            patch.object(server, "build_pool_status_payload", side_effect=build),
        ):
            for name, path in (
                ("owner", "/ops-api/status"),
                ("single", "/ops-pool-api/spruce/status"),
            ):
                headers = self.headers(name)
                url = path + "?compact=2"
                summary = url + "&modelRows=summary"
                old = self.request(url, headers)[1]
                doc = self.request(summary, headers)[1]
                usage = doc["cliproxyStacks"][0]["keyUsage"]
                full = old["cliproxyStacks"][0]["keyUsage"]
                self.assertEqual(usage["items"], full["items"])
                self.assertEqual(usage["modelIdle"], full["modelIdle"])
                for model, complete in zip(usage["modelUsage"], full["modelUsage"], strict=True):
                    for key in ("items", "items24h", "items72h"):
                        self.assertEqual(key in model, key in complete)
                        for row, rich in zip(
                            model.get(key, []), complete.get(key, []), strict=True
                        ):
                            for field in ("keyId", "label", "deleted"):
                                self.assertEqual(row[field], rich[field])
                            self.assertNotIn("maskedKey", row)
                            for window in ("usage24h", "usage72h"):
                                value = rich[window]
                                cost = value["money"]
                                if cost["complete"]:
                                    self.assertEqual(
                                        row[window],
                                        dict(
                                            requests=value["requests"],
                                            successRate=value["successRate"],
                                            successes=value["successes"],
                                            recordedUsd=cost["amountUsd"],
                                        ),
                                    )
                                else:
                                    self.assertEqual(row[window], value)
                tag = doc["snapshotId"]
                self.assertTrue(self.request(summary + "&since=" + tag, headers)[1]["unchanged"])
                self.assertNotIn("unchanged", self.request(url + "&since=" + tag, headers)[1])
                for suffix in ("", "&modelRows=summary&modelRows=", "&modelRows=unknown"):
                    self.assertEqual(self.request(url + suffix, headers)[1], old)
                self.assertNotIn(
                    "recordedUsd",
                    str(self.request(path + "?compact=1&modelRows=summary", headers)[1]),
                )
                self.assertNotIn(
                    "recordedUsd", str(self.request(summary + "&compact=", headers)[1])
                )
        self.assertEqual(original, before)

    def test_usage_protocol_opt_in_legacy_and_scope(self):
        original = report()
        full = report(sparse=False)
        payload = dict(
            ok=True,
            snapshotId="test",
            generatedAt=123,
            cached=False,
            cliproxyStacks=[
                dict(id="8317", keyUsage=original),
                dict(id="8402", keyUsage={"privateValue": "other-pool-only"}),
            ],
        )
        with (
            patch.object(
                server, "build_status_payload", side_effect=lambda **kw: deepcopy(payload)
            ),
            patch.object(
                server, "build_pool_status_payload", side_effect=lambda *a, **kw: deepcopy(payload)
            ),
        ):
            for name, url in (
                ("owner", "/ops-api/status"),
                ("single", "/ops-pool-api/spruce/status"),
            ):
                headers = self.headers(name)
                for query in ("", "?compact=1", "?compact=2", "?compact=2&compact=1"):
                    code, doc = self.request(url + query, headers)
                    self.assertEqual(code, 200)
                    if name == "single":
                        self.assertEqual(len(doc["cliproxyStacks"]), 1)
                        self.assertNotIn("other-pool-only", json.dumps(doc))
                    usage = doc["cliproxyStacks"][0]["keyUsage"]
                    expected = deepcopy(original if query == "?compact=2" else full)
                    if name == "single":
                        expected = server.pool_key_usage(expected)
                    if query in ("?compact=1", "?compact=2"):
                        server.compact_status_rankings({"cliproxyStacks": [{"keyUsage": expected}]})
                    self.assertEqual(usage, expected)
            self.assertEqual(self.request("/ops-api/status?compact=2", self.headers())[0], 403)
        public = server.public_stack_status(dict(id="8317", keyUsage=original))
        self.assertEqual(public, server.public_stack_status(dict(id="8317", keyUsage=full)))
        self.assertNotIn("modelIdle", json.dumps(public))
        self.assertNotIn("keyId", json.dumps(public))

    def test_warm_status_polls_do_not_copy_rows_or_bypass_revocation(self):
        class Uncopyable(dict):
            def __deepcopy__(self, memo):
                raise AssertionError("copied a cached stack for an unchanged response")

        server.invalidate_status_cache()
        self.addCleanup(server.invalidate_status_cache)
        context = server.get_status_collection()
        context.update(builtAt=time.monotonic(), stacks={"8317": Uncopyable(id="8317")})
        server.STATUS_CACHE.update(
            builtAt=time.monotonic(),
            payload=dict(
                ok=True, snapshotId="global", generatedAt=100, cliproxyStacks=[Uncopyable()]
            ),
        )
        url = "/ops-pool-api/spruce/status?compact=2&since=" + context["snapshotId"] + "-spruce"
        headers = self.headers()
        with (
            patch.object(server, "load_key_meta", return_value={}) as load,
            patch.object(server, "operations_snapshot", return_value={}) as history,
        ):
            code, body = self.request(url, headers)
            self.assertEqual(code, 200)
            self.assertIs(body.get("unchanged"), True)
            load.assert_called_once_with(strict=True)
            history.assert_called_once_with(meta=load.return_value, meta_error=None, pool="8317")
        code, body = self.request("/ops-api/status?compact=2&since=global", self.headers("owner"))
        self.assertEqual(code, 200)
        self.assertIs(body.get("unchanged"), True)
        self.assertNotIn("cliproxyStacks", body)

        def revoke(**kw):
            self.accounts["single@example.com"]["enabled"] = False
            return {}

        with patch.object(server, "operations_snapshot", side_effect=revoke):
            self.assertEqual(self.request(url, headers)[0], 403)

    def test_pool_timeline_keeps_every_hold_and_only_its_own_latest_twenty_receipts(self):
        meta = {"_operations": {}, "_limitOperations": {}}
        for index in range(180):
            journal = "_limitOperations" if index % 2 else "_operations"
            meta[journal][str(index)] = dict(
                requestId=str(index),
                actor="demo",
                startedAt=(index * 7) % 17,
                pool="8402" if index % 3 == 0 else "8317",
                status=("running" if index % 2 else "reconcile_required")
                if index < 50
                else "succeeded",
            )
        before = deepcopy(meta)
        with (
            patch.object(server.ops_runtime, "snapshot", return_value={}),
            patch.object(server, "request_actor") as actor,
        ):
            actor.get.return_value = "demo"
            for pool in (None, "8317", "8402"):
                with self.subTest(pool=pool):
                    expected = sorted(
                        (
                            op
                            for rows in meta.values()
                            for op in rows.values()
                            if not pool or op["pool"] == pool
                        ),
                        key=lambda op: -op["startedAt"],
                    )
                    pending = [op for op in expected if op["status"] != "succeeded"]
                    recent = [op for op in expected if op["status"] == "succeeded"][:20]
                    snapshot = server.operations_snapshot(meta=meta, pool=pool)
                    self.assertEqual(snapshot["keyOperationsUnresolved"], len(pending))
                    self.assertEqual(
                        [op["requestId"] for op in snapshot["keyOperations"]],
                        [op["requestId"] for op in pending + recent],
                    )
        self.assertEqual(before, meta)

    def test_pool_timeline_resolves_aliases_once_per_snapshot_only(self):
        cfg = server.stack_by_id("8317")
        alias = f" {cfg['slug'].upper()} "
        names = ("8317", alias, "8402", "unknown-pool")
        meta = {
            journal: {
                str(i): dict(pool=names[i % 4], status=status, startedAt=i) for i in range(80)
            }
            for journal, status in (
                ("_operations", "succeeded"),
                ("_limitOperations", "running"),
            )
        }
        policy = server.peer_policy
        with patch.object(policy, "canonical_pool", wraps=policy.canonical_pool) as resolve:
            holds, recent = server._key_timeline(meta, cfg)
            self.assertCountEqual([call.args[0] for call in resolve.call_args_list], names)
            self.assertEqual((len(holds), len(recent)), (40, 20))
            self.assertEqual({op["pool"] for op in holds + recent}, {"8317", alias})
        with patch.object(policy, "canonical_pool", return_value=None):
            self.assertEqual(server._key_timeline(meta, cfg), ([], []))

    def test_pending_aliases_hold_only_their_pool_and_do_not_publish_other_generations(self):
        cfg = server.stack_by_id("8317")
        other = server.stack_by_id("8402")
        for table in ("_operations", "_limitOperations"):
            for spelling in (8317, " 8317 ", " SpRuCe "):
                with self.subTest(table=table, spelling=spelling):
                    op = dict(pool=spelling, status="reconcile_required", requestId="example")
                    meta = {table: {"example": op}}
                    self.assertTrue(server.pending_key_write(meta, cfg["id"]))
                    self.assertTrue(server.pending_key_write(meta, cfg["slug"]))
                    self.assertFalse(server.pending_key_write(meta, other["id"]))
                    self.assertEqual(server._key_timeline(meta, cfg), ([op], []))
                    self.assertEqual(server._key_timeline(meta, other), ([], []))
                    op["poolRef"] = server.key_issuance.reference(cfg)
                    self.assertEqual(server._key_timeline(meta, cfg), ([op], []))
                    op["poolRef"] = server.key_issuance.reference(
                        dict(cfg, billingIntroducedAt="2000-01-01T00:00:00Z")
                    )
                    self.assertEqual(server._key_timeline(meta, cfg), ([], []))
                    self.assertEqual(server._key_timeline(meta, None), ([op], []))
                    self.assertTrue(server.pending_key_write(meta, cfg["id"]))
                    op["pool"] = "unknown-pool"
                    op.pop("poolRef")
                    self.assertFalse(server.pending_key_write(meta, cfg["id"]))
                    self.assertFalse(server.pending_key_write(meta, other["id"]))
                    self.assertEqual(server._key_timeline(meta, cfg), ([], []))

    def test_limit_history_uses_current_pool_grant_and_preserves_unresolved_writes(self):
        base = "/ops-pool-api/spruce/"
        finished = dict(pool="8317", id="past", status="succeeded")
        hold = dict(pool="8317", id="pending", status="reconcile_required")
        timeline = dict(
            ok=True,
            events=[dict(row, kind="key_limits") for row in (finished, hold)],
            keyOperations=[
                dict(row, kind="limits", requestId=row["id"]) for row in (finished, hold)
            ],
            keyOperationsAvailable=True,
        )
        status = dict(
            ok=True, cached=True, operations=timeline, snapshotId="spruce", generatedAt=100
        )
        headers = self.headers("single")
        with (
            patch.object(server, "operations_snapshot", return_value=timeline),
            patch.object(server, "build_pool_status_payload", return_value=status),
        ):
            for rights in (("limits",), (), ("concurrency",)):
                self.restrict("single", *rights)
                for route in ("operations", "status", "status?compact=2&since=spruce"):
                    code, data = self.request(base + route, headers)
                    self.assertEqual(code, 200)
                    history = data if route == "operations" else data["operations"]
                    self.assertEqual(history["keyOperationsUnresolved"], 1)
                    operations = history["keyOperations"]
                    self.assertEqual(operations[-1]["requestId"], "pending")
                    self.assertEqual(len(operations), 2 if rights else 1)
                    self.assertEqual(len(history["events"]), len(operations))
                    if not rights:
                        self.assertEqual(operations[0]["kind"], "operation")
                        self.assertEqual(history["events"][0]["kind"], "operation")
                        self.assertNotIn("past", str(history))
                        self.assertNotIn("限制", str(history))
            self.assertEqual(timeline["events"][1]["kind"], "key_limits")
            self.assertEqual(timeline["keyOperations"][1]["kind"], "limits")

    def test_pool_history_shows_only_the_operators_own_key_request_ids(self):
        def operation(actor, kind):
            return dict(
                actor=self.accounts[actor + "@example.com"]["memberId"] if actor else None,
                requestId=secrets.token_hex(16),
                kind=kind,
                pool="8317",
                status="reconcile_required",
            )

        own = operation("single", "create")
        other = operation("multi", "limits")
        legacy = operation(None, "delete")
        meta = {
            "_operations": {"a": own, "b": legacy},
            "_limitOperations": {"c": other},
        }
        events = [
            dict(id=i, kind="key_" + row["kind"], pool="8317", operationId=row["requestId"])
            for i, row in enumerate([own, other, legacy])
        ]
        with (
            patch.object(server, "load_key_meta", return_value=meta),
            patch.object(server.ops_runtime, "snapshot", return_value=dict(ok=True, events=events)),
        ):
            for name, visible, hidden in (("single", own, other), ("multi", other, own)):
                code, payload = self.request("/ops-pool-api/spruce/operations", self.headers(name))
                self.assertEqual(code, 200)
                self.assertEqual(payload["keyOperationsUnresolved"], 3)
                self.assertEqual(len(payload["events"]), 3)
                self.assertIn(visible["requestId"], str(payload["keyOperations"]))
                for value in (hidden["requestId"], legacy["requestId"], visible["actor"]):
                    self.assertNotIn(value, str(payload))
            code, payload = self.request("/ops-api/operations", self.headers("owner"))
            self.assertEqual(code, 200)
            for row in (own, other, legacy):
                self.assertIn(row["requestId"], str(payload["keyOperations"]))

    def test_update_agent_available_only_to_global_admin_on_portal(self):
        route = "/ops-api/maintenance"
        data = {"component": "deck", "action": "check", "phase": "apply"}
        owner = self.headers("owner")
        with (
            patch.object(server.updates, "bound", return_value=True),
            patch.object(server.updates, "command", return_value=(202, dict(ok=True))) as call,
            patch.object(
                server.updates,
                "exchange",
                return_value=(200, dict(ok=True, item=dict(component="deck"))),
            ) as read,
        ):
            for key in ("single", "multi"):
                h = self.headers(key)
                self.assertEqual(self.request(route, h)[0], 403)
                self.assertEqual(self.request(route, h, "POST", data)[0], 403)
            read.assert_not_called()
            call.assert_not_called()
            self.assertEqual(self.request(route, owner)[1]["items"][0]["component"], "deck")
            self.assertEqual(self.request(route, owner, "POST", data)[0], 202)
            self.assertEqual(call.call_args.args[0], "managed")
            self.assertEqual(call.call_args.args[2], data)
            self.assertTrue(call.call_args.args[3])
            self.assertIn(self.request(route + "?scope=spruce", owner, "POST", data)[0], (403, 404))
            self.assertNotEqual(
                self.request(route, owner, "POST", dict(data, component="cpa"))[0], 202
            )
            self.assertEqual(
                self.request("/ops-pool-api/spruce/maintenance", owner, "POST", data)[0], 403
            )
            call.assert_called_once()

    def test_rejection_precedes_a_split_body_without_dispatching_it(self):
        foreign = dict(self.headers("owner"), Origin="https://other.example.com")
        for headers in (self.headers("single"), foreign):
            with self.subTest(origin=headers["Origin"]):
                self._reject_split_body(headers)

    def _reject_split_body(self, headers):
        head = (
            "POST /ops-api/maintenance HTTP/1.1\r\nContent-Length: 2\r\n"
            + "".join(f"{k}: {v}\r\n" for k, v in headers.items())
            + "\r\n"
        )
        with (
            patch.object(server.Handler, "_read_json_body") as body,
            socket.create_connection(self.app.server_address, timeout=2) as conn,
            conn.makefile("rb") as response,
        ):
            conn.sendall(head.encode("ascii"))
            self.assertEqual(response.readline().split()[1], b"403")
            conn.sendall(b"{}")
            payload = response.read().split(b"\r\n\r\n", 1)[1]
            self.assertFalse(json.loads(payload)["ok"])
            body.assert_not_called()

    def test_edit_preview_binds_actor_code_and_registry_version(self):
        from dataclasses import replace
        from types import SimpleNamespace

        path = "/ops-api/pools"
        owner = self.headers("owner")
        features = replace(cfg.features, lifecycle=True)
        config = replace(cfg, features=features)
        request = dict(
            action="edit",
            slug="spruce",
            summary="Notes",
            displayName="North",
            code="brook",
            phase="preview",
            version=server.pool_registry.registry_version(server.peer_policy.REGISTRY),
        )
        self.assertGreaterEqual(self.request(path, owner, "POST", request)[0], 400)

        def command(*args, **kwargs):
            data = json.loads(kwargs["input"])
            self.assertEqual(data["actor"], self.accounts["owner@example.com"]["memberId"])
            self.assertNotIn("ticket", data)
            result = dict(
                ok=True,
                message="Review",
                job=dict(
                    status="queued", action="edit", id="sample", slug="spruce", message="Queued"
                ),
            )
            return SimpleNamespace(returncode=0, stdout=json.dumps(result))

        with (
            patch.object(server, "F", features),
            patch.object(server, "CONFIG", config),
            patch.object(settings, "_active", config),
            patch.object(server.subprocess, "run", side_effect=command) as call,
            patch.object(server, "emit_event"),
        ):
            for name in ("single", "multi", "viewer"):
                self.assertGreaterEqual(
                    self.request(path, self.headers(name), "POST", request)[0], 400
                )
            self.assertEqual(
                self.request(path, owner, "POST", dict(request, baseUrl="https://example.com"))[0],
                400,
            )
            call.assert_not_called()
            code, preview = self.request(path, owner, "POST", request)
            self.assertEqual(code, 200, preview)
            self.assertEqual(preview["retire"], "spruce")
            self.assertEqual(preview["pool"]["baseUrl"], "https://api.example.com/api/brook/v1")
            apply = {
                **request,
                "phase": "apply",
                **{k: preview[k] for k in ("retire", "expires", "ticket")},
            }
            for delta in (
                dict(retire=""),
                dict(expires=0),
                dict(ticket="x"),
                dict(code="lake"),
                dict(summary="other"),
                dict(version="1" * 64),
            ):
                self.assertEqual(self.request(path, owner, "POST", apply | delta)[0], 409)
            self.assertEqual(server.pool_management_change(apply, "other-admin")[0], 409)
            self.assertEqual(call.call_count, 1)
            self.assertEqual(self.request(path, owner, "POST", apply)[0], 202)
            self.assertEqual(call.call_count, 2)

    def test_codex_connect_stays_with_one_actor_and_one_writable_pool(self):
        from dataclasses import replace
        from tests.test_codex_login import offer, CALLBACK
        from unittest.mock import Mock

        path = "/ops-pool-api/spruce/codex/connect"
        pool = self.headers("single")
        owner = self.headers("owner")
        start = dict(phase="start", pool="8317")
        self.assertGreaterEqual(self.request(path, pool, "POST", start)[0], 400)
        features = replace(cfg.features, native=True, native_write=True, keys=True, billing=True)
        config = replace(cfg, features=features)
        call = Mock(return_value=offer())
        with (
            patch.object(server, "F", features),
            patch.object(server, "CONFIG", config),
            patch.object(settings, "_active", config),
            patch.object(server, "CODEX_LOGINS", server.codex_login.Logins()),
            patch.object(server, "pool_cpa_call", return_value=call) as bind,
        ):
            for url, actor, payload in (
                (path.replace("spruce", "ocean"), pool, dict(start, pool="8402")),
                (path, pool, dict(start, pool="8402")),
                (path + "?provider=codex", pool, start),
                (path.replace("/ops-pool-api/spruce", "/ops-api"), owner, start),
                (path, {**pool, "Origin": "https://other.example.com"}, start),
            ):
                self.assertGreaterEqual(self.request(url, actor, "POST", payload)[0], 400)
            call.assert_not_called()
            code, data = self.request(path, pool, "POST", start)
            self.assertEqual(code, 200, data)
            self.assertEqual(data["loginUrl"], offer()["url"])
            self.assertEqual(bind.call_args.args[0]["slug"], "spruce")
            submit = dict(start, phase="callback", session=data["loginSession"], redirect=CALLBACK)
            self.assertEqual(self.request(path, owner, "POST", submit)[0], 409)
            bad = submit | dict(redirect=CALLBACK + "&error_description=private text")
            status, refused = self.request(path, pool, "POST", bad)
            self.assertEqual(status, 400)
            self.assertEqual(
                refused,
                dict(
                    ok=False,
                    loginStatus="invalid",
                    callbackIssue="denied",
                    role="pool-admin",
                    scope=dict(pool="8317", slug="spruce", name="SPRUCE"),
                ),
            )
            for code, issue in ((200, "denied"), (400, "private text")):
                projected = server.pool_response_payload(
                    dict(loginStatus="invalid", callbackIssue=issue),
                    code,
                    server.stack_by_id("spruce"),
                )
                self.assertNotIn("callbackIssue", projected)
            self.assertEqual(call.call_count, 1)
            submit["redirect"] = (
                CALLBACK.removeprefix("http://").replace("offline_access", "openid email") + "#"
            )
            self.assertEqual(self.request(path, pool, "POST", submit)[1]["loginStatus"], "pending")
            self.assertEqual(call.call_count, 2)
            call.return_value = dict(status="ok", saved=True, adopted=True, auth_id="internal")
            result = self.request(
                path, pool, "POST", dict(start, phase="status", session=data["loginSession"])
            )
            self.assertEqual(result[1]["loginStatus"], "connected")
            self.assertNotIn("internal", json.dumps(result))
            call.return_value = offer()
            self.assertEqual(
                self.request(
                    path.replace("spruce", "ocean"), owner, "POST", dict(start, pool="8402")
                )[0],
                200,
            )
            self.assertEqual(bind.call_args.args[0]["slug"], "ocean")

    def test_sign_in_hint_uses_site_calendar_only(self):
        from dataclasses import replace
        from datetime import datetime, timezone
        from cpa_deck import schedules, maintenance_window

        config = replace(cfg, features=replace(cfg.features, scheduled_updates=True))
        # 23:50 local time. A midnight task is included at exactly ten minutes.
        now = datetime(2026, 1, 1, 14, 50, tzinfo=timezone.utc).timestamp()
        with (
            patch.object(
                schedules,
                "managed_clock",
                return_value=("Asia/Tokyo", {"deck": "00:00:00", "prices": "23:51:00"}),
            ) as calendar,
            patch.object(maintenance_window, "policy", return_value="") as window,
            patch.object(server.time, "time", return_value=now),
            patch.object(schedules, "run") as commands,
        ):
            self.assertFalse(server.login_near_maintenance(config, 599))
            self.assertTrue(server.login_near_maintenance(config, 600))
            calendar.return_value = ("Etc/UTC", {"deck": "00:00:00"})
            self.assertFalse(server.login_near_maintenance(config, 1800))
            window.return_value = "14:45-15:30"
            self.assertTrue(server.login_near_maintenance(config, 300))
            calendar.side_effect = OSError()
            self.assertTrue(server.login_near_maintenance(config, 300))
            commands.assert_not_called()

    def test_managed_login_scope_revocation_and_slow_device_start(self):
        from dataclasses import replace
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from tests.pool_portal import roster
        from tests.test_codex_login import login_offer, STATE

        person, owner = self.headers(), self.headers("owner")
        admins = "/ops-api/admins"
        path = "/ops-pool-api/spruce/codex/connect"
        start = dict(phase="start", provider="kimi", pool="8317")
        waiting, resume = Event(), Event()
        calls = []

        def native(target):
            def send(url, method, data):
                slug = target["slug"]
                calls.append((slug, url, method))
                if method == "DELETE":
                    return dict(status="ok", cancelled=True)
                if slug == "spruce":
                    waiting.set()
                    if not resume.wait(4):
                        raise TimeoutError()
                    return login_offer("kimi")
                return login_offer("claude")

            return send

        def change(on):
            status, data = self.request(admins, owner)
            self.assertEqual(status, 200)
            cmd = {
                "action": "Set",
                "email": "single@example.com",
                "global": False,
                "pools": ["spruce" if on else "ocean"],
                "permissions": [],
            }
            self.assertEqual(
                self.request(admins, owner, "POST", cmd | dict(version=data["version"]))[0], 200
            )

        features = replace(cfg.features, native=True, native_write=True, keys=True, billing=True)
        config = replace(cfg, features=features)
        with (
            patch.object(server, "F", features),
            patch.object(server, "CONFIG", config),
            patch.object(settings, "_active", config),
            patch.object(server, "CODEX_LOGINS", server.codex_login.Logins()),
            patch.object(server, "pool_cpa_call", side_effect=native),
            roster(self),
            ThreadPoolExecutor(max_workers=1) as executor,
        ):

            def capabilities():
                return self.request("/ops-access", person)[1]["capabilities"]

            change(False)
            pools = self.request("/ops-access", person)[1]["pools"]
            self.assertEqual([p["slug"] for p in pools], ["ocean"])
            self.assertEqual(self.request(path, person, "POST", start)[0], 403)
            self.assertFalse(calls)
            change(True)
            self.assertEqual(capabilities()["loginProviders"], list(server.codex_login.PROVIDERS))
            pending = executor.submit(self.request, path, person, "POST", start)
            try:
                self.assertTrue(waiting.wait(2))
                self.assertTrue(server.MUTATION_LOCK.acquire(blocking=False))
                server.MUTATION_LOCK.release()
                self.assertEqual(self.request(path, owner, "POST", start)[0], 409)
                self.assertEqual(
                    self.request(
                        path.replace("spruce", "ocean"),
                        owner,
                        "POST",
                        dict(start, pool="8402", provider="claude"),
                    )[0],
                    200,
                )
                change(False)
                change(True)
            finally:
                resume.set()
            status, denied = pending.result(timeout=3)
            self.assertGreaterEqual(status, 400)
            self.assertNotIn("loginUrl", denied)
            self.assertNotIn("SAMPLE-1", json.dumps(denied))
            self.assertEqual(
                calls[-1], ("spruce", "/v8/management/oauth/session?state=" + STATE, "DELETE")
            )
            status, offer = self.request(path, person, "POST", start)
            self.assertEqual(status, 200, offer)
            self.assertEqual(offer["loginUserCode"], "SAMPLE-1")
            self.assertEqual(offer["loginProvider"], "kimi")
            change(False)
            change(True)
            before = len(calls)
            self.assertEqual(
                [call[0] for call in calls if call[2] == "DELETE"], ["spruce", "spruce"]
            )
            check = dict(pool="8317", phase="status", session=offer["loginSession"])
            self.assertEqual(self.request(path, person, "POST", check)[0], 409)
            self.assertEqual(len(calls), before)
            self.assertEqual(len(server.CODEX_LOGINS.sessions), 1)

    def test_maintenance_and_account_reset_are_separate_grants(self):
        from dataclasses import replace
        from cpa_deck.managed import maintenance

        route = "/ops-api/maintenance"
        path = "/ops-pool-api/spruce/quota/reset"
        owner = self.headers("owner")
        pool = self.headers("single")
        self.assertEqual(self.request(route, owner)[0], 404)
        self.assertEqual(self.request(path, owner, "POST", {})[0], 403)
        features = replace(
            cfg.features, maintenance=True, scheduled_updates=True, banked_reset=True
        )
        config = replace(cfg, features=features)
        with (
            patch.object(server, "F", features),
            patch.object(server, "CONFIG", config),
            patch.object(settings, "_active", config),
            patch.object(maintenance, "api", return_value=(200, dict(ok=True, items=[]))) as api,
            patch.object(
                server.banked.Resets,
                "redeem",
                autospec=True,
                return_value={
                    "resetStatus": "preview",
                    "resetTicket": "sample",
                    "resetAvailable": 1,
                },
            ) as redeem,
        ):
            for h in (pool, self.headers("multi")):
                grants = self.request("/ops-access", h)[1]["capabilities"]["features"]
                self.assertFalse(grants["maintenance"])
                self.assertFalse(grants["scheduled_updates"])
                self.assertEqual(self.request(route, h)[0], 403)
                self.assertEqual(self.request(route, h, "POST", {})[0], 403)
            api.assert_not_called()
            self.assertEqual(self.request(route, owner)[0], 200)
            self.assertEqual(self.request(route, owner, "POST", {})[0], 200)
            self.assertEqual(api.call_count, 2)
            for other in (
                path.replace("spruce", "ocean"),
                path + "?pool=ocean",
                "/ops-api/quota/reset",
            ):
                self.assertGreaterEqual(self.request(other, pool, "POST", {})[0], 400)
            self.assertEqual(
                self.request(path, {**pool, "Origin": "https://other.example.com"}, "POST", {})[0],
                403,
            )
            redeem.assert_not_called()
            self.preset("single", "daily")
            self.assertEqual(self.request(path, pool, "POST", {"phase": "preview"})[0], 403)
            redeem.assert_not_called()
            self.preset("single", "advanced")
            self.preset("multi", "advanced")
            for h, slug in (
                (pool, "spruce"),
                (owner, "spruce"),
                (owner, "ocean"),
                (self.headers("multi"), "ocean"),
            ):
                code, body = self.request(
                    path.replace("spruce", slug), h, "POST", {"phase": "preview"}
                )
                self.assertEqual(code, 200)
                self.assertEqual(body["resetTicket"], "sample")
                self.assertEqual(redeem.call_args.args[0].cfg["slug"], slug)
                self.assertEqual(body["resetAvailable"], 1)

    def test_delegated_guard_rechecks_the_live_grant_and_resumes_only_owned_pauses(self):
        from dataclasses import replace
        from cpa_deck.managed import codex_quota_guard as guard

        target = server.stack_by_id("spruce")
        pool = target["id"]
        root = "/ops-pool-api/spruce/"
        path = root + "quota/guard"
        self.preset("single", "lead")
        h = self.headers("single")
        auto = dict(identity="c" * 16, file_name="auto.json", account_id="first")
        manual = dict(identity="d" * 16, file_name="manual.json", account_id="second")
        files = [
            dict(
                auth_index=r["identity"],
                name=r["file_name"],
                id_token=dict(chatgpt_account_id=r["account_id"]),
                disabled=True,
                runtime_only=False,
                provider="codex",
                source="file",
                account_type="oauth",
                modtime="v1",
            )
            for r in (auto, manual)
        ]

        def clear():
            with server.ops_runtime.db() as conn:
                conn.execute("delete from codex_quota_policy where pool=?", (pool,))
                conn.execute(
                    "delete from codex_quota_pauses where pool=? and auth_index=?",
                    (pool, auto["identity"]),
                )

        self.addCleanup(clear)
        guard._record(target, auto, [604800], int(time.time()))
        guard._version(target, auto, "v1")
        writes = []

        def exchange(method, endpoint, body, *_args, upstream_port):
            self.assertEqual(upstream_port, target["port"])
            if method == "GET":
                self.assertTrue(endpoint.startswith("/v8/management/credentials"))
                return 200, {}, json.dumps({"files": files}).encode()
            self.assertEqual((method, endpoint), ("PATCH", "/v8/management/credentials/status"))
            writes.append(json.loads(body))
            files[0].update(disabled=False, modtime="v2")
            return 200, {}, b'{"status":"ok","disabled":false}'

        before = guard.policy(target)
        command = dict(pool=pool, action="disable-wait", expectedVersion=before["version"])
        shared = {"sourceAvailable": False, "accounts": []}
        stack = dict(id=pool, name="Spruce", quotaGuard=before, quotaSummary=shared)
        status = dict(ok=True, cliproxyStacks=[stack])
        features = replace(cfg.features, banked_reset=True)
        with (
            patch.object(server, "F", features),
            patch.object(server, "QUOTA_REFRESH_ENABLED", True),
            patch.object(server, "read_env_value", return_value="sample"),
            patch.object(server.native_management, "_exchange", side_effect=exchange) as native,
            patch.object(server, "build_pool_status_payload", return_value=status),
            patch.object(server, "emit_event"),
            patch.object(server, "quota_codex_accounts", side_effect=AssertionError),
        ):
            code, view = self.request(root + "status", h)
            self.assertEqual(code, 200)
            card = view["cliproxyStacks"][0]
            self.assertEqual(card["quotaGuard"], before)
            self.assertEqual(len(card["quotaSummary"]["accounts"]), 1)
            self.assertEqual(shared["accounts"], [])
            self.assertNotIn("chatgpt_account_id", json.dumps(view))
            self.assertEqual(native.call_count, 1)
            native.reset_mock()
            for uri, data in [
                ("/ops-api/quota/guard", command),
                (path.replace("spruce", "ocean"), command),
                (path + "?pool=ocean", command),
                (path, dict(command, pool=server.stack_by_id("ocean")["id"])),
                (path, dict(command, force=True)),
            ]:
                self.assertGreaterEqual(self.request(uri, h, "POST", data)[0], 400)
            self.assertEqual(guard.policy(target), before)
            self.assertEqual(self.request(path, h, "POST", command)[0], 200)
            self.assertFalse(guard.policy(target)["enabled"])
            with (
                self.assertRaises(guard.ProtectedAccount),
                guard.delegated_edit(target, ["auto.json"]),
            ):
                self.fail("pause bypass")
            self.assertEqual(self.request(path, h, "POST", command)[0], 409)
            native.assert_not_called()
            command.update(action="disable-resume", expectedVersion=guard.policy(target)["version"])
            code, resp = self.request(path, h, "POST", command)
            self.assertEqual((code, resp.get("resumed"), resp.get("unconfirmed")), (200, 1, 0))
            self.assertEqual(
                writes, [dict(auth_index=auto["identity"], name="auto.json", disabled=False)]
            )
            self.assertTrue(files[1]["disabled"])
            command.update(action="enable", expectedVersion=guard.policy(target)["version"])
            self.assertEqual(self.request(path, h, "POST", command)[0], 200)
            self.assertTrue(guard.policy(target)["enabled"])
            command.update(action="disable-wait", expectedVersion=guard.policy(target)["version"])
            parse = server.peer_policy.unique_object

            def revoke(pairs):
                data = parse(pairs)
                if data.get("pool") == pool:
                    self.accounts["single@example.com"]["enabled"] = False
                return data

            with patch.object(server.peer_policy, "unique_object", side_effect=revoke):
                self.assertEqual(self.request(path, h, "POST", command)[0], 403)
                self.assertTrue(guard.policy(target)["enabled"])

    def test_restricted_grants_apply_to_native_reads_writes_and_oauth_gets(self):
        from cpa_deck.managed import native_management as native

        self.restrict("single")
        headers = {**self.headers(), "X-Ops-Pool": "spruce"}
        path = "/pool-native/spruce/v8/management"
        fake_config = {
            "access": {"api-keys": ["client-example"]},
            "api-keys": {"openai-compatibility": [{"keys": [{"api-key": "provider-example"}]}]},
        }
        with (
            patch.object(server, "read_env_value", return_value="sample-management"),
            patch.object(server, "load_key_meta", return_value={}),
            patch.object(
                native, "_exchange", return_value=(200, {}, json.dumps(fake_config).encode())
            ) as send,
            patch.object(server.keeper_native, "fetch") as keeper,
        ):
            for rights in ((), ("keyView",), ("providers",), ("providers", "keyView")):
                self.restrict("single", *rights)
                code, reply = self.request(path + "/config", headers)
                self.assertEqual(code, 403)
                self.assertNotIn("client-example", json.dumps(reply))
                self.assertNotIn("provider-example", json.dumps(reply))
            self.restrict("single")
            send.reset_mock()
            for method, suffix, body in (
                ("GET", "/oauth/auth-url?provider=codex", None),
                ("GET", "/oauth/callback?state=demo&code=sample&provider=codex", None),
                ("GET", "/credentials/download?name=sample.json", None),
                ("GET", "/config/access/api-keys", None),
                ("GET", "/config/api-keys", None),
                ("GET", "/config.yaml", None),
                ("PATCH", "/credentials/status", dict(name="sample.json", disabled=True)),
                ("DELETE", "/credentials?name=sample.json", None),
                ("PATCH", "/config", fake_config),
                ("PUT", "/config/access/api-keys", ["test"]),
                ("PUT", "/config/api-keys/openai-compatibility", []),
                ("POST", "/models/refresh", {}),
                ("POST", native.BILLING_BASE + "/keys/sync", {}),
                ("POST", native.BILLING_BASE + "/credentials/sync", {}),
                ("POST", native.BILLING_BASE + "/credentials/test", {}),
                ("POST", native.BILLING_BASE + "/keys/concurrency", {}),
                ("POST", native.BILLING_BASE + "/auth-files/quota/reset?auth_index=test", {}),
                ("POST", native.BILLING_BASE + "/prices/reference/refresh", {}),
            ):
                with self.subTest(suffix=suffix):
                    self.assertEqual(self.request(path + suffix, headers, method, body)[0], 403)
            for method, route in (
                ("PATCH", "credentials/status"),
                ("DELETE", "credentials"),
                ("PATCH", "ai-providers/demo/status"),
                ("POST", "quota/refresh"),
                ("POST", "quota/reset"),
                ("PUT", "pricing/models"),
                ("GET", "usage/api-keys/settings"),
            ):
                with self.subTest(route=route):
                    code, _ = self.request(
                        "/ops-pool-api/spruce/keeper-native/api/v1/" + route,
                        headers,
                        method,
                        {} if method != "GET" else None,
                    )
                    self.assertEqual(code, 403)
            for action in ("issue", "revoke", "keyView"):
                self.restrict("single", *({"issue", "revoke", "keyView", "settings"} - {action}))
                for method, suffix, body in [
                    ("PUT", "/config/access/api-keys", ["sample"]),
                    ("PATCH", "/config", {"access": {"api-keys": ["sample"]}}),
                    ("DELETE", "/config/access/api-keys", None),
                ]:
                    self.assertEqual(self.request(path + suffix, headers, method, body)[0], 403)
            keeper.assert_not_called()
            send.assert_not_called()

    def test_discovery_test_and_save_are_independent_and_slow_reads_do_not_hold_write_lock(self):
        from cpa_deck.managed import native_management as native
        from cpa_deck.managed import provider_checks

        path = "/ops-pool-api/spruce/upstream"
        headers = {**self.headers(), "X-Ops-Pool": "spruce"}
        fields = dict(pool="8317", type="deepseek", key="mock-example")
        models = dict(action="models", **fields)
        check = dict(action="test", model="sample", **fields)
        tag = '"' + 64 * "a" + '"'
        cfg = {"api-keys": {}}
        saved = []

        def upstream(verb, target, raw, *args, **kwargs):
            if verb == "GET":
                self.assertEqual(target, "/v8/management/config")
                return 200, {"ETag": tag}, json.dumps(cfg).encode()
            self.assertEqual(
                (verb, target), ("PUT", "/v8/management/config/api-keys/openai-compatibility")
            )
            saved.append(json.loads(raw))
            cfg["api-keys"]["openai-compatibility"] = saved[-1]
            return 200, {}, b'{"status":"ok"}'

        def probe(request, authorize):
            authorize()
            if request["method"] == "GET":
                return dict(status_code=200, body={"data": [{"id": "sample"}]})
            return dict(status_code=200, body={"choices": [{"text": "not forwarded"}]})

        with (
            patch.object(server, "read_env_value", return_value="mock-management"),
            patch.object(server, "load_key_meta", return_value={}),
            patch.object(native, "_exchange", side_effect=upstream),
            patch.object(provider_checks, "_request", side_effect=probe) as send,
        ):
            for right in ("", "providers", "models", "test"):
                self.restrict("single", *([right] if right else []))
                for name, body in [("models", models), ("test", check)]:
                    code, doc = self.request(path, headers, "POST", body)
                    self.assertEqual(code, 200 if right == name else 403, (right, doc))
                    if code == 200 and name == "test":
                        request = dict(body, ticket=doc["result"]["ticket"])
                        code, doc = self.request(path, headers, "POST", request)
                        self.assertEqual(code, 200, doc)
                        self.assertEqual(self.request(path, headers, "POST", request)[0], 409)
                    self.assertNotIn("not forwarded", json.dumps(doc))
                result = self.request(path, headers, "POST", dict(action="providers", pool="8317"))[
                    1
                ]
                token = result.get("result", {}).get("version", "0" * 64)
                command = dict(
                    fields, action="providerAdd", name="Example", version=token, models=["sample"]
                )
                code, reply = self.request(path, headers, "POST", command)
                self.assertEqual(code, 200, reply)
                cfg["api-keys"] = {}
            self.assertEqual((send.call_count, len(saved)), (2, 4))
            self.restrict("single", "models")
            for row in (
                {"requests": {"proxy-url": "https://proxy.example.com"}},
                {"access": {"api-keys": ["mock-example"]}},
                {
                    "api-keys": {
                        "openai-compatibility": [
                            {
                                "base-url": "https://api.openai.com/v1",
                                "keys": [{"api-key": "mock-example"}],
                            }
                        ]
                    }
                },
            ):
                with patch.dict(cfg, row):
                    self.assertEqual(self.request(path, headers, "POST", models)[0], 403)
            self.assertEqual(send.call_count, 2)
            waiting, release = Event(), Event()

            def delayed(request, authorize):
                waiting.set()
                self.assertTrue(release.wait(3))
                return dict(status_code=200, body={"data": [{"id": "private-model"}]})

            send.side_effect = delayed
            results = []
            thread = Thread(
                target=lambda: results.append(self.request(path, headers, "POST", models))
            )
            thread.start()
            try:
                self.assertTrue(waiting.wait(2))
                self.assertTrue(server.MUTATION_LOCK.acquire(timeout=0.3))
                server.MUTATION_LOCK.release()
                self.restrict("single")
            finally:
                release.set()
                thread.join(4)
            self.assertEqual(results[0][0], 403)
            self.assertNotIn("private-model", json.dumps(results))

    def test_bulk_writes_check_real_sections_including_deletions(self):
        from cpa_deck.managed import native_management as native

        base = "/pool-native/spruce/v8/management/config"
        tag = '"' + "e" * 64 + '"'
        headers = {**self.headers(), "X-Ops-Pool": "spruce", "If-Match": tag}
        provider = {
            "name": "Existing",
            "base-url": "https://api.deepseek.com/v1",
            "keys": [{"api-key": "provider-example"}],
        }
        api = {"openai-compatibility": [provider]}
        clients = {"api-keys": ["old-client-example"]}
        snapshot = {"api-keys": api, "access": clients, "routing": {"strategy": "round-robin"}}
        mutations = []

        def forward(method, target, raw, media, secret, wire, *, upstream_port):
            self.assertEqual(upstream_port, 8317)
            if method == "GET":
                return 200, {"ETag": tag}, json.dumps(snapshot).encode()
            mutations.append((method, target))
            return 200, {}, b'{"status":"ok"}'

        view = ("providers", "settings", "keyView")
        with (
            patch.object(server, "read_env_value", return_value="mock-management"),
            patch.object(server, "load_key_meta", return_value={}),
            patch.object(native, "_exchange", side_effect=forward),
        ):
            for granted, action, suffix, data, _legacy in (
                (view, "PUT", ".yaml", snapshot, 200),
                (view, "PUT", ".yaml", {"api-keys": api, "routing": snapshot["routing"]}, 403),
                (view, "PUT", ".yaml", dict(snapshot, access={"api-keys": ["new-example"]}), 403),
                ((*view, "issue"), "PUT", ".yaml", dict(snapshot, access={"api-keys": []}), 403),
                (
                    (*view, "issue", "revoke"),
                    "PUT",
                    ".yaml",
                    dict(snapshot, access={"api-keys": []}),
                    200,
                ),
                (("settings", "providers"), "GET", ".yaml", None, 403),
                (("settings", "keyView"), "GET", ".yaml", None, 403),
                (("settings",), "PATCH", "", {"api-keys": api}, 403),
                (("providers",), "PATCH", "", {"api-keys": api, "access": clients}, 403),
                (("providers",), "PATCH", "", {"api-keys": api}, 200),
                (("providers",), "DELETE", "/api-keys/openai-compatibility", None, 200),
                (
                    ("providers",),
                    "PUT",
                    "/api-keys/openai-compatibility",
                    [dict(provider, **{"base-url": "https://api.openai.com/v1"})],
                    403,
                ),
                (("providers",), "PUT", "/api-keys", {"openai-compatibility": []}, 200),
                (("issue", "revoke"), "PUT", "/access/api-keys", [], 403),
                (("issue", "revoke", "keyView"), "PUT", "/access/api-keys", [], 200),
            ):
                with self.subTest(granted=granted, method=action, path=suffix):
                    self.restrict("single", *granted)
                    mutations.clear()
                    status, _ = self.request(base + suffix, headers, action, data)
                    self.assertEqual(status, 403)
                    self.assertFalse(mutations)
            self.restrict("single", *view)
            mutations.clear()
            for path, method, body in (
                (".yaml", "PUT", snapshot),
                ("/api-keys/openai-compatibility", "PUT", []),
                ("/api-keys/openai-compatibility", "DELETE", None),
            ):
                missing = {k: v for k, v in headers.items() if k != "If-Match"}
                self.assertEqual(self.request(base + path, missing, method, body)[0], 403)
            self.assertFalse(mutations)

    def test_nonmember_grants_do_not_change_native_read_scope(self):
        from cpa_deck.managed import native_management as native

        headers = {**self.headers(), "X-Ops-Pool": "spruce"}
        self.restrict("single", "settings")
        with (
            patch.object(server, "read_env_value", return_value="mock-management"),
            patch.object(server, "load_key_meta", return_value={}),
            patch.object(native, "_exchange") as send,
        ):
            for path in (
                "/v8/management/config/",
                "/v8/management/observability/usage/api-keys",
                "/v0/management/api-key-aliases",
                "/v0/management/api-key-usage",
            ):
                self.assertEqual(self.request("/pool-native/spruce" + path, headers)[0], 403)
            send.assert_not_called()

    def test_provider_form_preserves_privileged_neighbors_and_checks_pool_version(self):
        protected = {
            "name": "Existing",
            "base-url": "https://custom.example.com/v1",
            "keys": [{"api-key": "existing-example"}],
            "headers": {"X-Site-Option": "example"},
            "disabled": False,
        }
        new = {
            "name": "Example",
            "base-url": "https://api.deepseek.com/v1",
            "keys": [{"api-key": "new-example"}],
            "models": [{"name": "example"}],
            "support-prompt-cache-key": False,
        }
        from cpa_deck.managed import native_management as native

        for flag in (False, True):
            native._check_provider_list(
                "openai-compatibility",
                [protected],
                [protected, {**new, "support-prompt-cache-key": flag}],
            )
        for body in (
            [new],
            [new, protected],
            [protected, protected],
            [{**protected, "disabled": 0}, new],
            [{**protected, "keys": new["keys"]}, new],
            [protected, {**new, "proxy-url": "https://proxy.example.com"}],
            [protected, {**new, "support-prompt-cache-key": "false"}],
            [protected, {**new, "extra": True}],
        ):
            with self.assertRaises(native.NativeError):
                native._check_provider_list("openai-compatibility", [protected], body)

    def test_pool_admin_sync_checks_the_selected_pool_again_after_reading_metadata(self):
        from cpa_deck.cpa_api import BILLING

        route = BILLING + "/credentials/sync"
        path = "/pool-native/spruce" + route
        headers = {**self.headers("single"), "X-Ops-Pool": "spruce", "X-Real-IP": "192.0.2.2"}
        ref = "sha256:" + secrets.token_hex(32)
        body = dict(
            credentials=[
                dict(
                    config_ref=ref, type="codex", auth_index="demo", base_url="", key_preview="****"
                )
            ]
        )
        groups = {"codex": [{"keys": [{"auth_index": "demo", "api-key": "mask"}]}]}
        calls = []
        revoke = False

        def local(method, target, raw, *args, upstream_port):
            calls.append((method, target, upstream_port))
            if method == "GET":
                if revoke:
                    self.accounts["single@example.com"]["poolRoles"].clear()
                return 200, {}, json.dumps(groups).encode()
            return 200, {}, raw

        with (
            patch.object(server, "read_env_value", return_value="synthetic-management"),
            patch.object(server, "load_key_meta", return_value={}),
            patch.object(server.native_management, "_exchange", side_effect=local),
        ):
            other = {**headers, "X-Ops-Pool": "ocean"}
            self.assertEqual(self.request(path, other, "POST", body)[0], 403)
            self.assertEqual(
                self.request(path.replace("spruce", "ocean"), other, "POST", body)[0], 403
            )
            self.assertFalse(calls)
            self.assertEqual(self.request(path, headers, "POST", body)[0], 403)
            self.assertFalse(calls)

    def test_pool_admin_manual_status_overrides_only_its_own_pause(self):
        from cpa_deck.managed import codex_quota_guard as guard

        target = server.stack_by_id("spruce")
        other = server.stack_by_id("ocean")
        account = dict(identity="e" * 16, file_name="paused.json", account_id="example")
        for current in (target, other):
            guard._record(current, account, [604800], int(time.time()))
            self.addCleanup(guard._forget, current["id"], account["identity"])
        path = "/pool-native/spruce/v8/management/credentials/status"
        headers = {**self.headers("single"), "X-Ops-Pool": "spruce", "X-Real-IP": "192.0.2.2"}
        command = {"name": "paused.json", "disabled": True}
        with (
            patch.object(server, "read_env_value", return_value="sample"),
            patch.object(server, "load_key_meta", return_value={}),
            patch.object(
                server.native_management, "_exchange", return_value=(200, {}, b'{"status":"ok"}')
            ) as native,
        ):
            self.assertEqual(
                self.request(
                    path.replace("spruce", "ocean"),
                    {**headers, "X-Ops-Pool": "ocean"},
                    "PATCH",
                    command,
                )[0],
                403,
            )
            native.assert_not_called()
            self.restrict("single", "accounts")
            self.assertEqual(self.request(path, headers, "PATCH", command)[0], 403)
            self.assertIn(account["identity"], guard.pauses(target["id"]))
            native.assert_not_called()
            self.restrict("single", "accounts", "guard")
            self.assertEqual(self.request(path, headers, "PATCH", command)[0], 403)
            native.assert_not_called()
            headers = {**self.headers("owner"), "X-Ops-Pool": "spruce"}
            code, out = self.request(path, headers, "PATCH", command)
            self.assertEqual(code, 200, out)
            self.assertEqual(native.call_args.kwargs["upstream_port"], target["port"])
            self.assertNotIn(account["identity"], guard.pauses(target["id"]))
            self.assertIn(account["identity"], guard.pauses(other["id"]))
            guard._record(target, account, [604800], int(time.time()))
            self.assertEqual(
                self.request(path, headers, "PATCH", dict(command, disabled=False))[0], 200
            )
            self.assertNotIn(account["identity"], guard.pauses(target["id"]))
            self.assertIn(account["identity"], guard.pauses(other["id"]))

    def test_keeper_manual_status_acknowledgments_are_exact(self):
        from cpa_deck.managed import keeper_scope

        route = "credentials/abcd/status"
        body = {"disabled": True}
        self.assertTrue(keeper_scope.valid_body(route, body))
        self.assertFalse(keeper_scope.valid_body(route, {"disabled": 1}))
        self.assertEqual(
            keeper_scope.confirmed_credentials(
                route, body, ["abcd"], b'{"auth_index":"abcd","disabled":true}'
            ),
            ([], "abcd"),
        )
        for raw in (
            b"{}",
            b"[]",
            b'{"auth_index":"other","disabled":true}',
            b'{"auth_index":"abcd","disabled":false}',
        ):
            with self.assertRaises(keeper_scope.KeeperViewError):
                keeper_scope.confirmed_credentials(route, body, ["abcd"], raw)
        names = ["a.json", "b.json"]
        batch = dict(body, names=names)
        for route in ("credentials", "credentials/status"):
            self.assertEqual(
                keeper_scope.confirmed_credentials(
                    route, batch, names, json.dumps(dict(names=names, affected=2))
                ),
                (names, ""),
            )
            for invalid in (
                dict(names=names, affected=1),
                dict(names=["a.json"], affected=1),
                dict(names=["a.json", "c.json"], affected=2),
                dict(names=names, affected=True),
            ):
                with self.assertRaises(keeper_scope.KeeperViewError):
                    keeper_scope.confirmed_credentials(route, batch, names, json.dumps(invalid))

    def test_proof_alone_never_becomes_global(self):
        h = {"Host": cfg.site.public_host, "X-Ops-Proxy-Proof": self.proofs["X-Ops-Proxy-Proof"]}
        for method, path in [
            ("GET", "/ops-access"),
            ("GET", "/ops-api/admins"),
            ("GET", "/ops-api/keys?pool=8317"),
            ("POST", "/ops-api/keys/create"),
            ("POST", "/_ops/reload-pools"),
        ]:
            self.assertEqual(self.request(path, h, method)[0], 403)
        snapshot = dict(
            ok=True,
            cliproxyStacks=[
                dict(
                    id="8317",
                    ok=True,
                    configCounts={"ok": True},
                    quotaSummary={"sourceAvailable": True},
                    keyUsage={"available": True},
                    privateValue="hidden",
                )
            ],
        )
        with patch.object(server, "build_status_payload", return_value=snapshot):
            code, out = self.request("/ops-api/status?refresh=1", h)
            self.assertEqual(code, 200)
            self.assertNotIn("hidden", str(out))
            self.assertEqual(
                self.request(
                    "/ops-api/status?refresh=1", {**h, "Origin": "https://usage.example.com"}
                )[0],
                403,
            )
        with patch.object(
            server,
            "get_key_limits",
            return_value=dict(ok=True, available=True, currency="USD", keys=["hidden"]),
        ):
            self.assertEqual(
                self.request("/ops-api/keys/limits?pool=8317", h)[1],
                dict(ok=True, available=True, currency="USD", pool="8317"),
            )

    def test_global_revocation_during_body_read_stops_the_mutation(self):
        parse = server.peer_policy.unique_object

        def revoke(pairs):
            record = parse(pairs)
            if record.get("pool") == "8317":
                self.accounts["owner@example.com"]["enabled"] = False
            return record

        with (
            patch.object(server.peer_policy, "unique_object", side_effect=revoke),
            patch.object(server, "update_quota_guard") as update,
        ):
            result = self.request(
                "/ops-api/quota/guard", self.headers("owner"), "POST", {"pool": "8317"}
            )
            self.assertEqual(result[0], 403)
            self.assertFalse(self.accounts["owner@example.com"]["enabled"])
            update.assert_not_called()

    def test_disabled_writes_and_foreign_context_never_dispatch(self):
        from dataclasses import replace

        h = self.headers("owner")
        with (
            patch.object(settings, "_active", replace(cfg, features=settings.Features())),
            patch.object(server, "mutate_api_key") as mutate,
        ):
            for route in (
                "keys/create",
                "keys/delete",
                "keys/limits",
                "admins",
                "action",
                "pools",
                "quota/guard",
                "quota/refresh",
                "diagnostics",
                "members/update",
            ):
                for prefix in ("/ops-api/", "/ops-pool-api/spruce/"):
                    self.assertIn(
                        self.request(prefix + route, h, "POST", {"pool": "8317"})[0], (403, 404)
                    )
            self.assertEqual(self.request("/pool-native/spruce/v8/management/config", h)[0], 403)
            mutate.assert_not_called()
        for field, value in [
            ("Origin", "https://other.example.com"),
            ("Sec-Fetch-Site", "cross-site"),
            ("X-Forwarded-Proto", "http"),
        ]:
            self.assertEqual(
                self.request("/ops-api/keys/create", {**h, field: value}, "POST", {})[0], 403
            )

    def test_worker_limit_is_released_after_a_slow_client_disconnects(self):
        from contextlib import closing
        import socket
        from threading import Event

        busy, accepted, free = Event(), Event(), Event()

        class TrackedServer(server.ManagedServer):
            def process_request(self, request, address):
                if busy.is_set():
                    accepted.set()
                super().process_request(request, address)

            def process_request_thread(self, request, address):
                busy.set()
                try:
                    super().process_request_thread(request, address)
                finally:
                    free.set()

        server1 = TrackedServer(("127.0.0.1", 0), server.Handler, max_workers=1)
        t = Thread(target=server1.serve_forever, args=(0.05,), daemon=True)
        t.start()
        try:
            with socket.create_connection(server1.server_address, timeout=2):
                # A real idle connection occupies the only request worker.
                self.assertTrue(busy.wait(2))
                with closing(
                    http.client.HTTPConnection(*server1.server_address, timeout=2)
                ) as conn:
                    conn.connect()
                    self.assertTrue(accepted.wait(2))
                    conn.request("GET", "/healthz")
                    with conn.getresponse() as response:
                        self.assertEqual(response.status, 503)
                        self.assertEqual(response.getheader("Retry-After"), "2")
                        self.assertEqual(response.read(), b"")
                self.assertFalse(free.is_set())
            self.assertTrue(free.wait(2))
            with closing(http.client.HTTPConnection(*server1.server_address, timeout=2)) as conn:
                conn.request("GET", "/healthz")
                with conn.getresponse() as res:
                    self.assertEqual(res.status, 200)
                    self.assertTrue(json.loads(res.read())["ok"])
        finally:
            server1.shutdown()
            server1.server_close()
            t.join(2)

    def _public_headers(self):
        return {
            "Host": cfg.site.public_host,
            "X-Ops-Proxy-Proof": self.proofs["X-Ops-Proxy-Proof"],
            "X-Forwarded-Host": cfg.site.public_host,
            "X-Forwarded-Proto": "https",
            "X-Real-IP": "192.0.2.1",
        }

    def test_public_scope_is_separate(self):
        h = self._public_headers()
        code, out = self.request("/ops-public-api/pools", h)
        self.assertEqual(code, 200)
        self.assertEqual([p["publicSlug"] for p in out["pools"]], ["spruce"])
        self.assertNotIn("8317", str(out))
        self.assertEqual(self.request("/ops-public-api/ocean/status", h)[0], 404)
        self.assertEqual(self.request("/ops-public-api/pools", h, "POST", {})[0], 404)
        self.assertEqual(self.request("/ops-api/admins", h)[0], 403)

    def test_public_directory_reload_before_sending(self):
        encode = json.dumps

        def serialize(value, **kwargs):
            raw = encode(value, **kwargs)
            if isinstance(value, dict) and "pools" in value:
                server.CLIPROXY_STACKS = []
            return raw

        headers = self._public_headers()
        with (
            patch.object(server, "CLIPROXY_STACKS", [server.stack_by_id("8317")]),
            patch.object(server.json, "dumps", serialize),
        ):
            code, body = self.request("/ops-public-api/pools", headers)
            self.assertEqual(code, 503)
            self.assertNotIn("pools", body)
        self.assertEqual(self.request("/ops-public-api/pools", headers)[0], 200)

    def test_public_pool_change_while_collecting(self):
        headers = self._public_headers()
        current = server.stack_by_id("8317")
        renamed = dict(current, name="Brook", code="brook", publicPath="/brook/")
        path = "/ops-public-api/spruce/status?compact=1"

        encode = json.dumps
        for phase in ("usage", "encode", "second-encode"):
            for change, after in (
                ("renamed", [renamed]),
                ("disabled", []),
                ("unrelated", [dict(current)]),
            ):
                with self.subTest(phase=phase, change=change):
                    writes = 0

                    def read(*args):
                        if phase == "usage":
                            server.CLIPROXY_STACKS = after
                        return {}

                    def serialize(value, **kwargs):
                        nonlocal writes
                        raw = encode(value, **kwargs)
                        if isinstance(value, dict) and value.get("public"):
                            writes += 1
                            if phase == "encode" or (phase == "second-encode" and writes == 2):
                                server.CLIPROXY_STACKS = after
                        return raw

                    with (
                        patch.object(server, "CLIPROXY_STACKS", [current]),
                        patch.object(server, "get_pool_usage", side_effect=read),
                        patch.object(server.json, "dumps", serialize),
                        patch.object(
                            server, "RESET_NOTICES", server.ResetNotices(server.ops_runtime.db)
                        ) as feed,
                        patch.object(feed, "refresh_if_due") as refresh,
                        patch.object(feed, "current", return_value=phase != "second-encode"),
                    ):
                        code, body = self.request(path, headers)
                        if phase == "second-encode":
                            self.assertEqual(writes, 2)
                        if change == "unrelated":
                            if phase == "second-encode":
                                refresh.assert_not_called()
                            else:
                                refresh.assert_called_once()
                                self.assertEqual(
                                    refresh.call_args.args[0], server.ops_runtime.pool_ref(current)
                                )
                            self.assertEqual(code, 200)
                            self.assertEqual(body["stacks"][0]["publicSlug"], "spruce")
                            continue
                        refresh.assert_not_called()
                        self.assertEqual(code, 404)
                        self.assertNotIn("stacks", body)
                        self.assertNotIn("brook", str(body).lower())
                        if change == "renamed":
                            code, body = self.request(path.replace("spruce", "brook"), headers)
                            self.assertEqual(code, 200)
                            self.assertEqual(body["stacks"][0]["publicSlug"], "brook")


class MixedSubscriptions(unittest.TestCase):
    def test_refresh_does_not_follow_a_disabled_and_reenabled_pool(self):
        from contextlib import nullcontext

        pool = server.stack_by_id("8317")
        with (
            patch.object(server, "QUOTA_REFRESH_STATE", {}),
            patch.object(server, "QUOTA_REFRESH_ENABLED", True),
            patch.object(server, "CLIPROXY_STACKS", [pool]),
            patch.object(server, "invalidate_status_cache"),
            patch.object(server, "emit_event"),
            patch.object(server.threading, "Thread") as thread,
            patch.object(server, "quota_codex_accounts") as accounts,
            patch.object(server.quota_guard, "prepare"),
            patch.object(server, "usage_keeper_session", return_value=nullcontext((None, "local"))),
            patch.object(server, "post_json_with_cookies") as send,
            patch.object(server, "read_quota_cache_summary") as cache,
            patch.object(server.quota_guard, "reconcile") as guard,
        ):

            def replace_pool():
                server.QUOTA_REFRESH_STATE.pop(pool["id"])
                server.CLIPROXY_STACKS[:] = [dict(pool)]

            self.assertTrue(server.start_quota_refresh(pool)[0])
            replace_pool()
            thread.call_args.kwargs["target"]()
            accounts.assert_not_called()
            self.assertFalse(server.start_quota_refresh(pool)[0])
            self.assertEqual(server.QUOTA_REFRESH_STATE, {})

            def enqueue(*args, **kwargs):
                replace_pool()
                return dict(tasks=[dict(authIndex="demo")])

            accounts.return_value = [dict(identity="demo", autoPaused=False)]
            send.side_effect = enqueue
            self.assertTrue(server.start_quota_refresh(server.CLIPROXY_STACKS[0])[0])
            thread.call_args.kwargs["target"]()
            send.assert_called_once()
            cache.assert_not_called()
            guard.assert_not_called()
            self.assertEqual(server.QUOTA_REFRESH_STATE, {})

    def test_quota_failure_keeps_retry_mode_without_the_transport_message(self):
        from urllib.error import HTTPError

        failure = HTTPError("local", 401, "private fixture detail", {}, None)
        with (
            patch.object(server, "QUOTA_REFRESH_STATE", {}),
            patch.object(server, "QUOTA_REFRESH_ENABLED", True),
            patch.object(server, "stack_by_id", return_value={"id": "a", "name": "Demo"}),
            patch.object(server, "invalidate_status_cache"),
            patch.object(server, "emit_event") as event,
        ):
            server.finish_quota_refresh("a", 1, "manual", error=failure)
            state = server.snapshot_quota_refresh_state("a")
            self.assertEqual(state["retryMode"], "authentication")
            self.assertEqual(state["nextRefreshAt"] - state["lastFinishedAt"], state["intervalSec"])
            self.assertNotIn("private fixture detail", str((state, event.call_args)))
            public = server.snapshot_quota_refresh_state("a", public=True)
            self.assertNotIn("lastError", public)
            self.assertNotIn("lastTrigger", public)
            pool = {"id": "a", "name": "Demo"}
            for kind in ("auto", "manual", "quota-header", "scheduler"):
                view = server.pool_quota_refresh(dict(state, lastTrigger=kind), pool)
                self.assertEqual(view["lastTrigger"], kind)
                self.assertNotIn("private fixture detail", str(view))
            view = server.pool_quota_refresh(dict(state, lastTrigger="unknown detail"), pool)
            self.assertNotIn("lastTrigger", view)

    def test_refresh_receipt_cannot_confirm_another_account(self):
        done = dict(status="completed")
        task = dict(done, authIndex="a")
        for reply, valid in (
            (done, True),  # Older poll replies omit the identity.
            (dict(task=task), True),
            (dict(status="ok", task=task), True),
            (dict(auth_index="a", task=task), True),
            (dict(done, authIndex="b"), False),
            (dict(task, auth_index="b"), False),
            (dict(authIndex="a", task=dict(done, auth_index="b")), False),
            (dict(status="failed", task=task), False),
            (dict(task, error="unconfirmed"), False),
            (dict(task, error=None), True),
            (dict(task, ok=True), True),
            (dict(task, http_status_code=0, error=""), True),
            (dict(task, upstream_responses=[dict(status_code=429, body="previous")]), True),
            (dict(task, http_status_code=429), False),
            (dict(task=dict(task, httpStatusCode=503)), False),
            (dict(task, ok=False), False),
            (dict(task, success=False), False),
            (dict(task=task, success=False), False),
            (dict(task=dict(task, success=False)), False),
            (dict(task, success=True), True),
            (dict(task=task, ok=False), False),
            (dict(task=dict(task, ok=False)), False),
            (dict(task, task="malformed"), False),
            (dict(status="completed", task=dict(authIndex="a")), False),
            (dict(status="completed", authIndex=""), False),
        ):
            with (
                self.subTest(reply=reply),
                patch.object(server, "post_json_with_cookies", return_value=reply) as get,
                patch.object(server.time, "time", side_effect=(0, 0, 2, 2)),
            ):
                result = server.poll_quota_refresh_tasks(None, "local", ["a"], 1)
                self.assertEqual(result["completedIndexes"], {"a"} if valid else set())
                self.assertEqual(result["failed"], int(not valid))
                get.assert_called_once()
        self.assertIsNone(server.quota_task_auth_index(dict(auth_index="b", task=task)))

    def test_only_accepted_or_already_queued_identities_are_polled(self):
        targets = ["a", "b"]
        accepted = dict(authIndex="a")
        duplicate = dict(authIndex="b", error="duplicate")
        for reply, expected in (
            ({}, targets),  # Legacy acknowledgment, no per-account results.
            (dict(skipped=2, tasks=None, rejected=None), []),
            (dict(accepted=0, tasks=None, rejected=None), []),
            (dict(accepted=2), targets),
            (dict(tasks=[accepted], rejected=[duplicate]), targets),
            (dict(tasks=[accepted], rejected=None), ["a"]),
            (dict(tasks=None, rejected=[duplicate]), ["b"]),
            (dict(tasks=[dict(accepted, error="unconfirmed")], rejected=[duplicate]), ["b"]),
            (dict(tasks=[dict(accepted, ok=False)], rejected=[duplicate]), ["b"]),
            (dict(tasks=[accepted, dict(accepted, ok=False)], rejected=[duplicate]), ["b"]),
            (dict(tasks=[dict(accepted, task={"status": "failed"})]), []),
            (dict(tasks=[accepted], rejected="malformed"), []),
            (dict(tasks=[accepted], status="failed"), []),
            (dict(tasks=[accepted], status="  Failed "), []),
            (dict(tasks=[accepted], status=503), []),
            (dict(tasks=[accepted], status=503.0), []),
            (dict(tasks=[accepted], status="503"), []),
            (dict(tasks=[accepted], success=False), []),
            (dict(tasks=[accepted], rejected=[dict(duplicate, success=False)]), ["a"]),
            (dict(tasks=[dict(accepted, success=False)], rejected=[duplicate]), ["b"]),
            (
                dict(accepted=1, skipped=1, limit=10, tasks=[accepted], rejected=[duplicate]),
                targets,
            ),
            (dict(status="failed", accepted=2), []),
            (dict(tasks=[accepted, dict(authIndex="other")]), ["a"]),
            (dict(tasks=[accepted], rejected=[dict(authIndex="other", error="invalid")]), ["a"]),
            (dict(tasks=[accepted], rejected=[dict(authIndex="a", error="invalid")]), []),
            (dict(tasks=[dict(accepted, auth_index="b")]), []),
            (dict(tasks="bad"), []),
            (None, []),
        ):
            with self.subTest(reply=reply):
                counts = {"rejected": 0}
                self.assertEqual(server.quota_poll_targets(reply, targets, counts), expected)
                self.assertNotIn("other", str(counts))
                self.assertLessEqual(counts["accepted"] + counts["duplicate"], len(expected))
                self.assertGreaterEqual(counts["rejected"], len(targets) - len(expected))

    def test_duplicate_identity_cannot_receive_a_neighbours_quota_decision(self):
        from contextlib import closing, nullcontext
        import sqlite3
        from types import SimpleNamespace as NS

        guard = server.quota_guard
        pool = dict(id="demo", name="Demo", slug="demo", keeperDataDir="unused")
        now = 1_800_000_000
        checked = []

        def keeper(opener, url, payload, **options):
            if payload:
                checked.append(payload["auth_indexes"])
            if url.endswith("/refresh"):
                return dict(tasks=[dict(authIndex=k) for k in payload["auth_indexes"]])
            if url.endswith("/cache"):
                return dict(
                    items=[
                        dict(
                            authIndex=k,
                            refreshedAt=now,
                            status="completed",
                            quota=dict(
                                quota=[
                                    dict(
                                        key="rate_limit.primary_window",
                                        windowSeconds=604800,
                                        allowed=True,
                                        usedPercent=used,
                                    )
                                ]
                            ),
                        )
                        for k, used in (("a", 10), ("b", 100))
                    ]
                )
            return dict(status="completed")

        with (
            closing(sqlite3.connect(":memory:")) as db,
            patch.object(server, "sqlite_connect_ro", return_value=nullcontext(db)),
            patch.object(server, "usage_keeper_session", return_value=nullcontext((None, "local"))),
            patch.object(server, "post_json_with_cookies", side_effect=keeper),
            patch.object(server.time, "time", return_value=now),
            patch.object(guard, "current", return_value=NS(features=NS(quota_guard=True))),
            patch.object(guard, "pauses", return_value={}),
            patch.object(guard, "policy", return_value=dict(enabled=True)),
            patch.object(guard, "_transition") as change,
        ):
            db.execute(
                "CREATE TABLE usage_identities (id INTEGER PRIMARY KEY, identity, name, "
                "file_name, account_id, disabled, is_deleted, type, auth_type_name)"
            )
            db.executemany(
                "INSERT INTO usage_identities VALUES(NULL,?,?,?,'',0,0,'codex','oauth')",
                [("a", "One", "a"), ("a", "Copy", "copy"), ("b", "Two", "b")],
            )
            result = server.perform_quota_refresh(pool)
            self.assertEqual(result["status"], "partial")
            change.assert_called_once()
            self.assertEqual(change.call_args.args[1]["identity"], "b")
            self.assertTrue(change.call_args.args[3])
            self.assertEqual(checked, [["b"], ["b"]])
            db.execute("DELETE FROM usage_identities WHERE identity='b'")
            change.reset_mock()
            checked.clear()
            self.assertFalse(server.perform_quota_refresh(pool)["ok"])
            self.assertFalse(checked)
            change.assert_not_called()
            with patch.object(server, "usage_keeper_session") as session:
                summary = server.usage_quota_summary(pool)
                session.assert_not_called()
                self.assertEqual(summary["capacity"]["unknownAccounts"], 1)
                self.assertNotIn("Copy", str(summary))

    def test_mixed_pool_has_one_sample_per_account_and_uses_only_the_newest_cache(self):
        now = int(time.time())

        def entry(key, plan, week, stamp):
            return dict(
                authIndex=key,
                refreshedAt=stamp,
                status="completed",
                quota=dict(
                    subscription={"plan": plan},
                    quota=[
                        dict(
                            key="rate_limit.primary_window",
                            windowSeconds=18000,
                            usedPercent=100,
                            allowed=True,
                        ),
                        dict(
                            key="rate_limit.secondary_window",
                            windowSeconds=604800,
                            usedPercent=week,
                            allowed=True,
                        ),
                        dict(
                            key="rate_limit.secondary_window",
                            windowSeconds=604800,
                            usedPercent=week,
                            allowed=True,
                        ),
                        dict(
                            key="model-example", windowSeconds=18000, usedPercent=100, allowed=True
                        ),
                    ],
                ),
            )

        rows = [dict(identity=x) for x in "abcdefg"]
        entries = [
            entry("a", "plus", 45, now),
            entry("b", "pro-10x", 10, now),
            entry("b", "plus", 99, now - 5),
            entry("c", "pro-100", 30, now),
            entry("d", "business", 60, now),
            entry("e", "business-premium", 50, now),
            entry("f", "pro-200", 100, now),
            entry("outside", "plus", 90, now),
        ]
        for samples in (entries, entries[::-1]):
            quota = server.summarize_quota_cache([*rows, rows[0]], samples)
            answers = {
                (w["plan"], w["windowSeconds"]): (
                    w["remainingPct"],
                    w["accountCount"],
                    w["sampleCount"],
                )
                for w in quota["windows"]
            }
            self.assertEqual(
                answers,
                {
                    ("plus", 18000): (0, 1, 1),
                    ("plus", 604800): (55, 1, 1),
                    ("pro-100", 604800): (80, 2, 2),
                    ("pro-200", 604800): (0, 1, 1),
                    ("business", 18000): (0, 1, 1),
                    ("business", 604800): (40, 1, 1),
                    ("business-premium", 604800): (50, 1, 1),
                },
            )
            self.assertEqual((quota["codexAccounts"], quota["cachedAccounts"]), (7, 6))
            with patch.object(server, "PUBLIC", weekly=True, minimum=3):
                self.assertFalse(server.published_quota(quota)["available"])
            estimate = quota["weeklyEstimate"]
            self.assertEqual(estimate["sampleCount"], 4)
            self.assertEqual(estimate["remainingPct"], 40.4)
            self.assertTrue(estimate["partial"])
            self.assertNotIn("identity", str(estimate))
            from cpa_deck.managed.codex_quota_guard import exhausted

            self.assertEqual(
                [exhausted(a, now) for a in quota["accounts"]],
                [True, False, False, True, False, True, None],
            )

    def test_incomplete_quota_observations_do_not_borrow_another_accounts_time(self):
        now = 1_800_000_000
        rows = [dict(identity=k) for k in "ab"]

        def sample(k, used, reset=now + 60, **changes):
            return {
                "authIndex": k,
                "status": "completed",
                "refreshedAt": now - 10,
                "quota": {
                    "subscription": {"plan": "pro-200"},
                    "quota": [
                        dict(
                            key="rate_limit.primary_window",
                            windowSeconds=604800,
                            usedPercent=used,
                            allowed=True,
                            resetAt=reset,
                        )
                    ],
                },
                **changes,
            }

        with (
            patch.object(server.time, "time", return_value=now),
            patch.object(server, "QUOTA_REFRESH_ENABLED", True),
            patch.object(server, "QUOTA_REFRESH_STALE_AFTER_SEC", 300),
            patch.object(server, "PUBLIC", weekly=True, minimum=2),
        ):
            a = sample("a", 80)
            for changes, state in (
                (dict(refreshedAt=None), "unknown"),
                (dict(refreshedAt="not a date"), "unknown"),
                (dict(refreshedAt=now + 10), "unknown"),
                (dict(refreshedAt=now - 301), "stale"),
                (dict(status="failed"), "unknown"),
                (dict(status="running"), "unknown"),
                (dict(reset=now), "stale"),
                (dict(reset="invalid"), "unknown"),
            ):
                with self.subTest(changes=changes):
                    q = server.summarize_quota_cache(rows, [a, sample("b", 0, **changes)])
                    self.assertEqual(q["cachedAccounts"], 1)
                    self.assertEqual(q["capacity"]["readyAccounts"], 1)
                    self.assertEqual(q["accounts"][1]["capacityStatus"], state)
                    self.assertEqual(server.quota_freshness(q, {})["status"], "partial")
                    self.assertFalse(server.quota_freshness(q, {"refreshing": True})["ok"])
                    if "reset" in changes or "status" in changes:
                        self.assertIsNone(server.quota_guard.exhausted(q["accounts"][1], now))
                    self.assertEqual(q["windows"][0]["remainingPct"], 20)
                    self.assertEqual(q["windows"][0]["sampleCount"], 1)
                    self.assertFalse(server.published_quota(q)["available"])
            q = server.summarize_quota_cache(
                rows, [a, sample("b", 0, reset=now + 1, refreshedAt=now - 300)]
            )
            self.assertEqual(server.quota_freshness(q, {})["status"], "fresh")
            self.assertEqual(q["capacity"]["readyAccounts"], 2)
            self.assertEqual(server.published_quota(q)["remainingPct"], 60)
            stale = server.summarize_quota_cache(rows[:1], [sample("a", 70, refreshedAt=now - 301)])
            self.assertEqual(server.quota_freshness(stale, {})["status"], "stale")
            self.assertFalse(stale["available"])
            self.assertEqual(stale["accounts"][0]["refreshedAt"], now - 301)

    def test_expired_window_cannot_imply_ready_even_when_another_window_is_current(self):
        now = int(time.time())
        short = dict(
            key="rate_limit.primary_window",
            windowSeconds=18000,
            usedPercent=10,
            allowed=True,
            resetAt=now - 1,
        )
        week = dict(
            key="rate_limit.secondary_window",
            windowSeconds=604800,
            usedPercent=80,
            allowed=True,
            resetAt=now + 600,
        )
        item = dict(
            authIndex="a",
            status="completed",
            refreshedAt=now - 10,
            quota=dict(subscription=dict(plan="plus"), quota=[short, week]),
        )
        with patch.object(server, "QUOTA_REFRESH_ENABLED", True):
            q = server.summarize_quota_cache([dict(identity="a")], [item])
            self.assertEqual([w["windowSeconds"] for w in q["windows"]], [604800])
            self.assertEqual(q["capacity"]["readyAccounts"], 0)
            self.assertEqual(q["capacity"]["staleAccounts"], 1)
            self.assertFalse(server.quota_freshness(q, {})["ok"])
            self.assertEqual(len(q["accounts"][0]["windows"]), 2)
            self.assertIsNone(server.quota_guard.exhausted(q["accounts"][0], now))
            paused = server.summarize_quota_cache([dict(identity="a", autoPaused=True)], [item])
            self.assertEqual(paused["capacity"]["limitedAccounts"], 1)
            self.assertFalse(server.quota_freshness(paused, {})["ok"])
            detail = server.pool_quota_summary(paused, dict(id="demo", name="Demo"))["accounts"][0]
            self.assertTrue(detail["primary"]["cachedOnly"])
            self.assertNotIn("cachedOnly", detail["secondary"])
            short.update(usedPercent=100, resetAt=now + 20)
            item["refreshedAt"] = now - server.QUOTA_REFRESH_STALE_AFTER_SEC - 1
            old = server.summarize_quota_cache([dict(identity="a", autoPaused=True)], [item])
            self.assertIsNone(old["capacity"]["nextResetAt"])
            self.assertTrue(all(w["cachedOnly"] for w in old["accounts"][0]["windows"]))

    def test_keeper_flags_clocks_and_window_aliases_cannot_invent_a_recovery(self):
        from datetime import datetime, timezone

        now = 1_800_000_000
        first = dict(
            key="rate_limit.primary_window", windowSeconds=604800, usedPercent=0, allowed=True
        )
        alias = dict(first, key="weekly")
        aware = datetime.fromtimestamp(now - 5, timezone.utc).isoformat()
        local = datetime.fromtimestamp(now - 5).isoformat()
        reset = datetime.fromtimestamp(now + 60).isoformat()

        def read(*windows, refreshed=aware):
            sample = dict(
                authIndex="one",
                status="completed",
                refreshedAt=refreshed,
                quota=dict(
                    subscription=dict(plan="pro"), quota=windows and list(windows) or [first]
                ),
            )
            return server.summarize_quota_cache([dict(identity="one")], [sample])

        with patch.object(server.time, "time", return_value=now):
            for bad in ("true", "false", 0, 1, None, []):
                for key in ("limitReached", "allowed"):
                    with self.subTest(key=key, value=bad):
                        data = read(dict(first, **{key: bad}))
                        self.assertEqual(data["cachedAccounts"], 0)
                        self.assertEqual(data["capacity"]["unknownAccounts"], 1)
                        self.assertIsNone(server.quota_guard.exhausted(data["accounts"][0], now))
            for data in (
                read(refreshed=local + "INVALID"),
                read(dict(first, resetAt=reset + "INVALID")),
            ):
                self.assertEqual(data["windows"], [])
                self.assertNotIn("INVALID", json.dumps(data))
                account = data["accounts"][0]
                self.assertTrue(
                    not account["refreshedAt"] or server.quota_guard.exhausted(account, now) is None
                )
            for windows in ([first, alias], [alias, first]):
                for stamp in (
                    aware,
                    local,
                    local.replace("T", " "),
                    aware.replace("+00:00", ".123456789Z"),
                ):
                    data = read(*windows, refreshed=stamp)
                    self.assertEqual(data["cachedAccounts"], 1)
                    self.assertEqual(data["accounts"][0]["refreshedAt"], now - 5)
                    self.assertIs(server.quota_guard.exhausted(data["accounts"][0], now), False)
            # An alias alone is still not evidence for an automatic transition.
            self.assertIsNone(server.quota_guard.exhausted(read(alias)["accounts"][0], now))

    def test_paused_account_needs_unambiguous_current_evidence_before_resuming(self):
        from types import SimpleNamespace as NS

        now = 1_800_000_000
        rows = [dict(identity="one", autoPaused=True)]
        first = dict(
            key="rate_limit.primary_window", windowSeconds=604800, usedPercent=0, allowed=True
        )
        alias = dict(first, key="weekly")
        guard = server.quota_guard

        def check(windows, refreshed=now, *, started=now - 8, extra=()):
            sample = dict(
                authIndex="one",
                status="completed",
                refreshedAt=refreshed,
                quota=dict(subscription=dict(plan="pro"), quota=windows),
            )
            data = server.summarize_quota_cache(rows, [sample, *extra])
            return guard.reconcile({"id": "demo"}, rows, data["accounts"], {"one"}, started, None)

        with (
            patch.object(server.time, "time", return_value=now),
            patch.object(guard, "current", return_value=NS(features=NS(quota_guard=True))),
            patch.object(guard, "_transition") as change,
        ):
            for bad in (
                dict(limitReached="true"),
                dict(allowed=1),
                dict(resetAt=now),
                dict(resetAt="2029-01-02T01:02:03INVALID"),
                dict(window={"seconds": 18000}),
                dict(windowSeconds="604800"),
            ):
                with self.subTest(bad=bad):
                    self.assertEqual(check([first, dict(first, **bad)]), (0, None))
                    change.assert_not_called()
            self.assertEqual(check([first], "2027-01-15T08:00:00+00:00INVALID"), (0, None))
            self.assertEqual(check([alias]), (0, None))
            change.assert_not_called()
            for entry in (
                dict(authIndex="one", refreshedAt="invalid"),
                dict(authIndex="one", refreshedAt=now + 60),
                dict(authIndex="other", auth_index="one", refreshedAt=now - 4),
                dict(authIndex="one", refreshed_at=now - 5, refreshedAt=now),
            ):
                self.assertEqual(check([first], extra=[entry]), (0, None))
                change.assert_not_called()
            # Avoid rounding two observations into the same second before
            # evaluating whether the sample belongs to this refresh.
            for fraction in ("299999999", "300000000", "300000001"):
                check([first], f"2027-01-15T08:00:00.{fraction}Z", started=now + 0.3)
                self.assertEqual(change.call_count, int(fraction >= "300000000"))
                change.reset_mock()
            for windows in ([first, alias], [alias, first]):
                change.reset_mock()
                self.assertEqual(check(windows), (0, None))
                change.assert_called_once()
                self.assertIs(change.call_args.args[3], False)

    def test_cache_failure_cannot_confirm_a_pause_or_resume(self):
        from cpa_deck.managed.codex_quota_guard import exhausted

        now = int(time.time())
        rows = [dict(identity="one", autoPaused=True)]
        main = dict(key="rate_limit.primary_window", windowSeconds=604800, usedPercent=10)
        sample = dict(
            authIndex="one",
            refreshedAt=now,
            status="completed",
            quota=dict(subscription=dict(plan="pro"), quota=[main]),
        )
        older = dict(sample, refreshedAt=now - 1)
        for fields in (
            dict(ok=False),
            dict(success=False),
            dict(error="unconfirmed"),
            dict(http_status_code=429),
            dict(status=503),
            dict(status="503"),
        ):
            with (
                self.subTest(fields=fields),
                patch.object(
                    server, "post_json_with_cookies", return_value=dict(fields, items=[sample])
                ),
                self.assertRaises(ValueError),
            ):
                server.read_quota_cache_items(rows, None, "local")
            broken = dict(sample, **fields)
            for entries in ([older, broken], [sample, broken], [broken, sample]):
                data = server.summarize_quota_cache(rows, entries)
                self.assertFalse(data["windows"])
                self.assertIsNone(exhausted(data["accounts"][0], now))
        history = dict(sample, upstream_responses=[dict(status_code=429, body="previous")])
        data = server.summarize_quota_cache(rows, [older, history])
        self.assertFalse(exhausted(data["accounts"][0], now))
        self.assertNotIn("previous", str(data))

    def test_quota_cache_uses_the_latest_unambiguous_observation(self):
        from cpa_deck.managed.codex_quota_guard import exhausted

        now = int(time.time())
        row = dict(key="rate_limit.primary_window", windowSeconds=604800, usedPercent=100)
        old = dict(
            auth_index="one",
            refreshedAt=now - 0.9,
            status="completed",
            quota=dict(subscription={"plan": "pro"}, quota=[row]),
        )
        new = dict(
            old, refreshedAt=now - 0.1, quota=dict(old["quota"], quota=[dict(row, usedPercent=5)])
        )
        for entries in ([old, new], [new, old]):
            data = server.summarize_quota_cache([dict(identity="one")], entries)
            self.assertEqual(data["windows"][0]["remainingPct"], 95)
            self.assertFalse(exhausted(data["accounts"][0], now))
            conflicting = dict(old, refreshedAt=new["refreshedAt"])
            data = server.summarize_quota_cache(
                [dict(identity="one")], [*entries, conflicting, new]
            )
            self.assertEqual(data["windows"], [])
            self.assertEqual(data["capacity"]["unknownAccounts"], 1)
            self.assertIsNone(exhausted(data["accounts"][0], now))

    def test_conflicting_cache_samples_never_trigger_a_pause_or_resume(self):
        from cpa_deck.managed.codex_quota_guard import exhausted

        now = int(time.time())
        first = dict(
            key="rate_limit.primary_window", windowSeconds=604800, usedPercent=50, allowed=True
        )
        second = dict(first, usedPercent=100)
        for rows in ([first, second], [second, first]):
            cache = dict(
                auth_index="one",
                refreshedAt=now,
                status="completed",
                quota=dict(subscription={"plan": "pro"}, quota=rows),
            )
            data = server.summarize_quota_cache([dict(identity="one")], [cache])
            self.assertEqual(data["windows"], [])
            self.assertEqual(data["capacity"]["unknownAccounts"], 1)
            self.assertIsNone(exhausted(data["accounts"][0], now))

    def test_invalid_usage_is_unknown_and_only_legitimate_weekly_exhaustion_stops_pro(self):
        from cpa_deck.managed.codex_quota_guard import exhausted

        win = {
            "key": "rate_limit.primary_window",
            "windowSeconds": 604800,
            "allowed": True,
            "usedPct": 100,
        }
        account = {"plan": "pro", "status": "completed", "windows": [win]}
        self.assertTrue(exhausted(account, 10))
        for usage in (False, None, float("nan"), "100"):
            win["usedPct"] = usage
            self.assertIsNone(exhausted(account, 10))
        win.update(usedPct=100, resetAt=10)
        self.assertIsNone(exhausted(account, 10))
        win.update(usedPct=100, resetAt=11, windowSeconds=18000)
        self.assertIsNone(exhausted(account, 10))

    def test_public_model_labels_and_aliases_reject_sensitive_text(self):
        from cpa_deck.managed.projection import publishable_label

        hidden = [
            "member@example.com",
            "https://example.com",
            "192.0.2.8",
            "sk-test",
            "A\nB",
            "model?token=example",
            "Bearer example",
            "f" * 48,
            "a" * 140,
        ]
        for value in hidden:
            self.assertFalse(publishable_label(value, 128))
        models = [
            dict(model=name, available=True) for name in [*hidden, "vendor/model-v1:fast", None]
        ]
        result = server.public_stack_status(
            dict(id="8317", keyUsage=dict(available=True, modelsAvailable=True, modelUsage=models))
        )
        self.assertEqual([m["model"] for m in result["modelUsage"]], ["vendor/model-v1:fast", None])

    def test_keeper_reply_has_a_memory_bound(self):
        from unittest.mock import MagicMock

        request = MagicMock()
        read = request.open.return_value.__enter__.return_value.read
        read.side_effect = lambda size: b"x" * size
        with self.assertRaisesRegex(RuntimeError, "response too large"):
            server.post_json_with_cookies(request, "http://127.0.0.1/")
        read.assert_called_once_with(8 * 1024 * 1024 + 1)

    def test_public_ranking_groups_verified_links_in_this_pool(self):
        from cpa_deck.managed import member_identity as identity

        meta = {"8317": {}, "8402": {}}
        keys = ["first", "second", "third", "copy", "other", "revoked", "missing", "deleted"]
        for key in keys:
            if key == "copy":
                meta["8317"][server.key_id(key)] = meta["8317"][server.key_id("first")].copy()
                continue
            member = identity.selection(
                meta, mode="new", alias_value=key, fullname_value="Example " + key
            )
            if key != "missing":
                identity.install(meta, member)
            note = identity.key_fields(member)
            if key == "deleted":
                note["deletedAt"] = 1
            meta["8402" if key == "other" else "8317"][server.key_id(key)] = note
        stats = {k: {"requests_24h": 1, "requests_72h": 1} for k in keys}
        stats["third"]["requests_24h"] = 0
        snapshot = deepcopy(meta)
        for active in (None, set(keys) - {"revoked"}):
            group = server.summarize_key_usage_stats(
                {}, stats, active, "8317", meta, {24: "a", 72: "b"}
            )
            result = server.public_usage_rankings(group, "spruce", True)
            self.assertEqual(len(result["keyUsage24h"]), 3 if active else 0)
            self.assertEqual(len(result["keyUsage72h"]), 4 if active else 0)
            if active:
                self.assertEqual(result["keyUsage24h"][0]["usage24h"]["requests"], 2)
                self.assertEqual(sum(r.get("history") == "only" for r in result["keyUsage24h"]), 1)
            self.assertEqual(group["usage72h"]["requests"], len(keys))
        self.assertEqual(meta, snapshot)

    def test_public_equal_size_windows_do_not_need_a_second_sort(self):
        day = [dict(label=f"#{i}", usage24h={"requests": i}) for i in range(1, 65)]
        longer = [dict(label=f"#{i}", usage72h={"requests": i}) for i in range(1, 65)]
        stack = dict(keyUsage=day, keyUsage24h=deepcopy(day), keyUsage72h=longer)
        with patch("cpa_deck.managed.rankings.sorted", create=True) as resort:
            server.compact_status_rankings(dict(public=True, stacks=[stack]))
            resort.assert_not_called()
        self.assertEqual(stack, dict(keyUsage=day, keyUsage72h=longer))
        stack["keyUsage24h"] = list(reversed(day))
        server.compact_status_rankings(dict(public=True, stacks=[stack]))
        self.assertNotIn("keyUsage24h", stack)
        self.assertIs(stack["keyUsage72h"], longer)

    def test_public_rankings_do_not_carry_hidden_periods_or_aliases(self):
        value = dict(
            items=[
                dict(
                    active=True,
                    memberId=f"member-{n:032x}",
                    alias=f"hidden-{n}",
                    usage24h={"requests": int(n < 2), "totalTokens": 10},
                    usage72h={"requests": n + 1, "totalTokens": 100},
                )
                for n in range(3)
            ]
        )
        result = server.public_usage_rankings(value, "spruce", True)
        self.assertEqual(len(result["keyUsage24h"]), 2)
        self.assertEqual(len(result["keyUsage72h"]), 3)
        self.assertNotIn("hidden", str(result))
        self.assertNotIn("member-", str(result))
        self.assertNotIn("usage24h", str(result["keyUsage72h"]))
        server.compact_status_rankings(dict(public=True, stacks=[result]))
        self.assertIn("keyUsage72h", result)
        self.assertNotIn("keyUsage24h", result)


class MemberConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.a = server.limit_cfg("8317")
        self.b = server.limit_cfg("8402")
        self.key = secrets.token_hex(22)
        self.kid = server.key_id(self.key)
        self.member = server.member_identity.selection(
            {}, mode="new", alias_value="alpha", fullname_value="Example Member"
        )
        self.mid = self.member["memberId"]
        self.note = server.member_identity.key_fields(self.member)
        self.meta = {
            "_members": {self.mid: self.member},
            self.a["id"]: {self.kid: dict(self.note)},
            self.b["id"]: {self.kid: dict(self.note)},
        }
        for item in (
            patch.object(server, "load_key_meta", return_value=self.meta),
            patch.object(server, "invalidate_status_cache"),
            patch.object(server, "emit_event"),
        ):
            self.enterContext(item)
        self.save = self.enterContext(patch.object(server, "save_key_meta"))
        self.scope = server.billing_scope(self.key)
        self.snapshot = {
            "records": {self.scope: dict(scope=self.scope, in_config=True, concurrency_limit=0)},
            "plans": {},
        }

    def test_names_are_unique_per_pool_and_old_duplicates_are_never_coalesced(self):
        identity = server.member_identity
        pid = self.a["id"]
        self.meta[self.b["id"]].clear()
        for short, full in (("  ＡLPHA ", "Example B"), ("beta", "EXAMPLE  MEMBER")):
            choice = dict(mode="new", alias_value=short, fullname_value=full)
            with self.assertRaises(identity.NameConflict):
                identity.selection(self.meta, pool_id=pid, **choice)
            other = identity.selection(self.meta, pool_id=self.b["id"], **choice)
            self.assertNotEqual(other["memberId"], self.mid)
        b = identity.selection(
            self.meta, mode="new", alias_value="alpha-2", fullname_value="Example Member 2"
        )
        identity.install(self.meta, b)
        self.meta[pid]["second"] = identity.key_fields(b)
        with self.assertRaises(identity.NameConflict):
            server.prepare_member_edit(self.mid, "alpha-2", "Different")
        with self.assertRaises(identity.NameConflict):
            server.prepare_member_edit(self.mid, "Gamma", "Example Member 2")
        self.save.assert_not_called()

    def test_pool_projection_does_not_relabel_another_pools_receipt(self):
        for status, code in (("succeeded", 200), ("conflict", 409)):
            reply = dict(
                pool=self.a["id"],
                requestId="sample-operation",
                keyId=self.kid,
                operationStatus=status,
                ok=code == 200,
            )
            other = server.pool_response_payload(reply, code, self.b)
            self.assertEqual(other, {"ok": False, "unconfirmed": True})
            local = server.pool_response_payload(reply, code, self.a)
            for name in reply:
                self.assertEqual(local[name], reply[name])
            for reason in ("pool-held", "unexpected"):
                mixed = dict(reply, code=reason)
                if code == 409:
                    mixed["error"] = "conflict"
                projected = server.pool_response_payload(mixed, code, self.a)
                self.assertEqual(projected, {"ok": False, "unconfirmed": True})

    def test_hold_and_retained_revision_are_private_and_local_to_the_pool(self):
        pid = self.a["id"]
        identity = server.member_identity
        self.meta["_limitOperations"] = {"private": dict(pool=pid, status="reconcile_required")}
        before = server.directory_status(self.meta, pid)
        self.assertEqual(before, {"writePending": True})
        identity.retired(self.meta, pid, self.kid, server.billing_usage.history_id(self.scope), 100)
        held = server.directory_status(self.meta, pid)
        self.assertRegex(held["retainedRevision"], "^[0-9a-f]{64}$")
        self.assertEqual(server.directory_status(self.meta, self.b["id"]), {"writePending": False})
        stack = dict(id=pid, **held)
        private = server.pool_business_stack(stack, self.a)
        for field, value in held.items():
            self.assertEqual(private[field], value)
            self.assertNotIn(field, server.public_stack_status(stack))
        limits = server.key_limits_payload(self.a, [], None)
        self.assertTrue(server.pool_response_payload(limits, 200, self.a)["writePending"])
        self.assertNotIn("writePending", server.pool_response_payload(limits, 200, self.b))
        self.member["version"] += 1
        self.assertNotEqual(server.directory_status(self.meta, pid), held)
        identity.seen(self.meta, pid, self.mid)
        self.assertEqual(server.directory_status(self.meta, pid), before)

    def test_idle_members_rejoin_expire_and_leave_without_cross_pool_deletion(self):
        identity = server.member_identity
        pid = self.a["id"]
        hid = server.billing_usage.history_id(self.scope)
        identity.retired(self.meta, pid, self.kid, hid, 100)
        snapshot = deepcopy(self.meta)
        row = server.member_directory(pid)[0]
        self.assertEqual(row["inactiveSince"], 100)
        self.assertFalse(row["canEditMember"])
        self.assertNotIn("inactiveSince", server.member_directory(self.b["id"])[0])
        self.assertFalse(identity.reconcile(self.meta, pid, set(), 99 + identity.RETENTION))
        self.assertEqual(snapshot, self.meta)
        identity.seen(self.meta, pid, self.mid)
        self.meta[pid]["new"] = self.note.copy()
        self.assertFalse(identity.reconcile(self.meta, pid, {"new"}, 101 + identity.RETENTION))
        self.assertNotIn("inactiveSince", server.member_directory(pid)[0])
        epoch = 105 + identity.RETENTION
        # An out-of-band change is timed from the first confirmed observation.
        self.assertTrue(identity.reconcile(self.meta, pid, set(), epoch))
        self.assertTrue(identity.reconcile(self.meta, pid, set(), epoch + identity.RETENTION))
        self.assertEqual(server.member_directory(pid), [])
        self.assertTrue(server.member_directory(self.b["id"])[0]["canEditMember"])
        self.assertIn(self.mid, self.meta["_members"])
        self.assertEqual(self.meta[pid][self.kid]["alias"], "alpha")

    def test_retention_expires_a_cohort_without_rescanning_other_pools_per_member(self):
        identity = server.member_identity
        mids = [f"member-{i:032x}" for i in range(80)]
        now = 100 + identity.RETENTION
        meta = {
            "_members": {
                mid: dict(memberId=mid, alias=f"a{i}", fullname=f"Person {i}", version=1)
                for i, mid in enumerate(mids)
            },
            "_idleMembers": {
                "a": dict.fromkeys(mids, 100),
                "idle": {mids[1]: 101},
            },
            "a": {str(i): dict(memberId=mid, deletedAt=100) for i, mid in enumerate(mids)},
            "paused": {"other": {"memberId": mids[0]}},
        }
        meta["a"]["new"] = {"memberId": mids[2]}
        meta["a"]["recent"] = dict(memberId=mids[3], deletedAt=101)
        meta["a"]["older"] = dict(memberId=mids[4], deletedAt=99, alias="history")
        with patch.object(identity, "linked_ids", wraps=identity.linked_ids) as scan:
            self.assertTrue(identity.reconcile(meta, "a", {"new"}, now))
            self.assertCountEqual(
                [call.args[1] for call in scan.call_args_list], ["paused", "idle"]
            )
        self.assertEqual(set(meta["_members"]), set(mids[:4]))
        self.assertEqual(meta["_idleMembers"], {"a": {mids[3]: 100}, "idle": {mids[1]: 101}})
        self.assertEqual(meta["a"]["older"]["alias"], "history")
        for note in meta["a"].values():
            expected = None if note["memberId"] in mids[2:4] else now
            self.assertEqual(note.get("removedAt"), expected)
        self.assertFalse(identity.reconcile(meta, "a", {"new"}, now))
        self.assertTrue(identity.reconcile(meta, "a", {"new"}, now + 1))
        self.assertEqual(set(meta["_members"]), set(mids[:3]))

    def test_member_removal_requires_current_grant_and_verified_absence(self):
        pid = self.a["id"]
        identity = server.member_identity
        hid = server.billing_usage.history_id(self.scope)
        identity.retired(self.meta, pid, self.kid, hid, 100)
        data = dict(
            pool=pid,
            requestId="remove-sample",
            memberId=self.mid,
            expectedVersion=1,
            inactiveSince=100,
        )
        with (
            patch.object(server, "read_api_keys", return_value=[]),
            patch.object(
                server, "cpa_api_key_snapshot", return_value=([self.key], "strong")
            ) as cpa,
        ):
            self.assertEqual(server.remove_pool_member(self.a, data, lambda: True)[0], 409)
            cpa.return_value = [], "strong"
            self.assertEqual(
                server.remove_pool_member(self.a, dict(data, inactiveSince=99), lambda: True)[0],
                409,
            )
            before = deepcopy(self.meta)
            with patch.object(
                server, "load_key_meta", side_effect=lambda **kw: deepcopy(self.meta)
            ):
                with self.assertRaises(PermissionError):
                    server.remove_pool_member(self.a, data, iter([True, False]).__next__)
            self.assertEqual(self.meta, before)
            self.save.assert_not_called()
            self.assertEqual(server.remove_pool_member(self.a, data, lambda: True)[0], 200)
            self.assertEqual(server.remove_pool_member(self.a, data, lambda: True)[0], 409)
            self.save.assert_called_once()
        self.assertEqual(server.member_directory(pid), [])
        self.assertEqual(len(server.member_directory(self.b["id"])), 1)
        group = server.summarize_key_usage_stats(
            {hid: {"archivedKeyId": self.kid}},
            {hid: {"requests_24h": 1, "requests_72h": 1}},
            [],
            pid,
            self.meta,
            {24: 0, 72: 0},
        )
        with patch.object(server, "PUBLIC", ranking=True, aliases=True, minimum=99):
            chart = server.public_usage_rankings(group, "spruce", True)
        self.assertEqual(chart["keyUsage24h"][0]["label"], "ALPHA")
        self.assertEqual(chart["keyUsage24h"][0]["history"], "only")
        for forbidden in (self.kid, self.key, self.mid, hid, self.note["fullname"]):
            self.assertNotIn(forbidden, str(chart))

    def test_key_lookup_requires_a_live_relationship_with_a_known_member(self):
        pool = self.a["id"]
        with patch.object(server, "cpa_api_keys", return_value=[self.key]) as read:
            self.assertTrue(server.member_key_matches(pool, self.kid, self.mid))
            self.assertEqual(server.member_key_ids(pool, self.mid), {self.kid})
            self.assertFalse(server.member_key_matches(pool, "unknown", None))
            self.meta[pool][self.kid]["deletedAt"] = 1
            self.assertFalse(server.member_key_matches(pool, self.kid, self.mid))
            self.assertEqual(server.member_key_ids(pool, self.mid), set())
            self.meta[pool][self.kid].pop("deletedAt")
            self.meta["_members"].clear()
            self.assertFalse(server.member_key_matches(pool, self.kid, self.mid))
            self.assertEqual(server.member_key_ids(pool, self.mid), set())
            read.reset_mock()
            self.assertFalse(server.member_key_matches("missing", self.kid, self.mid))
            self.assertEqual(server.member_key_ids("missing", self.mid), set())
            read.assert_not_called()

    def test_member_reads_and_writes_reject_the_same_stale_profiles(self):
        pool = self.a["id"]
        self.meta[self.b["id"]].clear()
        payload = dict(
            memberMode="existing", memberId=self.mid, alias="alpha", fullname="Example Member"
        )
        before = self.limit()["version"]
        for bad in (
            None,
            dict(self.member, deletedAt=5),
            dict(self.member, memberId="member-" + "f" * 32),
            dict(self.member, version=True),
            dict(self.member, version=0),
            dict(self.member, fullname=None),
        ):
            with self.subTest(profile=bad), patch.object(server, "cpa_api_keys") as read:
                self.meta["_members"] = {} if bad is None else {self.mid: bad}
                previous = deepcopy(self.meta)
                self.assertFalse(server.member_key_matches(pool, self.kid, self.mid))
                self.assertEqual(server.member_key_ids(pool, self.mid), set())
                read.assert_not_called()
                row = server.key_directory_for_stack(self.a, [self.key], {}, self.meta)[0]
                for field in ("memberId", "alias", "fullname", "memberVersion"):
                    self.assertIsNone(row[field])
                self.assertNotEqual(self.limit()["version"], before)
                for scope in (pool, None):
                    self.assertEqual(server.member_directory(scope), [])
                    with self.assertRaises(ValueError):
                        server.prepare_member_identity(payload, pool, scope)
                    with self.assertRaises(ValueError):
                        server.prepare_member_edit(self.mid, "beta", "Example Member", scope)
                self.assertEqual(self.meta, previous)
        self.save.assert_not_called()

    def test_reappearing_key_does_not_revive_its_prior_member(self):
        pool = self.a["id"]
        stored = self.meta[pool][self.kid]
        stored.update(memberVersion=1, deletedAt=1)
        original = deepcopy(self.meta)
        from cpa_deck.managed.rankings import summarize_key_usage_stats

        def summary(active):
            return summarize_key_usage_stats(
                {}, {self.key: {"requests_72h": 1}}, active, pool, self.meta, {24: 0, 72: 0}
            )["items"][0]

        row = server.key_directory_for_stack(self.a, [self.key], {}, self.meta)[0]
        self.assertEqual(server.member_directory(pool), [])
        self.assertIsNone(row["memberId"])
        self.assertIsNone(row["memberVersion"])
        self.assertFalse(row["note"])
        self.assertEqual(row["label"], server.mask_key(self.key))
        self.assertEqual(summary([self.key])["label"], row["label"])
        self.assertEqual(summary([])["label"], "ALPHA")
        self.assertEqual(self.meta, original)
        for markers in ({}, {"memberId": None, "memberVersion": None}):
            self.meta[pool][self.kid] = {"identity": "Legacy", "note": "Old label", **markers}
            row = server.key_directory_for_stack(self.a, [self.key], {}, self.meta)[0]
            self.assertEqual((row["label"], row["note"]), ("Legacy", "Old label"))
            self.assertIsNone(row["memberId"])
        self.save.assert_not_called()

    def test_scoped_member_edit_checks_only_the_target_and_its_links(self):
        pool = self.a["id"]
        self.meta[self.b["id"]].clear()
        with patch.object(server, "member_directory", side_effect=AssertionError):
            edit = server.prepare_member_edit(self.mid, "beta", "Example Member", pool)
            self.assertEqual(edit["after"]["version"], 2)
            for scope in (self.b["id"], "missing"):
                with self.assertRaises(ValueError):
                    server.prepare_member_edit(self.mid, "beta", "Example Member", scope)
        self.save.assert_not_called()

    def test_cached_reset_count_is_a_nonnegative_count_and_never_a_boolean(self):
        for value, count in [(0, 0), (2, 2), ("4", 4), ("0", 0), (4.0, 4)]:
            self.assertEqual(
                server.quota_reset_credit_count(dict(rateLimitResetCreditsAvailableCount=value)),
                count,
            )
        for value in (None, True, False, -1, 0.5, "-2", "2.5", "unknown", {}, 1001):
            with self.subTest(value=value):
                row = dict(rateLimitResetCreditsAvailableCount=value)
                self.assertIsNone(server.quota_reset_credit_count(row))

    def change_name(self, value):
        server.commit_member_edit(server.prepare_member_edit(self.mid, value, "Example Member"))

    def limit(self):
        return server.key_limit_row(self.a, self.key, self.meta, self.snapshot)

    def test_paused_relationship_is_still_shared_but_not_visible_in_active_pool(self):
        other = server.member_identity.selection(
            {}, mode="new", alias_value="birch", fullname_value="Other Member"
        )
        server.member_identity.install(self.meta, other)
        parked = self.meta[self.b["id"]]
        parked["paused"] = server.member_identity.key_fields(other)
        parked["old"] = dict(self.note, deletedAt=1)
        data = deepcopy(server.peer_policy.REGISTRY)
        for row in data["pools"]:
            if str(row["port"]) == self.b["id"]:
                row["enabled"] = False
        with (
            patch.object(server.peer_policy, "REGISTRY", data),
            patch.object(server.peer_policy, "POOLS", server.peer_policy.active_directory(data)),
            patch.object(server, "CLIPROXY_STACKS", [self.a]),
        ):
            visible = server.member_directory(self.a["id"])
            self.assertEqual([r["memberId"] for r in visible], [self.mid])
            self.assertFalse(visible[0]["canEditMember"])
            self.assertEqual(server.member_directory(self.b["id"]), [])
            self.assertEqual([r["memberId"] for r in server.member_directory()], [self.mid])
            with self.assertRaises(ValueError):
                server.prepare_member_edit(self.mid, "beta", "Example Member", self.a["id"])
            self.save.assert_not_called()
            with self.assertRaises(ValueError):
                self.change_name("beta")
            self.assertEqual(parked[self.kid]["alias"], "alpha")
            self.assertEqual(parked["old"]["alias"], "alpha")
        self.assertEqual(self.meta[self.a["id"]][self.kid]["alias"], "alpha")
        self.assertFalse(server.member_directory(self.a["id"])[0]["canEditMember"])
        parked[self.kid]["deletedAt"] = 2
        self.assertTrue(server.member_directory(self.a["id"])[0]["canEditMember"])

    def test_previously_stale_notes_project_live_identity_without_rewriting_history(self):
        self.meta[self.b["id"]].clear()
        self.change_name("beta")
        self.meta[self.a["id"]][self.kid] = dict(self.note)
        before = deepcopy(self.meta)
        row = server.key_directory_for_stack(self.a, [self.key], {}, self.meta)[0]
        self.assertEqual((row["label"], row["alias"], row["memberVersion"]), ("BETA", "beta", 2))
        self.assertEqual(self.limit()["label"], "BETA")
        from cpa_deck.managed.rankings import summarize_key_usage_stats

        def ranking(keys):
            return summarize_key_usage_stats(
                {}, {self.key: {"requests_72h": 1}}, keys, self.a["id"], self.meta, {24: 0, 72: 0}
            )["items"][0]

        self.assertEqual(ranking([self.key])["label"], "BETA")
        self.assertEqual(ranking([])["label"], "ALPHA")
        self.assertEqual(before, self.meta)

    def test_limits_bind_only_target_member_revision_and_preserve_committed_receipts(self):
        self.meta[self.b["id"]].clear()
        original = self.limit()["version"]
        other = server.member_identity.selection(
            {}, mode="new", alias_value="alpha", fullname_value="Example Member"
        )
        # Simulate a pre-existing duplicate rather than creating it with the modern writer.
        self.meta["_members"][other["memberId"]] = other
        self.snapshot["records"][self.scope]["requests"] = 10
        self.assertEqual(self.limit()["version"], original)
        note = self.meta[self.a["id"]][self.kid]
        note["memberId"] = other["memberId"]
        self.assertNotEqual(self.limit()["version"], original)
        note["memberId"] = self.mid
        self.meta["_members"].pop(other["memberId"])
        with (
            patch.object(server, "cpa_api_keys", return_value=[self.key]),
            patch.object(server, "read_api_keys", return_value=[self.key]),
            patch.object(server, "billing_snapshot", return_value=self.snapshot),
            patch.object(server, "billing_request") as send,
        ):
            for name in ("beta", "alpha"):
                self.change_name(name)
                self.save.reset_mock()
                for policy in (dict(concurrency=3), dict(enabled=True, amount="2", period="daily")):
                    with self.assertRaises(server.KeyOperationError) as rejected:
                        server.mutate_key_limit(
                            self.a["id"], self.kid, policy, original, "sample-stale-123"
                        )
                    self.assertEqual(rejected.exception.status, "conflict")
                self.save.assert_not_called()
                send.assert_not_called()

            def update(*args):
                self.snapshot["records"][self.scope]["concurrency_limit"] = 3

            send.side_effect = update
            params = (
                self.a["id"],
                self.kid,
                {"concurrency": 3},
                self.limit()["version"],
                "sample-new-123",
            )
            self.assertEqual(server.mutate_key_limit(*params)["operationStatus"], "succeeded")
            self.change_name("cedar")
            self.assertTrue(server.mutate_key_limit(*params)["replayed"])
            send.assert_called_once()


class QuotaSchedulerTests(unittest.TestCase):
    def test_reenabled_pool_stops_an_in_progress_credential_sequence(self):
        pool = server.stack_by_id("8317")
        state = {}
        replacement = {}
        target = {"auth_index": "sample"}

        def change_during_prepare(cfg, accounts, request, epoch):
            request("list", target)
            server.QUOTA_REFRESH_STATE[pool["id"]] = replacement
            # A successful read must not authorize the next operation on a new run.
            request("status", {**target, "disabled": True})

        with (
            patch.object(server, "QUOTA_REFRESH_STATE", {pool["id"]: state}),
            patch.object(server, "quota_codex_accounts", return_value=[{"identity": "sample"}]),
            patch.object(server.quota_guard, "prepare", side_effect=change_during_prepare),
            patch.object(server, "codex_credential_request") as send,
            patch.object(server, "usage_keeper_session") as login,
        ):
            with self.assertRaisesRegex(RuntimeError, "superseded"):
                server.perform_quota_refresh(pool, expected_state=state)
            send.assert_called_once_with(pool, "list", target)
            login.assert_not_called()
            self.assertEqual(replacement, {})

    def test_failed_header_scan_does_not_prevent_the_other_pool_refreshing(self):
        from types import SimpleNamespace

        first, second = server.CLIPROXY_STACKS
        with (
            patch.object(server, "QUOTA_REFRESH_STATE", {}),
            patch.object(server, "QUOTA_REFRESH_ENABLED", True),
            patch.object(server, "F", SimpleNamespace(quota_guard=True)),
            patch.object(server, "time") as clock,
            patch.object(server, "emit_event"),
            patch.object(server, "invalidate_status_cache"),
            patch.object(server.quota_guard, "header_hit", side_effect=[OSError(), True]),
            patch.object(server.quota_guard, "policy", return_value={"enabled": True}),
            patch.object(server, "start_quota_refresh") as launch,
        ):
            clock.time.return_value = 1000
            clock.sleep.side_effect = StopIteration
            a, b = (server.quota_state_for(p["id"]) for p in (first, second))
            for state in (a, b):
                state.update(lastAttemptAt=970, nextRefreshAt=1100)
            with self.assertRaises(StopIteration):
                server.quota_scheduler_loop()
            launch.assert_called_once_with(second, "quota-header", expected_state=b)
            self.assertEqual(a["retryMode"], "backoff")
            self.assertEqual(b["failureCount"], 0)

    def test_scheduler_allows_retry_after_thread_start_failure(self):
        with (
            patch.object(server, "QUOTA_SCHEDULER_STARTED", False),
            patch.object(server, "threading") as threads,
        ):
            start = threads.Thread.return_value.start
            start.side_effect = [RuntimeError("thread unavailable"), None]
            with self.assertRaises(RuntimeError):
                server.start_quota_scheduler()
            self.assertFalse(server.QUOTA_SCHEDULER_STARTED)
            server.start_quota_scheduler()
            server.start_quota_scheduler()
            self.assertTrue(server.QUOTA_SCHEDULER_STARTED)
            self.assertEqual(start.call_count, 2)


class ServiceActionTests(unittest.TestCase):
    def setUp(self):
        from cpa_deck.managed import maintenance

        self.enterContext(
            patch.object(server, "ACTION_DEFS", {"demo": dict(title="Demo", cmd=["example"])})
        )
        self.enterContext(patch.object(server, "ACTION_STATE", dict(running=False)))
        self.enterContext(patch.object(server, "ACTION_HISTORY", []))
        self.enterContext(patch.object(server, "invalidate_status_cache"))
        self.enterContext(patch.object(server, "emit_event"))
        self.owner = self.enterContext(patch.object(maintenance, "allowed", return_value=True))
        self.worker = self.enterContext(patch.object(server.threading, "Thread"))
        self.command = self.enterContext(patch.object(server.subprocess, "run"))
        token = server.request_actor.set("demo-owner")
        self.addCleanup(server.request_actor.reset, token)

    def post(self, action):
        handler = object.__new__(server.LegacyHandler)
        handler.path = "/ops-api/action"
        handler._access_role = lambda: "full-admin"
        handler._read_json_body = lambda: {"action": action}
        received = []
        handler._send = lambda status, body: received.append((status, body))
        handler.do_POST()
        self.assertEqual(len(received), 1)
        return received[0]

    def test_failed_thread_start_releases_busy_flag_and_allows_retry(self):
        self.worker.return_value.start.side_effect = RuntimeError("synthetic")
        status, body = self.post("demo")
        self.assertEqual(status, 503)
        self.assertFalse(body["repair"]["running"])
        self.assertFalse(body["repair"]["history"][-1]["ok"])
        self.assertNotIn("synthetic", str(body))
        self.command.assert_not_called()
        self.worker.return_value.start.side_effect = None
        self.command.return_value.returncode = 0
        self.command.return_value.stdout = "done"
        self.command.return_value.stderr = ""
        self.assertEqual(self.post("demo")[0], 200)
        self.assertEqual(self.post("demo")[0], 409)
        self.worker.call_args.kwargs["target"]()
        self.command.assert_called_once()
        self.assertTrue(server.snapshot_action_state()["ok"])

    def test_owner_rechecked_before_starting_a_queued_command(self):
        self.assertEqual(self.post("demo")[0], 200)
        self.owner.return_value = False
        self.worker.call_args.kwargs["target"]()
        self.command.assert_not_called()
        self.owner.assert_called_with("demo-owner")
        state = server.snapshot_action_state()
        self.assertFalse(state["running"])
        self.assertFalse(state["ok"])

    def test_malformed_action_is_rejected_before_queueing(self):
        for action in ([], {}, None, False, "missing"):
            with self.subTest(action=action):
                self.assertEqual(self.post(action)[0], 400)
        self.worker.assert_not_called()


class RecoveryTests(unittest.TestCase):
    def test_reactivating_a_budget_starts_a_rolling_window(self):
        pool = server.limit_cfg("8317")
        key = secrets.token_hex(22)
        scope = server.billing_scope(key)
        plan_id = server.billing_plan_id(pool, scope)
        anchor = "2026-01-01T00:00:00Z"
        window = dict(id="week", period_seconds=604800, amount=1)

        def snapshot(amount, enabled, fixed):
            win = dict(window, amount=amount)
            if fixed:
                win["cycle_anchor_at"] = anchor
            record = dict(scope=scope, in_config=True, concurrency_limit=3)
            if enabled:
                balance = dict(
                    metric="amount", currency="USD", limit=amount, used=0, remaining=amount
                )
                record.update(plan_id=plan_id, windows=[dict(id="week", dimensions=[balance])])
            return dict(
                records={scope: record}, plans={plan_id: dict(currency="USD", windows=[win])}
            )

        for active in (False, True):
            before = snapshot(1, active, True)
            after = snapshot(2, True, active)
            row = server.key_limit_row(pool, key, {}, before)
            with (
                self.subTest(active=active),
                patch.object(server, "load_key_meta", return_value={}),
                patch.object(server, "save_key_meta"),
                patch.object(server, "cpa_api_keys", return_value=[key]),
                patch.object(server, "read_api_keys", return_value=[key]),
                patch.object(server, "billing_snapshot", side_effect=[before, before, after]),
                patch.object(server, "billing_request") as write,
                patch.object(server, "emit_event"),
                patch.object(server, "invalidate_status_cache"),
            ):
                result = server.mutate_key_limit(
                    pool["id"],
                    row["keyId"],
                    dict(enabled=True, amount="2.00", period="weekly"),
                    row["version"],
                    "demo-week-1234",
                )
                self.assertEqual(result["operationStatus"], "succeeded")
                self.assertEqual(write.call_count, 1)
                submitted = write.call_args.args[3]["windows"][0]
                self.assertEqual(submitted["id"], "week")
                self.assertEqual(submitted.get("cycle_anchor_at"), anchor if active else None)

    def test_shared_usage_does_not_invalidate_a_concurrency_edit_but_settings_do(self):
        pool = server.limit_cfg("8317")
        key = secrets.token_hex(22)
        scope = server.billing_scope(key)
        plan = dict(id="shared", shared_quota=True, name="group", quota=dict(used=1))
        record = dict(scope=scope, in_config=True, plan_id="shared")
        snapshot = dict(records={scope: record}, plans={"shared": plan})
        version = server.limit_version(pool, key, snapshot, {})
        plan["quota"]["used"] += 1
        self.assertEqual(server.limit_version(pool, key, snapshot, {}), version)
        plan["name"] = "other"
        self.assertNotEqual(server.limit_version(pool, key, snapshot, {}), version)
        self.assertEqual(plan["quota"]["used"], 2)

    def test_indexed_limit_list_matches_individual_reads_including_shared_plans(self):
        pool = server.limit_cfg("8317")
        keys = [secrets.token_hex(22) for _ in range(5)]
        scopes = [server.billing_scope(k) for k in keys]
        records = {s: dict(scope=s, in_config=True) for s in reversed(scopes)}
        records[scopes[1]]["plan_id"] = server.billing_plan_id(pool, scopes[1])
        records[scopes[2]]["plan_id"] = server.billing_plan_id(pool, scopes[2])
        records[scopes[3]]["plan_id"] = records[scopes[2]]["plan_id"]
        snapshot = dict(records=records, plans={})
        expected = [server.key_limit_row(pool, k, {}, snapshot) for k in keys]
        with (
            patch.object(server, "load_key_meta", return_value={}),
            patch.object(server, "plan_members", wraps=server.plan_members) as index,
        ):
            result = server.key_limits_payload(pool, keys, snapshot)
            self.assertEqual(index.call_count, 1)
        self.assertEqual(result["keys"], expected)
        self.assertEqual(
            [r["state"] for r in expected],
            ["unlimited", "unavailable", "unmanaged", "unmanaged", "unlimited"],
        )
        self.assertNotIn("_bindings", snapshot)

    def test_unsynced_key_is_not_unlimited_and_first_budget_still_works(self):
        pool = server.limit_cfg("8317")
        key = secrets.token_hex(22)
        scope = server.billing_scope(key)
        empty = dict(records={}, plans={})
        new = server.key_limit_row(pool, key, {}, empty)
        self.assertEqual(server.pool_limit_row(new)["state"], "syncing")
        self.assertIsNone(new["policy"]["enabled"])
        self.assertIsNone(new["concurrencyLimit"])
        self.assertTrue(new["version"])
        record = dict(scope=scope, in_config=False)
        missing = server.key_limit_row(pool, key, {}, dict(records={scope: record}, plans={}))
        self.assertEqual(missing["state"], "syncing")
        self.assertIsNone(missing["version"])
        record["in_config"] = True
        ready = dict(records={scope: record}, plans={})
        row = server.key_limit_row(pool, key, {}, ready)
        self.assertEqual(row["state"], "unlimited")
        self.assertEqual(row["version"], new["version"])
        plan_id = server.billing_plan_id(pool, scope)
        plan = dict(currency="USD", windows=[dict(id="daily", period_seconds=86400, amount=1.25)])
        balance = dict(metric="amount", currency="USD", limit=1.25, used=1.24999, remaining=0.00001)
        record = dict(record, plan_id=plan_id, windows=[dict(id="daily", dimensions=[balance])])
        after = dict(records={scope: record}, plans={plan_id: plan})
        with (
            patch.object(server, "load_key_meta", return_value={}),
            patch.object(server, "save_key_meta"),
            patch.object(server, "cpa_api_keys", return_value=[key]),
            patch.object(server, "read_api_keys", return_value=[key]),
            patch.object(server, "billing_snapshot", side_effect=[empty, ready, after]),
            patch.object(server, "billing_request") as write,
            patch.object(server, "emit_event"),
            patch.object(server, "invalidate_status_cache"),
        ):
            result = server.mutate_key_limit(
                pool["id"],
                new["keyId"],
                dict(enabled=True, amount="1.25", period="daily"),
                new["version"],
                "demo-budget-1234",
            )
            self.assertEqual(
                [call.args[2] for call in write.call_args_list], ["/keys/sync", "/plans"]
            )
        row = server.pool_limit_row(result["keys"][0])
        self.assertEqual(row["state"], "active")
        self.assertEqual(row["usage"]["remaining"], "0.00001")

    def test_strict_preflight_and_recoverable_diagnostics(self):
        from cpa_deck.managed import preflight, ops_runtime

        with ops_runtime.db() as db:
            db.execute(
                "insert into jobs values (?,?,?,?,?,?,?)",
                ("demo", "example", "8317", "running", 1, 1, "{}"),
            )
        try:
            with patch.object(preflight, "trusted"):
                with self.assertRaisesRegex(ValueError, "outstanding diagnostics"):
                    preflight.check_database(ops_runtime.DB_PATH)
                preflight.check_database(ops_runtime.DB_PATH, startup=True)
            with patch.object(ops_runtime, "_ready_path", None), ops_runtime.db() as db:
                self.assertEqual(
                    db.execute("select status from jobs where id='demo'").fetchone()[0],
                    "interrupted",
                )
        finally:
            with ops_runtime.db() as db:
                db.execute("delete from jobs where id='demo'")

    def test_pending_key_or_limit_keeps_other_pool_writable(self):
        for name in ["_operations", "_limitOperations"]:
            meta = {name: {"sample": {"status": "reconcile_required", "pool": "8317"}}}
            self.assertTrue(server.pending_key_write(meta, "8317"))
            self.assertFalse(server.pending_key_write(meta, "8402"))
            with (
                patch.object(server, "load_key_meta", return_value=meta),
                patch.object(server, "cpa_api_keys") as read,
            ):
                with self.assertRaises(server.KeyOperationError) as issue:
                    server.mutate_api_key("create", "8317", "Example", request_id="demo-1234")
                with self.assertRaises(server.KeyOperationError) as limit:
                    server.mutate_key_limit(
                        "8317", "a" * 18, {"concurrency": 2}, "b" * 64, "demo-1234"
                    )
                for err in (issue.exception, limit.exception):
                    self.assertEqual(err.status, "failed")
                    result = server.pool_response_payload(
                        err.payload(), 409, server.limit_cfg("8317")
                    )
                    self.assertEqual(result["code"], "pool-held")
                    self.assertEqual(result["operationStatus"], "failed")
                    self.assertNotIn("sample", str(result))
                read.assert_not_called()

    def test_credential_lock_and_transient_throttle_are_service_and_pool_scoped(self):
        from urllib.error import HTTPError
        from cpa_deck.managed.upstream import ServiceGate, PausedConnection, retry_delay

        gate = ServiceGate()
        for code in (401, 403):
            with self.assertRaises(HTTPError), gate.attempt("keeper", code):
                raise HTTPError("http://127.0.0.1", code, "rejected", {}, None)
            with self.assertRaises(PausedConnection), gate.attempt("keeper", code):
                self.fail()
            with gate.attempt("cpa", code):
                pass
        with patch("time.monotonic", return_value=12):
            with gate.attempt("cpa", 8317) as done:
                done(429, {"Retry-After": "5"})
            with self.assertRaises(PausedConnection), gate.attempt("cpa", 8317):
                self.fail()
            with gate.attempt("cpa", 8402):
                pass
        with patch("time.monotonic", return_value=18), gate.attempt("cpa", 8317):
            pass
        self.assertEqual(retry_delay(None), 60)
        self.assertEqual(retry_delay("bogus"), 60)


class LoopbackClientTests(unittest.TestCase):
    def test_reference_price_write_requires_a_complete_reply_and_never_replays(self):
        from unittest.mock import Mock
        from cpa_deck.billing_compat import BillingAPI
        from cpa_deck.managed import prices
        from tests.support import BILLING

        port = prices.POOLS[0][1]
        billing = BillingAPI().observe(
            dict(
                id="cpa-key-billing",
                runtime_generation=9,
                artifact_sha256="7" * 64,
                management_routes=[dict(method="POST", path=prices.BASE + "/refresh")],
            )
        )
        for remaining in (0, 1):
            reply = Mock(status=200, length=remaining)
            reply.read.return_value = b"{}"
            with (
                self.subTest(remaining=remaining),
                patch.object(prices.http.client, "HTTPConnection") as factory,
            ):
                client = factory.return_value
                client.getresponse.return_value = reply
                args = (port, "POST", prices.BASE + "/refresh", "example")
                if remaining:
                    with self.assertRaises(OSError):
                        prices.request(*args, billing=billing)
                else:
                    self.assertEqual(prices.request(*args, billing=billing), {})
                factory.assert_called_once_with("127.0.0.1", port, timeout=45)
                client.request.assert_called_once()
                call = client.request.call_args
                self.assertEqual(call.args, ("POST", BILLING + "/prices/reference/refresh"))
                self.assertEqual(call.kwargs["headers"]["X-CPA-Plugin-Generation"], "9")
                self.assertEqual(call.kwargs["headers"]["X-CPA-Plugin-SHA256"], "7" * 64)
                client.close.assert_called_once()

    def test_local_model_catalog_checks_origin_tls_and_response_length(self):
        from io import BytesIO

        origin = "https://api.example.com"
        path = "/example/v1"
        url = origin + path + "/models"
        body = b'{"data":[{"id":"small"}]}'
        with (
            patch.object(server, "USER_API_ORIGIN", origin),
            patch.object(server, "CLIPROXY_STACKS", [{"apiExternalUrl": origin + path}]),
            patch.object(server.socket, "create_connection") as dial,
            patch.object(server.ssl, "create_default_context") as context,
        ):
            for other in (url + "?x", url + "/more", url.replace("api.", "external.")):
                self.assertFalse(server.model_count_probe(other, "example")["ok"])
            dial.assert_not_called()
            wrap = context.return_value.wrap_socket
            for extra in (0, 1):
                wrap.return_value.makefile.return_value = BytesIO(
                    f"HTTP/1.1 200 OK\r\nContent-Length: {len(body) + extra}\r\n\r\n".encode()
                    + body
                )
                result = server.model_count_probe(url, "example", full_catalog=True)
                self.assertEqual(result["ids"], [] if extra else ["small"])
                self.assertEqual(result["ok"], not extra)
                dial.assert_called_once_with(("127.0.0.1", 443), timeout=server.TIMEOUT)
                wrap.assert_called_once_with(dial.return_value, server_hostname="api.example.com")
                dial.reset_mock()
                wrap.reset_mock()
            wrap.side_effect = OSError()
            self.assertFalse(server.model_count_probe(url, "example")["ok"])
            dial.return_value.close.assert_called_once()

    def test_websocket_readiness_does_not_send_a_handshake(self):
        with patch.object(server.socket, "create_connection") as dial:
            for tcp in (False, True):
                for key in (False, True):
                    result = server.websocket_probe(tcp={"ok": tcp}, has_key=key)
                    self.assertIs(result["ok"], tcp and key)
                    self.assertTrue(result["skipped"])
                    self.assertIsNone(result["code"])
            dial.assert_not_called()

    @staticmethod
    def response(req, status=200, body=b"{}", **headers):
        from email.message import Message
        from io import BytesIO
        from urllib.response import addinfourl

        message = Message()
        for name, value in headers.items():
            message[name] = value
        reply = addinfourl(BytesIO(body), message, req.full_url, status)
        reply.msg = "Test"
        return reply

    def test_native_gate_observes_headers_even_if_the_body_is_incomplete(self):
        from io import BytesIO
        from unittest.mock import Mock
        from cpa_deck.managed import native_management as native, upstream

        def send():
            return native._exchange(
                "GET",
                "/v8/management/config",
                b"",
                "application/json",
                "demo",
                {},
                upstream_port=8317,
            )

        for status, length in ((401, 9), (403, 9), (429, 9), (429, 2)):
            with (
                self.subTest(status=status, length=length),
                patch.object(upstream, "gate", upstream.ServiceGate()),
                patch.object(upstream.time, "monotonic", return_value=100) as now,
                patch.object(native.http.client, "HTTPConnection") as create,
            ):

                def reply():
                    sock = Mock()
                    sock.makefile.return_value = BytesIO(
                        f"HTTP/1.1 {status} test\r\nretry-after: 120\r\nContent-Length: {length}\r\n\r\n".encode()
                        + b"{}"
                    )
                    result = self.enterContext(http.client.HTTPResponse(sock))
                    result.begin()
                    return result

                create.return_value.getresponse.side_effect = reply

                def expect_exchange():
                    if length == 2:
                        self.assertEqual(send()[0], status)
                    else:
                        with self.assertRaises(native.NativeError) as error:
                            send()
                        self.assertEqual(error.exception.status, 502)

                expect_exchange()
                now.return_value = 219
                with self.assertRaises(native.NativeError) as error:
                    send()
                self.assertEqual(error.exception.status, 503)
                create.return_value.request.assert_called_once()
                create.return_value.close.assert_called_once()
                if status == 429:
                    now.return_value = 220
                    expect_exchange()
                    self.assertEqual(create.call_count, 2)

    def test_local_requests_never_load_tls_or_consult_proxies(self):
        from urllib import request
        from cpa_deck.billing_compat import BillingAPI
        from tests.support import BILLING, MockCPA

        api = BillingAPI().observe(
            dict(
                id="cpa-key-billing",
                runtime_generation=9,
                artifact_sha256="7" * 64,
                management_routes=MockCPA().routes,
            )
        )
        with (
            patch.object(request.HTTPSHandler, "__init__", side_effect=AssertionError),
            patch.object(request, "getproxies", side_effect=AssertionError),
            patch.object(request.HTTPHandler, "http_open", side_effect=self.response) as send,
            patch.object(server, "read_env_value", return_value="example"),
        ):
            pool = dict(port=8401, apiBase="http://127.0.0.1:8401", keeperDataDir="/example")
            server.cpa_management_request(pool)
            server.billing_request(pool, "GET", "/keys", api=api)
            server.key_authorization_status(pool, "example")
            self.assertEqual(
                server.ops_runtime._request(
                    pool["apiBase"], "example", "/v1/models", None, time.monotonic() + 30
                ),
                {},
            )
            pool["usageProbeUrl"] = "http://[::1]:8402/demo"
            self.assertEqual(server.keeper_native._asset(pool, "assets/app.js", "/demo")[1], b"{}")
            requests = [call.args[0] for call in send.call_args_list]
            self.assertEqual([r.host for r in requests], ["127.0.0.1:8401"] * 4 + ["[::1]:8402"])
            self.assertEqual([r.timeout for r in requests], [8, 8, 5, 25, 5])
            self.assertEqual(requests[1].selector, BILLING + "/keys")
            headers = {k.lower(): v for k, v in requests[1].header_items()}
            self.assertEqual(headers["x-cpa-plugin-generation"], "9")
            self.assertEqual(headers["x-cpa-plugin-sha256"], "7" * 64)

    def test_remote_urls_other_schemes_and_explicit_proxies_never_reach_transport(self):
        from urllib import error, request

        proxy = request.Request("http://127.0.0.1:8401/")
        proxy.set_proxy("127.0.0.1:8402", "http")
        with patch.object(request.HTTPHandler, "http_open", side_effect=AssertionError):
            client = server.ops_runtime.loopback_opener()
            for target in (
                proxy,
                "http://example.invalid/",
                "http://127.0.0.1.example.invalid/",
                "http://user@127.0.0.1/",
                "https://127.0.0.1/",
                "ftp://127.0.0.1/",
                "file:///example",
                "data:text/plain,example",
            ):
                with self.subTest(target=target), self.assertRaises(error.URLError):
                    client.open(target)

    def test_redirects_and_http_errors_are_not_retried(self):
        from urllib import error, request

        client = server.ops_runtime.loopback_opener()
        for status in (301, 302, 303, 307, 308, 401, 403, 429, 503):
            with (
                self.subTest(status=status),
                patch.object(request.HTTPHandler, "http_open") as send,
            ):
                send.side_effect = lambda req: self.response(
                    req, status, Location="http://127.0.0.1:8402/other"
                )
                with self.assertRaises(error.HTTPError) as caught:
                    client.open("http://127.0.0.1:8401/")
                caught.exception.close()
                self.assertEqual(caught.exception.code, status)
                send.assert_called_once()

    def test_keeper_sessions_keep_separate_cookies_and_logout_after_failure(self):
        from urllib import request

        pool = dict(port=8401, usageProbeUrl="http://127.0.0.1:8410/demo", keeperDataDir="/example")
        cookies = []
        sessions = iter(("first", "second"))

        def serve(req):
            cookies.append(req.get_header("Cookie"))
            if req.selector.endswith("/auth/login"):
                cookie = f"session={next(sessions)}; Path=/demo/; HttpOnly"
                return self.response(req, 204, b"", **{"Set-Cookie": cookie})
            return self.response(req)

        with (
            patch.object(request.HTTPSHandler, "__init__", side_effect=AssertionError),
            patch.object(request.HTTPHandler, "http_open", side_effect=serve),
            patch.object(server, "read_env_value", return_value="example"),
            server.usage_keeper_session(pool) as (outer, base),
        ):
            with self.assertRaises(TimeoutError), server.usage_keeper_session(pool):
                raise TimeoutError()
            server.post_json_with_cookies(outer, base + "/quota/cache", method="GET")
        self.assertEqual(cookies, [None, None, "session=second", "session=first", "session=first"])


class ManagementContractTests(unittest.TestCase):
    inventory = "/v8/management/plugins"
    config = "/v8/management/config/plugins/configs/cpa-key-billing"
    billing = "/v0/management/plugins/cpa-key-billing"
    clients = "/v8/management/config/access/api-keys"
    call = "/v8/management/requests/api-call"
    providers = "/v8/management/config/api-keys"
    entry = dict(
        id="cpa-key-billing", registered=True, enabled=True, effective_enabled=True, fused=False
    )

    def test_billing_probe_uses_snapshot_generation_for_the_event_read(self):
        from email.message import Message
        from unittest.mock import Mock
        from urllib.parse import parse_qs, urlsplit
        from cpa_deck.billing_compat import BillingAPI
        from cpa_deck.managed import management_check, peer_policy
        from tests.support import BILLING

        pool = dict(port=8317, keeperDataDir="/example/keeper")
        plugin = dict(
            self.entry,
            management_routes=[dict(method="GET", path=self.billing + "/events")],
            runtime_generation=4,
            artifact_sha256="8" * 64,
        )
        reply = Mock(status=200, length=0, headers=Message())
        reply.getheaders.return_value = []
        reply.read.return_value = b'{"entries":[]}'
        with (
            patch.object(peer_policy, "POOLS", {"spruce": pool}),
            patch.object(server, "read_env_value", return_value="example"),
            patch.object(server, "billing_snapshot") as snapshot,
            patch.object(http.client, "HTTPConnection") as factory,
        ):
            snapshot.return_value = {"_api": BillingAPI().observe(plugin)}
            client = factory.return_value
            client.getresponse.return_value = reply
            self.assertEqual(
                list(management_check.verify(pool, "billing")),
                ["billing-keys-plans", "billing-events"],
            )
            snapshot.assert_called_once_with(pool)
            method, target = client.request.call_args.args
            self.assertEqual((method, urlsplit(target).path), ("GET", BILLING + "/events"))
            query = parse_qs(urlsplit(target).query)
            self.assertEqual(set(query), {"from", "to", "limit"})
            self.assertEqual(query["limit"], ["1"])
            headers = client.request.call_args.kwargs["headers"]
            self.assertEqual(headers["X-CPA-Plugin-Generation"], "4")
            self.assertEqual(headers["X-CPA-Plugin-SHA256"], "8" * 64)
            plugin["management_routes"] = []
            snapshot.return_value = {"_api": BillingAPI().observe(plugin)}
            with self.assertRaises(ValueError):
                list(management_check.verify(pool, "billing"))
            client.request.assert_called_once()

    def test_bootstrap_binds_one_generation_and_does_not_sync_existing_keys(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from cpa_deck.managed import pool_service
        from tests.support import BILLING, MockCPA

        pool = SimpleNamespace(slug="spruce", port=8317)
        scope = pool_service._scope("sample-client")
        pending = dict(scope=scope, started=True, port=pool.port)
        plugin = dict(
            self.entry,
            management_routes=MockCPA().routes,
            runtime_generation=9,
            artifact_sha256="7" * 64,
        )

        def reply(data):
            response = Mock(status=200)
            response.read.return_value = json.dumps(data).encode()
            return response

        with (
            patch.dict(pool_service._pending, {pool.slug: pending}, clear=True),
            patch.object(pool_service.http.client, "HTTPConnection") as factory,
        ):
            client = factory.return_value
            client.getresponse.side_effect = [
                reply(["sample-client"]),
                reply(dict(keys=[])),
                reply({}),
                reply(dict(keys=[dict(scope=scope, in_config=True)])),
                reply(dict(data=[])),
            ]
            pool_service._check_keys(pool, "example", plugin)
            calls = client.request.call_args_list
            self.assertEqual(
                [call.args for call in calls],
                [
                    ("GET", self.clients),
                    ("GET", BILLING + "/keys"),
                    ("POST", BILLING + "/keys/sync"),
                    ("GET", BILLING + "/keys"),
                    ("GET", "/v1/models"),
                ],
            )
            for call in calls[1:4]:
                self.assertEqual(call.kwargs["headers"]["X-CPA-Plugin-Generation"], "9")
                self.assertEqual(call.kwargs["headers"]["X-CPA-Plugin-SHA256"], "7" * 64)
            self.assertEqual(
                json.loads(calls[2].kwargs["body"]), dict(keys=["sample-client"], allow_empty=False)
            )
            for call in (calls[0], calls[-1]):
                self.assertNotIn("X-CPA-Plugin-Generation", call.kwargs["headers"])
            client.request.reset_mock()
            client.getresponse.side_effect = [reply(["sample-client"]), reply(dict(keys=[]))]
            plugin["management_routes"] = [dict(method="GET", path=self.billing + "/keys")]
            with self.assertRaises(ValueError):
                pool_service._check_keys(pool, "example", plugin)
            self.assertEqual([c.args[0] for c in client.request.call_args_list], ["GET", "GET"])
            pool_service._pending.clear()
            client.request.reset_mock()
            client.getresponse.side_effect = [reply(["sample-client"]), reply(dict(data=[]))]
            pool_service._check_keys(pool, "example", plugin)
            self.assertEqual(
                [c.args for c in client.request.call_args_list],
                [("GET", self.clients), ("GET", "/v1/models")],
            )

    def test_price_reads_and_writes_preserve_query_and_stop_at_a_generation_change(self):
        from unittest.mock import Mock
        from cpa_deck.billing_compat import BillingAPI
        from cpa_deck.managed import prices
        from tests.support import BILLING

        port = prices.POOLS[0][1]
        routes = [dict(method=method, path=prices.PRICES) for method in ("GET", "PUT")]
        plugin = dict(self.entry, management_routes=routes, runtime_generation=3)
        billing = BillingAPI().observe(plugin)
        query = "?model=demo%2Fsmall&include_custom=true"
        reply = Mock(status=200, length=0)
        reply.read.return_value = b"{}"
        with patch.object(prices.http.client, "HTTPConnection") as factory:
            client = factory.return_value
            client.getresponse.return_value = reply
            prices.price_request(port, "GET", prices.PRICES + query, "example", billing=billing)
            prices.price_request(port, "PUT", prices.PRICES, "example", {}, billing=billing)
            self.assertEqual(
                [call.args for call in client.request.call_args_list],
                [("GET", BILLING + "/prices" + query), ("PUT", BILLING + "/prices")],
            )
            for call in client.request.call_args_list:
                self.assertEqual(call.kwargs["headers"]["X-CPA-Plugin-Generation"], "3")
            with self.assertRaisesRegex(prices.RefreshError, "billing_routes_unavailable"):
                prices.request(port, "POST", prices.BASE + "/refresh", "example", billing=billing)
            with self.assertRaisesRegex(prices.RefreshError, "billing_routes_unavailable"):
                prices.price_request(port, "PUT", prices.PRICES, "example", {})
            self.assertEqual(client.request.call_count, 2)
        status = dict(plugins_enabled=True, plugins=[dict(plugin, runtime_generation=4)])
        with (
            patch.object(prices, "price_request", return_value=status) as requester,
            self.assertRaisesRegex(prices.RefreshError, "billing_routes_unavailable"),
        ):
            prices.sync_usd_prices(
                port, catalog_ok=True, billing=billing, read_credential=lambda _: "example"
            )
        requester.assert_called_once_with(port, "GET", self.inventory, "example")

    def test_managed_billing_uses_only_v8_builtins_and_preserves_plugin_routes(self):
        from io import BytesIO
        from tests.support import BILLING, MockCPA

        plugin = dict(
            self.entry,
            management_routes=MockCPA().routes,
            runtime_generation=9,
            artifact_sha256="7" * 64,
        )

        pool = dict(port=8317, apiBase="http://127.0.0.1:8317", keeperDataDir="/example/keeper")
        replies = {
            self.inventory: dict(plugins_enabled=True, plugins=[plugin]),
            BILLING + "/keys": dict(keys=[]),
            BILLING + "/plans": dict(plans=[]),
            self.config: dict(request_event_retention_days=10),
        }
        seen = []

        def serve(request, timeout):
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.host, "127.0.0.1:8317")
            if request.selector.startswith(BILLING + "/"):
                headers = {k.lower(): v for k, v in request.header_items()}
                self.assertEqual(headers["x-cpa-plugin-generation"], "9")
                self.assertEqual(headers["x-cpa-plugin-sha256"], "7" * 64)
            seen.append(request.selector)
            return BytesIO(json.dumps(replies[request.selector]).encode())

        with (
            patch.object(server, "read_env_value", return_value="example"),
            patch.object(server.ops_runtime, "loopback_opener") as opener,
        ):
            opener.return_value.open.side_effect = serve
            snapshot = server.billing_snapshot(pool)
            self.assertEqual(snapshot.pop("_api").identity, (None, 9, "7" * 64))
            self.assertEqual(snapshot, {"records": {}, "plans": {}, "usdBudgets": False})
            with self.assertRaises(ValueError):
                server.billing_request(pool, "GET", "/keys")
            self.assertEqual(server.billing_request(pool, "GET", "/config"), replies[self.config])
            self.assertEqual(seen, list(replies))
            for forbidden in ("/v0/management/plugins", self.providers, self.clients, self.config):
                with self.assertRaises(ValueError):
                    server.billing_request(pool, "GET", forbidden)
            self.assertEqual(seen, list(replies))

    def test_disabled_fused_duplicate_or_incomplete_inventory_stops_before_billing(self):
        from cpa_deck.managed import prices

        for rows in (
            [],
            [self.entry] * 2,
            [dict(self.entry, enabled=False)],
            [dict(self.entry, fused=True)],
            [dict(self.entry, effective_enabled=1)],
            [None, self.entry],
            None,
        ):
            status = dict(plugins_enabled=True, plugins=rows)
            with (
                self.subTest(rows=rows),
                patch.object(server, "billing_request", return_value=status) as api,
            ):
                with self.assertRaises(RuntimeError):
                    server.billing_snapshot({})
                api.assert_called_once_with({}, "GET", self.inventory)
                api.reset_mock()
                self.assertFalse(prices.unpriced_guard(8317, "example", api))
                api.assert_called_once_with(8317, "GET", self.inventory, "example")

    def test_reference_task_honors_last_second_denial_and_only_reads_rates(self):
        from datetime import datetime, timezone, timedelta
        from cpa_deck.managed import prices, maintenance as m

        names = (("spruce", 8301), ("ocean", 8302), ("ash", 8303))
        calls = []
        checked = []
        secret = "sample-control"
        fixed = (datetime.now(timezone.utc) + timedelta(seconds=3)).isoformat()
        meta = dict(
            source_url=prices.SOURCE_URL or "https://example.com/price",
            version=1,
            model_count=500,
            usable=True,
            refreshing=False,
            consecutive_failures=0,
            content_hash="d" * 64,
            fetched_at=fixed,
            last_attempt_at=fixed,
        )
        custom = dict(
            source="custom", model_id="glm-sample", currency="USD", input_per_1m=2, output_per_1m=4
        )
        protected = True

        plugin = dict(
            self.entry,
            runtime_generation=3,
            management_routes=[
                dict(method="GET", path=prices.PRICES),
                dict(method="GET", path=prices.BASE + "/status"),
                dict(method="POST", path=prices.BASE + "/refresh"),
            ],
        )

        def serve(port, method, route, key, *, billing=None):
            calls.append((port, method, route))
            if route == self.inventory:
                return dict(plugins_enabled=True, plugins=[plugin])
            if route == self.config:
                return dict(allow_unpriced_models=not protected)
            if route == self.clients:
                return ["sample-caller"]
            if route == "/v1/models":
                return dict(data=[dict(id="glm-sample")])
            if route.startswith(prices.PRICES + "?"):
                return [custom]
            if route == prices.BASE + "/status":
                checked.append(port)
                return dict(metadata=meta)
            if route == prices.BASE + "/refresh" and method == "POST":
                return dict(metadata=meta, changed=False)
            raise AssertionError(route)

        with (
            patch.object(prices, "credential", return_value=secret),
            patch.object(prices, "SOURCE_URL", meta["source_url"]),
            patch.object(prices, "price_request", side_effect=serve),
            patch.object(prices, "request", side_effect=serve),
            patch.object(prices, "POOLS", names),
        ):
            for allowed in (0, 1):
                for reason in ("window", "forbidden", "changed"):
                    calls.clear()
                    checked.clear()
                    saved = []

                    def authorize():
                        if len(checked) == allowed * 2 + 1:
                            raise m.Rejected(reason)

                    with self.assertRaisesRegex(m.Rejected, reason):
                        prices.reference_only(authorize, saved.append)
                    self.assertEqual(len(saved), allowed)
                    self.assertTrue(all(row["status"] == "passed" for row in saved))
                    self.assertEqual(sum(method == "POST" for _, method, _ in calls), allowed)
                    self.assertNotIn(8303, [p for p, _, _ in calls])
            calls.clear()
            result = prices.reference_only(lambda: None)
            self.assertEqual((result["status"], result["customPriceWrites"]), ("passed", 0))
            self.assertEqual([method for _, method, _ in calls if method != "GET"], ["POST"] * 3)
            protected = False
            calls.clear()
            self.assertEqual(prices.reference_only(lambda: None)["status"], "incomplete")
            self.assertFalse([m for _, m, _ in calls if m != "GET"])

    def test_failed_model_catalog_cannot_pass_startup_or_price_coverage(self):
        from types import SimpleNamespace

        from cpa_deck.managed import pool_service, prices

        pool = SimpleNamespace(port=8317, slug="example")
        for catalog in (
            {"status": "failed", "data": []},
            {"error": "unavailable", "data": [{"id": "sample"}]},
            {"success": False, "data": []},
            {"data": [{"id": " "}]},
            {"data": [None]},
        ):
            with self.subTest(catalog=catalog):
                with patch.object(
                    pool_service, "_request", side_effect=[["sample-client"], catalog]
                ):
                    with self.assertRaisesRegex(RuntimeError, "CPA 模型目录"):
                        pool_service._check_keys(pool, "example")

                def serve(port, method, path, credential):
                    self.assertEqual(method, "GET")
                    return {
                        self.billing + "/prices?include_custom=true": [],
                        self.clients: ["sample-client"],
                        "/v1/models": catalog,
                    }[path]

                with self.assertRaisesRegex(prices.RefreshError, "invalid_model_catalog"):
                    prices.sync_usd_prices(
                        pool.port,
                        catalog_ok=True,
                        requester=serve,
                        read_credential=lambda _: "example",
                    )
        for data in ([], [{"id": "sample", "status": "inactive"}]):
            with patch.object(
                pool_service, "_request", side_effect=[["sample-client"], {"data": data}]
            ):
                pool_service._check_keys(pool, "example")

    def test_price_sync_never_copies_exception_text_into_the_receipt(self):
        from cpa_deck.managed import prices

        marker = secrets.token_urlsafe(16)
        for error in (
            OSError(13, "private", marker),
            http.client.BadStatusLine("Bearer example/" + marker + "="),
            ValueError("unexpected input: " + marker),
            json.JSONDecodeError("bad", marker, 0),
        ):
            with self.subTest(kind=type(error).__name__):
                with patch.object(prices, "sync_usd_prices", side_effect=error) as sync:
                    receipt = prices.run_once(
                        refresher=lambda slug, port: dict(pool=slug, status="passed"),
                        price_sync=sync,
                    )
                self.assertNotIn(marker, json.dumps(receipt))
                self.assertEqual(receipt["status"], "incomplete")
                self.assertIsNone(receipt["customPriceWrites"])
                self.assertEqual(sync.call_count, len(prices.POOLS))
                for row in receipt["pools"]:
                    self.assertEqual(row["priceSync"]["errorClass"], type(error).__name__)

    def test_price_refresh_uses_a_caller_for_models_and_management_for_policy(self):
        from cpa_deck.managed import prices

        responses = {
            self.billing + "/prices?include_custom=true": [],
            self.clients: ["sample-client"],
            "/v1/models": {"data": []},
            self.inventory: dict(plugins_enabled=True, plugins=[self.entry]),
            self.config: dict(allow_unpriced_models=False),
        }
        seen = []

        def serve(port, method, path, credential):
            self.assertEqual((port, method), (8317, "GET"))
            self.assertEqual(credential, "sample-client" if path == "/v1/models" else "example")
            seen.append(path)
            return responses[path]

        def sync():
            return prices.sync_usd_prices(
                8317, catalog_ok=True, requester=serve, read_credential=lambda _: "example"
            )

        sync()
        self.assertTrue(prices.unpriced_guard(8317, "example", serve))
        self.assertEqual(seen, list(responses))
        for invalid in (
            {"api-keys": ["old"]},
            {"upstream": []},
            [],
            [""],
            [False],
            ["bad\r\nvalue"],
        ):
            responses[self.clients] = invalid
            seen.clear()
            with self.assertRaises(prices.RefreshError):
                sync()
            self.assertEqual(seen, [self.billing + "/prices?include_custom=true", self.clients])
        for invalid in (None, [], {"allow_unpriced_models": 0}, {"config": responses[self.config]}):
            responses[self.config] = invalid
            self.assertFalse(prices.unpriced_guard(8317, "example", serve))
        blocked = self.enterContext(
            patch.object(prices.http.client, "HTTPConnection", side_effect=AssertionError)
        )
        for path in (self.providers, "/v0/management/api-keys", self.billing + "/config"):
            with self.assertRaisesRegex(prices.RefreshError, "invalid_price_request_scope"):
                prices.price_request(8317, "GET", path, "example")
        blocked.assert_not_called()

    def bridge(self, path, body, transport, authorized=True, grants=None):
        from email.message import Message
        from io import BytesIO
        from unittest.mock import Mock
        from cpa_deck.managed import native_management as native

        raw = b"" if body is None else json.dumps(body).encode()
        handler = Mock(
            path=path,
            headers=Message(),
            command="POST" if raw else "GET",
            client_address=("127.0.0.1", 1234),
            _native_portal=True,
            rfile=BytesIO(raw),
            wfile=BytesIO(),
        )
        handler.headers["Content-Length"] = str(len(raw))
        handler.headers["X-Real-IP"] = "192.0.2.3"
        handler.headers["Host"] = "deck.example.com"
        handler.headers["X-Forwarded-Proto"] = "https"
        handler.headers["Origin"] = "https://deck.example.com"
        handler._native_context.return_value = dict(
            peerId="demo", slug="spruce", managementUrl="https://deck.example.com/"
        )
        from cpa_deck.permissions import DELEGATED

        handler._native_context.return_value["permissions"] = (
            DELEGATED if grants is None else grants
        )
        handler._can_admin_pool.side_effect = lambda slug: authorized and slug == "spruce"
        handler._access_role.return_value = "pool-admin"
        self.assertTrue(native.proxy_request(handler, "sample-management", transport=transport))
        return json.loads(handler.wfile.getvalue())

    def test_native_panel_discovery_and_short_test_return_only_public_protocol_fields(self):
        auth = {"Authorization": "Bearer synthetic-provider-key"}
        hits = []

        from cpa_deck.managed import provider_checks

        def serve(method, path, raw, media, secret, headers):
            self.assertEqual(
                (method, path, media), ("GET", "/v8/management/config", "application/json")
            )
            return 200, {}, b'{"api-keys":{}}'

        def send(request, authorize):
            authorize()
            hits.append(request)
            response = (
                {"data": [{"id": "model-one", "owner": "private"}, {"id": "model-two"}]}
                if request["method"] == "GET"
                else {"choices": [{"message": {"content": "private"}}]}
            )
            envelope = {
                "status_code": 200,
                "header": {"secret": ["private"]},
                "body": json.dumps(response),
            }
            return envelope

        self.enterContext(patch.object(provider_checks, "_request", side_effect=send))
        for prefix in (
            "https://api.deepseek.com",
            "https://api.deepseek.com/v1",
            "https://api.openai.com/v1",
            "https://api.moonshot.cn/v1",
            "https://api.moonshot.ai/v1",
            "https://api.kimi.com/v1",
            "https://api.x.ai/v1",
        ):
            get = {"method": "GET", "url": prefix + "/models", "header": auth}
            reply = self.bridge(self.call, get, serve)
            self.assertEqual(hits.pop(), get)
            self.assertEqual(
                reply,
                {
                    "status_code": 200,
                    "header": {},
                    "body": {"data": [{"id": "model-one"}, {"id": "model-two"}]},
                },
            )
            for limit in ("max_tokens", "max_completion_tokens"):
                payload = {
                    "model": "model-one",
                    "messages": [{"role": "user", "content": "Hi"}],
                    "stream": False,
                    limit: 5,
                }
                check = {
                    "method": "POST",
                    "url": prefix + "/chat/completions",
                    "header": {**auth, "Content-Type": "application/json"},
                    "data": json.dumps(payload),
                }
                reply = self.bridge(self.call, check, serve)
                self.assertEqual(reply, {"status_code": 200, "header": {}, "body": {}})
                sent = hits.pop()
                self.assertEqual(json.loads(sent.pop("data")), payload)
                self.assertEqual(sent, {k: v for k, v in check.items() if k != "data"})
        self.assertFalse(hits)

    def test_provider_short_responses_accepts_null_error_without_replaying_incomplete_tests(self):
        from cpa_deck.managed import native_management as native, provider_checks

        def serve(*args):
            return 200, {}, b'{"api-keys":{}}'

        sample = dict(
            method="POST",
            url="https://api.openai.com/v1/responses",
            header={
                "Authorization": "Bearer synthetic-provider-key",
                "Content-Type": "application/json",
            },
            data=json.dumps(dict(model="example", stream=False, input="Hi")),
        )
        output = [
            dict(type="reasoning"),
            dict(type="message", content=[dict(type="output_text", text="private reply")]),
        ]
        for status in ("completed", "incomplete", "failed"):
            response = dict(status=status, error=None, output=output)
            with (
                self.subTest(status=status),
                patch.object(
                    provider_checks,
                    "_request",
                    return_value=dict(status_code=200, body=json.dumps(response)),
                ) as send,
            ):
                if status == "completed":
                    result = self.bridge(self.call, sample, serve, grants=["test"])
                    self.assertEqual(result, dict(status_code=200, header={}, body={}))
                else:
                    with self.assertRaisesRegex(native.NativeError, "Provider reached") as failure:
                        self.bridge(self.call, sample, serve, grants=["test"])
                    self.assertEqual(failure.exception.status, 502)
                    self.assertNotIn("private reply", failure.exception.message)
                    self.assertNotIn("synthetic-provider-key", failure.exception.message)
                send.assert_called_once()
                self.assertEqual(
                    json.loads(send.call_args.args[0]["data"])["max_output_tokens"], 16
                )

    def test_panel_explains_permission_and_endpoint_failures_before_io(self):
        from unittest.mock import Mock
        from cpa_deck.managed import native_management as native

        blocked = Mock()
        auth = {"Authorization": "Bearer synthetic-provider-key"}
        base = "https://api.deepseek.com/v1"
        get = dict(method="GET", url=base + "/models", header=auth)
        post = dict(
            method="POST",
            url=base + "/chat/completions",
            header={**auth, "Content-Type": "application/json"},
            data=json.dumps(
                dict(
                    model="demo",
                    messages=[dict(role="user", content="Hi")],
                    stream=False,
                    max_tokens=5,
                )
            ),
        )
        for request, granted, reason in (
            (get, ["test", "providers"], "Fetch model list"),
            (post, ["models", "providers"], "Test an entered key"),
            (dict(get, url=base + "/unknown"), ["models"], "endpoint"),
            (dict(post, data="{}"), ["test"], "standard check"),
        ):
            with self.assertRaisesRegex(native.NativeError, reason) as error:
                self.bridge(self.call, request, blocked, grants=granted)
            self.assertEqual(error.exception.status, 403)
            self.assertNotIn("synthetic-provider-key", error.exception.message)
            self.assertNotIn(base, error.exception.message)
        blocked.assert_not_called()

    def test_delegated_checks_reject_overrides_and_arbitrary_generation_before_io(self):
        from unittest.mock import Mock
        from cpa_deck.managed import native_management as native

        auth = {"Authorization": "Bearer synthetic-provider-key"}
        base = "https://api.deepseek.com"
        get = dict(method="GET", url=base + "/models", header=auth)
        payload = dict(
            model="demo", messages=[dict(role="user", content="Hi")], stream=False, max_tokens=5
        )
        check = dict(
            method="POST",
            url=base + "/chat/completions",
            header={**auth, "Content-Type": "application/json"},
            data=json.dumps(payload),
        )
        blocked = Mock()
        invalid = [
            dict(get, url=url)
            for url in (
                "http://api.deepseek.com/models",
                "https://api.deepseek.com.example.com/models",
                "https://localhost/models",
                "https://@api.deepseek.com/models",
                base + ":444/models",
                base + "/models?",
                base + "/models?limit=1",
                base + "/models#fragment",
                base + "/v1/%6dodels",
                base + "/v1/../models",
                base + "/user/balance",
                "https://auth.openai.com/v1/models",
            )
        ]
        invalid.extend(
            (
                dict(get, proxy_url="https://proxy.example.com"),
                dict(get, authIndex="other"),
                dict(get, auth_index="other"),
                dict(get, pool="ocean"),
                dict(get, header={}),
                dict(get, header=dict(auth, Host="example.com")),
                dict(get, header=dict(auth, Cookie="test")),
                dict(get, header=dict(auth, authorization="Bearer other")),
                dict(get, header={"Authorization": "Bearer $TOKEN$"}),
                dict(get, header={"Authorization": "Bearer sample-management"}),
                dict(get, header={"Authorization": "Bearer demo\r\nX-Test: bad"}),
                dict(get, data="{}"),
                dict(check, method="GET"),
                dict(check, data=payload),
                dict(check, data='{"model":"x","model":"y"}'),
            )
        )
        for patch_data in (
            {"stream": True},
            {"stream": 0},
            {"max_tokens": 500},
            {"max_tokens": 5.0},
            {"tools": []},
            {"model": "$TOKEN$"},
            {"messages": [{"role": "user", "content": "Other"}]},
        ):
            invalid.append(dict(check, data=json.dumps({**payload, **patch_data})))
        for i, request in enumerate(invalid):
            with self.subTest(index=i), self.assertRaises(native.NativeError):
                self.bridge(self.call, request, blocked)
        for path in (self.call + "?pool=ocean", "/v0/management/api-call"):
            with self.assertRaises(native.NativeError):
                self.bridge(path, get, blocked)
        with self.assertRaises(native.NativeError):
            self.bridge(self.call, get, blocked, authorized=False)
        blocked.assert_not_called()

    def test_native_plugin_list_is_filtered_and_legacy_translation_is_exact(self):
        from cpa_deck.managed import native_management as native

        def serve(verb, path, *args):
            self.assertEqual((verb, path), ("GET", self.inventory))
            listing = [
                dict(self.entry, management_routes=["hidden"], path="hidden"),
                dict(id="hidden"),
            ]
            return 200, {}, json.dumps(dict(plugins_enabled=True, plugins=listing)).encode()

        for path in ("/v0/management/plugins", self.inventory):
            result = self.bridge(path, None, serve)
            self.assertTrue(result["plugins_enabled"])
            self.assertNotIn("hidden", json.dumps(result))
        old = "/v0/management/auth-files/status"
        self.assertEqual(native._v8_target("PATCH", old), "/v8/management/credentials/status")
        self.assertEqual(native._v8_target("GET", old), old)
        self.assertEqual(native._v8_target("GET", self.billing + "/config"), self.config)
        self.assertEqual(native._v8_target("GET", self.billing + "/keys"), self.billing + "/keys")
        self.assertEqual(
            native._v8_target("GET", self.billing + "/config/unknown"),
            self.billing + "/config/unknown",
        )

    def test_v8_quota_lookup_still_checks_local_oauth_and_filters_the_reply(self):
        from cpa_deck.managed import native_management as native

        index = secrets.token_hex(8)
        row = dict(provider="codex", auth_index=index, account_type="oauth")
        body = dict(
            authIndex=index,
            method="GET",
            url=native._CODEX_USAGE,
            header={
                "Authorization": "Bearer $TOKEN$",
                "Content-Type": "application/json",
                "User-Agent": "codex-tui/1.0",
            },
        )
        calls = []

        def serve(method, path, raw, *args):
            calls.append(path)
            if method == "GET":
                self.assertEqual(path, "/v8/management/credentials?auth_index=" + index)
                return 200, {}, json.dumps(dict(files=[row])).encode()
            self.assertEqual((method, path, json.loads(raw)), ("POST", self.call, body))
            return 200, {}, b'{"status_code":200,"body":{"plan_type":"plus","private":true}}'

        self.assertEqual(self.bridge(self.call, body, serve)["body"], {"plan_type": "plus"})
        row["auth_index"] = "0011223344556677"
        with self.assertRaises(native.NativeError):
            self.bridge(self.call, body, serve)
        self.assertEqual(calls.count(self.call), 1)

    def sync_credentials(self, groups, rows):
        from cpa_deck.managed import native_management as native

        body = native.guarded_billing_body(
            "POST",
            self.billing + "/credentials/sync",
            json.dumps(dict(credentials=rows)).encode(),
            key_source=None,
            provider_source=lambda: groups,
        )
        return json.loads(body)["credentials"]

    def test_billing_config_refs_survive_sync_without_inventing_runtime_refs(self):
        secret = secrets.token_hex(14)
        url = "https://api.example.com"
        groups = {
            "codex": [
                dict(
                    name="Configured",
                    priority=6,
                    keys=[{"auth_index": "demo", "api-key": secret, "base-url": url}],
                )
            ],
            "openai-compatibility": [
                {"name": "Sample", "base-url": url, "disabled": True, "keys": []}
            ],
        }
        rows = [
            dict(
                config_ref="sha256:" + secrets.token_hex(32),
                auth_index="demo",
                type="codex",
                name="Configured",
                provider="codex",
                base_url=url,
                priority=6,
                key_preview=secret[:6] + "…" + secret[-4:],
                weight=1,
                disabled=False,
            ),
            dict(
                config_ref="sha256:" + secrets.token_hex(32),
                auth_index="",
                type="openai-compatibility",
                name="Sample",
                provider="openai-compatible-sample",
                base_url=url,
                priority=0,
                key_preview="",
                weight=1,
                disabled=True,
            ),
        ]
        # A strict plugin rejects an unexpected "ref". Only the plugin knows its runtime ID.
        self.assertEqual(self.sync_credentials(groups, rows), rows)
        spoofed = [dict(r, priority=999, weight=55, disabled=False, name="spoof") for r in rows]
        self.assertEqual(self.sync_credentials(groups, spoofed), rows)
        self.assertNotIn(secret, json.dumps(self.sync_credentials(groups, rows)))
        for both in (True, False):
            old = [dict(row, ref="sha256:" + secrets.token_hex(32)) for row in rows]
            if not both:
                for row in old:
                    del row["config_ref"]
            self.assertEqual(self.sync_credentials(groups, old), old)
        self.assertEqual(self.sync_credentials({}, []), [])

    def test_billing_config_refs_require_unique_complete_current_pool_metadata(self):
        from cpa_deck.managed import native_management as native

        keys = [{"auth_index": name, "api-key": "mask"} for name in ("one", "two")]
        groups = {"codex": [dict(keys=keys)]}
        first, second = [
            dict(
                config_ref="sha256:" + secrets.token_hex(32),
                auth_index=k["auth_index"],
                type="codex",
                base_url="",
                key_preview="****",
            )
            for k in keys
        ]
        missing = {key: value for key, value in second.items() if key != "config_ref"}
        self.assertEqual(len(self.sync_credentials(groups, [second, first])), 2)
        for rows in (
            [],
            [first],
            [first, first],
            [first, second, first],
            [first, missing],
            [first, dict(second, auth_index="other")],
            [first, dict(second, auth_index="one")],
            [first, dict(second, type="claude")],
            [first, dict(second, base_url="https://other.example.com")],
            [first, dict(second, key_preview="different")],
            [first, dict(second, pool="other")],
            [first, dict(second, config_ref=first["config_ref"])],
            [dict(first, ref=first["config_ref"]), dict(second, ref=first["config_ref"])],
        ):
            with self.subTest(rows=rows), self.assertRaises(native.NativeError):
                self.sync_credentials(groups, rows)
        for field in ("ref", "config_ref"):
            for bad in (None, False, [], {}, "", "sha256:invalid", "sha256:" + "0" * 65):
                with self.subTest(field=field, bad=bad), self.assertRaises(native.NativeError):
                    self.sync_credentials(groups, [first, dict(second, **{field: bad})])
        for invalid in (None, {"error": "unavailable"}, {"codex": {}}, {"codex": ["bad"]}):
            with self.subTest(invalid=invalid), self.assertRaises(native.NativeError):
                self.sync_credentials(invalid, [])

    def test_balance_and_quota_keep_separate_pool_and_url_checks(self):
        from cpa_deck.managed import native_management as native

        self.enterContext(
            patch.dict(
                native._BALANCE_PATHS, {"billing.example.com": {"/user/balance"}}, clear=True
            )
        )
        provider = dict(
            auth_index=secrets.token_hex(8), **{"base-url": "https://billing.example.com"}
        )
        body = dict(
            auth_index=provider["auth_index"],
            method="GET",
            url="https://billing.example.com/user/balance",
            header={"Authorization": "Bearer $TOKEN$", "Accept": "application/json"},
        )
        seen = []

        def serve(method, path, raw, *args):
            seen.append(path)
            if method == "GET":
                self.assertEqual(path, self.providers)
                return 200, {}, json.dumps({"openai-compatibility": [provider]}).encode()
            self.assertEqual((method, path, json.loads(raw)), ("POST", self.call, body))
            reply = {"data": {"available_balance": "1.25", "email": "hidden"}, "private": "hidden"}
            return (
                200,
                {},
                json.dumps(
                    dict(status_code=200, body=json.dumps(reply), header={"X-ID": "hidden"})
                ).encode(),
            )

        for route in (self.call, "/v0/management/api-call"):
            seen.clear()
            result = self.bridge(route, body, serve)
            self.assertEqual(result["status_code"], 200)
            self.assertEqual(json.loads(result["body"]), {"data": {"available_balance": "1.25"}})
            self.assertNotIn("hidden", json.dumps(result))
            self.assertEqual(seen, [self.providers, self.call])
        seen.clear()
        for invalid in (
            dict(body, auth_index="other"),
            dict(body, auth_index=""),
            dict(body, authIndex="other"),
            dict(body, url="https://other.example.com/user/balance"),
            dict(body, method="POST"),
            dict(body, url=body["url"] + "?q=1"),
            dict(body, header={}),
            dict(body, pool="ocean"),
        ):
            with self.assertRaises(native.NativeError):
                self.bridge(self.call, invalid, serve)
        for invalid in (
            dict(provider, disabled=True),
            {"base-url": "https://["},
            {"base-url": "https://other.example.com"},
        ):
            with patch.dict(provider, invalid), self.assertRaises(native.NativeError):
                self.bridge(self.call, body, serve)
        self.assertNotIn(self.call, seen)
        seen.clear()
        with self.assertRaises(native.NativeError):
            self.bridge(self.call, body, serve, authorized=False)
        self.assertEqual(seen, [])
