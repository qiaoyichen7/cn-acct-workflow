#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""acct_mcp.py —— 把确定性引擎（acct_core.py 31 个子命令）暴露为 MCP 服务（stdio，纯标准库）。

任何 MCP 客户端（Claude Desktop / Cursor / WorkBuddy 等）都可以：
  - tools/list  看到两个工具：acct_run（跑引擎命令）、acct_guide（读流程/字典/口径）
  - tools/call  调用 acct_run 跑如 manifest / bank / queue / batch，拿到 JSON 结果
  - resources/* 读 cn-acct-workflow 的流程与数据字典文档

安全闸门（默认开启）：
  - 写状态动作（learn、archive --apply、queue --update）被拦截，需 ACCT_MCP_ALLOW_WRITE=1 才放行
  - 每次调用追加到 mcp_audit.jsonl（哈希链：prev/hash，与 journal.py 同构）
  - 引擎返回非 0 时 isError=true，stderr/stdout 原样回传，不隐藏错误

用法：
  python acct_mcp.py                      # 作为 stdio MCP 服务运行
  python acct_mcp.py --selftest           # 自检：initialize → tools/list → tools/call(manifest)
"""
import hashlib
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
CORE = os.path.join(HERE, "acct_core.py")
AUDIT = os.environ.get("ACCT_MCP_AUDIT") or os.path.join(os.getcwd(), "mcp_audit.jsonl")
VERSION = "8.0.0"

COMMANDS = ["balance", "trial", "vat", "recon", "checks", "manifest", "clean", "merge", "expense",
            "invoice", "aging", "payroll", "analysis", "cashflow", "order", "fixedasset", "inventory",
            "bench", "screen", "bank", "einvoice", "invoicepay", "cit", "closecheck", "archive",
            "deadline", "deliver", "ocr", "queue", "learn", "batch",
            "flow", "daily", "closing", "iit", "sample", "taxburden", "faq", "bean",
            "taxcheck", "vital", "diag", "budget", "fund", "ic", "equity", "advice", "due",
            "cost", "trend"]

GUIDES = {
    "workflow": "SKILL.md",
    "overview": os.path.join("references", "00_流程总览.md"),
    "data_dictionary": os.path.join("references", "03_数据字典.md"),
    "benchmark": os.path.join("references", "01_行业标杆.md"),
    "policy": os.path.join("references", "02_科目与政策基线.md"),
}


def _audit(command, args, rc, ms, out):
    prev, h = "", ""
    if os.path.exists(AUDIT):
        try:
            lines = [x for x in open(AUDIT, encoding="utf-8").read().splitlines() if x.strip()]
            if lines:
                prev = json.loads(lines[-1]).get("hash", "")
        except Exception:
            prev = ""
    rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "command": command, "args": args, "rc": rc,
           "ms": ms, "out_head": (out or "")[:160], "prev": prev}
    body = json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    h = hashlib.sha256((prev + "|" + body).encode("utf-8")).hexdigest()
    rec["hash"] = h
    try:
        with open(AUDIT, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def call_tool(name, arguments):
    arguments = arguments or {}
    if name == "acct_guide":
        topic = arguments.get("topic") or "workflow"
        rel = GUIDES.get(topic)
        if not rel:
            return {"content": [{"type": "text", "text": f"未知 topic，可选：{', '.join(GUIDES)}"}], "isError": True}
        path = os.path.join(SKILL, rel)
        if not os.path.exists(path):
            return {"content": [{"type": "text", "text": f"找不到文档: {rel}"}], "isError": True}
        text = open(path, encoding="utf-8").read()
        return {"content": [{"type": "text", "text": text[:200000]}], "isError": False}
    if name != "acct_run":
        return {"content": [{"type": "text", "text": f"未知工具: {name}"}], "isError": True}
    cmd = arguments.get("command")
    args = arguments.get("args") or []
    if cmd not in COMMANDS:
        return {"content": [{"type": "text", "text": f"命令不在白名单: {cmd}；可用: {', '.join(COMMANDS)}"}], "isError": True}
    if not isinstance(args, list) or not all(isinstance(x, str) and "\x00" not in x for x in args):
        return {"content": [{"type": "text", "text": "args 必须是字符串数组"}], "isError": True}
    write_act = cmd == "learn" or "--apply" in args or any(a == "--update" or a.startswith("--update=") for a in args)
    if write_act and os.environ.get("ACCT_MCP_ALLOW_WRITE") != "1":
        return {"content": [{"type": "text",
                             "text": "被闸门拦截：learn / archive --apply / queue --update 属写动作。"
                                     "确认要执行请设置环境变量 ACCT_MCP_ALLOW_WRITE=1 后重启 MCP 服务。"}], "isError": True}
    try:
        timeout = int(arguments.get("timeout") or 300)
    except Exception:
        timeout = 300
    timeout = max(5, min(timeout, 600))
    t0 = time.time()
    try:
        p = subprocess.run([sys.executable, CORE, cmd] + args, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, cwd=os.getcwd())
        out, err, rc = p.stdout or "", p.stderr or "", p.returncode
    except subprocess.TimeoutExpired:
        out, err, rc = "", f"超时（>{timeout}s）", 124
    ms = int((time.time() - t0) * 1000)
    _audit(cmd, args, rc, ms, out)
    text = out if out.strip() else (err or "(无输出)")
    if err.strip() and out.strip():
        text = out + "\n[stderr]\n" + err
    return {"content": [{"type": "text", "text": text}], "isError": rc != 0}


TOOLS = [
    {"name": "acct_run",
     "description": "运行中国代账确定性引擎 acct_core.py 的某个子命令（纯标准库、离线、给 JSON）。"
                    "常用：manifest（看 run 进度）、bank（流水分类）、einvoice（数电票解析）、invoicepay（发票付款匹配）、"
                    "cit（所得税测算）、closecheck（月结看板）、queue（异常→协作队列）、learn（纠正→客户规则）、flow（四流合一）、closing（结转）、iit（个税预扣）、sample（抽查）、faq（客户问答）、bean（Beancount 导出）、"
                    "taxcheck（税务体检）、vital（三围四肢体检）、diag（体系诊断）、budget（预算差异）、fund（资金计划）、ic（内控体检）、equity（股权并表）、advice（管理建议书）、due（尽调清单）、cost（标准成本差异）、trend（多期指标趋势）、"
                    "batch（多客户总控）、ocr（本地 OCR/PDF）、deliver（交付包）。金额/税额/余额勾稽由它算，LLM 不心算。",
     "inputSchema": {"type": "object",
                     "properties": {"command": {"type": "string", "enum": COMMANDS},
                                    "args": {"type": "array", "items": {"type": "string"},
                                             "description": "传给子命令的参数，如 [\"--run\",\"runs/x\",\"--out\",\"runs/x/32_queue\"]"},
                                    "timeout": {"type": "integer", "description": "秒，5–600，默认 300"}},
                     "required": ["command"], "additionalProperties": False}},
    {"name": "acct_guide",
     "description": "读取 cn-acct-workflow 的流程总览、数据字典、科目政策、行业标杆文档。",
     "inputSchema": {"type": "object",
                     "properties": {"topic": {"type": "string", "enum": list(GUIDES)}},
                     "additionalProperties": False}},
]

RESOURCES = [
    ("acct://workflow/SKILL.md", "workflow", "流程总览与八阶段/支线编排"),
    ("acct://workflow/00_流程总览.md", "overview", "八阶段与支线地图"),
    ("acct://workflow/03_数据字典.md", "data_dictionary", "输入/输出列名与口径"),
    ("acct://workflow/01_行业标杆.md", "benchmark", "同业基准与分位口径"),
    ("acct://workflow/02_科目与政策基线.md", "policy", "科目与政策基线"),
]


def handle(msg):
    """处理一条 JSON-RPC 消息，返回响应 dict 或 None（通知）。"""
    mid = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}
    if mid is None and method.startswith("notifications/"):
        return None
    if method == "initialize":
        res = {"protocolVersion": params.get("protocolVersion") or "2025-06-18",
               "capabilities": {"tools": {"listChanged": False}, "resources": {}},
               "serverInfo": {"name": "cn-acct-core", "version": VERSION,
                              "title": "中国代账确定性引擎（acct_core）"}}
    elif method == "ping":
        res = {}
    elif method == "tools/list":
        res = {"tools": TOOLS}
    elif method == "tools/call":
        res = call_tool(params.get("name"), params.get("arguments"))
    elif method == "resources/list":
        res = {"resources": [{"uri": u, "name": k, "description": d, "mimeType": "text/markdown"} for u, k, d in RESOURCES]}
    elif method == "resources/read":
        uri = params.get("uri")
        hit = next((x for x in RESOURCES if x[0] == uri), None)
        if not hit:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32002, "message": f"未知资源: {uri}"}}
        path = os.path.join(SKILL, GUIDES[hit[1]])
        res = {"contents": [{"uri": uri, "mimeType": "text/markdown",
                             "text": open(path, encoding="utf-8").read()[:200000]}]}
    elif method == "prompts/list":
        res = {"prompts": []}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"未实现的方法: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": res}


def serve():
    try:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None,
                                         "error": {"code": -32700, "message": "JSON 解析失败"}}) + "\n")
            sys.stdout.flush()
            continue
        resp = handle(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


def selftest():
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "acct_run",
         "arguments": {"command": "manifest", "args": ["runs/2026-11_禾木商贸_参考解"]}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "acct_run",
         "arguments": {"command": "learn", "args": ["--base", "x", "--corrected", "y"]}}},
        {"jsonrpc": "2.0", "id": 5, "method": "resources/list"},
        {"jsonrpc": "2.0", "id": 6, "method": "resources/read", "params": {"uri": "acct://workflow/SKILL.md"}},
    ]
    out = {r["id"]: r for r in (handle(m) for m in reqs) if r}
    names = [t["name"] for t in out[2]["result"]["tools"]]
    man = json.loads(out[3]["result"]["content"][0]["text"])
    gate = out[4]["result"]["isError"]
    ok = (names == ["acct_run", "acct_guide"] and man.get("passed") == 8 and man.get("total") == 8
          and gate and len(out[5]["result"]["resources"]) == 5
          and "代账" in out[6]["result"]["contents"][0]["text"][:2000])
    print(json.dumps({"ok": bool(ok), "tools": names, "manifest": f"{man.get('passed')}/{man.get('total')}",
                      "gate_blocked_learn": gate, "resources": len(out[5]["result"]["resources"])}, ensure_ascii=False))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        serve()
