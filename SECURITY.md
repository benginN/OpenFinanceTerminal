# Security

## Reporting a vulnerability

Please do not open a public issue. Use **Report a vulnerability** in the repository's **Security** tab. Say how to reproduce it, and in which version and operating system you saw it; do not include your own portfolio or keys. Only the latest version is fixed. English and Turkish are both fine.

## What the program trusts and what it protects

- **Local server.** It listens on `127.0.0.1` only. The `Host` header is checked; requests that change something also need `Origin` and a header of their own. Another website you have open cannot read from the terminal or change anything in it.
- **Home network.** Off by default. Once it is on, every device enters the access key once; after repeated wrong attempts it has to wait. The connection is plain HTTP: do not turn it on in a network you do not trust.
- **Server mode** (`BT_SERVER=1`, always on in Docker). Every request needs the access key, including those from the same computer, because a reverse proxy makes every visitor look local. Host names other than IP addresses are refused unless listed in `BT_HOST`. If you put a reverse proxy in front of the program without Docker, set `BT_SERVER=1` yourself.
- **The page.** It cannot load scripts, fonts or images from outside (Content-Security-Policy).
- **Outgoing requests.** All of them go through one module (`bt/core/http.py`), which always verifies certificates. Until you choose the data sources on the first screen, none are sent; a source you switch off is never contacted. No portfolio information goes into a request; details are in the [README](README.md#privacy).
- **Data from sources** is not trusted: its shape is checked, and it is written to the page as text.
- **Data on disk is not encrypted.** `data/user.db` holds your portfolio, your notes, the network key and any keys you entered, in plain form. Anyone with access to your computer account can read them. The same is true for backups and for a full copy made with `--paketle`.
- **The launcher** downloads Python from a fixed address only if Python is missing and you agree, and checks the file's SHA-256.

Vulnerabilities in the websites that provide data are outside the scope of this project.
