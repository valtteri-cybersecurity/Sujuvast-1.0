# 05 – Backendin muutossuunnitelma

> **Päivitetty, revisio 2 (10.12.2026):** nykyinen henkilöasiakasrakenne
> säilyy Nimimallina ja Alias-malli rakennetaan rinnalle. Muutokset:
> `20-revision-2-profile-architecture.md`. Ristiriidassa dokumentti 20 on
> voimassa.

Laadittu 10.12.2026. Tiedostokohtaiset ohjeet toteuttaville agenteille.
Tietomalli on dokumentissa 03, API-sopimukset dokumentissa 06 ja
vaihejako dokumentissa 09. Polut ovat suhteessa hakemistoon `carelog/`.

## 1. Yleiset säännöt

- Nykyinen tyyli säilyy: yksi repositoryfunktio per tiedosto,
  parametrisoitu SQL, palvelufunktio validoi ennen tietokantaa ja kutsuu
  `authorize_read` tai `authorize_write` samassa transaktiossa.
- Python-säännöt: ei säännöllisiä lausekkeita, lambdoja, comprehension-
  rakenteita, ternary-lausekkeita eikä walrus-operaattoria. Eksplisiittiset
  silmukat ja ehdot.
- `SELECT *` korvataan nimetyllä sarakelistalla jokaisessa muutettavassa
  kyselyssä.
- Virheviestit ovat kiinteitä merkkijonoja. Syötettä ei toisteta
  viestissä eikä lokissa.
- Uutta riippuvuutta ei lisätä ilman avointa päätöstä (OD-A-03, OD-A-11).
- Jokainen vaihe lisää regressiotestit ja ajaa ensin kohdennetut testit.
- Tunnistautumisen ja salauksen moduuleihin (`security/`, `api/` muut kuin
  `v1/routers` ja `v1/schemas`, `services/authorization.py`,
  `services/users.py`) ei kosketa ilman Security-agentin hyväksyntää.

## 2. Yhteiset tiedostot (yksi omistaja kerrallaan)

| Tiedosto | Miksi yhteinen | Omistaja |
| --- | --- | --- |
| `database/postgres_migrate.py` | `MIGRATIONS`, `EXPECTED_*`-rakenteet | DB-linja |
| `database/postgres_permissions.py` | `APP_TABLE_PRIVILEGES`, `RUNTIME_CAPABILITIES` | DB-linja |
| `database/postgres_migrations/` | Numerointi | DB-linja |
| `api/v1/router.py` | Reitittimien rekisteröinti | Vaihe, joka lisää reitittimen. Yksi rivi per vaihe, integraatiojärjestyksessä. |
| `services/exceptions.py` | Uudet poikkeusluokat | PRIV-BE-1 lisää kaikki kerralla |
| `api/errors.py` | Poikkeusten HTTP-vastaavuudet | PRIV-BE-1 lisää kaikki kerralla. Security-agentin katselmointi. |
| `security/aad.py` | AAD-tunnisteet | Vain Security-agentti |
| `tests/postgres_helpers.py`, `tests/api/conftest.py` | Yhteiset apufunktiot | PRIV-BE-1 |

## 3. Uudet yhteiset moduulit (PRIV-BE-1)

| Tiedosto | Sisältö |
| --- | --- |
| `services/label_validation.py` | `validate_label(value, field_name, max_length, max_digits)`: tyyppi, NUL, ohjausmerkit, rivinvaihdot, `@`, pituus, numeromäärä, varattu sana. `make_label_key(value)`: tyhjien yhdistäminen ja `casefold()`. Käytössä aliaksessa, paikan nimessä, reitin nimessä ja palvelun nimessä. |
| `services/distance_validation.py` | `validate_distance_km` siirrettynä tiedostosta `services/trips.py` muuttamattomana sekä `meters_to_km(distance_m)` (Decimal, pyöristys kahteen desimaaliin, puolikkaat ylöspäin). |
| `services/stop_validation.py` | `validate_stops(stops)`: 2–12 pysähdystä (reittipohja) tai 0–12 (toteutunut matka), lajin ja viittauksen vastaavuus, ei kahta samaa peräkkäin. |
| `database/repositories/insert_privacy_event.py` | Yksi INSERT tauluun `privacy_events` |
| `services/privacy_ledger.py` | Rajapinta (Protocol) tietokannan ulkopuoliseen poistokirjanpitoon: `append(event)`, `read_since(marker)`. Muistitoteutus testeihin ja kehitykseen. S3-toteutus vaiheessa PRIV-INF-3. |
| `services/privacy_events.py` | `record_privacy_event(connection, ledger, ...)`: kirjoittaa ensin kirjanpitoon ja sitten tietokantaan. Tuhoavissa toiminnoissa kirjanpitomerkintä kirjoitetaan erikseen ennen ensimmäistä poistoa ja tietokantarivi poiston jälkeen. Vaiheet PRIV-BE-4–7 kutsuvat tätä. |

