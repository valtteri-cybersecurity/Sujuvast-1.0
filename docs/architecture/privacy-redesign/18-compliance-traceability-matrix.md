# 18 – GDPR- ja DPA-vaatimusten jäljitettävyysmatriisi

> **Päivitetty, revisio 2 (10.12.2026):** nykyinen henkilöasiakasrakenne
> säilyy Nimimallina ja Alias-malli rakennetaan rinnalle. Muutokset:
> `20-revision-2-profile-architecture.md`. Ristiriidassa dokumentti 20 on
> voimassa.

Laadittu 10.12.2026. Jokaisen vaatimuksen yhteys ratkaisuun, vaiheeseen,
testiin ja näyttöön.

## 1. Lukuohje

- **Jokaisen rivin tila on "suunniteltu, ei toteutettu".** Yhtään
  vaatimusta ei ole täytetty tämän suunnitelman perusteella. Vaihe
  PRIV-12/13 lisää matriisiin toteutuksen ja testien tilan.
- Vaatimusten täydet kuvaukset: GDPR-REQ dokumentissa 12 luvussa 2,
  DPA-REQ dokumentissa 13 luvussa 3, PRIV-DATA dokumentissa 03 luvussa 2.
- Jokaisella vaatimuksella on kaksi riviä: taulukko A (velvoite, ratkaisu
  ja vastuu) ja taulukko B (vaikutukset, vaihe, testi, näyttö ja avoimet
  päätökset).
- Vastuutahot: **RP** = rekisterinpitäjä (yrittäjä), **YP** = Sujuvastin
  ylläpitäjä (käsittelijä), **KEH** = toteuttava kehityslinja,
  **SEC** = Security-linja.
- "–" tarkoittaa, ettei vaikutusta ole.

## 2. GDPR-vaatimukset

### 2.1 Taulukko A: velvoite, ratkaisu ja vastuu

