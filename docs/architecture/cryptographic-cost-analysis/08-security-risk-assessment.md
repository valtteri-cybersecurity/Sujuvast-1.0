# 08 – Turvallisuusriskien arviointi

Laadittu 10.12.2026, commit `1103859`.

Tämä dokumentti arvioi, säilyttävätkö kustannussuositukset
turvallisuusvaatimukset. Se ei korvaa uhkamallia eikä ole
turvallisuushyväksyntä.

## 1. Muuttumattomat vaatimukset

| Vaatimus | Vaikuttaako jokin ACCEPT-suositus siihen? | Peruste |
| --- | --- | --- |
| Luottamuksellisuus | Ei heikennä. OPT-02, OPT-04 ja OPT-05 pienentävät selväkielisen tiedon määrää muistissa ja vastauksissa. | Yhtään kenttää ei siirretä salaamattomaksi. |
| Eheys | Ei | AAD, GCM-tunniste ja revisiosidonta säilyvät. |
| Saatavuus | Paranee | Sivutus ja OPT-10:n rajat estävät aikakatkaisut ja kuormituspiikit. |
| Organisaatioeristys | Ei | Salauskonteksti ja AAD sitovat jokaisen DEK:n scopeen. Organisaatiokohtainen scope ja uusi AAD-versio on toteutettava SEC-V1-05:ssä: tänään scope on ympäristökohtainen (`02` luku 2.3). OPT-03:n tulos ei ylitä pyynnön rajaa. |
| Käyttötarkoitusten erottelu | Ei | Kaksi avainta säilyy. OPT-01b (yksi avain) on hylätty. |
| AES-256-GCM:n vaatimukset | Ei | Algoritmi, avainpituus ja tunnisteen pituus eivät muutu. |
| Nonce-turvallisuus | Ei | Yksi DEK salaa edelleen tasan yhden viestin, myös OPT-11:ssä. |
| AAD-suojaus | Ei | OPT-11 lisäisi uusia kenttätunnisteita, ei poistaisi sidontaa. |
| Kirjekuorisalauksen turvallisuus | Ei | DEK:iä ei säilytetä. OPT-07 ja OPT-08 eivät ole ACCEPT. |
| Vähimmät käyttöoikeudet | Ei | Roolien jako (ajonaikainen, ylläpito, varmentaja) säilyy. `aws/ssm`-avaimen käyttö vaatii erillisen hyväksynnän. |
| Autentikaation turvallisuus | Ei | Autentikaatiokerrokseen ei ehdoteta muutoksia. |
| Auditointi | Ei | KMS-tapahtumia ei suljeta pois CloudTrailista. |
| Avainten kierrättäminen | Ei | Vaatimusta ei muuteta. OPT-12 pyytää vain vahvistamaan mekanismin. |
| Katastrofista palautuminen | Ei | Kahdeksan vaiheen protokolla ja kaksinkertainen eheystarkistus säilyvät. |
| Säilytys ja poistaminen | Ei | Ei muutoksia. Vanhan avaimen hävitys noudattaa `key_retirement.py`:n ehtoja. |
| GDPR- ja DPA-vaatimukset | Ei heikennä | Tietojen minimointi paranee. Alue eu-north-1. |

## 2. Hylätyt optimoinnit

