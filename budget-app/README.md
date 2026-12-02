# Budget

Haushaltsbuch im GnuCash-Format als App für Home Assistant. Hier liegt nur die Verpackung; Quelltext, Anleitung und
Desktop-Programm sind in [Lord3n20/budget](https://github.com/Lord3n20/budget).

- `Dockerfile` lädt einen festen Commit von dort (`BUDGET_COMMIT`). Update: Commit dort und `version` in
  `config.yaml` ändern.
- `ha-beispiel.yaml`: `rest_command` und Skripte für Home Assistant, damit Claude Ausgaben eintragen kann.
