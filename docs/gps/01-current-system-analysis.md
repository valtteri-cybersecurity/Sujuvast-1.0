# 01 – Nykyisen matkakirjausjärjestelmän analyysi

## 1. Backend (commit 1103859)

### 1.1 Tietomalli

| Taulu | Migraatio | Sisältö | Huomio GPS:n kannalta |
| --- | --- | --- | --- |
| `trips` | v004, v008, v022 | Asiakaskohtainen tallennettu reitti: `start_location`, `destination` (vapaa teksti 255), `distance_km DECIMAL(10,2) NULL` | Vain ehdotus. Vapaa teksti voi sisältää osoitteen. Yksi osuus. |
| `visit_trip_legs` | v011, v022 | Käynnin ajetut osuudet: `position`, paikkatekstit, `distance_km`, `ON DELETE RESTRICT` | Ei aikaleimoja, ei lähdettä (gps/manual), ei itsenäisiä matkoja |
| `visits.distance_km` | v005, v008 | Käynnin kokonaiskilometrit | **Ainoa raportoinnin kilometrilähde** |
| `clients.distance_from_home_km` | v002 | Asiakkaan etäisyys kotoa | Alias-profiilissa aina NULL (PRIV-PROF-003) |

Organisaatioeristys (v022): kaikilla matkatauluilla on `organization_id` ja
yhdistelmäviiteavaimet (`fk_trips_organization_client`,
`fk_visit_trip_legs_organization_visit`).

### 1.2 Palvelukerros

| Funktio | Tiedosto | Tehtävä | Säilytettävyys |
| --- | --- | --- | --- |
| `validate_distance_km` | `services/trips.py:24` | Decimal, äärellinen, ≥ 0, ≤ 99 999 999,99, 2 desimaalia | **Säilyy sellaisenaan.** PRIV-01 siirtää sen moduuliin `distance_validation.py`. |
| `validate_and_measure_trip` | `services/trips.py:132` | Osuuksien validointi ja summa; yksikin tuntematon → summa `None` | Säilyy Nimimallissa. Sama "tuntematon ei ole nolla" -periaate siirtyy GPS-laatumalliin. |
| `save_visit_trip` | `services/visit_trips.py:16` | DELETE + INSERT osuudet, `update_visit_distance` samassa transaktiossa, käynti lukittu `FOR UPDATE`, vain oma käynti, ei peruttua | **Malli uudelle `PUT /visits/{id}/trip`:lle.** Toistettava (idempotentti korvaus). |
| `get_visit_trip_details` | `services/visit_trips.py:153` | Kokonaismatka + osuudet | Säilyy |
| `authorize_write`, `get_owner_filter` | `services/authorization.py` | Organisaatio, rooli, omistajuus | **Uudelleenkäytetään** mittauksille ja matkoille |

### 1.3 API

| Reitti | Skeema | Huomio |
| --- | --- | --- |
| `GET/POST /v1/clients/{id}/trips`, `GET/PATCH/DELETE /v1/trips/{id}` | `TripCreate`, `TripUpdate` (`extra="forbid"`) | Nimimallin reittiehdotukset |
| `GET/PUT /v1/visits/{id}/trip` | `VisitTripUpdate { legs }` | PUT korvaa koko matkan; GUI:n `TripRetryPanel` luottaa toistettavuuteen |

Yhteiset suojaukset, jotka GPS-integraatio perii: rungon kokoraja
`CARELOG_MAX_BODY_BYTES` (oletus 256 KiB, `config/http_settings.py`),
CSP-otsake (`api/http_security.py`), virheloki kirjaa vain poikkeuksen
tyypin, ei sisältöä (`api/errors.py`), nopeusrajoitusinfra
(`security/rate_limiter.py`).

### 1.4 Raportointi

`select_visit_report_rows.py` summaa `visits.distance_km`:n toteutuneista
käynneistä ja laskee `completed_visits_without_distance`. `reporting/metrics.py`
määrittelee `distance_km` ja `distance_per_visit` vain tunnetuista
etäisyyksistä (`valid_distance`). **Raportti ei erota mitattua, arvioitua
ja korjattua arvoa eikä tunne itsenäisiä matkoja.**

