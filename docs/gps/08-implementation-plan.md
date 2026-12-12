# 08 – Toteutusvaiheet, integraatiosopimukset ja päätökset

> **HISTORIALLINEN GPS-04:n osalta (12.12.2026):** vaihejaon ja portit korvaa `11-gps-04a-lifecycle-design.md` §16.

## 1. Vaiheet

Riippumattomuus: **R** = voidaan tehdä ilman Security- ja PROFILE-agenttien
valmistumista; **O** = osittain; **E** = edellyttää muita.

### GPS-02 – Matemaattinen etäisyyslaskentamoottori (R)

| Asia | Sisältö |
| --- | --- |
| Tiedostot | `CareLog-GUI/src/features/measurement/engine/geodesy.ts`, `engine/types.ts`, `engine/config.ts`; testit `CareLog-GUI/tests/unit/measurement/geodesy.test.ts`, `trackFactory.ts`, `prng.ts` |
| Sisältö | WGS84-vakiot, `localEllipsoidDistanceM`, `haversineDistanceM` (oraakkeli), `normalizeLongitudeDelta`, `MeasurementConfig` + `validateConfig`, synteettinen generaattori |
| Ei sisällä | Suodatusta, tilakonetta, Reactia, selain-API:ita |
| Testit | S01, S22, kaavojen ero leveyksillä 55/60/65/70°, konfiguraation rajat, determinismi (sama syöte kahdesti → identtinen) |
| Hyväksyntä | `npm run typecheck`, `lint`, `test` vihreä; ei uusia riippuvuuksia; ei muutoksia muualle |
| Edellyttää | Käyttäjän lupa; D-01 (lähtöhaara, jossa `CareLog-GUI/` on) |

### GPS-03 – Suodatus, laatumalli ja poikkeamat (R)

| Asia | Sisältö |
| --- | --- |
| Tiedostot | `engine/measurementEngine.ts`, `engine/qualityModel.ts`, `engine/accuracyHistogram.ts` |
| Sisältö | 03 luvut 3–4 ja 6: `createEngine`, `addFix`, `tick`, `startSegment`, `markInterruption`, `snapshot`, `restoreFromSnapshot` |
| Testit | S02–S14, S18–S21, S23, suorituskyky ja muisti (07 luku 4), P1 snapshotille |
| Hyväksyntä | Kaikki 07:n moottoriskenaariot rajoissa; O(1)-muisti todennettu |

### GPS-04 – Matkan elinkaari ja tilakone (R)

| Asia | Sisältö |
| --- | --- |
| Tiedostot | `features/measurement/tripStateMachine.ts`, `measurementRecord.ts` (tyypit) |
| Sisältö | 04: tilat, siirtymät, vaikutukset, `syncState`, invariantit |
| Testit | Tila × tapahtuma -matriisi, idempotenssi, lähde-invariantti, S15–S17, S24 (mockatulla tallennuksella ja gatewaylla) |

### GPS-2.0-03 – Geofencing Engine (Sujuvast 2.0, NO-GO, ei kuulu 1.0:aan)

Tämä osio on 2.0-luonnosta (09). Se ei ole osa 1.0:n toteutusjärjestystä.

| Asia | Sisältö |
| --- | --- |
| Tiedostot | `features/measurement/geofence/geofenceEngine.ts`, `destinationRules.ts`, `notificationPolicy.ts`, `geofenceConfig.ts`; testit `tests/unit/measurement/geofence*.test.ts` |
| Sisältö | 09 luvut 3–5 ja 10: kohdetilakone, epätarkkuusluokitus, viipymä, päällekkäisyys, kotiinpaluu, pysähdysehdotus, ilmoitusten esto |
| Testit | G01–G13, G15–G17 (09 luku 11) |
| Riippuvuus | GPS-02 (geodesia, `LocationFix`); itsenäinen GPS-03:sta ja GPS-04:stä, kytketään tilakoneeseen GPS-05:ssä |
| Edellyttää | Erillinen GO, G-01, PRIV:n X9 |

### GPS-05 – Mobiili- ja selainintegraatio, offline (05a: O, 05b: E)

