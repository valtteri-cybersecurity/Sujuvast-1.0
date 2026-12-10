# 10 – Suositeltu toteutussuunnitelma

Laadittu 10.12.2026, commit `1103859`.

**Tämä on suunnitelma. Se ei ole toteutuslupa, AWS-tuotantohyväksyntä eikä
merge-lupa.** Jokainen vaihe tarvitsee oman hyväksyntänsä.

## 1. Lähtötilanne

| Asia | Tila |
| --- | --- |
| Kryptografinen arkkitehtuuri | Säilytetään muuttamattomana |
| Maksulliset KMS-pääavaimet | 2 tuotannossa |
| 1.0:n kryptografinen kustannus | 2,00 USD/kk ensimmäisenä vuonna |
| Osuus 5 USD:n tavoitebudjetista | 40 % |
| Liiketoimintakenttien salaus | Ei toteutettu (SEC-V1-05) |
| Tuotannon avaintarjoaja | Ei hyväksytty, ei kytketty |

## 2. Kustannusminimoitu toteutus turvallisuudesta tinkimättä

Tämä luku vastaa kysymykseen: miten toteutus suunnitellaan mahdollisimman
kuluttomaksi säästämättä turvallisuudesta?

Lähtökohta on mittaustulos: **kryptografia itsessään on lähes ilmaista.**
Paikallinen AES-256-GCM maksaa mikrosekunteja, ja yksi KMS-kutsu maksaa
0,000003 USD. Raha kuluu kolmeen asiaan: kiinteähintaisiin resursseihin,
tarpeettomiin kutsuihin ja huomaamatta jääviin lisäpalveluihin. Yksikään
niistä ei ole turvallisuusominaisuus, joten ne voi poistaa koskematta
suojaukseen.

### 2.1 Kymmenen suunnitteluperiaatetta

| # | Periaate | Käytännössä | Vaikutus |
| --- | --- | --- | --- |
| 1 | **Maksa avaimista, älä organisaatioista.** | Kaksi KMS-avainta koko ympäristölle. Organisaatio eristetään DEK-tasolla salauskontekstilla ja AAD:llä, kuten koodi jo tekee. | Kiinteä kustannus 2 USD/kk riippumatta siitä, onko organisaatioita 1 vai 10 000 |
| 2 | **Pura vain se, mikä näytetään.** | Jokaisella näkymällä oma kysely ja vastausskeema. Lista palauttaa tunnisteen ja nimen, ei yhteystietoja. | −15 % pyynnöistä, vähemmän henkilötietoja muistissa |
| 3 | **Avaa jokainen kirjekuori kerran pyyntöä kohden.** | Pyyntökohtainen rakenne, joka ei säilytä avaimia eikä elä pyynnön yli. | −17…−42 % pyynnöistä |
| 4 | **Laske numeroilla, tunnista tunnisteilla.** | Raportit ryhmitellään tunnisteilla ja summataan tietokannassa. Nimi puretaan kerran ja vain, jos raportti näyttää sen. | Raportin hinta ei kasva käyntien määrän mukana |
| 5 | **Rajaa ennen kuin salaat.** | Sivutus ja sivukoon yläraja kaikkiin listoihin. Throttling ja samanaikaisuusraja. | Pahin tapaus on rajattu, ja suuret listat ylipäätään valmistuvat |
| 6 | **Laite laskee, palvelin tallentaa tuloksen.** | GPS-matka lasketaan puhelimessa. Palvelimelle yksi yhteenveto. | 0 KMS-kutsua sijaintipistettä kohden, eikä sijaintihistoriaa synny |
| 7 | **Vältä kiinteähintaiset lisäpalvelut.** | Lambda VPC:n ulkopuolella, jos mahdollista. Yksi CloudTrail-polku. Parameter Store Secrets Managerin sijaan. Ei pysyvää stagingia. | Vältetty 8–20 USD/kk, enemmän kuin koko kryptografinen kustannus |
| 8 | **Päätä avainkierron mekanismi ennen avainten luontia.** | KMS:n automaattinen kierto maksaa pysyvästi, sovelluksen epookkikierto vain päällekkäisyysajan. Vaatimus säilyy, mekanismi valitaan tietoisesti. | 2,50 vs. 6,00 USD/kk kolmannesta vuodesta |
| 9 | **Ryhmitä yhdessä luettavat kentät, älä jaa avaimia** (INVESTIGATE). | Nimiryhmä ja yhteystietoryhmä yhdeksi kirjekuoreksi kumpikin. Yksi DEK salaa edelleen yhden viestin. Vaatii Security-agentin hyväksynnän. | −43 % Nimimallin pyynnöistä |
| 10 | **Mittaa ennen kuin muutat arkkitehtuuria.** | KMS-metriikat ja hälytykset alusta alkaen. Hierarkkinen avainhallinta vasta, kun mitattu pyyntökustannus ylittää noin 100 USD/kk. | Ei ennenaikaista monimutkaisuutta |

