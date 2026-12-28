# `gui`

Aplikacja okienkowa (PySide6/Qt) — cienki klient nad tym samym rdzeniem domenowym co CLI (sekcja
3 planu: żadna reguła księgowa nie mieszka tutaj). CLI zostaje w pełni
funkcjonalne niezależnie od GUI.

## Jak uruchomić

**Instalator `.exe` dla Windows** (zwykły użytkownik). Budowa w `packaging/windows/`: PyInstaller w
trybie katalogu (nie pojedynczy plik, bo ten rozpakowuje się przy każdym starcie) daje dwa pliki
wykonywalne, okno bez konsoli (`eliczydlo-okno.exe`) i konsolowe CLI (`eliczydlo.exe`), a Inno Setup
składa z nich instalator dla jednego użytkownika, bez uprawnień administratora. Instalator pokazuje
licencję programu (MIT), zakłada skróty na Pulpicie i w menu Start oraz ustawia zmienną użytkownika
`ELICZYDLO_CONFIG` (tylko gdy jej nie ma). Katalog programu zawiera `licencje/`: licencję programu,
tekst licencji wskazanej w metadanych PySide6/Qt i listę licencji zależności zebraną przy budowie
(`pip-licenses`). Instalator buduje i sprawdza workflow `.github/workflows/instalator-windows.yml` na
czystym runnerze (instalacja cicha, test dymny, instalacja na wierzch, odinstalowanie); artefakt `.exe`
jest w wyniku biegu, a tag `v<wersja>` dołącza go do wydania GitHub. Instalator nie jest podpisany, więc
Windows SmartScreen i antywirusy mogą ostrzegać przy pierwszym uruchomieniu. Instrukcja dla użytkownika
(skąd pobrać, co robi, co zostaje po odinstalowaniu): `docs/INSTALACJA-WINDOWS.md` w korzeniu
repozytorium.

**Z drzewa źródeł (deweloper)** — skrót `eLiczydło (źródła).lnk`, utworzony (i odtwarzalny) przez:

```powershell
pwsh -File src\scripts\utworz_skrot_pulpit.ps1
```

Skrót woła `src\.venv\Scripts\pythonw.exe -m eliczydlo.gui` — **`pythonw`, nie `python`**, więc
aplikacja startuje bez okna konsoli w tle. Działa niezależnie od katalogu, z którego zostanie
kliknięty: interpreter jest wskazany ścieżką bezwzględną, a pakiet `eliczydlo` jest zainstalowany
w tym `.venv` w trybie edytowalnym (`pip install -e src`), więc `-m eliczydlo.gui` znajduje moduł
bez względu na cwd. `[Environment]::GetFolderPath("Desktop")` w skrypcie respektuje przeniesiony
folder Pulpitu (przeniesiony, nie domyślny `C:\Users\<user>\Desktop`) — nie jest to
zahardkodowane. Nazwa skrótu różni się od nazwy skrótu z instalatora, żeby żaden nie nadpisywał drugiego.

Uruchomienie skryptu drugi raz **nadpisuje** istniejący skrót — przydatne, gdyby repozytorium albo
`.venv` zostały przeniesione.

Ikona skrótu to domyślna ikona `pythonw.exe` — świadomie, żeby nie dokładać zależności (własna
ikona `.ico` wymagałaby narzędzia do konwersji obrazu, którego repo dziś nie ma).

## Gdy aplikacja się nie uruchamia (albo wygląda, jakby się nie uruchomiła)

`pythonw` nie ma konsoli — nic nie da się "zobaczyć" w oknie terminala, nawet gdyby coś poszło nie
tak zanim jakiekolwiek okno zdążyło się pokazać. Dlatego **pierwsza rzecz**, jaką ten pakiet robi
przy starcie (`gui/__main__.py` → `gui/aplikacja.py::uruchom()`), to skonfigurowanie logu
plikowego z rotacją i instalacja `sys.excepthook` (`gui/logowanie.py`) — zanim zaimportowana
zostanie choćby jedna linijka kodu domenowego.

**Plik logu:** `<katalog_główny_repo>/dane/logi/gui.log` (z rotacją: do 5 kopii po 2 MB,
`gui.log.1`…`gui.log.5`). Na tej maszynie:

```
<katalog-danych>\logi\gui.log
```

Gdy katalog `dane/logi` nie daje się zapisać, log idzie do katalogu zapasowego tego konta (`tempfile.mkdtemp` z przedrostkiem `eliczydlo-gui-logi-`, prawa 0700, jeden na uruchomienie), a po pierwszym oknie pokazuje się ostrzeżenie o braku prawa zapisu z pełną ścieżką pliku logu programu. Gdy i tam nie da się pisać, start idzie dalej bez pliku logu, a ostrzeżenie to mówi; start się nie zatrzymuje. Jeżeli aplikacja uruchomiona ze zmienną środowiskową `ELICZYDLO_CONFIG` wskazującą inny
`config.toml` (np. konfiguracja testowa) — log ląduje w `dane/logi` obok TEGO pliku config, nie w
repozytorium (ta sama zasada pierwszeństwa co w `core.config.wczytaj()` — patrz docstring
`logowanie.znajdz_katalog_logow`).
Zmienna wyznacza katalog logu także wtedy, gdy wskazanego pliku jeszcze nie ma (instalator Windows ustawia ją
na `config.toml` w katalogu danych użytkownika): start bez configu zostawia wpis `KonfiguracjaError` w
`gui.log` obok tego miejsca. Ekran awaryjny przy braku configu daje dwie drogi: wskazanie istniejącego
`config.toml` i założenie nowego podmiotu (adapter `klienci.polecenia.zaloz_podmiot`, czyli to samo co `eliczydlo
podmiot zaloz`). Config, który istnieje, ale nie wczytuje się (np. zły TOML), dostaje osobny ekran „Błąd w config.toml”
bez tych dróg: kroki każą poprawić plik i nie ruszać bazy. Ścieżka tego pliku stoi w „Szczegółach” także wtedy, gdy odmowa nie jest błędem TOML-u (np. brak `[sciezki]` albo `[firma] nip`, które `core.config.wczytaj` sprawdza od razu).

**Co trafia do logu:**

- Każdy nieobsłużony wyjątek w dowolnym miejscu aplikacji (`sys.excepthook`) — z pełnym
  tracebackiem, poziom `CRITICAL`.
- Awaria startu (baza uszkodzona/nieobecna, `config.toml` nieznaleziony) — te są ZŁAPANE przez
  `WatekBazy`/`aplikacja.uruchom()` zanim trafią do `sys.excepthook`, więc logowane są jawnie w
  `aplikacja._zaloguj_i_zbuduj_ekran_awaryjny()` (poziom `CRITICAL`), obok pokazania ekranu
  awaryjnego z rozpoznaną przyczyną i krokami odtworzenia z `dane/eksport/`.

Oba przypadki kończą się też oknem na ekranie (oknem błędu krytycznego albo ekranem awaryjnym z
opisem przyczyny) — **log i okno idą razem**, nigdy samo jedno. To był świadomy warunek 
dowód uruchomienia przez `pythonw` (z uszkodzoną bazą, z katalogu POZA repozytorium) musiał pokazać
oba, zanim skrót został uznany za gotowy.

**Jeżeli okno w ogóle się nie pojawia** (proces `pythonw.exe` widoczny w Menedżerze zadań, ale nic
na ekranie): sprawdź `gui.log` — coś rzuciło wyjątkiem, zanim `QApplication` zdążył pokazać
cokolwiek (np. sam import PySide6 się nie powiódł). Log i tak powstanie, bo `gui/__main__.py` instaluje log i `sys.excepthook`
(`logowanie.zainstaluj_wczesnie()`) przed importem aplikacji, PySide6 i domeny. Po utworzeniu `QApplication` dochodzi
tylko okno błędu.

## Wzorzec błędów: `RouterBledow`

`WatekBazy.blad` (`(id_polecenia, wyjątek)`) ma **dokładnie jednego** odbiorcę w
całej aplikacji: `watek.router_bledow` (`router_bledow.py`), zbudowany i podłączony raz w
`WatekBazy.__init__`. **Żaden ekran ani dialog nie łączy się z `watek.blad` bezpośrednio** —
zamiast `watek.blad.connect(self._blad)` każdy ekran/dialog, który wysyła polecenie przez
`watek.wykonaj(id, ...)`, rejestruje się jako jego właściciel:

```python
self._watek.wynik_gotowy.connect(self._wynik_gotowy)
router = self._watek.router_bledow
router.zarejestruj(_POL_MOJE_POLECENIE, self._blad)
```

**Dlaczego nie wystarczy, żeby każdy ekran sam filtrował `id_polecenia`:** to była pierwsza,
"naiwna" naprawa błędu ("jeden błąd domenowy pokazywał cztery-pięć identycznych okien,
bo `OknoGlowne`, `EkranSrodkiTrwale`, `EkranFakturyZakupu`, `EkranKontrahenci` i
`KreatorFakturyDialog` łączyły się z `blad` naraz i bezwarunkowo"). Zdecentralizowane filtrowanie
naprawia duplikaty, ale zamienia je w coś gorszego: błąd polecenia, którego akurat żaden żywy
ekran nie rozpozna (literówka w `_POL_*`, ekran zamknięty zanim wynik wrócił, refaktor zapomniał
dopisać filtr), **znika bez śladu**. Router rozwiązuje oba naraz:

- **Jeden błąd = jedno okno.** Router woła WYŁĄCZNIE zarejestrowanego właściciela `id_polecenia`
  — nigdy więcej niż jeden slot.
- **Żaden błąd nie znika po cichu.** `OknoGlowne` (żyje przez cały czas działania aplikacji)
  ustawia się jako odbiorca ostatniej instancji (`router.ustaw_domyslnego(self._blad)`) — każde
  `id_polecenia` bez zarejestrowanego właściciela trafia tam, więc zawsze pokazuje się dokładnie
  jedno okno, nawet dla błędu, którego nikt nie przewidział.
- **Nie da się przypadkiem zdublować okna.** `zarejestruj()` dla `id_polecenia`, które już ma
  właściciela, rzuca `ValueError` NATYCHMIAST (przy konstrukcji ekranu/`OknoGlowne`, czyli w
  praktyce przy starcie aplikacji albo w pierwszym teście, który tę konstrukcję wykonuje) — nie
  cicho nadpisuje poprzedniego właściciela. Dwa ekrany przez pomyłkę dzielące jedną stałą `_POL_*`
  wywalają się głośno, zanim ktokolwiek zobaczy podwójne okno w produkcji.

**Kiedy trzeba wyrejestrować:** ekran/dialog o życiu krótszym niż aplikacja (np. `KreatorFakturyDialog` i dialogi
otwierane wielokrotnie w tej samej sesji, z tymi samymi stałymi `_POL_*`) MUSI wywołać `router.wyrejestruj(id_polecenia)`
dla każdego swojego id przy zamknięciu (`self.finished` w przypadku kreatora) — inaczej ponowne otwarcie rzuci `ValueError` przy próbie ponownej
rejestracji tych samych id. Ekrany, które żyją tak długo jak `OknoGlowne` (wszystkie pozostałe —
konstruowane raz, chowane/pokazywane przez `QStackedWidget`, nigdy nie niszczone), nie wyrejestrowują
się nigdy.

**Nowy ekran, który wysyła polecenie do `watek.wykonaj(id, ...)`, MUSI zarejestrować `id` w
`router_bledow` w swoim konstruktorze** — inaczej błąd tego polecenia trafi do `OknoGlowne` jako
odbiorcy ostatniej instancji zamiast do tego ekranu (nadal dokładnie jedno okno, ale bez lokalnej
reakcji ekranu — np. odblokowania przycisku). Testy tego wzorca (trzy scenariusze: błąd na
otwartym ekranie, błąd bez właściciela, błąd ekranu A gdy widoczny jest ekran B — w każdym
dokładnie jedno okno, liczone przez podmianę `QMessageBox.exec`) — `src/tests/test_gui_router_bledow.py`.

## Powłoka i podmiot: `kontekst_powloki`

Program pracuje w imieniu podmiotu (`entity_id`, czyli NIP z `config.toml [firma] nip`).
Lista w nagłówku pokazuje otwartą firmę i pozostałe podmioty z rejestru (w oknie zdalnym z rejestru serwera).
Wybór innej firmy otwiera nowe okno na jej bazie (`przelaczanie.PrzelacznikPodmiotu`). Przy jednym podmiocie lista ma jedną pozycję.

**Zasada: nic w oknie nie odczytuje podmiotu z `cfg.firma_nip` na własną rękę.** Aktualny
podmiot podaje `OknoGlowne.kontekst_powloki`. Powód jest wątkowy, nie estetyczny: `cfg.firma_nip`
mówi, co stoi w pliku konfiguracji, a nie co użytkownik ma przed oczami w tej sekundzie — a te
dwie rzeczy przestają być tym samym w chwili, w której da się przełączyć podmiot.

**Zlecenia do wątku bazy wysyłaj przez `kontekst_powloki.wyslij(watek, id, polecenie, ...)`,
nie przez `watek.wykonaj(...)`.** Różnica jest jedna: `wyslij` zapamiętuje rewizję kontekstu.
Odbiorca odpowiedzi zaczyna od `if not self.kontekst_powloki.przyjmij(id_polecenia): return` i
dzięki temu odpowiedź zlecona przed przełączeniem podmiotu nie wpada na ekran, który pokazuje
już kogo innego. Bez tego program pokazałby liczby jednej firmy pod nazwą drugiej — Qt nie ma na
to żadnego mechanizmu, bo `disconnect()` nie usuwa zdarzeń już stojących w kolejce wątku
interfejsu (ten sam mechanizm opisuje `PomostZadan` w `src/tests/gui/fikstury_qt.py`).

`przyjmij()` **zużywa** jedną pozycję z kolejki zleceń danego `id_polecenia`, więc wołaj je
dokładnie raz na jedną odebraną odpowiedź — nie dwa razy „dla pewności". Pod identyfikatorem
leży kolejka rewizji, a nie jedna liczba, bo `id_polecenia` jest stałą (`"ksiega"`), a to samo
polecenie potrafi być w locie dwa razy naraz (np. dwa odświeżenia jedno po drugim). Przełączenie firmy w oknie
buduje nowe okno i jest odmawiane, dopóki jakieś zlecenie jest w toku.

`RouterBledow` zostaje bez zmian i `id_polecenia` NIE niesie numeru rewizji — gdyby niósł, po
pierwszym przełączeniu podmiotu żaden błąd nie trafiłby już do właściciela ekranu. Rewizja
mieszka w mapie wewnątrz `KontekstPowloki`, nie w identyfikatorze.

Komunikaty o pracy idą do JEDNEGO komponentu — `OknoGlowne._naglowek.status`
(`powloka.StatusSynchronizacji`, cztery stany: bezczynny / pracuje / gotowe / błąd), nie do
`statusBar()` i nie do własnego `QLabel` na ekranie.

## Przemalowanie widgetu zależnego od zaznaczenia

`QTableWidget`/`QComboBox` w Qt **nie emitują** `selectionChanged`/`currentIndexChanged`, gdy
nowe zaznaczenie jest IDENTYCZNE ze starym — wywołanie `tabela.selectRow(0)` na wierszu, który
już był zaznaczony (np. indeks 0 zostaje indeksem 0 po odświeżeniu tej samej listy), jest cichym
no-opem, nie ponownym zdarzeniem. To sam Qt, nie błąd w tym repo — ale konsekwencja jest błędem,
jeżeli ekran polega WYŁĄCZNIE na tym sygnale, żeby przemalować coś po zapisie do bazy.

**Kiedy ta reguła ma zastosowanie.** Wyłącznie tam, gdzie zaznaczenie w jednej tabeli steruje
ZAWARTOŚCIĄ innego widgetu (druga tabela, etykieta z tekstem zależnym od wybranego wiersza) — NIE
tam, gdzie handler zaznaczenia wyłącznie przełącza `enabled` przycisku. Przełączenie `enabled` jest
zawsze poprawne przy następnym wywołaniu niezależnie od tego, czy sygnał w międzyczasie się
uruchomił, bo nie ma tam nic do "zdezaktualizowania" — samo `enabled` jest przeliczane na nowo z
bieżącego zaznaczenia, nie cache'owane. Ryzykowna jest wyłącznie KASKADA: zaznacz wiersz w tabeli A
→ auto-wypełnij tabelę/etykietę B treścią WYPROWADZONĄ z tego wiersza. Z ekranów
mają dziś `gui/screens/profile_ubezpieczeniowe.py` (osoba → okres →
ulga), `lista_plac.py` (lista → pozycje) i `remanenty.py` (remanent → pozycje). Osiem sprawdzonych ekranów (Dokumenty, Bank, Kontrola, Wyliczenia,
Wysyłki, Profile podatkowe, Kontrahenci, Zamknięcia) albo nie ma takiej kaskady wcale, albo
kaskada steruje wyłącznie `enabled`, albo mutacja i zaznaczenie wzajemnie się wykluczają).

