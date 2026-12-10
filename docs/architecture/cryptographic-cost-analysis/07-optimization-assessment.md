# 07 – Optimointien arviointi

Laadittu 10.12.2026, commit `1103859`. Luvut: `measurements/cost-model.json`
ja `measurements/opt-breakdown.json`.

Yksikään tämän dokumentin ehdotus ei ole toteutuslupa. Kaikki
liiketoimintakenttien salausta koskevat säästöt ovat **arvioita**, koska
salausta ei ole toteutettu (`01` luku 3.1).

## 1. Vertailutapaukset

Jokaisen optimoinnin kustannus on laskettu kahdelle tapaukselle. Säästö on
laskettu **yksin toteutettuna** optimoimattomaan lähtötilanteeseen nähden.

| Tunnus | Tapaus | Lähtökustannus |
| --- | --- | --- |
| **V1** | Sujuvast 1.0: 1 organisaatio, normaali kuorma, Alias-malli, alias salattu (skenaario S3a) | 2,23 USD/kk, josta pyynnöt 0,23 |
| **V2** | Sujuvast 2.0: 1 000 organisaatiota, normaali kuorma, Nimimalli (skenaario S4a) | 543,42 USD/kk, josta pyynnöt 541,42 |

Säästöprosentti on osuus tapauksen kokonaiskustannuksesta.

## 2. Yhteenveto

| Tunnus | Optimointi | V1 säästö USD/kk | V2 säästö USD/kk | Turvallisuusriski | Suositus |
| --- | --- | ---: | ---: | --- | --- |
| OPT-01 | Kaksi pääavainta, ei lisäavaimia ilman vaatimusta | 3,00 (vältetty) | 3,00 (vältetty) | Ei | **ACCEPT** |
| OPT-01b | Yksi avain tai käyttämättömän käyttötarkoituksen avain pois | 1,00 | 1,00 | Kyllä | **REJECT** |
| OPT-02 | Vain näkymän tarvitsemat kentät puretaan | 0,03 | 79,38 | Ei, pienentää altistusta | **ACCEPT** |
| OPT-03 | Kirjekuori avataan kerran pyyntöä kohden | 0,08 | 94,46 | Vähäinen | **ACCEPT** |
| OPT-04 | Numeeriset raportit ilman asiakasidentiteettejä | 0,00 | 4,10 | Ei, pienentää altistusta | **ACCEPT** |
| OPT-05 | Kapeat API-vastaukset, sivutus, ei päällekkäisiä hakuja | 0,07 | 171,00 | Ei | **ACCEPT** |
| OPT-06 | GPS-laskenta laitteessa, vain yhteenveto tallennetaan | Vältetty | Vältetty | Ei | **ACCEPT** |
| OPT-07 | Hierarkkinen avainhallinta | < 0,05 | Noin 190 | Kohtalainen | **DEFER** (2.0) |
| OPT-08 | DEK-välimuisti pyyntöjen välillä | < 0,05 | 30–100 | Merkittävä | **REJECT** |
| OPT-09 | Ylläpito-operaatioiden ajoitus | 0 | 0 | Ei | **ACCEPT** (ei muutosta vaatimuksiin) |
| OPT-10 | Kustannusten väärinkäytön estäminen | Rajaa piikin | Rajaa piikin | Ei | **ACCEPT** |
| OPT-11 | Ryhmitetyt kirjekuoret (nimi, yhteystiedot) | 0 | 82,24 (OPT-02–05:n jälkeen) | Vähäinen, vaatii hyväksynnän | **INVESTIGATE** |
| OPT-12 | Avainkierron mekanismin valinta | 0–3,50 | 0–3,50 | Riippuu päätöksestä | **INVESTIGATE** |
| OPT-13 | Kiinteähintaisten lisäpalvelujen välttäminen | 8–20 (vältetty) | 8–20 (vältetty) | Ei | **ACCEPT** |

OPT-02–OPT-05 yhdessä: V1 2,23 → 2,05 USD/kk (−0,18 USD, −8 %),
V2 543,42 → 194,47 USD/kk (−348,95 USD, −64 %).

## 3. Optimoinnit

### OPT-01 – Pääavainten määrän optimointi

| Ominaisuus | Arvio |
| --- | --- |
| Nykyinen ongelma | Avainmäärä kasvaa helposti huomaamatta: oma avain salaisuuksille, pysyvä staging, organisaatiokohtaiset avaimet. Jokainen maksaa 1 USD/kk ja enintään 3 USD/kk kierron jälkeen. |
| Näyttö lähdekoodista | Rekisteri vaatii tasan kaksi aktiivista merkintää eri avaimilla (`key_registry.py:669-699`). Organisaatio sidotaan DEK:iin salauskontekstilla (`key_registry.py:449-472`), ei avaimella. |
| Ehdotettu ratkaisu | Tuotannossa kaksi CMK:ta. HMAC-salaisuudet SSM SecureString -parametreina. Staging-avaimet vain testijakson ajaksi. Ei organisaatiokohtaisia avaimia. Kolmas avain vasta kuittitallennukselle. |
| Nykyinen kustannus | 5,00 USD/kk, jos luodaan 2 tuotanto-, 2 staging- ja 1 salaisuusavain |
| Optimoitu kustannus | 2,00 USD/kk |
| Säästö kuukaudessa | 3,00 USD (V1 ja V2) |
| Säästö vuodessa | 36,00 USD |
| Säästöprosentti | 60 % kiinteästä kustannuksesta |
| Toteutuksen laajuus | Ei koodimuutoksia. Käyttöönottosuunnitelman päätös. |
| Turvallisuusriski | Ei. Käyttötarkoitusten erottelu, eristys ja vaikutusalue säilyvät. `aws/ssm`-avaimen käyttö vaatii Security-agentin hyväksynnän (`02` luku 2.5). |
| Regressioriski | Ei |
| Serverless-yhteensopivuus | Kyllä |
| Aurora DSQL -yhteensopivuus | Ei riippuvuutta |
| Soveltuvuus 1.0 | Kyllä |
| Soveltuvuus 2.0 | Kyllä. Avainmäärä ei kasva organisaatioiden mukana. |
| Suositus | **ACCEPT** |

