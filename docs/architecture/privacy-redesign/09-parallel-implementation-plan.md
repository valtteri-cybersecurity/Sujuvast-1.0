# 09 – Rinnakkainen rakennussuunnitelma

> **Historiallinen työsuunnitelma (SYNC-02).** Voimassa oleva järjestys ja
> omistajat: dokumentti 20 luvut 11 ja 26. Tämän dokumentin vaihekortteja
> (PRIV-DB, PRIV-BE, PRIV-FE) ei käynnistetä sellaisinaan.

> **Päivitetty, revisio 2 (10.12.2026):** nykyinen henkilöasiakasrakenne
> säilyy Nimimallina ja Alias-malli rakennetaan rinnalle. Muutokset:
> `20-revision-2-profile-architecture.md`. Ristiriidassa dokumentti 20 on
> voimassa.

Laadittu 10.12.2026. Vaiheet, riippuvuudet, työlinjat ja yhteisten
tiedostojen säännöt. Sisältöohjeet ovat dokumenteissa 03–08, joihin
vaihekortit viittaavat.

## 1. Periaatteet

1. Jokainen vaihe on yksi rajattu tehtävä, yksi työpuu ja yksi pull
   request `development`-haaraan. Vaihe on valmis, kun sen
   hyväksymiskriteerit täyttyvät ja koko testisarja menee läpi.
2. Rinnakkaisuus perustuu lukittuihin sopimuksiin: tietomalli
   (dokumentti 03) ja API (dokumentti 06). Agentti ei muuta sopimusta
   omassa vaiheessaan (luku 6).
3. Tietokantalinjalla on yksi omistaja kerrallaan. Se etenee edellä ja
   tekee pieniä, nopeasti yhdistettäviä muutoksia.
4. Yhteisiin tiedostoihin (luku 8) kosketaan vain nimetyssä vaiheessa.
5. Rinnakkainen ajo edellyttää projektin omistajan luvan. Tämä
   suunnitelma kertoo, mikä on mahdollista, ei mitä ajetaan yhtä aikaa.
6. Tämä suunnitelma ei muuta Security-agentin vaiheita SEC-V1-04 ja
   SEC-V1-05 eikä niiden järjestystä (luku 10).

## 2. Työtilat ja dokumenttien jakelu

- Jokainen agentti työskentelee omassa Git-työpuussaan, joka on luotu
  `development`-haaran kärjestä vaiheen alkaessa. Työ yhdistetään
  `development`-haaraan, ja `main` päivittyy vain pull requestilla
  `development` → `main`.
- Agentti ei vaihda haaraa, ei resetoi eikä siirrä muiden muutoksia eikä
  lisää hiekkalaatikon paikkamerkkitiedostoja (`.bashrc`, `.mcp.json`
  ym.) commitiin. Tiedostot lisätään nimeltä.
- **`docs/` on `.gitignore`-tiedostossa.** Tämä suunnitelma on vain
  työpuussa `.claude/worktrees/privacy`. Muut työpuut eivät näe sitä.
  Ennen vaiheen PRIV-02 päättymistä projektin omistaja valitsee toisen:
  - suunnitelma kopioidaan päätyöpuun hakemistoon
    `docs/architecture/privacy-redesign/` ja jokaisen vaiheen
    tehtävänantoon liitetään tarvittavat luvut; tai
  - hakemisto lisätään versionhallintaan poikkeuksena.
  Hakemistoa `docs/security/` tämä ei koske: se pysyy paikallisena.
- Testit ajetaan projektin testiajokäytännön mukaan (erillinen ajava
  agentti, kohdennetut testit ensin).

## 3. Työlinjat ja riippuvuudet

| Linja | Vaiheet | Sisältö |
| --- | --- | --- |
| Koordinointi | PRIV-02 | Yhteensopivuustarkistus ja sopimusten lukitus |
| Tietokanta | PRIV-DB-1 … PRIV-DB-4 | Lisäävät migraatiot PM-01–PM-07 |
| Backend | PRIV-BE-1 … PRIV-BE-7 | Palvelut, repositoryt, API |
| Frontend | PRIV-FE-1 … PRIV-FE-7 | Tyypit, gatewayt, näkymät |
| GPS | PRIV-GPS-1 | Mittaus mobiilisovelluksessa |
| Infrastruktuuri | PRIV-INF-1 … PRIV-INF-3 | S3, ajastukset, varmuuskopiot |
| Dokumentaatio | PRIV-DOC-1 | Viralliset tietosuojadokumentit |
| Hyväksyntä | PRIV-ACC-1 | Hyväksyntätestit ja näyttö |

