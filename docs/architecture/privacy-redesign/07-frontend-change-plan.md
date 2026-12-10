# 07 – Frontendin muutossuunnitelma

> **Päivitetty, revisio 2 (10.12.2026):** nykyinen henkilöasiakasrakenne
> säilyy Nimimallina ja Alias-malli rakennetaan rinnalle. Muutokset:
> `20-revision-2-profile-architecture.md`. Ristiriidassa dokumentti 20 on
> voimassa.

Laadittu 10.12.2026. Perustuu `development`-haaran commitiin `00c1f90`
(`CareLog-GUI/`). Polut ovat suhteessa hakemistoon `CareLog-GUI/src/`.
API-sopimukset ovat dokumentissa 06.

## 1. Lähtökohdat

- Hyväksytty visuaalinen ilme, komponentit ja tyylit säilyvät. Tämä
  suunnitelma ei muuta CSS-tiedostoja muuten kuin uusien näkymien osalta.
- Hyväksytyt käyttöliittymäsäännöt säilyvät: "Kirjaa matka" on oletuksena
  valittuna ja reittivalinnat avautuvat siitä; Lisävalinnat sisältää
  kuitin; Kotikäynti on ensimmäinen ja oletusreitti; kilometrit
  tallentuvat vain, kun käyttäjä vahvistaa käynnin; näkymät ovat tiiviitä
  ilman selittäviä tekstejä.
- Päivittäinen työ ja tietosuojan hallinta ovat eri paikoissa.
  Tietosuojatoiminnot ovat vain Asetusten alla ja näkyvät vain
  ylläpitäjälle.
- Uusia näkymiä tehdään vain niille toiminnoille, jotka tässä on lueteltu.

## 2. Yhteiset muutokset (PRIV-FE-1)

Tämä vaihe tehdään ensin. Se muuttaa tyypit, gatewayn ja esikatseludatan
uuteen malliin, jotta muut frontend-vaiheet voivat edetä rinnakkain.

### 2.1 `types/visit.ts`

Tämän dokumentin muutokset koskevat Alias-profiilin näkymiä. Nimimallin
nykyisiä tyyppejä ja komponentteja ei poisteta: sanat "ei käytössä"
tarkoittavat, ettei Alias-näkymä käytä niitä.

| Nykyinen | Muutos |
| --- | --- |
| `ClientOption.name` | → `alias` |
| `ClientOption.travel`, `ClientTravel` | Ei käytössä Alias-näkymässä |
| `ClientOption.defaultServiceId` | Säilyy, tulee nyt backendistä. Lisätään `defaultRouteTemplateId`. |
| `ServiceOption.defaultDurationMinutes` | Säilyy, tulee nyt backendistä |
| `ErrandPlace` | Ei käytössä Alias-näkymässä. Uusi `Place { id; name; clientId }`. |
| `SavedRouteLeg` | Ei käytössä Alias-näkymässä. Uusi `RouteStop { kind: 'home' \| 'client' \| 'place'; clientId; placeId; label }`. |
| `SavedRoute.legs` | → `stops: RouteStop[]`. Lisätään `distanceKm: string \| null`, `distanceSource: 'gps' \| 'manual' \| null`. `id` on numero, `clientId: number \| null` korvaa kentän `kind`. |
| `RouteLegDraft` | Ei käytössä Alias-näkymässä |
| `RouteSelection.legs`, `places: string[]` | → `stops: RouteStop[]`, `distanceKm: string`, `distanceSource` |
| `RouteSelection.includeReturn` | Säilyy (lisää lopun pysähdykseksi lähtöpaikan) |
| `TripLegRequest`, `VisitTripRequest` | → uusi `VisitTripRequest` (06 luku 7) |
| `PlannedRoute` | → `plannedRouteTemplateId: number \| null` kentässä `PlannedVisitSummary` |
| `PlannedVisitRequest` | Lisätään `planned_route_template_id` |
| `CompletionDraft.receiptName` | → `receipt: ReceiptDraft \| null` (tila, tunniste, esikatselu) |
| `ExtraCostDraft` | Säilyy, tallentuu kuluna |

Uudet tyypit: `Measurement`, `MeasurementState`, `DrivenTrip`,
`TripDistance`, `Receipt`, `OrganizationSettings`, `UserSettings`.

