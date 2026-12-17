import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image as PILImage

from moodle_mcp import reader
from samples import make_docx, make_pdf, make_pptx


class ReaderCase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def write(self, name, data):
        path = Path(self.directory.name) / name
        path.write_bytes(data)
        return path


class DetectFormatTests(ReaderCase):
    def test_formats_by_content(self):
        cases = {"a.pdf": make_pdf(["x"]), "deck.pptx": make_pptx(), "doc.docx": make_docx(),
                 "main.py": b"print('hi')\n", "Makefile": b"all:\n\tcc x.c\n",
                 "nb.ipynb": b'{"cells": []}', "noext": "caffè\n".encode()}
        expected = {"a.pdf": "pdf", "deck.pptx": "pptx", "doc.docx": "docx", "main.py": "text",
                    "Makefile": "text", "nb.ipynb": "ipynb", "noext": "text"}
        for name, data in cases.items():
            with self.subTest(name=name):
                self.assertEqual(reader.detect_format(self.write(name, data), name), expected[name])

    def test_content_wins_over_misleading_extension(self):
        self.assertEqual(reader.detect_format(self.write("slides.txt", make_pdf(["x"])), "slides.txt"), "pdf")

    def test_binary_and_legacy_formats_rejected(self):
        png = self.write("img.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            reader.detect_format(png, "img.png")
        doc = self.write("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1\x00\x00")
        with self.assertRaisesRegex(ValueError, "DOCX or PDF"):
            reader.detect_format(doc, "old.doc")


class ExtractionTests(ReaderCase):
    def test_pdf_pages_and_blank_page(self):
        path = self.write("a.pdf", make_pdf(["Hello page one\nsecond line", "", "Page (three)"]))
        units = reader.extract_pdf(path)
        self.assertEqual(len(units), 3)
        self.assertIn("Hello page one", units[0])
        self.assertIn("second line", units[0])
        self.assertEqual(units[1], "")
        self.assertIn("Page (three)", units[2])
        result = reader.paginate(units, "pdf", "a.pdf")
        self.assertIn("--- Page 2/3 ---", result["text"])
        self.assertIn("view_course_page", result["text"])

    def test_damaged_pdf(self):
        with self.assertRaisesRegex(ValueError, "Cannot open PDF"):
            reader.extract_pdf(self.write("bad.pdf", b"%PDF-1.4 garbage"))

    def test_pptx_titles_tables_notes(self):
        units = reader.extract_pptx(self.write("deck.pptx", make_pptx()))
        self.assertEqual(len(units), 3)
        self.assertTrue(units[0].startswith("# Intro to Graphs"))
        self.assertIn("Vertices and edges", units[0])
        self.assertIn("Speaker notes: Mention Euler", units[0])
        self.assertIn("BFS | O(V+E)", units[1])
        self.assertEqual(units[2], "")
        self.assertIn("No text on this slide", reader.paginate(units, "pptx", "d", "3")["text"])

    def test_docx_in_document_order(self):
        (text,) = reader.extract_docx(self.write("doc.docx", make_docx()))
        order = [text.index(s) for s in ("# Lab report", "First paragraph.", "n | 42",
                                         "## Results", "Last paragraph.")]
        self.assertEqual(order, sorted(order))

    def test_text_encodings(self):
        cases = {"utf8.py": "x = 'è'\r\n".encode("utf-8"),
                 "bom.txt": "﻿hello è".encode("utf-8"),
                 "legacy.c": "/* caffè */".encode("cp1252"),
                 "wide.txt": "hello è".encode("utf-16")}
        for name, data in cases.items():
            with self.subTest(name=name):
                (text,) = reader.extract_text(self.write(name, data))
                self.assertIn("è", text)
                self.assertNotIn("\r", text)
                self.assertFalse(text.startswith("﻿"))

    def test_notebook_keeps_sources_drops_outputs(self):
        notebook = ('{"cells": [{"cell_type": "markdown", "source": ["# Title"]},'
                    '{"cell_type": "code", "source": "x = 1", "outputs": [{"data": "QUFB"}]}]}')
        (text,) = reader.extract_notebook(self.write("nb.ipynb", notebook.encode()))
        self.assertIn("# %% [markdown]\n# Title", text)
        self.assertIn("x = 1", text)
        self.assertNotIn("QUFB", text)

    def test_extraction_budget(self):
        budget = reader._Budget(10)
        self.assertEqual(budget.take("x" * 6), "x" * 6)
        with self.assertRaisesRegex(ValueError, "too much text"):
            budget.take("x" * 5)

    def test_malformed_office_file(self):
        with self.assertRaisesRegex(ValueError, "Cannot extract text"):
            reader.extract_units(self.write("x.docx", b"PK\x03\x04broken"), "docx")


class PageSelectionTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(reader.parse_pages(None, 3), [1, 2, 3])
        self.assertEqual(reader.parse_pages("all", 2), [1, 2])
        self.assertEqual(reader.parse_pages("3", 5), [3])
        self.assertEqual(reader.parse_pages("2-4", 5), [2, 3, 4])
        self.assertEqual(reader.parse_pages("1, 4,7-9", 10), [1, 4, 7, 8, 9])
        self.assertEqual(reader.parse_pages("4-", 5), [4, 5])
        self.assertEqual(reader.parse_pages("3-99", 5), [3, 4, 5])

    def test_invalid(self):
        for spec in ("0", "5-2", "abc", "6", "1-x"):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                reader.parse_pages(spec, 5)

    def test_format(self):
        self.assertEqual(reader.format_pages([1, 2, 3, 5, 7, 8]), "1-3,5,7-8")
        self.assertEqual(reader.format_pages([]), "")


class PaginationTests(unittest.TestCase):
    def collect(self, units, fmt, max_chars, pages=None):
        """Follow next_offset to the end; return the responses."""
        responses, offset = [], 0
        while offset is not None:
            response = reader.paginate(units, fmt, "f", pages, offset, max_chars)
            responses.append(response)
            offset = response["next_offset"]
            self.assertLess(len(responses), 1000)
        return responses

    def test_short_text_is_complete(self):
        result = reader.paginate(["hello"], "text", "f.txt")
        self.assertTrue(result["complete"])
        self.assertIsNone(result["next_offset"])
        self.assertEqual(result["text"], "hello")
        self.assertEqual(result["continuation"], "End of the selected text.")

    def test_default_limit_is_100k(self):
        units = ["line of text\n" * 20_000]  # 260,000 characters
        responses = self.collect(units, "text", reader.MAX_CHARS)
        self.assertEqual(len(responses), 3)
        self.assertTrue(all(r["returned_chars"] <= 100_000 for r in responses))
        self.assertEqual("".join(r["text"] for r in responses), units[0])
        first = responses[0]
        self.assertIn(f"offset={first['next_offset']}", first["continuation"])
        self.assertTrue(first["text"].endswith("\n"))  # cut at a line end

    def test_cuts_at_page_boundaries(self):
        units = [f"page {i} " + "x" * 300 for i in range(1, 11)]
        responses = self.collect(units, "pdf", 1000)
        for response in responses[:-1]:
            self.assertTrue(response["text"].startswith("--- Page "))
            self.assertTrue(response["text"].endswith("\n\n"))
        covered = ",".join(r["pages_in_response"] for r in responses)
        self.assertEqual(reader.parse_pages(covered, 10), list(range(1, 11)))
        self.assertIn('pages="1-10"', responses[0]["continuation"])

    def test_single_long_page_is_split(self):
        units = ["y" * 2500]
        responses = self.collect(units, "pdf", 1000)
        self.assertEqual(len(responses), 3)
        self.assertEqual(responses[1]["pages_in_response"], "1")
        self.assertIn("y" * 2500, "".join(r["text"] for r in responses))

    def test_page_selection(self):
        result = reader.paginate(["one", "two", "three", "four"], "pptx", "d", "2,4")
        self.assertEqual(result["pages"], "2,4")
        self.assertIn("--- Slide 2/4 ---\ntwo", result["text"])
        self.assertNotIn("three", result["text"])
        self.assertEqual(result["total_pages"], 4)

    def test_offset_errors(self):
        with self.assertRaises(ValueError):
            reader.paginate(["abc"], "text", "f", offset=-1)
        with self.assertRaises(ValueError):
            reader.paginate(["abc"], "text", "f", offset=4)
        self.assertEqual(reader.paginate(["abc"], "text", "f", offset=3)["text"], "")


class RenderTests(ReaderCase):
    def test_render_page_png(self):
        path = self.write("a.pdf", make_pdf(["one", "two"]))
        data, image_format, total = reader.render_pdf_page(path, 2)
        self.assertEqual((image_format, total), ("png", 2))
        self.assertTrue(data.startswith(b"\x89PNG"))
        image = PILImage.open(io.BytesIO(data))
        self.assertEqual(max(image.size), reader.RENDER_LONG_SIDE)

    def test_render_out_of_range(self):
        path = self.write("a.pdf", make_pdf(["one"]))
        for page in (0, 2):
            with self.subTest(page=page), self.assertRaisesRegex(ValueError, "does not exist"):
                reader.render_pdf_page(path, page)


if __name__ == "__main__":
    unittest.main()
