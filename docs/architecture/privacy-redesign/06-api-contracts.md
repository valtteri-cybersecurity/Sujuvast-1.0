# 06 – API-sopimukset

> **Päivitetty, revisio 2 (10.12.2026):** nykyinen henkilöasiakasrakenne
> säilyy Nimimallina ja Alias-malli rakennetaan rinnalle. Muutokset:
> `20-revision-2-profile-architecture.md`. Ristiriidassa dokumentti 20 on
> voimassa.

Laadittu 10.12.2026. Uudet ja muuttuvat rajapinnat. Tämä dokumentti on
sopimusten lukitus: vaiheen PRIV-02 jälkeen sopimusta muutetaan vain
päivittämällä tämä tiedosto ja ilmoittamalla siitä backend- ja
frontend-linjoille (dokumentti 09 luku 6).

Muuttumattomat reitit (tunnistautuminen, käyttäjät, organisaatio,
suunnittelu, muistiinpanot) ovat dokumentissa 01 luvussa 6.3.

## 1. Yhteiset käytännöt

Nykyiset käytännöt säilyvät:

| Asia | Käytäntö |
| --- | --- |
| Etuliite | `/api/v1` |
| Tunnistus | Istuntoeväste. Ei tunnistetietoja otsakkeissa tai rungossa. |
| Organisaatio | Otsake `X-Organization-Id`. Jäsenyys tarkistetaan palvelukerroksessa. |
| Tilaa muuttavat pyynnöt | `X-CSRF-Token` ja Origin-tarkistus |
| Runko | JSON, `extra="forbid"`: tuntematon kenttä → 422 |
| Tunnisteet | Kokonaisluku 1–2 147 483 647 |
| Rahat ja kilometrit | Desimaalimerkkijono, enintään kaksi desimaalia |
| Ajat | ISO 8601 aikavyöhykkeellä. Vastauksissa UTC. Päivät `YYYY-MM-DD`. |
| PATCH | Vain annetut kentät muuttuvat. `null` tyhjentää valinnaisen kentän. |

Statuskoodit:

| Koodi | Merkitys |
| --- | --- |
| 200 | Onnistui, runko |
| 201 | Luotu, runko `{"id": n}` tai resurssi |
| 204 | Onnistui, ei runkoa |
| 401 | Ei istuntoa |
| 403 | Ei oikeutta (rooli tai organisaatio) |
| 404 | Resurssia ei ole tai se kuuluu toiselle omistajalle tai organisaatiolle |
| 409 | Ristiriita: nimi käytössä, tila ei salli, linkitys ristiriidassa, käsittely rajoitettu |
| 422 | Virheellinen syöte |
| 429 | Liikaa pyyntöjä |

Virherunko on `{"detail": "<kiinteä teksti>"}`. Teksti ei koskaan sisällä
syötettä.

Sivutus: listat ovat pieniä ja organisaatiokohtaisia. Reitit, joiden
tulos kasvaa ajan myötä (`/driven-trips`, `/receipts`, `/privacy/events`,
`/expenses`), vaativat päivävälin tai tukevat parametreja `limit` (1–200,
oletus 50) ja `after_id` (tunnistepohjainen jatko). Muut palauttavat
kaiken.

Idempotenssi: PUT- ja arkistointireitit ovat luonnostaan toistettavia.
Mittauksen luonti käyttää laitteen luomaa tunnistetta (luku 6). Muilla
POST-reiteillä frontend käsittelee epävarman lopputuloksen kuten nykyisin
(`unknown-outcome`).

Sopimustason kielto (PRIV-DATA-002, PRIV-DATA-009): yhdessäkään
Alias-profiilin pyynnössä tai vastauksessa ei ole kenttää osoitteelle, postinumerolle,
paikkakunnalle, koordinaateille, sijaintipisteille tai oikealle nimelle.

## 2. Profiilikohtaiset reitit ja kentät

