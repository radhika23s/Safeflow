# SafeFlow

Investigate suspicious transfers, trace connected accounts and employee activity, and send cases for a second review.

[Open SafeFlow](https://ledger-sigma-gules.vercel.app/sign-in) · [Bank simulator](https://ledger-sigma-gules.vercel.app/bank) · [API docs](https://smarthorizon.onrender.com/docs)

## Try a case

1. Select **Senior Investigator** on the sign-in page and choose **Sign In**.
2. In **Cases**, open `FC-20260904-STR01` on a fresh database. For a new case, open the **Bank simulator**, run **Auto-Play All 4 Hops** and select **Inspect Graph**.
3. Choose **Run investigation**. Review the model score, network activity and employee alerts. Add decision notes and select **Send to manager**.
4. Sign in as **Compliance Manager**. Open **Approvals** → **Review case** and approve the block request or return it for review.
5. In **Reports**, select **Export** to save the draft as a text file.

The demo uses simulated payments. Approval records a case decision. Reports are drafts for review.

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

To evaluate a new model with your own labelled PaySim CSV, run `python train_enhanced_model.py path/to/paysim.csv --output candidate-model` in the backend directory. The new directory contains the classifier and test metrics. The running app keeps its existing model.
