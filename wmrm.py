#!/usr/bin/env python3
"""wmrm — PDF 水印去除工具 (PDF watermark remover)

基于开源库 PyMuPDF (AGPL/商业双许可) 实现，处理四类水印：

  1. 图层 / OCG 水印      —— 无损剥离内容流中的 /OC ... BDC ... EMC 标记块
  2. 文字叠加水印          —— 定位水印文字，仅移除文字层（保留下方背景/图形）
  3. 图片 / Logo 水印      —— delete_image 跨页整体清除
  4. Form XObject 水印     —— 多页复用、页大小的 Form 容器（平铺 logo 等），清空其内容流

用法示例:
  python3 wmrm.py inspect  in.pdf
  python3 wmrm.py clean    in.pdf --auto
  python3 wmrm.py clean    in.pdf --text "SAMPLE|样品" --image 12 --form 243 --layer 水印
  python3 wmrm.py batch    ./画册/ --auto            # 批量处理整个目录

设计原则: 永不覆盖原文件；默认输出 <name>.clean.pdf；支持 --dry-run 先看不改。
"""
import argparse
import glob
import math
import os
import re
import sys

try:
    import fitz  # PyMuPDF
except ImportError:
    sys.exit("需要 PyMuPDF：  python3 -m pip install pymupdf")

# ---- 常见水印关键词，用于 --auto 图层/文字检测 ----
WM_KEYWORDS = [
    "watermark", "水印", "sample", "样品", "样本", "draft", "草稿",
    "confidential", "机密", "内部", "internal", "copy", "副本",
    "specimen", "preview", "预览", "do not copy", "logo",
]

# ============================ 内容流分词器 ============================
_WS = b"\x00\t\n\x0c\r "
_DELIM = b"()<>[]{}/%"


def _is_number(tok: bytes) -> bool:
    return re.fullmatch(rb"[+-]?(\d+\.?\d*|\.\d+)", tok) is not None


def tokenize(data: bytes):
    """把内容流字节切成 token 列表: (kind, start, end)。
    正确跳过字符串/十六进制串/注释，避免把里面的字节误判成操作符。"""
    i, n = 0, len(data)
    out = []
    while i < n:
        c = data[i]
        if c in _WS:
            i += 1
            continue
        if c == 0x25:  # %  注释到行尾
            while i < n and data[i] not in (10, 13):
                i += 1
            continue
        if c == 0x28:  # (  字面字符串, 括号可嵌套, \ 转义
            depth, j = 1, i + 1
            while j < n and depth > 0:
                ch = data[j]
                if ch == 0x5C:  # backslash
                    j += 2
                    continue
                if ch == 0x28:
                    depth += 1
                elif ch == 0x29:
                    depth -= 1
                j += 1
            out.append(("str", i, j))
            i = j
            continue
        if c == 0x3C:  # <
            if data[i + 1:i + 2] == b"<":
                out.append(("dopen", i, i + 2)); i += 2; continue
            j = data.find(b">", i + 1)
            j = j + 1 if j != -1 else n
            out.append(("hex", i, j)); i = j; continue
        if c == 0x3E:  # >
            if data[i + 1:i + 2] == b">":
                out.append(("dclose", i, i + 2)); i += 2; continue
            i += 1; continue
        if c == 0x2F:  # /  名称
            j = i + 1
            while j < n and data[j] not in _WS and data[j] not in _DELIM:
                j += 1
            out.append(("name", i, j)); i = j; continue
        if c in b"[]{}":
            kind = {0x5B: "aopen", 0x5D: "aclose", 0x7B: "bopen", 0x7D: "bclose"}[c]
            out.append((kind, i, i + 1)); i += 1; continue
        # 数字或操作符关键字
        j = i
        while j < n and data[j] not in _WS and data[j] not in _DELIM:
            j += 1
        tok = data[i:j]
        out.append(("num" if _is_number(tok) else "op", i, j))
        i = j
    return out


