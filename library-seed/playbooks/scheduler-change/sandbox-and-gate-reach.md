# When you cannot reach the gate

Every path outside the conversation's own directory is walled off unless the confirmed setup or a
grant opens it. Permission walls right at the start usually mean that the setup was skipped.

## Probe, don't assume

- `read_file` and a command run in different jails, and a command may run in the virtual machine. A refusal
  in one says nothing about the other, and an empty listing from a command can be its own wall
  rather than an empty directory. Test the jail you intend to use.
- An "allow once" grant is spent by the first action it covers; the observation that spends it says
  so. Work that needs the same folder many times needs the folder in the setup.
- Probe again before you claim that a grant ended or that it still holds.

## The gate in a child run or a background task

A child has no `shell` action, and its sandbox denies the status socket of pytest's rerun plugin:
pytest exits 3 with an internal error and no test runs. The gate script's own docstring gives the
call form for a child, with the flags that turn the plugin off. That run has no shield against
flakes, so use it for a selection and never as the gate of record.

Where the gate cannot run at all, say so in the first reply and hand it to the operator on the host:
one gate of record, their stamp. Never start a second gate beside a running one, and ignore the
output of an attempt of your own that it overtook.

## Reading the verdict

- `green`, `flaky`: every stage ran. Either may be merged; name the flake.
- `red`: a test really failed. Restore the tree and fix it; never merge.
- `timeout`, `unavailable`, or an `invocation_error` with no test run: nothing is known about the
  candidate. It is neither a red nor a pass; say it in those terms so that nobody takes it as
  evidence.

Always cite the stamp, the time each stage took and where the evidence lies.
