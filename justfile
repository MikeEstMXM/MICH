# MICH: one command to check a change. Needs `just` (~/.local/bin/just). The work is in scripts/check.py.
# Why it is built this way: docs/decisions.md > One check command.

# list the commands
default:
    @just --list --unsorted

# quick check while building (about 1.5 min): api, web, worker, paper, histdata. Or name areas: just check api web
check *areas:
    @python3 scripts/check.py quick {{areas}}

# everything before handover (about 6 min): adds the real-data gates, slow tests and the web production build
check-full *areas:
    @python3 scripts/check.py full {{areas}}

# rewrite the shared API examples (api-examples/) from what the API answers now, and show the diff
examples *args:
    @python3 scripts/examples.py {{args}}
