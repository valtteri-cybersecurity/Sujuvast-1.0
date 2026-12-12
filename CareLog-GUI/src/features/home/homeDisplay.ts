// Turns the figures of the home page into the texts it shows. Nothing is calculated here
// except the financial result, which is the service value minus the expenses.
import { CalendarDays, CarFront, Coins, Route } from 'lucide-react';
import type { HomeData, UpcomingVisit, WeeklyMetric } from '../../types/home';
import { MONTH_NAMES, WEEKDAY_LONG, formatWeekdayDate, isoWeekOf, weekdayIndex } from '../calendar/calendarDates';
import { addDays } from '../visits/visitTime';
import { calculateFinancialResultCents, formatFinnishCurrency } from './financialResult';

/** The figures of one period as the backend reports them. */
export interface HomePeriodFigures {
  completedVisitCount: number;
  /** Planned visits still open. */
  plannedVisitCount: number;
  /** Completed visits with a recorded distance. */
  tripCount: number;
  distanceHundredths: number;
  completedMinutes: number;
  /** A calculated value: not invoiced and not paid money. */
  serviceValueCents: number;
  /** Null when the expenses are not known. */
  expensesCents: number | null;
}

/** One planned visit to come. */
export interface HomeVisitItem {
  id: number;
  /** YYYY-MM-DD, or null for a visit planned only for a week. */
  day: string | null;
  /** The Monday of the planned week, used when there is no day. */
  plannedWeek: string | null;
  /** HH:MM in Finnish time, or an empty text when no time was planned. */
  time: string;
  serviceName: string;
  clientName: string;
}

/** For example 28 km or 28,5 km. */
export function formatKilometres(hundredths: number): string {
  const whole = Math.floor(hundredths / 100);
  const rest = hundredths % 100;
  if (rest === 0) {
    return `${whole} km`;
  }
  let decimals = String(rest).padStart(2, '0');
  if (decimals.endsWith('0')) {
    decimals = decimals.slice(0, 1);
  }
  return `${whole},${decimals} km`;
}

/** For example 6 h 45 min, 45 min or 0 min. */
export function formatWorkTime(minutes: number): string {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours === 0) {
    return `${rest} min`;
  }
  return `${hours} h ${rest} min`;
}

/** For example Lauantai 12. joulukuuta. */
export function formatLongDay(date: string): string {
  const month = MONTH_NAMES[Number(date.slice(5, 7)) - 1].toLocaleLowerCase('fi-FI');
  return `${WEEKDAY_LONG[weekdayIndex(date)]} ${Number(date.slice(8, 10))}. ${month}ta`;
}

/** For example Tänään klo 14:00, Huomenna, Ke 16.12. klo 10:00 or vko 51. */
export function formatUpcomingTime(visit: HomeVisitItem, today: string): string {
  let day = '';
  if (visit.day === today) {
    day = 'Tänään';
  } else if (visit.day === addDays(today, 1)) {
    day = 'Huomenna';
  } else if (visit.day) {
    day = formatWeekdayDate(visit.day);
  } else if (visit.plannedWeek) {
    day = `vko ${isoWeekOf(visit.plannedWeek).week}`;
  }
  if (visit.time) {
    return `${day} klo ${visit.time}`;
  }
  return day;
}

function resultText(figures: HomePeriodFigures): string {
  return formatFinnishCurrency(calculateFinancialResultCents(figures.serviceValueCents, figures.expensesCents));
}

function cardMetrics(figures: HomePeriodFigures, resultLabel: string) {
  return [
    {
      id: 'visits',
      label: 'Käyntejä',
      value: String(figures.completedVisitCount + figures.plannedVisitCount),
      icon: CalendarDays,
    },
    { id: 'trips', label: 'Matkoja', value: String(figures.tripCount), icon: CarFront },
    { id: 'distance', label: 'Kilometrejä', value: formatKilometres(figures.distanceHundredths), icon: Route },
    { id: 'financial-result', label: resultLabel, value: resultText(figures), icon: Coins },
  ];
}

export function buildHomeData(
  today: HomePeriodFigures,
  week: HomePeriodFigures,
  visits: HomeVisitItem[],
  todayDate: string,
): HomeData {
  const upcomingVisits: UpcomingVisit[] = [];
  for (const visit of visits) {
    upcomingVisits.push({
      id: `visit-${visit.id}`,
      time: formatUpcomingTime(visit, todayDate),
      description: visit.serviceName,
      customerName: visit.clientName,
    });
  }

  const weeklyMetrics: WeeklyMetric[] = [
    {
      id: 'planned',
      label: 'Suunnitellut käynnit',
      value: String(week.completedVisitCount + week.plannedVisitCount),
    },
    { id: 'completed', label: 'Toteutuneet käynnit', value: String(week.completedVisitCount) },
    { id: 'open', label: 'Avoinna', value: String(week.plannedVisitCount) },
    { id: 'distance', label: 'Kilometrit', value: formatKilometres(week.distanceHundredths) },
    { id: 'income', label: 'Tulo', value: formatFinnishCurrency(week.serviceValueCents) },
    { id: 'work-time', label: 'Työaika', value: formatWorkTime(week.completedMinutes) },
    { id: 'financial-result', label: 'Tulos', value: resultText(week), icon: Coins },
  ];

  return {
    summaryCards: [
      { id: 'today', title: 'Tänään', subtitle: formatLongDay(todayDate), metrics: cardMetrics(today, 'Päivän tulos') },
      { id: 'week', title: 'Tämän viikon yhteenveto', metrics: cardMetrics(week, 'Viikon tulos') },
    ],
    upcomingVisits,
    weeklyMetrics,
  };
}
