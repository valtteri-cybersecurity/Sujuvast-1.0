# 12 – GDPR:n arkkitehtuurivaatimukset

> **Päivitetty, revisio 2 (10.12.2026):** nykyinen henkilöasiakasrakenne
> säilyy Nimimallina ja Alias-malli rakennetaan rinnalle. Muutokset:
> `20-revision-2-profile-architecture.md`. Ristiriidassa dokumentti 20 on
> voimassa.

Laadittu 10.12.2026. GDPR:stä johdetut tekniset ja organisatoriset
suunnitteluvaatimukset. Tämä ei ole vaatimustenmukaisuusarvio: yksikään
vaatimus ei ole täytetty pelkän suunnitelman perusteella.

## 1. Lähtökohdat

- Artiklaviittaukset tarkoittavat asetusta (EU) 2016/679. Asetuksen
  tekstiä ei voitu hakea EUR-Lexistä tämän työn aikana (README luku 5).
  Viittaukset perustuvat asetuksen tunnettuun tekstiin ja on
  tarkistettava ennen virallisia dokumentteja.
- Vaatimuksen luonne on merkitty README:n luvun 4 mukaisesti. Merkintä
  [SITOVA] koskee artiklan velvoitetta. Sarake "Sujuvastin ratkaisu" on
  aina suositus tai Sujuvastin oma valinta, ei ainoa tapa täyttää
  velvoite.
- Velvoitteen kohde on pääosin rekisterinpitäjä. Sujuvastin tehtävä on
  tehdä velvoitteen täyttäminen mahdolliseksi ja oletuksena helpoksi.
- Aliakset eivät anonymisoi. Kaikkea asiakkaaseen liittyvää tietoa
  käsitellään henkilötietona.

## 2. Vaatimukset