### 2.2 `features/visits/visitGateway.ts`

Ei käytössä Alias-näkymässä: `ErrandSearchQuery`, `ErrandSearchProvider`, `PlaceBook`,
`VisitGateway.errandSearch`, `VisitGateway.places`,
`rememberPlannedRoute`, `loadPlannedRoute`.

Lisätään:

```text
loadPlaces(): Promise<Place[]>
addPlace(name: string, clientId: number | null): Promise<Place>
loadClientRoutes(clientId): Promise<SavedRoute[]>      säilyy, uusi muoto
loadOwnRoutes(): Promise<SavedRoute[]>                 ei enää null
saveVisitTrip(visitId, request): Promise<void>         uusi runko
removeVisitTrip(visitId): Promise<void>
```

Gateway jaetaan toimialueittain uusiin tiedostoihin, jotta vaiheet eivät
muokkaa samaa tiedostoa: `features/clients/clientGateway.ts`,
`features/routes/routeGateway.ts`, `features/trips/tripGateway.ts`,
`features/receipts/receiptGateway.ts`, `features/reports/reportGateway.ts`,
`features/settings/settingsGateway.ts`. Jokaisella on HTTP-toteutus
hakemistossa `api/` ja esikatselutoteutus hakemistossa `mocks/`.

### 2.3 `api/visitApi.ts`

- `ClientRow`: `id`, `alias`, `default_service_id`,
  `default_route_template_id`. `loadOptions` ei yhdistä nimiä Alias-profiilissa.
- `ServiceRow`: lisätään `default_duration_minutes`.
- Alias-polku ei käytä tyyppiä `TripRow` eikä funktiota `toClientRoute`.
  Sen `loadClientRoutes` kutsuu reittiä `/v1/route-templates?client_id=`.
- `loadOwnRoutes` kutsuu reittiä `/v1/route-templates?scope=own`.
- `saveVisitTrip` lähettää uuden rungon.

### 2.4 Esikatseludata

| Tiedosto | Muutos |
| --- | --- |
| `mocks/visitFixtures.ts` | Alias-esikatselusta jätetään pois `errandPlaces` osoitteineen, `examplePositions`, `examplePosition`, `previewPlaces.distanceKm`, `previewErrandSearch`, `travel.area`, osuuskohtaiset `distanceKm` ja `minutes`. Reitit saavat pysähdykset ja yhden kokonaispituuden. Paikkojen nimet ilman asiakkaan nimeä: "Lähikauppa", "Apteekki". |
| `mocks/homeData.ts` | `customerName: 'Hilma Virtanen'` → alias, esim. "Asiakas A". Kenttä nimetään `clientAlias`. |
| `types/home.ts` | `UpcomingVisit.customerName` → `clientAlias` |

### 2.5 Testit

`tests/unit/visitApi.test.ts`, `routeRules.test.ts`,
`VisitRoutes.test.tsx`, `VisitModes.test.tsx`, `VisitPage.test.tsx`,
`productionBuild.test.ts` ja Playwright-testit `gui03bc`, `gui07`,
`gui08` päivitetään uuteen malliin. Uusi testi: tuotantokäännös ei
sisällä merkkijonoja `address`, `latitude`, `longitude`, `first_name`
(laajennus tiedostoon `productionBuild.test.ts`).

## 3. Asiakkaat (PRIV-FE-2)

| Asia | Sisältö |
| --- | --- |
| Nykyinen toteutus | Ei näkymää. Navigaatiossa `customers` merkitty toteuttamattomaksi. Asiakkaat näkyvät vain käyntilomakkeiden valikossa. |
| Uusi näkymä | `features/clients/ClientsPage.tsx`: lista aliaksen mukaan, hakukenttä, "Lisää asiakas", arkistoitujen näyttö. `ClientForm.tsx`: alias, oletuspalvelu. `ClientDetail.tsx`: alias, oletuspalvelu, oletusreitti, asiakashinnat, reitit, arkistointi. |
| Kentät | Alias (ainoa pakollinen), oletuspalvelu, oletusreitti, asiakashinta palveluittain |
| Ei kenttiä | Nimi, osoite, puhelin, sähköposti, syntymäaika, lisätiedot |
| Ohjaus | Aliaskentän alla yksi lyhyt rivi: "Käytä nimitystä, josta tunnistat asiakkaan. Älä kirjoita koko nimeä tai osoitetta." |
| Tyypit | `Client`, `ClientServiceRate` (`types/client.ts`) |
| Gateway | `clientGateway.ts` |
| API | `/clients`, `/clients/{id}`, `/archive`, `/restore`, `/clients/{id}/services` |
| Navigaatio | `navigationConfig.ts`: `customers` → `implemented: true`, polku `/asiakkaat` |
| Testit | `tests/unit/Clients.test.tsx`: lisäys pelkällä aliaksella, päällekkäisen aliaksen virhe (409), muutos, arkistointi. Playwright: asiakkaan lisäys kuudella hyväksytyllä mobiilikoolla. |