Periaatteet 2–6 ovat samalla tietosuojaperiaatteita. Tässä
arkkitehtuurissa **tietojen minimointi ja kustannusten minimointi ovat
sama asia**: jokainen purkamatta jätetty kenttä on sekä säästetty
KMS-kutsu että henkilötieto, joka ei käynyt muistissa.

### 2.2 Mistä ei säästetä

| Ei säästetä | Säästö olisi | Miksi ei |
| --- | --- | --- |
| Käyttötarkoituskohtaiset avaimet | 1 USD/kk | Erottelu ja vaikutusalue |
| Kenttäkohtainen kertakäyttöinen DEK | – | Nonce-turvallisuus |
| Riippumaton varmennus rewrapissa ja palautuksessa | Senttejä | Vaihdon turvaehto |
| KMS-kutsu jokaisessa purussa (ei välimuistia) | < 0,05 USD/kk versiossa 1.0 | Avaimen elinikä, mitätöinnin välittömyys, auditointi |
| KMS-tapahtumien auditointi | Lähes 0 | Auditointi |
| Avainkierto | 1–4 USD/kk | Vaatimus |
| Kutsumanimen, GPS-yhteenvedon ja vapaatekstien suojaus | 0,08 USD/org/kk normaalikäytössä (raskas: 1,47) | Henkilötietoja |
| Fail closed -käyttäytyminen | – | Ei koskaan selväkielistä varapolkua |

### 2.3 Halvin turvallinen 1.0-kokoonpano

| Osa | Ratkaisu | USD/kk |
| --- | --- | ---: |
| KEK: `business-field` | KMS Customer Managed Key | 1,00 |
| KEK: `authenticator-seed` | KMS Customer Managed Key | 1,00 |
| KMS-pyynnöt | Alle 20 000 / kk tai muutama sentti | 0,00–0,05 |
| HMAC-salaisuudet (2 kpl) | Parameter Store SecureString, standard | 0,00 |
| Kehitys, testit, CI | `DevKeyProvider`, ei AWS-resursseja | 0,00 |
| Staging | Avaimet vain julkaisutestin ajaksi | Noin 0,50 / testiviikko |
| Auditointi | CloudTrail-tapahtumahistoria ja enintään yksi polku | 0,00 |
| Verkko | Ei VPC-rajapintapistettä | 0,00 |
| Seuranta | Budgets, 6 hälytystä, kuukausitarkistus | 0,00 |
| **Yhteensä** | | **2,00–2,05** |

Tämä kokoonpano käyttää nykyistä turvallisuuskerrosta sellaisenaan. Siihen
ei sisälly yhtään kryptografista kompromissia.

## 3. Sitovat suunnittelusäännöt SEC-V1-05:lle

Kun liiketoimintakenttien salaus suunnitellaan, seuraavat neljä sääntöä
kannattaa asettaa hyväksymisehdoiksi. Ne on halpa toteuttaa alussa ja
kallis lisätä jälkikäteen.

