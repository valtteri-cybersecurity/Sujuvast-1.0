# 03 – GPS-moottorin matemaattinen ydin

## 1. Tavoite ja rajat

Moottori laskee **toteutuneen kuljetun matkan alarajan** peräkkäisistä
hyväksytyistä sijaintipisteistä. Se ei arvaa puuttuvia pisteitä, ei
sovita reittiä tieverkkoon (ei karttadataa) eikä ennusta. Jokainen tulos
kantaa laatutiedon.

Deterministisyysvaatimukset:

- Puhdas funktio `step(state, input) → state`. Ei `Date.now()`:ia, ei
  satunnaisuutta, ei I/O:ta moottorin sisällä. Kellonaika annetaan
  syötteenä.
- Sama syötejono ja sama konfiguraatio → bittitarkasti sama tulos
  (IEEE 754 double, kiinteä laskujärjestys, ei `Math.fround`, ei
  rinnakkaisuutta).
- Ulospäin matka on kokonaislukumetrejä (`Math.round` vasta lopussa;
  sisäinen kertymä double-metreinä).
- Muisti O(1): tila sisältää vain ankkurin, viimeisimmän hyväksytyn
  pisteen ja laskurit. Pisteitä ei kerätä taulukkoon.

## 2. Etäisyyslaskenta

### 2.1 Vertailu

| Menetelmä | Malli | Tarkkuus | Kustannus | Soveltuvuus |
| --- | --- | --- | --- | --- |
| Haversine | Pallo, R = 6 371 008,8 m | Systemaattinen virhe Suomessa 0,1–0,4 % (taulukko 2.2) | 2 sin, 2 cos, atan2, sqrt | Hyvä testioraakkeli; virhe pieni GPS-kohinaan nähden mutta systemaattinen |
| Vincenty (inverse) | WGS84-ellipsoidi | ~0,5 mm | Iteratiivinen, ei konvergoi lähes antipodaalisilla pisteillä | Tarpeettoman raskas lyhyille väleille |
| Karney (geographiclib) | WGS84 | nm-taso, aina konvergoi | Kirjasto = uusi riippuvuus | Ei sallittu ilman päätöstä |
| **Paikallinen ellipsoidinen approksimaatio** | WGS84, säteet M ja N välin keskileveydellä | Suhteellinen virhe ≲ 10⁻⁶ alle 2 km väleillä | 1 sin, 1 cos, 1 sqrt | **Suositus** |

### 2.2 Haversinen systemaattinen virhe (laskettu WGS84:stä)

| Leveys | Meridiaanisäde M | Poikittaissäde N | Aliarvio pohjois–etelä | Aliarvio itä–länsi |
| --- | --- | --- | --- | --- |
| 55° | 6 378 368 m | 6 392 511 m | 0,115 % | 0,336 % |
| 60° | 6 383 454 m | 6 394 209 m | 0,195 % | 0,363 % |
| 65° | 6 388 056 m | 6 395 745 m | 0,267 % | 0,387 % |
| 70° | 6 392 033 m | 6 397 072 m | 0,329 % | 0,407 % |

20 km matkalla tämä on 20–80 m. Merkitys on pieni, mutta ellipsoidinen
laskenta poistaa sen ilmaiseksi.

### 2.3 Suositeltu kaava

WGS84: `a = 6 378 137 m`, `f = 1 / 298,257223563`, `e² = f(2 − f)`.

Pisteille (φ₁, λ₁), (φ₂, λ₂) radiaaneina:

```text
φm = (φ1 + φ2) / 2
W  = sqrt(1 − e² sin²φm)
M  = a (1 − e²) / W³          meridiaanin kaarevuussäde
N  = a / W                    poikittainen kaarevuussäde
Δλ = normalize(λ2 − λ1)       välille (−π, π]
dy = M · (φ2 − φ1)
dx = N · cos φm · Δλ
d  = sqrt(dx² + dy²)
```

Kelpoisuusalue: välin pituus ≤ `maxSegmentLengthM` (oletus 2 000 m).
Pidempi väli on aina katko (luku 3.6) eikä sitä lasketa matkaan, joten
approksimaation virhe pitkillä väleillä ei koskaan päädy tulokseen.
Haversine toteutetaan rinnalle **vain testioraakkeliksi**: kahden kaavan
erotus on testeissä tunnetulla leveydellä ennustettava (taulukko 2.2).

`normalize` käsittelee päivämäärärajan (±180°). Navat eivät ole
käyttöalueella; leveys > 85° hylätään konfiguroitavalla rajalla
`maxAbsLatitudeDeg` (oletus 85).

## 3. Suodatus ja poikkeamat

Käsittelyjärjestys jokaiselle syötepisteelle (ensimmäinen hylkäävä sääntö
ratkaisee, ja hylkäyksen syy kirjataan laskuriin):

| # | Sääntö | Hylkäyssyy |
| --- | --- | --- |
| 1 | Rakenne: lat ∈ [−90, 90], lon ∈ [−180, 180], äärelliset luvut, `accuracy` > 0 ja äärellinen, `timestamp` äärellinen | `invalid` |
| 2 | Aikaleima ≤ edellinen hyväksytty tai vastaanotettu | `out_of_order` / `duplicate` |
| 3 | Aikaleima tulevaisuudessa yli `maxClockSkewMs` laitteen monotonisesta kellosta johdettuun aikaan nähden | `clock_skew` |
| 4 | `accuracy` > `maxAccuracyM` | `inaccurate` |
| 5 | Väli edelliseen vastaanotettuun < `minIntervalMs` | `throttled` |
| 6 | Nopeus ankkurista > `maxSpeedMps` | `speed_outlier` |
| 7 | Siirtymä ankkurista ≤ liikekynnys | (ei hylkäys: `stationary`, ankkuri pysyy) |
| 8 | Väli > katkokynnys | `gap` (ei lasketa, uusi ankkuri) |

### 3.1 Tarkkuussuodatus

`accuracy` on 68 %:n luottamussäde (W3C). Oletus `maxAccuracyM = 50 m`
(PRIV-01 rev. 2 luku 6.3 ehdotus). Perustelu: GNSS-paikannus avoimella
taivaalla on tyypillisesti 3–15 m; 50 m:n ylittävä säde viittaa
verkko- tai Wi-Fi-paikannukseen, jolla kertymä vääristyy. Kenttätesti
kalibroi arvon (GPS-08); sallittu konfiguraatioalue 10–200 m.

