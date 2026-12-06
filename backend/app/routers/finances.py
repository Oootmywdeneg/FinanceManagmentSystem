import calendar
import re
import unicodedata
from datetime import date, timedelta
from typing import Optional
from app.database import get_db
from app.households import resolve_household_id
from app.models.category import Category, CategoryLimit
from app.models.recurring_subscription import RecurringSubscription
from app.models.transaction import Transaction
from app.models.user import User
from fastapi import APIRouter, Depends, HTTPException, Query, status
from app.schemas.finances import (
    CategoryCreate,
    CategoryItem,
    ExpenseListItem,
    CategoryShareItem,
    ChartBarItem,
    DailyReportItem,
    DashboardData,
    DayExpenseItem,
    ExpenseCreate,
    GroupSettlement,
    LimitUpdate,
    ReportsData,
    SubscriptionCreate,
    SubscriptionItem,
    SubscriptionUpdate,
    TransactionItem,
    CategoryLimitItem,
)
from app.security import get_current_user
from sqlalchemy import extract, func, or_
from sqlalchemy.orm import Session

router = APIRouter(prefix="/finances", tags=["Finances"])

POLISH_MONTH_SHORT = [
    "Sty", "Lut", "Mar", "Kwi", "Maj", "Cze",
    "Lip", "Sie", "Wrz", "Paź", "Lis", "Gru"
]
POLISH_WEEKDAYS = ["Pon", "Wt", "Śr", "Czw", "Pt", "Sob", "Nd"]


def get_billing_date_for_month(year: int, month: int, billing_day: int) -> date:
    """Zwraca datę rozliczenia dla danego roku i miesiąca (dla dni 29-31 uwzględnia długość miesiąca)."""
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(billing_day, last_day))


def get_next_month(year: int, month: int) -> tuple[int, int]:
    """Zwraca kolejny rok i miesiąc."""
    if month == 12:
        return year + 1, 1
    return year, month + 1


def process_due_subscriptions(
    db: Session,
    user_id: Optional[int] = None,
    as_of: Optional[date] = None,
) -> list[Transaction]:
    """Przetwarza zaległe i bieżące subskrypcje cykliczne.

    Dla każdej aktywnej subskrypcji, której data rozliczenia minęła lub przypada dzisiaj,
    tworzy wydatek w bazie (o ile wydatek za dany miesiąc jeszcze nie istnieje)
    i aktualizuje next_billing_date na kolejny okres.
    """
    today = as_of or date.today()
    query = db.query(RecurringSubscription).filter(
        RecurringSubscription.is_active == True,
        RecurringSubscription.next_billing_date <= today,
    )
    if user_id is not None:
        query = query.filter(RecurringSubscription.user_id == user_id)

    due_subs = query.all()
    created_txs: list[Transaction] = []

    for sub in due_subs:
        while sub.next_billing_date <= today:
            due_date = sub.next_billing_date
            # Sprawdzenie, czy wydatek za ten miesiąc i rok już nie istnieje (zapobieganie duplikatom)
            existing_tx = (
                db.query(Transaction)
                .filter(
                    Transaction.recurring_subscription_id == sub.id,
                    extract("year", Transaction.transaction_date) == due_date.year,
                    extract("month", Transaction.transaction_date) == due_date.month,
                    Transaction.deleted_at.is_(None),
                )
                .first()
            )

            if not existing_tx:
                new_tx = Transaction(
                    household_id=sub.household_id,
                    user_id=sub.user_id,
                    category_id=sub.category_id,
                    amount=sub.amount,
                    currency=sub.currency,
                    type="Expense",
                    base_amount=sub.amount,
                    base_currency=sub.currency,
                    exchange_rate=1,
                    rate_date=due_date,
                    transaction_date=due_date,
                    description=sub.title,
                    recurring_subscription_id=sub.id,
                )
                db.add(new_tx)
                created_txs.append(new_tx)

            # Przesunięcie daty kolejnego rozliczenia na kolejny miesiąc
            next_y, next_m = get_next_month(due_date.year, due_date.month)
            sub.next_billing_date = get_billing_date_for_month(next_y, next_m, sub.billing_day)

    if created_txs or due_subs:
        db.commit()

    return created_txs

