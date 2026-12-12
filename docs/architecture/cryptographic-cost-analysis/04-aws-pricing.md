# 04 – AWS-hinnoittelun varmennus

Laadittu 10.12.2026. Kaikki hinnat ovat Yhdysvaltain dollareita ilman
arvonlisäveroa.

## 1. Lähteet

| Tunnus | Lähde | Tarkistettu | Huomio |
| --- | --- | --- | --- |
| PL | AWS Price List, julkinen hintatiedosto `https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/<palvelu>/current/eu-north-1/index.json` | 10.12.2026 | Koneluettava, aluekohtainen. Tiedoston julkaisupäivä mainittu rivillä. |
| KP | `https://aws.amazon.com/kms/pricing/` | 10.12.2026 | Sivulla ei päiväystä |
| KF | `https://aws.amazon.com/kms/faqs/` | 10.12.2026 | Osa luettu tiivistelmänä |
| KD | AWS KMS Developer Guide (`requests-per-second`, `resource-limits`, `rotate-keys`, `monitoring-cloudwatch`, `kms-vpc-endpoint`) | 10.12.2026 | |
| FT | `https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier.html` | 10.12.2026 | |
| CT | `https://aws.amazon.com/cloudtrail/pricing/` ja CloudTrail User Guide | 10.12.2026 | |
| PS | Systems Manager User Guide, `parameter-store-advanced-parameters` | 10.12.2026 | |
| BU | `https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/` ja Cost Management User Guide | 10.12.2026 | |
| ES | AWS Encryption SDK Developer Guide, `use-hierarchical-keyring` | 10.12.2026 | Osa luettu tiivistelmänä |

Hintatiedostot haettiin ilman tunnuksia. AWS-tiliä ei käytetty.

## 2. AWS KMS, eu-north-1

| Asia | Hinta tai arvo | Lähde |
| --- | --- | --- |
| Customer Managed Key | 1,00 USD / avainversio / kk, tuntiperusteinen | PL `awskms` (julkaistu 25.11.2026), KP |
| Symmetriset pyynnöt (GenerateDataKey, Decrypt, Encrypt, ReEncrypt) | 0,03 USD / 10 000 pyyntöä = 0,000003 USD / pyyntö | PL `eu-north-1-KMS-Requests` |
| Maksuton kiintiö | 20 000 pyyntöä / kk, **yhteinen kaikille alueille** | PL `Global-KMS-Requests`, KP |
| AWS:n hallinnoima avain (`aws/ssm`, `aws/s3`) | Ei kuukausimaksua. Pyynnöt laskutetaan. | KP |
| AWS:n omistama avain | Ei kuukausimaksua, ei avainkäytäntöä, ei CloudTrail-lokia | KP, KF |
| Avainkierto, automaattinen tai pyydetty | Ensimmäinen ja toinen kierto lisäävät kumpikin 1 USD/kk. Katto toisen kierron jälkeen. | KP, KD |
| Automaattikierron oletusjakso | 365 päivää | KD |
| Automaattikierron sallittu jakso | 90–2 560 päivää | KF |
| Pyydettyjen kiertojen enimmäismäärä | 25 / avain (KD) tai 10 (KF). **Lähteet ristiriidassa.** | KD, KF |
| Multi-Region Key | 1 USD/kk jokaisesta ensisijaisesta ja jokaisesta replikasta | KP |
| RSA 2048 -pyynnöt | 0,03 USD / 10 000 | PL |
| Muut epäsymmetriset pyynnöt | 0,15 USD / 10 000, ei maksuttomassa kiintiössä | PL, KP |
| Data-avaimet | Ei kuukausimaksua, vain API-kutsu | KP |
| Pyyntökiintiö, symmetriset kryptografiset operaatiot | 10 000 / s, jaettu operaatioiden kesken, tili- ja aluekohtainen | KD. eu-north-1 ei ole korotettujen alueiden luettelossa, arvo on päätelty oletuksesta. |
| Avainten enimmäismäärä | 100 000 CMK:ta / alue | KD |
| CloudWatch-metriikka | `SuccessfulRequest` avaimittain ja operaatioittain, vain onnistuneet | KD |

