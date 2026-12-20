from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Account, Entry, Transaction


class LedgerError(Exception):
    pass


class AccountNotFoundError(LedgerError):
    pass


class InsufficientFundsError(LedgerError):
    pass


def transfer(
    db: Session,
    *,
    from_account_id: int,
    to_account_id: int,
    amount_paise: int,
    idempotency_key: str,
    description: str = "",
) -> Transaction:
    # Step 1: Sanity check the request
    if amount_paise <= 0:
        raise LedgerError("Transfer amount must be positive")
    if from_account_id == to_account_id:
        raise LedgerError("Cannot transfer to the same account")
    if not idempotency_key.strip():
        raise LedgerError("Idempotency key is required")

    # Step 2: Check if this receipt key was already used (fast path)
    existing = db.scalar(
        select(Transaction).where(Transaction.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return existing

    # Step 3: Lock both account rows in ascending ID order (prevents deadlocks)
    locked_accounts = db.scalars(
        select(Account)
        .where(Account.id.in_([from_account_id, to_account_id]))
        .order_by(Account.id)
        .with_for_update()
    ).all()
    accounts_by_id = {acc.id: acc for acc in locked_accounts}

    # Re-check in case an identical retry finished while we waited on the lock
    existing = db.scalar(
        select(Transaction).where(Transaction.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return existing

    sender = accounts_by_id.get(from_account_id)
    receiver = accounts_by_id.get(to_account_id)
    if sender is None or receiver is None:
        raise AccountNotFoundError("Sender or receiver account not found")

    # Step 4: Check sender's balance while holding the lock
    if sender.account_type == "user" and sender.balance_paise < amount_paise:
        raise InsufficientFundsError(
            f"Account '{sender.name}' has {sender.balance_paise} paise, needs {amount_paise}"
        )

    # Step 5 & 6: Write all 5 changes and commit together (catch duplicate-key races)
    try:
        tx = Transaction(idempotency_key=idempotency_key, description=description)
        db.add(tx)
        db.flush()  # grabs tx.id inside this open transaction (not committed yet)

        db.add_all(
            [
                Entry(transaction_id=tx.id, account_id=sender.id, amount_paise=-amount_paise),
                Entry(transaction_id=tx.id, account_id=receiver.id, amount_paise=amount_paise),
            ]
        )
        sender.balance_paise -= amount_paise
        receiver.balance_paise += amount_paise
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(Transaction).where(Transaction.idempotency_key == idempotency_key)
        )
        if existing is not None:
            return existing
        raise

    db.refresh(tx)
    return tx