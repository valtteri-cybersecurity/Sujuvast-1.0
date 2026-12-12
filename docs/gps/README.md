# GPS-01 – Sujuvast Privacy-First GPS Engine: arkkitehtuuri

Laadittu 10.12.2026. Tämä on **suunnitteludokumentaatio**. Mitään tässä
kuvattua ei ole toteutettu. Tuotantokoodia, migraatioita, GUI:ta,
riippuvuuksia tai CI:tä ei ole muutettu.

## 1. Lähtötilanne

| Asia | Arvo |
| --- | --- |
| Työpuu | `.claude/worktrees/gps`, haara `wip/gps-engine` |
| Lähtöcommit (backend) | `1103859` (= `main`, PR #80) |
| Frontendin lähde | `development` `ca251bc`, hakemisto `CareLog-GUI/`, luettu Git-objekteista haaraa vaihtamatta |
| PRIV-01-lähde | haara `arch/priv-01-snapshot-20261210` (`4caaa6f`), luettu Git-objekteista |
| PROFILE-lähde | haara `wip/profile-foundation` (`ef9f991`), vain tiedostolista |
| Viimeisin migraatio | `v022_organizations` |
| Muutetut tiedostot | vain tämä hakemisto (`docs/` on `.gitignore`:ssa) |

Rajaukset ja epävarmuudet:

- **AGENTS.md** on Gitin ulkopuolella päächeckoutissa. Tämän session
  asetus `blockReadsOutsideWorkingDirectories` esti sen lukemisen.
  Käytännöt on johdettu PRIV-01:stä ja `docs/`-hakemiston dokumenteista.
- Security- (SEC-V1-04/05) ja PROFILE-agenttien commitoimattomat muutokset
  eivät näy. Niihin ei ole koskettu.
- PostgreSQL-testipalvelimia (portit 5434–5436) ei käytetty. Testejä ei
  ajettu, koska koodia ei muutettu.
- Applen Core Location -dokumentaatio ei latautunut (sivut renderöityvät
  selaimessa). iOS-taustamittauksen yksityiskohdat on merkitty
  **[VAHVISTAMATON]**.

## 2. Lukujärjestys

| # | Tiedosto | Sisältö |
| --- | --- | --- |
| 01 | `01-current-system-analysis.md` | Nykyinen matkakirjaus, säilytettävät osat, aukot |
| 02 | `02-architecture.md` | Suositeltu arkkitehtuuri, alustavertailu, tietosuoja, serverless, kustannukset |
| 03 | `03-measurement-engine.md` | Matemaattinen ydin, suodatus, laatumalli, raja-arvot, rajapinnat |
| 04 | `04-lifecycle-state-machine.md` | Mittauksen ja matkan tilakone |
| 05 | `05-threat-model.md` | Rajattu uhkamallinnus |
| 06 | `06-adr-proposals.md` | ADR-ehdotukset GPS-ADR-01…10 |
| 07 | `07-test-plan.md` | Synteettiset testit, virherajat, kenttätestit |
| 08 | `08-implementation-plan.md` | GPS-02…08, integraatiosopimukset, päätökset |
| 09 | `09-geofencing-engine.md` | **Sujuvast 2.0 -luonnos:** määränpäiden tunnistus (Geofencing Engine). Ei kuulu 1.0:aan. |

## 3. Suhde PRIV-01:een

GPS-01 **ei korvaa** PRIV-01:tä. PRIV-01 (dokumentit 03 luku 7–8, 06 luvut
6–7, 07 luku 9 ja 20 luku 6) määrittelee tietomallin
(`distance_measurements`, `driven_trips`, `driven_trip_stops`) ja
API-sopimukset. GPS-01 tarkentaa laitteessa tapahtuvan mittauksen, sen
laatumallin, tilakoneen ja alustavalinnan. Poikkeamat ja täydennykset
PRIV-01:een on lueteltu dokumentissa 08 luvussa 3.

Sitovat lähtökohdat, joita GPS-01 ei muuta:

- PRIV-DATA-009: koordinaatteja, GPS-pisteitä tai sijaintihistoriaa ei ole
  API:ssa, tietokannassa, lokeissa eikä tiedostoissa.
- PRIV-DATA-010: mittauksesta tallennetaan vain kokonaismatka, alku- ja
  loppuaika, menetelmä, laatuluokka ja tila.
- PRIV-DATA-013: GPS-mitattu, pohjasta otettu, käsin kirjattu ja korjattu
  arvo erotetaan.
- PRIV-DATA-014 / D7: ei kartta-, geokoodaus- tai GPS-analytiikkapalvelua.

## 4. Versiorajaus (GPS-01R, 10.12.2026)

**Sujuvast 1.0** (tämä työ):

- Käyttäjän käynnistämä matkan mittaus ja mittauksen keskeytys/jatko.
- GPS-pisteet käsitellään vain laitteen muistissa. Pysyvästi ei tallenneta
  koordinaatteja, reittipisteitä, pysähdyspaikkoja tai sijaintihistoriaa.
- Useat pysähdykset ilman sijaintien tallentamista; itsenäiset työmatkat;
  asiakaskäyntiin liittyvät matkat; manuaalinen kirjaus.
- Käyttäjän tekemä kilometrien tarkistus ja korjaus, laatuluokitus, offline.
- Backendiin lähtee vain hyväksytyn PRIV-mallin mukainen matkan yhteenveto.
- Ei automaattista käyntien, työaikojen tai matkakorvausten hyväksyntää.

**Sujuvast 2.0** (suunnitteluluonnos, NO-GO):

- Tallennetut määränpäät ja pysyvät koordinaatit (`09`).
- Geofencing, saapumis- ja poistumistunnistus, kotiinpaluu.
- Pysähdyslistaehdotukset ja määränpäiden hallinta.
- Profiilivalinta: Alias 1.0:ssa, Nimimalli 2.0:ssa. Smart Destinations
  on oletuksena pois. Profiilin valinta ei aktivoi sijaintitallennusta.

**Sitova 1.0-raja:** PRIV-01:n koordinaattikielto säilyy täysimääräisesti.
Geofencing-luonnoksen poikkeukset (GPS-ADR-11…14, X9, PRIV-DATA-020)
eivät ole voimassa 1.0:ssa.

## 5. Toteutusjärjestys (Sujuvast 1.0, lukittu)

GPS-01 (arkkitehtuuri) → GPS-01R (versiorajaus) → GPS-02 (WGS84-moottori)
→ GPS-03 (suodatus ja laatu) → GPS-04 (tilakone) → GPS-05 (mobiili ja
offline) → GPS-06 (backend, PROFILE, PRIV, Security) → GPS-07 (GUI) →
GPS-08 (kenttätestit ja hyväksyntä).

GPS-04G on poistettu 1.0:n järjestyksestä. Sujuvast 2.0:n vaiheet ovat
GPS-2.0-01…06 (`09` luku 12), kaikki NO-GO.

## 6. Lähtöversio (D-01)

Lähtöversioksi on hyväksytty `development`-haaran `ca251bc`, kun eheys
ja soveltuvuus on varmennettu. Eheys on varmennettu: `1103859` on sen
esi-isä, ja muutos on GUI ja CI-tiedosto. AGENTS.md on luettava ennen
tuotantokoodin muutosta, eikä sitä voitu lukea tässä työpuussa.

## 7. Dokumenttien tila

Tämä hakemisto on gitignoroitu (`docs/`). Sitä ei ole commitoitu. Repo
on merkitty mahdollisesti julkiseksi, ja uhkamalli sisältää
haavoittuvuuskuvauksia. Dokumentit ovat paikallisia kuten `docs/security/`.

## GPS-04A (valmis 12.12.2026)

- `11-gps-04a-lifecycle-design.md`: normatiivinen elinkaarisuunnitelma ja omistajan päätökset (§18.1).
- `12-gps-04a-r1-analysis.md`: historiallinen analyysi ja koeaineisto.
- `SHA256SUMS`: dokumenttien tiivisteet (`sha256sum -c SHA256SUMS`).
- E1–E3 on hyväksytty, ei toteutettu. GPS-04B odottaa erillistä lupaa.
- Yllä olevat ”mitään ei ole toteutettu” -maininnat kuvaavat GPS-01-hetkeä (GPS-02 ja GPS-03 on sittemmin toteutettu).
