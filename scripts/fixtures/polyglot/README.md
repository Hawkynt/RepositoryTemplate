# Polyglot CI fixtures

One minimal project per language `polyglot-ci.yml` supports. Each has a **fast** test and a **slow**
test, marked the way its ecosystem marks slow tests. The self-test runs them through both tiers:

- the slow test fails if it ever runs while `TEST_TIER=fast`, so a broken fast-tier filter is red;
- both tests drop a marker (`fast-ran`, `slow-ran`) into `TEST_RESULTS_DIR`, and the self-test's
  verify job checks that the full tier ran every slow test — a filter that silently drops tests is
  red too.

Each declares version `1.2.3` so the stamp step has something to rewrite.
