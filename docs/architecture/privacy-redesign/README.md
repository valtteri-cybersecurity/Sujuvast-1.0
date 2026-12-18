# PRIV-01 – Tietosuojalähtöinen tietomalli ja vaatimustenmukaisuusarkkitehtuuri

Laadittu 10.12.2026. Tämä hakemisto on Sujuvast 1.0:n (CareLog-koodikanta)
tietomalliuudistuksen suunnitelma. Se on **arkkitehtuuri- ja
suunnitteludokumentaatio**, ei tietoturva-auditointi, ei GDPR- tai
DPA-auditointi eikä toteutus. Mikään tässä kuvattu vaatimus ei ole
täytetty pelkän suunnitelman perusteella.

Suunnitteluperiaate: **Sujuvast tallentaa tietoa tehdystä työstä, ei
tarpeetonta tietoa ihmisistä.**

**Revisio 2 (10.12.2026):** nykyistä henkilöasiakasrakennetta ei poisteta.
Se säilyy Nimimallina (aikaisintaan 2.0), ja Alias-malli (käyttöliittymässä
Kutsumanimi) rakennetaan sen rinnalle versioon 1.0. Dokumentti 20 kirjaa
muuttuneet päätökset ja on ristiriitatilanteessa voimassa dokumentteihin
01–19 nähden. Tuhoava migraatiovaihe on poistettu suunnitelmasta.

## 1. Lähtötilanne ja tarkastettu työpuu

| Asia | Arvo |
| --- | --- |
| Työpuu | `.claude/worktrees/privacy`, haara `worktree-privacy` |
| Lähtöcommit (backend, dokumentit) | `1103859` (= `main` = `origin/development`) |
| Frontendin lähde | paikallinen `development`, commit `00c1f90` (4 committia edellä `origin/development`:a, hakemisto `CareLog-GUI/`), luettu Git-objekteista haaraa vaihtamatta |
| Viimeisin migraatio | `v022_organizations` |
| Lähdetarkistusten päivä | 9.12.2026 |
| Muutetut tiedostot | vain tämä hakemisto |

Epävarmuudet, jotka johtuvat muiden agenttien keskeneräisestä työstä:

- **Security-agentti (SEC-V1-04, SEC-V1-05).** Commitoimattomat muutokset
  eivät näy tässä työpuussa. Muistiinpanojen mukaan SEC-V1-04 koskee samoja
  migraatiotiedostoja (`postgres_migrate.py`, `postgres_permissions.py`).
  Seuraava vapaa migraationumero voi siksi olla suurempi kuin v023. Tässä
  suunnitelmassa migraatioilla on symboliset tunnisteet PM-01–PM-07, ja
  numerot lukitaan vaiheessa PRIV-02 (ks. dokumentti 09).
- **Frontend-agentti.** `development`-haaran commitin `00c1f90` jälkeiset
  commitoimattomat muutokset eivät ole mukana. Frontend-kartoitus kuvaa
  commitin `00c1f90` tilaa.
- **AGENTS.md ja CLAUDE.md** on jätetty Gitin ulkopuolelle (`.gitignore`),
  eikä niitä ole tässä työpuussa. Niitä ei siksi voitu lukea.
  Dokumentaatiokäytännöt on johdettu tiedostoista
  `docs/aurora_dsql_compatibility.md` ja
  `docs/security/service-layer-authorization.md`.
- **`docs/security/aurora-dsql-migration-plan.md`** ja
  `docs/security/account-lifecycle.md`, joihin koodi ja muistiinpanot
  viittaavat, eivät ole työpuussa (paikallisia, ei versionhallinnassa).
- **`docs/` on `.gitignore`-tiedostossa.** Tämän hakemiston tiedostot eivät
  näy `git status` -tulosteessa eivätkä siirry muihin työpuihin, ellei niitä
  kopioida tai lisätä pakottamalla. Ks. dokumentin 09 luku 2.

Ennen toteutuksen aloittamista tehdään yhteensopivuustarkistus (vaihe
PRIV-02, dokumentti 09 luku 4).

## 2. Lukujärjestys

Lue ensin 20, sitten 03 ja 11, jos tarvitset vain päätökset. Toteuttava agentti lukee
oman vaiheensa dokumentista 09 ja sen viittaamat luvut.

