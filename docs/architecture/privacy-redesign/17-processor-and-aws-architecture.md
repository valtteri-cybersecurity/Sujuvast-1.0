# 17 – Käsittelyketju, AWS ja alikäsittelijät

Laadittu 10.12.2026. Tulevan infrastruktuurin suunnitteluedellytykset
tietosuojan näkökulmasta. AWS-tiedot on tarkistettu 9.12.2026 AWS:n
julkisilta sivuilta (README luku 5). Tämä ei ole infrastruktuurin
toteutussuunnitelma eikä turvallisuusarvio.

## 1. Käsittelyketju

| Taho | Rooli (todennäköinen) | Käsittelee | Sopimus |
| --- | --- | --- | --- |
| Yrittäjä tai yritys | Rekisterinpitäjä | Asiakkaidensa ja työntekijöidensä tiedot | – |
| Sujuvastin ylläpitäjä | Käsittelijä | Kaiken järjestelmään tallennetun | Käsittelysopimus (19) |
| Amazon Web Services EMEA SARL ja AWS:n luettelossa nimetyt yhteisöt | Alikäsittelijä | Tietokannan, tiedostot, lokit, avaimet | AWS Customer Agreement, Service Terms 1.14, AWS DPA |
| Muut | Ei ole versiossa 1.0 | – | – |

AWS:n GDPR-sivun mukaan AWS toimii asiakassisällön osalta käsittelijänä
ja omien tilitietojensa osalta rekisterinpitäjänä. AWS:n sopimuspuolen
tarkka yhteisö riippuu tilin tiedoista ja on tarkistettava tililtä.

Alikäsittelijäluettelo versiolle 1.0 (käsittelysopimuksen liitteen
lähtötieto):

| Alikäsittelijä | Palvelu | Tiedot | Alue |
| --- | --- | --- | --- |
| AWS | Tietokanta, objektitallennus, laskenta, avainhallinta, lokit, ajastus | Kaikki dokumentin 14 tietoryhmät 1–14 | Yksi EU-alue (OD-A-07) |

## 2. Suunnitellut ja käytössä olevat palvelut

**Tällä hetkellä käytössä: ei mitään.** Sovellus ajetaan kehitysympäristössä
paikallista PostgreSQL:ää vasten. Tuotantoympäristöä ei ole.

| Palvelu | Tila | Käyttö | Henkilötietoja |
| --- | --- | --- | --- |
| Tietokanta: Aurora DSQL tai Aurora PostgreSQL | Suunniteltu. Valinta avoin (03 luku 14). | Liiketoiminta- ja tunnistautumistiedot | Kyllä |
| S3 | Suunniteltu | Kuitit, poistokirjanpito, väliaikainen vientipaketti | Kyllä (kuitit) |
| KMS | Suunniteltu (Security-arkkitehtuuri) | Kirjekuorisalauksen avaimet, tallennuksen salaus | Ei sisältöä |
| Lambda ja API Gateway (SST) | Suunniteltu | API ja ajastetut tehtävät | Käsittelee muistissa |
| EventBridge Scheduler tai vastaava | Suunniteltu | Ajastus | Ei |
| CloudWatch Logs | Suunniteltu | Lokit | Käyttäjätunnisteita; ei asiakastietoja |
| CloudTrail | Suunniteltu | Hallintatapahtumat, tallennuksen pääsytapahtumat | Ylläpitäjän tunnisteita, objektiavaimia |
| Staattisen sisällön jakelu (frontend) | Suunniteltu | Sovelluksen tiedostot | Ei |
| Sähköposti (SES) | Ei suunniteltu versioon 1.0 | Luku 9 | – |
| Push-ilmoitukset (SNS tai laitealustat) | Ei suunniteltu versioon 1.0 | Luku 9 | – |
| Kartta-, sijainti- tai analytiikkapalvelut | **Ei käytetä** | – | – |
| Tekstintunnistus tai tekoälypalvelut | **Ei käytetä** | – | – |

Jokainen uusi palvelu, joka käsittelee henkilötietoja, lisätään tähän
taulukkoon ja alikäsittelijäluetteloon ennen käyttöönottoa.

## 3. AWS:n sopimusehdot

Tarkistettu 9.12.2026. Luonne: [SOPIMUS].

