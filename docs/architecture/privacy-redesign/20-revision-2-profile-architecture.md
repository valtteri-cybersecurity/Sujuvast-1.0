# 20 – Revisio 2: profiiliarkkitehtuuri ja päivitetty rakennussuunnitelma

Laadittu 10.12.2026, lähtöcommit `1103859`. Tämä dokumentti kirjaa
strategiset päätökset, jotka tehtiin alkuperäisen PRIV-01:n jälkeen, ja
niiden vaikutukset dokumentteihin 01–19.

**Etusijajärjestys:** jos tämä dokumentti ja dokumentit 01–19 ovat
ristiriidassa, tämä dokumentti on voimassa. Luku 3 luettelee kumotut kohdat.

Merkinnät: **[PÄÄTÖS]** = käyttäjän hyväksymä päätös. **[VARMENNETTU]** =
tarkistettu lähdekoodista tai virallisesta lähteestä. **[EHDOTUS]** = tämän
suunnitelman ehdotus, ei hyväksytty. **[AVOIN]** = oletus tai ratkaisematon.

## 1. Lähteet ja niiden saatavuus

| Lähde | Tila |
| --- | --- |
| Lähdekoodi `carelog/`, migraatiot v001–v022 | Luettu, commit `1103859` |
| Frontend `CareLog-GUI/` | Luettu Git-objekteista, `development@00c1f90` |
| `docs/architecture/privacy-redesign/` 01–19 | Luettu kumottavien kohtien osalta |
| `docs/architecture/cryptographic-cost-analysis/` (SEC-COST-01) | Luettu kokonaan |
| `docs/aurora_dsql_compatibility.md` | Käytetty alkuperäisessä kartoituksessa |
| AGENTS.md | **Ei saatavilla** (ei työpuussa) |
| PRIV-01R-toteutettavuusselvitys | **Ei saatavilla.** Ratkaisu "looginen C, fyysinen B" on otettu tehtävänannosta. |
| PROFILE-01:n suunnitelma tai toteutus | **Ei saatavilla.** Ei jälkeä Git-historiassa. |
| SEC-V1-05:n dokumentaatio, Security Layerin ADR:t | **Ei saatavilla** |
| SEC-V1-04:n ja frontendin commitoimaton työ | **Ei näkyvissä** tästä työpuusta |

Puuttuvista lähteistä riippuvat päätökset on jätetty avoimiksi (luku 13).

## 2. Hyväksytyt päätökset

| # | Päätös | Luonne |
| --- | --- | --- |
| D1 | Nykyistä henkilöasiakasrakennetta ei poisteta. `clients`-taulu, sen tunnisteet ja viiteavaimet säilyvät. | [PÄÄTÖS] |
| D2 | Nykyinen rakenne on tuleva **Nimimalli**. Sen rinnalle rakennetaan tietoja minimoiva **Alias-malli**. Molemmat käyttävät yhteistä asiakkuusydintä, ja profiilikohtainen käsittely tehdään adaptereilla (looginen C, fyysinen B). | [PÄÄTÖS] |
| D3 | Sujuvast 1.0:n tuotannossa sallitaan vain Alias-malli. Nimimalli aikaisintaan 2.0:ssa. Yritysmalli myöhemmin. | [PÄÄTÖS] |
| D4 | Käyttöliittymän termi on **Kutsumanimi**. | [PÄÄTÖS] |
| D5 | Profiilikerroksen (asiakas- ja toimialaprofiilit, adapterit, luvat, sanasto) omistaa PROFILE-linja. PRIV määrittelee tietosuoja-, tietomalli- ja elinkaarivaatimukset. | [PÄÄTÖS] |
| D6 | Toimialavalinta ei muuta käsittelyoikeutta, salausvaatimuksia eikä säilytysvelvoitteita. | [PÄÄTÖS] |
| D7 | Ei karttapalveluja. Etäisyys lasketaan laitteessa. Raakoja koordinaatteja ei tallenneta pilveen. Nykyinen osoitepohjainen matkarakenne säilyy Nimimallia varten. | [PÄÄTÖS] |
| D8 | Serverless AWS, Lambda, tuleva Aurora DSQL. Tavoitebudjetti 5 USD/kk on suunnittelutavoite. Tietoturvaa ei heikennetä säästösyistä. | [PÄÄTÖS] |
| D9 | Alias-mallin kutsumanimi on salattu. | [PÄÄTÖS] (tehtävänannon vaatimus, kumoaa OD-A-15:n ehdotuksen) |
| D10 | Nykyinen kryptografinen perusrakenne säilyy suunnittelun lähtökohtana (SEC-COST-01). | [PÄÄTÖS] |

## 3. Kumotut ja muuttuneet kohdat dokumenteissa 01–19

Alla luetellut kohdat on **päivitetty itse dokumentteihin** 10.12.2026.
Taulukko jää muutoshistoriaksi.

| Dokumentti | Kohta | Tila | Korvaava sääntö |
| --- | --- | --- | --- |
| 03 | Luku 2: PRIV-DATA-001–003 koko järjestelmän vaatimuksina | **Rajattu** | Koskevat vain Alias-profiilin asiakasta (luku 5.1) |
| 03 | Luku 5.1: "Poistuvat: `first_name` … `distance_from_home_km`" | **Kumottu** | Sarakkeet säilyvät (KEEP). Alias-profiilin rivillä ne ovat tyhjiä. |
| 03 | Luku 5.1 ja muut kohdat (luvut 3, 6.3, 15), joissa alias on selväkielinen tai käytetään saraketta `alias_key`, indeksiä `uq_clients_alias` tai lajittelua ja hakua niillä | **Kumottu**, rakenne avoin | Kutsumanimi salataan (D9). Tallennusrakenne lukitaan SEC-V1-05:ssä (OD-A-21). |
| 02 | Luokat "Lukittu päätös" ja "Poistetaan" nimi-, yhteys- ja osoitekentille sekä tiedostoille (esim. `services/trips.py`) | **Kumottu** | Kentät ja tiedostot säilyvät (KEEP, WRAP) |
| 05, 08 | 05 luku 11 ja 08 luku 7: AAD-kenttien `CLIENT_*`, `SAVED_TRIP_*`, `TRIP_LEG_*` poistaminen hyväksytyistä kentistä | **Kumottu** | AAD-kentät säilyvät. Nimimallin kentät kuuluvat SEC-V1-05:n laajuuteen. |
| 06 | Luku 1: sopimustason kielto nimi- ja osoitekentille | **Rajattu** | Kielto koskee Alias-profiilin vastauksia |
| 08 | Luku 1 periaatteet 1 ja 5, luvun 2 rivi PM-10, luku 5 vaiheet 2, 6 ja 7, luku 8 | **Kumottu** | Vain lisääviä migraatioita |
| 09 | Vaihekortti PRIV-BE-1: hyväksyntäehto, ettei koodista löydy `first_name` tai `street_address` | **Kumottu** | – |
| 10 | AT-01 (b, c), AT-03 (d) ja PM-08:n testi: väittävät kenttien poistuneen | **Kumottu** | Korvataan profiilieristyksen testeillä (PRIV-12, luku 14) |
| 12, 14 | 12 luku 7: palvelun kuvaus poistetaan. 14: selväkielinen `alias_key` tietovirrassa | **Kumottu** | Luvut 9 ja 10.1 |
| 18 | PRIV-DATA-002 ja 003 kohdistettu vaiheisiin PM-10 ja DB-6 | **Kumottu** | Luku 14 |
| 03 | Luku 5.3: `services.description` poistetaan (OD-A-04) | **Kumottu** | Sarake säilyy. Alias-profiilissa kenttää ei näytetä eikä täytetä. |
| 03 | Luku 8: `trips` ja `visit_trip_legs` korvautuvat | **Muutettu** | Vanhat taulut säilyvät Nimimallille (KEEP). Uudet rakenteet lisätään rinnalle. |
| 04 | Luvut 1, 2 ja 5: poistuvat taulut, kentät ja reitit | **Kumottu** | Luvun 4 luokittelu |
| 05 | Luvut 4 ja 6: vanhojen kenttien ja matkareittien poisto koodista | **Kumottu** | Vanha polku kääritään Nimimallin adapterin taakse (WRAP). |
| 06 | Luku 2: poistuvat reitit ja kentät | **Kumottu** | Nykyiset reitit säilyvät. Profiili rajaa, mitä ne hyväksyvät ja palauttavat. |
| 07 | Luvut 2, 3, 5, 6 ja 8: osoite- ja nimikenttien poisto tyypeistä ja näkymistä | **Muutettu** | Näkymä valitaan profiilin mukaan (PROFILE, GUI). Termi Kutsumanimi. |
| 08 | PM-01 | **Osin voimassa** | Voimassa vain `DROP NOT NULL` ja rajoitussarakkeet. Selväkieliset `alias` ja `alias_key` kumottu. |
| 08 | PM-08: aliaksen asettaminen kaikille vanhoille asiakkaille | **Kumottu** | Vanhat rivit ovat Nimimallin rivejä. Niitä ei muunneta. |
| 08 | PM-09: `alias` `SET NOT NULL` kaikille | **Kumottu** | Profiilikohtainen ehto (luku 5.3) |
| 08 | PM-10: `DROP COLUMN`, `DROP TABLE trips`, `visit_trip_legs` | **Kumottu kokonaan** | Tuhoavaa migraatiota ei ole. |
| 09 | Vaihe DB-6 ja vaihetunnisteet PRIV-DB/BE/FE/GPS/INF | **Korvattu** | Luku 11 |
| 09 | "PRIV-02 – yhteensopivuustarkistus" | **Nimetty uudelleen** | Tarkistus on vaiheen PRIV-02 osa (luku 11) |
| 11 | OD-A-04, OD-A-15, OD-A-18 | **Ratkaistu päätöksillä** | Luku 13 |
| 15 | Luku 6: poistetut sarakkeet ja fyysinen tallennus | **Ei sovellu** | Sarakkeita ei poisteta |
| 16 | Asiakkaan tietojen vienti ja poisto | Voimassa, **laajennettava** | Nimimallin kentät lisätään vientiin ja poistoon ennen 2.0:aa |

Alkuperäinen kartoitus (01 sekä 02 edellä mainituin poikkeuksin), GDPR- ja DPA-vaatimukset (12, 13),
tietoinventaario (14), elinkaari (15 luvut 1–5 ja 7–10), rekisteröityjen
oikeudet (16), AWS-käsittelyketju (17) ja dokumentaatiosuunnitelma (19)
ovat edelleen voimassa tämän dokumentin täydennyksin.

## 4. Päivitetty tavoitetietomalli: luokittelu

Luokat: KEEP säilytetään, WRAP sovitetaan adapterin taakse, EXTEND
laajennetaan, ADD uusi, MODIFY välttämätön muutos, REMOVE välttämätön poisto.

| Tietoryhmä | Rakenne | Luokka | Henkilötieto | Kenttäsalaus | Omistaja |
| --- | --- | --- | --- | --- | --- |
| Asiakkuusydin | `clients.id`, `organization_id`, arkistointi, auditointi | KEEP | Tunniste | Ei | PRIV |
| Asiakas, Nimimalli | `clients`: nimi, yhteystiedot, osoite, `distance_from_home_km` | KEEP + WRAP | Kyllä, suora | Vaaditaan ennen 2.0:aa (SEC-V1-05) | PROFILE |
| Asiakas, Alias-malli | `clients`: kutsumanimi, profiilitunniste, rajoitussarakkeet | EXTEND | Kyllä, välillinen | Vaaditaan (D9), ei toteutettu | PROFILE toteuttaa, PRIV määrittelee. Rajoitussarakkeet: PRIV-03. |
| Asiakasprofiili | Profiilitunniste asiakkaalla ja organisaation sallitut profiilit | ADD | Ei | Ei | PROFILE |
| Organisaatiot | `organizations`, jäsenyydet | KEEP | Yritystieto, yhden hengen yrityksessä henkilötieto | Ei | SEC |
| Toimialaprofiili | `organizations.industry` | KEEP, sanasto WRAP | Ei | Ei | PROFILE |
| Käyttäjät | `users`, tunnistautumistaulut | KEEP | Kyllä | SEC-V1-05 päättää | SEC |
| Palvelut | `services` | EXTEND (`default_duration_minutes`, `archived_at`) | Vapaa teksti nimessä | Ei | PRIV-04 |
| Asiakaskohtaiset palveluasetukset ja hinnoittelu | `client_services` | ADD | Välillinen | Ei | PRIV-04 |
| Käynnit | `visits` | EXTEND (`completion_source`, reittiviite) | Kyllä | `description` (SEC-V1-05) | PRIV-03 (`completion_source`), PRIV-06 (reittiviite) |
| Muistiinpanot ja historia | `visit_notes`, historia | KEEP | Kyllä, voi sisältää arkaluonteista | Kyllä (SEC-V1-05) | PRIV-05 |
| Matkat, Nimimalli | `trips`, `visit_trip_legs` | KEEP + WRAP | Kyllä (paikkatekstit) | Vaaditaan ennen 2.0:aa | PROFILE |
| Matkat, osoitteeton | `driven_trips`, `driven_trip_stops` | ADD | Välillinen | Avoin (OD-A-22) | PRIV-06 |
| Paikat ja reittipohjat | `places`, `route_templates`, `route_template_stops` | ADD | Nimi voi tunnistaa | Avoin (luku 9) | PRIV-06 |
| GPS-mittausten yhteenvedot | `distance_measurements` | ADD | Välillinen | Avoin, päätös SEC:lle | PRIV-06 |
| Kulut | `expenses` | EXTEND (`driven_trip_id`, luokka) | Kuvaus voi sisältää | `description` (SEC-V1-05) | PRIV-06 |
| Kuittivarasto | `receipts`, S3-objektit | ADD | Kyllä, voi sisältää maksutietoja | S3 SSE-KMS, myyjän nimi avoin | PRIV-07 |
| Raportointi | `carelog/reporting/`, raporttikyselyt | MODIFY | Näyttää tunnisteita | – | PRIV-04, SEC-V1-05 |
| Organisaatio- ja käyttäjäasetukset | `organization_settings`, `user_settings` | ADD | Ei | Ei | PRIV-03 |
| Auditointitapahtumat | `privacy_events` | ADD | Tunnisteita, ei sisältöä | Ei | PRIV-10 |
| Elinkaaren hallinta | Rajoitussarakkeet, `organization_offboarding`, poistokirjanpito | ADD | Tunnisteita | Ei | PRIV-03, PRIV-08 |

Tietoryhmäkohtaiset käyttötarkoitukset, pakolliset ja valinnaiset tiedot,
käyttöoikeudet, säilytys ja poisto ovat dokumenteissa 03 (rakenne), 14
(käyttötarkoitus ja luokittelu), 15 (säilytys ja poisto) ja 05 luku 9
(käyttöoikeudet). Niitä ei toisteta tässä.

### 4.1 MODIFY- ja REMOVE-luokitusten perustelut

REMOVE-luokituksia ei ole.

