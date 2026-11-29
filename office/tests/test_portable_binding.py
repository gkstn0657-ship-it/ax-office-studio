"""A checkout can opt in to the Codex calendar without overwriting a prior event."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import calendar_handoff
from phone_calendar import PhoneCalendarError


class PortableBindingTests(unittest.TestCase):
    def test_bind_idempotently_preserves_event_and_rejects_unrecognized_files(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
                sys, 'argv', ['calendar_handoff.py', '--data', directory, 'bind']):
            path = Path(directory) / 'phone-calendar-bind.json'
            self.assertFalse(calendar_handoff.main()['google_request_sent'])
            binding = json.loads(path.read_text(encoding='utf-8'))
            binding['event_id'] = 'existing-test-event'
            path.write_text(json.dumps(binding), encoding='utf-8')
            original = path.read_bytes()
            calendar_handoff.main()
            self.assertEqual(path.read_bytes(), original)
            path.write_text('{"calendar_id":"other"}', encoding='utf-8')
            with self.assertRaises(PhoneCalendarError):
                calendar_handoff.main()
            self.assertEqual(path.read_text(encoding='utf-8'), '{"calendar_id":"other"}')
