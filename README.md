# eLiczydło

eLiczydło to program księgowy dla polskich małych firm: faktury w KSeF, JPK_V7M, KPiR dla jednoosobowej działalności i pełna księgowość dla spółki z o.o., w oknie na komputerze z Windows albo w przeglądarce.

Obsługuje dwie formy prawne w jednym kodzie:

- **jednoosobową działalność gospodarczą (JDG):** podatkowa księga przychodów i rozchodów (KPiR), PIT liniowy i na skali podatkowej, VAT, JPK_V7M, JPK_PKPiR, faktury w KSeF (FA(3)), deklaracja ZUS DRA w formacie KEDU;
- **spółkę z o.o.:** księgi handlowe (plan kont, dziennik, obroty i salda, rozrachunki, amortyzacja, bilans otwarcia, zamknięcie okresu, sprawozdanie), CIT z ewidencją różnic podatkowych, VAT i JPK_V7M.

Program jest jednostanowiskowy. Dane trzyma w lokalnej bazie SQLite, a z urzędami łączy się wyłącznie na polecenie użytkownika. Okno (PySide6), strona (FastAPI i HTMX) i wiersz poleceń wołają te same funkcje. Okno na Windows może też pracować z księgą na własnym serwerze: czyta jej kopię tylko do odczytu, a każdy zapis wykonuje serwer.

Dane w tym repozytorium (firmy, NIP, adresy, rachunki, numery faktur) są fikcyjne i służą tylko do testów oraz przykładów.

## Zrzuty ekranu

Zrzuty pokazują fikcyjne firmy (jednoosobową działalność „Jan Kowalski” i „Ramka sp. z o.o.”) w środowisku testowym KSeF.

### Okno na Windows

Pulpit: siedem kroków rozliczenia miesiąca, najbliższe terminy ustawowe i sprawy wymagające uwagi.

![Pulpit okna](docs/zrzuty/okno-01-pulpit.png)

Skrzynka pracy zbiera terminy i sprawy do decyzji, a przy każdej pozycji prowadzi do ekranu, na którym ją załatwisz.

![Skrzynka pracy](docs/zrzuty/okno-02-skrzynka-pracy.png)

Faktury sprzedaży z numerem KSeF, statusem wysyłki i stanem zaksięgowania.

![Faktury sprzedaży w oknie](docs/zrzuty/okno-03-faktury-sprzedazy.png)

Kreator faktury w oknie: pozycje z ilością, jednostką, ceną netto, stawką VAT i znacznikiem załącznika 15.

![Kreator faktury](docs/zrzuty/okno-04-kreator-faktury.png)

Przed wysyłką do KSeF program pokazuje kontrahenta, kwotę brutto i środowisko, bo wysłanej faktury nie da się wycofać.

![Potwierdzenie wysyłki do KSeF](docs/zrzuty/okno-05-potwierdzenie-wysylki-ksef.png)

Faktury zakupu z numerami KSeF: pobiera je przycisk „Pobierz z KSeF”, a do KPiR przenosi „Zaksięguj do KPIR”.

![Faktury zakupu](docs/zrzuty/okno-06-faktury-zakupu.png)

Zaliczka na PIT liniowy narastająco: przychód, koszty, składka zdrowotna i kwota do zapłaty z opisem, skąd się wzięła.

![Podatki](docs/zrzuty/okno-07-podatki.png)

Rejestry VAT sprzedaży i zakupu za miesiąc z sumami pól JPK_V7M oraz pliki JPK_V7M, JPK_PKPiR i JPK_ST.

![VAT i JPK w oknie](docs/zrzuty/okno-08-vat-i-jpk.png)

Ewidencja środków trwałych z KŚT, metodą i stawką amortyzacji oraz odpisem miesięcznym.

![Środki trwałe](docs/zrzuty/okno-09-srodki-trwale.png)

Spółka z o.o.: plan kont z rodzajem konta i stroną salda.

![Plan kont spółki](docs/zrzuty/okno-10-plan-kont-spolki.png)

Spółka z o.o.: dziennik z dekretami z kolejnych miesięcy roku obrotowego.

![Dziennik spółki](docs/zrzuty/okno-11-dziennik-spolki.png)

### Okno z księgą na serwerze

Okno czyta kopię księgi pobraną z serwera. Pigułka pod paskiem środowiska pokazuje, z kiedy jest kopia, a przycisk „Odśwież kopię” pobiera nową.

![Pulpit okna z kopią z serwera](docs/zrzuty/okno-zdalne-01-pulpit-z-kopia-z-serwera.png)