| MODIFY | Perustelu lähdekoodista | Vaihe |
| --- | --- | --- |
| `clients.first_name`, `last_name`: `DROP NOT NULL` | Alias-rivillä ei ole nimeä. Nykyinen skeema vaatii nimen (`v002_clients.py`). Ilman muutosta Alias-asiakasta ei voi tallentaa samaan tauluun. | PROFILE-1 |
| Raporttikysely | `select_visit_report_rows.py:98` yhdistää nimet SQL:ssä ja ryhmittelee niillä (`:157-159`). Tämä ei toimi Alias-rivillä (nimet NULL) eikä salatulla sarakkeella. Ryhmittely siirretään tunnisteisiin. | PRIV-04 |
| Asiakaslistan lajittelu | `select_clients.py`: `ORDER BY last_name, first_name`. Sama syy. | PROFILE-1 (adapteri) |
| Kirjautumisen sähköpostihaku | `select_login_account.py`: `lower(email) = lower(%s)`. Koskee vain, jos käyttäjän sähköposti salataan (SEC-V1-05). Ei PRIV:n muutos. | SEC-V1-05 |

## 5. Asiakasprofiilien tietosuojavaatimukset

### 5.1 Alias-malli (Sujuvast 1.0)

| Tunniste | Vaatimus |
| --- | --- |
| PRIV-PROF-001 | Asiakkaalla on pysyvä sisäinen tunniste (`clients.id`), jota ei käytetä uudelleen. |
| PRIV-PROF-002 | Kutsumanimi tallennetaan salattuna. Selväkielistä kutsumanimeä tai siitä johdettua selväkielistä vertailumuotoa ei tallenneta. |
| PRIV-PROF-003 | Alias-profiilin rivillä sarakkeet `first_name`, `last_name`, `phone`, `email`, `street_address`, `postal_code`, `city` ja `distance_from_home_km` ovat aina NULL. Sääntö valvotaan aina palvelukerroksessa ja lisäksi tietokantarajoitteella, jos kohdetietokanta tukee sitä. |
| PRIV-PROF-004 | Alias-profiilin API-vastaus, raportti ja vienti eivät sisällä kohdan 003 kenttiä, eivät edes tyhjinä. |
| PRIV-PROF-005 | Kutsumanimen yksilöllisyys organisaatiossa toteutetaan ilman selväkielistä vertailua (avaimellinen tiiviste tai sovellustason tarkistus). Ratkaisu on SEC-V1-05:n päätös. |
| PRIV-PROF-006 | Kutsumanimeä, käyntihistoriaa, matkayhteenvetoja ja vapaata tekstiä käsitellään henkilötietoina. Alias-mallia ei kutsuta anonyymiksi missään dokumentissa tai käyttöliittymässä. |
| PRIV-PROF-007 | Kutsumanimen syöttösäännöt (03 luku 5.1: pituus, kielletyt merkit, numeroraja) ovat voimassa. Ne vähentävät tahattomia tunnisteita, eivätkä ne ole tae. |
| PRIV-PROF-008 | Tuotantoympäristössä Nimimallin asiakkaan luominen ja muut luvun 18 portin takana olevat kirjoitukset on estetty, kunnes profiilille on annettu erillinen lupa (PROFILE:n käyttöoikeusportti). Esto on palvelinpuolella. |

Kohdat PRIV-DATA-001–003 (dokumentti 03) tarkoittavat tästä eteenpäin
samaa kuin PRIV-PROF-003 ja 004: ne koskevat Alias-profiilia, eivät koko
tietokantaa.

### 5.2 Nimimalli (aikaisintaan 2.0)

Rakenne säilyy. **Säilyttäminen ei ole hyväksyntä:** nimet, yhteystiedot
ja osoitteet ovat tänään selväkielisinä sarakkeina, eikä sitä hyväksytä
kaupalliseen tuotantoon ilman erillistä turvallisuuskatselmusta.

| Kenttä | Käyttötarkoitus | Minimointi | Salaus ennen käyttöönottoa |
| --- | --- | --- | --- |
| `first_name`, `last_name` | Asiakkaan tunnistaminen, laskutusaineisto | Pakollinen profiilissa | Kyllä (AAD-kentät on jo määritelty, `aad.py:84-90`) |
| `phone`, `email` | Yhteydenpito | Valinnainen, ei näytetä listoissa | Kyllä |
| `street_address`, `postal_code`, `city` | Käyntiosoite, osoitepohjainen matka | Valinnainen | Kyllä |
| `distance_from_home_km` | Matkan oletuspituus | Valinnainen | Ei (numeerinen), suojaustaso SEC:n päätös |
| `trips`, `visit_trip_legs`: paikkatekstit | Ajopäiväkirja | Valinnainen | Kyllä (AAD-kentät määritelty) |

Käyttöönoton ehdot (kaikki vaaditaan):

1. SEC-V1-05 on toteuttanut kenttäsalauksen kaikille taulukon kentille.
2. Organisaatiokohtainen kryptografinen scope ja uusi AAD-versio ovat käytössä.
3. Vienti (16 luku 2) ja poisto (16 luku 4) kattavat Nimimallin kentät.
4. Jokainen Nimimallin kentän luku ja muutos tuottaa auditointitapahtuman tasolla, jonka PRIV-10 määrittelee.
5. Säilytysajat on päätetty (OD-L-04).
6. Riippumaton turvallisuuskatselmus on hyväksynyt profiilin.
7. Profiili otetaan käyttöön organisaatiokohtaisella luvalla, ei koko ympäristölle kerralla.

### 5.3 Profiilin tallennus (ehdotus PROFILE-linjalle)

[EHDOTUS] Profiili on asiakasrivin ominaisuus, ja organisaatio rajaa
sallitut profiilit:

- `clients.customer_profile`: arvot `alias`, `name`, myöhemmin `company`.
  Olemassa olevat rivit saavat arvon `name`.
- Tietokantarajoite: profiililla `alias` kohdan PRIV-PROF-003 sarakkeet
  ovat NULL ja kutsumanimi on asetettu. Profiililla `name` etu- ja
  sukunimi on asetettu.
- Profiilia ei vaihdeta päivittämällä saraketta. Vaihto on erillinen
  toiminto, joka tyhjentää tai täyttää kentät hallitusti ja kirjaa
  tapahtuman.

Toteutus, sarakkeen nimi ja lupamalli kuuluvat PROFILE-1:lle. PRIV:n
sitova osuus on vaatimukset PRIV-PROF-001–008.

### 5.4 Yritysmalli (vain laajennettavuus)

- Profiiliarvo `company` varataan, muuta ei suunnitella.
- Yrityksen yhteyshenkilön nimi, puhelin ja sähköposti ovat
  henkilötietoja. Niille pätevät samat salaus-, vienti- ja
  poistovaatimukset kuin Nimimallin kentille.
- [AVOIN] Oletus: yritystiedot (nimi, Y-tunnus) eivät ole henkilötietoja,
  paitsi kun yritys on yksityinen elinkeinonharjoittaja. Vahvistettava
  ennen Yritysmallin suunnittelua.

### 5.5 Toimialaprofiilit

| Tunniste | Vaatimus |
| --- | --- |
| PRIV-IND-001 | Toimiala valitsee sanaston ja ehdotukset. Se ei lisää eikä poista tietokenttiä. |
| PRIV-IND-002 | Toimiala ei muuta käsittelyperustetta, salausta, säilytystä eikä käyttöoikeuksia. |
| PRIV-IND-003 | Toimialakohtaiset ehdotukset (palvelunimet, esimerkit) eivät viittaa terveydentilaan tai muihin erityisiin henkilötietoryhmiin. |
| PRIV-IND-004 | Toimialan vaihtaminen ei muuta olemassa olevia tietoja. |
| PRIV-IND-005 | Hoiva-alan valinta ei tee Sujuvastista potilas- tai asiakastietojärjestelmää. Käyttöliittymä sanoo tämän. |

## 6. GPS-pohjainen osoitteeton matkajärjestelmä

Rakenne ja rajapinnat ovat dokumenteissa 03 luku 7, 06 luvut 6 ja 7 sekä
07 luku 9. Ne ovat voimassa. Täydennykset:

### 6.1 Tilakone (laitteessa)

| Tila | Siirtymät | Huomio |
| --- | --- | --- |
| Ei käynnissä | → Käynnissä (käyttäjä aloittaa, lupa myönnetty) | |
| Käynnissä | → Keskeytetty (käyttäjä), → Katkennut (järjestelmä), → Päättynyt | Kertymä päivittyy vain hyväksytyistä pisteistä |
| Keskeytetty | → Käynnissä, → Päättynyt | Keskeytyksen aikaista siirtymää ei lasketa |
| Katkennut | → Käynnissä (jatko), → Päättynyt | Syy: sovellus taustalla, lupa peruttu, laite sammui. Arvo on alaraja. |
| Päättynyt | → Hyväksytty (käyttäjä vahvistaa tai korjaa), → Hylätty | Vasta hyväksytty yhteenveto lähetetään |

### 6.2 Laitteessa ja pilvessä käsiteltävät tiedot

| Tieto | Laite | Pilvi |
| --- | --- | --- |
| Sijaintipisteet (koordinaatit, tarkkuus, aika) | Muistissa mittauksen ajan | **Ei koskaan** |
| Kertynyt matka | Kyllä | Lopputulos |
| Keskeneräisen mittauksen tila sovelluksen uudelleenkäynnistystä varten | Vain kertymä, aikaleimat ja tila. **Ei pisteitä.** | Ei |
| Alku- ja loppuaika minuutin tarkkuudella | Kyllä | Kyllä |
| Menetelmä, laatuluokka, tila | Kyllä | Kyllä |
| Käyttäjän korjaama arvo ja alkuperäinen arvo | Kyllä | Kyllä, molemmat |
| Liitos käyntiin, asiakkaaseen tai erilliseen työmatkaan | Kyllä | Kyllä (tunnisteet) |

### 6.3 Mittauksen säännöt (laskenta laitteessa)

| Asia | Sääntö | Luonne |
| --- | --- | --- |
| Epätarkat pisteet | Piste hylätään, jos ilmoitettu tarkkuus on huonompi kuin raja-arvo | [EHDOTUS] raja-arvo 50 m, kalibroitava kenttätestissä |
| Paikallaan olo | Siirtymä lasketaan vain, jos se ylittää pisteiden tarkkuuden | [EHDOTUS] |
| Epärealistinen hyppy | Piste hylätään, jos laskennallinen nopeus ylittää raja-arvon | [EHDOTUS] 200 km/h |
| Mittauskatko | Katkon ylittävää matkaa ei arvata. Tila Katkennut, laatuluokka heikko. | Sitova |
| Etäisyyden kaava | Isoympyräetäisyys peräkkäisten hyväksyttyjen pisteiden välillä | [EHDOTUS] |
| Korjaus | Käyttäjä voi aina korjata kilometrit. Lähde merkitään korjatuksi. | Sitova (PRIV-DATA-013) |
| Vararatkaisu | Käsin kirjattu kilometrimäärä on aina käytettävissä | Sitova |
| Paikallinen poisto | Pisteet poistetaan muistista mittauksen päättyessä tai hylkäyksessä. Niitä ei kirjoiteta pysyvään tallennukseen, lokiin eikä virheraporttiin. | Sitova (PRIV-DATA-009) |

### 6.4 Selain- ja PWA-ympäristön rajoitukset

| Asia | Havainto | Tila |
| --- | --- | --- |
| Suojattu yhteys ja lupa | Geolocation API toimii vain HTTPS-yhteydellä ja käyttäjän erillisellä luvalla. Luvan kesto riippuu selaimesta. | [VARMENNETTU] MDN, 10.12.2026 |
| Taustalla ja näyttö lukittuna | MDN:n sivut eivät kerro, jatkuvatko päivitykset taustalla. Mobiiliselaimet tyypillisesti keskeyttävät ne. | [AVOIN] Ei vahvistettu virallisesta lähteestä. Testattava laitteilla. |
| Luvan peruutus kesken mittauksen | Mittaus siirtyy tilaan Katkennut | Suunnittelusääntö |
| Verkkoyhteyden katkeaminen | Ei vaikuta mittaukseen. Yhteenveto lähetetään, kun yhteys palaa. | Suunnittelusääntö |
| Laitteen sammuminen | Kertymä säilyy vain, jos tila on tallennettu. Tila Katkennut. | Suunnittelusääntö |
| Akunkulutus | Tarkka paikannus kuluttaa akkua. Mittausväli valitaan kenttätestissä. | [AVOIN] |

**Johtopäätös:** luotettavaa taustamittausta ei voi olettaa nykyisellä
selainpohjaisella frontendillä. Versio 1.0 toimii joko niin, että sovellus
pidetään auki mittauksen ajan, tai käsin kirjaamalla. Luotettava
taustamittaus vaatii todennäköisesti natiivikuoren (OD-A-02). Päätös
tehdään kenttätestin jälkeen vaiheessa PRIV-06.

### 6.5 Verotuksellinen käyttö

Verohallinnon ajopäiväkirjaohjetta ei saatu luettua 10.12.2026 (sivu
palautti virheen 404). Alkuperäisen PRIV-01:n tarkistus (9.12.2026, ohje
päivitetty 29.6.2022) on kirjattu kohtaan OD-L-05: ohje luettelee muun
muassa lähtö- ja päättymispaikan sekä matkamittarin lukemat, joita
Sujuvast ei tallenna.

- GPS-yhteenveto on **yrittäjän oma työkalu kilometrien seurantaan**.
- Sitä ei esitetä verotukseen kelpaavana ajopäiväkirjana käyttöliittymässä,
  raporteissa eikä markkinoinnissa.
- Käyttötarkoitukset erotetaan: oma seuranta, asiakaslaskutus ja
  veroilmoituksen tausta-aineisto. Kolmannen riittävyys on OD-L-05.

## 7. Kuittivarasto

Rakenne on dokumenteissa 03 luku 9, 06 luku 8, 07 luku 10 ja 17 luku 5. Ne
ovat voimassa. Täydennykset ja SEC-COST-01:n vaikutukset:

| Asia | Vaatimus | Luonne |
| --- | --- | --- |
| Tiedostotyypit | JPEG, PNG, PDF. Tyyppi tarkistetaan sisällöstä, ei päätteestä. | Voimassa (03) |
| Kokoraja | Enintään 10 Mt tiedostoa kohden, kuva pienennetään laitteessa ennen lähetystä | [EHDOTUS] |
| Metatiedot | Kuva koodataan uudelleen laitteessa. Palvelin hylkää JPEG-tiedoston, jossa on EXIF-lohko. PDF:n metatietoja ei käsitellä 1.0:ssa. | Voimassa (17 luku 5) |
| Haitalliset tiedostot | Tiedostoa ei koskaan suoriteta eikä renderöidä palvelimella. Lataus pakotetulla `Content-Disposition: attachment` -otsakkeella ja oikealla sisältötyypillä. Haittaohjelmatarkistus on SEC:n päätös (OD-A-11). | [EHDOTUS] |
| Tallennus | Yksityinen S3-säiliö, julkinen pääsy estetty, objektiavain ei sisällä tunnistettavaa tietoa | Voimassa (PRIV-DATA-015) |
| Pääsy | Lyhytikäinen allekirjoitettu osoite vasta käyttöoikeustarkastuksen jälkeen. Voimassaolo minuutteja. | Voimassa |
| Salaus | SSE-KMS. Oma KMS-avain on +1 USD/kk (SEC-COST-01, `02` luku 4). S3 Bucket Keys vähentää KMS-pyyntöjä, vaikutus vahvistamatta. | [AVOIN] Q7, SEC päättää |
| Myyjän nimi ja muu metateksti | Voi olla henkilötieto (yksityinen myyjä). Kenttäsalaus on SEC-V1-05:n päätös. | [AVOIN] |
| Organisaatioeristys | Objektiavaimen etuliite organisaation mukaan ja tietokantarivi, jolla `organization_id`. Pääsy aina rivin kautta. | Voimassa |
| Poisto | Tietokantarivi ja objekti poistetaan samassa toiminnossa toistettavasti. Säiliön versiointi ja varmuuskopiot huomioidaan (15 luku 5). | Voimassa |
| Säilytysaika | Kirjanpitolain 2 luvun 10 §:ää ei saatu luettua Finlexistä 9.12. eikä 10.12.2026. **Säilytysaikaa ei lukita.** | [AVOIN] OD-L-04 |

