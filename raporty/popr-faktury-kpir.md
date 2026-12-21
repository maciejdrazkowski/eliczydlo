# Poprawka: faktury sprzedaży a KPiR (F09)

Gałąź `popr-faktury-kpir`, baza `origin/main` (4c89a3c3). Commit z kodem: `e8b895c6`.
Bieg CI: `wybrane.yml`, id `50916973993`, na `e8b895c6`, z mypy. Wynik nieznany w chwili oddania; czeka na odczyt przez `gh run view 50916973993 --log-failed`.

## STAN

Kod i testy napisane i wypchnięte. Lokalnie tylko `py_compile` (wszystkie zmienione pliki Python przechodzą). Testów nie uruchamiano lokalnie, zgodnie z zasadą CI-only. Wynik testów w CI nie jest jeszcze znany.

## WERDYKT

Zgłoszenia F09 (C023#1, C201#1 do C201#5) są zaadresowane w kodzie. Dowód: testy w CI, po odczycie wyniku.

## PLIK

- `src/eliczydlo/uslugi/faktury.py`: zapytanie braków (C023#1, C201#2), faktura do paragonu poza KPiR (C201#3), bramka KPiR przed numerem w `wystaw_i_zaksieguj` (C201#1), odmowa po wysyłce jako wynik `odmowa_kpir` zamiast wyjątku, dokończenie z VAT niezależnie od KPiR (C201#5), `zaksieguj_wykonanie_zaliczki` i `zaliczki_nierozliczone` (C201#4).
- `src/eliczydlo/klienci/polecenia.py`: `wznow` czyta `odmowa_kpir`.
- `src/eliczydlo/__main__.py`: wypis `odmowa_kpir` w `faktury wystaw`, `koryguj`, `wystaw-z-planu`, `dokoncz-ksiegowanie` (kod wyjścia 1 przy odmowie), komenda `faktury wykonanie-zaliczki --zaliczka ID --data RRRR-MM-DD`, sekcja zaliczek w `faktury niezaksiegowane`.
- `src/eliczydlo/web/trasy/faktury_sprzedaz.py`, `src/eliczydlo/web/podsumowania_zadan.py`: odmowa w odpowiedzi strony.
- `src/eliczydlo/gui/kreator_faktury.py`, `src/eliczydlo/gui/screens/faktury_sprzedaz.py`: ostrzeżenie w oknie.
- `src/tests/test_uslugi_faktury_kpir_odmowy.py` (nowy): odmowa przed numerem z zerową liczbą wywołań KSeF i bez zużycia numeru (3 przypadki), korekta zaliczki typ 1 i 2, FP i jej korekta, odmowa po wysyłce, komenda z `--faktura-id` domyka sprawę, wykonanie zaliczki z dwukrotnym wywołaniem.
- `src/tests/test_integracja_faktury_kpir.py`: usunięto trzy testy utrwalające stare zachowanie (wysyłka przed odmową, wyjątek w zamkniętym miesiącu) i import `uslugi_kpir`.
- `src/tests/test_architektura.py`: nowe funkcje publiczne `uslugi.faktury` wpisane na listy reguły 8 (`zaksieguj_wykonanie_zaliczki` pod bramę, `zaliczki_nierozliczone` bez bramy, z powodem).
- `src/eliczydlo/faktury/README.md`, `CHANGELOG.md`.

## DECYZJE DLA WŁAŚCICIELA

1. Migracja 0256 nie powstała. Nowe pola wyniku (`odmowa_kpir`) istnieją tylko w pamięci, a wykonanie zaliczki wiąże się z ZAL przez istniejące `kpir_wpis.zrodlo_id`. Schemat się nie zmienił. Gdyby właściciel chciał trwałego śladu odmowy w tabeli, to osobna decyzja i osobna migracja.
2. Zapis odmowy idzie do `dziennik_zdarzen` (`*.odmowa_kpir`), bez nowej tabeli.
3. Okno i strona nie dostały przycisku „wykonanie zaliczki”. Dostępna jest tylko komenda CLI. Dodanie przycisku w oknie i na stronie to osobna praca, bo wymaga ekranu z listą zaliczek.
4. Wykonanie zaliczki przyjmuje netto zaliczki jako przychód. Program nie zna ceny zamówienia, więc przy wykonaniu polegamy na oświadczeniu właściciela, że zaliczka pokryła całość zamówienia. Zachowanie przy zaliczce częściowej nie jest objęte testem i wymaga osobnej weryfikacji.

## SPROSTOWANIA

- Pierwotna wersja testów zawierała identyfikatory zgłoszeń w komentarzach. Usunięto je, bo opisują zachowanie, nie zgłoszenie.
- W commicie pierwotnie były dosłowne sekwencje `\u`. Naprawiono przed commitem, do repo trafiła wersja z polskimi znakami.
- Gałąź została utworzona z `origin/main` i miała upstream na `main`, przez co hook `git-sync` nie mógł wypchnąć. Upstream ustawiono na `origin/popr-faktury-kpir`. `main` nie był dotykany.
- Zanim uruchomiono bieg, sprawdzono istnienie wszystkich ścieżek testów podanych w poleceniu.
