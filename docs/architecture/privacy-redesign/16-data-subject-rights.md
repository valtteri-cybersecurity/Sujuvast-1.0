# 16 – Rekisteröityjen oikeuksien toteutus

Laadittu 10.12.2026. Miten järjestelmä tukee GDPR:n 12–22 artiklan
oikeuksia. Oikeuksien soveltuvuus yksittäistapauksessa on
rekisterinpitäjän ratkaistava: tämä dokumentti kuvaa tekniset
edellytykset, ei oikeudellista ratkaisua.

## 1. Lähtökohdat

### 1.1 Kuka tekee mitä

| Toimija | Tehtävä |
| --- | --- |
| Rekisteröity (yrittäjän asiakas) | Esittää pyynnön yrittäjälle. Ei ole Sujuvastin käyttäjä eikä asioi järjestelmän kanssa. |
| Rekisterinpitäjä (yrittäjä) | Vastaanottaa pyynnön, varmistaa henkilöllisyyden, tunnistaa, mikä alias on kyseessä, ratkaisee pyynnön ja toteuttaa sen käyttöliittymästä |
| Käsittelijä (Sujuvastin ylläpitäjä) | Avustaa, kun itsepalvelu ei riitä (DPA-REQ-006). Ei vastaa rekisteröidylle suoraan. |
| Käyttäjä rekisteröitynä (yrittäjä itse, työntekijä) | Käyttää omia oikeuksiaan suoraan sovelluksessa tai rekisterinpitäjän kautta (luku 9) |

### 1.2 Tunnistaminen ilman nimeä (11 artikla)

Järjestelmässä ei ole asiakkaan nimeä, joten järjestelmä ei voi itse
yhdistää pyyntöä henkilöön. Yhdistäminen tapahtuu näin:

1. Rekisteröity esittää pyynnön yrittäjälle.
2. Yrittäjä tietää, millä aliaksella hän on kirjannut kyseisen henkilön.
3. Yrittäjä valitsee asiakkaan käyttöliittymästä. Kaikki toiminnot
   kohdistuvat asiakkaan sisäiseen tunnisteeseen.

Seuraukset:

- Nimeä tai muuta tunnistetta ei tallenneta oikeuksien toteuttamista
  varten (GDPR-REQ-010, PRIV-DATA-005).
- Jos yrittäjä ei pysty yhdistämään pyytäjää mihinkään aliakseen,
  tilanne voi kuulua 11 artiklan 2 kohdan piiriin: rekisterinpitäjä
  ilmoittaa asiasta, ja 15–20 artiklaa ei sovelleta, ellei rekisteröity
  anna lisätietoja tunnistamista varten. Arvio on rekisterinpitäjän.
- Sujuvastin ylläpitäjä ja AWS eivät pysty tunnistamaan asiakasta
  lainkaan. Tämä on tarkoitus.
- Yrittäjän oma tieto siitä, kuka alias on, on hänen hallussaan
  järjestelmän ulkopuolella. Se on osa rekisterinpitäjän käsittelyä, ja
  tietosuojaselosteen on katettava se.

### 1.3 Mitä asiakkaan tietoihin kuuluu

Asiakkaan sisäisellä tunnisteella löytyvät tiedot:

| Taulu | Yhteys |
| --- | --- |
| `clients` | Rivi itse |
| `client_services` | `client_id` |
| `visits` | `client_id` |
| `visit_notes`, `visit_note_history` | Käynnin kautta |
| `driven_trips`, `driven_trip_stops` | Käynnin kautta (`visit_id`) |
| `driven_trip_stops` muissa matkoissa | `client_id` pysähdyksenä |
| `route_templates`, `route_template_stops` | `client_id` (asiakkaan reitit) |
| `route_template_stops` muissa reiteissä | `client_id` pysähdyksenä |
| `places` | `client_id` (linkitetyt paikat) |
| `expenses` | Käynnin tai matkan kautta |
| `receipts` | Kulun, käynnin tai matkan kautta |
| `distance_measurements` | Asiakkaan käyntien matkojen ja asiakkaan reittien kautta |

Vapaassa tekstissä (muiden asiakkaiden muistiinpanot, kulujen
kuvaukset) voi olla mainintoja, joita tunniste ei tavoita. Niitä ei voi
hakea ilman nimeä. Rekisterinpitäjä vastaa siitä, ettei kirjoita yhden
asiakkaan tietoja toisen asiakkaan kenttiin. Tämä rajoite kerrotaan
tietosuojatoimintojen ohjeessa.

## 2. Pääsy tietoihin ja vienti (15 artikla)

`GET /privacy/clients/{id}/export` (06 luku 10).

Vientitiedoston rakenne (JSON):

```text
{
  "export_kind": "client",
  "generated_at": "<aika>",
  "organization_id": <n>,
  "client": { "id", "alias", "archived", "restricted", "created_at" },
  "service_rates": [ { "service_name", "hourly_rate" } ],
  "visits": [ { "id", "status", "service_name", "planned_date",
                "completed_date", "started_at", "ended_at",
                "duration_minutes", "price", "distance_km",
                "description", "completion_source" } ],
  "notes": [ { "visit_id", "content", "created_at", "updated_at",
               "history": [ { "old_content", "new_content", "changed_at" } ] } ],
  "trips": [ { "visit_id", "trip_date", "distance_km", "distance_class",
               "stops": [ "<nimi>" ] } ],
  "route_templates": [ { "name", "stops": [ "<nimi>" ], "distance_km",
                         "distance_source" } ],
  "places": [ { "name" } ],
  "expenses": [ { "expense_date", "amount", "category", "description",
                  "visit_id" } ],
  "receipts": [ { "id", "receipt_date", "vendor_name", "total_amount",
                  "content_type", "download_url", "download_expires_at" } ],
  "processing_information": { "retention_setting", "restriction" }
}
```

Säännöt:

- Vienti sisältää vain tämän asiakkaan tiedot. Pysähdysluetteloissa
  toisen asiakkaan alias korvataan tekstillä "Toinen asiakas"
  (15 artiklan 4 kohta: muiden oikeudet).
- Työntekijöiden tunnistetietoja ei sisällytetä. Tekijä ilmaistaan
  roolina, jos rekisterinpitäjä niin valitsee (oletus: ei sisälly).
- CSV-muoto on sama sisältö taulu kerrallaan zip-paketissa.
- Kuittitiedostot toimitetaan lyhytikäisinä latausosoitteina. Kuitti
  sisältyy asiakkaan vientiin vain, jos se on linkitetty asiakkaan
  käyntiin; rekisterinpitäjä arvioi, sisältääkö se rekisteröidyn tietoja.
- Sisäiset tunnisteet ovat mukana, koska ne ovat osa käsiteltävää
  tietoa ja auttavat kohdistamaan jatkopyynnön.
- 15 artiklan 1 kohdan muut tiedot (tarkoitukset, vastaanottajat,
  säilytysaika, oikeudet) annetaan rekisterinpitäjän vastauksessa
  tietosuojaselosteen pohjalta. Järjestelmä liittää mukaan voimassa
  olevan säilytysasetuksen ja rajoitustilan.
- Jokainen vienti kirjoittaa tapahtuman `client_exported`.

EDPB:n ohjeen 01/2022 mukaan pääsyoikeus koskee henkilötietoja, ei
välttämättä asiakirjoja sellaisenaan, ja tiedot on annettava tiiviissä
ja ymmärrettävässä muodossa. JSON on koneluettava; rekisterinpitäjä voi
toimittaa rekisteröidylle CSV-paketin tai tulosteen.

## 3. Oikaisu (16 artikla)

