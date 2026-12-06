from decimal import Decimal

import pytest
from app.routers.finances import get_next_month, month_trend, slugify
from app.schemas.auth import DashboardSettings
from app.schemas.finances import CategoryCreate, LimitUpdate
from pydantic import ValidationError


def test_limit_update_validation():
  assert LimitUpdate(limit_amount="500.50", household_id=1).limit_amount == Decimal("500.50")
  # Limit musi być dodatni, mieć najwyżej 2 miejsca po przecinku i mieścić się w decimal(12, 2)
  for bad in ("0", "-10", "10.555", "12345678901.00"):
    with pytest.raises(ValidationError):
      LimitUpdate(limit_amount=bad, household_id=1)


def test_slugify():
  assert slugify("Kawa i słodycze") == "kawa-i-slodycze"
  assert slugify("  Żółć & Łódź!! ") == "zolc-lodz"
  assert slugify("???") == "kategoria"


def test_category_create_validation():
  assert CategoryCreate(name="  Kawa  ", color="#A1b2C3").name == "Kawa"
  for bad in ("", "   ", "x" * 101):
    with pytest.raises(ValidationError):
      CategoryCreate(name=bad, color="#3b6ff5")
  # Kolor tylko w formacie #RRGGBB
  for bad in ("", "red", "#fff", "#12345g", "3b6ff5", "#3b6ff5;"):
    with pytest.raises(ValidationError):
      CategoryCreate(name="Kawa", color=bad)


def test_get_next_month():
  assert get_next_month(2026, 11) == (2026, 12)
  assert get_next_month(2026, 12) == (2027, 1)


def test_month_trend():
  assert month_trend(112, 100) == 12.0
  assert month_trend(80, 100) == -20.0
  # Brak wydatków w poprzednim miesiącu = brak danych, a nie dzielenie przez zero
  assert month_trend(50, 0) is None


def test_dashboard_settings_defaults():
  # Nowe konto bez zapisanych ustawień widzi wszystkie karty
  assert DashboardSettings().model_dump() == {
      "showMonthComparison": True, "showDailyBudget": True, "showExpenseCalendar": True,
  }
  with pytest.raises(ValidationError):
    DashboardSettings(showDailyBudget="nie")