| Tunniste | Artikla | Luonne | Vaatimus | Sujuvastin ratkaisu | Viite |
| --- | --- | --- | --- | --- | --- |
| GDPR-REQ-001 | 5(1)(c), 25(1) | SITOVA | Tietojen minimointi: kerätään vain käyttötarkoituksen kannalta tarpeelliset tiedot | Asiakkaasta vain sisäinen tunniste ja alias. Ei nimeä, osoitetta, yhteystietoja eikä henkilötunnusta. Viennit sisältävät vain raportin sarakkeet. | 03 luvut 2, 5; 06 luku 11 |
| GDPR-REQ-002 | 5(1)(b) | SITOVA | Käyttötarkoitussidonnaisuus | Jokaisella tietoryhmällä on dokumentoitu käyttötarkoitus. Ei analytiikkaa, profilointia eikä toissijaista käyttöä. | 14 luku 3 |
| GDPR-REQ-003 | 5(1)(c), 25 | SITOVA + SUJUVAST | Sijaintitietojen minimointi | Koordinaatit vain laitteen muistissa mittauksen ajan. Backend saa kokonaismatkan. Ei karttapalveluja. | 03 luku 7; 06 luku 6 |
| GDPR-REQ-004 | 5(1)(d), 16 | SITOVA | Täsmällisyys ja oikaisu | Kaikki käyttäjän syöttämät tiedot ovat korjattavissa, myös toteutunut käynti ja mittaus. Mitattu arvo säilyy korjauksen rinnalla. | 16 luku 3 |
| GDPR-REQ-005 | 5(1)(e) | SITOVA | Säilytyksen rajoittaminen | Rekisterinpitäjän asetettava säilytysaika ja ajastettu poisto. Irralliset mittaukset ja kesken jääneet lataukset siivotaan. | 15 |
| GDPR-REQ-006 | 5(1)(f), 32 | SITOVA | Eheys ja luottamuksellisuus | Uudet resurssit käyttävät nykyistä autorisointia ja organisaatioeristystä. Kuitit yksityisessä tallennuksessa. | 03 luvut 12–13; 17 luku 5 |
| GDPR-REQ-007 | 5(2), 24 | SITOVA | Osoitusvelvollisuus | Tapahtumaloki tietosuojatoimista ilman henkilötietoja. Tekninen dokumentaatio tuotetaan järjestelmästä. | Luku 6; 03 luku 11 |
| GDPR-REQ-008 | 6 | SITOVA | Käsittelyllä on oltava peruste | Perusteet dokumentoidaan tietoryhmittäin. Järjestelmässä ei ole perustekohtaisia kenttiä eikä suostumusrekisteriä. | 14 luku 3; OD-L-02 |
| GDPR-REQ-009 | 9 | SITOVA + SUJUVAST | Erityisiä henkilötietoryhmiä ei käsitellä ilman poikkeusperustetta | Terveystiedoille ei ole kenttää. Palveluehdotukset eivät viittaa terveydentilaan. Vapaat tekstit on rajattu ja ohjeistettu. | Luvut 5, 7; OD-L-03 |
| GDPR-REQ-010 | 11 | SITOVA | Rekisterinpitäjän ei tarvitse säilyttää lisätietoja vain tunnistaakseen rekisteröidyn | Oikeuksia varten ei tallenneta nimeä. Tiedot haetaan rekisterinpitäjän vahvistamalla sisäisellä tunnisteella. | 16 luku 1 |
| GDPR-REQ-011 | 12–14 | SITOVA | Läpinäkyvä informointi | Järjestelmä tuottaa selosteen tarvitsemat tiedot (tietoryhmät, säilytys, vastaanottajat). Linkki selosteeseen asetuksissa. Informointi on rekisterinpitäjän tehtävä. | 16 luku 8; 19 |
| GDPR-REQ-012 | 15 | SITOVA | Oikeus saada pääsy tietoihin | Asiakaskohtainen vienti ja käyttäjän omien tietojen vienti | 16 luku 2 |
| GDPR-REQ-013 | 17 | SITOVA | Oikeus poistoon | Lopullinen poisto erillisellä toiminnolla. Arkistointi ei ole poisto. Säilytysvelvoitteen poikkeus on eroteltu. | 16 luku 4; 15 |
| GDPR-REQ-014 | 18 | SITOVA | Oikeus käsittelyn rajoittamiseen | Asiakkaan rajoitustila: tiedot säilyvät mutta eivät ole käytössä | 16 luku 5 |
| GDPR-REQ-015 | 19 | SITOVA | Ilmoitus oikaisusta, poistosta tai rajoituksesta vastaanottajille | Järjestelmä ei luovuta tietoja vastaanottajille. Vientitapahtumista näkyy, milloin tietoja on viety ulos. | 16 luku 10 |
| GDPR-REQ-016 | 20 | SITOVA | Oikeus siirtää tiedot | Koneluettava vienti (JSON, CSV). Soveltuvuus riippuu käsittelyperusteesta. | 16 luku 6 |
| GDPR-REQ-017 | 21, 22 | SITOVA | Vastustamisoikeus; ei pelkästään automaattisia päätöksiä, joilla on oikeusvaikutuksia | Ei profilointia. Vastustaminen toteutetaan rajoituksella tai poistolla. Automaattinen kuittaus on kirjanpidollinen merkintä, jonka käyttäjä voi perua. | 16 luku 7 |
| GDPR-REQ-018 | 25(2) | SITOVA | Oletusarvoinen tietosuoja | Oletuksena: ei sijaintilupaa ennen mittausta, työntekijä näkee vain omansa, kuitit vain omistajalle ja ylläpitäjälle, ei ulkoisia ilmoituksia | Luku 4 |
| GDPR-REQ-019 | 30 | SITOVA | Seloste käsittelytoimista | Tietoinventaario on selosteen lähtötieto | 14; 19 |
| GDPR-REQ-020 | 32 | SITOVA | Käsittelyn turvallisuus, myös saatavuus ja palautettavuus | Nykyiset kontrollit säilyvät. Uusia: kuittitallennuksen suojaus, erilliset tietokantaroolit, testattu palautus. | 17; 05 luku 9.2 |
| GDPR-REQ-021 | 33, 34 | SITOVA | Loukkausten havaitseminen, ilmoittaminen ja dokumentointi | Lokit ilman henkilötietoja, organisaatiokohtainen vaikutusten rajaus, tallennuksen pääsylokit. Menettely on organisatorinen. | Luku 6; OD-L-12 |
| GDPR-REQ-022 | 35 | SITOVA | Vaikutustenarviointi tarvittaessa | Lähtötiedot kootaan tästä suunnitelmasta. Tarvearvio on avoin. | Luku 9; OD-L-09 |
| GDPR-REQ-023 | 5(1)(e), 17, 32 | SITOVA + SUOSITUS | Poistettu tieto ei palaa käyttöön varmuuskopiosta; varmuuskopioiden säilytys on rajattu | Rajattu säilytysaika, poistokirjanpito tietokannan ulkopuolella ja uudelleenajo palautuksen jälkeen | 15 luvut 6–7 |
| GDPR-REQ-024 | 28, 44–49 | SITOVA + SOPIMUS | Käsittelijät ja siirrot kolmansiin maihin ovat hallinnassa | Yksi EU-alue, dokumentoitu alikäsittelijäketju, ei kartta- tai analytiikkapalveluja, tuotantodataa ei tekoälypalveluille | 17 |

