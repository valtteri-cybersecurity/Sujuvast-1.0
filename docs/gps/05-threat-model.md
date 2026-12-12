# 05 – Rajattu uhkamallinnus: GPS-moottori

## 1. Rajaus ja oletukset

Kohde: laitteen mittausmoottori, paikallinen tila, synkronointi ja
backendin mittaus- ja matkarajapinnat. Autentikointi, istunnot, CSRF ja
organisaatioeristys ovat Security Layerin (SEC-V1-02/03) vastuulla, ja GPS
perii ne sellaisenaan.

**Perusoletus:** laite on käyttäjän hallinnassa. Kaikki laitteessa laskettu
on käyttäjän ilmoitusta. "GPS-mitattu" tarkoittaa, että *Sujuvast-sovellus
laski arvon laitteen ilmoittamista sijainneista*. Se **ei todista**, että
matka tehtiin, että se tehtiin työssä tai että sijainnit olivat aitoja.
Tämä sanotaan käyttöliittymässä ja raporteissa (PRIV-01 rev. 2 luku 6.5).

Suojattavat kohteet: (1) asiakkaiden kotien sijainti, (2) käyttäjän
liikkumishistoria, (3) kilometritietojen eheys raportoinnissa,
(4) palvelun saatavuus ja kustannukset.

## 2. Uhat ja vastatoimet

