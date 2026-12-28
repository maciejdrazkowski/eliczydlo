# eLiczydło: zasady pracy nad kodem

eLiczydło to program księgowy dla jednoosobowej działalności gospodarczej (KPiR, PIT liniowy i skala, VAT, JPK_V7M, KSeF, ZUS DRA) oraz dla spółki z o.o. (księgi handlowe, CIT). Opis dla użytkownika: `README.md`. Ten plik zbiera zasady dla każdego, kto zmienia program. Nową zasadę dopisujesz tutaj, razem z powodem. Plik ma najwyżej 200 linii.

Humanizer stosujesz na prozie zapisywanej dla człowieka albo innej sesji, w tym przy `memory_write`. Przed zadaniem wołasz `memory_recall`.

## Reguły twarde

1. **Żadne dane prawdziwe nie wchodzą do repozytorium.** Dotyczy to skanów, PDF, obrazów, dokumentów biurowych, baz, certyfikatów, tokenów, haseł, a także NIP, REGON, PESEL, numerów rachunków, numerów KSeF, adresów i nazwisk prawdziwych osób i firm. Dane testowe są fikcyjne, a NIP, REGON, PESEL i IBAN mają poprawną sumę kontrolną tam, gdzie program ją sprawdza. `.gitignore` jest umową bezpieczeństwa, każdy nowy wyjątek ma komentarz z uzasadnieniem.
2. **Nie eksperymentuj na prawdziwej bazie.** Przed operacją na danych zrób zrzut (`backup zrzut`) i pracuj na kopii albo na bazie w katalogu tymczasowym. Skutki w urzędzie, w ZUS i w KSeF są nieodwracalne.
3. **Status na ekranie i w konsoli jest deklaracją, nie dowodem.** Dowodem jest wiersz w bazie, bajt w katalogu eksportu, wpis w `dziennik_zdarzen`, linia w logu albo wynik walidacji XSD.
4. **Okno i strona nie liczą niczego same.** Każdy przycisk i każdy POST woła tę samą funkcję co polecenie CLI (`klienci/polecenia.py` albo `uslugi.kolejka.zlec`). Rozjazd okno, strona, CLI to defekt klienta. `web/` i `worker/` nie importują `sqlite3` ani `decimal`, szablony nie mają arytmetyki. Pilnują tego reguły w `src/tests/test_architektura.py`.
5. **Program nie zgaduje.** Brak stawek na rok albo brak wymaganego pola to zatrzymanie z komunikatem, nigdy wartość domyślna. Wypełniacz w polu, które trafia do urzędu, jest błędem.
6. **Dwa tory ksiąg, jeden predykat.** JDG prowadzi KPiR, spółka księgi handlowe. Nowe rozgałęzienie według formy prawnej to nowy wpis na listach reguł w `test_architektura.py`, nie `if` w kliencie.
7. **Produkcja jest osobnym środowiskiem.** KSeF w środowisku `prod` przyjmuje faktury nieodwołalnie. Zmiana na serwerze (wdrożenie, konfiguracja, pliki danych) wymaga osobnej zgody właściciela serwera, zgoda na poprzednią zmianę nie przechodzi na następną.
8. **Walidacja przed krokiem nieodwracalnym.** Wszystko, co może odmówić (kody GTU, sekcja `[faktura]` w configu, ograniczenie z art. 9a ustawy o PIT), sprawdza się przed rezerwacją numeru i wysyłką do KSeF. Kod biegnący po kroku KSeF zwraca odmowę wynikiem, nie wyjątkiem.
9. **Program jest dla jak największej liczby firm, nie dla jednej.** Funkcja, wartość domyślna, kolejność prac i przykład nie mogą zakładać formy prawnej, opodatkowania, statusu VAT ani branży konkretnego użytkownika. To, co zależy od firmy, wynika z jej konfiguracji i danych. Zmiana mówi wprost, których form dotyczy (JDG na KPiR, ryczałt, spółka cywilna, spółka z o.o., czynny i zwolniony z VAT) i co widzą pozostałe. Powód: rozwiązanie dopasowane do jednej firmy jest dla innych błędne albo bezużyteczne.
10. **Podpowiedź podatkowa jest pomocą, nie poradą.** Każdy ekran, wydruk i wynik CLI, który pokazuje warianty postępowania, ma stałe zastrzeżenie z jednego wspólnego szablonu: to nie jest porada podatkowa, prawna ani inwestycyjna, stan prawny jest na podaną datę, decyzję podejmuje użytkownik. Powód: program zna tylko dane z księgi, a nie całą sytuację.

