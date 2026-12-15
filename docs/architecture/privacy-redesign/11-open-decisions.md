# 11 – Avoimet päätökset

> **Päivitetty, revisio 2 (10.12.2026):** nykyinen henkilöasiakasrakenne
> säilyy Nimimallina ja Alias-malli rakennetaan rinnalle. Muutokset:
> `20-revision-2-profile-architecture.md`. Ristiriidassa dokumentti 20 on
> voimassa.

Laadittu 10.12.2026. Päätökset, joita tämä suunnitelma ei voi tai saa
tehdä. Jokaisella on suositus tai oletus, jolla toteutus voi edetä, jos
päätös viipyy, sekä vaihe, jonka se estää.

## 1. Lukuohje

- **OD-L** on oikeudellinen päätös. Sen tekee rekisterinpitäjä tai
  Sujuvastin ylläpitäjä, tarvittaessa juristin tuella. Suunnitelman
  ehdotus ei ole oikeudellinen neuvo.
- **OD-A** on arkkitehtuuripäätös. Sen tekee projektin omistaja.
- "Oletus" on turvallisin vaihtoehto, jolla suunnitelma on kirjoitettu.

## 2. Oikeudelliset päätökset

| Tunniste | Kysymys | Miksi avoin | Ehdotus tai oletus | Vaikuttaa |
| --- | --- | --- | --- | --- |
| OD-L-01 | Roolit: onko yrittäjä rekisterinpitäjä ja ylläpitäjä käsittelijä kaikessa asiakastietojen käsittelyssä? Missä ylläpitäjä on itse rekisterinpitäjä (käyttäjätilit, tunnistautuminen, palvelun lokit)? | Roolit määräytyvät tosiasiallisen päätösvallan mukaan (EDPB 07/2020), ei sopimuksen otsikon. Pilotissa ylläpitäjä ja käyttäjä voivat olla läheisiä tai sama taho. | Todennäköinen jako on dokumentissa 13 luvussa 2. Vahvistettava ennen käsittelysopimusta. | 13, 19; DPA-REQ-013 |
| OD-L-02 | Käsittelyperusteet tietoryhmittäin | Rekisterinpitäjän päätös. Riippuu yrittäjän ja hänen asiakkaansa suhteesta. | Ehdotukset dokumentissa 14 luvussa 3 (sopimus, lakisääteinen velvoite, oikeutettu etu). Suostumusta ei ehdoteta perusteeksi. | 14, 19 |
| OD-L-03 | Muistiinpanot ja terveystiedot: saako muistiinpanoihin päätyä terveydentilaa koskevaa tietoa, ja millä perusteella? Koskeeko yrittäjää toimialakohtainen kirjaamisvelvollisuus? | Asiakashaastattelun mukaan nykyisissä muistiinpanoissa on nimiä ja terveystietoja. 9 artiklan poikkeusperuste on rekisterinpitäjän ratkaistava. Sujuvast ei ole potilas- eikä sosiaalihuollon asiakastietojärjestelmä. | Sujuvast ei tarjoa kenttää terveystiedoille ja ohjeistaa olemaan kirjaamatta niitä. Muistiinpano säilyy lyhyenä vapaana tekstinä. Jos kirjaamisvelvollisuus on, se hoidetaan toisessa järjestelmässä. | 12 luvut 5 ja 7; OD-A-05 |
| OD-L-04 | Säilytysajat: käynnit, matkat, kulut, kuitit, muistiinpanot, käyttäjätilit, lokit, varmuuskopiot | Kirjanpitolain ja verotuksen vaatimuksia ei voitu vahvistaa Finlexistä tämän työn aikana. Haastattelun "noin vuosi veroilmoitukseen asti" on käyttötarve, ei lakisääteinen aika. | Järjestelmä ei poista mitään automaattisesti ennen kuin rekisterinpitäjä asettaa ajan. Määräytymisperiaatteet ovat dokumentissa 15 luvussa 10. | 15; BE-7 |
| OD-L-05 | Riittääkö osoitteeton matkatieto ajopäiväkirjaksi tai muuksi luotettavaksi selvitykseksi verotuksessa? | Verohallinnon ohje (päivitetty 29.6.2022) luettelee ajopäiväkirjaan alkamis- ja päättymisajan, lähtö- ja päättymispaikan sekä tarvittaessa reitin, matkan pituuden, tarkoituksen, matkamittarin lukemat ja auton käyttäjän. Sujuvast tallentaa ajan, loogiset paikat (alias tai paikan nimi), pituuden, tarkoituksen ja tekijän, mutta ei osoitteita eikä matkamittarin lukemia. | Yrittäjä varmistaa riittävyyden Verohallinnolta tai kirjanpitäjältä ennen kuin luottaa Sujuvastiin ainoana selvityksenä. Matkamittarin lukemaa ei lisätä tietomalliin ilman tätä päätöstä. | 03 luku 8; raportit |
| OD-L-06 | Kuitin peittäminen: saako tositteesta peittää henkilötietoja, ja mitä alkuperäiselle tapahtuu? | Tositteen eheys ja säilytysvelvoite voivat estää muokkaamisen. | Peittäminen tehdään ennen tallennusta ja vain tiedoille, jotka eivät kuulu tositteen sisältöön. Jälkikäteinen peittäminen luo uuden tiedoston; alkuperäisen kohtalo päätetään tässä. | 03 luku 9.2; FE-5 |
| OD-L-07 | Poistopyyntö ja säilytysvelvoite: mitkä rivit säilytetään, kun asiakas pyytää poistoa mutta kirjanpitoaineistoa on säilytettävä? | 17 artiklan 3 kohdan b alakohdan poikkeuksen laajuus riippuu OD-L-04:stä. | Tila `retain_financial_records` säilyttää kulut, kuitit ja käyntien rahamääräiset rivit irrotettuina asiakkaasta (16 luku 4). Täsmällinen rivijoukko vahvistettava. | 16 luku 4; BE-7 |
| OD-L-08 | Työntekijöiden tiedot: käsittelyperuste ja informointi, kun organisaatiolla on työntekijöitä (työajat, matkat, mittausajat) | Työelämän tietosuojalaki ja yhteistoimintavelvoitteet voivat soveltua. Ei tarkistettu. | Versio 1.0 otetaan käyttöön yksin työskentelevillä yrittäjillä. Ennen työntekijäkäyttöä tehdään erillinen arvio. | 14; 12 luku 9 |
| OD-L-09 | Vaikutustenarviointi (DPIA): onko se tehtävä? | Tietosuojavaltuutetun luettelossa sijaintitiedot edellyttävät arviointia yhdessä muiden kriteerien kanssa. Sujuvast ei tallenna sijainteja, mutta käsittelee niitä laitteessa ja käsittelee haavoittuvassa asemassa olevien (ikääntyneet asiakkaat) tietoja. | Tarvearvio tehdään kirjallisesti ennen tuotantoa. Lähtötiedot ovat dokumentissa 12 luvussa 9. | 19 |
| OD-L-10 | Kansainväliset siirrot: hyväksytäänkö AWS:n ehdot (vakiolausekkeet, mahdollinen tukipääsy EU:n ulkopuolelta)? | EU-alue ei yksin sulje pois siirtoja. AWS:n alikäsittelijäluettelossa on EU:n ulkopuolisia tukiyhteisöjä tilanteisiin, joissa asiakas jakaa tietoja tukipyynnössä. | Tuotantodataa ei jaeta tukipyynnöissä. Siirtoarvio kirjataan (19). | 17 luku 4 |
| OD-L-11 | Käsittelysopimuksen muoto pilotissa, kun kaupallista tilausta ei ole | 28 artikla edellyttää sopimusta tai muuta oikeudellista asiakirjaa myös maksuttomassa käytössä, jos ylläpitäjä on käsittelijä. | Kevyt kirjallinen sopimus pilottikäyttäjien kanssa ennen oikeiden tietojen tallentamista. | 13, 19 |
| OD-L-12 | Tietoturvaloukkausten menettely: kuka ilmoittaa, kenelle ja missä ajassa | Organisatorinen päätös. 72 tunnin määräaika koskee rekisterinpitäjää; käsittelijä ilmoittaa rekisterinpitäjälle ilman aiheetonta viivytystä. | Menettely laaditaan (19). Järjestelmän tuki on dokumentissa 12 luvussa 6. | 19 |
| OD-L-13 | Aliasohjeistus: mitä käyttäjälle sanotaan aliaksen valinnasta, ja onko alias itsessään henkilötieto? | Alias on käyttäjän valitsema. Jos se on etunimi tai lempinimi, se tunnistaa helpommin. Aliaksen käyttö ei ole anonymisointia. | Lyhyt ohje käyttöliittymässä ja tietosuojaselosteessa. Tietoja käsitellään kaikissa tapauksissa henkilötietoina. | 07 luku 3; 19 |

