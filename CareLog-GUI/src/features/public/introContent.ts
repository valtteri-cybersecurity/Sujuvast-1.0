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

/** One point of a feature; status marks a point that is not in use yet. */
export interface IntroPoint {
  text: string;
  status?: string;
}

export interface IntroFeature {
  icon: LucideIcon;
  title: string;
  points: IntroPoint[];
  /** Shown when the feature is not in use yet. */
  status?: string;
}

/** The features in more detail. Only what the application does is described. */
export const introFeatures: IntroFeature[] = [
  {
    icon: CalendarCheck,
    title: 'Käynnit',
    points: [
      { text: 'Pikamerkintä tavallisiin käynteihin' },
      { text: 'Laaja näkymä lisätietoja varten' },
      { text: 'Suunnitellun käynnin voi merkitä toteutuneeksi' },
    ],
  },
  {
    icon: CalendarDays,
    title: 'Viikkosuunnitelma',
    points: [
      { text: 'Viikko-, kuukausi- ja vuosinäkymä' },
      { text: 'Haku asiakkaan, palvelun ja ajan mukaan' },
      { text: 'Käynnin muokkaus ja peruminen kalenterista' },
    ],
  },
  {
    icon: Users,
    title: 'Asiakkaat',
    // The nickname model is built but closed until the alias gate (X3) opens.
    points: [{ text: 'Asiakas tunnistetaan kutsumanimellä', status: 'Kehitteillä' }, { text: 'Arkistoitu asiakas säilyy historiassa' }],
  },
  {
    icon: CarFront,
    title: 'Reitit ja kilometrit',
    points: [{ text: 'Asiakaskohtaiset vakioreitit' }, { text: 'Kilometrit tallentuvat käynnin yhteyteen' }],
  },
  {
    icon: ReceiptText,
    title: 'Kuittivarasto',
    points: [{ text: 'Kuitit asiakkaan ja käynnin yhteyteen' }, { text: 'Haku ajan ja asiakkaan mukaan' }],
    status: 'Kehitteillä',
  },
  {
    icon: ChartColumn,
    title: 'Raportit',
    points: [{ text: 'Yhteenvedot viikoittain, kuukausittain ja vuosittain' }, { text: 'Vienti Exceliin' }],
  },
];

/** Plain facts about the use of the application. */
export const introEaseOfUse: string[] = [
  'Toimii puhelimella, tabletilla ja tietokoneella.',
  'Isot painikkeet ja selkeät tekstit.',
  'Suomenkielinen käyttöliittymä.',
];
