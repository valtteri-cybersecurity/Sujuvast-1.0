# 06 – Käyttöskenaariot ja kustannusmalli

Laadittu 10.12.2026. Malli: `measurements/cost_model.py`, tulokset
`measurements/cost-model.json`. Hinnat: `04-aws-pricing.md`, eu-north-1.

Malli on laskentakaava, ei ennuste. Jokainen oletus on nimetty vakio tai
kuormataulukon rivi, ja mallin voi ajaa uudelleen muilla arvoilla.

## 1. Mallin rakenne

```
pyynnöt/kk = organisaatiot × pyynnöt/organisaatio/kk + kylmäkäynnistykset × 2
kustannus  = KMS-avaimet × 1,00 USD
           + max(0, pyynnöt − 20 000) × 0,000003 USD
```

| Vakio | Arvo | Peruste |
| --- | --- | --- |
| KMS-avaimia tuotannossa | 2 | `02` luku 4 |
| Avaimen hinta | 1,00 USD/kk | `04` luku 2 |
| Pyynnön hinta | 0,000003 USD | `04` luku 2 |
| Maksuton kiintiö | 20 000 pyyntöä/kk koko tilille | `04` luku 2 |
| Viikkoja kuukaudessa | 4,35 | |
| Käynneistä kuvaus | 30 % | Oletus |
| Uusista käynneistä muistiinpano | 30 % | Oletus |
| Nimimallin asiakkaan täytettyjä kenttiä | 5 / 7 | Oletus |
| Viikon käynneistä eri asiakkaita | 70 % | Oletus |
| Raporttiryhmiä asiakasta kohden | 1,3 | Oletus |
| Muistiinpanoja näkymässä | 3 | Oletus |
| Nimimalli: käynneistä matka, osuuksia | 50 %, 2 | Oletus |
| Kuluista kuvaus, kuluja näkymässä | 50 %, 10 | Oletus |
| Optimoitu: muokkauksessa muuttuvia kenttiä | 1,5 | Oletus |
| Optimoitu: raporteista näyttää asiakkaan tunnisteen | 50 % | Oletus |
| Sekaympäristön jakauma | 70 % Alias (salattu), 30 % Nimimalli | Oletus |

Operaatiomäärät toimintoa kohden ovat dokumentin `03` luvusta 7.

## 2. Kuormitustasot

Yksi organisaatio, yksi kuukausi.

| | Kevyt | Normaali | Raskas |
| --- | ---: | ---: | ---: |
| Käyttäjiä | 1 | 2 | 5 |
| Aktiivisia asiakkaita | 15 | 40 | 120 |
| Käyntejä | 60 | 200 | 800 |
| Kirjautumisia (MFA) | 20 | 66 | 260 |
| Viikkokalenterin avauksia | 100 | 440 | 2 600 |
| Viikkoyhteenvedon avauksia | 20 | 88 | 520 |
| Kirjauslomakkeen avauksia | 60 | 200 | 800 |
| Suunniteltuja käyntejä listassa | 15 | 50 | 200 |
| Asiakaslistan avauksia | 20 | 110 | 650 |
| Asiakkaan tietojen avauksia | 30 | 200 | 1 000 |
| Uusia asiakkaita / muokkauksia | 1 / 2 | 3 / 10 | 10 / 40 |
| Käynnin tietojen avauksia | 60 | 300 | 1 500 |
| Muistiinpanoja kirjoitettu | 30 | 150 | 800 |
| Muistiinpanonäkymiä | 60 | 300 | 1 600 |
| Raportteja | 4 | 12 | 60 |
| Kuluja / kulunäkymiä | 5 / 4 | 20 / 12 | 80 / 60 |
| Kylmäkäynnistyksiä (koko ympäristö, sama kaikilla organisaatiomäärillä: yksinkertaistus) | 300 | 600 | 1 500 |

