# 19 – Tietosuojadokumentaation valmistelusuunnitelma

Laadittu 10.12.2026. Mitä virallisia dokumentteja ja sopimuksia Sujuvast
tarvitsee ennen tuotantokäyttöä oikeilla tiedoilla ja ennen mahdollista
kaupallistamista. Tämä dokumentti ei sisällä yhtään lopullista
oikeudellista asiakirjaa eikä hyväksy järjestelmää vaatimusten
mukaiseksi.

## 1. Lähtökohdat

- "Ennen pilottia" tarkoittaa: ennen kuin yksikään käyttäjä tallentaa
  oikeita asiakastietoja.
- "Ennen kaupallistamista" tarkoittaa: ennen maksullista tai avointa
  käyttöä.
- Vastuutahot: **RP** = rekisterinpitäjä (yrittäjä), **YP** = Sujuvastin
  ylläpitäjä. Useimmat asiakirjat valmistelee YP mallipohjaksi, ja RP
  hyväksyy oman versionsa.
- Roolijako on avoin (OD-L-01). Jos se muuttuu, vastuutahot tässä
  dokumentissa muuttuvat.
- Tekninen näyttö syntyy toteutusvaiheista (dokumentti 09) ja
  hyväksyntätesteistä (dokumentti 10).

## 2. Asiakirjat

### 2.1 Tietosuojaseloste

| Asia | Sisältö |
| --- | --- |
| Käyttötarkoitus | Rekisteröityjen informointi (12–14 artikla). Kaksi selostetta: (a) yrittäjän seloste omille asiakkailleen, (b) Sujuvastin seloste palvelun käyttäjille tilien ja tunnistautumisen käsittelystä. |
| Lähtötiedot | Dokumentti 14 (tietoryhmät, tarkoitukset, säilytys, vastaanottajat), dokumentti 16 (oikeudet), dokumentti 17 (käsittelijät, siirrot), päätökset OD-L-01, 02, 04 |
| Vastuu | (a) RP, YP:n mallipohjasta. (b) Se taho, joka on tilitietojen rekisterinpitäjä. |
| Ajankohta | Ennen pilottia |
| Riippuvuus toteutuksesta | Tietomalli lukittu (PRIV-02). Päivitetään, kun BE-7 ja INF-vaiheet valmistuvat. |
| Tekninen näyttö | Skeema vastaa selosteen tietoryhmiä (AT-03) |
| Oikeudellinen tarkistus | Suositeltava. Erityisesti käsittelyperusteet ja aliaksen kuvaus (OD-L-13). |

### 2.2 Henkilötietojen käsittelysopimus

| Asia | Sisältö |
| --- | --- |
| Käyttötarkoitus | 28 artiklan mukainen sopimus RP:n ja YP:n välillä |
| Lähtötiedot | Dokumentti 13 (velvoitteet, päättämisprosessi), dokumentti 14 (liite: käsittelyn kohde, tietotyypit, rekisteröityjen ryhmät), dokumentti 17 (alikäsittelijät, turvatoimet), päätökset OD-L-01, 10, 11 |
| Vastuu | YP laatii, RP hyväksyy |
| Ajankohta | Ennen pilottia (kevyt versio); ennen kaupallistamista (vakioehdot) |
| Riippuvuus toteutuksesta | Sopimus ei saa luvata toimintoja, joita ei ole toteutettu. Poisto- ja palautuslupaukset edellyttävät vaiheita BE-7 ja INF-3. Pilotissa puuttuvat toiminnot hoidetaan käsin ja kirjataan sopimukseen. |
| Tekninen näyttö | AT-09, AT-10, AT-12, AT-14, AT-18 |
| Oikeudellinen tarkistus | Tarvitaan |

### 2.3 Selosteet käsittelytoimista

