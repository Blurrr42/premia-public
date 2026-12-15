const { chromium } = require('playwright'); const path = require('path');
(async () => { const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 640, height: 640 } });
  await p.goto('file://' + path.resolve(__dirname, 'avatar.html'));
  await p.locator('#s').screenshot({ path: path.resolve(__dirname, '../assets/avatar.png') }); await b.close(); console.log('ok'); })();
