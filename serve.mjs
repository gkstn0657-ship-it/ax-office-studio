// This module is included in the production Worker and the local source preview.
const MEDIA_CHUNK_BYTES = 96 * 1024;

function requestedRange(header, size) {
  const match = /^bytes=(\d*)-(\d*)$/i.exec(header.trim());
  if (!match || (!match[1] && !match[2])) return null;
  const suffix = match[1] === '';
  const start = suffix ? Math.max(0, size - Number(match[2])) : Number(match[1]);
  const end = suffix || match[2] === '' ? size - 1 : Math.min(Number(match[2]), size - 1);
  return start <= end && start < size ? {start, end} : {unsatisfied: true};
}

// Each group of four base64 characters represents three bytes. Decode only the
// groups overlapping this slice, even if a player seeks into the middle.
function decodeSlice(file, start, endExclusive) {
  const firstGroup = Math.floor(start / 3);
  const encoded = file.data.slice(firstGroup * 4, Math.ceil(endExclusive / 3) * 4);
  let bytes;
  if (typeof Uint8Array.fromBase64 === 'function') {
    bytes = Uint8Array.fromBase64(encoded);
  } else {
    const binary = atob(encoded);
    bytes = new Uint8Array(binary.length);
    for (let index = 0; index < binary.length; index++) bytes[index] = binary.charCodeAt(index);
  }
  const offset = start % 3;
  return bytes.subarray(offset, offset + endExclusive - start);
}

function assetBody(file, start, endExclusive) {
  const length = endExclusive - start;
  if (length <= MEDIA_CHUNK_BYTES) return decodeSlice(file, start, endExclusive);
  let offset = start;
  const stream = new ReadableStream({
    pull(controller) {
      const next = Math.min(offset + MEDIA_CHUNK_BYTES, endExclusive);
      controller.enqueue(decodeSlice(file, offset, next));
      offset = next;
      if (offset === endExclusive) controller.close();
    }
  });
  // Cloudflare derives Content-Length for streamed responses from this stream.
  if (typeof FixedLengthStream === 'function') {
    const fixed = new FixedLengthStream(length);
    stream.pipeTo(fixed.writable).catch(() => {}); // Viewers can seek or close mid-response.
    return fixed.readable;
  }
  return stream;
}

export async function serveSite(request, env, ctx, lookup, simulationWorker) {
  const path = new URL(request.url).pathname;
  if (path.startsWith('/api/')) return simulationWorker.fetch(request, env, ctx);
  if (!['GET', 'HEAD'].includes(request.method)) {
    return new Response(null, {status:405, headers:{Allow:'GET, HEAD'}});
  }
  const file = await lookup(path === '/' ? '/index.html' : path);
  if (!file) return new Response('Not found', {status:404});
  const etag = '"' + file.hash + '"';
  const headers = new Headers({
    'Content-Type':file.type, 'Accept-Ranges':'bytes',
    'Cache-Control':'public, max-age=0, must-revalidate, no-transform', ETag:etag,
    'X-Content-Type-Options':'nosniff', 'Referrer-Policy':'no-referrer',
    'Permissions-Policy':'camera=(), geolocation=(), microphone=(self)',
    'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'"
  });
  const candidates = (request.headers.get('If-None-Match') || '').split(',').map(value => value.trim());
  if (candidates.some(tag => tag === '*' || tag === etag || tag === 'W/' + etag)) {
    return new Response(null, {status:304, headers});
  }
  headers.set('Content-Length', String(file.size));
  if (request.method === 'HEAD') return new Response(null, {headers});
  const range = request.headers.get('Range');
  const ifRange = request.headers.get('If-Range');
  const bytes = range && (!ifRange || ifRange === etag) ? requestedRange(range, file.size) : null;
  if (bytes?.unsatisfied) {
    headers.set('Content-Range', 'bytes */' + file.size);
    headers.set('Content-Length', '0');
    return new Response(null, {status:416, headers});
  }
  if (bytes) {
    headers.set('Content-Range', 'bytes ' + bytes.start + '-' + bytes.end + '/' + file.size);
    headers.set('Content-Length', String(bytes.end - bytes.start + 1));
    return new Response(assetBody(file, bytes.start, bytes.end + 1), {status:206, headers});
  }
  return new Response(assetBody(file, 0, file.size), {headers});
}