| Asia | Sisältö |
| --- | --- |
| Käyttötarkoitus | 30 artiklan 1 kohdan (RP) ja 2 kohdan (käsittelijä) selosteet |
| Lähtötiedot | Dokumentti 14; luettelo organisaatioista (käsittelijän seloste) |
| Vastuu | RP omastaan; YP käsittelijän selosteesta ja omista käsittelyistään |
| Ajankohta | Ennen pilottia |
| Riippuvuus toteutuksesta | Tietomalli lukittu |
| Tekninen näyttö | Skeemavalidaattorin tulos |
| Oikeudellinen tarkistus | Arvioitava, soveltuuko 30 artiklan 5 kohdan poikkeus pienille organisaatioille. Poikkeus ei sovellu, jos käsittely ei ole satunnaista tai koskee erityisiä tietoryhmiä. Suositus: seloste laaditaan joka tapauksessa. |

### 2.4 Teknisten ja organisatoristen turvatoimien kuvaus

| Asia | Sisältö |
| --- | --- |
| Käyttötarkoitus | 32 artiklan toimenpiteiden kuvaus; käsittelysopimuksen liite |
| Lähtötiedot | Olemassa oleva turvallisuusdokumentaatio (`docs/security/`), dokumentti 17, dokumentti 03 luvut 12–13 |
| Vastuu | YP (Security-linja) |
| Ajankohta | Ennen pilottia |
| Riippuvuus toteutuksesta | SEC-V1-04, SEC-V1-05, INF-1–INF-3 |
| Tekninen näyttö | Security-linjan oma näyttö; AT-09, AT-20, AT-24 |
| Oikeudellinen tarkistus | Ei välttämätön. Turvallisuuden riittävyys arvioidaan erikseen: tämä suunnitelma ei ole turvallisuusarvio. |

### 2.5 Tietojen säilytys- ja poistoperiaatteet

| Asia | Sisältö |
| --- | --- |
| Käyttötarkoitus | Säilytysajat tietoryhmittäin ja poistomenettelyt |
| Lähtötiedot | Dokumentti 15; päätös OD-L-04; kirjanpito- ja verosäännösten tarkistus virallisista lähteistä |
| Vastuu | RP päättää ajat; YP päättää lokien ja varmuuskopioiden ajat |
| Ajankohta | Periaate ennen pilottia; ajat ennen vaihetta BE-7 |
| Riippuvuus toteutuksesta | BE-6 (asetukset), BE-7 (ajot), INF-2, INF-3 |
| Tekninen näyttö | AT-13, AT-17, AT-18; `retention_purge`-tapahtumat |
| Oikeudellinen tarkistus | Tarvitaan (kirjanpitäjä tai juristi) |

### 2.6 Alikäsittelijöiden luettelo

| Asia | Sisältö |
| --- | --- |
| Käyttötarkoitus | Rekisterinpitäjän tiedonsaanti ja lupa (28 artiklan 2 kohta) |
| Lähtötiedot | Dokumentti 17 luvut 1–3; AWS:n alikäsittelijäsivu tarkistuspäivineen |
| Vastuu | YP |
| Ajankohta | Ennen pilottia; päivitys aina ennen uuden palvelun käyttöönottoa |
| Riippuvuus toteutuksesta | INF-1 (käyttöön otetut palvelut ja alue) |
| Tekninen näyttö | Infrastruktuurimäärittelyn palveluluettelo |
| Oikeudellinen tarkistus | Osana käsittelysopimusta |

### 2.7 Rekisteröityjen oikeuksien käsittelyprosessi

| Asia | Sisältö |
| --- | --- |
| Käyttötarkoitus | Ohje yrittäjälle pyyntöjen käsittelyyn ja YP:lle avustamiseen |
| Lähtötiedot | Dokumentti 16 |
| Vastuu | YP laatii ohjeen; RP noudattaa |
| Ajankohta | Ennen pilottia (käsin tehtävä versio); päivitys vaiheen FE-7 jälkeen |
| Riippuvuus toteutuksesta | BE-7, FE-7. Ennen niitä pyynnöt toteutetaan operaattorin toimin, mikä on kirjattava ohjeeseen. |
| Tekninen näyttö | AT-10, AT-11, AT-12 |
| Oikeudellinen tarkistus | Suositeltava (määräajat, 11 artiklan tilanteet) |

### 2.8 Tietoturvaloukkausten toimintasuunnitelma

