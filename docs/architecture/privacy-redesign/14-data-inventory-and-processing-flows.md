# 14 – Tietoinventaario ja käsittelyn tietovirrat

> **Päivitetty, revisio 2 (10.12.2026):** nykyinen henkilöasiakasrakenne
> säilyy Nimimallina ja Alias-malli rakennetaan rinnalle. Muutokset:
> `20-revision-2-profile-architecture.md`. Ristiriidassa dokumentti 20 on
> voimassa.

Laadittu 10.12.2026. Tavoitetietomallin (dokumentti 03) tietoryhmät,
käyttötarkoitukset ja tietovirrat. Tämä on lähtötieto käsittelytoimien
selosteelle, tietosuojaselosteelle ja käsittelysopimuksen liitteelle
(dokumentti 19). Käsittelyperusteet ovat ehdotuksia, eivät päätöksiä
(OD-L-02).

## 1. Rekisteröityjen ryhmät

| Ryhmä | Kuvaus | Tunnistettavuus järjestelmässä |
| --- | --- | --- |
| Yrittäjän asiakkaat | Henkilöt, joille yrittäjä tekee työtä | Sisäinen tunniste ja yrittäjän valitsema alias. Yrittäjä tietää, ketä alias tarkoittaa; ylläpitäjä ja AWS eivät. |
| Käyttäjät | Yrittäjä itse ja hänen työntekijänsä | Sähköpostiosoite ja näyttönimi |
| Sivulliset | Henkilöt, joiden tietoja voi näkyä kuiteissa tai päätyä vapaaseen tekstiin (esimerkiksi kassahenkilön nimi kuitissa) | Satunnainen |

## 2. Tietojen luokittelu

| Luokka | Merkitys |
| --- | --- |
| H1 | Suora tunnistetieto (sähköposti, näyttönimi) |
| H2 | Epäsuora henkilötieto: liittyy aliakseen tai käyttäjään (käynnit, matkat, kulut) |
| H3 | Vapaa teksti tai tiedosto, johon voi päätyä mitä tahansa henkilötietoja, myös arkaluonteisia |
| T | Tunnistautumis- ja turvallisuustieto |
| E | Ei henkilötietoa sellaisenaan (palveluluettelo, asetukset) |

## 3. Tietoryhmät

Sarake "Peruste-ehdotus" on suunnitelman ehdotus rekisterinpitäjälle.
Sarake "Säilytys" kertoo määräytymisperiaatteen; ajat ovat avoimia
(OD-L-04, dokumentti 15).

