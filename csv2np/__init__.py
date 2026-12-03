"""Turn the rows of a CSV file into nanopublications, guided by a YAML config per template.

The steps are separate modules, so each can be replaced or extended on its own:

    config.py      read the YAML config of a template
    table.py       read the CSV
    validation.py  check and normalize the values of each row
    labels.py      look up display labels for ontology terms
    builder.py     turn one row into an (unsigned) nanopublication
    network.py     ask the network which records are published already
    publishing.py  credentials, signing, publishing, publication log
    cli.py         the command line tool that ties them together
"""
