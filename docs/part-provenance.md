# Part provenance

A record, kept beside a library symbol, of where each of its pins came from.

## Why it exists

A library symbol is the authority on a part. Stage 5 wires what it says, and
ERC judges the board by its pin types. Until now nothing recorded *why* a pin
is what it is. A symbol's `Datasheet` property names a URL, with no revision
and no page, and a vendor replaces the file behind a URL without telling
anyone.

That is enough while everything is right. It stops being enough the first time
somebody has to ask one of these:

- a pin is wrong on a built board: which document was it read from, and was
  the document wrong or the reading?
- a vendor publishes a new revision: which pins did we take from the old one?
- a symbol was edited last month: did its meaning change, or only its drawing?

The answers are cheap to write down when the pin is first drawn and expensive
to reconstruct afterwards. So they are written down, in the same repository as
the symbol, where they diff and are reviewed with it.

## Where a record sits

    <root>/<Lib>.kicad_symdir/<Name>.kicad_sym       the symbol
    <root>/<Lib>.provenance/<Name>.symbol.yaml       its record

`<root>` is any library root: a project's `libraries/symbols`, or a directory
of the shared modules library. A flat `<Lib>.kicad_sym` file takes its records
from the same `<Lib>.provenance/` directory, one per symbol.

`.provenance` is not a library and cannot be taken for one. Lookups probe
`<Lib>.kicad_symdir` and `<Lib>.pretty` by exact name.

## What a record says

```yaml
schema: part_provenance.v1
part: Vendor:XYZ1234
kind: symbol
documents:
  datasheet:
    type: datasheet
    title: XYZ1234 data sheet
    publisher: Vendor Inc.
    number: DS-1234
    revision: 1.10
    date: 2026-03
    page_count: 42
    sha256: 9f2c4e1ab07d5c3368a1f0e2d4b6c8a09f2c4e1ab07d5c3368a1f0e2d4b6c8a0   # of the file that was read
    url: https://vendor.example/ds-1234.pdf
    retrieved: 2026-03-18
    kept: Vendor.source/XYZ1234/ds-1234.pdf
pins:
  1: {name: VDD,  type: power_in, status: reviewed, source: {document: datasheet, page: 7, section: Table 3}, by: A. Reviewer, date: 2026-03-19}
  2: {name: GND,  type: power_in, status: claimed,  source: {document: datasheet, page: 7}}
  3: {name: nRST, type: input,    status: unknown,  source: null}
```

**Documents are named by hash.** `sha256` is of the file as it was retrieved,
and it is what says which document was read. The URL says where it was found
that day. `kept` is where our copy is when it lives in the same repository,
relative to the library root.

A record does not need the file. A document that may not be passed on stays
with the project that holds it, and the record still names it by hash, so a
copy produced later can be shown to be the one that was read. Whether a file
may go into a library other people use is its contributor's to say: see
"Where responsibility sits" in [component-library.md](component-library.md).

**Every pin has an entry**, on every unit, including the ones nobody has traced
yet. A pin with no known source says so: `status: unknown`, `source: null`. An
honest gap is the point. A record that listed only the pins someone had
checked would read as complete.

**The entry repeats the pin's name and type.** That is what ties the record to
the symbol: change a pin in the library without changing its entry and the two
no longer agree.

**Values are text, read as written.** YAML on its own would read `1.10` as the
number 1.1 and a bare date as a date object. Here a revision is exactly the
characters in the file.

## How far a pin has been checked

| status | means | needs |
|---|---|---|
| `unknown` | no source is known | `source: null` |
| `claimed` | a source is cited and nobody has checked it | a document |
| `reviewed` | a named person compared the pin with the cited page | a document with a `sha256`, a `page`, `by` and `date` |

A citation is a claim, not a check. A page number produced by a model, copied
from a vendor's library or remembered from last year looks exactly like one
somebody verified, so the record keeps the two apart, and nothing promotes a
`claimed` pin to `reviewed` but a person putting their name to it.

## Checking

```
blpl part-provenance <root> [<root> ...] [--require-records] [--json]
```

For every symbol in each root it reports how many pins are `reviewed`,
`claimed`, `unknown`, or covered by no record at all, and it fails (exit 1)
when a record that exists is wrong:

| finding | what happened |
|---|---|
| `pin_not_recorded`, `pin_not_in_symbol` | the symbol and the record list different pins |
| `name_differs`, `type_differs` | a pin was edited and its entry was not, or the other way round |
| `status_source_mismatch` | `unknown` with a source, or another status without one |
| `unknown_document` | a pin cites a document the record does not define |
| `page_out_of_range` | the cited page is past the document's `page_count` |
| `page_required`, `review_unsigned`, `document_not_pinned` | a `reviewed` pin is missing what a review has to state |
| `kept_missing`, `kept_differs`, `kept_outside_root` | the kept copy is absent, is not the file the hash names, or is not under the root |
| `wrong_part`, `orphan_record`, `unrecognised_record` | a record is filed where nothing will read it as intended |
| `unreadable_record`, `unreadable_symbol` | a file could not be read |

A pin whose entry has a finding is counted as `unknown` until it is fixed: an
entry that is wrong vouches for nothing. A record in which a key is written
twice is refused, where YAML alone would quietly keep the second.

A symbol with no record is counted and is not a failure, unless
`--require-records` is given. A library adopts this one part at a time, and a
check that failed on everything not yet written would be turned off before it
caught anything.

## What it does not do

- **It does not read the document.** The check compares a record with its
  symbol and with the files it names. Whether page 7 really says pin 1 is VDD
  is what `reviewed` records a person having checked.
- **It covers pins, not pads.** A footprint's pad positions come from a package
  drawing and deserve the same treatment. They do not have it yet.
- **A number drawn more than once is one pin**, as it is everywhere else in the
  pipeline: the record has one entry for it, describing the first.
- **Nothing in the pipeline reads the records yet.** A board is not held back
  because a part on it has `unknown` pins.
