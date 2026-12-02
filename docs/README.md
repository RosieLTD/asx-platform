# ASX Economic and Alternative Intelligence Platform

Personal research project. See the Foundation Document (v0.2) for architecture and plan.

## Everyday commands
    asxp init-db          # create the database and tables
    asxp ingest dummy     # run the test pipeline
    asxp health           # check everything is healthy
    pytest -q             # run all tests

## Folders
- config/sources.yaml : source registry (licence and access rules)
- src/asxp            : the code
- tests               : automated tests
- data                : local data (not stored in Git)
- docs                : documentation
