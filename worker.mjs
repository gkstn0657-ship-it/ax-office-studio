/**
 * Public AX Studio simulator. Every resource, call, fee ledger and calendar is
 * synthetic. The visitor persists the returned state in this browser only.
 * This module has no storage binding, user directory, credential, fetch(), phone
 * provider or Google client. API calls only transform the caller's demo state.
 *
 * Hosting: Cloudflare module Worker, bundled by root as dist/server/index.js.
 * Export handleApi for a static-asset wrapper; null means "not our API route".
 */
const DAY = 86400000, KST = 9 * 3600000, MAX_BODY = 65536;
const ORDERS = [
  {ref:"AX-PO-1128",change_fee:120000,currency:"KRW",product:"루멘 미니",source:"공개 데모용 가상 발주서"},
  {ref:"AX-LUMENFILM01",change_fee:150000,currency:"KRW",product:"루멘 미니",source:"공개 데모용 가상 발주서"}
];
const YES = new Set(["네","예","맞아요","맞습니다","네맞아요","네맞습니다","확인","확인했습니다"]);
const NO = new Set(["아니요","아닙니다","아니","틀렸어요","틀렸습니다"]);
const NEG = /어렵|어려|불가|불가능|안\s*(?:돼|되|됩|될)|못\s*(?:해|합|하|갑)|거절|취소|말고|제외|아니(?!면)/;
const DATE = /(?<iso>20\d{2}-\d{1,2}-\d{1,2})|(?:(?<year>20\d{2})년\s*)?(?<month>\d{1,2})\s*(?:월\s*|\/)(?<day>\d{1,2})일?|(?<relative>글피|모레|내일|오늘)|(?<week>이번\s*주|다음\s*주|다다음\s*주)?\s*(?<weekday>[월화수목금토일])요일/g;
const TIME = /(?<period>오전|오후|아침|저녁|밤|낮|새벽)?\s*(?<hour>\d{1,2})\s*(?<separator>시|:)\s*(?:(?<minute>\d{1,2})\s*분?|(?<half>반))?|(?<special>정오|자정)/g;
class DemoError extends Error {
  constructor(message,status=400,code="invalid_demo_request"){super(message);this.status=status;this.code=code;}
}
const copy = value => structuredClone(value);
const iso = ms => new Date(ms + KST).toISOString().slice(0,19) + "+09:00";
const dateOnly = ms => iso(ms).slice(0,10);
const midnight = ms => {
  const d=new Date(ms+KST);
  return Date.UTC(d.getUTCFullYear(),d.getUTCMonth(),d.getUTCDate())-KST;
};
function calendarDate(y,m,d,h=0,minute=0) {
  const ms=Date.UTC(y,m-1,d,h-9,minute), check=new Date(ms+KST);
  if(check.getUTCFullYear()!==y||check.getUTCMonth()!==m-1||check.getUTCDate()!==d||
     check.getUTCHours()!==h||check.getUTCMinutes()!==minute) throw new DemoError("존재하는 날짜와 시각을 알려주세요.");
  return ms;
}
function spoken(text) {
  const nums={"열한":11,"열두":12,"다섯":5,"여섯":6,"일곱":7,"여덟":8,"아홉":9,"열":10,"한":1,"두":2,"세":3,"네":4};
  return text.replace(/(열한|열두|다섯|여섯|일곱|여덟|아홉|열|한|두|세|네)\s*(?=시)/g,(_,n)=>String(nums[n]));
}
export function parseKorean(input, now=Date.now()) {
  const original=String(input).trim(), text=spoken(original);
  const matches=[...text.matchAll(new RegExp(DATE.source,"g"))], candidates=[],rejected=[],reasons=[];
  if(!matches.length) return {status:NEG.test(text)?"noop":"clarify",reason:"날짜와 오전·오후가 포함된 시각을 알려주세요.",candidates:[]};
  const local=new Date(now+KST), currentYear=local.getUTCFullYear();
  for(let i=0;i<matches.length;i++){
    const match=matches[i], g=match.groups, segment=text.slice(match.index+match[0].length,i+1<matches.length?matches[i+1].index:text.length);
    let day;
    try {
      if(g.iso){const [y,m,d]=g.iso.split("-").map(Number);day=calendarDate(y,m,d);}
      else if(g.month) day=calendarDate(Number(g.year||currentYear),Number(g.month),Number(g.day));
      else if(g.relative) day=midnight(now)+({오늘:0,내일:1,모레:2,글피:3}[g.relative])*DAY;
      else {
        const wanted="월화수목금토일".indexOf(g.weekday), today=(local.getUTCDay()+6)%7, week=(g.week||"").replace(/\s/g,"");
        day=week?midnight(now)-today*DAY+(wanted+({이번주:0,다음주:7,다다음주:14}[week]))*DAY:midnight(now)+((wanted-today+7)%7)*DAY;
      }
    } catch {reasons.push("존재하지 않는 날짜입니다.");continue;}
    const times=[...segment.matchAll(new RegExp(TIME.source,"g"))];
    if(!times.length){if(NEG.test(segment))rejected.push(match[0]);else reasons.push("시각이 필요합니다.");continue;}
    for(let j=0;j<times.length;j++){
      const t=times[j], scope=segment.slice(t.index+t[0].length,j+1<times.length?times[j+1].index:segment.length), q=t.groups;
      if(NEG.test(scope)){rejected.push(match[0]+" "+t[0]);continue;}
      let hour,minute;
      if(q.special){hour=q.special==="정오"?12:0;minute=0;}
      else {
        hour=Number(q.hour);minute=q.half?30:Number(q.minute||0);
        if(q.period){
          if(hour<1||hour>12){reasons.push("오전·오후는 1시부터 12시로 알려주세요.");continue;}
          hour=hour%12+(["오후","저녁","밤","낮"].includes(q.period)?12:0);
        } else if(q.separator!==":"&&hour>=1&&hour<=12){reasons.push("오전인지 오후인지 알려주세요.");continue;}
      }
      if(hour<0||hour>23||minute<0||minute>59){reasons.push("유효한 시각이 필요합니다.");continue;}
      const proposed=day+hour*3600000+minute*60000;
      if(proposed<=now){reasons.push("미래의 가능한 일시를 알려주세요.");continue;}
      candidates.push(iso(proposed));
    }
  }
  const unique=[...new Set(candidates)].sort();
  if(/아마|미정|확실하지|확실치|가능할|될\s*수도|될까요|수\s*있을까요/.test(text)) reasons.push("확실하게 가능한 일시 하나를 알려주세요.");
  if(reasons.length||unique.length>1) return {status:"clarify",reason:reasons[0]||"가능한 일시가 둘 이상입니다. 하나를 선택해 주세요.",candidates:unique,rejected};
  if(!unique.length) return {status:rejected.length?"noop":"clarify",reason:"거절한 시간은 반영하지 않았습니다. 가능한 새 일시를 알려주세요.",candidates:[],rejected};
  return {status:"ready",proposed_at:unique[0],candidates:unique,rejected,original_text:original,timezone:"Asia/Seoul"};
}
async function hash(value) {
  const bytes=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(typeof value==="string"?value:JSON.stringify(value)));
  return [...new Uint8Array(bytes)].map(v=>v.toString(16).padStart(2,"0")).join("");
}
function company(value="스튜디오 라이트") {
  if(typeof value!=="string"||!value.trim()||value.length>40||/[<>@]|https?:|\+\d{7}|01[016789][ -]?\d{3,4}[ -]?\d{4}/i.test(value))throw new DemoError("실제 연락처 대신 40자 이내의 가상 업체명을 입력해 주세요.");
  return value.trim();
}
function tick(env) {
  const value=env?.AX_DEMO_TEST_NOW;
  const now=value?Date.parse(value):Date.now();
  if(!Number.isFinite(now))throw new DemoError("데모 시계 설정을 확인하세요.",500);
  return now;
}
function audit(state,kind,text,requestId){
  state.audit.push({id:"audit-"+requestId,kind,text,mode:"simulation"});
  state.audit=state.audit.slice(-40);
}
function transcript(state,role,text) {
  state.call.transcript.push({role,text});
  state.call.transcript=state.call.transcript.slice(-30);
}
function summary(state) {
  const shoot=state.calendar_events.find(e=>e.kind==="shooting"),sales=state.calendar_events.find(e=>e.kind==="sales_demo");
  return `모의 출시일은 ${state.project.release_after}입니다. 영업 시연은 ${sales.start.slice(0,16).replace("T"," ")}에 시제품으로 유지하고, 최종 양산품이 필요한 촬영 ${shoot.start.slice(0,16).replace("T"," ")}은 출시일 이후로 조율합니다.`;
}
function information(state,text){
  if(/수수료|비용|발주서|얼마/.test(text))return `${state.project.active_order_ref} 가상 발주서의 변경 수수료는 ${ORDERS.find(o=>o.ref===state.project.active_order_ref).change_fee.toLocaleString("ko-KR")}원입니다. 모의 승인 기록만 남고 실제 결제는 없습니다.`;
  if(/영향|왜|연기.*(어떻게|뭐|무엇)|시제품|양산품/.test(text))return "시제품을 사용하는 영업 시연은 유지합니다. 최종 양산품이 필요한 외주 촬영만 늦춰진 출시일 이후로 다시 조율합니다. 모든 자원은 가상입니다.";
  if(/브리핑|일정.*(알려|정리|보여|뭐|무엇|언제)|스케[줄쥴].*(알려|정리|보여)|출시일.*(언제|알려)|캘린더/.test(text))return summary(state);
  if(/^(?:승인해|승인|확정해|결제해)/.test(text))return "통화로는 비용이나 캘린더 변경을 승인하지 않습니다. 후보 일시를 확인한 뒤 별도 승인 화면에서 결정해 주세요.";
  return null;
}
function fragmentParts(text){return [/(?:20\d{2}-\d{1,2}-\d{1,2}|\d+월\s*\d+일|[월화수목금토일]요일|오늘|내일|모레|글피)/.test(text),/(?:\d{1,2}:\d{2}|(?:오전|오후)\s*[\d한두세네다섯여섯일곱여덟아홉열]+\s*시)/.test(text)];}
function singleFragment(text){return !!text&&text.length<60&&fragmentParts(text).filter(Boolean).length===1&&!/어렵|불가|안\s*(?:돼|되|됩)|못|아니|또는|혹은|취소|말고|알려|수수료|비용|왜|언제|나요|가요|\?/.test(text);}
function confirmSpeech(candidate){
  return `한국 시간 ${candidate.slice(0,10)} ${candidate.slice(11,16)}으로 이해했습니다. 이 후보가 맞으면 네, 다르면 아니요라고 말씀해 주세요. 아직 일정이나 비용을 승인한 상태는 아닙니다.`;
}
export function createSession(options={},now=Date.now(),sessionId=crypto.randomUUID()) {
  const order=ORDERS.find(o=>o.ref===(options.order_ref||options.order||ORDERS[0].ref));
  if(!order)throw new DemoError("두 가상 발주서 중 하나를 선택해 주세요.");
  const release=midnight(now)+14*DAY, delayed=release+7*DAY;
  const event=(kind,title,start,final,status)=>({id:`demo-${sessionId}-${kind}`,event_id:`demo-${sessionId}-${kind}`,kind,title,start:iso(start),end:iso(start+3600000),requires_final_unit:final,status,mode:"simulation"});
  return {
    schema:1,mode:"simulation",session_id:sessionId,revision:0,company:company(options.company),
    project:{product:"루멘 미니",release_before:dateOnly(release),release_after:dateOnly(delayed),active_order_ref:order.ref,incident:"release_delayed",mode:"simulation"},
    purchase_orders:copy(ORDERS),
    calendar_events:[event("sales_demo","루멘 미니 고객사 영업 시연",release-3*DAY+10*3600000,false,"maintained"),event("shooting","루멘 미니 가상 외주 촬영",release+DAY+10*3600000,true,"needs_coordination")],
    call:{id:`demo-call-${sessionId}`,stage:"collect",candidate:null,candidate_text:"",fragment:"",turns:0,transcript:[]},
    commands:[],effects:[],audit:[],requests:[],
    suggestions:[iso(delayed+DAY+10*3600000),iso(delayed+2*DAY+14*3600000)]
  };
}
function validateState(input) {
  if(!input||input.schema!==1||input.mode!=="simulation"||typeof input.session_id!=="string"||!/^[A-Za-z0-9_-]{16,80}$/.test(input.session_id))throw new DemoError("브라우저의 모의 세션을 다시 시작해 주세요.");
  const state=copy(input),ref=state.project?.active_order_ref,order=ORDERS.find(o=>o.ref===ref);
  if(!order||!Array.isArray(state.calendar_events)||state.calendar_events.length!==2||!state.call||!["collect","confirm","awaiting_approval","completed"].includes(state.call.stage))throw new DemoError("유효한 모의 업무 상태가 필요합니다.");
  for(const kind of ["sales_demo","shooting"]){
    const e=state.calendar_events.find(v=>v.kind===kind);
    if(!e||e.id!==`demo-${state.session_id}-${kind}`||e.event_id!==e.id||!Number.isFinite(Date.parse(e.start))||!Number.isFinite(Date.parse(e.end)))throw new DemoError("이 브라우저 세션의 가상 캘린더 ID만 사용할 수 있습니다.");
    e.mode="simulation";
  }
  for(const [name,limit] of [["commands",20],["effects",40],["audit",40],["requests",50]])if(!Array.isArray(state[name])||state[name].length>limit)throw new DemoError("모의 기록 한도에 도달했습니다. 새 데모를 시작해 주세요.");
  if(!Array.isArray(state.call.transcript)||state.call.transcript.length>30||!Number.isInteger(state.revision)||state.revision<0||state.revision>1000||!Number.isInteger(state.call.turns)||state.call.turns<0||state.call.turns>100)throw new DemoError("유효한 모의 대화 상태가 필요합니다.");
  state.company=company(state.company);state.purchase_orders=copy(ORDERS);
  for(const cmd of state.commands){
    const p=cmd.proposal,source=ORDERS.find(o=>o.ref===p?.order_ref);
    if(!source||!["pending","approved","rejected","stale"].includes(cmd.status)||p.event_id!==state.calendar_events.find(e=>e.kind==="shooting").id||!Number.isFinite(Date.parse(p.proposed_at)))throw new DemoError("모의 변경안을 다시 작성해 주세요.");
    p.cost=source.change_fee;p.currency="KRW";
  }
  return state;
}
async function pending(state,text,requestId){
  state.commands.forEach(c=>{if(c.status==="pending")c.status="stale";});
  const shoot=state.calendar_events.find(e=>e.kind==="shooting"),order=ORDERS.find(o=>o.ref===state.project.active_order_ref);
  const commandId="demo-command-"+(await hash([state.session_id,state.revision,state.call.candidate,text])).slice(0,24);
  state.revision++;
  const proposal={proposed_at:state.call.candidate,end:iso(Date.parse(state.call.candidate)+Date.parse(shoot.end)-Date.parse(shoot.start)),event_id:shoot.id,order_ref:order.ref,cost:order.change_fee,currency:"KRW",original_text:state.call.candidate_text||text,mode:"simulation"};
  const command={id:commandId,command_id:commandId,status:"pending",revision:state.revision,proposal};
  state.commands.push(command);state.commands=state.commands.slice(-20);state.call.stage="awaiting_approval";state.call.fragment="";
  audit(state,"candidate_confirmed","상대방이 모의 후보 일시를 확인했습니다. 별도 비용 승인을 기다립니다.",requestId);
  return {speech:`일정 후보를 확인했습니다. 수수료 ${order.change_fee.toLocaleString("ko-KR")}원과 변경 시각을 검토한 뒤 별도 승인 또는 거절 버튼을 눌러주세요. 실제 예약·결제는 없습니다.`,result:{status:"pending",command_id:commandId,proposal}};
}
async function turn(state,input,requestId,now){
  const raw=input.text;
  if(typeof raw!=="string"||!raw.trim()||raw.length>1500)throw new DemoError("1~1500자의 모의 회신을 입력해 주세요.");
  const text=raw.trim().replace(/\+\d{8,15}|01[016789][ -]?\d{3,4}[ -]?\d{4}|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g,"[개인 연락처 생략]");
  if(state.call.turns>=80)throw new DemoError("모의 통화가 길어졌습니다. 새 데모를 시작해 주세요.");
  state.call.turns++;transcript(state,"user",text);
  const info=information(state,text);
  if(info){state.call.fragment="";return {speech:info+(state.call.stage==="confirm"?" "+confirmSpeech(state.call.candidate):" 가능한 일시를 말씀하시거나 더 물어보세요."),result:{status:"info"}};}
  const normalized=text.replace(/[\s.!?,。]+/g,"");
  if(state.call.stage==="confirm"){
    if(YES.has(normalized))return pending(state,text,requestId);
    if(NO.has(normalized)){state.call.stage="collect";state.call.candidate=null;state.call.candidate_text="";state.call.fragment="";return {speech:"알겠습니다. 가능한 다른 날짜와 시각 하나를 말씀해 주세요.",result:{status:"clarify"}};}
  } else if(YES.has(normalized)){
    return {speech:"아직 확인할 후보 일시가 없습니다. 가능한 날짜와 오전·오후 시각을 먼저 알려주세요.",result:{status:"clarify"}};
  }
  if(state.call.stage==="awaiting_approval")state.commands.forEach(c=>{if(c.status==="pending")c.status="stale";});
  let parsed=parseKorean(text,now),candidateText=text;
  if(parsed.status!=="ready"&&singleFragment(state.call.fragment||"")&&singleFragment(text)&&fragmentParts(state.call.fragment)[0]!==fragmentParts(text)[0]){
    const joined=fragmentParts(state.call.fragment)[0]?state.call.fragment+" "+text:text+" "+state.call.fragment;
    parsed=parseKorean(joined,now);candidateText=joined;
  }
  if(parsed.status!=="ready"){
    state.call.stage="collect";state.call.candidate=null;state.call.candidate_text="";state.call.fragment=singleFragment(text)?text:"";
    return {speech:parsed.reason,result:{status:"clarify",reason:parsed.reason,candidates:parsed.candidates||[],rejected:parsed.rejected||[]}};
  }
  if(dateOnly(Date.parse(parsed.proposed_at))<state.project.release_after){
    state.call.stage="collect";state.call.candidate=null;state.call.candidate_text="";state.call.fragment="";
    return {speech:`최종 양산품이 필요한 모의 촬영입니다. 변경된 출시일 ${state.project.release_after} 이후의 일시를 알려주세요.`,result:{status:"clarify"}};
  }
  state.call.stage="confirm";state.call.candidate=parsed.proposed_at;state.call.candidate_text=candidateText;state.call.fragment="";
  audit(state,"candidate_read_back","모의 후보를 한국 시간으로 다시 읽고 상대방의 확인을 기다립니다.",requestId);
  return {speech:confirmSpeech(parsed.proposed_at),result:{status:"candidate",proposed_at:parsed.proposed_at}};
}
async function decision(state,input,requestId){
  if(!["approve","reject"].includes(input.verdict))throw new DemoError("승인 또는 거절을 선택해 주세요.");
  const command=state.commands.find(c=>c.id===input.command_id);
  if(!command)throw new DemoError("이 세션의 변경안을 확인해 주세요.",404);
  const wanted=input.verdict==="approve"?"approved":"rejected";
  if(command.status!=="pending"){
    if(command.status===wanted)return {speech:"이미 처리한 모의 결정입니다. 중복 실행하지 않았습니다.",result:{status:wanted,command_id:command.id,repeated:true}};
    throw new DemoError("이미 종료되었거나 바뀐 후보입니다. 최신 변경안을 확인해 주세요.",409,"stale_demo_command");
  }
  if(command.revision!==state.revision)throw new DemoError("더 새로운 모의 후보가 있습니다.",409,"stale_demo_command");
  if(input.verdict==="reject"){
    command.status="rejected";state.call.stage="completed";state.revision++;
    audit(state,"proposal_rejected","변경안을 거절했습니다. 가상 캘린더와 비용 처리에는 변화가 없습니다.",requestId);
    return {speech:"모의 변경안을 거절했습니다. 가상 일정은 원래 시각을 유지하며 비용 승인 기록도 만들지 않았습니다.",result:{status:"rejected",command_id:command.id}};
  }
  const event=state.calendar_events.find(e=>e.id===command.proposal.event_id),before=copy(event);
  event.start=command.proposal.proposed_at;event.end=command.proposal.end;event.status="confirmed";
  command.status="approved";state.call.stage="completed";state.revision++;
  for(const kind of ["calendar_update","confirmation"]){
    const effectId=command.id+":"+kind;
    if(!state.effects.some(e=>e.id===effectId))state.effects.push({id:effectId,command_id:command.id,kind,event_id:event.id,mode:"simulation",external_sent:false,delivery:"simulation_only",cost:command.proposal.cost});
  }
  audit(state,"proposal_approved","담당자가 모의 수수료와 변경 시각을 승인했습니다. 동일 가상 일정 ID로 반영했습니다.",requestId);
  return {speech:"모의 승인을 반영했습니다. 같은 가상 캘린더 ID를 다시 읽어 변경 시각을 확인했습니다. 실제 전화·메일·Google 일정·결제는 실행하지 않았습니다.",result:{status:"approved",command_id:command.id,event_id:event.id,before,after:copy(event),verified_same_id:before.id===event.id,external_verified:false}};
}
function packet(state,speech,result){
  return {mode:"simulation",session:state.session_id,state,speech,result,external_actions:false,persistence:"this_browser_only"};
}
export async function reduceDemo(action,input,now=Date.now()){
  if(input.mode&&input.mode!=="simulation")throw new DemoError("공개 데모는 모의 작업만 지원합니다.",403,"simulation_only");
  const state=validateState(input.state);
  const requestId=input.request_id||"auto-"+(await hash([action,state.revision,input.text,input.command_id,input.verdict])).slice(0,32);
  if(typeof requestId!=="string"||!/^[A-Za-z0-9_.:-]{1,128}$/.test(requestId))throw new DemoError("요청 식별자를 확인해 주세요.");
  const fingerprint=await hash([action,input.text??null,input.command_id??null,input.verdict??null,input.event_id??null]);
  const old=state.requests.find(r=>r.id===requestId);
  if(old){
    if(old.fingerprint!==fingerprint)throw new DemoError("같은 요청 식별자에 다른 입력을 사용했습니다.",409,"idempotency_conflict");
    return packet(state,old.speech,{...old.result,repeated:true});
  }
  let output;
  if(action==="turn")output=await turn(state,input,requestId,now);
  else if(action==="decision")output=await decision(state,input,requestId);
  else if(action==="start")output={speech:`안녕하세요. 저는 ${state.company}와 일정을 맞추는 AX Office의 인공지능 모의 통화 도우미입니다. 업무 일정이나 수수료도 물어보실 수 있습니다. 가능한 촬영 일시를 한국 시간으로 알려주세요.`,result:{status:"collect"}};
  else if(action==="state")output={speech:"이 브라우저에 저장한 모의 업무 상태를 다시 읽었습니다.",result:{status:"state_read"}};
  else if(action==="calendar"){
    const event=state.calendar_events.find(e=>e.id===input.event_id);
    if(!event)throw new DemoError("이 세션의 가상 일정 ID를 확인해 주세요.",404);
    output={speech:"같은 ID의 가상 일정을 다시 읽었습니다.",result:{status:"calendar_read",event:copy(event),event_id:event.id,verified_same_id:true,external_verified:false}};
  } else throw new DemoError("지원하지 않는 모의 동작입니다.",404);
  transcript(state,"assistant",output.speech);
  state.requests.push({id:requestId,fingerprint,speech:output.speech,result:copy(output.result)});
  state.requests=state.requests.slice(-50);state.effects=state.effects.slice(-40);
  return packet(state,output.speech,output.result);
}
function json(value,status=200){
  return new Response(JSON.stringify(value),{status,headers:{"Content-Type":"application/json; charset=utf-8","Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer","X-AX-Mode":"simulation"}});
}
async function readBody(request){
  if(!request.headers.get("content-type")?.toLowerCase().startsWith("application/json"))throw new DemoError("JSON 요청을 사용해 주세요.",415);
  const reader=request.body?.getReader();let length=0,parts=[];
  if(reader){for(;;){const {value,done}=await reader.read();if(done)break;length+=value.byteLength;if(length>MAX_BODY){await reader.cancel();throw new DemoError("모의 요청이 너무 큽니다.",413);}parts.push(value);}}
  const bytes=new Uint8Array(length);let offset=0;for(const part of parts){bytes.set(part,offset);offset+=part.byteLength;}
  let body;try{body=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(bytes));}catch{throw new DemoError("유효한 JSON을 입력해 주세요.");}
  if(!body||typeof body!=="object"||Array.isArray(body))throw new DemoError("JSON 객체가 필요합니다.");
  return body;
}
export async function handleApi(request,env={},ctx={}){
  const url=new URL(request.url);
  if(!url.pathname.startsWith("/api/demo/"))return null;
  try{
    const action=url.pathname.slice("/api/demo/".length);
    if(request.method==="GET"&&action==="state")return json({mode:"simulation",persistence:"this_browser_only",external_actions:false,message:"서버는 방문자 상태를 저장하지 않습니다. 브라우저가 보관한 state를 POST로 보내 다시 읽으세요."});
    if(request.method!=="POST")throw new DemoError("POST 요청을 사용해 주세요.",405);
    const origin=request.headers.get("Origin");
    if(origin&&origin!==url.origin)throw new DemoError("같은 사이트에서 모의 데모를 실행해 주세요.",403);
    const body=await readBody(request),now=tick(env);
    if(body.mode&&body.mode!=="simulation")throw new DemoError("공개 데모는 실제 발신이나 개인 캘린더에 접근하지 않습니다.",403,"simulation_only");
    if(action==="session"||action==="reset"){
      const state=createSession(body,now);
      const speech=`안녕하세요. 저는 ${state.company}와 일정을 조율하는 인공지능 모의 통화 도우미입니다. 업무 일정이나 변경 수수료도 물어보실 수 있습니다. 가능한 촬영 날짜와 오전·오후 시각 하나를 알려주세요.`;
      transcript(state,"assistant",speech);
      return json(packet(state,speech,{status:"collect"}),201);
    }
    return json(await reduceDemo(action,body,now));
  }catch(error){
    const known=error instanceof DemoError;
    return json({mode:"simulation",external_actions:false,error:known?error.message:"모의 요청을 처리하지 못했습니다. 데모를 다시 시작해 주세요.",code:known?error.code:"demo_error"},known?error.status:500);
  }
}
export default {async fetch(request,env,ctx){return await handleApi(request,env,ctx)||new Response("Not found",{status:404});}};