| Tunniste | Artikla | Vaatimus | Tekninen ratkaisu | Organisatorinen menettely | Vastuu |
| --- | --- | --- | --- | --- | --- |
| GDPR-REQ-001 | 5(1)(c), 25(1) | Tietojen minimointi | Alias ainoana asiakastietona; kenttien poisto; viennin sarakerajaus | Aliasohje käyttäjälle | KEH; RP |
| GDPR-REQ-002 | 5(1)(b) | Käyttötarkoitussidonnaisuus | Ei analytiikkaa eikä toissijaista käyttöä | Käyttötarkoitukset selosteessa ja sopimuksen liitteessä | RP; YP |
| GDPR-REQ-003 | 5(1)(c), 25 | Sijaintitietojen minimointi | Koordinaatit vain laitteen muistissa; sopimus kieltää sijaintikentät | Natiivikuoren ja liitännäisten arviointi | KEH |
| GDPR-REQ-004 | 5(1)(d), 16 | Täsmällisyys ja oikaisu | Muokkaus- ja korjausreitit kaikille tiedoille | Oikaisupyyntöjen käsittely | KEH; RP |
| GDPR-REQ-005 | 5(1)(e) | Säilytyksen rajoittaminen | Säilytysasetukset ja ajastetut poistot | Säilytysaikojen päättäminen | RP; KEH |
| GDPR-REQ-006 | 5(1)(f), 32 | Eheys ja luottamuksellisuus | Nykyinen autorisointi uusille resursseille; yksityinen kuittitallennus | Pääsynhallinnan ylläpito | KEH; SEC |
| GDPR-REQ-007 | 5(2), 24 | Osoitusvelvollisuus | Tapahtumaloki ja poistokirjanpito | Dokumentaation ylläpito | YP; RP |
| GDPR-REQ-008 | 6 | Käsittelyperuste | Ei perustekohtaisia kenttiä | Perusteiden dokumentointi tietoryhmittäin | RP |
| GDPR-REQ-009 | 9 | Erityiset henkilötietoryhmät | Ei kenttiä; tekstien rajaus; neutraalit palveluehdotukset | Ohje käyttäjille; kirjaamisvelvollisuuden arvio | RP; KEH |
| GDPR-REQ-010 | 11 | Ei lisätietoja tunnistamista varten | Toiminnot sisäisellä tunnisteella | RP yhdistää pyynnön aliakseen | RP |
| GDPR-REQ-011 | 12–14 | Informointi | Linkki selosteeseen; käyttöönoton tiivis kuvaus | Tietosuojaseloste; informointimalli asiakkaille | RP; YP |
| GDPR-REQ-012 | 15 | Pääsy tietoihin | Asiakas- ja käyttäjäkohtainen vienti | Pyyntöjen käsittely ja vastaaminen | KEH; RP |
| GDPR-REQ-013 | 17 | Poisto | Lopullinen poisto erillisellä roolilla; kaksi tilaa | Poikkeusten arviointi | KEH; RP |
| GDPR-REQ-014 | 18 | Rajoittaminen | Asiakkaan rajoitustila | Rajoituksen perusteen ja purun arviointi | KEH; RP |
| GDPR-REQ-015 | 19 | Ilmoitus vastaanottajille | Vientitapahtumat näkyvät lokissa | RP ilmoittaa itse viemiensä tietojen vastaanottajille | RP |
| GDPR-REQ-016 | 20 | Siirrettävyys | JSON- ja CSV-vienti | Soveltuvuuden arviointi | KEH; RP |
| GDPR-REQ-017 | 21, 22 | Vastustaminen; automaattiset päätökset | Rajoitus ja poisto; automaattisen kuittauksen ilmoitus ja peruutus | Vastustamisen arviointi | RP; KEH |
| GDPR-REQ-018 | 25(2) | Oletusarvoinen tietosuoja | Oletukset dokumentin 12 luvussa 4 | – | KEH |
| GDPR-REQ-019 | 30 | Seloste käsittelytoimista | Tietoinventaario lähtötietona | Selosteen laatiminen ja ylläpito | RP; YP |
| GDPR-REQ-020 | 32 | Käsittelyn turvallisuus ja palautettavuus | Tallennuksen suojaus; erilliset roolit; palautusmenettely | Turvatoimien kuvaus; palautusharjoitukset | SEC; YP |
| GDPR-REQ-021 | 33, 34 | Tietoturvaloukkaukset | Lokit ilman asiakastietoja; organisaatiokohtainen rajaus; pääsylokit | Loukkausmenettely | YP; RP |
| GDPR-REQ-022 | 35 | Vaikutustenarviointi | Lähtötiedot järjestelmästä | Tarvearvio ja tarvittaessa arviointi | RP; YP avustaa |
| GDPR-REQ-023 | 5(1)(e), 17, 32 | Varmuuskopiot ja poistojen pysyvyys | Rajattu säilytys; poistokirjanpito; uudelleenajo | Palautusohje; varmuuskopioajan ilmoittaminen | YP; KEH |
| GDPR-REQ-024 | 28, 44–49 | Käsittelijät ja siirrot | Yksi EU-alue; ei ulkoisia palveluja | Alikäsittelijäluettelo; siirtoarvio; kehitystyökalujen säännöt | YP |

### 2.2 Taulukko B: vaikutukset, vaihe, testi ja näyttö

