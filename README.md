# CSV → Nanopublications: User Guide

Authors: Tanja Gesslbauer, Mitja Zdouc

## Overview

The notebook `non-working code/csv_to_nanopubs.ipynb` turns a table of records into nanopublications in Nanodash.

It works for any template through a config file (YAML) per template and  a new template only needs a new config file. 
Currently, only one template is being covered.

**Current status:** the notebook checks a CSV, previews one nanopublication and can publish, step by step: dry run, test server, real network.


## Installation and running

*Nota bene: currenlty only tested on Ubuntu Linux 24.4. It assumes that UV is installed and available*

Install the project with `uv sync`

Run the tool with `uv run main <configfile.yml> <input.csv> <nanodashCredentials.json>`


## What you need


- The config file (should work as is).
- The data as a CSV (Excel: *Save as → CSV*).
- The filled-in credential file


## Supported Templates

### Declaring the collection of a sample

Uses the [corresponding YML file](declareCollectionSample.yaml) to convert a [csv-file](exampleSample.csv) to nanopublication.
Each row is turned in a separate nanopublication.

Please carefully prepare the CSV-file: we do not have good validation checks yet.

*Nota bene: you can adjust your license in the yaml file*

