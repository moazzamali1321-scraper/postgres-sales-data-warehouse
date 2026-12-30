"""Independent reference calculations for the Phase 10 reports (test-only, no database).

Everything here is computed from the RAW source CSV with pandas (reading) and
exact ``Decimal`` arithmetic (calculating), never from the warehouse, so the
SQL reports are checked against a second, unrelated implementation.

Conventions mirrored from the warehouse (and nothing else):
* values are trimmed; postal codes are left-padded to 5 digits (DQ-02);
* gross sales per line = ROUND(sales / (1 - discount), 4), discount amount =
  ROUND(sales / (1 - discount) - sales, 4), cost = sales - profit (the generated
  columns of fact_sales);
* products are identified by (product_id, product_name) (DQ-04); cities by
  (state, city);
* ROUND(x, n) is half away from zero, which is Decimal ROUND_HALF_UP.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from functools import cached_property
from pathlib import Path

import pandas as pd

from src.etl.source_spec import SOURCE_ENCODING

ZERO = Decimal(0)


def rnd(value: Decimal | None, places: int = 2) -> Decimal | None:
    if value is None:
        return None
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def ratio_pct(numerator: Decimal, denominator: Decimal, places: int = 2) -> Decimal | None:
    return None if denominator == 0 else rnd(100 * Decimal(numerator) / Decimal(denominator), places)


def ratio(numerator: Decimal, denominator: Decimal, places: int = 2) -> Decimal | None:
    return None if denominator == 0 else rnd(Decimal(numerator) / Decimal(denominator), places)


def growth_pct(current: Decimal, previous: Decimal | None) -> Decimal | None:
    if previous is None or previous == 0:
        return None
    return rnd(100 * (Decimal(current) / Decimal(previous) - 1))


def ranks(values: dict, *, descending: bool = True, dense: bool = False) -> dict:
    """SQL RANK() / DENSE_RANK() of each key's value (ties share a rank)."""
    ordered = sorted(set(values.values()), reverse=descending)
    if dense:
        position = {v: i + 1 for i, v in enumerate(ordered)}
        return {k: position[v] for k, v in values.items()}
    result = {}
    for key, value in values.items():
        better = sum(1 for other in values.values() if (other > value if descending else other < value))
        result[key] = better + 1
    return result


