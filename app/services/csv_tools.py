import csv
import io

FIELDS = ['sku', 'category', 'subcategory', 'name', 'specification', 'item_type', 'remarks', 'physical_stock', 'low_stock_threshold', 'is_active']


def parse_csv(text):
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    if reader.fieldnames != FIELDS:
        raise ValueError('CSV columns must be: ' + ','.join(FIELDS))
    rows, seen = [], set()
    for index, row in enumerate(reader, 2):
        if index > 2001:
            raise ValueError('Maximum 2000 rows')
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f'Row {index}: incorrect column count')
        row = {key: value.strip() for key, value in row.items()}
        if not all(row[key] for key in ('sku', 'category', 'subcategory', 'name')) or row['sku'] in seen:
            raise ValueError(f'Row {index}: required fields or duplicate SKU')
        if row['item_type'] not in ('consumable', 'borrow_only') or row['is_active'] not in ('true', 'false'):
            raise ValueError(f'Row {index}: invalid item type or active flag')
        for key in ('physical_stock', 'low_stock_threshold'):
            row[key] = int(row[key])
            if row[key] < 0:
                raise ValueError(f'Row {index}: negative stock/threshold')
        for key, limit in [('sku', 64), ('category', 160), ('subcategory', 160), ('name', 255)]:
            if len(row[key]) > limit:
                raise ValueError(f'Row {index}: {key} too long')
        row['is_active'] = row['is_active'] == 'true'
        seen.add(row['sku'])
        rows.append(row)
    if not rows:
        raise ValueError('CSV is empty')
    return rows


def safe_cell(value):
    text = str(value)
    return "'" + text if text.startswith(('\t', '\r', '\n')) or text.lstrip().startswith(('=', '+', '-', '@')) else text


def export_csv(headers, rows):
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(headers)
    writer.writerows([[safe_cell(value) for value in row] for row in rows])
    return output.getvalue()