| Osa | Sisältö | Edellyttää |
| --- | --- | --- |
| 05a | `browserLocationSource.ts` (`watchPosition`, `clearWatch`, `enableHighAccuracy`, `maximumAge: 0`, `visibilitychange`, Wake Lock, Web Locks), `measurementStore.ts` (IndexedDB), `measurementGateway.ts` (mock + HTTP), `syncQueue.ts` | D-03; HTTP-gateway vasta GPS-06:n backendin jälkeen |
| 05b | Capacitor-projekti, sijaintiliitännäinen, `nativeLocationSource.ts`, Android FGS + ilmoitus, iOS taustatila, natiivi tallennus | **D-02, D-04, D-05, OD-A-02/23**; SEC: istunto- ja CSRF-mallin sovitus sovellusoriginiin |
| Testit | Yksikkötestit mock-lähteillä; Playwrightin geolocation-emulointi selainpolulle (synteettiset koordinaatit); P1–P3 |
| Rajoite | Ei riippuvuuksia ilman hyväksyntää (Capacitor on uusi riippuvuus) |

### GPS-06 – Backend-, PROFILE- ja raportointi-integraatiot (E)

| Asia | Sisältö |
| --- | --- |
| Omistaja | Taulut ja reitit toteuttaa PRIV-linja (PRIV-DB-2, PRIV-BE-3). GPS-agentti toimittaa: uskottavuussäännöt (05 luku 3), testitapaukset, idempotenssi- ja päällekkäisyysvaatimukset. |
| Raportointi | `distance_class`-erottelu (mitattu / pohja / korjattu / käsin / tuntematon) ja laatuluokan määrät kilometriraporttiin; `reporting/metrics.py` uudet metriikat vain tunnetuista arvoista nykyisen `valid_distance`-periaatteen mukaan |
| Edellyttää | PM-03/PM-04-migraatiot, OD-A-22 (yhteenvedon suojaustaso, SEC), SEC:n nopeusrajoituspolitiikka, PROFILE: Alias-pysähdykset |

### GPS-07 – GUI-integraatio (E)

| Asia | Sisältö |
| --- | --- |
| Tiedostot | `features/measurement/MeasurementControl.tsx`, katselmointinäkymä, kytkentä `TripFields`-komponenttiin ("Kirjaa matka" → mitattu arvo), itsenäisen matkan näkymä |
| Säännöt | Tiivis käyttöliittymä, ei karttaa, ei koordinaatteja, ei nopeutta; "Kirjaa matka" oletuksena päällä; käsin kirjaus aina mahdollinen |
| Edellyttää | GUI-linjan nykytila, GPS-04/05, GPS-06:n API |

### GPS-08 – Kenttätestaus, turvallisuuskatselmointi, tuotantohyväksyntä (E)

| Asia | Sisältö |
| --- | --- |
| Kenttätestit | 07 luku 5 (F1–F13) |
| Katselmointi | Riippumaton tietoturvakatselmointi (05 uhat), liitännäisen koodikatselmointi, verkkoliikennekaappaus |
| Lukitus | Raja-arvojen lukitus ADR:llä, OD-A-23-päätös näytön perusteella, DPIA-tarvearvio (OD-L-09) |
| GO-ehto | F1/F2 rajoissa, ei koordinaatteja tallennuksessa tai verkossa, kaikki avoimet D-päätökset tehty |

### Rinnakkaisuus

```mermaid
flowchart LR
    G2[GPS-02 R] --> G3[GPS-03 R] --> G4[GPS-04 R] --> G5a[GPS-05a O]
    G5a --> G5b[GPS-05b E: D-02 D-04 D-05 SEC]
    PRIV[PRIV-DB-2 / BE-3] --> G6[GPS-06 E]
    SEC[SEC-V1-05, OD-A-22] --> G6
    PROF[PROFILE Alias] --> G6
    G5a --> G7[GPS-07 E]
    G6 --> G7
    G5b --> G8[GPS-08 E]
    G7 --> G8
```

GPS-02–04 ja 05a:n mock-osat eivät koske backendiin, migraatioihin, CI:hin
eivätkä yhteisiin riippuvuuksiin.

## 2. Arvio työmäärästä

| Vaihe | Koodi | Testit |
| --- | --- | --- |
| GPS-02 | ~150 riviä | ~250 riviä |
| GPS-03 | ~350 riviä | ~600 riviä |
| GPS-04 | ~300 riviä | ~500 riviä |
| GPS-05a | ~400 riviä | ~400 riviä |

## 3. Poikkeamat ja täydennykset PRIV-01:een (PRIV-agentin hyväksyttäväksi)

