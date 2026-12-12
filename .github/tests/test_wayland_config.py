import hashlib
import importlib.util
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[2] / "root"
SPEC = importlib.util.spec_from_file_location("migrate_wayland_config", ROOT / "scripts/migrate-wayland-config.py")
CONFIG = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CONFIG)
RULE = next(
    line.strip() for line in (ROOT / "etc/xdg/openbox/rc.xml").read_bytes().splitlines()
    if b'type="utility"' in line
)


class WaylandConfigTests(unittest.TestCase):
    def test_focus_rule_precedes_general_rules(self):
        original = (b'<labwc_config><!-- <applications/> -->\n'
                    b'<applications><application class="*"/></applications></labwc_config>')
        updated = CONFIG.insert_search_rule(original, RULE)
        rules = ET.fromstring(updated).findall("./applications/application")
        self.assertEqual(rules[0].attrib, {"class": "wechat", "type": "utility", "title": "wechat"})
        self.assertEqual(rules[0].findtext("focus"), "no")
        self.assertEqual(rules[1].get("class"), "*")
        self.assertIn(b'<!-- <applications/> -->', updated)
        self.assertEqual(CONFIG.insert_search_rule(updated, RULE), updated)

    def test_empty_and_missing_applications_section(self):
        for original in (b'<labwc_config/>', b'<labwc_config><applications/></labwc_config>',
                         b'<labwc_config><applications></applications></labwc_config>'):
            with self.subTest(original=original):
                updated = CONFIG.insert_search_rule(original, RULE)
                self.assertEqual(ET.fromstring(updated).findtext("./applications/application/focus"), "no")

    def test_preserves_explicit_popup_focus_policy(self):
        original = (b'<openbox_config xmlns="http://openbox.org/3.4/rc"><applications>'
                    b'<application name="wechat" type="utility"><focus>yes</focus></application>'
                    b'</applications></openbox_config>')
        self.assertEqual(CONFIG.insert_search_rule(original, RULE), original)

    def test_rule_in_first_applications_block_takes_precedence(self):
        wildcard = b'<application class="*"><maximized>yes</maximized></application>'
        stale_rule = b'<application class="wechat" type="utility"><focus>no</focus></application>'
        for sections in (wildcard + b'</applications><applications>' + stale_rule, wildcard + stale_rule):
            with self.subTest(sections=sections):
                original = b'<labwc_config><applications>' + sections + b'</applications></labwc_config>'
                updated = CONFIG.insert_search_rule(original, RULE)
                first_rule = ET.fromstring(updated).find('./applications/application')
                self.assertEqual(first_rule.attrib, {"class": "wechat", "type": "utility", "title": "wechat"})
                self.assertEqual(first_rule.findtext("focus"), "no")
                self.assertIn(stale_rule, updated)
                self.assertEqual(CONFIG.insert_search_rule(updated, RULE), updated)

    def test_only_stock_legacy_autostart_is_replaced(self):
        script = b'#!/bin/bash\nnohup /usr/bin/wechat --ozone-platform=wayland &\n'
        known = {hashlib.sha256(script).hexdigest()}
        with tempfile.TemporaryDirectory() as directory, patch.object(CONFIG, "LEGACY_AUTOSTART", known):
            installed = Path(directory) / "autostart"
            defaults = ROOT / "defaults/autostart"
            installed.write_bytes(script + b'echo custom\n')
            CONFIG.migrate_autostart(installed, defaults)
            self.assertTrue(installed.read_bytes().endswith(b'echo custom\n'))
            installed.write_bytes(script.replace(b'\n', b'\r\n'))
            CONFIG.migrate_autostart(installed, defaults)
            self.assertEqual(installed.read_bytes(), defaults.read_bytes())

    def test_wechat_wrapper_preserves_argv_zero_for_window_identity(self):
        source = (ROOT / 'usr/bin/wechat').read_text().replace('/usr/bin/wechat-real', shlex.quote(sys.executable))
        probe = 'import os, sys; print(os.environ["QT_QPA_PLATFORM"], sys.orig_argv[0], sys.argv[1], sep="\\n")'
        actual = subprocess.check_output(
            ["bash", "-c", source, "bash", "-c", probe, "two words"], env={}, text=True,
        )
        self.assertEqual(actual.splitlines(), ["xcb", "/usr/bin/wechat", "two words"])

    def test_renderer_wrapper_passes_browser_and_backend_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "real"
            executable.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            executable.chmod(0o755)
            browser = "opt/wechat/RadiumWMPF/runtime/WeChatAppEx"
            source = (ROOT / browser).read_text().replace(f"/{browser}.bin", str(executable))
            actual = subprocess.check_output(
                ["sh", "-c", source, "sh", "two words"], env={}, text=True,
            )
            self.assertEqual(actual.splitlines(), ["--no-sandbox", "two words", "--ozone-platform=x11"])
