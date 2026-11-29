const fs = require('node:fs/promises');
const path = require('node:path');
const {withStudio, freshCapture} = require('./local-studio.cjs');

withStudio(async (browser, url) => {
  await fs.mkdir(freshCapture, {recursive:true});
  const page = await browser.newPage({viewport:{width:1450,height:980}, deviceScaleFactor:1.25});
  await page.goto(url, {waitUntil:'networkidle'});
  await page.locator('.hero-image').waitFor();
  await page.screenshot({path:path.join(freshCapture, 'site-hero.jpg'), type:'jpeg', quality:94});
}).catch(error=>{console.error(error.message);process.exitCode=1;});
