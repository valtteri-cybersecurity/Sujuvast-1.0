# 05 – Alias-mallin ja Nimimallin vertailu

Laadittu 10.12.2026. Lähteet: `docs/architecture/privacy-redesign/`
(03 luku 5.1, 04, 11 OD-A-15, 15 luku 9, 17 luku 6) ja `carelog/security/aad.py`.

**Kumpaakaan profiilia ei ole toteutettu salattuna.** Nimimallin kentät ovat
tietokannassa selväkielisinä, ja Alias-mallin arkkitehtuuria ei ole lukittu.
Kaikki tämän dokumentin luvut ovat arvioita (ESTIMATED). Ne perustuvat
mitattuun primitiiviin: yksi salattu kenttäarvo on yksi KMS-kutsu.

## 1. Profiilit

| | Alias-malli (1.0) | Nimimalli (2.0) |
| --- | --- | --- |
| Asiakkaan tunniste | Kutsumanimi (`alias`), vertailumuoto `alias_key` | Etunimi, sukunimi |
| Yhteystiedot | Ei ole | Puhelin, sähköposti |
| Osoite | Ei ole | Katuosoite, postinumero, paikkakunta |
| Matkat | Rakenteiset pysähdykset, kokonaispituus, lähde `gps` tai `manual` | Vapaatekstinen lähtö- ja kohdepaikka |
| GPS | Vain mittauksen lopputulos, ei sijainteja | Ei ole |
| Vapaatekstit | Käynnin kuvaus, muistiinpano, kulun kuvaus, kuitin myyjä, paikan ja reitin nimi | Käynnin kuvaus, muistiinpano, kulun kuvaus |

Aliaksen kenttäsalaus on avoin päätös OD-A-15. PRIV-01 ehdottaa, ettei
aliasta kenttäsalata, koska lajittelu ja yksilöllisyys tarvitsevat
selväkielisen vertailumuodon. Päätös kuuluu Security-agentille. Tässä
vertailussa lasketaan molemmat: **alias salattuna** ja **alias
selväkielisenä**.

Kutsumanimi ja GPS-mittauksen tulos voivat olla henkilötietoja. Kumpaakaan
ei saa jättää suojaamatta kustannusten perusteella. Luku 5 osoittaa, ettei
kustannus ole peruste: aliaksen salaus maksaa normaalikäytössä noin
0,08 USD organisaatiota kohden kuukaudessa.

## 2. Salattavat kentät ja DEK:t

| Resurssi | Nimimalli | Alias, salattu | Alias, selväkielinen |
| --- | ---: | ---: | ---: |
| Asiakas | 7 (2 pakollista, 5 valinnaista) | 1 | 0 |
| Käynnin kuvaus | 1 | 1 | 1 |
| Muistiinpanon sisältö | 1 | 1 | 1 |
| Kulun kuvaus | 1 | 1 | 1 |
| Tallennettu matka | 2 | 0 | 0 |
| Käynnin matkaosuus | 2 | 0 | 0 |
| Käyttäjäprofiili (sähköposti, näyttönimi) | 2 | 2 | 2 |
| **Liiketoimintakenttiä yhteensä** | **16** | **6** | **5** |
| TOTP-siemen | 1 | 1 | 1 |

Nimimallin 16 kenttää ovat nykyiset hyväksytyt AAD-kentät
(`aad.py:82-103`). Alias-mallin paikan nimi, reitin nimi ja kuitin myyjä
voivat lisätä enintään kolme kenttää, jos ne päätetään salata. Niitä ei
ole laskettu skenaarioihin. Paikan ja reitin nimi voivat tunnistaa
asiakkaan kodin, joten niiden suojaus on Security- ja Privacy-päätös.
Herkkyys: jokainen lisäkenttä maksaa yhden KMS-kutsun luku- tai
kirjoituskertaa kohden.

Jokainen salattu kenttäarvo saa oman DEK:n. DEK:iä syntyy siis:

