#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_web.py —— 从 web_spec.py 生成 web/ 的静态页面（1 个总览 + 11 个流程）。

    python build_web.py

页面是纯静态 HTML + CSS + 原生 JS，不依赖任何 CDN；交互（运行台）由 acct_web.py 提供接口。
"""
import html
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import web_spec as S  # noqa: E402

WEB = HERE / "web"
esc = html.escape

WHO_CLASS = {"人": "human", "Agent": "ai", "人机": "both", "Agent → 人": "both", "停": "stop"}
WHO_LABEL = {"人": "人做", "Agent": "Agent 做", "人机": "人机一起", "Agent → 人": "Agent 先出、人定稿", "停": "停手叫人"}
GRP_COLOR = {
    "A": ("#e6f4f1", "#0b6f63"), "B": ("#eaf1fb", "#1c4f9c"), "C": ("#f0ebfb", "#5b3ba8"),
    "D": ("#fdf3e3", "#a35b06"), "E": ("#fdecea", "#b42318"), "F": ("#e7f5ee", "#146c43"), "G": ("#eef2f4", "#4c5f6c"),
}


def page_of(f):
    return "flow-%s-%s.html" % (f["no"], f["key"])


def nav_data():
    return [{"key": f["key"], "no": f["no"], "short": f["short"], "page": page_of(f),
             "ncmd": len({p["cmd"] for p in f["presets"]}),
             "presets": [{"id": p["id"], "t": p["t"], "cmd": p["cmd"], "d": p.get("d", "")} for p in f["presets"]]} for f in S.FLOWS]


def roles_data():
    return [{"code": r["code"], "name": r["name"], "flows": r["flows"]} for r in S.ROLES]


def install_stat():
    """自检通过数从 install_report.json 读，避免页面写死过时。"""
    try:
        d = json.loads((HERE / "install_report.json").read_text(encoding="utf-8"))
        return "%s/%s" % (d.get("pass"), d.get("total"))
    except Exception:
        return "—"


def shell_head(title, flow_key, extra_css=""):
    return """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s</title>
<link rel="stylesheet" href="assets/app.css">
%s</head>
<body data-flow="%s">
<div class="shell">
<main class="main">
""" % (esc(title), extra_css, esc(flow_key))


def shell_foot(scripts=""):
    return """<div class="footer">
  <span>本地工作台 · 只调用本机 <code>acct_core.py</code>，数据不出本机</span>
  <span>所有数字机械可复算；异常只提示，签字 / 申报 / 过账 / 付款仍归人</span>
  <span>待持证人员复核</span>
