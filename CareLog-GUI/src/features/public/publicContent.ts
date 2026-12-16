import { Calendar, CalendarDays, CarFront, ChartColumn, ReceiptText, Users } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';

export interface PublicFeature {
  icon: LucideIcon;
  title: string;
  text: string;
  /** Shown when the feature is not in use yet. */
  status?: string;
}

/** The six features of the public home page, in the order of the approved mockup. */
export const publicFeatures: PublicFeature[] = [
  { icon: Calendar, title: 'Käynnit', text: 'Luo ja seuraa päivän työt helposti.' },
  { icon: CalendarDays, title: 'Viikkosuunnitelma', text: 'Näe viikon kokonaisuus yhdellä silmäyksellä.' },
  { icon: Users, title: 'Asiakkaat', text: 'Pidä asiakastiedot hyvässä järjestyksessä.' },
  { icon: CarFront, title: 'Reitit ja kilometrit', text: 'Seuraa matkoja ja ajokilometrejä vaivattomasti.' },
  { icon: ReceiptText, title: 'Kuittivarasto', text: 'Tallenna kuitit ja löydä ne asiakaskohtaisesti.', status: 'Kehitteillä' },
  { icon: ChartColumn, title: 'Raportit', text: 'Muodosta yhteenvetoja ja vie tiedot eteenpäin.' },
];

// The owner's wording (2026-12-14) replaces the mockup's absolute promise (GUI-PUBLIC-01, point 3).
export const SECURITY_LINE = 'Vahva tietoturva on ollut Sujuvastin suunnittelun lähtökohtana alusta asti.';
