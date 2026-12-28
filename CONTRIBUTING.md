# Contributing

How to report a problem, fix one, translate, or add a screen or a source. The architecture is described in [docs/mimari.md](docs/mimari.md) and the rules for screens in [docs/arayuz.md](docs/arayuz.md); both are in Turkish. Issues and pull requests are welcome in English and Turkish.

## Reporting a problem

Say what you typed, what you saw and what you expected. Add your operating system, your Python version, what the `DURUM` screen says and the output of `python3 -m bt --denetle SCREEN`. A wrong number is a bug like any other: tell us which number, and where the right one can be checked.

**Never attach your portfolio, `user.db`, your keys or data you downloaded.** From `data/log/terminal.log`, copy only the lines that matter.

## Translating

Start with [docs/translating.md](docs/translating.md). A translation is one list of texts, and a half-finished one is already usable.

## Setting up

Python 3.9 or newer is all you need; there are no packages to install. To work without touching your own data, use a separate data folder:

```
BT_DATA_DIR=/tmp/bt-try python3 -m bt --port 8790
```

To work offline with data already in place, build the generated market. The folder name must start with `bt-test-`:

```
BT_DATA_DIR=/tmp/bt-test-sample python3 -m tests.ornek kur 2026-12-24T19:30
BT_DATA_DIR=/tmp/bt-test-sample python3 -m tests.ornek sun 2026-12-24T19:30 --port 8790
```

## Tests

```
python3 -m tests.hepsi                    # all of them, about a minute
python3 -m unittest tests.test_kaynak     # only one
python3 -m tests.baslatici                # the launcher itself: starts the program, asks it a question, stops it
python3 -m tests.goruntu                  # takes the README pictures again from the sample market
```

Tests never go online and never write to your real data folder. `test_arayuz` needs Chrome, Chromium or Edge and is skipped without one; it is also skipped on Windows. Try your change on the oldest supported version too: Python 3.9. The same tests run on Ubuntu, macOS and Windows for every push ([`.github/workflows/sinama.yml`](.github/workflows/sinama.yml)).

## A new screen

1. Write a function in the right file under `bt/fn/`; give it a code, a name, a group and a description with `@fn`. It takes a `Ctx` and returns a list of blocks. There is an example in [docs/arayuz.md](docs/arayuz.md).
2. Calculations belong in `bt/model/`; a screen only reads and arranges.
3. Do not call a source directly from a screen. If there is no data, say why and what to do with `NoData`.
4. Write its help entry in the `SCREENS` dictionary of `bt/fn/yardim.py`: what it shows and how to read it. A screen without one fails the tests.
5. Try it with all its options, `python3 -m bt --denetle CODE`, then with an empty store and on other dates, `python3 -m unittest tests.test_ekranlar`.

## A new source

1. **Read the terms first.** Do not add a source that forbids automated access, needs a login or costs money. Never get around bot protection and never pretend to be a browser.
2. Add its row to `config/kaynaklar.csv`: name, what it is for, addresses, color (`yesil` allowed, `sari` unclear or personal use only, `kirmizi` forbidden), whether it is on by default, the day you read the terms, the link, one sentence on what they say, and the credit it asks for. Run `python3 -m bt.core.kaynak`; the lists in the READMEs and in `NOTICE` are written from this file.
3. `bt/sources/<name>.py`: download, check, convert. Go online only through `bt.core.http.fetch`. If the answer is not in the expected shape, raise `FetchError(errors.CONTRACT, …)`; never return empty silently.
4. Add the server's request interval to `HOSTS` in `bt/core/http.py`, and its name, data and fallback to `SOURCES` in `bt/core/health.py`. Its row on the `DURUM` page and the job that downloads it are in `KATALOG` and `ALAN` in `bt/model/durum.py`.
5. If it is downloaded regularly, add a job to `bt/jobs/registry.py`.
6. Write tests with a small, invented example shaped like the source's real answer: a correct one, a broken one and an empty one.

To add an exchange, see [docs/mimari.md](docs/mimari.md#yeni-borsa-eklemek).

## Rules

- Python standard library only. No build step in the browser, and nothing is loaded from the internet at run time.
- It must run on Python 3.9: no `match`, no `zoneinfo`, no `X | Y` at run time. Every file starts with `from __future__ import annotations`.
- An empty value is not zero. The unknown stays `None` and appears as “–”.
- An error is never shown as “no data”. A failed refresh never overwrites good data on hand.
- The same number is the same on every screen: use the existing function for a price, a rate or a ratio, do not write a new one.
- Database changes go to the end of the list in `bt/core/schema.py`; a published step is never edited.
- No market data, copies of source responses, news text, personal records or keys in the repository.
- No directing words on the screen (“buy”, “sell”, “best stock”); write the measure and its value.
- **Interface texts are written in Turkish, with their English next to them.** Turkish is the source language: write the sentence in Turkish where it is needed and put its English into `bt/dil/yeni/<topic>.en.json`; [the guide](docs/translating.md#adding-a-new-text-in-the-code) shows how. The tests list every text without an English version. If you don't speak Turkish, write the text in English, say so in the pull request, and we will add the Turkish.
- Comments and commit messages in the existing code are in Turkish; English ones are fine in yours. A comment only says what the code cannot: the reason.
- One change per commit; if behaviour changes, its test changes in the same commit.

What you send is distributed under this repository's license, [AGPL-3.0](LICENSE). If you add someone else's code or data, write its license and location in `NOTICE`.
