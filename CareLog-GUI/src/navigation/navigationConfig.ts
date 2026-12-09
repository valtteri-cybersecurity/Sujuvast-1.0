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
  Route,
  Search,
  Settings,
  ShieldCheck,
  Users,
  CalendarDays,
} from 'lucide-react';
import type { NavigationItem } from '../types/navigation';

export const publicNavigationItems: NavigationItem[] = [
  { id: 'home', label: 'Etusivu', icon: Home, implemented: true, path: '/kirjaudu' },
  { id: 'introduction', label: 'Esittely', icon: Info, implemented: false },
  { id: 'instructions', label: 'Ohjeet', icon: CircleHelp, implemented: false },
  { id: 'security', label: 'Tietoturva', icon: ShieldCheck, implemented: false },
];

export const authenticatedPrimaryItems: NavigationItem[] = [
  { id: 'home', label: 'Etusivu', icon: Home, implemented: true, path: '/etusivu' },
  { id: 'week', label: 'Viikkosuunnitelma', icon: CalendarDays, implemented: false },
  { id: 'customers', label: 'Asiakkaat', icon: Users, implemented: false },
  { id: 'services', label: 'Palvelut', icon: Layers3, implemented: false },
  { id: 'routes', label: 'Reitit', icon: Route, implemented: false },
  { id: 'reports', label: 'Raportit', icon: BarChart3, implemented: false },
];

export const bottomNavigationItems: NavigationItem[] = [
  { id: 'visit', label: 'Luo käynti', icon: CalendarPlus, implemented: true, path: '/luo-kaynti' },
  { id: 'trip', label: 'Luo matka', icon: CarFront, implemented: false },
  { id: 'week', label: 'Viikkosuunnitelma', icon: CalendarDays, implemented: false },
  { id: 'reports', label: 'Raportit', icon: BarChart3, implemented: false },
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
