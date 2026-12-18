# 09 – Geofencing Engine: määränpäiden tunnistus

> **Sujuvast 2.0:n suunnitteluluonnos.** Ei kuulu Sujuvast 1.0:aan.
> Hyväksymätön ehdotus, ei tuotantovaatimus. Toteutus **NO-GO**.
> Kaikki tässä olevat raja-arvot ovat ehdotuksia, eivät hyväksyttyjä
> vaatimuksia. Dokumentti säilytetään GPS-01R:n mukaisesti.
>
> Smart Destinations on 2.0:ssa oletuksena pois käytöstä. Profiilin tai
> toimialan valinta ei aktivoi sijaintitietojen pysyvää tallennusta.
>
> Laadittu 10.12.2026 GPS-01:n lisävaatimuksena; siirretty 2.0:aan
> GPS-01R:ssä (10.12.2026).

## 1. Yhteenveto

| Asia | Ratkaisu |
| --- | --- |
| Tunnistustapa | **Mittaukseen sidottu geofencing:** tunnistus laitteen moottorissa samoista sijaintipisteistä kuin matkan mittaus, vain aktiivisen mittauksen aikana |
| Käyttöjärjestelmän geofence-rajapinnat | **Ei käytetä** 1.0:ssa (vaativat "aina"-luvan ja toimisivat jatkuvasti, luku 6) |
| Kohteiden koordinaatit | **Vain laitteessa**, käyttäjän itse tallentamina, Capacitor-sovelluksen suojatussa tallennuksessa |
| Selain / PWA | Koordinaatteja ei tallenneta → määränpäiden tunnistus ei ole käytössä (päätös G-02) |
| Backend | Ei koordinaatteja. Vain loogiset pysähdykset (`home`/`client`/`place`) kuten PRIV-01:ssä |
| Tunnistuksen seuraukset | Ilmoitus, pysähdysehdotus katselmointiin ja ehdotus lopettaa matka. **Ei koskaan** käynnin kuittausta, työaikaa eikä automaattista tallennusta |

## 2. Ristiriita aiempien päätösten kanssa

Lisävaatimus edellyttää, että koordinaatteja tallennetaan **pysyvästi**.
Aiemmat päätökset:

| Päätös | Sisältö | Vaikutus |
| --- | --- | --- |
| PRIV-DATA-009 | Ei koordinaatteja API:ssa, tietokannassa, lokeissa eikä tiedostometatiedoissa | Laitteen paikallista tallennusta ei mainita → paikallinen tallennus **ei riko** sanamuotoa, backend-tallennus rikkoisi |
| PRIV-01 03 luku 6.2 | `places`-taulussa kielletty: koordinaatit | Pysyy voimassa: koordinaatteja ei viedä `places`-tauluun |
| PRIV-01 rev. 2 D7 | "Raakoja koordinaatteja ei tallenneta pilveen" | Backend-tallennus vaatisi D7:n kumoamisen |
| GPS-ADR-04 | Ei sijaintia pysyvään tallennukseen | **Pysyy sitovana 1.0:ssa.** Tämän dokumentin poikkeus (kohteiden keskipisteet, GPS-ADR-11) koskee vain 2.0:aa eikä muuta 1.0:n kieltoa. |

Tämä on uusi henkilötietoryhmä, ja PRIV-agentin on hyväksyttävä se (X9).

**Erityinen riski:** asiakaskohteen koordinaatti on käytännössä
kotihoidon asiakkaan kodin sijainti. Yhdistettynä tietoon, että
kotona käy hoiva- tai palvelutyöntekijä, siitä voi päätellä asiakkaan
palvelutarpeen ja mahdollisesti terveydentilan. Tämä nostaa
vaikutustenarvioinnin (DPIA, OD-L-09) tarpeen pakolliseksi ennen
tuotantoa (G-10).

## 3. Tietomalli (laitteessa)

### 3.1 `SavedDestination`