Nykyisiä reittejä ja kenttiä ei poisteta. Ne ovat Nimimallin sopimus.
Alias-profiili käyttää seuraavia:

| Nimimalli (nykyinen) | Alias-profiili |
| --- | --- |
| `/clients/{id}/trips`, `/trips/{id}` | `/route-templates` |
| Asiakkaan nimi-, yhteystieto- ja osoitekentät | `alias` (käyttöliittymässä Kutsumanimi) |
| `client_first_name`, `client_last_name` | `client_alias` |
| `VisitTripUpdate.legs` | Luku 7 |

Profiili ratkaistaan palvelimella asiakkaan tiedoista, ei pyynnön
perusteella. Väärän profiilin kenttä hylätään (422). Yhteinen vai erillinen
skeema ja polku on PROFILE-1:n päätös.

## 3. Asiakkaat

### 3.1 Rakenteet

```text
ClientResponse
  id: int
  alias: str
  default_service_id: int | null
  default_route_template_id: int | null
  archived: bool
  restricted: bool

ClientCreate
  alias: str                          pakollinen
  default_service_id: int | null      valinnainen

ClientUpdate
  alias: str
  default_service_id: int | null
  default_route_template_id: int | null

ClientServiceRate
  service_id: int
  hourly_rate: decimal

ClientServiceRateUpdate
  hourly_rate: decimal                >= 0
```

### 3.2 Reitit

| Metodi ja polku | Tarkoitus | Pyyntö | Vastaus | Oikeus |
| --- | --- | --- | --- | --- |
| GET `/clients` | Asiakaslista aliaksen mukaan | Kysely: `include_archived` (bool, oletus false), `q` (osajono aliaksesta, 1–60 merkkiä) | 200 `ClientResponse[]` | Jäsen |
| POST `/clients` | Lisää asiakas ja sen Kotikäynti-reitti | `ClientCreate` | 201 `{"id"}`; 409 alias käytössä; 422 | Admin |
| GET `/clients/{id}` | Yksi asiakas | – | 200; 404 | Jäsen |
| PATCH `/clients/{id}` | Muuta aliasta tai oletuksia | `ClientUpdate` | 204; 404; 409; 422 | Admin |
| POST `/clients/{id}/archive` | Arkistoi | – | 204; 404 | Admin |
| POST `/clients/{id}/restore` | Palauta arkistosta | – | 204; 404 | Admin |
| GET `/clients/{id}/services` | Asiakaskohtaiset hinnat | – | 200 `ClientServiceRate[]` | Jäsen |
| PUT `/clients/{id}/services/{service_id}` | Aseta asiakashinta | `ClientServiceRateUpdate` | 204; 404; 422 | Admin |
| DELETE `/clients/{id}/services/{service_id}` | Poista asiakashinta | – | 204; 404 | Admin |

Säännöt: rajoitettu asiakas (`restricted = true`) ei näy listassa, ja
yksittäishaku palauttaa sen vain adminille. Rajoitetun asiakkaan muutos
palauttaa 409. `default_route_template_id` hyväksyy vain asiakkaan oman,
arkistoimattoman reittipohjan (muuten 422).

## 4. Palvelut

```text
ServiceResponse
  id: int
  name: str
  default_hourly_rate: decimal | null
  default_duration_minutes: int | null
  archived: bool

ServiceCreate / ServiceUpdate
  name: str
  default_hourly_rate: decimal | null
  default_duration_minutes: int | null     > 0
```

| Metodi ja polku | Muutos |
| --- | --- |
| GET `/services` | Kysely `include_archived`. Oletuksena vain aktiiviset. |
| POST `/services`, PATCH `/services/{id}` | `description` pois, `default_duration_minutes` mukaan |
| POST `/services/{id}/archive` | Uusi. 204; 404. Admin. |

## 5. Paikat ja reittipohjat

### 5.1 Rakenteet

