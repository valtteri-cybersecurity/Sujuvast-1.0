import {
  BarChart3,
  CalendarPlus,
  CarFront,
  CircleHelp,
  CircleUserRound,
  Home,
  Info,
  Layers3,
  LogOut,
  ReceiptText,
  Route,
  Search,
  Settings,
  ShieldCheck,
  Users,
  CalendarDays,
} from 'lucide-react';
import { visitsSectionLabel } from '../config/terminology';
import type { NavigationItem } from '../types/navigation';

// The visits section is named by the industry: Käynnit in home care, Kalenteri in general.
const visitsItem: NavigationItem = {
  id: 'week',
  label: visitsSectionLabel(),
  icon: CalendarDays,
  implemented: true,
  path: '/kaynnit',
};

const receiptsItem: NavigationItem = {
  id: 'receipts',
  label: 'Kuittivarasto',
  icon: ReceiptText,
  implemented: true,
  path: '/kuitit',
};

const reportsItem: NavigationItem = {
  id: 'reports',
  label: 'Raportit',
  icon: BarChart3,
  implemented: true,
  path: '/raportit',
};

export const publicNavigationItems: NavigationItem[] = [
  { id: 'home', label: 'Etusivu', icon: Home, implemented: true, path: '/kirjaudu' },
  { id: 'introduction', label: 'Esittely', icon: Info, implemented: false },
  { id: 'instructions', label: 'Ohjeet', icon: CircleHelp, implemented: false },
  { id: 'security', label: 'Tietoturva', icon: ShieldCheck, implemented: false },
];

export const authenticatedPrimaryItems: NavigationItem[] = [
  { id: 'home', label: 'Etusivu', icon: Home, implemented: true, path: '/etusivu' },
  visitsItem,
  { id: 'customers', label: 'Asiakkaat', icon: Users, implemented: true, path: '/asiakkaat' },
  { id: 'services', label: 'Palvelut', icon: Layers3, implemented: true, path: '/palvelut' },
  { id: 'routes', label: 'Reitit', icon: Route, implemented: true, path: '/reitit' },
  receiptsItem,
  reportsItem,
];

export const bottomNavigationItems: NavigationItem[] = [
  { id: 'visit', label: 'Luo käynti', icon: CalendarPlus, implemented: true, path: '/luo-kaynti' },
  { id: 'trip', label: 'Luo matka', icon: CarFront, implemented: false },
  visitsItem,
  reportsItem,
];

export const authenticatedSecondaryItems: NavigationItem[] = [
  { id: 'settings', label: 'Asetukset', icon: Settings, implemented: false },
  { id: 'logout', label: 'Kirjaudu ulos', icon: LogOut, implemented: true, action: 'logout' },
];

export const utilityNavigationItems: NavigationItem[] = [
  { id: 'search', label: 'Haku', icon: Search, implemented: false },
  { id: 'help', label: 'Ohje', icon: CircleHelp, implemented: false },
  { id: 'settings', label: 'Asetukset', icon: Settings, implemented: false },
  { id: 'profile', label: 'Profiili', icon: CircleUserRound, implemented: false },
];

export function getUnavailableMessage(label: string): string {
  return `Toiminto '${label}' otetaan käyttöön seuraavassa kehitysvaiheessa.`;
}
