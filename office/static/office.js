'use strict';
const el=id=>document.getElementById(id);
const token=document.querySelector('meta[name=ax-token]').content;
const voice=new OfficeVoice(token,alertUser);
let packet, pending, timer, listen, activeCall=null, busy=false,practiceSession=null;
const text=(tag,value,cls)=>{const n=document.createElement(tag);n.textContent=value??'';if(cls)n.className=cls;return n;};
const dateLabel=t=>String(t||'').slice(0,16).replace('T',' ');
const won=n=>new Intl.NumberFormat('ko-KR').format(n)+'원';
const local=()=>el('mode').value==='local';
const labels={approved:'승인 완료',rejected:'거절',pending:'승인 대기',stale:'이전 변경안',conflict:'처리 상태 확인',release_delayed:'출시일 변경',proposal_created:'변경안 작성',proposal_approved:'촬영 일정 변경',proposal_rejected:'변경안 거절',proposal_stale:'변경안 만료',bootstrap:'시연 일정 준비',confirmed:'변경 완료',maintained:'유지',needs_coordination:'조율 필요',scheduled:'예약',new:'연결 준비',watching:'변경 감시',affected:'조율 필요',contacted:'회신 대기',clarify:'추가 회신 필요',applying:'원본 재확인'};
function alertUser(s){el('notice').textContent=s;clearTimeout(timer);timer=setTimeout(()=>{el('notice').textContent='';},6500);}
async function post(action,params={}){const headers={'Content-Type':'application/json','X-AX-Token':token};
 if(['decide','google-decide'].includes(action)&&el('opSecret')?.value){
   headers['X-AX-Operator']=btoa(String.fromCharCode(...new TextEncoder().encode(el('opSecret').value)));
 }
 const response=await fetch('/api/'+action,{method:'POST',headers,body:JSON.stringify({order:el('order').value,mode:el('mode').value,request_id:crypto.randomUUID(),...params})});const data=await response.json();if(!response.ok)throw Error(data.error||'요청을 확인해 주세요.');return data;}
