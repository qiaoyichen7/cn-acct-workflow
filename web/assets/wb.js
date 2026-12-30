/* wb.js — 共享工具：接口、提示、格式化、文件、Markdown 轻渲染（无依赖） */
(function () {
  const WB = {};
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));

  WB.$ = $; WB.$$ = $$;
  WB.esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  WB.fmt = function (v) {
    if (v === null || v === undefined || v === '') return '—';
    if (typeof v === 'number') {
      if (!isFinite(v)) return String(v);
      if (Number.isInteger(v)) return v.toLocaleString('en-US');
      return v.toLocaleString('en-US', { maximumFractionDigits: 2 });
    }
    return String(v);
  };
  WB.size = (n) => (n < 1024 ? n + ' B' : n < 1048576 ? (n / 1024).toFixed(1) + ' KB' : (n / 1048576).toFixed(2) + ' MB');

  WB.toast = function (msg, kind) {
    let box = $('#toast');
    if (!box) { box = document.createElement('div'); box.id = 'toast'; document.body.appendChild(box); }
    const t = document.createElement('div');
    t.className = 't' + (kind ? ' ' + kind : '');
    t.textContent = msg;
    box.appendChild(t);
    setTimeout(() => { t.style.opacity = '0'; t.style.transition = 'opacity .25s'; setTimeout(() => t.remove(), 260); }, kind === 'err' ? 5200 : 2600);
  };

  WB.copy = async function (text, btn) {
    function legacy() {
      try {
        const ta = document.createElement('textarea');
        ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
        document.body.appendChild(ta); ta.select();
        const ok = document.execCommand('copy'); ta.remove(); return ok;
      } catch (e) { return false; }
    }
    let ok = false;
    try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); ok = true; } } catch (e) {}
    if (!ok) ok = legacy();
    if (ok) {
      if (btn) { const old = btn.textContent; btn.textContent = '✓ 已复制'; setTimeout(() => (btn.textContent = old), 1400); }
      WB.toast('已复制到剪贴板');
    } else { WB.toast('复制失败，请手动选中复制', 'err'); }
  };

  /* ---------- 接口 ---------- */
  WB.api = async function (path, opts) {
    const r = await fetch(path, opts || {});
    const ct = r.headers.get('content-type') || '';
    if (!r.ok) {
      let msg = 'HTTP ' + r.status;
      try { const j = await r.json(); msg = j.error || j.message || msg; } catch (e) {}
      throw new Error(msg);
    }
    return ct.includes('application/json') ? r.json() : r.text();
  };
  WB.post = (path, body) => WB.api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

  /* ---------- run 批次（跨页面共享） ---------- */
  const RUN_KEY = 'acct_web_run';
  WB.run = localStorage.getItem(RUN_KEY) || '2026-12';
  WB.setRun = function (v) {
    v = (v || '').trim() || '2026-12';
    WB.run = v; localStorage.setItem(RUN_KEY, v);
    window.dispatchEvent(new CustomEvent('wb:run', { detail: v }));
  };
  WB.sub = (s) => String(s == null ? '' : s).replace(/\{\{\s*run\s*\}\}/g, WB.run);

  /* ---------- 文件清单（带缓存） ---------- */
  WB.files = null;
  WB.loadFiles = async function (force) {
    if (WB.files && !force) return WB.files;
    try {
      WB.files = await WB.api('/api/files?run=' + encodeURIComponent(WB.run));
    } catch (e) {
      WB.files = { testdata: [], practice: [], inbox: [], runouts: [], refs: [], dirs: [] };
    }
    return WB.files;
  };

  /* ---------- 表格 ---------- */
  WB.table = function (header, rows, opts) {
    opts = opts || {};
    const max = opts.max || 300;
    const shown = rows.slice(0, max);
    let h = '<div class="tablewrap"><table class="tbl"><thead><tr>';
    header.forEach((c) => { h += '<th>' + WB.esc(c) + '</th>'; });
    h += '</tr></thead><tbody>';
    shown.forEach((r) => {
      h += '<tr>';
      r.forEach((c) => {
        const num = opts.num && (typeof c === 'number' || (typeof c === 'string' && /^-?[\d,]+(\.\d+)?%?$/.test(c.trim()) && c !== ''));
        h += '<td' + (num ? ' class="num"' : '') + '>' + WB.esc(c == null ? '' : c) + '</td>';
      });
      h += '</tr>';
    });
    h += '</tbody></table></div>';
    if (rows.length > max) h += '<div class="tcap">仅显示前 ' + max + ' 行，共 ' + rows.length + ' 行；完整数据请下载 CSV。</div>';
    return h;
  };

  /* ---------- 轻量 Markdown 渲染（标题/粗体/行内码/列表/表格/分隔线） ---------- */
  WB.md = function (text) {
    const lines = String(text || '').replace(/\r/g, '').split('\n');
    let out = '', inList = false, inTable = false, tbl = [];
    const inline = (s) => WB.esc(s)
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
      .replace(/\[([^\]]+)\]\(([^)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
    const flushList = () => { if (inList) { out += '</ul>'; inList = false; } };
    const flushTable = () => {
      if (!inTable) return;
      inTable = false;
      const rows = tbl.filter((r) => !/^\s*\|?[\s:|-]+\|?\s*$/.test(r));
      if (!rows.length) { tbl = []; return; }
      const cells = (r) => r.replace(/^\s*\|/, '').replace(/\|\s*$/, '').split('|').map((x) => x.trim());
      out += '<div class="tablewrap" style="margin:6px 0"><table class="tbl"><thead><tr>' + cells(rows[0]).map((c) => '<th>' + inline(c) + '</th>').join('') + '</tr></thead><tbody>';
      rows.slice(1).forEach((r) => { out += '<tr>' + cells(r).map((c) => '<td>' + inline(c) + '</td>').join('') + '</tr>'; });
      out += '</tbody></table></div>';
      tbl = [];
    };
    lines.forEach((ln) => {
      const t = ln.trim();
      if (/^\|.*\|/.test(t)) { flushList(); inTable = true; tbl.push(t); return; }
      flushTable();
      if (!t) { flushList(); return; }
      if (/^#{1,6}\s/.test(t)) {
        flushList();
        const lv = Math.min(4, t.match(/^#+/)[0].length);
        out += '<h' + (lv + 1) + ' style="margin:10px 0 5px;font-size:' + (19 - lv * 2) + 'px">' + inline(t.replace(/^#+\s*/, '')) + '</h' + (lv + 1) + '>';
      } else if (/^(-{3,}|\*{3,})$/.test(t)) { flushList(); out += '<div class="hr"></div>'; }
      else if (/^[-*]\s+/.test(t)) { if (!inList) { out += '<ul style="margin:4px 0 8px;padding-left:20px;color:var(--ink2);font-size:13.2px">'; inList = true; } out += '<li style="margin-bottom:3px">' + inline(t.replace(/^[-*]\s+/, '')) + '</li>'; }
      else if (/^\d+[.、]\s?/.test(t)) { flushList(); out += '<div style="margin:2px 0;font-size:13.2px;color:var(--ink2)">' + inline(t) + '</div>'; }
      else if (/^>\s?/.test(t)) { flushList(); out += '<div style="border-left:3px solid var(--brand-2);padding:2px 10px;color:var(--muted);margin:5px 0">' + inline(t.replace(/^>\s?/, '')) + '</div>'; }
      else { flushList(); out += '<p style="margin:4px 0;font-size:13.2px;color:var(--ink2)">' + inline(t) + '</p>'; }
    });
    flushList(); flushTable();
    return out;
  };

  /* ---------- 在线状态 & 离线横幅 ---------- */
  WB.health = null;
  WB.checkHealth = async function () {
    const dot = $('#srv-dot'), txt = $('#srv-txt');
    if (location.protocol === 'file:') {
      WB.offline('当前是**本地文件预览**（file://）。运行台需要启动本地服务：在 `accounting` 目录执行 `python acct_web.py`，然后打开 http://127.0.0.1:8765/ 。页面里的指引、步骤、清单都可正常查看，运行按钮暂不可用。');
      if (dot) { dot.className = 'dot off'; } if (txt) txt.textContent = '离线预览';
      return false;
    }
    try {
      const h = await WB.api('/api/health');
      WB.health = h;
      if (dot) dot.className = 'dot on';
      if (txt) txt.textContent = '引擎在线 · ' + (h.engine_ver || 'acct_core');
      return true;
    } catch (e) {
      WB.offline('**本地服务未连接**：请在 `accounting` 目录运行 `python acct_web.py`（或双击 `acct_web.bat`），再刷新页面。');
      if (dot) dot.className = 'dot off'; if (txt) txt.textContent = '服务未连接';
      return false;
    }
  };
  WB.offline = function (mdText) {
    if ($('#offline-banner')) return;
    const main = $('.main') || document.body;
    const d = document.createElement('div');
    d.id = 'offline-banner'; d.className = 'banner offline';
    d.innerHTML = '<span style="font-size:15px">⚠</span><div>' + WB.md(mdText) + '</div>';
    main.insertBefore(d, main.firstChild);
  };

  /* ---------- 我的岗位 / 侧栏进度 / 命令面板 ---------- */
  WB.role = '';
  try { WB.role = localStorage.getItem('acct_role') || ''; } catch (e) {}
  WB.setRole = function (code) {
    WB.role = code || '';
    try { localStorage.setItem('acct_role', WB.role); } catch (e) {}
    WB.paintRole();
    window.dispatchEvent(new CustomEvent('wb:role', { detail: WB.role }));
  };
  WB.paintRole = function () {
    const r = (window.ROLES || []).find((x) => x.code === WB.role);
    const mine = new Set(r ? r.flows : []);
    $$('#nav a[data-key]').forEach((a) => a.classList.toggle('mine', mine.has(a.dataset.key)));
    const sel = $('#role-sel');
    if (sel && sel.value !== WB.role) sel.value = WB.role;
  };
  WB.paintProgress = function () {
    $$('#nav a[data-key]').forEach((a) => {
      const el = $('.prg', a); if (!el) return;
      let s = null;
      try { s = JSON.parse(localStorage.getItem('acct_steps_' + a.dataset.key) || 'null'); } catch (e) {}
      if (!s || !s.total) { el.textContent = ''; el.className = 'prg'; return; }
      const n = (s.done || []).length;
      el.textContent = n >= s.total ? '✓' : n + '/' + s.total;
      el.className = 'prg' + (n >= s.total ? ' done' : (n ? ' some' : ''));
      el.title = s.total ? ('步骤已完成 ' + n + '/' + s.total) : '';
    });
  };

  WB.mountPalette = function () {
    if ($('#wb-palette')) return;
    /* v12：口语 → 规范词。员工不必记命令名，说“报税 / 发工资 / 对不上”也能搜到 */
    const SYN = {
      '报税': ['税', '申报', 'vat', 'cit', 'deadline'], '算税': ['税', 'vat', 'cit'], '交税': ['税', 'vat', 'cit'],
      '发工资': ['工资', 'payroll', 'iit'], '薪酬': ['工资', 'payroll'], '个税': ['iit', '工资'],
      '对不上': ['对账', '差异', 'recon'], '对账': ['recon', '核对'], '银行': ['bank', '流水', 'recon'],
      '没给票': ['intake', '缺口', '资料', '催'], '催票': ['intake', '缺口', '资料'], '收票': ['intake', '票据'],
      '结账': ['月结', 'close', '结转'], '月结': ['close', '结账', '关账'], '关账': ['close', '月结'],
      '老板要看': ['分析', 'analysis', '经营'], '经营': ['analysis', '分析'], '赚钱': ['利润', 'analysis', '分析'],
      '缺钱': ['现金流', 'cashflow', '缺口'], '资金': ['cashflow', 'fund', '现金'],
      '风险': ['screen', 'taxcheck', '风险'], '体检': ['taxcheck', 'checks', 'vital'], '合规': ['screen', 'ic', '合规'],
      '归档': ['archive', 'deliver'], '交付': ['deliver', 'archive'], '客户问': ['faq', '问询', 'queue'],
      '批量': ['batch', '多户'], '多户': ['batch', '批量'], '折旧': ['fixedasset', '固定资产'],
      '报销': ['expense', '费用'], '库存': ['inventory', '存货'], '盘点': ['inventory', '存货'],
      '账龄': ['aging', '应收', '逾期'], '催收': ['aging', '逾期', '应收'], '预算': ['budget', '超支'],
      '乱表': ['clean', '清洗'], '洗表': ['clean', '清洗'], '扫描件': ['ocr', '识别'], '数电票': ['einvoice', 'xml'],
      '待办': ['queue', '任务', '异常'], '异常': ['queue', '异常'], '规则': ['learn', '规则'],
    };
    const expand = (k) => SYN[k] || [k];
    const items = [];
    (window.FLOWS || []).forEach((f) => {
      items.push({ t: '流程 ' + f.no + ' · ' + f.short, s: '打开流程页', q: 'f' + f.no + ' ' + f.short + ' ' + f.key, go: () => { location.href = f.page; } });
      (f.presets || []).forEach((p) => {
        items.push({
          t: p.t, s: '流程 ' + f.no + ' ' + f.short + ' · ' + p.cmd, q: p.t + ' ' + p.id + ' ' + p.cmd + ' ' + f.no + ' ' + f.short + ' ' + (p.d || ''),
          go: () => {
            if (window.FLOW && window.FLOW.key === f.key && window.selectPreset) window.selectPreset(p.id);
            else location.href = f.page + '?preset=' + encodeURIComponent(p.id);
          }
        });
      });
    });
    const el = document.createElement('div');
    el.id = 'wb-palette'; el.className = 'palette'; el.setAttribute('hidden', '');
    el.innerHTML = '<div class="pal-box" role="dialog" aria-label="快速查找"><input id="pal-in" autocomplete="off" spellcheck="false" placeholder="搜流程 / 命令，也可以说口语：报税、发工资、对不上、客户没给票…"><div class="pal-list" id="pal-list"></div><div class="pal-foot"><span><kbd>↑</kbd><kbd>↓</kbd> 选择</span><span><kbd>Enter</kbd> 打开</span><span><kbd>Esc</kbd> 关闭</span><span class="pal-n" id="pal-n"></span></div></div>';
    document.body.appendChild(el);
    const inp = $('#pal-in', el), list = $('#pal-list', el), cnt = $('#pal-n', el);
    let cur = 0, shown = [];
    function paint() {
      const ks = inp.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
      shown = items.filter((it) => ks.every((k) => { const q = it.q.toLowerCase(); return expand(k).some((t) => q.indexOf(t.toLowerCase()) >= 0); })).slice(0, 40);
      if (cur >= shown.length) cur = Math.max(0, shown.length - 1);
      list.innerHTML = shown.map((it, i) => '<div class="pal-it' + (i === cur ? ' on' : '') + '" data-i="' + i + '"><b>' + WB.esc(it.t) + '</b><span>' + WB.esc(it.s) + '</span></div>').join('') || '<div class="pal-empty">没有匹配；换个词试试（如：发票、税、工资、交付）</div>';
      cnt.textContent = shown.length ? shown.length + ' 项' : '';
    }
    function close() { el.setAttribute('hidden', ''); }
    function open() {
      el.removeAttribute('hidden'); inp.value = ''; cur = 0; paint();
      setTimeout(() => inp.focus(), 0);
    }
    inp.addEventListener('input', () => { cur = 0; paint(); });
    inp.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown') { e.preventDefault(); cur = Math.min(shown.length - 1, cur + 1); paint(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); cur = Math.max(0, cur - 1); paint(); }
      else if (e.key === 'Enter') { e.preventDefault(); const it = shown[cur]; if (it) { close(); it.go(); } }
      else if (e.key === 'Escape') { close(); }
    });
    list.addEventListener('click', (e) => {
      const d = e.target.closest ? e.target.closest('.pal-it') : null;
      if (d) { const it = shown[+d.dataset.i]; if (it) { close(); it.go(); } }
    });
    el.addEventListener('click', (e) => { if (e.target === el) close(); });
    document.addEventListener('keydown', (e) => {
      const tag = (e.target && e.target.tagName) || '';
      const typing = /INPUT|TEXTAREA|SELECT/.test(tag) || (e.target && e.target.isContentEditable);
      if ((e.ctrlKey || e.metaKey) && (e.key === 'k' || e.key === 'K')) { e.preventDefault(); el.hasAttribute('hidden') ? open() : close(); }
      else if (e.key === '/' && !typing && el.hasAttribute('hidden')) { e.preventDefault(); open(); }
    });
  };

  /* ---------- 侧栏 ---------- */
  WB.mountNav = function () {
    if ($('#nav')) return;
    const cur = document.body.dataset.flow || '';
    const flows = window.FLOWS || [];
    let h = '<div class="brand"><div class="logo">禾</div><div><b>代账人机协同工作台</b><span>禾木 · WorkBuddy × acct_core</span></div></div>';
    h += '<div class="runbox"><label>本次作业批次（run）</label><input id="run-input" value="' + WB.esc(WB.run) + '" spellcheck="false" title="改这里，所有页面的产物目录与默认文件都会跟着变"></div>';
    h += '<div class="rolebox"><label>我的岗位</label><select id="role-sel"><option value="">— 不指定 —</option>';
    (window.ROLES || []).forEach(function (r) { h += '<option value="' + r.code + '">' + r.code + ' · ' + WB.esc(r.name) + '</option>'; });
    h += '</select></div>';
    h += '<nav class="nav" id="nav">';
    h += '<a href="index.html" class="' + (cur === '' ? 'active' : '') + '"><span class="no">00</span>总览 · 流程地图与分工</a>';
    h += '<div class="grp">代账主线</div>';
    flows.forEach((f) => {
      h += '<a href="' + f.page + '" data-key="' + f.key + '" class="' + (cur === f.key ? 'active' : '') + '"><span class="no">' + f.no + '</span>' + WB.esc(f.short) + '<span class="cnt">' + f.ncmd + '命令</span><span class="prg" data-prg="' + f.key + '"></span></a>';
    });
    h += '</nav>';
    h += '<button class="kbdbtn" id="btn-pal" type="button"><span>搜流程 / 命令</span><kbd>Ctrl K</kbd></button>';
    h += '<div class="status"><span class="dot" id="srv-dot"></span><span id="srv-txt">检查服务…</span></div>';
    const el = document.createElement('aside');
    el.className = 'side'; el.id = 'side'; el.innerHTML = h;
    const shell = $('.shell');
    if (shell) shell.insertBefore(el, shell.firstChild); else document.body.insertBefore(el, document.body.firstChild);
    if (cur === '') { const a = $('.nav a', el); if (a) a.classList.add('active'); }
    const inp = $('#run-input');
    inp.addEventListener('change', () => { WB.setRun(inp.value); WB.toast('批次已切到 ' + WB.run); });
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') inp.blur(); });
    const rsel = $('#role-sel');
    if (rsel) { rsel.value = WB.role; rsel.addEventListener('change', () => { WB.setRole(rsel.value); if (WB.role) WB.toast('我的岗位：' + WB.role + ' · 侧栏已高亮你负责的流程'); }); }
    const bpal = $('#btn-pal');
    if (bpal) bpal.addEventListener('click', () => { const ev = new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true }); document.dispatchEvent(ev); });
    WB.paintRole(); WB.paintProgress();
  };

  document.addEventListener('DOMContentLoaded', () => { WB.mountNav(); WB.mountPalette(); WB.checkHealth(); });
  window.WB = WB;
})();