## 3. Arkkitehtuuripäätökset

| Tunniste | Kysymys | Vaihtoehdot | Suositus tai oletus | Vaikuttaa |
| --- | --- | --- | --- | --- |
| OD-A-01 | Migraatioiden numerot | v023– tai SEC-V1-04:n jälkeiset | Lukitaan vaiheessa PRIV-02 | PROFILE-1/PRIV-04 |
| OD-A-02 | Mobiilisovelluksen natiivikuori GPS-mittausta varten | Capacitor tai vastaava kuori nykyisen React-sovelluksen ympärille; erillinen natiivisovellus | Kuori nykyisen sovelluksen ympärille. Valinnan ehto: sijaintiliitännäinen ei lähetä tietoja ulkopuolelle eikä vaadi karttapalvelua. Tekninen selvitys ennen vaihetta GPS-1. | GPS (PRIV-06) |
| OD-A-03 | Taulukkoviennin tiedostomuoto ja kirjasto | `.xlsx` uudella riippuvuudella; CSV ilman riippuvuutta | CSV versiossa 1.0, jos uutta riippuvuutta ei hyväksytä. Haastattelussa toivottiin Exceliä: `.xlsx` vaatii kirjaston hyväksynnän. | PRIV-04/06/09 |
| OD-A-04 | **Ratkaistu (revisio 2): sarake säilyy.** Poistetaanko `services.description` | Poisto; säilytys pituusrajalla | Aiempi suositus: poisto. Kenttää ei käytetä käyttöliittymässä, ja vapaa teksti palvelun yhteydessä houkuttelee kirjaamaan asiakaskohtaista tietoa. | ei vaihetta (ratkaistu) |
| OD-A-05 | Muistiinpanojen historian säilytys ja salaus | Historia säilyy pysyvästi (nykytila); määräaikainen; ei historiaa | Historia säilyy, kunnes rekisterinpitäjä asettaa ajan (`note_history_retention_months`). Kenttäsalaus kuuluu SEC-V1-05:een. | 15; BE-7 |
| OD-A-06 | Aurora DSQL:n vahvistamattomat ominaisuudet | – | Tarkistetaan vaiheessa PRIV-02 (03 luku 14). PostgreSQL on ensisijainen. | DB-linja |
| OD-A-07 | AWS-alue | eu-north-1 (Tukholma); muu EU-alue | eu-north-1, jos kaikki tarvittavat palvelut ovat siellä saatavilla. Yksi alue versiossa 1.0. | PRIV-07-infra |
| OD-A-08 | Automaattisen kuittauksen avoimet kohdat | Käynti ilman kellonaikaa; kirjattava kesto; tekijämerkintä | Ilman kellonaikaa ei kuitata. Kestoksi suunniteltu kesto. `updated_by_user_id` jää tyhjäksi, ja `completion_source` kertoo tekijän. | PRIV-03 |
| OD-A-09 | Omien reittien ja paikkojen näkyvyys; Koti usean työntekijän organisaatiossa | Organisaation yhteiset; käyttäjäkohtaiset | Yhteiset (kuten nykyiset tallennetut matkat). "Koti" tarkoittaa aina matkan tekijän omaa lähtöpaikkaa, joten sama reittipohja voi olla eri työntekijöille eri pituinen. Jos tämä osoittautuu ongelmaksi, reittipohjalle lisätään omistaja. | PRIV-06 |
| OD-A-10 | Käyttäjätilin poisto | Vain deaktivointi (nykytila); tunnistetietojen tyhjennys; rivin poisto | Tunnistetietojen tyhjennys ja kirjautumistietojen poisto, rivi säilyy viite-eheyden vuoksi. Toteutus kuuluu Security-agentille, koska se koskee tunnistautumistauluja. | 16 luku 9; BE-7 |
| OD-A-11 | Kuittitiedostojen tarkistus ja uudet riippuvuudet | S3-asiakaskirjasto; PDF-metatietojen poisto; haittaohjelmatarkistus | S3-kirjasto hyväksytään vaiheessa INF-1. PDF-metatietoja ei käsitellä versiossa 1.0 (käyttäjää ohjataan kuvaamaan kuitti). Haittaohjelmatarkistus on Security-agentin arvioitava. | PRIV-07, PRIV-07-infra |
| OD-A-12 | Aliaksen yksilöllisyys arkistoitujen kanssa; virheellisen kulun poisto | Yksilöllinen myös arkistoitujen joukossa; vain aktiivisten | Yksilöllinen kaikkien joukossa (ei osittaista indeksiä). Kulun poisto käyttöliittymästä jätetään pois, kuten nykyisin; virhe korjataan muokkaamalla. | PROFILE-1 |
| OD-A-13 | Säilytysasetusten oletukset ja rakeisuus | Yksi aika kaikelle; tietoryhmäkohtaiset ajat | Kaksi asetusta versiossa 1.0 (03 luku 10.1), oletuksena pois. Lisää vasta OD-L-04:n jälkeen. | PRIV-03, PRIV-08/09/10 |
| OD-A-14 | Poistokirjanpidon toteutus tietokannan ulkopuolella | S3-säiliö erillisellä säilytyksellä; erillinen tietokanta; ei kirjanpitoa | S3-säiliö, johon vain lisätään (15 luku 7). Ilman sitä palautus voi palauttaa poistetut tiedot. | PRIV-08/09/10, PRIV-08-infra |
| OD-A-15 | **Ratkaistu (revisio 2): kutsumanimi salataan, nimet salataan ennen Nimimallin käyttöönottoa, profiileja ei jäädytetä.** Aliaksen ja nimien kenttäsalaus; poistuvien AAD-profiilien käsittely | Salaus; ei salausta | Aiempi ehdotus: aliasta ja nimiä ei kenttäsalata (lajittelu ja yksilöllisyys). Poistuvat profiilit jäädytetään. Päätös kuuluu Security-agentille. | 08 luku 7 |
| OD-A-16 | Ristiriita: v022:n kommentti sanoo, ettei DSQL valvo viiteavaimia; projektin DSQL-dokumentti ja AWS sanovat, että valvoo | – | Kommentti on vanhentunut. Korjataan Security-agentin tai DB-linjan toimesta, ei tässä vaiheessa. | – |
| OD-A-17 | `visits.description`: raja 500 merkkiä vai kentän poisto | Raja; poisto; rakenteinen valinta | Raja 500 merkkiä. Kenttä on käytössä Laajanäkymässä. | PROFILE-1/PRIV-04 |
| OD-A-18 | **Ratkaistu (revisio 2): ei poisteta.** Vanhojen matkareittien poiston ajoitus | Heti; siirtymäajan jälkeen | Aiempi suositus: poisto vaiheessa BE-3 (b), koska HTTP-gateway ei ole käytössä | PRIV-06 |
| OD-A-19 | Lähtötilanne: onko jossakin tietokannassa oikeita tietoja? | A (ei); B (on) | A, vahvistettava vaiheessa PRIV-02. Kukaan ei ole tarkistanut tätä tässä työssä, koska tietokantoja ei saanut lukea. | 08 |

