# Source Data Evaluation

**Phase:** 1 – Project Understanding & Requirements
**Decision:** ✅ **Sample Superstore approved** (21-column version, 9,994 rows), approved 2026-12-24

---

## 1. Candidates Evaluated

| Criterion | **Sample Superstore** (recommended) | Olist Brazilian E-Commerce | UCI Online Retail II |
|---|---|---|---|
| Source | Kaggle: <https://www.kaggle.com/datasets/vivek468/superstore-dataset-final> (Tableau sample data, widely mirrored) | Kaggle: <https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce> | UCI ML Repository: <https://archive.ics.uci.edu/dataset/502/online+retail+ii> |
| Nature | Fictional, realistic US retailer | Real, anonymised Brazilian marketplace | Real UK online gift retailer |
| Format / size | 1 CSV, **2.29 MB** (verified) | 9 CSVs; ~100k orders, 112,650 order items (published figure, not verified here) | 1 XLSX, 43.5 MB; 1,067,371 rows (published figures) |
| Customers | ✅ ID, name, segment | ✅ anonymised IDs, city, state | ⚠️ ID and country only, with many missing IDs |
| Products & categories | ✅ ID, name, category, sub-category | ✅ category (Portuguese, with a translation file) | ❌ no categories |
| Orders / order lines | ✅ order ID + line-level rows | ✅ separate orders and items tables | ✅ invoice lines |
| Regions / cities | ✅ region, state, city, postal code | ✅ state, city | ⚠️ country only |
| **Discount** (BR-11) | ✅ per line | ❌ none | ❌ none |
| **Profit / cost** (BR-12) | ✅ profit per line (cost derivable) | ❌ none (price and freight only) | ❌ none |
| History | 4 years (2014–2017) | ~2 years (2016–2018) | ~2 years (2009–2011) |
| Fit for limited RAM | ✅ excellent | ✅ good (~120 MB uncompressed) | ⚠️ XLSX is slow and memory-heavy in pandas |
| Covers all 12 business requirements | **✅ 12 / 12** | ❌ 10 / 12 | ❌ 8 / 12 |

**Why Superstore:** it is the only candidate that supports **every** required business question, including discount and profit analysis. It is small enough for a low-RAM machine and has a clean 48-month history for incremental loading. Its known data-quality defects (below) give the ETL and data quality layers real work to do.

**Trade-off:** Superstore is a single denormalised file, while Olist is multi-table and real. Superstore is still the better portfolio fit, because normalising one flat extract into a star schema is exactly what a staging-to-warehouse pipeline demonstrates. Olist remains the best fallback if you would rather have real data and accept dropping BR-11 and BR-12.

---

## 2. Dataset Details (Sample Superstore)