`services/clients.py` ja `services/visits.py` tuovat
`validate_distance_km`-funktion jatkossa uudesta moduulista. Tämä tehdään
ensimmäisenä, jotta `services/trips.py` voidaan myöhemmin poistaa.

Uudet poikkeukset tiedostoon `services/exceptions.py`:

| Luokka | Kanta | HTTP |
| --- | --- | --- |
| `AliasConflictError` | `InputValidationError` | 409 |
| `LabelConflictError` | `InputValidationError` | 409 |
| `PlaceNotFoundError` | `ValueError` | 404 |
| `RouteTemplateNotFoundError` | `ValueError` | 404 |
| `MeasurementNotFoundError` | `ValueError` | 404 |
| `MeasurementConflictError` | `InputValidationError` | 409 |
| `TripNotFoundError` (uudelle resurssille) | `ValueError` | 404 |
| `ReceiptNotFoundError` | `ValueError` | 404 |
| `LinkConflictError` | `InputValidationError` | 409 |
| `ProcessingRestrictedError` | `PermissionError` | 409 |
| `RetentionHoldError` | `PermissionError` | 409 |

## 4. Asiakkaat ja palvelut (PRIV-BE-1)

### 4.1 Repositoryt

Nykyiset `insert_client.py`, `select_client.py`, `select_clients.py` ja
`update_client.py` säilyvät Nimimallin polkuna. Alias-polku rakennetaan
profiiliadapterin taakse (omistaja PROFILE-1). Alla ovat sen vaatimukset.

| Kohde | Toimenpide |
| --- | --- |
| Alias-asiakkaan luku ja kirjoitus | Nimetty sarakelista ilman nimi-, yhteystieto- ja osoitesarakkeita; kutsumanimi salattuna (SEC-V1-05) |
| `restore_client.py` | Uusi: `archived_at = NULL`, ehto `archived_at IS NOT NULL` |
| `select_client_services.py`, `upsert_client_service.py`, `delete_client_service.py` | Uusia (PRIV-04) |
| Palvelujen repositoryt | `default_duration_minutes` ja `archived_at` mukaan, listassa suodatus `archived_at IS NULL` oletuksena. `description` säilyy. |
| `archive_service.py` | Uusi |
| `select_planned_visits.py`, `select_week_visits.py` | Palauttavat tunnisteen; näyttönimi tulee adapterista |
| `select_visit_report_rows.py` | Ryhmittely tunnisteilla; nimi haetaan erikseen (PRIV-04) |

### 4.2 Palvelut

- Alias-asiakkaan lisäys ja muutos: validoi kutsumanimen, tarkistaa
  admin-roolin, tarkistaa yksilöllisyyden (OD-A-21), ristiriita →
  `AliasConflictError`.
- Nykyiset nimi-, yhteystieto- ja osoitevalidoinnit säilyvät Nimimallin
  polulla.
- `restore_client` uusi. `archive_client` ennallaan.
- Uudet: `get_client_services`, `set_client_service_rate`,
  `remove_client_service_rate`.

### 4.3 API

`api/v1/schemas/clients.py`, `schemas/services.py`, `schemas/planning.py`
(`client_alias` korvaa nimikentät), `schemas/reports.py` (kentän nimi
`name` säilyy, arvo on alias), `routers/clients.py`,
`routers/services.py`. Sopimukset: 06 luvut 3 ja 4.

