# Instalacja ze źródeł, konfiguracja i uruchomienie

## Gotowe instalatory

Gotowe drogi instalacji:

- **Windows:** instalator `.exe`, bez Pythona i bez uprawnień administratora: [`docs/INSTALACJA-WINDOWS.md`](INSTALACJA-WINDOWS.md).
- **Linux (Ubuntu, Kubuntu):** paczka `eliczydlo-<wersja>-linux.tar.gz` z wydania (bez git) albo skrypt `src/packaging/linux/instaluj.sh` ze źródeł, dla bieżącego użytkownika, bez roota, z Pythonem 3.14: [`docs/INSTALACJA-LINUX.md`](INSTALACJA-LINUX.md).
- **Własny serwer:** strona w przeglądarce na serwerze z Linuksem (systemd, Caddy, kopie zapasowe, pobieranie z KSeF według harmonogramu), od czystej maszyny do odinstalowania: [`docs/INSTALACJA-SERWERA.md`](INSTALACJA-SERWERA.md). Potrzebny jest serwer z dostępem root, hosting współdzielony nie wystarczy. Instalacja konkretnego wydania idzie z tagu `v<wersja>` (`git checkout v<wersja>`), tak samo jak okno z tego wydania.
- **Okno na Windows i Linuksie z księgą na serwerze:** obie drogi naraz. Serwer daje oknu dostęp przez ssh kluczem, który uruchamia wyłącznie `eliczydlo zdalnie` (punkt 10 instrukcji serwera), a okno dostaje w configu sekcję `[zdalny]` (sekcja „Praca z księgą na serwerze” instrukcji Windows). Okno czyta kopię księgi pobraną z serwera, każdy zapis zleca serwerowi, wysyłkę do urzędu dopiero po potwierdzeniu, a bez sieci pracuje tylko do odczytu.

Instrukcje sprawdza GitHub Actions na czystych maszynach (`instalator-windows.yml`, `instalator-linux.yml`, `serwer.yml`).

Serwer MCP do odczytu (`eliczydlo mcp`, dla klientów MCP, np. aplikacji desktopowych) jest w instalatorze Windows i w instalacji na Linuksie; przy instalacji ze źródeł dodaj extras `mcp`: `pip install -e ".[mcp]"`. Opis podłączenia: [`docs/MCP-ODCZYT.md`](MCP-ODCZYT.md).

## Instalacja ze źródeł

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
| `[firma]` | nazwa, NIP, REGON, PKD, forma prawna (`jdg`, `sp_zoo` albo `sp_cywilna`), adres, adres siedziby w polach `siedziba_*` (województwo, powiat, gmina, miejscowość, kod pocztowy, nr domu; ulica i nr lokalu opcjonalnie) — eksport CIT-8 i JPK_KR_PD |
| `[podatnik]` | dane osoby fizycznej prowadzącej działalność |
| `[dzialalnosc]` | data rozpoczęcia, data zakończenia (dopisywana ręcznie po `dzialalnosc zakonczenie`), status VAT, `pierwsza_sprzedaz_wystawiona` (faktury wystawione przed programem) |
| `[sciezki]` | baza, eksporty, katalog dokumentów bieżących |
| `[sekrety]` | katalog wspólny z certyfikatem KSeF i tokenami (poza repozytorium); sekrety podmiotu leżą w jego podkatalogu `{katalog}/{NIP}/` |
| `[ksef]` | środowisko domyślne (`test` albo `prod`) i adresy API |
| `[backup]` | zrzuty lokalne, rclone, cele kopii |
| `[jpk]` | kod urzędu skarbowego (lista z oficjalnego wykazu MF; kod spoza wykazu odmawia przy zapisie ustawień), dane autoryzujące bramkę |
| `[zdalny]` | tylko w oknie z księgą na serwerze: `ssh`, `host`, `polecenie`, `katalog_kopii` |

