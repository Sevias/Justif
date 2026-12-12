import io
from dataclasses import dataclass

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from justif_api.pipeline.pdf import open_pdf

register_heif_opener()

ACCEPTED_FORMATS = {"JPEG", "PNG", "WEBP", "HEIF", "MPO"}


class UnsupportedFile(ValueError):
    pass


@dataclass
class Derived:
    image: Image.Image  # upright RGB, full resolution (for OCR)
    display_jpeg: bytes  # max 1600 px, no metadata (no GPS)
    thumb_jpeg: bytes  # max 400 px, no metadata
    width: int
    height: int


def open_image(data: bytes) -> Image.Image:
    try:
        im = Image.open(io.BytesIO(data))
        fmt = im.format
        im.load()
    except Exception as e:
        raise UnsupportedFile("Fichier illisible : envoie une photo JPEG, PNG ou HEIC.") from e
    if fmt not in ACCEPTED_FORMATS:
        raise UnsupportedFile(f"Format {fmt} non pris en charge (JPEG, PNG ou HEIC).")
    return ImageOps.exif_transpose(im).convert("RGB")


def jpeg(im: Image.Image, max_side: int, quality: int = 85) -> bytes:
    copy = im.copy()
    copy.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    copy.save(buf, "JPEG", quality=quality, optimize=True)  # no exif= argument: metadata dropped
    return buf.getvalue()


def derive(data: bytes) -> Derived:
    im = open_image(data)
    return Derived(im, jpeg(im, 1600), jpeg(im, 400), im.width, im.height)


MAX_PDF_PAGES = 10
PDF_DPI = 200


@dataclass
class SourcePages:
    images: list[Image.Image]
    kind: str  # "photo" or "pdf"
    truncated: bool = False


def load_pages(data: bytes) -> SourcePages:
    """Pages of an uploaded file: one photo, or the rendered pages of a PDF."""
    if data[:5] == b"%PDF-":
        try:
            pdf = open_pdf(data)
        except Exception as e:
            raise UnsupportedFile(
                "PDF illisible, ou protégé par un mot de passe qui n’est pas enregistré."
            ) from e
        try:
            count = len(pdf)
            if count == 0:
                raise UnsupportedFile("Ce PDF n’a aucune page.")
            images = [
                pdf[i].render(scale=PDF_DPI / 72).to_pil().convert("RGB")
                for i in range(min(count, MAX_PDF_PAGES))
            ]
        finally:
            pdf.close()
        return SourcePages(images, "pdf", truncated=count > MAX_PDF_PAGES)
    return SourcePages([open_image(data)], "photo")
