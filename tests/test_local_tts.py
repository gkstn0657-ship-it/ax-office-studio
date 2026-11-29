import base64
import io
import json
import math
import struct
import subprocess
import sys
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import local_tts


def wave_bytes(silent=False):
    output=io.BytesIO()
    with wave.open(output,'wb') as writer:
        writer.setnchannels(1);writer.setsampwidth(2);writer.setframerate(22050)
        writer.writeframes(b''.join(struct.pack('<h',0 if silent else int(5000*math.sin(n/8))) for n in range(2205)))
    return output.getvalue()


class NativeTTSTests(unittest.TestCase):
    def setUp(self):
        local_tts._CACHE=None

    def tearDown(self):
        local_tts._CACHE=None

    def response(self,audio=None,**overrides):
        payload={'audio_base64':base64.b64encode(audio if audio is not None else wave_bytes()).decode(),'voice':'Microsoft Heami Desktop','language':'ko-KR'}
        payload.update(overrides)
        return subprocess.CompletedProcess([],0,json.dumps(payload).encode(),b'')

    def test_non_silent_pcm_validation(self):
        info=local_tts.inspect_wav(wave_bytes())
        self.assertTrue(info['non_silent']);self.assertEqual(info['frames'],2205)
        self.assertAlmostEqual(info['duration_seconds'],0.1)

    def test_silence_and_invalid_wave_are_rejected(self):
        for data in [wave_bytes(True),b'not wav',wave_bytes()[:-20]]:
            with self.assertRaises(local_tts.SpeechUnavailable):local_tts.inspect_wav(data)

    @patch('local_tts.subprocess.run')
    def test_status_probes_actual_audio_once_and_returns_copy(self,run):
        run.return_value=self.response()
        status=local_tts.status();status['available']=False
        self.assertTrue(local_tts.status()['available']);self.assertEqual(run.call_count,1)

    @patch('local_tts.subprocess.run')
    def test_synthesis_passes_text_only_through_utf8_stdin(self,run):
        run.return_value=self.response()
        text='한국어 안내입니다. $(어떤 명령도 실행하지 않음)'
        audio=local_tts.synthesize(text)
        self.assertEqual(audio,wave_bytes())
        args,kwargs=run.call_args
        self.assertNotIn(text,' '.join(args[0]));self.assertEqual(json.loads(kwargs['input']),{'text':text})
        self.assertFalse(kwargs['shell']);self.assertEqual(kwargs['timeout'],20)

    def test_input_limits_checked_before_native_execution(self):
        for text in [None,'','  ','a'*1501,'x\0y']:
            with self.assertRaises(ValueError):local_tts.synthesize(text)

    @patch('local_tts.subprocess.run')
    def test_native_failure_or_timeout_returns_unavailable(self,run):
        run.return_value=subprocess.CompletedProcess([],1,b'',b'private details')
        self.assertFalse(local_tts.status()['available'])
        run.side_effect=subprocess.TimeoutExpired('worker',20)
        self.assertFalse(local_tts.status(force=True)['available'])

    @patch('local_tts.subprocess.run')
    def test_wrong_language_or_silent_audio_is_unavailable(self,run):
        run.return_value=self.response(language='en-US')
        self.assertFalse(local_tts.status()['available'])
        run.return_value=self.response(wave_bytes(True))
        self.assertFalse(local_tts.status(force=True)['available'])


if __name__=='__main__':unittest.main()