| Tunniste | Tietomalli | API | Infrastruktuuri | Vaihe | Hyväksymiskriteeri | Dokumentaatio tai näyttö | Avoimet päätökset |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GDPR-REQ-001 | `clients` (03 luku 5.1), profiilieristys (20 luku 5.1) | 06 luvut 2–3, 11 | – | PROFILE-1/PRIV-04, PRIV-04/06/09, GUI | AT-01, AT-03, AT-16 | Skeemavalidaattori; kieltolistatestin tulos | OD-L-13 |
| GDPR-REQ-002 | – | – | Ei analytiikkapalveluja | GUI, PRIV-07-infra | AT-04 (f) | Dokumentti 14; selosteet | OD-L-02 |
| GDPR-REQ-003 | `distance_measurements` (03 luku 7) | 06 luku 6 | Ei karttapalveluja | PRIV-06, GPS (PRIV-06) | AT-06 | Sopimustesti; verkkoliikenteen tarkistus | OD-L-09 |
| GDPR-REQ-004 | Korjaussarakkeet mittauksessa; `source_distance_km` | 06 luvut 3–8 | – | PROFILE-1/PRIV-04, PRIV-06, PRIV-07, PRIV-03 | AT-11, AT-21 | Testitulokset | – |
| GDPR-REQ-005 | `organization_settings` (03 luku 10.1) | 06 luku 9 | Ajastetut funktiot | PRIV-07, PRIV-03, PRIV-03, PRIV-08/09/10, PRIV-08-infra | AT-13, AT-19 (f) | Asetukset; `retention_purge`-tapahtumat | OD-L-04 |
| GDPR-REQ-006 | Yhdistelmäviiteavaimet; `receipts` | Autorisointi jokaisella reitillä | Kuittisäiliö | Kaikki backend-vaiheet, PRIV-07-infra | AT-09, AT-20 | Eristystestien tulokset; säiliön asetukset | – |
| GDPR-REQ-007 | `privacy_events` (03 luku 11.1) | `GET /privacy/events` | Poistokirjanpidon säiliö | PRIV-10, PROFILE-1/PRIV-04, PRIV-08/09/10, PRIV-08-infra | AT-10 (f), AT-22 (c) | Tapahtumaloki; dokumentit 14–17 | – |
| GDPR-REQ-008 | – | – | – | PRIV-11 | Seloste sisältää perusteen jokaiselle tietoryhmälle | Käsittelytoimien seloste | OD-L-02 |
| GDPR-REQ-009 | Ei terveystietokenttiä; pituusrajat | Validointi (05 luku 10) | – | PROFILE-1/PRIV-04, GUI | AT-01, AT-03 | Skeema; käyttöliittymän ohjetekstit | OD-L-03 |
| GDPR-REQ-010 | Ei nimisarakkeita | `/privacy/clients/{id}/*` tunnisteella | – | PRIV-08/09/10 | AT-10 (a) | Prosessikuvaus (16 luku 1) | – |
| GDPR-REQ-011 | – | – | – | GUI, PRIV-11 | Linkki selosteeseen on asetuksissa; käyttöönoton teksti on paikallaan | Tietosuojaseloste | OD-L-01, OD-L-13 |
| GDPR-REQ-012 | – | 06 luku 10 | – | PRIV-08/09/10, GUI | AT-10 | Vientitiedoston rakenne (16 luku 2); tapahtumat | – |
| GDPR-REQ-013 | Erillinen poistorooli; ei CASCADE-poistoja | `POST /privacy/clients/{id}/erase` | Tallennuksen versioiden poisto | PRIV-10, PRIV-08/09/10, GUI, PRIV-07-infra | AT-12, AT-13 | `client_erased`-tapahtumat; poistovahvistus | OD-L-07 |
| GDPR-REQ-014 | `clients.restricted_at` ym. | `/restrict`, `/lift-restriction` | – | PROFILE-1/PRIV-04, PRIV-08/09/10, GUI | AT-12 (a–e) | Tapahtumat | – |
| GDPR-REQ-015 | – | – | – | PRIV-08/09/10 | AT-10 (f) | Tapahtumaloki; RP:n pyyntöluettelo | – |
| GDPR-REQ-016 | – | Vienti `format=json\|csv` | – | PRIV-08/09/10 | AT-10 (c) | Vientitiedosto | OD-L-02 |
| GDPR-REQ-017 | `visits.completion_source` | Automaattisen kuittauksen reitit | – | PRIV-03, GUI | AT-21 | Testitulokset | – |
| GDPR-REQ-018 | Oletusarvot (03 luku 10) | Omistajarajaus | Ei ulkoisia ilmoituksia | PRIV-03–PRIV-07, PROFILE-1, GPS, GUI | AT-09 (e), AT-24 | Testitulokset | – |
| GDPR-REQ-019 | – | – | – | PRIV-11 | Seloste on laadittu dokumentin 14 pohjalta | Seloste käsittelytoimista | OD-L-01 |
| GDPR-REQ-020 | Tietokantakyvykkyydet | – | Säiliö, avaimet, roolit, varmuuskopiot | PRIV-10, infra (PRIV-07, PRIV-08) | AT-17, AT-20, AT-24 (c) | Turvatoimien kuvaus; palautusharjoituksen kirjaus | – |
| GDPR-REQ-021 | Organisaatiotunniste jokaisella rivillä | – | Lokit ja niiden säilytys | PRIV-08-infra | AT-22 | Lokimääritykset; loukkausmenettely | OD-L-12 |
| GDPR-REQ-022 | – | – | – | PRIV-11 | Kirjallinen tarvearvio on tehty | Tarvearvio; 12 luku 9 | OD-L-09 |
| GDPR-REQ-023 | `privacy_events`; poistokirjanpito | – | Varmuuskopioiden säilytys; kirjanpidon säiliö | PRIV-08/09/10, PRIV-08-infra | AT-17, AT-18 | Palautusohje; harjoituksen kirjaus | OD-L-04, OD-A-14 |
| GDPR-REQ-024 | – | Ei ulkoisia kutsuja | Yksi alue; alikäsittelijät | PRIV-07-infra, GPS (PRIV-06), PRIV-11 | AT-04 (f); aluemääritys tarkistettu | Alikäsittelijäluettelo; AWS:n ehtojen versio | OD-L-10, OD-A-07 |

