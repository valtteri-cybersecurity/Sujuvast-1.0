import {
  BarChart3,
  CalendarPlus,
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
import { isBackendMode, isDevPreviewEnabled } from '../app/env';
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

// Luo käynti is the main action: first after Etusivu in the sidebar and first in the bottom bar.
const visitItem: NavigationItem = {
  id: 'visit',
  label: 'Luo käynti',
  icon: CalendarPlus,
  implemented: true,
  path: '/luo-kaynti',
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
  { id: 'home', label: 'Etusivu', icon: Home, implemented: true, path: '/' },
  { id: 'introduction', label: 'Esittely', icon: Info, implemented: true, path: '/esittely' },
  { id: 'instructions', label: 'Ohjeet', icon: CircleHelp, implemented: false },
  { id: 'security', label: 'Tietoturva', icon: ShieldCheck, implemented: false },
];

export const authenticatedPrimaryItems: NavigationItem[] = [
  { id: 'home', label: 'Etusivu', icon: Home, implemented: true, path: '/etusivu' },
  visitItem,
  visitsItem,
  { id: 'customers', label: 'Asiakkaat', icon: Users, implemented: true, path: '/asiakkaat' },
  { id: 'services', label: 'Palvelut', icon: Layers3, implemented: true, path: '/palvelut' },
  { id: 'routes', label: 'Reitit', icon: Route, implemented: true, path: '/reitit' },
  ...(isDevPreviewEnabled() && !isBackendMode() ? [receiptsItem] : []),
  reportsItem,
];

// Trips are recorded with a visit and kept in Reitit; the bar has no separate trip action.
export const bottomNavigationItems: NavigationItem[] = [visitItem, visitsItem, reportsItem];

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
