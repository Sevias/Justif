"""Opening PDFs, including password-protected ones.

The stored original stays as received, still protected; only its reading uses the password.
"""

from typing import Any

from justif_api.config import get_settings


def open_pdf(data: bytes) -> Any:
    """A pypdfium2 document: opened as is, else with each configured password."""
    import pypdfium2 as pdfium  # type: ignore[import-untyped]

    try:
        return pdfium.PdfDocument(data)
    except pdfium.PdfiumError:
        for password in get_settings().pdf_passwords.get_secret_value().split("|"):
            if not password:
                continue
            try:
                return pdfium.PdfDocument(data, password=password)
            except pdfium.PdfiumError:
                continue
        raise
