# Operacje

Operacja to jedna deklaracja, z której program robi polecenie CLI, trasę strony, formularz, wynik, odmowę i dostęp zdalny. Nowa funkcja modułu to nowa deklaracja. Nie dopisuje się drogi w oknie, na stronie ani w CLI.

## Gdzie co leży

- `moduly/<m>/operacje.py`: lista `OPERACJE` i stałe z nazwami. Bez reguł, SQL i sieci. Duży moduł dzieli listę na `operacje_<temat>.py`.
- `operacje/deklaracja.py`: typy operacji, pól, wyników, potwierdzenia i menu.
- `operacje/rejestr.py`: `Rejestr` i stała `REJESTR`. Kontrola kluczy i cofania działa przy budowie rejestru.
- `operacje/srodowisko.py`: `Srodowisko` z rejestrem, zegarem, portami i katalogiem danych.
- `operacje/wykonanie.py`: jedyny wykonawca operacji. Wejścia go wołają, nie robią tej pracy same.
- `operacje/cli.py`, `operacje/zadania.py`, `operacje/zdalne.py`, `strona/operacje.py`: cztery wejścia, każde dostaje `Srodowisko`.
- `tests/moduly/<m>/przyklady_operacji.py`: przykłady z wynikiem i odmową.

## Nowy moduł, kolejność plików

1. `moduly/<m>/`: `dane.py` (typy wejścia i wyniku), `reguly.py` (`Wybor` i reguły), `podstawy.py` (`Podstawa`), `usluga.py` (zapis, odczyt, cofnięcie), `baza.py` (SQL tego modułu), `operacje.py` (`OPERACJE`).
2. `moduly/spis.py`: `WYBORY_MODULOW`, `KODY_MODULOW`, `MODULY_OPERACJI`, a przy źródłach zobowiązań także `ZRODLA_*`.
3. Nazwa modułu w pięciu listach zamkniętych: `operacje/rejestr.py` (`PRZEDROSTKI`), `przepisy/zbior.py` (`MODULY`), `przyklady/kontrola.py` (`MODULY`), `porownanie/zamkniecie.py` (`MODULY`), `tests/test_granice_silnika.py` (`_MODULY_ZAMKNIETE`). `przeniesienie` jest tylko w `PRZEDROSTKI`. Test `test_zamkniete_listy_modulow_sa_zgodne` pilnuje zgodności.
4. Tabela: migracja w `silnik/baza/migracje/` z wyzwalaczami z `silnik/baza/wzorce.py`, wpis w `TABELE` (`silnik/baza/klasy.py`) i wiersz w `silnik/baza/tabele.tsv`.
5. Przepis: fakt w `przepisy/dane/<m>.toml`, akt w `przepisy/akty.toml`, zob. `testy-i-kontrola-jakosci.md`.
6. Przykłady: `przyklady/<m>/<regula>/` (`opis.toml`, `NNN.toml`) i `tests/moduly/<m>/przyklady_operacji.py`.
7. `przeniesienie/opisy/<m>.toml` tylko wtedy, gdy moduł przejmuje starą tabelę. Moduł bez starej tabeli go nie ma.

## Klucz i typy

- Klucz to `<modul>.<nazwa>`, z modułem z listy zamkniętej w `operacje/rejestr.py`. Klucz jest unikalny w rejestrze.
- `Skutek`: `ODCZYT`, `ZAPIS`, `SIEC`. `SIEC` oznacza, że funkcja używa portów, także do pobrania.
- `Zakres`: `FIRMA` wymaga otwartej firmy. `PROGRAM` działa bez bazy firmy, tylko przez CLI i stronę lokalną, bez `SIEC`.
- Pole ma rodzaj z typu: `str` tekst, `Decimal` kwota, `int` liczba, `date` data, `Okres` miesiąc, `bool` tak/nie, `Enum` wybór, `Plik` plik. `X | None` znaczy pole nieobowiązkowe.
- Lista pozycji, czyli `tuple[X, ...]`, wymaga opisu każdego pola `X`. Nazwa błędu wskazuje pozycję od zera, na przykład `pozycje.0.stawka`.
- `gdy` pokazuje pole albo kolumnę tylko pasującym cechom firmy z dnia `dzien`. Operacja z `gdy` albo `dostepnosc` musi mieć `dzien`.