| Item | Value |
|---|---|
| Dataset name | Sample Superstore ("Superstore Dataset" on Kaggle) |
| Primary source URL | <https://www.kaggle.com/datasets/vivek468/superstore-dataset-final> |
| Copy profiled in Phase 1 | GitHub mirror: `TelRich/Communicate_Data_Findings`, file `Sample - Superstore.csv` (Kaggle and Hugging Face are blocked from the cloud environment) |
| File | `Sample - Superstore.csv` |
| Size | 2,287,806 bytes |
| SHA-256 | `58fb59c63089e564d835e4aabe19d371757de1137a5bf1888243ae386c4b7a97` |
| Encoding | **Windows-1252** (not UTF-8; 278 product names contain non-ASCII characters) |
| Delimiter / header | Comma, header row, quoted text fields |
| Licence | **No formal licence found.** See [§2.1](#21-source-and-licensing) |
| Project copy | `data\raw\superstore_raw.csv` (renamed from `Sample - Superstore.csv`; content byte-identical) |

### 2.1 Source and licensing

| Item | Finding (researched 2026-12-24) |
|---|---|
| Original publisher | Tableau (Salesforce). Superstore is one of the sample data sources bundled with Tableau Desktop and offered on the Tableau Public sample data page ([Tableau Help: Find Good Data Sets](https://help.tableau.com/current/pro/desktop/en-gb/find_good_datasets.htm)) |
| Kaggle page | Describes the data only; **no licence is stated** |
| GitHub mirror used | Third-party copy; no dataset-specific licence relied upon |
| Other claims seen | One Python library labels a smaller 13-column Superstore variant "CC0", but its cited source link points to an unrelated dataset, so the claim is **not treated as reliable** |
| Conclusion | Fictional sample data that is widely used for learning and demonstrations, with **no explicit open-data licence**. |
| Project policy | (1) Use it for this non-commercial portfolio project. (2) **Do not commit or republish the raw file**: `data/raw/*` is git-ignored and only the checksum file is tracked. (3) Credit Tableau as the original source in the README. (4) Anyone cloning the repo downloads the file themselves and verifies the checksum (§6). |

> This is a factual summary, not legal advice.

> **Version warning.** Several "Superstore" variants circulate online (for example 9,800 rows with 18–19 columns, or older 2011–2014 dates). This project pins the **21-column, 9,994-row, 2014–2017** version identified by the SHA-256 above. Any other copy must be checksum-verified before use.

### Columns (21)

| # | Column | Type (profiled) | Example | Notes |
|---|---|---|---|---|
| 1 | Row ID | integer | 1 | Unique 1–9,994. **Source line identifier** |
| 2 | Order ID | text | CA-2016-152156 | 5,009 distinct; prefix `CA` or `US` |
| 3 | Order Date | text `M/D/YYYY` | 11/8/2016 | 2014-01-03 → 2017-12-30 |
| 4 | Ship Date | text `M/D/YYYY` | 11/11/2016 | 0–7 days after the order date |
| 5 | Ship Mode | text | Second Class | 4 values |
| 6 | Customer ID | text | CG-12520 | 793 distinct |
| 7 | Customer Name | text | Claire Gute | 1 name per Customer ID |
| 8 | Segment | text | Consumer | 3 values; 1 segment per customer |
| 9 | Country | text | United States | 1 value |
| 10 | City | text | Henderson | 531 distinct names |
| 11 | State | text | Kentucky | 49 distinct |
| 12 | Postal Code | text | 42420 | 631 distinct; **leading zeros lost** |
| 13 | Region | text | South | 4 values |
| 14 | Product ID | text | FUR-BO-10001798 | 1,862 distinct; **not unique per product** |
| 15 | Category | text | Furniture | 3 values |
| 16 | Sub-Category | text | Bookcases | 17 values |
| 17 | Product Name | text | Bush Somerset Collection Bookcase | 1,850 distinct |
| 18 | Sales | decimal | 261.96 | Net of discount; min 0.444, max 22,638.48 |
| 19 | Quantity | integer | 2 | 1–14 |
| 20 | Discount | decimal | 0.2 | 12 distinct values, 0.0–0.8 |
| 21 | Profit | decimal | 41.9136 | −6,599.98 to 8,399.98 |

### Volume by year (verified)

| Year | Orders | Order lines |
|---|---|---|
| 2014 | 969 | 1,993 |
| 2015 | 1,038 | 2,102 |
| 2016 | 1,315 | 2,587 |
| 2017 | 1,687 | 3,312 |
| **Total** | **5,009** | **9,994** |

Distinct ship-to locations (City + State + zero-padded Postal Code): **632**. One postal code is shared by two city names, so the location key includes the city.

2017 order lines by month: Jan 155 · Feb 107 · Mar 238 · Apr 203 · May 242 · Jun 245 · Jul 226 · Aug 218 · Sep 459 · Oct 298 · Nov 459 · Dec 462.

---

## 3. Profiling Method

The profiling was done in the **cloud development environment** (Python 3.13, pandas 3.0) with two read-only scripts. Nothing was loaded into a database. After approval, the byte-identical file was saved to the D drive (§6).

---

## 4. Data Quality Findings (verified)

| # | Finding | Count | Impact | Planned handling |
|---|---|---|---|---|
| DQ-01 | Missing values | 0 | None | Still enforce NOT NULL checks for future batches |
| DQ-02 | Postal codes with only 4 digits (leading zero dropped) in MA, NJ, CT, RI, NH and ME | 438 lines | Wrong ZIP codes; location keys would split | Left-pad to 5 digits in transformation |
| DQ-03 | File encoded as Windows-1252 | 278 lines with non-ASCII names | Mangled characters if read as UTF-8 | Read as `cp1252`; store as UTF-8 |
| DQ-04 | **Product ID reused for two different products** | 32 IDs (1,862 IDs → 1,894 ID+name pairs) | Revenue misattributed if Product ID alone is the key | Product business key = (Product ID, Product Name) |
| DQ-05 | Same Product Name under different IDs | 16 names | Name is not a key | Same composite key as DQ-04 |
| DQ-06 | Lines that are identical except for Row ID | 1 pair (Row IDs 3406 & 3407, order US-2014-150119) | Possible double count of 281.37 | **Decided:** load **both** (distinct Row IDs) and raise a DQ **warning**. Neither row is deleted |
| DQ-07 | Same order + product on more than one line | 8 combinations (16 lines) | Order + product is **not** a valid line key | Fact grain uses Row ID |
| DQ-08 | Customers shipping to more than one city | 780 of 793 | City is an order attribute, not a customer attribute | Location becomes its own dimension |
| DQ-09 | Order ID year differs from the Order Date year | 7 lines | Cosmetic only | Use Order Date as truth; report as info |
| DQ-10 | Loss-making lines (negative profit) | 1,871 | Valid business data | Keep; profit is allowed to be negative |
| DQ-11 | Ship date before order date | 0 | None | Keep the rule as a check |
| DQ-12 | Dates stored as text `M/D/YYYY` | all | Must be parsed explicitly | Parse with a fixed format; reject unparseable rows |
| DQ-13 | No `last_updated` timestamp in the source | n/a | No native change-data-capture column | Watermark on Order Date plus UPSERT on Row ID ([etl_strategy.md](etl_strategy.md)) |

---

## 5. Suitability for Incremental Loading

The source is a single historical extract. To simulate a real feed, a later phase will split it by Order Date into batch files:

| Batch | Order-date range | Lines |
|---|---|---|
| Initial load | 2014-01-01 → 2016-12-31 | 6,682 |
| Incremental 1–12 | Each month of 2017 | 107–462 each (3,312 total) |

A small, clearly labelled **test-only** replay file will also be generated, containing overlapping and corrected rows. It will prove that deduplication, UPSERT and late-arriving-row handling work. It is not part of the business data.

---

## 6. Acquisition Record ✅

| Step | Detail |
|---|---|
| Downloaded | 2026-12-24, into the cloud development environment |
| From | `https://raw.githubusercontent.com/TelRich/Communicate_Data_Findings/main/Sample%20-%20Superstore.csv` (Kaggle and Hugging Face were blocked from the cloud environment) |
| Saved to | `D:\postgres-sales-data-warehouse\data\raw\superstore_raw.csv` |
| Checksum file | `data\raw\superstore_raw.csv.sha256` (`sha256sum` format; tracked in Git) |
| Verified | The SHA-256 of the D drive copy was re-checked after saving and matches §2 |
| Raw-data rule | **The raw file is never modified.** All cleaning and corrections happen in documented SQL transformations ([etl_strategy.md](etl_strategy.md) §4) |

### Re-acquiring the file (e.g. after cloning the repo)

1. Download the CSV from Kaggle (<https://www.kaggle.com/datasets/vivek468/superstore-dataset-final>) or the GitHub URL above.
2. Save it as `data\raw\superstore_raw.csv`.
3. Verify it in PowerShell:

```powershell
(Get-FileHash .\data\raw\superstore_raw.csv -Algorithm SHA256).Hash.ToLower()
# must equal: 58fb59c63089e564d835e4aabe19d371757de1137a5bf1888243ae386c4b7a97
```

If the hash differs, the copy is a different Superstore version and must not be used.