| # | Sääntö | Tarkastus |
| --- | --- | --- |
| R1 | **Näkymäkohtaiset skeemat.** Mikään listapäätepiste ei palauta salattua kenttää, jota sen näkymä ei näytä. | Testi: listavastauksessa ei ole osoite- tai yhteystietokenttiä. |
| R2 | **Yksi avaus kirjekuorta kohden pyynnössä.** Sama kirjekuori avataan pyynnön aikana enintään kerran, eikä mitään säilytetä pyyntöjen välillä. | Testi laskevalla KMS-testiasiakkaalla: viikkokalenterin kutsut = eri kirjekuorten määrä. |
| R3 | **Ei SQL-operaatioita salatekstillä.** Ei lajittelua, ryhmittelyä, yhdistämistä tai vertailua salatulla sarakkeella. Ryhmittely tunnisteilla. Yhtäsuuruushaku vain hyväksytyllä sokkoindeksillä. | Katselmointi: `ORDER BY`, `GROUP BY`, `||` ja `lower()` eivät kohdistu salattuihin sarakkeisiin. |
| R4 | **Sivutus ja yläraja.** Jokaisella salattuja kenttiä palauttavalla listalla on sivukoon yläraja. | Testi: rajan ylittävä pyyntö hylätään tai rajataan. |

Laskeva KMS-testiasiakas (`measurements/measure.py`,
`CountingKmsClient`) sopii R2:n regressiotestin malliksi: KMS-kutsujen
määrä näkymää kohden voidaan lukita testiin, jolloin N+1-ilmiö ei pääse
palaamaan huomaamatta.

Samassa suunnittelussa on ratkaistava (päätökset kuuluvat
Security-agentille):

| Päätös | Vaikutus kustannukseen |
| --- | --- |
| AAD:n revision tarkkuus: rivi vai kenttä | Rivikohtainen revisio pakottaa sinetöimään kaikki kentät uudelleen jokaisessa muokkauksessa (jopa 7 Decrypt + 7 GenerateDataKey yhden sijasta) |
| Uusi AAD-versio, joka sitoo organisaation (`aad.py:31-37`) | Ei kustannusvaikutusta. Edellytys. |
| Ryhmitetyt kirjekuoret (OPT-11) | −43 % Nimimallin pyynnöistä |
| Aliaksen salaus (OD-A-15) | +0,08 USD/org/kk, jos salataan |
| Sokkoindeksi kirjautumisen sähköpostille | Kolmas HMAC-salaisuus, 0 USD |
| Sivutuksen lajitteluperuste | Ei kustannusvaikutusta. Vaikuttaa käytettävyyteen. |

## 4. Vaiheistus

| Vaihe | Sisältö | Kustannus | Edellytys |
| --- | --- | --- | --- |
| A. Päätökset | Luvun 6 avoimet kysymykset Security-agentille: kiertomekanismi, HMAC-salaisuuksien avain, todistusavainten hallussapito, auditointilokien säilytys, palautumisen aluevaatimus | 0 | Tämän selvityksen hyväksyntä |
| B. SEC-V1-05:n suunnittelu | Kenttäsalauksen suunnitelma säännöillä R1–R4. AAD-versio. Päätös OPT-11:stä. | 0 | Vaihe A |
| C. AWS-perustan suunnittelu | Avaimet, avainkäytännöt, IAM-roolit, Parameter Store, CloudTrail, throttling, budjetit ja hälytykset infrastruktuurikoodina. Pilvikatselmus, jota `kms_key_provider.py:30-33` edellyttää. | 0 | Vaihe A |
| D. Mittaus oikeaa KMS:ää vasten | Viikon testijakso tilapäisillä avaimilla: viive, virhekoodit, CiphertextBlobin koko, metriikat, tämän selvityksen vahvistamattomat kohdat. | Alle 1 USD | Vaiheet B ja C, erillinen lupa AWS-resursseille |
| E. 1.0:n käyttöönotto | Kaksi avainta, seuranta päällä ensimmäisestä päivästä. | 2,00 USD/kk | Tuotantohyväksyntä |
| F. 2.0:n skaalaus | Organisaatiokohtaiset kiintiöt. OPT-07:n arviointi mitatusta käytöstä, jos pyyntökustannus ylittää noin 100 USD/kk. | Mitatun mukaan | Tuotantodata |

