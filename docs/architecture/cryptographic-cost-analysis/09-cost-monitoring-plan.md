# 09 – Kustannusten seurantasuunnitelma

Laadittu 10.12.2026. Hinnat: `04-aws-pricing.md`.

**Tämä on suunnitelma. Yhtään palvelua, budjettia tai hälytystä ei ole
otettu käyttöön.**

## 1. Periaatteet

1. Seuranta ei saa maksaa enempää kuin seurattava kustannus: 1.0:n
   seurannan tavoitehinta on 0 USD/kk.
2. Seuranta havaitsee, se ei estä. Estäminen tehdään throttlingilla ja
   kiintiöillä (`08` luku 4.3).
3. Hälytys ei koskaan käynnistä toimenpidettä, joka ohittaa salauksen,
   tunnistautumisen tai käyttöoikeustarkastuksen.
4. Organisaatiotunnistetta ei käytetä CloudWatch-metriikan dimensiona:
   jokainen dimensioyhdistelmä on oma maksullinen metriikkansa
   (0,30 USD/kk).

## 2. Odotetut arvot

Hälytysrajat johdetaan kustannusmallista (`06`). Yksi organisaatio.

| Tila | KMS-pyyntöjä / kk | / vrk | Pyyntökustannus USD/kk |
| --- | ---: | ---: | ---: |
| 1.0 nykytoteutus (vain MFA), normaali | 66 + kylmäkäynnistykset 1 200 | Noin 40 | 0 |
| 1.0 Alias salattuna, optimoitu, normaali | 36 764 | Noin 1 200 | 0,05 |
| 1.0 Alias salattuna, optimoimaton, normaali | 95 301 | Noin 3 200 | 0,23 |
| Maksuton kiintiö täyttyy | 20 000 | 667 | 0 |
| Pyyntökustannus 1 USD/kk | 353 333 | Noin 11 800 | 1,00 |

## 3. Seurannan osat

### 3.1 AWS Budgets

Budjetit ja ilmoitukset ovat maksuttomia. Tiedot päivittyvät enintään
kolme kertaa päivässä (8–12 tunnin välein), joten Budgets on
**jälkikäteinen** hälytys.

| Budjetti | Rajaus | Summa USD/kk | Ilmoitukset |
| --- | --- | ---: | --- |
| B1: koko tili | Kaikki palvelut | 5,00 | 50 % toteutunut (2,50), 80 % toteutunut (4,00), 100 % toteutunut (5,00), 100 % ennuste |
| B2: avainhallinta | Palvelu: AWS KMS | 2,50 | 100 % toteutunut, 120 % ennuste (3,00) |

B2:n raja 2,50 USD sallii kaksi avainta ja 0,50 USD pyyntöjä. Raja ylittyy
heti, jos tilille syntyy kolmas avain tai avaimen kierto nostaa hintaa.
Kun kuittitallennuksen avain luodaan, raja nostetaan 3,50 USD:iin.

Budjettitoimintoja (Budget Actions) ei oteta käyttöön 1.0:ssa. Toiminto,
joka estäisi KMS:n käytön, pysäyttäisi palvelun.

### 3.2 AWS Cost Anomaly Detection

Yksi palvelukohtainen monitori (AWS services) ja yksi hälytystilaus:
päivittäinen kooste, kynnys 1,00 USD poikkeaman kokonaisvaikutukselle.
Palvelun maksuttomuus on vahvistamatta (`04` luku 5), ja se on
tarkistettava ennen käyttöönottoa.

### 3.3 KMS-operaatioiden seuranta CloudWatchissa

KMS julkaisee metriikan `SuccessfulRequest` avaimittain ja
operaatioittain. AWS:n omat metriikat eivät ole maksullisia omia
metriikoita. Hälytyksiä on 10 maksutta.

| # | Hälytys | Metriikka ja ehto | 1.0 vain MFA | 1.0 kenttäsalauksella | Merkitys |
| --- | --- | --- | ---: | ---: | --- |
| H1 | Pyyntömäärä, vuorokausi | Kaikki operaatiot, summa / 24 h | > 500 | > 10 000 | Pyyntökustannus lähestyy 1 USD/kk tai käyttö on epätavallista |
| H2 | Pyyntöpiikki, tunti | Kaikki operaatiot, summa / 1 h | > 200 | > 5 000 | Silmukka, väärinkäyttö tai suuri lista |
| H3 | MFA-avaimen purut | `authenticator-seed`-avain, Decrypt, summa / 1 h | > 100 | > 100 | Koodien arvailu tai virhe kirjautumisessa |
| H4 | Odottamaton operaatio | ReEncrypt, summa / 1 h ylläpitoikkunan ulkopuolella | > 0 | > 0 | Ylläpitorooli käytössä suunnittelematta |
| H5 | Lambdan throttling | `Throttles`, summa / 5 min | > 0 | > 0 | Samanaikaisuusraja saavutettu |
| H6 | API:n 429- ja 5xx-vastaukset | API Gateway, osuus / 5 min | > 5 % | > 5 % | Rajoitus tai KMS-häiriö näkyy käyttäjille |

H1:n raja 10 000 / vrk on noin kolme kertaa optimoimattoman normaalikäytön
määrä ja vastaa noin 0,84 USD:n kuukausikustannusta, jos taso jatkuu.
H2:n raja 5 000 / h vastaa jatkuessaan noin 10,80 USD:a kuukaudessa.

