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

## 11. PRIV-GDPR-05: säilytysajat ja käsittelyn rajoittaminen, yhteensovitus (14.12.2026)

Tila: suunnitelma (A), odottaa riippumatonta katselmointia ja omistajan
päätöksiä. Ei tuotantokoodia eikä migraatioita. Tietomalleja tai
ominaisuuksia ei poisteta: kutsumanimimalli, Nimimalli, PROFILE, Alias,
Kuittivarasto ja Security Layer säilyvät. Aurora DSQL on
tuotantotietokanta.

Pohja:

- GDPR-BE-02 (`docs/gdpr-be/gdpr_data_inventory.md`) on säilytyksen
  tekninen arkkitehtuuri: versioitu policy-moduuli, nykyiset aikaleimat
  ja rajatut idempotentit erät. B toteuttaa.
- PRIV-01:n tämä dokumentti (luvut 1–10).
- PRIV-GDPR-03 ja -04 (dokumentti 16, luvut 10–11).

Tämä luku ei toista inventaariota eikä rakenna rinnakkaista mekanismia.

### 11.1 Oikeuslähteet

| Lähde | Sisältö | Varmennus |
| --- | --- | --- |
| GDPR 5(1)(e), 17, 18, 19, 21 | säilytyksen rajoittaminen, poisto, rajoitusoikeus (18(1)(a)–(d)), sallittu käsittely rajoituksen aikana (18(2): säilytys; muuten vain suostumus, oikeusvaatimus, toisen henkilön oikeuksien suojaaminen tai tärkeä yleinen etu), ilmoitus ennen rajoituksen poistoa (18(3)), ilmoitus vastaanottajille (19) | EUR-Lex FI, luettu 14.12.2026 |
| Kirjanpitolaki 1336/1997, 2:10 | tilinpäätös, toimintakertomus, kirjanpidot, tililuettelo ja aineistoluettelo **≥ 10 v tilikauden päättymisestä**; tositteet, liiketapahtumia koskeva kirjeenvaihto ja muu varmentava aineisto **≥ 6 v sen vuoden lopusta, jonka aikana tilikausi päättyi** | Verohallinnon ohje (päivitetty 16.5.2025); **lakiteksti [VERIFY]** (Finlex-sivu ei palauttanut tekstiä) |

Luokat taulukoissa:

- **L** = lakisääteinen vähimmäisaika;
- **T** = tekninen turvallisuusvaatimus (Security omistaa);
- **K** = käyttäjän tai rekisterinpitäjän hyväksyntää vaativa oletusarvo.

### 11.2 Yhteensovitettu säilytyspolitiikka ja päätöstaulukko

Arvot ovat GDPR-BE-02:n ehdotuksia, ellei toisin merkitty. **Mikään arvo
ei ole hyväksytty** (P4).