### 3.2 GPS-drift ja paikallaan olo

Updated in GPS-03-V-R2 (11.12.2026) to match the accepted decisions GPS-AD-01
and GPS-AD-05 and the implementation.

A phone that is not moving still reports small displacements because of noise.
Summing them grows the distance continuously (positive bias). The engine uses
**anchor-based hysteresis** with temporal confirmation:

```text
moveThreshold = max(minMoveM, accuracyFactor · hypot(acc_anchor, acc_point))
d(anchor, point) <= moveThreshold → stationary: nothing added, anchor stays
otherwise → candidate movement; it is added only after a later accepted fix
            confirms it (onward or lateral progress, or an endpoint reading)
```

Defaults: `minMoveM = 10 m`, `accuracyFactor = 2.0` (GPS-AD-01). `hypot`
combines both 68 % radii, because both the anchor and the point are noisy.
Slow movement (walking) is not lost: it is sampled more coarsely, and the next
confirmed leg starts from the anchor, so it includes any sub-threshold
displacement before it. The cost is cutting corners (negative bias), calibrated
in the field test (GPS-08).

**Unconfirmed displacement.** Two observations raise the flag
`unconfirmedDisplacement` (engine state only, never stored or sent):

- a threshold crossing whose step from the previous fix is within the combined
  uncertainty (`chord <= hypot(acc_last, acc_point)`), so it may be noise;
- after `stationaryAfterMs` from the anchor, a fix further than its own
  accuracy radius from the anchor (possible slow or correlated movement).

The flag is cleared when confirmed movement moves the anchor, because the
confirmed leg starts from the anchor and already contains that displacement. A
boundary (pause, interruption, signal loss, gap, clock coverage loss) closes the
confirmation window and turns an open flag into the sticky quality reason
`uncertain_motion`. A snapshot reports it while it is open. Before GPS-03-V the
flag was sticky from the first crossing, so almost every real trip (start from
standstill, stops longer than 2 min) was `degraded`.

Stop detection: `stationaryAfterMs` (default 120 s) without a confirmed anchor
move → `isStationary = true` in the snapshot. It is used only for a UI hint
("Olet ollut paikallaan – jatketaanko mittausta?"). **The stop location is not
stored**, and stops are not counted or sent.

**Open calibration (GPS-08): parking noise.** If measurement continues for more
than `stationaryAfterMs` after parking, ordinary noise can set the flag at the
end of the trip, and the result is `degraded` with `uncertain_motion`. The
locked tests F14 require that correlated stationary wander is reported as
uncertain, and with synthetic data that cannot be separated from parking noise
without a new, field-calibrated limit. GPS-08 measures parking noise on real
devices and decides whether a limit is needed.

### 3.3 Sijaintihypyt ja nopeuspoikkeamat

`v = d(anchor, point) / (t_point − t_anchor)`. Jos `v > maxSpeedMps`,
piste hylätään eikä ankkuri liiku. Oletus `maxSpeedMps = 55,6`
(200 km/h, PRIV-01:n ehdotus). Perustelu: Suomen tieliikenteen
enimmäisnopeus 120 km/h; raja on väljä, jotta lyhyet todelliset ohitukset
ja aikaleimojen epätarkkuus eivät hylkää oikeita pisteitä. Raja ei ole
tarkka harhaestimaatti vaan karkea suoja.

Yksittäinen hyppy A → B(kaukana) → C(lähellä A:ta) hylkää B:n nopeus-
säännöllä, ja C hyväksytään A:sta. Jos peräkkäisiä nopeushylkäyksiä on
`maxConsecutiveOutliers` (oletus 5) kertaa, oletetaan ankkurin olleen
virheellinen tai laitteen siirtyneen (esim. lautta, juna): ankkuri
asetetaan viimeisimpään pisteeseen **ilman lisäystä**, ja tapahtuma
lasketaan katkoksi. Näin moottori ei jumiudu yhteen huonoon pisteeseen.

### 3.4 Epäsäännölliset mittausvälit

Selain ei takaa päivitysväliä (W3C ei määrittele väliä), ja natiivit
lähteet hidastavat paikallaan. Moottori ei oleta tasaväliä: kaikki säännöt
käyttävät todellista aikaeroa. Liian tiheät pisteet (`minIntervalMs`,
oletus 500 ms) ohitetaan, jotta kohina ei kerry eikä CPU kuormitu.

GPS-03-V-R3: a step longer than the coverage limit is unobserved (3.6). The
limit is `signalLostAfterMs` (20 s) for a ticking caller. A source that slows
down while stationary must still deliver an accepted fix within that limit
while measuring, or the stop is reported as unobserved time and, when it
repeats, as `coverage_lost`. This is a requirement for the location adapter
(GPS-05) and a field-test item (GPS-08).

### 3.5 Päällekkäiset ja epäjärjestyksessä olevat pisteet

- Sama aikaleima kuin viimeksi vastaanotetulla → `duplicate`.
- Aiempi aikaleima → `out_of_order`. Moottori on virtakäsittelijä eikä
  järjestä jälkikäteen: järjestäminen vaatisi pisteiden puskuroinnin.
  Natiivilähteet voivat toimittaa erissä; `LocationSource` järjestää yhden
  erän sisällä aikaleiman mukaan ennen syöttöä.
- Aikaleima perustuu sijainnin hankinta-aikaan (W3C `timestamp`). Laitteen
  seinäkello voi hypätä (käyttäjä tai NTP). Moottori saa jokaisen syötteen
  mukana myös monotonisen ajan (`performance.now()` tai natiivi
  elapsedRealtime). Jos `|Δtimestamp − Δmonotonic| > maxClockSkewMs`
  (oletus 120 s), piste hylätään syyllä `clock_skew` ja mittaukseen tulee
  laatuhuomautus. Matkan alku- ja loppuaika johdetaan monotonisesta ajasta
  aloitushetken seinäkellosta.

### 3.6 Signaalin katoaminen

Rewritten in GPS-03-V-R3. The engine keeps six things apart:

| Concept | Meaning | Where it shows |
| --- | --- | --- |
| Confirmed distance | Movement observed by covered steps and confirmed (3.2, chapter 7) | `distanceM` |
| Unobserved time | Time in which no accepted fix shows what the device did | `gapDurationMs` |
| Gap | An unobserved interval whose end points show real displacement | `gapCount`, `gapChordM` |
| Reliably observed standing still | Covered steps that stay inside the movement threshold | nothing is accounted |
| Deliberate pause | A boundary requested by the user (`startSegment`) | nothing is accounted |
| Recovery | The first covered step after an unobserved interval | measuring continues in a new segment |

