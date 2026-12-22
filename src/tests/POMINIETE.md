# Testy pomijane w domyślnym biegu

`src/pyproject.toml` ma w `[tool.pytest.ini_options]`:

```toml
addopts = "-m \"not ksef_test and not rclone_test and not siec_test\""
```

Przez to **dziesięć** testów nie startuje przy zwykłym `pytest`. To nie są
testy porzucone ani zepsute — każdy z nich uderza w prawdziwą, cudzą
usługę, więc jego wynik zależy od czegoś, czego to repo nie kontroluje
(dostępność serwera MF, konto Google, stan cudzych danych w środowisku
testowym KSeF). Domyślny bieg ma być deterministyczny i offline; te testy
są dowodem, którego mock nie zastąpi, i dlatego mają własny wyzwalacz.

Ten plik istnieje po to, żeby „pominięty" nie zaczęło z czasem znaczyć
„zapomniany". Kolumna **warunek wydania** mówi, kiedy uruchomienie
przestaje być opcjonalne.

Pełną, aktualną listę odznaczonych testów zawsze można odtworzyć:

```
cd src && ./.venv/Scripts/python.exe -m pytest -m "ksef_test or rclone_test or siec_test" --collect-only -q
```

## Blokada sieci — to NIE jest kolejny marker

Trzy markery wyżej odznaczają testy, które mają świadomie wychodzić na
prawdziwą sieć. Ale sam fakt bycia bez markera nie wystarczał, żeby test
zostawił sieć w spokoju — znaleziono testy, które bez żadnego markera i
bez świadomej decyzji wołały prawdziwe `https://wykazpodatnikowvat.mf.gov.pl`
wewnątrz domyślnego biegu (m.in. przez `faktury.wystaw()`, który przy
każdym wystawieniu faktury sprawdza białą listę VAT nabywcy).