### 4.4 Testit

Kirjoitetaan uudelleen: `tests/test_clients.py`,
`tests/api/test_clients_api.py`. Päivitetään: `tests/test_services.py`,
`tests/api/test_services_api.py`, `tests/api/test_planning_api.py`,
`tests/api/test_reports_api.py`, `tests/postgres_helpers.py`,
`tests/api/conftest.py`, `tests/test_null_character_validation.py`.
Uudet: `tests/test_label_validation.py`, `tests/test_client_services.py`.

## 5. Paikat ja reittipohjat (PRIV-BE-2)

| Tiedosto | Toimenpide |
| --- | --- |
| `database/repositories/insert_place.py`, `select_place.py`, `select_places.py`, `update_place.py`, `archive_place.py` | Uusia |
| `database/repositories/insert_route_template.py`, `select_route_template.py`, `select_route_templates.py`, `update_route_template.py`, `update_route_template_distance.py`, `archive_route_template.py` | Uusia |
| `database/repositories/insert_route_template_stop.py`, `select_route_template_stops.py`, `delete_route_template_stops.py` | Uusia |
| `services/places.py` | Uusi: `add_place`, `get_places`, `update_place`, `archive_place` |
| `services/route_templates.py` | Uusi: `add_route_template`, `get_route_template`, `get_route_templates`, `update_route_template`, `copy_route_template`, `set_route_template_distance`, `archive_route_template` |
| `api/v1/schemas/places.py`, `schemas/route_templates.py` | Uusia |
| `api/v1/routers/places.py`, `routers/route_templates.py` | Uusia |
| `api/v1/router.py` | Kaksi `include_router`-riviä |

Säännöt ovat dokumentissa 03 luvussa 6.3. Pysähdysten nimet liitetään
vastaukseen kyselyssä `select_route_template_stops` (LEFT JOIN `clients`
ja `places`), ei tallenneta.

Vanhat reitit `/clients/{id}/trips` ja `/trips/{id}` sekä niiden palvelut
ja repositoryt säilyvät Nimimallia varten.

Testit: `tests/test_places.py`, `tests/test_route_templates.py`,
`tests/api/test_places_api.py`, `tests/api/test_route_templates_api.py`.
Organisaatioeristyksen testit lisätään tiedostoon
`tests/test_organization_isolation.py` samalla mallilla kuin nykyiset.

## 6. Mittaukset, matkat ja käynnit (PRIV-BE-3)

| Tiedosto | Toimenpide |
| --- | --- |
| `database/repositories/insert_distance_measurement.py`, `select_distance_measurement.py`, `select_distance_measurement_by_client_id.py`, `select_unattached_measurements.py`, `update_distance_measurement.py` | Uusia |
| `database/repositories/insert_driven_trip.py`, `select_driven_trip.py`, `select_driven_trips.py`, `select_visit_driven_trip.py`, `update_driven_trip.py`, `delete_driven_trip.py` | Uusia |
| `database/repositories/insert_driven_trip_stop.py`, `select_driven_trip_stops.py`, `delete_driven_trip_stops.py` | Uusia |
| `database/repositories/update_visit_distance.py` | Ennallaan (kutsutaan uudesta palvelusta) |
| `database/repositories/insert_visit.py`, `update_visit.py` | Muutetaan: `planned_route_template_id` |
| `database/repositories/complete_visit.py` | Muutetaan: `completion_source` |
| `services/distance_measurements.py` | Uusi |
| `services/driven_trips.py` | Uusi |
| `services/visit_trips.py` | Säilyy. Uusi malli toteutetaan tiedostoon `services/driven_trips.py` ja valitaan profiilin mukaan. |
| `services/visits.py` | `add_completed_visit`: annettu `distance_km` luo `driven_trips`-rivin lähteellä 'manual'. Uusi `correct_completed_visit` (admin). |
| `api/v1/schemas/distance_measurements.py`, `schemas/driven_trips.py` | Uusia |
| `api/v1/schemas/trips.py` | Uudet luokat nykyisten rinnalle. Nykyiset säilyvät. |
| `api/v1/routers/distance_measurements.py`, `routers/driven_trips.py` | Uusia |
| `api/v1/routers/visits.py` | `/visits/{id}/trip` GET, PUT, DELETE uuteen muotoon. `POST /visits/{id}/correct`. |
| `api/v1/routers/trips.py`, `services/trips.py`, `*_trip.py`, `*_visit_trip_leg*.py` | Säilyvät (Nimimalli) |