## 2. Frontend (development ca251bc, `CareLog-GUI/`)

| Osa | Havainto |
| --- | --- |
| Teknologia | React 19, Vite 6, TypeScript 5.8, React Router 7, Vitest, Playwright. Ei PWA-manifestia, ei service workeria. |
| Matkakirjaus | `TripFields.tsx` ("Kirjaa matka", oletuksena päällä), `RouteLegsEditor`, `ManualRouteEditor`, `routeRules.ts` (kilometrit senttiluvuin, `describeTotal`: "vähintään 5,2 km") |
| Gateway | `VisitGateway.saveVisitTrip` → `PUT /v1/visits/{id}/trip`; `errorKindOf` ja `unknown-outcome` erottavat epävarman tallennuksen |
| Uudelleenyritys | `TripRetryPanel`: käynnin kuittaus ja matka tallennetaan erikseen, matkan uusinta on turvallinen |
| Paikat ja haku | `ErrandSearchProvider`, `PlaceBook.distanceKm` – rajapinnat karttapalvelulle, nyt vain esikatseludataa. PRIV-01: ei osoitteita (`ErrandPlace.address` poistuu). |
| GPS | Ei toteutusta, ei `navigator.geolocation`-käyttöä |

Säilytettävät periaatteet: `kind`-tyyppiset virheet, epävarman tuloksen
erottaminen, idempotentti uudelleenyritys, senttikokonaisluvut
liukulukujen sijaan, "vähintään"-esitys osittaiselle summalle.

## 3. Aukot suhteessa Sujuvast 1.0:n GPS-vaatimuksiin

| Vaatimus | Nykytila | Ratkaisu (PRIV-01 + GPS-01) |
| --- | --- | --- |
| Toteutunut matka GPS:llä | Ei | Laitteessa mittaus → `distance_measurements` |
| Ei osoitteita | Vapaa paikkateksti | Loogiset pysähdykset `home/client/place` (PRIV-01 03 luku 6) |
| Itsenäinen matka | Ei (vain käynnin osuudet) | `driven_trips.visit_id NULL` + `purpose` |
| Useat pysähdykset | Osuuslista | `driven_trip_stops` 0–12 loogista pysähdystä; mittaus on yksi kokonaismatka |
| Manuaalinen kirjaus | On | `distance_source='manual'` |
| Mitatun tarkistus ja hyväksyntä | Ei | Laitteen katselmointitila + `source_distance_km` / `corrected_distance_m` |
| Offline | Ei | Laitteen jono, `client_measurement_id` idempotenssiavaimena |
| Lähteen erottelu raporteissa | Ei | `distance_class` (PRIV-01 06 luku 7), raporttilaajennus GPS-06 |

## 4. Mitä säilyy ja mitä GPS myöhemmin edellyttää

**Säilyy sellaisenaan:** `trips`, `visit_trip_legs` ja niiden palvelut
(Nimimalli, PRIV-01 rev. 2 D2/D7), `validate_distance_km`,
`authorize_*`, `visits.distance_km` raporttilähteenä, nopeusrajoitus-,
CSP- ja kokorajainfra, GUI:n gateway- ja virhemalli.

**Edellyttää myöhemmin (ei GPS-01:ssä):**

1. PRIV-DB-2:n migraatiot PM-03/PM-04 (`distance_measurements`,
   `driven_trips`, `driven_trip_stops`) – PRIV/DB-linja, ei GPS-agentti.
2. PRIV-BE-3: `/distance-measurements`, `/driven-trips`, uusi
   `PUT /visits/{id}/trip` -runko.
3. Uusi frontend-moduuli `features/measurement/` (mittausmoottori,
   paikallinen tila, gateway, ohjauskomponentti).
4. Natiivikuori (Capacitor) ja sijaintiliitännäinen – vaatii päätöksen
   (OD-A-02/OD-A-23, tämän työn ADR GPS-ADR-03).
5. Raporttien `distance_class`-erottelu.

**Rinnakkaista matkakirjausjärjestelmää ei rakenneta.** GPS-moottori
tuottaa yhden luvun (`distance_m`) ja laatuluokan, jotka syötetään PRIV-01:n
matkamalliin samalla tavalla kuin käsin kirjattu arvo.
