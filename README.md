# cn-acct-workflow

[![selfcheck](https://github.com/qiaoyichen7/cn-acct-workflow/actions/workflows/selfcheck.yml/badge.svg)](https://github.com/qiaoyichen7/cn-acct-workflow/actions/workflows/selfcheck.yml)

> 本地财会（代账）Agent 工作流：**11 道工序 · 60 个预设 · 50 条命令 · 8 个岗位**  
> 网页是手，引擎是脑，文件是根——每一步可复核、可重跑、可交接。

![首页](screenshots/01_home.png)

**中文** | [English](#english)

📑 **演示材料**：[三份 PPT](docs/slides/) · [员工教学手册](docs/教学_代账工作台员工网页使用教学.docx) · [人机分工与交付卡](docs/人机分工与交付卡.html)

---

## 这是什么

把「一户代账的一整个月」拆成 11 道首尾相接的工序，**每道工序一个网页**；员工在页面上选预设、选文件、点运行，调用本机确定性引擎 `acct_core.py` 的对应命令，结果（checks / 异常 / 产物文件）原样展示。

- **纯 Python 标准库**（3.9+），零第三方依赖，零订阅
- **不联网、不上云**：服务只监听 `127.0.0.1`，数据不出这台电脑
- **页面不计算**：所有数字出自引擎；同一输入跑两次，结果完全一样
- **不签字、不申报、不过账、不付款**：只出底稿、异常与待复核提示

| 编号 | 工序 | 一句话 | 岗位 |
|---|---|---|---|
| 01 | 单据归集与清洗 | 乱表 → 标准表 + 异常清单（带原始行号） | A |
| 02 | 银行流水 · 对账 · 资金计划 | 流水分类、逐笔对账、13 周现金流、12 个月资金计划 | A |
| 03 | 发票 · 往来 · 四流核对 | 发票台账、数电票解析、票款匹配、账龄、四流合一 | B |
| 04 | 制单 · 结转 · 日清 | 凭证试算、科目余额表、折旧/存货、期末结转 | C |
| 05 | 薪酬 · 社保 · 个税 | 三表核对、个税累计预扣、年终奖 | C |
| 06 | 出表 · 质检 · 关账 | 三表勾稽、月结看板、凭证抽查、红旗筛查 | D |
| 07 | 税费测算与税务体检 | 增值税、附加、所得税、税负率、14 项税务体检 | E |
| 08 | 经营分析与增值服务 | 老板摘要、三围四肢、预算/成本/趋势、同业对标 | F |
| 09 | 诊断 · 内控 · 股权 · 尽调 | 30 题诊断、内控、股权判断、尽调清单 | G |
| 10 | 归档与交付 | 附件归档、交付包 SHA256、批次完整性 | G |
| 11 | 运营总控与客服 | 任务队列、客户规则、多户看板、客户 FAQ | H |

---

## 快速开始

```bash
git clone https://github.com/qiaoyichen7/cn-acct-workflow.git
cd cn-acct-workflow

python selfcheck.py                      # 12 项自检，约 3 秒
python acct_web.py --port 8791 --open    # Windows 也可直接双击 acct_web.bat
```

浏览器打开 <http://127.0.0.1:8791/>。**要求：Python 3.9+、任意现代浏览器**，无需 `pip install`。

仓库里的 `inbox/` 自带 20 份演示来料（`演示01`–`演示20`）和两户完整样例，打开即可跑；`practice/2026-11/` 是带标准答案的练习包，`examples/` 里有两个完整批次的参考输出。

---

## 它长什么样

**01 清洗：16 行来料 → 12 行标准 + 4 行异常（错日期、漏金额、缺日期、票号重复）**

![clean](screenshots/02_clean_result.png)

**03 发票：22 张票进台账，估算增值税 4,500，状态「通过 · 有提示 2」**

![invoice](screenshots/05_invoice_result.png)

**06 三表勾稽：6 项全过**

![checks](screenshots/04_checks_result.png)

**结果页的「等价命令行」：页面上每一次点击，背后跑的都是这样一条可复现的命令**

![cli](screenshots/06_equivalent_cli.png)

**04 试算：43 张凭证 → 科目余额表（期末借贷 1,591,048.60）**

![trial](screenshots/03_trial_preview.png)

---

## 网页端：五步跑完一道工序

1. **选流程**：首页 / 进度板 / 左侧导航进 01–11
2. **选预设**：60 个预设自带必填项（如 `clean` 的日期列、金额列、唯一键）
3. **选输入**：下拉只列 `inbox/` 与 `testdata/` 里真实存在的文件，也可以上传
4. **定产物目录**：默认 `webout/<批次>/<目录>/`，必须在项目内
5. **点运行**：结果三态——**通过** / **有提示**（写「待持证人员复核」再走）/ **硬错误**（改源文件重跑，不手改产物）

---

## 也可以直接用命令行

```bash
# 清洗一张乱表
python skill/scripts/acct_core.py clean inbox/演示01_来料台账_乱表.csv \
  --date 开票日期 --money 金额,税额,价税合计 --key 发票号码 \
  --required 开票日期,发票号码 --out webout/demo/10_clean

# 43 张凭证试算
python skill/scripts/acct_core.py trial \
  --opening inbox/演示04_期初余额_2026-11.csv \
  --vouchers inbox/演示05_记账凭证_2026-11_43张.csv --out webout/demo/06_report

# 三表勾稽
python skill/scripts/acct_core.py checks \
  --trial webout/demo/06_report/06_科目余额表.csv \
  --pl inbox/演示10_利润表_2026-11.csv \
  --bs inbox/演示11_资产负债表_2026-11.csv

# 小规模增值税 / 小微所得税
python skill/scripts/acct_core.py vat inbox/演示03_发票清单_2026-11.csv --entity small --rate 0.01 --out webout/demo/07_tax
python skill/scripts/acct_core.py cit --pl inbox/演示10_利润表_2026-11.csv --period 2026-11 \
  --entertainment 2400 --salary 41700 --advertising 3000 --small-profit --out webout/demo/26_cit

python skill/scripts/acct_core.py --help        # 50 条命令
python skill/scripts/acct_core.py <cmd> --help  # 单条命令参数
```

命令统一输出 JSON（含 `ok` / `checks` / `errors` / `warnings`），产物写到 `--out` 目录（CSV / MD / JSON）。

---

## 架构

```
浏览器（web/：1 个首页 + 11 个流程页，纯静态）
   │   POST /api/run  {cmd, argv, out}        —— 页面不计算、不存数
   ▼
acct_web.py（本地服务，ThreadingHTTPServer，只监听 127.0.0.1）
   │   50 条命令白名单 · 路径限制在项目内 · 每次运行写 _logs/web_audit.jsonl
   ▼
skill/scripts/acct_core.py（引擎：约 7,900 行，Python 标准库，不联网）
   │   读 CSV → 算 → 跑 checks；同一输入，结果一样
   ▼
webout/<批次>/<目录>/*.csv + *.json + *.md  →  页面渲染 / 可打印的 A4 交接单
```

**三条硬边界**：页面不计算 ｜ 不签字、不申报、不过账、不付款 ｜ 数据不出这台电脑。

---

## 目录结构

```
cn-acct-workflow/
├─ acct_web.py            # 本地工作台服务（127.0.0.1，白名单 + 审计日志）
├─ acct_web.bat           # Windows 双击启动
├─ web_spec.py            # 12 个页面、60 个预设、50 条命令、8 个岗位的定义
├─ build_web.py           # 从 web_spec 生成 web/ 静态页
├─ selfcheck.py           # 开源版最小自检（12 项）
├─ web/                   # index.html + flow-01..11.html + assets/（+ 使用说明）
├─ skill/                 # cn-acct-workflow skill：引擎 + 参考 + 模板 + 基准
│  ├─ SKILL.md
│  ├─ scripts/acct_core.py     ← 唯一引擎
│  ├─ references/              ← 流程总览 / 政策基线 / 数据字典 / 行业标杆
│  └─ assets/                  ← 3 张模板 + 同业基准数据
├─ inbox/                 # 样例数据（全部虚构）
│  ├─ 2026-11_澄川商贸_公开资料合成样例/     ← 小规模纳税人（11 月 + 12 月）
│  ├─ 2026-11_禾木制造_一般纳税人对照样例/   ← 一般纳税人（进项、留抵、25%）
│  └─ 演示01…演示20.csv                       ← 20 份演示来料
├─ practice/2026-11/      # 练习包：9 张表 + 标准答案凭证 + 生成脚本
├─ examples/              # 参考解（8 阶段产物）+ 支线演示（含 44 项 extras）
├─ tools/demo/            # 演示复现脚本：造 20 份样例 / 无头截图 / 裁剪
├─ screenshots/           # 实机截图
└─ docs/                  # 验证记录、演示记录、对比/调研、3 份 PPT、教学手册、交付卡
```

---

## 样例数据（全部虚构）

| 样例 | 纳税人 | 看点 |
|---|---|---|
| 澄川商贸 | 小规模 | 3% 减按 1%；进项不得抵扣、计入存货成本；六税两费减半；小微 5%；含 11 月与 12 月两期，Q4 计提与年度汇算 |
| 禾木制造 | 一般纳税人 | 13% 货物 + 6% 服务；进项 184,800 全专票抵扣；上期留抵 20,000 抵减；附加/印花不减半；非小微 25%（招待费调增 10,200） |

- 每个样例目录里有 `README_来源与口径.md`，写清数据怎么编的、每个口径依据什么。
- `inbox/演示01_来料台账_乱表.csv` 故意留了 4 处真实毛病（错日期、空金额、缺日期、重复票号），给 `clean` 抓。
- 所有公司名、税号、金额均为虚构，按公开政策口径合成。

---

## 自检与文档

| 项 | 怎么跑 | 结果 |
|---|---|---|
| 开源版自检 | `python selfcheck.py` | **12/12**：环境 3 项 + 结构 1 项 + 引擎 8 条核心命令（clean / trial / vat / checks / cit / iit / flow / closecheck） |
| 完整版自检 | 作者本地环境 | 85/85：58 个 skill、43 条支线、60 个预设真跑、多套样例（依赖 WorkBuddy skill 集，不在本仓库） |

`docs/` 里有：

| 文件 | 内容 |
|---|---|
| `slides/01_给财会朋友的介绍.pptx` | 15 页介绍版：工作流 + 网页端导览 + 两户税负对照（小规模 vs 一般纳税人） |
| `slides/02_实机演示_20份样例.pptx` | 21 页实机演示：20 份样例、11 个流程、18 次运行、17 张实机截图 |
| `slides/03_员工讲解.pptx` | 19 页培训版：面向 A–H 岗位，逐页讲 11 个网页怎么用、怎么交接 |
| `教学_代账工作台员工网页使用教学.docx` | 员工使用手册：8 章、11 个网页逐个讲、预设表、常见坑、速查表 |
| `人机分工与交付卡.html` | 一页纸：人机分工、交接单样张、红线（浏览器直接打开） |
| `验证记录_公开资料合成样例_2026-12-30.md`、`验证记录_禾木制造一般纳税人对照_2026-12-30.md` | 两户样例的调试修正与引擎复核记录 |
| `演示记录_20份样例18次运行.md` | 20 份演示样例清单 + 18 次实机运行的命令与结果 |
| `对比_本地工作流与主流代账SaaS.docx` | 12 维度对比 + 五条结论 |
| `调研_东莞SaaS与本地搭配占比估算.docx` | 东莞「SaaS + 本地」搭配占比估算 |

---

## 设计原则

1. **页面不计算**：所有算术只在引擎里；网页只转发与展示。
2. **异常带行号**：不合并、不吞掉、不调平。
3. **三态结果**：通过 / 有提示 / 硬错误；红框未清不进下一步；黄提示写「待持证人员复核」再走。
4. **不手改产物**：错了改源文件重跑，产物可复现。
5. **留痕**：每次运行写审计日志；交付包带 SHA256；A4 交接单可打印。
6. **人机分工写进页面**：每页有岗位、上下游、验收清单、红线——谁做、交给谁不用问人。

---

## 用作 WorkBuddy skill（可选）

`skill/` 目录就是一个 WorkBuddy skill（`cn-acct-workflow`）。把它复制到 `~/.workbuddy/skills/` 即可被调用；也可用环境变量 `ACCT_ENGINE=/path/to/acct_core.py` 指向任意引擎位置。

---

## 边界与免责声明

- 本项目是**核算与复核辅助工具**，不构成税务、法律或投资意见。
- **不签字、不申报、不过账、不付款**；申报、签章与最终判断以持证人员及官方渠道为准。
- 样例数据全部虚构，仅用于演示与测试；请勿把未经脱敏的客户真实数据放入仓库。
- 政策口径会变：引擎把税率、减半、小微等做成参数，使用前请核对当期有效政策。

## License

[MIT](LICENSE) © 2026 qiaoyichen7

---

## English

**cn-acct-workflow** — a local, offline, human-in-the-loop accounting agent workflow for Chinese bookkeeping firms.

- **11 process pages** (one page per step), **60 presets** over **50 deterministic engine commands**, **8 roles**
- Pure Python stdlib (3.9+), **zero third-party dependencies**, no network; serves on `127.0.0.1` only
- The web UI **never calculates**: it forwards commands to `skill/scripts/acct_core.py` and renders `checks / errors / warnings / outputs`
- **Never signs, files, posts, or pays** — it only produces worksheets, exception lists and review flags
- `python selfcheck.py` runs 12 checks; `python acct_web.py --port 8791 --open` starts the workbench

Sample data (two fictional companies: small-scale taxpayer and general taxpayer) is included under `inbox/`.
