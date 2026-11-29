const {withStudio, freshCapture} = require('./local-studio.cjs');
const fs = require('node:fs/promises');
const path = require('node:path');
const assert = require('node:assert/strict');
const dir = freshCapture;
const nap=ms=>new Promise(r=>setTimeout(r,ms));
const ids={case:'.case-section',caseCopy:'.case-copy',impacts:'.case-transitions',bench:'#workbench',context:'.context-panel',conversation:'.conversation-panel',log:'#conversation-log',form:'#reply-form',result:'.result-panel',review:'#review-body',calendar:'.result-calendar',history:'#history-panel',historyBar:'.activity-bar',start:'#start-call',contact:'#contact-name',order:'#order-ref',suggestions:'#suggestions',send:'#send-reply',approve:'#approve-change',messages:'.message:last-child'};
withStudio(async (browser, base) => {
  await fs.mkdir(dir, {recursive:true});
  const page=await browser.newPage({viewport:{width:1450,height:980},deviceScaleFactor:1.25,locale:'ko-KR',timezoneId:'Asia/Seoul',reducedMotion:'reduce'});
  const api=[],errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.on('response',r=>{const u=new URL(r.url());if(u.pathname.startsWith('/api/'))api.push({path:u.pathname,status:r.status()})});
  await page.goto(base,{waitUntil:'networkidle'});await page.locator('#start-call').waitFor();
  // A pointer indicator makes the actual mouse input visible in a headless recording.
  const cursor=async()=>page.evaluate(()=>{
    if(document.querySelector('#film-pointer'))return;
    const d=document.createElement('div');d.id='film-pointer';d.setAttribute('aria-hidden','true');
    d.style.cssText='position:fixed;z-index:1000;pointer-events:none;left:-90px;top:-90px;width:28px;height:32px;filter:drop-shadow(0 2px 3px #00174645)';
    d.innerHTML='<svg viewBox="0 0 28 32"><circle class="ring" cx="4" cy="4" r="3" fill="none" stroke="#4c6dff" stroke-width="3"/><path fill="#142953" stroke="#fff" stroke-width="1.5" stroke-linejoin="round" d="M3 2l17 12-8 1-3 8z"/></svg>';
    document.body.append(d);
    document.addEventListener('pointermove',e=>{d.style.left=(e.clientX-3)+'px';d.style.top=(e.clientY-2)+'px'});
    document.addEventListener('pointerdown',()=>{d.animate([{transform:'scale(.85)'},{transform:'scale(1.1)'},{transform:'scale(1)'}],{duration:330});});
  });
  await cursor();
  async function scroll(selector,at=83){await page.locator(selector).evaluate((e,at)=>window.scrollTo({top:e.getBoundingClientRect().top+window.scrollY-at,behavior:'instant'}),at);await nap(160);}
  async function geom(){return page.evaluate(ids=>Object.fromEntries(Object.entries(ids).map(([k,s])=>{const el=document.querySelector(s);if(!el)return[k,null];const b=el.getBoundingClientRect();return[k,[b.x,b.y,b.width,b.height].map(x=>Math.round(x*10)/10)];})),ids);}
  const state=()=>page.evaluate(()=>JSON.parse(localStorage.getItem('ax-office-showcase-state-v1')));
  const mx={x:350,y:145};await page.mouse.move(mx.x,mx.y);
  async function to(selector,click=true){
    const b=await page.locator(selector).boundingBox();
    if(!b || !b.width)throw Error('Missing interactive element: '+selector);
    const x=b.x+b.width*.55,y=b.y+b.height*.52, sx=mx.x,sy=mx.y;
    for(let n=1;n<=12;n++){const t=n/12,p=t*t*(3-2*t);await page.mouse.move(sx+(x-sx)*p,sy+(y-sy)*p);await nap(23);}
    mx.x=x;mx.y=y;await nap(110);
    if(click){await page.mouse.down();await nap(90);await page.mouse.up();}
  }
  const type=async(selector,value)=>{
    await to(selector);await page.keyboard.press('Control+A');await page.keyboard.press('Backspace');
    for(const ch of Array.from(value)){await page.keyboard.insertText(ch);await nap(39);}
  };
  async function stage(name,action){
    const dataDir=path.join(dir,'raw',name);await fs.mkdir(dataDir,{recursive:true});
    let done=false,frames=[],clock=performance.now(),frame=0;
    const record=(async()=>{while(!done){
      const n=String(frame++).padStart(3,'0');const file=path.join(dataDir,n+'.jpg');
      const t=performance.now()-clock;await page.screenshot({path:file,type:'jpeg',quality:92,animations:'allow'});frames.push({id:n,t:t/1000});
      await nap(24);
    }})();
    try{await nap(300);await action();await nap(330);}finally{done=true;await record;}
    const rects=await geom();await fs.writeFile(path.join(dataDir,'scene.json'),JSON.stringify({frames,rects,ratio:1.25},null,2));
    console.log(name,frames.length);
  }
  await scroll('#project',145);
  await stage('open',async()=>{await nap(580);});
  await scroll('#workbench');
  await stage('setup',async()=>{
    await type('#contact-name','오후 스튜디오');await to('#order-ref',false);
    await page.locator('#order-ref').selectOption('AX-LUMENFILM01');await nap(550);
    await page.locator('#order-ref').selectOption('AX-PO-1128');await nap(380);
    await to('#start-call');await page.waitForFunction(()=>JSON.parse(localStorage.getItem('ax-office-showcase-state-v1'))?.call);
    await nap(360);
  });
  const initial=await state();const shooting=s=>s.calendar_events.find(e=>e.kind==='shooting');
  const turn=async phrase=>{
    const count=(await state()).call.transcript.length;
    await type('#reply-text',phrase);await nap(230);await to('#send-reply');
    await page.waitForFunction(n=>JSON.parse(localStorage.getItem('ax-office-showcase-state-v1')).call.transcript.length>n,count);await nap(200);
  };
  await stage('fee',async()=>{await to('[data-suggestion="fee"]');await nap(350);await to('#send-reply');await page.waitForFunction(()=>JSON.parse(localStorage.getItem('ax-office-showcase-state-v1')).call.transcript.length>=3);});
  await stage('clarify',async()=>{await turn('오후에 가능해요.');});
  assert.equal((await state()).commands.length,0);
  await stage('suggest',async()=>{await turn(initial.suggestions[0].slice(0,10)+' 오후 2시 30분 가능합니다.');});
  assert.equal((await state()).call.stage,'confirm');
  await stage('confirm',async()=>{await turn('네');});
  const pending=await state();assert.equal(pending.commands[0].status,'pending');
  assert.equal(shooting(initial).start,shooting(pending).start);
  await stage('approve',async()=>{await to('#review-body',false);await nap(200);await to('#approve-change');await page.waitForFunction(()=>JSON.parse(localStorage.getItem('ax-office-showcase-state-v1')).commands[0].status==='approved');});
  await stage('result',async()=>{await to('#toggle-history');await nap(330);await scroll('.activity-bar',270);await nap(500);});
  await page.reload({waitUntil:'networkidle'});await cursor();await scroll('#workbench');await to('#toggle-history');
  await scroll('.activity-bar',270);
  await stage('readback',async()=>{await nap(420);});
  const end=await state(),final=shooting(end),before=shooting(initial);
  assert.equal(final.id,before.id);assert.notEqual(final.start,before.start);
  assert.equal(initial.calendar_events.find(e=>e.kind==='sales_demo').start,end.calendar_events.find(e=>e.kind==='sales_demo').start);
  assert.equal(pending.commands[0].proposal.cost,120000);assert.deepEqual(errors,[]);assert(api.length>=6&&api.every(i=>i.status<300));
  await fs.writeFile(path.join(dir,'capture-proof.json'),JSON.stringify({actual_browser_actions:true,api,errors,before:before.start,after:final.start,event_id_same:final.id===before.id,approved:end.commands[0].status,fee:pending.commands[0].proposal.cost,effects:end.effects.length,reload_preserved:true,pstn:false,google_write:false},null,2));
}).catch(error=>{console.error(error.message);process.exitCode=1;});