### OPT-01b – Yksi avain tai käyttämättömän käyttötarkoituksen avain pois

| Ominaisuus | Arvio |
| --- | --- |
| Nykyinen ongelma | `business-field`-avaimella ei ole käyttäjää ennen SEC-V1-05:tä, mutta rekisteri vaatii sen. |
| Näyttö lähdekoodista | `key_registry.py:689-699`: jokaisella hyväksytyllä käyttötarkoituksella oltava aktiivinen merkintä. `key_registry.py:680-686`: merkinnät eivät saa jakaa avainta. |
| Ehdotettu ratkaisu | (a) Molemmat käyttötarkoitukset yhdellä avaimella tai (b) rekisteri sallii provisioimattoman käyttötarkoituksen. |
| Nykyinen kustannus | 2,00 USD/kk |
| Optimoitu kustannus | 1,00 USD/kk |
| Säästö kuukaudessa | 1,00 USD |
| Säästö vuodessa | 12,00 USD |
| Säästöprosentti | 50 % kiinteästä kustannuksesta |
| Toteutuksen laajuus | Avainrekisterin hyväksyttyjen sääntöjen ja niiden testien muutos |
| Turvallisuusriski | (a) Käyttötarkoitusten erottelu jää yhden IAM-ehdon varaan ja vaikutusalue kaksinkertaistuu. (b) Hyväksytyn turvallisuuskerroksen sääntö löystyy. |
| Regressioriski | Kohtalainen: rekisterin testit ja käynnistysportti |
| Serverless-yhteensopivuus | Kyllä |
| Aurora DSQL -yhteensopivuus | Ei riippuvuutta |
| Soveltuvuus 1.0 | Säästö koskee vain aikaa ennen SEC-V1-05:tä |
| Soveltuvuus 2.0 | Ei |
| Suositus | **REJECT.** 12 USD vuodessa ei perustele hyväksytyn turvallisuuskerroksen muuttamista. |

### OPT-02 – Tarpeettomien salausoperaatioiden poistaminen

| Ominaisuus | Arvio |
| --- | --- |
| Nykyinen ongelma | Kyselyt lukevat salattavia kenttiä, joita näkymä ei näytä. Suoraan salattuna jokainen niistä olisi Decrypt-kutsu. |
| Näyttö lähdekoodista | `select_clients.py`: `SELECT *`, 7 kenttää. Viikkoyhteenveto käyttää koko viikkokyselyä, vaikka näyttää vain työntekijät (`services/visits.py:817`, `services/planning.py:229`). Asiakkaan muokkaus päivittää koko rivin. |
| Ehdotettu ratkaisu | Jokaiselle näkymälle oma vastausskeema ja kysely. Lista palauttaa vain tunnisteen ja nimen. Yhteenveto ei lue asiakaskenttiä. Muokkaus sinetöi vain muuttuneet kentät (edellyttää kenttäkohtaista revisiota). |
| Nykyinen kustannus | V1 2,23 USD/kk, V2 543,42 USD/kk |
| Optimoitu kustannus | V1 2,20 USD/kk, V2 464,04 USD/kk |
| Säästö kuukaudessa | V1 0,03 USD, V2 79,38 USD |
| Säästö vuodessa | V1 0,33 USD, V2 952,60 USD |
| Säästöprosentti | V1 1 %, V2 15 % |
| Toteutuksen laajuus | Pieni, jos tehdään SEC-V1-05:n yhteydessä: kyselyt ja skeemat. Jälkikäteen kohtalainen. |
| Turvallisuusriski | Ei. Selväkielistä henkilötietoa on muistissa ja vastauksissa vähemmän (tietojen minimointi). |
| Regressioriski | Vähäinen: API-vastausten muoto muuttuu, frontend sovitettava |
| Serverless-yhteensopivuus | Kyllä: lyhyempi Lambdan suoritusaika |
| Aurora DSQL -yhteensopivuus | Kyllä: vähemmän luettavia sarakkeita |
| Soveltuvuus 1.0 | Kyllä, suunnittelusääntönä |
| Soveltuvuus 2.0 | Kyllä, välttämätön |
| Suositus | **ACCEPT** |

### OPT-03 – Pyyntökohtainen kryptografinen optimointi

