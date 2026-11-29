"""AX Office | local operator console and isolated telephone callbacks."""
import argparse
import datetime as dt
import hmac
import hashlib
import json
import mimetypes
import os
import secrets
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from engine import Engine
from conversation import Conversation
from live_flow import LiveCase
from business_desk import BusinessDesk, profile_path

ROOT=Path(__file__).resolve().parent
ORDERS=('AX-PO-1128','AX-LUMENFILM01')
TOKEN=secrets.token_urlsafe(32)


class Office:
    def __init__(self, data, use_saved_phone=False):
        data.mkdir(parents=True,exist_ok=True)
        self.data=data
        self.engines={}
        self.dialogues={}
        for order in ORDERS:
            engine=Engine(str(data/(order+'.sqlite3')))
            engine.bootstrap(order_ref=order)
            self.engines[order]=engine
            self.dialogues[order]=Conversation(engine,str(data/(order+'-speech.sqlite3')))
        self.phone=None
        self.business_lock=threading.RLock()
        self.business_profile_version=self.profile_version() if use_saved_phone else None
        self.business=BusinessDesk(self,use_saved_phone)
        from phone_calendar import PhoneCalendar
        self.phone_calendar=PhoneCalendar(data,verify_business_call=self.business.service.verify_result if self.business.service else None)
        self.use_saved_phone=use_saved_phone
        self.phone_settings_version=None
        self.phone_lock=threading.RLock()
        from practice import Practice
        self.practice=Practice(str(data/'practice.sqlite3'),self.dialogues[ORDERS[0]].interpret,dialogue_info=self.phone_information)
        self.live=None
        self.google=None
        self.config_errors={}
        self.refresh_phone(initial=True)
        if os.getenv('AX_GOOGLE_LIVE')=='1':
            try:
                from google_io import GoogleConfig, GoogleIO
                self.google=GoogleIO(GoogleConfig.from_env(workspace_root=ROOT))
                config={k:os.environ['AX_'+n] for k,n in [('release','RELEASE_EVENT_ID'),('sales','SALES_EVENT_ID'),
                        ('shoot','SHOOT_EVENT_ID'),('file','ORDER_FILE_ID'),('order','ORDER_REF'),('product','PRODUCT')]}
                if config['order'] not in ORDERS or len({config['release'],config['sales'],config['shoot']})!=3:
                    raise ValueError('Separate test calendar events and a supported order are required')
                readiness=self.google.status()
                if not all(readiness.get(k) for k in ('oauth_token_file_present','calendar_configured','mail_configured','drive_allowlist_count')):
                    raise ValueError('Test account setup is incomplete')
                self.live=LiveCase(str(data/'live.sqlite3'),self.google,self.dialogues[config['order']].interpret,config)
            except (ValueError,RuntimeError,KeyError,OSError) as err:
                self.config_errors['google']=type(err).__name__

    def refresh_phone(self,initial=False):
        with self.phone_lock:
            try:
                if self.use_saved_phone:
                    from phone_setup import settings_path,load_into_environment
                    path=settings_path()
                    version=path.stat().st_mtime_ns if path.is_file() else None
                    if not initial and version==self.phone_settings_version:
                        return
                    if version is not None:
                        load_into_environment(override=True)
                    elif self.phone_settings_version is not None:
                        self.phone=None
                        self.phone_settings_version=None
                        return
                    self.phone_settings_version=version
                elif not initial:
                    return
                if os.getenv('AX_PHONE_ENABLED')=='1':
                    from phone import PhoneConfig, PhoneService
                    cfg=PhoneConfig.from_env()
                    cfg.validate(outbound=True)
                    self.phone=PhoneService(cfg,str(self.data/'phone.sqlite3'),parser=self.dialogues[ORDERS[0]].interpret,
                                            dialogue_info=self.phone_information)
                else:
                    self.phone=None
                self.config_errors.pop('phone',None)
            except Exception as err:
                self.phone=None
                self.config_errors['phone']=type(err).__name__

    @staticmethod
    def profile_version():
        if os.name=='nt':
            try:
                return profile_path().stat().st_mtime_ns
            except OSError:
                pass
        return None

    def refresh_business(self):
        if not self.use_saved_phone:
            return
        with self.business_lock:
            version=self.profile_version()
            if version==self.business_profile_version:
                return
            self.business=BusinessDesk(self,True)
            self.business_profile_version=version
            if self.phone_calendar:
                self.phone_calendar.verify_business_call=self.business.service.verify_result if self.business.service else None

    def phone_information(self,context_id,text):
        if context_id.startswith('live-'):
            case=self.live.status() if self.live else {}
            if not case.get('op') or context_id!='live-'+case['op']:
                return None
            events=[]
            for label,key in [('출시','release_date'),('영업 시연','sales_start'),('촬영','current_start')]:
                start=case[key]
                if len(start)>10:
                    start=dt.datetime.fromisoformat(start.replace('Z','+00:00')).astimezone(
                        dt.timezone(dt.timedelta(hours=9))).isoformat()
                events.append({'title':label,'start':start})
            reply=self.dialogues[case['ref']].information(text,events=events,ref=case['ref'],fee=case['cost'])
        else:
            order=next((o for o in ORDERS if context_id==self.ctx(o,'local')),None)
            if order is None:
                return None
            reply=self.dialogues[order].information(text)
        return reply['speech'] if reply else None

    def confirmed_phone_command(self,order,command_id=None):
        business_call,command=self.business.proven_command(order,command_id)
        if business_call:
            return business_call,command
        if not self.phone:
            return None,None
        call=self.phone.result(self.ctx(order,'local'))
        if not call or not call.get('call_sid'):
            return None,None
        command=self.engines[order].command_from_call(call['call_sid'])
        if (not command or (command_id and command['id']!=command_id) or command['proposal']['order_ref']!=order
                or command['proposal']['proposed_at']!=call.get('proposed_at')):
            return None,None
        return call,command

    def packet(self,order):
        self.refresh_phone()
        self.refresh_business()
        calendar=self.phone_calendar.status() if self.phone_calendar is not None and order==ORDERS[0] else {}
        _,command=self.confirmed_phone_command(order) if calendar.get('ready') else (None,None)
        return {'state':self.engines[order].state(),'audit':self.engines[order].audit(15),
                'integrations':{'phone':self.phone is not None,'business_voice':self.business.service is not None,
                    'business_voice_mode':self.business.account_mode,'google':self.live is not None,
                    'model':self.dialogues[order].model_status(),'errors':self.config_errors},
                'phone_calendar':{**calendar,'command_id':command['id'] if command else None},
                'live':self.live.status() if self.live else None}

    def ctx(self,order,mode):
        if mode=='live':
            if not self.live:raise ValueError('Google 테스트 계정을 연결하세요.')
            if order!=self.live.cfg['order']:raise ValueError('연결된 발주서를 선택하세요.')
            live=self.live.status()
            if live.get('phase') not in ('affected','contacted','pending','clarify'):
                raise ValueError('먼저 원본에서 출시 연기 건을 확인하세요.')
            return 'live-'+live['op']
        # The call belongs to one release change. Recording or approving its
        # proposal updates the ledger revision while the release date stays fixed.
        return order+'-'+self.engines[order].state()['project']['release_after']

    def action(self,action,b):
        order=b.get('order',ORDERS[0])
        if order not in ORDERS:raise ValueError('알 수 없는 발주서입니다.')
        engine=self.engines[order]
        mode=b.get('mode','local')
        if mode not in ('local','live'):raise ValueError('작업 모드를 확인하세요.')
        if mode=='live' and (not self.live or self.live.cfg['order']!=order):
            raise ValueError('이 발주서의 Google 테스트 계정을 연결하세요.')
        if action=='state':return self.packet(order)
        if action=='delay' and mode=='local':
            result=engine.delay(b['date'],request_id=b['request_id'])
        elif action=='say' and mode=='local':
            result=self.dialogues[order].reply(b['text'],self.ctx(order,mode),b['request_id'])
        elif action=='practice-start' and mode=='local':
            result=self.practice.start(self.ctx(order,mode))
        elif action=='practice-turn' and mode=='local':
            result=self.practice.turn(b['session'],b['text'],self.ctx(order,mode))
            if result.get('done') and result.get('confirmed_text'):
                result['proposal_result']=engine.propose(result['confirmed_text'],request_id='practice-'+result['session'],
                                                         original_text=result.get('transcript') or result['confirmed_text'])
        elif action=='decide' and mode=='local':
            if b['verdict'] not in ('approve','reject'):raise ValueError('승인 값을 확인하세요.')
            sync=(b['verdict']=='approve' and b.get('phone_calendar') is True)
            if sync:
                call,command=self.confirmed_phone_command(order,b['command_id'])
                if (order!=ORDERS[0] or not command or command['id']!=b['command_id'] or not self.phone_calendar
                        or not self.phone_calendar.status().get('ready')):
                    raise ValueError('이 변경안의 실제 통화와 Google 검증 일정을 다시 확인하세요.')
            result=engine.decide(b['command_id'],b['verdict'],request_id=b['request_id'])
            if sync and result['status']=='approved':
                approved=engine.command_from_call(call.get('call_id') or call['call_sid'])
                result['phone_calendar']=self.phone_calendar.apply(approved,call)
        elif action in ('business-dial','business-result','business-list'):
            result=self.business.run(action,b,order,mode)
        elif action=='dial':
            self.refresh_phone()
            if not self.phone:raise ValueError('Twilio 테스트 번호와 콜백 주소를 설정하세요.')
            ctx=self.ctx(order,mode)
            result=self.phone.start_test_call(ctx,'dial-'+ctx,explicit_request=True)
        elif action in ('call-result','poll-call'):
            self.refresh_phone()
            if not self.phone:raise ValueError('전화 연결을 먼저 설정하세요.')
            ctx=self.ctx(order,mode)
            if action=='poll-call' and b.get('context_id')!=ctx:
                raise ValueError('출시일 또는 발주서가 바뀌었습니다. 현재 건을 확인하세요.')
            call=self.phone.result(ctx)
            if not call and action=='poll-call':
                return {**self.packet(order),'result':{'status':'waiting'}}
            if not call:raise ValueError('상대방이 아직 대체 시간을 확인하지 않았습니다.')
            if mode=='live':
                result=self.live.propose(call['confirmed_text'],call['call_sid'],self.live.status()['op'],
                                         transcript=call.get('transcript'))
            else:
                result=engine.propose(call['confirmed_text'],request_id='call-'+call['call_sid'],
                    original_text=str(call['transcript']))
        elif action.startswith('google-') and mode=='live':
            if action=='google-observe':result=self.live.observe()
            elif action=='google-inquiry':result=self.live.inquiry()
            elif action=='google-reply':result=self.live.read_reply()
            elif action=='google-decide':result=self.live.decide(b['verdict'],b['review'])
            else:raise ValueError('요청을 확인하세요.')
        else:
            raise ValueError('현재 모드에서 지원하지 않는 작업입니다.')
        return {**self.packet(order),'result':result}


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self,code,body,content_type):
        if isinstance(body,str):body=body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type',content_type)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def local_host(self):
        return self.headers.get('Host','') in {f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'}

    def do_GET(self):
        if self.server.callbacks and self.path=='/voice/vonage/health':
            return self.reply(200,'{"service":"ax-vonage-callback","version":1}','application/json')
        if self.server.callbacks and self.local_host() and self.path=='/phone/readiness':
            return self.reply(200,json.dumps({'app':'AX Office','callback_only':True,
                              'instance':hashlib.sha256(str(ROOT).encode()).hexdigest()}),'application/json')
        if self.server.callbacks or not self.local_host():
            return self.reply(403,'','text/plain')
        path=urllib.parse.urlsplit(self.path)
        if path.path=='/status' or path.path.startswith('/status/'):
            from operation_dashboard import response_for
            code,body,mime=response_for(path.path,self.server.office)
            return self.reply(code,body,mime)
        if path.path=='/api/about':
            return self.reply(200,json.dumps({'app':'AX Office','instance':hashlib.sha256(str(ROOT).encode()).hexdigest()}),'application/json')
        if path.path=='/api/state':
            order=urllib.parse.parse_qs(path.query).get('order',[ORDERS[0]])[0]
            if order not in ORDERS:return self.reply(400,'','text/plain')
            return self.reply(200,json.dumps(self.server.office.packet(order),ensure_ascii=False),'application/json; charset=utf-8')
        assets={'/':'index.html','/styles.css':'styles.css','/office.js':'office.js','/voice.js':'voice.js','/business.js':'business.js'}
        if path.path not in assets:return self.reply(404,'','text/plain')
        file=ROOT/'static'/assets[path.path]
        content=file.read_text(encoding='utf-8').replace('AX_LOCAL_TOKEN',TOKEN) if path.path=='/' else file.read_bytes()
        self.reply(200,content,(mimetypes.guess_type(file)[0] or 'text/plain')+'; charset=utf-8')

    def do_POST(self):
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=32768:return self.reply(413,'','text/plain')
            body=self.rfile.read(length)
            if self.server.callbacks:
                route=urllib.parse.urlsplit(self.path)
                if route.path in ('/voice/vonage/input','/voice/vonage/event'):
                    service=self.server.office.business.service
                    if not service:return self.reply(404,'','text/plain')
                    if self.headers.get_content_type()!='application/json':return self.reply(415,'','text/plain')
                    answer=service.webhook(route.path.rsplit('/',1)[1],body,self.headers.get('Authorization',''),route.query)
                    return self.reply(200,json.dumps(answer,ensure_ascii=False),'application/json; charset=utf-8')
                if not self.server.office.phone or urllib.parse.urlsplit(self.path).path not in ('/phone/voice','/phone/gather','/phone/status'):
                    return self.reply(404,'','text/plain')
                if self.headers.get_content_type()!='application/x-www-form-urlencoded':return self.reply(415,'','text/plain')
                values=urllib.parse.parse_qs(body.decode(),keep_blank_values=True,max_num_fields=128)
                if any(len(items)!=1 for items in values.values()):return self.reply(400,'','text/plain')
                twiml=self.server.office.phone.handle_voice({k:v[0] for k,v in values.items()},
                    self.headers.get('X-Twilio-Signature',''),self.path)
                return self.reply(200,twiml,'application/xml; charset=utf-8')
            if not self.local_host() or self.headers.get('Origin') not in (None,'http://'+self.headers.get('Host','')) or not hmac.compare_digest(self.headers.get('X-AX-Token',''),TOKEN):
                return self.reply(403,'','text/plain')
            if not self.path.startswith('/api/') or self.headers.get_content_type()!='application/json':return self.reply(404,'','text/plain')
            payload=json.loads(body)
            if not isinstance(payload,dict):raise ValueError('잘못된 입력입니다.')
            office=self.server.office
            protect=self.path.startswith('/api/business-')
            if self.path=='/api/decide' and payload.get('order',ORDERS[0]) in ORDERS:
                engine=office.engines[payload.get('order',ORDERS[0])]
                protect=any(c['id']==payload.get('command_id') and c['proposal'].get('business_call')
                            for c in engine.state()['commands'])
            if self.path=='/api/google-decide' and office.live:
                protect=(office.live.status().get('reply_source') or '').startswith('vonage:')
            if protect and not office.business.authenticated(self.headers.get('X-AX-Operator','')):
                return self.reply(403,'{"error":"운영 회선 연결 및 운영자 암호를 확인하세요."}','application/json; charset=utf-8')
            if self.path=='/api/voice-preview':
                import local_tts
                phrase=payload.get('text')
                if not isinstance(phrase,str) or not 1<=len(phrase.strip())<=local_tts.MAX_CHARS:
                    raise ValueError(f'1~{local_tts.MAX_CHARS}자의 문장을 입력하세요.')
                try:
                    wav=local_tts.synthesize(phrase.strip())
                except RuntimeError:
                    return self.reply(503,'','text/plain')
                return self.reply(200,wav,'audio/wav')
            result=self.server.office.action(self.path[5:],payload)
            self.reply(200,json.dumps(result,ensure_ascii=False,default=str),'application/json; charset=utf-8')
        except Exception as err:
            # Never return provider requests, OAuth replies, phone numbers or traceback in the browser.
            if self.server.callbacks:return self.reply(403,'','text/plain')
            info=str(err)[:220] if type(err) is ValueError and not ('http' in str(err) or 'token' in str(err).lower()) else '요청을 처리할 수 없습니다. 입력과 연결 상태를 확인하세요.'
            self.reply(400,json.dumps({'error':info},ensure_ascii=False),'application/json; charset=utf-8')


def server(port,office,callbacks=False):
    instance=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    instance.office=office
    instance.callbacks=callbacks
    return instance


if __name__=='__main__':
    from phone_setup import loopback_port
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',type=loopback_port,default=os.getenv('AX_CONSOLE_PORT','8765'))
    parser.add_argument('--open',action='store_true')
    parser.add_argument('--data',type=Path,default=ROOT/'data')
    args=parser.parse_args()
    callback_port=loopback_port(os.getenv('AX_CALLBACK_PORT','8766'))
    production=args.data.resolve()==(ROOT/'data').resolve()
    office=Office(args.data,use_saved_phone=production)
    if (production or office.phone or office.business.service) and args.port==callback_port:
        parser.error('운영 콘솔과 전화 콜백에 서로 다른 로컬 포트를 지정하세요.')
    console=server(args.port,office)
    if production or office.phone or office.business.service:
        webhook=server(callback_port,office,True)
        threading.Thread(target=webhook.serve_forever,daemon=True).start()
    url=f'http://127.0.0.1:{console.server_port}'
    print(url,flush=True)
    if args.open:
        import webbrowser
        webbrowser.open(url)
    console.serve_forever()

