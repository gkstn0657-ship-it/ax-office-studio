import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import test from 'node:test';
import {serveSite} from './serve.mjs';

const path='/media/ax-office-demo.mp4';
const sample=Buffer.alloc(311_239);
for(let i=0;i<sample.length;i++) sample[i]=(i*31+(i>>>8))%251;
const hash=createHash('sha256').update(sample).digest('hex');
const tag='"'+hash+'"';
const media={size:sample.length,type:'video/mp4',hash,data:sample.toString('base64')};
const lookup=name=>name===path ? media : null;
const api={fetch:()=>new Response('simulation')};
function get(headers={},method='GET',url=path) {
  return serveSite(new Request('https://example.test'+url,{method,headers}),{},{},lookup,api);
}
async function bytes(response) {return Buffer.from(await response.arrayBuffer());}

test('cold GET and HEAD publish exact size, validator, media type and seek support',async()=>{
  const head=await get({Range:'bytes=0-1'},'HEAD');
  assert.equal(head.status,200);
  assert.equal(head.body,null);
  assert.equal(head.headers.get('content-length'),String(sample.length));
  assert.equal(head.headers.get('content-type'),'video/mp4');
  assert.equal(head.headers.get('accept-ranges'),'bytes');
  assert.equal(head.headers.get('etag'),tag);
  const full=await get();
  assert.equal(full.status,200);
  assert.deepEqual(await bytes(full),sample);
});

test('two-byte probe, unaligned seeks, chunk boundaries, final byte and suffix ranges',async()=>{
  for(const [header,start,end] of [
    ['bytes=0-1',0,1],['bytes=1-3',1,3],['bytes=98303-214857',98_303,214_857],
    ['bytes=123-',123,sample.length-1],['bytes=-37',sample.length-37,sample.length-1],
    ['bytes=311238-999999',sample.length-1,sample.length-1],['bytes=-999999',0,sample.length-1]
  ]){
    const reply=await get({Range:header});
    assert.equal(reply.status,206,header);
    assert.equal(reply.headers.get('content-range'),'bytes '+start+'-'+end+'/'+sample.length);
    assert.equal(reply.headers.get('content-length'),String(end-start+1));
    assert.deepEqual(await bytes(reply),sample.subarray(start,end+1),header);
  }
});

test('unsatisfied ranges report 416; unsupported ranges fall back to a complete representation',async()=>{
  for(const range of ['bytes=311239-','bytes=-0','bytes=19-3','bytes=99999999999999999999-']){
    const reply=await get({Range:range});
    assert.equal(reply.status,416,range);
    assert.equal(reply.body,null);
    assert.equal(reply.headers.get('content-range'),'bytes */'+sample.length);
    assert.equal(reply.headers.get('content-length'),'0');
  }
  for(const bad of ['items=1-4','bytes=0-1,3-4','bytes=-','bytes=abc']){
    const reply=await get({Range:bad});
    assert.equal(reply.status,200,bad);
    assert.deepEqual(await bytes(reply),sample);
  }
});

test('conditional requests revalidate the video and discard stale seek validators',async()=>{
  for(const match of [tag,'W/'+tag,'"another", W/'+tag,'*']){
    const reply=await get({'If-None-Match':match,Range:'bytes=0-1'});
    assert.equal(reply.status,304);
    assert.equal(reply.body,null);
  }
  const partial=await get({Range:'bytes=200-409','If-Range':tag});
  assert.equal(partial.status,206);
  assert.deepEqual(await bytes(partial),sample.subarray(200,410));
  for(const stale of ['"before"', 'W/'+tag]){
    const reply=await get({Range:'bytes=200-409','If-Range':stale});
    assert.equal(reply.status,200);
    assert.deepEqual(await bytes(reply),sample);
  }
});

test('the reader can stop a stream early without preventing new range requests',async()=>{
  const response=await get({Range:'bytes=2-'});
  const reader=response.body.getReader();
  assert.deepEqual(Buffer.from((await reader.read()).value).subarray(0,4),sample.subarray(2,6));
  await reader.cancel();
  const next=await get({Range:'bytes=-2'});
  assert.deepEqual(await bytes(next),sample.subarray(-2));
});

test('unlisted files and write methods stay unavailable, simulator API still receives its requests',async()=>{
  assert.equal((await get({},'GET','/private.pem')).status,404);
  assert.equal((await get({},'POST')).status,405);
  assert.equal(await (await get({},'POST','/api/demo/session')).text(),'simulation');
});
