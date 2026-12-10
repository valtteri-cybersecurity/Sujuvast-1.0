# 10 – Testaus- ja hyväksyntäsuunnitelma

> **Päivitetty, revisio 2 (10.12.2026):** nykyinen henkilöasiakasrakenne
> säilyy Nimimallina ja Alias-malli rakennetaan rinnalle. Muutokset:
> `20-revision-2-profile-architecture.md`. Ristiriidassa dokumentti 20 on
> voimassa.

Laadittu 10.12.2026. Tulevien toteutusvaiheiden testausvaatimukset.
Tässä vaiheessa ei kirjoitettu eikä ajettu yhtään testiä.

## 1. Testauksen tasot

| Taso | Missä | Mitä todentaa |
| --- | --- | --- |
| Skeematestit | `tests/test_postgres_schema.py`, `test_postgres_permissions.py` | Taulut, sarakkeet, rajoitteet ja oikeudet vastaavat dokumenttia 03 |
| Palvelutestit | `tests/test_*.py` | Validointi, autorisointi, transaktiot oikeaa PostgreSQL:ää vasten |
| API-testit | `tests/api/` | Sopimukset (dokumentti 06), statuskoodit, tuntemattomien kenttien hylkäys |
| Eristystestit | `tests/test_organization_isolation.py` | Kahden organisaation välinen eristys jokaiselle uudelle resurssille |
| Frontendin yksikkötestit | `CareLog-GUI/tests/unit/` | Säännöt, gatewayt, lomakkeet |
| Frontendin selaintestit | `CareLog-GUI/tests/browser/` | Näkymät kuudella hyväksytyllä mobiilikoolla |
| Migraatiotestit | `tests/test_postgres_migrate.py` | Migraatiot tyhjään ja täytettyyn tietokantaan |
| Infrastruktuurin tarkistukset | Käsin tai skriptillä kehitysympäristössä | S3-säännöt, roolit, lokit |
| Palautusharjoitus | Kehitysympäristö | Varmuuskopiosta palautus ja poistojen uudelleenajo |

Säännöt:

- Testidata on synteettistä. Testeissä ei käytetä oikeita nimiä,
  osoitteita, kuitteja eikä sijainteja.
- Jokainen käyttäytymisen muutos saa regressiotestin.
- Kohdennetut testit ajetaan ennen koko sarjaa.
- Testejä ei heikennetä toteutusvirheen piilottamiseksi.
- Ajamatonta testiä ei raportoida läpäistyksi.
- Tunnistautumisen ja salauksen testeihin (`tests/security/`,
  `tests/api/test_auth_*`) ei kosketa, paitsi kun muuttuva AAD-profiili
  on niissä esimerkkinä (08 luku 7, Security-agentti).

## 2. Hyväksyntätestit

Jokaisella testillä on tunniste, todennettava vaatimus, vaihe, jossa se
toteutetaan, ja läpäisykriteeri. "Kaksi organisaatiota" tarkoittaa
testijärjestelyä, jossa organisaatioilla A ja B on omat ylläpitäjänsä ja
työntekijänsä.

### AT-01 – asiakkaan lisääminen ilman oikeaa nimeä tai osoitetta

| Asia | Sisältö |
| --- | --- |
| Vaatimus | PRIV-DATA-001–004; GDPR-REQ-001 |
| Vaihe | PROFILE-1/PRIV-04, GUI |
| Testi | (a) `POST /clients` rungolla `{"alias": "Asiakas A"}` palauttaa 201. (b) Tietokantarivillä on vain dokumentin 03 luvun 5.1 sarakkeet. (c) Sama pyyntö kentällä `first_name`, `street_address`, `phone` tai `email` palauttaa 422. (d) Alias, jossa on yli neljä numeroa, `@` tai ohjausmerkki, palauttaa 422. (e) Sama alias eri kirjainkoolla palauttaa 409. (f) Lomakkeella ei ole nimi-, osoite-, puhelin- eikä sähköpostikenttää. |
| Läpäisy | Kaikki kohdat |

### AT-02 – aliaksen muuttaminen historiatietoja rikkomatta

| Asia | Sisältö |
| --- | --- |
| Vaatimus | PRIV-DATA-006; GDPR-REQ-004 |
| Vaihe | PROFILE-1/PRIV-04 |
| Testi | Luodaan Alias-asiakas, kaksi toteutunutta käyntiä, reittipohja, matka ja kulu. Muutetaan kutsumanimi. (a) Käyntien, matkojen, reittipohjien ja kulujen rivit ovat tavu tavulta ennallaan. (b) Raportti samalta jaksolta antaa samat summat ja näyttää uuden nimen. (c) Vanhaa nimeä ei löydy mistään taulusta, eikä kumpaakaan selväkielisenä. |
| Läpäisy | Kaikki kohdat |

