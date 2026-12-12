# 02 – Riippuvuuskartoitus

> **Päivitetty, revisio 2 (10.12.2026):** nykyinen henkilöasiakasrakenne
> säilyy Nimimallina ja Alias-malli rakennetaan rinnalle. Muutokset:
> `20-revision-2-profile-architecture.md`. Ristiriidassa dokumentti 20 on
> voimassa.

Laadittu 10.12.2026. Jokaiselle kentälle, johon uusi arkkitehtuuri
vaikuttaa, on luokka, perustelu ja riippuvuudet. Tavoiterakenteet on
määritelty dokumentissa 03 ja migraatiot dokumentissa 08.

## 1. Luokat

| Nro | Luokka |
| --- | --- |
| 1 | Säilytetään sellaisenaan |
| 2 | Ei käytössä Alias-profiilissa (sarake säilyy) |
| 3 | Alias-profiilissa toinen kenttä (nykyinen säilyy) |
| 4 | Nimetään uudelleen |
| 5 | Siirretään toiseen tietomalliin |
| 6 | Lisätään uutena |
| 7 | Edellyttää erillistä arkkitehtuuri- tai oikeudellista päätöstä |

## 2. Muuttuvat nykyiset kentät

### 2.1 clients

| Sarake | Luokka | Uusi ratkaisu | Perustelu ja välttämättömyys |
| --- | --- | --- | --- |
| id | 1 | Muuttumaton sisäinen asiakastunniste | Kaikki historia viittaa tähän. Välttämätön. |
| first_name, last_name | 3 | Alias-profiilissa salattu kutsumanimi | Oikea nimi ei ole välttämätön työn kirjaamiseen. Säilyy Nimimallille. |
| phone, email | 2 | – | Ei käyttötarkoitusta järjestelmässä: mikään toiminto ei lähetä viestejä asiakkaalle. |
| street_address, postal_code, city | 2 | – | Reitit käyttävät loogisia paikkatunnisteita. Lukittu päätös. |
| distance_from_home_km | 5 | Asiakkaan Kotikäynti-reittipohjan `distance_km` | Tieto on reitin ominaisuus, ja se paljastaa epäsuorasti asuinpaikan etäisyyden. Arvoa ei palauteta nykyisin missään vastauksessa. |
| archived_at | 1 | – | Asiakkuuden tila |
| created_at, updated_at, created_by_user_id, updated_by_user_id | 1 | – | Jäljitettävyys |
| – | 6 | `default_service_id`, `default_route_template_id`, `restricted_at`, `restriction_reason`, `restriction_review_date` | Oletukset ja käsittelyn rajoittaminen |

Riippuvuudet kenttäryhmälle nimi, yhteystiedot ja osoite:

| Kerros | Tiedostot ja kohdat |
| --- | --- |
| Tietokanta | `v002_clients.py` (luonti), `v008` (`chk_clients_distance`), `postgres_migrate.py` (`EXPECTED_COLUMNS["clients"]`, `EXPECTED_CHECKS[8]`), `postgres_permissions.py` (taulutason oikeudet, ei sarakemuutoksia) |
| Repositoryt | `insert_client.py`, `update_client.py` (`ALLOWED_FIELDS`), `select_client.py` ja `select_clients.py` (`SELECT *`, `ORDER BY last_name, first_name`), `select_planned_visits.py` ja `select_week_visits.py` (`client_first_name`, `client_last_name`), `select_visit_report_rows.py` (`client_name`, GROUP BY) |
| Palvelut | `clients.py` (`add_client`, `update_client`, `validate_postal_code`), `planning.py` (välittää rivit sellaisenaan), `reports.py` (`build_revenue_report`, `build_client_report`: kenttä `client_name`) |
| API | `schemas/clients.py` (kaikki neljä luokkaa), `schemas/planning.py` (`PlanningVisitResponse`), `schemas/reports.py` (`ClientRevenue.name`, `ClientSummary.name`), `routers/clients.py` |
| Salaus | `aad.py`: profiilit CLIENT_* (2, 1–7). Ei tallennettua salatekstiä. Tunnisteet jäävät varatuiksi (dokumentti 08 luku 7). Testit käyttävät profiileja esimerkkeinä. |
| Raportointi | Raportti-API:n asiakasnimi. Raportointimoottori ei riipu nimistä. |
| Frontend | `api/visitApi.ts` (`ClientRow`, `loadOptions`), `types/visit.ts` (`ClientOption`, `ClientTravel`), `mocks/visitFixtures.ts`, `mocks/homeData.ts` (`customerName`), `types/home.ts` |
| Testit | `tests/test_clients.py`, `tests/api/test_clients_api.py`, `tests/test_postgres_schema.py`, `tests/postgres_helpers.py`, `tests/api/conftest.py` sekä kaikki testit, jotka luovat asiakkaan apufunktiolla (luku 5) |
| Migraatio | PM-01 (vain lisäävät muutokset ja `DROP NOT NULL`) |
| Säilytys ja poisto | Sarakkeet säilyvät. Nimimallin kentät lisätään vientiin ja poistoon ennen käyttöönottoa. |