| Ominaisuus | Arvio |
| --- | --- |
| Nykyinen ongelma | Liitoskysely toistaa saman asiakkaan ja työntekijän jokaisella käyntirivillä. Jokainen toisto olisi uusi Decrypt samalle kirjekuorelle. |
| Näyttö lähdekoodista | `select_week_visits.py` liittää asiakkaan ja työntekijän nimet jokaiselle riville. `open_field` avaa avaimen joka kutsulla (`envelope.py:207`). Mitattu: sama kenttä 3 kertaa = 3 Decrypt. |
| Ehdotettu ratkaisu | Palvelukerros kerää pyynnön eri kirjekuoret, avaa jokaisen kerran ja käyttää saatua selvätekstiä kaikilla riveillä. **DEK:iä ei säilytetä.** Tulos elää vain pyynnön ajan eikä siirry pyyntöjen tai organisaatioiden välillä. |
| Nykyinen kustannus | V1 2,23 USD/kk, V2 543,42 USD/kk |
| Optimoitu kustannus | V1 2,15 USD/kk, V2 448,96 USD/kk |
| Säästö kuukaudessa | V1 0,08 USD, V2 94,46 USD |
| Säästö vuodessa | V1 0,92 USD, V2 1 133,56 USD |
| Säästöprosentti | V1 3 %, V2 17 % |
| Toteutuksen laajuus | Pieni: yksi pyyntökohtainen apurakenne palvelukerrokseen. `envelope.py` ei muutu. |
| Turvallisuusriski | Vähäinen. Avaimen elinkaari ei muutu: DEK avataan, käytetään ja hylätään kuten nyt. Selväteksti on muistissa joka tapauksessa vastauksen muodostamisen ajan. Avaimen on oltava kirjekuoren koko identiteetti (scope, tietue, kenttä, revisio, DEK-tunniste). Virhe yhden kirjekuoren avauksessa hylkää koko pyynnön, eikä osittaista tulosta palauteta. |
| Regressioriski | Vähäinen. Testattava: eri organisaatioiden ja pyyntöjen välillä ei jaeta mitään. |
| Serverless-yhteensopivuus | Kyllä. Rakenne ei saa olla moduulitason muuttuja, koska Lambdan lämmin ympäristö säilyttäisi sen. |
| Aurora DSQL -yhteensopivuus | Ei riippuvuutta |
| Soveltuvuus 1.0 | Kyllä |
| Soveltuvuus 2.0 | Kyllä |
| Suositus | **ACCEPT** |

### OPT-04 – Raportointi

| Ominaisuus | Arvio |
| --- | --- |
| Nykyinen ongelma | Kaikki käyntiraportit käyttävät yhtä kyselyä, joka lukee asiakkaan nimen, vaikka työaika-, kilometri- ja kuluraportti eivät näytä sitä. Kysely myös ryhmittelee ja yhdistää nimiä SQL:ssä, mikä ei toimi salatekstillä. |
| Näyttö lähdekoodista | `select_visit_report_rows.py:94-98`, `:157-159` |
| Ehdotettu ratkaisu | Ryhmittely tunnisteilla (`client_id`, `user_id`, `service_id`). Summat lasketaan tietokannassa numeroista. Nimi haetaan ja puretaan kerran tunnistetta kohden ja vain raporteissa, jotka näyttävät sen. |
| Nykyinen kustannus | V1 2,23 USD/kk, V2 543,42 USD/kk |
| Optimoitu kustannus | V1 2,22 USD/kk, V2 539,32 USD/kk |
| Säästö kuukaudessa | V1 0,00 USD, V2 4,10 USD |
| Säästö vuodessa | V1 0,04 USD, V2 49,25 USD |
| Säästöprosentti | V1 0,1 %, V2 0,8 % |
| Toteutuksen laajuus | Kohtalainen: raporttikysely jaetaan. Ryhmittely tunnisteilla on SEC-V1-05:n edellytys joka tapauksessa. |
| Turvallisuusriski | Ei. Numeerisiin raportteihin ei tule asiakasidentiteettejä. Mitään arkaluonteista ei siirretä selväkieliseksi: tunnisteet ja summat ovat jo nyt salaamattomia sarakkeita. |
| Regressioriski | Kohtalainen: raporttien laskenta on testattava uudelleen |
| Serverless-yhteensopivuus | Kyllä |
| Aurora DSQL -yhteensopivuus | Kyllä. Aggregointi tunnisteilla toimii tietokannassa. |
| Soveltuvuus 1.0 | Kyllä, osana SEC-V1-05:tä |
| Soveltuvuus 2.0 | Kyllä |
| Suositus | **ACCEPT.** Kustannussäästö on pieni, mutta ratkaisu on pakollinen toimivuuden ja minimoinnin vuoksi. |

### OPT-05 – API ja frontend

| Ominaisuus | Arvio |
| --- | --- |
| Nykyinen ongelma | Kirjauslomake hakee koko asiakaslistan ja kaikki suunnitellut käynnit, mutta käyttää niistä vain tunnisteita, nimiä, päiviä ja hintoja. Listoissa ei ole sivutusta. |
| Näyttö lähdekoodista | `CareLog-GUI/src/api/visitApi.ts:194`, `:195`, `:223` (commit `00c1f90`). `select_clients.py`: ei `LIMIT`-rajaa. Frontendissä ei ole automaattista päivitystä (ei `setInterval`- tai uudelleenhakulogiikkaa). |
| Ehdotettu ratkaisu | (a) Valintalistoille kevyt päätepiste: tunniste ja nimi. (b) Suunniteltujen käyntien lista ilman salattuja kenttiä. (c) Sivutus ja sivukoon yläraja jokaiseen listaan, joka palauttaa salattuja kenttiä. (d) Ei automaattista taustapäivitystä näkymiin, jotka purkavat kenttiä. |
| Nykyinen kustannus | V1 2,23 USD/kk, V2 543,42 USD/kk |
| Optimoitu kustannus | V1 2,16 USD/kk, V2 372,42 USD/kk |
| Säästö kuukaudessa | V1 0,07 USD, V2 171,00 USD |
| Säästö vuodessa | V1 0,83 USD, V2 2 052,00 USD |
| Säästöprosentti | V1 3 %, V2 31 % |
| Toteutuksen laajuus | Pieni tai kohtalainen: kaksi päätepistettä, sivutusparametrit, frontendin sovitus |
| Turvallisuusriski | Ei. Vastaukset sisältävät vähemmän henkilötietoja. Sivukoon yläraja rajaa myös väärinkäyttöä (OPT-10). |
| Regressioriski | Kohtalainen: API-sopimus muuttuu |
| Serverless-yhteensopivuus | Kyllä. Sivutus on edellytys: 10 000 tietueen purku ei mahdu aikarajoihin (`03` luku 3). |
| Aurora DSQL -yhteensopivuus | Kyllä. Lajittelu salatulla nimellä on tehtävä sovelluksessa, joten sivutus tarvitsee salaamattoman järjestysavaimen (esimerkiksi luontijärjestys) tai koko nimilistan purun. Ratkaistava SEC-V1-05:n suunnittelussa. |
| Soveltuvuus 1.0 | Kyllä |
| Soveltuvuus 2.0 | Kyllä, välttämätön. Suurin yksittäinen säästö. |
| Suositus | **ACCEPT** |

