# 07 – Testaussuunnitelma

> **GPS-04A-lisäys (12.12.2026):** S19 koskee moottoria. Elinkaaressa STOP ennen ensimmäistä hyväksyttyä pistettä palaa IDLE-tilaan ilman tietuetta (`notify(no_fix)`, 11 ST-1).

## 1. Periaatteet

- Kaikki automaattiset testit käyttävät **synteettisiä** reittejä, jotka
  generoidaan deterministisesti koodissa. Todellisten asiakkaiden tai
  käyttäjien sijainteja ei käytetä missään testiaineistossa.
- Synteettiset reitit sijoitetaan keksittyihin koordinaatteihin
  (esim. avomerelle 60,0–61,0° N, 20,0–21,0° E), jotta yksikään piste ei
  osu kenenkään kotiin.
- Satunnaiskohina: siemennetty PRNG testiapuohjelmassa (esim. mulberry32,
  ~10 riviä); sama siemen → sama syöte → sama tulos.
- Totuusarvo: reitin pituus lasketaan generaattorissa tiheällä
  (1 m) ellipsoidisella integroinnilla ennen kohinan ja näytteistyksen
  lisäämistä.
- Testikehys: nykyinen Vitest (`CareLog-GUI`), ei uusia riippuvuuksia.

## 2. Synteettinen generaattori (`tests/unit/measurement/trackFactory.ts`)

| Funktio | Tuottaa |
| --- | --- |
| `straightTrack(lengthM, bearingDeg, speedMps, intervalMs)` | Suora |
| `polylineTrack(waypoints, speedMps, intervalMs)` | Mutkat, edestakainen |
| `withNoise(track, sigmaM, seed)` | Gaussinen kohina, tarkkuus = sigma |
| `withGap(track, fromMs, toMs)` | Tunneli |
| `withSpike(track, index, offsetM)` | Hyppy |
| `withJitterIntervals(track, minMs, maxMs, seed)` | Epäsäännöllinen väli |
| `withShuffledPairs`, `withDuplicates` | Epäjärjestys, päällekkäisyys |
| `stationary(durationMs, sigmaM, seed)` | Paikallaan |

## 3. Testiskenaariot ja hyväksymisrajat

| # | Skenaario | Syöte | Hyväksyntä |
| --- | --- | --- | --- |
| S01 | Suora tunnettu matka | 10 km, 0 kohina, 1 s, 60° N | `|virhe| ≤ 0,1 %`; Haversine-oraakkelin ero 0,19–0,37 % (03 taul. 2.2) |
| S02 | Mutkainen | 15 km, 40 mutkaa, σ 5 m, 2 s, 60 km/h | `|virhe| ≤ 3 %` |
| S03 | Edestakainen | 2 × 5 km | ≤ 3 %, ei nettosiirtymää käyttävää virhettä |
| S04 | Useita pysähdyksiä | 4 osuutta + 3 × 10 min paikallaan σ 10 m | ≤ 3 %; pysähdysten lisäys ≤ 30 m / pysähdys |
| S05 | Paikallaan oleva puhelin | 60 min, σ 10 m, 1 s | `distanceM ≤ 50 m` |
| S06 | GPS-drift (hidas vaellus) | 30 min, harha 2 m/min + σ 8 m | `distanceM ≤ harhan todellinen siirtymä + 50 m` |
| S07 | Virheellinen hyppy | 10 km + 1 piste 2 km sivuun | hyppy hylätty (`speed_outlier`), ≤ 1 % |
| S08 | Toistuvat hypyt / lautta | 6 peräkkäistä hylkäystä | ankkurin nollaus, katko kirjattu, ei jumiutumista |
| S09 | Tunneli | 60 s katko 80 km/h | katko ei mukana `distanceM`:ssä; `gapChordM` ±2 % jänteestä; laatu `degraded` |
| S10 | Epätarkka mittaus | σ 40 m, tarkkuus 60 m | pisteet `inaccurate`; laatu `degraded` tai `incomplete` |
| S11 | Kävely | 3 km, 5 km/h, σ 5 m | ≤ 5 % |
| S12 | Auto | 30 km, 80 km/h, σ 5 m, 2 s | ≤ 2 % |
| S13 | Epäjärjestys | 5 % pareista vaihdettu | `out_of_order`-laskuri; ≤ 3 % |
| S14 | Päällekkäiset | 10 % kahdennettu | `duplicate`-laskuri; tulos = ilman kahdennuksia |
| S15 | Verkkokatko | tilakone + gateway-mock | `REVIEWED/retry_wait`, sama `client_measurement_id` joka yrityksellä, `SAVED` yhteyden palattua |
| S16 | Keskeytys ja jatko | PAUSE 5 km siirtymä, RESUME | siirtymää ei lasketa |
| S17 | GPS-luvan peruutus | `PERMISSION_DENIED` kesken | `INTERRUPTED`, lähde pysäytetty, laatu `incomplete` |
| S18 | Pitkäkestoinen | 8 h, 1 s = 28 800 pistettä | suorituskyky (luku 4); `maxDurationMs` → `FINISHED/incomplete` 12 h:ssa |
| S19 | Tyhjä syöte | 0 pistettä, STOP | `distanceM = 0`, laatu `incomplete`, ei poikkeusta |
| S20 | Virheellinen syöte | NaN, ±Infinity, lat 91, accuracy 0/−1, puuttuva kenttä | kaikki `invalid`, tila ennallaan |
| S21 | Kellon hyppy | seinäkello +1 h kesken | `clock_skew`, laatu `degraded` |
| S22 | Päivämääräraja | lon 179,999 → −179,999 | väli ~2 m, ei 40 000 km |
| S23 | Epäsäännöllinen väli | 0,2–25 s | ≤ 3 %, `throttled` alle 500 ms |
| S24 | Kaatumispalautus | snapshot → restore → jatko | 04 luvun 5 invariantit 1–5 |

