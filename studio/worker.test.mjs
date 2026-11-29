import test from "node:test";
import assert from "node:assert/strict";
import worker, {createSession,parseKorean,reduceDemo,handleApi} from "./worker.mjs";

const NOW=Date.parse("2031-04-07T09:00:00+09:00");
async function act(state,action,body,id){return reduceDemo(action,{state,...body,request_id:id},NOW);}
async function pending(order="AX-PO-1128"){
  const initial=createSession({order_ref:order,company:"스튜디오 데모"},NOW);
  const date=initial.suggestions[0].slice(0,10);
  const candidate=await act(initial,"turn",{text:date+" 오전 10시 가능합니다"},"candidate");
  assert.equal(candidate.result.status,"candidate");
  const confirmed=await act(candidate.state,"turn",{text:"네"},"confirm");
  return {initial,candidate,confirmed};
}
test("Korean negative weekday and time are excluded; KST is preserved",()=>{
  let p=parseKorean("목요일은 어렵고 금요일 오전 열 시 반 가능합니다",NOW);
  assert.equal(p.status,"ready");assert.equal(p.proposed_at,"2031-04-11T10:30:00+09:00");
  assert.equal(p.rejected.length,1);
  p=parseKorean("금요일 오전 10시는 안 되고 오후 2시 가능합니다",NOW);
  assert.equal(p.proposed_at,"2031-04-11T14:00:00+09:00");
});
test("ambiguous alternatives, conditional, invalid and unspecified periods need clarification",()=>{
  for(const text of ["목요일 오전 10시 또는 금요일 오후 2시 가능합니다","금요일 오전 10시 아니면 오후 2시 가능합니다","금요일 10시 가능합니다","2031-02-30 오전 10시","금요일 오후 25시","금요일 오후 2시 가능할까요"]){
    assert.equal(parseKorean(text,NOW).status,"clarify",text);
  }
});
test("relative dates use KST clock and 24-hour input is accepted",()=>{
  assert.equal(parseKorean("내일 14:30 가능",NOW).proposed_at,"2031-04-08T14:30:00+09:00");
});
test("dynamic seeds are future dates and sessions/calendar IDs are independent",()=>{
  const first=createSession({},NOW),second=createSession({},NOW+86400000);
  assert.notEqual(first.session_id,second.session_id);
  assert.notEqual(first.calendar_events[0].id,second.calendar_events[0].id);
  assert.equal(first.project.release_before,"2031-04-21");
  assert.equal(second.project.release_before,"2031-04-22");
  assert.ok(Date.parse(first.suggestions[0])>NOW);
});
test("candidate + caller confirmation produce a pending command but no calendar mutation",async()=>{
  const {initial,candidate,confirmed}=await pending();
  assert.equal(candidate.state.call.stage,"confirm");
  assert.equal(confirmed.state.call.stage,"awaiting_approval");
  assert.equal(confirmed.result.status,"pending");
  assert.deepEqual(confirmed.state.calendar_events,initial.calendar_events);
  assert.equal(confirmed.state.effects.length,0);
  assert.equal(confirmed.external_actions,false);
  assert.equal(confirmed.state.commands[0].proposal.original_text,initial.suggestions[0].slice(0,10)+" 오전 10시 가능합니다");
  assert.notEqual(confirmed.state.commands[0].proposal.original_text,"네");
});

test("original candidate evidence preserves combined fragments and survives an information question",async()=>{
  const initial=createSession({},NOW),date=initial.suggestions[0].slice(0,10);
  let reply=await act(initial,"turn",{text:date},"evidence-date");
  reply=await act(reply.state,"turn",{text:"오전 열 시"},"evidence-time");
  assert.equal(reply.state.call.candidate_text,date+" 오전 열 시");
  reply=await act(reply.state,"turn",{text:"수수료 얼마인가요"},"evidence-question");
  reply=await act(reply.state,"turn",{text:"네"},"evidence-yes");
  assert.equal(reply.state.commands[0].proposal.original_text,date+" 오전 열 시");
  assert.equal(reply.state.effects.length,0);
});