## 4. Palvelut (PRIV-FE-2)

| Asia | Sisältö |
| --- | --- |
| Nykyinen toteutus | Ei näkymää. Palvelut vain valikossa. |
| Uusi näkymä | `features/services/ServicesPage.tsx`, `ServiceForm.tsx` |
| Kentät | Nimi, tuntihinta, oletuskesto, arkistointi |
| Piilotettu kenttä | Kuvaus (ei ole ollut käyttöliittymässä) |
| Toimiala | Käyttöönotossa ehdotetaan toimialan mukaisia palvelunimiä (luku 13). Sanasto tiedostossa `features/settings/industryTerms.ts`. |
| API | `/services`, `/services/{id}`, `/archive` |
| Testit | `tests/unit/Services.test.tsx` |

## 5. Pikamerkintä ja Laajanäkymä (PRIV-FE-3)

| Asia | Sisältö |
| --- | --- |
| Nykyinen toteutus | `QuickEntryForm.tsx`, `DetailedEntryForm.tsx`, `visitRules.ts`, `useVisitOptions.ts`. Laajanäkymässä reitin valinta, joka ei tallennu (`rememberPlannedRoute` palauttaa false). |
| Muutokset | Asiakasvalikko näyttää aliaksen. Asiakkaan valinta esitäyttää oletuspalvelun ja hinnan (asiakashinta ensin). Laajanäkymän valittu reittipohja tallentuu kentässä `planned_route_template_id`. Suunnitteluvaiheessa valitaan vain tallennettu reittipohja; vapaasti koottu reitti tallennetaan ensin reittipohjaksi. |
| Ei Alias-näkymässä | Osuuskohtaiset kilometrikentät, asiointihaku |
| Säilyy | "Tallenna käynti" näkyy kokonaan oletustilassa kuudella mobiilikoolla. Tekstit eivät muistuta toteumakirjausta. |
| Tyypit | `PlannedVisitRequest`, `PlanExtras.route` |
| Testit | `VisitModes.test.tsx`, `visitModesRules.test.ts`, `gui03*.spec.ts`, `gui04.spec.ts` |

## 6. Merkitse toteutuneeksi (PRIV-FE-3)

| Asia | Sisältö |
| --- | --- |
| Nykyinen toteutus | `CompleteVisitForm.tsx`, `completionRules.ts`, `TripFields.tsx`, `RouteLegsEditor.tsx`, `ManualRouteEditor.tsx`, `AddPlacePanel.tsx`, `TripRetryPanel.tsx`, `ReceiptField.tsx`, `ExtraCostsEditor.tsx` |
| Reitin valinta | Valikko: asiakkaan reitit (Kotikäynti ensin ja oletuksena), omat reitit, "Muu reitti". Valitun reitin alla yksi rivi: pysähdysten nimet ja kokonaiskilometrit. |
| Kilometrit | Yksi kenttä "Kilometrit yhteensä". Esitäytetään reittipohjan pituudella tai mittauksen tuloksella. Käyttäjä voi korjata. Tyhjä pohja → kenttä tyhjä. |
| GPS | Painike "Mittaa matka" kilometrikentän vieressä (luku 9). Näkyy vain mobiilisovelluksessa. |
| Muu reitti | `ManualRouteEditor.tsx` kirjoitetaan uudelleen: pysähdykset valitaan valikoista (Koti, asiakkaat, paikat), ei osuuskilometrejä. "Lisää paikka" pyytää vain nimen. |
| Ei Alias-näkymässä | `RouteLegsEditor.tsx` (osuusrivit), `AddPlacePanel.tsx`:n hakutila ja osoiterivit, `DistanceLookup`, esimerkkietäisyyksien huomautus |
| Tallennus | Käynti ensin, sitten matka (`PUT /visits/{id}/trip`), kuten nykyisin. `TripRetryPanel` säilyy uudella rungolla. |
| Kuitti | `ReceiptField.tsx` lataa kuitin (luku 10) |
| Lisäkulut | `ExtraCostsEditor.tsx` tallentaa kulut (`POST /expenses` käynnin tunnisteella) |
| Tyypit | `CompletionDraft`, `RouteSelection`, `VisitTripRequest` |
| Testit | `VisitRoutes.test.tsx`, `routeRules.test.ts`, `gui07.spec.ts`, `gui08.spec.ts` |

