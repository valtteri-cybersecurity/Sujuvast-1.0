# 13 – Käsittelysopimuksen (DPA) arkkitehtuurivaatimukset

Laadittu 10.12.2026. Mitä GDPR:n 28 artiklan mukainen henkilötietojen
käsittelysopimus edellyttää järjestelmältä. Tämä ei ole sopimusluonnos,
eikä tässä päätetä vastuunjakoa lopullisesti (OD-L-01, OD-L-11).

## 1. Lähtökohdat

- Sopimuksen vähimmäissisältö tulee 28 artiklan 3 kohdasta.
  Tietosuojavaltuutetun toimiston ohjeen mukaan sopimuksessa määritellään
  käsittelyn kohde, kesto, luonne ja tarkoitus, henkilötietojen tyypit,
  rekisteröityjen ryhmät sekä rekisterinpitäjän velvollisuudet ja
  oikeudet, ja alikäsittelijän käyttö edellyttää rekisterinpitäjän
  kirjallista lupaa.
- Roolit määräytyvät tosiasiallisen toiminnan mukaan (EDPB 07/2020).
- Tämä dokumentti erottaa kolme toteutustapaa: ohjelmiston ominaisuus,
  infrastruktuurin vaatimus ja organisatorinen menettely.
- Sopimustenhallintaa ei rakenneta käyttöliittymään.

## 2. Roolit ja vastuunjako (todennäköinen, vahvistamatta)

```mermaid
flowchart LR
    DS[Rekisteröity: yrittäjän asiakas] -. tiedot .-> C
    C[Yrittäjä tai yritys<br/>rekisterinpitäjä] -->|ohjeet, sopimus| P[Sujuvastin ylläpitäjä<br/>käsittelijä]
    P -->|alikäsittely, AWS DPA| S[AWS<br/>alikäsittelijä]
    W[Yrittäjän työntekijä<br/>rekisteröity ja käyttäjä] --> C
    P -. oma rekisterinpito .-> O[Tilit, tunnistautuminen,<br/>palvelun turvallisuus]
```

| Käsittely | Todennäköinen rekisterinpitäjä | Todennäköinen käsittelijä | Huomio |
| --- | --- | --- | --- |
| Asiakkaat (aliakset), käynnit, muistiinpanot, matkat, reitit, paikat, kulut, kuitit | Yrittäjä | Sujuvastin ylläpitäjä; AWS alikäsittelijänä | Ydinkäsittely. Sopimuksen kohde. |
| Työntekijöiden työ- ja matkakirjaukset | Yrittäjä (työnantaja) | Sujuvastin ylläpitäjä | OD-L-08 |
| Käyttäjätilit: sähköposti, näyttönimi, salasanatiiviste, MFA, istunnot | Avoin: joko yrittäjä (omien käyttäjiensä osalta) tai ylläpitäjä (palvelun tilinhallinta) | – | Ylläpitäjä päättää tunnistautumisen keinot, mikä viittaa omaan rekisterinpitäjyyteen. OD-L-01. |
| Palvelun turvallisuus: nopeusrajoitus, turvallisuustapahtumat, tekniset lokit | Sujuvastin ylläpitäjä | AWS | Ylläpitäjän oma tarkoitus |
| Organisaatioiden yhteystiedot palvelusuhdetta varten | Sujuvastin ylläpitäjä | – | Ei vielä järjestelmässä |
| Laskutus (tuleva kaupallistaminen) | Sujuvastin ylläpitäjä | Maksupalvelu | Ei versiossa 1.0 |

Arkkitehtuurin vaatimus rooleista riippumatta: asiakasdata
(liiketoimintataulut ja kuitit) ja tilidata (tunnistautumisen taulut)
ovat eroteltavissa, jotta kumpaankin voidaan soveltaa omaa
vastuunjakoaan, säilytystään ja poistoaan. Nykyinen taulujako tukee tätä.

