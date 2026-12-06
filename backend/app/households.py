"""Portfele (gospodarstwa) użytkowników i domyślne kategorie wydatków.

Dzięki temu modułowi czysta baza (np. po `docker compose down -v`) działa bez ręcznego SQL:
kategorie domyślne powstają przy starcie backendu, a portfel osobisty przy rejestracji
(lub przy pierwszym wydatku, jeśli konto powstało wcześniej).
"""

from typing import Optional

from app.models.category import Category
from app.models.household import Household
from app.models.household_member import HouseholdMember
from app.models.user import User
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

# Ta sama lista co w database/migrations/003_default_categories.sql: (slug, nazwa, ikona, kolejność)
DEFAULT_CATEGORIES = [
    ("jedzenie", "Jedzenie na mieście", "utensils", 1),
    ("zakupy-spozywcze", "Zakupy spożywcze", "cart", 2),
    ("transport", "Transport", "car", 3),
    ("rozrywka", "Rozrywka", "film", 4),
    ("rachunki", "Rachunki i opłaty", "bolt", 5),
    ("mieszkanie", "Mieszkanie", "home", 6),
    ("zdrowie", "Zdrowie", "heart", 7),
    ("ubrania", "Ubrania", "shirt", 8),
    ("edukacja", "Edukacja", "book", 9),
    ("podroze", "Podróże", "plane", 10),
    ("prezenty", "Prezenty", "gift", 11),
    ("inne", "Inne", "dots", 12),
]

PERSONAL_HOUSEHOLD_NAME = "Portfel osobisty"


def ensure_default_categories(db: Session) -> int:
  """Dodaje brakujące systemowe kategorie wydatków; istniejących nie zmienia. Zwraca liczbę dodanych."""
  existing = {
      slug
      for (slug,) in db.query(Category.slug).filter(
          Category.is_system.is_(True),
          Category.user_id.is_(None),
          Category.household_id.is_(None),
          Category.type == "Expense",
      )
  }
  missing = [item for item in DEFAULT_CATEGORIES if item[0] not in existing]
  for slug, name, icon, sort_order in missing:
    # is_active ustawiane jawnie — domyślna wartość serwera to tekst "true", którego SQLite (testy) nie traktuje jak prawdy
    db.add(
        Category(
            name=name, slug=slug, icon=icon, type="Expense", is_system=True, is_active=True, sort_order=sort_order
        )
    )
  if missing:
    db.commit()
  return len(missing)


def create_personal_household(db: Session, user: User) -> int:
  """Tworzy portfel osobisty użytkownika (gospodarstwo + członkostwo właściciela). Commit robi wywołujący."""
  household = Household(name=PERSONAL_HOUSEHOLD_NAME, currency="PLN", is_personal=True)
  db.add(household)
  db.flush()
  db.add(HouseholdMember(household_id=household.id, user_id=user.id, role="Owner"))
  user.personal_household_id = household.id
  db.flush()
  return household.id


def get_personal_household_id(db: Session, user: User) -> int:
  """Id portfela osobistego; konta sprzed tej zmiany dostają portfel przy pierwszym użyciu."""
  if user.personal_household_id is not None:
    return user.personal_household_id
  return create_personal_household(db, user)


def resolve_household_id(db: Session, user: User, household_id: Optional[int]) -> int:
  """Portfel dla nowego wpisu: domyślnie osobisty, a podany jawnie tylko wtedy, gdy użytkownik do niego należy."""
  personal_id = get_personal_household_id(db, user)
  if household_id is None or household_id == personal_id:
    return personal_id
  is_member = (
      db.query(HouseholdMember.id)
      .filter(
          HouseholdMember.household_id == household_id,
          HouseholdMember.user_id == user.id,
          HouseholdMember.left_at.is_(None),
      )
      .first()
  )
  if not is_member:
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Nie masz dostępu do tego portfela.")
  return household_id
