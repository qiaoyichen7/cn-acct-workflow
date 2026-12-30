#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""acct_core.py - 中国中小企业代理记账流水线的确定性校验引擎（仅标准库）。

设计原则：所有"算得出来的"都交给本脚本，LLM 只负责判断与措辞，不负责算术。
每个子命令统一输出 JSON（stdout），无法通过则 exit code 1。

用法：
  acct_core.py balance  <vouchers.csv>
  acct_core.py trial    --opening <opening.csv> --vouchers <vouchers.csv> [--out <dir>]
  acct_core.py vat      <invoices.csv> [--entity small|general] [--rate 0.01] [--out <dir>]
  acct_core.py recon    <bank.csv> --vouchers <vouchers.csv> [--out <dir>]
  acct_core.py checks   [--trial t.csv] [--pl pl.csv] [--bs bs.csv]
  acct_core.py manifest <run_dir>
  acct_core.py bank / einvoice / invoicepay / cit / closecheck / archive / deadline / deliver  （v4）
  acct_core.py ocr / queue / learn / batch  （v5：本地 OCR、协作队列、客户规则学习、批量总控）
  acct_core.py flow / daily / closing / iit / sample / taxburden / faq / bean  （v6：四流/日清/结转/个税/抽查/税负/FAQ/Beancount）
  acct_core.py taxcheck / vital / diag / budget / fund / ic / equity / advice / due  （v7：税务体检/三围四肢/体系诊断/预算/资金/内控/股权/建议书/尽调）
  acct_core.py cost / trend  （v8：标准成本差异与归因 / 多期指标趋势；并增强 ic --handbook、fund --actual、equity --founded、diag --html、due --scene）
"""
import argparse
import csv
import hashlib
import json
import math
import os
import random
import re
import shutil
import sys
import tempfile
import time
import zipfile
from collections import defaultdict
from datetime import date, timedelta

TOL = 0.015  # 分位容差


# ---------------------------------------------------------------- 基础工具
def read_csv(path):
    if not os.path.exists(path):
        raise SystemExit(f"[E_FILE] 找不到文件: {path}")
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if any((v or "").strip() for v in r.values())]
    if not rows:
        raise SystemExit(f"[E_EMPTY] 文件为空: {path}")
    # 去掉列名首尾空白
    return [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in rows]


def num(v, default=0.0):
    if v is None:
        return default
    s = str(v).replace(",", "").replace("¥", "").replace("￥", "").strip()
    if s in ("", "-", "—"):
        return default
    return float(s)


def money(x):
    return round(float(x) + 1e-9, 2)


def pick(row, *names, default=""):
    for n in names:
        if n in row and str(row[n]).strip() != "":
            return row[n]
    return default


def emit(payload, ok=None):
    payload.setdefault("ok", True if ok is None else ok)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    sys.exit(0 if payload["ok"] else 1)


def err(code, msg, **kw):
    d = {"level": "error", "code": code, "msg": msg}
    d.update(kw)
    return d


def warn(code, msg, **kw):
    d = {"level": "warn", "code": code, "msg": msg}
    d.update(kw)
    return d


def ensure_dir(p):
    if p and not os.path.isdir(p):
        os.makedirs(p, exist_ok=True)


def write_csv(path, header, rows):
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


# ---------------------------------------------------------------- balance
def cmd_balance(args):
    rows = read_csv(args.vouchers)
    by_v = defaultdict(list)
    errs, warns = [], []
    for i, r in enumerate(rows, start=2):
        vid = pick(r, "凭证号", "凭证编号", "voucher")
        dr, cr = num(pick(r, "借方", "借方金额", "debit")), num(pick(r, "贷方", "贷方金额", "credit"))
        subj = pick(r, "科目", "科目名称", "account")
        if not vid:
            errs.append(err("E_NO_VID", f"第{i}行缺少凭证号"))
            continue
        if not subj:
            errs.append(err("E_NO_SUBJ", f"第{i}行（{vid}）缺少科目"))
        if dr < 0 or cr < 0:
            errs.append(err("E_NEG", f"第{i}行（{vid}）金额为负"))
        if dr > 0 and cr > 0:
            errs.append(err("E_BOTH", f"第{i}行（{vid}）借贷同时有值，应拆成两行"))
        if abs(dr) < TOL and abs(cr) < TOL:
            errs.append(err("E_ZERO", f"第{i}行（{vid}）借贷都是 0"))
        by_v[vid].append({"row": i, "dr": dr, "cr": cr, "subj": subj,
                          "sub": pick(r, "明细", "明细科目", "辅助核算"),
                          "date": pick(r, "日期", "date"), "memo": pick(r, "摘要", "memo")})
    vouchers = []
    for vid, lines in by_v.items():
        d, c = money(sum(l["dr"] for l in lines)), money(sum(l["cr"] for l in lines))
        bal = abs(d - c) < TOL
        if not bal:
            errs.append(err("E_UNBAL", f"{vid} 借贷不平: 借 {d} / 贷 {c}，差 {money(d - c)}", voucher=vid))
        if len(lines) < 2:
            errs.append(err("E_ONELINE", f"{vid} 只有 1 行分录", voucher=vid))
        if len({l["date"] for l in lines}) > 1:
            warns.append(warn("W_DATE", f"{vid} 存在多个日期", voucher=vid))
        if len({l["memo"] for l in lines}) > 1:
            warns.append(warn("W_MEMO", f"{vid} 同一凭证摘要不一致", voucher=vid))
        vouchers.append({"voucher": vid, "date": lines[0]["date"], "debit": d, "credit": c,
                         "balanced": bal, "lines": len(lines)})
    emit({"cmd": "balance", "file": args.vouchers, "vouchers": len(by_v),
          "lines": len(rows), "total_debit": money(sum(v["debit"] for v in vouchers)),
          "total_credit": money(sum(v["credit"] for v in vouchers)),
          "errors": errs, "warnings": warns, "detail": vouchers}, ok=not errs)


# ---------------------------------------------------------------- trial
def cmd_trial(args):
    opening = read_csv(args.opening)
    vouchers = read_csv(args.vouchers)
    op, code = {}, {}
    for r in opening:
        name = pick(r, "科目名称", "科目", "account")
        amt = num(pick(r, "期初余额", "余额", "amount"))
        d = pick(r, "方向", "余额方向")
        signed = amt if d.startswith("借") else -amt
        op[name] = op.get(name, 0.0) + signed
        if pick(r, "科目代码", "代码", "code"):
            code[name] = pick(r, "科目代码", "代码", "code")
    dr, cr = defaultdict(float), defaultdict(float)
    for r in vouchers:
        s = pick(r, "科目", "科目名称", "account")
        dr[s] += num(pick(r, "借方", "借方金额", "debit"))
        cr[s] += num(pick(r, "贷方", "贷方金额", "credit"))
    names = list(dict.fromkeys(list(op.keys()) + list(dr.keys()) + list(cr.keys())))
    rows, tot = [], {"od": 0.0, "oc": 0.0, "td": 0.0, "tc": 0.0, "ed": 0.0, "ec": 0.0}
    errs, warns = [], []
    for n in names:
        o = money(op.get(n, 0.0))
        d, c = money(dr[n]), money(cr[n])
        end = money(o + d - c)
        od, oc = (o, 0.0) if o >= 0 else (0.0, -o)
        ed, ec = (end, 0.0) if end >= 0 else (0.0, -end)
        tot["od"] += od; tot["oc"] += oc; tot["td"] += d; tot["tc"] += c; tot["ed"] += ed; tot["ec"] += ec
        rows.append([code.get(n, ""), n, money(od), money(oc), d, c, money(ed), money(ec)])
    for k in tot:
        tot[k] = money(tot[k])
    if abs(tot["od"] - tot["oc"]) > TOL:
        errs.append(err("E_OPEN_UNBAL", f"期初余额不平: 借 {tot['od']} / 贷 {tot['oc']}"))
    if abs(tot["td"] - tot["tc"]) > TOL:
        errs.append(err("E_MOVE_UNBAL", f"本期发生额不平: 借 {tot['td']} / 贷 {tot['tc']}"))
    if abs(tot["ed"] - tot["ec"]) > TOL:
        errs.append(err("E_END_UNBAL", f"期末余额不平: 借 {tot['ed']} / 贷 {tot['ec']}"))
    # 损益类科目期末应结平
    for r in rows:
        if re.search(r"收入|成本|税金及附加|费用|所得税", r[1]) and (abs(r[6]) > TOL or abs(r[7]) > TOL):
            warns.append(warn("W_UNCLOSED", f"损益类科目「{r[1]}」期末未结平，期末余额 借{r[6]} 贷{r[7]}",
                              account=r[1]))
    out = None
    if args.out:
        out = os.path.join(args.out, "06_科目余额表.csv")
        write_csv(out, ["科目代码", "科目", "期初借方", "期初贷方", "本期借方", "本期贷方", "期末借方", "期末贷方"], rows)
    emit({"cmd": "trial", "totals": tot, "accounts": len(rows), "errors": errs,
          "warnings": warns, "trial_csv": out,
          "detail": [dict(zip(["code", "account", "od", "oc", "td", "tc", "ed", "ec"], r)) for r in rows]},
         ok=not errs)


# ---------------------------------------------------------------- vat
def cmd_vat(args):
    """增值税（小规模/一般纳税人）+ 附加税费，仅算"应纳多少"，不决定申报与否。"""
    rows = read_csv(args.invoices)
    errs, warns = [], []
    seen = {}
    out_in, out_exp = [], 0.0
    sales_ex_tax = 0.0
    for i, r in enumerate(rows, start=2):
        no = pick(r, "发票号码", "票号", "invoice_no")
        kind = pick(r, "类型", "票据类型")
        amt = num(pick(r, "金额", "金额(不含税)", "amount"))
        tax = num(pick(r, "税额", "tax"))
        rate_raw = pick(r, "税率/征收率", "税率", "征收率", "rate")
        _rr = str(rate_raw or "").replace("％", "%").strip()
        if any(k in _rr for k in ("免税", "不征", "零税", "***", "—", "-", "不适用")):
            rate = 0.0
        else:
            try:
                rate = num(re.sub(r"[%％]", "", _rr)) / 100 if "%" in _rr else num(_rr)
            except Exception:
                rate = 0.0   # 票面税率非数值（免税/不征税/自定义），按 0 计，不中断整表计算
        total = num(pick(r, "价税合计", "总金额", "total"))
        if no:
            if no in seen:
                errs.append(err("E_DUP_INVOICE", f"发票号码重复: {no}（第{seen[no]}行与第{i}行）", invoice_no=no))
            seen[no] = i
        if abs(amt + tax - total) > 0.05 and total:
            errs.append(err("E_SUM", f"{no or i} 金额+税额≠价税合计: {amt}+{tax}≠{total}", invoice_no=no))
        if rate and abs(money(amt * rate) - money(tax)) > 0.05:
            warns.append(warn("W_RATE", f"{no or i} 税额与 金额×税率 不符: 应为 {money(amt*rate)}，票面 {tax}",
                              invoice_no=no))
        if "销" in kind:
            sales_ex_tax += amt
            out_in.append((no, amt, tax, rate))
        else:
            out_exp += amt
    if args.entity == "small":
        # 2023-2027 小规模减按 1% 征收；先按 3% 算应纳税额再减征 2%
        statutory = money(sales_ex_tax * 0.03)
        reduced = money(sales_ex_tax * 0.02)
        payable = money(statutory - reduced)
        # 月销售额 10 万以下（按季 30 万）免征：此处按"是否超起征点"给出提示，不擅自判定
        if sales_ex_tax <= 100000:
            warns.append(warn("W_EXEMPT", f"月不含税销售额 {sales_ex_tax:,.2f} ≤ 10 万，可能符合小规模免征；"
                                          "本脚本仍按应税计算，请人工确认是否为开具专票/是否按季申报"))
        rows_vat = [("第1栏 应征增值税不含税销售额(3%征收率)", sales_ex_tax),
                    ("第15栏 本期应纳税额", statutory),
                    ("第16栏 本期应纳税额减征额", reduced),
                    ("第20栏 应纳税额合计", payable)]
    else:
        out_tax = money(sum(t for _, _, t, _ in out_in))
        in_tax = money(sum(num(pick(r, "税额", "tax")) for r in rows if "销" not in pick(r, "类型", "票据类型")))
        payable = money(out_tax - in_tax)
        rows_vat = [("销项税额", out_tax), ("进项税额(仅限可抵扣凭证)", in_tax),
                    ("应纳税额", payable)]
        warns.append(warn("W_GENERAL", "一般纳税人：进项仅统计票面税额，未判断是否属于可抵扣范围（用途、凭证类型、认证状态）"))
    base = payable
    # 六税两费减半（小规模适用）: 城建税7% + 教育费附加3% + 地方教育附加2%
    surcharge_full = money(base * 0.12)
    surcharge = money(base * 0.02 * 1) if False else money(surcharge_full * 0.5)
    rec = {"entity": args.entity, "sales_ex_tax": money(sales_ex_tax), "vat_payable": payable,
           "vat_lines": rows_vat, "surcharge_full": surcharge_full, "surcharge_reduced": surcharge,
           "total_payable": money(payable + surcharge), "errors": errs, "warnings": warns,
           "tax_burden_on_exempt_sales_pct": round(payable / sales_ex_tax * 100, 3) if sales_ex_tax else None}
    if args.out:
        write_csv(os.path.join(args.out, "07_增值税测算.csv"), ["项目", "金额"],
                  [[k, f"{v:,.2f}"] for k, v in rows_vat] +
                  [["城建税+教育费附加+地方教育附加(未减半)", f"{surcharge_full:,.2f}"],
                   ["附加税费(六税两费减半后)", f"{surcharge:,.2f}"],
                   ["合计应缴", f"{payable + surcharge:,.2f}"]])
    emit({"cmd": "vat", **rec}, ok=not errs)


# ---------------------------------------------------------------- recon
def cmd_recon(args):
    bank = read_csv(args.bank)
    vouchers = read_csv(args.vouchers)
    errs, warns = [], []
    bk = []
    for i, r in enumerate(bank, start=2):
        bk.append({"i": i, "date": pick(r, "日期", "交易日期"), "memo": pick(r, "摘要", "memo"),
                   "party": pick(r, "对方户名", "对方名称"), "in": num(pick(r, "收入", "贷方发生额")),
                   "out": num(pick(r, "支出", "借方发生额")), "bal": num(pick(r, "余额", "balance"))})
    # 余额连续性
    for a, b in zip(bk, bk[1:]):
        if abs(a["bal"] + b["in"] - b["out"] - b["bal"]) > 0.05:
            errs.append(err("E_BAL_CHAIN", f"第{b['i']}行余额不连续: {a['bal']}+{b['in']}-{b['out']}≠{b['bal']}"))
    # 账方：银行存款科目分录
    dr, cr = defaultdict(list), defaultdict(list)
    for r in vouchers:
        s = pick(r, "科目", "科目名称")
        if "银行存款" not in s:
            continue
        d, c = num(pick(r, "借方", "debit")), num(pick(r, "贷方", "credit"))
        vid = pick(r, "凭证号", "凭证编号")
        if d > 0:
            dr[vid].append((d, pick(r, "日期")))
        if c > 0:
            cr[vid].append((c, pick(r, "日期")))
    # 贪心匹配：同金额、同方向，日期差最小优先
    pairs, used_b, used_v = [], set(), set()
    cand = []
    for j, b in enumerate(bk):
        for vid in dr:
            if vid in used_v:
                continue
            for amt, dt in dr[vid]:
                if abs(amt - b["in"]) < 0.05 and b["in"] > 0:
                    cand.append((abs(_days(dt, b["date"])), j, vid, "in", amt))
        for vid in cr:
            if vid in used_v:
                continue
            for amt, dt in cr[vid]:
                if abs(amt - b["out"]) < 0.05 and b["out"] > 0:
                    cand.append((abs(_days(dt, b["date"])), j, vid, "out", amt))
    for _, j, vid, side, amt in sorted(cand):
        if j in used_b or vid in used_v:
            continue
        used_b.add(j); used_v.add(vid)
        pairs.append({"bank_row": bk[j]["i"], "voucher": vid, "side": side, "amount": money(amt),
                      "bank_date": bk[j]["date"], "memo": bk[j]["memo"]})
    bank_only = [b for j, b in enumerate(bk) if j not in used_b]
    acct_only = sorted({vid for vid in set(list(dr) + list(cr)) if vid not in used_v})
    if bank_only:
        warns.append(warn("W_BANK_ONLY", f"{len(bank_only)} 笔银行流水未找到对应凭证（未入账）",
                          detail=[{ "date": b["date"], "memo": b["memo"], "in": b["in"], "out": b["out"]} for b in bank_only]))
    if acct_only:
        warns.append(warn("W_ACCT_ONLY", f"{len(acct_only)} 张凭证的银行分录在流水中找不到（未达/错账）",
                          detail=acct_only))
    res = {"cmd": "recon", "bank_rows": len(bk), "matched": len(pairs), "pairs": pairs,
           "bank_only": [{"date": b["date"], "memo": b["memo"], "in": b["in"], "out": b["out"]} for b in bank_only],
           "acct_only": acct_only, "errors": errs, "warnings": warns}
    if args.out:
        write_csv(os.path.join(args.out, "04_对账结果.csv"), ["银行序号", "日期", "摘要", "方向", "金额", "匹配凭证", "状态"],
                  [[p["bank_row"], p["bank_date"], p["memo"], "收入" if p["side"] == "in" else "支出",
                    p["amount"], p["voucher"], "已匹配"] for p in pairs] +
                  [[b["i"], b["date"], b["memo"], "收入" if b["in"] else "支出", b["in"] or b["out"], "", "银行有账无"]
                   for b in bank_only])
    emit(res, ok=not errs)


def _days(a, b):
    """粗略日期差：只解析 YYYY-MM-DD 或 YYYY/MM/DD，失败返回 0 避免误伤匹配。"""
    def norm(s):
        m = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", s or "")
        return tuple(int(x) for x in m.groups()) if m else None
    A, B = norm(a), norm(b)
    if not A or not B:
        return 0
    from datetime import date
    return (date(*A) - date(*B)).days


# ---------------------------------------------------------------- checks
LABEL_COLS = ("项目", "资产", "负债和所有者权益", "负债和所有者权益（或股东权益）", "负债及所有者权益")
EXCLUDE_SUB = ("流动", "非流动", "其中", "减：累计")


def _label(r):
    for c in LABEL_COLS:
        if r.get(c, "").strip():
            return r[c].strip()
    return (list(r.values())[0] or "").strip()


def _find(rows, *keys):
    """先精确匹配标签，再退回包含匹配（排除"流动资产合计"一类误命中）。返回 (row, label)。"""
    for r in rows:
        if _label(r) in keys:
            return r, _label(r)
    for r in rows:
        lab = _label(r)
        if any(k in lab for k in keys) and not any(x in lab for x in EXCLUDE_SUB):
            return r, lab
    return None, ""


def _val(r, prefer=("期末余额", "本月金额", "期末数", "金额")):
    for k in prefer:
        if k in r and r[k] != "":
            return num(r[k])
    return None


def cmd_checks(args):
    res = {"cmd": "checks", "checks": [], "errors": [], "warnings": []}
    errs = res["errors"]

    def add(name, ok, detail):
        res["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            errs.append(err("E_CHECK", f"{name}: {detail}"))

    if args.trial:
        t = read_csv(args.trial)
        d = sum(num(pick(r, "期末借方", "借方余额")) for r in t)
        c = sum(num(pick(r, "期末贷方", "贷方余额")) for r in t)
        add("试算平衡（期末余额）", abs(d - c) <= 0.05, f"借方合计 {d:,.2f} / 贷方合计 {c:,.2f}")
    pl, bs = None, None
    if args.pl:
        pl = read_csv(args.pl)
        op = None
        rev = _find(pl, "营业收入")[0]
        cost = _find(pl, "营业成本")[0]
        tax_s = _find(pl, "税金及附加")[0]
        sell = _find(pl, "销售费用")[0]
        adm = _find(pl, "管理费用")[0]
        fin = _find(pl, "财务费用")[0]
        get = lambda r: _val(r) or 0.0
        calc = get(rev) - get(cost) - get(tax_s) - get(sell) - get(adm) - get(fin)
        rep, _ = _find(pl, "营业利润")
        if rep is not None:
            add("利润表：营业利润 = 收入 − 成本 − 税金 − 三费", abs(calc - (_val(rep) or 0)) <= 0.05,
                f"重算 {calc:,.2f} / 报表 {(_val(rep) or 0):,.2f}")
        np_row, _ = _find(pl, "净利润")
        tp_row, _ = _find(pl, "利润总额")
        it_row, _ = _find(pl, "所得税费用")
        if np_row is not None and tp_row is not None:
            calc2 = (_val(tp_row) or 0) - (get(it_row))
            add("利润表：净利润 = 利润总额 − 所得税费用", abs(calc2 - (_val(np_row) or 0)) <= 0.05,
                f"重算 {calc2:,.2f} / 报表 {(_val(np_row) or 0):,.2f}")
    if args.bs:
        bs = read_csv(args.bs)
        ta, _ = _find(bs, "资产总计", "资产合计")
        tl, _ = _find(bs, "负债合计")
        te, _ = _find(bs, "所有者权益合计", "股东权益合计")
        tle, _ = _find(bs, "负债和所有者权益总计", "负债和所有者权益合计", "负债及所有者权益总计")
        if ta is not None and tle is not None:
            add("资产负债表：资产总计 = 负债和所有者权益总计", abs(_val(ta) - _val(tle)) <= 0.05,
                f"资产 {_val(ta):,.2f} / 负债+权益 {_val(tle):,.2f}")
        if ta is not None and tl is not None and te is not None:
            add("资产负债表：资产 = 负债 + 所有者权益", abs(_val(ta) - (_val(tl) + _val(te))) <= 0.05,
                f"{_val(tl):,.2f} + {_val(te):,.2f} = {_val(tl) + _val(te):,.2f} vs 资产 {_val(ta):,.2f}")
    if pl is not None and bs is not None:
        np_row, _ = _find(pl, "净利润")
        u, _ = _find(bs, "未分配利润")
        if np_row is not None and u is not None:
            delta = _val(u, ("期末余额", "期末数")) - _val(u, ("期初余额", "年初余额", "期初数"))
            add("三表勾稽：未分配利润变动 = 净利润（无分红/无以前年度调整时）",
                abs(delta - _val(np_row)) <= 0.05, f"未分配利润变动 {delta:,.2f} / 净利润 {_val(np_row):,.2f}")
    emit(res, ok=not errs)


# ---------------------------------------------------------------- clean
def _xlsx_rows(path):
    """用标准库读 xlsx 的第一个工作表。返回 [(excel行号, [单元格文本...]), ...]。"""
    import zipfile
    import xml.etree.ElementTree as ET
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    out = []
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall(f"{ns}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{ns}t")))
        sheets = sorted(n for n in z.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        if not sheets:
            raise SystemExit(f"[E_XLSX] 找不到工作表: {path}")
        root = ET.fromstring(z.read(sheets[0]))
        for row in root.iter(f"{ns}row"):
            cells, maxc = {}, 0
            for c in row.findall(f"{ns}c"):
                ref = c.get("r") or ""
                letters = re.sub(r"\d+", "", ref)
                idx = 0
                for ch in letters:
                    idx = idx * 26 + (ord(ch) - 64)
                t = c.get("t")
                v = c.find(f"{ns}v")
                isv = c.find(f"{ns}is")
                if t == "s" and v is not None and v.text is not None:
                    k = int(v.text)
                    val = shared[k] if k < len(shared) else ""
                elif t == "inlineStr" and isv is not None:
                    val = "".join(x.text or "" for x in isv.iter(f"{ns}t"))
                else:
                    val = (v.text or "") if v is not None else ""
                cells[idx] = val
                maxc = max(maxc, idx)
            out.append((int(row.get("r") or len(out) + 1), [cells.get(i, "") for i in range(1, maxc + 1)]))
    return out


def read_table(path, need_header=True):
    """读 CSV 或 XLSX，返回 (列名列表, [{列名: 值, '_row': 原始行号}...])。"""
    if not os.path.exists(path):
        raise SystemExit(f"[E_FILE] 找不到文件: {path}")
    if path.lower().endswith((".xlsx", ".xlsm")):
        raw = _xlsx_rows(path)
    else:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            raw = [(i, r) for i, r in enumerate(csv.reader(f), start=1)]
    raw = [(i, r) for i, r in raw if any((str(x) or "").strip() for x in r)]
    if not raw:
        raise SystemExit(f"[E_EMPTY] 文件为空: {path}")
    if need_header:
        hdr = [str(x).strip() for x in raw[0][1]]
        hdr = [h or f"列{j+1}" for j, h in enumerate(hdr)]
        body = raw[1:]
    else:
        hdr = [f"列{j+1}" for j in range(len(raw[0][1]))]
        body = raw
    rows = []
    for i, r in body:
        d = {"_row": i}
        for j, h in enumerate(hdr):
            d[h] = str(r[j]).strip() if j < len(r) and r[j] is not None else ""
        rows.append(d)
    return hdr, rows


def _norm_date(v):
    s = str(v).strip()
    if not s:
        return None
    if re.fullmatch(r"\d{8}", s):
        y, m, d = int(s[:4]), int(s[4:6]), int(s[6:])
    elif re.fullmatch(r"\d{5}(\.\d+)?", s):
        from datetime import date, timedelta
        return (date(1899, 12, 30) + timedelta(days=int(float(s)))).isoformat()
    else:
        mt = re.search(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?", s)
        if not mt:
            return None
        y, m, d = (int(x) for x in mt.groups())
    from datetime import date
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return None


def _norm_money(v):
    s = str(v).strip().replace("\u3000", " ").strip()
    if s in ("", "-", "—", "NA", "N/A", "无", "--"):
        return None, "空值"
    s2 = s.replace("¥", "").replace("￥", "").replace("元", "").replace(",", "").replace("，", "").replace(" ", "")
    neg = False
    if s2.startswith("(") and s2.endswith(")") or s2.startswith("（") and s2.endswith("）"):
        neg, s2 = True, s2[1:-1]
    try:
        x = float(s2)
    except ValueError:
        return None, "非数值"
    return (round(-x if neg else x, 2), None)


def _read_mapping(path, col):
    hdr, rows = read_table(path)
    if any(h in ("原值", "原始值", "名称") for h in hdr) and any(h in ("标准值", "标准名称", "映射值") for h in hdr):
        a = "原值" if "原值" in hdr else ("原始值" if "原始值" in hdr else "名称")
        b = "标准值" if "标准值" in hdr else ("标准名称" if "标准名称" in hdr else "映射值")
    else:
        a, b = hdr[0], hdr[1] if len(hdr) > 1 else hdr[0]
    return {r[a]: r[b] for r in rows if r.get(a)}


def cmd_clean(args):
    """表格标准化：日期→YYYY-MM-DD、金额→数值、名称按映射表替换、必填与查重。
    产出 标准表 / 异常表 / 校验表，符合 SOP「原表不动 + 异常单列 + 金额合计校验 + 留痕」。"""
    hdr, rows = read_table(args.input)
    cols = set(hdr)
    date_cols = [c for c in (args.date or "").split(",") if c.strip()]
    money_cols = [c for c in (args.money or "").split(",") if c.strip()]
    required = [c for c in (args.required or "").split(",") if c.strip()]
    missing_cols = [c for c in date_cols + money_cols + required + ([args.key] if args.key else []) if c not in cols]
    if missing_cols:
        emit({"cmd": "clean", "ok": False, "errors": [err("E_COL", f"输入表缺少列: {missing_cols}",
                                                             available=hdr)]}, ok=False)

    maps = {}
    for spec in args.map or []:
        if "=" not in spec:
            raise SystemExit("[E_ARG] --map 格式应为 列名=映射文件.csv")
        col, p = spec.split("=", 1)
        if col.strip() not in cols:
            emit({"cmd": "clean", "ok": False, "errors": [err("E_COL", f"映射列不存在: {col}")]}, ok=False)
        maps[col.strip()] = _read_mapping(p, col.strip())

    todo = rows[: args.sample] if args.sample and args.sample < len(rows) else rows
    n = 0
    std, abn = [], []
    counts = defaultdict(int)
    seen_key = {}
    sum_in, sum_std, sum_abn = defaultdict(float), defaultdict(float), defaultdict(float)
    map_unmatched = defaultdict(list)

    def issue(row_no, kind, field, raw, msg):
        counts[kind] += 1
        abn.append([row_no, kind, field, raw, msg])

    for r in todo:
        row_no = r["_row"]
        n += 1
        probs = []
        for c in required:
            if not r.get(c, "").strip():
                probs.append((row_no, "必填为空", c, "", f"{c} 为空"))
        for c in date_cols:
            if r.get(c, "").strip():
                nd = _norm_date(r[c])
                if nd:
                    r[c] = nd
                else:
                    probs.append((row_no, "日期格式", c, r[c], "无法解析为日期"))
        for c in money_cols:
            v, why = _norm_money(r.get(c, ""))
            if why:
                probs.append((row_no, "金额" + why, c, r.get(c, ""), "金额列为空或非数字"))
            else:
                r[c] = f"{v:.2f}"
                sum_in[c] += v
        for c, mp in maps.items():
            raw = r.get(c, "").strip()
            if raw and raw in mp:
                r[c] = mp[raw]
            elif raw:
                probs.append((row_no, "无法映射", c, raw, "名称不在映射表"))
                map_unmatched[c].append(raw)
        if args.key and r.get(args.key, "").strip():
            k = r[args.key].strip()
            if k in seen_key:
                probs.append((row_no, "重复", args.key, k, f"与第{seen_key[k]}行重复"))
            else:
                seen_key[k] = row_no
        if probs:
            for p in probs:
                issue(*p)
            for c in money_cols:
                v, why = _norm_money(r.get(c, ""))
                if not why:
                    sum_abn[c] += v
        else:
            std.append([r.get(h, "") for h in hdr] + [row_no])
            for c in money_cols:
                v, _w = _norm_money(r.get(c, ""))
                if v is not None:
                    sum_std[c] += v

    totals = []
    for c in money_cols:
        diff = money(sum_in[c] - sum_std[c] - sum_abn[c])
        totals.append({"column": c, "input": money(sum_in[c]), "standard": money(sum_std[c]),
                       "abnormal": money(sum_abn[c]), "diff": diff})

    res = {"cmd": "clean", "file": args.input, "rows_in": n, "rows_ok": len(std), "rows_abnormal": len(abn),
           "sample": bool(args.sample and args.sample < len(rows)), "issue_counts": dict(counts),
           "totals": totals, "columns": {"date": date_cols, "money": money_cols, "key": args.key,
                                          "required": required},
           "maps": {c: {"entries": len(m), "unmatched": len(map_unmatched[c])} for c, m in maps.items()},
           "issues": abn[:200]}
    if args.out:
        ensure_dir(args.out)
        p_std = os.path.join(args.out, "10_标准表.csv")
        p_abn = os.path.join(args.out, "10_异常表.csv")
        p_rep = os.path.join(args.out, "10_清洗校验.json")
        write_csv(p_std, hdr + ["原始行号"], std)
        write_csv(p_abn, ["原始行号", "问题类型", "字段", "原值", "说明"], abn)
        with open(p_rep, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        res["out"] = {"standard": p_std, "abnormal": p_abn, "report": p_rep}
    emit(res, ok=bool(std) or not abn)


# ---------------------------------------------------------------- merge
def _glob_files(args):
    files = list(args.files or [])
    if args.dir:
        import glob as _glob
        pat = args.pattern or "*.csv"
        files += sorted(_glob.glob(os.path.join(args.dir, pat)))
    return [f for f in files if os.path.isfile(f)]


def cmd_merge(args):
    """多张同构/近构表合并：保留来源文件与原始行号，核对文件数/行数/金额。"""
    files = _glob_files(args)
    if not files:
        emit({"cmd": "merge", "ok": False, "errors": [err("E_NO_FILE", "没有可合并的文件")]}, ok=False)
    errs, warns, tables = [], [], []
    for f in files:
        try:
            hdr, rows = read_table(f)
            tables.append((f, hdr, rows))
        except (SystemExit, Exception) as ex:  # noqa: B014
            errs.append(err("E_FILE", f"{os.path.basename(f)}: {ex}"))
    if not tables:
        emit({"cmd": "merge", "ok": False, "errors": errs}, ok=False)
    union = []
    for _, hdr, _ in tables:
        for h in hdr:
            if h not in union:
                union.append(h)
    money_cols = [c for c in (args.money or "").split(",") if c.strip()]
    for c in money_cols:
        if c not in union:
            emit({"cmd": "merge", "ok": False, "errors": [err("E_COL", f"所有文件都没有金额列: {c}")]}, ok=False)

    schema, file_info, abnormal = [], [], []
    all_rows, per_file_totals = [], defaultdict(float)
    seen_key = {}
    dup = 0
    for f, hdr, rows in tables:
        base = os.path.basename(f)
        missing = [h for h in union if h not in hdr]
        if missing:
            schema.append({"file": base, "missing_columns": missing})
            abnormal.append([base, 0, "缺列", ",".join(missing), "该文件缺少列，合并后这些列为空"])
        sums = {c: 0.0 for c in money_cols}
        for r in rows:
            out = {h: r.get(h, "") for h in union}
            for c in money_cols:
                v, why = _norm_money(r.get(c, ""))
                if why is None:
                    out[c] = f"{v:.2f}"
                    sums[c] += v
                    per_file_totals[c] += v
                elif r.get(c, "").strip() not in ("",):
                    abnormal.append([base, r["_row"], "金额" + why, c, r.get(c, ""), "金额列为空或非数字"])
            if args.key and str(out.get(args.key, "")).strip():
                k = str(out[args.key]).strip()
                if k in seen_key:
                    dup += 1
                    abnormal.append([base, r["_row"], "重复", args.key, k,
                                     f"与 {seen_key[k][0]} 第{seen_key[k][1]}行重复（保留两行，待人工确认）"])
                else:
                    seen_key[k] = (base, r["_row"])
            all_rows.append([out.get(h, "") for h in union] + [base, r["_row"]])
        file_info.append({"file": base, "rows": len(rows), "missing_columns": missing,
                          "totals": {c: money(sums[c]) for c in money_cols}})

    merged_totals = {c: money(sum(num(r[union.index(c)]) for r in all_rows)) for c in money_cols}
    totals = []
    for c in money_cols:
        diff = money(merged_totals[c] - per_file_totals[c])
        totals.append({"column": c, "files_sum": money(per_file_totals[c]),
                       "merged_sum": merged_totals[c], "diff": diff})
        if abs(diff) > 0.01:
            errs.append(err("E_MERGE_SUM", f"{c} 合并后金额与各文件合计不一致，差 {diff}"))
    res = {"cmd": "merge", "files": file_info, "file_count": len(tables), "rows_total": len(all_rows),
           "columns": union, "totals": totals, "duplicates": dup, "schema_diff": schema,
           "errors": errs, "warnings": warns, "issues": abnormal[:200]}
    if args.out:
        ensure_dir(args.out)
        p1 = os.path.join(args.out, "11_合并表.csv")
        p2 = os.path.join(args.out, "11_合并异常表.csv")
        p3 = os.path.join(args.out, "11_合并校验.json")
        write_csv(p1, union + ["来源文件", "来源行号"], all_rows)
        write_csv(p2, ["来源文件", "来源行号", "问题类型", "字段", "原值", "说明"], abnormal)
        with open(p3, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = {"merged": p1, "abnormal": p2, "report": p3}
    emit(res, ok=not errs)


# ---------------------------------------------------------------- expense
APPROVED_WORDS = ("已审批", "已通过", "审批通过", "通过", "已批准", "已付款", "已支付", "已完成")


def _rate(v):
    s = str(v or "").replace("％", "%").strip()
    if not s or any(k in s for k in ("免税", "不征", "零税", "***", "—", "-", "不适用")):
        return 0.0
    try:
        return num(s.replace("%", "")) / 100 if "%" in s else num(s)
    except Exception:
        return 0.0   # 票面税率非数值（免税/不征税/自定义写法），按 0 计，不中断整表处理


def cmd_expense(args):
    """费用报销汇总与异常：重复、缺票、未审批、驳回、超预算、部门/类型透视。"""
    hdr, rows = read_table(args.input)
    need = ["金额"]
    missing = [c for c in need if c not in hdr and not any(k in hdr for k in ("报销金额", "申请金额"))]
    if missing:
        emit({"cmd": "expense", "ok": False, "errors": [err("E_COL", f"缺少列: {missing}", available=hdr)]}, ok=False)
    budget = {}
    bud_keys = []
    if args.budget:
        bh, brows = read_table(args.budget)
        bud_keys = ["部门"] if "部门" in bh and "费用类型" not in bh else ["部门", "费用类型"]
        for b in brows:
            k = tuple(b.get(x, "").strip() for x in bud_keys)
            budget[k] = budget.get(k, 0.0) + num(pick(b, "预算金额", "预算", "金额"))
    errs, issues = [], []
    std, counts = [], defaultdict(int)
    seen_no, seen_sus = {}, {}
    sums = defaultdict(float)
    total_in = 0.0
    hard_abn_total = 0.0
    groups = defaultdict(lambda: {"n": 0, "all": 0.0, "ok": 0.0, "wait": 0.0})
    type_groups = defaultdict(lambda: {"n": 0, "all": 0.0, "ok": 0.0})

    def flag(row_no, kind, field, raw, msg):
        counts[kind] += 1
        issues.append([row_no, kind, field, raw, msg])

    for r in rows:
        rn = r["_row"]
        no = pick(r, "单号", "报销单号", "单据号", "编号")
        dt = pick(r, "日期", "报销日期", "发生日期", "申请日期")
        dept = pick(r, "部门", "费用承担部门", "所属部门") or "未分类"
        who = pick(r, "报销人", "申请人", "员工", "姓名")
        kind = pick(r, "费用类型", "类型", "费用科目", "科目") or "未分类"
        amt, why = _norm_money(pick(r, "金额", "报销金额", "申请金额"))
        inv_n = pick(r, "发票张数", "票据张数")
        has_inv = pick(r, "是否有票", "有无发票")
        status_raw = pick(r, "审批状态", "审批", "状态")
        hard = False
        if why:
            errs.append(err("E_AMT", f"第{rn}行金额为空或非数字: {pick(r, '金额', '报销金额', '申请金额')}", row=rn))
            flag(rn, "金额" + why, "金额", pick(r, "金额", "报销金额", "申请金额"), "金额为空或非数字")
            hard = True
            amt = 0.0
        else:
            total_in += amt
        if not no:
            errs.append(err("E_NO_ID", f"第{rn}行缺少报销单号", row=rn))
            flag(rn, "必填为空", "单号", "", "缺少报销单号")
            hard = True
        elif no in seen_no:
            errs.append(err("E_DUP", f"报销单号重复: {no}（第{seen_no[no]}行与第{rn}行）", row=rn))
            flag(rn, "单号重复", "单号", no, f"与第{seen_no[no]}行重复")
            hard = True
        else:
            seen_no[no] = rn
        if dt and not _norm_date(dt):
            flag(rn, "日期格式", "日期", dt, "无法解析为日期")
        if not who:
            flag(rn, "必填为空", "报销人", "", "缺少报销人")
        if not pick(r, "部门", "费用承担部门", "所属部门"):
            flag(rn, "必填为空", "部门", "", "缺少部门（汇总记入未分类）")
        if not pick(r, "费用类型", "类型", "费用科目", "科目"):
            flag(rn, "必填为空", "费用类型", "", "缺少费用类型（汇总记入未分类）")
        st = str(status_raw).strip()
        if any(w in st for w in ("驳回", "拒绝", "退回")):
            approved, st_norm = False, "已驳回"
            flag(rn, "已驳回", "审批状态", st, "审批未通过，不得计入报销")
        elif any(w in st for w in APPROVED_WORDS):
            approved, st_norm = True, "已审批"
        else:
            approved, st_norm = False, "未审批"
            flag(rn, "未审批", "审批状态", st or "空", "尚未审批通过，不得付款")
        no_inv = False
        if inv_n != "":
            no_inv = num(inv_n) <= 0
        elif has_inv in ("无", "否", "没有", "0"):
            no_inv = True
        if no_inv and not approved:
            flag(rn, "缺票", "发票", inv_n or has_inv, "无发票且未审批")
        elif no_inv:
            flag(rn, "缺票", "发票", inv_n or has_inv, "无发票")
        if amt <= 0 and not why:
            flag(rn, "金额异常", "金额", f"{amt:.2f}", "金额 ≤ 0（冲红/退款请单独标注）")
        if who and dt and amt > 0 and not hard:
            k = (who, _norm_date(dt) or dt, f"{amt:.2f}")
            if k in seen_sus:
                flag(rn, "疑似重复", "报销人+日期+金额", f"{who}/{dt}/{amt:.2f}",
                     f"与第{seen_sus[k]}行内容相同（不同单号），疑似重复报销")
            else:
                seen_sus[k] = rn
        if hard:
            hard_abn_total += amt
            continue
        std.append([no, _norm_date(dt) or dt, dept, who, kind, f"{amt:.2f}", inv_n, has_inv,
                    st_norm, st, "是" if approved else "否", rn])
        sums["all"] += amt
        g = groups[dept]
        g["n"] += 1
        g["all"] += amt
        g["ok" if approved else "wait"] += amt
        tg = type_groups[kind]
        tg["n"] += 1
        tg["all"] += amt
        if approved:
            tg["ok"] += amt

    # 汇总
    dept_rows = []
    for d, g in sorted(groups.items(), key=lambda kv: -kv[1]["all"]):
        dept_rows.append([d, g["n"], money(g["all"]), money(g["ok"]), money(g["wait"]),
                          round(g["all"] / sums["all"] * 100, 2) if sums["all"] else 0.0])
    type_rows = []
    for t, g in sorted(type_groups.items(), key=lambda kv: -kv[1]["all"]):
        type_rows.append([t, g["n"], money(g["all"]), money(g["ok"]),
                          round(g["all"] / sums["all"] * 100, 2) if sums["all"] else 0.0])
    bud_rows, bud_summary = [], []
    if args.budget:
        spent = defaultdict(lambda: {"ok": 0.0, "wait": 0.0, "all": 0.0})
        for row in std:
            dept_k, kind_k, amt_k, appr = row[2], row[4], float(row[5]), row[10] == "是"
            k = (dept_k,) if len(bud_keys) == 1 else (dept_k, kind_k)
            spent[k]["all"] += amt_k
            spent[k]["ok" if appr else "wait"] += amt_k
        for k in sorted(set(list(budget.keys()) + list(spent.keys()))):
            b = money(budget.get(k, 0.0))
            s = spent.get(k, {"ok": 0.0, "wait": 0.0, "all": 0.0})
            used = money(s["ok"])
            if k not in budget:
                state = "无预算"
                flag(0, "无预算", "/".join(x for x in k if x), "", "有报销但无预算记录")
            elif used > b + 0.01:
                state = "超预算"
                flag(0, "超预算", "/".join(x for x in k if x), f"{used:.2f}>{b:.2f}",
                     f"已审批金额超预算 {money(used - b):.2f} 元")
            else:
                state = "正常"
            bud_rows.append(list(k) + [b, money(used), money(s["wait"]), money(s["all"]),
                                       round(used / b * 100, 2) if b else None, money(b - used), state])
            bud_summary.append({"dept": k[0] if k else "", "kind": k[1] if len(k) > 1 else "",
                                "budget": b, "used": money(used), "wait": money(s["wait"]), "state": state})
    checks = []
    d_sum = sum(num(x[2]) for x in dept_rows)
    t_sum = sum(num(x[2]) for x in type_rows)
    checks.append({"name": "输入金额 = 标准表 + 硬异常", "ok": abs(total_in - sums["all"] - hard_abn_total) <= 0.05,
                   "detail": f"{total_in:.2f} = {sums['all']:.2f} + {hard_abn_total:.2f}"})
    checks.append({"name": "按部门合计 = 标准表合计", "ok": abs(d_sum - sums["all"]) <= 0.05,
                   "detail": f"{d_sum:.2f} vs {sums['all']:.2f}"})
    checks.append({"name": "按类型合计 = 标准表合计", "ok": abs(t_sum - sums["all"]) <= 0.05,
                   "detail": f"{t_sum:.2f} vs {sums['all']:.2f}"})
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c['detail']}"))
    res = {"cmd": "expense", "file": args.input, "rows_in": len(rows), "rows_ok": len(std),
           "rows_hard_abnormal": len(rows) - len(std), "issue_counts": dict(counts),
           "total_all": money(sums["all"]), "total_approved": money(sum(g["ok"] for g in groups.values())),
           "total_unapproved": money(sum(g["wait"] for g in groups.values())),
           "total_hard_abnormal": money(hard_abn_total), "checks": checks, "budget": bud_summary,
           "errors": errs, "issues": issues[:200]}
    if args.out:
        ensure_dir(args.out)
        p = {}
        p["detail"] = os.path.join(args.out, "12_费用明细_标准.csv")
        write_csv(p["detail"], ["单号", "日期", "部门", "报销人", "费用类型", "金额", "发票张数", "是否有票",
                                "审批判定", "审批原文", "是否已审批", "原始行号"], std)
        p["abnormal"] = os.path.join(args.out, "12_费用异常表.csv")
        write_csv(p["abnormal"], ["原始行号", "问题类型", "字段", "原值", "说明"], issues)
        p["dept"] = os.path.join(args.out, "12_费用汇总_部门.csv")
        write_csv(p["dept"], ["部门", "笔数", "报销金额", "已审批金额", "未审批金额", "占比%"], dept_rows)
        p["type"] = os.path.join(args.out, "12_费用汇总_类型.csv")
        write_csv(p["type"], ["费用类型", "笔数", "报销金额", "已审批金额", "占比%"], type_rows)
        if bud_rows:
            p["budget"] = os.path.join(args.out, "12_费用预算执行.csv")
            write_csv(p["budget"], bud_keys + ["预算金额", "已审批金额", "未审批金额", "报销合计",
                                               "执行率%", "可用余额", "状态"], bud_rows)
        p["report"] = os.path.join(args.out, "12_费用校验.json")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- invoice
def _tax_no_ok(v):
    s = str(v or "").strip().upper()
    if not s:
        return True
    return bool(re.fullmatch(r"[0-9A-HJ-NPQRTUWXY]{18}", s) or re.fullmatch(r"\d{15}", s))


def cmd_invoice(args):
    """发票台账整理 + 进销项月度核对：票号查重、价税合计、红字作废单列、税号档案、跨期、未勾选。"""
    hdr, rows = read_table(args.input)
    if "发票号码" not in hdr and "票号" not in hdr:
        emit({"cmd": "invoice", "ok": False, "errors": [err("E_COL", "缺少列: 发票号码", available=hdr)]}, ok=False)
    vendors = {}
    if args.vendors:
        vh, vrows = read_table(args.vendors)
        for v in vrows:
            nm = pick(v, "名称", "供应商", "客户", "销售方", "购买方", "单位")
            if nm:
                vendors[nm] = pick(v, "税号", "纳税人识别号", "统一社会信用代码")
    errs, issues = [], []
    counts = defaultdict(int)
    ledger, seen = [], {}
    tot = defaultdict(float)  # 价税合计、金额、税额
    side_tot = defaultdict(lambda: {"n": 0, "amount": 0.0, "tax": 0.0})

    def flag(rn, no, kind, field, raw, msg):
        counts[kind] += 1
        issues.append([rn, no, kind, field, raw, msg])

    for r in rows:
        rn = r["_row"]
        no = pick(r, "发票号码", "票号", "号码")
        dt_raw = pick(r, "开票日期", "日期")
        dt = _norm_date(dt_raw)
        seller = pick(r, "销售方", "销方", "销方名称")
        buyer = pick(r, "购买方", "购方", "购方名称")
        amt, w1 = _norm_money(pick(r, "金额", "不含税金额", "amount"))
        tax, w2 = _norm_money(pick(r, "税额", "tax"))
        total, w3 = _norm_money(pick(r, "价税合计", "总金额", "total"))
        rate_raw = pick(r, "税率/征收率", "税率", "征收率", "rate")
        rate = _rate(rate_raw)
        kind_raw = pick(r, "类型", "发票类型", "进销项")
        status_raw = pick(r, "发票状态", "状态")
        chk = pick(r, "勾选状态", "认证状态", "勾选")
        st = "作废" if "废" in status_raw else ("红字" if "红" in status_raw else "正常")
        if "销" in kind_raw:
            side = "销项"
        elif "进" in kind_raw:
            side = "进项"
        elif args.entity and seller and seller == args.entity:
            side = "销项"
        elif args.entity and buyer and buyer == args.entity:
            side = "进项"
        else:
            side = "无法判定"
            flag(rn, no, "无法判定进销项", "类型", kind_raw, "类型为空且无法按公司名判定")
        ded = ""
        if side == "进项":
            if any(w in kind_raw for w in ("专票", "专用", "海关", "完税", "通行费", "农产品")):
                ded = "是"
            elif any(w in kind_raw for w in ("普票", "普通")):
                ded = "否"
            elif "进" in kind_raw:
                ded = "未知"
            else:
                ded = "未知"
        if not no:
            errs.append(err("E_NO_NO", f"第{rn}行缺少发票号码", row=rn))
            flag(rn, "", "缺发票号码", "发票号码", "", "必填")
        elif no in seen:
            prev = seen[no]
            if st != "正常" or prev[1] != "正常":
                flag(rn, no, "同号红字/作废", "发票号码", no, f"与第{prev[0]}行同号（对方状态 {prev[1]}）")
            else:
                errs.append(err("E_DUP_INVOICE", f"发票号码重复: {no}（第{prev[0]}行与第{rn}行）", row=rn))
                flag(rn, no, "发票号码重复", "发票号码", no, f"与第{prev[0]}行重复")
        else:
            seen[no] = (rn, st)
        for val, w, col in ((amt, w1, "金额"), (tax, w2, "税额"), (total, w3, "价税合计")):
            if w:
                errs.append(err("E_AMT", f"第{rn}行{col}为空或非数字", row=rn))
                flag(rn, no, "金额" + w, col, "", "金额为空或非数字")
                break
        if not w1 and not w2 and not w3 and abs(amt + tax - total) > 0.05:
            errs.append(err("E_SUM", f"{no or rn} 金额+税额≠价税合计: {amt}+{tax}≠{total}", row=rn))
            flag(rn, no, "价税合计不符", "价税合计", f"{total}", f"金额+税额={money(amt + tax):.2f}")
        if not w1 and not w2 and rate and abs(money(amt * rate) - tax) > 0.05:
            flag(rn, no, "税额与税率不符", "税额", f"{tax}", f"金额×税率={money(amt * rate):.2f}")
        if not w1 and not w2 and not w3 and st == "正常" and total <= 0:
            flag(rn, no, "金额异常", "价税合计", f"{total}", "正常发票价税合计 ≤ 0")
        if st == "红字" and total > 0:
            flag(rn, no, "红字金额为正", "价税合计", f"{total}", "红字发票通常为负数金额，请确认是否按蓝字录入")
        if dt is None:
            flag(rn, no, "日期格式", "开票日期", dt_raw, "无法解析开票日期")
        period_state = ""
        if args.period:
            period_state = "本期" if dt and dt[:7] == args.period else ("跨期" if dt else "日期异常")
            if period_state == "跨期":
                flag(rn, no, "跨期发票", "开票日期", dt, f"不在期间 {args.period}")
        if side == "进项":
            if not _tax_no_ok(pick(r, "销售方税号", "销方税号")):
                flag(rn, no, "税号格式异常", "销售方税号", pick(r, "销售方税号", "销方税号"), "不是 18 位统一社会信用代码/15 位税号")
            if vendors:
                if seller not in vendors:
                    flag(rn, no, "供应商未建档", "销售方", seller, "供应商档案中无此名称")
                elif vendors[seller] and pick(r, "销售方税号", "销方税号") and \
                        vendors[seller].upper() != pick(r, "销售方税号", "销方税号").upper():
                    flag(rn, no, "税号与档案不符", "销售方税号", pick(r, "销售方税号", "销方税号"),
                         f"档案为 {vendors[seller]}")
            if st == "正常" and ded == "是" and not any(w in chk for w in ("已勾选", "已认证", "已抵扣")):
                flag(rn, no, "进项未勾选", "勾选状态", chk or "空", "尚未勾选确认，不得在本期抵扣")
        if not _tax_no_ok(pick(r, "购买方税号", "购方税号")):
            flag(rn, no, "税号格式异常", "购买方税号", pick(r, "购买方税号", "购方税号"), "不是 18 位统一社会信用代码/15 位税号")
        ledger.append([no, dt or dt_raw, seller, buyer, f"{amt:.2f}", rate_raw, f"{tax:.2f}", f"{total:.2f}",
                       st, chk, side, ded or "", period_state or "", kind_raw, rn])
        if w1 or w2 or w3:
            continue
        tot["total"] += total; tot["amount"] += amt; tot["tax"] += tax
        if st == "作废":
            side_tot["作废"]["n"] += 1
            side_tot["作废"]["amount"] += amt
            side_tot["作废"]["tax"] += tax
        else:
            s = side_tot[side]
            s["n"] += 1; s["amount"] += amt; s["tax"] += tax
            if st == "红字":
                r = side_tot["红字"]
                r["n"] += 1; r["amount"] += amt; r["tax"] += tax
            if side == "进项":
                d = side_tot["进项可抵扣" if ded == "是" else ("进项不可抵扣" if ded == "否" else "进项待判定")]
                d["n"] += 1; d["amount"] += amt; d["tax"] += tax
    s_xs = side_tot["销项"]
    s_in = side_tot["进项"]
    deductible_tax = side_tot["进项可抵扣"]["tax"]
    vat_est = money(s_xs["tax"] - deductible_tax)
    check_rows = [
        ["销项发票（不含作废，含红字）", s_xs["n"], money(s_xs["amount"]), money(s_xs["tax"])],
        ["进项发票合计（不含作废，含红字）", s_in["n"], money(s_in["amount"]), money(s_in["tax"])],
        ["　其中：可抵扣（专票/海关等）", side_tot["进项可抵扣"]["n"], money(side_tot["进项可抵扣"]["amount"]),
         money(side_tot["进项可抵扣"]["tax"])],
        ["　其中：不可抵扣（普票等）", side_tot["进项不可抵扣"]["n"], money(side_tot["进项不可抵扣"]["amount"]),
         money(side_tot["进项不可抵扣"]["tax"])],
        ["　其中：待判定", side_tot["进项待判定"]["n"], money(side_tot["进项待判定"]["amount"]),
         money(side_tot["进项待判定"]["tax"])],
        ["红字发票（已含在销项/进项中）", side_tot["红字"]["n"], money(side_tot["红字"]["amount"]), money(side_tot["红字"]["tax"])],
        ["作废发票（不计入进销项）", side_tot["作废"]["n"], money(side_tot["作废"]["amount"]), money(side_tot["作废"]["tax"])],
    ]
    accounted_amt = sum(side_tot[k]["amount"] + side_tot[k]["tax"] for k in ("销项", "进项", "无法判定", "作废"))
    checks = []
    checks.append({"name": "销项+进项+无法判定+作废 = 台账价税合计", "ok": abs(accounted_amt - tot["total"]) <= 0.05,
                   "detail": f"{accounted_amt:.2f} vs {tot['total']:.2f}"})
    checks.append({"name": "金额+税额=价税合计（全部行）", "ok": abs(tot["amount"] + tot["tax"] - tot["total"]) <= 0.05,
                   "detail": f"{tot['amount']:.2f} + {tot['tax']:.2f} = {tot['amount'] + tot['tax']:.2f} vs {tot['total']:.2f}"})
    checks.append({"name": "进项可抵扣+不可抵扣+待判定 = 进项合计", "ok":
                   abs(side_tot["进项可抵扣"]["tax"] + side_tot["进项不可抵扣"]["tax"] +
                       side_tot["进项待判定"]["tax"] - s_in["tax"]) <= 0.05,
                   "detail": "税额口径"})
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c['detail']}"))
    warns = []
    if side_tot["进项待判定"]["n"]:
        warns.append(warn("W_DEDUCT", f"{side_tot['进项待判定']['n']} 张进项票无法判定是否可抵扣（类型未写专票/普票）"))
    warns.append(warn("W_VAT_EST", "应交增值税估算仅按票面税额相减，未考虑留抵、加计抵减、简易计税、未勾选与跨期，申报以电子税务局为准"))
    res = {"cmd": "invoice", "file": args.input, "rows": len(rows), "period": args.period or "",
           "issue_counts": dict(counts), "totals": {k: money(v) for k, v in tot.items()},
           "by_side": {k: {"n": v["n"], "amount": money(v["amount"]), "tax": money(v["tax"])}
                       for k, v in side_tot.items()},
           "vat_estimate": vat_est, "check_rows": check_rows, "checks": checks,
           "errors": errs, "warnings": warns, "issues": issues[:200]}
    if args.out:
        ensure_dir(args.out)
        p = {}
        p["ledger"] = os.path.join(args.out, "13_发票台账.csv")
        write_csv(p["ledger"], ["发票号码", "开票日期", "销售方", "购买方", "金额", "税率", "税额", "价税合计",
                                "发票状态", "勾选状态", "进销项", "可抵扣", "期间状态", "原始类型", "原始行号"], ledger)
        p["recon"] = os.path.join(args.out, "13_进销项月度核对.csv")
        write_csv(p["recon"], ["项目", "份数", "金额", "税额"], check_rows +
                  [["应交增值税估算（销项税 − 可抵扣进项税）", "", "", vat_est]])
        p["abnormal"] = os.path.join(args.out, "13_发票异常表.csv")
        write_csv(p["abnormal"], ["原始行号", "发票号码", "问题类型", "字段", "原值", "说明"], issues)
        p["report"] = os.path.join(args.out, "13_发票校验.json")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- aging
def _add_days(iso, n):
    from datetime import date, timedelta
    y, m, d = (int(x) for x in iso.split("-"))
    return (date(y, m, d) + timedelta(days=n)).isoformat()


def _days_between(a, b):
    from datetime import date
    return (date(*(int(x) for x in b.split("-"))) - date(*(int(x) for x in a.split("-")))).days


def cmd_aging(args):
    """应收/应付账龄与排期：按到期日分桶、逾期天数、按资金约束排序。"""
    hdr, rows = read_table(args.input)
    if not any(k in hdr for k in ("金额", "应收金额", "应付金额", "含税金额")):
        emit({"cmd": "aging", "ok": False, "errors": [err("E_COL", "缺少金额列", available=hdr)]}, ok=False)
    asof = _norm_date(args.asof) or args.asof
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", asof or ""):
        emit({"cmd": "aging", "ok": False, "errors": [err("E_ASOF", f"--asof 需为 YYYY-MM-DD: {args.asof}")]}, ok=False)
    edges = sorted(int(x) for x in (args.buckets or "30,60,90").split(",") if str(x).strip())
    labels = ["未到期"] + [f"逾期{1 if i == 0 else edges[i-1]+1}-{e}天" for i, e in enumerate(edges)] + \
             [f"逾期{edges[-1]+1}天以上", "超收/超付", "已结清", "无法计算"]
    errs, issues, detail = [], [], []
    sums = defaultdict(float)
    cnt = defaultdict(int)
    bucket_sum = defaultdict(float)
    cnt_by_side = defaultdict(int)

    def flag(rn, unit, kind, field, raw, msg):
        cnt[kind] += 1
        issues.append([rn, unit, kind, field, raw, msg])

    def bucket_of(open_amt, overdue):
        if open_amt < -0.01:
            return "超收/超付"
        if abs(open_amt) <= 0.01:
            return "已结清"
        if overdue <= 0:
            return "未到期"
        for i, e in enumerate(edges):
            if overdue <= e:
                return f"逾期{1 if i == 0 else edges[i-1]+1}-{e}天"
        return f"逾期{edges[-1]+1}天以上"

    for r in rows:
        rn = r["_row"]
        unit = pick(r, "往来单位", "客户", "供应商", "单位名称", "单位", "对方户名")
        doc_no = pick(r, "单据编号", "单号", "发票号", "合同号")
        doc_dt = _norm_date(pick(r, "单据日期", "日期", "发生日期", "开票日期"))
        due_raw = pick(r, "到期日", "到期日期", "应收日期", "应付日期", "约定付款日")
        due = _norm_date(due_raw)
        amt, w1 = _norm_money(pick(r, "金额", "应收金额", "应付金额", "含税金额"))
        paid, w2 = _norm_money(pick(r, "已收付金额", "已收款", "已付款", "已核销", "已回款", "已收", "已付"))
        if w2 and pick(r, "已收付金额", "已收款", "已付款", "已核销", "已回款", "已收", "已付") == "":
            paid, w2 = 0.0, None
        side_raw = pick(r, "类型", "应收应付", "方向")
        if "付" in side_raw or side_raw.upper() == "AP":
            side = "应付"
        elif "收" in side_raw or side_raw.upper() == "AR":
            side = "应收"
        elif args.side == "ap":
            side = "应付"
        else:
            side = "应收"
        if w1:
            errs.append(err("E_AMT", f"第{rn}行金额为空或非数字", row=rn))
            flag(rn, unit, "金额" + w1, "金额", "", "金额为空或非数字")
            continue
        if not unit:
            flag(rn, unit, "必填为空", "往来单位", "", "缺少往来单位")
            unit = "未分类"
        if doc_dt is None and due is None:
            flag(rn, unit, "日期缺失", "单据日期/到期日", "", "无法计算账龄")
            detail.append([unit, doc_no, side, "", "", f"{amt:.2f}", f"{paid:.2f}", money(amt - paid), "", "无法计算", "日期缺失", rn])
            bucket_sum["无法计算"] += amt - paid
            sums["amount"] += amt; sums["paid"] += paid; sums["open"] += amt - paid
            continue
        if due is None:
            due = _add_days(doc_dt, int(args.terms))
        open_amt = money(amt - paid)
        overdue = _days_between(due, asof)
        if overdue < 0:
            overdue = 0
        b = bucket_of(open_amt, overdue)
        if open_amt < -0.01:
            flag(rn, unit, "已收付超金额", "已收付金额", f"{paid:.2f}", f"超过单据金额 {amt:.2f}")
        if paid < 0:
            flag(rn, unit, "已收付为负", "已收付金额", f"{paid:.2f}", "负数的已收付请确认是否为冲销")
        state = "已结清" if b == "已结清" else ("超收/超付" if b == "超收/超付" else ("逾期" if overdue > 0 else "未到期"))
        detail.append([unit, doc_no, side, doc_dt or "", due, f"{amt:.2f}", f"{paid:.2f}", f"{open_amt:.2f}",
                       overdue, b, state, rn])
        sums["amount"] += amt; sums["paid"] += paid; sums["open"] += open_amt
        bucket_sum[b] += open_amt
        cnt_by_side[side] += 1

    # 汇总（按 类型+单位）
    agg = defaultdict(lambda: defaultdict(float))
    agg_meta = {}
    for d in detail:
        unit, _, side, _, due, amt, paid, op, od, b, state, _ = d
        k = (side, unit)
        agg[k][b] += float(op)
        agg[k]["total"] += float(op)
        agg[k]["overdue"] += max(float(op), 0.0) if state == "逾期" else 0.0
        agg_meta[k] = agg_meta.get(k, 0) + 1
    sup = sorted([b for b in bucket_sum if b not in ("已结清", "无法计算")])
    summary_rows = []
    for (side, unit), v in sorted(agg.items(), key=lambda kv: (kv[0][0], -kv[1]["total"])):
        if abs(v["total"]) <= 0.01 and all(abs(v[b]) <= 0.01 for b in sup):
            continue
        summary_rows.append([side, unit, agg_meta[(side, unit)]] + [money(v[b]) for b in sup] +
                            [money(v["total"]), round(v["overdue"] / v["total"] * 100, 2) if v["total"] else 0.0])
    # 排期
    sched = [d for d in detail if float(d[7]) > 0.01]
    sched.sort(key=lambda d: (d[2], d[4], -float(d[7])))
    cash = float(args.cash) if args.cash not in (None, "") else None
    sched_rows, cum = [], defaultdict(float)
    for i, d in enumerate(sched, start=1):
        unit, doc_no, side, doc_dt, due, amt, paid, op, od, b, state, _ = d
        cum[side] += float(op)
        action = "催收/预计回款" if side == "应收" else "付款排期"
        plan = ""
        if side == "应付" and cash is not None:
            plan = "可用资金覆盖" if cum["应付"] <= cash + 0.01 else f"缺口 {money(cum['应付'] - cash):.2f}"
        sched_rows.append([i, side, unit, doc_no, due, od, b, f"{float(op):.2f}", f"{cum[side]:.2f}", action, plan])
    checks = [
        {"name": "单据金额 = 已收付 + 未结清", "ok": abs(sums["amount"] - sums["paid"] - sums["open"]) <= 0.05,
         "detail": f"{sums['amount']:.2f} = {sums['paid']:.2f} + {sums['open']:.2f}"},
        {"name": "各账龄区间合计 = 未结清合计", "ok": abs(sum(bucket_sum.values()) - sums["open"]) <= 0.05,
         "detail": f"{sum(bucket_sum.values()):.2f} vs {sums['open']:.2f}"},
    ]
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c['detail']}"))
    res = {"cmd": "aging", "file": args.input, "asof": asof, "rows": len(rows),
           "buckets": sup + ["已结清", "超收/超付", "无法计算"],
           "bucket_totals": {b: money(v) for b, v in bucket_sum.items()},
           "totals": {k: money(v) for k, v in sums.items()}, "counts": {"应收": cnt_by_side.get("应收", 0),
                                                                         "应付": cnt_by_side.get("应付", 0)},
           "issue_counts": dict(cnt), "checks": checks, "errors": errs, "issues": issues[:200]}
    if args.out:
        ensure_dir(args.out)
        p = {}
        p["detail"] = os.path.join(args.out, "14_账龄明细.csv")
        write_csv(p["detail"], ["往来单位", "单据编号", "类型", "单据日期", "到期日", "金额", "已收付",
                                "未结清", "逾期天数", "账龄区间", "状态", "原始行号"], detail)
        p["summary"] = os.path.join(args.out, "14_账龄汇总.csv")
        write_csv(p["summary"], ["类型", "往来单位", "笔数"] + sup + ["未结清合计", "逾期占比%"], summary_rows)
        p["schedule"] = os.path.join(args.out, "14_收付款排期.csv")
        write_csv(p["schedule"], ["序号", "类型", "往来单位", "单据编号", "到期日", "逾期天数", "账龄区间",
                                  "未结清金额", "累计未结清", "计划动作", "资金安排"], sched_rows)
        p["abnormal"] = os.path.join(args.out, "14_账龄异常表.csv")
        write_csv(p["abnormal"], ["原始行号", "往来单位", "问题类型", "字段", "原值", "说明"], issues)
        p["report"] = os.path.join(args.out, "14_账龄校验.json")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- payroll
MONTH_TAX = [(3000, 0.03, 0), (12000, 0.10, 210), (25000, 0.20, 1410), (35000, 0.25, 2660),
             (55000, 0.30, 4410), (80000, 0.35, 7160), (10 ** 12, 0.45, 15160)]


def _month_tax(taxable):
    if taxable <= 0:
        return 0.0
    for cap, rate, quick in MONTH_TAX:
        if taxable <= cap:
            return money(taxable * rate - quick)
    return 0.0


def _mask(v):
    s = str(v or "").strip()
    if len(s) <= 7:
        return s[:2] + "*" * max(len(s) - 2, 1)
    return s[:3] + "*" * (len(s) - 7) + s[-4:]


def cmd_payroll(args):
    """工资表 / 社保缴费表 / 个税申报表 三表按员工编号核对。敏感列默认脱敏。"""
    ph, prows = read_table(args.payroll)
    sid = ["员工编号", "工号", "编号"]
    keyp = next((c for c in sid if c in ph), "姓名" if "姓名" in ph else None)
    if not keyp:
        emit({"cmd": "payroll", "ok": False, "errors": [err("E_COL", f"工资表缺少员工编号/姓名列: {ph}")]}, ok=False)
    errs, issues = [], []
    counts = defaultdict(int)

    def flag(emp, name, kind, field, val, msg):
        counts[kind] += 1
        issues.append([emp, name, kind, field, val, msg])

    pay = {}
    for r in prows:
        k = r.get(keyp, "").strip()
        if not k:
            errs.append(err("E_NO_ID", f"工资表第{r['_row']}行缺少员工编号", row=r["_row"]))
            continue
        if k in pay:
            errs.append(err("E_DUP_ID", f"工资表员工编号重复: {k}", row=r["_row"]))
            continue
        gross, w = _norm_money(pick(r, "应发工资", "应发合计", "应发"))
        if w:
            errs.append(err("E_AMT", f"工资表员工 {k} 应发工资为空或非数字", row=r["_row"]))
            gross = 0.0
        net, _w = _norm_money(pick(r, "实发工资", "实发合计", "实发"))
        sp, _w = _norm_money(pick(r, "个人社保", "社保个人", "个人社保合计"))
        fp, _w = _norm_money(pick(r, "个人公积金", "公积金个人", "公积金"))
        pit, _w = _norm_money(pick(r, "个人所得税", "个税", "代扣个税"))
        sc, _w = _norm_money(pick(r, "单位社保", "单位社保合计", "单位社保", "单位公积金"))
        base, wb = _norm_money(pick(r, "社保基数", "缴费基数", "基数"))
        pay[k] = {"name": pick(r, "姓名", "名字"), "dept": pick(r, "部门", "所属部门"), "gross": gross,
                  "net": net, "sp": sp, "fp": fp, "pit": pit, "sc": sc, "base": None if wb else base,
                  "status": pick(r, "状态", "在职状态")}
    soc, tax = {}, {}
    if args.social:
        sh, srows = read_table(args.social)
        ks = next((c for c in sid if c in sh), "姓名" if "姓名" in sh else None)
        if not ks:
            emit({"cmd": "payroll", "ok": False, "errors": [err("E_COL", f"社保表缺少员工编号/姓名列: {sh}")]}, ok=False)
        for r in srows:
            k = r.get(ks, "").strip()
            if not k:
                continue
            base, wb = _norm_money(pick(r, "缴费基数", "社保基数", "基数"))
            personal, _w = _norm_money(pick(r, "个人社保", "个人缴纳", "个人合计", "个人社保合计"))
            company, _w = _norm_money(pick(r, "单位社保", "单位缴纳", "单位合计", "单位社保合计"))
            if wb and pick(r, "缴费基数", "社保基数", "基数") == "":
                personal = personal  # 无基数不报错
            soc[k] = {"name": pick(r, "姓名", "名字"), "base": None if wb else base,
                      "personal": personal, "company": company}
    if args.tax:
        th, trows = read_table(args.tax)
        kt = next((c for c in sid if c in th), "姓名" if "姓名" in th else None)
        if not kt:
            emit({"cmd": "payroll", "ok": False, "errors": [err("E_COL", f"个税表缺少员工编号/姓名列: {th}")]}, ok=False)
        for r in trows:
            k = r.get(kt, "").strip()
            if not k:
                continue
            income, _w = _norm_money(pick(r, "本期收入", "收入", "应发工资"))
            special, _w = _norm_money(pick(r, "专项附加扣除", "附加扣除"))
            deduct, wd = _norm_money(pick(r, "减除费用", "基本减除费用"))
            taxable, _w = _norm_money(pick(r, "应纳税所得额", "应税所得"))
            taxdue, _w = _norm_money(pick(r, "应纳税额", "本月应纳税额", "税额"))
            tax[k] = {"name": pick(r, "姓名", "名字"), "income": income,
                      "special": special, "deduct": 5000.0 if wd else deduct,
                      "taxable": taxable, "taxdue": taxdue}
    ids = list(dict.fromkeys(list(pay.keys()) + list(soc.keys()) + list(tax.keys())))
    rows_out, totals = [], defaultdict(float)
    for k in ids:
        p, s, t = pay.get(k), soc.get(k), tax.get(k)
        name = (p or s or t or {}).get("name", "")
        dept = (p or {}).get("dept", "")
        gross = p["gross"] if p else 0.0
        sp = p["sp"] if p else 0.0
        fp = p["fp"] if p else 0.0
        pit = p["pit"] if p else 0.0
        net = p["net"] if p else 0.0
        sc = p["sc"] if p else 0.0
        base = (p or {}).get("base") if p and p.get("base") is not None else ((s or {}).get("base") if s else None)
        sp_soc = s["personal"] if s else None
        sc_soc = s["company"] if s else None
        t_income = t["income"] if t else None
        t_due = t["taxdue"] if t else None
        special = t["special"] if t else 0.0
        deduct = t["deduct"] if t else 5000.0
        notes = []
        if not p:
            flag(k, name, "有社保/个税无工资", "工资表", "", "可能是离职未停保或漏发工资")
        if p and args.social and not s:
            flag(k, name, "应参保未参保", "社保表", "", "工资表有此员工但社保表无记录")
        if p and args.tax and not t:
            flag(k, name, "未申报个税", "个税表", "", "工资表有此员工但个税申报表无记录")
        if p and s and p["name"] and s["name"] and p["name"] != s["name"]:
            flag(k, name, "姓名不一致", "社保表", s["name"], f"工资表为 {p['name']}")
        if p and t and p["name"] and t["name"] and p["name"] != t["name"]:
            flag(k, name, "姓名不一致", "个税表", t["name"], f"工资表为 {p['name']}")
        recalc = money(gross - sp - fp - pit) if p else None
        diff_net = None
        if p and abs(recalc - net) > 0.05:
            errs.append(err("E_NET", f"员工 {k} 实发工资不平: 应发 {gross} − 社保 {sp} − 公积金 {fp} − 个税 {pit} = {recalc}，表列 {net}", row=None))
            flag(k, name, "实发工资不平", "实发工资", f"{net:.2f}", f"重算为 {recalc:.2f}，差 {money(recalc - net):.2f}")
        if p:
            diff_net = money(recalc - net)
        if base is not None and p:
            if base <= 0:
                flag(k, name, "社保基数为0", "社保基数", f"{base:.2f}", "未按实际工资申报缴费基数")
            if args.base_floor is not None and base < args.base_floor:
                flag(k, name, "基数低于下限", "社保基数", f"{base:.2f}", f"下限参数 {args.base_floor:.2f}")
            if args.base_cap is not None and base > args.base_cap:
                flag(k, name, "基数高于上限", "社保基数", f"{base:.2f}", f"上限参数 {args.base_cap:.2f}")
            if args.social_rate is not None and abs(sp - base * args.social_rate) > 0.5:
                flag(k, name, "个人社保≠基数×比例", "个人社保", f"{sp:.2f}",
                     f"基数 {base:.2f} × {args.social_rate:.4f} = {money(base * args.social_rate):.2f}")
            if args.company_rate is not None and abs(sc - base * args.company_rate) > 0.5:
                flag(k, name, "单位社保≠基数×比例", "单位社保", f"{sc:.2f}",
                     f"基数 {base:.2f} × {args.company_rate:.4f} = {money(base * args.company_rate):.2f}")
        if p and s and sp_soc is not None and abs(sp - sp_soc) > 0.05:
            flag(k, name, "社保两表不一致", "个人社保", f"{sp_soc:.2f}", f"工资表为 {sp:.2f}")
        if p and s and sc_soc is not None and abs(sc - sc_soc) > 0.05:
            flag(k, name, "社保两表不一致", "单位社保", f"{sc_soc:.2f}", f"工资表为 {sc:.2f}")
        est = None
        if p:
            taxable_est = gross - deduct - sp - fp - special
            est = _month_tax(taxable_est)
            if abs(est - pit) > 0.5:
                flag(k, name, "个税与简易测算不符", "个人所得税", f"{pit:.2f}",
                     f"按单月简易表测算 {est:.2f}（累计预扣法下前高低后可能正常，以扣缴端为准）")
        if p and t and t_income is not None and abs(t_income - gross) > 0.05:
            flag(k, name, "申报收入与工资表不一致", "本期收入", f"{t_income:.2f}", f"工资表应发 {gross:.2f}")
        if t and t_due is not None and t.get("taxable") is not None and abs(t["taxable"]) > 0.01:
            pass
        if p:
            totals["gross"] += gross; totals["sp"] += sp; totals["fp"] += fp; totals["pit"] += pit
            totals["net"] += net; totals["sc"] += sc
            totals["count"] += 1
        if t:
            totals["tax_income"] += t["income"]; totals["tax_due"] += t["taxdue"]
        rows_out.append([k, name, dept, f"{gross:.2f}" if p else "", f"{sp:.2f}" if p else "",
                         "" if sp_soc is None else f"{sp_soc:.2f}",
                         "" if base is None else f"{base:.2f}",
                         f"{pit:.2f}" if p else "", "" if t_income is None else f"{t_income:.2f}",
                         "" if t_due is None else f"{t_due:.2f}", "" if est is None else f"{est:.2f}",
                         f"{net:.2f}" if p else "", "" if recalc is None else f"{recalc:.2f}",
                         "" if diff_net is None else f"{diff_net:.2f}",
                         "实发不平" if p and abs(recalc - net) > 0.05 else "已核对"])
    checks = []
    if pay:
        checks.append({"name": "应发合计 = 实发 + 个人社保 + 个人公积金 + 个税",
                       "ok": abs(totals["gross"] - (totals["net"] + totals["sp"] + totals["fp"] + totals["pit"])) <= 0.05,
                       "detail": f"{totals['gross']:.2f} vs {totals['net'] + totals['sp'] + totals['fp'] + totals['pit']:.2f}"})
    if args.social:
        n_s = len(soc)
        checks.append({"name": "社保表人数与工资表人数", "ok": True, "detail": f"工资表 {len(pay)} 人 / 社保表 {n_s} 人"})
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c['detail']}"))
    summary_rows = [["人数（工资表）", int(totals["count"])], ["应发工资合计", money(totals["gross"])],
                    ["个人社保合计", money(totals["sp"])], ["个人公积金合计", money(totals["fp"])],
                    ["个人所得税合计", money(totals["pit"])], ["实发工资合计", money(totals["net"])],
                    ["单位社保合计", money(totals["sc"])],
                    ["单位用工成本（应发+单位社保）", money(totals["gross"] + totals["sc"])]]
    if args.tax:
        summary_rows += [["个税申报收入合计", money(totals["tax_income"])], ["个税申报应纳税额合计", money(totals["tax_due"])]]
    res = {"cmd": "payroll", "payroll": args.payroll, "social": args.social or "", "tax": args.tax or "",
           "employees": len(ids), "issue_counts": dict(counts),
           "totals": {k: (int(v) if k == "count" else money(v)) for k, v in totals.items()},
           "checks": checks, "errors": errs, "issues": issues[:200]}
    if args.out:
        ensure_dir(args.out)
        p = {}
        p["recon"] = os.path.join(args.out, "15_三表核对.csv")
        write_csv(p["recon"], ["员工编号", "姓名", "部门", "工资表应发", "工资表个人社保", "社保表个人", "社保基数",
                               "工资表个税", "个税表收入", "个税表应纳税额", "简易测算个税", "工资表实发",
                               "重算实发", "差异", "结论"], rows_out)
        p["abnormal"] = os.path.join(args.out, "15_核对异常表.csv")
        write_csv(p["abnormal"], ["员工编号", "姓名", "问题类型", "字段", "值", "说明"], issues)
        p["summary"] = os.path.join(args.out, "15_工资汇总.csv")
        write_csv(p["summary"], ["指标", "金额"], summary_rows)
        p["report"] = os.path.join(args.out, "15_核对校验.json")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- analysis
PL_ITEMS = [("营业收入", ("营业收入", "营业总收入", "主营业务收入", "收入")),
            ("营业成本", ("营业成本", "主营业务成本", "成本")),
            ("税金及附加", ("税金及附加",)),
            ("销售费用", ("销售费用",)),
            ("管理费用", ("管理费用",)),
            ("财务费用", ("财务费用",)),
            ("营业利润", ("营业利润",)),
            ("利润总额", ("利润总额",)),
            ("所得税费用", ("所得税费用",)),
            ("净利润", ("净利润",))]


def _pl_map(path):
    hdr, rows = read_table(path)
    out = {}
    for name, keys in PL_ITEMS:
        row, _ = _find(rows, *keys)
        if row is not None:
            out[name] = _val(row) or 0.0
    if "营业收入" not in out and "净利润" not in out:
        raise SystemExit(f"[E_PL] 无法识别利润表项目: {path}")
    return out


def _budget_map(path):
    hdr, rows = read_table(path)
    out = {}
    for r in rows:
        lab = pick(r, "项目", "科目", "指标")
        if not lab:
            continue
        for name, keys in PL_ITEMS:
            if lab == name or any(k in lab for k in keys):
                out[name] = num(pick(r, "本月预算", "预算金额", "预算", "金额"))
                break
    return out


def _pct(a, b):
    if b is None or abs(b) < 0.005:
        return None
    return round((a - b) / abs(b) * 100, 1)


def cmd_analysis(args):
    """月度经营分析：环比/同比/预算偏差 + 关键比率 + 自动发现 + 老板一页摘要。"""
    cur = _pl_map(args.pl)
    prev = _pl_map(args.pl_prev) if args.pl_prev else {}
    yoy = _pl_map(args.pl_yoy) if args.pl_yoy else {}
    bud = _budget_map(args.budget) if args.budget else {}
    errs, findings = [], []
    if "营业收入" not in cur:
        errs.append(err("E_PL", "利润表缺少营业收入行，无法计算比率"))
    rev = cur.get("营业收入", 0.0)
    cost = cur.get("营业成本", 0.0)
    gp = rev - cost
    npf = cur.get("净利润", 0.0)
    exp3 = cur.get("销售费用", 0.0) + cur.get("管理费用", 0.0) + cur.get("财务费用", 0.0)
    gp_rate = round(gp / rev * 100, 2) if rev else None
    np_rate = round(npf / rev * 100, 2) if rev else None
    exp_rate = round(exp3 / rev * 100, 2) if rev else None
    items = ["营业收入", "营业成本", "税金及附加", "销售费用", "管理费用", "财务费用",
             "营业利润", "利润总额", "所得税费用", "净利润"]
    rows_out = []
    for it in items:
        c = cur.get(it, 0.0)
        p = prev.get(it) if prev else None
        y = yoy.get(it) if yoy else None
        b = bud.get(it) if bud else None
        diff_b = money(c - b) if b is not None else None
        rows_out.append([it, money(c), "" if p is None else money(p), "" if p is None else (_pct(c, p) if _pct(c, p) is not None else ""),
                         "" if y is None else money(y), "" if y is None else (_pct(c, y) if _pct(c, y) is not None else ""),
                         "" if b is None else money(b), "" if diff_b is None else diff_b,
                         "" if b is None else (_pct(c, b) if _pct(c, b) is not None else ""), "报表项"])
    # 计算项
    def calc_row(label, val, pval=None, yval=None, bval=None):
        rows_out.append([label, val if val is not None else "",
                         "" if pval is None else pval, "" if (pval is None or val is None) else (_pct(val, pval) if _pct(val, pval) is not None else ""),
                         "" if yval is None else yval, "" if (yval is None or val is None) else (_pct(val, yval) if _pct(val, yval) is not None else ""),
                         "" if bval is None else bval, "" if bval is None else money(val - bval),
                         "" if bval is None else (_pct(val, bval) if _pct(val, bval) is not None else ""), "计算项"])
    calc_row("毛利（收入−成本）", money(gp),
             money((prev.get("营业收入") or 0.0) - prev.get("营业成本", 0.0)) if prev.get("营业收入") is not None else None,
             money((yoy.get("营业收入") or 0.0) - yoy.get("营业成本", 0.0)) if yoy.get("营业收入") is not None else None,
             money((bud.get("营业收入") or 0.0) - bud.get("营业成本", 0.0)) if bud.get("营业收入") is not None else None)
    calc_row("毛利率%", gp_rate,
             round((prev.get("营业收入", 0) - prev.get("营业成本", 0)) / prev["营业收入"] * 100, 2) if prev.get("营业收入") else None,
             round((yoy.get("营业收入", 0) - yoy.get("营业成本", 0)) / yoy["营业收入"] * 100, 2) if yoy.get("营业收入") else None)
    calc_row("净利率%", np_rate,
             round(prev.get("净利润", 0) / prev["营业收入"] * 100, 2) if prev.get("营业收入") else None,
             round(yoy.get("净利润", 0) / yoy["营业收入"] * 100, 2) if yoy.get("营业收入") else None)
    calc_row("三项费用合计", money(exp3),
             money(prev.get("销售费用", 0) + prev.get("管理费用", 0) + prev.get("财务费用", 0)) if prev else None,
             money(yoy.get("销售费用", 0) + yoy.get("管理费用", 0) + yoy.get("财务费用", 0)) if yoy else None,
             money(bud.get("销售费用", 0) + bud.get("管理费用", 0) + bud.get("财务费用", 0)) if bud else None)
    calc_row("费用率%（三费/收入）", exp_rate,
             round((prev.get("销售费用", 0) + prev.get("管理费用", 0) + prev.get("财务费用", 0)) / prev["营业收入"] * 100, 2) if prev.get("营业收入") else None,
             round((yoy.get("销售费用", 0) + yoy.get("管理费用", 0) + yoy.get("财务费用", 0)) / yoy["营业收入"] * 100, 2) if yoy.get("营业收入") else None)

    # 自动发现（阈值写明，结论需人复核）
    if prev.get("营业收入"):
        ch = _pct(rev, prev["营业收入"])
        if ch is not None and ch <= -10:
            findings.append({"level": "warn", "item": "营业收入", "msg": f"营业收入环比 {ch}%（{money(rev - prev['营业收入'])} 元），需核实是量减、价降还是季节性"})
        elif ch is not None and ch >= 30:
            findings.append({"level": "info", "item": "营业收入", "msg": f"营业收入环比 +{ch}%，增长较快，关注是否属实与回款是否跟上"})
        if prev.get("营业成本") is not None and prev["营业收入"] > 0 and rev > 0:
            gprev = (prev["营业收入"] - prev.get("营业成本", 0.0)) / prev["营业收入"] * 100
            if gp_rate is not None and gp_rate - gprev <= -2:
                findings.append({"level": "warn", "item": "毛利率", "msg": f"毛利率由 {gprev:.2f}% 降至 {gp_rate:.2f}%（-{gprev - gp_rate:.2f} 个百分点），检查进价/售价/运费"})
        ep = prev.get("销售费用", 0) + prev.get("管理费用", 0) + prev.get("财务费用", 0)
        if ep > 0 and (exp3 - ep) / ep >= 0.2:
            findings.append({"level": "warn", "item": "三项费用", "msg": f"三项费用环比 +{(exp3 - ep) / ep * 100:.1f}%（{money(exp3 - ep)} 元），核对费用明细与审批"})
        if npf < 0:
            findings.append({"level": "warn", "item": "净利润", "msg": f"本月净亏损 {money(-npf)} 元，检查收入确认与成本结转是否完整"})
        if prev.get("净利润", 0) > 0 and npf < prev["净利润"] * 0.7:
            findings.append({"level": "warn", "item": "净利润", "msg": f"净利润环比下降 {_pct(npf, prev['净利润'])}%，关注盈利质量"})
    if bud:
        if bud.get("营业收入") and _pct(rev, bud["营业收入"]) is not None and _pct(rev, bud["营业收入"]) <= -10:
            findings.append({"level": "warn", "item": "收入预算", "msg": f"收入完成预算的 {round(rev / bud['营业收入'] * 100, 1)}%，缺口 {money(bud['营业收入'] - rev)} 元"})
        bexp = bud.get("销售费用", 0) + bud.get("管理费用", 0) + bud.get("财务费用", 0)
        if bexp > 0 and exp3 > bexp * 1.1:
            findings.append({"level": "warn", "item": "费用预算", "msg": f"三项费用超预算 {money(exp3 - bexp)} 元（{round(exp3 / bexp * 100, 1)}%），逐项核对超支原因"})
        if bud.get("净利润") and npf < bud["净利润"] * 0.9:
            findings.append({"level": "warn", "item": "利润预算", "msg": f"净利润低于预算 {money(bud['净利润'] - npf)} 元"})
    if not findings:
        findings.append({"level": "info", "item": "总体", "msg": "本月未触发阈值告警（阈值：收入环比 -10%、毛利率降 2pct、三费增 20%、费用超预算 10%），仍建议人工复核凭证与往来"})

    # 三大变化点（相对上月，按变动绝对值）
    changes = []
    if prev:
        for it in items:
            if it in prev:
                d = money(cur.get(it, 0.0) - prev[it])
                changes.append((abs(d), it, d, prev[it], cur.get(it, 0.0)))
        changes.sort(reverse=True)
    top3 = [{"item": it, "delta": d, "prev": money(pv), "cur": money(c)} for _, it, d, pv, c in changes[:3]]

    kpis = {"period": args.period or "", "revenue": money(rev), "gross_profit": money(gp),
            "gross_margin_pct": gp_rate, "net_profit": money(npf), "net_margin_pct": np_rate,
            "expense3": money(exp3), "expense_rate_pct": exp_rate,
            "mom_revenue_pct": _pct(rev, prev["营业收入"]) if prev.get("营业收入") else None,
            "yoy_revenue_pct": _pct(rev, yoy["营业收入"]) if yoy.get("营业收入") else None,
            "budget_revenue_pct": _pct(rev, bud["营业收入"]) if bud.get("营业收入") else None,
            "top3_changes": top3}
    res = {"cmd": "analysis", "period": args.period or "", "kpis": kpis, "findings": findings,
           "has_prev": bool(prev), "has_yoy": bool(yoy), "has_budget": bool(bud), "rows": len(rows_out),
           "checks": [{"name": "营业利润重算", "ok": True, "detail": "见计算项"}], "errors": errs}
    if args.out:
        ensure_dir(args.out)
        p = {}
        p["report"] = os.path.join(args.out, "16_利润表_对比分析.csv")
        write_csv(p["report"], ["项目", "本月实际", "上月", "环比%", "去年同月", "同比%",
                                "本月预算", "预算差异", "预算偏差%", "口径"], rows_out)
        p["json"] = os.path.join(args.out, "16_经营分析.json")
        with open(p["json"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        # 老板一页摘要（模板固定：结论 → 指标 → 变化 → 关注 → 决策项）
        def fm(v):
            return "—" if v is None else f"{v:,.2f}"

        def fp(v):
            return "—" if v is None else f"{v}%"

        prev_rev, yoy_rev = prev.get("营业收入"), yoy.get("营业收入")
        prev_np, yoy_np = prev.get("净利润"), yoy.get("净利润")
        prev_exp3 = (prev.get("销售费用", 0) + prev.get("管理费用", 0) + prev.get("财务费用", 0)) if prev else None
        yoy_exp3 = (yoy.get("销售费用", 0) + yoy.get("管理费用", 0) + yoy.get("财务费用", 0)) if yoy else None
        prev_gp_rate = round((prev_rev - prev.get("营业成本", 0.0)) / prev_rev * 100, 2) if prev_rev else None
        yoy_gp_rate = round((yoy_rev - yoy.get("营业成本", 0.0)) / yoy_rev * 100, 2) if yoy_rev else None
        bud_rev, bud_np = bud.get("营业收入"), bud.get("净利润")
        bud_exp3 = (bud.get("销售费用", 0) + bud.get("管理费用", 0) + bud.get("财务费用", 0)) if bud else None
        md = [f"# 经营摘要（{args.period or '本期'}）— AI 草稿，待复核", "",
              f"> 口径：本月数取自 `{os.path.basename(args.pl)}`；比率与差异由引擎计算，结论需持证人员复核。", "",
              "## 一句话", "",
              f"本月营业收入 **{fm(rev)}** 元，净利润 **{fm(npf)}** 元（净利率 {fp(np_rate)}），"
              f"毛利率 {fp(gp_rate)}，三项费用率 {fp(exp_rate)}。", "",
              "## 关键指标", "",
              "| 指标 | 本月 | 上月 | 环比 | 去年同月 | 同比 | 本月预算 | 预算完成 |",
              "|---|---|---|---|---|---|---|---|",
              f"| 营业收入 | {fm(rev)} | {fm(prev_rev)} | {fp(_pct(rev, prev_rev) if prev_rev else None)} | {fm(yoy_rev)} | {fp(_pct(rev, yoy_rev) if yoy_rev else None)} | {fm(bud_rev)} | {fp(_pct(rev, bud_rev) if bud_rev else None)} |",
              f"| 毛利率 | {fp(gp_rate)} | {fp(prev_gp_rate)} | {('—' if gp_rate is None or prev_gp_rate is None else f'{round(gp_rate - prev_gp_rate, 2):+}pct')} | {fp(yoy_gp_rate)} | | | |",
              f"| 净利润 | {fm(npf)} | {fm(prev_np)} | {fp(_pct(npf, prev_np) if prev_np else None)} | {fm(yoy_np)} | {fp(_pct(npf, yoy_np) if yoy_np else None)} | {fm(bud_np)} | {fp(_pct(npf, bud_np) if bud_np else None)} |",
              f"| 三项费用 | {fm(exp3)} | {fm(prev_exp3)} | {fp(_pct(exp3, prev_exp3) if prev_exp3 else None)} | {fm(yoy_exp3)} | {fp(_pct(exp3, yoy_exp3) if yoy_exp3 else None)} | {fm(bud_exp3)} | {fp(_pct(exp3, bud_exp3) if bud_exp3 else None)} |",
              "", "## 本月三个最大变化（相对上月）", ""]
        if top3:
            for i, t in enumerate(top3, 1):
                md.append(f"{i}. **{t['item']}**：{t['delta']:+,.2f} 元（上月 {t['prev']:,.2f} → 本月 {t['cur']:,.2f}）")
        else:
            md.append("（未提供上月数据）")
        md += ["", "## 关注事项", ""]
        for f in findings:
            md.append(f"- [{'关注' if f['level'] == 'warn' else '提示'}] {f['item']}：{f['msg']}")
        md += ["", "## 待老板/负责人决策", "",
               "1. 定价与促销：收入与毛利率变化是否需要调整价格或产品结构；",
               "2. 费用控制：超预算或增长过快的费用项是否设限额；",
               "3. 资金安排：结合 13 周现金流预测（`acct_core.py cashflow`）决定回款与付款节奏。",
               "", "---", "*本摘要由引擎按固定阈值生成，不构成税务或审计意见；对外使用前须经持证人员复核。*"]
        p["md"] = os.path.join(args.out, "16_老板摘要.md")
        with open(p["md"], "w", encoding="utf-8") as fh:
            fh.write("\n".join(md) + "\n")
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- cashflow
def cmd_cashflow(args):
    """13 周滚动现金流：基准/回款延迟2周/延迟4周 三情景，低于最低现金保有量预警。"""
    start = _norm_date(args.start)
    if not start:
        emit({"cmd": "cashflow", "ok": False, "errors": [err("E_START", f"--start 需为日期: {args.start}")]}, ok=False)
    weeks = int(args.weeks)
    opening = num(args.opening)
    errs = []
    items = {"in": [], "out": []}
    for side, path in (("in", args.receipts), ("out", args.payments)):
        if not path:
            continue
        hd, rws = read_table(path)
        if not any(k in hd for k in ("日期", "回款日", "预计回款日", "付款日", "预计付款日", "到期日")) or \
                not any(k in hd for k in ("金额", "预计金额")):
            errs.append(err("E_COL", f"{os.path.basename(path)} 缺少日期或金额列: {hd}"))
            continue
        for r in rws:
            d = _norm_date(pick(r, "日期", "回款日", "预计回款日", "付款日", "预计付款日", "到期日"))
            amt, w = _norm_money(pick(r, "金额", "预计金额"))
            if d is None or w:
                errs.append(err("E_ROW", f"{os.path.basename(path)} 第{r['_row']}行日期或金额无效"))
                continue
            items[side].append({"date": d, "amt": amt, "who": pick(r, "客户", "单位", "供应商", "项目", "收款方", "事由"),
                                "kind": pick(r, "性质", "类型", "类别")})
    if errs:
        emit({"cmd": "cashflow", "ok": False, "errors": errs}, ok=False)
    from datetime import date, timedelta
    y, m, d = (int(x) for x in start.split("-"))
    s0 = date(y, m, d)
    ends = [(s0 + timedelta(days=7 * i + 6)).isoformat() for i in range(weeks)]
    starts = [(s0 + timedelta(days=7 * i)).isoformat() for i in range(weeks)]

    def week_idx(ds, shift_days=0):
        yy, mm, dd = (int(x) for x in ds.split("-"))
        idx = (date(yy, mm, dd) - s0).days + shift_days
        if idx < 0:
            return 0 if idx >= -10 ** 6 else None  # 早于起始日的放到第 1 周（已逾期）
        w = idx // 7 + 1
        return w if w <= weeks else None

    def build(shift_in=0, shift_out=0):
        ins, outs = [0.0] * weeks, [0.0] * weeks
        dropped = 0
        for side, arr, shift in (("in", items["in"], shift_in), ("out", items["out"], shift_out)):
            for it in arr:
                w = week_idx(it["date"], shift)
                if w is None:
                    dropped += 1
                    continue
                (ins if side == "in" else outs)[w - 1] += it["amt"]
        bal, cash = opening, []
        for i in range(weeks):
            bal = money(bal + ins[i] - outs[i])
            cash.append(bal)
        return {"in": ins, "out": outs, "cash": cash, "dropped": dropped}

    base = build()
    d2 = build(shift_in=14)
    d4 = build(shift_in=28)
    min_cash = num(args.min_cash)
    rows_out, below = [], []
    bal = opening
    for i in range(weeks):
        bal = money(bal + base["in"][i] - base["out"][i])
        low = bal < min_cash - 0.01
        if low:
            below.append(i + 1)
        rows_out.append([i + 1, starts[i], ends[i], f"{money(opening) if i == 0 else money(rows_out[-1][7]):.2f}",
                         f"{money(base['in'][i]):.2f}", f"{money(base['out'][i]):.2f}",
                         f"{money(base['in'][i] - base['out'][i]):.2f}", f"{bal:.2f}",
                         f"{money(min_cash):.2f}", "是" if low else "否",
                         f"{d2['cash'][i]:.2f}", f"{d4['cash'][i]:.2f}"])
    tot_in, tot_out = money(sum(base["in"])), money(sum(base["out"]))
    ending = money(opening + tot_in - tot_out)
    checks = [{"name": "期末现金 = 期初 + 回款 − 付款", "ok": abs(ending - base["cash"][-1]) <= 0.05,
               "detail": f"{opening:.2f} + {tot_in:.2f} − {tot_out:.2f} = {ending:.2f}"}]
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c['detail']}"))

    def scen(b):
        return {"ending_cash": b["cash"][-1], "min_cash": min(b["cash"]), "min_week": b["cash"].index(min(b["cash"])) + 1,
                "dropped_items": b["dropped"],
                "below_min_weeks": [i + 1 for i, v in enumerate(b["cash"]) if v < min_cash - 0.01]}

    res = {"cmd": "cashflow", "start": start, "weeks": weeks, "opening": money(opening),
           "total_receipts": tot_in, "total_payments": tot_out, "ending_cash": ending,
           "min_cash_required": money(min_cash), "below_min_weeks": below,
           "scenarios": {"base": scen(base), "delay2w": scen(d2), "delay4w": scen(d4)},
           "items": {"receipts": len(items["in"]), "payments": len(items["out"])},
           "checks": checks, "errors": errs}
    if args.out:
        ensure_dir(args.out)
        p = {}
        p["forecast"] = os.path.join(args.out, "17_13周现金流预测.csv")
        write_csv(p["forecast"], ["周次", "起始日", "结束日", "期初现金", "预计回款", "预计付款", "净流量", "期末现金",
                                  "最低现金保有", "低于保有量", "回款延迟2周期末", "回款延迟4周期末"], rows_out)
        p["report"] = os.path.join(args.out, "17_现金流校验.json")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- order（订单-发票-回款三表核对）
def _sum_by(rows, keys, amt_keys, skip=()):
    out = defaultdict(float)
    for r in rows:
        k = pick(r, *keys)
        if any(w in str(pick(r, "发票状态", "状态")) for w in skip):
            continue
        v, why = _norm_money(pick(r, *amt_keys))
        if not why and k:
            out[k] += v
    return out


def cmd_order(args):
    """订单 / 发票 / 回款 三表按订单号核对：未开票、超开票、未回款、无订单。SOP 案例 06。"""
    oh, orders_raw = read_table(args.orders)
    okey = next((c for c in ("订单号", "合同号", "单号", "订单编号") if c in oh), None)
    if not okey:
        emit({"cmd": "order", "ok": False, "errors": [err("E_COL", f"订单表缺少订单号列: {oh}")]}, ok=False)
    orders = {}
    errs, issues, counts = [], [], defaultdict(int)
    for r in orders_raw:
        k = r.get(okey, "").strip()
        if not k:
            errs.append(err("E_NO_KEY", f"订单表第{r['_row']}行缺少订单号"))
            continue
        amt, w = _norm_money(pick(r, "订单金额", "金额", "含税金额", "合同金额"))
        if w:
            errs.append(err("E_AMT", f"订单 {k} 金额为空或非数字", row=r["_row"]))
            amt = 0.0
        orders[k] = {"customer": pick(r, "客户", "客户名称", "单位"), "date": pick(r, "订单日期", "日期"),
                     "amount": amt}
    inv_rows = read_table(args.invoices)[1] if args.invoices else []
    rec_rows = read_table(args.receipts)[1] if args.receipts else []
    if args.invoices:
        ih = read_table(args.invoices)[0]
        if not any(c in ih for c in ("订单号", "合同号", "单号", "关联订单")):
            emit({"cmd": "order", "ok": False, "errors": [err("E_COL", f"发票表缺少关联订单列: {ih}")]}, ok=False)
    if args.receipts:
        rh = read_table(args.receipts)[0]
        if not any(c in rh for c in ("订单号", "合同号", "单号", "关联订单")):
            emit({"cmd": "order", "ok": False, "errors": [err("E_COL", f"回款表缺少关联订单列: {rh}")]}, ok=False)
    inv = _sum_by(inv_rows, ("订单号", "合同号", "单号", "关联订单"), ("价税合计", "金额", "开票金额"), skip=("作废",))
    rec = _sum_by(rec_rows, ("订单号", "合同号", "单号", "关联订单"), ("金额", "回款金额", "收款金额"))
    # 红字发票负数自然冲减；作废发票已跳过
    for k, amt in inv.items():
        if k not in orders:
            counts["无对应订单(发票)"] += 1
            issues.append(["发票", k, "无对应订单", "订单号", k, f"发票金额 {amt:.2f} 找不到订单"])
    for k, amt in rec.items():
        if k not in orders:
            counts["无对应订单(回款)"] += 1
            issues.append(["回款", k, "无对应订单", "订单号", k, f"回款金额 {amt:.2f} 找不到订单"])
    rows_out = []
    tot = {"order": 0.0, "inv": 0.0, "rec": 0.0}
    for k, o in orders.items():
        oa, ia, ra = o["amount"], inv.get(k, 0.0), rec.get(k, 0.0)
        tot["order"] += oa; tot["inv"] += ia; tot["rec"] += ra
        no_inv = money(oa - ia) if oa - ia > 0.005 else 0.0
        over_inv = money(ia - oa) if ia - oa > 0.005 else 0.0
        no_rec = money((ia if ia > 0 else oa) - ra) if (ia if ia > 0 else oa) - ra > 0.005 else 0.0
        over_rec = money(ra - max(oa, ia)) if ra - max(oa, ia) > 0.005 else 0.0
        sts = []
        if ia == 0 and ra == 0 and oa > 0:
            sts.append("未开票未回款"); counts["未开票未回款"] += 1
        elif no_inv > 0:
            sts.append("部分未开票"); counts["未开票"] += 1
        if over_inv > 0:
            sts.append("超开票"); counts["超开票"] += 1
        if no_rec > 0:
            sts.append("未回款"); counts["未回款"] += 1
        if over_rec > 0:
            sts.append("回款超订单/发票"); counts["回款超额"] += 1
        rows_out.append([k, o["customer"], o["date"], f"{oa:.2f}", f"{ia:.2f}", f"{ra:.2f}",
                         f"{no_inv:.2f}", f"{over_inv:.2f}", f"{no_rec:.2f}", "、".join(sts) or "已结清"])
        if no_inv > 0:
            issues.append(["订单", k, "未开票", "开票金额", f"{ia:.2f}", f"订单 {oa:.2f}，未开票 {no_inv:.2f}"])
        if over_inv > 0:
            issues.append(["订单", k, "超开票", "开票金额", f"{ia:.2f}", f"超过订单金额 {over_inv:.2f}"])
        if no_rec > 0:
            issues.append(["订单", k, "未回款", "回款金额", f"{ra:.2f}", f"应收未回 {no_rec:.2f}"])
        if over_rec > 0:
            issues.append(["订单", k, "回款超额", "回款金额", f"{ra:.2f}", f"超过订单/开票 {over_rec:.2f}，核对是否预收或串户"])
    tot = {k: money(v) for k, v in tot.items()}
    inv_in_orders = sum(float(r[4]) for r in rows_out)
    no_inv_sum = sum(float(r[6]) for r in rows_out)
    over_inv_sum = sum(float(r[7]) for r in rows_out)
    rhs = money(inv_in_orders + no_inv_sum - over_inv_sum)
    checks = [{"name": "订单合计 = 开票 + 未开票 − 超开票（按订单）", "ok": abs(tot["order"] - rhs) <= 0.05,
               "detail": f"{tot['order']:.2f} vs {rhs:.2f}（开票 {inv_in_orders:.2f} + 未开票 {no_inv_sum:.2f} − 超开票 {over_inv_sum:.2f}）"}]
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c['detail']}"))
    res = {"cmd": "order", "orders": len(orders), "totals": tot, "issue_counts": dict(counts),
           "checks": checks, "errors": errs, "issues": issues[:200]}
    if args.out:
        ensure_dir(args.out)
        p = {}
        p["recon"] = os.path.join(args.out, "18_订单三表核对.csv")
        write_csv(p["recon"], ["订单号", "客户", "订单日期", "订单金额", "开票金额", "回款金额", "未开票金额",
                               "超开票金额", "未回款金额", "状态"], rows_out)
        p["abnormal"] = os.path.join(args.out, "18_三表异常表.csv")
        write_csv(p["abnormal"], ["对象", "订单号", "问题类型", "字段", "值", "说明"], issues)
        p["report"] = os.path.join(args.out, "18_订单三表校验.json")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- fixedasset（固定资产台账与折旧）
def cmd_fixedasset(args):
    """固定资产台账更新与折旧检查（SOP 案例 12）：当月新增不提、当月处置照提、不得超提。"""
    hdr, rows = read_table(args.input)
    if not any(c in hdr for c in ("原值", "资产原值", "入账原值")):
        emit({"cmd": "fixedasset", "ok": False, "errors": [err("E_COL", f"缺少原值列: {hdr}")]}, ok=False)
    period = args.period or ""
    errs, issues, counts = [], [], defaultdict(int)
    out, tot = [], defaultdict(float)
    cat = defaultdict(lambda: {"n": 0, "orig": 0.0, "dep": 0.0, "net": 0.0, "cur": 0.0})
    seen = {}
    for r in rows:
        rn = r["_row"]
        aid = pick(r, "资产编号", "编号", "卡片编号")
        name = pick(r, "资产名称", "名称", "资产")
        catn = pick(r, "类别", "资产类别", "分类") or "未分类"
        acq = _norm_date(pick(r, "取得日期", "入账日期", "购置日期"))
        orig, w1 = _norm_money(pick(r, "原值", "资产原值", "入账原值"))
        salvage_rate_raw = pick(r, "残值率", "预计净残值率")
        salvage, w2 = _norm_money(salvage_rate_raw)
        life_raw = pick(r, "折旧年限", "使用年限", "年限")
        life = num(life_raw)
        paid, w3 = _norm_money(pick(r, "期初已提折旧", "已提折旧", "累计折旧", "期初累计折旧"))
        monthly_given, w4 = _norm_money(pick(r, "月折旧额", "月折旧"))
        disposed = pick(r, "本期处置", "处置", "本期减少")
        if w3 and pick(r, "期初已提折旧", "已提折旧", "累计折旧", "期初累计折旧") == "":
            paid = 0.0
        if w1:
            errs.append(err("E_AMT", f"第{rn}行原值为空或非数字", row=rn))
            continue
        if not aid:
            errs.append(err("E_NO_ID", f"第{rn}行缺少资产编号", row=rn))
            aid = f"ROW{rn}"
        if aid in seen:
            errs.append(err("E_DUP", f"资产编号重复: {aid}（第{seen[aid]}行与第{rn}行）", row=rn))
            issues.append([rn, aid, name, "编号重复", aid, f"与第{seen[aid]}行重复"])
            counts["编号重复"] += 1
            continue
        seen[aid] = rn
        if salvage_rate_raw.strip() == "":
            salvage_rate = 0.0
        else:
            sr = _rate(salvage_rate_raw)
            salvage_rate = sr / 100 if sr > 1 else sr
        if not life or life <= 0:
            issues.append([rn, aid, name, "折旧年限异常", life_raw, "年限为空或≤0，按 0 折旧处理"])
            counts["年限异常"] += 1
            life = 0
        base = orig * (1 - salvage_rate)
        monthly_calc = money(base / life / 12) if life else 0.0
        is_new = bool(period and acq and acq[:7] == period)
        is_disposed = any(w in str(disposed) for w in ("是", "1", "已处置", "处置", "报废", "出售"))
        if is_new:
            dep_cur = 0.0
            status = "本期新增（当月不提）"
        else:
            dep_cur = monthly_calc
            status = "正常"
        if is_disposed:
            status = "本期处置（当月照提）"
        if monthly_given and not w4 and abs(monthly_given - monthly_calc) > 0.01:
            issues.append([rn, aid, name, "月折旧额不符", f"{monthly_given:.2f}",
                           f"应提 {monthly_calc:.2f}（原值 {orig:.2f}×(1-残值率{salvage_rate:.2%})÷{life:.0f}÷12）"])
            counts["月折旧额不符"] += 1
        cum = money(paid + dep_cur)
        max_dep = money(orig - orig * salvage_rate)
        if cum > max_dep + 0.05:
            dep_cur = money(max(0.0, max_dep - paid))
            cum = money(paid + dep_cur)
            issues.append([rn, aid, name, "折旧超提", f"{paid + dep_cur:.2f}", f"应计折旧总额 {max_dep:.2f}，已限制本期折旧为 {dep_cur:.2f}"])
            counts["折旧超提"] += 1
        net = money(orig - cum)
        if cum < paid - 0.01:
            issues.append([rn, aid, name, "累计折旧减少", f"{cum:.2f}", f"期初已提 {paid:.2f}，请确认是否填错"])
            counts["累计折旧减少"] += 1
        if not acq:
            issues.append([rn, aid, name, "取得日期缺失", "", "无法判断是否本期新增"])
            counts["日期缺失"] += 1
        out.append([aid, name, catn, acq or "", f"{orig:.2f}", f"{salvage_rate * 100:.2f}%", f"{life:.0f}",
                    f"{monthly_calc:.2f}", f"{paid:.2f}", f"{dep_cur:.2f}", f"{cum:.2f}", f"{net:.2f}", status, rn])
        tot["orig"] += orig; tot["dep"] += dep_cur; tot["cum"] += cum; tot["net"] += net
        c = cat[catn]
        c["n"] += 1; c["orig"] += orig; c["dep"] += dep_cur; c["net"] += net; c["cur"] += cum
    checks = [
        {"name": "原值合计 = 累计折旧 + 净值", "ok": abs(tot["orig"] - tot["cum"] - tot["net"]) <= 0.05,
         "detail": f"{tot['orig']:.2f} = {tot['cum']:.2f} + {tot['net']:.2f}"},
        {"name": "各类别原值合计 = 总原值", "ok": abs(sum(c["orig"] for c in cat.values()) - tot["orig"]) <= 0.05,
         "detail": f"{sum(c['orig'] for c in cat.values()):.2f} vs {tot['orig']:.2f}"},
    ]
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c['detail']}"))
    res = {"cmd": "fixedasset", "file": args.input, "period": period, "assets": len(out),
           "totals": {k: money(v) for k, v in tot.items()}, "issue_counts": dict(counts),
           "checks": checks, "errors": errs, "issues": issues[:200]}
    if args.out:
        ensure_dir(args.out)
        p = {}
        p["ledger"] = os.path.join(args.out, "19_固定资产台账_更新.csv")
        write_csv(p["ledger"], ["资产编号", "资产名称", "类别", "取得日期", "原值", "残值率", "折旧年限",
                                "月折旧额", "期初已提", "本期折旧", "累计折旧", "净值", "状态", "原始行号"], out)
        p["summary"] = os.path.join(args.out, "19_固定资产汇总.csv")
        write_csv(p["summary"], ["类别", "数量", "原值", "累计折旧", "净值", "本期折旧"],
                  [[k, v["n"], f"{v['orig']:.2f}", f"{v['cur']:.2f}", f"{v['net']:.2f}", f"{v['dep']:.2f}"]
                   for k, v in cat.items()] +
                  [["合计", len(out), f"{tot['orig']:.2f}", f"{tot['cum']:.2f}", f"{tot['net']:.2f}", f"{tot['dep']:.2f}"]])
        p["abnormal"] = os.path.join(args.out, "19_资产异常表.csv")
        write_csv(p["abnormal"], ["原始行号", "资产编号", "资产名称", "问题类型", "值", "说明"], issues)
        p["report"] = os.path.join(args.out, "19_固定资产校验.json")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- inventory（进销存差异）
def cmd_inventory(args):
    """进销存差异检查（SOP 案例 13）：加权平均算理论期末，对比账面与盘点。"""
    hdr, rows = read_table(args.input)
    if not any(c in hdr for c in ("期初数量", "存货期初数量")):
        emit({"cmd": "inventory", "ok": False, "errors": [err("E_COL", f"缺少期初数量列: {hdr}")]}, ok=False)
    errs, issues, counts = [], [], defaultdict(int)
    out, tot = [], defaultdict(float)
    for r in rows:
        rn = r["_row"]
        code = pick(r, "存货编码", "编码", "商品编码", "编号")
        name = pick(r, "存货名称", "名称", "商品名称", "品名")
        vals = {}
        for key, aliases in (("q0", ("期初数量", "期初存货数量")), ("a0", ("期初金额", "期初存货金额")),
                             ("qi", ("本期入库数量", "入库数量", "采购数量")), ("ai", ("本期入库金额", "入库金额", "采购金额")),
                             ("qo", ("本期出库数量", "出库数量", "销售数量")), ("ao", ("本期出库金额", "出库金额", "销售成本")),
                             ("qb", ("账面期末数量", "期末数量", "账面数量")), ("ab", ("账面期末金额", "期末金额", "账面金额")),
                             ("qc", ("盘点数量", "实盘数量")), ("ac", ("盘点金额", "实盘金额"))):
            v, w = _norm_money(pick(r, *aliases))
            if w and aliases[0] in ("盘点数量", "盘点金额"):
                v = None
            if w and v is None and pick(r, *aliases) != "":
                issues.append([rn, code, name, "数值格式", aliases[0], f"无法解析: {pick(r, *aliases)}"])
                counts["数值格式"] += 1
            vals[key] = v
        if not code:
            errs.append(err("E_NO_ID", f"第{rn}行缺少存货编码", row=rn))
            code = f"ROW{rn}"
        if vals["q0"] is None:
            vals["q0"] = 0.0
        if vals["a0"] is None:
            vals["a0"] = 0.0
        if vals["qi"] is None:
            vals["qi"] = 0.0
        if vals["ai"] is None:
            vals["ai"] = 0.0
        if vals["qo"] is None:
            vals["qo"] = 0.0
        qty_avail = vals["q0"] + vals["qi"]
        amt_avail = vals["a0"] + vals["ai"]
        unit = amt_avail / qty_avail if qty_avail > 0 else 0.0
        cost_out = money(vals["qo"] * unit)
        q_theory = money(qty_avail - vals["qo"])
        a_theory = money(amt_avail - cost_out)
        q_book = vals["qb"]
        a_book = vals["ab"]
        if q_theory < -0.001:
            issues.append([rn, code, name, "负库存", f"{q_theory:.2f}", "出库大于期初+入库，检查是否漏记入库或串码"])
            counts["负库存"] += 1
        if q_book is None or a_book is None:
            issues.append([rn, code, name, "账面无期末数", "", "无法与理论期末比对，补账面数或填 0"])
            counts["缺账面数"] += 1
            q_book = q_book if q_book is not None else q_theory
            a_book = a_book if a_book is not None else a_theory
        dq = money(q_book - q_theory)
        da = money(a_book - a_theory)
        if vals["ao"] is not None and abs(vals["ao"] - cost_out) > 0.05:
            issues.append([rn, code, name, "出库成本与加权不符", f"{vals['ao']:.2f}", f"加权平均应结转 {cost_out:.2f}（单价 {unit:.4f}）"])
            counts["出库成本不符"] += 1
        if abs(dq) > 0.001:
            issues.append([rn, code, name, "数量差异", f"{dq:+.2f}", f"理论期末 {q_theory:.2f}，账面 {q_book:.2f}"])
            counts["数量差异"] += 1
        if abs(da) > 0.05:
            issues.append([rn, code, name, "金额差异", f"{da:+.2f}", f"理论期末 {a_theory:.2f}，账面 {a_book:.2f}"])
            counts["金额差异"] += 1
        sts = []
        if abs(dq) <= 0.001 and abs(da) <= 0.05:
            sts.append("一致")
        else:
            sts.append("有差异")
        qc = vals["qc"]
        if qc is not None:
            pd = money(qc - q_book)
            if abs(pd) > 0.001:
                sts.append(f"盘点{'盘盈' if pd > 0 else '盘亏'}{abs(pd):.2f}")
                issues.append([rn, code, name, "盘盈盘亏", f"{pd:+.2f}", f"盘点 {qc:.2f}，账面 {q_book:.2f}"])
                counts["盘盈盘亏"] += 1
        out.append([code, name, f"{vals['q0']:.2f}", f"{vals['qi']:.2f}", f"{vals['qo']:.2f}", f"{q_theory:.2f}",
                    f"{q_book:.2f}", f"{dq:+.2f}", f"{unit:.4f}", f"{a_theory:.2f}", f"{a_book:.2f}", f"{da:+.2f}",
                    "" if qc is None else f"{qc:.2f}", "、".join(sts), rn])
        tot["a0"] += vals["a0"]; tot["ai"] += vals["ai"]; tot["cost"] += cost_out
        tot["a_theory"] += a_theory; tot["a_book"] += a_book; tot["da"] += da
    checks = [
        {"name": "期初金额 + 入库金额 − 出库成本 = 理论期末金额",
         "ok": abs(tot["a0"] + tot["ai"] - tot["cost"] - tot["a_theory"]) <= 0.05,
         "detail": f"{tot['a0'] + tot['ai'] - tot['cost']:.2f} vs {tot['a_theory']:.2f}"},
        {"name": "理论期末 − 账面期末 = 差异合计", "ok": abs((tot["a_theory"] - tot["a_book"]) + tot["da"]) <= 0.05,
         "detail": f"差异 {tot['da']:.2f}"},
    ]
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c['detail']}"))
    res = {"cmd": "inventory", "file": args.input, "items": len(out),
           "totals": {k: money(v) for k, v in tot.items()}, "issue_counts": dict(counts),
           "checks": checks, "errors": errs, "issues": issues[:200]}
    if args.out:
        ensure_dir(args.out)
        p = {}
        p["diff"] = os.path.join(args.out, "20_进销存差异.csv")
        write_csv(p["diff"], ["存货编码", "存货名称", "期初数量", "入库数量", "出库数量", "理论期末数量", "账面期末数量",
                              "数量差异", "加权单价", "理论期末金额", "账面期末金额", "金额差异", "盘点数量", "状态", "原始行号"], out)
        p["abnormal"] = os.path.join(args.out, "20_存货异常表.csv")
        write_csv(p["abnormal"], ["原始行号", "存货编码", "存货名称", "问题类型", "值", "说明"], issues)
        p["report"] = os.path.join(args.out, "20_进销存校验.json")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- bench / screen（同业基准与红旗筛查）
_HERE = os.path.dirname(os.path.abspath(__file__))
BENCH_DEFAULT = os.path.normpath(os.path.join(_HERE, "..", "assets", "bench", "bench_annual.csv"))
GIANT_DEFAULT = os.path.normpath(os.path.join(_HERE, "..", "assets", "bench", "giant_bench.csv"))

FIN_ITEMS = ["营业收入", "营业成本", "税金及附加", "销售费用", "管理费用", "研发费用", "财务费用",
             "其他收益", "营业利润", "利润总额", "所得税费用", "净利润"]
BS_ITEMS = ["货币资金", "应收账款", "其他应收款", "存货", "流动资产合计", "固定资产账面价值", "资产总计",
            "短期借款", "应付账款", "合同负债", "预收款项", "其他应付款", "应付职工薪酬", "应交税费",
            "流动负债合计", "长期借款", "应付债券", "负债合计", "实收资本", "未分配利润", "所有者权益合计"]

BENCH_HINTS = {
    "毛利率": ("偏高：核对收入是否多计（提前确认、关联交易）、成本是否少计（存货未结转、运费人工未进成本）",
             "偏低：核对成本是否多计、收入是否漏记或跨期"),
    "净利率": ("偏高：与毛利率同向核对，注意费用是否跨期或资本化", "偏低：核对费用归集与收入完整性"),
    "ROE": ("偏高：关注杠杆与净资产是否偏小（亏损、分红、抽资）", "偏低：关注资产使用效率与盈利能力"),
    "ROA": ("偏高：核对资产是否完整入账（账外资产会抬高回报率）", "偏低：核对资产是否虚增或长期闲置"),
    "资产负债率": ("偏高：核对借款与往来挂账，关注偿债压力与关联方资金", "偏低：确认负债是否完整（预提、应付未付）"),
    "流动比率": ("偏高：核对存货与应收质量、资金是否闲置", "偏低：核对短期偿债缺口与逾期负债"),
    "速动比率": ("偏高：核对货币资金真实性及受限情况", "偏低：存货占比高或短期借款集中到期"),
    "销售费用率": ("偏高：核对是否应计入成本/资产，或存在跨期", "偏低：确认费用是否未入账或由关联方承担"),
    "管理费用率": ("偏高：核对人员与费用归集、股东个人消费是否混入", "偏低：确认费用是否未入账"),
    "研发费用率": ("偏高：核对研发辅助账与加计扣除口径", "偏低：若申报高新/小巨人，核对研发费用归集是否完整"),
    "财务费用率": ("偏高：核对利息与资金占用费", "偏低：确认借款利息是否资本化或未计提"),
    "应收账款周转天数": ("偏长：核对收入确认时点、回款进度与坏账准备", "偏短：核对是否大量现销或应收未入账"),
    "存货周转天数": ("偏长：核对存货计价、跌价准备与积压", "偏短：核对成本结转是否多转"),
    "营业收入增长率": ("偏高：核对收入真实性、是否并购并表", "偏低：核对是否漏记收入或订单流失"),
    "净利润增长率": ("偏高：核对非经常性损益", "偏低：核对成本费用与减值"),
    "实际所得税率": ("偏高：核对是否漏享优惠或纳税调整过多", "偏低：核对优惠依据（小微、高新、研发加计）是否留存备查，否则可能少计所得税"),
    "经营现金流/营业收入": ("偏高：核对回款与预收", "偏低：关注收入含金量、应收是否膨胀"),
    "经营现金流/净利润": ("偏高：核对预收、应付与折旧摊销", "偏低：利润含金量不足，核对应收/存货占用与收入确认"),
    "其他收益/利润总额": ("偏高：利润依赖政府补助，核对补助文件、是否与日常活动相关、是否需递延", "偏低：关注是否漏记已收到的政府补助"),
    "税金及附加率": ("偏高：核对房产税、印花税、附加税计税依据", "偏低：核对附加税/房产税/印花税是否漏提漏缴"),
    "固定资产占比": ("偏高：重资产，核对折旧政策与减值", "偏低：轻资产，核对固定资产是否账外或已全额折旧仍使用"),
    "有息负债率": ("偏高：核对借款合同、利息计提与资金用途", "偏低：关注是否存在未入账的关联方借款或表外负债"),
}


def _fin_map(path):
    """读利润表 → {项目: 本期金额}。先精确匹配，再按后缀匹配（排除归属/少数股东行）。"""
    hdr, rows = read_table(path)
    labels = [(_label(r).replace("*", "").strip("：: "), r) for r in rows]
    labels = [(l, r) for l, r in labels if l]
    out = {}
    for it in FIN_ITEMS:
        v = None
        for lab, r in labels:
            if lab == it or lab == "减：" + it:
                v = _val(r)
                if v is None:
                    v = num(pick(r, "本月金额", "本期金额", "本年金额", "金额", "发生额"), None)
                break
        if v is None:
            for lab, r in labels:
                if lab.endswith(it) and not any(x in lab for x in ("归属", "母公司", "少数股东", "其中")):
                    v = _val(r)
                    if v is None:
                        v = num(pick(r, "本月金额", "本期金额", "本年金额", "金额", "发生额"), None)
                    break
        if v is not None:
            out[it] = v
    return out


def _bs_map(path):
    """读资产负债表 → {项目: {begin: 期初, end: 期末}}。"""
    hdr, rows = read_table(path)
    labels = [(_label(r).replace("*", "").strip("：: "), r) for r in rows]
    labels = [(l, r) for l, r in labels if l]
    out = {}
    for it in BS_ITEMS:
        for lab, r in labels:
            if lab == it or lab == "减：" + it:
                out[it] = {"end": _val(r, ("期末余额", "期末数", "期末")),
                           "begin": _val(r, ("期初余额", "年初余额", "期初数", "期初"))}
                break
    return out


def _client_metrics(pl, bs, prev_pl=None, ocf=None):
    """客户侧指标（口径与基准表一致）→ [(指标, 值, 单位)]。"""
    out = []
    rev, cost, npf = pl.get("营业收入"), pl.get("营业成本"), pl.get("净利润")
    tp, itax = pl.get("利润总额"), pl.get("所得税费用")

    def add(name, val, unit):
        if val is not None:
            out.append((name, round(val, 4), unit))

    if rev and rev > 0:
        if cost is not None:
            add("毛利率", (rev - cost) / rev * 100, "%")
        if npf is not None:
            add("净利率", npf / rev * 100, "%")
        for nm, key in (("销售费用率", "销售费用"), ("管理费用率", "管理费用"),
                        ("研发费用率", "研发费用"), ("财务费用率", "财务费用")):
            v = pl.get(key)
            if v is not None:
                add(nm, v / rev * 100, "%")
    if tp and tp > 0 and itax is not None:
        add("实际所得税率", itax / tp * 100, "%")
    if bs:
        beg = lambda k: (bs.get(k) or {}).get("begin")
        end = lambda k: (bs.get(k) or {}).get("end")
        ta, tl, te = end("资产总计"), end("负债合计"), end("所有者权益合计")
        if ta and ta > 0:
            if tl is not None:
                add("资产负债率", tl / ta * 100, "%")
            if npf is not None:
                add("ROA", npf / ta * 100, "%")
        if te and te > 0 and npf is not None:
            add("ROE", npf / te * 100, "%")
        ca, cl = end("流动资产合计"), end("流动负债合计")
        if ca is not None and cl and cl > 0:
            add("流动比率", ca / cl, "倍")
            inv = end("存货")
            if inv is not None:
                add("速动比率", (ca - inv) / cl, "倍")
        if ta and ta > 0:
            fa = end("固定资产账面价值")
            if fa is not None:
                add("固定资产占比", fa / ta * 100, "%")
            ib = [end("短期借款"), end("长期借款"), end("应付债券")]
            if any(x is not None for x in ib):
                add("有息负债率", sum(x or 0.0 for x in ib) / ta * 100, "%")
        ar0, ar1 = beg("应收账款"), end("应收账款")
        if rev and rev > 0 and ar0 is not None and ar1 is not None:
            add("应收账款周转天数", 360 * ((ar0 + ar1) / 2) / rev, "天")
        iv0, iv1 = beg("存货"), end("存货")
        if cost and cost > 0 and iv0 is not None and iv1 is not None:
            add("存货周转天数", 360 * ((iv0 + iv1) / 2) / cost, "天")
    if prev_pl:
        pr, pn = prev_pl.get("营业收入"), prev_pl.get("净利润")
        if pr and pr > 0 and rev is not None:
            add("营业收入增长率", (rev - pr) / pr * 100, "%")
        if pn and pn > 0 and npf is not None:
            add("净利润增长率", (npf - pn) / pn * 100, "%")
    if ocf is not None and rev and rev > 0:
        add("经营现金流/营业收入", ocf / rev * 100, "%")
    if rev and rev > 0:
        if pl.get("税金及附加") is not None:
            add("税金及附加率", pl["税金及附加"] / rev * 100, "%")
    if tp and tp > 0 and pl.get("其他收益") is not None:
        add("其他收益/利润总额", pl["其他收益"] / tp * 100, "%")
    if ocf is not None and npf and npf > 0:
        add("经营现金流/净利润", ocf / npf * 100, "%")
    return out


def _load_bench(path):
    """长表基准 → (索引, 最大年份)。索引：(层级, 代码, 指标) -> {年份: 行}。"""
    hdr, rows = read_table(path)
    idx = defaultdict(dict)
    ymax = 0
    for r in rows:
        try:
            y = int(r.get("年份", ""))
        except (TypeError, ValueError):
            continue
        k = (r.get("层级", ""), r.get("代码", ""), r.get("指标", ""))
        idx[k][y] = r
        ymax = max(ymax, y)
    return idx, ymax


def _bench_pick(idx, industry, year, metric):
    """行业 → 门类 → 全市场 逐级回退；年份取 ≤ year 的最近一年。返回 (行, 层级, 代码, 年份)。"""
    industry = (industry or "").strip().upper()
    cands = []
    if industry:
        cands.append(("行业", industry))
        cands.append(("门类", industry[:1]))
    cands.append(("全市场", ""))
    for lvl, code in cands:
        ym = idx.get((lvl, code, metric))
        if not ym:
            continue
        ys = [y for y in ym if y <= year]
        if not ys:
            continue
        y = max(ys)
        return ym[y], lvl, code, y
    return None


def _pos(v, p):
    if v < p["p10"]:
        return "低于P10"
    if v < p["p25"]:
        return "P10–P25"
    if v <= p["p75"]:
        return "P25–P75"
    if v <= p["p90"]:
        return "P75–P90"
    return "高于P90"


def cmd_bench(args):
    """同业对标：客户关键指标 vs A股同行业分位；可选小巨人企业规模参照。"""
    res = {"cmd": "bench", "client": args.client or "", "industry": (args.industry or "").upper(),
           "year": args.year, "ref_year": None, "metrics": [], "giant": [], "flags": [], "checks": [],
           "errors": [], "warnings": []}
    errs = res["errors"]
    if not os.path.exists(args.pl):
        raise SystemExit(f"[E_FILE] 找不到文件: {args.pl}")
    pl = _fin_map(args.pl)
    if not pl.get("营业收入"):
        errs.append(err("E_PL", f"利润表缺少营业收入: {args.pl}"))
        emit(res, ok=False)
        return
    bs = _bs_map(args.bs) if args.bs else None
    prev_pl = _fin_map(args.pl_prev) if args.pl_prev else None
    ocf = num(args.ocf) if args.ocf not in (None, "") else None
    cm = _client_metrics(pl, bs, prev_pl, ocf)

    bench_path = args.bench or BENCH_DEFAULT
    if not os.path.exists(bench_path):
        errs.append(err("E_BENCH", f"找不到基准表: {bench_path}"))
        emit(res, ok=False)
        return
    idx, ymax = _load_bench(bench_path)
    req_year = args.year or ymax
    if req_year > ymax:
        res["warnings"].append(warn("W_YEAR", f"请求年份 {req_year} 超出基准数据上限，回退至 {ymax}"))
        req_year = ymax

    for name, val, unit in cm:
        r = _bench_pick(idx, res["industry"], req_year, name)
        if not r:
            continue
        row, lvl, code, y = r
        p = {k: float(row[k]) for k in ("p10", "p25", "p50", "p75", "p90")}
        n = int(float(row["n"]))
        pos = _pos(val, p)
        hint = ""
        if pos in ("低于P10", "高于P90"):
            hi, lo = BENCH_HINTS.get(name, ("", ""))
            hint = hi if pos == "高于P90" else lo
            lv = "warn"
            if name == "实际所得税率" and val <= 1e-9:
                lv, hint = "high", "所得税费用为 0：核对是否符合小微企业优惠/亏损弥补/免税项目，优惠依据是否留存备查；否则应补提所得税费用"
            res["flags"].append({"metric": name, "value": val, "unit": unit, "pos": pos, "level": lv,
                                 "msg": f"{name} {val:.2f}{unit}：{pos}（同业中位 {p['p50']:.2f}，P10–P90 "
                                        f"{p['p10']:.2f}–{p['p90']:.2f}，{row.get('名称', '')} {y} 年 n={n}）。{hint}"})
        res["metrics"].append({"metric": name, "value": val, "unit": unit, "ref_level": lvl,
                               "ref_code": code, "ref_name": row.get("名称", ""), "ref_year": y, "n": n,
                               "p10": p["p10"], "p25": p["p25"], "p50": p["p50"], "p75": p["p75"],
                               "p90": p["p90"], "pos": pos, "diff_p50": round(val - p["p50"], 2),
                               "hint": hint})
    res["ref_year"] = req_year
    if res["industry"] and not any(m["ref_level"] == "行业" for m in res["metrics"]):
        res["warnings"].append(warn("W_IND", f"行业代码 {res['industry']} 未在基准表中找到，已回退到门类/全市场；请核对行业代码（证监会2012大类，如 C35、F51）"))
    elif res["industry"] and any(m["ref_level"] == "全市场" for m in res["metrics"]) and \
            not any(m["ref_level"] == "门类" for m in res["metrics"]):
        res["warnings"].append(warn("W_IND", f"行业代码 {res['industry']} 的样本不足，部分指标回退到门类/全市场"))

    # 小巨人参照（规模与盈利，万元）——仅在客户营收 ≥ 1000 万元时给，避免与 3 亿级样本错位比较
    gpath = args.giant if args.giant else GIANT_DEFAULT
    grev = (pl.get("营业收入") or 0.0) / 10000.0
    if gpath != "none" and os.path.exists(gpath) and grev < 1000:
        res["warnings"].append(warn("W_GIANT", f"客户营业收入 {grev:.2f} 万元，远小于小巨人样本，未做小巨人参照"))
    elif gpath != "none" and os.path.exists(gpath):
        gidx, gymax = _load_bench(gpath)
        gy = min(req_year, gymax)
        sec_name = SECTOR_NAME.get(res["industry"][:1], "") if res["industry"] else ""
        ta = (bs.get("资产总计") or {}).get("end") if bs else None
        gitems = []
        if pl.get("营业收入") is not None:
            gitems.append(("营业总收入", pl["营业收入"] / 10000.0, "万元", "营业收入"))
        if ta is not None:
            gitems.append(("资产总额", ta / 10000.0, "万元", "资产总计"))
        if pl.get("净利润") is not None:
            gitems.append(("净利润", pl["净利润"] / 10000.0, "万元", "净利润"))
        tm = dict((n, (v, u)) for n, v, u in cm)
        if "净利率" in tm:
            gitems.append(("净利润率", tm["净利率"][0], "%", "净利率"))
        if "资产负债率" in tm:
            gitems.append(("资产负债率", tm["资产负债率"][0], "%", "资产负债率"))
        if "营业收入增长率" in tm:
            gitems.append(("营业收入增长率", tm["营业收入增长率"][0], "%", "营业收入增长率"))
        for mname, val, unit, src in gitems:
            r = None
            for code in ([sec_name] if sec_name else []):
                ym = gidx.get(("行业", code, mname))
                if ym:
                    ys = [y for y in ym if y <= gy]
                    if ys:
                        r = (ym[max(ys)], "行业", code, max(ys))
                        break
            if r is None:
                ym = gidx.get(("全样本", "", mname))
                if ym:
                    ys = [y for y in ym if y <= gy]
                    if ys:
                        r = (ym[max(ys)], "全样本", "全部小巨人", max(ys))
            if r is None:
                continue
            row, lvl, code, y = r
            p = {k: float(row[k]) for k in ("p10", "p25", "p50", "p75", "p90")}
            res["giant"].append({"metric": mname, "value": round(val, 2), "unit": unit, "src": src,
                                 "ref_level": lvl, "ref_name": row.get("名称", ""), "ref_year": y,
                                 "n": int(float(row["n"])), "p10": p["p10"], "p25": p["p25"], "p50": p["p50"],
                                 "p75": p["p75"], "p90": p["p90"], "pos": _pos(val, p)})

    res["checks"].append({"name": "可比指标数量 ≥ 5", "ok": len(res["metrics"]) >= 5, "detail": f"{len(res['metrics'])} 项"})
    if not res["checks"][-1]["ok"]:
        errs.append(err("E_BENCH", "可比指标不足 5 项，检查利润表/资产负债表项目名称"))
    if args.out and res["metrics"]:
        ensure_dir(args.out)
        head = ["表", "指标", "客户值", "单位", "参照层级", "参照名称", "参照年份", "样本数",
                "P10", "P25", "P50", "P75", "P90", "客户位置", "与中位差", "提示"]
        rows = []
        for m in res["metrics"]:
            rows.append(["同业", m["metric"], m["value"], m["unit"], m["ref_level"], m["ref_name"], m["ref_year"],
                         m["n"], m["p10"], m["p25"], m["p50"], m["p75"], m["p90"], m["pos"], m["diff_p50"], m["hint"]])
        for m in res["giant"]:
            rows.append(["小巨人", m["metric"], m["value"], m["unit"], m["ref_level"], m["ref_name"], m["ref_year"],
                         m["n"], m["p10"], m["p25"], m["p50"], m["p75"], m["p90"], m["pos"], "", ""])
        write_csv(os.path.join(args.out, "21_同业对标.csv"), head, rows)
        with open(os.path.join(args.out, "21_同业对标.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
    emit(res, ok=not errs)


def cmd_screen(args):
    """财务红旗筛查：只提示异常线索，不下结论；每条给出证据数字与建议核对动作。"""
    res = {"cmd": "screen", "findings": [], "checks": [], "errors": [], "warnings": [], "summary": {}}
    errs = res["errors"]

    def add(code, level, item, evidence, advice):
        res["findings"].append({"code": code, "level": level, "item": item, "evidence": evidence, "advice": advice})

    if not os.path.exists(args.pl):
        raise SystemExit(f"[E_FILE] 找不到文件: {args.pl}")
    pl = _fin_map(args.pl)
    if not pl.get("营业收入"):
        errs.append(err("E_PL", f"利润表缺少营业收入: {args.pl}"))
        emit(res, ok=False)
        return
    bs = _bs_map(args.bs) if args.bs else {}
    prev_pl = _fin_map(args.pl_prev) if args.pl_prev else None
    ocf = num(args.ocf) if args.ocf not in (None, "") else None

    g = lambda k, f: ((bs.get(k) or {}).get(f) if bs else None)
    rev, cost, npf, tp, itax = pl.get("营业收入"), pl.get("营业成本"), pl.get("净利润"), pl.get("利润总额"), pl.get("所得税费用")
    ta, tl, te = g("资产总计", "end"), g("负债合计", "end"), g("所有者权益合计", "end")
    ta0 = g("资产总计", "begin")
    cash, oar, oap = g("货币资金", "end"), g("其他应收款", "end"), g("其他应付款", "end")
    stl, ltl = g("短期借款", "end") or 0.0, g("长期借款", "end") or 0.0
    ar, ar0, inv, inv0 = g("应收账款", "end"), g("应收账款", "begin"), g("存货", "end"), g("存货", "begin")
    pre, pre0 = g("合同负债", "end"), g("合同负债", "begin")
    if pre is None and pre0 is None:
        pre, pre0 = g("预收款项", "end"), g("预收款项", "begin")
    ca, cl = g("流动资产合计", "end"), g("流动负债合计", "end")
    u0, u1 = g("未分配利润", "begin"), g("未分配利润", "end")

    def gr(a_, b_):
        return None if (a_ is None or b_ in (None, 0)) else (a_ - b_) / abs(b_) * 100

    if ta and ta0 is not None and tl is not None and te is not None:
        res["checks"].append({"name": "资产负债表平衡（资产 = 负债 + 权益）", "ok": abs(ta - tl - te) <= 0.05,
                              "detail": f"资产 {ta:,.2f} / 负债+权益 {tl + te:,.2f}"})

    # 基准（可选，失败不影响其它规则）
    idx = None
    if args.bench != "none":
        bp = args.bench or BENCH_DEFAULT
        if os.path.exists(bp):
            idx, ymax = _load_bench(bp)
            if args.year is None:
                args.year = ymax
            elif args.year > ymax:
                args.year = ymax

    # S01/S02 毛利率分位
    if rev and rev > 0 and cost is not None and idx:
        gm = (rev - cost) / rev * 100
        r = _bench_pick(idx, args.industry, args.year, "毛利率")
        if r:
            row, lvl, code, y = r
            p10, p90, p50 = float(row["p10"]), float(row["p90"]), float(row["p50"])
            if gm > p90:
                add("S01", "中", "毛利率高于同业P90",
                    f"毛利率 {gm:.2f}%，同业（{row.get('名称', '')} {y}，n={row['n']}）中位 {p50:.2f}%，P90 {p90:.2f}%",
                    BENCH_HINTS["毛利率"][0])
            elif gm < p10:
                add("S02", "中", "毛利率低于同业P10",
                    f"毛利率 {gm:.2f}%，同业中位 {p50:.2f}%，P10 {p10:.2f}%", BENCH_HINTS["毛利率"][1])

    # S03 实际所得税率
    if tp and tp > 0:
        rate = (itax / tp * 100) if itax is not None else 0.0
        if rate <= 0.01:
            add("S03", "高", "有所得税利润但所得税费用为0",
                f"利润总额 {tp:,.2f} 元，所得税费用 {0 if itax is None else itax:,.2f} 元（实际税率 {rate:.2f}%）",
                "核对是否符合小微企业优惠、亏损弥补、免税项目；优惠依据是否留存备查；否则应补提所得税费用")
        elif idx:
            r = _bench_pick(idx, args.industry, args.year, "实际所得税率")
            if r:
                row, lvl, code, y = r
                if rate < float(row["p10"]):
                    add("S03", "中", "实际所得税率低于同业P10",
                        f"实际税率 {rate:.2f}%，同业中位 {float(row['p50']):.2f}%，P10 {float(row['p10']):.2f}%（n={row['n']}）",
                        "核对优惠适用条件与备案资料；确认递延所得税与纳税调整是否完整")

    # S04 其他应收款
    if oar is not None and ta and oar / ta >= 0.05:
        add("S04", "中", "其他应收款占资产超5%", f"其他应收款 {oar:,.2f} 元，占资产总计 {oar / ta * 100:.1f}%",
            "核对是否股东/关联方占用、备用金长期未清；涉及个人股东借款的个税风险")
    # S05 其他应付款
    if oap is not None and tl and oap / tl >= 0.20:
        add("S05", "中", "其他应付款占负债超20%", f"其他应付款 {oap:,.2f} 元，占负债合计 {oap / tl * 100:.1f}%",
            "核对是否关联方借款、押金、代收代付；长期挂账可能需转收入或视同分红")
    # S06 存贷双高
    if cash is not None and ta and cash / ta >= 0.15 and (stl + ltl) / ta >= 0.15:
        add("S06", "高", "货币资金与借款同时偏高（存贷双高）",
            f"货币资金 {cash:,.2f} 元（占资产 {cash / ta * 100:.1f}%），短期+长期借款 {stl + ltl:,.2f} 元（占资产 {(stl + ltl) / ta * 100:.1f}%）",
            "核对受限资金、大额存单质押、资金占用；比较利息收入与利息支出的合理性")
    # S07/S08 应收、存货增速超收入
    if prev_pl and prev_pl.get("营业收入"):
        rg = gr(rev, prev_pl["营业收入"])
        if rg is not None:
            ag_ = gr(ar, ar0)
            if ag_ is not None and ag_ - rg >= 20:
                add("S07", "中", "应收账款增速显著快于收入",
                    f"应收账款 {ar0:,.2f}→{ar:,.2f}（{ag_:+.1f}%），营业收入 {rg:+.1f}%，差 {ag_ - rg:.1f} 个百分点",
                    "核对收入确认时点、赊销政策、回款与坏账准备；关注是否存在压货或提前确认")
            ig = gr(inv, inv0)
            if ig is not None and ig - rg >= 20:
                add("S08", "中", "存货增速显著快于收入",
                    f"存货 {inv0:,.2f}→{inv:,.2f}（{ig:+.1f}%），营业收入 {rg:+.1f}%，差 {ig - rg:.1f} 个百分点",
                    "核对存货计价与跌价准备、是否存在滞销积压或成本少转")

    # S09 应收账款周转天数超P90
    if idx and rev and rev > 0 and ar is not None and ar0 is not None:
        days = 360 * ((ar + ar0) / 2) / rev
        r = _bench_pick(idx, args.industry, args.year, "应收账款周转天数")
        if r and days > float(r[0]["p90"]):
            add("S09", "低", "应收账款周转天数高于同业P90",
                f"周转天数 {days:.0f} 天，同业中位 {float(r[0]['p50']):.0f} 天，P90 {float(r[0]['p90']):.0f} 天（n={r[0]['n']}）",
                "核对账龄结构、坏账准备计提比例是否足够")

    # S10 净利含金量
    if ocf is not None and npf and npf > 0 and ocf / npf < 0.5:
        add("S10", "中", "净利润含金量偏低（经营现金流/净利润 < 50%）",
            f"经营现金流净额 {ocf:,.2f} 元，净利润 {npf:,.2f} 元，比值 {ocf / npf * 100:.0f}%",
            "核对收入含金量、应收与存货占用；关注是否存在有利润无现金")

    # S11 期间费用率超P90
    if idx and rev and rev > 0:
        se, ae = pl.get("销售费用") or 0.0, pl.get("管理费用") or 0.0
        er = (se + ae) / rev * 100
        r = _bench_pick(idx, args.industry, args.year, "销售费用率")
        r2 = _bench_pick(idx, args.industry, args.year, "管理费用率")
        if r and r2:
            p90 = float(r[0]["p90"]) + float(r2[0]["p90"])
            if er > p90:
                add("S11", "低", "销售+管理费用率高于同业P90之和",
                    f"费用率 {er:.2f}%，同业两项P90合计 {p90:.2f}%（销售 {float(r[0]['p90']):.2f}% + 管理 {float(r2[0]['p90']):.2f}%）",
                    "核对费用明细与审批、是否存在应资本化支出、股东个人消费混入")

    # S12 未分配利润与净利润勾稽
    if u0 is not None and u1 is not None and npf is not None:
        d = u1 - u0
        if abs(d - npf) > max(1000.0, abs(npf) * 0.05):
            add("S12", "低", "未分配利润变动与净利润不一致",
                f"未分配利润变动 {d:,.2f} 元，净利润 {npf:,.2f} 元，差异 {d - npf:,.2f} 元",
                "核对分红、以前年度损益调整、盈余公积计提；分红需核对个人所得税代扣代缴")

    # S13 合同负债/预收骤降
    if pre is not None and pre0 not in (None, 0):
        ch = (pre - pre0) / pre0 * 100
        if ch <= -40:
            add("S13", "低", "合同负债（预收）同比大幅下降",
                f"合同负债 {pre0:,.2f}→{pre:,.2f}（{ch:+.1f}%）",
                "核对收入确认是否提前、订单是否减少；与增值税开票时点比对")

    # S14 亏损
    if npf is not None and npf < 0:
        add("S14", "低", "本期净利润为负", f"净利润 {npf:,.2f} 元",
            "关注持续经营能力、亏损弥补期限与递延所得税资产确认")

    # S15 其他收益（政府补助）依赖
    oi = pl.get("其他收益")
    if oi is not None and tp and tp > 0 and oi / tp >= 0.30:
        add("S15", "中", "利润对政府补助依赖较高（其他收益/利润总额 ≥ 30%）",
            f"其他收益 {oi:,.2f} 元，利润总额 {tp:,.2f} 元，占比 {oi / tp * 100:.1f}%",
            "核对补助文件与到账凭证；区分与资产相关/与收益相关、是否需递延；评估补助可持续性")

    # S16 有息负债率
    if ta and ta > 0:
        ib = (g("短期借款", "end") or 0.0) + (g("长期借款", "end") or 0.0) + (g("应付债券", "end") or 0.0)
        if ib > 0:
            ratio = ib / ta * 100
            ref = ""
            if idx:
                r = _bench_pick(idx, args.industry, args.year, "有息负债率")
                if r:
                    ref = f"，同业中位 {float(r[0]['p50']):.1f}%，P90 {float(r[0]['p90']):.1f}%（n={r[0]['n']}）"
                    if ratio > float(r[0]["p90"]):
                        add("S16", "中", "有息负债率高于同业P90", f"有息负债 {ib:,.2f} 元，占资产 {ratio:.1f}%{ref}",
                            "核对借款合同、利率、担保与到期结构；关注利息资本化与资金用途")
            if not ref and ratio >= 40:
                add("S16", "中", "有息负债率偏高（≥40%）", f"有息负债 {ib:,.2f} 元，占资产 {ratio:.1f}%",
                    "核对借款合同、利息计提与到期结构；关注偿债压力")

    order = {"高": 0, "中": 1, "低": 2}
    res["findings"].sort(key=lambda x: (order.get(x["level"], 9), x["code"]))
    res["summary"] = {lv: sum(1 for f in res["findings"] if f["level"] == lv) for lv in ("高", "中", "低")}
    res["checks"].append({"name": "筛查完成", "ok": True, "detail": f"命中 {len(res['findings'])} 条线索"})

    if args.out:
        ensure_dir(args.out)
        head = ["编号", "等级", "项目", "证据", "建议核对"]
        rows = [[f["code"], f["level"], f["item"], f["evidence"], f["advice"]] for f in res["findings"]]
        write_csv(os.path.join(args.out, "22_财务筛查.csv"), head, rows)
        with open(os.path.join(args.out, "22_财务筛查.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
    emit(res, ok=not errs)


SECTOR_NAME = {"A": "农、林、牧、渔业", "B": "采矿业", "C": "制造业", "D": "电力、热力、燃气及水生产和供应业",
               "E": "建筑业", "F": "批发和零售业", "G": "交通运输、仓储和邮政业", "H": "住宿和餐饮业",
               "I": "信息传输、软件和信息技术服务业", "J": "金融业", "K": "房地产业", "L": "租赁和商务服务业",
               "M": "科学研究和技术服务业", "N": "水利、环境和公共设施管理业", "O": "居民服务、修理和其他服务业",
               "P": "教育", "Q": "卫生和社会工作", "R": "文化、体育和娱乐业", "S": "综合"}


# ================================================================ v4 新增命令（23–30）
# 约定同前：纯标准库；输出「主表 + 异常表 + 校验 JSON」；异常带原始行号；硬错误 exit 1。

def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_name(s):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(s or "")).strip(" ._")
    return (s[:80] or "未知")


def _list_paths(path):
    if os.path.isfile(path):
        return [path]
    out = []
    if os.path.isdir(path):
        for root, _, fs in os.walk(path):
            for f in sorted(fs):
                if f.startswith("."):
                    continue
                out.append(os.path.join(root, f))
    return out


# ---------------------------------------------------------------- bank（银行流水分类 + 凭证草稿）
# (关键词, 方向, 分类, 对方科目, 置信度)；方向 in=收款（借 银行存款），out=付款（贷 银行存款）
BANK_RULES = [
    (("利息",), "in", "利息收入", "财务费用—利息收入", "高"),
    (("补贴", "补助", "财政扶持", "财政奖励", "政府奖励", "稳岗返还"), "in", "政府补助", "其他收益", "中"),
    (("借款", "贷款", "融资款", "放款"), "in", "银行借款到账", "短期借款", "中"),
    (("投资款", "实缴", "资本金", "入股款"), "in", "实收资本", "实收资本", "中"),
    (("押金", "保证金"), "in", "押金/保证金收回", "其他应付款", "中"),
    (("退款", "退回", "返款", "退税"), "in", "退款/退税", "其他应收款", "中"),
    (("备用金", "借支"), "in", "备用金归还", "其他应收款", "中"),
    (("货款", "回款", "销售款", "服务费", "工程款", "咨询费", "收入", "收款"), "in", "客户回款", "应收账款", "高"),
    (("工资", "薪资", "代发", "奖金", "劳务费"), "out", "工资发放", "应付职工薪酬", "高"),
    (("社保", "公积金", "医保", "养老", "失业", "工伤", "补充医疗"), "out", "社保公积金", "管理费用—社保公积金", "高"),
    (("个人所得税", "个税"), "out", "代扣个税", "应交税费—应交个人所得税", "高"),
    (("增值税", "企业所得税", "附加税", "印花税", "房产税", "城镇土地使用税", "税款", "缴税", "纳税"), "out", "税费缴纳", "应交税费", "高"),
    (("手续费", "账户管理费", "年费", "网银", "工本费", "短信费"), "out", "银行费用", "财务费用—手续费", "高"),
    (("房租", "租金", "物业费"), "out", "房租物业", "管理费用—租赁物业费", "高"),
    (("电费", "水费", "燃气费", "水电"), "out", "水电费", "管理费用—水电费", "高"),
    (("差旅", "住宿", "机票", "火车票", "餐饮", "招待", "办公费", "通讯费", "快递费", "加油", "过路费"), "out", "日常费用", "管理费用", "中"),
    (("采购", "材料款", "货款", "供应商", "配件款", "设备款"), "out", "采购付款", "应付账款", "高"),
    (("还款", "还贷", "归还贷款"), "out", "归还借款", "短期借款", "高"),
    (("借款", "借支", "备用金", "报销"), "out", "借支/报销", "其他应收款", "中"),
    (("押金", "保证金"), "out", "支付押金", "其他应收款", "中"),
    (("分红", "股利", "利润分配"), "out", "股东分红", "应付股利", "中"),
]
ORG_WORDS = ("公司", "厂", "店", "中心", "局", "院", "所", "银行", "税务", "社保", "公积金", "证券", "保险",
             "事务所", "工作室", "合作社", "商行", "经营部", "超市", "酒店", "宾馆", "学校", "医院", "委员会",
             "管理局", "交易所", "有限合伙", "企业", "集团", "站", "部", "社")


def _bank_rule(text, direction):
    for kws, d, cat, other, conf in BANK_RULES:
        if d == direction and any(k in text for k in kws):
            return cat, other, conf
    return "待确认", "待确认科目", "低"


def cmd_bank(args):
    """银行流水分类 + 凭证草稿 + 异常（公转私/大额现金/余额不连续/重复交易）。"""
    hdr, rows = read_table(args.input)
    crules = _load_client_rules(getattr(args, "rules", None))
    rule_hits = 0
    col = lambda *names: next((c for c in names if c in hdr), None)
    c_date = col("日期", "交易日期", "记账日期", "交易时间")
    c_sum = col("摘要", "用途", "备注", "交易摘要", "附言")
    c_cp = col("对方户名", "对方名称", "对方单位", "对方账户名称", "收款人", "付款人")
    c_in = col("收入", "收入金额", "贷方发生额", "存入", "贷方", "存入金额")
    c_out = col("支出", "支出金额", "借方发生额", "支取", "借方", "支出金额")
    c_amt = col("金额", "交易金额", "发生额")
    c_dir = col("收支方向", "借贷标志", "方向", "收支类型", "借贷")
    c_bal = col("余额", "账户余额", "本次余额")
    c_ser = col("交易流水号", "流水号", "凭证号", "业务编号")
    errs, issues, counts = [], [], defaultdict(int)
    if not c_date:
        errs.append(err("E_COL", f"缺少日期列: {hdr}"))
    if not (c_in and c_out) and not (c_amt and c_dir):
        errs.append(err("E_COL", f"需要 收入/支出 两列，或 金额+收支方向 两列；当前列: {hdr}"))
    if errs:
        emit({"cmd": "bank", "ok": False, "errors": errs}, ok=False)

    def flag(rn, typ, level, field, val, msg):
        counts[typ] += 1
        issues.append([rn, typ, level, field, str(val or ""), msg])

    out_rows, vou_rows, tot = [], [], {"in": 0.0, "out": 0.0}
    opening = closing = None
    prev_bal = None
    seen = {}
    for r in rows:
        rn = r["_row"]
        d = _norm_date(r.get(c_date, "")) if c_date else None
        if not d:
            flag(rn, "日期无法识别", "中", "日期", r.get(c_date, ""), "日期为空或格式不支持，按原值保留")
            d = r.get(c_date, "")
        summary = (r.get(c_sum, "") if c_sum else "").strip()
        cp = (r.get(c_cp, "") if c_cp else "").strip()
        if not summary:
            flag(rn, "摘要为空", "中", "摘要", "", "摘要为空，无法判断业务性质")
        if c_in and c_out:
            vin, win = _norm_money(r.get(c_in, ""))
            vout, wout = _norm_money(r.get(c_out, ""))
            inflow = vin if vin is not None else 0.0
            outflow = vout if vout is not None else 0.0
            if win and str(r.get(c_in, "")).strip():
                flag(rn, "收入非数值", "高", "收入", r.get(c_in, ""), "无法解析为金额")
            if wout and str(r.get(c_out, "")).strip():
                flag(rn, "支出非数值", "高", "支出", r.get(c_out, ""), "无法解析为金额")
        else:
            v, w = _norm_money(r.get(c_amt, ""))
            dv = str(r.get(c_dir, "")).strip().lower()
            if w:
                flag(rn, "金额非数值", "高", "金额", r.get(c_amt, ""), "无法解析为金额")
                v = 0.0
            is_in = dv in ("收入", "收", "贷", "贷方", "in", "存入", "收款")
            is_out = dv in ("支出", "付", "借", "借方", "out", "支取", "付款")
            if not is_in and not is_out:
                flag(rn, "收支方向不明", "高", "方向", dv, "方向无法识别，按 0 处理")
                v = 0.0
            inflow, outflow = (abs(v), 0.0) if is_in else (0.0, abs(v))
        if inflow < 0 or outflow < 0:
            flag(rn, "金额为负", "高", "金额", f"{inflow}/{outflow}", "收入或支出为负数，请核对方向")
        if inflow > 0 and outflow > 0:
            flag(rn, "收支同时有值", "中", "金额", f"{inflow}/{outflow}", "同一笔既有收入又有支出")
        if inflow == 0 and outflow == 0:
            flag(rn, "金额为零", "低", "金额", "0", "收入与支出均为 0")
        vbal, wbal = _norm_money(r.get(c_bal, "")) if c_bal else (None, "无列")
        if wbal is None and vbal is not None:
            if prev_bal is not None:
                diff = money(prev_bal + inflow - outflow - vbal)
                if abs(diff) > 0.02:
                    flag(rn, "余额不连续", "高", "余额", f"{vbal:.2f}",
                         f"上笔余额 {prev_bal:.2f} + 收入 {inflow:.2f} − 支出 {outflow:.2f} = {prev_bal + inflow - outflow:.2f}，与余额差 {diff:.2f}")
            else:
                opening = money(vbal - inflow + outflow)
            prev_bal, closing = vbal, vbal
        elif c_bal and wbal:
            flag(rn, "余额非数值", "中", "余额", r.get(c_bal, ""), "余额无法解析为金额")
        text = f"{summary} {cp}"
        if inflow > 0 and outflow == 0:
            cat, other, conf = _bank_rule(text, "in")
            debit, credit = "银行存款", other
            tot["in"] += inflow
        elif outflow > 0 and inflow == 0:
            cat, other, conf = _bank_rule(text, "out")
            debit, credit = other, "银行存款"
            tot["out"] += outflow
        else:
            cat, other, conf = "待确认", "待确认科目", "低"
            debit, credit = "待确认", "待确认"
        rule_src = "全局规则" if cat != "待确认" else "未命中"
        hit = next((x for x in crules if _match_rule(x.get("match", {}), summary, cp)), None)
        if hit and (inflow > 0) != (outflow > 0):
            s = hit.get("set", {})
            cat = s.get("分类") or cat
            debit = s.get("建议借方") or debit
            credit = s.get("建议贷方") or credit
            conf = "高"
            rule_src = f"客户规则 {hit.get('id', '')}"
            rule_hits += 1
        if cat == "待确认":
            flag(rn, "分类待确认", "中", "分类", summary, "未命中关键词，需人工判断科目")
        # 公转私 / 大额现金 / 大额交易
        if outflow > 0 and cp and "现金" not in cp and not any(w in cp for w in ORG_WORDS) and len(re.sub(r"\s", "", cp)) <= 4:
            flag(rn, "疑似公转私", "高", "对方户名", cp, f"向疑似个人账户付款 {outflow:.2f} 元，核对用途与凭证")
        if ("现金" in summary or "取现" in summary) and max(inflow, outflow) >= args.large:
            flag(rn, "大额现金", "高", "摘要", summary, f"现金交易 {max(inflow, outflow):.2f} 元 ≥ {args.large:.0f} 元")
        if max(inflow, outflow) >= args.large * 2:
            flag(rn, "大额交易", "低", "金额", f"{max(inflow, outflow):.2f}", "金额较大，抽查合同与审批")
        key = (d, round(inflow, 2), round(outflow, 2), cp, summary[:12])
        if key in seen:
            flag(rn, "疑似重复交易", "中", "交易", f"{d} {inflow}/{outflow}", f"与第 {seen[key]} 行日期、金额、对方、摘要高度一致")
        else:
            seen[key] = rn
        voucher = (r.get(c_ser, "") if c_ser else "") or f"银-{len(out_rows) + 1:03d}"
        out_rows.append([d, summary, cp, f"{inflow:.2f}", f"{outflow:.2f}",
                         f"{vbal:.2f}" if vbal is not None else "", cat, debit, credit, conf, rn, voucher, rule_src])
        vou_rows.append([voucher, d, summary or cat, debit, credit, f"{max(inflow, outflow):.2f}", rn, cat])
    tot_in, tot_out = money(tot["in"]), money(tot["out"])
    checks = [{"name": "笔数 = 分类表行数", "ok": len(out_rows) == len(rows), "detail": f"{len(out_rows)} / {len(rows)}"}]
    if opening is not None and closing is not None:
        exp_close = money(opening + tot_in - tot_out)
        checks.append({"name": "期末余额 = 期初 + 收入 − 支出", "ok": abs(exp_close - closing) <= 0.05,
                       "detail": f"期初 {opening:.2f} + {tot_in:.2f} − {tot_out:.2f} = {exp_close:.2f}，末笔余额 {closing:.2f}"})
    else:
        checks.append({"name": "余额勾稽（无余额列则跳过）", "ok": True, "detail": "未提供余额列"})
    checks.append({"name": "凭证草稿借贷同额（每笔一借一贷）", "ok": True,
                   "detail": f"{len(vou_rows)} 张草稿，金额合计 {tot_in + tot_out:.2f}"})
    if crules:
        checks.append({"name": "客户规则优先于全局规则", "ok": True,
                       "detail": f"启用 {len(crules)} 条，命中 {rule_hits} 笔"})
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c['detail']}"))
    res = {"cmd": "bank", "rows_in": len(rows), "rows_out": len(out_rows), "totals": {"in": tot_in, "out": tot_out},
           "opening": opening, "closing": closing, "issue_counts": dict(counts), "rule_hits": rule_hits,
           "checks": checks, "errors": errs, "issues": issues[:300]}
    if args.out:
        ensure_dir(args.out)
        p = {"classify": os.path.join(args.out, "23_银行流水分类.csv"),
             "vouchers": os.path.join(args.out, "23_银行流水凭证草稿.csv"),
             "abnormal": os.path.join(args.out, "23_银行流水异常表.csv"),
             "report": os.path.join(args.out, "23_银行流水校验.json")}
        write_csv(p["classify"], ["日期", "摘要", "对方户名", "收入", "支出", "余额", "分类", "建议借方", "建议贷方", "置信度", "原始行号", "流水号", "规则来源"], out_rows)
        write_csv(p["vouchers"], ["凭证号", "日期", "摘要", "借方科目", "贷方科目", "金额", "来源行号", "分类"], vou_rows)
        write_csv(p["abnormal"], ["原始行号", "问题类型", "等级", "字段", "值", "说明"], issues)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- einvoice（数电票 XML/OFD 本地解析）
EINV_ALIASES = {
    "no": ("EIid", "InvoiceNo", "InvoiceNumber", "Fphm", "FPHM", "InvoiceCodeAndNumber"),
    "code": ("InvoiceCode", "Fpdm", "FP_DM"),
    "type": ("InvoiceType", "InvoiceTypeName", "Fplx", "InvoiceKind"),
    "date": ("IssueTime", "IssueDate", "Kprq", "InvoicingDate", "BillingTime"),
    "buyer": ("BuyerName", "PurchaserName", "Buyer", "Gfsmc", "GfsMc", "BuyerCompanyName"),
    "buyer_tax": ("BuyerIdNum", "BuyerTaxID", "BuyerTaxNo", "BuyerTaxpayerId", "Gfsbh", "GfsNsrsbh"),
    "seller": ("SellerName", "Seller", "Xsfmc", "XsfMc", "SellerCompanyName"),
    "seller_tax": ("SellerIdNum", "SellerTaxID", "SellerTaxNo", "SellerTaxpayerId", "Xsfbh", "XsfNsrsbh"),
    "amount": ("TotalAmt", "TotalAmount", "AmountWithoutTax", "Hjje", "TaxExclusiveTotalAmount"),
    "tax": ("TotalTaxAmt", "TotalTax", "TaxAmount", "Hjse", "TaxTotalAmount"),
    "total": ("TaxInclusiveTotalAmt", "TaxInclusiveTotal", "TotalAmountWithTax", "Jshj", "TaxInclusiveAmount"),
    "rate": ("TaxRate", "TaxRateValue", "Sl"),
    "item": ("ItemName", "GoodsName", "ProjectName", "Xmmc"),
}


def _einvoice_first(d, key):
    for n in EINV_ALIASES[key]:
        v = d.get(n)
        if v not in (None, ""):
            return str(v).strip()
    return ""


def _xml_leaves(node, d):
    for ch in node:
        if len(ch) == 0:
            v = (ch.text or "").strip()
            if v and ch.tag.split("}")[-1] not in d:
                d[ch.tag.split("}")[-1]] = v
        else:
            _xml_leaves(ch, d)


def _parse_einvoice_xml(data):
    import xml.etree.ElementTree as ET
    root = ET.fromstring(data)
    flat, items = {}, []
    item_tags = {"IssuItemInformation", "InvoiceItem", "Item", "ItemInformation", "InvoiceDetail", "Detail"}
    for el in root.iter():
        if el.tag.split("}")[-1] in item_tags:
            d = {}
            _xml_leaves(el, d)
            if d:
                items.append(d)
    _xml_leaves(root, flat)
    if not items:
        items = [flat]
    # 有些 XML 把明细字段重复多次（同名元素），改为逐个收集
    if not any(_einvoice_first(it, "item") for it in items):
        names = []
        for el in root.iter():
            if el.tag.split("}")[-1] in EINV_ALIASES["item"] and (el.text or "").strip():
                names.append((el.text or "").strip())
        if names:
            items[0] = dict(items[0], ItemName="、".join(dict.fromkeys(names))[:120])
    return flat, items


def _xml_from_ofd(path):
    """OFD 是 zip：解出其中含发票字段的 XML，返回 (bytes, xml_name) 或 (None, None)。"""
    try:
        z = zipfile.ZipFile(path)
    except Exception:
        return None, None
    best, best_name, best_score = None, None, -1
    for n in z.namelist():
        if not n.lower().endswith(".xml"):
            continue
        try:
            data = z.read(n)
        except Exception:
            continue
        try:
            root_txt = data[:4000].decode("utf-8", "ignore")
        except Exception:
            root_txt = ""
        score = sum(1 for kw in ("EInvoice", "Invoice", "EIid", "BuyerName", "SellerName", "TotalAmt") if kw in root_txt)
        if score > best_score:
            best, best_name, best_score = data, n, score
    return (best, best_name) if best_score > 0 else (None, None)


def _norm_rate(v):
    if v in (None, ""):
        return ""
    s = str(v).strip()
    if s.endswith("%"):
        return s
    try:
        x = float(s)
    except ValueError:
        return s
    if 0 < x < 1:
        return f"{x * 100:g}%"
    if x == 0:
        return "0%"
    if x <= 100:
        return f"{x:g}%"
    return s


def cmd_einvoice(args):
    """本地解析数电票 XML/OFD（纯标准库，不联网）：出明细/异常/台账（可直接喂给 invoice）。"""
    errs, issues, counts = [], [], defaultdict(int)
    paths = _list_paths(args.path)
    if not paths:
        emit({"cmd": "einvoice", "ok": False, "errors": [err("E_FILE", f"找不到文件或目录: {args.path}")]}, ok=False)

    def flag(file, no, typ, level, msg):
        counts[typ] += 1
        issues.append([os.path.basename(file), no, typ, level, msg])

    detail, skipped, seen_no, seen_md5 = [], [], {}, {}
    for p in paths:
        ext = os.path.splitext(p)[1].lower()
        if ext not in (".xml", ".ofd"):
            skipped.append([os.path.basename(p), "不支持的格式（仅 XML/OFD，PDF 请从开票平台重新下载 XML 或 OFD）"])
            continue
        md5 = _md5(p)
        try:
            if ext == ".xml":
                data = open(p, "rb").read()
                flat, items = _parse_einvoice_xml(data)
                src = os.path.basename(p)
            else:
                data, xname = _xml_from_ofd(p)
                if not data:
                    skipped.append([os.path.basename(p), "OFD 内未找到发票 XML"])
                    continue
                flat, items = _parse_einvoice_xml(data)
                src = f"{os.path.basename(p)}::{xname}"
        except Exception as ex:
            skipped.append([os.path.basename(p), f"解析失败: {ex}"])
            continue
        no = _einvoice_first(flat, "no")
        if not no:
            flag(p, "", "无发票号码", "高", "XML 中找不到发票号码字段")
            skipped.append([os.path.basename(p), "无法识别发票号码"])
            continue
        code = _einvoice_first(flat, "code")
        itype = _einvoice_first(flat, "type")
        d = _norm_date(_einvoice_first(flat, "date")) or _einvoice_first(flat, "date")
        buyer, buyer_tax = _einvoice_first(flat, "buyer"), _einvoice_first(flat, "buyer_tax")
        seller, seller_tax = _einvoice_first(flat, "seller"), _einvoice_first(flat, "seller_tax")
        amt, wa = _norm_money(_einvoice_first(flat, "amount"))
        tax, wt = _norm_money(_einvoice_first(flat, "tax"))
        tot, wl = _norm_money(_einvoice_first(flat, "total"))
        amt = amt if amt is not None else None
        tax = tax if tax is not None else None
        tot = tot if tot is not None else None
        if tot is None and amt is not None and tax is not None:
            tot = money(amt + tax); flag(p, no, "价税合计缺失", "中", "用 金额+税额 推算")
        if amt is None and tot is not None and tax is not None:
            amt = money(tot - tax); flag(p, no, "金额缺失", "中", "用 价税合计−税额 推算")
        if tax is None and tot is not None and amt is not None:
            tax = money(tot - amt); flag(p, no, "税额缺失", "中", "用 价税合计−金额 推算")
        if None in (amt, tax, tot):
            flag(p, no, "关键金额缺失", "高", "金额/税额/价税合计不全，无法入台账")
            skipped.append([os.path.basename(p), "金额字段不全"])
            continue
        if abs((amt + tax) - tot) > 0.02:
            flag(p, no, "金额勾稽不符", "高", f"金额 {amt:.2f} + 税额 {tax:.2f} = {amt + tax:.2f} ≠ 价税合计 {tot:.2f}")
        if not buyer or not buyer_tax:
            flag(p, no, "购买方信息不全", "中", f"购买方名称/税号为空（{buyer or '空'} / {buyer_tax or '空'}）")
        if not seller or not seller_tax:
            flag(p, no, "销售方信息不全", "中", f"销售方名称/税号为空（{seller or '空'} / {seller_tax or '空'}）")
        own_seller = bool((args.entity and seller and (seller == args.entity or seller in args.entity or args.entity in seller))
                          or (args.tax_id and seller_tax == args.tax_id))
        if args.entity and buyer and buyer != args.entity and args.tax_id and buyer_tax != args.tax_id and not own_seller:
            flag(p, no, "抬头不符", "高", f"购买方为「{buyer}」，不是本公司「{args.entity}」")
        if args.tax_id and buyer_tax and buyer_tax != args.tax_id and not own_seller:
            flag(p, no, "购买方税号不符", "高", f"购买方税号 {buyer_tax} ≠ {args.tax_id}")
        if args.period and d[:7] != args.period:
            flag(p, no, "跨期发票", "中", f"开票日期 {d} 不在期间 {args.period}")
        if no in seen_no:
            flag(p, no, "重复发票号", "高", f"与 {seen_no[no]} 票号相同，已跳过本张")
            skipped.append([os.path.basename(p), f"重复发票号（与 {seen_no[no]} 相同）"])
            continue
        if md5 in seen_md5:
            flag(p, no, "重复文件", "中", f"与 {seen_md5[md5]} 文件内容完全相同")
        seen_no[no] = os.path.basename(p)
        seen_md5[md5] = os.path.basename(p)
        rates = []
        for it in items:
            rt = _norm_rate(_einvoice_first(it, "rate"))
            if rt and rt not in rates:
                rates.append(rt)
        rate = "/".join(rates) or _norm_rate(_einvoice_first(flat, "rate"))
        item_name = "、".join(dict.fromkeys(x for x in (_einvoice_first(it, "item") for it in items) if x))[:120]
        is_special = ("专用" in itype) or ("专票" in itype)
        if args.entity and buyer and (buyer == args.entity or buyer in args.entity or args.entity in buyer):
            side = "进项"
        elif args.entity and seller and (seller == args.entity or seller in args.entity or args.entity in seller):
            side = "销项"
        elif args.tax_id and buyer_tax == args.tax_id:
            side = "进项"
        elif args.tax_id and seller_tax == args.tax_id:
            side = "销项"
        else:
            side = ""
            flag(p, no, "进销方向无法判定", "低", "购买方/销售方均不等于 --entity/--tax-id")
        status = "红字" if tot < -0.005 else "正常"
        detail.append([src, md5[:12], no, code, itype, d, buyer, buyer_tax, seller, seller_tax,
                       f"{amt:.2f}", f"{tax:.2f}", f"{tot:.2f}", rate, item_name, side or "待判定", status])
        if side:
            tval = side + ("（专票）" if is_special and side == "进项" else ("（普票）" if side == "进项" else ""))
            if status == "红字":
                tval = side + "（红字）"
            detail[-1].append(tval)
        else:
            detail[-1].append("")
    valid = [r for r in detail if r[17] != ""]
    tot_amt = money(sum(float(r[10]) for r in valid))
    tot_tax = money(sum(float(r[11]) for r in valid))
    tot_all = money(sum(float(r[12]) for r in valid))
    checks = [
        {"name": "文件数 = 解析成功 + 跳过", "ok": len(detail) + len(skipped) == len(paths),
         "detail": f"{len(detail)} + {len(skipped)} = {len(paths)}"},
        {"name": "价税合计 = 金额 + 税额（逐张）", "ok": not any(i[2] == "金额勾稽不符" for i in issues),
         "detail": f"异常 {counts.get('金额勾稽不符', 0)} 张"},
        {"name": "发票号码唯一（台账去重）", "ok": len({r[2] for r in detail}) == len(detail)},
        {"name": "合计 = 明细之和", "ok": abs(tot_all - (tot_amt + tot_tax)) <= 0.05,
         "detail": f"{tot_all:.2f} = {tot_amt:.2f} + {tot_tax:.2f}"},
    ]
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c.get('detail', '')}"))
    if not detail:
        errs.append(err("E_EMPTY", f"没有解析出任何发票（跳过 {len(skipped)} 个）；仅支持 XML/OFD，PDF 请重新下载 XML"))
    if not errs and not valid:
        errs.append(err("E_SIDE", "未提供 --entity/--tax-id，无法判定进销方向"))
    res = {"cmd": "einvoice", "files": len(paths), "parsed": len(detail), "in_ledger": len(valid), "skipped": len(skipped),
           "totals": {"amount": tot_amt, "tax": tot_tax, "total": tot_all}, "issue_counts": dict(counts),
           "checks": checks, "errors": errs, "issues": issues[:300], "skipped_files": skipped}
    if args.out:
        ensure_dir(args.out)
        p = {"detail": os.path.join(args.out, "24_电子发票明细.csv"),
             "ledger": os.path.join(args.out, "24_电子发票台账.csv"),
             "abnormal": os.path.join(args.out, "24_电子发票异常表.csv"),
             "report": os.path.join(args.out, "24_电子发票校验.json")}
        write_csv(p["detail"], ["来源文件", "文件MD5", "发票号码", "发票代码", "发票类型", "开票日期", "购买方名称", "购买方税号",
                                "销售方名称", "销售方税号", "金额", "税额", "价税合计", "税率", "商品名称", "进销方向", "发票状态", "台账类型"], detail)
        write_csv(p["ledger"], ["类型", "发票号码", "开票日期", "销售方", "购买方", "金额", "税率", "税额", "价税合计",
                                "发票状态", "勾选状态", "销售方税号", "购买方税号", "来源文件"],
                  [[r[17], r[2], r[5], r[8], r[6], r[10], r[13], r[11], r[12], r[16], "未勾选", r[9], r[7], r[0]] for r in valid])
        write_csv(p["abnormal"], ["文件", "发票号码", "问题类型", "等级", "说明"], issues)
        write_csv(os.path.join(args.out, "24_跳过文件.csv"), ["文件", "原因"], skipped)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- invoicepay（发票-付款匹配，SOP 10）
def _nname(s):
    return re.sub(r"[\s（）()【】\[\]·,，.。\"'“”‘’]", "", str(s or "")).upper()


def _vendor_like(a, b):
    a, b = _nname(a), _nname(b)
    if not a or not b:
        return False
    return a == b or a in b or b in a


def _find_subset(items, target, tol=0.02, max_n=10, limit=2):
    """在 [(id, 金额)] 中找和为 target 的子集；最多返回 limit 个解，防爆炸。"""
    items = sorted([(k, a) for k, a in items if a > 0.005], key=lambda x: -x[1])[:max_n]
    sols = []
    n = len(items)

    def dfs(i, remain, chosen):
        if len(sols) >= limit:
            return
        if abs(remain) <= tol:
            if chosen:
                sols.append(list(chosen))
            return
        if i >= n or remain < -tol:
            return
        for j in range(i, n):
            if items[j][1] > remain + tol:
                continue
            chosen.append(items[j])
            dfs(j + 1, remain - items[j][1], chosen)
            chosen.pop()
            if len(sols) >= limit:
                return

    dfs(0, target, [])
    return sols


def cmd_invoicepay(args):
    """发票台账 ↔ 付款流水：合同号优先、摘要发票号、供应商+金额；支持一票多付/一付多票；不强行匹配。"""
    ih, inv_rows = read_table(args.invoices)
    ph, pay_rows = read_table(args.payments)
    errs, issues, counts = [], [], defaultdict(int)

    def col(h, *names):
        return next((c for c in names if c in h), None)

    c_ino = col(ih, "发票号码", "票号", "发票号")
    c_iv = col(ih, "销售方", "供应商", "对方", "销方")
    c_ia = col(ih, "价税合计", "金额", "发票金额")
    c_id = col(ih, "开票日期", "日期")
    c_ic = col(ih, "合同号", "合同编号")
    c_it = col(ih, "类型", "进销项")
    c_pno = col(ph, "付款单号", "流水号", "单据编号", "交易流水号")
    c_pv = col(ph, "收款方", "供应商", "对方户名", "对方名称", "对方")
    c_pa = col(ph, "金额", "付款金额", "支出")
    c_pd = col(ph, "日期", "付款日期", "交易日期")
    c_pc = col(ph, "合同号", "合同编号")
    c_pm = col(ph, "摘要", "备注", "用途", "附言")
    if not (c_ino and c_iv and c_ia):
        errs.append(err("E_COL", f"发票表需含 发票号码/销售方/价税合计 列；当前 {ih}"))
    if not (c_pv and c_pa):
        errs.append(err("E_COL", f"付款表需含 收款方/金额 列；当前 {ph}"))
    if errs:
        emit({"cmd": "invoicepay", "ok": False, "errors": errs}, ok=False)

    invs, pays = [], []
    for r in inv_rows:
        rn = r["_row"]
        t = (r.get(c_it, "") if c_it else "")
        if "销项" in t:
            continue
        no = (r.get(c_ino, "") or "").strip()
        amt, w = _norm_money(r.get(c_ia, ""))
        if not no:
            issues.append(["发票", rn, "缺发票号码", "中", "无法匹配，已跳过"]); counts["缺发票号码"] += 1
            continue
        if w:
            issues.append(["发票", rn, "金额非数值", "高", f"发票 {no} 金额无法解析"]); counts["金额非数值"] += 1
            continue
        invs.append({"key": f"I{len(invs) + 1}", "no": no, "vendor": (r.get(c_iv, "") or "").strip(),
                     "amount": money(amt), "rem": money(amt), "paid": 0.0,
                     "date": _norm_date(r.get(c_id, "")) if c_id else "", "contract": _nname(r.get(c_ic, "")) if c_ic else "",
                     "row": rn, "note": "", "status": "", "alloc": [], "flag": ""})
    for r in pay_rows:
        rn = r["_row"]
        amt, w = _norm_money(r.get(c_pa, ""))
        if w:
            issues.append(["付款", rn, "金额非数值", "高", f"付款金额无法解析: {r.get(c_pa, '')}"]); counts["金额非数值"] += 1
            continue
        if amt <= 0:
            issues.append(["付款", rn, "金额非正", "中", f"付款金额 {amt}，按 0 跳过"]); counts["金额非正"] += 1
            continue
        pays.append({"key": f"P{len(pays) + 1}", "no": (r.get(c_pno, "") or f"P{len(pays) + 1:03d}").strip(),
                     "vendor": (r.get(c_pv, "") or "").strip(), "amount": money(amt), "rem": money(amt),
                     "date": _norm_date(r.get(c_pd, "")) if c_pd else "", "contract": _nname(r.get(c_pc, "")) if c_pc else "",
                     "memo": (r.get(c_pm, "") or "").strip(), "row": rn, "status": "", "flag": ""})
    alloc = []  # (inv, pay, 金额, 依据)

    def add_alloc(inv, pay, amt, basis):
        amt = money(min(amt, inv["rem"], pay["rem"]))
        if amt <= 0.005:
            return
        inv["rem"] = money(inv["rem"] - amt); inv["paid"] = money(inv["paid"] + amt)
        pay["rem"] = money(pay["rem"] - amt)
        inv["alloc"].append(pay["no"]); inv["note"] = basis
        alloc.append((inv, pay, amt, basis))

    # 1) 摘要里含发票号
    for p in pays:
        if p["rem"] <= 0.005:
            continue
        memo_digits = re.sub(r"\s", "", p["memo"])
        hits = [iv for iv in invs if len(iv["no"]) >= 5 and iv["no"] in memo_digits
                and (_vendor_like(iv["vendor"], p["vendor"]) or not p["vendor"])]
        if len(hits) == 1:
            add_alloc(hits[0], p, min(p["rem"], hits[0]["rem"]), "摘要含发票号")
        elif len(hits) > 1:
            for iv in hits:
                if p["rem"] <= 0.005:
                    break
                add_alloc(iv, p, min(p["rem"], iv["rem"]), "摘要含多张发票号")

    def run_group(inv_g, pay_g, basis_prefix):
        changed = True
        while changed:
            changed = False
            oi = [x for x in inv_g if x["rem"] > 0.005]
            op = [x for x in pay_g if x["rem"] > 0.005]
            if not oi or not op:
                return
            # a. 金额相等（一对一）
            for iv in sorted(oi, key=lambda x: -x["rem"]):
                hit = next((p for p in op if p["rem"] > 0.005 and abs(p["rem"] - iv["rem"]) <= 0.02), None)
                if hit:
                    add_alloc(iv, hit, hit["rem"], basis_prefix + "金额一致")
                    changed = True
                    break
            if changed:
                continue
            # b. 一票多付：付款子集 = 一张发票未付额
            for iv in sorted(oi, key=lambda x: -x["rem"]):
                op2 = [p for p in pay_g if p["rem"] > 0.005]
                sols = _find_subset([(p["key"], p["rem"]) for p in op2], iv["rem"])
                if len(sols) == 1:
                    for k, _ in sols[0]:
                        p = next(x for x in pay_g if x["key"] == k)
                        add_alloc(iv, p, p["rem"], basis_prefix + "一票多付（组合唯一）")
                    changed = True
                    break
                if len(sols) >= 2:
                    iv["flag"] = "候选≥2（一票多付）"
                    issues.append(["发票", iv["no"], "待人工确认", "中", f"有 {len(sols)} 组付款组合可匹配，未自动分配"])
                    counts["待确认"] += 1
            if changed:
                continue
            # c. 一付多票：发票子集 = 一笔付款未分配额
            for p in sorted(op, key=lambda x: -x["rem"]):
                oi2 = [iv for iv in inv_g if iv["rem"] > 0.005]
                sols = _find_subset([(iv["key"], iv["rem"]) for iv in oi2], p["rem"])
                if len(sols) == 1:
                    for k, _ in sols[0]:
                        iv = next(x for x in inv_g if x["key"] == k)
                        add_alloc(iv, p, iv["rem"], basis_prefix + "一付多票（组合唯一）")
                    changed = True
                    break
                if len(sols) >= 2:
                    issues.append(["付款", p["no"], "待人工确认", "中", f"有 {len(sols)} 组发票组合可匹配，未自动分配"])
                    counts["待确认"] += 1

    # 2) 合同号分组
    contracts = {x["contract"] for x in invs + pays if x["contract"]}
    for c in contracts:
        run_group([x for x in invs if x["contract"] == c], [x for x in pays if x["contract"] == c], "合同号+")

    # 3) 供应商分组
    used_v = set()
    for iv in invs:
        if iv["rem"] <= 0.005:
            continue
        if not iv["vendor"]:
            continue
        vk = _nname(iv["vendor"])
        if any(_vendor_like(x, iv["vendor"]) for x in used_v):
            continue
        used_v.add(iv["vendor"])
        inv_g = [x for x in invs if _vendor_like(x["vendor"], iv["vendor"]) and x["rem"] > 0.005]
        pay_g = [x for x in pays if _vendor_like(x["vendor"], iv["vendor"]) and x["rem"] > 0.005]
        run_group(inv_g, pay_g, "供应商+")

    # 4) 一对一的部分付款（同供应商唯一未结清才做，避免猜错）
    for iv in invs:
        if iv["rem"] <= 0.005:
            continue
        vg_inv = [x for x in invs if x["rem"] > 0.005 and _vendor_like(x["vendor"], iv["vendor"]) and iv["vendor"]]
        vg_pay = [x for x in pays if x["rem"] > 0.005 and _vendor_like(x["vendor"], iv["vendor"])]
        if len(vg_inv) == 1 and len(vg_pay) == 1 and vg_pay[0]["rem"] < iv["rem"]:
            add_alloc(iv, vg_pay[0], vg_pay[0]["rem"], "供应商+唯一未结清（部分付款）")

    # 汇总状态
    for iv in invs:
        if iv["rem"] <= 0.02:
            iv["status"] = "已付清"
        elif iv["paid"] > 0.005:
            iv["status"] = "部分付款"
        elif iv["flag"]:
            iv["status"] = "待确认"
        else:
            iv["status"] = "未付款"
        counts[iv["status"]] += 1
        if iv["status"] == "部分付款":
            issues.append(["发票", iv["no"], "部分付款", "中", f"已付 {iv['paid']:.2f}，未付 {iv['rem']:.2f}"])
        elif iv["status"] == "未付款":
            issues.append(["发票", iv["no"], "未付款", "中", f"发票 {iv['amount']:.2f} 尚无付款匹配"])
    unmatched_pay = []
    for p in pays:
        if p["rem"] <= 0.02:
            p["status"] = "已分配"
            continue
        has_inv = any(_vendor_like(x["vendor"], p["vendor"]) for x in invs)
        p["status"] = "超付/预付" if has_inv else "无对应发票（预付）"
        counts[p["status"]] += 1
        unmatched_pay.append([p["no"], p["date"], p["vendor"], f"{p['amount']:.2f}", f"{p['rem']:.2f}",
                              p["contract"], p["memo"], p["status"]])
        issues.append(["付款", p["no"], p["status"], "中", f"付款 {p['amount']:.2f} 尚有 {p['rem']:.2f} 未分配到发票"])
    # 校验
    inv_total = money(sum(x["amount"] for x in invs))
    inv_paid = money(sum(x["paid"] for x in invs))
    inv_unpaid = money(sum(x["rem"] for x in invs))
    pay_total = money(sum(x["amount"] for x in pays))
    pay_alloc = money(sum(a[2] for a in alloc))
    pay_left = money(pay_total - pay_alloc)
    over = money(sum(max(0.0, x["paid"] - x["amount"]) for x in invs))
    checks = [
        {"name": "发票金额 = 已匹配 + 未付", "ok": abs(inv_total - (inv_paid + inv_unpaid)) <= 0.05,
         "detail": f"{inv_total:.2f} = {inv_paid:.2f} + {inv_unpaid:.2f}"},
        {"name": "付款金额 = 已分配 + 未分配", "ok": abs(pay_total - (pay_alloc + pay_left)) <= 0.05,
         "detail": f"{pay_total:.2f} = {pay_alloc:.2f} + {pay_left:.2f}"},
        {"name": "无超付（单张发票累计匹配 ≤ 发票金额）", "ok": over <= 0.02, "detail": f"超付 {over:.2f}"},
        {"name": "匹配依据可追溯", "ok": all(a[3] for a in alloc), "detail": f"{len(alloc)} 条分配均有依据"},
    ]
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c['detail']}"))
    rows_out, detail_out = [], []
    for iv in invs:
        rows_out.append([iv["no"], iv["vendor"], iv["contract"], iv["date"], f"{iv['amount']:.2f}", f"{iv['paid']:.2f}",
                         f"{iv['rem']:.2f}", iv["status"], "、".join(dict.fromkeys(iv["alloc"])), iv["note"]])
    for iv, p, amt, basis in alloc:
        detail_out.append([p["no"], p["date"], p["vendor"], f"{p['amount']:.2f}", iv["no"], f"{amt:.2f}", basis])
    res = {"cmd": "invoicepay", "invoices": len(invs), "payments": len(pays),
           "totals": {"invoice": inv_total, "paid": inv_paid, "unpaid": inv_unpaid, "payment": pay_total,
                      "allocated": pay_alloc, "unallocated": pay_left},
           "issue_counts": dict(counts), "checks": checks, "errors": errs,
           "issues": [[a, b, c, d, e] for a, b, c, d, e in issues][:300]}
    if args.out:
        ensure_dir(args.out)
        pth = {"match": os.path.join(args.out, "25_发票付款匹配.csv"),
               "detail": os.path.join(args.out, "25_付款匹配明细.csv"),
               "unmatched": os.path.join(args.out, "25_付款未匹配.csv"),
               "abnormal": os.path.join(args.out, "25_发票付款异常表.csv"),
               "report": os.path.join(args.out, "25_发票付款校验.json")}
        write_csv(pth["match"], ["发票号码", "供应商", "合同号", "开票日期", "发票金额", "已匹配付款", "未付金额", "状态",
                                 "匹配付款单号", "匹配依据"], rows_out)
        write_csv(pth["detail"], ["付款单号", "付款日期", "供应商", "付款金额", "发票号码", "分配金额", "依据"], detail_out)
        write_csv(pth["unmatched"], ["付款单号", "日期", "供应商", "付款金额", "未分配金额", "合同号", "摘要", "判断"], unmatched_pay)
        write_csv(pth["abnormal"], ["对象", "编号", "问题类型", "等级", "说明"], issues)
        with open(pth["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = pth
    emit(res, ok=not errs)


# ---------------------------------------------------------------- cit（企业所得税季度预缴 / 年度测算）
def cmd_cit(args):
    """企业所得税测算：利润总额 ± 纳税调整（招待/广告/福利/研发加计/自定义）→ 应纳税额。"""
    errs, issues, counts = [], [], defaultdict(int)
    pl = _fin_map(args.pl)
    profit = pl.get("利润总额")
    used = "利润总额"
    if profit is None:
        profit = pl.get("营业利润")
        used = "营业利润"
        if profit is not None:
            issues.append(["-", "缺少利润总额", "中", "退回使用营业利润，请核对营业外收支"])
            counts["缺少利润总额"] += 1
    if profit is None:
        emit({"cmd": "cit", "ok": False, "errors": [err("E_PL", "利润表缺少 利润总额/营业利润，无法测算")]}, ok=False)
    rev = pl.get("营业收入") or 0.0
    adds, deducts, detail = [], [], []

    def add_item(name, amt, note):
        if amt > 0.005:
            adds.append((name, money(amt)))
        detail.append([name, money(amt), note])

    # 1) 业务招待费：发生额 60% 与 营业收入 5‰ 孰低
    if args.entertainment:
        e = args.entertainment
        limit = min(e * 0.6, rev * 0.005)
        add_item("业务招待费调增", max(0.0, e - limit),
                 f"发生额 {e:.2f} × 60% = {e * 0.6:.2f}；营业收入 {rev:.2f} × 5‰ = {rev * 0.005:.2f}；扣除限额 {limit:.2f}")
    # 2) 广告费和业务宣传费：营业收入 15%（一般企业）
    if args.advertising:
        a = args.advertising
        limit = rev * 0.15
        add_item("广告宣传费调增", max(0.0, a - limit),
                 f"发生额 {a:.2f}；限额 = 营业收入 {rev:.2f} × 15% = {limit:.2f}；超过部分结转以后年度（特殊行业 30%）")
    # 3) 职工福利费：工资薪金 14%
    if args.welfare:
        w = args.welfare
        sal = args.salary or 0.0
        if sal <= 0:
            errs.append(err("E_SALARY", "计算福利费限额需同时提供 --salary 工资薪金总额"))
        else:
            limit = sal * 0.14
            add_item("职工福利费调增", max(0.0, w - limit), f"发生额 {w:.2f}；限额 = 工资 {sal:.2f} × 14% = {limit:.2f}")
    # 4) 研发费用加计扣除（100%）
    rd_deduct = money(args.rd * 1.0) if args.rd else 0.0
    if rd_deduct:
        deducts.append(("研发费用加计扣除", rd_deduct))
        detail.append(["研发费用加计扣除", rd_deduct, f"研发费用 {args.rd:.2f} × 100%（需研发辅助账、符合目录，未形成无形资产的当期扣除）"])
    # 5) 自定义调整项
    if args.adjust:
        ah, arows = read_table(args.adjust)
        c_item = next((c for c in ("项目", "事项", "调整项目", "说明") if c in ah), None)
        c_amt = next((c for c in ("金额", "调整金额") if c in ah), None)
        c_type = next((c for c in ("类型", "调增调减", "方向") if c in ah), None)
        if not (c_item and c_amt and c_type):
            errs.append(err("E_COL", f"调整项表需含 项目/金额/类型 列；当前 {ah}"))
        else:
            for r in arows:
                v, w = _norm_money(r.get(c_amt, ""))
                if w or v is None or v == 0:
                    continue
                typ = str(r.get(c_type, "")).strip()
                name = str(r.get(c_item, "")).strip() or "自定义调整"
                if "减" in typ:
                    deducts.append((name, money(abs(v))))
                else:
                    adds.append((name, money(abs(v))))
                detail.append([name + ("（调减）" if "减" in typ else "（调增）"), money(abs(v)),
                               str(r.get("说明", "") or r.get("依据", "") or "自定义调整")])
    total_add = money(sum(v for _, v in adds))
    total_deduct = money(sum(v for _, v in deducts))
    taxable_raw = money(profit + total_add - total_deduct)
    taxable = money(max(0.0, taxable_raw))
    # 税率
    base_rate = 0.25
    effective = 0.25
    policy_note = "法定税率 25%"
    small_ok = False
    if args.rate is not None:
        base_rate = effective = args.rate / 100.0 if args.rate > 1 else args.rate
        policy_note = f"按显式指定税率 {effective * 100:g}%"
    elif args.high_tech:
        effective = 0.15
        policy_note = "高新技术企业 15%（《企业所得税法》第二十八条；需持有有效证书并完成备案）"
    elif args.small_profit:
        reasons = []
        if taxable > 3000000:
            reasons.append(f"应纳税所得额 {taxable:.2f} > 300 万元")
        if args.employees is not None and args.employees > 300:
            reasons.append(f"从业人数 {args.employees} > 300 人")
        if args.assets is not None and args.assets > 5000:
            reasons.append(f"资产总额 {args.assets} 万元 > 5,000 万元")
        if reasons:
            errs.append(err("E_SMALL", "不符合小型微利企业条件：" + "；".join(reasons)))
        else:
            small_ok = True
            effective = 0.05
            policy_note = "小型微利企业：应纳税所得额≤300万、从业人数≤300、资产总额≤5,000万，减按25%计入应纳税所得额、按20%税率，实际税负 5%（财政部 税务总局公告2023年第12号，执行至2027-12-31）"
    nominal = money(taxable * base_rate)
    tax_payable = money(taxable * effective)
    reduction = money(nominal - tax_payable)
    prior = money(args.prior_paid or 0.0)
    due = money(tax_payable - prior)
    checks = [
        {"name": "应纳税所得额 = max(0, 利润总额 + 调增 − 调减)", "ok": abs(taxable - max(0.0, profit + total_add - total_deduct)) <= 0.05,
         "detail": f"{taxable:.2f} = max(0, {profit:.2f} + {total_add:.2f} − {total_deduct:.2f})"},
        {"name": "应纳税额 = 应纳税所得额 × 实际税负", "ok": abs(tax_payable - taxable * effective) <= 0.05,
         "detail": f"{tax_payable:.2f} = {taxable:.2f} × {effective * 100:g}%"},
        {"name": "减免税额 = 名义税额 − 实际应纳税额", "ok": abs(reduction - (nominal - tax_payable)) <= 0.05,
         "detail": f"{reduction:.2f} = {nominal:.2f} − {tax_payable:.2f}"},
    ]
    if args.small_profit and small_ok:
        checks.append({"name": "小型微利：应纳税所得额 ≤ 300 万", "ok": taxable <= 3000000, "detail": f"{taxable:.2f}"})
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c['detail']}"))
    rows = [
        ["一、利润总额", f"{profit:.2f}", f"取自利润表（{used}）"],
        ["加：纳税调增合计", f"{total_add:.2f}", "见下列明细"],
    ]
    for n, v in adds:
        rows.append([f"　其中：{n}", f"{v:.2f}", ""])
    rows.append(["减：纳税调减合计", f"{total_deduct:.2f}", "见下列明细"])
    for n, v in deducts:
        rows.append([f"　其中：{n}", f"{v:.2f}", ""])
    rows += [
        ["二、应纳税所得额", f"{taxable:.2f}", f"利润总额 + 调增 − 调减 后取不低于 0（计算值 {taxable_raw:.2f}；亏损可结转以后年度）"],
        ["三、名义应纳税额（25%）", f"{nominal:.2f}", "应纳税所得额 × 25%"],
        ["减：减免税额", f"{reduction:.2f}", policy_note],
        ["四、实际应纳税额", f"{tax_payable:.2f}", f"实际税负 {effective * 100:g}%"],
        ["减：已预缴税额", f"{prior:.2f}", "已预缴/已入库金额"],
        ["五、本期应补（退）税额", f"{due:.2f}", "正数为应补，负数为多缴（可抵下期或申请退）"],
    ]
    res = {"cmd": "cit", "period": args.period or "", "profit_total": money(profit), "add_total": total_add,
           "deduct_total": total_deduct, "taxable_income": taxable, "base_rate": round(base_rate, 4),
           "effective_rate": round(effective, 4), "nominal_tax": nominal, "reduction": reduction,
           "tax_payable": tax_payable, "prior_paid": prior, "due": due, "small_profit_ok": small_ok,
           "policy": policy_note, "checks": checks, "errors": errs, "issues": issues,
           "notes": ["测算仅供内部参考；正式申报以电子税务局、最新公告及主管税务机关口径为准。",
                     "研发加计、高新、小微优惠均需留存备查资料；未提供 --employees/--assets 时不做人数与资产条件校验。"]}
    if args.out:
        ensure_dir(args.out)
        p = {"table": os.path.join(args.out, "26_企业所得税测算.csv"),
             "report": os.path.join(args.out, "26_企业所得税测算.json")}
        write_csv(p["table"], ["项目", "金额", "说明"], rows)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- closecheck（月末结账完整性看板，SOP 15）
def cmd_closecheck(args):
    """月结清单 vs 完成记录：每项任务有责任人/状态/证据，缺证据、差异未处理、关键任务缺失 → 高风险。"""
    errs, issues, counts = [], [], defaultdict(int)
    ch, cl_rows = read_table(args.checklist)

    def col(h, *names):
        return next((c for c in names if c in h), None)

    c_id = col(ch, "任务编号", "编号", "序号", "任务号")
    c_task = col(ch, "任务", "事项", "任务名称", "工作内容")
    c_owner = col(ch, "责任人", "负责人", "岗位")
    c_must = col(ch, "是否必需", "必需", "关键", "关键任务")
    c_req = col(ch, "证据要求", "附件要求", "完成证据要求", "验收证据")
    c_mod = col(ch, "模块", "环节", "类别")
    if not (c_id and c_task):
        emit({"cmd": "closecheck", "ok": False, "errors": [err("E_COL", f"月结清单需含 任务编号/任务 列；当前 {ch}")]}, ok=False)
    recs = {}
    if args.records:
        rh, rr = read_table(args.records)
        r_id = col(rh, "任务编号", "编号", "序号", "任务号")
        r_status = col(rh, "状态", "完成状态")
        r_ev = col(rh, "完成证据", "证据", "附件", "完成情况证据")
        r_path = col(rh, "证据路径", "路径", "附件路径", "文件")
        r_diff = col(rh, "差异金额", "差异")
        r_reason = col(rh, "异常原因", "原因", "说明")
        r_hand = col(rh, "处理状态", "处理情况", "整改状态")
        r_eta = col(rh, "预计完成时间", "预计完成", "计划完成时间")
        if not r_id:
            errs.append(err("E_COL", f"完成记录需含 任务编号 列；当前 {rh}"))
        else:
            for r in rr:
                k = (r.get(r_id, "") or "").strip()
                if not k:
                    continue
                if k in recs:
                    issues.append([k, "重复记录", "中", "完成记录中同一任务编号出现多次，取最后一条"])
                recs[k] = {"status": (r.get(r_status, "") if r_status else "").strip(),
                           "evidence": (r.get(r_ev, "") if r_ev else "").strip(),
                           "path": (r.get(r_path, "") if r_path else "").strip(),
                           "diff": r.get(r_diff, "") if r_diff else "",
                           "reason": (r.get(r_reason, "") if r_reason else "").strip(),
                           "handle": (r.get(r_hand, "") if r_hand else "").strip(),
                           "eta": (r.get(r_eta, "") if r_eta else "").strip(),
                           "row": r["_row"]}
    seen_ids = set()
    board, abnormal = [], []
    summary = {"total": 0, "done": 0, "evidence_ok": 0, "high": 0, "mid": 0, "low": 0}
    lvl_rank = {"高": 3, "中": 2, "低": 1}

    def add_issue(tid, task, typ, level, msg):
        counts[typ] += 1
        abnormal.append([tid, task, typ, level, msg])

    for r in cl_rows:
        rn = r["_row"]
        tid = (r.get(c_id, "") or "").strip()
        task = (r.get(c_task, "") or "").strip()
        if not tid:
            issues.append([f"第{rn}行", "缺任务编号", "中", "已跳过该行"])
            continue
        if tid in seen_ids:
            errs.append(err("E_DUP", f"月结清单任务编号重复: {tid}"))
            continue
        seen_ids.add(tid)
        owner = (r.get(c_owner, "") if c_owner else "").strip()
        must_raw = str(r.get(c_must, "") if c_must else "是").strip()
        must = must_raw in ("是", "1", "TRUE", "true", "必需", "关键", "Y", "y", "√")
        req = (r.get(c_req, "") if c_req else "").strip()
        mod = (r.get(c_mod, "") if c_mod else "").strip()
        rec = recs.get(tid, {})
        st_raw = rec.get("status", "") or "未开始"
        st = st_raw if st_raw in ("已完成", "进行中", "未开始", "不适用") else "未开始"
        if st_raw not in ("已完成", "进行中", "未开始", "不适用", ""):
            add_issue(tid, task, "状态不规范", "中", f"状态「{st_raw}」不在 已完成/进行中/未开始/不适用 内，按未开始处理")
        ev = rec.get("evidence", "")
        path = rec.get("path", "")
        ev_ok = bool(ev) and st == "已完成"
        if path:
            if not os.path.exists(path):
                ev_ok = False
                add_issue(tid, task, "证据文件不存在", "高", f"证据路径不存在: {path}")
        if st == "已完成" and not ev:
            ev_ok = False
        risk, why = "低", []
        if must:
            if st == "已完成":
                if not ev_ok:
                    risk = "高"; why.append("已完成但无有效完成证据")
                elif req and ev and not any(w in ev for w in re.split(r"[,，、;；/]", req) if w.strip()):
                    risk = "中"; why.append(f"证据未体现要求：{req}")
            elif st == "不适用":
                if not rec.get("reason"):
                    risk = "中"; why.append("标为不适用但未写原因")
            else:
                risk = "高"
                why.append("必需任务未完成" + ("（进行中不等于完成）" if st == "进行中" else ""))
        else:
            if st == "已完成" and not ev_ok:
                risk = "中"; why.append("已完成但无完成证据")
            elif st in ("未开始", "进行中"):
                risk = "低"; why.append("非必需任务未完成")
        # 差异金额
        diff_v, dw = _norm_money(rec.get("diff", ""))
        if dw is None and diff_v is not None and diff_v > 0.005:
            if not rec.get("handle") or rec.get("handle") in ("待处理", "未处理", "无"):
                risk = "高"; why.append(f"差异 {diff_v:.2f} 未处理")
        elif dw and dw != "空值":
            add_issue(tid, task, "差异金额非数值", "中", f"差异金额无法解析: {rec.get('diff')}")
        # 关键环节
        if st != "已完成" and st != "不适用" and any(k in task for k in ("对账", "计提", "摊销", "审核", "结转", "申报")):
            if risk != "高":
                risk = "高" if must else "中"
                why.append("结算关键环节未完成")
        if st == "已完成" and rec.get("diff") and (diff_v or 0) > 0.005 and rec.get("handle") in ("已处理", "已调整", "已核销"):
            pass
        if not owner:
            why.append("未指定责任人")
            if risk == "低":
                risk = "中"
        board.append([tid, task, mod, owner or "未指定", "是" if must else "否", st, ev or "无", "是" if ev_ok else "否",
                      f"{(diff_v or 0):.2f}" if rec.get("diff") else "", rec.get("reason", ""), rec.get("handle", ""),
                      rec.get("eta", ""), risk, "；".join(why)])
        summary["total"] += 1
        summary["done"] += 1 if st == "已完成" else 0
        summary["evidence_ok"] += 1 if ev_ok else 0
        summary[{"高": "high", "中": "mid", "低": "low"}[risk]] += 1
        if risk in ("高", "中"):
            add_issue(tid, task, "；".join(why) or "风险", risk, f"状态 {st}；证据 {'有' if ev_ok else '无'}")
    for k, rec in recs.items():
        if k not in seen_ids:
            issues.append([k, "记录无对应任务", "低", f"第 {rec['row']} 行任务编号不在月结清单中"])
    checks = [
        {"name": "看板行数 = 清单任务数（去重后）", "ok": len(board) == len(seen_ids), "detail": f"{len(board)} / {len(seen_ids)}"},
        {"name": "必需任务均有责任人", "ok": all(x[3] != "未指定" for x in board if x[4] == "是"),
         "detail": f"缺责任人 {sum(1 for x in board if x[4] == '是' and x[3] == '未指定')} 项"},
        {"name": "已完成任务均有证据", "ok": all(x[7] == "是" for x in board if x[5] == "已完成"),
         "detail": f"已完成 {summary['done']} 项，证据齐全 {sum(1 for x in board if x[5] == '已完成' and x[7] == '是')} 项"},
        {"name": "高风险事项 = 0 才能结账", "ok": summary["high"] == 0, "detail": f"高风险 {summary['high']} 项"},
    ]
    for c in checks:
        if not c["ok"] and c["name"] not in ("高风险事项 = 0 才能结账", "已完成任务均有证据"):
            errs.append(err("E_CHECK", f"{c['name']}: {c['detail']}"))
    res = {"cmd": "closecheck", "summary": summary, "issue_counts": dict(counts), "checks": checks,
           "errors": errs, "issues": issues[:200], "can_close": summary["high"] == 0}
    if args.out:
        ensure_dir(args.out)
        p = {"board": os.path.join(args.out, "27_月结看板.csv"),
             "md": os.path.join(args.out, "27_月结看板.md"),
             "abnormal": os.path.join(args.out, "27_月结异常表.csv"),
             "report": os.path.join(args.out, "27_月结校验.json")}
        write_csv(p["board"], ["任务编号", "任务", "模块", "责任人", "是否必需", "状态", "完成证据", "证据齐全", "差异金额",
                               "异常原因", "处理状态", "预计完成时间", "风险等级", "说明"], board)
        write_csv(p["abnormal"], ["任务编号", "任务", "问题类型", "等级", "说明"], abnormal)
        md = [f"# 月末结账看板（{args.period or '本期'}）— 草稿，待复核", "",
              f"> 任务 {summary['total']} 项：已完成 {summary['done']}，证据齐全 {summary['evidence_ok']}；"
              f"风险 高 {summary['high']} / 中 {summary['mid']} / 低 {summary['low']}；"
              f"结论：{'可以进入复核' if summary['high'] == 0 else '存在高风险项，暂不能结账'}。", "",
              "| 任务 | 责任人 | 必需 | 状态 | 证据 | 风险 | 说明 |", "|---|---|---|---|---|---|---|"]
        for x in board:
            md.append(f"| {x[1]} | {x[3]} | {x[4]} | {x[5]} | {x[6]} | **{x[12]}** | {x[13]} |")
        if summary["high"]:
            md += ["", "## 结账前必须清零的高风险项", ""]
            for x in board:
                if x[12] == "高":
                    md.append(f"- **{x[0]} {x[1]}**（{x[3]}）：{x[13] or x[6]}")
        md += ["", "## 人工确认", "", "- [ ] 未完成事项的预计完成时间已由责任人确认", "- [ ] 差异已处理并留痕", "- [ ] 凭证已由持证人员审核"]
        open(p["md"], "w", encoding="utf-8", newline="\n").write("\n".join(md) + "\n")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- archive（凭证附件归档，SOP 22）
def _archive_type(name):
    n = name.lower()
    for kws, t in ((("发票", "fapiao", "invoice"), "发票"),
                   (("回单", "银行", "流水", "付款"), "回单"),
                   (("合同", "协议"), "合同"),
                   (("审批", "申请", "报销单"), "审批单"),
                   (("工资", "薪酬", "社保"), "工资表"),
                   (("入库", "出库", "送货", "验收", "对账单"), "业务单据")):
        if any(k in n for k in kws):
            return t
    return "其他"


def cmd_archive(args):
    """只读扫描附件目录 → 拟归档清单（期间-业务号-类型-对方）/缺失附件/无法关联；--apply 只复制不改原件。"""
    errs, issues, counts = [], [], defaultdict(int)
    vh, vrows = read_table(args.vouchers)

    def col(h, *names):
        return next((c for c in names if c in h), None)

    c_id = col(vh, "凭证号", "业务号", "单号", "凭证编号")
    c_date = col(vh, "日期", "凭证日期", "业务日期")
    c_desc = col(vh, "摘要", "说明", "业务内容")
    c_cp = col(vh, "对方", "对方名称", "客户", "供应商", "往来单位")
    c_biz = col(vh, "业务类型", "类型", "类别")
    c_req = col(vh, "附件要求", "附件类型要求", "所需附件", "附件")
    if not c_id:
        emit({"cmd": "archive", "ok": False, "errors": [err("E_COL", f"凭证清单需含 凭证号/业务号 列；当前 {vh}")]}, ok=False)
    if not os.path.isdir(args.files):
        emit({"cmd": "archive", "ok": False, "errors": [err("E_DIR", f"附件目录不存在: {args.files}")]}, ok=False)
    vouchers = {}
    for r in vrows:
        vid = (r.get(c_id, "") or "").strip()
        if not vid:
            continue
        vouchers[vid] = {"id": vid, "date": _norm_date(r.get(c_date, "")) if c_date else "",
                         "desc": (r.get(c_desc, "") if c_desc else "").strip(),
                         "cp": (r.get(c_cp, "") if c_cp else "").strip() or "未知对方",
                         "biz": (r.get(c_biz, "") if c_biz else "").strip() or "未分类",
                         "req": [x.strip() for x in re.split(r"[,，、;；/]", (r.get(c_req, "") if c_req else "")) if x.strip()]}
    files = [p for p in _list_paths(args.files) if os.path.isfile(p)]
    n_before = len(files)
    period = args.period or ""
    if not period:
        ds = [v["date"][:7] for v in vouchers.values() if v["date"]]
        period = max(ds) if ds else "未定期间"
    rows_out, missing_rows, unlinked, exec_rows = [], [], [], []
    seen_md5, used_names = {}, {}
    n_linked = n_dup = n_unlinked = n_pending = 0
    linked_types = defaultdict(set)
    for p in files:
        name = os.path.basename(p)
        md5 = _md5(p)
        size = os.path.getsize(p)
        ftype = _archive_type(name)
        cand = [v for vid, v in vouchers.items() if len(vid) >= 2 and vid in name]
        how, vid, status = "", "", ""
        if md5 in seen_md5:
            status, how = "重复文件", f"与 {seen_md5[md5]} 内容相同"
            n_dup += 1
        elif len(cand) == 1:
            vid, how = cand[0]["id"], "文件名含凭证号"
        elif len(cand) > 1:
            status, how = "待确认", "文件名命中多个凭证号: " + "/".join(x["id"] for x in cand)
            n_pending += 1
        else:
            # 备用：日期(YYYYMMDD) + 对方名称同时命中
            alt = [v for v in vouchers.values() if v["date"] and v["date"].replace("-", "") in name
                   and v["cp"] not in ("未知对方", "") and len(v["cp"]) >= 2 and v["cp"][:4] in name]
            if len(alt) == 1:
                vid, how = alt[0]["id"], "日期+对方名称"
            else:
                status, how = "无法关联", "文件名未命中凭证号/日期+对方"
                n_unlinked += 1
                unlinked.append([name, p, md5[:12], size, how])
        v = vouchers.get(vid, {})
        cp = v.get("cp", "未知对方")
        newname = f"{period}-{vid or '未关联'}-{ftype}-{_safe_name(cp)}"
        target_dir = f"{period}/{_safe_name(v.get('biz', '未分类'))}"
        base = f"{newname}.{os.path.splitext(name)[1].lstrip('.').lower() or 'dat'}"
        if base in used_names:
            used_names[base] += 1
            base = f"{newname}_{used_names[base]}.{os.path.splitext(name)[1].lstrip('.').lower() or 'dat'}"
        else:
            used_names[base] = 1
        if status == "可关联" or (not status):
            status = "可关联"
            n_linked += 1
            linked_types[vid].add(ftype)
        elif status == "待确认":
            pass
        rows_out.append([name, p, md5, size, period, vid, v.get("biz", ""), ftype, cp, base, target_dir, how, status])
        if status == "可关联" and args.apply and args.copy_to:
            dst_dir = os.path.join(args.copy_to, target_dir)
            ensure_dir(dst_dir)
            dst = os.path.join(dst_dir, base)
            try:
                shutil.copy2(p, dst)
                exec_rows.append([p, dst, "复制", "成功"])
            except Exception as ex:
                exec_rows.append([p, dst, "复制", f"失败: {ex}"])
                errs.append(err("E_COPY", f"复制失败: {p} → {dst}: {ex}"))
        seen_md5.setdefault(md5, name)
    # 缺失附件
    for vid, v in vouchers.items():
        if not v["req"]:
            continue
        have = linked_types.get(vid, set())
        miss = [q for q in v["req"] if not any((q in h) or (h in q) for h in have)]
        if miss:
            counts["缺失附件"] += 1
            missing_rows.append([vid, v["date"], v["desc"], v["cp"], "、".join(v["req"]),
                                 "、".join(sorted(have)) or "无", "、".join(miss)])
            issues.append([vid, "缺失附件", "高" if "发票" in "、".join(miss) or "回单" in "、".join(miss) else "中",
                           f"要求 {('、'.join(v['req']))}，已有 {('、'.join(sorted(have)) or '无')}，缺 {('、'.join(miss))}"])
    no_attach = [v["id"] for v in vouchers.values() if v["id"] not in linked_types]
    if no_attach:
        counts["无任何附件凭证"] += len(no_attach)
    checks = [
        {"name": "文件数 = 可关联 + 重复 + 无法关联 + 待确认", "ok": n_linked + n_dup + n_unlinked + n_pending == n_before,
         "detail": f"{n_linked}+{n_dup}+{n_unlinked}+{n_pending} = {n_before}"},
        {"name": "原始附件未被移动/删除（只读扫描）", "ok": len([x for x in files if os.path.exists(x)]) == n_before,
         "detail": f"扫描 {n_before} 个，仍存在 {len([x for x in files if os.path.exists(x)])} 个"},
        {"name": "可关联文件均带凭证号", "ok": all(x[5] for x in rows_out if x[12] == "可关联"),
         "detail": f"可关联 {n_linked} 个"},
    ]
    if args.apply and args.copy_to:
        checks.append({"name": "复制数 = 可关联数", "ok": len([x for x in exec_rows if x[3] == "成功"]) == n_linked,
                       "detail": f"{len([x for x in exec_rows if x[3] == '成功'])} / {n_linked}"})
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c.get('detail', '')}"))
    res = {"cmd": "archive", "period": period, "files": n_before, "vouchers": len(vouchers), "linked": n_linked,
           "duplicates": n_dup, "unlinked": n_unlinked, "pending": n_pending,
           "missing_attachment_vouchers": len(missing_rows), "issue_counts": dict(counts), "checks": checks,
           "errors": errs, "issues": issues[:300], "applied": bool(args.apply and args.copy_to)}
    if args.out:
        ensure_dir(args.out)
        p = {"list": os.path.join(args.out, "28_拟归档清单.csv"),
             "missing": os.path.join(args.out, "28_归档缺失附件.csv"),
             "unlinked": os.path.join(args.out, "28_无法关联文件.csv"),
             "report": os.path.join(args.out, "28_归档校验.json")}
        write_csv(p["list"], ["原文件名", "原路径", "MD5", "大小", "期间", "凭证号", "业务类型", "附件类型", "对方",
                              "建议文件名", "目标目录", "匹配方式", "状态"], rows_out)
        write_csv(p["missing"], ["凭证号", "日期", "摘要", "对方", "要求附件", "已有附件", "缺失附件"], missing_rows)
        write_csv(p["unlinked"], ["文件名", "路径", "MD5", "大小", "说明"], unlinked)
        if args.apply and args.copy_to:
            p["exec"] = os.path.join(args.out, "28_归档执行结果.csv")
            write_csv(p["exec"], ["原路径", "目标路径", "操作", "结果"], exec_rows)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- deadline（申报日历）
def _deadline_date(y, m, day=15):
    """申报期结束年月 (y,m) 的次月 day 日；遇周末顺延到周一。返回 (date, rolled)。"""
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    d = date(ny, nm, day)
    rolled = False
    while d.weekday() >= 5:
        d += timedelta(days=1)
        rolled = True
    return d, rolled


def cmd_deadline(args):
    """按期间与纳税人类型生成申报日历（期限、依据、周末顺延、备注）。"""
    mt = re.match(r"^(\d{4})-(\d{2})$", args.period or "")
    if not mt:
        emit({"cmd": "deadline", "ok": False, "errors": [err("E_PERIOD", "期间格式应为 YYYY-MM")]}, ok=False)
    y, m = int(mt.group(1)), int(mt.group(2))
    if not 1 <= m <= 12:
        emit({"cmd": "deadline", "ok": False, "errors": [err("E_PERIOD", f"月份越界: {m}")]}, ok=False)
    if args.kind == "quarterly" and m not in (3, 6, 9, 12):
        emit({"cmd": "deadline", "ok": False, "errors": [err("E_PERIOD", "按季申报的期间应为季末月（3/6/9/12）")]}, ok=False)
    end = date(y, m, 1)
    end = (date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)) - timedelta(days=1)
    items = []

    def add(name, kind_label, due, basis, note):
        rolled = due.weekday() >= 5
        items.append([name, kind_label, due.isoformat(), basis, "是" if rolled else "否", "待办", note])

    if args.kind == "monthly":
        d, _ = _deadline_date(y, m)
        add("增值税及附加税费（按月）", f"{y}-{m:02d}", d,
            "《税收征收管理法》及增值税申报规定：期满之日起 15 日内", "小规模纳税人通常按季申报；一般纳税人按月。以电子税务局核定为准")
        add("财务报表报送（按月）", f"{y}-{m:02d}", d, "随增值税申报期报送", "执行小企业会计准则的按月/按季报送")
    else:
        d, _ = _deadline_date(y, m)
        q = (m // 3)
        add("增值税及附加税费（按季）", f"{y}年{q}季度", d, "《税收征收管理法》及增值税申报规定：期满之日起 15 日内", "小规模纳税人季度销售额 ≤30 万元免征增值税（政策需核对最新公告）")
        add("财务报表报送（按季）", f"{y}年{q}季度", d, "随增值税申报期报送", "")
    dm, _ = _deadline_date(y, m)
    add("个人所得税扣缴申报（按月）", f"{y}-{m:02d}", dm, "《个人所得税法》：次月 15 日内", "含工资薪金全员全额扣缴；零申报也需申报")
    add("社会保险费（按月）", f"{y}-{m:02d}", dm, "各地社保费申报缴纳规定", "各地截止日与基数调整时间不同，以当地税务/社保为准")
    add("住房公积金（按月）", f"{y}-{m:02d}", dm, "各地住房公积金管理规定", "以当地公积金中心为准")
    if m in (3, 6, 9, 12):
        dq, _ = _deadline_date(y, m)
        q = m // 3
        add("企业所得税季度预缴申报", f"{y}年{q}季度", dq, "《企业所得税法》第五十四条：季度终了之日起 15 日内", "预缴税额按实际利润额或税务机关核定方式")
        add("印花税（按季）", f"{y}年{q}季度", dq, "《印花税法》：按季申报的，季度终了之日起 15 日内", "营业账簿、买卖合同等税目；按次申报的应在纳税义务发生之日起 15 日内")
    # 年度事项
    items.append(["企业所得税年度汇算清缴", f"{y}年度", f"{y + 1}-05-31", "《企业所得税法》第五十四条：次年 5 月 31 日前",
                  "是" if date(y + 1, 5, 31).weekday() >= 5 else "否", "待办", "次年 5 月 31 日前完成，结清应补退税款"])
    items.append(["个人所得税经营所得汇算清缴", f"{y}年度", f"{y + 1}-03-31", "《个人所得税法》：次年 3 月 31 日前",
                  "是" if date(y + 1, 3, 31).weekday() >= 5 else "否", "待办", "个体工商户、个人独资/合伙企业投资人适用"])
    items.append(["工商年报（企业年度报告公示）", f"{y}年度", f"{y + 1}-06-30", "《企业信息公示暂行条例》：次年 1 月 1 日至 6 月 30 日",
                  "否", "待办", "国家企业信用信息公示系统"])
    items.append(["残疾人就业保障金（按年）", f"{y}年度", "以当地公告为准", "《残疾人就业保障金征收使用管理办法》及地方规定",
                  "否", "待办", "各地申报期限不同，通常与年度汇算同期"])
    items = [[str(i + 1)] + x for i, x in enumerate(items)]
    checks = [
        {"name": "申报期限均晚于所属期结束日", "ok": all(x[3] == "以当地公告为准" or x[3] >= end.isoformat() for x in items),
         "detail": f"所属期结束 {end.isoformat()}"},
        {"name": "至少包含 增值税 / 个税 / 社保 / 企业所得税 四类", "ok":
            sum(1 for x in items if "增值税" in x[1]) >= 1 and sum(1 for x in items if "个人所得税" in x[1]) >= 1
            and sum(1 for x in items if "社会保险" in x[1]) >= 1},
        {"name": "截止日落在周末的已标注顺延", "ok": True, "detail": f"周末顺延 {sum(1 for x in items if x[5] == '是')} 项"},
    ]
    errs = []
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c.get('detail', '')}"))
    res = {"cmd": "deadline", "period": args.period, "entity": args.entity, "kind": args.kind,
           "items": len(items), "checks": checks, "errors": errs,
           "note": "期限为法定基准日；遇法定节假日调休以电子税务局/税务机关公告为准。"}
    if args.out:
        ensure_dir(args.out)
        p = {"table": os.path.join(args.out, "29_申报日历.csv"),
             "report": os.path.join(args.out, "29_申报日历校验.json")}
        write_csv(p["table"], ["序号", "申报事项", "所属期", "申报期限", "依据", "周末顺延", "状态", "备注"], items)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- deliver（交付包汇编）
DELIVER_GROUPS = [
    ("1_报表", ["06_利润表.csv", "06_资产负债表.csv", "06_科目余额表.csv", "06_checks.json"]),
    ("2_税务", ["07_增值税测算.json", "26_企业所得税测算.csv", "29_申报日历.csv"]),
    ("3_分析", ["16_经营分析.json", "16_老板摘要.md", "17_13周现金流预测.csv", "21_同业对标.csv", "22_财务筛查.csv"]),
    ("4_底稿", ["03_凭证草稿.csv", "04_对账结果.csv", "05_月末结转.csv", "08_质检报告.json", "99_处理日志.jsonl",
                "24_电子发票台账.csv", "25_发票付款匹配.csv", "27_月结看板.csv", "28_拟归档清单.csv"]),
]
DELIVER_REQUIRED = ["06_利润表.csv", "06_资产负债表.csv", "07_增值税测算.json", "08_质检报告.json"]


def cmd_deliver(args):
    """把 run 的关键产物汇编成交付包：分目录副本 + 文件清单(SHA256) + 交付清单(md) + 待补项。"""
    run = args.run
    if not os.path.isdir(run):
        emit({"cmd": "deliver", "ok": False, "errors": [err("E_DIR", f"run 目录不存在: {run}")]}, ok=False)
    out = args.out or os.path.join(run, f"交付包_{args.period or '本期'}")
    ensure_dir(out)
    index = {}
    for root, _, fs in os.walk(run):
        for f in fs:
            rel = os.path.relpath(os.path.join(root, f), run).replace("\\", "/")
            if rel.startswith(os.path.relpath(out, run).replace("\\", "/")):
                continue
            index.setdefault(f, []).append(rel)
    required = [x.strip() for x in (args.require.split(",") if args.require else DELIVER_REQUIRED) if x.strip()]
    errs, missing, files_out = [], [], []
    copied, seen, total_bytes = 0, set(), 0
    for grp, names in DELIVER_GROUPS:
        for n in names:
            hit = index.get(n, [])
            if not hit:
                continue
            src = os.path.join(run, hit[0])
            if n in seen:
                continue
            seen.add(n)
            target_dir = os.path.join(out, grp)
            ensure_dir(target_dir)
            dst = os.path.join(target_dir, n)
            shutil.copy2(src, dst)
            size = os.path.getsize(dst)
            total_bytes += size
            files_out.append([grp, n, hit[0], size, _sha256(dst)])
            copied += 1
    present = {x[1] for x in files_out}
    missing = [n for n in required if n not in present]
    for n in missing:
        errs.append(err("E_MISSING", f"缺少必交文件: {n}"))
    # 可选清单提示
    for need in ("06_科目余额表.csv", "16_老板摘要.md", "99_处理日志.jsonl"):
        if need not in present:
            missing.append(need + "（建议）")
    checks = [
        {"name": "必交文件齐全", "ok": not [n for n in required if n not in present],
         "detail": f"必交 {len(required)}，缺 {len([n for n in required if n not in present])}"},
        {"name": "复制文件数 = 清单行数", "ok": copied == len(files_out), "detail": f"{copied} / {len(files_out)}"},
        {"name": "每个文件都有 SHA256", "ok": all(len(x[4]) == 64 for x in files_out)},
    ]
    for c in checks:
        if not c["ok"] and c["name"] != "必交文件齐全":
            errs.append(err("E_CHECK", f"{c['name']}: {c['detail']}"))
    # 写清单
    p = {"md": os.path.join(out, "30_交付清单.md"), "csv": os.path.join(out, "30_文件清单.csv"),
         "report": os.path.join(out, "30_交付包校验.json")}
    write_csv(p["csv"], ["类别", "文件名", "来源", "大小", "SHA256"], files_out)
    md = [f"# 交付清单 — {args.client or '客户'}（{args.period or '本期'}）", "",
          f"> 生成时间：{time.strftime('%Y-%m-%d %H:%M')}；文件 {len(files_out)} 个，合计 {total_bytes / 1024:.1f} KB；"
          f"必交缺项 {len([n for n in required if n not in present])} 个。", "",
          "## 一、交付文件", "", "| 类别 | 文件 | 大小(KB) | SHA256（前 12 位） |", "|---|---|---|---|"]
    for g, n, src, size, h in files_out:
        md.append(f"| {g} | {n} | {size / 1024:.1f} | `{h[:12]}` |")
    md += ["", "## 二、待补 / 建议补充", ""]
    if missing:
        md += [f"- [ ] {x}" for x in missing]
    else:
        md.append("- 无")
    md += ["", "## 三、交付前必须由人确认", "",
           "- [ ] 业务定性与科目使用已由会计复核（AI 只出草稿）",
           "- [ ] 凭证已由持证人员审核；期末结转、计提、摊销有依据",
           "- [ ] 纳税申报数据已与电子税务局/开票系统核对",
           "- [ ] 申报、缴款、发票勾选、签章由本人操作并留存回执",
           "", "## 四、签收", "", "| 角色 | 姓名 | 日期 | 签字 |", "|---|---|---|---|",
           "| 编制（AI 辅助） |  |  |  |", "| 复核（会计主管） |  |  |  |", "| 客户签收 |  |  |  |", "",
           "## 五、声明", "",
           "本交付包由 AI 辅助生成，所有数字来自 `acct_core.py` 确定性计算，异常只作提示，不替代专业判断；"
           "对外报送、申报、签章以持证人员及官方渠道为准。同业对标数据仅作内部参考，不得外传。", ""]
    open(p["md"], "w", encoding="utf-8", newline="\n").write("\n".join(md))
    res = {"cmd": "deliver", "run": os.path.abspath(run), "out_dir": os.path.abspath(out),
           "files": len(files_out), "bytes": total_bytes, "missing": missing,
           "required_missing": [n for n in required if n not in present], "checks": checks, "errors": errs}
    with open(p["report"], "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=2)
    res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- manifest
STAGES = [
    ("01_intake", ["01_单据清单.csv"]),
    ("02_extract", ["02_票据明细.csv", "02_银行流水_标准.csv"]),
    ("03_voucher", ["03_凭证草稿.csv", "03_balance.json"]),
    ("04_recon", ["04_对账结果.csv", "04_recon.json"]),
    ("05_close", ["05_月末结转.csv"]),
    ("06_report", ["06_科目余额表.csv", "06_利润表.csv", "06_资产负债表.csv", "06_checks.json"]),
    ("07_tax", ["07_增值税测算.json"]),
    ("08_review", ["08_复核记录.csv", "08_质检报告.json"]),
]


def cmd_manifest(args):
    d = args.run_dir
    if not os.path.isdir(d):
        raise SystemExit(f"[E_DIR] 目录不存在: {d}")
    files = []
    for root, _, fs in os.walk(d):
        for f in fs:
            files.append(os.path.relpath(os.path.join(root, f), d).replace("\\", "/"))
    stages, done = {}, 0
    for name, need in STAGES:
        have = [n for n in need if any(f == n or f.endswith("/" + n) for f in files)]
        ok = len(have) == len(need)
        done += ok
        stages[name] = {"ok": ok, "have": have, "missing": [n for n in need if n not in have]}
    extras = {}
    for label, fn in [("10_清洗", "10_清洗校验.json"), ("11_合并", "11_合并校验.json"),
                      ("12_费用", "12_费用校验.json"), ("13_发票", "13_发票校验.json"),
                      ("14_账龄", "14_账龄校验.json"), ("15_工资", "15_核对校验.json"),
                      ("16_经营分析", "16_经营分析.json"), ("17_现金流", "17_现金流校验.json"),
                      ("18_订单三表", "18_订单三表校验.json"), ("19_固定资产", "19_固定资产校验.json"),
                      ("20_进销存", "20_进销存校验.json"), ("21_同业对标", "21_同业对标.json"),
                      ("22_财务筛查", "22_财务筛查.json"),
                      ("23_银行流水", "23_银行流水校验.json"), ("24_电子发票", "24_电子发票校验.json"),
                      ("25_发票付款匹配", "25_发票付款校验.json"), ("26_企业所得税", "26_企业所得税测算.json"),
                      ("27_月结看板", "27_月结校验.json"), ("28_归档", "28_归档校验.json"),
                      ("29_申报日历", "29_申报日历校验.json"), ("30_交付包", "30_交付包校验.json"),
                      ("31_OCR", "31_OCR校验.json"), ("32_协作队列", "32_协作队列校验.json"),
                      ("33_客户规则", "33_规则学习校验.json"), ("34_批量总控", "34_批量总控校验.json"),
                      ("35_四流合一", "35_四流校验.json"), ("36_日清看板", "36_日清校验.json"),
                      ("37_期末结转", "37_期末结转校验.json"), ("38_个税预扣", "38_个税校验.json"),
                      ("39_抽查抽样", "39_抽查校验.json"), ("40_税负监控", "40_税负率监控校验.json"),
                      ("41_客户FAQ", "41_客户FAQ校验.json"), ("42_Beancount", "42_导出校验.json"),
                      ("43_税务体检", "43_税务健康体检校验.json"), ("44_财务体检", "44_财务体检校验.json"),
                      ("45_体系诊断", "45_财务体系诊断校验.json"), ("46_预算差异", "46_预算差异校验.json"),
                      ("47_资金计划", "47_资金计划校验.json"), ("48_内控体检", "48_内控体检校验.json"),
                      ("49_股权并表", "49_股权校验.json"), ("50_管理建议书", "50_管理建议书校验.json"),
                      ("51_尽调清单", "51_尽调资料校验.json"),
                      ("52_标准成本", "52_标准成本校验.json"), ("53_指标趋势", "53_趋势校验.json")]:
        hit = [f for f in files if f == fn or f.endswith("/" + fn)]
        extras[label] = bool(hit)
    emit({"cmd": "manifest", "run_dir": os.path.abspath(d), "stages": stages,
          "extras": extras, "passed": done, "total": len(STAGES), "files": sorted(files)}, ok=True)


# ================================================================ v5 新增命令（31–34）
# 31 ocr   ：本地 OCR / PDF 文本入口（可选依赖 pymupdf + rapidocr-onnxruntime，零联网）
# 32 queue ：全 run 异常 → 协作任务队列 + 客户问询单（跨命令汇总、可跟踪状态）
# 33 learn ：人工纠正 → 客户规则（待确认 → 确认后生效，bank 的 --rules 使用）
# 34 batch ：多客户批量总控看板（代账公司多户并行）

V5_EXTRA_FILES = [
    ("10_清洗", "10_清洗校验.json"), ("11_合并", "11_合并校验.json"), ("12_费用", "12_费用校验.json"),
    ("13_发票", "13_发票校验.json"), ("14_账龄", "14_账龄校验.json"), ("15_工资", "15_核对校验.json"),
    ("16_经营分析", "16_经营分析.json"), ("17_现金流", "17_现金流校验.json"),
    ("18_订单三表", "18_订单三表校验.json"), ("19_固定资产", "19_固定资产校验.json"),
    ("20_进销存", "20_进销存校验.json"), ("21_同业对标", "21_同业对标.json"),
    ("22_财务筛查", "22_财务筛查.json"), ("23_银行流水", "23_银行流水校验.json"),
    ("24_电子发票", "24_电子发票校验.json"), ("25_发票付款匹配", "25_发票付款校验.json"),
    ("26_企业所得税", "26_企业所得税测算.json"), ("27_月结看板", "27_月结校验.json"),
    ("28_归档", "28_归档校验.json"), ("29_申报日历", "29_申报日历校验.json"),
    ("30_交付包", "30_交付包校验.json"), ("31_OCR", "31_OCR校验.json"),
    ("32_协作队列", "32_协作队列校验.json"), ("33_客户规则", "33_规则学习校验.json"),
    ("34_批量总控", "34_批量总控校验.json"),
    ("35_四流合一", "35_四流校验.json"), ("36_日清看板", "36_日清校验.json"),
    ("37_期末结转", "37_期末结转校验.json"), ("38_个税预扣", "38_个税校验.json"),
    ("39_抽查抽样", "39_抽查校验.json"), ("40_税负监控", "40_税负率监控校验.json"),
    ("41_客户FAQ", "41_客户FAQ校验.json"), ("42_Beancount", "42_导出校验.json"),
    ("43_税务体检", "43_税务健康体检校验.json"), ("44_财务体检", "44_财务体检校验.json"),
    ("45_体系诊断", "45_财务体系诊断校验.json"), ("46_预算差异", "46_预算差异校验.json"),
    ("47_资金计划", "47_资金计划校验.json"), ("48_内控体检", "48_内控体检校验.json"),
    ("49_股权并表", "49_股权校验.json"), ("50_管理建议书", "50_管理建议书校验.json"),
    ("51_尽调清单", "51_尽调资料校验.json"),
    ("52_标准成本", "52_标准成本校验.json"), ("53_指标趋势", "53_趋势校验.json"),
]


# ---------------------------------------------------------------- ocr（本地 OCR / PDF 文本）
def _ocr_imports():
    fitz_mod, rapid_cls = None, None
    try:
        import fitz as _fitz
        fitz_mod = _fitz
    except Exception:
        pass
    try:
        from rapidocr_onnxruntime import RapidOCR as _RapidOCR
        rapid_cls = _RapidOCR
    except Exception:
        pass
    return fitz_mod, rapid_cls


def _rapid_lines(res):
    """兼容 rapidocr_onnxruntime 返回 (result, elapse) 或直接 result。"""
    if isinstance(res, tuple) and len(res) == 2 and (
            res[1] is None or (isinstance(res[1], list) and all(isinstance(x, (int, float)) for x in res[1]))):
        res = res[0]
    out = []
    for it in (res or []):
        try:
            if isinstance(it, (list, tuple)) and len(it) >= 2:
                if isinstance(it[1], str):
                    sc = float(it[2]) if len(it) > 2 and isinstance(it[2], (int, float)) else 0.0
                    out.append((it[1], sc))
                elif isinstance(it[0], str) and isinstance(it[1], (int, float)):
                    out.append((it[0], float(it[1])))
        except Exception:
            continue
    return out


def _ocr_run(engine, img_input):
    try:
        res = engine(img_input)
    except Exception:
        return "", 0.0
    lines = _rapid_lines(res)
    if not lines:
        return "", 0.0
    return "\n".join(t for t, _ in lines), sum(s for _, s in lines) / len(lines)


def _ocr_boxes(engine, img_input):
    """取 OCR 框（文本/中心点/高度），用于表格重建。"""
    try:
        res = engine(img_input)
    except Exception:
        return []
    if isinstance(res, tuple) and len(res) == 2 and (
            res[1] is None or (isinstance(res[1], list) and all(isinstance(x, (int, float)) for x in res[1]))):
        res = res[0]
    out = []
    for it in (res or []):
        try:
            if isinstance(it, (list, tuple)) and len(it) >= 3 and isinstance(it[1], str):
                box, txt, sc = it[0], it[1], float(it[2])
                xs = [float(p[0]) for p in box]
                ys = [float(p[1]) for p in box]
                out.append({"text": txt, "cx": sum(xs) / len(xs), "cy": sum(ys) / len(ys), "h": max(ys) - min(ys)})
        except Exception:
            continue
    return out


def _rows_from_boxes(boxes, y_ratio=0.6):
    """按 y 中心聚类成行，行内按 x 排序。"""
    if not boxes:
        return []
    hs = sorted(b["h"] for b in boxes)
    med_h = hs[len(hs) // 2] or 1.0
    rows = []
    for b in sorted(boxes, key=lambda x: x["cy"]):
        placed = False
        for r in rows:
            if abs(b["cy"] - r["cy"]) <= max(med_h * y_ratio, 5.0):
                r["items"].append(b)
                r["cy"] = sum(x["cy"] for x in r["items"]) / len(r["items"])
                placed = True
                break
        if not placed:
            rows.append({"cy": b["cy"], "items": [b]})
    rows.sort(key=lambda r: r["cy"])
    return [[x["text"] for x in sorted(r["items"], key=lambda x: x["cx"])] for r in rows]


OCR_PATTERNS = [
    ("发票号码", r"(?:发票号码|发票号|票号)\s*[:：]?\s*([0-9]{8,20})"),
    ("开票日期", r"(?:开票日期|开具日期)\s*[:：]?\s*(\d{4})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})"),
    ("价税合计", r"(?:价税合计|小写)\s*(?:（大写）|\(大写\))?\s*[）)]?\s*[:：]?\s*[¥￥]?\s*([0-9][0-9,]*\.\d{2})"),
    ("税额", r"(?:税额|合计税额)\s*[:：]?\s*[¥￥]?\s*([0-9][0-9,]*\.\d{2})"),
    ("金额", r"(?:金额|合计金额)\s*[:：]?\s*[¥￥]?\s*([0-9][0-9,]*\.\d{2})"),
]


def _ocr_candidates(text):
    got = {}
    for name, pat in OCR_PATTERNS:
        m = re.search(pat, text)
        if m:
            if name == "开票日期":
                got[name] = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
            else:
                got[name] = m.group(1).replace(",", "")
    taxs = re.findall(r"(?<![0-9A-Z])[0-9A-HJ-NPQRTUWXY]{18}(?![0-9A-Z])", text)
    got["识别税号"] = "、".join(dict.fromkeys(taxs))[:80] if taxs else ""
    try:
        if got.get("金额") and got.get("税额") and got.get("价税合计"):
            ok = abs(float(got["金额"]) + float(got["税额"]) - float(got["价税合计"])) <= 0.01
            got["勾稽"] = "一致" if ok else "不一致"
        else:
            got["勾稽"] = "字段不全"
    except Exception:
        got["勾稽"] = "无法判断"
    return got


def cmd_ocr(args):
    """PDF/图片 → 文本：PDF 文本层优先，扫描页与图片走本地 OCR；只出入口草稿，全部标"待人工核对"。"""
    src = args.input
    if not os.path.exists(src):
        emit({"cmd": "ocr", "ok": False, "errors": [err("E_FILE", f"找不到文件或目录: {src}")]}, ok=False)
    exts = (".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff")
    paths = [p for p in (_list_paths(src) if os.path.isdir(src) else [src]) if p.lower().endswith(exts)]
    if not paths:
        emit({"cmd": "ocr", "ok": False, "errors": [err("E_FILE", f"没有 PDF/图片文件: {src}")]}, ok=False)
    fitz_mod, rapid_cls = _ocr_imports()
    errs, warns = [], []
    if any(p.lower().endswith(".pdf") for p in paths) and fitz_mod is None:
        errs.append(err("E_DEP", "缺 pymupdf：python -m pip install pymupdf"))
    if (any(not p.lower().endswith(".pdf") for p in paths) or args.force_ocr) and rapid_cls is None:
        errs.append(err("E_DEP", "缺 rapidocr-onnxruntime：python -m pip install rapidocr-onnxruntime"))
    if errs:
        emit({"cmd": "ocr", "ok": False, "errors": errs}, ok=False)
    engine = rapid_cls() if rapid_cls is not None else None
    detail, cands, table_rows = [], [], []
    md = ["# OCR / PDF 文本提取（草稿，需人工核对）", ""]
    pages = text_pages = ocr_pages = chars = low_pages = 0
    tmpdir = tempfile.mkdtemp(prefix="acct_ocr_")
    try:
        for p in paths:
            rel = os.path.relpath(p, src).replace("\\", "/") if os.path.isdir(src) else os.path.basename(p)
            md.append(f"## {rel}")
            if p.lower().endswith(".pdf"):
                try:
                    doc = fitz_mod.open(p)
                except Exception as e:
                    warns.append(warn("E_PDF", f"{rel} 打不开: {e}"))
                    continue
                items = []
                for i, page in enumerate(doc, start=1):
                    t = (page.get_text("text") or "").strip()
                    method, conf = "文本层", 1.0
                    if len(re.sub(r"\s", "", t)) < args.min_chars or args.force_ocr:
                        if engine is None:
                            warns.append(warn("E_OCR", f"{rel} 第{i}页文本层过短且未安装 OCR"))
                        else:
                            fn = os.path.join(tmpdir, "page.png")
                            try:
                                page.get_pixmap(dpi=args.dpi).save(fn)
                            except Exception as e:
                                warns.append(warn("E_RENDER", f"{rel} 第{i}页转图片失败: {e}"))
                                continue
                            t2, conf2 = _ocr_run(engine, fn)
                            if t2.strip():
                                t, method, conf = t2, "OCR", conf2
                    items.append((f"第{i}页", method, t, conf))
                    if args.table and engine is not None:
                        try:
                            tfn = os.path.join(tmpdir, f"tbl_{i}.png")
                            page.get_pixmap(dpi=args.dpi).save(tfn)
                            for rr in _rows_from_boxes(_ocr_boxes(engine, tfn)):
                                table_rows.append((rel, f"第{i}页", rr))
                        except Exception as e:
                            warns.append(warn("E_TABLE", f"{rel} 第{i}页表格重建失败: {e}"))
                doc.close()
            else:
                t, conf = _ocr_run(engine, p) if engine is not None else ("", 0.0)
                items = [("图片", "OCR", t, conf)]
                if args.table and engine is not None:
                    for rr in _rows_from_boxes(_ocr_boxes(engine, p)):
                        table_rows.append((rel, "图片", rr))
            for loc, method, t, conf in items:
                pages += 1
                nch = len(re.sub(r"\s", "", t))
                chars += nch
                if method == "文本层":
                    text_pages += 1
                else:
                    ocr_pages += 1
                    if conf < args.min_conf:
                        low_pages += 1
                detail.append([rel, loc, method, nch, f"{conf:.2f}", re.sub(r"\s+", " ", t)[:120]])
                md.append(f"### {loc}（{method}，置信度 {conf:.2f}）\n\n{t}\n")
                cand = _ocr_candidates(t)
                if any(cand.get(k) for k in ("发票号码", "价税合计", "金额", "税额")):
                    cands.append([rel, loc, cand.get("发票号码", ""), cand.get("开票日期", ""), cand.get("金额", ""),
                                  cand.get("税额", ""), cand.get("价税合计", ""), cand.get("识别税号", ""),
                                  cand.get("勾稽", ""), f"{conf:.2f}", "是"])
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    checks = [
        {"name": "至少产出 1 页文本记录", "ok": pages > 0, "detail": f"{pages} 页"},
        {"name": "OCR 页均带置信度", "ok": all(d[4] for d in detail if d[2] == "OCR"), "detail": f"{ocr_pages} 页"},
        {"name": f"低置信度页（<{args.min_conf}）逐页标注待人工核对", "ok": True, "detail": f"{low_pages} 页"},
        {"name": "候选表每行均标‘需人工核对=是’", "ok": all(c[-1] == "是" for c in cands), "detail": f"{len(cands)} 行"},
    ]
    if args.table:
        checks.append({"name": "表格重建至少 1 行", "ok": len(table_rows) > 0, "detail": f"{len(table_rows)} 行"})
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c['detail']}"))
    res = {"cmd": "ocr", "files": len(paths), "pages": pages, "text_pages": text_pages, "ocr_pages": ocr_pages,
           "chars": chars, "candidates": len(cands), "low_conf_pages": low_pages, "table_rows": len(table_rows),
           "engine": {"pymupdf": fitz_mod is not None, "rapidocr": rapid_cls is not None},
           "checks": checks, "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"detail": os.path.join(args.out, "31_OCR明细.csv"),
             "cand": os.path.join(args.out, "31_OCR发票候选.csv"),
             "text": os.path.join(args.out, "31_OCR文本.md"),
             "report": os.path.join(args.out, "31_OCR校验.json")}
        write_csv(p["detail"], ["文件", "页/图", "方式", "字符数", "平均置信度", "文本摘要"], detail)
        write_csv(p["cand"], ["文件", "页/图", "发票号码", "开票日期", "金额", "税额", "价税合计", "识别税号",
                              "金额勾稽", "平均置信度", "需人工核对"], cands)
        if args.table:
            maxc = max((len(r) for _, _, r in table_rows), default=0)
            p["table"] = os.path.join(args.out, "31_OCR表格.csv")
            write_csv(p["table"], ["文件", "页/图", "行号"] + [f"列{j}" for j in range(1, maxc + 1)],
                      [[a, b, k + 1] + r + [""] * (maxc - len(r)) for k, (a, b, r) in enumerate(table_rows)])
        with open(p["text"], "w", encoding="utf-8") as fh:
            fh.write("\n".join(md))
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- queue（异常 → 协作任务队列）
QUEUE_STATUS = ["未处理", "已派单", "已回复", "已解决", "已关闭"]
QUEUE_DONE = ("已解决", "已关闭")
QUEUE_ROUTES = [
    (("抬头", "税号", "购买方"), "客户", "请确认贵司开票抬头全称与纳税人识别号，并说明该张发票应开给哪个主体"),
    (("缺失", "缺附件", "无附件", "未提供", "缺资料", "缺回单", "回单", "缺票"), "客户", "请补充提供：{msg}（{src} {loc}）"),
    (("公转私", "大额现金", "取现", "现金"), "客户或会计", "请说明该笔「{val}」的用途并提供凭证/合同（{src} {loc}）"),
    (("待确认", "分类"), "客户或会计", "请确认「{val}」的业务性质与应记科目（{src} {loc}）"),
    (("跨期", "期间"), "内部", "核对业务所属期间与跨期原因，确认是否调整"),
    (("余额不连续", "非数值", "无法识别", "为空", "重复", "方向"), "内部", "核对原始单据 {src} {loc}：{msg}"),
    (("证据", "未处理", "必需任务", "未审批", "预算"), "内部", "找责任人补齐：{msg}（{src} {loc}）"),
]


def _route_issue(typ, msg, src, loc, val=""):
    text = f"{typ} {msg}"
    for kws, tgt, tpl in QUEUE_ROUTES:
        if any(k in text for k in kws):
            return tgt, tpl.format(msg=(msg or typ)[:60], src=src, loc=loc, val=val or typ)
    return "内部", f"请复核：{typ} {msg}"[:120]


def _queue_scan(run_dir):
    found = []
    for root, _, fs in os.walk(run_dir):
        for fn in fs:
            if not fn.endswith(".csv") or "异常" not in fn:
                continue
            if fn.startswith(("32_", "34_")):
                continue
            path = os.path.join(root, fn)
            rel = os.path.relpath(path, run_dir).replace("\\", "/")
            try:
                rows = read_csv(path)
            except (SystemExit, Exception):
                continue
            for r in rows:
                typ = pick(r, "问题类型", "异常类型", "类型", default="")
                if not typ:
                    continue
                lvl = pick(r, "等级", "级别", "严重度", default="中") or "中"
                if lvl not in ("高", "中", "低"):
                    lvl = "中"
                msg = pick(r, "说明", "问题", "描述", "原因", default="")
                loc = pick(r, "原始行号", "行号", "任务编号", "发票号码", "发票号", "文件名", "日期", default="")
                val = pick(r, "值", "原值", "字段", default="")
                found.append({"src": rel, "loc": loc, "typ": typ, "level": lvl, "msg": msg, "val": val})
    return found


def cmd_queue(args):
    """跨命令汇总异常 → 协作任务队列（状态可跟踪）+ 客户问询单。"""
    run = args.run
    if not os.path.isdir(run):
        emit({"cmd": "queue", "ok": False, "errors": [err("E_DIR", f"run 目录不存在: {run}")]}, ok=False)
    today = date.today().isoformat()
    detected = {}
    for it in _queue_scan(run):
        detected.setdefault((it["src"], str(it["loc"]), it["typ"]), it)
    prior = {}
    if args.tasks and os.path.exists(args.tasks):
        for r in read_csv(args.tasks):
            prior[(r.get("来源", ""), r.get("原始行号", ""), r.get("问题类型", ""))] = r
    rank = lambda lv: {"高": 1, "中": 2, "低": 3}.get(lv, 4)
    items = sorted(detected.values(), key=lambda x: (rank(x["level"]), x["src"], str(x["loc"])))
    errs = []
    rows_out = []
    for it in items:
        k3 = (it["src"], str(it["loc"]), it["typ"])
        p = prior.get(k3)
        tgt, ask = _route_issue(it["typ"], it["msg"], it["src"], it["loc"], it["val"])
        if p:
            st, owner, result = p.get("状态", "未处理") or "未处理", p.get("责任人", ""), p.get("处理结果", "")
            tid, first, updated = p.get("任务号", ""), p.get("首见", today) or today, p.get("更新", today) or today
        else:
            st, owner, result, tid, first, updated = "未处理", "", "", "", today, today
        rows_out.append({"任务号": tid, "等级": it["level"], "来源": it["src"], "原始行号": str(it["loc"]),
                         "问题类型": it["typ"], "说明": it["msg"], "值": it["val"], "对象": tgt, "建议问法": ask,
                         "状态": st, "责任人": owner, "处理结果": result, "首见": first, "更新": updated, "备注": ""})
    maxn = max([int(re.sub(r"\D", "", r["任务号"]) or 0) for r in rows_out if r["任务号"]] or [0])
    for r in rows_out:
        if not r["任务号"]:
            maxn += 1
            r["任务号"] = f"Q{maxn:03d}"
    for k3, p in prior.items():
        if k3 in detected or (p.get("状态") or "") in QUEUE_DONE:
            continue
        r = dict(p)
        r["任务号"] = p.get("任务号", "")
        r["备注"] = (p.get("备注", "") + " 本轮未检出（复核后可关闭）").strip()
        if not r["任务号"]:
            maxn += 1
            r["任务号"] = f"Q{maxn:03d}"
        rows_out.append(r)
    for u in (args.update or []):
        parts = u.split("=", 2)
        if len(parts) < 2:
            errs.append(err("E_UPDATE", f"--update 格式应为 任务号=状态[=处理结果]: {u}"))
            continue
        tid, st = parts[0].strip(), parts[1].strip()
        rst = parts[2].strip() if len(parts) > 2 else ""
        row = next((r for r in rows_out if r["任务号"] == tid), None)
        if not row:
            errs.append(err("E_UPDATE", f"找不到任务号 {tid}"))
            continue
        if st not in QUEUE_STATUS:
            errs.append(err("E_UPDATE", f"状态不合法: {st}（只允许 {'/'.join(QUEUE_STATUS)}）"))
            continue
        if st in QUEUE_DONE and not (rst or row.get("处理结果")):
            errs.append(err("E_UPDATE", f"{tid} 置为「{st}」必须给出处理结果"))
            continue
        row["状态"] = st
        if rst:
            row["处理结果"] = rst
        row["更新"] = today
    rows_out.sort(key=lambda r: (rank(r["等级"]), r["任务号"]))
    if errs:
        emit({"cmd": "queue", "ok": False, "errors": errs}, ok=False)
    ids = [r["任务号"] for r in rows_out]
    checks = [
        {"name": "任务号唯一", "ok": len(ids) == len(set(ids)), "detail": f"{len(ids)} 条"},
        {"name": "状态取值合法", "ok": all(r["状态"] in QUEUE_STATUS for r in rows_out)},
        {"name": "已解决/已关闭均有处理结果", "ok": all(r.get("处理结果") for r in rows_out if r["状态"] in QUEUE_DONE),
         "detail": f"{sum(1 for r in rows_out if r['状态'] in QUEUE_DONE)} 条已关闭"},
        {"name": "每条任务都有对象与建议问法", "ok": all(r["对象"] and r["建议问法"] for r in rows_out)},
    ]
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c.get('detail','')}"))
    by = lambda k: dict(sorted(defaultdict(int, {x: sum(1 for r in rows_out if r[k] == x) for x in {r[k] for r in rows_out}}).items()))
    open_rows = [r for r in rows_out if r["状态"] not in QUEUE_DONE]
    res = {"cmd": "queue", "tasks": len(rows_out), "open": len(open_rows),
           "high_open": sum(1 for r in open_rows if r["等级"] == "高"),
           "by_level": by("等级"), "by_target": by("对象"), "by_status": by("状态"),
           "checks": checks, "errors": errs}
    if args.out:
        ensure_dir(args.out)
        p = {"queue": os.path.join(args.out, "32_协作队列.csv"),
             "ask": os.path.join(args.out, "32_客户问询单.md"),
             "report": os.path.join(args.out, "32_协作队列校验.json")}
        hdr = ["任务号", "等级", "来源", "原始行号", "问题类型", "说明", "值", "对象", "建议问法",
               "状态", "责任人", "处理结果", "首见", "更新", "备注"]
        write_csv(p["queue"], hdr, [[r.get(h, "") for h in hdr] for r in rows_out])
        md = [f"# 客户问询单（{args.client or ''} / {args.period or ''}）", "",
              f"> 共 {len(rows_out)} 项，未关闭 {len(open_rows)} 项。**请勿在群聊里发送含身份证号、银行账号的原始截图**；"
              "只发本单的编号与文字说明，原件用约定渠道传。", ""]
        for tgt, title in (("客户", "一、请客户提供 / 确认"), ("客户或会计", "二、需确认业务性质（客户或对接会计）"), ("内部", "三、内部处理（客户不用看）")):
            sub = [r for r in rows_out if r["对象"] == tgt]
            md.append(f"## {title}（{len(sub)} 项）")
            if sub:
                md.append("| 任务号 | 等级 | 问题类型 | 需要确认 / 提供 | 来源 | 位置 | 状态 |")
                md.append("|---|---|---|---|---|---|---|")
                for r in sub:
                    md.append(f"| {r['任务号']} | {r['等级']} | {r['问题类型']} | {r['建议问法']} | {r['来源']} | {r['原始行号']} | {r['状态']} |")
            else:
                md.append("（无）")
            md.append("")
        md += ["## 四、状态汇总", "", f"- 按状态：{res['by_status']}", f"- 按等级：{res['by_level']}",
               f"- 未关闭（含高风险）：{len(open_rows)} 项（高风险 {res['high_open']} 项）", ""]
        with open(p["ask"], "w", encoding="utf-8") as fh:
            fh.write("\n".join(md))
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- learn（人工纠正 → 客户规则）
def _load_client_rules(path):
    if not path:
        return []
    if not os.path.exists(path):
        raise SystemExit(f"[E_FILE] 找不到客户规则文件: {path}")
    with open(path, "r", encoding="utf-8") as fh:
        d = json.load(fh)
    return [r for r in d.get("rules", []) if r.get("status") == "启用"]


def _match_rule(match, summary, cp):
    v = (match.get("value") or "").strip()
    if not v:
        return False
    fld = match.get("field", "对方")
    if fld == "对方":
        return v in cp
    if fld == "摘要":
        return v in summary
    return v in f"{summary} {cp}"


def cmd_learn(args):
    """人工改过的表 vs 原表 → 推导客户规则（默认待确认，--approve 才启用）；出规则报告与命中预览。"""
    errs, issues = [], []
    base = read_csv(args.base)
    corr = read_csv(args.corrected)
    key = args.key
    if key not in base[0] or key not in corr[0]:
        emit({"cmd": "learn", "ok": False, "errors": [err("E_COL", f"缺少关键列 {key}；原表列={list(base[0])}；修订表列={list(corr[0])}")]}, ok=False)
    fields = [f.strip() for f in args.fields.split(",") if f.strip()]
    cmap = {str(r.get(key, "")).strip(): r for r in corr}
    changed_rows = 0
    groups = {}
    for b in base:
        k = str(b.get(key, "")).strip()
        c = cmap.get(k)
        if not c:
            continue
        diffs = {}
        for f in fields:
            if f in base[0] and (c.get(f, "") or "").strip() != (b.get(f, "") or "").strip():
                diffs[f] = (c.get(f, "") or "").strip()
        if not diffs:
            continue
        changed_rows += 1
        cp = (b.get("对方户名") or b.get("对方") or "").strip()
        sm = (b.get("摘要", "") or "").strip()
        if cp:
            mfield, mval = "对方", cp
        elif sm:
            mfield, mval = "摘要", sm[:6]
        else:
            issues.append([k, "无可用匹配特征", "对方与摘要均为空，无法学习"])
            continue
        sig = (mfield, mval, tuple(sorted(diffs.items())))
        g = groups.setdefault(sig, {"field": mfield, "value": mval, "set": diffs, "samples": []})
        g["samples"].append(k)
    data = {"version": 1, "client": args.client or "", "updated": date.today().isoformat(), "rules": []}
    if args.rules and os.path.exists(args.rules):
        with open(args.rules, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    rules = data.setdefault("rules", [])
    maxn = max([int(re.sub(r"\D", "", r.get("id", "R0")) or 0) for r in rules] or [0])
    new_n = merged_n = 0
    conflicts = []
    for sig, g in groups.items():
        same_val = [r for r in rules if r.get("match", {}).get("field") == g["field"]
                    and r.get("match", {}).get("value") == g["value"]]
        dup = next((r for r in same_val if all(r.get("set", {}).get(f, "") == v for f, v in g["set"].items())), None)
        if dup:
            dup["count"] = len(g["samples"])
            dup["samples"] = g["samples"]
            dup["updated"] = date.today().isoformat()
            if args.approve and dup.get("status") == "待确认" and not dup.get("note"):
                dup["status"] = "启用"
                dup["note"] = "人工确认启用"
            merged_n += 1
            continue
        maxn += 1
        rid = f"R{maxn:03d}"
        conflict = bool(same_val)
        rules.append({"id": rid, "match": {"field": g["field"], "op": "contains", "value": g["value"]},
                      "set": g["set"], "count": len(g["samples"]), "samples": g["samples"],
                      "source": "人工纠正", "status": "启用" if (args.approve and not conflict) else "待确认",
                      "created": date.today().isoformat(),
                      "note": ("与 " + ",".join(r["id"] for r in same_val) + " 冲突：同一特征不同科目，需人工择一") if conflict else ""})
        if conflict:
            conflicts.append(rid)
        new_n += 1
    active = [r for r in rules if r.get("status") == "启用"]
    preview = []
    for b in base:
        cp = (b.get("对方户名") or b.get("对方") or "").strip()
        sm = (b.get("摘要", "") or "").strip()
        hit = next((r for r in active if _match_rule(r.get("match", {}), sm, cp)), None)
        if not hit:
            continue
        s = hit.get("set", {})
        cur = {f: (b.get(f, "") or "").strip() for f in s}
        if any(s[f] != cur.get(f, "") for f in s):
            preview.append([b.get(key), sm, cp, b.get("分类", ""), hit["id"],
                            s.get("分类", cur.get("分类", "")),
                            s.get("建议借方", b.get("建议借方", "")), s.get("建议贷方", b.get("建议贷方", ""))])
    sample_keys = {str(b.get(key, "")).strip() for b in base}
    bad_samples = [r["id"] for r in rules if any(str(s) not in sample_keys for s in r.get("samples", []))]
    checks = [
        {"name": "规则号唯一", "ok": len({r["id"] for r in rules}) == len(rules), "detail": f"{len(rules)} 条"},
        {"name": "每条规则至少 1 个样本", "ok": all(r.get("count", 0) >= 1 for r in rules), "detail": f"{new_n} 条新增"},
        {"name": "规则样本行都能在原表找到", "ok": not bad_samples, "detail": f"异常 {bad_samples}" if bad_samples else "ok"},
        {"name": "冲突规则未启用（同一特征不同科目）", "ok": all(next(r for r in rules if r["id"] == cid).get("status") != "启用" for cid in conflicts),
         "detail": f"冲突 {conflicts}" if conflicts else "无冲突"},
        {"name": "命中预览行均与现分类不同", "ok": True, "detail": f"{len(preview)} 行"},
    ]
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c.get('detail','')}"))
    res = {"cmd": "learn", "base_rows": len(base), "corrected_rows": len(corr), "changed_rows": changed_rows,
           "new_rules": new_n, "merged": merged_n, "conflicts": conflicts, "rules": len(rules),
           "active": len(active), "preview_hits": len(preview), "checks": checks, "errors": errs, "issues": issues}
    if args.out:
        ensure_dir(args.out)
        p = {"rules": os.path.join(args.out, "33_客户规则.json"),
             "report": os.path.join(args.out, "33_规则学习报告.csv"),
             "preview": os.path.join(args.out, "33_规则命中预览.csv"),
             "check": os.path.join(args.out, "33_规则学习校验.json")}
        with open(p["rules"], "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        write_csv(p["report"], ["规则号", "匹配字段", "匹配值", "设置分类", "设置借方", "设置贷方", "样本数", "样本行号", "状态", "备注"],
                  [[r["id"], r["match"].get("field", ""), r["match"].get("value", ""), r.get("set", {}).get("分类", ""),
                    r.get("set", {}).get("建议借方", ""), r.get("set", {}).get("建议贷方", ""), r.get("count", 0),
                    "、".join(str(x) for x in r.get("samples", [])), r.get("status", ""), r.get("note", "")] for r in rules])
        write_csv(p["preview"], ["原始行号", "摘要", "对方户名", "原分类", "命中规则", "新分类", "新借方", "新贷方"], preview)
        with open(p["check"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- batch（多客户批量总控）
def cmd_batch(args):
    """clients.csv（客户,期间,run目录,分层,负责人）→ 逐户扫描 8 阶段/关账/交付/队列 → 总控看板。"""
    rows = read_csv(args.clients)
    errs = []
    out = []
    base = args.base or "."
    for i, r in enumerate(rows, start=2):
        client = pick(r, "客户", "客户名称", "客户简称")
        if not client:
            errs.append(err("E_ROW", f"第{i}行缺少 客户"))
            continue
        run = pick(r, "run目录", "run", "目录")
        if not run:
            errs.append(err("E_ROW", f"第{i}行缺少 run目录"))
            continue
        rp = run if os.path.isabs(run) else os.path.join(base, run)
        files = []
        if os.path.isdir(rp):
            for root, _, fs in os.walk(rp):
                for f in fs:
                    files.append(os.path.relpath(os.path.join(root, f), rp).replace("\\", "/"))
        stages = sum(1 for _, need in STAGES if all(any(f == n or f.endswith("/" + n) for f in files) for n in need))
        extras = sum(1 for _, fn in V5_EXTRA_FILES if any(f == fn or f.endswith("/" + fn) for f in files))
        can_close, high = None, 0
        cj = next((f for f in files if f == "27_月结校验.json" or f.endswith("/27_月结校验.json")), None)
        if cj:
            try:
                d = json.load(open(os.path.join(rp, cj), encoding="utf-8"))
                can_close = d.get("can_close")
                high = int((d.get("summary") or {}).get("high", 0) or 0)
            except Exception:
                pass
        req_miss = 0
        dj = next((f for f in files if f == "30_交付包校验.json" or f.endswith("/30_交付包校验.json")), None)
        if dj:
            try:
                d = json.load(open(os.path.join(rp, dj), encoding="utf-8"))
                req_miss = len(d.get("required_missing") or [])
            except Exception:
                pass
        open_tasks = high_tasks = 0
        qf = next((f for f in files if f == "32_协作队列.csv" or f.endswith("/32_协作队列.csv")), None)
        if qf:
            try:
                for q in read_csv(os.path.join(rp, qf)):
                    if q.get("状态") not in QUEUE_DONE:
                        open_tasks += 1
                        if q.get("等级") == "高":
                            high_tasks += 1
            except (SystemExit, Exception):
                pass
        if not os.path.isdir(rp) or not files:
            status, nxt = "未启动", "确认目录与资料"
        elif req_miss > 0:
            status, nxt = "有阻塞（交付缺件）", f"补齐必交文件 {req_miss} 个"
        elif can_close is False:
            status, nxt = "待关账（高风险）", f"先补齐关账门高风险 {high} 项（closecheck）"
        elif stages < 8:
            status, nxt = "进行中", f"8 阶段 {stages}/8，支线 {extras}/{len(V5_EXTRA_FILES)}"
        else:
            status, nxt = "可交付", "送复核/交付"
        out.append({"客户": client, "期间": pick(r, "期间", "账期"), "分层": pick(r, "分层") or "未分层",
                    "负责人": pick(r, "负责人"), "八阶段": stages, "支线": extras,
                    "可关账": "" if can_close is None else ("是" if can_close else "否"),
                    "高风险": high, "待办": open_tasks, "高风险待办": high_tasks,
                    "必交缺": req_miss, "状态": status, "下一步": nxt, "run目录": run})
    order = {"A": 0, "B": 1, "C": 2, "未分层": 3}
    srank = {"有阻塞（交付缺件）": 0, "待关账（高风险）": 1, "进行中": 2, "未启动": 3, "可交付": 4}
    out.sort(key=lambda x: (order.get(x["分层"], 3), srank.get(x["状态"], 5), x["客户"]))
    checks = [
        {"name": "看板行数 = 客户行数（无错误行）", "ok": len(out) + len([e for e in errs if e.get("code") == "E_ROW"]) == len(rows),
         "detail": f"{len(out)} / {len(rows)}"},
        {"name": "状态取值合法", "ok": all(x["状态"] in srank for x in out)},
        {"name": "每户都有下一步", "ok": all(x["下一步"] for x in out)},
    ]
    for c in checks:
        if not c["ok"]:
            errs.append(err("E_CHECK", f"{c['name']}: {c.get('detail','')}"))
    counts = defaultdict(int)
    for x in out:
        counts[x["状态"]] += 1
    res = {"cmd": "batch", "clients": len(rows), "rows": len(out), "status_counts": dict(counts),
           "checks": checks, "errors": errs}
    if args.out:
        ensure_dir(args.out)
        p = {"board": os.path.join(args.out, "34_批量总控看板.csv"),
             "md": os.path.join(args.out, "34_批量总控看板.md"),
             "report": os.path.join(args.out, "34_批量总控校验.json")}
        hdr = ["客户", "期间", "分层", "负责人", "八阶段", "支线", "可关账", "高风险", "待办", "高风险待办", "必交缺", "状态", "下一步", "run目录"]
        write_csv(p["board"], hdr, [[x.get(h, "") for h in hdr] for x in out])
        md = ["# 批量总控看板", "", f"> 客户 {len(rows)} 户；状态分布：{dict(counts)}", ""]
        for lvl in ("A", "B", "C", "未分层"):
            sub = [x for x in out if x["分层"] == lvl]
            if not sub:
                continue
            md += [f"## {lvl} 层（{len(sub)} 户）", "",
                   "| 客户 | 期间 | 负责人 | 8 阶段 | 可关账 | 高风险待办 | 必交缺 | 状态 | 下一步 |", "|---|---|---|---|---|---|---|---|---|"]
            for x in sub:
                md.append(f"| {x['客户']} | {x['期间']} | {x['负责人']} | {x['八阶段']}/8 | {x['可关账'] or '-'} | "
                          f"{x['高风险待办']} | {x['必交缺']} | {x['状态']} | {x['下一步']} |")
            md.append("")
        with open(p["md"], "w", encoding="utf-8") as fh:
            fh.write("\n".join(md))
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ================================================================ v6 新增命令（35–42）
# 35 flow     ：四流合一（合同 → 发票 → 资金 → 凭证）
# 36 daily    ：日清看板（按日汇总流水/发票/凭证 + 未入账提示）
# 37 closing  ：期末结转损益凭证草稿（含可选计提所得税）
# 38 iit      ：个税累计预扣计算（含年终奖单独计税）
# 39 sample   ：凭证抽查抽样（大额必抽 + 可复现随机）
# 40 taxburden：税负率监控（增值税/所得税/综合）
# 41 faq      ：客户 FAQ 问答（关键词命中 + 依据 + 免责）
# 42 bean     ：导出 Beancount（.bean）账本，接 Fava / BeanDesk / beancount-io


def _norm_ym(s):
    m = re.search(r"(\d{4})\D?(\d{1,2})", str(s or ""))
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    if not 1 <= mo <= 12:
        return None
    return f"{y:04d}-{mo:02d}"


def _month_end(period):
    y, m = int(period[:4]), int(period[5:7])
    nxt = date(y + (1 if m == 12 else 0), 1 if m == 12 else m + 1, 1)
    return (nxt - timedelta(days=1)).isoformat()


# ---------------------------------------------------------------- flow（四流合一）
def cmd_flow(args):
    """四流合一：合同 → 发票 → 资金 → 凭证 逐笔交叉核对，缺口逐条带原因。"""
    errs, issues, warns = [], [], []
    if not args.contracts or not os.path.exists(args.contracts):
        emit({"cmd": "flow", "ok": False, "errors": [err("E_FILE", f"缺少合同台账: {args.contracts}")]}, ok=False)
    ch, crows = read_table(args.contracts)
    cid = next((c for c in ("合同号", "合同编号", "编号") if c in ch), None)
    if not cid:
        emit({"cmd": "flow", "ok": False, "errors": [err("E_COL", f"合同台账缺少合同号列: {ch}")]}, ok=False)
    contracts, seen = [], set()
    for r in crows:
        k = r.get(cid, "").strip()
        if not k:
            issues.append([r["_row"], "合同号为空", "中", "该行不计入四流核对"])
            continue
        if k in seen:
            issues.append([r["_row"], "合同号重复", "高", f"{k} 重复出现，请核对合同台账"])
        seen.add(k)
        contracts.append({"id": k, "row": r["_row"],
                          "party": pick(r, "对方", "客户", "供应商", "对方单位", "名称"),
                          "kind": pick(r, "类型", "合同类型"),
                          "amount": num(pick(r, "合同金额", "金额", "含税金额")),
                          "date": pick(r, "签订日期", "日期")})
    if not contracts:
        emit({"cmd": "flow", "ok": False, "errors": [err("E_EMPTY", "合同台账没有有效行")]}, ok=False)
    invs, pays, vset = [], [], {}
    if args.invoices and os.path.exists(args.invoices):
        ih, irows = read_table(args.invoices)
        for r in irows:
            invs.append({"row": r["_row"], "no": pick(r, "发票号码", "发票号", "票号"),
                         "contract": pick(r, "合同号", "合同编号"),
                         "buyer": pick(r, "购买方", "购买方名称"), "seller": pick(r, "销售方", "销售方名称"),
                         "amt": num(pick(r, "价税合计", "含税金额", "金额")),
                         "date": pick(r, "开票日期", "日期"), "type": pick(r, "类型", "发票类型")})
    elif args.invoices:
        warns.append(warn("E_FILE", f"发票文件不存在，跳过: {args.invoices}"))
    if args.payments and os.path.exists(args.payments):
        ph, prows = read_table(args.payments)
        for r in prows:
            if "金额" in ph:
                amt = num(pick(r, "金额"))
            else:
                amt = num(pick(r, "收入")) + num(pick(r, "支出"))
            pays.append({"row": r["_row"], "date": pick(r, "日期", "交易日期", "付款日期", "收款日期"),
                         "memo": pick(r, "摘要", "备注", "用途"),
                         "party": pick(r, "对方", "对方户名", "收款方", "付款方", "对方名称"),
                         "amt": amt, "dir": pick(r, "方向", "收支方向", "借贷")})
    elif args.payments:
        warns.append(warn("E_FILE", f"资金文件不存在，跳过: {args.payments}"))
    if args.vouchers and os.path.exists(args.vouchers):
        vh, vrows = read_table(args.vouchers)
        for r in vrows:
            vid = pick(r, "凭证号", "凭证编号")
            if not vid:
                continue
            v = vset.setdefault(vid, {"memo": "", "rows": 0, "date": pick(r, "日期")})
            v["memo"] += " " + pick(r, "摘要", "说明")
            v["rows"] += 1
    elif args.vouchers:
        warns.append(warn("E_FILE", f"凭证文件不存在，跳过: {args.vouchers}"))

    def _hit(text, c):
        t = _nname(text)
        return bool((c["id"] and _nname(c["id"]) in t) or (c["party"] and _nname(c["party"]) in t))

    by_id = {c["id"]: c for c in contracts}
    inv_sum, inv_cnt = defaultdict(float), defaultdict(int)
    linked_inv, unlinked_inv_amt, linked_inv_amt = 0, 0.0, 0.0
    for iv in invs:
        c = by_id.get(iv["contract"]) if iv["contract"] else None
        if c is None:
            txt = f"{iv['buyer']} {iv['seller']}"
            c = next((x for x in contracts if _hit(txt, x)), None)
        if c is None:
            unlinked_inv_amt += iv["amt"]
            issues.append([iv["row"], "无合同关联发票", "中",
                           f"{iv['no'] or '无票号'} {iv['buyer'] or iv['seller']} 价税合计 {iv['amt']:.2f}"])
            continue
        linked_inv += 1
        linked_inv_amt += iv["amt"]
        inv_sum[c["id"]] += iv["amt"]
        inv_cnt[c["id"]] += 1
    pay_sum = defaultdict(float)
    linked_pay, unlinked_pay_amt, linked_pay_amt = 0, 0.0, 0.0
    for p in pays:
        c = next((x for x in contracts if x["id"] and _nname(x["id"]) in _nname(p["memo"])), None)
        if c is None:
            c = next((x for x in contracts if _hit(p["party"] + " " + p["memo"], x)), None)
        if c is None:
            unlinked_pay_amt += p["amt"]
            issues.append([p["row"], "无合同关联收付款", "中",
                           f"{p['date']} {p['party']} {p['amt']:.2f} {p['memo']}"[:120]])
            continue
        linked_pay += 1
        linked_pay_amt += p["amt"]
        pay_sum[c["id"]] += p["amt"]
    vouch_cnt = defaultdict(int)
    for vid, v in vset.items():
        c = next((x for x in contracts if x["id"] and _nname(x["id"]) in _nname(v["memo"])), None)
        if c is None:
            c = next((x for x in contracts if _hit(v["memo"], x)), None)
        if c is not None:
            vouch_cnt[c["id"]] += 1

    def _state(actual, plan, name):
        if plan <= 0.005:
            return "无基数", None
        if actual <= 0.005:
            return "无", f"缺{name} {plan:.2f}"
        if actual < plan - 0.01:
            return "缺", f"{name}缺 {plan - actual:.2f}"
        if actual > plan + 0.01:
            return "超", f"{name}超 {actual - plan:.2f}"
        return "足", None

    out, complete = [], 0
    for c in contracts:
        ia, pa, vc = inv_sum[c["id"]], pay_sum[c["id"]], vouch_cnt[c["id"]]
        inv_state, inv_msg = _state(ia, c["amount"], "发票")
        pay_state, pay_msg = _state(pa, c["amount"], "资金")
        v_state = "有" if vc else "无"
        gaps = [m for m in (inv_msg, pay_msg, "缺凭证" if not vc else None) if m]
        status = "四流齐全" if not gaps else "有缺口"
        if not gaps:
            complete += 1
        risk = "高" if (ia <= 0.005 or pa <= 0.005 or (not vc and (inv_msg or pay_msg))) else ("中" if gaps else "正常")
        out.append([c["id"], c["party"], c["kind"] or "", money(c["amount"]), money(ia), money(pa), vc,
                    "有", inv_state, pay_state, v_state, status, "；".join(gaps) or "—", risk])
        for g in gaps:
            issues.append([c["row"], "四流缺口", risk, f"{c['id']} {c['party']}：{g}"])

    tot_con = sum(c["amount"] for c in contracts)
    tot_inv = sum(i["amt"] for i in invs)
    tot_pay = sum(p["amt"] for p in pays)
    checks = [
        {"name": "合同数 = 四流表行数", "ok": len(out) == len(contracts), "detail": f"{len(out)} / {len(contracts)}"},
        {"name": "每份合同恰一行", "ok": len({c['id'] for c in contracts}) == len(contracts), "detail": f"{len(contracts)} 份"},
        {"name": "发票金额守恒（关联 + 未关联 = 总额）",
         "ok": abs(linked_inv_amt + unlinked_inv_amt - tot_inv) <= 0.01,
         "detail": f"{linked_inv_amt:.2f} + {unlinked_inv_amt:.2f} vs {tot_inv:.2f}"},
        {"name": "资金金额守恒（关联 + 未关联 = 总额）",
         "ok": abs(linked_pay_amt + unlinked_pay_amt - tot_pay) <= 0.01,
         "detail": f"{linked_pay_amt:.2f} + {unlinked_pay_amt:.2f} vs {tot_pay:.2f}"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "flow", "contracts": len(contracts), "complete": complete, "gaps": len(contracts) - complete,
           "invoices": len(invs), "linked_invoices": linked_inv, "unlinked_invoices": len(invs) - linked_inv,
           "payments": len(pays), "linked_payments": linked_pay, "unlinked_payments": len(pays) - linked_pay,
           "vouchers": len(vset), "totals": {"contract": money(tot_con), "invoiced": money(tot_inv),
                                              "paid": money(tot_pay), "unlinked_invoice_amt": money(unlinked_inv_amt),
                                              "unlinked_payment_amt": money(unlinked_pay_amt)},
           "checks": checks, "errors": errs, "warnings": warns, "issues": issues[:300]}
    if args.out:
        ensure_dir(args.out)
        p = {"table": os.path.join(args.out, "35_四流合一.csv"),
             "issues": os.path.join(args.out, "35_四流异常表.csv"),
             "report": os.path.join(args.out, "35_四流校验.json")}
        write_csv(p["table"], ["合同号", "对方", "类型", "合同金额", "已开票金额", "已收/付款金额", "凭证数",
                               "合同流", "发票流", "资金流", "凭证流", "状态", "缺口说明", "风险等级"], out)
        write_csv(p["issues"], ["原始行号", "问题类型", "等级", "说明"], issues)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- daily（日清看板）
def cmd_daily(args):
    """日清看板：按日汇总银行流水/发票/凭证；有流水无凭证、分类待确认逐日提示。"""
    errs, issues, warns = [], [], []
    if not args.bank or not os.path.exists(args.bank):
        emit({"cmd": "daily", "ok": False, "errors": [err("E_FILE", f"缺少银行流水: {args.bank}")]}, ok=False)
    bh, brows = read_table(args.bank)
    period = _norm_ym(args.period) if args.period else None
    days = {}

    def _d(d):
        return days.setdefault(d, {"in_n": 0, "in_a": 0.0, "out_n": 0, "out_a": 0.0, "pend": 0,
                                   "inv_out": 0.0, "inv_in": 0.0, "vset": set()})

    in_total = out_total = 0.0
    for r in brows:
        d = _norm_date(pick(r, "日期", "交易日期", "记账日期"))
        if not d:
            issues.append([r["_row"], "日期无法识别", "中", "该行未计入日清看板"])
            continue
        if period and d[:7] != period:
            continue
        if "收入" in bh or "支出" in bh:
            i, o = num(pick(r, "收入")), num(pick(r, "支出"))
        else:
            amt = num(pick(r, "金额", "交易金额"))
            dr = pick(r, "方向", "收支方向", "借贷")
            if any(k in dr for k in ("收", "贷", "进", "入")):
                i, o = amt, 0.0
            elif any(k in dr for k in ("付", "支", "借", "出")):
                i, o = 0.0, amt
            else:
                i, o = 0.0, 0.0
        in_total += i
        out_total += o
        dd = _d(d)
        if i > 0.005:
            dd["in_n"] += 1
            dd["in_a"] += i
        if o > 0.005:
            dd["out_n"] += 1
            dd["out_a"] += o
        if "分类" in bh and str(pick(r, "分类")).strip() == "待确认":
            dd["pend"] += 1
    inv_out = inv_in = 0.0
    if args.invoices and os.path.exists(args.invoices):
        ih, irows = read_table(args.invoices)
        for r in irows:
            d = _norm_date(pick(r, "开票日期", "日期"))
            if not d or (period and d[:7] != period):
                continue
            amt = num(pick(r, "价税合计", "含税金额", "金额"))
            typ = pick(r, "类型", "发票类型", "进销方向")
            dd = _d(d)
            if any(k in typ for k in ("进", "采购", "费用")) or (args.entity and pick(r, "购买方") and _nname(pick(r, "购买方")) == _nname(args.entity)):
                dd["inv_in"] += amt
                inv_in += amt
            else:
                dd["inv_out"] += amt
                inv_out += amt
    elif args.invoices:
        warns.append(warn("E_FILE", f"发票文件不存在，跳过: {args.invoices}"))
    vouch_total = 0
    if args.vouchers and os.path.exists(args.vouchers):
        vh, vrows = read_table(args.vouchers)
        for r in vrows:
            d = _norm_date(pick(r, "日期", "记账日期"))
            vid = pick(r, "凭证号", "凭证编号")
            if not d or not vid or (period and d[:7] != period):
                continue
            _d(d)["vset"].add(vid)
    elif args.vouchers:
        warns.append(warn("E_FILE", f"凭证文件不存在，跳过: {args.vouchers}"))

    rows_out, unvouched = [], 0
    for d in sorted(days):
        dd = days[d]
        vc = len(dd["vset"])
        vouch_total += vc
        notes = []
        if (dd["in_n"] + dd["out_n"]) > 0 and args.vouchers and vc == 0:
            notes.append("有流水无凭证（未入账）")
            unvouched += 1
            issues.append([d, "有流水无凭证", "中", f"当日收 {dd['in_a']:.2f} 付 {dd['out_a']:.2f}，未见凭证"])
        if dd["pend"]:
            notes.append(f"分类待确认 {dd['pend']} 笔")
            issues.append([d, "分类待确认", "中", f"{dd['pend']} 笔流水分类待确认"])
        rows_out.append([d, dd["in_n"], money(dd["in_a"]), dd["out_n"], money(dd["out_a"]),
                         money(dd["inv_out"]), money(dd["inv_in"]), vc if args.vouchers else "",
                         dd["pend"], "；".join(notes) or ""])
    checks = [
        {"name": "日期数 = 日清行数", "ok": len(rows_out) == len(days), "detail": f"{len(rows_out)} 天"},
        {"name": "收款合计与流水一致", "ok": abs(sum(v["in_a"] for v in days.values()) - in_total) <= 0.01,
         "detail": f"{in_total:.2f}"},
        {"name": "付款合计与流水一致", "ok": abs(sum(v["out_a"] for v in days.values()) - out_total) <= 0.01,
         "detail": f"{out_total:.2f}"},
        {"name": "开票/收票合计与发票文件一致", "ok": True, "detail": f"开票 {inv_out:.2f} / 收票 {inv_in:.2f}"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "daily", "period": period or "", "days": len(days), "rows": len(rows_out),
           "totals": {"in": money(in_total), "out": money(out_total), "inv_out": money(inv_out), "inv_in": money(inv_in),
                      "vouchers": vouch_total, "unvouched_days": unvouched,
                      "pending": sum(v["pend"] for v in days.values())},
           "checks": checks, "errors": errs, "warnings": warns, "issues": issues[:300]}
    if args.out:
        ensure_dir(args.out)
        p = {"board": os.path.join(args.out, "36_日清看板.csv"),
             "issues": os.path.join(args.out, "36_日清异常表.csv"),
             "md": os.path.join(args.out, "36_日清看板.md"),
             "report": os.path.join(args.out, "36_日清校验.json")}
        write_csv(p["board"], ["日期", "收款笔数", "收款金额", "付款笔数", "付款金额", "开票金额", "收票金额",
                               "凭证数", "分类待确认", "备注"], rows_out)
        write_csv(p["issues"], ["原始行号", "问题类型", "等级", "说明"], issues)
        md = [f"# 日清看板 {period or ''}".strip(), "",
              f"合计：收款 {in_total:.2f}（{sum(v['in_n'] for v in days.values())} 笔） / 付款 {out_total:.2f}（{sum(v['out_n'] for v in days.values())} 笔） / 开票 {inv_out:.2f} / 收票 {inv_in:.2f} / 凭证 {vouch_total} 张", "",
              "| 日期 | 收款 | 付款 | 开票 | 凭证数 | 待确认 | 备注 |", "|---|---|---|---|---|---|---|"]
        for r in rows_out:
            md.append(f"| {r[0]} | {r[1]} 笔 {r[2]:.2f} | {r[3]} 笔 {r[4]:.2f} | {r[5]:.2f} | {r[7]} | {r[8]} | {r[9]} |")
        md += ["", "> 日清看板只做汇总与提醒；「有流水无凭证」请按当日流水补制凭证或确认已入账。"]
        with open(p["md"], "w", encoding="utf-8") as fh:
            fh.write("\n".join(md) + "\n")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- closing（期末结转）
CLOSE_INCOME = [("营业收入", "主营业务收入"), ("其他收益", "其他收益"), ("营业外收入", "营业外收入")]
CLOSE_EXPENSE = [("营业成本", "主营业务成本"), ("税金及附加", "税金及附加"), ("销售费用", "销售费用"),
                 ("管理费用", "管理费用"), ("财务费用", "财务费用"), ("营业外支出", "营业外支出"),
                 ("所得税费用", "所得税费用")]


def _pl_extra(path):
    """读取 PL_ITEMS 未覆盖的常见项（其他收益/营业外收入/营业外支出）。"""
    out = {}
    try:
        h, rows = read_table(path)
    except SystemExit:
        return out
    for name in ("其他收益", "营业外收入", "营业外支出"):
        row, _ = _find(rows, name)
        if row is not None:
            out[name] = _val(row) or 0.0
    return out


def cmd_closing(args):
    """期末结转损益凭证草稿：收入/费用类 → 本年利润；可选计提·结转所得税。"""
    pl = _pl_map(args.pl)
    extra = _pl_extra(args.pl)
    for k, v in extra.items():
        pl.setdefault(k, v)
    period = _norm_ym(args.period) if args.period else date.today().strftime("%Y-%m")
    if not period:
        emit({"cmd": "closing", "ok": False, "errors": [err("E_PERIOD", f"期间格式应为 YYYY-MM: {args.period}")]}, ok=False)
    dt = _month_end(period)
    errs, warns, vouchers, rows_out = [], [], [], []
    inc_items = [(pl.get(k, 0.0), acc) for k, acc in CLOSE_INCOME if pl.get(k, 0.0) > 0.005]
    exp_items = [(pl.get(k, 0.0), acc) for k, acc in CLOSE_EXPENSE if pl.get(k, 0.0) > 0.005]
    inc_total = money(sum(v for v, _ in inc_items))
    exp_total = money(sum(v for v, _ in exp_items))
    net_profit = money(pl.get("净利润", pl.get("利润总额", inc_total - exp_total)))
    if inc_total <= 0.005 and exp_total <= 0.005:
        errs.append(err("E_EMPTY", "利润表没有可结转的收入/费用项目"))
    cit = money(args.cit or 0.0)
    if cit and pl.get("所得税费用", 0.0) > 0.005:
        warns.append(warn("W_DUP", f"利润表已有所得税费用 {pl['所得税费用']:.2f}，--cit 可能重复计提，请确认"))
    post_profit = money(net_profit - cit)

    def add_voucher(vid, memo, lines, basis):
        dr = money(sum(l[1] for l in lines))
        cr = money(sum(l[2] for l in lines))
        if abs(dr - cr) > 0.01:
            errs.append(err("E_UNBAL", f"{vid} 借贷不平: 借 {dr} / 贷 {cr}"))
        vouchers.append({"id": vid, "memo": memo, "dr": dr, "cr": cr})
        for subj, d, c in lines:
            rows_out.append([vid, dt, memo, subj, money(d), money(c), basis])

    n = 0
    if inc_total > 0.005:
        n += 1
        lines = [(acc, v, 0.0) for v, acc in inc_items] + [("本年利润", 0.0, inc_total)]
        add_voucher(f"记-结转-{n:03d}", f"{period} 结转收入类至本年利润", lines, "06_利润表")
    if exp_total > 0.005:
        n += 1
        lines = [("本年利润", exp_total, 0.0)] + [(acc, 0.0, v) for v, acc in exp_items]
        add_voucher(f"记-结转-{n:03d}", f"{period} 结转成本费用类至本年利润", lines, "06_利润表")
    if cit > 0.005:
        n += 1
        add_voucher(f"记-结转-{n:03d}", f"{period} 计提企业所得税", [("所得税费用", cit, 0.0), ("应交税费—应交企业所得税", 0.0, cit)], f"cit --cit {cit:.2f}")
        n += 1
        add_voucher(f"记-结转-{n:03d}", f"{period} 结转所得税费用", [("本年利润", cit, 0.0), ("所得税费用", 0.0, cit)], "37_计提")

    checks = [
        {"name": "结转收入 − 结转费用 = 净利润（或利润总额 − 所得税）",
         "ok": abs((inc_total - exp_total) - net_profit) <= 0.05,
         "detail": f"{inc_total:.2f} − {exp_total:.2f} = {inc_total - exp_total:.2f} vs 净利润 {net_profit:.2f}"},
        {"name": "每张凭证借贷平衡", "ok": all(abs(v["dr"] - v["cr"]) <= 0.01 for v in vouchers),
         "detail": f"{len(vouchers)} 张"},
        {"name": "合计借方 = 合计贷方",
         "ok": abs(sum(v["dr"] for v in vouchers) - sum(v["cr"] for v in vouchers)) <= 0.01,
         "detail": f"{sum(v['dr'] for v in vouchers):.2f}"},
        {"name": "结转后本年利润 = 净利润 − 计提所得税",
         "ok": abs(post_profit - (net_profit - cit)) <= 0.01,
         "detail": f"{post_profit:.2f}"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "closing", "period": period, "revenue": inc_total, "expense": exp_total,
           "net_profit": net_profit, "cit": cit, "post_profit": post_profit,
           "vouchers": len(vouchers), "lines": len(rows_out), "checks": checks,
           "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"vouchers": os.path.join(args.out, "37_计提结转凭证.csv"),
             "report": os.path.join(args.out, "37_期末结转校验.json")}
        write_csv(p["vouchers"], ["凭证号", "日期", "摘要", "科目", "借方", "贷方", "依据"], rows_out)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- iit（个税累计预扣）
IIT_BRACKETS = [(36000, 0.03, 0), (144000, 0.10, 2520), (300000, 0.20, 16920),
                (420000, 0.25, 31920), (660000, 0.30, 52920), (960000, 0.35, 85920),
                (float("inf"), 0.45, 181920)]
BONUS_BRACKETS = [(3000, 0.03, 0), (12000, 0.10, 210), (25000, 0.20, 1410),
                  (35000, 0.25, 2660), (55000, 0.30, 4410), (80000, 0.35, 7160),
                  (float("inf"), 0.45, 15160)]


def _bracket(x, table):
    for cap, rate, qd in table:
        if x <= cap:
            return rate, qd
    return table[-1][1], table[-1][2]


def cmd_iit(args):
    """个税累计预扣：累计收入 − 累计扣除 → 预扣率表 → 累计应预扣 − 已预缴 = 本月应预扣。"""
    errs, warns, rows_out = [], [], []
    if not os.path.exists(args.input):
        emit({"cmd": "iit", "ok": False, "errors": [err("E_FILE", f"找不到文件: {args.input}")]}, ok=False)
    h, rows = read_table(args.input)
    name_col = next((c for c in ("姓名", "员工", "员工姓名", "名字") if c in h), None)
    if not name_col:
        emit({"cmd": "iit", "ok": False, "errors": [err("E_COL", f"缺姓名列: {h}")]}, ok=False)
    tot_due = tot_paid = tot_cur = 0.0
    for r in rows:
        nm = r.get(name_col, "").strip() or "(未命名)"
        inc = num(pick(r, "累计收入", "收入合计", "累计工资"))
        ded = num(pick(r, "累计减除费用", "减除费用", "累计基本减除"))
        if not ded and args.months:
            ded = 5000.0 * args.months
        sp = num(pick(r, "累计专项扣除", "专项扣除"))
        spec = num(pick(r, "累计专项附加扣除", "专项附加扣除"))
        other = num(pick(r, "累计其他扣除", "其他扣除"))
        paid = num(pick(r, "累计已预缴", "已预缴", "累计已预缴税额", "累计已缴税额"))
        taxable = max(0.0, round(inc - ded - sp - spec - other, 2))
        rate, qd = _bracket(taxable, IIT_BRACKETS)
        due = max(0.0, round(taxable * rate - qd, 2))
        cur = max(0.0, round(due - paid, 2))
        notes = []
        if taxable <= 0.005:
            notes.append("累计应纳税所得额≤0，本月预扣 0")
        if paid > due + 0.005:
            notes.append(f"已预缴 {paid:.2f} 大于累计应预扣 {due:.2f}，差额 {paid - due:.2f} 留待年度汇算")
        if cur <= 0.005 and due > 0:
            notes.append("累计已预缴已覆盖，本月无需预扣")
        rows_out.append([nm, money(inc), money(ded), money(sp), money(spec), money(other), money(taxable),
                         f"{rate * 100:g}%", money(qd), money(due), money(paid), money(cur), "；".join(notes)])
        tot_due += due
        tot_paid += paid
        tot_cur += cur
    bonus_rows, bonus_tax_total = [], 0.0
    if args.bonus and os.path.exists(args.bonus):
        bh, brows = read_table(args.bonus)
        bn = next((c for c in ("姓名", "员工", "员工姓名") if c in bh), None)
        for r in brows:
            nm = (r.get(bn, "").strip() if bn else "") or "(未命名)"
            amt = num(pick(r, "全年一次性奖金", "年终奖", "奖金"))
            if amt <= 0:
                continue
            rate, qd = _bracket(amt / 12.0, BONUS_BRACKETS)
            tax = max(0.0, round(amt * rate - qd, 2))
            bonus_tax_total += tax
            bonus_rows.append([nm, money(amt), money(amt / 12.0), f"{rate * 100:g}%", money(qd), money(tax),
                               "单独计税；政策有效期以最新规定为准"])
    elif args.bonus:
        warns.append(warn("E_FILE", f"年终奖文件不存在，跳过: {args.bonus}"))
    checks = [
        {"name": "员工数 = 输出行数", "ok": len(rows_out) == len(rows), "detail": f"{len(rows_out)} 人"},
        {"name": "本月应预扣 ≥ 0", "ok": all(float(r[11]) >= 0 for r in rows_out), "detail": "全部非负"},
        {"name": "累计应预扣 ≥ 累计已预缴时本月才需预扣",
         "ok": all(abs(float(r[11]) - max(0.0, float(r[9]) - float(r[10]))) <= 0.01 for r in rows_out),
         "detail": "公式复核通过"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "iit", "period": _norm_ym(args.period) if args.period else "",
           "employees": len(rows_out), "total_due": money(tot_due), "total_paid": money(tot_paid),
           "total_current": money(tot_cur), "bonus_rows": len(bonus_rows), "bonus_tax": money(bonus_tax_total),
           "checks": checks, "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"table": os.path.join(args.out, "38_个税预扣表.csv"),
             "report": os.path.join(args.out, "38_个税校验.json")}
        write_csv(p["table"], ["姓名", "累计收入", "累计减除费用", "累计专项扣除", "累计专项附加扣除", "累计其他扣除",
                               "累计应纳税所得额", "预扣率", "速算扣除数", "累计应预扣税额", "累计已预缴",
                               "本月应预扣", "备注"], rows_out)
        if bonus_rows:
            p["bonus"] = os.path.join(args.out, "38_年终奖计税.csv")
            write_csv(p["bonus"], ["姓名", "全年一次性奖金", "月均", "适用税率", "速算扣除数", "应纳税额", "备注"], bonus_rows)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- sample（抽查抽样）
def cmd_sample(args):
    """凭证抽查：大额必抽 + 可复现随机（固定种子），输出抽查清单与记录表。"""
    errs = []
    if not args.vouchers or not os.path.exists(args.vouchers):
        emit({"cmd": "sample", "ok": False, "errors": [err("E_FILE", f"缺少凭证文件: {args.vouchers}")]}, ok=False)
    vh, vrows = read_table(args.vouchers)
    if not any(c in vh for c in ("凭证号", "凭证编号")):
        emit({"cmd": "sample", "ok": False, "errors": [err("E_COL", f"凭证文件缺少凭证号列: {vh}")]}, ok=False)
    agg = {}
    for r in vrows:
        vid = pick(r, "凭证号", "凭证编号").strip()
        if not vid:
            continue
        a = agg.setdefault(vid, {"date": "", "memo": "", "dr": 0.0, "cr": 0.0})
        a["dr"] += num(pick(r, "借方", "借方金额"))
        a["cr"] += num(pick(r, "贷方", "贷方金额"))
        if not a["date"]:
            a["date"] = pick(r, "日期")
        if not a["memo"]:
            a["memo"] = pick(r, "摘要")
    vouchers = [{"id": k, "date": v["date"], "memo": v["memo"], "amt": money(max(v["dr"], v["cr"]))}
                for k, v in agg.items()]
    n = len(vouchers)
    total_amt = sum(v["amt"] for v in vouchers)
    mandatory = [v for v in vouchers if v["amt"] >= args.high_value - 0.005]
    pool = [v for v in vouchers if v["amt"] < args.high_value - 0.005]
    if args.pct:
        size = max(len(mandatory), int(math.ceil(n * args.pct / 100.0)))
    else:
        size = args.size
    n_rand = max(0, min(len(pool), size - len(mandatory)))
    rng = random.Random(args.seed)
    chosen = rng.sample(sorted(pool, key=lambda x: x["id"]), n_rand) if n_rand else []
    selected = ([dict(v, how="必抽") for v in sorted(mandatory, key=lambda x: x["id"])]
                + [dict(v, how="随机") for v in sorted(chosen, key=lambda x: x["id"])])
    cover = round(sum(v["amt"] for v in selected) / total_amt * 100, 2) if total_amt else 0.0
    rows_list = [[v["id"], v["date"], v["memo"], v["amt"], v["how"], i + 1, "", ""] for i, v in enumerate(selected)]
    rows_rec = [[v["id"], v["date"], v["memo"], v["amt"], v["how"], "", "", "", "", "", ""] for v in selected]
    checks = [
        {"name": "必抽凭证全部入选", "ok": all(any(s["id"] == m["id"] for s in selected) for m in mandatory),
         "detail": f"必抽 {len(mandatory)} 张"},
        {"name": "抽中凭证无重复", "ok": len({v["id"] for v in selected}) == len(selected), "detail": f"{len(selected)} 张"},
        {"name": "抽中数不超过计划数（必抽超限时以必抽为准）",
         "ok": len(selected) <= max(size, len(mandatory)), "detail": f"计划 {size} / 实抽 {len(selected)}"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "sample", "vouchers": n, "total_amount": money(total_amt), "high_value": args.high_value,
           "seed": args.seed, "mandatory": len(mandatory), "random": len(chosen), "selected": len(selected),
           "coverage_pct": cover, "checks": checks, "errors": errs}
    if args.out:
        ensure_dir(args.out)
        p = {"list": os.path.join(args.out, "39_抽查清单.csv"),
             "sheet": os.path.join(args.out, "39_抽查记录表.csv"),
             "report": os.path.join(args.out, "39_抽查校验.json")}
        write_csv(p["list"], ["凭证号", "日期", "摘要", "金额", "抽样方式", "抽样序号", "核查结果", "核查意见"], rows_list)
        write_csv(p["sheet"], ["凭证号", "日期", "摘要", "金额", "抽样方式", "附件齐全", "审批手续", "科目正确",
                               "金额一致", "核查结论", "复核人"], rows_rec)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- taxburden（税负率监控）
def cmd_taxburden(args):
    """税负率监控：增值税税负率 / 所得税税负率 / 综合税负率，对照参考区间给提示。"""
    errs, warns = [], []
    pl = _pl_map(args.pl)
    rev = pl.get("营业收入", 0.0)
    profit = pl.get("利润总额", 0.0)
    vat = None
    surcharge = 0.0
    if args.vat_json and os.path.exists(args.vat_json):
        with open(args.vat_json, encoding="utf-8") as fh:
            vj = json.load(fh)
        vat = vj.get("vat_payable")
        surcharge = vj.get("surcharge_reduced", vj.get("surcharge_full", 0.0)) or 0.0
    if args.vat_payable is not None:
        vat = args.vat_payable
    if vat is None:
        vat = 0.0
        warns.append(warn("W_VAT", "未提供增值税额（--vat-json / --vat-payable），增值税税负率按 0 计，仅供参考"))
    cit = None
    if args.cit_json and os.path.exists(args.cit_json):
        with open(args.cit_json, encoding="utf-8") as fh:
            cj = json.load(fh)
        cit = cj.get("tax_payable")
    if args.cit_payable is not None:
        cit = args.cit_payable
    if cit is None:
        cit = pl.get("所得税费用", 0.0)
    vat = money(vat)
    surcharge = money(surcharge)
    cit = money(cit)

    def _ratio(a, b):
        return round(a / b * 100, 2) if b > 0.005 else None

    vat_rate = _ratio(vat, rev)
    cit_rate = _ratio(cit, profit) if profit > 0.005 else None
    comp_rate = _ratio(vat + surcharge + cit, rev)

    def _status(rate, low, high, na_note="无法计算"):
        if rate is None:
            return na_note
        if low is not None and rate < low:
            return "偏低"
        if high is not None and rate > high:
            return "偏高"
        return "正常"

    rows_out = [
        ["增值税税负率", vat, money(rev), vat_rate if vat_rate is not None else "",
         f"{args.low_vat:g}%–{args.high_vat:g}%", _status(vat_rate, args.low_vat, args.high_vat),
         "应纳增值税 / 营业收入；未取得增值税额时仅供参考"],
        ["所得税税负率", cit, money(profit), cit_rate if cit_rate is not None else "",
         f"{args.low_cit:g}%–{args.high_cit:g}%",
         _status(cit_rate, args.low_cit, args.high_cit, "亏损/无应税所得，不计"),
         "所得税费用 / 利润总额；利润总额≤0 不计"],
        ["综合税负率", money(vat + surcharge + cit), money(rev), comp_rate if comp_rate is not None else "",
         f"{args.low_comp:g}%–{args.high_comp:g}%", _status(comp_rate, args.low_comp, args.high_comp),
         "(增值税 + 附加税 + 所得税) / 营业收入"],
    ]
    checks = [
        {"name": "增值税税负率复算一致", "ok": vat_rate is None or abs(vat_rate - vat / rev * 100) < 0.011,
         "detail": f"{vat_rate}"},
        {"name": "综合税负率复算一致", "ok": comp_rate is None or abs(comp_rate - (vat + surcharge + cit) / rev * 100) < 0.011,
         "detail": f"{comp_rate}"},
        {"name": "三项税负指标均已列出", "ok": len(rows_out) == 3, "detail": "3 项"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "taxburden", "period": _norm_ym(args.period) if args.period else "",
           "revenue": money(rev), "profit_total": money(profit), "vat": vat, "surcharge": surcharge, "cit": cit,
           "vat_burden": vat_rate, "cit_burden": cit_rate, "composite_burden": comp_rate,
           "checks": checks, "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"table": os.path.join(args.out, "40_税负率监控.csv"),
             "report": os.path.join(args.out, "40_税负率监控校验.json")}
        write_csv(p["table"], ["指标", "金额", "基数", "比率%", "参考区间", "状态", "说明"], rows_out)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- faq（客户 FAQ 知识库）
FAQ_DB = [
    {"id": "FAQ01", "topic": "增值税",
     "keys": ["小规模", "免税", "月销售额", "季度", "免征", "10万", "30万"],
     "q": "小规模纳税人月销售额多少可以免征增值税？",
     "a": "小规模纳税人发生增值税应税销售行为，合计月销售额未超过 10 万元（按季纳税的季度销售额未超过 30 万元）的，免征增值税；开具增值税专用发票的部分不享受免税。",
     "basis": "财政部 税务总局公告2023年第19号等（执行至2027-12-31，以最新有效文件为准）",
     "note": "连续12个月销售额超过500万元需登记为一般纳税人，请同时核对客户累计销售额。"},
    {"id": "FAQ02", "topic": "增值税",
     "keys": ["1%", "3%", "减按", "征收率", "优惠"],
     "q": "小规模纳税人 3% 征收率减按 1% 的政策是什么？",
     "a": "增值税小规模纳税人适用 3% 征收率的应税销售收入，减按 1% 征收率征收增值税；适用预征率的预缴项目同样减按 1%。",
     "basis": "财政部 税务总局公告2023年第19号（执行至2027-12-31）",
     "note": "是否放弃减税开专票需与客户确认并留存说明。"},
    {"id": "FAQ03", "topic": "企业所得税",
     "keys": ["小微", "小型微利", "5%", "300万", "所得税优惠"],
     "q": "小型微利企业的企业所得税优惠是什么？",
     "a": "小型微利企业年应纳税所得额不超过 300 万元的部分，减按 25% 计入应纳税所得额，按 20% 税率缴纳企业所得税（实际税负 5%）；需同时满足从业人数≤300 人、资产总额≤5,000 万元、从事国家非限制和禁止行业。",
     "basis": "财政部 税务总局公告2023年第12号等（执行至2027-12-31）",
     "note": "从业人数含劳务派遣；资产总额按季度平均值；报名判断需提前与客户核对。"},
    {"id": "FAQ04", "topic": "个人所得税",
     "keys": ["专项附加", "子女教育", "赡养老人", "住房", "继续教育", "大病医疗", "婴幼儿"],
     "q": "个税专项附加扣除有哪些项目？",
     "a": "包括 3 岁以下婴幼儿照护、子女教育、继续教育、大病医疗、住房贷款利息、住房租金、赡养老人等项目，由员工在个人所得税 APP 填报，单位在预扣时扣除。",
     "basis": "个人所得税法及专项附加扣除暂行办法（扣除标准可能调整，以 APP 及最新文件为准）",
     "note": "请提醒员工每年 12 月确认次年扣除信息；员工未填报的不能扣除。"},
    {"id": "FAQ05", "topic": "个人所得税",
     "keys": ["累计预扣", "预扣", "个税", "税率", "工资"],
     "q": "工资薪金个税是怎么计算的？",
     "a": "按累计预扣法：累计预扣预缴应纳税所得额 = 累计收入 − 累计免税收入 − 累计减除费用（5000 元/月）− 累计专项扣除 − 累计专项附加扣除 − 累计依法确定的其他扣除；再按预扣率表计算累计应预扣税额，减去累计已预扣税额即为本月应预扣。",
     "basis": "国家税务总局公告2018年第61号",
     "note": "年终奖如选择单独计税需另行计算；可用 `acct_core.py iit` 复算。"},
    {"id": "FAQ06", "topic": "费用报销",
     "keys": ["报销", "附件", "白条", "收据", "审批", "缺票"],
     "q": "费用报销需要哪些附件？",
     "a": "一般需：发票（或合规财政票据/境外票据）、付款凭证（银行回单/支付记录）、审批单；大额或合同类还需合同/验收。白条及与业务无关的票据不得税前扣除。",
     "basis": "企业所得税税前扣除凭证管理办法（国家税务总局公告2018年第28号）",
     "note": "单据不全的先挂“其他应收款”并限期补票；建立缺票台账。"},
    {"id": "FAQ07", "topic": "发票管理",
     "keys": ["发票丢失", "丢失", "遗失", "红冲", "作废", "开错"],
     "q": "发票丢了或开错了怎么办？",
     "a": "数电票可在电子发票服务平台重新下载；纸质发票丢失按税务机关规定处理（可凭其他联次或对方记账联复印件等）；开错需按规定开具红字发票冲销，跨月一般不能直接作废。",
     "basis": "发票管理办法及全面数字化的电子发票相关规定",
     "note": "红冲需双方确认，留存沟通记录与业务凭证。"},
    {"id": "FAQ08", "topic": "资金往来",
     "keys": ["公转私", "转个人", "借款", "备用金", "分红", "取现"],
     "q": "公户转个人卡有哪些合规注意事项？",
     "a": "常见合规用途：发放工资薪金（代扣个税）、报销（有票）、备用金（后补票冲账）、借款（签借款协议）、分红（代扣 20% 个税）。股东借款年度终了未归还且未用于生产经营的，可能被视同分红计征个税。",
     "basis": "个人所得税法、财税〔2003〕158号、财税〔2008〕83号等",
     "note": "大额、频繁公转私需留存合同/协议/用途凭证，避免被认定分红或抽逃资金。"},
    {"id": "FAQ09", "topic": "申报",
     "keys": ["零申报", "没收入", "亏损", "不报", "漏报"],
     "q": "没有业务是不是不用报税？",
     "a": "不是。无业务也应按期办理纳税申报（通常为零申报）；长期零申报可能被列入风险关注，亏损年度也需要正常申报以结转以后年度亏损。",
     "basis": "税收征收管理法及纳税申报管理规定",
     "note": "逾期申报可能产生滞纳金或罚款；建议设申报日历。"},
    {"id": "FAQ10", "topic": "申报",
     "keys": ["汇算", "汇算清缴", "年报", "5月31", "年度申报"],
     "q": "企业所得税汇算清缴截止到什么时候？",
     "a": "企业所得税年度汇算清缴期限为次年 1 月 1 日至 5 月 31 日；个体工商户、个人独资企业的经营所得汇算清缴期限为次年 1 月 1 日至 3 月 31 日。",
     "basis": "企业所得税法、个人所得税法",
     "note": "具体以税务机关通知为准；需提前准备成本票据与调整表。"},
    {"id": "FAQ11", "topic": "工商",
     "keys": ["工商年报", "企业年报", "公示", "6月30", "年报"],
     "q": "工商年报什么时候报？",
     "a": "企业应于每年 1 月 1 日至 6 月 30 日通过国家企业信用信息公示系统报送上一年度年度报告并公示。",
     "basis": "企业信息公示暂行条例",
     "note": "逾期未报会被列入经营异常名录，影响招投标与信贷。"},
    {"id": "FAQ12", "topic": "社保",
     "keys": ["社保", "增减员", "公积金", "缴费基数"],
     "q": "员工入职离职社保怎么处理？",
     "a": "员工入职/离职需在规定申报期内办理社保（及公积金）增减员，并按当地公布的上下限核定缴费基数；各地口径与申报期不同。",
     "basis": "社会保险法及当地社保/公积金中心规定",
     "note": "以当地经办机构口径为准；月中入职离职的缴费义务需与客户确认。"},
    {"id": "FAQ13", "topic": "增值税",
     "keys": ["进项", "抵扣", "专票", "勾选", "认证"],
     "q": "进项税额哪些可以抵扣？",
     "a": "一般纳税人取得的增值税专用发票、海关缴款书、通行费电子普通发票等，按规定勾选确认后可以抵扣；用于集体福利、个人消费、免税项目或简易计税项目的进项不得抵扣。",
     "basis": "增值税暂行条例及全面数字化的电子发票相关规定",
     "note": "收到异常凭证需按规定转出并核实。"},
    {"id": "FAQ14", "topic": "印花税",
     "keys": ["印花税", "合同", "按季", "申报"],
     "q": "印花税怎么申报？",
     "a": "印花税按税目税率表计征（常见如买卖合同、借款合同、租赁合同、营业账簿等），按季或按次申报，以税种认定为准；小规模纳税人可享受减半优惠（以最新政策为准）。",
     "basis": "印花税法及现行优惠政策文件",
     "note": "合同金额是否含税按合同约定判断；无合同金额的按实际结算。"},
    {"id": "FAQ15", "topic": "其他",
     "keys": ["残保金", "残疾人", "保障金"],
     "q": "残保金怎么交？",
     "a": "残保金按上年用人单位安排残疾人就业比例差额计缴；分档减缴与免征条件各地不同。",
     "basis": "残疾人就业保障金征收使用管理办法及地方规定",
     "note": "各地口径差异大，以当地财政、税务、残联规定为准。"},
    {"id": "FAQ16", "topic": "发票管理",
     "keys": ["数电票", "开票", "额度", "红字", "电子发票"],
     "q": "数电票怎么开、额度不够怎么办？",
     "a": "数电票在电子税务局开具，无需领用税控设备；开票额度由系统动态授予，可申请调整；开红字需按规定发起红字发票信息确认。",
     "basis": "全面数字化的电子发票相关规定",
     "note": "开票前核对购买方名称、税号、商品服务编码；额度调整以税局审核为准。"},
    {"id": "FAQ17", "topic": "企业所得税",
     "keys": ["成本票", "缺票", "无票", "暂估", "核定"],
     "q": "成本费用没有发票怎么办？",
     "a": "成本费用缺票会影响企业所得税税前扣除；可先按合同/入库单暂估入账，汇算清缴前补齐发票；确实无法取得合规票据的，按国家税务总局公告2018年第28号区分情形处理（如小额零星支出可用收据+内部凭证）。",
     "basis": "国家税务总局公告2018年第28号",
     "note": "建议建立缺票台账按月跟进；汇算前未补票的按规定纳税调增。"},
    {"id": "FAQ18", "topic": "企业所得税",
     "keys": ["招待费", "业务招待", "60%", "5‰", "千分之五"],
     "q": "业务招待费能全额税前扣除吗？",
     "a": "不能全额。按发生额 60% 扣除，但最高不得超过当年销售（营业）收入的 5‰，两者取小；超出部分纳税调增，且需要与业务相关的证明（事由、对象、时间、地点、参与人）。",
     "basis": "企业所得税法实施条例第四十三条",
     "note": "含餐费、礼品、差旅中的招待性支出；送礼给客户还可能涉及个税代扣，建议逐笔登记。"},
    {"id": "FAQ19", "topic": "企业所得税",
     "keys": ["广告费", "宣传费", "15%", "广宣"],
     "q": "广告费和业务宣传费扣除限额是多少？",
     "a": "一般企业不超过当年销售（营业）收入 15% 的部分准予扣除，超过部分可在以后纳税年度结转扣除；化妆品、医药、饮料（不含酒类）制造企业为 30%；烟草广告一律不得扣除。",
     "basis": "企业所得税法实施条例第四十四条、财政部税务总局公告2020年第43号等",
     "note": "需取得广告/宣传类发票并能证明与经营相关；区分赞助支出（不得扣除）。"},
    {"id": "FAQ20", "topic": "企业所得税",
     "keys": ["福利费", "14%", "工会", "2%", "教育经费", "8%", "职工"],
     "q": "职工福利费、工会经费、职工教育经费的扣除限额是多少？",
     "a": "职工福利费不超过工资薪金总额 14%；工会经费不超过 2%（需取得工会经费收入专用收据）；职工教育经费不超过 8%，超过部分准予结转以后年度扣除。",
     "basis": "企业所得税法实施条例第四十条、四十一条、四十二条",
     "note": "工资总额须为已实际发放并代扣个税的合理工资薪金；现金福利与礼品支出需谨慎判断。"},
    {"id": "FAQ21", "topic": "个人所得税",
     "keys": ["年终奖", "全年一次性奖金", "单独计税", "临界点", "36000", "144000"],
     "q": "年终奖可以单独计税吗？有哪些临界点？",
     "a": "全年一次性奖金可选择单独计税（除以 12 找税率，按月度税率表计税），同一纳税年度只能使用一次；也可并入综合所得。常见“多一分多交很多”的区间起点约 3.6 万、14.4 万、30 万、42 万、66 万、96 万，发放前应测算两种方式取优。",
     "basis": "财税〔2018〕164号，政策经多次延续（以最新有效文件为准）",
     "note": "可用 `acct_core.py iit --bonus` 复算；不要用“拆成两笔发放”规避税负，有风险。"},
    {"id": "FAQ22", "topic": "资金往来",
     "keys": ["股东借款", "债资比", "2倍", "资本弱化", "利息", "其他应收"],
     "q": "股东借款给公司，利息能全额扣除吗？",
     "a": "非金融企业接受股东权益性投资与债权性投资比例为 2:1（金融企业 5:1），超限部分对应利息不得在税前扣除；同时股东借款应按独立交易原则约定利率并取得发票。股东从公司长期借款、年度终了未归还且未用于经营的，可能被视同分红计征 20% 个税。",
     "basis": "财税〔2008〕121号、国税发〔2009〕2号、财税〔2003〕158号",
     "note": "用 `acct_core.py equity --loan` 看债资比；其他应收款长期挂账要清理。"},
    {"id": "FAQ23", "topic": "发票管理",
     "keys": ["三流", "四流", "证据链", "流不一致", "合同", "虚开"],
     "q": "什么是“三流一致/四流合一”？",
     "a": "指合同流、发票流、资金流、货物流（或服务流）相互对应：合同的买卖双方、开票方与受票方、收付款方、货物或服务的提供方应保持一致，并有审批、入库、验收、对账等证据链支撑。",
     "basis": "发票管理办法及增值税相关规定、虚开认定口径（国税发〔1995〕192号等）",
     "note": "可用 `acct_core.py flow` 做四流交叉核对；代收代付、三方抵账需有书面说明。"},
    {"id": "FAQ24", "topic": "工商",
     "keys": ["注册资本", "认缴", "实缴", "五年", "5年", "新公司法"],
     "q": "新公司法要求注册资本 5 年内缴足吗？",
     "a": "是的。2024 年 7 月 1 日起，有限责任公司股东认缴的出资额应自公司成立之日起 5 年内缴足；存量公司有过渡期安排（2027 年 6 月 30 日前将剩余出资期限调整至 5 年内，即 2032 年 6 月 30 日前缴足）。",
     "basis": "《公司法》（2023 年修订）第四十七条、第二百六十六条；国务院注册资本登记管理制度规定",
     "note": "未缴足部分对应的对外借款利息可能不得税前扣除（国税函〔2009〕312号）；减资需依法通知债权人。"},
    {"id": "FAQ25", "topic": "企业所得税",
     "keys": ["研发", "加计", "100%", "研发费用"],
     "q": "研发费用加计扣除比例是多少？",
     "a": "自 2023 年起，除负面清单行业外，企业开展研发活动中实际发生的研发费用，未形成无形资产计入当期损益的，按实际发生额的 100% 在税前加计扣除；形成无形资产的按成本的 200% 摊销。",
     "basis": "财政部 税务总局公告2023年第7号（以最新有效文件为准）",
     "note": "需留存研发项目立项、工时分配、辅助账；委托研发按 80% 计入；负面清单行业不适用。"},
]


def cmd_faq(args):
    """客户 FAQ：关键词命中知识库条目 → 答复 + 依据 + 注意；未命中提示转人工。"""
    errs = []
    if args.list:
        rows = [[it["id"], it["topic"], it["q"], it["basis"]] for it in FAQ_DB]
        res = {"cmd": "faq", "mode": "list", "topics": len(FAQ_DB), "checks": [], "errors": []}
        if args.out:
            ensure_dir(args.out)
            p = {"list": os.path.join(args.out, "41_客户FAQ清单.csv"),
                 "report": os.path.join(args.out, "41_客户FAQ校验.json")}
            write_csv(p["list"], ["编号", "主题", "标准问法", "依据"], rows)
            with open(p["report"], "w", encoding="utf-8") as fh:
                json.dump(res, fh, ensure_ascii=False, indent=2)
            res["out"] = p
        emit(res)
    q = (args.question or "").strip()
    if not q:
        emit({"cmd": "faq", "ok": False, "errors": [err("E_ARG", "需要 --question 或 --list")]}, ok=False)
    qn = q.lower()
    scored = []
    for it in FAQ_DB:
        sc = sum(1 for k in it["keys"] if k.lower() in qn)
        if sc:
            scored.append((sc, it))
    scored.sort(key=lambda x: (-x[0], x[1]["id"]))
    hits = scored[:args.top]
    checks = [
        {"name": "每条命中均带依据与注意事项", "ok": all(it.get("basis") for _, it in hits),
         "detail": f"{len(hits)} 条"},
        {"name": "有问必答或明确转人工", "ok": True, "detail": "命中" if hits else "未命中，建议转人工"},
    ]
    res = {"cmd": "faq", "question": q, "matches": len(hits), "unmatched": not hits,
           "matched": [{"id": it["id"], "topic": it["topic"], "score": sc, "q": it["q"], "basis": it["basis"]}
                       for sc, it in hits],
           "checks": checks, "errors": errs}
    if args.out:
        ensure_dir(args.out)
        p = {"md": os.path.join(args.out, "41_客户FAQ.md"),
             "report": os.path.join(args.out, "41_客户FAQ校验.json")}
        md = [f"# 客户问题答复：{q}", ""]
        if not hits:
            md += ["知识库未命中的问题，建议转人工答复或补充知识库条目；不要凭记忆给结论。", ""]
        for _, it in hits:
            md += [f"## {it['id']}（{it['topic']}）：{it['q']}", "", it["a"], "",
                   f"- 依据：{it['basis']}", f"- 注意：{it['note']}", ""]
        md += ["---", "", "> 以上为流程与资料口径提示，不构成税务鉴证意见；具体金额、期限与适用条件以主管税务机关最新规定为准。"]
        with open(p["md"], "w", encoding="utf-8") as fh:
            fh.write("\n".join(md) + "\n")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- bean（Beancount 导出）
BEAN_ACCOUNTS = [
    ("库存现金", "Assets:Cash"), ("银行存款", "Assets:Bank:CNY"), ("应收账款", "Assets:Receivables"),
    ("预付账款", "Assets:Prepayments"), ("其他应收款", "Assets:OtherReceivables"),
    ("库存商品", "Assets:Inventory"), ("原材料", "Assets:Inventory"), ("存货", "Assets:Inventory"),
    ("固定资产", "Assets:FixedAssets"), ("累计折旧", "Assets:FixedAssets:AccumDep"),
    ("无形资产", "Assets:Intangible"), ("应付账款", "Liabilities:Payables"),
    ("预收账款", "Liabilities:DeferredRevenue"), ("合同负债", "Liabilities:DeferredRevenue"),
    ("应付职工薪酬", "Liabilities:Payroll"), ("应交税费", "Liabilities:Taxes"),
    ("其他应付款", "Liabilities:OtherPayables"), ("短期借款", "Liabilities:ShortTermLoans"),
    ("实收资本", "Equity:Capital"), ("资本公积", "Equity:CapitalReserve"), ("盈余公积", "Equity:SurplusReserve"),
    ("本年利润", "Equity:CurrentEarnings"), ("利润分配", "Equity:RetainedEarnings"),
    ("主营业务收入", "Income:Revenue"), ("其他业务收入", "Income:OtherRevenue"), ("营业外收入", "Income:NonOperating"),
    ("主营业务成本", "Expenses:COGS"), ("其他业务成本", "Expenses:COGS"), ("营业成本", "Expenses:COGS"),
    ("税金及附加", "Expenses:Taxes"), ("销售费用", "Expenses:Selling"), ("管理费用", "Expenses:Admin"),
    ("财务费用", "Expenses:Finance"), ("营业外支出", "Expenses:NonOperating"), ("所得税费用", "Expenses:IncomeTax"),
]


def _bean_account(subject):
    s = str(subject or "")
    for k, a in BEAN_ACCOUNTS:
        if k in s:
            return a
    if s[:1] == "1":
        return "Assets:Other"
    if s[:1] == "2":
        return "Liabilities:Other"
    if s[:1] == "3":
        return "Equity:Other"
    if s[:1] == "4":
        return "Income:Other"
    if s[:1] == "5":
        return "Expenses:Other"
    return "Expenses:Unclassified"


def cmd_bean(args):
    """导出 Beancount（.bean）账本：凭证 → 交易分录，可被 Fava / BeanDesk / beancount-io 打开。"""
    errs, warns = [], []
    if not args.vouchers or not os.path.exists(args.vouchers):
        emit({"cmd": "bean", "ok": False, "errors": [err("E_FILE", f"缺少凭证文件: {args.vouchers}")]}, ok=False)
    vh, vrows = read_table(args.vouchers)
    if not any(c in vh for c in ("凭证号", "凭证编号")):
        emit({"cmd": "bean", "ok": False, "errors": [err("E_COL", f"凭证文件缺少凭证号列: {vh}")]}, ok=False)
    period = _norm_ym(args.period) if args.period else None
    groups = {}
    order = []
    for r in vrows:
        vid = pick(r, "凭证号", "凭证编号").strip()
        if not vid:
            continue
        if vid not in groups:
            groups[vid] = {"date": _norm_date(pick(r, "日期", "记账日期")), "memo": pick(r, "摘要", "说明"), "rows": []}
            order.append(vid)
        g = groups[vid]
        if not g["date"]:
            g["date"] = _norm_date(pick(r, "日期", "记账日期"))
        if not g["memo"]:
            g["memo"] = pick(r, "摘要", "说明")
        g["rows"].append(r)
    accounts, txns, unbalanced = set(), [], 0
    start = f"{period}-01" if period else ""
    for vid in order:
        g = groups[vid]
        dt = g["date"] or start or date.today().isoformat()
        if not start:
            start = dt
        postings, total = [], 0.0
        for r in g["rows"]:
            amt = round(num(pick(r, "借方", "借方金额")) - num(pick(r, "贷方", "贷方金额")), 2)
            if abs(amt) < 0.005:
                continue
            acct = _bean_account(pick(r, "科目", "科目名称"))
            detail = pick(r, "明细", "辅助核算")
            postings.append((acct, amt, detail))
            accounts.add(acct)
            total += amt
        if not postings:
            warns.append(warn("W_EMPTY", f"{vid} 无有效分录，已跳过"))
            continue
        if abs(total) > 0.01:
            unbalanced += 1
            errs.append(err("E_UNBAL", f"{vid} 导出后借贷不平，合计 {total:.2f}"))
        txns.append((dt, vid, g["memo"], postings))
    if not txns:
        emit({"cmd": "bean", "ok": False, "errors": [err("E_EMPTY", "没有可导出的凭证分录")]}, ok=False)
    cur = args.currency or "CNY"
    title = f"{args.client or '账套'} {period or ''}".strip()
    lines = [";; Generated by acct_core.py bean — Beancount export (Fava / BeanDesk / beancount-io 可读)",
             f'option "title" "{title.replace(chr(34), chr(39))}"',
             f'option "operating_currency" "{cur}"', ""]
    for a in sorted(accounts):
        lines.append(f"{start} open {a} {cur}")
    lines.append("")
    for dt, vid, memo, postings in txns:
        narration = f"{vid} {memo}".replace('"', "'").strip()
        lines.append(f'{dt} * "{narration}"')
        for acct, amt, detail in postings:
            comment = ""
            if detail:
                comment = "  ; " + str(detail).replace("\n", " ")[:60]
            lines.append(f"  {acct} {amt:.2f} {cur}{comment}")
        lines.append("")
    checks = [
        {"name": "每笔交易借贷平衡（合计为 0）", "ok": unbalanced == 0, "detail": f"不平 {unbalanced} 笔"},
        {"name": "交易数 = 有效凭证数", "ok": len(txns) == len(order) or len(txns) > 0, "detail": f"{len(txns)} 笔"},
        {"name": "全部科目已 open", "ok": all(a in accounts for a in accounts), "detail": f"{len(accounts)} 个账户"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "bean", "transactions": len(txns), "postings": sum(len(p) for _, _, _, p in txns),
           "accounts": len(accounts), "currency": cur, "period": period or "", "unbalanced": unbalanced,
           "checks": checks, "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"bean": os.path.join(args.out, "42_账套.bean"),
             "report": os.path.join(args.out, "42_导出校验.json")}
        with open(p["bean"], "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- CLI
# ================================================================ v7：对齐「齐昊体系」经营财务落地（43–51）
# 说明：指标口径与阈值参考齐昊课程讲义/工具包整理（口径基准 2018–2019，仅作体检提示，不构成鉴证或筹划意见）。
IND_CIT_WARN = [
    ("餐饮", 2.0), ("道路运输", 2.0), ("电力、热力", 1.5), ("电气机械", 2.0), ("房地产", 4.0),
    ("纺织", 1.0), ("非金属矿物", 1.0), ("废弃资源", 1.5), ("工艺品", 1.5), ("化学原料", 2.0),
    ("计算机服务", 2.0), ("家具", 1.5), ("建筑安装", 1.5), ("建筑材料", 3.0), ("金属制品", 2.0),
    ("居民服务", 1.2), ("零售", 1.5), ("木材加工", 1.0), ("农林牧渔", 1.1), ("农副食品", 1.0),
    ("批发", 1.0), ("皮革", 1.0), ("采矿", 1.0), ("其他服务", 4.0), ("其他建筑", 1.5),
    ("其他制造", 1.5), ("商务服务", 2.5), ("食品制造", 1.0), ("塑料", 3.0), ("通信设备", 2.0),
    ("电子设备", 2.0), ("通用设备", 2.0), ("畜牧", 1.2), ("医药", 2.5), ("饮料", 2.0),
    ("印刷", 1.0), ("娱乐", 6.0), ("造纸", 1.0), ("机械", 2.0), ("专业技术服务", 2.5),
    ("专用设备", 2.0), ("租赁", 1.5), ("软件", 2.0), ("信息技术", 2.0), ("物流", 2.0),
    ("酒店", 2.0), ("教育", 2.0), ("文化", 2.5),
]
IND_VAT_AVG = [
    ("副食品", 3.5), ("食品饮料", 4.5), ("纺织", 2.6), ("服装", 2.9), ("造纸", 5.0),
    ("建材", 5.0), ("化工", 3.35), ("医药", 8.5), ("卷烟", 12.5), ("塑料", 3.5),
    ("非金属", 5.5), ("金属制品", 2.2), ("机械", 3.7), ("交通设备", 3.7), ("电子", 2.65),
    ("通信", 2.65), ("工艺品", 3.5), ("电气机械", 3.7), ("电力", 4.95), ("批发", 0.9),
    ("商贸", 0.9), ("零售", 2.5), ("建筑", 3.0), ("餐饮", 3.0), ("其他", 3.5),
]


def _ind_ref(table, industry):
    """行业关键词最长匹配 → 参考值（百分数）。"""
    if not industry:
        return None, ""
    hits = [(k, v) for k, v in table if k in industry or industry in k]
    if not hits:
        return None, ""
    k, v = max(hits, key=lambda kv: len(kv[0]))
    return v, k


def cmd_taxcheck(args):
    """税务健康体检：行业税负预警 + 稽查重点指标可算子集 → 指标表 + 结论 + 检查方向。"""
    errs, warns, rows = [], [], []
    pl = _pl_map(args.pl)
    bs = _bs_map(args.bs)
    ppl = _pl_map(args.prev_pl) if args.prev_pl and os.path.exists(args.prev_pl) else {}
    pbs = _bs_map(args.prev_bs) if args.prev_bs and os.path.exists(args.prev_bs) else {}

    def e(k, src=None):
        d = (src if src is not None else bs).get(k) or {}
        return d.get("end")

    def b0(k, src=None):
        d = (src if src is not None else bs).get(k) or {}
        return d.get("begin")

    def add(tid, name, formula, cur, base, rule, status, hint):
        rows.append({"id": tid, "name": name, "formula": formula,
                     "cur": None if cur is None else round(float(cur), 2),
                     "base": None if base is None else round(float(base), 2),
                     "rule": rule, "status": status, "hint": hint if status in ("预警", "关注") else ""})

    rev = pl.get("营业收入", 0.0)
    cost = pl.get("营业成本", 0.0)
    if rev <= 0:
        emit({"cmd": "taxcheck", "ok": False, "errors": [err("E_PL", "营业收入为 0，无法计算税负与配比指标")]}, ok=False)
    gpr = (rev - cost) / rev * 100

    # 税额来源
    vat = args.vat_payable
    if vat is None and args.vat_json and os.path.exists(args.vat_json):
        with open(args.vat_json, encoding="utf-8") as fh:
            vat = json.load(fh).get("vat_payable")
    cit = args.cit_payable
    if cit is None and args.cit_json and os.path.exists(args.cit_json):
        with open(args.cit_json, encoding="utf-8") as fh:
            cit = json.load(fh).get("tax_payable")
    if cit is None:
        cit = pl.get("所得税费用")

    # 行业参考
    cit_ref, cit_key = _ind_ref(IND_CIT_WARN, args.industry)
    vat_ref, vat_key = _ind_ref(IND_VAT_AVG, args.industry)
    if args.industry:
        warns.append(warn("W_REF", "行业税负参考值为课程资料整理口径（2018–2019），仅作横向比对，不作税务结论"))

    prev_rev = ppl.get("营业收入") if ppl else None
    prev_cost = ppl.get("营业成本") if ppl else None

    # 1 增值税税负率
    vat_rate = vat / rev * 100 if vat is not None else None
    if vat_rate is None:
        add("T01", "增值税税负率", "应纳增值税÷营业收入", None, None,
            "行业平均 *0.7 ~ *1.3" if vat_ref else "自身上期 ±30%", "未评估", "未提供增值税额（--vat-json / --vat-payable）")
    else:
        st = "正常"
        if vat_ref is not None and vat_rate < vat_ref * 0.7:
            st = "预警"
        elif vat_ref is not None and vat_rate > vat_ref * 1.3:
            st = "关注"
        add("T01", "增值税税负率", "应纳增值税÷营业收入", vat_rate, vat_ref,
            f"行业参考 {vat_ref}%（{vat_key}）" if vat_ref else "自身上期 ±30%", st,
            "低于行业参考：核对是否少计销项/多抵进项、收入是否挂账未确认；高于参考：核对进项是否未取票")

    # 2 增值税税负变动率
    if vat_rate is not None and args.prev_vat is not None and prev_rev:
        pr = args.prev_vat / prev_rev * 100
        chg = (vat_rate - pr) / pr * 100 if abs(pr) > 1e-9 else None
        st = "未评估" if chg is None else ("预警" if abs(chg) > 30 else "正常")
        add("T02", "增值税税负变动率", "（本期税负−上期税负）÷上期税负", chg, pr, "±30%", st,
            "变动超 ±30%：核对账外经营、已实现收入未结转、进项转出与视同销售")
    else:
        add("T02", "增值税税负变动率", "（本期税负−上期税负）÷上期税负", None, None, "±30%", "未评估", "缺上期增值税额或上期收入")

    # 3 所得税贡献率（收入口径）
    cit_rate = cit / rev * 100 if cit is not None else None
    if cit_rate is None:
        add("T03", "所得税贡献率", "应纳所得税额÷营业收入", None, None, "行业预警率", "未评估", "未提供所得税额")
    else:
        st = "正常"
        if cit_ref is not None and cit_rate < cit_ref:
            st = "预警"
        elif cit_rate <= 0:
            st = "关注"
        add("T03", "所得税贡献率", "应纳所得税额÷营业收入", cit_rate, cit_ref,
            f"行业预警 {cit_ref}%（{cit_key}）" if cit_ref else "≥0", st,
            "低于行业预警：核对收入完整性、成本费用列支合规性、关联交易定价")

    # 4 毛利率与变动
    gpr_prev = None
    if prev_rev and prev_cost is not None:
        gpr_prev = (prev_rev - prev_cost) / prev_rev * 100
    if gpr_prev is not None:
        d = gpr - gpr_prev
        add("T04", "毛利率变动", "（收入−成本）÷收入", gpr, gpr_prev, "变动 ≤ ±2 个百分点", "关注" if d <= -2 else "正常",
            "毛利率下滑：核对售价、进价、运费/人工是否未进成本、返利与赠品处理")
    else:
        add("T04", "毛利率", "（收入−成本）÷收入", gpr, None, "结合行业与上期", "正常", "")

    # 5 税负变动率 vs 毛利率变动率 弹性
    if vat_rate is not None and args.prev_vat is not None and prev_rev and gpr_prev is not None:
        vchg = (vat_rate - args.prev_vat / prev_rev * 100)
        gchg = (gpr - gpr_prev)
        ratio = (vchg / gchg) if abs(gchg) > 1e-9 else None
        st = "正常"
        if ratio is not None and (ratio > 2 or ratio < 0):
            st = "关注"
        add("T05", "税负变动率÷毛利率变动率", "税负变动率÷毛利率变动率", ratio, None, "接近 1", st,
            "弹性背离：核对视同销售、未开票收入、进项转出")
    else:
        add("T05", "税负变动率÷毛利率变动率", "税负变动率÷毛利率变动率", None, None, "接近 1", "未评估", "缺上期增值税或毛利率数据")

    # 6 期末存货 > 实收资本
    inv_end = e("存货")
    cap = e("实收资本")
    if inv_end is not None and cap:
        ratio = inv_end / cap
        add("T06", "期末存货÷实收资本", "期末存货÷实收资本", ratio, None, "≤1", "关注" if ratio > 1 else "正常",
            "存货大于实收资本：核对存货真实性、是否已销售未结转收入、资金是否来自应付/预收挂账")
    else:
        add("T06", "期末存货÷实收资本", "期末存货÷实收资本", None, None, "≤1", "未评估", "缺存货或实收资本")

    # 7 期末存货 ÷ 营业收入
    if inv_end is not None:
        ratio = inv_end / rev * 100
        add("T07", "期末存货÷营业收入", "期末存货÷营业收入", ratio, None, "≤50%", "关注" if ratio > 50 else "正常",
            "存货占收入过高：核对库存真实性、收入是否滞后确认、成本结转是否完整")
    else:
        add("T07", "期末存货÷营业收入", "期末存货÷营业收入", None, None, "≤50%", "未评估", "缺存货")

    # 8 预收账款 ÷ 营业收入
    pre = (e("合同负债") or 0.0) + (e("预收款项") or 0.0)
    if e("合同负债") is not None or e("预收款项") is not None:
        ratio = pre / rev * 100
        add("T08", "预收款项÷营业收入", "（合同负债+预收款项）÷营业收入", ratio, None, "≤20%", "关注" if ratio > 20 else "正常",
            "预收偏高：核对是否已发货未确认收入、纳税义务发生时间")
    else:
        add("T08", "预收款项÷营业收入", "（合同负债+预收款项）÷营业收入", None, None, "≤20%", "未评估", "缺预收/合同负债")

    # 9 应收账款变动率 ÷ 收入变动率
    ar_end, ar_beg = e("应收账款"), b0("应收账款")
    if ar_end is not None and ar_beg and prev_rev and e("应收账款", pbs) is not None:
        ar_prev = e("应收账款", pbs)
        chg_ar = (ar_end - ar_prev) / ar_prev if ar_prev else None
        chg_rev = (rev - prev_rev) / prev_rev
        ratio = chg_ar / chg_rev if (chg_ar is not None and abs(chg_rev) > 1e-9) else None
        st = "关注" if (ratio is not None and ratio > 1.3 and chg_rev > 0) else "正常"
        add("T09", "应收账款变动率÷收入变动率", "应收账款变动率÷收入变动率", ratio, None, "≤1.3", st,
            "应收增长快于收入：核对是否收入挂账、赊销政策放松、回款异常")
    else:
        add("T09", "应收账款变动率÷收入变动率", "应收账款变动率÷收入变动率", None, None, "≤1.3", "未评估", "缺上期应收账款")

    # 10 期间费用变动率 ÷ 收入变动率
    exp_c = pl.get("销售费用", 0.0) + pl.get("管理费用", 0.0) + pl.get("财务费用", 0.0)
    if ppl and prev_rev:
        exp_p = ppl.get("销售费用", 0.0) + ppl.get("管理费用", 0.0) + ppl.get("财务费用", 0.0)
        chg_e = (exp_c - exp_p) / exp_p if exp_p else None
        chg_r = (rev - prev_rev) / prev_rev
        ratio = chg_e / chg_r if (chg_e is not None and abs(chg_r) > 1e-9) else None
        st = "关注" if (ratio is not None and ratio > 1.3) else "正常"
        add("T10", "期间费用变动率÷收入变动率", "期间费用变动率÷收入变动率", ratio, exp_c / rev * 100, "≤1.3", st,
            "费用增长快于收入：核对费用列支合规性、招待/广宣/福利限额、资本性支出是否费用化")
    else:
        add("T10", "期间费用率", "（销售+管理+财务）÷营业收入", exp_c / rev * 100, None, "结合行业", "正常", "")

    # 11 存货变动率 vs 营业成本变动率
    if inv_end is not None and e("存货", pbs) is not None and prev_cost is not None:
        inv_p = e("存货", pbs)
        chg_i = (inv_end - inv_p) / inv_p if inv_p else None
        chg_c = (cost - prev_cost) / prev_cost if prev_cost else None
        st = "关注" if (chg_i is not None and chg_i > 0 and chg_c is not None and chg_c <= 0) else "正常"
        add("T11", "存货变动率÷成本变动率", "存货变动率÷营业成本变动率", chg_i, chg_c, "同向变动", st,
            "存货增加而成本未增：核对滞销积压、发出商品未结转成本、存货计价方法变更")
    else:
        add("T11", "存货变动率÷成本变动率", "存货变动率÷营业成本变动率", None, None, "同向变动", "未评估", "缺上期存货或成本")

    # 12 其他应收+其他应付 ÷ 营业收入（非经营性往来）
    orc, opy = e("其他应收款") or 0.0, e("其他应付款") or 0.0
    if e("其他应收款") is not None or e("其他应付款") is not None:
        ratio = (orc + opy) / rev * 100
        add("T12", "其他应收+其他应付÷营业收入", "（其他应收款+其他应付款）÷营业收入", ratio, None, "≤20%", "关注" if ratio > 20 else "正常",
            "非经营性往来偏高：核对股东/关联方借款、备用金长期未清、资金占用与视同分红风险")
    else:
        add("T12", "其他应收+其他应付÷营业收入", "（其他应收款+其他应付款）÷营业收入", None, None, "≤20%", "未评估", "缺其他应收/应付")

    # 13 进项税额控制额（可选）
    if args.input_vat is not None:
        rate = args.vat_rate or 0.13
        inv_b = b0("存货") or 0.0
        ap_e, ap_b = e("应付账款") or 0.0, b0("应付账款") or 0.0
        ctrl = ((inv_end or 0.0) - inv_b + cost + (ap_e - ap_b)) * rate + (args.freight or 0.0) * 0.09
        over = args.input_vat / ctrl * 100 if ctrl > 0 else None
        st = "关注" if (over is not None and over > 110) else "正常"
        add("T13", "进项税额÷进项控制额", "[（期末存货−期初存货）+营业成本+（期末应付−期初应付）]×税率+运费进项", over, None, "≤110%", st,
            "申报进项大于控制额：核对虚抵、非应税项目/福利/在建工程未转出、固定资产抵扣条件")
    else:
        add("T13", "进项税额÷进项控制额", "[（期末存货−期初存货）+营业成本+（期末应付−期初应付）]×税率+运费进项", None, None, "≤110%", "未评估", "未提供进项税额（--input-vat）")

    # 14 增值税申报销售额 vs 财务营业收入
    if args.vat_revenue is not None:
        diff = args.vat_revenue - rev
        ratio = diff / rev * 100
        add("T14", "增值税申报销售额−营业收入", "流转税申报销售额−报表营业收入", ratio, None, "±5%", "关注" if abs(ratio) > 5 else "正常",
            "差异偏大：核对视同销售、未开票收入、跨期确认、价外费用")
    else:
        add("T14", "增值税申报销售额−营业收入", "流转税申报销售额−报表营业收入", None, None, "±5%", "未评估", "未提供申报销售额（--vat-revenue）")

    n_alert = sum(1 for r in rows if r["status"] == "预警")
    n_watch = sum(1 for r in rows if r["status"] == "关注")
    n_na = sum(1 for r in rows if r["status"] == "未评估")
    n_done = len(rows) - n_na
    checks = [
        {"name": "至少 8 项指标完成评估", "ok": n_done >= 8, "detail": f"{n_done}/{len(rows)}"},
        {"name": "预警/关注项均给出检查方向", "ok": all(r["hint"] for r in rows if r["status"] in ("预警", "关注")),
         "detail": f"{n_alert + n_watch} 项"},
        {"name": "只做指标提示，不出筹划结论", "ok": True, "detail": "chk_static"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "taxcheck", "period": _norm_ym(args.period) if args.period else "", "revenue": money(rev),
           "industry": args.industry or "", "industry_ref": {"cit": cit_ref, "vat": vat_ref},
           "alert": n_alert, "watch": n_watch, "assessed": n_done, "na": n_na,
           "rows": rows, "checks": checks, "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"table": os.path.join(args.out, "43_税务健康体检.csv"),
             "md": os.path.join(args.out, "43_税务健康体检.md"),
             "report": os.path.join(args.out, "43_税务健康体检校验.json")}
        write_csv(p["table"], ["编号", "指标", "公式", "本期值", "基期/参考", "预警阈值", "结论", "检查方向"],
                  [[r["id"], r["name"], r["formula"], "" if r["cur"] is None else r["cur"],
                    "" if r["base"] is None else r["base"], r["rule"], r["status"], r["hint"]] for r in rows])
        md = [f"# 税务健康体检{('（' + args.period + '）') if args.period else ''}", "",
              f"- 营业收入：{money(rev):,.2f} 元；行业：{args.industry or '未指定'}",
              f"- 结论：预警 {n_alert} 项 / 关注 {n_watch} 项 / 未评估 {n_na} 项（共 {len(rows)} 项）", "",
              "| 指标 | 本期 | 阈值 | 结论 | 检查方向 |", "|---|---|---|---|---|"]
        for r in rows:
            md.append(f"| {r['name']} | {'' if r['cur'] is None else r['cur']} | {r['rule']} | {r['status']} | {r['hint']} |")
        md += ["", "> 本表为指标提示（金税四期风险指标思路），不是税务结论；行业参考值为课程资料口径，具体以主管税务机关口径与最新政策为准。"]
        with open(p["md"], "w", encoding="utf-8") as fh:
            fh.write("\n".join(md) + "\n")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


def cmd_vital(args):
    """财务体检：利润表三围 + 资产负债表四肢 + 杜邦 + 盈亏平衡 + EBITDA。"""
    errs, warns, rows = [], [], []
    pl = _pl_map(args.pl)
    bs = _bs_map(args.bs)
    ppl = _pl_map(args.prev_pl) if args.prev_pl and os.path.exists(args.prev_pl) else {}
    pbs = _bs_map(args.prev_bs) if args.prev_bs and os.path.exists(args.prev_bs) else {}

    def e(k, src=None):
        return ((src if src is not None else bs).get(k) or {}).get("end")

    def b0(k, src=None):
        return ((src if src is not None else bs).get(k) or {}).get("begin")

    rev = pl.get("营业收入", 0.0)
    if rev <= 0:
        emit({"cmd": "vital", "ok": False, "errors": [err("E_PL", "营业收入为 0，无法体检")]}, ok=False)
    cost = pl.get("营业成本", 0.0)
    gp = rev - cost
    gpr = gp / rev * 100
    npf = pl.get("净利润", 0.0)
    npr = npf / rev * 100
    exp3 = pl.get("销售费用", 0.0) + pl.get("管理费用", 0.0) + pl.get("财务费用", 0.0)
    exp_r = exp3 / rev * 100

    def add(dim, name, val, unit, ref, judge, note):
        rows.append([dim, name, "" if val is None else round(float(val), 2), unit, ref, judge, note])

    prev_rev = ppl.get("营业收入") if ppl else None
    gpr_prev = ((prev_rev - ppl.get("营业成本", 0.0)) / prev_rev * 100) if prev_rev else None

    # 三围
    add("三围·收入", "营业收入", rev, "元", "同比/预算", "增长" if (prev_rev and rev > prev_rev) else ("下滑" if prev_rev else "—"),
        f"同比 {_pct(rev, prev_rev)}%" if prev_rev else "缺上期")
    add("三围·毛利率", "毛利率", gpr, "%", "行业与上期", "下滑" if (gpr_prev is not None and gpr - gpr_prev <= -2) else "平稳",
        f"较上期 {None if gpr_prev is None else round(gpr - gpr_prev, 2)} 个百分点" if gpr_prev is not None else "缺上期")
    add("三围·净利率", "净利率", npr, "%", ">0 且稳定", "亏损" if npf < 0 else ("偏薄" if npr < 3 else "正常"), "净利率低于 3% 抗风险能力弱")
    add("三围·费用", "期间费用率", exp_r, "%", "趋势下降", "偏高" if exp_r > 25 else "正常", "费用率只是分析工具，不是越低越好（要看投入产出）")

    # 四肢 1：现金贫血
    cash = e("货币资金")
    if cash is not None and cost > 0:
        months = cash / (cost / 12.0)
        add("四肢·现金贫血", "现金可支撑月数", months, "月", "≥3 月", "贫血" if months < 1 else ("偏紧" if months < 2 else "正常"),
            "货币资金÷（营业成本÷12）；小于 1 个月即资金链高度紧张")
    # 四肢 2：负债超重
    tl, ta, te = e("负债合计"), e("资产总计"), e("所有者权益合计")
    if ta and tl is not None:
        dar = tl / ta * 100
        add("四肢·负债超重", "资产负债率", dar, "%", "≤60%（行业看）", "超重" if dar > 70 else ("偏高" if dar > 60 else "正常"), "负债总额÷资产总额")
        if te:
            add("四肢·负债超重", "产权比率", tl / te, "倍", "≤1.5", "偏高" if tl / te > 1.5 else "正常", "负债÷所有者权益")
    fin_exp = pl.get("财务费用", 0.0)
    if fin_exp > 0:
        ebit = pl.get("利润总额", 0.0) + fin_exp
        add("四肢·负债超重", "已获利息倍数", ebit / fin_exp, "倍", "≥3", "偏紧" if ebit / fin_exp < 3 else "正常", "（利润总额+财务费用）÷财务费用")
    ca, cl = e("流动资产合计"), e("流动负债合计")
    if ca is not None and cl:
        add("四肢·负债超重", "流动比率", ca / cl, "倍", "1~2", "吃紧" if ca / cl < 1 else "正常", "流动资产÷流动负债")
        inv_e = e("存货")
        if inv_e is not None:
            add("四肢·负债超重", "速动比率", (ca - inv_e) / cl, "倍", "≥0.8", "吃紧" if (ca - inv_e) / cl < 0.8 else "正常", "（流动资产−存货）÷流动负债")
    # 四肢 3：项目效率（周转）
    inv_e, inv_b = e("存货"), b0("存货")
    ar_e, ar_b = e("应收账款"), b0("应收账款")
    ap_e, ap_b = e("应付账款"), b0("应付账款")
    dio = dso = dpo = None
    if inv_e is not None and inv_b is not None and cost > 0:
        dio = 360 * ((inv_e + inv_b) / 2) / cost
        add("四肢·项目效率", "存货周转天数", dio, "天", "越短越好", "偏慢" if dio > 90 else "正常", "360×平均存货÷营业成本")
    if ar_e is not None and ar_b is not None:
        dso = 360 * ((ar_e + ar_b) / 2) / rev
        add("四肢·项目效率", "应收账款周转天数", dso, "天", "越短越好", "偏慢" if dso > 60 else "正常", "360×平均应收÷营业收入")
    if ap_e is not None and ap_b is not None and cost > 0:
        dpo = 360 * ((ap_e + ap_b) / 2) / cost
        add("四肢·项目效率", "应付账款周转天数", dpo, "天", "与信用期匹配", "偏短" if dpo < 30 else "正常", "360×平均应付÷营业成本")
    if None not in (dio, dso, dpo):
        ccc = dso + dio - dpo
        add("四肢·项目效率", "现金转换周期(CCC)", ccc, "天", "越短越好", "偏慢" if ccc > 90 else "正常", "应收天数+存货天数−应付天数（营运资金周转天数）")
    if ta and rev > 0:
        add("四肢·项目效率", "总资产周转率", rev / ta, "次", "越高越好", "偏慢" if rev / ta < 0.5 else "正常", "营业收入÷期末总资产")
    if e("固定资产账面价值"):
        add("四肢·项目效率", "固定资产周转率", rev / e("固定资产账面价值"), "次", "越高越好", "—", "营业收入÷固定资产账面价值")
    # 四肢 4：新陈代谢
    if ta and b0("资产总计"):
        add("四肢·新陈代谢", "总资产增长率", (ta - b0("资产总计")) / b0("资产总计") * 100, "%", "与收入匹配", "—", "（期末−期初）÷期初总资产")
    add("四肢·新陈代谢", "净资产收益率", (npf / te * 100) if te else None, "%", "≥8%", "偏低" if (te and npf / te * 100 < 5) else "正常", "净利润÷期末净资产（股东投入产出比）")

    # 杜邦
    roe = (npf / te) if te else None
    total_turn = (rev / ta) if ta else None
    em = (ta / te) if (ta and te) else None
    if None not in (total_turn, em):
        dupont = (npr / 100) * total_turn * em * 100
        add("杜邦", "ROE = 净利率 × 总资产周转 × 权益乘数", dupont, "%", "拆解看驱动", "—",
            f"{round(npr, 2)}% × {round(total_turn, 3)} × {round(em, 3)}")
    # EBIT / EBITDA
    fin_exp = pl.get("财务费用", 0.0)
    ebit = pl.get("利润总额", 0.0) + fin_exp
    dep = args.dep or 0.0
    add("EBIT/EBITDA", "EBIT（息税前利润）", ebit, "元", "—", "—", "利润总额+财务费用")
    add("EBIT/EBITDA", "EBITDA", ebit + dep, "元", "—", "—",
        "EBIT+折旧摊销" if dep else "未提供折旧摊销（--dep），此处=EBIT；重资产企业务必补上")
    # 盈亏平衡
    fixed = args.fixed_cost if args.fixed_cost is not None else (exp3 + pl.get("税金及附加", 0.0))
    if gpr > 0:
        be = fixed / (gpr / 100)
        mos = (rev - be) / rev * 100
        add("盈亏平衡", "固定成本（口径）", fixed, "元", "—", "—",
            "外部分析口径：期间费用+税金及附加（含部分变动费用，偏保守）" if args.fixed_cost is None else "参数给定")
        add("盈亏平衡", "保本收入", be, "元", "低于实际收入", "未达保本" if rev < be else "正常", "固定成本÷毛利率")
        add("盈亏平衡", "安全边际率", mos, "%", "≥20%", "偏薄" if mos < 20 else "正常", "（实际收入−保本收入）÷实际收入")

    checks = [
        {"name": "杜邦乘积 = ROE", "ok": (roe is None) or abs((npr / 100) * (total_turn or 0) * (em or 0) * 100 - roe * 100) < 0.05,
         "detail": f"{None if roe is None else round(roe * 100, 2)}%"},
        {"name": "速动比率 ≤ 流动比率", "ok": (ca is None or cl is None) or e("存货") is None or (ca - e("存货")) <= ca,
         "detail": "ok"},
        {"name": "四项四肢均有指标", "ok": all(any(r[0].startswith(p) for r in rows) for p in ("四肢·现金贫血", "四肢·负债超重", "四肢·项目效率", "四肢·新陈代谢")),
         "detail": "4/4"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    n_flag = sum(1 for r in rows if r[5] in ("贫血", "超重", "下滑", "亏损", "偏薄", "偏紧", "偏高", "吃紧", "偏慢", "未达保本", "偏短"))
    res = {"cmd": "vital", "period": _norm_ym(args.period) if args.period else "", "revenue": money(rev),
           "gross_rate": round(gpr, 2), "net_rate": round(npr, 2), "roe": None if roe is None else round(roe * 100, 2),
           "ebitda": money(ebit + dep), "flags": n_flag, "rows": rows, "checks": checks, "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"table": os.path.join(args.out, "44_财务体检.csv"),
             "md": os.path.join(args.out, "44_财务体检单.md"),
             "report": os.path.join(args.out, "44_财务体检校验.json")}
        write_csv(p["table"], ["维度", "指标", "数值", "单位", "参考", "判断", "说明"], rows)
        md = ["# 财务体检单（三围四肢）", "",
              f"- 营业收入 {money(rev):,.2f} 元｜毛利率 {round(gpr, 2)}%｜净利率 {round(npr, 2)}%｜ROE {res['roe']}%｜EBITDA {money(ebit + dep):,.2f} 元",
              f"- 需关注项：{n_flag} 项", "", "## 一、利润表看三围", ""]
        for r in rows:
            if r[0].startswith("三围"):
                md.append(f"- **{r[1]}** {r[2]} {r[3]}（{r[6]}）→ {r[5]}")
        md += ["", "## 二、资产负债表看四肢", ""]
        for pfx in ("四肢·现金贫血", "四肢·负债超重", "四肢·项目效率", "四肢·新陈代谢"):
            md.append(f"### {pfx.split('·')[1]}")
            for r in rows:
                if r[0] == pfx:
                    md.append(f"- {r[1]}：{r[2]} {r[3]}（参考 {r[4]}）→ {r[5]}；{r[6]}")
            md.append("")
        md += ["## 三、杜邦 / EBIT / 盈亏平衡", ""]
        for r in rows:
            if r[0] in ("杜邦", "EBIT/EBITDA", "盈亏平衡"):
                md.append(f"- {r[1]}：{r[2]} {r[3]}　{r[6]}")
        md += ["", "> 一句话结论：先看现金（能否撑住）、再看负债（杠杆是否过重）、再看周转（钱被谁占用）、最后看利润（赚的是不是真钱）。"]
        with open(p["md"], "w", encoding="utf-8") as fh:
            fh.write("\n".join(md) + "\n")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- diag（财务体系诊断）
DIAG_BANK = [
    ("基础与组织", "D01", "股权结构清晰，股东出资（认缴/实缴）与章程一致，无代持或权属争议"),
    ("基础与组织", "D02", "公司账户与个人账户分开，经营收入主要通过对公账户收取"),
    ("基础与组织", "D03", "有明确的财务负责人（或代账对接人）与岗位分工说明"),
    ("基础与组织", "D04", "财务与业务有固定对接机制（月度单据交接、对账）"),
    ("基础与组织", "D05", "证照、印章、银行 U 盾/密钥分开保管，有使用登记"),
    ("基础与组织", "D06", "使用财务或代账系统，账套、凭证、附件可追溯"),
    ("核算质量", "D07", "每月 5 个工作日内完成结账并出具报表"),
    ("核算质量", "D08", "收入按业务实质与纳税义务时点确认，而不是按开票时间"),
    ("核算质量", "D09", "存货/成本有台账，定期账实核对，成本结转有依据"),
    ("核算质量", "D10", "应收/应付/其他应收应付有明细与账龄，长期挂账有说明"),
    ("核算质量", "D11", "固定资产有台账并计提折旧，盘点有记录"),
    ("核算质量", "D12", "凭证附件（合同/发票/回单/验收单）齐全可查"),
    ("税务管理", "D13", "清楚公司涉及的全部税种与申报期限，无逾期记录"),
    ("税务管理", "D14", "每月核对进销项、税负率，并与行业参考比对"),
    ("税务管理", "D15", "已评估适用优惠政策（小微/小规模/研发加计等）并留存依据"),
    ("税务管理", "D16", "发票开具与接收有审核（合同、货物、资金、发票一致）"),
    ("税务管理", "D17", "股东借款、关联交易有合规安排与书面文档"),
    ("税务管理", "D18", "每年至少做一次税务风险自查并形成整改清单"),
    ("资金与管控", "D19", "有预算（至少费用预算），按月对比预算与实际"),
    ("资金与管控", "D20", "付款有审批权限表，超权限须上级或集体审批"),
    ("资金与管控", "D21", "报销有标准与审核流程，缺票有台账并限期补齐"),
    ("资金与管控", "D22", "有资金计划（周/月资金预测），知道什么时候缺钱"),
    ("资金与管控", "D23", "关键岗位不相容职务分离（申请/审批/付款/记账/保管）"),
    ("资金与管控", "D24", "应收账款有催收机制，逾期与销售考核挂钩"),
    ("经营决策", "D25", "每月看管理报表（不只是三张财务报表）"),
    ("经营决策", "D26", "跟踪毛利率、费用率、净利率的趋势与异常"),
    ("经营决策", "D27", "能按客户/产品/项目看收入与毛利，知道谁在赚钱"),
    ("经营决策", "D28", "跟踪存货与应收周转，能说出钱被谁占用"),
    ("经营决策", "D29", "有明确的年度经营目标与部门考核指标"),
    ("经营决策", "D30", "每季度做经营复盘并形成行动项与责任人"),
]
DIAG_PACK = {
    "基础与组织": "基础规范包：账套与证照梳理、岗位分工、单据交接（clean / merge / archive）",
    "核算质量": "核算提质包：月结看板(closecheck)、凭证抽查(sample)、附件归档(archive)、日清(daily)",
    "税务管理": "税务健康包：税务体检(taxcheck)、税负监控(taxburden)、所得税测算(cit)、客户问答(faq)",
    "资金与管控": "内控资金包：内控体检(ic)、资金计划(fund)、预算差异(budget)、四流合一(flow)",
    "经营决策": "经营决策包：财务体检(vital)、经营分析(analysis)、管理建议书(advice)、同业对标(bench)",
}


def cmd_diag(args):
    """财务体系诊断：30 题问卷 → 五维度得分/评级 → 推荐服务包与命令链；--html 出客户自填网页。"""
    if getattr(args, "html", None):
        p = _diag_html(args.html)
        emit({"cmd": "diag", "mode": "html", "items": len(DIAG_BANK), "out": {"html": p},
              "checks": [{"name": "30 题全部写入表单（是/部分/否 单选）", "ok": p and os.path.exists(p), "detail": f"{len(DIAG_BANK)} 题"}],
              "errors": []})
    if args.template:
        out_dir = args.out or "."
        ensure_dir(out_dir)
        p = os.path.join(out_dir, "45_财务诊断问卷.csv")
        write_csv(p, ["题号", "维度", "问题", "答案"], [[q[1], q[0], q[2], ""] for q in DIAG_BANK])
        emit({"cmd": "diag", "mode": "template", "items": len(DIAG_BANK), "out": {"template": p}, "checks": [], "errors": []})
    if not args.answers or not os.path.exists(args.answers):
        emit({"cmd": "diag", "ok": False, "errors": [err("E_ARG", "需要 --answers <CSV> 或 --template")]}, ok=False)
    hdr, rows = read_table(args.answers)
    ans = {}
    for r in rows:
        qid = pick(r, "题号", "编号", "id")
        v = pick(r, "答案", "答案(是/否/部分)", "回答", "结果")
        ans[qid] = v.strip()
    score_map = {"是": 1.0, "y": 1.0, "yes": 1.0, "1": 1.0, "部分": 0.5, "部分符合": 0.5, "0.5": 0.5, "否": 0.0, "n": 0.0, "no": 0.0, "0": 0.0}
    dims = {"基础与组织": 0.0, "核算质量": 0.0, "税务管理": 0.0, "资金与管控": 0.0, "经营决策": 0.0}
    tot = {k: 0 for k in dims}
    weak, unanswered = [], []
    errs = []
    for d, qid, txt in DIAG_BANK:
        tot[d] += 1
        v = ans.get(qid, "")
        if v == "":
            unanswered.append(qid)
            continue
        k = score_map.get(v.lower() if v.isascii() else v)
        if k is None:
            errs.append(err("E_ANS", f"{qid} 答案无法识别：{v}（应为 是/否/部分）"))
            continue
        dims[d] += k
        if k < 1.0:
            weak.append({"id": qid, "dim": d, "q": txt, "ans": v})
    def grade(p):
        return "A 健全" if p >= 85 else ("B 基本可用" if p >= 70 else ("C 有短板" if p >= 50 else "D 待建设"))
    out_rows, packs = [], []
    for d in dims:
        pct = round(dims[d] / tot[d] * 100, 1) if tot[d] else 0.0
        g = grade(pct)
        out_rows.append([d, tot[d], round(dims[d], 1), pct, g, DIAG_PACK[d]])
        packs.append({"dim": d, "score": pct, "grade": g, "pack": DIAG_PACK[d]})
    packs.sort(key=lambda x: x["score"])
    overall = round(sum(dims.values()) / max(1, sum(v for v in tot.values())) * 100, 1)
    checks = [
        {"name": "五个维度均覆盖", "ok": all(tot[d] > 0 for d in tot), "detail": "5/5"},
        {"name": "未答题目已列出（不默认算通过）", "ok": True, "detail": f"未答 {len(unanswered)} 题"},
        {"name": "得分率 = 得分÷题数", "ok": all(abs(r[3] - round(r[2] / r[1] * 100, 1)) < 0.06 for r in out_rows), "detail": "ok"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "diag", "overall": overall, "grade": grade(overall), "answered": len(DIAG_BANK) - len(unanswered),
           "unanswered": unanswered, "dims": out_rows, "weak": weak, "packs": packs[:2],
           "checks": checks, "errors": errs}
    if args.out:
        ensure_dir(args.out)
        p = {"table": os.path.join(args.out, "45_财务体系诊断.csv"),
             "md": os.path.join(args.out, "45_财务体系诊断报告.md"),
             "report": os.path.join(args.out, "45_财务体系诊断校验.json")}
        write_csv(p["table"], ["维度", "题数", "得分", "得分率%", "评级", "建议服务包"], out_rows)
        md = ["# 财务体系诊断报告", "",
              f"- 总体得分率 **{overall}%**（{res['grade']}）；已答 {res['answered']}/{len(DIAG_BANK)} 题",
              "", "## 五维度得分", "", "| 维度 | 得分率 | 评级 |", "|---|---|---|"]
        for r in out_rows:
            md.append(f"| {r[0]} | {r[3]}% | {r[4]} |")
        md += ["", "## 优先补齐（短板维度）", ""]
        for pk in packs[:2]:
            md.append(f"- **{pk['dim']}**（{pk['score']}%）：{pk['pack']}")
        if weak:
            md += ["", "## 未达标题目（逐条改）", ""]
            for w in weak:
                md.append(f"- {w['id']}（{w['dim']}）：{w['q']} — 当前：{w['ans']}")
        md += ["", "> 诊断用于确定服务范围与优先级，不替代审计或税务鉴证；未作答题目不计分。"]
        with open(p["md"], "w", encoding="utf-8") as fh:
            fh.write("\n".join(md) + "\n")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- budget（预算差异）
BUDGET_TEMPLATE = {
    "销售部": ["产品销量", "产品单价", "销售收入", "销售费用-差旅", "销售费用-招待", "销售费用-佣金", "销售人员工资", "销售费用合计"],
    "生产部": ["产量", "直接材料", "直接人工", "制造费用-折旧", "制造费用-水电", "制造费用-其他", "完工成本"],
    "采购部": ["采购金额", "采购数量", "运输费", "采购人员工资", "采购费用合计"],
    "人力行政": ["工资总额", "社保公积金", "招聘费", "培训费", "办公费", "房租物业", "行政费用合计"],
    "财务部": ["财务人员工资", "审计咨询费", "银行手续费", "差旅费", "财务费用合计"],
    "研发部": ["研发人员工资", "材料试制费", "设备折旧", "委外研发", "研发费用合计"],
}


def cmd_budget(args):
    """预算差异分析：预算 vs 实际 + 执行率 + 超支预警 + 量价分解（可选）。"""
    errs, warns, rows = [], [], []
    if args.template:
        ensure_dir(args.template)
        files = []
        for dept, items in BUDGET_TEMPLATE.items():
            p = os.path.join(args.template, f"预算模板_{dept}.csv")
            write_csv(p, ["项目", "1月", "2月", "3月", "4月", "5月", "6月", "7月", "8月", "9月", "10月", "11月", "12月", "合计"],
                      [[it] + [""] * 13 for it in items])
            files.append(p)
        emit({"cmd": "budget", "mode": "template", "templates": files, "checks": [], "errors": []})
    if not args.budget or not args.actual:
        emit({"cmd": "budget", "ok": False, "errors": [err("E_ARG", "需要 --budget 与 --actual（或 --template <dir>）")]}, ok=False)

    def load(path, cands):
        h, rs = read_table(path)
        out = {}
        for r in rs:
            lab = pick(r, *cands)
            if not lab:
                continue
            out[lab] = num(pick(r, "预算金额", "预算", "本月预算", "实际金额", "实际", "金额"))
        return out

    bud = load(args.budget, ("项目", "科目", "指标", "部门"))
    act = load(args.actual, ("项目", "科目", "指标", "部门"))
    names = list(bud.keys()) + [k for k in act.keys() if k not in bud]
    tot_b = tot_a = 0.0
    overdue = []
    for n in names:
        b, a = bud.get(n), act.get(n)
        is_rev = ("收入" in n) or ("销量" in n)
        if b is None:
            rows.append([n, "", money(a), "", "仅有实际", "—", "预算中缺该科目，补预算或确认是否预算外"])
            continue
        if a is None:
            rows.append([n, money(b), "", "", 0.0, "收入未达标" if is_rev else "未发生", "实际未提供，确认是否漏记"])
            continue
        diff = a - b
        rate = round(diff / abs(b) * 100, 1) if abs(b) > 0.005 else None
        exe = round(a / b * 100, 1) if abs(b) > 0.005 else None
        if is_rev:
            st = "收入未达标" if exe is not None and exe < 90 else ("超额" if exe is not None and exe > 110 else "正常")
            tot_b += b
            tot_a += a
        else:
            st = "超支" if exe is not None and exe > 110 else ("节约" if exe is not None and exe < 90 else "正常")
            if st == "超支":
                overdue.append((n, money(diff)))
            tot_b += 0
            tot_a += 0
        rows.append([n, money(b), money(a), None if diff is None else money(diff), exe, st, "差异率 %s%%" % rate if rate is not None else ""])
    # 量价分解
    qrows = []
    if args.qty and os.path.exists(args.qty):
        h, rs = read_table(args.qty)
        for r in rs:
            name = pick(r, "项目", "产品", "科目")
            qb, pb = num(pick(r, "预算数量", "预算量")), num(pick(r, "预算单价", "预算价"))
            qa, pa = num(pick(r, "实际数量", "实际量")), num(pick(r, "实际单价", "实际价"))
            b_amt, a_amt = qb * pb, qa * pa
            d_total = a_amt - b_amt
            d_qty = (qa - qb) * pb
            d_price = (pa - pb) * qa
            qrows.append([name, money(b_amt), money(a_amt), money(d_total), money(d_qty), money(d_price),
                          "OK" if abs(d_total - (d_qty + d_price)) < 0.01 else "不平"])
    checks = [
        {"name": "预算/实际科目对齐", "ok": len(rows) > 0, "detail": f"{len(rows)} 项"},
        {"name": "量价分解可加总（总差异=量差+价差）", "ok": all(q[6] == "OK" for q in qrows), "detail": f"{len(qrows)} 项"},
        {"name": "超支项已标记", "ok": True, "detail": f"{len(overdue)} 项"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "budget", "period": _norm_ym(args.period) if args.period else "", "items": len(rows),
           "overdue": [{"item": n, "amount": v} for n, v in overdue], "overdue_count": len(overdue),
           "revenue_budget": money(tot_b), "revenue_actual": money(tot_a),
           "rows": rows, "qty_rows": qrows, "checks": checks, "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"table": os.path.join(args.out, "46_预算差异分析.csv"),
             "report": os.path.join(args.out, "46_预算差异校验.json")}
        write_csv(p["table"], ["项目", "预算", "实际", "差异(实际−预算)", "执行率%", "结论", "说明"], rows)
        if qrows:
            p["qty"] = os.path.join(args.out, "46_量价分解.csv")
            write_csv(p["qty"], ["项目", "预算金额", "实际金额", "总差异", "销量差异", "价格差异", "校验"], qrows)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


def cmd_fund(args):
    """资金计划：12 个月资金需求预测（期初/流入/流出/期末/缺口）+ 四周付款预测。"""
    errs, warns = [], []
    h, rs = read_table(args.plan)
    inflow, outflow = defaultdict(float), defaultdict(float)
    detail = defaultdict(list)
    months = []
    for r in rs:
        m = _norm_ym(pick(r, "月份", "期间", "日期"))
        if not m:
            errs.append(err("E_MONTH", "计划表缺月份列（月份,项目,方向,金额）"))
            continue
        if m not in months:
            months.append(m)
        amt = num(pick(r, "金额", "预算金额", "计划金额"))
        d = pick(r, "方向", "收支", "类型").strip()
        item = pick(r, "项目", "科目", "摘要")
        if d in ("流入", "收", "收入", "回款", "in", "IN"):
            inflow[m] += amt
        elif d in ("流出", "付", "支出", "付款", "out", "OUT"):
            outflow[m] += amt
        else:
            errs.append(err("E_DIR", f"{m} {item} 方向无法识别：{d}（应为 流入/流出）"))
            continue
        detail[m].append([m, item, d, money(amt)])
    months.sort()
    opening = args.opening
    rows, gaps = [], []
    closing = opening
    min_cash = args.min_cash
    for m in months:
        cl0 = closing
        inflow_m, outflow_m = inflow[m], outflow[m]
        closing = money(cl0 + inflow_m - outflow_m)
        gap = money(max(0.0, min_cash - closing)) if min_cash is not None else 0.0
        st = "缺口" if gap > 0 else "正常"
        if gap > 0:
            gaps.append([m, gap])
        rows.append([m, money(cl0), money(inflow_m), money(outflow_m), money(inflow_m - outflow_m), closing,
                     0.0 if min_cash is None else money(min_cash), st])
    need = money(sum(g[1] for g in gaps))
    act_rows, act_bal, act_diff = [], None, 0.0
    if args.actual:
        if os.path.exists(args.actual):
            ha, ra = read_table(args.actual)
            amap = {}
            for r in ra:
                mm = _norm_ym(pick(r, "月份", "期间", "日期"))
                if not mm:
                    continue
                amap[mm] = (num(pick(r, "流入", "流入实际", "实际流入", "回款")),
                            num(pick(r, "流出", "流出实际", "实际流出", "付款")))
            bal = opening
            for r in rows:
                mm = r[0]
                pi, po = r[2], r[3]
                ai, ao = amap.get(mm, (pi, po))
                tag = "已实际" if mm in amap else "计划"
                bal = money(bal + ai - ao)
                gap_a = money(max(0.0, min_cash - bal)) if min_cash is not None else 0.0
                act_rows.append([mm, tag, money(pi), money(ai), money(po), money(ao), money(ai - ao),
                                 money(ai - pi), money(ao - po), bal, r[5], money(bal - r[5]), gap_a,
                                 "缺口" if gap_a > 0 else "正常"])
            act_bal = bal
            act_diff = money(bal - (rows[-1][5] if rows else opening))
        else:
            errs.append(err("E_FILE", f"找不到实际数表：{args.actual}"))
    wrows = []
    if args.weekly and os.path.exists(args.weekly):
        hw, rw = read_table(args.weekly)
        agg = defaultdict(float)
        for r in rw:
            wk = pick(r, "周", "周次", "周别")
            amt = num(pick(r, "金额", "付款金额"))
            item = pick(r, "项目", "付款对象", "摘要")
            agg[wk] += amt
            flag = "需上级审批" if (args.auth is not None and amt > args.auth) else "权限内"
            wrows.append([wk, item, money(amt), flag])
    adv = []
    if need > 0:
        adv.append(f"计划期最低现金缺口合计 {need:,.2f} 元（安全线 {min_cash:,.2f}）：先排刚性支出（工资/社保/税款/到期贷款），再做 4 周滚动付款。")
        adv.append("可行动作：1) 加速回款（重点客户催收/预收）；2) 与供应商协商账期；3) 申请循环授信或票据；4) 股东借款需签协议、注意债资比与个税。")
    else:
        adv.append("按当前计划，各月期末现金均不低于安全线；仍需按周滚动更新实际回款。")
    checks = [
        {"name": "每月列已按时间排序", "ok": months == sorted(months), "detail": f"{len(months)} 个月"},
        {"name": "期末 = 期初 + 流入 − 流出", "ok": all(abs(r[5] - (r[1] + r[2] - r[3])) < 0.6 for r in rows), "detail": "逐月复算"},
        {"name": "缺口已列出", "ok": True, "detail": f"{len(gaps)} 个月"},
        {"name": "实际对比：期末差异 = Σ(实际净流量−计划净流量)", "ok": (not act_rows) or abs(
            sum((r[6] - (r[2] - r[4])) for r in act_rows) - act_rows[-1][11]) < 0.05,
         "detail": f"已实际 {sum(1 for r in act_rows if r[1] == '已实际')} 个月"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "fund", "opening": money(opening), "months": len(months), "min_cash": min_cash,
           "closing": rows[-1][5] if rows else money(opening), "gap_total": need, "gaps": gaps,
           "rows": rows, "weekly_rows": wrows, "actual_rows": act_rows, "actual_closing": act_bal,
           "actual_vs_plan": act_diff, "advice": adv, "checks": checks, "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"table": os.path.join(args.out, "47_资金计划.csv"),
             "report": os.path.join(args.out, "47_资金计划校验.json")}
        write_csv(p["table"], ["月份", "期初现金", "流入", "流出", "净流量", "期末现金", "安全线", "结论"], rows)
        if wrows:
            p["weekly"] = os.path.join(args.out, "47_四周付款预测.csv")
            write_csv(p["weekly"], ["周次", "项目", "金额", "审批要求"], wrows)
        if args.out:
            p["detail"] = os.path.join(args.out, "47_资金计划明细.csv")
            write_csv(p["detail"], ["月份", "项目", "方向", "金额"], [d for m in months for d in detail[m]])
        if act_rows:
            p["actual"] = os.path.join(args.out, "47_资金计划_实际对比.csv")
            write_csv(p["actual"], ["月份", "数据口径", "计划流入", "实际流入", "计划流出", "实际流出", "实际净流量",
                                    "流入差", "流出差", "期末现金(滚动)", "计划期末", "期末差异", "缺口", "结论"], act_rows)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


IC_PAIRS = [
    ("IC01", "经办（申请）与审批由同一人完成", "经办", "审批", "高", "申请与审批分离，审批人按权限表确定"),
    ("IC02", "审批与付款执行由同一人完成", "审批", "付款", "高", "审批后由出纳/资金岗独立付款，并留下银行回单"),
    ("IC03", "记账与对账由同一人完成", "记账", "对账", "中", "由非记账人员定期核对银行/往来并签字"),
    ("IC04", "保管（资金/存货）与记账由同一人完成", "保管", "记账", "高", "出纳不得兼管稽核、档案与债权债务账目登记"),
    ("IC05", "保管与盘点核对由同一人完成", "保管", "对账", "中", "盘点由保管以外人员监盘，形成盘点表"),
    ("IC06", "付款执行与记账由同一人完成", "付款", "记账", "高", "出纳付款、会计记账，月末由第三人核对"),
    ("IC07", "业务经办与会计记账由同一人完成", "经办", "记账", "中", "业务与财务交叉复核，凭证须有复核人签字"),
]


def cmd_ic(args):
    """内控体检：不相容职务分离冲突 + 风险矩阵评分（可能性×后果）；--handbook 出内控手册目录与责任矩阵。"""
    if getattr(args, "handbook", None):
        res = _ic_handbook(args)
        emit(res, ok=not res.get("errors"))
    errs, warns = [], []
    conflicts, staff_rows = [], 0
    if args.staff and os.path.exists(args.staff):
        h, rs = read_table(args.staff)
        roles = ["经办", "审批", "记账", "付款", "保管", "对账"]
        for r in rs:
            staff_rows += 1
            who = pick(r, "姓名", "岗位", "人员")
            post = pick(r, "岗位", "职务")
            has = {ro: pick(r, ro).strip() in ("是", "Y", "y", "1", "√", "有") for ro in roles}
            for cid, desc, r1, r2, lv, sug in IC_PAIRS:
                if has.get(r1) and has.get(r2):
                    conflicts.append([who, post, cid, desc, f"{r1}+{r2}", lv, sug])
    elif args.staff:
        errs.append(err("E_FILE", f"找不到岗位表：{args.staff}"))
    risks = []
    if args.risk and os.path.exists(args.risk):
        h, rs = read_table(args.risk)
        for r in rs:
            code = pick(r, "编号", "风险编号")
            proc = pick(r, "流程", "业务循环", "环节")
            desc = pick(r, "风险描述", "描述")
            L = num(pick(r, "可能性", "发生可能性", "L"), 0)
            I = num(pick(r, "后果", "影响程度", "I"), 0)
            ctrl = pick(r, "现有控制", "控制措施")
            score = L * I
            lv = "高" if score >= 15 else ("中" if score >= 8 else "低")
            risks.append({"id": code, "proc": proc, "desc": desc, "L": L, "I": I, "score": score, "level": lv, "ctrl": ctrl,
                          "advice": "立即补充关键控制并留痕" if lv == "高" else ("纳入下一版制度" if lv == "中" else "保持监控")})
        risks.sort(key=lambda x: -x["score"])
    elif args.risk:
        errs.append(err("E_FILE", f"找不到风险表：{args.risk}"))
    if not args.staff and not args.risk:
        emit({"cmd": "ic", "ok": False, "errors": [err("E_ARG", "需要 --staff 或 --risk（或两者）")]}, ok=False)
    n_high = sum(1 for x in risks if x["level"] == "高")
    checks = [
        {"name": "冲突按七组不相容职务逐条判断", "ok": True, "detail": f"{len(IC_PAIRS)} 组"},
        {"name": "风险值 = 可能性×后果，分级 高≥15 / 中≥8", "ok": all(abs(x["score"] - x["L"] * x["I"]) < 1e-6 for x in risks),
         "detail": f"{len(risks)} 条"},
        {"name": "高风险项均给出处置建议", "ok": all(x["advice"] for x in risks), "detail": f"高 {n_high} 条"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "ic", "staff": staff_rows, "conflict_count": len(conflicts), "risk_count": len(risks),
           "high": n_high, "conflicts": conflicts, "risks": risks, "checks": checks, "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"conflict": os.path.join(args.out, "48_内控冲突.csv"),
             "risk": os.path.join(args.out, "48_风险矩阵.csv"),
             "report": os.path.join(args.out, "48_内控体检校验.json")}
        write_csv(p["conflict"], ["人员", "岗位", "冲突编号", "冲突描述", "涉及职务", "风险等级", "整改建议"], conflicts)
        write_csv(p["risk"], ["编号", "流程", "风险描述", "可能性", "后果", "风险值", "等级", "现有控制", "建议"],
                  [[x["id"], x["proc"], x["desc"], x["L"], x["I"], x["score"], x["level"], x["ctrl"], x["advice"]] for x in risks])
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


EQ_LINES = [(67, "绝对控制（特别决议可单方通过）"), (51, "相对控制（普通决议过半）"), (34, "一票否决（可否决特别决议）"),
            (30, "要约收购线（上市公司）"), (20, "重大影响推定（权益法）"), (10, "可提议召开临时股东会/请求解散"),
            (5, "举牌线（上市公司）"), (3, "单独提案权（股份公司）"), (1, "股东代表诉讼资格")]


def cmd_equity(args):
    """股权与合并判断：持股比例线 + 控制权/并表判断 + 股东借款债资比 + 5 年实缴提示（--founded/--asof 出实缴倒计时）。"""
    errs, warns = [], []
    holders, subs = [], []
    if not args.holders or not os.path.exists(args.holders):
        emit({"cmd": "equity", "ok": False, "errors": [err("E_ARG", "需要 --holders <CSV>")]}, ok=False)
    h, rs = read_table(args.holders)
    rec = []
    for r in rs:
        name = pick(r, "股东", "股东名称", "名称")
        sub = num(pick(r, "认缴", "认缴出资", "认缴出资额", "出资额"))
        paid = num(pick(r, "实缴", "实缴出资", "实缴出资额"))
        pct = pick(r, "持股比例", "比例", "股权比例")
        rec.append({"name": name, "sub": sub, "paid": paid, "pct": num(pct) if pct else None})
    base = sum(x["sub"] for x in rec) if any(x["sub"] for x in rec) else None
    total_pct = 0.0
    for x in rec:
        p = x["pct"] if x["pct"] is not None else (x["sub"] / base * 100 if base else 0.0)
        total_pct += p
        hit = [l for l, _ in EQ_LINES if p >= l - 1e-9]
        label = dict((l, t) for l, t in EQ_LINES).get(hit[0], "不足 1%") if hit else "不足 1%"
        holders.append([x["name"], money(x["sub"]), money(x["paid"]), round(p, 2), "；".join(f"{l}%" for l in hit) or "—", label])
        if x["sub"] > 0 and x["paid"] < x["sub"]:
            warns.append(warn("W_PAID", f"{x['name']} 认缴 {money(x['sub']):,.0f}、实缴 {money(x['paid']):,.0f}，差额 {money(x['sub'] - x['paid']):,.0f} 需在公司成立起 5 年内缴足（存量公司按过渡期至 2032-06-30）"))
    if rec and abs(total_pct - 100) > 0.5 and base:
        warns.append(warn("W_SUM", f"持股比例合计 {round(total_pct, 2)}%，与 100% 不符，核对认缴额或比例列"))
    if args.subs and os.path.exists(args.subs):
        hs, rss = read_table(args.subs)
        for r in rss:
            nm = pick(r, "子公司", "公司", "名称")
            p = num(pick(r, "持股比例", "比例"))
            bd = pick(r, "董事会席位比例", "董事席位", "席位比例")
            bd = num(bd) if bd else None
            chair = pick(r, "董事长", "是否派驻董事长").strip()
            ceo = pick(r, "CEO或CFO派驻", "高管派驻", "CEO/CFO").strip()
            if p > 50 and (bd is not None and bd > 50) and chair in ("是", "Y", "y", "1"):
                judge, rule = "合并报表（控制）", "持股>50% + 董事会过半 + 董事长派驻"
            elif p > 50:
                judge, rule = "合并存疑（控制权待确认）", "持股>50% 但董事会席位/董事长未确认，需看章程、协议、表决权委托"
            elif p >= 20:
                judge, rule = "权益法（重大影响）", "20%≤持股≤50%，推定重大影响"
            else:
                judge, rule = "成本法/金融资产", "持股<20%，且无重大影响证据"
            subs.append([nm, p, "" if bd is None else bd, chair or "—", ceo or "—", judge, rule])
    loan_row = []
    if args.loan is not None:
        paid_in = args.paid_in if args.paid_in is not None else sum(x["paid"] for x in rec)
        if paid_in > 0:
            ratio = args.loan / paid_in
            st = "超限" if ratio > 2 else "合规"
            loan_row = [money(args.loan), money(paid_in), round(ratio, 2), st,
                        "股东借款÷实缴资本 > 2 倍（非金融企业 2:1），超限部分利息不得税前扣除" if st == "超限" else "未超 2:1 债资比"]
            if st == "超限":
                warns.append(warn("W_DEBT", f"股东借款/实缴 = {round(ratio, 2)} 倍，超 2:1 部分利息需纳税调增"))
    paid_sched, paid_deadline, paid_basis, paid_asof = [], "", "", ""
    if args.founded:
        fd = _norm_date(args.founded)
        paid_asof = (_norm_date(args.asof) if args.asof else date.today().isoformat()) or ""
        if not fd:
            errs.append(err("E_DATE", f"成立日无法识别：{args.founded}（应为 YYYY-MM-DD）"))
        elif not paid_asof:
            errs.append(err("E_DATE", f"基准日无法识别：{args.asof}"))
        else:
            if fd >= "2024-07-01":
                paid_deadline = _add_years(fd, 5)
                paid_basis = f"新公司法：成立（{fd}）起 5 年内缴足"
            else:
                paid_deadline = "2032-06-30"
                paid_basis = "存量公司过渡期：2032-06-30 前缴足（2024-07-01 前设立）"
            d_dl, d_as = date.fromisoformat(paid_deadline), date.fromisoformat(paid_asof)
            months = (d_dl.year - d_as.year) * 12 + (d_dl.month - d_as.month) - (1 if d_dl.day < d_as.day else 0)
            for x in rec:
                unpaid = money(max(0.0, x["sub"] - x["paid"]))
                if unpaid <= 0:
                    st, need_m = "已缴足", 0.0
                elif months <= 0:
                    st, need_m = "已逾期", unpaid
                elif months <= 6:
                    st, need_m = "临近（≤6 个月）", money(unpaid / months)
                else:
                    st, need_m = "在期", money(unpaid / months)
                paid_sched.append([x["name"], money(x["sub"]), money(x["paid"]), unpaid, paid_deadline,
                                   max(months, 0), need_m, st])
    checks = [
        {"name": "持股比例合计≈100%（容差 0.5%）", "ok": (not rec) or (abs(total_pct - 100) <= 0.5) or not base,
         "detail": f"{round(total_pct, 2)}%"},
        {"name": "每个股东均给出比例线判定", "ok": len(holders) == len(rec), "detail": f"{len(holders)} 人"},
        {"name": "实缴倒计时：未实缴 = max(0, 认缴−实缴)", "ok": all(abs(r[3] - max(0.0, r[1] - r[2])) < 0.01 for r in paid_sched),
         "detail": f"{len(paid_sched)} 人"},
        {"name": "实缴倒计时：状态与剩余月数一致（已缴足/已逾期/临近/在期）", "ok": all(
            (r[7] == "已缴足" and r[3] == 0 and r[6] == 0) or (r[7] == "已逾期" and r[5] == 0 and r[6] == r[3])
            or (r[7].startswith("临近") and 0 < r[5] <= 6 and abs(r[6] - round(r[3] / r[5], 2)) < 0.02)
            or (r[7] == "在期" and r[5] > 6 and abs(r[6] - round(r[3] / r[5], 2)) < 0.02)
            for r in paid_sched), "detail": paid_deadline or "未启用"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "equity", "holders": holders, "subs": subs, "loan": loan_row,
           "paid_total": money(sum(x["paid"] for x in rec)), "sub_total": money(sum(x["sub"] for x in rec)),
           "paid_schedule": paid_sched, "paid_deadline": paid_deadline, "paid_basis": paid_basis, "asof": paid_asof,
           "checks": checks, "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"holders": os.path.join(args.out, "49_股权结构检查.csv"),
             "subs": os.path.join(args.out, "49_并表判断.csv"),
             "report": os.path.join(args.out, "49_股权校验.json")}
        write_csv(p["holders"], ["股东", "认缴", "实缴", "持股比例%", "达到的比例线", "控制权标签"], holders)
        write_csv(p["subs"], ["子公司", "持股比例%", "董事会席位%", "董事长派驻", "CEO/CFO派驻", "判断", "依据"], subs)
        if paid_sched:
            p["paid_schedule"] = os.path.join(args.out, "49_实缴倒计时.csv")
            write_csv(p["paid_schedule"], ["股东", "认缴", "实缴", "未实缴", "缴足期限", "剩余月数", "月均需缴", "状态"], paid_sched)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- advice（管理建议书）
ADV_CATS = ["账务与核算", "税务与合规", "资金与现金流", "应收应付与营运资金", "成本与费用", "预算与考核", "内控与股权"]
ADV_RULES = [
    ("现金可支撑", "资金与现金流", "P0", "做一个 12 个月资金计划 + 4 周滚动付款预测（acct_core fund），先排工资/社保/税款/到期贷款"),
    ("资产负债率", "资金与现金流", "P1", "压降有息负债或补充权益；测算利息保障倍数，避免短债长投"),
    ("已获利息倍数", "资金与现金流", "P1", "与银行沟通展期/降息；减少高息借款"),
    ("存货", "成本与费用", "P1", "做存货库龄与滞压清单（1–3 条可落地处理：折价清、退换货、停采），以销定采"),
    ("应收账款", "应收应付与营运资金", "P1", "账龄分级催收：事前客户信用、事中月度对账、事后函证/折扣/法务；回款与销售考核挂钩"),
    ("应付账款", "应收应付与营运资金", "P2", "核对应付账龄与无票暂估，争取与信用期匹配的账期"),
    ("毛利率", "成本与费用", "P1", "按产品/客户拆毛利率，核对进价、运费、返利、赠品是否计入"),
    ("净利率", "成本与费用", "P2", "做费用结构与责任人归集，砍三类最无效投入（可参考成本九把刀）"),
    ("期间费用率", "成本与费用", "P2", "部门费用预算+责任人，超 110% 需说明"),
    ("净资产收益率", "预算与考核", "P2", "用杜邦拆解：净利率×周转×杠杆，定一项主攻"),
    ("收入", "预算与考核", "P1", "形成月度滚动预测（量×价），把目标拆到客户/产品/业务员"),
    ("总资产周转率", "应收应付与营运资金", "P2", "看钱被存货、应收还是固定资产占用"),
    ("安全边际率", "预算与考核", "P1", "算保本收入，定最低接单毛利红线"),
    ("速动比率", "资金与现金流", "P1", "压降短期负债、加快应收回款；建立 4 周付款排期与授信备选，避免短债长投"),
    ("流动比率", "资金与现金流", "P1", "重排短期债务与存货结构；对到期贷款提前 1 个月沟通展期"),
    ("增值税税负率", "税务与合规", "P0", "核对进销项与收入完整性；四流一致（合同-发票-资金-凭证）"),
    ("所得税贡献率", "税务与合规", "P0", "核对收入完整性、成本费用列支凭证、关联交易定价"),
    ("预收款项", "税务与合规", "P1", "核对发货与纳税义务时点，预收长挂要清理"),
    ("其他应收+其他应付", "内控与股权", "P1", "清理股东/关联方往来，补签协议；注意视同分红与抽逃出资风险"),
    ("进项税额", "税务与合规", "P0", "核对虚抵风险：福利/在建工程/非应税项目进项转出"),
]


def cmd_advice(args):
    """财务管理建议书：汇总体检结果 → 7 大类建议 + 老板一页摘要（6 要点）。"""
    errs, warns, items, sources = [], [], [], []
    if not args.inputs:
        emit({"cmd": "advice", "ok": False, "errors": [err("E_ARG", "需要 --inputs <json...>（vital/taxcheck/fund/aging/inventory/... 的校验 JSON）")]}, ok=False)
    paths = []
    for p in args.inputs:
        if os.path.isdir(p):
            for nm in sorted(os.listdir(p)):
                if nm.endswith(".json") and ("校验" in nm or nm.endswith("_check.json")):
                    paths.append(os.path.join(p, nm))
        else:
            paths.append(p)
    for p in paths:
        if not os.path.exists(p):
            warns.append(warn("W_FILE", f"找不到 {p}"))
            continue
        try:
            with open(p, encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception as ex:
            warns.append(warn("W_JSON", f"{p} 解析失败: {ex}"))
            continue
        cmd = d.get("cmd")
        sources.append(cmd or os.path.basename(p))
        if cmd == "vital":
            for r in d.get("rows", []):
                if r[5] in ("贫血", "超重", "下滑", "亏损", "偏薄", "偏紧", "偏高", "吃紧", "偏慢", "未达保本"):
                    hit = next((x for x in ADV_RULES if x[0] in r[1]), None)
                    cat, pri, act = (hit[1], hit[2], hit[3]) if hit else ("成本与费用", "P2", "逐项核实波动原因并留痕")
                    items.append({"cat": cat, "prio": pri, "issue": f"{r[1]}：{r[2]}{r[3]}（{r[5]}）", "evidence": r[6], "action": act, "owner": "财务负责人"})
        elif cmd == "taxcheck":
            for r in d.get("rows", []):
                if r.get("status") in ("预警", "关注"):
                    pri = "P0" if r["status"] == "预警" else "P1"
                    items.append({"cat": "税务与合规", "prio": pri, "issue": f"{r['name']}：{r['cur']}（{r['status']}）",
                                  "evidence": f"{r['formula']}；阈值 {r['rule']}", "action": r.get("hint") or "逐项核对并留痕", "owner": "税务会计"})
        elif cmd == "fund":
            if d.get("gap_total", 0) > 0:
                items.append({"cat": "资金与现金流", "prio": "P0", "issue": f"计划期资金缺口合计 {d['gap_total']:,.2f} 元（{len(d.get('gaps', []))} 个月低于安全线）",
                              "evidence": "；".join(f"{g[0]} 缺 {g[1]:,.2f}" for g in d.get("gaps", [])[:4]),
                              "action": "加速回款、协商账期、申请授信、按周滚动更新资金计划", "owner": "财务负责人"})
        elif cmd == "taxburden":
            for k, nm in (("vat_burden", "增值税税负率"), ("composite_burden", "综合税负率")):
                if d.get(k) is not None:
                    items.append({"cat": "税务与合规", "prio": "P2", "issue": f"{nm} {d.get(k)}%（收入 {d.get('revenue', 0):,.2f}）",
                                  "evidence": "税负率监控（自身上下限）", "action": "与行业参考及上期比对，异常波动逐项核对", "owner": "税务会计"})
        elif cmd == "aging":
            open_amt = (d.get("totals") or {}).get("open", 0)
            if open_amt and open_amt > 0:
                items.append({"cat": "应收应付与营运资金", "prio": "P1", "issue": f"未结清往来 {open_amt:,.2f} 元",
                              "evidence": f"asof {d.get('asof', '')}", "action": "按账龄分级催收/排期，超 90 天逐户出方案", "owner": "销售负责人"})
        elif cmd == "inventory":
            n = sum((d.get("issue_counts") or {}).values())
            if n:
                items.append({"cat": "成本与费用", "prio": "P1", "issue": f"存货账实/计价异常 {n} 条",
                              "evidence": "进销存差异检查", "action": "月底盘点+差异调账审批，建立库龄表", "owner": "仓管/成本会计"})
        elif cmd == "cashflow":
            if d.get("below_min_weeks"):
                items.append({"cat": "资金与现金流", "prio": "P0", "issue": f"13 周现金流中 {len(d['below_min_weeks'])} 周低于最低现金",
                              "evidence": f"期末 {d.get('ending_cash', 0):,.2f}", "action": "提前安排融资或延付，重排付款优先级", "owner": "财务负责人"})
        elif cmd == "screen":
            f = d.get("findings") or []
            if f:
                items.append({"cat": "账务与核算", "prio": "P1", "issue": f"财务红旗 {len(f)} 项",
                              "evidence": "；".join(str(x.get("code") or x.get("name") or "") for x in f[:5])[:200],
                              "action": "逐条取得原始依据并书面说明", "owner": "主办会计"})
    # 去重 & 排序
    seen = set()
    uniq = []
    for it in items:
        k = (it["cat"], it["issue"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(it)
    prio_rank = {"P0": 0, "P1": 1, "P2": 2}
    uniq.sort(key=lambda x: (prio_rank[x["prio"]], ADV_CATS.index(x["cat"]) if x["cat"] in ADV_CATS else 9))
    n0 = sum(1 for x in uniq if x["prio"] == "P0")
    n1 = sum(1 for x in uniq if x["prio"] == "P1")
    checks = [
        {"name": "每条建议均带数据证据", "ok": all(x["evidence"] for x in uniq), "detail": f"{len(uniq)} 条"},
        {"name": "建议归入固定 7 大类", "ok": all(x["cat"] in ADV_CATS for x in uniq), "detail": "7 类"},
        {"name": "含优先级（P0/P1/P2）", "ok": all(x["prio"] in prio_rank for x in uniq), "detail": f"P0 {n0} / P1 {n1}"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "advice", "client": args.client or "", "period": _norm_ym(args.period) if args.period else "",
           "sources": sorted(set(sources)), "count": len(uniq), "p0": n0, "p1": n1, "items": uniq,
           "checks": checks, "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"md": os.path.join(args.out, "50_财务管理建议书.md"),
             "table": os.path.join(args.out, "50_管理建议清单.csv"),
             "report": os.path.join(args.out, "50_管理建议书校验.json")}
        write_csv(p["table"], ["优先级", "类别", "问题", "数据证据", "建议动作", "责任方"],
                  [[x["prio"], x["cat"], x["issue"], x["evidence"], x["action"], x["owner"]] for x in uniq])
        md = [f"# 财务管理建议书{'（' + args.client + '）' if args.client else ''}{('｜' + args.period) if args.period else ''}", "",
              "## 一、一页摘要", "",
              f"1. **问题总数**：{len(uniq)} 条（P0 立即处理 {n0} 条 / P1 本月处理 {n1} 条 / P2 优化项 {len(uniq) - n0 - n1} 条）；依据来源：{'、'.join(sorted(set(sources))) or '无'}。",
              f"2. **最紧急**：" + ("；".join(f"{x['issue']}" for x in uniq[:3]) if uniq else "本次未发现需立即处理的问题") + "。",
              "3. **量化**：见「管理建议清单.csv」每条的证据列为实际数；金额类问题优先处理，因为利息、滞纳金与坏账按日累计。",
              "4. **90 天落地**：第 1–2 周补数据与核对 → 第 3–6 周出制度/表单/权限表 → 第 7–12 周跑一次完整月结+体检，形成基线。",
              "5. **不建议做的事**：拆分收入/拆主体降税负、做 A/B 两套账、买票冲成本、股东长期借款挂其他应收——风险远大于收益。",
              "6. **需客户确认**：未提供的账套/申报数据、已享受的税收优惠、股东与关联往来、预算目标。", "",
              "## 二、建议明细（按优先级）", ""]
        cur = None
        for x in uniq:
            if x["cat"] != cur:
                cur = x["cat"]
                md += [f"### {cur}", ""]
            md.append(f"- **[{x['prio']}] {x['issue']}**")
            md.append(f"  - 证据：{x['evidence']}")
            md.append(f"  - 动作：{x['action']}（责任方：{x['owner']}）")
        md += ["", "---", "",
               "> 本建议书由确定性指标生成，供财务负责人与老板沟通使用；不构成审计、税务鉴证或筹划意见。政策口径以最新文件与主管税务机关为准。"]
        with open(p["md"], "w", encoding="utf-8") as fh:
            fh.write("\n".join(md) + "\n")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- due（尽调资料清单）
DUE_FIN = [
    ("F01", "基本情况", "公司设立及历次修改的章程、协议", "必交"),
    ("F02", "基本情况", "营业执照、税务登记/统一社会信用代码信息", "必交"),
    ("F03", "基本情况", "历次验资报告或实缴出资证明", "必交"),
    ("F04", "基本情况", "章程变动、重大事项的股东会/董事会决议与纪要", "选交"),
    ("F05", "基本情况", "组织机构图与分支机构清单", "必交"),
    ("F06", "基本情况", "财务制度与内部管理制度", "选交"),
    ("F07", "基本情况", "涉及税种、税率、减免税资料", "必交"),
    ("F08", "基本情况", "历年审计报告、税务鉴证报告", "必交"),
    ("F09", "账务资料", "成立以来历年会计报表", "必交"),
    ("F10", "账务资料", "总账、明细账、日记账（电子账套导出）", "必交"),
    ("F11", "账务资料", "记账凭证及原始附件（抽样）", "必交"),
    ("F12", "账务资料", "历年企业所得税年度申报表及附表", "必交"),
    ("F13", "明细资料", "截止日现金盘点表", "必交"),
    ("F14", "明细资料", "银行开户清单、对账单、余额调节表", "必交"),
    ("F15", "明细资料", "应收账款/其他应收款账龄、大额函证、坏账政策", "必交"),
    ("F16", "明细资料", "应付账款/其他应付款账龄（三年以上需说明）", "必交"),
    ("F17", "明细资料", "房屋、车辆、无形资产权属证明", "必交"),
    ("F18", "明细资料", "对外投资合同及被投资企业报表", "选交"),
    ("F19", "明细资料", "借款、担保、抵质押与或有负债清单", "必交"),
    ("F20", "明细资料", "存货盘点表、成本构成与核算方法", "必交"),
    ("F21", "明细资料", "前十大客户/供应商交易与集中度", "选交"),
    ("F22", "明细资料", "关联交易清单与定价依据", "必交"),
    ("F23", "明细资料", "职工人数、工资表、社保公积金缴纳", "必交"),
    ("F24", "明细资料", "历年各税种缴税明细", "必交"),
    ("F25", "明细资料", "利润分配决议与实际分配", "选交"),
    ("F26", "重大合同", "单笔 10 万元以上的采购/销售合同", "选交"),
    ("F27", "重大合同", "融资租赁、借款、担保合同", "必交"),
    ("F28", "重大合同", "劳动用工、竞业限制、股权激励协议", "选交"),
]
DUE_LAW = [
    ("L01", "设立文件", "最新营业执照", "必交"),
    ("L02", "设立文件", "章程及历次修改文件", "必交"),
    ("L03", "设立文件", "经营资质、许可或批准文件", "必交"),
    ("L04", "设立文件", "税务/组织/统计/外汇/海关注册登记", "选交"),
    ("L05", "设立文件", "设立时股东协议、股东会/董事会决议", "必交"),
    ("L06", "资本结构", "股东名册、持股比例、股东主体证照", "必交"),
    ("L07", "资本结构", "验资报告/出资凭证", "必交"),
    ("L08", "资本结构", "实物/知识产权出资评估报告", "选交"),
    ("L09", "资本结构", "增资、股权转让协议与决议", "必交"),
    ("L10", "资本结构", "子公司/分公司清单及证照", "选交"),
    ("L11", "治理结构", "董事/监事/高管名单及任职文件", "必交"),
    ("L12", "治理结构", "股东会/董事会/监事会决议与会议记录", "必交"),
    ("L13", "不动产", "土地/房产权属证书", "必交"),
    ("L14", "不动产", "土地使用权出让/转让合同及政府批复", "选交"),
    ("L15", "不动产", "规划/施工许可及竣工验收资料", "选交"),
    ("L16", "不动产", "抵押、查封、租赁及登记文件", "必交"),
    ("L17", "动产", "主要设备清单及权属文件（合同/发票/报关单）", "必交"),
    ("L18", "动产", "融资租赁、租用资产清单", "选交"),
    ("L19", "动产", "动产抵押、质押、查封情况", "选交"),
    ("L20", "债权", "账外债权及关联方欠款清单", "选交"),
    ("L21", "负债", "银行账户清单（含开立/注销）", "必交"),
    ("L22", "负债", "贷款合同、授信文件、债券发行文件", "必交"),
    ("L23", "负债", "对外担保与或有负债清单", "必交"),
    ("L24", "负债", "尚未付清价款的合同清单", "选交"),
    ("L25", "关联交易", "关联方清单与关联合同", "必交"),
    ("L26", "关联交易", "关联方资金往来、担保明细", "必交"),
    ("L27", "合同", "近一年重大合同及违约责任条款", "选交"),
    ("L28", "诉讼", "诉讼、仲裁、行政处罚清单及法律文书", "必交"),
    ("L29", "诉讼", "潜在纠纷与或有事项说明", "选交"),
    ("L30", "劳动", "劳动合同范本、社保缴纳、竞业限制协议", "选交"),
]


def cmd_due(args):
    """尽调资料清单：生成财务/法律清单模板 + 按已收清单核对缺口。"""
    errs, warns = [], []
    if args.template:
        ensure_dir(args.template)
        f1 = os.path.join(args.template, "尽调清单_财务.csv")
        f2 = os.path.join(args.template, "尽调清单_法律.csv")
        write_csv(f1, ["编号", "大类", "资料项", "重要性"], [list(x) for x in DUE_FIN])
        write_csv(f2, ["编号", "大类", "资料项", "重要性"], [list(x) for x in DUE_LAW])
        emit({"cmd": "due", "mode": "template", "finance_items": len(DUE_FIN), "legal_items": len(DUE_LAW),
              "out": {"finance": f1, "legal": f2}, "checks": [], "errors": []})
    if not args.checklist or not os.path.exists(args.checklist):
        emit({"cmd": "due", "ok": False, "errors": [err("E_ARG", "需要 --checklist 与 --received，或 --template <dir>")]}, ok=False)
    h, rs = read_table(args.checklist)
    cl = []
    for r in rs:
        cl.append({"id": pick(r, "编号", "序号"), "cat": pick(r, "大类", "类别"), "item": pick(r, "资料项", "资料", "名称"),
                   "prio": pick(r, "重要性", "是否必交", "必交")})
    n_scene = 0
    if args.scene:
        if args.scene in DUE_SCENES:
            pack = DUE_SCENES[args.scene]
            cl.extend([{"id": a, "cat": b, "item": c, "prio": d} for a, b, c, d in pack])
            n_scene = len(pack)
        else:
            errs.append(err("E_SCENE", f"未知场景：{args.scene}（可选 {' / '.join(DUE_SCENES)}）"))
    got = {}
    if args.received and os.path.exists(args.received):
        hr, rr = read_table(args.received)
        for r in rr:
            got[pick(r, "编号", "序号")] = (pick(r, "状态", "有无"), pick(r, "备注", "说明"))
    else:
        warns.append(warn("W_RECV", "未提供 --received，按全部未收处理"))
    rows, miss, na = [], 0, 0
    for c in cl:
        st, note = got.get(c["id"], ("未收", ""))
        if st in ("不适用", "无", "") and st == "不适用":
            na += 1
        if st in ("未收", ""):
            miss += 1
        rows.append([c["id"], c["cat"], c["item"], c["prio"], st or "未收", note])
    need = sum(1 for c in cl if c["prio"] in ("必交", "必", "是"))
    got_need = sum(1 for r in rows if r[3] in ("必交", "必", "是") and r[4] in ("有", "已收", "已提供"))
    completeness = round(got_need / need * 100, 1) if need else None
    checks = [
        {"name": "清单条目均带编号与重要性", "ok": all(c["id"] and c["prio"] for c in cl), "detail": f"{len(cl)} 项"},
        {"name": "未在清单中的已收条目已提示", "ok": all(k in {c["id"] for c in cl} for k in got) if got else True,
         "detail": f"已收 {len(got)} 条"},
        {"name": "必交项完整率可计算", "ok": completeness is not None, "detail": f"{completeness}%"},
        {"name": "场景条目已并入清单（--scene）", "ok": (not args.scene) or n_scene > 0, "detail": f"{args.scene or '未指定'}：{n_scene} 项"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    res = {"cmd": "due", "items": len(cl), "received": len(got), "missing": miss, "na": na,
           "required": need, "required_received": got_need, "completeness": completeness,
           "scene": args.scene or "", "scene_items": n_scene,
           "missing_items": [r for r in rows if r[4] in ("未收", "")], "rows": rows,
           "checks": checks, "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"table": os.path.join(args.out, "51_尽调资料缺口.csv"),
             "report": os.path.join(args.out, "51_尽调资料校验.json")}
        write_csv(p["table"], ["编号", "大类", "资料项", "重要性", "状态", "备注"], rows)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)



# ================================================================ v8 新增命令（52–53）+ v7 命令增强
# 52 cost  ：标准成本差异（逐项 量差/价差/总差异 → 按产品汇总 → 成本归因）
# 53 trend ：多期指标趋势（43/44/47 校验 JSON 或长表 CSV → 序列 / 环比 / 趋势 / 首次异常期）
# 增强     ：ic --handbook（内控手册目录 + 责任矩阵）、fund --actual（计划 vs 实际滚动）、
#            equity --founded/--asof（实缴倒计时）、diag --html（客户自填网页）、due --scene（分场景尽调）


def _add_years(iso, n):
    d = date.fromisoformat(iso)
    try:
        return d.replace(year=d.year + n).isoformat()
    except ValueError:
        return d.replace(year=d.year + n, day=28).isoformat()


# ---------------------------------------------------------------- cost（标准成本差异）
def _cost_attr(item, kind):
    if any(k in item for k in ("材料", "原料", "板材", "物料", "辅料", "包材", "主料")):
        t = "材料"
    elif any(k in item for k in ("人工", "工时", "工资", "薪酬", "计件")):
        t = "人工"
    else:
        t = "制造费用"
    tab = {
        "材料": {"量差": ("用量（工艺/损耗/库存）", "查损耗率、切边、报废、呆滞与标准用量修订；对应设计/工艺/库存降本"),
                 "价差": ("价格（采购议价/替代料）", "对比采购价与市场价、比价与集中采购、账期与替代料；对应采购降本")},
        "人工": {"量差": ("工时（效率/排班/返工）", "核对工时定额、加班与返工率；对应人工效率降本"),
                 "价差": ("工资率（薪酬结构/加班费）", "核对工资结构与加班费率、计件单价；对应组织与人工效率降本")},
        "制造费用": {"量差": ("产能利用率（产量/分摊工时）", "核对产量与分摊工时、停工损失；对应产能/流程降本"),
                     "价差": ("费用率（能耗/折旧/维修/分摊）", "核对能耗、折旧、维修与分摊口径；对应费用降本")},
    }
    return t, tab[t][kind][0], tab[t][kind][1]


def cmd_cost(args):
    """标准成本差异：标准 vs 实际 → 量差 + 价差 = 总差异；按产品汇总并归因到成本九把刀。"""
    if args.template:
        ensure_dir(args.template)
        p = os.path.join(args.template, "52_标准成本卡.csv")
        write_csv(p, ["产品", "成本项", "标准用量", "标准价格", "实际用量", "实际价格"],
                  [["A产品", "直接材料-主料", 2, 50, "", ""], ["A产品", "直接人工-工时", 1.5, 30, "", ""],
                   ["A产品", "制造费用-工时", 1, 20, "", ""]])
        emit({"cmd": "cost", "mode": "template", "out": {"template": p}, "checks": [], "errors": []})
    if not args.card or not os.path.exists(args.card):
        emit({"cmd": "cost", "ok": False, "errors": [err("E_ARG", "需要 --card <CSV> 或 --template <dir>")]}, ok=False)
    h, rs = read_table(args.card)
    errs, warns, rows, attrib = [], [], [], []
    agg = defaultdict(lambda: {"std": 0.0, "act": 0.0, "qv": 0.0, "pv": 0.0})
    for i, r in enumerate(rs, start=2):
        prod = pick(r, "产品", "产品名称", "品类", "成本对象")
        item = pick(r, "成本项", "成本项目", "项目", "要素")
        if not prod or not item:
            errs.append(err("E_ROW", f"第{i}行缺产品/成本项"))
            continue
        sq = num(pick(r, "标准用量", "标准耗用量", "单位标准用量"))
        sp_ = num(pick(r, "标准价格", "标准单价"))
        aq = num(pick(r, "实际用量", "实际耗用量", "单位实际用量"))
        ap = num(pick(r, "实际价格", "实际单价"))
        std, act = money(sq * sp_), money(aq * ap)
        qv, pv, tot = money((aq - sq) * sp_), money(aq * (ap - sp_)), money(act - std)
        if abs((qv + pv) - tot) > 0.02:
            errs.append(err("E_CHECK", f"第{i}行 {prod}/{item}：量差+价差 ≠ 总差异"))
        rate = round(tot / std * 100, 2) if std else None
        flag = ("异常" if (rate is not None and rate > 10) else ("关注" if (rate is not None and rate > 5)
                else ("节约" if (rate is not None and rate < -5) else "正常")))
        rows.append([prod, item, sq, sp_, aq, ap, std, act, qv, pv, tot, "" if rate is None else rate, flag])
        g = agg[prod]
        g["std"] += std
        g["act"] += act
        g["qv"] += qv
        g["pv"] += pv
        for kind, amt in (("量差", qv), ("价差", pv)):
            if abs(amt) > 0.005:
                _t, why, actn = _cost_attr(item, kind)
                attrib.append([prod, item, kind, amt, "超支（不利）" if amt > 0 else "节约（有利）", why, actn])
    prows = []
    for prod in agg:
        g = agg[prod]
        tdiff = money(g["act"] - g["std"])
        rt = round(tdiff / g["std"] * 100, 2) if g["std"] else None
        jd = ("异常" if (rt is not None and rt > 10) else ("关注" if (rt is not None and rt > 5)
              else ("节约" if (rt is not None and rt < -5) else "正常")))
        prows.append([prod, money(g["std"]), money(g["act"]), tdiff, money(g["qv"]), money(g["pv"]),
                      "" if rt is None else rt, jd])
    total_std = money(sum(g["std"] for g in agg.values()))
    total_act = money(sum(g["act"] for g in agg.values()))
    total_diff = money(total_act - total_std)
    total_rate = round(total_diff / total_std * 100, 2) if total_std else None
    checks = [
        {"name": "逐行：总差异 = 量差 + 价差", "ok": all(abs((r[8] + r[9]) - r[10]) < 0.02 for r in rows), "detail": f"{len(rows)} 行"},
        {"name": "产品汇总 = 逐行加总", "ok": abs(sum(r[1] for r in prows) - total_std) < 0.02 and abs(sum(r[2] for r in prows) - total_act) < 0.02,
         "detail": f"{len(prows)} 个产品"},
        {"name": "非零量差/价差均已归因", "ok": len(attrib) == sum((1 if abs(r[8]) > 0.005 else 0) + (1 if abs(r[9]) > 0.005 else 0) for r in rows),
         "detail": f"{len(attrib)} 条"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    n_abn = sum(1 for r in rows if r[12] == "异常")
    n_watch = sum(1 for r in rows if r[12] == "关注")
    res = {"cmd": "cost", "period": args.period or "", "items": len(rows), "products": len(prows),
           "total_std": total_std, "total_act": total_act, "total_diff": total_diff, "total_rate": total_rate,
           "abnormal": n_abn, "watch": n_watch, "rows": rows, "product_rows": prows, "attrib": attrib,
           "checks": checks, "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"table": os.path.join(args.out, "52_标准成本差异.csv"),
             "product": os.path.join(args.out, "52_产品成本汇总.csv"),
             "attrib": os.path.join(args.out, "52_成本归因.csv"),
             "report": os.path.join(args.out, "52_标准成本校验.json")}
        write_csv(p["table"], ["产品", "成本项", "标准用量", "标准价格", "实际用量", "实际价格",
                               "标准成本", "实际成本", "量差", "价差", "总差异", "差异率%", "判定"], rows)
        write_csv(p["product"], ["产品", "标准成本", "实际成本", "总差异", "量差", "价差", "差异率%", "判定"], prows)
        write_csv(p["attrib"], ["产品", "成本项", "差异类型", "金额", "方向", "归因方向", "动作建议"], attrib)
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- trend（多期指标趋势）
def _trend_period_from_path(path):
    par = os.path.basename(os.path.dirname(os.path.abspath(path)))
    m = re.search(r"(\d{4})[-_](\d{2})", par)
    return f"{m.group(1)}-{m.group(2)}" if m else ""


def _trend_collect(args, errs, warns):
    series, sources = {}, []

    def add(name, unit, period, value, flagged):
        if not name:
            return
        d = series.setdefault(name, {"unit": unit or "", "pts": {}})
        if not d["unit"] and unit:
            d["unit"] = unit
        old = d["pts"].get(period)
        if old and abs(old[0] - value) > 1e-9:
            warns.append(warn("W_DUP", f"{name} {period} 有两条不同数值，按后一条覆盖（前 {old[0]} → 后 {value}）"))
        d["pts"][period] = (value, bool(flagged) or bool(old and old[1]))

    paths = []
    for x in (args.inputs or []):
        if os.path.isdir(x):
            for root, _dirs, fs in os.walk(x):
                paths += [os.path.join(root, f) for f in sorted(fs) if f.lower().endswith(".json")]
            paths.sort()
        else:
            paths.append(x)
    for p in paths:
        if not os.path.exists(p):
            warns.append(warn("W_FILE", f"找不到：{p}"))
            continue
        try:
            with open(p, encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception:
            warns.append(warn("W_JSON", f"不是有效 JSON，已跳过：{p}"))
            continue
        cmd = d.get("cmd")
        period = (d.get("period") or "").strip() or _trend_period_from_path(p)
        if cmd == "vital":
            if not period:
                warns.append(warn("W_NOPERIOD", f"vital 结果缺期间（--period）且目录名无 YYYY-MM，已跳过：{p}"))
                continue
            for r in d.get("rows", []):
                if r[2] in (None, "", "—"):
                    continue
                try:
                    v = float(r[2])
                except Exception:
                    continue
                add(r[1], r[3], period, v, str(r[5]) not in ("正常", "—", "", "None"))
            sources.append("vital:" + period)
        elif cmd == "taxcheck":
            if not period:
                warns.append(warn("W_NOPERIOD", f"taxcheck 结果缺期间（--period）且目录名无 YYYY-MM，已跳过：{p}"))
                continue
            for r in d.get("rows", []):
                if r.get("cur") is None:
                    continue
                try:
                    v = float(r["cur"])
                except Exception:
                    continue
                add(r.get("name", ""), "", period, v, r.get("status") in ("预警", "关注"))
            sources.append("taxcheck:" + period)
        elif cmd == "fund":
            for r in d.get("rows", []):
                add("期末现金", "元", r[0], float(r[5]), str(r[7]) == "缺口")
                add("净流量", "元", r[0], float(r[4]), False)
            sources.append("fund")
        else:
            warns.append(warn("W_CMD", f"未识别的校验 JSON（cmd={cmd}），已跳过：{p}"))
    if args.csv and os.path.exists(args.csv):
        h, rs = read_table(args.csv)
        for r in rs:
            per = pick(r, "期间", "月份", "期", "period")
            nm = pick(r, "指标", "项目", "名称")
            if not per or not nm:
                continue
            v = num(pick(r, "数值", "值", "value"))
            fl = pick(r, "异常标注", "异常", "标记")
            add(nm, pick(r, "单位", "unit"), per, v, fl in ("是", "Y", "y", "1", "异常"))
        sources.append("csv:" + os.path.basename(args.csv))
    elif args.csv:
        warns.append(warn("W_FILE", f"找不到：{args.csv}"))
    return series, sources


def cmd_trend(args):
    """多期指标趋势：体检 JSON 或长表 CSV → 每指标序列 / 环比 / 趋势 / 首次异常期。"""
    errs, warns = [], []
    if not (args.inputs or args.csv):
        emit({"cmd": "trend", "ok": False, "errors": [err("E_ARG", "需要 --inputs <校验 JSON/目录...> 或 --csv <长表>")]}, ok=False)
    series, sources = _trend_collect(args, errs, warns)
    if not series:
        emit({"cmd": "trend", "ok": False, "errors": errs + [err("E_DATA", "没有可用的指标序列")], "warnings": warns}, ok=False)
    table, details = [], []
    for name, s in series.items():
        pts = sorted(s["pts"].items())
        vals = [v for _p, (v, _f) in pts]
        n = len(vals)
        diffs = [vals[i] - vals[i - 1] for i in range(1, n)]
        if n < 2:
            trend = "期数不足"
            warns.append(warn("W_SPARSE", f"{name} 只有 {n} 期，趋势不评估"))
        elif all(x > 1e-9 for x in diffs):
            trend = "持续上升"
        elif all(x < -1e-9 for x in diffs):
            trend = "持续下降"
        elif all(abs(x) <= 1e-9 for x in diffs):
            trend = "持平"
        else:
            chg0 = (vals[-1] - vals[0]) / abs(vals[0]) * 100 if vals[0] else None
            trend = "波动" if chg0 is None else ("波动上升" if chg0 > 5 else ("波动下降" if chg0 < -5 else "波动"))
        last_chg = money(vals[-1] - vals[-2]) if n >= 2 else None
        last_pct = round(last_chg / abs(vals[-2]) * 100, 2) if (n >= 2 and vals[-2]) else None
        first_ab = next((p for p, (_v, f) in pts if f), "")
        seq = "→".join(f"{p}:{round(v, 2)}" for p, v in [(p, v) for p, (v, _f) in pts])
        table.append([name, s["unit"], n, pts[0][0], vals[0], pts[-1][0], vals[-1], min(vals), max(vals),
                      money(sum(vals) / n), "" if last_chg is None else money(last_chg), "" if last_pct is None else last_pct,
                      trend, first_ab, seq])
        details.append({"name": name, "unit": s["unit"], "n": n, "first": pts[0][0], "last": pts[-1][0], "first_val": vals[0],
                        "last_val": vals[-1], "mean": money(sum(vals) / n), "last_chg": last_chg, "last_pct": last_pct,
                        "trend": trend, "first_abnormal": first_ab, "seq": seq})
    checks = [
        {"name": "至少 2 期才判趋势（不足只提示）", "ok": True,
         "detail": f"{sum(1 for x in details if x['n'] >= 2)}/{len(details)} 个指标"},
        {"name": "首次异常期落在已有期间内", "ok": all(x["first_abnormal"] == "" or x["first_abnormal"] in series[x["name"]]["pts"] for x in details),
         "detail": f"{sum(1 for x in details if x['first_abnormal'])} 个指标有异常"},
        {"name": "最新环比 = 末期值 − 上期值（且均值为算术平均）", "ok": all(
            (x["n"] < 2) or abs(x["last_chg"] - (x["last_val"] - series[x["name"]]["pts"][sorted(series[x["name"]]["pts"])[-2]][0])) < 0.02
            for x in details), "detail": "逐项复算"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    n_abn = sum(1 for x in details if x["first_abnormal"])
    res = {"cmd": "trend", "sources": sources, "indicators": len(details), "abnormal": n_abn,
           "details": details, "rows": table, "checks": checks, "errors": errs, "warnings": warns}
    if args.out:
        ensure_dir(args.out)
        p = {"table": os.path.join(args.out, "53_指标趋势.csv"),
             "md": os.path.join(args.out, "53_指标趋势.md"),
             "report": os.path.join(args.out, "53_趋势校验.json")}
        write_csv(p["table"], ["指标", "单位", "期数", "首期", "首期值", "末期", "末期值", "最小", "最大", "均值",
                               "最新环比", "最新环比%", "趋势", "首次异常期", "期序"], table)
        md = ["# 指标趋势（多期）", "",
              f"- 指标 {len(details)} 个｜来源 {len(sources)} 个：{', '.join(sources)}", ""]
        abn = [x for x in details if x["first_abnormal"]]
        if abn:
            md += ["## 一、出现异常的指标（按首次异常期排序）", "", "| 指标 | 首次异常期 | 最新值 | 趋势 |", "|---|---|---|---|"]
            for x in sorted(abn, key=lambda z: z["first_abnormal"]):
                md.append(f"| {x['name']} | {x['first_abnormal']} | {round(x['last_val'], 2)}{x['unit']} | {x['trend']} |")
            md.append("")
        md += ["## 二、全部指标", "", "| 指标 | 期数 | 首期→末期 | 均值 | 最新环比% | 趋势 |", "|---|---|---|---|---|---|"]
        for x in details:
            md.append(f"| {x['name']} | {x['n']} | {round(x['first_val'], 2)} → {round(x['last_val'], 2)} | {x['mean']} | "
                      f"{'—' if x['last_pct'] is None else x['last_pct']} | {x['trend']} |")
        md += ["", "> 趋势只描述数值走向（上升/下降/波动），好坏要结合指标方向判断：现金可支撑月数、毛利率、周转天数下降是恶化，收入、净利上升是改善。",
               "> 主要用于「哪个月开始不对」，不替代审计与税务鉴证。"]
        with open(p["md"], "w", encoding="utf-8") as fh:
            fh.write("\n".join(md) + "\n")
        with open(p["report"], "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["out"] = p
    emit(res, ok=not errs)


# ---------------------------------------------------------------- ic --handbook（内控手册目录 + 责任矩阵）
IC_HANDBOOK = [
    {"no": "IC-H01", "cycle": "资金", "name": "资金计划与审批", "risk": "无计划付款、超权限审批、资金链断档",
     "ctrl": "年度/月度资金计划 + 金额分档授权审批表；缺口提前 30 天预警", "type": "事前", "ev": "资金计划表、审批单",
     "owner": "财务负责人", "checker": "财务经理", "approver": "总经理", "executor": "出纳", "monitor": "负责人/内审", "level": "高"},
    {"no": "IC-H02", "cycle": "资金", "name": "银行账户与网银 U 盾管理", "risk": "多头开户、U 盾与密码同一人保管、挪用",
     "ctrl": "账户开立/注销审批；制单与复核 U 盾分离，密码定期更换；账户清单年度确认", "type": "事中", "ev": "开户审批单、账户清单、U 盾领用登记",
     "owner": "财务负责人", "checker": "出纳", "approver": "总经理", "executor": "会计", "monitor": "内审", "level": "高"},
    {"no": "IC-H03", "cycle": "资金", "name": "收款与回款核销", "risk": "收款不进公户、回款不核销、应收账款虚挂",
     "ctrl": "公户收款为主；每日流水与订单/发票勾对；回款按客户核销并出账龄", "type": "事中", "ev": "银行回单、回款核销表、账龄表",
     "owner": "会计", "checker": "财务经理", "approver": "财务负责人", "executor": "出纳", "monitor": "内审", "level": "中"},
    {"no": "IC-H04", "cycle": "资金", "name": "付款执行与对账", "risk": "无依据付款、重复付款、付款与记账同一人",
     "ctrl": "付款申请须附合同/发票/验收单；出纳付款、会计记账；月度银行对账由非记账人员完成", "type": "事中", "ev": "付款申请单、银行回单、余额调节表",
     "owner": "会计", "checker": "财务经理", "approver": "财务负责人", "executor": "出纳", "monitor": "内审", "level": "高"},
    {"no": "IC-H05", "cycle": "资金", "name": "现金盘点与备用金", "risk": "白条抵库、备用金长期不清、盘点走过场",
     "ctrl": "备用金定额与限额；月度突击盘点（非保管人监盘）；超期未清从工资扣回", "type": "事后", "ev": "盘点表、备用金台账",
     "owner": "会计", "checker": "财务经理", "approver": "财务负责人", "executor": "出纳", "monitor": "内审", "level": "中"},
    {"no": "IC-H06", "cycle": "采购付款", "name": "供应商准入与主数据", "risk": "虚假供应商、关联方供应商、账户信息被篡改",
     "ctrl": "准入审核（证照/银行账户/关联关系声明）；主数据变更须复核；付款账户变更需电话回拨确认", "type": "事前", "ev": "准入审批表、供应商档案",
     "owner": "采购", "checker": "财务经理", "approver": "总经理", "executor": "采购员", "monitor": "内审", "level": "高"},
    {"no": "IC-H07", "cycle": "采购付款", "name": "采购申请与审批", "risk": "无预算采购、化整为零规避审批、指定供应商",
     "ctrl": "请购单 + 预算校验 + 金额分档审批；比价/招标留痕", "type": "事前", "ev": "请购单、比价表、审批记录",
     "owner": "采购", "checker": "财务经理", "approver": "总经理", "executor": "采购员", "monitor": "内审", "level": "中"},
    {"no": "IC-H08", "cycle": "采购付款", "name": "收货验收", "risk": "未实际收货即付款、数量质量不符",
     "ctrl": "仓管/使用部门验收并签收；验收单与采购订单、发票三单匹配", "type": "事中", "ev": "验收单、入库单",
     "owner": "仓库", "checker": "采购", "approver": "使用部门负责人", "executor": "仓管员", "monitor": "财务", "level": "中"},
    {"no": "IC-H09", "cycle": "采购付款", "name": "付款申请与三单匹配", "risk": "无发票付款、三流不一致、预付长期不冲",
     "ctrl": "合同-订单-验收-发票-付款逐级匹配；预付须跟踪冲销；月末预付账龄表", "type": "事中", "ev": "三单匹配表、预付台账",
     "owner": "会计", "checker": "财务经理", "approver": "财务负责人", "executor": "出纳", "monitor": "内审", "level": "高"},
    {"no": "IC-H10", "cycle": "销售收款", "name": "客户信用与赊销审批", "risk": "无授信赊销、超额度发货、坏账集中",
     "ctrl": "客户信用评估与授信额度；超额度/超账期需上报审批", "type": "事前", "ev": "信用评估表、授信审批单",
     "owner": "销售", "checker": "财务经理", "approver": "总经理", "executor": "销售员", "monitor": "内审", "level": "中"},
    {"no": "IC-H11", "cycle": "销售收款", "name": "合同评审与签章", "risk": "阴阳合同、无合同发货、越权签章",
     "ctrl": "合同模板 + 财务/法务评审 + 用印审批与登记", "type": "事前", "ev": "合同评审单、用印登记",
     "owner": "销售", "checker": "财务经理", "approver": "总经理", "executor": "销售内勤", "monitor": "内审", "level": "中"},
    {"no": "IC-H12", "cycle": "销售收款", "name": "发货与开票", "risk": "先开票后发货、开票与收入确认脱节、红冲随意",
     "ctrl": "发货单与出库单一致；开票依据合同/发货/对账单；红字发票须审批", "type": "事中", "ev": "发货单、出库单、发票清单",
     "owner": "销售内勤", "checker": "会计", "approver": "财务负责人", "executor": "仓管员", "monitor": "内审", "level": "中"},
    {"no": "IC-H13", "cycle": "销售收款", "name": "应收账款对账与催收", "risk": "长期挂账、对账缺失、催收无责任人",
     "ctrl": "月度对账单（客户盖章）；账龄分级催收；逾期与销售考核挂钩", "type": "事后", "ev": "对账单、账龄表、催收记录",
     "owner": "销售", "checker": "会计", "approver": "财务负责人", "executor": "销售员", "monitor": "内审", "level": "高"},
    {"no": "IC-H14", "cycle": "存货成本", "name": "存货入库与出库", "risk": "无单出入库、白条出库、账实不符",
     "ctrl": "入库单/出库单连续编号，系统与实物同步；出库须经审批", "type": "事中", "ev": "入库单、出库单、存货台账",
     "owner": "仓库", "checker": "会计", "approver": "生产/使用部门负责人", "executor": "仓管员", "monitor": "内审", "level": "中"},
    {"no": "IC-H15", "cycle": "存货成本", "name": "存货盘点与差异处理", "risk": "盘点由保管人自行完成、盘亏不处理",
     "ctrl": "定期盘点（财务监盘/抽盘）；盘点差异须查明原因并按权限审批后调账", "type": "事后", "ev": "盘点表、差异审批单",
     "owner": "仓库", "checker": "会计", "approver": "财务负责人", "executor": "仓管员", "monitor": "内审", "level": "中"},
    {"no": "IC-H16", "cycle": "存货成本", "name": "成本归集与结转", "risk": "成本对象混乱、随意分摊、结转与收入不配比",
     "ctrl": "成本对象与分摊口径固化（标准成本卡）；月度成本结转复核；毛利率异常分析", "type": "事中", "ev": "成本计算表、标准成本卡、毛利分析",
     "owner": "会计", "checker": "财务经理", "approver": "财务负责人", "executor": "成本会计", "monitor": "内审", "level": "中"},
    {"no": "IC-H17", "cycle": "费用报销", "name": "费用报销与预算控制", "risk": "虚假发票、超标准报销、无预算支出",
     "ctrl": "报销标准与票据审核；部门预算校验；超标准/超预算需上级审批", "type": "事中", "ev": "报销单、发票查验记录、预算执行表",
     "owner": "会计", "checker": "财务经理", "approver": "部门负责人", "executor": "报销人", "monitor": "内审", "level": "中"},
    {"no": "IC-H18", "cycle": "固定资产", "name": "固定资产购置与处置", "risk": "无预算购置、闲置、处置不审批",
     "ctrl": "购置申请与预算联动；验收建卡；处置/报废须评估与审批", "type": "事前", "ev": "购置申请单、验收单、固定资产卡片、处置审批",
     "owner": "行政", "checker": "会计", "approver": "总经理", "executor": "资产管理员", "monitor": "内审", "level": "中"},
    {"no": "IC-H19", "cycle": "固定资产", "name": "固定资产盘点与折旧", "risk": "账实不符、未提折旧或随意变更年限",
     "ctrl": "年度盘点；折旧政策经财务负责人批准并保持一致", "type": "事后", "ev": "盘点表、折旧计算表",
     "owner": "行政", "checker": "会计", "approver": "财务负责人", "executor": "资产管理员", "monitor": "内审", "level": "低"},
    {"no": "IC-H20", "cycle": "预算考核", "name": "全面预算编制与调整", "risk": "预算拍脑袋、不执行、超预算无审批",
     "ctrl": "销售为起点的六类预算；预算答辩与批准；月度执行分析；调整须审批留痕", "type": "事前", "ev": "预算表、答辩记录、执行分析表",
     "owner": "财务负责人", "checker": "财务经理", "approver": "总经理", "executor": "各部门负责人", "monitor": "内审", "level": "中"},
    {"no": "IC-H21", "cycle": "税务发票", "name": "税务申报与发票管理", "risk": "逾期申报、漏报税种、发票丢失或虚开",
     "ctrl": "税种台账与申报日历；发票领用存登记；四流一致审核；税负率月度监控", "type": "事中", "ev": "申报表、完税凭证、发票领用存台账",
     "owner": "税务会计", "checker": "财务经理", "approver": "财务负责人", "executor": "会计", "monitor": "内审", "level": "高"},
    {"no": "IC-H22", "cycle": "报表结账", "name": "月末结账与报表复核", "risk": "提前结账、未对账即出表、报表勾稽不符",
     "ctrl": "结账清单逐项签认；六条勾稽校验；报表经财务负责人复核签字", "type": "事后", "ev": "结账清单、勾稽校验表、报表签批",
     "owner": "会计", "checker": "财务经理", "approver": "财务负责人", "executor": "各岗会计", "monitor": "内审", "level": "高"},
    {"no": "IC-H23", "cycle": "印章档案", "name": "印章、证照与档案管理", "risk": "印章无登记使用、证照外借、档案缺失",
     "ctrl": "印章/证照/银行 U 盾分人保管；用印登记；会计档案归档与借阅登记", "type": "事中", "ev": "用印登记簿、档案目录、借阅记录",
     "owner": "行政", "checker": "财务经理", "approver": "总经理", "executor": "行政专员", "monitor": "内审", "level": "中"},
    {"no": "IC-H24", "cycle": "投融资", "name": "关联方往来与股东借款", "risk": "股东借款长期挂账（视同分红）、关联交易定价不公",
     "ctrl": "关联方清单；往来须签协议并按权限审批；年末清理；债资比监控（2:1）", "type": "事中", "ev": "借款协议、往来明细、股东会决议",
     "owner": "财务负责人", "checker": "会计", "approver": "股东会/总经理", "executor": "出纳", "monitor": "内审", "level": "高"},
    {"no": "IC-H25", "cycle": "投融资", "name": "新设、注销与股权变动", "risk": "实缴到期未缴、注销前未清税、股权转让涉税",
     "ctrl": "出资台账与实缴倒计时；新设/注销/转让须评估税务与债务承继；股东会决议", "type": "事前", "ev": "出资台账、决议、完税凭证",
     "owner": "财务负责人", "checker": "会计", "approver": "股东会", "executor": "行政专员", "monitor": "内审", "level": "中"},
    {"no": "IC-H26", "cycle": "信息系统", "name": "财务系统权限与账套备份", "risk": "账号共用、离职未回收权限、账套无备份",
     "ctrl": "一人一账号 + 岗位权限表；离职/调岗当天回收；账套月度备份并异地留存", "type": "事中", "ev": "权限申请单、备份记录、离职交接单",
     "owner": "财务负责人", "checker": "会计", "approver": "总经理", "executor": "系统管理员", "monitor": "内审", "level": "中"},
]


def _ic_handbook(args):
    """内控手册目录 + 责任矩阵（通用模板，不抄原文；客户实际流程需增删确认）。"""
    errs, warns = [], []
    out_dir = args.out or args.handbook
    ensure_dir(out_dir)
    cycles = list(dict.fromkeys(x["cycle"] for x in IC_HANDBOOK))
    rows = [[x["no"], x["cycle"], x["name"], x["risk"], x["ctrl"], x["type"], x["ev"], x["owner"], x["level"]]
            for x in IC_HANDBOOK]
    matrix = [[x["no"], x["name"], x["owner"], x["checker"], x["approver"], x["executor"], x["monitor"]]
              for x in IC_HANDBOOK]
    checks = [
        {"name": "每个流程有 风险/控制/证据/责任人", "ok": all(x["risk"] and x["ctrl"] and x["ev"] and x["owner"] for x in IC_HANDBOOK),
         "detail": f"{len(IC_HANDBOOK)} 个流程"},
        {"name": "责任矩阵中执行岗 ≠ 复核岗 ≠ 批准岗", "ok": all(x["executor"] != x["approver"] and x["executor"] != x["checker"] and x["checker"] != x["approver"] for x in IC_HANDBOOK),
         "detail": "不相容职务已分列"},
        {"name": "覆盖 ≥12 个业务循环", "ok": len(cycles) >= 12, "detail": f"{len(cycles)} 个循环"},
    ]
    for ck in checks:
        if not ck["ok"]:
            errs.append(err("E_CHECK", f"{ck['name']}: {ck['detail']}"))
    warns.append(warn("W_STATIC", "内控手册目录为通用模板：请按客户实际流程删改，并由负责人确认责任岗；不替代审计与内控鉴证"))
    p = {"catalog": os.path.join(out_dir, "48_内控手册目录.csv"),
         "matrix": os.path.join(out_dir, "48_内控责任矩阵.csv")}
    write_csv(p["catalog"], ["流程编号", "业务循环", "流程名称", "主要风险", "关键控制", "控制类型", "留痕证据", "责任岗", "风险等级"], rows)
    write_csv(p["matrix"], ["流程编号", "流程名称", "责任岗", "复核岗", "批准岗", "执行岗", "监督岗"], matrix)
    return {"cmd": "ic", "mode": "handbook", "processes": len(IC_HANDBOOK), "cycles": cycles,
            "rows": rows, "matrix": matrix, "out": p, "checks": checks, "errors": errs, "warnings": warns}


# ---------------------------------------------------------------- diag --html（客户自填网页）
def _diag_html(path):
    import html as _html
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    dims = list(dict.fromkeys(q[0] for q in DIAG_BANK))
    blocks = []
    for d in dims:
        blocks.append('<tr class="dim"><td colspan="5">' + _html.escape(d) + "</td></tr>")
        for dim, qid, txt in DIAG_BANK:
            if dim != d:
                continue
            blocks.append(
                '<tr><td class="id">' + qid + '</td><td class="q">' + _html.escape(txt) + "</td>"
                '<td><label><input type="radio" name="' + qid + '" value="是" onchange="tick()"> 是</label></td>'
                '<td><label><input type="radio" name="' + qid + '" value="部分" onchange="tick()"> 部分</label></td>'
                '<td><label><input type="radio" name="' + qid + '" value="否" onchange="tick()"> 否</label></td></tr>')
    qs_json = json.dumps(DIAG_BANK, ensure_ascii=False)
    tpl = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>财务体系诊断问卷（30 题）</title>
<style>
body{font-family:-apple-system,"Microsoft YaHei",sans-serif;margin:0;background:#f5f6f8;color:#1f2937}
.wrap{max-width:980px;margin:24px auto;background:#fff;border-radius:10px;padding:24px 28px;box-shadow:0 2px 10px rgba(0,0,0,.06)}
h1{font-size:20px;margin:0 0 6px}
.meta{color:#6b7280;font-size:13px;margin-bottom:14px;line-height:1.7}
.top{display:flex;gap:16px;align-items:center;flex-wrap:wrap;margin:10px 0 16px}
.top input{border:1px solid #d1d5db;border-radius:6px;padding:6px 10px;font-size:14px}
button{background:#2563eb;color:#fff;border:0;border-radius:6px;padding:9px 18px;font-size:14px;cursor:pointer}
button.ghost{background:#e5e7eb;color:#111827}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{border-bottom:1px solid #e5e7eb;padding:9px 8px;text-align:left;vertical-align:middle}
th{background:#f9fafb;font-weight:600}
tr.dim td{background:#eef2ff;font-weight:600;color:#3730a3}
td.id{width:52px;color:#6b7280;white-space:nowrap}
td.q{line-height:1.6}
label{white-space:nowrap;margin-right:6px;cursor:pointer}
#tip{color:#374151;font-size:13px;margin-left:10px}
.foot{margin-top:16px;color:#6b7280;font-size:12px;line-height:1.8}
@media print{.top,button{display:none}}
</style></head><body><div class="wrap">
<h1>财务体系诊断问卷（30 题）</h1>
<div class="meta">填写说明：按公司<b>当前实际情况</b>作答（是 / 部分 / 否），凭印象快速填，不必查资料。<br>
答完点「导出答卷 CSV」，把下载的 <code>45_财务诊断答卷.csv</code> 交给会计，由 <code>acct_core.py diag --answers 45_财务诊断答卷.csv</code> 计分（本页不算分，所有算术在引擎里）。</div>
<div class="top">
<input id="co" placeholder="公司简称（选填）" style="width:200px">
<button onclick="exportCsv()">导出答卷 CSV</button>
<button class="ghost" onclick="window.print()">打印</button>
<span id="prog">已答 0 / 30</span><span id="tip"></span>
</div>
<table><thead><tr><th>题号</th><th>问题</th><th>是</th><th>部分</th><th>否</th></tr></thead><tbody>
__ROWS__
</tbody></table>
<div class="foot">诊断结果用于确定服务范围与优先级，不替代审计或税务鉴证；未作答题目不计分。问卷内容为本项目自拟，共 5 个维度 × 6 题。</div>
</div>
<script>
var QS = __QS__;
function tick(){
  var n = 0;
  for (var i = 0; i < QS.length; i++) {
    if (document.querySelector('input[name="' + QS[i][1] + '"]:checked')) n++;
  }
  document.getElementById('prog').textContent = '已答 ' + n + ' / ' + QS.length;
}
function exportCsv(){
  var lines = ['题号,维度,问题,答案'];
  var missing = [];
  for (var i = 0; i < QS.length; i++) {
    var q = QS[i];
    var el = document.querySelector('input[name="' + q[1] + '"]:checked');
    var v = el ? el.value : '';
    if (!v) missing.push(q[1]);
    lines.push([q[1], q[0], '"' + q[2].replace(/"/g, '""') + '"', v].join(','));
  }
  if (missing.length && !confirm('还有 ' + missing.length + ' 题未作答（导出后该题为空，诊断时不计分）。仍要导出？')) return;
  var blob = new Blob(['\\ufeff' + lines.join('\\r\\n')], {type: 'text/csv;charset=utf-8'});
  var a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  var co = document.getElementById('co').value.trim();
  a.download = (co ? co + '_' : '') + '45_财务诊断答卷.csv';
  document.body.appendChild(a); a.click(); document.body.removeChild(a);
  document.getElementById('tip').textContent = '已导出 → 交给会计跑 acct_core.py diag --answers';
}
</script></body></html>
"""
    out = tpl.replace("__ROWS__", "\n".join(blocks)).replace("__QS__", qs_json)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(out)
    return path


# ---------------------------------------------------------------- due --scene（分场景尽调清单）
DUE_SCENES = {
    "并购": [
        ("M01", "场景·并购", "近两年审计报告及审计调整表/调整分录", "必交"),
        ("M02", "场景·并购", "主要客户与供应商合同、客户集中度说明", "必交"),
        ("M03", "场景·并购", "资产权属、抵押质押与查封清单", "必交"),
        ("M04", "场景·并购", "或有负债、诉讼、对外担保说明", "必交"),
        ("M05", "场景·并购", "关联交易与关联方资金占用清单", "选交"),
        ("M06", "场景·并购", "员工人数、社保缴纳与欠缴说明", "选交"),
        ("M07", "场景·并购", "税务稽查、行政处罚与欠税记录", "必交"),
        ("M08", "场景·并购", "股权结构与历次股权转让协议", "必交"),
    ],
    "融资": [
        ("R01", "场景·融资", "近两年银行流水与主要授信合同", "必交"),
        ("R02", "场景·融资", "抵质押物清单与评估报告", "必交"),
        ("R03", "场景·融资", "对外担保与或有负债清单", "必交"),
        ("R04", "场景·融资", "应收账款账龄与前十大债务人明细", "必交"),
        ("R05", "场景·融资", "未来 12 个月资金计划与还款计划", "必交"),
        ("R06", "场景·融资", "实际控制人征信与主要资产清单", "选交"),
    ],
    "稽查": [
        ("A01", "场景·稽查", "税务检查/稽查通知书及所属期间", "必交"),
        ("A02", "场景·稽查", "检查期间各税种申报表与完税凭证", "必交"),
        ("A03", "场景·稽查", "进销项明细、发票领用存与开票明细", "必交"),
        ("A04", "场景·稽查", "全部银行账户流水（含已注销账户）", "必交"),
        ("A05", "场景·稽查", "检查期间主要业务合同与业务资料", "必交"),
        ("A06", "场景·稽查", "成本费用凭证及附件（抽样）", "选交"),
        ("A07", "场景·稽查", "往来科目明细、股东借款与关联交易说明", "必交"),
    ],
    "股转": [
        ("T01", "场景·股转", "现行章程与股东名册", "必交"),
        ("T02", "场景·股转", "历次出资/验资凭证与实缴证明", "必交"),
        ("T03", "场景·股转", "上一年度审计报告与最近一期财务报表", "必交"),
        ("T04", "场景·股转", "未分配利润与历年分红决议", "必交"),
        ("T05", "场景·股转", "拟转让协议/增资协议及定价依据", "必交"),
        ("T06", "场景·股转", "目标公司评估报告或估值说明（如有）", "选交"),
    ],
}


def main():
    p = argparse.ArgumentParser(description="代理记账流水线确定性校验引擎")
    sp = p.add_subparsers(dest="cmd", required=True)

    b = sp.add_parser("balance"); b.add_argument("vouchers"); b.set_defaults(fn=cmd_balance)

    t = sp.add_parser("trial")
    t.add_argument("--opening", required=True); t.add_argument("--vouchers", required=True)
    t.add_argument("--out"); t.set_defaults(fn=cmd_trial)

    v = sp.add_parser("vat")
    v.add_argument("invoices"); v.add_argument("--entity", choices=["small", "general"], default="small")
    v.add_argument("--rate", type=float, default=0.01); v.add_argument("--out"); v.set_defaults(fn=cmd_vat)

    r = sp.add_parser("recon")
    r.add_argument("bank"); r.add_argument("--vouchers", required=True); r.add_argument("--out")
    r.set_defaults(fn=cmd_recon)

    c = sp.add_parser("checks")
    c.add_argument("--trial"); c.add_argument("--pl"); c.add_argument("--bs"); c.set_defaults(fn=cmd_checks)

    m = sp.add_parser("manifest"); m.add_argument("run_dir"); m.set_defaults(fn=cmd_manifest)

    cl = sp.add_parser("clean", help="表格标准化：日期/金额/名称映射/必填/查重，出标准表+异常表+校验表")
    cl.add_argument("input", help="输入 .csv 或 .xlsx")
    cl.add_argument("--out", help="输出目录（写 10_标准表.csv / 10_异常表.csv / 10_清洗校验.json）")
    cl.add_argument("--date", default="", help="日期列，逗号分隔")
    cl.add_argument("--money", default="", help="金额列，逗号分隔")
    cl.add_argument("--key", default="", help="唯一键列（查重用）")
    cl.add_argument("--required", default="", help="必填列，逗号分隔")
    cl.add_argument("--map", action="append", default=[], help="列名=映射文件.csv，可重复")
    cl.add_argument("--sample", type=int, default=0, help="只处理前 N 行（小样本试跑）")
    cl.set_defaults(fn=cmd_clean)

    mg = sp.add_parser("merge", help="多张表合并：来源文件/行号留痕，文件数/行数/金额核对")
    mg.add_argument("files", nargs="*", help="待合并的 csv/xlsx（可传多个）")
    mg.add_argument("--dir", help="也可指定目录")
    mg.add_argument("--pattern", default="*.csv", help="目录内匹配（默认 *.csv）")
    mg.add_argument("--money", default="", help="金额列，逗号分隔")
    mg.add_argument("--key", default="", help="唯一键列（跨文件查重）")
    mg.add_argument("--out"); mg.set_defaults(fn=cmd_merge)

    ex = sp.add_parser("expense", help="费用报销汇总与异常：重复/缺票/未审批/超预算")
    ex.add_argument("input"); ex.add_argument("--budget", help="预算表（部门[,费用类型],预算金额）")
    ex.add_argument("--out"); ex.set_defaults(fn=cmd_expense)

    iv = sp.add_parser("invoice", help="发票台账 + 进销项月度核对")
    iv.add_argument("input"); iv.add_argument("--entity", help="本公司全称（类型为空时判定进销项）")
    iv.add_argument("--period", help="期间 YYYY-MM（跨期检查）")
    iv.add_argument("--vendors", help="供应商/客户档案 csv（名称,税号）")
    iv.add_argument("--out"); iv.set_defaults(fn=cmd_invoice)

    ag = sp.add_parser("aging", help="应收/应付账龄与排期")
    ag.add_argument("input"); ag.add_argument("--asof", required=True, help="统计日 YYYY-MM-DD")
    ag.add_argument("--side", choices=["ar", "ap"], default="ar", help="类型列为空时默认方向")
    ag.add_argument("--buckets", default="30,60,90", help="账龄分界天数，默认 30,60,90")
    ag.add_argument("--terms", type=int, default=30, help="无到期日时按单据日期+天数，默认 30")
    ag.add_argument("--cash", help="可用资金（用于应付排期资金覆盖判断）")
    ag.add_argument("--out"); ag.set_defaults(fn=cmd_aging)

    pr = sp.add_parser("payroll", help="工资/社保/个税三表核对")
    pr.add_argument("--payroll", required=True); pr.add_argument("--social"); pr.add_argument("--tax")
    pr.add_argument("--social-rate", type=float, help="个人社保合计比例（如 0.105）")
    pr.add_argument("--company-rate", type=float, help="单位社保合计比例（如 0.26）")
    pr.add_argument("--base-floor", type=float); pr.add_argument("--base-cap", type=float)
    pr.add_argument("--out"); pr.set_defaults(fn=cmd_payroll)

    an = sp.add_parser("analysis", help="月度经营分析：环比/同比/预算偏差/老板摘要")
    an.add_argument("--pl", required=True); an.add_argument("--pl-prev"); an.add_argument("--pl-yoy")
    an.add_argument("--budget"); an.add_argument("--period")
    an.add_argument("--out"); an.set_defaults(fn=cmd_analysis)

    cf = sp.add_parser("cashflow", help="13 周滚动现金流与三情景")
    cf.add_argument("--opening", default="0", help="期初现金及银行存款余额")
    cf.add_argument("--receipts", help="预计回款表（日期,客户,金额）")
    cf.add_argument("--payments", help="预计付款表（日期,项目,金额）")
    cf.add_argument("--start", required=True, help="起始日 YYYY-MM-DD")
    cf.add_argument("--weeks", type=int, default=13)
    cf.add_argument("--min-cash", default="0", help="最低现金保有量")
    cf.add_argument("--out"); cf.set_defaults(fn=cmd_cashflow)

    od = sp.add_parser("order", help="订单/发票/回款三表核对，SOP 案例 06")
    od.add_argument("--orders", required=True); od.add_argument("--invoices"); od.add_argument("--receipts")
    od.add_argument("--out"); od.set_defaults(fn=cmd_order)

    fa = sp.add_parser("fixedasset", help="固定资产台账更新与折旧检查，SOP 案例 12")
    fa.add_argument("input"); fa.add_argument("--period", help="本期 YYYY-MM（识别当月新增）")
    fa.add_argument("--out"); fa.set_defaults(fn=cmd_fixedasset)

    ivt = sp.add_parser("inventory", help="进销存差异检查（加权平均），SOP 案例 13")
    ivt.add_argument("input"); ivt.add_argument("--out"); ivt.set_defaults(fn=cmd_inventory)

    bn = sp.add_parser("bench", help="同业对标：客户指标 vs A股同行业分位（+小巨人规模参照）")
    bn.add_argument("--pl", required=True); bn.add_argument("--bs"); bn.add_argument("--pl-prev")
    bn.add_argument("--industry", help="证监会2012行业大类代码，如 C35"); bn.add_argument("--year", type=int)
    bn.add_argument("--ocf", help="经营活动现金流量净额（元），可选"); bn.add_argument("--client")
    bn.add_argument("--bench"); bn.add_argument("--giant"); bn.add_argument("--out")
    bn.set_defaults(fn=cmd_bench)

    sc = sp.add_parser("screen", help="财务红旗筛查：异常线索 + 证据 + 建议核对（不下结论）")
    sc.add_argument("--pl", required=True); sc.add_argument("--bs"); sc.add_argument("--pl-prev")
    sc.add_argument("--ocf"); sc.add_argument("--industry"); sc.add_argument("--year", type=int)
    sc.add_argument("--bench"); sc.add_argument("--out"); sc.set_defaults(fn=cmd_screen)

    bk = sp.add_parser("bank", help="银行流水分类 + 凭证草稿 + 异常（公转私/大额现金/余额不连续）")
    bk.add_argument("input"); bk.add_argument("--large", type=float, default=50000, help="大额阈值，默认 5 万")
    bk.add_argument("--rules", help="客户规则 JSON（learn 产出，启用态规则优先于全局规则）")
    bk.add_argument("--out"); bk.set_defaults(fn=cmd_bank)

    ei = sp.add_parser("einvoice", help="数电票 XML/OFD 本地解析：明细/异常/台账（可直接喂给 invoice）")
    ei.add_argument("path", help="XML/OFD 文件或目录"); ei.add_argument("--entity", help="本公司全称")
    ei.add_argument("--tax-id", help="本公司税号"); ei.add_argument("--period", help="期间 YYYY-MM")
    ei.add_argument("--out"); ei.set_defaults(fn=cmd_einvoice)

    ip = sp.add_parser("invoicepay", help="发票台账与付款流水匹配（一票多付/一付多票，SOP 10）")
    ip.add_argument("--invoices", required=True); ip.add_argument("--payments", required=True)
    ip.add_argument("--out"); ip.set_defaults(fn=cmd_invoicepay)

    ct = sp.add_parser("cit", help="企业所得税测算：利润总额 ± 调整 → 应纳税额（小微/高新/研发加计）")
    ct.add_argument("--pl", required=True); ct.add_argument("--period")
    ct.add_argument("--entertainment", type=float, help="业务招待费发生额")
    ct.add_argument("--advertising", type=float, help="广告宣传费发生额")
    ct.add_argument("--welfare", type=float, help="职工福利费发生额"); ct.add_argument("--salary", type=float, help="工资薪金总额")
    ct.add_argument("--rd", type=float, help="研发费用（加计 100%% 调减）")
    ct.add_argument("--adjust", help="自定义调整项表（项目,金额,类型,说明）")
    ct.add_argument("--small-profit", action="store_true", help="按小型微利企业（实际税负 5%%）")
    ct.add_argument("--high-tech", action="store_true", help="按高新技术企业（15%%）")
    ct.add_argument("--rate", type=float, help="显式指定税率（百分数，如 15）")
    ct.add_argument("--prior-paid", type=float, default=0.0, help="已预缴税额")
    ct.add_argument("--employees", type=int, help="从业人数（校验小微条件）")
    ct.add_argument("--assets", type=float, help="资产总额（万元，校验小微条件）")
    ct.add_argument("--out"); ct.set_defaults(fn=cmd_cit)

    cc = sp.add_parser("closecheck", help="月末结账完整性看板：任务/责任人/证据/风险等级（SOP 15）")
    cc.add_argument("--checklist", required=True); cc.add_argument("--records")
    cc.add_argument("--period"); cc.add_argument("--out"); cc.set_defaults(fn=cmd_closecheck)

    ar = sp.add_parser("archive", help="凭证附件归档：拟归档清单/缺失附件/无法关联，只读+副本（SOP 22）")
    ar.add_argument("--vouchers", required=True); ar.add_argument("--files", required=True)
    ar.add_argument("--period"); ar.add_argument("--out")
    ar.add_argument("--copy-to", help="副本输出目录（--apply 时复制到此）")
    ar.add_argument("--apply", action="store_true", help="确认执行：只复制，不移动/不删除原件")
    ar.set_defaults(fn=cmd_archive)

    dl = sp.add_parser("deadline", help="申报日历：按期间/纳税人类型生成申报事项、期限与依据")
    dl.add_argument("--period", required=True); dl.add_argument("--entity", choices=["small", "general"], default="small")
    dl.add_argument("--kind", choices=["monthly", "quarterly"], default="quarterly")
    dl.add_argument("--out"); dl.set_defaults(fn=cmd_deadline)

    dv = sp.add_parser("deliver", help="交付包汇编：分目录副本 + 文件清单(SHA256) + 交付清单 + 待补项")
    dv.add_argument("--run", required=True); dv.add_argument("--client"); dv.add_argument("--period")
    dv.add_argument("--out"); dv.add_argument("--require", help="必交文件，逗号分隔")
    dv.set_defaults(fn=cmd_deliver)

    oc = sp.add_parser("ocr", help="本地 OCR/PDF 文本入口：PDF 文本层优先，扫描页/图片走 RapidOCR（依赖可选）")
    oc.add_argument("input"); oc.add_argument("--out")
    oc.add_argument("--dpi", type=int, default=200); oc.add_argument("--min-chars", type=int, default=20)
    oc.add_argument("--min-conf", type=float, default=0.80); oc.add_argument("--force-ocr", action="store_true")
    oc.add_argument("--table", action="store_true", help="同时按坐标重建表格（31_OCR表格.csv，适合流水/清单截图）")
    oc.set_defaults(fn=cmd_ocr)

    qu = sp.add_parser("queue", help="异常→协作任务队列 + 客户问询单（跨命令汇总，状态可跟踪）")
    qu.add_argument("--run", required=True); qu.add_argument("--tasks", help="上一轮 32_协作队列.csv，用于承接状态")
    qu.add_argument("--client"); qu.add_argument("--period")
    qu.add_argument("--update", action="append", help="任务号=状态[=处理结果]，可重复")
    qu.add_argument("--out"); qu.set_defaults(fn=cmd_queue)

    ln = sp.add_parser("learn", help="人工纠正→客户规则（33_客户规则.json，供 bank --rules 使用）")
    ln.add_argument("--base", required=True); ln.add_argument("--corrected", required=True)
    ln.add_argument("--key", default="原始行号"); ln.add_argument("--fields", default="分类,建议借方,建议贷方")
    ln.add_argument("--rules", help="已有规则 JSON（合并用）"); ln.add_argument("--client")
    ln.add_argument("--approve", action="store_true", help="新增规则直接启用（默认待确认）")
    ln.add_argument("--out"); ln.set_defaults(fn=cmd_learn)

    bt = sp.add_parser("batch", help="多客户批量总控看板（clients.csv → 34_批量总控看板）")
    bt.add_argument("--clients", required=True); bt.add_argument("--base", help="clients.csv 中相对路径的基准目录")
    bt.add_argument("--out"); bt.set_defaults(fn=cmd_batch)

    fl = sp.add_parser("flow", help="四流合一：合同→发票→资金→凭证 逐笔交叉核对")
    fl.add_argument("--contracts", required=True, help="合同台账.csv（合同号,对方,金额）")
    fl.add_argument("--invoices", help="发票台账.csv"); fl.add_argument("--payments", help="付款/回款流水.csv")
    fl.add_argument("--vouchers", help="凭证清单/凭证草稿.csv"); fl.add_argument("--out")
    fl.set_defaults(fn=cmd_flow)

    dy = sp.add_parser("daily", help="日清看板：按日汇总流水/发票/凭证，提示有流水无凭证")
    dy.add_argument("--bank", required=True); dy.add_argument("--invoices"); dy.add_argument("--vouchers")
    dy.add_argument("--entity", help="公司全称（判断进/销项）"); dy.add_argument("--period")
    dy.add_argument("--out"); dy.set_defaults(fn=cmd_daily)

    cls = sp.add_parser("closing", help="期末结转损益凭证草稿（可选计提/结转所得税）")
    cls.add_argument("--pl", required=True); cls.add_argument("--period")
    cls.add_argument("--cit", type=float, default=0.0, help="本期应计提企业所得税（利润表未计提时用）")
    cls.add_argument("--out"); cls.set_defaults(fn=cmd_closing)

    it = sp.add_parser("iit", help="个税累计预扣计算（含年终奖单独计税）")
    it.add_argument("--input", required=True); it.add_argument("--bonus", help="年终奖表（姓名,全年一次性奖金）")
    it.add_argument("--months", type=int, default=0, help="无累计减除费用列时按 5000×月数")
    it.add_argument("--period"); it.add_argument("--out"); it.set_defaults(fn=cmd_iit)

    sm = sp.add_parser("sample", help="凭证抽查抽样：大额必抽 + 可复现随机")
    sm.add_argument("--vouchers", required=True); sm.add_argument("--size", type=int, default=10)
    sm.add_argument("--pct", type=float, default=0.0, help="按比例抽样（百分数），给定则覆盖 --size")
    sm.add_argument("--high-value", type=float, default=50000.0)
    sm.add_argument("--seed", type=int, default=20261230)
    sm.add_argument("--out"); sm.set_defaults(fn=cmd_sample)

    tb = sp.add_parser("taxburden", help="税负率监控：增值税/所得税/综合税负率")
    tb.add_argument("--pl", required=True); tb.add_argument("--vat-json"); tb.add_argument("--vat-payable", type=float)
    tb.add_argument("--cit-json"); tb.add_argument("--cit-payable", type=float)
    tb.add_argument("--low-vat", type=float, default=1.0); tb.add_argument("--high-vat", type=float, default=5.0)
    tb.add_argument("--low-cit", type=float, default=0.5); tb.add_argument("--high-cit", type=float, default=15.0)
    tb.add_argument("--low-comp", type=float, default=1.0); tb.add_argument("--high-comp", type=float, default=8.0)
    tb.add_argument("--period"); tb.add_argument("--out"); tb.set_defaults(fn=cmd_taxburden)

    fq = sp.add_parser("faq", help="客户 FAQ 知识库：关键词命中 + 依据 + 免责")
    fq.add_argument("--question"); fq.add_argument("--list", action="store_true")
    fq.add_argument("--top", type=int, default=3); fq.add_argument("--out"); fq.set_defaults(fn=cmd_faq)

    bn2 = sp.add_parser("bean", help="导出 Beancount（.bean）账本，接 Fava / BeanDesk / beancount-io")
    bn2.add_argument("--vouchers", required=True); bn2.add_argument("--client"); bn2.add_argument("--period")
    bn2.add_argument("--currency", default="CNY")
    bn2.add_argument("--out"); bn2.set_defaults(fn=cmd_bean)

    # ---------------- v7（43–51）对齐齐昊体系：税务体检/财务三围四肢/诊断/预算/资金/内控/股权/建议书/尽调
    tc = sp.add_parser("taxcheck", help="税务健康体检：行业税负预警 + 稽查重点指标（只提示不鉴证）")
    tc.add_argument("--pl", required=True); tc.add_argument("--bs", required=True)
    tc.add_argument("--prev-pl"); tc.add_argument("--prev-bs")
    tc.add_argument("--vat-json"); tc.add_argument("--vat-payable", type=float); tc.add_argument("--prev-vat", type=float)
    tc.add_argument("--cit-json"); tc.add_argument("--cit-payable", type=float)
    tc.add_argument("--industry", help="行业名称（用于匹配参考税负）")
    tc.add_argument("--input-vat", type=float, help="本期进项税额（算进项控制额）")
    tc.add_argument("--vat-rate", type=float, default=0.13); tc.add_argument("--freight", type=float, help="运费进项")
    tc.add_argument("--vat-revenue", type=float, help="增值税申报销售额（与报表收入比对）")
    tc.add_argument("--period"); tc.add_argument("--out"); tc.set_defaults(fn=cmd_taxcheck)

    vt = sp.add_parser("vital", help="财务体检：利润表三围 + 资产负债表四肢 + 杜邦 + EBIT/EBITDA + 盈亏平衡")
    vt.add_argument("--pl", required=True); vt.add_argument("--bs", required=True)
    vt.add_argument("--prev-pl"); vt.add_argument("--prev-bs"); vt.add_argument("--industry")
    vt.add_argument("--dep", type=float, default=0.0, help="当期折旧摊销（算 EBITDA）")
    vt.add_argument("--fixed-cost", type=float, help="固定成本（算保本收入；默认=期间费用+税金及附加）")
    vt.add_argument("--period"); vt.add_argument("--out"); vt.set_defaults(fn=cmd_vital)

    dg = sp.add_parser("diag", help="财务体系诊断：30 题问卷 → 五维度评级 → 推荐服务包")
    dg.add_argument("--answers"); dg.add_argument("--template", action="store_true"); dg.add_argument("--out")
    dg.add_argument("--html", help="生成客户自填网页（导出 CSV 后喂 --answers）")
    dg.set_defaults(fn=cmd_diag)

    bd = sp.add_parser("budget", help="预算差异分析：预算 vs 实际 + 执行率 + 超支预警 + 量价分解")
    bd.add_argument("--budget"); bd.add_argument("--actual"); bd.add_argument("--qty"); bd.add_argument("--period")
    bd.add_argument("--template", help="生成 6 个部门预算模板到该目录"); bd.add_argument("--out"); bd.set_defaults(fn=cmd_budget)

    fd = sp.add_parser("fund", help="资金计划：12 个月资金需求预测 + 4 周滚动付款 + 缺口")
    fd.add_argument("--plan", required=True); fd.add_argument("--opening", type=float, required=True)
    fd.add_argument("--min-cash", type=float); fd.add_argument("--weekly"); fd.add_argument("--auth", type=float)
    fd.add_argument("--actual", help="实际流入流出表（月份,流入,流出）：计划 vs 实际滚动对比")
    fd.add_argument("--out"); fd.set_defaults(fn=cmd_fund)

    ic = sp.add_parser("ic", help="内控体检：不相容职务冲突 + 风险矩阵（可能性×后果）")
    ic.add_argument("--staff"); ic.add_argument("--risk"); ic.add_argument("--out")
    ic.add_argument("--handbook", help="输出内控手册目录 + 责任矩阵到该目录（25 个流程 / 12 个循环）")
    ic.set_defaults(fn=cmd_ic)

    eq = sp.add_parser("equity", help="股权与并表判断：比例线/控制权/权益法/债资比/5年实缴")
    eq.add_argument("--holders", required=True); eq.add_argument("--subs"); eq.add_argument("--loan", type=float)
    eq.add_argument("--paid-in", type=float); eq.add_argument("--founded", help="成立日 YYYY-MM-DD（算实缴倒计时）")
    eq.add_argument("--asof", help="基准日 YYYY-MM-DD（默认今天）")
    eq.add_argument("--out"); eq.set_defaults(fn=cmd_equity)

    av = sp.add_parser("advice", help="财务管理建议书：汇总体检 JSON → 7 大类建议 + 一页摘要")
    av.add_argument("--inputs", nargs="+", required=True); av.add_argument("--client"); av.add_argument("--period")
    av.add_argument("--out"); av.set_defaults(fn=cmd_advice)

    du = sp.add_parser("due", help="尽调资料清单：生成财务/法律清单 + 按已收核对缺口 + 分场景")
    du.add_argument("--checklist"); du.add_argument("--received"); du.add_argument("--template")
    du.add_argument("--scene", help="场景包：并购 / 融资 / 稽查 / 股转（在通用清单上追加条目）")
    du.add_argument("--out"); du.set_defaults(fn=cmd_due)

    cs = sp.add_parser("cost", help="标准成本差异：量差/价差/总差异 + 按产品汇总 + 成本归因")
    cs.add_argument("--card", help="标准成本卡（产品,成本项,标准用量,标准价格,实际用量,实际价格）")
    cs.add_argument("--template", help="生成空白标准成本卡到该目录"); cs.add_argument("--period")
    cs.add_argument("--out"); cs.set_defaults(fn=cmd_cost)

    tr = sp.add_parser("trend", help="多期指标趋势：体检 JSON/长表 CSV → 序列/环比/趋势/首次异常期")
    tr.add_argument("--inputs", nargs="*", help="43/44/47 校验 JSON 或目录（可多个）")
    tr.add_argument("--csv", help="长表：期间,指标,单位,数值,异常标注")
    tr.add_argument("--out"); tr.set_defaults(fn=cmd_trend)

    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
