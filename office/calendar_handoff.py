"""Trusted local bridge for Codex's connected Google Calendar.

pending lists approved handoffs only. claim returns the exact connector
arguments or a read/recovery instruction. Pass the actual event JSON from a
fresh read_event on stdin for record (or claim --before for a bound update).
The script never accesses Google credentials or performs a network mutation.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

from phone_calendar import MARKER, PhoneCalendar, PhoneCalendarError

ROOT = Path(__file__).resolve().parent


def read_event():
    raw = sys.stdin.buffer.read(131073)
    if len(raw) > 131072:
        raise ValueError
    event = json.loads(raw.decode('utf-8-sig'))
    if isinstance(event, dict) and isinstance(event.get('event'), dict):
        event = event['event']
    if not isinstance(event, dict) or not (event.get('id') or event.get('event_id')):
        raise PhoneCalendarError('Google에서 방금 다시 읽은 일정 JSON이 필요합니다.')
    return event


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=ROOT/'data')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('bind', help='Use the connected Codex account after spoken approval; local setup only.')
    commands.add_parser('pending')
    claim = commands.add_parser('claim')
    claim.add_argument('operation_id')
    claim.add_argument('--before', action='store_true')
    commands.add_parser('record').add_argument('operation_id')
    args = parser.parse_args()
    bridge = PhoneCalendar(args.data)
    if args.command == 'bind':
        binding = {'calendar_id': 'primary', 'marker': MARKER, 'connector_enabled': True}
        bridge.data.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=bridge.data) as draft_dir:
            pending = Path(draft_dir)/'binding.json'
            pending.write_text(json.dumps(binding), encoding='utf-8')
            try:
                if os.name == 'nt':
                    pending.rename(bridge.bind_path)
                else:
                    os.link(pending, bridge.bind_path)
            except FileExistsError:
                if bridge._bind() is None:
                    raise PhoneCalendarError('기존 캘린더 연결 파일을 확인하세요.') from None
        return {'binding': 'primary', 'mode': bridge.status()['mode'], 'google_request_sent': False}
    if args.command == 'pending':
        return {'mode':bridge.status()['mode'],'operations':[
            {'operation_id':r['operation_id'],'status':r['status']} for r in bridge._rows()
            if r['status'] in ('awaiting_connector','connector_dispatched')]}
    if args.command == 'claim':
        return bridge.claim_connector(args.operation_id, read_event() if args.before else None)
    return bridge.record_connector_result(args.operation_id,read_event())


if __name__ == '__main__':
    try:
        print(json.dumps(main(),ensure_ascii=False))
    except (PhoneCalendarError, ValueError, OSError) as error:
        print(json.dumps({'error':str(error) if isinstance(error,PhoneCalendarError) else '입력 파일과 일정 형식을 확인하세요.'},ensure_ascii=False),file=sys.stderr)
        sys.exit(1)