### 6.1 Mittauksen vastaanotto (`add_measurement`)

1. Validoi: `client_measurement_id` on UUID-muotoinen merkkijono
   (tarkistus `uuid.UUID(value)` ja poikkeuksen käsittely), `distance_m`
   kokonaisluku 0–2 000 000, ajat aikavyöhykkeellisiä, loppu ≥ alku,
   kesto enintään 24 tuntia, loppu ei tulevaisuudessa (5 minuutin
   toleranssi), `quality` sallittu arvo.
2. Ajat katkaistaan minuutin tarkkuuteen ja muunnetaan UTC:ksi.
3. Transaktiossa: `authorize_write`, sitten haku avaimella
   (organisaatio, käyttäjä, `client_measurement_id`).
4. Jos rivi on olemassa ja kentät täsmäävät, palautetaan olemassa oleva
   rivi (HTTP 200). Jos kentät eroavat, `MeasurementConflictError` (409).
5. Muuten lisätään rivi (HTTP 201). `UniqueViolation` samanaikaisessa
   lähetyksessä käsitellään lukemalla rivi uudelleen ja toimimalla kuten
   kohdassa 4.

Skeema käyttää asetusta `extra="forbid"`. Kenttiä `latitude`,
`longitude`, `points`, `accuracy`, `speed` tai muita ei ole, joten niitä
sisältävä pyyntö hylätään koodilla 422.

### 6.2 Matkan tallennus (`save_trip`, yhteinen käynnin matkalle ja itsenäiselle matkalle)

Syöte: päivä, valinnaiset ajat, valinnainen `route_template_id`,
pysähdykset, etäisyysmäärittely. Etäisyysmäärittelyn käsittely:

| `source` | Syöte | Tallennetaan |
| --- | --- | --- |
| gps | `measurement_id`, valinnainen `distance_km` | `source_distance_km` = mittauksen voimassa oleva matka kilometreinä. `distance_km` = annettu arvo tai sama. Mittauksen on oltava tekijän oma, tilassa 'recorded' ja vapaa (ei toisella matkalla). |
| template | `route_template_id` pakollinen, valinnainen `distance_km` | `source_distance_km` = pohjan `distance_km` lukuhetkellä (pohjalla oltava pituus). `distance_km` = annettu arvo tai sama. |
| manual | `distance_km` pakollinen | `source_distance_km` = NULL |
| (puuttuu) | – | Kaikki etäisyyssarakkeet NULL |

Jos pysähdyksiä ei anneta mutta `route_template_id` on annettu,
pysähdykset kopioidaan pohjasta. Käynnin matkalla päivitetään lisäksi
`visits.distance_km` samassa transaktiossa (`update_visit_distance`).

Käynnin matkan poisto (`DELETE /visits/{id}/trip`) poistaa matkarivin ja
pysähdykset ja asettaa `visits.distance_km = NULL`.

### 6.3 Testit

Uudet: `tests/test_distance_measurements.py`,
`tests/test_driven_trips.py`, `tests/api/test_distance_measurements_api.py`,
`tests/api/test_driven_trips_api.py`. Nykyiset matkatestit säilyvät.

Sopimustesti (AT-06): jokainen skeemaluokka käydään läpi ja
tarkistetaan, ettei yhdenkään kentän nimi ole kieltolistalla
(`latitude`, `longitude`, `lat`, `lon`, `lng`, `coordinates`, `points`,
`address`, `street_address`, `postal_code`, `city`, `first_name`,
`last_name`, `phone`).

## 7. Kuitit ja kulut (PRIV-BE-4)

