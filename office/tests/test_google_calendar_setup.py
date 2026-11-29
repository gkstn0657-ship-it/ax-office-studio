"""Calendar-only native setup contracts; browser, OAuth and HTTP are fake."""
from contextlib import contextmanager
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import google_calendar_setup as setup
from google_io import GoogleConfig, GoogleIOError, HTTPResponse, SCOPES, authorize_desktop
from phone_calendar import PhoneCalendar, _BoundCalendarGoogle, MARKER


class CalendarSetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name);self.workspace=self.base/'workspace';self.workspace.mkdir()
        self.local=self.base/'local-appdata';self.local.mkdir()
        self.selected=self.base/'selected-desktop.json'
        self.selected.write_text(json.dumps({'installed':{'client_id':'offline-test.apps.googleusercontent.com','client_secret':'offline-fixture-secret'}}),encoding='utf-8')
        self.calls=[]
        def authorize(cfg,*,scopes):
            self.calls.append((cfg,scopes))
            cfg.token_file.write_text(json.dumps({'access_token':'fake-access-only','refresh_token':'fake-refresh-only','scope':' '.join(scopes),'expires_at':9999999999}),encoding='utf-8')
            return {'authorized':True}
        self.authorize=authorize

    def connect(self,authorize=None):
        return setup.connect_calendar(self.selected,workspace_root=self.workspace,local_appdata=self.local,authorize=authorize or self.authorize)

    def discover(self):
        return setup.discover_calendar_authorization(self.workspace,local_appdata=self.local)

    def test_no_app_or_wrong_app_never_starts_authorization(self):
        with self.assertRaises(GoogleIOError):setup.connect_calendar(None,workspace_root=self.workspace,local_appdata=self.local,authorize=self.authorize)
        self.selected.write_text(json.dumps({'web':{'client_id':'test','client_secret':'fixture'}}),encoding='utf-8')
        with self.assertRaises(GoogleIOError):self.connect()
        self.assertEqual(self.calls,[])
        self.assertIsNone(self.discover())

    def test_user_selected_app_authorizes_calendar_only_and_stores_outside_project(self):
        result=self.connect()
        self.assertTrue(result['authorized']);self.assertFalse(result['event_created'])
        self.assertFalse(result['credentials_returned'])
        cfg,scopes=self.calls[0]
        self.assertEqual(scopes,(setup.CALENDAR_SCOPE,))
        self.assertFalse(cfg.token_file.resolve().is_relative_to(self.workspace))
        discovered=self.discover()
        self.assertEqual(discovered['token_file'],cfg.token_file)
        self.assertTrue(discovered['oauth_client_file'].is_file())
        profile=(setup.settings_root(self.local)/'profile.json').read_text(encoding='utf-8')
        self.assertNotIn('offline-fixture-secret',profile)
        self.assertNotIn('fake-access-only',profile)
        self.assertNotIn('client_id',profile)

    def test_discovery_requires_our_completed_profile_not_arbitrary_tokens(self):
        root=setup.settings_root(self.local);root.mkdir(parents=True)
        (root/'token.json').write_text('{"access_token":"arbitrary"}')
        self.assertIsNone(self.discover())
        (root/'profile.json').write_text(json.dumps({'marker':'other','consent_completed':True,'generation':'a'*24,'scopes':[setup.CALENDAR_SCOPE]}))
        self.assertIsNone(self.discover())

    def test_discovery_reads_no_token_or_client_values(self):
        self.connect()
        original=Path.read_text
        def guarded(path,*args,**kwargs):
            if path.name in ('token.json','desktop-client.json'):raise AssertionError('discovery read a secret')
            return original(path,*args,**kwargs)
        with patch.object(Path,'read_text',guarded):
            self.assertIsNotNone(self.discover())

    def test_denied_reauthorization_preserves_previous_completed_profile(self):
        self.connect()
        previous=self.discover();profile=setup.settings_root(self.local)/'profile.json';saved=profile.read_bytes()
        def denied(*_args,**_kwargs):raise RuntimeError('fixture-secret-provider-error')
        with self.assertRaises(GoogleIOError) as caught:self.connect(denied)
        self.assertNotIn('fixture-secret',str(caught.exception))
        self.assertEqual(profile.read_bytes(),saved)
        self.assertEqual(self.discover()['token_file'],previous['token_file'])

    def test_broader_gmail_or_drive_grants_are_not_automatically_adopted(self):
        def broad(cfg,*,scopes):
            cfg.token_file.write_text(json.dumps({'access_token':'fake','refresh_token':'fake','scope':setup.CALENDAR_SCOPE+' https://www.googleapis.com/auth/gmail.send'}))
            return {'authorized':True}
        with self.assertRaises(GoogleIOError):self.connect(broad)
        self.assertIsNone(self.discover())

    def test_profile_cannot_redirect_to_arbitrary_credentials_or_inside_project(self):
        self.connect()
        profile=setup.settings_root(self.local)/'profile.json'
        payload=json.loads(profile.read_text(encoding='utf-8'));payload['generation']='../../other'
        profile.write_text(json.dumps(payload))
        self.assertIsNone(self.discover())
        with self.assertRaises(GoogleIOError):
            setup.connect_calendar(self.selected,workspace_root=self.workspace,local_appdata=self.workspace,authorize=self.authorize)

    def test_phone_calendar_detects_completed_profile_but_preserves_explicit_env(self):
        self.connect()
        data=self.workspace/'data';data.mkdir()
        (data/'phone-calendar-bind.json').write_text(json.dumps({'calendar_id':'primary','marker':MARKER,'connector_enabled':True}))
        bridge=PhoneCalendar(data)
        names=('AX_PHONE_CALENDAR_LIVE','AX_PHONE_CALENDAR_TOKEN_FILE','AX_PHONE_CALENDAR_OAUTH_CLIENT_FILE')
        with patch.dict(os.environ,{'LOCALAPPDATA':str(self.local)}):
            for name in names:os.environ.pop(name,None)
            status=bridge.status()
            self.assertEqual(status['oauth_source'],'desktop_consent_profile')
            self.assertEqual(status['mode'],'desktop_oauth_bound_event')
            self.assertFalse(status['external_calendar_verified'])
            with patch.dict(os.environ,{'AX_PHONE_CALENDAR_LIVE':'0'}):
                self.assertEqual(bridge.status()['mode'],'codex_connector_after_approval')
                self.assertEqual(bridge.status()['oauth_source'],'explicit_environment')
            explicit=self.base/'explicit-token.json'
            with patch.dict(os.environ,{'AX_PHONE_CALENDAR_LIVE':'1','AX_PHONE_CALENDAR_TOKEN_FILE':str(explicit)}):
                values=bridge._runtime_settings()
                self.assertEqual(values['token_file'],str(explicit))
                self.assertIsNone(values['oauth_client_file'])

    def test_fresh_workspace_uses_only_its_calendar_consent_for_the_first_event(self):
        bridge=PhoneCalendar(self.workspace/'data')
        with patch.dict(os.environ,{'LOCALAPPDATA':str(self.local)}):
            for name in ('AX_PHONE_CALENDAR_LIVE','AX_PHONE_CALENDAR_TOKEN_FILE','AX_PHONE_CALENDAR_OAUTH_CLIENT_FILE'):
                os.environ.pop(name,None)
            self.assertFalse(bridge.status()['ready'])
            self.connect()
            self.assertTrue(bridge.status()['ready'])
            self.assertEqual(bridge._bind()['marker'], MARKER)
            self.assertNotIn('event_id', bridge._bind())
            self.assertFalse(bridge.bind_path.exists())

    def test_bound_adapter_accepts_discovered_external_pair_without_gmail_lookup(self):
        self.connect();found=self.discover()
        api=_BoundCalendarGoogle(self.workspace,{'event_id':'syntheticevent1','calendar_id':'primary'},found)
        self.assertEqual(api.config.token_file,found['token_file'])
        self.assertTrue(api._account_checked)
        self.assertTrue(api._calendar_url('syntheticevent1').endswith('/calendars/primary/events/syntheticevent1'))

    def oauth_run(self,scopes=None):
        saved={};test_case=self
        class Server:
            def __init__(self,address,handler):self.server_port=32500;self.handler=handler
            def __enter__(self):return self
            def __exit__(self,*_args):return False
            def handle_request(self):
                handler=object.__new__(self.handler)
                handler.path='/?'+urlencode({'state':saved['query']['state'][0],'code':'offline-authorization-code'})
                handler.send_response=lambda *_:None;handler.send_header=lambda *_:None;handler.end_headers=lambda:None
                handler.wfile=io.BytesIO();handler.do_GET()
        def browser(url):saved['query']=parse_qs(urlsplit(url).query);return True
        class HTTP:
            def request(self,method,url,*,headers,body):
                test_case.assertEqual((method,url),('POST','https://oauth2.googleapis.com/token'))
                saved['token_form']=parse_qs(body.decode())
                return HTTPResponse(200,json.dumps({'access_token':'fake-access-only','refresh_token':'fake-refresh-only','expires_in':3600,'scope':saved['query']['scope'][0]}).encode())
        config=GoogleConfig(workspace_root=self.workspace,live=True,calendar_id='desktop-unit',token_file=self.base/'oauth-token.json',oauth_client_file=self.selected)
        with patch('http.server.HTTPServer',Server),patch('webbrowser.open',browser),patch('google_io.UrllibHTTP',return_value=HTTP()):
            kwargs={} if scopes is None else {'scopes':scopes}
            self.assertTrue(authorize_desktop(config,**kwargs)['authorized'])
        return saved

    def test_actual_oauth_builder_requests_single_calendar_scope_with_pkce(self):
        saved=self.oauth_run((setup.CALENDAR_SCOPE,))
        self.assertEqual(saved['query']['scope'],[setup.CALENDAR_SCOPE])
        self.assertEqual(saved['query']['code_challenge_method'],['S256'])
        self.assertTrue(saved['query']['redirect_uri'][0].startswith('http://127.0.0.1:'))
        self.assertIn('code_verifier',saved['token_form'])
        self.assertNotIn('gmail',saved['query']['scope'][0]);self.assertNotIn('drive',saved['query']['scope'][0])

    def test_existing_default_oauth_scopes_are_preserved(self):
        saved=self.oauth_run()
        self.assertEqual(tuple(saved['query']['scope'][0].split()),SCOPES)


if __name__=='__main__':unittest.main()
