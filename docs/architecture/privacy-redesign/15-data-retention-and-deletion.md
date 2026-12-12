# 15 – Tietojen säilytys ja poistaminen

> **Päivitetty, revisio 2 (10.12.2026):** nykyinen henkilöasiakasrakenne
> säilyy Nimimallina ja Alias-malli rakennetaan rinnalle. Muutokset:
> `20-revision-2-profile-architecture.md`. Ristiriidassa dokumentti 20 on
> voimassa.

Laadittu 10.12.2026. Yhtenäinen elinkaarimalli kaikille tietoryhmille
(dokumentti 14). Säilytysaikoja ei lukita tässä: ne ovat avoimia
päätöksiä (OD-L-04), ja tässä kuvataan niiden määräytymisperiaatteet ja
tekninen toimeenpano.

## 1. Käsitteet

| Tila | Merkitys | Toteutus | Onko poisto? |
| --- | --- | --- | --- |
| Aktiivinen käyttö | Tieto on päivittäisessä käytössä | – | – |
| Arkistointi | Tieto on piilotettu valikoista mutta mukana historiassa ja raporteissa. Käyttäjän oma järjestelytoimi. | `archived_at` | **Ei** |
| Käsittelyn rajoittaminen | Tieto säilytetään, mutta sitä ei käytetä eikä näytetä tavallisessa käytössä. Rekisteröidyn pyyntö tai säilytysvelvoite. | `clients.restricted_at`; organisaatiolla `legal_hold` | **Ei** |
| Lopullinen poisto | Rivit ja tiedostot poistetaan tietokannasta ja tallennuksesta | DELETE erillisellä roolilla, objektien kaikkien versioiden poisto | Kyllä, varmuuskopioita lukuun ottamatta |
| Anonymisointi | Tietoa ei voi enää yhdistää henkilöön millään kohtuullisesti käytettävissä olevalla keinolla | Vain koosteet, joissa ei ole asiakas- tai käyntitason rivejä | Ei sovelleta riveihin |
| Säilytyspoikkeus | Tieto säilytetään poistopyynnöstä huolimatta lakisääteisen velvoitteen vuoksi, rajoitettuna | Poistotila `retain_financial_records`, rajoitus `legal_retention` | Ei; poisto siirtyy |
| Varmuuskopioiden vanheneminen | Poistettu tieto on vielä varmistuksissa, kunnes ne vanhenevat | Kiinteä säilytysaika | Poisto valmistuu tässä |

Säännöt:

- `archived_at` tai mikään muu merkintä ei ole henkilötietojen poisto,
  eikä sitä raportoida sellaisena.
- Rivitason anonymisointia ei väitetä. Asiakkaan irrottaminen käynnistä
  jättää ajankohdan, palvelun ja reitin, joista henkilö voi olla
  pääteltävissä. Tila `retain_financial_records` on siksi säilytys, ei
  anonymisointi.
- Todellinen anonymisointi on mahdollinen vain koosteille (esimerkiksi
  kuukauden kokonaistunnit ilman asiakasjakoa). Versio 1.0 ei tallenna
  koosteita erikseen.

## 2. Tietoryhmien elinkaari

"Aika" on avoin, ellei toisin sanota. "Toimeenpano" kertoo, mikä
mekanismi poistaa.