```mermaid
flowchart TB
    P02[PRIV-02 tarkistus ja lukitus]
    P02 --> DB1[DB-1 PM-01, PM-02]
    DB1 --> DB2[DB-2 PM-03, PM-04]
    DB2 --> DB3[DB-3 PM-05, PM-06]
    DB3 --> DB4[DB-4 PM-07]
    P02 --> FE1[FE-1 tyypit ja gatewayt]
    P02 --> INF1[INF-1 S3 ja KMS]
    P02 --> DOC1[DOC-1 dokumentit]

    DB4 --> BE1[BE-1 asiakkaat ja palvelut]
    BE1 --> BE2[BE-2 paikat ja reitit]
    BE2 --> BE3[BE-3 mittaukset ja matkat]
    BE3 --> BE4[BE-4 kuitit ja kulut]
    BE3 --> BE5[BE-5 raportit ja vienti]
    BE1 --> BE6[BE-6 asetukset ja automaattikuittaus]
    BE4 --> BE7[BE-7 tietosuojatoiminnot]
    BE5 --> BE7
    BE6 --> BE7

    FE1 --> FE2[FE-2 asiakkaat ja palvelut]
    BE1 --> FE2
    FE1 --> FE3[FE-3 käyntilomakkeet, reitit, matkat]
    BE3 --> FE3
    FE2 --> FE4[FE-4 etusivu, haku, käyttöönotto]
    BE6 --> FE4
    FE3 --> GPS1[GPS-1 mittaus]
    FE3 --> FE5[FE-5 kuittivarasto]
    BE4 --> FE5
    INF1 --> FE5
    BE5 --> FE6[FE-6 raportit]
    FE1 --> FE6
    BE7 --> FE7[FE-7 asetukset ja tietojen hallinta]
    FE4 --> FE7

    INF1 --> INF2[INF-2 ajastukset ja roolit]
    BE6 --> INF2
    BE7 --> INF3[INF-3 varmuuskopiot ja kirjanpito]
    INF2 --> INF3

    FE5 --> ACC[ACC-1 hyväksyntä]
    FE6 --> ACC
    FE7 --> ACC
    GPS1 --> ACC
    INF3 --> ACC
    DOC1 --> ACC
```

Rinnakkaiset työlinjat, kun lukitus on tehty:

| Aalto | Yhtä aikaa mahdolliset vaiheet | Edellytys |
| --- | --- | --- |
| 0 | PRIV-02 | – |
| 1 | DB-1 → DB-4 (peräkkäin, yksi omistaja); FE-1; INF-1; DOC-1 | PRIV-02 |
| 2 | BE-1 | DB-4 |
| 3 | BE-2; BE-6; FE-2 | BE-1 (FE-2: myös FE-1) |
| 4 | BE-3; FE-4 | BE-2 (FE-4: FE-2, BE-6) |
| 5 | BE-4; BE-5; FE-3; INF-2 | BE-3 (FE-3: FE-1; INF-2: BE-6, INF-1) |
| 6 | BE-7; FE-5; FE-6; GPS-1 | Ks. kaavio |
| 7 | FE-7; INF-3 | BE-7 |
| 8 | ACC-1 | Kaikki |

Backend-linjan sisällä BE-4, BE-5 ja BE-6 koskevat eri tiedostoja ja
voivat edetä yhtä aikaa. Frontend-linjalla FE-2–FE-7 luovat omat
hakemistonsa (07 luku 14).

## 4. PRIV-02 – yhteensopivuustarkistus ja lukitus

Tehdään ennen yhtään toteutusvaihetta. Ei muuta lähdekoodia.

