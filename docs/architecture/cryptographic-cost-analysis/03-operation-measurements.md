# 03 – KMS-operaatioiden mittaus

Laadittu 10.12.2026, commit `1103859`.

## 1. Menetelmä

Mittausharness `measurements/measure.py` ajaa **oikean tuotantokoodin**
instrumentoitua, muistinvaraista KMS-testiasiakasta vasten:

```
seal_field / open_field / seal_totp_seed / open_totp_seed
  → create_checked_data_key / unwrap_checked_data_key
    → KmsKeyProvider (oikea adapteri, oikea KeyRegistry)
      → CountingKmsClient (laskee jokaisen yrityksen)
```

| Ominaisuus | Toteutus |
| --- | --- |
| Adapterit | `KmsKeyProvider` ja `KmsMaintenanceKeyProvider` muuttamattomina |
| Rekisteri ja oikeudet | Oikea `KeyRegistry` ja `PrivilegedKeyPolicy` synteettisillä ARN-arvoilla |
| Laskenta | Jokainen yritys, onnistuminen ja epäonnistuminen operaatioittain |
| Muut operaatiot | Mikä tahansa muu asiakkaan metodikutsu kirjataan (`other_operations`) |
| Virheet | Skriptatut virhekoodit, sama luokittelu kuin `tests/security/test_kms_key_provider.py` |
| Odotukset | `sleep` korvattu tallentavalla funktiolla, oikeaa odotusta ei ole |
| MFA-palveluketju | Oikeat `_create_pending`, `_confirm` ja `_read_seed`. Tietokanta-askeleet korvattu muistitaululla. |
| Data | Synteettinen. Ei tuotannon avaimia, tunnuksia tai henkilötietoja. |
| Verkko | Ei verkkoyhteyksiä. Ei AWS-kutsuja. |

`psycopg` ja `argon2` puuttuvat mittausympäristöstä. MFA-palvelumoduulien
tuontia varten harness asettaa niille tyhjät korvikkeet omaan prosessiinsa.
Korvikkeita ei kutsuta: Argon2-korvike kaatuu, jos sitä kutsutaan.

### 1.1 Toistettavuus

```
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<työpuu> python3 measurements/measure.py tulos.json
```

Kaksi ajoa tuotti täsmälleen samat operaatiomäärät
(`measurements/results-run1.json`, `results-run2.json`). Aika-arvot
vaihtelevat ajojen välillä.

### 1.2 Rajoitukset

- Testiasiakas ei ole AWS KMS. Viive, kiintiöt, IAM, todelliset virhekoodit
  ja CiphertextBlobin koko (oletettu 184 tavua) ovat vahvistamatta.
- Liiketoimintakenttien salausta ei ole toteutettu, joten palvelutason
  kutsuketjua asiakkaille, käynneille, kalenterille ja raporteille **ei voi
  mitata**. Mitattu on primitiivi (yksi kenttä = yksi kutsu) ja sen
  skaalautuminen. Toimintokohtaiset luvut on johdettu nykyisistä
  SQL-kyselyistä ja vastausskeemoista.
- Rate limiterin, istuntopalvelun ja HTTP-kerroksen ketjua ei ajettu, koska
  ne vaativat PostgreSQL:n. Niiden KMS-määrä (0) on johdettu koodista.
- Paikalliset ajat on mitattu `cryptography` 41.0.7:llä, ei lukitulla
  versiolla 51.0.1.

## 2. Primitiivit (MEASURED)

| Toiminto | GenerateDataKey | Decrypt | ReEncrypt | Muut |
| --- | ---: | ---: | ---: | ---: |
| `seal_field`, 1 kenttä | 1 | 0 | 0 | 0 |
| `open_field`, 1 kenttä | 0 | 1 | 0 | 0 |
| Saman kentän avaus 3 kertaa peräkkäin | 0 | 3 | 0 | 0 |
| Asiakkaan 7 kentän salaus | 7 | 0 | 0 | 0 |
| Asiakkaan 7 kentän purku | 0 | 7 | 0 | 0 |
| Asiakkaan 2 nimikentän purku | 0 | 2 | 0 | 0 |
| Virheellinen kenttätunniste | 0 | 0 | 0 | 0 |
| Purku väärällä tietuetunnisteella | 0 | 1 | 0 | 0 |
| MFA-siemenen salaus business-kyvykkyydellä | 0 | 0 | 0 | 0 |

Johtopäätökset:

- Välimuistia ei ole: sama kirjekuori avataan uudella KMS-kutsulla joka
  kerta, myös saman pyynnön sisällä.