**Objaw, po którym się to poznaje: zapis do bazy jest POPRAWNY, ale ekran pokazuje stan SPRZED
zapisu — mimo że dane pod spodem już się zmieniły.** Nic nie wygląda na zepsute: nie ma wyjątku,
nie ma czerwonego komunikatu, przycisk działa, okres/wiersz nadal jest zaznaczony. Właściciel
dodający DRUGI okres/ulgę/pozycję TEJ SAMEJ, wciąż zaznaczonej encji zobaczy tabelę zależną taką,
jaka była PRZED kliknięciem — dopóki nie zmieni zaznaczenia na coś innego i z powrotem, co
wymusza pełne przeliczenie. Dowód od strony testu: sprawdzać stan WIDGETU po mutacji (`ekran.
_tabela_x.rowCount()`), nie tylko stan BAZY przez osobne połączenie — test kończący się na
asercji o bazie przepuściłby oba błędy znalezione w jako zielone.

**Naprawa (patrz `gui/screens/profile_ubezpieczeniowe.py`, `_pokaz_dane`/`_wypelnij_okresy`/
`_wypelnij_ulgi`):**

1. Funkcja przemalowująca widget zależny (np. `_wypelnij_okresy(osoba, ...)`) ma być wołana
   WPROST po każdym odświeżeniu danych z bazy — nigdy wyłącznie pośrednio, przez nadzieję, że
   `selectRow()` wywoła sygnał.
