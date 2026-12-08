# Mitmachen

Fehlermeldungen, Korrekturen und neue Geräteprofile sind willkommen – auf Deutsch oder
Englisch. *(English is fine for issues and pull requests.)*

## Fehler melden

Über [Issues](https://github.com/Ulps459/modbridge/issues/new/choose). Bitte Version, Gerät,
Profil und die passenden Zeilen aus dem Protokoll angeben – **ohne Passwörter**.
Sicherheitslücken bitte nicht öffentlich, sondern über „Report a vulnerability“ im Reiter
*Security* melden.

## Geräteprofil beitragen

Am einfachsten: Registerliste des Herstellers in modbridge unter **Import** einlesen, die
Werte mit der Anzeige am Gerät vergleichen und das Profil aus der **Sicherung** (Übersicht)
als Issue oder Pull Request einreichen.

Regeln für Profile in `profiles/`:

- **Adressen nie raten.** Nur aus Herstellerunterlagen oder am Gerät geprüft. Unbekanntes
  bleibt als `TODO` stehen.
- Quelle im Kopf des Profils nennen (Dokument, Version) und dazuschreiben, was am Gerät
  geprüft wurde und was nicht.
- Schreibbar (`access: rw`) nur mit Grenzen (`min`/`max`) oder erlaubten Werten – und nur,
  wenn das Schreiben am Gerät geprüft wurde. Im Zweifel `ro`.
- Keine IP-Adressen, Seriennummern oder Zugangsdaten.
- Herstellerunterlagen nicht ins Repository kopieren, nur verlinken.

## Code

Python 3.12. Entwickelt und getestet wird **nur gegen den eingebauten Simulator**, nie gegen
echte Geräte.

```bash
pip install -e ".[dev]"
ruff format src tests
ruff check src tests
pytest
python tools/build_app.py     # addon/modbridge/app nach jeder Änderung neu erzeugen
```

- Code, Bezeichner und Kommentare englisch; Oberfläche, Meldungen und Profile deutsch.
- Oberfläche: reines JavaScript ohne Build-Schritt und ohne externe Quellen; Text nur über
  `textContent`.
- Die Version steht an drei Stellen und muss gleich sein: `addon/modbridge/config.yaml`,
  `pyproject.toml`, `src/modbridge/__init__.py`. Änderungen in
  `addon/modbridge/CHANGELOG.md` eintragen.
- Home Assistant lädt fertige Images. Eine neue Versionsnummer braucht deshalb den Tag
  `v<Version>` auf demselben Commit; der Workflow „Images“ baut daraus die Images
  (Ablauf im README unter „Neue Version veröffentlichen“). Zum Testen auf dem eigenen
  Home Assistant: `python tools/build_app.py --local` und `dist/local/modbridge` als
  lokale App kopieren.
- Kleine, einzelne Änderungen sind leichter zu prüfen als große.

Mit einem Beitrag stimmst du zu, dass er unter der [MIT-Lizenz](LICENSE) des Projekts steht.
