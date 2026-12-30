# -*- coding: utf-8 -*-
"""生成 20 份演示样例（杭州澄川商贸有限公司 2026-11），写入 inbox/ 根目录以便网页端下拉直接选。
数据来自公开资料合成样例（虚构），附带一份故意做乱的客户来料台账用于演示清洗。
"""
import csv
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)  # accounting
SRC = os.path.join(ROOT, "inbox", "2026-11_澄川商贸_公开资料合成样例")
DST = os.path.join(ROOT, "inbox")

COPY_MAP = [
    ("04_银行流水_工行基本户.csv", "演示02_银行流水_工行基本户_2026-11.csv"),
    ("03_发票清单_22张.csv", "演示03_发票清单_2026-11.csv"),
    ("01_期初余额.csv", "演示04_期初余额_2026-11.csv"),
    ("02_记账凭证_43张.csv", "演示05_记账凭证_2026-11_43张.csv"),
    ("05_工资表_2026-11.csv", "演示06_工资表_2026-11.csv"),
    ("06_社保缴费表_2026-11.csv", "演示07_社保缴费表_2026-11.csv"),
    ("07_个税申报表_2026-11.csv", "演示08_个税申报表_2026-11.csv"),
    ("08_个税累计_2026-11.csv", "演示09_个税累计_2026-11.csv"),
    ("13_利润表_2026-11.csv", "演示10_利润表_2026-11.csv"),
    ("14_资产负债表_2026-11.csv", "演示11_资产负债表_2026-11.csv"),
    ("15_利润表_2026-10.csv", "演示12_利润表_2026-10.csv"),
    ("16_资产负债表_2026-10.csv", "演示13_资产负债表_2026-10.csv"),
    ("18_合同台账.csv", "演示14_合同台账_2026-11.csv"),
    ("19_付款流水_四流.csv", "演示15_付款流水_四流_2026-11.csv"),
    ("20_发票台账_四流.csv", "演示16_发票台账_四流_2026-11.csv"),
    ("21_凭证清单_四流.csv", "演示17_凭证清单_四流_2026-11.csv"),
    ("31_财务诊断答卷.csv", "演示18_财务诊断答卷_2026-11.csv"),
    ("22_月结清单.csv", "演示19_月结清单_2026-11.csv"),
    ("23_月结完成记录.csv", "演示20_月结完成记录_2026-11.csv"),
]


def read_csv(name):
    with open(os.path.join(SRC, name), encoding="utf-8-sig", newline="") as fp:
        return list(csv.reader(fp))


def write_csv(path, header, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(header)
        w.writerows(rows)


def make_messy():
    """客户来料：进销项台账（故意保留真实客户常发来的毛病）"""
    rows = read_csv("03_发票清单_22张.csv")[1:]
    # 取 16 行（前 5 张销项 + 11 张进项），重排成客户自制的台账样式
    picked = rows[:5] + rows[5:16]
    out = []
    for i, r in enumerate(picked, 1):
        _type, no, date, seller, buyer, amt, rate, tax, total = r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8]
        party = buyer if _type == "销项" else seller
        item = "地方特产礼盒" if _type == "销项" else "采购入库 / 费用"
        note = ""
        date_show, amt_show, tax_show, total_show = date, amt, tax, total
        if i == 2:
            date_show = "2026/11/11"            # 斜杠日期（引擎可归一）
            amt_show = "90,000"; tax_show = "900"; total_show = "90,900"
        elif i == 4:
            date_show = "2026.11.24"            # 点号日期（引擎可归一）
            amt_show = "¥83,000.00"; total_show = "￥83,830.00"
        elif i == 7:
            amt_show = "61,000.00 元"           # 带单位
        elif i == 9:
            date_show = "2026-13-01"; note = "客户手写月份有误"   # 无效日期 → 异常
        elif i == 11:
            amt_show = ""; note = "金额漏填"                         # 空金额 → 异常
        elif i == 13:
            date_show = ""; note = "缺开票日期"                      # 必填为空 → 异常
        elif i == 15:
            no = picked[0][1]                                         # 与第 1 行发票号重复
            note = "重复登记？"
        out.append([i, date_show, no, party, item, amt_show, rate if rate != "免税" else "免税", tax_show, total_show, note])
    write_csv(os.path.join(DST, "演示01_来料台账_乱表.csv"),
              ["序号", "开票日期", "发票号码", "往来单位", "商品名称", "金额", "税率", "税额", "价税合计", "备注"],
              out)



def patch_closecheck():
    """把月结完成记录里的证据路径改成本批次真实存在的文件，让 closecheck 能对上证据。"""
    p = os.path.join(DST, "演示20_月结完成记录_2026-11.csv")
    with open(p, encoding="utf-8-sig", newline="") as fp:
        rows = list(csv.reader(fp))
    hdr, body = rows[0], rows[1:]
    ci = hdr.index("证据路径")
    prefix = "inbox/2026-11_澄川商贸_公开资料合成样例/"
    m = {
        "04_银行流水_工行基本户.csv": "inbox/演示02_银行流水_工行基本户_2026-11.csv",
        "09_存货进销存_2026-11.csv": prefix + "09_存货进销存_2026-11.csv",
        "10_固定资产台账.csv": prefix + "10_固定资产台账.csv",
        "05_工资表_2026-11.csv": "inbox/演示06_工资表_2026-11.csv",
        "03_发票清单_22张.csv": "inbox/演示03_发票清单_2026-11.csv",
        "11_往来明细_应收应付.csv": prefix + "11_往来明细_应收应付.csv",
        "12_费用报销明细.csv": prefix + "12_费用报销明细.csv",
        "13_利润表_2026-11.csv": "inbox/演示10_利润表_2026-11.csv",
        "14_资产负债表_2026-11.csv": "inbox/演示11_资产负债表_2026-11.csv",
    }
    for r in body:
        v = r[ci].strip()
        if v:
            r[ci] = m.get(v, v)
    with open(p, "w", encoding="utf-8-sig", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(hdr)
        w.writerows(body)


def main():
    make_messy()
    for src, dst in COPY_MAP:
        shutil.copyfile(os.path.join(SRC, src), os.path.join(DST, dst))
    patch_closecheck()
    print("已生成 20 份演示样例，写入", DST)


if __name__ == "__main__":
    main()