Kustannusarvio, yksi organisaatio, [EHDOTUS]-tason oletuksin: 30 kuittia
kuukaudessa, 0,5 Mt kappale, on 180 Mt vuodessa. S3-tallennuksen ja
pyyntöjen hinta on tällä määrällä senttejä kuukaudessa. Hintoja ei
tarkistettu tässä työssä (SEC-COST-01 tarkisti vain kryptografiset
palvelut), joten luku on vahvistamaton. Kiinteä kustannus on KMS-avain.

## 8. Tietojen elinkaarimoottori

Dokumentti 15 on voimassa lukua 6 lukuun ottamatta. Tilat lukitaan
yhteiseksi sopimukseksi vaiheessa PRIV-03:

| Tila | Määritelmä | Näkyy käyttäjälle | Mukana raporteissa |
| --- | --- | --- | --- |
| Aktiivinen | Normaali käsittely | Kyllä | Kyllä |
| Arkistoitu | Piilotettu valinnoista. **Ei ole poisto.** | Arkistossa | Kyllä |
| Käsittelyrajoitettu | Säilytetään, ei käsitellä muuten kuin perusteen mukaan (18 artikla) | Merkittynä | Ei |
| Poistettavaksi merkitty | Poisto käynnistetty, toistettava ajo kesken | Ei | Ei |
| Lopullisesti poistettu | Ei tuotantotietokannassa. Varmuuskopioissa niiden kierron loppuun. | Ei | Ei |
| Lakisääteisesti säilytettävä | Asiakasrivi säilyy käsittelyrajoitettuna, ja säilytettävät rivit pysyvät velvoitteen ajan (15 luku 1, 16 luku 4). Täsmällinen rivijoukko: OD-L-07. | Merkittynä | Vain rahamäärät |

Anonymisointi ei ole rivin tila. Dokumentin 15 mukaisesti sitä ei
sovelleta riveihin: käsite koskee vain tietoa, josta tunnistaminen ei ole
mahdollista välillisestikään.

Säännöt:

- Tunnisteen poistaminen riviltä ei ole anonymisointia, jos rivi voidaan
  yhdistää henkilöön käyntiaikojen, matkojen tai muistiinpanojen avulla.
  Termiä anonymisointi ei käytetä tällaisesta tiedosta.
- **Kryptografista poistamista ei käytetä yleisratkaisuna.** Nykyisessä
  rakenteessa KEK on jaettu kaikkien organisaatioiden kesken
  (SEC-COST-01, `02` luku 2.3), joten avaimen hävittäminen ei kohdistu
  yhteen asiakkaaseen tai organisaatioon. Kenttäkohtaisen DEK:n kääreen
  poistaminen on sama asia kuin rivin poistaminen, ja varmuuskopiot
  sisältävät kääreen edelleen. Asia arvioidaan uudelleen vain, jos
  avainhierarkia muuttuu (SEC-COST-01 OPT-07).
- Nimimallin sarakkeet lisätään asiakkaan poistoon ja vientiin ennen
  profiilin käyttöönottoa (luku 5.2 ehto 3).

## 9. Vapaa teksti ja arkaluonteiset tiedot

Dokumentin 12 luvut 5 ja 7 ovat voimassa. Kenttäkohtainen yhteenveto:

| Kenttä | Raja | Salaus | Lokitus | Vienti |
| --- | --- | --- | --- | --- |
| Kutsumanimi | 60 | Kyllä (D9) | Ei koskaan | Asiakkaan vienti, raportit |
| Asiakasmuistiinpano, historia | Nykyinen raja, tarkistetaan PRIV-05:ssä | Kyllä (SEC-V1-05) | Ei koskaan | Vain asiakkaan vienti, ei raportteja |
| Käynnin kuvaus | 500 (OD-A-17) | Kyllä | Ei koskaan | Asiakkaan vienti |
| Palvelun nimi | 60 | Ei | Sallittu | Raportit |
| Palvelun kuvaus | Säilyy sarakkeena | Ei | Ei | Ei Alias-profiilissa |
| Reitin ja paikan nimi | 60 | **Avoin.** Paikan nimi voi tunnistaa asiakkaan kodin (SEC-COST-01, katselmoinnin löydös F6). | Ei koskaan | Matkaraportti |
| Kulun kuvaus | Tarkistetaan PRIV-05:ssä | Kyllä | Ei koskaan | Kuluraportti |
| Kuitin sisältö | Tiedosto | SSE-KMS | Ei koskaan | Erillinen lataus |
| Raporttien tekstit | Ei vapaata tekstiä raporteissa | – | – | – |

Arkaluonteisten tietojen vähentäminen:

- Terveystiedoille, diagnooseille tai henkilötunnukselle ei ole kenttää
  (PRIV-DATA-004).
- Käyttöliittymä näyttää lyhyen ohjeen vapaatekstikentän yhteydessä.
- Ehdotetut palvelunimet ja esimerkit eivät viittaa terveydentilaan.
- Sisältöä ei analysoida automaattisesti.

**Mikään näistä ei takaa, ettei arkaluonteista tietoa tallenneta.**
Pituusraja, toimialavalinta ja varoitus vähentävät riskiä, eivät poista
sitä. Siksi henkilöön liittyvät vapaatekstit vaaditaan salattaviksi
(SEC-V1-05, ei toteutettu) ja suljetaan pois lokeista. Poikkeukset ovat
taulukossa: palvelun nimi on salaamaton ja näkyy raporteissa, ja paikan
ja reitin nimen suojaus on avoin. Sujuvast 1.0 ei ole potilas- eikä terveystietojärjestelmä.
Kirjaamisvelvollisuus hoidetaan toisessa järjestelmässä (OD-L-03).

## 10. Riippuvuudet muihin kehityslinjoihin

### 10.1 Kryptografia (SEC-V1-05, SEC-COST-01)

PRIV ei suunnittele salaustoteutusta. PRIV:n vaatimukset SEC-V1-05:lle:

| Vaatimus | Peruste |
| --- | --- |
| Kutsumanimelle uusi AAD-kenttätunniste. Käytettyjä tunnisteita ei oteta uudelleen käyttöön. | PRIV-DATA-020, D9 |
| Kutsumanimen yksilöllisyys ja haku ilman selväkielistä vertailumuotoa | PRIV-PROF-005 |
| Organisaatiokohtainen scope ja uusi AAD-versio ennen ensimmäistäkään salattua liiketoimintakenttää | `aad.py:31-37`. Tänään scope on ympäristökohtainen (SEC-COST-01, `02` luku 2.3). |
| Päätös paikan ja reitin nimen, kuitin myyjän ja GPS-yhteenvedon suojaustasosta | Luvut 7 ja 9 |
| Nimimallin kenttien salaus ennen profiilin käyttöönottoa | Luku 5.2 |

SEC-COST-01:n tulokset, jotka sitovat tietomallin suunnittelua:

- Kutsumanimen salaus maksaa noin 0,08 USD organisaatiota kohden
  kuukaudessa normaalikäytössä. Kustannus ei ole peruste jättää salaamatta.
- Suunnittelusäännöt R1–R4 (`10` luku 3): näkymäkohtaiset skeemat, yksi
  avaus kirjekuorta kohden, ei SQL-operaatioita salatekstillä, sivutus.
  Näistä seuraa luvun 4.1 MODIFY-muutokset.
- Salatun kutsumanimen lajittelu tehdään sovelluksessa. Dokumentin 03
  ratkaisu (lajittelu sarakkeella `alias_key`) ei ole käytettävissä.

**Lukitsematta jää:** kutsumanimen sarakkeiden nimet, tyypit ja
indeksit, kunnes SEC-V1-05 on määritellyt tallennussopimuksen.

### 10.2 Aurora DSQL

Tarkistettu AWS:n dokumentaatiosta 10.12.2026 (sivut
`working-with-postgresql-compatibility-unsupported-features` ja
`-supported-sql-features`).

| Ominaisuus | PostgreSQL | Aurora DSQL | Sujuvastin migraatiomoottori |
| --- | --- | --- | --- |
| Viiteavaimet, myös yhdistelmä | Tuettu | [VARMENNETTU] tuettu ja valvottu ("checks that related rows exist") | Käytössä (v022) |
| CHECK, NOT NULL | Tuettu | Projektin `docs/aurora_dsql_compatibility.md` (rivit 22–23, 76, 100, 123): CHECK, UNIQUE ja viiteavaimet toimivat `CREATE TABLE` -lauseessa, `ADD CONSTRAINT` vaatii `NOT VALID`. Ei AWS:n 10.12. luetuilla sivuilla. | Käytössä |
| UNIQUE-indeksi | Tuettu | [VARMENNETTU] `CREATE [UNIQUE] INDEX ASYNC` | Käyttää synkronista luontia: muutettava |
| UNIQUE-rajoite taulun luonnissa | Tuettu | [AVOIN] | Käytössä |
| Osittainen indeksi | Tuettu | [AVOIN] | Ei käytetä uusissa tauluissa (OD-A-12) |
| Triggerit | Tuettu | [VARMENNETTU] ei tuettu | Käytössä nykyisissä tauluissa: korvattava sovelluslogiikalla |
| Sekvenssit | Tuettu | [VARMENNETTU] `CREATE SEQUENCE` tuettu. AWS suosittelee UUID-tunnisteita. Identity-sarakkeet projektin DSQL-dokumentin mukaan vain BIGINT ja CACHE-määrityksellä. | Käyttää identity-sarakkeita |
| Sarakekohtaiset oikeudet | Tuettu | [AVOIN]. Sivu: "manages permissions through schema-level grants". | Käytössä (`postgres_permissions.py`) |
| Näkymät, PL/pgSQL-funktiot | Tuettu | [VARMENNETTU] tuettu | Käytössä |
| `TRUNCATE` | Tuettu | [VARMENNETTU] ei tuettu | Testit käyttävät: tarkistettava |
| DDL ja DML samassa transaktiossa | Tuettu | [VARMENNETTU] ei sallittu. Yksi DDL-lause transaktiota kohden. | Migraatiot yhdistävät niitä: jaettava |
| Transaktion rivimäärä | Ei rajaa | [VARMENNETTU] enintään 3 000 muutettua riviä | Suuret poistot ja muunnokset erissä |
| Samanaikaisuus | Lukot | [VARMENNETTU] optimistinen, eristystaso Repeatable Read, ristiriidassa sarjallistusvirhe | `FOR UPDATE` ja `ACCESS EXCLUSIVE` -lukot eivät toimi samoin: uudelleenyritys sovelluksessa |
| Yhteyden kesto | Ei rajaa | [VARMENNETTU] enintään 1 tunti | Ei vaikutusta Lambdassa |

Seuraukset tietomallille:

- Profiilisääntö PRIV-PROF-003 valvotaan **aina palvelukerroksessa**.
  CHECK-rajoite on lisäsuoja, jonka DSQL tukee `CREATE TABLE` -lauseessa (luku 24).
- Massapoistot (organisaation offboarding, säilytysajan poistot) ajetaan
  enintään 3 000 rivin erissä toistettavasti. Tämä on jo dokumentin 15
  periaate.
- Ajastetut työt ovat Lambda-kutsuja, eivät tietokannan taustatöitä.
- Uusi lisäävä migraatio sisältää yhden DDL-lauseen transaktiota kohden,
  jos se halutaan ajaa DSQL:ssä sellaisenaan. Migraatiomoottorin
  DSQL-sovitus ei kuulu PRIV-linjalle.

Päivitys: luku 24 korvaa tämän taulukon CHECK-, UNIQUE- ja osittaisen
indeksin tilat.

Vahvistamattomat kohdat tarkistetaan vaiheessa PRIV-02 AWS:n sivuilta
`create-table-syntax-support`, `create-index-syntax-support`,
`sequences-identity-columns` ja `CHAP_quotas`.

### 10.3 Oikeudelliset lähteet 10.12.2026

| Lähde | Viittaus | Tila |
| --- | --- | --- |
| Asetus (EU) 2016/679 | Artiklat dokumentissa 12 | **Vahvistamatta** EUR-Lexistä (9.12.2026). Ei yritetty uudelleen. |
| Kirjanpitolaki 1336/1997 | 2 luku 10 § | **Vahvistamatta.** Finlex palautti vain sivupohjan 9.12. ja 10.12.2026. |
| Tietosuojalaki 1050/2018 | – | **Vahvistamatta** |
| Verohallinto, ajopäiväkirja | Ohje "Ajoneuvojen kulut" | Vahvistettu 9.12.2026. 10.12.2026 osoite palautti 404. |
| EDPB:n ohjeet, tietosuoja.fi, AWS:n ehdot | README luku 5 | Ennallaan, tarkistettu 9.12.2026 |
| AWS Aurora DSQL | Luku 10.2 | Osin vahvistettu 10.12.2026 |
| MDN Geolocation API | Luku 6.4 | Vahvistettu 10.12.2026 (ei oikeudellinen lähde) |

Yhtään säilytysaikaa tai oikeudellista velvoitetta ei ole lisätty tässä
revisiossa. Tämä suunnitelma ei ole oikeudellinen lausunto.

[AVOIN, vahvistettava asetuksen 2 artiklasta] Suunnittelun lähtökohta:
ei-kaupallinen tai maksuton tarjoaminen ei vapauta GDPR-vaatimuksista, kun ohjelmistoa käytetään ammatillisessa toiminnassa.
Yrittäjä käsittelee asiakkaidensa tietoja elinkeinotoiminnassaan, joten
asetus soveltuu myös pilottikäytössä (OD-L-11).

## 11. Päivitetty vaiheistus

Uudet vaihetunnisteet PRIV-02–PRIV-13 korvaavat dokumentin 09 linjat.
Vanhat vaihekortit (09 luku 5) ovat edelleen käyttökelpoisia sisällöltään
sarakkeessa "Vanhat kortit" mainituin osin.