2. `_ustaw_zajety`/`_ustaw_stan_przyciskow` (wołane w `_wynik_gotowy` TUŻ PRZED przetworzeniem
   świeżej odpowiedzi) ma przełączać WYŁĄCZNIE `enabled` przycisków — nigdy nie ma wołać
   handlera, który przy okazji przemalowuje tabelę zależną z `self._profile`/`self._dane`, bo w
   tym momencie te pola są jeszcze STARE. Zrobienie tego przedwcześnie kasuje zaznaczenie, które
   właściwa funkcja odświeżająca miała za chwilę odtworzyć z NOWYCH danych.
3. Jeżeli zaznaczenie ma przetrwać odświeżenie (żeby "Dodaj kolejny…" dla tej samej encji nie
   wymagało ponownego klikania), przywracaj je PO id encji, nie po indeksie wiersza — kolejność
   z zapytania SQL potrafi się zmienić między odświeżeniami.

## Tryb zdalny: `WatekZdalny` i kopia z serwera

Który wątek dostaje okno, rozstrzyga `watek_zdalny.utworz_watek(cfg)` (wołane w `aplikacja.py` i
przy przełączeniu podmiotu w `przelaczanie.py`): config z sekcją `[zdalny]` daje `WatekZdalny`,
bez niej `WatekBazy` na lokalnej bazie. Jak sekcję wypełnić i jak przygotować serwer, opisuje
`docs/INSTALACJA-SERWERA.md` (sekcja „Okno na Windows z księgą na tym serwerze”).

