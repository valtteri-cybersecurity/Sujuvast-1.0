# 08 – Migraatio- ja siirtymäsuunnitelma

> **Päivitetty, revisio 2 (10.12.2026):** nykyinen henkilöasiakasrakenne
> säilyy Nimimallina ja Alias-malli rakennetaan rinnalle. Muutokset:
> `20-revision-2-profile-architecture.md`. Ristiriidassa dokumentti 20 on
> voimassa.

Laadittu 10.12.2026. Etenemisjärjestys nykyisestä tietomallista
(dokumentti 01) tavoitemalliin (dokumentti 03). Tämä dokumentti ei sisällä
suoritettavia migraatioita. Julkaistuja migraatioita v001–v022 ei muuteta.

## 1. Periaatteet

1. **Vain lisääviä muutoksia.** Uudet rakenteet lisätään nykyisten
   rinnalle. Sarakkeita ja tauluja ei poisteta. Nykyinen rakenne on
   Nimimalli.
2. **Sisäiset tunnisteet eivät muutu.** `clients.id`, `visits.id`,
   `services.id` ja `expenses.id` säilyvät. Yhtään riviä ei luoda
   uudelleen uudella tunnisteella.
3. **Epäonnistu suljettuna.** Migraatio pysähtyy ennen muutoksia, jos
   lähtötila ei vastaa odotettua.
4. **Vanhoja rivejä ei muunneta.** Olemassa olevat asiakkaat ovat
   Nimimallin asiakkaita. Aliasta ei johdeta nimestä.
5. Jokainen migraatio lisää vastaavat odotukset tiedostoon
   `postgres_migrate.py` ja oikeudet tiedostoon `postgres_permissions.py`
   samassa commitissa.

## 2. Numerointi

Migraatioilla on symboliset tunnisteet. Todelliset numerot annetaan
suoritusjärjestyksessä (dokumentti 20 luku 26), kun SEC-V1-04:n tila on
selvitetty (OD-A-01).

| Tunniste | Alustava numero ja tiedostonimi | Luonne |
| --- | --- | --- |
| PM-01 | Profiilisarakkeet (PROFILE-1 määrittelee nimen) | Lisäävä |
| PM-02 | `service_lifecycle` (numero suoritusjärjestyksessä) | Lisäävä |
| PM-03 | `places_and_route_templates` (numero suoritusjärjestyksessä) | Lisäävä |
| PM-04 | `driven_trips` (numero suoritusjärjestyksessä) | Lisäävä |
| PM-05 | `receipts` (numero suoritusjärjestyksessä) | Lisäävä |
| PM-06 | `settings_and_auto_completion` (numero suoritusjärjestyksessä) | Lisäävä |
| PM-07 | `privacy_administration` (numero suoritusjärjestyksessä) | Lisäävä |

Migraatioita ei numeroida uudelleen sen jälkeen, kun ne on yhdistetty
`development`-haaraan.

## 3. Migraatioiden sisältö

### PM-01 – profiilisarakkeet (omistaja PROFILE-1)

- `clients.first_name` ja `clients.last_name`: `DROP NOT NULL`, jotta
  Alias-asiakas voidaan tallentaa ilman nimeä.
- Profiilitunniste ja kutsumanimen salatut sarakkeet: PROFILE-1 ja
  SEC-V1-05 määrittelevät (OD-A-20, OD-A-21). Selväkielistä
  alias-saraketta ei lisätä.
- Profiilikohtaiset ehdot (dokumentti 20 luku 5.3).
- Rajoitussarakkeet `restricted_at`, `restriction_reason`,
  `restriction_review_date` kuuluvat vaiheeseen PRIV-03.
- `default_service_id`: lisätään vaiheessa PRIV-04.

### PM-02 – palvelujen elinkaari

- `services`: lisätään `default_duration_minutes INT NULL`,
  `archived_at TIMESTAMP NULL`, `chk_services_default_duration`.
- Luodaan `client_services` (03 luku 5.2).
- Oikeudet: `client_services` SELECT, INSERT, UPDATE, DELETE.

### PM-03 – paikat, mittaukset ja reittipohjat

