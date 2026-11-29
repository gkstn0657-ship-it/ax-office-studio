"""Small offline Korean intent classifier for the operator's scheduling dialogue."""
import math
import re
from collections import Counter, defaultdict

EXAMPLES={
    'agenda': ['오늘 일정 알려줘','내 일정을 정리해 줘','업무 스케줄을 읽어 줘','캘린더에 뭐가 잡혀 있어','이번 주 스케줄 요약해','지금 예정된 약속이 뭐야','브리핑 해줘','일정 목록 보여 줘','앞으로 잡힌 일정을 읊어 줘','현재 예약된 업무는 무엇이야','스케쥴을 정리해줘'],
    'fee': ['변경 수수료 얼마야','추가 비용이 있어','촬영 날짜 변경 비용 얼마예요','예약 변경 금액을 알려줘','발주서 수수료 알려줘','일정 바꾸면 돈 얼마나 들어'],
    'impact': ['왜 촬영을 옮겨야 해','영업 시연은 왜 그대로야','출시 연기 영향 설명해줘','어떤 약속을 바꿔야 해','양산품이 왜 필요해','촬영이랑 시연의 차이가 뭐야'],
    'schedule':['금요일 오전 열 시 가능합니다','다음 주 화요일로 바꿔 주세요','이 날짜 가능합니다','촬영 예약을 옮겨요','수요일 오후는 어려워요','그 시간은 안 돼요','대체 시간을 제안할게','내일 오후 여섯 시']
}


def grams(s):
    s=''.join(re.findall(r'[가-힣a-z0-9]',s.lower()))
    return Counter(s[i:i+n] for n in (2,3) for i in range(len(s)-n+1))


class IntentModel:
    def __init__(self):
        self.samples=[(label,grams(example)) for label,examples in EXAMPLES.items() for example in examples]
        frequencies=Counter(token for _,vector in self.samples for token in vector)
        self.weights={token:math.log((len(self.samples)+1)/(count+1))+1 for token,count in frequencies.items()}

    def score(self, query, sample):
        shared=query.keys() & sample.keys()
        num=sum(query[k]*sample[k]*self.weights[k]**2 for k in shared)
        def norm(v):return math.sqrt(sum((n*self.weights.get(k,2))**2 for k,n in v.items()))
        return num/(norm(query)*norm(sample) or 1)

    def predict(self, phrase):
        vector=grams(phrase)
        scores=defaultdict(float)
        for label,sample in self.samples:
            scores[label]=max(scores[label],self.score(vector,sample))
        ranked=sorted(scores.items(), key=lambda pair:pair[1], reverse=True)
        best,runner_up=ranked[:2]
        return best[0] if best[1]>=0.30 and best[1]-runner_up[1]>=0.06 else 'unknown'

