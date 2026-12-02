# eLiczydło

eLiczydło to program księgowy dla polskich małych firm. Obsługuje dwie formy prawne w jednym kodzie:

- **jednoosobową działalność gospodarczą (JDG):** podatkowa księga przychodów i rozchodów (KPiR), PIT liniowy i na skali podatkowej, VAT, JPK_V7M, JPK_PKPiR, faktury w KSeF (FA(3)), deklaracja ZUS DRA w formacie KEDU;
- **spółkę z o.o.:** księgi handlowe (plan kont, dziennik, obroty i salda, rozrachunki, amortyzacja, bilans otwarcia, zamknięcie okresu, sprawozdanie), CIT z ewidencją różnic podatkowych, VAT i JPK_V7M.

Program jest jednostanowiskowy. Dane trzyma w lokalnej bazie SQLite, a z urzędami łączy się wyłącznie na polecenie użytkownika.

Dane w tym repozytorium (firmy, NIP, adresy, rachunki, numery faktur) są fikcyjne i służą tylko do testów oraz przykładów.

## Co robi

**Dla JDG**
- księga przychodów i rozchodów, remanenty, środki trwałe i wyposażenie, zamknięcie roku;
- wyliczenia PIT (liniowy, skala), składka zdrowotna, zaliczki, informacje od płatników (PIT-11) i zestawienie PIT-37, zeznanie PIT-36L w XML;
- rejestr VAT sprzedaży i zakupu, JPK_V7M z walidacją względem schematu XSD, wysyłka do bramki;
- faktury sprzedaży w FA(3), wysyłka do KSeF, faktury korygujące, pobieranie faktur zakupu;
- plik KEDU z deklaracją ZUS DRA.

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

Wymagany jest Python 3.14. Zależności są przypięte w plikach `src/requirements*.lock`.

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
deploy/           pliki wdrożenia na serwer Linux
config.toml       przykładowa konfiguracja
```

Opisy poszczególnych modułów są w plikach `README.md` w katalogach pakietu.

## Bezpieczeństwo danych

Program pracuje na danych finansowych i osobowych. Do repozytorium nie wolno dodawać skanów, PDF, obrazów, baz, certyfikatów, tokenów ani haseł (`.gitignore` to wymusza). Przed operacją na prawdziwej bazie zrób zrzut (`backup zrzut`). KSeF w środowisku `prod` przyjmuje faktury nieodwołalnie, dlatego domyślne środowisko to `test`.

## Licencja

MIT, pełny tekst w pliku `LICENSE`. Program wolno używać, zmieniać, rozpowszechniać i sprzedawać, także w programach zamkniętych, pod warunkiem dołączenia informacji o prawach autorskich i tekstu licencji. Program jest bez gwarancji.
