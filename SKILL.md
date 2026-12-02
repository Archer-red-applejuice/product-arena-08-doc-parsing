---
name: pdf-layout-parsing
description: 科研 PDF 结构化解析 Skill。用于把文献 PDF 解析成可复核的结构化结果——修正双栏/多栏阅读顺序、识别章节层级、还原表格行列与公式符号、并让每段文字与每张表格都能指回原文页码与区块。Use when a task asks to parse a scientific PDF into structured blocks, recover multi-column reading order, extract tables/formulas/sections with page-level evidence, or fill a case output contract from a PDF. 触发词：PDF解析、文献文档解析、版式还原、多栏阅读顺序、表格结构提取、章节识别、公式保真、扫描件OCR。
version: 1.1.0
tags:
  - bohrium
  - science
---

# 科研 PDF 结构化解析

## 硬规则（违反任何一条都算失败）

1. **逐块逐行逐单元格提取，不概括。** 每个 PDF block、每个表格单元格、每个公式符号、每条脚注、每条图题都要落进 `document_structure`，禁止用「本文介绍了…」式概括代替逐块结构；缺一个都会拉低 `verification` 的块覆盖，并被 `selftest` 计为失败项。
2. **每块带定位。** 每个 paragraph/table/formula/caption 必须带 `page + block_id`，有坐标时带上 `x0/y0/x1/y1`；纯文本退化时至少给 `page + block_id`，禁止无定位的裸文本。
3. **双栏按栏读，不横读。** 多栏页必须先 `detect_columns` 再栏内按 y0 排序，禁止把左栏第一行与右栏第一行拼成一句。正文前若标题/署名坐标确实跨页中线（宽度至少 55% 页宽），归入 `reading_zone=front_matter` 先读；相邻同字号的标题续行保持在同一前置区。`arXiv:` 页边注按完整文字标识归为 `header_footer`，不得因为抽取字号大就成为章节标题或截断摘要。
4. **表格逐单元格。** 表格必须还原 `rows[][]` 与 `header[]` 及 `table.grid`，单元格归属清晰，禁止黏成一段、禁止把整表压成一句摘要。
5. **公式保真。** 希腊字母/上下标/特殊符号逐个还原到 `latex_or_text`，不抄错不省略不「≈」。
6. **读不出的如实标注。** 乱码/扫描失败/图片型表格进 `unreadable_blocks` / `image_blocks` / `uncertainty`，禁止靠上下文猜补。
7. **合同字段一字不差。** `output_contract` 字段名与 case.json 完全一致，全部出现在 result.json；缺失显式 `null`/`not_reported`/`not_applicable`。
8. **状态诚实。** 全文不完整标 `partial`，加密标 `blocked`，扫描件 OCR 失败标 `degraded`，不谎报 `ok`。

## 1. 目标与适用场景

把一份科研 PDF 解析成**可复核**的结构化结果，覆盖四个不变式：

| 不变式 | 含义 | 失败表现 |
|-|-|-|
| **提得全** | 正文、图表题注、脚注、参考文献逐字提取，不漏行不丢段，页眉页脚与正文分离 | 丢段、漏表、页眉页脚混进正文 |
| **排得对** | 双栏/多栏/跨栏/跨页内容按原版面顺序输出，不串栏不错行 | 相邻栏拼成一句、段落错序 |
| **拆得清** | 章节层级、表格行列与单元格归属、公式上下标与希腊字母还原成结构 | 章节扁平、表格黏成一团、公式失真 |
| **核得回** | 每段文字、每张表格指回原文页码与区块；读不出的如实标注 | 无法定位、靠猜补齐 |

图表与公式按**结构元素**识别，不需要理解其科学含义。

## 2. 输入契约（先做这件事，不假设）

1. 读 `/input/case.json`，记下 `case_id`、`output_contract`（最终 result.json 必须包含其全部字段）以及材料/PDF 的路径。
2. 读 `/input/task.md`，确认本案例的具体解析要求与证据范围。
3. 用文件工具列出 `/input/` 下实际存在的文件，**以实际文件为准**，不要依据题目标签臆造内容。
4. 把 `case_id` 写入工作目录 `case_id.txt`（脚本导出时会读取）。

工作目录约定：脚本用 `--work <工作目录>` 指定中间产物目录，用 `--input <case.json 所在目录>` 指定案例材料目录，用 `--output <最终产物目录>` 指定导出目录。本 Skill 的脚本入口从 Skill 自身安装目录解析，不要硬编码绝对路径：

```bash
SKILL_DIR="$(dirname "$(dirname "$(readlink -f "$0")")")"   # 若从脚本内自定位
# 更简单的通用写法：把本 SKILL.md 所在目录记作 $SKILL_DIR，
# 脚本位于 $SKILL_DIR/scripts/parse_pdf.py
```

