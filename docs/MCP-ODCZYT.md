# Serwer MCP do odczytu

`eliczydlo mcp` uruchamia lokalny serwer protokołu MCP na stdio. Klient MCP, na
przykład aplikacja desktopowa, dostaje osiem narzędzi do odczytu ksiąg: pulpit,
KPiR, faktury sprzedaży i zakupu, dane zaliczki, płatności miesiąca,
skrzynkę pracy i kartotekę kontrahentów.

Serwer niczego nie zapisuje. Nie dodaje dokumentów, nie wysyła plików, nie
wstawia zadań do kolejki, nie migruje bazy, nie zakłada pliku bazy i nie zapisuje
podmiotu. Bazę otwiera w trybie tylko do odczytu (`mode=ro` w adresie połączenia)
i zamyka po każdym narzędziu. Rejestr narzędzi nie zawiera żadnego adaptera
zapisu, a test architektury (reguła 21 w `src/tests/test_architektura.py`)
pilnuje tego przy każdej zmianie. Test `src/tests/test_mcp_odczyt.py` sprawdza,
że próba zapisu przez połączenie serwera się nie udaje i że plik bazy ma ten
sam skrót przed i po każdym narzędziu.

## Baza współdzielona z oknem

Okno i harmonogram zapisują bazę w trybie WAL, a serwer czyta ją obok nich.
Połączenie tylko do odczytu przy WAL zakłada pliki `k.db-wal` i `k.db-shm`
obok bazy i po zamknięciu zostawia je puste. Serwer nie zakłada pliku bazy, ale
te dwa pliki zakłada. Stąd trzy zasady:

- serwer uruchamia się na tym komputerze, na którym pracuje okno, i jako ten
  sam użytkownik co okno oraz harmonogram. Plik `-shm` założony przez inne
  konto blokuje zapis pisarza (`attempt to write a readonly database`), aż
  plik zostanie usunięty;
- wariant, w którym serwer działa na serwerze przez grupę `eliczydlo`, nie jest
  objęty tym dokumentem;
- test `test_odczyt_ro_przy_otwartym_pisarzu_wal_widzi_zapis_i_pisarz_pisze_dalej`
  sprawdza, że czytnik widzi zatwierdzone zapisy, nie widzi niezatwierdzonej
  transakcji pisarza i po zamknięciu nie blokuje pisarza.

Uwaga: wyniki narzędzi trafiają do klienta MCP, a przez niego do modelu AI.
Podłączaj tylko klienta, któremu ufasz. Wyniki zawierają dane firmy: kwoty,
NIP-y, numery faktur i rachunki. Faktury zakupu w wynikach zawierają też teksty
od dostawców (nazwy, opisy pozycji), a te mogą zawierać dowolny tekst,
w tym polecenia dla modelu. Serwer tych tekstów nie filtruje. Nie ogranicza też
rozmiaru wyniku: `kpir_wiersze`, `vat_sprzedaz` i `vat_zakup` zwracają cały rok, a `kontrahenci` całą kartotekę jednym napisem.

## Instalacja