| Vaihe | Sisältö | Vanhat kortit | Riippuu | PRIV toteuttaa vai määrittelee |
| --- | --- | --- | --- | --- |
| PRIV-02 Data Classification & Processing Inventory | Kenttäkohtainen luokittelu molemmille profiileille. Yhteensopivuustarkistus (09 luku 4). DSQL:n avoimet kohdat. Sopimusten lukitus. | 09 luku 4, DOC-1 osin | SYNC-02, PROFILE-1:n suunnitelma, SEC-V1-05:n sopimukset | Toteuttaa (dokumentaatio) |
| PRIV-03 Data Lifecycle Foundation | Elinkaaritilat, rajoitussarakkeet, asetustaulut, politiikkamalli | DB-3 osin, BE-6 osin | PRIV-02 | Toteuttaa |
| PRIV-04 Privacy-Oriented Data Model Extensions | `client_services`, palvelujen elinkaari, raporttikyselyn ryhmittely tunnisteilla | DB-1 (ilman aliasta), BE-1 osin, BE-5 osin | PRIV-02, PROFILE-1 | Toteuttaa. Alias-sarakkeet: PROFILE. |
| PRIV-05 Free Text & Data Minimization | Pituusrajat, ohjetekstit, lokituskiellot, vientirajaukset | BE-1 validointi, FE osin | PRIV-02 | Toteuttaa backendin, GUI toteuttaa näkymät |
| PRIV-06 GPS Trip Architecture | Paikat, reittipohjat, mittausyhteenvedot, toteutuneet matkat | DB-2, BE-2, BE-3, GPS-1 | PRIV-04, kenttätesti | Toteuttaa tietomallin ja API:n. Mittauksen laitteessa toteuttaa GPS-linja. |
| PRIV-07 Secure Receipt Storage | Kuittien tietomalli, lataus, tarkistus, poisto | DB-3 osin, BE-4, INF-1, FE-5 | PRIV-03, Q7 | Toteuttaa backendin |
| PRIV-08 Retention & Deletion Engine | Säilytysasetukset, ajastetut poistot, poistokirjanpito | BE-7 osin, INF-2, INF-3 | PRIV-03, PRIV-10, SEC-V1-05a ja b, Alias-backend, OD-L-04, OD-L-07 | Toteuttaa |
| PRIV-09 Data Subject Rights | Vienti, oikaisu, rajoitus, poistopyyntö | BE-7 osin, FE-7 | PRIV-08, PRIV-10, SEC-V1-05a ja b, Alias-backend | Toteuttaa |
| PRIV-10 Privacy Audit & Processing Evidence | `privacy_events`, osoitusvelvollisuuden näyttö | DB-4, BE-7 osin | PRIV-03 | Toteuttaa. Turvallisuuslokit: SEC. |
| PRIV-11 AWS Privacy & DPA Readiness | Käsittelyketju, alikäsittelijät, alue, DPA:n tekniset edellytykset | INF-1–3 osin, DOC-1 | PRIV-02 | Määrittelee. Infrastruktuurin toteuttaa infra-vastuu. |
| PRIV-12 Integration & Privacy Testing | Hyväksyntätestit 1.0:n laajuuden AT-testit (luku 26) päivitettyinä, profiilieristyksen testit | ACC-1 | Kaikki edeltävät | Toteuttaa |
| PRIV-13 Privacy Architecture Acceptance Review | Riippumaton kokonaiskatselmus | – | PRIV-12 | Riippumaton katselmoija |

Vanhojen korttien sijoittuminen (yksi omistaja kutakin kohden):

| Vanha sisältö | Uusi omistaja |
| --- | --- |
| BE-1: alias-kentät ja asiakkaan API | PROFILE-1. Poistoa koskevat hyväksyntäehdot kumottu. |
| BE-1: asiakashinta, palvelujen elinkaari | PRIV-04 |
| BE-5: raporttikyselyn ryhmittely | PRIV-04 |
| BE-5: kilometrien lähde-erittely, matkaraportti | PRIV-06 |
| BE-5: taulukkovienti | PRIV-09 |
| BE-6: asetukset, automaattinen kuittaus, `visits.completion_source` | PRIV-03 |
| PM-04: `expenses.driven_trip_id` | PRIV-06 |
| INF-1: S3 ja kuittien avain | PRIV-07 (vaatimukset), infra-vastuu toteuttaa |
| INF-2, INF-3: ajastukset, varmuuskopiot, poistokirjanpito | PRIV-08 (vaatimukset), infra-vastuu toteuttaa |
| DOC-1: viralliset dokumentit | PRIV-11 |
| FE-1–FE-7 | GUI-linja. PRIV toimittaa vaatimukset (07), ei toteuta. |
| Rajoitussarakkeet (`restricted_at` ym.) | PRIV-03 |

Poistuneet vaiheet: DB-5 (vanhan datan muunnos ja aliaksen pakotus) ja
DB-6 (tuhoava migraatio). Alias-sarakkeet ja profiilitunniste siirtyvät
PROFILE-1:lle.

### 11.1 Rakennuskortit

Yhteiset säännöt kaikille korteille: ei muutoksia julkaistuihin
migraatioihin v001–v022, jokaisella uudella taululla `organization_id`
ja yhdistelmäviiteavaimet, käyttöoikeustarkastus palvelukerroksessa
(`docs/security/service-layer-authorization.md`), ei henkilötietoja
lokeissa, testit ajetaan projektin testiajurilla. Tiedostopolut ovat
commitin `1103859` mukaisia ja **tarkistetaan vaiheessa PRIV-02**, koska
SEC-V1-04:n ja frontendin commitoimaton työ ei näy.

#### PRIV-02 – luokittelu, inventaario ja lukitus

| Kohta | Sisältö |
| --- | --- |
| Tavoite | Lukita lähtötilanne ja kenttäkohtainen luokittelu ennen yhtään toteutusta |
| Rajaus | Vain dokumentaatio. Ei koodia, ei migraatioita. |
| Lähtötilanne | Tämä dokumentti, 14 (inventaario), 09 luku 4 (tarkistuslista) |
| Riippuvuudet | SYNC-02 valmis. PROFILE-1:n suunnitelma ja SEC-V1-05:n tallennussopimus luettavissa. |
| Muutettavat tiedostot | `docs/architecture/privacy-redesign/` 03, 06, 08, 14, 18, 20 |
| Tulokset | Kenttäluokittelu profiileittain. Migraationumerot. DSQL:n avoimet kohdat ratkaistu. Vanhentuneet tiedostopolut korjattu. AGENTS.md luettu. |
| Hyväksyntäkriteerit | Jokaisella tietokentällä on käyttötarkoitus, luokka, profiili, salausvaatimus ja säilytysperiaate. Dokumenteissa 03, 06 ja 08 on lukituspäivä ja lähtöcommit. |
| GO/NO-GO | Ehdollinen GO SYNC-02:n jälkeen. Jos SEC-V1-05:n sopimus tai PROFILE-1:n suunnitelma puuttuu, lukitaan vain niistä riippumattomat osat ja loput jäävät avoimiksi. |

#### PRIV-03 – elinkaaren perusta

| Kohta | Sisältö |
| --- | --- |
| Tavoite | Yhteiset elinkaaritilat ja asetukset, joihin PRIV-07–PRIV-10 nojaavat |
| Rajaus | Tilat ja asetustaulut. Ei poistologiikkaa (PRIV-08). |
| Tietokantamuutokset | Lisäävä migraatio: `organization_settings`, `user_settings`, `clients`-taulun rajoitussarakkeet, `visits.completion_source` ja sen kuittaussarake (03 luvut 5.1, 10; 08 PM-06). Ei muutoksia olemassa oleviin riveihin paitsi asetusrivin lisäys organisaatioille. |
| Uudet tiedostot | Repositoryt nykyisen mallin mukaan (yksi funktio tiedostoa kohden hakemistossa `carelog/database/repositories/`), palvelu `carelog/services/`-hakemistoon |
| Muutettavat tiedostot | `postgres_migrate.py` (odotukset), `postgres_permissions.py` (oikeudet). **Yhteisiä tiedostoja: yksi omistaja kerrallaan, sovittava SEC:n kanssa.** |
| API | Asetusten luku ja päivitys (06 luku 9) |
| Käyttöoikeudet | Asetusten muutos vain organisaation ylläpitäjälle |
| Salaus | Ei salattavia kenttiä |
| Samanaikaisuus | Viimeisin kirjoitus voittaa, kuten nykyisissä päivityksissä. Versiosaraketta ei ole suunniteltu (03 luku 10). |
| Serverless | Ei taustaprosesseja. Ajastukset myöhemmin Lambda-kutsuina. |
| Testit | Migraation odotukset, oikeudet, organisaatioeristys (toisen organisaation asetuksia ei voi lukea eikä muuttaa), oletusarvot |
| Regressio | `tests/test_postgres_migrate.py`, `tests/test_postgres_permissions.py`, `tests/test_organization_isolation.py` |
| Hyväksyntäkriteerit | Säilytysasetukset ovat oletuksena pois päältä. Mikään ei poistu automaattisesti. |
| GO/NO-GO | GO, kun PRIV-02 on lukinnut migraationumeron |

#### PRIV-04 – tietomallilaajennukset

| Kohta | Sisältö |
| --- | --- |
| Tavoite | Asiakaskohtainen hinnoittelu, palvelujen elinkaari ja profiiliriippumaton raportointi |
| Rajaus | Ei alias- eikä profiilisarakkeita (PROFILE-1). Ei salausta (SEC-V1-05). |
| Tietokantamuutokset | Lisäävä: `client_services`, `services.default_duration_minutes`, `services.archived_at` (03 luvut 5.2, 5.3). `services.description` säilyy. |
| Muutettavat tiedostot | `select_visit_report_rows.py` (ryhmittely tunnisteilla, nimi haetaan erikseen), `carelog/services/visits.py` (hinnan määräytyminen), palvelujen repositoryt |
| Palvelukerros | Hinnan järjestys: pyyntö, asiakashinta, oletushinta, NULL (03 luku 5.2) |
| Virhetilanteet | Arkistoitu palvelu uudelle käynnille: 409. Tuntematon asiakas tai palvelu toisesta organisaatiosta: 404. |
| Testit | Hinnan järjestys, arkistoidun palvelun esto, raportin summat muuttumattomina ennen ja jälkeen kyselymuutoksen |
| Regressio | `tests/reporting/`, `tests/api/test_reports_api.py`, `tests/test_visits.py` |
| Hyväksyntäkriteerit | Raportit tuottavat samat luvut kuin ennen. Raporttikysely ei lajittele, ryhmittele eikä yhdistä nimisarakkeita. |
| GO/NO-GO | GO PRIV-02:n jälkeen. Raporttimuutos odottaa PROFILE-1:n adapterirajapintaa. |

#### PRIV-05 – vapaa teksti ja minimointi

| Kohta | Sisältö |
| --- | --- |
| Tavoite | Yhtenäiset rajat ja käsittelysäännöt vapaatekstille |
| Rajaus | Validointi, lokituskiellot, vientirajaukset. Ei salausta. |
| Muutettava moduuli | Nykyinen `carelog/services/text_validation.py` laajennetaan. Uutta rinnakkaista moduulia ei luoda. |
| Muutettavat tiedostot | API-skeemat `carelog/api/v1/`, joissa on vapaatekstikenttä |
| Tietosuoja | Vapaatekstiä ei kirjoiteta lokiin, virheilmoitukseen eikä poikkeuksen viestiin |
| Testit | Rajojen ylitys hylätään (422). Lokitesti: virhepolku ei tulosta kentän sisältöä. Vienti ei sisällä muistiinpanoja raporteissa. |
| Hyväksyntäkriteerit | Jokaisella vapaatekstikentällä on raja, ja se on luvun 9 taulukossa |
| GO/NO-GO | GO PRIV-02:n jälkeen |

#### PRIV-06 – GPS-matka-arkkitehtuuri

| Kohta | Sisältö |
| --- | --- |
| Tavoite | Osoitteeton matkojen tietomalli ja yhteenvedon vastaanotto |
| Rajaus | PRIV: taulut, API, tietosuojasäännöt. GPS-linja: mittaus laitteessa. GUI: näkymät. Nykyiset `trips` ja `visit_trip_legs` eivät muutu. |
| Tietokantamuutokset | Lisäävä: `places`, `distance_measurements`, `route_templates`, `route_template_stops`, `driven_trips`, `driven_trip_stops` (03 luvut 6–8) |
| API | 06 luvut 5–7. Pyyntöskeema hylkää tuntemattomat kentät, joten koordinaatteja ei voi lähettää vahingossa. |
| Tietosuoja | PRIV-DATA-009–014. Luvun 6.2 jako on sitova. |
| Virhetilanteet | Katkennut mittaus tallennetaan alarajana. Sama yhteenveto kahdesti: toistoturvallinen avain. |
| Testit | AT-06 (ei koordinaatteja pyynnössä, tietokannassa eikä lokeissa). Skeema hylkää kentät `latitude`, `longitude`, `points`. Korjattu arvo ja alkuperäinen arvo erotettavissa. |
| Hyväksyntäkriteerit | Kenttätesti tehty vähintään kahdella laitteella. Taustamittauksen rajoitus dokumentoitu käyttäjälle. Käsin kirjaus toimii ilman GPS:ää. |
| GO/NO-GO | Tietomalli ja API: GO PRIV-04:n ja päätöksen OD-A-22 jälkeen. Mittaus laitteessa: NO-GO ennen kenttätestiä ja päätöksiä OD-A-02 ja OD-A-23. |

#### PRIV-07 – kuittivarasto

| Kohta | Sisältö |
| --- | --- |
| Tavoite | Kuittien turvallinen tallennus ja elinkaari |
| Tietokantamuutokset | Lisäävä: `receipts` (03 luku 9.2) |
| API | 06 luku 8: latauksen varaus, vahvistus, linkitys kuluun, lataus allekirjoitetulla osoitteella, poisto |
| Salaus | SSE-KMS. Avaimen valinta Q7. |
| Virhetilanteet | Keskeytynyt lataus siivotaan ajastetusti. Tyyppi tai koko ei täsmää: objekti poistetaan, 422. |
| Testit | Toisen organisaation kuittia ei voi hakea. Allekirjoitettu osoite vanhenee. EXIF-lohkollinen JPEG hylätään. Poisto poistaa rivin ja objektin. Kuitin summa ei muuta raportin lukuja (PRIV-DATA-016). |
| GO/NO-GO | **NO-GO**, kunnes Q7, OD-A-11, OD-A-22, OD-L-04 (vähintään periaate) ja AWS-resurssien käyttöönottolupa on annettu |

#### PRIV-08–PRIV-13

Kortit laaditaan vaiheessa PRIV-02, koska ne riippuvat päätöksistä, joita
ei ole tehty: OD-L-04 ja OD-L-07 (PRIV-08, PRIV-09), auditoinnin taso
(PRIV-10), AWS-tilin rakenne (PRIV-11). Sisältö on dokumenteissa 15, 16,
13, 17 ja 10.

## 12. Vastuurajat ja yhteiset rajapinnat

