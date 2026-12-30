#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selfcheck.py —— 开源仓库自带的最小自检（只用 Python 标准库）

用法（在仓库根目录）：
    python selfcheck.py

检查四件事：
  1. 环境：Python >= 3.9、引擎文件、12 个网页
  2. 结构：web_spec 里 11 个流程 / 60 个预设 / 50 条命令 / 8 个岗位
  3. 引擎：用 inbox/ 的演示数据真跑 8 条核心命令，核对关键数字
  4. 结论：全部通过退出码 0，否则 1

说明：作者完整环境的 85 项自检（58 个 skill + 多套样例）依赖 WorkBuddy skill 集，不在本仓库；
      本脚本是精简后的可独立运行版本。
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENGINE = ROOT / "skill" / "scripts" / "acct_core.py"
WEB = ROOT / "web"
INBOX = ROOT / "inbox"

results = []


def add(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", name, (" — " + str(detail)) if detail else ""))


def run(args):
    p = subprocess.run([sys.executable, str(ENGINE)] + [str(a) for a in args], cwd=str(ROOT),
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = p.stdout.strip()
    try:
        data = json.loads(out) if out else {}
    except Exception:
        i = out.find("{")
        try:
            data = json.loads(out[i:]) if i >= 0 else {}
        except Exception:
            data = {}
    return p.returncode, data


def main():
    # ---- 1) 环境 ----
    add("Python ≥ 3.9", sys.version_info >= (3, 9), sys.version.split()[0])
    add("引擎文件存在", ENGINE.exists(), str(ENGINE.relative_to(ROOT)))
    htmls = sorted(WEB.glob("*.html"))
    add("12 个网页（1 首页 + 11 流程）", len(htmls) == 12, "web/*.html = %d" % len(htmls))

    # ---- 2) 结构 ----
    sys.path.insert(0, str(ROOT))
    try:
        import web_spec as S
        nflow = len(S.FLOWS)
        npreset = sum(len(f["presets"]) for f in S.FLOWS)
        ncmd = len({p["cmd"] for f in S.FLOWS for p in f["presets"]})
        nrole = len(S.ROLES)
        add("web_spec：11 流程 / 60 预设 / 50 命令 / 8 岗位",
            (nflow, npreset, ncmd, nrole) == (11, 60, 50, 8),
            "%d / %d / %d / %d" % (nflow, npreset, ncmd, nrole))
    except Exception as e:  # pragma: no cover
        add("web_spec 可导入", False, repr(e))

    # ---- 3) 引擎真跑（临时目录，不污染仓库）----
    tmp = Path(tempfile.mkdtemp(prefix="acct_selfcheck_"))
    try:
        rc, d = run(["clean", INBOX / "演示01_来料台账_乱表.csv", "--date", "开票日期",
                     "--money", "金额,税额,价税合计", "--key", "发票号码",
                     "--required", "开票日期,发票号码", "--out", tmp / "10_clean"])
        ok = (rc == 0 and d.get("ok") and d.get("rows_in") == 16 and d.get("rows_ok") == 12
              and d.get("rows_abnormal") == 4
              and all(abs(t.get("diff", 0)) < 0.005 for t in d.get("totals", [])))
        add("clean：16 行 → 12 标准 + 4 异常，金额 diff=0", ok,
            "rows_in=%s ok=%s abnormal=%s" % (d.get("rows_in"), d.get("rows_ok"), d.get("rows_abnormal")))

        rc, d = run(["trial", "--opening", INBOX / "演示04_期初余额_2026-11.csv",
                     "--vouchers", INBOX / "演示05_记账凭证_2026-11_43张.csv", "--out", tmp / "06_report"])
        t = d.get("totals", {})
        ok = (rc == 0 and d.get("ok") and abs(t.get("ed", 0) - 1591048.60) < 0.01
              and abs(t.get("ed", 0) - t.get("ec", 1)) < 0.01)
        add("trial：43 张凭证试算，期末借贷 1,591,048.60", ok, "ed=%s ec=%s" % (t.get("ed"), t.get("ec")))

        rc, d = run(["vat", INBOX / "演示03_发票清单_2026-11.csv", "--entity", "small", "--rate", "0.01",
                     "--out", tmp / "07_tax"])
        add("vat：小规模 1% → 应纳 4,500",
            rc == 0 and d.get("ok") and abs(d.get("vat_payable", 0) - 4500) < 0.01,
            "vat_payable=%s" % d.get("vat_payable"))

        rc, d = run(["checks", "--trial", tmp / "06_report" / "06_科目余额表.csv",
                     "--pl", INBOX / "演示10_利润表_2026-11.csv", "--bs", INBOX / "演示11_资产负债表_2026-11.csv"])
        cks = d.get("checks", [])
        add("checks：三表勾稽 6/6",
            rc == 0 and d.get("ok") and len(cks) == 6 and all(c.get("ok") for c in cks),
            "%d/%d" % (sum(1 for c in cks if c.get("ok")), len(cks)))

        rc, d = run(["cit", "--pl", INBOX / "演示10_利润表_2026-11.csv", "--period", "2026-11",
                     "--entertainment", "2400", "--welfare", "0", "--salary", "41700", "--rd", "0",
                     "--advertising", "3000", "--prior-paid", "0", "--small-profit", "--out", tmp / "26_cit"])
        ok = (rc == 0 and d.get("ok") and abs(d.get("taxable_income", 0) - 32704.19) < 0.01
              and abs(d.get("tax_payable", 0) - 1635.21) < 0.01 and bool(d.get("small_profit_ok")))
        add("cit：应纳税所得额 32,704.19 × 5% = 1,635.21（小微）", ok,
            "taxable=%s tax=%s" % (d.get("taxable_income"), d.get("tax_payable")))

        rc, d = run(["iit", "--input", INBOX / "演示09_个税累计_2026-11.csv", "--period", "2026-11",
                     "--out", tmp / "38_iit"])
        add("iit：累计预扣 本月 467.50",
            rc == 0 and d.get("ok") and abs(d.get("total_current", 0) - 467.5) < 0.01,
            "total_current=%s" % d.get("total_current"))

        rc, d = run(["flow", "--contracts", INBOX / "演示14_合同台账_2026-11.csv",
                     "--invoices", INBOX / "演示16_发票台账_四流_2026-11.csv",
                     "--payments", INBOX / "演示15_付款流水_四流_2026-11.csv",
                     "--vouchers", INBOX / "演示17_凭证清单_四流_2026-11.csv", "--out", tmp / "35_flow"])
        ok = (rc == 0 and d.get("ok") and d.get("contracts") == 22
              and d.get("complete") == 4 and d.get("gaps") == 18)
        add("flow：22 份合同 → 4 完整 + 18 缺口", ok,
            "contracts=%s complete=%s gaps=%s" % (d.get("contracts"), d.get("complete"), d.get("gaps")))

        rc, d = run(["closecheck", "--checklist", INBOX / "演示19_月结清单_2026-11.csv",
                     "--records", INBOX / "演示20_月结完成记录_2026-11.csv", "--period", "2026-11",
                     "--out", tmp / "27_closecheck"])
        s = d.get("summary", {})
        add("closecheck：月结 12/12、证据齐、可关账",
            rc == 0 and d.get("ok") and d.get("can_close") is True
            and s.get("total") == 12 and s.get("done") == 12 and s.get("evidence_ok") == 12,
            "total=%s done=%s evidence_ok=%s can_close=%s"
            % (s.get("total"), s.get("done"), s.get("evidence_ok"), d.get("can_close")))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print("-" * 60)
    print("selfcheck：%d/%d 通过" % (passed, total))
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