Järjestys migraation sisällä:

1. `places`
2. `distance_measurements`
3. `route_templates` (viittaa mittaukseen ja asiakkaaseen)
4. `route_template_stops`
5. `clients.default_route_template_id INT NULL` ja `fk_clients_default_route`
6. `visits.planned_route_template_id INT NULL` ja `fk_visits_planned_route`

Oikeudet: `places`, `route_templates` SELECT, INSERT, UPDATE;
`route_template_stops` SELECT, INSERT, DELETE; `distance_measurements`
SELECT, INSERT sekä UPDATE sarakkeisiin `corrected_distance_m`,
`corrected_at`, `status`.

### PM-04 – toteutuneet matkat

- Luodaan `driven_trips` ja `driven_trip_stops` (03 luku 8).
- `expenses`: lisätään `driven_trip_id INT NULL`,
  `uq_expenses_organization_id`, `fk_expenses_organization_driven_trip`,
  `chk_expenses_category`. Viimeksi mainittu tarkistaa olemassa olevat
  rivit: jos jokin rivi rikkoo sitä, migraatio pysähtyy ja ilmoittaa
  rivimäärän.
- Oikeudet: `driven_trips` SELECT, INSERT, UPDATE, DELETE;
  `driven_trip_stops` SELECT, INSERT, DELETE.

### PM-05 – kuitit

- Luodaan `receipts` (03 luku 9.2).
- Oikeudet: SELECT, INSERT, UPDATE, DELETE.

### PM-06 – asetukset ja automaattinen kuittaus

- Luodaan `organization_settings` ja `user_settings`.
- Jokaiselle olemassa olevalle organisaatiolle lisätään asetusrivi
  oletusarvoilla (`INSERT ... SELECT id FROM organizations`). Tämä on
  ainoa lisäävän vaiheen DML ja koskee vain uutta taulua.
- `visits`: lisätään `completion_source VARCHAR(10) NULL`,
  `auto_completion_acknowledged_at TIMESTAMP NULL` ja niiden
  CHECK-rajoitteet.
- Oikeudet: `organization_settings` SELECT, UPDATE; `user_settings`
  SELECT, INSERT, UPDATE.

Revisio 2: PM-06 sisältää myös `clients`-taulun rajoitussarakkeet
`restricted_at`, `restriction_reason` ja `restriction_review_date`
rajoitteineen (PRIV-03).

### PM-07 – tietosuojan hallinta

- Luodaan `privacy_events` ja `organization_offboarding` (03 luku 11).
- Oikeudet: sovellusrooli `privacy_events` SELECT, INSERT;
  `organization_offboarding` ei oikeuksia.
- Uudet kyvykkyydet rakenteeseen `RUNTIME_CAPABILITIES`:
  `privacy_erasure`, `scheduled_maintenance`, `offboarding`
  (05 luku 9.2). Security-agentin katselmointi vaaditaan.

### Poistetut vaiheet

Aiemmat vaiheet PM-08 (vanhan datan muunnos), PM-09 (aliaksen pakotus) ja
PM-10 (vanhojen rakenteiden poisto) on poistettu suunnitelmasta revisiossa
2. Vanhoja rivejä ei muunneta eikä mitään poisteta.

## 4. Lähtötilanne A: vain kehitys- ja testidataa

Oletus: tuotantoa ei ole. Tuotanto aloitetaan tyhjällä tietokannalla.

| Vaihe | Toimenpide |
| --- | --- |
| A1 | Kehitystietokannat hävitetään ja luodaan uudelleen. Vanhaa kehitysdataa ei muunneta. Tämä on käyttäjän suoritettava toimenpide (tietokantakomennot ajaa käyttäjä itse). |
| A2 | Migraatiot v001–v022 ja suunnitelman lisäävät migraatiot ajetaan tyhjään tietokantaan |
| A3 | Alias-profiilin tuotantotietokantaan ei tallenneta nimiä eikä osoitteita |
| A4 | Aurora DSQL: laaditaan erillinen migraatiosarja (`docs/aurora_dsql_compatibility.md`). Se sisältää myös Nimimallin rakenteet. |

