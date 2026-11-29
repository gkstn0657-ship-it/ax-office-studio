"""One release-delay case on a designated Google test calendar. All timestamps are KST."""
import datetime as dt
from contextlib import closing
import hashlib
import json
import os
import re
import sqlite3
import threading

KST=dt.timezone(dt.timedelta(hours=9))


def time_value(event):
    start=event['start']
    return start.get('dateTime') or start['date']


def date_value(iso):
    if len(iso)==10:
        return dt.date.fromisoformat(iso)
    return dt.datetime.fromisoformat(iso.replace('Z','+00:00')).astimezone(KST).date()


def event_dt(event, field):
    tick=event[field].get('dateTime')
    if not tick:
        raise ValueError('촬영은 시작·종료 시간이 있는 일정이어야 합니다.')
    return dt.datetime.fromisoformat(tick.replace('Z','+00:00')).astimezone(KST)


class LiveCase:
    def __init__(self, db_path, google, parser, config):
        self.db_path=db_path
        self.google=google
        self.parser=parser
        self.cfg=config
        self.lock=threading.RLock()
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS live_cases(case_key TEXT PRIMARY KEY, payload TEXT NOT NULL)')

    def key(self):
        return hashlib.sha256(json.dumps(self.cfg,sort_keys=True).encode()).hexdigest()

    def status(self):
        with closing(sqlite3.connect(self.db_path)) as db, db:
            entry=db.execute('SELECT payload FROM live_cases WHERE case_key=?',(self.key(),)).fetchone()
        return json.loads(entry[0]) if entry else {'phase':'new'}

    def save(self, case):
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute('INSERT OR REPLACE INTO live_cases VALUES (?,?)',(self.key(),json.dumps(case,ensure_ascii=False)))
        return case

    def observe(self):
        with self.lock:
            case=self.status()
            release=self.google.get_event(self.cfg['release'])
            day=date_value(time_value(release))
            if case['phase']=='new':
                return self.save({'phase':'watching','release_date':day.isoformat(),'release_event':release['id']})
            if day<=dt.date.fromisoformat(case['release_date']):
                return case
            if case['phase']=='applying':
                raise ValueError('진행 중인 캘린더 변경의 결과를 먼저 확인하세요.')
            sale=self.google.get_event(self.cfg['sales'])
            shoot=self.google.get_event(self.cfg['shoot'])
            if release['id']!=self.cfg['release'] or sale['id']!=self.cfg['sales'] or shoot['id']!=self.cfg['shoot']:
                raise ValueError('원본 일정 ID를 확인할 수 없습니다.')
            ref=self.cfg['order']
            doc=self.google.read_evidence(self.cfg['file'])
            doc=doc if isinstance(doc,str) else doc.get('text',doc.get('content',''))
            if not all(v in doc for v in [ref,self.cfg['product'],'시제품','최종 양산품']):
                raise ValueError('제품·발주 번호·납품 조건이 원본과 일치하지 않습니다.')
            fee=re.search(r'수수료[^\d]{0,18}([\d,]+)\s*원',doc)
            if not fee:
                raise ValueError('발주서에서 일정 변경 수수료를 확인할 수 없습니다.')
            if not all(self.cfg['product'] in (e.get('summary','')+' '+e.get('description','')) for e in [sale,shoot,release]):
                raise ValueError('세 일정의 제목 또는 설명에서 동일한 제품명을 확인하세요.')
            start=event_dt(shoot,'start')
            op=hashlib.sha256((release['id']+str(release['etag'])+shoot['id']+ref).encode()).hexdigest()[:24]
            return self.save({'phase':'affected' if start.date()<day else 'watching','op':op,
                'before':case['release_date'],'release_date':day.isoformat(),'release_event':release['id'],
                'sales_event':sale['id'],'sales_start':time_value(sale),'shoot_event':shoot['id'],'etag':shoot['etag'],
                'current_start':start.isoformat(),'current_end':event_dt(shoot,'end').isoformat(),
                'cost':int(fee[1].replace(',','')),'ref':ref,'evidence':doc[:5000]})

    def inquiry(self):
        with self.lock:
            c=self.status()
            if c.get('thread_id'):return c
            if c['phase']!='affected':raise ValueError('조율이 필요한 출시 연기를 먼저 확인하세요.')
            msg=self.google.send_mail(c['op'],'inquiry',f"[{c['ref']}] 촬영 일정 문의",
                f"{self.cfg['product']} 출시일이 {c['release_date']}로 바뀌었습니다. 이후 가능한 촬영 날짜와 시간을 한국 시간으로 알려주세요.")
            c.update(phase='contacted',thread_id=msg.get('threadId') or msg['thread_id'],
                     inquiry_id=msg.get('id') or msg.get('message_id'))
            return self.save(c)

    def propose(self, text, source, op, now=None, transcript=None):
        with self.lock:
            c=self.status()
            if c.get('op')!=op or c['phase'] not in ('affected','contacted','pending','clarify'):
                raise ValueError('이미 종료되었거나 다른 출시 변경 사건입니다.')
            parsed=self.parser(text, now=now) if now else self.parser(text)
            if parsed['status']!='ready':
                c.update(phase='clarify',last_text=text,question=parsed.get('reason','가능한 날짜와 시간을 하나 알려주세요.'))
                return self.save(c)
            proposed=dt.datetime.fromisoformat(parsed['proposed_at']).astimezone(KST)
            if proposed.date()<dt.date.fromisoformat(c['release_date']) or proposed<=dt.datetime.now(KST):
                raise ValueError('출시일 이후의 미래 시간을 지정하세요.')
            duration=dt.datetime.fromisoformat(c['current_end'])-dt.datetime.fromisoformat(c['current_start'])
            review=hashlib.sha256((op+source+text+proposed.isoformat()).encode()).hexdigest()
            c.update(phase='pending',review=review,last_text=transcript or text,reply_source=source,
                     proposed_at=proposed.isoformat(),end=(proposed+duration).isoformat())
            return self.save(c)

    def read_reply(self):
        with self.lock:
            c=self.status()
            if not c.get('thread_id'):raise ValueError('먼저 테스트 수신자에게 문의하세요.')
            replies=self.google.read_replies(c['thread_id'])['replies']
            if not replies:raise ValueError('확인된 회신이 없습니다.')
            msg=max(replies,key=lambda m:int(m.get('internal_date') or 0))
            received=dt.datetime.fromtimestamp(int(msg['internal_date'])/1000,KST) if msg.get('internal_date') else None
            result=self.propose(msg.get('text') or '',msg['message_id'],c['op'],now=received)
            if result['phase']=='clarify' and not result.get('clarification_id'):
                followup=self.google.send_mail(c['op'],'clarification',f"[{c['ref']}] 촬영 일정 문의",
                    '촬영이 가능한 날짜 하나와 오전·오후를 포함한 시각을 한국 시간으로 알려주세요.',
                    thread_id=c['thread_id'],reply_to_message_id=msg['message_id'])
                result['clarification_id']=followup['message_id']
                self.save(result)
            return result

    def decide(self, verdict, review):
        with self.lock:
            c=self.status()
            if not review or c.get('review')!=review:raise ValueError('회신이 바뀌었습니다. 최신 변경안을 확인하세요.')
            if c['phase'] in ('approved','rejected'):return c
            if c['phase'] not in ('pending','applying'):raise ValueError('승인할 변경안이 없습니다.')
            if verdict=='reject' and c['phase']=='pending':
                c['phase']='rejected'
                return self.save(c)
            if verdict!='approve':raise ValueError('진행 중인 변경은 취소할 수 없습니다.')
            retry=c['phase']=='applying'
            if date_value(time_value(self.google.get_event(c['release_event']))).isoformat()!=c['release_date']:
                raise ValueError('출시일이 다시 변경되었습니다. 원본을 다시 조회하세요.')
            existing=self.google.get_event(c['shoot_event'])
            if existing.get('id')!=c['shoot_event']:raise ValueError('원본 일정 ID 불일치')
            same=(event_dt(existing,'start')==dt.datetime.fromisoformat(c['proposed_at']) and
                  event_dt(existing,'end')==dt.datetime.fromisoformat(c['end']))
            if not (retry and same) and existing['etag']!=c['etag']:
                raise ValueError('원본 촬영 일정이 바뀌었습니다. 최신 일정으로 재조율하세요.')
            c['phase']='applying'
            self.save(c)
            if not (retry and same):
                self.google.patch_event(c['shoot_event'],etag=c['etag'],start={'dateTime':c['proposed_at'],'timeZone':'Asia/Seoul'},
                                        end={'dateTime':c['end'],'timeZone':'Asia/Seoul'})
            verified=self.google.get_event(c['shoot_event'])
            if verified['id']!=c['shoot_event'] or event_dt(verified,'start')!=dt.datetime.fromisoformat(c['proposed_at']) or event_dt(verified,'end')!=dt.datetime.fromisoformat(c['end']):
                raise ValueError('캘린더 변경 후 원본 재조회가 일치하지 않습니다.')
            if c.get('thread_id'):
                if date_value(time_value(self.google.get_event(c['release_event']))).isoformat()!=c['release_date']:
                    raise ValueError('원본 출시일이 바뀌어 확정 메일 발송을 보류했습니다.')
                msg=self.google.send_mail(c['op'],'confirmation',f"[{c['ref']}] 촬영 일정 문의",
                    f"촬영 일정을 {c['proposed_at']} (한국 시간)으로 확정했습니다.",thread_id=c['thread_id'])
                c['confirmation_id']=msg.get('id') or msg.get('message_id')
            c.update(phase='approved',verified_event=verified['id'],
                     notification='email' if c.get('confirmation_id') else 'phone_only')
            return self.save(c)