# ============================ OCG / 图层 ============================
def page_property_map(doc, page):
    """返回 {内容流里的属性名(含斜杠, 如 '/MC0'): 目标OCG判定用的xref集合}。
    解析 页.Resources.Properties，把 /Name -> OCG(或OCMD含的OCG) 的 xref。"""
    try:
        typ, val = doc.xref_get_key(page.xref, "Resources/Properties")
    except Exception:
        return {}
    if typ != "dict":
        return {}
    pmap = {}
    raw = val.encode() if isinstance(val, str) else val
    for name, xref in re.findall(rb"/([^\s/<>\[\]()]+)\s+(\d+)\s+\d+\s+R", raw):
        nm = "/" + name.decode("latin-1")
        xr = int(xref)
        refs = {xr}
        try:  # OCMD: /OCGs 可能指向一个或多个 OCG
            t2, v2 = doc.xref_get_key(xr, "OCGs")
            if t2 == "xref":
                refs.add(int(v2.split()[0]))
            elif t2 == "array":
                refs.update(int(m) for m in re.findall(r"(\d+)\s+\d+\s+R", v2))
        except Exception:
            pass
        pmap[nm] = refs
    return pmap


def strip_ocg_blocks(doc, page, target_xrefs):
    """从页面内容流中删除属于 target_xrefs 的 /OC ... BDC ... EMC 标记块。
    返回删除的块数。无损：只删标记块内的绘制指令。"""
    if not target_xrefs:
        return 0
    pmap = page_property_map(doc, page)
    if not pmap:
        return 0
    page.clean_contents()  # 合并为单一内容流, 便于整体编辑
    xrefs = page.get_contents()
    if not xrefs:
        return 0
    cx = xrefs[0]
    data = doc.xref_stream(cx)
    if not data:
        return 0
    toks = tokenize(data)
    ranges = []       # 要删除的字节区间 (start, end)
    stack = []        # 每层: {'target':bool, 'start':int}
    removed = 0
    for k, (kind, s, e) in enumerate(toks):
        if kind != "op":
            continue
        op = data[s:e]
        if op in (b"BDC", b"BMC"):
            is_target = False
            start_byte = s
            if op == b"BDC" and k >= 2:
                tag = toks[k - 2]
                prop = toks[k - 1]
                if tag[0] == "name" and data[tag[1]:tag[2]] == b"/OC" and prop[0] == "name":
                    start_byte = tag[1]
                    pname = data[prop[1]:prop[2]].decode("latin-1")
                    if pmap.get(pname, set()) & target_xrefs:
                        is_target = True
            elif op == b"BMC" and k >= 1:
                start_byte = toks[k - 1][1]
            stack.append({"target": is_target, "start": start_byte})
        elif op == b"EMC":
            if stack:
                top = stack.pop()
                if top["target"] and not any(x["target"] for x in stack):
                    ranges.append((top["start"], e))
                    removed += 1
    if not ranges:
        return 0
    buf = bytearray(data)
    for s, e in sorted(ranges, reverse=True):
        del buf[s:e]
    doc.update_stream(cx, bytes(buf))
    return removed


# ============================ 文字水印 ============================
def _rgb(c):
    return ((c >> 16) & 255, (c >> 8) & 255, c & 255)


def _is_light(color):
    """浅灰/浅色文字 (典型水印): 各通道都亮且接近灰。"""
    r, g, b = _rgb(color)
    return min(r, g, b) >= 165 and (max(r, g, b) - min(r, g, b)) <= 55


def _has_keyword(text):
    low = text.lower()
    return any(k in low for k in WM_KEYWORDS)


LARGE_FONT = 24.0  # pt, 大于此视为"大字号"


def iter_spans(page):
    """产出页面所有文字 span: dict(text,bbox,size,color,rotated)。"""
    d = page.get_text("dict")
    for block in d.get("blocks", []):
        for line in block.get("lines", []):
            dirv = line.get("dir", (1.0, 0.0))
            rotated = abs(dirv[1]) > 1e-3 or dirv[0] < 0.999
            for sp in line.get("spans", []):
                yield {
                    "text": sp.get("text", ""),
                    "bbox": sp.get("bbox"),
                    "size": sp.get("size", 0),
                    "color": sp.get("color", 0),
                    "rotated": rotated,
                }


