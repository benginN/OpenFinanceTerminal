# OpenFinanceTerminal in a container. How to use it: docs/docker.md
# Only the program is copied; your data lives in the /data volume.
FROM python:3.13-slim
WORKDIR /app
COPY LICENSE NOTICE README.md README.tr.md ./
COPY config config
COPY istemci istemci
COPY web web
COPY bt bt
RUN python -m compileall -q bt && mkdir /data && chown 1000:1000 /data
# BT_SERVER=1: everyone has to enter the access key, including requests that come through a reverse proxy
ENV PYTHONUNBUFFERED=1 BT_SERVER=1 BT_DATA_DIR=/data
USER 1000:1000
VOLUME /data
EXPOSE 8787
HEALTHCHECK --interval=60s --timeout=5s --start-period=60s --start-interval=2s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8787/', timeout=4)"]
CMD ["python", "-m", "bt", "--port", "8787", "--no-browser"]
