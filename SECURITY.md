# Polityka bezpieczeństwa

## Jak zgłosić lukę

Lukę w zabezpieczeniach zgłasza się prywatnie, nie na publicznym zgłoszeniu. Na stronie repozytorium w zakładce **Security** wybierz **Report a vulnerability** i opisz lukę w formularzu. Zgłoszenie widzi tylko jego autor i administratorzy repozytorium, dopóki nie postanowią upublicznić go razem z poprawką.

Gdy nie możesz użyć prywatnego formularza, załóż zgłoszenie z szablonu „Chcę zgłosić lukę”. Ten szablon nie ma pola na szczegóły: napisz w nim tylko, że chcesz zgłosić lukę, i jej nie opisuj. Szczegóły przekażesz osobnym kanałem, który autorzy wskażą w odpowiedzi na zgłoszenie.

Szczegóły luki nie idą do zakładki Issues: szablon „Chcę zgłosić lukę” przyjmuje tylko sygnał bez szczegółów. Błąd w wyliczeniach, w formularzach albo w działaniu programu to zgłoszenie „Błąd w programie”. Pytanie o własne podatki kieruj do Krajowej Informacji Skarbowej albo do księgowego: program nie udziela porad podatkowych.

## Co zgłaszać

Program pracuje na danych finansowych i osobowych: loguje się certyfikatem do KSeF, podpisuje certyfikatem offline KOD II faktur offline i wysyła faktury oraz deklaracje do urzędów. Zgłoś między innymi:

- sposób odczytania sekretu poza katalogiem sekretów: certyfikatu KSeF z pliku `.p12` (także offline), jego hasła, hasła poczty albo klucza GUS, na przykład przez komunikat, dziennik zdarzeń, plik eksportu albo kopię zapasową;
- sposób wysłania danych gdzie indziej niż do usług wskazanych w konfiguracji: obejście listy domen proxy, spreparowany adres w fakturze pobranej z KSeF, w konfiguracji albo w odpowiedzi urzędu;
- w stronie: obejście logowania, drugiego składnika albo klucza dostępu, wykonanie skryptu w przeglądarce, zmianę danych z innej strony, odczyt albo zapis pliku spoza katalogów podmiotu;
- w oknie z księgą na serwerze: wykonanie na serwerze wywołania spoza listy wywołań zdalnych albo pobranie pliku spoza katalogów podmiotu;
- doprowadzenie do kroku nieodwracalnego bez walidacji i potwierdzenia, na przykład wysłanie faktury do KSeF w środowisku `prod` albo rezerwacja numeru;
- podrobiony wynik walidacji schematem XSD albo podpisu XAdES, który program uzna za poprawny;
- lukę w zależności, którą da się wykorzystać w programie (zależności są przypięte w plikach `src/requirements*.lock`).

Instalator bez podpisu kodu to opisany stan, nie luka (`docs/PODPIS-KODU.md`).

## Czego nie wklejać

Zgłoszenie jest prywatne, ale wyciekniętych danych nie cofniesz. Nie wklejaj: NIP, PESEL, REGON, numerów rachunków, kwot i faktur z księgi, plików JPK, XML z KSeF, certyfikatów `.p12`, haseł, tokenów, plików `secrets.toml` i `config.toml`, baz `.db`, zrzutów ekranu z prawdziwymi danymi. Jeżeli do opisu potrzebne są dane, użyj danych zmyślonych, na których luka też występuje, tak jak w formularzu zgłoszenia błędu (na przykład NIP 1111111111 i kwota 1000,00). Hasło albo token, które mogły wyciec, zmień, zamiast je przesyłać.

## Co dzieje się ze zgłoszeniem

- Przyjęcie zgłoszenia i pytania o szczegóły idą w prywatnym wątku tego zgłoszenia.
- Poprawka wchodzi do gałęzi `main` i do następnego wydania. Wtedy zgłoszenie może zostać upublicznione jako porada bezpieczeństwa. Jeżeli chcesz być w nim wymieniony, napisz w zgłoszeniu imię albo pseudonim; bez tej informacji poprawka wchodzi bez podpisu.
- Zgłoszenie, które nie zostanie uznane za lukę, dostaje uzasadnienie w tym samym wątku.

## Wspierane wersje