| Tietoryhmä | Luokka | Alkaa | Ehdotus | Päättymisen jälkeen | Rajoitus / pito estää? |
| --- | --- | --- | --- | --- | --- |
| Asiakas (kutsumanimi tai Nimimalli) | K | asiakkuuden päättyminen (`archived_at`) | 90 vrk | PRIV-04-graafi, `full` | kyllä |
| Käynnit, työajat, matkat, reittiosuudet | K | käynnin päivä (toteutunut) tai suunniteltu päivä (perutut) | 24 kk | sama graafi käynneittäin | kyllä |
| Muistiinpanot ja historia | K | käynnin päivä | 90 vrk (1.0:ssa ei sisältöhistoriaa, P11) | poisto | kyllä |
| Kulut ja kuitit, jotka ovat **kirjanpitotositteita** (P18) | **L** | tilikauden päättymisvuoden loppu | ≥ 6 v (KPL 2:10) | poisto. Rekisterinpitäjä voi pidentää vain perusteella | kyllä |
| Kulut ja kuitit, jotka eivät ole tositteita | K | kulun päivä | samaan kuin käynnit (24 kk) | poisto | kyllä |
| Kuittitiedoston vanhat versiot (`deleting` tai korvattu) | T | korvaus | ei säilytystä: sweep (Kuittivarasto) | – | ei (eivät ole voimassa olevaa aineistoa) |
| Soft-deletoidut kuitit | K / L | `deleted_at` | 30 vrk, jos ei tosite; tositteen poisto säilytysaikana estetään [P22] | poisto | kyllä |
| Tilinpäätösaineisto (jos Sujuvastia käytetään kirjanpitona; ei 1.0:n tarkoitus) | L | tilikauden päättyminen | ≥ 10 v | – | – |
| Käyttäjätili | K | tilin sulkeminen | 30 vrk karanteeni, sitten tunnisteiden poisto (GDPR-BE-02) | lifecycle | – |
| Istunnot, tokenit, MFA, aktivointi ja palautus | T | `expires_at` / revokointi | heti käyttökelvoton; fyysinen poisto 30 vrk (nykyinen lifecycle 30 vrk) | siivous | – |
| Nopeusrajoitus- ja kapasiteettirivit | T | `expires_at` | 24 h | siivous | – |
| Audit (tapahtumat, ei sisältöä eikä IP:tä) | T + K | tapahtuma | 12 kk (oma ehdotus); lyhytaikaiset pseudonyymit 30 vrk alustava (dokumentti 22, luku 7) | poisto | – |
| Sovelluslokit | T | tapahtuma | 30 vrk | kierto | – |
| Varmuuskopiot (DSQL backup/PITR) | T | kopion synty | 35 vrk ehdotus [Cloud VERIFY: DSQL:n säilytys] | vanhenee | – |
| Palautusledger | T | tapahtuma | ≥ pisin palautettava varmuuskopio + marginaali. Tapahtumia ei poisteta yksitellen (hash-ketju); tiivistys attestoidulla checkpointilla (C) | – | – |
| Tietopyyntörivit (`privacy_operations`) | K | sulkeminen | 3 v ehdotus (osoitusvelvollisuus 5(2); vanhentumisaika [VERIFY]) | poisto | – |

**Organisaatiokohtaiset asetukset** (GDPR-BE-02 "Asetusvalta"):

- Organisaation admin saa asettaa vain K-luokan arvoja omistajan
  hyväksymissä rajoissa [min, max].
- L-luokan vähimmäisaikaa ei voi lyhentää, eikä T-luokan arvoja voi
  muuttaa.
- Muutos versioidaan (`policy_version`), koskee uusia päätöksiä ja
  kirjataan audit-tapahtumaksi `retention.policy_changed`.

**Tilikausi:** kirjanpitoaineiston laskenta tarvitsee organisaation
tilikauden päättymispäivän. Oletus on kalenterivuosi, ja tieto on
organisaatioasetus (P23).

### 11.3 Käsittelyn rajoittamisen arkkitehtuuri

- **Tila asiakasrivillä** (sama rivi kuin poiston fence, F5):
  - `processing_state` ∈ {`active`, `restricted`, `legal_retention`,
    `erasing`};
  - `restriction_reason` ∈ {18(1)(a), (b), (c), (d), `legal_retention`};
  - `restricted_at`;
  - `review_at`.

  Tämä toteuttaa PRIV-01:n tavoitemallin `restricted_at` /
  `restriction_reason`. Uusia tauluja ei tarvita (migraatio,
  numero lukitsematta).
- **Asettaminen ja purkaminen:**
  - `privacy_operations` (`request_type = restriction` / `lift_restriction`);
  - vain admin;
  - oma step-up-tarkoitus `privacy_restriction`;
  - ehdollinen UPDATE asiakasriville (OCC).
  - Purku vaatii kirjatun ilmoituksen rekisteröidylle ennen purkua
    (18(3)): tila `notified` ennen `lifted`.
  - Vastaanottajien ilmoitus (19) on prosessiohje.