**Definitions.**

- A **covered step** is an accepted fix that follows the previous accepted fix of
  the same segment within `maxGapMs` (30 s), without a signal loss detected in
  between. Only covered steps can add to `distanceM`.
- An **unobserved step** is an accepted fix that
  (a) arrives more than `maxGapMs` after the previous accepted fix, or
  (b) arrives after a signal loss detected by `tick` (no accepted fix for
  `signalLostAfterMs`, 20 s), or
  (c) is farther than `maxSegmentLengthM` (2 000 m) from the previous accepted
  fix.
- A **boundary** is a pause (`startSegment`), an interruption
  (`markInterruption`), a restore (`restoreFromSnapshot`) or a clock coverage
  loss (3.6.3). The first accepted fix after a boundary starts a new segment.
  The time across a boundary is not unobserved time, except for the open
  signal loss of rule 6.

**Rules for an unobserved step.**

1. Nothing is added to `distanceM`. A new segment starts at the fix. A pending
   leg is dropped and reported as `uncertain_motion` (chapter 7).
2. The elapsed time since the previous accepted fix is always added to
   `gapDurationMs`, with or without displacement.
3. A gap is counted (`gapCount` + 1, `gapChordM` + displacement) only when the
   positions show real displacement. Two tests are used, and either is enough:
   - last-fix test: the chord from the previous accepted fix is above the
     movement threshold of 3.2, `max(minMoveM, accuracyFactor · hypot(a1, a2))`;
   - reference test: the distance from the coverage reference is above the
     movement threshold computed with the accuracy of the reference. The
     reference is the accepted fix just before the first unobserved step of
     the open run. This makes slow movement over several unobserved steps add
     up. Covered steps that confirm no distance keep the run open.

   When both pass, the larger distance is used, and the stretch is counted once.
   A step of more than `maxGapMs` with a chord above `gapMinDistanceM` (100 m),
   or a chord above `maxSegmentLengthM`, always counts as a gap with the chord
   from the previous fix, whatever the accuracy.
4. Without displacement evidence no gap is counted. The coverage reference
   stays at the start of the run. It is cleared when a gap is counted, when a
   covered step confirms distance, at a boundary and at a speed-outlier rebase.
   It is an accounting reference only: it never feeds `distanceM` or the anchor,
   and it never leaves the engine state.
5. Coverage chain. One unobserved interval between covered steps is a gap in an
   otherwise observed trip. A second unobserved interval that follows without a
   covered step or a boundary in between leaves an isolated fix, and an isolated
   fix cannot show any movement state. The engine then sets the sticky reason
   `coverage_lost`, and quality becomes `incomplete` (chapter 4). The reason is
   restored from a stored snapshot and is never cleared by later fixes.
   A detected signal loss that is still open already counts as the second
   interval, so `snapshot` reports `coverage_lost` before any closing fix.
6. A signal loss that is still open (no closing fix yet) is reported by
   `snapshot` as unobserved time: observed time minus the time of the last
   accepted fix. The closing fix adds the interval once. `startSegment` and
   `markInterruption` settle the open time into `gapDurationMs` before the
   boundary. `markInterruption(from, to)` keeps only the part before `from`,
   because the rest is interrupted time. A clock coverage loss settles it too.
7. A speed-outlier rebase (3.3) is a counted gap without a chord. Every rebase
   adds the time since the last accepted fix to `gapDurationMs`. A rebase
   within `maxGapMs` and without a signal loss is a position fault: it does
   not start or end a wait for coverage. A longer rebase is an unobserved
   interval of the coverage chain.

**What the observations can and cannot show.** A fix shows a position within its
accuracy radius at one instant. Two fixes show net displacement when their
distance is above the movement threshold. That distance is a straight-line
lower bound of the path. Two fixes never show that the device stood still
between them, and they never show the path length. Equal end points of an
unobserved interval are absence of evidence, not standing still. So the engine
never adds an estimate to `distanceM`, and it never reports an unobserved
interval as observed standing still.

**Review view (binding for GPS-06 and GPS-07).**

- `distanceM` is shown as measured. `gapChordM` is shown as a straight-line
  lower bound of the gaps: "Mitattu 18,2 km. Signaali katkesi 2 kertaa;
  katkojen suora etäisyys vähintään 1,4 km." If the user takes
  `distanceM + gapChordM`, the value is stored as **corrected**, not measured.
- Unobserved time is shown whenever `gapDurationMs > 0`, also when `gapCount`
  is 0 and the class is `good`: "Mittauksessa oli 1 min 30 s ilman
  sijaintihavaintoja."
- `gapDurationMs` in a snapshot can decrease when an interruption is declared
  afterwards from an earlier time (rule 6). The view must not assume that it
  only grows.

Real-time signal loss (state machine, 04): no accepted fix for
`signalLostAfterMs` (20 s) gives the state `SIGNAL_LOST`. The first accepted fix
returns to `MEASURING`.

**Effective coverage limit.** `signalLostAfterMs` (20 s) is below `maxGapMs`
(30 s). When the caller ticks, as the state machine always does, a step longer
than 20 s is already unobserved by (b). `maxGapMs` decides only when no tick was
delivered in the interval. The same stream can therefore get a different result
with and without ticks. GPS-04 must tick at a fixed cadence of about 1 s.

#### 3.6.1 Unmeasured parts of the route (GPS-03-V, GPS-03-V-R3)

`distanceM` contains only observed and confirmed movement. An unmeasured part is
never estimated or added to it.

| Situation | distanceM | Accounting | Quality |
| --- | --- | --- | --- |
| Unobserved step with displacement evidence (3.6 rule 3) | not added | `gapCount` + 1, `gapChordM` + displacement, `gapDurationMs` + interval | `degraded` (`gaps`, possibly `gap_ratio`) |
| Unobserved step without displacement evidence | not added | `gapDurationMs` + interval | `degraded` (`gap_ratio`) when unobserved time is above 5 % of the duration, otherwise unchanged |
| Second unobserved interval without a covered step or a boundary in between | not added | as the rows above | `incomplete` (`coverage_lost`), sticky |
| Covered steps inside the movement threshold (observed standing still) | not added | none | unchanged |
| Deliberate pause (`startSegment` when the pause begins) | not added | none | unchanged |
| Interruption (`markInterruption`) | not added | the interrupted span is `interruptedDurationMs`, never gap time; an open signal loss before `from` stays gap time | `incomplete` (`interrupted`) |
| Signal loss still open at the end, at a pause or at an interruption | not added | open time is unobserved time (3.6 rule 6) | by the rows above |
| Clock coverage loss (3.6.3) | not added | open signal-loss time is settled | `incomplete` (`clock_coverage_lost`) |