Kevyt vastaa yksin työskentelevää yrittäjää, normaali kahden hengen
yritystä ja raskas viiden työntekijän yritystä, jossa kalenteria avataan
noin 20 kertaa päivässä työntekijää kohden. Asiakashaastattelun
(`docs/customer_interview.txt`) käyttömääriä ei ole käytetty lähteenä.
Luvut ovat tämän selvityksen oletuksia, ja ne on vahvistettava todellisesta
käytöstä.

## 3. Kiinteät kustannukset ja avainkierto

Kaikissa skenaarioissa on **2 KMS-pääavainta**. Kiinteä kustannus ei riipu
organisaatioiden määrästä, profiilista eikä kuormasta.

| Tilanne | USD/kk | USD/v |
| --- | ---: | ---: |
| Ei kiertoa vielä (ensimmäinen vuosi) | 2,00 | 24,00 |
| KMS:n automaattinen kierto, toinen vuosi | 4,00 | 48,00 |
| KMS:n automaattinen kierto, kolmannesta vuodesta alkaen | 6,00 | 72,00 |
| Sovelluksen epookkikierto kerran vuodessa, 3 kk päällekkäisyys | 2,50 keskimäärin | 30,00 |

**KMS:n automaattinen kierto** vaihtaa avainmateriaalin avaimen sisällä.
Sovellus ei tee mitään (`key_lifecycle.py`), pyyntöjä ei synny, mutta avaimen
hinta nousee pysyvästi: jokainen kahdesta ensimmäisestä kierrosta lisää
1 USD/kk.

**Sovelluksen epookkikierto** luo uuden KMS-avaimen, siirtää käärityt
avaimet siihen (2 pyyntöä kirjekuorta kohden, `03` luku 5) ja poistaa vanhan
avaimen käytöstä. Lisäkustannus on vanhan avaimen 1 USD/kk siltä ajalta,
jonka se on säilytettävä. Vanhaa avainta ei saa hävittää ennen kuin mikään
varmuuskopio ei enää viittaa siihen (`key_retirement.py`), joten
päällekkäisyysaika on vähintään varmuuskopioiden säilytysaika.
100 000 kirjekuoren rewrap maksaa 0,60 USD.

Kumpi mekanismi ja mikä jakso vaaditaan, on avoin kysymys, koska
ADR-päätökset eivät ole työpuussa. **Kiertovaatimusta ei tässä ehdoteta
muutettavaksi.** Laskelma osoittaa vain, että mekanismin valinta vaikuttaa
kiinteään kustannukseen enemmän kuin mikään muu tekijä yhden organisaation
tasolla.

Muut kiinteät lisät (`02` luku 4): kuittitallennuksen avain +1 USD, oma
avain HMAC-salaisuuksille +1 USD, pysyvä staging +2 USD,
Multi-Region-replikat +2 USD.

## 4. Skenaariot

Taulukoiden sarakkeet:

- **pyyntöä/kk**: kaikki KMS-pyynnöt yhteensä
- **USD/kk**: 2,00 USD kiinteää + pyyntökustannus maksuttoman kiintiön
  jälkeen. Operaatiokustannus on siis USD/kk − 2,00.
- **USD/v**: 12 × USD/kk
- **USD/org/kk**: USD/kk jaettuna organisaatioiden määrällä

Skenaariossa S1 operaatiomäärä toimintoa kohden on mitattu (1 Decrypt
MFA-yritystä kohden). Kirjautumisten määrä ja kylmäkäynnistysten osuus
ovat arvioita. Skenaariot S2–S5
ovat arvioita, koska liiketoimintakenttien salausta ei ole toteutettu.
"Optimoimaton" tarkoittaa, että nykyiset kyselyt salataan sellaisinaan.
"Optimoitu" sisältää optimoinnit OPT-02–OPT-05 (`07`).

### S1 – Sujuvast 1.0 nykytoteutus (vain MFA-siemenet salattu)

