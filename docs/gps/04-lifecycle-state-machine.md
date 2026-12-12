# 04 – Matkan elinkaari ja tilakone

> **HISTORIALLINEN mittauksen elinkaaren osalta (12.12.2026):** tilat ja siirtymät korvaa `11-gps-04a-lifecycle-design.md`. §3 ja §5 ovat yhä lähteitä.

Tilakone on laitteessa (`tripStateMachine.ts`), puhdas funktio
`transition(record, event, nowMonotonicMs) → { record, effects }`.
Sivuvaikutukset (sijaintilähteen käynnistys/pysäytys, tallennus,
lähetys) palautetaan `effects`-listana ja suoritetaan tilakoneen
ulkopuolella. Siksi tilakone testataan deterministisesti.

Tämä tarkentaa PRIV-01 rev. 2:n luvun 6.1 tilakoneen. Vastaavuus:
Ei käynnissä = `IDLE`, Käynnissä = `MEASURING`, Keskeytetty = `PAUSED`,
Katkennut = `INTERRUPTED`, Päättynyt = `FINISHED`, Hyväksytty =
`REVIEWED`, Hylätty = `CANCELLED`. Uusia ovat `ACQUIRING`,
`SIGNAL_LOST` ja `SAVED`.

## 1. Tilat

| Tila | Merkitys | Sijaintilähde | Pysyvä tietue |
| --- | --- | --- | --- |
| `IDLE` | Aloittamaton | Pois | Ei |
| `ACQUIRING` | Lupa myönnetty, odotetaan ensimmäistä hyväksyttyä pistettä | Päällä | Kyllä |
| `MEASURING` | Aktiivinen mittaus | Päällä | Kyllä |
| `PAUSED` | Käyttäjä keskeytti; siirtymää ei lasketa | **Pois** | Kyllä |
| `SIGNAL_LOST` | Ei hyväksyttyä pistettä `signalLostAfterMs`:iin; lähde päällä | Päällä | Kyllä |
| `INTERRUPTED` | Järjestelmä katkaisi (sovellus suljettu/kaatui, lupa peruttu, selainsivu piilossa) | Pois | Kyllä |
| `FINISHED` | Mittaus päätetty, odottaa katselmointia | Pois, pisteet poistettu muistista | Kyllä |
| `REVIEWED` | Käyttäjä hyväksyi tai korjasi; valmis/jonossa lähetykseen | Pois | Kyllä, `syncState` |
| `SAVED` | Palvelin kuittasi mittauksen ja matkan | Pois | Poistetaan |
| `CANCELLED` | Käyttäjä hylkäsi; mitään ei lähetetty tai mittaus hylättiin | Pois | Poistetaan |

`REVIEWED`-tilan alitila `syncState`: `pending` → `sending` →
(`SAVED` | `retry_wait` | `conflict`). `syncStep`: `measurement` →
`trip`.

## 2. Siirtymät