`routeRules.ts`: Alias-polku ei käytä näitä: `DistanceLookup`, `totalOfSavedLegs`,
`totalOfDraftLegs`, `legsForPlaces`, `savedLegsToDrafts`,
`requestToLegDrafts`, `selectedTripLegs`. Säilyvät muutettuina:
`formatKm`, `kmInput`, `routeTitle`, `routeDetail`, `findSavedRoute`,
`automaticRoute`, `defaultRoutesFirst`, `placeErrors`, `copiedRoute`.
Uudet: `stopsLabel(stops)`, `tripDistanceOf(selection)`.

## 7. Käynnit ja haku (PRIV-FE-4)

| Asia | Sisältö |
| --- | --- |
| Nykyinen toteutus | Ei erillistä käyntilistaa. `PlannedVisitPicker.tsx` valitsee suunnitellun käynnin. Navigaation `search` ja `week` toteuttamatta. |
| Muutokset | Viikkosuunnitelma ja haku ovat Frontend-agentin omia vaiheita. Tämä suunnitelma vaatii niiltä: asiakas näytetään aliaksella (`client_alias`), haku kohdistuu aliakseen ja palvelun nimeen, ei muistiinpanoihin. Automaattisesti kuitatut käynnit merkitään listassa (`completion_source`). |
| API | `/planning/week`, `/clients?q=`, `/clients/{id}/visits` |

## 8. Reitit, Paikat ja Luo matka (PRIV-FE-3)

| Näkymä | Sisältö |
| --- | --- |
| Reitit (`features/routes/RoutesPage.tsx`) | Uusi. Välilehdet: asiakkaan reitit (asiakas valitaan), omat reitit. Rivillä nimi, pysähdykset, kilometrit ja lähde ("mitattu" tai "kirjattu"). Toiminnot: uusi, muokkaa, kopioi, mittaa uudelleen, arkistoi. |
| Reitin muokkaus (`RouteForm.tsx`) | Nimi, pysähdykset valikoista, kokonaiskilometrit. Ei osuuksia. |
| Paikat (`features/routes/PlacesPanel.tsx`) | Uusi, Reitit-näkymän osa. Lista nimistä, lisäys ja nimeäminen. Ei osoitekenttää, ei karttaa, ei hakua ulkoisesta palvelusta. Ohjerivi: "Anna paikalle oma nimi. Älä kirjoita osoitetta." |
| Luo matka (`features/trips/TripPage.tsx`) | Uusi. Päivä, tarkoitus (valikko), reitti tai pysähdykset, kilometrit, mittauspainike. Tallentaa itsenäisen matkan. |
| Navigaatio | `routes` → `/reitit`, `trip` → `/luo-matka` |
| Tyypit | `types/route.ts`, `types/trip.ts` |
| Gatewayt | `routeGateway.ts`, `tripGateway.ts` |
| API | `/places`, `/route-templates`, `/driven-trips`, `/distance-measurements` |
| Testit | `tests/unit/Routes.test.tsx`, `Trip.test.tsx`, Playwright `routes.spec.ts`, `trip.spec.ts` |

## 9. GPS-mittauksen käyttöliittymä (PRIV-GPS-1)

Toimintaperiaate: Aloita mittaus → aja → Lopeta ja tallenna.

