# `ksef`

Auth (challenge → XAdES-BES → token sesyjny), pull faktur zakupowych, push FA(3), UPO, tryb
offline24. Uwierzytelnianie i pobieranie (`auth.py`, `pull.py`) jest
zweryfikowane na żywym `api-test.ksef.mf.gov.pl`. Wysyłka
(`wyslij.py`) i dosyłka faktur offline24 (`dosylka.py`) też
(patrz sekcje niżej). Jedyny pozostały brak to KOD II (certyfikat offline KSeF) — patrz
`faktury/README.md`, sekcja "Blokady".

## Dosyłka faktur offline24

`python -m eliczydlo ksef dosylka [--srodowisko test|prod]` — mitygacja ryzyka nr 3 planu (awaria
KSeF w dniu wystawienia). Znajduje wszystkie `faktura_sprzedazy` ze `status='offline'`, wysyła
DOKŁADNIE ten sam plik XML, który powstał przy `faktury wystaw --tryb offline` (bez ponownego
budowania faktury — treść offline nie może się zmienić między wystawieniem a dosłaniem), aktualizuje
status/numer KSeF/UPO. Operuje bezpośrednio na SQL `faktura_sprzedazy`, tak jak `pull.py` operuje na
`faktura_zakupu` — bez importu modułu `faktury`.

Po udanej dosyłce CLI (`eliczydlo.__main__._polecenie_ksef_dosylka`) uzupełnia kolumnę 3 (nr KSeF)
odpowiadającego wpisu KPIR przez `kpir.zamkniecie.uzupelnij_nr_ksef` — działa niezależnie od tego,
czy miesiąc jest już zamknięty (dowód: `tests/test_integracja_faktury_kpir.py`, scenariusz z
zamkniętym miesiącem). Testy: `tests/test_ksef_dosylka.py` (mock).

## Przerwana wysyłka: otwarta próba i wyjście z niej (`proba.py`, `rozstrzygnij.py`)

Przed każdym żądaniem wysyłkowym powstaje wiersz `proba_wysylki_ksef` (migracja 0014),
zatwierdzony PRZED wyjściem do sieci. Wiersz bez `zakonczono_ts` znaczy „wyszliśmy do KSeF i nie
wiemy, co się stało" — i blokuje kolejną wysyłkę tej faktury. Blokują ją OBIE ścieżki:
`faktury.wystaw` (online) i `ksef.dosylka` (offline24), przez wspólną straż
`ksef.proba.odmow_gdy_otwarta`. Dosyłka sprawdza całą partię PRZED uwierzytelnieniem, więc
odmowa nigdy nie zostawia części faktur wysłanej.

Wyjście z tego stanu to trzy polecenia:

```
python -m eliczydlo ksef proby                       # co jest zablokowane i dlaczego
python -m eliczydlo ksef rozstrzygnij --proba ID     # zapytaj KSeF o rzeczywisty stan
python -m eliczydlo ksef rozstrzygnij-recznie --proba ID \
    (--doszla --nr-ksef NUMER | --nie-doszla) --potwierdzam --uzasadnienie "..."
```

- **`rozstrzygnij`** pyta `POST /invoices/query/metadata` z `subjectType=Subject1` (podmiot 1 =
  sprzedawca, czyli my — `pull` używa `Subject2`, bo tam chodzi o zakupy), w oknie ±48 h wokół
  `rozpoczeto_ts`, po `dateType=Invoicing`. Naszą fakturę rozpoznaje po `invoiceNumber` (numer
  własny, `P_2` w FA(3), czyli `faktura_sprzedazy.numer`) plus `seller.nip`, gdy KSeF go zwraca.
  Trzy wyniki: **doszła** (zamyka próbę, ustawia `status='przyjeta'` i `nr_ksef` w jednej
  transakcji, uzupełnia kolumnę 3 KPIR), **nie doszła** (zamyka próbę jako `blad` — faktura
  odblokowana do ponownej wysyłki), **nierozstrzygnięte** (NIC nie zapisuje).
  Każda wątpliwość — niedostępny KSeF, odrzucone zapytanie, próba młodsza niż 30 minut — daje
  „nierozstrzygnięte", nigdy „nie doszła": błędne „nie doszła" produkuje duplikat w rejestrze
  krajowym, czyli dokładnie to, przed czym broni cały mechanizm. UPO nie jest przy tym pobierane —
  rozstrzygnięcie ustala numer KSeF, nie dokument UPO.
