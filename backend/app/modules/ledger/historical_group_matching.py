"""Match unlinked invoices to balanced, explicitly described historical batches."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import re

ITEM_ALIASES = {
    '餐费': ('餐饮服务', '餐饮', '餐饮费'),
}

def unique_amount_partition(amounts, targets):
    """Return a partition only when each target has exactly one subset."""
    if not 2 <= len(amounts) <= 34 or len(targets) < 2 or any(x <= 0 for x in amounts + targets):
        return None
    midpoint = len(amounts) // 2

    def subset_sums(values):
        sums = [(0, 0)]
        for i, value in enumerate(values):
            sums += [(total + value, mask | (1 << i)) for total, mask in sums]
        return sums

    left = defaultdict(list)
    for total, mask in subset_sums(amounts[:midpoint]):
        if len(left[total]) < 2:
            left[total].append(mask)
    right = subset_sums(amounts[midpoint:])
    groups, used = [], set()
    for target in targets:
        found = []
        for total, mask in right:
            for other in left.get(target - total, ()):
                found.append(other | (mask << midpoint))
                if len(found) > 1:
                    return None
        if len(found) != 1:
            return None
        group = {i for i in range(len(amounts)) if found[0] & (1 << i)}
        if used & group:
            return None
        groups.append(group)
        used.update(group)
    return groups if len(used) == len(amounts) else None


def grouped_invoice_matches(headers, vouchers):
    """Return reviewable batch evidence. Never allocate a voucher line to one invoice."""
    def money(value):
        n = Decimal(str(value or 0).replace(',', '').strip())
        if not n.is_finite():
            raise ValueError()
        return n

    eligible = defaultdict(list)
    linked = defaultdict(list)
    for index, h in enumerate(headers):
        if h.get('vid') and h.get('pid'):
            linked[(str(h['pid']),str(h['vid']))].append((index,h))
        if h.get('vid') or h.get('发票状态') != '正常' or h.get('_direction') != 'input':
            continue
        names = h.get('_line_names') or []
        period = str(h.get('开票日期') or '')[:7]
        try:
            net, tax, gross = (money(h.get(k)) for k in ('合计金额','合计税额','价税合计'))
            if not names or net <= 0 or tax < 0 or net + tax != gross:
                continue
        except (InvalidOperation, ValueError):
            continue
        eligible[period].append((index, names, net, tax, gross))
    proposals = defaultdict(list)
    unlinked_numbers = defaultdict(list)
    for index,h in enumerate(headers):
        number = str(h.get('发票号码') or '')
        if not h.get('vid') and h.get('_direction') in ('input','output') and h.get('发票状态') == '正常' and re.fullmatch(r'[0-9]{8,32}',number):
            unlinked_numbers[number].append((index,h))
    for v in vouchers:
        lines = v.lines
        # Some imported invoices have no cloud voucher ID. Explicit invoice
        # numbers in a balanced voucher can still establish a subject reference.
        try:
            balanced = sum((money(l.get('debit')) for l in lines), Decimal(0)) == sum(
                (money(l.get('credit')) for l in lines), Decimal(0))
            if balanced:
                for line in lines:
                    code = str(line.get('subject_code') or '')
                    if not code.startswith(('5601','5602','5603','1405','1403','1601','5001','5051')):
                        continue
                    numbers = set(re.findall(r'(?<![0-9])[0-9]{8,32}(?![0-9])', str(line.get('memo') or '')))
                    if not numbers or any(len(unlinked_numbers.get(n, [])) != 1 for n in numbers):
                        continue
                    members = [unlinked_numbers[n][0] for n in numbers]
                    directions = {h.get('_direction') for _,h in members}
                    if len(directions) != 1:
                        continue
                    direction = next(iter(directions))
                    if direction == 'output' and not code.startswith(('5001','5051')):
                        continue
                    if direction == 'input' and code.startswith(('5001','5051')):
                        continue
                    net = sum((money(h.get('合计金额')) for _,h in members), Decimal(0))
                    total = sum((money(h.get('价税合计')) for _,h in members), Decimal(0))
                    side, other = ('debit','credit') if direction == 'input' else ('credit','debit')
                    value = money(line.get(side))
                    if net <= 0 or value <= 0 or money(line.get(other)) or value not in (net,total):
                        continue
                    evidence = {'voucher_no':v.voucher_no,'period':v.period_ym,'voucher_id':v.id,
                        'status':'凭证摘要票号及金额一致','count':len(members),
                        'subject_code':code,'subject_name':line.get('subject_name'),
                        'net':str(net),'tax':str(total-net),'gross':str(total)}
                    for index,_ in members:
                        proposals[index].append(evidence)
        except (InvalidOperation, ValueError):
            pass
        source = getattr(v, 'source_header', None) or {}
        key = (str(source.get('期间ID') or ''), str(source.get('凭证ID') or ''))
        linked_rows = linked.get(key, [])
        # In a combined voucher, individual operating lines may explicitly name
        # several invoice numbers. Validate each line against the complete set.
        directions = {h.get('_direction') for _,h in linked_rows}
        direction = next(iter(directions)) if len(directions) == 1 else None
        if len(linked_rows) > 1 and direction in ('input','output') and all(
                h.get('发票状态') == '正常' for _,h in linked_rows):
            by_number = {str(h.get('发票号码') or ''):(i,h) for i,h in linked_rows}
            try:
                gross = sum((money(h.get('价税合计')) for _,h in linked_rows), Decimal(0))
                debit = sum((money(l.get('debit')) for l in lines), Decimal(0))
                credit = sum((money(l.get('credit')) for l in lines), Decimal(0))
                if len(by_number) == len(linked_rows) and gross > 0 and debit == credit == gross:
                    for line in lines:
                        code = str(line.get('subject_code') or '')
                        prefixes = ('5601','5602','5603','1405','1403','1601') if direction == 'input' else ('5001','5051')
                        if not code.startswith(prefixes):
                            continue
                        numbers = set(re.findall(r'(?<![0-9])[0-9]{8,32}(?![0-9])', str(line.get('memo') or '')))
                        if not numbers or not numbers <= by_number.keys():
                            continue
                        members = [by_number[n] for n in numbers]
                        net = sum((money(h.get('合计金额')) for _,h in members), Decimal(0))
                        total = sum((money(h.get('价税合计')) for _,h in members), Decimal(0))
                        side, other = ('debit','credit') if direction == 'input' else ('credit','debit')
                        value = money(line.get(side))
                        if money(line.get(other)) or not value:
                            continue
                        if net <= 0 or value <= 0 or value not in (net,total):
                            # Cloud summaries can truncate a list of invoice numbers.
                            # An explicit number still identifies its subject when the
                            # complete linked voucher balances to the entire batch.
                            for index, h in members:
                                n, t, g = (money(h.get(k)) for k in ('合计金额','合计税额','价税合计'))
                                if n and n*t >= 0 and n+t == g and n*value > 0:
                                    proposals[index].append({'voucher_no':v.voucher_no,'period':v.period_ym,
                                        'voucher_id':v.id,'status':'关联凭证摘要含票号，批次合计一致',
                                        'count':1,'subject_code':code,'subject_name':line.get('subject_name'),
                                        'net':str(n),'tax':str(t),'gross':str(g)})
                            continue
                        evidence = {'voucher_no':v.voucher_no,'period':v.period_ym,'voucher_id':v.id,
                            'status':'凭证摘要票号及金额一致','count':len(members),
                            'subject_code':code,'subject_name':line.get('subject_name'),
                            'net':str(net),'tax':str(total-net),'gross':str(total)}
                        for index,_ in members:
                            proposals[index].append(evidence)
            except (InvalidOperation, ValueError):
                pass
        if len(linked_rows) > 1 and direction in ('input','output') and all(
                h.get('发票状态') == '正常' for _,h in linked_rows):
            prefixes = ('5601','5602','5603','1405','1403','1411','1601','5401','5402') if direction == 'input' else ('5001','5051')
            operating = [l for l in lines if str(l.get('subject_code') or '').startswith(prefixes)]
            tax_lines = [l for l in lines if str(l.get('subject_code') or '').startswith('2221')]
            control_codes = ('2202','2241','1001','1002') if direction == 'input' else ('1122','2202','2203','1001','1002')
            controls = [l for l in lines if str(l.get('subject_code') or '').startswith(control_codes)]
            codes = {l.get('subject_code') for l in operating}
            side, other = ('debit','credit') if direction == 'input' else ('credit','debit')
            try:
                totals = [tuple(money(h.get(k)) for k in ('合计金额','合计税额','价税合计')) for _,h in linked_rows]
                net,tax,gross = (sum((r[n] for r in totals), Decimal(0)) for n in range(3))
                operating_total = sum((money(l.get(side)) for l in operating), Decimal(0))
                inclusive_expense = (direction == 'input' and not tax_lines and len(codes) == 1
                    and str(next(iter(codes)) or '').startswith(('5601','5602','5603'))
                    and operating_total == gross)
                booked_tax = sum((money(l.get(side)) for l in tax_lines), Decimal(0))
                partly_inclusive = (direction == 'input' and len(codes) == 1
                    and str(next(iter(codes)) or '').startswith(('5601','5602','5603'))
                    and 0 <= booked_tax <= tax and operating_total + booked_tax == gross)
                valid = (len(codes) == 1 and len(operating)+len(tax_lines)+len(controls) == len(lines)
                    and bool(controls) and gross > 0
                    and all(n != 0 and n*t >= 0 and n+t == g for n,t,g in totals)
                    and not any(money(l.get(other)) for l in operating+tax_lines)
                    and not any(money(l.get(side)) for l in controls)
                    and ((operating_total == net and booked_tax == tax) or partly_inclusive)
                    and sum((money(l.get(other)) for l in controls), Decimal(0)) == gross)
                # A linked voucher can contain several expense subjects. Only
                # propose a split when each debit has a unique invoice subset.
                split_inclusive = direction == 'input' and not tax_lines and operating_total == gross
                split_valid = (len(codes) > 1 and len(operating) == len(codes)
                    and len(operating)+len(tax_lines)+len(controls) == len(lines)
                    and bool(controls) and all(n > 0 and t >= 0 and n+t == g for n,t,g in totals)
                    and not any(money(l.get(other)) for l in operating+tax_lines)
                    and not any(money(l.get(side)) for l in controls)
                    and ((operating_total == net
                          and sum((money(l.get(side)) for l in tax_lines), Decimal(0)) == tax)
                         or split_inclusive)
                    and sum((money(l.get(other)) for l in controls), Decimal(0)) == gross)
                if split_valid:
                    values = [g if split_inclusive else n for n,_,g in totals]
                    targets = [money(l.get(side)) for l in operating]
                    if all(x*100 == (x*100).to_integral_value() for x in values+targets):
                        groups = unique_amount_partition([int(x*100) for x in values],
                                                         [int(x*100) for x in targets])
                        if groups:
                            for line, group in zip(operating, groups):
                                n,t,g = (sum((totals[i][j] for i in group), Decimal(0)) for j in range(3))
                                evidence = {'voucher_no':v.voucher_no,'period':v.period_ym,'voucher_id':v.id,
                                    'status':'关联凭证金额唯一拆分推断，待复核','count':len(group),
                                    'subject_code':line.get('subject_code'),'subject_name':line.get('subject_name'),
                                    'net':str(n),'tax':str(t),'gross':str(g)}
                                for i in group:
                                    proposals[linked_rows[i][0]].append(evidence)
                if valid:
                    evidence = {'voucher_no':v.voucher_no,'period':v.period_ym,'voucher_id':v.id,
                        'status':('云端凭证含税费用汇总一致' if inclusive_expense else
                                  '云端费用含部分税额，凭证合计一致' if partly_inclusive and booked_tax != tax else
                                  '云端凭证关联及汇总金额与税额一致'),'count':len(linked_rows),
                        'subject_code':operating[0].get('subject_code'),
                        'subject_name':operating[0].get('subject_name'),
                        'net':str(net),'tax':str(tax),'gross':str(gross)}
                    for index,_ in linked_rows:
                        proposals[index].append(evidence)
            except (InvalidOperation, ValueError):
                pass
        memos = {str(l.get('memo') or '').strip() for l in lines}
        if len(memos) != 1:
            continue
        memo = next(iter(memos))
        inventory_batch = memo == '采购商品'
        if not inventory_batch and (not memo.startswith('付') or len(memo) < 4):
            continue
        token = memo[1:] if not inventory_batch else ''
        operating, tax_lines, controls = [], [], []
        for line in lines:
            code = str(line.get('subject_code') or '')
            if code.startswith(('5601','5602','5603','1405','1403')):
                operating.append(line)
            elif code.startswith('2221'):
                tax_lines.append(line)
            elif code.startswith(('2202','2241','1002')):
                controls.append(line)
            else:
                break
        else:
            if len(operating) != 1 or not controls:
                continue
            try:
                if any(money(l.get('credit')) for l in operating + tax_lines):
                    continue
                if any(money(l.get('debit')) for l in controls):
                    continue
                net = money(operating[0].get('debit'))
                if inventory_batch and not str(operating[0].get('subject_code') or '').startswith('1405'):
                    continue
                tax = sum((money(l.get('debit')) for l in tax_lines), Decimal(0))
                gross = sum((money(l.get('credit')) for l in controls), Decimal(0))
                if net <= 0 or tax < 0 or net + tax != gross:
                    continue
                if inventory_batch:
                    goods = ('软饮料','罐头','咖啡','食品','糖果','果类加工品','糖果类食品')
                    members = [row for row in eligible.get(v.period_ym, []) if all(
                        any(str(name).startswith('*'+category+'*') for category in goods) for name in row[1])]
                else:
                    terms = (token, *ITEM_ALIASES.get(token, ()))
                    members = [row for row in eligible.get(v.period_ym, [])
                               if all(any(str(name).split('*')[-1].strip().endswith(term) for term in terms)
                                      for name in row[1])]
                if len(members) < 2 or tuple(sum((r[n] for r in members), Decimal(0)) for n in (2,3,4)) != (net,tax,gross):
                    continue
            except (InvalidOperation, ValueError):
                continue
            evidence = {'voucher_no':v.voucher_no,'period':v.period_ym,'voucher_id':v.id,
                        'status':'汇总金额与税额一致','count':len(members),
                        'subject_code':operating[0].get('subject_code'),
                        'subject_name':operating[0].get('subject_name'),
                        'net':str(net),'tax':str(tax),'gross':str(gross)}
            for row in members:
                proposals[row[0]].append(evidence)
    # A document appearing in multiple candidate batches remains unresolved.
    result = {}
    for index, rows in proposals.items():
        if len({(r['voucher_id'], r['subject_code']) for r in rows}) != 1:
            continue
        explicit = [r for r in rows if r['status'] in ('凭证摘要票号及金额一致','关联凭证摘要含票号，批次合计一致')]
        if len(explicit) == 1:
            result[index] = explicit[0]
        elif len(rows) == 1:
            result[index] = rows[0]
    return result
