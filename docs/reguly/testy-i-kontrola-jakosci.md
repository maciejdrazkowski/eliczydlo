# Testy i kontrola jakości

- Jak uruchomić program i testy, opisuje `CONTRIBUTING.md`.
- Testów ani `mypy` nie uruchamiasz na współdzielonym serwerze. Zmianę sprawdza GitHub Actions: `gh workflow run tests.yml --ref <gałąź>`. Stan biegu czyta się wyłącznie przez `gh run view <id> --json status,conclusion` co 3 minuty. Mutację sprawdza osobna gałąź `mut-*` z jedną zmianą przez `mutacje.yml` (`docs/MUTACJE.md`). Twarda reguła: mutację wycina się tylko z gałęzi, która zawiera `.github/workflows/mutacje.yml`, po rebase na `main` ze scaloną tą zmianą. Gałąź bez tego pliku nie dostaje biegu, więc brak wyniku nie jest sukcesem. Pełny zestaw biegnie też przy pushu na `main`.
- Pełny bieg jest jednowątkowy celowo: testy okna (pytest-qt) przy równoległości przekraczają limity oczekiwania na sygnały. Padnięty test okna powtórz szeregowo, zanim uznasz go za regres.
- Domyślne `addopts` pomija znaczniki `ksef_test`, `rclone_test`, `siec_test` (testy uderzające w prawdziwe usługi, patrz `src/tests/POMINIETE.md`). Bez PySide6 pliki testów okna pomijają się same.
- Test, który ma udowodnić regułę, sprawdza obserwowalny skutek (wiersz, plik, odmowa), a nie istnienie funkcji. Liczby oczekiwane w testach liczysz ręcznie albo niezależnie od testowanej funkcji.
- Typy: CI biegnie `mypy` po całym pakiecie (`[tool.mypy]` w `src/pyproject.toml`, job `mypy`), a lokalnie wystarczą zmienione moduły. `core.*` i `uslugi.*` są pod `strict`, reszta pilnuje wzrostu długu.
- Zmiana kodu przechodzi, gdy testy i golden z pola są zielone. Nie wyłączaj testów i ostrzeżeń, żeby przeszły.