**M3: silent measurement loss (closed in GPS-03-V-R3).**

*Root cause.* Before R3 a fix that arrived more than `maxGapMs` after the
previous one, or after a signal loss, started a new segment before any evidence
was tested. The engine then compared only that single step with the previous
fix. Both gap tests were memoryless. The anchor, which is the engine's only
memory of slow displacement, was overwritten on every step, and no time was
accounted. A segment of one fix can never confirm a leg (chapter 7), so with a
sampling interval above the limit `distanceM` stayed 0 by construction, and
nothing was flagged. The code read "chord at or below the threshold across an
unobserved interval" as standing still, although it is only absence of
evidence. Everything was lost when
`speed · interval <= max(minMoveM, accuracyFactor · hypot(a1, a2))`:

| Accuracy | Speed lost silently at a 31 s interval |
| --- | --- |
| 5 m | up to 0.46 m/s |
| 20 m | up to 1.8 m/s (walking) |
| 35 m and above | up to 3.2 m/s |

Examples: 0.4 m/s with a fix every 31 s gave `distanceM` 0 for 721 m with quality
`good`. 1.5 m/s at accuracy 20 m gave 0 for 2 705 m with `good`. Pairs of fixes
1 s apart every 31 s lost the trip in the same way. A signal loss followed by a
pause, and a signal loss at the end of the measurement, left their time
unaccounted.

*Fix.* The rules of 3.6. Every unobserved step accounts its time. Displacement
is tested against the start of the open unobserved run as well as against the
previous fix. Two unobserved intervals in a row make the measurement
`incomplete`. An open signal loss is reported and settled. The change is
accounting only: `distanceM`, the accepted fixes and the rejected fixes are
identical to the previous engine for every input (differential check, chapter
9).

*Result for the first example.* 0.4 m/s every 31 s for 30 min now gives
`distanceM` 0, 29 gaps, `gapChordM` 721 m, `gapDurationMs` equal to the duration,
and `incomplete` with `gaps`, `gap_ratio` and `coverage_lost`.

**Gap counting principles.**

- One accepted fix takes exactly one path, so one interval is counted once.
- `gapCount` rises by at most 1 per accepted fix.
- Gap chords are contiguous and never overlap confirmed distance. For
  noise-free input `distanceM + gapChordM` is never above the true path length.
- `gapDurationMs` is never above `durationMs`.
- `gapChordM` is an estimate and a lower bound of the real travel, never
  measured travel. With noise it can be above the true chord: a few percent
  for a moving device, and for a stationary device with sparse sampling a
  false chord of about 40 m per 30 min on average at sigma 6 m (up to a few
  hundred metres) while the true chord is 0. `distanceM` stays 0 there, and
  the measurement is `incomplete` (GPS-03-V-R3 re-review N1).
- Compared with the engine before R3, no input gets fewer gaps or a shorter gap
  chord.

**Remaining limits.** These follow from the observations, not from the code.

1. Standing still and path length inside an unobserved interval cannot be
   known. An out-and-back between two sparse fixes is invisible. `distanceM` is
   a lower bound.
2. Up to one movement threshold per open run of unobserved steps can be lost
   without a gap: 14 m at accuracy 5 m, up to 100 m at accuracy 50 m (141 m for a
   step of 20–30 s when the caller ticks). Its time is still accounted. Across
   a boundary no displacement test exists, so the loss there is not bounded
   (limit 8).
3. Movement below the noise threshold cannot be told from noise (3.2).
4. One unobserved interval without displacement evidence that is at most 5 % of
   the duration leaves the class unchanged. Only `gapDurationMs` shows it
   (decision D-R3-2, chapter 9).
5. Groups of fixes with at least one covered step per group stay `degraded`
   even when most of the time is unobserved, because every interval is a
   bracketed gap (decision D-R3-3).
6. A stray fix inside a long silence turns one gap into two unobserved
   intervals, and the class from `degraded` to `incomplete`.
7. The engine sees time only through fixes and ticks. Silence after the last
   fix, or before a pause, is invisible unless the caller ticks first (contract,
   chapter 9).
8. Time between the start or a resume and the first accepted fix of the segment
   is not accounted, because the engine is not told when measuring was
   requested (decision D-R3-1).
9. Hard steps at 30 000 / 30 001 ms, and at 20 s when the caller ticks.

**GPS-08 calibration items.**

- A stationary device that delivers fixes more than 20–30 s apart is reported as
  `incomplete`, and noise can add an occasional false gap (`distanceM` stays 0).
  Field tests must measure the real update interval of each platform while
  stationary. GPS-05 must guarantee an accepted fix at least every 20 s (target
  10 s or less) while measuring.
- Outside the locked F14 range (wander radius 14 m or more at accuracy 5 m),
  noise can be confirmed as movement, and the confirmation clears
  `unconfirmedDisplacement`. This over-count existed before GPS-03-V.

**Further residuals (minor).**

- `clockFaultStartMs` is cleared only by an accepted fix. One clock fault before
  and one after a long tunnel can report `clock_coverage_lost`.
- After a resume, a long silence re-arms signal loss only through `tick`.
- Repeated `markInterruption` calls for the same interruption add its time more
  than once. GPS-04 must call it once per interruption.
- `markInterruption` declared from a time at or before the last accepted fix
  removes a `coverage_lost` that a snapshot reported only because of the open
  signal loss. The class stays `incomplete` through `interrupted`.

#### 3.6.2 Signal loss after a resume (GPS-03-V)

After `markInterruption` and a valid `resumeAfterInterruption`, signal loss is
measured from the later of the last accepted fix and the interruption end (the
resume time). Before GPS-03-V the first `tick` after a pause longer than
`signalLostAfterMs` reported a new signal loss immediately and closed the resume
gate again, so every fix was rejected until a second resume. A signal loss, once
detected, lasts until the next accepted fix. If no fix arrives within
`signalLostAfterMs` after the resume, signal loss is reported as before.

