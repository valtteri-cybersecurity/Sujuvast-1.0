# 02 – Suositeltu GPS-arkkitehtuuri

## 1. Periaate

**Laite mittaa ja laskee, käyttäjä tarkastaa, palvelin tallentaa yhden
yhteenvedon.** Sijaintipisteet elävät vain mittausmoottorin muistissa.

```mermaid
flowchart LR
    subgraph Laite
      LS[LocationSource<br/>natiivi tai selain] -->|LocationFix muistissa| ENG[MeasurementEngine<br/>puhdas, deterministinen]
      ENG -->|MeasurementSnapshot<br/>ei koordinaatteja| SM[TripStateMachine]
      SM --> ST[(MeasurementStore<br/>vain kertymä, laskurit, tila)]
      SM --> UI[MeasurementControl<br/>tila, km, laatu]
      SM --> Q[SyncQueue]
    end
    Q -->|POST /distance-measurements<br/>1 kutsu / mittaus| API[API / Lambda]
    UI -->|PUT /visits/id/trip tai POST /driven-trips| API
    API --> DB[(PostgreSQL / Aurora DSQL<br/>distance_measurements, driven_trips)]
```

| Kerros | Moduuli (ehdotus) | Riippuvuudet |
| --- | --- | --- |
| Geodesia | `features/measurement/engine/geodesy.ts` | ei mitään |
| Suodatus ja kertymä | `engine/measurementEngine.ts`, `engine/qualityModel.ts`, `engine/config.ts` | geodesy |
| Tilakone | `features/measurement/tripStateMachine.ts` | engine-tyypit |
| Sijaintilähde | `LocationSource`-rajapinta: `browserLocationSource.ts`, `nativeLocationSource.ts` | Geolocation API / natiiviliitännäinen |
| Paikallinen tila | `measurementStore.ts` | IndexedDB tai natiivi tallennus |
| Synkronointi | `measurementGateway.ts` | olemassa oleva `api/client.ts` |
| Käyttöliittymä | `MeasurementControl.tsx`, katselmointinäkymä | olemassa olevat komponentit |
| Backend | PRIV-BE-3: `services/distance_measurements.py`, `services/driven_trips.py` | olemassa oleva autorisointi |

Moottori (GPS-02–04) ei tunne Reactia, selainta, verkkoa eikä
tallennusta: se on puhdas TypeScript-moduuli, jolle syötetään pisteet ja
kellonajat ja joka palauttaa tilan. Siksi se on testattavissa
deterministisesti Vitestillä ilman laitetta.

**Kieli:** moottori kirjoitetaan TypeScriptillä, koska laskenta tapahtuu
laitteessa ja backend ei koskaan näe pisteitä. Python-backendiin ei tarvita
geodesiaa: se validoi vain yhteenvedon uskottavuuden (05 luku 3).

## 2. Selain-, PWA- ja mobiilivertailu

### 2.1 Varmennetut alustarajoitukset

| Asia | Havainto | Lähde |
| --- | --- | --- |
| Suojattu yhteys | Geolocation toimii vain secure contextissa (HTTPS); muuten `PERMISSION_DENIED` | W3C Geolocation (CRD 18.11.2026) §6.5 s. 4; MDN watchPosition |
| Lupa | Käyttäjän nimenomainen lupa, lisäksi Permissions-Policy `geolocation` | MDN watchPosition |
| **Piilotettu sivu** | "Request a position" odottaa, kunnes dokumentti on näkyvä; "Position updates are exclusively for fully-active visible documents" | W3C §6.5 s. 5 ja 7.2.2 |
| Workerit | `Geolocation` on `[Exposed=Window]`: ei service workereissa eikä workereissa | W3C §6 IDL |
| Oletusasetukset | `enableHighAccuracy=false`, `timeout`=ääretön, `maximumAge=0` | W3C §7 |
| Tarkkuus | `coords.accuracy` = säde metreinä 68 %:n luottamustasolla | W3C §6.6, §9.1 |
| Aikaleima | `timestamp` = sijainnin hankinta-aika | W3C §8.2 |
| Wake Lock | Vain aktiivinen dokumentti; lukko vapautuu, kun dokumentti ei ole aktiivinen tai näkyvä; Baseline 2025 | MDN Screen Wake Lock API |
| Capacitor | `@capacitor/geolocation`: "does not support background geolocation directly" | capacitorjs.com/docs/apis/geolocation |
| Android FGS | `foregroundServiceType="location"`, `FOREGROUND_SERVICE_LOCATION`; käynnistys vaatii FINE/COARSE-luvan; taustalta käynnistys vaatii `ACCESS_BACKGROUND_LOCATION` | developer.android.com, fgs service-types |
| Android tausta | Android 8+: taustalla "only a few times each hour"; suositus pyytää sijaintia vain sovelluksen ollessa näkyvissä | developer.android.com, location/background |
| iOS tausta | `UIBackgroundModes: location`, `allowsBackgroundLocationUpdates`, sininen tilailmaisin; When-In-Use riittänee etualalla aloitettuun mittaukseen | **[VAHVISTAMATON]** – Applen sivut eivät latautuneet |

