const http = require('node:http');
const path = require('node:path');
const fs = require('node:fs/promises');
const {createHash} = require('node:crypto');
const {Readable} = require('node:stream');
const {pipeline} = require('node:stream/promises');
const {pathToFileURL} = require('node:url');
const {chromium} = require('playwright');

const studio = path.resolve(__dirname, '..', 'studio');
const scratch = path.join(__dirname, '.build');
const freshCapture = path.join(scratch, 'capture');
const studioModule = name => import(pathToFileURL(path.join(studio, name)).href);

async function withStudio(action, mediaDirectory) {
  const [{serveSite}, {readPublicAsset, publicFiles}, {default: simulator}] = await Promise.all([
    studioModule('serve.mjs'), studioModule('public-files.mjs'), studioModule('worker.mjs'),
  ]);
  const media = mediaDirectory && path.resolve(mediaDirectory);
  const cache = new Map();

  async function asset(route) {
    if (!Object.hasOwn(publicFiles, route)) return null;
    if (cache.has(route)) return cache.get(route);
    let entry;
    if (media && route.startsWith('/media/')) {
      const bytes = await fs.readFile(path.join(media, path.basename(route)));
      entry = {type:publicFiles[route], size:bytes.length, hash:createHash('sha256').update(bytes).digest('hex'),
        data:bytes.toString('base64')};
    } else {
      entry = await readPublicAsset(route);
    }
    cache.set(route, entry);
    return entry;
  }

  const server = http.createServer(async (request, response) => {
    try {
      const origin = 'http://127.0.0.1:' + server.address().port;
      const input = {method:request.method, headers:request.headers};
      if (!['GET','HEAD'].includes(request.method)) {
        input.body = Readable.toWeb(request);
        input.duplex = 'half';
      }
      const result = await serveSite(new Request(origin + request.url, input), {}, {}, asset, simulator);
      response.writeHead(result.status, Object.fromEntries(result.headers));
      if (result.body) await pipeline(Readable.fromWeb(result.body), response);
      else response.end();
    } catch {
      if (!response.headersSent) response.writeHead(500);
      if (!response.destroyed) response.end();
    }
  });
  await new Promise((resolve,reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  let browser;
  try {
    // Chrome and Edge include the H.264 decoder used by the released film.
    const channel = process.env.AX_FILM_BROWSER_CHANNEL || 'chrome';
    browser = await chromium.launch({headless:true, channel});
    await action(browser, 'http://127.0.0.1:' + server.address().port);
  } finally {
    try {
      if (browser) await browser.close();
    } finally {
      await new Promise(resolve => server.close(resolve));
    }
  }
}

module.exports = {withStudio, freshCapture, scratch};
