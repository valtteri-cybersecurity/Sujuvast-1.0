import { Calendar, CalendarDays, CarFront, ChartColumn, ReceiptText, Users } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';

export interface PublicFeature {
  icon: LucideIcon;
  title: string;
  text: string;
}

/** The six features of the public home page, in the order of the approved mockup. */
export const publicFeatures: PublicFeature[] = [
  { icon: Calendar, title: 'Käynnit', text: 'Luo ja seuraa päivän työt helposti.' },
  { icon: CalendarDays, title: 'Viikkosuunnitelma', text: 'Näe viikon kokonaisuus yhdellä silmäyksellä.' },
  { icon: Users, title: 'Asiakkaat', text: 'Pidä asiakastiedot hyvässä järjestyksessä.' },
  { icon: CarFront, title: 'Reitit ja kilometrit', text: 'Seuraa matkoja ja ajokilometrejä vaivattomasti.' },
  { icon: ReceiptText, title: 'Kuittivarasto', text: 'Tallenna kuitit ja löydä ne asiakaskohtaisesti.' },
  { icon: ChartColumn, title: 'Raportit', text: 'Muodosta yhteenvetoja ja vie tiedot eteenpäin.' },
];

// The owner's rule goes before the mockup: no absolute security promise (GUI-PUBLIC-01, point 3).
export const SECURITY_LINE = 'Tietoturva on suunniteltu mukaan alusta asti.';