| Ehdotus | Säästö | Hylkäyksen syy |
| --- | --- | --- |
| Yksi KMS-avain molemmille käyttötarkoituksille (OPT-01b) | 1 USD/kk | Käyttötarkoitusten erottelu jäisi yhden IAM-ehdon varaan. Vaikutusalue kaksinkertaistuu. Avainrekisterin hyväksytyt säännöt pitäisi löysätä. |
| Käyttämättömän käyttötarkoituksen avaimen jättäminen pois (OPT-01b) | 1 USD/kk tilapäisesti | Muuttaa hyväksyttyä turvallisuuskerrosta 12 USD:n vuosisäästön vuoksi. |
| DEK-välimuisti pyyntöjen välillä (OPT-08) | 1.0: < 0,05 USD/kk | Avaimet muistissa, mitätöinnin viive, usean organisaation avaimet samassa prosessissa, ei luotettavaa muistin tyhjennystä Pythonissa. `07` OPT-08. |
| Saman DEK:n käyttö tietueen kaikille kentille | Sama kuin OPT-11 | Rikkoo säännön "yksi avain, yksi viesti" (`aead.py:13-15`) ja muuttaa kryptografista arkkitehtuuria. OPT-11 saavuttaa saman pyyntösäästön rikkomatta sääntöä. |
| Organisaatioiden yhteinen DEK | Suuri | Poistaa organisaatioeristyksen kryptografisen sidonnan. Kielletty. |
| Kutsumanimen, GPS-yhteenvedon tai vapaatekstien jättäminen salaamatta kustannusten vuoksi | 0,08 USD/org/kk normaalikäytössä optimoituna (raskas: 1,47) | Kustannus ei ole hyväksyttävä peruste. Aliaksen salaus (OD-A-15) on päätettävä tietosuojan ja toiminnallisuuden perusteella. |
| KMS-tapahtumien poissulkeminen CloudTrail-polusta | Vain S3-tallennus | Heikentää avainten käytön auditointia. Ensimmäinen kopio on maksuton, joten säästöä ei juuri ole. |
| Avainkierron poistaminen tai harventaminen | 1–4 USD/kk | Kierrätysvaatimusta ei muuteta kustannusten perusteella. |
| Varmentajan Decrypt-kutsun poistaminen rewrapista | 50 % ylläpidon pyynnöistä (senttejä) | Riippumaton varmennus on vaihdon turvaehto (`key_rotation.py:213-229`). |
| Palautumisen toisen eheystarkistuksen poistaminen | 50 % palautuksen pyynnöistä (senttejä) | Liikenteen hyväksyntä tarkistaa tilan uudelleen tarkoituksella (`disaster_recovery.py:922-934`). |
| Uudelleenyritysten poistaminen | Ei säästöä normaalitilassa | Heikentää saatavuutta. Katto on jo 2. |
| KMS-virheen ohittaminen tai selväkielinen varapolku | – | Fail-open. Kielletty. |
| Pääavain tai HMAC-salaisuus ympäristömuuttujassa selväkielisenä | 0–1 USD/kk | Kielletty. Parameter Store SecureString maksaa 0 USD. |
| AWS:n hallinnoima tai omistama avain KEK:nä | 2 USD/kk | Ei mahdollinen: sovellus ei voi kutsua GenerateDataKey- tai Decrypt-operaatioita niillä omalla avainkäytännöllä, eikä käyttötarkoituksia voi erottaa. |
| Staging-ympäristö tuotannon avaimilla | 2 USD/kk | Ympäristöjen eristys (`key_registry.py:37-38`, `disaster_recovery.py`). |
| KMS HMAC -avaimet nopeusrajoittimelle | Negatiivinen | Jopa 8 KMS-kutsua kirjautumisyritystä kohden: kalliimpi, hitaampi ja lisää tunnistautumattoman hyökkääjän vaikutusmahdollisuutta. |
| Organisaatiokohtaiset KMS-avaimet oletuksena (vaihtoehto E) | Negatiivinen | 1–6 USD organisaatiota kohden kuukaudessa ilman vastaavaa eristyshyötyä. |

## 3. Hyväksyttyjen optimointien jäännösriskit