```text
PlaceResponse
  id: int
  name: str
  client_id: int | null
  archived: bool

PlaceCreate / PlaceUpdate
  name: str
  client_id: int | null

Stop                                  pyynnössä
  kind: "home" | "client" | "place"
  client_id: int | null               vain kun kind = "client"
  place_id: int | null                vain kun kind = "place"

StopResponse
  position: int
  kind: "home" | "client" | "place"
  client_id: int | null
  place_id: int | null
  label: str                          "Koti", alias tai paikan nimi

RouteTemplateResponse
  id: int
  name: str
  client_id: int | null
  is_default: bool                    asiakkaan oletusreitti
  stops: StopResponse[]
  distance_km: decimal | null
  distance_source: "gps" | "manual" | null
  distance_set_at: datetime | null
  archived: bool

RouteTemplateCreate
  name: str
  client_id: int | null
  stops: Stop[]                       2–12
  distance_km: decimal | null         annettu arvo tallentuu lähteellä "manual"

RouteTemplateUpdate
  name: str
  stops: Stop[]
  distance_km: decimal | null

RouteDistanceUpdate                   täsmälleen toinen kentistä
  measurement_id: int
  distance_km: decimal
```

### 5.2 Reitit

| Metodi ja polku | Tarkoitus | Vastaus | Oikeus |
| --- | --- | --- | --- |
| GET `/places` | Paikat nimen mukaan. Kysely: `client_id`, `include_archived`. | 200 `PlaceResponse[]` | Jäsen |
| POST `/places` | Lisää paikka | 201 `{"id"}`; 409 nimi käytössä; 422 | Jäsen |
| PATCH `/places/{id}` | Nimeä uudelleen tai muuta linkitystä | 204; 404; 409 | Luoja tai admin |
| POST `/places/{id}/archive` | Arkistoi | 204; 404 | Luoja tai admin |
| GET `/route-templates` | Kysely: `client_id` (asiakkaan reitit) tai `scope=own` (omat reitit), `include_archived` | 200 `RouteTemplateResponse[]`, oletusreitti ensin | Jäsen |
| POST `/route-templates` | Luo reittipohja | 201 `{"id"}`; 404 viitattu kohde; 409; 422 | Jäsen |
| GET `/route-templates/{id}` | Yksi reittipohja | 200; 404 | Jäsen |
| PATCH `/route-templates/{id}` | Muuta nimeä, pysähdyksiä tai käsin annettua pituutta | 204; 404; 409; 422 | Luoja tai admin |
| PUT `/route-templates/{id}/distance` | Aseta pituus mittauksesta tai käsin (uudelleenmittaus) | 204; 404; 409 mittaus ei käytettävissä | Luoja tai admin |
| POST `/route-templates/{id}/copy` | Kopioi. Runko `{"name": str, "client_id": int \| null}`. | 201 `{"id"}` | Jäsen |
| POST `/route-templates/{id}/archive` | Arkistoi | 204; 404; 409 on oletusreitti | Luoja tai admin |

Säännöt: pysähdysten muutos ilman kenttää `distance_km` tyhjentää
pituuden. `PUT .../distance` arvolla `measurement_id` vaatii pyytäjän
oman mittauksen tilassa `recorded`. Pohjan pituudeksi tulee mittauksen
voimassa oleva matka kilometreinä.

## 6. GPS-mittaukset

```text
MeasurementCreate
  client_measurement_id: str          UUID, laitteen luoma
  distance_m: int                     0–2000000
  started_at: datetime
  ended_at: datetime
  quality: "good" | "degraded" | "incomplete"

MeasurementResponse
  id: int
  client_measurement_id: str
  distance_m: int
  corrected_distance_m: int | null
  effective_distance_km: decimal
  started_at: datetime
  ended_at: datetime
  method: "gps"
  quality: "good" | "degraded" | "incomplete"
  status: "recorded" | "discarded"
  attached: bool                      jokin matka tai reittipohja viittaa tähän

MeasurementCorrection
  corrected_distance_m: int | null    null poistaa korjauksen
```