| Tieto | Oikaisutapa |
| --- | --- |
| Alias | `PATCH /clients/{id}` |
| Asiakashinta, oletuspalvelu, oletusreitti | Asiakkaan muokkaus |
| Suunniteltu käynti | `PATCH /visits/{id}` |
| Toteutunut käynti (päivä, ajat, kesto, hinta, palvelu) | `POST /visits/{id}/correct` (admin) |
| Virheellinen automaattinen kuittaus | `POST /visits/{id}/revert-auto-completion` |
| Muistiinpano | Muistiinpanon muokkaus; vanha sisältö jää historiaan |
| Matkan kilometrit ja pysähdykset | `PUT /visits/{id}/trip`, `PATCH /driven-trips/{id}` |
| Mittaus | Korjattu arvo mittaukseen; alkuperäinen mitattu arvo säilyy |
| Reittipohja, paikka | Muokkaus |
| Kulu, kuitin metatiedot | Muokkaus |
| Kuittitiedosto | Ei muokata. Virheellinen poistetaan ja korvataan. |

Huomiot:

- Muistiinpanohistoria säilyttää virheellisen sisällön. Jos oikaisun
  tarkoitus on poistaa virheellinen tieto kokonaan, historiarivit on
  poistettava: tämä tehdään tietosuojatoimintona (admin), ei tavallisena
  muokkauksena. Toteutus: `erase_note_history(visit_id)` ja reitti
  `POST /privacy/visits/{id}/erase-note-history` osana vaihetta BE-7.
- Oikaisu ei muuta jo ladattuja vientitiedostoja. Vientitapahtumista
  näkyy, onko tietoja viety ennen oikaisua (19 artikla, luku 10).

## 4. Poistaminen (17 artikla)

`POST /privacy/clients/{id}/erase` (06 luku 10). Vaatii admin-roolin ja
aliaksen kirjoittamisen vahvistukseksi.

### 4.1 Tilat

| Tila | Käyttö | Tulos |
| --- | --- | --- |
| `full` | Ei säilytysvelvoitetta tai rekisterinpitäjä on todennut, ettei aineistoa tarvitse säilyttää | Kaikki asiakkaan tunnisteeseen liittyvät rivit ja tiedostot poistetaan |
| `retain_financial_records` | Kirjanpitoaineisto on säilytettävä | Asiakasrivi säilyy rajoitettuna, ja alias korvataan järjestelmän tunnisteella; rahamääräiset rivit säilyvät; muu poistetaan |

### 4.2 Vaiheet tilassa `full`

1. Autorisointi sovellusroolilla: admin, asiakas kuuluu organisaatioon,
   vahvistusalias täsmää, rajoitus `legal_retention` ei ole voimassa.
2. Kirjanpitomerkintä `client_erased` (15 luku 7).
3. Poisto roolilla `privacy_erasure`, erissä, järjestyksessä
   (15 luku 4.2):
   - asiakkaan käynteihin linkitetyt kuitit (objektit ja rivit);
   - asiakkaan käynteihin linkitetyt kulut;
   - käyntien muistiinpanohistoria ja muistiinpanot;
   - käyntien matkat ja niiden pysähdykset;
   - käynnit;
   - asiakkaan reittipohjat pysähdyksineen (oletusreitin viittaus
     tyhjennetään ensin);
   - mittaukset, joihin ei enää viitata;
   - asiakkaaseen linkitetyt paikat, joihin mikään muu reitti tai matka
     ei viittaa; muuten linkitys tyhjennetään;
   - asiakashinnat;
   - asiakasrivi.
4. Asiakas pysähdyksenä muissa reiteissä ja matkoissa:
   - muiden asiakkaiden ja omien reittien pohjista asiakaspysähdys
     poistetaan, peräkkäin jäävät samat pysähdykset yhdistetään ja
     pohjan pituus tyhjennetään (reitti ei ole enää sama); pohja, jolle
     jää alle kaksi pysähdystä, poistetaan, jos mikään matka ei viittaa
     siihen, ja muuten arkistoidaan;
   - toteutuneiden matkojen tilannekuvista (itsenäiset matkat ja muiden
     asiakkaiden käynnit) asiakaspysähdysrivi poistetaan; matkan
     kilometrit, päivä ja tarkoitus säilyvät.
5. Tapahtumarivi `client_erased` rivimäärineen.
6. Vastaus: poistetut rivimäärät tauluittain.

Kulu, joka on linkitetty asiakkaan käyntiin, on myös yrityksen
kirjanpitoa. Siksi tila `full` näyttää ennen vahvistusta, montako kulua
ja kuittia poistuu, ja ohjaa valitsemaan tilan
`retain_financial_records`, jos aineisto on säilytettävä.

### 4.3 Tila `retain_financial_records`

Säilyvät (ehdotus, vahvistettava: OD-L-07):

| Rivi | Mitä säilyy | Mitä poistetaan tai tyhjennetään |
| --- | --- | --- |
| `clients` | Rivi, `restricted_at`, `restriction_reason = 'legal_retention'`, tarkistuspäivä | Alias korvataan arvolla `Poistettu <tunniste>`, oletukset tyhjennetään |
| `visits` (toteutuneet) | Päivä, kesto, hinta, palvelu, kilometrit | `description` tyhjennetään |
| `visits` (suunnitellut, perutut) | – | Poistetaan |
| `visit_notes`, `visit_note_history` | – | Poistetaan |
| `driven_trips` | Päivä, kilometrit, lähde | Pysähdykset poistetaan |
| `expenses`, `receipts` | Kaikki | – |
| `route_templates`, `places`, `client_services` | – | Poistetaan kuten tilassa `full` |

Tämä ei ole anonymisointi (15 luku 1). Säilytetyt rivit ovat edelleen
henkilötietoja rajoitetussa tilassa, ja ne poistetaan, kun säilytysaika
päättyy (säilytysajo tai rajoituksen tarkistuspäivä).

### 4.4 Rajaukset

- Varmuuskopiot: poisto ei ulotu niihin. Vastauksessa ja
  rekisterinpitäjän ohjeessa kerrotaan varmuuskopioiden säilytysaika
  (15 luku 6).
- 17 artiklan 3 kohdan poikkeukset (lakisääteinen velvoite,
  oikeusvaateet) arvioi rekisterinpitäjä. Järjestelmä tarjoaa tilat,
  ei ratkaisua.
- Poisto on peruuttamaton. Siksi se vaatii vahvistuksen ja on erillään
  päivittäisistä näkymistä.

## 5. Käsittelyn rajoittaminen (18 artikla)

`POST /privacy/clients/{id}/restrict` ja `/lift-restriction`.

| Asia | Toteutus |
| --- | --- |
| Merkintä | `clients.restricted_at`, `restriction_reason`, `restriction_review_date` |
| Syyt | `data_subject_request` (täsmällisyys kiistetty, vastustaminen vireillä, rekisteröity pyytää säilytystä), `legal_retention` (säilytysvelvoite poistopyynnön jälkeen), `dispute` (oikeusvaade) |
| Vaikutus lukemiseen | Asiakas ei näy listoissa, valikoissa, haussa, suunnittelunäkymissä eikä asiakaskohtaisissa raporttiriveissä. Admin näkee sen tietosuojanäkymässä. |
| Vaikutus kirjoittamiseen | Uusia käyntejä, reittejä tai hintoja ei voi luoda. Olemassa olevia ei voi muokata. Poikkeus: tietosuojatoiminnot. |
| Raportit | Rajoitetun asiakkaan käynnit sisältyvät kokonaissummiin (kirjanpidon eheys), mutta eivät näy asiakaskohtaisina riveinä. Tämä on ehdotus: jos rajoituksen syy edellyttää summista poistamista, rekisterinpitäjä käyttää poistoa. |
| Säilytysajo | Ei poista rajoitetun asiakkaan rivejä syillä `legal_retention` ja `dispute` |
| Purku | Admin poistaa rajoituksen. 18 artiklan 3 kohdan mukainen ilmoitus rekisteröidylle ennen purkua on rekisterinpitäjän tehtävä; käyttöliittymä muistuttaa siitä yhdellä rivillä. |
| Tarkistuspäivä | Tiedot ja tietosuoja -osio näyttää adminille rajoitukset, joiden tarkistuspäivä on ohitettu. Ei automaattista purkua. |
| Toteutus koodissa | Yksi ehto asiakaskyselyissä (`restricted_at IS NULL`) ja yksi tarkistus kirjoittavissa palveluissa (`ProcessingRestrictedError`). Ei erillistä taulua. |

