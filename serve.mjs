// Concatenated with the independent simulator and explicit asset map by build.mjs.
export default {
  async fetch(request,env,ctx){
    const path=new URL(request.url).pathname;
    if(path.startsWith('/api/'))return simulationWorker.fetch(request,env,ctx);
    if(request.method!=='GET'&&request.method!=='HEAD')return new Response(null,{status:405,headers:{'Allow':'GET, HEAD'}});
    const file=publicAssets[path==='/'?'/index.html':path];
    if(!file)return new Response('Not found',{status:404});
    const headers={
      'Content-Type':file.type,'Cache-Control':'public, max-age=0, must-revalidate','ETag':'"'+file.hash+'"',
      'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',
      'Permissions-Policy':'camera=(), geolocation=(), microphone=(self)',
      'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'"
    };
    if(request.headers.get('If-None-Match')===headers.ETag)return new Response(null,{status:304,headers});
    if(request.method==='HEAD')return new Response(null,{headers});
    const bytes=Uint8Array.from(atob(file.data),c=>c.charCodeAt(0));
    return new Response(bytes,{headers});
  }
};
