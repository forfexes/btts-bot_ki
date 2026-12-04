# NETRATTLER temporal benchmark (offline QA)
Run `python -m unittest -v test_netrattler_temporal_benchmark_qa` and then
`python netrattler_temporal_benchmark_qa.py < verified-fixtures.json` in an authorized private environment.
The standard-library harness never contacts a service or writes to a database. Do not commit provider or private fixture inputs.

Input has top-level `cases` and `quotes` lists. See the regression fixtures for the complete schema.
Prepare cases by joining verified receipt data only: directly observed source quote and UTC kickoff,
recorded candidate and baseline prediction on the same event, strict fit cutoff preceding prediction,
and a verified win/loss for the same provider fixture, market, selection and line.
Canonical market, selection and numeric line must be specified by the original source receipt, never inferred.
Quotes need an explicitly verified observation timestamp; neither import date nor date-only fields substitute.
Only the most recent unambiguous observation for the **same bookmaker** strictly after decision and strictly
before kickoff, no older than 30 minutes at kickoff, contributes to CLV. It is a closing proxy, not a guarantee of
the operator's final quote. Conflicting quotes at the latest observation and repeated fixture/market/selection
cases are rejected. No team-name or kickoff-date join creates provider identity.

The Brier difference is calculated on the identical accepted subset and does not establish a model lift
or predict future profit. Report the sample, time span, selection/receipt coverage and uncertainty separately,
and never promote a model solely from these descriptive metrics. This QA harness does not change live automation.
