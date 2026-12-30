---
name: cn-acct-workflow
description: 中国中小企业代理记账流水线的总控编排。当用户要为一个客户一个月跑完整代账流程、问"这户该先做什么/哪一步没过/缺什么材料"、或要按阶段调度制单、对账、结转、出表、报税、复核时使用。把全流程拆成 8 个阶段，每阶段有交付物和硬性质量门，不合格不许进入下一阶段。
agent_created: true
---

# 代账流水线总控（cn-acct-workflow）

## 用途

用一个"阶段 + 质量门"的状态机，把一户一月的代账工作拆成 8 段，逐段调用子 skill，段段留痕。
核心信条：**算术交给脚本，判断交给人，措辞交给模型**；任何阶段没过门就停下，不许带病往下走。

## 何时使用

- 用户说"跑一下某某户 2026-11 这一户"、"从采集开始走一遍"、"现在卡在哪一步"；
- 要调度 `cn-acct-intake / extract / voucher / recon / close / report / tax / review` 中任一子流程；
- 要给一户建 run 目录、写任务单、出阶段进度报告。

## 不要用于

- 直接给出纳税申报的最终结论（申报确认、缴款必须人工）；
- 真实客户的对外报税、审计签字（无相应资质不得出具）。

## 目录约定（每户每月一个 run）

```
accounting/runs/<YYYY-MM>_<客户简称>/
  00_任务单.json          客户档案、税种、期间、期别、政策基准日
  run.json                状态机（每阶段 pending/done/blocked + 门禁结果）
  01_intake/   02_extract/   03_voucher/   04_recon/
  05_close/    06_report/    07_tax/       08_review/
```

文件名以 `manifest` 能识别的固定名称为准，见 `references/03_数据字典.md`。

## 八个阶段

| # | 阶段 | 调用 skill | 交付物 | 过门条件（全满足才算 done） |
|---|---|---|---|---|
| 1 | 归集 | cn-acct-intake | 01_单据清单.csv | 每张单据有唯一编号、来源、日期、类型；无重号 |
| 2 | 抽取与验真 | cn-acct-extract | 02_票据明细.csv、02_银行流水_标准.csv | ① 票面 金额+税额=价税合计 ② 税额=金额×税率 ③ 票号不重复 ④ 银行流水余额连续 |
| 3 | 规则制单 | cn-acct-voucher | 03_凭证草稿.csv、03_balance.json | `balance` 零错误；每张凭证有"依据单据号 + 置信度" |
| 4 | 对账 | cn-acct-recon | 04_对账结果.csv、04_recon.json | 银行流水 100% 匹配或有据可查的未达项 |
| 5 | 期末结转 | cn-acct-close | 05_月末结转.csv | 计提/结转 6 类齐全；损益类期末结平 |
| 6 | 出表 | cn-acct-report | 06_科目余额表/利润表/资产负债表、06_checks.json | `trial` 三组平衡；`checks` 六条全 OK |
| 7 | 税费 | cn-acct-tax | 07_增值税测算.csv、.json | 减免适用性有结论；申报表行次与账面可比 |
| 8 | 复核与留痕 | cn-acct-review | 08_复核记录.csv、08_质检报告.json | 逐张复核完成；异议闭环；准确率入账 |

## 支线场景（按需调用，不替代八阶段）

八阶段管"这户的账怎么做完"；下面各条支线管"客户发来的某张表先怎么处理 / 这些数字在同业什么位置"。**核心八阶段照走，支线按需插在对应阶段边上**；支线产物统一编号 10–53，不占核心 01–08 的 manifest。

