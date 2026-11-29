const fs = require('node:fs/promises'), path = require('node:path'), assert = require('node:assert/strict');
const {withStudio, scratch} = require('./local-studio.cjs');
withStudio(async (browser, url) => {
  await fs.mkdir(scratch, {recursive:true});
  const p=await browser.newPage({viewport:{width:1280,height:900},locale:'ko-KR'});
  await p.goto(url,{waitUntil:'domcontentloaded'});
  const report=await p.locator('#demo-film').evaluate(async v=>{
    const wait=(el,name)=>new Promise((resolve,reject)=>{const timeout=setTimeout(()=>reject(new Error('timeout '+name)),12000);
      el.addEventListener(name,()=>{clearTimeout(timeout);resolve();},{once:true});});
    v.muted=true;v.textTracks[0].mode='showing';let loaded=wait(v,'loadedmetadata');v.load();await loaded;await v.play();
    const el=p=>new Promise(resolve=>{const id=setInterval(()=>{if(p()){clearInterval(id);resolve();}},30)});
    await el(()=>v.currentTime>.16);v.pause();
    const canvas=document.createElement('canvas');canvas.width=64;canvas.height=36;
    const ctx=canvas.getContext('2d',{willReadFrequently:true});const frames=[];
    for(const time of [2,12.7,25.3,32.9,42.5,55.2,64.8,70.4]){
      const sought=wait(v,'seeked');v.currentTime=time;await sought;ctx.drawImage(v,0,0,64,36);
      const data=ctx.getImageData(0,0,64,36).data;
      let sum=0,hash=0;for(let i=0;i<data.length;i+=4){sum+=data[i]+data[i+1]+data[i+2];hash=(hash*33+data[i]+data[i+1]*3+data[i+2]*5)|0;}
      frames.push({time:v.currentTime,decoded_rgb_mean:Math.round(sum/(64*36*3)),frame_signature:hash,
        caption:v.textTracks[0].activeCues?.[0]?.text||null});
    }
    const ended=wait(v,'ended');v.currentTime=v.duration-.3;await v.play();await ended;
    return {duration:v.duration,width:v.videoWidth,height:v.videoHeight,frames,tracks:v.textTracks[0].cues.length,
      caption_language:v.textTracks[0].language,ended:v.ended,error:v.error};
  });
  assert.equal(report.width,1280);assert.equal(report.height,720);assert(Math.abs(report.duration-73.4)<.08);
  assert.equal(report.tracks,14);assert(report.ended&&!report.error);assert(report.frames.every(f=>f.caption&&f.decoded_rgb_mean>12));
  assert.equal(new Set(report.frames.map(f=>f.frame_signature)).size,8);
  const range=await p.request.get(new URL('/media/ax-office-demo.mp4',url).href,{headers:{Range:'bytes=0-127'}});
  report.media_prefix_status=range.status();report.media_range=range.headers()['content-range']||null;
  assert.equal(report.media_prefix_status,206);
  await fs.writeFile(path.join(scratch,'film-browser-verification.json'),JSON.stringify(report,null,2));
  console.log(JSON.stringify(report));
}, process.argv[2]).catch(error=>{console.error(error.message);process.exitCode=1;});
