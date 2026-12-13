# Still open after the rulings

The thirty-four points raised by the first version of this suite were ruled on and written into `spec/AXS-1.md`; the suite follows those rulings and no test carries an `AMBIGUITY` tag any more. Three more points on wording were settled by the text since (`spec/rulings.md`, S6 to S8) and are removed; the remaining items keep their numbers. What remains:

## Limits of a black-box suite

4. **Signal recovery and other limits.** A write lock after the signal intent exposes exit 4. The scenario can identify the intent using the external recorder and the journal hash. Neither status nor audit returns a per-signal outcome. The suite observes the consequences of lock ordering in `test_concurrency`. Unit tests exercise refusal retention with a reduced limit and the one-minute boundary with a controlled clock. The failures `storage_error` and `unsupported_platform` have no trigger in these scenarios.
5. **Planted violations need the store's schema (section 11, G3 and G10).** The specification does not give the tables of `commons.sqlite`. `test_plants_schema_aware` discovers names read-only and skips, with the reason, when a table or column it needs is not found; `test_g10_audit_plants` plants only what needs no schema (artifact files, the raw bytes of a body and of the head hash).