| # | Tietoryhmä | Taulut | Käyttötarkoitus | Välttämättömyys | Peruste-ehdotus | Rekisteröidyt | Luokka |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Asiakkaat | `clients`, `client_services` | Asiakkuuksien erottaminen toisistaan, oletuspalvelu ja -hinta | Alias on vähin tieto, jolla työ voidaan kohdistaa | Sopimus (6(1)(b)) tai oikeutettu etu (6(1)(f)) | Asiakkaat | H2, alias H3 |
| 2 | Käynnit | `visits` | Työn suunnittelu, työajan ja laskennallisen tulon kirjaus | Päivä, kesto, palvelu ja hinta ovat laskutuksen ja kirjanpidon perusta | Sopimus; lakisääteinen velvoite kirjanpitoaineiston osalta (6(1)(c)) | Asiakkaat, käyttäjät | H2, kuvaus H3 |
| 3 | Muistiinpanot | `visit_notes`, `visit_note_history` | Työhön liittyvä muistiinpano käynnistä | Ei välttämätön kaikille. Rajattu ja ohjeistettu. | Oikeutettu etu. Jos sisältää terveystietoja, tarvitaan 9 artiklan peruste (OD-L-03). | Asiakkaat | H3 |
| 4 | Paikat ja reittipohjat | `places`, `route_templates`, `route_template_stops` | Toistuvien matkojen kirjaaminen ilman osoitteita | Nimi ja kokonaispituus riittävät | Oikeutettu etu | Asiakkaat (linkityksen kautta) | H2, nimet H3 |
| 5 | Mittaukset | `distance_measurements` | Ajetun matkan pituuden luotettava mittaus | Kokonaismatka, aika ja laatu. Ei sijainteja. | Oikeutettu etu; lakisääteinen velvoite ajopäiväkirjan osalta | Käyttäjät | H2 |
| 6 | Toteutuneet matkat | `driven_trips`, `driven_trip_stops` | Työmatkojen kilometrit ja ajopäiväkirja | Verotuksen selvitys (OD-L-05) | Lakisääteinen velvoite; oikeutettu etu | Käyttäjät, asiakkaat | H2 |
| 7 | Kulut | `expenses` | Kulujen kirjaus ja raportointi | Kirjanpito | Lakisääteinen velvoite | Käyttäjät, asiakkaat (linkityksen kautta) | H2, kuvaus H3 |
| 8 | Kuitit | `receipts`, tallennuksen objektit | Kulun tosite | Kirjanpito | Lakisääteinen velvoite | Käyttäjät, sivulliset | H3 |
| 9 | Palvelut ja asetukset | `services`, `organization_settings`, `user_settings` | Palveluluettelo ja sovelluksen toiminta | – | Sopimus (palvelun käyttö) | – | E |
| 10 | Käyttäjätilit ja jäsenyydet | `users`, `organizations`, `organization_memberships` | Tunnistaminen, käyttöoikeudet, omistajuus | Sähköposti ja näyttönimi | Sopimus | Käyttäjät | H1 |
| 11 | Tunnistautuminen | Taulut v017–v021 (dokumentti 01 luku 4) | Kirjautuminen, istunnot, MFA, väärinkäytön esto | Security-arkkitehtuurin määrittelemä | Sopimus; oikeutettu etu (turvallisuus) | Käyttäjät | T |
| 12 | Tietosuojatapahtumat | `privacy_events`, `organization_offboarding`, poistokirjanpito | Osoitusvelvollisuus, poistojen pysyvyys | Tunnisteet ja koodit, ei sisältöä | Lakisääteinen velvoite (5(2)) | Käyttäjät (tekijänä) | H2 |
| 13 | Lokit | Sovelluksen ja infrastruktuurin lokit | Vianetsintä ja turvallisuus | Ei asiakastietoja | Oikeutettu etu | Käyttäjät | T |
| 14 | Varmuuskopiot | Tietokannan ja tallennuksen varmistukset | Palautettavuus | Rajattu aika | Sama kuin varmistetulla tiedolla | Kaikki | Kaikki |
| 15 | Laitteen paikallinen mittaustila | Mobiilisovelluksen tallennus | Kesken olevan mittauksen kertymä | Ei sijainteja | Sama kuin ryhmällä 5 | Käyttäjät | H2 |
| 16 | Viennit | Käyttäjän lataamat tiedostot | Raportointi, tietojen luovutus rekisteröidylle tai rekisterinpitäjälle | Vain tarvittavat sarakkeet | Sama kuin viedyllä tiedolla | Asiakkaat, käyttäjät | H2 |

Säilytyspaikat, pääsy, vastaanottajat ja säilytys:

| # | Tietoryhmä | Säilytyspaikka | Pääsy (roolit) | Vastaanottajat | Säilytyksen määräytyminen |
| --- | --- | --- | --- | --- | --- |
| 1 | Asiakkaat | Tietokanta | Jäsenet lukevat, admin muokkaa | Ei | Asiakkuuden kesto ja sen jälkeen niin kauan kuin asiakkaaseen liittyvää aineistoa on säilytettävä |
| 2 | Käynnit | Tietokanta | Työntekijä omat, admin kaikki | Ei | Kirjanpidon ja verotuksen tarve |
| 3 | Muistiinpanot | Tietokanta | Kuten käynnit | Ei | Lyhyin: työn tekemisen tarve. Historia erikseen (OD-A-05). |
| 4 | Paikat ja reittipohjat | Tietokanta | Jäsenet lukevat, luoja tai admin muokkaa | Ei | Niin kauan kuin käytössä; arkistoidut poistetaan, kun mikään säilytettävä matka ei viittaa niihin |
| 5 | Mittaukset | Tietokanta | Omistaja, admin | Ei | Liitetyt: kuten matka. Irralliset: lyhyt siivousaika. |
| 6 | Toteutuneet matkat | Tietokanta | Omistaja, admin | Ei | Verotuksen selvityksen säilytystarve |
| 7 | Kulut | Tietokanta | Työntekijä omat, admin kaikki | Ei | Kirjanpitoaineiston säilytysaika |
| 8 | Kuitit | Yksityinen objektitallennus ja tietokanta | Omistaja, admin | Ei | Tositteen säilytysaika |
| 9 | Palvelut ja asetukset | Tietokanta | Jäsenet lukevat, admin muokkaa | Ei | Organisaation elinkaari |
| 10 | Käyttäjätilit | Tietokanta | Käyttäjä itse, organisaation admin (jäsenet) | Ei | Tilin kesto; sen jälkeen OD-A-10 |
| 11 | Tunnistautuminen | Tietokanta | Vain tunnistautumisen roolit | Ei | Security-arkkitehtuurin mukaan |
| 12 | Tietosuojatapahtumat | Tietokanta ja erillinen tallennus | Admin lukee omansa; operaattori | Rekisterinpitäjä näyttönä | Osoitusvelvollisuuden tarve; pidempi kuin varmuuskopioiden säilytys |
| 13 | Lokit | Lokipalvelu | Ylläpitäjä | Ei | Lyhyt, asetettu säilytysaika |
| 14 | Varmuuskopiot | Varmistuspalvelu | Ylläpitäjä (palautus) | Ei | Kiinteä, lyhyt säilytysaika |
| 15 | Paikallinen mittaustila | Käyttäjän laite | Käyttäjä | Ei | Kunnes mittaus on lähetetty tai hylätty |
| 16 | Viennit | Käyttäjän laite | Lataaja | Käyttäjän valitsemat (kirjanpitäjä, rekisteröity) | Rekisterinpitäjän vastuulla latauksen jälkeen |

