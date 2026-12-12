# 03 – Tavoitetietomalli (Sujuvast 1.0)

> **Päivitetty, revisio 2 (10.12.2026):** nykyinen henkilöasiakasrakenne
> säilyy Nimimallina ja Alias-malli rakennetaan rinnalle. Muutokset:
> `20-revision-2-profile-architecture.md`. Ristiriidassa dokumentti 20 on
> voimassa.

Laadittu 10.12.2026. Tämä dokumentti on tietomallin lukittava määrittely.
Nykytila on dokumentissa 01, vertailu dokumentissa 04 ja migraatiot
dokumentissa 08. SQL-katkelmat ovat määrittelyä, eivät suoritettavia
migraatioita.

## 1. Periaatteet

1. Toimivat rakenteet säilyvät: `users`, organisaatiot, tunnistautuminen,
   `visits`, `visit_notes`, `expenses` ja raportointimoottori.
2. Asiakas tunnistetaan järjestelmässä vain sisäisellä tunnisteella ja
   käyttäjän antamalla aliaksella.
3. Sijainti on looginen tunniste: koti, asiakas tai nimetty paikka.
   Osoitteita, postinumeroita, koordinaatteja tai karttapalvelujen
   tunnisteita ei ole missään taulussa.
4. Matkasta tallennetaan kokonaispituus. Osuuspituuksia ei tallenneta eikä
   johdeta.
5. Toteutunut tieto on tilannekuva: reittipohjan, hinnan tai aliaksen
   muutos ei muuta aiempia käyntejä eikä matkoja.
6. Jokainen uusi liiketoimintataulu kuuluu organisaatioon ja käyttää
   yhdistelmäviiteavaimia kuten v022.

Aliaksen käyttö ei ole anonymisointia. Alias, käynnit, palvelut ja matkat
muodostavat yhdessä edelleen henkilötietoja, kun rekisterinpitäjä tietää,
ketä alias tarkoittaa.

## 2. Tietomallivaatimukset

| Tunniste | Vaatimus | Luonne |
| --- | --- | --- |
| PRIV-DATA-001 | Alias-profiilin asiakkaalla on vain sisäinen tunniste ja kutsumanimi. Kohdat 001–003 koskevat Alias-profiilia (revisio 2, dokumentti 20 luku 5.1). | SUJUVAST |
| PRIV-DATA-002 | Asiakkaan osoitetta, postinumeroa tai paikkakuntaa ei ole tietokannassa, API:ssa, käyttöliittymässä eikä vienneissä. | SUJUVAST |
| PRIV-DATA-003 | Asiakkaan puhelinnumeroa tai sähköpostiosoitetta ei tallenneta. | SUJUVAST |
| PRIV-DATA-004 | Henkilötunnukselle tai terveystiedolle ei ole kenttää. | SUJUVAST |
| PRIV-DATA-005 | Oikean nimen ja aliaksen yhdistävää rekisteriä ei ylläpidetä. Migraation aliasluetteloa ei tallenneta. | SUJUVAST |
| PRIV-DATA-006 | Aliaksen muutos ei katkaise yhtään viittausta: kaikki viittaukset käyttävät sisäistä tunnistetta. | SUJUVAST |
| PRIV-DATA-007 | Paikalla on vain tunniste, nimi ja valinnainen asiakaslinkitys. | SUJUVAST |
| PRIV-DATA-008 | Koti on looginen pysähdyslaji. Kotiosoitetta ei ole missään. | SUJUVAST |
| PRIV-DATA-009 | Koordinaatteja, raakoja GPS-pisteitä tai sijaintihistoriaa ei ole API-sopimuksissa, tietokannassa, lokeissa eikä kuittitiedostojen metatiedoissa. | SUJUVAST |
| PRIV-DATA-010 | GPS-mittauksesta tallennetaan vain kokonaismatka, alku- ja loppuaika, menetelmä, laatuluokka ja tila. | SUJUVAST |
| PRIV-DATA-011 | Reittipohjalla on vain kokonaispituus. Osuuspituuksia ei tallenneta eikä päätellä. | SUJUVAST |
| PRIV-DATA-012 | Toteutuneen matkan kilometrit ja pysähdykset ovat tilannekuva. Reittipohjan muutos ei muuta niitä. | SUJUVAST |
| PRIV-DATA-013 | GPS-mitattu, reittipohjasta otettu, käsin kirjattu ja käyttäjän korjaama arvo ovat erotettavissa. | SUJUVAST |
| PRIV-DATA-014 | Kartta-, geokoodaus- tai GPS-analytiikkapalveluun ei ole integraatiota. | SUJUVAST |
| PRIV-DATA-015 | Kuittitiedostot ovat yksityisessä S3-säiliössä läpinäkymättömillä avaimilla. Pääsy vain lyhytikäisellä allekirjoitetulla osoitteella autorisoinnin jälkeen. | SUJUVAST |
| PRIV-DATA-016 | Rahasummat lasketaan vain kuluista. Kuitin summa ei koskaan kasvata raportin lukuja. | SUJUVAST |
| PRIV-DATA-017 | Vapaa tekstikenttä on olemassa vain, jos sillä on perusteltu käyttötarkoitus. Jokaisella on pituusraja. | SUJUVAST |
| PRIV-DATA-018 | Vientitiedosto sisältää vain raportin tarvitsemat kentät. | SUJUVAST |
| PRIV-DATA-019 | Jokaisella uudella liiketoimintataululla on `organization_id` ja yhdistelmäviiteavaimet saman organisaation riveihin. | SUJUVAST |
| PRIV-DATA-020 | Tunnistautumista ja salausarkkitehtuuria ei muuteta. Käytettyjä AAD-tunnisteita ei oteta uudelleen käyttöön. | SUJUVAST |

## 3. ER-kaavio

