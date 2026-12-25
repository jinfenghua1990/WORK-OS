from types import SimpleNamespace

from app.modules.ledger.historical_group_matching import grouped_invoice_matches


def header(number, net, tax):
    from decimal import Decimal
    return {'发票号码':number,'发票状态':'正常','_direction':'input','vid':0,
            '开票日期':'2023-09-02','_line_names':['*经营租赁*通行费'],
            '合计金额':net,'合计税额':tax,'价税合计':str(Decimal(net)+Decimal(tax))}


def voucher():
    return SimpleNamespace(id=1,voucher_no='记-5',period_ym='2023-09',lines=[
        {'memo':'付通行费','subject_code':'5602006','subject_name':'管理费用-差旅费','debit':'30','credit':'0'},
        {'memo':'付通行费','subject_code':'222100101','debit':'1','credit':'0'},
        {'memo':'付通行费','subject_code':'2241001','debit':'0','credit':'31'}])


def test_batch_matches_exact_totals_without_individual_posting():
    rows = [header('1','10','0.4'),header('2','20','0.6')]
    found = grouped_invoice_matches(rows,[voucher()])
    assert set(found) == {0,1}
    assert found[0]['subject_code'] == '5602006' and found[0]['count'] == 2


def test_batch_rejects_difference_and_ambiguous_vouchers():
    rows = [header('1','10','0.4'),header('2','20','0.5')]
    assert not grouped_invoice_matches(rows,[voucher()])
    rows[1]['合计税额'] = '0.6'
    rows[1]['价税合计'] = '20.6'
    assert not grouped_invoice_matches(rows,[voucher(),voucher()])


def test_batch_excludes_linked_and_mixed_items():
    rows = [header('1','10','0.4'),header('2','20','0.6')]
    rows[1]['vid'] = 5
    assert not grouped_invoice_matches(rows,[voucher()])
    rows[1]['vid'] = 0
    rows[1]['_line_names'].append('*其他*咖啡')
    assert not grouped_invoice_matches(rows,[voucher()])


def test_explicit_invoice_numbers_in_combined_voucher():
    a,b = header('12345678','10','0'),header('12345679','20','0')
    for h in (a,b):
        h.update(pid=8,vid=9)
    v = SimpleNamespace(id=1,voucher_no='记-1',period_ym='2023-09',
        source_header={'期间ID':'8','凭证ID':'9'},lines=[
        {'memo':'办公费_12345678','subject_code':'5602004','subject_name':'办公费','debit':'10','credit':'0'},
        {'memo':'差旅费_12345679','subject_code':'5602006','subject_name':'差旅费','debit':'20','credit':'0'},
        {'memo':'付款','subject_code':'1001','debit':'0','credit':'30'}])
    rows = grouped_invoice_matches([a,b],[v])
    assert rows[0]['subject_code'] == '5602004'
    assert rows[1]['subject_code'] == '5602006'
    assert rows[0]['status'] == '凭证摘要票号及金额一致'


def test_unlinked_invoice_can_match_explicit_balanced_voucher():
    h = header('12345678','10','0')
    v = SimpleNamespace(id=1,voucher_no='记-1',period_ym='2023-09',lines=[
        {'memo':'办公费_12345678','subject_code':'5602004','subject_name':'办公费','debit':'10','credit':'0'},
        {'memo':'付款','subject_code':'1001','debit':'0','credit':'10'}])
    assert grouped_invoice_matches([h],[v])[0]['subject_code'] == '5602004'
    v.lines[1]['credit'] = '9'
    assert not grouped_invoice_matches([h],[v])


def test_output_invoice_matches_revenue_credit():
    h = header('12345678','100','13')
    h['_direction'] = 'output'
    v = SimpleNamespace(id=1,voucher_no='记-2',period_ym='2023-09',lines=[
        {'memo':'销售_12345678','subject_code':'5001','subject_name':'主营业务收入','debit':'0','credit':'100'},
        {'memo':'销项税','subject_code':'222100105','debit':'0','credit':'13'},
        {'memo':'收款','subject_code':'1122','debit':'113','credit':'0'}])
    assert grouped_invoice_matches([h],[v])[0]['subject_code'] == '5001'


def test_inventory_batch_requires_goods_and_exact_totals():
    a,b = header('12345678','10','1'),header('12345679','20','2')
    a['_line_names'] = ['*软饮料*咖啡']
    b['_line_names'] = ['*罐头*水果']
    v = SimpleNamespace(id=1,voucher_no='记-7',period_ym='2023-09',lines=[
        {'memo':'采购商品','subject_code':'1405','subject_name':'库存商品','debit':'30','credit':'0'},
        {'memo':'采购商品','subject_code':'2221','debit':'3','credit':'0'},
        {'memo':'采购商品','subject_code':'2202','debit':'0','credit':'33'}])
    assert grouped_invoice_matches([a,b],[v])[0]['subject_code'] == '1405'
    b['_line_names'] = ['*餐饮服务*餐费']
    assert not grouped_invoice_matches([a,b],[v])


