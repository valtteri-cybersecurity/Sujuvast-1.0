# 04 – Nykyisen ja uuden tietomallin vertailu

> **Päivitetty, revisio 2 (10.12.2026):** nykyinen henkilöasiakasrakenne
> säilyy Nimimallina ja Alias-malli rakennetaan rinnalle. Muutokset:
> `20-revision-2-profile-architecture.md`. Ristiriidassa dokumentti 20 on
> voimassa.

Laadittu 10.12.2026. Tiivistää dokumenttien 01 ja 03 erot. Kenttäkohtaiset
perustelut ovat dokumentissa 02.

## 1. Taulut

| Taulu | Nykyisin | Tavoite | Migraatio |
| --- | --- | --- | --- |
| users, organizations, organization_memberships | On | Ennallaan | – |
| Tunnistautumisen taulut (v017–v021) | On | Ennallaan | – |
| clients | Nimi, yhteystiedot, osoite | Ennallaan + profiili, salattu kutsumanimi, oletukset, rajoitustila | PM-01 |
| client_services | – | Uusi | PM-02 |
| services | Nimi, kuvaus, hinta | Ennallaan + oletuskesto, arkistointi | PM-02 |
| places | – | Uusi | PM-03 |
| trips | Vapaatekstinen yksi osuus | Säilyy (Nimimalli) | – |
| route_templates, route_template_stops | – | Uusi (taulun trips rinnalle) | PM-03 |
| distance_measurements | – | Uusi | PM-03 |
| visits | On | Kolme uutta saraketta | PM-03, PM-06 |
| visit_notes, visit_note_history | On | Rakenne ennallaan, pituusraja ja säilytys | – |
| visit_trip_legs | Vapaatekstiset osuudet | Säilyy (Nimimalli) | – |
| driven_trips, driven_trip_stops | – | Uusi (taulun visit_trip_legs rinnalle) | PM-04 |
| expenses | On | Matkalinkitys, luokan CHECK | PM-04 |
| receipts | – | Uusi | PM-05 |
| organization_settings, user_settings | – | Uusi | PM-06 |
| privacy_events, organization_offboarding | – | Uusi | PM-07 |

Liiketoimintatauluja on nykyisin 8. Tavoitteessa niitä on 18, joista 2 on
hallinnollisia ja 2 vanhaa matkataulua säilyy Nimimallille: 12 taulua on
uusia, eikä yhtään poisteta.

## 2. Henkilötietokentät

Sarake "Tavoite" kuvaa Alias-profiilia. Nimimallissa nykyiset kentät
säilyvät.

| Tieto | Nykyisin | Tavoite |
| --- | --- | --- |
| Asiakkaan etu- ja sukunimi | 2 saraketta, pakollisia | Ei ole. Alias (käyttäjän valitsema). |
| Asiakkaan puhelin ja sähköposti | 2 saraketta | Ei ole |
| Asiakkaan katuosoite, postinumero, paikkakunta | 3 saraketta | Ei ole |
| Asiakkaan etäisyys kotoa | 1 sarake | Kotikäynti-reitin kokonaispituus |
| Matkan lähtö- ja kohdepaikka | Vapaa teksti 255 merkkiä, 4 saraketta | Pysähdyksen laji ja sisäinen tunniste |
| Paikan osoite | Frontendin tyypissä `ErrandPlace.address` | Ei ole |
| Koordinaatit | Ei ole | Ei ole (kielletty sopimustasolla) |
| Käyttäjän kotiosoite | Ei ole | Ei ole |
| Käyttäjän sähköposti ja näyttönimi | On | Ennallaan (tunnistautuminen) |
| Muistiinpanot | Vapaa teksti, ei pituusrajaa käytännössä | Vapaa teksti, 1 000 merkkiä, säilytysaika |
| Käynnin kuvaus | Vapaa teksti, 65 535 tavua | Vapaa teksti, 500 merkkiä |
| Palvelun kuvaus | Vapaa teksti | Ei ole |
| Kulun kuvaus | Vapaa teksti 255 merkkiä | Ennallaan |
| Kuitin myyjä | – | Vapaa teksti 100 merkkiä |
| Kuittitiedosto | – | Yksityinen S3, ilman EXIF-tietoja |

