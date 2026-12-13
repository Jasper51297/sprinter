# Writing golden and negative cases

The verification harness (`make verify`) checks the engine against cases you write by hand:

- **Golden cases** (`data/golden/`) are real tight connections you know exist. The engine must
  find every one.
- **Negative cases** (`data/negative/`) are transfers that are genuinely impossible. The engine
  must never offer them, under any of the case's profiles (by default all four).

Write each case as one YAML file, named `<id>.yaml`. Commented examples:
[`docs/examples/golden-case.yaml`](examples/golden-case.yaml) and
[`docs/examples/negative-case.yaml`](examples/negative-case.yaml).

## A golden case

```yaml
id: amf-ht-via-ut-0805           # lowercase letters, digits, '-', '.', '_'
description: Amersfoort to Den Bosch, crossing Utrecht 5a -> 11a in 3 minutes
fixture: tt2027_20261214         # which frozen timetable to check against
date: 2026-12-14                 # service date of the journey

query:                           # the search the engine runs
  from: Amersfoort Centraal
  to: "'s-Hertogenbosch"
  depart_after: 8:05
  profile: running               # relaxed | brisk | running | sprint (default running)

transfer:                        # the tight connection that must be in the results
  station: Utrecht Centraal
  arrive: { train: 3567, time: 8:31, platform: 5a }
  depart: { time: 8:34, platform: 11a }

observed:                        # optional, but valuable: what happened when you did it
  outcome: just                  # room | just | missed
  spare_s: 10                    # seconds to spare (negative = missed by)
  on: 2026-11-20

notes: free text
```

## A negative case

```yaml
id: ut-1-to-21-one-minute
description: Utrecht 1 -> 21 in one minute
fixture: tt2027_20261214
date: 2026-12-14
transfer:
  station: Utrecht Centraal
  arrive: { time: 9:12, platform: 1 }
  depart: { time: 9:13, platform: 21 }
reason: About 350 m with stairs down and up. Not possible even at a sprint.
# profiles: [sprint]             # optional; the default is every profile
```

## How to identify things

- **Stations:** use the name as NS shows it (`Utrecht Centraal`) or the NS station code (`ut`).
  An ambiguous name is reported as an error, never guessed.
- **Trains:** give the train number (`train: 3567`), the time, or both. The time is the
  arrival time for `arrive` and the departure time for `depart`. If you only know the time,
  give the platform too, so the right train is picked at a busy station.
- **Platforms:** as on the boards: `5a`, `11b`, `1`. They are checked against the timetable; a
  code without a letter also matches its sections (`14` matches `14a` and `14b`). A mismatch is
  reported, because it usually means the wrong train was matched.
- **Times:** local Dutch clock time, `8:05` or `08:05`. After midnight, keep counting the way
  the timetable does: `24:15` means 00:15 the next morning, still on the same `date`.

## Which fixture

| Fixture | Use for |
|---|---|
| `tt2026_20261211` | Connections you remember from the **2026** timetable (until 12 Dec 2026). Dates 2026-12-11 or 2026-12-12 (Fri, Sat). |
| `tt2027_20261214` | Connections in the **2027** timetable (from 13 Dec 2026). Dates 2026-12-14 or 2026-12-15 (Mon, Tue). |

A connection you remember from the 2026 timetable may no longer exist in 2027. Write it
against `tt2026_20261211`, and add a separate case against `tt2027_20261214` if it still exists.

## Pitfalls

- **Names starting with an apostrophe must be quoted:** `to: "'s-Hertogenbosch"`. Without
  quotes, YAML reads the apostrophe as the start of a quoted string and the file breaks. Or
  use the station code (`ht`).
- **Typos in field names are errors, not ignored.** `platfrom: 5a` fails with a message naming
  the field.
- **Unquoted times are fine.** The case loader (`sprinter_contracts.yamlio`) reads `8:05` as a
  time, not as the YAML 1.1 sexagesimal number 485.

## Editor support

Each example starts with a line like:

```yaml
# yaml-language-server: $schema=../../contracts/schema/golden-case.schema.json
```

For files in `data/golden/`, the path is the same (`../../contracts/schema/...`). With the VS
Code "YAML" extension (Red Hat), this gives autocompletion, field descriptions on hover, and red
squiggles for mistakes while you type.

## What happens to a case

1. Python validates the file and looks every train, platform and station up in the fixture.
   Anything it can't resolve unambiguously is reported with the file name. It is not skipped.
2. The harness (`make verify`) runs the routing engine on the resolved case. A golden case is
   searched from its query with a one-hour window and up to four transfers.
3. For a golden case that is not found, the harness says why: the trip is missing, there is no
   legal path, it is outside the search window, too many transfers, the transfer was judged
   infeasible (with the time breakdown), a better itinerary dominated it, or the bet saves no
   time against an official itinerary.

4. A golden case's `observed` section is a calibration observation (decision M8), not a check.
   `make golden-outcomes` turns every golden case with one into an outcome import file,
   `data/runtime/golden-outcomes.json` (`sprinter_data.calibration.golden`): the transfer as the
   case resolved, the uncalibrated personal model's prediction for the case's profile, the
   available time between the two trains, your outcome and seconds, and as its time the arrival's
   clock time on `observed.on` (the case's own arrival without a date). Record ids are
   `golden-<case id>`, so importing the file again in History adds nothing. A case whose transfer
   the model has no path for is reported and left out.

**Never edit the transfer model just to make a failing golden case pass.** Either the model is
wrong (fix it and say why) or the case is wrong (fix the case and say why).