</div>
</main>
</div>
%s
</body>
</html>
""" % scripts


# ------------------------------------------------------------------ 流程页
def flow_page(f):
    role = next((r for r in S.ROLES if r["code"] == f["role"]), {"name": f["role_name"], "code": f["role"]})
    ho0 = f["handoff"]
    nxt0 = next((x for x in S.FLOWS if x["key"] == ho0.get("to")), None)
    # v12：上游流程 key（谁的交接指向本页）；入口流程 01 没有上游
    up0 = None if f["key"] == "intake" else next((x for x in S.FLOWS if x["handoff"].get("to") == f["key"]), None)
    flow_js_obj = {
        "key": f["key"], "no": f["no"], "title": f["title"], "short": f["short"],
        "role": role["code"], "role_name": role["name"], "stage": f["stage"],
        "upstream": f["upstream"], "downstream": f["downstream"],
        "upstream_key": up0["key"] if up0 else "", "downstream_key": ho0.get("to", ""),
        "handoff": {"to_no": nxt0["no"] if nxt0 else "", "to_title": nxt0["title"] if nxt0 else ho0.get("to_title", ""),
                    "text": ho0.get("text", ""), "files": ho0.get("files", [])},
        "checklist": f["checklist"], "presets": f["presets"],
    }
    presets_json = json.dumps(flow_js_obj, ensure_ascii=False).replace("</", "<\\/")
    nav_json = json.dumps(nav_data(), ensure_ascii=False).replace("</", "<\\/")
    who = {"human": [], "ai": [], "both": []}
    for st in f["steps"]:
        c = WHO_CLASS.get(st["who"], "both")
        who[c].append((st["t"], st["who"]))
    cmd_list = " · ".join(sorted({p["cmd"] for p in f["presets"]}))

    h = []
    h.append(shell_head("流程 %s · %s | 代账人机协同工作台" % (f["no"], f["title"]), f["key"]))
    # topbar
    h.append('<div class="topbar"><div class="crumb">工作台 / 流程 %s / <b>%s</b></div><div class="spacer"></div>'
             % (esc(f["no"]), esc(f["title"])))
    h.append('<span class="pill teal">%s · %s</span>' % (esc(role["code"]), esc(role["name"])))
    h.append('<span class="pill blue">阶段 %s</span>' % esc(f["stage"]))
    h.append('<span class="pill gray">本页 %d 个可跑入口 · %d 个命令</span></div>' % (len(f["presets"]), len({p["cmd"] for p in f["presets"]})))
    # hero
    h.append('<section class="hero">')
    h.append('<div class="eyebrow"><span class="n">流程 %s</span> %s · %s</div>' % (esc(f["no"]), esc(f["tag"]), esc(f["en"])))
    h.append('<h1 class="title">%s</h1>' % esc(f["title"]))
    h.append('<p class="lead">%s</p>' % esc(f["lead"]))
    h.append('<div class="chips">')
    h.append('<span class="chip"><b>负责岗位</b> %s %s</span>' % (esc(role["code"]), esc(role["name"])))
    h.append('<span class="chip"><b>上游</b> %s</span>' % esc(f["upstream"]))
    h.append('<span class="chip"><b>下游</b> %s</span>' % esc(f["downstream"]))
    h.append('<span class="chip"><b>命令</b> <code>%s</code></span>' % esc(cmd_list))
    h.append('</div>')
    h.append('<div class="heroacts"><button class="btn ghost sm" id="btn-sheet" title="把本页最近一次运行结果、验收清单、交接文件排成一张 A4 交接单，可打印或存 PDF">🖨 交接单（打印 / 存 PDF）</button>'
             '<span class="small muted">最近一次运行结果 + 验收清单 + 交接文件，排成一张 A4 纸给主管签字。没运行过也能打（运行栏会写「未运行」）。</span></div>')
    h.append('</section>')

    # 页内子导航（sticky）：长页面也能一眼跳到位
    h.append('<nav class="subnav" id="subnav" aria-label="页内导航">')
    h.append('<a href="#sec-q" class="on">① 问题与分工</a>')
    h.append('<a href="#sec-steps">② 步骤 <span class="sn-prog" id="sn-prog">0/%d</span></a>' % len(f["steps"]))
    h.append('<a href="#console">③ 运行台</a><a href="#sec-pit">④ 异常 · 交接</a><a href="#sec-chk">⑤ 验收</a>')
    h.append('<span class="grow"></span><span class="sn-tip">Ctrl+K 搜流程与命令</span></nav>')

    # 问题 / 输入产出 + 人机分工
    h.append('<div class="grid2" id="sec-q">')
    h.append('<div class="card"><h2><span class="idx">1</span>本流程要回答的问题</h2><div class="qa">')
    for i, q in enumerate(f["questions"], 1):
        h.append('<div class="q"><i>%d</i><span>%s</span></div>' % (i, esc(q)))
    h.append('</div><div class="hr"></div><div class="grid2" style="grid-template-columns:1fr 1fr;gap:12px">')
    h.append('<div><h3>进来的是什么（输入）</h3><ul class="small" style="margin:0;padding-left:18px;color:var(--ink2)">%s</ul></div>' % "".join("<li>%s</li>" % esc(x) for x in f["ins"]))
    h.append('<div><h3>出去的是什么（产出）</h3><ul class="small" style="margin:0;padding-left:18px;color:var(--ink2)">%s</ul></div>' % "".join("<li><code>%s</code></li>" % esc(x) for x in f["outs"]))
    h.append('</div><div class="hr"></div><div class="small muted">演示参考：%s</div></div>' % esc(f["sample"]))

    h.append('<div class="card"><h2><span class="idx">2</span>人机分工：谁做什么、在哪停手</h2><div class="sub">蓝 = 必须人做；绿 = Agent 可代做；紫 = 人机一起（Agent 先出、人确认）。点命令名直接跳到运行台。</div>')
    blocks = [("human", "人必须做（判断、授权、签字）", "人"), ("ai", "Agent 可代做（算、列、校验）", "Agent"), ("both", "人机一起（Agent 出结果，人定性）", "both")]
    for cls, title, key in blocks:
        items = who[cls]
        h.append('<div style="margin-bottom:8px"><div class="small" style="font-weight:700;color:var(--ink2);margin-bottom:3px">%s <span class="muted" style="font-weight:400">· %d 步</span></div>' % (esc(title), len(items)))
        h.append('<div style="display:flex;flex-wrap:wrap;gap:4px">%s</div></div>' % "".join('<span class="who %s" style="font-weight:500">%s</span>' % (cls, esc(t)) for t, _ in items))
    h.append('<div class="hr"></div><div class="small" style="font-weight:700;color:var(--ink2);margin-bottom:5px">本流程的引擎命令（点击跳到运行台对应预设）</div><div>')
    for p in f["presets"]:
        h.append('<button class="cmdchip" data-preset="%s" title="%s">%s</button>' % (esc(p["id"]), esc(p["d"]), esc(p["cmd"] + " · " + p["t"])))
    h.append('</div></div></div>')

    # 步骤
    h.append('<div class="card" id="sec-steps"><h2><span class="idx">3</span>按步骤做——照着走就不会漏</h2><div class="sub">每步写清：谁做、做什么、什么算过关、常见的坑。带 <code>▸命令</code> 的可以直接点开运行台。</div><div class="steps">')
    for i, st in enumerate(f["steps"], 1):
        cls = WHO_CLASS.get(st["who"], "both")
        h.append('<div class="step" data-step="%d"><div class="no">%d</div><div class="body"><div class="head"><b>%s</b><span class="who %s">%s</span><label class="stepck" title="做完了就勾上；进度只存在本机浏览器"><input type="checkbox" data-step="%d"><span>做完</span></label></div>' % (i, i, esc(st["t"]), cls, esc(WHO_LABEL.get(st["who"], st["who"])), i))
        h.append('<p>%s</p>' % esc(st["body"]))
        if st["cmds"]:
            h.append('<div>')
            for cid in st["cmds"]:
                p = next((x for x in f["presets"] if x["id"] == cid), None)
                if p:
                    h.append('<button class="cmdchip" data-preset="%s">%s</button>' % (esc(p["id"]), esc(p["cmd"] + " · " + p["t"])))
            h.append('</div>')
        h.append('<div class="meta">')
        if st["ok"]:
            h.append('<span><b>过关标准</b> %s</span>' % esc(st["ok"]))
        h.append('</div>')
        if st["trap"]:
            h.append('<div class="trap">常见坑：%s</div>' % esc(st["trap"]))
        h.append('</div></div>')
    h.append('</div></div>')

    # 运行台
    h.append('<div class="console" id="console">')
    h.append('<div class="chead"><span class="ttl">▶ 流程 %s 运行台</span><span class="st">调用本机 acct_core.py · 结果含 checks / errors / 产物文件</span></div>' % esc(f["no"]))
    h.append('<div class="tabs" id="tabs"></div>')
    h.append('<div class="cbody"><div class="cdesc" id="cdesc"></div><div class="form" id="form"></div>')
    h.append('<div class="outline"><span class="lbl">产物目录</span><input id="outdir" spellcheck="false">')
    h.append('<button class="btn ghost sm" id="btn-reset" title="把当前预设的参数恢复成示例值">↺ 用示例数据</button>')
    h.append('<button class="btn ghost sm" id="btn-agent" title="生成一段可直接粘贴给 WorkBuddy / Agent 的指令">⧉ 复制给 Agent 的指令</button>')
    h.append('<button class="btn primary" id="btn-run" title="快捷键 Ctrl+Enter">▶ 运行并生成产物</button></div>')
    h.append('<div class="result" id="result"></div></div></div>')
    h.append('<div class="small muted" style="margin:-6px 0 16px 4px">运行台默认用 <code>testdata/</code> 与 <code>practice-2026-11/</code> 的示例数据——点开就能跑，看到的就是引擎真实返回。换成自己的数据：点输入框的「上传…」把文件放进 <code>inbox/</code>，再在下拉里选它；产物写到 <code>webout/&lt;批次&gt;/&lt;目录&gt;/</code>。</div>')

    # 异常 + 交接 + 红线
    h.append('<div class="grid2" id="sec-pit">')
    h.append('<div class="card"><h2><span class="idx">5</span>常见异常与处理（照表处理，不用猜）</h2><div class="sub">左列是你在结果里会看到的症状，右边是它意味着什么、人该做什么。异常条数不是结论。</div>')
    h.append('<table class="pit"><thead><tr><th style="width:22%">你会看到</th><th style="width:36%">意味着</th><th>人该怎么做</th></tr></thead><tbody>')
    for sym, mean, act in f["pitfalls"]:
        h.append('<tr><td>%s</td><td>%s</td><td>%s</td></tr>' % (esc(sym), esc(mean), esc(act)))
    h.append('</tbody></table></div>')
    h.append('<div>')
    ho = f["handoff"]
    h.append('<div class="card handoff" style="margin-bottom:16px"><h2 style="margin-bottom:6px">交接：做完交给谁</h2>')
    if ho.get("to"):
        target = next((x for x in S.FLOWS if x["key"] == ho["to"]), None)
        h.append('<div class="flow">')
        if target:
            h.append('<a class="flowtag" href="%s">下一流程 → 流程 %s · %s</a>' % (page_of(target), esc(target["no"]), esc(target["title"])))
        h.append('<span class="small muted">%s</span></div>' % esc(ho["to_title"]))
    h.append('<p class="small" style="color:var(--ink2)">%s</p>' % esc(ho["text"]))
    h.append('<div class="filelist">%s</div></div>' % "".join("<code>%s</code>" % esc(x) for x in ho["files"]))
    h.append('<div class="card redline"><h2 style="margin-bottom:6px;color:var(--red)">红线（这一页不能越过的）</h2><ul>%s</ul></div>' % "".join("<li>%s</li>" % esc(x) for x in f["redlines"]))
    h.append('</div></div>')

    # 验收清单
    h.append('<div class="card" id="sec-chk"><h2><span class="idx">6</span>本流程验收清单 <span class="pill teal" style="margin-left:auto">已勾 <b id="chk-n">0/0</b></span></h2>')
    h.append('<div class="sub">勾完再交给下一个流程。勾选状态存在本机浏览器里（按流程分开），换人接手时对着它过一遍。</div><div class="checklist" data-flow="%s">' % esc(f["key"]))
    for i, c in enumerate(f["checklist"]):
        h.append('<label><input type="checkbox" data-i="%d"><span>%s</span></label>' % (i, esc(c)))
    h.append('</div></div>')

    roles_json = json.dumps(roles_data(), ensure_ascii=False).replace("</", "<\\/")
    scripts = """<script>window.FLOWS = %s; window.ROLES = %s;</script>