| Kohta | Tarkistus | Tulos |
| --- | --- | --- |
| 1 | Onko SEC-V1-04 yhdistetty `development`-haaraan? Mitä migraatioita, tauluja ja oikeuksia se lisäsi? | Migraationumerot PM-01–PM-07 lukitaan (08 luku 2) |
| 2 | Muuttuiko `postgres_migrate.py`:n tai `postgres_permissions.py`:n rakenne (`EXPECTED_*`, `RUNTIME_CAPABILITIES`)? | 05 luku 9 ja 08 luku 3 päivitetään |
| 3 | Onko SEC-V1-05 (liiketoimintakenttien salaus) alkanut? Mitä kenttiä se salaa? | Järjestys suhteessa vaiheisiin BE-1 ja BE-7 sovitaan. Poistuvia kenttiä ei salata. |
| 4 | Frontend: mitä on muuttunut commitin `00c1f90` jälkeen (reitit, paikat, osoitteet, etusivu)? | 07 luku 2 päivitetään |
| 5 | Onko missään tietokannassa oikeita tietoja (OD-A-19)? | Lähtötilanne A tai B valitaan |
| 6 | AGENTS.md ja muut projektiohjeet, joita tämä suunnitelma ei voinut lukea | Vaihekortit tarkistetaan niitä vasten |
| 7 | Avoimet päätökset, jotka estävät vaiheen aloittamisen (11 luku 4) | Päätökset kirjataan |
| 8 | Suunnitelman jakelu (luku 2) | Valittu tapa |
| 9 | Aurora DSQL: vahvistamattomat ominaisuudet (03 luku 14) tarkistetaan AWS:n dokumentaatiosta | 03 luku 14 päivitetään |

Hyväksymiskriteeri: dokumentit 03, 06 ja 08 on päivitetty havaintojen
mukaan, ja niiden alkuun on merkitty lukituspäivä ja lähtöcommit.

## 5. Vaihekortit

Jokaisessa kortissa: tehtävä, lähtötilanne ja riippuvuudet, tiedostot,
ohjeet, lopputulos, testit, hyväksymiskriteerit, vaatimukset ja
rinnakkaisuus. "Ohjeet" viittaa lukuun, jossa yksityiskohdat ovat.

### 5.1 Tietokanta

Yhteistä kaikille DB-vaiheille: vastuualue on `carelog/database/`.
Jokainen vaihe lisää migraatiotiedoston, rekisteröi sen listaan
`MIGRATIONS`, lisää odotukset rakenteisiin `EXPECTED_*`, päivittää
oikeudet ja päivittää testit `tests/test_postgres_schema.py` ja
`tests/test_postgres_permissions.py`. Vaihe ei koske palveluihin,
API:in eikä frontendiin. Yhtä aikaa on käynnissä vain yksi DB-vaihe.

| Vaihe | Tehtävä | Edeltävät | Ohjeet | Hyväksymiskriteerit | Vaatimukset |
| --- | --- | --- | --- | --- | --- |
| PRIV-DB-1 | PM-01 (aliaksen ja rajoituksen sarakkeet) ja PM-02 (palvelujen elinkaari, `client_services`) | PRIV-02 | 08 luku 3, 03 luku 5 | Migraatiot onnistuvat tyhjään ja riveillä täytettyyn tietokantaan. Olemassa olevat rivit eivät muutu. Nykyinen testisarja menee läpi muuttamattomalla backendillä. | PRIV-DATA-001, 006, 019; GDPR-REQ-001, 014 |
| PRIV-DB-2 | PM-03 (paikat, mittaukset, reittipohjat) ja PM-04 (toteutuneet matkat, kulujen linkitys) | DB-1 | 08 luku 3, 03 luvut 6–9.1 | Kaikki 03:n rajoitteet ovat skeemassa ja validaattorissa. Rajoitteita rikkovat lisäykset epäonnistuvat (testit). Yhdessäkään taulussa ei ole osoite- tai koordinaattisaraketta. | PRIV-DATA-007–013, 019; GDPR-REQ-003 |
| PRIV-DB-3 | PM-05 (kuitit) ja PM-06 (asetukset, automaattisen kuittauksen sarakkeet) | DB-2 | 08 luku 3, 03 luvut 9.2, 10, 8.1 | Jokaisella organisaatiolla on asetusrivi. Kuittitaulussa ei ole tiedostonimisaraketta. | PRIV-DATA-015, 016; GDPR-REQ-005 |
| PRIV-DB-4 | PM-07 (`privacy_events`, `organization_offboarding`, uudet tietokantakyvykkyydet) | DB-3. Security-agentin katselmointi. | 08 luku 3, 03 luku 11, 05 luku 9.2 | Sovellusroolilla ei ole DELETE-oikeutta asiakkaisiin, käynteihin, kuluihin eikä historiaan. Uudet kyvykkyydet ovat erillisiä rooleja. `privacy_events` sallii sovellusroolille vain SELECT ja INSERT. | GDPR-REQ-007, 013; DPA-REQ-009, 010 |

Rinnakkaisuus: DB-1–DB-4 tehdään peräkkäin heti PRIV-02:n jälkeen, jotta
backend-linja ei odota.

