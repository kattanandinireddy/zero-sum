from datetime import datetime
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from pathlib import Path
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.ledger import (
    AccountNotFoundError,
    InsufficientFundsError,
    LedgerError,
    transfer,
)
from app.models import Account, Entry

app = FastAPI(title="Zero-Sum Ledger")
@app.get("/", include_in_schema=False)
def home():
    return FileResponse(Path(__file__).parent / "index.html")

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class AccountCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    account_type: Literal["user", "system"] = "user"


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    account_type: str
    balance_paise: int
    created_at: datetime


class TransferCreate(BaseModel):
    from_account_id: int = Field(gt=0)
    to_account_id: int = Field(gt=0)
    amount_paise: int = Field(gt=0)
    idempotency_key: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=255)


class EntryOut(BaseModel):
    account_id: int
    amount_paise: int


class TransferOut(BaseModel):
    id: int
    idempotency_key: str
    description: str
    created_at: datetime
    entries: list[EntryOut]


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/accounts", response_model=list[AccountOut])
def list_accounts(db: Session = Depends(get_db)):
    return db.scalars(select(Account).order_by(Account.id)).all()


@app.post("/accounts", response_model=AccountOut, status_code=201)
def create_account(payload: AccountCreate, db: Session = Depends(get_db)):
    account = Account(name=payload.name, account_type=payload.account_type)
    db.add(account)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Account name already exists")
    db.refresh(account)
    return account


@app.get("/accounts/{account_id}", response_model=AccountOut)
def get_account(account_id: int, db: Session = Depends(get_db)):
    account = db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return account


@app.post("/transfers", response_model=TransferOut)
def create_transfer(payload: TransferCreate, db: Session = Depends(get_db)):
    try:
        tx = transfer(
            db,
            from_account_id=payload.from_account_id,
            to_account_id=payload.to_account_id,
            amount_paise=payload.amount_paise,
            idempotency_key=payload.idempotency_key,
            description=payload.description,
        )
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except InsufficientFundsError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except LedgerError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return TransferOut(
        id=tx.id,
        idempotency_key=tx.idempotency_key,
        description=tx.description,
        created_at=tx.created_at,
        entries=[
            EntryOut(account_id=entry.account_id, amount_paise=entry.amount_paise)
            for entry in tx.entries
        ],
    )


@app.get("/ledger/check")
def check_zero_sum(db: Session = Depends(get_db)):
    total = db.scalar(select(func.coalesce(func.sum(Entry.amount_paise), 0)))
    return {"entries_sum_paise": total, "balanced": total == 0}