- **Vaikutukset backendissä** (ei vain käyttöliittymässä):
  - **Haut, listat, kalenteri, etusivu, raportit ja Excel:** rajoitettu
    asiakas ja sen käynnit, kulut ja matkat suodatetaan pois yhteisellä
    repository-suodattimella. Tripwire-testi (kuten `test_profile_gate`)
    varmistaa, että jokainen asiakkaaseen liittyvä lukupolku käyttää
    sitä.
  - **Vienti (15 art.):** sallittu (PRIV-03).
  - **Muokkaukset:**
    - estetty kaikissa kirjoituspoluissa (sama fence-tarkistus `FOR
      UPDATE`, F5);
    - poikkeus: 18(1)(a):n oikaisu tietopyynnön kautta (admin + audit);
  - **Muu käsittely 18(2):n perusteilla** (oikeusvaatimus, kirjanpito,
    suostumus): vain admin, kirjattu perustekoodi, audit, vain luku.
- **Automaattiset poistot:**
  - poistettavaksi kelpaa vain asiakas tai tieto, jonka tila on
    `active`, joka ei ole lakisääteisen pidon alainen ja jolla ei ole
    avointa tietopyyntöä;
  - rajoitus ja pito estävät säilytysajon (R1).

### 11.4 Määräajan päättymisen jälkeinen poisto

- Säilytysajo käyttää **samaa** PRIV-04-poistograafia, ledgeriä (koodit
  4/5), eriä, read-backia ja invariantteja E1–E13. `request_type =
  retention_expiry`, ja aloittaja on järjestelmä tai admin.
- **1.0, ei ajastinta:**
  - admin-näkymä "Poistettavat tiedot" listaa erääntyneet ryhmät
    määrineen;
  - admin käynnistää ajon, ja ajo käsittelee rajatut erät (API-rajojen
    sisällä).
- GDPR-BE-02:n päivittäinen Lambda + EventBridge on erillinen
  AWS-päätös (A ja omistaja).
- **Avoin kysymys:** vaatiiko säilytyspoisto henkilöllisyyden
  varmistusta? Ei vaadi, koska kyse ei ole rekisteröidyn pyynnöstä.
  Hyväksyntä ja step-up `privacy_erasure` vaaditaan, koska toiminto
  tuhoaa tietoa.

### 11.5 Turvallisuustiedot, varmuuskopiot ja ledger

- **Revokoidut istunnot ja tunnukset eivät aktivoidu uudelleen:**
  - voimassaolo edellyttää riviä, joka ei ole revokoitu eikä vanhentunut,
    joten fyysinen poisto ei palauta voimassaoloa;
  - palautuksessa `session-revoked` ja `account-access-revoked`
    (ledgerin koodit 2 ja 3) ajetaan uudelleen;
  - suositus (C päättää): palautus kasvattaa kaikkien käyttäjien
    `auth_generation`-arvoa, jolloin kaikki palautetut istunnot
    mitätöityvät.
- **Säilytysajo ei poista revokointeja, joita uudelleenajo vielä
  tarvitsee:** ledger-tapahtumat säilyvät vähintään pisimmän
  varmuuskopion iän verran.
- **Varmuuskopioiden horisontti** (`backup_horizon`) lasketaan
  varmuuskopioiden säilytysajasta. Se on myös PRIV-04:n K1-todistuksen
  pohja.

### 11.6 Turvallisuusinvariantit (R)

- R1: ei automaattista poistoa, kun tila ≠ `active`, pito on voimassa tai
  tietopyyntö on avoin.
- R2: rajoitus pakotetaan repository-tasolla yhteisellä suodattimella ja
  tripwire-testillä.
- R3: säilytyspoisto = PRIV-04-graafi + ledger + read-back (E1–E13).
- R4: organisaatioasetukset hyväksytyissä rajoissa; ei alle L-minimin; T
  ei muutettavissa.