### 5.2 Backend

Yhteistä: vastuualue on `carelog/services/`, `carelog/database/repositories/`,
`carelog/api/v1/routers/`, `carelog/api/v1/schemas/` ja `tests/`.
Backend-vaihe ei muuta migraatioita, oikeustiedostoa, tunnistautumista,
salausta eikä frontendia.

#### PRIV-BE-1 – asiakkaat, palvelut ja yhteiset moduulit

| Asia | Sisältö |
| --- | --- |
| Tehtävä | Alias-asiakas nykyisen rinnalle (omistaja PROFILE-1), palvelujen elinkaari, asiakashinnat, yhteiset validointimoduulit |
| Lähtötilanne | Nykyinen backend, migraatiot PM-01–PM-07 ajettu |
| Edeltävät | DB-4 |
| Tiedostot | 05 luvut 3 ja 4 |
| Ohjeet | 05 luvut 3–4, 03 luku 5, 06 luvut 3–4 |
| Lopputulos | Alias-polku ei lue eikä kirjoita nimi-, yhteystieto- tai osoitesarakkeita. Nimimallin polku säilyy. |
| Testit | 05 luku 4.4. Kohdennetut ensin, sitten koko sarja. |
| Hyväksymiskriteerit | AT-01, AT-02, AT-03 (Alias-profiilin osalta) |
| Vaatimukset | PRIV-DATA-001–006, 017; GDPR-REQ-001, 004, 009, 018 |
| Rinnakkain | FE-1, INF-1, DOC-1 |
| Odottavat | BE-2, BE-6, FE-2 |

#### PRIV-BE-2 – paikat ja reittipohjat

| Asia | Sisältö |
| --- | --- |
| Tehtävä | Paikat-rekisteri, reittipohjat pysähdyksineen, Kotikäynti-reitin luonti asiakkaalle |
| Edeltävät | BE-1 |
| Tiedostot | 05 luku 5; `services/clients.py` (Kotikäynti-lisäys) |
| Ohjeet | 05 luku 5, 03 luku 6, 06 luku 5 |
| Lopputulos | `/places` ja `/route-templates` toimivat. Vanhat `/trips`-reitit ovat vielä olemassa. |
| Testit | 05 luku 5 |
| Hyväksymiskriteerit | AT-04, AT-05, AT-09 (uudet resurssit) |
| Vaatimukset | PRIV-DATA-007, 008, 011, 019; GDPR-REQ-003 |
| Rinnakkain | BE-6, FE-2 |
| Odottavat | BE-3 |

#### PRIV-BE-3 – mittaukset, toteutuneet matkat ja käynnin matka

| Asia | Sisältö |
| --- | --- |
| Tehtävä | Mittausten vastaanotto, toteutuneet matkat, käynnin matkan uusi sopimus Alias-profiilille |
| Edeltävät | BE-2 |
| Tiedostot | 05 luku 6 |
| Ohjeet | 05 luku 6, 03 luvut 7–8, 06 luvut 6–7 |
| Lopputulos | Matkan kilometrit, lähde ja pysähdysten tilannekuva tallentuvat. `visits.distance_km` pysyy synkronissa. |
| Testit | 05 luku 6.3 |
| Hyväksymiskriteerit | AT-06, AT-07, AT-08, AT-19 |
| Vaatimukset | PRIV-DATA-009–014; GDPR-REQ-003, 004 |
| Rinnakkain | FE-4 |
| Odottavat | BE-4, BE-5, FE-3 |

#### PRIV-BE-4 – kuitit ja kulut

| Asia | Sisältö |
| --- | --- |
| Tehtävä | Kuittien metatiedot, lataus- ja latausosoitteet tallennusrajapinnan kautta, linkitys kuluihin, kulun matkalinkitys |
| Edeltävät | BE-3 (osa a) |
| Tiedostot | 05 luku 7 |
| Ohjeet | 05 luku 7, 03 luku 9, 06 luku 8. Toteutetaan muistissa toimivaa tallennustoteutusta vasten. S3-toteutus tulee vaiheesta INF-1. |
| Lopputulos | Kuitin elinkaari varauksesta poistoon toimii testeissä |
| Testit | 05 luku 7 |
| Hyväksymiskriteerit | AT-15, AT-20 (palvelinpuoli) |
| Vaatimukset | PRIV-DATA-015, 016; GDPR-REQ-006, 013 |
| Rinnakkain | BE-5, BE-6, FE-3 |
| Odottavat | BE-7, FE-5 |

