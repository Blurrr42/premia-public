// node tools/make_video.js  -> assets/intro.mp4 (без текста и звука)
const { chromium } = require('playwright');
const { execSync } = require('child_process');
const fs = require('fs'), path = require('path');
(async () => {
  const out = path.resolve(__dirname, '../assets/intro.mp4');
  const tmp = fs.mkdtempSync('/tmp/frames-');
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 960, height: 540 } });
  await p.goto('file://' + path.resolve(__dirname, 'anim.html'));
  const FPS = 30, N = 9 * FPS;
  for (let i = 0; i < N; i++) {
    await p.evaluate((t) => window.frame(t), i / FPS);
    await p.locator('#c').screenshot({ path: `${tmp}/f${String(i).padStart(4, '0')}.png` });
  }
  await b.close();
  execSync(`ffmpeg -y -loglevel error -framerate ${FPS} -i ${tmp}/f%04d.png -c:v libx264 -preset veryfast -crf 23 -pix_fmt yuv420p -movflags +faststart -an ${out}`);
  fs.rmSync(tmp, { recursive: true });
  console.log('готово', out);
})();
