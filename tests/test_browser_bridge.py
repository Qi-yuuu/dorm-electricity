"""Verify the Edge-only bridge using a temporary directory and a mock registry."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from dorm_electricity import edge


class BrowserBridgeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.enterContext(patch.dict(os.environ, {
            "LOCALAPPDATA": temp.name, "ProgramFiles": temp.name, "ProgramFiles(x86)": temp.name,
        }))

    def test_preserve_existing_edge_directory_manifest_and_extension_id(self):
        create = self.enterContext(patch.object(edge.winreg, "CreateKeyEx", return_value=MagicMock()))
        write = self.enterContext(patch.object(edge.winreg, "SetValueEx"))
        self.enterContext(patch.object(edge.winreg, "OpenKey", side_effect=FileNotFoundError))
        ext = edge.prepare_bridge()
        self.assertTrue((ext / "manifest.json").is_file())
        expected_dir = self.directory / "ECNUDormElectricity"
        self.assertEqual(ext, (expected_dir / "extension").resolve())
        create.assert_called_once_with(edge.winreg.HKEY_CURRENT_USER, edge.EDGE_HOST_KEY, 0, edge.winreg.KEY_WRITE)
        write.assert_called_once()
        path = Path(write.call_args.args[-1])
        self.assertEqual(path, expected_dir / "native-host.json")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["allowed_origins"],
                         ["chrome-extension://djogcienambmbpfgacajmdjabpbpepjc/"])

    def test_cleanup_only_our_old_default_value(self):
        registry = edge.winreg
        key = MagicMock()
        opened = self.enterContext(patch.object(registry, "OpenKey", return_value=key))
        lookup = self.enterContext(patch.object(registry, "QueryValueEx"))
        info = self.enterContext(patch.object(registry, "QueryInfoKey"))
        remove_value = self.enterContext(patch.object(registry, "DeleteValue"))
        remove_key = self.enterContext(patch.object(registry, "DeleteKey"))
        manifest = self.directory / "native-host.json"
        lookup.return_value = (str(self.directory / "another-app" / "native-host.json"), registry.REG_SZ)
        edge._remove_previous_registration(manifest)
        remove_value.assert_not_called()
        remove_key.assert_not_called()
        lookup.return_value = (str(manifest), registry.REG_SZ)
        info.return_value = (0, 1, 0)
        edge._remove_previous_registration(manifest)
        remove_value.assert_called_once_with(key.__enter__.return_value, "")
        remove_key.assert_not_called()
        info.return_value = (0, 0, 0)
        edge._remove_previous_registration(manifest)
        path = rf"Software\Google\Chrome\NativeMessagingHosts\{edge.HOST}"
        remove_key.assert_called_once_with(registry.HKEY_CURRENT_USER, path)
        self.assertTrue(all(call.args[:2] == (registry.HKEY_CURRENT_USER, path)
                            for call in opened.call_args_list))

    def test_launcher_only_opens_edge(self):
        self.enterContext(patch.object(edge.winreg, "OpenKey", side_effect=FileNotFoundError))
        spawn = self.enterContext(patch.object(edge.subprocess, "Popen"))
        executable = self.directory / "Microsoft/Edge/Application/msedge.exe"
        executable.parent.mkdir(parents=True)
        executable.touch()
        edge.show_installation()
        self.assertEqual(spawn.call_args.args[0], [str(executable), "edge://extensions/"])
        token = "a" * 32
        edge.launch_query(token)
        self.assertEqual(spawn.call_args.args[0], [str(executable), edge.ORIGIN + "query.html#" + token])
        executable.unlink()  # A dummy executable in the temporary directory.
        other = self.directory / "Google/Chrome/Application/chrome.exe"
        other.parent.mkdir(parents=True)
        other.touch()
        spawn.reset_mock()
        with self.assertRaisesRegex(FileNotFoundError, "Edge"):
            edge.launch_query("a" * 32)
        spawn.assert_not_called()