### 2.2 services

| Sarake | Luokka | Uusi ratkaisu | Perustelu |
| --- | --- | --- | --- |
| name | 1 | Pituusraja 60 merkkiä validoinnissa, sarake ennallaan | Tarvitaan valikoissa ja raporteissa |
| description | 2 | Säilyy sarakkeena, ei Alias-profiilissa (OD-A-04) | Vapaa tekstikenttä ilman käyttöä käyttöliittymässä |
| default_hourly_rate | 1 | – | Hinnoittelun oletus |
| – | 6 | `archived_at`, `default_duration_minutes` | Arkistointi ja automaattinen kuittaus |

Riippuvuudet: `insert_service.py`, `select_service(s).py`,
`update_service.py`, `services/services.py`, `schemas/services.py`,
`routers/services.py`, `tests/test_services.py`,
`tests/api/test_services_api.py`, frontend `ServiceOption` ja `ServiceRow`.

### 2.3 trips (tallennetut matkat)

| Sarake | Luokka | Uusi ratkaisu | Perustelu |
| --- | --- | --- | --- |
| koko taulu | 5 | `route_templates` + `route_template_stops` | Nimetön yhden osuuden rivi ei kuvaa reittiä |
| start_location, destination | 2 | Loogiset pysähdykset (koti, asiakas, paikka) | Vapaa teksti voi sisältää osoitteen |
| distance_km | 5 | `route_templates.distance_km` (kokonaismatka) | Osuuskohtaisia pituuksia ei tallenneta |
| client_id | 5 | `route_templates.client_id` (NULL = oma reitti) | – |

Riippuvuudet: `v004`, `v008`, `v012`, `v014`, `v022`; `insert_trip.py`,
`select_trip(s).py`, `update_trip.py`, `delete_trip.py`;
`services/trips.py` (myös `validate_distance_km`, jota käyttävät
`clients.py` ja `visits.py`); `schemas/trips.py`; `routers/trips.py`;
AAD-profiilit SAVED_TRIP_* (5, 1–2); `tests/test_trips.py`,
`tests/api/test_trips_api.py`; frontend `visitApi.toClientRoute`,
`loadClientRoutes`.

`services/trips.py` ja nykyiset matkareitit säilyvät Nimimallia varten.

### 2.4 visit_trip_legs

| Sarake | Luokka | Uusi ratkaisu | Perustelu |
| --- | --- | --- | --- |
| koko taulu | 5 | `driven_trips` + `driven_trip_stops` | Toteutunut matka on kokonaismatka ja loogiset pysähdykset |
| start_location, destination | 2 | Pysähdyksen laji ja tunniste | Vapaa teksti |
| distance_km (osuus) | 2 | – | Osuuspituuksia ei tallenneta eikä päätellä |
| position | 5 | `driven_trip_stops.position` | – |

Riippuvuudet: `v011`, `v014`, `v022`; `insert_visit_trip_leg.py`,
`select_visit_trip_legs.py`, `delete_visit_trip_legs.py`,
`update_visit_distance.py`; `services/visit_trips.py`,
`services/trips.py` (`validate_trip_leg`, `validate_and_measure_trip`,
`leg_from_trip`); `schemas/trips.py` (`VisitTripUpdate`,
`VisitTripLegResponse`, `VisitTripResponse`); `routers/visits.py` (GET ja
PUT `/visits/{id}/trip`); AAD-profiilit TRIP_LEG_* (6, 1–2);
`tests/test_visit_trips.py`, `tests/test_visit_trips_integration.py`,
`tests/api/test_visit_trips_api.py`; frontend `TripLegRequest`,
`VisitTripRequest`, `routeRules.ts`, `RouteLegsEditor.tsx`,
`ManualRouteEditor.tsx`, `TripRetryPanel.tsx`.

### 2.5 visits

| Sarake | Luokka | Uusi ratkaisu | Perustelu |
| --- | --- | --- | --- |
| client_id, service_id, user_id, status, priority, suunnittelu- ja toteumasarakkeet, price | 1 | – | Ydintieto tehdystä työstä |
| distance_km | 1 | Säilyy synkronoituna kopiona käynnin `driven_trips`-rivistä | Raportointi ja nykyinen API lukevat tätä |
| description | 7 | Validointiraja 500 merkkiä, sarake ennallaan (OD-A-17) | Vapaa teksti, nykyraja 65 535 tavua |
| – | 6 | `planned_route_template_id`, `completion_source`, `auto_completion_acknowledged_at` | Suunniteltu reitti ja automaattinen kuittaus |