Suoria asiakkaan tunnistetietoja sisältäviä sarakkeita on nykyisin 7.
Alias-profiilin rivillä ne ovat tyhjiä.

Vapaatekstisarakkeet, joihin käyttäjä voi edelleen kirjoittaa
henkilötietoja, ovat tavoitteessa: alias, paikan nimi, reitin nimi,
palvelun nimi, käynnin kuvaus, muistiinpanon sisältö (sekä sen kaksi
historiasaraketta), kulun kuvaus ja kuitin myyjä. Niiden hallinta on
dokumentin 12 luvussa 7.

## 3. Matkat ja kilometrit

| Asia | Nykyisin | Tavoite |
| --- | --- | --- |
| Tallennettu reitti | Yksi nimetön osuus asiakkaalle | Nimetty reittipohja, 2–12 loogista pysähdystä |
| Oma reitti ilman asiakasta | Ei mahdollinen | `route_templates.client_id IS NULL` |
| Oletusreitti | Ei ole | `clients.default_route_template_id` |
| Reitin pituus | Osuuskohtainen | Vain kokonaispituus |
| Pituuden alkuperä | Ei tiedossa | 'gps' tai 'manual' |
| Toteutunut matka | Osuuslista käynnille | Yksi rivi: kokonaispituus, lähde, pysähdysten tilannekuva |
| Itsenäinen työmatka | Ei mahdollinen | `driven_trips.visit_id IS NULL`, rakenteinen tarkoitus |
| Käynnin kilometrit | `visits.distance_km` = osuuksien summa tai suora arvo | `visits.distance_km` = matkarivin kopio |
| Tuntematon osuus | Koko summa NULL | Ei osuuksia. Matkan pituus on tiedossa tai ei. |
| GPS | Ei ole | Mittauksen lopputulos, ei sijainteja |
| Mitatun ja arvioidun erottelu | Ei ole | `distance_source` ja `source_distance_km` |

## 4. Elinkaari

| Asia | Nykyisin | Tavoite |
| --- | --- | --- |
| Asiakkaan arkistointi | On | On, lisäksi palautus |
| Palvelun arkistointi | Ei | On |
| Käsittelyn rajoittaminen | Ei | `clients.restricted_at` |
| Lopullinen poisto | Sovellus ei voi poistaa asiakasta, käyntiä, kulua eikä historiaa | Tietosuojatoiminto ylläpitoroolilla |
| Säilytysaika | Ei ole | Rekisterinpitäjän asetus, ajastettu poisto |
| Tietojen vienti | Ei ole | Asiakas-, käyttäjä- ja organisaatiokohtainen |
| Tapahtumaloki | Ei ole | `privacy_events` ja ulkoinen poistokirjanpito |
| Organisaation poisto | Vain `is_active = false` | Hallittu prosessi |

## 5. API

| Resurssi | Nykyisin | Tavoite |
| --- | --- | --- |
| `/clients` | 8 henkilötietokenttää | Profiilin mukainen kenttäjoukko |
| `/clients/{id}/trips`, `/trips/{id}` | On | Säilyy (Nimimalli); Alias käyttää `/route-templates` |
| `/places` | – | Uusi |
| `/distance-measurements` | – | Uusi |
| `/driven-trips` | – | Uusi |
| `/visits/{id}/trip` | Osuuslista | Reitti, lähde ja kokonaispituus |
| `/receipts` | – | Uusi |
| `/organization/settings`, `/users/me/settings` | – | Uusi |
| `/privacy/*` | – | Uusi |
| `/reports/*` | Asiakkaan oikea nimi | Alias, kilometrien lähde-erittely, vienti |

Täydet sopimukset ovat dokumentissa 06.

## 6. Mikä ei muutu

- Tunnistautuminen, istunnot, MFA, nopeusrajoitus ja organisaatioiden
  autorisointi.
- Salausarkkitehtuuri, avainhallinta ja AAD-versio 1.
- Käyntien tilakone (suunniteltu → toteutunut tai peruttu) ja
  viikkosuunnittelu.
- Hinnan tilannekuva käynnillä.
- Muistiinpanojen historiamekanismi.
- Raportointimoottorin laskenta (`carelog/reporting/`).
- Kerrosrakenne ja repositoryjen tyyli.
- Sovellusroolin vähimmät oikeudet periaatteena.
