# CSV → Nanopublications: User Guide

2026-11-26 · Tanja Gesslbauer

## Overview

The notebook `csv_to_nanopubs.ipynb` turns a table of records into nanopublications that look exactly like ones made by hand in Nanodash. It runs in Google Colab, so nobody needs a local Python setup.

It works for any template through a small config file (YAML) per template. The notebook code stays the same; a new template only needs a new config file. Right now there is one config, for **Declaring the collection of a sample**.

**Current status:** the notebook checks a CSV, previews one nanopublication and can publish, step by step: dry run, test server, real network.
## What you need

- A Google account, to open the notebook in Google Collab
- The notebook file `csv_to_nanopubs.ipynb`
- The config file of the template, e.g. `sampling_collection.yaml`
- The data as a CSV (Excel: *Save as → CSV*). Semicolon or comma separated both work; the notebook detects it.

Checking and the preview need no ORCID login or signing key. Publishing needs your own signing key, either in Colab *Secrets* or in your local nanopub profile (`~/.nanopub`). The one-time setup is described under *Publishing yourself: one-time setup*.

## Inputs

### The CSV

One row = one nanopublication. The header row must contain these column names exactly (spelling and capitals). Extra columns are allowed and simply ignored.

| Column | Required | Expected format | Example |
| --- | --- | --- | --- |
| UUID | yes | any text, unique per row | 3847cbf3-4112-427c-b5bc-c4f8d8c61950 |
| Date XSD | yes | XSD dateTime | 2026-09-13T12:00:00 |
| Sampling purpose (MESH) | yes | MeSH descriptor ID | D044822 |
| Sampling protocol | yes | URL | https://…/soil-sampling-260924.md |
| Back-reference nanopub | no | URL of the intention nanopub | https://w3id.org/np/RAvH2…/association |
| Type of sample (ENVO) | yes | ENVO ID | ENVO_00005769 |
| Type of sample (free text) | yes | text, shown as display name | mountain forest soil |
| Coordinate x / Coordinate y / Altitude (m) | yes / yes / no | latitude / longitude in decimal degrees; altitude in m (optional) | 46,739539 / 12,974819 / 700 |
| Ecosystem (ENVO) | yes | ENVO ID | ENVO_01000174 |
| Ecosystem text | yes | text, shown as display name and title | montane forest |
| Collectors orcid | yes | ORCID iD (with or without https://orcid.org/) | 0009-0000-3810-7813 |
| Free-text comments | no | text | |

Decimal commas (as in German Excel) are converted to dots automatically. The notebook builds the location (+lat+lon+alt) from the three columns itself; a ready-made "+lat+lon+alt" column is not used, because Excel turns it into a sum when the file is saved.

### The config file (YAML)

The config describes one template in four parts. It only needs editing when a template changes or a new one is added.

1. **Template URIs and license**: written into the pubinfo so Nanodash recognises the nanopub.
2. **Columns**: name, type of check, `required`, `unique` (value may appear only once) and `warn_duplicates` (same value twice only gives a warning).
3. **Triples**: for each statement, the subject, predicate and where the object comes from (a fixed IRI, a CSV column as IRI or as text).
4. **Display labels**: the readable name Nanodash shows instead of a code, taken from a column or from a small fixed lookup table.

## Step by step

Run the cells one at a time from top to bottom (Shift+Enter).

1. **Open the notebook:** in Colab, *File → Upload notebook* and choose `csv_to_nanopubs.ipynb`.
2. **Cell 1, install:** installs the `nanopub` and `pyyaml` packages (about 30 seconds).
3. **Cell 2, settings:** enter the file names (`CONFIG_FILE`, `CSV_FILE`). `EXCLUDED_IDS` lists rows to skip on purpose (by UUID); `TEST_ROW` picks which valid row is previewed. `PUBLISHER_ORCID` and `PUBLISHER_NAME` are only used for the preview. The publishing settings (`MODE`, `TEST_LIMIT`, `LOG_FILE`, `START_NEW_LOG`) are here too.
4. **Cell 3, upload:** a file picker opens; select the CSV and the YAML config together. When publishing in Colab, also upload the log file `published_nanopubs.csv`, if one exists.
5. **Cells 4–6:** load the helper functions. They print nothing.
6. **Cell 7, check:** prints the validation report (next section). Fix the CSV and re-run cells 3 and 7 until the rows you need are OK.
7. **Cell 8, preview:** builds one nanopublication and prints it as TriG. Compare it with one made in Nanodash. Nothing is signed or published.
8. **Cell 9, signing key:** looks for a key in Colab Secrets first, then in the local profile. It prints nothing.
9. **Cell 10, publish:** set `MODE` in Cell 2 (see below), run Cell 2, then this cell. It shows which key is used and who signs, then processes all rows that are OK, not excluded and not yet in the log file.

Colab forgets uploaded files when the session ends, so upload them again after a break.

## Publishing yourself: one-time setup

Everyone who wants to publish needs their own signing key, linked to their ORCID. This is done once.

- Have an ORCID iD.
- Create your own key pair for signing:
  - `pip install nanopub`, then generate the RSA keys.
  - Known pitfall: `np setup` has bugs. It is best to generate the keys with openssl instead.
- Publish an introduction nanopublication, which links your key to your ORCID (one command).
- Check on your Nanodash user page that the new key appears and is approved.
- Decide where you want to publish from, or set up both:
  - **Local:** keys and profile in `~/.nanopub` on your computer.
  - **Colab:** in your Google account under Colab *Secrets* (key icon in the left sidebar), add `NANOPUB_PRIVATE_KEY`, `NANOPUB_ORCID` and `NANOPUB_NAME`, and allow notebook access.
- Never put the private key into the Colab folder, GitHub or an email.

Each upload then follows the same steps: check the CSV (Cell 7), look at the preview (Cell 8), then Cell 10 with `"dry_run"`, optionally `"test"`, and finally `"publish"`. Keep the log file `published_nanopubs.csv`.

## Test server or real network

The `MODE` line in Cell 2 decides what happens. It works the same for everyone who runs the notebook. After changing it, run Cell 2 again, then Cell 10.

| MODE | What happens | Permanent? |
| --- | --- | --- |
| `"dry_run"` | All rows are built and signed, nothing is published | no |
| `"test"` | `TEST_LIMIT` rows (default 1) go to the **test server**; check them in Nanodash | no |
| `"publish"` | All new rows go to the **real network** | yes |

Go through them in this order. Notes:

- **Log file:** every row published for real is written to `published_nanopubs.csv` (UUID + URI) and skipped next time, so nothing is published twice. Keep this file; in Colab it is downloaded automatically after publishing and must be uploaded again next time.
- **Safety stop:** in `"publish"` mode, the cell stops if no log file is found, so earlier rows are not published again by accident. For data that was never published, set `START_NEW_LOG = True`.
- **Test publishes are not logged.** After a test, switching to `"publish"` still publishes those rows for real.
- **Keys:** the test server works as soon as a key is set up. For the real network, the key should first be linked to your ORCID via an introduction nanopublication (see *Publishing yourself: one-time setup*).
- **Creator:** when publishing, the creator in the pubinfo is taken automatically from the key in use, so the signature and the creator always match.

## Reading the report

A row with at least one ERROR is left out; all other rows are used. Line numbers match Excel (line 1 is the header).

| Level | Meaning | What to do |
| --- | --- | --- |
| ERROR | Value missing or in the wrong format | Fix the CSV; the row is skipped until then |
| WARNING | Allowed, but suspicious (e.g. two samples with identical coordinates) | Check with whoever collected the data |
| INFO | A column in the CSV is not used by this template | Nothing; just a hint |

What is checked, by type:

| Type | Check |
| --- | --- |
| datetime | Format like 2026-09-13T12:00:00 |
| url | Starts with http:// or https://, no spaces |
| mesh_id | D followed by 6–9 digits |
| envo_id | ENVO_ followed by 8 digits |
| orcid | Format and check digit, so typos in ORCIDs are caught |
| latitude / longitude / number | latitude −90 to 90, longitude −180 to 180, altitude a number; two samples at the same location give a WARNING |
| text | Not empty, if required |

The checks test the format, not the meaning: a valid but wrong ENVO term, or a real ORCID of the wrong person, passes.

## Things to consider

- **Published nanopublications are permanent.** They cannot be edited or deleted, only superseded by a corrected version. That is why the report and the preview come before any publishing step.
- **Who publishes and signs.** The plan is that external groups send their tables and we publish them. The nanopub is then signed with our key and lists us as creator, while the collector's ORCID from the CSV is credited in the provenance (`prov:wasAttributedTo`).
- **Keys.** Each person publishes with their own key: in Colab *Secrets* (tied to their Google account, not to the notebook) or in their local nanopub profile. The private key must never go into the Colab folder, GitHub or an email. With a key in Colab Secrets, only run notebooks whose code you trust.
- **Display labels.** Nanodash shows the names stored in the nanopub. Sample type and ecosystem names come from the CSV text, so typos there become visible labels. The MeSH purpose and the intention back-reference use a lookup table in the config; a new value shows as a bare code until it is added there.
- **Required fields** match the template in Nanodash. Optional template fields not yet covered by the config (permit, pH, conductivity, taxon, observation, temperature, several sample materials or collectors) can be added when someone needs them.
- **Excluded rows.** Questionable rows can be skipped via `EXCLUDED_IDS` instead of deleting them from the CSV.
- **Adding a template** means writing one YAML file and testing it with the preview against a Nanodash-made nanopub of that template.