Maksuton kiintiö on tilin, ei Sujuvastin asiakasyrityksen: 10 000
organisaatiota jakaa samat 20 000 pyyntöä. Kiintiön arvo on enintään
0,06 USD/kk.

Kierron hintavaikutus yhdelle avaimelle:

| Aika | USD/kk |
| --- | ---: |
| Ennen ensimmäistä kiertoa | 1 |
| Ensimmäisen kierron jälkeen | 2 |
| Toisen kierron jälkeen, pysyvästi | 3 |

## 3. Muut välittömät kryptografiset infrastruktuurikustannukset, eu-north-1

| Palvelu | Hinta | Lähde |
| --- | --- | --- |
| Secrets Manager | 0,40 USD / salaisuus / kk + 0,05 USD / 10 000 API-kutsua | PL `AWSSecretsManager` (25.11.2026) |
| Parameter Store, standard | Ei lisämaksua. Enintään 10 000 parametria, arvo enintään 4 kt. | PS |
| Parameter Store, advanced | 0,05 USD / parametri / kk + 0,05 USD / 10 000 API-vuorovaikutusta | PL `AWSSystemsManager` (9.12.2026) |
| CloudTrail, tapahtumahistoria 90 päivää | Maksuton. KMS-tapahtumia ei voi sulkea siitä pois. | CT |
| CloudTrail, hallintatapahtumat S3:een | Ensimmäinen kopio maksuton. Lisäkopiot 2,00 USD / 100 000 tapahtumaa. | CT, PL `EUN1-PaidEventsRecorded` |
| CloudTrail, datatapahtumat | 0,10 USD / 100 000 | CT, PL |
| CloudTrail Lake, sisäänotto | 0,75 USD / Gt (vuoden säilytys) | PL |
| VPC-rajapintapiste (PrivateLink) | 0,0105 USD / h ≈ 7,67 USD/kk jokaista saatavuusvyöhykettä kohden + 0,01 USD / Gt | PL `AmazonVPC` (4.12.2026) |
| DynamoDB, tilauspohjainen | Luku 0,1345 USD / milj., kirjoitus 0,67 USD / milj., tallennus 25 Gt maksutta, sitten 0,269 USD / Gt | PL `AmazonDynamoDB` (25.11.2026) |
| Aurora DSQL | 9,50 USD / milj. DPU, tallennus 0,36 USD / Gt / kk. Maksutta 100 000 DPU ja 1 Gt / kk. | PL `AuroraDSQL` (11.9.2026) |
| CloudWatch-hälytys | 0,10 USD / kk, 10 maksutta | PL `AmazonCloudWatch` (8.12.2026) |
| CloudWatch, oma metriikka | 0,30 USD / kk, 10 maksutta | PL |
| CloudWatch Logs | 0,54 USD / Gt sisäänotto, 5 Gt maksutta | PL |
| AWS Budgets | Budjetit ja ilmoitukset maksuttomia. Kaksi ensimmäistä toimintobudjettia maksutta, sen jälkeen 0,10 USD / päivä. | BU |
| Lambda (ARM) | 0,0000133334 USD / Gt-s, 0,20 USD / milj. pyyntöä. Maksutta 400 000 Gt-s ja 1 milj. pyyntöä. | PL `AWSLambda` (25.11.2026) |
| API Gateway, HTTP API | 1,06 USD / milj. pyyntöä | PL `AmazonApiGateway` (23.11.2026) |

KMS-operaatiot Encrypt, Decrypt ja GenerateDataKey kirjautuvat
CloudTrailiin lukutapahtumina, ja AWS:n mukaan ne muodostavat tyypillisesti
yli 99 % tapahtumamäärästä. Polusta ne voi sulkea pois asetuksella
"Exclude AWS KMS events" (CT).

## 4. AWS Encryption SDK, Hierarchical Keyring

