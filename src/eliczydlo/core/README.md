# `core`

Konfiguracja, SQLite + migracje, dziennik zdarzeń, walidator XSD, backup (ten
moduł nie zależy od niczego domenowego).

## Model połączeń z bazą (`db.py`)

`db.polacz()` otwiera SQLite z `PRAGMA busy_timeout` ustawionym zawsze (domyślnie
`DOMYSLNY_BUSY_TIMEOUT_MS = 5000`) i przyjmuje jawny parametr `check_same_thread` — GUI
ma otworzyć JEDNO połączenie na wątku roboczym, będącym jego wyłącznym właścicielem (
wątek interfejsu nigdy nie dotyka bazy bezpośrednio); CLI, gdzie proces kończy się
zaraz po jednym poleceniu i jedno połączenie żyje na jednym wątku, nie musi nic zmieniać
(`check_same_thread` zostaje domyślne `True`).

### Decyzja WAL — pomiar na tej maszynie

`db.polacz()` włącza `PRAGMA journal_mode = WAL` na każdym otwartym połączeniu. Decyzja podjęta
pomiarem (skrypt jednorazowy, katalog `dane/_pomiar_wal_tmp/` na tej samej ścieżce co produkcyjna
baza, posprzątany po pomiarze), nie z góry:

1. **WAL włącza się bez problemu na dysku z danymi** —
   `PRAGMA journal_mode` po ustawieniu zwraca `wal`.
2. **`VACUUM INTO` (backup, `core.backup.zrob_snapshot`) działa poprawnie na bazie w trybie WAL**,
   otwartej ze świeżego połączenia bez oczekującej transakcji — dokładnie ten wzorzec, którego
   `zrob_snapshot()` już używa (`sqlite3.connect(zrodlo)` tuż przed `VACUUM INTO`, żadnego
   wcześniejszego zapisu na tym połączeniu). WAL **nie psuje istniejącego backupu**.
3. `VACUUM INTO` **nie działa** w trakcie otwartej, niezakomitowanej transakcji zapisu
   (`cannot VACUUM from within a transaction`) — to ograniczenie SQLite niezależne od trybu
   dziennika (identyczne w trybie `DELETE`), nie regresja WAL. `zrob_snapshot()` nie jest tym
   dotknięty, bo zawsze otwiera nowe, "czyste" połączenie.
4. `PRAGMA busy_timeout = 5000` działa: drugie połączenie próbujące zapisać w trakcie otwartej
   transakcji zapisu pierwszego czeka ok. 5 s, dopiero potem dostaje `database is locked` — bez
   `busy_timeout` błąd przychodzi natychmiast. To bezpośrednio adresuje ryzyko kolizji
   (z zadaniem Harmonogramu Windows `ksef pull`).
5. `check_same_thread=False` + zapytanie z innego wątku Pythona: działa bez wyjątku — API jest
   gotowe pod wzorzec "jeden wątek roboczy jest właścicielem połączenia", bez
   budowania samej pętli wątku (to zadanie GUI, nie domeny).

**Wniosek: WAL jest bezpieczny na tej maszynie i włączony domyślnie.** Konsekwencja uboczna: przy
zapisie SQLite dokłada obok `.db` pliki `.db-wal` i `.db-shm` (usuwane/scalane automatycznie przy
normalnym zamknięciu wszystkich połączeń) — nieistotne dla eksportów ani backupu, bo oba operują
na zawartości bazy przez SQL, nie na surowych plikach.

## Backup (`backup.py`) — transport rclone, szyfrowanie po stronie klienta

Backup wysyła do chmury: zrzut bazy zrobiony `VACUUM INTO` (nigdy żywy plik `.db`), eksporty tekstowe z
`dane/eksport/` i załączniki z `dane/zalaczniki/`, gdy są. Transport to [rclone](https://rclone.org/) (`rclone.exe`
w PATH, `rclone.conf` w standardowej lokalizacji użytkownika — program wywołuje samo `rclone`,
bez `--config`). Remote rclone typu `drive` (np. `gdrive`) zakładasz sam w `rclone config`; program go nie tworzy.
Przykładowy katalog kopii to `gdrive:Firma/Eliczydlo-backup`.

