import http from 'node:http';
import {stat} from 'node:fs/promises';
import {Readable} from 'node:stream';
import {pipeline} from 'node:stream/promises';
import {publicFiles, readPublicAsset} from './public-files.mjs';
import {serveSite} from './serve.mjs';
import simulationWorker from './worker.mjs';

const cached = new Map();
async function sourceAsset(path) {
  if (!Object.hasOwn(publicFiles, path)) return null;
  try {
    const {mtimeMs, size} = await stat(new URL('.' + path, import.meta.url));
    const entry = cached.get(path);
    if (entry?.mtimeMs === mtimeMs && entry.asset.size === size) return entry.asset;
    const asset = await readPublicAsset(path);
    cached.set(path, {mtimeMs, asset});
    return asset;
  } catch (error) {
    if (error.code === 'ENOENT') return null;
    throw error;
  }
}

const source = process.argv.includes('--source');
const worker = source
  ? {fetch: (request, env, ctx) => serveSite(request, env, ctx, sourceAsset, simulationWorker)}
  : (await import('./dist/server/index.js')).default;
const port = Number(process.env.AX_PREVIEW_PORT || 8788);
http.createServer(async(req,res) => {
  try {
    const input = {method:req.method, headers:req.headers};
    if (!['GET','HEAD'].includes(req.method)) {
      input.body=Readable.toWeb(req);
      input.duplex='half';
    }
    const result=await worker.fetch(new Request('http://127.0.0.1:'+port+req.url,input),{},{});
    res.writeHead(result.status,Object.fromEntries(result.headers));
    if (result.body) await pipeline(Readable.fromWeb(result.body),res);
    else res.end();
  } catch {
    if (!res.headersSent) res.writeHead(500);
    if (!res.destroyed) res.end();
  }
}).listen(port,'127.0.0.1',() => console.log('http://127.0.0.1:'+port));