```mermaid
erDiagram
    organizations ||--o{ organization_memberships : ""
    users ||--o{ organization_memberships : ""
    organizations ||--|| organization_settings : ""
    users ||--o| user_settings : ""
    organizations ||--o{ clients : ""
    organizations ||--o{ services : ""
    organizations ||--o{ places : ""
    clients ||--o{ client_services : "asiakashinta"
    services ||--o{ client_services : ""
    clients o|--o| route_templates : "oletusreitti"
    clients ||--o{ route_templates : "asiakkaan reitit"
    clients ||--o{ places : "valinnainen linkitys"
    route_templates ||--|{ route_template_stops : "pysähdykset"
    clients ||--o{ route_template_stops : "asiakas pysähdyksenä"
    places ||--o{ route_template_stops : "paikka pysähdyksenä"
    distance_measurements ||--o| route_templates : "mitattu pituus"
    clients ||--o{ visits : ""
    services ||--o{ visits : ""
    route_templates ||--o{ visits : "suunniteltu reitti"
    visits ||--o{ visit_notes : ""
    visit_notes ||--o{ visit_note_history : ""
    visits ||--o| driven_trips : "käynnin matka"
    route_templates ||--o{ driven_trips : "käytetty pohja"
    distance_measurements ||--o| driven_trips : "mitattu matka"
    driven_trips ||--o{ driven_trip_stops : "tilannekuva"
    visits ||--o{ expenses : ""
    driven_trips ||--o{ expenses : ""
    expenses ||--o{ receipts : "tositteet"
    visits ||--o{ receipts : "tallennusyhteys"

    clients {
        int id PK
        int organization_id FK
        bytea kutsumanimi_salattu
        varchar customer_profile
        int default_service_id FK
        int default_route_template_id FK
        timestamp archived_at
        timestamp restricted_at
        varchar20 restriction_reason
        date restriction_review_date
    }
    client_services {
        int id PK
        int organization_id FK
        int client_id FK
        int service_id FK
        decimal hourly_rate
    }
    services {
        int id PK
        int organization_id FK
        varchar150 name
        decimal default_hourly_rate
        int default_duration_minutes
        timestamp archived_at
    }
    places {
        int id PK
        int organization_id FK
        varchar60 name
        varchar60 name_key
        int client_id FK
        timestamp archived_at
    }
    route_templates {
        int id PK
        int organization_id FK
        int client_id FK
        varchar60 name
        decimal distance_km
        varchar20 distance_source
        int distance_measurement_id FK
        timestamp distance_set_at
        timestamp archived_at
    }
    route_template_stops {
        int id PK
        int organization_id FK
        int route_template_id FK
        int position
        varchar10 stop_kind
        int client_id FK
        int place_id FK
    }
    distance_measurements {
        int id PK
        int organization_id FK
        int user_id FK
        uuid client_measurement_id
        int distance_m
        int corrected_distance_m
        timestamp started_at
        timestamp ended_at
        varchar20 method
        varchar20 quality
        varchar20 status
    }
    driven_trips {
        int id PK
        int organization_id FK
        int user_id FK
        int visit_id FK
        date trip_date
        varchar20 purpose
        int route_template_id FK
        decimal distance_km
        varchar20 distance_source
        decimal source_distance_km
        int distance_measurement_id FK
    }
    driven_trip_stops {
        int id PK
        int organization_id FK
        int driven_trip_id FK
        int position
        varchar10 stop_kind
        int client_id FK
        int place_id FK
    }
    visits {
        int id PK
        int organization_id FK
        int client_id FK
        int service_id FK
        int user_id FK
        varchar20 status
        decimal price
        decimal distance_km
        int planned_route_template_id FK
        varchar10 completion_source
        timestamp auto_completion_acknowledged_at
    }
    expenses {
        int id PK
        int organization_id FK
        int visit_id FK
        int driven_trip_id FK
        int user_id FK
        date expense_date
        decimal amount
        varchar20 category
        varchar255 description
    }
    receipts {
        int id PK
        int organization_id FK
        int user_id FK
        int expense_id FK
        int visit_id FK
        int driven_trip_id FK
        varchar200 storage_key
        varchar50 content_type
        int size_bytes
        bytea sha256
        varchar20 status
        varchar100 vendor_name
        date receipt_date
        decimal total_amount
        varchar20 category
    }
    organization_settings {
        int organization_id FK
        int default_service_id FK
        smallint auto_complete_delay_hours
        boolean record_trip_by_default
        smallint operational_retention_months
        smallint note_history_retention_months
    }
    user_settings {
        int user_id FK
        varchar10 text_size
    }
```

Kaaviosta puuttuvat `visit_notes`- ja `visit_note_history`-taulujen
sarakkeet (ennallaan), tunnistautumisen taulut (ennallaan, dokumentti 01
luku 4) sekä hallinnolliset taulut `privacy_events` ja
`organization_offboarding` (luku 11), joilla ei tarkoituksella ole
viiteavaimia.

## 4. Yhteiset säännöt uusille tauluille

Ellei taulun kohdalla toisin sanota:

| Asia | Sääntö |
| --- | --- |
| Pääavain | `id INT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY` |
| Organisaatio | `organization_id INT NOT NULL`, viiteavain `organizations(id)` ON DELETE RESTRICT ON UPDATE RESTRICT, rajoite `fk_<taulu>_organization` |
| Yhdistelmäavain | `uq_<taulu>_organization_id UNIQUE (organization_id, id)` |
| Viittaukset | Aina yhdistelmäviiteavain `(organization_id, <sarake>)` → `(organization_id, id)`, ON DELETE RESTRICT ON UPDATE RESTRICT |
| Omistaja | `user_id` viittaa jäsenyyteen: `(organization_id, user_id)` → `organization_memberships (organization_id, user_id)` |
| Ajat | `created_at`, `updated_at TIMESTAMP NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')`, trigger `trg_<taulu>_updated_at` |
| Tekijä | `created_by_user_id INT NOT NULL REFERENCES users(id) ON DELETE RESTRICT`, trigger `trg_<taulu>_created_by`; `updated_by_user_id INT NULL` |
| Sovellusroolin oikeudet | SELECT, INSERT, UPDATE. DELETE vain tauluissa, joissa se on erikseen mainittu. |
| Tekstin validointi | Palvelukerroksessa: NUL-merkki hylätään, alku- ja lopputyhjät poistetaan, pituus tarkistetaan |
| Aurora DSQL | Ei triggereitä: `updated_at` asetetaan repositoryssa ja `created_by`-suojaus palvelukerroksessa. Indeksit `CREATE INDEX ASYNC`. Ks. luku 14. |

Kaikki etäisyydet tallennetaan kilometreinä tyypillä `DECIMAL(10,2)`
lukuun ottamatta GPS-mittauksen raaka-arvoa, joka on metreinä
(`distance_m INT`). Muunnos on yksi yhteinen funktio: kilometrit =
metrit / 1000 pyöristettynä kahteen desimaaliin (puolikkaat ylöspäin).

## 5. Asiakkaat ja palvelut

### 5.1 clients (muuttuu)

Käyttötarkoitus: yrittäjän asiakkuus, johon käynnit, reitit ja
asiakaskohtaiset oletukset liittyvät.

| Sarake | Tyyppi | NULL | Oletus | Kuvaus |
| --- | --- | --- | --- | --- |
| id | INT identity | NN | – | Muuttumaton sisäinen tunniste. Ei koskaan uudelleenkäytetä. |
| organization_id | INT | NN | – | |
| kutsumanimi | Salattu (SEC-V1-05) | NULL | – | Pakollinen Alias-profiilissa. Tallennusrakenne OD-A-21. |
| customer_profile | VARCHAR | NN | 'name' | Ehdotus PROFILE-linjalle (20 luku 5.3) |
| default_service_id | INT | NULL | – | Asiakkaan tavallinen palvelu |
| default_route_template_id | INT | NULL | – | Oletusreitti (Kotikäynti) |
| archived_at | TIMESTAMP | NULL | – | NULL = aktiivinen |
| restricted_at | TIMESTAMP | NULL | – | Käsittely rajoitettu (16 luku 5) |
| restriction_reason | VARCHAR(20) | NULL | – | 'data_subject_request', 'legal_retention', 'dispute' |
| restriction_review_date | DATE | NULL | – | Päivä, jolloin rajoitus tarkistetaan |
| auditointisarakkeet | – | – | – | Ennallaan |