| Metodi ja polku | Tarkoitus | Vastaus | Oikeus |
| --- | --- | --- | --- |
| POST `/distance-measurements` | Tallenna päättynyt mittaus | 201 uusi; 200 sama mittaus lähetetty uudelleen samoilla arvoilla; 409 sama tunniste eri arvoilla; 422 | Jäsen (omistajaksi) |
| GET `/distance-measurements` | Omat mittaukset. Kysely: `attached` (bool), `limit`, `after_id`. | 200 `MeasurementResponse[]` | Omistaja; admin parametrilla `user_id` |
| GET `/distance-measurements/{id}` | Yksi mittaus | 200; 404 | Omistaja, admin |
| PATCH `/distance-measurements/{id}` | Korjaa matkaa | 204; 404; 409 hylätty | Omistaja |
| POST `/distance-measurements/{id}/discard` | Hylkää virheellinen mittaus | 204; 404; 409 mittaus on käytössä | Omistaja |

Kaksoislähetys ja offline-synkronointi: laite luo tunnisteen
`client_measurement_id` aloitettaessa ja lähettää saman pyynnön niin
monta kertaa kuin tarvitaan. Palvelin palauttaa saman rivin. Lähettämätön
mittaus säilyy laitteessa tilassa `finished_unsent`, kunnes vastaus 200
tai 201 on saatu.

Keskeytynyt mittaus lähetetään laadulla `incomplete`. Käyttäjä voi
vahvistaa korjatun arvon joko mittaukseen (PATCH) tai matkan
tallennuksessa (luku 7, `distance_km`).

Mittauksen korjaus ei muuta matkoja tai reittipohjia, joihin sen arvo on
jo kopioitu.

Sopimuksessa ei ole eikä siihen lisätä kenttiä sijainnille, reitin
pisteille, nopeudelle, tarkkuudelle tai laitteelle. Keskeneräisestä
mittauksesta ei lähetetä mitään: palvelin ei tiedä, että mittaus on
käynnissä.

## 7. Toteutuneet matkat

```text
TripDistance
  source: "gps" | "template" | "manual"
  measurement_id: int | null          pakollinen kun source = "gps"
  distance_km: decimal | null         pakollinen kun source = "manual";
                                      muuten valinnainen käyttäjän korjaus

VisitTripUpdate                       PUT /visits/{id}/trip
  route_template_id: int | null
  stops: Stop[] | null                0–12; null = kopioi reittipohjasta
  started_at: datetime | null
  ended_at: datetime | null
  distance: TripDistance | null       null = pituus ei tiedossa

DrivenTripCreate                      POST /driven-trips
  trip_date: date
  purpose: "client_work" | "errand" | "supplies" | "training"
           | "administration" | "other"
  (muut kentät kuten VisitTripUpdate)
  user_id: int | null                 vain admin; oletus pyytäjä

DrivenTripResponse
  id: int
  user_id: int
  visit_id: int | null
  trip_date: date
  started_at: datetime | null
  ended_at: datetime | null
  purpose: str | null
  route_template_id: int | null
  stops: StopResponse[]
  distance_km: decimal | null
  distance_source: "gps" | "template" | "manual" | null
  source_distance_km: decimal | null
  distance_class: "measured" | "template" | "corrected" | "manual" | "unknown"
```

