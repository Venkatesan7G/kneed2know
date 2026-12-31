"""Plain text out of an uploaded file."""
import io
import zipfile
from xml.etree import ElementTree

from pypdf import PdfReader

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def text_of(filename: str, data: bytes) -> str:
    """Raises ValueError for anything it cannot read."""
    kind = filename.lower().rsplit(".", 1)[-1]
    try:
        if kind in ("txt", "md"):
            text = data.decode("utf-8-sig")
        elif kind == "pdf":
            text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)
        elif kind == "docx":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if z.getinfo("word/document.xml").file_size > 20_000_000:
                    raise ValueError("document too large")
                root = ElementTree.fromstring(z.read("word/document.xml"))
            text = "\n".join("".join(t.text or "" for t in p.iter(f"{W}t")) for p in root.iter(f"{W}p"))
        else:
            raise ValueError("only .txt, .md, .pdf and .docx files")
    except UnicodeDecodeError:
        raise ValueError("this text file is not UTF-8; save it again as UTF-8") from None
    except ValueError:
        raise
    except Exception as exc:  # broken files fail in many ways
        raise ValueError(f"cannot read this file: {type(exc).__name__}") from exc
    text = text.replace("\x00", "")
    if not text.strip():
        raise ValueError("no text found (a scanned image needs OCR, which is not set up)")
    return text
