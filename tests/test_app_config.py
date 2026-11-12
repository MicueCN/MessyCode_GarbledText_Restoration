"""Keep install data writable and preserve the most recent undo journal."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import app_config


class ApplicationDataTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="repair-app-config-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_data_override_takes_precedence_over_install_location(self):
        destination = self.root / "isolated-data"
        with patch.dict(os.environ, {"MOJIBAKE_REPAIR_DATA_DIR": str(destination),
                                     "LOCALAPPDATA": str(self.root / "profile")}):
            self.assertEqual(app_config.data_dir(), destination.resolve())

    def test_default_data_uses_local_application_data(self):
        profile = self.root / "user-local"
        with patch.dict(os.environ, {"LOCALAPPDATA": str(profile)}):
            os.environ.pop("MOJIBAKE_REPAIR_DATA_DIR", None)
            self.assertEqual(app_config.data_dir(), profile / app_config.APP_ID)

    def legacy_logs(self):
        bundle = self.root / "old-portable"
        logs = bundle / "temp" / "logs"
        logs.mkdir(parents=True)
        state = {"created": "legacy", "operations": [{"kind": "rename", "old": "old.txt", "new": "new.txt"}]}
        (logs / "last_operation.json").write_text(json.dumps(state), encoding="utf-8")
        (logs / "legacy.log").write_bytes(b"operation history\n")
        return bundle, logs, state

    def test_legacy_migration_preserves_journal_and_original_files(self):
        bundle, old_logs, state = self.legacy_logs()
        data = self.root / "user-data"
        before = {path.name: path.read_bytes() for path in old_logs.iterdir()}
        with patch.object(app_config, "bundle_dir", return_value=bundle), \
             patch.object(app_config, "data_dir", return_value=data):
            app_config.migrate_legacy_logs()
        new_logs = data / "logs"
        self.assertEqual(json.loads((new_logs / "last_operation.json").read_text(encoding="utf-8")), state)
        self.assertEqual((new_logs / "legacy.log").read_bytes(), b"operation history\n")
        self.assertEqual({path.name: path.read_bytes() for path in old_logs.iterdir()}, before)

    def test_migration_does_not_replace_a_newer_undo_journal(self):
        bundle, old_logs, _ = self.legacy_logs()
        data = self.root / "user-data"
        logs = data / "logs"
        logs.mkdir(parents=True)
        newer_state = b'{"created":"newer","operations":[]}'
        (logs / "last_operation.json").write_bytes(newer_state)
        with patch.object(app_config, "bundle_dir", return_value=bundle), \
             patch.object(app_config, "data_dir", return_value=data):
            app_config.migrate_legacy_logs()
        self.assertEqual((logs / "last_operation.json").read_bytes(), newer_state)
        self.assertEqual(list(logs.iterdir()), [logs / "last_operation.json"])
        self.assertTrue((old_logs / "last_operation.json").is_file())