Od teraz `tests/conftest.py` (fixture `_zablokuj_siec_httpx`, autouse)
podmienia transport `httpx` w **każdym** teście bez markera
`ksef_test`/`siec_test`/`rclone_test`: każda próba realnego wyjścia w
sieć kończy się `httpx.ConnectError` z komunikatem tłumaczącym, co
zrobić (podstawić `httpx.MockTransport` / wstrzyknąć `client=`, albo —
jeśli test naprawdę ma sprawdzać integrację z zewnętrznym serwerem —
oznaczyć go jednym z trzech markerów i dopisać do tabeli w tym pliku).
Wyjątek dziedziczy po `httpx.ConnectError` (czyli po `httpx.HTTPError`)
CELOWO — kod produkcyjny, który już łapie awarie sieci (np.
`kontrahenci.bialalista.sprawdz()`, zasada „weryfikacja ostrzega, nigdy
nie blokuje"), ma dostać z blokady dokładnie to, czego by się spodziewał
po prawdziwej awarii `wykazpodatnikowvat.mf.gov.pl` — nie inny gatunek wyjątku,
którego nie łapie.

Test, który jawnie podstawia własny transport (`httpx.MockTransport`,
tak jak większość testów tego repo), tej blokady w ogóle nie mija — nie
dotyka jej i działa bez zmian. Dowód, że blokada gryzie, jest w
`tests/test_siec_zablokowana.py`.

**Znane miejsce, które NADAL cichcem próbuje wyjść na sieć** (blokada je
łapie i zamienia w nieszkodliwe ostrzeżenie zamiast realnego zapytania,
ale źródło jest w kodzie produkcyjnym i czeka na poprawkę): `faktury.
wystaw()` (`src/eliczydlo/faktury/wystaw.py:213`) woła `bialalista.
sprawdz(dane.nabywca.nip, na_dzien=dane.data_wystawienia)` BEZ parametru
`client=` do wstrzyknięcia atrapy — w przeciwieństwie do wywołań `ksef_
auth.uwierzytelnij(..., client=http)` kawałek niżej w tym samym pliku,
które taki parametr mają. Skutek: każdy test wołający `wystaw()` bez
mockowania samego `bialalista.sprawdz`/`kontrahenci.bialalista.sprawdz`
realnie próbuje połączyć się z `wykazpodatnikowvat.mf.gov.pl` — dziś nieszkodliwie
(dzięki tej blokadzie i łagodnej obsłudze błędu w `bialalista.sprawdz`),
ale przed tą zmianą leciało to naprawdę, z każdym biegiem bramki.
Właściwa naprawa to dodanie `client: httpx.Client | None = None` do
`wystaw()` i przekazanie go do `bialalista.sprawdz(..., client=client)`
— to osobna zmiana w `faktury/wystaw.py`.

## Tabela

| test | marker | co uderza | dlaczego nie w domyślnym biegu | warunek wydania | jak uruchomić |
|---|---|---|---|---|---|
| `tests/test_ksef_e2e.py::test_uwierzytelnienie_prawdziwe_na_api_test` | `ksef_test` | `api-test.ksef.mf.gov.pl` — pełny łańcuch XAdES, self-signed certyfikat testowy (fallback z `ksef/auth.py`, dozwolony wyłącznie na środowisku `test`) | Wymaga sieci i żywego środowiska testowego MF, które — jak zapisano w docstringu testu — bywa niestabilne. Bieg offline nie miałby jak go wykonać | Przed KAŻDYM wydaniem dotykającym `ksef/auth.py`, `core/sekrety.py` albo podbicia `signxml`/`cryptography` — podpis XAdES to miejsce, gdzie zmiana biblioteki psuje się cicho i dopiero na serwerze MF | `cd src && ./.venv/Scripts/python.exe -m pytest -m ksef_test tests/test_ksef_e2e.py -v -s` |
| `tests/test_ksef_e2e.py::test_pull_pobiera_fakture_z_danych_testowych_i_jest_idempotentny` | `ksef_test` | `api-test.ksef.mf.gov.pl` — zakłada dane testowe skryptem `scripts/ksef_testdata.py` (osoby nabywcy i fikcyjnego sprzedawcy przez `POST /testdata/person`, faktura FA(3) łańcuchem `ksef.auth` i `ksef.wyslij`), potem `ksef pull` dwa razy pod rząd (kontrola idempotencji) | Zapisuje dane do cudzego systemu testowego, więc nie może lecieć przy każdym `pytest`; wymaga sieci i żywego api-test. Środowisko TE nie jest izolowane między integratorami, więc lista wyników jest z natury niepowtarzalna | Przed wydaniem dotykającym `ksef/pull.py`, `ksef/auth.py` albo schematu tabel pobranych faktur. Ręcznego przygotowania danych nie ma: test sam zakłada osoby i fakturę, a numer KSeF bierze z odpowiedzi skryptu | `cd src && ./.venv/Scripts/python.exe -m pytest -m ksef_test tests/test_ksef_e2e.py -v -s` |
| `tests/test_faktury_wystaw_e2e_ksef_test.py::test_realny_e2e_wystawienie_i_wysylka_do_ksef_test` | `ksef_test` | `api-test.ksef.mf.gov.pl` — WYSTAWIENIE faktury FA(3) na testowy NIP sprzedawcy przez produkcyjną ścieżkę `faktury.wystaw.wystaw()`, odbiór numeru KSeF, próba odbioru UPO | Zapisuje coś do cudzego systemu, więc nie może lecieć przy każdym `pytest`. Wymaga sieci i żywego api-test | Przed KAŻDYM wydaniem dotykającym `faktury/fa3.py`, `faktury/wystaw.py`, `ksef/wyslij.py` albo schematów w `eliczydlo/core/schematy_xsd/`. To jedyny dowód, że wygenerowany XML przechodzi walidację po stronie MF, a nie tylko naszą | `cd src && ./.venv/Scripts/python.exe -m pytest -m ksef_test tests/test_faktury_wystaw_e2e_ksef_test.py -v -s` |
| `tests/test_gui_faktury_e2e_ksef_test.py::test_realny_e2e_wystawienie_z_gui_polecenia_do_ksef_test` | `ksef_test` | `api-test.ksef.mf.gov.pl` — ta sama wysyłka, ale przez `gui.polecenia.wystaw_fakture`, czyli ścieżkę, którą wywołuje kreator faktury z okna | Jw. — wystawia prawdziwą fakturę testową w systemie MF | Przed wydaniem dotykającym `gui/polecenia.py`, `gui/kreator_faktury.py` albo `uslugi/faktury.py`. Pilnuje, żeby GUI nie dorobiło się własnej, drugiej ścieżki wystawiania obok CLI | `cd src && ./.venv/Scripts/python.exe -m pytest -m ksef_test tests/test_gui_faktury_e2e_ksef_test.py -v -s` |
| `tests/test_kontrahenci_bialalista.py::test_realny_e2e_wlasny_nip_niezarejestrowany_na_biale_liste` | `siec_test` | `wykazpodatnikowvat.mf.gov.pl` (biała lista podatników VAT) — zapytanie o testowy NIP `1122003017` | Wymaga sieci; wynik zależy od stanu rejestru VAT po stronie MF, więc nie jest deterministyczny | Przed wydaniem dotykającym `kontrahenci/bialalista.py`. Test zakłada status inny niż `Czynny`; gdyby ten NIP został zarejestrowany jako VAT czynny, asercja przestaje odpowiadać rzeczywistości i test trzeba zaktualizować, a nie wyciszyć | `cd src && ./.venv/Scripts/python.exe -m pytest -m siec_test tests/test_kontrahenci_bialalista.py -v -s` |
| `tests/test_kontrahenci_bialalista.py::test_realny_e2e_nieprawidlowy_nip_format` | `siec_test` | `wykazpodatnikowvat.mf.gov.pl` — zapytanie o NIP `1234567890` o błędnej sumie kontrolnej | Jw. Sprawdza kontrakt na błąd, a nie na dane, ale i tak potrzebuje żywego API | Przed wydaniem dotykającym `kontrahenci/bialalista.py` — pilnuje zasady „weryfikacja OSTRZEGA, nigdy nie BLOKUJE": błąd 4xx z API nie ma prawa zamienić się w wyjątek przerywający wystawianie faktury | `cd src && ./.venv/Scripts/python.exe -m pytest -m siec_test tests/test_kontrahenci_bialalista.py -v -s` |
| `tests/test_kontrahenci_gus.py::test_realne_srodowisko_testowe_gus_odpowiada_bez_bledu` | `siec_test` | `wyszukiwarkaregontest.stat.gov.pl` (GUS REGON BIR1, środowisko testowe) — logowanie kluczem publicznym, `DaneSzukajPodmioty` po testowym NIP-ie `1122003017`, `Wyloguj` | Wymaga sieci i żywej usługi GUS; czy zawartość rejestru zna ten NIP, jest niepewne, więc twarda asercja dotyczy tylko braku błędu po całej drodze | Przed wydaniem dotykającym `kontrahenci/gus.py` — pilnuje kontraktu SOAP 1.2 (WS-Addressing, MTOM w odpowiedzi), który GUS zmieniał historycznie bez ostrzeżenia | `cd src && ./.venv/Scripts/python.exe -m pytest -m siec_test tests/test_kontrahenci_gus.py -v -s` |
| `tests/test_kontrahenci_vies.py::test_realny_numer_dokumentacji_vies` | `siec_test` | `ec.europa.eu` (REST VIES) — zapytanie o numer `IE6388047V`, przykład z dokumentacji VIES | Wymaga sieci; VIES potrafi odpowiadać 404 przy blokadzie adresu IP po zbyt częstych zapytaniach, więc bieg bywa czerwony z powodów leżących po stronie usługi | Przed wydaniem dotykającym `kontrahenci/vies.py` — pilnuje kontraktu REST `check-vat-number` (`valid`/`requestIdentifier`, pytający z NIP-em firmy) | `cd src && ./.venv/Scripts/python.exe -m pytest -m siec_test tests/test_kontrahenci_vies.py -v -s` |
| `tests/test_core_backup.py::test_wyslij_do_celow_prawdziwy_rclone_round_trip` | `rclone_test` | Lokalny `rclone` + prawdziwe konto Google Drive, podkatalog `_test` na remote typu `crypt`; sprząta po sobie (`rclone purge`) | Wymaga sieci, konta Google i ręcznie skonfigurowanego remote'a. Bez konfiguracji test **sam się pomija** (`pytest.skip` z komunikatem) zamiast przechodzić na zielono udając wysyłkę | Przed KAŻDYM wydaniem dotykającym `core/backup.py` — backup to jedyne zabezpieczenie księgi przed utratą danych, a jego zepsucie nie daje żadnego objawu aż do dnia, w którym kopia jest potrzebna. Uruchomić też po podbiciu wersji `rclone` | `cd src && ./.venv/Scripts/python.exe -m pytest -m rclone_test tests/test_core_backup.py -v -s` |
| `tests/test_edeklaracje_bramka.py::test_realny_wsdl_bramki_testowej_ma_operacje_ze_specyfikacji` | `siec_test` | `test-bramka.edeklaracje.gov.pl` (bramka e-Deklaracji, środowisko testowe) — wyłącznie GET `?wsdl`, nic nie jest wysyłane | Wymaga sieci; wynik zależy od dostępności cudzej bramki | Przed wydaniem dotykającym `edeklaracje/bramka.py`: sprawdza, że WSDL nadal ma operacje i `soapAction` ze Specyfikacji We-Wy v2.4 | `cd src && ./.venv/Scripts/python.exe -m pytest -m siec_test tests/test_edeklaracje_bramka.py -v -s` |
| `tests/test_kursy_nbp.py::test_realne_api_nbp_ustalona_tabela_historyczna` | `siec_test` | `api.nbp.pl` (kursy średnie, tabela A) — zapytanie o tabelę 232/A/NBP/2026, historyczną i przez NBP niezmienną (EUR 4,4732) | Wymaga sieci; test celuje w tabelę historyczną właśnie dlatego, że kursy bieżące zależą od dzisiejszej publikacji NBP i nie są deterministyczne | Przed wydaniem dotykającym `kursy/nbp.py` — jedyny dowód, że moduł czyta prawdziwy kształt odpowiedzi api.nbp.pl (Decimal, numer tabeli, data publikacji, schodzenie do dnia roboczego) | `cd src && ./.venv/Scripts/python.exe -m pytest -m siec_test tests/test_kursy_nbp.py -v -s` |
| `tests/test_mail_siec_test.py::test_polaczenie_z_serwerem_poczty_z_configu` | `siec_test` | Serwer SMTP z `config.toml [mail]` (`host:port`, STARTTLS albo SSL według `bezpieczenstwo`) — tylko EHLO i koniec sesji; nic nie jest wysyłane, do konta NIE loguje się | Wymaga sieci i serwera poczty z configu; bez sekcji `[mail]` albo z przykładową domeną `.example` test sam się pomija. Logowanie i treść listu sprawdza `tests/test_mail.py` na atrapie transportu | Przed wydaniem dotykającym `uslugi/mail.py` albo `core/sekrety.py` (`wczytaj_haslo_smtp`) — jedyny dowód, że host, port i tryb szyfrowania z configu da się połączyć w całość | `cd src && ./.venv/Scripts/python.exe -m pytest -m siec_test tests/test_mail_siec_test.py -v -s` |
| `tests/test_ksef_certyfikaty_e2e.py::test_wniosek_o_certyfikat_authentication_konczy_plikiem_p12` | `ksef_test` | `api-test.ksef.mf.gov.pl` — pełna droga wejścia do KSeF bez pliku .p12: self-signed fallback uwierzytelnia program na losowym syntetycznym NIP, program składa wniosek o certyfikat Authentication (`POST /certificates/enrollments`), czeka na wystawienie, pobiera certyfikat i zapisuje `ksef-test.p12`; kolejne uwierzytelnienie biegnie już z tego pliku | Zapisuje wniosek w cudzym systemie testowym i zużywa limit wniosków tego podmiotu; wymaga sieci i żywego api-test | Przed wydaniem dotykającym `ksef/certyfikaty.py` albo zapisu `.p12` w `core/sekrety.py` — to jedyny dowód, że wniosek przechodzi po stronie MF i że plik czytany przez `ksef.auth` nadaje się do logowania | `cd src && ./.venv/Scripts/python.exe -m pytest -m ksef_test tests/test_ksef_certyfikaty_e2e.py -v -s` |
| `tests/test_ksef_certyfikaty_e2e.py::test_wniosek_o_certyfikat_offline_konczy_plikiem_offline_p12` | `ksef_test` | jw., ale typ Offline (podpis KOD II przy fakturach offline24): plik trafia do `ksef-offline-test.p12`, a plik logowania nie powstaje | Jw. | Przed wydaniem dotykającym ścieżki pliku offline (`certyfikaty.nazwa_pliku_p12`) albo przyszłego podpisu KOD II | `cd src && ./.venv/Scripts/python.exe -m pytest -m ksef_test tests/test_ksef_certyfikaty_e2e.py -v -s` |

## Warunki wstępne

**`ksef_test`** — nic do ustawienia. Testy czytają prawdziwy `config.toml`
repo (NIP, `base_url` środowiska `test`, katalog XSD), ale bazę i katalogi
wyjściowe przestawiają na `tmp_path`; certyfikatu nie trzeba wgrywać, bo na
środowisku `test` `ksef/auth.py` schodzi na self-signed. Dane testowe (osoby
na TE i faktura do pobrania) zakłada sam test skryptem `scripts/ksef_testdata.py`.
Potrzebna jest wyłącznie sieć i działające `api-test.ksef.mf.gov.pl`.

**`siec_test`** — nic do ustawienia poza siecią. Zapytania do
`wykazpodatnikowvat.mf.gov.pl` i `api.nbp.pl` są anonimowe. Test SMTP czyta
`config.toml [mail]`; bez tej sekcji albo z przykładową domeną `.example`
pomija się sam, z prawdziwym serwerem łączy się tylko na powitanie (EHLO).

**`rclone_test`** — wymaga remote'a `crypt` skonfigurowanego ręcznie wg
`src/eliczydlo/core/README.md` (sekcja „Konfiguracja crypt") i wpisu
`[backup] rclone_remote_crypt` w `config.toml`. Bez tego test się pomija.

## Wszystko naraz

```
cd src && ./.venv/Scripts/python.exe -m pytest -m "ksef_test or rclone_test or siec_test" -v -s
```

Bieg trwa dłużej niż domyślny i potrafi paść z powodu leżącego serwera MF,
nie z powodu kodu — dlatego jego wynik czyta się z komunikatem, a nie
samym kolorem.

## Czego tu nie ma

Żaden z tych testów nie dotyka produkcyjnej `dane/eliczydlo.db` ani
`20_BIEZACE/`. Każdy pracuje na `tmp_path`, a `core.db`
(`_czy_bezpiecznie_pod_pytest`) wymusza to niezależnie od konfiguracji
testu. Nie ma też wśród nich żadnego testu uderzającego w **produkcyjne**
KSeF (`ksef-test` to środowisko testowe MF) — takiego testu w tym repo nie
ma i nie powinno powstać.