`WatekZdalny` ma interfejs `WatekBazy` (`wykonaj`, `wynik_gotowy`, `blad`, `gotowy`,
`blad_startu`, ten sam `RouterBledow`), więc ekrany co do zasady nie wiedzą, w którym trybie
pracują; różnice sprawdzają przez `watek.tryb_zdalny` albo `isinstance(watek, WatekZdalny)`.
Zamiast bazy wątek otwiera kopię ksiąg z serwera (`klienci.sesja.otworz_kopie_do_odczytu`,
`[zdalny] katalog_kopii/<NIP>/kopia.sqlite3` z `kopia.meta.json` i `config-serwera.toml`) tylko do
odczytu, a każde zlecenie kieruje według list `klienci/zdalne.py`:

- odczyt lokalny: adapter liczy na kopii i na configu serwera z kopii (`watek.cfg_okna`);
- odczyt serwera i zapis: wywołanie przez łącze (`klienci.zdalny_klient.KlientZdalny`, po
  stronie serwera `eliczydlo zdalnie`);
- adapter spoza list: odmowa w oknie (`OknoError` z kodem `okno.adapter_poza_listami`), nigdy wykonanie lokalne.

**Kopia i jej stan.** Stan kopii to `stan_kopii.StanKopii` (`pobrano`, `bez_polaczenia`,
`nieaktualna`, `odswiezanie`, `przyczyna`), emitowany sygnałem `stan_kopii` i dostępny w
`watek.aktualny_stan_kopii`. Pokazuje go `powloka.PasekKopii` pod paskiem środowiska (tylko przy
`WatekZdalny`): pigułka z `stan_kopii.napis_pigulki` („Kopia z 14:05 (5 min temu)”, „Bez
połączenia, tylko do odczytu: …”, „Kopia mogła się zestarzeć, odśwież ją: …”), wiek przeliczany co
30 s, i przycisk „Odśwież kopię” (`odswiez_zadano` → `watek.odswiez_kopie()`). Ten sam stan dostaje
stopka pulpitu (`EkranPulpit.ustaw_stan_kopii`, napis z `stan_kopii.opis_zrodla`: „Źródło: kopia
ksiąg z serwera z 14:05, rok 2026.” zamiast „lokalna baza programu”). Po pobraniu kopii
na prośbę użytkownika, po udanym zapisie i po odmowie serwera „kopia nieaktualna” wątek emituje `kopia_odswiezona`. Okno przekazuje go ekranom jako `KontekstPowloki.kopia_odswiezona` i odczytuje od nowa dane pulpitu oraz ekranów faktur, kontrahentów, środków trwałych, skrzynki i inne (`OknoGlowne._odswiez_dane`). Ekrany z danymi z kopii nie czyszczą się: wybór, wpisane pola i operacja w toku zostają; ekran czyta od nowa to, co podał jako `na_odswiezenie_kopii`. Zmiana podmiotu czyści ekran jak dotąd.

**Zapis.** Wątek wysyła z zapisem znacznik kopii, na której użytkownik zdecydował; serwer z
nowszymi danymi odmawia (`kopia_nieaktualna`), a wątek pobiera nową kopię. Po udanym zapisie wątek
najpierw pobiera nową kopię, a dopiero potem emituje `wynik_gotowy`, więc ekran czytający dane po
zapisie widzi jego skutek. Gdy odświeżenie po zapisie się nie uda, wynik i tak idzie do ekranu, a
pigułka mówi „Kopia mogła się zestarzeć, odśwież ją: …”, a powód („Zapis się udał, ale kopii nie udało się odświeżyć: …”) jest w jej podpowiedzi.

**Potwierdzenia.** Zapisy z `zdalne.WYMAGAJA_POTWIERDZENIA` (m.in. wystawienie i korekta faktury, wysyłka JPK_V7M i JPK_V7K, e-maile do kontrahenta, zamknięcia, anulowania, usunięcia i storna; pełna lista w
`klienci/zdalne.py`) wątek wysyła
z `potwierdzenie: true` wyłącznie wtedy, gdy ekran owinął polecenie w `potwierdzone(...)` po
odpowiedzi użytkownika w dialogu. Ekrany robią to przez `potwierdzone_w_dialogu(watek, polecenie)`,
które w trybie lokalnym oddaje polecenie bez zmian. Bez owinięcia wątek odmawia
(kod `okno.brak_potwierdzenia`), zanim cokolwiek wyśle; sam potwierdzenia nigdy nie ustawia.