Uudet avoimet päätökset OD-A-20–OD-A-26 ovat dokumentissa 20 luvussa 13.

## 4. Päätökset, jotka estävät vaiheen aloittamisen

Vaihetunnisteet on korvattu (dokumentti 20 luku 11). Alla oleva taulukko
käyttää vanhoja tunnisteita.

| Vaihe | Tarvittavat päätökset |
| --- | --- |
| PROFILE-1/PRIV-04 | OD-A-01, OD-A-17, OD-A-19 |
| PRIV-06 | OD-A-09 |
| PRIV-04/06/09 | OD-A-03 |
| PRIV-03 | OD-A-08, OD-A-13 |
| PRIV-08/09/10 | OD-L-04 (vähintään periaate), OD-L-07, OD-A-10, OD-A-14 |
| GPS (PRIV-06) | OD-A-02 |
| PRIV-07-infra | OD-A-07, OD-A-11 |
| Tuotantokäyttö oikeilla tiedoilla | OD-L-01, 02, 03, 04, 05, 09, 10, 11, 12 |

Vaihekohtaiset riippuvuudet: dokumentti 20 luku 26. OD-A-26: dokumentti 20
luku 13.

## 5. Epävarmuudet, jotka eivät ole päätöksiä

| Epävarmuus | Vaikutus | Käsittely |
| --- | --- | --- |
| GDPR:n tekstiä ei voitu hakea EUR-Lexistä (9.12.2026) | Artiklaviittaukset perustuvat asetuksen tunnettuun tekstiin | Tarkistetaan ennen virallisia dokumentteja |
| GDPR:n muutosehdotuksen (Digital Omnibus) tila | Jos muutos hyväksytään, osa vaatimuksista voi muuttua | Tarkistetaan vaiheessa DOC-1 |
| Finlexiä ei voitu lukea | Kirjanpito- ja tietosuojalain kohdat vahvistamatta | OD-L-04 |
| EDPB:n pseudonymisointi- ja anonymisointiohjeet ovat luonnoksia | Aliaksen asema voi tarkentua | OD-L-13 |
| Security- ja Frontend-agenttien commitoimaton työ | Tiedostokohtaiset ohjeet voivat vanhentua | PRIV-02 |
| AGENTS.md:tä ei voitu lukea | Projektin ohjeita voi puuttua vaihekorteista | PRIV-02 |