| Nykytila | Tapahtuma | Ehto | Uusi tila | Vaikutukset |
| --- | --- | --- | --- | --- |
| `IDLE` | `START` | Ei muuta aktiivista tietuetta | `ACQUIRING` | Luo `client_measurement_id` (UUID v4, `crypto.randomUUID`), tallenna tietue, pyydä lupa, käynnistä lähde |
| `IDLE` | `START` | Lupa evätty / ei HTTPS | `IDLE` | Näytä ohje + käsin kirjaus |
| `ACQUIRING` | `FIX_ACCEPTED` | | `MEASURING` | Aloitusaika = ensimmäisen hyväksytyn pisteen aika |
| `ACQUIRING` | `ACQUIRE_TIMEOUT` | | `ACQUIRING` | Varoitus; käyttäjä voi perua tai odottaa |
| `MEASURING` | `FIX_*` | | `MEASURING` | `addFix`; tallenna snapshot kuristetusti |
| `MEASURING` | `SIGNAL_TIMEOUT` | | `SIGNAL_LOST` | Ilmoitus |
| `SIGNAL_LOST` | `FIX_ACCEPTED` | | `MEASURING` | Katkosääntö (03 luku 3.6) |
| `MEASURING`, `SIGNAL_LOST` | `PAUSE` | | `PAUSED` | Pysäytä lähde, `startSegment` jatkossa |
| `PAUSED` | `RESUME` | Lupa voimassa | `ACQUIRING` | Käynnistä lähde; ensimmäinen piste uusi ankkuri |
| `ACQUIRING`, `MEASURING`, `SIGNAL_LOST` | `PERMISSION_REVOKED` / `PAGE_HIDDEN` (selain) | | `INTERRUPTED` | Pysäytä lähde, kirjaa katkon alku |
| mikä tahansa aktiivinen | `APP_RESTORED` (tietue löytyi käynnistyksessä) | | `INTERRUPTED` | Ankkuri puuttuu → `incomplete` |
| `INTERRUPTED` | `RESUME` | Lupa voimassa | `ACQUIRING` | `markInterruption`, uusi segmentti |
| `ACQUIRING`, `MEASURING`, `SIGNAL_LOST`, `PAUSED`, `INTERRUPTED` | `STOP` | | `FINISHED` | Pysäytä lähde, nollaa `EngineState`, laske laatu |
| `MEASURING`, `SIGNAL_LOST` | `MAX_DURATION` | | `FINISHED` | Laatu `incomplete` |
| `FINISHED` | `ACCEPT` | | `REVIEWED` | `reportedDistanceM = distanceM` |
| `FINISHED` | `CORRECT(m)` | 0 ≤ m ≤ 2 000 000 | `REVIEWED` | Säilytä `distanceM`, aseta `correctedDistanceM` |
| `FINISHED`, `REVIEWED`(`pending`/`conflict`) | `CANCEL` | | `CANCELLED` | Jos mittaus jo palvelimella: `POST …/discard` |
| `ACQUIRING`…`INTERRUPTED` | `CANCEL` | Vahvistus | `CANCELLED` | Pysäytä lähde |
| `REVIEWED` | `SYNC_OK(measurement)` | | `REVIEWED` | `syncStep = trip` |
| `REVIEWED` | `SYNC_OK(trip)` | | `SAVED` | Poista tietue |
| `REVIEWED` | `SYNC_RETRYABLE` | Verkko, 5xx, 429, `unknown-outcome` | `REVIEWED` | `retry_wait`, eksponentiaalinen viive 5 s → 15 min |
| `REVIEWED` | `SYNC_CONFLICT` | 409 (sama tunniste eri arvoilla, käynti peruttu) | `REVIEWED` | `conflict`: käyttäjän päätös |

### 2.1 Toistuvat ja virheelliset pyynnöt

- `START` tilassa `ACQUIRING`/`MEASURING`/`SIGNAL_LOST` → ei muutosta
  (idempotentti, palauttaa nykyisen tilan).
- `STOP` tilassa `FINISHED`/`REVIEWED`/`SAVED` → ei muutosta.
- `RESUME` tilassa `MEASURING` → ei muutosta.
- Muut taulukon ulkopuoliset parit → `InvalidTransition`-tulos, tila ei
  muutu, vaikutuksia ei synny. Tämä testataan koko tila × tapahtuma
  -matriisilla (07 luku 3).
- Käyttöliittymä estää kaksoispainallukset, mutta tilakone ei luota siihen.

### 2.2 Useat pysähdykset

Mittaus on yksi kokonaismatka. Pysähdykset (Koti → Asiakas A → Lähikauppa
→ Koti) valitaan katselmoinnissa loogisina pysähdyksinä
(`driven_trip_stops`, PRIV-01 03 luku 8.3), ei tunnisteta sijainnista.
Käyttäjä voi pitää mittauksen käynnissä pysähdysten yli (paikallaan olo ei
kasvata matkaa, 03 luku 3.2) tai keskeyttää (`PAUSE`). Kumpikaan ei
tallenna pysähdyksen paikkaa tai kestoa.

