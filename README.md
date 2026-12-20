# Zero-Sum Ledger

A double-entry payment ledger built with FastAPI, PostgreSQL, and SQLAlchemy. Includes a minimal HTML dashboard to create accounts, run transfers, and verify ledger integrity live.

## Core Rules
- **Double-entry zero-sum:** Every transfer writes a debit (-amount) and credit (+amount) in an atomic transaction. The sum of all entries always equals 0.
- **Whole integer minor units:** Balances and entries are stored in paise to avoid floating-point rounding errors.
- **Idempotency:** Each transfer requires a unique idempotency_key so retried requests return the original receipt instead of charging twice.
- **Concurrency safety:** Transfers lock account rows in sorted ID order (ORDER BY id + FOR UPDATE) to prevent race conditions and deadlocks.

## Tech Stack
- Python, FastAPI, Uvicorn
- PostgreSQL, SQLAlchemy
- Pytest (multi-threaded concurrency tests)

## Run Locally
1. Install dependencies:
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
2. Start the server:
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8001
3. Open http://127.0.0.1:8001/ in your browser.

## Run Tests
.\.venv\Scripts\python.exe -m pytest -v