def test_linked_expense_can_include_invoice_tax_in_expense():
    a,b = header('12345678','10','1'),header('12345679','20','2')
    for h in (a,b):
        h.update(pid=8,vid=9)
    v = SimpleNamespace(id=1,voucher_no='记-1',period_ym='2023-09',
        source_header={'期间ID':'8','凭证ID':'9'},lines=[
        {'memo':'交通费','subject_code':'5602018','subject_name':'管理费用-交通费','debit':'33','credit':'0'},
        {'memo':'交通费','subject_code':'2241001','debit':'0','credit':'33'}])
    found = grouped_invoice_matches([a,b],[v])
    assert found[0]['status'] == '云端凭证含税费用汇总一致'
    assert found[1]['subject_code'] == '5602018'
    v.lines[0]['debit'] = '32'
    assert not grouped_invoice_matches([a,b],[v])


def test_unique_partition_rejects_ambiguous_amounts():
    from app.modules.ledger.historical_group_matching import unique_amount_partition
    assert unique_amount_partition([10, 20, 40], [30, 40]) == [{0, 1}, {2}]
    assert unique_amount_partition([10, 10, 20], [10, 30]) is None


def test_linked_multi_subject_split_is_explicitly_inferred():
    a,b = header('12345678','10','1'),header('12345679','20','2')
    for h in (a,b):
        h.update(pid=8,vid=9)
    v = SimpleNamespace(id=1,voucher_no='记-1',period_ym='2023-09',
        source_header={'期间ID':'8','凭证ID':'9'},lines=[
        {'subject_code':'5602004','subject_name':'办公费','debit':'10','credit':'0'},
        {'subject_code':'5602006','subject_name':'差旅费','debit':'20','credit':'0'},
        {'subject_code':'2221001','debit':'3','credit':'0'},
        {'subject_code':'2241001','debit':'0','credit':'33'}])
    result = grouped_invoice_matches([a,b],[v])
    assert result[0]['subject_code'] == '5602004'
    assert result[1]['subject_code'] == '5602006'
    assert '推断' in result[0]['status']


def test_linked_expense_batch_with_signed_credit_note():
    a,b = header('12345678','100','6'),header('12345679','-10','-0.6')
    for h in (a,b):
        h.update(pid=8,vid=9)
    v = SimpleNamespace(id=1,voucher_no='记-1',period_ym='2023-09',
        source_header={'期间ID':'8','凭证ID':'9'},lines=[
        {'subject_code':'5602004','subject_name':'办公费','debit':'95.4','credit':'0'},
        {'subject_code':'2241001','debit':'0','credit':'95.4'}])
    assert grouped_invoice_matches([a,b],[v])[1]['subject_code'] == '5602004'


def test_linked_voucher_truncated_memo_uses_only_explicit_numbers():
    a,b,c = header('12345678','10','0'),header('12345679','20','0'),header('12345680','30','0')
    for h in (a,b,c):
        h.update(pid=8,vid=9)
    v = SimpleNamespace(id=1,voucher_no='记-1',period_ym='2023-09',
        source_header={'期间ID':'8','凭证ID':'9'},lines=[
        {'memo':'办公费_12345678','subject_code':'5602004','subject_name':'办公费','debit':'30','credit':'0'},
        {'memo':'差旅费_12345680','subject_code':'5602006','subject_name':'差旅费','debit':'30','credit':'0'},
        {'subject_code':'2241001','debit':'0','credit':'60'}])
    found = grouped_invoice_matches([a,b,c],[v])
    assert found[0]['subject_code'] == '5602004'
    assert found[2]['subject_code'] == '5602006'
    assert 1 not in found


def test_linked_output_batch_uses_advance_receipts_control():
    a,b = header('12345678','100','13'),header('12345679','200','26')
    for h in (a,b):
        h.update(pid=8,vid=9,_direction='output')
    v = SimpleNamespace(id=1,voucher_no='记-1',period_ym='2023-09',
        source_header={'期间ID':'8','凭证ID':'9'},lines=[
        {'subject_code':'5001','subject_name':'主营业务收入','debit':'0','credit':'300'},
        {'subject_code':'222100105','debit':'0','credit':'39'},
        {'subject_code':'2203','debit':'339','credit':'0'}])
    found = grouped_invoice_matches([a,b],[v])
    assert found[0]['subject_code'] == '5001'
    assert found[1]['subject_code'] == '5001'


def test_linked_expense_with_partially_booked_tax():
    a,b = header('12345678','100','13'),header('12345679','100','13')
    for h in (a,b):
        h.update(pid=8,vid=9)
    v = SimpleNamespace(id=1,voucher_no='记-1',period_ym='2023-09',
        source_header={'期间ID':'8','凭证ID':'9'},lines=[
        {'subject_code':'5602006','subject_name':'差旅费','debit':'216','credit':'0'},
        {'subject_code':'222100101','debit':'10','credit':'0'},
        {'subject_code':'2241001','debit':'0','credit':'226'}])
    found = grouped_invoice_matches([a,b],[v])
    assert found[0]['subject_code'] == '5602006'
    assert '部分税额' in found[0]['status']
    v.lines[1]['debit'] = '30'
    v.lines[0]['debit'] = '196'
    assert not grouped_invoice_matches([a,b],[v])