Program nie podstawia wartości domyślnych dla pól wymaganych: brak wartości kończy się komunikatem, co uzupełnić. Plik wskazujesz opcją `--config` albo zmienną środowiskową `ELICZYDLO_CONFIG`. Sekretów (certyfikaty `.p12`, hasła, tokeny) nie wpisuje się do `config.toml`, tylko do podkatalogu podmiotu `{katalog}/{NIP}/` w katalogu z sekcji `[sekrety]`. Po aktualizacji z wersji, która trzymała sekrety wprost w katalogu `[sekrety]`, przenieś pliki (`ksef-*.p12`, `ksef-offline-*.p12`, `secrets.toml`, `klucz-gus.txt`) do `{katalog}/{NIP}/`. Plik `*.wniosek.pem` przenieś przed aktualizacją: dla niego program ścieżek nie poda. Program nie czyta starego układu: przy brakującym pliku podaje ścieżkę źródłową i docelową, z wyjątkiem `*.wniosek.pem`.

Wersja dla serwera (`deploy/config-serwer.toml`) różni się ścieżkami, źródłem sekretów i harmonogramem, ma sekcje `[kolejka]` i `[web]` oraz wyłączoną migrację przy starcie (`migracja_przy_starcie = false`).

## Uruchomienie

### Wiersz poleceń

```bash
cd src
python -m eliczydlo --help                 # lista grup poleceń
python -m eliczydlo --config ../config.toml diagnostyka --help
python -m eliczydlo --config ../config.toml kpir --help
python -m eliczydlo --config ../config.toml kpir reguly-zakupu --help   # reguły księgowania zakupu według NIP
```

Najczęstsze grupy: `faktury`, `ksef`, `kpir`, `ksiegi`, `cit`, `podatki`, `jpk`, `rejestr-vat`, `bank`, `dokumenty`, `zus`, `backup`, `diagnostyka`, `rozliczenie`, `prognoza`, `podmiot`. Pełną listę pokazuje `--help`, a opis każdej grupy `python -m eliczydlo <grupa> --help`.

```bash
python -m eliczydlo --config ../config.toml podatki urzady --szukaj bolesławiec
python -m eliczydlo --config ../config.toml rozliczenie kalendarz --od 2026-01-01 --do 2026-12-31
python -m eliczydlo --config ../config.toml podatki qr-przelew --okres 2026-08 --rodzaj vat
python -m eliczydlo --config ../config.toml prognoza gotowki
```

`prognoza gotowki` pokazuje saldo z wyciągów oraz wpływy i wydatki w oknach 30 i 90 dni; dzień prognozy podaje `--na-dzien RRRR-MM-DD`, a bez tej opcji jest to dzisiejsza data. W spółce z o.o. wydatki to zaliczka CIT (termin 20. dnia następnego miesiąca, przesunięty na dzień roboczy), VAT do zapłaty z deklaracji (P_51, termin 25. dnia), zobowiązania płatnika z list płac (PIT-4, PIT-8AR, DRA) i nieopłacone faktury zakupu; składki zdrowotnej właściciela prognoza nie wlicza. Zaległe faktury zakupu według ksiąg (termin przed dniem prognozy, bez pozycji wyciągu) stoją poza sumami obu okien, z własną linią i kwotą. Zaległa składka zdrowotna z ewidencji wpłat (termin ustawowy 20. dnia następnego miesiąca, przesunięty na dzień roboczy) stoi tak samo: poza sumami, z własną linią i kwotą; zaległości VAT i zaliczki PIT nadal wliczają się do wydatków okna 30. Należności i zakupy w walucie obcej nie wchodzą do sum w złotych i stoją obok z własną walutą. Szacunek wpłat miesiąca otwartego bierze kwoty z ostatniego zamkniętego miesiąca i jest tak oznaczony; gdy takiego miesiąca nie ma, wpłata stoi bez kwoty z powodem. Ten sam odczyt jest na ekranie „Prognoza gotówki” i na stronie `/prognoza-gotowki`. Prognoza liczy się dla jednoosobowej działalności i dla spółki z o.o.