Rajoitus kohdistuu asiakkaaseen kokonaisuutena. Yksittäisen käynnin tai
kentän rajoitusta ei toteuteta versiossa 1.0.

## 6. Siirrettävyys (20 artikla)

- Sama vienti kuin luvussa 2, JSON- tai CSV-muodossa (jäsennelty,
  yleisesti käytetty, koneluettava).
- Oikeus koskee tietoja, jotka rekisteröity on itse toimittanut ja
  joiden käsittely perustuu suostumukseen tai sopimukseen ja tapahtuu
  automaattisesti. Suuri osa Sujuvastin tiedoista on yrittäjän itse
  kirjaamia, ja peruste voi olla muu. Soveltuvuus on siksi rajallinen ja
  rekisterinpitäjän arvioitava (OD-L-02).
- Suoraa siirtoa toiseen järjestelmään ei toteuteta.
- Organisaation vienti (`GET /privacy/organization/export`) palvelee
  rekisterinpitäjän omaa tarvetta siirtää tietonsa pois (DPA-REQ-009),
  mikä on eri asia kuin rekisteröidyn oikeus.

## 7. Vastustaminen ja automaattinen päätöksenteko (21 ja 22 artikla)

| Asia | Tilanne |
| --- | --- |
| Vastustaminen | Soveltuu, jos peruste on oikeutettu etu. Toteutus: rajoitus arvioinnin ajaksi, sen jälkeen poisto tai rajoituksen purku. |
| Suoramarkkinointi | Ei ole |
| Profilointi | Ei ole |
| Automaattiset päätökset | Automaattinen käyntikuittaus muuttaa kirjauksen tilaa. Se ei kohdistu asiakkaaseen päätöksenä, käyttäjä näkee sen ilmoituksena ja voi perua sen. Suunnitelman arvion mukaan se ei ole 22 artiklan tarkoittama päätös, mutta arvio kuuluu rekisterinpitäjälle. |

## 8. Informointi (12–14 artikla)

- Informointi on rekisterinpitäjän tehtävä ja tapahtuu järjestelmän
  ulkopuolella (yrittäjän ja asiakkaan välillä).
- Järjestelmä tukee sitä kolmella tavalla: dokumentti 14 antaa
  selosteen sisällön, asetuksissa on linkki tietosuojaselosteeseen, ja
  käyttöönotto kertoo yhdellä rivillä, mitä Sujuvast ei tallenna.
- Sujuvastin ylläpitäjä laatii mallipohjan, jota yrittäjä voi käyttää
  omien asiakkaidensa informointiin (dokumentti 19).
- Käyttäjien (yrittäjä, työntekijät) informointi tilien ja
  tunnistautumisen käsittelystä on sen tahon tehtävä, joka on näiden
  tietojen rekisterinpitäjä (OD-L-01).

## 9. Käyttäjät rekisteröityinä

| Oikeus | Toteutus |
| --- | --- |
| Pääsy | `GET /privacy/users/me/export`: tilin perustiedot (sähköposti, näyttönimi, luontiaika), jäsenyydet ja roolit, omat käynnit, matkat, mittaukset, kulut ja kuittien luettelo, omat asetukset. Ei salasanatiivisteitä, MFA-salaisuuksia eikä istuntotunnisteita. Tunnistautumisen tapahtumatietojen sisällyttäminen on Security-agentin päätettävä. |
| Oikaisu | Näyttönimi ja sähköposti nykyisillä tilitoiminnoilla (Security-kerros) |
| Poisto | Avoin (OD-A-10). Ehdotus: tilin tunnistetiedot tyhjennetään ja kirjautumistiedot poistetaan; työkirjaukset säilyvät organisaation aineistona viittaamassa tyhjennettyyn tiliin. |
| Rajoitus | Tilin deaktivointi (nykyinen toiminto) |
| Työntekijän kirjaukset | Kuuluvat työnantajan (rekisterinpitäjän) aineistoon. Työntekijä näkee omansa sovelluksessa. |

Työntekijöiden tietojen käsittely laajemmin on avoin (OD-L-08).

## 10. Hallinnollinen prosessi

```mermaid
flowchart TB
    A[Pyyntö saapuu yrittäjälle] --> B{Henkilöllisyys varmistettu?}
    B -- ei --> B2[Pyydä lisätietoja]
    B -- kyllä --> C{Löytyykö alias?}
    C -- ei --> C2[11 artiklan arvio, vastaus rekisteröidylle]
    C -- kyllä --> D{Pyynnön laji}
    D -- pääsy, siirto --> E[Vie asiakkaan tiedot]
    D -- oikaisu --> F[Korjaa tiedot]
    D -- rajoitus, vastustus --> G[Rajoita käsittelyä]
    D -- poisto --> H{Säilytysvelvoite?}
    H -- ei --> I[Poista: full]
    H -- kyllä --> J[Poista: retain_financial_records]
    E --> K[Vastaa rekisteröidylle määräajassa]
    F --> K
    G --> K
    I --> K
    J --> K
    K --> L[Kirjaa pyyntö omaan pyyntöluetteloon]
```

- Määräaika (12 artiklan 3 kohta: kuukausi, pidennettävissä) on
  rekisterinpitäjän seurattava. Järjestelmä ei seuraa pyyntöjä.
- Pyyntöluettelo (kuka pyysi, mitä, milloin vastattiin) pidetään
  järjestelmän ulkopuolella, koska se sisältää rekisteröidyn nimen.
  Järjestelmän tapahtumaloki täydentää sitä sisäisillä tunnisteilla.
- 19 artikla: järjestelmä ei luovuta tietoja vastaanottajille. Jos
  yrittäjä on vienyt tietoja kirjanpitäjälle, hän ilmoittaa oikaisusta
  tai poistosta itse. Tapahtumaloki näyttää vientien ajankohdat.
- Kun rekisterinpitäjä tarvitsee apua (esimerkiksi keskeytynyt poisto),
  hän pyytää sitä ylläpitäjältä kirjallisesti. Ylläpitäjä toimii
  operaattorin työkalulla ja kirjaa toimen (13 luku 6).

## 11. Soveltuvuuden yhteenveto

Oikeuksien soveltuvuus riippuu käsittelyperusteesta. Taulukko on
yleiskuva, ei ratkaisu yksittäistapaukseen.