| # | Tiedosto | Sisältö | Lukija |
| --- | --- | --- | --- |
| 01 | `01-current-data-model.md` | Nykyinen tietomalli, ER-kaavio, tietovirrat, toteutettu vs. suunniteltu | Kaikki |
| 02 | `02-dependency-mapping.md` | Kenttä- ja tiedostokohtaiset riippuvuudet, kenttäluokittelu | DB, backend, frontend |
| 03 | `03-target-data-model.md` | Tavoitetietomalli taulu kerrallaan | Kaikki |
| 04 | `04-data-model-comparison.md` | Nykyisen ja uuden mallin vertailu | Kaikki |
| 05 | `05-backend-change-plan.md` | Backendin tiedostokohtaiset ohjeet | Backend |
| 06 | `06-api-contracts.md` | Lukittavat API-sopimukset | Backend, frontend |
| 07 | `07-frontend-change-plan.md` | Näkymä- ja tiedostokohtaiset muutokset | Frontend |
| 08 | `08-migration-plan.md` | Lisäävät migraatiot PM-01–PM-07 | DB, ylläpito |
| 09 | `09-parallel-implementation-plan.md` | Vaiheet, riippuvuudet, työlinjat, yhteiset tiedostot | Koordinaattori |
| 10 | `10-test-and-acceptance-plan.md` | Hyväksyntätestit AT-01–AT-24 | Testaus |
| 11 | `11-open-decisions.md` | Avoimet arkkitehtuuri- ja oikeudelliset päätökset | Päättäjä |
| 12 | `12-gdpr-architecture-requirements.md` | GDPR-vaatimukset GDPR-REQ-001–024 | Tietosuoja |
| 13 | `13-dpa-architecture-requirements.md` | DPA-vaatimukset DPA-REQ-001–014, offboarding | Tietosuoja, ylläpito |
| 14 | `14-data-inventory-and-processing-flows.md` | Tietoryhmät, käyttötarkoitukset, tietovirrat | Tietosuoja |
| 15 | `15-data-retention-and-deletion.md` | Elinkaari, säilytys, poistaminen, varmuuskopiot | Tietosuoja, ylläpito |
| 16 | `16-data-subject-rights.md` | Rekisteröityjen oikeuksien toteutus | Tietosuoja, backend |
| 17 | `17-processor-and-aws-architecture.md` | Käsittelyketju, AWS, alikäsittelijät | Infra, tietosuoja |
| 18 | `18-compliance-traceability-matrix.md` | Jäljitettävyysmatriisi | Kaikki |
| 19 | `19-compliance-documentation-roadmap.md` | Virallisten dokumenttien valmistelusuunnitelma | Päättäjä |
| 20 | `20-revision-2-profile-architecture.md` | **Revisio 2:** profiiliarkkitehtuuri, kumotut kohdat, päivitetty vaiheistus PRIV-02–PRIV-13 | Kaikki, **lue ensin** |

## 3. Tunnisteet

| Etuliite | Merkitys | Määritelty |
| --- | --- | --- |
| `PRIV-DATA-nnn` | Sujuvastin oma tietomallivaatimus | 03 luku 2 |
| `GDPR-REQ-nnn` | GDPR:stä johdettu arkkitehtuurivaatimus | 12 |
| `DPA-REQ-nnn` | Käsittelysopimuksesta johdettu vaatimus | 13 |
| `PM-nn` | Tietokantamigraatio (symbolinen) | 08 |
| `PRIV-xx-n` | Toteutusvaihe (DB, BE, FE, GPS, INF, DOC, ACC) | 09 |
| `AT-nn` | Hyväksyntätesti | 10 |
| `OD-A-nn`, `OD-L-nn` | Avoin arkkitehtuuri- tai oikeudellinen päätös | 11 |

## 4. Vaatimusten luokittelu

Jokaisen GDPR- ja DPA-vaatimuksen kohdalla on merkitty sen luonne:

| Merkintä | Merkitys |
| --- | --- |
| **[SITOVA]** | Sitova oikeudellinen vaatimus (asetus tai laki) |
| **[OHJE]** | Viranomaisen tulkinta tai ohjeistus (EDPB, tietosuojavaltuutettu, Verohallinto) |
| **[SOPIMUS]** | Palveluntarjoajan sopimusehto (AWS) |
| **[SUOSITUS]** | Suositeltu tekninen ratkaisu |
| **[SUJUVAST]** | Sujuvastin vapaaehtoinen, lakisääteistä vähimmäistasoa tiukempi vaatimus |