- **`rozstrzygnij-recznie`** zapisuje to, co człowiek zastał w aplikacji KSeF — droga awaryjna na
  wypadek niedostępnego KSeF przy napiętym terminie. Wymaga jawnego `--potwierdzam` i
  `--uzasadnienie`. W dzienniku zdarzeń ląduje jako osobna operacja
  `faktura_proba_rozstrzygnieta_recznie` (automatyczna to `faktura_proba_rozstrzygnieta`), z polem
  `sposob: "reczny"` — decyzja człowieka jest odróżnialna od ustalenia programu.

Testy: `tests/test_ksef_rozstrzygnij.py`.

### Stronicowanie (`hasMore`) przy zapytaniu o metadane

`pull._zapytaj_metadane` i `rozstrzygnij._zapytaj_o_nasze_faktury` pytają KSeF stronami
(`pageOffset`/`pageSize`) i idą po kolejne strony, dopóki odpowiedź niesie `hasMore: true`.
Implementacja była poprawna od / ale bez testu ćwiczącego więcej niż jedną stronę — luka
zamknięta testami `test_pull_scala_faktury_z_wielu_stron_odpowiedzi`
(`tests/test_ksef_pull.py`) i `test_zapytaj_o_nasze_faktury_scala_wyniki_z_wielu_stron`
(`tests/test_ksef_rozstrzygnij.py`): obie sprawdzają, że druga strona jest w ogóle poproszona i że
wynik ze WSZYSTKICH stron trafia do jednego, sklejonego rezultatu.

### Wiele otwartych prób na jedną fakturę

Przy normalnej pracy nie powinno się to zdarzyć — `ksef.proba.odmow_gdy_otwarta` blokuje drugą
wysyłkę, dopóki pierwsza otwarta próba tej samej faktury nie zostanie zamknięta. Ale
`otwarta_proba`/`odmow_gdy_otwarta` patrzą tylko na NAJNOWSZĄ nierozstrzygniętą próbę
(`ORDER BY id DESC LIMIT 1`) — więc gdyby w bazie z jakiegoś powodu (ręczny SQL, stan sprzed
naprawy błędu) istniały DWIE otwarte próby na tę samą fakturę, blokada nadal działa (zawsze
znajdzie tę najnowszą), ale samo ROZSTRZYGANIE nie sprawdzało dotąd, czy próba, którą się właśnie
zamyka, ma siostrzaną otwartą próbę — a to jest realna ścieżka do dwóch RÓŻNYCH numerów KSeF na tej
samej fakturze: rozstrzygnięcie próby A zapisuje `nr_ksef=X`, rozstrzygnięcie próby B (dla tej samej
faktury) nadpisywałoby go cicho numerem Y, gdyby akurat znalazło inny wynik.

Dwie poprawki w `rozstrzygnij.py`, obie „program ma odmawiać, gdy nie wie, a nie zgadywać":

1. **`_zamknij`** odmawia (`RozstrzygnijError`) zapisania numeru KSeF, jeżeli faktura ma już
   zapisany numer RÓŻNY od tego, który to rozstrzygnięcie właśnie chce zapisać. Ten sam numer
   (powtórne potwierdzenie tej samej prawdy) jest dozwolony i idempotentny — straż łapie
   ROZBIEŻNOŚĆ, nie każdy drugi zapis. Test: `test_druga_otwarta_proba_z_innym_numerem_ksef_jest_odrzucana`
   / `test_druga_otwarta_proba_z_tym_samym_numerem_ksef_jest_idempotentna`.