Erityistilanne pilotissa: jos ylläpitäjä on itse yksi käyttäjistä tai
auttaa käyttäjiä heidän tunnuksillaan, roolit sekoittuvat. Ylläpitäjä ei
kirjaudu asiakasorganisaatioon eikä katso sen tietoja ilman
rekisterinpitäjän pyyntöä.

## 3. Vaatimukset

Toteutustapa: **O** = ohjelmisto, **I** = infrastruktuuri,
**M** = organisatorinen menettely.

| Tunniste | Peruste | Luonne | Velvoite | Ratkaisu | Tapa |
| --- | --- | --- | --- | --- | --- |
| DPA-REQ-001 | 28(3)(a) | SITOVA | Käsittely vain rekisterinpitäjän dokumentoitujen ohjeiden mukaan | Järjestelmän toiminnot ovat ohjeiden mukainen käsittely. Ylläpitäjä ei käytä asiakasdataa omiin tarkoituksiinsa: ei analytiikkaa, ei koulutusdataa, ei kopioita kehitysympäristöön. | O, M |
| DPA-REQ-002 | 28(3) johdanto, 5(1)(b) | SITOVA | Käsittelyn kohde, tarkoitus, tietotyypit ja rekisteröityjen ryhmät on rajattu | Dokumentti 14 on sopimuksen liitteen lähtötieto. Uusi tietoryhmä tai käyttötarkoitus vaatii liitteen päivityksen. | M |
| DPA-REQ-003 | 28(3)(b) | SITOVA | Luottamuksellisuus: pääsy vain valtuutetuilla, salassapitoon sitoutuneilla henkilöillä | Ylläpitäjällä ei ole sovellustason pääsyä organisaatioiden tietoihin. Tietokanta- ja tallennuspääsy vain nimetyillä rooleilla, kirjattuna (luku 6). | O, I, M |
| DPA-REQ-004 | 28(3)(c), 32 | SITOVA | Turvatoimet toteutettu ja kuvattu | Tekninen kuvaus kootaan olemassa olevasta turvallisuusdokumentaatiosta ja dokumentista 17. Turvatoimien riittävyyden arvioi Security-linja. | O, I, M |
| DPA-REQ-005 | 28(2), 28(4), 28(3)(d) | SITOVA + SOPIMUS | Alikäsittelijät vain rekisterinpitäjän luvalla; samat velvoitteet alikäsittelijälle; muutoksista ilmoitetaan | Alikäsittelijäluettelo (17 luku 1). Uutta ulkoista palvelua ei oteta käyttöön ilman luettelon päivitystä. AWS:n DPA on osa AWS:n palveluehtoja. | I, M |
| DPA-REQ-006 | 28(3)(e) | SITOVA | Avustaminen rekisteröityjen oikeuksien toteuttamisessa | Rekisterinpitäjä toteuttaa viennin, rajoituksen ja poiston itse käyttöliittymästä. Ylläpitäjä avustaa operaattorin työkalulla, kun itsepalvelu ei riitä. | O, M |
| DPA-REQ-007 | 28(3)(f), 33(2) | SITOVA | Avustaminen loukkauksissa; ilmoitus rekisterinpitäjälle ilman aiheetonta viivytystä | Organisaatiokohtainen vaikutusten rajaus, lokit, yhteystiedot ilmoitusta varten. Menettely on organisatorinen (OD-L-12). | O, I, M |
| DPA-REQ-008 | 28(3)(f), 35 | SITOVA | Avustaminen vaikutustenarvioinnissa | Tekninen kuvaus käsittelystä on saatavilla (12 luku 9, dokumentit 14 ja 17) | M |
| DPA-REQ-009 | 28(3)(g) | SITOVA | Tietojen palautus tai poisto palvelun päättyessä | Organisaation päättämisprosessi (luku 5) | O, I, M |
| DPA-REQ-010 | 28(3)(h) | SITOVA | Näyttö velvoitteiden noudattamisesta; auditointien salliminen | Tapahtumaloki rekisterinpitäjän luettavissa, tekninen dokumentaatio, hyväksyntätestien tulokset | O, M |
| DPA-REQ-011 | 28(3)(c), 32 | SITOVA + SUJUVAST | Organisaatioiden tiedot on eristetty toisistaan | Organisaatiotunniste jokaisella rivillä, yhdistelmäviiteavaimet, autorisointi palvelukerroksessa, organisaatiokohtaiset tallennusavaimet | O, I |
| DPA-REQ-012 | 28(3)(a), 44–49 | SITOVA + SOPIMUS | Siirrot kolmansiin maihin vain ohjeiden mukaan | Yksi EU-alue. Ei palveluja, jotka siirtävät tietoja EU:n ulkopuolelle. Tuotantodataa ei jaeta tukipyynnöissä. | I, M |
| DPA-REQ-013 | 28(10), 4(7) | SITOVA | Käsittelijä ei määritä käsittelyn tarkoituksia; oma rekisterinpito on eroteltu | Asiakasdata ja tilidata ovat eroteltavissa (luku 2). Ylläpitäjän omat käsittelyt dokumentoidaan erikseen. | O, M |
| DPA-REQ-014 | 30(2) | SITOVA | Käsittelijän seloste käsittelytoimista | Luettelo organisaatioista (rekisterinpitäjistä), käsittelyn ryhmistä, siirroista ja turvatoimista. Lähtötiedot järjestelmästä ja dokumentista 14. | M |

