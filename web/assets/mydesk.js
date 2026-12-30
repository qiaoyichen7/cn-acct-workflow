/* mydesk.js —— 首页「我的工作台」：岗位选择 + 本机步骤进度 + 最近运行 + 下一步建议
 * 数据源：window.FLOWS（流程与预设目录）、window.ROLES（岗位），以及 localStorage：
 *   acct_role            我选的岗位（A–H）
 *   acct_last_<flow>     该流程最近一次运行摘要（flow.js 写入）
 *   acct_steps_<flow>    {total, done:[索引]} 步骤勾选（flow.js 写入）
 *   acct_check_<flow>    验收清单勾选（flow.js 写入）
 * 全部只在本机浏览器，不上传、不同步；清空记录只清这些键，不动任何产物文件。
 */
(function () {
  var FLOWS = window.FLOWS || [], ROLES = window.ROLES || [];
  function q(s, r) { return (r || document).querySelector(s); }
  function esc(s) { return window.WB ? WB.esc(s) : String(s == null ? '' : s); }
  function roleOf(c) { for (var i = 0; i < ROLES.length; i++) if (ROLES[i].code === c) return ROLES[i]; return null; }
  function flowOf(k) { for (var i = 0; i < FLOWS.length; i++) if (FLOWS[i].key === k) return FLOWS[i]; return null; }
  function ls(k, d) { try { var v = localStorage.getItem(k); return v ? JSON.parse(v) : d; } catch (e) { return d; } }
  function stepOf(k) { var s = ls('acct_steps_' + k, null); return (s && s.total) ? s : { total: 0, done: [] }; }
  function checkN(k) { var o = ls('acct_check_' + k, {}) || {}, n = 0; for (var p in o) if (o[p]) n++; return n; }
  function fmt(ts) { return String(ts || '').slice(5, 16); }

  function status(k) {
    var r = ls('acct_last_' + k, null);
    if (!r) return { cls: 'none', label: '未运行', rec: null };
    if (!r.ok) return { cls: 'err', label: '上次有硬错误', rec: r };
    if ((r.nwarn || 0) + (r.nerr || 0) > 0) return { cls: 'warn', label: '通过 · 有提示', rec: r };
    return { cls: 'ok', label: '通过', rec: r };
  }

  function advice(st, sd, stt) {
    var r = st.rec;
    if (!r) return '还没跑过——进流程页先看「步骤」，再在运行台点一次默认示例。';
    if (st.cls === 'err') return '上次有硬错误' + (r.errs && r.errs[0] ? '（' + r.errs[0] + '）' : '') + '：回流程页逐条处理后重跑，别往下一步交。';
    if (st.cls === 'warn') return '上次通过但有 ' + ((r.nwarn || 0) + (r.nerr || 0)) + ' 条待复核：点开逐条定性，不是问题的写一句判断依据。';
    if (stt && sd < stt) return '上次运行通过，但步骤只打了 ' + sd + '/' + stt + ' 个勾：照步骤把没做的补上。';
    return '这一轮走完了：确认交接卡里的文件已给下一岗，再点验收清单收尾。';
  }

  function roleBtn(r) {
    var fs = r.flows.map(function (k) { var f = flowOf(k); return f ? f.no : k; }).join(' · ');
    return '<button class="rolebtn" data-code="' + r.code + '"><b>' + r.code + '</b><span>' + esc(r.name) + '</span><em>流程 ' + fs + '</em></button>';
  }

  function phaseInfo() {
    var d = new Date(), day = d.getDate();
    var md = (d.getMonth() + 1) + '-' + (day < 10 ? '0' + day : day);
    var phase, tip, keys, countTxt = '', urgent = false;
    if (day <= 15) {
      phase = '申报期（每月 1–15 日）'; tip = '先算税再复核：税费测算 → 报表复核 → 月结确认，申报前把税款明细发给客户确认。'; keys = ['tax', 'report', 'ops'];
      var left = 15 - day;
      countTxt = left === 0 ? '今天申报截止' : '距申报截止还有 ' + left + ' 天';
      urgent = left <= 3;
    } else if (day >= 29) {
      phase = '月末结账'; tip = '把存货盘点、折旧、计提、结转做完，再出三表；出表后跑一次 06 页的质检与勾稽。'; keys = ['voucher', 'report', 'ops'];
      var dim = new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate(), left2 = dim - day;
      countTxt = left2 === 0 ? '今天月末最后一天' : '距月末还有 ' + left2 + ' 天';
      urgent = left2 <= 1;
    } else {
      phase = '日常处理'; tip = '按户推进票据、流水、制单；有空的把上月的经营分析与复盘跑一遍。'; keys = ['intake', 'bank', 'voucher'];
    }
    return { md: md, phase: phase, tip: tip, keys: keys, countTxt: countTxt, urgent: urgent };
  }

  function renderToday() {
    var box = q('#today'); if (!box) return;
    var pi = phaseInfo();
    var code = (window.WB && WB.role) || '', r = roleOf(code);
    var show = (r && r.flows.length) ? r.flows : pi.keys;
    var h = '<div class="td-row"><span class="td-date">今天 ' + pi.md + '</span><span class="td-phase">' + esc(pi.phase) + '</span>' +
      (pi.countTxt ? '<span class="td-count' + (pi.urgent ? ' urgent' : '') + '">' + esc(pi.countTxt) + '</span>' : '') +
      '<span class="td-run">批次 ' + esc(WB.run) + '</span><span class="td-tip">' + esc(pi.tip) + '</span></div><div class="td-links">';
    show.forEach(function (k) {
      var f = flowOf(k); if (!f) return;
      var hot = pi.keys.indexOf(k) >= 0 && r;
      h += '<a class="td-link' + (hot ? ' hot' : '') + '" href="' + f.page + '"><span class="n">' + f.no + '</span>' + esc(f.short) + (hot ? '<em>这批先做</em>' : '') + '</a>';
    });
    if (r) h += '<span class="small muted">（只列你岗位负责的流程）</span>';
    h += '</div>';
    box.innerHTML = h;
  }

  /* v12：本批次进度板——一户（一个 run）走到哪了，一屏看完（对标易代账按户进度漏斗） */
  function batchBoard() {
    var done = 0, miss = [];
    var h = '<div class="batchboard"><div class="bb-h"><b>本批次进度</b><code>' + esc(WB.run) + '</code><span class="small muted">按本机运行记录统计；点格子进对应流程</span></div><div class="bb-row">';
    FLOWS.forEach(function (f) {
      var rec = ls('acct_last_' + f.key, null);
      var inRun = rec && rec.run === WB.run;
      var cls = 'none', mark = '·', tip = '本批次未运行';
      if (inRun) {
        done++;
        if (!rec.ok) { cls = 'err'; mark = '✗'; tip = '上次有硬错误'; }
        else if ((rec.nwarn || 0) + (rec.nerr || 0) > 0) { cls = 'warn'; mark = '!'; tip = '通过 · 有提示待复核'; }
        else { cls = 'ok'; mark = '✓'; tip = '通过'; }
      } else { miss.push(f.no + ' ' + f.short); }
      h += '<a class="bb-chip st-' + cls + '" href="' + f.page + (inRun && rec.pid ? '?preset=' + encodeURIComponent(rec.pid) : '') + '" title="' + esc(tip) + '"><span class="n">' + f.no + '</span>' + esc(f.short) + '<em>' + mark + '</em></a>';
    });
    h += '</div><div class="bb-sum">本批次已跑 <b>' + done + '/' + FLOWS.length + '</b>' +
      (miss.length ? ' · 还差：' + esc(miss.join('、')) : ' · 全部流程本批次都跑过了') + '</div></div>';
    return h;
  }

  /* v12：今日简报——一段话发给主管 / 工作群（对标金蝶每日月结简报） */
  function briefText() {
    var pi = phaseInfo(), code = (window.WB && WB.role) || '', r = roleOf(code);
    var L = [];
    L.push('【今日简报】' + new Date().toISOString().slice(0, 10) + ' · ' + pi.phase + (pi.countTxt ? '（' + pi.countTxt + '）' : ''));
    L.push('批次：' + WB.run + (r ? ' ｜ 岗位：' + r.code + ' ' + r.name : ''));
    var keys = (r && r.flows.length) ? r.flows : FLOWS.map(function (f) { return f.key; });
    var errs = [];
    keys.forEach(function (k) {
      var f = flowOf(k); if (!f) return;
      var st = status(k);
      var line = f.no + ' ' + f.short + '：' + st.label;
      if (st.rec) {
        var qn = 0;
        try {
          var Q = JSON.parse(localStorage.getItem('acct_qual_' + k) || '{}') || {};
          for (var p in Q) if (p.indexOf(st.rec.pid + '|') === 0 && Q[p]) qn++;
        } catch (e) {}
        var bad = (st.rec.nerr || 0) + (st.rec.nwarn || 0);
        if (bad) line += '（已定性 ' + qn + '/' + bad + '）';
        if (!st.rec.ok) errs.push(f.no + ' ' + f.short);
      }
      L.push(line);
    });
    L.push(errs.length ? '⚠ 待处理硬错误：' + errs.join('、') + '——处理完再往下交。' : '硬错误：无。');
    L.push('—— 由本机工作台自动汇总；数字以引擎产物为准，待持证人员复核。');
    return L.join('\n');
  }

  function render() {
    var box = q('#mydesk-body'); if (!box) return;
    var code = (window.WB && WB.role) || '', r = roleOf(code);
    var h = '<div class="rolebar"><span class="lbl">我的岗位</span><select id="mydesk-role"><option value="">— 选择你的岗位 —</option>';
    h += ROLES.map(function (x) { return '<option value="' + x.code + '"' + (x.code === code ? ' selected' : '') + '>' + x.code + ' · ' + esc(x.name) + '</option>'; }).join('');
    h += '</select><span class="small muted">选一次就记住；兼岗/换岗随时改。人少时可按下方「7 个人怎么分工」的并岗建议选主岗。</span>' +
      '<button class="tiny" id="btn-brief" style="margin-left:auto" title="把今天征期、批次进度、各流程状态与待处理错误整理成一段话，贴给主管或工作群">⧉ 复制今日简报</button></div>';
    h += batchBoard();

    if (!r) {
      h += '<div class="roles">' + ROLES.map(roleBtn).join('') + '</div>';
      h += '<div class="small muted" style="margin-top:8px">选中后：只列你负责的流程，显示步骤打了几个勾、验收勾了几条、上次跑到哪、接下来点哪。进度只存本机浏览器，换电脑不同步。</div>';
    } else {
      h += '<div class="mfgrid">';
      r.flows.forEach(function (k) {
        var f = flowOf(k); if (!f) return;
        var st = status(k), sp = stepOf(k), sd = (sp.done || []).length, stt = sp.total || 0, ck = checkN(k), last = st.rec;
        var pill = st.cls === 'ok' ? 'green' : st.cls === 'err' ? 'red' : st.cls === 'warn' ? 'amber' : 'gray';
        h += '<div class="mflow st-' + st.cls + '"><div class="mf-top"><span class="n">' + f.no + '</span><b>' + esc(f.short) + '</b><span class="pill ' + pill + '">' + st.label + '</span></div>';
        h += '<div class="mf-meta">步骤 ' + (stt ? sd + '/' + stt : '未勾') + ' · 验收已勾 ' + ck + ' 条</div>';
        h += '<div class="mf-last">' + (last ? '最近：' + esc(last.title || '') + '（' + esc(last.cmd || '') + '）· ' + esc(fmt(last.ts)) : '还没有运行记录') + '</div>';
        h += '<div class="mf-next">→ ' + esc(advice(st, sd, stt)) + '</div>';
        h += '<div class="mf-acts"><a class="btn primary sm" href="' + f.page + '">进入流程页</a>';
        if (last) h += ' <a class="btn ghost sm" href="' + f.page + '?preset=' + encodeURIComponent(last.pid || '') + '">回到上次入口「' + esc(last.title || last.cmd || '') + '」</a>';
        h += '</div></div>';
      });
      h += '</div>';
      var others = FLOWS.filter(function (f) { return r.flows.indexOf(f.key) < 0; });
      h += '<div class="small muted" style="margin-top:9px">不在你岗位、但会和你交接的流程：' + others.map(function (f) { return '<a href="' + f.page + '">' + f.no + ' ' + esc(f.short) + '</a>'; }).join(' · ') + '</div>';
    }

    var recs = [];
    FLOWS.forEach(function (f) { var x = ls('acct_last_' + f.key, null); if (x) { x._f = f; recs.push(x); } });
    recs.sort(function (a, b) { return String(b.ts || '').localeCompare(String(a.ts || '')); });
    if (recs.length) {
      h += '<div class="mylog"><div class="mylog-h"><b>本机最近运行</b><span class="muted small">只存这台电脑的浏览器</span><button class="tiny" id="btn-clear-log" title="只清浏览器记录，不动任何产物文件">清空本机记录</button></div>';
      h += '<div class="tablewrap"><table class="tbl"><thead><tr><th>时间</th><th>流程</th><th>入口 / 命令</th><th>结果</th></tr></thead><tbody>';
      recs.slice(0, 8).forEach(function (x) {
        var bad = (x.nwarn || 0) + (x.nerr || 0);
        var ok = x.ok ? '<span class="pill ' + (bad ? 'amber' : 'green') + '">' + (bad ? '通过 · 提示 ' + bad : '通过') + '</span>' : '<span class="pill red">硬错误</span>';
        h += '<tr><td class="small nowrap">' + esc(fmt(x.ts)) + '</td><td class="small">' + esc(x._f.no + ' ' + x._f.short) + '</td><td class="small"><a href="' + x._f.page + '?preset=' + encodeURIComponent(x.pid || '') + '">' + esc(x.title || '') + '</a> <code style="font-size:11.6px">' + esc(x.cmd || '') + '</code></td><td>' + ok + '</td></tr>';
      });
      h += '</tbody></table></div></div>';
    }
    box.innerHTML = h;

    Array.prototype.forEach.call(box.querySelectorAll('.rolebtn'), function (b) {
      b.addEventListener('click', function () { WB.setRole(b.dataset.code); });
    });
    var sel = q('#mydesk-role', box);
    if (sel) sel.addEventListener('change', function () { WB.setRole(sel.value); });
    var bb = q('#btn-brief', box);
    if (bb) bb.addEventListener('click', function (e) { WB.copy(briefText(), e.currentTarget); });
    var clr = q('#btn-clear-log', box);
    if (clr) clr.addEventListener('click', function () {
      if (!confirm('只清空这台电脑浏览器里的运行记录、步骤勾选和验收勾选（不动任何产物文件）。继续？')) return;
      FLOWS.forEach(function (f) {
        try {
          localStorage.removeItem('acct_last_' + f.key);
          localStorage.removeItem('acct_steps_' + f.key);
          localStorage.removeItem('acct_check_' + f.key);
          localStorage.removeItem('acct_qual_' + f.key);
          localStorage.removeItem('acct_hist_' + f.key);
          localStorage.removeItem('acct_coach_' + f.key);
        } catch (e) {}
      });
      if (WB.paintProgress) WB.paintProgress();
      render();
      WB.toast('本机记录已清空');
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    // 支持 ?role=A 直接以该岗位打开（方便主管给每个员工发一条带岗位的链接）
    var qr = '';
    try { qr = new URLSearchParams(location.search).get('role') || ''; } catch (e) {}
    if (qr && roleOf(qr) && WB.role !== qr) WB.setRole(qr);
    renderToday();
    render();
    window.addEventListener('wb:role', function () { renderToday(); render(); });
    window.addEventListener('wb:run', function () { renderToday(); render(); });
  });
})();