| Wersja | Wsparcie |
|---|---|
| gałąź `main` i najnowsze wydanie | tak, także poprawki luk |
| wcześniejsze wydania | nie |

Poprawka luki trafia do `main` i do następnego wydania. Wcześniejszych wydań nie poprawiamy osobno.

## Co program robi z sekretami

Stan z kodu: `src/eliczydlo/core/sekrety.py` (jedyne miejsce, które czyta katalog sekretów) i `src/eliczydlo/core/dpapi.py` (szyfrowanie kluczem konta Windows).

- Sekrety nie leżą w repozytorium ani w `config.toml`. Program czyta je z katalogu wskazanego w sekcji `[sekrety] katalog`, w podkatalogu podmiotu (`{katalog}/{NIP}/`), bo certyfikat KSeF jest wydawany na NIP.
- Plik leżący wprost w katalogu `[sekrety] katalog` (układ sprzed podziału na podmioty) nie jest czytany. Program nie wie, czyj jest, więc odmawia, podając pełną starą i nową ścieżkę. Sprawdza tylko jego istnienie, treści nie otwiera.
- Źródło sekretów wybiera wymagany klucz `[sekrety] zrodlo`, bez wartości domyślnej. Brak klucza albo nieznana wartość to odmowa z komunikatem, co wpisać.
- `dpapi` (laptop z Windows): hasło do pliku `.p12` leży w `secrets.toml` obok certyfikatu jako szyfrogram DPAPI, czyli jest związane z kontem Windows, które je zapisało. Na innym komputerze albo z innego konta nie odszyfruje się. Program nie zapisuje `secrets.toml` sam: polecenie `eliczydlo sekrety zaszyfruj-haslo-p12` wypisuje wpis do wklejenia. Starszy wpis z hasłem jawnym tekstem nadal działa, ale każde jego użycie zwraca ostrzeżenie.
- `systemd-credentials` (serwer): każdy sekret to osobne poświadczenie systemd zaszyfrowane `systemd-creds`, o nazwie `<NIP>.<nazwa>`; katalog z odszyfrowanymi plikami podaje zmienna `CREDENTIALS_DIRECTORY`. Proces bez tej zmiennej nie dostanie żadnego sekretu. Hasło zakończone znakiem nowej linii to odmowa, nie obcięcie.
- Klucz prywatny czytany z sekretów jest zwracany jako obiekt biblioteki kryptograficznej, nie jako PEM. Wyjątek: klucz oczekującego wniosku o certyfikat KSeF leży w katalogu sekretów jako PEM bez hasła, także po przerwanym wniosku, aż do zapisania `.p12`; odrzucony przez KSeF wniosek usuwa go od razu. Zapisany `.p12` z wniosku też nie ma hasła. Chroni je tylko prawo dostępu do pliku (0600). Przy wczytaniu sprawdzany jest typ klucza (RSA, DSA albo krzywa eliptyczna), bo tylko takim podpisuje się XAdES; plik z kluczem innego typu jest odmową.
- Ostrzeżenie o stanie sekretu (hasło jawnym tekstem) wraca do okna, strony i wiersza poleceń jako pole wyniku. Samo hasło nie opuszcza modułu. Brak pliku w katalogu podmiotu przy pliku w starym układzie daje odmowę ze ścieżkami, a diagnostyka (Certyfikat) pokazuje tę samą wskazówkę.
- Czego to nie daje: DPAPI nie chroni przed kodem działającym na tym samym koncie Windows, bo taki kod odszyfruje to samo, co program. Nie chroni też przed utratą profilu (ponowna instalacja systemu, zresetowanie hasła przez administratora): wtedy szyfrogramu nie da się odzyskać, więc hasło do `.p12` musi mieć kopię poza tym komputerem.

Program nie wysyła autorom żadnych danych: nie ma telemetrii ani analityki. Łączy się z usługami administracji publicznej tylko na polecenie użytkownika albo według harmonogramu, który użytkownik sam włączył (na serwerze albo w Harmonogramie zadań Windows). Jedyne połączenie z GitHubem to zapytanie o najnowsze wydanie (`aktualizacja sprawdz`), na polecenie albo przy starcie, gdy użytkownik to włączył w configu. Szczegóły w `docs/PODPIS-KODU.md`.
