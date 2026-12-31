"""Language coverage for each shipped entry point, including lazy-loaded scripts."""

import ast
from contextlib import redirect_stdout
from html.parser import HTMLParser
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest import TestCase

from cpa_deck.assets import LOCALES, PACKAGE, WEB, asset_bytes
from cpa_deck.http import asset
from tools.export_ui import export


HAN = re.compile(r"[\u3400-\u9fff]")
TOKEN = re.compile(r"\{[0-9]+\}")
CALL = re.compile(r"""deckT\(\s*("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')""")


class Labels(HTMLParser):
    def __init__(self):
        super().__init__()
        self.keys = set()

    def handle_data(self, data):
        if HAN.search(data):
            self.keys.add(data.strip())

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if (
                name in {"aria-label", "aria-description", "alt", "title", "placeholder", "value"}
                and value
            ):
                self.handle_data(value)


class Messages(ast.NodeVisitor):
    def __init__(self):
        self.keys = set()

    def visit_JoinedStr(self, node):
        parts = []
        index = 0
        for part in node.values:
            if isinstance(part, ast.FormattedValue):
                parts.append("{" + str(index) + "}")
                index += 1
                self.visit(part.value)
            else:
                parts.append(part.value)
        self.visit_Constant(ast.Constant("".join(parts)))

    def visit_Constant(self, node):
        if isinstance(node.value, str) and HAN.search(node.value):
            slots = iter(range(node.value.count("{}")))
            key = re.sub(r"\{\}", lambda _: "{" + str(next(slots)) + "}", node.value)
            self.keys.add(key.strip())


def phrases(area, entry):
    source = asset_bytes(area, entry).decode("utf8")
    if entry in {"admins.js", "upstream.js"}:
        extra = json.JSONDecoder().raw_decode(source.split("deckLocale.withLabels(", 1)[1])[0]
        base = phrases(area, "app.js")
        assert not base.keys() & extra.keys()
        return {**base, **extra}
    return json.JSONDecoder().raw_decode(source.split("const phrases = ", 1)[1])[0]


class LanguageTests(TestCase):
    def test_value_placeholders_and_language(self):
        def no_duplicates(rows):
            self.assertEqual(len(dict(rows)), len(rows))
            return dict(rows)

        catalog = json.loads((LOCALES / "en.json").read_bytes(), object_pairs_hook=no_duplicates)
        for section in catalog.values():
            for key, value in section.items():
                self.assertTrue(value.strip(), key)
                self.assertNotRegex(value, HAN, key)
                self.assertCountEqual(TOKEN.findall(key), TOKEN.findall(value), key)
                self.assertNotIn("[s]", re.sub(r"\{\d+\} ([\w -]+?)\[s\]", "", value), key)

    def test_each_entry_has_its_labels(self):
        for area, entry, files in (
            (
                "internal",
                "app.js",
                [
                    "index.html",
                    "app.js",
                    "budget-cycle.js",
                    "members.js",
                    "batch-limits.js",
                    "workspace.js",
                ],
            ),
            ("internal", "admins.js", ["admins.js"]),
            ("internal", "upstream.js", ["upstream.js"]),
            ("internal", "pool-select.js", ["pool-select.html", "pool-select.js"]),
            ("public", "app.js", ["index.html", "app.js"]),
        ):
            labels = Labels()
            if entry == "app.js":
                files.extend(
                    [
                        "../shared/ranking.js",
                        "../shared/reset-notice.js",
                        "../shared/pool-status.js",
                    ]
                )
            for file in files:
                source = (WEB / area / file).read_text(encoding="utf8")
                if file.endswith(".html"):
                    labels.feed(source)
                else:
                    keys = CALL.findall(source)
                    self.assertEqual(len(keys), source.count("deckT("), file)
                    labels.keys.update(map(ast.literal_eval, keys))
            self.assertEqual(labels.keys - phrases(area, entry).keys(), set(), (area, entry))

    def test_server_messages_in_console(self):
        messages, installer = Messages(), Messages()
        for source in PACKAGE.rglob("*.py"):
            if source.name in {"guide.py", "first_install.py"}:
                # Browser strings use paired literals. Terminal prompts are bilingual by design.
                for node in ast.walk(ast.parse(source.read_bytes())):
                    if (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Name)
                        and node.func.id == "t"
                    ):
                        if len(node.args) == 1 and isinstance(node.args[0], ast.Starred):
                            continue
                        self.assertEqual(len(node.args), 2)
                        for value in node.args:
                            self.assertIsInstance(value, ast.Constant)
                            self.assertIsInstance(value.value, str)
                continue
            collector = installer if source == PACKAGE / "managed" / "setup.py" else messages
            collector.visit(ast.parse(source.read_bytes()))
        self.assertEqual(messages.keys - phrases("internal", "app.js").keys(), set())
        # The short-lived installer has a separate server-rendered dictionary and language switch.
        catalog = json.loads((LOCALES / "en.json").read_bytes())
        self.assertEqual(installer.keys, set(catalog["setup"]) | {"中文"})

    def test_export_and_http_share_runtime(self):
        # The owner-only editor is fetched on demand, including its longer help text.
        grant = "通过 OAuth 添加账号。按服务选择浏览器回调或设备码，无需上传凭据文件。"
        self.assertNotIn("导入凭据还需开启「编辑和启停账号」。", phrases("internal", "admins.js"))
        self.assertNotIn(grant, phrases("internal", "app.js"))
        self.assertIn(grant, phrases("internal", "admins.js"))
        with TemporaryDirectory() as target, redirect_stdout(StringIO()):
            export(target, "https://usage.example.com", access_group="Example Group")
            for area, entry in (
                ("public", "app.js"),
                ("internal", "app.js"),
                ("internal", "pool-select.js"),
            ):
                served, _ = asset(area, entry)
                self.assertEqual(served, (Path(target) / area / entry).read_bytes())
                self.assertEqual(served.count(b"const deckLocale ="), 1)
                self.assertEqual(served.count(b"const deckResetNotice ="), int(entry == "app.js"))
                self.assertEqual(served.count(b"const deckPages ="), int(area == "internal"))
                if area == "public":
                    self.assertNotIn(b"deckShellCheck", served)
                    self.assertNotIn(b"/ops-api/account-security", served)
                    self.assertNotIn(b"/ops-pool-api/", served)
                    self.assertNotIn(b"/admin/", served)
                self.assertNotIn(b"/* ENGLISH */", served)
                self.assertNotIn(b"Example Group", served)
                if area == "public" or entry == "pool-select.js":
                    self.assertNotIn("已删除 CPA Key", phrases(area, entry))
                    self.assertNotIn("预算周期未确认", phrases(area, entry))
            self.assertEqual(len(list(Path(target).glob("*/*"))), 17)
            for area in ("internal", "public"):
                ui = Path(target) / area
                html = (ui / "index.html").read_bytes()
                self.assertEqual(html.count(b'id="codexResetNotice"'), 1)
                self.assertIn(b".codex-reset-notice", (ui / "styles.css").read_bytes())
                self.assertNotIn(b"/api/codex/v1/status", (ui / "app.js").read_bytes())
            for name in ("index.html", "app.js", "workspace.js"):
                bundle = (Path(target) / "internal" / name).read_bytes()
                self.assertEqual(bundle.count(b"window.deckShellCheck = true;"), 1)
                self.assertNotIn(b"/* deck-shell */", bundle)
            chooser = (Path(target) / "internal/pool-select.html").read_bytes()
            self.assertIn(
                b'hidden class="portal-login-help" href="/ops-api/account-security"', chooser
            )
