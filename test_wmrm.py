#!/usr/bin/env python3
"""Comprehensive test suite for wmrm (PDF watermark remover).
Verifies:
1. OCG Layer watermark detection and cleaning
2. Text watermark detection and redaction (preserving background & layout)
3. Image / Logo watermark detection and deletion
4. Form XObject watermark detection and stream clearing
5. Mixed multi-watermark document end-to-end cleaning
6. Layout integrity verification (bbox, font size, page dimensions, text content)
"""
import os
import shutil
import tempfile
import unittest

import fitz

import wmrm


class TestWmrmAlgorithms(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="wmrm_test_")

    def tearDown(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def _create_sample_png_bytes(self, width=60, height=60, color=(200, 50, 50)):
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, width, height), False)
        pix.set_rect(pix.irect, color)
        return pix.tobytes("png")

    def test_ocg_watermark_cleaning(self):
        """Test detection and lossless removal of OCG (layer) watermark."""
        pdf_path = os.path.join(self.temp_dir, "ocg_test.pdf")
        doc = fitz.open()
        ocg = doc.add_ocg("Watermark Confidential Layer", on=True)

        for i in range(3):
            page = doc.new_page(width=600, height=800)
            # Normal body text
            page.insert_text((72, 100), f"Page {i+1} Important Contract Body Text", fontsize=14)
            # Vector shape
            page.draw_rect(fitz.Rect(72, 120, 500, 125), color=(0, 0, 1), fill=(0.9, 0.9, 1))
            # OCG Watermark
            page.insert_text((150, 400), "DRAFT WATERMARK", fontsize=36, oc=ocg)

        doc.save(pdf_path)
        doc.close()

        # Step 1: Verification of detection
        doc_read = fitz.open(pdf_path)
        ocgs = doc_read.get_ocgs()
        self.assertEqual(len(ocgs), 1)
        ocg_xref = list(ocgs.keys())[0]
        self.assertTrue(wmrm._has_keyword(ocgs[ocg_xref]["name"]))

        # Step 2: Clean
        clean_path = os.path.join(self.temp_dir, "ocg_test.clean.pdf")
        class Args:
            input = pdf_path
            output = clean_path
            auto = True
            auto_layer = False
            auto_text = False
            auto_image = False
            auto_form = False
            layer = None
            text = None
            image = None
            form = None
            dry_run = False
            verbose = False

        targets = wmrm.compute_targets(doc_read, Args)
        self.assertIn(ocg_xref, targets["layers"])
        counts = wmrm.apply_removals(doc_read, targets)
        doc_read.save(clean_path, garbage=4)
        doc_read.close()

        # Step 3: Layout & content integrity verification
        doc_clean = fitz.open(clean_path)
        self.assertEqual(doc_clean.page_count, 3)
        for i in range(3):
            page = doc_clean[i]
            text = page.get_text()
            self.assertIn(f"Page {i+1} Important Contract Body Text", text)
            self.assertNotIn("DRAFT WATERMARK", text)
            # Verify drawings intact
            drawings = page.get_drawings()
            self.assertGreater(len(drawings), 0)
        doc_clean.close()

    def test_text_watermark_cleaning_and_layout_integrity(self):
        """Test text watermark removal with redaction, verifying non-overlapping body text layout is intact."""
        pdf_path = os.path.join(self.temp_dir, "text_wm_test.pdf")
        doc = fitz.open()

        for i in range(3):
            page = doc.new_page(width=595, height=842)
            # Body text positioned on the left side
            page.insert_text((50, 80), f"Section {i+1}: Standard Header", fontsize=16)
            page.insert_text((50, 150), "Paragraph 1: Precision geometry must be preserved.", fontsize=11)
            page.insert_text((50, 200), "Paragraph 2: Financial records and table contents.", fontsize=11)
            # Rotated text watermark positioned in the center-right area (x around 400)
            page.insert_text((400, 600), "CONFIDENTIAL COPY", fontsize=36, rotate=90, color=(0.8, 0.8, 0.8))

        doc.save(pdf_path)
        doc.close()

        # Step 1: Detect
        doc_read = fitz.open(pdf_path)
        detected = wmrm.detect_text_watermarks(doc_read)
        self.assertTrue(any("CONFIDENTIAL" in d for d in detected))

        # Check that body text was NOT falsely detected
        for d in detected:
            self.assertNotIn("Section", d)
            self.assertNotIn("Precision geometry", d)
            self.assertNotIn("Financial records", d)

        # Step 2: Remove text watermark
        clean_path = os.path.join(self.temp_dir, "text_wm_test.clean.pdf")
        patterns = [r"CONFIDENTIAL.*"]
        removed_count = wmrm.remove_text_watermarks(doc_read, patterns)
        self.assertEqual(removed_count, 3)
        doc_read.save(clean_path)
        doc_read.close()

        # Step 3: Verify body text layout integrity
        doc_clean = fitz.open(clean_path)
        for i in range(3):
            page = doc_clean[i]
            spans = list(wmrm.iter_spans(page))
            span_texts = [s["text"] for s in spans]
            self.assertTrue(any(f"Section {i+1}: Standard Header" in t for t in span_texts))
            self.assertTrue(any("Paragraph 1: Precision geometry must be preserved." in t for t in span_texts))
            self.assertTrue(any("Paragraph 2: Financial records and table contents." in t for t in span_texts))
            self.assertFalse(any("CONFIDENTIAL" in t for t in span_texts))

            # Check bbox of Paragraph 1
            p1_spans = [s for s in spans if "Precision geometry" in s["text"]]
            self.assertTrue(len(p1_spans) > 0)
            p1_bbox = p1_spans[0]["bbox"]
            self.assertAlmostEqual(p1_bbox[0], 50, delta=2)
            self.assertAlmostEqual(p1_spans[0]["size"], 11, delta=0.5)
        doc_clean.close()

    def test_image_watermark_cleaning(self):
        """Test image watermark detection (multi-page repetition) and deletion."""
        pdf_path = os.path.join(self.temp_dir, "img_wm_test.pdf")
        doc = fitz.open()

        logo_bytes = self._create_sample_png_bytes(50, 50, (255, 0, 0))
        unique_img_bytes = self._create_sample_png_bytes(100, 100, (0, 200, 0))

        for i in range(4):
            page = doc.new_page(width=595, height=842)
            page.insert_text((50, 100), f"Page {i+1} with logo and content.", fontsize=12)
            # Repeated logo watermark across all 4 pages
            page.insert_image(fitz.Rect(500, 50, 550, 100), stream=logo_bytes)
            # Unique illustration only on page 0
            if i == 0:
                page.insert_image(fitz.Rect(50, 200, 150, 300), stream=unique_img_bytes)

        doc.save(pdf_path)
        doc.close()

        # Step 1: Detect
        doc_read = fitz.open(pdf_path)
        wm_imgs = wmrm.detect_image_watermarks(doc_read)
        self.assertEqual(len(wm_imgs), 1)  # Only repeated logo should be detected!

        # Step 2: Remove
        clean_path = os.path.join(self.temp_dir, "img_wm_test.clean.pdf")
        removed = wmrm.remove_images(doc_read, wm_imgs)
        self.assertEqual(removed, 1)
        doc_read.save(clean_path)
        doc_read.close()

        # Step 3: Verify unique image preserved, logo replaced with placeholder
        doc_clean = fitz.open(clean_path)
        imgs_p0 = doc_clean[0].get_images()
        sizes = [fitz.Pixmap(doc_clean, img[0]).width for img in imgs_p0]
        self.assertIn(100, sizes)
        doc_clean.close()

    def test_form_xobject_watermark_cleaning(self):
        """Test Form XObject watermark detection (shared across >=60% pages, covering >=40% area) and removal."""
        pdf_path = os.path.join(self.temp_dir, "form_wm_test.pdf")
        doc = fitz.open()

        w, h = 500.0, 700.0
        for i in range(3):
            page = doc.new_page(width=w, height=h)
            page.insert_text((50, 100), f"Document Page {i+1} Normal Content", fontsize=14)

        # Create a Form XObject shared across pages
        form_xref = doc.get_new_xref()
        doc.update_object(form_xref, f"<< /Type /XObject /Subtype /Form /BBox [0 0 {w} {h}] >>")
        doc.update_stream(form_xref, b"q 0.85 0.85 0.85 rg BT /Helv 24 Tf 100 350 Td (TILED FORM WATERMARK BACKGROUND) Tj ET Q")

        for i in range(3):
            page = doc[i]
            page.clean_contents()
            cx = page.get_contents()[0]
            st = doc.xref_stream(cx) or b""
            doc.update_stream(cx, st + b" /F_WM Do\n")
            doc.xref_set_key(page.xref, "Resources/XObject", f"<< /F_WM {form_xref} 0 R >>")

        doc.save(pdf_path)
        doc.close()

        # Step 1: Detect Form watermark
        doc_read = fitz.open(pdf_path)
        wm_forms = wmrm.detect_form_watermarks(doc_read)
        self.assertEqual(len(wm_forms), 1)

        # Step 2: Clean
        clean_path = os.path.join(self.temp_dir, "form_wm_test.clean.pdf")
        counts = wmrm.apply_removals(doc_read, {"layers": set(), "images": set(), "forms": wm_forms, "patterns": []})
        self.assertEqual(counts["form"], 1)
        doc_read.save(clean_path)
        doc_read.close()

        # Step 3: Verify content intact & form stream emptied
        doc_clean = fitz.open(clean_path)
        detected_form_xref = list(wm_forms)[0]
        self.assertEqual(doc_clean.xref_stream(detected_form_xref).strip(), b"")
        for i in range(3):
            page = doc_clean[i]
            text = page.get_text()
            self.assertIn(f"Document Page {i+1} Normal Content", text)
        doc_clean.close()

    def test_mixed_watermark_full_auto(self):
        """Test full auto cleaning on document with all 4 types of watermarks."""
        pdf_path = os.path.join(self.temp_dir, "mixed_test.pdf")
        doc = fitz.open()
        ocg = doc.add_ocg("Watermark Top Layer", on=True)
        img_bytes = self._create_sample_png_bytes(40, 40, (200, 20, 20))

        w, h = 500.0, 700.0
        for i in range(3):
            page = doc.new_page(width=w, height=h)
            page.insert_text((50, 80), f"Page {i+1} Heading", fontsize=16)
            page.insert_text((50, 120), "Body paragraph with numbers 123456.", fontsize=11)
            # 1. OCG Layer
            page.insert_text((100, 200), "SECRET-WATERMARK-LAYER", fontsize=20, oc=ocg)
            # 2. Text Watermark (rotated, positioned on the right)
            page.insert_text((420, 600), "SAMPLE 样品 PREVIEW", fontsize=30, rotate=90, color=(0.85, 0.85, 0.85))
            # 3. Image Logo
            page.insert_image(fitz.Rect(420, 40, 460, 80), stream=img_bytes)

        # 4. Shared Form XObject
        form_xref = doc.get_new_xref()
        doc.update_object(form_xref, f"<< /Type /XObject /Subtype /Form /BBox [0 0 {w} {h}] >>")
        doc.update_stream(form_xref, b"q 0.9 0.9 0.9 rg BT /Helv 24 Tf 50 300 Td (SHARED FORM LOGO) Tj ET Q")

        for i in range(3):
            page = doc[i]
            page.clean_contents()
            cx = page.get_contents()[0]
            st = doc.xref_stream(cx) or b""
            doc.update_stream(cx, st + b" /F_WM Do\n")
            # Preserve existing Resources/XObject entries (such as images) and append Form
            t, v = doc.xref_get_key(page.xref, "Resources/XObject")
            if t == "dict":
                new_v = v.rstrip(">").strip() + f" /F_WM {form_xref} 0 R >>"
            else:
                new_v = f"<< /F_WM {form_xref} 0 R >>"
            doc.xref_set_key(page.xref, "Resources/XObject", new_v)

        doc.save(pdf_path)
        doc.close()

        # Execute auto clean via CLI Namespace
        clean_path = os.path.join(self.temp_dir, "mixed_test.clean.pdf")
        class CleanArgs:
            input = pdf_path
            output = clean_path
            auto = True
            auto_layer = False
            auto_text = False
            auto_image = False
            auto_form = False
            layer = None
            text = None
            image = None
            form = None
            dry_run = False
            verbose = False

        doc_clean_run = fitz.open(pdf_path)
        targets = wmrm.compute_targets(doc_clean_run, CleanArgs)
        counts = wmrm.apply_removals(doc_clean_run, targets)
        doc_clean_run.save(clean_path, garbage=4, deflate=True, clean=True)
        doc_clean_run.close()

        self.assertGreater(counts["layer"], 0)
        self.assertGreater(counts["image"], 0)
        self.assertGreater(counts["form"], 0)
        self.assertGreater(counts["text"], 0)

        # Verify output
        doc_res = fitz.open(clean_path)
        self.assertEqual(doc_res.page_count, 3)
        for i in range(3):
            page = doc_res[i]
            # Dimensions preserved
            self.assertEqual(page.rect.width, 500)
            self.assertEqual(page.rect.height, 700)
            # Content preserved
            txt = page.get_text()
            self.assertIn(f"Page {i+1} Heading", txt)
            self.assertIn("Body paragraph with numbers 123456.", txt)
            # Watermarks removed
            self.assertNotIn("SECRET-WATERMARK-LAYER", txt)
            self.assertNotIn("SAMPLE", txt)
        doc_res.close()


if __name__ == "__main__":
    unittest.main()