Ehdollinen haku (ETag, `If-None-Match`) vähentäisi purkuja lisää, jos
tunniste lasketaan salaamattomista revisionumeroista ennen purkua. Koska
frontend ei tee toistuvia hakuja, hyöty on tänään nolla: **DEFER**.

### OPT-06 – GPS

| Ominaisuus | Arvio |
| --- | --- |
| Nykyinen ongelma | GPS-toimintoa ei ole toteutettu. Riski on suunnittelussa: jos jokainen sijaintipiste lähetetään palvelimelle, jokainen piste on Lambda-kutsu, tietokantakirjoitus ja mahdollisesti KMS-kutsu. |
| Näyttö lähdekoodista | Ei GPS-koodia. PRIV-01 (`docs/architecture/privacy-redesign/04`) määrää, että vain mittauksen lopputulos tallennetaan. |
| Ehdotettu ratkaisu | Matka lasketaan laitteessa. Palvelimelle lähetetään yksi yhteenveto: pituus ja lähde. Sijaintipisteitä ei lähetetä eikä tallenneta. |
| Nykyinen kustannus | Vertailu: 30 minuutin matka, piste 5 sekunnin välein = 360 pistettä. Pistekohtaisesti salattuna 360 GenerateDataKey = 0,0011 USD / matka ja 360 API-kutsua. 100 matkaa/kk = 0,11 USD KMS + 36 000 API- ja Lambda-kutsua. |
| Optimoitu kustannus | 0 KMS-kutsua pistettä kohden. Yksi API-kutsu matkaa kohden. Yhteenvedon salaus, jos Security niin päättää: 1 GenerateDataKey = 0,000003 USD. |
| Säästö kuukaudessa | Vältetty: noin 0,11 USD/organisaatio KMS:ssä, lisäksi API Gateway, Lambda ja tietokanta |
| Säästö vuodessa | Vältetty: noin 1,30 USD/organisaatio |
| Säästöprosentti | Noin 99,7 % GPS-toiminnon KMS-kutsuista |
| Toteutuksen laajuus | Ei lisätyötä: tämä on PRIV-01:n suunnitelma |
| Turvallisuusriski | Ei. Sijaintihistoriaa ei synny palvelimelle lainkaan. Yhteenveto voi silti olla henkilötieto: sen suojaustasosta päättää Security, eikä kustannus (0,000003 USD / matka) ole peruste jättää sitä suojaamatta. |
| Regressioriski | Ei |
| Serverless-yhteensopivuus | Kyllä |
| Aurora DSQL -yhteensopivuus | Kyllä: yksi rivi matkaa kohden |
| Soveltuvuus 1.0 | Kyllä |
| Soveltuvuus 2.0 | Kyllä |
| Suositus | **ACCEPT** |

### OPT-07 – Hierarkkinen avainhallinta

| Ominaisuus | Arvio |
| --- | --- |
| Nykyinen ongelma | Jokainen kenttäarvon salaus ja purku on KMS-kutsu. Pyyntökustannus kasvaa lineaarisesti käytön mukana. |
| Näyttö lähdekoodista | `envelope.py:174`, `:207`. Mitattu: `03` luvut 2 ja 3. |
| Ehdotettu ratkaisu | KMS-avaimen alle organisaatiokohtainen haara-avain, joka käärii DEK:t paikallisesti. Haara-avain haetaan KMS:ltä vain välimuistin vanhentuessa. Toteutus joko AWS Encryption SDK:n Hierarchical Keyring -ratkaisulla tai omalla `RuntimeKeyProvider`-toteutuksella. |
| Nykyinen kustannus | V1 2,05 USD/kk, V2 194,47 USD/kk (OPT-02–05:n jälkeen) |
| Optimoitu kustannus | V1 noin 2,00 USD/kk. V2 noin 4–5 USD/kk: 2 avainta + arviolta 700 KMS-kutsua/organisaatio/kk + DynamoDB-luvut. |
| Säästö kuukaudessa | V1 < 0,05 USD OPT-02–05:n jälkeen. V2 noin 190 USD. |
| Säästö vuodessa | V1 < 0,60 USD. V2 noin 2 280 USD. 10 000 organisaatiolla noin 23 000 USD. |
| Säästöprosentti | V1 < 3 %. V2 noin 99 % pyyntökustannuksesta. |
| Toteutuksen laajuus | Suuri: uusi avaintarjoaja, haara-avainvarasto, välimuistipolitiikka, kierto, palautusprotokollan laajennus, uudet testit ja turvallisuuskatselmus |
| Turvallisuusriski | Kohtalainen. Haara-avain on Lambdan muistissa välimuistin eliniän ajan, mikä on ristiriidassa nykyisen säännön kanssa ("no plaintext data key is cached", `kms_key_provider.py:10-12`). Avaimen käytöstä poisto vaikuttaa vasta välimuistin vanhennuttua. Useimmat purut eivät näy KMS:n lokissa. Organisaatioiden eristys paranee: haara-avain on organisaatiokohtainen. |
| Regressioriski | Suuri: uusi kirjekuoriformaatti tai rinnakkainen avaintarjoaja, olemassa olevien kirjekuorten siirto |
| Serverless-yhteensopivuus | Osittain. Välimuisti on Lambdan ympäristökohtainen, joten hyöty riippuu lämpimien ympäristöjen uudelleenkäytöstä. AWS:n Python-toteutus ei tue monisäikeisyyttä. |
| Aurora DSQL -yhteensopivuus | Haara-avainvarasto on AWS:n ratkaisussa DynamoDB-taulu. Oma toteutus voisi käyttää DSQL:ää. |
| Soveltuvuus 1.0 | Ei. Säästö on senttejä ja muutos suuri. |
| Soveltuvuus 2.0 | Kyllä, kun mitattu pyyntökustannus ylittää noin 100 USD/kk |
| Suositus | **DEFER.** Arvioidaan uudelleen mitatun tuotantokäytön perusteella. Vaatii ADR-päätöksen ja Security-agentin hyväksynnän. |

