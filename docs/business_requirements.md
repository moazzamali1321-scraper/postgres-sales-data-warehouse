# Business Requirements

**Project:** PostgreSQL Sales Data Warehouse
**Phase:** 1 – Project Understanding & Requirements
**Status:** Approved; implemented in Phases 3–5. Measure mapping (§3.1), unit-price view and full-history reconciliation (§4) added in Phase 6. Analytical reports for every question (§2.1) added in Phase 10

---

## 1. Business Scenario

**Superstore Retail Co.** is a fictional US retailer. It sells office supplies, furniture and technology products to three customer segments:

| Segment | Description |
|---|---|
| Consumer | Individual shoppers |
| Corporate | Business accounts |
| Home Office | Small and home-based businesses |

Orders are placed through a central sales channel and shipped to customers in cities across the United States. Sales are managed in **four sales regions** (Central, East, South, West), and each order is fulfilled using one of **four ship modes** (Same Day, First Class, Second Class, Standard Class).

The scenario is based on the *Sample Superstore* dataset (see [source_data.md](source_data.md)). Profiling of that file in the cloud development environment found:

| Business entity | Verified count (raw file) |
|---|---|
| Order lines (transactions) | 9,994 |
| Orders | 5,009 |
| Customers | 793 |
| Products (Product ID + Product Name) | 1,894 |
| Product categories / sub-categories | 3 / 17 |
| Ship-to locations (city + state + postal code) | 632 |
| States | 49 |
| Sales regions | 4 |
| History | 48 months (3 Jan 2014 – 30 Dec 2017) |

> **No physical stores.** The source has no store entity. The "store / sales region" requirement is met by a **ship-to location hierarchy** (Country → Region → State → City → Postal Code). See [data_model.md](data_model.md) §3.

### Business problem

Sales data exists only as a flat transactional extract. Management cannot reliably answer basic performance questions, and every analysis starts by cleaning the same file again. The warehouse will provide:

- one **trusted, cleaned and conformed** copy of the sales history;
- a **star schema** that supports fast, simple BI queries;
- **incremental loads**, so new monthly sales are added without reloading history;
- **data quality and reconciliation checks**, so the numbers can be trusted.

### Stakeholders (simulated)

| Stakeholder | Interest |
|---|---|
| Sales Director | Revenue, orders, regional and monthly performance |
| Category Managers | Category and product performance, discounting |
| Finance | Profit, margin, cost and discount impact |
| Customer/Marketing team | Top customers, segment behaviour, order value |
| Data Engineering team | Reliable, repeatable, auditable loads |

---

## 2. Business Questions and Required Data

Every measure is calculated from `warehouse.fact_sales`. The "Data needed" column lists the warehouse columns each question depends on. All columns are defined in [data_model.md](data_model.md).

| # | Business question | Definition / calculation | Data needed (warehouse) | Source columns |
|---|---|---|---|---|
| BR-01 | **Total sales revenue** | `SUM(sales_amount)`. Net revenue after discount. | `fact_sales.sales_amount` | Sales |
| BR-02 | **Total orders** | `COUNT(DISTINCT order_id)` | `fact_sales.order_id` (degenerate dimension) | Order ID |
| BR-03 | **Total products sold** | Units: `SUM(quantity)`. Also distinct products sold: `COUNT(DISTINCT product_key)` | `fact_sales.quantity`, `fact_sales.product_key` | Quantity, Product ID, Product Name |
| BR-04 | **Monthly sales performance** | Revenue, orders, units and profit by year-month, plus month-over-month change | `dim_date.year`, `month`, `year_month` via `order_date_key` | Order Date |
| BR-05 | **Yearly sales performance** | Revenue, orders, units and profit by year, plus year-over-year growth % | `dim_date.year` via `order_date_key` | Order Date |
| BR-06 | **Top-selling products** | Rank products by revenue and by units (top N) | `dim_product.product_name`, `sub_category`, `category`; `sales_amount`, `quantity` | Product ID, Product Name, Category, Sub-Category |
| BR-07 | **Top customers** | Rank customers by revenue, order count and profit (top N) | `dim_customer.customer_name`, `segment`; `sales_amount`, `order_id`, `profit_amount` | Customer ID, Customer Name, Segment |
| BR-08 | **Sales by category** | Revenue, units and profit by category and sub-category, with share of total % | `dim_product.category`, `sub_category` | Category, Sub-Category |
| BR-09 | **Sales by city or region** | Revenue, orders and profit by region → state → city | `dim_location.region`, `state`, `city` via `location_key` | Region, State, City, Postal Code |
| BR-10 | **Average order value (AOV)** | `SUM(sales_amount) / COUNT(DISTINCT order_id)`, overall and by segment, region or month | `sales_amount`, `order_id`, plus any dimension | Sales, Order ID |
| BR-11 | **Discount analysis** | Discount amount, average discount rate, share of discounted lines, and profit by discount band (e.g. 0%, 1–20%, 21–40%, >40%) | `discount_rate`, `discount_amount`, `gross_sales_amount`, `profit_amount` | Discount, Sales |
| BR-12 | **Profit analysis** | Profit, profit margin % (`profit / sales`), loss-making lines and products, profit by category, region, segment and discount band | `profit_amount`, `cost_amount`, `sales_amount` | Profit, Sales |