## Wynik

- `WynikLista` (deklaracja kolumn): najwyżej 6 kolumn, reszta w `panel`. Lista z grupami to ekran ręczny. Kolumny czytają z wyniku funkcji dwa pola: `wiersze` (każdy wiersz ma pole `id`) i `uwagi` (krotka napisów, także pusta). Bez `uwagi` CLI pada z `AttributeError`.
- `WynikKarta`: jedno zdanie i pola.
- `WynikPlik`: plik, tylko przy `ODCZYT`.
- Podgląd `P` zawiera `skutki` i wszystko, od czego zależy skutek: środowisko, kwoty, skrót pliku. Bez bieżącego czasu.
- Wszystko, co może odmówić, odmawia w podglądzie. Funkcja z `wykonaj` liczy podgląd ponownie w transakcji i sprawdza go przez `silnik.potwierdzenie.sprawdz`.

## Potwierdzenie

- Potwierdzenie wymaga wszystko, co wychodzi z programu: urząd, KSeF, e-mail. Taka operacja nie ma cofnięcia albo zmienia złożoną deklarację albo numer konta na fakturach.
- Zwykły zapis i pobranie danych potwierdzenia nie mają.
- `przepisz` występuje tylko przy zamknięciu roku i usunięciu firmy.
- Skrót potwierdzenia to 16 znaków SHA-256 z klucza, id firmy, polecenia i podglądu. Inny skrót daje `potwierdzenie.nieaktualne` i nic nie zapisuje.
- `Plik` wolno łączyć z potwierdzeniem tylko przy `ZAPIS`. Pole poufne przy potwierdzeniu ma typ `X | None`, wpisuje się je w kroku wykonania i nie wchodzi do skrótu.

## Wysyłka i wiele dokumentów

- Wysyłka `SIEC` z potwierdzeniem ma `stan_wyniku`, `odczytaj_wynik` i `po_niepewnym`.
- `stan_wyniku` oddaje `WYKONANE` (przyjęte), `NIEPEWNE` (nieznane) albo `OpisOdmowy` (odrzucone).
- Po `NIEPEWNE` ta sama wysyłka z tymi samymi danymi daje `operacje.wynik_nieznany`, dopóki `odczytaj_wynik` nie pokaże przyjęcia, odrzucenia albo niedojścia.
- Nowe id z tymi samymi danymi daje `operacje.juz_wyslane`, gdy wysyłka jest już przyjęta (`WYKONANE` albo `NIEPEWNE`, które `odczytaj_wynik` pokazał jako przyjęte): drugiej wysyłki nie ma, a wynik jest we wpisach firmy; wysyłka odrzucona i błąd przed wysłaniem nie blokują.
- `wiele` wolno dać tylko operacji `SIEC` z jednym polem `int`. Każdy dokument to osobne wykonanie. Dokumenty idą po kolei, w kolejności listy, nigdy równolegle.
- Pole poufne przy `SIEC` wymaga `tylko_lokalnie=True` i nie łączy się z `wiele`.

## Identyfikator i powtórka

- `id_polecenia` to 32 znaki szesnastkowe.
- Ten sam id i te same dane oddają zapisany wynik albo `W_TOKU`. Inne dane daje `operacje.inne_dane`.
- Pól poufnych nie zapisuje się i nie porównuje, więc powtórzony id operacji z polem poufnym daje `operacje.juz_wykonane`.

## Menu, ekran i dostęp

