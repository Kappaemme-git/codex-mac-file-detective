# Evidence schema

The scripts exchange JSON with `schema_version: "1.0"`.

## Search JSON

- `query`: original natural-language clue.
- `roots`: absolute searched roots.
- `filters`: terms, phrases, kind, applications, and date bounds.
- `stats`: discovered, inspected, excluded, Spotlight, fallback, and returned counts.
- `candidates[]`:
  - `id`: run-local identifier such as `MFD-001`.
  - `path`, `name`, `extension`, `kind`, `size_bytes`.
  - `created_at`, `modified_at`, and optional `creator`.
  - `score`, `coverage`, and `label`.
  - `matched_terms`, `matched_phrases`, `matched_fields`, and `reasons`.
  - `snippet`: short secret-sanitized local content excerpt.
- `limitations[]`: missing tools, truncation, indexing, and scope caveats.

## Preview manifest

- `previews[]`: candidate ID, original path, preview path, and result.
- `result`: `CREATED`, `UNSUPPORTED`, `FAILED`, or `SKIPPED`.

## Manual review

Optional `review.json`:

```json
{
  "decisions": [
    {
      "candidate_id": "MFD-002",
      "decision": "CONFIRMED",
      "reason": "Preview contains the remembered green pricing table."
    }
  ]
}
```

Allowed decisions are `CONFIRMED`, `BOOST`, and `REJECTED`. A decision requires a concrete reason. `CONFIRMED` is appropriate only after direct content or visual inspection. The report generator applies confirmed and boosted results before rejected ones while preserving the original score as evidence.