## 4. Velvoitteiden jako toteutustavan mukaan

### 4.1 Ohjelmistossa toteutettavat

| Ominaisuus | Vaatimus | Vaihe |
| --- | --- | --- |
| Organisaatioeristys uusille resursseille | DPA-REQ-011 | Jokainen BE-vaihe |
| Vienti, rajoitus ja poisto rekisterinpitäjälle | DPA-REQ-006 | BE-7, FE-7 |
| Tapahtumaloki ja sen lukunäkymä | DPA-REQ-010 | BE-1, BE-7, FE-7 |
| Organisaation vienti ja päättäminen | DPA-REQ-009 | BE-7 |
| Ei analytiikkaa, ei ulkoisia kutsuja | DPA-REQ-001, 012 | FE-1, GPS-1 |
| Tilidatan ja asiakasdatan erottelu | DPA-REQ-013 | Nykyinen rakenne |

### 4.2 Infrastruktuurin vaatimukset

| Vaatimus | Viite | Vaihe |
| --- | --- | --- |
| Yksi EU-alue kaikille palveluille | 17 luku 4 | INF-1 |
| Yksityinen kuittitallennus, salaus, pääsylokit | 17 luku 5 | INF-1 |
| Erilliset roolit sovellukselle, ajastuksille, poistoille ja operaattorille | 05 luku 9.2 | DB-4, INF-2 |
| Lokien säilytysajat | 17 luku 8 | INF-2 |
| Varmuuskopioiden säilytysaika ja palautusmenettely | 17 luku 10 | INF-3 |
| Tuotannon ja kehityksen erottaminen | 17 luku 12 | INF-1 |

### 4.3 Organisatoriset menettelyt

| Menettely | Vastuu | Dokumentti |
| --- | --- | --- |
| Käsittelysopimus rekisterinpitäjän kanssa | Ylläpitäjä ja rekisterinpitäjä | 19 |
| Alikäsittelijäluettelon ylläpito ja muutosilmoitukset | Ylläpitäjä | 19 |
| AWS:n alikäsittelijämuutosten seuranta | Ylläpitäjä | 17 luku 3 |
| Loukkausten käsittely ja ilmoittaminen | Ylläpitäjä (rekisterinpitäjälle), rekisterinpitäjä (viranomaiselle) | 19 |
| Ylläpitohenkilöiden salassapito ja pääsynhallinta | Ylläpitäjä | 19 |
| Rekisteröityjen pyyntöjen vastaanotto ja henkilöllisyyden varmistus | Rekisterinpitäjä | 16 luku 10 |
| Säilytysaikojen päättäminen | Rekisterinpitäjä | 15 |
| Kehitystyökalujen ja tekoälypalvelujen käyttösäännöt | Ylläpitäjä | 17 luku 12 |