| 支线 skill | 对应 SOP 案例 | 引擎命令 | 产物编号 | 插在哪 |
|---|---|---|---|---|
| `cn-acct-clean` | 01 / 04 / 21 | `clean` | 10_标准表/异常表/校验 | 进 01/02 之前 |
| `cn-acct-merge` | 02 | `merge` | 11_合并表/异常表/校验 | 进 01/02 之前 |
| `cn-acct-expense` | 03 / 04 / 18 | `expense` | 12_费用明细/汇总/预算/异常/校验 | 02 抽取后、03 制单前 |
| `cn-acct-invoice` | 06 / 09 / 11 | `invoice`、`order` | 13_发票台账/进销项核对；18_订单三表核对 | 02 抽取后、07 税费前 |
| `cn-acct-aging` | 07 / 08 | `aging` | 14_账龄明细/汇总/排期/异常/校验 | 06 出表后、催收/排付款前 |
| `cn-acct-payroll` | 14 | `payroll` | 15_三表核对/工资汇总/异常/校验 | 05 结转前（工资社保） |
| `cn-acct-analysis` | 16 / 17 / 19 / 20 | `analysis`、`cashflow` | 16_对比分析/经营分析/老板摘要；17_13周现金流 | 06 出表后 |
| `cn-acct-bench` | 16 / 17 / 20（体检） | `bench`、`screen` | 21_同业对标；22_财务筛查 | 06 出表后、08 复核时 |
| `cn-acct-bank` | 04 / 18（流水） | `bank` | 23_银行流水分类/凭证草稿/异常/校验 | 02 抽取后、03 制单前 |
| `cn-acct-einvoice` | 06 / 09 | `einvoice` | 24_电子发票明细/台账/异常/跳过/校验 | 02 抽取后（XML/OFD 数电票） |
| `cn-acct-invoicepay` | 10 | `invoicepay` | 25_发票付款匹配/付款明细/付款未匹配/异常/校验 | 13 发票之后、04 对账旁边 |
| `cn-acct-closecheck` | 15 | `closecheck` | 27_月结看板/异常/校验 | 05 结转后、08 复核前（关账门） |
| `cn-acct-deliver` | 22（含申报时限） | `archive`、`deadline`、`deliver` | 28_归档三表/29_申报日历/30_交付包 | 08 复核后收尾 |
| `cn-acct-ocr` | 01 / 04（入口） | `ocr` | 31_OCR明细/发票候选/文本/校验 | 01 归集后、02 抽取前（扫描件/图片 PDF） |
| `cn-acct-ops` | 15 / 22（运营） | `queue`、`learn`、`batch` | 32_协作队列/客户问询单；33_客户规则/学习报告/命中预览；34_批量总控看板 | 每轮收尾与跨户运营（可反复跑） |
| `cn-acct-flow` | 06 / 10（四流） | `flow`、`daily` | 35_四流合一/异常/校验；36_日清看板/异常/校验 | 04 对账后、06 出表前；日清每日 |
| `cn-acct-faq` | 06 / 09（客服） | `faq` | 41_客户FAQ | 客户提问时（随时） |
| `cn-acct-analysis`（经营财务） | 16 / 17 / 20 / 22（增值） | `vital`、`advice` | 44_财务体检；50_管理建议书 | 06 出表后、半年/年度交付 |
| `cn-acct-tax`（税务体检） | 09 / 11 / 19（增值） | `taxcheck` | 43_税务健康体检 | 07 税费后、季度/年度 |
| `cn-acct-review`（诊断入口） | 01 / 15 / 20（获客） | `diag` | 45_财务体系诊断 | 接客户前 / 每半年 |
| `cn-acct-analysis`（预算） | 16 / 17 / 20（预算） | `budget` | 46_预算差异 / 46_量价分解 | 季末、预算答辩后 |
| `cn-acct-ops`（资金） | 15 / 22（资金） | `fund` | 47_资金计划 / 47_四周付款预测 | 每月出表后、付款前 |
| `cn-acct-review`（内控） | 15 / 20（内控） | `ic` | 48_内控冲突 / 48_风险矩阵 | 半年度、岗位变动时 |
| `cn-acct-ops`（股权） | 22（股权/并表） | `equity` | 49_股权结构检查 / 49_并表判断 | 股权变动、年结、并购前 |
| `cn-acct-deliver`（尽调） | 22（收尾） | `due` | 51_尽调资料缺口 | 接客户前、并购/融资尽调 |