2. **`_dopasuj`** (dopasowanie faktury w odpowiedzi KSeF po `invoiceNumber`+NIP) zwracał kiedyś
   pierwsze trafienie z brzegu — gdyby KSeF zwrócił WIĘCEJ NIŻ JEDNO dopasowanie (co samo w sobie
   wyglądałoby na duplikat w rejestrze krajowym), program cicho wybierałby jedno z nich zamiast to
   zgłosić. Teraz więcej niż jedno dopasowanie daje `nierozstrzygniete` z jawnym opisem obu numerów
   KSeF. Test: `test_wiele_dopasowan_w_ksef_daje_nierozstrzygniete`.

Poza tymi dwiema poprawkami: rozstrzygnięcie jednej próby NIE dotyka próby siostrzanej — jeżeli
próba A zostanie zamknięta jako „nie doszła" (nie zmienia statusu ani `nr_ksef` faktury), próba B
zostaje nietknięta i nadal blokuje wysyłkę (`odmow_gdy_otwarta` zawsze znajdzie najnowszą otwartą).
Podwójne zaksięgowanie do KPIR nie grozi — `uslugi.ksef._uzupelnij_kolumne3` jest idempotentne
(kolumna 3 raz wypełniona nie jest nadpisywana).

### Routing błędu domenowego w oknie prób KSeF

