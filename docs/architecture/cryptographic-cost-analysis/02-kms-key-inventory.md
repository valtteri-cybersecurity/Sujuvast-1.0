# 02 – KMS-pääavainten inventaario ja avainmäärän suositus

Laadittu 10.12.2026, commit `1103859`. Hinnat: `04-aws-pricing.md`.

## 1. Mistä maksullinen avain syntyy

Maksullinen on vain **AWS KMS Customer Managed Key (CMK)**: 1 USD/kk
tuntiperusteisesti. DEK:t, kentät, tietueet, asiakkaat, organisaatiot ja
salauskontekstit eivät ole KMS-avaimia eivätkä maksa kuukausimaksua. AWS:n
hinnaston mukaan data-avaimista ei peritä muuta kuin API-kutsun hinta.

## 2. Nykyiset avaintarpeet

### 2.1 KeyPurpose-määritykset

| KeyPurpose | AAD-käyttötarkoitus | Kyvykkyys | Tila | KMS-avain |
| --- | --- | --- | --- | --- |
| `business-field` | `PURPOSE_BUSINESS_FIELD = 1` | `business-runtime` | Määritelty, ei käytössä | Rekisteri vaatii |
| `authenticator-seed` | `PURPOSE_AUTHENTICATOR_SEED = 2` | `mfa-runtime` | Käytössä | Rekisteri vaatii |

Lähde: `key_management.py:85-92`, `key_registry.py:101-124`.

### 2.2 Avainrekisterin säännöt, jotka määräävät avainmäärän

| Sääntö | Vaikutus | Lähde |
| --- | --- | --- |
| Jokaisella hyväksytyllä käyttötarkoituksella on tasan yksi aktiivinen merkintä | Vähintään 2 merkintää ympäristöä kohden | `key_registry.py:689-699` |
| Kahdella merkinnällä ei saa olla samaa `backend_reference`-arvoa | Jokainen merkintä on eri KMS-avain | `key_registry.py:680-681` |
| `kek_id` kuuluu yhdelle käyttötarkoitukselle | Käyttötarkoitukset eivät voi jakaa avainta | `key_registry.py:682-686` |
| Taustaviitteen on oltava täysi avain-ARN | Aliaksen takana ei voi vaihtaa avainta | `kms_key_provider.py:777-807` |
| Rekisteri kuvaa yhden ympäristön | Ympäristöt eivät jaa avaimia | `key_registry.py:37-38` |

**Nykyinen koodi vaatii siis tasan kaksi KMS-avainta ympäristöä kohden**, ja
kierron aikana tilapäisesti kolme tai neljä (vanha epookki `decrypt-only`,
uusi `active`).

### 2.3 KEK- ja DEK-rakenne

```
KMS CMK (KEK, käyttötarkoituskohtainen)          maksullinen, 2 kpl
  └── DEK (AES-256, yksi jokaista kenttäarvoa kohden)   ei kuukausimaksua
        └── kenttäarvo (AES-256-GCM, AAD v1)
```

Mekanismi sitoo DEK:n crypto scopeen kahdessa kohdassa: KMS:n
salauskontekstissa (`app`, `scope`, `purpose`, `profile`,
`key_registry.py:449-472`) ja AAD:ssä (`aad.py:150-197`). Kun scope on
organisaatiokohtainen, eristys ei tarvitse organisaatiokohtaista
KMS-avainta. **Tänään scope on yksi koko ajoympäristölle**
(`api/security_runtime.py:51`): organisaatiokohtaista scopea ei ole kytketty
eikä tallennettu, ja ainoa ajonaikainen käyttäjä (MFA) käyttää
ympäristön scopea. Organisaatiokohtainen scope ja uusi AAD-versio ovat
kahden avaimen suosituksen **edellytys** (SEC-V1-05).

### 2.4 Auth-kerroksen avaintarpeet

