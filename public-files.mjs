import {createHash} from 'node:crypto';
import {readFile} from 'node:fs/promises';

// Keep private working data and all build inputs outside the published asset map.
export const publicFiles = {
  '/index.html': 'text/html; charset=utf-8',
  '/style.css': 'text/css; charset=utf-8',
  '/ui.js': 'text/javascript; charset=utf-8',
  '/worker.mjs': 'text/javascript; charset=utf-8',
  '/hero.webp': 'image/webp',
  '/intro.wav': 'audio/wav',
  '/media/ax-office-demo.mp4': 'video/mp4',
  '/media/poster.webp': 'image/webp',
  '/media/demo.ko.vtt': 'text/vtt; charset=utf-8'
};

export async function readPublicAsset(path) {
  const data = await readFile(new URL('.' + path, import.meta.url));
  return {
    type: publicFiles[path],
    size: data.byteLength,
    hash: createHash('sha256').update(data).digest('hex'),
    data: data.toString('base64')
  };
}
