const { chromium } = require('playwright');
const { createHash } = require('node:crypto');
const fs = require('node:fs/promises');
const path = require('node:path');
const assert = require('node:assert/strict');
const base = process.argv[2] || 'http://127.0.0.1:8788';

const evidence = process.argv[3] ? path.resolve(process.argv[3]) : path.join(__dirname, 'results');
const media = path.join(__dirname, '..', 'studio', 'media');
const key = 'ax-office-showcase-state-v1';
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
async function browserRun(browser,width,height) {
  const mobile=width<600;
  const ctx=await browser.newContext({viewport:{width,height},locale:'ko-KR',
    isMobile:mobile, hasTouch:mobile, deviceScaleFactor:1, reducedMotion:'reduce'});
  try {
    const page=await ctx.newPage(), errors=[], traffic=[], mediaTraffic=[];
    page.on('pageerror',e=>errors.push(e.message));
    page.on('request',r=>{if(new URL(r.url()).pathname.endsWith('.mp4'))mediaTraffic.push(r.url());});
    page.on('response',r=>{if(new URL(r.url()).pathname.startsWith('/api/demo/'))traffic.push(r.status());});
    const response=await page.goto(base,{waitUntil:'networkidle',timeout:45000});
    assert.equal(response.status(),200);
    const geometry=await page.evaluate(()=>({viewport:innerWidth,document:document.documentElement.scrollWidth}));
    assert(geometry.document<=geometry.viewport+1,JSON.stringify(geometry));
    assert.equal(await page.locator('video').count(),1);
    assert.equal(mediaTraffic.length,0,'Cold landing downloaded the film before a visitor requested it');
    await page.screenshot({path:path.join(evidence,width+'-hero.png')});
    const startMovie=page.locator('.hero [data-play-film]');
    await startMovie.click();
    await page.waitForFunction(()=>{const v=document.querySelector('video');return !v.paused && v.currentTime>0.25 && v.videoWidth>0;},null,{timeout:45000});
    const meta=await page.locator('video').evaluate(v=>({
      duration:v.duration, width:v.videoWidth,height:v.videoHeight,controls:v.controls,
      audio:v.webkitAudioDecodedByteCount,preload:v.preload,captions:[...v.textTracks].map(t=>t.language),
      current_time:v.currentTime,autoplay:v.autoplay, src:new URL(v.currentSrc).pathname
    }));
    assert.equal(meta.src,'/media/ax-office-demo.mp4');
    assert(meta.duration>=40&&meta.width>=1280&&meta.height>=720&&meta.controls&&!meta.autoplay);
    assert(meta.captions.includes('ko'));
    await page.locator('video').evaluate(v=>{v.textTracks[0].mode='showing';});
    await page.waitForFunction(()=>document.querySelector('video').textTracks[0].cues?.length>3);
    const cues=await page.locator('video').evaluate(v=>Array.from(v.textTracks[0].cues).map(c=>({start:c.startTime,end:c.endTime,text:c.text})));
    assert(cues.every(c=>c.start>=0 && c.end<=meta.duration+0.4 && c.end>c.start && /[가-힣]/.test(c.text)));
    const buttons=page.locator('#film-chapters [data-chapter]');
    const chapters=[];
    const stills=new Set();
    for(const button of await buttons.all()){
      const time=Number(await button.getAttribute('data-chapter'));
      assert(time<meta.duration && time>=0);
      await button.click();
      await page.waitForFunction(from=>{
        const v=document.querySelector('video');return !v.seeking && v.readyState>=2 && v.currentTime>=from && v.currentTime<from+2.5;
      },time,{timeout:20000});
      const frame=await page.locator('video').evaluate(async v=>{
        await new Promise((resolve,reject)=>{let timer=setTimeout(()=>reject(Error('Frame callback timed out')),8000);
          v.requestVideoFrameCallback(()=>{clearTimeout(timer);resolve();});});
        const c=document.createElement('canvas');c.width=160;c.height=90;
        c.getContext('2d').drawImage(v,0,0,160,90);return c.toDataURL();
      });
      stills.add(hash(frame));
      chapters.push({seconds:time,label:(await button.innerText()).replace(/\s+/g,' ').trim()});
    }
    assert(chapters.length>=5 && stills.size>=5);
    await page.locator('video').evaluate(v=>v.pause());
    await page.locator('#film').screenshot({path:path.join(evidence,width+'-film.png'),animations:'disabled'});
    await page.locator('.hero a[href="#experience"]').click();
    await page.locator('#contact-name').fill('시연 검증 촬영팀');
    if(mobile)await page.locator('#order-ref').selectOption('AX-LUMENFILM01');
    await page.locator('#start-call').click();
    await page.waitForFunction(k=>JSON.parse(localStorage.getItem(k))?.company==='시연 검증 촬영팀',key);
    const read=()=>page.evaluate(k=>JSON.parse(localStorage.getItem(k)),key);
    const original=await read(), event=(s,kind)=>s.calendar_events.find(e=>e.kind===kind);
    const said=async phrase=>{
      const count=(await read()).call.transcript.length;
      await page.locator('#reply-text').fill(phrase);
      await page.locator('#send-reply').click();
      await page.waitForFunction(({key,count})=>JSON.parse(localStorage.getItem(key)).call.transcript.length>count,{key,count});
    };
    await said('변경 수수료가 얼마인가요?');
    await said('오후에 가능합니다.');
    await said(original.suggestions[0].slice(0,10)+' 오후 2시 30분에 가능합니다.');
    await said('네');
    const waiting=await read();
    assert.equal(waiting.commands[0].status,'pending');
    assert.equal(event(original,'shooting').start,event(waiting,'shooting').start);
    await page.locator(mobile?'#reject-change':'#approve-change').click();
    await page.waitForFunction(k=>['approved','rejected'].includes(JSON.parse(localStorage.getItem(k)).commands[0].status),key);
    await page.reload({waitUntil:'networkidle'});
    const outcome=await read(), shoot=event(outcome,'shooting'), before=event(original,'shooting');
    assert.equal(shoot.id,before.id);assert.equal(event(outcome,'sales_demo').start,event(original,'sales_demo').start);
    assert.equal(shoot.start===before.start,mobile);
    assert.equal(outcome.commands[0].status,mobile?'rejected':'approved');
    assert.equal(outcome.commands[0].proposal.cost,mobile?150000:120000);
    assert(traffic.length>=6&&traffic.every(x=>x>=200&&x<300));
    assert.deepEqual(errors,[]);
    return {width,height,geometry,video:meta,korean_cues:cues.length,chapters,unique_frames:stills.size,
      api_requests:traffic.length,decision:outcome.commands[0].status,event_id:shoot.id,
      original:before.start,readback:shoot.start,fee:outcome.commands[0].proposal.cost,js_errors:errors};
  } finally { await ctx.close(); }
}
(async()=>{
  assert(base);
  await fs.mkdir(evidence,{recursive:true});
  const hostname=new URL('/media/ax-office-demo.mp4',base).href;
  const browser=await chromium.launch({headless: true, channel: 'chromium',
    executablePath: process.env.AX_BROWSER_EXECUTABLE || undefined});
  try {
    const network=await browser.newContext();
    const response=await network.request.get(hostname);
    assert.equal(response.status(),200);
    const bytes=await response.body(), expected=await fs.readFile(path.join(media,'ax-office-demo.mp4'));
    assert.equal(hash(bytes),hash(expected));assert(response.headers()['content-type'].includes('video/mp4'));
    const parts=[];
    for(const [label,spec,left,right] of [['first','0-255',0,256],['middle','8192-9000',8192,9001],['tail','-99',bytes.length-99,bytes.length]]){
      const range=await network.request.get(hostname,{headers:{Range:'bytes='+spec}});
      assert.equal(range.status(),206);assert.deepEqual(await range.body(),bytes.subarray(left,right));
      parts.push([label,range.status(),range.headers()['content-range']]);
    }
    await network.close();
    const results=[];
    for(const [w,h] of [[1440,940],[390,844]])results.push(await browserRun(browser,w,h));
    assert.notEqual(results[0].event_id,results[1].event_id);
    const report={base,verified_at:new Date().toISOString(),sha256:hash(bytes),size:bytes.length,byte_ranges:parts,results};
    await fs.writeFile(path.join(evidence,'report.json'),JSON.stringify(report,null,2));
    console.log(JSON.stringify({base,bytes:bytes.length,sha256:hash(bytes),summary:results.map(r=>[r.width,r.video.duration,r.korean_cues,r.chapters.length,r.decision])}));
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
