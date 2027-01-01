"""Read-only comparison of cloud and local invoice line multisets."""
from collections import Counter
from decimal import Decimal, InvalidOperation


def compare_lines(source, local):
    def decimal(value):
        try:
            d = Decimal(str(value).replace(',', '').strip())
            return d if d.is_finite() else None
        except (InvalidOperation, ValueError):
            return None

    def source_rate(value):
        text = str(value or '').strip()
        if text in ('免税', '不征税', '零税率'):
            return text
        rate = decimal(text[:-1]) if text.endswith('%') else None
        return rate / 100 if rate is not None else None

    def local_rate(row):
        treatment = getattr(row, 'tax_treatment', None)
        if row.tax_rate == 0 and treatment:
            return {'exempt': '免税', 'non_taxable': '不征税', 'zero_rate': '零税率'}.get(treatment, treatment)
        return row.tax_rate

    cloud = Counter((str(r.get('ename') or '').strip(), decimal(r.get('金额')),
                     decimal(r.get('税额')), source_rate(r.get('taxRateText'))) for r in source)
    current = Counter((str(r.item_name or '').strip(), r.amount_excl_tax, r.tax_amount, local_rate(r)) for r in local)
    def display(counter):
        return [{'name': k[0], 'net': str(k[1]), 'tax': str(k[2]), 'rate': str(k[3]), 'count': n}
                for k, n in counter.items()]
    return {'cloud_only': display(cloud-current), 'local_only': display(current-cloud)}