Kaikissa ryhmissä käsittelijänä on Sujuvastin ylläpitäjä ja
alikäsittelijänä AWS (dokumentti 17), lukuun ottamatta ryhmiä 15 ja 16,
jotka ovat käyttäjän laitteessa.

Tiedot, joita ei käsitellä: asiakkaan nimi, osoite, puhelin, sähköposti,
henkilötunnus, syntymäaika, terveystiedot (kenttinä), sijainnit,
laitteen tunnisteet, käyttäjän kotiosoite, maksutiedot.

## 4. Tietovirrat

### 4.1 Yleiskuva

```mermaid
flowchart LR
    subgraph Laite[Käyttäjän laite]
        UI[Sujuvast-sovellus]
        GPS[Sijaintilähde]
        LS[Paikallinen mittaustila]
    end
    subgraph AWS[AWS, yksi EU-alue]
        API[API, laskenta]
        DB[(Tietokanta)]
        S3[(Kuittitallennus)]
        LED[(Poistokirjanpito)]
        LOG[Lokit]
        BK[(Varmuuskopiot)]
        JOB[Ajastetut tehtävät]
    end
    GPS -- sijainnit, vain muistissa --> UI
    UI -- kertymä metreinä --> LS
    UI -- alias, käynnit, kokonaismatka, kulut --> API
    UI -- kuittitiedosto ilman metatietoja --> S3
    API --> DB
    API -- allekirjoitettu osoite --> UI
    API -- tapahtumat --> LED
    API -- poikkeusluokat --> LOG
    DB --> BK
    JOB --> DB
    JOB --> S3
    API -- raportti, vienti --> UI
```

Sijainnit eivät ylitä laitteen rajaa. Ulkoisia palveluja ei ole.

### 4.2 Asiakkaan tiedot

```mermaid
sequenceDiagram
    participant Y as Yrittäjä
    participant S as Sovellus
    participant A as API
    participant D as Tietokanta
    Y->>S: Kirjoittaa aliaksen
    S->>A: POST /clients {alias}
    A->>A: Validoi ja salaa kutsumanimen
    A->>D: INSERT clients, Kotikäynti-reitti
    D-->>A: id
    A-->>S: 201 {id}
    Note over Y,D: Oikea nimi ei missään vaiheessa siirry sovellukseen
    Y->>S: Kirjaa käynnin
    S->>A: POST /visits/completed {client_id, ...}
    A->>D: INSERT visits (viittaus tunnisteella)
    Y->>S: Avaa raportin
    S->>A: GET /reports/clients
    A->>D: SELECT ... c.alias
    A-->>S: Rivit aliaksella
```

### 4.3 Mittaus ja matka

