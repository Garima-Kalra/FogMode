# Risk engine

How Fog Mode decides that a connection is at risk, and how it alerts the passenger.
Code: `src/risk/`, `src/alert/`, `evaluation/`. Data formats: `docs/contracts.md`.

## 1. Probability of missing the connection

```
margin  = expected departure - expected arrival - walking time
sd      = sqrt(arrival_sd^2 + departure_sd^2 + walk_sd^2)
P(miss) = 0.5 * erfc(margin / (sd * sqrt(2)))
```

This is the probability that a normal variable with mean `margin` and standard deviation `sd`
is below zero.

Uncertainty grows with the age of a train's last update:
`sd = min(15, 2 + 0.25 * age_minutes)`. So risk can change even when no update arrives, which
is why a check runs every minute.

| No update received yet | Time used | SD |
|---|---|---|
| First train | Scheduled arrival | 4 min |
| Second train | Scheduled departure | 0 min |

**Assumptions:** arrival, departure and walking times are independent and normal. The
constants are reasonable guesses, not fitted values (see section 5).

**With a negative margin, older data lowers P(miss)** towards 0.5, because we become less sure
the connection is missed. Scheduled checks therefore stop once the connection's expected
departure has passed. New train updates are still processed.

## 2. States and hysteresis

| State | Enter when | Leave when |
|---|---|---|
| `AT_RISK` | P > 0.30 | P < 0.20 |
| `LIKELY_MISSED` | P > 0.80 | P < 0.70 |

The gap stops a probability hovering near a threshold from sending repeated alerts. A large
change goes straight to the right state.

## 3. Concurrent evaluations

Evaluations of one trip can overlap. Each one reads the trip, then both trains (strongly
consistent reads), and saves only if `evaluationRevision` is unchanged. Otherwise it starts
again, up to 4 times. Because the trip is read before the trains, a result based on older
train data cannot overwrite a newer one.

`stateVersion` alone is not enough: it changes only on transitions, so it would miss conflicts
between evaluations that keep the same state. `lastEventTime` covers both trains, so it is
informational and never used to reject an update.

## 4. Alerts

1. **Outbox:** the alert is saved in `pendingAlert` in the same write as the new state, and
   removed once Alert Lambda accepts it. The scheduled check resends leftovers.
2. **Deduplication:** Alert Lambda writes the key `tripId#newState#v{stateVersion}` to
   `AlertLog` before publishing, and only one writer can create it.

| Existing `AlertLog` row | Action |
|---|---|
| `SENT` | Skip |
| `FAILED` | Retry: SNS rejected it |
| `SENDING`, up to 30 s old | Skip: another invocation may be working |
| `SENDING`, older | Resend: the outcome is unknown |

Taking over an existing row resets `createdAt` to the start of the new attempt.

**This is best effort, not exactly once.** An email can repeat if SNS accepted it but we
crashed before recording that. An alert can be lost if every Alert Lambda retry fails after
it has accepted the invocation.

**Alternative train:** the earliest scheduled departure to the same destination after expected
arrival plus walking time. It does not check seats or live delays, and never changes the
registered journey.

## 5. Evaluation

Reproduce with `python -m evaluation.run --dutch-data <services-2026-11.csv.gz>` and
`python -m evaluation.pipeline`. Full results are in `evaluation/results/`.

| Dataset | Journeys | Missed | Source of delays |
|---|---|---|---|
| Simulated | 2,000 | 500 | Skewed, heavy-tailed random delays, not the model's normal distribution |
| Real delays | 20,000 | 743 | Dutch trains, 2-8 November 2026 |

- **Recall:** missed connections that got a warning before the connection left.
- **False alarm rate:** successful connections that got any warning.
- **Lead time:** from the first warning to the connection's actual departure, for caught misses.
- **Changes:** warnings switching on or off, per 100 journeys.

**Simulated**

| Policy | Recall | False alarms | Median lead | Changes |
|---|---|---|---|---|
| Model, `AT_RISK` or worse | 97.4% | 29.1% | 60.0 min | 73.2 |
| Model, `LIKELY_MISSED` only | 73.2% | 3.4% | 48.9 min | 35.2 |
| Baseline, spare time < 0 | 88.8% | 10.9% | 51.4 min | 56.2 |
| Baseline, spare time < 2 | 94.6% | 21.4% | 60.6 min | 83.2 |
| Baseline, spare time < 4 | 97.2% | 33.1% | 68.0 min | 100.8 |

**Real delays**

| Policy | Recall | False alarms | Median lead | Changes |
|---|---|---|---|---|
| Model, `AT_RISK` or worse | 84.8% | 14.8% | 63.0 min | 30.0 |
| Model, `LIKELY_MISSED` only | 32.0% | 0.5% | 38.5 min | 2.6 |
| Baseline, spare time < 0 | 49.8% | 1.7% | 36.0 min | 6.1 |
| Baseline, spare time < 2 | 67.0% | 5.8% | 39.0 min | 15.7 |
| Baseline, spare time < 4 | 85.9% | 15.7% | 67.0 min | 31.4 |

**What this shows**

- The model catches more misses than the spec's baseline (spare time < 0), but raises more
  false alarms. It sits at a different point on the same trade-off.
- On real delays, a simple 4-minute buffer does about as well as the model. On simulated
  journeys the model has fewer false alarms and changes at similar recall. We do not claim
  that the model is generally better.
- The model is not well calibrated. On real delays, trips given a 20-40% chance (28% on
  average) were missed 10% of the time. Its uncertainty is too large for these trains.
- Long lead times partly reflect tight connections being flagged as soon as monitoring starts.

**Limits:** the real-data pairs are random trains at a shared station, not real passengers'
trips. Walking times are simulated. Updates are reconstructed from delays at earlier stops, so
they contain no lost messages or long silences, where staleness should matter most.

**Messy feed:** 200 simulated journeys through the real Ingest, Risk and Alert handlers with
mocked AWS, run one event at a time. This is not a measurement of the deployed system.

| Measure | Count |
|---|---|
| Events sent | 5,233 |
| Duplicate or late events injected / rejected | 1,174 / 1,174 |
| Repeated alert deliveries blocked | 38 |
| Emails sent | 190 |
| Duplicate emails | 0 |

Real delay data: [Rijden de Treinen](https://www.rijdendetreinen.nl/en/open-data/train-archive),
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
