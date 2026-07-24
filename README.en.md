# wmrm — PDF Watermark Remover

[中文](README.md) · **English**

A command-line tool built on **PyMuPDF** that removes four kinds of PDF watermarks, for a single file or a whole directory.

![wmrm --help](docs/help.png)

| Type | How it's removed | Lossless |
|---|---|---|
| **OCG / layer watermark** | Strips the `/OC … BDC … EMC` marked-content blocks from the content stream | ✅ only the watermark block is removed |
| **Text overlay watermark** | Locates the watermark text and removes just the text layer (keeps the background/graphics underneath) | ⚠️ removes text inside the watermark box |
| **Image / logo watermark** | `delete_image(xref)` clears it across all pages | ✅ replaced by a transparent placeholder |
| **Form XObject watermark** | A page-sized Form container reused on many pages (e.g. tiled logos) — its content stream is emptied | ✅ lossless |

> ⚠️ Use only on documents you have the right to modify (your own material, licensed assets, etc.). The tool **never overwrites the original**; it writes `<name>.clean.pdf` by default.

## Install

From source (pulls in PyMuPDF and registers the `wmrm` command):

```bash
pip install git+https://github.com/aigoup/pdf-watermark-remover.git
```

Or clone and install locally (use `-e` for an editable dev install):

```bash
git clone https://github.com/aigoup/pdf-watermark-remover.git
cd pdf-watermark-remover
pip install .        # or: pip install -e .
```

After install the `wmrm` command is available globally. You can also skip install and run the script directly:

```bash
python3 -m pip install pymupdf
python3 wmrm.py inspect in.pdf
```

(`wmrm` and `python3 wmrm.py` are interchangeable in every example below.)

## Usage

### 1. Inspect

See what watermarks a file contains first:

```bash
wmrm inspect in.pdf
```

Lists: OCG layers, each image xref and how many pages it appears on, Form XObject watermark candidates, and text watermark candidates (suspected items are flagged).

### 2. Clean a single file

```bash
# Auto removal (one shot, good for common watermarks)
wmrm clean in.pdf --auto

# Explicit and fully controlled
wmrm clean in.pdf --text "SAMPLE|DRAFT|CONFIDENTIAL" --image 12 --form 243 --layer watermark

# Only auto-clean Form type / only auto-remove images
wmrm clean in.pdf --auto-form -o out.pdf
wmrm clean in.pdf --auto-image

# Preview without changing anything
wmrm clean in.pdf --auto --dry-run -v
```

### 3. Batch a whole directory

```bash
# Every *.pdf in the folder, each written to <name>.clean.pdf
wmrm batch ./catalogs/

# Preview what would be removed from each file
wmrm batch ./catalogs/ --dry-run

# Write to a separate folder, recurse subdirs, also remove text watermarks
wmrm batch ./catalogs/ -o ./cleaned/ --recursive --with-text
```

Batch mode defaults to the **low-false-positive structural watermarks** (layer / Form / image). Text watermarks carry a slightly higher false-positive risk, so they require an explicit `--with-text`. Existing `*.clean.pdf` files are skipped.

## Command options

**clean**

| Option | Description |
|---|---|
| `-o, --output` | Output path (default `<name>.clean.pdf`) |
| `--text REGEX` | Remove text watermarks by regex, repeatable |
| `--image XREF` | Remove image watermark by xref, repeatable |
| `--form XREF` | Empty a Form watermark by xref, repeatable |
| `--layer NAME` | Remove OCG layer by name substring, repeatable |
| `--auto-text` / `--auto-image` / `--auto-form` / `--auto-layer` | Per-category auto detection |
| `--auto` | Turn on all four autos |
| `--dry-run` / `-v` | Show the plan only / verbose output |

**batch**

| Option | Description |
|---|---|
| `-o, --outdir` | Output directory (default: alongside each source file) |
| `--suffix` | Output suffix (default `.clean`) |
| `--with-text` | Also auto-remove text watermarks |
| `--recursive` | Recurse into subdirectories |
| `--dry-run` | Show each file's plan only |

## Detection heuristics

- **Layer**: name contains keywords like `watermark / sample / confidential / draft / logo…`.
- **Image**: appears on ≥60% of pages (≥2 pages). Single-page files are not auto-judged.
- **Form**: the **same** Form object is reused on ≥60% of pages and its BBox covers ≥40% of the page.
  Key safeguard: it must be the *same xref reused across pages* — a per-page content-wrapper Form is never misflagged.
- **Text**: rotated / keyword match / light-gray + large font / repeated across pages with one of those visual traits.
  Plain "repeated on many pages" (e.g. header/footer body text) is **not** treated as a watermark.

When unsure, run `inspect` or `--dry-run` first, then decide.

## Limitations

- Watermarks "burned" into a full-page raster of a scanned document (watermark and content in the same bitmap) are **not** handled — that needs image inpainting.
- Text watermarks are removed via redaction, which also drops any other text overlapping the watermark box — for large diagonal watermarks that cross the page, check with `--dry-run` / `-v` first.

## License

This project is licensed under **AGPL-3.0** (see [LICENSE](LICENSE)).

Because it depends on [PyMuPDF](https://github.com/pymupdf/PyMuPDF) (AGPL-3.0 / commercial dual license), any distribution is subject to the AGPL. For use in closed-source products, obtain a commercial PyMuPDF license from Artifex.

## Files

- `wmrm.py` — the program (single module, PyMuPDF is the only third-party dependency)
- `make_test_pdf.py` — generates a test PDF with several watermark types
- `make_screenshot.py` — regenerates `docs/help.png`
