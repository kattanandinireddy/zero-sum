from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from sqlalchemy import func, select

from app.db import SessionLocal
from app.ledger import InsufficientFundsError, transfer
from app.models import Account, Entry


def _setup_pair(initial_alice_paise: int, initial_bob_paise: int = 0):
    tag = uuid4().hex[:8]
    with SessionLocal() as db:
        sys_acc = Account(name=f"sys_{tag}", account_type="system")
        alice = Account(name=f"alice_{tag}", account_type="user")
        bob = Account(name=f"bob_{tag}", account_type="user")
        db.add_all([sys_acc, alice, bob])
        db.commit()
        sys_id, alice_id, bob_id = sys_acc.id, alice.id, bob.id

        if initial_alice_paise > 0:
            transfer(
                db,
                from_account_id=sys_id,
                to_account_id=alice_id,
                amount_paise=initial_alice_paise,
                idempotency_key=f"seed-a-{tag}",
            )
        if initial_bob_paise > 0:
            transfer(
                db,
                from_account_id=sys_id,
                to_account_id=bob_id,
                amount_paise=initial_bob_paise,
                idempotency_key=f"seed-b-{tag}",
            )

    return tag, alice_id, bob_id


def test_concurrent_double_spend_blocked():
    tag, alice_id, bob_id = _setup_pair(initial_alice_paise=50000)
    barrier = Barrier(5, timeout=5)

    def attempt(i: int) -> str:
        with SessionLocal() as db:
            barrier.wait()
            try:
                transfer(
                    db,
                    from_account_id=alice_id,
                    to_account_id=bob_id,
                    amount_paise=40000,
                    idempotency_key=f"ds-{tag}-{i}",
                )
                return "ok"
            except InsufficientFundsError:
                db.rollback()
                return "insufficient"

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(attempt, range(5)))

    assert results.count("ok") == 1
    assert results.count("insufficient") == 4

    with SessionLocal() as db:
        assert db.get(Account, alice_id).balance_paise == 10000
        assert db.get(Account, bob_id).balance_paise == 40000


def test_concurrent_same_idempotency_key_charges_once():
    tag, alice_id, bob_id = _setup_pair(initial_alice_paise=50000)
    shared_key = f"retry-{tag}"
    barrier = Barrier(5, timeout=5)

    def retry(_: int) -> int:
        with SessionLocal() as db:
            barrier.wait()
            tx = transfer(
                db,
                from_account_id=alice_id,
                to_account_id=bob_id,
                amount_paise=10000,
                idempotency_key=shared_key,
            )
            return tx.id

    with ThreadPoolExecutor(max_workers=5) as pool:
        tx_ids = list(pool.map(retry, range(5)))

    assert len(set(tx_ids)) == 1

    with SessionLocal() as db:
        assert db.get(Account, alice_id).balance_paise == 40000
        assert db.get(Account, bob_id).balance_paise == 10000


def test_concurrent_opposite_transfers_no_deadlock():
    tag, alice_id, bob_id = _setup_pair(
        initial_alice_paise=50000, initial_bob_paise=50000
    )
    barrier = Barrier(10, timeout=5)

    def send_one(i: int) -> int:
        sender_id, receiver_id = (
            (alice_id, bob_id) if i % 2 == 0 else (bob_id, alice_id)
        )
        with SessionLocal() as db:
            barrier.wait()
            tx = transfer(
                db,
                from_account_id=sender_id,
                to_account_id=receiver_id,
                amount_paise=1000,
                idempotency_key=f"opp-{tag}-{i}",
            )
            return tx.id

    with ThreadPoolExecutor(max_workers=10) as pool:
        tx_ids = list(pool.map(send_one, range(10)))

    assert len(set(tx_ids)) == 10

    with SessionLocal() as db:
        assert db.get(Account, alice_id).balance_paise == 50000
        assert db.get(Account, bob_id).balance_paise == 50000


def test_ledger_zero_sum_and_balances_match_entries():
    with SessionLocal() as db:
        total = db.scalar(select(func.coalesce(func.sum(Entry.amount_paise), 0)))
        assert total == 0

        for account in db.scalars(select(Account)).all():
            computed = db.scalar(
                select(func.coalesce(func.sum(Entry.amount_paise), 0)).where(
                    Entry.account_id == account.id
                )
            )
            assert account.balance_paise == computed