| Asia | Havainto | Lähde |
| --- | --- | --- |
| Käsittelysopimus | AWS:n Data Processing Addendum on osa palveluehtoja ja soveltuu automaattisesti, kun AWS:ää käytetään henkilötietojen käsittelyyn GDPR:n piirissä | Service Terms, kohta 1.14.1 (päivitetty 4.12.2026) |
| Vakiolausekkeet | Sisältyvät ehtoihin siirtoja varten | Service Terms, kohta 1.14.3 |
| Iso-Britannia ja Sveitsi | Omat lisäehdot | Service Terms, kohta 1.14.4 |
| Alikäsittelijät | AWS julkaisee luettelon. Infrastruktuuripalvelut (tallennus, laskenta, tietokanta, avainhallinta) kuuluvat alueen infrastruktuuriyhteisölle; eu-north-1:ssä Amazon Data Services Sweden AB. | Sub-processors (päivitetty 30.10.2026) |
| Tukiyhteisöt | Luettelossa on EU:n ulkopuolisia yhteisöjä tukipalveluille. Ne käsittelevät asiakassisältöä vain, jos asiakas jakaa sitä tukipyynnössä. | Sub-processors |
| Palvelukohtaiset alikäsittelijät | Lokipalvelu mainitaan luettelossa vain tekoälyominaisuuksien yhteydessä. Sähköposti- ja viestipalveluilla on omia palvelukohtaisia alikäsittelijöitä tietyillä alueilla ja viestityypeillä. | Sub-processors |
| EU–US Data Privacy Framework | Ei mainittu AWS:n GDPR-sivulla tarkistushetkellä | GDPR Center |

Mitä tästä seuraa:

- Ylläpitäjän ei tarvitse neuvotella erillistä sopimusta AWS:n kanssa,
  mutta ehdot on luettava ja tallennettava versioineen osaksi
  dokumentaatiota (19).
- AWS:n alikäsittelijäluettelon muutoksia on seurattava. Menettely:
  tarkistus määrävälein ja aina ennen uuden palvelun käyttöönottoa.
  AWS:n tarjoama ilmoitusmekanismi tarkistetaan vaiheessa INF-1.
- Rekisterinpitäjälle annettava yleinen lupa alikäsittelijöihin ja
  muutosilmoitusmenettely kirjataan käsittelysopimukseen (DPA-REQ-005).
- Ehdot muuttuvat. Tämän dokumentin havainnot kuvaavat tilannetta
  tarkistuspäivänä.

## 4. Alueet ja kansainväliset siirrot

| Asia | Suunnitelma |
| --- | --- |
| Alue | Yksi EU-alue kaikille palveluille. Ehdotus: eu-north-1 (Tukholma). Aurora DSQL on AWS:n dokumentaation mukaan saatavilla siellä. Muiden palvelujen saatavuus tarkistetaan vaiheessa INF-1 (OD-A-07). |
| Monialuekäyttö | Ei versiossa 1.0. Aurora DSQL:n monialueklusterit ja S3:n aluereplikointi jätetään pois. |
| Globaalit palvelut | Osa AWS:n hallintatason palveluista (tunnistus, laskutus, osa DNS- ja jakelupalveluista) toimii alueesta riippumatta. Niihin ei viedä asiakassisältöä. Frontendin jakelu sisältää vain sovelluksen tiedostot. |
| Tukipyynnöt | Tuotantodataa (tietokantavedoksia, kuitteja, lokeja, joissa on tunnisteita) ei liitetä tukipyyntöihin. Tämä on organisatorinen sääntö (19). |
| Ylläpitäjän oma pääsy | Jos ylläpitäjä käyttää järjestelmää EU:n ulkopuolelta, se on siirto. Sääntö kirjataan ylläpidon ohjeeseen. |
| Kehitystyökalut | Luku 12 |

EU-alueen valinta ei yksin osoita, ettei siirtoja tapahdu. Jäljelle
jäävät: AWS:n konsernin sisäinen käsittely ehtojen mukaisesti,
tukitilanteet ja kolmansien maiden viranomaisten mahdolliset
tietopyynnöt palveluntarjoajalle. Näiden arviointi (siirron
vaikutustenarviointi) on avoin (OD-L-10).

## 5. Kuittien objektitallennus