v4 支线的插入顺序（一条完整链）：`bank` + `einvoice`（进 02 后）→ `invoicepay`（13 发票后）→ `cit`（出表后）→ `closecheck`（关账门）→ `archive` + `deadline` + `deliver`（收尾）。

v5 运营链（跨户/跨轮）：`ocr`（扫描件先出文本候选）→ 各命令 → `queue`（所有异常表汇总成任务队列 + 客户问询单）→ 人改过的表喂 `learn` → `bank --rules` 下轮直接命中 → `batch`（多客户总控看板）。

v6 业务链（补入口与收尾的业务动作）：`flow`（合同→发票→资金→凭证四流核对）与 `daily`（按日汇总、抓有流水无凭证）→ `closing`（结转损益凭证草稿，可选 `--cit`）→ `iit`（个税累计预扣、年终奖单独计税）→ `sample`（大额必抽 + 可复现随机抽查）→ `taxburden`（增值税/所得税/综合税负率）→ `faq`（客户问答）→ `bean`（导出 Beancount 账本）。

v7 增值链（经营财务，挂在上面既有 skill 上，不新建 skill 目录；编号 43–51）：`diag`（30 题诊断 → 5 维度得分 → 推荐服务包，获客入口）→ `taxcheck`（14 项税务体检，季度/年度）→ `vital`（三围四肢 24 项 + 杜邦 + 盈亏平衡，一页体检单）→ `budget`（六类部门预算 + 量价分解）→ `fund`（12 月资金计划 + 四周付款预测 + 授权）→ `ic`（不相容职务 7 组 + 风险矩阵）→ `equity`（6 条比例线 + 并表四档 + 债资比）→ `advice`（汇总体检 JSON → 管理建议书）→ `due`（尽调清单 28/30 项 → 缺口与完整率）。**只做确定性计算，不出税务结论、不做筹划、不鉴证。**

v8 增强链（把体检连起来看、跟着实际数走；命令仍挂在既有 skill，不新建目录；编号 52–53）：`cost`（标准成本卡 → 量差/价差/总差异 → 按产品汇总 + 成本归因）与 `trend`（多期 43/44/47 校验 JSON 或长表 CSV → 序列/趋势/首次异常期）；v7 命令增强：`fund --actual`（计划 vs 实际滚动）、`equity --founded --asof`（实缴倒计时：新公司 5 年 / 存量 2032-06-30）、`ic --handbook <dir>`（内控手册目录 26 流程 12 循环 + 责任矩阵）、`diag --html <file>`（客户自填网页，导出 `45_财务诊断答卷.csv` 后仍由 `diag --answers` 计分）、`due --scene 并购|融资|稽查|股转`（场景包并入清单）。

`cn-acct-close` 里边还有两张表的引擎：`fixedasset`（固定资产折旧，19_*）与 `inventory`（进销存差异，20_*），做 05 阶段第 3、4 笔之前先跑它们。

支线共同的规矩：**先方案、小样本、全量、固化**；每组输出都带「主结果表 + 异常表 + 校验 JSON」；异常只提示不替代判断；每跑一条就 `journal.py log` 留一行。

## 前置关：数据清洗（cn-acct-clean）

客户来料是乱表（xlsx 日期/金额/名称格式混乱、有重复、多表要合并）时，先走 `cn-acct-clean`，不许带着脏字段进 01/02：

```bash
python <skills>/cn-acct-workflow/scripts/acct_core.py clean <输入.xlsx|csv> \
  --date 开票日期 --money 金额,税额,价税合计 --key 发票号码 \
  --required 开票日期,销售方,金额 --map 购买方=映射.csv [--sample 50] --out <run>/02_extract
```