Testit: jokainen testi saa tietokantansa mallista, joka on migroitu
kaikilla migraatioilla.

Lähtötilanne A on suositus. Se on vahvistettava (OD-A-19): kukaan ei ole
tässä vaiheessa tarkistanut, onko jossakin tietokannassa oikeita tietoja.

## 5. Koodin ja migraatioiden yhdistämisjärjestys

Jokaisen askeleen jälkeen koko testisarjan on mentävä läpi.

```mermaid
flowchart TB
    M0[PM-06: PRIV-03] --> M1[PM-02: PRIV-04]
    M1 --> M2[PM-01: PROFILE-1]
    M2 --> M7[PM-07: PRIV-10]
    M2 --> M3[PM-03, PM-04: PRIV-06]
    M3 --> M5[PM-05: PRIV-07]
```

| Askel | Sisältö | Yhteensopivuus askeleen jälkeen |
| --- | --- | --- |
| 1 | Lisäävät migraatiot | Nykyinen backend toimii: se ei tunne uusia rakenteita |
| 2 | PROFILE-1: profiiliadapterit | Nimimallin rivit käyttäytyvät kuten ennen. Alias-rivit näkyvät vain adapterin kautta. |
| 3 | Uudet reitit (`/places`, `/route-templates`, `/driven-trips`) | Nykyiset `/trips`-reitit säilyvät |
| 4 | Frontend valitsee näkymän profiilin mukaan | Molemmat polut käytössä |

Regressioiden esto: nykyisten Nimimallin testien on mentävä läpi
muuttamattomina väittäminään koko siirtymän ajan.

## 6. Olemassa oleva data

Olemassa olevat asiakas-, matka- ja palvelurivit säilyvät sellaisinaan ja
saavat profiilin `name` (OD-A-25). Muunnosta, aliasten määritystä tai
nimiluetteloita ei tarvita. Jos tietokannassa on oikeita henkilötietoja
(OD-A-19), niihin sovelletaan Nimimallin käyttöönoton ehtoja (dokumentti
20 luku 5.2). Versio 1.0 on tuotannossa vain Alias-profiili, joten oikeat
nimirivit eivät kuulu sen tuotantotietokantaan.

## 7. Salatut kentät, AAD-profiilit ja avainrekisteri

- Yhtäkään liiketoimintakenttää ei ole nykyisin salattu (dokumentti 01
  luku 7), joten purettavaa tai uudelleensalattavaa dataa ei ole.
- AAD-profiilit `CLIENT_*`, `SAVED_TRIP_*` ja `TRIP_LEG_*` säilyvät
  hyväksyttyinä. Niitä tarvitaan Nimimallin salaamiseen.
- Kutsumanimelle ja muille uusille kentille uudet tunnisteet varaa
  SEC-V1-05.
- Käytettyjä tunnisteita ei anneta uusille kentille.

## 8. Tarkistus ennen Alias-tuotantoa

1. Alias-rivin nimi-, yhteystieto- ja osoitesarakkeet ovat NULL.
2. Alias-vastauksissa, raporteissa ja viennissä ei ole kyseisiä kenttiä.
3. Nimimallin asiakkaan luonti on estetty tuotannossa (PRIV-PROF-008).
4. Koko backend-testisarja ja frontendin testit menevät läpi.

## 9. Varmuuskopiot ja palautus

| Tilanne | Vaikutus |
| --- | --- |
| Palautus ennen lisääviä migraatioita otetusta varmuuskopiosta | Migraatioajuri ajaa puuttuvat migraatiot uudelleen |
| Kaikissa palautuksissa | Poistokirjanpidon uudelleenajo (dokumentti 15 luku 7) ennen kuin sovellus avataan käyttäjille |

## 10. Siirtymän dokumentointi

Jokaisesta tuotantoon ajetusta migraatiosta säilytetään ajankohta, ajaja
(rooli) ja mahdollinen virhe. Tiedot eivät sisällä nimiä eivätkä
kutsumanimiä. Ne ovat osa dokumentin 19 teknistä näyttöä.