运行环境为 `/app` 沙箱时：`WORK=/app/work`，`INPUT=/input`，`OUTPUT=/app/output`；本地复现时换成任意目录即可，脚本零依赖、零模型请求。

## 3. 五阶段工作流

### S0 — 提取文本（本地适配器优先，运行时工具兜底）

1. **首选**：调用本 Skill 自带的 `extract` 子命令，它会自动挑选本机可用的 PDF 提取后端（pymupdf / pdfplumber / pdfminer / pypdf），产出带坐标的 `pdf_blocks.json`，并判断有无文字层：

   ```bash
   python3 "$SKILL_DIR/scripts/parse_pdf.py" extract --pdf <PDF路径> --work "$WORK"
   ```

   - 产物：`$WORK/pdf_blocks.json`（canonical：`{"pages":[{"page":1,"width":..,"height":..,"blocks":[{"text","x0","y0","x1","y1","font","size"}]}]}`）与 `$WORK/extraction.json`（`backend/page_count/total_chars/text_layer/scanned/source_sha256`）。
   - 退出码：`0` 成功；`3` 无可用后端；`4` PDF 缺失或打不开。

2. **兜底**：若本地没有可用后端（退出码 3），改用运行时的 **pdf-text-tool** 提取文本；若返回为空或 `text_layer=false` / `scanned=true`（扫描版 PDF），改用 **pdf-render-tool** 渲染页面 + **ocr-tool** 做 OCR。把提取结果整理成与上面同构的 `$WORK/pdf_blocks.json`（尽量保留坐标与字号）。

3. 若工具只给纯文本、没有坐标，就写 `{"pages":[{"page":1,"text":"..."}]}` 或直接写 `$WORK/raw_text.txt`——脚本会退化为文本启发式解析，仍能保证「提得全」与「拆得清」。

### S1 — 归一化与阅读顺序（脚本，零模型请求）

```bash
python3 "$SKILL_DIR/scripts/parse_pdf.py" normalize --work "$WORK"
python3 "$SKILL_DIR/scripts/parse_pdf.py" structure --work "$WORK"
```

脚本做五件事：①把坐标归一化成统一 block；②按 x0 聚类检测栏位，栏内按 y0 排序得到**栏优先阅读顺序**（修正双栏串栏）；③按字号/编号/正则把块分类为 heading/body/table/formula/caption/footnote/header_footer，并给出每块的**分类置信度与证据**；④把表格块**自动重建为二维单元格网格**（`table.grid` + `n_rows` + `n_cols` + `header` + `rows`，按 `|`/制表符/多空格切列，跳过 `|---|---|` 分隔行）；⑤把首个标题之前的块归入 `role="preamble"` 的 section、把页眉页脚与空块/图片块分别记入 `header_footer_blocks` / `image_blocks` / `dropped_blocks`，不混进正文。

### S2 — 低置信回查（逐块核验，只在不确定时渲染）

- 脚本会把分类置信度低于阈值的块、以及分类为 heading/formula/table/caption 且置信度不足的块，统一列进 `low_confidence_blocks`（含 `confidence` 与 `evidence`）。**逐块回查这些块**：
  - 边界块（正文 vs 标题 vs 页眉页脚）：核对坐标与字号，确认归属。
  - 公式块：核对 `latex_or_text` 的希腊字母/上下标是否原样。
  - 表格块：核对 `rows[][]`、`header[]`、`n_rows/n_cols` 与单元格归属是否与原文一致。
- 对**多栏页面、跨页续表、跨栏大图、疑似表格**，用 **pdf-render-tool** 渲染对应页面，肉眼核对阅读顺序与表格边界。
- 回查结论分两种，都要把「块 → 结论 → 依据」写进**可执行修正文件 `$WORK/block_overrides.json`**（脚本在这里读取，是**唯一真正生效**的改类型/改表格入口），并写明 `reason`：
  - 改块类型：`[{"block_id": "p4-b16", "type": "body", "reason": "行内公式正文，非独立公式块"}]`。重跑 `structure` 后该块 `type` 变为 `body`、`classification_evidence` 变 `s2_override`、`confidence` 置 1，并记入 `change_records`。
  - 手工重拆表格单元格：`[{"block_id": "p8-b3", "grid_override": {"grid": [["a","b"],["1","2"]], "n_rows": 2, "n_cols": 2}, "reason": "自动切列黏连，手工按行/列重拆"}]`。导出时该表用你给的 grid（`table.grid_override: true`），不再用自动重建。
  - 仅确认无需改：`[{"block_id": "p11-b7", "reason": "核对无误"}]`。该块仍留在 `low_confidence_blocks`，但记入 `low_confidence_reviewed`，`selftest` C23 不再判失败。