| Asia | Sisältö |
| --- | --- |
| Käyttötarkoitus | Havaitseminen, arviointi, ilmoittaminen ja dokumentointi (33–34 artikla; käsittelijän ilmoitus RP:lle) |
| Lähtötiedot | Dokumentti 12 luku 6; dokumentti 17 luku 8; EDPB:n ohje 9/2022; päätös OD-L-12; RP:iden yhteystiedot |
| Vastuu | YP (käsittelijän osuus); RP (ilmoitus viranomaiselle ja rekisteröidyille) |
| Ajankohta | Ennen pilottia |
| Riippuvuus toteutuksesta | INF-2 (lokit) |
| Tekninen näyttö | AT-22; lokien säilytysmääritykset |
| Oikeudellinen tarkistus | Suositeltava |

### 2.9 Vaikutustenarvioinnin tarpeen arviointi

| Asia | Sisältö |
| --- | --- |
| Käyttötarkoitus | Kirjallinen arvio siitä, edellyttääkö käsittely 35 artiklan arviointia; tarvittaessa itse arviointi |
| Lähtötiedot | Dokumentti 12 luku 9; tietosuojavaltuutetun luettelo; dokumentit 14 ja 17 |
| Vastuu | RP; YP avustaa ja voi laatia yleisen arvion palvelusta |
| Ajankohta | Ennen pilottia; uudelleen ennen kaupallistamista ja ennen työntekijäkäyttöä |
| Riippuvuus toteutuksesta | GPS-1:n tekninen ratkaisu (OD-A-02) vaikuttaa arvioon |
| Tekninen näyttö | AT-06 |
| Oikeudellinen tarkistus | Suositeltava (OD-L-09) |

### 2.10 Tietojen siirtoja koskeva dokumentaatio

| Asia | Sisältö |
| --- | --- |
| Käyttötarkoitus | Kuvaus siitä, missä tiedot sijaitsevat, mitä siirtoja voi tapahtua ja millä perusteella |
| Lähtötiedot | Dokumentti 17 luvut 3–4; AWS:n ehtojen versio; päätös OD-L-10 |
| Vastuu | YP |
| Ajankohta | Ennen pilottia |
| Riippuvuus toteutuksesta | INF-1 (alue) |
| Tekninen näyttö | Infrastruktuurimäärittelyn aluemääritys |
| Oikeudellinen tarkistus | Tarvitaan, jos siirtoja kolmansiin maihin ei voida sulkea pois |

### 2.11 Palvelusuhteen päättämisen ja tietojen palauttamisen prosessi

| Asia | Sisältö |
| --- | --- |
| Käyttötarkoitus | Ohje ja sopimusehto organisaation tietojen palauttamisesta ja poistamisesta |
| Lähtötiedot | Dokumentti 13 luku 5; dokumentti 15 |
| Vastuu | YP |
| Ajankohta | Ennen pilottia (käsin tehtävä versio); lopullinen vaiheiden BE-7 ja INF-3 jälkeen |
| Riippuvuus toteutuksesta | BE-7, INF-3 |
| Tekninen näyttö | AT-14, AT-18; poistovahvistuksen malli |
| Oikeudellinen tarkistus | Osana käsittelysopimusta |

### 2.12 Täydentävät asiakirjat

| Asiakirja | Käyttötarkoitus | Vastuu | Ajankohta |
| --- | --- | --- | --- |
| Ylläpidon ohje: pääsy tuotantoon, tukitilanteet, kehitystyökalujen ja tekoälypalvelujen käyttö | DPA-REQ-001, 003, 012 | YP | Ennen pilottia |
| Palautusohje ja harjoitusten kirjaukset | GDPR-REQ-023 | YP | Ennen pilottia |
| Käyttöohje yrittäjälle: aliakset, muistiinpanot, kuittien peittäminen, säilytysajan asettaminen | GDPR-REQ-009, PRIV-DATA-017 | YP | Ennen pilottia |
| Informointimalli yrittäjän asiakkaille | GDPR-REQ-011 | YP laatii, RP käyttää | Ennen pilottia |
| Työntekijöiden informointi ja arvio työelämän säännöksistä | OD-L-08 | RP | Ennen työntekijäkäyttöä |
| AWS:n ehtojen ja alikäsittelijäluettelon arkistoitu versio | DPA-REQ-005 | YP | INF-1; päivitys määrävälein |