```mermaid
sequenceDiagram
    participant K as Käyttäjä
    participant S as Sovellus
    participant L as Paikallinen tila
    participant A as API
    participant D as Tietokanta
    K->>S: Aloita mittaus
    S->>L: tunniste, aloitusaika, tila
    loop Ajon aikana
        S->>S: Uusi sijainti, lisäys kertymään (muisti)
        S->>L: kertymä metreinä
    end
    K->>S: Lopeta ja tallenna
    S->>A: POST /distance-measurements {tunniste, distance_m, ajat, laatu}
    A->>D: INSERT distance_measurements
    A-->>S: 201 {id}
    S->>L: Tyhjennä
    K->>S: Vahvistaa käynnin ja kilometrit
    S->>A: PUT /visits/{id}/trip {source: gps, measurement_id}
    A->>D: INSERT driven_trips, pysähdykset, UPDATE visits.distance_km
```

### 4.4 Kuitti

```mermaid
sequenceDiagram
    participant K as Käyttäjä
    participant S as Sovellus
    participant A as API
    participant O as Kuittitallennus
    participant D as Tietokanta
    K->>S: Kuvaa kuitin, rajaa ja peittää
    S->>S: Koodaa kuvan uudelleen (metatiedot pois), laskee tiivisteen
    S->>A: POST /receipts {tyyppi, koko, tiiviste}
    A->>D: INSERT receipts (pending_upload)
    A-->>S: Allekirjoitettu latausosoite
    S->>O: PUT tiedosto
    S->>A: POST /receipts/{id}/complete
    A->>O: Tarkista koko, tiiviste, sisältö
    A->>D: UPDATE receipts (stored)
    K->>S: Luo kulun kuitista
    S->>A: POST /expenses {amount, receipt_ids}
    A->>D: INSERT expenses, UPDATE receipts.expense_id
```

### 4.5 Vienti ja poisto

```mermaid
sequenceDiagram
    participant R as Rekisteröity
    participant Y as Yrittäjä (rekisterinpitäjä)
    participant S as Sovellus
    participant A as API
    participant D as Tietokanta
    participant O as Kuittitallennus
    participant L as Poistokirjanpito
    R->>Y: Pyyntö (järjestelmän ulkopuolella)
    Y->>Y: Varmistaa henkilöllisyyden ja tunnistaa aliaksen
    Y->>S: Tiedot ja tietosuoja → asiakas → Vie
    S->>A: GET /privacy/clients/{id}/export
    A->>D: SELECT tunnisteella
    A->>L: Tapahtuma client_exported
    A-->>S: Tiedosto
    Y->>R: Toimittaa tiedot
    Y->>S: Poista (vahvistaa aliaksella)
    S->>A: POST /privacy/clients/{id}/erase
    A->>L: Tapahtuma client_erased (ensin)
    A->>O: Poista kuittien kaikki versiot
    A->>D: DELETE riippuvuusjärjestyksessä
    A-->>S: Poistetut ja säilytetyt rivimäärät
```

## 5. Henkilötietojen elinkaari

```mermaid
stateDiagram-v2
    [*] --> Aktiivinen: luonti
    Aktiivinen --> Arkistoitu: arkistointi
    Arkistoitu --> Aktiivinen: palautus
    Aktiivinen --> Rajoitettu: rajoituspyyntö
    Arkistoitu --> Rajoitettu: rajoituspyyntö
    Rajoitettu --> Aktiivinen: rajoitus poistettu
    Aktiivinen --> Poistettu: poistopyyntö tai säilytysaika
    Arkistoitu --> Poistettu: poistopyyntö tai säilytysaika
    Rajoitettu --> Poistettu: poistopyyntö, ei säilytysestettä
    Poistettu --> Varmuuskopioissa: tieto vielä varmistuksissa
    Varmuuskopioissa --> [*]: varmistukset vanhentuneet
```

Tilojen merkitys ja säännöt ovat dokumentissa 15 luvussa 1.

## 6. Tietovirrat, joita ei ole

Seuraavia virtoja ei ole, eikä niitä saa lisätä ilman tämän dokumentin,
alikäsittelijäluettelon ja käsittelysopimuksen liitteen päivitystä:

- sijaintien tai reittien lähetys mihinkään;
- kutsut kartta-, geokoodaus- tai reitityspalveluihin;
- analytiikka-, mainonta- tai virheraportointipalvelut;
- sähköposti- tai tekstiviestit, jotka sisältävät asiakastietoja;
- kuittien tekstintunnistus tai tekoälyanalyysi;
- tuotantodatan kopiointi kehitys- tai testiympäristöön;
- tuotantodatan syöttäminen kehityksessä käytettäviin tekoälypalveluihin.