**Säilyvät:** `first_name`, `last_name`, `phone`, `email`,
`street_address`, `postal_code`, `city`, `distance_from_home_km`. Ne ovat
Nimimallin kenttiä. Alias-profiilin rivillä ne ovat NULL (dokumentti 20
luku 5.1, PRIV-PROF-003).

Rajoitteet:

- Profiilikohtainen ehto (20 luku 5.3): Alias-rivillä kutsumanimi on
  asetettu ja nimikentät NULL, Nimimallin rivillä nimet on asetettu.
- Kutsumanimen yksilöllisyys organisaatiossa ilman selväkielistä
  vertailumuotoa (PRIV-PROF-005, OD-A-21).
- `chk_clients_restriction CHECK ((restricted_at IS NULL) = (restriction_reason IS NULL))`.
- `chk_clients_restriction_reason CHECK (restriction_reason IN (...))`.
- `fk_clients_default_service`: `(organization_id, default_service_id)` →
  `services (organization_id, id)`.
- `fk_clients_default_route`: `(organization_id, id, default_route_template_id)`
  → `route_templates (organization_id, client_id, id)`. Oletusreitti voi
  siis olla vain asiakkaan oma reitti.

Aliaksen säännöt (palvelukerros, `services/label_validation.py`):

| Sääntö | Arvo |
| --- | --- |
| Pituus | 1–60 merkkiä tyhjien poiston jälkeen |
| Kielletyt merkit | NUL, ohjausmerkit, rivinvaihdot, `@` |
| Numerot | Enintään 4 numeromerkkiä (estää puhelinnumeron, henkilötunnuksen ja postinumeron sisältävät syötteet) |
| Varattu sana | `Koti` kirjainkoosta riippumatta |
| Yksilöllisyys | Organisaatiossa. Ristiriita → 409. Toteutus OD-A-21. |
| Automaattinen muodostus | Ei koskaan oikeasta nimestä. Järjestelmä ehdottaa enintään muotoa `Asiakas <tunniste>`. |

Säännöt vähentävät tahattomia henkilötietoja, mutta eivät estä käyttäjää
kirjoittamasta oikeaa nimeä aliakseksi. Käyttöliittymä ohjaa
(dokumentti 07 luku 3), eikä validointia esitetä takeena.

Haku ja lajittelu tehdään sovelluksessa avatuista arvoista sivutuksen
rajoissa (SEC-COST-01, säännöt R1–R4).

Kutsumanimen muuttaminen: `PATCH /clients/{id}` päivittää vain
asiakasrivin. Raportit ja historia näyttävät aina nykyisen nimen. Vanhaa
nimeä ei säilytetä.

Arkistointi: `archived_at` asetetaan. Arkistoidulle asiakkaalle ei voi
luoda käyntejä tai reittejä, mutta historia ja raportit säilyvät.
Palautus: `POST /clients/{id}/restore`.

Poistaminen: sovellusroolilla ei ole DELETE-oikeutta. Lopullinen poisto
tehdään tietosuojatoiminnolla (dokumentti 16 luku 4).

Salaus: kutsumanimi salataan kenttätasolla (päätös D9, dokumentti 20).
Paikkojen nimien suojaustaso on avoin (OD-A-22).

### 5.2 client_services (uusi)

Käyttötarkoitus: asiakaskohtainen tuntihinta palvelulle.

| Sarake | Tyyppi | NULL | Kuvaus |
| --- | --- | --- | --- |
| id, organization_id | – | NN | Yhteiset säännöt |
| client_id | INT | NN | |
| service_id | INT | NN | |
| hourly_rate | DECIMAL(10,2) | NN | `chk_client_services_rate` >= 0 |
| auditointisarakkeet | – | – | |

Rajoitteet: `uq_client_services UNIQUE (organization_id, client_id, service_id)`.
Sovellusroolilla on DELETE (asiakashinnan poistaminen palauttaa
oletushinnan).

Hinnan määräytyminen käynnille (palvelukerros, muuttumaton järjestys):

1. pyynnössä annettu `price`
2. `client_services.hourly_rate`
3. `services.default_hourly_rate`
4. NULL

Tulos kopioidaan sarakkeeseen `visits.price` luontihetkellä, kuten
nykyisin. Myöhempi hinnanmuutos ei muuta olemassa olevia käyntejä.

### 5.3 services (muuttuu)

| Sarake | Muutos |
| --- | --- |
| name | Säilyy. Validointiraja 60 merkkiä, samat merkkisäännöt kuin aliaksella ilman numerorajaa. |
| description | Säilyy (revisio 2). Ei näytetä eikä täytetä Alias-profiilissa. |
| default_hourly_rate | Säilyy |
| default_duration_minutes | Uusi, `INT NULL`, `chk_services_default_duration` > 0 |
| archived_at | Uusi, `TIMESTAMP NULL` |

Arkistoitua palvelua ei tarjota uusille käynneille. Vanhat käynnit
viittaavat siihen edelleen. Palvelua ei poisteta.

Historia: käynnin hinta on tilannekuva (`visits.price`). Palvelun nimeä ei
kopioida käynnille, joten nimen muutos näkyy myös vanhoissa raporteissa.
Sääntö: nimen muutos on oikaisu. Jos palvelun sisältö muuttuu, vanha
arkistoidaan ja luodaan uusi.

Toimialakohtaiset nimitykset: `organizations.industry` valitsee
käyttöliittymän sanaston ja käyttöönoton palveluehdotukset
(dokumentti 07 luku 12). Tietokantaan ei tule toimialakohtaisia tauluja.
Ehdotetut palvelunimet eivät viittaa terveydentilaan (esimerkiksi
"Asiointiapu", "Kotikäynti", "Siivous").

## 6. Paikat ja reittipohjat

### 6.1 Pysähdyksen laji

Reitin pysähdys on yksi kolmesta:

| `stop_kind` | Viittaus | Näytettävä nimi |
| --- | --- | --- |
| `home` | Ei viittausta | Kiinteä teksti "Koti" |
| `client` | `client_id` | Asiakkaan nykyinen alias |
| `place` | `place_id` | Paikan nykyinen nimi |

Koti ei ole rivi missään taulussa. Se tarkoittaa matkan tekijän omaa
lähtöpaikkaa ilman muuta tietoa. Asiakkaita ei kopioida paikkarekisteriin:
asiakas on reittikohde suoraan tunnisteellaan, joten päällekkäistä
asiakasrekisteriä ei synny.

### 6.2 places (uusi)

Käyttötarkoitus: käyttäjän nimeämät asiointi- ja muut kohteet.

| Sarake | Tyyppi | NULL | Kuvaus |
| --- | --- | --- | --- |
| id, organization_id | – | NN | |
| name | VARCHAR(60) | NN | Käyttäjän antama nimi, esim. "Lähikauppa" |
| name_key | VARCHAR(60) | NN | Vertailumuoto |
| client_id | INT | NULL | Valinnainen: paikkaa tarjotaan ensin tämän asiakkaan reiteissä |
| archived_at | TIMESTAMP | NULL | |
| auditointisarakkeet | – | – | |

