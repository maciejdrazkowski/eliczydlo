# Konwencje

- **Końce linii.** Repozytorium ma oba style (LF i CRLF), a `.gitattributes` ustawia `* -text`, więc git niczego nie konwertuje. Trzymaj konwencję pliku, nigdy nie normalizuj hurtowo. Czytaj i zapisuj binarnie (`rb`, `wb`) albo z `newline=""`. Pilnuje tego `src/tests/test_konce_linii.py`.
- **Pliki urzędowe.** Schematy XSD w `src/eliczydlo/core/schematy_xsd/` leżą w postaci wydanej przez organ. Nie edytuj ich i nie zmieniaj w nich końców linii.
- **Nowy plik statyczny** (CSS, JS, szablon) musi mieć wpis w `package-data` w `src/pyproject.toml`, inaczej strona zwróci 500 po instalacji z koła.
- **Migracje.** Numerowane pliki SQL w `core/migrations/`. Istniejącej migracji nie zmieniasz, dopisujesz nową.
- **Komentarze** tłumaczą, dlaczego kod jest taki. Nie odsyłają do planów, zgłoszeń ani osób.
- **Commity.** Wiadomość po polsku, w trybie rozkazującym albo opisowym, z powodem zmiany. Bez podpisów narzędzi i bez emoji.
