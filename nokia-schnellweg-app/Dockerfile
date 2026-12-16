FROM debian:trixie-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-cryptography tzdata \
    && rm -rf /var/lib/apt/lists/*

ENV TZ=Europe/Berlin
COPY bridge.py /

EXPOSE 8080
CMD ["python3", "-u", "/bridge.py"]