| Org. | Kevyt: pyyntöä/kk | Kevyt: USD/kk | Normaali: pyyntöä/kk | Normaali: USD/kk | Normaali: USD/v | Normaali: USD/org/kk | Raskas: pyyntöä/kk | Raskas: USD/kk | Raskas: USD/org/kk |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 620 | 2.00 | 1 266 | 2.00 | 24.00 | 2.0000 | 3 260 | 2.00 | 2.0000 |
| 10 | 800 | 2.00 | 1 860 | 2.00 | 24.00 | 0.2000 | 5 600 | 2.00 | 0.2000 |
| 50 | 1 600 | 2.00 | 4 500 | 2.00 | 24.00 | 0.0400 | 16 000 | 2.00 | 0.0400 |
| 100 | 2 600 | 2.00 | 7 800 | 2.00 | 24.00 | 0.0200 | 29 000 | 2.03 | 0.0203 |
| 500 | 10 600 | 2.00 | 34 200 | 2.04 | 24.51 | 0.0041 | 133 000 | 2.34 | 0.0047 |
| 1 000 | 20 600 | 2.00 | 67 200 | 2.14 | 25.70 | 0.0021 | 263 000 | 2.73 | 0.0027 |
| 5 000 | 100 600 | 2.24 | 331 200 | 2.93 | 35.20 | 0.0006 | 1 303 000 | 5.85 | 0.0012 |
| 10 000 | 200 600 | 2.54 | 661 200 | 3.92 | 47.08 | 0.0004 | 2 603 000 | 9.75 | 0.0010 |

### S2a – Alias-malli, alias selväkielinen, vapaatekstit salattu, optimoimaton

| Org. | Kevyt: pyyntöä/kk | Kevyt: USD/kk | Normaali: pyyntöä/kk | Normaali: USD/kk | Normaali: USD/v | Normaali: USD/org/kk | Raskas: pyyntöä/kk | Raskas: USD/kk | Raskas: USD/org/kk |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 4 306 | 2.00 | 47 779 | 2.08 | 25.00 | 2.0833 | 973 421 | 4.86 | 4.8603 |
| 10 | 37 660 | 2.05 | 466 990 | 3.34 | 40.09 | 0.3341 | 9 707 210 | 31.06 | 3.1062 |
| 50 | 185 900 | 2.50 | 2 330 150 | 8.93 | 107.17 | 0.1786 | 48 524 050 | 147.51 | 2.9502 |
| 100 | 371 200 | 3.05 | 4 659 100 | 15.92 | 191.01 | 0.1592 | 97 045 100 | 293.08 | 2.9308 |
| 500 | 1 853 600 | 7.50 | 23 290 700 | 71.81 | 861.75 | 0.1436 | 485 213 500 | 1 457.58 | 2.9152 |
| 1 000 | 3 706 600 | 13.06 | 46 580 200 | 141.68 | 1 700.17 | 0.1417 | 970 424 000 | 2 913.21 | 2.9132 |
| 5 000 | 18 530 600 | 57.53 | 232 896 200 | 700.63 | 8 407.54 | 0.1401 | 4 852 108 000 | 14 558.26 | 2.9117 |
| 10 000 | 37 060 600 | 113.12 | 465 791 200 | 1 399.31 | 16 791.76 | 0.1399 | 9 704 213 000 | 29 114.58 | 2.9115 |

### S2b – Alias-malli, alias selväkielinen, vapaatekstit salattu, optimoitu