| Asia | Vaatimus | Luonne |
| --- | --- | --- |
| Säiliöt | Kolme erillistä käyttötarkoitusta: kuitit, poistokirjanpito, väliaikaiset vientipaketit. Erilliset säiliöt tai vähintään erilliset etuliitteet omilla säännöillään. | SUOSITUS |
| Julkisuus | Julkinen pääsy estetty tili- ja säiliötasolla. Ei julkisia käyttöoikeuslistoja, ei verkkosivutilaa. | SUOSITUS |
| Avainrakenne | `receipts/<organisaatio>/<uuid>`. Organisaatio avaimessa mahdollistaa organisaatiokohtaisen poiston ja pääsyn rajauksen. | SUJUVAST |
| Pääsy | Vain sovelluksen ja ajastettujen tehtävien roolit. Sovellusrooli saa luoda allekirjoitettuja osoitteita ja lukea objektin metatiedot ja alun. Poistorooli saa poistaa versioita. | SUOSITUS |
| Allekirjoitetut osoitteet | Lataus palvelimelle: 5 minuuttia, sidottu avaimeen, tyyppiin, kokoon ja tiivisteeseen. Lataus käyttäjälle: 60 sekuntia. Osoite luodaan vasta autorisoinnin jälkeen. | SUJUVAST |
| Salaus levossa | Palvelinpuolen salaus KMS-avaimella | SUOSITUS |
| Siirto | Vain TLS. Säiliön sääntö hylkää salaamattomat pyynnöt. | SUOSITUS |
| Versiointi | Dokumentti 15 luku 5: poisto käsittelee kaikki versiot. Elinkaarisääntö poistaa ei-nykyiset versiot, vanhentuneet poistomerkinnät ja kesken jääneet moniosaiset lataukset. | SUJUVAST |
| Pääsylokit | Objektitason luku- ja poistotapahtumat kirjataan (loukkausten selvittäminen). Lokit sisältävät avaimia, eivät sisältöä. | SUOSITUS |
| Sisällön tarkistus | Palvelin tarkistaa koon, tiivisteen ja tiedostotyypin tunnisteen sekä hylkää JPEG-tiedoston, jossa on EXIF-lohko. Haittaohjelmatarkistus: Security-agentin arvioitava (OD-A-11). | SUJUVAST |
| CORS | Vain sovelluksen oma alkuperä, vain tarvittavat metodit | SUOSITUS |
| Poistokirjanpidon säiliö | Vain lisäys sovelluksen rooleille. Ei poisto-oikeutta. Oma säilytysaika (15 luku 7). | SUJUVAST |

Tallennuksen IAM-säännöt, avainkäytännöt ja verkkorajaukset ovat
suojattuja resursseja: niiden toteutus kuuluu vaiheeseen INF-1
Security-agentin katselmoinnilla.

## 6. Avainhallinta (KMS)

Tämä suunnitelma ei muuta salausarkkitehtuuria. Tietomallin näkökulmasta:

| Asia | Vaatimus |
| --- | --- |
| Nykyinen kirjekuorisalaus | Säilyy sellaisenaan (Security-arkkitehtuuri) |
| Kuittitallennus | Oma KMS-avain tallennuksen palvelinpuolen salaukseen, erillään sovelluksen kenttäsalauksen avaimista |
| Avainten alue | Sama EU-alue kuin tiedoilla |
| Pääsy avaimiin | Vain roolit, jotka tarvitsevat salauksen tai purun. Ylläpitäjän henkilökohtaisilla tunnuksilla ei pureta tuotantodataa tavanomaisessa ylläpidossa. |
| Avaimen poisto | Ei käytetä henkilötietojen poistokeinona (15 luku 9) |
| Avainten käyttöloki | Hallintatapahtumien lokissa (loukkausten selvittäminen) |
| Palautus | Varmuuskopio on käyttökelvoton ilman avaimia: avainten saatavuus on osa palautusmenettelyä (Security-arkkitehtuurin palautuspaketit) |

## 7. Laskenta ja ajastetut funktiot

| Funktio | Käynnistys | Tietokantarooli | Tallennusoikeus |
| --- | --- | --- | --- |
| API | HTTP-pyyntö | Sovellusrooli; tunnistautumisen roolit nykyisen mallin mukaan | Allekirjoitus, metatietojen luku |
| Poisto-API:n tuhoava osa | API:n sisältä erillisellä yhteydellä | `privacy_erasure` | Versioiden poisto |
| Automaattinen kuittaus | Ajastus (esim. tunnin välein) | `scheduled_maintenance` | – |
| Säilytysajo | Ajastus (esim. kerran vuorokaudessa) | `privacy_erasure` | Versioiden poisto |
| Siivous ja täsmäytys | Ajastus | `scheduled_maintenance` | Luettelointi, poisto |
| Operaattorin työkalut | Käsin, nimetyllä tunnuksella | `offboarding`, `privacy_erasure` | Poisto, vientipaketin kirjoitus |

Vaatimukset:

- Jokainen funktio saa vain oman roolinsa tunnukset. Sovelluksen
  API-funktiolla ei ole poistoroolin tunnuksia muualla kuin poistoa
  suorittavassa osassa (toteutustapa: erillinen funktio, jota API
  kutsuu, tai erillinen salaisuus; päätetään vaiheessa INF-2).
- Funktiot ovat tilattomia. Väliaikaishakemisto tyhjennetään ajon
  lopussa (15 luku 8).
- Ajastetut funktiot käsittelevät rajatun erän ja ovat toistettavia.
- Funktion aikakatkaisu ja muisti mitoitetaan vientien mukaan.
  Organisaation vienti, joka ei mahdu yhteen ajoon, tehdään operaattorin
  työkalulla.
- Salaisuudet (tietokantatunnukset) säilytetään salaisuuksien
  hallinnassa, ei ympäristömuuttujissa selväkielisinä. Toteutus kuuluu
  Security-arkkitehtuuriin.

## 8. Lokit ja telemetria

| Lokilähde | Sisältö | Henkilötietoja | Vaatimus |
| --- | --- | --- | --- |
| Sovelluksen lokit | Poikkeusluokat, pyyntöjen tunnisteet, ajastettujen ajojen lukumäärät | Ei asiakastietoja | Säilytysaika asetetaan erikseen jokaiselle lokiryhmälle. Oletussäilytykseen ei luoteta (tarkistetaan vaiheessa INF-2). |
| API-yhdyskäytävän pääsylokit | Polku, metodi, tila, kesto | Polussa sisäisiä tunnisteita | Kyselyparametrit jätetään pois lokimuodosta (asiakashaku `q` voi sisältää aliaksen osan). IP-osoite on henkilötieto: kirjataan vain, jos Security-arkkitehtuuri sitä vaatii, ja säilytetään lyhyesti. |
| Tallennuksen pääsylokit | Objektiavain, toiminto, rooli | Ei sisältöä | Säilytysaika |
| Hallintatapahtumat | Ylläpitäjän toimet | Ylläpitäjän tunnisteet | Säilytysaika, pääsy rajattu |
| Tietokannan lokit | Virheet, hitaat kyselyt | Kyselylokit voivat sisältää parametreja | Parametrien kirjaus pois päältä. Lauseiden kirjaus pois tuotannossa. |
| Frontend ja mobiilisovellus | Ei etälokitusta | – | Ei kolmannen osapuolen virheraportointia |

Telemetriaa, käyttöanalytiikkaa tai seurantaa ei ole. Lokien
kenttätasoinen sisältö todennetaan testillä AT-22.

## 9. Tulevat ulkoiset sähköposti- ja ilmoituspalvelut

Versio 1.0 ei lähetä sähköpostia eikä push-ilmoituksia. Kun ne
lisätään (esimerkiksi salasanan palautus tai muistutukset):

| Asia | Vaatimus |
| --- | --- |
| Sisältö | Viestissä ei ole asiakkaan aliasta, käynnin tietoja eikä muistiinpanoja. Viesti kertoo, että sovelluksessa on jotain katsottavaa. |
| Vastaanottaja | Vain käyttäjä (sähköposti on jo tilitieto) |
| Palveluntarjoaja | Lisätään alikäsittelijäluetteloon ennen käyttöönottoa. Alue ja palvelukohtaiset alikäsittelijät tarkistetaan (AWS:n luettelossa viestipalveluilla on omia merkintöjään). |
| Push-ilmoitukset | Kulkevat laitealustan (Apple, Google) kautta, jotka ovat silloin uusia vastaanottajia tai käsittelijöitä. Sisältösääntö on sama. |
| Tietomalli | Ilmoitusasetukset lisätään tauluun `user_settings` vasta silloin (03 luku 10.2) |
| Dokumentaatio | Tietosuojaseloste, käsittelysopimuksen liite ja dokumentti 14 päivitetään |

## 10. Varmuuskopiointi ja palautus

| Asia | Vaatimus |
| --- | --- |
| Tietokanta | Hallitun palvelun automaattiset varmistukset samalla alueella. Säilytysaika asetetaan lyhimmäksi, joka täyttää palautustarpeen (OD-L-04). |
| Käsin otetut tilannevedokset | Jokaisella on vanhenemispäivä ja omistaja. Ei pysyviä vedoksia. |
| Kuittitallennus | Ei erillistä varmuuskopiota, jos versiointi tai palvelun kestävyys katsotaan riittäväksi. Jos varmuuskopio tehdään, poiston on ulotuttava siihen tai sen on vanhennuttava lyhyessä ajassa. |
| Poistokirjanpito | Ei kuulu tietokannan varmuuskopioon. Säilyy erikseen ja pidempään. |
| Palautusmenettely | Kirjallinen ohje: palautus → migraatiot → uudelleenajo → täsmäytys → avaus (15 luku 7) |
| Palautusharjoitus | Vähintään kerran ennen tuotantoa ja sen jälkeen määrävälein (AT-17, AT-18) |
| Palautus toiseen ympäristöön | Tuotannon varmuuskopiota ei palauteta kehitys- tai testiympäristöön |
| Dokumentointi | Varmuuskopioiden säilytysaika kerrotaan rekisterinpitäjälle (poiston viimeinen päivä) |