def percent_rank_score(values: dict, *, descending: bool) -> dict:
    """LEAST(5, 1 + FLOOR(5 * PERCENT_RANK() OVER (ORDER BY v [DESC]))) with exact fractions."""
    n = len(values)
    rank = ranks(values, descending=descending)
    out = {}
    for key in values:
        pr = Fraction(0) if n == 1 else Fraction(rank[key] - 1, n - 1)
        out[key] = min(5, 1 + (5 * pr.numerator) // pr.denominator)
    return out


def band_of(rate: Decimal) -> int:
    if rate == 0:
        return 1
    if rate <= Decimal("0.20"):
        return 2
    if rate <= Decimal("0.40"):
        return 3
    return 4


@dataclass(frozen=True)
class Line:
    row_id: int
    order_id: str
    order_date: date
    ship_date: date
    ship_mode: str
    customer_id: str
    customer_name: str
    segment: str
    region: str
    state: str
    city: str
    product: tuple[str, str]  # (product_id, product_name)
    category: str
    sub_category: str
    sales: Decimal
    quantity: int
    discount: Decimal
    profit: Decimal

    @property
    def gross(self) -> Decimal:
        return rnd(self.sales / (1 - self.discount), 4)

    @property
    def discount_amount(self) -> Decimal:
        return rnd(self.sales / (1 - self.discount) - self.sales, 4)

    @property
    def cost(self) -> Decimal:
        return self.sales - self.profit


def _mdy(text: str) -> date:
    month, day, year = (int(part) for part in text.split("/"))
    return date(year, month, day)


def read_lines(path: Path) -> list[Line]:
    frame = pd.read_csv(path, encoding=SOURCE_ENCODING, dtype=str, keep_default_na=False)
    frame = frame.apply(lambda column: column.str.strip())
    lines = []
    for r in frame.itertuples(index=False, name=None):
        (row_id, order_id, order_date, ship_date, ship_mode, customer_id, customer_name, segment, _country, city,
         state, _postal, region, product_id, category, sub_category, product_name, sales, quantity, discount,
         profit) = r
        lines.append(Line(int(row_id), order_id, _mdy(order_date), _mdy(ship_date), ship_mode, customer_id,
                          customer_name, segment, region, state, city, (product_id, product_name), category,
                          sub_category, Decimal(sales), int(quantity), Decimal(discount), Decimal(profit)))
    return lines


def _sum(values) -> Decimal:
    return sum(values, ZERO)


class Oracle:
    """Reference results for the full raw file (optionally an order-date range)."""

    def __init__(self, lines: list[Line], date_from: date | None = None, date_to: date | None = None):
        self.lines = [ln for ln in lines
                      if (date_from is None or ln.order_date >= date_from)
                      and (date_to is None or ln.order_date <= date_to)]

    # -- headline -----------------------------------------------------------------
    @cached_property
    def scorecard(self) -> dict:
        ls = self.lines
        revenue, profit = _sum(x.sales for x in ls), _sum(x.profit for x in ls)
        gross, discount = _sum(x.gross for x in ls), _sum(x.discount_amount for x in ls)
        orders = len({x.order_id for x in ls})
        return {
            "order_lines": len(ls), "orders": orders, "units": sum(x.quantity for x in ls),
            "products_sold": len({x.product for x in ls}), "customers": len({x.customer_id for x in ls}),
            "revenue": revenue, "gross_sales": gross, "discount_amount": discount,
            "weighted_discount_rate_pct": ratio_pct(discount, gross),
            "cost": _sum(x.cost for x in ls), "profit": profit, "profit_margin_pct": ratio_pct(profit, revenue),
            "average_order_value": ratio(revenue, orders),
            "loss_making_lines": sum(1 for x in ls if x.profit < 0),
        }

    def group(self, key) -> dict:
        groups = defaultdict(list)
        for x in self.lines:
            groups[key(x)].append(x)
        return groups

    def measures(self, key) -> dict:
        out = {}
        for k, ls in self.group(key).items():
            revenue, profit = _sum(x.sales for x in ls), _sum(x.profit for x in ls)
            orders = len({x.order_id for x in ls})
            out[k] = {"order_lines": len(ls), "orders": orders, "units": sum(x.quantity for x in ls),
                      "revenue": revenue, "profit": profit, "profit_margin_pct": ratio_pct(profit, revenue),
                      "average_order_value": ratio(revenue, orders),
                      "gross_sales": _sum(x.gross for x in ls), "discount_amount": _sum(x.discount_amount for x in ls),
                      "customers": len({x.customer_id for x in ls})}
        return out

    # -- orders (order grain) -----------------------------------------------------
    @cached_property
    def orders(self) -> dict:
        out = {}
        for order_id, ls in self.group(lambda x: x.order_id).items():
            out[order_id] = {
                "customer_id": ls[0].customer_id, "order_date": min(x.order_date for x in ls),
                "ship_date": max(x.ship_date for x in ls), "ship_mode": ls[0].ship_mode, "region": ls[0].region,
                "revenue": _sum(x.sales for x in ls),
                "single_valued": len({(x.customer_id, x.order_date, x.ship_date, x.ship_mode, x.region, x.state,
                                       x.city) for x in ls}) == 1,
            }
        return out

    def shipping_days(self, order: dict) -> int:
        return (order["ship_date"] - order["order_date"]).days

    # -- customers ----------------------------------------------------------------
    @cached_property
    def customers(self) -> dict:
        out = defaultdict(lambda: {"orders": 0, "revenue": ZERO, "dates": []})
        for o in self.orders.values():
            c = out[o["customer_id"]]
            c["orders"] += 1
            c["revenue"] += o["revenue"]
            c["dates"].append(o["order_date"])
        return dict(out)

    @cached_property
    def rfm(self) -> dict:
        reference = max(o["order_date"] for o in self.orders.values()).toordinal() + 1
        recency = {c: reference - max(v["dates"]).toordinal() for c, v in self.customers.items()}
        frequency = {c: v["orders"] for c, v in self.customers.items()}
        monetary = {c: v["revenue"] for c, v in self.customers.items()}
        r = percent_rank_score(recency, descending=True)
        f = percent_rank_score(frequency, descending=False)
        m = percent_rank_score(monetary, descending=False)
        return {c: {"recency_days": recency[c], "frequency": frequency[c], "monetary": monetary[c],
                    "r_score": r[c], "f_score": f[c], "m_score": m[c],
                    "reference_date": date.fromordinal(reference)} for c in self.customers}

    @cached_property
    def cohorts(self) -> dict:
        years = defaultdict(set)
        revenue = defaultdict(lambda: ZERO)
        for o in self.orders.values():
            years[o["customer_id"]].add(o["order_date"].year)
        cohort = {c: min(ys) for c, ys in years.items()}
        for o in self.orders.values():
            revenue[(cohort[o["customer_id"]], o["order_date"].year)] += o["revenue"]
        last_year = max(max(ys) for ys in years.values())
        size = defaultdict(int)
        for c in cohort.values():
            size[c] += 1
        out = {}
        for cy, n in size.items():
            for ay in range(cy, last_year + 1):
                active = sum(1 for c, ys in years.items() if cohort[c] == cy and ay in ys)
                out[(cy, ay)] = {"cohort_size": n, "active_customers": active,
                                 "retention_pct": ratio_pct(Decimal(active), Decimal(n)),
                                 "cohort_revenue": revenue[(cy, ay)]}
        return out

    @cached_property
    def frequency_buckets(self) -> dict:
        out = defaultdict(lambda: {"customers": 0, "revenue": ZERO, "gap_total": 0, "gap_count": 0})
        by_customer = defaultdict(list)
        for order_id, o in self.orders.items():
            by_customer[o["customer_id"]].append((o["order_date"], order_id))
        for c, v in self.customers.items():
            b = out[v["orders"]]
            b["customers"] += 1
            b["revenue"] += v["revenue"]
            dates = sorted(by_customer[c])
            for (d1, _), (d2, _) in zip(dates, dates[1:], strict=False):
                b["gap_total"] += (d2 - d1).days
                b["gap_count"] += 1
        return dict(out)

    # -- products -----------------------------------------------------------------
    @cached_property
    def products(self) -> dict:
        return self.measures(lambda x: x.product)