| Org. | Kevyt: pyyntöä/kk | Kevyt: USD/kk | Normaali: pyyntöä/kk | Normaali: USD/kk | Normaali: USD/v | Normaali: USD/org/kk | Raskas: pyyntöä/kk | Raskas: USD/kk | Raskas: USD/org/kk |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1 444 | 2.00 | 9 745 | 2.00 | 24.00 | 2.0000 | 169 478 | 2.45 | 2.4484 |
| 10 | 9 040 | 2.00 | 86 650 | 2.20 | 26.40 | 0.2200 | 1 667 780 | 6.94 | 0.6943 |
| 50 | 42 800 | 2.07 | 428 450 | 3.23 | 38.70 | 0.0645 | 8 326 900 | 26.92 | 0.5384 |
| 100 | 85 000 | 2.19 | 855 700 | 4.51 | 54.09 | 0.0451 | 16 650 800 | 51.89 | 0.5189 |
| 500 | 422 600 | 3.21 | 4 273 700 | 14.76 | 177.13 | 0.0295 | 83 242 000 | 251.67 | 0.5033 |
| 1 000 | 844 600 | 4.47 | 8 546 200 | 27.58 | 330.94 | 0.0276 | 166 481 000 | 501.38 | 0.5014 |
| 5 000 | 4 220 600 | 14.60 | 42 726 200 | 130.12 | 1 561.42 | 0.0260 | 832 393 000 | 2 499.12 | 0.4998 |
| 10 000 | 8 440 600 | 27.26 | 85 451 200 | 258.29 | 3 099.52 | 0.0258 | 1 664 783 000 | 4 996.29 | 0.4996 |

### S3a – Alias-malli, alias salattu, optimoimaton

| Org. | Kevyt: pyyntöä/kk | Kevyt: USD/kk | Normaali: pyyntöä/kk | Normaali: USD/kk | Normaali: USD/v | Normaali: USD/org/kk | Raskas: pyyntöä/kk | Raskas: USD/kk | Raskas: USD/org/kk |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 8 174 | 2.00 | 95 301 | 2.23 | 26.71 | 2.2259 | 1 891 664 | 7.61 | 7.6150 |
| 10 | 76 340 | 2.17 | 942 210 | 4.77 | 57.20 | 0.4767 | 18 889 640 | 58.61 | 5.8609 |
| 50 | 379 300 | 3.08 | 4 706 250 | 16.06 | 192.70 | 0.3212 | 94 436 200 | 285.25 | 5.7050 |
| 100 | 758 000 | 4.21 | 9 411 300 | 30.17 | 362.09 | 0.3017 | 188 869 400 | 568.55 | 5.6855 |
| 500 | 3 787 600 | 13.30 | 47 051 700 | 143.10 | 1 717.14 | 0.2862 | 944 335 000 | 2 834.95 | 5.6699 |
| 1 000 | 7 574 600 | 24.66 | 94 102 200 | 284.25 | 3 410.96 | 0.2842 | 1 888 667 000 | 5 667.94 | 5.6679 |
| 5 000 | 37 870 600 | 115.55 | 470 506 200 | 1 413.46 | 16 961.50 | 0.2827 | 9 443 323 000 | 28 331.91 | 5.6664 |
| 10 000 | 75 740 600 | 229.16 | 941 011 200 | 2 824.97 | 33 899.68 | 0.2825 | 18 886 643 000 | 56 661.87 | 5.6662 |

### S3b – Alias-malli, alias salattu, optimoitu

| Org. | Kevyt: pyyntöä/kk | Kevyt: USD/kk | Normaali: pyyntöä/kk | Normaali: USD/kk | Normaali: USD/v | Normaali: USD/org/kk | Raskas: pyyntöä/kk | Raskas: USD/kk | Raskas: USD/org/kk |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 3 674 | 2.00 | 36 764 | 2.05 | 24.60 | 2.0503 | 660 148 | 3.92 | 3.9204 |
| 10 | 31 340 | 2.03 | 356 840 | 3.01 | 36.13 | 0.3011 | 6 574 480 | 21.66 | 2.1663 |
| 50 | 154 300 | 2.40 | 1 779 400 | 7.28 | 87.34 | 0.1456 | 32 860 400 | 100.52 | 2.0104 |
| 100 | 308 000 | 2.86 | 3 557 600 | 12.61 | 151.35 | 0.1261 | 65 717 800 | 199.09 | 1.9909 |
| 500 | 1 537 600 | 6.55 | 17 783 200 | 55.29 | 663.48 | 0.1106 | 328 577 000 | 987.67 | 1.9753 |
| 1 000 | 3 074 600 | 11.16 | 35 565 200 | 108.64 | 1 303.63 | 0.1086 | 657 151 000 | 1 973.39 | 1.9734 |
| 5 000 | 15 370 600 | 48.05 | 177 821 200 | 535.40 | 6 424.84 | 0.1071 | 3 285 743 000 | 9 859.17 | 1.9718 |
| 10 000 | 30 740 600 | 94.16 | 355 641 200 | 1 068.86 | 12 826.36 | 0.1069 | 6 571 483 000 | 19 716.39 | 1.9716 |

