# pdf-layout-parsing

科研 PDF 结构化解析 Skill：把文献 PDF 解析成可复核的结构化结果，修正双栏/多栏阅读顺序、识别章节层级、还原表格行列与公式符号，并让每段文字与每张表格都能指回原文页码与区块。

## 目录

- `SKILL.md` — Skill 本体（硬规则 + 五阶段工作流 + schema + 降级）
- `scripts/parse_pdf.py` — 确定性解析脚本（extract/normalize/structure/export/selftest，纯标准库零依赖）
- `scripts/package_outputs.py` — 交付打包与限额校验
- `templates/result.template.json` — result.json 结构模板
- `demo/two_column/` — 双栏论文完整案例（case/result/fulltext/verification）
- `examples/sample_pdf_blocks.json` — 输入 block 格式示例
- `reference/` — 字段字典 / 解析 schema / 质量清单 / 故障排查
- `SELF_EVAL.md` — 提交前自评

## 快速开始

```bash
SKILL_DIR="<本 SKILL.md 所在目录>"
WORK=/app/work; INPUT=/input; OUTPUT=/app/output
python3 "$SKILL_DIR/scripts/parse_pdf.py" extract --pdf <PDF路径> --work "$WORK"
python3 "$SKILL_DIR/scripts/parse_pdf.py" normalize --work "$WORK"
python3 "$SKILL_DIR/scripts/parse_pdf.py" structure --work "$WORK"
python3 "$SKILL_DIR/scripts/parse_pdf.py" export --work "$WORK" --input "$INPUT" --output "$OUTPUT"
python3 "$SKILL_DIR/scripts/parse_pdf.py" selftest --work "$WORK" --input "$INPUT" --output "$OUTPUT"
```

## 核心思路

1. **提得全**：逐块逐行逐单元格提取，每个 block/表格/公式/图题/脚注都落结构。
2. **排得对**：按 x0 聚类检测栏位，栏内按 y0 排序，修正双栏串栏。
3. **拆得清**：块分类为 heading/body/table/formula/caption/footnote/header_footer。
4. **核得回**：每块带 page + block_id（有坐标带 x0/y0/x1/y1），读不出如实标注。
