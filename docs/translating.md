# Translating the terminal

The program is written in Turkish and thinks in Turkish. Nothing else in the code knows about languages: when a response leaves the server, it is translated once, in one place (`bt/dil`). So a translation is only a list of texts, and you do not need to read Python to add one.

English is the main language of the interface. A text that is missing in your language falls back to English, so a half-finished translation is already usable.

## The files

| File | What it holds |
| --- | --- |
| `bt/dil/tr.json` | `{"id": "Turkish text"}`. Written by the program; do not edit it |
| `bt/dil/en.json` | `{"id": "English text"}`. Translate from this one |
| `bt/dil/de.json`, `fr.json` … | the same ids in your language |
| `bt/dil/soz/de.json` | words people type into the command line, for example `"gainers, top gainers"` for `MOST` |
| `bt/dil/diller.json` | how your language writes numbers, dates and months |
| `bt/dil/yeni/` | texts added since the last tidy-up, in the form `{"Turkish text": "translation"}` |

## Adding a language

1. Check that your language is in `bt/dil/diller.json`. If not, copy the `en` entry and change the separators, month names and units.
2. Copy `bt/dil/en.json` to `bt/dil/<code>.json` and translate the values. Leave the ids alone.
3. Copy `bt/dil/soz/en.json` to `bt/dil/soz/<code>.json` and write what people would type in your language.
4. Run `python3 -m unittest tests.test_dil`. It finds broken placeholders and commands that got lost.
5. Start the program and pick the language at the top right.

## Rules for the texts

- **`{0}`, `{1}` are filled in by the program.** Keep all of them; the order may change. `"{0} of {1} stocks rose"` can become `"Von {1} Aktien stiegen {0}"`.
- **Plurals:** `{0|share|shares}` picks the word that fits the number in place 0. Give as many forms as your language has, in the order small to large (Polish and Russian: three).
- **Commands stay as they are.** `` `THYAO GP` `` or `EQS` must be the same in every language.
- **Same word, two meanings:** an id may carry the screen it belongs to. `"1f2e3d4c@OMON": "Bid"` is used only on that screen, `"1f2e3d4c"` everywhere else. `@JS` means the text lives in the browser code.
- **Numbers and dates** inside texts are written the way your language writes them by the program. Do not touch them.
- **Tone:** plain and short, the way you would explain it to a friend who is curious about investing but does not work in finance. No advice to buy or sell.

Company names, headlines, filings and anything the user typed are never translated.

## Adding a new text in the code

Write it in Turkish where it is needed. Then put its English version into `bt/dil/yeni/<topic>.en.json`; the key is the Turkish text with `{0}`, `{1}` in place of the variables. `tests/test_dil.py` lists every text that has no English version yet, ready to copy.

Write whole sentences. `f"Sales {a} rose" if x else f"Sales {a} fell"` can be translated; `"Sales " + ("rose" if x else "fell")` cannot.