#### 3.6.3 Clock integrity policy (GPS-03-V-R2)

An observation is **clock-unreliable** when it is rejected because:

- its source timestamp disagrees with the monotonic clock by more than
  `maxClockSkewMs` (`clock_skew`);
- it is received in order (monotonic time advances) but its source timestamp is
  behind the last accepted fix, that is the wall clock went backwards
  (`out_of_order`);
- it arrives while the resume gate is closed after `resumeAfterInterruption`
  refused a clock pair because the wall clock and the monotonic clock disagree
  (`clock_skew`). The refusal is recorded in the engine state. It is cleared by a
  successful resume, a new interruption or a new signal loss.

Rejections for missing acquisition evidence, stale acquisitions before an
interruption end, fixes delivered during a user pause, and fixes delivered
after a signal loss before a late but valid resume are not clock faults. They
keep their existing handling.

Rules:

1. A clock-unreliable observation never moves the anchor, never replaces the last
   accepted fix and never adds distance. There is no automatic anchor recovery
   (test "repeated clock-skew observations never rebase the movement anchor").
2. A single clock-unreliable observation, or isolated ones with accepted fixes in
   between, only adds the reason `clock_skew`, and quality is `degraded`. This
   holds also for a backwards wall clock, although that rejection is counted in
   `rejectedCounts.out_of_order`.
   Coverage is still confirmed by the accepted fixes on both sides.
3. When clock-unreliable observations continue without an accepted fix for longer
   than `signalLostAfterMs` (measured on the monotonic clock from the first such
   observation), coverage of that period cannot be confirmed. The engine sets
   the sticky reason `clock_coverage_lost` and quality becomes `incomplete`.
   `signalLostAfterMs` is reused on purpose: it is the documented limit after
   which a period without usable observations is treated as lost. A single
   observation can never reach it, because its own duration is zero.
4. At coverage loss the confirmation window closes as at any boundary
   (GPS-AD-05): a pending leg is not added and is reported as
   `uncertain_motion`. Distance confirmed before the fault is kept.
5. If the source clock later agrees again with the last accepted fix, the next
   accepted fix starts a new segment. The unobserved interval is not added and
   is not counted as a gap. The measurement stays `incomplete`. A signal loss
   that was open when the coverage loss was declared is settled into
   `gapDurationMs` (3.6 rule 6, GPS-03-V-R3), so the reported unobserved time
   does not drop at that point and a reported `coverage_lost` stays.
6. `clock_coverage_lost` is restored from a stored snapshot.

Meaning of `incomplete` (accepted by the user in GPS-03-V-R2): the measured value
is a lower bound because part of the trip is unmeasured or its coverage cannot
be confirmed. Chapter 4 lists every condition. `clock_coverage_lost` (this
section) and `coverage_lost` (3.6 rule 5, GPS-03-V-R3) are two of them, beside
interruption, maximum duration and fewer than 2 accepted fixes. `degraded` is
not accepted when a significant part of the route is left unmeasured because
of the clock.

**Changed acceptance criterion S21.** S21 (clock jump of +1 h halfway through a
5 km track) expected `degraded`. After the jump every later fix is rejected and
half of the route is unmeasured, so the expectation was changed on purpose to
`incomplete` with the reasons `clock_skew` and `clock_coverage_lost`, with the
user's approval in GPS-03-V-R2. No other locked acceptance criterion was changed.

**Future work: reliable clock recovery.** Automatic recovery after a persistent
clock fault (for example re-anchoring after the wall clock is corrected, or
accepting fixes on monotonic time alone) is deliberately not implemented. It
needs observation-level monotonic acquisition evidence from real platforms
(GPS-AD-05/06) and a threat analysis of forged or replayed timestamps, and is
evaluated after GPS-08.

### 3.7 Lyhyiden ja pitkien matkojen virheet

| Matka | Hallitseva virhe | Seuraus |
| --- | --- | --- |
| < 1 km | Ensimmäisen sijainnin epätarkkuus (10–30 m), liikekynnys | Suhteellinen virhe voi olla 5–10 %. Alle `shortTripWarnM` (500 m) → huomautus "Lyhyt matka, tarkista". |
| 1–20 km | Mutkien oikaisu, kohina | Tavoite ±3 % (luku 7 / 07) |
| > 20 km | Katkot, tunnelit | Laatuluokka ratkaisee luotettavuuden |
| > 12 h | Ei tyypillinen työmatka | `maxDurationMs` (12 h) → automaattinen `FINISHED` laadulla `incomplete` |

### 3.8 Mittausväli, akku ja tarkkuus

| Väli | Tarkkuus mutkaisella tiellä | Akku | Käyttö |
| --- | --- | --- | --- |
| 1 s | Paras; kohina kasvaa ilman suodatusta | Suurin | Ei oletus |
| **2–3 s** | Mutkien oikaisu ≲ 1 % 80 km/h:ssa (arvio, kalibroidaan) | Kohtalainen | **Natiivin oletus** |
| 5 s | 80 km/h = 111 m välit; jyrkissä mutkissa oikaisu kasvaa | Pienempi | Varavaihtoehto heikolla akulla |
| 10 s+ | Selvä aliarvio kaupunkiajossa | Pieni | Ei suositella |

Selaimessa väliä ei voi asettaa (`watchPosition` + `enableHighAccuracy:
true`, `maximumAge: 0`); `minIntervalMs` hoitaa tiheyden. Natiivissa
pyydetään korkea tarkkuus, väli 2 s, `distanceFilter` 0–5 m (suodatus
tehdään moottorissa, jotta selain ja natiivi käyttäytyvät samoin).
Akkuvaikutus mitataan kenttätestissä (07 luku 5); numeroarvoja ei esitetä
ennen mittausta.

## 4. Laatumalli

PRIV-01:n tallennettavat luokat säilyvät: `good`, `degraded`,
`incomplete`. Moottori laskee luokan deterministisesti laskureista.

The table was updated in GPS-03-V-R3 to match `qualityModel.ts`. The engine lists
every reason code that applies (`qualityReasons`). The class is `incomplete` if
any `incomplete` reason applies, otherwise `degraded` if any `degraded` reason
applies, otherwise `good`.

