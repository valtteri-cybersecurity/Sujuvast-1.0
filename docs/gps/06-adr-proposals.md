# 06 – ADR-ehdotukset

Tila: GPS-ADR-01–10 ovat **Ehdotettu** Sujuvast 1.0:lle. GPS-ADR-11–14
ovat **Sujuvast 2.0:n hyväksymättömiä luonnoksia** (geofencing, GPS-01R).
Niillä ei ole voimaa 1.0:ssa eivätkä ne estä GPS-02–GPS-08:aa.
Hyväksyjä: omistaja; tietosuojaa koskevat lisäksi PRIV, turvallisuutta
koskevat SEC.

Sujuvast 1.0:n sitovat vaatimukset (GPS-01R luku 2): sijaintipisteitä ei
tallenneta pysyvästi eikä lähetetä backendiin, eikä koordinaatteja
kirjoiteta lokeihin, telemetriaan, kaatumisraportteihin tai pysyvään
tallennukseen. Tätä ei poisteta eikä lievennetä.

## GPS-ADR-01 – Laskenta laitteessa, palvelimelle vain yhteenveto

- **Konteksti:** Koordinaatit voivat paljastaa asiakkaiden kodit.
  Pistekohtainen lähetys maksaisi satoja kutsuja matkaa kohden.
- **Päätös:** Moottori ajetaan laitteessa. Backend saa
  `MeasurementCreate`-rungon (PRIV-01 06 luku 6). Pisteitä ei lähetetä,
  tallenneta eikä lokiteta.
- **Seuraukset:** + tietosuoja, + kustannus (2 kutsua/matka), +
  serverless. − palvelin ei voi tarkistaa laskentaa (T1). − kaatuminen
  menettää katkon matkan.
- **Vaihtoehdot:** pisteet palvelimelle (hylätty: PRIV-DATA-009, kustannus);
  pisteet salattuina palvelimelle (hylätty: tarpeeton, oma krypto-
  integraatio, kustannus).

## GPS-ADR-02 – Etäisyyskaava: paikallinen WGS84-approksimaatio

- **Päätös:** M/N-kaarevuussäteet välin keskileveydellä; välit
  ≤ 2 km; Haversine testioraakkeliksi.
- **Perustelu:** Haversinen systemaattinen aliarvio Suomessa 0,1–0,4 %
  (03 taulukko 2.2) poistuu ilman riippuvuutta tai iteraatiota.
- **Vaihtoehdot:** Haversine (yksinkertaisempi, systemaattinen virhe),
  Vincenty (iteratiivinen), geographiclib (riippuvuus).

## GPS-ADR-03 – Alusta: React + Capacitor, selain etualavarana

- **Konteksti:** W3C Geolocation toimittaa päivityksiä vain näkyville
  dokumenteille; service worker ei pääse Geolocationiin.
- **Päätös:** Luotettava taustamittaus Capacitor-kuoressa natiivilla
  sijaintilähteellä (Android FGS `location`, iOS taustasijaintitila).
  Selainversiossa etualamittaus Wake Lockilla, keskeytys `INTERRUPTED`.
- **Vaatii:** OD-A-02 ja OD-A-23 -päätökset, kehittäjätilit, kauppojen
  tietosuojaselosteet.
- **Vaihtoehdot:** pelkkä web/PWA (ei täytä lukitun näytön tapausta),
  natiivi (kaksinkertainen työ).

## GPS-ADR-04 – Ei sijaintia pysyvään tallennukseen; palautus segmentteinä

- **Päätös (sitova 1.0):** Pysyvää sijaintitallennusta ei ole: ei
  koordinaatteja, ei reittipisteitä, ei sijaintihistoriaa, ei määränpäitä.
  Pysyvä tietue = snapshot ilman koordinaatteja. Kaatumisen jälkeen uusi
  segmentti, katkoa ei lasketa, laatu `incomplete`.
- **Vaihtoehto:** viimeisin piste salattuna käyttöjärjestelmän
  avainsäilöön (hylätty 1.0:ssa: sijainti levylle, lisää
  monimutkaisuutta, vähäinen hyöty).

## GPS-ADR-05 – Ei puuttuvien pisteiden arvausta; katkon jänne erikseen

- **Päätös:** `distanceM` sisältää vain hyväksyttyjen pisteiden välit
  katkojen ulkopuolella. `gapChordM` näytetään käyttäjälle alarajana;
  jos käyttäjä käyttää sitä, arvo tallentuu korjattuna.

## GPS-ADR-06 – Laatuluokat ja deterministinen laatumalli

