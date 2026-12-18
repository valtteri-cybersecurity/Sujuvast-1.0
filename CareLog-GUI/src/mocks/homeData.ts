import { CalendarDays, CarFront, Coins, Route } from 'lucide-react';
import { calculateFinancialResultCents, formatFinnishCurrency } from '../features/home/financialResult';
import type { HomeGateway } from '../features/home/homeGateway';
import type { SummaryCardData, UpcomingVisit, WeeklyMetric } from '../types/home';

const weeklyIncomeCents = 78000;

export const dailyFinancialResultCents = /* @__PURE__ */ calculateFinancialResultCents(18000, 3150);
export const weeklyFinancialResultCents = /* @__PURE__ */ calculateFinancialResultCents(weeklyIncomeCents, 13500);

const dailyFinancialResult = /* @__PURE__ */ formatFinnishCurrency(dailyFinancialResultCents);
const weeklyFinancialResult = /* @__PURE__ */ formatFinnishCurrency(weeklyFinancialResultCents);

export const upcomingVisits: UpcomingVisit[] = [
  {
    id: 'visit-1',
    time: 'Tänään klo 14:00',
    description: 'Kauppa-asiointi',
    customerName: 'Hilma Virtanen',
  },
  {
    id: 'visit-2',
    time: 'Huomenna klo 10:00',
    description: 'Tavaroiden kotiinkanto',
    customerName: 'Hilma Virtanen',
  },
  {
    id: 'visit-3',
    time: 'Ke 26.11 klo 16:00',
    description: 'Asiakaskäynti',
    customerName: 'Esimerkkiasiakas 1',
  },
];

export const summaryCards: SummaryCardData[] = [
  {
    id: 'today',
    title: 'Tänään',
    subtitle: 'Tiistai 21. tammikuuta',
    metrics: [
      { id: 'visits', label: 'Käyntejä', value: '4', icon: CalendarDays },
      { id: 'trips', label: 'Matkoja', value: '2', icon: CarFront },
      { id: 'distance', label: 'Kilometrejä', value: '28 km', icon: Route },
      { id: 'financial-result', label: 'Päivän tulos', value: dailyFinancialResult, icon: Coins },
    ],
  },
  {
    id: 'week',
    title: 'Tämän viikon yhteenveto',
    metrics: [
      { id: 'visits', label: 'Käyntejä', value: '18', icon: CalendarDays },
      { id: 'trips', label: 'Matkoja', value: '9', icon: CarFront },
      { id: 'distance', label: 'Kilometrejä', value: '142 km', icon: Route },
      { id: 'financial-result', label: 'Viikon tulos', value: weeklyFinancialResult, icon: Coins },
    ],
  },
];

export const weeklyMetrics: WeeklyMetric[] = [
  { id: 'planned', label: 'Suunnitellut käynnit', value: '12' },
  { id: 'completed', label: 'Toteutuneet käynnit', value: '6' },
  { id: 'open', label: 'Avoinna', value: '6' },
  { id: 'distance', label: 'Kilometrit', value: '142 km' },
  { id: 'income', label: 'Tulo', value: /* @__PURE__ */ formatFinnishCurrency(weeklyIncomeCents) },
  { id: 'work-time', label: 'Työaika', value: '6 h 45 min' },
  { id: 'financial-result', label: 'Tulos', value: weeklyFinancialResult, icon: Coins },
];

/** The development preview of the home page: the synthetic examples above, never sent anywhere. */
export const previewHomeGateway: HomeGateway = {
  isPreview: true,
  async load() {
    return { summaryCards, upcomingVisits, weeklyMetrics };
  },
};