## 3. Minimointi ja käyttötarkoitukset

Suunnitteluperiaate: Sujuvast tallentaa tietoa tehdystä työstä, ei
tarpeetonta tietoa ihmisistä.

| Tieto | Tarve | Ratkaisu |
| --- | --- | --- |
| Asiakkaan tunnistaminen työssä | Yrittäjän on erotettava asiakkaansa toisistaan | Alias, jonka yrittäjä valitsee. Yrittäjä tietää itse, ketä se tarkoittaa. |
| Asiakkaan oikea nimi | Laskutus ja sopimukset tehdään muualla | Ei tallenneta |
| Asiakkaan osoite | Reitin pituus | Ei tallenneta. Pituus mitataan tai kirjataan. |
| Asiakkaan yhteystiedot | Ei järjestelmän toimintoa, joka käyttäisi niitä | Ei tallenneta |
| Matkan sijainnit | Vain pituus tarvitaan | Loogiset pysähdykset ja kokonaispituus |
| Kotiosoite | Ei tarvetta | "Koti" on pysähdyksen laji |
| Käynnin sisältö | Työajan ja palvelun kirjaus | Palvelu, aika, kesto, hinta. Kuvaus rajattu. |
| Kuitti | Kulun tosite | Kuva ilman metatietoja, vähimmäismetatiedot |

Minimoinnin rajat (EDPB 4/2019: toimenpiteiden on oltava tehokkaita, ei
vain nimellisiä):

- Alias voi olla tunnistava, jos käyttäjä valitsee sellaisen.
- Käyntien ajankohdat, palvelut ja reitit yhdessä voivat yksilöidä
  henkilön, vaikka nimeä ei ole.
- Kuitissa voi olla nimiä ja osoitteita.
- Siksi mikään tietoryhmä ei ole anonyymi, ja kaikki suojataan ja
  poistetaan henkilötietoina.

Käyttötarkoitukset, käsittelyperuste-ehdotukset, rekisteröityjen ryhmät,
sijainnit, roolit ja vastaanottajat ovat dokumentissa 14.

## 4. Oletusarvoinen tietosuoja