Rajoitteet: `uq_places_name UNIQUE (organization_id, name_key)`,
`chk_places_name` (ei tyhjä), `fk_places_organization_client`.
Nimen säännöt ovat samat kuin aliaksella. `Koti` on varattu.

Paikan tyyppiä ei ole: mikään versio 1.0:n toiminto ei tarvitse sitä.

Kiellettyä: osoite, postinumero, paikkakunta, koordinaatit,
karttapalvelun tunniste, aukioloajat tai muu ulkoinen tieto.

Poistaminen: paikka arkistoidaan. Fyysinen poisto vain
tietosuojatoiminnossa tai organisaation poistossa.

### 6.3 route_templates (uusi, taulun trips rinnalle)

Käyttötarkoitus: uudelleenkäytettävä reitti ja sen kokonaispituus.

| Sarake | Tyyppi | NULL | Kuvaus |
| --- | --- | --- | --- |
| id, organization_id | – | NN | |
| client_id | INT | NULL | Asetettu = asiakkaan reitti. NULL = oma reitti. |
| name | VARCHAR(60) | NN | Esim. "Kotikäynti", "Kauppareissu" |
| distance_km | DECIMAL(10,2) | NULL | Kokonaispituus. NULL = ei vielä tiedossa. |
| distance_source | VARCHAR(20) | NULL | 'gps' tai 'manual' |
| distance_measurement_id | INT | NULL | Mittaus, josta pituus on peräisin |
| distance_set_at | TIMESTAMP | NULL | Milloin pituus viimeksi asetettiin |
| archived_at | TIMESTAMP | NULL | |
| auditointisarakkeet | – | – | |

Rajoitteet:

- `uq_route_templates_client UNIQUE (organization_id, client_id, id)`
  (oletusreitin viiteavaimen kohde).
- `chk_route_templates_distance CHECK (distance_km >= 0)`.
- `chk_route_templates_source CHECK ((distance_km IS NULL) = (distance_source IS NULL))`.
- `chk_route_templates_source_value CHECK (distance_source IN ('gps', 'manual'))`.
- `chk_route_templates_measurement CHECK ((distance_source = 'gps') = (distance_measurement_id IS NOT NULL))`.
- Indeksi `idx_route_templates_organization_client (organization_id, client_id)`.

Säännöt (palvelukerros):

- Asiakkaan luonti luo samassa transaktiossa reittipohjan "Kotikäynti"
  pysähdyksillä koti → asiakas → koti ilman pituutta ja asettaa sen
  oletusreitiksi.
- Reitillä on 2–12 pysähdystä. Peräkkäiset pysähdykset eivät saa olla
  sama kohde.
- Nimi on yksilöllinen asiakkaan reittien joukossa ja erikseen omien
  reittien joukossa (tarkistus palvelukerroksessa, ei tietokantarajoite).
- Uudelleenmittaus korvaa sarakkeet `distance_km`, `distance_source`,
  `distance_measurement_id` ja `distance_set_at`. Vanhaa arvoa ei
  säilytetä pohjassa. Se säilyy niissä toteutuneissa matkoissa, joihin se
  aikanaan kopioitiin.
- Pysähdysten muuttaminen tyhjentää pituuden (pituus kuului vanhalle
  reitille), ellei käyttäjä anna uutta arvoa samassa pyynnössä.
- Kopiointi luo uuden pohjan samoilla pysähdyksillä ilman pituutta.
- Oletusreittinä olevaa pohjaa ei voi arkistoida ennen kuin asiakkaalle
  on valittu toinen oletus tai asiakas on arkistoitu.
- Omat reitit ovat organisaation yhteisiä kuten nykyiset tallennetut
  matkat: jokainen jäsen lukee, luoja tai ylläpitäjä muokkaa (OD-A-09).

Esimerkki: Koti → Asiakas A → Lähikauppa → Asiakas A → Koti, mitattu
kokonaispituus 11,80 km. Rivillä on yksi luku. Viiden pysähdyksen neljää
osuutta ei tunneta.

### 6.4 route_template_stops (uusi)

| Sarake | Tyyppi | NULL | Kuvaus |
| --- | --- | --- | --- |
| id, organization_id | – | NN | |
| route_template_id | INT | NN | |
| position | INT | NN | 1 = lähtö |
| stop_kind | VARCHAR(10) | NN | 'home', 'client', 'place' |
| client_id | INT | NULL | Vain lajilla 'client' |
| place_id | INT | NULL | Vain lajilla 'place' |
| created_by_user_id | INT | NN | |

Rajoitteet:

- `uq_route_template_stops_position UNIQUE (route_template_id, position)`.
- `chk_route_template_stops_position CHECK (position > 0)`.
- `chk_route_template_stops_kind CHECK (stop_kind IN ('home', 'client', 'place'))`.
- `chk_route_template_stops_target CHECK ((stop_kind = 'home' AND client_id IS NULL AND place_id IS NULL) OR (stop_kind = 'client' AND client_id IS NOT NULL AND place_id IS NULL) OR (stop_kind = 'place' AND place_id IS NOT NULL AND client_id IS NULL))`.
- Yhdistelmäviiteavaimet reittipohjaan, asiakkaaseen ja paikkaan.

Pysähdyksiä ei päivitetä: koko lista korvataan (DELETE + INSERT), kuten
nykyiset matkaosuudet. Sovellusroolilla on SELECT, INSERT ja DELETE.
Sarakkeita `updated_at` ja `updated_by_user_id` ei ole.

## 7. GPS-mittaukset

### 7.1 distance_measurements (uusi)

Käyttötarkoitus: yhden käyttäjän aloittaman mittauksen lopputulos.
Mittaus tapahtuu puhelimessa. Backend saa tiedon vasta, kun mittaus on
päättynyt.

| Sarake | Tyyppi | NULL | Oletus | Kuvaus |
| --- | --- | --- | --- | --- |
| id, organization_id | – | NN | – | |
| user_id | INT | NN | – | Mittauksen tekijä |
| client_measurement_id | UUID | NN | – | Laitteessa luotu tunniste. Idempotenssiavain. |
| distance_m | INT | NN | – | Mitattu kokonaismatka metreinä. Ei muutu koskaan. |
| corrected_distance_m | INT | NULL | – | Käyttäjän vahvistama korjaus |
| corrected_at | TIMESTAMP | NULL | – | |
| started_at | TIMESTAMP | NN | – | UTC, minuutin tarkkuus |
| ended_at | TIMESTAMP | NN | – | UTC, minuutin tarkkuus |
| method | VARCHAR(20) | NN | 'gps' | Sallittu arvo: 'gps' |
| quality | VARCHAR(20) | NN | – | 'good', 'degraded', 'incomplete' |
| status | VARCHAR(20) | NN | 'recorded' | 'recorded', 'discarded' |
| created_at | TIMESTAMP | NN | UTC nyt | |

Rajoitteet:

- `uq_distance_measurements_client_id UNIQUE (organization_id, user_id, client_measurement_id)`.
- `chk_distance_measurements_distance CHECK (distance_m BETWEEN 0 AND 2000000)`.
- `chk_distance_measurements_corrected CHECK (corrected_distance_m BETWEEN 0 AND 2000000)`.
- `chk_distance_measurements_correction CHECK ((corrected_distance_m IS NULL) = (corrected_at IS NULL))`.
- `chk_distance_measurements_time CHECK (ended_at >= started_at)`.
- CHECK-rajoitteet sarakkeille `method`, `quality` ja `status`.