**Szyfrowanie po stronie klienta jest wymogiem i program go nie omija.**
`core.backup.wyslij_do_celow()` odmawia wysyłki, dopóki remote rclone typu `crypt` (nazwa w
`config.toml` → `[backup].rclone_remote_crypt`, w przykładowym `config.toml` to `gdrive-crypt`; bez tego klucza program odmawia wysyłki) nie istnieje w
`rclone listremotes`.

### Konfiguracja crypt — komenda do jednorazowego, ręcznego uruchomienia

**Ten program nie generuje ani nie zapisuje hasła crypt.** Hasło wpisujesz wyłącznie w
interaktywnym kreatorze `rclone config`, nigdy jako argument komendy (trafiłby do historii
powłoki) i nigdy do pliku w tym repo.

Uruchom w terminalu, na tej maszynie, tam gdzie `rclone.exe` jest już w PATH:

```
rclone config
```

Odpowiedzi w kreatorze:

1. `e/n/d/r/c/s/q>` → **`n`** (New remote)
2. `name>` → **`gdrive-crypt`** (musi dokładnie zgadzać się z `rclone_remote_crypt` w `config.toml`)
3. `Storage>` → wpisz **`crypt`**
4. `remote>` → **`gdrive:Firma/Eliczydlo-backup`** (przykładowa ścieżka; wpisz własny katalog docelowy na Google Drive)
5. `filename_encryption>` → zostaw domyślne **`standard`** (szyfruje też nazwy plików, nie tylko
   zawartość)
6. `directory_name_encryption>` → zostaw domyślne **`true`**
7. `password>` → **`g`** (Generate random password) — rclone wygeneruje i **wyświetli** silne
   hasło. **Zanim przejdziesz dalej: skopiuj to hasło do menedżera haseł.** Rclone pokazuje je
   tylko raz, w tym miejscu.
8. `password2>` (salt) → **`n`** (No) wystarczy — dodatkowa sól nie jest tu wymagana
9. Edit advanced config? → **`n`**
10. Podsumowanie `y/e/d>` → **`y`** (Yes this is OK)
11. `e/n/d/r/c/s/q>` → **`q`** (Quit config)

Po tym `rclone listremotes` pokaże `gdrive-crypt:` obok `gdrive:` i program przestanie odmawiać
wysyłki.

Aktywny cel musi mieć `szyfrowanie_wymagane = true` i `sciezka` zaczynającą się od nazwy z
`rclone_remote_crypt` (np. `sciezka = "gdrive-crypt:"`). Cel bez szyfrowania albo wskazujący
inny remote program odrzuca przed uruchomieniem rclone, także gdy sam remote crypt istnieje.

### ⚠️ Utrata hasła crypt = utrata wszystkich backupów

Hasło crypt istnieje wyłącznie w `rclone.conf` (obscured, nie plaintext, ale odwracalne przez
kogoś z dostępem do pliku) i w menedżerze haseł, do którego je skopiowałeś w kroku 7. **Nie ma
mechanizmu odzyskania zaszyfrowanych backupów bez tego hasła** — to jest z założenia szyfrowanie,
któremu MF ani Google nie mają dostępu, więc odwrotnie: program też nie ma i nie może mieć
"tylnego wejścia". Trzymaj hasło w menedżerze haseł, **nie na tym samym dysku co repo i nie w
`rclone.conf` jako jedynej kopii** — `rclone.conf` samo w sobie nie jest offline'ową kopią
zapasową hasła.

### Weryfikacja po każdej wysyłce

`wyslij_do_celow()` po `rclone copy` zawsze uruchamia `rclone cryptcheck` na tym samym zakresie plików
i traktuje niezerowy kod wyjścia (niezgodność sum kontrolnych albo błąd samego rclone) jako
`BackupError` — wysyłka bez potwierdzonej zgodności nie jest uznawana za backup.

## Kody QR / XSD / KSeF

Rozpoznanie reguł KOD I / KOD II i schemy pobrane w — patrz `src/eliczydlo/ksef/README.md`
i `src/eliczydlo/core/schematy_xsd/README.md`.