| Tietoryhmä | Aktiivinen | Arkistointi | Rajoitus | Lopullinen poisto | Säilytyksen määräytyminen | Toimeenpano |
| --- | --- | --- | --- | --- | --- | --- |
| Asiakkaat ja aliakset | Asiakkuuden ajan | `archived_at` | `restricted_at` | Poistopyyntö tai säilytysaika | Pisin asiakkaaseen liittyvän aineiston säilytystarve | `erase_client`, säilytysajo |
| Asiakashinnat | Asiakkuuden ajan | – | Asiakkaan mukana | Asiakkaan mukana | Sama | Sama |
| Käynnit | Tilikausi ja sen käsittely | – | Asiakkaan mukana | Asiakkaan mukana tai säilytysaika | Kirjanpidon ja verotuksen tarve | Säilytysajo (`operational_retention_months`) |
| Muistiinpanot | Työn tekemisen ajan | – | Asiakkaan mukana | Käynnin mukana; käyttäjä voi tyhjentää sisällön | Lyhyin perusteltu aika | Käynnin poisto |
| Muistiinpanohistoria | – | – | Asiakkaan mukana | Säilytysaika tai käynnin mukana | Oikaisun jäljitettävyyden tarve (OD-A-05) | Säilytysajo (`note_history_retention_months`) |
| Toteutuneet matkat | Tilikausi ja sen käsittely | – | Asiakkaan mukana (käynnin matkat) | Käynnin mukana tai säilytysaika | Verotuksen selvityksen tarve (OD-L-05) | Säilytysajo |
| Mittaukset, liitetyt | Kuten matka | – | – | Matkan ja reittipohjan mukana | Sama kuin matkalla | Säilytysajo |
| Mittaukset, irralliset tai hylätyt | Kunnes liitetään | – | – | Määräajan jälkeen | Tekninen tarve: aika, jonka kuluessa käyttäjä ehtii liittää mittauksen | Siivousajo (luku 3) |
| Reittipohjat | Käytön ajan | `archived_at` | Asiakkaan mukana | Asiakkaan mukana; omat reitit käyttäjän poistamina tai organisaation mukana | Käyttötarve | `erase_client`, organisaation poisto |
| Paikat | Käytön ajan | `archived_at` | – | Kun mikään reitti tai matka ei viittaa; organisaation mukana | Käyttötarve | Organisaation poisto; asiakkaaseen linkitetyt `erase_client` |
| Kulut | Tilikausi ja sen käsittely | – | – | Säilytysaika | Kirjanpitoaineiston säilytysaika | Säilytysajo |
| Kuitit (metatiedot ja tiedosto) | Kuten kulu | – | – | Käyttäjän poistamana (jos ei säilytysestettä) tai säilytysaika | Tositteen säilytysaika | Kuitin poisto (luku 5), säilytysajo |
| Raportit | Ei tallenneta | – | – | – | Lasketaan pyydettäessä | – |
| Vientitiedostot | Ei tallenneta palvelimelle | – | – | Käyttäjän laitteessa käyttäjän vastuulla | – | – |
| Organisaation vientipaketti (päättäminen) | Toimitukseen asti | – | – | Määräpäivänä | Toimituksen tarve | Operaattorin työkalu |
| Käyttäjätilit | Tilin ajan | `is_active = false` | – | Avoin (OD-A-10) | Tilin tarve; viite-eheys | Security-kerros |
| Jäsenyydet | Jäsenyyden ajan | `is_active` | – | Organisaation mukana | – | Organisaation poisto |
| Tunnistautumisen tiedot ja turvallisuustapahtumat | Security-arkkitehtuurin mukaan | – | – | Security-arkkitehtuurin mukaan | Ei tämän suunnitelman päätettävissä | Security-kerros |
| Tietosuojatapahtumat ja poistokirjanpito | – | – | – | Säilytysajan jälkeen | Osoitusvelvollisuus. Vähintään varmuuskopioiden säilytysaikaa pidempi, jotta uudelleenajo toimii. | Erillinen sääntö |
| Lokit | Lyhyt aika | – | – | Lokipalvelun säilytysaika | Vianetsinnän ja loukkausten selvittämisen tarve | Infrastruktuurin sääntö |
| Varmuuskopiot | – | – | – | Säilytysajan jälkeen | Palautustarve. Lyhyin riittävä. | Infrastruktuurin sääntö |
| Keskeneräinen mittaus laitteessa | Mittauksen ajan | – | – | Kun lähetetty tai hylätty; viimeistään määräajan jälkeen sovelluksen käynnistyessä | Tekninen tarve | Sovellus |

## 3. Ajastetut poistot ja siivous

Kaikki ajot ovat lyhyitä, toistettavia funktioita, jotka ajastus
käynnistää (17 luku 7). Jatkuvasti käynnissä olevaa palvelinta ei
tarvita. Jokainen ajo käsittelee rajatun erän ja jatkaa seuraavalla
käynnistyksellä.