Tilakonetestit:

- Täydellinen **tila × tapahtuma -matriisi** (10 × 19): jokainen sallittu
  siirtymä tuottaa odotetun tilan ja vaikutukset; jokainen kielletty
  palauttaa `InvalidTransition` ilman muutosta.
- Idempotenssi: `START`×2, `STOP`×2, `RESUME` tilassa `MEASURING`.
- Lähde-invariantti: missään tilassa, jonka sarake "Sijaintilähde" = Pois,
  vaikutuslista ei jätä lähdettä päälle.

Tietosuojatestit:

- P1: `measurementStore`-tietueen JSON ei sisällä avaimia
  `lat`, `lon`, `latitude`, `longitude`, `coords`, `accuracy` eikä yhtään
  syötteen koordinaattiarvoa (merkkijonohaku generaattorin arvoilla).
- P2: `MeasurementCreate`-pyyntörunko sisältää täsmälleen PRIV-01:n
  kentät.
- P3: `LocationError` ei sisällä alkuperäistä viestiä.
- P4 (backend, GPS-06): ylimääräinen kenttä `latitude` → 422; mitään
  sijaintisaraketta ei ole skeemassa (skeematesti).

Backend-testit (GPS-06, ajetaan PRIV-BE-3:n testien rinnalla):
uskottavuusrajat (05 luku 3) rajoilla ja yli, idempotenssi 200/409,
organisaatioeristys 404, toisen käyttäjän mittaus 404, samanaikainen
lähetys.

## 4. Suorituskyky ja muisti

| Mittari | Raja | Perustelu |
| --- | --- | --- |
| `addFix` | ≤ 20 µs / piste Node 26:lla CI:ssä (28 800 pistettä ≤ 0,6 s) | 1 Hz -syöte vie < 0,01 % CPU:sta |
| Muisti | Moottorin tila ei kasva pisteiden mukana: sama avainmäärä ja snapshotin koko 10, 1 000 ja 28 800 pisteen jälkeen | O(1) |
| Snapshotin koko | ≤ 2 KiB JSON | Tallennus kevyt |
| Tallennustahti | ≤ 1 kirjoitus / 15 s mittauksen aikana | Akku, flash |

## 5. Kenttätestaus (GPS-08, oikeat laitteet)

**Testaajat:** projektin omat henkilöt omilla matkoillaan, kirjallinen
suostumus. Reitit eivät kulje asiakkaiden kotien kautta, eikä niitä
kirjata osoitteina; vertailuun tarvitaan vain matkamittarin lukema.
Moottori ei tuota koordinaatteja, joten tulosaineistossa on vain
kilometrit, laatu ja laskurit.

**Vertailuarvo:** auton osamatkamittari (oma epätarkkuus tyypillisesti
muutamia prosentteja; siksi sama reitti ajetaan useasti) ja tunnettu
mitattu testireitti, jonka pituus on määritetty ilman karttapalvelua
(esim. useiden ajojen mediaani).

| Laite | Ympäristö |
| --- | --- |
| Android, 2 valmistajaa, Android 14–16 | Chrome (GPS-05a), Capacitor (GPS-05b) |
| iPhone, iOS 18–26 | Safari ja kotivalikon PWA (05a), Capacitor (05b) |

| # | Testi | Hyväksyntä |
| --- | --- | --- |
| F1 | 10 × 5–30 km tunnettu reitti, näyttö päällä | `good`-mittauksista mediaani |virhe| ≤ 3 %, yksikään > 7 % |
| F2 | Sama näyttö lukittuna (Capacitor) | kuten F1 |
| F3 | Sama näyttö lukittuna (selain) | mittaus `INTERRUPTED` lukituksessa (odotettu), ei piilomittausta |
| F4 | Sovelluksen vaihto, puhelu kesken | Capacitor jatkaa; selain `INTERRUPTED` |
| F5 | Virransäästötila | dokumentoidaan; ei hiljaista arvon vääristymää (katkot näkyvät laadussa) |
| F6 | Tunneli tai pysäköintihalli | `degraded`, katkon jänne näytetään |
| F7 | Luvan peruutus asetuksista | `INTERRUPTED`, lähde pois |
| F8 | Lentokonetila koko matkan ajan, lähetys myöhemmin | mittaus toimii GNSS:llä, lähetys yhteyden palattua kerran |
| F9 | Sovelluksen pakotettu sulku | palautus `INTERRUPTED`, `incomplete` |
| F10 | Akku: 60 min mittaus, väli 1/2/5 s | kirjataan %/h; valitaan oletusväli |
| F11 | Verkkoliikenteen kaappaus testilaitteelta (oma proxy) | yksikään pyyntö ei sisällä koordinaatteja; ei kolmansien osapuolten kohteita |
| F12 | Sovelluksen tallennustilan tarkastus | ei koordinaatteja |
| F13 | Paikallaan 30 min autossa moottori käynnissä | ≤ 100 m |