#### PRIV-BE-5 – raportit ja vienti

| Asia | Sisältö |
| --- | --- |
| Tehtävä | Kilometrien lähde-erittely, itsenäiset matkat raportteihin, tulosraportti, taulukkovienti |
| Edeltävät | BE-3 (osa a). Päätös OD-A-03. |
| Tiedostot | 05 luku 8 |
| Ohjeet | 05 luku 8, 06 luku 11 |
| Lopputulos | Raportit käyttävät aliasta ja erottelevat mitatut ja arvioidut kilometrit. Vienti sisältää vain luetellut sarakkeet. |
| Testit | 05 luku 8.2 |
| Hyväksymiskriteerit | AT-16 |
| Vaatimukset | PRIV-DATA-013, 018; GDPR-REQ-001, 007 |
| Rinnakkain | BE-4, BE-6 |
| Odottavat | BE-7, FE-6 |

#### PRIV-BE-6 – asetukset ja automaattinen kuittaus

| Asia | Sisältö |
| --- | --- |
| Tehtävä | Organisaation ja käyttäjän asetukset, automaattisen kuittauksen ajo ja sen rajapinnat |
| Edeltävät | BE-1. SEC-V1-04 yhdistetty (aiempi päätös). Päätös OD-A-08. |
| Tiedostot | 05 luku 9.1 |
| Ohjeet | 05 luku 9.1, 03 luvut 8.1 ja 10, 06 luvut 7 ja 9 |
| Lopputulos | Ajo on kutsuttava funktio ilman istuntoa. Ajastus tulee vaiheesta INF-2. |
| Testit | `tests/test_settings.py`, `tests/test_auto_completion.py`, API-testit |
| Hyväksymiskriteerit | AT-21 |
| Vaatimukset | GDPR-REQ-004, 005, 017, 018 |
| Rinnakkain | BE-2–BE-5 |
| Odottavat | FE-4, INF-2, BE-7 |

#### PRIV-BE-7 – tietosuojatoiminnot

| Asia | Sisältö |
| --- | --- |
| Tehtävä | Vienti, rajoittaminen, poistaminen, säilytysajo, organisaation päättäminen, palautuksen uudelleenajo |
| Edeltävät | BE-4, BE-5, BE-6. Päätökset OD-L-07, OD-A-10, OD-A-14. Security-agentin katselmointi (uudet tietokantaroolit). |
| Tiedostot | 05 luku 9.2 |
| Ohjeet | 05 luku 9.2, 15, 16, 13 luku 5, 06 luku 10 |
| Lopputulos | Rekisterinpitäjä voi viedä, rajoittaa ja poistaa asiakkaan tiedot. Operaattori voi päättää organisaation. |
| Testit | 05 luku 9.2 |
| Hyväksymiskriteerit | AT-10, AT-12, AT-13, AT-14, AT-18 |
| Vaatimukset | GDPR-REQ-005, 007, 010, 012–016, 023; DPA-REQ-006, 009, 010 |
| Rinnakkain | FE-5, FE-6, GPS-1 |
| Odottavat | FE-7, INF-3 |

### 5.3 Frontend

Yhteistä: vastuualue on `CareLog-GUI/`. Frontend-vaihe ei muuta
backendia. Jokainen vaihe toimii ensin esikatselugatewayta vasten ja
sitten HTTP-toteutusta vasten. Hyväksytty ilme ja kuuden mobiilikoon
vaatimukset säilyvät. Frontend-agentti on linjan omistaja: nämä vaiheet
sovitetaan sen omaan tehtäväjärjestykseen.