| Asia | Oletus |
| --- | --- |
| Sijaintilupa | Ei pyydetä ennen kuin käyttäjä aloittaa mittauksen. Ei taustaseurantaa. |
| Näkyvyys | Työntekijä näkee omat käyntinsä, matkansa, mittauksensa ja kuittinsa. Ylläpitäjä näkee organisaation tiedot. |
| Ilmoitukset | Vain sovelluksen sisällä. Ei sähköpostia tai tekstiviestejä asiakkaista. |
| Säilytys | Ei automaattista poistoa ennen rekisterinpitäjän päätöstä, mutta irralliset ja keskeneräiset tiedot siivotaan aina. |
| Viennit | Tehdään vain pyynnöstä, ei tallenneta palvelimelle |
| Kuitit | Yksityisiä. Ei julkisia linkkejä. |
| Analytiikka ja seuranta | Ei ole |
| Ylläpitäjän (Sujuvast) pääsy | Ei pääsyä asiakasdataan tavanomaisessa ylläpidossa (13 luku 6) |

## 5. Erityiset henkilötietoryhmät

- Tietomallissa ei ole kenttää terveydentilalle, diagnooseille,
  lääkitykselle, hoitotoimille tai muulle 9 artiklan tiedolle.
- Palvelut ovat käyttäjän nimeämiä. Käyttöönoton ehdotukset ovat
  toimintoja ("Siivous", "Asiointiapu"), eivät hoitoa tai tilaa kuvaavia.
  Toimialavalinta `home_assistance` voi silti epäsuorasti kertoa avun
  tarpeesta: tämä on otettava huomioon vaikutustenarvioinnin
  tarvearviossa (OD-L-09).
- Muistiinpano on ainoa kenttä, johon haastattelun perusteella on
  kirjattu terveystietoja. Suunnitelma rajaa sen pituuden ja
  säilytyksen ja ohjeistaa käyttäjää, mutta ei voi estää kirjaamista
  (luku 7, OD-L-03).
- Sujuvast ei ole potilas- eikä sosiaalihuollon asiakastietojärjestelmä.
  Jos yrittäjää koskee lakisääteinen kirjaamisvelvollisuus, se ei täyty
  Sujuvastilla.

## 6. Osoitusvelvollisuus ja dokumentoitavuus

Mitä järjestelmästä saadaan näytöksi (artiklat 5(2), 24, 30, 32–35):

| Näyttö | Lähde | Sisältää henkilötietoja |
| --- | --- | --- |
| Käsittelytoimien kuvaus | Dokumentti 14, päivitettynä toteutuksen mukaan | Ei |
| Tietovirrat ja tietojen sijainti | Dokumentit 14 ja 17 | Ei |
| Käyttöoikeus- ja omistajuusmalli | 03 luku 12, `docs/security/service-layer-authorization.md` | Ei |
| Säilytys- ja poistokäytännöt | Dokumentti 15, organisaation asetukset | Ei |
| Vienti-, rajoitus- ja poistotapahtumat | `privacy_events`, poistokirjanpito | Sisäisiä tunnisteita, ei nimiä eikä aliaksia |
| Skeeman vastaavuus suunnitelmaan | Skeemavalidaattori, hyväksyntätestien tulokset | Ei |
| Tietokantaroolit ja oikeudet | `postgres_permissions.py`, sen testit | Ei |
| Loukkauksen selvitys | Sovelluslokit (poikkeusluokat, pyyntöjen tunnisteet), tunnistautumisen tapahtumat (Security-agentin vastuulla), tallennuksen pääsylokit | Käyttäjätunnisteita; ei asiakastietoja |
| Palautus ja jatkuvuus | Palautusharjoituksen kirjaus (AT-17, AT-18) | Ei |
| Vaikutustenarvioinnin lähtötiedot | Luku 9 | Ei |

Hallinnolliset tapahtumat, jotka kirjataan (`privacy_events`): vienti
(asiakas, käyttäjä, organisaatio, raportti), rajoitus ja sen poisto,
asiakkaan poisto, kuitin poisto, säilytysajon poistot, asetusten muutos,
organisaation päättämisen vaiheet, palautuksen uudelleenajo ja vanhojen
rakenteiden poisto.

Mitä ei kirjata: tavallista lukemista ja muokkaamista, pyynnön tehneen
rekisteröidyn henkilöllisyyttä, pyynnön sisältöä tai perusteluja.
Rekisteröityjen pyyntöjen käsittely dokumentoidaan rekisterinpitäjän
omassa menettelyssä järjestelmän ulkopuolella (16 luku 10).