Johtopäätös: **selaimessa ja PWA:ssa mittaus pysähtyy aina, kun näyttö
lukittuu tai sovellus siirtyy taustalle.** Service worker ei voi kiertää
tätä. Tämä on spesifikaation mukainen käytös, ei selainvirhe.

### 2.2 Vaihtoehdot

| Kriteeri | A. Nykyinen React-verkkosovellus | B. Asennettava PWA | C. React + Capacitor | D. Natiivi (Kotlin + Swift) |
| --- | --- | --- | --- | --- |
| Mittaus näyttö päällä, sovellus edessä | Kyllä | Kyllä | Kyllä | Kyllä |
| Mittaus näyttö lukittuna / taustalla | **Ei** (W3C) | **Ei** (W3C) | Kyllä natiivin taustaliitännäisen kautta (Android FGS, iOS taustatila) | Kyllä |
| Wake Lock -apu | Pitää näytön päällä, ei suojaa sovelluksen vaihdolta | Sama | Ei tarvita | Ei tarvita |
| Kaatumisen jälkeinen palautus | Kertymä paikallisesta tilasta, väli menetetty | Sama | Sama + FGS jatkaa, vaikka WebView keskeytyy | Sama |
| Offline | Sivun on oltava jo auki; ilman SW:tä uudelleenlataus ei toimi | SW tarjoaa sovelluskuoren offline | Sovellus paikallisesti | Sovellus paikallisesti |
| Koodin uudelleenkäyttö | 100 % | ~100 % + manifest, SW | React-koodi ~100 %, ohut natiivikerros | 0 % UI:sta |
| Uusia riippuvuuksia | 0 | 0–1 (SW-työkalu valinnainen) | Capacitor-ydin + sijaintiliitännäinen | Kaksi natiiviprojektia |
| Jakelukustannus | 0 | 0 | Apple Developer -jäsenyys ja Google Play -tili, kauppakatselmointi (sijaintiperustelut) | Sama + kaksinkertainen ylläpito |
| Tietosuojariski | Pieni | Pieni | Liitännäisen lähdekoodi tarkastettava (ei telemetriaa, ei verkkoa) | Pienin (oma koodi) |
| Ylläpito | Pienin | Pieni | Kohtalainen | Suurin |

### 2.3 Suositus

**C. React + Capacitor**, ohut oma tai tarkastettu sijaintiliitännäinen.

Perustelu: vaatimus "luotettava toteutuneiden työmatkojen mittaus" sisältää
tavallisen käyttötilanteen, jossa puhelin on lukittuna tai toisessa
sovelluksessa (esim. navigointi tai puhelu) ajon aikana. A ja B eivät pysty
siihen spesifikaation perusteella. D toteuttaa saman kahdesti ilman lisähyötyä.
C käyttää nykyisen React-koodin ja saman TypeScript-moottorin, ja vain
sijaintilähde (`LocationSource`) on natiivi.

Vaiheistus ilman, että mitään hukataan:

1. **GPS-05a (selain, etuala):** sama moottori `browserLocationSource`:lla.
   Toimii vain, kun Sujuvast on näkyvissä ja näyttö päällä (Wake Lock
   pyydetään). Jokainen `visibilitychange → hidden` vie tilaan
   `INTERRUPTED`. Tarkoitettu kehitykseen, kenttätestin ensimmäiseen
   kierrokseen ja vararatkaisuksi. Merkitään käyttöliittymässä
   "pidä Sujuvast auki mittauksen ajan".
2. **GPS-05b (Capacitor):** `nativeLocationSource` taustamittauksella.
   Vaatii päätöksen GPS-ADR-03 (OD-A-02/OD-A-23) ja hyväksynnän ennen
   toteutusta.

PRIV-01 07 luku 9 sanoo: "Selainversiossa painiketta ei näytetä."
GPS-01 ehdottaa lievennystä: selainversiossa mittaus sallitaan etualan
tilassa selkeällä rajoitusilmoituksella, ja laatuluokka kertoo
keskeytyksistä. Päätös D-03 (dokumentti 08).

Sijaintiliitännäisen vaihtoehdot (päätös D-04):

