# Output compression

Large command output is re-encoded without loss before the model reads it. The encodings remove repetition: a path
written on every line, a column name in every row. Compression is engine behaviour and not a setting, because an
encoding that loses anything or saves nothing is never shown.

## The encodings

Each encoding in `engine/observations/lossless.py` is a transform with its exact inverse. Its result is used only
when the inverse gives the captured output back: byte for byte for text, value for value for JSON.

| encoding | input | what the model reads |
|---|---|---|
| `json` | a JSON object or array | the same, minified |
| `json-table` | JSON with arrays of at least four flat objects with the same keys | each such array as `{"$table": {"cols": […], "rows": […]}}` |
| `grep` | `path:line:text` search hits | each path once, as a heading over its hits |
| `paths` | one path per line | each folder once, as a heading over its names |

A label above the text tells the model how to read it. JSON is compared strictly: numbers keep their spelling, and
duplicate keys and non-standard numbers fail the check. Only whitespace, and the spelling of escaped characters,
may differ. Everything is standard library, so it adds no dependency and no service to the path.

## When it applies

`command_output` in `engine/observations/capture.py` is the one place it happens. All of these must hold:

- The call is a util, script or `shell` command that succeeded.
- Its stdout is at least 2,000 characters and was captured whole.
- One of the encodings fits. Logs and prose fit none, and stay as they are.
- The encoded text fits the observation cap of 8,000 characters without a cut.
- Label, text and pointer together are smaller than the capped preview and pointer they replace.

Otherwise the ordinary capped preview stands, with its pointer to the full output. stderr, failed commands, files
read with `read_file` and a person's messages are never compressed.

The original is saved first, under `runs/<run>/outputs/`. It lives as long as the run, and `read_file` pages through
it like any file. The transcript keeps the preview the model read, so a replay compresses nothing and the prompt
that was already sent never changes.

A failure of any kind leaves the ordinary preview in place. It never fails the call.

## Where the numbers surface

**For one command**, the observation's `compression` field holds the `status`, the `reason`, the sizes, the
estimated saving and the time. The console prints them as a line under the output, for the operator only.

| `status` | meaning |
|---|---|
| `applied` | the encoded text replaced the preview |
| `unchanged` | an encoding fitted, and the result was no smaller or did not fit whole |
| `skipped` | the command failed, the output was small, or no encoding fits it |
| `fallback` | the encoding failed its own check or raised; the original preview was kept |

**For a routine over time**, the *Output compression by routine* table on Stats adds up the same outcomes from the
usage stream ([run analytics](run-analytics.md#output-compression-stats-tab--output-compression-by-routine)).
`fallback` is shown there as *rejected*. It should stay near zero: each one costs time and buys nothing.

The saving is the difference in characters divided by four. It is an estimate, not a bill.