### Additional questions supported at no extra cost

| # | Business question | Data needed |
|---|---|---|
| BR-13 | Sales and profit by customer segment | `dim_customer.segment` |
| BR-14 | Shipping lead time (days from order to ship) by ship mode and region | `order_date_key`, `ship_date_key`, `dim_ship_mode` |
| BR-15 | Ship-mode mix and its effect on margin | `dim_ship_mode.ship_mode_name`, `profit_amount` |

### 2.1 Report traceability (Phase 10)

Every question is answered by at least one read-only report in `sql/analytics/` (run with `python -m src.analytics.run_report <report>`; catalogue, KPI definitions and conventions in [analytics.md](analytics.md)). The measures above are used unchanged: revenue = `SUM(sales_amount)` (net), margin = `SUM(profit_amount) / SUM(sales_amount)`, AOV = revenue / distinct orders.

| # | Report(s) |
|---|---|
| BR-01 Total revenue | `kpi/01_kpi_scorecard` |
| BR-02 Total orders | `kpi/01_kpi_scorecard` |
| BR-03 Products sold | `kpi/01_kpi_scorecard`, `products/01_product_ranking`, `products/02_category_performance` |
| BR-04 Monthly performance | `sales/01_monthly_trend`, `sales/03_period_ranking` |
| BR-05 Yearly performance | `sales/02_yearly_trend`, `sales/03_period_ranking` |
| BR-06 Top-selling products | `profitability/03_loss_making_products`, `profitability/04_profit_contributors`, `products/01_product_ranking` |
| BR-07 Top customers | `profitability/04_profit_contributors`, `customers/01_customer_summary`, `customers/02_customer_ranking`, `customers/04_purchase_frequency`, `customers/05_rfm_segmentation`, `customers/06_cohort_retention` |
| BR-08 Sales by category | `products/02_category_performance`, `products/03_discount_vs_profit`, `regional/03_region_category` |
| BR-09 Sales by city or region | `profitability/04_profit_contributors`, `regional/01_region_performance`, `regional/02_state_city_performance`, `regional/03_region_category` |
| BR-10 Average order value | `kpi/01_kpi_scorecard`, `sales/01_monthly_trend`, `sales/02_yearly_trend`, `customers/02_customer_ranking`, `customers/03_segment_performance`, `regional/01_region_performance` |
| BR-11 Discount analysis | `kpi/01_kpi_scorecard`, `profitability/01_profit_summary`, `profitability/02_discount_impact`, `products/02_category_performance`, `products/03_discount_vs_profit` |
| BR-12 Profit analysis | `kpi/01_kpi_scorecard`, `sales/01_monthly_trend`, `sales/02_yearly_trend`, `profitability/01_profit_summary`, `profitability/02_discount_impact`, `profitability/03_loss_making_products`, `profitability/04_profit_contributors`, `products/02_category_performance`, `products/03_discount_vs_profit`, `regional/01_region_performance`, `regional/02_state_city_performance`, `regional/03_region_category` |
| BR-13 Segment analysis | `customers/01_customer_summary`, `customers/03_segment_performance`, `customers/05_rfm_segmentation`, `customers/06_cohort_retention` |
| BR-14 Shipping lead time | `shipping/01_ship_mode_performance`, `shipping/02_shipping_duration`, `shipping/03_shipping_trend` (order grain, calendar days; no SLA is defined, so none is assessed) |
| BR-15 Ship-mode mix and margin | `shipping/01_ship_mode_performance`, `shipping/03_shipping_trend` |

---

## 3. Measure Definitions and Assumptions

| Measure | Definition | Status |
|---|---|---|
| `sales_amount` | Source `Sales`: **net** line revenue after discount (USD) | Provided by source |
| `quantity` | Units on the order line | Provided by source |
| `discount_rate` | Source `Discount` as a fraction (0.00–0.80 observed) | Provided by source |
| `gross_sales_amount` | `sales_amount / (1 − discount_rate)`: line value before discount | **Derived** |
| `discount_amount` | `gross_sales_amount − sales_amount` | **Derived** |
| `profit_amount` | Source `Profit` (can be negative) | Provided by source |
| `cost_amount` | `sales_amount − profit_amount` | **Derived** |
| Profit margin % | `SUM(profit_amount) / SUM(sales_amount) × 100` | Calculated in queries |

### 3.1 Roadmap terms → warehouse columns (Phase 6, P6-01)

The Phase 6 roadmap uses generic names. The warehouse keeps its approved column names and formulas; this table only maps the terms. **No business calculation was changed.**

