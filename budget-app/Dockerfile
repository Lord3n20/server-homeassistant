FROM python:3.13-alpine
# Nur für den Bankabruf über Enable Banking (JWT RS256); sonst reicht die Standardbibliothek.
RUN pip install --no-cache-dir cryptography==50.0.2

# Quelltext: fester Commit aus https://github.com/Lord3n20/budget
ARG BUDGET_COMMIT=95e61749db168d4ef543772b918daf4d47e8380d
RUN set -e; mkdir -p /app /tmp/budget; \
    wget -q -O /tmp/budget.tar.gz "https://codeload.github.com/Lord3n20/budget/tar.gz/${BUDGET_COMMIT}"; \
    tar -xzf /tmp/budget.tar.gz -C /tmp/budget --strip-components=1; \
    cd /tmp/budget; \
    cp budget.py buch.py ausgaben.py bank.py csvdaten.py depot.py ki_anbieter.py korrektur.py lokal_ki.py enablebanking.py panel.html /app/; \
    rm -rf /tmp/budget /tmp/budget.tar.gz
# Lokale KI: App „KI (colibri)“ aus demselben Repository (Hostname im App-Netz).
ENV BUDGET_KI_URL=http://91c9b2fc-colibri:8100 \
    BUDGET_LOKAL_LLM=http://192.168.178.50:8080/v1 \
    BUDGET_SUCHE_URL=http://91c9b2fc-searxng:8080

EXPOSE 8099
CMD ["python3", "-u", "/app/budget.py"]