### AT-03 – Alias-profiilin kenttäeristys

| Asia | Sisältö |
| --- | --- |
| Vaatimus | PRIV-DATA-001–003, 017; GDPR-REQ-001 |
| Vaihe | PROFILE-1, PRIV-12 |
| Testi | (a) Alias-profiilin skeemoissa ei ole kieltolistan kenttiä (05 luku 6.3). (b) Alias-asiakkaan GET-vastaukset, raportit ja vienti eivät sisällä niitä. (c) Nimi- tai osoitekentän kirjoitus Alias-riville hylätään. (d) Nimimallin asiakkaan luonti tuotantotilassa hylätään. (e) Nimimallin nykyiset testit menevät läpi. |
| Läpäisy | Kaikki kohdat |

### AT-04 – osoitteettomat paikat

| Asia | Sisältö |
| --- | --- |
| Vaatimus | PRIV-DATA-007, 008, 014 |
| Vaihe | PRIV-06, GUI |
| Testi | (a) `POST /places` nimellä onnistuu. (b) Kenttä `address`, `latitude` tai `place_id_external` palauttaa 422. (c) Nimi "Koti" palauttaa 422. (d) Päällekkäinen nimi palauttaa 409. (e) Paikan lisäys käyttöliittymässä kysyy vain nimen. (f) Frontend ei tee yhtään verkkopyyntöä muualle kuin omaan rajapintaan ja kuittitallennukseen (selaintesti, pyyntöjen sieppaus). |
| Läpäisy | Kaikki kohdat |

### AT-05 – reittipohjien luominen ja käyttäminen

| Asia | Sisältö |
| --- | --- |
| Vaatimus | PRIV-DATA-011, 012 |
| Vaihe | PRIV-06, GUI |
| Testi | (a) Asiakkaan luonti luo Kotikäynti-reitin (koti → asiakas → koti) oletukseksi. (b) Reitti koti → asiakas → paikka → asiakas → koti kokonaispituudella 11,80 km tallentuu yhtenä lukuna; pysähdysriveillä ei ole etäisyyssaraketta. (c) Yksi pysähdys tai kolmetoista pysähdystä palauttaa 422. (d) Pysähdysten muutos ilman pituutta tyhjentää pituuden. (e) Kopio ei peri pituutta. (f) Oletusreitin arkistointi palauttaa 409. (g) Oma reitti ilman asiakasta onnistuu. (h) Reittipohja valitaan käynnille ja itsenäiselle matkalle. |
| Läpäisy | Kaikki kohdat |

### AT-06 – GPS-koordinaattien puuttuminen

| Asia | Sisältö |
| --- | --- |
| Vaatimus | PRIV-DATA-009, 010; GDPR-REQ-003 |
| Vaihe | PRIV-06, GPS (PRIV-06) |
| Testi | (a) `POST /distance-measurements` kentällä `latitude`, `longitude`, `points`, `accuracy` tai `speed` palauttaa 422. (b) Kieltolistatesti kattaa kaikki skeemat. (c) Mobiilisovelluksen mittauksen aikana ja jälkeen siepattu verkkoliikenne ei sisällä liukulukupareja, jotka vastaavat syötettyjä testisijainteja. (d) Paikallinen tallennus mittauksen aikana sisältää vain dokumentin 03 luvun 7.2 kentät. (e) Sovelluksen lokit eivät sisällä sijainteja. (f) Tietokannassa ei ole saraketta, jonka nimi sisältää `lat`, `lon`, `coord` tai `geo`. |
| Läpäisy | Kaikki kohdat |

### AT-07 – GPS-mittausten ja tallennettujen etäisyyksien erottaminen

| Asia | Sisältö |
| --- | --- |
| Vaatimus | PRIV-DATA-013 |
| Vaihe | PRIV-06, PRIV-04/06/09, GUI |
| Testi | Luodaan neljä matkaa: mitattu, reittipohjasta, mitattu ja korjattu, käsin kirjattu. (a) `distance_class` on vastaavasti `measured`, `template`, `corrected`, `manual`. (b) Kilometriraportin `measured_distance_km` sisältää vain ensimmäisen ja `estimated_distance_km` kolme muuta; niiden summa on `distance_km`. (c) Lähde `gps` ilman mittausta ja lähde `manual` mittauksella hylätään tietokannassa. (d) Mittauksen `distance_m` ei muutu korjauksessa. |
| Läpäisy | Kaikki kohdat |