### S4a – Nimimalli, optimoimaton

| Org. | Kevyt: pyyntöä/kk | Kevyt: USD/kk | Normaali: pyyntöä/kk | Normaali: USD/kk | Normaali: USD/v | Normaali: USD/org/kk | Raskas: pyyntöä/kk | Raskas: USD/kk | Raskas: USD/org/kk |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 15 988 | 2.00 | 181 693 | 2.49 | 29.82 | 2.4851 | 3 339 777 | 11.96 | 11.9593 |
| 10 | 154 480 | 2.40 | 1 806 130 | 7.36 | 88.30 | 0.7358 | 33 370 770 | 102.05 | 10.2052 |
| 50 | 770 000 | 4.25 | 9 025 850 | 29.02 | 348.21 | 0.5804 | 166 841 850 | 502.47 | 10.0493 |
| 100 | 1 539 400 | 6.56 | 18 050 500 | 56.09 | 673.10 | 0.5609 | 333 680 700 | 1 002.98 | 10.0298 |
| 500 | 7 694 600 | 25.02 | 90 247 700 | 272.68 | 3 272.20 | 0.5454 | 1 668 391 500 | 5 007.11 | 10.0142 |
| 1 000 | 15 388 600 | 48.11 | 180 494 200 | 543.42 | 6 521.07 | 0.5434 | 3 336 780 000 | 10 012.28 | 10.0123 |
| 5 000 | 76 940 600 | 232.76 | 902 466 200 | 2 709.34 | 32 512.06 | 0.5419 | 16 683 888 000 | 50 053.60 | 10.0107 |
| 10 000 | 153 880 600 | 463.58 | 1 804 931 200 | 5 416.73 | 65 000.80 | 0.5417 | 33 367 773 000 | 100 105.26 | 10.0105 |

### S4b – Nimimalli, optimoitu (kenttäkohtaiset kirjekuoret)

| Org. | Kevyt: pyyntöä/kk | Kevyt: USD/kk | Normaali: pyyntöä/kk | Normaali: USD/kk | Normaali: USD/v | Normaali: USD/org/kk | Raskas: pyyntöä/kk | Raskas: USD/kk | Raskas: USD/org/kk |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 6 233 | 2.00 | 65 377 | 2.14 | 25.63 | 2.1361 | 1 158 388 | 5.42 | 5.4152 |
| 10 | 56 930 | 2.11 | 642 970 | 3.87 | 46.43 | 0.3869 | 11 556 880 | 36.61 | 3.6611 |
| 50 | 282 250 | 2.79 | 3 210 050 | 11.57 | 138.84 | 0.2314 | 57 772 400 | 175.26 | 3.5051 |
| 100 | 563 900 | 3.63 | 6 418 900 | 21.20 | 254.36 | 0.2120 | 115 541 800 | 348.57 | 3.4857 |
| 500 | 2 817 100 | 10.39 | 32 089 700 | 98.21 | 1 178.51 | 0.1964 | 577 697 000 | 1 735.03 | 3.4701 |
| 1 000 | 5 633 600 | 18.84 | 64 178 200 | 194.47 | 2 333.70 | 0.1945 | 1 155 391 000 | 3 468.11 | 3.4681 |
| 5 000 | 28 165 600 | 86.44 | 320 886 200 | 964.60 | 11 575.18 | 0.1929 | 5 776 943 000 | 17 332.77 | 3.4666 |
| 10 000 | 56 330 600 | 170.93 | 641 771 200 | 1 927.25 | 23 127.04 | 0.1927 | 11 553 883 000 | 34 663.59 | 3.4664 |

