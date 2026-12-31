"""Offline check of real ERPNext query results against the existing Pandas implementation."""
from pathlib import Path
import json
from decimal import Decimal as D
import pandas as pd

from availability import evaluate

root = Path(__file__).resolve().parent
if not __debug__:
    raise RuntimeError("Run without -O to enable validation.")

data = json.loads((root/'results.json').read_text(encoding='utf8'),parse_float=D)
bom = pd.DataFrame(data['ingredients'])
bom['qty_per_unit'] = bom.stock_qty / data['output']
names = dict(zip(bom.item_code,bom.item_name))
codes = {'Clay':'LAB49560-CLAY','TiO2':'LAB49560-TIO2'}
out = []
seen = set()
for case in data['cases']:
    f = case['filters']
    w = f['warehouse']
    seen.add((w,f['mode'],f['critical'],f['qty_to_make']))
    source = data['warehouses'][w]
    total = {r['item']:D(r['available_qty'].replace(',','')) for r in source['original'] if r.get('available_qty')}
    stock = list(source['batches'])
    for item,qty in total.items():
        if item in codes.values():
            assert sum(r['balance_qty'] for r in stock if r['item_code']==item)==qty
        else:
            stock.append(dict(item_code=item,batch_no='',warehouse=w,balance_qty=qty))
    strict = {codes[k] for k in f['critical'].split(' + ')} if f['mode']=='On' else set()
    expected,_ = evaluate(bom,pd.DataFrame(stock, dtype=object).fillna(''),f['qty_to_make'],w,strict)
    rows = {r['material']:r for r in case['rows']}
    assert len(expected)==len(rows)==len(case['rows'])==3
    for e in expected.itertuples():
        row = rows[names[e.item]]
        check = dict(unit=e.unit,rule='Single' if e.strict else 'Total',required_qty=e.required,
                     total_qty=total[e.item],available=e.available,gap=e.gap,
                     decision='OK' if e.feasible else 'SHORT',max_l=e.max_units,limit_l=e.order_limit,
                     pick='-' if pd.isna(e.recommended_batch) else e.recommended_batch)
        for key,value in check.items():
            assert row[key]==value,(f,e.item,key,row[key],value)
        out.append({**f,**row,'verified':True})
expected_cases = {
    (warehouse, mode, critical, qty)
    for warehouse in data["warehouses"]
    for mode, critical in [
        ("Off", "Clay + TiO2"),
        ("On", "Clay"),
        ("On", "TiO2"),
        ("On", "Clay + TiO2"),
    ]
    for qty in [666, 667, 1000, 1200, 1222, 1223, 2501]
}
assert seen == expected_cases and len(data["cases"]) == 56
pd.DataFrame(out).to_csv(root/'checked.csv',encoding='utf-8-sig',index=False)
print('PASS:',len(seen),'cases,',len(out),'rows, 10 fields per row')
