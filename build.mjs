import {readFile, writeFile, mkdir, copyFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';

// Sites deploys a single Worker module. Only these public files are embedded.
const publicFiles={
  'index.html':'text/html; charset=utf-8',
  'style.css':'text/css; charset=utf-8',
  'ui.js':'text/javascript; charset=utf-8',
  'worker.mjs':'text/javascript; charset=utf-8',
  'hero.webp':'image/webp',
  'intro.wav':'audio/wav'
};
const assets={};
for(const [name,type] of Object.entries(publicFiles)){
  const data=await readFile(new URL(name,import.meta.url));
  assets['/'+name]={type,hash:createHash('sha256').update(data).digest('hex').slice(0,24),data:data.toString('base64')};
}
const worker=await readFile(new URL('worker.mjs',import.meta.url),'utf8');
const exportPattern=/\bexport\s+default\s+/g;
if((worker.match(exportPattern)||[]).length!==1)throw Error('Expected one simulation Worker export.');
const bundle=worker.replace(exportPattern,'const simulationWorker = ')+'\nconst publicAssets='+JSON.stringify(assets)+';\n'+
  (await readFile(new URL('serve.mjs',import.meta.url),'utf8'));
await mkdir('dist/server',{recursive:true});
await mkdir('dist/.openai',{recursive:true});
await writeFile('dist/server/index.js',bundle);
await copyFile('.openai/hosting.json','dist/.openai/hosting.json');
console.log('Built public AX Studio Worker ('+Buffer.byteLength(bundle)+' bytes).');