### AT-08 – historiallisten matkatietojen eheys

| Asia | Sisältö |
| --- | --- |
| Vaatimus | PRIV-DATA-012 |
| Vaihe | PRIV-06 |
| Testi | Tallennetaan matka reittipohjasta (10,60 km). Sen jälkeen (a) pohjan pituus muutetaan, (b) pohjan pysähdykset muutetaan, (c) pohja arkistoidaan, (d) pysähdyksenä ollut paikka nimetään uudelleen, (e) mittausta korjataan. Jokaisen jälkeen matkan `distance_km`, `source_distance_km` ja pysähdysten tunnisteet ovat ennallaan ja `visits.distance_km` on sama kuin matkalla. |
| Läpäisy | Kaikki kohdat |

### AT-09 – organisaatiokohtainen eristys

| Asia | Sisältö |
| --- | --- |
| Vaatimus | PRIV-DATA-019; GDPR-REQ-006; DPA-REQ-011 |
| Vaihe | Jokainen BE-vaihe omille resursseilleen |
| Testi | Kaksi organisaatiota. Jokaiselle uudelle resurssille (asiakashinta, paikka, reittipohja, mittaus, matka, kuitti, asetukset, tietosuojatoiminnot, tapahtumaloki): (a) A:n jäsen ei saa B:n riviä listassa eikä tunnisteella (404). (b) A:n rivi ei voi viitata B:n riviin: palvelu hylkää ja suora SQL-lisäys rikkoo yhdistelmäviiteavaimen. (c) A:n kuitin latausosoitetta ei saa B:n istunnolla. (d) A:n vienti ei sisällä B:n rivejä. (e) Työntekijä ei näe toisen työntekijän mittauksia, matkoja eikä kuitteja. |
| Läpäisy | Kaikki kohdat jokaiselle resurssille |

### AT-10 – tietojen tarkastus ja vienti

| Asia | Sisältö |
| --- | --- |
| Vaatimus | GDPR-REQ-010, 012, 016; DPA-REQ-006 |
| Vaihe | PRIV-08/09/10, GUI |
| Testi | (a) Asiakkaan vienti sisältää täsmälleen ne rivit, joilla on asiakkaan tunniste tai jotka viittaavat sen käynteihin (täsmäytys SQL-laskentaan tauluittain). (b) Vienti ei sisällä toisen asiakkaan rivejä. (c) JSON on koneluettava ja CSV-paketti avautuu taulukkolaskennassa. (d) Käyttäjän oman viennin sisältö vastaa dokumenttia 16. (e) Organisaation vienti kattaa kaikki liiketoimintataulut ja kuittien luettelon. (f) Jokainen vienti tuottaa tapahtumarivin. (g) Työntekijä saa 403 asiakas- ja organisaatioviennistä. |
| Läpäisy | Kaikki kohdat |

### AT-11 – tietojen oikaiseminen

| Asia | Sisältö |
| --- | --- |
| Vaatimus | GDPR-REQ-004 |
| Vaihe | PROFILE-1/PRIV-04, PRIV-06, PRIV-07 |
| Testi | Jokainen käyttäjän syöttämä tieto voidaan korjata: alias, paikan ja reitin nimi, palvelun nimi, toteutuneen käynnin päivä, kesto ja hinta (`POST /visits/{id}/correct`), matkan kilometrit, mittauksen korjaus, kulun ja kuitin tiedot, muistiinpano. Korjaus näkyy raportissa ja viennissä. Toisen työntekijän tietoa ei voi korjata ilman admin-roolia. |
| Läpäisy | Jokainen kenttä |

### AT-12 – poistaminen ja käsittelyn rajoittaminen

| Asia | Sisältö |
| --- | --- |
| Vaatimus | GDPR-REQ-013, 014 |
| Vaihe | PRIV-08/09/10, GUI |
| Testi | Rajoitus: (a) rajoitettu asiakas ei näy listoissa, valikoissa, haussa eikä asiakaskohtaisissa raporttiriveissä; (b) sille ei voi luoda käyntiä eikä reittiä (409); (c) summat säilyvät; (d) tiedot säilyvät tietokannassa ja ovat adminin vietävissä; (e) rajoituksen poisto palauttaa näkyvyyden. Poisto tilassa `full`: (f) yhdessäkään taulussa ei ole riviä asiakkaan tunnisteella eikä sen käynteihin viittaavaa riviä; (g) kuittitiedostojen kaikki versiot on poistettu tallennuksesta; (h) tapahtumarivi on kirjoitettu ilman aliasta; (i) väärä vahvistusalias palauttaa 422. Arkistointi: (j) arkistoitu asiakas on edelleen tietokannassa, eikä arkistointia raportoida poistona. |
| Läpäisy | Kaikki kohdat |