## 3. DPA-vaatimukset

### 3.1 Taulukko A

| Tunniste | Velvoite | Vaatimus | Tekninen ratkaisu | Organisatorinen menettely | Vastuu |
| --- | --- | --- | --- | --- | --- |
| DPA-REQ-001 | 28(3)(a) | Käsittely vain ohjeiden mukaan | Ei analytiikkaa; ei tuotantodataa kehitykseen | Ohjeet sopimuksessa; ylläpidon säännöt | YP |
| DPA-REQ-002 | 28(3) johdanto | Käsittelyn kohde ja tarkoitus rajattu | – | Sopimuksen liite dokumentista 14; muutosmenettely | YP; RP |
| DPA-REQ-003 | 28(3)(b) | Luottamuksellisuus | Ei yleistä pääkäyttäjää; nimetyt roolit; operaattorin toimien kirjaus | Salassapitositoumukset; pääsyoikeuksien katselmointi | YP; SEC |
| DPA-REQ-004 | 28(3)(c), 32 | Turvatoimet | Nykyiset ja dokumentin 17 kontrollit | Turvatoimien kuvaus | SEC; YP |
| DPA-REQ-005 | 28(2), 28(4) | Alikäsittelijät | Ei uusia ulkoisia palveluja ilman muutosta | Luettelo; muutosilmoitus; AWS:n luettelon seuranta | YP |
| DPA-REQ-006 | 28(3)(e) | Avustaminen rekisteröityjen oikeuksissa | Itsepalvelutoiminnot; operaattorin työkalu | Tukipyyntöjen käsittely | KEH; YP |
| DPA-REQ-007 | 28(3)(f), 33(2) | Avustaminen loukkauksissa | Organisaatiokohtainen rajaus; lokit | Ilmoitusmenettely ja yhteystiedot | YP |
| DPA-REQ-008 | 28(3)(f), 35 | Avustaminen vaikutustenarvioinnissa | – | Teknisen kuvauksen toimittaminen | YP |
| DPA-REQ-009 | 28(3)(g) | Palautus tai poisto päättyessä | Organisaation vienti ja päättämistyökalu; kirjanpito | Päättämisprosessi; poistovahvistus | KEH; YP |
| DPA-REQ-010 | 28(3)(h) | Näyttö ja auditoinnit | Tapahtumaloki RP:n luettavissa | Dokumentaation toimittaminen; auditointimenettely | YP |
| DPA-REQ-011 | 28(3)(c), 32 | Organisaatioeristys | Organisaatiotunniste, yhdistelmäviiteavaimet, autorisointi, tallennusavaimet | – | KEH; SEC |
| DPA-REQ-012 | 28(3)(a), 44–49 | Siirrot vain ohjeiden mukaan | Yksi EU-alue | Tukipyyntöjen sääntö; siirtoarvio | YP |
| DPA-REQ-013 | 28(10) | Roolien erottelu | Asiakasdata ja tilidata eri tauluissa | Ylläpitäjän omien käsittelyjen dokumentointi | YP |
| DPA-REQ-014 | 30(2) | Käsittelijän seloste | – | Selosteen laatiminen | YP |

### 3.2 Taulukko B