## 6. Koottu päätöslista omistajalle (PRIV-GDPR-02, 14.12.2026)

"Laki" tarkoittaa GDPR:n tai kansallisen lain velvoitetta. "Oma" tarkoittaa
arkkitehtuurisuositusta. Juridiset tiedot ovat omistajan päätettäviä.
Mitään ei ole keksitty.

| # | Päätös | Laki / oma | Suositus | Perustelu |
| --- | --- | --- | --- | --- |
| P1 | Rekisterinpitäjän viralliset tiedot (nimi, Y-tunnus, osoite) | Laki (13–14 art.) | Omistaja antaa | Tietosuojaselosteen pakollinen sisältö; ei julkaista ennen tätä |
| P2 | Käsittelyroolit | Laki (4 art. 7–8 k., 28 art.) | 1.0: käyttäjä on asiakkaidensa tietojen rekisterinpitäjä. Sujuvastin ylläpitäjä on käsittelijä, jos palvelu annetaan toiselle. Käyttäjätilien rekisterinpitäjä on Sujuvast. 2.0: yritysasiakas on rekisterinpitäjä, Sujuvast käsittelijä ja AWS alikäsittelijä | Pelkkä yhden käyttäjän malli tai perheenjäsenelle annettu ohjelmisto ei poista velvoitteita, jos käsittely ei ole puhtaasti henkilökohtaista (2 art. 2 c) [VERIFY] |
| P3 | Käsittelyperusteet | Laki (6 art.) | Asiakastiedot: käyttäjän ja asiakkaan välisen sopimuksen täytäntöönpano (6.1 b) tai oikeutettu etu (6.1 f) [VERIFY]. Kuitit: lakisääteinen velvoite (6.1 c, kirjanpito). Käyttäjätili: sopimus (6.1 b). Turvalokit: oikeutettu etu (6.1 f) | Valinta riippuu käyttäjän sopimussuhteesta; juristin tarkistus |
| P4 | Säilytysajat | Laki (5(1)(e)) + kirjanpitolaki | Asiakastiedot: asiakkuuden päättyminen + omistajan määräämä aika. Kuitit: kirjanpitolain mukainen aika [VERIFY]. Tunnistautumisen jäänteet: nykyiset siivoukset (esim. 30 vrk). Turvalokit: esim. 12 kk [oma ehdotus] | Ei lopullisia arvoja ilman omistajaa |
| P5 | Erityiset henkilötietoryhmät | Laki (9 art.) | Ei tarkoituksellista tallennusta 1.0:ssa (dokumentti 20, luku 28.8). Ohjeistus ja salaus | Ei 9(2)-perustetta valmiina |
| P6 | Tietosuojan yhteydenottokanava | Laki (13 art. 1 b, jos tietosuojavastaava; muuten yhteystiedot) | Erillinen sähköpostiosoite tai lomake; ei henkilökohtaista osoitetta | Omistaja antaa |
| P7 | DPA | Laki (28 art. 3 k.) | Luonnos 2.0:n yritysasiakkaille (PRIV-GDPR-07). AWS:n DPA hyväksytään AWS-tilin ehdoissa [VERIFY] | Vain kun Sujuvast on käsittelijä |
| P8 | DPIA | Laki (35 art.), tarve todennäköinen | Tee ennen tuotantoa (dokumentti 21) | Haavoittuvat rekisteröidyt, mahdollinen terveystieto, yhdistely |
| P9 | Tietosuojavastaava | Laki (37 art.) | Todennäköisesti ei pakollinen 1.0:ssa (ei laajamittaista 9 art. -käsittelyä ydintoimintona) [VERIFY]; arvioidaan uudelleen 2.0:ssa | Pienimuotoinen käsittely |
| P10 | SEC-V1-05 ja X3 (portin avaus, kutsumanimen aktivointi, KMS-avaimet) | Oma (tuotannon este) | Hyväksy, ja tee dokumentin 20 luvun 28.6 järjestyksessä | Tärkein yksittäinen riskin alentaja |
| P11 | Muistiinpanohistoria 1.0:ssa | Oma | Ei sisältöhistoriaa, vain metatiedot | Minimointi; poisto ja oikaisu yksinkertaistuvat |
| P12 | 1.0:n rajaus (ei potilas- eikä asiakastietojärjestelmä) | Oma + laki [VERIFY 703/2023] | Hyväksy rajaus ja käyttöehto | Dokumentti 21, luku 3 |

