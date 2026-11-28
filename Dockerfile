FROM python:3.14-slim-trixie

# ip (VIP addresses), nft (DNAT rules), conntrack (drop stale connections on a move)
RUN apt-get update \
 && apt-get install -y --no-install-recommends iproute2 nftables conntrack \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir .

ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["frigate-camera-wanderer"]