| Tunniste | Tietomalli | API | Infrastruktuuri | Vaihe | Hyväksymiskriteeri | Dokumentaatio tai näyttö | Avoimet päätökset |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DPA-REQ-001 | – | Ei ulkoisia kutsuja | Tuotannon ja kehityksen erottelu | GUI, PRIV-07-infra, PRIV-11 | AT-04 (f); kehitysympäristöllä ei ole tuotannon tunnuksia | Käsittelysopimus; ylläpidon ohje | OD-L-11 |
| DPA-REQ-002 | – | – | – | PRIV-11 | Liite vastaa dokumenttia 14 ja toteutettua skeemaa | Sopimuksen liite | OD-L-01, OD-L-02 |
| DPA-REQ-003 | Tietokantakyvykkyydet; `actor_kind` | Ei operaattorireittejä | Henkilökohtaiset tunnukset; hallintaloki | PRIV-10, PRIV-08/09/10, PRIV-08-infra | AT-24 | Pääsyoikeusluettelo; tapahtumaloki | – |
| DPA-REQ-004 | – | – | 17 luvut 5–8, 10 | infra (PRIV-07, PRIV-08), DOC-1 | Kuvaus on laadittu ja vastaa toteutusta | Turvatoimien kuvaus | – |
| DPA-REQ-005 | – | – | Palveluluettelo (17 luku 2) | PRIV-07-infra, PRIV-11 | Luettelo vastaa käytössä olevia palveluja | Alikäsittelijäluettelo; AWS:n ehtojen versio | OD-L-10 |
| DPA-REQ-006 | Poistorooli | 06 luku 10 | – | PRIV-08/09/10, GUI | AT-10, AT-12 | Toimintojen kuvaus (16) | – |
| DPA-REQ-007 | Organisaatiotunniste | – | Lokit; pääsylokit | PRIV-08-infra, PRIV-11 | AT-22; menettely on kirjattu | Loukkausmenettely | OD-L-12 |
| DPA-REQ-008 | – | – | – | PRIV-11 | Tekninen kuvaus on toimitettavissa | Dokumentit 12, 14, 17 | OD-L-09 |
| DPA-REQ-009 | `organization_offboarding` (03 luku 11.2) | `GET /privacy/organization/export` | Säiliön etuliitteen poisto; varmuuskopioiden vanheneminen | PRIV-10, PRIV-08/09/10, PRIV-08-infra | AT-14, AT-18 | Poistovahvistus; tapahtumat | OD-L-04, OD-L-11 |
| DPA-REQ-010 | `privacy_events` | `GET /privacy/events` | – | PRIV-08/09/10, GUI, PRIV-12/13 | AT-10 (f) | Tapahtumaloki; hyväksyntätestien tulokset | – |
| DPA-REQ-011 | `organization_id` ja yhdistelmäviiteavaimet (03 luku 13) | Organisaatio-otsake ja jäsenyystarkistus | Organisaatiokohtaiset avaimet | Kaikki tietomalli- ja backend-vaiheet | AT-09, AT-14 (d) | Eristystestien tulokset | – |
| DPA-REQ-012 | – | – | Aluemääritys | PRIV-07-infra, PRIV-11 | Kaikki resurssit ovat valitulla alueella | Infrastruktuurimäärittely; siirtoarvio | OD-L-10, OD-A-07 |
| DPA-REQ-013 | Nykyinen taulujako | – | – | PRIV-11 | Roolit on kirjattu tietoryhmittäin | Roolikuvaus | OD-L-01 |
| DPA-REQ-014 | – | – | – | PRIV-11 | Seloste on laadittu | Käsittelijän seloste | OD-L-01 |

## 4. Sujuvastin omat tietomallivaatimukset

Näiden peruste on Sujuvastin oma päätös (luonne SUJUVAST). Sarake
"Liittyy" kertoo GDPR-vaatimuksen, jota ne toteuttavat.

### 4.1 Taulukko A

