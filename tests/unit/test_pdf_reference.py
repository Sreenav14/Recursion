from hashlib import sha256
from pathlib import Path
from unittest import TestCase, skipUnless
from urllib.parse import urlsplit
from unittest.mock import MagicMock, patch
import shutil

from research.knowledge.pdf_text import extract_pdf_text, MAX_PDF_BYTES
from research.knowledge.public_references import collect_public_references


def sample_pdf():
    """One-page portable PDF fixture with an exact cross-reference table."""
    stream = b"BT /F1 12 Tf 72 720 Td (Exact scientific passage.) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    data = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, value in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(f"{i} 0 obj\n".encode() + value + b"\nendobj\n")
    xref = len(data)
    data.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        data.extend(f"{offset:010d} 00000 n \n".encode())
    data.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(data)


class PDFReferenceTests(TestCase):
    def test_failed_public_read_has_status_only_and_never_reads_response_body(self):
        connection = MagicMock()
        response = connection.getresponse.return_value
        response.status = 403
        response.headers.get_content_type.return_value = "text/html"
        url = "https://papers.example/paper"
        with patch("research.knowledge.public_references._approved_connection",
                   return_value=(urlsplit(url), connection)):
            sources, issues = collect_public_references([url], {"papers.example"})
        self.assertFalse(sources)
        self.assertEqual(issues, [{"url": url, "reason": "reference_http_status", "http_status": 403}])
        response.read.assert_not_called()

    def test_reader_acquires_complete_document_and_selects_relevant_page(self):
        body = sample_pdf()
        connection = MagicMock()
        response = connection.getresponse.return_value
        response.status = 200
        response.headers.get_content_type.return_value = "application/pdf"
        response.getheader.return_value = "identity"
        response.read.return_value = body
        with (patch("research.knowledge.public_references._approved_connection",
                    return_value=(urlsplit("https://papers.example/paper.pdf"), connection)),
              patch("research.knowledge.pdf_text.configured_pdf_extractor", return_value=Path("/approved/pdftotext")),
              patch("research.knowledge.pdf_text.extract_pdf_text",
                    return_value=["Introduction", "Orbital stability follows from the stated perturbation assumptions."]) as extract):
            sources, issues = collect_public_references(["https://papers.example/paper.pdf"],
                {"papers.example"}, objective="Orbital stability perturbation")
        self.assertFalse(issues)
        self.assertEqual(sources[0]["page_number"], 2)
        self.assertEqual(sources[0]["extracted_pages"], 2)
        self.assertEqual(sources[0]["document_sha256"], sha256(body).hexdigest())
        expected_passage = "Orbital stability follows from the stated perturbation assumptions."
        self.assertEqual(sources[0]["excerpt"], expected_passage)
        self.assertEqual(sources[0]["excerpt_sha256"], sha256(expected_passage.encode("utf-8")).hexdigest())
        self.assertEqual(sources[0]["source_kind"], "pdf_extracted_passage")
        response.read.assert_called_once_with(MAX_PDF_BYTES + 1)
        extract.assert_called_once_with(body, Path("/approved/pdftotext"))

    def test_successful_http_pdf_without_extractor_never_reads_or_retains_body(self):
        url = "https://papers.example/reference.pdf"
        connection = MagicMock()
        response = connection.getresponse.return_value
        response.status = 200
        response.headers.get_content_type.return_value = "application/pdf"
        response.getheader.return_value = "identity"
        with (patch("research.knowledge.public_references._approved_connection",
                    return_value=(urlsplit(url), connection)),
              patch("research.knowledge.pdf_text.configured_pdf_extractor", return_value=None)):
            sources, issues = collect_public_references(
                [url], {"papers.example"}, read_limit=1, follow_links=False)
        self.assertEqual(sources, [])
        self.assertEqual(issues, [{"url": url, "reason": "reference_pdf_extractor_unavailable"}])
        response.read.assert_not_called()

    def test_corrupt_pdf_does_not_fall_back_to_html_or_claim_pdf_provenance(self):
        url = "https://papers.example/reference.pdf"
        connection = MagicMock()
        response = connection.getresponse.return_value
        response.status = 200
        response.headers.get_content_type.return_value = "application/pdf"
        response.getheader.return_value = "identity"
        response.read.return_value = b"<html><p>Not the approved scientific PDF.</p></html>"
        with (patch("research.knowledge.public_references._approved_connection",
                    return_value=(urlsplit(url), connection)),
              patch("research.knowledge.pdf_text.configured_pdf_extractor",
                    return_value=Path("/approved/pdftotext"))):
            sources, issues = collect_public_references(
                [url], {"papers.example"}, read_limit=1, follow_links=False)
        self.assertEqual(sources, [])
        self.assertEqual(issues, [{"url": url, "reason": "reference_pdf_unreadable"}])
        response.read.assert_called_once_with(MAX_PDF_BYTES + 1)

    def test_reject_unavailable_or_non_pdf_input(self):
        for value in (b"", b"not a PDF"):
            with self.assertRaises(ValueError):
                extract_pdf_text(value, Path("/approved/pdftotext"))
        with self.assertRaises(ValueError):
            extract_pdf_text(sample_pdf(), None)

    @skipUnless(shutil.which("pdftotext"), "Poppler is an optional deployment capability")
    def test_actual_poppler_extracts_fixture(self):
        pages = extract_pdf_text(sample_pdf(), Path(shutil.which("pdftotext")))
        self.assertEqual(len(pages), 1)
        self.assertIn("Exact scientific passage.", pages[0])
