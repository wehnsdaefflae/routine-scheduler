# The identification loop, item by item

## Pass 1: enumerate

Go photo by photo. Write a row for each distinct object: `id | location | description | amount |
status`, the status one of `confirmed`, `inferred`, `unidentified`. Never skip what you cannot
name: an unnamed row is how you prove completeness later.

## Pass 2: crop the doubtful

For each `inferred` or `unidentified` row:

- Crop at the full resolution of the source, tight on the single item.
- Name the crop after the item, not the photo (`small-jar.jpg`, `jar-left.jpg`).
- **View the crop before you use it.** The common failure is a wide region with two items in it:
  the user answers about the wrong one, and two rounds are wasted.
- Give a second cut a new filename. A reused name can show you the cached version and repeat the
  mistake.

## Pass 3: ask

One message, images inline, items numbered. For each:

- the image, with a caption that names the location;
- what you can read off it: colour, fill level, fragments of a label, the type of container;
- two to four candidate answers;
- your recommendation, in bold.

Pair exactly one image with exactly one question. Three filenames listed against three items
reliably produce mismatched answers.

## What no photo resolves

Opaque lids, sealed boxes, scraped-out tubs, unlabelled containers. Say at once that no photo can
settle it, ask directly, and record the answer as the user's word.

## Comparisons

When the user refers to an earlier answer ("that is the one I mentioned"), cut **both** candidates
afresh, view them side by side and describe each concretely: colour, fill level, label, how it has
been used. Then say which assignment was wrong, which item is unidentified again, and what the
evidence was. Two variants of the same thing is a possible answer.

## The record of overturned calls

Keep a short list in the inventory of every visual call the user corrected (`flour → icing sugar`,
`machine oil → varnish`). It tells the user how far to trust the rest, and shows which kinds of
item you misread.
