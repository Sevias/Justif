"""Password-protected PDFs open with the configured passwords only."""

import base64

import pytest

from justif_api.config import get_settings
from justif_api.pipeline.images import UnsupportedFile, load_pages

# One blank page, encrypted with the password "s3cret$x".
PROTECTED = base64.b64decode(
    "JVBERi0xLjMKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgPGJlYmVjMWNjNWY+Cj4+CmVuZG9iagoyIDAgb2JqCjw8"
    "Ci9UeXBlIC9QYWdlcwovQ291bnQgMQovS2lkcyBbIDQgMCBSIF0KPj4KZW5kb2JqCjMgMCBvYmoKPDwKL1R5cGUgL0Nh"
    "dGFsb2cKL1BhZ2VzIDIgMCBSCj4+CmVuZG9iago0IDAgb2JqCjw8Ci9UeXBlIC9QYWdlCi9SZXNvdXJjZXMgPDwKPj4K"
    "L01lZGlhQm94IFsgMC4wIDAuMCAxMDAgMTAwIF0KL1BhcmVudCAyIDAgUgo+PgplbmRvYmoKNSAwIG9iago8PAovViAx"
    "Ci9SIDIKL0xlbmd0aCA0MAovUCA0Mjk0OTY3MjkyCi9GaWx0ZXIgL1N0YW5kYXJkCi9PIDwwMDg4ODVlY2NlMjNhZTMz"
    "MmU4MmJiN2UwYTVhNmY2MWU0ZTllOTBjMTVjYWUyYjZiYWQ0ODZkY2JkNGVjY2ViPgovVSA8YWRjMmZhNWUwOWU5ZjIx"
    "ZDgyOTA0YTdiYTkwYjExN2QxMTY5YWM3NDNmZGQyNWMyYzYwMmY5OGZkMjc2YTU1Mz4KPj4KZW5kb2JqCnhyZWYKMCA2"
    "CjAwMDAwMDAwMDAgNjU1MzUgZiAKMDAwMDAwMDAxNSAwMDAwMCBuIAowMDAwMDAwMDU5IDAwMDAwIG4gCjAwMDAwMDAx"
    "MTggMDAwMDAgbiAKMDAwMDAwMDE2NyAwMDAwMCBuIAowMDAwMDAwMjYxIDAwMDAwIG4gCnRyYWlsZXIKPDwKL1NpemUg"
    "NgovUm9vdCAzIDAgUgovSW5mbyAxIDAgUgovSUQgWyA8Y2E2N2U1OTkxYWM4MWE5N2Y5NjA3M2NhN2I1OGY1MTg+IDxj"
    "YTY3ZTU5OTFhYzgxYTk3Zjk2MDczY2E3YjU4ZjUxOD4gXQovRW5jcnlwdCA1IDAgUgo+PgpzdGFydHhyZWYKNDc1CiUl"
    "RU9GCg=="
)


@pytest.fixture
def passwords(monkeypatch: pytest.MonkeyPatch):
    def use(value: str) -> None:
        monkeypatch.setenv("JUSTIF_PDF_PASSWORDS", value)
        get_settings.cache_clear()

    yield use
    monkeypatch.undo()
    get_settings.cache_clear()


def test_protected_pdf_opens_with_one_of_the_passwords(passwords) -> None:
    pytest.importorskip("pypdfium2")
    passwords("wrong|s3cret$x")
    assert len(load_pages(PROTECTED).images) == 1


def test_protected_pdf_without_the_password_is_refused(passwords) -> None:
    pytest.importorskip("pypdfium2")
    passwords("wrong")
    with pytest.raises(UnsupportedFile, match="mot de passe"):
        load_pages(PROTECTED)