| # | Uhka | Kohde | Vaikutus | Vastatoimet | Jäännösriski |
| --- | --- | --- | --- | --- | --- |
| T1 | GPS-tietojen manipulointi (valesijaintisovellus, Android "mock location", muokattu sovellus) | Eheys | Keksitty tai paisuteltu matka | Natiivi lukee valesijaintilipun (Android `Location.isMock`, API 31+) → laatu ei voi olla `good` (D-07). Palvelimen uskottavuusrajat (luku 3). Ylläpitäjä näkee lähteen ja laatuluokan. | **Hyväksyttävä:** laitetta hallitseva käyttäjä voi aina väärentää. GPS ei ole todiste. |
| T2 | Väärennetyt koordinaatit API-tasolla | Eheys, tietosuoja | – | API ei ota vastaan koordinaatteja lainkaan; Pydantic `extra="forbid"` hylkää ylimääräiset kentät (422) | Ei |
| T3 | Väärennetyt aikaleimat | Eheys | Väärä päivä tai päällekkäiset matkat | Palvelin: `started_at ≤ ended_at ≤ now + 5 min`, kesto ≤ 24 h, ei vanhempi kuin `maxBackdateDays` (D-10); laitteessa monotoninen kello | Käyttäjä voi valita aikavälin; se on ilmoitus |
| T4 | Virheellinen kilometrimäärä (suuri, negatiivinen, desimaalit) | Eheys, raportit | Vääristynyt raportti | `distance_m` 0–2 000 000 (CHECK); uskottavuus `distance_m ≤ maxSpeed × kesto` → 422; korjaus säilyttää alkuperäisen (`distance_m` ei muutu koskaan) | Ei teknistä estettä uskottavalle valheelle |
| T5 | Replay-hyökkäys (sama pyyntö uudelleen) | Eheys | Kahdennettu matka | `client_measurement_id`-uniikki → 200 sama rivi; matkan idempotenssi (04 luku 4); istunto ja CSRF (SEC) | Uusi tunniste samalla sisällöllä: ajallisen päällekkäisyyden tarkistus (D-08) |
| T6 | Saman matkan tallentaminen useita kertoja | Eheys | Kaksinkertaiset kilometrit | Kuten T5 + käynnillä yksi matka + mittaus yhteen matkaan | Käsin kirjattu kopio: raportin päällekkäisyysvaroitus (GPS-06) |
| T7 | Organisaatioiden välinen vuoto | Luottamuksellisuus | Toisen organisaation mittaus liitetään tai luetaan | `authorize_read/write`, `organization_id` kaikissa kyselyissä, yhdistelmäviiteavain mittaus ↔ matka (sama org ja käyttäjä); toisen org:n tunniste → 404 | Riippuu SEC-V1-02:n eristystesteistä |
| T8 | Luvaton sijaintiseuranta (ylläpitäjä tai työnantaja seuraa työntekijää) | Tietosuoja | Liikkumishistorian keruu | Pisteitä ei lähetetä; mittaus vain käyttäjän aloittamana; ei etäkäynnistystä; pysyvä ilmoitus; ei "aina"-lupaa; palvelin ei tiedä käynnissä olevasta mittauksesta | OD-L-08: työntekijäkäyttö vaatii erillisen arvion |
| T9 | Piilotettu seuranta sovelluksen virheen takia (lähde jää päälle) | Tietosuoja, akku | Seuranta ilman tietoa | Jokainen `PAUSE`/`STOP`/`CANCEL`/`INTERRUPTED` sisältää `stopSource`-vaikutuksen; testi: lähteen tila vs. tilakoneen tila; Android-ilmoitus näkyy aina lähteen ollessa päällä | Natiivikerroksen virhe → kenttätesti |
| T10 | Sijainnin vuoto selaimen tai laitteen tallennustilasta | Tietosuoja | Kodin sijainti paljastuu | Tallennukseen ei kirjoiteta koordinaatteja (tyyppitaso + skeematesti + automaattinen haku tallennetusta JSONista); ei Cache/SW-tallennusta API-vastauksille, joissa olisi sijaintia (niitä ei ole) | Muistin sisältö mittauksen aikana (laitteen kaappaus) |
| T11 | Sijainti lokeissa, telemetriassa tai virheraportissa | Tietosuoja | Vuoto kolmannelle | `LocationError` on pelkkä koodi; ei `console.log`ia moottorissa (lint-sääntö); backend kirjaa vain poikkeustyypin (`api/errors.py`); ei kolmannen osapuolen analytiikkaa | Käyttöjärjestelmän omat lokit (sovelluksen ulkopuolella) |
| T12 | XSS lukee sijainnin mittauksen aikana | Tietosuoja | Reaaliaikainen sijainti | Nykyinen CSP; ei `dangerouslySetInnerHTML`; moottorin tila suljettu moduuliin | Onnistunut XSS on joka tapauksessa vakava (SEC) |
| T13 | Resurssien ylikuormitus: laite | Saatavuus | Muisti tai akku loppuu | O(1)-muisti, `minIntervalMs`-kuristus, `maxDurationMs`, kuristettu tallennus | Ei |
| T14 | Resurssien ylikuormitus: backend (lähetystulva, suuret rungot) | Saatavuus, kustannus | Lambda- ja DB-kulut | Rungon kokoraja (256 KiB, mittausrunko < 300 t); nopeusrajoitus käyttäjää kohden (SEC:n `rate_limiter`, uusi politiikka D-11); laitteen eksponentiaalinen viive | Ei |
| T15 | Haitallinen tai vuotava liitännäinen (Capacitor) | Tietosuoja | Sijainti kolmannelle | Lähdekoodin katselmointi, ei verkko-oikeuksia liitännäisessä, versio lukittuna, riippuvuusskannaus; vaihtoehtoisesti oma liitännäinen (D-04) | Toimitusketju |
| T16 | Mittaustietue jää laitteelle, joka vaihtaa omistajaa | Tietosuoja | Toisen käyttäjän kertymä ja ajat näkyvät | Tietue sidottu `userId`+`organizationId`; uloskirjautuminen poistaa vahvistuksen jälkeen; `localRecordMaxAgeDays` | Pieni: ei sijaintia |

### 2.1 Uhat T17–T23: sovellettavuus Sujuvast 1.0:aan

T17–T23 tulevat geofencing-luonnoksesta (09). Jokainen on arvioitu erikseen:

