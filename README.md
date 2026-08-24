# S&P 500 Mean Reversion Scanner

One GitHub Actions job, once a day, after the US close. No API key, no chunking.

## Repo layout

```
scanner.py
requirements.txt
.github/workflows/daily-scan.yml
```

## Setup (about 15 minutes)

**1. Create the repo**

New GitHub repo → upload the three files above, keeping the `.github/workflows/` path exactly.

**2. Create the Google Sheet**

New sheet, rename the first tab to `Results`. Grab the ID from the URL:
`docs.google.com/spreadsheets/d/`**`THIS_PART`**`/edit`

**3. Create a service account**

- console.cloud.google.com → new project
- Enable the **Google Sheets API**
- Credentials → Create credentials → Service account
- On the service account → Keys → Add key → JSON → download it
- Open the JSON, copy the `client_email` value
- Back in your Sheet: Share → paste that email → Editor

**4. Add two repo secrets**

Repo → Settings → Secrets and variables → Actions → New repository secret:

| Name | Value |
|---|---|
| `GOOGLE_SHEET_ID` | the ID from step 2 |
| `SERVICE_ACCOUNT_JSON` | the entire contents of the JSON file, pasted as-is |

**5. Test it**

Actions tab → "Daily S&P 500 scan" → Run workflow. Takes 10–15 minutes. Watch the log, then check your Sheet.

After that it runs itself every weekday at 22:00 UTC. Change the `cron` line to adjust.

## Reading the output

| Column | Meaning |
|---|---|
| `% of 200d MA` | 100 = sitting exactly on the 200-day average |
| `RSI` | Wilder's 14-day |
| `Days to earnings` | calendar days to next report |
| `>5% move 10d` | any single-day move over 5% in the last 10 sessions |
| `Score` | points earned |
| `Max auto` | 90 — see below |
| `Flags` | anything the scan could not verify |

## Why the score maxes at 90, not 100

Your framework allocates 10 points to *decline origin* — classifying the drop as
SENTIMENT/MACRO rather than FUNDAMENTAL. That is a judgment call about *why* a
stock fell, and no price feed can make it. The scanner does not guess at it, so
the top achievable automated score is 90. Those 10 points are yours to add by
hand after you read the news.

Two more places the scan is thinner than the spec, both flagged in the output
rather than papered over:

- **`>5% move 10d`** is a price proxy. It sees that a large move happened; it
  cannot tell you whether the cause was earnings, guidance, FDA, an M&A rumour,
  or nothing at all. Treat a `yes` as "go read the news", not as a verdict.
- **Earnings dates and beta** come from Yahoo and are occasionally missing or
  stale. When missing you get `DATA N/A` in the flags column and zero points for
  that line, never an estimate.

Anything with a flag deserves a look before it deserves money.

## Tuning

Everything adjustable sits in the config block at the top of `scanner.py` —
RSI bounds, the 200d MA floor, dollar-volume minimum, the reporting cutoff.

`MIN_SCORE_TO_REPORT = 40` controls how much lands in the Sheet. Raise it to 60
if the list is noisy.

## A note on the strategy itself

Jegadeesh and Lehmann documented short-horizon reversals in US equities using
data through the late 1980s. The effect has been public for thirty-five years,
and published anomalies tend to decay once they are widely traded — transaction
costs and the spread eat a meaningful share of a 1–3% target move. Two winning
trades is a sample too small to distinguish a working edge from a coin that came
up heads twice.

Worth paper-trading the signals for a few months and comparing the result against
buying and holding the index over the same window, before sizing up. Nothing here
is financial advice.
