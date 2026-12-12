"""Consent and retry state for the current WebView2 account. No password in SQLite."""

import hashlib
import sqlite3

from . import credentials, store


class SavedLogin:
    def __init__(self, student_id):
        self.student_id = student_id
        self.identifier = hashlib.sha256(student_id.encode()).hexdigest()
        self.enabled = self.blocked = self.pending = False
        state = store.get_setting("webview_login")
        if student_id and isinstance(state, dict) and state.get("account") == self.identifier:
            self.enabled = True
            try:
                self.blocked = state.get("blocked") is not False or not credentials.has_login(student_id)
            except OSError:
                # Keep the delete/update controls available if Windows cannot open the vault.
                self.blocked = True

    def _record(self, blocked, *, resume=False):
        settings = {"webview_login": {"account": self.identifier, "blocked": blocked}}
        if resume:
            settings["webview_pause_reason"] = ""
        store.set_settings(settings)
        self.enabled, self.blocked = True, blocked

    def save(self, password):
        # Do not enable a previously blocked password on a failed replacement.
        credentials.save_login(self.student_id, password)
        try:
            self._record(False, resume=True)
        except (OSError, sqlite3.Error):
            if not self.enabled:
                credentials.delete_login(self.student_id)
            raise
        self.pending = False

    def forget(self):
        if self.enabled:
            credentials.delete_login(self.student_id)
            self.enabled = self.blocked = self.pending = False
            store.set_setting("webview_login", None)

    def authorize(self):
        if not self.enabled or self.blocked:
            return False
        # Commit BEFORE handing off to the host. A crash, cancelled request or
        # failed sign-in must never cause a password retry on the next boot.
        try:
            self._record(True)
        except (OSError, sqlite3.Error):
            return False
        self.pending = True
        return True

    def finish(self, success):
        if self.pending and success:
            self._record(False)
        self.pending = False