## 5. Organisaation palvelusuhteen päättäminen

Prosessi toteutetaan operaattorin työkaluna (`operations/offboarding.py`),
ei käyttöliittymässä. Tila on taulussa `organization_offboarding`
(03 luku 11.2). Jokainen vaihe on toistettava ja kirjoittaa tapahtuman.

```mermaid
stateDiagram-v2
    [*] --> requested: rekisterinpitäjän kirjallinen pyyntö
    requested --> access_ended: pääsy päätetty
    access_ended --> exported: vienti toimitettu tai siitä luovuttu
    exported --> deleting: odotusaika kulunut, ei säilytysestettä
    deleting --> deleted: poisto valmis ja todennettu
    requested --> cancelled: pyyntö peruttu
    access_ended --> cancelled: pyyntö peruttu
    exported --> cancelled: pyyntö peruttu
    deleted --> [*]
```

| # | Vaihe | Toteutus | Tila |
| --- | --- | --- | --- |
| 1 | Pääsyn hallittu päättäminen | Organisaatio merkitään passiiviseksi (`organizations.is_active = false`), jolloin nykyinen autorisointi estää kaiken käytön. Jäsenten istunnot päätetään Security-kerroksen olemassa olevalla mekanismilla. Ajastetut tehtävät ohittavat passiivisen organisaation. | `access_ended` |
| 2 | Tietojen vienti | Sama toiminto kuin `GET /privacy/organization/export`, ajettuna operaattorin työkalulla: kaikki liiketoimintataulut JSON- ja CSV-muodossa sekä kuittitiedostot alkuperäisessä muodossaan. Voidaan tehdä myös ennen vaihetta 1 rekisterinpitäjän omasta käyttöliittymästä. | – |
| 3 | Tietojen palauttaminen rekisterinpitäjälle | Vientipaketti toimitetaan sovitulla suojatulla tavalla. Paketti on väliaikainen tiedosto, jolla on poistopäivä. Vastaanotto kuitataan. | `exported` |
| 4 | Käsittelyn rajoittaminen tarvittaessa | Jos poistoa ei voi vielä tehdä (riita, säilytysvelvoite, rekisterinpitäjän pyyntö), asetetaan `legal_hold`. Organisaatio pysyy passiivisena: tiedot säilyvät, mutta niitä ei käsitellä. | `exported` |
| 5 | Tietokantatietojen poisto | Roolilla `offboarding`, erissä (enintään 3 000 riviä transaktiossa), riippuvuusjärjestyksessä (15 luku 4), aina ehdolla `organization_id = <tunniste>`. Lopuksi jäsenyydet, asetukset ja organisaatiorivi. | `deleting` |
| 6 | Kuittitiedostojen poisto | Kaikki objektit, versiot ja poistomerkinnät etuliitteellä `receipts/<organisaatio>/` | `deleting` |
| 7 | Vientien ja väliaikaisten tiedostojen poisto | Vaiheen 3 paketti poistetaan määräpäivänä. Muita palvelinpuolen vientitiedostoja ei ole (raporttiviennit eivät tallennu). | `deleting` |
| 8 | Varmuuskopioiden vanheneminen | Poistoa ei ajeta varmuuskopioihin. Viimeinen päivä, jona organisaation tietoja voi olla varmuuskopioissa, lasketaan säilytysajasta ja kirjataan. Poisto on poistokirjanpidossa, joten palautus ei palauta tietoja käyttöön (15 luku 7). | – |
| 9 | Poistamisen dokumentointi | Tapahtumat `offboarding_started` ja `organization_deleted` rivimäärineen sekä poistokirjanpidon merkintä. Rekisterinpitäjälle annetaan kirjallinen vahvistus: mitä poistettiin, milloin ja mihin asti varmuuskopioita on. | `deleted` |
| 10 | Lakisääteiset säilytysvelvoitteet | Kirjanpitoaineiston säilytysvelvollisuus on rekisterinpitäjällä, joka saa aineiston vaiheessa 3. Ylläpitäjä säilyttää vain sen, mitä laki vaatii ylläpitäjältä itseltään (OD-L-04). Poikkeukset kirjataan. | – |

