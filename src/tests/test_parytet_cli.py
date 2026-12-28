"""Parytet CLI.

Każda funkcja domenowa, którą woła moduł adapterów okna, ma być wołana
także z `__main__.py`. Furtka „czego nie ma na stronie, to przez CLI”
(D-) działa tylko wtedy, gdy wiersz poleceń umie wszystko, co okno.
Wcześniej tak nie było: dziesięć funkcji mutujących miało
drogę wyłącznie przez okno.

Test jest statyczny (AST obu plików) z rozwiązywaniem nazw w czasie
wykonania: wywołanie `uslugi_podatki.zapisz_x` w adapterze i
`from eliczydlo.uslugi import podatki as p; p.zapisz_x` w CLI
rozwiązują się do TEGO SAMEGO obiektu funkcji, więc porównanie nie
zależy od aliasów importu. Liczą się tylko funkcje (nie klasy
i nie konstruktory dataclass), z modułów pakietu `eliczydlo`.

Wyjątki (`_TYLKO_OKNO`) są imienne, z powodem, i wolno w nich trzymać
WYŁĄCZNIE funkcje tylko do odczytu. „Tylko do odczytu” jest liczone
mechanicznie (`_mutuje`): funkcja, która sama albo przez dowolną
wołaną funkcję pakietu otwiera `transakcja`, zapisuje plik albo
wykonuje INSERT/UPDATE/DELETE, jest mutująca i musi mieć podpolecenie.

MUTACJA-DOWOD: podmiana wywołania
`uslugi_dokumenty.oznacz_duplikat` w `_polecenie_dokumenty_duplikat`
(`__main__.py`) na `oznacz_nie_duplikat` czerwieni
`test_kazda_funkcja_domenowa_adaptera_ma_droge_z_cli` dokładnie o parę
`uslugi.dokumenty.oznacz_duplikat` (MUTUJĄCA). Dopisanie
`oznacz_duplikat` do `_TYLKO_OKNO` czerwieni
`test_wyjatki_tylko_dla_funkcji_tylko_do_odczytu` (ze ścieżką
`oznacz_duplikat -> _zapisz_rozstrzygniecie`) i
`test_wyjatki_nie_sa_nieaktualne`.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import textwrap
import types
from functools import cache
from pathlib import Path
from typing import Any

SRC_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = SRC_ROOT / "eliczydlo"

#: Moduł adapterów, który wołają okno i strona.
#: `gui/polecenia.py` jest tylko reeksportem tego pliku.
ADAPTER = PACKAGE_ROOT / "klienci" / "polecenia.py"
CLI = PACKAGE_ROOT / "__main__.py"

Klucz = tuple[str, str]


def _klucz(funkcja: types.FunctionType) -> Klucz:
    return (funkcja.__module__, funkcja.__qualname__)


#: Funkcje domenowe wołane przez okno, które świadomie NIE mają
#: wywołania w `__main__.py`. Tylko funkcje tylko do odczytu
#: (`test_wyjatki_tylko_dla_funkcji_tylko_do_odczytu`), każda z powodem.
_WIDOK = (
    "odczyt do tabeli lub kafla ekranu; nic nie zmienia, a wynik, którego "
    "potrzebuje właściciel, CLI podaje w swoim poleceniu zbiorczym tej grupy"
)
_POMOCNIK = (
    "pomocniczy odczyt okna (lista wyboru, formatowanie, stan przycisku), "
    "bez własnego znaczenia poza ekranem"
)
_HISTORIA = (
    "przeglądarka dziennika zdarzeń (ekran Historia); dziennik czyta się z "
    "`dane/eksport/dziennik-zdarzen.jsonl` albo z bazy"
)
_POLA_FORMULARZA = (
    "zapisane wartości podstawiane do formularza, żeby ponowny zapis nie skasował pól pustych na ekranie; "
    "tylko odczyt, CLI nie ma formularza"
)
#: Zapis bajtów wgranych z okna albo strony do katalogu wejścia. CLI dostaje
#: ścieżkę pliku, który już jest na dysku, i woła tę samą operację domenową,
#: więc osobnego polecenia nie ma. To zapis, dlatego nie należy do `_TYLKO_OKNO`.
_ZAPIS_WEJSCIA_Z_BAJTOW: dict[Klucz, str] = {
    ("eliczydlo.uslugi.eksport", "zapisz_wejscie_atomowo"): (
        "zapis bajtów wgranych z okna i strony; CLI podaje ścieżkę do tej samej operacji domenowej"
    ),
}
_TYLKO_OKNO: dict[Klucz, str] = {
    ("eliczydlo.uslugi.kursy", "formularz_kursu_oryginalu"): (
        "odczyt, czy szczegóły korekty w walucie pokazują formularz kursu faktury pierwotnej: tylko odczyt bez zapisu, "
        "pokazywany na stronie; CLI wpisuje kurs poleceniem `kurs oryginal-korekty`"
    ),
    ("eliczydlo.uslugi.sytuacje.silnik", "katalog"): (
        "katalog kart pasujących do formy i VAT: adapter `katalog_sytuacji` dla okna i strony; CLI ma "
        "`sytuacje lista` i `sytuacje pokaz`, które czytają wykrycia i kartę, a nie katalog"
    ),
    ("eliczydlo.uslugi.oss", "opis_wpisu_zestawienia_ioss"): (
        "odczyt opisu wpisu zestawienia IOSS przed potwierdzeniem usunięcia w oknie i na stronie; CLI usuwa po numerze"
    ),
    ("eliczydlo.uslugi.estonski", "ostatni_okres_oswiadczen"): (
        "ostatni okres roku z zapisanymi odpowiedziami na warunki ryczałtu: strona podstawia go w pole „od”; tylko odczyt"
    ),
    ("eliczydlo.uslugi.zakonczenie", "sumy_spisu"): (
        "podgląd spisu z natury przed zapisem: wartość i VAT z pozycji, tylko odczyt bez bazy; pokazywany w oknie i na stronie"
    ),
    ("eliczydlo.uslugi.kontrahenci", "faktura_do_zaplaty"): (
        "pozycja jednej faktury z listy „Do zapłaty”, którą okno i strona biorą przy wyborze faktury: tylko odczyt; "
        "CLI pokazuje całą listę przez `kontrahenci do-zaplaty`"
    ),
    ("eliczydlo.uslugi.ordynacja", "podglad_pisma"): (
        "podgląd terminu pisma przed zapisem: tylko odczyt bez bazy i zapisu, pokazywany w oknie i na stronie"
    ),
    ("eliczydlo.uslugi.ordynacja", "organy_z_pism"): (
        "podpowiedź organów do pola „organ” w oknie i na stronie: tylko odczyt rejestru pism"
    ),
    ("eliczydlo.uslugi.decyzje_organu", "podglad_rat"): (
        "podgląd rat dokumentu przed zapisem: tylko odczyt bez bazy i zapisu, pokazywany w oknie i na stronie"
    ),
    ("eliczydlo.klienci.formularze_faktury", "stan_formularza"): (
        "stan formularza przed zapisem dla okna i strony; tylko odczyt, bez transakcji i zapisu. CLI nie ma osobnego stanu: wystawienie z tego samego formularza sprawdza te same reguły przed rezerwacją numeru"
    ),
    ("eliczydlo.klienci.formularze_faktury", "policz_podsumowanie"): (
        "sumy, MPP, art. 9a i próg OSS z formularza; tylko odczyt. Wspólne liczenie stanu i podglądu przed wysyłką, a wystawienie z CLI sprawdza te same odmowy przed numerem"
    ),
    ("eliczydlo.klienci.formularze_faktury", "ostrzezenie_9a"): (
        "ostrzeżenie art. 9a dla nabywcy z listy pracodawców; tylko odczyt konfiguracji. Wystawienie z CLI sprawdza art. 9a samo, przed rezerwacją numeru"
    ),
    ("eliczydlo.klienci.formularze_faktury", "data_terminu"): (
        "czysta zamiana napisu terminu płatności z formularza na datę, bez bazy i zapisu. Nie ma własnego polecenia; odmowa złego formatu wraca z wystawienia z formularza"
    ),
    ("eliczydlo.uslugi.formularz_faktury", "stali_klienci"): (
        "lista stałych klientów do wyboru w oknie i na stronie; tylko odczyt tabeli faktur. CLI nie ma osobnej listy"
    ),
    ("eliczydlo.klienci.formularze_faktury", "_znacznik_podmiotu"): (
        "odpowiedź JST albo GV z nagłówka planu w podglądzie; bez bazy i zapisu. CLI wystawia z planu tą samą regułą "
        "przez `przygotuj_dane_faktury` i dostaje tę samą odmowę"
    ),
    ("eliczydlo.uslugi.vat_spolki", "zakres_jpk"): (
        "tylko odczyt: dni okresu JPK dla rady kartoteki spółki. CLI dostaje radę w odmowie `jpk v7m` i `jpk v7k` "
        "(`uslugi.jpk._co_uzupelnic`), a ta funkcja jest jej wejściem"
    ),
    ("eliczydlo.uslugi.vat_spolki", "rada_metody_jpk"): (
        "tylko odczyt: zdanie „CO UZUPEŁNIĆ” kartoteki spółki. CLI dostaje je w odmowie `jpk v7m` i `jpk v7k` "
        "(`uslugi.jpk._co_uzupelnic`), okno i strona przez `klienci.polecenia`"
    ),
    ("eliczydlo.uslugi.bank", "rozstrzygniecie_wymaga_kursu_nbp"): (
        "pytanie strony, czy zapis zlecić workerowi, bo strona nie ma sieci; tylko odczyt. CLI ma sieć i woła "
        "`zatwierdz_dopasowanie` wprost"
    ),
    ("eliczydlo.uslugi.bank", "uzupelnienie_wymaga_kursu_nbp"): (
        "pytanie strony, czy zapis zlecić workerowi, bo strona nie ma sieci; tylko odczyt. CLI ma sieć i woła "
        "`uzupelnij_roznice_kursowa` wprost"
    ),
    ("eliczydlo.uslugi.dokumenty", "encje_do_powiazania"): (
        "lista encji do wskazania dla rodzaju dokumentu z okna „Powiąż”; tylko odczyt. CLI podaje tę samą listę "
        "przez `dokumenty encje --id`, które czyta rodzaj z rejestru (`encje_dla_dokumentu`), więc nie ma drugiej drogi"
    ),
    ("eliczydlo.uslugi.kpir", "powod_trwania_roku"): (
        "zdanie z powodem, że rok jeszcze trwa; tylko odczyt, bez transakcji i zapisu. Okno i strona pokazują je "
        "przy roku w toku. CLI dostaje tę samą odmowę z `zamknij_rok_i_eksportuj`, która sprawdza ją przed zapisem."
    ),
    ("eliczydlo.uslugi.kpir", "blokada_remanentu_koncowego"): (
        "odczyt powodu blokady przycisku remanentu końcowego; tylko odczyt. "
        "CLI dostaje tę samą odmowę przy zapisie remanentu."
    ),
    ("eliczydlo.uslugi.zamkniecie_okresu", "okres_obrotowy_miesiaca"): (
        "odczyt okresu obrotowego, z którego adapter liczy zaliczkę CIT; tylko odczyt"
    ),
    ("eliczydlo.uslugi.ksiegi", "miesiace_okresu"): (
        "liczba miesięcy okresu w potwierdzeniu okna; rachunek na dwóch datach, bez bazy"
    ),
    ("eliczydlo.uslugi.jpk", "sciezka_zapisanego_pliku"): (
        "odczyt ścieżki zapisanego pliku JPK z wiersza deklaracji (SELECT); tylko odczyt. Strona oddaje ten plik "
        "po odmowie generatora. CLI `jpk v7m` i `jpk v7k` podają tę samą ścieżkę w wyniku generacji."
    ),
    ("eliczydlo.uslugi.jpk", "sciezka_zapisanego_st"): (
        "odczyt ścieżki zapisanego JPK_ST za rok (sprawdzenie pliku na dysku i kolejki zapisu, bez zapisu); strona "
        "oddaje ten plik po ostrzeżeniu generatora. CLI `jpk st` podaje tę samą ścieżkę w wyniku generacji"
    ),
    ("eliczydlo.uslugi.podatki", "zaliczki_cit_bez_okresu"): (
        "odczyt wpłat zaliczki CIT czekających na wskazanie okresu (SELECT). Okno i strona czytają ją przed "
        "`ustal_okres_wplaty_cit`; CLI tej listy nie ma, więc ten wpis to jawny brak, a nie cicha dziura."
    ),
    ("eliczydlo.uslugi.place", "dane_zgloszenia_osoby_stan"): (
        "odczyt zapisanych danych osoby do zgłoszenia jako tekstów formularza (SELECT); okno i strona wczytują je "
        "przed zmianą, żeby pusty formularz nie skasował adresów. CLI `place osoba dane` zapisuje podane pola i nie "
        "ma formularza do wczytania"
    ),
    ("eliczydlo.uslugi.ksiegi", "pola_podpisu"): _POLA_FORMULARZA,
    ("eliczydlo.uslugi.ksiegi", "pola_tekstow"): _POLA_FORMULARZA,
    ("eliczydlo.uslugi.backup", "powod_wysylki_plikow"): (
        "odczyt powodu odmowy wysyłki plików dla strony (zamiast formularza); tylko odczyt. "
        "CLI `backup pliki` dostaje ten sam powód jako odmowę `wyslij_pliki` przed połączeniem, "
        "bo ta funkcja woła ten sam predykat."
    ),
    ("eliczydlo.uslugi.backup", "powod_wysylki_do_celow"): (
        "odmowa wysyłki kopii bez aktywnego celu dla strony i okna (zamiast formularza); tylko odczyt. "
        "CLI `backup zrzut --wyslij` dostaje ten sam powód jako odmowę `wyslij` przed rclone, "
        "bo `wyslij` woła ten sam predykat `_odmowa_wysylki_do_celow`."
    ),
    ("eliczydlo.uslugi.jpk", "zwrot_zapisany_v7m"): (
        "odczyt zwrotu nadwyżki zapisanego w deklaracji za okres (SELECT); potwierdzenie wysyłki w oknie "
        "i na stronie pokazuje z niego P_54 tak jak plik. Zwrot zapisuje `jpk v7m` przy generowaniu, a wysyłka "
        "czyta ten sam zapis w `wyslij_v7m_i_zapisz`"
    ),
    ("eliczydlo.uslugi.jpk", "zwrot_zapisany_v7k"): (
        "odczyt zwrotu nadwyżki zapisanego w deklaracji kwartalnej (SELECT); potwierdzenie wysyłki w oknie "
        "pokazuje z niego P_54 tak jak plik. Zwrot zapisuje `jpk v7k` przy generowaniu, a wysyłka czyta ten "
        "sam zapis w `wyslij_v7k_i_zapisz`"
    ),
    ("eliczydlo.uslugi.jpk", "otwarte_proby_wysylki"): (
        "odczyt nierozstrzygniętych prób wysyłki za okres (SELECT); okno czyta go przy pokazaniu okresu i po "
        "błędzie wysyłki, żeby nie zgadywać z typu wyjątku. CLI `jpk wyslij` odmawia tej samej próby "
        "(`jpk.nierozstrzygnieta_wysylka`) i podaje jej id"
    ),
    ("eliczydlo.uslugi.kpir", "wymagaj_ksiege_podatkowej"): (
        "brama tylko do odczytu: `pobierz_wiersze_ksiegi` odmawia spółce, zamiast dać pustą listę, "
        "dla MCP `kpir_wiersze` i okna księgi. CLI odmawia tą samą bramą w podpoleceniach KPiR "
        "(`_brama_ksiege_kpir`), a nie przez ten adapter."
    ),
    ("eliczydlo.uslugi.kpir", "dni_spisow_zakonczenia"): (
        "odczyt dni spisu zakończenia (koniec działalności z configu i wpis przekształcenia), tylko do blokady "
        "przycisku remanentu na 31.12 w oknie i na stronie. CLI `kpir remanent-koncowy` odmawia tego samego dnia "
        "przed zapisem: `zapisz_remanent_koncowy` dostaje te same dni i odmawia z ich powodem"
    ),
    ("eliczydlo.kpir.zamkniecie_roku", "odmowa_remanentu_koncowego_na_31_12"): (
        "czysta funkcja: zdanie odmowy remanentu końcowego na 31.12 dla blokady przycisku; nic nie czyta ani nie zapisuje. "
        "CLI `kpir remanent-koncowy` dostaje tę samą odmowę z `zapisz_remanent_koncowy` (ValueError przed zapisem)"
    ),
    ("eliczydlo.uslugi.jpk_kr_pd", "sciezka_zapisanego"): (
        "ścieżka pliku JPK_KR_PD zapisanego za okres: tylko odczyt, bez dziennika. CLI `jpk kr-pd podglad` czyta "
        "ten sam plik przez `podglad_zapisanego`, a okno i strona pobierają go stąd"
    ),
    ("eliczydlo.uslugi.cit", "kurs_roku_art38ae"): (
        "odczyt zapisanego kursu NBP roku na karcie „Kurs NBP do progu art. 38ae” (okno i strona); "
        "czysty odczyt dziennika okresu, a zapis kursu idzie przez `cit art38ae kurs`."
    ),
    ("eliczydlo.uslugi.estonski", "oswiadczenia"): (
        "odczyt zapisanych oświadczeń CIT estońskiego (tak/nie za okres): okno i strona pokazują stan przed zapisem; "
        "CLI zapisuje odpowiedzi przez `estonski oswiadczenia` i wypisuje dokładnie to, co zapisał."
    ),
    ("eliczydlo.uslugi.zus", "numer_pliku_do_zlozenia"): (
        "odczyt skrótu plików DRA na dysku (bez zapisu): numer z wydruku dla odnotowania z okna i strony; "
        "CLI odnotowuje złożenie przez `zlozenia dodaj --plik-zlozony` ze ścieżką, więc numer wybiera człowiek"
    ),
    ("eliczydlo.uslugi.cit8", "wiersze_strat"): (
        "odczyt tabeli strat CIT (rok powstania, kwota, źródło, odliczenia) na stronie CIT; "
        "CLI nie wypisuje strat, zapis i odliczenie idą przez `cit cit8 strata`."
    ),
    ("eliczydlo.uslugi.kpir", "zakupy_do_ksiegowania"): (
        "odczyt listy zakupów jeszcze niezaksięgowanych z flagą reprezentacji; okno i strona "
        "pokazują z niej wybór faktury. Tylko odczyt, CLI wybiera fakturę po `--faktura-id`."
    ),
    ("eliczydlo.uslugi.zus", "wymog_dra_rca"): (
        "predykat „DRA i RCA płatnika wchodzi za miesiąc” (okno i strona pokazują zdanie przed "
        "plikiem); tylko odczyt. CLI `zus dra-rca-kedu` dostaje ten sam powód jako odmowę "
        "`dra_rca_kedu_platnika`, bo ta funkcja sprawdza wymóg pierwsza."
    ),
    ("eliczydlo.uslugi.zus", "wakacje_wlasciciela"): (
        "predykat „właściciel ma wakacje składkowe za okres” (art. 17a); tylko odczyt. Okno wybiera nim drogę "
        "odnotowania DRA płatnika (`odnotuj_zlozenie_dra_kedu`). CLI nie woła go wprost: `zlozenia dodaj` dostaje "
        "ten sam wybór przez `uslugi.zus.sprawdz_reczne_zlozenie`, które odmawia z poleceniem "
        "`zus dra-rca-kedu-zlozenie`."
    ),
    ("eliczydlo.uslugi.zakupy_zagraniczne", "dzien_obowiazku"): (
        "dzień obowiązku podatkowego importu usług (tylko odczyt daty); okno i strona liczą z niego "
        "dzień kursu VAT przed pobraniem kursu. CLI nie potrzebuje tej funkcji: zakup zagraniczny "
        "odmawia bez kursu VAT i podaje w komunikacie ten sam dzień, a `kurs nbp --data` przyjmuje go od użytkownika."
    ),
    ("eliczydlo.uslugi.place", "plik_pit11"): (
        "ścieżka ostatniego wystawionego PIT-11 do pobrania w oknie i na stronie; tylko odczyt, bez zapisu. "
        "CLI `place pit11-pobierz` kopiuje ten sam plik przez `zapisz_plik_pit11`, który sprawdza ten sam skrót."
    ),
    ("eliczydlo.uslugi.place", "wiersze_pit11"): (
        "stan PIT-11 za rok na osobę (tabela na oknie i na stronie); tylko SELECT, bez zapisu. "
        "Wystawienie PIT-11 w CLI (`place pit11`) pokazuje ten sam stan, gdy odmawia partii."
    ),
    ("eliczydlo.uslugi.faktury", "sprawdz_zaliczki_przed_numerem"): (
        "odmowy ZAL i ROZ z formularza przed kolejką; tylko odczyt, bez numeru. Okno i strona wołają to przed "
        "zleceniem, żeby odmowa wróciła do formularza. CLI `faktury zaliczka` i `faktury rozliczenie` dostają te same "
        "odmowy w `wystaw`, przed rezerwacją numeru (`sprawdz_zaliczki_do_rozliczenia`, `sprawdz_tozsamosc_zaliczek`)"
    ),
    ("eliczydlo.uslugi.faktury", "zaliczki_do_rozliczenia"): (
        "odczyt zaliczek do ROZ (SELECT i odtworzenie, bez zapisu); wołane przez "
        "`wystaw_zaliczke_lub_rozliczenie`, które CLI woła z `zaliczki_ids`; "
        "`faktury rozliczenie` podaje numery, adapter rozwiązuje je sam"
    ),
    ("eliczydlo.uslugi.ksiegi_dokumenty", "wymagaj_terminu_roz"): (
        "odmowa ROZ bez terminu przed kolejką na stronie (bez bazy i bez zapisu); CLI wystawia od razu przez "
        "`wystaw_zaliczke_lub_rozliczenie`, którego usługa woła tę samą funkcję"
    ),
    ("eliczydlo.core.kwoty", "formatuj_procent"): _POMOCNIK,
    ("eliczydlo.uslugi.zwolnienie_vat", "korekty_kwartalu"): (
        "odczyt zbioru korekt trzech miesięcy kwartału (tylko SELECT, bez zapisu); okno "
        "czyta go przez `klienci.polecenia` przy JPK_V7K, a CLI dostaje ten sam zbiór przez "
        "`uslugi.jpk.generuj_v7k`, `uslugi.podatki` i `uslugi.zaleglosci`, więc kwartał i miesiąc liczą tak samo"
    ),
    ("eliczydlo.uslugi.zwolnienie_vat", "korekty_zakupu"): (
        "odczyt zbioru zakupów wyłączonych z P_48 (tylko SELECT, bez zapisu); okno "
        "woła go przy podglądzie JPK, a CLI dostaje ten sam zbiór przez "
        "`uslugi.jpk.generuj_v7m` i `uslugi.rozliczenie`, więc plik i liczby są te same"
    ),
    ("eliczydlo.uslugi.straty", "wiersze_roku"): (
        "zestawienie wierszy strat dla okna i strony, złożone z `lista_strat` i "
        "`maks_dla_roku`; tylko odczyt, bez skutku"
    ),
    ("eliczydlo.uslugi.straty", "wskazowka_strat"): (
        "zdanie o limitach nad tabelą strat dla okna i strony; tylko odczyt z rejestru reguł, "
        "a te same liczby CLI pokazuje w `podatki reguly`"
    ),
    ("eliczydlo.uslugi.kpir", "zakupy_bez_przyjetego_srodka"): (
        "odczyt listy zakupów do wyboru przy przyjęciu środka w oknie i na stronie; "
        "CLI wskazuje zakup wprost przez `--faktura-id` podany w pozycji skrzynki"
    ),
    ("eliczydlo.core.stop_9a", "sprawdz"): (
        "ostrzeżenie art. 9a na podglądzie planu i formularza, w oknie i na stronie "
        "(`formularze_faktury.ostrzezenie_9a`); sprawdzenie tylko czyta nabywcę, a wystawienie z CLI sprawdza art. 9a samo "
        "(`uslugi.faktury.sprawdz_przed_numerem`, przed rezerwacją numeru)"
    ),
    ("eliczydlo.faktury.model", "podsumuj_zaliczke"): (
        "sumy ZAL na podglądzie potwierdzenia w oknie i na stronie (`podsumuj_zaliczkowa_z_formularza`); "
        "CLI wystawia ZAL od razu, a `faktury.model` liczy te same kwoty przy budowie faktury"
    ),
    ("eliczydlo.faktury.model", "podsumuj_rozliczenie"): (
        "sumy ROZ na podglądzie potwierdzenia w oknie i na stronie (`podsumuj_zaliczkowa_z_formularza`); "
        "CLI wystawia ROZ od razu, a `faktury.model` liczy te same kwoty przy budowie faktury"
    ),
    ("eliczydlo.faktury.widok", "szkic_do_wznowienia"): (
        "wznowienie szkicu faktury w formularzu okna; CLI wystawia fakturę "
        "od razu z argumentów (`faktury wystaw`)"
    ),
    ("eliczydlo.podatki.profil", "jpk_dotyczy_okresu"): (
        "stan VAT okresu na ekranie VAT i JPK (`polecenia.stan_metody_jpk`); CLI "
        "dochodzi do tej samej funkcji przez `rozliczenie` (`uslugi.rozliczenie` "
        "woła ją wprost przy kroku VAT)"
    ),
    ("eliczydlo.jpk.dane", "zbierz"): (
        "podgląd danych JPK przed generacją; `jpk v7m` zbiera je sam w "
        "funkcji generującej"
    ),
    ("eliczydlo.uslugi.zamkniecie_okresu", "czy_miesiac_zamkniety"): (
        "odczyt zamknięcia miesiąca do listy miesięcy w widoku gotowości roku; "
        "ten sam predykat czyta CLI przez `rozliczenie.stan_miesiaca`, który go woła"
    ),
    ("eliczydlo.kpir.srodki_trwale", "plan_odpisow"): (
        "tabela planu odpisów w oknie; CLI ma `srodki-trwale` i eksport "
        "`kpir eksportuj srodki-trwale`"
    ),
    ("eliczydlo.kpir.widok", "miesiace_dostepne"): _POMOCNIK,
    ("eliczydlo.kpir.widok", "pozycje_remanentu"): _WIDOK,
    ("eliczydlo.kpir.widok", "remanenty_roku"): _WIDOK,
    ("eliczydlo.kpir.widok", "wiersze_roku"): (
        "tabela księgi w oknie; CLI daje `kpir status` i pełny CSV przez "
        "`kpir eksportuj ksiega`"
    ),
    ("eliczydlo.kpir.zamkniecie_roku", "czy_rok_zamkniety"): _POMOCNIK,
    ("eliczydlo.kpir.zamkniecie_roku", "miesiace_roku"): _POMOCNIK,
    ("eliczydlo.kpir.zamkniecie_roku", "waliduj_kompletnosc_roku"): (
        "podgląd kompletności roku przed przyciskiem; rozliczenia roczne CLI "
        "(`podatki pit36l`, `podatki pit36`) przechodzą przez tę samą walidację "
        "w `uslugi.podatki._brama_rozliczenia_rocznego`"
    ),
    ("eliczydlo.kpir.zamkniecie_roku", "wartosc_remanentu"): _POMOCNIK,
    ("eliczydlo.ksef.widok", "faktury_zakupu_roku"): (
        "tabela faktur zakupu w oknie; CLI daje `rejestr-vat eksportuj-zakup`"
    ),
    ("eliczydlo.uslugi.backup", "stan_kopii"): (
        "kafle ekranu Backup; stan kopii sprawdza `backup sprawdz`, a "
        "gotowość crypt `backup zrzut --wyslij`"
    ),
    ("eliczydlo.uslugi.bank", "nierozliczone_pozycje"): (
        "lista do ręcznego dopasowania w oknie; CLI ma `bank dopasuj` i "
        "`bank rozrachunki`"
    ),
    ("eliczydlo.uslugi.cit", "historia_profili"): (
        "tabela historii profilu CIT; bieżący profil pokazuje `cit profil pokaz`"
    ),
    ("eliczydlo.uslugi.dokumenty", "nierozstrzygniete_duplikaty_okresu"): (
        "lista par do rozstrzygnięcia; w CLI te same pary zgłasza "
        "`rozliczenie status` (krok 1)"
    ),
    ("eliczydlo.uslugi.dokumenty", "porownaj_duplikat"): (
        "panel porównania dwóch dokumentów obok siebie; tylko widok"
    ),
    ("eliczydlo.uslugi.edeklaracje", "sciezka_upo"): (
        "lista wyboru pliku zeznania na stronie (czy UPO testowe już leży obok); "
        "CLI drukuje ścieżkę UPO w `edeklaracje wyslij` i `edeklaracje status`"
    ),
    ("eliczydlo.uslugi.faktury", "wiersze_roku_z_brakami"): (
        "tabela faktur z brakami; CLI daje `faktury niezaksiegowane`"
    ),
    ("eliczydlo.uslugi.historia", "dostepne_encje"): _HISTORIA,
    ("eliczydlo.uslugi.historia", "dostepne_okresy"): _HISTORIA,
    ("eliczydlo.uslugi.historia", "dostepne_operacje"): _HISTORIA,
    ("eliczydlo.uslugi.historia", "dostepne_zrodla"): _HISTORIA,
    ("eliczydlo.uslugi.historia", "strona"): _HISTORIA,
    ("eliczydlo.uslugi.historia", "wpis"): _HISTORIA,
    ("eliczydlo.uslugi.jpk", "podglad_upo_z_bajtow"): (
        "podgląd UPO z pliku wskazanego w oknie — okno czyta plik po swojej "
        "stronie i przesyła bajty (w trybie zdalnym serwer nie widzi dysku "
        "okna); CLI czyta z dysku przez `jpk podglad-upo --plik` "
        "(`podglad_upo_z_pliku`)"
    ),
    ("eliczydlo.uslugi.jpk", "podglad_v7m_z_bajtow"): (
        "podgląd JPK_V7M z pliku wskazanego w oknie — okno czyta plik po "
        "swej stronie i przesyła bajty; CLI czyta z dysku przez "
        "`jpk podglad --plik` (`podglad_v7m_z_pliku`)"
    ),
    ("eliczydlo.uslugi.kontrahenci", "historia_weryfikacji_rachunku"): _WIDOK,
    ("eliczydlo.uslugi.kontrahenci", "liczniki_bialej_listy"): _WIDOK,
    ("eliczydlo.uslugi.kontrahenci", "wiersze_kontrahentow"): _WIDOK,
    ("eliczydlo.uslugi.ksiegi_dokumenty", "wiersze_roku_z_brakami_w_ksiegach"): (
        "tabela faktur z brakami (tor ksiąg); CLI daje `faktury niezaksiegowane`"
    ),
    ("eliczydlo.uslugi.podatki", "dane_ewidencji_wplat"): (
        "tabela wpłat; CLI daje `podatki wplata lista`"
    ),
    ("eliczydlo.uslugi.podatki", "dane_platnosci"): _WIDOK,
    ("eliczydlo.uslugi.podatki", "dane_profili_ubezpieczeniowych"): _WIDOK,
    ("eliczydlo.uslugi.podatki", "dane_rozliczenia_rocznego"): (
        "ekran rozliczenia rocznego; CLI daje `podatki pit36l`, `podatki "
        "pit36` i `podatki skladka-roczna`"
    ),
    ("eliczydlo.uslugi.podatki", "dane_skladki_zdrowotnej"): (
        "zakładka składki; plik z tą tabelą daje `podatki wydruk-skladki`"
    ),
    ("eliczydlo.uslugi.podatki", "dane_zaliczki"): (
        "zakładka zaliczki; CLI daje `podatki zaliczka`"
    ),
    ("eliczydlo.podatki.danina_solidarnosciowa", "rozstrzygniecie"): (
        "zdanie wyniku daniny na ekranie PIT-11 i na stronie; CLI pokazuje ten sam wynik "
        "w wydruku `podatki danina-solidarnosciowa --rok`, a nie jako osobne zdanie"
    ),
    ("eliczydlo.podatki.danina_solidarnosciowa", "zastrzezenia"): (
        "lista zastrzeżeń daniny na ekranie PIT-11 i na stronie; ten sam tekst jest w "
        "wydruku `podatki danina-solidarnosciowa --rok`"
    ),
    ("eliczydlo.uslugi.podatki", "pobierz_dane_danina_solidarnosciowa"): (
        "wynik daniny w ekranie PIT-11 i na stronie; CLI liczy tę samą funkcją "
        "i drukuje wyliczenie w `podatki danina-solidarnosciowa --rok`"
    ),
    ("eliczydlo.uslugi.podatki", "pobierz_historie_ubezpieczenia"): _WIDOK,
    ("eliczydlo.uslugi.podatki", "zrodla_reguly"): (
        "przypis źródeł prawnych pod wyliczeniem; CLI daje `podatki reguly`"
    ),
    ("eliczydlo.uslugi.podmiot", "opis_srodowiska"): (
        "opis środowiska podmiotu na ekranie Podmioty; CLI daje `podmiot lista`"
    ),
    ("eliczydlo.uslugi.przelew_qr", "powody_braku_kodu"): (
        "powód, przy którym pozycja kroku 6 nie ma kodu QR: odczyt do okna i strony, które pokazują go zamiast "
        "przycisku; zapis kodu CLI daje `podatki qr-przelew`"
    ),
    ("eliczydlo.uslugi.rozliczenie", "platnosci_miesiaca"): (
        "krok płatności procesu miesięcznego; CLI daje `rozliczenie status`"
    ),
    ("eliczydlo.uslugi.rozliczenie", "podsumowanie_zamkniecia"): (
        "podsumowanie przed domknięciem; CLI daje `rozliczenie status`"
    ),
    ("eliczydlo.uslugi.rozliczenie", "artefakty_miesiaca"): (
        "lista artefaktów kroku 7 do pobrania z okna; tylko odczyt, bez zapisu pliku w tej funkcji"
    ),
    ("eliczydlo.uslugi.rozliczenie", "waliduj_gotowosc_roku"): (
        "podgląd gotowości roku; `kpir zamknij-rok` woła tę samą funkcję w "
        "`uslugi.kpir` i odmawia z jej komunikatem"
    ),
    ("eliczydlo.uslugi.rozliczenie", "wysylki_miesiaca"): (
        "krok wysyłek procesu miesięcznego; CLI daje `rozliczenie status`"
    ),
    ("eliczydlo.uslugi.zus", "miesiac_naleznosci_dla_dra"): (
        "podpowiedź miesiąca listy we wniosku o wyrównanie do 100 % (strona), bez własnego znaczenia; "
        "CLI `place zasilek-zus wniosek-wyrownania` podaje miesiąc wprost"
    ),
    ("eliczydlo.uslugi.zus", "miesiac_zasilku_dla_dra"): (
        "podpowiedź miesiąca choroby w formularzu zasiłku ZUS (okno i strona), bez własnego "
        "znaczenia; zapis zasiłku CLI (`place zasilek-zus dodaj --miesiac`) podaje miesiąc wprost"
    ),
    ("eliczydlo.uslugi.zus", "sciezka_pliku"): (
        "miejsce pliku DRA do odnotowania złożenia; CLI "
        "wypisuje tę ścieżkę w `zus dra-kedu` i przyjmuje ją w `zlozenia "
        "dodaj --plik-zlozony`"
    ),
    ("eliczydlo.jpk.dane", "zbierz_kwartal"): (
        "kwoty kwartału P_37-P_62 do potwierdzenia wysyłki JPK_V7K; CLI czyta "
        "te same dane przy `jpk v7k` (generator woła `zbierz_kwartal`)"
    ),
    ("eliczydlo.jpk.v7k", "ostrzezenie_kwartalne"): (
        "zdanie art. 99 ust. 3a pkt 1 dla ekranu VAT i JPK (okno i strona); "
        "CLI wypisuje je przez `wynik.ostrzezenie` przy `jpk v7k`"
    ),
    ("eliczydlo.uslugi.kontrahenci", "faktury_do_sprawdzenia_rachunku"): (
        "lista faktur zakupu powyżej progu, z której strona bierze fakturę przy zleceniu sprawdzenia "
        "rachunku; tylko odczyt. Sprawdzenie jednego rachunku CLI robi przez `kontrahenci sprawdz-rachunek`"
    ),
    ("eliczydlo.uslugi.ksiegi", "historia_polityki"): (
        "historia wersji polityki rachunkowości na ekranie Polityka rachunkowości (okno i strona); "
        "tylko odczyt, zapis nowej wersji idzie przez `ksiegi polityka ustal`"
    ),
    ("eliczydlo.uslugi.podatki", "prog_uzasadnienia_korekty"): (
        "próg nadpłaty z art. 81 § 2b Ordynacji podatkowej jako napis przy polu uzasadnienia korekty "
        "(okno i strona); tylko odczyt. Odmowę przy zapisie korekty liczy się z tego samego klucza rejestru"
    ),
    ("eliczydlo.uslugi.ksiegi", "przypis_formularza_napedu"): (
        "zdanie nad formularzem napędu samochodu na karcie składnika (strona); tylko odczyt, "
        "zapis napędu idzie przez `ksiegi amortyzacja samochod`"
    ),
    ("eliczydlo.uslugi.dywidenda", "stan_ryczaltu"): (
        "kartoteka CIT na dzień wypłaty i pola podziału z ryczałtu do wyboru w formularzu dywidendy "
        "w oknie; tylko odczyt, zapis dywidendy idzie przez `place dywidenda`"
    ),
    ("eliczydlo.uslugi.dywidenda", "podzialy_zysku_ryczaltu"): (
        "podziały zysku z ryczałtu za rok do wyboru przy dywidendzie na stronie; tylko odczyt, "
        "zapis dywidendy z numerem podziału idzie przez `place dywidenda --podzial`"
    ),
    ("eliczydlo.uslugi.dywidenda", "wpis_dywidendy"): (
        "wspólnik, kwota i data wpisu do pytania o potwierdzenie przed cofnięciem dywidendy w oknie; "
        "tylko odczyt, cofnięcie idzie przez `place cofnij-dywidende`"
    ),
}


# ---------------------------------------------------------------------
# Rozwiązywanie wywołań
# ---------------------------------------------------------------------


@cache
def _jest_modulem(nazwa: str) -> bool:
    try:
        importlib.import_module(nazwa)
    except ImportError:
        return False
    return True


def _importy(drzewo: ast.AST) -> dict[str, set[tuple[str, ...]]]:
    """Nazwa -> kandydaci: ("mod", M) albo ("obj", M, atrybut).

    Zbiera importy z CAŁEGO drzewa, także odroczone wewnątrz funkcji (tak
    importuje `__main__.py`). Ta sama nazwa bywa aliasem dwóch modułów w
    dwóch funkcjach, więc wartość to zbiór, a wywołanie rozwiązuje się do
    każdego kandydata."""
    mapa: dict[str, set[tuple[str, ...]]] = {}
    for wezel in ast.walk(drzewo):
        if isinstance(wezel, ast.ImportFrom) and (wezel.module or "").startswith(
            "eliczydlo"
        ):
            modul = str(wezel.module)
            for alias in wezel.names:
                nazwa = alias.asname or alias.name
                pelna = f"{modul}.{alias.name}"
                if _jest_modulem(pelna):
                    mapa.setdefault(nazwa, set()).add(("mod", pelna))
                else:
                    mapa.setdefault(nazwa, set()).add(("obj", modul, alias.name))
        elif isinstance(wezel, ast.Import):
            for alias in wezel.names:
                if alias.name.startswith("eliczydlo") and alias.asname:
                    mapa.setdefault(alias.asname, set()).add(("mod", alias.name))
    return mapa


def _obiekty_wywolania(
    wywolanie: ast.Call,
    importy: dict[str, set[tuple[str, ...]]],
    przestrzen: dict[str, Any] | None = None,
) -> list[object]:
    """Obiekty, do których może się rozwiązać `wywolanie`.

    `przestrzen` to globalne nazwy modułu wołającego (przy analizie
    ciała funkcji); przy analizie całego pliku wystarczają `importy`."""
    cel = wywolanie.func
    obiekty: list[object] = []
    if isinstance(cel, ast.Name):
        for kandydat in importy.get(cel.id, ()):
            if kandydat[0] == "obj":
                obiekty.append(getattr(importlib.import_module(kandydat[1]), kandydat[2], None))
        if przestrzen is not None and cel.id in przestrzen:
            obiekty.append(przestrzen[cel.id])
    elif isinstance(cel, ast.Attribute) and isinstance(cel.value, ast.Name):
        for kandydat in importy.get(cel.value.id, ()):
            if kandydat[0] == "mod":
                obiekty.append(getattr(importlib.import_module(kandydat[1]), cel.attr, None))
        if przestrzen is not None:
            wartosc = przestrzen.get(cel.value.id)
            if isinstance(wartosc, types.ModuleType):
                obiekty.append(getattr(wartosc, cel.attr, None))
    return obiekty


def _funkcja_pakietu(obiekt: object) -> types.FunctionType | None:
    if isinstance(obiekt, types.FunctionType) and obiekt.__module__.startswith(
        "eliczydlo"
    ):
        return obiekt
    return None


def _wolane_w_pliku(sciezka: Path) -> dict[Klucz, int]:
    """Funkcje pakietu wołane w pliku -> linia pierwszego wywołania."""
    drzewo = ast.parse(sciezka.read_bytes().decode("utf-8"))
    importy = _importy(drzewo)
    wynik: dict[Klucz, int] = {}
    for wezel in ast.walk(drzewo):
        if not isinstance(wezel, ast.Call):
            continue
        for obiekt in _obiekty_wywolania(wezel, importy):
            funkcja = _funkcja_pakietu(obiekt)
            if funkcja is not None:
                wynik.setdefault(_klucz(funkcja), wezel.lineno)
    return wynik


@cache
def _obiekt(klucz: Klucz) -> types.FunctionType:
    modul = importlib.import_module(klucz[0])
    obiekt: Any = modul
    for czesc in klucz[1].split("."):
        obiekt = getattr(obiekt, czesc)
    assert isinstance(obiekt, types.FunctionType), klucz
    return obiekt


# ---------------------------------------------------------------------
# Mutacja: domknięcie przechodnie po funkcjach pakietu
# ---------------------------------------------------------------------

_SQL_MUTUJACY = ("INSERT", "UPDATE", "DELETE", "REPLACE")
# Metody obiektów, które zmieniają plik albo katalog. `replace` celowo nie stoi tu na liście: `str.replace`
# jest wszędzie i zrobiłby z funkcji tylko do odczytu mutującą. Podmianę pliku wykrywa `os.replace` niżej.
_METODY_ZAPISU_PLIKU = ("write_bytes", "write_text", "unlink", "rename")


def _poczatek_sql(wyrazenie: ast.expr, globalne: dict[str, Any]) -> str:
    """Początek zapytania przekazanego do `execute`: literał, stała modułowa wskazana nazwą albo stała
    część f-stringa (`f"DELETE FROM {tabela}"` daje `DELETE FROM `). Reszta, np. parametr funkcji, jest
    nieznana, więc zwraca tylko to, co udało się odczytać."""
    if isinstance(wyrazenie, ast.Name) and isinstance(globalne.get(wyrazenie.id), str):
        return globalne[wyrazenie.id]
    if isinstance(wyrazenie, ast.Constant) and isinstance(wyrazenie.value, str):
        return wyrazenie.value
    if isinstance(wyrazenie, ast.JoinedStr):
        czesci: list[str] = []
        for czesc in wyrazenie.values:
            if isinstance(czesc, ast.Constant) and isinstance(czesc.value, str):
                czesci.append(czesc.value)
            elif (
                isinstance(czesc, ast.FormattedValue)
                and isinstance(czesc.value, ast.Name)
                and isinstance(globalne.get(czesc.value.id), str)
            ):
                czesci.append(globalne[czesc.value.id])
            else:
                break
        return "".join(czesci)
    return ""


def _znacznik_mutacji(drzewo: ast.AST, globalne: dict[str, Any]) -> str | None:
    for wezel in ast.walk(drzewo):
        if isinstance(wezel, ast.With):
            for pozycja in wezel.items:
                wyrazenie = pozycja.context_expr
                if isinstance(wyrazenie, ast.Call):
                    cel = wyrazenie.func
                    nazwa = cel.attr if isinstance(cel, ast.Attribute) else getattr(cel, "id", "")
                    if nazwa == "transakcja":
                        return "transakcja()"
        if not isinstance(wezel, ast.Call):
            continue
        cel = wezel.func
        if isinstance(cel, ast.Attribute) and cel.attr in _METODY_ZAPISU_PLIKU:
            return cel.attr
        if (
            isinstance(cel, ast.Attribute)
            and cel.attr == "replace"
            and isinstance(cel.value, ast.Name)
            and cel.value.id == "os"
        ):
            return "os.replace"
        nazwa = cel.attr if isinstance(cel, ast.Attribute) else getattr(cel, "id", "")
        if nazwa == "open":
            tryby = [a for a in wezel.args if isinstance(a, ast.Constant)]
            tryby += [
                s.value for s in wezel.keywords if s.arg == "mode" and isinstance(s.value, ast.Constant)
            ]
            for tryb in tryby:
                if isinstance(tryb, ast.Constant) and isinstance(tryb.value, str) and (
                    set(tryb.value) & set("wax+")
                ):
                    return f"open({tryb.value!r})"
        if nazwa in ("execute", "executemany", "executescript") and wezel.args:
            if _poczatek_sql(wezel.args[0], globalne).lstrip().upper().startswith(_SQL_MUTUJACY):
                return "SQL mutujący"
    return None


@cache
def _drzewo_funkcji(klucz: Klucz) -> ast.AST | None:
    try:
        zrodlo = inspect.getsource(_obiekt(klucz))
    except (OSError, TypeError):
        return None
    return ast.parse(textwrap.dedent(zrodlo))


@cache
def _wolane_w_funkcji(klucz: Klucz) -> frozenset[Klucz]:
    drzewo = _drzewo_funkcji(klucz)
    if drzewo is None:
        return frozenset()
    funkcja = _obiekt(klucz)
    importy = _importy(drzewo)
    wynik: set[Klucz] = set()
    for wezel in ast.walk(drzewo):
        if isinstance(wezel, ast.Call):
            for obiekt in _obiekty_wywolania(wezel, importy, funkcja.__globals__):
                wolana = _funkcja_pakietu(obiekt)
                if wolana is not None:
                    wynik.add(_klucz(wolana))
    return frozenset(wynik)


@cache
def _mutuje(klucz: Klucz) -> tuple[Klucz, ...] | None:
    """Ścieżka wywołań do pierwszej funkcji ze znacznikiem mutacji albo
    `None`, gdy funkcja jest tylko do odczytu.

    Przeszukanie wszerz po funkcjach pakietu; ścieżka idzie do
    komunikatu testu, żeby było widać, DLACZEGO funkcja jest mutująca."""
    poprzednik: dict[Klucz, Klucz | None] = {klucz: None}
    kolejka = [klucz]
    while kolejka:
        biezacy = kolejka.pop(0)
        drzewo = _drzewo_funkcji(biezacy)
        if drzewo is not None and _znacznik_mutacji(drzewo, _obiekt(biezacy).__globals__) is not None:
            sciezka = [biezacy]
            while (wstecz := poprzednik[sciezka[-1]]) is not None:
                sciezka.append(wstecz)
            return tuple(reversed(sciezka))
        for nastepny in sorted(_wolane_w_funkcji(biezacy)):
            if nastepny not in poprzednik:
                poprzednik[nastepny] = biezacy
                kolejka.append(nastepny)
    return None


# ---------------------------------------------------------------------
# Testy
# ---------------------------------------------------------------------


def _moduly_handlerow_cli() -> list[Path]:
    """Moduły handlerów CLI (`klienci/*_cli.py`), które `__main__.py`
    importuje. Od ścieżki trzymają parser i dyspozytor w
    `__main__.py` (reguła 9), a ciało polecenia w swoim module (np.
    `klienci/edeklaracje_cli.py`); wywołanie z takiego modułu jest drogą z
    wiersza poleceń tak samo jak wywołanie w `__main__.py`. Liczą się tylko
    moduły, które `__main__.py` naprawdę importuje: plik `*_cli.py` bez
    importu nie jest osiągalny z wiersza poleceń i parytetu nie daje."""
    drzewo = ast.parse(CLI.read_bytes().decode("utf-8"))
    moduly: set[str] = set()
    for kandydaci in _importy(drzewo).values():
        for kandydat in kandydaci:
            if kandydat[0] == "mod" and kandydat[1].startswith("eliczydlo.klienci."):
                moduly.add(kandydat[1])
    pliki = []
    for modul in sorted(moduly):
        sciezka = SRC_ROOT.joinpath(*modul.split(".")).with_suffix(".py")
        if sciezka.name.endswith("_cli.py") and sciezka.is_file():
            pliki.append(sciezka)
    return pliki


_MODUL_ADAPTERA = "eliczydlo.klienci.polecenia"

#: Adaptery, których wywołania bezpośrednie liczą się jako droga z CLI. Każdy
#: wpis to adapter, który `__main__.py` woła wprost, a jego odmowy (stan planu;
#: tor spółki, miesiąc, KSeF) wychodzą PRZED wywołaniami domenowymi, więc
#: wywołanie za odmową prowadzi z CLI tylko na torze, na którym odmowy nie ma.
#: Wywołania z adapterów spoza tego zbioru nie dowodzą drogi (np. `wystaw_fakture`
#: przy spółce).
_ADAPTERY_Z_DROGA_CLI = frozenset(
    {
        (_MODUL_ADAPTERA, "zaloz_podmiot"),
        # `ryczalt przychod-roku potwierdz`: CLI woła adapter wprost, a potwierdzenie idzie jedną usługą.
        (_MODUL_ADAPTERA, "potwierdz_przychod_roku_ryczalt"),
        # `faktury propozycja`: CLI woła adapter wprost, a odczyt XML idzie przez usługę propozycji.
        (_MODUL_ADAPTERA, "pobierz_propozycje_faktury"),
        # `sytuacje lista|pokaz`: CLI woła adaptery wprost; odczyt silnika bez odmowy przed usługą.
        (_MODUL_ADAPTERA, "pobierz_sytuacje"),
        # `plik ponow`: CLI woła adapter; usługa `uslugi.eksport.ponow_oczekujace_plikow` idzie przez niego.
        (_MODUL_ADAPTERA, "ponow_zalegle_pliki"),
        (_MODUL_ADAPTERA, "pobierz_karte_sytuacji"),
        # `sytuacje odpowiedz|wybierz|odloz|nie-dotyczy|zakoncz`: CLI woła adaptery wprost; odmowy (karta, wyjście, termin) są w usłudze przed zapisem.
        (_MODUL_ADAPTERA, "zapisz_odpowiedz_sytuacji"),
        (_MODUL_ADAPTERA, "zapisz_decyzje_sytuacji"),
        # `ksiegi rozrachunki`: CLI woła te adaptery wprost, a same idą jedną usługą.
        (_MODUL_ADAPTERA, "rozrachunki_lista"),
        (_MODUL_ADAPTERA, "rozliczenia_rozrachunku"),
        (_MODUL_ADAPTERA, "wiekowanie_rozrachunkow"),
        (_MODUL_ADAPTERA, "lista_zapisow_do_rozliczenia"),
        (_MODUL_ADAPTERA, "otworz_rozrachunek"),
        (_MODUL_ADAPTERA, "rozlicz_rozrachunek"),
        (_MODUL_ADAPTERA, "cofnij_rozliczenie"),
        (_MODUL_ADAPTERA, "zarejestruj_oss"),
        (_MODUL_ADAPTERA, "korekta_rejestracji_oss"),
        (_MODUL_ADAPTERA, "przelicz_wiersze_oss"),
        (_MODUL_ADAPTERA, "ustaw_kurs_ebc_oss"),
        (_MODUL_ADAPTERA, "zapisz_kwote_spoza_faktur_oss"),
        (_MODUL_ADAPTERA, "usun_kwote_spoza_faktur_oss"),
        (_MODUL_ADAPTERA, "stornuj_odpis"),
        (_MODUL_ADAPTERA, "zloz_viu_do"),
        (_MODUL_ADAPTERA, "wydruk_viu_do"),
        (_MODUL_ADAPTERA, "stan_oss"),
        (_MODUL_ADAPTERA, "zarejestruj_ioss"),
        (_MODUL_ADAPTERA, "zloz_ioss"),
        (_MODUL_ADAPTERA, "stan_ioss"),
        (_MODUL_ADAPTERA, "wydruk_ioss"),
        (_MODUL_ADAPTERA, "ewidencja_ioss"),
        (_MODUL_ADAPTERA, "zapisz_zestawienie_ioss"),
        (_MODUL_ADAPTERA, "usun_zestawienie_ioss"),
        (_MODUL_ADAPTERA, "potwierdz_brak_sprzedazy_ioss"),
        (_MODUL_ADAPTERA, "cofnij_brak_sprzedazy_ioss"),
        (_MODUL_ADAPTERA, "lista_zestawienia_ioss"),
        (_MODUL_ADAPTERA, "wystaw_fakture_z_planu"),
        (_MODUL_ADAPTERA, "wznow_plan_faktury"),
        # `faktury ponow-wysylke` woła adapter, a ten przechodzi do usługi wysyłki zapisanej treści.
        (_MODUL_ADAPTERA, "ponow_wysylke_zapisanej"),
        # `faktury ponow-wysylke` i `faktury zamknij-szkic` czytają podsumowanie przez adapter (numer, środowisko, P_1).
        (_MODUL_ADAPTERA, "podsumowanie_ponowienia"),
        # `faktury zamknij-szkic`: CLI woła adapter wprost; odmowy (potwierdzenie, KSeF, karencja) stoją przed zapisem.
        (_MODUL_ADAPTERA, "zamknij_szkic_nie_do_ponowienia"),
        (_MODUL_ADAPTERA, "cofnij_dywidende"),
        # `faktury dokoncz-ksiegowanie`: adapter rozgalęzia tor KPiR i księg, a odmowy GTU i TP są w usługach.
        (_MODUL_ADAPTERA, "dokoncz_ksiegowanie"),
        # `faktury rodzaj-zal15`: okno i strona wołają ten sam adapter.
        (_MODUL_ADAPTERA, "ustaw_rodzaj_zal15_faktury"),
        (_MODUL_ADAPTERA, "zaplanuj_podobna"),
        (_MODUL_ADAPTERA, "przygotuj_plany_cykliczne"),
        (_MODUL_ADAPTERA, "pobierz_zalegle_terminy"),
        (_MODUL_ADAPTERA, "otwarte_call_off"),
        (_MODUL_ADAPTERA, "zdarzenia_call_off"),
        (_MODUL_ADAPTERA, "otwarte_wylaczenia"),
        (_MODUL_ADAPTERA, "anuluj_przemieszczenie"),
        (_MODUL_ADAPTERA, "zapisz_dowod_przemieszczenia"),
        (_MODUL_ADAPTERA, "zapisz_stawke_przemieszczenia"),
        (_MODUL_ADAPTERA, "anuluj_call_off"),
        (_MODUL_ADAPTERA, "anuluj_zdarzenie_call_off"),
        (_MODUL_ADAPTERA, "wycofaj_zakup_poza_ksef"),
        (_MODUL_ADAPTERA, "zamknij_wylaczenie"),
        (_MODUL_ADAPTERA, "ustanie_wylaczenia"),
        (_MODUL_ADAPTERA, "koryguj_fakture"),
        (_MODUL_ADAPTERA, "zaksieguj_wykonanie_zaliczki"),
        (_MODUL_ADAPTERA, "cofnij_wykonanie_zaliczki"),
        # `faktury cofnij-wykonanie-lista` i `faktury cofnij-wykonanie` (pytanie przed zapisem) wołają te odczyty wprost.
        (_MODUL_ADAPTERA, "lista_zaliczek_z_przychodem"),
        (_MODUL_ADAPTERA, "podglad_cofniecia_wykonania"),
        (_MODUL_ADAPTERA, "generuj_jpk_v7m"),
        (_MODUL_ADAPTERA, "wpisz_pojazd_vat"),
        (_MODUL_ADAPTERA, "uzupelnij_zrodlo_proporcji_vat"),
        (_MODUL_ADAPTERA, "uzupelnij_mk_zakupu_vat"),
        (_MODUL_ADAPTERA, "zdania_zakupow_bez_mk_vat"),
        # `korekty-vat dane-srodka` woła adapter wprost; odmowy rodzaju i roku są w usłudze, przed zapisem.
        (_MODUL_ADAPTERA, "zapisz_dane_srodka_vat"),
        (_MODUL_ADAPTERA, "zapisz_dane_srodka_nabycia_vat"),
        (_MODUL_ADAPTERA, "zdania_zakupow_bez_zrodla_vat"),
        (_MODUL_ADAPTERA, "zmiana_przeznaczenia_vat"),
        (_MODUL_ADAPTERA, "popraw_oddanie_korekty_vat"),
        (_MODUL_ADAPTERA, "zastosuj_ulge_zle_dlugi_vat"),
        (_MODUL_ADAPTERA, "zdania_harmonogramu_vat"),
        (_MODUL_ADAPTERA, "zdania_proporcji_vat"),
        (_MODUL_ADAPTERA, "terminy_vat26_pojazdow"),
        (_MODUL_ADAPTERA, "lista_faktur_rr"),
        (_MODUL_ADAPTERA, "lista_rolnikow_rr"),
        (_MODUL_ADAPTERA, "zmien_rolnika_rr"),
        (_MODUL_ADAPTERA, "pdf_faktury_rr"),
        (_MODUL_ADAPTERA, "cofnij_zaplate_rr"),
        (_MODUL_ADAPTERA, "skoryguj_fakture_rr"),
        (_MODUL_ADAPTERA, "rozlicz_korekte_rr"),
        # `bank import-mt940` idzie przez adapter z dysku, tak jak `import-csv`.
        (_MODUL_ADAPTERA, "importuj_mt940_wyciagu"),
        (_MODUL_ADAPTERA, "wpisz_przychod_pit8ar"),
        (_MODUL_ADAPTERA, "usun_przychod_pit8ar"),
        (_MODUL_ADAPTERA, "zapisz_status_roku_estonski"),
        (_MODUL_ADAPTERA, "przychody_pit8ar"),
        (_MODUL_ADAPTERA, "zapisz_pit8ar"),
        (_MODUL_ADAPTERA, "zapisz_pit4r"),
        # `place pit11-pobierz` kopiuje wystawiony plik do wskazanego miejsca (zapis w adapterze, nie w CLI).
        (_MODUL_ADAPTERA, "zapisz_plik_pit11"),
        (_MODUL_ADAPTERA, "zapisz_wydruk_zaliczki"),
        (_MODUL_ADAPTERA, "zapisz_wydruk_pit36l"),
        (_MODUL_ADAPTERA, "zapisz_wydruk_pit36"),
        (_MODUL_ADAPTERA, "zapisz_wydruk_ewidencji_rocznej_cit"),
        (_MODUL_ADAPTERA, "zapisz_zestawienie_obrotow_csv"),
        (_MODUL_ADAPTERA, "zapisz_ksiege_glowna_csv"),
        (_MODUL_ADAPTERA, "zamknij_probe_jpk"),
        (_MODUL_ADAPTERA, "dopytaj_status_jpk"),
        (_MODUL_ADAPTERA, "ustaw_nadwyzke_otwarcia_jpk"),
        (_MODUL_ADAPTERA, "zamknij_okres"),
        (_MODUL_ADAPTERA, "wycen_zobowiazania_walutowe"),
        (_MODUL_ADAPTERA, "wyceny_zobowiazan"),
        (_MODUL_ADAPTERA, "cofnij_wycene_zobowiazania"),
        # `podatki podstawa-etatu-zamknij` woła adapter wprost; odmowa bez potwierdzenia korekty DRA jest w usłudze, przed zapisem.
        (_MODUL_ADAPTERA, "zamknij_podstawe_etatu"),
        # `zdarzenia lista`: CLI czyta daty z id wpisu przez ten adapter, a on woła `odczytaj_z_id`.
        (_MODUL_ADAPTERA, "zdarzenia_podmiotu_z_id"),
        (_MODUL_ADAPTERA, "zapisz_xml_cit8"),
        (_MODUL_ADAPTERA, "odpowiedz_cit8"),
        (_MODUL_ADAPTERA, "odpowiedzi_cit8"),
        (_MODUL_ADAPTERA, "zapisz_strate_cit8"),
        (_MODUL_ADAPTERA, "odlicz_strate_cit8"),
        (_MODUL_ADAPTERA, "usun_odliczenie_straty_cit8"),
        (_MODUL_ADAPTERA, "usun_strate_cit8"),
        (_MODUL_ADAPTERA, "wydruk_kontrolny_cit8"),
        (_MODUL_ADAPTERA, "zaliczka_kwartalna_ryczalt"),
        (_MODUL_ADAPTERA, "otworz_likwidacje"),
        (_MODUL_ADAPTERA, "uzupelnij_kurs_zakupu"),
        # `kurs uzupelnij --sprzedaz`: odmowy (waluta, status, brak tabeli) są w usłudze.
        (_MODUL_ADAPTERA, "uzupelnij_kurs_sprzedazy"),
        # `kurs oryginal-korekty`: CLI woła adapter wprost; odmowy (kurs, tabela, waluta, zaksięgowana korekta) są w usłudze
        # przed zapisem, a adapter tylko parsuje datę i liczby.
        (_MODUL_ADAPTERA, "zapisz_kurs_oryginalu_korekty"),
        (_MODUL_ADAPTERA, "potwierdz_pkd"),
        (_MODUL_ADAPTERA, "zapisz_zdarzenie_podmiotu"),
        (_MODUL_ADAPTERA, "wycofaj_zdarzenie"),
        (_MODUL_ADAPTERA, "wpisz_ogloszenie_likwidacji"),
        (_MODUL_ADAPTERA, "zapisz_umowe_placowa"),
        (_MODUL_ADAPTERA, "skoryguj_umowe_placowa"),
        (_MODUL_ADAPTERA, "zapisz_podstawe_etatu"),
        (_MODUL_ADAPTERA, "lista_podstaw_etatu"),
        (_MODUL_ADAPTERA, "ustaw_dzialalnosc_art38ae_cit"),
        (_MODUL_ADAPTERA, "zapisz_kurs_roku_art38ae_cit"),
        # `faktury odepnij-zastepowana`: odmowy (brak szkicu, otwarta próba KSeF) są w usłudze przed zapisem.
        (_MODUL_ADAPTERA, "odepnij_zastepowana_od_szkicu"),
        # `ksef srodowisko-offline`: adapter woła usługę bez odmowy przed wywołaniem domenowym.
        (_MODUL_ADAPTERA, "ustaw_srodowisko_offline"),
        # `bank import-csv` i `bank rachunek ustaw-walute`: bez odmowy przed wywołaniem domenowym.
        (_MODUL_ADAPTERA, "importuj_csv_wyciagu"),
        (_MODUL_ADAPTERA, "ustaw_walute_rachunku"),
        # `bank zlecenie`: data zlecenia dopasowanej zapłaty, bez odmowy przed usługą.
        (_MODUL_ADAPTERA, "ustaw_date_zlecenia"),
        # `bank bez-daty-zlecenia`: lista z tego samego adaptera co okno i strona, bez odmowy przed usługą.
        (_MODUL_ADAPTERA, "pobierz_zaplaty_bez_daty_zlecenia"),
        # `bank mpp` i `bank bez-znacznika-mpp`: znacznik MPP zapłaty za fakturę zakupu, bez odmowy przed usługą.
        (_MODUL_ADAPTERA, "ustaw_znacznik_mpp"),
        (_MODUL_ADAPTERA, "pobierz_zaplaty_bez_znacznika_mpp"),
        # `bank roznica-kursowa pary` i `uzupelnij`: pary z automatu i księgowanie ich różnicy, bez odmowy przed usługą.
        (_MODUL_ADAPTERA, "pobierz_pary_bez_roznicy_kursowej"),
        (_MODUL_ADAPTERA, "uzupelnij_roznice_kursowa"),
        # `ryczalt przychod najem-ustaw`: `__main__.py` woła adapter wprost, bez odmowy przed usługą.
        (_MODUL_ADAPTERA, "ustaw_najem_prywatny_ryczalt"),
        (_MODUL_ADAPTERA, "ustaw_dane_kontrahenta_ryczalt"),
        (_MODUL_ADAPTERA, "zapisz_kontrahenta"),
        (_MODUL_ADAPTERA, "dodaj_umowe"),
        (_MODUL_ADAPTERA, "zamknij_umowe"),
        (_MODUL_ADAPTERA, "dodaj_pozycje_kartoteki"),
        (_MODUL_ADAPTERA, "ustaw_cene_pozycji_kartoteki"),
        (_MODUL_ADAPTERA, "zmien_stan_pozycji_kartoteki"),
        (_MODUL_ADAPTERA, "zatrzymaj_szablon_cykliczny"),
        (_MODUL_ADAPTERA, "wznow_szablon_cykliczny"),
        (_MODUL_ADAPTERA, "dodaj_szablon_cykliczny"),
        (_MODUL_ADAPTERA, "ustaw_znaczniki_szablonu_cyklicznego"),
        (_MODUL_ADAPTERA, "dodaj_wyposazenie"),
        (_MODUL_ADAPTERA, "zlikwiduj_wyposazenie"),
        (_MODUL_ADAPTERA, "ustal_profil_cit"),
        (_MODUL_ADAPTERA, "dodaj_roznice_cit"),
        (_MODUL_ADAPTERA, "usun_roznice_cit"),
        (_MODUL_ADAPTERA, "uzupelnij_roznice_cit"),
        # Zwolnienie SME: `_polecenie_sme` w `__main__.py` woła te adaptery wprost, a każdy z nich
        # wywołuje funkcje domenowe `uslugi.sme` bez wcześniejszej odmowy (kurs i wydruk też).
        (_MODUL_ADAPTERA, "pobierz_zwolnienie_sme"),
        (_MODUL_ADAPTERA, "pobierz_stan_sme"),
        (_MODUL_ADAPTERA, "zapisz_zwolnienie_sme"),
        (_MODUL_ADAPTERA, "rezygnuj_zwolnienie_sme"),
        (_MODUL_ADAPTERA, "zapisz_kurs_euro_sme"),
        (_MODUL_ADAPTERA, "zapisz_kurs_waluty_sme"),
        (_MODUL_ADAPTERA, "popraw_kurs_waluty_sme"),
        (_MODUL_ADAPTERA, "popraw_kurs_euro_sme"),
        (_MODUL_ADAPTERA, "ustaw_uprzednie_powiadomienie_sme"),
        (_MODUL_ADAPTERA, "dezaktywuj_numer_ex_sme"),
        (_MODUL_ADAPTERA, "wydruk_informacji_sme"),
        (_MODUL_ADAPTERA, "zapisz_zlozenie_informacji_sme"),
        # `place wyplata-lista` i `place wyplata-usun`: `__main__.py` woła adaptery wprost, a usługa dywidendy
        # odmawia przed zapisem albo kasowaniem (ten sam predykat co w oknie).
        (_MODUL_ADAPTERA, "wpisy_wspolnikow"),
        (_MODUL_ADAPTERA, "usun_wpis_wspolnika"),
        # `faktury zaliczkowa`: `__main__.py` woła adapter wprost; adapter czyta konta schematu wpłaty zaliczki.
        (_MODUL_ADAPTERA, "wystaw_zaliczke_lub_rozliczenie"),
        # `podatki wplata zwrot|zwrot-lista|zwrot-usun`: CLI woła adaptery wprost; zapis zwrotu idzie jedną usługą
        # (odmowa przed zapisem), lista i usunięcie też idą przez `uslugi.nadplaty`.
        (_MODUL_ADAPTERA, "zapisz_zwrot_nadplaty"),
        (_MODUL_ADAPTERA, "lista_zwrotow_nadplat"),
        (_MODUL_ADAPTERA, "usun_zwrot_nadplaty"),
    }
)


def _wolane_w_cli() -> dict[Klucz, int]:
    """Funkcje domenowe, do których prowadzi droga z wiersza poleceń.

    CLI woła adaptery wprost (`klienci/polecenia.py`, reguła 4), a z
    adapterów z `_ADAPTERY_Z_DROGA_CLI` domykamy ich wywołania bezpośrednie.
    Nie rozwijamy rekurencyjnie: funkcja domenowa wołana z innego adaptera
    za jego odmową nie jest dowodem, że CLI do niej dociera."""
    z_cli = _wolane_w_pliku(CLI)
    for sciezka in _moduly_handlerow_cli():
        for klucz, linia in _wolane_w_pliku(sciezka).items():
            z_cli.setdefault(klucz, linia)
    for korzen in _ADAPTERY_Z_DROGA_CLI:
        if korzen not in z_cli:
            continue
        for wolana in _wolane_w_funkcji(korzen):
            z_cli.setdefault(wolana, z_cli[korzen])
    return z_cli


def _brakujace_w_cli() -> dict[Klucz, int]:
    z_adaptera = _wolane_w_pliku(ADAPTER)
    z_cli = _wolane_w_cli()
    return {k: linia for k, linia in z_adaptera.items() if k not in z_cli}


def test_analiza_widzi_wywolania_obu_plikow():
    """Zabezpieczenie przed cichym zepsuciem analizy: gdyby
    rozwiązywanie nazw przestało działać, oba zbiory byłyby puste, a test
    parytetu przechodziłby na pusto."""
    z_adaptera = _wolane_w_pliku(ADAPTER)
    z_cli = _wolane_w_pliku(CLI)
    assert len(z_adaptera) > 100, len(z_adaptera)
    assert len(z_cli) > 100, len(z_cli)
    assert ("eliczydlo.uslugi.kpir", "zamknij_miesiac_i_eksportuj") in z_cli


def test_modul_handlerow_cli_liczy_sie_jako_droga_z_cli():
    """`edeklaracje wyslij|status` mają ciało w `klienci/edeklaracje_cli.py`
    (parser i dyspozytor w `__main__.py`). Wysyłka i status wołane z okna
    mają w tym module drogę z CLI; sam `__main__.py` ich nie woła, więc bez
    modułów handlerów parytet byłby fałszywie czerwony. Moduł spoza
    importów `__main__.py` (np. `klienci/polecenia.py`) się nie liczy."""
    pliki = {p.name for p in _moduly_handlerow_cli()}
    assert "edeklaracje_cli.py" in pliki
    assert "polecenia.py" not in pliki
    z_cli = _wolane_w_cli()
    assert ("eliczydlo.uslugi.edeklaracje", "wyslij_zeznanie") in z_cli
    assert ("eliczydlo.uslugi.edeklaracje", "sprawdz_status_zeznania") in z_cli
    assert ("eliczydlo.uslugi.edeklaracje", "wyslij_zeznanie") not in _wolane_w_pliku(CLI)


def test_wystawienie_z_planu_domyka_droge_z_cli_przez_adapter():
    """`faktury wystaw-z-planu` woła tylko adapter, a ten przechodzi stan
    planu i zamknięcie miesiąca. CLI sam tych funkcji nie woła, więc bez
    domknięcia po adapterze parytet byłby fałszywie czerwony. Anchor
    negatywny: `podsumuj_pozycje` to ekran potwierdzenia, którego CLI nie
    woła, więc nie może wejść do drogi z CLI."""
    z_cli = _wolane_w_cli()
    for nazwa in (
        "oznacz_wystawiana",
        "oznacz_wystawiona",
        "oznacz_odrzucona",
        "wymagaj_ksiegowania_przychodu_przed_numerem",
        "migawka_ksef",
        "cofnij_wystawianie_przed_ksef",
        "zwiaz_plan_z_faktura",
    ):
        assert ("eliczydlo.uslugi.kartoteka", nazwa) in z_cli, nazwa
    assert ("eliczydlo.uslugi.kartoteka", "oznacz_wystawiana") not in _wolane_w_pliku(CLI)
    assert ("eliczydlo.faktury.model", "podsumuj_pozycje") not in z_cli


def test_wznowienie_planu_domyka_droge_z_cli_przez_adapter():
    """`faktury plan wznow` woła tylko adapter `wznow_plan_faktury`. Ścieżki
    rozstrzygnięcia KSeF i domknięcia ksiąg muszą być osiągalne z CLI, a
    bezpośredni wywołujący wysyłki (`wystaw`, `dosylka`) nie może być w
    samym adapterze wznowienia: wznowienie nie wysyła."""
    z_cli = _wolane_w_cli()
    for klucz in (
        ("eliczydlo.uslugi.kartoteka", "cofnij_plan_do_czeka"),
        ("eliczydlo.uslugi.kartoteka", "oznacz_wystawiona"),
        ("eliczydlo.uslugi.kartoteka", "oznacz_odrzucona"),
        ("eliczydlo.uslugi.ksef", "rozstrzygnij_probe"),
        ("eliczydlo.uslugi.ksef", "uzupelnij_nr_ksef_z_sesji"),
        ("eliczydlo.uslugi.faktury", "dokoncz_ksiegowanie"),
    ):
        assert klucz in z_cli, klucz
    assert ("eliczydlo.ksef.wyslij", "wyslij_fakture") not in _wolane_w_funkcji(
        (_MODUL_ADAPTERA, "wznow_plan_faktury")
    )


def test_wycofanie_wiersza_vat_ma_ta_sama_usluge_w_cli_i_w_adapterze():
    """`ksiegi dekret wycofaj-vat` (CLI) i okno/strona (adapter `wycofaj_wiersz_vat_zakupu`) wołają tę samą usługę.
    Gdyby któraś z dróg wołała coś innego, wiersz VAT zdejmowałby się inaczej zależnie od powłoki."""
    usluga = ("eliczydlo.uslugi.ksiegi_dokumenty", "wycofaj_wiersz_vat_zakupu_i_eksportuj")
    assert usluga in _wolane_w_pliku(CLI)
    assert usluga in _wolane_w_funkcji((_MODUL_ADAPTERA, "wycofaj_wiersz_vat_zakupu"))


def test_kazda_funkcja_domenowa_adaptera_ma_droge_z_cli():
    wyjatki = _TYLKO_OKNO.keys() | _ZAPIS_WEJSCIA_Z_BAJTOW.keys()
    brak = {k: linia for k, linia in _brakujace_w_cli().items() if k not in wyjatki}
    assert not brak, (
        f"{len(brak)} funkcji domenowych woła okno (`{ADAPTER.name}`), a "
        "`__main__.py` nie woła ich wcale. Dopisz podpolecenie (reguła 9: z "
        "gałęzią w dyspozytorze) albo, TYLKO dla funkcji tylko do odczytu, "
        "wpis z powodem w `_TYLKO_OKNO`:\n  "
        + "\n  ".join(
            f"{modul}.{nazwa}  (adapter :{linia}"
            + (", MUTUJĄCA" if _mutuje((modul, nazwa)) else "")
            + ")"
            for (modul, nazwa), linia in sorted(brak.items())
        )
    )


def test_wyjatki_tylko_dla_funkcji_tylko_do_odczytu():
    mutujace = {k: _mutuje(k) for k in _TYLKO_OKNO if _mutuje(k)}
    assert not mutujace, (
        "W `_TYLKO_OKNO` są funkcje mutujące; każda musi mieć podpolecenie:\n  "
        + "\n  ".join(
            " -> ".join(f"{m}.{n}" for m, n in sciezka or ())
            for sciezka in mutujace.values()
        )
    )


def test_wyjatki_nie_sa_nieaktualne():
    """Wpis w `_TYLKO_OKNO` dla funkcji, którą CLI już woła albo której
    okno już nie woła, to martwy wyjątek: lista ma nie kłamać."""
    brak = _brakujace_w_cli()
    nieaktualne = sorted(k for k in (*_TYLKO_OKNO, *_ZAPIS_WEJSCIA_Z_BAJTOW) if k not in brak)
    assert not nieaktualne, nieaktualne
    assert all(powod.strip() for powod in _TYLKO_OKNO.values())


def test_detektor_mutacji_rozroznia_zapis_od_odczytu():
    """Kotwica detektora na funkcjach, których charakter jest znany."""
    assert _mutuje(("eliczydlo.uslugi.dokumenty", "oznacz_duplikat"))
    assert _mutuje(("eliczydlo.kpir.eksport", "eksportuj_kpir"))
    assert _mutuje(("eliczydlo.uslugi.diagnostyka", "stan_systemu")) is None
    assert _mutuje(("eliczydlo.kpir.widok", "wiersze_roku")) is None
    # Zapis z f-stringa przez funkcję pomocniczą (`_usun` woła `DELETE FROM {tabela}`) i kasowanie wiersza.
    # Bez poprawki detektor nie widział tych zapisów, więc każda z tych funkcji wyglądała na odczyt.
    assert _mutuje(("eliczydlo.podatki.pit36_ulgi", "usun_dziecko"))
    assert _mutuje(("eliczydlo.podatki.pit36_ulgi", "usun_wplate_ikze"))
    assert _mutuje(("eliczydlo.podatki.pit36_ulgi", "usun_darowizne"))


def test_pola_ustawien_firmy_cli_takie_same_jak_w_oknie():
    """`ustawienia firma` przyjmuje te same klucze co formularz okna i
    bierze wartość „przed” z tego samego pola `DaneFirmy`. Ekran czytany
    przez AST, bo import `gui/**` wymaga PySide6, którego serwer nie ma."""
    from eliczydlo.__main__ import _POLA_USTAWIEN_FIRMY
    from eliczydlo.uslugi.ustawienia import klucz_emaila

    ekran = PACKAGE_ROOT / "gui" / "screens" / "centrum_ustawienia_firmy.py"
    drzewo = ast.parse(ekran.read_bytes().decode("utf-8"))
    pola: dict[str, str] | None = None
    for wezel in drzewo.body:
        if (
            isinstance(wezel, ast.AnnAssign)
            and isinstance(wezel.target, ast.Name)
            and wezel.target.id == "_POLA"
            and wezel.value is not None
        ):
            krotka = ast.literal_eval(wezel.value)
            pola = {klucz: atrybut for _etykieta, klucz, atrybut in krotka}
    assert pola is not None, "nie znaleziono `_POLA` w ekranie Ustawienia firmy"
    # E-mail ma w CLI dwa klucze, bo zapis zależy od formy prawnej: `podatnik.email` dla JDG, `spolka.email` dla spółki.
    # Okno zapisuje jeden z nich przez `klucz_emaila`, więc w `_POLA` jest tylko `podatnik.email`. Reszta słowników ma być równa.
    assert _POLA_USTAWIEN_FIRMY["spolka.email"] == "email"
    assert pola["podatnik.email"] == "email"
    assert klucz_emaila(types.SimpleNamespace(forma_prawna="jdg")) == "podatnik.email"
    assert klucz_emaila(types.SimpleNamespace(forma_prawna="sp_zoo")) == "spolka.email"
    bez_spolki = {klucz: atrybut for klucz, atrybut in _POLA_USTAWIEN_FIRMY.items() if klucz != "spolka.email"}
    assert bez_spolki == pola
