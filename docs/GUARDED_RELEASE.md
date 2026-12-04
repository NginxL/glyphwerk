# Guarded localization changes

Keep the legally obtained base ROM and screenshots on your machine. Commit operations and test fixtures built from synthetic data only.

## In-place changes

`glyphwerk operations --base base.gba --operations edits.json --line port --profile profiles/firered_bpre.json`

An operation set contains `input_sha256`, `output_sha256`, and an `ops` array. Each operation has an `offset` (decimal integer or `0x` string), `expected_hex`, and `replace_hex`. The last two fields must have the same byte length and include padding when the patch uses it. You can group sets in a top-level `lines` object and select one via `--line`. Both hashes, original bytes, protected header, ROM bounds and non-overlap are checked before output. `--out` creates a new file only after these checks and the pointer review pass.

The audit lists any candidate word pointing inside an edited range in the resulting ROM. Each review in `--review` is an item in `references` with `source`, `target` and `classification`. Both addresses are file offsets. Classify each candidate as `table`, `script`, `literal`, or `data` after checking its source. Genuine interior references and unknown candidates block writes. `data` requires affirmative evidence that the candidate is only incidental bytes. Keep the reason in your review. For a guarded change to an existing literal, include the old and new literal words as their own operation. The scan covers listed ranges only. If you edit a whole string, list the entire slot including its terminator so references into conserved bytes are visible too.

## Native print gate

`glyphwerk native-print --rom candidate.gba --profile profiles/firered_bpre.json --plan print-plan.json --receipt print-results.json --evidence-dir captures`

The plan contains `cases` with `id`, `window` (profile key), `text` (PCS notation), and optionally `expected_rendered` (for expanded buffers) and `scroll_expected` (default `false`). The local emulator probe opens the actual window and records rendered text, width in pixels, space from the text origin to the inner right edge, visible line count, scroll behavior and a screenshot. Save `rom_sha256` for the ROM actually loaded and one `cases` entry per ID with `text`, `width_px`, `available_px`, `lines`, `scroll_expected`, `image` and `image_sha256`. The receipt's `scroll_expected` records whether scroll or paging was observed. Paths are relative to the evidence directory. `--font-widths` selects the measured width table when the default font differs. Run the print capture in both regular and worst-case placeholder states.

The gate compares a complete plan against actual recorded results, checks encoding and widths, and binds local evidence to the exact candidate. The emulator adapter supplies the measurements. The validator can check a receipt but does not detect a forged trace. Keep the runnable capture script and a negative control with the test case.