| Ajo | Mitä tekee | Ehto | Rooli | Tapahtuma |
| --- | --- | --- | --- | --- |
| Säilytysajo | Poistaa käynnit, matkat, kulut ja kuitit, jotka ovat organisaation säilytysaikaa vanhempia | `operational_retention_months IS NOT NULL` eikä organisaatiolla ole `legal_hold`-merkintää | `privacy_erasure` | `retention_purge` rivimäärineen |
| Historian säilytysajo | Poistaa muistiinpanohistorian rivit, jotka ovat rajaa vanhempia | `note_history_retention_months IS NOT NULL` | `privacy_erasure` | `retention_purge` |
| Irrallisten mittausten siivous | Poistaa mittaukset, joihin mikään matka tai reittipohja ei viittaa ja jotka ovat määräaikaa vanhempia, sekä hylätyt mittaukset | Aina | `scheduled_maintenance` | Ei (tekninen siivous) |
| Kesken jääneiden kuittien siivous | Poistaa rivit tilassa `pending_upload`, joiden latausosoite on vanhentunut, ja niiden mahdolliset objektit. Vie loppuun poistot, joissa `delete_requested_at` on asetettu. | Aina | `scheduled_maintenance` | `receipt_deleted` jälkimmäisestä |
| Orpojen objektien täsmäytys | Vertaa tallennuksen avaimia kuittiriveihin ja poistaa objektit, joilla ei ole riviä | Aina, harvoin | `scheduled_maintenance` | Lukumäärä lokiin |
| Automaattinen kuittaus | Ei poista mitään (03 luku 8.1) | Asetus päällä | `scheduled_maintenance` | – |

Irrallisten mittausten määräaika on tekninen parametri, ei
henkilötietojen säilytysaika oikeudellisessa mielessä. Ehdotus: 30
päivää. Se voidaan muuttaa ilman tietomallin muutosta.

Säilytysajo ei poista:

- rajoitettujen asiakkaiden rivejä (rajoitus `legal_retention` tai
  `dispute`);
- rivejä, kun säilytysaikaa ei ole asetettu;
- asiakasrivejä, joilla on yhä säilytettäviä käyntejä.

Säilytysaika lasketaan käynnin toteutumispäivästä, matkan päivästä,
kulun päivästä ja kuitin päiväyksestä (tai luontipäivästä, jos päiväys
puuttuu). Laskentaperuste (esimerkiksi tilikauden päättyminen) on osa
päätöstä OD-L-04, ja asetuksen yksikkö tarkennetaan sen mukaan.

## 4. Poistojen toteutus

### 4.1 Periaatteet

- Sovellusrooli ei voi poistaa asiakkaita, käyntejä, kuluja eikä
  historiaa. Poistot tekee erillinen rooli (05 luku 9.2).
- Poistot tehdään erissä, enintään 3 000 riviä transaktiossa, jotta sama
  koodi toimii Aurora DSQL:ssä.
- Jokainen poisto on toistettava: keskeytynyt poisto jatkuu samasta
  kohdasta, ja valmiin poiston toisto ei tee mitään.
- Poisto kirjataan poistokirjanpitoon ennen ensimmäistä tuhoavaa
  toimenpidettä (luku 7).
- Tiedostot poistetaan ennen niiden metatietoja, jotta orpoja objekteja
  ei jää.

### 4.2 Poistojärjestys

Viiteavaimet ovat RESTRICT-tyyppisiä, joten järjestys on lapsista
vanhempiin:

1. `receipts` (objektit ensin, sitten rivit)
2. `expenses`
3. `visit_note_history`
4. `visit_notes`
5. `driven_trip_stops`
6. `driven_trips`
7. `visits`
8. `route_template_stops`
9. `clients.default_route_template_id` tyhjennetään
10. `route_templates`
11. `distance_measurements` (ne, joihin ei enää viitata)
12. `places`
13. `client_services`
14. `clients`
15. Organisaation poistossa lisäksi: `services`, `organization_settings`,
    `organization_memberships`, `organizations`, ja käyttäjät, joilla ei
    ole muita jäsenyyksiä (OD-A-10)