| Vaihe | Tehtävä | Edeltävät | Ohjeet | Hyväksymiskriteerit | Vaatimukset |
| --- | --- | --- | --- | --- | --- |
| PRIV-FE-1 | Tyypit, gatewayt, HTTP-sovitin ja esikatseludata uuteen malliin. Osoitteet, osuuskilometrit ja asiointihaku pois. | PRIV-02 (sopimukset lukittu) | 07 luku 2 | Tyypeissä ja esikatseludatassa ei ole osoitteita, alueita, osuuskilometrejä eikä oikean näköisiä nimiä. Testit menevät läpi. Tuotantokäännös ei sisällä kiellettyjä merkkijonoja. | PRIV-DATA-001, 002, 009, 011, 014 |
| PRIV-FE-2 | Asiakkaat- ja Palvelut-näkymät | FE-1, BE-1 | 07 luvut 3–4 | AT-01, AT-02 käyttöliittymästä | PRIV-DATA-001–004; GDPR-REQ-001, 004 |
| PRIV-FE-3 | Pikamerkintä, Laajanäkymä, Merkitse toteutuneeksi, Reitit, Paikat, Luo matka | FE-1, BE-3 | 07 luvut 5, 6, 8 | AT-04, AT-05, AT-07 käyttöliittymästä. Yksi kilometrikenttä. | PRIV-DATA-007–013 |
| PRIV-FE-4 | Etusivun alias ja yhteenvedot, automaattisen kuittauksen ilmoitus, haku aliaksella, käyttöönotto | FE-2, BE-6 | 07 luvut 7, 13 | AT-21 käyttöliittymästä. Käyttöönotto ei kysy osoitetta. | GDPR-REQ-011, 018 |
| PRIV-FE-5 | Kuitin lisäys, rajaus ja peitto, kuittivarasto | FE-3, BE-4, INF-1 | 07 luku 10 | AT-15, AT-20 (laitepuoli) | PRIV-DATA-015, 016; GDPR-REQ-006 |
| PRIV-FE-6 | Raportit ja vienti | FE-1, BE-5 | 07 luku 11 | AT-16 käyttöliittymästä | PRIV-DATA-018 |
| PRIV-FE-7 | Asetukset ja tietojen hallinta | FE-4, BE-7 | 07 luku 12 | AT-10, AT-12, AT-24 | GDPR-REQ-011–016; DPA-REQ-006 |

### 5.4 GPS

| Asia | Sisältö |
| --- | --- |
| Vaihe | PRIV-GPS-1 |
| Tehtävä | Kokonaismatkan mittaus mobiilisovelluksessa: natiivikuori, sijaintilähde, kertymän laskenta, paikallinen tila, lähetys |
| Edeltävät | FE-3, BE-3. Päätös OD-A-02 (natiivikuoren tekniikka). |
| Tiedostot | `CareLog-GUI/src/features/measurement/` ja natiivikuoren projektitiedostot |
| Ohjeet | 07 luku 9, 03 luku 7, 06 luku 6 |
| Lopputulos | Aloita mittaus → aja → Lopeta ja tallenna. Backend saa vain kokonaismatkan. |
| Testit | Kertymän laskenta syötetyillä pisteillä, keskeytys, offline, kaksoislähetys. Kenttäkoe tunnetulla matkalla. |
| Hyväksymiskriteerit | AT-06, AT-19. Paikallinen tallennus ja verkkoliikenne eivät sisällä koordinaatteja. Sijaintilupa pyydetään vasta mittausta aloitettaessa. Mikään kirjasto ei lähetä sijaintia ulkopuolelle. |
| Vaatimukset | PRIV-DATA-009, 010, 014; GDPR-REQ-003, 018, 024 |
| Rinnakkain | BE-7, FE-5, FE-6 |

### 5.5 Infrastruktuuri

Yhteistä: vastuualue on infrastruktuurimäärittely (SST) ja
tallennussovittimet. Nämä vaiheet koskevat suojattuja resursseja
(IAM, KMS, verkko), joten jokainen muutos vaatii projektin omistajan
hyväksynnän ja Security-agentin katselmoinnin. Tuotantoympäristöä ei
luoda ennen dokumentin 19 edellytyksiä.

| Vaihe | Tehtävä | Edeltävät | Ohjeet | Hyväksymiskriteerit | Vaatimukset |
| --- | --- | --- | --- | --- | --- |
| PRIV-INF-1 | Kuittien S3-säiliö, salaus, pääsysäännöt, elinkaarisäännöt, `receipt_storage`-rajapinnan S3-toteutus | PRIV-02. Päätökset OD-A-07, OD-A-11. | 17 luvut 5–6 | Säiliö ei ole julkinen. Suora pyyntö ilman allekirjoitusta epäonnistuu. Vanhat versiot ja poistomerkinnät vanhenevat säännöllä. | PRIV-DATA-015; GDPR-REQ-006, 020; DPA-REQ-004 |
| PRIV-INF-2 | Ajastetut funktiot (automaattinen kuittaus, säilytysajo, siivous), niiden tietokantaroolit, lokien säilytysajat | INF-1, BE-6 | 17 luvut 7–8, 15 luku 3 | Ajastettu funktio käyttää omaa rooliaan. Lokiryhmillä on säilytysaika. Lokeissa ei ole henkilötietoja (AT-22). | GDPR-REQ-005, 021; DPA-REQ-003 |
| PRIV-INF-3 | Varmuuskopioiden säilytysaika, palautusmenettely uudelleenajoineen, poistokirjanpidon säiliö | INF-2, BE-7. Päätös OD-A-14. | 17 luku 10, 15 luku 7 | AT-17, AT-18 palautusharjoituksessa | GDPR-REQ-023; DPA-REQ-009 |