| Tunniste | Liittyy | Vaatimus | Tekninen ratkaisu | Organisatorinen menettely | Vastuu |
| --- | --- | --- | --- | --- | --- |
| PRIV-DATA-001 | GDPR-REQ-001 | Vain tunniste ja alias | `clients`-taulun rakenne | Aliasohje | KEH |
| PRIV-DATA-002 | GDPR-REQ-001 | Ei osoitetta Alias-profiilissa | Profiilisääntö; kieltolista | – | KEH |
| PRIV-DATA-003 | GDPR-REQ-001 | Ei puhelinta eikä sähköpostia Alias-profiilissa | Profiilisääntö | – | KEH |
| PRIV-DATA-004 | GDPR-REQ-009 | Ei henkilötunnusta eikä terveystietoa | Ei kenttiä; aliaksen numeroraja | Ohje käyttäjille | KEH; RP |
| PRIV-DATA-005 | GDPR-REQ-010 | Ei nimen ja kutsumanimen rekisteriä | Vanhoja rivejä ei muunneta | – | KEH |
| PRIV-DATA-006 | GDPR-REQ-004 | Aliaksen muutos ei katkaise viittauksia | Viittaukset sisäisellä tunnisteella | – | KEH |
| PRIV-DATA-007 | GDPR-REQ-001 | Paikalla vain nimi ja linkitys | `places`-taulun rakenne | Ohje: ei osoitetta nimeen | KEH |
| PRIV-DATA-008 | GDPR-REQ-001 | Koti on pysähdyksen laji | `stop_kind = 'home'` | – | KEH |
| PRIV-DATA-009 | GDPR-REQ-003 | Ei koordinaatteja missään | Sopimuskielto; EXIF-poisto; lokisäännöt | Liitännäisten arviointi | KEH |
| PRIV-DATA-010 | GDPR-REQ-003 | Mittauksesta vain lopputulos | `distance_measurements` | – | KEH |
| PRIV-DATA-011 | GDPR-REQ-001 | Reitillä vain kokonaispituus | Pysähdysriveillä ei etäisyyttä | – | KEH |
| PRIV-DATA-012 | GDPR-REQ-004 | Toteutunut matka on tilannekuva | Arvojen kopiointi matkalle | – | KEH |
| PRIV-DATA-013 | GDPR-REQ-004 | Mitattu, arvioitu ja korjattu erotettavissa | `distance_source`, `source_distance_km` | – | KEH |
| PRIV-DATA-014 | GDPR-REQ-024 | Ei karttapalveluja | Ei integraatioita | Uuden palvelun muutosmenettely | KEH; YP |
| PRIV-DATA-015 | GDPR-REQ-006 | Kuitit yksityisessä tallennuksessa | Läpinäkymättömät avaimet; allekirjoitetut osoitteet | – | KEH; SEC |
| PRIV-DATA-016 | GDPR-REQ-004 | Summat vain kuluista | Raportit eivät lue kuitin summaa | – | KEH |
| PRIV-DATA-017 | GDPR-REQ-001, 009 | Vapaat tekstit perusteltuja ja rajattuja | Pituusrajat; rakenteiset valinnat | Ohje käyttäjille | KEH |
| PRIV-DATA-018 | GDPR-REQ-001 | Vienti sisältää vain tarvittavan | Kiinteä sarakeluettelo | – | KEH |
| PRIV-DATA-019 | GDPR-REQ-006 | Organisaatiotunniste ja yhdistelmäviiteavaimet | Yhteiset taulusäännöt | – | KEH |
| PRIV-DATA-020 | GDPR-REQ-020 | Tunnistautumista ja salausta ei muuteta | Vaiheiden vastuurajat | Security-linjan katselmointi | KEH; SEC |

### 4.2 Taulukko B

