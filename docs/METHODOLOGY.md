# QUANTITATIVE METHODOLOGY & FINANCIAL VALUATION FRAMEWORK

## 1. Three-Statement Dynamic Linkage Mechanics

The engine solves the three primary financial statements in an exact, non-circular sequence that guarantees identical balance sheet equality ($\text{Assets} \equiv \text{Liabilities} + \text{Equity}$) with **zero plug error**:

### A. Income Statement Dynamics
1. **Revenue Forecasting:**  
   $$\text{Revenue}_t = \text{Revenue}_{t-1} \times (1 + g_t)$$
2. **COGS Driver:**  
   $$\text{COGS}_t = \text{Revenue}_t \times \text{COGS}\%_t$$  
   *(If not explicitly provided, $\text{COGS}\% = 1 - \frac{1}{N}\sum_{i=1}^N \frac{\text{Gross Profit}_i}{\text{Revenue}_i}$)*
3. **EBITDA:**  
   $$\text{EBITDA}_t = \text{Gross Profit}_t - \text{Employee Costs}_t - \text{Other Operating Expenses}_t$$
4. **Operating Profit (EBIT):**  
   $$\text{EBIT}_t = \text{EBITDA}_t - \text{Depreciation}_t$$  
   *(Depreciation flows in dynamically from the Fixed Assets Schedule)*
5. **Profit Before Tax (PBT):**  
   $$\text{PBT}_t = \text{EBIT}_t - \text{Interest}_t$$  
   *(Interest expense flows in dynamically from the Debt Schedule)*
6. **Net Profit (PAT):**  
   $$\text{PAT}_t = \text{PBT}_t \times (1 - t_t)$$

---

## 2. Supporting Schedules

### A. Working Capital Schedule
* **Receivable Days (DSO):** $\text{DSO} = \frac{\text{Accounts Receivable}}{\text{Revenue}} \times 365$
* **Inventory Days (DIO):** $\text{DIO} = \frac{\text{Inventory}}{\text{COGS}} \times 365$
* **Payable Days (DPO):** $\text{DPO} = \frac{\text{Accounts Payable}}{\text{COGS}} \times 365$
* **Forecast Balances:**
  $$\text{AR}_t = \frac{\text{DSO}_t}{365} \times \text{Revenue}_t, \quad \text{Inv}_t = \frac{\text{DIO}_t}{365} \times \text{COGS}_t, \quad \text{AP}_t = \frac{\text{DPO}_t}{365} \times \text{COGS}_t$$
* **What counts as payables:** supplier bills only, as reported. Everything else a listed company owes apart from debt (deferred revenue, tax due, accruals and so on) is a separate Other Liabilities line. It grows with revenue, because that is what reported accounts show: over the reported years of 30 large companies checked in December 2026, these amounts grew by a median of 32% while revenue grew by 34%. For insurers it stays at its latest balance, because it is mostly reserves held against claims. For uploaded accounts it also stays at its latest balance. Where uploaded accounts split supplier bills into those of small enterprises and those of others, as Indian accounts must, both are added.
* **Effect on cash flow:** growth in Other Liabilities is cash the business keeps, so it is added to CFO and FCFF alongside $\Delta\text{NWC}$.
* **Net Working Capital (NWC):**  
  $$\text{NWC}_t = \text{AR}_t + \text{Inv}_t - \text{AP}_t$$
* **Change in NWC ($\Delta\text{NWC}$):**  
  $$\Delta\text{NWC}_t = \text{NWC}_t - \text{NWC}_{t-1}$$

### B. Fixed Assets Schedule (PP&E Net Block)
$$\text{Opening Net Block}_t = \text{Closing Net Block}_{t-1}$$
$$\text{Capex}_t = \text{Revenue}_t \times \text{Capex}\%_t$$
$$\text{Depreciation}_t = \text{Opening Net Block}_t \times \text{Depr}\%_t$$
$$\text{Closing Net Block}_t = \text{Opening Net Block}_t + \text{Capex}_t - \text{Depreciation}_t$$