<script src="assets/wb.js"></script>
<script>window.FLOW = %s;</script>
<script src="assets/flow.js"></script>""" % (nav_json, roles_json, presets_json)
    h.append(shell_foot(scripts))
    return "".join(h)


# ------------------------------------------------------------------ 总览页
def map_svg():
    nodes1 = [(i, S.FLOWS[i]) for i in range(6)]
    nodes2 = [(0, S.FLOWS[6]), (1, S.FLOWS[7]), (2, S.FLOWS[8]), (3, S.FLOWS[9])]
    out = ['<svg class="fmap" viewBox="0 0 1180 290" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="11 个流程的先后关系">']
    out.append('<defs><marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#94a8ae"/></marker></defs>')
    W, H = 172, 68

    def box(x, y, f, w=W):
        fill, stroke = GRP_COLOR.get(f["grp"], ("#eef2f4", "#4c5f6c"))
        s = ['<a href="%s">' % page_of(f)]
        s.append('<rect x="%d" y="%d" width="%d" height="%d" rx="11" fill="%s" stroke="%s" stroke-width="1.4"/>' % (x, y, w, H, fill, stroke))
        s.append('<text x="%d" y="%d" font-size="11" font-family="ui-monospace,Consolas,monospace" fill="%s" font-weight="700">%s</text>' % (x + 12, y + 20, stroke, f["no"]))
        s.append('<text x="%d" y="%d" font-size="14.5" fill="#15242c" font-weight="700">%s</text>' % (x + 36, y + 21, esc(f["short"])))
        s.append('<text x="%d" y="%d" font-size="11" fill="#5b6f79">%s · %s</text>' % (x + 12, y + 40, esc(f["en"][:22]), esc(f["role"])))
        s.append('<text x="%d" y="%d" font-size="11" fill="#7b8d95">%s</text>' % (x + 12, y + 56, esc(f["stage"])))
        s.append('</a>')
        return "".join(s)

    for i, f in nodes1:
        out.append(box(24 + i * 190, 26, f))
    for i in range(5):
        x = 24 + i * 190 + W
        out.append('<path d="M%d,60 L%d,60" stroke="#94a8ae" stroke-width="1.6" marker-end="url(#ar)"/>' % (x + 2, x + 16))
    # row2
    for i, f in nodes2:
        out.append(box(24 + i * 190, 160, f, 362 if False else W))
    for i in range(3):
        x = 24 + i * 190 + W
        out.append('<path d="M%d,194 L%d,194" stroke="#94a8ae" stroke-width="1.6" marker-end="url(#ar)"/>' % (x + 2, x + 16))
    # 11 运营总控（宽条）
    f11 = S.FLOWS[10]
    out.append('<a href="%s"><rect x="784" y="160" width="362" height="68" rx="11" fill="#f6f8f9" stroke="#4c5f6c" stroke-width="1.4" stroke-dasharray="5 4"/>' % page_of(f11))
    out.append('<text x="796" y="180" font-size="11" font-family="ui-monospace,Consolas,monospace" fill="#4c5f6c" font-weight="700">11</text>')
    out.append('<text x="820" y="181" font-size="14.5" fill="#15242c" font-weight="700">运营总控 · 主管</text>')
    out.append('<text x="796" y="200" font-size="11" fill="#5b6f79">队列 / 客户规则 / 多客户批量 / FAQ —— 横跨以上所有流程</text>')
    out.append('<text x="796" y="216" font-size="11" fill="#7b8d95">—（不占八阶段，随时跑）</text></a>')
    # wrap arrow 06 → 07
    out.append('<path d="M1060,94 C1060,132 110,122 110,158" fill="none" stroke="#94a8ae" stroke-width="1.6" stroke-dasharray="4 4" marker-end="url(#ar)"/>')
    out.append('<text x="600" y="128" font-size="11" fill="#7b8d95" text-anchor="middle">月底/季度：出表质检之后 → 税务测算 → 经营分析 → 诊断与尽调 → 交付</text>')
    out.append("</svg>")
    return "".join(out)


def index_page():
    nflow = len(S.FLOWS)
    cmds = sorted({p["cmd"] for f in S.FLOWS for p in f["presets"]})
    npreset = sum(len(f["presets"]) for f in S.FLOWS)
    nav_json = json.dumps(nav_data(), ensure_ascii=False).replace("</", "<\\/")
    h = []
    h.append(shell_head("总览 · 代账人机协同工作台", "", ""))
    h.append('<div class="topbar"><div class="crumb">工作台 / <b>总览</b></div><div class="spacer"></div>'
             '<span class="pill teal">%d 个流程</span><span class="pill blue">%d 个命令</span><span class="pill gray">%d 个可跑入口</span></div>' % (nflow, len(cmds), npreset))
    # hero
    h.append('<section class="hero-big">')
    h.append('<div class="eyebrow">禾木财务 · 人机协同代账 · 2026-12-30</div>')
    h.append('<h1>把一户代账拆成 11 个流程，每个流程一页，谁都能照着做</h1>')
    h.append('<p>%s</p>' % esc(S.HOME["sub"]))
    h.append('<div class="stats">')
    for v, k in [("%d" % nflow, "个流程页面"), ("%d" % len(cmds), "个引擎命令"), ("%d" % npreset, "个运行入口"), ("8", "个岗位"), ("0", "个第三方依赖"), ("100%", "本机运行")]:
        h.append('<div class="stat"><b>%s</b><span>%s</span></div>' % (esc(v), esc(k)))
    h.append('</div></section>')

    # 今日提示条（按日期判断征期 / 月末 / 日常，由 mydesk.js 现场渲染，不写死日期）
    h.append('<div class="today" id="today"></div>')

    # 我的工作台（按岗位）：员工每天第一眼看这里
    h.append('<div class="card mydesk" id="mydesk"><h2><span class="idx">★</span>我的工作台'
             '<span class="small muted" style="font-weight:400;margin-left:4px">选好岗位 → 只列你负责的流程、进度和下一步该点哪</span></h2>'
             '<div class="small muted" id="mydesk-body">正在读取本机进度…（岗位与进度只存在这台电脑的浏览器里，不上传）</div></div>')

    # 快速开始
    h.append('<div class="grid2">')
    h.append('<div class="card"><h2><span class="idx">1</span>第一次用：3 步上手</h2><div class="steps3">')
    for t, body in S.HOME["quick"]:
        h.append('<div class="s3"><i></i><span><b>%s</b>　%s</span></div>' % (esc(t), esc(body)))
    h.append('</div><div class="outline" style="border-top:1px dashed var(--line);margin-top:12px;padding-top:10px">'
             '<span class="lbl">启动命令</span><code style="flex:1;background:#f5f8f9;border:1px solid var(--line);border-radius:8px;padding:5px 9px;font-size:12.4px">python acct_web.py --open</code></div></div>')
    h.append('<div class="card"><h2><span class="idx">2</span>三件必须先讲清的事</h2>')
    for t, body in S.HOME["notes"]:
        h.append('<div style="margin-bottom:9px"><div class="small" style="font-weight:700;color:var(--brand-d)">%s</div><div class="small" style="color:var(--ink2)">%s</div></div>' % (esc(t), esc(body)))
    h.append('<div class="hr"></div><div class="small muted">本页面只是“工作台外壳”：没有数据库、没有云服务、没有外部字体或脚本。引擎是 <code>skill/scripts/acct_core.py</code>。</div></div></div>')

    # 流程地图
    h.append('<div class="card"><h2><span class="idx">3</span>流程地图：一家客户、一个月的路怎么走</h2><div class="sub">按箭头走是主线（01→06 做完账，07–08 做经营，09 做合规，10 交付）；11 是主管横跨所有流程的运营工具。点任意方框进对应流程页。</div>')
    h.append('<div class="mapwrap">%s</div>' % map_svg())
    h.append('<div class="small muted" style="margin-top:8px">颜色 = 岗位：<span class="who human">A 票据与资金</span> <span class="who ai">B 往来与发票</span> <span class="who both">C 记账与薪酬</span> <span class="who stop">D 报表复核</span> ；E 税务 / F 经营分析 / G 合规交付 / 主管（虚线框）。</div></div>')

    # 流程卡片
    h.append('<div class="card" style="background:transparent;border:0;box-shadow:none;padding:0;margin-bottom:4px"><h2 style="margin-bottom:8px"><span class="idx">4</span>11 个流程（一个流程 = 一页）</h2></div>')
    h.append('<div class="fcards" style="margin-bottom:18px">')
    for f in S.FLOWS:
        role = next((r for r in S.ROLES if r["code"] == f["role"]), None)
        first = f["lead"].split("。")[0] + "。"
        cm = " · ".join(sorted({p["cmd"] for p in f["presets"]}))
        h.append('<a class="fcard grp-%s" href="%s"><div class="top"><span class="n">%s</span><b>%s</b><span class="role">%s %s</span></div>'
                 '<p>%s</p><div class="fn">%s</div></a>' % (
                     esc(f["grp"]), page_of(f), esc(f["no"]), esc(f["title"]),
                     esc(f["role"]), esc(f["role_name"]), esc(first), esc(cm)))
    h.append('</div>')

    # 岗位表
    h.append('<div class="card"><h2><span class="idx">5</span>7 个人怎么分工（+ 主管兼运营）</h2><div class="sub">每个岗位只看自己那几个流程页；交接靠流程页里的“交接卡”和产物目录名。人少时按下面的合并建议兼岗。</div>')
    h.append('<div class="tblwrap"><table><thead><tr><th style="width:15%">岗位</th><th style="width:24%">负责流程</th><th>主要工作</th><th style="width:20%">交接给谁</th></tr></thead><tbody>')
    for r in S.ROLES:
        fl = []
        for k in r["flows"]:
            ff = next(x for x in S.FLOWS if x["key"] == k)
            fl.append('<a class="flowtag" href="%s" style="margin:1px 3px 1px 0">%s %s</a>' % (page_of(ff), esc(ff["no"]), esc(ff["short"])))
        h.append('<tr><td><b>%s</b> %s</td><td>%s</td><td>%s</td><td class="small">%s</td></tr>' % (
            esc(r["code"]), esc(r["name"]), "".join(fl), esc(r["duty"]), esc(r["handover"])))
    h.append('</tbody></table></div>')
    h.append('<div class="banner info" style="margin:12px 0 0"><span>👥</span><div><b>人少怎么排：</b>7 人 = 上表 A–G（主管角色由 G 或 F 兼）；6 人 = A 兼 B、或 C 兼 E；5 人 = A+B 合并、C+E 合并、G 的流程 11 交主管；<b>3 人以内</b>就并成三列：「A 兼 B、C、D（管 01–06）+ E 兼 F（管 07、08）+ G（管 09–11）」，每页的步骤顺序不变。</div></div></div>')

    # 时间线
    h.append('<div class="card"><h2><span class="idx">6</span>一天 / 一周 / 一月：什么时候跑哪个流程</h2><div class="sub">代账不是“月底突击”，是每天 10 分钟 + 月初集中。按这个节奏，月结不会堆到最后三天。</div><div class="timeline">')
    for t, body in S.TIMELINE:
        h.append('<div class="tl"><b>%s</b><span>%s</span></div>' % (esc(t), esc(body)))
    h.append('</div></div>')

    # 实时区
    h.append('<div class="grid2">')
    h.append('<div class="card"><h2><span class="idx">7</span>批次进度（实时读引擎 manifest）</h2><div class="sub">runs/ 下的演示参考批次 + webout/ 下你们跑出来的批次。核心 8 阶段 + extras 44 项是否齐全。</div>'
             '<div class="tblwrap"><table><thead><tr><th>批次</th><th>核心阶段</th><th>支线 extras</th></tr></thead><tbody id="runs-body"><tr><td colspan="3" class="muted">启动本地服务后显示（python acct_web.py）</td></tr></tbody></table></div></div>')
    h.append('<div class="card"><h2><span class="idx">8</span>最近运行（本机审计日志）</h2><div class="sub">每次点「运行」都会记一行到 <code>_logs/web_audit.jsonl</code>：谁在哪个流程跑了什么、退出码、耗时。只在本机。</div>'
             '<div class="tblwrap"><table><thead><tr><th>时间</th><th>流程 / 入口</th><th>命令</th></tr></thead><tbody id="hist-body"><tr><td colspan="3" class="muted">启动本地服务后显示</td></tr></tbody></table></div></div>')
    h.append('</div>')

    # 阅读顺序建议
    h.append('<div class="card"><h2><span class="idx">9</span>建议的阅读 / 培训顺序</h2>'
             '<div class="steps3">'
             '<div class="s3"><i></i><span><b>新人第一小时</b>：看流程 01 的 6 步 → 在运行台点一次 <code>clean</code>，看 checks 和异常表长什么样。</span></div>'
             '<div class="s3"><i></i><span><b>新人第一天</b>：按你负责的岗位，读完对应 1–2 个流程页的「步骤」和「常见异常」，把运行台的 2–3 个预设各点一次（示例数据随便跑）。</span></div>'
             '<div class="s3"><i></i><span><b>交接演练</b>：拿一户的 testdata 从 01 跑到 06，再用同一批次名跑 43/44/47 → <code>advice</code>，体会“产物目录名就是交接单”。</span></div>'
             '<div class="s3"><i></i><span><b>上真实数据</b>：把客户文件拖进运行台“上传…”，产物落到 <code>webout/&lt;批次&gt;/</code>；红线和“待持证人员复核”永远跟着走。</span></div>'
             '</div></div>')

    roles_json = json.dumps(roles_data(), ensure_ascii=False).replace("</", "<\\/")
    h.append('<script>window.ROLES = %s;</script>' % roles_json)
    h.append("""<script>window.FLOWS = %s;</script>