`gui.dialogi_proby_ksef.PrzerwaneWysylkiDialog` rejestruje wszystkie trzy swoje polecenia
(`_POL_LISTA`, `_POL_ZAPYTAJ`, `_POL_ZAPISZ_RECZNIE`) w `RouterBledow` już od pierwszej wersji —
ścieżka udana (trzy wyniki „Zapytaj KSeF") miała testy, ale ścieżka błędu (np. próba rozstrzygnięta
przez inny proces MIĘDZY odświeżeniem listy dialogu a kliknięciem — `wczytaj_probe` rzuca wtedy
`RozstrzygnijError` „już rozstrzygnięta") nie miała żadnego testu. Domknięte testem
`test_zapytaj_ksef_gdy_proba_juz_rozstrzygnieta_pokazuje_blad_domenowy`
(`tests/test_gui_ksef_rozstrzyganie.py`) — potwierdza, że taki błąd leci przez `RouterBledow` do
DOKŁADNIE jednego okna `pokaz_blad_domenowy`, a dialog nie zostaje zablokowany w stanie „zajęty".

## Wysyłka faktur sprzedaży

Sesja interaktywna (`sesja-interaktywna.md`): pobranie klucza publicznego MF
(`usage=SymmetricKeyEncryption`) → AES-256 klucz+IV → szyfrowanie klucza RSA-OAEP-SHA256 →
`POST /sessions/online` (formCode FA(3) + blok szyfrowania) → szyfrowanie faktury AES-256-CBC/PKCS7
→ `POST .../invoices` → `POST .../close` → polling `GET /sessions/{ref}` do kodu 200 →
`GET /sessions/{ref}/invoices` (numer KSeF) → `GET /sessions/{ref}/upo/{ref}` (UPO, jeśli już
opublikowane w tej samej sesji — jeśli nie, `wynik.upo_xml` jest `None`, a `wynik.przyjeta` mówi
wprost, czy numer KSeF już przyszedł).

Mechanizm to ten sam łańcuch co `src/scripts/spike_seed_test_invoice.py`,
przepisany na bibliotekę produkcyjną z dodanym pobraniem UPO (spike tego nie robił).

### Realny E2E — dowód

`tests/test_faktury_wystaw_e2e_ksef_test.py` (`pytest -m ksef_test`), przez pełny łańcuch
`faktury.wystaw.wystaw()` jako nasz prawdziwy sprzedawca (NIP 1122003017, self-signed certyfikat
testowy — dozwolony wyłącznie na środowisku testowym):

- numer KSeF: `1122003017-20260825-967E7C800000-E0`
- status: `przyjeta` (UPO odebrane w tej samej sesji)
- XML FA(3) zwalidowany wobec `eliczydlo/core/schematy_xsd/schemat_FA(3)_v1-0E.xsd` PRZED wysyłką

"Mock nie jest dowodem" — to jest jedyny akceptowany dowód działania wysyłki.

## Uwierzytelnienie (`auth.py`)

Łańcuch `challenge → XAdES-BES → token sesyjny → odświeżanie`, zgodny z pomiarem ze spike'a
(`src/scripts/spike_xades_ksef_test.py`). Certyfikat: `core.sekrety.wczytaj_certyfikat_ksef()`
(plik `ksef-{srodowisko}.p12` w katalogu sekretów) z fallbackiem na self-signed cert **wyłącznie
na środowisku testowym** — produkcja bez prawdziwego certyfikatu KSeF rzuca `KSeFAuthError`
zamiast cichego fallbacku (blokada: pierwsza autoryzacja produkcyjna to
osobny punkt kontrolny, self-signed dowodzi tylko formatu podpisu, nie łańcucha zaufania OCSP/CRL).

## Pobieranie faktur zakupowych (`pull.py`)

`python -m eliczydlo ksef pull [--srodowisko test|prod] [--raport] [--od-daty YYYY-MM-DD]`

- **Mechanizm**: `POST /invoices/query/metadata` (SubjectType=Subject2 — nabywca) +
  `GET /invoices/ksef/{ksefNumber}` per faktura. Świadomie NIE asynchroniczny eksport paczek
  (`/invoices/exports`, szyfrowanie AES/RSA paczki) — dokumentacja MF rekomenduje to podejście
  wyłącznie dla dużego wolumenu; dla pojedynczych faktur dziennie rekomenduje wprost synchroniczne
  pobieranie per dokument (`limity/limity-api.md`).
- **Ciągłość**: punkt startowy to `data_rozpoczecia` z `config.toml` (pierwszy pull) albo
  `permanentStorageHwmDate` zapisany po poprzednim pull-u (`ksef_stan_pobierania`, per środowisko).
  Zakres `(HWM, teraz]` jest świadomie sprawdzany ponownie przy każdym pull-u — scenariusz "do
  Teraz" z `pobieranie-faktur/hwm.md` (CIRFMF/ksef-api) — duplikaty odfiltrowane po `nr_ksef`.
- **Idempotencja**: `nr_ksef` jest kluczem naturalnym (`UNIQUE` w `faktura_zakupu`); faktura już
  obecna w bazie nigdy nie jest pobierana ponownie.
- **Kwarantanna**: faktura niezgodna z XSD FA(3) jest mimo to zapisana (oryginał = dowód) i
  oznaczona `status_walidacji_xsd='blad'` z listą błędów — nie przerywa reszty pull-a.
- **Wyjście**: XML w `20_BIEZACE/{rok}/koszty/{nr_ksef}.xml`, rekord w `faktura_zakupu`, indeks w
  `dane/eksport/faktury-zakup.csv` (deterministyczny, regenerowany po każdym pull-u), wpisy w
  `dziennik_zdarzen` (`ksef_pull_start`, `ksef_pull_faktura`/`ksef_pull_kwarantanna`,
  `ksef_pull_koniec`).

### Harmonogram Windows

Program NIE tworzy zaplanowanego zadania sam — to zmiana ustawień systemu, robi ją świadomie
użytkownik. Gotową komendę ze ścieżkami TEJ instalacji wypisuje `python -m eliczydlo harmonogram
pokaz`; komenda przepisana stąd na sztywno przestaje pasować po przeniesieniu katalogu i
zadanie codziennie kończy się błędem, którego nikt nie ogląda.

Po zarejestrowaniu zadania rozstrzyga `python -m eliczydlo harmonogram sprawdz`, nie
`Get-ScheduledTaskInfo`. Zadanie, które codziennie wywala się na wygasłym tokenie, wygląda w
Harmonogramie identycznie jak działające — milczy tylko `dziennik_zdarzen` (`ksef_pull_koniec`).
Szczegóły: [].

### Środowisko testowe nie jest izolowane

`CIRFMF/ksef-api/srodowiska.md`: dane na `api-test.ksef.mf.gov.pl` **nie są odizolowane między
integratorami** — `ksef pull --srodowisko test` może znaleźć faktury zaadresowane do naszego NIP-u
przez kogokolwiek innego testującego integrację z KSeF, nie tylko nasze. Istnieje jedna taka faktura testowa, zasiana świadomie do
weryfikacji E2E (`sprzedawca_nazwa = "Seed Test Sprzedawca"`), rozpoznawalna i nieprzeznaczona do
księgowania.

## Kody QR KOD I / KOD II (tryb offline24)

Źródło: `CIRFMF/ksef-api`, plik [`kody-qr.md`](https://github.com/CIRFMF/ksef-api/blob/main/kody-qr.md).
Wymagane do wizualizacji PDF faktur i trybu offline24.

Po wystawieniu faktury w trybie offline aplikacja kliencka generuje **dwa** kody QR na
wizualizacji dokumentu:

### KOD I — weryfikacja faktury

- **Cel:** pozwala odbiorcy zweryfikować i pobrać dane faktury z systemu KSeF.
- **Format URL:** `https://qr-test.ksef.mf.gov.pl/invoice/{NIP}/{DATA}/{HASH}`
  (środowisko testowe; na produkcji domena bez `-test`).
- **Wejścia:** NIP sprzedawcy (10 cyfr), data wystawienia w formacie `DD-MM-YYYY`, skrót SHA-256
  pliku faktury w kodowaniu Base64URL.
- **Etykieta pod kodem:** numer KSeF, jeśli już nadany; w przeciwnym razie `"OFFLINE"`.

### KOD II — weryfikacja wystawcy (tylko faktury offline)

- **Cel:** potwierdza autentyczność i uprawnienia wystawcy faktury offline (certyfikat offline
  KSeF).
- **Format URL:** `https://qr-test.ksef.mf.gov.pl/certificate/{TYP_KONTEKSTU}/{ID_KONTEKSTU}/{NIP_SPRZEDAWCY}/{NR_SERYJNY_CERTYFIKATU}/{HASH}/{PODPIS}`
- **Wejścia:** typ identyfikatora kontekstu (`Nip` / `InternalId` / `NipVatUe` / `PeppolId`),
  wartość identyfikatora kontekstu, NIP sprzedawcy, numer seryjny certyfikatu offline KSeF, skrót
  SHA-256 pliku (Base64URL), podpis cyfrowy ścieżki URL kluczem prywatnym certyfikatu.
- **Algorytmy podpisu:** RSA (RSASSA-PSS) + SHA-256, klucz ≥2048 bit, lub ECDSA (P-256/SHA-256,
  kodowanie IEEE P1363 lub ASN.1 DER).
- **Etykieta pod kodem:** `"CERTYFIKAT"`.

### Kiedy który

Obu kodów wymaga **wyłącznie faktura offline**. Faktura wysłana i przyjęta online normalnie
(nie-offline) dostaje na wizualizacji sam odpowiednik KOD I (z realnym numerem KSeF zamiast
`"OFFLINE"`) — bez KOD II, bo nie ma czego uwierzytelniać certyfikatem offline.

**Konsekwencja dla `faktury` i `ksef`:** generator
QR (`segno`, już w stosie) potrzebuje w trybie offline zarówno skrótu SHA-256 dokumentu, jak i
dostępu do certyfikatu offline (podpis KOD II) — to wiąże moduł `ksef` z modułem `core.sekrety`
(certyfikat) już na etapie generowania wizualizacji, nie tylko przy wysyłce.