- Syötevirheet hylätään ennen KMS-kutsua, joten ne eivät maksa.
- Väärä tietue- tai revisiotunniste **maksaa yhden Decrypt-kutsun**, koska
  DEK avataan ennen kuin AES-GCM hylkää AAD:n. KMS:n salauskonteksti sitoo
  vain scopen ja käyttötarkoituksen, ei tietuetta.
- Adapteri ei kutsu operaatioita Encrypt, DescribeKey tai muita: 0 kpl
  kaikissa mittauksissa.

## 3. Skaalautuminen (MEASURED)

Decrypt-kutsujen määrä, kun N tietuetta luetaan kerran. Aika on paikallinen
suoritusaika ilman verkkoviivettä.

| Tietueita | 7 kenttää: Decrypt | Aika s | 2 kenttää: Decrypt | Aika s | 1 kenttä: Decrypt | Aika s |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 7 | 0,002 | 2 | 0,000 | 1 | 0,000 |
| 10 | 70 | 0,017 | 20 | 0,002 | 10 | 0,001 |
| 50 | 350 | 0,058 | 100 | 0,010 | 50 | 0,005 |
| 100 | 700 | 0,144 | 200 | 0,034 | 100 | 0,009 |
| 500 | 3 500 | 0,585 | 1 000 | 0,101 | 500 | 0,072 |
| 1 000 | 7 000 | 2,274 | 2 000 | 0,415 | 1 000 | 0,123 |
| 10 000 | 70 000 | 9,776 | 20 000 | 2,767 | 10 000 | 1,344 |

Kasvu on **täsmälleen lineaarinen**: kutsuja = tietueet × salatut kentät.
N+1-ilmiö on rakenteellinen, ei ohjelmointivirhe. Kirjoitus on
symmetrinen: N × kentät GenerateDataKey-kutsua.

Hinta 10 000 asiakkaan täydelle listaukselle on 70 000 × 0,000003 =
0,21 USD **jokaista listan avausta kohden**. Viive on kustannusta suurempi
ongelma: jos yksi KMS-kutsu kestää 10 ms (vahvistamaton oletus), 70 000
peräkkäistä kutsua kestää noin 12 minuuttia, mikä ylittää API Gatewayn aikarajan ja
tyypillisen Lambda-aikarajan. Suuri lista ei siis valmistu lainkaan ilman sivutusta.

## 4. Virheet, uudelleenyritykset ja samanaikaisuus (MEASURED)

| Tilanne | Yrityksiä | Onnistui | Lopputulos | Odotus s |
| --- | ---: | ---: | --- | --- |
| ThrottlingException kerran, sitten onnistuu | 2 | 1 | ok | 0,1 |
| ThrottlingException kahdesti | 2 | 0 | `KeyUnavailableError` | 0,1 |
| Yhteysaikakatkaisu kerran, sitten onnistuu | 2 | 1 | ok | 0,1 |
| KMSInternalException kerran, sitten onnistuu | 2 | 1 | ok | 0,1 |
| AccessDeniedException | 1 | 0 | `KeyUnavailableError` | – |
| DisabledException | 1 | 0 | `KeyUnavailableError` | – |
| InvalidCiphertextException | 1 | 0 | `EncryptedDataError` | – |
| SDK:n taustavirhe | 1 | 0 | `KeyUnavailableError` | – |
| GenerateDataKey: throttling kerran | 2 | 1 | ok | 0,1 |
| GenerateDataKey: throttling kahdesti | 2 | 0 | `KeyUnavailableError` | 0,1 |

- Uudelleenyritysten kerroin on enintään **2** (`MAX_TOTAL_ATTEMPTS`,
  `kms_key_provider.py:74`). SDK:n omat uudelleenyritykset on kielletty
  (`total_max_attempts = 1`), joten kertoimet eivät kertaudu.
- Pysyvät virheet (pääsy evätty, avain pois käytöstä, virheellinen
  salateksti) eivät aiheuta uudelleenyritystä.
- Virhe ei koskaan johda selväkieliseen varapolkuun: kutsuja saa
  `KeyUnavailableError`- tai `EncryptedDataError`-poikkeuksen.
- Laskutetaanko estetyt (throttled) pyynnöt, on vahvistamatta.

Samanaikaisuus: 16 säiettä avasi 200 tietueen 2 kenttää 5 kertaa.
Tulos 2 000 Decrypt-kutsua, 0 epäonnistumista. Samanaikaiset pyynnöt eivät
jaa eivätkä yhdistä kutsuja. Välimuistiosumia ei ole, koska välimuistia ei
ole.