Tietoturvaloukkausten selvittämisen tuki:

- Vaikutus voidaan rajata organisaatioon, koska jokaisella rivillä ja
  tallennusavaimella on organisaation tunniste.
- Koska nimiä ja osoitteita ei ole, vuotaneen aineiston vakavuus on
  pienempi, mutta se on silti henkilötietoa (aliakset, käynnit, kuitit).
- Tarve uusille turvallisuuslokeille (esimerkiksi lukutapahtumien
  kirjaus) kuuluu Security-agentin arvioitavaksi. Tämä suunnitelma ei
  lisää niitä.

## 7. Vapaat tekstikentät

Validointi vähentää tahattomia henkilötietoja. Se ei voi estää käyttäjää
kirjoittamasta niitä.

| Kenttä | Käyttötarkoitus | Päätös | Rajaus |
| --- | --- | --- | --- |
| Asiakkaan alias | Asiakkaan erottaminen | Säilyy (välttämätön) | 60 merkkiä, ei `@`, enintään 4 numeroa, ohjeteksti |
| Paikan nimi | Kohteen erottaminen | Säilyy | Sama. Ohje: ei osoitetta. |
| Reitin nimi | Reitin erottaminen | Säilyy | Sama |
| Reitin kuvaus | – | Ei lisätä | – |
| Palvelun nimi | Palvelun erottaminen | Säilyy | 60 merkkiä. Ehdotukset eivät viittaa terveyteen. |
| Palvelun kuvaus | Ei käyttöä | Säilyy sarakkeena (revisio 2), ei käytössä Alias-profiilissa | – |
| Käynnin kuvaus | Suunnitellun käynnin lisätieto | Säilyy rajattuna (OD-A-17) | 500 merkkiä |
| Muistiinpano | Työhön liittyvä muistiinpano | Säilyy rajattuna (OD-L-03) | 1 000 merkkiä, säilytysaika, ohje |
| Matkan tarkoitus | Ajopäiväkirjan tarkoitus | Rakenteinen valinta, ei vapaata tekstiä | Kuusi arvoa |
| Kulun kuvaus | Kulun selite | Säilyy | 255 merkkiä |
| Kuitin myyjä | Tositteen tunnistaminen | Säilyy | 100 merkkiä |
| Kuitin tiedostonimi | Ei käyttöä | Ei tallenneta | – |
| Rajoituksen syy | Rajoituksen peruste | Rakenteinen valinta | Kolme arvoa |
| Tietosuojatapahtuman lisätieto | Tapahtuman laji | Rakenteinen koodi | – |

Kuittitiedostot: EXIF-tiedot poistetaan, käyttäjä voi rajata ja peittää
ennen tallennusta, tiedostoja ei analysoida (03 luku 9.2).

## 8. Lokit, virheilmoitukset ja telemetria

| Asia | Vaatimus |
| --- | --- |
| Sovelluslokit | Nykyinen käytäntö säilyy: vain poikkeusluokan nimi ja tekninen konteksti. Ei pyyntöjen runkoja, ei kyselyparametreja, ei aliaksia. |
| Virhevastaukset | Kiinteät tekstit. Syötettä ei toisteta. |
| Allekirjoitetut osoitteet | Ei koskaan lokiin |
| Ajastettujen tehtävien lokit | Lukumäärät ja organisaation tunnisteet |
| Infrastruktuurin lokit | Säilytysaika asetettu. Pyyntölokeissa polut sisältävät sisäisiä tunnisteita mutta eivät aliaksia; asiakashaku (`q`) on kyselyparametri, joten rajapinnan pääsylokeista on jätettävä kyselyparametrit pois (17 luku 8). |
| Frontendin virheraportointi | Ei kolmannen osapuolen palvelua versiossa 1.0 |
| Telemetria ja analytiikka | Ei ole |
| Mobiilisovellus | Ei kaatumisraportointia, joka lähettäisi laitteen tilan ulkopuolelle, ilman erillistä päätöstä |