`SuccessfulRequest` laskee vain onnistuneet pyynnöt. Epäonnistuneet ja
estetyt pyynnöt eivät näy siinä. Niiden näkyvyys saadaan sovelluksen
omasta lokista (3.4) ja hälytyksestä H6.

Rajat ovat lähtöarvoja. Ne tarkistetaan ensimmäisen tuotantokuukauden
mittausten perusteella.

### 3.4 Organisaatiokohtainen käyttömäärien seuranta

| Vaihtoehto | Hinta | Arvio |
| --- | --- | --- |
| CloudWatch-metriikka organisaatiodimensiolla | 0,30 USD / organisaatio / metriikka / kk | **Ei.** 10 000 organisaatiolla 3 000 USD/kk. |
| Rakenteinen lokirivi pyyntöä kohden: reitti, scopen tunniste, KMS-kutsujen määrä | Lokien sisäänotto 0,54 USD / Gt, 5 Gt maksutta | **1.0:** riittää. Kysely tarvittaessa. |
| Päivittäinen kooste tietokantatauluun | Pieni DPU-kulutus | **2.0:** kiintiöiden ja laskutuksen pohjaksi |

Lokirivi ei saa sisältää henkilötietoja, avainmateriaalia eikä
tietuetunnisteita. KMS-kutsujen laskenta pyyntöä kohden vaatii laskurin
avaintarjoajan ympärille. Se on myöhemmän vaiheen koodimuutos eikä kuulu
tähän selvitykseen.

### 3.5 CloudTrail

| Asetus | Suositus | Hinta |
| --- | --- | --- |
| Tapahtumahistoria (90 päivää) | Käytössä aina, sisältää KMS-tapahtumat | 0 |
| Yksi polku S3:een, hallintatapahtumat | Kyllä, jos auditointi edellyttää yli 90 päivän säilytystä | Ensimmäinen kopio maksuton + S3-tallennus |
| KMS-tapahtumien poissulkeminen | **Ei** | – |
| Toinen polku, CloudTrail Lake, datatapahtumat | Ei 1.0:ssa | 2,00 USD / 100 000 tapahtumaa |

Vaadittu auditointilokien säilytysaika on avoin kysymys (`10` luku 6).

### 3.6 Kuukausittainen kustannusraportointi

Tarkistuslista, noin 15 minuuttia kuukaudessa, konsolissa (Cost Explorerin
käyttöliittymä on maksuton, API maksaa 0,01 USD / pyyntö):

| # | Tarkistus | Odotusarvo 1.0 |
| --- | --- | --- |
| 1 | KMS-avainten määrä (käyttötyyppi `KMS-Keys`) | 2,00 USD. Poikkeama = ylimääräinen avain tai kierron hintavaikutus. |
| 2 | KMS-pyynnöt (käyttötyyppi `KMS-Requests`) | 0 USD tai mallin mukainen |
| 3 | Customer Managed Key -avainten luettelo | 2 käytössä, 0 poistoa odottavaa, ei tuntemattomia |
| 4 | Avainten kiertotila | Päätöksen mukainen (OPT-12) |
| 5 | CloudTrail-polkujen määrä | Enintään 1 |
| 6 | VPC-rajapintapisteet, Secrets Manager -salaisuudet | 0 |
| 7 | Pyyntömäärä verrattuna malliin (`06`) | Ero selitettävissä |
| 8 | Hälytysten H1–H6 tila kuukauden aikana | Ei selittämättömiä hälytyksiä |

Raportti kirjataan lyhyenä merkintänä. Erillistä raportointipalvelua ei
tarvita (AWS Budgets -raportit maksavat 0,01 USD / raportti).

## 4. Seurannan kustannus

| Osa | USD/kk |
| --- | ---: |
| AWS Budgets, 2 budjettia | 0 |
| Cost Anomaly Detection | 0 (vahvistamatta) |
| CloudWatch-hälytykset, 6 kpl | 0 (10 maksutta) |
| KMS:n ja Lambdan omat metriikat | 0 |
| CloudTrail-tapahtumahistoria | 0 |
| Lokit | 0 (alle 5 Gt) |
| **Yhteensä** | **0** |

## 5. Toimintaohje hälytyksen jälkeen

| Hälytys | Ensimmäinen toimenpide |
| --- | --- |
| B1 tai B2 80 % | Avaa kuukausitarkistuslista. Tunnista palvelu ja käyttötyyppi. |
| H1 tai H2 | Tarkista CloudTrailin tapahtumahistoriasta kutsuja ja operaatio. Tarkista sovelluslokista reitti ja organisaatio. |
| H3 | Tarkista nopeusrajoittimen tila ja kirjautumisyritykset. |
| H4 | Varmista, onko ylläpitoajo käynnissä. Jos ei, käsittele turvallisuuspoikkeamana. |
| Jatkuva väärinkäyttö | Laske reitin throttling-rajaa tai sulje yksittäinen istunto. **Älä** poista salausta käytöstä, älä ohita tarkastuksia äläkä estä KMS-avainta. |

## 6. Rajoitukset

- AWS Budgets ei ole laskutuskatto. AWS ei tarjoa sitovaa kustannuskattoa.
- Budjettitiedon viive on 8–12 tuntia. Tunnin tason havainnot tulevat
  CloudWatch-hälytyksistä.
- Hälytysrajat perustuvat arvioituun käyttöön ja on kalibroitava.
- KMS-metriikan tarkka nimi, dimensiot ja maksuttomuus on tarkistettava
  käyttöönottovaiheessa AWS:n dokumentaatiosta.