| Vaihtoehto | Kustannus | Riski |
| --- | --- | --- |
| Oma ohut liitännäinen (Android FGS + LocationManager/Fused, iOS CLLocationManager) | 0 €, natiivikoodia arviolta muutamia satoja rivejä | Ylläpito omalla vastuulla |
| Avoimen lähdekoodin yhteisöliitännäinen (esim. Capacitor Community) | 0 € | Tarkastettava: ei verkkoliikennettä, ei telemetriaa, ylläpidon aktiivisuus |
| Kaupallinen taustasijaintiliitännäinen | Lisenssimaksu | **Hylätään:** kustannus, suljettu koodi |

Android: Fused Location Provider on Google Play -palvelun osa. Pelkkä
`LocationManager.GPS_PROVIDER` välttää Play-riippuvuuden, mutta voi
kuluttaa enemmän akkua ja hakea ensimmäisen sijainnin hitaammin.
Kumpikaan ei lähetä sovelluksen tietoja Sujuvastin ulkopuolelle sovelluksen
toimesta; käyttöjärjestelmätason sijaintipalvelut ovat sovelluksen
hallinnan ulkopuolella. Päätös D-05.

## 3. Tietosuoja-arkkitehtuuri

### 3.1 Tietovirrat

| Tieto | Muisti | Pysyvä paikallinen | Verkko | Tietokanta | Loki/telemetria |
| --- | --- | --- | --- | --- | --- |
| Sijaintipiste (lat, lon, accuracy, timestamp, speed) | Vain moottorin sisällä, viimeisin hyväksytty + ankkuri | **Ei koskaan** | **Ei koskaan** | **Ei koskaan** | **Ei koskaan** |
| Kertynyt matka (m), laskurit, laatuluokka | Kyllä | Kyllä (palautusta varten) | Lopuksi | `distance_m`, `quality` | Ei |
| Alku- ja loppuaika | Kyllä | Kyllä | Lopuksi, minuutin tarkkuus | Kyllä | Ei |
| Katkojen määrä ja kesto | Kyllä | Kyllä | **Ei** (vain laatuluokka) | Ei | Ei |
| `client_measurement_id` (UUID v4) | Kyllä | Kyllä | Kyllä | Kyllä | Ei |
| Käyttäjän korjaus | Kyllä | Kyllä (lähettämättä) | Kyllä | `corrected_distance_m` / `driven_trips.distance_km` | Ei |

Sujuvast 1.0 ei tallenna kohteiden keskipisteitä eikä geofence-tapahtumia.
Ne kuuluvat Sujuvast 2.0:n luonnokseen (09), joka ei ole 1.0:n vaatimus.

### 3.2 Tarvitaanko paikallista tallennusta?

**Kyllä, mutta ilman sijaintia.** Kaksi tarvetta:

1. *Offline-synkronointi:* katselmoitu mutta lähettämätön yhteenveto
   (`REVIEWED`, `syncState=pending`) on säilyttävä sovelluksen sulkemisen yli.
2. *Kaatumispalautus:* kertynyt matka ja tila tallennetaan, jotta
   kaatuminen ei hävitä jo mitattua matkaa.

Viimeisintä pistettä **ei tallenneta**. Seuraus: kaatumisen jälkeen
mittausta jatketaan uutena segmenttinä, katkon yli kulkenutta matkaa ei
lasketa ja laatuluokka on `incomplete` (PRIV-01 03 luku 7.2). Tämä on
tietoinen hinta siitä, ettei sijaintia kirjoiteta levylle.

Tallennuksen suojaus ilman omaa kryptografiaa:

| Ympäristö | Tallennus | Suojaus |
| --- | --- | --- |
| Capacitor Android/iOS | Sovelluksen oma sandbox (natiivi tallennus, esim. Preferences-liitännäinen tai tiedosto) | Käyttöjärjestelmän sandbox ja laitteen salaus; sisältö ei ole sijaintitietoa |
| Selain | IndexedDB, oma tietokanta `sujuvast-measurement`, yksi tietue | Selaimen origin-eristys; CSP estää ulkoiset skriptit |

Elinkaari: tietue poistetaan, kun tila on `SAVED` tai `CANCELLED`.
Uloskirjautuminen poistaa lähettämättömät tiedot vasta käyttäjän
vahvistuksen jälkeen (muuten mittaus menetetään huomaamatta). Tietue, joka on
vanhempi kuin `localRecordMaxAgeDays` (oletus 7), näytetään käynnistyksessä
päätettäväksi (lähetä tai hylkää) eikä lähetetä automaattisesti.

### 3.3 Näkyvyys ja hallinta

- Mittaus alkaa vain käyttäjän painalluksesta. Ei automaattista käynnistystä,
  ei ylläpitäjän etäkäynnistystä, ei geoaitoja.
