from app.database import Base
from sqlalchemy import BigInteger, Boolean, Column, DateTime, ForeignKey, Integer, func


class UserSettings(Base):
  """Ustawienia pulpitu użytkownika — które karty są widoczne."""

  __tablename__ = "user_settings"

  # Wariant Integer dla SQLite (testy), żeby klucz był nadawany automatycznie
  id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, index=True)
  user_id = Column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
  show_month_comparison = Column(Boolean, nullable=False, default=True, server_default="true")
  show_daily_budget = Column(Boolean, nullable=False, default=True, server_default="true")
  show_expense_calendar = Column(Boolean, nullable=False, default=True, server_default="true")
  updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())