For a listed company:
* **What counts as revenue:** total revenue as reported. Where the source leaves it out, it is operating income plus total expenses for every year, and the report says so. The two agree exactly for most companies; the worked-out figure was up to 4.2% lower for a few, because it leaves out other income (60 companies, December 2026). "Operating revenue" is never used in its place: it can be sales before rebates or excise duty, more than twice the total. A company with neither is refused.
* **What counts as fixed assets:** property and equipment plus patents, customer lists and other bought intangibles, because these wear out and have to be replaced. Goodwill, investments, tax assets and everything else owned is a separate Other Assets line. It stays at its latest balance, is never depreciated and needs no cash. Where a filing gives only one total for goodwill and intangibles, that total stays in Other Assets. In uploaded accounts the intangible assets are added to property and equipment, whatever the order of the lines. Where a file gives the original cost and the accumulated depreciation as well, the net figure counts; if the file does not state it, it is the cost less the accumulated depreciation. Goodwill, intangible assets under development and capital work-in-progress stay in Other Assets. Leased assets ("Right-of-use assets") are added too, because their lease debt counts as debt and they have to be renewed when the lease ends. The exception is a file with operating leases under American rules: their rent stays among the costs, so neither those assets nor their liability count.
* **Depreciation:** the full charge for the year, including the part counted in cost of sales. The depreciation row on the income statement alone can leave most of it out. In uploaded accounts, depreciation, amortisation and the depreciation of leased assets are added up where the file gives them on lines below each other, unless the stated profit shows that a line only repeats part of the total.
* **Capex %:** the company's own reported spending over its reported revenue, all years together, with no upper or lower limit. In 62 tests on 31 large companies (December 2026), forecasting each year's spending from the years before it, this came closer to what was later reported than holding it between 2% and 15% did. A company that does not report capital spending is refused, because taking it as zero would overstate the value.
* **Depr %:** depreciation over the average of opening and closing fixed assets, all years together, at most 100%. Depreciation those assets cannot explain is kept as an operating cost.

### C. Debt Schedule
* **What counts as debt in uploaded accounts:** loans of every kind and lease liabilities, short-term and long-term. The rent for such leases is left out of operating profit, so the leases have to count as debt. "Operating lease liabilities" in American accounts do not count, because their rent is still among the costs.

$$\text{Opening Debt}_t = \text{Closing Debt}_{t-1}$$
$$\text{Closing Debt}_t = \max(0, \text{Opening Debt}_t - \text{Repayment}_t)$$
$$\text{Average Debt}_t = \frac{\text{Opening Debt}_t + \text{Closing Debt}_t}{2}$$
$$\text{Interest Expense}_t = \text{Average Debt}_t \times \text{Interest Rate}_t$$

### D. Cash Flow Reconciliation & Balance Sheet Closure
* **Cash Flow from Operations (CFO):** $\text{CFO}_t = \text{PAT}_t + \text{Depreciation}_t - \Delta\text{NWC}_t + \Delta\text{Other Liabilities}_t$
* **Cash Flow from Investing (CFI):** $\text{CFI}_t = -\text{Capex}_t$
* **Cash Flow from Financing (CFF):** $\text{CFF}_t = -\text{Debt Repayment}_t - \text{Dividends}_t$
* **Net Cash Change:** $\Delta\text{Cash}_t = \text{CFO}_t + \text{CFI}_t + \text{CFF}_t$
* **Closing Cash:** $\text{Cash}_t = \text{Cash}_{t-1} + \Delta\text{Cash}_t$

Closing cash feeds directly into Balance Sheet row 5. Retained Earnings increments by $(\text{PAT}_t - \text{Dividends}_t)$. Because every rupee of net cash generation and working capital movement is mirrored on both sides of the balance sheet, the balance check is identically zero across every period.

---

## 3. Valuation Methodology

### A. Cost of Capital (CAPM / WACC)
* **Cost of Equity:**  
  $$K_e = R_f + \beta_L \times \text{ERP}$$
* **Beta ($\beta_L$) for listed companies:** the slope of five years of weekly share returns on the index of the exchange the share trades on (S&P 500, Nifty 50, FTSE 100 and so on), unadjusted. It is not used with fewer than 104 weeks of history, a standard error above 0.35, or a result at or below zero. Yahoo's published beta is then used for US listings, and otherwise an assumed value. The report's data source line states which one applies.
* **Risk-free rate, equity risk premium and long-run growth for listed companies** depend only on the currency of the accounts. No company has figures of its own. They are worked out from published figures saved with their dates in `financial_engine/benchmarks/market_inputs.json`, and every report names each source and its date:
  * *Risk-free rate:* the ten-year government bond yield less the country's default spread. Where no such yield is published (Saudi riyal, UAE dirham, Brazilian real), the US dollar rate adjusted for the difference in forecast inflation.
  * *Equity risk premium:* Professor Aswath Damodaran's premium for a mature market plus his premium for the country's risk.
  * *Long-run growth:* the International Monetary Fund's forecast of inflation and real growth for the last year it covers, never above the risk-free rate.
  * A currency without published figures is refused and the run is not charged. A report built on figures more than a year old says so.
  * A check runs every month (`.github/workflows/refresh-market-inputs.yml`). When a source has published something newer it proposes the new figures, which are used only once someone has approved them.