| Metodi ja polku | Tarkoitus | Vastaus | Oikeus |
| --- | --- | --- | --- |
| GET `/visits/{id}/trip` | Käynnin matka | 200 `DrivenTripResponse`; 404 ei käyntiä tai ei matkaa | Käynnin työntekijä, admin |
| PUT `/visits/{id}/trip` | Tallenna tai korvaa käynnin matka | 204; 404; 409 mittaus ei käytettävissä tai käynti peruttu; 422 | Käynnin työntekijä, admin |
| DELETE `/visits/{id}/trip` | Poista käynnin matka | 204; 404 | Käynnin työntekijä, admin |
| POST `/driven-trips` | Itsenäinen työmatka | 201 `{"id"}`; 409; 422 | Jäsen |
| GET `/driven-trips` | Kysely: `start_date`, `end_date` (pakolliset, enintään 366 päivää), `user_id` (admin), `standalone` (bool) | 200 `DrivenTripResponse[]` | Omat; admin kaikki |
| GET `/driven-trips/{id}` | Yksi matka | 200; 404 | Omistaja, admin |
| PATCH `/driven-trips/{id}` | Muuta itsenäistä matkaa | 204; 404; 409; 422 | Omistaja, admin |
| DELETE `/driven-trips/{id}` | Poista itsenäinen matka | 204; 404; 409 linkitettyjä kuluja tai kuitteja | Omistaja, admin |

`PUT /visits/{id}/trip` on toistettava: sama pyyntö tuottaa saman tilan.
Jo samaan käyntiin liitetty mittaus hyväksytään uudelleen.

Käynnit:

| Reitti | Muutos |
| --- | --- |
| POST `/visits/planned` | Uusi valinnainen kenttä `planned_route_template_id` |
| PATCH `/visits/{id}` | Sama kenttä |
| GET `/visits/planned`, GET `/visits/{id}` | Vastauksessa `planned_route_template_id`, `completion_source`, `auto_completion_acknowledged` |
| POST `/visits/completed` | `distance_km` säilyy. Arvo luo matkan lähteellä `manual`. |
| POST `/visits/{id}/correct` | Uusi. Admin oikaisee toteutunutta käyntiä: `completed_date`, `started_at`, `ended_at`, `duration_minutes`, `price`, `service_id`. 204; 404; 409 ei toteutunut; 422. |
| GET `/visits/auto-completed` | Uusi. Kysely `unacknowledged` (oletus true). Omat; admin kaikki. |
| POST `/visits/{id}/acknowledge-auto-completion` | Uusi. 204. |
| POST `/visits/{id}/revert-auto-completion` | Uusi. Runko `{"to": "planned" \| "cancelled"}`. Palauttaa virheellisen automaattisen kuittauksen. 204; 409 ei automaattisesti kuitattu. |

## 8. Kuitit ja kulut

```text
ReceiptCreate
  content_type: "image/jpeg" | "image/png" | "application/pdf"
  size_bytes: int                     1–10485760
  sha256: str                         64 heksamerkkiä
  visit_id: int | null
  driven_trip_id: int | null

ReceiptUpload                         vastaus luontiin
  id: int
  upload_url: str                     allekirjoitettu, voimassa 5 min
  upload_headers: object              otsakkeet, jotka latauksessa on lähetettävä
  expires_at: datetime

ReceiptResponse
  id: int
  user_id: int
  expense_id: int | null
  visit_id: int | null
  driven_trip_id: int | null
  content_type: str
  size_bytes: int
  status: "pending_upload" | "stored"
  vendor_name: str | null
  receipt_date: date | null
  total_amount: decimal | null
  category: "customer" | "company" | null
  created_at: datetime

ReceiptUpdate
  vendor_name, receipt_date, total_amount, category, visit_id, driven_trip_id

ReceiptDownload
  url: str                            allekirjoitettu, voimassa 60 s
  expires_at: datetime
```

