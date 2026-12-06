import logging

from app import config
from app.database import Base, engine
from app.households import ensure_default_categories
from app.models import category, household, receipt, recurring_subscription, refresh_token, transaction, user, user_profile, user_settings, exchange_rate, transaction_split, receipt_item, settlement, household_member, household_invitation
from app.routers import auth, finances
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

# Logi aplikacji (zdarzenia logowania, rejestracji, blokad) trafiają na stdout -> `docker compose logs backend`
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

# Automatycznie tworzy brakujące tabele w PostgreSQL
Base.metadata.create_all(bind=engine)

app = FastAPI(title="Finance Management API", version="1.0.0")


@app.on_event("startup")
def on_startup():
  """Przy starcie serwera dodaje brakujące kategorie domyślne oraz dolicza zaległe subskrypcje cykliczne."""
  try:
    with Session(engine) as db:
      added = ensure_default_categories(db)
      if added:
        logging.getLogger("app.categories").info("Dodano %s domyślnych kategorii wydatków", added)
  except Exception as exc:
    logging.getLogger("app.categories").warning("Nie udało się dodać kategorii domyślnych: %s", exc)
  try:
    with Session(engine) as db:
      finances.process_due_subscriptions(db)
  except Exception as exc:
    logging.getLogger("app.subscriptions").warning("Nie udało się rozliczyć subskrypcji na starcie: %s", exc)


app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(finances.router)


@app.get("/health", tags=["System"])
def health():
  return {"status": "ok"}