## 5. Lähteet ja niiden tarkistus 9.12.2026

| Lähde | Tila | Huomio |
| --- | --- | --- |
| EUR-Lex, asetus (EU) 2016/679 | **Vahvistamatta** | Kaikki kolme kokeiltua osoitetta palauttivat tyhjän vastauksen (HTTP 202). Artiklaviittaukset perustuvat asetuksen tunnettuun tekstiin. Tarkista selaimella ennen virallisia dokumentteja. |
| GDPR:n muutokset (Digital Omnibus, menettely 2025/0360(COD)) | **Vahvistamatta virallisesta lähteestä** | Toissijaisten lähteiden mukaan muutosta ei ollut hyväksytty marraskuun 2026 lopussa. Tarkista EUR-Lexistä tai parlamentin lainsäädäntöseurannasta. |
| EDPB Guidelines 07/2020 (rekisterinpitäjä ja käsittelijä) | Vahvistettu | Lopullinen versio 7.7.2021 |
| EDPB Guidelines 4/2019 (25 artikla) | Vahvistettu | Lopullinen v2.0, 20.10.2020 |
| EDPB Guidelines 01/2022 (oikeus saada pääsy tietoihin) | Vahvistettu | Lopullinen v2.1, 17.4.2023 |
| EDPB Guidelines 9/2022 (tietoturvaloukkausilmoitukset) | Vahvistettu | Lopullinen v2.0, 4.4.2023 |
| EDPB Guidelines 01/2025 (pseudonymisointi) | Vahvistettu luonnoksena | v1, 17.1.2025, julkinen kuuleminen päättynyt. Lopullista versiota ei näkynyt. |
| EDPB Guidelines 02/2026 (anonymisointi) | Havaittu | Kuuleminen 8.7.–30.10.2026. Ei lopullinen. |
| tietosuoja.fi, vaikutustenarviointia edellyttävät käsittelytoimet | Vahvistettu | Päivitetty 21.12.2018. Sijaintitiedot ovat luettelossa yhdeksän kriteerin kanssa. |
| tietosuoja.fi, henkilötietojen käsittelijän velvollisuudet | Vahvistettu | Sopimuksen vähimmäissisältö ja alikäsittelijälupa |
| Finlex, kirjanpitolaki 1336/1997 2:10 | **Vahvistamatta** | Sivu palautti vain navigaation. Säilytysaikoja ei saa lukita tämän suunnitelman perusteella. |
| Finlex, tietosuojalaki 1050/2018 | **Vahvistamatta** | Sama syy |
| vero.fi, Ajoneuvojen kulut (liikkeen- ja ammatinharjoittaja) | Vahvistettu | Päivitetty 29.6.2022. Ajopäiväkirjan sisältövaatimukset, ks. OD-L-05. |
| AWS GDPR Center | Vahvistettu | Ei päivämäärää. EU–US Data Privacy Framework ei mainittu sivulla. |
| AWS Service Terms | Vahvistettu | Päivitetty 4.12.2026. DPA on kohdassa 1.14.1, SCC:t kohdassa 1.14.3. |
| AWS Sub-processors | Vahvistettu | Päivitetty 30.10.2026 |
| AWS Aurora DSQL -dokumentaatio | Osin vahvistettu | Alueet (myös eu-north-1), viiteavaimet, triggerien puuttuminen ja JSON vahvistettu. Osittaiset indeksit, sarakeoikeudet, identity-sarakkeet ja CHECK-rajoitteet vahvistamatta. |

Lähdeluettelot ovat dokumenttien 12, 13 ja 17 lopussa. Sivukohtaiset
osoitteet on tarkistettava selaimella ennen virallista käyttöä.

## 6. Rajaukset

Tässä vaiheessa ei muutettu sovelluksen lähdekoodia, testejä, migraatioita,
tietokantoja, CI-tiedostoja eikä frontendia. Suoritettavia
migraatiotiedostoja ei luotu. Testejä ei ajettu.
