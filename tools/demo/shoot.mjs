// 实机演示：用 20 份演示样例在网页工作台逐流程跑一遍，截图 + 记录结果
// 依赖：本机 Edge（headless CDP）、http://127.0.0.1:8791 正在运行
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const EDGE = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const PORT = 9333;
const BASE = 'http://127.0.0.1:8791';
const HERE = process.cwd();
const RAW = path.join(HERE, 'shots_raw');
const RUN = '2026-11';
fs.mkdirSync(RAW, { recursive: true });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const prof = fs.mkdtempSync(path.join(os.tmpdir(), 'edge-demo-'));
const edge = spawn(EDGE, ['--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  '--remote-debugging-port=' + PORT, '--user-data-dir=' + prof, 'about:blank'], { stdio: 'ignore' });
let ws, mid = 0;
const pend = new Map();
function send(method, params = {}) {
  return new Promise((res, rej) => { const id = ++mid; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
}
async function evalJS(expr) {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error('JS错误: ' + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
  return r.result.value;
}
async function waitFor(expr, timeout = 30000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) {
    try { if (await evalJS(expr)) return true; } catch (e) { /* ignore */ }
    await sleep(200);
  }
  return false;
}

const manifest = { shots: {}, runs: {} };
function saveShot(name, rect) {
  return send('Page.captureScreenshot', { format: 'png' }).then((shot) => {
    fs.writeFileSync(path.join(RAW, name + '.png'), Buffer.from(shot.data, 'base64'));
    manifest.shots[name] = { rect };
  });
}
async function scrollToEl(sel, offset = 56) {
  await evalJS(`(function(){var e=document.querySelector(${JSON.stringify(sel)}); if(!e) return; window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - ${offset});})()`);
  await sleep(320);
}

const TASKS = [
  { id: '01_clean', page: 'flow-01-intake.html', preset: 'clean', fields: [[0, 'file', 'inbox/演示01_来料台账_乱表.csv'], [4, 'text', '开票日期,发票号码']], preview: '10_异常表' },
  { id: '02_bank', page: 'flow-02-bank.html', preset: 'bank', fields: [[0, 'file', 'inbox/演示02_银行流水_工行基本户_2026-11.csv']], preview: '23_银行流水分类' },
  { id: '03_invoice', page: 'flow-03-invoice.html', preset: 'invoice', fields: [[0, 'file', 'inbox/演示03_发票清单_2026-11.csv'], [1, 'text', '杭州澄川商贸有限公司'], [2, 'text', '2026-11'], [3, 'file', '']], preview: '13_发票台账' },
  { id: '03_flow', page: 'flow-03-invoice.html', preset: 'flow', fields: [[0, 'file', 'inbox/演示14_合同台账_2026-11.csv'], [1, 'file', 'inbox/演示16_发票台账_四流_2026-11.csv'], [2, 'file', 'inbox/演示15_付款流水_四流_2026-11.csv'], [3, 'file', 'inbox/演示17_凭证清单_四流_2026-11.csv']], preview: '35_四流合一' },
  { id: '04_trial', page: 'flow-04-voucher.html', preset: 'trial', fields: [[0, 'file', 'inbox/演示04_期初余额_2026-11.csv'], [1, 'file', 'inbox/演示05_记账凭证_2026-11_43张.csv']], preview: '06_科目余额表' },
  { id: '05_payroll', page: 'flow-05-payroll.html', preset: 'payroll', fields: [[0, 'file', 'inbox/演示06_工资表_2026-11.csv'], [1, 'file', 'inbox/演示07_社保缴费表_2026-11.csv'], [2, 'file', 'inbox/演示08_个税申报表_2026-11.csv'], [4, 'text', '0.262']], preview: '15_三表核对' },
  { id: '05_iit', page: 'flow-05-payroll.html', preset: 'iit', fields: [[0, 'file', 'inbox/演示09_个税累计_2026-11.csv'], [1, 'file', '']], preview: '38_个税预扣表' },
  { id: '06_checks', page: 'flow-06-report.html', preset: 'checks', fields: [[0, 'file', 'webout/2026-11/06_report/06_科目余额表.csv'], [1, 'file', 'inbox/演示10_利润表_2026-11.csv'], [2, 'file', 'inbox/演示11_资产负债表_2026-11.csv']] },
  { id: '06_closecheck', page: 'flow-06-report.html', preset: 'closecheck', fields: [[0, 'file', 'inbox/演示19_月结清单_2026-11.csv'], [1, 'file', 'inbox/演示20_月结完成记录_2026-11.csv'], [2, 'text', '2026-11']], preview: '27_月结看板' },
  { id: '07_vat', page: 'flow-07-tax.html', preset: 'vat', fields: [[0, 'file', 'inbox/演示03_发票清单_2026-11.csv'], [1, 'select', 'small'], [2, 'text', '0.01']], preview: '07_增值税测算' },
  { id: '07_cit', page: 'flow-07-tax.html', preset: 'cit', fields: [[0, 'file', 'inbox/演示10_利润表_2026-11.csv'], [1, 'text', '2026-11'], [2, 'num', '2400'], [3, 'num', '0'], [4, 'num', '41700'], [5, 'num', '0'], [6, 'num', '3000'], [7, 'num', '0'], [8, 'flag', true]] },
  { id: '08_analysis', page: 'flow-08-analysis.html', preset: 'analysis', fields: [[0, 'file', 'inbox/演示10_利润表_2026-11.csv'], [1, 'file', 'inbox/演示12_利润表_2026-10.csv'], [2, 'file', ''], [3, 'file', ''], [4, 'text', '2026-11']], preview: '16_老板摘要' },
  { id: '09_diag', page: 'flow-09-advisory.html', preset: 'diag-answers', fields: [[0, 'file', 'inbox/演示18_财务诊断答卷_2026-11.csv']], preview: '45_财务体系诊断报告' },
  { id: '10_deliver', page: 'flow-10-deliver.html', preset: 'deliver', fields: [[0, 'text', 'runs/2026-11_澄川商贸_合成样例'], [1, 'text', '杭州澄川商贸有限公司'], [2, 'text', '2026-11']] },
  { id: '10_manifest', page: 'flow-10-deliver.html', preset: 'manifest', fields: [[0, 'text', 'runs/2026-11_澄川商贸_合成样例']] },
  { id: '11_batch', page: 'flow-11-ops.html', preset: 'batch', fields: [] },
  { id: '11_queue', page: 'flow-11-ops.html', preset: 'queue', fields: [[0, 'text', 'runs/2026-11_澄川商贸_合成样例'], [1, 'text', '杭州澄川商贸有限公司'], [2, 'text', '2026-11']], preview: '32_协作队列' },
  { id: '11_faq', page: 'flow-11-ops.html', preset: 'faq', fields: [[0, 'text', '小规模纳税人月销售额多少可以免增值税'], [1, 'num', '3']] }
];

async function setField(i, kind, value) {
  const expr = `(function(){
    var i=${i}, kind=${JSON.stringify(kind)}, v=${JSON.stringify(value)};
    var row=document.querySelector('#form .frow[data-fi="'+i+'"]');
    if(!row) return 'no-row';
    if(kind==='file'||kind==='select'){
      var sel=row.querySelector('select[data-i="'+i+'"]'); if(!sel) return 'no-select';
      if(kind==='file'){
        var has=[].slice.call(sel.options).some(function(o){return o.value===v;});
        if(!has){ var o=document.createElement('option'); o.value=v; o.textContent=v; sel.appendChild(o); }
      }
      sel.value=v; sel.dispatchEvent(new Event('change',{bubbles:true}));
      return 'ok:'+sel.value;
    }
    if(kind==='text'||kind==='num'){
      var inp=row.querySelector('input[data-i="'+i+'"]'); if(!inp) return 'no-input';
      inp.value=v; inp.dispatchEvent(new Event('input',{bubbles:true}));
      return 'ok:'+inp.value;
    }
    if(kind==='flag'){
      var cb=row.querySelector('input[type=checkbox]'); if(!cb) return 'no-cb';
      cb.checked=!!v; cb.dispatchEvent(new Event('change',{bubbles:true}));
      return 'ok';
    }
    return 'unknown';
  })()`;
  return evalJS(expr);
}

async function runTask(t) {
  await send('Page.navigate', { url: BASE + '/' + t.page + '?preset=' + encodeURIComponent(t.preset) });
  await waitFor(`document.readyState==='complete' && document.querySelector('#form .frow')!==null && window.WB && WB.files && WB.files.inbox !== undefined`, 20000);
  await sleep(400);
  for (const [i, k, v] of t.fields) {
    const r = await setField(i, k, v);
    if (!String(r).startsWith('ok')) console.log('  [warn] field', i, k, '→', r);
  }
  await sleep(250);
  // 关掉首次引导条，截图更干净（引导本身是产品功能，另见说明）
  await evalJS(`(function(){var b=document.getElementById('coach-ok'); if(b) b.click();})()`);
  await sleep(150);

  // 运行台（表单已填）截图
  await scrollToEl('#console', 56);
  const rectC = await evalJS(`(function(){
    var c=document.getElementById('console').getBoundingClientRect();
    var o=document.querySelector('#console .outline').getBoundingClientRect();
    var bottom=Math.min(o.bottom+16, c.bottom, window.innerHeight-4);
    return {x:Math.max(c.left-2,0), y:Math.max(c.top-2,0), w:Math.min(c.width+4, window.innerWidth), h:Math.max(120,bottom-(c.top-2))};
  })()`);
  await saveShot(t.id + '__console', rectC);

  // 点运行
  await evalJS(`document.getElementById('btn-run').click()`);
  const ok = await waitFor(`!!document.querySelector('#result .statusbar')`, 45000);
  if (!ok) { console.log('  [ERR] no result:', t.id); return; }
  await sleep(600);

  // 结果截图
  await scrollToEl('#result', 56);
  const rectR = await evalJS(`(function(){
    var r=document.getElementById('result').getBoundingClientRect();
    var h=Math.min(r.height, 560);
    return {x:Math.max(r.left-2,0), y:Math.max(r.top-2,0), w:Math.min(r.width+4, window.innerWidth), h:h};
  })()`);
  await saveShot(t.id + '__result', rectR);

  // 结果摘要
  const summary = await evalJS(`(function(){
    var sb=document.querySelector('#result .statusbar');
    var badge=sb?sb.querySelector('.badge').textContent:'';
    var meta=sb?sb.querySelector('.m').textContent:'';
    var kpis=[].slice.call(document.querySelectorAll('#result .kpi')).map(function(k){return {k:k.querySelector('.k').textContent, v:k.querySelector('.v').textContent, bad:k.classList.contains('bad'), hl:k.classList.contains('hl')};});
    var checks=[].slice.call(document.querySelectorAll('#result .check')).map(function(c){return {ok:c.classList.contains('ok'), name:(c.querySelector('.nm')||{}).textContent||'', dt:(c.querySelector('.dt')||{}).textContent||''};});
    var msgboxes=[].slice.call(document.querySelectorAll('#result .msgbox')).map(function(m){return {h:(m.querySelector('.mb-h')||{}).textContent||'', n:m.querySelectorAll('.msg').length};});
    var files=[].slice.call(document.querySelectorAll('#result .art .nm')).map(function(x){return x.textContent;});
    var next=(document.querySelector('#result .nextstep')||{}).textContent||'';
    var cli='';
    [].slice.call(document.querySelectorAll('#result details.dt')).forEach(function(d){ var s=(d.querySelector('summary')||{}).textContent||''; if(s.indexOf('等价命令行')>=0 && d.querySelector('pre')) cli=d.querySelector('pre').textContent; });
    return {badge:badge, meta:meta, kpis:kpis, checks:checks, msgboxes:msgboxes, files:files, next:next, cli:cli, out:(document.getElementById('outdir')||{}).value||''};
  })()`);
  manifest.runs[t.id] = summary;

  // 产物预览
  if (t.preview) {
    const idx = await evalJS(`(function(){
      var arts=[].slice.call(document.querySelectorAll('#result .art'));
      for(var i=0;i<arts.length;i++){
        var nm=(arts[i].querySelector('.nm')||{}).textContent||'';
        if(nm.indexOf(${JSON.stringify(t.preview)})>=0){ var b=arts[i].querySelector('[data-pv]'); if(b) b.click(); return i; }
      }
      return -1;
    })()`);
    if (idx >= 0) {
      await waitFor(`!!document.querySelector('#preview .pv-head')`, 8000);
      await sleep(700);
      await scrollToEl('#preview', 56);
      const rectP = await evalJS(`(function(){
        var p=document.getElementById('preview').getBoundingClientRect();
        return {x:Math.max(p.left-2,0), y:Math.max(p.top-2,0), w:Math.min(p.width+4, window.innerWidth), h:Math.min(p.height, 520)};
      })()`);
      await saveShot(t.id + '__preview', rectP);
    } else { console.log('  [warn] preview not found:', t.id, t.preview); }
  }
  console.log('done', t.id, '|', summary.badge, '| checks', summary.checks.filter(c => c.ok).length + '/' + summary.checks.length, '| files', summary.files.length);
}

try {
  let ver;
  for (let i = 0; i < 40; i++) { try { ver = await (await fetch('http://127.0.0.1:' + PORT + '/json/version')).json(); break; } catch (e) { await sleep(250); } }
  if (!ver) throw new Error('Edge DevTools 未启动');
  const targets = await (await fetch('http://127.0.0.1:' + PORT + '/json')).json();
  const page = targets.find((t) => t.type === 'page');
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r) => ws.onopen = r);
  ws.onmessage = (m) => {
    const d = JSON.parse(m.data);
    if (d.id && pend.has(d.id)) { const { res, rej } = pend.get(d.id); pend.delete(d.id); d.error ? rej(new Error(d.error.message)) : res(d.result); }
  };
  await send('Page.enable'); await send('Runtime.enable');
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 960, deviceScaleFactor: 2, mobile: false });

  // 设定批次 = 2026-11
  await send('Page.navigate', { url: BASE + '/index.html' });
  await waitFor(`window.WB && typeof WB.setRun==='function' && document.readyState==='complete'`, 15000);
  await evalJS(`WB.setRun('${RUN}')`);
  await sleep(500);

  for (const t of TASKS) await runTask(t);

  // ---- 首页（全部跑完后）：总看板 + 我的工作台 ----
  await send('Page.navigate', { url: BASE + '/index.html?role=E' });
  await waitFor(`document.readyState==='complete' && document.querySelector('.batchboard')`, 15000);
  await sleep(900);
  await scrollToEl('#today', 40);
  const rectToday = await evalJS(`(function(){
    var t=document.getElementById('today').getBoundingClientRect();
    var m=document.getElementById('mydesk').getBoundingClientRect();
    return {x:Math.max(t.left-2,0), y:Math.max(t.top-2,0), w:Math.min(m.width,window.innerWidth), h:Math.min(m.bottom - t.top + 8, 900)};
  })()`);
  await saveShot('index__desk', rectToday);
  await scrollToEl('.batchboard', 70);
  const rectBoard = await evalJS(`(function(){
    var b=document.querySelector('.batchboard').getBoundingClientRect();
    return {x:Math.max(b.left-2,0), y:Math.max(b.top-2,0), w:Math.min(b.width+4, window.innerWidth), h:b.height+8};
  })()`);
  await saveShot('index__board', rectBoard);

  // ---- 交接单（以 03 发票页为例） ----
  await send('Page.navigate', { url: BASE + '/flow-03-invoice.html?preset=flow' });
  await waitFor(`document.readyState==='complete' && document.querySelector('#form .frow')!==null`, 15000);
  await sleep(600);
  await evalJS(`window.acctSheet && window.acctSheet.open()`);
  await sleep(500);
  const rectSheet = await evalJS(`(function(){
    var p=document.querySelector('#print-sheet .ps-page');
    if(!p) return null;
    var r=p.getBoundingClientRect();
    return {x:Math.max(r.left-2,0), y:Math.max(r.top-2,0), w:Math.min(r.width+4, window.innerWidth), h:Math.min(r.height, 960)};
  })()`);
  if (rectSheet) await saveShot('sheet__flow03', rectSheet);
  await evalJS(`window.acctSheet && window.acctSheet.close()`);

  fs.writeFileSync(path.join(HERE, 'shots_raw', 'manifest.json'), JSON.stringify(manifest, null, 1));
  console.log('ALL DONE; shots:', Object.keys(manifest.shots).length, 'runs:', Object.keys(manifest.runs).length);
} catch (e) {
  console.log('FATAL', e.stack || e.message);
  try { fs.writeFileSync(path.join(HERE, 'shots_raw', 'manifest.json'), JSON.stringify(manifest, null, 1)); } catch (e2) {}
} finally {
  try { ws && ws.close(); } catch (e) {}
  edge.kill();
  await sleep(400);
  try { fs.rmSync(prof, { recursive: true, force: true }); } catch (e) {}
  process.exit(0);
}
