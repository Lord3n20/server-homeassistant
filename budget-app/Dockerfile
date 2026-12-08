# Plain Python standard library, nothing to install.
FROM python:3.13-alpine

# Quelltext: fester Commit aus https://github.com/Lord3n20/budget
ARG BUDGET_COMMIT=b6574d4f0a865d8f65b9934d9b8260a37f34974e
RUN set -e; mkdir -p /app /tmp/budget; \
    wget -q -O /tmp/budget.tar.gz "https://codeload.github.com/Lord3n20/budget/tar.gz/${BUDGET_COMMIT}"; \
    tar -xzf /tmp/budget.tar.gz -C /tmp/budget --strip-components=1; \
    cd /tmp/budget; \
    cp budget.py buch.py ausgaben.py bank.py csvdaten.py depot.py ki_anbieter.py korrektur.py lokal_ki.py panel.html /app/; \
    rm -rf /tmp/budget /tmp/budget.tar.gz
# Lokale KI: App „KI (colibri)“ aus demselben Repository (Hostname im App-Netz).
ENV BUDGET_KI_URL=http://91c9b2fc-colibri:8100 \
    BUDGET_SUCHE_URL=http://91c9b2fc-searxng:8080

EXPOSE 8099
CMD ["python3", "-u", "/app/budget.py"]
