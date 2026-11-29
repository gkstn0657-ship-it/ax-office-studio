import {readFile, writeFile, mkdir, copyFile} from 'node:fs/promises';
import {publicFiles, readPublicAsset} from './public-files.mjs';

// Sites deploys a single Worker module. Only these public files are embedded.
const assets={};
for(const path of Object.keys(publicFiles)){
  assets[path]=await readPublicAsset(path);
}
const worker=await readFile(new URL('worker.mjs',import.meta.url),'utf8');
const exportPattern=/\bexport\s+default\s+/g;
if((worker.match(exportPattern)||[]).length!==1)throw Error('Expected one simulation Worker export.');
const bundle=worker.replace(exportPattern,'const simulationWorker = ')+'\nconst publicAssets='+JSON.stringify(assets)+';\n'+
  (await readFile(new URL('serve.mjs',import.meta.url),'utf8'))+
  '\nexport default {fetch(request,env,ctx){return serveSite(request,env,ctx,path=>publicAssets[path],simulationWorker);}};\n';
await mkdir('dist/server',{recursive:true});
await mkdir('dist/.openai',{recursive:true});
await writeFile('dist/server/index.js',bundle);
await copyFile('.openai/hosting.json','dist/.openai/hosting.json');
console.log('Built public AX Studio Worker ('+Buffer.byteLength(bundle)+' bytes).');