Arvion peruste: haara-avain haetaan kerran 15 minuutissa jokaista
aktiivista organisaatiota ja lämmintä ympäristöä kohden, 8 tuntia päivässä,
22 päivää kuukaudessa: 4 × 8 × 22 ≈ 700 kutsua. Luku on kertaluokka-arvio.

### OPT-08 – DEK-välimuisti

| Ominaisuus | Arvio |
| --- | --- |
| Nykyinen ongelma | Sama kirjekuori avataan uudelleen jokaisessa pyynnössä: kalenterin avaus kahdesti peräkkäin maksaa kaksi kertaa. |
| Näyttö lähdekoodista | `envelope.py:15-17`, `kms_key_provider.py:10-12`. Mitattu: ei välimuistia, 16 säiettä = 2 000 erillistä kutsua. |
| Ehdotettu ratkaisu | Avatut DEK:t säilytetään Lambdan muistissa rajatun ajan ja käytetään uudelleen seuraavissa pyynnöissä. |
| Nykyinen kustannus | V1 2,05 USD/kk, V2 194,47 USD/kk (OPT-02–05:n jälkeen) |
| Optimoitu kustannus | V1 2,00–2,04 USD/kk. V2 arviolta 98–166 USD/kk (osumaosuus 15–50 %). |
| Säästö kuukaudessa | V1 < 0,05 USD. V2 arviolta 30–100 USD. |
| Säästö vuodessa | V1 < 0,60 USD. V2 arviolta 360–1 200 USD. |
| Säästöprosentti | V1 < 3 %. V2 15–50 %, ei mitattavissa ilman tuotantodataa. |
| Toteutuksen laajuus | Kohtalainen: välimuisti, vanhennus, mitätöinti, testit, turvallisuuskatselmus |
| Turvallisuusriski | Merkittävä, ks. alla |
| Regressioriski | Kohtalainen: muuttaa hyväksyttyä sääntöä "ei välimuistia" |
| Serverless-yhteensopivuus | Heikko: osumaosuus riippuu siitä, osuuko pyyntö samaan lämpimään ympäristöön |
| Aurora DSQL -yhteensopivuus | Ei riippuvuutta |
| Soveltuvuus 1.0 | Ei |
| Soveltuvuus 2.0 | Ei. Jos avaimia päätetään pitää muistissa, OPT-07 antaa suuremman säästön hallitummalla mekanismilla. |
| Suositus | **REJECT** |

Vaaditut arviointikohdat:

| Kohta | Arvio |
| --- | --- |
| Avainten elinikä | Nyt yksi operaatio (mikrosekunteja). Välimuistissa minuutteja. Lambdan lämmin ympäristö voi elää tunteja. |
| Käyttökertojen enimmäismäärä | Salaukseen DEK:iä käytetään tasan kerran (`aead.py:13-15`), joten välimuisti voisi koskea vain purkua. Salauspuolen säästö on nolla. |
| Salattavan datan enimmäismäärä | Ei muutu: yksi DEK, yksi viesti, enintään 65 535 tavua |
| Organisaatioeristys | Yhdessä Lambda-ympäristössä olisi usean organisaation avattuja DEK:eja samassa muistissa. Nyt muistissa on kerrallaan vain käsiteltävän pyynnön avain. |
| Käyttökontekstien eristys | Välimuistin avaimen pitäisi sisältää koko AAD-identiteetti. Virhe avaimessa palauttaisi väärän kontekstin DEK:n. AES-GCM hylkäisi sen, mutta puolustuksia olisi yksi vähemmän. |
| Lambda warm invocation -riskit | Ympäristö jäädytetään pyyntöjen välillä, ja muisti säilyy. Vanhennus ei tapahdu jäädytyksen aikana, vaan vasta seuraavassa kutsussa. |
| Muistissa säilyttämisen riskit | Muistin paljastava haavoittuvuus (riippuvuus, virheloki, muistivedos) paljastaisi kaikki välimuistin DEK:t yhden sijasta. |
| Kierrätys ja mitätöinti | Avaimen tilan muutos (`disabled`, `quarantined`) ei vaikuttaisi välimuistissa oleviin DEK:eihin ennen vanhentumista. Nyt jokainen purku tarkistaa tilan KMS:ltä. |
| Muistin tyhjentäminen Pythonissa | `bytes` on muuttumaton, eikä sitä voi ylikirjoittaa. Roskienkeruu ei takaa tyhjennystä, ja kopioita voi jäädä. Lyhyt elinikä on ainoa tehokas suoja, ja välimuisti poistaa sen. |
| Virhetilanteet | KMS-häiriön aikana välimuisti palvelisi osan pyynnöistä ja hylkäisi osan: käyttäytyminen ei olisi yhtenäisesti fail closed. |
| Turvallisuusvaikutukset | Heikentää luottamuksellisuuden syvyyspuolustusta, mitätöinnin välittömyyttä ja auditoinnin kattavuutta (purut eivät näy KMS-lokissa). |