- Sijaintilupa pyydetään vasta "Mittaa matka" -painalluksella; lupaa
  "aina" ei pyydetä (PRIV-01 07 luku 9).
- Aktiivinen mittaus näkyy: sovelluksen tilarivi, Android-etualapalvelun
  pysyvä ilmoitus, iOS:n sijainti-ilmaisin.
- Pause ja Stop pysäyttävät sijaintilähteen (`clearWatch` / natiivi stop),
  eivät vain laskentaa.
- Ylläpitäjä näkee vain tallennetut yhteenvedot (PRIV-01 06 luku 6), ei
  käynnissä olevaa mittausta: palvelin ei tiedä siitä.

### 3.4 Koordinointi PRIV- ja PROFILE-agenttien kanssa

Integraatiosopimukset: dokumentti 08 luku 4. GPS ei lisää yhtään saraketta
tai kenttää PRIV-01:n sopimuksiin ilman PRIV-agentin hyväksyntää.

## 4. Serverless ja Aurora DSQL

| Vaatimus | Toteutuu | Miten |
| --- | --- | --- |
| Ei jatkuvasti käynnissä olevaa palvelinta | Kyllä | Laskenta laitteessa |
| Ei jatkuvia Lambda-kutsuja | Kyllä | 1 kutsu mittausta kohden + 1 matkan tallennus |
| Ei GPS-pisteiden tallennusta | Kyllä | Sopimuksessa ei ole kenttiä pisteille |
| Ei WebSocketia, Redisiä | Kyllä | Pull-malli, laitteen jono |
| Ei maksullista karttaa tai geokoodausta | Kyllä | Geodesia omassa koodissa |

Backend-operaatiot mittausta kohden:

| Operaatio | Kutsuja | Rivejä |
| --- | --- | --- |
| `POST /distance-measurements` | 1 (+ uudelleenyritykset, idempotentti) | 1 INSERT |
| `PUT /visits/{id}/trip` tai `POST /driven-trips` | 1 | 1 matka + 0–12 pysähdystä + `visits.distance_km` |

Aurora DSQL -vaikutukset (lähde `docs/aurora_dsql_compatibility.md`):

- Idempotenssi perustuu `UNIQUE (organization_id, user_id, client_measurement_id)`
  -rajoitteeseen. DSQL:ssä uniikki-indeksi luodaan `ASYNC`; migraatio-
  linjan vastuulla.
- Optimistinen samanaikaisuus: kaksi samanaikaista saman mittauksen
  lähetystä → toinen saa `40001`. Palvelu yrittää uudelleen (1–3) ja
  palauttaa jo tallennetun rivin (200). Tämä kuuluu PRIV-BE-3:n
  uudelleenyritysmalliin, ei GPS:lle erikseen.
- Transaktiot ovat pieniä (≤ 15 riviä), kaukana 3 000 rivin rajasta.
- `BIGINT`-tunnisteet ja `client_measurement_id` UUID:na sopivat DSQL:n
  suosituksiin.
- Tilakone on laitteessa; tietokanta ei tarvitse tilasiirtymälukituksia.

Vaihtoehto kutsujen puolittamiseksi: yhdistetty `POST /driven-trips`, jossa
on upotettu mittaus. Ei suositella 1.0:aan, koska PRIV-01:n erillinen
mittausresurssi sallii mittauksen tallentamisen ennen kuin käyttäjä on
päättänyt, mihin matkaan se liitetään (offline-tilanne). Päätös D-09.

## 5. AWS-kustannusvaikutukset

Arvio perustuu kutsujen ja rivien määrään. Lambda- ja API Gateway
-yksikköhintoja **ei varmennettu tässä työssä**; PRIV-01:n
hintavarmennus (`cryptographic-cost-analysis/04`) kattaa vain KMS:n ja
muut kryptopalvelut.

| Malli | Kutsuja / 30 min matka | Tietokantarivejä | KMS (jos yhteenveto salataan) |
| --- | --- | --- | --- |
| **Suositus: laite laskee** | 2 | 2–14 | 1 GenerateDataKey = 0,000003 USD (PRIV-01 OPT-06) |
| Piste 5 s välein palvelimelle | 360 | 360 | 360 × 0,000003 = 0,0011 USD |
| Piste 1 s välein palvelimelle | 1 800 | 1 800 | 0,0054 USD |

Esimerkki: 100 matkaa / käyttäjä / kk → suositusmallissa 200 API-kutsua
kuukaudessa käyttäjää kohden. GPS-moottori ei lisää kiinteitä
kuukausikuluja. Kiinteät lisäkulut syntyvät vain jakelusta (C):
sovelluskauppojen kehittäjätilit, jotka eivät ole AWS-kuluja.
