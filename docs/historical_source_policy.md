# Historical source policy

- OddsPapi: documented v4 historical-odds endpoint; only confirmed finished football fixtures, at most three bookmakers per call. Provider states history since January 2026; test actual availability per fixture. Preserve market/outcome/player IDs, timestamp and active status. No database writes from the probe; no provider data in public GitHub artifacts. See https://oddspapi.io/en/docs/get-historical-odds and https://oddspapi.io/en/legal/terms.
- Footiqo: no public automated API. No crawling or automated export; only manually obtained files with appropriate licence. See https://footiqo.com/terms-of-use/. Do not enable a crawler or pay for a dataset.
- 22bet direct: historical availability not verified. Do not infer past odds from current feeds or match results.
- No production promotion without a verified historical schema, retention/usage permissions, cross-source mapping, and archive deduplication. Same bookmaker family must not automatically count as independent evidence.
