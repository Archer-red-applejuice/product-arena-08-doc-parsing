# 故障排查与降级处置

| 症状 | 根因 | 处置 |
|-|-|-|
| 双栏横读、左右栏拼成一句 | 未 detect_columns 就整页排序 | 先按 x0 聚类（gap>40pt 新栏），排序键 `(page, column, y0, id)` |
| 标题被误判为页眉页脚 | 分类优先级错误 | 分类先判 `bigger_font`（字号>中位+1.5pt）再判 header_footer |
| 表格黏成一段 | 数字密度阈值不触发 | 降低 table 触发密度（>15%），或手工按行/列拆 rows |
| 公式符号丢失 | 文本提取丢失上下标 | 用 latex_or_text 保留原样；Greek 用 LaTeX 转写（\alpha） |
| 坐标全为 0 / 无坐标 | 工具只给纯文本 | 走纯文本启发式：按页码+段落顺序，坐标填 0，标注 assumption |
| 扫描件无文字层 | OCR 未跑或失败 | 先 pdf-render-tool 渲染再 ocr-tool；仍失败进 unreadable_blocks，status=degraded |
| 加密 PDF 打不开 | 权限/密码 | status=blocked + 可人工接管位置 |
| 图片型表格 | 表格是位图 | pdf-render-tool 渲染，标 image_table，不硬猜单元格 |
| result.json 缺字段报错 | 未逐字段映射 output_contract | 按 case.json 逐字段填，缺失显式 null |
| 乱码/页码错乱 | 字体嵌入异常 | 原样保留 + 写进 uncertainty，不擅自纠正 |
