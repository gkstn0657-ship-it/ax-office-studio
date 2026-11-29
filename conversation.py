"""Korean scheduling conversation. Calendar mutations belong to the approval screen."""
import datetime as dt
from contextlib import closing
import json
import os
import re
import sqlite3
import urllib.request
from urllib.parse import urlsplit
from intent import IntentModel
from engine import DATE_RE, NEG_RE, UNCERTAIN_RE

KST = dt.timezone(dt.timedelta(hours=9))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Conversation:
    def __init__(self, engine, db_path):
        self.engine = engine
        self.intents = IntentModel()
        self.db_path = db_path
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS dialogue(context TEXT PRIMARY KEY, fragment TEXT)')

    def model_status(self):
        enabled = bool(os.getenv('GMS_KEY') and os.getenv('AX_GMS_CHAT_URL') and os.getenv('AX_GMS_MODEL'))
        return {'configured': enabled, 'model': os.getenv('AX_GMS_MODEL') if enabled else None}

    def interpret(self, text, now=None):
        result = self.engine.parse(text, now=now)
        guarded = (result.get('status') != 'clarify' or result.get('rejected') or result.get('candidates')
                   or NEG_RE.search(text) or UNCERTAIN_RE.search(text) or len(DATE_RE.findall(text)) > 1
                   or re.search(r'또는|아니면|혹은|중에서|가능한지|할지',text))
        if guarded or not self.model_status()['configured']:
            return {**result, 'interpreter': '한국어 일정 규칙'}
        # The model can select an exact quotation. Application code parses the quotation;
        # the model has no tools, calendar access, approval authority or ability to invent a date.
        url = os.environ['AX_GMS_CHAT_URL']
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
            return {**result, 'interpreter': '한국어 일정 규칙', 'model_status':'endpoint_invalid'}
        instruction = ('한국어 일정 회신에서 발신자가 유일하게 가능하다고 명시적으로 제시한 날짜와 시간의 '
                       '연속 원문만 추출해 {"quote":"..."} 로 답하세요. 여러 후보, 부정, 상대방의 질문, '
                       '조건부, 불확실한 문장에는 {"quote":""} 로 답하세요. 임의로 날짜를 만들지 마세요.')
        body = {'model': os.environ['AX_GMS_MODEL'], 'messages': [
            {'role':'system', 'content':instruction}, {'role':'user','content':text}]}
        request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
            'Content-Type':'application/json', 'Authorization':'Bearer '+os.environ['GMS_KEY']})
        try:
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=7) as response:
                answer = json.load(response)
            quote = json.loads(answer['choices'][0]['message']['content'])['quote']
            if isinstance(quote,str) and quote and quote in text:
                parsed_quote = self.engine.parse(quote, now=now)
                if parsed_quote.get('status') == 'ready':
                    return {**parsed_quote, 'interpreter':answer.get('model', body['model']), 'quote':quote}
            return {**result, 'interpreter':answer.get('model', body['model'])}
        except Exception:
            return {**result, 'interpreter':'한국어 일정 규칙', 'model_status':'unavailable'}

    def information(self, text, *, events=None, ref=None, fee=None):
        intent=self.intents.predict(text)
        explicit_time=any(self.parts(text)) or re.search(r'\d+시',text)
        if not explicit_time and intent in ('fee','impact'):
            if ref is None:
                state=self.engine.state()
                order=next(o for o in state['purchase_orders'] if o['ref']==state['project']['active_order_ref'])
                ref,fee=order['ref'],order['change_fee']
            answer=(f"{ref} 발주서의 촬영 변경 수수료는 {fee:,}원입니다."
                    if intent=='fee' else '영업 시연에는 기존 시제품을 사용할 수 있습니다. 촬영에는 최종 양산품이 필요해 출시일과 겹치면 촬영팀과 시간을 다시 잡습니다.')
            return {'status':'information','speech':answer,'interpreter':'로컬 한국어 의도 분류'}
        if intent=='agenda' or re.search('브리핑|일정.{0,4}(알려|정리|보여|목록)|스케[줄쥴].{0,4}(알려|정리)', text):
            if events is None:
                state=self.engine.state()
                events=[{'title':'루멘 미니 출시','start':state['project']['release_after']},*state['calendar_events']]
            events=sorted(events,key=lambda ev:ev['start'])
            today=dt.datetime.now(KST).date()
            if '오늘' in text or '내일' in text:
                day=today+dt.timedelta(days=int('내일' in text))
                events=[e for e in events if dt.date.fromisoformat(e['start'][:10])==day]
            elif re.search(r'(이번|다음)\s*주',text):
                start=today-dt.timedelta(days=today.weekday())+dt.timedelta(days=7 if '다음' in text else 0)
                events=[e for e in events if start<=dt.date.fromisoformat(e['start'][:10])<start+dt.timedelta(days=7)]
            def spoken_event(event):
                stamp=str(event['start'])
                day=dt.date.fromisoformat(stamp[:10])
                phrase=f"{event['title']} 일정은 {day.month}월 {day.day}일"
                if len(stamp)>10:
                    hour,minute=map(int,stamp[11:16].split(':'))
                    phrase+=f" {'오전' if hour<12 else '오후'} {hour%12 or 12}시"
                    if minute:
                        phrase+=f" {minute}분"
                return phrase+'입니다.'
            agenda = ' '.join(spoken_event(e) for e in events)
            return {'status':'agenda','speech':agenda or '해당 기간에 등록된 업무 일정이 없습니다.','events':events}
        return None

    def reply(self, text, context, request_id):
        text = text.strip()
        if not 1 <= len(text) <= 1500:
            raise ValueError('1~1500자의 회신을 입력해 주세요.')
        info=self.information(text)
        if info:
            return info
        with closing(sqlite3.connect(self.db_path)) as db, db:
            prior = db.execute('SELECT fragment FROM dialogue WHERE context=?',(context,)).fetchone()
            answer = self.interpret(text)
            combined = text
            if answer.get('status') != 'ready' and prior and prior[0] and self.complement(prior[0],text):
                combined = prior[0]+' '+text
                answer = self.interpret(combined)
            if answer.get('status') != 'ready':
                fragment = text if self.single_fragment(text) else ''
                db.execute('INSERT OR REPLACE INTO dialogue VALUES (?,?)',(context,fragment))
                return {'status':'clarify','speech':answer.get('reason') or '가능한 날짜와 오전·오후를 포함한 시간을 하나 말씀해 주세요.',
                        'interpreter':answer['interpreter']}
            db.execute('DELETE FROM dialogue WHERE context=?',(context,))
        result = self.engine.propose(answer.get('quote') or combined, request_id=request_id, original_text=combined)
        if result.get('status') not in ('pending','approved','rejected'):
            return {**result,'speech':result.get('reason') or '정확한 날짜와 시간을 한 번 더 말씀해 주세요.'}
        return {**result,'interpreter':answer['interpreter'],'speech':'일정 변경안을 작성했습니다. 변경 시각과 수수료를 확인해 주세요.'}

    @staticmethod
    def parts(text):
        return (bool(re.search(r'\d{4}-\d{2}-\d{2}|\d+월\s*\d+일|[월화수목금토일]요일|내일|모레',text)),
                bool(re.search(r'\d{1,2}:\d{2}|(?:오전|오후)\s*[\d한두세네다섯여섯일곱여덟아홉열]+\s*시',text)))

    @classmethod
    def single_fragment(cls,text):
        return (len(text)<60 and sum(cls.parts(text))==1 and not NEG_RE.search(text)
                and not UNCERTAIN_RE.search(text) and not re.search(r'또는|혹은',text))

    @classmethod
    def complement(cls,left,right):
        return cls.single_fragment(left) and cls.single_fragment(right) and cls.parts(left)!=cls.parts(right)