| Asia | Arvo | Lähde |
| --- | --- | --- |
| Periaate | KMS-avaimen suojaamat haara-avaimet tallennetaan DynamoDB-tauluun. Haara-avain pidetään paikallisessa välimuistissa. | ES |
| KMS-kutsut | Yksi Decrypt, kun haara-avain ei ole välimuistissa. Luonti ja kierto: GenerateDataKeyWithoutPlaintext ja ReEncrypt. | ES |
| Välimuisti | TTL määrää, kuinka usein KMS:ltä pyydetään valtuutus. Oletuskapasiteetti 1 000 merkintää. | ES |
| AWS:n esimerkki | Yksi KMS-kutsu riittää 10 000 salausoperaatioon 15 minuutin TTL:llä | ES |
| Python | Tuettu: Encryption SDK for Python 4.x ja valinnainen MPL-riippuvuus | ES |
| Rajoite Pythonissa | Ei tue monisäikeisiä ympäristöjä | ES |
| Monivuokralaisuus | AWS suosittelee haara-avainta jokaiselle vuokralaiselle | ES |
| DynamoDB-kustannus | Yksi `GetItem` välimuistihutia kohden: 0,1345 USD / milj. Tallennus mahtuu 25 Gt:n maksuttomaan osaan. | PL |

## 5. Vahvistamattomat kohdat

| Kohta | Tila | Vaikutus laskelmaan |
| --- | --- | --- |
| Onko KMS:n 20 000 pyynnön kiintiö pysyvä ("Always Free") | **Vahvistamatta.** Hintatiedostossa se on voimassa oleva rivi, mutta FT-sivu ei nimeä KMS:ää. | Enintään 0,06 USD/kk. Kaikki laskelmat esitetään myös ilman kiintiötä. |
| Laskutetaanko estetyt (throttled) tai epäonnistuneet KMS-pyynnöt | **Vahvistamatta** | Pahimmillaan pyyntökustannus kaksinkertaistuu häiriön ajaksi |
| Laskutetaanko poistoa odottava avain | **Vahvistamatta** | Vaikuttaa tilapäisten staging-avainten hintaan |
| Jaetaanko maksuton kiintiö AWS Organizations -tilien kesken | **Vahvistamatta** | Vaikuttaa vain, jos ympäristöt ovat eri tileillä |
| KMS-kutsun viive alueen sisällä | **Vahvistamatta.** Laskelmissa oletus 10 ms. | Vaikuttaa Lambdan kestoon ja suurten listojen toteutettavuuteen |
| CiphertextBlobin koko AES-256-data-avaimelle | **Vahvistamatta.** Oletus 184 tavua. | Tallennusarvio |
| Aurora DSQL:n oletussalaus levossa ja CMK-vaihtoehdon hinta | **Vahvistamatta** | Mahdollinen +1 USD/kk, jos oma avain vaaditaan |
| Lambdan tarve VPC-rajapintapisteelle | **Vahvistamatta sivulta.** Rajapintapiste tarvitaan vain, jos funktio on VPC:ssä ilman internet-yhteyttä. | 0 tai 7,67 USD/kk/AZ |
| AWS Cost Anomaly Detectionin maksuttomuus | **Vahvistamatta.** Hinnoittelusivu palautti 404. | Oletettu 0 |
| S3 Bucket Keys -asetuksen vaikutus KMS-pyyntöihin | **Vahvistamatta.** Ei hinnoittelusivulla. | Kuittitallennuksen pyyntömäärä |
| SecureString-parametrin oletusavain | **Vahvistamatta sivulta** (PS ei mainitse) | Oletettu `aws/ssm` |
| CloudTrail-tapahtuman koko S3:ssa | **Vahvistamatta** | S3-tallennus, arviolta senttejä |

## 6. Aluekohtaiset erot

KMS:n avain- ja pyyntöhinta on eu-north-1:ssä sama kuin AWS:n
hinnoittelusivun esimerkeissä (1 USD ja 0,03 USD / 10 000). Muita alueita ei
tarkistettu, koska PRIV-01:n avoin päätös OD-A-07 ehdottaa aluetta
eu-north-1. Pyyntökiintiö (10 000 / s) on eu-north-1:ssä pienempi kuin
esimerkiksi eu-west-1:ssä (100 000 / s).