| Tiedosto | Toimenpide |
| --- | --- |
| `database/repositories/insert_receipt.py`, `select_receipt.py`, `select_receipts.py`, `update_receipt.py`, `mark_receipt_stored.py`, `mark_receipt_delete_requested.py`, `delete_receipt.py` | Uusia |
| `database/repositories/insert_expense.py`, `update_expense.py`, `select_expense(s).py` | Muutetaan: `driven_trip_id` |
| `services/receipt_storage.py` | Uusi: rajapinta (Protocol) `create_upload`, `create_download`, `head`, `delete_all_versions`. Toteutukset: S3 (tuotanto) ja muistissa toimiva (testit, kehitys). |
| `services/receipts.py` | Uusi |
| `services/expenses.py` | `driven_trip_id`, luonti kuitista |
| `api/v1/schemas/receipts.py`, `routers/receipts.py` | Uusia |
| `api/v1/schemas/expenses.py`, `routers/expenses.py` | Muutetaan |

Latauksen kulku: `POST /receipts` luo rivin tilassa 'pending_upload' ja
palauttaa allekirjoitetun PUT-osoitteen (voimassa 5 minuuttia, sidottu
sisältötyyppiin, kokoon ja SHA-256-tiivisteeseen). Sovellus lataa
tiedoston suoraan S3:een. `POST /receipts/{id}/complete` tarkistaa
objektin olemassaolon, koon ja tiivisteen (`head`), tarkistaa
JPEG-tiedoston EXIF-lohkon puuttumisen lukemalla tiedoston alun ja
asettaa tilan 'stored'. Epäonnistunut tarkistus poistaa objektin ja rivin.

Poiston kulku: kirjanpitomerkintä (`privacy_ledger.append`) →
`mark_receipt_delete_requested` → `delete_all_versions` (kaikki
objektiversiot ja poistomerkinnät) → `delete_receipt` →
`privacy_events`-rivi (15 luku 7). Vaiheet ovat toistettavia: keskeytynyt poisto
viedään loppuun ajastetussa siivouksessa.

S3-asiakaskirjasto (boto3) on uusi riippuvuus. Sen lisääminen kuuluu
vaiheeseen PRIV-INF-1 (OD-A-11).

Testit: `tests/test_receipts.py`, `tests/api/test_receipts_api.py`
muistissa toimivalla tallennustoteutuksella. `tests/test_expenses.py` ja
`tests/api/test_expenses_api.py` päivitetään.

## 8. Raportointi ja vienti (PRIV-BE-5)

### 8.1 Mikä säilyy sellaisenaan

- Koko `carelog/reporting/`-paketti (jaksot, mittarit, vertailut,
  tavoitteet, havainnot, asetukset). Se ei käsittele nimiä.
- `services/reporting_source.py`.
- `services/reports.py`:n ryhmittelylogiikka (`group_rows`,
  `build_visit_groups`).
- Raporttien jaksorajat: nykyiset reitit ottavat `start_date` ja
  `end_date`, joten viikko-, kuukausi- ja vuosiyhteenvedot ovat
  jaksovalintoja samaan laskentaan.

### 8.2 Muutokset

| Tiedosto | Muutos |
| --- | --- |
| `select_visit_report_rows.py` | Alias (tehty vaiheessa PRIV-BE-1). Kilometrien lähde-erittely: LEFT JOIN `driven_trips` sarakkeella `visit_id`, uudet summat `measured_distance_km` ja `estimated_distance_km` (03 luku 8.2 luokittelu). |
| `select_trip_report_rows.py` | Uusi: itsenäiset matkat (`visit_id IS NULL`) jaksolta, ryhmittely työntekijän ja tarkoituksen mukaan |
| `services/reports.py` | `build_mileage_report`: lisää itsenäiset matkat ja lähde-erittelyn. Uusi `get_result_report`: laskennallinen palvelutulo, yrityksen kulut ja erotus. |
| `schemas/reports.py` | `MileageTotals`: `measured_distance_km`, `estimated_distance_km`, `standalone_trip_count`, `standalone_distance_km`. Uusi `ResultReport`. |
| `services/report_export.py` | Uusi: muodostaa taulukkolaskentatiedoston raporttien riveistä |
| `routers/reports.py` | `GET /reports/result`, `GET /reports/export` |