Pierwsze polecenie pokazuje kody i nazwy urzędów skarbowych z oficjalnego wykazu Ministerstwa Finansów (`podatki urzady` bez `--szukaj` wypisuje całość), drugie zapisuje plik iCalendar (.ics) z terminami podmiotu za podany okres w dokumentach roku z daty `--od` i wypisuje jego ścieżkę; obok terminów Skrzynki są w nim VAT-UE za poprzedni miesiąc, VIU-DO za zakończone kwartały bez złożenia i raty decyzji, których termin jeszcze nie minął, trzecie zapisuje kod QR przelewu (PNG, standard ZBP 2D) dla jednego zobowiązania kroku 6 — `--rodzaj` przyjmuje `zaliczka_pit`, `zaliczka_ryczaltu`, `zaliczka_pit4`, `zaliczka_pit8ar` (zryczałtowany podatek od zleceń 12 %), `vat`, `zaliczka_cit`, `skladka_zdrowotna` albo `skladki_zus_platnika` (składki DRA za miesiąc wypłaty), a składka zdrowotna i składki DRA wymagają numeru rachunku składkowego w config.toml (`[zus] rachunek_skladkowy`), którego ZUS nie pozwala wyliczyć. To samo robi przycisk „Kod QR” na ekranie Płatności (krok 6), z wyjątkiem wiersza „Składki społeczne właściciela”, dla którego program kodu nie tworzy: w oknie z podglądem obrazu, na stronie z pobraniem PNG; okno i strona wołają ten sam adapter (`klienci.polecenia.zapisz_kod_qr_przelewu`), a CLI tę samą funkcję `uslugi.przelew_qr.generuj` wprost.

### Okno
```bash
cd src
python -m eliczydlo.gui
```

Okno ma ekrany: Pulpit, Faktury sprzedaży i zakupu, Bank, Prognoza gotówki, Kontrahenci, Dokumenty, Środki trwałe, VAT i JPK, Rozliczenie miesiąca i roku, Zamknięcia, Centrum (podmioty, ustawienia firmy, kopie zapasowe, diagnostyka), przy KPiR dochodzą Księga (KPiR) i Remanenty, w jednoosobowej działalności Podatki i Rozliczenie roczne, a w spółce z o.o. dziennik, obroty i salda, plan kont, sprawozdanie i CIT.

Spółka z o.o. otwiera i zamyka okres obrotowy na ekranie Zamknięcia (ta sama funkcja co `ksiegi okres otworz`, `ksiegi zamknij` i `ksiegi wynik-rozlicz`). Zamknięcie przeksięgowuje wynik na konto 860, pokazuje pieczęć okresu i jest nieodwracalne. Rozliczenie wyniku przenosi saldo 860 na konto 820 albo 801 pod datą uchwały; konto wybiera właściciel, program nie ma wartości domyślnej. Status VAT spółki, częstotliwość JPK i metodę kasową prowadzi kartoteka statusu VAT spółki (`vat-spolki ustal`, ekran „VAT i JPK”), a nie profil podatkowy, który jest dla osób fizycznych.

Okres, który kończy się w połowie miesiąca (np. przy przekształceniu), wymaga podstawy zamknięcia ksiąg z art. 12 ust. 2 pkt 2–6 UoR: w oknie pole „Podstawa zamknięcia ksiąg”, w CLI `--podstawa-zamkniecia`. Bez niej program odmawia i nic nie zapisuje.

### Strona

Ta sama logika jest dostępna przez przeglądarkę (FastAPI i HTMX, logowanie z hasłem, 2FA i kluczem dostępu). Aplikację tworzy fabryka `eliczydlo.web.aplikacja:utworz_aplikacje`:

```bash
cd src
python -m uvicorn --factory eliczydlo.web.aplikacja:utworz_aplikacje --host 127.0.0.1 --port 8000
```

Bez zmiennych `ELICZYDLO_CONFIG` i `ELICZYDLO_REJESTR`, sekcji `[web]` w configu (wzór: `deploy/config-serwer.toml`) oraz kluczy `totp_klucz` i `sesja_klucz` w katalogu `$CREDENTIALS_DIRECTORY` start odmawia; pełne uruchomienie opisuje [`docs/INSTALACJA-SERWERA.md`](INSTALACJA-SERWERA.md).

Zadania sieciowe (pobieranie z KSeF, wysyłki) wykonuje osobny proces kolejki: `eliczydlo-worker`. Przykładowe jednostki systemd, fragment Caddy i skrypty instalacji są w `deploy/`. Domenę i adres repozytorium zastępujesz własnymi według instrukcji serwera; ścieżek nie zmieniasz, bo skrypt instalacji ma je wpisane na stałe.

Okno, strona i CLI wołają te same funkcje, więc wynik operacji nie zależy od tego, skąd ją uruchomiono.