* **Sales growth for listed companies** starts from the company's own average over its reported years and moves towards the long-run growth without passing it, so no company speeds up when its forecast ends:
  * *Faster than the long-run growth:* at most 35% a year to start from, of which 95%, 88%, 80%, 72% and 65% is kept in the five forecast years, and never less than the long-run growth. It drops to the long-run growth in the year after.
  * *Slower:* it rises in equal steps from the company's own average, or from zero if sales shrank, to the long-run growth in year five.
  * The report prints the company's own average next to the growth used. The 35% limit and how fast growth changes are our assumptions.
* **Other assumptions of our own for listed companies,** named as such in every report: the cost of debt is the risk-free rate plus 2.2%, and the exit multiple is 14 times EBITDA. The multiple gives a second opinion and the leveraged-buyout check; it does not change the value.
* **After-Tax Cost of Debt:**  
  $$K_{d,\text{after}} = K_{d,\text{pre}} \times (1 - t)$$
* **WACC:**  
  $$\text{WACC} = \left(\frac{E}{V}\right) K_e + \left(\frac{D}{V}\right) K_{d,\text{after}}$$

### B. Unlevered Free Cash Flow (FCFF)
$$\text{NOPAT}_t = \text{EBIT}_t \times (1 - t_t)$$
$$\text{FCFF}_t = \text{NOPAT}_t + \text{Depreciation}_t - \text{Capex}_t - \Delta\text{NWC}_t + \Delta\text{Other Liabilities}_t$$

### C. Discounting & Terminal Value
$$\text{PV}(\text{FCFF}) = \sum_{t=1}^N \frac{\text{FCFF}_t}{(1 + \text{WACC})^t}$$
$$\text{Terminal Value (Gordon Growth)} = \frac{\text{FCFF}_{N+1}}{\text{WACC} - g}$$
$$\text{FCFF}_{N+1} = \left[\text{EBITDA}_N \times (1 + g) - d \times K_N\right] \times (1 - t) - g \times (K_N + W_N)$$
$$\text{PV}(\text{Terminal Value}) = \frac{\text{Terminal Value}}{(1 + \text{WACC})^N}$$
$$\text{Enterprise Value (EV)} = \text{PV}(\text{FCFF}) + \text{PV}(\text{Terminal Value})$$

$K_N$ is fixed assets at the end of the forecast, $d$ their yearly depreciation rate, $t$ the tax rate, and $W_N$ working capital, less Other Liabilities where those grow with revenue. This is one more forecast year in which sales, fixed assets and working capital all grow at $g$: spending replaces what wears out, $d \times K_N$, and adds growth, $g \times K_N$. Repeating the last forecast year's cash flow instead would carry its spending and faster growth on forever, understating companies that are investing heavily and overstating those living off assets they are not replacing. Forecasting further years at $g$ gives the same value. The sensitivity table, the simulation, the market cross-check and both Excel models use the same rule.

### D. Enterprise Value to Equity Value Bridge
$$\text{Equity Value} = \text{EV} - \text{Debt}_{\text{base}} + \text{Cash}_{\text{base}} - \text{Minority Interest} - \text{Preferred Stock}$$
$$\text{Fair Value Per Share} = \frac{\text{Equity Value}}{\text{Diluted Shares Outstanding}}$$

In uploaded accounts, cash is every line of cash and bank money on the balance sheet added together, such as "Cash and cash equivalents" and "Bank balances other than cash and cash equivalents". A total and its parts count once. Money that the line itself says is tied up (restricted, earmarked, pledged, margin money, unpaid dividends) or not available within a year stays in Other Assets. The notes to the accounts are not read, so money that only a note calls tied up still counts. Short-term investments on a line of their own are not counted.

### E. Banks and lenders
A bank is valued on reported shareholders' equity, not on enterprise value. American Express, Bajaj Finance and Charles Schwab are valued the same way, because they too lend out borrowed money or customers' deposits. The reported lines used are operating income, tax, profit and equity for ordinary shareholders, and ordinary dividends. Fewer than three unbroken years, or accounts in an unexpected currency, and the bank is refused.

