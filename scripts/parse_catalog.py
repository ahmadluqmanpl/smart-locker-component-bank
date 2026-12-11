"""Coordinate-aware extraction; stdout is limited to a compact reconciliation summary."""
import hashlib
import json
from pathlib import Path
import re
import pdfplumber

ROOT = Path(__file__).resolve().parents[1]


def clean(value):
    return re.sub(r"\s+", " ", value or "").strip()


def parse(output_dir=None):
    rules = json.loads((ROOT / "scripts/catalogue_rules.json").read_text())
    source = ROOT / "data/senarai_komponen_2022.pdf"
    records, reconciliation, review = [], [], []
    with pdfplumber.open(source) as pdf:
        assert len(pdf.pages) == 48, "Unexpected source page count"
        for page_number, sections in rules["pages"].items():
            page = pdf.pages[int(page_number) - 1]
            tables = [t for t in page.find_tables() if "Bil" in str(t.extract()[0])]
            assert len(tables) == len(sections), f"Unaccounted table on PDF page {page_number}"
            for table, (category_id, subsection) in zip(tables, sections):
                extracted = table.extract()
                header = extracted[0]
                starts = [i for i, value in enumerate(header) if clean(value)]
                assert len(starts) in (3, 4, 6), (page_number, header)
                boundaries = [table.rows[0].cells[i][0] for i in starts] + [table.bbox[2] + 1]
                count, source_rows, skipped = 0, [], 0
                logical_rows = []
                for row, cells in zip(extracted[1:], table.rows[1:]):
                    groups = [[], *([] for _ in starts[1:])]
                    for value, cell in zip(row, cells.cells):
                        if clean(value) and cell:
                            center = (cell[0] + cell[2]) / 2
                            index = next(i for i in range(len(starts)) if boundaries[i] <= center < boundaries[i+1])
                            groups[index].append(clean(value))
                    values = [clean(" ".join(g)) for g in groups]
                    if not any(values):
                        continue
                    if not values[0] and logical_rows:
                        logical_rows[-1] = [clean(a + " " + b) for a, b in zip(logical_rows[-1], values)]
                    else:
                        assert values[0].isdigit(), f"Unparsed row: PDF {page_number}: {values}"
                        logical_rows.append(values)
                for values in logical_rows:
                    source_rows.append(int(values[0]))
                    matrix = rules["matrix_columns"].get(subsection)
                    entries = list(enumerate(values[1:])) if matrix else [(None, values[1])]
                    for col, name in entries:
                        if name in ("", "-", "–"):
                            assert matrix, f"Missing component on page {page_number}"
                            skipped += 1
                            continue
                        normalizations = []
                        specification = matrix[col] if matrix else values[2]
                        if matrix:
                            corrected = {"1RO": "1R0", "IRO": "1R0"}.get(name, name)
                            if corrected != name:
                                normalizations.append(f"Resistance OCR: {name} -> {corrected}")
                            name = corrected
                        remarks = values[3] if not matrix and len(values) > 3 else ""
                        if name == "Raspberry Pie 3":
                            name = "Raspberry Pi 3"
                            normalizations.append("Display alias: Raspberry Pie 3 -> Raspberry Pi 3")
                        category = rules["categories"][category_id - 1]
                        identity = json.dumps([category, subsection, name, specification], ensure_ascii=False)
                        sku = f"C{category_id:02d}-{hashlib.sha256(identity.encode()).hexdigest()[:16].upper()}"
                        records.append(dict(sku=sku, category=category, subcategory=subsection,
                            name=name, specification=specification,
                            item_type="borrow_only" if "only be borrowed" in remarks.lower() else "consumable",
                            remarks=remarks, provenance=dict(pdf_page=int(page_number), printed_page=int(page_number)-1,
                            subsection=subsection, source_row=int(values[0]),
                            matrix_column=matrix[col] if matrix else None, original_source_text=values),
                            normalizations=normalizations))
                        count += 1
                reconciliation.append(dict(pdf_page=int(page_number), category=category_id,
                    subsection=subsection, source_rows=source_rows, products=count, skipped_matrix_cells=skipped))
    assert len({r["category"] for r in records}) == 25
    assert len({r["sku"] for r in records}) == len(records), "Duplicate canonical identity; review required"
    borrowed = [r for r in records if r["item_type"] == "borrow_only"]
    assert len(borrowed) == 1 and borrowed[0]["name"] == "Raspberry Pi 3" and borrowed[0]["specification"] == "Model B"
    for category, subsection in {(r["category"], r["subcategory"]) for r in records}:
        rows = [r["source_rows"] for r in reconciliation if rules["categories"][r["category"]-1] == category and r["subsection"] == subsection]
        sequence = [n for row in rows for n in row]
        assert sequence == list(range(1, max(sequence)+1)), f"Numbering gap: {category}/{subsection}: {sequence}"
    for r in records:
        if r["category"] == "Integrated Circuit" and r["subcategory"] == "General":
            review.append(dict(sku=r["sku"], reason="Source IC pairing requires technical review; preserved verbatim", name=r["name"], specification=r["specification"]))
    catalog = dict(schema_version=1, source=dict(file=source.name, sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        revision="Rev.2/2022", pages=48), categories=rules["categories"], components=sorted(records, key=lambda r: r["sku"]))
    report = dict(categories=25, total_skus=len(records), borrow_only=len(borrowed),
                  reconciliation=reconciliation, flagged_review_items=review, blockers=[])
    for path, data in [("data/components_catalog.json", catalog), ("data/catalogue_review.json", report)]:
        destination = ROOT / path if output_dir is None else output_dir / Path(path).name
        destination.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Categories: 25 | SKUs: {len(records)} | Borrow-only: {len(borrowed)} | Review items: {len(review)} (IC source pairings; see data/catalogue_review.json) | Blockers: 0")
    return catalog, report


if __name__ == "__main__":
    parse()
