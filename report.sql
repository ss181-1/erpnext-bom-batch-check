WITH needs AS (
    SELECT bi.item_code, i.item_name, i.stock_uom, SUM(bi.stock_qty) AS input_qty,
           b.quantity AS output_qty,
           SUM(bi.stock_qty) * CAST(%(qty_to_make)s AS DECIMAL(20,6)) / b.quantity AS needed,
           CASE WHEN %(mode)s = 'On' AND (
             (bi.item_code='LAB49560-CLAY' AND %(critical)s IN ('Clay','Clay + TiO2'))
             OR (bi.item_code='LAB49560-TIO2' AND %(critical)s IN ('TiO2','Clay + TiO2'))
           ) THEN 1 ELSE 0 END AS strict_mode
    FROM `tabBOM` b
    JOIN `tabBOM Item` bi ON bi.parent=b.name AND bi.parenttype='BOM'
    JOIN `tabItem` i ON i.name=bi.item_code
    WHERE b.name=%(bom)s AND b.name='BOM-LAB49560-WHITE-001' AND b.docstatus=1
      AND b.company='Demo Paint' AND b.quantity>0 AND %(qty_to_make)s>0
      AND %(warehouse)s IN ('LAB49560 - HXTL','PASS49560 - HXTL')
      AND %(mode)s IN ('On','Off') AND %(critical)s IN ('Clay','TiO2','Clay + TiO2')
    GROUP BY bi.item_code,i.item_name,i.stock_uom,b.quantity
), balances AS (
    SELECT s.item_code, e.batch_no, SUM(e.qty) AS qty
    FROM `tabStock Ledger Entry` s
    JOIN `tabSerial and Batch Entry` e ON e.parent=s.serial_and_batch_bundle
    JOIN `tabBatch` ba ON ba.name=e.batch_no AND ba.item=s.item_code
    JOIN needs n ON n.item_code=s.item_code
    WHERE s.warehouse=%(warehouse)s AND s.company='Demo Paint'
      AND s.docstatus=1 AND s.is_cancelled=0 AND e.is_cancelled=0
      AND ba.disabled=0 AND (ba.expiry_date IS NULL OR ba.expiry_date>=CURRENT_DATE)
    GROUP BY s.item_code,e.batch_no HAVING SUM(e.qty)>0
), summary AS (
    SELECT n.item_code, MAX(a.qty) AS biggest,
           SUBSTRING_INDEX(GROUP_CONCAT(CASE WHEN a.qty>=n.needed THEN a.batch_no END
             ORDER BY a.qty,a.batch_no SEPARATOR '|'),'|',1) AS pick,
           GROUP_CONCAT(CONCAT(a.batch_no,': ',TRIM(TRAILING '.' FROM TRIM(TRAILING '0' FROM CAST(CAST(a.qty AS DECIMAL(20,6)) AS CHAR))),
             IF(a.qty>=n.needed,' OK',' NO')) ORDER BY a.batch_no SEPARATOR ' / ') AS details
    FROM needs n JOIN balances a ON n.item_code=a.item_code GROUP BY n.item_code
), plan AS (
    SELECT n.*, COALESCE(b.actual_qty,0) AS total_qty,
           IF(n.strict_mode,COALESCE(a.biggest,0),COALESCE(b.actual_qty,0)) AS usable,
           a.pick,a.details
    FROM needs n LEFT JOIN summary a ON a.item_code=n.item_code
    LEFT JOIN `tabBin` b ON b.item_code=n.item_code AND b.warehouse=%(warehouse)s
)
SELECT item_name,stock_uom,IF(strict_mode,'Single','Total'),needed,total_qty,
       usable,GREATEST(needed-usable,0),IF(usable>=needed,'OK','SHORT'),
       IF(strict_mode,COALESCE(pick,'-'),'-'),FLOOR(usable*output_qty/input_qty),
       MIN(FLOOR(usable*output_qty/input_qty)) OVER (),
       IF(strict_mode,COALESCE(details,'No valid batch'),'-')
FROM plan ORDER BY item_code