### S4c – Nimimalli, optimoitu ja ryhmitetyt kirjekuoret

| Org. | Kevyt: pyyntöä/kk | Kevyt: USD/kk | Normaali: pyyntöä/kk | Normaali: USD/kk | Normaali: USD/v | Normaali: USD/org/kk | Raskas: pyyntöä/kk | Raskas: USD/kk | Raskas: USD/org/kk |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 3 944 | 2.00 | 37 962 | 2.05 | 24.65 | 2.0539 | 665 738 | 3.94 | 3.9372 |
| 10 | 34 040 | 2.04 | 368 820 | 3.05 | 36.56 | 0.3046 | 6 630 380 | 21.83 | 2.1831 |
| 50 | 167 800 | 2.44 | 1 839 300 | 7.46 | 89.49 | 0.1492 | 33 139 900 | 101.36 | 2.0272 |
| 100 | 335 000 | 2.95 | 3 677 400 | 12.97 | 155.67 | 0.1297 | 66 276 800 | 200.77 | 2.0077 |
| 500 | 1 672 600 | 6.96 | 18 382 200 | 57.09 | 685.04 | 0.1142 | 331 372 000 | 996.06 | 1.9921 |
| 1 000 | 3 344 600 | 11.97 | 36 763 200 | 112.23 | 1 346.76 | 0.1122 | 662 741 000 | 1 990.16 | 1.9902 |
| 5 000 | 16 720 600 | 52.10 | 183 811 200 | 553.37 | 6 640.48 | 0.1107 | 3 313 693 000 | 9 943.02 | 1.9886 |
| 10 000 | 33 440 600 | 102.26 | 367 621 200 | 1 104.80 | 13 257.64 | 0.1105 | 6 627 383 000 | 19 884.09 | 1.9884 |

### S5a – Molemmat profiilit (70 % Alias salattuna, 30 % Nimimalli), optimoimaton

| Org. | Kevyt: pyyntöä/kk | Kevyt: USD/kk | Normaali: pyyntöä/kk | Normaali: USD/kk | Normaali: USD/v | Normaali: USD/org/kk | Raskas: pyyntöä/kk | Raskas: USD/kk | Raskas: USD/org/kk |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 10 518 | 2.00 | 121 219 | 2.30 | 27.64 | 2.3037 | 2 326 098 | 8.92 | 8.9183 |
| 10 | 99 782 | 2.24 | 1 201 386 | 5.54 | 66.53 | 0.5544 | 23 233 979 | 71.64 | 7.1642 |
| 50 | 496 510 | 3.43 | 6 002 130 | 19.95 | 239.36 | 0.3989 | 116 157 895 | 350.41 | 7.0083 |
| 100 | 992 420 | 4.92 | 12 003 060 | 37.95 | 455.39 | 0.3795 | 232 312 790 | 698.88 | 6.9888 |
| 500 | 4 959 700 | 16.82 | 60 010 500 | 181.97 | 2 183.66 | 0.3639 | 1 161 551 950 | 3 486.60 | 6.9732 |
| 1 000 | 9 918 800 | 31.70 | 120 019 800 | 362.00 | 4 343.99 | 0.3620 | 2 323 100 900 | 6 971.24 | 6.9712 |
| 5 000 | 49 591 600 | 150.71 | 600 094 200 | 1 802.22 | 21 626.67 | 0.3604 | 11 615 492 500 | 34 848.42 | 6.9697 |
| 10 000 | 99 182 600 | 299.49 | 1 200 187 200 | 3 602.50 | 43 230.02 | 0.3603 | 23 230 982 000 | 69 694.89 | 6.9695 |

### S5b – Molemmat profiilit (70 % / 30 %), optimoitu

