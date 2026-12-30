import csv
import io

from lxml import html as lxml_html
from python_calamine import CalamineWorkbook

from .detect import IngestError
from .grid import Statement, map_grid

MAX_ROWS = 100_000


def load_grids(data: bytes, file_type: str) -> list[list[list]]:
    """One grid per sheet or table."""
    try:
        if file_type in ("xlsx", "xls"):
            wb = CalamineWorkbook.from_filelike(io.BytesIO(data))
            return [wb.get_sheet_by_name(n).to_python(nrows=MAX_ROWS) for n in wb.sheet_names]
        text = _decode(data)
        if file_type == "html":
            root = lxml_html.fromstring(text.encode("utf-8"), parser=lxml_html.HTMLParser(encoding="utf-8", no_network=True))
            tables = [[[" ".join(c.text_content().split()) for c in tr.xpath("./td|./th")] for tr in t.xpath(".//tr")]
                      for t in root.iter("table")]
            # Banks often put each section in its own table, so also try them joined together.
            return tables + ([[r for t in tables for r in t]] if len(tables) > 1 else [])
        sample = "\n".join(text.splitlines()[:60])
        delim = max("\t,;|", key=lambda d: sum(line.count(d) for line in sample.splitlines()))
        return [[[c.strip() for c in row] for row in csv.reader(io.StringIO(text), delimiter=delim)][:MAX_ROWS]]
    except IngestError:
        raise
    except Exception as e:
        raise IngestError(f"This file could not be read as a spreadsheet ({type(e).__name__}).") from e


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise IngestError("The text encoding of this file is not supported.")


def parse(data: bytes, file_type: str, account_type: str, profiles: dict, mapping: dict | None = None) -> Statement:
    from .pdf.template import read_labels
    grids = [g for g in load_grids(data, file_type) if g]
    if not grids:
        raise IngestError("The file has no rows.")
    if mapping:
        i = mapping.get("sheet", 0)
        if not 0 <= i < len(grids):
            raise IngestError("The mapping refers to a sheet that does not exist.")
        best, grid = map_grid(grids[i], account_type, mapping=mapping), grids[i]
    else:
        results = [(map_grid(g, account_type, profiles), i) for i, g in enumerate(grids)]
        best, i = max(results, key=lambda r: (not r[0].needs_mapping, sum(1 for x in r[0].rows if x.parsed), len(r[0].preview)))
        grid = grids[i]
        if best.mapping:
            best.mapping = {**best.mapping, "sheet": i}
    # Card exports often print the totals above or below the table.
    lines = [" ".join(str(c) for c in row if c not in (None, "")) for g in grids for row in g]
    read_labels("\n".join(lines), best, account_type)
    return best
