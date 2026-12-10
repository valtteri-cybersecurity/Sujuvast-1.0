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