### 5.6 Dokumentaatio ja hyväksyntä

| Vaihe | Tehtävä | Edeltävät | Ohjeet | Hyväksymiskriteerit |
| --- | --- | --- | --- | --- |
| PRIV-DOC-1 | Virallisten tietosuojadokumenttien luonnokset ja tekninen näyttö | PRIV-02. Valmistuu toteutuksen rinnalla. | 19 | Jokaisella dokumentin 19 asiakirjalla on omistaja, luonnos ja luettelo puuttuvista päätöksistä |
| PRIV-ACC-1 | Hyväksyntätestien AT-01–AT-24 ajo ja näytön kokoaminen jäljitettävyysmatriisiin | Kaikki muut vaiheet | 10, 18 | Jokaisella matriisin rivillä on testitulos tai merkintä avoimesta päätöksestä. Tämä ei ole GDPR-, DPA- eikä tuotantohyväksyntä. |

## 6. Sopimusten lukitus

Lukittavat sopimukset ja niiden omistajat:

| Sopimus | Dokumentti | Lukitaan | Muutoksen hyväksyy |
| --- | --- | --- | --- |
| Taulut, sarakkeet, rajoitteet | 03 | PRIV-02 | Projektin omistaja; DB-linja toteuttaa |
| Migraatioiden numerot ja järjestys | 08 luku 2 | PRIV-02 | DB-linja |
| API-polut, rungot, statuskoodit | 06 | PRIV-02 | Projektin omistaja; backend ja frontend kuitataan |
| Frontendin gateway-rajapinnat | 07 luku 2 | FE-1 | Frontend-agentti |
| Tietokantaroolit ja -kyvykkyydet | 05 luku 9.2 | DB-4 | Security-agentti |

Muutosmenettely lukituksen jälkeen:

1. Agentti, joka havaitsee sopimuksen puutteen, ei muuta sitä omassa
   vaiheessaan vaan pysähtyy ja raportoi.
2. Muutos kirjataan ensin dokumenttiin 03 tai 06 (muutoskohta ja päivä).
3. Vaiheet, joihin muutos vaikuttaa, nimetään. Niiden agentit saavat
   muutoksen tehtävänannossaan.
4. Jo yhdistetty koodi korjataan omana pienenä vaiheenaan, ei toisen
   vaiheen sisällä.

Sopimustestit valvovat lukitusta: skeematesti (`test_postgres_schema.py`)
tietomallille ja kieltolistatesti (AT-06) API:lle.

## 7. Integraatiojärjestys

Yhdistäminen `development`-haaraan tapahtuu tässä järjestyksessä. Samalla
rivillä olevat voidaan yhdistää missä järjestyksessä tahansa.

| # | Vaiheet | Tarkistus yhdistämisen jälkeen |
| --- | --- | --- |
| 1 | DB-1, DB-2, DB-3, DB-4 | Koko backend-testisarja muuttamattomalla backendillä |
| 2 | BE-1; FE-1 | Backend-sarja; frontendin testit |
| 3 | BE-2; BE-6; FE-2 | Sama |
| 5 | BE-3 | Backend-sarja, nykyiset matkatestit mukana |
| 6 | FE-3; FE-4; BE-4; BE-5 | Molemmat sarjat |
| 9 | BE-7; FE-5; FE-6; GPS-1; INF-1; INF-2 | Molemmat sarjat |
| 10 | FE-7; INF-3 | Molemmat sarjat, palautusharjoitus |
| 11 | ACC-1 | Hyväksyntätestit |

Tiedostot, joihin usea vaihe lisää rivin (`api/v1/router.py`,
`navigationConfig.ts`, `router.tsx`): myöhemmin yhdistettävä vaihe
päivittää työpuunsa `development`-haaran kärkeen ennen yhdistämistä ja
ratkaisee rivilisäyksen. Rivit pidetään aakkosjärjestyksessä, jotta
lisäykset osuvat eri kohtiin.

## 8. Yhteiset tiedostot ja tietomallit

Näitä ei muokata kahdessa vaiheessa yhtä aikaa.