| Asia | Sisältö |
| --- | --- |
| Nykyinen toteutus | Ei ole |
| Komponentti | `features/measurement/MeasurementControl.tsx`: yksi painike ja yksi tilarivi |
| Tilat | Ei käynnissä: "Mittaa matka". Käynnissä: kertynyt matka ja "Lopeta ja tallenna". Keskeytynyt: "Mittaus keskeytyi. Tarkista kilometrit." ja kenttä korjaukselle. Lähettämättä: "Tallennetaan, kun yhteys palaa." |
| Ei näytetä | Karttaa, reittiviivaa, nopeutta, koordinaatteja, tarkkuuslukemia |
| Ei kysytä | Pysähdysten merkitsemistä mittauksen aikana |
| Moduuli | `features/measurement/measurementEngine.ts`: laskee matkan kertymän peräkkäisistä sijainneista. Rajapinta `LocationSource` erottaa natiivin toteutuksen. Viimeisin sijainti on vain funktion sulkeumassa. |
| Paikallinen tila | `features/measurement/measurementStore.ts`: tunniste, kertynyt matka, aloitusaika, tila, katkojen määrä (03 luku 7.2). Ei koordinaatteja. |
| Lähetys | `measurementGateway.ts`: `POST /distance-measurements` samalla tunnisteella, kunnes onnistuu |
| Luvat | Sijaintilupa pyydetään vasta, kun käyttäjä painaa "Mittaa matka". Lupaa "aina" ei pyydetä. Mittaus pysyy käynnissä näytön sammuessa näkyvällä ilmoituksella (etualapalvelu), ja se päättyy käyttäjän lopettaessa. |
| Selain | Selainversiossa painiketta ei näytetä. Kilometrit kirjataan käsin tai reittipohjasta. |
| Natiivikuori | Avoin päätös (OD-A-02). Vaatimus: valittu ratkaisu tai liitännäinen ei lähetä sijaintia millekään palvelulle. |
| Testit | Yksikkötestit kertymän laskennalle syötetyillä pisteillä. Testi: tallennettu tila ja lähetetty pyyntö eivät sisällä koordinaatteja (AT-06). Keskeytys, offline ja kaksoislähetys. |

## 10. Kuittivarasto (PRIV-FE-5)

| Asia | Sisältö |
| --- | --- |
| Nykyinen toteutus | `ReceiptField.tsx` näyttää vain valitun tiedoston nimen. Sisältöä ei lueta. |
| Kuitin lisäys | Kuva kamerasta tai tiedosto. Kuva koodataan uudelleen piirtoalustalla (poistaa EXIF-tiedot ja pienentää), lasketaan SHA-256, varataan lataus, ladataan suoraan tallennukseen ja vahvistetaan. |
| Rajaus ja peitto | Ennen tallennusta: rajaa ja peitä suorakulmio. Yksi lisäpainike esikatselussa, ei pakollinen. |
| Kuittivarasto (`features/receipts/ReceiptsPage.tsx`) | Lista: päivä, myyjä, summa, tila (linkitetty tai linkittämätön). Suodatus: linkittämättömät. Toiminnot: avaa, täydennä tiedot, luo kulu kuitista, linkitä kuluun, poista. |
| Kentät | Myyjä, päiväys, summa, luokka |
| Huomautus | Kun kuitin ja kulun summa eroavat: yksi rivi "Kuitin summa eroaa kulusta." |
| Navigaatio | Kuittivarasto avataan Raportit-osion alta ja toteumanäkymän Lisävalinnoista. Uutta päävalikon kohtaa ei lisätä. |
| Tyypit | `types/receipt.ts` |
| Gateway | `receiptGateway.ts` |
| API | `/receipts*`, `/expenses` |
| Testit | `tests/unit/Receipts.test.tsx`: latauksen vaiheet, epäonnistunut lataus, linkitys, summaero. Testi: uudelleenkoodattu JPEG ei sisällä EXIF-lohkoa. |

## 11. Raportit ja Excel-vienti (PRIV-FE-6)

| Asia | Sisältö |
| --- | --- |
| Nykyinen toteutus | Ei näkymää. Etusivun yhteenveto käyttää esikatseludataa. |
| Raportit (`features/reports/ReportsPage.tsx`) | Jakson valinta (viikko, kuukausi, vuosi, oma väli). Osiot: työaika, käynnit, kilometrit (mitatut ja arvioidut erikseen), palvelutulot, kulut, tulos. Asiakas- ja palvelukohtaiset taulukot. |
| Vienti | Painike "Vie Exceliin". Lataa tiedoston suoraan reitiltä `/reports/export`. |
| Asiakkaat | Aliaksella. Rajoitetut asiakkaat eivät näy riveinä. |
| Tyypit | `types/report.ts` |
| Gateway | `reportGateway.ts` |
| Testit | `tests/unit/Reports.test.tsx`. Näytön summat vastaavat rajapinnan arvoja. |

