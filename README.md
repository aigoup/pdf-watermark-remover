# wmrm — PDF 水印去除工具

**中文** · [English](README.en.md)

基于开源库 **PyMuPDF** 的命令行工具，去除 PDF 中四类水印，支持单文件与整目录批处理。

![wmrm --help](docs/help.png)

| 类型 | 处理方式 | 是否无损 |
|---|---|---|
| **图层 / OCG 水印** | 剥离内容流中的 `/OC … BDC … EMC` 标记块 | ✅ 无损，只删水印块 |
| **文字叠加水印** | 定位水印文字，仅移除文字层（保留下方背景/图形） | ⚠️ 会移除水印框内的文字 |
| **图片 / Logo 水印** | `delete_image(xref)` 跨页整体清除 | ✅ 换成透明占位 |
| **Form XObject 水印** | 多页复用、页大小的 Form 容器（平铺 logo 等），清空其内容流 | ✅ 无损 |

> ⚠️ 请仅对你有权处理的文档使用（自有材料、已授权素材等）。工具**永不覆盖原文件**，默认输出 `<名字>.clean.pdf`。

## 安装

从源码安装（会自动装好 PyMuPDF 依赖，并注册 `wmrm` 命令）：

```bash
pip install git+https://github.com/aigoup/pdf-watermark-remover.git
```

或克隆后本地安装（开发用 `-e` 可编辑安装）：

```bash
git clone https://github.com/aigoup/pdf-watermark-remover.git
cd pdf-watermark-remover
pip install .        # 或 pip install -e .
```

装好后全局可用 `wmrm` 命令。也可以不安装、直接运行脚本：

```bash
python3 -m pip install pymupdf
python3 wmrm.py inspect in.pdf
```

## 用法

### 1. 分析

先看清有哪些水印：

```bash
python3 wmrm.py inspect in.pdf
```

会列出：OCG 图层、各图片 xref 及出现页数、Form XObject 水印候选、文字水印候选（均标注疑似项）。

### 2. 单文件去除

```bash
# 自动去除（一键，适合常规水印）
python3 wmrm.py clean in.pdf --auto

# 手动精确指定，最可控
python3 wmrm.py clean in.pdf --text "SAMPLE|样品|机密" --image 12 --form 243 --layer 水印

# 只自动清 Form 型 / 只自动删图片
python3 wmrm.py clean in.pdf --auto-form -o out.pdf
python3 wmrm.py clean in.pdf --auto-image

# 先看计划不动手
python3 wmrm.py clean in.pdf --auto --dry-run -v
```

### 3. 批量处理整个目录

```bash
# 目录下所有 *.pdf 自动去水印，各自输出 <名字>.clean.pdf
python3 wmrm.py batch ./画册/

# 先预览每个文件将移除什么
python3 wmrm.py batch ./画册/ --dry-run

# 输出到单独目录、递归子目录、同时移除文字水印
python3 wmrm.py batch ./画册/ -o ./cleaned/ --recursive --with-text
```

批处理默认只做**低误报的结构型水印**（图层 / Form / 图片）；文字水印因误报风险稍高，需显式加 `--with-text`。已存在的 `*.clean.pdf` 会自动跳过。

## 各子命令参数

**clean**

| 参数 | 说明 |
|---|---|
| `-o, --output` | 输出路径（默认 `<name>.clean.pdf`） |
| `--text REGEX` | 按正则移除文字水印，可重复 |
| `--image XREF` | 按 xref 删图片水印，可重复 |
| `--form XREF` | 按 xref 清空 Form 水印，可重复 |
| `--layer NAME` | 按名称子串删 OCG 图层，可重复 |
| `--auto-text` / `--auto-image` / `--auto-form` / `--auto-layer` | 分类自动检测 |
| `--auto` | 四个 auto 全开 |
| `--dry-run` / `-v` | 只显示计划 / 详细输出 |

**batch**

| 参数 | 说明 |
|---|---|
| `-o, --outdir` | 输出目录（默认与源文件同目录） |
| `--suffix` | 输出后缀（默认 `.clean`） |
| `--with-text` | 同时自动移除文字水印 |
| `--recursive` | 递归子目录 |
| `--dry-run` | 只显示每个文件的计划 |

## 自动检测的启发式规则

- **图层**：名称含 `watermark/水印/sample/confidential/机密…` 等关键词。
- **图片**：出现在 ≥60% 页面（≥2 页）的图片。单页文档不自动判定。
- **Form**：**同一个** Form 对象被 ≥60% 页面复用，且 BBox 覆盖页面 ≥40% 面积。
  关键保护：要求「同一 xref 跨多页复用」——逐页独立的内容包装 Form 不会被误判。
- **文字**：旋转文字 / 命中关键词 / 浅灰+大字号 / 多页重复且带上述视觉特征之一。
  单纯「多页重复」（如页眉页脚正文）**不会**被误判。

不确定时先 `inspect`，或用 `--dry-run` 预览，再决定是否执行。

## 局限

- 扫描件里「烧录」进整页位图的水印（水印和内容混在同一张图里）**不处理**，那需要图像修复。
- 文字水印用 redaction 移除，会连带删掉水印框内重叠的其他文字——对角穿页的大水印请先 `--dry-run` / `-v` 确认。

## 许可

本项目采用 **AGPL-3.0**（见 [LICENSE](LICENSE)）。

因为依赖 [PyMuPDF](https://github.com/pymupdf/PyMuPDF)（AGPL-3.0 / 商业双许可），任何分发都受 AGPL 约束；若你要用于闭源产品，请向 Artifex 购买 PyMuPDF 的商业授权。

## 文件

- `wmrm.py` — 主程序（单文件，除 PyMuPDF 外无第三方依赖）
- `make_test_pdf.py` — 生成含多种水印的测试 PDF
- `make_screenshot.py` — 重新生成 `docs/help.png`

> 下文示例里 `wmrm` 与 `python3 wmrm.py` 完全等价，按是否安装选用。
