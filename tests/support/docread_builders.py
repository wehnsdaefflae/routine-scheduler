"""Document-reading builders: a run context and a PDF with known text on each page."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace


def text_pdf(path: Path, texts: list[str]) -> Path:
    """A minimal real PDF, one page per entry (an empty entry is a blank page). It holds
    no NUL byte, so only its format says it is not text."""
    n = len(texts)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{kids}] /Count {n} >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, text in enumerate(texts):
        stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET" if text else ""
        objs.append("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources "
                    f"<< /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>")
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out = b"%PDF-1.4\n"
    offsets = []
    for k, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{k} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n"
            "%%EOF\n").encode()
    path.write_bytes(out)
    return path


def docread_ctx(tmp_path):
    """The part of a run context a document read looks at, for a routine living in `tmp_path`."""
    return SimpleNamespace(routine=SimpleNamespace(dir=tmp_path, fs_read_roots=[]),
                           grants=None, depth=0, seen_paths=set(), read_roots=list,
                           write_roots=list,
                           server=SimpleNamespace(routines_home=tmp_path / "routines",
                                                  libraries_home=tmp_path / "libraries"))


# The names these builders had; an importer still using one moves to the name on the right.
_pdf = text_pdf
_ctx = docread_ctx