| Kenttä | Tyyppi | Huomio |
| --- | --- | --- |
| `id` | UUID v4 | Laitteessa luotu |
| `userId`, `organizationId` | number | Sidonta: vieraan käyttäjän kohteita ei koskaan ladata |
| `kind` | `'home' \| 'client' \| 'place'` | PRIV-01:n pysähdyslajit |
| `refId` | number \| null | `client_id` tai `place_id`; `home`: null |
| `centerLatE7`, `centerLonE7` | kokonaisluku (aste × 10⁷) | Kokonaisluku: deterministinen vertailu, ei liukulukujen sarjallistusvaihtelua |
| `radiusM` | kokonaisluku | Konfiguroitava, 30–500 |
| `savedAccuracyM` | kokonaisluku | Tallennushetken tarkkuus (näytetään käyttäjälle, käytetään säteen alarajana) |
| `createdAt`, `lastMatchedAt` | päivä (ei kellonaikaa) | Vanhenemista varten (G-09); päivätarkkuus minimoi aikaleimat |

**Ei tallenneta:** nimeä tai kutsumanimeä (nimi haetaan sovelluksen
muistissa olevasta asiakas- tai paikkalistasta näytettäessä; ilman yhteyttä
näytetään "Asiakaskohde" tai "Paikka"), osoitetta, saapumis- tai
poistumishistoriaa, käyntikertoja, aikaleimoja kellonajan tarkkuudella.

Rajat: enintään `maxDestinations` = 200 kohdetta käyttäjää kohden
laitteessa (kotihoidon yrittäjän asiakasmäärä + asiointipaikat).

### 3.2 Kohteen tallentaminen ("Tallenna nykyinen sijainti kohteeksi")

1. Käyttäjä valitsee lajin ja viittauksen (asiakas, oma paikka tai Koti).
2. Sovellus kertoo: "Sijainti tallennetaan vain tähän puhelimeen."
3. Sijaintilähde käynnistetään lyhyesti (etualalla, while-in-use-lupa).
4. Keskipiste on enintään `saveWindowMs` (20 s) aikana kerättyjen,
   ehdon `accuracy ≤ saveMaxAccuracyM` (30 m) täyttävien pisteiden
   tarkkuuspainotettu keskiarvo (paino 1/accuracy², paikallisessa
   tasokoordinaatistossa 03 luvun 2.3 kaavalla). Vähintään 3 pistettä.
5. Jos ehto ei täyty: "Sijainti on liian epätarkka. Yritä ulkona." Mitään
   ei tallenneta.
6. Päällekkäisyystarkistus (luku 4.5) ennen tallennusta.
7. Pisteet hävitetään muistista heti, kun keskipiste on laskettu.

Saman kohteen uudelleentallennus korvaa keskipisteen (ei historiaa).

### 3.3 Säilytys ja suojaus

| Ympäristö | Tallennus | Suojaus |
| --- | --- | --- |
| Android (Capacitor) | Sovelluksen yksityinen tiedosto | Sovelluksen sandbox + laitteen tiedostopohjainen salaus. Lisäsalaus Android Keystoren ei-vietävällä avaimella **alustan rajapinnoilla** (ei omaa algoritmia). Huom: `androidx.security:security-crypto` -kirjaston kaikki rajapinnat on merkitty vanhentuneiksi alustan rajapintojen ja suoran Keystore-käytön hyväksi (Jetpack Security -julkaisutiedot, 1.1.0-alpha07/beta01). SEC katselmoi integraation. |
| iOS (Capacitor) | Tiedosto Data Protection -luokalla, tai Keychain | **[VAHVISTAMATON]** Täysi suojaus (`complete`) estää lukemisen laitteen ollessa lukittuna; siksi kohteet ladataan muistiin mittauksen alkaessa (laite auki) ja pidetään muistissa mittauksen ajan |
| Selain / PWA | **Ei tallenneta** | IndexedDB ei tarjoa sovelluskohtaista suojausta: jaetut laitteet ja selainprofiilit, XSS-vaikutus, eikä tunnistus toimi näytön ollessa lukittuna (luku 6) |

Ehdotetut suojaukset (2.0; ei lukittuja, avainhallinta, varmuuskopiointi
ja synkronointi ratkaistaan vasta 2.0-suunnittelussa):

- **Varmuuskopioinnin esto:** kohdetiedosto suljetaan pois laitteen
  pilvivarmuuskopioista (Android: varmuuskopiointisäännöt / `allowBackup`;
  iOS: tiedosto varmuuskopioinnin ulkopuolelle). Muuten koordinaatit
  päätyisivät Googlen tai Applen pilveen ilman, että Sujuvast hallitsee sitä.