Wysyłkę do urzędu serwer wykonuje dopiero po potwierdzeniu w oknie: dialog pokazuje okres, kwoty i środowisko.

![Potwierdzenie wysyłki JPK_V7M](docs/zrzuty/okno-zdalne-02-potwierdzenie-wysylki-jpk.png)

Bez połączenia z serwerem okno wstaje z ostatniej zapisanej kopii i pracuje tylko do odczytu.

![Okno bez połączenia, tylko do odczytu](docs/zrzuty/okno-zdalne-03-bez-polaczenia-tylko-do-odczytu.png)

Pierwsze uruchomienie po instalacji: wskazanie istniejącego configu albo założenie nowego podmiotu.

![Pierwsze uruchomienie](docs/zrzuty/okno-zdalne-04-pierwsze-uruchomienie.png)

Gdy polecenie poszło do serwera, a odpowiedź nie wróciła, kreator faktury nie ponawia go sam: blokuje ponowne wystawienie i pyta serwer o stan polecenia.

![Kreator faktury: nie wiadomo, czy dotarło](docs/zrzuty/okno-zdalne-05-nie-wiadomo-czy-dotarlo.png)

### Strona w przeglądarce

Logowanie: hasło, a po nim drugi składnik (klucz dostępu albo kod z aplikacji).

![Logowanie](docs/zrzuty/strona-01-logowanie.png)

Pulpit: przychód i koszty miesiąca, najbliższy termin, blokady i siedem kroków miesiąca.

![Pulpit strony](docs/zrzuty/strona-02-pulpit.png)

Faktury sprzedaży z podziałem na miesiące, statusem w KSeF i stanem ksiąg.

![Faktury sprzedaży na stronie](docs/zrzuty/strona-03-faktury-sprzedazy.png)

Wystawienie faktury: nabywca, sprawdzenie NIP na białej liście VAT, daty i status VAT sprzedawcy.

![Wystawienie faktury](docs/zrzuty/strona-04-wystawienie-faktury.png)

Pozycje faktury ze stawką VAT i znacznikiem załącznika 15; wysyłka do KSeF następuje dopiero po podsumowaniu.

![Pozycje faktury](docs/zrzuty/strona-04b-wystawienie-faktury-pozycje.png)

VAT i JPK za wybrany miesiąc: rejestry sprzedaży i zakupu z kwotami według pól JPK_V7M.

![VAT i JPK na stronie](docs/zrzuty/strona-05-vat-i-jpk.png)

KPiR za rok: zapisy z przychodem i kosztami narastająco oraz eksport do CSV.

![KPiR](docs/zrzuty/strona-06-kpir.png)

Ustawienia firmy: dane rejestrowe z `config.toml`; strona przygotowuje tekst zmiany, a plik zmienia użytkownik.

![Ustawienia firmy](docs/zrzuty/strona-07-ustawienia-firmy.png)

## Co robi

**Dla JDG**
- księga przychodów i rozchodów, remanenty, środki trwałe i wyposażenie, zamknięcie roku;
- wyliczenia PIT (liniowy, skala), składka zdrowotna, zaliczki, informacje od płatników (PIT-11) i zestawienie PIT-37, zeznanie PIT-36L w XML;
- rejestr VAT sprzedaży i zakupu, JPK_V7M z walidacją względem schematu XSD, wysyłka do bramki;
- faktury sprzedaży w FA(3), wysyłka do KSeF, faktury korygujące, pobieranie faktur zakupu;
- plik KEDU z deklaracją ZUS DRA zawierającą tylko składkę zdrowotną (kod tytułu ubezpieczenia 05 10).

Składki ZUS program liczy tylko przy zbiegu tytułów do ubezpieczeń: przedsiębiorca ma umowę o pracę z wynagrodzeniem co najmniej minimalnym, ubezpieczenia społeczne opłaca z niej, a z działalności tylko składkę zdrowotną (zgłoszenie ZUS ZZA, kod tytułu 05 10). Kod tytułu bierze z okresu ubezpieczenia właściciela w profilu ubezpieczeniowym. Przy innym kodzie albo bez okresu ubezpieczenia obejmującego miesiąc program odmawia wyliczenia zaliczki PIT i DRA. Pełnych składek społecznych z działalności nie obsługuje.

**Dla spółki z o.o.**
- plan kont i dziennik księgowań, dekretacja faktur, rozrachunki, amortyzacja, bilans otwarcia;
- zamknięcie okresu, sprawozdanie finansowe, polityka rachunkowości;
- CIT: dochód podatkowy z wyniku bilansowego, zaliczki, dane do CIT-8.