**Tila:** P1–P12 ovat omistajan päätettäviä. PRIV-GDPR-01–02:n ehdollinen
hyväksyntä suunnittelutasolla (14.12.2026) ei hyväksy yhtäkään niistä.

| P13 | Oma KMS-KEK audit-pseudonyymeille | Oma | **Omistajan linjaus 14.12.: ei uutta maksullista avainta ilman perusteltua tarvetta, eikä IP:tä tai IP-pseudonyymejä pitkäaikaisessa auditissa** (dokumentti 22, luku 7) | – |
| P14 | Lyhytaikaisten pseudonyymien säilytys | Laki (5(1)(e)) | Omistajan alustava ehdotus 30 päivää, ei lopullinen; sovitetaan GDPR-BE-02:een | Minimointi |
| P15 | IP:n karkeistus ennen pseudonymisointia (/24, /48) | Oma | Hyväksy | Pienentää tunnistettavuutta |
| P16 | Nopeusrajoituksen pseudonyymiavaimen tuotantolähde | Oma (ajonaikainen avoin kohta) | Päätetään erikseen, audit-avaimesta riippumatta | Nykyinen avain on prosessikohtainen ja vain kehityskäyttöön |

| P17 | Kuitin details (ostopaikka + notes) `retain_financial_records`-tilassa | Oma + laki (KPL) | (ii): koko details-arvo poistetaan; summa, päivä, luokka ja tiedosto säilyvät, jos kuitti on tosite | Yksi envelope; ei KMS-kutsuja (dokumentti 16, luku 11.16 F2) |
| P18 | Kuittikuvan säilytys poistossa | Laki (KPL 2:10, GDPR 17(3)(b)) | Vain yrityksen kirjanpitotositteet, kuitti kerrallaan; rajoitettu pääsy; säilytyksen päättymispäivä | Kuva on korkean riskin henkilötietoa (F3) |
| P19 | `privacy_erasure`-tietokantarooli ja IAM | Oma | Hyväksy F6:n minimi; DSQL:n sarakekohtaisten granttien puute hyväksytään jäännösriskinä vain proben jälkeen | Ylläpitoroolin vaikutusalue |

