import { CalendarCheck, CalendarDays, CarFront, ChartColumn, ReceiptText, Users } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';

export interface IntroStep {
  title: string;
  text: string;
}

/** A working day with Sujuvast, in the order the views are used. */
export const introSteps: IntroStep[] = [
  { title: 'Suunnittele viikko', text: 'Lisää tulevat käynnit päivälle tai viikolle ja näe koko viikko kerralla.' },
  { title: 'Kirjaa käynti', text: 'Merkitse käynti tehdyksi pikamerkinnällä tai lisää tarkemmat tiedot laajassa näkymässä.' },
  { title: 'Kirjaa matka', text: 'Valitse tallennettu reitti tai kirjoita kilometrit itse, niin matkat ovat tallessa.' },
  { title: 'Katso yhteenveto', text: 'Raportit kokoavat käynnit, tunnit ja kilometrit jaksoittain ja vievät ne Exceliin.' },
];

export interface IntroFeature {
  icon: LucideIcon;
  title: string;
  points: string[];
  /** Shown when the feature is not in use yet. */
  status?: string;
}

/** The features in more detail. Only what the application does is described. */
export const introFeatures: IntroFeature[] = [
  {
    icon: CalendarCheck,
    title: 'Käynnit',
    points: ['Pikamerkintä tavallisiin käynteihin', 'Laaja näkymä lisätietoja varten', 'Suunnitellun käynnin voi merkitä toteutuneeksi'],
  },
  {
    icon: CalendarDays,
    title: 'Viikkosuunnitelma',
    points: ['Viikko-, kuukausi- ja vuosinäkymä', 'Haku asiakkaan, palvelun ja ajan mukaan', 'Käynnin muokkaus ja peruminen kalenterista'],
  },
  {
    icon: Users,
    title: 'Asiakkaat',
    points: ['Asiakas tunnistetaan kutsumanimellä', 'Arkistoitu asiakas säilyy historiassa'],
  },
  {
    icon: CarFront,
    title: 'Reitit ja kilometrit',
    points: ['Asiakaskohtaiset vakioreitit', 'Kilometrit tallentuvat käynnin yhteyteen'],
  },
  {
    icon: ReceiptText,
    title: 'Kuittivarasto',
    points: ['Kuitit asiakkaan ja käynnin yhteyteen', 'Haku ajan ja asiakkaan mukaan'],
    status: 'Kehitteillä',
  },
  {
    icon: ChartColumn,
    title: 'Raportit',
    points: ['Yhteenvedot viikoittain, kuukausittain ja vuosittain', 'Vienti Exceliin'],
  },
];

/** Plain facts about the use of the application. */
export const introEaseOfUse: string[] = [
  'Toimii puhelimella, tabletilla ja tietokoneella.',
  'Isot painikkeet ja selkeät tekstit.',
  'Suomenkielinen käyttöliittymä.',
];