Hyväksyntätesti AT-22 todentaa nämä.

## 9. Vaikutustenarvioinnin lähtötiedot

Tarvearvio on avoin (OD-L-09). Tämä luku kokoaa tiedot, joita arvio
tarvitsee.

| Tekijä | Tilanne Sujuvastissa |
| --- | --- |
| Sijaintitiedot | Käsitellään laitteessa mittauksen ajan. Ei tallenneta, ei siirretä. Tallennetaan matkan pituus ja ajankohta. |
| Haavoittuvassa asemassa olevat | Yrittäjien asiakkaat voivat olla ikääntyneitä tai apua tarvitsevia |
| Erityiset henkilötietoryhmät | Ei kenttiä. Riski vapaassa tekstissä ja toimialan epäsuorassa merkityksessä. |
| Laajamittaisuus | Pilotissa rajattu käyttäjäkunta. Kaupallistaminen muuttaa arviota. |
| Järjestelmällinen seuranta | Ei asiakkaiden seurantaa. Työntekijöiden työajat ja matkat kirjautuvat (OD-L-08). |
| Uusi teknologia | Ei tekoälyä, ei tekstintunnistusta, ei profilointia |
| Tietojen yhdistäminen | Ei ulkoisia tietolähteitä |
| Automaattinen päätöksenteko | Ei oikeusvaikutuksia |
| Siirrot EU:n ulkopuolelle | Ei suunniteltu. AWS:n ehdot dokumentissa 17. |

Tietosuojavaltuutetun toimiston luettelo (päivitetty 21.12.2018) ei ole
tyhjentävä. Sen mukaan sijaintitiedot edellyttävät arviointia yhdessä
muiden kriteerien kanssa. Arvio on rekisterinpitäjän tehtävä, ja
käsittelijä avustaa (DPA-REQ-008).

## 10. Lähteet

Tarkistettu 9.12.2026, ellei toisin mainita. Tila on README:n luvussa 5.

| Lähde | Osoite | Luonne |
| --- | --- | --- |
| Asetus (EU) 2016/679 | https://eur-lex.europa.eu/eli/reg/2016/679/oj (haku epäonnistui, vahvistamatta) | Sitova |
| EDPB Guidelines 4/2019, Article 25 Data Protection by Design and by Default, v2.0 | https://www.edpb.europa.eu/ → Our Work & Tools → Guidelines | Ohje |
| EDPB Guidelines 01/2022, Data subject rights – Right of access, v2.1 | Sama | Ohje |
| EDPB Guidelines 9/2022, Personal data breach notification, v2.0 | Sama | Ohje |
| EDPB Guidelines 01/2025, Pseudonymisation (kuulemisversio) | Sama | Ohjeluonnos |
| EDPB Guidelines 02/2026, anonymisointi (kuuleminen 8.7.–30.10.2026) | Sama | Ohjeluonnos |
| Tietosuojavaltuutetun toimisto: luettelo vaikutustenarviointia edellyttävistä käsittelytoimista | https://tietosuoja.fi/ → Vaikutustenarviointi | Ohje |
| Tietosuojalaki 1050/2018 | https://www.finlex.fi/ (haku epäonnistui, vahvistamatta) | Sitova |
| Kirjanpitolaki 1336/1997, 2 luku 10 § | https://www.finlex.fi/ (haku epäonnistui, vahvistamatta) | Sitova |
| Verohallinto: Ajoneuvojen kulut (päivitetty 29.6.2022) | https://www.vero.fi/ → Yritykset ja yhteisöt → liikkeen- ja ammatinharjoittaja | Ohje |

Sivukohtaiset osoitteet on tarkistettava selaimella ennen kuin niihin
viitataan virallisissa dokumenteissa: tämän työn aikana sivut luettiin
hakutyökalulla, eikä jokaisen sivun pysyvää osoitetta tallennettu.