- Uloskirjautuminen poistaa kohteet (G-08, arvioitava ehdotus).
- Asiakkaan arkistointi tai poisto: kun sovellus seuraavan kerran hakee
  asiakaslistan, kohteet, joiden `refId` ei ole enää aktiivinen, poistetaan.
  Jäännösriski: offline-laite poistaa ne vasta yhteyden palattua (T21).
- Käyttämätön kohde (`lastMatchedAt` yli 12 kk): sovellus ehdottaa poistoa
  (G-09).
- Käyttäjä voi listata ja poistaa kaikki kohteet ("Poista kaikki tästä
  puhelimesta").

## 4. Tunnistusalgoritmi

### 4.1 Syöte ja rakenne

Puhdas TypeScript-moduuli `features/measurement/geofence/`:

```ts
export function createGeofenceEngine(config: GeofenceConfig, destinations: SavedDestination[]): GeofenceState;
export function addFix(state: GeofenceState, fix: LocationFix, tripDistanceM: number): { state: GeofenceState; events: GeofenceEvent[] };
export function tick(state: GeofenceState, monotonicMs: number): { state: GeofenceState; events: GeofenceEvent[] };
export function visitedStops(state: GeofenceState): LogicalStop[];   // for the review screen, no coordinates

export type GeofenceEvent =
  | { type: 'arrived'; destinationId: string }
  | { type: 'departed'; destinationId: string }
  | { type: 'arrival_ambiguous'; destinationIds: string[] }
  | { type: 'home_returned' }
  | { type: 'suggest_finish' };
```

Syötteenä ovat samat `LocationFix`-pisteet, jotka mittausmoottori
hyväksyi rakenteeltaan ja aikajärjestykseltään (03 luku 3, säännöt 1–3).
Tapahtumissa ei ole koordinaatteja eikä etäisyyksiä.
Ilmoituspolitiikka on erillinen moduuli (`notificationPolicy.ts`), jotta
tunnistus ja ilmoitukset testataan erikseen.

### 4.2 Epätarkkuuden huomioiminen

Jokaiselle kohteelle lasketaan etäisyys `d` keskipisteeseen (03 luku 2.3)
ja verrataan pisteen tarkkuuteen `acc`:

| Luokitus | Ehto | Merkitys |
| --- | --- | --- |
| Ei käytetä | `acc > min(geofenceMaxAccuracyM, radiusM)` | Liian epätarkka päättelyyn; tila ei muutu |
| Varmasti sisällä | `d + acc ≤ radiusM` | Koko epävarmuusympyrä alueella |
| Varmasti ulkona | `d − acc ≥ radiusM + exitMarginM` | Koko ympyrä alueen ja marginaalin ulkopuolella |
| Epävarma | muut | Tila ei muutu (hystereesi) |

Säteen alaraja: `radiusM ≥ max(30, 2 × savedAccuracyM)`, jotta
epätarkasti tallennettu keskipiste ei tuota jatkuvia virhetunnistuksia.

### 4.3 Kohdekohtainen tilakone

```text
OUTSIDE --varmasti sisällä--> ENTERING
ENTERING --varmasti sisällä ≥ dwellEnterMs ja ≥ minFixesInside--> INSIDE   [arrived]
ENTERING --varmasti ulkona--> OUTSIDE
INSIDE --varmasti ulkona--> LEAVING
LEAVING --varmasti ulkona ≥ dwellExitMs--> OUTSIDE   [departed]
LEAVING --varmasti sisällä--> INSIDE
```

Viipymäehto on keskeinen suoja vääriä saapumisilmoituksia vastaan: 100 m:n
säteen läpi ajo 50 km/h:ssa kestää noin 14 s, joten 60 s:n viipymä ei
täyty ohi ajettaessa. Liikenneruuhka kohteen kohdalla voi silti täyttää
ehdon. Hyväksytty riski, koska tunnistus on vain ehdotus.

### 4.4 Mittauksen alku kohteessa

Jos mittaus alkaa kohteen sisältä (tyypillisesti kotoa), kohde merkitään
tilaan `INSIDE` ilman ilmoitusta ja lisätään ensimmäiseksi pysähdykseksi.
Poistuminen tuottaa `departed`-tapahtuman.

### 4.5 Päällekkäiset alueet

- **Tallennettaessa:** jos keskipisteiden etäisyys `< max(r1, r2) / 2`,
  kyse on käytännössä samasta paikasta: tarjotaan olemassa olevan kohteen
  päivitystä, uutta ei luoda. Jos etäisyys `< r1 + r2`, varoitetaan ja
  ehdotetaan pienempää sädettä.
- **Tunnistettaessa:** jos useampi kohde täyttää saapumisehdon samaan
  aikaan, valitaan pienin suhde `d / radiusM`. Jos kahden parhaan suhteiden
  ero on alle `ambiguityRatio` (0,2), syntyy `arrival_ambiguous`, ja
  käyttäjä valitsee katselmoinnissa (esim. kerrostalo, jossa asuu kaksi
  asiakasta). Moottori ei arvaa.

### 4.6 Kotiin palaaminen ja matkan päättäminen

`home_returned` syntyy, kun lajin `home` kohde siirtyy tilaan `INSIDE` ja
joko (a) mittauksen aikana on aiemmin poistuttu kotoa tai (b) mitattu
matka on vähintään `homeReturnMinTripM` (300 m). Tämän jälkeen
`suggest_finish`: "Olet kotona. Lopetetaanko mittaus?" Painike vie
normaaliin `STOP`-siirtymään ja katselmointiin.

- Mittausta **ei lopeteta automaattisesti** (G-06, oletus pois).
- Muistutus enintään kerran uudelleen `homeFinishReminderMs` (15 min)
  jälkeen, jos mittaus on yhä käynnissä kotona.
- Paikallaan olo kotona ei kasvata matkaa (03 luku 3.2), joten unohtunut
  lopetus ei paisuta kilometrejä. `maxDurationMs` rajaa keston.

### 4.7 Useat määränpäät ja pysähdysehdotus

`visitedStops()` palauttaa vahvistettujen saapumisten järjestyksen
loogisina pysähdyksinä (`kind`, `refId`), peräkkäiset samat yhdistettyinä,
enintään 12 (PRIV-01:n raja). Katselmoinnissa lista esitäytetään
`driven_trip_stops`-ehdotukseksi, ja käyttäjä voi muokata sitä. Saapumis- ja
poistumisaikoja **ei** lähetetä eikä tallenneta: pysähdyslista on sama
tieto, jonka käyttäjä voisi valita käsin.

### 4.8 Mitä tunnistus ei tee

- Ei kuittaa käyntiä, ei aseta käynnin alku- tai loppuaikaa eikä luo
  työaikamerkintää. Ei esitäytä aikoja geofence-tapahtumista.
- Ei tallenna matkaa ilman katselmointia.
- Ei toimi ilman käyttäjän aloittamaa mittausta.
- Ei lähetä mitään palvelimelle.

## 5. Ilmoitukset ja toistuvien ilmoitusten esto

| Sääntö | Oletus | Perustelu |
| --- | --- | --- |
| Yksi saapumisilmoitus kohdetta kohden jaksoa `INSIDE` kohden | – | Hystereesi estää välkkymisen |
| Uudelleensaapumisen viive saman kohteen jälkeen | `rearrivalCooldownMs` 10 min | Kauppaan palaaminen auton luo ei toista ilmoitusta |
| Ilmoitusten vähimmäisväli | `minNotificationIntervalMs` 60 s | Tiheät kohteet (kerrostalot) |
| Enimmäismäärä mittausta kohden | `maxNotificationsPerTrip` 20 | Häiriösuoja |
| Monitulkintainen saapuminen | Ilmoitus "Olet saapunut määränpäähän" ilman nimeä | Valinta katselmoinnissa |
| Lukitusnäytön sisältö | "Olet saapunut määränpäähän" – **ei kutsumanimeä** | Ohikulkija ei näe asiakkaan nimeä (T18) |
| Ilmoituslupa | Pyydetään vasta, kun käyttäjä ottaa määränpäiden tunnistuksen käyttöön | Lupa vain tarpeeseen (G-11) |

Sovelluksen ollessa näkyvissä ilmoitus näytetään sovelluksen omana
tilarivinä (ei järjestelmäilmoitusta). Taustalla (vain Capacitor)
käytetään paikallista järjestelmäilmoitusta tai Androidin
etualapalvelun ilmoituksen päivitystä.

## 6. Alustat ja näytön lukitus

| Alusta | Etuala | Näyttö lukittuna / taustalla | Huomio |
| --- | --- | --- | --- |
| A. Selain | Toimisi, mutta koordinaatteja ei tallenneta (G-02) | **Ei:** W3C, päivitykset vain näkyville dokumenteille | Tunnistus pois käytöstä |
| B. PWA | Kuten A | **Ei**, sama syy. Mobiiliselaimissa ilmoitukset vaativat service workerin pysyvät ilmoitukset (MDN Notifications API), mutta ilman sijaintia ei ole tunnistettavaa | Tunnistus pois käytöstä |
| C. Capacitor Android | Kyllä | **Kyllä mittauksen aikana:** sama etualapalvelu (`location`-tyyppi), joka käynnistetään sovelluksen ollessa näkyvissä FINE/COARSE-luvalla (varmennettu, GPS-01 02 luku 2.1). Ei lisälupia sijainnille. Ilmoituslupa Android 13+ **[VAHVISTAMATON]** | Suositus |
| C. Capacitor iOS | Kyllä | **Kyllä mittauksen aikana [VAHVISTAMATON]:** taustasijaintitila etualalla aloitetulla mittauksella | Kenttätesti F15 |
| D. Natiivi | Kuten C | Kuten C | Ei lisäarvoa |
| Käyttöjärjestelmän geofence-rajapinnat (Android Geofencing, iOS region monitoring) | – | Toimisivat myös ilman mittausta | **Hylätty 1.0:ssa** **[VAHVISTAMATON, dokumentaatio ei latautunut]:** vaativat taustasijaintiluvan / "aina"-luvan, Android Play-palvelut, ja ne ovat jatkuvaa sijainnin valvontaa laitteessa. PRIV-01 kieltää "aina"-luvan. Tunnettuja rajoituksia ovat kohdemäärän katot ja viiveet. |

Johtopäätös: tunnistus toimii luotettavasti näytön ollessa lukittuna
**vain Capacitor-toteutuksessa ja vain mittauksen aikana**. Se ei lisää
sijaintilupia eikä akkukuormaa mittaukseen verrattuna: 200 kohteen
etäisyyslaskenta pistettä kohden vie mikrosekunteja.

## 7. Offline

Kaikki tunnistus tapahtuu laitteessa: kohteet, laskenta ja ilmoitukset
toimivat ilman verkkoa. Verkkoa tarvitaan vain nimien näyttämiseen
(viimeksi haetusta listasta muistissa) ja poistettujen asiakkaiden
kohteiden siivoukseen (luku 3.3).

## 8. Vaihtoehto: salattu backend-tallennus

Arvioitu PRIV- ja SEC-agenttien vastuualueiden näkökulmasta. Tämä on
GPS-agentin arvio, ei agenttien yhteinen päätös: kysymykset luvussa 9.

| Vaihtoehto | Kuvaus | Hyödyt | Haitat | Arvio |
| --- | --- | --- | --- | --- |
| **L. Vain laite** | Luvut 3–7 | Ei pilvikoordinaatteja, D7 ja PRIV-DATA-009 pysyvät; ei kustannusta; offline | Laitteen vaihto → kohteet tallennetaan uudelleen; useampi laite ei jaa kohteita | **Suositus 1.0** |
| B1. Palvelinpuolen salaus | Nykyinen kirjekuorisalaus (`security/envelope.py`, KMS) uuteen tauluun | Monilaitetuki, varmuuskopio; infrastruktuuri on olemassa | Palvelin voi purkaa → Sujuvast käsittelee kotihoidon asiakkaiden kotien sijainteja; murron vaikutus suuri; kumoaa D7:n ja PRIV-DATA-009:n; DPIA ja käsittelijäsopimus laajenevat; KMS-kutsut (pieni kustannus) | **Hylätään** |
| B2. Päästä päähän -salaus | Laite salaa, palvelin säilyttää salatekstin, avain vain käyttäjän laitteilla | Palvelin ei näe koordinaatteja; monilaitetuki | Avainten hallinta, palautus ja laitteiden välinen siirto ovat oma kryptografinen protokolla → ristiriidassa vaatimuksen "älä toteuta omaa salausta" kanssa, ellei käytetä katselmoitua valmista protokollaa; avaimen menetys = kohteiden menetys; SEC-työ suuri | **Ei 1.0:ssa;** arvioidaan 2.0:ssa SEC:n suunnittelemana |

Kustannusvertailu: L = 0 €. B1: yksi tietokantarivi ja salaus kohdetta
kohden; KMS-kustannus on vähäinen (PRIV-01 hinnoittelu: 0,000003 USD /
pyyntö). Kustannus ei ratkaise valintaa, tietosuoja ratkaisee.

## 9. Koordinointikysymykset (2.0-backlog)

Kysymyksiä ei ole lähetetty PRIV- eikä SEC-agenteille. GPS-01R:n mukaan
ne siirretään Sujuvast 2.0:n backlogiin, eikä niitä käsitellä ennen
2.0-päätöstä. Geofencing ei estä 1.0:n PRIV- tai SEC-työtä.

| Kenelle | Kysymys |
| --- | --- |
| PRIV | X9: hyväksytäänkö uusi tietoryhmä "kohteen keskipiste, vain laitteessa" ja uusi vaatimus (ehdotus PRIV-DATA-020: "Kohteiden koordinaatit tallennetaan vain käyttäjän laitteeseen, käyttäjän nimenomaisesta toimesta, ilman nimeä ja ilman tapahtumahistoriaa; ei backendiin eikä laitteen pilvivarmuuskopioon")? |
| PRIV | DPIA-tarve (OD-L-09) ja rekisteriselosteen / informoinnin kuvaus laitteessa käsiteltävästä sijainnista; rekisteröidyn oikeuksien toteutuminen offline-laitteessa (T21) |
| PRIV | Hyväksytäänkö B1:n hylkäys ja B2:n siirto versioon 2.0? |
| SEC | Android Keystore- ja iOS Data Protection -integraation katselmointi; varmuuskopioinnin esto; uloskirjautumisen poistologiikka |
| SEC | B2:n toteutettavuus versiossa 2.0 valmiilla protokollalla |
| PROFILE | Vahvistus, että `refId` = `client_id` riittää eikä profiilikenttiä tarvita laitteessa |

## 10. Konfiguraatio (2.0-ehdotus)

Alla olevat arvot ovat suunnitteluehdotuksia. Ne eivät ole hyväksyttyjä
tuotantovaatimuksia, ja 2.0-päätös voi muuttaa niitä.

| Avain | Oletus | Sallittu | Perustelu |
| --- | --- | --- | --- |
| `defaultRadiusM` | 100 | 30–500 | GNSS-paikannus on tyypillisesti 5–15 m avoimella taivaalla ja 20–50 m rakennusten keskellä; pysäköinti voi olla 50–100 m ovesta |
| `saveMaxAccuracyM` | 30 | 10–50 | Keskipisteen laatu |
| `saveWindowMs` | 20 000 | 5 000–60 000 | Keskiarvo |
| `geofenceMaxAccuracyM` | 50 | 10–100 | 03 luku 3.1 |
| `exitMarginM` | 50 | 10–200 | Hystereesi |
| `dwellEnterMs` | 60 000 | 10 000–600 000 | Ohi ajo ei laukaise |
| `minFixesInside` | 3 | 1–20 | Yksittäinen piste ei riitä |
| `dwellExitMs` | 60 000 | 10 000–600 000 | Hystereesi |
| `ambiguityRatio` | 0,2 | 0–0,5 | 4.5 |
| `homeReturnMinTripM` | 300 | 0–5 000 | 4.6 |
| `homeFinishReminderMs` | 900 000 | 60 000–3 600 000 | 4.6 |
| `rearrivalCooldownMs` | 600 000 | 0–3 600 000 | 5 |
| `minNotificationIntervalMs` | 60 000 | 0–600 000 | 5 |
| `maxNotificationsPerTrip` | 20 | 1–100 | 5 |
| `maxDestinations` | 200 | 1–1 000 | 3.1 |

Säde on kohdekohtainen ja käyttäjän muutettavissa sallituissa rajoissa.

## 11. Testit

Synteettiset kohteet ja reitit kuten 07 luvussa 1 (keksityt koordinaatit).

| # | Skenaario | Hyväksyntä |
| --- | --- | --- |
| G01 | Saapuminen ja 90 s viipymä | Yksi `arrived` |
| G02 | Ohi ajo 50 km/h säteen läpi | Ei tapahtumaa |
| G03 | Kohina rajalla (σ 20 m, d ≈ r) 30 min | Ei välkkymistä: enintään 1 saapuminen |
| G04 | Epätarkat pisteet (acc > raja) sisällä | Ei tilamuutosta |
| G05 | Kaksi päällekkäistä kohdetta, suhteiden ero < 0,2 | `arrival_ambiguous` |
| G06 | Paluu samaan kohteeseen 5 min jälkeen | Ei uutta ilmoitusta (viive) |
| G07 | Koti → A → kauppa → A → koti | `visitedStops` = home, A, place, A, home; `home_returned` + `suggest_finish` kerran (+ muistutus 15 min) |
| G08 | Mittaus alkaa kotoa | Koti ensimmäisenä, ei saapumisilmoitusta |
| G09 | Kohteen tallennus: 5 hyvää pistettä / vain epätarkkoja | Keskipiste ±2 m / hylkäys |
| G10 | Päällekkäinen tallennus | Päivitysehdotus / varoitus |
| G11 | Tallennettu JSON | Ei nimiä, ei aikaleimoja kellonajan tarkkuudella, ei tapahtumia |
| G12 | Toisen käyttäjän kohteet | Ei ladata |
| G13 | Poistettu asiakas listassa | Kohde poistuu |
| G14 | Ilmoitusteksti | Lukitusnäytön teksti ei sisällä kutsumanimeä |
| G15 | Tunnistus ei kutsu käyntirajapintoja | Gateway-mock: ei käyntikutsuja mistään tapahtumasta |
| G16 | Suorituskyky | 200 kohdetta × 28 800 pistettä ≤ 1 s CI:ssä |
| G17 | Tila × tapahtuma -matriisi kohdetilakoneelle | Kielletyt siirtymät eivät muuta tilaa |

Kenttätestit (GPS-08): F14 saapuminen ja poistuminen 10 kohteessa näyttö
lukittuna (Android), F15 sama iOS:llä, F16 kerrostalo ja tiheä taajama
(väärät tunnistukset < 5 %), F17 ohi ajo 20 kertaa (0 väärää
saapumista), F18 laitteen varmuuskopio ei sisällä kohdetiedostoa.

## 12. Sujuvast 2.0 -roadmap

Vaiheet eivät kuulu Sujuvast 1.0:n toteutusjärjestykseen. Kaikki ovat NO-GO.

| Vaihe (2.0) | Sisältö | Vastaa luonnoksen lukua | Tila |
| --- | --- | --- | --- |
| GPS-2.0-01 | Määränpäiden tietosuoja-arkkitehtuuri ja hyväksynnät (G-01…G-11, X9, DPIA) | 2, 3.3, 9, 10 | NO-GO |
| GPS-2.0-02 | Turvallinen määränpäiden tallennus ja elinkaari (Keystore / Data Protection, varmuuskopioinnin esto, poisto) | 3, 7, 8 | NO-GO |
| GPS-2.0-03 | Geofencing Engine: `geofence/`-moduuli ja testit G01–G13, G15–G17 | 4, 11 | NO-GO |
| GPS-2.0-04 | Saapumis- ja poistumisilmoitukset, lukitusnäytön teksti | 5, 6 | NO-GO |
| GPS-2.0-05 | Määränpäiden hallinnan GUI (tallennus, lista, poisto) | 3.2, 3.3 | NO-GO |
| GPS-2.0-06 | Integraatiot, kenttätestit F14–F18, turvallisuushyväksyntä | 6, 11 | NO-GO |

Moottorin etäisyyslaskenta (GPS-02) on yleiskäyttöinen. Geofencing ei
vaadi sitä erikseen, eikä GPS-02–GPS-04 riipu geofencingistä.