| Class | Reason code | Condition |
| --- | --- | --- |
| `incomplete` | `interrupted` | At least one interruption (`markInterruption`: app closed or crashed, permission revoked, browser page hidden) |
| `incomplete` | `max_duration` | The measurement reached `maxDurationMs` |
| `incomplete` | `too_few_points` | Fewer than 2 accepted fixes |
| `incomplete` | `clock_coverage_lost` | Clock-unreliable observations lasted longer than `signalLostAfterMs` (3.6.3) |
| `incomplete` | `coverage_lost` | Two unobserved intervals without a covered step or a boundary between them (3.6 rule 5) |
| `degraded` | `gaps` | `gapCount > 0` |
| `degraded` | `gap_ratio` | `gapDurationMs / durationMs > 0,05` |
| `degraded` | `rejected_ratio` | `rejectedRatio > 0,20` |
| `degraded` | `low_accuracy` | Median accuracy of the accepted fixes is in the 25 m histogram bucket or above |
| `degraded` | `uncertain_motion` | A leg or a displacement was left unconfirmed (3.2, chapter 7) |
| `degraded` | `clock_skew` | `rejectedCounts.clock_skew > 0` (this includes fixes without valid acquisition evidence and fixes delivered before a resume), or a backwards wall clock (3.6.3) |
| hint only | `short_trip` | At least 2 accepted fixes and `distanceM < shortTripWarnM`; does not change the class |

A mock-location report from a native source (D-07) is not an engine input yet.

Meaning of the classes:

- `good`: the trip was observed closely enough. Unobserved time of at most 5 %
  without displacement evidence is allowed, and is still reported in
  `gapDurationMs`.
- `degraded`: the measured value may be inaccurate, or a bounded part is
  unobserved while observed parts exist on both sides of it. `gapChordM` and
  `gapDurationMs` tell how much.
- `incomplete`: the measured value is a lower bound, because part of the trip
  is unmeasured or its coverage cannot be shown. New accepted fixes never
  return a measurement from `incomplete` to a better class, except
  `too_few_points`, which ends with the second accepted fix.

`gapDurationMs` is unobserved time. It can be above 0 while `gapCount` is 0.

Mediaani lasketaan muistissa O(1):nä kiinteällä histogrammilla
(tarkkuus 5 m lokeroihin 0–50 m), ei pistetaulukolla.

Käyttäjälle ilmoitetaan epäluotettavasta mittauksesta:

| Tilanne | Milloin | Viesti (UX-luonnos) |
| --- | --- | --- |
| Odottaa signaalia > 60 s | Mittauksen aikana | "GPS-signaalia ei löydy. Siirry ulos tai kirjaa kilometrit käsin." |
| `SIGNAL_LOST` | Mittauksen aikana | "GPS-signaali heikko – katkon matkaa ei lasketa." |
| Sivu piilossa (selain) | Palatessa | "Mittaus keskeytyi, kun Sujuvast ei ollut näkyvissä." |
| `degraded` | Katselmointi | "Mittaus voi olla epätarkka. Tarkista kilometrit." |
| `incomplete` | Katselmointi | "Mittaus on puutteellinen. Mitattu arvo on alaraja." |
| `coverage_lost` | Katselmointi | "Sijaintihavaintoja tuli liian harvoin. Mitattu arvo on alaraja." |
| Havaitsematonta aikaa (`gapDurationMs > 0`) | Katselmointi | "Mittauksessa oli 1 min 30 s ilman sijaintihavaintoja." |
| Lyhyt matka | Katselmointi | "Lyhyt matka – tarkista kilometrit." |

`incomplete`- ja `degraded`-mittausta ei koskaan tallenneta ilman
käyttäjän katselmointia (04).

## 5. Konfiguraatio

Kaikki raja-arvot ovat yhdessä jäädytetyssä `MeasurementConfig`-oliossa.
Moottori validoi konfiguraation käynnistyksessä ja kieltäytyy
toimimasta sallittujen rajojen ulkopuolella (sama periaate kuin
`security/rate_limit_policy.py`). Konfiguraation versio (`configVersion`)
kulkee snapshotissa mutta **ei** lähde backendiin (ei tarvita, ja se
lisäisi laitteen sormenjälkeä). Kenttätestin jälkeen arvot lukitaan ADR:llä.

| Avain | Oletus | Sallittu | Perustelu |
| --- | --- | --- | --- |
| `maxAccuracyM` | 50 | 10–200 | 3.1 |
| `minMoveM` | 10 | 2–50 | 3.2 |
| `accuracyFactor` | 2,0 (GPS-AD-01) | 0,5–3,0 | 3.2 (kynnys `hypot`-yhdistelmällä) |
| `maxSpeedMps` | 55,6 | 20–100 | 3.3 |
| `maxConsecutiveOutliers` | 5 | 2–50 | 3.3 |
| `minIntervalMs` | 500 | 0–10 000 | 3.4 |
| `maxGapMs` | 30 000 | 5 000–600 000 | 3.6 |
| `gapMinDistanceM` | 100 | 20–2 000 | 3.6 |
| `maxSegmentLengthM` | 2 000 | 200–10 000 | 2.3 |
| `signalLostAfterMs` | 20 000 | 5 000–300 000 | 3.6; myös kellovirheen kattavuusraja (3.6.3) |
| `acquireTimeoutMs` | 60 000 | 10 000–600 000 | 4 |
| `stationaryAfterMs` | 120 000 | 30 000–1 800 000 | 3.2 |
| `maxClockSkewMs` | 120 000 | 1 000–3 600 000 | 3.5 |
| `maxDurationMs` | 43 200 000 | 3 600 000–86 400 000 | 3.7 |
| `maxDistanceM` | 2 000 000 | kiinteä | PRIV-01 CHECK |
| `shortTripWarnM` | 500 | 0–5 000 | 3.7 |
| `maxAbsLatitudeDeg` | 85 | 60–85 (GPS-02 distance engine domain) | 2.3 |

Changes in GPS-03-V-R2: `accuracyFactor` follows GPS-AD-01 (2.0) and the
threshold uses `hypot` of both accuracy radii (3.2). `signalLostAfterMs` is also
the limit for clock coverage loss (3.6.3). No new configuration key was added,
and no allowed range was changed. The `maxAbsLatitudeDeg` row is corrected
to the implemented range 60–85.

Changes in GPS-03-V-R3: no key, default or allowed range was changed, and no key
was added. The meaning of three keys is stated more exactly (3.6):