function details(entries){const dl=document.createElement('dl');for(const [k,v] of entries){const row=document.createElement('div');row.append(text('dt',k),text('dd',v));dl.append(row);}return dl;}
function event(title,start,reason,flag){const row=text('div','','event');const middle=document.createElement('div');middle.append(text('b',title),text('small',reason));row.append(text('span',String(start).slice(5,10).replace('-','/'),'datebox'),middle,text('span',flag,'tag'));return row;}
function dateAfter(iso,n){const d=new Date(iso.slice(0,10)+'T03:00:00Z');d.setUTCDate(d.getUTCDate()+n);return d.toISOString().slice(0,10);}
function draw(p){
 packet=p;document.dispatchEvent(new CustomEvent('ax-state',{detail:p}));const s=p.state,proj=s.project,g=p.live||{phase:'new'},isLocal=local(),its=p.integrations;
 el('localDelay').hidden=!isLocal;el('liveActions').hidden=isLocal;el('speechForm').hidden=!isLocal;el('speechSwitch').hidden=!isLocal;
 el('releaseBadge').textContent=isLocal?'로컬 캘린더':'Google 테스트 캘린더';
 el('observe').disabled=!its.google;el('inquiry').disabled=!its.google||g.phase!=='affected';el('readReply').disabled=!its.google||!g.thread_id||!['contacted','pending','clarify'].includes(g.phase);
 el('liveHint').textContent=!its.google?'Google 테스트 계정과 전용 일정 세 개를 연결하면 원본 변경을 조회할 수 있습니다.':g.phase==='new'?'먼저 기존 출시일을 읽은 뒤, 테스트 캘린더에서 출시일을 연기하세요.':(labels[g.phase]||g.phase);
 el('mic').disabled=!isLocal;el('dial').disabled=!its.phone||(!isLocal&&!its.google);el('dial').title=its.phone?'등록된 테스트 번호에 한 통 발신':'전화 테스트 번호와 콜백 연결이 필요합니다';el('dial').hidden=true;el('collect').hidden=true;
 el('parser').textContent=its.model.configured?'언어 모델 연결 설정됨':'한국어 일정 규칙';
 const e=el('events');e.replaceChildren();
 if(isLocal){e.append(event('루멘 미니 출시',proj.release_after,'기준일 '+proj.release_before,proj.incident?'연기':'예정'));
 for(const v of s.calendar_events)e.append(event(v.title,v.start,dateLabel(v.start)+' · '+v.reason,labels[v.status]||'예약'));
 el('release').min=dateAfter(proj.release_after,1);
 if(!el('release').value||el('release').value<el('release').min)el('release').value=dateAfter(proj.release_after,4);
 }else if(g.release_date){e.append(event('루멘 미니 출시',g.release_date,'Google Calendar 원본','조회'));
 if(g.sales_event)e.append(event('영업 시연',g.sales_start,'기존 시제품 사용 가능 · 원래 일정 유지','유지'));
 if(g.current_start)e.append(event('외주 촬영',g.verified_event?g.proposed_at:g.current_start,g.verified_event?'원본 ID와 변경 시각 재조회 완료':'최종 양산품 필요',g.verified_event?'변경 완료':'조율')); }
 pending=isLocal?[...s.commands].sort((a,b)=>String(b.created_at).localeCompare(String(a.created_at))).find(c=>c.status==='pending'&&c.revision===proj.revision):g.phase==='pending'||g.phase==='applying'?{id:g.review,status:g.phase,proposal:{proposed_at:g.proposed_at,original_text:g.last_text,cost:g.cost,order_ref:g.ref,evidence:g.evidence}}:null;
 const recent=pending||(isLocal?s.commands[0]:null);
 const review=el('reviewContent');review.replaceChildren();el('decision').hidden=!pending;
 el('approvalStatus').textContent=recent?(labels[recent.status]||recent.status):!isLocal?(labels[g.phase]||'대기'):'대기';
 if(recent){const v=recent.proposal;review.append(details([['변경 대상','외주 촬영'],['제안 시각 · KST',dateLabel(v.proposed_at)],['변경 수수료',won(v.cost)],['발주서',v.order_ref]]),text('p','“'+v.original_text+'”','quote'));if(v.evidence)review.append(text('p',v.evidence,'small'));}
 else review.append(text('p','촬영팀이 대체 시간을 제안하면 변경 시각과 발주서 수수료가 여기에 표시됩니다.','empty'));
 el('reject').disabled=!isLocal&&g.phase==='applying';el('approve').textContent=!isLocal&&g.phase==='applying'?'원본 재조회 · 확정 확인':'비용 승인 · 일정 변경';
 const target=p.phone_calendar||{};
 if(isLocal&&target.ready&&target.command_id){
   if(pending?.id===target.command_id){
     review.append(text('p','실제 통화에서 상대가 확인한 시간입니다. 승인 대상은 Google의 [AX 전화 연동 검증] 일정입니다.','small'));
     el('approve').textContent='승인 · Google 일정에 반영';
   }else if(s.commands.some(c=>c.id===target.command_id&&c.status==='approved')){
     const finished=target.status==='verified';
     review.append(text('p',finished?'Google 원본 일정에서 변경 시각을 확인했습니다.':'통화 일정 승인 완료 · Google 원본 확인 대기','small'));
     if(!finished){
       const retry=text('button','Google 반영 상태 확인');
       retry.onclick=()=>go('decide',{command_id:target.command_id,verdict:'approve',phone_calendar:true});
       review.append(retry);
     }
   }
 }
 const audit=el('audit');audit.replaceChildren();for(const item of (isLocal?p.audit||[]:[]).slice(0,5)){const li=document.createElement('li');li.append(text('span',labels[item.action]||'업무대장 기록'),text('time',String(item.at).slice(11,16)));audit.append(li);}
 if(!isLocal)audit.append(text('li',g.verified_event?'원본 일정 ID 확인 · '+g.verified_event:labels[g.phase]||'조회 대기'));
 const calendarConnection=its.google?'출시 연기·메일 계정 설정됨':target.ready?
   (target.mode==='codex_connector_after_approval'?'실제 통화 승인 후 Codex에서 반영':'통화 승인 후 원본 캘린더에 반영'):'설정 필요';
 el('connections').replaceChildren(...details([['모델',its.model.configured?its.model.model:'로컬 규칙 사용'],['업무 전화',its.business_voice?'Vonage 회선 설정됨':'Vonage 회선 설정 필요'],['Google',calendarConnection]]).childNodes);
}
function message(who,s){el('discussion').append(text('p',who+' · '+s,'msg'));el('discussion').scrollTop=el('discussion').scrollHeight;}
function speak(s,after){if(el('tts').checked)voice.speak(s,()=>{if(practiceSession&&!listen&&local())after?.();});}
async function go(action,params={}){if(busy)return;busy=true;try{const p=await post(action,params);draw(p);const r=p.result||{};
 if(action==='say'){message('나',params.text);message('비서',r.speech);speak(r.speech);el('utterance').value='';}
 else if(action==='practice-start'||action==='practice-turn'){
   if(params.text)message('상대',params.text);
   practiceSession=r.done?null:r.session;
   el('practice').textContent=practiceSession?'연습 통화 종료':'브라우저 통화 연습';
   el('utterance').value='';message('전화 비서',r.speech);speak(r.speech,practiceSession?()=>el('mic').click():null);
   if(r.proposal_result?.status==='clarify')message('업무 비서',r.proposal_result.reason);
   if(r.done)alertUser(r.proposal_result?.status==='pending'?'통화에서 확인한 시간을 승인 화면에 올렸습니다.':'연습 통화가 종료됐습니다.');
 }
 else if(action==='dial'){
   activeCall={context:r.context_id,expires:Date.now()+600000};
   alertUser('테스트 번호로 발신을 요청했습니다. 통화에서 확인한 시간은 이 화면에 표시됩니다.');
 }
 else if(action==='call-result'){activeCall=null;alertUser(r.reason||'통화 결과를 가져왔습니다. 변경안을 확인하세요.');}
 else if(action==='delay')alertUser('변경된 출시일과 영향을 확인했습니다.');
 else alertUser(labels[r.status]||labels[r.phase]||'처리 결과를 확인했습니다.');
 }catch(err){alertUser(err.message);}finally{busy=false;}}
