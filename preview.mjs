import http from 'node:http';
import {Readable} from 'node:stream';
import worker from './dist/server/index.js';

const port=Number(process.env.AX_PREVIEW_PORT||8788);
http.createServer(async(req,res)=>{
  try{
    const input={method:req.method,headers:req.headers};
    if(!['GET','HEAD'].includes(req.method)){
      input.body=Readable.toWeb(req);input.duplex='half';
    }
    const result=await worker.fetch(new Request('http://127.0.0.1:'+port+req.url,input),{},{});
    res.writeHead(result.status,Object.fromEntries(result.headers));
    if(result.body)Readable.fromWeb(result.body).pipe(res);else res.end();
  }catch{res.writeHead(500);res.end('Preview unavailable');}
}).listen(port,'127.0.0.1',()=>console.log('http://127.0.0.1:'+port));