| Oikeus | Sopimus | Lakisääteinen velvoite | Oikeutettu etu | Tekninen tuki |
| --- | --- | --- | --- | --- |
| Informointi | Kyllä | Kyllä | Kyllä | Luku 8 |
| Pääsy | Kyllä | Kyllä | Kyllä | Luku 2 |
| Oikaisu | Kyllä | Kyllä | Kyllä | Luku 3 |
| Poisto | Kyllä, kun tarve päättyy | Ei siltä osin kuin säilytys on lakisääteistä | Kyllä, erityisesti vastustamisen jälkeen | Luku 4 |
| Rajoitus | Kyllä | Kyllä | Kyllä | Luku 5 |
| Siirto | Kyllä (itse toimitetut tiedot) | Ei | Ei | Luku 6 |
| Vastustaminen | Ei | Ei | Kyllä | Luku 7 |

## 10. PRIV-GDPR-03: tarkastus ja vienti, toteutussuunnitelma (14.12.2026)

Tila: omistaja hyväksyi suunnitelman ja tarkennukset R1–R6 ehdollisesti.
Toteutuksen tekee B, ja se on NO-GO ennen GDPR-BE-02:n valmistumista ja
yhteistä hyväksyntää.

Pohjana ovat tämän dokumentin luku 2 sekä GDPR-BE-01/02
(`docs/gdpr-be/gdpr_data_inventory.md`, jonka kanoninen sarakeluettelo
kattaa v001–v022).

- **Valtuutus (R1, I11):**
  - Vienti valtuutetaan tietopyyntörivillä (`privacy_operations`, B:n
    GDPR-backend), ei pelkällä todisteella.
  - Siirto tilaan `collected` kuluttaa step-up-todisteen, jolla on oma
    tarkoitus `privacy_export`. Samalla tarkistetaan uudelleen admin-oikeus,
    organisaatio ja asiakas. Rivi kirjaa toimijan, istunnon ja vanhenemisen.
  - Osat 1…n valtuutetaan rivistä, ei pyynnön parametreista.
  - Tila `identity_verified` (menetelmäkoodi ja varmistaja) vaaditaan.
- **Neljän silmän periaate** (omistaja 14.12.): ei pakollinen 1.0:ssa.
  Arkkitehtuurissa varataan paikka myöhemmälle organisaatiokohtaiselle
  turvallisuuspolitiikalle (toinen hyväksyjä tilasiirtymälle
  `identity_verified`). Toisen hyväksyjän mekanismia ei toteuteta nyt.
- **Tarkastus (15 art.) ja siirrettävyys (20 art.):** sama palvelu,
  siirrettävyys suodatettuna profiilina. Sen soveltuvuus riippuu
  päätöksestä P3.
- **Keruugraafi (R5, I13):**
  - asiakas profiilin mukaan;
  - käynnit, myös perutut;
  - muistiinpanot ja niiden historia;
  - matkat ja reittiosuudet;
  - kulut ja kuitit, myös poistetuiksi merkityt;
  - liitteet kaikissa tiloissa, viitteinä;
  - palvelun nimi;
  - arkistoidut asiakkaat.

  Lisäksi kerrotaan tiivisteiden olemassaolo ja tarkoitus, mutta ei arvoja.
  Muiden käyttäjien id:t korvataan roolilla.
- **Kolmannet henkilöt (R2):**
  - Ylläpitäjän esikatselu ja kenttätason peittäminen ovat pakollisia.
  - Audit tallentaa vain kenttäviitteet ja määrät. Tiedostossa kerrotaan,
    että tietoja on peitetty.
  - Maininnat muiden asiakkaiden muistiinpanoissa jäävät dokumentoiduksi
    rajoitukseksi ja ylläpitäjän käsin tehtäväksi tarkistukseksi.
- **Purku:** vain nykyisillä fasadeilla. Virheluokat (R4):
  - Palvelu ei saatavilla: voidaan yrittää uudelleen.
  - Eheysvirhe (tag, AAD tai tiiviste): tila `blocked_integrity`,
    insidentti ja määräaikojen käsittely. Virheellisestä arvosta ei koskaan
    lähetetä mitään.
- **Osat (R3, I12):** kokonaan varmennetut ja kokorajoitetut osat ovat
  ensisijainen tapa (omistaja 14.12.). Osa puretaan ja tarkistetaan
  rajatussa muistissa ennen ensimmäistä tavua, ja lopussa on manifesti
  (määrät + SHA-256). Osat mitoitetaan tavu- ja arvomäärän mukaan
  API-rajoihin [VERIFY: API Gatewayn noin 29 s ja 10 MB, Lambdan 6 MB].
- **Muoto:** JSON, `schema_version`, `export_type`, `generated_at` ja
  osakohtainen snapshot-aika. Tiedostonimi muodostetaan vain id:istä.
  `no-store`, `nosniff`, ei palvelintiedostoa eikä sisältöä lokeihin.
- **DSQL:** osa luetaan yhdessä lukutransaktiossa, ei lukitusrakenteita.
- **Audit:** `privacy.export` ilman IP:tä tai IP-pseudonyymiä
  (dokumentti 22, luku 7).
- **Muut:**
  - nopeusrajoitus `privacy_export` kuuluu BUSINESS_PURPOSES-joukkoon (R6);
  - jos profiiliportti on suljettu, vientiin tulee osio "ei saatavilla";
  - käsittelyn rajoittaminen ei estä tarkastusta.
- **Invariantit:** I1–I13 (C:n katselmointi 14.12.).

## 11. PRIV-GDPR-04: hallittu poistaminen, suunnitelmaluonnos (14.12.2026)

Tila: luonnos, odottaa riippumatonta katselmointia ja omistajan päätöksiä.
Backend-toteutuksen tekee B (GDPR-backend). Tämä luku on luvun 4
(tavoitemalli) toteutuspolku nykyiseen skeemaan (`163c817` +
Kuittivarasto). Rinnakkaista poistomekanismia ei rakenneta: periaatteet
tulevat GDPR-BE-02:sta ("Poisto lukitsee kohteen…") ja palautuksen
uudelleenajo Security Layerin `recovery_ledger.py`- ja
`disaster_recovery.py`-moduuleista.

**Rajaus (omistajan korjaus 14.12.2026):** luku koskee vain *yksittäisen
rekisteröidyn* henkilötietojen hallittua poistamista kummassakin
asiakasmallissa. Kutsumanimimallia ja Nimimallia, PROFILE- ja
Alias-arkkitehtuuria, aiempia tuotepäätöksiä, ominaisuuksia tai
turvallisuuskontrolleja ei poisteta, pureta eikä heikennetä.

### 11.1 Pyyntö, henkilöllisyys ja valtuutus

- Sama pyyntöelinkaari kuin viennissä (`privacy_operations`,
  `request_type = erasure`):
  - received
  - identity_verified (menetelmäkoodi ja varmistaja)
  - scoped
  - previewed
  - approved
  - in_progress
  - completed (tai `blocked_integrity`, `failed_retryable` tai
    `rejected_with_reason`)
- Vain organisaation ylläpitäjä. Siirtymä `approved` kuluttaa
  step-up-todisteen omalla tarkoituksella `privacy_erasure`, joka ei ole
  sama kuin viennin. Samassa transaktiossa tarkistetaan uudelleen
  admin-oikeus, organisaatio ja asiakas. Vahvistukseksi kirjoitetaan
  asiakkaan kutsumanimi tai järjestelmän näyttämä vahvistuskoodi
  (luku 4).
- Jokainen erä valtuutetaan pyyntöriviltä, ei pyynnön parametreista
  (vrt. I11).
- Neljän silmän periaate: kuten viennissä, myöhempi organisaatiopolitiikka.

### 11.2 Edellytykset ja poikkeukset (17 artikla)

- Peruste (17(1)) kirjataan koodina: tarpeettomuus, vastustaminen,
  lainvastaisuus tai lakisääteinen velvoite. Arvion tekee
  rekisterinpitäjä.