| # | Uhka | Versio | Käsittely |
| --- | --- | --- | --- |
| T17 | Laitteen varkaus paljastaa tallennetut asiakaskohteet | 2.0 | Kuuluu 2.0-uhkamalliin. 1.0:ssa ei tallenneta kohteita. |
| T18 | Lukitusnäytön ilmoitus paljastaa asiakkaan nimen | 2.0 | Kuuluu 2.0-uhkamalliin. |
| T19 | Väärennetty sijainti laukaisee saapumisia | 2.0 | 1.0:n vastine on T1 (valesijainti mittauksessa). |
| T20 | Seuranta salaisena työnantajan toimesta | 1.0 | Sovelletaan 1.0:aan. Sama kuin T8. Ei piilotettua seurantaa, ei etäkäynnistystä. |
| T21 | Asiakkaan poisto ei poista kohdetta offline-laitteesta | 2.0 | Kuuluu 2.0-uhkamalliin. |
| T22 | Mittaustilan tai matkayhteenvetojen varmuuskopio vie tiedot pilveen | 1.0 | Sovelletaan 1.0:aan. Paikallinen mittaustila (kertymä, laskurit, tila) ei saa päätyä laitteen pilvivarmuuskopioon. Ei koordinaatteja missään tilassa. |
| T23 | Selaimen tallennustilasta vuoto (jaettu laite, XSS) | 1.0 | Sovelletaan 1.0:aan mittaustilan osalta. Selainversiossa ei tallenneta sijaintipisteitä (03 luku 3.6, 02 luku 3.2). |

Ehdotettu 2.0-vastatoimi (T17, T18, T21) on dokumentissa 09 ja ei ole
hyväksytty. Sen mukaan sijaintia ei tallenneta pilveen ja kohdetiedosto
suljetaan pois varmuuskopioista.

## 3. Palvelimen uskottavuustarkistukset (PRIV-BE-3:lle)

Kaikki validoinnit palvelukerroksessa nykyisen tavan mukaan (`type(...) is
int`, ei luoteta Pydanticiin yksin):

| Sääntö | Raja | Vastaus |
| --- | --- | --- |
| `distance_m` kokonaisluku, ei `bool` | 0–2 000 000 | 422 |
| `started_at`, `ended_at` aikavyöhykkeellinen | `started_at ≤ ended_at` | 422 |
| Tulevaisuus | `ended_at ≤ now + 5 min` | 422 |
| Kesto | `ended_at − started_at ≤ 24 h` | 422 |
| Nopeus | `distance_m ≤ 55,6 m/s × (kesto s + 60)` (+60 s minuuttipyöristykselle) | 422 |
| `quality` | enum | 422 |
| `client_measurement_id` | UUID-muoto (ilman regexiä: `uuid.UUID(...)` + kanoninen muoto) | 422 |
| Idempotenssi | sama tunniste, samat arvot → 200; eri arvot → 409 | |

## 4. Mittausarvojen erottelu (suunnittelutaso)

| Käsite | Määritelmä | Tallennuspaikka (PRIV-01) | Muuttuuko |
| --- | --- | --- | --- |
| **Teknisesti mitattu** | Moottorin `distanceM` | `distance_measurements.distance_m` | Ei koskaan |
| **Käyttäjän ilmoittama** | Käsin kirjattu, ei mittausta | `driven_trips.distance_km`, `distance_source='manual'` | Muokattavissa |
| **Korjattu** | Käyttäjä muutti mitattua tai pohjan arvoa | `distance_measurements.corrected_distance_m` ja/tai `driven_trips.distance_km ≠ source_distance_km` | Muokattavissa; alkuperäinen säilyy |
| **Hyväksytty** | Arvo, jonka käyttäjä vahvisti katselmoinnissa ja joka tallennettiin matkaan | `driven_trips.distance_km` (+ `visits.distance_km`-kopio) | Matkan muokkaus |

Puute PRIV-01:ssä: "hyväksytty" on nyt implisiittinen (matkarivin
olemassaolo). Jos hyväksyntä tarkoittaa myös **ylläpitäjän** hyväksyntää
(esim. laskutus tai työntekijän kilometrikorvaus), tarvitaan sarakkeet
`approved_at`, `approved_by_user_id` ja sääntö, että hyväksytyn matkan
muokkaus nollaa hyväksynnän. Päätös D-06.

## 5. Mitä GPS ei väitä

- GPS-mittaus ei todista matkan toteutumista, reittiä eikä tarkoitusta.
- Mitattu arvo ei ole verotukseen kelpaava ajopäiväkirja (OD-L-05).
- `good`-laatu tarkoittaa vain, ettei moottori havainnut ongelmia.