| Org. | Kevyt: pyyntöä/kk | Kevyt: USD/kk | Normaali: pyyntöä/kk | Normaali: USD/kk | Normaali: USD/v | Normaali: USD/org/kk | Raskas: pyyntöä/kk | Raskas: USD/kk | Raskas: USD/org/kk |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 4 442 | 2.00 | 45 348 | 2.08 | 24.91 | 2.0760 | 809 620 | 4.37 | 4.3689 |
| 10 | 39 017 | 2.06 | 442 679 | 3.27 | 39.22 | 0.3268 | 8 069 200 | 26.15 | 2.6148 |
| 50 | 192 685 | 2.52 | 2 208 595 | 8.57 | 102.79 | 0.1713 | 40 334 000 | 122.94 | 2.4588 |
| 100 | 384 770 | 3.09 | 4 415 990 | 15.19 | 182.26 | 0.1519 | 80 665 000 | 243.94 | 2.4394 |
| 500 | 1 921 450 | 7.70 | 22 075 150 | 68.17 | 817.99 | 0.1363 | 403 313 000 | 1 211.88 | 2.4238 |
| 1 000 | 3 842 300 | 13.47 | 44 149 100 | 134.39 | 1 612.65 | 0.1344 | 806 623 000 | 2 421.81 | 2.4218 |
| 5 000 | 19 209 100 | 59.57 | 220 740 700 | 664.16 | 7 969.95 | 0.1328 | 4 033 103 000 | 12 101.25 | 2.4202 |
| 10 000 | 38 417 600 | 117.19 | 441 480 200 | 1 326.38 | 15 916.57 | 0.1326 | 8 066 203 000 | 24 200.55 | 2.4201 |

### Pyyntömäärät organisaatiota kohden kuukaudessa

| Muunnelma | Kevyt | Normaali | Raskas |
| --- | ---: | ---: | ---: |
| `alias_encrypted_naive` | 7 574 | 94 101 | 1 888 664 |
| `alias_encrypted_optimized` | 3 074 | 35 564 | 657 148 |
| `alias_encrypted_optimized_grouped` | 3 073 | 35 559 | 657 128 |
| `alias_plain_naive` | 3 706 | 46 579 | 970 421 |
| `alias_plain_optimized` | 844 | 8 545 | 166 478 |
| `alias_plain_optimized_grouped` | 844 | 8 545 | 166 478 |
| `nimimalli_naive` | 15 388 | 180 493 | 3 336 777 |
| `nimimalli_optimized` | 5 633 | 64 177 | 1 155 388 |
| `nimimalli_optimized_grouped` | 3 344 | 36 762 | 662 738 |
| `v1_mfa_only` | 20 | 66 | 260 |

## 5. Ilman maksutonta kiintiötä

Maksuton kiintiö on 20 000 pyyntöä kuukaudessa koko tilille, ei
organisaatiota kohden. Sen arvo on enintään 0,06 USD/kk. Ilman kiintiötä
jokaisen taulukon USD/kk-luku kasvaa enintään 0,06 USD:lla:

| Skenaario | Kiintiön kanssa USD/kk | Ilman kiintiötä USD/kk |
| --- | ---: | ---: |
| S1, 1 organisaatio, normaali | 2,00 | 2,00 |
| S3a, 1 organisaatio, normaali | 2,23 | 2,29 |
| S4a, 1 organisaatio, normaali | 2,49 | 2,55 |
| S4a, 10 000 organisaatiota, normaali | 5 416,73 | 5 416,79 |

Kiintiöllä ei ole merkitystä yhdellekään päätökselle.

## 6. Muut välittömät kryptografiset infrastruktuurikustannukset