**Bez połączenia.** Okno wstaje z zapisanej kopii z `bez_polaczenia = True` i odmawia zapisów
(kod `okno.tylko_do_odczytu`, „Nic nie zostało wysłane”); „Odśwież kopię” próbuje wrócić do pracy
z serwerem. Bez połączenia i bez zapisanej kopii start kończy się `blad_startu`
(kod `okno.start_zdalny`) i ekranem awaryjnym z przyczyną. Odczyty z `zdalne.ODCZYTY_SERWERA`
bez połączenia kończą się w wątku odmową z kodem `okno.brak_polaczenia` bez próby łączenia; o braku połączenia
mówi jeden komunikat, pasek kopii, a ekrany Centrum systemu z danymi serwera (Podmioty, Ustawienia
firmy, Backup, Diagnostyka) pokazują zamiast okna błędu banner „Wymaga połączenia z serwerem”
(`bez_polaczenia.BannerBezPolaczenia`), zdejmowany przy pierwszym udanym odczycie.

**Skrzynka bez połączenia.** Skrzynka stoi na `ODCZYTY_SERWERA` tylko dlatego, że certyfikat KSeF leży w
sekretach serwera. Gdy odczyt kończy się `okno.brak_polaczenia`, ekran nie pokazuje okna błędu ani stanu 5, tylko
wywołuje `klienci.polecenia.pobierz_skrzynke_pracy_z_kopii` (`ODCZYTY_LOKALNE`): pozycje z kopii bez certyfikatu i bez korekty art. 89b (termin jej faktury zakupu jest w XML na serwerze),
a w pasie źródeł zdanie „Certyfikat KSeF nie został sprawdzony”. Po „Odśwież kopię” okno odświeża skrzynkę
i znowu czyta serwer.

**Pulpit bez połączenia** tak samo wywołuje `pobierz_dane_pulpitu_z_kopii` (`ODCZYTY_LOKALNE`). Zaległości VAT,
których XML zakupu nie ma na tym komputerze, idą do „nie sprawdzono” z powodem, a nie do kwoty, bo K_46 wymaga pliku.

**Pozostałe odczyty bez połączenia** (ile odłożyć, płatności, wyliczenia, wysyłki, zamknięcia, prognoza gotówki,
SME) pokazują `BannerBezPolaczenia` zamiast okna błędu i czyszczą wynik, bo nieznany stan nie może wyglądać jak zero.
Zapisy zostają oknem błędu, bo odpowiadają na czynność użytkownika. Podatki tego banera nie mają: ekran miesza
odczyty z zapisami bez mapy, więc błąd połączenia tam zostaje oknem.

**Wyjątki łącza** przechodzą do ekranów bez tłumaczenia, jak wyjątki domenowe w trybie lokalnym:
`OknoError` z kodem `okno.brak_polaczenia` (nic nie zmieniono), `WynikNierozstrzygniety` (zapis wysłany, wyniku brak)
i `OdmowaSerweraError`. Po `WynikNierozstrzygniety` nic nie jest ponawiane samo: kreator faktury
zostawia formularz, wyłącza „Wystaw fakturę”, pokazuje „NIE WIADOMO, czy serwer wystawił tę
fakturę…” i przycisk „Sprawdź stan polecenia”, który woła `watek.sprawdz_stan_polecenia` (operacja
`stan` wykonawcy, odpowiedź sygnałem `stan_polecenia`: `brak`, `w_toku`, `przerwane` albo `zakonczone`).
`przerwane` znaczy, że proces serwera padł po rezerwacji: „Wystaw fakturę” zostaje wyłączone, przycisk pytania znika,
kopia się odświeża, a okno pokazuje, żeby sprawdzić listę faktur i próby KSeF przed ponownym wystawieniem.
Gdy `zakonczone` niesie wpis `faktura_odrzucona_ksef`, kreator czyta ten wpis z kopii i robi to
samo co po `FakturaOdrzuconaError` z wystawienia: okno odmowy z tym samym tekstem
(`FakturaOdrzuconaError.z_odmowy`), formularz zostaje, „Wystaw fakturę” znowu aktywne.