- Poikkeukset (17(3)):
  - lakisääteinen velvoite, eli kirjanpitoaineisto (KPL 2:10, GDPR-BE-02);
  - oikeusvaatimukset (17(3)(e)). Rekisterinpitäjä kirjaa koodin, ja
    pyyntö hylätään perusteltuna tai sitä rajoitetaan.
- Järjestelmä ei päätä poikkeusta. Se tunnistaa aineiston, johon
  poikkeus voi soveltua (kulut, kuitit ja hinnat), ja esikatselu näyttää
  sen.

### 11.3 Tilat ja lakisääteisen aineiston suojaus

| Tila | Käyttö | Tulos |
| --- | --- | --- |
| `full` | ei säilytysvelvoitetta | kaikki asiakkaan rivit ja kuittiobjektit poistetaan fyysisesti |
| `retain_financial_records` | kirjanpitoaineistoa | asiakasrivi jää rajoitettuun tilaan (`legal_retention`, tarkistuspäivä). Kutsumanimen envelope ja hakutiiviste poistetaan, ja tilalle tulee järjestelmätunniste. Säilyvät: kulut ja kuitit (summa, päivä, luokka, kuitti, ostopaikka) ja toteutuneiden käyntien laskutuskentät. Poistetaan: muistiinpanot, niiden historia, kuvaukset, suunnitellut ja perutut käynnit, matkojen paikkatiedot sekä kuittien muistiinpanot (`notes`) [VERIFY OD-L-07] |

- Säilytettävää aineistoa ei poisteta. Ylläpitäjä ei voi lyhentää
  lakisääteistä aikaa (GDPR-BE-02). Säilytetty aineisto on edelleen
  henkilötietoa rajoitetussa tilassa, ei anonymisoitua.

### 11.4 Riippuvuusjärjestys nykyisessä skeemassa

Lapset poistetaan ennen vanhempia. Kaikki tehdään organisaatio- ja
asiakasrajattuna, ilman cascadea.

1. `expense_attachments` (kaikki tilat) → tila `deleting` ja `current_attachment_id = NULL` samassa transaktiossa kuin kulun käsittely. Objektit poistaa olemassa oleva sweep (Kuittivarasto, B4 ja L3).
2. `expenses` (asiakas suoraan tai käynnin kautta, myös `deleted_at`-rivit).
3. `visit_note_history` → `visit_notes`.
4. `visit_trip_legs` → `trips` (`client_id`).
5. `visits`.
6. Kutsumanimen envelope ja hakutiiviste sekä Nimimallin kentät → `clients`-rivi.

Muut asiat:

- PostgreSQL:n `ON DELETE RESTRICT` -viitteet ja DSQL:n FK:ttomuus: palvelu
  tarkistaa jokaisen vaiheen jälkeen, ettei viittaavia rivejä jää
  (read-back).
- Käyttäjät (`created_by_user_id`) eivät poistu asiakkaan poistossa.
- Palvelut (`services`) eivät ole asiakkaan henkilötietoa.

### 11.5 Yksittäisen asiakkaan tiedot kutsumanimimallissa ja Nimimallissa

- **Kutsumanimi:** envelope ja hakutiiviste poistetaan. Nimi vapautuu
  organisaatiossa vasta poiston valmistuttua. Arkistointi ei vapauta
  nimeä (PROFILE-ALIAS-02). Organisaation hakutiivisteavainta ei
  hävitetä, koska sitä käyttävät muutkin asiakkaat.
- **Nimimalli:** kentät poistetaan rivin mukana (`full`) tai NULLataan
  (`retain_financial_records`).

### 11.6 Poisto, anonymisointi ja arkistointi

- **Arkistointi** (`archived_at`) ei ole poisto, eikä rajoitus
  (`restricted_at`) ole poisto.
- **Fyysinen poisto:** rivi ja objekti.
- **Anonymisointi:** vain kun tulos ei ole enää yhdistettävissä henkilöön
  millään kohtuullisella keinolla, esimerkiksi kuukausittaiset koosteet
  ilman asiakaslinkkiä ja pienryhmärajalla. Pseudonymisointi tai
  järjestelmätunnisteen vaihto ei ole anonymisointia.

### 11.7 Salattu data ja avaimet

- Jokaisella arvolla on oma DEK rivissä. Rivin poisto hävittää wrapped
  DEK:n, jolloin tieto on kryptografisesti tuhottu tuotantokannasta.
- Varmuuskopioissa rivi ja wrapped DEK säilyvät, kunnes kopio vanhenee.
  KEK:iä **ei hävitetä** poiston keinona (`key_retirement.py`: avaimen
  tuhoaminen ei ole yleinen GDPR-poiston keino, ja se tuhoaisi muiden
  tietoja).
- Poisto ei vaadi KMS-kutsuja (ei purkua).

### 11.8 Varmuuskopiot ja palautusledger

- Ennen fyysistä poistoa kirjoitetaan `recovery_ledger`-tapahtuma
  `personal-data-deleted` (`resource_id`, `record_id`, `scope_id`; ei
  henkilötietoa). Ledger on tietokannasta riippumaton ja attestoitu.
- Palautuksessa `disaster_recovery.py` ajaa vaiheen `reapply-ledger`
  ennen liikenteen avaamista. Näin palautettu asiakas poistetaan
  uudelleen ennen kuin sitä voi käyttää.
- Ledgerin resurssikoodit tarvitaan asiakkaalle ja kuittiobjekteille.
  Objektien palautus (S3:n versiointi) estetään, tai orpojen sweep (L3)
  poistaa palautetut objektit, joille ei ole riviä.
- Tuotannon ledger-varasto ja attestoija ovat avoimia (C ja AWS).
  Ennen niitä tuotantopoisto on NO-GO.

### 11.9 Idempotenssi, OCC, epäselvä commit ja jatkaminen

- Asiakas lukitaan uusilta kirjoituksilta tilalla `erasing` nykyisen
  fence-mallin kautta: kirjoituspolut tarkistavat tilan. Rinnakkainen
  muokkaus saa konfliktin.
- Erät: deterministinen keyset ja enintään 500 riviä transaktiossa
  (GDPR-BE-02; DSQL:n raja on 3 000 riviä ja 10 MiB). Edistymiskursori
  päivitetään samassa transaktiossa kuin erä.
- 40001: erä yritetään uudelleen ja valtuutetaan uudelleen. Epäselvän
  commitin jälkeen kursori ja jäljellä olevat rivit luetaan ennen
  jatkoa, eikä erää ajeta sokeasti uudelleen.
- Poistolauseet ovat idempotentteja. Toistuva pyyntö samalle asiakkaalle
  palauttaa saman pyyntörivin.
- `completed` asetetaan vasta, kun read-back on osoittanut, ettei
  asiakkaan rivejä ole jäljellä.

### 11.10 Audit (minimaalinen)

- `privacy.erasure.previewed` ja `privacy.erasure.executed`, joissa ovat
  pyyntö-id, toimija, organisaatio, asiakas-id, tila, tauluittaiset
  määrät ja tulos. Ei sisältöä eikä IP:tä tai IP-pseudonyymiä
  (dokumentti 22, luku 7).

### 11.11 Organisaatioraja ja ylläpitoroolin vaikutusalue

- Jokainen poistolause rajataan ehdoilla `organization_id = pyyntörivin
  organisaatio` ja pyyntörivin `client_id`, myös DSQL:ssä ilman FK:ita.
  Testi: toisen organisaation samannumeroinen asiakas ei muutu.