- R5: revokoinnin merkitys ei riipu rivin olemassaolosta; palautus ajaa
  revokoinnit uudelleen.
- R6: tilasiirtymät ehdollisella UPDATE-lauseella asiakasriville;
  kirjoittajat tarkistavat `FOR UPDATE` (OCC kattaa samanaikaiset poistot,
  rajoitukset ja kirjoitukset).
- R7: rajoituksen purku vaatii kirjatun ilmoituksen (18(3)).
- R8: säilytyslaskenta organisaatiokohtaisesti; ei organisaatioiden yli.
- R9: poistorooli F6:n minimillä. Laajempia DSQL-grantteja ei hyväksytä
  automaattisesti, vaan ne ovat omistajan jäännösriskipäätös (P19).
- R10: ledger säilyy vähintään varmuuskopiohorisontin + marginaalin.
- Lisäksi PRIV-03:n I1–I13 ja PRIV-04:n E1–E13 ovat voimassa.

### 11.7 Toteutusmuutokset (kun portit ovat auki)

- **B:**
  - policy-moduuli (GDPR-BE-02);
  - asiakasrivin `processing_state`-kentät;
  - organisaation tilikausi- ja säilytysasetukset;
  - kuitin tositemerkintä (P18);
  - yhteinen rajoitussuodatin ja tripwire;
  - `privacy_operations`-tyypit `restriction`, `lift_restriction` ja
    `retention_expiry`;
  - admin-näkymä "Poistettavat tiedot" (UI B, PRIV-09).
  - Migraationumerot varmennetaan C:n ja B:n kanssa.
- **C (Security):**
  - step-up-tarkoitukset `privacy_restriction` ja `privacy_erasure`;
  - ledger-koodit 4/5 ja tiivistys;
  - palautuksen `auth_generation`;
  - poistoroolin grantit (P19).
- **A (Cloud ja AWS):**
  - DSQL:n varmuuskopioiden ja PITR:n säilytys [VERIFY];
  - mahdollinen ajastin (omistaja);
  - CloudWatch-lokien säilytys 30 vrk;
  - kustannukset.

### 11.8 Jäljellä olevat esteet

- Omistajan päätökset P4 (arvot), P17–P19, P22 (tositteen poisto
  säilytysaikana) ja P23 (tilikausi).
- Kirjanpitolain tekstin varmennus.
- GDPR-BE-02:n riippumaton loppukatselmointi.
- SEC-V1-05/X3.
- Ledger-varasto ja attestointi.
- DSQL:n varmuuskopiosäilytys.

### 11.9 Riippumaton loppukatselmointi (C, 14.12.2026) ja korjaukset

Tulos: GO suunnittelupohjaksi. Toteutus on NO-GO, kunnes S1–S6 ovat
voimassa. S1 on tärkein, ja se on tietoturvakysymys. Tämä luku ohittaa
ristiriitaiset kohdat luvuissa 11.1–11.8.

**S1. Palautus palauttaa vanhat tunnistetiedot (tietoturva-aukko).**

Palautus kumoaa palautuspisteen jälkeen tehdyt muutokset:

- salasanan vaihdon (vaarantunut salasana tulee taas voimaan);
- poistetut MFA-autentikaattorit;
- korvatut palautuskoodit.

Ledgerissä on vain koodit 2 ja 3. Korjaus (C:n alue, omistajan päätös
P24):

- uudet ledger-tapahtumat: tunnistetiedon kierto (`user_id` +
  versio), autentikaattorin poisto ja palautuskoodien korvaus;
- palautuksen jälkeen **kaikille pakotettu uudelleentunnistautuminen**
  (`auth_generation` kasvaa);
- **pakotettu nollaus** tileille, joiden tunniste-, MFA- tai
  palautuskoodimateriaali muuttui palautuspisteen jälkeen (uusien
  tapahtumien perusteella).

Pelkkä generation-korotus ei estä vanhan salasanan käyttöä.

Ledgerin säilytys ja tiivistys:

- säilytys ≥ pisin varmuuskopio + marginaali;
- tiivistys vain attestoidulla checkpointilla, joka säilyttää jokaisen
  yhä olemassa olevaa varmuuskopiota koskevan velvoitteen;
- ledger-rivit ovat pseudonyymistä henkilötietoa (käyttäjä- ja
  asiakas-id:t), luokka T, ja ne dokumentoidaan selosteeseen.

**S2. Rajoitussuodattimen kattavuus.**

- Suodatus tehdään **efektiivisen asiakkaan** kautta, ei vain
  `client_id`-sarakkeen:
  - käyntiin linkitetty kulu tai kuitti (asiakas tulee käynniltä);
  - reittiosuudet ja muistiinpanot käynnin kautta;
  - matkat asiakkaan kautta.

  Liitos tehdään samoin kuin kuittilistassa.
- Koosteet ovat käsittelyä: raporttiluvut, kuittien summat,
  kuukausikooste, Excel ja etusivun määrät jättävät rajoitetut pois.
- Tripwire kattaa myös `reporting_source.py`:n ja raporttimoottorin oman
  SQL:n, ei vain `repositories/*.py`-tiedostoja.
- Nimetyt ja testatut poikkeukset:
  - kutsumanimen yksilöllisyystarkistus näkee rajoitetut ja
    `legal_retention`-rivit, muuten nimi voisi tulla kahdesti;
  - vienti (15 art.);
  - poistograafi;
  - 18(2):n adminin luku perustekoodilla.
- DSQL:ssä ei ole RLS:ää, joten kontrolli on vain sovelluksessa. Siksi
  jokaiselle lukureitille tehdään negatiivinen testi rajoitetulla
  asiakkaalla, myös käyntiin linkitetyllä kuitilla.

**S3. Tilakone.**

| Siirtymä | Sallittu |
| --- | --- |
| `active → restricted` | kyllä |
| `restricted → active` | vasta tilan `notified` jälkeen (18(3)) |
| `active` tai `restricted → erasing` | kyllä; poisto voittaa ja rajoitus päättyy poistoon |
| `legal_retention → erasing` | vain säilytyksen päättyessä |
| `erasing →` muu | ei (ei rajoitusta, kirjoitusta eikä uudelleenlinkitystä) |

- Jokainen poistoerä lukee `erasing`-tilan uudelleen.
- 18(1)(a):n oikaisu rajoituksen aikana tehdään vain pyyntöriviin
  sidotulla oikaisupolulla, ei koskaan yleisillä muokkausreiteillä.
- Lukuja ei lukita. Lista, joka vastataan juuri ennen rajoituksen
  commitia, on hyväksyttävä, ja se dokumentoidaan.
- Fence tarkistetaan efektiivisen asiakkaan kautta.

**S4. Organisaatioasetukset.**

- Lyhennetty säilytysaika tulee voimaan vasta esikatselun (mitä tulee
  poistettavaksi) ja adminin vahvistuksen jälkeen. Hiljaista
  massapoistoa ei tapahdu.
- Aika ei voi olla lyhyempi kuin voimassa oleva pito tai rajoitus.
- Omistajan maksimi rajaa myös minimointia: "säilytä ikuisesti" ei ole
  sallittu.
- Tilikauden (P23) muutos ei koskaan lyhennä jo käynnissä olevaa
  tositteen säilytystä.

**S5. Säilytyspoiston valtuutus.**

- Kelpoisuus lasketaan vain palvelimella; asiakas-id:itä ei oteta
  pyynnöstä.
- Admin ja step-up `privacy_erasure` jokaiselle ajolle.
- Esikatselu luokittaisin määrin.
- Ajokohtainen katto. Sen ylittyessä toinen admin vahvistaa
  (omistajan valinta, P25).
- Tositteet, rajoitetut ja pidon alaiset suljetaan pois palvelimen
  säännöllä.