| Linja | Omistaa | Ei omista |
| --- | --- | --- |
| PROFILE | Profiilitunniste ja -sarakkeet, alias-sarakkeiden toteutus, adapterit, profiililuvat, toimialasanasto, profiilikohtainen käyttöliittymälogiikka | Salaus, säilytys, poisto |
| SEC | Autentikaatio, käyttöoikeuksien turvallisuus, kryptografia, AAD, avaimet, tunnistautumistaulut, turvallisuuslokit | Tietomallin liiketoimintasisältö |
| SEC-COST | KMS-kutsujen määrä ja kustannus, suunnittelusäännöt R1–R4 | Toteutus |
| PRIV | Luokittelu, minimointivaatimukset, elinkaari, rekisteröityjen oikeudet, GDPR/DPA:n tekniset vaatimukset, osoitteettoman matkan ja kuittien tietomalli | Profiilimoottori, salaus, GPS-mittaus laitteessa, näkymät |
| GPS | Paikannus, suodatus, etäisyyden laskenta, mittauksen tilakone laitteessa | Tietokantataulut, API |
| GUI | Näkymät, käytettävyys, saavutettavuus, tietosuojaohjeiden esittäminen | Säännöt, joita näkymät toteuttavat |

| Yhteinen rajapinta | Omistaja | Käyttäjät |
| --- | --- | --- |
| Asiakkuusydin (`clients.id`, organisaatio, arkistointi) | PRIV | Kaikki |
| Profiiliadapterin rajapinta | PROFILE | PRIV (vaatimukset PRIV-PROF), GUI |
| Kenttäsalauksen tallennussopimus | SEC (SEC-V1-05) | PROFILE, PRIV |
| `postgres_migrate.py`, `postgres_permissions.py` | Yksi omistaja kerrallaan, järjestys sovitaan SYNC-02:ssa | SEC, PROFILE, PRIV |
| Migraationumerot | Koordinaattori (PRIV-02) | Kaikki |
| API-skeemat `carelog/api/v1/` | Reitin omistava linja | GUI |
| Matkayhteenvedon pyyntöskeema | PRIV | GPS, GUI |
| Elinkaaritilat | PRIV (PRIV-03) | PROFILE, GUI |

Sääntö: jos ominaisuus rakennetaan toisessa linjassa, PRIV toimittaa
vaatimukset ja hyväksyntäkriteerit ja katselmoi tuloksen, mutta ei
toteuta samaa uudelleen.

## 13. Avoimet päätökset

Ratkaistu päätöksillä (dokumentti 11 päivitetty):

| Tunniste | Ratkaisu |
| --- | --- |
| OD-A-04 | `services.description` säilyy (D1) |
| OD-A-15 | Kutsumanimi salataan (D9). Nimet salataan ennen Nimimallin käyttöönottoa. AAD-profiileja ei jäädytetä. |
| OD-A-18 | Vanhoja matkareittejä ei poisteta (D7) |

Uudet avoimet päätökset:

| Tunniste | Kysymys | Päättäjä | Estää |
| --- | --- | --- | --- |
| OD-A-20 | Profiilin tallennus: asiakasrivin sarake vai muu rakenne (luku 5.3) | PROFILE | PRIV-04:n raporttimuutos |
| OD-A-21 | Kutsumanimen tallennussopimus: sarakkeet, yksilöllisyys, haku | SEC (SEC-V1-05) | Alias-backend |
| OD-A-22 | Paikan ja reitin nimen, kuitin myyjän ja GPS-yhteenvedon suojaustaso | SEC, PRIV | PRIV-06, PRIV-07 |
| OD-A-23 | Taustamittaus: selain vai natiivikuori (täydentää OD-A-02) | Omistaja, kenttätestin jälkeen | GPS-mittaus |
| OD-A-24 | Nimimallin auditoinnin taso (luku vai vain muutos) | SEC, PRIV | Nimimallin käyttöönotto |
| OD-A-25 | Miten olemassa olevat kehitys- ja testirivit merkitään profiiliin `name` | PROFILE | PROFILE-1 |
| OD-A-26 | Mitä käynnin DELETE tarkoittaa (luku 22) | Omistaja, PRIV | BE-07 |

Edelleen avoimet oikeudelliset päätökset: OD-L-01–OD-L-13 ennallaan
(dokumentti 11). SEC-COST-01:n avoimet kysymykset Q1–Q10 ovat sen
dokumentissa `10` luku 6.

## 14. Jäljitettävyys: uudet vaatimukset

Täydentää dokumenttia 18. Hyväksyntätila on kaikilla **Suunniteltu**:
yhtäkään ei ole toteutettu.

| Vaatimus | Lähde | Arkkitehtuuripäätös | Vaihe | Testi | Tila |
| --- | --- | --- | --- | --- | --- |
| PRIV-PROF-001 | D1 | Tunnisteet säilyvät | PROFILE-1 | Tunniste ei muutu profiilin vaihdossa | Suunniteltu |
| PRIV-PROF-002 | D9, GDPR 32 art. | Kenttäsalaus | SEC-V1-05 | Tietokannassa ei selväkielistä kutsumanimeä | Suunniteltu |
| PRIV-PROF-003 | D2, GDPR 5(1)(c) | Profiilisääntö palvelussa ja tietokannassa | PROFILE-1 | Alias-rivin nimi- ja osoitesarakkeet NULL, kirjoitus hylätään | Suunniteltu |
| PRIV-PROF-004 | GDPR 25 art. | Näkymäkohtaiset skeemat (SEC-COST R1) | PROFILE-1, PRIV-04 | Alias-vastauksessa ei kenttiä | Suunniteltu |
| PRIV-PROF-005 | D9 | Ei selväkielistä vertailumuotoa | SEC-V1-05 | Kaksoiskappale hylätään (409) | Suunniteltu |
| PRIV-PROF-006 | GDPR 4(1), 4(5) | Ei anonymisointiväitettä | PRIV-05, GUI | Tekstikatselmus | Suunniteltu |
| PRIV-PROF-007 | GDPR 5(1)(c) | Syöttösäännöt | PROFILE-1 | Sääntötestit | Suunniteltu |
| PRIV-PROF-008 | D3 | Palvelinpuolen profiiliportti | PROFILE-1 | Jokainen portin takana oleva kirjoitusreitti (luku 18 kohta 1) hylkää Nimimallin tuotantotilassa | Suunniteltu |
| PRIV-IND-001–005 | D6 | Toimiala on vain sanasto | PROFILE-1 | Toimialan vaihto ei muuta dataa, oikeuksia eikä skeemoja | Suunniteltu |
| Nimimallin ehdot 1–7 | D3, GDPR 32 art. | Luku 5.2 | SEC-V1-05, PRIV-09, PRIV-10, PRIV-13 | Katselmus | Suunniteltu |

## 15. Riippumaton suunnittelukatselmus

Katselmointi tehtiin 10.12.2026 erillisellä, vain lukevalla
katselmoijalla kuudesta näkökulmasta: tietokanta-arkkitehtuuri,
ohjelmistoarkkitehtuuri, tietoturva, GDPR/DPA, serverless ja Aurora DSQL
sekä rinnakkaisten linjojen yhteensopivuus. Tulos kaikista:
**hyväksytty huomautuksin**.

| # | Vakavuus | Löydös | Käsittely |
| --- | --- | --- | --- |
| F1 | HIGH | PM-01 jätettiin voimaan, vaikka se lisää selväkielisen aliaksen | Korjattu: luku 3, 08 PM-01 |
| F2 | HIGH | Nimisarakkeiden `DROP NOT NULL` ja listan lajittelu ilman omistajaa | Korjattu: luku 4.1 |
| F3 | HIGH | 08 luku 7 ja 05 luku 11 poistivat edelleen Nimimallin AAD-kentät | Korjattu: luku 3 ja merkinnät paikan päällä |
| F4 | HIGH | BE-1:n hyväksyntäehto vaati nimikenttien poistumista | Korjattu: luku 3 ja luvun 11 sijoittelutaulukko |
| F5 | HIGH | Dokumentti 02 ilman revisiomerkintää | Korjattu |
| F6–F14 | MEDIUM | Kumoamattomia kohtia dokumenteissa 03, 06, 08, 10, 12, 14 ja 18; orvot ja päällekkäiset vanhat kortit; portit ilman avoimia päätöksiä; elinkaaritilojen ristiriita dokumentin 15 kanssa; lähteettömät oikeudelliset huomiot | Korjattu luvuissa 3, 5, 8, 9, 10 ja 11 |
| F15 | LOW | Sanamuotoja | Korjattu |

**Katselmoinnin jälkeen** dokumenttien 02–18 vanhentuneet kohdat
päivitettiin leipätekstiin. Näitä päivityksiä ei ole katselmoitu
riippumattomasti. SYNC-02:ssa dokumenttien 10, 11 ja 18 vaihetunnisteet
muunnettiin, ja dokumentti 09 merkittiin historialliseksi.

Katselmoija ei voinut tarkistaa: AWS:n, MDN:n ja oikeudellisten lähteiden
sisältöä (ei verkkoa), frontendia, PROFILE-01:tä, SEC-V1-05:tä eikä
AGENTS.md:tä. Dokumentit 13, 16, 17 ja 19 käytiin läpi vain haulla.

# SYNC-02 – yhteensovitus (10.12.2026)

Luvut 16–27 täydentävät revisiota 2. Kaikki niissä oleva on
**suunniteltua**, ellei erikseen sanota "toteutettu". Mitään näistä ei ole
testattu tässä työssä.

## 16. Lähdematriisi

| Lähde | Versio | Todennettu | Merkitys | Puuttuu |
| --- | --- | --- | --- | --- |
| `carelog/api/v1/schemas/clients.py`, `routers/clients.py`, `services/clients.py`, `repositories/update_client.py` | `1103859` | Kirjoituspolku luettu | Profiiliportin tarve (luku 18) | – |
| `carelog/security/aad.py` | `1103859` | AAD v1:n rakenne | Salauksen ennakkoehdot (luku 20) | – |
| `carelog/database/postgres_permissions.py` | `1103859` | Sovellusroolin oikeudet | BE-07, profiilieristys | – |
| `docs/security/service-layer-authorization.md` | 28.11.2026 | Luvut 1–5 | Käyttöoikeusmalli | Osin hyväksymätön [H] |
| `docs/aurora_dsql_compatibility.md` | työpuu | Haetut rivit | DSQL | – |
| `cryptographic-cost-analysis/` 02, 10 | 10.12.2026 | Avaimet, säännöt R1–R4 | Luvut 20–21 | – |
| `privacy-redesign/` 01–20 | revisio 2 | Aiemmin luettu osin ja haettu | Koko yhteensovitus | Dokumentteja 13, 16, 17, 19 ei luettu kokonaan |
| AGENTS.md | – | **Ei luettavissa** (työpuun ulkopuolella) | Projektin säännöt | Koko sisältö |
| PRIV-01R, PROFILE-01 | – | **Ei löydy** tästä työpuusta eikä Git-historiasta | Profiililinja | Koko sisältö |
| SEC-V1-05, Security Layerin ADR:t, uhkamalli, tietoluokitus | – | **Ei löydy** | Kryptografia | Koko sisältö |
| Pääkopion ja muiden työpuiden commitoimattomat muutokset | – | **Ei luettavissa** | Uudemmat päätökset | Koko sisältö |

Koska pakollisia lähteitä puuttuu, tätä yhteensovitusta **ei voida
hyväksyä lopullisesti** (luku 27).

## 17. Omistajuus

| Vaatimus | Vastuullinen omistaja | Toteuttajat |
| --- | --- | --- |
| Tietoluokitus, minimointi, käyttötarkoitukset | PRIV | PROFILE, Backend, GUI |
| Elinkaari, säilytys, poisto, vienti | PRIV | Backend, infra |
| Oikeudellisten päätösten seuranta | PRIV | – |
| Profiilimoottori, profiilien tietomallit, kenttäpolitiikka | PROFILE | Backend, GUI |
| Nimimallin käyttöönottoesto | PROFILE | Backend, SEC katselmoi |
| Toimialakonfiguraatiot | PROFILE | GUI |
| Kryptografia, avaimet, AAD, envelope | SEC | Backend kutsuu rajapintaa |
| Authentication, authorization, organisaatioeristys | SEC | Backend |
| Auditointimekanismin turvallisuus | SEC | PRIV määrittelee tapahtumat |
| KMS-kutsujen määrä (R1–R4) | SEC | Backend, SEC-COST:n mittausmalli |
| Käyntien haku, muokkaus ja raporttisuodattimet | Backend Completion | – |
| GPS-mittaus laitteessa | GPS | GUI |

## 18. Profiiliarkkitehtuurin tarkistus lähdekoodia vasten

**Nykytila [VARMENNETTU]:** asiakkaan kirjoitusreitit ovat `POST /clients`
→ `add_client` → `insert_client` ja `PATCH /clients/{id}` →
`update_client` → `update_client_record`. Tuontia tai muuta
vaihtoehtoista kirjoitusreittiä ei löytynyt `carelog/`-hakemistosta.
Skeemat hylkäävät tuntemattomat kentät (`extra="forbid"`), ja palvelu ja
repository käyttävät sallittujen kenttien luetteloa. Matkatekstien
kirjoitusreitit ovat erillisiä: `add_trip` ja `update_trip`
(`services/trips.py`, mm. `PATCH /trips/{trip_id}`) sekä `save_visit_trip`
(`services/visit_trips.py`).

**Löydös P1 (tuleva mass assignment).** Nimikentät ovat sallittuja
`ClientUpdate`-skeemassa ja repositoryn `ALLOWED_FIELDS`-luettelossa
asiakkaasta riippumatta, eikä sovellusroolilla ole sarakerajausta
`clients`-tauluun. Kun Alias-rivi lisätään samaan tauluun, nykyinen
`PATCH` kirjoittaisi sille nimen ja osoitteen, ellei profiiliporttia
lisätä. `extra="forbid"` ei estä tätä.

**Löydös P2.** `ClientResponse.first_name` ja `last_name` ovat pakollisia
merkkijonoja. Yksikin Alias-rivi rikkoisi `GET /clients` -vastauksen. Sama
koskee kalenteria: `schemas/planning.py` vaatii kentät `client_first_name`
ja `client_last_name`, jotka tulevat kyselyistä `select_week_visits.py` ja
`select_planned_visits.py`. Näiden muutos kuuluu PROFILE-1:lle.

**Löydös P3.** `POST /clients` luo aina Nimimallin asiakkaan. Se on 1.0:n
tuotannossa estettävä palvelinpuolella.

Vaatimukset PROFILE-1:lle (PRIV-PROF-008:n tarkennus):

1. Yksi **palvelukerroksen** profiiliportti, jota kutsuvat `add_client`,
   `update_client`, `add_trip`, `update_trip` ja `save_visit_trip`. Se
   estää jokaisen profiilin, joka ei ole sallittu, myös olemassa olevat
   `name`-rivit. Muutoksessa profiili luetaan tietokantariviltä samassa
   transaktiossa. Luonnissa pyydetty profiili tarkistetaan
   provisiointiluetteloa vastaan. `archive_client` ja `delete_trip` on
   rajattu portin ulkopuolelle, koska ne eivät tallenna uutta sisältöä.
   Niiden käyttöoikeudet pysyvät ennallaan.
2. Tietokantarajoite toisena kerroksena.
3. Sallitut profiilit tulevat palvelimen provisiointitiedosta, jonka
   oletus on vain `alias`. Organisaation ylläpitäjä ei voi lisätä
   profiilia. Puuttuva tai tuntematon arvo estää (fail closed).
4. Sama portti koskee mahdollista myöhempää tuontia ja provisiointia.
5. Matkareitit (`/clients/{id}/trips`, `/trips/{trip_id}`,
   `visit_trip_legs`) hyväksyvät vapaata paikkatekstiä. Alias-tuotannossa
   niiden kirjoitus estetään kokonaan.