| P20 | Step-up keskeneräisen poiston jatkamisessa | Oma | Vaaditaan jokaisessa jatkamisessa (C:n N4) | Tuhoava toiminto, edullinen kontrolli |
| P21 | Ledgerin jäännösriskit: ylipoisto palautusikkunassa (N1), väärennetty koodi 4 (N3) ja vahvempi attestointi | Oma | Hyväksy dokumentoituina; operaattori vahvistaa reapply-listan; harkitse pyyntökohtaista attestointia | Ledger on palautettavan kannan ulkopuolella |

| P22 | Tositteeksi merkityn kuitin poisto säilytysaikana | Laki (KPL 2:10) | Estetään; käyttäjälle selitys, ja poisto siirtyy säilytysajan päättymiseen | Lakisääteinen vähimmäisaika |
| P23 | Organisaation tilikausi kirjanpitoaineiston säilytyslaskentaan | Laki (KPL) | Organisaatioasetus, oletuksena kalenterivuosi | Säilytyksen alkamishetki |

| P24 | Palautuksen jälkeinen tunnistetietojen suojaus (S1) | Oma (tietoturva) | Uudet ledger-tapahtumat tunnisteen kierrolle, autentikaattorin poistolle ja palautuskoodien korvaukselle; palautuksen jälkeen kaikille uudelleentunnistautuminen ja muuttuneille tileille pakotettu nollaus | Vaarantunut vanha salasana ei saa palata voimaan |
| P25 | Säilytyspoiston ajokohtainen katto ja toisen adminin vahvistus katon ylittyessä (S5) | Oma | Katto ja esikatselu pakollisia; toinen vahvistaja valinnainen organisaatiopolitiikka | Massapoiston riski |