### 2.6 visit_notes ja visit_note_history

| Sarake | Luokka | Uusi ratkaisu | Perustelu |
| --- | --- | --- | --- |
| content, old_content, new_content | 7 | Säilyy. Pituusraja 1 000 merkkiä. Historian säilytysaika ja terveystietojen käsittely ovat avoimia (OD-L-03, OD-A-05). | Käyttäjän ydintarve, mutta suurin vapaan tekstin riski |

Historiataulun sisältöä ei voi nykyisin poistaa. Poistotoiminnot
edellyttävät erillistä ylläpitoroolia (dokumentti 05 luku 9).

### 2.7 expenses

| Sarake | Luokka | Uusi ratkaisu |
| --- | --- | --- |
| visit_id, expense_date, amount, category, user_id | 1 | – |
| description | 1 | Säilyy (kirjanpidon selite), 255 merkkiä |
| – | 6 | `driven_trip_id` |
| category | 1 | CHECK-rajoite lisätään PM-04:ssä (nyt vain palvelukerroksessa) |

### 2.8 users, organizations ja tunnistautuminen

Kaikki luokkaa 1. Uusi tietomalli viittaa niihin, mutta ei muuta niitä.
Tarvittavat integraatiot ovat dokumentin 03 luvussa 12. Käyttäjätilin
tietojen poistaminen on avoin päätös (OD-A-10), koska se koskee
Security-agentin omistamia tauluja.

## 3. Uudet rakenteet (luokka 6)

| Rakenne | Tarkoitus | Määritelty |
| --- | --- | --- |
| `client_services` | Asiakaskohtainen tuntihinta palvelulle | 03 luku 5.2 |
| `places` | Osoitteettomat paikat | 03 luku 6.2 |
| `route_templates`, `route_template_stops` | Reittipohjat | 03 luvut 6.3–6.4 |
| `distance_measurements` | GPS-mittauksen tulos | 03 luku 7 |
| `driven_trips`, `driven_trip_stops` | Toteutuneet matkat | 03 luku 8 |
| `receipts` | Kuittivarasto | 03 luku 9 |
| `organization_settings`, `user_settings` | Asetukset | 03 luku 10 |
| `privacy_events`, `organization_offboarding` | Osoitusvelvollisuus ja palvelun päättäminen | 03 luku 11 |

## 4. Frontendin muuttuvat tietomallit

| Tyyppi tai rajapinta | Luokka | Uusi ratkaisu |
| --- | --- | --- |
| `ClientOption.name` | 4 | `alias` |
| `ClientOption.travel`, `ClientTravel` | 2 | – |
| `ErrandPlace.address` | 2 | `Place` = tunniste, nimi, valinnainen asiakaslinkitys |
| `ErrandSearchProvider`, `ErrandSearchQuery`, `VisitGateway.errandSearch` | 2 | Karttapalveluita ei käytetä |
| `PlaceBook.distanceKm`, `DistanceLookup` | 2 | Osuusetäisyyksiä ei ole |
| `SavedRouteLeg` | 3 | `RouteStop` (laji + tunniste + nimi) |
| `SavedRouteLeg.distanceKm`, `minutes` | 2 | `SavedRoute.distanceKm` (kokonaismatka), `distanceSource` |
| `RouteLegDraft.distance` | 2 | `RouteSelection.distanceKm` |
| `TripLegRequest`, `VisitTripRequest.legs` | 3 | `VisitTripRequest` (dokumentti 06 luku 7) |
| `CompletionDraft.receiptName` | 3 | Kuitin lataustila ja tunniste |
| `ExtraCostDraft` | 5 | Kulu (`POST /expenses`) |

Tiedostokohtaiset muutokset ovat dokumentissa 07.

## 5. Testien muutostarpeet

Viittausten määrä kenttiin `first_name`, `street_address`, `postal_code`,
`start_location`, `destination` ja `distance_from_home_km` (laskettu
commitista `1103859`):

