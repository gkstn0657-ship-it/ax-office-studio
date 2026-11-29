"""Private Windows intake contracts. Test transports never open a socket."""
import json
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import call_intake as intake


class NoNetworkConsole:
    def __init__(self):
        self.calls=[]
        self.release='2030-01-02'
        self.ready=True
        self.lost=False
        self.receipt={}

    def state(self):
        return {'integrations':{'business_voice':self.ready},
                'state':{'project':{'release_after':self.release}}}

    def post(self,action,body):
        self.calls.append((action,body))
        if action=='result':
            return {'status':'pending','command_id':'fixture-command',
                    'proposal':{'proposed_at':'2030-01-05T15:00:00+09:00','cost':120000},
                    'transcript':'private-transcript-do-not-expose'}
        if action!='dial':
            raise AssertionError('unexpected operator action')
        tid=intake.ORDER+'-'+self.release+'.'+body['request_id']
        reused=bool(self.receipt)
        self.receipt={'task_id':tid,'provider':'vonage','status':'submitted',
                      'reused':reused,'destination_masked':'***0123'}
        if self.lost:
            self.lost=False
            raise OSError('fixture response lost')
        return self.receipt


@unittest.skipUnless(os.name=='nt','Windows DPAPI')
class PrivateIntakeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'capsule.sqlite3'
        self.patcher=patch.object(intake,'private_path',return_value=self.path)
        self.patcher.start();self.addCleanup(self.patcher.stop)
        self.sockets=patch('socket.socket',side_effect=AssertionError('external sockets forbidden'))
        self.sockets.start();self.addCleanup(self.sockets.stop)
        self.line=NoNetworkConsole()

    def save(self):
        return intake.designate('+1 (202) 555-0123','QA PRIVATE CONTACT','QA PRIVATE PURPOSE',True)

    def test_status_does_not_create_files_or_contact_anyone(self):
        self.assertFalse(intake.status()['recipient_saved'])
        with self.assertRaises(intake.IntakeError):intake.dispatch(self.line)
        self.assertFalse(self.path.exists());self.assertFalse(self.line.calls)

    def test_input_requires_one_valid_approved_number(self):
        for args in [('not-a-number','name','test',True),('+12025550123','name','test',False),
                     ('+12025550123','','test',True),('+12025550123','name',' ',True)]:
            with self.subTest(args=args),self.assertRaises(intake.IntakeError):
                intake.designate(*args)
        self.assertFalse(self.path.exists())

    def test_designation_stores_only_ciphertext_and_never_dials_or_approves(self):
        result=self.save()
        self.assertEqual(result,{'recipient_saved':True,'dispatch_attempted':False})
        self.assertEqual(self.line.calls,[])
        for plain in (b'2025550123',b'PRIVATE CONTACT',b'PRIVATE PURPOSE'):
            self.assertNotIn(plain,self.path.read_bytes())
        self.assertEqual(intake._load()['destination'],'+12025550123')
        self.assertTrue(intake._load()['owner_calendar_test'])
        self.assertNotIn('destination',json.dumps(intake.status()))

    def test_offline_preflight_preserves_editable_draft(self):
        self.save();self.line.ready=False
        with self.assertRaises(intake.IntakeError):intake.dispatch(self.line)
        self.assertFalse(intake.status()['dispatch_attempted'])
        intake.designate('+12025550124',intake.CONTACT,intake.AGENDA,True)
        self.assertFalse(self.line.calls)

    def test_wrong_trial_number_can_be_corrected_before_dispatch_is_reserved(self):
        self.save()
        state = self.line.state()
        state['integrations']['business_voice_mode'] = 'trial'
        profile = {'VONAGE_TRIAL_REGISTERED_NUMBER': '+12025550124'}
        with patch.object(self.line, 'state', return_value=state), patch.object(intake, 'saved_settings', return_value=profile):
            with self.assertRaises(intake.IntakeError):
                intake.dispatch(self.line)
            self.assertFalse(intake.status()['dispatch_attempted'])
            self.assertEqual(self.line.calls, [])
            intake.designate('+12025550124', intake.CONTACT, intake.AGENDA, True)
            self.assertEqual(intake.dispatch(self.line)['dispatch_status'], 'submitted')
        self.assertEqual(len(self.line.calls), 1)

    def test_dispatch_reuses_id_and_collect_cannot_approve(self):
        self.save();self.line.lost=True
        with self.assertRaises(OSError):intake.dispatch(self.line)
        with self.assertRaises(intake.IntakeError):self.save()
        result=intake.dispatch(self.line)
        self.assertTrue(result['reused'])
        self.assertTrue(intake.dispatch(self.line)['reused'])
        attempts=[b for a,b in self.line.calls if a=='dial']
        self.assertEqual(len(attempts),2)
        self.assertEqual(attempts[0],attempts[1])
        self.assertTrue(attempts[0]['owner_calendar_test'])
        self.assertTrue(attempts[0]['contact_authorized'])
        report=intake.collect(self.line)
        self.assertEqual(report['command_id'],'fixture-command')
        self.assertNotIn('transcript',json.dumps(report))
        self.assertEqual([a for a,_ in self.line.calls],['dial','dial','result'])
        self.assertNotIn('0123',json.dumps(result))

    def test_collect_is_bound_to_original_release(self):
        self.save();intake.dispatch(self.line);self.line.release='2030-02-02'
        with self.assertRaises(intake.IntakeError):intake.collect(self.line)
        self.assertEqual([a for a,_ in self.line.calls],['dial'])

    def test_collect_reports_voice_approved_command_without_claiming_external_readback(self):
        self.save();intake.dispatch(self.line)
        response={'status':'approved','command_id':'approved-fixture','mode':'local',
                  'proposal':{'proposed_at':'2030-01-05T15:00:00+09:00','cost':120000},
                  'phone_calendar':{'status':'awaiting_connector','external_calendar_verified':False}}
        with patch.object(self.line,'post',return_value=response) as post:
            result=intake.collect(self.line)
        self.assertEqual(post.call_args.args[0],'result')
        self.assertEqual(result['command_id'],'approved-fixture')
        self.assertEqual(result['status'],'approved')
        self.assertEqual(result['proposed_at'],response['proposal']['proposed_at'])
        self.assertEqual(result['calendar_status'],'awaiting_connector')
        self.assertFalse(result['calendar_verified'])
        response['phone_calendar']={'status':'verified','external_calendar_verified':True,'operation_id':'approved-fixture'}
        with patch.object(self.line,'post',return_value=response):
            readback=intake.collect(self.line)
        self.assertTrue(readback['calendar_verified'])
        self.assertEqual(readback['operation_id'],readback['command_id'])


if __name__=='__main__':
    unittest.main()