- Yksi ajo kerrallaan organisaatiota kohden.
- Ledger-koodi 4 asiakasta kohden ja audit ajoa kohden.

**S6. Lähteet:**

- KPL 2:10: tositteet 6 v, kirjanpidot ja tilinpäätös 10 v
  tilikauden päättymisestä; lakiteksti [VERIFY].
- DSQL:n varmuuskopioiden ja PITR:n säilytys [VERIFY].
- Pseudonyymien 30 vrk on alustava omistajan linjauksen mukaan.

Päivitetyt invariantit:

- R2 (efektiivinen asiakas, koosteet, raporttimoottori ja nimetyt
  poikkeukset);
- R6 (luvun S3 tilakone);
- R11 (palautuksen jälkeen pakotettu uudelleentunnistautuminen ja
  muuttuneiden tunnistetietojen nollaus);
- R12 (lyhennys vain esikatselun ja vahvistuksen jälkeen);
- R13 (säilytyspoiston kelpoisuus vain palvelimella, yksi ajo
  kerrallaan).

### 11.10 Omistajan lähtöarvot (14.12.2026) ja yhteensovitus

Omistaja edellyttää lakisääteisten aikojen noudattamista. Tavallisille
tarpeellisille liiketoimintatiedoille lähtökohta on vähintään 2 vuotta.
Muissa ryhmissä käytetään perusteltuja asiantuntijasuosituksia.

2 vuoden lähtöarvo **ei syrjäytä** minimointia (5(1)(c)), poisto-oikeutta
(17) eikä rajoitusta (18):

- tarpeeton tieto poistetaan aiemmin;
- poisto- ja rajoituspyynnöt käsitellään normaalisti;
- arvot ovat enimmäisaikoja, eivät velvoitteita säilyttää.