## Układ repozytorium

- `src/eliczydlo/`: pakiet programu. Warstwy: `core` (baza, migracje, konfiguracja, sekrety), `uslugi` (logika wywoływana przez wszystkie klienty), `klienci` (adaptery okna i strony), `gui` (PySide6), `web` (FastAPI, HTMX), `worker` (kolejka zadań sieciowych), `proxy` (proxy wyjścia z listą domen), moduły domenowe (`kpir`, `ksiegi`, `podatki`, `jpk`, `ksef`, `faktury`, `bank`, `zus`, `edeklaracje` i inne).
- `src/tests/`: testy. `golden/` i `golden_pole/` to wzorce porównywane bajt w bajt; ich dane są fikcyjne.
- `src/scripts/`: narzędzia deweloperskie (bramka, zrzuty okna i strony, sprawdzenie manifestu).
- `docs/zrzuty/`: zrzuty do `README.md`, `docs/ZRZUTY.md` i strony, wyłącznie z `src/scripts/zrzuty_gui.py`, `zrzuty_gui_spolka.py` (wybrane kadry z przedrostkiem `okno-`) i `zrzuty_strony.py` (`strona-`), na fikcyjnych firmach zakładanych przez te skrypty w katalogu tymczasowym.
- `strona/`: strona eliczydlo.pl, jedna statyczna karta (`index.html`, `styl.css`, `strona.js`, `CNAME`) bez frameworków, kroku budowania, zasobów z innych serwerów, analityki, ciasteczek, formularzy i adresów e-mail. Nie uruchamia programu, tylko go opisuje, zgodnie z `README.md` i dokumentami w `docs/`: gdy program się zmienia, najpierw zmienia się `docs/FUNKCJE.md`. Własnych zrzutów nie ma: odwołuje się do `zrzuty/…`, a workflow `strona.yml` dokłada tam `docs/zrzuty/` przy publikacji. Zrzut ponad 300 KB zmniejsz przed dodaniem. Każdy element HTML jest jawnie zamknięty, każdy obraz ma `alt` i podpis. Przed commitem uruchom `python3 .github/sprawdz_strone.py`; nowa reguła sprawdzenia trafia do tego skryptu. Publikuje wyłącznie workflow po pushu na `main`.
- `deploy/`: ogólne pliki wdrożenia na serwer Linux (jednostki systemd, fragment Caddy, skrypty instalacji, wzór configu). Domeny, hosty i ścieżki w nich są przykładowe.
- `src/packaging/windows/`: instalator Windows (PyInstaller, Inno Setup). Instrukcja dla użytkownika: `docs/INSTALACJA-WINDOWS.md`.
- `src/packaging/linux/`: instalator Linux (skrypty bash dla bieżącego użytkownika, bez roota, z venv per commit); instrukcja `docs/INSTALACJA-LINUX.md`, sprawdza go `.github/workflows/instalator-linux.yml`.
- `docs/INSTALACJA-SERWERA.md`: instalacja serwisu na własnym serwerze. Bloki `bash` muszą występować dosłownie i w tej samej kolejności w `.github/workflows/serwer.yml` (pilnuje `src/tests/test_deploy.py`), więc zmiana instrukcji to zmiana testu instalacji i odwrotnie.
- `config.toml`: przykładowa konfiguracja z danymi fikcyjnymi. Wczytuje ją `core.config`.
- `.github/workflows/`: `tests.yml` (testy), `wybrane.yml` (wskazane testy w równoległych częściach, w trakcie pracy; przed scaleniem i tak obowiązuje pełny `tests.yml`), `mutacje.yml` (mutacja testów na gałęziach `mut-*`, instrukcja w `docs/MUTACJE.md`), `strona.yml` (sprawdzenie i publikacja strony), `instalator-windows.yml` (budowa i test instalatora na czystym Windows, wydanie przy tagu `v*`), `serwer.yml` (instalacja serwera na czystym Ubuntu), `zrzuty.yml` (zrzuty czterema skryptami z `src/scripts/` na Ubuntu, artefakt `zrzuty`, start ręczny albo przy pushu na `zrzuty-*`, bez commitu). `aktualizacja.yml` (aktualizacja bazy: zasiew starą wersją, migracja nową, porównanie kwot i kolumn; kontrola negatywna psuje kwotę na kopii; push na `aktual-*`).

