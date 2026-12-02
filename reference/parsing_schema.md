# 解析 schema 与可计算自检

## 输入归一化（pdf_blocks.json → blocks.norm.json）
每个 block 保留：`id`(p{page}-b{idx})、`page`、`text`、`x0/y0/x1/y1`、`font`、`char_count`。
坐标缺失时退化为 `x0=y0=x1=y1=0`，脚本走纯文本启发式。

## 阅读顺序判定
1. 按 x0 聚类得栏位（gap > 40pt 即新栏）。
2. 普通正文按 `(page, column, y0, id)` 栏优先排序；首段正文前有坐标证据的跨栏标题另标 `reading_zone=front_matter`，不混入左栏正文后再补。
3. 无坐标时按页码 + 段落顺序。

## 块分类规则（优先级从高到低）
1. `header_footer`：y1 < 10% 页高 或 y0 > 90% 页高，且短于 120 字符。
2. `heading`：匹配编号/章节词正则，或字号 > 正文中位 +1.5pt，或短标题且带数字编号。
3. `caption`：以 Figure/Table/图/表 开头且 <300 字符。
4. `footnote`：上标标记开头且字号 < 正文 -1.5pt。
5. `formula`：数学符号（∑∫√、\\frac、希腊字母、上下标）≥2 处且 <400 字符。
6. `table`：数字密度 >18% 且 <200 字符。
7. 其余 `body`。

## 可计算自检
以下项目由脚本实际检查，不使用预设分数或人工估分。具体结果以本次 `selftest` 中逐项 pass/fail 和 `fail_count` 为准。

| 检查对象 | 可计算判据 |
|---|---|
| 结构与定位 | 块 ID 在 reading_order 中不重复；源块和输出块可回溯；坐标来自原 PDF 页。 |
| 逐字证据 | `quote_back.complete`；所提供 quote 可在对应页的规范化原块中定位。 |
| 低置信回查 | C23 检查尚未回查块；存在 pending 时 `fail_count>0`，返回非零。 |
| 输出契约 | 读取当前 case 的 `output_contract`，逐字段导出并核验类型与 `case_id`。 |
| 表格网格 | grid 列数一致、`n_rows` 与行数相符、`n_cols` 与列数相符；单元格数为各行单元格数之和。 |
| 空与异常 | 图像 PDF 的 `text_layer=false`，未 OCR 时最终 blocked；显式错误 input 返回非零，不能邻接借用其它案例。 |

## 失败模式
- 只给大段文本、无 structure 与定位。
- 双栏横读串栏。
- 表格黏连、行列丢失。
- 公式符号失真。
- 读不出靠猜不标注。
- result.json 缺 output_contract 字段。