Laatuluokat:

| Arvo | Merkitys |
| --- | --- |
| good | Mittaus eteni katkoitta |
| degraded | Laite ilmoitti signaalikatkoja tai heikkoa tarkkuutta. Arvo voi olla epätarkka. |
| incomplete | Mittaus keskeytyi (sovellus suljettiin, lupa poistui). Arvo on alaraja. |

Voimassa oleva matka on `corrected_distance_m`, jos se on asetettu,
muuten `distance_m`.

Mitä ei tallenneta: koordinaatit, reittipisteet, nopeus, suunta,
korkeus, tarkkuus metreinä, laitteen tunnisteet, verkon tiedot, pysähdysten
ajat tai paikat.

Yhteys kohteisiin on kohteen puolella: `driven_trips.distance_measurement_id`
ja `route_templates.distance_measurement_id`. Sama mittaus voi olla sekä
toteutuneen matkan että reittipohjan pituuden lähde.

Elinkaari: mittaus, johon mikään matka tai reittipohja ei viittaa, on
irrallinen. Ajastettu siivous poistaa irralliset ja hylätyt mittaukset
(dokumentti 15 luku 3). Sovellusroolilla on SELECT, INSERT ja UPDATE
(vain korjaus- ja tilasarakkeet, sarakeoikeuksina).

### 7.2 Laitteen paikallinen tila

Tämä ei ole tietokantataulu vaan mobiilisovelluksen muistissa ja
paikallisessa tallennuksessa oleva tila. Se määritellään tässä, koska se on
osa tietomallia.

| Tieto | Säilytys | Huomio |
| --- | --- | --- |
| `client_measurement_id` | Pysyvä paikallinen | Luodaan aloitettaessa |
| Kertynyt matka metreinä | Pysyvä paikallinen | Päivittyy mittauksen aikana |
| Aloitusaika | Pysyvä paikallinen | |
| Tila | Pysyvä paikallinen | 'measuring', 'interrupted', 'finished_unsent' |
| Signaalikatkojen lukumäärä | Pysyvä paikallinen | Laatuluokan määrittämiseen |
| Viimeisin sijaintipiste | **Vain muisti** | Tarvitaan seuraavan lisäyksen laskemiseen. Ei koskaan levylle, lokiin tai verkkoon. |

Kun sovellus suljetaan kesken mittauksen, viimeisin piste katoaa.
Mittausta ei voi jatkaa saumattomasti, joten tila on 'interrupted' ja
laatuluokaksi tulee 'incomplete'. Tämä on tarkoituksellinen seuraus siitä,
ettei sijaintia tallenneta.

## 8. Käynnit ja matkat

### 8.1 visits (muuttuu)

Uudet sarakkeet:

| Sarake | Tyyppi | NULL | Kuvaus |
| --- | --- | --- | --- |
| planned_route_template_id | INT | NULL | Suunnitellulle käynnille valittu reittipohja |
| completion_source | VARCHAR(10) | NULL | 'user' tai 'auto'. NULL ennen uudistusta kuitatuilla ja muilla kuin toteutuneilla. |
| auto_completion_acknowledged_at | TIMESTAMP | NULL | Käyttäjä on kuitannut automaattisen kuittauksen ilmoituksen |

Rajoitteet: `fk_visits_planned_route` (yhdistelmäviiteavain),
`chk_visits_completion_source CHECK (completion_source IN ('user', 'auto'))`,
`chk_visits_completion_state CHECK (completion_source IS NULL OR status = 'completed')`,
`chk_visits_acknowledged CHECK (auto_completion_acknowledged_at IS NULL OR completion_source = 'auto')`.

`visits.distance_km` säilyy. Se on käynnin `driven_trips`-rivin
`distance_km`-arvon kopio, jonka palvelukerros päivittää samassa
transaktiossa. Raportointi lukee sitä kuten nykyisin.

`visits.description`: validointiraja 500 merkkiä (OD-A-17).

Automaattinen kuittaus (erillinen vaihe PRIV-BE-6, hyväksytty vaatimus):

- Ajastettu tehtävä kuittaa suunnitellun käynnin, jonka suunniteltu
  päättymisaika + organisaation viive on ohitettu.
- Päättymisaika = `planned_at` + `planned_duration_minutes`, toissijaisesti
  palvelun `default_duration_minutes`.
- Käynti ilman suunniteltua kellonaikaa ei kuittaudu automaattisesti
  (OD-A-08).
- Automaattinen kuittaus ei koskaan luo matkaa eikä kilometrejä, koska
  kukaan ei ole vahvistanut niitä.
- `completion_source = 'auto'`. Etusivu näyttää ilmoituksen, kunnes
  `auto_completion_acknowledged_at` on asetettu.

### 8.2 driven_trips (uusi, taulun visit_trip_legs rinnalle)

Käyttötarkoitus: yksi tosiasiallisesti ajettu matka. Joko käynnin matka
tai itsenäinen työmatka.

| Sarake | Tyyppi | NULL | Kuvaus |
| --- | --- | --- | --- |
| id, organization_id | – | NN | |
| user_id | INT | NN | Matkan tekijä. Käynnin matkalla sama kuin käynnin työntekijä. |
| visit_id | INT | NULL | Asetettu = käynnin matka |
| trip_date | DATE | NN | Paikallinen päivä |
| started_at, ended_at | TIMESTAMP | NULL | GPS-mittauksesta tai käyttäjältä |
| purpose | VARCHAR(20) | NULL | Itsenäisen matkan tarkoitus (rakenteinen) |
| route_template_id | INT | NULL | Käytetty reittipohja (tieto, ei laskentaperuste) |
| distance_km | DECIMAL(10,2) | NULL | Matkan voimassa oleva pituus |
| distance_source | VARCHAR(20) | NULL | 'gps', 'template', 'manual' |
| source_distance_km | DECIMAL(10,2) | NULL | Lähteen tarjoama arvo ennen käyttäjän korjausta |
| distance_measurement_id | INT | NULL | Vain lähteellä 'gps' |
| auditointisarakkeet | – | – | |

Rajoitteet:

- `uq_driven_trips_visit UNIQUE (visit_id)`: käynnillä on enintään yksi matka.
- `chk_driven_trips_distance CHECK (distance_km >= 0)` ja sama sarakkeelle
  `source_distance_km`.
- `chk_driven_trips_source CHECK ((distance_km IS NULL) = (distance_source IS NULL))`.
- `chk_driven_trips_source_value CHECK (distance_source IN ('gps', 'template', 'manual'))`.
- `chk_driven_trips_measurement CHECK ((distance_source = 'gps') = (distance_measurement_id IS NOT NULL))`.
- `chk_driven_trips_offered CHECK ((distance_source IN ('gps', 'template')) = (source_distance_km IS NOT NULL))`.
- `chk_driven_trips_purpose CHECK (purpose IN ('client_work', 'errand', 'supplies', 'training', 'administration', 'other'))`.
- `chk_driven_trips_context CHECK (visit_id IS NOT NULL OR purpose IS NOT NULL)`.
- `chk_driven_trips_time CHECK (ended_at >= started_at)`.
- Indeksit: `idx_driven_trips_organization_user_date (organization_id, user_id, trip_date)`.