Raportointimoottorin mittari `distance_km` lukee edelleen saraketta
`visits.distance_km`. Itsenäisten matkojen kilometrit lisätään moottoriin
uutena mittarina `standalone_distance_km` vain, jos raportoinnin omistaja
niin päättää. Versiossa 1.0 ne näkyvät raportti-API:ssa.

Vienti: tiedosto muodostetaan pyynnön aikana ja palautetaan suoraan
vastauksena. Sitä ei tallenneta palvelimelle. Jokaisesta viennistä
kirjoitetaan `privacy_events`-rivi (`report_exported`). Kentät on
määritelty dokumentissa 06 luvussa 11. Tiedostomuodon kirjasto on avoin
päätös (OD-A-03).

Testit: `tests/api/test_reports_api.py` laajennetaan,
`tests/test_report_export.py` uusi. Vaatimus: viennin summat ovat samat
kuin vastaavan raporttireitin summat samalla jaksolla (AT-16).

## 9. Asetukset, automaattinen kuittaus ja tietosuojatoiminnot

### 9.1 Asetukset ja automaattinen kuittaus (PRIV-BE-6)

| Tiedosto | Toimenpide |
| --- | --- |
| `database/repositories/select_organization_settings.py`, `update_organization_settings.py`, `insert_organization_settings.py` | Uusia |
| `database/repositories/select_user_settings.py`, `upsert_user_settings.py` | Uusia |
| `database/repositories/select_visits_due_for_auto_completion.py`, `auto_complete_visit.py`, `select_unacknowledged_auto_completions.py`, `acknowledge_auto_completion.py`, `revert_auto_completion.py` | Uusia |
| `services/settings.py` | Uusi |
| `services/auto_completion.py` | Uusi: `run_auto_completion(now)` käsittelee organisaatiot erissä ilman käyttäjän istuntoa |
| `services/organizations.py` | `create_organization` luo asetusrivin (Security-agentin katselmointi) |
| `operations/auto_completion_job.py` | Uusi: ajastetun funktion käynnistyspiste |
| `api/v1/schemas/settings.py`, `routers/settings.py` | Uusia |
| `api/v1/routers/visits.py` | `GET /visits/auto-completed`, `POST /visits/{id}/acknowledge-auto-completion`, `POST /visits/{id}/revert-auto-completion` |

Ajastettu tehtävä ei käytä sovellusroolia eikä käyttäjän istuntoa. Se
tarvitsee oman tietokantakyvykkyyden `scheduled_maintenance`
(`postgres_permissions.RUNTIME_CAPABILITIES`): SELECT tauluihin
`organizations`, `organization_settings`, `services`; SELECT ja UPDATE
(vain sarakkeet `status`, `completed_date`, `duration_minutes`,
`started_at`, `ended_at`, `completion_source`, `updated_by_user_id`)
tauluun `visits`. Sarake `updated_by_user_id` jää automaattisessa
kuittauksessa arvoon NULL, ja `completion_source = 'auto'` kertoo tekijän.

### 9.2 Tietosuojatoiminnot (PRIV-BE-7)

| Tiedosto | Sisältö |
| --- | --- |
| `database/repositories/select_privacy_events.py` | Tapahtumalokin luku (kirjoitus on tehty vaiheessa PRIV-BE-1, luku 3) |
| `database/repositories/set_client_restriction.py`, `clear_client_restriction.py` | Rajoitus |
| `database/repositories/privacy/select_client_export_rows.py` | Yksi funktio per taulu: asiakkaan käynnit, muistiinpanot, historia, matkat, reittipohjat, paikat, asiakashinnat, kulut, kuitit |
| `database/repositories/privacy/delete_client_data.py` | Poistot riippuvuusjärjestyksessä, yksi funktio per taulu, eräkoko parametrina |
| `services/privacy.py` | `export_client`, `restrict_client`, `lift_client_restriction`, `erase_client`, `erase_note_history`, `export_own_user_data`, `export_organization`, `get_privacy_events` |
| `operations/retention_job.py` | Ajastettu säilytysaikojen toimeenpano ja irrallisten rivien siivous |
| `operations/offboarding.py` | Operaattorin työkalu organisaation päättämiseen (13 luku 5) |
| `operations/restore_replay.py` | Poistojen uudelleenajo palautuksen jälkeen (15 luku 7) |
| `api/v1/schemas/privacy.py`, `routers/privacy.py` | Reitit `/privacy/*` |