* **Return on equity (ROE):** starts at the average of the last three years (on average equity) and moves in a straight line until, in year 5, half of its gap to the cost of equity is left. That level is then held.
  $$\text{ROE}_5 = K_e + 0.5 \times (\text{ROE}_{\text{avg}} - K_e)$$
* **Growth in equity:** starts at the lower of growth in reported equity and the share of profit kept after dividends, between 0% and 15%, and moves in a straight line to long-run growth by year 5.
* **Payout:** profit less the growth in equity. Payouts are discounted at the cost of equity.
  $$\text{Equity Value} = \sum_{t=1}^5 \frac{\text{Profit}_t - \Delta\text{Equity}_t}{(1+K_e)^t} + \frac{\text{Payout}_5 (1+g)}{(K_e - g)(1+K_e)^5}$$
  This equals opening equity plus the present value of profit above the cost of equity.
* **Range:** the same forecast with none of the gap lasting, and with all of it lasting.
* **Judgement and limits:** "half" is a judgement, not a measurement, and is not fitted to market prices. Regulatory capital needs, credit losses and one-off items are not forecast separately. The sensitivity table and simulation keep the forecast payouts as they are.

**Other financial companies are refused.** A company whose accounts show no operating income, cost of revenue or current assets is laid out as a bank, lender or insurer. Unless it is in our list of banks and lenders, no valuation is run, because the model for ordinary companies would treat borrowing and customers' money as finance and give a wrong value. In 144 companies checked in December 2026, this picked out all 32 banks, lenders and insurers and none of the other 112.

In the engine a bank has no debt, cash or working capital, and its assets are shown net of deposits and other liabilities, so the standard DCF gives this same value and the balance sheet must still balance.

---

## 4. Sensitivity & Monte Carlo Simulation

### A. 2-Way Sensitivity Table
Computes exact analytical share price variations across a $5 \times 5$ grid of $\text{WACC} \in [\text{WACC}-2\%, \text{WACC}+2\%]$ and $g \in [g-1.0\%, g+1.0\%]$.

A cell is blank where growth comes within one percentage point of the discount rate, because the value then soars and says nothing. If the two main rates are themselves closer than that, only cells where they are closer still are blank, so the issued value always keeps its cell. The simulation keeps at least one point between the two rates as well (half a point for uploaded accounts).

### B. Monte Carlo Stochastic Modeling
Performs 10,000 simulations drawing parameter perturbations:
* $\text{WACC} \sim \mathcal{N}(\mu_{\text{WACC}}, 0.75\%)$
* $g \sim \mathcal{N}(\mu_g, 0.50\%)$
* $\text{FCFF Shock} \sim \mathcal{N}(1.0, 8.0\%)$

Calculates empirical distribution statistics: Mean, Median, Standard Deviation, 5th Percentile (95% Value at Risk), 95th Percentile, and the Probability of Undervaluation relative to market quote. Without a market price, as with most uploaded accounts, no probability is given.

Uploaded accounts use the same table and simulation, centred on the discount rate and long-term growth the value was issued on, so the middle of the table is the issued value.

## Operating profit in uploaded accounts

Uploaded files often have no line labelled EBITDA. A missing line is never read as zero. For each year the engine uses the first of these the file supports:

1. EBITDA as reported.
2. EBIT plus depreciation.
3. Profit before tax plus interest and depreciation, less other income.
4. Profit after tax plus tax, interest and depreciation, less other income.
5. Revenue less the cost of goods sold and the operating cost lines. This is used only when every line in the file is recognised, because an unrecognised line may be a cost.

Other income is what a company earns beside its own business: interest, dividends and rent it receives, gains on the sale of assets or investments, foreign exchange gains, amounts written back, and lines such as "Miscellaneous income". If the file gives it on several lines above the profit before tax, all of them count, and a total and its parts count once. Where a line may only repeat part of another, the reading that leads to the stated total income or profit before tax is taken. If nothing in the file shows it, a first line with a general name such as "Other income" or "Finance costs" is taken as the whole, unless it is smaller than the lines below it: a total cannot be smaller than its parts. An income line with another name, such as "Export incentives", stays in the operating profit.

A missing interest or depreciation line counts as nil only when the file shows no debt or no fixed assets. If the latest year has no operating profit after these steps, the file is refused and the run is not charged, unless the valuer has given an EBITDA margin.