## 11. Ylläpito- ja tukipääsy

| Pääsy | Sääntö |
| --- | --- |
| AWS:n henkilöstö | AWS:n ehtojen ja kuvausten mukaan. Ylläpitäjä ei myönnä pääsyä asiakassisältöön tukipyynnöissä. |
| Ylläpitäjä, sovellustaso | Ei jäsenyyttä asiakasorganisaatioissa (13 luku 6) |
| Ylläpitäjä, infrastruktuuri | Henkilökohtaiset tunnukset, monivaiheinen tunnistautuminen, vähimmät oikeudet. Tuotantotietokantaan ei kirjauduta käsin tavanomaisessa ylläpidossa. |
| Hätäpääsy | Erillinen menettely, joka kirjataan ja josta ilmoitetaan rekisterinpitäjälle, jos asiakasdataa katsottiin. Menettelyn määrittely kuuluu Security-arkkitehtuuriin. |
| Käyttäjätuki | Ei etäyhteyttä käyttäjän istuntoon. Ei kuvakaappauksia asiakastiedoista. |

## 12. Kehitysympäristöt ja tekoälypalvelut

Sujuvastia kehitetään tekoälyavusteisilla työkaluilla. Siksi:

| Sääntö | Toteutus |
| --- | --- |
| Tuotannon asiakastietoja, kuitteja tai sijaintitietoja ei luovuteta kehityksessä käytettäville tekoälypalveluille | Kehitysagenteilla ei ole tuotannon tunnuksia eikä verkkoyhteyttä tuotantoon. Tuotantodataa ei kopioida kehityskoneelle. |
| Kehitys ja testit käyttävät synteettistä dataa | Testidata ja esikatseludata ovat keksittyjä (07 luku 2.4). Oikean näköisiä nimiä vältetään. |
| Vianetsintä tuotannossa | Tehdään lokeista, joissa ei ole asiakastietoja. Jos tuotantorivin sisältöä on tarkasteltava, se tehdään ilman tekoälytyökaluja ja kirjataan. |
| Käyttäjien virheilmoitukset | Käyttäjää ohjataan kuvaamaan ongelma ilman asiakastietoja |
| Poikkeus | Vaatii erillisen, hyväksytyn käsittelyratkaisun: sopimus palveluntarjoajan kanssa, lisäys alikäsittelijäluetteloon ja rekisterinpitäjän lupa |
| Sijaintidata | Mittauksen kehitys ja testaus tehdään syötetyillä testisijainneilla tai kehittäjän omilla matkoilla, joita ei tallenneta |

Tämä on organisatorinen kontrolli, jota tukee tekninen erottelu
(erilliset tilit tai ympäristöt tuotannolle ja kehitykselle).

## 13. Lähteet

Tarkistettu 9.12.2026.

| Lähde | Osoite | Tarkistettu sisältö |
| --- | --- | --- |
| AWS GDPR Center | https://aws.amazon.com/compliance/gdpr-center/ | AWS:n roolit, vakiolausekkeet |
| AWS Service Terms | https://aws.amazon.com/service-terms/ | Kohta 1.14 (päivitetty 4.12.2026) |
| AWS Sub-processors | https://aws.amazon.com/compliance/sub-processors/ | Luettelo (päivitetty 30.10.2026) |
| Aurora DSQL -käyttöopas | https://docs.aws.amazon.com/aurora-dsql/latest/userguide/ | Alueet, tuetut ja tukemattomat ominaisuudet (osin vahvistettu) |
| Projektin oma arvio | `docs/aurora_dsql_compatibility.md` (23.11.2026) | DSQL-yhteensopivuus |

Vahvistamatta tällä tarkistuksella: AWS:n ilmoitusmekanismi
alikäsittelijämuutoksista, lokiryhmien oletussäilytys nykyisissä
palveluversioissa, muiden palvelujen kuin Aurora DSQL:n saatavuus
alueella eu-north-1. Nämä tarkistetaan vaiheessa INF-1.