### AT-13 – säilytysvelvoitteiden huomioiminen

| Asia | Sisältö |
| --- | --- |
| Vaatimus | GDPR-REQ-005, 013 |
| Vaihe | PRIV-08/09/10 |
| Testi | (a) Poisto tilassa `retain_financial_records` säilyttää dokumentin 16 luvussa 4 luetellut rivit ja poistaa muut; vastaus luettelee molemmat. (b) Rajoitus syyllä `legal_retention` estää poiston (409). (c) Säilytysajo ei poista mitään, kun säilytysaika on NULL. (d) Asetetulla säilytysajalla ajo poistaa vain rajaa vanhemmat rivit ja kirjoittaa tapahtuman. (e) Kuittia, johon säilytysvelvoite kohdistuu, ei voi poistaa käyttöliittymästä (409). |
| Läpäisy | Kaikki kohdat |

### AT-14 – organisaation hallittu poistaminen

| Asia | Sisältö |
| --- | --- |
| Vaatimus | DPA-REQ-009, 011 |
| Vaihe | PRIV-08/09/10, PRIV-08-infra |
| Testi | Kaksi organisaatiota. A päätetään operaattorin työkalulla. (a) Tilat etenevät järjestyksessä; poistovaihe ei käynnisty ennen vientiä tai sen ohitusta. (b) `legal_hold` estää poistovaiheen. (c) Poiston jälkeen yhdessäkään liiketoimintataulussa ei ole A:n rivejä eikä tallennuksessa A:n etuliitteellä olevia objekteja tai versioita. (d) B:n rivimäärät ja objektit ovat tavulleen ennallaan. (e) Käyttäjätili, jolla on jäsenyys myös B:ssä, säilyy. (f) Tapahtumarivit ja kirjanpitomerkintä ovat olemassa. (g) Keskeytetty poisto voidaan jatkaa. |
| Läpäisy | Kaikki kohdat |

### AT-15 – kuittien ja kulujen eheys

| Asia | Sisältö |
| --- | --- |
| Vaatimus | PRIV-DATA-016 |
| Vaihe | PRIV-07, GUI |
| Testi | (a) Kuitti ilman kulua ei muuta yhtään raportin summaa. (b) Kulun luonti kuitista kasvattaa summaa kerran. (c) Kahden kuitin linkitys samaan kuluun ei muuta summaa. (d) Jo linkitetyn kuitin linkitys toiseen kuluun palauttaa 409. (e) Kuitin poisto ei poista kulua; kulun poistoa ei ole. (f) Ristiriitainen käynti- tai matkalinkitys palauttaa 409. (g) Summaero näytetään huomautuksena eikä muuta tietoja. |
| Läpäisy | Kaikki kohdat |

### AT-16 – raporttien ja vientien yhdenmukaisuus

| Asia | Sisältö |
| --- | --- |
| Vaatimus | PRIV-DATA-018; GDPR-REQ-001 |
| Vaihe | PRIV-04/06/09, GUI |
| Testi | Synteettinen jakso, jossa on käyntejä, itsenäisiä matkoja ja kuluja. (a) Vientitiedoston summat ovat samat kuin raporttireittien summat samalla jaksolla ja samalla roolilla. (b) Tiedoston sarakkeet ovat täsmälleen dokumentin 06 luvun 11 sarakkeet. (c) Tiedostossa ei ole sisäisiä tunnisteita, muistiinpanoja, kuvauksia eikä sähköpostiosoitteita. (d) Työntekijän vienti sisältää vain omat rivit. (e) Näytön luvut vastaavat rajapinnan lukuja. (f) Palvelimelle ei jää tiedostoa. |
| Läpäisy | Kaikki kohdat |

### AT-17 – varmuuskopiosta palauttaminen