| Optimointi | Riski | Hallinta |
| --- | --- | --- |
| OPT-01: HMAC-salaisuudet `aws/ssm`-avaimella | AWS:n hallinnoiman avaimen käytäntöä ei voi rajata. Kaikki tilin pääkäyttäjät, joilla on `ssm:GetParameter` kyseiseen parametriin, voivat lukea salaisuuden. | Parametrikohtainen IAM-käytäntö. Jos Security edellyttää omaa avainkäytäntöä: oma CMK (+1 USD/kk). |
| OPT-01: ei pysyvää stagingia | Tuotantoa vastaavaa avainpolkua ei testata jatkuvasti. | Staging-avaimet luodaan julkaisua edeltävän testijakson ajaksi. Väärennetyllä KMS-asiakkaalla ajettavat testit säilyvät CI:ssä. |
| OPT-02, OPT-05: kapeammat vastaukset | API-sopimus muuttuu, ja frontend voi jäädä odottamaan poistettuja kenttiä. | Skeemat ja frontend muutetaan samassa vaiheessa. Sopimustestit. |
| OPT-03: pyyntökohtainen tulosten uudelleenkäyttö | Väärin rajattu rakenne voisi säilyä Lambdan lämpimässä ympäristössä pyynnöstä toiseen. | Rakenne luodaan pyynnön alussa ja välitetään parametrina. Ei moduulitason tilaa. Testi: kaksi peräkkäistä pyyntöä eri organisaatioista eivät jaa tulosta. |
| OPT-04: ryhmittely tunnisteilla | Raporttien laskentavirhe uudelleenkirjoituksessa. | Nykyiset raporttitestit ajetaan muuttumattomina uutta kyselyä vasten. |
| OPT-05: sivutus | Lajittelu salatulla nimellä ei onnistu tietokannassa. Selväkielinen lajitteluavain vuotaisi tietoa nimestä. | Lajitteluavaimeksi vain tieto, joka on jo salaamaton (luontiaika, tunniste), tai koko nimilista puretaan ja lajitellaan sovelluksessa. Nimestä johdettua selväkielistä avainta ei tallenneta. |
| OPT-10: kiintiöt | Liian tiukka raja estää oikean käytön. Kiintiölaskuri on uusi tila. | Rajat mitoitetaan mitatusta käytöstä. Ylitys palauttaa 429-virheen, ei koskaan ohita tarkastuksia. |
| OPT-13: Lambda VPC:n ulkopuolella | KMS-liikenne kulkee AWS:n julkiseen päätepisteeseen. | TLS, IAM, avainkäytäntö ja salauskonteksti. Jos vaatimus edellyttää yksityistä verkkoa, rajapintapiste hyväksytään kustannuksena. |

## 4. Kustannusten väärinkäyttö (Denial of Wallet)

### 4.1 Hyökkäyspinnat

| Hyökkääjä | Reitti | KMS-kutsuja / pyyntö | Tila | Peruste |
| --- | --- | ---: | --- | --- |
| Tunnistautumaton | Kirjautumisen salasanavaihe | 0 | Toteutettu | CODE-DERIVED: `routers/auth.py` ei välitä avaintarjoajaa |
| Tunnistautumaton | MFA-vaihe ilman hyväksyttyä salasanavaihetta | 0 | Toteutettu | CODE-DERIVED: haaste vaaditaan |
| Salasanan tietävä | MFA-koodin arvaus | 1 sallittua yritystä kohden, 0 rajoitettuna | Toteutettu | MEASURED (`_read_seed`), rajoitin ensin (`mfa_service.py:278`) |
| Tunnistautunut käyttäjä | Viikkokalenteri | 5–607 kuorman ja profiilin mukaan | Arvio | ESTIMATED |
| Tunnistautunut käyttäjä | Asiakaslista ilman sivutusta | C × f | Arvio | ESTIMATED, primitiivi MEASURED |
| Tunnistautunut käyttäjä | Raportit | Enintään R × 3 | Arvio | ESTIMATED |
| Tunnistautunut käyttäjä | Väärä tietuetunniste | 0 | – | Käyttöoikeustarkastus ja haku edeltävät purkua. Vahvistettava SEC-V1-05:ssä. |
| Sisäinen virhe | Uudelleenyrityssilmukka | Enintään 2 × | Toteutettu | MEASURED: katto 2, SDK:n yritykset kielletty |
| Jonon uudelleentoimitus | Rewrap-tehtävä | 0 | Toteutettu | MEASURED: `already-applied` |