| Metodi ja polku | Tarkoitus | Vastaus | Oikeus |
| --- | --- | --- | --- |
| POST `/receipts` | Varaa kuitti ja latausosoite | 201 `ReceiptUpload`; 422 | Jäsen |
| POST `/receipts/{id}/complete` | Vahvista lataus | 204; 404; 409 tiedosto puuttuu tai ei vastaa ilmoitettua; 422 kielletty sisältö | Omistaja |
| GET `/receipts` | Kuittivarasto. Kysely: `linked` (bool), `start_date`, `end_date`, `visit_id`, `limit`, `after_id` | 200 `ReceiptResponse[]` | Omat; admin kaikki |
| GET `/receipts/{id}` | Metatiedot | 200; 404 | Omistaja, admin |
| GET `/receipts/{id}/download` | Lyhytikäinen latausosoite | 200 `ReceiptDownload`; 404 | Omistaja, admin |
| PATCH `/receipts/{id}` | Muuta metatietoja | 204; 404; 409 | Omistaja, admin |
| POST `/receipts/{id}/link` | Linkitä kuluun. Runko `{"expense_id": int}`. | 204; 404; 409 jo linkitetty tai linkit ristiriidassa | Omistaja, admin |
| POST `/receipts/{id}/unlink` | Irrota kulusta | 204; 404 | Omistaja, admin |
| DELETE `/receipts/{id}` | Poista kuitti ja tiedosto | 204; 404; 409 säilytysvelvoite estää | Omistaja, admin |

Tiedoston sisältö ei kulje sovelluspalvelimen kautta. Latausosoite on
sidottu yhteen avaimeen, sisältötyyppiin, kokoon ja tiivisteeseen.
Latausosoitetta ei koskaan kirjata lokiin.

Kulut:

| Reitti | Muutos |
| --- | --- |
| POST `/expenses` | Uudet valinnaiset kentät `driven_trip_id` ja `receipt_ids: int[]` (linkittää luonnin yhteydessä) |
| PATCH `/expenses/{id}` | `driven_trip_id` |
| GET `/expenses`, GET `/expenses/{id}` | Vastauksessa `driven_trip_id` ja `receipt_ids` |

## 9. Asetukset

```text
OrganizationSettingsResponse / Update
  default_service_id: int | null              aktiivinen palvelu
  auto_complete_delay_hours: int | null       1–168, null = pois
  record_trip_by_default: bool
  operational_retention_months: int | null
  note_history_retention_months: int | null

UserSettingsResponse / Update
  text_size: "normal" | "large"
```

| Metodi ja polku | Oikeus |
| --- | --- |
| GET `/organization/settings` | Jäsen |
| PATCH `/organization/settings` | Admin |
| GET `/users/me/settings` | Käyttäjä itse |
| PATCH `/users/me/settings` | Käyttäjä itse |

Säilytysaikojen muutos kirjoittaa `privacy_events`-rivin.

## 10. Tietosuojatoiminnot

Kaikki vaativat admin-roolin, ellei toisin mainita. Jokainen kutsu
kirjoittaa `privacy_events`-rivin.

```text
ClientRestriction
  reason: "data_subject_request" | "legal_retention" | "dispute"
  review_date: date | null

ClientErasure
  mode: "full" | "retain_financial_records"
  confirm_alias: str                  oltava asiakkaan nykyinen alias

ErasureResult
  deleted: object                     rivimäärät tauluittain
  retained: object                    säilytetyt rivimäärät tauluittain

PrivacyEvent
  id, event_type, subject_kind, subject_id, actor_kind,
  detail_code, affected_count, occurred_at
```

| Metodi ja polku | Tarkoitus | Vastaus |
| --- | --- | --- |
| GET `/privacy/clients/{id}/export` | Kaikki asiakkaan sisäiseen tunnisteeseen liittyvät tiedot. Kysely `format=json` (oletus) tai `csv` (zip). | 200 tiedosto; 404 |
| POST `/privacy/clients/{id}/restrict` | Rajoita käsittelyä | 204; 404; 409 jo rajoitettu |
| POST `/privacy/clients/{id}/lift-restriction` | Poista rajoitus | 204; 404; 409 |
| POST `/privacy/clients/{id}/erase` | Poista asiakkaan tiedot lopullisesti | 200 `ErasureResult`; 404; 409 rajoitus `legal_retention` voimassa; 422 vahvistus ei täsmää |
| POST `/privacy/visits/{id}/erase-note-history` | Poista käynnin muistiinpanojen muutoshistoria (oikaisun täydennys) | 204; 404 |
| GET `/privacy/users/me/export` | Käyttäjän omat tiedot (tili, jäsenyydet, omat käynnit, matkat, mittaukset, kulut) | 200 tiedosto. Oikeus: käyttäjä itse. |
| GET `/privacy/organization/export` | Koko organisaation tiedot ja kuittien luettelo latausosoitteineen | 200 tiedosto |
| GET `/privacy/events` | Tapahtumaloki. Kysely `limit`, `after_id`. | 200 `PrivacyEvent[]` |

