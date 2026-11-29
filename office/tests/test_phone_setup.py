"""Setup tests use synthetic credentials, temporary DPAPI files and mocked I/O."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import phone_setup as setup

SID = "AC" + "a" * 32
TOKEN = "unit-test-only-not-a-provider-token"
VALUES = {"TWILIO_ACCOUNT_SID": SID, "TWILIO_AUTH_TOKEN": TOKEN,
          "TWILIO_FROM_NUMBER": "+12025550101", "TWILIO_TEST_TO_NUMBER": "+12025550102",
          "PUBLIC_HTTPS_BASE_URL": "https://callback.example.com"}


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "settings.dpapi"

    def tearDown(self):
        self.temp.cleanup()

    def test_settings_path_is_a_path_outside_repository(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": self.temp.name}):
            path = setup.settings_path()
        self.assertIsInstance(path, Path)
        self.assertEqual(path, Path(self.temp.name) / "AXOffice" / "phone-settings.dpapi")

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_native_dpapi_roundtrip_and_safe_readiness(self):
        receipt = setup.save_settings(VALUES, consent_confirmed=True, path=self.path)
        self.assertTrue(receipt["profile_saved"])
        self.assertFalse(receipt["call_placed"])
        sealed = self.path.read_bytes()
        self.assertNotIn(TOKEN.encode(), sealed)
        self.assertNotIn(VALUES["TWILIO_TEST_TO_NUMBER"].encode(), sealed)
        loaded = setup.read_saved_settings(self.path)
        self.assertEqual(loaded["values"], VALUES)
        env = {"UNRELATED_SETTING": "keep"}
        result = setup.load_into_environment(env=env, path=self.path)
        self.assertTrue(result["configured"])
        self.assertTrue(result["enabled"])
        self.assertEqual(env["UNRELATED_SETTING"], "keep")
        public = json.dumps(result)
        self.assertNotIn(TOKEN, public)
        self.assertNotIn(SID, public)
        self.assertNotIn(VALUES["TWILIO_TEST_TO_NUMBER"], public)
        self.assertFalse(result["provider_account_verified"])

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_partial_settings_or_missing_consent_never_enable_calls(self):
        for consent, url, from_number in ((False, VALUES["PUBLIC_HTTPS_BASE_URL"], VALUES["TWILIO_FROM_NUMBER"]),
                                          (True, "", VALUES["TWILIO_FROM_NUMBER"]),
                                          (True, VALUES["PUBLIC_HTTPS_BASE_URL"], "")):
            with self.subTest(consent=consent, has_url=bool(url), has_from=bool(from_number)):
                setup.save_settings({**VALUES, "PUBLIC_HTTPS_BASE_URL": url, "TWILIO_FROM_NUMBER": from_number},
                                    consent_confirmed=consent, path=self.path)
                env = {}
                setup.load_into_environment(env=env, path=self.path)
                self.assertEqual(env["AX_PHONE_ENABLED"], "0")

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_hot_reload_replaces_only_phone_fields(self):
        setup.save_settings(VALUES, consent_confirmed=True, path=self.path)
        env = {"TWILIO_AUTH_TOKEN": "old-value", "OTHER": "unchanged"}
        setup.load_into_environment(env=env, path=self.path, override=True)
        self.assertEqual(env["TWILIO_AUTH_TOKEN"], TOKEN)
        self.assertEqual(env["OTHER"], "unchanged")

    def test_project_storage_and_multiple_recipients_rejected(self):
        with self.assertRaises(setup.SetupError):
            setup.save_settings(VALUES, path=setup.ROOT / "state-test.dpapi")
        for number in ("+12025550102,+12025550103", "01012345678"):
            with self.assertRaises(setup.SetupError):
                setup.save_settings({**VALUES, "TWILIO_TEST_TO_NUMBER": number}, path=self.path)
        with self.assertRaises(setup.SetupError):
            setup.save_settings({**VALUES, "PUBLIC_HTTPS_BASE_URL": "http://127.0.0.1:8765"}, path=self.path)
        self.assertFalse(self.path.exists())

    def test_missing_profile_and_corrupt_profile_do_not_leak(self):
        self.assertIsNone(setup.read_saved_settings(self.path))
        self.assertIsNone(setup.load_into_environment(path=self.path))
        self.path.write_bytes(TOKEN.encode())
        with self.assertRaises(setup.SetupError) as raised:
            setup.read_saved_settings(self.path)
        self.assertNotIn(TOKEN, str(raised.exception))

    def test_owned_number_lookup_is_get_only_and_voice_filtered(self):
        requests = []
        def get(request):
            requests.append(request)
            return {"incoming_phone_numbers": [
                {"phone_number": "+12025550101", "capabilities": {"voice": True}},
                {"phone_number": "+12025550199", "capabilities": {"voice": False}},
                {"phone_number": "not-a-number", "capabilities": {"voice": True}}]}
        self.assertEqual(setup.owned_voice_numbers(SID, TOKEN, transport=get), ["+12025550101"])
        self.assertEqual(requests[0].method, "GET")
        self.assertIsNone(requests[0].data)
        self.assertTrue(requests[0].full_url.startswith("https://api.twilio.com/"))
        self.assertNotIn(TOKEN, requests[0].full_url)

    def test_provider_pagination_cannot_redirect_credentials(self):
        calls = []
        def get(request):
            calls.append(request)
            return {"incoming_phone_numbers": [], "next_page_uri": "https://other.example.com/steal"}
        with self.assertRaises(setup.SetupError):
            setup.owned_voice_numbers(SID, TOKEN, transport=get)
        self.assertEqual(len(calls), 1)

    def test_provider_transport_errors_do_not_echo_tokens(self):
        def fail(request):
            raise URLError(TOKEN)
        with self.assertRaises(setup.SetupError) as raised:
            setup.owned_voice_numbers(SID, TOKEN, transport=fail)
        self.assertNotIn(TOKEN, str(raised.exception))

    def test_callback_listener_requires_our_callback_only_handshake(self):
        class Response(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *args): self.close()
        with patch.object(setup, "_callback_open", return_value=Response(b'{"app":"AX Office","callback_only":true}')) as opened:
            self.assertTrue(setup.callback_listener_ready())
        self.assertEqual(opened.call_args.args[0], "http://127.0.0.1:8766/phone/readiness")
        with patch.object(setup, "_callback_open", return_value=Response(b'{"app":"other","callback_only":true}')):
            self.assertFalse(setup.callback_listener_ready())

    def test_tunnel_cannot_start_without_credentials_consent_and_callback(self):
        tunnel = setup.PhoneTunnel()
        tunnel.executable = "mock-cloudflared.exe"
        with patch.object(setup.subprocess, "Popen") as spawn:
            with self.assertRaises(setup.SetupError):
                tunnel.start(VALUES, consent_confirmed=False)
            with patch.object(setup, "callback_listener_ready", return_value=False), self.assertRaises(setup.SetupError):
                tunnel.start(VALUES, consent_confirmed=True)
        spawn.assert_not_called()

    def test_tunnel_is_fixed_to_8766_and_stops_only_own_child(self):
        class Process:
            def __init__(self):
                self.stdout = io.StringIO("ready https://unit-test.trycloudflare.com\n")
                self.alive, self.stopped = True, 0
            def poll(self): return None if self.alive else 0
            def terminate(self): self.alive = False; self.stopped += 1
            def wait(self, timeout=None): return 0
        process = Process()
        tunnel = setup.PhoneTunnel()
        tunnel.executable = "mock-cloudflared.exe"
        with patch.object(setup, "callback_listener_ready", return_value=True), patch.object(setup.subprocess, "Popen", return_value=process) as spawn:
            self.assertEqual(tunnel.start(VALUES, consent_confirmed=True), "https://unit-test.trycloudflare.com")
        args = spawn.call_args.args[0]
        self.assertIn("http://127.0.0.1:8766", args)
        self.assertFalse(any("8765" in value for value in args))
        self.assertNotIn(TOKEN, str(args))
        tunnel.stop()
        self.assertEqual(process.stopped, 1)
        self.assertIsNone(tunnel.url)


if __name__ == "__main__":
    unittest.main()
