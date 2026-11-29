"""Native Korean WAV synthesis in the account running AX Office.

Launch AX Office from the interactive Windows user account. A sandbox account may
enumerate voices while being unable to instantiate the Windows speech engine.
No remote service, registry edits, temp audio files or microphone access are used.
"""
from __future__ import annotations

import array
import base64
import binascii
import io
import json
import math
import os
import subprocess
import threading
import time
import wave
from pathlib import Path

MAX_CHARS = 1500
MAX_WAV_BYTES = 6 * 1024 * 1024
TIMEOUT_SECONDS = 20
_WORKER = Path(__file__).resolve().with_name('native_tts.ps1')
_POWERSHELL = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
_LOCK = threading.RLock()
_CACHE = None


class SpeechUnavailable(RuntimeError):
    pass


def inspect_wav(data):
    """Validate native PCM and measure waveform energy; this is not an ASR test."""
    if not isinstance(data, bytes) or not 44 < len(data) <= MAX_WAV_BYTES:
        raise SpeechUnavailable('Invalid speech audio length.')
    try:
        with wave.open(io.BytesIO(data), 'rb') as reader:
            channels, width, rate, frames = reader.getnchannels(), reader.getsampwidth(), reader.getframerate(), reader.getnframes()
            if channels != 1 or width != 2 or rate != 22050 or frames <= 0:
                raise SpeechUnavailable('Unexpected speech audio format.')
            pcm = reader.readframes(frames)
    except (wave.Error, EOFError) as exc:
        raise SpeechUnavailable('Invalid speech WAV.') from exc
    if len(pcm) != frames * channels * width:
        raise SpeechUnavailable('Truncated speech WAV.')
    samples = array.array('h', pcm)
    peak = max(abs(x) for x in samples)
    rms = math.sqrt(sum(x*x for x in samples) / len(samples))
    if peak < 100 or rms < 10:
        raise SpeechUnavailable('Speech waveform is silent.')
    return {'sample_rate': rate, 'channels': channels, 'sample_width': width, 'frames': frames, 'duration_seconds': frames / rate, 'peak': peak, 'rms': round(rms, 2), 'non_silent': True}


def _invoke(text):
    if not _WORKER.is_file() or not _POWERSHELL.is_file():
        raise SpeechUnavailable('Windows Korean speech worker is missing.')
    try:
        completed = subprocess.run(
            [str(_POWERSHELL), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'RemoteSigned', '-File', str(_WORKER)],
            input=json.dumps({'text': text}, ensure_ascii=False).encode('utf-8'),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=TIMEOUT_SECONDS, check=False, shell=False,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SpeechUnavailable('Windows Korean speech did not finish.') from exc
    if completed.returncode != 0 or len(completed.stdout) > MAX_WAV_BYTES * 2:
        raise SpeechUnavailable('Windows Korean voice cannot run in this account.')
    try:
        result = json.loads(completed.stdout.decode('utf-8-sig'))
        audio = base64.b64decode(result['audio_base64'], validate=True)
        if result['language'] != 'ko-KR' or not isinstance(result['voice'], str):
            raise ValueError('Korean voice required')
    except (ValueError, TypeError, KeyError, UnicodeDecodeError, binascii.Error) as exc:
        raise SpeechUnavailable('Windows Korean speech returned an invalid response.') from exc
    metadata = inspect_wav(audio)
    return audio, {'voice': result['voice'], 'language': result['language'], 'backend': 'Windows System.Speech', **metadata}


def status(force=False):
    """Probe real Korean synthesis once per server process, not voice enumeration."""
    global _CACHE
    with _LOCK:
        if _CACHE is None or force:
            try:
                _, details = _invoke('안녕하세요. 한국어 음성 안내입니다.')
                _CACHE = {'available': True, **details, 'checked_at_unix': time.time(), 'local_only': True}
            except SpeechUnavailable:
                _CACHE = {'available': False, 'backend': 'Windows System.Speech', 'language': 'ko-KR', 'reason': '한국어 음성을 실행하지 못했습니다. Windows 사용자 계정으로 앱을 실행해 주세요.', 'checked_at_unix': time.time(), 'local_only': True}
        return dict(_CACHE)


def synthesize(text):
    """Return 22050 Hz, 16-bit mono PCM WAV for plain text; never executes input."""
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS or '\0' in text:
        raise ValueError(f'음성 안내는 1~{MAX_CHARS}자의 텍스트로 입력해 주세요.')
    with _LOCK:
        if not status()['available']:
            raise SpeechUnavailable('Windows 사용자 계정에서 한국어 음성을 활성화할 수 없습니다.')
        audio, _ = _invoke(text)
        return audio
