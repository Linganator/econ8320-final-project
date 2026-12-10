# Are paychecks keeping up? A US labor market dashboard

Econ 8320 semester project. A Streamlit dashboard that tracks the US labor market and asks one question: **are workers' paychecks keeping up with prices and productivity?**

Data comes from the U.S. Bureau of Labor Statistics (BLS) Public Data API. A GitHub Actions workflow pulls new data every month and commits it to this repository, which redeploys the dashboard.

**Live dashboard:** https://econ8320-final-project-nvptr7ok6vret2nnahgckz.streamlit.app/

## What the dashboard shows

- **Headline numbers:** latest payrolls, unemployment rate, average hourly earnings, 12-month inflation and real (inflation-adjusted) hourly pay growth, each compared with the previous published month.
- **Labor market:** nonfarm employment, the unemployment rate, the monthly change in payrolls, the labor force participation rate and average weekly hours.
- **Real wages:** hourly earnings against consumer prices (both indexed to 100), and real hourly earnings growth over 12 months.
- **Pay vs. productivity:** 12-month growth in compensation (nominal and real) next to 4-quarter growth in labor productivity.
- **Explore the data:** pick any series, chart it, view the table and download the rows as CSV.

A date-range slider filters every chart.

## Data series

| Series | BLS ID | Release | Frequency | Units |
| --- | --- | --- | --- | --- |
| Total nonfarm employment | CES0000000001 | Jobs report | Monthly | Thousands, seasonally adjusted |
| Unemployment rate | LNS14000000 | Jobs report | Monthly | Percent, seasonally adjusted |
| Labor force participation rate | LNS11300000 | Jobs report | Monthly | Percent, seasonally adjusted |
| Average hourly earnings, total private | CES0500000003 | Jobs report | Monthly | Dollars, seasonally adjusted |
| Average weekly hours, total private | CES0500000002 | Jobs report | Monthly | Hours, seasonally adjusted |
| CPI-U, all items | CUUR0000SA0 | Consumer Price Index | Monthly | Index 1982-84=100, not seasonally adjusted |
| Employment Cost Index, total compensation, civilian | CIU1010000000000A | Employment Cost Index | Quarterly | 12-month % change, not seasonally adjusted |
| Nonfarm business labor productivity | PRS85006092 | Productivity and Costs | Quarterly | % change from prior quarter at an annual rate, seasonally adjusted |

The jobs report is the monthly Employment Situation release.

The collector pulls from January 2023 so that 12-month changes are available from January 2024, the first month the dashboard shows.

## Repository layout

```
collect.py                         pulls the eight series from the BLS API and updates the CSV
app.py                             the Streamlit dashboard (reads the CSV only, never calls the API)
data/bls_data.csv                  tidy data: date, series_id, series_name, value
data/metadata.json                 when the data was last checked
.github/workflows/update_data.yml  monthly GitHub Actions job that runs collect.py and commits the data
.streamlit/config.toml             dashboard theme
tests/test_collect.py              offline tests for the collector
requirements.txt                   pinned package versions
```

## Run it on your computer

You need Python 3.12 or newer and a free BLS API key ([register here](https://data.bls.gov/registrationEngine/); the key arrives by email).

```bash
git clone https://github.com/<your-username>/<your-repo>.git
cd <your-repo>
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

export BLS_API_KEY="your-key"      # Windows PowerShell: $env:BLS_API_KEY="your-key"
python collect.py                  # creates or updates data/bls_data.csv
streamlit run app.py               # opens the dashboard in your browser
```

Without a key, `collect.py` falls back to the unregistered API, which allows 25 requests a day per IP address. On shared machines (GitHub Actions runners, cloud workspaces) other users often use up that limit first, and the API answers "daily threshold ... has been reached", so use a key there.

To run the tests: `pip install pytest` and then `pytest`.

## Set up the monthly update on GitHub

1. Push this folder to a new GitHub repository.
2. Add your API key as a secret: **Settings → Secrets and variables → Actions → New repository secret**, name `BLS_API_KEY`.
3. Run the workflow once by hand: **Actions → Update BLS data → Run workflow**. It creates `data/bls_data.csv` and commits it.

After that it runs by itself at 15:00 UTC on the 15th of each month, when the jobs report and CPI for the prior month are usually out. Use **Run workflow** any time a release comes out late. Each run commits `data/metadata.json`, which keeps the repository active so GitHub does not pause the schedule.

If the commit step fails with a permission error, go to **Settings → Actions → General → Workflow permissions** and choose **Read and write permissions**.

## Deploy on Streamlit Community Cloud

1. Sign in at [share.streamlit.io](https://share.streamlit.io) with your GitHub account.
2. **Create app**, pick this repository, branch `main` and main file `app.py`.
3. Under **Advanced settings**, choose Python 3.12 or newer (3.13 is tested), then **Deploy**.

Every commit the workflow pushes redeploys the app with the new data.

## Notes on the data

- **October 2025 is missing for CPI, the unemployment rate and the participation rate.** BLS could not collect those data during the federal government shutdown and will not collect them later. The API returns a dash for those months; `collect.py` skips them and the charts show a gap. The 12-month CPI change for October 2026 is missing for the same reason.
- **The ECI series is already a 12-month percent change**, so the dashboard uses it as published.
- **Productivity is published as a quarterly change at an annual rate.** To compare it with the ECI's 12-month change, the dashboard turns each quarter back into a plain quarterly change and chains the last four quarters. Because published rates are rounded to one decimal, the result can differ from BLS's own 4-quarter figure by about 0.1 point.
- **Real compensation** deflates the ECI by CPI-U inflation for the quarter's last month; **real hourly earnings growth** deflates average hourly earnings growth by CPI-U inflation over the same 12 months.
- **Quarterly values are dated to the quarter's last month** (Q1 = March), the month the ECI refers to.
- **Revisions:** each run pulls the full history again and the newest value replaces the stored one, so BLS revisions flow into the CSV.