| Tapahtuma | Nimimalli | Alias, salattu | Alias, selväkielinen |
| --- | ---: | ---: | ---: |
| Asiakkaan luominen | 2–7, keskimäärin 5 | 1 | 0 |
| Käynnin luominen kuvauksella ja muistiinpanolla | 2 | 2 | 2 |
| Käynnin matka, 2 osuutta | 4 | 0 | 0 |
| Muistiinpanon muokkaus (uusi revisio) | 1 | 1 | 1 |

## 3. Toimintokohtainen vertailu

Esimerkkiorganisaatio: 40 asiakasta, 46 käyntiä viikossa, joista 30 eri
asiakkaalle, 2 työntekijää, 14 kuvausta, kuukausiraportissa 52 ryhmää.
Hinta = kutsut × 0,000003 USD.

| Toiminto | Nimimalli | Alias, salattu | Alias, selväkielinen |
| --- | --- | --- | --- |
| Asiakkaan luominen | 5 G = 0,000015 USD | 1 G = 0,000003 USD | 0 |
| Asiakkaan hakeminen | 5 D = 0,000015 USD | 1 D = 0,000003 USD | 0 |
| Asiakaslista, kaikki kentät | 200 D = 0,00060 USD | 40 D = 0,00012 USD | 0 |
| Asiakaslista, vain tunniste | 80 D = 0,00024 USD | 40 D = 0,00012 USD | 0 |
| Viikkokalenteri, suoraan | 152 D = 0,00046 USD | 106 D = 0,00032 USD | 60 D = 0,00018 USD |
| Viikkokalenteri, tarpeellinen | 76 D = 0,00023 USD | 46 D = 0,00014 USD | 16 D = 0,00005 USD |
| Kuukausiraportti, suoraan | 156 D = 0,00047 USD | 104 D = 0,00031 USD | 52 D = 0,00016 USD |
| Tuloraportti, tarpeellinen | 82 D = 0,00025 USD | 42 D = 0,00013 USD | 2 D = 0,00001 USD |
| Kilometriraportti, tarpeellinen | 2 D | 2 D | 2 D |

## 4. KMS-pyynnöt kuukaudessa organisaatiota kohden

Luvut ovat kustannusmallista (`06`, `measurements/cost-model.json`).

| Kuorma | Nimimalli, suoraan | Alias salattu, suoraan | Ero | Nimimalli, optimoitu | Alias salattu, optimoitu | Ero |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Kevyt | 15 388 | 7 574 | −51 % | 5 633 | 3 074 | −45 % |
| Normaali | 180 493 | 94 101 | −48 % | 64 177 | 35 564 | −45 % |
| Raskas | 3 336 777 | 1 888 664 | −43 % | 1 155 388 | 657 148 | −43 % |

| Kuorma | Nimimalli, suoraan | Alias selväkielinen, suoraan | Ero | Nimimalli, optimoitu | Alias selväkielinen, optimoitu | Ero |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Kevyt | 15 388 | 3 706 | −76 % | 5 633 | 844 | −85 % |
| Normaali | 180 493 | 46 579 | −74 % | 64 177 | 8 545 | −87 % |
| Raskas | 3 336 777 | 970 421 | −71 % | 1 155 388 | 166 478 | −86 % |

## 5. Kustannusero

Kiinteä kustannus (2 KMS-avainta) on molemmilla sama. Ero syntyy vain
pyynnöistä.

| Kuorma, optimoitu | Nimimalli USD/org/kk | Alias salattu USD/org/kk | Alias selväkielinen USD/org/kk |
| --- | ---: | ---: | ---: |
| Kevyt | 0,017 | 0,009 | 0,003 |
| Normaali | 0,193 | 0,107 | 0,026 |
| Raskas | 3,47 | 1,97 | 0,50 |

Luvut ovat suuren organisaatiomäärän raja-arvoja, joissa kiinteä kustannus
ja maksuton kiintiö eivät enää näy.

**Arvioitu prosentuaalinen kustannusero:**

| Vertailu | Pyyntökustannus | Kokonaiskustannus, 1 organisaatio, normaali | Kokonaiskustannus, 1 000 organisaatiota, normaali |
| --- | ---: | ---: | ---: |
| Alias salattu vs. Nimimalli | −43…−51 % | −4 % (2,05 vs. 2,14 USD) | −44 % (108,64 vs. 194,47 USD) |
| Alias selväkielinen vs. Nimimalli | −71…−87 % | −6 % (2,00 vs. 2,14 USD) | −86 % (27,58 vs. 194,47 USD) |

