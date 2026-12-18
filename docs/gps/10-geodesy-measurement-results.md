# 10 – GPS-02 suorituskyky- ja muistimittaus (lopullinen)

Paikallinen dokumentti (gitignoroitu). Mittaus tehtiin 10.12.2026 käyttäjän
terminaalissa, Node v26.14.0, linux x64.

## Menetelmä

- Mittaustiedosto oli väliaikainen `tests/unit/measurement/geodesyPerformance.tmp.test.ts`.
  Se ei kuulu commitiin ja poistettiin tulosten dokumentoinnin jälkeen.
- Ajo: `NODE_OPTIONS=--expose-gc npx --no-install vitest run tests/unit/measurement/geodesyPerformance.tmp.test.ts`
  (CareLog-GUI-hakemistossa). Tulokset kirjoitettiin tiedostoon, koska Vitestin konsolitulostus ei näkynyt.
- 7 toistoa. Jokaisella toistolla: parikutsut 1 000 000 kertaa ja 100 000 pisteen reitti kerran.
- Aikamittaus: `performance.now()`. Pariaika on nettoaika: tyhjän silmukan kulu vähennetty.
- Muistimittaus: GC kaksi kertaa ennen ja jälkeen. Luku on säilyvä heap (heapUsed-delta) GC:n jälkeen.
  Se ei ole huippumuisti. Reittimittauksessa pistetaulukko on elossa vain kutsun aikana.
- Vertailutoteutusta (vanha taulukkopohjainen) ei rekonstruoitu, koska alkuperäistä lähdekoodia ei ole tallessa.
  Vertailua ei esitetä.

## Tulokset

| Mittaus | min | mediaani | max |
| --- | --- | --- | --- |
| Pari, nettoaika µs/kutsu | 0,182 | 0,203 | 0,348 |
| Reitti 100 000 pistettä, ms | 11,48 | 14,82 | 24,31 |
| Pari, säilyvä heap GC:n jälkeen, MB | −0,011 | −0,000 | 0,004 |
| Reitti, säilyvä heap GC:n jälkeen, MB | 0,000 | 0,000 | 0,012 |

Tarkistusluku (checksum) 4370940645276,955 on mukana vain siksi, että laskenta ei optimoidu pois.

## Tulkinta

- Parin laskenta on noin 0,2 µs/kutsu mediaanina. Vaihtelu 7 toiston välillä on noin ±40 % mediaanista.
  Aiemman yksiajon 0,374 µs/kutsu oli siis yksittäinen tulos. Luku ei ole tarkka.
- 100 000 pisteen reitin käsittely on noin 15 ms mediaanina, eli noin 0,15 µs/piste.
  Vaihteluväli on 11–24 ms. Aiemman yksiajon 40 ms ei toistunut.
- Säilyvä heap GC:n jälkeen on kaikilla toistoilla nollan tuntumassa (alle 0,012 MB).
  Se on GC-kohinan suuruusluokkaa. Mittaus ei osoita muistivuotoa.
  Mittaus ei todista huippumuistia, eikä se todista, että muisti pysyy vakiona kaikilla pituuksilla.
- Tilavaativuus on O(1) lukemalla koodia (`pathDistanceM`): kerrallaan säilytetään vain edellinen piste
  sekä kolme kokonaislukusumman skalaaria (kertymä, Kahan-kompensointi). Tätä ei ole mitattu erikseen.

## Rajoitteet

- Mitattu vain desktop-Node-ympäristössä (linux x64). Android- ja iOS-laitteiden JavaScript-moottoria
  ja WebView-ympäristöä ei ole mitattu. Mobiilisuorituskyky on varmentamatta.
- Huippumuistia ei voi mitata luotettavasti pelkällä heapUsed-näytteenotolla kutsujen välissä.
- Vain yksi reittipituus (100 000 pistettä). Pitkien ajojen vaikutusta ei ole mitattu erikseen.
- Ei tilastollista analyysiä yli 7 toiston; vaihtelu on raportoitu min/mediaani/max-arvoina.

## Suhde GPS-01:n kriteereihin (07 luku 4)

- `addFix`-kustannus (≤ 20 µs/piste) on GPS-03:n kriteeri. Parikustannus on tästä selvästi alle, mutta
  varsinainen `addFix` mitataan GPS-03:ssa.
- Snapshot ≤ 2 KiB ja tallennustahti eivät kuulu GPS-02:een.
