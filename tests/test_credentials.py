"""Windows integration tests. Use unique, synthetic app accounts only."""

import os
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from dorm_electricity import credentials
from dorm_electricity.webview_session import _profile


@unittest.skipUnless(os.name == "nt", "Windows Credential Manager required")
class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.student = "test-" + uuid.uuid4().hex
        self.assertFalse(credentials.has_login(self.student))
        self.addCleanup(credentials.delete_login, self.student)

    def test_delete_is_idempotent_and_account_specific(self):
        self.assertFalse(credentials.has_login(""))
        credentials.save_login(self.student, "synthetic")
        self.assertTrue(credentials.has_login(self.student))
        self.assertFalse(credentials.has_login(self.student + "-other"))
        credentials.delete_login(self.student)
        self.assertFalse(credentials.has_login(self.student))
        credentials.delete_login(self.student)

    def test_invalid_input_rejected_without_echoing_it(self):
        for password in ("", None, "example\0invalid", "example\r", "\nexample", "example" * 200):
            with self.subTest(length=len(password or "")):
                with self.assertRaises(ValueError) as exc:
                    credentials.save_login(self.student, password)
                self.assertNotIn("example", str(exc.exception))
        self.assertFalse(credentials.has_login(self.student))

    def test_host_reads_only_the_matching_profile_and_rejects_mismatched_username(self):
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        if not compiler.is_file():
            self.skipTest("C# compiler unavailable")
        source = Path(__file__).resolve().parents[1] / "webview_host/CampusCredential.cs"
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        probe, exe = directory / "Probe.cs", directory / "Probe.exe"
        # No output, and only synthetic test constants go into this temporary probe.
        probe.write_text(r"""
class Probe {
    static int Main(string[] args) {
        string student, password;
        bool found = CampusCredential.TryRead(args[0], out student, out password);
        if (args.Length == 1) return !found && student == null && password == null ? 0 : 1;
        return found && student == args[1] && password == " 密码🔑'\"\\ " ? 0 : 2;
    }
}
""", encoding="utf-8")
        subprocess.run([compiler, "/nologo", "/platform:x64", "/codepage:65001", f"/out:{exe}",
                        source, probe], check=True, timeout=20)
        profile = directory / _profile(self.student).name
        credentials.save_login(self.student, "replace me")
        credentials.save_login(self.student, " 密码🔑'\"\\ ")
        subprocess.run([exe, profile, self.student], check=True, timeout=10)
        subprocess.run([exe, directory / "invalid-profile"], check=True, timeout=10)
        target = credentials._target(self.student)
        with patch.object(credentials, "_target", return_value=target):
            credentials.save_login(self.student + "-other", "synthetic")
        self.assertFalse(credentials.has_login(self.student))
        subprocess.run([exe, profile], check=True, timeout=10)
        credentials.delete_login(self.student)
        subprocess.run([exe, profile], check=True, timeout=10)