## 12. Asetukset ja tietojen hallinta (PRIV-FE-7)

| Asia | Sisältö |
| --- | --- |
| Nykyinen toteutus | Ei näkymää |
| Asetukset (`features/settings/SettingsPage.tsx`) | Osiot: Oma tili (tekstikoko), Yritys (toimiala luettavana, "Kirjaa matka" oletuksena, automaattinen kuittaus: päällä tai pois ja viive tunteina 1–168), Tiedot ja tietosuoja (vain ylläpitäjä) |
| Ei kenttiä | Kotiosoite, GPS-tarkkuus, mittausväli, karttapalvelu |
| Tiedot ja tietosuoja (`features/settings/DataManagement.tsx`) | Vie omat tiedot. Vie yrityksen tiedot. Säilytysaika. Asiakkaan tiedot: valitse asiakas → vie, rajoita käsittelyä, poista. Tapahtumaloki. Linkki tietosuojaselosteeseen. |
| Poiston vahvistus | Käyttäjä kirjoittaa asiakkaan aliaksen. Näkymä kertoo, mitä poistuu ja mitä säilyy. Tämä on ainoa uusi vahvistusvaihe, ja se on perusteltu peruuttamattomuudella. |
| Sijainti | Tietosuojatoiminnot eivät näy päivittäisissä näkymissä, asiakaslistassa eivätkä käyntilomakkeissa |
| API | `/organization/settings`, `/users/me/settings`, `/privacy/*` |
| Testit | `tests/unit/Settings.test.tsx`, `DataManagement.test.tsx`: työntekijälle osio ei näy, poiston vahvistus vaatii aliaksen |

## 13. Etusivu ja käyttöönotto (PRIV-FE-4)

| Näkymä | Sisältö |
| --- | --- |
| Etusivu (`features/home/`) | Lukittu näkymä. Muutokset: `UpcomingVisitsSection` näyttää aliaksen; yhteenvedot haetaan raporttirajapinnasta; automaattisten kuittausten ilmoitus (hyväksytty poikkeus lukitukseen), josta kuittaus tai korjaus. |
| Käyttöönotto (`features/onboarding/OnboardingPage.tsx`) | Uusi, näytetään kun organisaatiolla ei ole asiakkaita eikä palveluita. Kolme vaihetta: palvelut (toimialan ehdotukset), ensimmäinen asiakas (alias), valmis. Ei osoitteen, kodin sijainnin tai asiakkaan yhteystietojen kysymistä. Yksi rivi: "Sujuvast ei tallenna asiakkaiden nimiä eikä osoitteita." |
| Testit | `HomePage.test.tsx` päivitetään. `Onboarding.test.tsx` uusi. |

## 14. Tiedostot, joita useampi vaihe koskee

| Tiedosto | Sääntö |
| --- | --- |
| `types/visit.ts`, `features/visits/visitGateway.ts`, `api/visitApi.ts`, `mocks/visitFixtures.ts` | Vain PRIV-FE-1 muokkaa. Muut vaiheet luovat omat tiedostonsa. |
| `navigation/navigationConfig.ts`, `app/router.tsx` | Jokainen vaihe lisää oman rivinsä. Yhdistetään integraatiojärjestyksessä (09 luku 7). |
| `styles/*.css` | Uusille näkymille omat tiedostot. Olemassa olevia ei muuteta ilman Frontend-agenttia. |

## 15. Riippuvuus Frontend-agentin työhön

Frontend-agentti rakentaa käyttöliittymää ensin ja logiikkaa myöhemmin.
Tämä suunnitelma ei määrää sen tehtäväjärjestystä. Yhteensopivuustarkistus
(PRIV-02) vertaa tämän dokumentin lukua 2 Frontend-agentin viimeisimpään
tilaan: jos reittien osuusmalli, asiointihaku tai osoitekentät ovat
laajentuneet commitin `00c1f90` jälkeen, luku 2 päivitetään ennen
vaihetta PRIV-FE-1.