def detect_text_watermarks(doc):
    """启发式找文字水印。为避免误删正文, 必须带"视觉特征"才算候选:
      - 旋转文字, 或
      - 命中水印关键词, 或
      - 浅灰色 且 大字号, 或
      - 多页重复(>=60%) 且 至少一项视觉特征(浅灰/大字号/关键词)。
    仅仅"多页重复"(如页眉页脚正文)不会被判为水印。返回候选文字集合。"""
    npages = doc.page_count
    from collections import defaultdict
    pages_with = defaultdict(set)
    agg = {}
    for pno in range(npages):
        for sp in iter_spans(doc[pno]):
            t = sp["text"].strip()
            if not t:
                continue
            pages_with[t].add(pno)
            a = agg.setdefault(t, {"rot": False, "light": False, "big": False, "kw": _has_keyword(t)})
            a["rot"] = a["rot"] or sp["rotated"]
            a["light"] = a["light"] or _is_light(sp["color"])
            a["big"] = a["big"] or sp["size"] >= LARGE_FONT
    threshold = max(2, math.ceil(0.6 * npages))
    out = set()
    for t, a in agg.items():
        repeated = len(pages_with[t]) >= threshold
        visual = a["light"] or a["big"] or a["kw"]
        if a["rot"] or a["kw"] or (a["light"] and a["big"]) or (repeated and visual):
            out.add(t)
    return out


def remove_text_watermarks(doc, patterns, verbose=False):
    """按正则 patterns (不区分大小写) 移除匹配的文字 span, 仅删文字层。"""
    regexes = [re.compile(p, re.IGNORECASE) for p in patterns]
    total = 0
    for pno in range(doc.page_count):
        page = doc[pno]
        hits = [sp for sp in iter_spans(page)
                if sp["text"].strip() and sp["bbox"]
                and any(r.search(sp["text"].strip()) for r in regexes)]
        if not hits:
            continue
        for sp in hits:
            page.add_redact_annot(fitz.Rect(sp["bbox"]))
        page.apply_redactions(
            images=fitz.PDF_REDACT_IMAGE_NONE,
            graphics=fitz.PDF_REDACT_LINE_ART_NONE,
            text=fitz.PDF_REDACT_TEXT_REMOVE,
        )
        total += len(hits)
        if verbose:
            for sp in hits:
                print(f"    p{pno+1}: 删除文字 {sp['text']!r}")
    return total


# ============================ 图片水印 ============================
def image_page_counts(doc):
    from collections import defaultdict
    counts = defaultdict(int)
    first_page = {}
    for pno in range(doc.page_count):
        for xref in {img[0] for img in doc[pno].get_images(full=True)}:
            counts[xref] += 1
            first_page.setdefault(xref, pno)
    return counts, first_page


def _repeat_threshold(npages):
    return max(2, math.ceil(0.6 * npages))


def detect_image_watermarks(doc):
    """出现在 >=60% 页面(至少2页)的图片视为水印候选。单页文档不自动判定。"""
    if doc.page_count < 2:
        return set()
    counts, _ = image_page_counts(doc)
    thr = _repeat_threshold(doc.page_count)
    return {x for x, c in counts.items() if c >= thr}


def remove_images(doc, xrefs, verbose=False):
    _, first_page = image_page_counts(doc)
    done = 0
    for xref in xrefs:
        try:
            doc[first_page.get(xref, 0)].delete_image(xref)
            done += 1
            if verbose:
                print(f"    删除图片 xref={xref}")
        except Exception as e:
            print(f"    ! 图片 xref={xref} 删除失败: {e}", file=sys.stderr)
    return done


# ============================ Form XObject 水印 ============================
def _bbox_area(doc, xref):
    """返回 Form 的 BBox 面积 (pt^2), 拿不到则 0。"""
    try:
        t, v = doc.xref_get_key(xref, "BBox")
    except Exception:
        return 0.0
    if t != "array":
        return 0.0
    nums = re.findall(r"[-+]?\d*\.?\d+", v)
    if len(nums) < 4:
        return 0.0
    x0, y0, x1, y1 = map(float, nums[:4])
    return abs(x1 - x0) * abs(y1 - y0)