| # | PRIV-01-kohta | GPS-01-ehdotus |
| --- | --- | --- |
| X1 | 03 luku 7.2: keskeytynyttä mittausta "ei voi jatkaa saumattomasti" vs. 20 luku 6.1 "Katkennut → Käynnissä" | Ristiriita ratkaistaan: jatko sallitaan **uutena segmenttinä**, katkoa ei lasketa, laatu `incomplete`. Molemmat lauseet pysyvät tosina. |
| X2 | 07 luku 9: "Selainversiossa painiketta ei näytetä" | Etualamittaus sallitaan selaimessa rajoitusilmoituksella (D-03) |
| X3 | 03 luku 8.2 `driven_trips` | Lisätään `UNIQUE (organization_id, distance_measurement_id)` (offline-idempotenssi itsenäiselle matkalle) |
| X4 | 06 luku 6 | Uskottavuussäännöt 05 luku 3 sopimukseen |
| X5 | – | Ajallisen päällekkäisyyden tarkistus (D-08) |
| X6 | 03 luku 7.1 laatuluokat | Ehdot määritelty (03 luku 4); ei skeemamuutosta |
| X7 | – | Ylläpitäjän hyväksyntäsarakkeet, jos D-06 = kyllä |
| X8 | 20 luku 6.3 "Etäisyyden kaava: isoympyrä" | Paikallinen WGS84-approksimaatio (GPS-ADR-02) |
| X9 | PRIV-DATA-009, 03 luku 6.2, rev. 2 D7 | **Siirretty 2.0-backlogiin.** Ei vaadita 1.0:ssa. PRIV-DATA-009:n ja D7:n koordinaattikielto pysyy täysimääräisesti voimassa 1.0:ssa. |

## 4. Integraatiosopimukset muiden agenttien kanssa

| Agentti | GPS tarjoaa | GPS tarvitsee | Raja |
| --- | --- | --- | --- |
| **PRIV** | Mittausrunko ja laatuluokat PRIV-01:n mukaisesti; X1–X8 | Taulut ja API (PM-03/04, BE-3) sellaisinaan; päätös X1–X8:sta | GPS ei lisää kenttiä sopimuksiin eikä tee migraatioita |
| **PROFILE** | Mittaus on profiiliriippumaton: tuottaa vain metrit ja laadun | Alias-profiilin pysähdysviitteet (`client_id`) ja näyttönimi; vahvistus, että Alias-polku käyttää vain `driven_trips`-mallia | GPS ei lue asiakkaan profiilikenttiä; Nimimallin `visit_trip_legs` ei saa GPS-arvoja |
| **Security** | Uhkamalli (05), uskottavuussäännöt, lokikiellot | (1) OD-A-22: GPS-yhteenvedon suojaustaso; (2) nopeusrajoituspolitiikka `/distance-measurements`-reitille; (3) Capacitor-originin istunto-, CORS- ja CSRF-malli (SEC-V1-03:n `session_transport`, `csrf_protection`); (4) CSP-sovitus natiivikuoreen | GPS ei muuta security-moduuleja |
| **GUI** | `features/measurement/` itsenäisenä moduulina; komponentit GPS-07:ssä | Nykyiset komponentit ja tyylit; `TripFields`-kytkentäkohdan sopiminen | GPS-02–05a ei muuta olemassa olevia GUI-tiedostoja |

## 5. Käyttäjältä vaadittavat päätökset

