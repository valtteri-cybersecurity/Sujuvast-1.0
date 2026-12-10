# 01 – Nykyinen kryptografinen arkkitehtuuri

Laadittu 10.12.2026, commit `1103859`. Tämä dokumentti ei toista
turvallisuusdokumentaatiota, vaan viittaa lähdekoodiin.

## 1. Luetut ja puuttuvat lähteet

| Lähde | Tila |
| --- | --- |
| `carelog/security/` (44 tiedostoa) | Luettu: kryptografian ydin kokonaan, tunnistautuminen kutsuketjujen osalta |
| `carelog/api/security_runtime.py`, `carelog/config/startup.py` | Luettu |
| `carelog/services/`, `carelog/database/repositories/` | Luettu salattavien kenttien lukupolkujen osalta |
| `tests/security/test_kms_key_provider.py`, `test_key_rotation.py` | Luettu mittausharnessin mallia varten |
| `docs/architecture/privacy-redesign/` (PRIV-01) | Luettu: 03, 04, 11, 15, 17 |
| `docs/security/service-layer-authorization.md` | Työpuussa, ei salausta koskeva |
| SEC-01–SEC-13:n uhkamalli, ADR:t ja hyväksyntäraportit | **Ei työpuussa.** Ei luettu. |
| `cryptographic-implementation-contracts.md`, `aurora-dsql-migration-plan.md`, `account-lifecycle.md` | Koodi viittaa näihin, **ei työpuussa** |
| `AGENTS.md` | **Ei työpuussa** |

Havainto: tehtävänannon vaihenumerot (SEC-07R Key Registry, SEC-08 Envelope,
SEC-09 Key Maintenance, SEC-11 Runtime Limits) poikkeavat moduulien
dokumentaatiomerkkijonojen numeroista (`key_registry.py`: SEC-08,
`envelope.py`: SEC-09, `key_rotation.py`: SEC-11). Tässä dokumentissa
käytetään tiedostonimiä, ei vaihenumeroita.

## 2. Kerrokset

| Kerros | Tiedosto | Tehtävä | KMS-kutsuja |
| --- | --- | --- | --- |
| Satunnaisuus ja tiivisteet | `tokens.py`, `csrf_token.py` | 256-bittiset tunnisteet, SHA-256 käyttötarkoitussidonnalla | Ei |
| AEAD | `aead.py` | AES-256-GCM, 12 tavun satunnainen nonce, versioitu hyötykuorma | Ei |
| AAD | `aad.py` | 61 tavun AAD: scope, käyttötarkoitus, resurssi, kenttä, tietue, revisio, DEK-tunniste | Ei |
| Avainhallinnan raja | `key_management.py` | `RuntimeKeyProvider`, `KeyContext`, `WrappedDataKey` | Ei itse |
| Avainrekisteri | `key_registry.py` | Sallitut KEK:t, ajonaikaiset oikeudet, salauskonteksti | Ei |
| Kirjekuorisalaus | `envelope.py` | `seal_field`, `open_field` | Adapterin kautta |
| KMS-adapteri | `kms_key_provider.py` | GenerateDataKey, Decrypt, ReEncrypt, uudelleenyritykset, aikarajat | **Kyllä** |
| Ylläpito | `key_rotation.py`, `envelope_reseal.py`, `envelope_verifier.py`, `key_maintenance*.py`, `key_retirement.py`, `key_lifecycle.py` | Rewrap, reseal, varmennus, hävityksen ehdot | Adapterin kautta |
| Palautuminen | `disaster_recovery.py`, `recovery_*.py` | Kahdeksan vaiheen palautusprotokolla | Adapterin kautta |
| Kehitysavaimet | `dev_key_provider.py`, `dev_keyring.py`, `dev_key_maintenance.py` | Muistinvarainen tarjoaja, vain development ja test | Ei |
| MFA-siemenet | `mfa_seed_protection.py` | Ainoa ajonaikainen kirjekuorisalauksen käyttäjä | Adapterin kautta |
| Käynnistysportti | `config/startup.py` | Tuotanto ei käynnisty ilman hyväksyttyä avaintarjoajaa | Ei |

## 3. Vastaukset kartoituskysymyksiin

### 3.1 Mitä tietoja salataan?

**Toteutettu:** vain TOTP-siemen (`mfa_seed_protection.py:57`, `:84`),
taulussa, jonka migraatio `v020_multi_factor_authentication.py` loi.

**Määritelty, ei toteutettu:** 16 liiketoimintakenttää
(`aad.py:82-103`): asiakkaan 7 kenttää, käynnin kuvaus, muistiinpanon sisältö,
kulun kuvaus, tallennetun matkan 2 kenttää, matkaosuuden 2 kenttää ja
käyttäjäprofiilin 2 kenttää. Yksikään palvelu tai repository ei kutsu
salausta: `carelog/services/`, `carelog/api/v1/` ja `carelog/reporting/`
eivät tuo kryptomoduuleja. `aad.py:31-37` nimeää vaiheen SEC-V1-05.