- Poiston ajaa erillinen vähäoikeuksinen tietokantarooli
  `privacy_erasure` (luku 4.2; GDPR-BE-02):
  - DELETE ja UPDATE vain tarvittaviin tauluihin;
  - ei yleistä SELECTiä, ei DDL:ää;
  - lyhytikäiset IAM-tunnisteet;
  - ajo vain pyyntörivin kautta, katkaisin (kill switch).

  Rooli ja IAM-mappaus ovat AWS- ja tietokantaoikeusmuutoksia: omistaja ja
  C päättävät. Kuittiobjektien poisto käyttää Kuittivaraston
  ylläpitopolkua (B4 c).

### 11.12 Kustannus ja ajo

- Ei uutta ajastinta 1.0:ssa. Ylläpitäjän käynnistämä ajo käsittelee
  rajatun määrän eriä kerrallaan (esimerkiksi alle 20 s, API-rajojen
  sisällä) ja palauttaa edistymisen. Ylläpitäjä jatkaa, kunnes valmis.
- Ei KMS-kutsuja. DSQL-kulutus on pieni (poistot). GDPR-BE-02:n päivittäinen
  ajastus on erillinen säilytysajon päätös (AWS, omistaja).

### 11.13 Raporttien eheys

- Raportit lasketaan nykyisistä riveistä. `full`-poisto pienentää
  menneitä käyntiraportteja.
- `retain_financial_records` säilyttää taloudelliset rivit.
- Ladatut raportit ovat käyttäjän laitteella, ja seloste kertoo tämän.

### 11.14 Turvallisuusinvariantit (luonnos)

- E1: valtuutus pyyntöriviltä, oma step-up-tarkoitus, tuore tarkistus
  ennen jokaista erää.
- E2: organisaatio- ja asiakasrajaus jokaisessa lauseessa.
- E3: lakisääteistä aineistoa ei poisteta `retain`-tilassa.
- E4: ledger-tapahtuma ennen fyysistä poistoa.
- E5: ei KEK:n hävitystä.
- E6: ei osittaista `completed`-tilaa (read-back).
- E7: idempotentti jatkaminen kursorista.
- E8: ei sisältöä lokeissa.
- E9: kirjoitukset estetty `erasing`-tilassa.
- E10: vähäoikeuksinen poistorooli.

### 11.15 Testit (luonnos)

- väärä organisaatio ja väärä asiakas;
- worker; puuttuva tai vanhentunut step-up;
- vahvistuksen väärä kutsumanimi;
- `retain`-tila säilyttää täsmälleen säilytettävät;
- `full`-tila: ei rivejä eikä objekteja jäljellä;
- keskeytys jokaisen erän jälkeen ja jatkaminen;
- 40001 ja epäselvä commit;
- rinnakkainen kirjoitus `erasing`-tilassa;
- toistuva pyyntö;
- ledger-tapahtuma syntyy ennen poistoa;
- palautussimulaatio ajaa poiston uudelleen;
- kutsumanimi vapautuu vasta valmistuttua;
- ei KMS-kutsuja;
- ei sisältöä lokeissa;
- DSQL-muoto ilman FK:ita;
- toisen organisaation samannumeroinen rivi ei muutu.

### 11.16 Riippumaton katselmointi (C, 14.12.2026) ja korjaukset

Tulos: GO suunnittelupohjaksi. Toteutus on NO-GO, kunnes alla olevat
korjaukset F1–F7 ovat voimassa. Tuotantopoisto on edelleen NO-GO
(ledger-varasto ja attestointi puuttuvat). Tämä luku ohittaa ristiriidassa
olevat kohdat luvuissa 11.3–11.12.

- **F1, ledger (11.8):**
  - Ledger kirjoitetaan ennen poistoa (write-ahead).
  - Ledger-varasto ei saa olla tietokannassa, jonka palautus korvaa.
  - Tapahtuma nimeää jokaisen poistettavan resurssin, myös liitteiden
    id:t ja storage keyt (satunnaisia, ei henkilötietoa).
  - `completed` asetetaan vasta, kun ledger-kirjoitus on vahvistettu.
  - Kehityksessä paikallinen ledger kelpaa.
- **F2, ostopaikka ja notes ovat yksi envelope** (`EXPENSE_RECEIPT_DETAILS`).
  Vaihtoehdot `retain`-tilassa:
  - (i) uudelleensinetöinti ilman notesia: 1 GDK kuittia kohden, vain
    SEC-V1-05:n jälkeen;
  - (ii) koko details-arvo poistetaan, ja summa, päivä, luokka,
    kululuokka ja tiedosto säilyvät;
  - (iii) notes säilyy, mikä vaatii oikeudellisen perusteen.

  **A:n suositus: (ii).** Kuittikuvassa on ostopaikka, kun tositteena
  tarvitaan kuva, eikä KMS-kutsuja tarvita. Omistajan päätös: P17.
  Tänään portti on kiinni, eikä säilytettävillä kuiteilla ole
  details-arvoa.
- **F3, kuittikuvan säilytys:** säilytetään vain, jos kuitti on yrityksen
  kirjanpitotosite (KPL, tositteet 6 vuotta; RECEIPT-01:n avoin kysymys
  2). Päätös tehdään kuitti kerrallaan 17(3)(b)-koodilla.
  - Säilytetyt rivit ja tiedostot ovat rajoitettuja: ei tavallisissa
    listoissa, pääsy vain ylläpitäjällä tai kirjanpidolla, auditoitu.
  - Säilytyksen päättymispäivä tallennetaan, ja kuitti poistetaan
    kokonaan, kun päivä on ohi.
  - Kuva voi sisältää asiakkaan nimen tai terveystietoa (apteekki), joten
    se on korkean riskin henkilötietoa eikä "pelkkää taloustietoa".
- **F4, skeemasääntö:** PostgreSQL:ssä `expenses.visit_id → visits` on
  RESTRICT. Säilytettävien kulujen osalta asetetaan `visit_id = NULL` ja
  `client_id` = rajoitettu asiakas samassa lauseessa (single-source
  CHECK) ennen kuin käynnit poistetaan. Lisäksi read-back molemmilla
  moottoreilla. DSQL:ssä ilman tätä viittaus jäisi roikkumaan.
- **F5, erasing-fence:**
  - Fence on tila asiakasrivillä.
  - Jokainen kirjoituspolku, joka koskee asiakkaaseen liittyviä rivejä
    (clients, visits, notes, history, trips, legs, expenses,
    expense_attachments ja alias), lukee tilan `FOR UPDATE` -lukolla
    (DSQL: osallistuu OCC:hen) tai kasvattaa asiakkaan versiota, ja se
    hylätään erasing-tilassa.
  - Kuitin latauksen molemmat transaktiot tarkistavat tilan. Jos objekti
    kirjoitetaan valmistumisen jälkeen, L3-orposiivous (24 h) poistaa
    sen; tämä dokumentoidaan.
  - Tripwire-testi kuten `test_profile_gate`: jokainen kirjoittava
    repository tai palvelu kutsuu fence-tarkistusta.
  - Huomio: `receipts.py` lukee nykyään asiakkaan ilman `FOR UPDATE`
    -lukkoa.
- **F6, `privacy_erasure`-rooli minimissään:**
  - sarakekohtainen SELECT vain WHERE-ehtojen sarakkeisiin (id:t,
    organisaatio, asiakas, käynti, kulu, tilat);
  - DELETE listatuille tauluille;
  - UPDATE vain nimetyille sarakkeille (asiakkaan fence ja tila,
    alias-envelope ja digest; kulun `visit_id`, `client_id` ja details;
    liitteen tila ja envelope; `current_attachment_id`);
  - INSERT vain ledger-outboxiin;
  - omille `privacy_operations`-riveille SELECT ja UPDATE;
  - ei mitään käyttäjä-, tunnistautumis- tai istuntotauluihin; ei
    TRUNCATEa, ei DDL:ää, ei omistajuutta;
  - kill switch: rooli on oletuksena pois päältä ja otetaan käyttöön
    ajokohtaisesti.

  DSQL:n sarakekohtaiset grantit ovat [VERIFY, cloud-probe]. Jos niitä ei
  ole, laajempi grant on jäännösriski, jonka omistaja hyväksyy.
