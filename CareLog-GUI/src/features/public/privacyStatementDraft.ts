// GUI-PUBLIC-03A: the structure of the privacy statement (the owner's 22-point outline). The legal
// content waits for the GUI-PUBLIC-03B gate: a section without verified text says so, and nothing
// is invented (controller, contact details, retention times or legal bases).

export const DRAFT_TEXT = 'Täydennetään ennen julkaisua.';

export interface PrivacySection {
  id: string;
  title: string;
  /** Verified paragraphs; empty while the section waits for its content. */
  paragraphs: string[];
}

/** Sections 4–22 of the outline. 1–3 are the overview, the statement heading and the contents. */
export const privacySections: PrivacySection[] = [
  { id: 'rekisterinpitaja', title: 'Rekisterinpitäjä ja käsittelyroolit', paragraphs: [] },
  { id: 'henkilotiedot', title: 'Käsiteltävät henkilötiedot', paragraphs: [] },
  { id: 'kayttotarkoitukset', title: 'Käyttötarkoitukset ja käsittelyperusteet', paragraphs: [] },
  { id: 'lahteet', title: 'Henkilötietojen lähteet', paragraphs: [] },
  { id: 'kutsumanimimalli', title: 'Kutsumanimimalli', paragraphs: [] },
  { id: 'sijaintitiedot', title: 'Sijaintitietojen käsittely', paragraphs: [] },
  { id: 'kuitit', title: 'Kuitit ja tiedostoliitteet', paragraphs: [] },
  { id: 'vastaanottajat', title: 'Tietojen vastaanottajat', paragraphs: [] },
  { id: 'siirrot', title: 'Kansainväliset siirrot', paragraphs: [] },
  { id: 'sailytysajat', title: 'Säilytysajat', paragraphs: [] },
  { id: 'suojaaminen', title: 'Tietojen suojaaminen', paragraphs: [] },
  {
    id: 'evasteet',
    title: 'Evästeet ja selaimen tallennustila',
    // Source: carelog/api/session_transport.py (cookie names, SameSite=Strict, __Host- prefix),
    // carelog/api/v1/routers/auth.py and lifecycle.py (where they are set); CareLog-GUI/src uses
    // no localStorage, sessionStorage or IndexedDB.
    paragraphs: [
      'Sujuvast käyttää vain palvelun toiminnalle välttämättömiä evästeitä: istuntoeväste, kaksivaiheisen tunnistautumisen eväste ja pyyntöjen väärentämisen estävä CSRF-eväste. Tilin käyttöönotossa, tilin palauttamisessa ja lisävarmennuksessa käytetään lisäksi lyhytaikaista prosessievästettä.',
      'Analytiikka- tai mainosevästeitä ei käytetä. Sujuvast ei tallenna tietoja selaimen tallennustilaan.',
    ],
  },
  { id: 'edellytykset', title: 'Tietojen antamisen edellytykset', paragraphs: [] },
  {
    id: 'automaattinen-paatoksenteko',
    title: 'Automaattinen päätöksenteko ja profilointi',
    // Verified by A (GUI-PUBLIC-03A review): no decision under Article 22 and no profiling; the
    // sign-in rate limits and lockouts are automatic and are named for transparency.
    paragraphs: [
      'Sujuvast ei tee henkilöä koskevia 22 artiklassa tarkoitettuja automaattisia päätöksiä eikä profiloi henkilöitä. Kirjautumisen tietoturvarajoitukset, kuten liian monien yritysten estäminen, toimivat automaattisesti.',
    ],
  },
  { id: 'oikeudet', title: 'Rekisteröidyn oikeudet', paragraphs: [] },
  { id: 'oikeuksien-kayttaminen', title: 'Oikeuksien käyttäminen', paragraphs: [] },
  { id: 'valvontaviranomainen', title: 'Valvontaviranomainen', paragraphs: [] },
  { id: 'versio', title: 'Tietosuojaselosteen versio ja muutokset', paragraphs: [] },
  { id: 'yhteystiedot', title: 'Yhteydenottotiedot', paragraphs: [] },
];