**Ei salata, koska ei tarvitse:** salasanat (Argon2id-tiiviste,
`passwords.py`), istunto- ja haastetunnisteet (SHA-256-tiiviste,
`tokens.py:45`), palautuskoodit (HMAC-SHA256, `mfa_recovery.py:114`),
nopeusrajoittimen tunnisteet (HMAC-SHA256, `rate_limiter.py:374`).

### 3.2 Millä tarkkuudella?

Kenttäarvo kerrallaan. Yksi `EncryptedEnvelope` suojaa yhden kentän yhden
revision (`envelope.py:73-102`). AAD sitoo sen scopeen, kenttään, tietueeseen,
revisioon ja DEK-tunnisteeseen (`aad.py:150-197`). Selvätekstin enimmäiskoko
on 65 535 tavua (`aead.py:29`).

### 3.3 Milloin uusi DEK generoidaan?

Jokaisessa `seal_field`-kutsussa (`envelope.py:174`). Moduulin sääntö:
"This module has no way to encrypt with an existing DEK." Uudelleenyritys
luo aina uuden DEK:n. MFA:ssa tämä tapahtuu rekisteröinnin alussa
(`mfa_enrollment.py:439-457`).

### 3.4 Milloin olemassa oleva DEK avataan?

Jokaisessa `open_field`-kutsussa (`envelope.py:207`): "Every call unwraps
the key again." MFA:ssa kirjautumisen toisessa vaiheessa
(`mfa_service.py:429-457`) ja rekisteröinnin vahvistuksessa
(`mfa_enrollment.py:486-515`).

### 3.5 Voidaanko samaa DEK:iä käyttää useassa operaatiossa?

Salaukseen **ei**. `aead.py:13-15`: avaimella salataan tasan kerran, koska
nonce on satunnainen ja avaimen uudelleenkäyttö vaarantaisi GCM:n.
Purkamiseen sama DEK voidaan avata rajattomasti, mutta jokainen avaus on uusi
KMS-kutsu, koska mitään ei pidetä muistissa (`envelope.py:15-17`,
`kms_key_provider.py:10-12`).

### 3.6 Mitkä toiminnot edellyttävät KMS-kutsua?

| Toiminto | KMS-operaatio | Lähde |
| --- | --- | --- |
| Kentän salaus | GenerateDataKey (AES_256) | `kms_key_provider.py:405` |
| Kentän purku | Decrypt, aina eksplisiittisellä KeyId:llä | `kms_key_provider.py:439` |
| KEK-rewrap ja avaimen vaihto | ReEncrypt | `kms_key_provider.py:583` |
| Uuden kirjekuoren varmennus | Decrypt | `envelope_verifier.py:42` |
| Reseal | Decrypt + GenerateDataKey + Decrypt | `envelope_reseal.py:66` |
| Palautumisen eheystarkistus | Decrypt jokaiselle arvolle, kahdesti | `disaster_recovery.py:903-906`, `:922-934`, `:1594` |

Adapteri ei kutsu operaatioita Encrypt, DescribeKey, GenerateRandom,
GenerateMac tai ListKeys. Mittaus vahvisti tämän: muita kutsuja 0 kpl.

### 3.7 Mitkä toiminnot ovat kokonaan paikallisia?

AES-256-GCM-salaus ja -purku, AAD:n rakentaminen, rekisterin tarkistukset,
TOTP-koodin laskenta, Argon2id, tunnistetiivisteet, HMAC-pseudonymisointi,
CSRF-tunnisteet, istunnon varmennus ja käyttöoikeustarkastukset.

### 3.8 Mitkä toiminnot käyttävät erillisiä käyttötarkoituksia?

Kaksi hyväksyttyä käyttötarkoitusta (`key_management.py:85-92`):

| Käyttötarkoitus | Ajonaikainen kyvykkyys | Käyttäjä tänään |
| --- | --- | --- |
| `business-field` | `business-runtime` | Ei kukaan |
| `authenticator-seed` | `mfa-runtime` | MFA |

Oikeudet ovat taulukossa `RUNTIME_GRANTS` (`key_registry.py:101-124`).
Ristiinkäyttö hylätään ennen KMS-kutsua (mitattu: 0 kutsua).