- **F7, palautusriski:**
  1. Crypto-shred on täydellinen vasta, kun wrapped DEK on kadonnut
     jokaisesta kopiosta. Varmuuskopiot (PITR-ikkuna) sisältävät rivit ja
     wrapped DEKit, joten niiden kanssa palautettu objekti on
     purettavissa, kunnes kopiot vanhenevat. Kontrolli tässä ikkunassa on
     ledgerin reapply.
  2. Välittömästi elävässä kannassa: poistossa liiterivit merkitään
     `deleting`-tilaan **ja niiden envelope-sarakkeet NULLataan** (v028:n
     CHECK sallii tämän) ennen sweepiä. Näin objektit ovat heti
     purkukelvottomia.
  3. S3 (myöhemmin): ei versiointia, tai kaikki versiot poistetaan, tai
     noncurrent-version expiry on lyhyempi kuin poiston SLA. Object Lockia
     ei koskaan käytetä tällä prefixillä.
  4. L3-orposiivous on varaverkko vasta sen jälkeen, kun reapply on
     poistanut palautetut rivit.
- **Järjestystarkennus:**
  - `expenses.current_attachment_id = NULL` ennen liiterivien muutosta
    (`fk_expenses_current_attachment` RESTRICT);
  - read-back laskee `deleting`-rivit poistetuiksi vain, jos niiden
    envelope on NULL.

Päivitetyt invariantit:

- E4 (ledger ennen poistoa, varasto erillään palautettavasta kannasta);
- E11 (envelope NULLataan heti);
- E12 (fence `FOR UPDATE` -lukolla kaikissa kirjoituspoluissa,
  tripwire-testillä);
- E13 (säilytettävät kulut irrotetaan käynneistä ennen käyntien poistoa).

### 11.17 Omistajan lisäkohdat loppukatselmointiin (14.12.2026): A:n korjausehdotukset

Kohdat ovat osa nykyistä PRIV-GDPR-04-katselmointia. C tarkistaa ne
riippumattomasti (luku 11.18). Tämä luku ohittaa ristiriitaiset kohdat
luvuissa 11.1–11.16.

**K1. Kryptografinen hävitys ei todistu aktiivisesta kannasta.**

- Rivin ja wrapped DEK:n poisto aktiivisesta kannasta tekee arvosta
  purkukelvottoman vain siellä.
- Varmuuskopioissa (PITR ja snapshotit) on sekä rivi, wrapped DEK että
  kuittiobjektin ciphertext. KEK on edelleen olemassa KMS:ssä, eikä sitä
  hävitetä (luku 11.7). Kopio on siis purettavissa, kunnes kopio vanhenee.
- Plaintext-DEKiä ei tallenneta mihinkään, mikä ei muuta tätä.
- Väite ja todiste:
  - poistotodistukseen kirjataan "poistettu aktiivisesta tietokannasta ja
    tallennuksesta pvm" sekä "varmuuskopiot vanhenevat viimeistään pvm"
    (`backup_horizon`, joka lasketaan varmuuskopioiden säilytysajasta,
    GDPR-BE-02);
  - sana "kryptografisesti hävitetty" sallitaan vasta horisontin jälkeen;
  - ikkunan aikana kontrolli on ledgerin reapply (K4).
- Seloste kertoo tämän (03B).

**K2. Vaarantunut poistorooli ei saa ohittaa pyyntöriviä tai
organisaatiorajaa.**

- DSQL:ssä ei voi pakottaa tietokantatasolla pyyntörivin tarkistusta
  jokaiseen lauseeseen: triggerit, RLS ja PL/pgSQL-funktiot eivät ole
  käytettävissä [VERIFY]. Pelkkä sovelluksen `WHERE EXISTS (…)` -ehto
  suojaa virheiltä, mutta ei vaarantuneelta roolilta.
- Kontrollit:
  - (a) **Ei pysyviä tunnuksia:** rooli on `NOLOGIN` tai IAM-mappaus
    puuttuu oletuksena, ja se otetaan käyttöön vain hyväksytyn ajon ajaksi
    ja lyhyellä TTL:llä (kill switch).
  - (b) **Poistorooli ei kirjoita ledgeriin:** poistovelvoite (K4)
    kirjataan hyväksyntätransaktiossa ylläpitäjän polulta. Vaarantunut
    poistorooli ei siksi voi "laillistaa" luvatonta poistoa, ja palautus +
    reapply palauttaa ledgeröimättä poistetut rivit. Korjaa F6:n
    "INSERT ledger-outboxiin": ei poistoroolille.
  - (c) **Ei sisällön lukuoikeutta** (F6: sarakekohtainen SELECT
    tunnisteisiin), joten vaarantunut rooli ei voi viedä sisältöä.
  - (d) **Täsmäytys ajon jälkeen:** organisaatiokohtaiset rivimäärät
    ennen ja jälkeen verrataan ledgeröityyn laajuuteen. Poikkeama →
    insidentti, rooli pois päältä ja palautusarvio.
  - (e) PostgreSQL:ssä SECURITY DEFINER -funktio pyyntörivin
    tarkistuksella olisi mahdollinen, mutta sitä ei käytetä, koska
    moottorien kontrollimallit halutaan pitää yhtenäisinä. Jäännösriski
    kirjataan.
- Jäännösriski omistajan hyväksyttäväksi: käyttöönottoikkunan aikana
  vaarantunut rooli voi poistaa rivejä grantiensa rajoissa. Havaitseminen
  (d) ja palautus (b) rajaavat vaikutuksen (P19).

**K3. Audit-tapahtumat** (kiinteät koodit, ei sisältöä, IP:tä eikä
IP-pseudonyymiä):

- `privacy.erasure.previewed`
- `.approved` (tila ja poikkeuskoodi)
- `.started`
- `.interrupted` (syykoodi: aikaraja, konflikti tai palvelu ei
  saatavilla)
- `.resumed`
- `.failed` (luokka: retryable tai integrity)
- `.retention_exception_applied` (kuittien ja rivien määrät sekä
  17(3)-koodi, ei sisältöä)
- `.completed` (valmistumistyyppi `full_active` tai
  `retained_restricted` sekä `backup_horizon`)

Kentät: pyyntö-id, toimija, organisaatio, asiakas-id, määrät tauluittain,
tulos ja `correlation_id`.

**K4. Ledgerissä erotetaan velvoite ja valmistuminen.**

- Uudet tapahtumatyypit (Security Layer -muutos, C omistaa;
  `recovery_ledger.py`):
  - `personal-data-erasure-required`: kirjoitetaan hyväksyntähetkellä
    ennen ensimmäistä poistoa. Sisältö: resurssit, liitteiden id:t ja
    storage keyt, scope. Reapply käyttää näitä riippumatta siitä, onko
    poisto valmistunut.
  - `personal-data-erasure-completed`: kirjoitetaan read-backin jälkeen.
    Sisältö: valmistumistyyppi ja `backup_horizon`.
- Nykyinen `personal-data-deleted` säilyy taaksepäin yhteensopivana.
  Joko se toimii velvoitteena tai siitä muodostetaan alias; C päättää.

**K5. Erilliset valmistumiskriteerit.**

