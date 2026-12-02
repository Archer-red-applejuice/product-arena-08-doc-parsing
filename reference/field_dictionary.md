# 字段字典 — document_structure 各字段含义与填写要求

| 字段 | 类型 | 必填 | 含义与填写要求 |
|-|-|-|-|
| sections[].title | string | 是 | 章节标题原文；无标题写 `""` 或「摘要/正文」占位 |
| sections[].depth | int | 是 | 层级（1=章 2=节 3=小节） |
| sections[].page | int | 是 | 标题所在页 |
| sections[].block_id | string | 是 | 标题块 id（p{page}-b{idx}） |
| paragraphs[].text | string | 是 | 逐字原文，不概括不省略 |
| paragraphs[].page / block_id | int/string | 是 | 定位 |
| paragraphs[].x0/y0/x1/y1 | float | 否 | 坐标，缺失写 0 并走纯文本启发式 |
| tables[].caption | string | 否 | 表题原文 |
| tables[].header | string[] | 是 | 列名，无表头写 `[]` |
| tables[].rows | string[][] | 是 | 逐单元格，禁止黏连 |
| formulas[].latex_or_text | string | 是 | LaTeX 或原文逐符号，保真 |
| formulas[].number | string | 否 | 公式编号如 `(1)` |
| captions[].text | string | 是 | 图/表题原文 |
| captions[].refers_to | string | 否 | 指向 Figure N / Table N |
| footnotes[].text / marker | string | 是 | 脚注原文 + 上标标记 |
| reading_order[] | string[] | 是 | 按阅读顺序的 block_id 列表（栏优先） |
| columns_detected[] | float[] | 是 | 检测到的栏位 x0，单栏 `[72.0]` |
| header_footer_blocks[] | string[] | 是 | 页眉页脚 block_id，不混入正文 |
| unreadable_blocks[] | object[] | 否 | {block_id, page, reason} 读不出 |
| uncertainty[] | object[] | 否 | {block_id, issue, note} 不确定处 |
| sources[] | string[] | 是 | 源文件名 |
| verification | object | 是 | 计数：pages_total/blocks_total/blocks_located/tables_total/formulas_total/unreadable_total/contract_total/contract_covered |
| contract_check[] | object[] | 是 | 每个 output_contract 字段的 covered 标记 |

## 状态优先级（result.json.status）

`blocked`（加密/打不开）> `source_conflict`（材料矛盾）> `insufficient_evidence`（材料缺失）> `degraded`（扫描件 OCR 失败）> `partial`（有缺漏）> `ok`（完整）。

缺失值标 `null` / `not_reported`（未报告）/ `not_applicable`（不适用），禁止编造。