## 5. Avainten ylläpito (MEASURED, 100 kirjekuorta)

| Operaatio | GenerateDataKey | Decrypt | ReEncrypt | Kutsuja / kirjekuori |
| --- | ---: | ---: | ---: | ---: |
| KEK-rewrap uuteen epookkiin | 0 | 100 | 100 | 2 |
| Saman rewrap-tehtävän uudelleentoimitus | 0 | 0 | 0 | 0 |
| Avaimen vaihto toiseen `kek_id`:hen | 0 | 100 | 100 | 2 |
| DEK-reseal | 100 | 200 | 0 | 3 |
| Kaikkien kirjekuorten varmennus, yksi kierros | 0 | 100 | 0 | 1 |

Rewrapin toinen kutsu on riippumattoman varmentajan Decrypt
(`envelope_verifier.py:42`). Uudelleentoimitus tunnistetaan ennen
KMS-kutsua (`already-applied`), joten jonon uudelleentoimitukset eivät maksa.

## 6. Paikallinen kryptografia (MEASURED)

| Operaatio | Mediaani µs |
| --- | ---: |
| AES-256-GCM salaus, 16 tavua | 13,6 |
| AES-256-GCM salaus, 1 024 tavua | 22,2 |
| AES-256-GCM salaus, 65 535 tavua | 42,6 |
| AES-256-GCM purku, 16 tavua | 11,3 |
| AES-256-GCM purku, 65 535 tavua | 34,8 |
| `seal_field` kokonaan, KMS-viive 0 | 129 |
| `open_field` kokonaan, KMS-viive 0 | 127 |

Paikallinen salaus on noin 10–15 % `seal_field`-kutsun paikallisesta ajasta.
Loput ovat tarkistuksia. Todellisessa käytössä KMS-kutsun verkkoviive
(millisekunteja, vahvistamaton) on kaksi kertaluokkaa suurempi kuin kaikki
paikallinen työ yhteensä. **Paikallinen kryptografia ei ole
kustannustekijä.**

Tallennuslisä kirjekuorta kohden: hyötykuorman kehys 34 tavua, DEK-tunniste
16 tavua, kääritty avain noin 184 tavua (oletus), metatiedot noin 26 tavua.
Yhteensä noin **260 tavua** selvätekstin lisäksi.

## 7. Toimintokohtaiset KMS-operaatiomäärät

Merkinnät: G = GenerateDataKey, D = Decrypt. C = asiakkaita, V = käyntejä
näkymässä, Cv = eri asiakkaita näkymässä, W = eri työntekijöitä, k = kuvaus-
tai muistiinpanokenttiä, joilla on arvo, f = asiakkaan täytettyjä salattuja
kenttiä (2–7).

"Nykyisin" on commitin `1103859` tila. "SEC-V1-05 suoraan" olettaa, että
jokainen nykyisen kyselyn lukema tai kirjoittama hyväksytty kenttä salataan
omalla kirjekuorellaan. "Tarpeellinen" on määrä, kun luetaan vain näkymän
käyttämät kentät ja jokainen kirjekuori avataan kerran pyyntöä kohden.

### 7.1 Asiakkaat

| Toiminto | Nykyisin | SEC-V1-05 suoraan | Tarpeellinen | Luokka |
| --- | ---: | --- | --- | --- |
| Asiakkaan luominen | 0 | f G (2–7) | f G | ESTIMATED |
| Asiakkaan hakeminen | 0 | f D | f D | ESTIMATED |
| Asiakkaan muokkaaminen | 0 | 1–7 G. Jos revisio on rivikohtainen: f D + f G | Muutetut kentät G | ESTIMATED |
| Asiakkaan arkistointi | 0 | 0. Jos revisio on rivikohtainen: f D + f G | 0 | ESTIMATED |
| Asiakaslistan avaaminen | 0 | C × f D | C × 2 D | ESTIMATED, primitiivi MEASURED |
| Asiakkaiden haku | – | – | Nimet purettava: C × 2 D | NOT IMPLEMENTED |
| Asiakaskohtaiset palveluasetukset | – | 0 (ei salattuja kenttiä suunnitelmassa) | 0 | NOT IMPLEMENTED |
| Muistiinpanon kirjoitus | 0 | 1 G | 1 G | ESTIMATED |
| Muistiinpanojen luku | 0 | 1 D / muistiinpano | 1 D / muistiinpano | ESTIMATED |

### 7.2 Käynnit