| Erä | 1 organisaatio | 10 000 organisaatiota, normaali | Huomio |
| --- | ---: | ---: | --- |
| HMAC-salaisuudet, SSM standard ja `aws/ssm` | 0 | 0 | Purku sisältyy pyyntöihin |
| CloudTrail, yksi polku | 0 | 0 + S3-tallennus | Ensimmäinen kopio hallintatapahtumista on maksuton |
| CloudTrail, toinen polku tai kopio | 0,03–3,63 USD | 7 113–36 099 USD | 2 USD / 100 000 tapahtumaa. **Vältettävä.** |
| CloudTrail-lokien S3-tallennus | < 0,01 USD | Arviolta kymmeniä USD | Tapahtuman koko vahvistamatta |
| VPC-rajapintapiste KMS:lle | 0 tai 7,67 USD / AZ | 0 tai 7,67 USD / AZ | 0, jos Lambda ei ole VPC:ssä |
| Kirjekuorten tallennus, Aurora DSQL | 0 | 3–8 USD / kertymävuosi | `05` luku 7 |
| Lambdan lisäaika KMS-kutsuista | 0 | Arviolta 2–5 % pyyntökustannuksesta | Viive vahvistamatta |
| Hierarkkinen avainvarasto, DynamoDB | – | < 1 USD | Vain jos OPT-07 toteutetaan |

Toisen CloudTrail-kopion rivi: 1 organisaatio S1–S4a normaalikäytössä
(1 266–181 693 tapahtumaa), 10 000 organisaatiota S3b–S4a
(356–1 805 milj. tapahtumaa).

## 7. Pahin realistinen tilanne ja kustannuspiikit

| Tilanne | Vaikutus | Suuruus |
| --- | --- | --- |
| Raskas organisaatio, Nimimalli, optimoimaton | Jatkuva | 10,01 USD/org/kk |
| Raskas organisaatio, Nimimalli, optimoitu | Jatkuva | 3,47 USD/org/kk |
| Raskas organisaatio, Alias salattu, optimoitu | Jatkuva | 1,97 USD/org/kk |
| KMS-häiriö, jokainen kutsu yritetään kahdesti | Tilapäinen | Enintään 2 × pyyntökustannus häiriön ajan, jos estetyt pyynnöt laskutetaan |
| Koko aineiston rewrap, 10 milj. kirjekuorta | Kertaluonteinen | 60 USD |
| Koko aineiston reseal, 10 milj. kirjekuorta | Kertaluonteinen | 90 USD |
| Palautuminen, 10 milj. kirjekuorta | Kertaluonteinen | 60 USD |
| Tunnistautunut käyttäjä toistaa raskainta kalenteripyyntöä kerran sekunnissa vuorokauden | Hyökkäys | Enintään 157 USD/vrk (optimoimaton Nimimalli), `08` luku 4 |
| 10 000 asiakkaan lista ilman sivutusta | Ei valmistu | 0,21 USD / yritys, pyyntö aikakatkeaa |

## 8. Tulosten lukeminen

1. **Sujuvast 1.0 (S1):** 2,00 USD/kk. Pyyntökustannus on nolla, koska
   yhden organisaation MFA-käyttö on 20–260 pyyntöä kuukaudessa.
2. **Sujuvast 1.0 Alias-mallilla ja kenttäsalauksella (S2, S3):**
   2,00–2,23 USD/kk normaalikäytössä.
3. **Sujuvast 2.0:** kustannus kasvaa lineaarisesti organisaatioiden
   mukana, eikä mittakaavaetua synny, koska KMS:n pyyntöhinta on tasainen.
   Normaalikäytössä 0,03–0,54 USD organisaatiota kohden kuukaudessa.
4. **Optimointi OPT-02–OPT-05 pienentää pyyntöjä 59–65 %** (Nimimalli ja
   salattu Alias) ilman muutoksia kryptografiaan.
5. **Raskas käyttö on eri kertaluokkaa:** 18–21 kertaa normaalin
   pyyntömäärä. Raskaat organisaatiot määräävät 2.0:n kustannuksen.
6. Hierarkkinen avainhallinta (OPT-07) pienentäisi pyyntökustannuksen
   murto-osaan, mutta muuttaa arkkitehtuuria. Se kannattaa arvioida vasta,
   kun mitattu pyyntökustannus ylittää noin 100 USD/kk.