| # | Päätös | Suositus (turvallinen oletus) | Estää |
| --- | --- | --- | --- |
| D-01 | GPS-02:n lähtöhaara. `CareLog-GUI/` on vain `development`-haarassa (`ca251bc`), ei `main`:ssa (`1103859`), josta tämä työpuu on tehty. | **Hyväksytty ehdoin (GPS-01R luku 10):** lähtöversioksi `ca251bc`, kun eheys ja soveltuvuus on varmennettu ja AGENTS.md on luettu. Eheys varmennettu 10.12.2026 (`ca251bc` jälkeläinen `1103859`:stä, muutos: GUI ja CI-tiedosto, ei backend-muutoksia). AGENTS.md ei ole luettavissa, joten ehto ei täyty vielä. | GPS-02 |
| D-02 | Alusta: React + Capacitor (GPS-ADR-03) | Hyväksy; toteutus vasta GPS-05b:ssä | GPS-05b |
| D-03 | Selainversion etualamittaus (X2) | Salli rajoitusilmoituksella | GPS-05a, 07 |
| D-04 | Sijaintiliitännäinen: oma ohut vs. tarkastettu avoin | Oma ohut liitännäinen (pienin toimitusketjuriski) | GPS-05b |
| D-05 | Android: Fused (Play-palvelut) vs. `LocationManager` | `LocationManager` GPS ensisijaisena, Fused vain jos kenttätesti edellyttää | GPS-05b |
| D-06 | Tarvitaanko ylläpitäjän hyväksyntä kilometreille | Ei 1.0:ssa (yksinyrittäjät, OD-L-08); käyttäjän katselmointi riittää | GPS-06 |
| D-07 | Valesijainnin havainnointi | Lippu alentaa laatuluokan, ei estä mittausta | GPS-05b |
| D-08 | Ajallisesti päällekkäinen mittaus | Varoitus + vahvistus, ei esto | GPS-06 |
| D-09 | Erillinen mittaus + matka vs. yhdistetty kutsu | Erillinen (PRIV-01) | GPS-06 |
| D-10 | Kuinka vanhan matkan saa kirjata (`maxBackdateDays`) | 400 päivää (verovuosi + marginaali), ei teknistä tarvetta tiukemmalle | GPS-06 |
| D-11 | Nopeusrajoitus mittausreitille | SEC päättää; ehdotus 60 / h / käyttäjä | GPS-06 |
| D-12 | Käyttäjän koodisääntöjen soveltaminen TypeScript-moottoriin | Nykyinen frontend noudattaa jo samoja periaatteita (eksplisiittiset `if`-lauseet); jatketaan samoin | GPS-02 |
| D-13 | Kehittäjätilit ja sovelluskaupat | Päätös ennen GPS-05b:tä | GPS-05b, 08 |

### 5.1 Sujuvast 2.0 -backlog: geofencing-päätökset (ei 1.0:aan)

Kaikki tässä olevat päätökset ovat 2.0-backlogia. Yksikään niistä ei estä
1.0:n toteutusta (GPS-01R luku 5).

| # | Päätös | Suositus (turvallinen oletus) |
| --- | --- | --- |
| G-01 | Hyväksytäänkö kohteiden koordinaattien paikallinen tallennus poikkeuksena GPS-ADR-04:ään | Kyllä, vain Capacitor, ehdoin GPS-ADR-11 |
| G-02 | Selain / PWA | Ei koordinaattien tallennusta → tunnistus ei käytössä |
| G-03 | Backend-tallennus | Ei 1.0:ssa; B1 hylätään, B2 arvioidaan 2.0:ssa |
| G-04 | Oletussäde | 100 m, kohdekohtaisesti 30–500 m |
| G-05 | Lukitusnäytön ilmoitus | Ilman kutsumanimeä |
| G-06 | Automaattinen lopetus kotona | Pois; vain ehdotus |
| G-07 | Käyntiehdotus asiakaskohteessa | Ei mitään käyntiehdotusta 1.0:ssa |
| G-08 | Kohteet uloskirjautuessa | Poistetaan |
| G-09 | Käyttämättömät kohteet | Poistoehdotus 12 kk jälkeen |
| G-10 | DPIA ennen tuotantoa | Pakollinen |
| G-11 | Ilmoituslupa | Vasta, kun tunnistus otetaan käyttöön |

Geofencingin GO/NO-GO (2.0): **NO-GO**. Kaikki GPS-2.0-01…06 ovat NO-GO
(09 luku 12). 2.0-päätös on erillinen eikä kuulu 1.0:n GO-ehtoihin.

## 6. GPS-02:n GO/NO-GO

**GO ehdollisesti (GPS-01R luku 11).** Lupa GPS-02:een on annettu.
GPS-02 ei riipu Security- eikä PROFILE-agentista, migraatioista,
backendistä, geofencingista eikä uusista riippuvuuksista.

Toteutus alkaa vasta, kun nämä ehdot täyttyvät:

1. **AGENTS.md on luettu.** Tiedosto on päächeckoutin gitignoroitu
   juuri, eikä sitä voitu lukea tässä työpuussa (`blockReadsOutsideWorkingDirectories`).
2. **Lähtöhaara on siirretty** `ca251bc`:hen (fast-forward; `1103859` on sen
   esi-isä, eheys varmennettu). Siirto on tehtävä ennen ensimmäistä GUI-
   koodimuutosta, koska `CareLog-GUI/` puuttuu nykyisestä työpuusta.