产出 `10_标准表.csv` / `10_异常表.csv` / `10_清洗校验.json`，过门标准：**金额守恒 `input = standard + abnormal`（diff=0）**，异常全部带原始行号。原表永不动。

## 写动作前置闸门（cn-acct-gate）

凡"改状态"的动作——过账/反过账、红冲作废、付款、批量导入、申报缴款、主数据变更、对外报出报表——
先调 `cn-acct-gate` 出唯一结论（允许执行 / 仅出草稿 / 需授权后执行 / 禁止执行），结论写进 `08_review/08_gate_log.csv`。
**闸门说"仅出草稿"就只能是草稿，不因为用户催就放行。**

## 步骤

1. **读任务单 + 方案先行**：若 `00_任务单.json` 不存在，先向用户收齐 7 项（客户名、纳税人身份、申报期、行业、是否开专票、账套/科目体系、政策基准日）；缺项写 `TODO`，不猜。开工前先出 `00_处理方案.md`（场景 / 输入 / 字段 / 规则 / 输出 / 验收 / 人工复核），**等用户确认再动数据**（SOP：先方案 → 小样本 → 全量 → 固化）。
2. **建状态**：生成 `run.json`，八阶段初始为 `pending`，并写 `updated_at`。每阶段动作完成后用 `accounting/journal.py log` 追加一行 `99_处理日志.jsonl`（时间、阶段、输入、规则版本、前后行数与金额、异常数）。
3. **按顺序推进**：只从当前第一个非 done 的阶段开始；该阶段调用对应 skill，产出后跑质量门。
4. **过门即停**：门禁失败就在 `run.json` 记 `blocked` + 失败原因，向用户报告"第 N 阶段卡在 X，需要你提供 Y"，**不要**跳段。
5. **收尾**：调用 `cn-acct-review` 出质检报告后，向用户给出一页总结：本期收入/利润/应交税费/资产总计、3 个最大风险点、下期要做的事。

## 质量门命令（统一引擎）