### 6.1 Omistajan päätökset 14.12.2026 (vain annettujen tietojen osalta)

| # | Tila | Mitä on päätetty | Avoinna |
| --- | --- | --- | --- |
| P1 | **päätetty 1.0:aa varten** | Palvelu: Sujuvast. Palveluntarjoaja: Valtteri Virtanen (yksityishenkilö). Toimintamaa: Suomi. Verkkosivusto: sujuvast.fi. Omistajan sitova tuotepäätös (luku 6.2) | Yritystiedot täydennetään ennen 2.0:aa |
| P4 | **päätetty lähtöarvoina** | Dokumentin 15 luvun 11.10 taulukko | Juristin tarkistus käsittelyperusteista (P3); DSQL:n varmuuskopiosäilytyksen toteutus |
| P6 | **päätetty** | Tietosuojayhteyshenkilö Valtteri Virtanen, valtteri_cybersecurity@proton.me | Suositus (valinnainen): erillinen tietosuojaosoite myöhemmin |
| P14 | **päätetty** | Epäonnistuneiden kirjautumisten tapahtumat 30 vrk | – |

Kaikki muut kohdat (P2, P3, P5, P7–P13, P15–P25) ovat edelleen avoimia.

### 6.2 Omistajan sitova tuotepäätös: yritystiedot (14.12.2026)

- Sujuvast 1.0 on yksityishenkilön kehittämä ohjelmisto. Yritystä ei vielä
  ole. Yritys perustetaan ennen Sujuvast 2.0:n julkaisua.