| Tiedosto tai rakenne | Sallittu vaihe |
| --- | --- |
| `carelog/database/postgres_migrate.py` | Vain DB-vaiheet, yksi kerrallaan |
| `carelog/database/postgres_permissions.py` | Vain DB-vaiheet; DB-4 Security-agentin katselmoinnilla |
| `carelog/database/postgres_migrations/` | Vain DB-vaiheet |
| `carelog/security/` (myös `aad.py`) | Ei mikään PRIV-vaihe. Vain Security-agentti. |
| `carelog/api/dependencies.py`, `api/errors.py`, tunnistautumisen reitittimet | `errors.py`: vain BE-1 (uudet poikkeusvastaavuudet), Security-agentin katselmoinnilla. Muut: ei mikään PRIV-vaihe. |
| `carelog/services/authorization.py`, `services/users.py` | Ei mikään PRIV-vaihe |
| `carelog/services/organizations.py` | Vain BE-6 (asetusrivin luonti), Security-agentin katselmoinnilla |
| `carelog/services/exceptions.py` | Vain BE-1 |
| `carelog/services/clients.py` | BE-1, sitten BE-2 (Kotikäynti), sitten BE-7 (rajoitus) peräkkäin |
| `carelog/services/visits.py` | BE-1, BE-3, BE-6 peräkkäin |
| `carelog/api/v1/router.py` | Yksi rivi per vaihe (luku 7) |
| `tests/postgres_helpers.py`, `tests/api/conftest.py` | BE-1; myöhemmät vaiheet lisäävät vain uusia apufunktioita |
| `CareLog-GUI/src/types/visit.ts`, `features/visits/visitGateway.ts`, `api/visitApi.ts`, `mocks/visitFixtures.ts` | Vain FE-1 |
| `CareLog-GUI/src/navigation/navigationConfig.ts`, `app/router.tsx` | Yksi rivi per vaihe |
| `pyproject.toml`, `package.json`, lukitustiedostot | Vain vaihe, jolle riippuvuus on hyväksytty (OD-A-02, OD-A-03, OD-A-11) |
| CI-tiedostot, AGENTS.md, hiekkalaatikon asetukset | Ei mikään PRIV-vaihe |

Yhteiset tietomallit: taulua `visits` muuttavat PM-03 ja PM-06, taulua
`clients` PM-01 ja PM-03 ja taulua `expenses` PM-04. Koska
DB-linja on sarjallinen, ristiriitoja ei synny.

## 9. Migraatioiden keskitetty numerointi

1. Numerot varataan vain dokumentin 08 luvun 2 taulukosta.
2. DB-linjan omistaja on ainoa, joka luo migraatiotiedoston.
3. Jos Security-agentti tarvitsee migraation kesken PRIV-työn, se saa
   seuraavan vapaan numeron, ja vielä yhdistämättömät PM-numerot
   siirtyvät. Yhdistettyjä ei numeroida uudelleen.
4. Backend-agentti, joka huomaa tarvitsevansa skeemamuutoksen, pyytää
   sitä DB-linjalta sopimusmuutoksena (luku 6).
5. Aurora DSQL:n migraatiosarja on erillinen eikä jaa numeroita.

## 10. Suhde Security- ja Frontend-agenttien työhön

| Asia | Sääntö |
| --- | --- |
| SEC-V1-04 | Yhdistetään ennen vaihetta PRIV-DB-1, jos se koskee migraatio- tai oikeustiedostoja. PRIV-02 tarkistaa. |
| SEC-V1-05 (liiketoimintakenttien salaus) | Security-agentin vaihe. Kutsumanimen tallennussopimus tarvitaan ennen Alias-backendia, Nimimallin salaus ennen sen käyttöönottoa. |
| Uudet tietokantaroolit | PRIV määrittelee tarpeen (05 luku 9.2). Security-agentti hyväksyy toteutuksen. |
| AAD-profiilit | Säilyvät hyväksyttyinä |
| Frontend-agentin järjestys | "Käyttöliittymä ensin, logiikka myöhemmin" säilyy. FE-vaiheet ovat sisältövaatimuksia, jotka Frontend-agentti sijoittaa omaan järjestykseensä. FE-1 on ainoa, jonka ajoitus on kriittinen: mitä myöhemmin se tehdään, sitä enemmän osuus- ja osoitemallin varaan rakentuu purettavaa. |
| Katselmoinnit | Jokainen vaihe katselmoidaan ennen yhdistämistä projektin käytännön mukaan |
