# SafeFlow

Investigate suspicious transfers, trace connected accounts and employee activity, and send cases for a second review.

[Open SafeFlow](https://ledger-sigma-gules.vercel.app/sign-in) · [Bank simulator](https://ledger-sigma-gules.vercel.app/bank) · [API docs](https://smarthorizon.onrender.com/docs)

## Review a payment file

1. Sign in as **Senior Investigator**. Choose **Import payments** → **Try sample files** → **Analyse payments**.
2. Open `SF-104`. Check the employee's unassigned account view, the beneficiary change and the subsequent transfers. Select **Run investigation** to see the evidence and model factors.
3. Add notes, choose **Send to manager** and select **Download PDF**. Return to **File review** and select **Invite manager**.
4. In a separate browser session, sign in as **Compliance Manager**. Enter the single-use code in **File review** within 10 minutes. Open **Review requests** to approve or return the case. The code grants access to the entire import.
5. Export any reports you need and choose **Delete import** in the investigator session.

Use the [payment template](frontend/public/examples/payments.csv) and optional [employee events](frontend/public/examples/activity.csv) or upload a single-sheet XLSX. Check the column mapping and correct any flagged rows. Each file can contain up to 1,000 data rows and 2 MB. Amounts are in INR. Timestamps without an offset use IST.

Use synthetic or anonymised data only. Files go to the API. Reviews stay in memory for up to two hours or until the API restarts, including when PostgreSQL is enabled. Run one API worker. Imported cases use local reports. Approvals record decisions within SafeFlow.

For a simulator case, run **Auto-Play All 4 Hops** in the bank simulator and select **Inspect Graph**.

## Run with Docker

Run `docker compose up --build` and open [SafeFlow locally](http://127.0.0.1:3000/sign-in). Check [API readiness](http://127.0.0.1:8000/ready). SQLite demo data stays in a named volume.

For a separate installation per organisation, set `POSTGRES_PASSWORD` (random alphanumeric), `AUTH_SECRET`, `SAFEFLOW_ADMIN_EMAIL` and `SAFEFLOW_ADMIN_PASSWORD` (12+ characters) in a local, untracked `.env`. Run `docker compose -f compose.yaml -f compose.postgres.yaml up --build`. A fresh database starts with one administrator. Create investigator and manager accounts under **User Directory**. Public simulator and ledger routes are disabled.

To migrate an existing SQLite store, stop writes, back up the database and point `DATABASE_URL` at an empty PostgreSQL database. From the backend environment run `python postgres_store.py path/to/horizon.db` before starting the API. Migration preserves existing users and credentials, including any demo accounts.

## Run locally

Use Python 3.12 and Node.js 22.12 or later. Start each terminal from the repository root.

**API**

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn main:app --port 8000
```

In Windows PowerShell, activate the environment with `.venv\Scripts\Activate.ps1`.

**Web app**

```bash
cd frontend
npm ci
npm run dev
```

Open the local URL printed by Vite. The API loads the included XGBoost model and seeds SQLite on first start. The simulator and local report generator work without external keys.

For a hosted instance, set `VITE_API_URL` before building the frontend and configure `CORS_ORIGINS` and `AUTH_SECRET` on the API. Use demo data only. Set `GEMINI_API_KEY` for optional generated summaries. Leave `MONGO_URI` empty to use SQLite.

## Checks

Run `python -m pytest -q` in the activated backend environment. In the frontend directory run `npx tsc --noEmit` and `npm run build`.

## Reproduce the model checks

From `backend`, run these commands with a labelled PaySim CSV.

```bash
python benchmark.py path/to/paysim.csv
python train_import_model.py path/to/paysim.csv
```

[Compare four approaches](backend/models/comparison.json) · [File model results](backend/models/import-results.json)

A score of 50/100 or a payment, network or employee alert opens a case. Investigators can open any payment manually. **Model review** prioritises transfers from 22/100 and other payments from 8.2/100. Select the checkbox to include lower-scoring transfers.

The model was checked on 5,688 simulated PaySim payments split into six files, resetting history between uploads. This exploratory check reuses the comparison period. It excludes case rules and employee alerts.

| Model review | False alerts | Missed frauds | Precision | Recall |
| --- | ---: | ---: | ---: | ---: |
| Prioritised | 115 | 975 | 84.6% | 39.4% |
| Wider | 480 | 383 | 71.8% | 76.2% |

These numbers have not been validated on real payments.
