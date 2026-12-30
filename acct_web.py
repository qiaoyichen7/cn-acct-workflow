#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""acct_web.py —— 代账人机协同工作台的本地服务（纯标准库，默认只监听 127.0.0.1）

用法：
    python acct_web.py                # 启动 → http://127.0.0.1:8765/
    python acct_web.py --port 8800 --open
    python acct_web.py --selftest     # 不启动服务，把 60 个流程预设全跑一遍（验证参数与引擎）
    python acct_web.py --selftest --run 2026-12

做三件事：
1) 把 web/ 的静态页面发给浏览器；
2) 提供 /api/*：文件清单、上传、运行 acct_core.py 命令（白名单 + 路径限制在项目目录内）、读产物；
3) 每次运行记一行审计日志 _logs/web_audit.jsonl（谁、哪个流程、什么命令、退出码、耗时）。

注意：所有算术仍然只在 acct_core.py 里；本服务不计算任何业务数字，只负责“转发命令 + 展示结果”。
"""
import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE
WEB = HERE / "web"
_ENGINE_ENV = os.environ.get("ACCT_ENGINE")
ENGINE = (Path(_ENGINE_ENV).expanduser().resolve() if _ENGINE_ENV
          else HERE / "skill" / "scripts" / "acct_core.py")
OUT_BASE = HERE / "webout"
INBOX = HERE / "inbox"
LOGS = HERE / "_logs"
AUDIT = LOGS / "web_audit.jsonl"
REF_RUN = HERE / "runs" / "2026-11_禾木商贸_参考解"
DEMO_RUN = HERE / "runs" / "2026-11_禾木商贸_支线演示"

COMMANDS = {
    "balance", "trial", "vat", "recon", "checks", "manifest",
    "clean", "merge", "expense", "invoice", "aging", "payroll", "analysis", "cashflow", "order",
    "fixedasset", "inventory", "bench", "screen", "bank", "einvoice", "invoicepay", "cit",
    "closecheck", "archive", "deadline", "deliver", "ocr", "queue", "learn", "batch", "flow",
    "daily", "closing", "iit", "sample", "taxburden", "faq", "bean", "taxcheck", "vital", "diag",
    "budget", "fund", "ic", "equity", "advice", "due", "cost", "trend",
}
NO_OUT = {"balance", "checks", "manifest"}
PATHISH = re.compile(r"(\.(csv|xlsx|xls|xlsm|json|jsonl|md|txt|html?|pdf|ofd|xml|bean|log)$)|[/\\]", re.I)
FLAG_OK = re.compile(r"^--[a-z][a-z0-9-]*$")
MAX_BODY = 64 * 1024 * 1024
_manifest_cache = {}
_manifest_lock = threading.Lock()


class ApiError(Exception):
    pass


def now_iso():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def rel(p):
    return str(Path(p).resolve().relative_to(ROOT)).replace("\\", "/")


def resolve_inside(p):
    """把用户给的路径解析到项目目录内；越界一律拒绝。"""
    s = str(p).strip().strip('"')
    if not s:
        raise ApiError("路径为空")
    if "\x00" in s:
        raise ApiError("路径非法")
    cand = Path(s)
    if not cand.is_absolute():
        cand = ROOT / cand
    rp = cand.resolve()
    root_s = os.path.normcase(str(ROOT))
    rp_s = os.path.normcase(str(rp))
    if rp_s != root_s and not rp_s.startswith(root_s + os.sep):
        raise ApiError("路径必须位于项目目录内：" + s)
    return rp


def audit(rec):
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        with open(AUDIT, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def parse_out(s):
    s = (s or "").strip()
    if not s:
        return {"ok": False, "errors": [{"code": "E_EMPTY", "msg": "引擎没有输出"}]}
    try:
        return json.loads(s)
    except Exception:
        i = s.find("{")
        if i > 0:
            try:
                return json.loads(s[i:])
            except Exception:
                pass
    return {"ok": False, "raw": s[-3000:], "errors": [{"code": "E_NOT_JSON", "msg": "引擎输出不是 JSON，见 raw"}]}


def do_run(payload):
    cmd = str(payload.get("cmd") or "")
    if cmd not in COMMANDS:
        raise ApiError("命令不在白名单：" + cmd)
    if not ENGINE.exists():
        raise ApiError("找不到引擎：" + str(ENGINE))
    argv = []
    for a in (payload.get("argv") or []):
        a = str(a)
        if a.startswith("--"):
            if not FLAG_OK.match(a):
                raise ApiError("参数名不合法：" + a)
            argv.append(a)
        elif PATHISH.search(a):
            argv.append(str(resolve_inside(a)))
        else:
            if len(a) > 500:
                raise ApiError("参数值过长")
            argv.append(a)
    out_rel = str(payload.get("out") or "").strip()
    out_path = None
    if out_rel and cmd not in NO_OUT:
        o = out_rel.replace("\\", "/")
        if o != "webout" and not o.startswith("webout/"):
            raise ApiError("产物目录必须位于 webout/ 下")
        out_path = resolve_inside(o)
        out_path.mkdir(parents=True, exist_ok=True)
        argv += ["--out", str(out_path)]
    full = [sys.executable, str(ENGINE), cmd] + argv
    t0 = time.time()
    try:
        p = subprocess.run(full, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=900)
    except subprocess.TimeoutExpired:
        raise ApiError("命令执行超过 900 秒，已终止")
    elapsed = time.time() - t0
    data = parse_out(p.stdout)
    files = []
    if out_path and out_path.exists():
        for f in sorted(out_path.rglob("*")):
            if f.is_file():
                try:
                    files.append({"name": str(f.relative_to(out_path)).replace("\\", "/"), "path": rel(f), "size": f.stat().st_size})
                except Exception:
                    pass
    rec = {"ts": now_iso(), "flow": payload.get("flow"), "title": payload.get("title"), "cmd": cmd,
           "args": [str(a) for a in (payload.get("argv") or [])], "out": out_rel if out_path else "",
           "rc": p.returncode, "ok": bool(isinstance(data, dict) and data.get("ok")), "elapsed": round(elapsed, 3)}
    audit(rec)
    return {"rc": p.returncode, "ok": rec["ok"], "data": data, "stderr": p.stderr[-4000:],
            "files": files, "out": out_rel if out_path else "", "elapsed": elapsed,
            "argv": argv, "ts": rec["ts"]}


# ---------------------------------------------------------------- 文件清单
def _files_under(base, prefix, skip_hidden=True):
    res = []
    if not base.exists():
        return res
    for f in sorted(base.iterdir()):
        if f.is_dir():
            continue
        if skip_hidden and (f.name.startswith(".") or f.name.startswith("_")):
            continue
        try:
            res.append({"path": prefix + "/" + f.name, "label": f.name, "size": f.stat().st_size})
        except Exception:
            pass
    return res


def _files_recursive(base, prefix="", limit=400):
    res = []
    if not base.exists():
        return res
    for f in sorted(base.rglob("*")):
        if not f.is_file():
            continue
        if any(part.startswith(".") for part in f.relative_to(base).parts):
            continue
        r = str(f.relative_to(base)).replace("\\", "/")
        if r.startswith("_") or "/_" in r:
            continue
        res.append({"path": (prefix + "/" + r) if prefix else r, "label": r, "size": f.stat().st_size})
        if len(res) >= limit:
            break
    return res


def _dirs_under():
    out = []
    for base, prefix in ((ROOT / "testdata", "testdata"), (ROOT / "inbox", "inbox"), (ROOT / "webout", "webout")):
        if not base.exists():
            continue
        for d in sorted(base.rglob("*")):
            if d.is_dir() and not d.name.startswith(".") and not d.name.startswith("_"):
                out.append({"path": rel(d), "label": rel(d)})
                if len(out) > 300:
                    break
    return out


def files_payload(run):
    run = run or "2026-12"
    runout_base = OUT_BASE / run
    data = {
        "run": run,
        "testdata": _files_under(ROOT / "testdata", "testdata"),
        "practice": _files_under(ROOT / "practice-2026-11", "practice-2026-11"),
        "inbox": _files_under(ROOT / "inbox", "inbox") if (ROOT / "inbox").exists() else [],
        "refs": _files_recursive(REF_RUN, "runs/2026-11_禾木商贸_参考解", 120),
        "runouts": _files_recursive(runout_base, "webout/" + run, 400),
        "dirs": _dirs_under(),
    }
    data["inbox"] = ([f for f in data["inbox"] if f["label"] != ".gitkeep"])
    return data


def run_manifest(run_dir):
    """调用引擎 manifest 拿 8 阶段 / extras 状态（带 60s 缓存）。"""
    key = str(run_dir)
    now = time.time()
    with _manifest_lock:
        hit = _manifest_cache.get(key)
        if hit and now - hit[0] < 60:
            return hit[1]
    try:
        p = subprocess.run([sys.executable, str(ENGINE), "manifest", str(run_dir)], cwd=str(ROOT),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        d = parse_out(p.stdout)
    except Exception as e:
        d = {"ok": False, "errors": [{"msg": str(e)}]}
    with _manifest_lock:
        _manifest_cache[key] = (now, d)
    return d


def runs_payload():
    out = []
    roots = []
    if (ROOT / "runs").exists():
        roots += [(d, "runs") for d in sorted((ROOT / "runs").iterdir()) if d.is_dir()]
    if OUT_BASE.exists():
        roots += [(d, "webout") for d in sorted(OUT_BASE.iterdir()) if d.is_dir()]
    for d, kind in roots:
        m = run_manifest(d)
        ex = m.get("extras") or {}
        out.append({
            "name": (kind + "/" + d.name) if kind == "webout" else d.name,
            "path": rel(d), "kind": kind,
            "passed": m.get("passed"), "total": m.get("total"),
            "extras_hit": sum(1 for v in ex.values() if v), "extras_total": len(ex),
            "stages": {k: bool(v.get("ok")) for k, v in (m.get("stages") or {}).items()},
        })
    return out


def history_payload(limit=40, flow=None):
    if not AUDIT.exists():
        return []
    lines = AUDIT.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-400:]
    out = []
    for ln in reversed(lines):
        try:
            r = json.loads(ln)
        except Exception:
            continue
        if flow and r.get("flow") != flow:
            continue
        out.append(r)
        if len(out) >= limit:
            break
    return out


def csv_preview(path, max_rows=400):
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return {"kind": "csv", "header": [], "rows": [], "total": 0}
    return {"kind": "csv", "header": rows[0], "rows": rows[1:max_rows + 1], "total": max(0, len(rows) - 1)}


# ---------------------------------------------------------------- HTTP
MIME = {
    ".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".ico": "image/x-icon", ".csv": "text/csv; charset=utf-8", ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8", ".pdf": "application/pdf",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "AcctWeb/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if os.environ.get("ACCT_WEB_QUIET"):
            return
        sys.stderr.write("[web] %s %s\n" % (now_iso()[11:], fmt % args))

    # ---- helpers
    def _send(self, code, body=b"", ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _err(self, msg, code=400):
        self._json({"ok": False, "error": str(msg)}, code)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ApiError("请求体过大")
        return self.rfile.read(n) if n else b""

    # ---- GET
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        try:
            if u.path.startswith("/api/"):
                return self.api_get(u.path, q)
            return self.static(u.path)
        except ApiError as e:
            self._err(e)
        except Exception as e:  # noqa
            self._err("服务内部错误：%s: %s" % (type(e).__name__, e), 500)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        try:
            if u.path == "/api/run":
                payload = json.loads(self._body().decode("utf-8") or "{}")
                return self._json(do_run(payload))
            if u.path == "/api/upload":
                name = (q.get("name") or ["upload.csv"])[0]
                name = os.path.basename(name.replace("\\", "/")).replace(":", "").strip()
                if not name:
                    raise ApiError("文件名不能为空")
                if not re.search(r"\.[A-Za-z0-9]{1,8}$", name):
                    name += ".csv"
                INBOX.mkdir(parents=True, exist_ok=True)
                dest = INBOX / name
                k = 2
                while dest.exists():
                    stem, ext = os.path.splitext(name)
                    dest = INBOX / ("%s_%d%s" % (stem, k, ext))
                    k += 1
                data = self._body()
                if not data:
                    raise ApiError("上传内容为空")
                dest.write_bytes(data)
                audit({"ts": now_iso(), "flow": "upload", "title": "上传 " + dest.name, "cmd": "upload",
                       "args": [rel(dest)], "out": "", "rc": 0, "ok": True, "elapsed": 0})
                return self._json({"ok": True, "path": rel(dest), "size": len(data)})
            return self._err("未知接口：" + u.path, 404)
        except ApiError as e:
            self._err(e)
        except Exception as e:  # noqa
            self._err("服务内部错误：%s: %s" % (type(e).__name__, e), 500)

    def api_get(self, path, q):
        if path == "/api/health":
            return self._json({
                "ok": True, "ts": now_iso(), "engine": str(ENGINE), "engine_ok": ENGINE.exists(),
                "engine_rel": str(ENGINE), "root": str(ROOT), "commands": len(COMMANDS),
                "default_run": "2026-12", "version": "1.0",
            })
        if path == "/api/files":
            return self._json(files_payload((q.get("run") or ["2026-12"])[0]))
        if path == "/api/runs":
            return self._json({"runs": runs_payload()})
        if path == "/api/history":
            lim = int((q.get("limit") or ["40"])[0])
            return self._json({"records": history_payload(min(lim, 200), (q.get("flow") or [None])[0])})
        if path == "/api/file":
            return self.serve_file(q)
        return self._err("未知接口：" + path, 404)

    def serve_file(self, q):
        rp = resolve_inside((q.get("path") or [""])[0])
        if rp.is_dir():
            entries = [{"name": f.name, "dir": f.is_dir(), "size": f.stat().st_size if f.is_file() else 0} for f in sorted(rp.iterdir())]
            return self._json({"kind": "dir", "path": rel(rp), "entries": entries[:300]})
        if not rp.exists():
            return self._err("文件不存在：" + rel(rp), 404)
        if (q.get("raw") or [""])[0] == "1":
            ctype = MIME.get(rp.suffix.lower(), "application/octet-stream")
            body = rp.read_bytes()
            return self._send(200, body, ctype, {"Content-Disposition": "inline; filename*=UTF-8''" + urllib.parse.quote(rp.name)})
        if (q.get("download") or [""])[0] == "1":
            body = rp.read_bytes()
            return self._send(200, body, "application/octet-stream",
                              {"Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(rp.name)})
        ext = rp.suffix.lower()
        if ext == ".csv":
            return self._json(csv_preview(rp))
        if ext == ".json":
            try:
                text = rp.read_text(encoding="utf-8", errors="replace")
                try:
                    text = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
                except Exception:
                    pass
                return self._json({"kind": "json", "text": text[:200000], "size": rp.stat().st_size})
            except Exception as e:
                return self._err("读取失败：" + str(e))
        if ext in (".md", ".txt", ".log", ".jsonl", ".bean", ".py", ".html", ".htm"):
            raw = rp.read_bytes()
            text = raw.decode("utf-8", errors="replace")
            return self._json({"kind": "text", "text": text[:200000], "size": len(raw), "truncated": len(text) > 200000})
        return self._json({"kind": "bin", "size": rp.stat().st_size, "name": rp.name})

    def static(self, path):
        if path in ("/", "/index.html"):
            f = WEB / "index.html"
        else:
            clean = urllib.parse.unquote(path).lstrip("/")
            if clean.startswith("web/"):
                clean = clean[4:]
            f = (WEB / clean).resolve()
            web_s = os.path.normcase(str(WEB.resolve()))
            if not os.path.normcase(str(f)).startswith(web_s):
                return self._err("禁止访问", 403)
        if f.is_dir():
            f = f / "index.html"
        if not f.exists():
            return self._send(404, "404 没有这个页面：" + urllib.parse.quote(path), "text/plain; charset=utf-8")
        ctype = MIME.get(f.suffix.lower(), "application/octet-stream")
        return self._send(200, f.read_bytes(), ctype)


# ---------------------------------------------------------------- 自检
def spec_argv(p, run):
    argv = []
    for f in p.get("fields", []):
        v = f.get("def", "")
        k = f.get("k")
        if k == "flag":
            if v:
                argv.append(f["flag"])
            continue
        if k == "files":
            arr = [str(x).replace("{{run}}", run) for x in (v or []) if str(x).strip()]
            if f.get("flag") and arr:
                argv.append(f["flag"])
            argv.extend(arr)
            continue
        if isinstance(v, str):
            v = v.replace("{{run}}", run)
        if v is None or str(v).strip() == "":
            continue
        if f.get("flag"):
            argv.append(f["flag"])
        argv.append(str(v))
    return argv


def selftest(run="2026-12"):
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import web_spec  # noqa
    total = ok = 0
    fails = []
    for fl in web_spec.FLOWS:
        for p in fl["presets"]:
            total += 1
            out = ("webout/%s/%s" % (run, p["out"])) if p.get("out") else ""
            payload = {"cmd": p["cmd"], "argv": spec_argv(p, run), "out": out, "title": p["t"], "flow": fl["key"], "run": run}
            try:
                res = do_run(payload)
                d = res["data"]
                good = isinstance(d, dict) and bool(d.get("cmd")) and (res["rc"] == 0 or "errors" in d)
                if good and out and not res["files"]:
                    # 允许个别命令不落文件（如 --template 到别的目录），记为提示不算失败
                    pass
                if good:
                    ok += 1
                    print("  [OK] %-3s %-10s %-22s rc=%s files=%d warns=%d" % (
                        fl["no"], p["cmd"], p["id"], res["rc"], len(res["files"]), len(d.get("warnings") or [])))
                else:
                    fails.append((fl["no"], p["id"], p["cmd"], res["stderr"][-300:] or str(d)[:300]))
                    print("  [FAIL] %-3s %-10s %-22s %s" % (fl["no"], p["id"], p["cmd"], fails[-1][3][:160]))
            except Exception as e:
                fails.append((fl["no"], p["id"], p["cmd"], repr(e)))
                print("  [FAIL] %-3s %-10s %-22s %r" % (fl["no"], p["id"], p["cmd"], e))
    print("\n预设自检：%d/%d 通过，失败 %d" % (ok, total, len(fails)))
    return 0 if not fails else 1


def main():
    ap = argparse.ArgumentParser(description="代账人机协同工作台 · 本地服务")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    ap.add_argument("--selftest", action="store_true", help="把 web_spec 里全部预设跑一遍后退出")
    ap.add_argument("--run", default="2026-12", help="--selftest 使用的批次名")
    a = ap.parse_args()
    if a.selftest:
        sys.exit(selftest(a.run))
    if not ENGINE.exists():
        print("!! 找不到引擎：%s\n   请确认仓库内 skill/scripts/acct_core.py 存在，或用环境变量 ACCT_ENGINE 指定。" % ENGINE)
    if not (WEB / "index.html").exists():
        print("!! 找不到页面：%s\n   请先运行：python build_web.py" % WEB)
        sys.exit(1)
    OUT_BASE.mkdir(exist_ok=True)
    INBOX.mkdir(exist_ok=True)
    LOGS.mkdir(exist_ok=True)
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    url = "http://%s:%d/" % ("127.0.0.1" if a.host in ("0.0.0.0", "") else a.host, a.port)
    print("=" * 64)
    print(" 代账人机协同工作台 已启动：%s" % url)
    print(" 引擎：%s（%s）" % (ENGINE, "存在" if ENGINE.exists() else "缺失"))
    print(" 产物将写入：%s/<批次>/<流程目录>/" % OUT_BASE)
    print(" 停止：Ctrl+C    说明：所有数据只在本机，不上传任何外部服务")
    print("=" * 64)
    if a.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")


if __name__ == "__main__":
    main()