POLISH_WEEKDAYS = ["Pon", "Wt", "Śr", "Czw", "Pt", "Sob", "Nd"]


def format_date_label(tx_date: date) -> str:
    """Konwertuje datę transakcji na etykietę (np. 'Dziś', 'Wczoraj' lub '24 Paź 2026')"""
    today = date.today()
    if tx_date == today:
        return "Dziś"
    if (today - tx_date).days == 1:
        return "Wczoraj"
    return tx_date.strftime("%d.%m.%Y")

@router.get("/dashboard", response_model=DashboardData)
def get_dashboard_data(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    process_due_subscriptions(db, user_id=current_user.id)
    today = date.today()
    current_year = today.year
    current_month = today.month

    # Pobranie wszystkich transakcji użytkownika z obecnego miesiąca
    monthly_transactions = (
        db.query(Transaction, Category.name.label("category_name"), Category.slug)
        .join(Category, Transaction.category_id == Category.id)
        .filter(
            Transaction.user_id == current_user.id,
            Transaction.deleted_at.is_(None),
            extract('year', Transaction.transaction_date) == current_year,
            extract('month', Transaction.transaction_date) == current_month,
        )
        .order_by(Transaction.transaction_date.desc(), Transaction.created_at.desc())
        .all()
    )

    # Agregacja: Przychody i wydatki
    income = sum(float(tx.Transaction.amount) for tx in monthly_transactions if tx.Transaction.type == "Income")
    expenses = sum(float(tx.Transaction.amount) for tx in monthly_transactions if tx.Transaction.type == "Expense")
    balance = income - expenses  # Wydatki tu są sumowane na plusie, bilans to różnica

    # Formatowanie ostatnich 10 transakcji dla frontendu
    transaction_items = []
    for tx, cat_name, cat_slug in monthly_transactions[:10]:
        transaction_items.append(
            TransactionItem(
                id=tx.id,
                title=tx.description or cat_name,
                category=cat_name,
                categoryId=cat_slug,
                when=format_date_label(tx.transaction_date),
                amount=float(tx.amount) if tx.type == "Income" else -float(tx.amount),
                kind="income" if tx.type == "Income" else "expense"
            )
        )

    # Agregacja: Wydatki według kategorii na potrzeby limitów
    # Na razie mockujemy limity, ale mapujemy je na realne wydatki w kategoriach
    category_spending = {}
    for tx, cat_name, cat_slug in monthly_transactions:
        if tx.type == "Expense":
            category_spending[cat_slug] = category_spending.get(cat_slug, 0) + float(tx.amount)

    # Stałe limity użytkownika (obowiązują, dopóki ich nie zmieni); kategorie bez limitu nie wrócą z tego zapytania
    limits = (
        db.query(CategoryLimit, Category.slug, Category.name)
        .join(Category, CategoryLimit.category_id == Category.id)
        # Limit usuniętej (nieaktywnej) kategorii zostaje w bazie, ale nie jest pokazywany
        .filter(CategoryLimit.user_id == current_user.id, Category.is_active.is_(True))
        .all()
    )

    # shortcut: kolor zawsze "green", bo kolumny koloru nie ma w category_limits; przenieść do bazy, gdy będzie potrzebne
    category_limits = [
        CategoryLimitItem(
            id=cat_slug,
            label=cat_name,
            spent=category_spending.get(cat_slug, 0.0),
            limit=float(limit.limit_amount) if limit.limit_amount is not None else None,
            color="green",
        )
        for limit, cat_slug, cat_name in limits
    ]

    # Mock dla rozliczeń grupowych (zgodnie z poprzednim zachowaniem)
    group_summary = GroupSettlement(
        trip_name="Wyjazd do Pragi",
        participants_count=3,
        user_share_percentage=40,
        user_share_amount=1200.00,
        debtor_initials="DF",
        debtor_text="zwraca Tobie",
        debt_amount=150.00,
    )

    return DashboardData(
        balance=balance,
        income=income,
        expenses=expenses,
        trend_percentage=0.0, # Na ten moment brak danych z poprzedniego miesiąca, żeby wyliczyć trend
        transactions=transaction_items,
        category_limits=category_limits,
        group_summary=group_summary
    )

# Zostawiam poprzednią wersje w razie problemów (prawdopodobniej, jeżeli baza jest pusta)
# @router.get("/dashboard", response_model=DashboardData)
# def get_dashboard_data():
#     # Zwraca dane dokładnie odpowiadające stałym z Dashboard.jsx
#     return {
#         "balance": 8450.00,
#         "income": 12200.00,
#         "expenses": -3750.00,
#         "trend_percentage": 12.5,
#         "transactions": [
#             {
#                 "id": 1,
#                 "title": "Biedronka - Zakupy spożywcze",
#                 "category": "Jedzenie",
#                 "when": "Dziś, 14:30",
#                 "amount": -145.50,
#                 "kind": "expense",
#             },
#             {
#                 "id": 2,
#                 "title": "Netflix Subscription",
#                 "category": "Rozrywka",
#                 "when": "Dziś, 09:00",
#                 "amount": -60.00,
#                 "kind": "expense",
#             },
#             {
#                 "id": 3,
#                 "title": "Wynagrodzenie - Październik",
#                 "category": "Przychód",
#                 "when": "Wczoraj, 08:15",
#                 "amount": 8200.00,
#                 "kind": "income",
#             },
#             {
#                 "id": 4,
#                 "title": "Orlen - Paliwo",
#                 "category": "Transport",
#                 "when": "23 Paź 2026",
#                 "amount": -250.00,
#                 "kind": "expense",
#             },
#         ],
#         "group_summary": {
#             "trip_name": "Wyjazd do Pragi",
#             "participants_count": 3,
#             "user_share_percentage": 40,
#             "user_share_amount": 1200.00,
#             "debtor_initials": "DF",
#             "debtor_text": "zwraca Tobie",
#             "debt_amount": 150.00,
#         },
#     }


@router.post("/expenses", status_code=status.HTTP_201_CREATED)
def create_expense(
    payload: ExpenseCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Dodaje wydatek do portfela osobistego (lub wspólnego, jeśli użytkownik do niego należy)."""
    # Tylko kategorie domyślne i własne użytkownika — cudza kategoria daje 404
    if not visible_expense_categories(db, current_user).filter(Category.id == payload.category_id).first():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nie znaleziono kategorii.")
    # Cudzy portfel daje 403; brak portfela w żądaniu = portfel osobisty
    household_id = resolve_household_id(db, current_user, payload.household_id)
    new_tx = Transaction(
        household_id=household_id,
        user_id=current_user.id,
        category_id=payload.category_id,
        amount=payload.amount,
        currency=payload.currency,
        type="Expense",
        base_amount=payload.amount,
        transaction_date=payload.transaction_date,
        description=payload.description
    )
    db.add(new_tx)
    db.commit()
    db.refresh(new_tx)
    
    return {"message": "Wydatek został pomyślnie dodany", "transaction_id": new_tx.id}


def slugify(name: str) -> str:
    """Zamienia nazwę kategorii na slug, np. 'Kawa i słodycze' -> 'kawa-i-slodycze'."""
    # NFKD nie rozkłada litery „ł”, więc zamieniamy ją ręcznie
    text = unicodedata.normalize("NFKD", name.lower().replace("ł", "l"))
    text = text.encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-") or "kategoria"


def visible_expense_categories(db: Session, user: User):
    """Aktywne kategorie wydatków widoczne dla użytkownika: systemowe i jego własne."""
    return db.query(Category).filter(
        Category.type == "Expense",
        Category.is_active.is_(True),
        or_(Category.is_system.is_(True), Category.user_id == user.id),
    )


@router.get("/categories", response_model=list[CategoryItem])
def list_expense_categories(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Kategorie wydatków: najpierw domyślne w ustalonej kolejności, potem własne; z liczbą wydatków użytkownika."""
    usage = (
        db.query(Transaction.category_id, func.count(Transaction.id).label("usage_count"))
        .filter(
            Transaction.user_id == current_user.id,
            Transaction.deleted_at.is_(None),
            Transaction.type == "Expense",
        )
        .group_by(Transaction.category_id)
        .subquery()
    )
    rows = (
        visible_expense_categories(db, current_user)
        .add_columns(func.coalesce(usage.c.usage_count, 0))
        .outerjoin(usage, usage.c.category_id == Category.id)
        .order_by(Category.is_system.desc(), Category.sort_order, Category.name)
        .all()
    )
    return [
        CategoryItem(
            id=cat.id, slug=cat.slug, name=cat.name, usage_count=count, is_own=not cat.is_system, color=cat.color
        )
        for cat, count in rows
    ]


@router.post("/categories", response_model=CategoryItem, status_code=status.HTTP_201_CREATED)
def create_expense_category(
    payload: CategoryCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Tworzy własną kategorię wydatków użytkownika."""
    slug = slugify(payload.name)
    ensure_category_name_free(db, current_user, payload.name, slug)
    category = Category(
        user_id=current_user.id, name=payload.name, slug=slug, color=payload.color.lower(), type="Expense"
    )
    db.add(category)
    db.commit()
    db.refresh(category)
    return CategoryItem(id=category.id, slug=category.slug, name=category.name, is_own=True, color=category.color)


@router.patch("/categories/{category_id}", response_model=CategoryItem)
def update_expense_category(
    category_id: int,
    payload: CategoryCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Zmienia nazwę i kolor własnej kategorii (domyślnych nie można edytować)."""
    category = get_own_category(db, current_user, category_id)
    slug = slugify(payload.name)
    ensure_category_name_free(db, current_user, payload.name, slug, exclude_id=category.id)
    category.name = payload.name
    category.slug = slug
    category.color = payload.color.lower()
    db.commit()
    return CategoryItem(id=category.id, slug=category.slug, name=category.name, is_own=True, color=category.color)


@router.delete("/categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_expense_category(
    category_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Usuwa własną kategorię z list wyboru; nic nie jest kasowane — wydatki i limit zostają w bazie."""
    category = get_own_category(db, current_user, category_id)
    # Miękkie usunięcie, bo transakcje wskazują na kategorię; slug zwalniamy, żeby można było utworzyć ją ponownie
    category.is_active = False
    category.slug = f"{category.slug}--usunieta-{category.id}"
    db.commit()


def get_own_category(db: Session, user: User, category_id: int) -> Category:
    """Aktywna własna kategoria wydatków użytkownika; domyślnych nie można zmieniać."""
    category = db.get(Category, category_id)
    if category is None or not category.is_active or category.type != "Expense":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nie znaleziono kategorii.")
    if category.is_system:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Kategorii domyślnych nie można zmieniać.")
    if category.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nie znaleziono kategorii.")
    return category


def ensure_category_name_free(db: Session, user: User, name: str, slug: str, exclude_id: Optional[int] = None):
    """409, gdy widoczna kategoria ma już tę nazwę albo slug jest zajęty (indeks categories_user_id_slug_key)."""
    name_query = visible_expense_categories(db, user).filter(func.lower(Category.name) == name.lower())
    slug_query = db.query(Category).filter(Category.user_id == user.id, Category.slug == slug)
    if exclude_id is not None:
        name_query = name_query.filter(Category.id != exclude_id)
        slug_query = slug_query.filter(Category.id != exclude_id)
    if name_query.first() or slug_query.first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Taka kategoria już istnieje.")


@router.get("/expenses", response_model=list[ExpenseListItem])
def list_expenses(
    month: Optional[str] = Query(
        None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="Miesiąc YYYY-MM (domyślnie bieżący)"
    ),
    category_id: Optional[int] = Query(None, description="Filtr: id kategorii"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Wydatki użytkownika od najnowszych, opcjonalnie tylko z jednej kategorii."""
    process_due_subscriptions(db, user_id=current_user.id)
    year, mon = map(int,(month or date.today().strftime("%Y-%m")).split("-"))
    start,end = date(year,mon,1), date(*get_next_month(year,mon),1)
    query = (
        db.query(Transaction, Category.name)
        .join(Category, Transaction.category_id == Category.id)
        .filter(
            Transaction.user_id == current_user.id,
            Transaction.deleted_at.is_(None),
            Transaction.type == "Expense",
            Transaction.transaction_date >= start,
            Transaction.transaction_date < end,
        )
    )
    if category_id is not None:
        query = query.filter(Transaction.category_id == category_id)
    rows = query.order_by(Transaction.transaction_date.desc(), Transaction.created_at.desc()).all()
    return [
        ExpenseListItem(
            id=tx.id,
            title=tx.description or cat_name,
            category=cat_name,
            category_id=tx.category_id,
            transaction_date=tx.transaction_date,
            amount=float(tx.amount),
        )
        for tx, cat_name in rows
    ]


@router.put("/limits/{category_id}")
def set_category_limit(
    category_id: int,
    payload: LimitUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Ustawia lub zmienia stały limit użytkownika dla kategorii wydatków."""
    category = db.get(Category, category_id)
    if (
        category is None
        or not category.is_active
        or category.type != "Expense"
        or not (category.is_system or category.user_id == current_user.id)
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nie znaleziono kategorii.")

    limit = (
        db.query(CategoryLimit)
        .filter(CategoryLimit.user_id == current_user.id, CategoryLimit.category_id == category_id)
        .first()
    )
    if limit is None:
        limit = CategoryLimit(
            user_id=current_user.id,
            household_id=resolve_household_id(db, current_user, payload.household_id),
            category_id=category_id,
        )
        db.add(limit)
    limit.limit_amount = payload.limit_amount
    db.commit()

    return {"message": "Limit został zapisany", "limit": float(limit.limit_amount)}


@router.delete("/limits/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_category_limit(
    category_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Usuwa limit użytkownika dla kategorii (brak wpisu = brak limitu)."""
    db.query(CategoryLimit).filter(
        CategoryLimit.user_id == current_user.id,
        CategoryLimit.category_id == category_id,
    ).delete()
    db.commit()


@router.get("/reports", response_model=ReportsData)
def get_reports_data(
    month: Optional[str] = Query(None, description="Miesiąc w formacie YYYY-MM (np. 2026-11)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Pobiera dane analityczne wydatków: dzienną listę do kalendarza/heatmapy oraz słupki wykresów."""
    process_due_subscriptions(db, user_id=current_user.id)
    today = date.today()
    if month:
        try:
            parts = month.strip().split("-")
            target_year = int(parts[0])
            target_month = int(parts[1])
            if not (1 <= target_month <= 12 and 1900 <= target_year <= 2100):
                target_year, target_month = today.year, today.month
        except (ValueError, IndexError):
            target_year, target_month = today.year, today.month
    else:
        target_year, target_month = today.year, today.month

    month_str = f"{target_year:04d}-{target_month:02d}"
    num_days = calendar.monthrange(target_year, target_month)[1]

    # Pobranie wydatków użytkownika z wybranego miesiąca
    monthly_expenses = (
        db.query(Transaction, Category.name.label("category_name"), Category.slug, Category.color)
        .join(Category, Transaction.category_id == Category.id)
        .filter(
            Transaction.user_id == current_user.id,
            Transaction.deleted_at.is_(None),
            Transaction.type == "Expense",
            extract("year", Transaction.transaction_date) == target_year,
            extract("month", Transaction.transaction_date) == target_month,
        )
        .order_by(Transaction.transaction_date.asc(), Transaction.created_at.asc())
        .all()
    )

    # Grupowanie wydatków według dnia miesiąca i według kategorii (te same wiersze co suma miesiąca)
    daily_map = {d: [] for d in range(1, num_days + 1)}
    category_totals: dict[str, dict] = {}
    for tx, cat_name, cat_slug, cat_color in monthly_expenses:
        entry = category_totals.setdefault(cat_slug, {"name": cat_name, "color": cat_color, "amount": 0.0})
        entry["amount"] += float(tx.amount)
        day_num = tx.transaction_date.day
        if 1 <= day_num <= num_days:
            daily_map[day_num].append(
                DayExpenseItem(
                    id=tx.id,
                    title=tx.description or cat_name,
                    amount=float(tx.amount),
                    category=cat_name,
                    category_id=cat_slug,
                )
            )

    daily_expenses: list[DailyReportItem] = []
    total_expenses = 0.0
    max_daily_expense = 0.0

    for d in range(1, num_days + 1):
        day_date = f"{target_year:04d}-{target_month:02d}-{d:02d}"
        txs = daily_map[d]
        day_total = sum(item.amount for item in txs)
        total_expenses += day_total
        if day_total > max_daily_expense:
            max_daily_expense = day_total
        daily_expenses.append(
            DailyReportItem(
                date=day_date,
                day=d,
                total_amount=round(day_total, 2),
                count=len(txs),
                transactions=txs,
            )
        )

    # Budowanie słupków wykresu miesięcznego (wagi 0-100)
    month_name = POLISH_MONTH_SHORT[target_month - 1]
    chart_month_bars: list[ChartBarItem] = []
    for item in daily_expenses:
        weight = int((item.total_amount / max_daily_expense) * 100) if max_daily_expense > 0 else 0
        chart_month_bars.append(
            ChartBarItem(
                day=f"{item.day} {month_name}",
                weight=weight,
                solid=item.day % 2 == 1,
                amount=item.total_amount,
            )
        )

    # Budowanie słupków wykresu tygodniowego
    if target_year == today.year and target_month == today.month:
        ref_date = today
    else:
        ref_date = date(target_year, target_month, min(15, num_days))

    monday = ref_date - timedelta(days=ref_date.weekday())
    chart_week_bars: list[ChartBarItem] = []
    week_max = 0.0
    week_totals = []

    for i in range(7):
        current_day = monday + timedelta(days=i)
        if current_day.year == target_year and current_day.month == target_month:
            day_sum = sum(tx.amount for tx in daily_map.get(current_day.day, []))
        else:
            day_sum = 0.0
        week_totals.append((current_day, day_sum))
        if day_sum > week_max:
            week_max = day_sum

    for i, (current_day, day_sum) in enumerate(week_totals):
        weight = int((day_sum / week_max) * 100) if week_max > 0 else 0
        chart_week_bars.append(
            ChartBarItem(
                day=POLISH_WEEKDAYS[i],
                weight=weight,
                solid=i in (0, 1, 3, 4, 6),
                amount=round(day_sum, 2),
            )
        )

    # Wydatki według kategorii (wykres kołowy i słupkowy), od największej sumy
    categories = [
        CategoryShareItem(
            id=slug,
            name=entry["name"],
            color=entry["color"],
            amount=round(entry["amount"], 2),
            share=round(entry["amount"] / total_expenses * 100, 1) if total_expenses > 0 else 0.0,
        )
        for slug, entry in sorted(category_totals.items(), key=lambda item: item[1]["amount"], reverse=True)
    ]

    return ReportsData(
        month=month_str,
        total_expenses=round(total_expenses, 2),
        max_daily_expense=round(max_daily_expense, 2),
        daily_expenses=daily_expenses,
        chart_month_bars=chart_month_bars,
        chart_week_bars=chart_week_bars,
        categories=categories,
    )


@router.get("/subscriptions", response_model=list[SubscriptionItem])
def list_subscriptions(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Zwraca listę subskrypcji użytkownika posortowaną według daty najbliższego rozliczenia."""
    process_due_subscriptions(db, user_id=current_user.id)
    rows = (
        db.query(
            RecurringSubscription,
            Category.name.label("category_name"),
            Category.slug.label("category_slug"),
            Category.color.label("category_color"),
        )
        .join(Category, RecurringSubscription.category_id == Category.id)
        .filter(RecurringSubscription.user_id == current_user.id)
        .order_by(
            RecurringSubscription.is_active.desc(),
            RecurringSubscription.next_billing_date.asc(),
            RecurringSubscription.id.asc(),
        )
        .all()
    )
    return [
        SubscriptionItem(
            id=sub.id,
            title=sub.title,
            amount=float(sub.amount),
            currency=sub.currency,
            category_id=sub.category_id,
            category_name=cat_name,
            category_slug=cat_slug,
            category_color=cat_color,
            billing_day=sub.billing_day,
            next_billing_date=sub.next_billing_date,
            is_active=sub.is_active,
        )
        for sub, cat_name, cat_slug, cat_color in rows
    ]


@router.post("/subscriptions", status_code=status.HTTP_201_CREATED, response_model=SubscriptionItem)
def create_subscription(
    payload: SubscriptionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Tworzy nową subskrypcję.

    Jeśli dzień rozliczenia w bieżącym miesiącu to dzisiaj, od razu tworzy wydatek
    i ustala kolejne rozliczenie na kolejny miesiąc.
    Jeśli dzień rozliczenia w tym miesiącu już minął, pierwsze rozliczenie nastąpi w kolejnym miesiącu.
    """
    cat = (
        db.query(Category)
        .filter(
            Category.id == payload.category_id,
            or_(
                Category.is_system == True,
                Category.user_id == current_user.id,
            ),
            Category.is_active == True,
        )
        .first()
    )
    if not cat:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Wybrana kategoria nie istnieje.")

    household_id = resolve_household_id(db, current_user, payload.household_id)
    today = date.today()
    this_month_due = get_billing_date_for_month(today.year, today.month, payload.billing_day)

    should_charge_today = (this_month_due == today)
    if this_month_due <= today:
        next_y, next_m = get_next_month(today.year, today.month)
        next_billing = get_billing_date_for_month(next_y, next_m, payload.billing_day)
    else:
        next_billing = this_month_due

    new_sub = RecurringSubscription(
        household_id=household_id,
        user_id=current_user.id,
        category_id=payload.category_id,
        title=payload.title,
        amount=payload.amount,
        currency="PLN",
        billing_day=payload.billing_day,
        next_billing_date=next_billing,
        is_active=True,
    )
    db.add(new_sub)
    db.flush()

    if should_charge_today:
        new_tx = Transaction(
            household_id=household_id,
            user_id=current_user.id,
            category_id=payload.category_id,
            amount=payload.amount,
            currency="PLN",
            type="Expense",
            base_amount=payload.amount,
            base_currency="PLN",
            exchange_rate=1,
            rate_date=today,
            transaction_date=today,
            description=payload.title,
            recurring_subscription_id=new_sub.id,
        )
        db.add(new_tx)

    db.commit()
    db.refresh(new_sub)

    return SubscriptionItem(
        id=new_sub.id,
        title=new_sub.title,
        amount=float(new_sub.amount),
        currency=new_sub.currency,
        category_id=new_sub.category_id,
        category_name=cat.name,
        category_slug=cat.slug,
        category_color=cat.color,
        billing_day=new_sub.billing_day,
        next_billing_date=new_sub.next_billing_date,
        is_active=new_sub.is_active,
    )


@router.patch("/subscriptions/{sub_id}", response_model=SubscriptionItem)
def update_subscription(
    sub_id: int,
    payload: SubscriptionUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Aktualizuje istniejącą subskrypcję użytkownika (tytuł, kwotę, kategorię, dzień rozliczenia lub status)."""
    sub = (
        db.query(RecurringSubscription)
        .filter(RecurringSubscription.id == sub_id, RecurringSubscription.user_id == current_user.id)
        .first()
    )
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subskrypcja nie istnieje.")

    if payload.title is not None:
        sub.title = payload.title

    if payload.amount is not None:
        sub.amount = payload.amount

    if payload.category_id is not None:
        cat = (
            db.query(Category)
            .filter(
                Category.id == payload.category_id,
                or_(Category.is_system == True, Category.user_id == current_user.id),
                Category.is_active == True,
            )
            .first()
        )
        if not cat:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Wybrana kategoria nie istnieje.")
        sub.category_id = payload.category_id

    today = date.today()

    # Zmiana dnia rozliczenia
    if payload.billing_day is not None and payload.billing_day != sub.billing_day:
        sub.billing_day = payload.billing_day
        charged_this_month = (
            db.query(Transaction)
            .filter(
                Transaction.recurring_subscription_id == sub.id,
                extract("year", Transaction.transaction_date) == today.year,
                extract("month", Transaction.transaction_date) == today.month,
                Transaction.deleted_at.is_(None),
            )
            .first()
        )
        this_month_due = get_billing_date_for_month(today.year, today.month, sub.billing_day)
        if charged_this_month or this_month_due <= today:
            next_y, next_m = get_next_month(today.year, today.month)
            sub.next_billing_date = get_billing_date_for_month(next_y, next_m, sub.billing_day)
        else:
            sub.next_billing_date = this_month_due

    # Zmiana statusu aktywności (wyłączenie / włączenie)
    if payload.is_active is not None and payload.is_active != sub.is_active:
        if payload.is_active:
            sub.is_active = True
            this_month_due = get_billing_date_for_month(today.year, today.month, sub.billing_day)
            charged_this_month = (
                db.query(Transaction)
                .filter(
                    Transaction.recurring_subscription_id == sub.id,
                    extract("year", Transaction.transaction_date) == today.year,
                    extract("month", Transaction.transaction_date) == today.month,
                    Transaction.deleted_at.is_(None),
                )
                .first()
            )
            if charged_this_month or this_month_due < today:
                next_y, next_m = get_next_month(today.year, today.month)
                sub.next_billing_date = get_billing_date_for_month(next_y, next_m, sub.billing_day)
            elif this_month_due == today:
                new_tx = Transaction(
                    household_id=sub.household_id,
                    user_id=sub.user_id,
                    category_id=sub.category_id,
                    amount=sub.amount,
                    currency="PLN",
                    type="Expense",
                    base_amount=sub.amount,
                    base_currency="PLN",
                    exchange_rate=1,
                    rate_date=today,
                    transaction_date=today,
                    description=sub.title,
                    recurring_subscription_id=sub.id,
                )
                db.add(new_tx)
                next_y, next_m = get_next_month(today.year, today.month)
                sub.next_billing_date = get_billing_date_for_month(next_y, next_m, sub.billing_day)
            else:
                sub.next_billing_date = this_month_due
        else:
            sub.is_active = False

    db.commit()
    db.refresh(sub)

    cat = db.query(Category).filter(Category.id == sub.category_id).first()
    return SubscriptionItem(
        id=sub.id,
        title=sub.title,
        amount=float(sub.amount),
        currency=sub.currency,
        category_id=sub.category_id,
        category_name=cat.name if cat else "",
        category_slug=cat.slug if cat else "",
        category_color=cat.color if cat else None,
        billing_day=sub.billing_day,
        next_billing_date=sub.next_billing_date,
        is_active=sub.is_active,
    )


@router.delete("/subscriptions/{sub_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_subscription(
    sub_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Usuwa subskrypcję użytkownika (wcześniejsze wydatki z tej subskrypcji zostają zachowane)."""
    sub = (
        db.query(RecurringSubscription)
        .filter(RecurringSubscription.id == sub_id, RecurringSubscription.user_id == current_user.id)
        .first()
    )
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subskrypcja nie istnieje.")

    # Bezpieczne odpięcie wcześniejszych transakcji od usuniętej subskrypcji
    db.query(Transaction).filter(Transaction.recurring_subscription_id == sub.id).update(
        {"recurring_subscription_id": None}
    )
    db.delete(sub)
    db.commit()

