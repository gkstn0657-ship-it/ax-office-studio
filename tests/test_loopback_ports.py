"""Offline checks for selecting a pair of private Office listener ports."""
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import call_intake
import phone_setup


class LoopbackPortTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {'AX_CONSOLE_PORT': '8767', 'AX_CALLBACK_PORT': '8768'})
        env.start()
        self.addCleanup(env.stop)
        sockets = patch('socket.socket', side_effect=AssertionError('offline test forbids sockets'))
        sockets.start()
        self.addCleanup(sockets.stop)

    def test_selected_console_uses_loopback_matching_origin_and_original_order(self):
        console = call_intake.Console()
        response = Mock(status=200)
        identity = {'app': 'AX Office', 'instance': hashlib.sha256(str(call_intake.ROOT).encode()).hexdigest()}
        response.read.side_effect = [json.dumps(identity).encode(), b'{"ready":true}',
                                     b'<meta name="ax-token" content="fixture-token">',
                                     b'{"result":{"calls":[]}}']
        with patch('http.client.HTTPConnection') as connect, patch.object(
                call_intake, 'saved_settings', return_value={'AX_VOICE_OPERATOR_TOKEN': 'fixture-local-operator'}):
            connection = connect.return_value
            connection.getresponse.return_value = response
            self.assertEqual(console.state(), {'ready': True})
            self.assertEqual(console.post('list', {}), {'calls': []})
        self.assertEqual(len(connect.call_args_list), 4)
        self.assertTrue(all(call.args[:2] == ('127.0.0.1', 8767) for call in connect.call_args_list))
        sent = connection.request.call_args_list
        self.assertEqual([call.args[1] for call in sent], ['/api/about', '/api/state?order=AX-PO-1128',
                                                            '/', '/api/business-list'])
        self.assertEqual(sent[-1].kwargs['headers']['Origin'], 'http://127.0.0.1:8767')
        self.assertEqual(json.loads(sent[-1].kwargs['body']), {'order': 'AX-PO-1128', 'mode': 'local'})

    def test_console_rejects_other_project_before_requesting_state(self):
        with patch.object(call_intake.Console, '_request', return_value=b'{"app":"AX Office","instance":"other"}') as get:
            with self.assertRaises(call_intake.IntakeError):
                call_intake.Console().state()
        get.assert_called_once_with('/api/about')

    def test_callback_probe_and_tunnel_use_only_the_selected_callback_listener(self):
        identity = hashlib.sha256(str(phone_setup.ROOT).encode()).hexdigest()
        response = io.BytesIO(json.dumps({'app':'AX Office','callback_only':True,'instance':identity}).encode())
        with patch.object(phone_setup, '_callback_open', return_value=response) as opened:
            self.assertTrue(phone_setup.callback_listener_ready())
        self.assertEqual(opened.call_args.args[0], 'http://127.0.0.1:8768/phone/readiness')
        for wrong in ({}, {'instance':'other'}):
            response = io.BytesIO(json.dumps({'app':'AX Office','callback_only':True,**wrong}).encode())
            with patch.object(phone_setup, '_callback_open', return_value=response):
                self.assertFalse(phone_setup.callback_listener_ready())
        process = Mock(stdout=io.StringIO('ready https://test-port.trycloudflare.com\n'))
        process.poll.return_value = None
        with patch.object(phone_setup.shutil, 'which', return_value='fixture-cloudflared.exe'), patch.object(
                phone_setup, 'callback_listener_ready', return_value=True), patch.object(
                phone_setup.subprocess, 'Popen', return_value=process) as spawn:
            self.assertEqual(phone_setup.PhoneTunnel().start_callback_only(), 'https://test-port.trycloudflare.com')
        args = spawn.call_args.args[0]
        self.assertEqual(args[args.index('--url') + 1], 'http://127.0.0.1:8768')
        self.assertFalse(any('8767' in arg for arg in args))

    def test_only_numeric_ports_in_range_are_accepted(self):
        self.assertEqual(phone_setup.loopback_port('8767'), 8767)
        for value in ('0', '65536', '-1', '127.0.0.1:8767', 'example.test', 'http://example.test:8767'):
            with self.subTest(value=value), self.assertRaises((ValueError, phone_setup.SetupError)):
                phone_setup.loopback_port(value)
