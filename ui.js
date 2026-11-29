import { createSession, handleApi } from './worker.mjs';

const $ = id => document.getElementById(id);
const STORAGE = 'ax-office-showcase-state-v1';
const money = value => new Intl.NumberFormat('ko-KR').format(value) + '원';
const requestId = () => crypto.randomUUID();
const DATE_FORMAT = new Intl.DateTimeFormat('ko-KR', {timeZone:'Asia/Seoul',month:'long',day:'numeric'});
const TIME_FORMAT = new Intl.DateTimeFormat('ko-KR', {timeZone:'Asia/Seoul',hour:'numeric',minute:'2-digit',hour12:true});
const dateLabel = value => {const d=new Date(String(value).length===10?value+'T12:00:00+09:00':value);return Number.isNaN(d.getTime())?'일시를 확인해 주세요':DATE_FORMAT.format(d)};
const dateTime = value => dateLabel(value)+' '+TIME_FORMAT.format(new Date(value));
const text = (tag, value, className) => {const node=document.createElement(tag);node.textContent=value??'';if(className)node.className=className;return node};
let state = null, started = false, busy = false, apiUnavailable = false, recognition = null, lastSpeech = '';
let soundEnabled = false;
const intro = new Audio('./intro.wav');
intro.preload='none';

function feedback(value='') {$('console-feedback').textContent=value;}
function save() {try {if(started)localStorage.setItem(STORAGE,JSON.stringify(state));else localStorage.removeItem(STORAGE);}catch { /* The demo still works when browser storage is unavailable. */ }}
function restore() {
  try {
    const saved=JSON.parse(localStorage.getItem(STORAGE)||'null');
    if(saved?.schema===1&&saved.mode==='simulation'&&Array.isArray(saved.call?.transcript)&&saved.calendar_events?.length===2){state=saved;started=true;return;}
  } catch { }
  state=createSession({company:$('contact-name').value,order_ref:$('order-ref').value});
}
function setBusy(value) {
  busy=value;
  $('start-call').disabled=value;
  $('reset-demo').disabled=value;
  $('send-reply').disabled=value||!started||state.call.stage==='awaiting_approval';
  $('approve-change').disabled=value;
  $('reject-change').disabled=value;
  document.querySelectorAll('[data-suggestion]').forEach(button=>button.disabled=value||!started||state.call.stage==='awaiting_approval');
  $('workbench').setAttribute('aria-busy',String(value));
}
async function localPacket(action,payload) {
  const response=await handleApi(new Request('https://demo.invalid/api/demo/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}));
  const result=await response.json();
  if(!response.ok)throw Error(result.error||'입력한 내용을 다시 확인해 주세요.');
  return result;
}
async function request(action,payload) {
  if(!apiUnavailable&&/^https?:$/.test(location.protocol)) {
    const abort=new AbortController();const timeout=setTimeout(()=>abort.abort(),6000);
    try {
      const response=await fetch('/api/demo/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal:abort.signal});
      if([404,405,501].includes(response.status)||!response.headers.get('Content-Type')?.includes('application/json'))apiUnavailable=true;
      else {
        const packet=await response.json();
        if(!response.ok)throw Object.assign(Error(packet.error||'입력한 내용을 다시 확인해 주세요.'),{handled:true});
        return packet;
      }
    } catch(error) {if(error.handled)throw error;apiUnavailable=true;}
    finally {clearTimeout(timeout);}
  }
  return localPacket(action,payload);
}
function speakOptional(value) {
  if(!soundEnabled||!('speechSynthesis' in window))return;
  const voice=speechSynthesis.getVoices().find(v=>/^ko(?:-|_)/i.test(v.lang));
  if(!voice)return;
  intro.pause();intro.currentTime=0;
  const utterance=new SpeechSynthesisUtterance(value);utterance.voice=voice;utterance.lang='ko-KR';utterance.rate=1;
  speechSynthesis.cancel();speechSynthesis.speak(utterance);
}
function renderMessages() {
  if(!started)return;
  const log=$('conversation-log');
  log.replaceChildren();
  for(const item of state.call.transcript||[]) {
    const visitor=['user','visitor','human'].includes(item.role);
    const row=text('div','',`message ${visitor?'visitor':'assistant'}`);
    row.append(text('span',visitor?(state.company+' · 가상 상대'):'AX 비서','message-label'),text('div',item.text,'message-text'));
    log.append(row);
  }
  log.scrollTop=log.scrollHeight;
}
function currentCommand() {const latest=[...(state.commands||[])].reverse();return latest.find(cmd=>cmd.status==='pending')||latest[0]||null;}
function appendDetail(dl,label,value,className) {const row=document.createElement('div');row.append(text('dt',label),text('dd',value,className));dl.append(row);}
function renderReview() {
  const command=currentCommand();const status=$('review-state');const body=$('review-body');
  if(!command) {
    status.textContent=state.call.stage==='confirm'?'회신 재확인':'제안 대기';status.className='review-state';
    body.replaceChildren();const empty=text('div','','review-empty');
    empty.append(text('span','','receipt-line'),text('span','','receipt-line short'),text('span','','receipt-line'),text('p',state.call.stage==='confirm'?'대화에서 제안 시각을 확인해 주세요.':'회신을 재확인하면 변경할 일시와 비용이 표시됩니다.'));body.append(empty);
    $('approval-actions').hidden=true;return;
  }
  const labels={pending:'승인 대기',approved:'승인 완료',rejected:'거절',stale:'이전 변경안'};
  status.textContent=labels[command.status]||'확인 필요';status.className='review-state '+command.status;
  const proposal=command.proposal;const dl=text('dl','','review-details');
  appendDetail(dl,'변경 대상','외주 촬영');appendDetail(dl,'변경 일시',dateTime(proposal.proposed_at));appendDetail(dl,'변경 수수료',money(proposal.cost),'fee');appendDetail(dl,'발주서',proposal.order_ref);
  body.replaceChildren(dl,text('p','“'+proposal.original_text+'”','review-quote'));
  $('approval-actions').hidden=command.status!=='pending';
}
function renderHistory() {
  const audit=state.audit||[];const latest=audit[audit.length-1];
  $('latest-activity').textContent=latest?.text||latest?.action||(!started?'가상 통화를 시작해 보세요.':'촬영팀의 가능한 일시를 기다립니다.');
  const list=$('history-panel');list.replaceChildren();
  for(const item of [...audit].reverse()) {
    const li=document.createElement('li');
    const timeValue=item.at||item.time||'';let when='';
    if(timeValue){const d=new Date(timeValue);if(!Number.isNaN(d.getTime()))when=TIME_FORMAT.format(d);}
    li.append(text('time',when),text('span',item.text||item.action||'업무 상태를 확인했습니다.'));list.append(li);
  }
}
function render() {
  if(!state)return;
  const stage=state.call.stage;
  $('contact-name').value=state.company;
  $('order-ref').value=state.project.active_order_ref;
  $('contact-name').disabled=busy||started;$('order-ref').disabled=busy||started;
  $('release-date').textContent=dateLabel(state.project.release_after);
  $('hero-preview-date').textContent=dateTime(state.suggestions[0]);
  $('story-release').textContent=dateLabel(state.project.release_before)+'에서 '+dateLabel(state.project.release_after)+'로';
  $('conversation-title').textContent=!started?'연락 준비':stage==='confirm'?'제안 일시 재확인':stage==='awaiting_approval'?'담당자 승인 대기':stage==='completed'?'대화와 처리 완료':state.company+'와 대화 중';
  $('conversation-indicator').classList.toggle('active',started&&['collect','confirm'].includes(stage));
  $('start-call').querySelector('span').textContent=started?'새 통화로 시작':'가상 통화 시작';
  $('reply-text').disabled=!started||busy||stage==='awaiting_approval';
  $('reply-text').placeholder=!started?'가상 통화를 시작한 뒤 촬영팀 역할로 답해 보세요.':stage==='confirm'?'시각이 맞으면 “네”, 다르면 다른 일시를 알려주세요.':stage==='awaiting_approval'?'오른쪽에서 변경 일시와 비용을 검토해 주세요.':'촬영팀 역할로 가능한 일시나 궁금한 점을 답해 보세요.';
  const suggestion=state.suggestions[0];
  $('reply-hint').textContent=stage==='confirm'?'“네”를 전달해도 별도 비용 승인 전에는 확정되지 않습니다.':('예: '+dateTime(suggestion)+' 가능합니다');
  const shooting=state.calendar_events.find(event=>event.kind==='shooting');
  $('shooting-date').textContent=dateTime(shooting.start);
  $('calendar-state').textContent=shooting.status==='confirmed'?'같은 가상 일정에 변경을 반영했습니다':'확정 전에는 변경되지 않습니다';
  $('calendar-state').parentElement.classList.toggle('confirmed',shooting.status==='confirmed');
  renderMessages();renderReview();renderHistory();setBusy(busy);
  document.querySelector('.simulation-label').textContent=apiUnavailable?'공개 체험 · 브라우저 모의 실행':'공개 체험 · 가상 시뮬레이션';
  if($('mic-reply'))$('mic-reply').disabled=busy||!started||stage==='awaiting_approval';
  save();
}
async function act(action,extra={}) {
  if(busy)return;
  setBusy(true);feedback('');
  try {
    const payload={state,request_id:requestId(),...extra};
    const packet=await request(action,payload);
    state=packet.state;started=true;lastSpeech=packet.speech||'';
    render();speakOptional(lastSpeech);
    if(packet.result?.status==='approved')feedback('촬영 일정을 변경했습니다. 영업 시연 일정은 그대로 유지했습니다.');
    else if(packet.result?.status==='rejected')feedback('변경안을 거절했습니다. 촬영 일정과 비용은 확정하지 않았습니다.');
    else if(packet.result?.status==='pending')feedback('상대방이 확인한 일시입니다. 담당자로서 변경 일시와 비용을 검토해 주세요.');
  } catch(error) {feedback(error.message||'입력을 다시 확인해 주세요.');}
  finally {setBusy(false);render();}
}
function stopMedia() {if(recognition){try{recognition.abort()}catch{}recognition=null}intro.pause();if('speechSynthesis' in window)speechSynthesis.cancel();}
function clearSession() {
  stopMedia();started=false;lastSpeech='';$('reply-text').value='';
  state=createSession({company:$('contact-name').value,order_ref:$('order-ref').value});
  $('conversation-log').replaceChildren();const empty=text('div','','conversation-empty');
  empty.append(text('strong','다음 일정을 함께 찾아봅니다.'),text('p','가상 통화를 시작하면 비서가 가능한 일시를 묻습니다.'));$('conversation-log').append(empty);
  feedback('');render();
}
$('start-call').addEventListener('click',async()=>{
  if(busy)return;
  const company=$('contact-name').value.trim()||'루멘 촬영팀';
  if(/\d{6,}|\d{2,4}[- ]\d{3,4}[- ]\d{4}/.test(company)){feedback('전화번호 대신 가상 업체명으로 체험해 주세요.');$('contact-name').focus();return;}
  setBusy(true);feedback('');stopMedia();
  try {
    const packet=await request('session',{company,order_ref:$('order-ref').value});
    state=packet.state;started=true;lastSpeech=packet.speech||'';$('reply-text').value='';render();speakOptional(lastSpeech);
  }catch(error){feedback(error.message||'체험을 다시 시작해 주세요.');}
  finally{setBusy(false);render();}
});
$('reset-demo').addEventListener('click',clearSession);
$('order-ref').addEventListener('change',()=>{if(!started)clearSession()});
$('reply-form').addEventListener('submit',async event=>{event.preventDefault();const value=$('reply-text').value.trim();if(!value||busy)return;await act('turn',{text:value});$('reply-text').value='';});
$('reply-text').addEventListener('keydown',event=>{if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing){event.preventDefault();$('reply-form').requestSubmit();}});
document.querySelectorAll('[data-suggestion]').forEach(button=>button.addEventListener('click',()=>{
  const kind=button.dataset.suggestion;
  const value=kind==='agenda'?'업무 일정 정리해줘':kind==='fee'?'변경 수수료 얼마야':state.suggestions[0].slice(0,10)+' 오전 10시에 촬영 가능합니다.';
  $('reply-text').value=value;$('reply-text').focus();
}));
$('approve-change').addEventListener('click',()=>{const cmd=currentCommand();if(cmd)act('decision',{command_id:cmd.id,verdict:'approve'})});
$('reject-change').addEventListener('click',()=>{const cmd=currentCommand();if(cmd)act('decision',{command_id:cmd.id,verdict:'reject'})});
$('toggle-history').addEventListener('click',()=>{const expanded=$('toggle-history').getAttribute('aria-expanded')==='true';$('toggle-history').setAttribute('aria-expanded',String(!expanded));$('history-panel').hidden=expanded;$('toggle-history').textContent=expanded?'전체 보기':'접기';});
$('sound-toggle').addEventListener('click',async()=>{
  if(!intro.paused){intro.pause();soundEnabled=false;$('sound-toggle').setAttribute('aria-pressed','false');$('sound-toggle').querySelector('span').textContent='통화 안내 듣기';return;}
  try {if('speechSynthesis' in window)speechSynthesis.cancel();intro.currentTime=0;await intro.play();soundEnabled=true;$('sound-toggle').setAttribute('aria-pressed','true');$('sound-toggle').querySelector('span').textContent='안내 재생 중';feedback('한국어 합성 음성으로 고정된 통화 안내를 재생합니다. 날짜와 시각은 대화 화면에서 확인해 주세요.');}
  catch {soundEnabled=false;feedback('음성을 재생하지 못했습니다. 대화 내용은 화면에서 계속 확인할 수 있습니다.');}
});
intro.addEventListener('ended',()=>{$('sound-toggle').setAttribute('aria-pressed','false');$('sound-toggle').querySelector('span').textContent='통화 안내 듣기';});
const Rec=window.SpeechRecognition||window.webkitSpeechRecognition;
if(Rec) {
  const mic=text('button','','mic-button');mic.id='mic-reply';mic.type='button';mic.setAttribute('aria-label','마이크로 회신 입력');mic.setAttribute('aria-pressed','false');mic.title='브라우저 음성 인식으로 전사한 뒤, 확인하고 전달할 수 있습니다.';
  const icon=document.createElementNS('http://www.w3.org/2000/svg','svg');const use=document.createElementNS('http://www.w3.org/2000/svg','use');use.setAttribute('href','#icon-mic');icon.append(use);mic.append(icon);$('reply-form').querySelector('.reply-actions').prepend(mic);
  mic.addEventListener('click',()=>{
    if(recognition){recognition.stop();return;}
    recognition=new Rec();recognition.lang='ko-KR';recognition.interimResults=false;recognition.continuous=false;
    recognition.onresult=event=>{$('reply-text').value=event.results[0][0].transcript;$('reply-text').focus();feedback('인식된 문장을 확인한 뒤 전달해 주세요.');};
    recognition.onerror=event=>feedback(event.error==='not-allowed'?'마이크 사용 권한이 허용되지 않았습니다. 텍스트로도 체험할 수 있습니다.':'음성 입력을 완료하지 못했습니다. 다시 시도하거나 텍스트로 입력해 주세요.');
    recognition.onend=()=>{recognition=null;mic.classList.remove('listening');mic.setAttribute('aria-pressed','false');};
    try{recognition.start();mic.classList.add('listening');mic.setAttribute('aria-pressed','true');feedback('브라우저 음성 인식으로 회신을 듣고 있습니다.');}catch{recognition=null;feedback('마이크를 열지 못했습니다. 텍스트로 회신을 입력해 주세요.');}
  });
}
const heroImage=document.querySelector('.hero-image');heroImage.addEventListener('error',()=>{heroImage.style.visibility='hidden'});
restore();render();

const film = $('demo-film');
const chapters = [...document.querySelectorAll('#film-chapters [data-chapter]')];
let requestedChapter = null;

function setChapterHighlight() {
  let current = null;
  if (film.readyState >= 1) {
    for (const button of chapters) {
      if (Number(button.dataset.chapter) <= film.currentTime) current = button;
    }
  }
  for (const button of chapters) {
    if (button === current) button.setAttribute('aria-current','true');
    else button.removeAttribute('aria-current');
  }
}

function seekToChapter() {
  if (requestedChapter === null || film.readyState < 1) return;
  film.currentTime = requestedChapter;
  requestedChapter = null;
  setChapterHighlight();
}

function playFilm(seconds) {
  requestedChapter = seconds;
  seekToChapter();
  // Calling play() within the click handler also supports mobile playback.
  film.play().catch(error => {
    if (error.name === 'NotSupportedError' || film.error) $('film-error').hidden = false;
  });
}

for (const button of chapters) {
  button.addEventListener('click', () => playFilm(Number(button.dataset.chapter)));
}
document.querySelector('[data-play-film]').addEventListener('click', () => {
  playFilm(film.ended ? 0 : null);
});
film.addEventListener('loadedmetadata', () => {
  const duration = Math.floor(film.duration);
  if (Number.isFinite(duration)) {
    $('film-duration').textContent = Math.floor(duration/60)+':'+String(duration%60).padStart(2,'0');
    $('film-duration').setAttribute('aria-label','전체 영상 길이 '+Math.floor(duration/60)+'분 '+duration%60+'초');
  }
  $('film-error').hidden = true;
  seekToChapter();
  setChapterHighlight();
});
film.addEventListener('play', () => {
  stopMedia();
  soundEnabled=false;
  $('sound-toggle').setAttribute('aria-pressed','false');
  $('sound-toggle').querySelector('span').textContent='통화 안내 듣기';
});
film.addEventListener('timeupdate',setChapterHighlight);
film.addEventListener('seeking',setChapterHighlight);
film.addEventListener('error', () => { $('film-error').hidden = false; });
film.querySelector('source').addEventListener('error', () => { $('film-error').hidden = false; });
for (const control of document.querySelectorAll('a[href="#experience"], #start-call, #sound-toggle')) {
  control.addEventListener('click', () => { if (!film.paused) film.pause(); });
}
