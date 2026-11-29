"""Contracts for the native owner-test setup, using only synthetic Windows data."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import business_desk
import business_setup_ui as setup
import call_intake
from vonage_voice import VoiceError


@unittest.skipUnless(os.name == 'nt', 'Windows DPAPI')
class OwnerTrialSetupTests(unittest.TestCase):
    number = '+821055550123'
    other = '+821055550124'
    secret = 'offline-fixture-signature-secret'

    @classmethod
    def setUpClass(cls):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.fixture_pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        nonce = 'ab' * 16
        self.env = {
            'LOCALAPPDATA': temp.name,
            'VONAGE_APPLICATION_ID': '11111111-2222-4333-8444-555555555555',
            'VONAGE_API_KEY': '12345678',
            'AX_TRIAL_NUMBER_NONCE': nonce,
            'AX_TRIAL_NUMBER_SHA256': hashlib.sha256((nonce + ':' + self.number).encode('ascii')).hexdigest(),
        }
        isolate = patch.dict(os.environ, self.env)
        isolate.start()
        self.addCleanup(isolate.stop)
        block_network = patch('socket.socket', side_effect=AssertionError('offline setup forbids sockets'))
        self.network = block_network.start()
        self.addCleanup(block_network.stop)
        block_processes = patch('subprocess.Popen', side_effect=AssertionError('setup must not start a tunnel or browser'))
        block_processes.start()
        self.addCleanup(block_processes.stop)
        self.key = Path(temp.name) / 'AXOffice' / 'vonage-voice-app' / 'private.pem'
        self.key.parent.mkdir(parents=True)
        self.key.write_bytes(self.fixture_pem)

    def save(self, number=None):
        return setup.save_owner_trial(self.secret, self.number if number is None else number, True, self.env)

    def test_domestic_number_creates_encrypted_trial_profile_and_an_unreserved_request(self):
        self.assertEqual(setup.reserved_owner_number(), '')
        self.save('010-5555-0123')
        profile = business_desk.saved_settings()
        self.assertEqual(profile['VONAGE_ACCOUNT_MODE'], 'trial')
        self.assertEqual(profile['VONAGE_TRIAL_REGISTERED_NUMBER'], self.number)
        self.assertEqual(profile['VONAGE_SIGNATURE_SECRET'], self.secret)
        self.assertEqual(profile['VONAGE_PUBLIC_BASE_URL'], 'auto')
        self.assertEqual(profile['VONAGE_APPLICATION_ID'], self.env['VONAGE_APPLICATION_ID'])
        self.assertEqual(profile['VONAGE_API_KEY'], self.env['VONAGE_API_KEY'])
        self.assertEqual(Path(profile['VONAGE_PRIVATE_KEY_FILE']), self.key)
        self.assertGreaterEqual(len(profile['AX_VOICE_OPERATOR_TOKEN']), 16)
        self.assertEqual(setup.reserved_owner_number(), self.number)
        self.assertTrue(call_intake.status()['recipient_saved'])
        self.assertFalse(call_intake.status()['dispatch_attempted'])
        for path in (business_desk.profile_path(), call_intake.private_path()):
            for plain in (self.secret.encode(), self.number[1:].encode(), profile['AX_VOICE_OPERATOR_TOKEN'].encode()):
                self.assertNotIn(plain, path.read_bytes())
        self.network.assert_not_called()

    def test_approved_intake_is_reused_without_retyping_or_replacing_the_recipient(self):
        call_intake.designate(self.number, '기존 테스트 담당자', '기존 일정 조율', True)
        draft = call_intake._load()
        self.assertEqual(setup.reserved_owner_number(), self.number)
        with self.assertRaises((ValueError, VoiceError)):
            self.save(self.other)
        self.assertFalse(business_desk.profile_path().exists())
        self.save('')
        first = business_desk.profile_path().read_bytes()
        with self.assertRaises((ValueError, VoiceError)):
            self.save('')
        self.assertEqual(call_intake._load(), draft)
        self.assertEqual(business_desk.profile_path().read_bytes(), first)
        self.network.assert_not_called()

    def test_invalid_or_unconfirmed_setup_creates_no_profile_and_keeps_the_draft(self):
        call_intake.designate(self.number, '기존 테스트 담당자', '기존 일정 조율', True)
        draft = call_intake._load()
        invalid = [
            ('empty signature', '', self.number, True, self.env),
            ('consent pending', self.secret, self.number, False, self.env),
            ('different recipient', self.secret, self.other, True, self.env),
            ('missing application', self.secret, self.number, True, {**self.env, 'VONAGE_APPLICATION_ID': ''}),
            ('missing account', self.secret, self.number, True, {**self.env, 'VONAGE_API_KEY': ''}),
            ('invalid nonce', self.secret, self.number, True, {**self.env, 'AX_TRIAL_NUMBER_NONCE': ''}),
            ('unverified digest', self.secret, self.number, True, {**self.env, 'AX_TRIAL_NUMBER_SHA256': '0' * 64}),
        ]
        for reason, secret, number, consent, env in invalid:
            with self.subTest(reason=reason):
                with self.assertRaises((ValueError, VoiceError)):
                    setup.save_owner_trial(secret, number, consent, env)
                self.assertFalse(business_desk.profile_path().exists())
                self.assertEqual(call_intake._load(), draft)
        self.key.unlink()
        with self.assertRaises((ValueError, VoiceError, OSError)):
            self.save()
        self.assertFalse(business_desk.profile_path().exists())
        self.assertEqual(call_intake._load(), draft)
        self.network.assert_not_called()

    def test_new_number_must_match_dashboard_commitment_before_creating_a_profile(self):
        with self.assertRaises((ValueError, VoiceError)):
            self.save(self.other)
        self.assertFalse(business_desk.profile_path().exists())
        self.assertEqual(call_intake._load(), {})
        self.network.assert_not_called()

    def test_intake_write_failure_cannot_leave_an_enabled_profile(self):
        with patch.object(call_intake, '_store', side_effect=OSError('simulated local write failure')):
            with self.assertRaises((ValueError, VoiceError, OSError)):
                self.save()
        self.assertFalse(business_desk.profile_path().exists())
        self.assertEqual(call_intake._load(), {})
        self.save()
        self.assertTrue(call_intake.status()['recipient_saved'])
        self.network.assert_not_called()

    def test_reserved_intake_cannot_be_reused_to_create_a_profile(self):
        call_intake.designate(self.number, '기존 테스트 담당자', '기존 일정 조율', True)
        draft = call_intake._update(lambda old: {**old, 'release': '2030-01-02', 'dispatch_status': 'submitted'})
        with self.assertRaises((ValueError, VoiceError)):
            self.save('')
        self.assertFalse(business_desk.profile_path().exists())
        self.assertEqual(call_intake._load(), draft)
        self.network.assert_not_called()

    def test_existing_profile_is_never_opened_or_replaced(self):
        profile = business_desk.profile_path()
        profile.write_bytes(b'fixture existing opaque profile')
        with patch.object(business_desk, 'saved_settings', side_effect=AssertionError('must not load saved profile')):
            with self.assertRaises((ValueError, VoiceError)):
                self.save()
        self.assertEqual(profile.read_bytes(), b'fixture existing opaque profile')
        self.assertEqual(call_intake._load(), {})
        self.network.assert_not_called()


if __name__ == '__main__':
    unittest.main()