| Asia | Sisältö |
| --- | --- |
| Vaatimus | GDPR-REQ-020, 023 |
| Vaihe | PRIV-08-infra |
| Testi | Palautusharjoitus kehitysympäristössä synteettisellä datalla: (a) tietokanta palautuu ja migraatiotila on ehjä; (b) kuittien metatiedot ja tiedostot täsmäävät tai erot raportoidaan; (c) sovellus ei avaudu käyttäjille ennen uudelleenajon valmistumista; (d) menettely on kirjattu ja toistettavissa ohjeesta. |
| Läpäisy | Kaikki kohdat |

### AT-18 – poistettujen tietojen uudelleenaktivoitumisen esto

| Asia | Sisältö |
| --- | --- |
| Vaatimus | GDPR-REQ-023; DPA-REQ-009 |
| Vaihe | PRIV-08/09/10, PRIV-08-infra |
| Testi | Otetaan varmuuskopio. Poistetaan asiakas, kuitti ja organisaatio. Palautetaan varmuuskopio. Ajetaan uudelleenajo. (a) Poistetut asiakas, kuitti ja organisaatio on poistettu uudelleen. (b) Rajoitus, joka asetettiin varmuuskopion jälkeen, on voimassa. (c) Uudelleenajo on toistettava: toinen ajo ei muuta mitään. (d) Uudelleenajosta on tapahtumarivi. (e) Poistettujen kuittien objektiversiot eivät ole palautuneet. |
| Läpäisy | Kaikki kohdat |

### AT-19 – mittauksen idempotenssi, keskeytys ja offline

| Asia | Sisältö |
| --- | --- |
| Vaatimus | PRIV-DATA-010 |
| Vaihe | PRIV-06, GPS (PRIV-06) |
| Testi | (a) Sama mittaus lähetettynä kahdesti luo yhden rivin (201, sitten 200). (b) Sama tunniste eri arvoilla palauttaa 409. (c) Kaksi samanaikaista lähetystä luo yhden rivin. (d) Sovelluksen sulkeminen kesken mittauksen jättää tilan `interrupted` ja kertyneen matkan; mittaus lähetetään laadulla `incomplete`. (e) Ilman verkkoa lopetettu mittaus lähtee yhteyden palattua. (f) Irrallinen mittaus poistuu siivousajossa määräajan jälkeen. (g) Samaa mittausta ei voi liittää kahteen matkaan. |
| Läpäisy | Kaikki kohdat |

### AT-20 – kuittitiedostojen suojaus ja metatiedot

| Asia | Sisältö |
| --- | --- |
| Vaatimus | PRIV-DATA-009, 015; GDPR-REQ-006 |
| Vaihe | PRIV-07, GUI, PRIV-07-infra |
| Testi | (a) Tiedostoa ei saa ilman allekirjoitettua osoitetta. (b) Osoite vanhenee. (c) Latausosoite hyväksyy vain ilmoitetun tyypin, koon ja tiivisteen. (d) JPEG, jossa on EXIF-lohko, hylätään vahvistuksessa ja objekti poistetaan. (e) Sovelluksen lähettämässä kuvassa ei ole EXIF-tietoja, kun lähde sisältää sijainnin. (f) Tallennusavain ei sisällä tiedostonimeä, aliasta eikä käyttäjän tunnistetta. (g) Muu tiedostotyyppi tai yli 10 MiB hylätään. (h) Osoitteet eivät näy lokeissa. |
| Läpäisy | Kaikki kohdat |

### AT-21 – automaattinen kuittaus

| Asia | Sisältö |
| --- | --- |
| Vaatimus | GDPR-REQ-004, 017 |
| Vaihe | PRIV-03, GUI |
| Testi | (a) Käynti kuittautuu, kun suunniteltu päättymisaika ja viive on ohitettu, ei aiemmin. (b) Asetus NULL estää kuittauksen. (c) Käynti ilman kellonaikaa ei kuittaudu. (d) Automaattinen kuittaus ei luo matkaa, ja `distance_km` jää arvoon NULL. (e) `completion_source = 'auto'`, ja ilmoitus näkyy, kunnes se kuitataan. (f) Käyttäjä voi palauttaa käynnin suunnitelluksi tai perutuksi. (g) Ajo on toistettava. |
| Läpäisy | Kaikki kohdat |

### AT-22 – lokit ja virheilmoitukset