async function load(){try{const r=await fetch('/api/state?order='+encodeURIComponent(el('order').value));draw(await r.json());}catch(err){alertUser('앱 서버 연결을 확인하세요.');}}
window.addEventListener('focus',()=>{if(!busy&&!practiceSession)load();});
function stopPractice(){practiceSession=null;if(listen)listen.abort();voice.stop();el('practice').textContent='브라우저 통화 연습';}
el('order').onchange=el('mode').onchange=()=>{activeCall=null;stopPractice();el('discussion').replaceChildren();el('release').value='';load();};
el('delay').onclick=()=>go('delay',{date:el('release').value});
el('example').onclick=()=>{const d=dateAfter(packet.state.project.release_after,2);el('utterance').value=d+' 오전 10시에 촬영 가능합니다.';el('utterance').focus();};
el('speechForm').onsubmit=e=>{e.preventDefault();if(el('utterance').value.trim())go(practiceSession?'practice-turn':'say',{text:el('utterance').value.trim(),session:practiceSession});};
el('approve').onclick=()=>pending&&go(local()?'decide':'google-decide',{command_id:pending.id,review:pending.id,verdict:'approve',phone_calendar:local()&&packet.phone_calendar?.command_id===pending.id});
el('reject').onclick=()=>pending&&go(local()?'decide':'google-decide',{command_id:pending.id,review:pending.id,verdict:'reject'});
el('observe').onclick=()=>go('google-observe');el('inquiry').onclick=()=>go('google-inquiry');el('readReply').onclick=()=>go('google-reply');
el('dial').onclick=()=>go('dial');el('collect').onclick=()=>go('call-result');
el('mic').onclick=()=>{const Rec=window.SpeechRecognition||window.webkitSpeechRecognition;if(!Rec){alertUser('이 브라우저는 음성 입력을 지원하지 않습니다. 회신을 입력해 주세요.');return;}if(listen){listen.stop();return;}listen=new Rec();listen.lang='ko-KR';listen.interimResults=false;
listen.onresult=e=>{el('utterance').value=e.results[0][0].transcript;if(practiceSession){go('practice-turn',{session:practiceSession,text:el('utterance').value});}else{el('utterance').focus();alertUser('인식된 문장을 확인한 뒤 비서에게 전달하세요.');}};listen.onerror=e=>alertUser(e.error==='not-allowed'?'마이크 사용 권한이 필요합니다.':'음성 입력을 완료하지 못했습니다. 다시 말하거나 입력해 주세요.');
listen.onend=()=>{listen=null;el('mic').textContent='마이크로 말하기';};try{listen.start();el('mic').textContent='듣기 중 · 중지';}catch(err){listen=null;alertUser('마이크를 열 수 없습니다.');}};
const practiceButton=document.createElement('button');practiceButton.id='practice';practiceButton.textContent='브라우저 통화 연습';el('mic').before(practiceButton);
practiceButton.onclick=()=>{if(practiceSession){stopPractice();alertUser('연습 통화를 종료했습니다.');}else if(local()){voice.unlock();el('tts').checked=true;go('practice-start');}else{alertUser('통화 연습은 로컬 시연 모드에서 시작하세요.');}};
el('tts').onchange=()=>{if(el('tts').checked)voice.unlock();else voice.stop();};
const voiceTest=document.createElement('button');voiceTest.type='button';voiceTest.id='voiceTest';voiceTest.textContent='한국어 음성 듣기';el('speechSwitch').after(voiceTest);
voiceTest.onclick=()=>{voice.unlock();voice.speak('안녕하세요. AX 일정 비서입니다. 오늘 어떤 일정을 정리해 드릴까요?');};
const hint=document.createElement('small');hint.className='small';hint.textContent='연습 통화는 이 브라우저에서 진행합니다. 음성 인식 시 브라우저의 음성 서비스가 마이크 입력을 처리할 수 있습니다.';el('speechSwitch').after(hint);
const watch=document.createElement('input');watch.type='checkbox';watch.id='watch';const watchLabel=document.createElement('label');watchLabel.append(watch,document.createTextNode(' 화면이 열린 동안 30초마다 원본 일정 확인'));el('liveActions').append(document.createElement('br'),watchLabel);
setInterval(async()=>{
 if(!activeCall||busy)return;
 if(Date.now()>activeCall.expires){activeCall=null;alertUser('통화 확인 대기를 마쳤습니다. 통화 결과 가져오기로 다시 확인할 수 있습니다.');return;}
 const call=activeCall;
 busy=true;
 try{
   const p=await post('poll-call',{context_id:call.context});
   if(call!==activeCall||p.result.status==='waiting')return;
   activeCall=null;draw(p);alertUser(p.result.reason||'통화 결과를 가져왔습니다. 변경안을 확인하세요.');
 }catch(err){if(call===activeCall){activeCall=null;alertUser(err.message);}}finally{busy=false;}
},4000);
setInterval(async()=>{if(!watch.checked||local()||busy||!packet?.integrations.google)return;busy=true;try{const prev=packet.live;const data=await post('google-observe');draw(data);if(prev?.phase!==data.live?.phase||prev?.release_date!==data.live?.release_date)alertUser('원본 출시 일정 변경을 확인했습니다.');}catch(err){watch.checked=false;alertUser(err.message);}finally{busy=false;}},30000);
load();