Johtopäätös: 1.0:ssa säästö on alle 0,05 USD/kk. Se ei perustele yhtäkään
edellä luetelluista riskeistä.

### OPT-09 – Avainten ylläpito

| Ominaisuus | Arvio |
| --- | --- |
| Nykyinen ongelma | Ei ongelmaa. Selvitettävä oli, ovatko ylläpito-operaatiot kustannusriski. |
| Näyttö lähdekoodista | Mitattu (`03` luku 5): rewrap 2, reseal 3, varmennus 1 kutsu kirjekuorta kohden. Uudelleentoimitus 0 kutsua (`key_rotation.py`, `already-applied`). Palautuminen 2 kutsua kirjekuorta kohden (`disaster_recovery.py:903-906`, `:922-934`). |
| Ehdotettu ratkaisu | Ei muutoksia vaatimuksiin. Ajoitusohje: ylläpito ajetaan erissä ja nopeusrajoitettuna selvästi alle KMS:n pyyntökiintiön (10 000 / s, jaettu ajonaikaisen käytön kanssa) ja hiljaisena aikana. Vanha avain poistetaan heti, kun `key_retirement.py`:n ehdot täyttyvät. |
| Nykyinen kustannus | 100 000 kirjekuoren rewrap 0,60 USD, reseal 0,90 USD, palautuminen 0,60 USD |
| Optimoitu kustannus | Sama |
| Säästö kuukaudessa | 0 |
| Säästö vuodessa | 0 |
| Säästöprosentti | 0 % |
| Toteutuksen laajuus | Ei koodimuutoksia. Ajoitus kuuluu ylläpitotyön suunnitteluun. |
| Turvallisuusriski | Ei. Varmentajan Decrypt-kutsua ei saa poistaa säästösyistä: se on vaihdon turvaehto. |
| Regressioriski | Ei |
| Serverless-yhteensopivuus | Kyllä. Suuri erä on jaettava usealle Lambda-kutsulle (15 minuutin enimmäiskesto). |
| Aurora DSQL -yhteensopivuus | Eräkoko sovitettava DSQL:n transaktiorajoihin. Rajat vahvistettava suunnitteluvaiheessa. |
| Soveltuvuus 1.0 | Kyllä |
| Soveltuvuus 2.0 | Kyllä |
| Suositus | **ACCEPT** ajoitusohjeena. Kierrätys- ja ylläpitovaatimuksia ei muuteta. |

### OPT-10 – Kustannusten väärinkäytön estäminen

| Ominaisuus | Arvio |
| --- | --- |
| Nykyinen ongelma | Kun kenttäsalaus on käytössä, yksi API-pyyntö voi aiheuttaa satoja KMS-kutsuja. Tunnistautunut käyttäjä tai kaapattu istunto voi toistaa pyyntöä. |
| Näyttö lähdekoodista | Listoissa ei ole sivutusta (`select_clients.py`). Raskaan organisaation viikkokalenteri: 607 Decrypt / pyyntö optimoimattomana. Uudelleenyritysten katto on 2 (`kms_key_provider.py:74`). Tunnistautumaton hyökkääjä ei saa aikaan KMS-kutsuja: salasanavaiheessa niitä ei ole, ja MFA:n nopeusrajoitin ajetaan ennen siemenen lukua (`mfa_service.py:278`). |
| Ehdotettu ratkaisu | API Gatewayn reittikohtainen throttling. Lambdan varattu samanaikaisuusraja. Sivukoon yläraja. Organisaatio- ja käyttäjäkohtainen pyyntökiintiö raskaille reiteille. KMS-pyyntöjen hälytykset (`09`). Rajan ylitys palauttaa virheen (429): salausta, tunnistautumista tai käyttöoikeustarkastusta ei koskaan ohiteta. |
| Nykyinen kustannus | Pahin tapaus ilman rajoja: 1 pyyntö/s vuorokauden ajan = 157 USD/vrk (viikkokalenteri, raskas Nimimalli, optimoimaton) |
| Optimoitu kustannus | Esimerkki: 2 000 raskaan reitin pyyntöä / organisaatio / vrk ja OPT-02–05: enintään 1,80 USD/vrk (raskas Nimimalli, 300 Decrypt / pyyntö) tai 0,29 USD/vrk (normaali Alias salattuna, 48 Decrypt / pyyntö) |
| Säästö kuukaudessa | Ei säännöllistä säästöä. Rajaa piikin. |
| Säästö vuodessa | – |
| Säästöprosentti | Noin 99 % pahimmasta piikistä |
| Toteutuksen laajuus | Pieni: API Gatewayn ja Lambdan asetukset. Organisaatiokohtainen kiintiö vaatii laskurin (kohtalainen). |
| Turvallisuusriski | Ei. Parantaa saatavuutta. Liian tiukka raja haittaisi käyttöä, joten rajat mitoitetaan mitatusta käytöstä. |
| Regressioriski | Vähäinen |
| Serverless-yhteensopivuus | Kyllä: käyttää palvelujen omia rajoja |
| Aurora DSQL -yhteensopivuus | Organisaatiokohtainen laskuri kuluttaa DPU:ta. Nykyinen nopeusrajoitin toimii jo tietokannassa. |
| Soveltuvuus 1.0 | Kyllä: throttling, samanaikaisuusraja ja hälytykset |
| Soveltuvuus 2.0 | Kyllä: lisäksi organisaatiokohtaiset kiintiöt |
| Suositus | **ACCEPT** |