**Nykytoteutuksessa (vain MFA) tunnistautumaton hyökkääjä ei voi aiheuttaa
yhtään KMS-kutsua.** Salasanan tietävä hyökkääjä voi aiheuttaa yhden
Decrypt-kutsun jokaista nopeusrajoittimen sallimaa yritystä kohden:
0,000003 USD / yritys.

### 4.2 Pahin tapaus kenttäsalauksen jälkeen

Tunnistautunut käyttäjä tai kaapattu istunto toistaa viikkokalenterin
pyyntöä. Optimoimattomana kirjauslomakkeen avaus olisi vielä kalliimpi
(raskas Nimimalli: 600 + 660 = 1 260 Decrypt, noin 327 USD/vrk). OPT-05
poistaa sen.

| Tilanne | Decrypt / pyyntö | USD / pyyntö | 1 pyyntö/s, USD/vrk |
| --- | ---: | ---: | ---: |
| Raskas Nimimalli, optimoimaton | 607 | 0,00182 | 157 |
| Raskas Nimimalli, optimoitu | 300 | 0,00090 | 78 |
| Raskas Alias salattuna, optimoitu | 180 | 0,00054 | 47 |
| Normaali Alias salattuna, optimoitu | 48 | 0,00014 | 12 |

KMS ei ole ainoa kustannus: samat pyynnöt kuluttavat API Gatewayn,
Lambdan ja Aurora DSQL:n käyttöä. Niitä ei ole laskettu tässä.

### 4.3 Hallintakeinot

| Keino | Rajaa | Hinta | Vaihe |
| --- | --- | --- | --- |
| Sivukoon yläraja | Kutsut / pyyntö | 0 | SEC-V1-05 |
| OPT-02–OPT-05 | Kutsut / pyyntö | 0 | SEC-V1-05 |
| API Gatewayn throttling reiteittäin | Pyynnöt / s | 0 | Käyttöönotto |
| Lambdan varattu samanaikaisuusraja | Rinnakkaiset pyynnöt | 0 | Käyttöönotto |
| Käyttäjä- ja organisaatiokohtainen kiintiö raskaille reiteille | Pyynnöt / vrk | Pieni DPU-kulutus | 2.0 |
| Uudelleenyritysten katto 2 | Kerroin häiriössä | 0 | Toteutettu |
| KMS-pyyntöjen hälytykset | Havaitsemisviive | 0 (10 maksutonta hälytystä) | Käyttöönotto, `09` |
| AWS Budgets ja Cost Anomaly Detection | Havaitsemisviive | 0 | Käyttöönotto, `09` |

Rajoitteet:

- **AWS Budgets ei ole laskutuskatto.** Tiedot päivittyvät enintään kolme
  kertaa päivässä, 8–12 tunnin välein. Hälytys voi tulla vasta, kun kulu on
  jo syntynyt.
- Automaattista toimenpidettä, joka estää KMS:n käytön budjetin ylittyessä,
  **ei suositella**: se pysäyttäisi koko palvelun (fail closed) ja antaisi
  hyökkääjälle keinon aiheuttaa käyttökatkon.
- Kustannusraja ei koskaan saa johtaa salauksen, tunnistautumisen tai
  käyttöoikeustarkastuksen ohittamiseen. Ainoa sallittu reaktio on pyynnön
  hylkääminen.

## 5. Piilokustannusten riskit