| Tietoryhmä | Peruste (P3, juristin tarkistus) | Tarpeellisuus | Alkaa | Päättyy / poisto | Arvo | Lähde |
| --- | --- | --- | --- | --- | --- | --- |
| Aktiiviset asiakastiedot | sopimus tai oikeutettu etu | palvelun tuottaminen | asiakkuuden alku | asiakkuuden ajan | asiakkuuden ajan | omistaja |
| Päättyneen asiakkuuden tarpeelliset tiedot | oikeutettu etu (mahdolliset vaatimukset ja jälkihoito) | vain tarpeelliset kentät | `archived_at` (asiakkuuden päättyminen) | PRIV-04-graafi | **2 v** (GDPR-BE-02:n ehdotus 90 vrk korvautuu) | omistaja |
| Käyntihistoria ja tarpeelliset matkatiedot | sopimus tai oikeutettu etu | laskutus ja matkakorvaukset | käynnin päivä | poisto käynneittäin | **2 v** | omistaja |
| Muistiinpanot | sama | vain käynnin hoitoon tarpeellinen | käynnin päivä | poisto; tarpeettomat aiemmin (käyttäjän poisto ja ohjeistus) | **enintään 2 v** (ei sisältöhistoriaa, P11) | omistaja |
| Kirjanpitotositteet (kuitit, P18) | lakisääteinen velvoite (6(1)(c)) | KPL | tilikauden päättymisvuoden loppu | poisto | **6 v** | omistaja; KPL 2:10 [lakiteksti VERIFY] |
| Kirjanpidot ja tilinpäätösaineisto | lakisääteinen velvoite | KPL; ei 1.0:n ominaisuus | tilikauden päättyminen | – | **10 v** soveltuvin osin | omistaja; KPL 2:10 |
| Muut kuitit ja kulut | sopimus tai oikeutettu etu | kulujen seuranta | kulun päivä | poisto | **2 v** | omistaja (tavallinen liiketoimintatieto) |
| Soft-deletoidut kuitit | – | ei tarvetta | `deleted_at` | poisto; tositteen poisto estetään säilytysaikana (P22) | 30 vrk | asiantuntijasuositus |
| Käyttäjätili suljettu | sopimus | tilin turvallinen sulkeminen | tilin sulkeminen | tunnisteiden poisto | 30 vrk karanteeni | asiantuntijasuositus (GDPR-BE-02) |
| Audit-lokit | oikeutettu etu (tietoturva) | tapahtumien jäljitettävyys | tapahtuma | poisto | **12 kk** | omistaja |
| Tekniset sovelluslokit | oikeutettu etu | vianrajaus | tapahtuma | kierto | **30 vrk** | omistaja |
| Epäonnistuneiden kirjautumisten tapahtumat | oikeutettu etu | hyökkäysten havaitseminen | tapahtuma | poisto | **30 vrk** | omistaja (vrt. dokumentti 22, luku 7) |
| Vanhentuneet istunnot ja käytetyt kertakäyttötunnisteet | turvallisuus | revokoinnin todentaminen | vanheneminen tai kulutus | fyysinen poisto | **≤ 30 vrk**, jos palautuksen invariantit sallivat (luku 11.11) | omistaja + C |
| Pyyntörajoittimet | turvallisuus | rajoitusikkuna | `expires_at` | siivous | rajoitusikkunan ajan (enintään 24 h) | omistaja |
| Varmuuskopiot | turvallisuus | palautuminen | kopion synty | vanhenee | **tavoite 35 vrk** [DSQL VERIFY] | omistaja + A |
| Tietopyyntöjen käsittelyhistoria (`privacy_operations`) | lakisääteinen velvoite / osoitusvelvollisuus 5(2) | todentaminen | asian päättyminen | poisto | **3 v** | omistaja |
| Tietoturvaloukkausten dokumentaatio (33(5)) | lakisääteinen velvoite | osoitusvelvollisuus | asian päättyminen | poisto | **3 v**, tarvittaessa pidempään | omistaja |
| Palautusledger | turvallisuus (palautuksen eheys) | velvoitteiden uudelleenajo | tapahtuma | attestoitu tiivistys | **kaikkien palautettavissa olevien kopioiden elinkaari** + marginaali | omistaja + C |
| Raaka GPS-pistedata | – | ei tarvetta | – | – | **ei pysyvää tallennusta** | omistaja (GPS-01) |
| Väliaikainen vientiaineisto | – | – | – | – | **ei pysyvää palvelintallennusta** | omistaja (PRIV-03) |

### 11.11 Turvallisuustietojen ja varmuuskopioiden elinkaari (Security ja Cloud)

- **Istunnot ja tunnisteet ≤ 30 vrk vs. varmuuskopiot 35 vrk:** palautus
  voi tuoda takaisin rivejä, jotka on jo poistettu. Tämä on turvallista
  vain, kun molemmat ehdot täyttyvät:
  - palautus kasvattaa kaikkien `auth_generation`-arvoa (P24/S1);
  - ledgerin revokointitapahtumat (koodit 2 ja 3) säilyvät vähintään
    varmuuskopiohorisontin (35 vrk) + marginaalin.

  C vahvisti 14.12.2026, ja lisäsi kolmannen ehdon: palautus mitätöi myös
  kaikki palautushetkellä avoimet kertakäyttötokenit, step-up-todisteet
  ja MFA-haasteet, ei vain istuntoja. Kutsu voi olla voimassa enintään
  14 vrk (`MAX_INVITATION_LIFETIME`), joten 10 vrk vanha varmuuskopio
  herättäisi muuten henkiin jo käytetyn kutsun tai palautustokenin.
  Lisäksi tarvitaan P24:n tunniste-, MFA- ja palautuskoodien reapply.
  Ilman sitä palautettu vanha salasana tulee taas voimaan.
- **Varmuuskopiot:** DSQL:n varmuuskopioiden ja PITR:n säilytys sekä
  35 vrk:n toteutustapa [A, VERIFY ennen tuotantoa; AWS-muutos vaatii
  omistajan hyväksynnän].