| Tarve | Avaintyyppi | KMS-avain? |
| --- | --- | --- |
| TOTP-siemenet | Kirjekuorisalaus, `authenticator-seed` | Kyllä (CMK 2) |
| Salasanat | Argon2id, ei avainta eikä pepperiä | Ei |
| Istunto-, haaste- ja palautustunnisteet | SHA-256, ei avainta | Ei |
| CSRF | Satunnaistunniste, ei avainta | Ei |
| Nopeusrajoittimen pseudonymisointi | 32 tavun HMAC-salaisuus (`rate_limiter.py:374`) | Ei suoraan, ks. 2.5 |
| Palautuskoodien tiivisteet | 32 tavun HMAC-salaisuus (`mfa_recovery.py:114`) | Ei suoraan, ks. 2.5 |

### 2.5 Avainrekisterin ulkopuoliset salaisuudet

Kaksi HMAC-salaisuutta pitää toimittaa funktiolle käynnistyksessä. Niitä ei
saa tallentaa ympäristömuuttujiin selväkielisinä. Vaihtoehdot:

| Vaihtoehto | Kiinteä USD/kk | Pyynnöt | Huomio |
| --- | ---: | --- | --- |
| SSM Parameter Store, SecureString, standard, AWS:n hallinnoima avain `aws/ssm` | 0 | 1 KMS Decrypt / salaisuus / kylmäkäynnistys | Avainkäytäntöä ei voi rajata itse. Pääsy rajataan IAM:llä parametriin. |
| Sama, mutta oma CMK ("runtime-secrets") | 1 | Sama | Oma avainkäytäntö ja erillinen auditointi |
| Secrets Manager | 0,80 (2 × 0,40) | 0,05 USD / 10 000 API-kutsua + KMS | Kallein, ei lisähyötyä tässä |
| KMS HMAC -avaimet (GenerateMac) | 2 | Jopa 8 KMS-kutsua / kirjautumisyritys | Hylätään: viive ja kustannus kasvavat jokaisella yrityksellä |

Suositus: SSM SecureString. Avaimen valinta (`aws/ssm` vai oma CMK) on
Security-agentin päätös. Tässä analyysissä peruslaskelma käyttää
`aws/ssm`-avainta (0 USD) ja herkkyystarkastelu omaa CMK:ta (+1 USD).

### 2.6 Ylläpito- ja palautusavaimet

| Tarve | Avain | Huomio |
| --- | --- | --- |
| Rewrap (ReEncrypt) | Samat CMK:t, eri IAM-rooli | Ei uutta avainta |
| Reseal | Samat CMK:t, tilapäinen rooli | Ei uutta avainta |
| Varmentaja | Samat CMK:t, vain Decrypt | Ei uutta avainta |
| Epookkikierto | Uusi CMK vanhan rinnalle | +1 USD/kk käyttötarkoitusta kohden päällekkäisyysajan |
| Varmuuskopion todistus | Varmuuskopion haltijan avain | Oltava eri kuin pääkirjan (`disaster_recovery.py` moduuliteksti). Hallussapito avoin. |
| Poistopääkirjan todistus | Pääkirjan haltijan avain | Sama |

Todistusavaimia käytetään vain palautuksessa. Ne voivat olla sovelluksen
ulkopuolella säilytettäviä avaimia (0 USD) tai kaksi KMS-avainta
(2 USD/kk). Päätös ei kuulu tähän vaiheeseen.

### 2.7 Tallennuspalvelujen salaus

| Palvelu | Oletus | Hinta | Huomio |
| --- | --- | ---: | --- |
| Aurora DSQL | AWS:n omistama avain | 0 | Vahvistamaton tässä selvityksessä |
| S3 (kuitit) | PRIV-01 vaatii oman KMS-avaimen (`17-processor-and-aws-architecture.md` luku 6) | 1 | Vasta kun kuittitallennus toteutetaan |
| CloudWatch Logs, Lambdan ympäristömuuttujat | AWS:n omistama avain | 0 | Lokeissa ei ole asiakastietoja |