- `maxGapMs`: a step longer than this is unobserved. It no longer needs a chord
  above `gapMinDistanceM` to be accounted.
- `gapMinDistanceM`: a chord above this, on a step longer than `maxGapMs`, always
  counts as a gap, whatever the accuracy. Smaller displacement counts as a gap
  when it is above the movement threshold.
- `signalLostAfterMs`: with ticks, a step longer than this is unobserved. It is
  the effective coverage limit of a ticking caller.

Chapter 4 now lists every reason code.

## 6. Rajapinnat (TypeScript-luonnos)

```ts
/** Lives only inside the engine and the location source. Never stored, logged or sent. */
export interface LocationFix {
  latitudeDeg: number;
  longitudeDeg: number;
  accuracyM: number;
  /** Acquisition time from the source, epoch milliseconds. */
  timestampMs: number;
  /** Monotonic receive time in milliseconds. */
  monotonicMs: number;
}

export type RejectReason =
  | 'invalid' | 'out_of_order' | 'duplicate' | 'clock_skew'
  | 'inaccurate' | 'throttled' | 'speed_outlier';

export type MeasurementQuality = 'good' | 'degraded' | 'incomplete';

export type QualityReason =
  | 'interrupted' | 'max_duration' | 'too_few_points'
  | 'clock_coverage_lost' | 'coverage_lost'                 // incomplete
  | 'gaps' | 'gap_ratio' | 'rejected_ratio' | 'low_accuracy'
  | 'uncertain_motion' | 'clock_skew'                       // degraded
  | 'short_trip';                                           // hint only

/** Safe to store and display: contains no coordinates. */
export interface MeasurementSnapshot {
  distanceM: number;          // integer metres, measured only
  gapChordM: number;          // integer metres, straight-line lower bound over gaps
  acceptedCount: number;
  rejectedCounts: Record<RejectReason, number>;
  gapCount: number;           // unobserved intervals with displacement evidence and rebases
  gapDurationMs: number;      // unobserved time; can be > 0 while gapCount is 0
  interruptionCount: number;
  interruptedDurationMs: number;
  durationMs: number;
  isStationary: boolean;
  isSignalLost: boolean;
  accuracyHistogram: number[];
  quality: MeasurementQuality;
  qualityReasons: QualityReason[];
}

export interface EngineState { /* opaque: anchor, last fix and coverage reference are private */ }

export function createEngine(config: unknown): MeasurementResult<EngineState>;
// acquiredMonotonicMs: monotonic acquisition time of the observation (chapters 7 and 8)
export function addFix(state: EngineState, fix: unknown, acquiredMonotonicMs?: number): EngineState;
export function tick(state: EngineState, monotonicMs: number): EngineState;   // signal-loss timing
export function markInterruption(state: EngineState, fromMs: number, toMs: number): EngineState;
export function resumeAfterInterruption(state: EngineState, clock: TrustedClockPair): EngineState;
export function startSegment(state: EngineState): EngineState;                // when a pause begins
export function snapshot(state: EngineState): MeasurementSnapshot;
export function restoreFromSnapshot(s: unknown, config: unknown): MeasurementResult<EngineState>;
```

The source files are authoritative for the signatures. GPS-03-V-R3 changed the
public interface only by adding the reason code `coverage_lost` and the
required field `coverageLost` in the exported `QualityInput` of
`qualityModel.ts`. The snapshot keys are unchanged; only the meaning of
`gapDurationMs` is wider (3.6).

`EngineState` säilyttää ankkurin ja viimeisimmän pisteen; sitä ei koskaan
sarjallisteta. Pysyvään tallennukseen kirjoitetaan vain
`MeasurementSnapshot`. `restoreFromSnapshot` palauttaa tilan ilman
ankkuria, joten ensimmäinen piste palautuksen jälkeen aloittaa uuden
segmentin.

`LocationSource`:

```ts
export interface LocationSource {
  readonly kind: 'browser' | 'native';
  readonly supportsBackground: boolean;
  checkPermission(): Promise<'granted' | 'denied' | 'prompt'>;
  start(onFix: (fix: LocationFix) => void, onError: (e: LocationError) => void): Promise<void>;
  stop(): Promise<void>;   // must call clearWatch / native stop
}
export type LocationError = 'permission_denied' | 'position_unavailable' | 'timeout' | 'insecure_context' | 'unsupported';
```

Virheet eivät sisällä sijaintia tai alkuperäistä virheviestiä (vain
koodi), jotta mikään sijaintia sisältävä ei päädy lokiin tai
virheraporttiin.

## 7. GPS-AD-05: Final segment confirmation

An observation consistent with established motion can open a tentative leg.
The engine counts it when a later accepted observation supports the endpoint
or onward travel. A return to the confirmed anchor alone does not corroborate
the excursion. A reversal requires evidence that travel continues beyond the
anchor. The engine retains a fixed number of observations in memory.

A snapshot exposes confirmed distance only. An unresolved final leg sets
`uncertain_motion` through the existing quality model. A pause, interruption,
or signal gap closes the confirmation window without adding the tentative leg.
No coordinates, pending leg, or reversal endpoint are written to a snapshot.

For S01 confirmed completion, a separate valid observation of the endpoint
confirms the final leg. The 0.1% accuracy limit applies to this completed
distance. If the sequence ends before confirmation, the final leg is excluded
and the result is marked uncertain.

The location adapter must preserve the observation's actual monotonic
acquisition time on the same clock as its monotonic reception time. Pass that
acquisition time separately to `addFix`. Recovery after a trusted resume and
callbacks following a long receive interval require it. A reception timestamp,
wall-clock conversion, or resume clock pair cannot substitute for
observation-level evidence. A platform integration must verify this capability
before it enables recovery. With missing required evidence, the engine rejects
the observation.

## 8. GPS-AD-06: Completion and recovery

The GPS-AD-05 completion contract applies to each observed route segment.
A separate endpoint acquisition may confirm a leg before a stop, tunnel, or
checkpoint. Each original numerical accuracy requirement applies to the
confirmed variant. If sampling stops earlier, the summary retains the confirmed
distance and flags unresolved motion. An interruption still makes overall
quality incomplete, even when both observed parts have confirmed endpoints.

Restoration starts at the confirmed whole-metre distance in the snapshot. Its
first fresh observation anchors a new segment and adds zero distance. The chord
across a restore is unobserved, and a pending pre-restore leg cannot be recovered
from the aggregate snapshot. Platform support for genuine observation-level
monotonic acquisition timestamps remains unverified and is a separate
integration gate.

