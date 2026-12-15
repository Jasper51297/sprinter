# Official NS change times

`ns-change-times.csv` holds NS's **standard change time per station** ("standaard
overstaptijd" in NS IFF `stations.dat`), decision D28.

## What the file contains

- `#` comment lines: the source URL, the IFF validity, version and company, the retrieval time
  (UTC), the sha256 of the downloaded zip, the download's `ETag` and `Last-Modified` (stored as
  `2026-12-08T13:20:07Z`), and the licence. No comment line holds a comma.
- A header `code,name,change_s`, then one row per station, sorted by code:
  - `code`: the NS/IFF station code, as GTFS-NL's `stop_code` of the station's stop area (`ut`);
  - `name`: the station name in IFF;
  - `change_s`: the standard change time in seconds (IFF gives whole minutes).
- Only stations IFF marks as transfer stations, with a change time of at least two minutes.
  Transfer stations with less are left out (their changes use the default of
  `config/modes.yaml`), and the refresh lists them.

`sprinter_data.ns.change_times.load_change_times` checks every rule above and refuses the whole
file otherwise:

- codes are 1-8 characters `a-z0-9`, sorted, without duplicates; at least 300 stations;
- `change_s` is 120-900 s in whole minutes;
- a name starts with a letter or `'` and holds only letters (Latin-1 included), digits, spaces
  and `' . ( ) / -`, at most 64 characters. No cell starts with `=`, `+`, `-` or `@`, so a
  spreadsheet never reads one as a formula;
- comment lines hold no comma, semicolon or tab (spreadsheets split cells on them; Excel in
  Dutch splits on `;`), and one of them is the licence line.

## How Sprinter uses it

The snapshot builder gives every station complex with an IFF code in this file that time as
`standard_change_s`. The conservative model (pass 1, the official-style options, and every
fallback) uses it for a rail-to-rail change that no GTFS change rule decides; elsewhere it uses
the defaults in `config/modes.yaml`. The personal model does not use it.

The file's sha256 is a build input: `make verify`, `make codegen` and the tests rebuild their
fixture snapshots when it changes, and the worker's snapshot id ends with it. The image ships the
file at `/app/data/official/`; the worker reads it there.

## Source and licence

- **Source:** NS IFF (`stations.dat`) in `https://data.ndovloket.nl/ns/ns-latest.zip`, published
  by NDOV Loket. `docs/data-sources.md` section 3 describes the format.
- **Licence:** CC0 1.0. Article 3.1 of the GOVI/NDOV user agreement allows passing on source
  data, edited or not, under CC0. This directory holds only CC0 data: it is never merged into
  the ODbL station maps in `data/stations/`.

## Refreshing it (maintainers who signed the GOVI agreement)

Running Sprinter, self-hosting included, needs no NDOV account: the image and every build read
this committed file. Only a refresh downloads from NDOV Loket, and only a maintainer who signed
the GOVI/NDOV agreement may run it:

```sh
SPRINTER_NDOV_AGREEMENT=signed make ns-change-times
```

(or set `SPRINTER_NDOV_AGREEMENT=signed` in the server's `.env`). Without it the command refuses
to run. It:

1. downloads the zip over HTTPS with a generic User-Agent (no contact details), conditionally:
   when NDOV reports no change since the file's `ETag` / `Last-Modified`, or the zip has the
   sha256 in the file, it writes nothing. It ignores proxy, `.netrc` and `SSL_CERT_*`
   environment variables (`trust_env=False`) and verifies TLS with certifi's certificates, so
   behind a required or TLS-inspecting proxy it fails with a connection error;
2. reads only `stations.dat`, in memory;
3. checks every record and writes the file only when all checks pass; characters of the IFF
   description that a station name may not hold become spaces (the summary says so);
4. prints the stations whose change time gets shorter first (pass 1 and every fallback will
   accept quicker changes there), then those added, removed, made longer and renamed, and a
   warning when the IFF's validity does not cover today.

`--force` (`cd server && uv run python -m sprinter_data.ns.iff --force`) downloads and writes
even when NDOV reports no change.

**When:** NS publishes a new IFF at least with every timetable change in December; refresh then,
review the printed differences, commit the file, and run `make verify` (the snapshots of the
fixtures rebuild with the new times).