Pakiet `mcp` (oficjalny SDK protokołu) jest dodatkiem opcjonalnym dla kodu
źródłowego. Zbudowany instalator Windows i instalator Linux zawierają go, więc tam `eliczydlo mcp`
nie wymaga żadnego kroku. Z kodu źródłowego kroki są takie same jak w
`CONTRIBUTING.md`, z jednym dodatkiem na końcu. Polecenia uruchamia się z
katalogu `src`:

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-web.lock
pip install --no-deps -e .
pip install -e ".[mcp]"
```

Dodatek `mcp` wymaga wersji `>=1.30.0,<2`. Testy w CI biegną na wersji 1.30.0.
Bez pakietu `eliczydlo mcp` kończy się komunikatem o brakującym pakiecie, a reszta
programu działa bez zmian.

## Konfiguracja podmiotu

Serwer czyta konfigurację tak samo jak wiersz poleceń: plik wskazuje `--config`
przed nazwą polecenia albo zmienna `ELICZYDLO_CONFIG`.

Baza podmiotu musi już istnieć i mieć aktualną wersję schematu. Serwer:

- nie zakłada pliku bazy: gdy go nie ma, odmawia,
- nie migruje bazy: gdy brakuje migracji, odmawia z komunikatem; migruje
  `eliczydlo serwis migruj`, który przed migracją robi zrzut,
- odmawia, gdy baza ma migracje nowsze niż ta wersja programu,
- nie zapisuje podmiotu: baza bez zapisanego właściciela albo należąca do innego
  NIP-u odmawia,
- odmawia, gdy `[tryb] przeniesiono_na` w configu mówi, że baza pracuje na innym
  komputerze.

Wyniki i komunikaty nie zawierają haseł, tokenów ani kluczy. Jak każde polecenie
programu, serwer przy `[sekrety] zrodlo = systemd-credentials` wczytuje hasło
proxy z poświadczenia systemd do środowiska procesu, ale żadne narzędzie tego
hasła nie zwraca.

## Podłączenie

Z kodu źródłowego klient MCP uruchamia serwer z tego środowiska wirtualnego,
bo tam leży pakiet `mcp`. Plik konfiguracji klienta z kluczem `mcpServers`:

```json
{
  "mcpServers": {
    "eliczydlo": {
      "command": "C:\\Ksiegi\\eliczydlo\\src\\.venv\\Scripts\\python.exe",
      "args": ["-m", "eliczydlo", "--config", "C:\\Ksiegi\\eliczydlo\\config.toml", "mcp"]
    }
  }
}
```

Z zbudowanego instalatora Windows klient uruchamia program zainstalowany w
`%LOCALAPPDATA%\Programs\eLiczydło\eliczydlo.exe`. Instalator ustawia dla
użytkownika zmienną `ELICZYDLO_CONFIG` z configiem; klient musi zostać uruchomiony
po instalacji, żeby ją zobaczyć. Można też podać config w `args`:

```json
{
  "mcpServers": {
    "eliczydlo": {
      "command": "C:\\Users\\<użytkownik>\\AppData\\Local\\Programs\\eLiczydło\\eliczydlo.exe",
      "args": ["--config", "C:\\Users\\<użytkownik>\\AppData\\Local\\eLiczydło\\config.toml", "mcp"]
    }
  }
}
```

Ścieżki są przykładowe. Inne klienty MCP działające na stdio podłącza się tą
samą parą `command` i `args`.

## Narzędzia

| Nazwa | Dane | Argumenty |
|---|---|---|
| `pulpit` | stan księgi na rok, terminy, miesiące bez wpisów, zaległości; liczy się z kopii ksiąg na tym komputerze, zaległości VAT bez XML zakupu wracają z powodem | `rok` (liczba) |
| `kpir_wiersze` | wiersze KPiR za rok, sumy narastające (bez sum miesięcy); JDG i spółka cywilna | `rok` (liczba) |
| `vat_sprzedaz` | faktury sprzedaży za rok z brutto, każdy status; to nie rejestr VAT | `rok` (liczba) |
| `vat_zakup` | faktury zakupu za rok z KSeF, także kwarantanna; to nie rejestr VAT | `rok` (liczba) |
| `podatki_zaliczka` | zaliczka PIT narastająco, składka zdrowotna, podstawy | `miesiac`, zapis `RRRR-MM` |
| `podatki_platnosci` | zobowiązania miesiąca, terminy i rachunki płatności | `okres`, zapis `RRRR-MM` |
| `skrzynka_pracy` | sprawy czekające na właściciela za miesiąc | `okres`, zapis `RRRR-MM`; pusty napis to miesiąc bieżący |
| `kontrahenci` | kartoteka kontrahentów z rachunkami i stanem białej listy | brak |

`skrzynka_pracy` liczy się z kopii ksiąg na tym komputerze, a nie z serwera. Certyfikat
KSeF leży w sekretach serwera, więc narzędzie go nie sprawdza. Wynik zawsze ma w polu
`bledy_zrodel` wpis `Certyfikat KSeF` z powodem „nie został sprawdzony”: to zdanie o stanie
odczytu, nie odpowiedź, że certyfikat jest w porządku. Sprawdza go skrzynka czytana z serwera,
czyli okno połączone z serwerem.

## Wyniki i błędy

- Wynik narzędzia to jeden napis JSON. Kwoty są napisami w zapisie pozycyjnym
  (na przykład `"1234.50"`), daty mają postać ISO 8601.
- Pola ścieżek plików wychodzą jako sama nazwa pliku, bez katalogu.
- Odmowa programu wraca jako błąd narzędzia z kodem, na przykład
  `baza.baza_nieprzygotowana: ...`. Ścieżki w komunikacie zastępuje znacznik
  `<ścieżka>`. Najpierw zamieniane są ścieżki znane z configu (katalog configu,
  wpisy `[sciezki]`, katalog domowy i tymczasowy), także te ze spacją w nazwie
  konta. Potem zamieniane są ścieżki rozpoznane po kształcie: bezwzględne, z dyskiem,
  sieciowe (UNC), zaczynające się od `.\`, `./` albo `~/`. Ścieżka względna bez
  takiego prefiksu (`dane/k.db`) nie jest rozpoznawana po kształcie, a ścieżka
  spoza configu ze spacją w segmencie ma co najwyżej dwa słowa w tym segmencie.
- Nieoczekiwany błąd wraca ogólnym komunikatem. Szczegóły są na standardowym
  wyjściu błędów serwera.
- Nieznane narzędzie albo błędny argument wraca jako błąd. Żadne narzędzie nie
  wykonuje wtedy niczego w bazie.

## Zasady

- Standardowe wyjście należy do protokołu MCP. Komunikaty serwera idą na
  standardowe wyjście błędów.
- Narzędzia czytają bazę podmiotu wskazanego w konfiguracji. Pulpit i skrzynka
  pracy czytają też stan zadań harmonogramu (`schtasks` na Windows, `systemctl`
  na Linuksie) i niczego w nim nie zmieniają.
- Teksty z faktur zakupu są niezaufane (patrz uwaga na początku).

## Platformy

Test protokołu (`test_mcp_odczyt.py`) biegnie w CI tylko na Ubuntu, z pakietem
`mcp==1.30.0`. Instalator Windows (PyInstaller) pakuje ten sam pakiet. Bieg budowy
instalatora uruchamia zbudowany program: `eliczydlo mcp --help`, a potem serwer,
któremu podaje wiadomości `initialize` i `tools/list`. Serwer musi zwrócić
listę narzędzi z `pulpit` i zakończyć się kodem 0. Narzędzi na prawdziwej bazie
na Windows CI nie uruchamia.
