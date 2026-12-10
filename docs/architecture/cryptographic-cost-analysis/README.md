# SEC-COST-01 – Kryptografisen arkkitehtuurin kustannusanalyysi

Laadittu 10.12.2026. Tämä hakemisto on **selvitys**, ei toteutus. Yhtään
tuotantokoodin, testin, migraation tai AWS-resurssin muutosta ei ole tehty,
eikä yhtään laskutettavaa AWS-operaatiota ole suoritettu.

Kysymys: kuinka edullisesti Sujuvastin (CareLog) nykyinen vahva
kryptografinen kerros voidaan ottaa käyttöön täysin serverless-pohjaisessa
AWS-tuotantoympäristössä tietoturvaa heikentämättä?

## 1. Tarkastettu lähdekoodi ja ympäristö

| Asia | Arvo |
| --- | --- |
| Työpuu | `.claude/worktrees/privacy`, haara `worktree-privacy` |
| Tarkastettu commit (backend) | `11038595118ecf55d3b8f162bbc916b8afc670cd` (`1103859`, = `main`) |
| Frontend (vain luettu Git-objekteista) | `development` @ `00c1f90`, hakemisto `CareLog-GUI/` |
| Viimeisin migraatio | `v022_organizations` |
| Mittauspäivä | 10.12.2026 |
| Mittausympäristö | Linux 7.0.0-44, Intel Core i3-1215U, Python 3.12.3, `cryptography` 41.0.7 (OpenSSL 3.0.13) |
| AWS-alue hinnoissa | eu-north-1 (Tukholma), ks. `04-aws-pricing.md` |

## 2. Tulokset lyhyesti

| Kysymys | Vastaus |
| --- | --- |
| Voidaanko nykyinen kryptografinen arkkitehtuuri säilyttää? | Kyllä. Yksikään kustannuslöydös ei edellytä sen muuttamista versiossa 1.0. |
| Maksullisia KMS-pääavaimia | **2** tuotantoympäristössä (business-field ja authenticator-seed). Kolmas vasta, kun kuittitallennus toteutetaan PRIV-01:n vaatimuksella. |
| Sujuvast 1.0:n avainhallinnan hinta | **2,00 USD/kk (24 USD/v)** ensimmäisenä vuonna. Pyyntökustannus 0 USD (alle 20 000 pyyntöä/kk). Avainkierrätyksen vaikutus: ks. `06-cost-scenarios.md` luku 3. |
| Alias-mallin säästö Nimimalliin verrattuna | Kiinteä kustannus sama. Pyyntömäärä 43–51 % pienempi (alias salattuna) tai 71–87 % pienempi (alias selväkielisenä). Yhden organisaation tasolla ero on senttejä kuukaudessa. |
| Tarvitaanko optimointia ennen 1.0-julkaisua? | Ei kustannussyistä. Liiketoimintakenttien salauksen (SEC-V1-05) suunnitteluun tarvitaan kuitenkin neljä sitovaa suunnittelusääntöä, ks. `10-recommended-implementation-plan.md`. |
| Skaalautuuko kaupalliseen käyttöön? | Kyllä, mutta lineaarisesti: 0,03–0,54 USD/organisaatio/kk normaalikäytössä. Raskas käyttö ilman optimointeja maksaa 5,7–10 USD/organisaatio/kk, mikä edellyttää optimoinnit OPT-02–OPT-05 ennen kaupallista 2.0-versiota. |
| Onko 5 USD:n kuukausibudjetti realistinen kryptografian osalta? | Kyllä ensimmäisenä vuonna (2 USD = 40 % budjetista). Ei, jos KMS:n automaattinen avainkierto otetaan käyttöön molemmille avaimille: kolmannesta vuodesta alkaen 6 USD/kk. |

## 3. Tärkeimmät havainnot

1. **Kirjekuorisalausta käyttää ajonaikaisesti vain MFA.** Liiketoimintakenttien
   AAD-tunnisteet on määritelty (`carelog/security/aad.py:82-133`), mutta
   yksikään palvelu ei kutsu salausta. Asiakkaiden, käyntien, kalenterin ja
   raporttien KMS-operaatiomäärä on tänään 0. Näiden toimintojen luvut ovat
   **arvioita** SEC-V1-05:n toteutuksesta, eivät mittauksia.
2. **Jokainen kenttäarvo on yksi KMS-kutsu.** `seal_field` tekee yhden
   GenerateDataKey-kutsun ja `open_field` yhden Decrypt-kutsun. Välimuistia ei
   ole. Mitattu: 10 000 asiakasta × 7 kenttää = 70 000 Decrypt-kutsua.