Arvojen luokittelu (PRIV-DATA-013):

| Luokka | Ehto |
| --- | --- |
| GPS-mitattu | `distance_source = 'gps'` ja `distance_km = source_distance_km` |
| Reittipohjasta | `distance_source = 'template'` ja `distance_km = source_distance_km` |
| Käyttäjän korjaama | `distance_source IN ('gps', 'template')` ja `distance_km <> source_distance_km` |
| Käsin kirjattu | `distance_source = 'manual'` |
| Ei tiedossa | `distance_km IS NULL` |

Raporteissa "mitattu" on ensimmäinen luokka ja "arvioitu" kolme
seuraavaa.

Historian säilyminen: lähteellä 'template' arvo kopioidaan pohjasta
sarakkeisiin `source_distance_km` ja `distance_km` tallennushetkellä.
Pohjan myöhempi muutos ei koske riviin.

Sovellusroolilla on DELETE: käyttäjä voi poistaa oman virheellisen
matkansa. Jos matkaan on linkitetty kuluja tai kuitteja, linkitys
poistetaan ensin (RESTRICT).

### 8.3 driven_trip_stops (uusi)

Sama rakenne ja samat rajoitteet kuin taulussa `route_template_stops`,
viittaus sarakkeella `driven_trip_id`. Pysähdykset kopioidaan
reittipohjasta tai käyttäjän valinnasta tallennushetkellä. Matkalla voi
olla nolla pysähdystä (pelkkä kilometrimäärä).

### 8.4 Suhteet

```mermaid
flowchart TB
    V[Käynti] -->|0..1| T[Toteutunut matka]
    S[Itsenäinen työmatka] --> T
    T -->|0..n| ST[Pysähdysten tilannekuva]
    T -->|0..1| M[GPS-mittaus]
    T -->|0..1| RT[Reittipohja, viite]
    V -->|0..n| E[Kulu]
    T -->|0..n| E
    E -->|0..n| R[Kuitti]
    V -.tallennusyhteys.-> R
```

## 9. Kulut ja kuittivarasto

### 9.1 expenses (muuttuu)

- Uusi sarake `driven_trip_id INT NULL` (yhdistelmäviiteavain).
- Uusi rajoite `uq_expenses_organization_id UNIQUE (organization_id, id)`,
  jota kuittien viiteavain tarvitsee.
- Uusi rajoite `chk_expenses_category CHECK (category IN ('customer', 'company'))`.
  Nykyisin tarkistus on vain palvelukerroksessa.

### 9.2 receipts (uusi)

Käyttötarkoitus: tositteen kuva tai PDF ja sen vähimmäismetatiedot.

| Sarake | Tyyppi | NULL | Kuvaus |
| --- | --- | --- | --- |
| id, organization_id | – | NN | |
| user_id | INT | NN | Omistaja (tallentaja) |
| expense_id | INT | NULL | Kulu, jonka tosite tämä on |
| visit_id | INT | NULL | Tallennusyhteys: käynti, jonka yhteydessä kuitti otettiin |
| driven_trip_id | INT | NULL | Tallennusyhteys: matka |
| storage_key | VARCHAR(200) | NN | S3-avain: `receipts/<organisaatio>/<uuid>` |
| content_type | VARCHAR(50) | NN | 'image/jpeg', 'image/png', 'application/pdf' |
| size_bytes | INT | NN | 1 – 10 485 760 |
| sha256 | BYTEA | NN | 32 tavua, eheyden tarkistus |
| status | VARCHAR(20) | NN | 'pending_upload', 'stored' |
| delete_requested_at | TIMESTAMP | NULL | Poisto aloitettu (kaksivaiheinen) |
| vendor_name | VARCHAR(100) | NULL | Myyjä |
| receipt_date | DATE | NULL | Kuitin päiväys |
| total_amount | DECIMAL(10,2) | NULL | Kuitin loppusumma, > 0 |
| category | VARCHAR(20) | NULL | 'customer', 'company' |
| auditointisarakkeet | – | – | |

Rajoitteet: `uq_receipts_storage_key UNIQUE (storage_key)`, CHECK-rajoitteet
sarakkeille `content_type`, `status`, `category`, `size_bytes`,
`total_amount` ja `octet_length(sha256) = 32`, yhdistelmäviiteavaimet
kuluun, käyntiin ja matkaan, indeksi
`idx_receipts_organization_expense (organization_id, expense_id)`.

Mitä ei tallenneta: alkuperäinen tiedostonimi, kuvan EXIF-tiedot,
tekstintunnistuksen tulos. OCR- tai tekoälyanalyysiä ei ole.

Kaksinkertaisen laskemisen esto (PRIV-DATA-016):

- Raportit summaavat vain sarakkeen `expenses.amount`.
- `receipts.total_amount` on esitäyttö- ja tarkistustieto. Sitä ei
  summata missään.
- Kuitti kuuluu enintään yhteen kuluun. Kululla voi olla useita kuitteja
  (monisivuinen tosite).
- Kulun luonti kuitista kopioi päiväyksen, summan ja luokan esitäytöksi.
  Käyttäjä vahvistaa ne.
- Jos kuitin summa ja kulun summa poikkeavat, käyttöliittymä näyttää
  huomautuksen. Tietoja ei muuteta automaattisesti.

Linkitysten johdonmukaisuus: kun kuitti linkitetään kuluun, kulun tyhjät
`visit_id` ja `driven_trip_id` täytetään kuitin arvoista. Ristiriitainen
linkitys hylätään koodilla 409.

Tiedoston elinkaari ja poistaminen ovat dokumentissa 15 luku 5 ja
S3-rakenne dokumentissa 17 luku 5.

Metatietojen poisto ja peittäminen:

- Sovellus koodaa kuvan uudelleen ennen lähetystä, jolloin EXIF-tiedot
  (myös kuvan sijaintitiedot) poistuvat. Palvelin hylkää JPEG-tiedoston,
  jossa on EXIF-lohko.
- Käyttäjä voi rajata ja peittää kuvan osia ennen tallennusta. Alkuperäinen
  kuva ei tällöin lähde laitteesta.
- Jälkikäteinen peittäminen luo uuden kuittirivin ja tiedoston.
  Alkuperäisen kohtalo (poisto tai rajoitettu säilytys) riippuu
  säilytysvelvoitteesta ja on avoin päätös (OD-L-06).
- PDF-tiedoston metatietoja ei voi luotettavasti poistaa ilman uutta
  riippuvuutta (OD-A-11).

## 10. Asetukset

### 10.1 organization_settings (uusi)

Yksi rivi organisaatiota kohden. Luodaan organisaation luonnin yhteydessä.