| Kriteeri | `full` | `retain_financial_records` |
| --- | --- | --- |
| Asiakkaan rivit | ei yhtään riviä asiakkaasta missään taulussa (organisaatio- ja asiakasrajattu read-back) | asiakasrivi `restricted_at`, `legal_retention` ja säilytyksen päättymispäivä; ei kutsumanimeä eikä digestiä |
| Käynnit, muistiinpanot, historia, matkat | 0 | toteutuneet käynnit vain laskutuskentin; muut 0 |
| Kulut ja kuitit | 0 riviä; liitteiden envelope NULL ja objekti poistettu (tallennuksen tarkistus) | vain P17/P18:n mukaan säilytettävät; details NULL; ei tavallisissa listoissa (testikysely) |
| Ledger | `required` + `completed` (`full_active`) | `required` + `completed` (`retained_restricted`); lopullinen poisto on uusi velvoite säilytyksen päättyessä |
| Audit | `completed` | `retention_exception_applied` + `completed` |
| Todistus | `backup_horizon` | `backup_horizon` + säilytyksen päättymispäivä |

**K6. Keskeneräisen poiston jatkaminen.**

- Tila on vain palvelimella pyyntörivillä: `in_progress`, kursori, erän
  numero ja vuokra eli `lease_owner` + `lease_expires_at` (esim. 60 s).
- Selaimen sulkeminen tai uloskirjautuminen ei muuta mitään.
- Asiakkaan ja pyynnön näkymä näyttää "Poisto kesken – jatka" ja
  määräajan.
- Jatkaminen:
  - kuka tahansa saman organisaation ylläpitäjä voi jatkaa voimassa
    olevalla istunnolla;
  - laajuus on pyyntörivillä, eikä sitä voi muuttaa;
  - uutta step-up-todistetta ei vaadita, jos jatkaja on hyväksyjä ja
    tila on jo `approved` tai `in_progress`; muuten vaaditaan tuore
    `privacy_erasure`-step-up [päätös P20].
- Lambdan keskeytys (aikaraja):
  - jokainen erä on oma transaktionsa, ja kursori commitoidaan erän
    mukana;
  - vuokra otetaan ehdollisella UPDATE-lauseella (OCC), joten
    rinnakkaisia ajoja ei synny;
  - vanhentunut vuokra vapautuu, ja seuraava kutsu jatkaa kursorista;
  - epäselvän commitin jälkeen kursori ja jäljellä olevat rivit luetaan
    ennen jatkoa.
- Toistuvat epäonnistumiset (esim. 5) → `failed_retryable` ja ylläpitäjän
  toimenpide. Kirjoituslukitus (`erasing`) pysyy päällä, kunnes poisto on
  valmis tai hylätty.

### 11.18 C:n riippumaton tarkistus luvusta 11.17 (14.12.2026)

Tulos: GO, kun alla olevat N1–N6 on huomioitu. Tuotannon NO-GO pysyy.
Luku ohittaa ristiriitaiset kohdat luvussa 11.17.

Tosiasiat `recovery_ledger.py`:stä:

- tapahtuma on kiinteän levyinen (`>QBQQQQ16sq`);
- yksi tietue on yksi tapahtuma;
- koodit ovat osa tiivisteitä, eikä niitä koskaan muuteta tai käytetä
  uudelleen;
- organisaatiota, pyyntö-id:tä tai merkkijonokenttiä ei ole;
- palautus käsittelee nyt vain koodin 1.

- **N1, tapahtumamalli (korvaa K4:n resurssilistan):**
  - Uusi koodi **4** `erasure-required`, jossa `resource_id =
    RESOURCE_CLIENT`, `record_id = client_id`, `scope_id` =
    deployment-scope ja `user_id` = hyväksyjä.
  - Uusi koodi **5** `erasure-completed`, samat kentät read-backin
    jälkeen.
  - Koodit lisätään perään. Layout ja vanhat koodit pysyvät ennallaan,
    joten vanhat ketjut varmentuvat edelleen.
  - Reapply ajaa koodin 4 kohdalla saman organisaatio- ja asiakasrajatun
    poistograafin uudelleen palautettuun kantaan ja NULLaa
    liite-envelopet. Rivittömät palautetut objektit poistaa
    L3-orposiivous. Storage keyta ei tarvita ledgerissä.
  - Koodit 1 ja 4 ovat velvoitteita, koodi 5 on näyttöä: jokaisella
    koodilla 4 on oltava koodi 5 tai avoin operaatio.
  - **Jäännösriski (hyväksytään ja dokumentoidaan):** kuitti, joka on
    siirretty toiselle asiakkaalle palautuspisteen jälkeen mutta ennen
    poistoa, poistuu graafin uudelleenajossa (ylipoisto
    palautusikkunassa).
- **N2, ledgerin kirjoittaja:**
  - Hyväksyntätransaktio kirjoittaa outbox-rivin.
  - Erillinen ledger-kirjoittaja lisää koodin 4. Sillä on oma tunnus ja
    append-only-varasto, eikä se ole sovellusrooli eikä poistorooli.
  - `privacy_operations` kirjaa vahvistetun järjestysnumeron, ja
    poistoajo voi alkaa vasta, kun numero on olemassa.
- **N3, uusi riski käänteiseen suuntaan:** vaarantunut ledger-kirjoittaja
  voi lisätä väärennetyn koodin 4. Attestaatio todistaa ketjun pään mutta
  ei tapahtuman oikeutusta, ja hyväksyntärivi on palautettavassa kannassa.
  Kontrollit:
  - ledger-kirjoittajan tunnus on tiukemmin hallittu kuin sovelluksen
    (vain operaattori tai työkalu, lyhytikäinen);
  - koodin 4 reapply tuottaa listan (asiakas-id:t ja määrät), jonka
    operaattori vahvistaa ennen suoritusta;
  - halutessaan omistaja voi lisäksi vaatia, että attestoija attestoi
    jokaisen koodin 4 pyyntöviitteineen kanavan ulkopuolella.

  Jäännösriski kirjataan.
- **K1:n lisäys:** objektivaraston versiot ja laitteille jo toimitetut
  viennit ovat horisonttilauseen ulkopuolella. DSQL:n varmuuskopioiden ja
  PITR:n säilytysaika on [VERIFY].
- **K3:n lisäys:** tapahtumat `ledger_required_appended` (järjestysnumero)
  ja `reconciliation_mismatch`.
- **K5:n lisäys:** "objektit poistettu" tarkistetaan tallennuksesta
  (objektin puuttuminen), ei pelkistä riveistä. `retain` vaatii
  päättymispäivän ja P18-päätöksen kuitti kerrallaan.
- **N4:** step-up vaaditaan **jokaisessa** jatkamisessa. Tämä
  yksinkertaistaa P20:n: aina.
- **N5:** peruutus ei ole mahdollinen ensimmäisen poistoerän jälkeen,
  koska osittaista poistoa ei voi perua. Viiden epäonnistumisen jälkeen
  `failed_retryable`, ja fence pysyy päällä. Jäljellä ovat vain
  jatkaminen tai operaattorin eskalaatio.
- **N6:** `lease_owner` = istunnon id + käyttäjä-id. Vanhentunut vuokra
  otetaan haltuun vain samalla ehdollisella UPDATE-lauseella.

`recovery_ledger.py`:n ja `disaster_recovery.py`:n muutokset (koodit 4/5,
reapply-graafi ja operaattorin vahvistus) ovat C:n Security Layer
-aluetta. Ne odottavat omistajan lupaa GDPR-BE-02:n jälkeen ja
RECEIPT-06/07:n jälkeen.