def page_form_xrefs(doc, page):
    """返回本页 Resources.XObject 中所有 Subtype=/Form 的 {name: xref}。"""
    try:
        t, v = doc.xref_get_key(page.xref, "Resources/XObject")
    except Exception:
        return {}
    if t != "dict":
        return {}
    out = {}
    for name, xref in re.findall(r"/([^\s/]+)\s+(\d+)\s+\d+\s+R", v):
        xr = int(xref)
        try:
            st, sv = doc.xref_get_key(xr, "Subtype")
        except Exception:
            continue
        if st == "name" and sv == "/Form":
            out[name] = xr
    return out


def detect_form_watermarks(doc, min_page_frac=0.4):
    """检测 Form XObject 型水印: **同一个** Form 对象被 >=60% 页面复用, 且其 BBox
    覆盖页面 >= min_page_frac 面积 (页大小的叠加层, 典型如平铺 logo 容器)。
    关键保护: 要求"同一 xref 跨多页复用"—— 逐页独立的内容包装 Form 不会被误判。"""
    if doc.page_count < 2:
        return set()
    from collections import defaultdict
    pages_with = defaultdict(set)
    for pno in range(doc.page_count):
        page = doc[pno]
        parea = page.rect.width * page.rect.height or 1.0
        for xref in set(page_form_xrefs(doc, page).values()):
            if _bbox_area(doc, xref) >= min_page_frac * parea:
                pages_with[xref].add(pno)
    thr = _repeat_threshold(doc.page_count)
    return {x for x, pgs in pages_with.items() if len(pgs) >= thr}


def remove_forms(doc, xrefs, verbose=False):
    """清空 Form XObject 的内容流 —— 所有引用它的页面水印一次去掉。"""
    done = 0
    for xref in xrefs:
        try:
            doc.update_stream(xref, b" ")
            done += 1
            if verbose:
                print(f"    清空 Form xref={xref}")
        except Exception as e:
            print(f"    ! Form xref={xref} 清空失败: {e}", file=sys.stderr)
    return done


# ============================ 目标计算 & 执行 ============================
def compute_targets(doc, args):
    """根据参数(含 auto)算出各类要移除的目标。"""
    ocgs = doc.get_ocgs()
    layers = set()
    if getattr(args, "auto", False) or getattr(args, "auto_layer", False):
        layers |= {x for x, i in ocgs.items() if _has_keyword(i["name"])}
    for name in getattr(args, "layer", None) or []:
        layers |= {x for x, i in ocgs.items() if name.lower() in i["name"].lower()}

    patterns = list(getattr(args, "text", None) or [])
    if getattr(args, "auto", False) or getattr(args, "auto_text", False):
        patterns += [re.escape(t) for t in detect_text_watermarks(doc)]

    images = set(getattr(args, "image", None) or [])
    if getattr(args, "auto", False) or getattr(args, "auto_image", False):
        images |= detect_image_watermarks(doc)

    forms = set(getattr(args, "form", None) or [])
    if getattr(args, "auto", False) or getattr(args, "auto_form", False):
        forms |= detect_form_watermarks(doc)

    return {"layers": layers, "patterns": patterns, "images": images, "forms": forms}


def apply_removals(doc, targets, verbose=False):
    counts = {"layer": 0, "image": 0, "form": 0, "text": 0}
    if targets["layers"]:
        for pno in range(doc.page_count):
            counts["layer"] += strip_ocg_blocks(doc, doc[pno], targets["layers"])
        for xref in targets["layers"]:
            try:
                doc.set_layer(-1, off=[xref])
            except Exception:
                pass
    if targets["images"]:
        counts["image"] = remove_images(doc, targets["images"], verbose)
    if targets["forms"]:
        counts["form"] = remove_forms(doc, targets["forms"], verbose)
    if targets["patterns"]:
        counts["text"] = remove_text_watermarks(doc, targets["patterns"], verbose)
    return counts