| Sarake | Tyyppi | NULL | Oletus | Kuvaus |
| --- | --- | --- | --- | --- |
| organization_id | INT | NN | – | UNIQUE, viiteavain |
| default_service_id | INT | NULL | – | Organisaation oletuspalvelu uudelle käynnille, kun asiakkaalla ei ole omaa. Yhdistelmäviiteavain `services`-tauluun. |
| auto_complete_delay_hours | SMALLINT | NULL | 24 | 1–168. NULL = pois käytöstä |
| record_trip_by_default | BOOLEAN | NN | true | "Kirjaa matka" valittuna oletuksena |
| operational_retention_months | SMALLINT | NULL | NULL | Rekisterinpitäjän asettama säilytysaika. NULL = ei automaattista poistoa (OD-L-04). |
| note_history_retention_months | SMALLINT | NULL | NULL | Muistiinpanohistorian säilytysaika |
| updated_at, updated_by_user_id | – | – | – | |

Rajoitteet: `chk_organization_settings_delay CHECK (auto_complete_delay_hours BETWEEN 1 AND 168)`,
`chk_organization_settings_retention CHECK (operational_retention_months > 0)`,
`chk_organization_settings_history CHECK (note_history_retention_months > 0)`.

Toimiala on jo sarakkeessa `organizations.industry`. Kotiosoitetta,
GPS-tarkkuusasetuksia tai mittausvälejä ei ole.

### 10.2 user_settings (uusi)

Yksi rivi käyttäjää kohden. Ei organisaatiokohtainen.

| Sarake | Tyyppi | NULL | Oletus | Kuvaus |
| --- | --- | --- | --- | --- |
| user_id | INT | NN | – | UNIQUE, viiteavain `users(id)` |
| text_size | VARCHAR(10) | NN | 'normal' | 'normal', 'large' |
| updated_at | TIMESTAMP | NN | UTC nyt | |

Ilmoitusasetuksia ei ole versiossa 1.0, koska ainoa ilmoituskanava on
sovelluksen oma näkymä. Sarakkeet lisätään, kun ulkoinen kanava otetaan
käyttöön (dokumentti 17 luku 9).

Raportointiasetukset (`carelog/reporting/preferences.py`) ovat nykyisin
vain muistissa. Niiden pysyvä tallennus kuuluu raportoinnin omaan
vaiheeseen. Ne eivät sisällä henkilötietoja.

## 11. Hallinnolliset tietosuojataulut

### 11.1 privacy_events (uusi)

Käyttötarkoitus: lisäysten varassa kasvava loki tietosuojan kannalta
merkittävistä hallinnollisista toimista. Näyttö osoitusvelvollisuutta
varten ja lähtötieto poistojen uudelleenajoon palautuksen jälkeen.

| Sarake | Tyyppi | NULL | Kuvaus |
| --- | --- | --- | --- |
| id | BIGINT identity | NN | PK |
| organization_id | INT | NN | **Ei viiteavainta**: rivi säilyy organisaation poiston jälkeen |
| event_type | VARCHAR(40) | NN | Ks. alla |
| subject_kind | VARCHAR(20) | NN | 'client', 'user', 'organization', 'receipt', 'system' |
| subject_id | INT | NULL | Kohteen sisäinen tunniste. Ei viiteavainta. |
| actor_kind | VARCHAR(20) | NN | 'member', 'operator', 'system' |
| actor_user_id | INT | NULL | Ei viiteavainta |
| detail_code | VARCHAR(40) | NULL | Rakenteinen lisätieto, esim. poiston laajuus |
| affected_count | INT | NULL | Käsiteltyjen rivien määrä |
| occurred_at | TIMESTAMP | NN | UTC nyt |

Tapahtumatyypit: `client_exported`, `client_restricted`,
`client_restriction_lifted`, `client_erased`, `user_exported`,
`user_erased`, `organization_exported`, `report_exported`,
`receipt_deleted`, `retention_purge`, `offboarding_started`,
`organization_deleted`, `restore_replay`, `settings_changed`,
`legacy_data_removed`.

Taulussa ei ole vapaata tekstiä, nimiä, aliaksia tai pyytäjän tietoja.
Sovellusroolilla on vain SELECT ja INSERT. Jokainen tapahtuma kirjoitetaan
myös tietokannan ulkopuoliseen poistokirjanpitoon (dokumentti 15 luku 7).

### 11.2 organization_offboarding (uusi)

Käyttötarkoitus: organisaation palvelusuhteen päättämisen tila.

| Sarake | Tyyppi | NULL | Kuvaus |
| --- | --- | --- | --- |
| id | INT identity | NN | PK |
| organization_id | INT | NN | UNIQUE. Ei viiteavainta. |
| state | VARCHAR(20) | NN | 'requested', 'access_ended', 'exported', 'deleting', 'deleted', 'cancelled' |
| legal_hold | BOOLEAN | NN | Oletus false. Tosi estää poistovaiheen. |
| requested_at, access_ended_at, export_completed_at, deletion_started_at, deletion_completed_at | TIMESTAMP | NULL | Vaiheiden ajat |

Sovellusroolilla ei ole oikeuksia tähän tauluun. Vain ylläpidon rooli
käsittelee sitä (dokumentti 13 luku 5).

## 12. Käyttäjät ja organisaatiot – integraatiot

Tunnistautumiskerrosta ei muuteta. Uusi tietomalli tarvitsee siltä:

| Tarve | Nykyinen rakenne | Muutos |
| --- | --- | --- |
| Organisaation rajaus | `OrganizationAccess`, `authorize_read`, `authorize_write` | Ei muutosta. Uudet palvelut käyttävät samoja. |
| Omistajuus | `get_owner_filter`, `resolve_owner_id` | Ei muutosta. Käytetään matkoissa, mittauksissa ja kuiteissa. |
| Roolit | admin, worker (`organization_memberships.role`) | Ei uusia rooleja. Tietosuojatoiminnot vaativat roolin admin. |
| Jäsenyysviittaus | `(organization_id, user_id)` | Uudet taulut viittaavat samaan avaimeen |
| Organisaation luonti | `services/organizations.create_organization` | Lisätään asetusrivin luonti samaan transaktioon (Security-agentin katselmoitava) |
| Tietokantaroolit | `postgres_permissions.py` | Uudet taulut lisätään sovellusroolille. Uudet kyvykkyydet `privacy_erasure`, `scheduled_maintenance` ja `offboarding` (05 luku 9.2). |
| Käyttäjätilin poisto | Vain deaktivointi | Avoin (OD-A-10) |

Oikeudet uusiin resursseihin:

| Resurssi | Lukeminen | Muokkaus |
| --- | --- | --- |
| Asiakkaat, palvelut, asiakashinnat | Kaikki jäsenet | Admin |
| Paikat, reittipohjat | Kaikki jäsenet | Luoja tai admin |
| GPS-mittaukset | Omistaja, admin | Omistaja |
| Toteutuneet matkat | Omistaja, admin | Omistaja, admin |
| Kuitit | Omistaja, admin | Omistaja, admin |
| Organisaation asetukset | Kaikki jäsenet | Admin |
| Käyttäjän asetukset | Käyttäjä itse | Käyttäjä itse |
| Tietosuojatoiminnot ja -tapahtumat | Admin | Admin |

