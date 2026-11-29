'use strict';
(() => {
  const form = el('businessForm');
  const list = el('businessCalls');
  let attempt = null;
  let sending = false;
  let context = null;
  let watch = null;
  let polling = false;
  const phases = {submitted:'발신 접수',dispatching:'발신 접수 중',uncertain:'통신사 접수 확인 필요',
    confirmed:'상대 확인 완료',completed:'통화 종료',failed:'연결 실패',rejected:'수신 거절',busy:'통화 중',
    unanswered:'응답 없음',ringing:'연결 중',answered:'통화 연결',cancelled:'취소됨',ended:'통화 종료'};
  function refresh(packet) {
    const ready = packet.integrations.business_voice && (local() || packet.integrations.google);
    const trial = packet.integrations.business_voice_mode === 'trial';
    const newContext = [el('order').value, el('mode').value,
      local() ? packet.state.project.release_after : packet.live?.op].join('/');
    if (context !== newContext) {
      attempt = null;
      watch = null;
      list.replaceChildren();
      context = newContext;
      el('contactOkay').checked = false;
    }
    el('businessDial').disabled = !ready || trial || sending;
    el('recentCalls').disabled = !ready;
    if (!ready) {
      el('lineState').textContent = '회선 연결 대기 · AX Office의 전화 연결.cmd에서 계정을 설정한 뒤 이 창으로 돌아오세요.';
    } else if (trial) {
      el('lineState').textContent = '체험 회선 · Windows의 테스트 수신번호 입력 창에서 Vonage 가입 때 등록한 본인 번호로 검증 통화를 신청하세요.';
    } else {
      el('lineState').textContent = '이번 건에 입력한 번호 한 곳으로 발신합니다.';
    }
  }
  async function request(action, data = {}) {
    const auth = el('opSecret').value;
    if (auth.length < 16) throw Error('회선 설정 시 지정한 운영자 암호를 입력하세요.');
    const encoded = btoa(String.fromCharCode(...new TextEncoder().encode(auth)));
    const response = await fetch('/api/business-' + action, {
      method:'POST', headers:{'Content-Type':'application/json','X-AX-Token':token,'X-AX-Operator':encoded},
      body:JSON.stringify({order:el('order').value, mode:el('mode').value, ...data})
    });
    const reply = await response.json();
    if (!response.ok) throw Error(reply.error || '회선 상태를 확인하세요.');
    return reply;
  }
  async function calls() {
    const activeContext = context;
    const reply = await request('list');
    if (activeContext !== context) return;
    list.replaceChildren();
    if (!reply.result.calls.length) list.append(text('p','이 건의 통화 기록이 없습니다.','small'));
    for (const call of reply.result.calls) {
      const row = text('div','','callitem');
      const phase = call.stage === 'confirmed' ? call.stage : call.provider_status || call.dispatch_status;
      row.append(text('span',[call.agenda, call.destination_masked, phases[phase] || phase].join(' · ')));
      if (call.stage === 'confirmed') {
        const collect = text('button','확인한 일정 가져오기');
        collect.type = 'button';
        collect.onclick = async () => {
          collect.disabled = true;
          try {
            const answer = await request('result',{task_id:call.task_id});
            if (activeContext !== context) return;
            draw(answer); alertUser(answer.result.reason || '변경 승인 화면에서 제안 시각과 비용을 확인하세요.');
          } catch (e) { alertUser(e.message); } finally { collect.disabled = false; }
        };
        row.append(collect);
      }
      list.append(row);
    }
  }
  form.onsubmit = async e => {
    e.preventDefault();
    if (el('businessDial').disabled) return;
    const args = {contact:el('contactName').value.trim(),destination:el('contactNumber').value.trim(),
      agenda:el('callAgenda').value.trim(),contact_authorized:el('contactOkay').checked};
    const signature = JSON.stringify([context,args]);
    if (!attempt || attempt.signature !== signature) attempt = {signature, id:crypto.randomUUID()};
    sending = true; el('businessDial').disabled = true;
    try {
      const answer = await request('dial',{...args,request_id:attempt.id});
      watch = {task:answer.result.task_id,context,expires:Date.now()+10*60*1000};
      alertUser(answer.result.status === 'uncertain' ? '발신 접수 결과를 통신사에서 확인하세요.' :
        answer.result.reused ? '기존 통화 기록을 조회했습니다.' : '업무 전화 한 건을 접수했습니다.');
      el('contactNumber').value = '';
      el('contactOkay').checked = false;
      await calls();
    } catch (e) { alertUser(e.message); } finally { sending = false; if (packet) refresh(packet); }
  };
  el('recentCalls').onclick = () => calls().catch(e => alertUser(e.message));
  setInterval(async () => {
    if (!watch || polling || sending || !el('opSecret').value) return;
    if (Date.now() > watch.expires) { watch=null;return; }
    const tracked=watch;
    polling=true;
    try {
      const reply=await request('result',{task_id:tracked.task});
      if (tracked!==watch || reply.result.status==='waiting') return;
      watch=null;
      draw(reply);
      alertUser(reply.result.reason || '상대가 확인한 일정을 가져왔습니다. 변경 일시와 비용을 검토하세요.');
      await calls();
    } catch (e) {
      if (tracked===watch) {watch=null;alertUser(e.message);}
    } finally {polling=false;}
  },5000);
  document.addEventListener('ax-state',e => refresh(e.detail));
  if (packet) refresh(packet);
})();