## 6. Miksi säästö ei ole kenttämäärän suhteessa

Asiakkaan salattavat kentät vähenevät seitsemästä yhteen (−86 %), mutta
pyynnöt vähenevät vain 43–51 %. Syyt:

1. **Kalenteri hallitsee.** Kalenterin rivi purkaa asiakkaan tunnisteen,
   työntekijän nimen ja kuvauksen. Alias poistaa vain yhden kahdesta
   nimikentästä.
2. **Osoite- ja yhteystietoja luetaan harvoin.** Ne puretaan vain
   asiakkaan omassa näkymässä, joten niiden poistuminen säästää vähän.
3. **Vapaatekstit ovat molemmissa samat.** Muistiinpanot ja kuvaukset
   muodostavat pyynnöistä osan, johon profiili ei vaikuta.
4. **Työntekijän näyttönimi** puretaan molemmissa profiileissa.

Suurin yksittäinen ero syntyy vasta, jos alias jätetään selväkieliseksi.
Silloin asiakaslista ja lomakkeiden valintalistat eivät tee yhtään
KMS-kutsua.

## 7. Tallennustila

Kirjekuoren lisä on noin 260 tavua (`03` luku 6). Normaalikuorman
organisaatio vuodessa:

| | Nimimalli | Alias, salattu | Alias, selväkielinen |
| --- | ---: | ---: | ---: |
| Asiakaskentät | 200 | 40 | 0 |
| Käyntien kuvaukset | 720 | 720 | 720 |
| Muistiinpanot | 2 520 | 2 520 | 2 520 |
| Kulujen kuvaukset | 120 | 120 | 120 |
| Matkaosuuksien tekstit | 4 800 | 0 | 0 |
| **Kirjekuoria vuodessa** | **8 360** | **3 400** | **3 360** |
| Tallennuslisä vuodessa | 2,2 Mt | 0,9 Mt | 0,9 Mt |
| Aurora DSQL, 10 000 organisaatiota, kertymä yhdeltä vuodelta | 7,8 USD/kk | 3,2 USD/kk | 3,1 USD/kk |

Tallennusero on Alias-mallin eduksi noin 59 %, mutta summat ovat pieniä.
Aurora DSQL:n ensimmäinen gigatavu kuukaudessa on maksuton, joten yksi
organisaatio ei maksa tallennuslisästä mitään.

## 8. Molempia profiileja käyttävä ympäristö

Versiossa 2.0 molemmat profiilit käyttävät samaa kryptografista kerrosta:
samat kaksi KMS-avainta, sama kirjekuorirakenne ja sama avainrekisteri.
Profiilin lisääminen ei lisää kiinteää kustannusta. Pyyntökustannus on
profiilien painotettu keskiarvo (`06` skenaario S5).

Molemmat profiilit tarvitsevat omat AAD-kenttätunnisteensa. Käytettyjä
tunnisteita ei saa ottaa uudelleen käyttöön (PRIV-DATA-020), joten aliaksen
salaus vaatisi uuden tunnisteen resurssille `RESOURCE_CLIENT`.

## 9. Johtopäätökset

1. Alias-malli on halvempi, mutta **kustannus ei ole peruste valita
   profiilia**: ero on yhdellä organisaatiolla normaalikäytössä
   optimoituna alle 0,15 USD/kk.
2. Aliaksen salaaminen maksaa normaalikäytössä noin 0,08 USD
   organisaatiota kohden kuukaudessa optimoituna. Päätös OD-A-15 on
   tehtävä tietosuojan ja toiminnallisuuden (lajittelu, yksilöllisyys)
   perusteella, ei hinnan.
3. Jos alias salataan, yksilöllisyys ja haku tarvitsevat avaimellisen
   tiivisteen (sokkoindeksin). Se on kolmas HMAC-salaisuus eikä uusi
   KMS-avain.
4. Nimimallin pyyntökustannus pienenee noin 43 %, jos nimi ja yhteystiedot ryhmitetään
   kahteen kirjekuoreen (`07` OPT-11).