## 9. GPS-03-V-R3: verification, GPS-04 contract and open decisions

### 9.1 Verification

- Root-cause analysis and design: independent analysis before implementation
  (3.6.1, M3).
- Implementation: `measurementEngine.ts` and `qualityModel.ts` only. The WGS84
  distance engine, the configuration, the accuracy histogram and the track
  generator are unchanged (byte-identical).
- Regression tests: `tests/unit/measurement/measurementCoverage.test.ts`
  (groups R3-01 to R3-29), written by a separate test author. The locked suite
  `measurementEngine.test.ts` changed only by the additive whitelist entry
  `coverage_lost`. No acceptance limit was changed and no test was removed.
- Proof that the tests detect the defect: in the non-authoritative harness
  (esbuild bundle run in gjs with a vitest shim) 133 of 349 coverage tests fail
  on the engine before R3, and 19 fail on the first R3 version that still had
  the review findings F1 and F4.
- Differential check against the engine before R3: 6 500 random sequences and
  18.55 million compared states. `distanceM`, accepted and rejected counts and
  every other shared field are identical. No input gets fewer gaps, a shorter
  gap chord, fewer reasons or a better class.
- Lower-bound check: 6 000 noise-free random walks. `distanceM + gapChordM` was
  never above the true path length outside pauses.
- Performance: 6–9 µs per fix on the dense path, budget 20 µs. State stays O(1).
- Official runs (vitest, `tsc --noEmit`, ESLint, build) must be run by the user,
  because Node.js is not available in the agent sandbox. The results are
  recorded in the phase report.

### 9.2 Contract for GPS-04 (binding before implementation)

Amended by GPS-04A (R1-D7). Rules that name E1 or E2 take effect when that engine change is implemented.

1. Call `tick` about every 1 s while the source is on and an engine exists, before every `addFix`, and immediately before `startSegment`, `pauseSegment`, `markInterruption` and the final `snapshot` of a live engine. Do not tick before the first accepted fix of the measurement. Do not tick periodically in PAUSED or INTERRUPTED; STOP from PAUSED ticks once before the final `snapshot`.
2. Call `pauseSegment(state, now)` when a user pause begins and `startSegment(state, now)` at RESUME (GPS-03-E1). Feed no fixes during a pause. Without GPS-03-E1 no pause is offered.
3. Call `resumeAfterInterruption` with a trusted clock pair at every RESUME and whenever `engineStatus` reports `awaiting_clock` (GPS-03-E2). Handle a refused pair only by a rebase (snapshot, restore, `markInterruption(t, t)`, resume), at most `rebaseRetryMax` times per running session of a measurement; a pair that leaves the gate awaiting ends recovery. Without GPS-03-E2 no pair is presented and the profile does not recover.
4. Pass `acquiredMonotonicMs` to `addFix` on every fix from the first one when the profile's evidence level is not `none`. A profile with evidence `none` passes none and never recovers. For the level `request_bracket` the value is a request-time lower bound, used only under owner decision R1-D1 and after GPS-08 verification. Chapter 7 (GPS-AD-05) is unchanged.
5. Call `markInterruption(t, t)` exactly once per interruption: at INTERRUPTED entry while the engine is live (after `tick(t)`), in a rebase, or once after `restoreFromSnapshot` of a record stored in an active state. Do not call it after restoring a record stored as INTERRUPTED.
6. Never serialize, log or store `EngineState`. Store only a `MeasurementSnapshot`, or the minimised subset of its keys that `restoreFromSnapshot` accepts (GPS-04A §10.3).
7. Finish the measurement when snapshot `durationMs` (elapsed time including pauses) reaches `maxDurationMs`. In PAUSED, INTERRUPTED and at restore, where no ticks run, also finish when wall time since the start reaches `maxDurationMs`; this check ends the measurement and adds no quality reason.
8. Show unobserved time whenever `gapDurationMs > 0`, and do not assume that it
   only grows (3.6, review view).
9. Do not offer `distanceM + gapChordM` as a suggestion when `coverage_lost` is
   set, because sparse stationary noise can create a false chord (3.6.1).
10. GPS-05: the location adapter aims for an accepted fix at least every 20 s while measuring (target 10 s or less). The system never assumes it; a longer interval is unobserved time by design.

### 9.3 Open decisions for the product owner

| ID | Question | Recommended safe default |
| --- | --- | --- |
| D-R3-1 | Time between START or RESUME and the first accepted fix is not accounted (review F2) | The state machine tells the engine when measuring was requested; time to the first accepted fix above the coverage limit is unobserved time. Decide before GPS-04 implementation. |
| D-R3-2 | One unobserved interval without displacement evidence of at most 5 % stays `good` (review F3) | Keep the class; show unobserved time in the review view (binding rule in 3.6) |
| D-R3-3 | Groups of fixes with a covered step in each group stay `degraded` even when most time is unobserved (review F7) | Keep `degraded`; field data from GPS-08 decides |
| D-R3-4 | Without `acquiredMonotonicMs`, every fix after a signal loss is rejected for the rest of the trip, and the class is only `degraded` (review F6) | Platform gate for GPS-04/05: no recovery without acquisition evidence; consider `incomplete` for this state |
| D-R3-5 | Sparse stationary noise can create false gaps and a false chord (re-review N1) | Keep `distanceM` unaffected; calibrate in GPS-08; rule 9 of 9.2 |

**Closed by GPS-04A (12.12.2026):** D-R3-1: the time from START to the first accepted fix is not measurement time and is not accounted; the time from RESUME to the first accepted fix is unobserved time when it exceeds the coverage limit (E1). D-R3-2: closed for open intervals by E3. D-R3-4: no recovery without acquisition evidence. D-R3-3 and D-R3-5 stay open until GPS-08. The rows above are historical where closed here.

### 9.4 Approved, not yet implemented (GPS-03-E1, E2, E3)

The engine at 34300ec does not contain these changes, and chapters 3.6, 4 and 6 describe the engine as it is. The contract is in `11-gps-04a-lifecycle-design.md` §13 and §18.2: `pauseSegment`, `startSegment(state, requested)`, `pausedDurationMs`, `engineStatus`, reason `unobserved_open`. Chapters 3.6, 4 and 6 are updated in the same change that implements them.