Toisen työntekijän yksityinen tietue näyttää puuttuvalta (404), kuten
nykyisin.

## 13. Organisaatiokohtainen eristys

1. Jokaisella liiketoimintarivillä on `organization_id NOT NULL`.
2. Jokainen viittaus on yhdistelmäviiteavain, joten tietokanta itse
   kieltäytyy viittauksesta toisen organisaation riviin.
3. Jokainen repositorykysely suodattaa sarakkeella `organization_id`,
   jonka arvo tulee autorisoidusta toimijasta, ei pyynnöstä.
4. S3-avaimet alkavat organisaation tunnisteella. Allekirjoitettu osoite
   luodaan vasta, kun tietokantarivi on haettu organisaatiosuodatuksella.
5. Vienti- ja poistotoiminnot käyvät taulut läpi sarakkeen
   `organization_id` mukaan. Organisaation poisto ei koske riveihin,
   joiden arvo on eri (dokumentti 13 luku 5).
6. Poikkeukset: `user_settings` (käyttäjäkohtainen) sekä `privacy_events`
   ja `organization_offboarding` (ei viiteavainta, suodatus silti aina
   organisaation mukaan).

## 14. Serverless ja Aurora DSQL

PostgreSQL 16 on ensisijainen toteutus. DSQL-yhteensopivuutta ei oleteta.
Tarkistettu 9.12.2026 AWS:n dokumentaatiosta, ellei toisin mainita.

| Rakenne tässä mallissa | DSQL-tila | Vaihtoehto |
| --- | --- | --- |
| Yhdistelmäviiteavaimet | Viiteavaimet tuettu elokuusta 2026. Tarkistus commit-hetkellä. Yhdistelmäavaimet testattava. | Palvelukerroksen tarkistus |
| Triggerit (`updated_at`, `created_by`, muistiinpanohistoria) | Ei tuettu | Logiikka repositoryihin ja palveluihin |
| CHECK-rajoitteet CREATE TABLE -lauseessa | Vahvistamatta tällä tarkistuksella. Aiempi arvio (23.11.2026) pitää tuettuna. | Palvelukerroksen validointi on jo olemassa |
| UNIQUE-indeksit | `CREATE UNIQUE INDEX ASYNC` | – |
| Osittaiset indeksit | Vahvistamatta | Malli ei käytä niitä |
| Generoidut sarakkeet | Vahvistamatta | Malli ei lisää niitä (vertailuarvot lasketaan sovelluksessa) |
| `UUID`-tyyppi | Tuettu tietotyyppinä (testattava) | `VARCHAR(36)` |
| `BYTEA` | Käytössä jo tunnistautumistauluissa | – |
| Sarakekohtaiset oikeudet (`distance_measurements`) | Vahvistamatta | Erillinen repositoryfunktio ja taulutason UPDATE |
| Identity-sarakkeet `INT` | DSQL vaatii `BIGINT` ja `CACHE` (aiempi arvio) | DSQL-migraatiosarja luo kaikki tunnisteet `BIGINT`-tyyppisinä |
| Transaktion 3 000 rivin raja | Vahvistettu | Poistot ja viennit erissä (15 luku 4) |
| `C`-lajittelu | Vahvistettu | Kutsumanimi lajitellaan sovelluksessa, koska se on salattu. |

Huomio ristiriidasta nykyisissä lähteissä: `v022_organizations.py`:n
kommentti sanoo, ettei DSQL valvo viiteavaimia, kun taas
`docs/aurora_dsql_compatibility.md` ja AWS:n elokuun 2026 tiedote sanovat
niiden olevan tuettuja. Kommentti on vanhentunut (OD-A-16).

Serverless-vaikutukset: ei pitkiä transaktioita, ei istuntotilaa, yhteys
avataan pyyntöä kohden (nykyinen malli). Ajastetut tehtävät ovat erillisiä
funktioita (dokumentti 17 luku 7).

## 15. Synteettiset esimerkkitietueet

Kaikki arvot ovat keksittyjä.

`clients`

| id | organization_id | kutsumanimi (avattuna) | customer_profile | default_service_id | default_route_template_id | archived_at |
| --- | --- | --- | --- | --- | --- | --- |
| 41 | 7 | Asiakas A | asiakas a | 3 | 90 | NULL |
| 42 | 7 | Tiistaiasiakas | tiistaiasiakas | NULL | 91 | NULL |

`places`

| id | organization_id | name | name_key | client_id |
| --- | --- | --- | --- | --- |
| 12 | 7 | Lähikauppa | lähikauppa | 41 |
| 13 | 7 | Toimisto | toimisto | NULL |

`route_templates`

| id | client_id | name | distance_km | distance_source | distance_measurement_id |
| --- | --- | --- | --- | --- | --- |
| 90 | 41 | Kotikäynti | 10.60 | manual | NULL |
| 92 | 41 | Kauppareissu | 11.80 | gps | 501 |
| 93 | NULL | Toimistokäynti | NULL | NULL | NULL |

`route_template_stops` (reitti 92)

| position | stop_kind | client_id | place_id |
| --- | --- | --- | --- |
| 1 | home | NULL | NULL |
| 2 | client | 41 | NULL |
| 3 | place | NULL | 12 |
| 4 | client | 41 | NULL |
| 5 | home | NULL | NULL |

`distance_measurements`

| id | user_id | client_measurement_id | distance_m | corrected_distance_m | started_at | ended_at | quality | status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 501 | 5 | 3f1c0c1e-7a2b-4d55-9c1e-0a6f2b7d9e10 | 11804 | NULL | 2027-01-12 08:02 | 2027-01-12 10:41 | good | recorded |
| 502 | 5 | 8a44b6d2-1e0f-4c3a-b7a9-5d2e6f1c0b22 | 9350 | 10600 | 2027-01-14 12:10 | 2027-01-14 13:05 | incomplete | recorded |

`driven_trips`

| id | visit_id | trip_date | purpose | route_template_id | distance_km | distance_source | source_distance_km | distance_measurement_id |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 700 | 3301 | 2027-01-12 | NULL | 92 | 11.80 | gps | 11.80 | 501 |
| 701 | 3302 | 2027-01-13 | NULL | 90 | 10.60 | template | 10.60 | NULL |
| 702 | 3303 | 2027-01-14 | NULL | 90 | 10.60 | gps | 9.35 | 502 |
| 703 | NULL | 2027-01-15 | supplies | NULL | 24.00 | manual | NULL | NULL |

Rivi 702 on käyttäjän korjaama: mitattu 9,35 km, vahvistettu 10,60 km.

`receipts`

| id | expense_id | visit_id | storage_key | content_type | status | vendor_name | receipt_date | total_amount |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 88 | 150 | 3301 | receipts/7/0d9f6c1a-5b2e-4f7a-8c3d-2e1b0a9f8d7c | image/jpeg | stored | Esimerkkikauppa | 2027-01-12 | 23.40 |

`privacy_events`

| id | organization_id | event_type | subject_kind | subject_id | actor_kind | detail_code | affected_count |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 9 | 7 | client_exported | client | 41 | member | json | 57 |
| 10 | 7 | client_erased | client | 42 | member | full | 31 |