Tarkempi uhka-analyysi: `08` luku 4.

### OPT-11 – Ryhmitetyt kirjekuoret

| Ominaisuus | Arvio |
| --- | --- |
| Nykyinen ongelma | Nimimallissa etu- ja sukunimi ovat kaksi kirjekuorta, vaikka ne luetaan aina yhdessä. Samoin osoitteen kolme kenttää ja yhteystiedot. |
| Näyttö lähdekoodista | `aad.py:84-90`: seitsemän erillistä asiakaskenttää |
| Ehdotettu ratkaisu | Yhdessä luettavat kentät sarjallistetaan yhdeksi selvätekstiksi ja sinetöidään yhteen kirjekuoreen: nimiryhmä ja yhteystietoryhmä. Yksi DEK salaa edelleen tasan yhden viestin. Ryhmille varataan uudet AAD-kenttätunnisteet. |
| Nykyinen kustannus | V2 194,47 USD/kk (OPT-02–05:n jälkeen) |
| Optimoitu kustannus | V2 112,23 USD/kk |
| Säästö kuukaudessa | V1 0 (Alias-mallissa yksi kenttä). V2 82,24 USD. |
| Säästö vuodessa | V2 986,94 USD |
| Säästöprosentti | V2 42 % optimoidusta kustannuksesta |
| Toteutuksen laajuus | Kohtalainen: uudet AAD-tunnisteet, sarjallistusmuoto, repository-kerros. Halpa vain ennen kuin kenttäkohtaisia kirjekuoria on tuotannossa. |
| Turvallisuusriski | Vähäinen. AES-GCM, nonce, AAD ja avaimen kertakäyttöisyys säilyvät. Ryhmän yhden kentän lukeminen purkaa koko ryhmän muistiin, joten ryhmät on rajattava kenttiin, jotka näytetään yhdessä. Uudet tunnisteet vaativat Security-agentin hyväksynnän. |
| Regressioriski | Vähäinen, jos tehdään ennen ensimmäistä tuotantodataa. Suuri jälkikäteen (reseal koko aineistolle). |
| Serverless-yhteensopivuus | Kyllä |
| Aurora DSQL -yhteensopivuus | Kyllä: vähemmän sarakkeita ja pienempi tallennuslisä |
| Soveltuvuus 1.0 | Ei vaikutusta Alias-malliin |
| Soveltuvuus 2.0 | Kyllä: päätettävä ennen Nimimallin salauksen toteutusta |
| Suositus | **INVESTIGATE.** Päätös kuuluu SEC-V1-05:n suunnitteluun. |

### OPT-12 – Avainkierron mekanismin valinta

| Ominaisuus | Arvio |
| --- | --- |
| Nykyinen ongelma | KMS:n automaattinen kierto nostaa kahden avaimen hinnan 2 USD:sta 6 USD:iin kuukaudessa kolmannesta vuodesta alkaen. Se yksin ylittäisi 5 USD:n tavoitebudjetin. |
| Näyttö lähdekoodista | `key_lifecycle.py`: KMS:n automaattinen kierto ei ole tilamuutos. `key_rotation.py`: oma epookkikierto on toteutettu. Vaadittu mekanismi ja jakso ovat ADR-päätöksissä, jotka eivät ole työpuussa. |
| Ehdotettu ratkaisu | Security-agentti vahvistaa, kumpi mekanismi täyttää kiertovaatimuksen: (a) KMS:n automaattinen kierto, (b) sovelluksen epookkikierto tai (c) molemmat. **Vaatimusta ei muuteta kustannusten perusteella.** |
| Nykyinen kustannus | (a) 2 → 4 → 6 USD/kk. (c) enemmän. |
| Optimoitu kustannus | (b) keskimäärin 2,50 USD/kk, jos kierto on vuosittainen ja päällekkäisyys 3 kk |
| Säästö kuukaudessa | 0–3,50 USD kolmannesta vuodesta alkaen |
| Säästö vuodessa | 0–42 USD |
| Säästöprosentti | 0–58 % kiinteästä kustannuksesta |
| Toteutuksen laajuus | Ei koodimuutoksia: molemmat ovat tuettuja |
| Turvallisuusriski | Riippuu päätöksestä. (a) säilyttää vanhan avainmateriaalin pysyvästi samassa avaimessa eikä salaa mitään uudelleen. (b) siirtää kääreet uuteen avaimeen ja mahdollistaa vanhan avaimen hävittämisen, mutta vaatii ylläpitoajon. |
| Regressioriski | Ei |
| Serverless-yhteensopivuus | Kyllä |
| Aurora DSQL -yhteensopivuus | (b) vaatii kirjekuorten eräpäivityksen |
| Soveltuvuus 1.0 | Päätettävä ennen avainten luontia |
| Soveltuvuus 2.0 | Sama päätös |
| Suositus | **INVESTIGATE.** Avoin kysymys Security-agentille (`10` luku 6). |

