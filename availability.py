"""单仓 BOM 齐套分析与单批选择。"""
from datetime import date
from decimal import Decimal, InvalidOperation


import numpy as np
import pandas as pd


KEY = ["case_id", "item", "warehouse"]
ZERO = Decimal("0")


def quantity(value):
    # 使用十进制数，避免 0.1 + 0.7 与 0.8 比较时产生误判。
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"无法识别的数量 {value!r}") from exc
    if not number.is_finite() or number < 0:
        raise ValueError(f"数量必须是有限的非负数，收到 {value!r}")
    return number


def aggregate_stock(stock):
    """同批分散在不同库位的库存先求和。无批号库存仍计入总量。"""
    stock = stock.copy()
    stock["batch"] = stock["batch"].astype("string").str.strip().replace("", pd.NA)
    stock["qty"] = stock["qty"].map(quantity)
    return (stock.groupby(KEY + ["batch"], dropna=False, as_index=False)
            .agg(batch_qty=("qty", "sum")))


def recommend_batch(result, named):
    """严格模式下选足量的最小批次，同量时按批号升序。"""
    needs = result.loc[result["strict"].eq(1), KEY + ["required"]]
    candidates = named.merge(needs, on=KEY, validate="many_to_one")
    enough = candidates[candidates["batch_qty"] >= candidates["required"]]
    best = (enough.sort_values(["batch_qty", "batch"])
            .drop_duplicates(KEY)[KEY + ["batch"]]
            .rename(columns={"batch": "recommended_batch"}))
    return result.merge(best, on=KEY, how="left", validate="one_to_one")


def analyze(cases, stock):

    result = cases[["case_id", "item", "unit", "warehouse", "required", "strict"]].copy()
    if not result["case_id"].is_unique or not result["strict"].isin([0, 1]).all():
        raise ValueError("场景编号必须唯一，strict 必须为 0 或 1")
    result["required"] = result["required"].map(quantity)
    if (result["required"] <= 0).any():
        raise ValueError("生产需求必须大于零")

    batches = aggregate_stock(stock)
    named = batches[batches["batch"].notna()]
    summary = batches.groupby(KEY).agg(total_stock=("batch_qty", "sum"))
    summary["max_batch_stock"] = named.groupby(KEY)["batch_qty"].max()
    result = result.join(summary, on=KEY, validate="one_to_one")
    for col in ["total_stock", "max_batch_stock"]:
        result[col] = result[col].astype(object).fillna(ZERO)

    # 严格模式只承认有明确批号的库存，普通模式允许混批。
    total = result["total_stock"]
    required = result["required"]
    result["available"] = np.where(result["strict"].eq(1), result["max_batch_stock"], total)
    result["feasible"] = (result["available"] >= required).astype(int)
    result["gap"] = (required - result["available"]).clip(lower=ZERO)
    missing = batches.loc[batches["batch"].isna() & (batches["batch_qty"] > 0), KEY]
    unknown = pd.MultiIndex.from_frame(result[KEY]).isin(pd.MultiIndex.from_frame(missing))
    result["reason"] = np.select(
        [result["feasible"].eq(1), total.eq(0), total < required, unknown],
        ["库存充足", "无库存", "库存总量不足", "批号缺失，需核实"],
        default="单批次库存不足",
    )
    return recommend_batch(result, named).sort_values("case_id").reset_index(drop=True)


def evaluate(bom, stock, count, warehouse, selected=None, as_of=None):
    count = quantity(count)
    if count <= 0 or count != int(count):
        raise ValueError("生产数量须为正整数")
    as_of = as_of or date.today()
    bom = bom.copy()
    if bom.empty or not warehouse.strip():
        raise ValueError("请提供 BOM 和仓库")
    if bom.item_code.str.strip().eq("").any() or bom.stock_uom.str.strip().eq("").any():
        raise ValueError("物料和单位不能为空")
    if bom.groupby("item_code").stock_uom.nunique().gt(1).any():
        raise ValueError("同一物料必须统一计量单位")
    bom["qty_per_unit"] = bom.qty_per_unit.map(quantity)
    if (bom.qty_per_unit <= 0).any():
        raise ValueError("单位用量必须为正数")
    if selected is None:
        selected = set(bom.loc[bom.strict.astype(str).eq("1"), "item_code"])
    if set(selected) - set(bom.item_code):
        raise ValueError("严格物料不在 BOM 中")
    needs = (bom.groupby(["item_code","stock_uom"], sort=False, as_index=False)
             .qty_per_unit.sum().rename(columns={"item_code":"item","stock_uom":"unit"}))
    needs["required"] = needs.qty_per_unit * count
    needs["strict"] = needs.item.isin(selected).astype(int)
    needs["case_id"] = range(1,len(needs)+1)
    needs["warehouse"] = warehouse

    # 先限定仓库和物料，过期日当天仍有效。
    stock = stock[(stock.warehouse == warehouse) & stock.item_code.isin(needs.item)].copy()
    if "expiry_date" in stock:
        valid = stock.expiry_date.map(lambda x: not x or date.fromisoformat(x) >= as_of)
        stock = stock.loc[valid.astype(bool)]
    stock = stock.rename(columns={"item_code":"item","balance_qty":"qty","batch_no":"batch"})
    stock = stock.merge(needs[["item","case_id"]],on="item",validate="many_to_one")
    result = analyze(needs,stock).merge(needs[["case_id","qty_per_unit"]],on="case_id")
    result["max_units"] = [int(a//b) for a,b in zip(result.available,result.qty_per_unit)]
    result["order_feasible"] = bool(result.feasible.all())
    result["order_limit"] = int(result.max_units.min())
    result["planned"] = int(count)
    detail = aggregate_stock(stock).merge(needs[["case_id","required","strict"]],on="case_id")
    detail["usable_alone"] = (detail.batch_qty >= detail.required) & (
        detail.batch.notna() | detail.strict.eq(0))
    return result.drop(columns="case_id"), detail.drop(columns="case_id")