### 2.8 Ympäristöt

| Ympäristö | Avaintarjoaja | KMS-avaimia | USD/kk |
| --- | --- | ---: | ---: |
| development | `DevKeyProvider` (muistissa) | 0 | 0 |
| test, CI | `DevKeyProvider` | 0 | 0 |
| staging | Käsitellään tuotantotilana (`startup.py`), vaatii hyväksytyn tarjoajan ja omat avaimet | 2 | 2, jos pysyvä |
| production | `KmsKeyProvider` | 2 | 2 |

Staging-avaimet voidaan luoda vain testijakson ajaksi, koska avaimen hinta
on tuntiperusteinen: kahden avaimen viikon testijakso maksaa noin 0,46 USD.
Poistoa odottavan avaimen laskutus on vahvistamatta (`04` luku 5).

## 3. Vaihtoehtojen arviointi

Kierrätyskustannus on ilmoitettu KMS:n automaattisella kierrolla kolmannesta
vuodesta alkaen (avain maksaa silloin 3 USD/kk).

| | A: 1 avain | B: 2 avainta | C: 3 avainta | E: organisaatiokohtaiset | G: hierarkkinen |
| --- | --- | --- | --- | --- | --- |
| Rakenne | Molemmat käyttötarkoitukset samalla avaimella, erottelu salauskontekstilla | business-field + authenticator-seed | B + runtime-secrets tai kuitit | 1–2 avainta jokaiselle organisaatiolle | B + organisaatiokohtainen haara-avain tietokannassa |
| Kiinteä USD/kk | 1 | 2 | 3 | 1–2 × organisaatiot | 2 |
| Automaattikierrolla, vuosi 3+ | 3 | 6 | 9 | 3–6 × organisaatiot | 6 |
| Käyttöoikeuksien eristys | Vain IAM-ehdolla `kms:EncryptionContext:purpose`. Virhe ehdossa avaa molemmat. | Avainkäytäntö ja IAM avainkohtaisesti | Kuten B, lisäksi salaisuudet erillään | Vahvin | Kuten B. Haara-avaimen eristys sovelluksen varassa. |
| Vaarantumisen vaikutusalue | Kaikki salattu tieto | Yksi käyttötarkoitus | Yksi käyttötarkoitus | Yksi organisaatio | KMS-avain: käyttötarkoitus. Haara-avain: yksi organisaatio välimuistin eliniän ajan. |
| Palautettavuus | Yksi avain on yksittäinen vikapiste | Kaksi riippumatonta | Kolme riippumatonta | Avainten määrä vaikeuttaa palautusta | Lisäksi haara-avainvarasto palautettava |
| Auditointi | Avaintaso ei erota käyttötarkoituksia, vain konteksti | Avainkohtainen CloudTrail ja metriikat | Kuten B | Organisaatiokohtainen | Useimmat purut eivät näy KMS-lokissa |
| Yhteensopivuus Security Layerin kanssa | **Ei.** Rekisteri hylkää jaetun viitteen. | **Kyllä**, sellaisenaan | Kyllä, jos kolmas avain on rekisterin ulkopuolella | **Ei.** Rekisteri on ympäristökohtainen, yksi aktiivinen merkintä. | **Ei sellaisenaan.** Uusi tarjoaja ja välimuisti. |
| Tarvittavat muutokset | Rekisterin kaksi sääntöä, IAM-ehdot, testit | Ei mitään | Ei koodimuutoksia | Rekisterin ja tarjoajan uudelleensuunnittelu | Uusi `RuntimeKeyProvider`, avainvarasto, välimuistipolitiikka |
| Turvallisuusriski | Käyttötarkoitusten erottelu heikkenee | Ei uutta | Ei uutta | Operatiivinen monimutkaisuus | Avain muistissa, mitätöinnin viive |
| Arvio | **REJECT** | **Suositus** | Hyväksyttävä, jos Security vaatii | **REJECT** kustannuksen vuoksi | **DEFER** versioon 2.0 |