6. Profiilia ei vaihdeta `PATCH`-toiminnolla.
7. Käyttöliittymän termi (Kutsumanimi) on esitystapa. Backendin sääntö
   perustuu profiilitunnisteeseen.
8. Profiili ei laajenna käyttöoikeuksia. Roolit pysyvät ennallaan.
9. Raportit ja vienti valitsevat kentät profiilin adapterista.
10. Uusi profiili lisätään uutena adapterina ja kenttäpolitiikkana, ei
    ydinpalvelujen ehtolauseina.

Huomio SEC:lle: koodi rajaa asiakkaan lisäyksen, muokkauksen ja
arkistoinnin adminille (`services/clients.py`).
`docs/security/service-layer-authorization.md` (28.11.) on muokkauksen
osalta vanhentunut.

## 19. Tietoryhmien vaatimusmatriisi

Profiilit: A = Alias, N = Nimimalli. Säilytys ja poisto: "Avoin" tarkoittaa,
että aikaa ei ole päätetty (OD-L-04). Salaus tarkoittaa vaatimusta, ei
toteutusta: nykyisin salataan vain MFA-siemenet.

### 19.1 Tarkoitus, luokitus ja omistus

| Tietoryhmä | Käyttötarkoitus | Luokitus | Profiilit | Tarpeellisuus | Kenttäsalaus | Omistaja |
| --- | --- | --- | --- | --- | --- | --- |
| Kutsumanimi | Asiakkaan tunnistaminen listassa | Henkilötieto (välillinen) | A | Pakollinen | Vaaditaan | PROFILE, SEC |
| Nimimallin henkilötiedot | Tunnistaminen, laskutusaineisto | Henkilötieto | N | Nimi pakollinen | Vaaditaan | PROFILE, SEC |
| Yhteystiedot | Yhteydenpito | Henkilötieto | N | Valinnainen | Vaaditaan | PROFILE, SEC |
| Osoitteet | Käyntiosoite | Henkilötieto | N | Valinnainen | Vaaditaan | PROFILE, SEC |
| Asiakaskohtaiset muistiinpanot | Työn jatkuvuus | Vapaa teksti, voi olla arkaluonteinen | A, N | Valinnainen | Vaaditaan | PRIV, SEC |
| Käyntien muistiinpanot ja historia | Tehdyn työn kirjaus | Vapaa teksti, voi olla arkaluonteinen | A, N | Valinnainen | Vaaditaan | PRIV, SEC |
| Käyntitiedot | Työn suunnittelu ja toteuma | Henkilötieto | A, N | Pakollinen | Vain kuvaus | Backend |
| Työajat | Laskutus ja raportointi | Henkilötieto (työntekijä ja asiakas) | A, N | Pakollinen | Ei | Backend |
| Hinnoittelu ja tulot | Laskutus, tulojen seuranta | Taloustieto | A, N | Pakollinen | Ei | Backend |
| Matkat ja kilometrit | Kustannusseuranta | Henkilötieto (välillinen) | A, N | Valinnainen | Paikkatekstit (N) vaaditaan | PRIV |
| GPS-koordinaatit | Etäisyyden laskenta laitteessa | Sijaintitieto | A, N | Vain muistissa | Ei tallenneta | GPS, PRIV |
| Tallennetut reitit | Toistuvan reitin valinta | Nimi voi tunnistaa | A, N | Valinnainen | Avoin (OD-A-22) | PRIV, SEC |
| Kulut ja kuitit | Kulukirjanpito | Voi sisältää henkilö- ja maksutietoja | A, N | Valinnainen | Kuvaus vaaditaan, tiedosto SSE-KMS | PRIV, SEC |
| Käyttäjätunnukset | Kirjautuminen | Henkilötieto | Kaikki | Pakollinen | SEC-V1-05 päättää | SEC |
| Authentication- ja MFA-tiedot | Tunnistautuminen | Salaisuus | Kaikki | Pakollinen | MFA-siemen salattu (toteutettu), salasanat Argon2id (toteutettu) | SEC |
| Auditointitiedot | Osoitusvelvollisuus, tutkinta | Tunnisteita | Kaikki | Pakollinen | Ei | SEC, PRIV |
| Raportit ja Excel-viennit | Käyttäjän oma raportointi | Johdettu henkilötieto | A, N | Pyynnöstä | Ei tallenneta palvelimelle | Backend, PRIV |
| Varmuuskopiot | Palautuminen | Kaikki edellä | Kaikki | Pakollinen | Levytason salaus ja kenttäsalaus säilyy | Infra, SEC |

### 19.2 Käsittely, elinkaari ja todentaminen

| Tietoryhmä | Käyttöoikeus | Haku ja suodatus | Lokitus | Säilytys / poisto | Testit |
| --- | --- | --- | --- | --- | --- |
| Kutsumanimi | Organisaation jäsenet | Vain sovelluksessa avatuista arvoista | Ei koskaan | Avoin / asiakkaan poisto | Ei selväkielisenä kannassa |
| Nimimallin henkilötiedot | Organisaation jäsenet | Ei SQL:ssä salatulla | Ei koskaan | Avoin / asiakkaan poisto | Salaus, vienti, poisto |
| Yhteystiedot, osoitteet | Organisaation jäsenet, ei listoissa | Ei hakua | Ei koskaan | Avoin / asiakkaan poisto | Listavastaus ei sisällä (R1) |
| Muistiinpanot (molemmat) | Perii käynnin oikeudet | Ei tekstihakua | Ei koskaan | Avoin / ensimmäisenä | Lokitesti, eristys |
| Käyntitiedot, työajat | Worker omat, admin kaikki | Tunniste, päivä, tila | Vain tunnisteet | Avoin / säilytysvelvoite OD-L-07 | Eristys, omistajarajaus |
| Hinnoittelu ja tulot | Kuten käynnit | Summat organisaation sisällä | Ei summia | Avoin / OD-L-07 | Raporttien eheys |
| Matkat ja kilometrit | Perii käynnin oikeudet | Päivä, tunniste | Ei paikkatekstejä | Avoin / OD-L-07 | Eristys, summat |
| GPS-koordinaatit | Vain käyttäjän laite | – | Ei koskaan | Poistetaan mittauksen päättyessä | AT-06 |
| Tallennetut reitit | Organisaation jäsenet | Tunniste | Ei nimiä | Käytön ajan | Eristys |
| Kulut ja kuitit | Worker omat, admin kaikki | Päivä, luokka | Ei sisältöä | Avoin (OD-L-04) | Luku 23 |
| Käyttäjätunnukset, MFA | Käyttäjä itse, rajattu ylläpito | Sähköposti kirjautumisessa | Ei salaisuuksia | Avoin / käyttäjän poisto | Nykyiset turvatestit |
| Auditointitiedot | Vain luku rajatulle roolille | Aika, tapahtuma | Ei sisältöä | Avoin | Sovellus ei voi muuttaa |
| Raportit ja viennit | Kuten lähdetiedot | Suodattimet tunnisteilla | Ei sisältöä | Ei säilytetä | Ei toisen organisaation rivejä, ei kaavainjektiota taulukkoon |
| Varmuuskopiot | Vain palautusrooli | – | Palautus kirjataan | Rajattu kierto | Palautus ja poistojen uudelleenajo |

Kutsumanimi ei ole anonyymi tieto, eikä Alias-malli poista henkilötietojen
käsittelyä. Vapaatekstin arkaluonteisen sisällön riski säilyy.

## 20. Salattujen liiketoimintakenttien ennakkoehdot

**Toteutettu [VARMENNETTU aiemmassa selvityksessä]:** AES-256-GCM,
envelope-rakenne, DEK kenttäarvoa kohden, avainrekisteri, kaksi
KeyPurpose-käyttötarkoitusta, kehitys- ja KMS-provider, reseal ja rewrap.
Salaus on käytössä vain MFA-siemenille. Tuotantokäyttöön hyväksyttyä
provideria ei ole (`startup.py`, `PRODUCTION_APPROVED_PROVIDERS` on tyhjä).

Ennen ensimmäistäkään salattua liiketoimintakenttää:

| # | Ennakkoehto | Omistaja |
| --- | --- | --- |
| K1 | Organisaatiokohtainen crypto scope. Tänään scope on yksi koko ajoympäristölle. | SEC |
| K2 | Uusi AAD-versio, joka sitoo organisaatiotunnisteen valtuutetulta toimijalta (`aad.py` edellyttää tätä). Versio 1 säilyy luettavana MFA-siemenille. | SEC |
| K3 | AAD sitoo tietueen ja kentän tunnisteen. v1 sisältää tietuetunnisteen, joten uuden rivin tunniste on saatava **ennen** salausta (identity-arvo syntyy nyt vasta lisäyksessä). | SEC, Backend |
| K4 | Päätös revision tarkkuudesta (rivi vai kenttä) ja samanaikaisen muutoksen hallinta | SEC |
| K5 | AAD ei sido muuttuvia suhteita (esim. käynnin asiakasta), jotta asiakkaan vaihto ei vaadi uudelleensalausta | SEC |
| K6 | Hyväksytty tuotantoprovider ja IAM-politiikat | SEC, infra |
| K7 | Avainten rotaation ja palautuksen suunnitelma (Q1, Q3, Q4) | SEC |
| K8 | Yksilöllisyys- ja hakuratkaisu erillisellä turvallisuusarviolla. Determinististä salausta tai sokkoindeksiä ei oteta käyttöön ilman sitä. | SEC |
| K9 | Uusi AAD-kenttätunniste kutsumanimelle (`aad.py`:n `APPROVED_FIELDS` ei sisällä sitä) | SEC |

K1–K5, K8 ja K9 ovat SEC-V1-05a:n hyväksymisehtoja. K6 (tuotantoprovider
ja IAM) ja K7 (rotaatio ja palautus) suunnitellaan siinä, mutta ne ovat
**tuotantoportin** ehtoja, koska toteutus tarvitsee AWS-perustan.

[EHDOTUS] Profiilitunnistetta ei sidota AAD:hen: resurssi- ja
kenttätunnisteet erottavat jo kentät, ja profiilin vaihto pakottaisi
sinetöimään kaiken uudelleen.

Vastuut eivät korvaa toisiaan: KMS Encryption Context rajaa DEK:n avaamisen
ja näkyy auditoinnissa, sovellustason AAD sitoo salatekstin paikkaansa, ja
authorization päättää, kuka saa pyytää avaamista. **Yhteisellä
KMS-avaimella sovellusrooli voi teknisesti avata minkä tahansa
organisaation DEK:n, jos koodi antaa väärän scopen.** Organisaatioeristys
nojaa silloin authorization-kerrokseen ja testeihin. Organisaatioiden
välinen purku on testattava hylkääväksi.

## 21. AWS-avaintenhallinnan vaihtoehdot

Hinnat tarkistettu AWS:n sivuilta 10.12.2026: KMS-avain 1 USD/kk,
automaattisen tai pyydetyn kierron ensimmäinen ja toinen kerta +1 USD/kk
kumpikin, 20 000 ilmaista pyyntöä kuukaudessa tiliä kohden, 100 000 avainta
aluetta kohden, Parameter Storen standard-parametrit ja normaali
läpäisykyky maksutta. Pyyntöhinta 0,03 USD / 10 000 näkyi sivulla vain
S3-esimerkissä (SEC-COST-01 käytti samaa hintaa alueelle eu-north-1).

| Vaihtoehto | Eristys | Vuodon vaikutusalue | Politiikat ja muisti | Palautuminen, skaalaus | Muutostarve |
| --- | --- | --- | --- | --- | --- |
| A. KMS, 2 käyttötarkoitusavainta | Looginen (scope, AAD) | Roolin vuoto: kaikki organisaatiot | Yksinkertaiset. KEK ei poistu KMS:stä, DEK hetken muistissa. | Hyvä | K1, K2 |
| B. KMS, KEK organisaatiota kohden | Kryptografinen avaimen tasolla, mutta yksi Lambda-rooli näkee kaikki | Avaimen virhe: yksi organisaatio. Roolin vuoto: kaikki. | Avain- ja IAM-politiikat per organisaatio | Mahdollistaa avaimen hävittämisen organisaatiolta | Avainrekisterin ja provisioinnin muutos |
| C. Parameter Store SecureString, sovelluksen KEK | Looginen | KEK selväkielisenä muistissa: kaikki sillä suojattu | IAM parametreille | Kierto ja palautus itse toteutettava | Uusi provider, suurin |
| D. Hybridi: A + HMAC-salaisuudet SSM:ssä | Kuten A | Kuten A | Kuten A | Kuten A | K1–K9, salaisuuksien lataus |
| E. DevKeyProvider | Ei | – | Avain muistissa | Ei palautusta | Vain kehitys ja testi, tuotanto estetty |

**Budjettivaroitus:** A ja D maksavat vuodesta 3 alkaen automaattikierrolla
6 USD/kk pelkistä avaimista, mikä ylittää 5 USD:n tavoitteen (SEC-COST-01:
120–181 %). Epookkikierrolla taso on noin 2,50–3,80 USD. B maksaa jo 10
organisaatiolla 11–33 USD. Kiertomekanismi on päätettävä (Q1).

Kiinteä kustannus, USD/kk (yksi ympäristö; B:ssä yksi KEK organisaatiota
kohden ja yksi yhteinen autentikointiavain):

| Organisaatioita | A ja D, vuosi 1 | A ja D, vuosi 3+ automaattikierrolla | B, vuosi 1 | B, vuosi 3+ automaattikierrolla | C |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 2 | 6 | 2 | 6 | 0 |
| 10 | 2 | 6 | 11 | 33 | 0 |
| 100 | 2 | 6 | 101 | 303 | 0 |
| 1 000 | 2 | 6 | 1 001 | 3 003 | 0 |

Käyttökutsut: pelkkä kutsumanimen salaus on normaalikäytössä noin 0,08 USD
organisaatiota kohden kuukaudessa (noin 27 000 pyyntöä, SEC-COST-01).
Yksinään se olisi ilmaiskiintiön jälkeen noin 0,02 / 0,75 / 8,05 / 81 USD
kuukaudessa 1 / 10 / 100 / 1 000 organisaatiolla. Optimoidut
kokonaispyynnöt (perustaso noin 8 500 pyyntöä organisaatiota kohden
mukana) maksavat noin 0,05 / 1,01 / 10,61 / 106,64 USD. Nimimalli ja raskas käyttö nostavat
lukuja moninkertaisiksi. Arviot, ei mitattuja.

[SUOSITUS, ei lukittu] D 1.0:ssa. Se täyttää lukitut vaatimukset vain, kun
K1–K9 on toteutettu. B jää arvioitavaksi 2.0:n vahvemman eristyksen
tasona. C:tä ei suositella.

**SEC-COST-01:** analyysi on jo tehty. Erillistä uutta vaihetta ei
tarvita: sen avoimet mittaukset (vaihe D) liitetään SEC-V1-05:een ja
AWS-vaiheeseen.

## 22. Backend Completion -riippuvuudet

