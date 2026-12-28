# OpenFinanceTerminal

[Türkçe](README.tr.md) · [**Try the demo in your browser**](https://benginn.github.io/OpenFinanceTerminal/)

A free, open-source market terminal that runs on your own computer. Type a symbol, press Enter, and read the data: prices, charts, financial statements, screeners, macro, your portfolio.

![Home screen: indices, chart, sectors and heat map](docs/goruntu/ana-ekran.png)

*Companies and prices in the pictures and in the demo are invented.*

- **Nothing to install.** Python 3.9 or newer is enough. No packages, no account, no API key.
- **Private.** It has no server and no tracking. Your portfolio stays in a file on your computer.
- **Keyboard first.** `AAPL GP` opens Apple's chart, `EQS` the stock screener. Plain words work too: `gold price`, `top gainers`.
- **It shows data, not opinions.** No tips, no ratings of its own on the main screens, no broker connection.

## Start in three steps

New to GitHub? This is all you need. No programming knowledge required.

1. **Download.** Press the green **Code** button at the top of this page, then **Download ZIP**. Unzip it into a folder you will keep.
2. **Open it.** In that folder:

   | System | Do this |
   | --- | --- |
   | Windows | Double-click `start.bat` |
   | macOS | Double-click `start.command` |
   | Linux | Run `sh start.sh` in a terminal |

3. **Choose your data.** Your browser opens at `http://127.0.0.1:8787` and asks where the data should come from. Press **Start**. A six-step tour then shows you around.

To stop the program, close its window. If Python is missing, the launcher offers to download a private copy (20–30 MB) into the same folder; nothing else on your computer changes.

<details>
<summary><b>macOS says it could not verify the file</b></summary>

The program is not registered with Apple, so macOS asks once. Press **Done**, open System Settings → Privacy & Security, and press **Open Anyway** next to `start.command`.

Or open the Terminal app, type `sh` and a space, drag `start.sh` into the window and press Enter.
</details>

<details>
<summary><b>Windows shows a blue warning</b></summary>

Windows asks for confirmation for files that came from the internet. Press **More info**, then **Run anyway**.
</details>

<details>
<summary><b>I use git and a terminal</b></summary>

```
git clone https://github.com/benginN/OpenFinanceTerminal.git
cd OpenFinanceTerminal
python3 -m bt
```
</details>

<details>
<summary><b>I want it on my home server, with Docker</b></summary>

```
git clone https://github.com/benginN/OpenFinanceTerminal.git
cd OpenFinanceTerminal
docker compose up -d
docker compose logs
```

Open `http://your-server:8787` with the server's IP address and enter the access key shown in the log. Names, HTTPS, updates and backups: [Docker guide](docs/docker.md).
</details>

## Turning on stock prices

A new copy starts with official and open sources only: SEC filings, central banks, statistics offices, crypto, news headlines. **US and world stock prices are off**, because the sites they come from (Yahoo Finance, CNBC) restrict automated access in their terms.

To turn them on, tick **“US and world stock prices”** on the first screen, or later type `SETTINGS data sources` and tick it there. Your computer then connects to those sites directly. Read their terms first; following them is your responsibility.

| | With prices on | With prices off |
| --- | --- | --- |
| US stocks | About 6,000: price, chart, ratios, screener | Financial statements and filings from the SEC |
| Other exchanges | About 33,000 stocks on 49 more exchanges | Company names |
| Türkiye | End-of-day prices, indices and filings come from the exchange and KAP either way | The same. Financial statements need İş Yatırım, a separate switch in the same list |
| Macro, currencies, crypto | Yes | Mostly |

**SEC filings** are free, but the SEC asks every program for a contact address and may refuse those without one. Type your email in the optional box on the first screen, or later under `SETTINGS`. It stays on your computer and is sent only to sec.gov.

Prices are **end of day or delayed**, not real time. The first download takes time: minutes for the main screens, days for every exchange in the world. You can use the program meanwhile.

## Use

Just start typing; the command line is always listening.

| Type | Opens |
| --- | --- |
| `AAPL` | Company summary |
| `AAPL GP` | Price chart with indicators and drawing tools |
| `AAPL GIP` | Intraday chart; US stocks and funds include pre-market and after hours |
| `AAPL FA` | Financial statements |
| `AAPL RV` | The company next to its peers |
| `EQS` | Stock screener |
| `TOP` | Home: the market on one page |
| `IMAP` | Heat map |
| `ECO` | Economic calendar |
| `PORT` | Your portfolio; you enter trades in `TX` |
| `SETTINGS` | Data sources, country, language, colors |
| `STATUS` | What is working, what is not, and why |
| `HELP` | Guide, terms and shortcuts |

`Ctrl+Enter` (`⌘+Enter` on a Mac) opens a command next to the current screen. `?` explains the screen you are on. Most tables have a CSV button.

| | |
| --- | --- |
| ![Company summary](docs/goruntu/sirket.png) Company summary | ![Price chart](docs/goruntu/grafik.png) Price chart |
| ![Financial statements](docs/goruntu/mali-tablo.png) Financial statements | ![Stock screener](docs/goruntu/tarayici.png) Stock screener |
| ![Portfolio](docs/goruntu/portfoy.png) Portfolio | ![Three panels side by side](docs/goruntu/paneller.png) Several screens at once |

There are about 90 screens: stocks, indices, futures and options, bonds and yield curves, currencies, commodities, crypto, funds, macro data for 197 countries, backtests, alerts and notes. The **More** menu lists them all. Coverage is deepest for the US and Türkiye.

## Read this first

- **This is not investment advice.** The program calculates and displays. It makes no recommendations and is not a broker. Data may be wrong, incomplete or delayed. Your decisions and their outcomes are your own.
- **This is an independent project.** It is not affiliated with or endorsed by any company, exchange or website named here. Names and trademarks belong to their owners.

## Whose data is it?

This repository contains code only, no market data. Your own computer downloads data from each source and keeps it locally. The data belongs to its source, that source's rules apply, and the license of this code gives you no rights to it. Do not publish, sell or pass on what you download.

If you own a source and want its connection removed, open an issue and it will be removed promptly.

<details>
<summary>Every address the program can contact, with its terms</summary>

<!-- kaynaklar: config/kaynaklar.csv dosyasından yazılır; değişince python3 -m bt.core.kaynak -->

**On by default**

| Source | What for | Address | Terms |
| --- | --- | --- | --- |
| Borsa İstanbul | End-of-day bulletin, indices, futures and options, bonds, short selling, general meetings, IPOs | `www.borsaistanbul.com` | Allows use for your own information; forbids copying and distributing it. [↗](https://www.borsaistanbul.com/telif-hakki-ve-cekince-ihbari) |
| KAP | Filings, shareholders, management, company profiles | `www.kap.org.tr` | Access to filings is free; heavy users are referred to a paid service. [↗](https://kap.org.tr/tr/about/genel-bilgi) |
| CBRT EVDS | Türkiye macro series, official exchange rates, country interest rates | `evds3.tcmb.gov.tr` | Free to use and publish if the source is credited. [↗](https://evds3.tcmb.gov.tr/igmevdsms-dis/documents/showDocument?docId=18) |
| CBRT | Daily exchange rate bulletin, calendar of rate decisions | `www.tcmb.gov.tr` | Free to publish if the source is credited; commercial use needs written permission. [↗](https://www.tcmb.gov.tr/wps/wcm/connect/TR/TCMB+TR/Bottom+Menu/Diger/Kullanim+Sartlari) |
| National Data Release Calendar | Türkiye official statistics calendar | `www.resmiistatistik.gov.tr` | No terms page of its own was found; TurkStat allows its data to be reused if the source is credited. [↗](https://www.tuik.gov.tr/Kurumsal/Yasal_Uyari) |
| TEFAS | Price, size and holdings of Turkish funds | `www.tefas.gov.tr` | The terms page could not be read; a note by Takasbank forbids republishing the data. [↗](https://www.fonbul.com/FonBulPlus/EmeklilikFonlari/FonVeri/PortfoyDegerleriFiyatlari) |
| European Central Bank | Reference exchange rates since 1999, announcements | `www.ecb.europa.eu` `data-api.ecb.europa.eu` | Free if the source is credited; changes must be stated. [↗](https://www.ecb.europa.eu/services/using-our-site/disclaimer/html/index.en.html) |
| Fed | Announcements of the US central bank | `www.federalreserve.gov` | Public domain; may be copied and distributed without permission. [↗](https://www.federalreserve.gov/disclaimer.htm) |
| SEC | Filings, financial statements and holders of US companies | `data.sec.gov` `www.sec.gov` | Public domain; may be copied and distributed without permission. Accepts at most 10 requests per second. [↗](https://www.sec.gov/privacy) |
| CFTC | Futures positions (COT) | `publicreporting.cftc.gov` | US government data, free to use. [↗](https://www.cftc.gov/WebPolicy/index.htm) |
| World Bank | Country statistics | `api.worldbank.org` | CC BY 4.0 license: free if the source and the license are named. [↗](https://datacatalog.worldbank.org/public-licenses) |
| IMF | Country forecasts (WEO), monthly consumer price indices | `www.imf.org` `api.imf.org` | Free if the source is credited; bulk downloads need permission. [↗](https://www.imf.org/en/About/copyright-and-terms) |
| Binance | Crypto prices and history | `data-api.binance.vision` | CC BY-NC-SA 4.0 license: for non-commercial use. [↗](https://data.binance.vision/Binance_Vision-Terms_of_Use.pdf) |
| CoinGecko | Crypto market cap | `api.coingecko.com` | Recommends use without a key for open source projects; credit is required. [↗](https://www.coingecko.com/en/api_terms) |
| Wikipedia | Member lists of world indices | `wikipedia.org` | CC BY-SA 4.0 license: shared by naming the authors and under the same license. [↗](https://creativecommons.org/licenses/by-sa/4.0/) |
| FinanceDatabase | Names, sectors and descriptions of world companies and funds | `raw.githubusercontent.com` | MIT license: free to use. [↗](https://github.com/JerBouma/FinanceDatabase) |
| New York Fed | Overnight dollar rates, survey of market expectations | `markets.newyorkfed.org` `www.newyorkfed.org` | Free to use with attribution. [↗](https://www.newyorkfed.org/privacy/termsofuse) |
| US Treasury | Government bond curve | `home.treasury.gov` | US government data, free to use. [↗](https://home.treasury.gov/subfooter/site-policies-and-notices) |
| Bank of England | Overnight index swap curve | `www.bankofengland.co.uk` | Free to use with attribution. [↗](https://www.bankofengland.co.uk/legal) |
| BaFin | Insiders' trades in their own stock and major shareholders in Germany | `portal.mvp.bafin.de` | Free to use with attribution. [↗](https://www.bafin.de/EN/service/nutzungsbedingungen/nutzungsbedingungen_node_en.html) |
| Finansinspektionen | Funds betting against stocks in Sweden and insiders' trades in their own stock | `www.fi.se` `marknadssok.fi.se` | Free to use without permission; name the source and the date. [↗](https://fi.se/en/about-fi/about-fi.se/open-data/) |
| AMF | Funds betting against stocks in France | `www.data.gouv.fr` `static.data.gouv.fr` | Open license (Licence Ouverte 2.0): free to use if you name the source and the date. [↗](https://www.etalab.gouv.fr/licence-ouverte-open-licence/) |
| Finanstilsynet | Funds betting against stocks in Norway | `ssr.finanstilsynet.no` | The institution's own open data interface. [↗](https://ssr.finanstilsynet.no/Home/About) |
| Takasbank | Share borrow rates and shares on loan | `www.takasbank.com.tr` | Prohibits republishing the data. [↗](https://www.takasbank.com.tr/tr) |
| Capital Markets Board (CMB) | Companies that have applied for an IPO | `spk.gov.tr` | No terms page found; a public list from a government body. [↗](https://spk.gov.tr/) |
| AA Economy | News headlines | `www.aa.com.tr` | The terms were not read; only the headline, time and link are taken. |
| Bloomberg HT | News headlines | `www.bloomberght.com` | No terms page was found; only the headline, time and link are taken. |
| NTV Economy | News headlines | `www.ntv.com.tr` | Offers its RSS feed to readers; using the content needs written permission. [↗](https://www.ntv.com.tr/kurumsal/izinli-veri) |
| Habertürk Economy | News headlines | `www.haberturk.com` | Short quotes with a working link are allowed; collecting content in bulk is forbidden. [↗](https://www.haberturk.com/kullanim-kosullari) |
| Dünya newspaper | News headlines | `www.dunya.com` | No terms page was found; only the headline, time and link are taken. |
| Ekonomim | News headlines | `www.ekonomim.com` | Copying content without permission is forbidden; only the headline, time and link are taken. [↗](https://www.ekonomim.com/p/kullanim-kosullari) |
| Milliyet Economy | News headlines | `www.milliyet.com.tr` | Does not allow stories to be quoted; only the headline, time and link are taken. |
| TRT Haber Economy | News headlines | `www.trthaber.com` | No terms page was found; only the headline, time and link are taken. |
| BBC Business | News headlines | `feeds.bbci.co.uk` | Encourages the use of its feeds; asks for credit. [↗](https://www.bbc.co.uk/news/10628494) |
| New York Times | News headlines | `rss.nytimes.com` | Open to personal use in a news reader; asks for credit. [↗](https://www.nytimes.com/rss) |
| BEA | Releases of the US Bureau of Economic Analysis | `apps.bea.gov` | US government data, free to use. [↗](https://www.bea.gov/open-data) |
| Guardian Business | News headlines | `www.theguardian.com` | Open to personal, non-commercial use. [↗](https://www.theguardian.com/help/feeds) |

**Off by default**

| Source | What for | Address | Terms |
| --- | --- | --- | --- |
| Google News | News search by company and topic | `news.google.com` | The feed is only for a personal news reader; every other use is forbidden. [↗](https://news.google.com/robots.txt) |
| Investing.com | News headlines | `tr.investing.com` | Offers the feed to reader programs; forbids storing and reproducing the data. [↗](https://www.investing.com/webmaster-tools/rss) |
| Financial Times | News headlines | `www.ft.com` | The terms page could not be read. |
| Ziraat Bankası | Prices of Türkiye's Eurobonds | `www.ziraatbank.com.tr` | No explicit ban, but its robots.txt closes the path used here to programs. [↗](https://www.ziraatbank.com.tr/tr/bankamiz/gizlilik-ve-cerez-politikalari/gizlilik-politikasi) |
| ForexFactory | Weekly economic calendar: forecasts and actual figures | `nfs.faireconomy.media` | The terms page could not be read; a search summary mentions that permission is needed. [↗](https://www.forexfactory.com/notices) |
| Nasdaq directory | US symbol list | `www.nasdaqtrader.com` | Allows a single copy for personal, non-commercial use only. [↗](https://www.nasdaqtrader.com/Trader.aspx?id=CopyDisclaimMain) |
| Twelve Data | Ticker lists of smaller exchanges | `api.twelvedata.com` | Allows internal use only; use without a key is not in its documentation. [↗](https://twelvedata.com/terms) |
| FINRA | Shares sold short in US stocks, every two weeks | `cdn.finra.org` | Allows non-commercial use only and prohibits building a database. [↗](https://www.finra.org/terms-of-use) |
| FRED | US and world macro series | `fred.stlouisfed.org` | Forbids collecting data from its site by software and storing it. [↗](https://fred.stlouisfed.org/legal/terms/) |

**Forbidden by their terms; off by default and kept in files of their own, so a package can leave them out**

| Source | What for | Address | Terms |
| --- | --- | --- | --- |
| İş Yatırım | Delayed prices, financial statements, corporate actions, foreign ownership and analyst estimates for BIST | `www.isyatirim.com.tr` | Forbids access by robots and similar tools. [↗](https://www.isyatirim.com.tr/SiteAssets/pdf/Terms_Of_Use.pdf) |
| Yahoo Finance | Closing prices, dividends and financials of world stocks | `query1.finance.yahoo.com` `query2.finance.yahoo.com` | Forbids collecting data by automated means without permission, and helping others do so. [↗](https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html) |
| CNBC | World indices, exchange rates, commodities, interest rates, prices of foreign stocks | `quote.cnbc.com` `ts-api.cnbc.com` | Forbids collecting data by automated means and putting its content into another program. [↗](https://www.versantmedia.com/terms) |

<!-- /kaynaklar -->

If Python is missing and you accept the download, the launcher contacts `github.com`.

These summaries are not legal opinions; the site's own text is what counts.
</details>

## Privacy

- Portfolio, trades, notes and alerts stay in `data/user.db` and are never sent anywhere.
- A site you fetch data from sees your IP address and the symbol you asked for. It never sees quantities or costs.
- Only your own computer can open the terminal. Opening it to your home network is a separate choice and needs a key.

## Where your data lives

| Place | What is in it | If it is lost |
| --- | --- | --- |
| `data/market.db` | Market data; grows to several hundred MB | Downloads again by itself |
| `data/user.db` | Portfolio, trades, alerts, notes, settings | Comes back only from a backup |
| `data/yedek/` | Automatic daily backups of `user.db` | – |

If the folder is synced by iCloud, Google Drive or OneDrive (the Desktop often is), `data/` is synced too. Move the folder elsewhere if you don't want that, and don't run one synced folder on two computers at once.

**Updating:** download the new version and copy your old `data` folder into it, or run `git pull`.

## FAQ

**How does the terminal store my data?**
Only on your own computer, in the `data` folder: one file for your portfolio, trades, notes and settings, another for downloaded market data. There is no server behind the program, so nobody else, including its author, can see your data. In the online demo you can't save a portfolio; only display settings are remembered, in your own browser.

**Why are the companies in the demo invented? Couldn't you download real data once and show that?**
Not the stock prices. The problem is publishing them, not how often they are refreshed: most price sources don't allow their data to be republished, so even one old copy would break their terms. Some official data, such as SEC filings, may be republished, but real companies next to invented prices would be misleading. The installed program downloads real data straight to your computer.

**Is it really free?**
Yes. No subscription, account, ads or paid version, and the source code is open. If you like it, you can [buy me a coffee](https://ko-fi.com/bengin).

**Do I need to know programming?**
No. Download, unzip, double-click: [Start in three steps](#start-in-three-steps).

**Why are the stock screens empty?**
Stock prices are off in a new copy. [Turning on stock prices](#turning-on-stock-prices) explains why and how to turn them on. The first download then takes a few minutes.

**Are the prices real time?**
No, they are end of day or delayed. Don't use them for fast trading.

**Can I buy and sell with it?**
No. It has no broker connection. You can record your own trades to follow your portfolio.

**Does it use AI? Are the “What if” results predictions?**
No AI service is called, and no language model produces the numbers. “What if” measures how assets moved with rates, the dollar, oil, gold and stocks since 2012 and shows a likely range. Past relationships can change, so it is not a forecast. If you want, you can connect your own AI program on the `API` screen; it can't see your portfolio unless you allow it.

**Can I use it on my phone?**
The demo works in a phone browser. The program itself needs a computer; start it with `--lan` and devices on your home network can open it with a key.

**Can I host it on my own server?**
Yes, with Docker: see the [Docker guide](docs/docker.md). It always asks for an access key. One copy is for one person, because everyone with the key shares the same portfolio. Don't open it to the public: most price sources allow personal use only.

**Will updating delete my portfolio?**
Not if you keep the `data` folder: see [Where your data lives](#where-your-data-lives).

**Can I use the code in my own project?**
Yes, under the [AGPL-3.0](#license). The license covers the code, not the data you download with it.

## If something looks wrong

1. Type `STATUS`. Anything not green comes with a reason and what to do.
2. Empty stock screens usually mean prices are off: see [Turning on stock prices](#turning-on-stock-prices).
3. Run `python3 -m bt --denetle` to check every screen. The detailed log is `data/log/terminal.log`.
4. Still stuck? [Open an issue](https://github.com/benginN/OpenFinanceTerminal/issues).

<details>
<summary>Command-line options</summary>

```
python3 -m bt [--port 8787] [--no-browser] [--offline] [--no-jobs] [--lan] [--verbose]
```

| Option | What it does |
| --- | --- |
| `--port` | Port number, 8787 by default; if taken, the next nine are tried |
| `--no-browser` | Does not open the browser |
| `--offline` | Never goes online; works with the data on hand |
| `--no-jobs` | Collects nothing in the background |
| `--lan` | Lets devices on the same network connect, with a key |
| `--verbose` | Writes the log to the window too |
| `--denetle` | Checks every screen with the data you have |
| `--paketle` | Packs the program and its data into one file for your other computer. Do not share it: it contains your records. `--kisisel-yok` leaves personal records out |
| `--paketle --verisiz` | The program only, no data. `--acik` also leaves out notes and restricted connectors |

`BT_DATA_DIR` keeps the data in another folder; `BT_PYTHON` picks a Python.
</details>

## Contribute

Issues, translations and new sources are welcome: [CONTRIBUTING.md](CONTRIBUTING.md) · [translate it into your language](docs/translating.md) · [SECURITY.md](SECURITY.md). Source comments and [architecture notes](docs/mimari.md) are in Turkish.

```
python3 -m tests.hepsi     # no network, your real data is not touched
```

Most of the code was written with an AI assistant (Claude), directed and checked by a person. If you find a wrong number, please report it.

If the program is useful to you, you can [buy me a coffee](https://ko-fi.com/bengin). Every feature is free for everyone.

## License

[GNU Affero General Public License v3.0](LICENSE). You can use, change and share the program; if you distribute a changed version or offer it over a network, you must share its source too. Bundled components and data credits are in [NOTICE](NOTICE).