### OPT-13 – Kiinteähintaisten lisäpalvelujen välttäminen

| Ominaisuus | Arvio |
| --- | --- |
| Nykyinen ongelma | Yleiset oletusratkaisut maksavat enemmän kuin KMS-avaimet: VPC-rajapintapiste, Secrets Manager, toinen CloudTrail-polku. |
| Näyttö lähdekoodista | Ei käyttöönottokoodia. `kms_key_provider.py:199-205` vaatii vain SDK-asiakkaan asetukset, ei verkkoratkaisua. |
| Ehdotettu ratkaisu | Lambda VPC:n ulkopuolella, jos Aurora DSQL:n yhteys sen sallii (vahvistettava). Yksi CloudTrail-polku. HMAC-salaisuudet Parameter Storessa. Ei Multi-Region-avaimia, ellei palautumisvaatimus edellytä toista aluetta. |
| Nykyinen kustannus | VPC-rajapintapiste 7,67 USD/kk/AZ palvelua kohden (vähintään KMS ja SSM), Secrets Manager 0,80 USD/kk, toinen polku 0,03–3,63 USD/kk (V1), Multi-Region-replikat 2,00 USD/kk |
| Optimoitu kustannus | 0 |
| Säästö kuukaudessa | 8–20 USD (vältetty) |
| Säästö vuodessa | 100–240 USD (vältetty) |
| Säästöprosentti | Suurempi kuin koko kryptografinen kustannus |
| Toteutuksen laajuus | Ei koodimuutoksia. Käyttöönottosuunnitelman päätöksiä. |
| Turvallisuusriski | Ei, kun KMS-liikenne kulkee TLS:llä AWS:n julkiseen päätepisteeseen ja pääsy rajataan IAM:llä ja avainkäytännöllä. Jos turvallisuusvaatimus edellyttää yksityistä verkkoa, rajapintapiste on hyväksyttävä kustannus eikä optimoinnin kohde. KMS-tapahtumia ei suljeta pois auditoinnista. |
| Regressioriski | Ei |
| Serverless-yhteensopivuus | Kyllä: VPC:tön Lambda käynnistyy myös nopeammin |
| Aurora DSQL -yhteensopivuus | Vahvistettava, tarvitseeko DSQL-yhteys VPC:n |
| Soveltuvuus 1.0 | Kyllä |
| Soveltuvuus 2.0 | Kyllä. Rajapintapiste voi olla perusteltu, kun sen hinta on pieni osa kokonaisuudesta. |
| Suositus | **ACCEPT** |

## 4. Säästöjen jakautuminen

Pyyntöjä organisaatiota kohden kuukaudessa, normaali kuorma.

| | Nimimalli | Osuus | Alias, salattu | Osuus | Alias, selväkielinen | Osuus |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Optimoimaton | 180 427 | 100 % | 94 036 | 100 % | 46 513 | 100 % |
| OPT-02 poistaa | 26 461 | 15 % | 9 135 | 10 % | 5 084 | 11 % |
| OPT-03 poistaa | 31 488 | 17 % | 25 419 | 27 % | 19 350 | 42 % |
| OPT-04 poistaa | 1 368 | 1 % | 984 | 1 % | 600 | 1 % |
| OPT-05 poistaa | 57 000 | 32 % | 23 000 | 24 % | 13 000 | 28 % |
| **Optimoitu** | **64 111** | **36 %** | **35 498** | **38 %** | **8 479** | **18 %** |
| OPT-11 poistaa lisäksi | 27 415 | 15 % | 5 | 0 % | 0 | 0 % |

Luvut eivät sisällä kirjautumisten MFA-purkuja (66 / kk). Viikkokalenterin
yksi avaus: Nimimalli 152 → 80 Decrypt, Alias salattuna 106 → 48,
Alias selväkielisenä 60 → 16. Dokumenttien `03` ja `05` esimerkeissä
(76 ja 46) eri asiakkaita on 30, mallissa 32.

## 5. Johtopäätökset

1. **Versiossa 1.0 mikään optimointi ei ole taloudellisesti välttämätön.**
   Kaikki pyyntöoptimoinnit yhteensä säästävät 0,18 USD kuukaudessa.
2. **Kiinteät kustannukset ratkaisevat 1.0:ssa.** OPT-01, OPT-12 ja OPT-13
   vaikuttavat enemmän kuin kaikki pyyntöoptimoinnit yhteensä.
3. **OPT-02–OPT-05 kannattaa silti tehdä SEC-V1-05:n yhteydessä**, koska ne
   ovat suunnittelusääntöjä eivätkä jälkikäteen lisättäviä korjauksia, ne
   pienentävät henkilötietojen altistusta, ja OPT-04 ja OPT-05 ovat
   toimivuuden edellytyksiä (SQL ei lajittele salatekstiä, suuri lista ei
   valmistu).
4. **Versiossa 2.0 ne ovat välttämättömiä:** −64 % pyyntökustannuksesta
   ilman yhtään muutosta kryptografiaan.
5. Avainten säilyttäminen muistissa (OPT-07, OPT-08) on ainoa keino
   pienentää kustannusta kertaluokalla, ja ainoa, joka muuttaa
   turvallisuusmallia. Siihen ei ole perustetta ennen mitattua tarvetta.