| Toiminto | Nykyisin | SEC-V1-05 suoraan | Tarpeellinen | Luokka |
| --- | ---: | --- | --- | --- |
| Suunnitellun käynnin luominen | 0 | 0–2 G (kuvaus, muistiinpano) | Sama | ESTIMATED |
| Toteutuneen käynnin luominen | 0 | 0–2 G, lisäksi 2 G / matkaosuus | Sama | ESTIMATED |
| Käynnin hakeminen | 0 | 0–1 D | Sama | ESTIMATED |
| Käynnin muokkaaminen | 0 | 0–1 G | Sama | ESTIMATED |
| Merkitseminen toteutuneeksi | 0 | 0–1 G (muistiinpano) | Sama | ESTIMATED |
| Käynnin peruminen | 0 | 0 | 0 | CODE-DERIVED |
| Käyntihistoria (V käyntiä) | 0 | k D | k D | ESTIMATED |
| Suunniteltujen käyntien lista | 0 | V × 3 + k D | 0 (valmisteltu HTTP-yhdyskäytävä ei käytä nimiä eikä kuvausta) | ESTIMATED |

### 7.3 Kalenteri

| Toiminto | Nykyisin | SEC-V1-05 suoraan | Tarpeellinen | Luokka |
| --- | ---: | --- | --- | --- |
| Etusivun avaaminen | 0 | – | – | UNKNOWN: frontend ei kutsu API:a commitissa `00c1f90` (`router.tsx:27` käyttää esikatselutoteutusta) |
| Päivän käynnit | – | Kuten viikko | Kuten viikko | NOT IMPLEMENTED (ei päiväkohtaista päätepistettä) |
| Viikkokalenteri | 0 | V × 3 + k D | Cv × 2 + W + k D | ESTIMATED |
| Viikkoyhteenveto | 0 | V × 3 + k D | W D | ESTIMATED |
| Kuukausinäkymä | – | Noin 4,35 × viikko | – | NOT IMPLEMENTED |
| Vuosinäkymä | – | Noin 52 × viikko | – | NOT IMPLEMENTED |

Viikkokalenterin rivi sisältää asiakkaan etu- ja sukunimen, työntekijän
näyttönimen ja kuvauksen (`select_week_visits.py`). Esimerkki, 46 käyntiä
viikossa, 30 eri asiakasta, 2 työntekijää, 14 kuvausta: suoraan
46 × 3 + 14 = **152 D**, tarpeellinen 30 × 2 + 2 + 14 = **76 D**.

### 7.4 Raportointi

Kaikki käyntiraportit käyttävät samaa kyselyä, joka ryhmittelee
tietokannassa (työntekijä, palvelu, asiakas). Ryhmiä on R. Määrä riippuu
siis **eri asiakkaiden määrästä, ei käyntien määrästä**: vuosiraportti ei
ole 12 kertaa kuukausiraportin hintainen.

| Toiminto | Nykyisin | SEC-V1-05 suoraan | Tarpeellinen | Luokka |
| --- | ---: | --- | --- | --- |
| Viikkoraportti | 0 | R × 3 D | W D | ESTIMATED |
| Kuukausiraportti (`monthly-summary`) | 0 | R × 3 + W D | C × 2 + W D | ESTIMATED |
| Vuosiraportti (sama kysely, pidempi jakso) | 0 | R × 3 D | C × 2 + W D | ESTIMATED |
| Asiakaskohtainen raportti | 0 | R × 3 D | C × 2 D | ESTIMATED |
| Tuloraportti (`revenue`) | 0 | R × 3 D | C × 2 + W D | ESTIMATED |
| Kilometriraportti (`mileage`) | 0 | R × 3 D | W D | ESTIMATED |
| Kuluraportti (`expenses`) | 0 | W × 3 D (rivi jokaista kululuokkaa kohden) | W D | ESTIMATED |
| Tilastolliset laskennat (`carelog/reporting/`) | 0 | R × 3 + W D | 0 (numeerinen) | ESTIMATED |
| Excel-vienti | – | – | – | NOT IMPLEMENTED |

### 7.5 GPS ja matkat

| Toiminto | Nykyisin | Arvio | Luokka |
| --- | ---: | --- | --- |
| Matkan aloittaminen | – | 0: laitteessa, ei palvelinkutsua | NOT IMPLEMENTED, ESTIMATED |
| Matkan päättäminen | – | 0: laitteessa | NOT IMPLEMENTED, ESTIMATED |
| Yhteenvedon tallentaminen | – | 0, jos tallennetaan vain numeerinen pituus ja lähde. 1 G jokaista salattavaa nimeä kohden. | NOT IMPLEMENTED, ESTIMATED |
| Tallennettujen matkojen haku (nykyinen `trips`) | 0 | 2 D / matka | ESTIMATED |
| Käynnin matkaosuudet (nykyinen) | 0 | 2 G / osuus, 2 D / osuus | ESTIMATED |
| Kilometrien raportointi | 0 | W D | ESTIMATED |