3. **Kiinteä kustannus hallitsee pientä käyttöä, pyyntökustannus suurta.**
   Yhdellä organisaatiolla 2 USD/kk on 97–100 % kustannuksesta kevyessä
   käytössä ja optimoidussa Alias-mallissa (optimoimaton Nimimalli,
   normaali: 80 %). 10 000 organisaatiolla kiinteä osuus on kenttäsalauksen
   skenaarioissa alle 1 % normaalissa ja raskaassa käytössä.
4. **KMS:n automaattinen kierto on kalliimpi kuin sovelluksen oma
   epookkikierto.** Automaattinen kierto nostaa avaimen hinnan pysyvästi
   3 USD:iin kuukaudessa. Sovelluksen oma rewrap-protokolla maksaa vain
   päällekkäisyysajan.
5. **Piilokustannukset ovat suurempia kuin KMS itse**, jos ne jäävät
   huomaamatta: VPC-rajapintapiste noin 7,67 USD/kk, toinen CloudTrail-polku
   2 USD / 100 000 tapahtumaa (6,7 kertaa KMS-pyynnön hinta).

## 4. Dokumentit

| # | Tiedosto | Sisältö |
| --- | --- | --- |
| 01 | `01-current-crypto-architecture.md` | Nykyinen arkkitehtuuri, toteutettu vs. suunniteltu |
| 02 | `02-kms-key-inventory.md` | Avaintarpeet, vaihtoehdot A–G, suositus |
| 03 | `03-operation-measurements.md` | Mittausmenetelmä, tulokset, toimintokohtaiset määrät |
| 04 | `04-aws-pricing.md` | Hinnat lähteineen, vahvistamattomat kohdat |
| 05 | `05-customer-profile-comparison.md` | Alias-malli vs. Nimimalli |
| 06 | `06-cost-scenarios.md` | Kustannusmalli 1–10 000 organisaatiolle |
| 07 | `07-optimization-assessment.md` | OPT-01–OPT-10 ja vertailumatriisi |
| 08 | `08-security-risk-assessment.md` | Muuttumattomat vaatimukset, hylätyt optimoinnit, Denial of Wallet |
| 09 | `09-cost-monitoring-plan.md` | Seuranta ja hälytysrajat |
| 10 | `10-recommended-implementation-plan.md` | Kustannusminimoitu toteutusjärjestys, riippumaton katselmointi |
| – | `measurements/` | Mittausharness, kustannusmalli ja niiden tulostiedostot |

## 5. Luokittelu

| Merkintä | Merkitys |
| --- | --- |
| **MEASURED** | Mitattu paikallisesti oikean adapterin läpi instrumentoidulla KMS-testiasiakkaalla |
| **CODE-DERIVED** | Johdettu lähdekoodin kutsuketjusta, ei ajettu |
| **ESTIMATED** | Suunnitelmaan (SEC-V1-05, PRIV-01) perustuva arvio |
| **NOT IMPLEMENTED** | Toimintoa ei ole koodissa |
| **UNKNOWN** | Ei luotettavasti arvioitavissa |

## 6. Rajoitukset

- **SEC-01–SEC-13:n hyväksyntäraportit, uhkamalli ja ADR-päätökset eivät ole
  tässä työpuussa.** `docs/security/` sisältää vain tiedoston
  `service-layer-authorization.md`. Kartoitus perustuu lähdekoodiin ja
  moduulien dokumentaatiomerkkijonoihin. Avainkierron vaadittu mekanismi ja
  jakso on siksi avoin kysymys (`10` luku 6).
- **AGENTS.md ei ole työpuussa** (`.gitignore`). Noudatettu käyttäjän yleisiä
  ohjeita ja PRIV-01-hakemiston dokumentaatiokäytäntöä.
- Mittaus tehtiin järjestelmän Pythonilla, jossa `cryptography` on 41.0.7
  eikä projektin lukitsema 51.0.1. Operaatiomääriin tällä ei ole vaikutusta,
  paikallisiin aika-arvoihin voi olla.
- KMS:n todellista viivettä, kiintiökäyttäytymistä, IAM-käytäntöjä ja
  CloudTrail-tapahtumien kokoa ei mitattu, koska AWS-kutsuja ei saanut tehdä.
- `docs/` on `.gitignore`-tiedostossa. Nämä tiedostot eivät näy
  `git status` -tulosteessa eivätkä siirry muihin työpuihin.