| Riski | Vaikutus | Todennäköisyys | Hallinta |
| --- | --- | --- | --- |
| KMS:n automaattinen kierto käytössä molemmilla avaimilla | +4 USD/kk kolmannesta vuodesta | Suuri, jos kytketään oletuksena | OPT-12: tietoinen päätös ennen avainten luontia |
| Lambda sijoitetaan VPC:hen ilman NAT-yhteyttä | +7,67 USD/kk/AZ jokaisesta rajapintapisteestä (vähintään KMS ja SSM) | Kohtalainen | OPT-13: arkkitehtuuripäätös |
| Toinen CloudTrail-polku tai organisaatiopolku | 2 USD / 100 000 KMS-tapahtumaa | Kohtalainen | Yksi polku. Tarkistus kuukausiraportissa. |
| Avaimia jää poistamatta (staging, vanha epookki) | +1 USD/kk/avain | Kohtalainen | Avainmäärän tarkistus kuukausittain (`09`) |
| Kuittitallennuksen avain | +1 USD/kk | Varma, kun toiminto tehdään | Budjetoitu |
| Palautumisvaatimus edellyttää toista aluetta | +2 USD/kk (Multi-Region-replikat) | Tuntematon: ADR ei luettavissa | Avoin kysymys |
| KMS-häiriö kaksinkertaistaa pyynnöt | 2 × pyyntökustannus häiriön ajan | Pieni | Katto on jo koodissa |
| Lambdan suoritusaika kasvaa KMS-viiveestä | Arviolta 2–5 % pyyntökustannuksesta | Varma | OPT-02–05 |
| Argon2id-laskenta Lambdassa | Kryptografinen laskentakustannus kirjautumisessa. **Ei mitattu** (`argon2` puuttui mittausympäristöstä). Oletusprofiili 19 MiB, 2 kierrosta (`passwords.py:90-92`). | Varma, suuruus arviolta alle 0,000001 USD / kirjautuminen | Nopeusrajoitin on olemassa. Mitattava käyttöönotossa. |
| Maksuton KMS-kiintiö poistuu | +0,06 USD/kk | Tuntematon | Merkityksetön |

## 6. Tietosuoja

| Asia | Arvio |
| --- | --- |
| Kutsumanimi | Voi olla henkilötieto. Kustannus ei ole peruste jättää salaamatta (0,08 USD/org/kk normaalikäytössä). Päätös OD-A-15. |
| GPS-yhteenveto | Voi olla henkilötieto. Sijaintipisteitä ei tallenneta. Yhteenvedon suojaustaso on Security-agentin päätös. |
| Paikan ja reitin nimi, kuitin myyjä | Voivat olla henkilötietoja (paikan nimi voi tunnistaa asiakkaan kodin). Ei laskettu skenaarioihin. Suojaustaso on Security- ja Privacy-päätös. |
| Tietojen minimointi | OPT-02, OPT-04 ja OPT-05 vähentävät purettavia ja välitettäviä henkilötietoja. Kustannus ja minimointi ohjaavat samaan suuntaan. |
| KMS:n salauskonteksti | Näkyy CloudTrailissa selväkielisenä. Sisältää sovelluksen nimen, scopen tunnisteen, käyttötarkoituksen ja profiilin (`key_registry.py:449-472`). **Ei suoria henkilötietoja**: scopen tunniste on pseudonyymi, ja yhden hengen organisaatiossa sitä on käsiteltävä henkilötietona. Kontekstiin ei saa lisätä tietue- tai käyttäjätunnisteita. |
| CloudTrail-lokit | Sisältävät organisaation scopen tunnisteen ja kutsujan roolin. Säilytysaika ja käsittely kuuluvat käsittelytoimien kuvaukseen. |
| Sokkoindeksi (sähköposti, alias) | Avaimellinen tiiviste mahdollistaa yhtäsuuruushaun, mutta paljastaa, että kaksi arvoa ovat samat. Vaatii oman HMAC-salaisuuden ja Security-agentin hyväksynnän. |
| Käsittelyalue | Hinnat ja suositukset koskevat aluetta eu-north-1. Multi-Region-avain siirtäisi avainmateriaalia toiselle alueelle: valittava EU-alue. |

## 7. Johtopäätös

ACCEPT-luokitellut suositukset eivät heikennä yhtäkään luvun 1
vaatimuksista. Kolme niistä (OPT-02, OPT-04, OPT-05) parantavat tietojen
minimointia. Ainoat ehdotukset, jotka muuttaisivat turvallisuusmallia
(OPT-01b, OPT-07, OPT-08), on hylätty tai siirretty myöhemmäksi.

Nykyinen kryptografinen arkkitehtuuri voidaan säilyttää muuttamattomana
versiossa 1.0.