- `Menu.grupa` to jedna z nazw z listy `DZIALY`. `Menu.widoczne` chowa tylko pozycję menu, adres i operacja działają dalej.
- `menu` razem z `ekran` to błąd deklaracji.
- Bez ról: zalogowane konto może wszystko w otwartej firmie. Tryb `KOPIA` i zdalny zakres `odczyt` dopuszczają tylko `ODCZYT`.
- `tylko_lokalnie=True` wyłącza operację na serwerze i zdalnie.

## Błędy deklaracji

Błędna deklaracja daje `ValueError` przy budowie rejestru, zanim dojdzie do wejść. Komunikat zwykle nazywa klucz operacji:

- brak pola albo nazwy wyliczenia;
- `dostepnosc` albo `gdy` bez `dzien`;
- `Plik` razem z `SIEC`: najpierw zapisz plik osobną operacją, potem wskaż jego id;
- pole poufne przy `ODCZYT`, przy `SIEC` bez `tylko_lokalnie` albo z `wiele`, albo przy potwierdzeniu w polu innym niż `X | None`;
- `podpowiedzi` w polu innym niż `str` albo razem z `wybory`;
- `menu` razem z `ekran`;
- powtórzony albo nieznany klucz, także w `cofa_operacja`;
- pole `cofa_operacja`, także z `dodatkowe`, którego nie ma w wyniku albo w poleceniu cofającym;
- przedrostek klucza spoza listy modułów;
- operacja sprawdzająca bez `stan_wyniku`.

## Błędy i odmowy

- `Odmowa` jest jedynym wyjątkiem dla użytkownika. Ma `komunikat`, `co_dalej`, `kod` i opcjonalnie `pole`.
- Błąd programu to `ValueError`. Brak pozycji to `KeyError`, zła transakcja to `BladTransakcji`.
- Brak wartości albo odpowiedzi daje odmowę z wyjaśnieniem. Program nie wpisuje zera ani „nie”.

## Wejścia

- CLI: `eliczydlo <modul> <operacja> …`. Wspólne opcje: `--config`, `--json`, `--dane PLIK.json`, `--id-polecenia`, `--potwierdzam SKROT`, `--przepisz`, `--zapisz-do`. `--config` idzie po nazwie operacji, przed nią daje kod 2. Kody wyjścia: 0 wykonane, 1 odmowa lub odrzucenie, 2 zła składnia, 3 niepewne, 4 błąd programu, 5 w toku.
- Strona: ekran ręczny albo formularz operacji. Ekran ma tylko GET, zapis idzie na trasę operacji.
- Zdalnie: jedno żądanie, jedna odpowiedź, zakres `odczyt` albo `pelny`.
- Zadania w tle: wykonują zlecone operacje `SIEC` przez kolejkę.
- Pojedyncza dataklasa w polu `X | None` z `pozycje` to jedna zagnieżdżona dataklasa. Jej pola mają prefiks `pole.`, np. `prawo.sposob`, a tabela w niej `prawo.dzieci.0.rodzaj`. Gdy nie wpisano żadnego pola, wartość to `None`. Gdy wpisano choć jedno, brak wymaganego pola jest odmową z pełną nazwą, np. `rachunek.iban`. Krotka `tuple[X, ...]` w takiej dataklasie działa jak zwykła tabela.

## Spis kluczy

`eliczydlo operacje` wypisuje jedną linię na operację, posortowaną po kluczu: klucz, nazwa, skutek, zakres, oddzielone tabulatorem. `eliczydlo operacje --json` oddaje `wersja` i listę `operacje` z tymi samymi polami. Spis nie wymaga konfiguracji firmy.

## Przykłady

- Każda operacja ma przykład z wynikiem i, gdy odmowa jest możliwa, przykład z odmową.
- `PrzykladOperacji` opisuje wejścia: `teksty` nazywa pola, także `pozycje.0.stawka`.
- Jeden wspólny test wykonuje przykłady wszystkimi wejściami. Moduł nie pisze testów wejść.
- Przykład pisze inna osoba niż kod. Oczekiwanego wyniku nie zmienia się po to, żeby test przeszedł.
