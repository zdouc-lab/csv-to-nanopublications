# CSV → Nanopublications: User Guide

## Overview

This command line tool turns a table of records into nanopublications, the same kind you would otherwise create one by one in Nanodash. Each row of the CSV becomes one nanopublication.

It works for any template through a config file (YAML) per template: a new template only needs a new config file.
Currently, only one template is being covered.

## Installation and running

*Nota bene: currently only tested on Ubuntu Linux 24.04. It assumes that [uv](https://docs.astral.sh/uv/) is installed and available.*

Install the project with `uv sync`.

Run the tool with

```
uv run main.py <configfile.yaml> <input.csv> [<credentials.json>] [--publish test|live]
```

Go through these steps in order. Only the last two send anything to a nanopublication server:

| Step | Command | What happens |
| --- | --- | --- |
| 1. Check | `uv run main.py declareCollectionSample.yaml exampleSample.csv` | The CSV is checked and one unsigned preview per row is written to `nanopubs/`. No key needed. |
| 2. Sign | `uv run main.py declareCollectionSample.yaml exampleSample.csv credentials.json` | As above, but the files are signed with your key. Nothing is published. |
| 3. Test | `... credentials.json --publish test` | The nanopublications go to the **test server**. Add `--limit 1` to try a single row first. |
| 4. Publish | `... credentials.json --publish live` | The nanopublications go to the **real network**, after you confirm. This is permanent. |

`uv run main.py --help` lists all options.

## What you need

- The config file of the template (should work as is).
- The data as a CSV (Excel: *Save as → CSV*). Comma and semicolon separated files both work, and so do decimal commas in numbers.
- For signing and publishing: a credentials file. Copy `credentials.example.json` to `credentials.json` and fill in your ORCID, your name, and your private RSA key (the key itself, or the path of the file that holds it). `credentials.json` is listed in `.gitignore`: never commit it.

## The report

The tool first prints what it found in the CSV. Line numbers are those of the CSV file (line 1 is the header).

| Level | Meaning | What to do |
| --- | --- | --- |
| ERROR | A value is missing or has the wrong format, or an ontology term is unknown | Fix the CSV. Nothing is published while there are errors. |
| WARNING | Allowed, but suspicious (e.g. two samples with identical coordinates, or a column the template does not use) | Check with whoever collected the data |

For ontology terms (ENVO, MeSH, ...) the readable name is looked up at the [EBI Ontology Lookup Service](https://www.ebi.ac.uk/ols4/), as Nanodash does. It becomes part of the title of the nanopublication ("Sampling from village biome"), so the list the tool prints is a good place to spot a wrong ID. `--no-lookup` switches the lookups off.

## Not publishing twice

Two things keep a record from being published a second time:

- **The network is asked first.** If the config names an `id_column` (for samples: `sampleLabel`), the tool asks the nanopublication network whether a record with the same ID exists already, however it got there: through this tool, through Nanodash, or from somebody else's computer. Such rows are listed with the existing nanopublication and skipped. The check is part of every run, so step 1 already shows what is there. With `--publish test` the test server is asked, otherwise the real network. If the network cannot be reached, nothing is published.
- **The publication log.** Every published row is written to a log file next to the CSV (`<name>.published.csv`: row, server, nanopublication URI, date). Rows that are in the log are skipped when the tool runs again, so a run that was interrupted can simply be repeated. Keep this file together with the CSV, and commit it.

So give every row an ID that is unique. A row without one cannot be looked up on the network (the tool warns about it), and the log then recognizes it by all of its values together: correct a value, and it counts as a new row.

Neither of the two is a way to change a record. To correct a sample that is already published, use Nanodash.

## Supported Templates

### Declaring the collection of a sample

Uses the [corresponding YAML file](declareCollectionSample.yaml) to convert a [csv-file](exampleSample.csv) to nanopublications.

Please carefully prepare the CSV-file: the checks only cover the format of the values, not whether they are right.

*Nota bene: you can adjust your license in the yaml file.*

## Adding a template

Copy `declareCollectionSample.yaml` and adapt it; the comments in the file explain each part. In short, it lists

1. the template URIs and the license,
2. the columns of the CSV and how each is checked, and which of them holds the ID of a record,
3. the triples: for each statement of the template, the subject, the predicate and where the object comes from (a fixed IRI, or a column as IRI or as text).

The nanopublications should come out the way Nanodash would have made them from the same template. The command line tool of [nanopub-java](https://github.com/Nanopublication/nanopub-java) (version 1.98.1 or newer, needs Java) can verify this for the signed files in `nanopubs/` before anything is published:

```
java -jar nanopub-<version>-jar-with-dependencies.jar check-template nanopubs/*.trig
```

## For developers

The code is in `csv2np/`, one module per step, so that a step can be extended (more checks, for example) or reused elsewhere (a web service, for example) on its own:

| Module | Step |
| --- | --- |
| `config.py` | reads the YAML config and checks that it is consistent |
| `table.py` | reads the CSV |
| `validation.py` | checks and normalizes the values; a new kind of check is a new function there |
| `labels.py` | looks up readable names for ontology terms |
| `builder.py` | turns one row into a nanopublication |
| `network.py` | asks the network which records are published already |
| `publishing.py` | credentials and the publication log |
| `cli.py` | the command line tool that ties them together |

Run the tests with `uv run python -m unittest`. They need no network and no key.

The folder `non-working code/` holds the earlier notebook this tool was derived from.
