"""Normal private Office HTTP entry + BusinessDesk contracts, fully offline.

ProviderDouble and GoogleDouble are explicitly fake test adapters. They exercise
application binding, not a claim of a real signed PSTN call or Google write.
The provider's own tests cover cryptographic webhook verification. This file
opens no listener/socket and constructs no account or real outbound request.
"""
from contextlib import closing
import base64
import copy
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app
from phone_calendar import PhoneCalendar, MARKER, KST
from vonage_voice import VonageConfig, VoiceSecurityError


class ProviderDouble:
    """Not a real provider. Fakes only the documented adapter contract."""
    test_adapter_only=True
    def __init__(self):
        self.tasks={}; self.requests={}; self.dispatches=[]; self.verified=[]; self.webhooks=[]
        self.recent_request=None

    def start(self,task_id,destination,*,operator_id,request_id,contact_authorized,explicit_request,agenda,calendar_test_from=None):
        if contact_authorized is not True or explicit_request is not True:
            raise VoiceSecurityError('test double requires explicit authorizations')
        if request_id in self.requests:
            existing=self.tasks[self.requests[request_id]]
            if (existing['task_id'],existing['destination'],existing['operator_id'],existing['agenda'])!=(task_id,destination,operator_id,agenda):
                raise VoiceSecurityError('test double rejects changed retry')
            return {'provider':'vonage','task_id':task_id,'call_id':existing['call_id'],'reused':True,'test_adapter_only':True}
        call_id=str(uuid.uuid5(uuid.NAMESPACE_URL,'offline-fixture:'+request_id))
        entry={'task_id':task_id,'call_id':call_id,'destination':destination,'operator_id':operator_id,'agenda':agenda,'result':None,
               'calendar_test_from':calendar_test_from,'owner_approved':False}
        self.tasks[task_id]=entry;self.requests[request_id]=task_id;self.dispatches.append(copy.deepcopy(entry))
        return {'provider':'vonage','task_id':task_id,'call_id':call_id,'reused':False,'test_adapter_only':True}

    def recent(self,operator_id,limit=15):
        self.recent_request=(operator_id,limit)
        return [{'task_id':e['task_id'],'call_id':e['call_id'],'destination_masked':'***'+e['destination'][-4:],
                 'stage':'confirmed' if e['result'] else 'collect','test_adapter_only':True}
                for e in self.tasks.values() if e['operator_id']==operator_id][-limit:]

    def confirm(self,task_id,when):
        entry=self.tasks[task_id]
        confirmed=when.strftime('%Y-%m-%d %H:%M')+' KST'
        proof={'provider':'vonage','task_id':task_id,'call_id':entry['call_id'],
            'source':'signed_vonage_input_webhook','signature_verified':True,'live_dispatch':True,
            'business_call':True,'confirmed_text':confirmed,'proposed_at':when.isoformat(),
            'transcript_sha256':'a'*64,'body_sha256':'b'*64,'signed_token_sha256':'c'*64,
            'test_adapter_only':True}
        proof['proof_sha256']=hashlib.sha256(json.dumps(proof,sort_keys=True).encode()).hexdigest()
        entry['result']={'provider':'vonage','task_id':task_id,'call_id':entry['call_id'],
            'confirmed_text':confirmed,'proposed_at':when.isoformat(),'transcript':'OFFLINE TEST DOUBLE: 상대방이 위 시간을 확인한 가상 원문',
            'proof':proof,'test_adapter_only':True}

    def result(self,task_id):
        entry=self.tasks.get(task_id)
        return copy.deepcopy(entry['result']) if entry and entry['result'] else None

    def verify_result(self,call_id,task_id):
        self.verified.append((call_id,task_id))
        entry=self.tasks.get(task_id)
        if not entry or entry['call_id']!=call_id or not entry['result']:
            raise VoiceSecurityError('test double has no matching confirmed proof')
        return copy.deepcopy(entry['result']['proof'])

    def is_owner_calendar_test(self,task_id):
        return self.tasks.get(task_id,{}).get('calendar_test_from') is not None

    def owner_calendar_approved(self,call_id,task_id):
        entry=self.tasks[task_id]
        return self.is_owner_calendar_test(task_id) and entry['call_id']==call_id and entry['owner_approved']

    def webhook(self,kind,raw_body,authorization,query):
        # Deliberately a fake auth fixture: actual signatures are tested in
        # test_vonage_voice.py, never generated or accepted as real here.
        if authorization!='Bearer OFFLINE-TEST-ONLY':
            raise VoiceSecurityError('fake fixture auth rejected')
        self.webhooks.append((kind,raw_body,authorization,query))
        return [{'action':'talk','text':'오프라인 테스트 응답입니다.'}]