```bash
python <skills>/cn-acct-workflow/scripts/acct_core.py clean  <原始.xlsx|csv> --date ... --money ... --key ... --map 列=映射.csv --out <run>/02_extract
python <skills>/cn-acct-workflow/scripts/acct_core.py balance  <run>/03_voucher/03_凭证草稿.csv
python <skills>/cn-acct-workflow/scripts/acct_core.py trial    --opening <opening.csv> --vouchers <v> --out <run>/06_report
python <skills>/cn-acct-workflow/scripts/acct_core.py vat      <run>/02_extract/02_票据明细.csv --entity small --out <run>/07_tax
python <skills>/cn-acct-workflow/scripts/acct_core.py recon    <run>/02_extract/02_银行流水_标准.csv --vouchers <v> --out <run>/04_recon
python <skills>/cn-acct-workflow/scripts/acct_core.py checks   --trial <run>/06_report/科目余额表.csv --pl ... --bs ...
python <skills>/cn-acct-workflow/scripts/acct_core.py manifest <run>

# 支线（按需）
python <skills>/cn-acct-workflow/scripts/acct_core.py merge      <文件...> --money 金额 --key 单号 --out <run>/11_merge
python <skills>/cn-acct-workflow/scripts/acct_core.py expense    <报销明细.csv> [--budget 预算.csv] --out <run>/12_expense
python <skills>/cn-acct-workflow/scripts/acct_core.py invoice    <发票清单.csv> --entity 公司全称 --period 2026-11 [--vendors 档案.csv] --out <run>/13_invoice
python <skills>/cn-acct-workflow/scripts/acct_core.py order      --orders <订单.csv> --invoices <发票.csv> --receipts <回款.csv> --out <run>/18_order
python <skills>/cn-acct-workflow/scripts/acct_core.py aging      <往来明细.csv> --asof 2026-11-30 [--cash 40000] --out <run>/14_aging
python <skills>/cn-acct-workflow/scripts/acct_core.py payroll    --payroll <工资.csv> --social <社保.csv> --tax <个税.csv> --out <run>/15_payroll
python <skills>/cn-acct-workflow/scripts/acct_core.py analysis   --pl <利润表.csv> [--pl-prev] [--pl-yoy] [--budget] --out <run>/16_analysis
python <skills>/cn-acct-workflow/scripts/acct_core.py cashflow   --opening 284520 --receipts <回款计划.csv> --payments <付款计划.csv> --start 2026-12-07 --out <run>/17_cashflow
python <skills>/cn-acct-workflow/scripts/acct_core.py fixedasset <固定资产台账.csv> --period 2026-11 --out <run>/19_fixedasset
python <skills>/cn-acct-workflow/scripts/acct_core.py inventory  <存货明细.csv> --out <run>/20_inventory
python <skills>/cn-acct-workflow/scripts/acct_core.py bench      --pl <利润表.csv> --bs <资产负债表.csv> --industry C35 --year 2025 [--pl-prev <上年>] [--ocf 金额] --out <run>/21_bench
python <skills>/cn-acct-workflow/scripts/acct_core.py screen     --pl <利润表.csv> --bs <资产负债表.csv> [--pl-prev <上年>] [--ocf 金额] --industry C35 --year 2025 --out <run>/22_screen

# v4 支线（按需）
python <skills>/cn-acct-workflow/scripts/acct_core.py bank       <银行流水.csv> [--large 50000] --out <run>/23_bank
python <skills>/cn-acct-workflow/scripts/acct_core.py einvoice   <XML/OFD 目录> --entity 公司全称 --tax-id 税号 --period 2026-11 --out <run>/24_einvoice
python <skills>/cn-acct-workflow/scripts/acct_core.py invoicepay --invoices <发票台账.csv> --payments <付款流水.csv> --out <run>/25_invoicepay
python <skills>/cn-acct-workflow/scripts/acct_core.py cit        --pl <利润表.csv> --period 2026-Q4 [--entertainment 金额] [--advertising 金额] [--welfare 金额 --salary 金额] [--rd 金额] [--adjust 表.csv] [--small-profit|--high-tech|--rate 25] [--prior-paid 金额] --out <run>/26_cit
python <skills>/cn-acct-workflow/scripts/acct_core.py closecheck --checklist <月结清单.csv> --records <完成记录.csv> --period 2026-11 --out <run>/27_closecheck
python <skills>/cn-acct-workflow/scripts/acct_core.py archive    --vouchers <凭证清单.csv> --files <附件目录> --period 2026-11 --out <run>/28_archive [--apply --copy-to <副本目录>]
python <skills>/cn-acct-workflow/scripts/acct_core.py deadline   --period 2026-12 --entity small --kind quarterly --out <run>/29_deadline
python <skills>/cn-acct-workflow/scripts/acct_core.py deliver    --run <run> --client 客户全称 --period 2026-11 --out <run>/交付包_2026-11

# v5 运营链（按需）
python <skills>/cn-acct-workflow/scripts/acct_core.py ocr        <扫描件/图片/PDF 目录> [--dpi 200] [--min-chars 20] [--min-conf 0.80] [--table] --out <run>/31_ocr
python <skills>/cn-acct-workflow/scripts/acct_core.py queue      --run <run> [--tasks <上轮32_协作队列.csv>] [--update "Q003=已解决=客户已补回单"] --client 客户全称 --period 2026-11 --out <run>/32_queue
python <skills>/cn-acct-workflow/scripts/acct_core.py learn      --base <run>/23_bank/23_银行流水分类.csv --corrected <人工修订.csv> [--rules <33_客户规则.json>] [--approve] --out <run>/33_learn
python <skills>/cn-acct-workflow/scripts/acct_core.py batch      --clients <批量客户.csv> --base <工作目录> --out <批量看板目录>
python <skills>/cn-acct-workflow/scripts/acct_core.py bank       <银行流水.csv> --rules <33_客户规则.json> --out <run>/23_bank

# v6 业务链（按需）
python <skills>/cn-acct-workflow/scripts/acct_core.py flow       --contracts <合同台账.csv> [--invoices 发票台账.csv] [--payments 付款流水.csv] [--vouchers 凭证.csv] --out <run>/35_flow
python <skills>/cn-acct-workflow/scripts/acct_core.py daily      --bank <流水分类.csv> [--invoices 发票台账.csv] [--vouchers 凭证.csv] --period 2026-11 --out <run>/36_daily
python <skills>/cn-acct-workflow/scripts/acct_core.py closing    --pl <利润表.csv> --period 2026-11 [--cit 500] --out <run>/37_closing
python <skills>/cn-acct-workflow/scripts/acct_core.py iit        --input <个税累计.csv> [--bonus 年终奖.csv] [--months N] --period 2026-11 --out <run>/38_iit
python <skills>/cn-acct-workflow/scripts/acct_core.py sample     --vouchers <凭证明细.csv> --size 10 [--pct 10] [--high-value 50000] [--seed 20261230] --out <run>/39_sample
python <skills>/cn-acct-workflow/scripts/acct_core.py taxburden  --pl <利润表.csv> [--vat-json 07_增值税测算.json] [--cit-payable 金额] --period 2026-11 --out <run>/40_taxburden
python <skills>/cn-acct-workflow/scripts/acct_core.py faq        --question "客户问题" [--top 3] --out <run>/41_faq
python <skills>/cn-acct-workflow/scripts/acct_core.py bean       --vouchers <凭证草稿.csv> [--client 客户全称] --period 2026-11 --out <run>/42_bean

# v7 增值链（按需，经营财务）
python <skills>/cn-acct-workflow/scripts/acct_core.py taxcheck   --pl <利润表_年度.csv> --bs <资产负债表_年度.csv> [--prev-pl <上年>] [--prev-bs <上年>] [--cit-payable 金额] [--vat-payable 金额] [--industry 批发] --out <run>/43_taxcheck
python <skills>/cn-acct-workflow/scripts/acct_core.py vital      --pl <利润表.csv> --bs <资产负债表.csv> [--pl-prev <上年>] [--bs-prev <上年>] [--dep 折旧摊销] --out <run>/44_vital
python <skills>/cn-acct-workflow/scripts/acct_core.py diag       --answers <答卷.csv> --out <run>/45_diag     # 或 --template 出空白卷
python <skills>/cn-acct-workflow/scripts/acct_core.py budget     --budget <预算.csv> --actual <实际.csv> [--qty <量价.csv>] --out <run>/46_budget   # 或 --template <dir> 出 6 部门模板
python <skills>/cn-acct-workflow/scripts/acct_core.py fund       --plan <资金计划.csv> --opening 300000 --min-cash 100000 [--weekly <四周.csv> --auth 100000] --out <run>/47_fund
python <skills>/cn-acct-workflow/scripts/acct_core.py ic         --staff <岗位.csv> [--risk <风险.csv>] --out <run>/48_ic
python <skills>/cn-acct-workflow/scripts/acct_core.py equity     --holders <股东.csv> [--subs <子公司.csv>] [--loan 金额 --paid-in 金额] --out <run>/49_equity
python <skills>/cn-acct-workflow/scripts/acct_core.py advice     --inputs <43…49 校验 JSON 或目录> --out <run>/50_advice
python <skills>/cn-acct-workflow/scripts/acct_core.py due        --template <dir>     # 或 --checklist <清单.csv> --received <已收.csv> --out <run>/51_due

# v8 增值链（按需）
python <skills>/cn-acct-workflow/scripts/acct_core.py cost       --card <标准成本卡.csv> [--period 2026] --out <run>/52_cost     # 或 --template <dir> 出空白卡
python <skills>/cn-acct-workflow/scripts/acct_core.py trend      --inputs <43/44/47校验json或目录...> [--csv <长表.csv>] --out <run>/53_trend
python <skills>/cn-acct-workflow/scripts/acct_core.py fund       --plan <资金计划.csv> --opening 120000 --min-cash 50000 --actual <实际数.csv> --out <run>/47_fund
python <skills>/cn-acct-workflow/scripts/acct_core.py equity     --holders <股东.csv> --founded 2021-05-01 --asof 2026-12-30 --out <run>/49_equity
python <skills>/cn-acct-workflow/scripts/acct_core.py ic         --handbook <目录>          # 内控手册目录 + 责任矩阵（26 流程 / 12 循环）
python <skills>/cn-acct-workflow/scripts/acct_core.py diag       --html <45_诊断问卷.html>  # 客户自填网页（导出 CSV 后回到 --answers）
python <skills>/cn-acct-workflow/scripts/acct_core.py due        --checklist <清单.csv> --received <已收.csv> --scene 并购 --out <run>/51_due
```