Asiakkaan poistossa vaiheet rajataan asiakkaan tunnisteella (16 luku 4).
Reittipohjat ja matkat, joissa asiakas on vain pysähdyksenä toisen
asiakkaan tai oman reitin osana, käsitellään dokumentin 16 luvun 4
säännöillä.

Muistiinpanohistorian trigger (`trg_visit_notes_history`, v013) on
määritelty `BEFORE UPDATE` -tapahtumalle, joten rivien poisto ei luo
uusia historiarivejä. Vaihe BE-7 lisää tästä regressiotestin.

## 5. Kuittitiedostojen elinkaari

```mermaid
stateDiagram-v2
    [*] --> pending_upload: varaus
    pending_upload --> stored: lataus vahvistettu
    pending_upload --> [*]: osoite vanheni, siivous
    stored --> delete_requested: poisto aloitettu
    delete_requested --> [*]: objektin versiot ja rivi poistettu
```

| Asia | Sääntö |
| --- | --- |
| Avain | `receipts/<organisaatio>/<uuid>`. Ei tiedostonimeä, aliasta eikä käyttäjän tunnistetta. |
| Versiointi | Jos säiliössä on versiointi, tavallinen poisto luo vain poistomerkinnän ja vanha versio säilyy. Siksi poisto luettelee ja poistaa kaikki versiot ja poistomerkinnät. Elinkaarisääntö poistaa lisäksi ei-nykyiset versiot ja vanhentuneet poistomerkinnät lyhyen ajan kuluttua. |
| Suositus | Kuittisäiliössä ei käytetä versiointia, ellei varmuuskopiointi sitä vaadi. Päätös vaiheessa INF-1. Kummassakin tapauksessa poisto toteutetaan versiot huomioiden. |
| Replikointi | Ei toiselle alueelle versiossa 1.0. Jos lisätään, poiston on ulotuttava kopioon. |
| Poiston vaiheet | Kirjanpitomerkintä → `delete_requested_at` → objektin kaikkien versioiden poisto → rivin poisto → tapahtuma. Keskeytynyt poisto viedään loppuun siivousajossa. |
| Säilytyseste | Jos kuittiin kohdistuu säilytysvelvoite (linkitetty kuluun, jonka säilytysaika ei ole päättynyt, ja organisaatiolla on säilytysaika asetettu), käyttäjän poisto estetään (409). Ilman asetettua säilytysaikaa poisto sallitaan ja vastuu on rekisterinpitäjällä (OD-L-07). |
| Peitetty kopio | Uusi rivi ja objekti. Alkuperäisen kohtalo: OD-L-06. |
| Latausosoitteet | Lyhytikäisiä. Osoitteen vanheneminen ei poista tiedostoa; jo ladattu kopio käyttäjän laitteessa on käyttäjän vastuulla. |
| Välimuisti | Vastauksissa `Cache-Control: no-store`. Sovellus ei tallenna kuittikuvia pysyvästi laitteelle. |

## 6. Poistetut rivit, fyysinen tallennus ja varmuuskopiot

Rivin poistaminen ei hävitä tietoa heti kaikkialta:

| Paikka | Mitä tapahtuu | Toimenpide |
| --- | --- | --- |
| PostgreSQL:n taulutiedostot | Poistetut ja päivitetyt rivit jäävät levylle, kunnes tila käytetään uudelleen | Normaali ylläpito |
| Transaktioloki (WAL) ja sen arkisto | Sisältää muutosten historian | Vanhenee varmuuskopioiden säilytysajan mukana |
| Varmuuskopiot ja tilannevedokset | Sisältävät tiedot sellaisina kuin ne olivat ottohetkellä | Rajattu säilytysaika. Yksittäistä riviä ei poisteta varmuuskopiosta. |
| Replikat | Seuraavat päätietokantaa | Ei erillistä toimenpidettä |
| Hallittu tietokantapalvelu (Aurora, DSQL) | Fyysinen tallennus ei ole asiakkaan hallinnassa | Dokumentoidaan palveluntarjoajan kuvauksen mukaan (17) |
| Objektitallennus | Versiot ja poistomerkinnät | Luku 5 |
| Lokit | Eivät sisällä poistettavia tietoja (AT-22) | Säilytysaika |

Seuraukset suunnittelulle:

- Rekisterinpitäjälle ilmoitetaan poiston yhteydessä viimeinen päivä,
  jona tieto voi vielä olla varmuuskopioissa.
- Varmuuskopioiden säilytysaika on osa säilytyspäätöstä (OD-L-04) ja
  pidetään lyhyenä.
- Poistettu tieto ei saa palata käyttöön palautuksessa (luku 7).

## 7. Poistokirjanpito ja palautuksen uudelleenajo

Ongelma: kun tietokanta palautetaan varmuuskopiosta, sen jälkeen tehdyt
poistot ja rajoitukset katoavat, ja myös tieto niistä katoaa, jos se on
vain tietokannassa.

Ratkaisu: poistokirjanpito tietokannan ja sen varmuuskopioiden
ulkopuolella.

| Asia | Määrittely |
| --- | --- |
| Sijainti | Erillinen objektisäiliö, johon voi vain lisätä. Oma säilytysaikansa, joka on varmuuskopioiden säilytysaikaa pidempi. |
| Sisältö | Samat kentät kuin `privacy_events` (03 luku 11.1): tapahtuman laji, organisaatio, kohteen laji ja sisäinen tunniste, tekijän laji, koodi, aika. Kuitin poistossa lisäksi tallennusavain. |
| Ei sisällä | Aliaksia, nimiä, vapaata tekstiä, tiedostojen sisältöä |
| Kirjoitusjärjestys | Ensin kirjanpitoon, sitten tuhoava toimenpide, sitten tietokannan tapahtumarivi. Jos kirjoitus kirjanpitoon epäonnistuu, poistoa ei tehdä. |
| Kirjattavat tapahtumat | Asiakkaan poisto, kuitin poisto, säilytysajon poistot (raja-aika ja organisaatio), organisaation poisto, rajoituksen asetus ja poisto, vanhojen rakenteiden poisto |

Uudelleenajo palautuksen jälkeen (`operations/restore_replay.py`):

1. Sovellus pidetään suljettuna käyttäjiltä.
2. Migraatioajuri tuo skeeman ajan tasalle.
3. Kirjanpidosta luetaan tapahtumat varmuuskopion ottohetkestä alkaen.
4. Jokainen tapahtuma toistetaan aikajärjestyksessä: poistot poistavat
   kohteen, jos se on olemassa; rajoitukset asetetaan tai puretaan;
   säilytysajon poistot ajetaan samalla raja-ajalla.
5. Tallennus täsmäytetään: kuittirivit ilman objektia ja objektit ilman
   riviä raportoidaan ja siivotaan.
6. Kirjoitetaan tapahtuma `restore_replay` ja avataan sovellus.

Uudelleenajo on toistettava. Tunnisteiden uudelleenkäyttö ei aiheuta
virheellistä poistoa, koska identity-sekvenssi palautuu varmuuskopion
tilaan ja palautuksen jälkeen luodut rivit luodaan vasta uudelleenajon
jälkeen.

Rajaus: uudelleenajo palauttaa poistot ja rajoitukset. Se ei palauta
varmuuskopion jälkeen tehtyjä muita muutoksia (uudet käynnit, aliasten
muutokset): ne menetetään palautuksessa kuten missä tahansa
järjestelmässä.

Hyväksyntätestit AT-17 ja AT-18 todentavat tämän. Toteutustapa on avoin
päätös (OD-A-14).

## 8. Välimuistit ja väliaikaiset tiedostot

| Kohde | Elinkaari |
| --- | --- |
| API-vastaukset | Nykyinen käytäntö säilyy: jokainen `/api/`-polun vastaus merkitään `Cache-Control: no-store` (`carelog/api/http_security.py`). Uudet reitit perivät tämän. |
| Raporttivienti | Muodostetaan muistissa tai funktion väliaikaishakemistossa pyynnön ajan. Ei pysyvää tallennusta. |
| Organisaation vientipaketti | Väliaikainen, poistopäivä asetettu, erillinen etuliite tai säiliö elinkaarisäännöllä |
| Frontendin tila | Muistissa. Ei pysyvää selaintallennusta asiakastiedoille (nykytila, todennettu dokumentissa 01). |
| Mobiilisovelluksen mittaustila | Luku 2, viimeinen rivi |
| Kuittikuva ennen lähetystä | Muistissa. Epäonnistunut lähetys säilyttää kuvan vain sovelluksen ajon ajan (ei pysyvää jonoa versiossa 1.0). |
| Funktioiden väliaikaishakemisto | Tyhjennetään jokaisen ajon lopussa. Ei oleteta, että alusta tyhjentää sen. |

