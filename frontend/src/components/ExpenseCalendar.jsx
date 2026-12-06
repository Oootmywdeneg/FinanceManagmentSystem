import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import { formatMoney } from '../format'
import { IconCalendar, IconChevronLeft, IconChevronRight } from './Icons'

export const MONTH_NAMES = [
  'Styczeń',
  'Luty',
  'Marzec',
  'Kwiecień',
  'Maj',
  'Czerwiec',
  'Lipiec',
  'Sierpień',
  'Wrzesień',
  'Październik',
  'Listopad',
  'Grudzień',
]

const WEEKDAYS = ['Pn', 'Wt', 'Śr', 'Czw', 'Pt', 'So', 'Nd']

export default function ExpenseCalendar({
  month,
  onMonthChange,
  data = null,
  currency = 'PLN',
  mini = false,
  onNavigateReports,
}) {
  const navigate = useNavigate()
  const [todayIso] = useState(() => new Date().toISOString().slice(0, 10))
  const defaultMonth = todayIso.slice(0, 7)
  const currentMonth = month || defaultMonth

  // Stan dla danych pobranych lokalnie (gdy nie przekazano propsa data)
  const [fetchedData, setFetchedData] = useState(null)
  const [selectedDay, setSelectedDay] = useState(null)

  // Używamy danych z propsa lub pobranych przez komponent
  const activeData = data || fetchedData

  // Pobieranie danych z endpointu raportów, jeśli nie zostały przekazane z góry
  useEffect(() => {
    if (data) return
    let isMounted = true
    api.reports(currentMonth).then((res) => {
      if (isMounted && res.ok) {
        setFetchedData(res.data)
      }
    })

    return () => {
      isMounted = false
    }
  }, [currentMonth, data])

  // Parsowanie roku i miesiąca
  const { year, monthIndex, daysInMonth, startOffset } = useMemo(() => {
    const [yStr, mStr] = (currentMonth || defaultMonth).split('-')
    const y = parseInt(yStr, 10) || 2026
    const m = (parseInt(mStr, 10) || 1) - 1
    const totalDays = new Date(y, m + 1, 0).getDate()
    // 0 = Niedziela, 1 = Poniedziałek -> przekształcamy na tydzień pon–nd (0 = Pon, 6 = Nd)
    const offset = (new Date(y, m, 1).getDay() + 6) % 7
    return { year: y, monthIndex: m, daysInMonth: totalDays, startOffset: offset }
  }, [currentMonth, defaultMonth])

  // Mapowanie wydatków na poszczególne dni
  const { dailyMap, maxDailyExpense } = useMemo(() => {
    const map = {}
    const maxVal = activeData?.max_daily_expense || 0
    if (activeData?.daily_expenses) {
      for (const item of activeData.daily_expenses) {
        map[item.date] = item
      }
    }
    return { dailyMap: map, maxDailyExpense: maxVal }
  }, [activeData])

  // Wyznaczanie odcienia heatmapy (0 - neutralny, 1..4 - intensywność)
  const calculateHeatmapLevel = useCallback(
    (amount, isFuture) => {
      if (isFuture || !amount || amount <= 0) return 0
      if (!maxDailyExpense || maxDailyExpense <= 0) return 1
      const ratio = amount / maxDailyExpense
      if (ratio <= 0.25) return 1
      if (ratio <= 0.5) return 2
      if (ratio <= 0.75) return 3
      return 4
    },
    [maxDailyExpense]
  )

  function handlePrevMonth() {
    const prev = new Date(year, monthIndex - 1, 1)
    const newMonth = `${prev.getFullYear()}-${String(prev.getMonth() + 1).padStart(2, '0')}`
    if (onMonthChange) onMonthChange(newMonth)
  }

  function handleNextMonth() {
    const next = new Date(year, monthIndex + 1, 1)
    const newMonth = `${next.getFullYear()}-${String(next.getMonth() + 1).padStart(2, '0')}`
    if (onMonthChange) onMonthChange(newMonth)
  }

  function handleDayClick(dayObj) {
    if (mini) {
      if (onNavigateReports) {
        onNavigateReports()
      } else {
        navigate('/raporty')
      }
      return
    }
    if (dayObj.isFuture) return
    setSelectedDay((curr) => (curr?.date === dayObj.date ? null : dayObj))
  }

  function handleCardClick() {
    if (mini) {
      if (onNavigateReports) {
        onNavigateReports()
      } else {
        navigate('/raporty')
      }
    }
  }

  // Generowanie komórek siatki kalendarza
  const calendarCells = useMemo(() => {
    const cells = []
    // Puste komórki przed 1. dniem miesiąca
    for (let i = 0; i < startOffset; i++) {
      cells.push({ key: `pad-${i}`, isPadding: true })
    }

    for (let d = 1; d <= daysInMonth; d++) {
      const dateStr = `${year}-${String(monthIndex + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`
      const isToday = dateStr === todayIso
      const isFuture = dateStr > todayIso
      const dayData = dailyMap[dateStr]
      const totalAmount = dayData?.total_amount || 0
      const transactions = dayData?.transactions || []
      const level = calculateHeatmapLevel(totalAmount, isFuture)

      cells.push({
        key: dateStr,
        date: dateStr,
        day: d,
        isPadding: false,
        isToday,
        isFuture,
        totalAmount,
        transactions,
        count: transactions.length,
        level,
      })
    }
    return cells
  }, [
    startOffset,
    daysInMonth,
    year,
    monthIndex,
    todayIso,
    dailyMap,
    calculateHeatmapLevel,
  ])

  const selectedData = selectedDay ? dailyMap[selectedDay.date] || selectedDay : null

  // Podsumowanie miesiąca do panelu bocznego (widok pełny)
  const monthSummary = useMemo(() => {
    const days = activeData?.daily_expenses || []
    const withExpenses = days.filter((d) => d.total_amount > 0)
    const topDay = withExpenses.reduce((best, d) => (!best || d.total_amount > best.total_amount ? d : best), null)
    return { total: activeData?.total_expenses || 0, activeDays: withExpenses.length, topDay }
  }, [activeData])

  // Progi kolorów heatmapy w kwotach (te same co w calculateHeatmapLevel: 25/50/75% najwyższego dnia)
  const money = (value) => `${formatMoney(value, currency)} ${currency}`
  const max = maxDailyExpense
  const heatLegend = [
    { level: 0, label: 'Brak wydatków', range: '' },
    { level: 1, label: 'Niskie', range: max > 0 ? `do ${money(max * 0.25)}` : '' },
    { level: 2, label: 'Średnie', range: max > 0 ? `${money(max * 0.25)} – ${money(max * 0.5)}` : '' },
    { level: 3, label: 'Podwyższone', range: max > 0 ? `${money(max * 0.5)} – ${money(max * 0.75)}` : '' },
    { level: 4, label: 'Wysokie', range: max > 0 ? `powyżej ${money(max * 0.75)}` : '' },
  ]

  const calendar = (
    <div className={`expense-calendar ${mini ? 'is-mini' : 'is-full'}`}>
      <div className="calendar-header">
        <div className="calendar-title-group">
          <span className="calendar-icon">
            <IconCalendar size={mini ? 16 : 20} />
          </span>
          <h2 className="calendar-title">
            {mini ? 'Kalendarz wydatków' : `${MONTH_NAMES[monthIndex]} ${year}`}
          </h2>
          {mini ? (
            <span className="calendar-mini-month">
              {MONTH_NAMES[monthIndex]} {year}
            </span>
          ) : null}
        </div>

        {!mini && onMonthChange ? (
          <div className="calendar-nav-buttons">
            <button
              type="button"
              className="cal-nav-btn"
              onClick={handlePrevMonth}
              aria-label="Poprzedni miesiąc"
              title="Poprzedni miesiąc"
            >
              <IconChevronLeft size={16} />
            </button>
            <button
              type="button"
              className="cal-nav-btn"
              onClick={handleNextMonth}
              aria-label="Następny miesiąc"
              title="Następny miesiąc"
            >
              <IconChevronRight size={16} />
            </button>
          </div>
        ) : null}
      </div>

      <div
        className="calendar-grid-wrapper"
        onClick={mini ? handleCardClick : undefined}
        role={mini ? 'button' : undefined}
        tabIndex={mini ? 0 : undefined}
        aria-label={mini ? 'Przejdź do pełnego kalendarza w raportach' : undefined}
      >
        <div className="calendar-weekdays">
          {WEEKDAYS.map((wd) => (
            <div key={wd} className="weekday-label">
              {mini ? wd[0] : wd}
            </div>
          ))}
        </div>

        <div className="calendar-days-grid">
          {calendarCells.map((cell) => {
            if (cell.isPadding) {
              return <div key={cell.key} className="day-cell is-empty" aria-hidden="true" />
            }

            const isSelected = selectedDay?.date === cell.date

            return (
              <button
                key={cell.key}
                type="button"
                className={`day-cell heat-level-${cell.level} ${cell.isToday ? 'is-today' : ''} ${
                  cell.isFuture ? 'is-future' : ''
                } ${isSelected ? 'is-selected' : ''}`}
                onClick={(e) => {
                  e.stopPropagation()
                  handleDayClick(cell)
                }}
                disabled={cell.isFuture && !mini}
                aria-label={`${cell.day} ${MONTH_NAMES[monthIndex]}: ${
                  cell.totalAmount > 0
                    ? `${formatMoney(cell.totalAmount, currency)} ${currency}`
                    : 'Brak wydatków'
                }`}
              >
                <span className="day-number">{cell.day}</span>
                {!mini && cell.totalAmount > 0 ? (
                  <span className="day-amount-badge">
                    {formatMoney(cell.totalAmount, currency)}
                  </span>
                ) : null}

                {/* Tooltip przy najechaniu */}
                <div className="calendar-tooltip" role="tooltip">
                  <div className="tip-date">
                    {cell.day} {MONTH_NAMES[monthIndex]} {year}
                    {cell.isToday ? ' (Dziś)' : ''}
                  </div>
                  {cell.isFuture ? (
                    <div className="tip-empty">Dzień przyszły</div>
                  ) : cell.totalAmount > 0 ? (
                    <>
                      <div className="tip-amount">
                        {formatMoney(cell.totalAmount, currency)} {currency}
                      </div>
                      <div className="tip-count">
                        {cell.count} {cell.count === 1 ? 'wydatek' : 'wydatków'}
                      </div>
                    </>
                  ) : (
                    <div className="tip-empty">Brak wydatków</div>
                  )}
                </div>
              </button>
            )
          })}
        </div>
      </div>

      {/* Legenda heatmapy i przycisk przejścia do raportów (tylko widok mini; pełny ma legendę w panelu bocznym) */}
      {mini ? (
        <>
          <div className="calendar-legend">
            <span className="legend-label">Mniej</span>
            <div className="legend-levels" aria-hidden="true">
              {heatLegend.map((item) => (
                <span key={item.level} className={`legend-box heat-level-${item.level}`} title={item.label} />
              ))}
            </div>
            <span className="legend-label">Więcej</span>
          </div>
          <button
            type="button"
            className="btn-outline cal-mini-link"
            onClick={(e) => {
              e.stopPropagation()
              handleCardClick()
            }}
          >
            Przejdź do raportów
            <span aria-hidden="true"> ›</span>
          </button>
        </>
      ) : null}
    </div>
  )

  if (mini) return calendar

  // Widok pełny: kalendarz po lewej, panel z legendą i szczegółami po prawej
  return (
    <div className="calendar-layout">
      <article className="card calendar-main">{calendar}</article>

      <aside className="card calendar-side">
        {selectedData ? (
        <div className="day-details-card">
          <div className="day-details-header">
            <div>
              <h3>
                Wydatki z dnia {selectedData.day} {MONTH_NAMES[monthIndex]} {year}
              </h3>
              <p className="day-details-sub">
                Łącznie: <strong>{formatMoney(selectedData.total_amount ?? selectedData.totalAmount ?? 0, currency)} {currency}</strong>
              </p>
            </div>
            <button
              type="button"
              className="day-details-close"
              onClick={() => setSelectedDay(null)}
              aria-label="Zamknij podgląd dnia"
            >
              ✕
            </button>
          </div>

          {selectedData.transactions && selectedData.transactions.length > 0 ? (
            <ul className="day-tx-list">
              {selectedData.transactions.map((tx) => (
                <li key={tx.id} className="day-tx-item">
                  <div className="day-tx-info">
                    <span className="day-tx-title">{tx.title}</span>
                    <span className="day-tx-category">{tx.category}</span>
                  </div>
                  <strong className="day-tx-amount">
                    -{formatMoney(tx.amount, currency)} {currency}
                  </strong>
                </li>
              ))}
            </ul>
          ) : (
            <p className="day-tx-empty">W tym dniu nie odnotowano żadnych wydatków.</p>
          )}
        </div>
        ) : (
          <div className="cal-summary">
            <h3>Podsumowanie miesiąca</h3>
            <dl>
              <dt>Razem</dt>
              <dd>{money(monthSummary.total)}</dd>
              <dt>Dni z wydatkami</dt>
              <dd>
                {monthSummary.activeDays} z {daysInMonth}
              </dd>
              <dt>Najdroższy dzień</dt>
              <dd>
                {monthSummary.topDay
                  ? `${monthSummary.topDay.day} ${MONTH_NAMES[monthIndex]} · ${money(monthSummary.topDay.total_amount)}`
                  : '—'}
              </dd>
            </dl>
            <p className="cal-summary-hint">Kliknij dzień w kalendarzu, aby zobaczyć jego wydatki.</p>
          </div>
        )}

        <div className="cal-heat-legend">
          <h3>Kolory dni</h3>
          <ul>
            {heatLegend.map((item) => (
              <li key={item.level}>
                <span className={`legend-box heat-level-${item.level}`} aria-hidden="true" />
                <span>{item.label}</span>
                <span className="cal-heat-range">{item.range}</span>
              </li>
            ))}
          </ul>
        </div>
      </aside>
    </div>
  )
}