- **`block_overrides.json` 之外没有别的改类型/改表格入口**：不要去改 `$WORK/pdf_blocks.json`（`structure` 每次都用原始文本重新分类，改了也不生效），也不要手改 `$WORK/structure.json`（会破坏 checksum）。

### S3 — 填充 output_contract 字段

1. 读 `/input/case.json` 的 `output_contract`，脚本会先**自动派生**每个字段的可计算取值（如 `fulltext`、`sections`、`tables`、`formulas`、`captions`、`figures`、`references`、`reading_order`、`title` 等）并写入 result.json；无法自动派生的字段显式 `null`，**不虚构字段名**。
2. 需要模型判断/加工的字段，把**实际值 + 证据**写入 `$WORK/contract.json`。写法：`{"value": <实际产出>, "note": "<推导/判断说明>", "evidence": [{"page": 1, "block_id": "p1-b3", "quote": "逐字原文摘录"}]}`。也可以只写裸产出值（脚本标 `override` 但**无证据、不计入覆盖**，慎用）。凡是有实质内容的字段**必须带 evidence（page + block_id + 逐字 quote）**，且 `value` 必须是 quote 的**逐字片段**（不要改写成新句子），否则逐字锚定失败。缺失写 `null`；材料未报告写 `{"value": null, "source": "not_reported"}`，不适用写 `{"value": null, "source": "not_applicable"}`。不要写 `output_contract` 键。导出时这些值会**覆盖**脚本自动派生的同名字段。
3. 每个结论/解析结果都要带上 **page + block_id + 原文摘录**（核得回），且摘录必须与原文块**逐字一致**。脚本导出时对每条证据做两层校验：①quote 是否逐字落在其声明的 `page` 对应的原文块里（**定位校验** `evidence_located`）；②**值本身是否是 quote 的逐字片段**（**逐字锚定** `value_grounded`，不是语义蕴含）。两层都过才标 `override_verified`（计入覆盖）；quote 定位失败、或值不是 quote 的逐字内容，一律标 `override_unsupported`（**不计入覆盖**，status 降为 `partial`，`selftest` 判失败）。工具只证明「答案文案逐字来自原文」，不证明「这句话在语义上支持结论」——后者由你在 `note` 里说明。
4. 读不出、无法判断、材料冲突的地方：写进 `uncertainty` / `unreadable_blocks`，**明确标注，不许猜**；未报告标 `not_reported`，不适用标 `not_applicable`。

### S4 — 导出与自检（脚本）

> ⚠️ **`--input` 必填，漏了会丢全部合同字段**：`export`/`selftest` 要靠 `--input` 找到 `case.json`（读取 `case_id` 与 `output_contract`）。漏传时脚本会**直接报错退出（码 2）**，不会静默回退到 `/input`。脚本会按 `--input` 目录 → `./input` → `../input` → `$WORK/../input` → `/input` → `.` 的顺序探测包含 `case.json` 的目录；都找不到就报错，务必显式传 `--input "$INPUT"`。

```bash
python3 "$SKILL_DIR/scripts/parse_pdf.py" export --work "$WORK" --input "$INPUT" --output "$OUTPUT"
python3 "$SKILL_DIR/scripts/parse_pdf.py" selftest --work "$WORK" --input "$INPUT" --output "$OUTPUT"
```

产出 `/app/output/result.json`、`/app/output/fulltext.md`（按阅读顺序的全文）、`/app/output/tables.csv`。导出时自动把 `$WORK/contract.json` 的字段合并进 result.json（result.json 已含 structure/reading_order/uncertainty/verification/contract_check 等基础字段），并确保 `output_contract` 字段名与 case.json 完全一致。

`selftest` 会跑 23 项可计算检查（C01–C15：result 存在、case_id、status 合法、合同字段齐全、reading_order 非空且可解析、块覆盖完整、无丢失块、块定位、表格网格合法、公式非空、fulltext 长度、tables.csv、contract_check 一致、确定性校验和一致；C16 quote 逐字匹配、C17 无 unsupported、C18 无 unresolved、C19 字段类型匹配、C20 空值不算覆盖、C21 证据定位全覆盖、C22 逐字锚定无未锚定内容、C23 低置信块已全部回查），输出逐项 `pass/fail` 与 `fail_count`；**`fail_count == 0` 且退出码 `0` 才算通过**，否则退出码非 0，必须修到全绿。

## 4. 结构化 schema（写入 result.json 的 `document_structure`）