| Tunniste | Tietomalli | API | Infrastruktuuri | Vaihe | Hyväksymiskriteeri | Näyttö | Avoimet päätökset |
| --- | --- | --- | --- | --- | --- | --- | --- |
| PRIV-DATA-001 | 03 luku 5.1 | 06 luku 3 | – | PROFILE-1 | AT-01 | Skeemavalidaattori | OD-L-13 |
| PRIV-DATA-002 | 20 luku 5.1 | 06 luku 2 | – | PROFILE-1, PRIV-12 | AT-03 | Profiilieristystestit | – |
| PRIV-DATA-003 | 20 luku 5.1 | 06 luku 2 | – | PROFILE-1, PRIV-12 | AT-03 | Profiilieristystestit | – |
| PRIV-DATA-004 | 03 luku 5.1 | Aliaksen validointi | – | PROFILE-1/PRIV-04 | AT-01 (d) | Testitulokset | OD-L-03 |
| PRIV-DATA-005 | Vain lisäävät migraatiot | – | – | PRIV-04, PRIV-06, PRIV-07, PRIV-10, PROFILE-1 | AT-23 | Migraatiotestit | OD-A-19 |
| PRIV-DATA-006 | Viiteavaimet | `PATCH /clients/{id}` | – | PROFILE-1/PRIV-04 | AT-02 | Testitulokset | – |
| PRIV-DATA-007 | 03 luku 6.2 | 06 luku 5 | – | PRIV-06, GUI | AT-04 | Skeema | – |
| PRIV-DATA-008 | 03 luku 6.1 | `Stop.kind` | – | PRIV-06 | AT-04 (c), AT-05 (a) | Skeema | OD-A-09 |
| PRIV-DATA-009 | Ei sijaintisarakkeita | Kieltolista | Lokimääritykset | PRIV-06, PRIV-07, GPS (PRIV-06), PRIV-08-infra | AT-06, AT-20 (d–e), AT-22 | Sopimustesti; liikenteen tarkistus | OD-A-02 |
| PRIV-DATA-010 | 03 luku 7 | 06 luku 6 | – | PRIV-06, GPS (PRIV-06) | AT-06, AT-19 | Skeema | – |
| PRIV-DATA-011 | 03 luvut 6.3–6.4 | 06 luku 5 | – | PRIV-06, GUI | AT-05 (b) | Skeema | – |
| PRIV-DATA-012 | 03 luku 8.2 | 06 luku 7 | – | PRIV-06 | AT-08 | Testitulokset | – |
| PRIV-DATA-013 | 03 luku 8.2 | `distance_class`; kilometriraportti | – | PRIV-06, PRIV-04/06/09 | AT-07 | Testitulokset | OD-L-05 |
| PRIV-DATA-014 | – | Ei ulkoisia kutsuja | Palveluluettelo | GUI, GPS (PRIV-06), PRIV-07-infra | AT-04 (f) | Riippuvuusluettelo; liikenteen tarkistus | OD-A-02 |
| PRIV-DATA-015 | 03 luku 9.2 | 06 luku 8 | 17 luku 5 | PRIV-07, PRIV-03, PRIV-07, GUI, PRIV-07-infra | AT-20 | Säiliön asetukset | OD-A-11 |
| PRIV-DATA-016 | 03 luku 9.2 | Raporttireitit | – | PRIV-07, PRIV-04/06/09 | AT-15 | Testitulokset | – |
| PRIV-DATA-017 | Pituusrajat | 05 luku 10 | – | PROFILE-1/PRIV-04, PRIV-06, PRIV-07 | AT-01 (d), AT-03 | Validointitestit | OD-A-04, OD-A-17 |
| PRIV-DATA-018 | – | 06 luku 11 | Ei tallennettuja vientejä | PRIV-04/06/09, GUI | AT-16 | Vientitiedoston tarkistus | OD-A-03 |
| PRIV-DATA-019 | 03 luvut 4 ja 13 | Organisaatio-otsake | Avainrakenne | Kaikki tietomalli- ja backend-vaiheet | AT-09 | Eristystestit | – |
| PRIV-DATA-020 | Ei muutoksia tunnistautumisen tauluihin | Ei muutoksia tunnistautumisen reitteihin | – | Kaikki | Muutosluettelossa ei ole tiedostoja hakemistosta `carelog/security/` | Pull requestien tiedostoluettelot | OD-A-15 |

## 5. Kattavuustarkistus

| Tarkistus | Tulos |
| --- | --- |
| Jokaisella GDPR-REQ-, DPA-REQ- ja PRIV-DATA-vaatimuksella on vaihe | Kyllä |
| Jokaisella vaatimuksella on testattava kriteeri tai dokumentaatiokriteeri | Kyllä. Kriteeri on dokumentaatio vaatimuksilla GDPR-REQ-008, 011, 019, 022 ja DPA-REQ-002, 004, 005, 008, 013, 014, koska velvoite on organisatorinen. |
| Jokainen hyväksyntätesti AT-01–AT-24 liittyy vähintään yhteen vaatimukseen | Kyllä (dokumentti 10) |
| Jokainen toteutusvaihe (dokumentti 09) esiintyy vähintään yhdellä rivillä | Kyllä. PRIV-02 on koordinointivaihe eikä toteuta vaatimuksia. |
| Vaatimukset, joiden toteutus riippuu avoimesta oikeudellisesta päätöksestä | GDPR-REQ-005, 008, 009, 011, 013, 016, 019, 021–024; DPA-REQ-001, 002, 005, 007–009, 012–014 |