def _default_out(inp):
    base, ext = os.path.splitext(inp)
    return f"{base}.clean{ext or '.pdf'}"


def _targets_empty(t):
    return not (t["layers"] or t["patterns"] or t["images"] or t["forms"])


# ============================ inspect ============================
def cmd_inspect(args):
    doc = fitz.open(args.input)
    print(f"文件: {args.input}\n页数: {doc.page_count}")

    ocgs = doc.get_ocgs()
    print(f"\n[图层 / OCG]  共 {len(ocgs)} 个")
    for xref, info in ocgs.items():
        flag = " ← 疑似水印" if _has_keyword(info["name"]) else ""
        print(f"  xref={xref}  name={info['name']!r}  on={info['on']}{flag}")

    counts, _ = image_page_counts(doc)
    wm_imgs = detect_image_watermarks(doc)
    print(f"\n[图片]  共 {len(counts)} 个 xref")
    for xref in sorted(counts, key=lambda x: -counts[x])[:60]:
        flag = " ← 疑似水印(多页重复)" if xref in wm_imgs else ""
        print(f"  xref={xref}  出现 {counts[xref]}/{doc.page_count} 页{flag}")

    wm_forms = detect_form_watermarks(doc)
    print(f"\n[Form XObject 水印候选]  {sorted(wm_forms) or '无'}  (多页复用+页大小)")

    wm_text = detect_text_watermarks(doc)
    print(f"\n[文字水印候选]  共 {len(wm_text)} 条 (旋转/关键词/浅灰大字号/重复)")
    for t in sorted(wm_text):
        print(f"  {t!r}")

    print(f"\n提示: python3 {os.path.basename(sys.argv[0])} clean {args.input!r} --auto")
    doc.close()


# ============================ clean ============================
def _report_targets(targets):
    print("将执行:")
    print(f"  图层(OCG)删除 : {sorted(targets['layers']) or '无'}")
    print(f"  Form 水印清空 : {sorted(targets['forms']) or '无'}")
    print(f"  图片删除 xref : {sorted(targets['images']) or '无'}")
    print(f"  文字水印模式  : {targets['patterns'] or '无'}")


def cmd_clean(args):
    doc = fitz.open(args.input)
    targets = compute_targets(doc, args)
    _report_targets(targets)

    if _targets_empty(targets):
        print("\n没有可处理的目标。先运行 inspect 查看, 或手动指定 --text/--image/--form/--layer。")
        doc.close()
        return
    if args.dry_run:
        print("\n[dry-run] 未做修改。")
        doc.close()
        return

    counts = apply_removals(doc, targets, verbose=args.verbose)
    out = args.output or _default_out(args.input)
    if os.path.abspath(out) == os.path.abspath(args.input):
        sys.exit("拒绝覆盖原文件, 请用 -o 指定不同的输出路径。")
    doc.save(out, garbage=4, deflate=True, clean=True)
    doc.close()
    print(f"\n完成: 图层块 {counts['layer']} · Form {counts['form']} · 图片 {counts['image']} · 文字 {counts['text']}")
    print(f"已保存: {out}")