**Wspólne**
- import wyciągów bankowych (MT940, CSV) i dopasowanie płatności do dokumentów;
- rejestr dokumentów, umów i polis z terminami;
- kontrola miesiąca i rozliczenie miesiąca w siedmiu krokach;
- kopie zapasowe bazy z szyfrowaniem po stronie klienta (rclone, remote typu `crypt`);
- rejestr podmiotów: jedna instalacja obsługuje kilka firm, każda ma własną bazę.

Zasady, na których program stoi: nie zgaduje (brak wymaganej wartości to zatrzymanie z komunikatem), waliduje przed krokiem nieodwracalnym, a status na ekranie traktuje jako deklarację, nie dowód. Szczegóły w `AGENTS.md`.

## Instalacja

Dwie gotowe drogi dla użytkownika:

- **Windows:** instalator `.exe`, bez Pythona i bez uprawnień administratora: [`docs/INSTALACJA-WINDOWS.md`](docs/INSTALACJA-WINDOWS.md).
- **Własny serwer:** strona w przeglądarce na serwerze z Linuksem (systemd, Caddy, kopie zapasowe, pobieranie z KSeF według harmonogramu), od czystej maszyny do odinstalowania: [`docs/INSTALACJA-SERWERA.md`](docs/INSTALACJA-SERWERA.md). Potrzebny jest serwer z dostępem root, hosting współdzielony nie wystarczy.
- **Okno na Windows z księgą na serwerze:** obie drogi naraz. Serwer daje oknu dostęp przez ssh kluczem, który uruchamia wyłącznie `eliczydlo zdalnie` (punkt 10 instrukcji serwera), a okno dostaje w configu sekcję `[zdalny]` (sekcja „Praca z księgą na serwerze” instrukcji Windows). Okno czyta kopię księgi pobraną z serwera, każdy zapis zleca serwerowi, wysyłkę do urzędu dopiero po potwierdzeniu, a bez sieci pracuje tylko do odczytu.

Obie instrukcje sprawdza GitHub Actions na czystych maszynach (`instalator-windows.yml`, `serwer.yml`).

**Ze źródeł.** Wymagany jest Python 3.14. Zależności są przypięte w plikach `src/requirements*.lock`.

```bash
cd src
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate

# sama logika, CLI i strona:
pip install -r requirements-web.lock
pip install --no-deps -e .

# dodatkowo okno (PySide6):
pip install -r requirements-gui.lock
pip install --no-deps -e .
```

Zależności deweloperskie (pytest, mypy, hypothesis) są w extras `dev` w `src/pyproject.toml`.

## Konfiguracja

Przykładowa konfiguracja z danymi fikcyjnymi leży w `config.toml` w korzeniu repozytorium. Najważniejsze sekcje:

| Sekcja | Zawartość |
|---|---|
| `[firma]` | nazwa, NIP, REGON, PKD, forma prawna (`jdg` albo `sp_zoo`), adres |
| `[podatnik]` | dane osoby fizycznej prowadzącej działalność |
| `[dzialalnosc]` | data rozpoczęcia, model sprzedaży, status VAT |
| `[sciezki]` | baza, eksporty, katalog dokumentów bieżących |
| `[sekrety]` | katalog z certyfikatem KSeF i tokenami (poza repozytorium) |
| `[ksef]` | środowisko domyślne (`test` albo `prod`) i adresy API |
| `[backup]` | zrzuty lokalne, rclone, cele kopii |
| `[jpk]` | kod urzędu skarbowego, dane autoryzujące bramkę |
| `[zdalny]` | tylko w oknie z księgą na serwerze: `ssh`, `host`, `polecenie`, `katalog_kopii` |

Program nie podstawia wartości domyślnych dla pól wymaganych: brak wartości kończy się komunikatem, co uzupełnić. Plik wskazujesz opcją `--config` albo zmienną środowiskową `ELICZYDLO_CONFIG`. Sekretów (certyfikaty `.p12`, hasła, tokeny) nie wpisuje się do `config.toml`, tylko do katalogu z sekcji `[sekrety]`.

Wersja dla serwera (`deploy/config-serwer.toml`) różni się ścieżkami, źródłem sekretów i harmonogramem.

## Uruchomienie

**Wiersz poleceń**

```bash
cd src
python -m eliczydlo --help                 # lista grup poleceń
python -m eliczydlo --config ../config.toml diagnostyka --help
python -m eliczydlo --config ../config.toml kpir --help
```