## 6. Matriisin ylläpito

- Vaihe, joka toteuttaa rivin, lisää loppuraporttiinsa rivin tunnisteen
  ja testin tuloksen.
- PRIV-12/13 kokoaa tulokset tähän dokumenttiin uuteen sarakkeeseen
  "Tila" (toteutettu ja testattu, toteutettu osittain, avoin).
- Rivi merkitään toteutetuksi vasta, kun testi on ajettu ja läpäisty.
  Organisatoriset rivit merkitään, kun asiakirja on hyväksytty
  (dokumentti 19).
- Toteutettu rivi ei tarkoita, että velvoite on oikeudellisesti
  täytetty.

## 7. Toteutustilanne 14.12.2026 (PRIV-GDPR-01)

Luokat ovat samat kuin dokumentin 14 luvussa 7. "Laki" tarkoittaa
GDPR:n velvoitetta. "Oma" tarkoittaa Sujuvastin omaa, tiukempaa
arkkitehtuurivaatimusta.

| Velvoite | Laki / oma | Tila | Puute | Vaihe |
| --- | --- | --- | --- | --- |
| 5(1)(c) minimointi | Laki | PLANNED | Nimimallin tunnistekentät ovat käytössä, kutsumanimimalli on suljettu | SEC-V1-05 + X3 |
| 5(1)(e) säilytyksen rajoittaminen | Laki | PLANNED | liiketoimintatiedoille ei ole säilytysaikoja eikä poistoa | PRIV-GDPR-05 |
| 12–14 informointi | Laki | PLANNED | ei tietosuojaselostetta | GUI-PUBLIC-03A/B |
| 15 pääsy | Laki | PLANNED | ei kartoitus- eikä vientipalvelua | PRIV-GDPR-03 |
| 16 oikaisu | Laki | VERIFIED (osin) | muokkaus on olemassa, mutta muistiinpanohistoria säilyttää vanhan sisällön | PRIV-GDPR-03/04 |
| 17 poisto | Laki | PLANNED | vain arkistointi | PRIV-GDPR-04 |
| 18 rajoittaminen | Laki | PLANNED | ei merkintää eikä backend-suodatusta | PRIV-GDPR-05 |
| 20 siirrettävyys | Laki (soveltuvuus arvioitava) | PLANNED | soveltuvuus avoin | PRIV-GDPR-02/03 |
| 25 sisäänrakennettu tietosuoja | Laki | IMPLEMENTED (osin) | organisaatioeristys ja profiiliportti ovat käytössä, salaus on suljettu | SEC-V1-05 |
| 30 seloste käsittelytoimista | Laki (soveltuvuus arvioitava) | PLANNED | – | PRIV-GDPR-02 |
| 32 turvallisuus, riskiperusteinen | Laki | VERIFIED (tunnistautuminen, eristys, TLS), PLANNED (audit) | audit-loki puuttuu | PRIV-GDPR-08 / SEC-AUTO-01 vaihe 5 |
| Liiketoimintakenttien sovellustason salaus | **Oma** | IMPLEMENTED, portti kiinni | ei kytketty palveluihin | SEC-V1-05 |
| 33–34 loukkaukset | Laki | PLANNED | ei toimintamallia | PRIV-GDPR-08 |
| 35 DPIA | Laki (tarve todennäköinen) | PLANNED | dokumentti 21 | PRIV-GDPR-02 |
| 28 käsittelijä ja DPA | Laki | PLANNED | ei DPA:ta, AWS:n DPA hyväksymättä | PRIV-GDPR-07 |
| 44–49 siirrot | Laki | UNKNOWN | AWS:n tukipalvelut ja alikäsittelijät selvittämättä | PRIV-GDPR-07 |