**Suositeltu seuraava rakennusvaihe on vaihe A**, ja sen jälkeen
SEC-V1-05:n suunnittelu (vaihe B).

## 5. Budjettivaikutus

| Erä | Vuosi 1 | Vuosi 3+, automaattikierto | Vuosi 3+, epookkikierto |
| --- | ---: | ---: | ---: |
| KMS-avaimet (2) | 2,00 | 6,00 | 2,50 |
| KMS-pyynnöt | 0,00–0,05 | 0,00–0,05 | 0,00–0,05 |
| Kuittitallennuksen avain, kun toteutetaan | +1,00 | +3,00 | +1,25 |
| **Kryptografia yhteensä** | **2,00–3,05** | **6,00–9,05** | **2,50–3,80** |
| Osuus 5 USD:n tavoitteesta | 40–61 % | 120–181 % | 50–76 % |

Tavoitebudjetti on kryptografian osalta realistinen ensimmäisenä vuonna.
Sen jälkeen se riippuu avainkierron mekanismista. Muun infrastruktuurin
(Lambda, API Gateway, Aurora DSQL, S3, lokit) kustannuksia ei ole
analysoitu tässä selvityksessä.

## 6. Avoimet kysymykset ja vahvistamattomat oletukset

### 6.1 Päätettävät asiat

| # | Kysymys | Vaikutus | Päättäjä |
| --- | --- | --- | --- |
| Q1 | Mikä avainkierron mekanismi ja jakso vaaditaan: KMS:n automaattinen kierto, sovelluksen epookkikierto vai molemmat? ADR-päätökset eivät olleet luettavissa. | 2,50–6,00 USD/kk | Security |
| Q2 | Saavatko HMAC-salaisuudet käyttää AWS:n hallinnoimaa `aws/ssm`-avainta, vai vaaditaanko oma CMK? | 0 tai +1 USD/kk | Security |
| Q3 | Missä palautumisen todistusavaimet säilytetään? | 0 tai +2 USD/kk | Security |
| Q4 | Edellyttääkö palautumisvaatimus avainten saatavuutta toisella alueella? | 0 tai +2 USD/kk | Security, arkkitehtuuri |
| Q5 | **Ratkaistu 10.12.2026: salataan.** Salataanko alias (OD-A-15)? | +0,08 USD/org/kk | Security, Privacy |
| Q6 | Miten GPS-yhteenveto suojataan? | Merkityksetön | Security, Privacy |
| Q7 | Vaaditaanko kuittitallennukselle oma KMS-avain, kuten PRIV-01 esittää? | +1 USD/kk | Security |
| Q8 | Kuinka kauan KMS-auditointilokeja säilytetään? | S3-tallennus | Security, Privacy |
| Q9 | Onko SEC-V1-05 osa 1.0-julkaisua? | Määrää, onko 1.0:n pyyntökustannus 0 vai 0,05–0,23 USD/kk | Tuoteomistaja |
| Q10 | Tarvitseeko Lambda VPC:n Aurora DSQL -yhteyttä varten? | 0 tai 7,67 USD/kk/AZ | Arkkitehtuuri |

### 6.2 Vahvistamattomat oletukset

| Oletus | Missä käytetty | Miten vahvistetaan |
| --- | --- | --- |
| SEC-V1-05 salaa jokaisen hyväksytyn AAD-kentän omalla kirjekuorellaan | Kaikki liiketoimintatoimintojen luvut | SEC-V1-05:n suunnitelma |
| Kuormitustasot (`06` luku 2) | Skenaariot | Tuotantomittaus |
| KMS-kutsun viive noin 10 ms | Suurten listojen toteutettavuus, Lambdan kesto | Vaihe D |
| CiphertextBlob 184 tavua | Tallennusarvio | Vaihe D |
| KMS:n 20 000 pyynnön kiintiö on pysyvä | Enintään 0,06 USD/kk | AWS:n hinnoittelusivu käyttöönottohetkellä |
| Estettyjä pyyntöjä ei laskuteta tai ne laskutetaan | Häiriötilanteen kustannus | AWS:n dokumentaatio tai tuki |
| Poistoa odottavaa avainta ei laskuteta | Tilapäisten avainten hinta | AWS:n dokumentaatio |
| Aurora DSQL salaa levossa AWS:n omistamalla avaimella ilman lisämaksua | Ei kolmatta avainta tietokannalle | AWS:n dokumentaatio |
| Cost Anomaly Detection on maksuton | Seurannan hinta | AWS:n hinnoittelusivu |
| KMS:n pyydettyjen kiertojen enimmäismäärä (25 vai 10) | Ei vaikuta suositukseen | AWS:n dokumentaatio |