## Testy i kontrola jakości

- Jak uruchomić program i testy, opisuje `CONTRIBUTING.md`.
- Testów ani `mypy` nie uruchamiasz na współdzielonym serwerze: zmianę sprawdza GitHub Actions: `gh workflow run tests.yml --ref <gałąź>`. Stan biegu czyta się wyłącznie przez `gh run view <id> --json status,conclusion` co 3 minuty. Mutację sprawdza osobna gałąź `mut-*` z jedną zmianą przez `mutacje.yml` (`docs/MUTACJE.md`). Twarda reguła: mutację wycina się tylko z gałęzi, która zawiera `.github/workflows/mutacje.yml` (po rebase na `main` ze scaloną tą zmianą). Gałąź bez tego pliku nie dostaje biegu, więc brak wyniku nie jest sukcesem. Pełny zestaw biegnie też przy pushu na `main`.
- Pełny bieg jest jednowątkowy celowo: testy okna (pytest-qt) przy równoległości przekraczają limity oczekiwania na sygnały. Padnięty test okna powtórz szeregowo, zanim uznasz go za regres.
- Domyślne `addopts` pomija znaczniki `ksef_test`, `rclone_test`, `siec_test` (testy uderzające w prawdziwe usługi, patrz `src/tests/POMINIETE.md`). Bez PySide6 pliki testów okna pomijają się same.
- Test, który ma udowodnić regułę, sprawdza obserwowalny skutek (wiersz, plik, odmowa), a nie istnienie funkcji. Liczby oczekiwane w testach liczysz ręcznie albo niezależnie od testowanej funkcji.
- Typy: CI biegnie `mypy` po całym pakiecie (`[tool.mypy]` w `src/pyproject.toml`, job `mypy`), a lokalnie wystarczą zmienione moduły. `core.*` i `uslugi.*` są pod `strict`, reszta pilnuje wzrostu długu.
- Zmiana kodu przechodzi, gdy testy i golden z pola są zielone. Nie wyłączaj testów i ostrzeżeń, żeby przeszły.

## Konwencje

- **Końce linii.** Repozytorium ma oba style (LF i CRLF), a `.gitattributes` ustawia `* -text`, więc git niczego nie konwertuje. Trzymaj konwencję pliku, nigdy nie normalizuj hurtowo. Czytaj i zapisuj binarnie (`rb`, `wb`) albo z `newline=""`. Pilnuje tego `src/tests/test_konce_linii.py`.
- **Pliki urzędowe.** Schematy XSD w `src/eliczydlo/core/schematy_xsd/` leżą w postaci wydanej przez organ. Nie edytuj ich i nie zmieniaj w nich końców linii.
- **Nowy plik statyczny** (CSS, JS, szablon) musi mieć wpis w `package-data` w `src/pyproject.toml`, inaczej strona zwróci 500 po instalacji z koła.
- **Migracje.** Numerowane pliki SQL w `core/migrations/`. Istniejącej migracji nie zmieniasz, dopisujesz nową.
- **Komentarze** tłumaczą, dlaczego kod jest taki. Nie odsyłają do planów, zgłoszeń ani osób.
- **Commity.** Wiadomość po polsku, w trybie rozkazującym albo opisowym, z powodem zmiany. Bez podpisów narzędzi i bez emoji.

## Dokumentacja

- Opis dla ludzi: `README.md`, najwyżej 800 słów, bo to pierwsza strona projektu. Nowa funkcja, polecenie albo ograniczenie trafia do `docs/FUNKCJE.md`, uruchomienie i konfiguracja do `docs/URUCHOMIENIE.md`. Opisy modułów: `README.md` w katalogach `src/eliczydlo/*/`.
- Obserwacja z kodu bije zapis w dokumencie. Gdy dokument jest starszy od kodu, popraw dokument (pytaj `--help` i czytaj źródło).
- Pełne rozbicie poleceń: `python -m eliczydlo --help` i `python -m eliczydlo <grupa> --help`.