## 3. Järjestys ja riippuvuudet

```mermaid
flowchart TB
    D1[Päätökset OD-L-01, OD-L-02] --> S1[Selosteet käsittelytoimista]
    D1 --> S2[Tietosuojaselosteet]
    D1 --> S3[Käsittelysopimus]
    D4[Päätös OD-L-04] --> S5[Säilytys- ja poistoperiaatteet]
    S5 --> S2
    I1[INF-1: palvelut ja alue] --> S6[Alikäsittelijäluettelo]
    I1 --> S10[Siirtojen dokumentaatio]
    S6 --> S3
    S10 --> S3
    SEC[Security-dokumentaatio] --> S4[Turvatoimien kuvaus]
    S4 --> S3
    S9[DPIA-tarvearvio] --> S2
    B7[BE-7, FE-7] --> S7[Oikeuksien käsittelyprosessi]
    B7 --> S11[Päättämisprosessi]
    S11 --> S3
    I2[INF-2: lokit] --> S8[Loukkaussuunnitelma]
    S3 --> P[Pilotti oikeilla tiedoilla]
    S2 --> P
    S1 --> P
    S7 --> P
    S8 --> P
    S9 --> P
```

Pilotin voi aloittaa ennen vaiheita BE-7 ja FE-7 vain, jos oikeuksien
toteuttaminen ja päättäminen on kuvattu käsin tehtävänä menettelynä ja
rekisterinpitäjä hyväksyy sen. Suositus: pilotti oikeilla tiedoilla
alkaa vasta, kun BE-7 ja INF-3 ovat valmiit.

## 4. Edellytykset ennen tuotantokäyttöä oikeilla tiedoilla

| # | Edellytys | Viite |
| --- | --- | --- |
| 1 | Tietomallilaajennukset ja profiilieristys toteutettu (20 luku 11) | 09 |
| 2 | Hyväksyntätestit AT-01–AT-24 läpäisty | 10 |
| 3 | Oikeudelliset päätökset OD-L-01–05 ja OD-L-09–12 tehty | 11 |
| 4 | Asiakirjat 2.1–2.11 laadittu ja hyväksytty | Tämä dokumentti |
| 5 | Security-linjan oma hyväksyntä | Ei tämän suunnitelman piirissä |
| 6 | Palautusharjoitus tehty | AT-17, AT-18 |
| 7 | GDPR:n teksti ja kansalliset säännökset tarkistettu virallisista lähteistä (EUR-Lex ja Finlex eivät olleet luettavissa tämän työn aikana) | README luku 5 |

## 5. Lisäedellytykset ennen kaupallistamista

| Asia | Miksi |
| --- | --- |
| Vakiomuotoinen käsittelysopimus ja käyttöehdot | Useita rekisterinpitäjiä |
| Ylläpitäjän oma rekisterinpito: laskutus, asiakassuhteen hallinta, tuki | Uusia tietoryhmiä ja käsittelijöitä (maksupalvelu) |
| Vaikutustenarvioinnin uusiminen | Laajamittaisuus muuttuu |
| Alikäsittelijämuutosten ilmoitusmenettely | Sopimusvelvoite |
| Rekisteröityjen oikeuksien itsepalvelun kattavuus | Operaattorin käsityö ei skaalaudu |
| Organisaatiokohtaisen kryptografisen eristyksen arviointi | 15 luku 9; Security-linjan päätös |
| Sähköposti- ja ilmoituspalvelut | 17 luku 9 |
| Tietosuojavastaavan nimeämistarpeen arviointi | 37 artikla; ei arvioitu tässä |
| Auditointioikeuden käytännön toteutus | DPA-REQ-010 |

## 6. Mitä tämä suunnitelma ei tee

- Ei laadi eikä hyväksy sopimuksia tai selosteita.
- Ei ratkaise käsittelyperusteita, rooleja eikä säilytysaikoja.
- Ei totea järjestelmää GDPR:n tai käsittelysopimuksen mukaiseksi.
- Ei korvaa turvallisuusarviota eikä oikeudellista neuvontaa.

## 7. Yhtenäinen dokumentaatiokokonaisuus (PRIV-GDPR-05, 14.12.2026)