| Testitiedosto | Viittauksia | Toimenpide |
| --- | --- | --- |
| `tests/test_trips.py` | 118 | Korvataan reittipohjien testeillä |
| `tests/test_clients.py` | 88 | Kirjoitetaan uudelleen aliasmallille |
| `tests/api/test_clients_api.py` | 73 | Kirjoitetaan uudelleen |
| `tests/security/test_key_lifecycle.py` | 52 | Ei muutosta: sanat esiintyvät muussa merkityksessä tai AAD-esimerkkeinä. Tarkistettava vaiheessa PRIV-02. |
| `tests/test_visits.py` | 45 | Asiakkaan luonnin apukutsut päivitetään |
| `tests/api/test_trips_api.py` | 43 | Korvataan |
| `tests/api/test_visit_trips_api.py` | 33 | Korvataan uudella sopimuksella |
| `tests/test_visit_trips_integration.py` | 27 | Korvataan |
| `tests/test_visit_trips.py` | 24 | Korvataan |
| `tests/test_postgres_schema.py` | 23 | Odotettu rakenne päivitetään migraatio kerrallaan |
| `tests/security/test_key_rotation.py`, `test_kms_key_provider.py` | 13, 9 | Tarkistettava: todennäköisesti ei muutosta |
| `tests/api/test_reports_api.py` | 11 | Asiakkaan nimi → alias |
| `tests/test_expenses.py`, `test_visit_notes.py` | 10, 9 | Apukutsut |
| Muut 14 tiedostoa | 1–7 | Apukutsut (`postgres_helpers.py`, `auth_http_support.py`, `conftest.py`) |

Suurin osa pienistä muutoksista jää tarpeettomaksi, kun testien yhteiset apufunktiot
(asiakkaan luonti) päivitetään ensin. Se tehdään vaiheessa PRIV-BE-1 ennen
muita backend-vaiheita.

`tests/security/`-testit, jotka käyttävät AAD-profiileja CLIENT_*
esimerkkikenttinä, toimivat edelleen, koska profiilit säilyvät.

Frontendin testit: `VisitRoutes.test.tsx` (19 viittausta),
`routeRules.test.ts` (11), `VisitModes.test.tsx` (4), `visitApi.test.ts`
(3), `productionBuild.test.ts` (2), `VisitPage.test.tsx` (1) sekä
Playwright-testit `gui03bc.spec.ts`, `gui07.spec.ts` ja `gui08.spec.ts`,
jotka käyttävät reittien osuuksia.

## 6. Epäsuorat riippuvuudet

Nämä eivät löydy kenttänimien haulla:

1. **Lajittelu.** `select_clients` lajittelee `last_name, first_name`.
   Alias-profiilissa lajitellaan sovelluksessa avatuista arvoista.
2. **Raporttien ryhmittely.** `select_visit_report_rows` ryhmittelee
   sarakkeilla `c.first_name, c.last_name`. Muutos koskee SQL:n GROUP BY
   -lausetta, ei vain SELECT-listaa.
3. **`SELECT *`.** `select_client` palauttaa kaikki sarakkeet. Uudet
   sarakkeet (esim. `restricted_at`) vuotaisivat palvelukerrokseen
   huomaamatta. Kyselyt muutetaan nimetyiksi sarakelistoiksi.
4. **Tallennetun matkan CASCADE.** `trips.client_id ON DELETE CASCADE` on
   mallin ainoa CASCADE liiketoimintatauluissa. Uudet taulut käyttävät
   RESTRICTiä, ja poistojärjestys määritellään erikseen (dokumentti 15).
5. **Asiakkaan lukitus.** `add_planned_visit` lukitsee asiakasrivin
   (`FOR UPDATE`) ja tarkistaa arkistoinnin. Sama kohta tarkistaa jatkossa
   käsittelyn rajoituksen.
6. **Käynnin kilometrit ilman matkaa.** `POST /visits/completed` hyväksyy
   `distance_km`-arvon ilman osuuksia. Uudessa mallissa tästä syntyy
   `driven_trips`-rivi lähteellä `manual`.
7. **Virheilmoitukset.** `InputValidationError`-viestit ovat kiinteitä
   eivätkä sisällä syötettä. Uudet validoinnit noudattavat samaa sääntöä.
8. **Frontendin esikatseludata.** `mocks/homeData.ts` sisältää kokonimen
   ja `visitFixtures.ts` osoitteita. Ne ovat keksittyjä, mutta opettavat
   käyttäjälle väärän syöttötavan. Ne korvataan aliaksilla.
9. **DSQL-arvio.** `docs/aurora_dsql_compatibility.md` olettaa lajittelun
   `ORDER BY last_name, first_name`. Arvio päivitetään erillisessä
   dokumentointivaiheessa.
10. **Skeemavalidaattori.** `postgres_migrate.py` vertaa tietokannan
    rakennetta odotettuun jokaisella ajolla. Sarakkeen poisto vaatii
    rakenteen `EXPECTED_V<nnn>_DROPPED_COLUMNS` (malli: v017, v018).

## 7. Vientitiedostot

Nykyisessä koodissa ei ole vientitiedostoja. Asiakastiedon ainoat
ulostulot ovat API-vastaukset. Tuleva Excel-vienti ja tietojen
luovutustoiminnot on määritelty dokumenteissa 06 ja 16.