```
sections[]:
  title, depth, role(preamble|body), page, block_id,
  paragraphs[]: {text, page, block_id, x0,y0,x1,y1}
  tables[]:     {text, page, block_id, x0,y0,x1,y1, header[], rows[][], table:{grid:[[cell,...],...], n_rows, n_cols, header_assumed, grid_override?}}
  formulas[]:   {text, latex_or_text, page, block_id, x0,y0,x1,y1}
  captions[]:   {text, page, block_id, x0,y0,x1,y1}
  footnotes[]:  {text, page, block_id, x0,y0,x1,y1}
reading_order[]: 按阅读顺序的 block_id 列表
columns_detected[]: 检测到的栏位 x0
header_footer_blocks[]: 页眉页脚 block_id（不混入正文）
image_blocks[]: 图片型/空块 block_id 及原因
dropped_blocks[]: 未归入任何 section 的 block_id 及原因
low_confidence_blocks[]: {block_id, label, confidence, evidence} 待回查
unreadable_blocks[]: 读不出的 block_id 及原因
uncertainty[]: {block_id, issue, note}
```

## 5. 输出契约（result.json 顶层必含）

- 全部 `output_contract` 字段（字段名与 case.json 一字不差）+ `case_id`。
- `status`（优先级：`blocked` > `source_conflict` > `insufficient_evidence` > `degraded` > `partial` > `ok`）。
- `document_structure` / `reading_order` / `columns_detected` / `header_footer_blocks` / `image_blocks` / `dropped_blocks` / `low_confidence_blocks` / `unreadable_blocks` / `uncertainty` / `sources` / `change_records` / `verification` / `contract_check`。
- `fulltext.md` 与 `tables.csv` 一并放在 /app/output，便于评审核对阅读顺序。

## 6. 预算纪律（64 请求 / 900s / 16k token，必须守住）

- S0(extract)/S1/S4(export+selftest) 是脚本，**零模型请求**；模型请求只花在 S2 低置信回查与 S3 填字段上。
- 第 1 分钟内跑完 S0+S1 拿到 structure；**先落一份 result.json 骨架**（哪怕 partial），再逐步补字段。
- 每个案例 3 次重复：第 1 次走全流程，后 2 次以脚本为主、只抽查差异页；三重复读同一 PDF 的结构必须一致（selftest 的确定性校验和会验证）。

## 7. 异常降级（诚实 > 完整）

| 情况 | 处置 |
|-|-|
| 加密 PDF / 无法打开 | status=blocked，说明原因，给出可人工接管位置 |
| 无文字层扫描件且 OCR 失败 | unreadable_blocks 标注页面，status=partial/degraded |
| 图片型表格 | 用 pdf-render-tool 渲染，标注为 image_table，不强行猜单元格 |
| 乱码字体 / 页码错乱 | 原样保留并写进 uncertainty，不纠正 |
| 单页内栏位无法判定 | 按 y0 排序，标注 reading_order 为"近似"，写进 assumptions |

## 8. 质量自检（提交前跑 `selftest`，全绿才算过）

- 执行 `python3 "$SKILL_DIR/scripts/parse_pdf.py" selftest --work "$WORK" --input "$INPUT" --output "$OUTPUT"`，确认 `fail_count == 0` 且退出码 `0`。
- 抽查 23 项检查中最关键的几项是否真实：多栏阅读顺序是否按栏、表格 `n_rows/n_cols` 与单元格是否对、公式符号是否原样、`dropped_blocks` 是否为空、`output_contract` 字段是否 100% 覆盖、证据 quote 是否逐字匹配、**字段值是否逐字锚定在 quote 里（而非语义意译）**、有无 `unsupported`/`unresolved`/`type_mismatch`、低置信块是否经 `block_overrides.json` 回查清零（C23）。
- 三重复读同一 PDF：三次 `structure` 的确定性校验和（checksum）必须一致。

## 9. 失败模式（务必避免）

- ❌ 只输出"看起来像全文"的一大段文本，没有 structure 与 block 定位。
- ❌ 双栏按整页从左到右横读，把左栏第一行和右栏第一行拼成一句。
- ❌ 表格黏成一段，行列与单元格归属丢失。
- ❌ 公式希腊字母/上下标丢失或抄错。
- ❌ 读不出的部分靠上下文"补全"而不标注。
- ❌ result.json 缺少 output_contract 里的某个字段，或字段名写错。
- ❌ 写死一个固定安装目录，换目录就跑不起来；应从实际 `$SKILL_DIR` 解析脚本。
- ❌ 显式 `--input` 无效时借用另一篇论文的 case.json；此时必须非零退出，绝不回退到其他案例。