Kokonaisuus kootaan nykyisistä tehtävistä ja asiakirjoista. Rinnakkaisia
asiakirjoja ei tehdä.

**Julkiset asiakirjat** tulevat sivuille `/tietosuoja` ja `/esittely`.
Ne julkaistaan vain GUI-PUBLIC-03B:n totuudenmukaisuusportin kautta
(VERIFIED, IMPLEMENTED, PLANNED, UNKNOWN, NOT APPLICABLE), ja vain
todellista julkaisuympäristöä koskevat varmennetut väitteet ovat
julkaisukelpoisia.

**Sisäiset asiakirjat** pysyvät erillään julkisista.

| Asiakirja | Laji | Lähdeaineisto (nykyinen) | Tila | Puuttuu ennen julkaisua tai käyttöä |
| --- | --- | --- | --- | --- |
| Tietosuojaseloste | julkinen (13–14 art.) | tämä dokumentti 2.1; omistajan 22-kohtainen runko (GUI-PUBLIC-03A); 14 §7; 15 §11.10; 22 | runko B:llä (03A), sisältö paikkatekstinä | P2, P3, alikäsittelijät, siirrot; 03B-portti. Rekisterinpitäjä 1.0:ssa on yksityishenkilö (11 §6.2); yritystiedot vasta 2.0:ssa yhteen kohtaan |
| Käyttöehdot | julkinen | ei olemassa; 1.0:n rajaus (20 §28.8, P12) | ei aloitettu | omistajan liiketoimintaehdot; juristi |
| Tietoturvaseloste | julkinen | GUI-PUBLIC-02B (C), RECEIPT-SEC-01, SEC-asiakirjat | 02B jonossa | toteutustila: komponentti vs. integroitu vs. tuotannossa |
| Eväste- ja tallennustilaseloste | julkinen (Traficom, sähköisen viestinnän palvelulaki) | `api/session_transport.py` (istunto-, MFA- ja CSRF-eväste), GUI-testi "stores nothing in browser storage" | VERIFIED-sisältö saatavilla | Traficomin ohjeen tarkistus [VERIFY]; julkisen sivun palvelinlokit |
| Rekisteröidyn oikeuksien käyttöohje | julkinen | 16 §10–11, 15 §11.3 | suunniteltu | 1 kk + 2 kk:n menettely; yhteystieto (P6 ✓) |
| DPA (käsittelysopimus) | sisäinen / sopimus | 13; 11 §7; tämä dokumentti 2.2 | luonnos puuttuu | P2, P7 |
| TOM (tekniset ja organisatoriset toimenpiteet) | sisäinen (32 art.) | tämä dokumentti 2.4; RECEIPT-SEC-01; dokumentti 22; SEC-asiakirjat | koottavissa | toteutustila jokaiselle toimenpiteelle |
| ROPA (seloste käsittelytoimista) | sisäinen (30 art.) | GDPR-BE-01 (kanoninen sarakeinventaario); 14 §7; 15 §11.10 | koottavissa | P3, vastaanottajat, siirrot; inventaarion täydennys v023+ (B) |
| DPIA | sisäinen (35 art.) | 21 | alustava | omistajan arvio; juristi |
| Alikäsittelijäluettelo | sisäinen / julkinen osin | 17; GDPR-BE-02 | **UNKNOWN**: tuotantoympäristöä ei ole | todelliset palvelut, sopijaosapuolet ja alueet; myös sähköpostipalvelu, jos se käsittelee tietopyyntöjä [VERIFY, ei keksitä] |
| Säilytyspolitiikka | sisäinen + tiivistelmä julkisessa | GDPR-BE-02 (tekninen), 15 §11.10 (omistajan arvot) | arvot päätetty | GDPR-BE-02:n päivitys arvoilla (B); policy-moduulin toteutus |
| Tietoturva- ja tietosuojapolitiikat | sisäinen | SEC-AUTO-01, dokumentti 22, PRIV-GDPR-08 (loukkaukset, myöhemmin) | osittain | omistajan hyväksyntä |

Lisäksi `docs/compliance/*.md` (5.12.2026, vanhempi luonnossarja)
yhdistetään tähän kokonaisuuteen viitteenä, ei uutena versiona.