| Roadmap term | Warehouse column | How it is obtained |
|---|---|---|
| `unit_price` (before discount) | `unit_price_gross` in view `warehouse.v_fact_sales_measures` | `gross_sales_amount / quantity` (derived; the source has no price column) |
| — (price after discount) | `unit_price_net` in the same view | `sales_amount / quantity` |
| `sales_amount` = quantity × unit_price | `gross_sales_amount` | `sales_amount / (1 − discount_rate)`, rounded to 4 dp (generated column) |
| `discount` | `discount_amount` | `gross_sales_amount − sales_amount` (generated column) |
| `net_sales` = sales_amount − discount | **`sales_amount`** | Source `Sales`, which is already net of discount |
| `cost` | `cost_amount` | `sales_amount − profit_amount` (generated column; the source has no cost) |
| `profit` = net_sales − cost | `profit_amount` | Source `Profit` |

> **Naming caution:** in this warehouse `sales_amount` is **net** revenue (after discount); the roadmap's `sales_amount` is gross. Use `gross_sales_amount` for revenue before discount.

**Identities** (hold by construction and are checked on every fact by reconciliation check H07):

- `gross_sales_amount − discount_amount = sales_amount`
- `sales_amount − cost_amount = profit_amount`

Verified on all 9,994 real rows in the cloud (0 exceptions). The pre-discount unit price is constant within every product (see the evidence below), which is why `unit_price_gross` is a meaningful list price.

**Evidence that `Sales` is net of discount.** When the pre-discount unit price is computed as `Sales / (Quantity × (1 − Discount))`, it is **constant for each product** in the file. The only exceptions are the 32 Product IDs that carry two different product names, which are really two products sharing one code (see [source_data.md](source_data.md) §5). If `Sales` were pre-discount, this price would vary with the discount.

**Profit reliability (BR-12).** The source supplies `Profit` directly but no unit cost. Cost is therefore *derived*, not observed. Profit analysis is supported, with one caveat: the dataset is a fictional sample, so margins are illustrative and not real retail economics. 1,871 of the 9,994 lines (18.7%) are loss-making, mostly at high discounts. That is realistic enough to make the discount analysis meaningful.

---

## 4. Reconciliation Baseline (raw file)

These figures were calculated with pandas directly from the raw CSV in the **cloud environment**. They are the reconciliation targets: after a full load, the warehouse must reproduce them exactly. Since Phase 6, `python -m src.etl.reconcile_warehouse --expect-baseline` (check H09) compares the warehouse with the exact column.

| Metric | Raw-file value | Exact value (H09) |
|---|---|---|
| Order lines | 9,994 | 9994 |
| Distinct orders | 5,009 | 5009 |
| Total sales (`SUM(Sales)`) | 2,297,200.86 | 2297200.8603 |
| Total profit (`SUM(Profit)`) | 286,397.02 | 286397.0217 |
| Total units (`SUM(Quantity)`) | 37,873 | 37873 |
| Average order value (`SUM(Sales) / orders`, 2 dp) | 458.61 | 458.61 |
| Total gross sales (derived: `SUM(Sales / (1 − Discount))`) | 2,863,935.04 | 2863935.0400 |
| Total discount amount (derived: gross − sales) | 566,734.1797 | 566734.1797 |
| Total cost (derived: `SUM(Sales − Profit)`) | 2,010,803.8386 | 2010803.8386 |

The exact sales and profit values are the Phase 4 B04 / Phase 5 real-file results (decimal arithmetic in PostgreSQL); the rounded column is unchanged.

The three derived totals were added in Phase 3, calculated with exact decimal arithmetic in the cloud. Rounding each row to 4 decimal places (as the warehouse's generated columns do) changes none of them.

---

## 5. Non-Functional Requirements

| ID | Requirement |
|---|---|
| NFR-01 | Runs on a Windows 11 PC with limited RAM: process data in batches, with no in-memory joins of the full history beyond a few MB |
| NFR-02 | All project files live in `D:\postgres-sales-data-warehouse` |
| NFR-03 | Loads are **idempotent**: re-running a batch must not create duplicates |
| NFR-04 | Every load is auditable (batch ID, source file, row counts, status, timings) |
| NFR-05 | Bad records are quarantined with a reason, not silently dropped |
| NFR-06 | No credentials in code or Git. Configuration comes from environment variables or a `.env` file |
| NFR-07 | Automated tests (pytest) cover extraction, transformation, loading, data quality and business calculations |
| NFR-08 | Cloud test results and local Windows test results are always reported separately |

---

## 6. Out of Scope (for now)

- Real-time or streaming ingestion
- Workflow orchestrators (Airflow), Spark, cloud data warehouses
- BI dashboard tooling (the warehouse is designed to *support* BI; analysis is delivered as SQL)
- Slowly Changing Dimension Type 2 history (the source carries no attribute change history; see [data_model.md](data_model.md) §6)
