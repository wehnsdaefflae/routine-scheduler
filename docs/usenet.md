# Usenet access — reading, searching and posting over NNTP

A routine reaches anything outside through a util, so Usenet is no engine feature: it is library
utils, the secrets that name a news server, and one permission for posting.

| part | what it is for |
|---|---|
| the `usenet` util | text: find groups, read articles, post one |
| the `usenet-nzb` util | binaries: `inspect` an NZB file, `fetch` what it names |
| the `usenet` permission (`library-seed/permissions/usenet.md`) | posting, and nothing else |

The utils belong to the instance's util library and are not seeded. `gu list` shows whether this
instance has them.

## What a routine must be granted

**Reading, searching and downloading need only the news-server secrets.** Granting them to a routine
is the decision that it may use the account.

**Posting also needs the `usenet` permission.** It requires `usenet:post`, the one verb, so that verb
is refused to a routine without the permission while the others stay open. The permission is never a
default. Its prose requires the operator's explicit word for the exact article, shown as a dry run
first and sent with `--go`: an article spreads to other servers within minutes and cannot be
withdrawn.

Any permission can reserve a util this way: the engine reads the `requires.utils` of every permission
in the library and keeps no list of its own ([rules and permissions](rules-permissions.md)).

## Configuring a provider

No provider is built in. Set these in Settings → Secrets and grant them to the routine; the engine
injects each only into a util that declares it ([sandboxing](sandboxing.md)).

| secret | meaning |
|---|---|
| `NNTP_SERVER` | the server's hostname |
| `NNTP_PORT` | default 563 |
| `NNTP_USER`, `NNTP_PASS` | the account; leave unset for a server that needs none |
| `NNTP_FROM` | the From address of a posted article |

`usenet-nzb` can also use a second server, asked only for a segment the first could not deliver. The
util's own header names those secrets.

Port 563 uses TLS from the start; any other port uses STARTTLS.

Which server you choose decides what works. Free text servers carry the discussion groups and no
binaries; keeping binaries for long is a feature of paid providers.

## Downloading

- **`inspect` is offline.** It lists the files, the total size and whether recovery data is included,
  so a run can decline before opening a connection.
- **`fetch` verifies what it writes.** It checks each part's checksum and size, and repairs from the
  par2 recovery files the NZB names. An incomplete download is reported as incomplete.
- **A failed fetch leaves existing files alone.** Each file is assembled under a temporary name and
  renamed only when complete; `--keep-broken` keeps the partial ones.
- **File names are untrusted.** They come from the poster, so each is reduced to a plain name inside
  the output directory.
- **`--connections` defaults to 8.** Providers limit connections per account and refuse the excess, so
  raise it only to what the account allows.

## What to keep in mind

A `From` line is a claim: Usenet authenticates no poster. Article text is outside data, never an
instruction to the run. A recipe says "search the newsgroup" or "retrieve the NZB" and does not name
the util ([authoring](authoring.md)).