Najczęstsze grupy: `faktury`, `ksef`, `kpir`, `ksiegi`, `cit`, `podatki`, `jpk`, `rejestr-vat`, `bank`, `dokumenty`, `zus`, `backup`, `diagnostyka`, `rozliczenie`, `podmiot`. Pełną listę pokazuje `--help`, a opis każdej grupy `python -m eliczydlo <grupa> --help`.

**Okno**

```bash
cd src
python -m eliczydlo.gui
```

Okno ma ekrany: Pulpit, Faktury sprzedaży i zakupu, Bank, Kontrahenci, Dokumenty, Księga (KPiR), Środki trwałe, Remanenty, Podatki, VAT i JPK, Rozliczenie miesiąca i roku, Zamknięcia, Centrum (podmioty, ustawienia firmy, kopie zapasowe, diagnostyka), a dla spółki także dziennik, obroty i salda, plan kont, sprawozdanie i CIT.

**Strona**

Ta sama logika jest dostępna przez przeglądarkę (FastAPI i HTMX, logowanie z hasłem, 2FA i kluczem dostępu). Aplikację tworzy fabryka `eliczydlo.web.aplikacja:utworz_aplikacje`:

```bash
cd src
python -m uvicorn --factory eliczydlo.web.aplikacja:utworz_aplikacje --host 127.0.0.1 --port 8000
```

Zadania sieciowe (pobieranie z KSeF, wysyłki) wykonuje osobny proces kolejki: `eliczydlo-worker`. Przykładowe jednostki systemd, fragment Caddy i skrypty instalacji są w `deploy/`. Wszystkie domeny i ścieżki w nich są przykładowe i trzeba je dostosować.

Okno, strona i CLI wołają te same funkcje, więc wynik operacji nie zależy od tego, skąd ją uruchomiono.

## Testy

```bash
cd src
python -m pytest -q -p no:cacheprovider
```

Bez PySide6 pliki testów okna pomijają się same. Testy uderzające w prawdziwe usługi (`ksef_test`, `rclone_test`, `siec_test`) są domyślnie wyłączone (`src/tests/POMINIETE.md`). Testy GUI wymagają `QT_QPA_PLATFORM=offscreen` na maszynie bez ekranu.

Katalogi `src/tests/golden/` i `src/tests/golden_pole/` zawierają wzorce porównywane bajt w bajt (JPK, PIT, deklaracje) na danych fikcyjnych. Zestaw biegnie w GitHub Actions przy każdym pushu na `main` (`.github/workflows/tests.yml`).

## Struktura

```
src/eliczydlo/   pakiet programu (core, uslugi, klienci, gui, web, worker, moduły domenowe)
src/tests/        testy i wzorce
src/scripts/      narzędzia deweloperskie
docs/             instrukcje instalacji i zrzuty ekranu do README
deploy/           pliki wdrożenia na serwer Linux
src/packaging/    instalator Windows (PyInstaller, Inno Setup)
config.toml       przykładowa konfiguracja
```

Opisy poszczególnych modułów są w plikach `README.md` w katalogach pakietu.

Zrzuty w `docs/zrzuty/` odtwarzają skrypty, które same zakładają fikcyjną firmę w katalogu tymczasowym: `src/scripts/zrzuty_strony.py` (strona, bezgłowe Chromium, pliki `strona-*`) oraz `src/scripts/zrzuty_gui.py` i `src/scripts/zrzuty_gui_spolka.py` (okno, wszystkie ekrany do katalogów roboczych, z których wybrane kadry trafiają tu jako `okno-*`), a `src/scripts/zrzuty_gui_zdalne.py` okno z księgą na serwerze (serwerem jest udawane łącze testów, kadry `okno-zdalne-*`). Skrypty okna uruchamia się z `QT_QPA_PLATFORM=offscreen`; poza Windows Qt rysuje wtedy krój zastępczy zamiast Segoe UI.

## Bezpieczeństwo danych

Program pracuje na danych finansowych i osobowych. Do repozytorium nie wolno dodawać skanów, PDF, obrazów, baz, certyfikatów, tokenów ani haseł (`.gitignore` to wymusza). Wyjątkiem są ilustracje samego programu i zrzuty ekranu w `docs/zrzuty/` z danymi fikcyjnymi. Przed operacją na prawdziwej bazie zrób zrzut (`backup zrzut`). KSeF w środowisku `prod` przyjmuje faktury nieodwołalnie, dlatego domyślne środowisko to `test`.

## Licencja

MIT, pełny tekst w pliku `LICENSE`. Program wolno używać, zmieniać, rozpowszechniać i sprzedawać, także w programach zamkniętych, pod warunkiem dołączenia informacji o prawach autorskich i tekstu licencji. Program jest bez gwarancji.