Tunnisteet BE-01–BE-08 on annettu tehtävänannon luettelon järjestyksessä.
Erillistä BE-suunnitelmaa ei ollut luettavissa. Ne eivät ole samat kuin
vanhat PRIV-BE-1–BE-7.

| Tunniste | Ominaisuus | Voidaanko toteuttaa nyt | Ehto |
| --- | --- | --- | --- |
| BE-01 | Kaikkien asiakkaiden käyntihaku | Kyllä Nimimallin datalla | Vastaus palauttaa asiakastunnisteen, ei nimikenttiä. Ei nimihakua eikä nimilajittelua (R3). Alias-rivit vasta PROFILE-1:n jälkeen. |
| BE-02 | Asiakaskohtainen palvelusuodatus | Kyllä | Suodatus tunnisteilla |
| BE-03 | Kuukausi- ja vuosirajapinnat | Kyllä | Organisaatiorajaus koosteissa, rajattu aikaväli |
| BE-04 | Peruutetut käynnit kalenterissa | Kyllä Nimimallin datalla | Kalenterin nimikentät muuttuvat PROFILE-1:ssä (luku 18, P2) |
| BE-05 | Käyntien laajennettu muokkaus | Osin | Asiakkaan vaihto: K5 ja profiiliportti matkariveille. Samanaikaisuus: rivin lukitus tai ristiriidan käsittely. |
| BE-06 | Toteutuneiden käyntien korjaus | Osin | Auditointi (PRIV-10), vain admin, raporttien eheys |
| BE-07 | Käyntien DELETE | **Ei vielä** | Sovellusroolilla ei ole DELETE-oikeutta `visits`-tauluun. Looginen poisto (peruutus tai mitätöinti) on eri asia kuin GDPR-poisto (PRIV-08). Päätös OD-A-26. |
| BE-08 | Raporttien yhdistetyt suodattimet | Kyllä | Ryhmittely tunnisteilla (PRIV-04) |

Kaikissa: käyttöoikeus tarkistetaan samassa transaktiossa kuin operaatio,
organisaatiorajaus jokaisessa kyselyssä ja koosteessa, ei uusia
nimisarakkeisiin sidottuja kyselyjä.

## 23. Kuittivarasto, GPS ja reitit

| Asia | Tila |
| --- | --- |
| Kuittivarasto | NO-GO. Riippuu avaimesta (Q7), haittaohjelmatarkistuksesta (OD-A-11), säilytyksestä (OD-L-04, OD-L-06) ja AWS-luvasta. Vaatimukset luvussa 7. |
| GPS-mittaus | NO-GO. Riippuu kenttätestistä (OD-A-23) ja OD-A-22:sta. Koordinaatteja ei tallenneta. |
| Tallennetut reitit ja osoitteet | GPS-koordinaattien tallennuskielto **ei** edellytä Nimimallin osoitteiden tai reittitekstien poistoa. Alias-profiilissa osoitteita ei tallenneta. |
| Ulkoiset reittihaut | 1.0:ssa ei lähetetä mitään ulkopuoliselle palvelulle. |
| Google Maps | Hyväksytty linja: ei karttapalveluja (D7). Jos integraatiota halutaan, se on uusi tuotepäätös ja vaatii oman tietosuoja-arvion (osoitteet ja sijainnit kolmannelle osapuolelle, siirrot, ehdot, hinta). |
| Taustamittaus selaimessa | Ei oletettavissa (luku 6.4) |
| Kilometrien eheys | Tallennetaan arvo, lähde ja alkuperäinen arvo |

## 24. Serverless ja Aurora DSQL

| Mekanismi | Luokka | Perusta 10.12.2026 |
| --- | --- | --- |
| CHECK ja UNIQUE `CREATE TABLE` -lauseessa | Yhteensopiva | AWS:n syntaksisivu |
| Osittainen indeksi, `CREATE INDEX ASYNC` | Ehdollisesti: vain asynkronisesti | AWS |
| `SELECT ... FOR UPDATE` | **Vaatii uudelleensuunnittelua** paikoissa, joissa lukon odotukseen luotetaan: tuettu, mutta samanaikaisuus on optimistista ja ristiriita näkyy commitissa | AWS, projektin DSQL-dokumentti |
| `FOR UPDATE SKIP LOCKED` (nopeusrajoitin) | Vahvistamatta | – |
| `LOCK TABLE` (migraatiot v017, v018, v021, v022, v014) | Vahvistamatta, todennäköisesti uusi migraatiosarja | Ei AWS:n sivuilla |
| `SECURITY DEFINER` (migraatiot v013–v022) | **Vahvistamatta.** Käytössä käyttöoikeusrajana. | Ei AWS:n sivuilla |
| Triggerit | Vaatii uudelleensuunnittelua | Ei tuettu |
| Viiteavaimet | Yhteensopiva | AWS |
| Sarakekohtaiset oikeudet, RLS | Vahvistamatta | – |
| Transaktiorajat | Ehdollisesti: 3 000 riviä, 10 MiB, 5 minuuttia, 24 indeksiä taulussa, 1 DDL | AWS:n kiintiösivu |
| Tuntematon commit-tulos | Vaatii uudelleensuunnittelua kirjoituksille, joita ei voi toistaa turvallisesti (idempotenssiavain) | Suunnittelupäätös |
| Lambdan uudelleenkäyttö | Ehdollisesti: ei avoimia avaimia tai organisaatiotilaa pyyntöjen välillä (R2) | Suunnittelupäätös |
| API Gateway, IAM, KMS, S3, Parameter Store | Ei arvioitu toteutusta vasten | Infrastruktuuria ei ole |

Luku 10.2:n CHECK-, UNIQUE- ja osittaisen indeksin "vahvistamaton"-tila on
tämän taulukon mukaan ratkaistu. Pilviympäristölle ei anneta GO-päätöstä.

## 25. Päätökset

### 25.1 Arkkitehtuuripäätökset

| Tunniste | Luokitus | Ehdotus | Päättäjä | Estää |
| --- | --- | --- | --- | --- |
| OD-A-20 profiilin tallennus | Esitetään päätettäväksi | Sarake asiakasrivillä (5.3) | PROFILE | PROFILE-1 |
| OD-A-21 kutsumanimen tallennus | **Estävä** | – (K1–K3, K8, K9) | SEC | Alias-backend |
| OD-A-22 nimien, myyjän ja GPS-yhteenvedon suojaus | Esitetään päätettäväksi | Salataan paikan ja reitin nimi sekä myyjä | SEC | PRIV-06, PRIV-07 |
| OD-A-23 taustamittaus | Avoin, ei estä 1.0:aa | Kenttätesti | Omistaja | GPS |
| OD-A-24 Nimimallin auditointi | Avoin, ei estä 1.0:aa | Luku ja muutos | SEC | Nimimalli |
| OD-A-25 olemassa olevien rivien profiili | Esitetään päätettäväksi | `name` | PROFILE | PROFILE-1 |
| OD-A-26 käynnin DELETE-merkitys (uusi) | Esitetään päätettäväksi | Looginen mitätöinti | Omistaja, PRIV | BE-07 |

Yhtäkään ei ole hyväksytty käyttäjän puolesta. SEC-COST-01:n Q5 on
ratkaistu (D9). D9:stä seuraa, että vähintään kutsumanimen salauksen
tarvitsema osa SEC-V1-05:stä kuuluu 1.0:aan (Q9).

### 25.2 Oikeudelliset päätökset

Kaikki avoimia. Mitään ei voitu vahvistaa ensisijaisesta lähteestä
10.12.2026: Finlex palautti vain sivupohjan, EUR-Lex tyhjän vastauksen,
eikä Verohallinnon ajopäiväkirjaohjetta löytynyt.

| Tunniste | Aihe | Omistaja | Estää |
| --- | --- | --- | --- |
| OD-L-01 | Rekisterinpitäjän ja käsittelijän roolit | Omistaja + juristi | Pilotti |
| OD-L-02 | Käsittelyperusteet | Rekisterinpitäjä | Pilotti |
| OD-L-03 | Terveystiedot muistiinpanoissa | Rekisterinpitäjä + juristi | Pilotti |
| OD-L-04 | Säilytysajat | Rekisterinpitäjä + kirjanpidon asiantuntija | PRIV-08, kuitit |
| OD-L-05 | Matkatiedon riittävyys verotuksessa | Rekisterinpitäjä | Verotuskäyttöön liittyvät väitteet |
| OD-L-06 | Kuitin peittäminen | Rekisterinpitäjä + kirjanpito | PRIV-07 |
| OD-L-07 | Poisto ja säilytysvelvoite | Rekisterinpitäjä + juristi | PRIV-08, PRIV-09 |
| OD-L-08 | Työntekijöiden tiedot | Rekisterinpitäjä | Usean käyttäjän organisaatiot |
| OD-L-09 | Vaikutustenarviointi | Rekisterinpitäjä | Pilotti |
| OD-L-10 | Kansainväliset siirrot | Omistaja + juristi | AWS-tuotanto |
| OD-L-11 | Käsittelysopimus pilotissa | Omistaja + juristi | Pilotti |
| OD-L-12 | Loukkausmenettely | Omistaja | Pilotti |
| OD-L-13 | Kutsumanimiohjeistus | PRIV | Alias-käyttöliittymä |

Lakisääteisiä vaatimuksia ei ole tässä vahvistettu. Viranomaisohjeita
koskevat tiedot ovat 9.12.2026 tarkistuksesta. Turvallisuusvaatimukset
(K1–K9, PRIV-PROF) ovat arkkitehtuurin omia. Tuotepäätökset D1–D10 ovat
käyttäjän. Suunnitelma ei osoita GDPR-yhteensopivuutta. Ei-kaupallisuus ei
sellaisenaan poista asetuksen soveltumista (vahvistettava).

## 26. Yhteinen rakennusjärjestys

Dokumentin 09 vanhat vaiheet on korvattu tällä ja luvulla 11.

| Tunniste | Omistaja | Tavoite ja rajaus | Edeltävät | Rinnakkain | GO/NO-GO |
| --- | --- | --- | --- | --- | --- |
| SEC-V1-04 | SEC | Sisältö ei ole tiedossa tässä työssä | SEC-V1-03 (toteutettu) | – | Ei arvioitavissa |
| BE-01–BE-04, BE-08 | Backend | Haut ja koosteet tunnisteilla (luku 22) | SEC-V1-03 | Kyllä | GO suunnitteluun |
| SEC-V1-05-S | SEC | Salauksen tallennussopimus, vain suunnitelma (K1–K9) | SEC-V1-04:n sisältö selvitetty | PROFILE-1:n suunnittelu | GO suunnitteluun |
| PRIV-02 | PRIV | Luokittelu ja sopimusten lukitus, vain dokumentit | SYNC-02, PROFILE-suunnitelma, SEC-V1-05-S | BE | Ehdollinen GO |
| SEC-V1-05a | SEC | K1–K5, K8, K9 ja kutsumanimen salaus. Ei Nimimallin kenttiä. | PRIV-02, SEC-V1-04 | PROFILE-1:n suunnittelu | NO-GO (suunnitelma puuttuu) |
| SEC-V1-05b | SEC | Muistiinpanojen, historian, käynnin ja kulun kuvauksen salaus | SEC-V1-05a | Alias-frontend | NO-GO |
| PROFILE-1 | PROFILE | Profiiliportti, Alias-adapteri, luku 18 | PRIV-02, OD-A-20, OD-A-21 | PRIV-04 | NO-GO |
| Alias-backend | PROFILE, Backend | Alias-asiakkaan API | SEC-V1-05a, PROFILE-1 | – | NO-GO |
| BE-05–BE-07 | Backend | Muokkaus, korjaus, poisto | K5, PROFILE-1, OD-A-26, PRIV-10 | Osin | NO-GO |
| PRIV-04, PRIV-05 | PRIV | Luku 11.1 | PRIV-02 | Kyllä | GO PRIV-02:n jälkeen |
| Alias-frontend | GUI | Alias-näkymät | Alias-backend | – | NO-GO |
| PRIV-03 | PRIV | Elinkaaren perusta | PRIV-02 | BE | GO PRIV-02:n jälkeen |
| PRIV-08, PRIV-09 | PRIV | Poisto, vienti, rajoitus (myös taulukkovienti) | PRIV-03, PRIV-10, SEC-V1-05a ja b, Alias-backend, OD-L-04, OD-L-07 | – | NO-GO |
| PRIV-10 | PRIV, SEC | Auditointinäyttö | PRIV-03 | Kyllä | NO-GO |
| PRIV-11 + AWS | Infra, SEC, PRIV | IAM, KMS (K6, K7), DSQL-sovitus, Lambda, API Gateway | SEC-V1-05a, OD-L-10 | – | NO-GO |
| PRIV-12, PRIV-13 | PRIV | 1.0:n laajuuden integraatiotestit (ei GPS- eikä kuittitestejä) ja riippumaton hyväksyntä | Kaikki 1.0:n vaiheet | – | NO-GO |
| Tuotantohyväksyntä | Omistaja | Julkaisupäätös | PRIV-13, SEC-V1-05b, K6, K7, OD-L-päätökset | – | NO-GO |
| PRIV-06, GPS | PRIV, GPS | Osoitteettomat matkat | PRIV-04, OD-A-22 | 1.0:n polun ulkopuolella [EHDOTUS] | NO-GO |
| PRIV-07 | PRIV | Kuittivarasto | PRIV-03, Q7, OD-A-11 | 1.0:n polun ulkopuolella [EHDOTUS] | NO-GO |
| Nimimalli | PROFILE, SEC | Luku 5.2 | 1.0 julkaistu | 2.0 | NO-GO |

| Tunniste | Turvallisuusvaatimus | Todentaminen | Hyväksymiskriteeri |
| --- | --- | --- | --- |
| BE-vaiheet | Käyttöoikeus samassa transaktiossa, eristys | Eristys- ja roolitestit | Ei toisen organisaation rivejä, nykyiset testit läpi |
| SEC-V1-05a | K1–K5, K8, K9 | Salaus- ja purkuestotestit sekä vanhan AAD v1:n luettavuus; avainten rotaatio- ja palautustestit kuuluvat tuotantoporttiin (K7); riippumaton katselmointi | Toisen organisaation salateksti ei avaudu, MFA toimii yhä |
| SEC-V1-05b | AAD sitoo organisaation, tietueen ja kentän | Purkuestotesti organisaatioiden välillä, tarkistus ettei selväkielistä sisältöä jää | Muistiinpanot, historia ja kuvaukset vain salattuina |
| PROFILE-1, Alias | Portti palvelinpuolella | Mass assignment -testit jokaiselle reitille | PRIV-PROF-001–008 |
| PRIV-03–PRIV-10 | Ei sisältöä lokeissa, rajatut roolit | Luvun 14 ja dokumentin 10 testit | Vaihekortin ehdot |
| AWS | Vähimmät oikeudet, ei pitkäikäisiä tunnuksia | Testiympäristö erillisellä luvalla | DSQL-kohdat vahvistettu |

**Kriittinen polku 1.0:** SYNC-02:n puutteiden sulkeminen → SEC-V1-05-S →
PRIV-02 → SEC-V1-05a → PROFILE-1 → Alias-backend → SEC-V1-05b ja
PRIV-03/10 → PRIV-08/09 → AWS-sovitus → PRIV-12/13 → tuotantohyväksyntä.
Alias-frontend etenee Alias-backendin jälkeen.

