# Run it with Docker

For a home server, a NAS or a VPS. On your own computer you don't need Docker: the [three steps in the README](../README.md#start-in-three-steps) are simpler.

## Start

```
git clone https://github.com/benginN/OpenFinanceTerminal.git
cd OpenFinanceTerminal
docker compose up -d
docker compose logs
```

The log shows an 8-character **access key**. Open `http://your-server:8787` with the server's IP address and enter the key once per browser. The key stays the same after restarts; you can make a new one under `SETTINGS`.

The image is built on your machine from the official Python image, in about a minute, and works on 64-bit Intel/AMD and ARM (such as a Raspberry Pi 4 or 5).

## Open it with a name

IP addresses always work. Names are refused until you list them, which protects you from DNS rebinding. In `compose.yaml`:

```yaml
    environment:
      BT_HOST: "finance.example.com, nas"
```

## Behind a reverse proxy

The connection is plain HTTP, so use a proxy with HTTPS if you open it outside your home network. Add the name to `BT_HOST`, and if the proxy runs on the same machine, change the port line to `"127.0.0.1:8787:8787"` so nobody can go around it.

Caddy:

```
finance.example.com {
    reverse_proxy 127.0.0.1:8787
}
```

nginx has to pass the name on:

```
location / {
    proxy_pass http://127.0.0.1:8787;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 1h;
}
```

## Good to know

- **One person per copy.** Everyone who has the key sees and changes the same portfolio, notes and settings. For two people, run two copies with separate volumes and ports.
- **Don't offer it to the public.** Most price sources allow personal use only; see [Whose data is it?](../README.md#whose-data-is-it).
- **Your data** is in the `data` volume: `market.db` downloads again by itself, `user.db` holds your portfolio and settings. Daily backups of `user.db` are in the same volume, so copy them elsewhere too: `docker cp openfinanceterminal:/data/yedek ./backup`
- **Use a local disk** for the volume. SQLite is not reliable on network shares (NFS, SMB).
- **Using a folder instead of a volume:** replace `data:/data` with `./data:/data`. The program runs as user 1000, so that user must be able to write to the folder: `sudo chown 1000:1000 data`

## Update

```
git pull
docker compose build --pull
docker compose up -d
```

Your data stays in the volume. `docker compose down` keeps it as well; `docker compose down -v` **deletes it**.

## Without compose

```
docker build -t openfinanceterminal https://github.com/benginN/OpenFinanceTerminal.git
docker run -d --name openfinanceterminal -p 8787:8787 -v openfinanceterminal:/data --restart unless-stopped openfinanceterminal
docker logs openfinanceterminal
```

## Without Docker, behind a proxy

The program normally trusts requests from its own computer and asks them for no key. A reverse proxy on that computer makes every visitor look local. Always start it with `BT_SERVER=1` in that case; the key is then required from everyone.