## 9. Salatut kentät ja avainmateriaali

- Yhtäkään liiketoimintakenttää ei ole salattu kenttätasolla
  (dokumentti 01 luku 7), joten poistettavien kenttien avaimia ei ole.
- Poistoa ei toteuteta avaimia tuhoamalla. Sama avainhierarkia suojaa
  tietoja, joita tarvitaan edelleen (MFA-siemenet ja tulevat
  liiketoimintakentät), eikä avaimen tuhoaminen kohdistuisi yhteen
  asiakkaaseen tai organisaatioon.
- Jos SEC-V1-05 ottaa käyttöön kenttäsalauksen, rivin poisto poistaa
  myös salatekstin. Avainten elinkaari pysyy Security-arkkitehtuurin
  mukaisena.
- Organisaatiokohtaiset avaimet mahdollistaisivat kryptografisen
  poiston organisaation tasolla. Tätä ei ehdoteta versioon 1.0, koska se
  muuttaisi salausarkkitehtuuria. Se kirjataan Security-agentille
  harkittavaksi, jos kaupallistaminen sitä vaatii.
- Kuittitallennuksen salausavainta ei tuhota yksittäisten kuittien
  poistamiseksi.

## 10. Säilytysaikojen määräytyminen

Tämä luku kertoo, mistä ajat johdetaan. Arvot päätetään kohdassa OD-L-04.

| Tietoryhmä | Mistä aika johdetaan | Tarkistettava lähde |
| --- | --- | --- |
| Kulut, kuitit, käyntien rahamääräiset tiedot | Kirjanpitoaineiston ja tositteiden säilytysvelvoite | Kirjanpitolaki 1336/1997 2:10 (vahvistamatta); ammatinharjoittajan muistiinpanovelvollisuutta koskevat säännökset |
| Matkat ja ajopäiväkirja | Verotuksen selvitysten säilytys | Verohallinnon ohjeet (OD-L-05) |
| Asiakkaat, reitit, paikat | Käyttötarve; enintään niin kauan kuin niihin viittaavaa säilytettävää aineistoa on | Rekisterinpitäjän päätös |
| Muistiinpanot | Työn tekemisen tarve. Asiakashaastattelussa tarve kuvattiin noin vuodeksi, veroilmoituksen laatimiseen asti. Tämä on käyttötarve, ei lakisääteinen aika. | Rekisterinpitäjän päätös; OD-L-03 |
| Käyttäjätilit | Palvelusuhteen kesto | Sopimus |
| Tunnistautumisen tapahtumat | Turvallisuuden ja väärinkäytösten selvittämisen tarve | Security-arkkitehtuuri |
| Lokit | Vianetsinnän ja loukkausten havaitsemisen tarve | Ylläpitäjän päätös |
| Varmuuskopiot | Palautustarve | Ylläpitäjän päätös, sopimus |
| Tietosuojatapahtumat | Osoitusvelvollisuus ja vanhentumisajat | Juristin arvio |

Suunnitelman kannat, jotka eivät ole säilytysaikoja:

- Ennen päätöstä järjestelmä ei poista liiketoimintatietoja
  automaattisesti. Tämä välttää lakisääteisen aineiston tahattoman
  tuhoamisen, mutta tarkoittaa, että säilytyksen rajoittaminen
  (GDPR-REQ-005) ei toteudu ennen kuin rekisterinpitäjä asettaa ajan.
  Käyttöönotto-ohje ohjaa asettamaan sen.
- Eri tietoryhmille voi olla eri aika. Versio 1.0 tukee kahta asetusta
  (03 luku 10.1). Lisää rakeisuutta lisätään päätöksen OD-L-04 mukaan
  (OD-A-13).
