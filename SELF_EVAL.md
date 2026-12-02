# SELF_EVAL — 科研 PDF 结构化解析（pdf-layout-parsing）

## 对照四不变式

| 不变式 | 自检问题 | 通过标准 |
|-|-|-|
| 提得全 | 正文/表格/公式/图题/脚注/参考文献是否逐块提取无遗漏？ | blocks_total 覆盖全部页；表格/公式逐条落结构 |
| 排得对 | 双栏/多栏是否按栏读？跨页续表是否衔接？ | reading_order 栏优先；无左右栏拼句 |
| 拆得清 | 章节层级/表格行列/公式上下标是否还原？ | sections 有 depth；tables 有 header+rows；formulas 有 latex_or_text |
| 核得回 | 每块是否带 page+block_id+坐标？读不出的是否标注？ | blocks_located == blocks_total；unreadable 全标注 |

## 可计算自检（提交前跑，fail_count==0 才算过）

```bash
python3 scripts/parse_pdf.py selftest --work "$WORK" --input "$INPUT" --output "$OUTPUT"
```

脚本内置 23 项可计算检查（C01–C23），逐项 `pass/fail`，任何一项失败都计入 `fail_count`，且退出码非 0：

| 检查 | 名称 | 覆盖的自检点 |
|-|-|-|
| C01 | result.json 存在且合法 | 产物完整 |
| C02 | case_id 非空 | 案例标识 |
| C03 | status 合法 | 状态诚实 |
| C04 | output_contract 字段全覆盖 | 合同字段一字不差 |
| C05 | reading_order 非空 | 阅读顺序存在 |
| C06 | reading_order 全部可解析到块 | 阅读顺序一致 |
| C07 | block 覆盖完整（无静默丢失） | 提得全 |
| C08 | 无 dropped_blocks | 无丢失块 |
| C09 | 每块带 page+block_id+坐标 | 核得回 |
| C10 | 表格网格合法（n_rows/n_cols>0，grid 尺寸一致） | 拆得清 |
| C11 | formulas 非空 | 公式保真 |
| C12 | fulltext.md 长度达标 | 全文完整 |
| C13 | tables.csv 存在（有表格时） | 表格可复核 |
| C14 | contract_check 与 verification 一致 | 合同一致 |
| C15 | 确定性校验和一致（三重复读） | 排得对/可复现 |
| C16 | 证据 quote 逐字匹配 | 模型结论 quote 落在原文（逐字） |
| C17 | 无 unsupported | 无定位/锚定失败的模型结论 |
| C18 | 无 unresolved | 无可派生但无结果的字段 |
| C19 | 字段类型匹配（合同 hint） | 类型与 output_contract 一致 |
| C20 | 空值不算覆盖 | 诚实覆盖（derived_empty 不计 covered） |
| C21 | 证据定位(evidence_located)全覆盖 | 每条证据 page+block_id+quote 都定位到原文 |
| C22 | 无 override_ungrounded（值逐字锚定） | 值本身是 quote 的逐字片段，不是意译/编造 |
| C23 | 低置信块已回查（low_conf_pending_review==0） | 低置信块必须经 block_overrides.json 回查，杜绝「不填回查结论也全绿」 |

提交前确认：`fail_count == 0` 且退出码 `0`；若 C07/C08 有计数，先在 S2 逐块回查消掉；若 C17/C18/C21/C22 有计数，先修证据（补 page+block_id+逐字 quote 或让值逐字等于 quote），不许靠「补全」蒙混；若 C23 有计数，先在 S2 用 `block_overrides.json` 逐块确认/改类型/改表格（这也是改分类/改表格的唯一可执行入口）。

## 硬规则自检（违反即失败）

- [ ] 逐块逐行逐单元格提取，无「本文介绍…」式概括
- [ ] 每块带 page+block_id（有坐标带 x0/y0/x1/y1）
- [ ] 双栏按栏读（detect_columns 后栏内 y0 排序）
- [ ] 表格 rows+header 逐单元格
- [ ] 公式 latex_or_text 保真
- [ ] 读不出进 unreadable_blocks/uncertainty，不猜补
- [ ] output_contract 字段一字不差全覆盖
- [ ] status 诚实