A file must also show what the company owns and what it owes, in at least one year. A profit and loss account alone is refused and the run is not charged, because the missing debt, equipment and capital spending would count as nil. For 25 sets of accounts (December 2026), leaving out the balance sheet and the reported capital spending raised the value by 8% to 248%, and an estimate from the remaining lines was still off by 14% in the middle case. If there is a balance sheet but it lists no fixed assets, the depreciation in the accounts is taken off the operating margin, as what it costs each year to replace what wears out.

Capital spending that is not reported is taken as the change in net fixed assets plus depreciation. A balance sheet with only zeros counts as missing, so the assets of the next year are not taken as bought in it. With one year of accounts it is set to replace each year's depreciation.

Gross profit, profit before tax and profit after tax are worked out in the same way for every year that has the lines they need. A file with no cost-of-sales line in any year is taken to have no such cost.

Everything worked out this way, and every growth, tax, interest or depreciation rate that had to be assumed, is listed in the memo, the Word report and the `02_Assumptions` sheet. Method 5 cannot detect a cost the file leaves out, so the file must list them all.

The what-if simulator and the diagnostics API re-run the valuation from the inputs it was issued on. When those inputs are no longer stored they return an error (409) instead of a result.

## Years and missing figures in reports

* **Years:** read from the headings of the accounts, such as FY25, 2024-25 or 31 March 2025, and put in time order, so a file may list its latest year first. Forecast years count on from the last reported year. If the headings name no year, "current" and "previous" are understood and otherwise the last column is taken as the latest; forecast years are then called Year +1E, Year +2E and so on, and the reports say so.
* **Missing figures:** a past figure the accounts do not give is shown as a dash in the slides and the PDF, as an empty cell in the workbook and as "not given" in the memo. It is never shown as zero or counted in an average. Only a balance that the file gives in no year at all, such as debt, is taken as nil.
* **Past cash flow:** the operating cash flow the company published. Without a published figure it stays blank, and so does free cash flow, which is operating cash flow less capital spending.

## What uploads assume

The results page, the workbook and the memo list each of these when it applies:

* **Currency:** read from the file. If the file names none, rupees are assumed, or US dollars when the accounts use US GAAP wording.
* **Unit:** read from the file's titles, headings and notes, such as "Rs in lakhs". It is never assumed: when a file does not clearly state one unit, no valuation is run until it is given. The upload page asks for it, the API takes it in the `unit` field (`full`, `thousands`, `lakhs`, `millions`, `crores` or `billions`) and the command line in `--unit`. `currency` works the same way. The reports say when either was chosen for the run rather than read from the file.
* **Share count:** not read from the file. 10 shares are assumed, counted in the same unit as the amounts, so the value per share depends directly on it.
* **Sales growth:** the yearly growth from the first year with sales to the last reported year, repeated in each of the five forecast years, but never more than 35%, the limit that listed companies have too. The notes give the measured growth when the limit applies. The limit is our assumption. A valuer can set another rate, up to 60%, with a reason. If growth cannot be measured, 10% is assumed.
* **Margins, days and capital spending:** gross and operating margin are those of the last three reported years added together. Receivable, inventory and payable days and capital spending are those of all reported years added together. A year with few sales therefore counts for little, so the first sales of a start-up do not decide its forecast.
* **Interest:** if the file gives interest on several lines, such as "Finance costs" and "Interest on lease liabilities", all of them count, and a total and its parts count once. Where a line may only repeat part of another, the reading that leads to the stated profit before tax is taken. Interest the company earns on deposits is not a cost. The rate is each year's interest over the average of the debt at the start and at the end of that year, all reported years added together. With only one year of balances, the debt at the end of the year is used. If the file gives debt but no interest, 9% is assumed. The forecast charges the rate on the debt at the start of each year. It affects net profit. The value of the company changes only if interest turns the operating profit of a year into a loss, because that year then pays no tax.
* **Depreciation:** the same rule as for listed companies ("Depr %" above), so equipment bought during a year counts for half of it. Depreciation the fixed assets cannot explain is taken off the operating margin, and the notes give the amount. With only one year of balances, 10% a year is assumed.
* **Bull and Bear cases:** sales growth 3 points a year higher or lower than in the Base case, margins 2 points and capital spending 1 point better or worse. If the operating margin is negative, faster growth only makes the losses larger, so all three cases use the same sales growth and the notes say so. Losses are not assumed to end, so such a company usually has a negative value.
* **Discount rate and long-term growth:** standard inputs (risk-free rate 6.5%, equity risk premium 7%, beta 0.90, cost of debt 9%, debt 20% of capital, growth 5%) unless the valuer sets them with a reason.
