"""Regression tests for launching from a redirected MSIX AppData directory."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from dorm_electricity import edge


class DesktopSessionTests(unittest.TestCase):
    def setUp(self):
        self.local = Path(r"C:\Test User\AppData\Local")
        self.private = self.local / "Packages/Example.App/LocalCache/Local/ECNUDormElectricity"
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.local)))
        self.enterContext(patch.object(sys, "argv", ["DormElectricity.exe"]))
        self.enterContext(patch.object(sys, "frozen", True, create=True))
        self.directory = Mock(spec=Path)
        self.enterContext(patch.object(edge, "app_dir", return_value=self.directory))
        self.probe = self.enterContext(patch.object(edge, "_write_directory"))
        self.launch = self.enterContext(patch.object(edge.subprocess, "run"))
        self.launch.return_value = subprocess.CompletedProcess([], 0)

    def test_private_cache_relaunches_and_preserves_startup_mode(self):
        self.directory.resolve.return_value = self.local / "ECNUDormElectricity"
        self.probe.return_value = self.private
        for background in (False, True):
            with self.subTest(background=background):
                self.launch.reset_mock()
                self.assertTrue(edge.use_desktop_session(background))
                self.launch.assert_called_once()
                env = self.launch.call_args.kwargs["env"]
                self.assertEqual(env["ECNU_DESKTOP_EXE"], sys.executable)
                expected = "--desktop-session --background" if background else "--desktop-session"
                self.assertEqual(env["ECNU_DESKTOP_ARGS"], expected)

    def test_other_directories_stay_in_current_process(self):
        for directory in (self.local / "ECNUDormElectricity",
                          self.local / "Packages/Example.App/LocalState/ECNUDormElectricity",
                          self.local / "LocalCache/ECNUDormElectricity"):
            with self.subTest(directory=directory):
                self.probe.return_value = directory
                self.assertFalse(edge.use_desktop_session(False))
                self.launch.assert_not_called()

    def test_second_launch_in_private_cache_stops_recursion(self):
        self.probe.return_value = self.private
        with patch.object(sys, "argv", ["DormElectricity.exe", "--desktop-session"]):
            with self.assertRaises(OSError):
                edge.use_desktop_session(False)
        self.launch.assert_not_called()