Tietokantakyvykkyydet (`RUNTIME_CAPABILITIES`), kaikki erillisiä rooleja
sovellusroolista:

| Kyvykkyys | Oikeudet | Käyttäjä |
| --- | --- | --- |
| `privacy_erasure` | DELETE liiketoimintatauluihin (myös `visit_note_history`), UPDATE `expenses` (linkkien irrotus), SELECT kaikkiin, INSERT `privacy_events` | `erase_client`, säilytysajon poistot |
| `scheduled_maintenance` | Luku 9.1 sekä SELECT `driven_trips`, `route_templates`, `receipts`, `distance_measurements` ja DELETE `distance_measurements` (irralliset), `receipts` (kesken jääneet) | Ajastetut tehtävät |
| `offboarding` | `privacy_erasure` + DELETE `organization_memberships`, `organization_settings`, `organizations`; UPDATE `organizations.is_active`; kaikki oikeudet tauluun `organization_offboarding` | Vain operaattorin työkalu |

Sovellusrooli (`carelog_app`) ei saa DELETE-oikeutta asiakkaisiin,
käynteihin, kuluihin eikä historiaan. Poisto-API kutsuu poistoa
erillisellä yhteydellä `privacy_erasure`-roolilla sen jälkeen, kun
pyytäjä on autorisoitu sovellusroolin transaktiossa. Tämä säilyttää
nykyisen vähimpien oikeuksien periaatteen. Kyvykkyyksien toteutus
tiedostoon `postgres_permissions.py` tehdään DB-linjassa ja katselmoidaan
Security-agentilla.

`erase_client`-toiminnon vaiheet ovat dokumentissa 16 luvussa 4.

Testit: `tests/test_privacy_export.py`, `tests/test_privacy_erasure.py`,
`tests/test_privacy_restriction.py`, `tests/test_retention_job.py`,
`tests/test_offboarding.py`, `tests/test_restore_replay.py`,
`tests/api/test_privacy_api.py`, `tests/test_postgres_permissions.py`
(uudet kyvykkyydet).

## 10. Validointisääntöjen yhteenveto

| Kenttä | Sääntö |
| --- | --- |
| alias, paikan nimi, reitin nimi | 1–60 merkkiä, ei ohjausmerkkejä, ei `@`, enintään 4 numeroa, ei "Koti" |
| palvelun nimi | 1–60 merkkiä, ei ohjausmerkkejä |
| käynnin kuvaus | 0–500 merkkiä |
| muistiinpano | 1–1 000 merkkiä |
| kulun kuvaus | 0–255 merkkiä (ennallaan) |
| kuitin myyjä | 0–100 merkkiä, ei ohjausmerkkejä |
| distance_km | Ennallaan: 0–99 999 999,99, enintään kaksi desimaalia |
| distance_m | Kokonaisluku 0–2 000 000 |
| pysähdykset | 2–12 (reittipohja), 0–12 (matka) |
| kuittitiedosto | JPEG, PNG tai PDF; 1 tavu – 10 MiB |

## 11. Salausriippuvuudet

- PRIV ei suunnittele salaustoteutusta. Omistaja on SEC-V1-05.
- Kutsumanimi on salattava (D9) ennen Alias-backendia.
- Nykyiset AAD-profiilit säilyvät. Nimimallin kentät salataan ennen sen
  käyttöönottoa (dokumentti 20 luku 5.2).
- Muut ehdokkaat: `visit_notes.content`, `visits.description`,
  `expenses.description`, `receipts.vendor_name`.
- Vienti- ja poistotoiminnot käyttävät SEC-V1-05:n purkurajapintaa.