- Sisäisessä dokumentaatiossa yrityksen nimi, Y-tunnus, yritysmuoto,
  osoite ja kotipaikka jätetään **tarkoituksellisesti tyhjiksi**
  (merkintä `[2.0: täydennetään]`). Mitään ei keksitä.
- Julkisissa asiakirjoissa tyhjiä yrityskenttiä ei näytetä. Käytetään
  omistajan antamia nimi- ja yhteystietoja (P6).
- Yrityksen puuttuminen **ei** vapauta GDPR-velvoitteista. Roolit
  määritellään todellisen käsittelyn perusteella (luku 7):
  - Valtteri Virtanen on rekisterinpitäjä niissä käsittelyissä, joiden
    tarkoituksen ja keinot hän määrittää: käyttäjätilit, tietoturva,
    julkinen sivusto ja tietopyyntöjen käsittely;
  - kun Sujuvastia käytetään toisen henkilön tai yrityksen toiminnassa,
    käyttäjä on asiakastietojensa rekisterinpitäjä ja Valtteri Virtanen
    käsittelijä (P2 ja P7: DPA);
  - 2 art. 2 c:n kotitalouspoikkeus soveltuu vain puhtaasti
    henkilökohtaiseen käyttöön [VERIFY].
- **Rakenne:** rekisterinpitäjän ja palveluntarjoajan tiedot ovat yhdessä
  kohdassa kussakin asiakirjassa (tietosuojaseloste luku 4, DPA:n
  osapuolet, ROPA:n otsake), jotta ne voidaan täydentää ennen 2.0:aa ilman
  muun tekstin uudelleenkirjoittamista.
- Yritystietojen puuttuminen ei estä 1.0:n dokumentaation valmistelua.

## 7. DPA:n tarve 1.0:ssa (28 artikla) ja roolit käyttötarkoituksittain

| Käyttötarkoitus | Sujuvastin rooli | Toisen osapuolen rooli | DPA tarvitaan? | Peruste |
| --- | --- | --- | --- | --- |
| Käyttäjätilit, tunnistautuminen, tietoturva ja palvelun ylläpito | rekisterinpitäjä | – | ei (oma käsittely) | 4 art. 7 k. |
| Käyttäjän asiakkaiden tietojen käsittely käyttäjän puolesta (asiakkaat, käynnit, muistiinpanot, matkat, kuitit), kun Sujuvast annetaan toiselle henkilölle tai yritykselle | **käsittelijä** | käyttäjä on rekisterinpitäjä | **kyllä**, jo 1.0:ssa, jos käyttäjä on eri henkilö tai yritys kuin Sujuvastin ylläpitäjä [VERIFY] | 28 art. 3 k. edellyttää sopimusta tai muuta oikeudellista asiakirjaa; maksuttomuus tai perhesuhde ei poista velvoitetta, ellei kyse ole puhtaasti henkilökohtaisesta toiminnasta (2 art. 2 c) |
| Sama, kun Sujuvastin ylläpitäjä käyttää ohjelmistoa omassa toiminnassaan | rekisterinpitäjä (sama taho) | – | ei | ei erillistä käsittelijää |
| Infrastruktuuri (AWS: DSQL, KMS, myöhemmin S3, Lambda, CloudWatch) | rekisterinpitäjä tai käsittelijä yllä olevan mukaan | AWS on käsittelijä tai alikäsittelijä | AWS:n DPA (AWS:n palveluehtojen osa) hyväksytään ja dokumentoidaan [VERIFY: voimassa oleva versio] | 28 art. 2 ja 4 k.: alikäsittelijöistä ilmoitetaan rekisterinpitäjälle |
| Julkinen verkkosivu (palvelinlokit) | rekisterinpitäjä | hosting on käsittelijä | hosting-palvelun DPA | IP-osoitteet lokeissa (dokumentti 22) |

Suositus (oma): laadi yksinkertainen käsittelysopimuspohja jo 1.0:aan
siltä varalta, että Sujuvast annetaan perheenjäsenen tai muun henkilön
liiketoimintaan. Laajempi 2.0-versio tehdään yritysasiakkaille
(PRIV-GDPR-07).