Jos tämä luku ja luku 11 eroavat, tämä on voimassa.

**Yhteisten tiedostojen omistusjärjestys** (`postgres_migrate.py`,
`postgres_permissions.py`, migraatiot) [EHDOTUS]: SEC-V1-04 → PRIV-03 →
PRIV-04 → PROFILE-1 → SEC-V1-05a → PRIV-10 → SEC-V1-05b. Migraationumerot
annetaan tässä suoritusjärjestyksessä.

## 27. SYNC-02:n katselmointi ja hyväksyntä

Riippumaton katselmoija tarkisti luvut 16–26 ja niihin liittyvät
dokumentit lähdekoodia vasten 10.12.2026, vain lukien.

| Kierros | Tulos |
| --- | --- |
| 1 | 6 High (R1–R6), 4 Medium (R7–R9, R11), 3 Low (R10, R12, R13). Neljä näkökulmaa FAIL: kryptografia, authentication ja authorization, profiiliarkkitehtuuri, vaiheriippuvuudet. |
| 2 | R1–R11 ja R13 suljettu, R12 avoin, joitakin Low-jäännöksiä |
| 3 | R1–R13 ja jäännökset suljettu. Kaksi uutta Low-sanamuotoa. |

Kaksi viimeistä Low-sanamuotoa (PRIV-PROF-008 ja luvun 11 PRIV-08-rivi) on
korjattu kierroksen 3 jälkeen, **eikä korjauksia ole katselmoitu**.

Katselmoimatta jäivät AWS:n ja oikeudellisten lähteiden sisältö,
frontend, puuttuvat lähteet (luku 16) ja dokumenttien 01–07 ja 12–17
leipäteksti kokonaisuudessaan.

**SYNC-02:n päätös: NO-GO hyväksynnälle.** Dokumentaatiotyö on tehty, mutta
pakollisia lähteitä (AGENTS.md, PRIV-01R, PROFILE-01, SEC-V1-05, ADR:t,
uhkamalli, tietoluokitus, muiden työpuiden commitoimattomat muutokset) ei
voitu tarkastaa.

## 28. SEC-V1-05 ja X3: yhteinen kriittinen polku (PRIV-GDPR-01R, 14.12.2026)

### 28.1 Mitä on valmiina

- AES-256-GCM (`aead.py`) ja envelope (`envelope.py`): yksi DEK jokaista
  tallennettua arvoa kohden, ei DEK-välimuistia pyyntöjen välillä.
- AAD v2 (111 tavua, `aad.py`), joka sitoo organisaation, asiakkaan,
  profiilityypin ja revision. Hyväksytyt kentät (`APPROVED_FIELDS_V2`):
  - muistiinpano;
  - asiakkaan nimi- ja yhteystietokentät;
  - kutsumanimi;
  - käynnin kuvaus;
  - kulun kuvaus;
  - matkojen paikat;
  - lisäksi kuittien kentät `feature/receipt-storage`-haarassa.
- Key Registry, `business-field`-tarkoitus ja runtime-grantit
  (`key_registry.py`); reseal, rekey ja rewrap (`key_rotation.py`,
  `envelope_reseal.py`).
- Kutsumanimen suojaus ja lookup digest (`alias_nickname_protection.py`)
  sekä alias-palvelu (`alias_clients.py`). Molemmat ovat fail closed.

### 28.2 Mitä käyttöönotosta puuttuu

1. Omistajan päätös: SEC-V1-05 ja X3, eli kirjoitusportti
   `ORGANIZATION_SEALING_ENABLED` avataan ja kutsumanimimalli otetaan
   käyttöön.
2. `alias-lookup-digest` rekisteröidään avaintarkoitukseksi, ja sille luodaan
   KEK. AWS:ssä tämä tarkoittaa uutta KMS-avainta (1 USD/kk/avain/ympäristö),
   joten tarvitaan omistajan hyväksyntä. `business-field`-KEK:n luomista
   AWS:ssä ei ole vahvistettu: UNKNOWN, ja vaatii A:n tarkistuksen ja
   omistajan hyväksynnän.
3. Migraatiot aukottomana jonona: v026 `profile_type` rekisteröidään,
   v027 kutsumanimen tallennus, v028 kuitit, v029 vara ja liiketoimintakenttien
   envelope-sarakkeet. **Numeroita ei lukita**: niistä päätetään vasta, kun
   Security-agentti (C) ja DSQL-agentti (B) ovat yhdessä varmentaneet ne.
   Tässä esitetty järjestys on ehdotus.
4. Palveluiden kytkentä seal- ja open-kutsuihin: muistiinpanot, käynnin
   kuvaus, kulun kuvaus ja matkojen paikat. Kutsumanimi on jo kytketty.
5. Selväkielisten sarakkeiden käyttö estetään. Tuotantodataa ei ole, joten
   olemassa olevaa dataa ei tarvitse salata uudelleen. Selväkieliset
   sarakkeet pakotetaan NULLiksi CHECK-ehdolla (DSQL: NOT VALID + VALIDATE).
   Kehitysdatan käsittely (tyhjennys tai synteettisen datan uudelleenluonti)
   edellyttää omistajan erillistä päätöstä, eikä sitä tehdä tässä vaiheessa.

### 28.3 Kenttäkohtainen linjaus

| Kenttä | Henkilötieto | Ratkaisu 1.0:ssa | Peruste |
| --- | --- | --- | --- |
| Nimimallin `first_name`, `last_name`, `phone`, `email`, osoite | kyllä | **ei kerätä 1.0:ssa**: profiiliportti sallii vain kutsumanimimallin, ja sarakkeet jäävät tyhjiksi | minimointi; Nimimalli tulee aikaisintaan 2.0:ssa |
| `distance_from_home_km` | epäsuora sijainti | säilyy selväkielisenä (numero, välttämätön matkakorvaukselle) | oma riskiarvio: matala |
| Kutsumanimi | pseudonyymi | AAD v2 + blind index (yksilöllisyys organisaatiossa) | valmis |
| `visit_notes.content` | voi sisältää terveystietoa | AAD v2, yksi envelope muistiinpanoa kohden | oma vaatimus; GDPR 32 riskiperusteisesti |
| `visit_note_history` | sama | **suositus: 1.0:ssa ei sisältöhistoriaa** (vain `edited_at` ja `edited_by`). Vaihtoehto: kukin versio omana envelopenaan (`RESOURCE_VISIT_NOTE_REVISION`) | minimointi; poisto ja oikaisu yksinkertaistuvat |
| `visits.description` | voi sisältää henkilötietoa | AAD v2 | oma |
| `expenses.description` | voi sisältää | siirtyy kuittien details-envelopeen (`EXPENSE_RECEIPT_DETAILS`) | Kuittivarasto |
| Matkojen paikat | sijainti | AAD v2, **yksi envelope** lähtö- ja määränpään paria kohden (uusi kenttä), ei kahta | KMS-säästö |
| `users.email`, `display_name` | käyttäjän omat tiedot | selväkielinen (kirjautumishaku) | sovelluksen toiminnan edellytys |

### 28.4 Vaikutus hakuihin, raportteihin ja vientiin

- Asiakaslista: kutsumanimet puretaan vain näkyvältä sivulta (≤ 50).
  Tarkka haku tehdään blind indexillä; osittaishakua ei ole.
- Raportit: koostetaan SQL:ssä `client_id`:n mukaan, ja kutsumanimi puretaan
  kerran kutakin vastauksessa näkyvää asiakasta kohden (pyynnön sisäinen
  arvo, ei välimuistia pyyntöjen välillä).
- Excel: sama sääntö, rivikatto ja nopeusrajoitus (OPT-10).
- Muistiinpanot puretaan vain avattaessa, ei listauksissa.

### 28.5 KMS-kutsujen minimointi turvallisuudesta tinkimättä

- Yksi envelope tietuetta kohden, jos samaan tietueeseen kuuluvat kentät
  luetaan aina yhdessä. Malli: kuittien details-envelope ja matkan
  paikkapari.
- Puretaan vain näytettävä. Rajatut sivut. Ei pyyntöjen välistä välimuistia.
- KMS-budjettitestit jokaiselle operaatiolle (malli: `ca870d8` ja
  RECEIPT-SEC-01 C7).
- Kustannusmalli: DSQL-COST-01 (KEK 3–4, OPT-02–05).

### 28.6 Lyhin toteutusjärjestys

1. Omistajan päätökset: kohdan 28.2 kohdat 1–2, muistiinpanohistoria ja
   KMS-avaimet.
2. Rekisteröintihaara yhteisestä integraatiopohjasta: v026 → v027 → v028 →
   liiketoimintakenttien envelope-migraatio (numero varmennetaan C:n ja B:n
   kanssa). Lisäksi grantit ja DSQL-baseline-askeleet (B katselmoi).
3. Portin avaus erillisenä commitina; C katselmoi, omistaja hyväksyy.
4. Palveluiden kytkentä kenttä kerrallaan. Jokaiselle KMS-budjettitesti ja
   negatiiviset AAD-testit. Toteuttaja ei katselmoi itse.
5. Selväkielisten sarakkeiden estävät CHECK-ehdot.
6. PG-yhteisajo, DSQL-probet ja CloudShell-mittaus (KMS + DPU).

### 28.7 GDPR ja Sujuvastin oma vaatimus

GDPR 32 edellyttää riskiin nähden asianmukaista turvallisuutta. Se ei vaadi
nimenomaan sovellustason salausta. Liiketoimintakenttien sovellustason
salaus on **Sujuvastin oma, tiukempi vaatimus** ja tuotannon este omistajan
linjauksen mukaan. Organisaatioeristys, pääsynhallinta, TLS ja tallennuksen
salaus ovat riskiperusteisen vaatimuksen perustaso.

### 28.8 1.0:n tietojen minimointi (omistajan hyväksyttäväksi)

Rajaukset ja niiden toteutus:

| Rajaus | Tekninen toimenpide | Organisatorinen toimenpide |
| --- | --- | --- |
| Sujuvast ei ole potilastietojärjestelmä eikä sosiaalihuollon asiakastietojärjestelmä | ei terveys- tai hoitokenttiä; käyttöehdot ja ohjeet | käyttöehdot kieltävät käytön lakisääteisenä asiakasasiakirjana [VERIFY: laki 703/2023 ja sen asiakastietojärjestelmävaatimukset] |
| Erityisten henkilötietoryhmien tarkoituksellista tallentamista ei tueta | ei rakenteisia kenttiä; ohjeteksti muistiinpanokentän yhteydessä (lyhyt, senioriystävällinen) | käyttäjäohje |
| Kutsumanimimalli on ensisijainen | profiiliportti: 1.0-organisaatiot vain alias | – |
| Ei tarpeettomia tunnistetietoja | Nimimallin kentät tyhjinä (CHECK) | – |
| GPS minimoidaan | GPS-01: osoitteeton malli, mittaus vain laitteessa ja vain matkan pituus backendiin | – |
| Vapaatekstin ja kuittien riski | salaus, pääsy vain omistajalle, ei listauspurkua, EXIF-poisto | ohje: älä kirjaa terveystietoja |

Automaattinen terveystietojen tunnistus vapaatekstistä ei ole luotettava,
eikä sitä luvata.

### 28.9 Ehdotettu uusi KMS-avain: `alias-lookup-digest`-KEK

- **Käyttötarkoitus:** salaa (wrap) organisaatiokohtaisen HMAC-avaimen.
  Avaimella lasketaan kutsumanimen hakutiiviste (blind index), joka
  mahdollistaa organisaatiokohtaisen yksilöllisyyden ja tarkan haun ilman
  selväkielistä nimeä tietokannassa.
- **Välttämättömyys nykyisellä arkkitehtuurilla:** `key_registry.py` hylkää
  saman KEK:n käytön useaan tarkoitukseen (`SHARED_KEK_ID_ERROR`), ja
  `alias-lookup-digest` on oma tarkoituksensa (`key_management.py`). Tällä
  rakenteella HMAC-avain tarvitsee oman KEK:n.
- **Vaihtoehdot:**

  | Vaihtoehto | Arvio |
  | --- | --- |
  | (a) Uusi KMS-avain | Suositus. Tarkoitukset pysyvät erillään, ja vaarantumisen vaikutusalue rajautuu |
  | (b) `business-field`-KEK:n yhteiskäyttö | Vaatisi registry-säännön heikentämistä. Ei suositella (turvallisuusportti) |
  | (c) Hakutiiviste ilman KMS:ää (ohjelmistoavain) | Heikompi suojaus, eikä ole linjassa avainhallintamallin kanssa. Ei suositella |
  | (d) Ei hakutiivistettä | Yksilöllisyys ja haku vaatisivat jokaisen nimen purkamisen. KMS-kustannus kasvaa ja OCC-yksilöllisyys katoaa. Ei suositella |

- **Todellinen kustannus** (DSQL-COST-01 ja dokumentti 04-aws-pricing):
  - 1,00 USD/kk avainta kohden kussakin ympäristössä. Esimerkiksi dev ja
    tuotanto = 2 USD/kk.
  - Automaattinen tai pyydetty kierto lisää 1 USD/kk ensimmäisestä ja
    toisesta kierrosta, eli enintään 3 USD/kk/avain/ympäristö.
  - Pyynnöt 0,03 USD / 10 000. Hakutiivisteen avain puretaan kerran
    tarvitsevaa pyyntöä kohden, ja määrä mahtuu tilin 20 000 pyynnön
    kuukausittaiseen ilmaiskiintiöön pienillä käyttäjämäärillä.
- **Tila:** ei luotu. Luonti vaatii omistajan hyväksynnän (P10) ja A:n
  AWS-muutoksen.

### 28.10 Kutsumanimen yksilöllisyys samanaikaisissa kirjoituksissa

- Tietokantatakuu on `UNIQUE (organization_id, alias_lookup_digest_hex)`:
  PostgreSQL:ssä unique-rajoite, DSQL:ssä `CREATE UNIQUE INDEX ASYNC`
  (`alias_storage_candidate.py`). Tarkistusta ei tehdä pelkästään
  sovelluksessa ennen kirjoitusta, koska se ei kestä kilpatilanteita.
- Kaksi samanaikaista luontia tai uudelleennimeämistä samalla nimellä:
  toinen saa 23505:n (PG) tai commit-konfliktin (DSQL 40001 tai
  unique-virhe). 23505 → 409 "Kutsumanimi on jo käytössä". 40001 → rajattu
  uudelleenyritys, joka johtaa 409:ään, jos nimi on varattu.
- Arkistoitu asiakas pitää nimensä varattuna (PROFILE-ALIAS-02-päätös).
- Hakutiivisteen avaimen kierto ei saa rikkoa yksilöllisyyttä. Kierto tehdään
  laskemalla tiiviste uudelleen organisaatio kerrallaan yhdessä
  transaktiossa tai uuden avainversion sarakkeella. Suunnitellaan ennen
  kiertoa.
- Testit:
  - rinnakkaiset luonnit ja uudelleennimeämiset samalla nimellä
    (PostgreSQL + DSQL-probe);
  - normalisointi (alias-unique-v1, Unicode 15.0.0);
  - eri organisaatiot saavat käyttää samaa nimeä.