## 3. Häiriötilanteet

| Tilanne | Havaitseminen | Käsittely |
| --- | --- | --- |
| Sovellus suljetaan | Tietue aktiivisessa tilassa käynnistyksessä | `INTERRUPTED`; "Jatka mittausta" tai "Lopeta ja tarkista" |
| Sovellus kaatuu | Sama | Sama; kertymä viimeisimmästä tallennetusta snapshotista (≤ 15 s / 250 m vanha; kirjoitustavoite, ei takuu, ks. 11 §10) |
| Selainsivu piiloon | `visibilitychange` | `INTERRUPTED` heti (W3C: päivitykset loppuvat) |
| Natiivi taustalle | Ei siirtymää | Etualapalvelu jatkaa mittausta (GPS-05b) |
| Verkkoyhteys katkeaa | Ei vaikuta mittaukseen | Lähetys jonossa, `retry_wait` |
| GPS-lupa perutaan | `PERMISSION_DENIED`-virhe tai luvan tarkistus palatessa | `INTERRUPTED`; jatko vaatii uuden luvan |
| Laite sammuu | Kuten kaatuminen | Kuten kaatuminen |
| Toinen välilehti (selain) | Web Locks API -lukko `sujuvast-measurement` | Toinen välilehti näyttää "Mittaus käynnissä toisessa ikkunassa" eikä voi aloittaa |
| Kello hyppää | Monotoninen vs. seinäkello | `clock_skew` (03 luku 3.5) |
| Uloskirjautuminen kesken | Kirjautumisen poistuminen | Vahvistus: "Lähettämätön mittaus poistetaan" |
| Toinen käyttäjä kirjautuu samalle laitteelle | Tietueessa `userId` + `organizationId` | Vieraan käyttäjän tietuetta ei näytetä eikä lähetetä; se poistetaan |

Snapshot tallennetaan jokaisessa tilasiirtymässä sekä mittauksen aikana
enintään 15 s:n tai 250 m:n välein (kumpi ensin), jotta tallennus ei
kuormita laitetta.

## 4. Päällekkäisen kirjauksen estäminen

| Taso | Mekanismi |
| --- | --- |
| Laite | Vain yksi aktiivinen tietue (`IDLE`-ehto `START`issa); Web Locks selaimessa |
| Mittaus | `UNIQUE (organization_id, user_id, client_measurement_id)`: sama lähetys → 200 sama rivi; eri arvot → 409 |
| Käynnin matka | `uq_driven_trips_visit`: käynnillä enintään yksi matka; PUT korvaa |
| Itsenäinen matka | **Ehdotus PRIV:lle:** `UNIQUE (organization_id, distance_measurement_id)` `driven_trips`-taulussa, jolloin `POST /driven-trips` saman mittauksen kanssa uudelleen → palauttaa saman matkan (idempotentti uudelleenyritys) |
| Ajallinen päällekkäisyys | **Ehdotus:** palvelu tarkistaa, ettei saman käyttäjän toisen mittauksen aikaväli leikkaa uutta. Varoitus vai esto: päätös D-08 |
| Käsin kirjattu itsenäinen matka offline | Ei mittaustunnistetta → tarvitaan yleinen idempotenssiavain. GPS:n ulkopuolinen, kirjataan PRIV-BE-3:lle |

## 5. Turvallinen palautuminen

Palautuksen invariantit (testattavat):

1. Palautettu kertymä ≤ todellinen mitattu kertymä (ei koskaan kasva
   palautuksessa).
2. Palautuksen jälkeinen ensimmäinen piste ei lisää matkaa (ei ankkuria).
3. Palautuksen jälkeen laatu on vähintään `incomplete`.
4. Palautettu tietue ei sisällä koordinaatteja (skeematesti).
5. Tietueen `client_measurement_id` säilyy, joten jo lähetetty mittaus
   ei kahdennu.