**Pliki.** Plik wskazany na laptopie ekran przekazuje jako `PlikZLaptopa`; wątek wysyła jego bajty,
nigdy ścieżkę laptopa (błąd odczytu: `OknoError` z kodem `okno.plik_z_laptopa`). Zlecenie, którego
okno zdalne nie umie przesłać, kończy się odmową z kodem `okno.nieobslugiwane_zdalnie`. Pliki z serwera trafiają do katalogu
podręcznego `katalog_kopii/_pobrane/` (`watek.pobierz_plik`, sygnały `plik_pobrany`/`plik_blad`).
Plik wyniku zapisu (eksport, wydruk, JPK, UPO, KEDU, XML PIT-36L i PIT-36, PDF po próbie KSeF) komunikat
ekranu podaje przez `pliki_zdalne.opis_pliku`: lokalnie pełną ścieżką, w trybie zdalnym samą nazwą
z dopiskiem „na serwerze”; pobiera go przycisk obok (`PanelPlikowSerwera`, `PrzyciskPlikuSerwera`).

**Środowisko KSeF** w oknie zdalnym startuje z configu serwera i żyje do zamknięcia okna
(`StanAplikacji(srodowisko_tylko_w_sesji=True)`): nie czyta i nie zapisuje `QSettings` laptopa.

Testy trybu zdalnego jadą na udawanym łączu `tests/udawane_lacze_zdalne.py` (baza w katalogu
tymczasowym, ten sam kodek i te same listy co wykonawca, bez `ssh`); zrzuty ekranu tego trybu robi
`scripts/zrzuty_gui_zdalne.py`.

## Struktura modułu

| Plik | Rola |
|---|---|
| `__main__.py` | Entrypoint `python -m eliczydlo.gui` / `pythonw.exe -m eliczydlo.gui` |
| `aplikacja.py` | Bootstrap: log + excepthook, wczytanie configu, wątek bazy, okno główne/ekran awaryjny |
| `logowanie.py` | Log plikowy z rotacją + `sys.excepthook` |
| `dialogi.py` | Okna komunikatów — błąd domenowy i błąd krytyczny |
| `ekran_awaryjny.py` | Ekran awaryjny startu z rozpoznaną przyczyną i krokami: "baza niedostępna" (kroki odtworzenia), "brak ustawień" (brak config.toml, dwie drogi), "błąd w config.toml" (popraw plik, bazy nie ruszać) |
| `watek_bazy.py` | Jedyny wątek dotykający bazy SQLite |
| `watek_zdalny.py`, `stan_kopii.py`, `pliki_zdalne.py`, `bez_polaczenia.py` | Tryb zdalny: wątek na kopii z serwera, stan kopii dla `powloka.PasekKopii` i stopki pulpitu, pobieranie plików serwera, banner ekranów z danymi serwera bez połączenia (rozpoznaje brak połączenia po kodzie `okno.brak_polaczenia`, nie po samej klasie błędu) — patrz "Tryb zdalny" wyżej |
| `router_bledow.py` | Jedyny odbiorca `watek_bazy.WatekBazy.blad` — patrz "Wzorzec błędów" wyżej |
| `okno_glowne.py`, `pasek_srodowiska.py`, `stan_aplikacji.py` | Szkielet i nawigacja |
| `styl.py` + `styl.qss` | Design system: `styl.py` trzyma WARTOŚCI tokenów, `.qss` — STRUKTURĘ arkusza. Jedyne miejsce, gdzie wolno napisać kolor |
| `powloka.py` | Nagłówek: `WyborPodmiotu`, `StatusSynchronizacji`, `NaglowekAplikacji` |
| `kontekst_powloki.py` | Aktualny podmiot + rewizja unieważniająca zaległe odpowiedzi — patrz "Powłoka i podmiot" wyżej |
| `model_ksiegi.py` | Model tabeli księgi |
| `dialogi_faktury.py`, `kreator_faktury.py`, `model_faktur.py` | Ekran faktur sprzedaży |
| `polecenia.py` | Reeksport `klienci.polecenia` (adaptery wszystkich ekranów) |

Test architektury (kierunek zależności `gui` → domena, nigdy odwrotnie) — patrz `src/tests/`.