### 7.6 Kuittivarasto

Kuittitallennusta ei ole koodissa. Arviot perustuvat PRIV-01:n
suunnitelmaan (S3, palvelinpuolen salaus omalla KMS-avaimella).

| Toiminto | Arvio | Luokka |
| --- | --- | --- |
| Kuitin tallentaminen | 1 G (S3 tekee kutsun). S3 Bucket Keys -asetuksella lähes 0. | NOT IMPLEMENTED, ESTIMATED |
| Kuitin hakeminen | 1 D. Bucket Keys -asetuksella lähes 0. | NOT IMPLEMENTED, ESTIMATED |
| Kuittien listaus | 0 (metatiedot). 1 D / kuitti, jos myyjän nimi kenttäsalataan. | NOT IMPLEMENTED, ESTIMATED |
| Kuitin poistaminen | 0 | NOT IMPLEMENTED, ESTIMATED |
| Kuittien raportointi | 0 (summat) | NOT IMPLEMENTED, ESTIMATED |

### 7.7 Autentikaatio

| Toiminto | G | D | Luokka | Lähde |
| --- | ---: | ---: | --- | --- |
| Kirjautuminen, salasanavaihe | 0 | 0 | CODE-DERIVED | `routers/auth.py`: avaintarjoajaa ei välitetä |
| MFA, sallittu yritys | 0 | 1 | **MEASURED** | `mfa_service._read_seed` |
| MFA, nopeusrajoitettu yritys | 0 | 0 | CODE-DERIVED | `mfa_service.py:278`: rajoitin ennen siemenen lukua |
| MFA, tilillä ei todentajaa | 0 | 0 | **MEASURED** | |
| Istunnon varmennus | 0 | 0 | CODE-DERIVED | `session_service.validate_session` |
| Istunnon uusiminen | – | – | NOT IMPLEMENTED | Erillistä uusimista ei ole |
| Uloskirjautuminen | 0 | 0 | CODE-DERIVED | |
| Salasanan vaihtaminen | – | – | NOT IMPLEMENTED | Arvio 0 |
| Tilin aktivointi: todentajan rekisteröinti | 1 | 0 | **MEASURED** palvelutasolla | `mfa_enrollment._create_pending`. HTTP-reittiä ei ole. |
| Tilin aktivointi: rekisteröinnin vahvistus | 0 | 1 | **MEASURED** palvelutasolla | `mfa_enrollment._confirm` |
| Tilin palauttaminen (palautuskoodi) | 0 | 0 | CODE-DERIVED | HMAC paikallisesti. HTTP-reittiä ei ole. |
| Käyttöoikeuksien tarkastaminen | 0 | 0 | CODE-DERIVED | `services/authorization.py` |
| Kylmäkäynnistys: 2 HMAC-salaisuutta | 0 | 2 | ESTIMATED | SSM SecureString, ks. `02` luku 2.5 |

Autentikaation KMS-kustannus on yksi Decrypt onnistunutta tai epäonnistunutta
MFA-yritystä kohden: 0,000003 USD.

### 7.8 Avainten ylläpito

E = tallennettuja kirjekuoria, historiaversiot mukaan lukien.

| Toiminto | KMS-kutsut | Luokka |
| --- | --- | --- |
| KMS:n automaattinen avainmateriaalin kierto | 0 kutsua, +1 USD/kk | CODE-DERIVED (`key_lifecycle.py`), hinta vahvistettu |
| Epookkikierto (rewrap) | 2 × E (ReEncrypt + Decrypt) | **MEASURED** |
| Rekey toiseen avaimeen | 2 × E | **MEASURED** |
| Reseal | 3 × E (D + G + D) | **MEASURED** |
| Varmuuskopiointi | 0 (salateksti kopioidaan sellaisenaan) | CODE-DERIVED |
| Palautuminen katastrofista | 2 × E Decrypt (eheysvaihe ja hyväksyntävaihe) | CODE-DERIVED, kierros MEASURED |

Esimerkki: 100 000 kirjekuoren rewrap on 200 000 kutsua = 0,60 USD.
Ylläpidon pyyntökustannus on merkityksetön. Sen kustannus syntyy
avainten päällekkäisyysajasta (`06` luku 3).