<script src="assets/wb.js"></script>
<script src="assets/mydesk.js"></script>
<script>
(function(){
  if (location.protocol === 'file:') return;
  var flowName = {}; (window.FLOWS || []).forEach(function(f){ flowName[f.key] = f.no + ' ' + f.short; });
  WB.api('/api/runs').then(function(r){
    var rows = (r.runs || []).map(function(x){
      var core = (x.passed == null) ? '—' : '<span class="pill ' + (x.passed === x.total ? 'green' : 'amber') + '">' + x.passed + '/' + x.total + '</span>';
      var ex = (x.extras_total ? '<span class="pill ' + (x.extras_hit === x.extras_total ? 'green' : 'gray') + '">' + x.extras_hit + '/' + x.extras_total + '</span>' : '<span class="muted small">—</span>');
      return '<tr><td><code style="font-size:11.8px">' + WB.esc(x.name) + '</code><br><span class="muted small">' + (x.kind === 'webout' ? '本工作台产物' : '演示 / 参考 run') + '</span></td><td>' + core + '</td><td>' + ex + '</td></tr>';
    }).join('');
    document.getElementById('runs-body').innerHTML = rows || '<tr><td colspan="3" class="muted">还没有批次；去任意流程页跑一次就会出现 webout/&lt;批次&gt;</td></tr>';
  }).catch(function(e){ document.getElementById('runs-body').innerHTML = '<tr><td colspan="3" class="muted">读取失败：' + WB.esc(e.message) + '</td></tr>'; });
  WB.api('/api/history?limit=12').then(function(h){
    var rows = (h.records || []).map(function(x){
      var ok = x.rc === 0 ? '<span class="pill green">通过</span>' : '<span class="pill red">rc ' + x.rc + '</span>';
      return '<tr><td class="small nowrap">' + WB.esc(String(x.ts || '').slice(5)) + '<br>' + ok + '</td><td class="small">' + WB.esc(flowName[x.flow] || x.flow || '—') + '<br><span class="muted">' + WB.esc(x.title || '') + '</span></td><td><code style="font-size:11.6px">' + WB.esc(x.cmd) + '</code></td></tr>';
    }).join('');
    document.getElementById('hist-body').innerHTML = rows || '<tr><td colspan="3" class="muted">还没有运行记录；去任意流程页点一次「运行并生成产物」</td></tr>';
  }).catch(function(e){ document.getElementById('hist-body').innerHTML = '<tr><td colspan="3" class="muted">读取失败：' + WB.esc(e.message) + '</td></tr>'; });
})();
</script>""" % nav_json)
    h.append(shell_foot())
    return "".join(h)


def main():
    WEB.mkdir(parents=True, exist_ok=True)
    (WEB / "assets").mkdir(exist_ok=True)
    # 计数自检：防止规格与文档数字漂移
    nflow = len(S.FLOWS)
    cmds = sorted({p["cmd"] for f in S.FLOWS for p in f["presets"]})
    npreset = sum(len(f["presets"]) for f in S.FLOWS)
    assert nflow == 11, nflow
    assert len(cmds) == 50, (len(cmds), cmds)
    assert npreset == 60, npreset
    for f in S.FLOWS:
        ids = [p["id"] for p in f["presets"]]
        assert len(ids) == len(set(ids)), f["key"]
        for p in f["presets"]:
            for cid in p["cmd"].split():
                pass
    (WEB / "index.html").write_text(index_page(), encoding="utf-8")
    for f in S.FLOWS:
        p = WEB / page_of(f)
        p.write_text(flow_page(f), encoding="utf-8")
        print("  wrote", p.name, "%d bytes" % p.stat().st_size)
    print("  wrote index.html")
    print("流程 %d / 命令 %d / 预设 %d / 岗位 %d" % (nflow, len(cmds), npreset, len(S.ROLES)))


if __name__ == "__main__":
    main()