Kaikki AWS-hintojen vahvistamattomat kohdat: `04` luku 5.

### 6.3 Mitä ei voitu tehdä

- SEC-01–SEC-13:n hyväksyntäraportteja, uhkamallia ja ADR-päätöksiä ei
  voitu lukea, koska ne eivät ole tässä työpuussa.
- Liiketoimintatoimintojen palvelutason kutsuketjua ei voitu mitata,
  koska kenttäsalausta ei ole toteutettu.
- Oikeaa AWS KMS:ää ei kutsuttu (kielletty tässä vaiheessa).
- Projektin omaa testisarjaa ei ajettu, koska koodia ei muutettu.

## 7. Riippumaton katselmointi

Katselmointi tehtiin dokumenttien valmistuttua erillisellä
katselmoijalla, joka ei osallistunut analyysiin. Löydökset ja korjaukset
on kirjattu alle.

Tulos näkökulmittain: kryptografinen turvallisuus, AWS-arkkitehtuuri,
kustannuslaskelmat, serverless ja Aurora DSQL sekä GDPR ja minimointi:
kaikki **hyväksytty huomautuksin**. Vakavia (HIGH) löydöksiä ei ollut.

Tarkistettu: kustannusmalli ajettu uudelleen (tulos sama), skenaariotaulukoiden
kaikki 720 solua, noin 60 muissa dokumenteissa lainattua lukua,
mittaustulosten operaatiomäärät ja 44 lähdekoodiviittausta.

| # | Vakavuus | Löydös | Korjaus |
| --- | --- | --- | --- |
| F1 | MEDIUM | Organisaatioeristys esitettiin jo toteutettuna DEK-tasolla, vaikka scope on tänään ympäristökohtainen | Korjattu: `02` luvut 2.3, 3 ja 4, `08` luku 1. Organisaatiokohtainen scope on suosituksen edellytys. |
| F2 | MEDIUM | Kiinteän kustannuksen osuus yleistetty liikaa | Korjattu: README luku 3 |
| F3 | MEDIUM | Aliaksen salauksen 0,08 USD esitetty enimmäisarvona | Korjattu: `08`, `10` (raskas käyttö 1,47 USD) |
| F4 | MEDIUM | S1 kutsuttu mitatuksi, vaikka määrät ovat arvioita | Korjattu: `06` luku 4 |
| F5 | MEDIUM | Pahin pyyntö ei ole viikkokalenteri vaan optimoimaton kirjauslomake | Korjattu: `08` luku 4.2, `07` OPT-10 |
| F6 | MEDIUM | Paikan ja reitin nimi sekä kuitin myyjä puuttuivat tietosuoja-arviosta | Korjattu: `05` luku 2, `08` luku 6 |
| F7–F15 | LOW | Sanamuotoja, kaksi riviviittausta, OPT-12:n vaihteluväli, SSM-rajapintapiste, esimerkkien ja mallin ero | Korjattu |

Vahvistamatta jäi: KMS:n CloudWatch-metriikan yksityiskohdat, eu-north-1:n
pyyntökiintiö, Aurora DSQL:n oletussalaus ja VPC-tarve, Lambdan
ympäristömuuttujien oletusavain (`aws/lambda` voi lisätä yhden laskutettavan
Decrypt-kutsun kylmäkäynnistystä kohden) sekä KMS HMAC -vaihtoehdon
kutsumäärä (arvio ilman koodiviitettä).
