# 提交前质量清单（对照四不变式 + 可计算自检）

## 提得全（逐块提取，不概括）
- [ ] 正文段落逐段、逐块落结构，无「本文介绍…」式概括
- [ ] 每个表格还原 header + rows 逐单元格
- [ ] 每个公式 latex_or_text 逐符号保真（希腊字母/上下标/∑∫√）
- [ ] 图题/表题（captions）、脚注（footnotes）逐条收录
- [ ] 参考文献、页眉页脚单独归类不丢

## 排得对（阅读顺序）
- [ ] 多栏页 detect_columns 后栏内按 y0 排序（栏优先）
- [ ] 跨页续表有衔接标记，无左右栏拼句
- [ ] 单栏页顺序与原文一致

## 拆得清（结构层级）
- [ ] sections 有 depth 层级
- [ ] 表格行列归属清晰，无黏连
- [ ] 公式符号与编号不混淆

## 核得回（证据定位）
- [ ] 每个 paragraph/table/formula/caption/footnote 带 page + block_id
- [ ] blocks_located == blocks_total
- [ ] 读不出的进 unreadable_blocks/uncertainty，不猜补

## 合同（output_contract）
- [ ] 字段名与 case.json 一字不差
- [ ] 全部字段出现在 result.json，缺失显式 null/not_reported/not_applicable
- [ ] case_id 正确
- [ ] status 诚实

## 运行自检命令
```bash
SKILL_DIR="<本 SKILL.md 所在目录>"
WORK=/app/work; INPUT=/input; OUTPUT=/app/output
python3 "$SKILL_DIR/scripts/parse_pdf.py" extract --pdf <PDF路径> --work "$WORK"
python3 "$SKILL_DIR/scripts/parse_pdf.py" normalize --work "$WORK"
python3 "$SKILL_DIR/scripts/parse_pdf.py" structure --work "$WORK"
python3 "$SKILL_DIR/scripts/parse_pdf.py" export --work "$WORK" --input "$INPUT" --output "$OUTPUT"
python3 "$SKILL_DIR/scripts/parse_pdf.py" selftest --work "$WORK" --input "$INPUT" --output "$OUTPUT"
```
selftest fail_count==0 且退出码 0、export 的 contract_covered==contract_total 才提交。