Muiden organisaatioiden suojaaminen:

- Jokainen poistolause sisältää organisaation tunnisteen. Työkalu ei
  hyväksy poistoa ilman sitä.
- Työkalu laskee ennen poistoa ja sen jälkeen jokaisen taulun rivimäärät
  kaikille muille organisaatioille yhteensä ja pysähtyy, jos ne
  muuttuvat (AT-14).
- Käyttäjätili (`users`) poistetaan tai tyhjennetään vain, jos sillä ei
  ole jäsenyyttä muussa organisaatiossa (OD-A-10).
- Tunnistautumisen taulujen rivit (istunnot, MFA, kirjautumistiedot)
  kuuluvat käyttäjälle, eivät organisaatiolle. Niiden käsittely seuraa
  käyttäjätilin kohtaloa ja kuuluu Security-kerrokselle.
- Yhdistelmäviiteavainten vuoksi organisaation rivit eivät voi viitata
  toisen organisaation riveihin, joten poisto ei jätä katkenneita
  viittauksia muualle.
- `privacy_events`-rivit säilyvät (ei viiteavainta), koska ne ovat
  näyttö poistosta. Ne eivät sisällä asiakastietoja.

Odotusaika vaiheiden 3 ja 5 välillä on sopimusasia (OD-L-11).

## 6. Ylläpitäjän pääsy ja operaattorin työkalut

| Asia | Vaatimus |
| --- | --- |
| Sovellustason pääsy | Ylläpitäjällä ei ole yleistä pääkäyttäjätiliä, joka näkisi kaikkien organisaatioiden tiedot. Nykyinen malli (jäsenyys per organisaatio) säilyy. |
| Tietokantapääsy | Vain nimetyillä rooleilla. Operaattorin työkalut käyttävät kyvykkyyksiä `privacy_erasure` ja `offboarding`, eivät omistajaroolia. |
| Työkalujen tulosteet | Rivimäärät ja tunnisteet. Ei aliaksia, muistiinpanoja eikä kuittien sisältöä. |
| Kirjaus | Jokainen työkalun ajo kirjoittaa tapahtuman `actor_kind = 'operator'` |
| Tukitilanteet | Ylläpitäjä ei pyydä käyttäjältä kuvakaappauksia, joissa näkyy asiakastietoja, eikä käsittele tuotantodataa kehitystyökaluilla (17 luku 12) |
| Operaattorin työkalut versiossa 1.0 | Organisaation päättäminen, palautuksen uudelleenajo, säilytysajon käsiajo, vanhan datan muunnoksen hyväksyntä |

## 7. Lähteet

Tarkistettu 9.12.2026. Tila on README:n luvussa 5.

| Lähde | Osoite | Luonne |
| --- | --- | --- |
| Asetus (EU) 2016/679, 28 artikla | https://eur-lex.europa.eu/eli/reg/2016/679/oj (haku epäonnistui, vahvistamatta) | Sitova |
| EDPB Guidelines 07/2020, Concepts of controller and processor, lopullinen 7.7.2021 | https://www.edpb.europa.eu/ → Our Work & Tools → Guidelines | Ohje |
| Tietosuojavaltuutetun toimisto: henkilötietojen käsittelijän velvollisuudet | https://tietosuoja.fi/ → Organisaatiot → Rekisterinpitäjä ja käsittelijä | Ohje |
| AWS Service Terms, kohta 1.14 (päivitetty 4.12.2026) | https://aws.amazon.com/service-terms/ | Sopimusehto |
| AWS GDPR Center | https://aws.amazon.com/compliance/gdpr-center/ | Palveluntarjoajan kuvaus |
| AWS Sub-processors (päivitetty 30.10.2026) | https://aws.amazon.com/compliance/sub-processors/ | Sopimusehto |