class GoogleDouble:
    test_adapter_only=True
    def __init__(self,event):self.event=copy.deepcopy(event);self.patches=[];self.reads=[]
    def get_event(self,event_id):
        self.reads.append(event_id)
        if event_id!=self.event['id']:raise AssertionError('wrong synthetic original ID')
        return copy.deepcopy(self.event)
    def patch_event(self,event_id,*,etag,start,end):
        if event_id!=self.event['id'] or etag!=self.event['etag']:raise AssertionError('wrong ID or ETag')
        self.patches.append((event_id,etag,copy.deepcopy(start),copy.deepcopy(end)))
        self.event.update(start=start,end=end,etag='"offline-test-updated"')


class FakeSocket:
    def __init__(self,request):self.input=io.BytesIO(request);self.output=bytearray()
    def makefile(self,*_args,**_kwargs):return self.input
    def sendall(self,value):self.output.extend(value)


class BusinessHTTPContracts(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.data=Path(self.tmp.name)
        self.env=patch.dict(os.environ,{'AX_PHONE_ENABLED':'0','VONAGE_VOICE_ENABLED':'0','AX_GOOGLE_LIVE':'0',
            'AX_PHONE_CALENDAR_LIVE':'0','GMS_KEY':'','AX_VOICE_OPERATOR_TOKEN':''})
        self.env.start();self.addCleanup(self.env.stop)
        # Any accidental real outbound attempt fails immediately. The normal
        # HTTP parser below uses BytesIO rather than a loopback listener.
        self.network=patch('socket.socket',side_effect=AssertionError('offline tests forbid sockets'))
        self.network.start();self.addCleanup(self.network.stop)
        self.office=app.Office(self.data,use_saved_phone=False)
        self.provider=ProviderDouble()
        self.office.business.service=self.provider
        self.office.business.secret='offline-operator-secret-only'
        self.operator_header=base64.b64encode(self.office.business.secret.encode()).decode()
        self.order=app.ORDERS[0]
        release=dt.date.fromisoformat(self.office.engines[self.order].state()['project']['release_after'])
        self.when=dt.datetime.combine(release+dt.timedelta(days=8),dt.time(14,30),tzinfo=KST)
        event={'id':'private-test-original','etag':'"offline-original"','summary':'[AX 전화 연동 검증]',
            'description':MARKER,'start':{'dateTime':(self.when-dt.timedelta(days=1)).isoformat(),'timeZone':'Asia/Seoul'},
            'end':{'dateTime':(self.when-dt.timedelta(days=1)+dt.timedelta(hours=1)).isoformat(),'timeZone':'Asia/Seoul'},
            'attendees':[],'reminders':{'useDefault':False},'visibility':'private','transparency':'transparent'}
        self.google=GoogleDouble(event)
        self.bridge=PhoneCalendar(self.data,google=self.google,verify_business_call=self.provider.verify_result)
        self.bridge.bind_path.write_text(json.dumps({'calendar_id':'primary','marker':MARKER,'connector_enabled':True,
            'event_id':event['id'],'etag':event['etag'],'start':event['start'],'end':event['end']}),encoding='utf-8')
        self.office.phone_calendar=self.bridge

    def http(self,path,body=None,*,method='POST',callbacks=False,headers=None):
        base={'Host':'127.0.0.1:8765','Content-Type':'application/json','X-AX-Token':app.TOKEN,
            'X-AX-Operator':self.operator_header,'Origin':'http://127.0.0.1:8765','Connection':'close'}
        if headers:
            for key,value in headers.items():
                if value is None:base.pop(key,None)
                else:base[key]=value
        content=b'' if body is None else body if isinstance(body,bytes) else json.dumps(body,ensure_ascii=False).encode()
        base['Content-Length']=str(len(content))
        raw=(method+' '+path+' HTTP/1.1\r\n'+''.join(k+': '+v+'\r\n' for k,v in base.items())+'\r\n').encode()+content
        socket=FakeSocket(raw)
        app.Handler(socket,('127.0.0.1',43210),SimpleNamespace(server_port=8765,office=self.office,callbacks=callbacks))
        head,payload=bytes(socket.output).split(b'\r\n\r\n',1)
        status=int(head.split(b' ',2)[1]); fields={}
        for line in head.split(b'\r\n')[1:]:
            if b':' in line:
                k,v=line.split(b':',1);fields[k.decode().lower()]=v.strip().decode()
        parsed=json.loads(payload.decode()) if payload and 'application/json' in fields.get('content-type','') else payload
        return status,parsed,fields

    def dial(self,*,order=None,request_id=None,destination='010-1111-2222',contact='가상 업체 A'):
        body={'order':order or self.order,'mode':'local','request_id':request_id or str(uuid.uuid4()),
            'destination':destination,'contact':contact,'agenda':'출시 연기 후 촬영 시각 조율','contact_authorized':True}
        status,packet,_=self.http('/api/business-dial',body)
        self.assertEqual(status,200,packet)
        return body,packet['result']

    def imported(self):
        body,receipt=self.dial()
        self.provider.confirm(receipt['task_id'],self.when)
        status,packet,_=self.http('/api/business-result',{'order':self.order,'mode':'local','task_id':receipt['task_id']})
        self.assertEqual(status,200,packet)
        return receipt,packet['result']

    def owner_draft(self):
        release=self.office.engines[self.order].state()['project']['release_after']
        return {'request_id':str(uuid.uuid4()),'destination':'+821011112222','contact':'테스트','agenda':'일정 등록 검증',
                'contact_authorized':True,'owner_calendar_test':True,'release':release}

    def owner_call(self):
        draft=self.owner_draft()
        with patch('call_intake._load',return_value=draft):
            status,packet,_=self.http('/api/business-dial',{**draft,'order':self.order,'mode':'local'})
        self.assertEqual(status,200,packet)
        task=packet['result']['task_id']
        self.assertEqual(self.provider.tasks[task]['calendar_test_from'],draft['release'])
        self.provider.confirm(task,self.when)
        return task

    def test_owner_dial_requires_the_exact_private_reserved_draft(self):
        draft=self.owner_draft()
        for key,value in [('order','AX-LUMENFILM01'),('request_id',str(uuid.uuid4())),
                ('destination','+821099998888'),('contact','다른 업체'),('agenda','다른 안건')]:
            with self.subTest(key=key),patch('call_intake._load',return_value=draft):
                status,_,_=self.http('/api/business-dial',{**draft,key:value})
                self.assertEqual(status,400)
        for changed in [{},{**draft,'release':'2020-01-01'},{**draft,'owner_calendar_test':False}]:
            with patch('call_intake._load',return_value=changed):
                self.assertEqual(self.http('/api/business-dial',draft)[0],400)
        self.assertEqual(self.provider.dispatches,[])

    def test_trial_line_checks_private_request_and_profile_number_before_callback_tunnel(self):
        draft = self.owner_draft()
        self.provider.config = VonageConfig(account_mode='trial', trial_registered_number=draft['destination'])
        tunnel = Mock()
        self.office.business.tunnel = tunnel
        tunnel.start_callback_only.return_value = 'https://fixture.example.com'
        changed = {**draft, 'destination': '+821099998888'}
        for body in ({**draft, 'owner_calendar_test': False}, changed):
            with self.subTest(body=body), patch('call_intake._load', return_value=body):
                status, _, _ = self.http('/api/business-dial', {**body, 'order': self.order, 'mode': 'local'})
                self.assertEqual(status, 400)
        tunnel.start_callback_only.assert_not_called()
        self.assertEqual(self.provider.dispatches, [])
        with patch('call_intake._load', return_value=draft):
            status, _, _ = self.http('/api/business-dial', {**draft, 'order': self.order, 'mode': 'local'})
        self.assertEqual(status, 200)
        tunnel.start_callback_only.assert_called_once_with()
        self.assertEqual(self.provider.dispatches[0]['calendar_test_from'], draft['release'])

    def test_only_private_owner_call_with_second_decision_creates_one_approved_outbox(self):
        self.bridge.google=None
        task=self.owner_call()
        body={'order':self.order,'task_id':task,'owner_calendar_test':True,'owner_approved':True}
        def collect():
            code,response,_=self.http('/api/business-result',body)
            self.assertEqual(code,200,response)
            return response['result']
        self.assertEqual(collect()['status'],'awaiting_owner_approval')
        self.assertFalse(self.bridge.db_path.exists())
        self.assertFalse(self.office.engines[self.order].state()['commands'])
        self.provider.tasks[task]['owner_approved']=True
        approval=collect()
        self.assertEqual(approval['status'],'approved')
        self.assertEqual(approval['phone_calendar']['status'],'awaiting_connector')
        self.assertEqual(collect()['command_id'],approval['command_id'])
        self.assertEqual(len(self.bridge._rows()),1)
        self.assertEqual(self.google.patches,[])

    def test_spoofed_result_flags_do_not_approve_a_general_business_call(self):
        _,receipt=self.dial()
        self.provider.confirm(receipt['task_id'],self.when)
        self.provider.tasks[receipt['task_id']]['owner_approved']=True
        code,response,_=self.http('/api/business-result',{'order':self.order,'task_id':receipt['task_id'],
            'owner_calendar_test':True,'owner_approved':True,'phone_calendar':True})
        self.assertEqual(code,200,response)
        self.assertEqual(response['result']['status'],'pending')
        self.assertFalse(self.bridge.db_path.exists())

    def test_preserve_other_pending_proposal_and_keep_original_owner_call_for_later(self):
        task=self.owner_call()
        self.provider.tasks[task]['owner_approved']=True
        _,unrelated=self.imported()
        body={'order':self.order,'task_id':task}
        status,answer,_=self.http('/api/business-result',body)
        self.assertEqual(status,200,answer)
        self.assertEqual(answer['result']['status'],'pending_conflict')
        cmds=self.office.engines[self.order].state()['commands']
        self.assertEqual([(c['id'],c['status']) for c in cmds],[(unrelated['command_id'],'pending')])
        self.assertFalse(self.bridge.db_path.exists())
        self.assertEqual(self.google.patches,[])

    def test_owner_time_before_release_never_creates_approved_outbox(self):
        task=self.owner_call()
        release=dt.date.fromisoformat(self.office.engines[self.order].state()['project']['release_after'])
        self.provider.confirm(task,dt.datetime.combine(release-dt.timedelta(days=1),dt.time(9),tzinfo=KST))
        self.provider.tasks[task]['owner_approved']=True
        status,answer,_=self.http('/api/business-result',{'order':self.order,'task_id':task})
        self.assertEqual(status,200,answer)
        self.assertEqual(answer['result']['status'],'clarify')
        self.assertFalse(self.bridge.db_path.exists())

    def test_normal_console_entry_and_server_loopback_binding(self):
        status,about,_=self.http('/api/about',method='GET')
        self.assertEqual(status,200);self.assertEqual(about['app'],'AX Office')
        self.assertEqual(self.http('/',method='GET')[0],200)
        with patch('app.ThreadingHTTPServer') as factory:
            app.server(8765,self.office)
            self.assertEqual(factory.call_args.args[0],('127.0.0.1',8765))

    def test_two_task_recipients_and_same_task_retry_are_forwarded_exactly(self):
        request=str(uuid.uuid4())
        body,first=self.dial(request_id=request)
        status,retry,_=self.http('/api/business-dial',body)
        self.assertEqual(status,200);self.assertTrue(retry['result']['reused'])
        _,second=self.dial(destination='02-1234-5678',contact='가상 업체 B')
        self.assertNotEqual(first['task_id'],second['task_id'])
        self.assertEqual([d['destination'] for d in self.provider.dispatches],['+821011112222','+82212345678'])
        self.assertTrue(all(d['operator_id']==self.office.business.operator for d in self.provider.dispatches))
        self.assertIn('가상 업체 B',self.provider.dispatches[1]['agenda'])
        status,_,_=self.http('/api/business-dial',{**body,'destination':'010-9999-8888'})
        self.assertEqual(status,400);self.assertEqual(len(self.provider.dispatches),2)

    def test_operator_local_token_origin_and_host_are_all_enforced(self):
        body={'request_id':str(uuid.uuid4()),'destination':'010-1111-2222','contact':'가상 업체','agenda':'촬영 조율','contact_authorized':True}
        for headers in ({'X-AX-Operator':None},{'X-AX-Operator':'wrong'},{'X-AX-Token':None},
                        {'X-AX-Token':'wrong'},{'Host':'attacker.example'},{'Origin':'https://attacker.example'}):
            with self.subTest(headers=headers):self.assertEqual(self.http('/api/business-dial',body,headers=headers)[0],403)
        self.assertEqual(self.provider.dispatches,[])
        body['contact_authorized']=False
        self.assertEqual(self.http('/api/business-dial',body)[0],400)
        self.assertEqual(self.provider.dispatches,[])

    def test_list_is_operator_and_current_order_release_scoped(self):
        _,first=self.dial()
        _,other=self.dial(order=app.ORDERS[1],destination='010-3333-4444')
        status,packet,_=self.http('/api/business-list',{'order':self.order,'mode':'local'})
        self.assertEqual(status,200)
        rows=packet['result']['calls']
        self.assertEqual([r['task_id'] for r in rows],[first['task_id']])
        self.assertEqual(self.provider.recent_request,(self.office.business.operator,50))
        self.assertNotIn('+821011112222',json.dumps(rows))
        status,_,_=self.http('/api/business-result',{'order':self.order,'mode':'local','task_id':other['task_id']})
        self.assertEqual(status,400)

    def test_result_wait_import_replay_and_changed_release_scope(self):
        body,receipt=self.dial()
        request={'order':self.order,'mode':'local','task_id':receipt['task_id']}
        status,waiting,_=self.http('/api/business-result',request)
        self.assertEqual(status,200);self.assertEqual(waiting['result']['status'],'waiting')
        self.provider.confirm(receipt['task_id'],self.when)
        _,first,_=self.http('/api/business-result',request)
        _,again,_=self.http('/api/business-result',request)
        self.assertEqual(first['result']['command_id'],again['result']['command_id'])
        self.assertEqual(len(self.office.engines[self.order].state()['commands']),1)
        self.assertEqual(self.google.patches,[])
        release=dt.date.fromisoformat(self.office.engines[self.order].state()['project']['release_after'])
        self.office.engines[self.order].delay((release+dt.timedelta(days=1)).isoformat(),request_id='release-changed')
        self.assertEqual(self.http('/api/business-result',request)[0],400)

    def test_import_proof_mismatch_never_creates_pending_command(self):
        _,receipt=self.dial();self.provider.confirm(receipt['task_id'],self.when)
        original=self.provider.verify_result
        self.provider.verify_result=lambda c,t:{**original(c,t),'proof_sha256':'f'*64}
        status,_,_=self.http('/api/business-result',{'order':self.order,'task_id':receipt['task_id']})
        self.assertEqual(status,400)
        self.assertEqual(self.office.engines[self.order].state()['commands'],[])

    def test_callback_listener_is_callback_only_and_requires_provider_authorization(self):
        self.assertEqual(self.http('/api/state',method='GET',callbacks=True)[0],403)
        self.assertEqual(self.http('/api/business-dial',{},callbacks=True)[0],404)
        status,ready,_=self.http('/phone/readiness',method='GET',callbacks=True)
        self.assertEqual(status,200);self.assertTrue(ready['callback_only'])
        route='/voice/vonage/input?task=fixture&token=fixture'
        self.assertEqual(self.http(route,{'uuid':'fixture'},callbacks=True,headers={'Authorization':'wrong'})[0],403)
        status,ncco,_=self.http(route,{'uuid':'fixture'},callbacks=True,
            headers={'Host':'public-callback.example.com','Authorization':'Bearer OFFLINE-TEST-ONLY','X-AX-Token':None,'X-AX-Operator':None})
        self.assertEqual(status,200);self.assertEqual(ncco[0]['action'],'talk')
        self.assertEqual(self.provider.webhooks[-1][0],'input')
        self.assertEqual(self.http(route,{},callbacks=False)[0],404)
        self.assertEqual(self.provider.dispatches,[])

    def test_approval_to_google_uses_fake_signed_test_adapter_and_waits_for_explicit_decision(self):
        receipt,proposal=self.imported()
        self.assertEqual(proposal['status'],'pending');self.assertEqual(self.google.patches,[])
        review={'order':self.order,'mode':'local','command_id':proposal['command_id'],'verdict':'approve',
                'request_id':'approve-business-fixture','phone_calendar':True}
        self.assertEqual(self.http('/api/decide',review,headers={'X-AX-Operator':None})[0],403)
        self.assertEqual(self.google.patches,[])
        status,approved,_=self.http('/api/decide',review)
        self.assertEqual(status,200,approved)
        self.assertEqual(approved['result']['status'],'approved')
        self.assertEqual(approved['result']['phone_calendar']['status'],'verified')
        self.assertTrue(self.provider.test_adapter_only and self.google.test_adapter_only)
        self.assertEqual(len(self.google.patches),1)
        self.assertEqual(self.google.patches[0][0],'private-test-original')
        self.assertEqual(self.google.event['start']['dateTime'],self.when.isoformat())
        self.assertEqual(self.http('/api/decide',review)[0],200)
        self.assertEqual(len(self.google.patches),1)
        self.assertIn((receipt['call_id'],receipt['task_id']),self.provider.verified)

    def test_typed_or_rejected_result_cannot_update_google(self):
        when=self.when.strftime('%Y-%m-%d %H:%M')+' KST'
        status,typed,_=self.http('/api/say',{'text':when,'request_id':'typed','order':self.order})
        self.assertEqual(status,200)
        review={'command_id':typed['result']['command_id'],'request_id':'approve-typed','verdict':'approve','phone_calendar':True}
        self.assertEqual(self.http('/api/decide',review)[0],400)
        self.assertEqual(self.google.patches,[])
        _,proposal=self.imported()
        self.assertEqual(self.http('/api/decide',{'command_id':proposal['command_id'],'request_id':'reject-business','verdict':'reject','phone_calendar':True})[0],200)
        self.assertEqual(self.google.patches,[])


if __name__=='__main__':unittest.main()