`manifest` 在八阶段之外还会列出 `extras`（10–53 是否存在，共 44 项），不改变 8/8 判定。

`bench`/`screen` 默认读取本 skill 自带的同业基准 `assets/bench/bench_annual.csv`（A股 2007–2025，22 个指标分位）与 `assets/bench/giant_bench.csv`（小巨人 2013–2025）；基准如何从原始面板构建、口径与限制见 `accounting/benchmark/` 与 `accounting/外部数据资产清点.md`。

`<skills>` = 本 skill 所在目录的上一级（默认 `~/.workbuddy/skills`）。任何子命令 exit code 非 0 视为门禁失败。

## 接到任意 Agent：MCP 服务

```bash
python <skills>/cn-acct-workflow/scripts/acct_mcp.py            # stdio MCP 服务（纯标准库，50 个子命令）
python <skills>/cn-acct-workflow/scripts/acct_mcp.py --selftest # 自检：initialize → tools/list → tools/call → 闸门
```

- 工具两个：`acct_run {command, args[]}`（子命令白名单）、`acct_guide {topic}`；资源五个（流程/字典/基准/政策）。
- 默认拦截写动作（`learn`、`archive --apply`、`queue --update`），放行需 `ACCT_MCP_ALLOW_WRITE=1`。
- 每次调用追加 `mcp_audit.jsonl`（prev/hash 哈希链）；`journal.py verify <run>` 可校验处理日志链是否被改。
- 客户端配置示例见 `cn-acct-ops` 与 `accounting/开源接入与适配层_2026-12.md`。

## 参考文件

- `references/00_流程总览.md`：八阶段的输入输出、人机分工、签字责任；
- `references/01_行业标杆.md`：四大与中大型事务所/ SaaS 的 agent 工作流，及本流程对它的借用点；
- `references/02_科目与政策基线.md`：常用科目、税率、减免政策（**参数必须复核**）；
- `references/03_数据字典.md`：各阶段 CSV 列名与状态机字段；
- `scripts/acct_core.py`：全部确定性校验（50 个子命令）；`scripts/acct_mcp.py`：MCP 服务端；`assets/templates/`：三张空白表头；`assets/bench/`：同业基准分位表（只读，勿改）。

## 红线

- 申报表、缴款、签章：**只出草案，不代签不代缴**；输出必须标注"待持证人员复核"。
- 无会计师事务所/代理记账资质，不得对外出具审计、鉴证或最终纳税申报意见。
- 客户实名数据（身份证、银行账号、报表）不得离开本地/约定环境；进外部模型前先脱敏。
- 政策参数（税率、减免、起征点）带基准日；与最新公告不一致时以公告为准，并改本 skill 的基线文件。