Kaksi HMAC-avainta on avainrekisterin ulkopuolella: nopeusrajoittimen
pseudonymisointiavain ja palautuskoodien tiivisteavain. Niiden lähde on
avoin päätös (`mfa_recovery.py`: "the approved key purposes do not have a
recovery digest purpose yet").

### 3.9 Mitkä komponentit voivat aiheuttaa tarpeettomia operaatioita?

Tänään vain yksi: `_create_pending` yrittää uutta tunnistetta enintään
`MAX_ID_ATTEMPTS` kertaa, ja jokainen yritys sinetöi siemenen uudelleen
(`mfa_enrollment.py:392-431`). Törmäys on käytännössä mahdoton, joten
vaikutus on nolla.

Kun SEC-V1-05 kytketään nykyisiin kyselyihin, tarpeettomia operaatioita
aiheuttaisivat:

| Komponentti | Ongelma | Lähde |
| --- | --- | --- |
| Asiakaslista | `SELECT *` palauttaa kaikki 7 kenttää, frontendin valmisteltu HTTP-yhdyskäytävä käyttää kahta | `select_clients.py`, `CareLog-GUI/src/api/visitApi.ts:194` |
| Suunnitellut käynnit | Rivi sisältää asiakkaan nimet, työntekijän nimen ja kuvauksen, yhdyskäytävä ei käytä niistä yhtään | `select_planned_visits.py`, `visitApi.ts:223` |
| Viikkoyhteenveto | Käyttää samaa kyselyä kuin viikkokalenteri, tarvitsee vain työntekijöiden nimet | `services/visits.py:817`, `services/planning.py:229` |
| Työaika-, kilometri- ja kuluraportit | Sama raporttikysely lukee asiakkaiden nimet, vaikka raportti ei näytä niitä | `select_visit_report_rows.py:94-98` |
| Liitokset | Sama asiakas ja työntekijä toistuu jokaisella käyntirivillä | `select_week_visits.py` |

### 3.10 Mitkä arkkitehtuuripäätökset estävät optimointeja?

| Päätös | Estää | Lähde |
| --- | --- | --- |
| Yksi DEK salaa tasan yhden arvon | DEK:n jakamisen kenttien tai tietueiden kesken | `aead.py:13-15`, `envelope.py:11-13` |
| Selväkielistä DEK:iä ei pidetä muistissa | DEK-välimuistin | `envelope.py:15-17`, `kms_key_provider.py:10-12` |
| Rekisterissä jokaisella merkinnällä oma `backend_reference`, `kek_id` kuuluu yhdelle käyttötarkoitukselle | Yhden yhteisen KMS-avaimen | `key_registry.py:669-686` |
| Jokaisella käyttötarkoituksella tasan yksi aktiivinen merkintä | Käyttämättömän käyttötarkoituksen avaimen jättämisen pois | `key_registry.py:689-699` |
| Taustaviite on täysi avain-ARN, ei alias | Usean ympäristön jakaman aliaksen | `kms_key_provider.py:777-807` |
| Alempi ympäristö ei käytä tuotannon avaimia | Staging-ympäristön jakamisen tuotannon avaimilla | `disaster_recovery.py` moduuliteksti, `key_registry.py:37-38` |
| Uusi kirjekuori varmennetaan riippumattomasti ennen vaihtoa | Rewrapin tekemisen yhdellä kutsulla | `key_rotation.py:213-229` |
| SDK tekee yhden yrityksen, adapteri enintään kaksi | – (rajaa kustannuspiikkiä) | `kms_key_provider.py:74`, `:199-205` |

Lisäksi kolme nykyistä SQL-rakennetta ei toimi salatekstillä, mikä on
SEC-V1-05:n suunnittelurajoite eikä kustannusoptimointi:

- `ORDER BY last_name, first_name` (`select_clients.py`)
- `c.first_name || ' ' || c.last_name` ja `GROUP BY` nimillä
  (`select_visit_report_rows.py:98`, `:157-159`)
- `WHERE lower(email) = lower(%s)` (`select_login_account.py`)

## 4. Toteutettu, suunniteltu ja vahvistamaton

| Asia | Tila |
| --- | --- |
| AES-256-GCM, AAD v1, kirjekuorisalaus, avainrekisteri, KMS-adapteri, rewrap, reseal, palautusprotokolla | **Toteutettu** ja testattu väärennetyllä KMS-asiakkaalla |
| MFA-siementen salaus | **Toteutettu** |
| Liiketoimintakenttien salaus (SEC-V1-05) | **Suunniteltu.** AAD-tunnisteet on, toteutusta ei. |
| Organisaation sidonta AAD:hen | **Suunniteltu.** Vaatii uuden AAD-version (`aad.py:31-37`). |
| Tuotannon avaintarjoajan hyväksyntä | **Ei tehty.** `PRODUCTION_APPROVED_PROVIDERS` on tyhjä (`startup.py:85`), joten tuotanto ei käynnisty. |
| Ajonaikaisen kokoonpanon rakentaja | **Ei ole.** `build_runtime_from_environment` epäonnistuu aina (`security_runtime.py:94-115`). |
| KMS-asiakkaan asetukset, virhekoodit, IAM- ja avainkäytännöt, ReEncrypt-oikeudet | **Vahvistamaton.** `kms_key_provider.py:30-33` edellyttää erillistä pilvikatselmusta. |
| HMAC-avainten lähde | **Avoin päätös** |
| Palautumisen todistusavainten hallussapito | **Avoin päätös** (`disaster_recovery.py` jäännösriskit) |
| EnvelopeStore-toteutus tietokannassa | **Ei ole.** `key_rotation.py:28-29`: "There is no production schema yet." |
| Kuittitallennus, GPS-mittaus, Excel-vienti, kuukausi- ja vuosinäkymä | **Ei toteutettu** |