test("a declined or replaced candidate cannot leak the previous evidence",async()=>{
  const initial=createSession({},NOW);
  let reply=await act(initial,"turn",{text:initial.suggestions[0].slice(0,10)+" 오전 10시"},"old-evidence");
  reply=await act(reply.state,"turn",{text:"아니요"},"decline-evidence");
  assert.equal(reply.state.call.candidate_text,"");
  const replacement=initial.suggestions[1].slice(0,10)+" 오후 2시 가능합니다";
  reply=await act(reply.state,"turn",{text:replacement},"new-evidence");
  reply=await act(reply.state,"turn",{text:"네"},"new-evidence-yes");
  assert.equal(reply.state.commands[0].proposal.original_text,replacement);
});
test("two order fees stay distinct and approval updates the same synthetic ID only",async()=>{
  for(const [order,fee] of [["AX-PO-1128",120000],["AX-LUMENFILM01",150000]]){
    const {initial,confirmed}=await pending(order);
    const approved=await act(confirmed.state,"decision",{command_id:confirmed.result.command_id,verdict:"approve"},"approve");
    assert.equal(approved.result.status,"approved");
    assert.equal(approved.state.commands[0].proposal.cost,fee);
    const before=initial.calendar_events.find(e=>e.kind==="shooting"),after=approved.state.calendar_events.find(e=>e.kind==="shooting");
    assert.equal(before.id,after.id);assert.equal(approved.result.verified_same_id,true);
    assert.deepEqual(approved.state.calendar_events.find(e=>e.kind==="sales_demo"),initial.calendar_events.find(e=>e.kind==="sales_demo"));
    assert.equal(approved.state.effects.length,2);
    assert.ok(approved.state.effects.every(e=>e.external_sent===false&&e.mode==="simulation"));
    const read=await act(approved.state,"calendar",{event_id:after.id},"calendar-read");
    assert.equal(read.result.event.id,before.id);assert.equal(read.result.external_verified,false);
  }
});
test("idempotent repeated approvals do not duplicate effects, changed keys conflict",async()=>{
  const {confirmed}=await pending();
  const body={command_id:confirmed.result.command_id,verdict:"approve"};
  const once=await act(confirmed.state,"decision",body,"approve");
  const twice=await act(once.state,"decision",body,"approve");
  assert.equal(twice.result.repeated,true);assert.equal(twice.state.effects.length,2);
  const again=await act(twice.state,"decision",body,"another-approve");
  assert.equal(again.state.effects.length,2);assert.equal(again.result.repeated,true);
  await assert.rejects(act(again.state,"decision",{...body,verdict:"reject"},"approve"),error=>error.status===409);
});
test("rejection and conflicting replay preserve calendar and never record an approved fee",async()=>{
  const {initial,confirmed}=await pending();
  const rejected=await act(confirmed.state,"decision",{command_id:confirmed.result.command_id,verdict:"reject"},"reject");
  assert.equal(rejected.result.status,"rejected");
  assert.deepEqual(rejected.state.calendar_events,initial.calendar_events);assert.equal(rejected.state.effects.length,0);
  await assert.rejects(act(rejected.state,"decision",{command_id:confirmed.result.command_id,verdict:"approve"},"approve"),error=>error.status===409);
});
test("new candidate stales an older pending proposal before it can be approved",async()=>{
  const {confirmed}=await pending();
  const newer=await act(confirmed.state,"turn",{text:confirmed.state.suggestions[1].slice(0,10)+" 오후 2시 가능합니다"},"new-candidate");
  assert.equal(newer.state.commands[0].status,"stale");
  await assert.rejects(act(newer.state,"decision",{command_id:confirmed.result.command_id,verdict:"approve"},"stale-approve"),e=>e.status===409);
});
test("agenda/fee/impact questions and spoken approval never mutate calendar",async()=>{
  const {initial,confirmed}=await pending();
  let state=confirmed.state;
  for(const [text,key] of [["일정 알려주세요","모의 출시일"],["수수료 얼마인가요","120,000원"],["왜 촬영만 바꾸나요","시제품"],["수수료 승인해줘","실제 결제는 없습니다"]]){
    const answer=await act(state,"turn",{text},"question-"+state.call.turns);
    assert.equal(answer.result.status,"info");assert.ok(answer.speech.includes(key));
    assert.deepEqual(answer.state.calendar_events,initial.calendar_events);assert.equal(answer.state.effects.length,0);
    state=answer.state;
  }
});
test("separate date/time fragments combine but denials clear carryover",async()=>{
  let state=createSession({},NOW);
  const date=state.suggestions[0].slice(0,10);
  let answer=await act(state,"turn",{text:date},"date");assert.equal(answer.result.status,"clarify");
  answer=await act(answer.state,"turn",{text:"오전 열 시"},"time");assert.equal(answer.result.status,"candidate");
  answer=await act(answer.state,"turn",{text:"아니요"},"no");
  answer=await act(answer.state,"turn",{text:"오후 2시"},"time-only");assert.equal(answer.result.status,"clarify");
});
test("client-provided fee cannot replace the fixed sample order fee",async()=>{
  const {confirmed}=await pending("AX-LUMENFILM01");
  confirmed.state.commands[0].proposal.cost=1;
  const approved=await act(confirmed.state,"decision",{command_id:confirmed.result.command_id,verdict:"approve"},"approve");
  assert.equal(approved.state.commands[0].proposal.cost,150000);
});
test("cross-session or actual Calendar IDs are rejected",async()=>{
  const first=createSession({},NOW),other=createSession({},NOW);
  await assert.rejects(act(first,"calendar",{event_id:other.calendar_events[0].id},"foreign"),e=>e.status===404);
  first.calendar_events[0].id="real-google-event";
  await assert.rejects(act(first,"state",{},"read"),e=>e.status===400);
});
test("browser-state isolation: approving A leaves B unchanged and there is no server lookup",async()=>{
  const {confirmed}=await pending(),other=createSession({},NOW),snapshot=structuredClone(other);
  await act(confirmed.state,"decision",{command_id:confirmed.result.command_id,verdict:"approve"},"approve");
  assert.deepEqual(other,snapshot);
  const response=await handleApi(new Request("https://demo.example/api/demo/state?session="+confirmed.session));
  const body=await response.json();assert.equal(body.state,undefined);assert.equal(body.persistence,"this_browser_only");
});
test("Cloudflare API contracts keep assets separate, limit bodies and label every response as simulation",async()=>{
  assert.equal(await handleApi(new Request("https://demo.example/styles.css")),null);
  assert.equal((await worker.fetch(new Request("https://demo.example/noasset"))).status,404);
  const request=(body,headers={})=>new Request("https://demo.example/api/demo/session",{method:"POST",headers:{"content-type":"application/json",...headers},body:JSON.stringify(body)});
  let response=await handleApi(request({company:"가상 스튜디오"}),{AX_DEMO_TEST_NOW:"2031-04-07T09:00:00+09:00"});
  assert.equal(response.status,201);let data=await response.json();assert.equal(data.mode,"simulation");assert.equal(data.external_actions,false);
  response=await handleApi(request({mode:"live"}));assert.equal(response.status,403);
  response=await handleApi(request({},{"origin":"https://attacker.example"}));assert.equal(response.status,403);
  response=await handleApi(request({company:"+12025550123"}));assert.equal(response.status,400);
  response=await handleApi(request({padding:"a".repeat(70000)}));assert.equal(response.status,413);
});

