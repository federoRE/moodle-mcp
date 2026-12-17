"""Build small real documents for tests (no binary fixtures in the repository)."""

import io


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(pages: list[str]) -> bytes:
    """A valid PDF with one Helvetica text block per page; "" makes a blank page."""
    count = len(pages)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(count))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {count} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for index, text in enumerate(pages):
        lines = text.split("\n") if text else []
        stream = ("BT /F1 12 Tf 72 720 Td 14 TL "
                  + " ".join(f"({_pdf_escape(line)}) Tj T*" for line in lines) + " ET") if lines else ""
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>".encode())
        data = stream.encode("latin-1")
        objects.append(b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return out


def make_pptx() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = "Intro to Graphs"
    slide.placeholders[1].text = "Vertices and edges"
    slide.notes_slide.notes_text_frame.text = "Mention Euler"
    second = presentation.slides.add_slide(presentation.slide_layouts[5])
    second.shapes.title.text = "Complexity"
    table = second.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
    for (row, col), text in {(0, 0): "Algorithm", (0, 1): "Cost",
                             (1, 0): "BFS", (1, 1): "O(V+E)"}.items():
        table.cell(row, col).text = text
    presentation.slides.add_slide(presentation.slide_layouts[6])  # blank slide
    buffer = io.BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()


def make_docx() -> bytes:
    from docx import Document

    document = Document()
    document.add_heading("Lab report", level=1)
    document.add_paragraph("First paragraph.")
    table = document.add_table(rows=2, cols=2)
    for (row, col), text in {(0, 0): "Name", (0, 1): "Value",
                             (1, 0): "n", (1, 1): "42"}.items():
        table.cell(row, col).text = text
    document.add_heading("Results", level=2)
    document.add_paragraph("Last paragraph.")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