- **Päätös:** PRIV-01:n `good/degraded/incomplete`, ehdot 03 luku 4.
  `degraded`/`incomplete` vaatii katselmoinnin. Ei uusia
  laatukenttiä backendiin.

## GPS-ADR-07 – Konfiguroitavat ja rajatut raja-arvot

- **Päätös:** `MeasurementConfig` oletuksineen ja sallittuine
  alueineen (03 luku 5); validointi käynnistyksessä; lukitus kenttätestin
  jälkeen. Ei etäkonfiguraatiota 1.0:ssa (ei palvelinkutsua, ei
  ominaisuuslippupalvelua).

## GPS-ADR-08 – Puhdas tilakone sivuvaikutuslistalla

- **Päätös:** `transition()` palauttaa tilan ja vaikutukset; idempotentit
  toistot; virheellinen siirtymä ei muuta tilaa (04).

## GPS-ADR-09 – Idempotentti offline-synkronointi

- **Päätös:** `client_measurement_id` (UUID v4 laitteessa) +
  `UNIQUE`-rajoite; lähetysjono eksponentiaalisella viiveellä; matkan
  idempotenssi `uq_driven_trips_visit` ja ehdotettu
  `UNIQUE (organization_id, distance_measurement_id)`.

## GPS-ADR-10 – Moottori ilman riippuvuuksia TypeScriptillä

- **Päätös:** `CareLog-GUI/src/features/measurement/engine/`, ei npm-
  riippuvuuksia, Vitest. Backend ei tarvitse geodesiaa.
- **Huom.:** käyttäjän koodisäännöt (ei regexiä, ei ternäärejä jne.)
  on kirjoitettu Pythonille. Nykyinen frontend noudattaa jo samoja
  periaatteita (eksplisiittiset `if`-lauseet), ja moottori jatkaa samaa
  tyyliä (päätös D-12).

## GPS-ADR-11 – Kohteiden koordinaatit vain laitteessa (Capacitor)

**Sujuvast 2.0 -luonnos, ei hyväksytty. Ei sisälly 1.0:aan.**

- **Konteksti:** Määränpäiden tunnistus vaatii pysyvät keskipisteet.
  Asiakaskohteen koordinaatti on kotihoidon asiakkaan kodin sijainti.
- **Päätös:** Keskipiste ja säde tallennetaan vain käyttäjän
  nimenomaisesta toimesta, vain Capacitor-sovelluksen suojattuun
  tallennukseen, ilman nimeä, ilman tapahtumahistoriaa ja pilvivarmuus-
  kopioinnin ulkopuolelle. Ei backendiin, ei selaimeen.
- **Vaatii:** PRIV:n hyväksynnän (X9), SEC:n katselmoinnin ja DPIA:n.
- **Vaihtoehdot:** palvelinpuolen salaus (hylätty, kumoaisi D7:n),
  päästä päähän -salaus (2.0, SEC), selaimen IndexedDB (hylätty).

## GPS-ADR-12 – Mittaukseen sidottu geofencing, ei käyttöjärjestelmän geofence-rajapintoja

**Sujuvast 2.0 -luonnos, ei hyväksytty. Ei sisälly 1.0:aan.**

- **Päätös:** Tunnistus samoista pisteistä vain aktiivisen mittauksen
  aikana. Ei "aina"-lupaa, ei Play-palveluriippuvuutta, ei jatkuvaa
  valvontaa.
- **Seuraus:** Saapumista ei tunnisteta, jos mittaus ei ole käynnissä.

## GPS-ADR-13 – Hystereesi ja viipymä vääriä tunnistuksia vastaan

**Sujuvast 2.0 -luonnos, ei hyväksytty. Ei sisälly 1.0:aan.**

- **Päätös:** Tarkkuusympyrään perustuva sisällä/ulkona-luokitus,
  poistumismarginaali, viipymäehdot ja monitulkintaisuuden
  ilmoittaminen arvaamisen sijaan (09 luku 4).

## GPS-ADR-14 – Tunnistus ei koskaan hyväksy mitään automaattisesti

**Sujuvast 2.0 -luonnos, ei hyväksytty.** Periaate "ei automaattista
käyntien, työaikojen tai matkakorvausten hyväksyntää" pätee kuitenkin
jo 1.0:ssa (GPS-01R luku 4).

- **Päätös:** Geofence-tapahtumat tuottavat vain ilmoituksia ja
  ehdotuksia (pysähdyslista, matkan lopetus). Ei käyntien kuittausta, ei
  työaikoja, ei aikojen esitäyttöä, ei automaattista lopetusta.