| Asia | Sisältö |
| --- | --- |
| Vaatimus | GDPR-REQ-001, 021; PRIV-DATA-009 |
| Vaihe | Jokainen BE-vaihe, INF-2 |
| Testi | Ajetaan API-testisarja lokien kaappauksella ja tunnistettavilla synteettisillä arvoilla (alias, paikan nimi, muistiinpano, myyjä, allekirjoitettu osoite). (a) Yksikään arvo ei esiinny lokeissa. (b) Virhevastaukset eivät toista syötettä. (c) `privacy_events` ei sisällä aliaksia eikä vapaata tekstiä. (d) Ajastettujen funktioiden lokit sisältävät vain lukumääriä ja tunnisteita. |
| Läpäisy | Kaikki kohdat |

### AT-23 – migraatiot

| Asia | Sisältö |
| --- | --- |
| Vaatimus | PRIV-DATA-005, 006 |
| Vaihe | PRIV-04, PRIV-06, PRIV-07, PRIV-10, PROFILE-1 |
| Testi | (a) Kaikki migraatiot tyhjään tietokantaan: lopputulos vastaa dokumenttia 03. (b) v022-tilainen tietokanta synteettisillä riveillä: yhdenkään olemassa olevan rivin sisältö ei muutu, tunnisteet ja viiteavaimet ennallaan, vanhat sarakkeet ja taulut tallella. |
| Läpäisy | Kaikki kohdat |

### AT-24 – tietosuojatoimintojen erillisyys ja roolit

| Asia | Sisältö |
| --- | --- |
| Vaatimus | GDPR-REQ-018; DPA-REQ-003 |
| Vaihe | GUI, PRIV-08/09/10, PRIV-10 |
| Testi | (a) Työntekijälle Tiedot ja tietosuoja -osio ei näy, ja reitit palauttavat 403. (b) Päivittäisissä näkymissä (etusivu, käyntilomakkeet, asiakaslista) ei ole tietosuojatoimintoja. (c) Sovellusroolilla tehty `DELETE FROM clients` epäonnistuu oikeuksien puutteeseen. (d) Organisaation poistolle ei ole API-reittiä. (e) Käyntilomakkeen vaiheiden määrä ei ole kasvanut nykyisestä. |
| Läpäisy | Kaikki kohdat |

## 3. Kattavuus tehtävänannon hyväksyntäalueisiin

| Vaadittu alue | Testi |
| --- | --- |
| Asiakkaan lisääminen ilman oikeaa nimeä tai osoitetta | AT-01 |
| Aliaksen muuttaminen historiatietoja rikkomatta | AT-02 |
| Tarpeettomien tietokenttien poistuminen rajapinnoista | AT-03 |
| Osoitteettomien Paikkojen käsittely | AT-04 |
| Reittipohjien luominen ja käyttäminen | AT-05 |
| GPS-koordinaattien puuttuminen API-pyynnöistä | AT-06 |
| GPS-mittausten ja tallennettujen etäisyyksien erottaminen | AT-07 |
| Historiallisten matkatietojen eheys | AT-08 |
| Organisaatiokohtainen tietojen eristäminen | AT-09 |
| Tietojen tarkastus- ja vientitoiminnot | AT-10 |
| Tietojen oikaiseminen | AT-11 |
| Tietojen poistaminen ja käsittelyn rajoittaminen | AT-12 |
| Säilytysvelvoitteiden huomioiminen | AT-13 |
| Organisaation tietojen hallittu poistaminen | AT-14 |
| Kuittien ja kulujen välinen eheys | AT-15 |
| Raporttien ja Excel-vientien yhdenmukaisuus | AT-16 |
| Varmuuskopioista palauttaminen | AT-17 |
| Poistettujen tietojen tahattoman uudelleenaktivoitumisen estäminen | AT-18 |

Testit AT-19–AT-24 täydentävät näitä.

## 4. Vaiheiden valmistumisen yleiset ehdot

Jokainen vaihe (dokumentti 09) on valmis vasta, kun:

1. vaiheen hyväksyntätestit menevät läpi;
2. koko backend-testisarja ja frontendin testit menevät läpi tai
   vaiheeseen liittymättömät virheet on raportoitu erikseen;
3. projektin laatutarkistukset on ajettu;
4. vaihe ei ole muuttanut tiedostoja vastuualueensa ulkopuolelta;
5. loppuraportissa on muutokset, testitulokset, avoimet asiat ja
   GO/NO-GO.

## 5. Mitä testit eivät osoita

Hyväksyntätestien läpäisy osoittaa, että toteutus vastaa tätä
suunnitelmaa. Se ei osoita, että käsittely on lainmukaista, että
käsittelyperusteet ovat oikeat, että säilytysajat ovat oikeat tai että
järjestelmä on turvallinen. Ne arvioidaan erikseen (dokumentti 19).