# ============================ batch ============================
def cmd_batch(args):
    pattern = "**/*.pdf" if args.recursive else "*.pdf"
    files = sorted(glob.glob(os.path.join(args.directory, pattern), recursive=args.recursive))
    files = [f for f in files if not f.endswith(args.suffix + ".pdf")]  # 跳过已清理的
    if not files:
        sys.exit(f"目录中没有待处理的 PDF: {args.directory}")

    if args.outdir:
        os.makedirs(args.outdir, exist_ok=True)

    print(f"批处理 {len(files)} 个文件"
          + ("  [dry-run]" if args.dry_run else "")
          + ("  [含文字水印]" if args.with_text else "  [仅结构型: 图层/Form/图片]"))
    ok = skipped = failed = 0
    for f in files:
        name = os.path.basename(f)
        try:
            doc = fitz.open(f)
        except Exception as e:
            print(f"  ✗ {name}: 打开失败 {e}")
            failed += 1
            continue
        # batch 默认只做低误报的结构型 auto; --with-text 才加文字
        opts = argparse.Namespace(
            auto=False, auto_layer=True, auto_image=True, auto_form=True,
            auto_text=args.with_text, text=None, image=None, form=None, layer=None)
        targets = compute_targets(doc, opts)
        summary = (f"图层{sorted(targets['layers'])} Form{sorted(targets['forms'])} "
                   f"图片{sorted(targets['images'])} 文字{len(targets['patterns'])}条")
        if _targets_empty(targets):
            print(f"  – {name}: 未检出水印, 跳过")
            skipped += 1
            doc.close()
            continue
        if args.dry_run:
            print(f"  · {name}: 将移除 {summary}")
            doc.close()
            continue
        counts = apply_removals(doc, targets, verbose=False)
        if args.outdir:
            out = os.path.join(args.outdir, name)
        else:
            out = _default_out(f)
        doc.save(out, garbage=4, deflate=True, clean=True)
        doc.close()
        print(f"  ✓ {name}: 图层{counts['layer']}·Form{counts['form']}·图片{counts['image']}·文字{counts['text']} → {os.path.basename(out)}")
        ok += 1
    print(f"\n完成: 成功 {ok} · 跳过 {skipped} · 失败 {failed}")


# ============================ CLI ============================
def _add_clean_flags(pc):
    pc.add_argument("--text", action="append", metavar="REGEX", help="按正则移除文字水印, 可重复")
    pc.add_argument("--image", action="append", type=int, metavar="XREF", help="按 xref 删除图片水印, 可重复")
    pc.add_argument("--form", action="append", type=int, metavar="XREF", help="按 xref 清空 Form 水印, 可重复")
    pc.add_argument("--layer", action="append", metavar="NAME", help="按名称(子串)删除 OCG 图层, 可重复")
    pc.add_argument("--auto-text", action="store_true", help="自动检测并移除文字水印")
    pc.add_argument("--auto-image", action="store_true", help="自动删除多页重复图片")
    pc.add_argument("--auto-form", action="store_true", help="自动清空多页复用的页大小 Form")
    pc.add_argument("--auto-layer", action="store_true", help="自动删除疑似水印图层")
    pc.add_argument("--auto", action="store_true", help="= 上面四个 auto 全开")


def build_parser():
    p = argparse.ArgumentParser(prog="wmrm", description="PDF 水印去除工具 (PyMuPDF)")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("inspect", help="分析 PDF, 列出图层/图片/Form/文字水印候选")
    pi.add_argument("input")
    pi.set_defaults(func=cmd_inspect)

    pc = sub.add_parser("clean", help="去除单个文件的水印, 输出新文件")
    pc.add_argument("input")
    pc.add_argument("-o", "--output", help="输出路径 (默认 <name>.clean.pdf)")
    _add_clean_flags(pc)
    pc.add_argument("--dry-run", action="store_true", help="只显示计划, 不修改")
    pc.add_argument("-v", "--verbose", action="store_true", help="详细输出")
    pc.set_defaults(func=cmd_clean)

    pb = sub.add_parser("batch", help="批量处理目录下所有 PDF (自动检测结构型水印)")
    pb.add_argument("directory")
    pb.add_argument("-o", "--outdir", help="输出目录 (默认与源文件同目录, 加 .clean 后缀)")
    pb.add_argument("--suffix", default=".clean", help="输出后缀 (默认 .clean)")
    pb.add_argument("--with-text", action="store_true", help="同时自动移除文字水印(误报风险稍高)")
    pb.add_argument("--recursive", action="store_true", help="递归子目录")
    pb.add_argument("--dry-run", action="store_true", help="只显示每个文件的计划, 不修改")
    pb.set_defaults(func=cmd_batch)
    return p


def main():
    args = build_parser().parse_args()
    if args.cmd in ("inspect", "clean") and not os.path.exists(args.input):
        sys.exit(f"文件不存在: {args.input}")
    if args.cmd == "batch" and not os.path.isdir(args.directory):
        sys.exit(f"目录不存在: {args.directory}")
    args.func(args)


if __name__ == "__main__":
    main()