Vientitiedoston rakenne on dokumentissa 16 luvussa 2. Vienti ei sisällä
toisten asiakkaiden tietoja eikä muiden käyttäjien tunnistautumistietoja.

Organisaation poistolle ja käyttäjätilin poistolle ei ole API-reittiä
versiossa 1.0. Ne tehdään operaattorin työkalulla (dokumentti 13 luku 5).

## 11. Raportit ja vienti

| Reitti | Muutos |
| --- | --- |
| GET `/reports/work-hours`, `/expenses` | Ei muutosta |
| GET `/reports/revenue`, `/reports/clients` | Kenttä `name` on alias. Rajoitetut asiakkaat jätetään pois asiakaskohtaisista riveistä; summiin ne sisältyvät. |
| GET `/reports/mileage` | Uudet kentät alla |
| GET `/reports/monthly-summary` | Sisältää uuden kilometrirakenteen |
| GET `/reports/result` | Uusi: tulojen ja kulujen erotus |
| GET `/reports/export` | Uusi: taulukkolaskentatiedosto |

```text
MileageTotals (lisäykset)
  measured_distance_km: decimal       GPS-mitattu, korjaamaton
  estimated_distance_km: decimal      reittipohjasta, korjattu tai käsin kirjattu
  standalone_trip_count: int
  standalone_distance_km: decimal     itsenäiset matkat, sisältyy summaan distance_km

ResultReport
  start_date, end_date
  service_value: decimal              laskennallinen palvelutulo
  company_expenses: decimal
  customer_expenses: decimal          ei vähennetä tuloksesta
  result: decimal                     service_value - company_expenses
  completed_visits_without_value: int
```

`GET /reports/export`: kysely `start_date`, `end_date`,
`kind=summary|visits|trips|expenses`, `format`. Vastaus on tiedosto
otsakkeella `Content-Disposition: attachment`. Oikeus: työntekijä omat
tietonsa, admin kaikki.

Vientitiedoston sarakkeet (tietojen minimointi, PRIV-DATA-018):

| Laji | Sarakkeet |
| --- | --- |
| visits | Päivä, asiakkaan alias, palvelu, kesto minuutteina, tuntihinta, laskennallinen arvo, kilometrit, kilometrien luokka, työntekijän näyttönimi (vain adminin viennissä) |
| trips | Päivä, alkamis- ja päättymisaika, pysähdysten nimet järjestyksessä, tarkoitus, kilometrit, kilometrien luokka |
| expenses | Päivä, summa, luokka, kuvaus, linkitetyn käynnin päivä ja alias |
| summary | Jakson summat kuten raporttireiteissä |

Vientiin ei tule: sisäisiä tunnisteita, muistiinpanoja, käynnin kuvausta,
auditointisarakkeita, sähköpostiosoitteita eikä kuittitiedostoja.

## 12. Yhteydet rajapintojen välillä

```mermaid
flowchart LR
    C["/clients"] --> RT["/route-templates"]
    P["/places"] --> RT
    M["/distance-measurements"] --> RT
    M --> VT["/visits/id/trip"]
    M --> DT["/driven-trips"]
    RT --> VT
    RT --> DT
    V["/visits"] --> VT
    V --> E["/expenses"]
    DT --> E
    R["/receipts"] --> E
    V --> R
    C --> PR["/privacy/clients"]
    E --> REP["/reports"]
    VT --> REP
    DT --> REP
```
