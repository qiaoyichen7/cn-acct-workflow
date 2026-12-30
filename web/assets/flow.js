/* flow.js — 流程页运行台：表单 → 调用本地引擎 → 结果渲染（校验/异常/表格/产物/预览） */
(function () {
  const FLOW = window.FLOW;
  if (!FLOW) return;
  const $ = WB.$, $$ = WB.$$, esc = WB.esc;
  const state = {};      // presetId -> {i: value}
  let cur = 0;
  let lastRes = null;

  /* 异常逐条定性：按 预设|类型|序号 存本机；打印交接单与复制文本都会带上 */
  const qualKey = 'acct_qual_' + FLOW.key;
  let QUAL = {};
  try { QUAL = JSON.parse(localStorage.getItem(qualKey) || '{}') || {}; } catch (e) { QUAL = {}; }
  function qget(pid, kind, i) { return QUAL[pid + '|' + kind + '|' + i] || ''; }
  function qset(k, v) { if (v) QUAL[k] = v; else delete QUAL[k]; try { localStorage.setItem(qualKey, JSON.stringify(QUAL)); } catch (e) {} }
  function qCount(pid, kind, n) { let c = 0; for (let i = 0; i < n; i++) if (qget(pid, kind, i)) c++; return c; }
  const histKey = 'acct_hist_' + FLOW.key;
  function histGet() { try { return JSON.parse(localStorage.getItem(histKey) || '[]') || []; } catch (e) { return []; } }

  const PRESETS = FLOW.presets || [];
  const rnd = () => Math.random().toString(36).slice(2, 7);

  function preset() { return PRESETS[cur]; }
  function isArr(v) { return Array.isArray(v); }
  function defVal(f) {
    if (f.k === 'flag') return !!f.def;
    if (f.k === 'files') return (f.def || []).map(WB.sub);
    return WB.sub(f.def == null ? '' : String(f.def));
  }
  function getVal(f, i) {
    const s = state[preset().id];
    if (s && Object.prototype.hasOwnProperty.call(s, i)) return s[i];
    return defVal(f);
  }
  function setVal(i, v) { const p = preset(); (state[p.id] = state[p.id] || {})[i] = v; }

  /* ---------------- 文件选项 ---------------- */
  function optgroups(kind) {
    const F = WB.files || {};
    const groups = [];
    if (kind === 'dir') {
      groups.push(['产物 / 目录', F.dirs || []]);
      return groups;
    }
    groups.push(['本次批次产物（' + WB.run + '）', F.runouts || []]);
    groups.push(['testdata 夹具', F.testdata || []]);
    groups.push(['练习包 practice-2026-11', F.practice || []]);
    groups.push(['参考解 / 演示产物', F.refs || []]);
    groups.push(['inbox 客户来料', F.inbox || []]);
    if (kind === 'file-or-dir') groups.push(['目录（可整目录读取）', F.dirs || []]);
    return groups.filter((g) => g[1].length);
  }
  function pathValue(o) { return typeof o === 'string' ? o : (o.path || o.value || ''); }
  function pathLabel(o) { return typeof o === 'string' ? o : (o.label || o.path || ''); }
  function fillSelect(sel, kind, value) {
    let h = '<option value="">— 选择文件 —</option>';
    let found = false;
    optgroups(kind).forEach((g) => {
      h += '<optgroup label="' + esc(g[0]) + '">';
      g[1].forEach((o) => {
        const p = pathValue(o);
        if (p === value) found = true;
        h += '<option value="' + esc(p) + '"' + (p === value ? ' selected' : '') + '>' + esc(pathLabel(o)) + '</option>';
      });
      h += '</optgroup>';
    });
    if (value && !found) h += '<optgroup label="当前值"><option value="' + esc(value) + '" selected>' + esc(value) + '</option></optgroup>';
    sel.innerHTML = h;
  }

  /* ---------------- 表单 ---------------- */
  function paintForm(keep) {
    const p = preset();
    const form = $('#form');
    form.innerHTML = '';
    (p.fields || []).forEach((f, i) => {
      const row = document.createElement('div');
      row.className = 'frow' + (f.k === 'files' || f.hint && f.k === 'flag' ? ' wide' : '') + (f.k === 'flag' ? ' wide' : '');
      if (f.k === 'flag') row.className = 'frow wide';
      row.dataset.fi = i;
      const v = getVal(f, i);
      let lab = '<label>' + esc(f.label) + (f.flag ? ' <span class="flag">' + esc(f.flag) + '</span>' : '') + (f.req ? ' <span class="req">必填</span>' : '') + '</label>';
      if (f.k === 'flag') {
        row.innerHTML = '<div class="flagrow"><label class="switch"><input type="checkbox" data-i="' + i + '"' + (v ? ' checked' : '') + '><span>' + esc(f.label) + (f.flag ? ' <span class="flag">' + esc(f.flag) + '</span>' : '') + '</span></label>' + (f.hint ? '<span class="hint">' + esc(f.hint) + '</span>' : '') + '</div>';
        row.querySelector('input').addEventListener('change', (e) => setVal(i, e.target.checked));
        form.appendChild(row); return;
      }
      let ctl = '';
      if (f.k === 'file') {
        const id = 'sel_' + i + '_' + rnd();
        ctl = '<div class="filepick"><select id="' + id + '" data-i="' + i + '"></select><button type="button" class="uploadbtn" data-up="' + i + '" title="上传本机文件到 inbox/">上传…</button></div>';
        row.innerHTML = lab + ctl + (f.hint ? '<div class="hint">' + esc(f.hint) + '</div>' : '');
        const sel = row.querySelector('select');
        fillSelect(sel, f.k, v);
        sel.addEventListener('change', () => setVal(i, sel.value));
        row.querySelector('.uploadbtn').addEventListener('click', () => pickUpload((path) => { setVal(i, path); sel.value = path; }));
      } else if (f.k === 'files') {
        ctl = '<div class="filepick"><select data-add="' + i + '"></select><button type="button" class="uploadbtn" data-addbtn="' + i + '">＋ 加入</button></div><div class="chips2" data-chips="' + i + '"></div>';
        row.innerHTML = lab + ctl + (f.hint ? '<div class="hint">' + esc(f.hint) + '</div>' : '');
        const sel = row.querySelector('select');
        fillSelect(sel, 'file', '');
        const chips = row.querySelector('[data-chips]');
        const renderChips = () => {
          const arr = getVal(f, i) || [];
          chips.innerHTML = arr.map((p, k) => '<span class="fchip">' + esc(p) + '<button type="button" data-rm="' + k + '" title="移除">×</button></span>').join('') || '<span class="hint">尚未加入任何文件</span>';
          $$('[data-rm]', chips).forEach((b) => b.addEventListener('click', () => { const a = (getVal(f, i) || []).slice(); a.splice(+b.dataset.rm, 1); setVal(i, a); renderChips(); }));
        };
        renderChips();
        row.querySelector('[data-addbtn]').addEventListener('click', () => {
          if (!sel.value) return;
          const a = (getVal(f, i) || []).slice();
          if (!a.includes(sel.value)) a.push(sel.value);
          setVal(i, a); sel.value = ''; renderChips();
        });
      } else if (f.k === 'select') {
        const opts = (f.opts || []).map((o) => '<option value="' + esc(o[0]) + '"' + (String(v) === String(o[0]) ? ' selected' : '') + '>' + esc(o[1]) + '</option>').join('');
        row.innerHTML = lab + '<select data-i="' + i + '">' + opts + '</select>' + (f.hint ? '<div class="hint">' + esc(f.hint) + '</div>' : '');
        row.querySelector('select').addEventListener('change', (e) => setVal(i, e.target.value));
      } else {
        const type = f.k === 'num' ? 'number' : 'text';
        const ph = f.ph || (f.k === 'num' ? '数字' : (f.flag && f.flag.indexOf('--out') === 0 ? 'webout/' + WB.run + '/…' : ''));
        row.innerHTML = lab + '<input type="' + type + '" data-i="' + i + '" value="' + esc(v) + '" placeholder="' + esc(ph) + '" spellcheck="false">' + (f.hint ? '<div class="hint">' + esc(f.hint) + '</div>' : '');
        row.querySelector('input').addEventListener('input', (e) => setVal(i, e.target.value));
      }
      form.appendChild(row);
    });
  }

  function pickUpload(onDone) {
    const inp = document.createElement('input');
    inp.type = 'file';
    inp.onchange = async () => {
      const file = inp.files && inp.files[0];
      if (!file) return;
      try {
        const r = await fetch('/api/upload?name=' + encodeURIComponent(file.name) + '&run=' + encodeURIComponent(WB.run), { method: 'POST', body: file });
        const j = await r.json();
        if (!r.ok) throw new Error(j.error || '上传失败');
        await WB.loadFiles(true);
        WB.toast('已上传到 ' + j.path);
        onDone(j.path);
      } catch (e) { WB.toast(e.message || '上传失败', 'err'); }
    };
    inp.click();
  }

  /* ---------------- 参数拼装 ---------------- */
  function buildArgv(p) {
    const argv = [];
    (p.fields || []).forEach((f, i) => {
      let v = getVal(f, i);
      if (f.k === 'flag') { if (v) argv.push(f.flag); return; }
      if (f.k === 'files') { const arr = (v || []).map((x) => String(x).trim()).filter(Boolean); if (f.flag && arr.length) argv.push(f.flag); arr.forEach((x) => argv.push(x)); return; }
      if (v === null || v === undefined) return;
      let s = String(v).trim();
      if (s === '') return;
      if (f.k === 'num' && isNaN(Number(s))) { WB.toast('「' + f.label + '」需要填数字', 'err'); s = '0'; }
      if (f.flag) argv.push(f.flag);
      argv.push(s);
    });
    return argv;
  }
  function cmdline(p, out) {
    const E = (WB.health && WB.health.engine_rel) || '~/.workbuddy/skills/cn-acct-workflow/scripts/acct_core.py';
    const argv = buildArgv(p);
    const parts = [p.cmd].concat(argv.map((a) => (/[\s"'&|<>]/.test(a) ? '"' + a + '"' : a)));
    if (out) parts.push('--out', out);
    return 'python "' + E + '" ' + parts.join(' ');
  }
  function agentPrompt(p, out) {
    const argv = buildArgv(p);
    return [
      '请按 cn-acct 工作流执行【流程 ' + FLOW.no + ' · ' + FLOW.title + '】中的「' + p.t + '」。',
      '命令：python "' + ((WB.health && WB.health.engine_rel) || '~/.workbuddy/skills/cn-acct-workflow/scripts/acct_core.py') + '" ' + [p.cmd].concat(argv).join(' ') + (out ? ' --out "' + out + '"' : ''),
      '产物目录：' + (out || '（不落文件，只看返回 JSON）'),
      '要求：',
      '1) 先看 checks 是否全过；有 errors 就停下来逐条列出并告诉我怎么改源数据，不要往下走；',
      '2) warnings/异常逐条列出，带原始行号，不合并、不猜测；',
      '3) 不要修改任何原始文件；不要替我签字、申报、付款、过账；',
      '4) 结果附上关键数字，并标“待持证人员复核”。'
    ].join('\n');
  }

  /* ---------------- 结果渲染 ---------------- */
  const KPI_SKIP = new Set(['cmd', 'ok', 'checks', 'errors', 'warnings', 'rows', 'columns']);
  const BAD_RE = /(alert|high|overdue|gap|missing|conflict|abnormal|error|fail|deficit|breach|unmatched)/i;
  const HL_RE = /(revenue|net_profit|profit|closing|total|completeness|overall|score|coverage|pass_rate|ebitda|balance)/i;

  const KPI_LABEL = {
    period: '期间', revenue: '营业收入', net_profit: '净利润', gross_rate: '毛利率 %', net_rate: '净利率 %',
    roe: 'ROE %', ebitda: 'EBITDA', ebit: 'EBIT', rows: '记录数', rows_in: '输入行数', rows_ok: '标准行数',
    rows_abnormal: '异常行数', items: '项目数', total: '合计', alert: '预警', watch: '关注', assessed: '已评估',
    na: '未评估', flags: '提示数', closing: '期末现金', opening: '期初现金', gap_total: '缺口合计', gaps: '缺口月数',
    months: '月数', conflicts: '冲突数', conflict_count: '冲突数', risk_count: '风险数', high: '高风险数',
    staff: '人数', completeness: '完整率 %', required: '必交', required_received: '必交已收', missing: '缺口',
    received: '已收', count: '条数', indicators: '指标数', abnormal: '异常指标', standard: '标准', actual: '实际',
    diff: '差异', selected: '抽中', mandatory: '必抽', total_std: '标准合计', total_act: '实际合计',
    total_diff: '总差异', cert_no: '凭证号', overdue_count: '超支项', revenue_budget: '预算收入', revenue_actual: '实际收入',
    overall: '总分', answered: '已答题', weak: '短板题', search_order: '订单数', vouchers: '凭证数', contracts: '合同数',
    employees: '员工数', assets: '资产数', overdue: '逾期', summary: '摘要', checked: '已核对', linked: '可关联',
    files: '文件数', tasks: '任务数', open: '未关闭', high_open: '高风险未关',
    vat_estimate: '估算增值税', cit_estimate: '估算所得税', payable: '应纳税额', credit: '留抵/多缴'
  };
  function kpiLabel(k) {
    if (KPI_LABEL[k]) return KPI_LABEL[k];
    if (k.indexOf('issue_counts.') === 0) return '异常·' + k.slice(13);
    if (k.indexOf('totals.') === 0) {
      const tm = { amount: '金额', tax: '税额', total: '价税合计', diff: '差异' };
      const s = k.slice(7);
      return '合计·' + (tm[s] || s);
    }
    if (k.indexOf('kpis.') === 0) return '指标·' + k.slice(5);
    if (k.indexOf('summary.') === 0) return '汇总·' + k.slice(8);
    return k;
  }
  function kpiChips(d) {
    const chips = [];
    const push = (k, v) => {
      if (chips.length >= 18) return;
      let cls = '';
      if (typeof v === 'number' && BAD_RE.test(k) && v > 0) cls = 'bad';
      else if (HL_RE.test(k)) cls = 'hl';
      chips.push('<div class="kpi ' + cls + '"><span class="k">' + esc(kpiLabel(k)) + '</span><span class="v">' + esc(WB.fmt(v)) + '</span></div>');
    };
    Object.entries(d).forEach(([k, v]) => {
      if (KPI_SKIP.has(k)) return;
      if (typeof v === 'number') push(k, v);
      else if (typeof v === 'string' && v.length <= 18 && !/[\/\\]/.test(v)) push(k, v);
      else if (v && typeof v === 'object' && !Array.isArray(v)) {
        let n = 0;
        Object.entries(v).forEach(([k2, v2]) => {
          if (n >= 6) return;
          if (typeof v2 === 'number') { push(k + '.' + k2, v2); n++; }
          else if (typeof v2 === 'string' && v2.length <= 16 && !/[\/\\]/.test(v2)) { push(k + '.' + k2, v2); n++; }
        });
      }
    });
    return chips.length ? '<div class="kpis">' + chips.join('') + '</div>' : '';
  }

  function issue(o) {
    if (o === null || typeof o !== 'object') return { code: '', text: String(o), meta: '' };
    const known = ['code', 'err', 'kind', 'type', 'id', 'msg', 'message', 'detail', 'desc', 'item', 'reason'];
    const code = o.code || o.err || o.kind || o.type || o.id || '';
    const text = o.msg || o.message || o.detail || o.desc || o.item || o.reason || '';
    const meta = Object.entries(o).filter(([k, v]) => !known.includes(k) && v !== '' && v !== null && v !== undefined && typeof v !== 'object')
      .map(([k, v]) => k + ' ' + v).join(' · ');
    return { code: String(code), text: text ? String(text) : JSON.stringify(o), meta };
  }
  function msgbox(list, kind, title, pid) {
    if (!list || !list.length) return '';
    let h = '<div class="msgbox ' + kind + '"><div class="mb-h">' + title + ' <span class="cnt">' + list.length + ' 条</span><span class="qhint">每条后面写一句定性，会进交接单</span></div><div class="mb-b">';
    list.forEach((o, i) => {
      const x = issue(o);
      const k = pid + '|' + kind + '|' + i;
      h += '<div class="msg"><div class="msgrow">' + (x.code ? '<span class="cd">' + esc(x.code) + '</span>' : '') + '<span>' + esc(x.text) + '</span>' + (x.meta ? '<span class="meta">' + esc(x.meta) + '</span>' : '') + '</div>' +
        '<div class="qbtns"><button type="button" data-qp="是问题，需改源数据：" title="点一下帮你起头，后面必须写清改哪里">是问题</button><button type="button" data-qp="不是问题，依据：" title="点一下帮你起头，后面必须写判断依据">不是问题</button><button type="button" data-qp="待客户补件，已发问询：" title="资料不齐时选这个，并把问询发给客户">待补件</button></div>' +
        '<input class="qual" data-qk="' + esc(k) + '" value="' + esc(qget(pid, kind, i)) + '" placeholder="人工定性：是问题 / 不是问题（写一句依据）" spellcheck="false"></div>';
    });
    h += '</div></div>';
    return h;
  }

  function jsonTables(d) {
    let h = '';
    let first = true;
    Object.entries(d).forEach(([k, v]) => {
      if (!Array.isArray(v) || !v.length) return;
      if (v.every((x) => Array.isArray(x))) {
        const ncol = Math.max.apply(null, v.map((r) => r.length));
        const head = []; for (let i = 0; i < ncol; i++) head.push('第 ' + (i + 1) + ' 列');
        const rows = v.slice(0, 50).map((r) => r.map((c) => (typeof c === 'object' && c !== null ? JSON.stringify(c) : c)));
        h += '<details class="dt"' + (first && v.length <= 10 ? ' open' : '') + '><summary>结果表 <code>' + esc(k) + '</code><span class="cnt">' + v.length + ' 行 × ' + ncol + ' 列（完整表头看下方产物 CSV）</span></summary><div class="inner">' + WB.table(head, rows, { max: 50 }) + '</div></details>';
        first = false;
      } else if (v.every((x) => x && typeof x === 'object' && !Array.isArray(x))) {
        const keys = [];
        v.forEach((x) => Object.keys(x).forEach((kk) => { if (!keys.includes(kk)) keys.push(kk); }));
        const rows = v.slice(0, 50).map((x) => keys.map((kk) => (x[kk] && typeof x[kk] === 'object' ? JSON.stringify(x[kk]) : x[kk])));
        h += '<details class="dt"' + (first && v.length <= 10 ? ' open' : '') + '><summary>结果表 <code>' + esc(k) + '</code><span class="cnt">' + v.length + ' 行</span></summary><div class="inner">' + WB.table(keys, rows, { max: 50 }) + '</div></details>';
        first = false;
      }
    });
    return h;
  }

  function issueText(p, res) {
    const d = res.data || {}, errs = d.errors || [], warns = d.warnings || [];
    const L = [];
    L.push('【' + FLOW.title + ' · 批次 ' + WB.run + '】' + p.t + '（' + p.cmd + '）');
    L.push('结果：' + (res.rc === 0 && d.ok !== false ? '通过' : '未通过') + ' · 错误 ' + errs.length + ' 条 · 提示 ' + warns.length + ' 条');
    let n = 0;
    errs.forEach((o, i) => { const x = issue(o); n++; L.push(n + '. [错误] ' + (x.code ? x.code + ' ' : '') + x.text + (x.meta ? '（' + x.meta + '）' : '')); const q = qget(p.id, 'err', i); if (q) L.push('   人工定性：' + q); });
    warns.forEach((o, i) => { const x = issue(o); n++; L.push(n + '. [提示] ' + (x.code ? x.code + ' ' : '') + x.text + (x.meta ? '（' + x.meta + '）' : '')); const q = qget(p.id, 'warn', i); if (q) L.push('   人工定性：' + q); });
    L.push('—— 由 acct_core.py 生成，未做人工修改；请逐条定性后回复处理结论。');
    return L.join('\n');
  }

  function renderResult(res, p) {
    lastRes = res;
    const d = res.data || {};
    const errs = d.errors || [], warns = d.warnings || [];
    const _nt = errs.length + warns.length;
    const el = $('#result');
    let cls, badge;
    if (res.rc !== 0 || d.ok === false) { cls = 'err'; badge = '未通过 · 有硬错误'; }
    else if (warns.length) { cls = 'warn'; badge = '通过 · 有待复核提示'; }
    else { cls = 'ok'; badge = '通过'; }
    const checks = d.checks || [];
    const pass = checks.filter((c) => c.ok).length;
    let h = '';
    h += '<div class="statusbar ' + cls + '"><span class="badge">' + badge + '</span>' +
      '<span class="m">退出码 ' + res.rc + ' · ' + Number(res.elapsed || 0).toFixed(2) + 's' + (checks.length ? ' · 校验 ' + pass + '/' + checks.length : '') + (errs.length ? ' · 错误 ' + errs.length : '') + (warns.length ? ' · 提示 ' + warns.length : '') + (res.out ? ' · → ' + esc(res.out) : '') + '</span></div>';

    if (cls === 'err') {
      const e0 = errs.length ? issue(errs[0]).text : (d.raw || d.stderr || '引擎没有返回结构化结果，请看下方原始输出');
      h += '<div class="nextstep" style="background:#fff4f2;border-color:var(--red-b);color:#7a1a12"><b>先停一下：</b>有硬错误（' + esc(String(e0).slice(0, 160)) + '）。按下面「错误」逐条处理，改源文件后重跑；<b>不要带着硬错误进入下一步</b>。</div>';
    } else if (warns.length || errs.length) {
      h += '<div class="nextstep" style="background:#fffaf0;border-color:var(--amber-b);color:#6d3f04"><b>逐条过一遍：</b>错误 ' + errs.length + ' 条、提示 ' + warns.length + ' 条。不是问题的写一句判断依据进处理日志；确定是问题的改源数据重跑。' + (p.next ? ' 都没问题后：' + esc(p.next) : '') + '</div>';
    } else {
      h += '<div class="nextstep"><b>下一步：</b>' + esc(p.next || '把产物交给下一个流程。') + '</div>';
    }

    h += kpiChips(d);
    if (checks.length) {
      h += '<div class="checks">';
      checks.forEach((c) => { h += '<div class="check ' + (c.ok ? 'ok' : 'bad') + '"><span class="ic">' + (c.ok ? '✓' : '✗') + '</span><span class="nm">' + esc(c.name || c.check || '') + '</span>' + (c.detail ? '<span class="dt">' + esc(c.detail) + '</span>' : '') + '</div>'; });
      h += '</div>';
    }
    if (errs.length || warns.length) {
      h += '<div class="qlbar" style="margin:10px 0 2px"><button class="tiny" id="btn-cp-issues" title="把错误与提示（含你写的定性）整理成一段话，直接贴给客户或主管">⧉ 复制异常清单（发客户 / 主管）</button><span class="qcount" id="qual-n">已定性 ' + (qCount(p.id, 'err', errs.length) + qCount(p.id, 'warn', warns.length)) + '/' + _nt + '</span><span class="small muted">定性只存本机，写进交接单与复制内容</span></div>';
    }
    h += msgbox(errs, 'err', '错误（硬错误 / 必须处理）', p.id);
    h += msgbox(warns, 'warn', '提示（待人工复核，不一定是错）', p.id);
    h += jsonTables(d);

    if (res.files && res.files.length) {
      h += '<div class="tcap" style="margin-top:4px">产物文件（' + res.files.length + ' 个）· 点击预览，或下载原名文件</div><div class="artlist">';
      res.files.forEach((f, i) => {
        h += '<div class="art"><span class="nm">' + esc(f.name) + '</span><span class="sz">' + WB.size(f.size) + '</span><span class="acts">' +
          '<button class="tiny" data-pv="' + i + '">预览</button>' +
          (/\.html?$/i.test(f.name) ? '<button class="tiny" data-open="' + i + '">新窗口打开</button>' : '') +
          '<button class="tiny" data-dl="' + i + '">下载</button></span></div>';
      });
      h += '</div><div class="preview" id="preview"></div>';
    }

    h += '<details class="dt" style="margin-top:10px"><summary>原始返回 JSON<span class="cnt">' + (JSON.stringify(d).length) + ' 字符</span></summary><div class="inner"><pre class="code">' + esc(JSON.stringify(d, null, 2)) + '</pre></div></details>';
    h += '<details class="dt"><summary>等价命令行（可复制给 Agent 或终端）<span class="cnt">' + esc(p.cmd) + '</span></summary><div class="inner"><pre class="code">' + esc(cmdline(p, res.out)) + '</pre></div></details>';
    if (res.stderr) h += '<details class="dt"><summary>stderr<span class="cnt">' + res.stderr.length + ' 字符</span></summary><div class="inner"><pre class="code">' + esc(res.stderr) + '</pre></div></details>';
    el.innerHTML = h;
    const cpb = $('#btn-cp-issues', el);
    if (cpb) cpb.addEventListener('click', (e) => WB.copy(issueText(p, res), e.currentTarget));
    $$('.qual', el).forEach((inp) => inp.addEventListener('input', () => {
      qset(inp.dataset.qk, inp.value.trim());
      const qn = $('#qual-n', el);
      if (qn) qn.textContent = '已定性 ' + (qCount(p.id, 'err', errs.length) + qCount(p.id, 'warn', warns.length)) + '/' + _nt;
    }));
    /* v12：定性快捷短语——只帮你起头，依据仍要自己写 */
    $$('.qbtns button', el).forEach((b) => b.addEventListener('click', () => {
      const inp = b.closest('.msg').querySelector('.qual');
      if (!inp) return;
      inp.value = b.dataset.qp;
      inp.focus();
      inp.dispatchEvent(new Event('input'));
    }));

    if (res.files) {
      $$('[data-pv]', el).forEach((b) => b.addEventListener('click', () => previewFile(res.files[+b.dataset.pv], $('#preview'))));
      $$('[data-dl]', el).forEach((b) => b.addEventListener('click', () => { window.location.href = '/api/file?download=1&path=' + encodeURIComponent(res.files[+b.dataset.dl].path); }));
      $$('[data-open]', el).forEach((b) => b.addEventListener('click', () => window.open('/api/file?raw=1&path=' + encodeURIComponent(res.files[+b.dataset.open].path), '_blank')));
    }
    el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }

  async function previewFile(f, box) {
    if (!box) return;
    box.innerHTML = '<div class="pv-head"><b>' + esc(f.name) + '</b><span class="muted">读取中…</span></div>';
    try {
      const r = await WB.api('/api/file?path=' + encodeURIComponent(f.path));
      let h = '<div class="pv-head"><b>' + esc(f.name) + '</b><span class="muted">' + WB.size(f.size) + '</span><span style="margin-left:auto"><button class="tiny" onclick="window.location.href=\'/api/file?download=1&path=' + encodeURIComponent(f.path) + '\'">下载</button></span></div>';
      if (r.kind === 'csv') {
        h += WB.table(r.header, r.rows, { max: 200 });
        if (r.total > r.rows.length) h += '<div class="tcap">表中 ' + r.total + ' 行，此处显示前 ' + r.rows.length + ' 行。</div>';
      } else if (r.kind === 'json') {
        h += '<pre class="code">' + esc(r.text) + '</pre>';
      } else if (r.kind === 'text') {
        h += (/\.(md|markdown)$/i.test(f.name)) ? '<div style="background:#fff;border:1px solid var(--line);border-radius:9px;padding:10px 14px">' + WB.md(r.text) + '</div>'
          : '<pre class="code">' + esc(r.text) + '</pre>';
        if (r.truncated) h += '<div class="tcap">文本较长，仅显示前 200KB；完整内容请下载。</div>';
      } else {
        h += '<div class="empty">该文件为二进制/非文本（' + esc(r.size ? WB.size(r.size) : '') + '），请下载后用本机程序打开。</div>';
      }
      box.innerHTML = h;
    } catch (e) { box.innerHTML = '<div class="empty">预览失败：' + esc(e.message) + '</div>'; }
  }

  /* ---------------- 交接单（打印 / 存 PDF） ---------------- */
  const REC_KEY = 'acct_last_' + FLOW.key;
  let sheetKeep = false;
  function recGet() { try { return JSON.parse(localStorage.getItem(REC_KEY) || 'null'); } catch (e) { return null; } }
  function tsNow() { const d = new Date(), p = (n) => String(n).padStart(2, '0'); return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes()); }
  function saveRun(res, p) {
    const d = res.data || {};
    const checks = d.checks || [];
    const rec = {
      ts: res.ts || tsNow(), pid: p.id, title: p.t, cmd: p.cmd, rc: res.rc,
      ok: res.rc === 0 && d.ok !== false, out: res.out || '', elapsed: Number(res.elapsed || 0),
      ncheck: checks.length, npass: checks.filter((c) => c.ok).length,
      bad: checks.filter((c) => !c.ok).map((c) => (c.name || c.check || '') + (c.detail ? '：' + c.detail : '')).slice(0, 8),
      nerr: (d.errors || []).length, nwarn: (d.warnings || []).length,
      errs: (d.errors || []).slice(0, 8).map((o) => { const x = issue(o); return (x.code ? x.code + ' ' : '') + x.text; }),
      warns: (d.warnings || []).slice(0, 8).map((o) => { const x = issue(o); return (x.code ? x.code + ' ' : '') + x.text; }),
      files: (res.files || []).map((f) => f.name).slice(0, 40), nfiles: (res.files || []).length,
      run: WB.run
    };
    try { localStorage.setItem(REC_KEY, JSON.stringify(rec)); } catch (e) {}
    try {
      const hs = histGet();
      hs.unshift(Object.assign({}, rec, { fields: JSON.parse(JSON.stringify(state[p.id] || {})) }));
      localStorage.setItem(histKey, JSON.stringify(hs.slice(0, 5)));
    } catch (e) {}
    renderHist();
  }
  function renderHist() {
    const box = $('#hist'); if (!box) return;
    const hs = histGet();
    if (!hs.length) { box.innerHTML = ''; return; }
    let h = '<div class="hist-h"><b>本页最近 5 次运行</b><span class="small muted">只存这台电脑的浏览器；点「回填参数」把那次填的值恢复回来再跑</span></div><div class="tablewrap"><table class="tbl"><thead><tr><th>时间</th><th>入口</th><th>结果</th><th>错误/提示</th><th>产物目录</th><th></th></tr></thead><tbody>';
    hs.forEach((r, i) => {
      const bad = (r.nerr || 0) + (r.nwarn || 0);
      const ok = r.ok ? '<span class="pill ' + (bad ? 'amber' : 'green') + '">' + (bad ? '通过·提示 ' + bad : '通过') + '</span>' : '<span class="pill red">硬错误</span>';
      h += '<tr><td class="small nowrap">' + esc(String(r.ts || '').slice(5, 16)) + '</td><td class="small">' + esc(r.title || '') + ' <code style="font-size:11.4px">' + esc(r.cmd || '') + '</code></td><td>' + ok + '</td><td class="small">' + (r.nerr || 0) + ' / ' + (r.nwarn || 0) + '</td><td class="small"><code style="font-size:11.4px">' + esc(r.out || '—') + '</code></td><td><button class="tiny" data-hist="' + i + '">回填参数</button></td></tr>';
    });
    h += '</tbody></table></div>';
    box.innerHTML = h;
    $$('[data-hist]', box).forEach((b) => b.addEventListener('click', () => {
      const r = hs[+b.dataset.hist]; if (!r) return;
      const idx = PRESETS.findIndex((x) => x.id === r.pid);
      if (idx < 0) { WB.toast('该入口已不在本页预设里', 'err'); return; }
      state[r.pid] = JSON.parse(JSON.stringify(r.fields || {}));
      cur = idx; paintTabs(); paintPreset();
      $('#console').scrollIntoView({ behavior: 'smooth', block: 'start' });
      WB.toast('已回填参数并切到「' + r.title + '」');
    }));
  }
  function sheetHTML() {
    const f = FLOW, rec = recGet();
    const boxes = Array.from(document.querySelectorAll('.checklist input'));
    const list = f.checklist || [];
    const chkTotal = boxes.length || list.length;
    const done = boxes.filter((c) => c.checked).length;
    const statusOf = (r) => r.ok ? (r.nerr || r.nwarn ? '通过 · 有待复核提示' : '通过') : '未通过 · 有硬错误';
    let h = '<div class="ps-bar"><b>交接单预览 · A4</b><span class="sp"></span>' +
      '<button class="btn primary sm" onclick="window.acctSheet && window.acctSheet.print()">🖨 打印 / 存 PDF</button>' +
      '<button class="btn ghost sm" onclick="window.acctSheet && window.acctSheet.close()">关闭</button></div><div class="ps-page">';
    h += '<div class="ps-h"><div><div class="ps-t">代账流程交接单</div><div class="ps-sub">流程 ' + esc(f.no) + ' · ' + esc(f.title) + '</div></div>' +
      '<div class="ps-hr"><div><span>批次</span><b>' + esc(WB.run) + '</b></div><div><span>打印时间</span><b>' + esc(tsNow()) + '</b></div></div></div>';
    h += '<table class="ps-grid"><tr><th>负责岗位</th><td>' + esc(f.role + ' ' + f.role_name) + '</td><th>八阶段</th><td>' + esc(f.stage) + '</td></tr>' +
      '<tr><th>上游</th><td>' + esc(f.upstream) + '</td><th>下游</th><td>' + esc(f.downstream) + '</td></tr></table>';

    h += '<h4>一、最近一次运行 <span>' + (rec ? '' : '本机没有本页的运行记录') + '</span></h4>';
    if (rec) {
      h += '<table class="ps-grid ps-run"><tr><th>状态</th><td colspan="3"><b class="' + (rec.ok ? 'ps-ok' : 'ps-bad') + '">' + esc(statusOf(rec)) + '</b></td></tr>' +
        '<tr><th>预设 / 命令</th><td>' + esc(rec.title) + '（<code>' + esc(rec.cmd) + '</code>）</td><th>运行时间</th><td>' + esc(rec.ts) + '</td></tr>' +
        '<tr><th>校验</th><td>' + (rec.ncheck ? rec.npass + '/' + rec.ncheck + ' 通过' : '—') + '</td><th>错误 / 提示</th><td>' + rec.nerr + ' / ' + rec.nwarn + '</td></tr>' +
        '<tr><th>产物目录</th><td colspan="3">' + (rec.out ? '<code>' + esc(rec.out) + '</code>' : '—（本命令只返回 JSON，不落文件）') + '</td></tr></table>';
      if (rec.bad && rec.bad.length) h += '<div class="ps-li"><b>未通过的校验</b><ul>' + rec.bad.map((t) => '<li>' + esc(t) + '</li>').join('') + '</ul></div>';
      const qtag = (pid, kind, i) => { const v = qget(pid, kind, i); return v ? '<span class="ps-q">人工定性：' + esc(v) + '</span>' : ''; };
      if (rec.errs && rec.errs.length) h += '<div class="ps-li bad"><b>错误（必须处理，不许带着进入下一步）</b><ul>' + rec.errs.map((t, i) => '<li>' + esc(t) + qtag(rec.pid, 'err', i) + '</li>').join('') + (rec.nerr > rec.errs.length ? '<li>… 另有 ' + (rec.nerr - rec.errs.length) + ' 条，见产物文件</li>' : '') + '</ul></div>';
      if (rec.warns && rec.warns.length) h += '<div class="ps-li warn"><b>提示（待持证人员复核）</b><ul>' + rec.warns.map((t, i) => '<li>' + esc(t) + qtag(rec.pid, 'warn', i) + '</li>').join('') + (rec.nwarn > rec.warns.length ? '<li>… 另有 ' + (rec.nwarn - rec.warns.length) + ' 条，见产物文件</li>' : '') + '</ul></div>';
      if (rec.files && rec.files.length) h += '<div class="ps-li"><b>产物文件（' + rec.nfiles + ' 个）</b><div class="ps-files">' + rec.files.map((n) => '<code>' + esc(n) + '</code>').join('') + '</div></div>';
    } else {
      h += '<p class="ps-empty">本页尚未运行。请先在运行台选预设并点「运行并生成产物」，再回来打交接单；若只是补签历史工作，请在「备注」里写清数据来源。</p>';
    }

    h += '<h4>二、验收清单 <span>已勾 ' + done + '/' + chkTotal + '</span></h4><ul class="ps-chk">';
    list.forEach((c, i) => { const on = boxes[i] && boxes[i].checked; h += '<li class="' + (on ? 'on' : '') + '"><i>' + (on ? '☑' : '☐') + '</i>' + esc(c) + '</li>'; });
    h += '</ul>';

    const ho = f.handoff || {};
    h += '<h4>三、交接：交给谁、交什么</h4>';
    if (ho.to_no || ho.to_title) h += '<p class="ps-next">下一流程 → 流程 ' + esc(ho.to_no || '') + ' · ' + esc(ho.to_title || '') + '</p>';
    if (ho.text) h += '<p>' + esc(ho.text) + '</p>';
    if (ho.files && ho.files.length) h += '<div class="ps-files">' + ho.files.map((x) => '<code>' + esc(x) + '</code>').join('') + '</div>';

    h += '<h4>四、签字</h4><table class="ps-sign"><tr><th>经办人</th><td></td><th>复核人</th><td></td><th>日期</th><td></td></tr>' +
      '<tr><th>备注</th><td colspan="5"></td></tr></table>';
    h += '<div class="ps-foot">代账人机协同工作台 · 数字由本机 acct_core.py 计算 · 未通过检查不得进入下一步 · 黄色提示须在交付时注明「待持证人员复核」</div>';
    return h + '</div>';
  }
  function openSheet() {
    let box = document.getElementById('print-sheet');
    if (!box) { box = document.createElement('div'); box.id = 'print-sheet'; document.body.appendChild(box); }
    box.innerHTML = sheetHTML();
    document.body.classList.add('printing');
    window.scrollTo(0, 0);
    return box;
  }
  function closeSheet() { document.body.classList.remove('printing'); const b = document.getElementById('print-sheet'); if (b && b.parentNode) b.parentNode.removeChild(b); }
  function printSheet() { openSheet(); setTimeout(() => window.print(), 80); }
  window.acctSheet = { open: openSheet, close: closeSheet, print: printSheet };
  window.addEventListener('afterprint', () => { if (!sheetKeep) closeSheet(); });

  /* ---------------- v12：上游硬错误提醒 / 交接消息 / 首次引导 ---------------- */
  function lsGet(k) { try { return JSON.parse(localStorage.getItem(k) || 'null'); } catch (e) { return null; } }
  function gateHint() {
    const old = $('#gatewarn'); if (old) old.remove();
    const uk = FLOW.upstream_key; if (!uk) return;
    const rec = lsGet('acct_last_' + uk);
    if (!rec || rec.run !== WB.run || rec.ok) return;
    const up = (window.FLOWS || []).find((f) => f.key === uk);
    const e0 = (rec.errs && rec.errs[0]) || '有硬错误';
    const d = document.createElement('div');
    d.id = 'gatewarn'; d.className = 'gatewarn';
    d.innerHTML = '<span class="gw-ic">⚠</span><div><b>上游提醒：</b>流程 ' + esc(up ? up.no : '') + ' ' + esc(up ? up.short : uk) +
      ' 在本批次（' + esc(WB.run) + '）的上次运行<b>有硬错误</b>（' + esc(String(e0).slice(0, 90)) + '）。建议先回上游处理再跑本页；是否继续由你判断，不要带着硬错误往下交。' +
      (up ? ' <a href="' + up.page + '?preset=' + encodeURIComponent(rec.pid || '') + '">去上游处理 →</a>' : '') + '</div>';
    const c = $('#console');
    if (c) c.parentNode.insertBefore(d, c);
  }
  function handMsg() {
    const rec = recGet(), ho = FLOW.handoff || {};
    const L = [];
    L.push('【交接消息】流程 ' + FLOW.no + ' · ' + FLOW.title + (ho.to_no ? ' → 流程 ' + ho.to_no + ' · ' + ho.to_title : ''));
    L.push('批次：' + WB.run + ' ｜ 时间：' + tsNow());
    if (rec) {
      const st = rec.ok ? ((rec.nerr || rec.nwarn) ? '通过 · 提示 ' + ((rec.nerr || 0) + (rec.nwarn || 0)) + ' 条' : '通过') : '未通过 · 有硬错误';
      const qn = qCount(rec.pid, 'err', rec.nerr || 0) + qCount(rec.pid, 'warn', rec.nwarn || 0);
      L.push('本页状态：' + st + ((rec.nerr || rec.nwarn) ? '（已定性 ' + qn + '/' + ((rec.nerr || 0) + (rec.nwarn || 0)) + '）' : '') + ' ｜ 入口：' + rec.title);
      L.push('产物目录：' + (rec.out || '（本命令只返回 JSON）'));
      if (rec.files && rec.files.length) L.push('关键产物：' + rec.files.slice(0, 6).join('、') + (rec.nfiles > 6 ? ' 等 ' + rec.nfiles + ' 个' : ''));
      if (!rec.ok) L.push('⚠ 有硬错误未处理，请先不要进入下一步。');
    } else {
      L.push('本页状态：尚未运行（先跑一次再交接；补签历史工作请写明数据来源）');
    }
    if (ho.text) L.push('交接说明：' + ho.text);
    L.push('—— 数字由本机 acct_core.py 计算，未做人工修改；待持证人员复核。');
    return L.join('\n');
  }
  function coachHint() {
    const key = 'acct_coach_' + FLOW.key;
    let seen = false; try { seen = !!localStorage.getItem(key); } catch (e) {}
    if (seen || recGet() || histGet().length) return;
    const c = $('#console'); if (!c || $('#coach')) return;
    const d = document.createElement('div');
    d.id = 'coach'; d.className = 'coach';
    d.innerHTML = '<b>第一次用本页？</b>① 点「↺ 用示例数据」→ ② 点「▶ 运行并生成产物」→ ③ 看绿色校验条和异常表长什么样。示例数据随便跑，不会动你自己的文件；换成客户数据用输入框旁的「上传…」。' +
      '<button type="button" class="tiny" id="coach-ok">知道了，不再提示</button>';
    c.insertBefore(d, c.firstChild);
    $('#coach-ok').addEventListener('click', () => { try { localStorage.setItem(key, '1'); } catch (e) {} d.remove(); });
  }

  /* ---------------- 运行 ---------------- */
  async function run() {
    const p = preset();
    const btn = $('#btn-run');
    if (location.protocol === 'file:') { WB.toast('离线预览模式：请先运行 python acct_web.py', 'err'); return; }
    const out = p.out ? ($('#outdir').value || '').trim() : '';
    const missing = (p.fields || []).filter((f, i) => f.req && !(f.k === 'flag' ? getVal(f, i) : String(getVal(f, i) || '').trim()));
    if (missing.length) {
      (p.fields || []).forEach((f, i) => {
        const r = document.querySelector('#form .frow[data-fi="' + i + '"]');
        if (r) r.classList.toggle('miss', missing.indexOf(f) >= 0);
      });
      const first = document.querySelector('#form .frow.miss');
      if (first) first.scrollIntoView({ behavior: 'smooth', block: 'center' });
      WB.toast('请先填写：' + missing.map((f) => f.label).join('、'), 'err');
      return;
    }
    btn.disabled = true; btn.innerHTML = '<span class="spin"></span> 运行中…';
    try {
      const res = await WB.post('/api/run', { cmd: p.cmd, argv: buildArgv(p), out: out, title: p.t, flow: FLOW.key, run: WB.run });
      renderResult(res, p);
      saveRun(res, p);
      if (out) { WB.loadFiles(true).then(() => { paintForm(); }); }
    } catch (e) {
      $('#result').innerHTML = '<div class="statusbar err"><span class="badge">调用失败</span><span class="m">' + esc(e.message) + '</span></div>';
    } finally { btn.disabled = false; btn.innerHTML = '▶ 运行并生成产物'; }
  }

  /* ---------------- 初始化 ---------------- */
  function paintTabs() {
    $('#tabs').innerHTML = PRESETS.map((p, i) => '<button class="tab' + (i === cur ? ' on' : '') + '" data-i="' + i + '" title="' + esc(p.d) + '">' + esc(p.t) + '<span class="tag">' + esc(p.cmd) + '</span></button>').join('');
    $$('#tabs .tab').forEach((b) => b.addEventListener('click', () => { cur = +b.dataset.i; paintTabs(); paintPreset(); }));
  }
  function paintPreset() {
    const p = preset();
    $('#cdesc').innerHTML = '<b>' + esc(p.t) + '</b>：' + esc(p.d) + (p.note ? '<span class="note">' + esc(p.note) + '</span>' : '');
    paintForm();
    const outInp = $('#outdir');
    if (p.out) { outInp.value = 'webout/' + WB.run + '/' + p.out; outInp.disabled = false; outInp.title = '产物写到这里（相对 accounting 目录）'; }
    else { outInp.value = '（本命令只返回 JSON，不落文件）'; outInp.disabled = true; }
    $('#result').innerHTML = '';
    $('#console').dataset.preset = p.id;
    try { localStorage.setItem('acct_preset_' + FLOW.key, p.id); } catch (e) {}
  }

  function initSteps() {
    const key = 'acct_steps_' + FLOW.key;
    const boxes = $$('.stepck input');
    let st = { total: boxes.length, done: [] };
    try { const s = JSON.parse(localStorage.getItem(key) || 'null'); if (s && s.done) st.done = s.done.map(Number); } catch (e) {}
    function paint() {
      const n = boxes.filter((c) => c.checked).length;
      const sn = $('#sn-prog'); if (sn) sn.textContent = n + '/' + boxes.length;
      boxes.forEach((c) => { const w = c.closest ? c.closest('.step') : null; if (w) w.classList.toggle('done', c.checked); });
      if (WB.paintProgress) WB.paintProgress();
    }
    boxes.forEach((c) => {
      const i = +c.dataset.step;
      c.checked = st.done.indexOf(i) >= 0;
      c.addEventListener('change', () => {
        let d = st.done.filter((x) => x !== i);
        if (c.checked) d.push(i);
        st.done = d; st.total = boxes.length;
        try { localStorage.setItem(key, JSON.stringify(st)); } catch (e) {}
        paint();
      });
    });
    paint();
  }

  function initChecklist() {
    const key = 'acct_check_' + FLOW.key;
    let st = {};
    try { st = JSON.parse(localStorage.getItem(key) || '{}') || {}; } catch (e) {}
    const boxes = $$('.checklist input');
    function upd() {
      let n = 0; boxes.forEach((c) => { if (c.checked) n++; });
      const el = $('#chk-n'); if (el) el.textContent = n + '/' + boxes.length;
    }
    boxes.forEach((c) => {
      c.checked = !!st[c.dataset.i];
      c.addEventListener('change', () => { st[c.dataset.i] = c.checked; try { localStorage.setItem(key, JSON.stringify(st)); } catch (e) {} upd(); });
    });
    upd();
  }

  function initChips() {
    $$('.cmdchip[data-preset]').forEach((b) => {
      b.addEventListener('click', () => { if (window.selectPreset) window.selectPreset(b.dataset.preset); });
    });
  }

  function initSubnav() {
    const nav = $('#subnav'); if (!nav) return;
    const links = $$('a', nav).filter((a) => (a.getAttribute('href') || '').charAt(0) === '#');
    const secs = links.map((a) => document.getElementById(a.getAttribute('href').slice(1))).filter(Boolean);
    if (!secs.length) return;
    function mark() {
      const y = window.scrollY + 80;
      let idx = 0;
      secs.forEach((el, i) => { if (el.getBoundingClientRect().top + window.scrollY <= y) idx = i; });
      links.forEach((a, i) => a.classList.toggle('on', i === idx));
    }
    window.addEventListener('scroll', mark, { passive: true });
    mark();
  }

  async function init() {
    const q = new URLSearchParams(location.search);
    let pid = q.get('preset');
    if (!pid) { try { pid = localStorage.getItem('acct_preset_' + FLOW.key); } catch (e) {} }
    if (pid) { const i = PRESETS.findIndex((p) => p.id === pid); if (i >= 0) cur = i; }
    paintTabs();
    paintPreset();
    initSteps(); initChecklist(); initChips(); initSubnav();
    gateHint(); coachHint();
    const hs0 = $('#btn-sheet');
    if (hs0 && !$('#btn-handmsg')) {
      const b = document.createElement('button');
      b.className = 'btn ghost sm'; b.id = 'btn-handmsg';
      b.title = '把本页状态、产物目录与交接说明整理成一段话，直接贴到微信群给下一岗';
      b.textContent = '⧉ 复制交接消息（发微信群）';
      hs0.parentNode.insertBefore(b, hs0.nextSibling);
      b.addEventListener('click', (e) => WB.copy(handMsg(), e.currentTarget));
    }
    if (!$('#hist') && $('#result')) {
      const hb = document.createElement('div'); hb.id = 'hist'; hb.className = 'hist';
      $('#result').parentNode.appendChild(hb);
    }
    renderHist();
    const _fm = $('#form');
    if (_fm) { const clr = (e) => { const r = e.target.closest && e.target.closest('.frow'); if (r) r.classList.remove('miss'); }; _fm.addEventListener('input', clr); _fm.addEventListener('change', clr); }
    if (location.protocol === 'file:') { $('#btn-run').disabled = true; }
    await WB.loadFiles();
    paintForm();
    if (q.get('autorun') === '1' && location.protocol !== 'file:') { await run(); }
    if (q.get('sheet') === '1') { sheetKeep = true; openSheet(); }
  }

  window.selectPreset = function (id) {
    const i = PRESETS.findIndex((p) => p.id === id);
    if (i < 0) return;
    cur = i; paintTabs(); paintPreset();
    const c = $('#console'); if (c) c.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  document.addEventListener('DOMContentLoaded', () => {
    if (!$('#console')) return;
    $('#btn-run').addEventListener('click', run);
    $('#btn-reset').addEventListener('click', () => { delete state[preset().id]; paintPreset(); WB.toast('已恢复示例数据'); });
    $('#btn-agent').addEventListener('click', (e) => { const p = preset(); const out = p.out ? ($('#outdir').value || '').trim() : ''; WB.copy(agentPrompt(p, out), e.currentTarget); });
    const bs = $('#btn-sheet');
    if (bs) bs.addEventListener('click', () => { sheetKeep = false; openSheet(); });
    const od = $('#outdir');
    od.addEventListener('change', () => { if (preset().out) od.dataset.touched = '1'; });
    document.addEventListener('keydown', (e) => { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !$('#btn-run').disabled) run(); });
    window.addEventListener('wb:run', async () => { WB.files = null; await WB.loadFiles(); paintPreset(); gateHint(); });
    init();
  });
})();