**Vaihtoehto D (vaatimuksista johdettu optimi)** on sama kuin B: kaksi avainta.

**Vaihtoehto F (jaetut pääavaimet, organisaatiokohtaiset data-avaimet)** on
nykyinen arkkitehtuuri: jokainen DEK on sidottu organisaation scopeen
salauskontekstilla ja AAD:llä, ja KEK on jaettu. Se on siis B:n sisältö eikä
erillinen vaihtoehto. Huomio: AAD v1 ei vielä sido organisaatiotunnistetta
(`aad.py:31-37`). Organisaatiokohtaista scopea ei myöskään ole vielä kytketty, joten
SEC-V1-05:n on toteutettava se ja uusi AAD-versio ennen
liiketoimintakenttien salausta.

### 3.1 Vaihtoehto E lukuina

| Organisaatioita | 1 avain/org, USD/kk | 2 avainta/org, USD/kk | 2 avainta/org automaattikierrolla, vuosi 3+ |
| ---: | ---: | ---: | ---: |
| 1 | 1 | 2 | 6 |
| 100 | 100 | 200 | 600 |
| 1 000 | 1 000 | 2 000 | 6 000 |
| 10 000 | 10 000 | 20 000 | 60 000 |

Lisäksi KMS:n resurssikiintiö on 100 000 avainta aluetta kohden.
Organisaatiokohtainen avain voi olla 2.0:n maksullinen lisäominaisuus
(asiakkaan oma avain, kryptografinen poisto), mutta ei oletus.

## 4. Suositus

| Vaihe | Maksullisia CMK-avaimia | USD/kk |
| --- | ---: | ---: |
| Sujuvast 1.0, tuotanto | **2** | 2,00 |
| + kuittitallennus PRIV-01:n vaatimuksella | 3 | 3,00 |
| + oma avain HMAC-salaisuuksille, jos Security vaatii | +1 | +1,00 |
| + pysyvä staging | +2 | +2,00 |
| + Multi-Region-replikat, jos palautumisvaatimus edellyttää toista aluetta | +2 | +2,00 |
| Sujuvast 2.0, 10 000 organisaatiota | 2–3 | 2,00–3,00 |

Perustelut:

1. Kaksi on pienin määrä, jonka nykyinen avainrekisteri hyväksyy, ja se
   toteuttaa käyttötarkoitusten erottelun avaintasolla.
2. Yksi avain säästäisi 12 USD vuodessa, mutta vaatisi hyväksytyn
   rekisterin sääntöjen löysäämistä ja siirtäisi erottelun yhden IAM-ehdon
   varaan. Säästö ei perustele muutosta.
3. Organisaatioiden eristys toteutetaan DEK-tasolla (scope ja AAD), kun
   SEC-V1-05 kytkee organisaatiokohtaisen scopen. Organisaatiokohtainen
   KMS-avain ei lisää eristystä suhteessa hintaansa.
4. Avainmäärä ei kasva organisaatioiden mukana, joten kiinteä kustannus
   organisaatiota kohden lähestyy nollaa.

### 4.1 Hylätty poikkeus: käyttämätön käyttötarkoitus

Jos 1.0 julkaistaan ilman liiketoimintakenttien salausta, `business-field`-
avaimella ei ole yhtään käyttäjää, mutta rekisteri vaatii sen silti.
Rekisterin säännön muuttaminen sallimaan provisioimaton käyttötarkoitus
säästäisi 1 USD/kk (50 % 1.0:n kryptokustannuksesta). Tämä olisi
hyväksytyn turvallisuuskerroksen muutos 12 USD:n vuosisäästön vuoksi, ja
säästö päättyisi, kun SEC-V1-05 otetaan käyttöön. Se on luokiteltu
**REJECT** (`07` OPT-01b). Suositus on kaksi avainta.
