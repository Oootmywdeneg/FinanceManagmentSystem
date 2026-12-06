from datetime import date

import pytest
from app.database import Base
from app.households import DEFAULT_CATEGORIES, create_personal_household, ensure_default_categories
from app.models import (  # noqa: F401 — import rejestruje tabele w Base.metadata
    category,
    exchange_rate,
    household,
    household_invitation,
    household_member,
    receipt,
    receipt_item,
    recurring_subscription,
    refresh_token,
    settlement,
    transaction,
    transaction_split,
    user,
    user_profile,
)
from app.models.category import Category
from app.models.household import Household
from app.models.household_member import HouseholdMember
from app.models.transaction import Transaction
from app.models.user import User
from app.routers.finances import create_expense, list_expense_categories
from app.schemas.finances import ExpenseCreate
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.fixture
def db():
  # Czysta baza w pamięci — odpowiednik `docker compose down -v`
  engine = create_engine("sqlite:///:memory:")
  Base.metadata.create_all(bind=engine)
  with Session(engine) as session:
    yield session


def make_user(db, email, with_wallet=True):
  new_user = User(email=email, password_hash="x", first_name="Test")
  db.add(new_user)
  db.flush()
  if with_wallet:
    create_personal_household(db, new_user)
  db.commit()
  return new_user


def expense(category_id, household_id=None):
  return ExpenseCreate(
      amount=25.5, category_id=category_id, transaction_date=date(2026, 12, 1), household_id=household_id
  )


def test_default_categories_added_once(db):
  assert ensure_default_categories(db) == len(DEFAULT_CATEGORIES)
  # Drugi start backendu niczego nie dubluje
  assert ensure_default_categories(db) == 0
  slugs = [slug for (slug,) in db.query(Category.slug).filter(Category.is_system.is_(True))]
  assert sorted(slugs) == sorted(item[0] for item in DEFAULT_CATEGORIES)


def test_registration_wallet_is_personal_and_owned(db):
  new_user = make_user(db, "anna@example.com")
  wallet = db.get(Household, new_user.personal_household_id)
  assert wallet is not None and wallet.is_personal
  member = db.query(HouseholdMember).filter(HouseholdMember.user_id == new_user.id).one()
  assert member.household_id == wallet.id
  assert member.role == "Owner"


def test_new_user_adds_expense_on_clean_db(db):
  ensure_default_categories(db)
  new_user = make_user(db, "anna@example.com")

  categories = list_expense_categories(db=db, current_user=new_user)
  assert len(categories) == len(DEFAULT_CATEGORIES)

  result = create_expense(expense(categories[0].id), db=db, current_user=new_user)
  tx = db.get(Transaction, result["transaction_id"])
  assert tx.household_id == new_user.personal_household_id
  assert tx.user_id == new_user.id


def test_user_without_wallet_gets_one_on_first_expense(db):
  # Konto założone przed tą zmianą (bez portfela osobistego)
  ensure_default_categories(db)
  old_user = make_user(db, "stary@example.com", with_wallet=False)
  assert old_user.personal_household_id is None

  category_id = db.query(Category.id).first()[0]
  create_expense(expense(category_id), db=db, current_user=old_user)
  assert old_user.personal_household_id is not None


def test_expense_rejects_other_users_wallet(db):
  ensure_default_categories(db)
  anna = make_user(db, "anna@example.com")
  bartek = make_user(db, "bartek@example.com")
  category_id = db.query(Category.id).first()[0]

  with pytest.raises(HTTPException) as error:
    create_expense(expense(category_id, household_id=bartek.personal_household_id), db=db, current_user=anna)
  assert error.value.status_code == 403
  assert db.query(Transaction).count() == 0


def test_expense_allows_shared_wallet_member(db):
  ensure_default_categories(db)
  anna = make_user(db, "anna@example.com")
  shared = Household(name="Mieszkanie", is_personal=False)
  db.add(shared)
  db.flush()
  db.add(HouseholdMember(household_id=shared.id, user_id=anna.id, role="Member"))
  db.commit()
  category_id = db.query(Category.id).first()[0]

  result = create_expense(expense(category_id, household_id=shared.id), db=db, current_user=anna)
  assert db.get(Transaction, result["transaction_id"]).household_id == shared.id


def test_expense_rejects_other_users_category(db):
  anna = make_user(db, "anna@example.com")
  bartek = make_user(db, "bartek@example.com")
  # Aktywna kategoria Bartka — Anna dostaje 404, bo kategoria nie jest jej, a nie dlatego, że jest nieaktywna
  own = Category(user_id=bartek.id, name="Kawa", slug="kawa", type="Expense", is_active=True)
  db.add(own)
  db.commit()

  with pytest.raises(HTTPException) as error:
    create_expense(expense(own.id), db=db, current_user=anna)
  assert error.value.status_code == 404
  assert db.query(Transaction).count() == 0
