"""Stan procesu rozliczenia miesiąca — jedno źródło prawdy o tym, na
czym miesiąc stoi, i trzy bramy, które robią z tego stanu regułę.

## Dlaczego ten moduł w ogóle powstaje

Stan procesu miesięcznego nie jest nigdzie zapisany. W migracjach
`0001`–`0024` jedyny trwały ślad procesu miesięcznego to
`zamkniecie_miesiaca`, czyli krok 7, i tylko binarnie. **Statusy kroków
1–6 muszą być wyliczane z danych przy każdym otwarciu ekranu** — i to
nie jest wada, bo dopóki status jest funkcją danych, nie da się go
rozjechać z rzeczywistością.

Ma to jednak konsekwencję, którą ten plik realizuje: reguła wyliczania
mieszka TUTAJ, nie w widgecie. Pięć ekranów procesu (Kontrola,
Wyliczenia, Wysyłki, Płatności, Zamknięcie) rysuje ten sam pasek siedmiu
kroków; gdyby każdy ekran liczył status sam, byłoby pięć niezależnych
implementacji tej samej reguły księgowej w interfejsie, a klient nie
liczy niczego sam (reguła twarda 4).

## Dlaczego trzy bramy, a nie tylko odczyt

`kpir.zamkniecie.zamknij_miesiac` sprawdza **wyłącznie jeden warunek** —
czy miesiąc nie jest już zamknięty. Zamknie miesiąc z fakturą wysłaną do
KSeF i niezaksięgowaną, z dokumentem leżącym bez wpisu i z otwartą,
nierozstrzygniętą próbą wysyłki. `uslugi.jpk.wyslij_v7m_i_zapisz` też o
nic z tego nie pyta.

Gdyby bramkę ekranu („3 warunki niespełnione", przycisk wyszarzony z
powodem) zbudować w interfejsie, byłaby regułą księgową w widgecie.
Dlatego `waliduj_gotowosc_miesiaca`, `waliduj_gotowosc_wysylki` i
`waliduj_gotowosc_roku` są funkcjami warstwy usług, wołanymi WEWNĄTRZ
operacji mutujących — ekran może dodatkowo je wołać, żeby wyszarzyć
przycisk, ale nie jest jedynym miejscem, gdzie warunek obowiązuje.

Bramy są trzy, ale każdy warunek ma JEDNO miejsce: wszystkie trzy czytają
`stan_miesiaca` i różnią się wyłącznie tym, które problemy je obchodzą.
Druga, konkurencyjna bramka zamknięcia miesiąca
(`uslugi.kpir.odmow_gdy_niepewny`) została tu scalona — uzasadnienie przy
`waliduj_gotowosc_miesiaca`.

## Czego tu NIE ma i dlaczego

Ten moduł jest ODCZYTEM plus trzema walidacjami, a mutacje ma dokładnie
dwie i obie nazwane: `oznacz_kontrole_zakonczona` (krok 3) i
`domknij_miesiac` (krok 7 spółki). Poza nimi nie otwiera
`core.transakcja.transakcja`, nie przyjmuje `Kontekst`, nie pisze do
dziennika zdarzeń i nie tworzy plików. Kryterium: przez
`uslugi/` zostawia ślad w dzienniku operacja zmieniająca to, za co
program odpowiada **na zewnątrz siebie** — wiersz w księdze albo
dokument z zewnętrznym adresatem. Policzenie, na czym miesiąc stoi, nie
zmienia niczego; wpis „obejrzano stan sierpnia" zaśmiecałby dziennik,
który ma świadczyć o czynnościach księgowych przez pięć lat.

Te dwie mutacje nie są wyłomem w tej zasadzie, tylko jej zastosowaniem:
obie zapisują DECYZJĘ właściciela, której program nie ma gdzie indziej
zapisać (kontrola obejrzana; miesiąc uznany za domknięty), a decyzja bez
śladu jest nieodtwarzalna — reguła twarda 3. Żadna z nich nie stawia
pieczęci i żadna nie pisze do księgi.

Ślad w dzienniku zostawiają poza tym operacje, które te walidacje
bramkują — `uslugi.kpir.zamknij_miesiac_i_eksportuj` i
`uslugi.jpk.wyslij_v7m_i_zapisz` — i zostawiają go u siebie.

## Dwie formy prawne, jedno wejście

Od `stan_miesiaca` i cztery modele widoku nad nim odpowiadają
OBU torom księgowym: podatkowej księdze przychodów i rozchodów oraz
księgom rachunkowym. Wybór gałęzi robi `_prowadzi_ksiegi(cfg)` WEWNĄTRZ
tych funkcji (wzorzec `jpk/v7m.py:399-424`), nigdy wołający — dwie
funkcje `stan_miesiaca_*` zmusiłyby okno do wyboru między nimi, czyli do
liczenia samemu, wbrew regule twardej 4.

## Kolejność sięgania po dane

Import `uslugi.kpir` jest tu świadomie NIEOBECNY, mimo że kusi
(`zamknij_miesiac_i_eksportuj` jest naturalnym wołającym
`waliduj_gotowosc_miesiaca`). To ten moduł ma być wołany przez
`uslugi.kpir`, nie odwrotnie — import w drugą stronę zamknąłby cykl."""

from __future__ import annotations

import calendar
import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from eliczydlo.bledy import (
    BladProgramuError,
    KonfiguracjaError,
    KpirError,
    KsiegiError,
    NieprawidloweDaneError,
    PodatkiError,
    RozliczenieError,
    VatJpkError,
)
from eliczydlo.core import dziennik
from eliczydlo.core import odczyt, zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.dokumenty.model import Dokument
from eliczydlo.jpk import bramka as jpk_bramka
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7k as jpk_v7k
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.kpir import widok as kpir_widok
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.place import lista as place_lista
from eliczydlo.uslugi.zamkniecie_okresu import czy_miesiac_zamkniety, okres_obrotowy_miesiaca
from eliczydlo.ksef import widok as ksef_widok
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import mikrorachunek as podatki_mikrorachunek
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul, stawki, wplaty, zaliczki_sposob
from eliczydlo.podatki import wspolnik as podatki_wspolnik
from eliczydlo.rejestr_vat import przemieszczenia as rv_przemieszczenia
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import eksport as uslugi_eksport
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import zdarzenia_podmiotu
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import likwidacja as uslugi_likwidacja
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from eliczydlo.uslugi import vat_spolki as uslugi_vat_spolki
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.uslugi.okres_dzialalnosci import (
    kwartal_po_zakonczeniu,
    tekst_po_zakonczeniu,
    tekst_skladki_po_zakonczeniu,
    zakonczenie_przed_okresem,
)
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.zlozenia import model as zlozenia_model


# Uwaga nazewnicza: `DanePulpitu.blokady`
# brzmi jak blokady procesu, ale NIE JEST nimi — to nieuzupełnione pola
# konfiguracji. Dlatego wchodzi tu do pola `braki_konfiguracji` (stan 9
# ekranów), nigdy do `problemy` (stan 7, blokada regulaminowa).
# Lista pól ma JEDNO miejsce — tutaj; `uslugi.pulpit` importuje ją stąd
# (zmiany zaległości stała w Pulpicie, a import w drugą stronę robił cykl).
#: (nazwa właściwości Konfiguracja, opis dla użytkownika) — pola
#: "DO UZUPEŁNIENIA" z config.toml, których pusty stan blokuje kolejne
#: etapy (JPK_V7M, deklaracje) — patrz `core.config.Konfiguracja`.
#: Pola `config.toml` osoby fizycznej (JDG), bez których JPK_V7M nie wychodzi. Spółka ich nie ma,
#: więc dla niej nie są brakiem.
_POLA_OSOBY_FIZYCZNEJ: tuple[tuple[str, str], ...] = (
    ("podatnik_data_urodzenia", "Data urodzenia podatnika (wymagana w JPK_V7M)"),
    ("podatnik_email", "E-mail podatnika (wymagany w JPK_V7M)"),
)


def _blokady_uzytkownika(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date) -> tuple[str, ...]:
    """Braki `config.toml`, które blokują wysyłkę JPK. Zależą od formy prawnej: JDG potrzebuje danych
    osoby fizycznej i pracodawców (art. 9a), spółka e-maila spółki. Kod urzędu rozstrzyga się tak
    jak w generatorze: profil w bazie przed `config.toml`. `dzien` to dzień miesiąca, dla którego liczymy.
    Odmowa profilu (`podatki.brak_profilu`) NIE jest tu brakiem: niesie ją `_odmowa_profilu` jako blokada."""
    try:
        forma = cfg.forma_prawna
    except KonfiguracjaError as blad:
        # Bez formy nie wiadomo, które pola są wymagane: jedyny brak to forma.
        return (str(blad),)
    blokady: list[str] = []
    if forma == "jdg":
        for nazwa_pola, opis in _POLA_OSOBY_FIZYCZNEJ:
            try:
                getattr(cfg, nazwa_pola)
            except KonfiguracjaError:
                blokady.append(f"{opis} — nieuzupełniona w config.toml")
        try:
            brak_pracodawcow = cfg.brak_pracodawcow
        except KonfiguracjaError as blad:
            blokady.append(str(blad))
            brak_pracodawcow = False
        if not cfg.nip_pracodawcow and not brak_pracodawcow:
            blokady.append(
                "NIP obecnego/byłego pracodawcy nieustawiony w config.toml "
                "[podatki] nip_pracodawcow — stop art. 9a ust. 3 nie rozpozna "
                "żadnego kontrahenta jako pracodawcy. Gdy podatnik nigdy nie miał pracodawcy, "
                "wpisz [podatki] brak_pracodawcow = true"
            )
        # Kwota przychodu w danych autoryzujących to przychód z zeznania za rok wysyłki minus 2
        # (`jpk.metadane`), więc w styczniu 2027 r. potrzebny jest klucz `kwota_przychodu_2025`.
        try:
            cfg.kwota_przychodu_za_rok(_dzis().year - 2)
        except KonfiguracjaError as blad:
            blokady.append(str(blad))
    else:
        try:
            cfg.spolka_email
        except KonfiguracjaError:
            blokady.append("E-mail spółki (wymagany w JPK_V7M) — nieuzupełniony w config.toml [spolka] email")
    try:
        _sprawdz_kod_urzedu(cfg, conn, dzien)
    except KonfiguracjaError as blad:
        blokady.append(str(blad))
    except PodatkiError as blad:
        # Inny błąd profilu nie jest brakiem configu: idzie dalej bez zmian. Odmowę `brak_profilu` niesie
        # `_odmowa_profilu` w `stan_miesiaca`, więc tu przepuszczamy ją bez dopisywania do braków.
        if blad.kod != "podatki.brak_profilu":
            raise
    return tuple(blokady)


def _sprawdz_kod_urzedu(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date) -> None:
    """Kod urzędu dla miesiąca `dzien`, liczony jak w generatorze JPK. Wyjątek zamiast zgadnięcia, gdy go nie ma."""
    podatki_profil.kod_urzedu_dla_okresu(
        cfg,
        conn,
        pierwszy_dzien_okresu=dzien.replace(day=1),
        ostatni_dzien_okresu=dzien.replace(day=calendar.monthrange(dzien.year, dzien.month)[1]),
        # Urząd liczy się z dnia wytworzenia pliku, czyli dziś, tak jak w generatorze. Dzień 1 miesiąca bez profilu
        # (działalność ruszyła w połowie miesiąca) wywracał całe płatności tego miesiąca.
        data_wytworzenia=_dzis(),
    )


def _odmowa_profilu(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date) -> str | None:
    """Treść odmowy `podatki.brak_profilu` dla miesiąca `dzien`, albo `None`, gdy profil jest.

    Miesiąc sprzed pierwszego profilu albo po zakończeniu działalności nie ma kodu urzędu, więc program
    odmawia zamiast go zgadywać. Brak kodu w `config.toml` (`KonfiguracjaError`) nie jest odmową profilu,
    zgłasza go `_blokady_uzytkownika`; tu zwracamy `None`. Każdy inny błąd `PodatkiError` idzie dalej."""
    try:
        _sprawdz_kod_urzedu(cfg, conn, dzien)
    except KonfiguracjaError:
        return None
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_profilu":
            raise
        return str(blad)
    return None

#: Siedem kroków procesu miesięcznego w kolejności paska kroków.
#: Kolejność jest częścią kontraktu — `kroki[2]` to Kontrola, `kroki[4]`
#: to Wysyłki, i ekrany odwołują się do nich indeksem.
NAZWY_KROKOW: tuple[str, ...] = (
    "Dokumenty",
    "Bank",
    "Kontrola",
    "Wyliczenia",
    "Wysyłki",
    "Płatności",
    "Zamknięcie",
)

#: Statusy kroku. Piąty, „Nieznane", służy sprawdzeniu, które nie doszło
#: do skutku (np. e-bramka nie odpowiada): przycisk pozostaje wyłączony,
#: bo warunek jest NIEPOTWIERDZONY, nie niespełniony, i zdanie na ekranie
#: musi rozróżniać te dwie rzeczy. Bez osobnej wartości ekran musiałby pokazać
#: „Zakończone" przy sprawdzeniu, które nie doszło do skutku — a to jest
#: gorsze niż brak statusu.
Status = Literal["Zakończone", "Wymaga uwagi", "Zablokowane", "Oczekuje", "Nieznane"]

#: Priorytet problemu. Kolumna „Priorytet" jest regułą priorytetyzacji,
#: więc przypisanie priorytetów mieszka w `uslugi.rozliczenie`, nie w
#: ekranie; to decyzja merytoryczna, nie techniczna. Rozstrzygnięcie
#: jest w `Problem.priorytet` niżej.
Priorytet = Literal["Wysoki", "Średni", "Niski"]


@dataclass(frozen=True)
class Problem:
    """Jedna nieprawidłowość miesiąca, gotowa do wstawienia w wiersz
    tabeli „Wykryte problemy" na ekranie Kontrola.

    ## Priorytet a blokada — to są DWIE różne rzeczy

    Rozdzielenie jest celowe i jest najważniejszą decyzją tego pliku.
    `priorytet` mówi, na co patrzeć najpierw — to porządek prezentacji.
    `blokuje_zamkniecie` i `blokuje_wysylke` mówią, czy program ma
    ODMÓWIĆ operacji — to reguła księgowa.

    Gdyby były jednym polem, kolor na ekranie stałby się przepisem: każda
    nieuzgodniona pozycja wyciągu (priorytet „Wysoki") blokowałaby
    zamknięcie miesiąca. A wyciąg bankowy nie jest dowodem księgowym i
    `bank` nigdy nie pisze do KPiR (docstring pakietu `uslugi`) — więc
    nieuzgodniona wpłata nie czyni księgi niekompletną i nie ma prawa
    zapieczętowania księgi wstrzymać. Wysoki priorytet ma, blokady nie.

    Blokują wyłącznie te problemy, które sprawiają, że zapieczętowana
    księga byłaby NIEPRAWDZIWA albo NIEDOKOŃCZONA — brakujący wpis,
    niezaksięgowany dowód, próba wysyłki bez rozstrzygnięcia.

    ## Trzecia oś: `obchodzalna` — i dlaczego nie jest stopniem blokady

    `obchodzalna` odpowiada na inne pytanie niż `blokuje_*`: nie „czy
    odmówić", tylko „czy właściciel ma jak tę odmowę zdjąć, kiedy wie
    więcej niż program". Blokada NIEOBCHODZALNA to stan, o którym program
    wie, że czegoś NIE WIE, i ma polecenie rozstrzygające (otwarta próba
    wysyłki, dokument bez wpisu). Blokada OBCHODZALNA to sygnał, że
    program coś PODEJRZEWA i **nie ma gdzie zapisać „obejrzałem, w
    porządku"** — miękki duplikat dokumentu. Bez furtki taki miesiąc
    byłby nie do zamknięcia na zawsze.

    Trzy pola są ortogonalne i to jest sprawdzalne: miękki duplikat
    blokuje zamknięcie (`blokuje_zamkniecie=True`), NIE blokuje wysyłki
    (`blokuje_wysylke=False`, bo `waliduj_gotowosc_wysylki` furtki nie ma
    i sygnał nierozstrzygalny zamknąłby drogę do urzędu na zawsze) i jest
    obchodzalny. Przy problemie, który nie blokuje zamknięcia,
    `obchodzalna` nie znaczy nic — nie ma czego obchodzić."""

    #: Stabilny kod maszynowy rodzaju problemu. Po nim ślad w dzienniku
    #: („wbrew czemu zamknięto") i ekran rozpoznają blokadę wtedy, gdy
    #: zdanie `opis` zostanie przeredagowane — a wpis w dzienniku ma
    #: świadczyć przez pięć lat.
    kod: str
    #: Numer kroku 1–7, w którym problem się pokazuje.
    krok: int
    priorytet: Priorytet
    #: Numer dokumentu, faktury albo pozycji wyciągu — pusty, gdy problem
    #: nie dotyczy pojedynczego dokumentu.
    numer_dokumentu: str
    opis: str
    #: Napis na odsyłaczu w kolumnie „Działanie" („Porównaj", „Uzupełnij").
    etykieta_akcji: str
    #: Nazwa ekranu, do którego odsyła „Przejdź do: …" (ekran Wysyłki).
    cel_nawigacji: str
    #: Czy ten problem odmawia zamknięcia miesiąca.
    blokuje_zamkniecie: bool
    #: Czy ten problem odmawia wysyłki deklaracji do urzędu.
    blokuje_wysylke: bool
    #: Czy właściciel może zamknąć miesiąc mimo tego problemu — patrz
    #: rozdział „Trzecia oś" wyżej.
    obchodzalna: bool
    #: Czym to rozstrzygnąć. Polecenie albo czynność, nie zachęta —
    #: komunikat odmowy ma mówić, CO blokuje i CZYM to zdjąć. Odróżnia
    #: się od `etykieta_akcji`/`cel_nawigacji`, które mówią, GDZIE w oknie
    #: kliknąć; `rozwiazanie` działa też w wierszu poleceń.
    rozwiazanie: str


@dataclass(frozen=True)
class StanKroku:
    numer: int
    nazwa: str
    status: Status
    #: Zdanie pod wyszarzony przycisk. Puste, gdy krok nie blokuje.
    powod_blokady: str
    problemy: tuple[Problem, ...]


@dataclass(frozen=True)
class StanRozliczenia:
    """Model widoku paska siedmiu kroków — ten sam dla pięciu ekranów procesu."""

    okres: str
    kroki: tuple[StanKroku, ...]
    #: Wszystkie problemy wszystkich kroków, spłaszczone — ekran Wysyłki
    #: buduje z tego zbiór odsyłaczy „Przejdź do: …" (`cel_nawigacji`).
    problemy: tuple[Problem, ...]
    #: Nieuzupełnione pola `config.toml` (stan 9 ekranów), NIE blokady
    #: procesu — patrz komentarz przy imporcie `_blokady_uzytkownika`.
    braki_konfiguracji: tuple[str, ...]
    #: Sprawdzenia, których program dziś nie umie wykonać. Krok, któremu
    #: brakuje sprawdzenia, dostaje status „Nieznane", NIGDY „Zakończone"
    #: — pozycja pokazana jako gotowa, gdy jej sprawdzenie padło, jest
    #: gorsza niż brak listy.
    niedostepne_sprawdzenia: tuple[str, ...]
    zamkniety: bool
    #: Miesiąc wcześniejszy niż `cfg.data_rozpoczecia` — stan 4 („pusty
    #: po filtrze") wszystkich pięciu ekranów procesu.
    poza_zakresem_ksiegi: bool
    mozna_zamknac: bool
    #: Puste dokładnie wtedy, gdy `mozna_zamknac`.
    powod_odmowy_zamkniecia: str


@dataclass(frozen=True)
class StanBramki:
    """Wszystko, co bramki miesiąca czytają: zamknięcie, wysyłka, zamknięcie roku, skrzynka i pasek kroków.

    Nie zawiera kwot ani kroków 4 i 6, więc jej liczenie nie woła PIT, VAT ani CIT. `problemy` to problemy
    kroków 1, 2, 3 i 5 w kolejności kroków; każdy niesie swój `krok`. `problemy_kroku3` to krok 3 osobno, bo
    jego status i kontrolę zakończoną liczy się z niego. `krok5` i `krok7` to gotowe kroki paska."""

    problemy: tuple[Problem, ...]
    problemy_kroku3: tuple[Problem, ...]
    krok5: StanKroku
    krok7: StanKroku
    mozna_zamknac: bool
    powod_odmowy_zamkniecia: str
    zamkniety: bool
    poza_zakresem_ksiegi: bool
    braki_konfiguracji: tuple[str, ...]


#: Treść odmowy miesiąca jest składana przy rzucie, bo zależy od drogi
#: wołającego (ogon „wbrew ostrzeżeniom" albo „bez uzasadnienia").


def _komunikat_miesiac_niegotowy(
    okres: str, problemy: tuple[Problem, ...], ogon: str
) -> str:
    """Treść odmowy zamknięcia miesiąca (kod `rozliczenie.miesiac_niegotowy`).

    Rozdzielenie treści od rzutu: ta sama odmowa ma inny ogon przy
    zamknięciu wbrew ostrzeżeniom (dowolny, podany przez wołającego)
    i przy braku uzasadnienia."""
    return (
        f"Nie można zamknąć miesiąca {okres} — "
        f"{liczebnik(len(problemy), 'warunek', 'warunki', 'warunków')} "
        f"niespełnion{'y' if len(problemy) == 1 else 'e'}:\n"
        f"{_wypunktowanie(problemy)}\n"
        f"{ogon}"
    )


def _komunikat_wysylka_zablokowana(okres: str, problemy: tuple[Problem, ...]) -> str:
    """Treść odmowy wysyłki z niekompletnej księgi
    (kod `rozliczenie.wysylka_zablokowana`)."""
    wypunktowanie = _wypunktowanie(problemy)
    return (
        f"Wysyłka za {okres} zablokowana przez "
        f"{liczebnik(len(problemy), 'problem', 'problemy', 'problemów')} "
        "wcześniejszych kroków:\n"
        f"{wypunktowanie}\n"
        "Deklaracja idzie do urzędu i nie da się jej cofnąć — musi opisywać "
        "księgę kompletną."
    )


def _komunikat_rok_niegotowy(etykieta: str, wg_miesiaca: dict[str, tuple[Problem, ...]]) -> str:
    """Treść odmowy zamknięcia roku albo okresu obrotowego (kod `rozliczenie.rok_niegotowy`)."""
    wszystkie: list[Problem] = []
    for problemy in wg_miesiaca.values():
        for problem in problemy:
            if problem not in wszystkie:
                wszystkie.append(problem)
    ile = len(wszystkie)
    czesci = [
        f"Nie można zamknąć {etykieta} — "
        f"{liczebnik(ile, 'warunek', 'warunki', 'warunków')} "
        f"niespełnion{'y' if ile == 1 else 'e'} w zamkniętych już "
        "miesiącach:"
    ]
    pokazane: list[Problem] = []
    for okres, problemy in wg_miesiaca.items():
        nowe = [problem for problem in problemy if problem not in pokazane]
        if nowe:
            czesci.append(f"  {okres}:")
        for problem in nowe:
            czesci.append(_wypunktowanie((problem,)))
            # Ten sam warunek w kilku miesiącach (zakup bez XML blokuje każdy, w którym mógł leżeć koszt) pisze się
            # raz, pod pierwszym takim miesiącem, z listą pozostałych.
            inne = [o for o, pr in wg_miesiaca.items() if o != okres and problem in pr]
            if inne:
                czesci.append(f"    ten sam warunek też w miesiącach: {', '.join(inne)}")
            pokazane.append(problem)
    czesci.append(
        "Zamknięcia NIE DA SIĘ COFNĄĆ. Zamknięty miesiąc nie znaczy "
        "„sprawdzony na zawsze” — próba wysyłki mogła się otworzyć po "
        "zapieczętowaniu miesiąca i wtedy nikt jej już nie pyta."
    )
    return "\n".join(czesci)


def _komunikat_kontrola_niegotowa(okres: str, problemy: tuple[Problem, ...]) -> str:
    """Treść odmowy oznaczenia kontroli miesiąca jako zakończonej
    (kod `rozliczenie.kontrola_niegotowa`)."""
    wypunktowanie = _wypunktowanie(problemy)
    return (
        f"Kontrola miesiąca {okres} ma "
        f"{liczebnik(len(problemy), 'nierozwiązany problem', 'nierozwiązane problemy', 'nierozwiązanych problemów')}"
        f" — nie można jej oznaczyć jako zakończonej:\n"
        f"{wypunktowanie}"
    )


def _wypunktowanie(problemy: tuple[Problem, ...]) -> str:
    """Lista problemów pod komunikat odmowy — z `rozwiazaniem` przy
    każdym.

    Komunikat, który mówi wyłącznie CO jest nie tak, zostawia człowieka
    przed zamkniętą księgą bez informacji, czym ją odemknąć. Dlatego
    zdanie „CO ZROBIĆ" jedzie razem z opisem, a nie w osobnym miejscu
    dokumentacji."""
    wiersze: list[str] = []
    for problem in problemy:
        numer = f" ({problem.numer_dokumentu})" if problem.numer_dokumentu else ""
        wiersze.append(f"  - {problem.opis}{numer}")
        if problem.rozwiazanie:
            wiersze.append(f"    CO ZROBIĆ: {problem.rozwiazanie}")
    return "\n".join(wiersze)


def liczebnik(ile: int, jeden: str, kilka: str, wiele: str) -> str:
    """Polska odmiana po liczbie: 1 warunek, 2–4 warunki, 5+ warunków.

    Komunikat wyjątku czyta człowiek, a „3 warunek niespełniony" wygląda
    jak usterka programu i podważa zaufanie do reszty zdania."""
    if ile == 1:
        return f"{ile} {jeden}"
    ostatnie_dwie = ile % 100
    ostatnia = ile % 10
    if 2 <= ostatnia <= 4 and not 12 <= ostatnie_dwie <= 14:
        return f"{ile} {kilka}"
    return f"{ile} {wiele}"


def _nalezy_do_okresu(data_tekst: str | None, okres: str) -> bool:
    """Czy zdarzenie datowane `data_tekst` ('RRRR-MM-DD') należy do
    miesiąca `okres` ('RRRR-MM'). **Brak daty odpowiada TAK.**

    To nie jest wygoda implementacji, tylko ta sama zasada, co status
    „Nieznane": warunku NIEPOTWIERDZONEGO nie wolno policzyć jako
    spełniony. Dokument bez daty i faktura bez `data_wystawienia` mogą
    należeć do zamykanego miesiąca — program nie umie dowieść, że nie
    należą, więc nie umie dowieść, że wolno miesiąc zapieczętować.

    Odwrotne domyślenie (brak daty = „nie ten miesiąc") jest gorsze i
    błędem: dla `data_wystawienia = NULL` porównanie
    `str(None)[:7] != okres` wychodziłoby prawdą, więc otwarta,
    nierozstrzygnięta próba wysyłki przechodziłaby **niezauważona przez
    wszystkie miesiące naraz** — czyli dokładnie ten stan „wysłane,
    nieujęte", przed którym cała ta bramka ma bronić.

    Cena tego domyślenia — jeden dokument bez daty blokuje każdy miesiąc
    — jest przyjęta świadomie, bo **istnieje droga wyjścia**: uzupełnić
    datę albo zaksięgować dokument. Tym różni się od miękkiego duplikatu,
    którego program nie umie rozstrzygnąć żadnym działaniem użytkownika i
    który dlatego jest blokadą OBCHODZALNĄ (`Problem.obchodzalna`) —
    inaczej byłby blokadą wieczną."""
    if not data_tekst:
        return True
    return data_tekst[:7] == okres


#: `rodzaj` dokumentu (`dokumenty.model.RodzajDokumentu`), dla których
#: „zaksięgowanie" (powiązanie z encją) w ogóle ma dokąd trafić.
#:
#: `encja_typ` (CHECK migracji 0019/0026) dopuszcza cztery wartości —
#: `faktura_sprzedazy`, `faktura_zakupu`, `wyciag_bankowy`, `srodek_
#: trwaly` — a `rodzaj` ma ich pięć, bo dochodzą `upo` i `inny`. Dla tych
#: dwóch blokada „zaksięguj ten dokument" byłaby warunkiem, którego żaden
#: kod NIGDY nie spełni — to nie brakująca funkcja, to sprzeczność ze
#: schematem, dowiedziona przez `CHECK`, nie przez „tak zdecydowaliśmy".
#: `wyciag_bankowy` ma gdzie się powiązać (encja_typ go dopuszcza), ale
#: nie blokuje z INNEGO powodu: `_problemy_bank` niżej już rozstrzygnął
#: ten sam obiekt — „wyciąg bankowy nie jest dowodem księgowym" — a dwie
#: sprzeczne odpowiedzi w tym samym pliku na to samo pytanie byłyby
#: usterką, nie rozstrzygnięciem.
# ---------------------------------------------------------------------
# Który tor liczy ten miesiąc
#
# Rozgałęzienie stoi TUTAJ, a nie w wołających: `stan_miesiaca` zostaje
# jedynym wejściem obu form prawnych (wzorzec
# `jpk/v7m.py:399-424`). Gdyby wyboru dokonywał wołający, robiłoby go
# okno — czyli dokładnie to, czego zabrania reguła twarda 4.
# ---------------------------------------------------------------------


def _powod_braku_zrodel(cfg: Konfiguracja) -> str:
    """Zdanie o braku źródeł dla toru ksiąg handlowych: pusty napis, gdy źródłem są wpisy KPiR (`zrodla_kpir`)."""
    return POWOD_BRAKU_ZRODEL_KSIEGI if _prowadzi_ksiegi(cfg) else ""


def _prowadzi_ksiegi(cfg: Konfiguracja) -> bool:
    """Czy ten podmiot prowadzi księgi rachunkowe — jedno pytanie o tor.

    Odpowiada `uslugi.ksiegi_dokumenty.prowadzi_ksiegi_handlowe` —
    a nie własny odczyt `cfg.forma_prawna`: tamta funkcja czyta surowy
    słownik konfiguracji i na configu SPRZED pola `forma_prawna` zwraca
    `False` zamiast odmówić — a `stan_miesiaca` woła się przy każdym
    otwarciu pięciu ekranów i odmowa z tego miejsca zabrałaby właścicielowi
    cały pasek kroków."""
    return uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)


def _granice_miesiaca(okres: str) -> tuple[date, date]:
    rok = int(okres[:4])
    miesiac = int(okres[5:7])
    return (
        date(rok, miesiac, 1),
        date(rok, miesiac, calendar.monthrange(rok, miesiac)[1]),
    )


def _miesiace_okresu_obrotowego(okres: ksiegi_model.OkresObrotowy) -> list[str]:
    """Miesiące ('RRRR-MM') okresu obrotowego, od pierwszego do ostatniego.

    Wymaganie: rok spółki to okres obrotowy, nie kalendarz. Okres
    dłuższy niż dwanaście miesięcy (pierwszy rok spółki założonej w drugiej
    połowie roku) daje tu więcej niż dwanaście pozycji — i tak ma być."""
    wynik: list[str] = []
    rok, miesiac = okres.data_od.year, okres.data_od.month
    while (rok, miesiac) <= (okres.data_do.year, okres.data_do.month):
        wynik.append(f"{rok}-{miesiac:02d}")
        rok, miesiac = (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)
    return wynik


#: Operacja miękkiego domknięcia miesiąca w `dziennik_zdarzen`
# Nazwa jest częścią kontraktu — to po niej właściciel
#: i test odbiorczy szukają śladu; zmiana napisu unieważnia oba.
ZDARZENIE_DOMKNIECIE_MIESIACA = "rozliczenie_miesiac_domkniety"


def _domkniecie_miekkie_ts(conn: sqlite3.Connection, okres: str) -> str:
    """Znacznik czasu ostatniego miękkiego domknięcia `okres` albo pusty
    napis — czysty odczyt `dziennik_zdarzen`.

    Miękkie domknięcie NIE MA własnej tabeli i mieć jej nie ma:
    pieczęć jest jedna, roczna (`uslugi.ksiegi.zamknij_okres`, migracja
    0036), a miesiąc zostawia wyłącznie ślad. Kolumna `dane_po` jest
    tekstem JSON-a, więc filtr idzie `LIKE` po zapisanym okresie — pole
    `okres` zapisuje `domknij_miesiac` niżej i nikt inny."""
    poprzednie_row_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersz = conn.execute(
            "SELECT ts FROM dziennik_zdarzen WHERE operacja = ? "
            "AND dane_po LIKE ? ORDER BY id DESC LIMIT 1",
            (ZDARZENIE_DOMKNIECIE_MIESIACA, f'%"okres": "{okres}"%'),
        ).fetchone()
    finally:
        conn.row_factory = poprzednie_row_factory
    return "" if wiersz is None else str(wiersz["ts"] or "")


def _dekrety_miesiaca(
    conn: sqlite3.Connection, okres: str, okres_obrotowy: ksiegi_model.OkresObrotowy
) -> list[sqlite3.Row]:
    """Dekrety, których dzień OPERACJI wypada w `okres`.

    Data operacji, nie data zaksięgowania — to ona wyznacza okres
    obrotowy dekretu (`__main__` przy `ksiegi dekret ksieguj`) i to ona
    mówi, do którego miesiąca zdarzenie gospodarcze należy. Dekret
    zaksięgowany z opóźnieniem nadal jest zdarzeniem swojego miesiąca."""
    pierwszy, ostatni = _granice_miesiaca(okres)
    return uslugi_ksiegi.daty_dekretow(conn, okres_obrotowy.id, pierwszy, ostatni)


def _opis_bez_wykonania(faktura: ksef_widok.WierszFakturyZakupu) -> str:
    """Opis zakupu bez XML. Numer faktury nie wchodzi tu: `_wypunktowanie` dopisuje go z `numer_dokumentu`, a komunikat
    odmowy ma wymienić fakturę raz."""
    return (
        "Faktura zakupu z KSeF bez czytelnego pliku XML: nie wiadomo, w którym "
        f"miesiącu leży koszt, a może to ten; wystawiona {faktura.data_wystawienia}."
    )


def _zakupy_roku(conn: sqlite3.Connection, rok: int) -> tuple[ksef_widok.WierszFakturyZakupu, ...]:
    """Lista zakupów roku raz na blok `jeden_odczyt`: każdy miesiąc roku czyta ją osobno bez pamięci."""
    return odczyt.raz(
        ("_zakupy_roku", id(conn), rok),
        lambda: ksef_widok.faktury_zakupu_roku(conn, rok),
    )


def _zakupy_miesiaca(conn: sqlite3.Connection, okres: str) -> tuple[ksef_widok.WierszFakturyZakupu, ...]:
    """Zakupy miesiąca raz na blok `jeden_odczyt` (kolejność bez zmian)."""
    return odczyt.raz(
        ("_zakupy_miesiaca", id(conn), okres),
        lambda: ksef_widok.faktury_zakupu_miesiaca(conn, okres),
    )


def _niezaksiegowane(
    cfg: Konfiguracja, conn: sqlite3.Connection
) -> tuple[uslugi_faktury.FakturaNiezaksiegowana, ...]:
    """Faktury sprzedaży bez wpisu raz na blok `jeden_odczyt`. Tor ksiąg pyta o dekret, KPiR o wpis w KPiR."""
    return odczyt.raz(
        ("_niezaksiegowane", id(conn), id(cfg)),
        lambda: tuple(
            uslugi_ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn)
            if _prowadzi_ksiegi(cfg)
            else uslugi_faktury.niezaksiegowane(cfg, conn)
        ),
    )


def _rozwiazanie_ksiegi_sprzedazy(conn: sqlite3.Connection, faktura: uslugi_faktury.FakturaNiezaksiegowana) -> str:
    """Podpowiedź dla faktury sprzedaży bez dekretu w księgach spółki. Korekta (FK) niesie storno pierwotnej, więc
    ręczny dekret sprzedaży jej nie zrobi: odmawia. Dokończenie zapisuje storno i dekret razem."""
    if uslugi_ksiegi_dokumenty.seria_faktury_sprzedazy(conn, faktura.faktura_id) == "FK":
        return (
            f"dokończ księgowanie korekty {faktura.numer} — polecenie zapisuje storno i dekret razem, "
            "a drugiej korekty nie wystawiaj:\n        python -m eliczydlo "
            f"{uslugi_ksiegi_dokumenty.polecenie_dokonczenia(faktura.faktura_id)}"
        )
    return (
        f"zadekretuj fakturę {faktura.numer} w dzienniku — "
        "dekret wiąże ją z księgami i zdejmuje tę blokadę:\n"
        "        python -m eliczydlo ksiegi dekret sprzedaz "
        f"--faktura-id {faktura.faktura_id} "
        "--konto-przychodu KONTO --termin RRRR-MM-DD"
    )


def _problemy_dokumenty(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, rok: int
) -> list[Problem]:
    """Krok 1 — dowody, które przyszły, a nie stały się wpisem, oraz
    dowody, które mogły stać się wpisem dwa razy.

    Dwa pierwsze źródła blokują i zamknięcie, i wysyłkę: dowód kosztowy
    poza księgą zaniża koszty miesiąca, więc zapieczętowana księga byłaby
    nieprawdziwa, a deklaracja z niej — nieprawdziwa wobec urzędu.

    Trzecie, miękkie duplikaty, blokuje wyłącznie zamknięcie i jest
    obchodzalne — uzasadnienie przy `Problem` i przy
    `uslugi.dokumenty.nierozstrzygniete_duplikaty_okresu` (NIE
    `mozliwe_duplikaty_okresu` — ta druga nie wie nic o rozstrzygnięciach
    i zwraca każdą parę zawsze, więc żadne „To różne dokumenty" nigdy
    by tu blokady nie zdjęło).

    ## Dwa kody, nie jeden 

    „Brak daty" i „brak powiązania" nie mogą dzielić jednego kodu i jednego
    `rozwiazanie`, które podpowiadałoby `ustaw-date` również dokumentowi z
    datą już poprawną. Dla dokumentu
    BEZ daty `ustaw-date` faktycznie coś zdejmuje — zawęża, do którego
    JEDNEGO miesiąca dokument w ogóle należy (`_nalezy_do_okresu` niżej:
    brak daty = należy do KAŻDEGO). Ale `dokumenty.model.niezaksiegowane`
    filtruje wyłącznie po `encja_typ IS NULL` — ustawienie daty NIGDY nie
    zdejmuje blokady TEGO miesiąca, tylko przenosi ją do innego. Użytkownik
    klikający „Ustaw datę" na cudzy komunikat kończyłby z datą ustawioną i
    blokadą wciąż na miejscu, bez śladu dlaczego. `dokument_bez_daty` i
    `dokument_niepowiazany` niżej niosą osobne, uczciwe `rozwiazanie` —
    pierwsze wskazuje `ustaw-date` (i mówi wprost, że to nie koniec),
    drugie wskazuje `dokumenty powiaz`.

    ## Jedna gałąź, nie dwie funkcje

    Rozgałęzienie po torze księgowym dotyczy tu WYŁĄCZNIE podpowiedzi
    naprawy: `kpir zaksieguj zakup` odmówi spółce (brama `uslugi.kpir
    .wymagaj_kpir`), więc ekran spółki odsyłałby do polecenia,
    które kończy się odmową. Sam WARUNEK — dowód leżący bez księgowania —
    jest dla obu form ten sam i drugiej implementacji nie dostaje."""
    ksiegi_handlowe = _prowadzi_ksiegi(cfg)
    problemy: list[Problem] = []

    for dokument in uslugi_dokumenty.lezace_bez_ksiegowania(conn):
        if dokument.rodzaj not in uslugi_dokumenty.RODZAJE_WYMAGAJACE_KSIEGOWANIA:
            continue
        # Kopia, którą właściciel rozstrzygnął jako duplikat zaksięgowanej faktury, nie blokuje miesiąca:
        # jej odpowiednik jest w księdze, a bramka brała ją za dokument bez wpisu.
        if uslugi_dokumenty.kopia_zaksiegowanego_duplikatu(conn, dokument.id):
            continue
        if not _nalezy_do_okresu(dokument.data_dokumentu, okres):
            continue
        if not dokument.data_dokumentu:
            problemy.append(
                Problem(
                    kod="dokument_bez_daty",
                    krok=1,
                    priorytet="Wysoki",
                    numer_dokumentu=dokument.numer_dokumentu or f"dokument #{dokument.id}",
                    opis=(
                        "Dokument zarejestrowany, BEZ DATY — nie wiadomo, do którego "
                        "miesiąca należy, więc blokuje KAŻDY miesiąc, dopóki jej nie ma"
                    ),
                    etykieta_akcji="Uzupełnij datę",
                    cel_nawigacji="Dokumenty",
                    blokuje_zamkniecie=True,
                    blokuje_wysylke=True,
                    obchodzalna=False,
                    rozwiazanie=(
                        f"uzupełnij datę dokumentu #{dokument.id}:\n"
                        f"        python -m eliczydlo dokumenty ustaw-date --id {dokument.id} "
                        "--data RRRR-MM-DD\n"
                        "    (nie zadziała na dokumencie już zaksięgowanym ani gdy stara/"
                        "nowa data wypada w miesiącu już zamkniętym); SAMO USTAWIENIE DATY "
                        "NIE ZDEJMUJE blokady tego miesiąca — dokument z poprawną datą nadal "
                        "wymaga powiązania, patrz problem `dokument_niepowiazany`, który "
                        "wtedy się pojawi"
                    ),
                )
            )
        else:
            problemy.append(
                Problem(
                    kod="dokument_niepowiazany",
                    krok=1,
                    priorytet="Wysoki",
                    numer_dokumentu=dokument.numer_dokumentu or f"dokument #{dokument.id}",
                    opis="Dokument zarejestrowany, nigdzie niezaksięgowany",
                    etykieta_akcji="Zaksięguj",
                    cel_nawigacji="Dokumenty",
                    blokuje_zamkniecie=True,
                    blokuje_wysylke=True,
                    obchodzalna=False,
                    rozwiazanie=(
                        f"powiąż dokument #{dokument.id} z wpisem w księdze, na który "
                        "został zaksięgowany:\n"
                        f"        python -m eliczydlo dokumenty powiaz --id {dokument.id} "
                        "--encja-typ faktura_zakupu --encja-id N\n"
                        "    (--encja-typ: faktura_sprzedazy / faktura_zakupu / "
                        "wyciag_bankowy / srodek_trwaly — czym ten dokument faktycznie "
                        "jest w księdze; --encja-id: id tej encji w jej własnej tabeli); "
                        "wszystkie leżące wypisuje `python -m eliczydlo dokumenty lezace`"
                    ),
                )
            )

    # Spółka liczy zakup dniem, którym dekret go datuje (`data_ksiegowa_zakupu`: dzień operacji, a gdy ten leży
    # w zamkniętym okresie, dzień wystawienia), więc przegląda rok następny. JDG (KPiR) zostaje przy dniu
    # wystawienia, jak dotąd.
    if ksiegi_handlowe:
        zakupy = [f for r in (rok, rok + 1) for f in _zakupy_roku(conn, r)]
        zakupy = [f for f in zakupy if not ksef_widok.wykonanie_nieustalone(f)]
        # Zakup bez dnia wykonania może leżeć w każdym miesiącu od początku do wystawienia, więc zgłasza go każdy
        # taki miesiąc, tak jak faktura bez daty blokuje każdy miesiąc. Nie datuje go wystawieniem.
        # W zamkniętym okresie zakup bez XML do tego miesiąca już nie wejdzie, więc go nie zgłasza.
        if not czy_miesiac_zamkniety(cfg, conn, okres):
            zakupy += ksef_widok.zakupy_bez_wykonania_od(conn, _granice_miesiaca(okres)[0])
    else:
        # JDG datuje zakup dniem wystawienia, więc lista miesiąca to cały zbiór do sprawdzenia.
        zakupy = list(_zakupy_miesiaca(conn, okres))
    for faktura in zakupy:
        bez_wykonania = ksiegi_handlowe and ksef_widok.wykonanie_nieustalone(faktura)
        if not bez_wykonania:
            miesiac_zakupu = (
                ksef_widok.data_ksiegowa_zakupu(conn, faktura).strftime("%Y-%m")
                if ksiegi_handlowe
                else faktura.data_wystawienia[:7]
            )
            if miesiac_zakupu != okres:
                continue
        if not faktura.mozna_zaksiegowac:
            continue
        problemy.append(
            Problem(
                kod="zakup_niezaksiegowany",
                krok=1,
                priorytet="Wysoki",
                numer_dokumentu=faktura.numer_faktury,
                # Zdanie JEDNOLINIJKOWE. Cztery ekrany wkładają `opis`
                # wprost do `QTableWidgetItem` (`kontrola_miesiaca.py`,
                # `dokumenty.py`, `wysylki_miesiaca.py`, `bank.py`), a ten
                # pokazuje wyłącznie pierwszą linię — polecenie z drugiej
                # nie dochodziło do nikogo, kto patrzy na ekran, a wcięcie
                # ośmiu spacji robiło dziurę w komórce. Polecenie mieszka
                # w `rozwiazanie` (`QLabel`, `wysylki_miesiaca.py:585`),
                # tak samo jak w `_pominiete_faktury_zakupu` niżej — to
                # jest konwencja tego modułu.
                opis=_opis_bez_wykonania(faktura)
                if bez_wykonania
                else (
                    f"Faktura zakupu {faktura.numer_faktury!r} pobrana z KSeF, "
                    f"jeszcze niezaksięgowana — sprzedawca: "
                    f"{faktura.sprzedawca_nazwa or '(brak)'} "
                    f"(NIP {faktura.sprzedawca_nip or '(brak)'}), brutto "
                    f"{formatuj_kwote(faktura.brutto)} zł, wystawiona "
                    f"{faktura.data_wystawienia}."
                ),
                etykieta_akcji="Zaksięguj",
                cel_nawigacji="Faktury zakupu",
                blokuje_zamkniecie=True,
                blokuje_wysylke=True,
                obchodzalna=False,
                rozwiazanie=uslugi_ksiegi.wyjscie_bez_xml_zakupu(conn, faktura)
                if bez_wykonania
                else (
                    uslugi_ksiegi_dokumenty.droga_korekty_zaliczki(conn, faktura.id)
                    if ksiegi_handlowe and faktura.rodzaj_faktury == "KOR_ZAL"
                    else _ZALICZKA_W_WALUCIE_OBCEJ_BEZ_DEKRETU
                    if ksiegi_handlowe and faktura.rodzaj_faktury == "ZAL" and faktura.waluta != "PLN"
                    else (
                    (
                        "zadekretuj tę fakturę w dzienniku — dopóki nie wejdzie "
                        "do ksiąg, blokuje domknięcie miesiąca i wysyłkę:\n"
                        "        python -m eliczydlo ksiegi dekret zakup "
                        f"--faktura-id {faktura.id} "
                        f"{'--konto-zaliczek' if faktura.rodzaj_faktury == 'ZAL' else '--konto-kosztu'} KONTO "
                        "--termin RRRR-MM-DD --odliczenie pelne|brak|czesciowe "
                        "(czesciowe tylko z --proporcja P --podstawa-czesciowego "
                        "art90|szacunek_ust8|pojazd_86a|prewspolczynnik_86_2a) "
                        "--srodek-trwaly tak|nie\n"
                        "    (--odliczenie i --srodek-trwaly są OBOWIĄZKOWE i "
                        "nie mają wartości domyślnej: faktura nie mówi, czy "
                        "prawo do odliczenia jest pełne ani czy zakup dotyczy "
                        "środka trwałego, a to drugie rozstrzyga o kolumnach "
                        "K_40/K_41 zamiast K_42/K_43 w JPK_V7M)"
                    )
                    if ksiegi_handlowe
                    else (
                        "zaksięguj tę fakturę w KPiR — dopóki nie wejdzie do "
                        "księgi, blokuje zamknięcie miesiąca i wysyłkę:\n"
                        "        python -m eliczydlo kpir zaksieguj zakup "
                        f"--faktura-id {faktura.id} --miesiac {okres}"
                    )
                    )
                ),
            )
        )

    problemy.extend(_pominiete_faktury_zakupu(conn, okres))
    problemy.extend(_problemy_duplikatow(conn, okres))
    problemy.extend(_problemy_rodzaju_ksef(conn, okres))
    return problemy


#: Niezaksięgowana zaliczka w walucie obcej: program jej nie zadekretuje na konto zaliczek, więc nie podaje polecenia
#: z `--konto-zaliczek`, którego by odmówił. Blokada miesiąca zostaje do chwili, gdy zapis trafi do ksiąg.
_ZALICZKA_W_WALUCIE_OBCEJ_BEZ_DEKRETU = (
    "Zaliczka w walucie obcej: program nie zadekretuje jej na konto zaliczek "
    "(`ksiegi.zaliczka_waluta_obca_nieobslugiwana`). Zaksięguj ją poza programem; "
    "dopóki nie wejdzie do ksiąg, blokuje domknięcie miesiąca i wysyłkę."
)


def _rozwiazanie_zaliczki_w_koszcie(
    conn: sqlite3.Connection, *, faktura_id: int, rodzaj: str, waluta: str, dekret_id: int
) -> str:
    """Rozwiązanie problemu `zakup_zaliczka_w_koszcie`.

    Zaliczka w PLN dostaje storno i ponowny dekret na konto zaliczek. Korekta zaliczki (KOR_ZAL) nie ma dekretu
    zaliczkowego, więc dostaje storno i drogę ręczną. Wiersz rejestru VAT zostaje po stornie, więc VAT nie wchodzi drugi
    raz. Zaliczka w walucie obcej nie ma ścieżki w programie: jej ponowne zadekretowanie odmawia
    (`ksiegi.zaliczka_waluta_obca_nieobslugiwana`), więc tekst nie każe stornować."""
    if waluta != "PLN":
        return (
            "Zaliczka w walucie obcej: program nie zadekretuje jej ponownie na konto zaliczek "
            "(`ksiegi.zaliczka_waluta_obca_nieobslugiwana`), więc storno dekretu "
            f"{dekret_id} nie ma tu ścieżki w programie. Poprawę przygotowuje człowiek poza programem."
        )
    storno = (
        f"Stornuj dekret: `ksiegi dekret storno --dekret {dekret_id} --data-ksiegowania RRRR-MM-DD "
        "--opis \"zaliczka w koszcie\"`. "
    )
    if rodzaj == "KOR_ZAL":
        return (
            storno
            + "Wiersz rejestru VAT zostaje po stornie, więc VAT korekty nie wolno liczyć drugi raz. "
            + uslugi_ksiegi_dokumenty.droga_korekty_zaliczki(conn, faktura_id)
        )
    return (
        storno
        + f"Potem zadekretuj fakturę ponownie na konto zaliczek: `ksiegi dekret zakup --faktura-id {faktura_id} "
        "--konto-zaliczek KONTO --termin RRRR-MM-DD --odliczenie pelne|brak` albo `--odliczenie czesciowe "
        "--proporcja P --podstawa-czesciowego art90|szacunek_ust8|pojazd_86a|prewspolczynnik_86_2a` "
        "(z tym samym odliczeniem VAT co przy stornowanym dekrecie), i `--srodek-trwaly tak|nie`. "
        "Zapłaconą fakturę odblokuje wcześniejsze storno dekretu zapłaty. Jeśli faktura końcowa jest już w księgach, "
        f"stornuj ją przed zaliczką, a po zaliczce zadekretuj ją z `--zaliczka {faktura_id}`."
    )


def _problemy_rodzaju_ksef(conn: sqlite3.Connection, okres: str) -> list[Problem]:
    """Korekty i zaliczki zakupu z KSeF zaksięgowane, zanim program poznał ich rodzaj (migracja 0488).

    Wiersz dziennika `ksef_rodzaj_poprawiony` wskazuje, gdzie zapis poszedł: wpis KPiR albo dekret. Korekta w KPiR
    wchodzi jak zwykły zakup w miesiącu swojego wpisu. Zaliczka w kosztach to dekret na koszt. Problem zostaje, dopóki
    zapis jest w księgach: znika po stornie dekretu. Wpisu KPiR program nie cofa, więc jego poprawa idzie poza programem.
    Czysty odczyt."""
    problemy: list[Problem] = []
    korekty_kpir = conn.execute(
        """
        SELECT f.numer_faktury
          FROM dziennik_zdarzen AS z
          JOIN faktura_zakupu AS f ON f.id = z.encja_id
          JOIN kpir_wpis AS w ON w.id = json_extract(z.dane_po, '$.kpir_wpis_id')
         WHERE z.operacja = 'ksef_rodzaj_poprawiony' AND z.encja = 'faktura_zakupu'
           AND w.zrodlo_typ = 'faktura_zakupu' AND w.zrodlo_id = f.id AND w.miesiac = ?
           AND f.rodzaj_faktury IN ('KOR', 'KOR_ZAL', 'KOR_ROZ')
         ORDER BY z.id
        """,
        (okres,),
    ).fetchall()
    for (numer,) in korekty_kpir:
        problemy.append(
            Problem(
                kod="zakup_korekta_zly_rodzaj",
                krok=1,
                priorytet="Wysoki",
                numer_dokumentu=numer,
                opis=(
                    f"Korekta zakupu {numer} została zaksięgowana jak zwykła faktura, bo program źle odczytał "
                    "jej rodzaj z KSeF."
                ),
                etykieta_akcji="Sprawdź",
                cel_nawigacji="Faktury zakupu",
                blokuje_zamkniecie=False,
                blokuje_wysylke=False,
                obchodzalna=False,
                rozwiazanie=(
                    f"Wpis jest w miesiącu {okres}. Przy przyczynie `pozostale` koszt korekty należy do miesiąca "
                    "otrzymania (art. 22 ust. 7c ustawy o PIT), a nadwyżka ponad koszty tego miesiąca jest przychodem "
                    "(art. 22 ust. 7d). Przy przyczynie `blad_rachunkowy` koszt należy do miesiąca faktury pierwotnej. "
                    "Wpis w innym miesiącu trzeba poprawić poza programem: program tego wpisu dziś nie cofnie. "
                    "Sprawdź przyczynę korekty. VAT jest poprawny."
                ),
            )
        )

    zaliczki_w_koszcie = conn.execute(
        """
        SELECT f.id, f.numer_faktury, f.rodzaj_faktury, f.waluta, d.id
          FROM dziennik_zdarzen AS z
          JOIN faktura_zakupu AS f ON f.id = z.encja_id
          JOIN dekret AS d ON d.id = json_extract(z.dane_po, '$.dekret_id')
         WHERE z.operacja = 'ksef_rodzaj_poprawiony' AND z.encja = 'faktura_zakupu'
           AND d.status = 'zatwierdzony' AND substr(d.data_operacji, 1, 7) = ?
           AND f.rodzaj_faktury IN ('ZAL', 'KOR_ZAL')
         ORDER BY z.id
        """,
        (okres,),
    ).fetchall()
    for faktura_id, numer, rodzaj, waluta, dekret_id in zaliczki_w_koszcie:
        problemy.append(
            Problem(
                kod="zakup_zaliczka_w_koszcie",
                krok=1,
                priorytet="Wysoki",
                numer_dokumentu=numer,
                opis=f"Faktura {numer} dotyczy zaliczki, a stoi w kosztach (dekret {dekret_id}).",
                etykieta_akcji="Popraw",
                cel_nawigacji="Faktury zakupu",
                blokuje_zamkniecie=True,
                blokuje_wysylke=False,
                obchodzalna=True,
                rozwiazanie=_rozwiazanie_zaliczki_w_koszcie(
                    conn, faktura_id=faktura_id, rodzaj=rodzaj, waluta=waluta, dekret_id=dekret_id
                ),
            )
        )
    return problemy


def _pominiete_faktury_zakupu(conn: sqlite3.Connection, okres: str) -> list[Problem]:
    """Faktury zakupu, o których właściciel powiedział „nie księguję"
    (migracja 0039) — pozycja INFORMACYJNA, nieblokująca.

    Blokady te faktury już nie stanowią: pętla wyżej odsiewa je na
    `not faktura.mozna_zaksiegowac`, bo `ksef.widok` liczy to pole
    z uwzględnieniem pominięcia. Ale zniknięcie ich z wyniku bez śladu
    byłoby ukryciem decyzji: właściciel patrzący na `rozliczenie status`
    zobaczyłby czysty miesiąc i nie miałby skąd wiedzieć, że czystość
    bierze się z decyzji, a nie z zaksięgowania.

    Osobna funkcja, nie gałąź w pętli wyżej, z dwóch powodów. Pierwszy:
    tamta pętla odrzuca fakturę pominiętą PRZED konstruktorem `Problem`,
    więc gałąź musiałaby odwrócić własny filtr. Drugi: `Problem` nie
    dostaje ani jednego nowego pola — „informacyjna" to trzy istniejące
    pola ustawione razem (`blokuje_zamkniecie=False`,
    `blokuje_wysylke=False`, `priorytet="Niski"`), a tę kombinację ma już
    w programie `_problemy_bank`."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT f.id, f.numer_faktury, p.powod
          FROM pominiecie_faktury_zakupu AS p
          JOIN faktura_zakupu AS f ON f.id = p.faktura_zakupu_id
         WHERE substr(f.data_wystawienia, 1, 7) = ?
         ORDER BY f.id
        """,
        (okres,),
    ).fetchall()
    if not wiersze:
        return []

    return [
        Problem(
            kod="zakup_pominiety",
            krok=1,
            priorytet="Niski",
            numer_dokumentu=str(w["numer_faktury"]),
            # Zdanie SAMODZIELNE, komplet w jednym polu: ekran czyta
            # `problem.opis` wprost i nie skleja go z niczym. Licznik
            # („Pominięte (nieblokujące): N") jest NAGLÓWKIEM listy, nie
            # częścią zdania o pojedynczej fakturze — powtórzony przy każdym
            # wierszu mówiłby „3" trzy razy z rzędu.
            opis=(
                f"Faktura zakupu {w['numer_faktury']} (id {w['id']}) NIE zostanie "
                f"zaksięgowana na wyraźną decyzję: {w['powod']}. Faktura zostaje "
                "w bazie i istnieje w KSeF; nie blokuje zamknięcia ani wysyłki."
            ),
            etykieta_akcji="Pokaż",
            cel_nawigacji="Faktury zakupu",
            blokuje_zamkniecie=False,
            blokuje_wysylke=False,
            obchodzalna=False,
            rozwiazanie=(
                "nic do zrobienia — to zapisana decyzja, nie usterka. Żeby "
                "ją odwrócić i przywrócić fakturę do zaksięgowania:\n"
                "        python -m eliczydlo ksef cofnij-pominiecie "
                f"--faktura-id {w['id']}"
            ),
        )
        for w in wiersze
    ]


def _oba_w_ksiegach(conn: sqlite3.Connection, pierwszy: Dokument, drugi: Dokument) -> bool:
    """Czy OBA dokumenty pary mają faktyczny zapis w księgach. Samo powiązanie (`encja_typ`) tego nie daje."""
    return uslugi_dokumenty.zapisany_w_ksiegach(conn, pierwszy) and uslugi_dokumenty.zapisany_w_ksiegach(
        conn, drugi
    )


def _podwojony_wpis_duplikatu(pierwszy: Dokument, drugi: Dokument, *, oba_w_ksiegach: bool) -> str:
    """Zdanie o podwójnym wpisie, gdy OBA dokumenty pary mają zapis w księdze (werdykt `duplikat` ich nie cofa).
    Puste w pozostałych przypadkach: powiązanie bez zapisu nie jest kosztem, więc werdykt zdejmuje blokadę."""
    if not oba_w_ksiegach:
        return ""
    kwota = (
        formatuj_kwote(Decimal(pierwszy.kwota_brutto))
        if pierwszy.kwota_brutto is not None
        else "nieznana"
    )
    return (
        f" Oba są już w księdze, więc koszt jest podwojony (kwota brutto {kwota} zł). "
        "Blokada zostaje, dopóki jeden wpis nie zostanie wystornowany (przy zakupie także wycofany jego wiersz VAT)."
    )


def _rozwiazanie_duplikatu(pierwszy: Dokument, drugi: Dokument, *, oba_w_ksiegach: bool) -> str:
    """Wskazówka do blokady `duplikat_dokumentu`. Przy dwóch zapisach w księdze nie odsyła do wersji
    (korekta by nie pomogła), tylko do decyzji właściciela."""
    if oba_w_ksiegach:
        wycofanie = (
            ", potem wycofanie wiersza rejestru VAT zakupu: "
            "`python -m eliczydlo ksiegi dekret wycofaj-vat --dekret <id dekretu>`"
            if pierwszy.rodzaj == "faktura_zakupu"
            else ""
        )
        return (
            "oba dokumenty mają wpis w księdze. Jeżeli to dwie różne faktury, nic nie trzeba stornować: oznacz parę jako różne dokumenty "
            f"`python -m eliczydlo dokumenty nie-duplikat --dokument {pierwszy.id} --porownany-z {drugi.id}`. "
            "Jeżeli to ta sama faktura, jeden wpis trzeba zdjąć: najpierw storno dekretu "
            "`python -m eliczydlo ksiegi dekret storno --dekret <id dekretu> --data-ksiegowania RRRR-MM-DD "
            "--opis \"...\"`"
            f"{wycofanie}. Potem oznacz parę jako duplikat, żeby blokada zeszła: "
            f"`python -m eliczydlo dokumenty duplikat --dokument <id zdjętego> --duplikat-z <id zostawionego>` "
            f"(id {pierwszy.id} i {drugi.id}). Id dekretu: `python -m eliczydlo ksiegi dekret lista --okres <id okresu>`. "
            "KPiR nie ma storna zakupu, więc tam blokadę zdejmuje tylko świadome zamknięcie z `--mimo-ostrzezen` "
            "i `--uzasadnienie`"
        )
    return (
        "obejrzyj łańcuch wersji obu:\n"
        f"        python -m eliczydlo dokumenty wersje {pierwszy.id}\n"
        f"        python -m eliczydlo dokumenty wersje {drugi.id}\n"
        "    jeżeli jeden jest korektą drugiego, powiąż je jako wersje "
        "— powiązane wersje przestają być duplikatem i blokada znika "
        "sama"
    )


def _problemy_duplikatow(conn: sqlite3.Connection, okres: str) -> list[Problem]:
    """Miękkie duplikaty okresu — jedna z dwóch bramek, które
    wcześniej stały przed zamknięciem miesiąca osobno.

    Blokada jest OBCHODZALNA i to jest cała jej istota: program nie ma
    kolumny „obejrzałem, to nie duplikat", więc bez furtki miesiąc z
    dwiema kopiami tej samej faktury byłby nie do zamknięcia na zawsze.
    Nie blokuje za to WYSYŁKI — `waliduj_gotowosc_wysylki` furtki nie ma
    i nie powinna mieć (deklaracji do urzędu nie da się cofnąć), więc
    sygnał, którego program nie umie rozstrzygnąć sam, zamknąłby drogę do
    urzędu bez wyjścia."""
    return [
        Problem(
            kod="duplikat_dokumentu",
            krok=1,
            priorytet="Średni",
            numer_dokumentu=pierwszy.numer_dokumentu or "",
            opis=(
                f"Numer {pierwszy.numer_dokumentu!r} od kontrahenta "
                f"{pierwszy.kontrahent_nip} noszą dwa dokumenty "
                f"(id: {pierwszy.id}, {drugi.id}) — mogą być jednym "
                "zdarzeniem policzonym dwa razy."
                + _podwojony_wpis_duplikatu(
                    pierwszy, drugi, oba_w_ksiegach=_oba_w_ksiegach(conn, pierwszy, drugi)
                )
            ),
            etykieta_akcji="Porównaj",
            cel_nawigacji="Dokumenty",
            blokuje_zamkniecie=True,
            blokuje_wysylke=False,
            obchodzalna=True,
            rozwiazanie=_rozwiazanie_duplikatu(
                pierwszy, drugi, oba_w_ksiegach=_oba_w_ksiegach(conn, pierwszy, drugi)
            ),
        )
        for pierwszy, drugi in uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(
            conn, okres=okres
        )
    ]


def _problemy_bank(conn: sqlite3.Connection, okres: str) -> list[Problem]:
    """Krok 2 — pozycje wyciągu bez powiązania z fakturą.

    ODCZYT: `uslugi.bank.nierozliczone_pozycje`, nie
    `bank.dopasowanie.dopasuj_wszystkie` — ta druga liczy to samo, ale
    przy okazji ZAPISUJE dopasowania „pewne" i wpis do dziennika, więc
    wołanie jej przy rysowaniu ekranu mutowałoby bazę od patrzenia.

    Nie blokują — uzasadnienie w docstringu `Problem`.

    Zatwierdzona PROWIZJA znika z tej listy i NIE daje problemu kroku: zostaje
    jako klasyfikacja bez wpisu KPiR, a problem bez obejścia zawieszałby status
    kroku Bank na stałe. Ślad zostaje w rozstrzygniętych propozycjach (rodzaj „prowizja”)."""
    problemy = [
        Problem(
            kod="bank_nierozliczona_pozycja",
            krok=2,
            priorytet="Wysoki",
            numer_dokumentu=f"pozycja wyciągu #{pozycja.pozycja_id}",
            opis=(
                f"Pozycja wyciągu z {pozycja.data_waluty.isoformat()} bez powiązania "
                f"z fakturą: {pozycja.opis}"
            ),
            etykieta_akcji="Przejdź do Banku",
            cel_nawigacji="Bank",
            blokuje_zamkniecie=False,
            blokuje_wysylke=False,
            obchodzalna=False,
            rozwiazanie="python -m eliczydlo bank dopasuj",
        )
        for pozycja in uslugi_bank.nierozliczone_pozycje(conn, okres)
    ]
    return problemy


def _problemy_rozrachunkow(conn: sqlite3.Connection, okres: str) -> list[Problem]:
    """Krok 2 toru ksiąg — pozycja wyciągu, którą bank już dopasował do
    faktury, a której żadne rozliczenie rozrachunku jeszcze nie zdjęło.

    Robota do wykonania, nie blokada — dokładnie jak `_problemy_bank`
    wyżej: rozrachunek jest ewidencją POMOCNICZĄ obok księgi, a nie
    warunkiem prawdziwości deklaracji. Zablokowanie wysyłki JPK_V7M
    nierozliczonym rozrachunkiem zatrzymywałoby drogę do urzędu z
    powodu, którego deklaracja w ogóle nie wykazuje.

    ODCZYT: `uslugi.ksiegi.pozycje_wyciagu_bez_rozliczenia` — czytelnik
    `bank.dopasowanie`, który nie pisze do `wyciag_pozycja` ani jednej
    kolumny (`ksiegi.rozrachunki`, reguła 6 architektury)."""
    od, do = _granice_miesiaca(okres)
    problemy: list[Problem] = []
    for pozycja in uslugi_ksiegi.pozycje_wyciagu_bez_rozliczenia(conn, od=od, do=do):
        # Domknięcie odmawia pozycji z rachunku w walucie obcej (nie przelicza kursu), więc podgląd każe ją
        # rozliczyć ręcznie zamiast puszczać domknięcie, które jej nie zamknie.
        waluta = uslugi_ksiegi_dokumenty.waluta_pozycji_wyciagu(conn, pozycja.pozycja_id)
        if waluta not in (None, "PLN"):
            etykieta, rozwiazanie = (
                "Rozlicz ręcznie",
                "pozycja z rachunku w walucie "
                f"{waluta} nie idzie do domknięcia (program nie przelicza kursu): zadekretuj wpłatę "
                "w złotych po kursie z dnia zapłaty i rozlicz ją ręcznie:\n"
                "        python -m eliczydlo ksiegi rozrachunki rozlicz "
                f"--pozycja {pozycja.pozycja_id}",
            )
        else:
            etykieta, rozwiazanie = (
                "Domknij rozrachunki",
                "zamień dopasowania bankowe tego miesiąca na dekrety wpłat "
                "i rozliczenia rozrachunków:\n"
                "        python -m eliczydlo ksiegi rozrachunki domknij "
                f"--od {od.isoformat()} --do {do.isoformat()}",
            )
        problemy.append(
            Problem(
                kod="rozrachunek_nierozliczony",
                krok=2,
                priorytet="Średni",
                numer_dokumentu=f"pozycja wyciągu #{pozycja.pozycja_id}",
                opis=(
                    f"Pozycja wyciągu z {pozycja.data_waluty.isoformat()} dopasowana "
                    f"do faktury, bez rozliczenia rozrachunku: {pozycja.opis}"
                ),
                etykieta_akcji=etykieta,
                cel_nawigacji="Bank",
                blokuje_zamkniecie=False,
                blokuje_wysylke=False,
                obchodzalna=False,
                rozwiazanie=rozwiazanie,
            )
        )
    return problemy


def _problemy_ksiag(
    conn: sqlite3.Connection,
    okres: str,
    okres_obrotowy: ksiegi_model.OkresObrotowy | None,
) -> list[Problem]:
    """Krok 3 toru ksiąg — trzy kontrole bilansowe plus dekrety robocze.

    Wzorzec: `_problemy_bank` — czysty odczyt, budowa listy, żadnej
    mutacji. Cztery źródła, każde z własnym kodem problemu:

    1. **Brak okresu obrotowego** (`kod="brak_okresu_obrotowego"`).
       Miesiąc poza wszystkimi okresami nie ma czego domykać ani z czego
       liczyć zaliczki CIT. To jest ZDANIE, nie pusta lista: pusta lista
       wygląda jak „nic do zrobienia".
    2. **Dekret roboczy niezatwierdzony** (`kod="dekret_roboczy"`) —
       wymaganie. Blokuje ZAMKNIĘCIE i WYSYŁKĘ, symetrycznie do
       toru KPiR, który blokuje wysyłkę niekompletną fakturą: dekret
       niezatwierdzony znaczy, że księgi jeszcze nie widzą operacji,
       którą deklaracja mogłaby wykazać. Blokada jest ODWRACALNA —
       zatwierdzenie dekretu ją zdejmuje — i dlatego nieobchodzalna.
    3. **Obroty Wn = Ma i salda Wn = Ma** (`kod="obroty_niezgodne"`).
       Blokuje jedno i drugie: księga, w której suma Wn nie równa się
       sumie Ma, nie jest księgą, a kwoty deklaracji z niej wziętej nie
       są niczyimi kwotami.
    4. **Zgodność rozrachunków z księgą** (`kod=
       "rozrachunki_niezgodne_z_ksiega"`). Blokuje zamknięcie, NIE
       wysyłkę: różnica siedzi na koncie rozrachunkowym, którego JPK_V7M
       nie czyta — deklarację czyta się z rejestrów VAT.

    Kontroli `sprawdz` ta funkcja NIE woła: `uslugi.ksiegi
    .obroty_i_salda` i `zgodnosc_rozrachunkow_z_ksiega` oddają wynik
    razem z metodą właśnie po to, żeby wołający mógł niezgodność
    POKAZAĆ zamiast przerwać pracę wyjątkiem. Tu chodzi o pokazanie."""
    if okres_obrotowy is None:
        return [
            Problem(
                kod="brak_okresu_obrotowego",
                krok=3,
                priorytet="Wysoki",
                numer_dokumentu=okres,
                opis=(
                    f"Miesiąc {okres} nie należy do żadnego okresu obrotowego "
                    "— księgi rachunkowe prowadzi się w okresie, nie w miesiącu "
                    "kalendarzowym"
                ),
                etykieta_akcji="Otwórz okres",
                cel_nawigacji="Księgi",
                blokuje_zamkniecie=True,
                blokuje_wysylke=True,
                obchodzalna=False,
                rozwiazanie=(
                    "otwórz okres obrotowy obejmujący ten miesiąc:\n"
                    "        python -m eliczydlo ksiegi okres otworz "
                    "--nazwa NAZWA --od RRRR-MM-DD --do RRRR-MM-DD"
                ),
            )
        ]

    problemy: list[Problem] = []
    _, ostatni = _granice_miesiaca(okres)
    na_dzien = min(ostatni, okres_obrotowy.data_do)

    for dekret in _dekrety_miesiaca(conn, okres, okres_obrotowy):
        if str(dekret["status"]) != "roboczy":
            continue
        problemy.append(
            Problem(
                kod="dekret_roboczy",
                krok=3,
                priorytet="Wysoki",
                numer_dokumentu=f"dekret {dekret['numer']}",
                opis=(
                    f"Dekret {dekret['numer']} z {dekret['data_operacji']} "
                    f"({dekret['opis']}) jest ROBOCZY — księgi go jeszcze nie "
                    "widzą, więc deklaracja nie ma prawa go wykazać"
                ),
                etykieta_akcji="Zatwierdź dekret",
                cel_nawigacji="Dziennik",
                blokuje_zamkniecie=True,
                blokuje_wysylke=True,
                obchodzalna=False,
                rozwiazanie=(
                    "zatwierdź dekret — dopiero zatwierdzenie wprowadza go do "
                    "ksiąg (`uslugi.ksiegi.zatwierdz_dekret`; dekrety zakładane "
                    "przez `ksiegi dekret ksieguj`, `ksiegi dekret sprzedaz` i "
                    "`ksiegi dekret zakup` powstają od razu zatwierdzone, więc "
                    "roboczy w bazie znaczy dekret zapisany osobno). Jeżeli "
                    "dekret jest błędny, usuń przyczynę zamiast go zatwierdzać "
                    "— zatwierdzonego nie da się już wycofać inaczej niż "
                    "stornem (`ksiegi dekret storno`)."
                ),
            )
        )

    zestawienie = uslugi_ksiegi.obroty_i_salda(
        conn, okres_id=okres_obrotowy.id, na_dzien=na_dzien
    )
    if not zestawienie.zgadza_sie:
        problemy.append(
            Problem(
                kod="obroty_niezgodne",
                krok=3,
                priorytet="Wysoki",
                numer_dokumentu=okres_obrotowy.nazwa,
                opis=(
                    "Zestawienie obrotów i sald nie domyka się na "
                    f"{na_dzien.isoformat()}: bilans otwarcia "
                    f"{formatuj_kwote(zestawienie.suma_bo_wn)} / "
                    f"{formatuj_kwote(zestawienie.suma_bo_ma)}, obroty "
                    f"{formatuj_kwote(zestawienie.suma_obrotow_wn)} / "
                    f"{formatuj_kwote(zestawienie.suma_obrotow_ma)}, salda "
                    f"{formatuj_kwote(zestawienie.suma_sald_wn)} / "
                    f"{formatuj_kwote(zestawienie.suma_sald_ma)} (Wn / Ma)"
                ),
                etykieta_akcji="Pokaż obroty",
                cel_nawigacji="Księgi",
                blokuje_zamkniecie=True,
                blokuje_wysylke=True,
                obchodzalna=False,
                rozwiazanie=(
                    "obejrzyj zestawienie i znajdź stronę, która nie ma pary "
                    "— każdy zatwierdzony dekret ma sumę Wn równą sumie Ma, "
                    "więc różnica znaczy kwotę wprowadzoną do ksiąg z "
                    "pominięciem zatwierdzenia dekretu:\n"
                    f"        python -m eliczydlo ksiegi obroty --okres "
                    f"{okres_obrotowy.id} --na-dzien {na_dzien.isoformat()}"
                ),
            )
        )

    # Konta rozrachunkowe zespołu 2: 200 należności, 210 zobowiązania. Każde liczy się
    # osobno: rozjazd na 210 (zakup stornowany, zapłata zaksięgowana ręcznie) nie zmienia
    # salda 200 i przy sprawdzaniu samego 200 zamknięcie miesiąca przechodziło bez problemu.
    for konto in (ksiegi_rozrachunki.KONTO_ODBIORCY, ksiegi_rozrachunki.KONTO_DOSTAWCY):
        zgodnosc = uslugi_ksiegi.zgodnosc_rozrachunkow_z_ksiega(
            conn, na_dzien=na_dzien, konto_syntetyczne=konto
        )
        if zgodnosc.zgodne:
            continue
        problemy.append(
            Problem(
                kod="rozrachunki_niezgodne_z_ksiega",
                krok=3,
                priorytet="Średni",
                numer_dokumentu=zgodnosc.konto_numer,
                opis=(
                    f"Rozrachunki nie schodzą się z księgą na koncie "
                    f"{zgodnosc.konto_numer} dnia {na_dzien.isoformat()}: saldo "
                    f"konta {formatuj_kwote(zgodnosc.saldo_ksiegi)} zł, suma "
                    f"otwartych rozrachunków "
                    f"{formatuj_kwote(zgodnosc.suma_rozrachunkow)} zł, różnica "
                    f"{formatuj_kwote(zgodnosc.roznica)} zł"
                ),
                etykieta_akcji="Pokaż rozrachunki",
                cel_nawigacji="Bank",
                blokuje_zamkniecie=True,
                blokuje_wysylke=False,
                obchodzalna=False,
                rozwiazanie=(
                    "ta różnica jest kwotą zaksięgowaną na koncie "
                    "rozrachunkowym, do której żaden rozrachunek się nie "
                    "przyznaje — najczęściej nadpłatą jeszcze "
                    "nierozdysponowaną albo dekretem, przy którym zapomniano "
                    "otworzyć rozrachunku. Obejrzyj zapisy tego konta:\n"
                    f"        python -m eliczydlo ksiegi ksiega --okres "
                    f"{okres_obrotowy.id} --konto {zgodnosc.konto_numer} --z-analityka "
                    f"--na-dzien {na_dzien.isoformat()}"
                ),
            )
        )

    return problemy


def _problemy_kontrola(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> list[Problem]:
    """Krok 3 — jakość tego, co JUŻ jest w księdze.

    Rozdział z krokiem 1 idzie za ekranami: kafel „Kompletność
    dokumentów" (krok 1) pyta, czy dowód w ogóle wszedł; kafle „VAT i
    KPiR" oraz „Daty, NIP i kwoty" (krok 3) pytają, czy to, co weszło,
    ma komplet odpowiedników po drugiej stronie.

    Wybór gałęzi po `cfg.rodzaj_ksiegi`:
    tor ksiąg rachunkowych pyta o aktywny DEKRET zamiast
    wpisu KPiR — `uslugi.ksiegi_dokumenty.niezaksiegowane_w_ksiegach`.

    ## Co dokłada 

    Trzy rzeczy, wszystkie po tej samej stronie gałęzi:

    1. **Treść problemu.** `FakturaNiezaksiegowana.czego_brakuje` mówi
       „wpisu w KPiR" także wtedy, gdy przyszła z toru ksiąg — typ jest
       współdzielony, a ostrzega wprost, że wołający NIE powinien brać
       tego napisu do komunikatu. Spółka dostaje więc własne zdanie
       („bez aktywnego dekretu") i własną podpowiedź naprawy.
    2. **Podpowiedź naprawy.** `kpir zaksieguj przychod` odmówi spółce
       — bez tej gałęzi
       ekran spółki odsyłałby do polecenia kończącego się odmową. To jest
       druga z dwóch podpowiedzi KPiR-owych procesu; pierwsza siedzi
       w kroku 1 (`_problemy_dokumenty`).
    3. **Kontrole bilansowe i dekrety robocze** — `_problemy_ksiag`
       niżej. Tor KPiR nie ma czego tam sprawdzać: nie ma dekretów, nie
       ma kont i nie ma rozrachunków."""
    ksiegi_handlowe = _prowadzi_ksiegi(cfg)
    problemy: list[Problem] = []

    for faktura in _niezaksiegowane(cfg, conn):
        # `miesiac is None` znaczy „faktura bez daty wystawienia" — kolumna
        # jest NULLowalna (migracja 0004), a `uslugi.faktury.niezaksiegowane`
        # celowo takiej faktury nie wyrzuca z listy. Traktujemy ja tak samo
        # jak `_nalezy_do_okresu` traktuje pusta date: NALEZY DO KAZDEGO
        # OKRESU. Samo `!=` odsialoby ja ze wszystkich miesiecy naraz, czyli
        # zniknelaby po cichu dokladnie ta faktura, ktora wyszla do KSeF i o
        # ktorej nie wiadomo, gdzie ja zaksiegowac.
        if ksiegi_handlowe:
            if not _faktura_blokuje_miesiac_ksiag(faktura, okres):
                continue
        elif faktura.miesiac is not None and faktura.miesiac != okres:
            continue
        problemy.append(
            Problem(
                kod="faktura_sprzedazy_niekompletna",
                krok=3,
                priorytet="Wysoki",
                numer_dokumentu=faktura.numer,
                opis=(
                    "Faktura sprzedaży bez aktywnego dekretu w dzienniku"
                    if ksiegi_handlowe
                    else f"Faktura sprzedaży bez {faktura.czego_brakuje}"
                ),
                etykieta_akcji="Uzupełnij",
                cel_nawigacji="Faktury sprzedaży",
                blokuje_zamkniecie=True,
                blokuje_wysylke=True,
                obchodzalna=False,
                rozwiazanie=(
                    _rozwiazanie_ksiegi_sprzedazy(conn, faktura)
                    if ksiegi_handlowe
                    else (
                        f"uzupełnij brak przy fakturze {faktura.numer} — "
                        "`python -m eliczydlo kpir zaksieguj przychod "
                        f"--faktura-id {faktura.faktura_id} ...` wpisuje ją do "
                        "księgi POWIĄZANĄ z tą fakturą (bez --faktura-id "
                        "wpis powstaje osierocony i ten komunikat wraca)"
                    )
                ),
            )
        )

    for zakup in _zakupy_miesiaca(conn, okres):
        if zakup.status_walidacji_xsd != "blad":
            continue
        problemy.append(
            Problem(
                kod="zakup_kwarantanna_xsd",
                krok=3,
                priorytet="Średni",
                numer_dokumentu=zakup.numer_faktury,
                # Kwarantanna nie blokuje: faktura, która nie przeszła XSD,
                # NIE weszła do księgi, więc księga jest o nią spójna.
                # Blokowanie zamknięcia zmuszałoby do zaksięgowania dowodu
                # wadliwego albo do wiecznie otwartego miesiąca.
                opis="Faktura zakupu w kwarantannie — błąd walidacji XSD",
                etykieta_akcji="Obejrzyj",
                cel_nawigacji="Faktury zakupu",
                blokuje_zamkniecie=False,
                blokuje_wysylke=False,
                obchodzalna=False,
                rozwiazanie=(
                    f"obejrzyj {zakup.sciezka_xml} i poproś wystawcę o poprawny "
                    "dokument — faktura wadliwa nie wchodzi do księgi"
                ),
            )
        )

    if ksiegi_handlowe:
        problemy.extend(
            _problemy_ksiag(conn, okres, okres_obrotowy_miesiaca(conn, okres))
        )
    else:
        problemy.extend(_problemy_odpisow(cfg, conn, okres))

    # Zaległa wysyłka call-off nie pozwala złożyć JPK ani VAT-UE za jej okres i kolejne (`sprawdz_zaleglosci`), więc
    # zamknięcie miesiąca też odmawia. Blokuje zamknięcie, nie wysyłkę deklaracji: zaległość dotyczy wysyłki call-off, a nie pliku.
    for wysylka in rv_przemieszczenia.zaleglosci(conn, okres):
        problemy.append(
            Problem(
                kod="call_off_zalegly",
                krok=3,
                priorytet="Wysoki",
                numer_dokumentu=f"wysyłka {wysylka.id}",
                opis=(
                    f"Wysyłka call-off do {wysylka.nr_vat_nabywcy} bez przejęcia i rozliczenia: WDT z art. 13 ust. 3 "
                    f"z dnia {wysylka.konwersja.isoformat()} nie jest wpisany, a JPK i VAT-UE za kolejne okresy nie powstają"
                ),
                etykieta_akcji="Rozlicz call-off",
                cel_nawigacji="Faktury zakupu",
                blokuje_zamkniecie=True,
                blokuje_wysylke=False,
                obchodzalna=False,
                rozwiazanie=(
                    "`rejestr-vat call-off powrot`, `rejestr-vat call-off ustanie` albo "
                    f"`rejestr-vat call-off rozlicz --id {wysylka.id}` (po terminie)"
                ),
            )
        )

    return problemy


def _problemy_odpisow(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> list[Problem]:
    """Krok 3, tor KPiR: odpis z planu za `okres`, który nie wszedł jeszcze do księgi.

    Po zamknięciu miesiąca odpisu nie da się dopisać, więc miesiąc z takim odpisem nie może się zamknąć. Pustą listę daje
    okres na ryczałcie, okres, za który odpisu już nie da się zaksięgować, i okres po końcu KPiR. Środki o KST
    nieamortyzowanym odpisu nie mają."""
    if _forma_ryczalt_okresu(cfg, conn, okres):
        return []
    if not kpir_srodki_trwale.da_sie_zaksiegowac_odpis(conn, okres):
        return []
    koniec = podatki_cit.koniec_kpir(cfg, conn, ksiega_kpir=cfg.rodzaj_ksiegi == "kpir")
    if koniec is not None and date.fromisoformat(f"{okres}-01") > koniec:
        return []

    _, ostatni_dzien = _granice_miesiaca(okres)
    srodki = conn.execute(
        "SELECT id, nazwa, kst, rodzaj_skladnika, potwierdzenie_placowki FROM srodek_trwaly "
        "WHERE data_przyjecia <= ? ORDER BY data_przyjecia, id",
        (ostatni_dzien.isoformat(),),
    ).fetchall()
    problemy: list[Problem] = []
    for srodek_id, nazwa, kst, rodzaj_skladnika, potwierdzenie_placowki in srodki:
        if kpir_srodki_trwale.kst_nieamortyzowany(kst):
            continue
        if kpir_srodki_trwale.brak_potwierdzenia_placowki(kst, rodzaj_skladnika, potwierdzenie_placowki):
            # Bez potwierdzenia placówki odpisu nie ma i nie da się go zaksięgować: to nie blokuje miesiąca, tylko
            # mówi, co zrobić, gdy składnik ma być amortyzowany.
            problemy.append(
                Problem(
                    kod="odpis_placowka_bez_potwierdzenia",
                    krok=3,
                    priorytet="Średni",
                    numer_dokumentu=nazwa,
                    opis=(
                        f"Środek trwały „{nazwa}” (KŚT {kst}) nie ma potwierdzenia placówki, więc odpisu za {okres} "
                        "nie liczy się."
                    ),
                    etykieta_akcji="Uzupełnij kartotekę",
                    cel_nawigacji="Środki trwałe",
                    blokuje_zamkniecie=False,
                    blokuje_wysylke=False,
                    obchodzalna=False,
                    rozwiazanie=(
                        f"potwierdź placówkę: `python -m eliczydlo kpir srodki-trwale uzupelnij --id {srodek_id} "
                        "--rok-eksportu RRRR --potwierdzam-placowke`, w oknie „Uzupełnij kartotekę” albo na stronie "
                        "środków trwałych"
                    ),
                )
            )
            continue
        for rata in kpir_srodki_trwale.plan_odpisow(conn, srodek_id):
            if rata.miesiac != okres or rata.zaksiegowany or rata.kwota == 0:
                continue
            problemy.append(
                Problem(
                    kod="odpis_amortyzacji_niezaksiegowany",
                    krok=3,
                    priorytet="Wysoki",
                    numer_dokumentu=nazwa,
                    opis=(
                        f"Środek trwały „{nazwa}” nie ma w księdze odpisu amortyzacji za {okres}: "
                        f"{formatuj_kwote(rata.kwota)} zł"
                    ),
                    etykieta_akcji="Zaksięguj odpis",
                    cel_nawigacji="Środki trwałe",
                    blokuje_zamkniecie=True,
                    blokuje_wysylke=False,
                    obchodzalna=False,
                    rozwiazanie=(
                        f"zaksięguj odpis: `python -m eliczydlo kpir srodek-trwaly odpis --id {srodek_id} "
                        f"--miesiac {okres}`. Po zamknięciu miesiąca nie da się go dopisać"
                    ),
                )
            )
    return problemy


def _faktura_blokuje_miesiac_ksiag(faktura: uslugi_faktury.FakturaNiezaksiegowana, okres: str) -> bool:
    """Czy faktura sprzedaży bez dekretu blokuje miesiąc `okres` na torze ksiąg.

    Blokuje każdy miesiąc, w którym leży jej data sprzedaży (obowiązek VAT, art. 19a ust. 1 ustawy o VAT,
    i data operacji dekretu) albo data wystawienia. Miesiąc wystawienia sam nie wystarcza: faktura wystawiona
    4.01 za sprzedaż z 31.12 leży w grudniu, a grudzień nie może się domknąć bez niej. Bez obu dat
    faktura należy do każdego miesiąca, jak brak daty w `_nalezy_do_okresu`."""
    daty = [d for d in (faktura.data_sprzedazy, faktura.data_wystawienia) if d is not None]
    if not daty:
        return True
    return any(d.strftime("%Y-%m") == okres for d in daty)


def _problemy_profilu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> list[Problem]:
    """Krok 3 — miesiąc, dla którego program nie zna urzędu, bo żaden profil nie obejmuje dnia go rozstrzygającego.

    Odmowa `podatki.brak_profilu` jest BLOKADĄ zamknięcia i wysyłki, a nie brakiem w `config.toml`. Bramy
    (`waliduj_gotowosc_miesiaca`, `waliduj_gotowosc_wysylki`, `waliduj_gotowosc_roku`, `blokady_zamkniecia_miesiaca`)
    czytają wyłącznie `problemy`, więc wpis do `braki_konfiguracji` przepuściłby miesiąc, który dotąd zatrzymywał wyjątek.
    Pełna treść odmowy idzie do `rozwiazanie`, bo ona mówi, co uzupełnić. Program nie zgaduje formy ani urzędu."""
    odmowa = _odmowa_profilu(cfg, conn, date.fromisoformat(f"{okres}-01"))
    if odmowa is None:
        return []
    return [
        Problem(
            kod="rozliczenie.brak_profilu",
            krok=3,
            priorytet="Wysoki",
            numer_dokumentu="",
            opis=f"Brak profilu podatkowego za {okres}: nie da się ustalić urzędu skarbowego.",
            etykieta_akcji="Załóż profil",
            cel_nawigacji="Profile podatkowe",
            blokuje_zamkniecie=True,
            blokuje_wysylke=True,
            obchodzalna=False,
            rozwiazanie=odmowa,
        )
    ]


def _problemy_wysylki(conn: sqlite3.Connection, okres: str) -> list[Problem]:
    """Krok 5 — próby wysyłki, które wyszły i nie wróciły.

    Blokują ZAMKNIĘCIE. Program nie wie, czy dokument jest u odbiorcy;
    zapieczętowanie miesiąca utrwaliłoby tę niewiedzę na stałe.
    Próba KSeF blokuje też wysyłkę JPK: faktura, której los jest nieznany, zostaje robocza
    i nie ma wiersza w rejestrze VAT, więc plik poszedłby do urzędu bez jej sprzedaży.
    Próba JPK wysyłki tu nie blokuje, bo przed powtórną wysyłką broni już
    `jpk.nierozstrzygnieta_wysylka`, a druga bramka na ten
    sam warunek dawałaby dwa różne komunikaty o jednej rzeczy."""
    problemy: list[Problem] = []

    for proba in uslugi_ksef.otwarte_proby(conn):
        data_wystawienia: str | None = proba["data_wystawienia"]
        # Obowiązek VAT bywa w miesiącu sprzedaży, wcześniejszym niż miesiąc wystawienia.
        if not _nalezy_do_okresu(data_wystawienia, okres) and str(proba["data_sprzedazy"] or "")[:7] != okres:
            continue
        problemy.append(
            Problem(
                kod="ksef_otwarta_proba",
                krok=5,
                priorytet="Wysoki",
                numer_dokumentu=str(proba["numer"]),
                opis=(
                    "Nierozstrzygnięta próba wysyłki do KSeF — nie wiadomo, czy "
                    "faktura jest w KSeF"
                    if data_wystawienia
                    else (
                        "Nierozstrzygnięta próba wysyłki do KSeF przy fakturze BEZ "
                        "DATY WYSTAWIENIA — nie wiadomo ani czy faktura jest w KSeF, "
                        "ani którego miesiąca dotyczy"
                    )
                ),
                etykieta_akcji="Rozstrzygnij",
                cel_nawigacji="Wysyłki",
                blokuje_zamkniecie=True,
                blokuje_wysylke=True,
                obchodzalna=False,
                rozwiazanie=(
                    "python -m eliczydlo ksef rozstrzygnij --proba "
                    f"{proba['proba_id']}\n"
                    "    (gdy KSeF nie odpowiada: `ksef rozstrzygnij-recznie`; "
                    "wszystkie otwarte próby wypisuje `ksef proby`)"
                ),
            )
        )

    # Nierozstrzygnięte próby JPK: OBIE tabele prób (V7M z migracji 0015 i
    # V7K z migracji 0057). Metoda podatnika rozstrzyga, KTÓRA jest
    # aktualna, ale zamknięcie miesiąca nie wolno ufać, że profil nigdy się
    # nie zmieniał — próba bez wyniku znaczy „wyszliśmy i nie wiemy”, i ta
    # niewiedza blokuje pieczęć niezależnie od tego, jakiego rodzaju plik
    # poszedł (decyzja kroku 5 jak przy V7M).
    proby: tuple[tuple[str, uslugi_jpk.TabelaProby], ...] = (
        ("JPK_V7M", "proba_wysylki_jpk"),
        ("JPK_V7K", "proba_wysylki_jpk_v7k"),
    )
    for rodzaj, tabela in proby:
        if uslugi_jpk.nierozstrzygnieta_proba(conn, okres, "prod", tabela=tabela) is None:
            continue
        problemy.append(
            Problem(
                kod="jpk_otwarta_proba",
                krok=5,
                priorytet="Wysoki",
                numer_dokumentu=f"{rodzaj} {okres}",
                opis=(
                    f"Nierozstrzygnięta próba wysyłki {rodzaj} — nie wiadomo, czy "
                    "plik jest w urzędzie"
                ),
                etykieta_akcji="Rozstrzygnij",
                cel_nawigacji="Wysyłki",
                blokuje_zamkniecie=True,
                blokuje_wysylke=False,
                obchodzalna=False,
                rozwiazanie=(
                    "gdy próba ma numer referencyjny: `python -m eliczydlo jpk dopytaj-status "
                    f"--okres {okres} --srodowisko prod` (zapisuje wynik i UPO); "
                    "w innym razie sprawdź w e-Urzędzie Skarbowym, jak urząd rozstrzygnął wysyłkę, i zamknij próbę "
                    f"(`jpk zamknij-probe --okres {okres} --srodowisko <test|prod>`, "
                    "z `--przyjeta NUMER_REFERENCYJNY` gdy urząd przyjął deklarację, "
                    "z `--potwierdzam-odrzucenie` gdy deklaracji nie ma w urzędzie)"
                ),
            )
        )

    return problemy


def _status_z_problemow(problemy: list[Problem]) -> Status:
    return "Zakończone" if not problemy else "Wymaga uwagi"


def _krok(
    numer: int, status: Status, problemy: list[Problem], powod_blokady: str = ""
) -> StanKroku:
    return StanKroku(
        numer=numer,
        nazwa=NAZWY_KROKOW[numer - 1],
        status=status,
        powod_blokady=powod_blokady,
        problemy=tuple(problemy),
    )


def _stan_kroku_wyliczen_ksiegi(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    okres_obrotowy: ksiegi_model.OkresObrotowy | None,
) -> tuple[Status, str]:
    """Krok 4 toru ksiąg — czy DA SIĘ policzyć zaliczkę CIT.

    Status bierze się z WYNIKU `_zaliczka_cit_lub_powod`, czyli z tej
    samej funkcji, którą liczy się karta „Zaliczka CIT" kroku 4, a nie z
    osobnego sprawdzenia przesłanek. Do stały tu
    dwa niezależne tory rozumowania nad jednym pytaniem: krok stwierdzał
    „Zakończone", bo okres i kartoteka ISTNIEJĄ, a karta pokazywała
    kwotę albo myślnik na podstawie wyliczenia. Status ma świadczyć o
    dowodzie, nie o przesłankach dowodu.

    Uczciwie o zakresie tej zmiany: rozjazd obu torów jest DZIŚ
    nieosiągalny i zostało to sprawdzone, a nie założone. Obie drogi
    pytają o kartotekę tego samego dnia (`min(koniec miesiąca, okres
    .data_do)`), a `podatki.cit_dzien_poza_okresem` — uznany za
    szczelinę — nie zachodzi dla okresu wybranego przez
    `_okres_obrotowy_miesiaca`, bo ta funkcja bierze okres zawierający
    ostatni albo pierwszy dzień miesiąca, więc przycięty `na_dzien` leży
    w jego granicach zawsze. Zmianą jest to, że rozjazd przestał być
    możliwy Z KONSTRUKCJI, a nie przez zbieg okoliczności w dwóch
    kopiach warunku.

    Brak okresu obrotowego zostaje osobnym, pierwszym warunkiem: to
    jedyny brak, którego zdanie ma wskazać `ksiegi okres otworz`, a nie
    ekran podatkowy.

    ## Co to kosztuje i czym NIE grozi

    `_zaliczka_cit_lub_powod` liczy dochód narastająco, więc krok 4 toru
    ksiąg płaci tu za odczyt dziennika — inaczej niż tor KPiR, którego
    krok 4 pyta wyłącznie o przesłanki. Cena jest świadoma: `stan_
    miesiaca` nadal NIE NIESIE kwot (jego model ich nie ma), a status
    stwierdzający „Zakończone" nad kartą pokazującą „—" jest gorszy niż
    jeden odczyt więcej.

    Nowego trybu awarii to nie dodaje i zostało sprawdzone, a nie
    założone: obie reguły stawki CIT w `podatki.rejestr_regul` mają
    `obowiazuje_do=None` (od 2004 i od 2019), więc `rejestr_regul
    .wartosc` nie ma jak podnieść tu `podatki.brak_reguly` — inaczej niż na
    torze PIT, gdzie stawki kończą się z rokiem i `_kwoty_zamkniecia`
    musi łapać `podatki.brak_stawek_dla_roku`."""
    if okres_obrotowy is None:
        return (
            "Zablokowane",
            f"Miesiąc {okres} nie należy do żadnego okresu obrotowego — nie ma "
            "okresu, za który liczyłaby się zaliczka CIT narastająco. Otwórz "
            "okres: `ksiegi okres otworz`.",
        )
    zaliczka_cit, powod = _zaliczka_cit_lub_powod(cfg, conn, okres)
    if zaliczka_cit is None:
        return "Zablokowane", powod
    if not _dekrety_miesiaca(conn, okres, okres_obrotowy):
        return (
            "Oczekuje",
            f"Brak dekretów w {okres} — nie ma z czego wyliczyć zaliczki CIT.",
        )
    return "Zakończone", ""


#: Okres `RRRR-MM` z miesiącem 01-12. Liczy się kształt napisu, nie jego wartość.
_OKRES = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")


def _sprawdz_okres(okres: str) -> None:
    """Odmowa, gdy `okres` nie ma postaci RRRR-MM. Bez tego `2026-3` albo `2026.03` przechodzą
    przez porównania napisów i kontrola pokazuje „nie znalazła nieprawidłowości” dla miesiąca,
    którego filtry nie trafiają. Odmowa obowiązuje wszystkie klienty: okno, stronę i CLI."""
    if _OKRES.fullmatch(okres) is None:
        raise RozliczenieError(
            f"Okres {okres!r} nie jest w postaci RRRR-MM (miesiąc 01-12).",
            kod="rozliczenie.okres_zly",
        )


def _dzis() -> date:
    return zegar.teraz().date()


def _stan_kroku_wyliczen_kpir(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> tuple[Status, str]:
    """Krok 4 toru KPiR z tego, co pokazują karty: PIT-36L i składka z `_dane_pit_lub_powod`, VAT z
    `_kwoty_vat_wg_metody`. Odmowa któregokolwiek składnika to "Zablokowane" z powodem, a nie "Zakończone"
    nad kartą z myślnikiem (PIT-36L, składka i "Razem" to "—", gdy brak okresu ubezpieczenia albo na ryczałcie)."""
    dane, powod_pit = _dane_pit_lub_powod(cfg, conn, okres)
    if dane is None:
        return "Zablokowane", powod_pit
    return _stan_kroku_wyliczen_vat(cfg, conn, okres)


def _stan_kroku_wyliczen_vat(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> tuple[Status, str]:
    """Krok 4 bez PIT: sam VAT z `_kwoty_vat_wg_metody`. Spółka cywilna ma tylko ten składnik, bo PIT
    i składkę płacą wspólnicy (art. 8 ust. 1 ustawy o PIT). Odmowa ewidencji VAT (nieaktualne obniżenie,
    import usług bez prawa do odliczenia, brak P_39) blokuje krok z powodem, a nie wychodzi jako wyjątek."""
    kwota_vat, _, _, zastrzezenie = _kwoty_vat_albo_powod(conn, cfg, okres)
    if kwota_vat is None:
        return "Zablokowane", zastrzezenie
    return "Zakończone", ""


def _stan_kroku_wyliczen_ryczaltu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> tuple[Status, str]:
    """Krok 4 ryczałtu: zaliczka z `_zaliczka_ryczaltu_kroku6` (w miesiącu 1 i 2 kwartału brak zobowiązania), składka z
    `_skladka_zdrowotna_jdg` i VAT z `_kwoty_vat_albo_powod`. Odmowa któregokolwiek składnika to "Zablokowane" z powodem,
    inaczej "Zakończone". PIT-36L ryczałtowca nie istnieje, więc tej gałęzi nie pyta o `dane_zaliczki`."""
    zaliczka = _zaliczka_ryczaltu_kroku6(cfg, conn, okres, termin="", odbiorca="", rachunek="")
    if zaliczka is not None and zaliczka.kwota is None:
        return "Zablokowane", zaliczka.powod_braku_kwoty
    skladka, powod_skladki = _skladka_zdrowotna_jdg(cfg, conn, okres, _dzis(), None, "")
    if skladka is None:
        return "Zablokowane", powod_skladki
    kwota_vat, _, _, zastrzezenie = _kwoty_vat_albo_powod(conn, cfg, okres)
    if kwota_vat is None:
        return "Zablokowane", zastrzezenie
    return "Zakończone", ""


def _jpk_zlozony(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> bool:
    """Czy za `okres` złożono JPK VAT albo VAT nie dotyczy. Brak nierozstrzygniętej próby nie dowodzi złożenia:
    czysty miesiąc bez wysyłki dawał "Zakończone" przy kroku Wysyłki. Złożenie to nieodrzucony wpis w rejestrze złożeń
    (`v_zlozenie`, czyli wysyłka programu i odnotowane ręcznie). Metoda nieznana (`None`) to brak złożenia, nie cicha miesięczna."""
    if (
        podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, cfg.data_rozpoczecia) is False
        and not _vat_utracony_w_miesiacu(cfg, conn, okres)
    ):
        return True
    kwartalna = podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia)
    if kwartalna is None:
        return False
    warunek = zlozenia_model.WARUNEK_JPK_V7K if kwartalna else zlozenia_model.WARUNEK_JPK
    return zlozenia_model.zlozono_warunkiem(conn, warunek, okres)


def _miesiac_trwa(okres: str) -> bool:
    """`True`, gdy miesiąc `okres` ('RRRR-MM') się jeszcze nie skończył: bieżący albo przyszły.

    Zamknięcie miesiąca pieczętuje księgę za cały miesiąc, więc miesiąca w toku nie wolno zamknąć ani
    przez `stan_miesiaca` (przycisk), ani przez `waliduj_gotowosc_miesiaca` (CLI, okno, furtka)."""
    return okres >= f"{_dzis():%Y-%m}"


def _poza_zakresem(cfg: Konfiguracja, okres: str) -> bool:
    """`True`, gdy miesiąc `okres` ('RRRR-MM') leży przed początkiem prowadzonej księgi."""
    return okres < cfg.data_rozpoczecia.strftime("%Y-%m")


def stan_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> StanRozliczenia:
    """Liczy stan siedmiu kroków procesu dla `okres` ('RRRR-MM').

    Czysty ODCZYT — nie przyjmuje `Kontekst`, nie wchodzi w `operacja`,
    nie zostawia wpisu w dzienniku. Wołana przy każdym otwarciu każdego z
    pięciu ekranów procesu i przez obie walidacje
    niżej, więc jest jedynym miejscem, gdzie reguła statusu istnieje.

    Kwoty NIE wchodzą do tego modelu. Pasek kroków mówi „czy", nie „ile";
    kwoty ekran `29` bierze z `uslugi.podatki.dane_zaliczki`. Policzenie
    ich tutaj kazałoby każdemu z pięciu ekranów płacić za pełne
    wyliczenie narastające tylko po to, żeby narysować chevrony.

    ## Jedno wejście, rozgałęzienie w środku

    Ta funkcja odpowiada OBU formom prawnym i to nie jest wygoda, tylko
    jedyny kształt zgodny z regułą twardą 4. Gdyby istniały dwie funkcje
    (`stan_miesiaca_kpir` i `stan_miesiaca_ksiegi_handlowe`), wyboru
    między nimi musiałby dokonać wołający — czyli okno, i to byłoby
    dokładnie „okno liczy samo". Wzorzec powtórzony za `jpk/v7m.py:399
    -424`: jedna funkcja, jeden odczyt formy prawnej, dwie gałęzie.

    Co się rozgałęzia i dlaczego akurat to:

    * **zamknięcie** (`zamkniety`) — spółka pieczętuje OKRES OBROTOWY
      (`uslugi.ksiegi.zamknij_okres`, migracja 0036), nie miesiąc. Ustawa
      o rachunkowości zna zamknięcie ksiąg za rok obrotowy (art. 12 ust.
      2) i nie zna zamknięcia miesiąca. Miesiąc domyka się MIĘKKO i
      zostawia ślad — `domknij_miesiac` niżej.
    * **krok 2** — dochodzi pozycja wyciągu bez rozliczonego rozrachunku.
    * **krok 4** — zamiast stawek PIT i wpisów KPiR pyta o okres
      obrotowy, kartotekę podatkową spółki i dekrety miesiąca.
    * **krok 6** — `wplaty.RODZAJE_TORU_CIT` zamiast `RODZAJE_TORU_PIT`.
      Spółka nie płaci zaliczki PIT ani składki zdrowotnej przedsiębiorcy;
      pytanie o nie dawałoby krok 6 na zawsze „Oczekuje".
    * **krok 7** — treść odmowy mówi o okresie obrotowym.

    Kroki 1, 3 i 5 rozgałęziają się u siebie (`_problemy_dokumenty`,
    `_problemy_kontrola`, `_problemy_wysylki` — ten ostatni wcale, bo
    próby wysyłki KSeF nie zależą od rodzaju księgi)."""
    with odczyt.jeden_odczyt(conn):
        return odczyt.raz(
            ("stan_miesiaca", id(conn), id(cfg), okres),
            lambda: _stan_miesiaca_z_bazy(cfg, conn, okres),
        )


def bramka_miesiaca(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> StanBramki:
    """Bramka miesiąca: problemy i statusy kroków 5 i 7 bez liczenia kwot i bez kroków 4 i 6.

    Zamknięcie, wysyłka, bramka roku i skrzynka czytają ją zamiast `stan_miesiaca`, więc nie liczą PIT, VAT ani CIT
    tylko po to, żeby dostać flagę. Wynik pamięta `odczyt.raz` na czas bloku `jeden_odczyt`."""
    return odczyt.raz(
        ("bramka_miesiaca", id(conn), id(cfg), okres),
        lambda: _bramka_miesiaca_z_bazy(cfg, conn, okres),
    )


def _bramka_miesiaca_z_bazy(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> StanBramki:
    _sprawdz_okres(okres)
    rok = int(okres[:4])
    ksiegi_handlowe = _prowadzi_ksiegi(cfg)
    okres_obrotowy = (
        okres_obrotowy_miesiaca(conn, okres) if ksiegi_handlowe else None
    )
    zamkniety = czy_miesiac_zamkniety(cfg, conn, okres)
    poza_zakresem = _poza_zakresem(cfg, okres)

    problemy_1 = _problemy_dokumenty(cfg, conn, okres, rok)
    problemy_2 = _problemy_bank(conn, okres)
    if ksiegi_handlowe:
        problemy_2 = problemy_2 + _problemy_rozrachunkow(conn, okres)
    problemy_3 = _problemy_kontrola(cfg, conn, okres) + _problemy_profilu(cfg, conn, okres)
    problemy_5 = _problemy_wysylki(conn, okres)

    # Krok 5 — ekran Wysyłki pokazuje go jako „Zablokowane", gdy problemy
    # wcześniejszych kroków czynią księgę niekompletną.
    blokujace_wysylke = [p for p in problemy_1 + problemy_2 + problemy_3 if p.blokuje_wysylke]
    if blokujace_wysylke:
        status_5: Status = "Zablokowane"
        powod_5 = (
            f"Wysyłki zablokowane przez "
            f"{liczebnik(len(blokujace_wysylke), 'problem', 'problemy', 'problemów')} "
            "wcześniejszych kroków."
        )
    else:
        status_5 = _status_z_problemow(problemy_5)
        powod_5 = ""
        kwartalna = podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia)
        if status_5 == "Zakończone" and not _jpk_zlozony(cfg, conn, okres):
            status_5 = "Oczekuje"
            powod_5 = f"Plik JPK za {okres} nie został jeszcze złożony."
        elif status_5 == "Zakończone" and kwartalna is not None and _korekta_czeka(conn, okres, kwartalna=kwartalna):
            status_5 = "Oczekuje"
            powod_5 = f"Korekta JPK za {okres} jest wygenerowana i niewysłana."

    problemy = tuple(problemy_1 + problemy_2 + problemy_3 + problemy_5)
    blokujace_zamkniecie = tuple(p for p in problemy if p.blokuje_zamkniecie)

    czynnosc = "domknięcie" if ksiegi_handlowe else "zamknięcie"
    if zamkniety:
        status_7: Status = "Zakończone"
        mozna_zamknac = False
        powod_odmowy = (
            (
                f"Okres obrotowy „{okres_obrotowy.nazwa}” "
                f"({okres_obrotowy.data_od.isoformat()}–"
                f"{okres_obrotowy.data_do.isoformat()}) jest zamknięty pieczęcią "
                f"— miesiąc {okres} należy do ksiąg już zapieczętowanych."
            )
            if ksiegi_handlowe and okres_obrotowy is not None
            else f"Miesiąc {okres} jest już zamknięty."
        )
    elif poza_zakresem:
        status_7 = "Oczekuje"
        mozna_zamknac = False
        powod_odmowy = (
            f"Miesiąc poza zakresem prowadzonej księgi — rozliczenie zaczyna się od "
            f"{cfg.data_rozpoczecia.isoformat()}."
        )
    elif _miesiac_trwa(okres):
        status_7 = "Oczekuje"
        mozna_zamknac = False
        powod_odmowy = (
            f"Miesiąc {okres} jeszcze trwa — {czynnosc} można zrobić dopiero po jego końcu."
        )
    elif blokujace_zamkniecie:
        status_7 = "Zablokowane"
        mozna_zamknac = False
        powod_odmowy = (
            f"{liczebnik(len(blokujace_zamkniecie), 'warunek', 'warunki', 'warunków')} "
            f"niespełnion{'y' if len(blokujace_zamkniecie) == 1 else 'e'} — rozwiąż "
            f"problemy z listy kontrolnej przed {czynnosc}m miesiąca."
        )
    elif ksiegi_handlowe and _domkniecie_miekkie_ts(conn, okres):
        # Miękkie domknięcie NIE jest pieczęcią: `mozna_zamknac`
        # zostaje prawdą, bo dopisanie dekretu do tego miesiąca dalej jest
        # dozwolone, a powtórne domknięcie dopisuje kolejny ślad. Status
        # „Zakończone" mówi o CZYNNOŚCI, która się odbyła, nie o zamku.
        status_7 = "Zakończone"
        mozna_zamknac = True
        powod_odmowy = ""
    else:
        status_7 = "Oczekuje"
        mozna_zamknac = True
        powod_odmowy = ""

    return StanBramki(
        problemy=problemy,
        problemy_kroku3=tuple(problemy_3),
        krok5=_krok(5, status_5, problemy_5, powod_5),
        krok7=_krok(7, status_7, [], powod_odmowy),
        mozna_zamknac=mozna_zamknac,
        powod_odmowy_zamkniecia=powod_odmowy,
        zamkniety=zamkniety,
        poza_zakresem_ksiegi=poza_zakresem,
        braki_konfiguracji=_blokady_uzytkownika(cfg, conn, date.fromisoformat(f"{okres}-01")),
    )


def _stan_miesiaca_z_bazy(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> StanRozliczenia:
    """Stan siedmiu kroków z bramki i z kwot. Wołane tylko przez `stan_miesiaca`, które pamięta wynik na czas bloku."""
    return _stan_z_bramka(cfg, conn, okres, bramka_miesiaca(cfg, conn, okres))


def _stan_z_bramka(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, bramka: StanBramki
) -> StanRozliczenia:
    """Składa stan siedmiu kroków z gotowej bramki i dolicza tylko krok 4 i krok 6, czyli kwoty.

    Problemy i statusy kroków 1, 2, 3, 5 i 7 nie są liczone drugi raz: bierze je z `bramka`, więc
    `domknij_miesiac` i `stan_miesiaca` nie czytają dokumentów ani rozrachunków dwa razy."""
    rok = int(okres[:4])
    ksiegi_handlowe = _prowadzi_ksiegi(cfg)
    okres_obrotowy = okres_obrotowy_miesiaca(conn, okres) if ksiegi_handlowe else None
    poza_zakresem = bramka.poza_zakresem_ksiegi

    problemy_1 = [p for p in bramka.problemy if p.krok == 1]
    problemy_2 = [p for p in bramka.problemy if p.krok == 2]
    problemy_3 = list(bramka.problemy_kroku3)
    status_3: Status = _status_z_problemow(problemy_3)

    # Krok 4 — wyliczenia. Sprawdzane jest „czy DA SIĘ policzyć", nie
    # wynik. Brak modułu stawek na rok to stan 9 ekranu Wyliczenia: karty
    # pokazują „—", NIGDY 0,00 zł, i program odmawia zamiast podstawić
    # wartość zastępczą.
    #
    # Tor ksiąg pyta o co innego, bo o co innego mu chodzi: nie o stawki
    # PIT i wpisy KPiR, tylko o okres obrotowy, kartotekę podatkową spółki
    # (bez niej nie wiadomo, czy stawka CIT to 9% czy 19% — `podatki.cit
    # .profil_cit_nieustalony`) i o dekrety miesiąca.
    koniec_dzialalnosci = _koniec_przed_okresem_albo_brak(cfg, conn, okres)
    status_4: Status
    powod_4: str
    if ksiegi_handlowe:
        status_4, powod_4 = _stan_kroku_wyliczen_ksiegi(cfg, conn, okres, okres_obrotowy)
    elif uslugi_spolka.jest_spolka_cywilna(cfg):
        # Tak jak `_wyliczenia_miesiaca_spolki_cywilnej`: brak KPiR w miesiącu nie dotyczy VAT spółki.
        status_4, powod_4 = _stan_kroku_wyliczen_vat(cfg, conn, okres)
    elif koniec_dzialalnosci is not None:
        # Po końcu działalności PIT i składki nie mają czego liczyć. Wyjątek: miesiąc 3 kwartału z zaliczką za kwartał.
        status_4, powod_4 = _stan_kroku_wyliczen_po_zakonczeniu(cfg, conn, okres)
    elif not stawki.czy_dostepne(rok):
        status_4 = "Zablokowane"
        powod_4 = (
            f"Brak zakodowanych stawek podatkowych dla {rok} r. — program odmawia "
            "wyliczenia zamiast podstawić wartość zastępczą."
        )
    elif _forma_ryczalt_okresu(cfg, conn, okres):
        status_4, powod_4 = _stan_kroku_wyliczen_ryczaltu(cfg, conn, okres)
    elif okres not in kpir_widok.miesiace_dostepne(conn, rok):
        status_4 = "Oczekuje"
        powod_4 = f"Brak wpisów KPiR w {okres} — nie ma z czego wyliczyć zaliczki."
    else:
        status_4, powod_4 = _stan_kroku_wyliczen_kpir(cfg, conn, okres)

    # Krok 6 — płatności. NIGDY nie blokuje niczego: wpłata podatku jest faktem gospodarczym, wolno jej dokonać
    # przed złożeniem deklaracji. Zakończony jest, gdy zapłacono należne kwoty tego okresu (`_status_kroku_6`).
    # Miesiąc sprzed `cfg.data_rozpoczecia` nie ma zobowiązań do policzenia, więc krok 6 zostaje „Oczekuje” jak krok 7.
    status_6: Status = "Oczekuje" if poza_zakresem else _status_kroku_6(cfg, conn, okres)

    kroki = (
        _krok(1, _status_z_problemow(problemy_1), problemy_1),
        _krok(2, _status_z_problemow(problemy_2), problemy_2),
        _krok(3, status_3, problemy_3),
        _krok(4, status_4, [], powod_4),
        bramka.krok5,
        _krok(6, status_6, []),
        bramka.krok7,
    )

    return StanRozliczenia(
        okres=okres,
        kroki=kroki,
        problemy=bramka.problemy,
        braki_konfiguracji=bramka.braki_konfiguracji,
        # Pusto: wszystkie sprawdzenia są wykonywane. Pole ZOSTAJE — krok
        # bez wykonanego sprawdzenia ma pokazywać
        # „Nieznane”, więc kolejna luka musi mieć gdzie się zgłosić.
        niedostepne_sprawdzenia=(),
        zamkniety=bramka.zamkniety,
        poza_zakresem_ksiegi=poza_zakresem,
        mozna_zamknac=bramka.mozna_zamknac,
        powod_odmowy_zamkniecia=bramka.powod_odmowy_zamkniecia,
    )


def waliduj_gotowosc_miesiaca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    mimo_ostrzezen: bool = False,
    uzasadnienie: str | None = None,
) -> tuple[Problem, ...]:
    """Odmawia zamknięcia miesiąca, którego księga jest niekompletna. Zwraca blokady OBCHODZONE do zapisania
    w dzienniku przez wołającego. Szczegóły furtki i odmowy są przy `_sprawdz_gotowosc_miesiaca`."""
    obchodzone, _ = _sprawdz_gotowosc_miesiaca(
        cfg, conn, okres, mimo_ostrzezen=mimo_ostrzezen, uzasadnienie=uzasadnienie
    )
    return obchodzone


def _sprawdz_gotowosc_miesiaca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    mimo_ostrzezen: bool,
    uzasadnienie: str | None,
) -> tuple[tuple[Problem, ...], StanBramki]:
    """Bramka zamknięcia miesiąca. Zwraca blokady OBCHODZONE i bramkę, z której wolno dalej czytać stan,
    żeby `domknij_miesiac` nie liczył dokumentów drugi raz.
    Zwraca blokady OBCHODZONE — do zapisania w dzienniku przez wołającego.

    Miejsce wywołania: WEWNĄTRZ `uslugi.kpir.zamknij_miesiac_i_eksportuj`,
    w tej samej transakcji co pieczęć — nie tylko w ekranie. Ekran
    wywołuje ją dodatkowo, żeby wyszarzyć przycisk z powodem zamiast
    pokazać wyjątek po kliknięciu, ale gdyby był jedynym miejscem,
    warunek byłby regułą księgową w widgecie i nie obowiązywałby wiersza
    poleceń.

    ## Dlaczego to jest JEDNA brama, a nie dwie

    Dwa częściowo pokrywające się walidatory przed zamknięciem miesiąca
    (ten i `uslugi.kpir.odmow_gdy_niepewny`) dawałyby ten sam stan w dwóch
    różnych komunikatach, zależnie od tego, który zdążył pierwszy, a furtka
    drugiego byłaby nieosiągalna, bo pierwszy rzucałby wcześniej. Ta brama
    ma wszystko, czego tamta nie miała: duplikaty, podział na blokady
    obchodzalne i nie, oraz furtkę.

    ## Furtka: co wolno obejść i za jaką cenę

    Obejść wolno WYŁĄCZNIE blokady `obchodzalna=True` — te, o których
    program czegoś podejrzewa i nie ma gdzie zapisać „obejrzałem, w
    porządku". Blokada nieobchodzalna zostaje nieprzepuszczalna nawet
    przy `mimo_ostrzezen=True`: tam program nie podejrzewa, tylko WIE, że
    nie wie, i ma polecenie, które to rozstrzyga. Druga furtka na ten sam
    warunek przepuściłaby miesiąc BEZ zapisania, jaki był stan faktury w
    KSeF — a ta wiedza ma trafić do `proba_wysylki_ksef`, gdzie jej
    szukają wszyscy, nie do notatki przy zamknięciu.

    Obejście wymaga uzasadnienia, bo bez niego ślad w dzienniku mówi
    tylko „zamknięto wbrew ostrzeżeniu" i nie da się z niego odtworzyć,
    co właściciel wtedy sprawdził.

    Sama funkcja jest CICHA — nic nie zapisuje, także przy obejściu.
    Ślad w dzienniku zostawia wołający (`uslugi.kpir
    ._zapisz_obejscie_blokad`), w tej samej transakcji co pieczęć: albo
    zamknięcie i notatka „wbrew czemu" są w księdze razem, albo nie ma
    żadnego z nich. Gdyby pisała sama, byłaby operacją mutującą i ekran
    nie mógłby jej zawołać, żeby wyszarzyć przycisk."""
    kpir_model.wymagaj_format_miesiaca(okres)
    if _miesiac_trwa(okres):
        # Poza podziałem na blokady obchodzalne i nie: miesiąca w toku nie obchodzi `mimo_ostrzezen`.
        raise RozliczenieError(
            f"Miesiąc {okres} jeszcze trwa. Zamknięcie pieczętuje księgę za cały miesiąc, więc "
            "możliwe jest dopiero po jego końcu. Tej odmowy nie obchodzi nawet `--mimo-ostrzezen`.",
            kod="rozliczenie.miesiac_trwa",
        )
    if _poza_zakresem(cfg, okres):
        # Jak wyżej: poza podziałem na blokady, bo księgi za ten miesiąc nie ma i nie ma czego pieczętować.
        raise RozliczenieError(
            f"Miesiąc {okres} jest przed początkiem prowadzonej księgi ({cfg.data_rozpoczecia.isoformat()}). "
            "Nie ma w nim czego zamknąć, a pieczęci nie da się cofnąć. Tej odmowy nie obchodzi `--mimo-ostrzezen`.",
            kod="rozliczenie.miesiac_poza_zakresem",
        )
    bramka = bramka_miesiaca(cfg, conn, okres)
    blokujace = tuple(p for p in bramka.problemy if p.blokuje_zamkniecie)
    if not blokujace:
        return (), bramka

    nieobchodzalne = tuple(p for p in blokujace if not p.obchodzalna)
    if nieobchodzalne or not mimo_ostrzezen:
        if nieobchodzalne:
            ogon = (
                "Zamknięcie pieczętuje treść księgi; miesiąc zamknięty z brakiem "
                "wymagałby storna, nie poprawki. Tych powodów nie da się pominąć "
                "— każdy ma czynność albo polecenie, które go zdejmuje."
            )
        else:
            ogon = (
                "To są sygnały miękkie — program coś podejrzewa i nie ma gdzie "
                "zapisać „obejrzałem, w porządku”. Jeżeli wiesz, że to nie są "
                "duplikaty, powtórz polecenie z `--mimo-ostrzezen "
                '--uzasadnienie "co sprawdziłem"` — zamknięcie zapisze w '
                "dzienniku, wbrew czemu poszło."
            )
        raise RozliczenieError(
            _komunikat_miesiac_niegotowy(okres, blokujace, ogon), kod="rozliczenie.miesiac_niegotowy"
        )

    if not (uzasadnienie or "").strip():
        raise RozliczenieError(
            _komunikat_miesiac_niegotowy(
                okres,
                blokujace,
                f"Zamknięcie miesiąca {okres} wbrew ostrzeżeniom wymaga uzasadnienia "
                "— bez niego ślad w dzienniku nie mówi, co sprawdziłeś. Dopisz "
                '`--uzasadnienie "..."`.',
            ),
            kod="rozliczenie.miesiac_niegotowy",
        )
    return blokujace, bramka


def waliduj_gotowosc_wysylki(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> None:
    """Odmawia wysyłki deklaracji za miesiąc o niekompletnej księdze.

    Miejsce wywołania: WEWNĄTRZ `uslugi.jpk.wyslij_v7m_i_zapisz`, w
    krótkiej transakcji przed zapisem `proba_wysylki_jpk` — czyli zanim
    cokolwiek poleci do urzędu.

    Sygnatura odbiega od, gdzie stoi
    `waliduj_gotowosc_wysylki(conn, okres)` bez `cfg`. Dokument podaje
    obok `waliduj_gotowosc_miesiaca(cfg, conn, okres)` Z `cfg`, a obie
    czytają ten sam `stan_miesiaca`, który `cfg` potrzebuje (zakres
    księgi, braki konfiguracji). Dwie różne sygnatury na jedną parę
    bliźniaczych bram byłyby pułapką przy czytaniu; wołający
    (`wyslij_v7m_i_zapisz`) i tak `cfg` ma."""
    with odczyt.jeden_odczyt(conn):
        blokujace = tuple(
            p
            for miesiac in _miesiace_bramki_wysylki(cfg, conn, okres)
            for p in bramka_miesiaca(cfg, conn, miesiac).problemy
            if p.blokuje_wysylke
        )
    if blokujace:
        raise RozliczenieError(
            _komunikat_wysylka_zablokowana(okres, blokujace), kod="rozliczenie.wysylka_zablokowana"
        )


def _miesiace_bramki_wysylki(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> tuple[str, ...]:
    """Miesiące, których blokady zatrzymują plik za `okres`.

    Kwartalny JPK_V7K za miesiąc 3 kwartału nieśie sprzedaż wszystkich trzech miesięcy (`jpk.dane
    .zbierz_kwartal`), więc nieudokumentowana sprzedaż z miesiąca 1 albo 2 zaniża deklarację tak samo jak
    z miesiąca 3. Pliki za miesiące 1 i 2 mają tylko swój miesiąc, więc sprawdza się tylko on."""
    if int(okres[5:7]) % 3 != 0 or podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia) is not True:
        return (okres,)
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    return tuple(f"{rok}-{numer:02d}" for numer in range(miesiac - 2, miesiac + 1))


def waliduj_gotowosc_roku(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> None:
    """Odmawia zamknięcia roku, w którego miesiącach zostało coś, czego
    program nie umie potwierdzić.

    Miejsce wywołania: WEWNĄTRZ `uslugi.kpir.zamknij_rok_i_eksportuj`, w
    tej samej transakcji co pieczęć roczna.

    ## Dlaczego bramka miesięczna tu nie wystarcza

    `kpir.zamkniecie_roku.waliduj_kompletnosc_roku` wymaga wszystkich
    miesięcy zamkniętych, więc bramkę miesięczną rok dziedziczy —
    ale TYLKO w chwili zamykania każdego miesiąca. Zmierzone: próba
    wysyłki otwarta PO zapieczętowaniu miesiąca nie jest już pytana przez
    nikogo i rok zamyka się nad nią bez słowa. Pieczęć roczna jest
    nieodwracalna tak samo jak miesięczna, więc pytanie musi paść jeszcze
    raz, tuż przed nią.

    ## Dlaczego tylko blokady NIEOBCHODZALNE

    Blokada obchodzalna (miękki duplikat) została już raz rozstrzygnięta
    przez właściciela przy zamykaniu miesiąca i ślad tego rozstrzygnięcia
    leży w dzienniku. Program nie ma gdzie zapisać „obejrzane, w
    porządku", więc ten sam duplikat siedzi w bazie dalej — pytanie o
    niego drugi raz przy zamknięciu roku byłoby blokadą NIE DO ZDJĘCIA:
    miesiąc już zamknięty, więc powiązać wersji nie sposób, a drugiej
    furtki rok nie dostaje. Rok pyta więc wyłącznie o to, czego program
    nie wie, a co da się rozstrzygnąć poleceniem.

    Miesiące spoza zakresu prowadzonej księgi są pomijane — tam nie ma
    czego pilnować, a `stan_miesiaca` sam je tak oznacza.

    ## Który zbiór miesięcy

    Tor KPiR pyta o dwanaście miesięcy roku kalendarzowego, bo rok
    podatkowy osoby fizycznej jest rokiem kalendarzowym i inny być nie
    może. Tor ksiąg pyta o miesiące OKRESU OBROTOWEGO — tego, który
    obejmuje `rok` — bo rok podatkowy spółki mieszka w `okres_obrotowy
    .data_od`/`data_do` (migracja 0033) i wolno mu być dłuższy niż
    dwanaście miesięcy. Brak okresu jest odmową
    (`KonfiguracjaError`), nie cichym powrotem do kalendarza."""
    if _prowadzi_ksiegi(cfg):
        okres_obrotowy = ksiegi_model.okres_dla_daty(
            conn, date(rok, 12, 31)
        ) or ksiegi_model.okres_dla_daty(conn, date(rok, 1, 1))
        if okres_obrotowy is None:
            raise KonfiguracjaError(
                f"Rok {rok} nie należy do żadnego okresu obrotowego w tej bazie. "
                "Księgi rachunkowe zamyka się za OKRES OBROTOWY, nie za rok "
                "kalendarzowy — bez okresu nie wiadomo, które miesiące do niego "
                "należą.\n"
                "CO ZROBIĆ: `python -m eliczydlo ksiegi okres lista` pokazuje "
                "okresy tej bazy; `ksiegi okres otworz --nazwa NAZWA --od "
                "RRRR-MM-DD --do RRRR-MM-DD` zakłada brakujący.",
                kod="konfiguracja.brak_okresu_obrotowego",
            )
        miesiace = _miesiace_okresu_obrotowego(okres_obrotowy)
    else:
        # Bez ksiąg miesiące po końcu działalności (wpis przekształcenia albo config) nie mają co zamykać.
        koniec = kpir_zamkniecie_roku.koniec_dzialalnosci(conn, cfg.data_zakonczenia)
        miesiace = [
            f"{rok}-{numer:02d}"
            for numer in range(1, 13)
            if koniec is None or f"{rok}-{numer:02d}" <= koniec.strftime("%Y-%m")
        ]

    _odmow_gdy_miesiace_niegotowe(cfg, conn, miesiace, f"roku {rok}")


def waliduj_gotowosc_okresu_obrotowego(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres_obrotowy: ksiegi_model.OkresObrotowy
) -> None:
    """Bramka pieczęci okresu obrotowego (`ksiegi zamknij`, okno, strona).

    Te same blokady co `waliduj_gotowosc_roku`, ale po miesiącach TEGO okresu: spółka z okresem
    innym niż rok kalendarzowy nie może zapieczętować okresu, w którym została otwarta próba wysyłki
    do KSeF albo JPK i faktura bez dekretu. Pieczęć jest nieodwracalna,
    a po niej wyzwalacze migracji 0036 nie wpuszczają już żadnego dekretu do okresu.

    Wołana w `zamknij_okres_obrotowy` w tej samej transakcji co pieczęć."""
    _odmow_gdy_miesiace_niegotowe(
        cfg,
        conn,
        _miesiace_okresu_obrotowego(okres_obrotowy),
        f"okresu obrotowego „{okres_obrotowy.nazwa}”",
    )


def zamknij_okres_obrotowy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres_id: int,
    *,
    data_zatwierdzenia: date | None,
    kontekst: Kontekst,
    bez_zatwierdzenia: bool = False,
) -> uslugi_ksiegi.WynikZamknieciaOkresu:
    """„Zamknij okres” (okno, strona, CLI): jedyna droga do pieczęci okresu obrotowego.

    Bramka `waliduj_gotowosc_okresu_obrotowego` i pieczęć `uslugi.ksiegi.zamknij_okres` idą w JEDNEJ
    transakcji, więc odmowa bramki nie zostawia częściowego zamknięcia. Bramka żyje w tej usłudze, a nie
    w kliencie, żeby CLI, okno i strona odmawiały tak samo. Bramka siedzi tu, a nie w `uslugi.ksiegi`,
    bo `rozliczenie` importuje `ksiegi` i odwrotny import dałby cykl.
    """
    with transakcja(conn):
        okres = ksiegi_model.okres_po_id(conn, okres_id)
        _sprawdz_zatwierdzenie_sprawozdania(conn, okres, data_zatwierdzenia, bez_zatwierdzenia=bez_zatwierdzenia)
        waliduj_gotowosc_okresu_obrotowego(cfg, conn, okres)
        if data_zatwierdzenia is not None and not _uchwaly_zatwierdzenia(conn, okres):
            # Ten wpis dziennika jest zapisem daty zatwierdzenia: bez niego pieczęć nie mówi, kiedy sprawozdanie przyjęto.
            # Bez daty (okres przed likwidacją albo upadłością) program nie pisze uchwały, więc nie liczy od niej terminu KRS.
            zdarzenia_podmiotu.zapisz_zdarzenie(
                conn,
                rodzaj="uchwala_zatwierdzenia",
                data=data_zatwierdzenia,
                bilans_tekst=okres.data_do.isoformat(),
                kontekst=kontekst,
            )
        return uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)


def _uchwaly_zatwierdzenia(conn: sqlite3.Connection, okres: ksiegi_model.OkresObrotowy) -> list[zdarzenia_podmiotu.Zdarzenie]:
    """Uchwały zatwierdzające sprawozdanie za ten dzień bilansowy, z dziennika zdarzeń podmiotu."""
    return [
        z
        for z in zdarzenia_podmiotu.odczytaj(conn, "uchwala_zatwierdzenia")
        if z.bilans == okres.data_do
    ]


def _okres_przed_likwidacja_lub_upadloscia(conn: sqlite3.Connection, okres: ksiegi_model.OkresObrotowy) -> bool:
    """Okres, który kończy się dzień przed otwarciem likwidacji, albo przed ogłoszeniem upadłości.

    Dla takiego okresu zamknięcie bez daty zatwierdzenia jest dopuszczalne po wyraźnej zgodzie. Źródła prawa
    rozchodzą się co do tego, czy taki okres wymaga uchwały, a rozstrzyga jednostka."""
    if okres.podstawa_zamkniecia == "ogloszenie_upadlosci":
        return True
    likwidacja = uslugi_likwidacja.stan(conn)
    return likwidacja is not None and likwidacja.okres_przed_id == okres.id


def _dzis_do_zatwierdzenia() -> date:
    """Górna granica daty zatwierdzenia. Osobna funkcja, żeby testy mogły ją podmienić bez zegara miesiąca (`_dzis`)."""
    return _dzis()


def _sprawdz_zatwierdzenie_sprawozdania(
    conn: sqlite3.Connection,
    okres: ksiegi_model.OkresObrotowy,
    data_zatwierdzenia: date | None,
    *,
    bez_zatwierdzenia: bool = False,
) -> None:
    """Sprawozdanie zatwierdza się PO dniu bilansowym i nie w przyszłości. Gdy w dzienniku jest uchwała za ten
    bilans, jej data musi być tą podaną. Odmowa idzie przed bramką i przed pieczęcią (art. 54 ust. 1 i art. 12
    ust. 4 ustawy o rachunkowości: księgi zamyka się ostatecznie po zatwierdzeniu sprawozdania).

    Bez daty zamyka się tylko okres przed likwidacją albo upadłością i tylko z `bez_zatwierdzenia=True`. Podanie
    obu naraz to sprzeczność, a nie wybór."""
    kod = "rozliczenie.zatwierdzenie_sprawozdania"
    if data_zatwierdzenia is None:
        if bez_zatwierdzenia and _okres_przed_likwidacja_lub_upadloscia(conn, okres):
            return
        if bez_zatwierdzenia:
            raise RozliczenieError(
                f"Okres „{okres.nazwa}” nie jest okresem przed likwidacją ani przed ogłoszeniem upadłości, więc "
                "zamknięcie bez daty zatwierdzenia nie wchodzi w grę. Podaj dzień zatwierdzenia sprawozdania "
                "(art. 12 ust. 4 i art. 54 ust. 1 ustawy o rachunkowości).",
                kod=kod,
            )
        if _okres_przed_likwidacja_lub_upadloscia(conn, okres):
            raise RozliczenieError(
                f"Okres „{okres.nazwa}” kończy się przed likwidacją albo ogłoszeniem upadłości. Źródła prawa rozchodzą "
                "się co do tego, czy taki okres wymaga zatwierdzenia sprawozdania, i decyduje jednostka. "
                "Podaj dzień zatwierdzenia albo zamknij bez daty po wyraźnej zgodzie (`--bez-zatwierdzenia`).",
                kod=kod,
            )
        raise RozliczenieError(
            f"Okres „{okres.nazwa}” wymaga dnia zatwierdzenia sprawozdania (art. 12 ust. 4 i art. 54 ust. 1 ustawy "
            "o rachunkowości). Podaj go, zanim zamkniesz okres.",
            kod=kod,
        )
    if bez_zatwierdzenia:
        raise RozliczenieError(
            "Podano jednocześnie dzień zatwierdzenia i zgodę na zamknięcie bez niego. Wybierz jedno.",
            kod=kod,
        )
    if data_zatwierdzenia <= okres.data_do:
        raise RozliczenieError(
            f"Okres „{okres.nazwa}” ma dzień bilansowy {okres.data_do.isoformat()}. Sprawozdanie zatwierdza się "
            f"po tym dniu, a podano {data_zatwierdzenia.isoformat()}. Księgi zamyka się ostatecznie po zatwierdzeniu "
            "sprawozdania (art. 12 ust. 4 i art. 54 ust. 1 ustawy o rachunkowości).",
            kod=kod,
        )
    dzis = _dzis_do_zatwierdzenia()
    if data_zatwierdzenia > dzis:
        raise RozliczenieError(
            f"Data zatwierdzenia {data_zatwierdzenia.isoformat()} jest późniejsza niż dziś ({dzis.isoformat()}). "
            "Zatwierdzenie odbywa się w dniu uchwały, nie przed nią.",
            kod=kod,
        )
    uchwaly = _uchwaly_zatwierdzenia(conn, okres)
    if uchwaly:
        ostatnia = max(uchwaly, key=lambda z: z.data)
        if ostatnia.data != data_zatwierdzenia:
            raise RozliczenieError(
                f"W dzienniku jest uchwała zatwierdzająca sprawozdanie za {okres.data_do.isoformat()} z dnia "
                f"{ostatnia.data.isoformat()}, a podano {data_zatwierdzenia.isoformat()}. Podaj tę datę albo "
                "wycofaj błędny wpis: `zdarzenia lista`, potem `zdarzenia wycofaj --wpis N`.",
                kod=kod,
            )


def _odmow_gdy_miesiace_niegotowe(
    cfg: Konfiguracja, conn: sqlite3.Connection, miesiace: list[str], etykieta: str
) -> None:
    wg_miesiaca: dict[str, tuple[Problem, ...]] = {}
    # Jeden blok na całą pętlę: lista zakupów roku i lista bez wpisu są czytane raz, a nie raz na miesiąc.
    with odczyt.jeden_odczyt(conn):
        for okres in miesiace:
            bramka = bramka_miesiaca(cfg, conn, okres)
            if bramka.poza_zakresem_ksiegi:
                continue
            blokujace = tuple(
                p for p in bramka.problemy if p.blokuje_zamkniecie and not p.obchodzalna
            )
            if blokujace:
                wg_miesiaca[okres] = blokujace

    if wg_miesiaca:
        raise RozliczenieError(
            _komunikat_rok_niegotowy(etykieta, wg_miesiaca), kod="rozliczenie.rok_niegotowy"
        )


def oznacz_kontrole_zakonczona(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst
) -> None:
    """`Oznacz kontrolę jako zakończoną` (ekran Kontrola, krok 3).

    Schemat nie ma tabeli na tę informację. Zapis idzie więc WYŁĄCZNIE do
    `dziennik_zdarzen`, tym samym wzorcem co `uslugi.kpir
    ._zapisz_obejscie_blokad` (decyzja bez własnej kolumny, tylko ślad w
    dzienniku) — nie dopisuje kolumny do `zamkniecie_miesiaca` ani nowej
    tabeli.

    Odmawia z `RozliczenieError` (kod `rozliczenie.kontrola_niegotowa`),
    gdy krok 3 ma własne otwarte problemy."""
    problemy_kroku_3 = bramka_miesiaca(cfg, conn, okres).problemy_kroku3
    if problemy_kroku_3:
        raise RozliczenieError(
            _komunikat_kontrola_niegotowa(okres, problemy_kroku_3), kod="rozliczenie.kontrola_niegotowa"
        )

    with operacja(conn, kontekst):
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                operacja="kontrola_miesiaca.zakonczona",
                encja="kontrola_miesiaca",
                dane_po={"okres": okres},
            )


@dataclass(frozen=True)
class PozycjaWyliczenia:
    """Jedna karta ekranu Wyliczenia: PIT-36L, składka
    zdrowotna albo VAT."""

    nazwa: str
    kwota_tekst: str
    podstawa_tekst: str
    odliczenia_tekst: str
    zastrzezenie: str
    #: Te same kwoty jako `Decimal` (`None` = brak wiedzy albo „—”); ekran WWW
    #: formatuje je sam (separator tysięcy), a `*_tekst` zostają dla okna i CLI.
    kwota: Decimal | None = None
    podstawa: Decimal | None = None
    odliczenia: Decimal | None = None


@dataclass(frozen=True)
class WyliczeniaMiesiaca:
    """Model widoku ekranu „Rozliczenie miesiąca > Wyliczenia” (krok 4).
    `razem_tekst` jest sumą trzech pozycji
    (`_kwoty_vat_wg_metody` daje VAT-owi realną kwotę do zapłaty wg metody
    podatnika; suma PIT+składka bez VAT czytałaby się jako pełne
    „razem”, którym by nie była). `policzono_ts` zostaje pusty zawsze:
    wyliczenie jest liczone na żądanie i nigdzie nie zapisywane
    — nie ma czego tu wstawić, dopóki
    nikt nie zaprojektuje tabeli historii wyliczeń."""

    okres: str
    pozycje: tuple[PozycjaWyliczenia, ...]
    #: Zobowiązania, których TEN PODMIOT nie ma — zdaniem z powodem, nie
    #: kartą z kwotą i nie pustym miejscem. Puste miejsce byłoby gorsze
    #: od zdania: właściciel
    #: nie odróżniłby „nie dotyczy" od „program tego jeszcze nie liczy".
    #: Tor KPiR ma tu pustą krotkę — jednoosobowa działalność płaci
    #: wszystkie trzy pozycje, które ekran rysuje.
    nie_dotyczy: tuple[str, ...]
    razem_tekst: str
    wersja_regul: str
    policzono_ts: str
    #: Tor źródeł kroku 4: `True` to wpisy KPiR (JDG, spółka cywilna), `False` to dekrety księgi handlowej
    #: (spółka z o.o.). Ekran pokazuje tylko wpisy KPiR, więc przy `False` nie włącza „Pokaż źródła”.
    zrodla_kpir: bool
    #: Zdanie, czemu lista źródeł jest pusta albo niedostępna: dekrety spółki z o.o. albo ewidencja ryczałtu.
    #: Puste, gdy `zrodla_kpir` jest True. Ekran pokazuje TO zdanie, a nie stały tekst o spółce.
    powod_braku_zrodel: str = ""
    #: `razem_tekst` jako `Decimal` (`None`, gdy suma jest nieznana).
    razem: Decimal | None = None


#: Powód braku źródeł dla spółki z o.o.: źródłem wyliczenia są dekrety księgi handlowej.
POWOD_BRAKU_ZRODEL_KSIEGI = (
    "Spółka prowadzi księgi handlowe: źródłem wyliczenia są dekrety, których ten ekran nie pokazuje."
)
#: Powód braku źródeł dla ryczałtu: źródłem jest ewidencja przychodów, nie KPiR.
POWOD_BRAKU_ZRODEL_RYCZALTU = (
    "Ryczałt nie prowadzi KPiR: źródłem wyliczenia jest ewidencja przychodów (ekran Ryczałt)."
)

#: Zdania „nie dotyczy" dla spółki z o.o.
#: Podstawa prawna stoi w zdaniu, bo bez niej „nie dotyczy" jest
#: twierdzeniem programu, a z nią — cytatem, który da się sprawdzić.
NIE_DOTYCZY_SPOLKI: tuple[str, ...] = (
    "Składka zdrowotna — nie dotyczy spółki z o.o.: art. 66 ust. 1 ustawy "
    "o świadczeniach opieki zdrowotnej finansowanych ze środków publicznych "
    "wymienia OSOBY podlegające ubezpieczeniu, nie osoby prawne. Składkę "
    "zdrowotną z działalności płaci osoba fizyczna, nie spółka.",
    "PIT-36L — nie dotyczy spółki z o.o.: podatek dochodowy osoby prawnej "
    "liczy się jako CIT (karta „Zaliczka CIT” wyżej), a PIT-36L jest "
    "zeznaniem osoby fizycznej opodatkowanej liniowo.",
)

#: Zdanie na miesiącu, który nie jest miesiącem zaliczki kwartalnej: karty CIT nie ma w kroku 4 ani w sumie.
ZDANIE_CIT_KWARTALNY_POZA_ZALICZKA = (
    "Zaliczka CIT — w tym miesiącu zaliczki nie ma. Spółka na zaliczkach kwartalnych płaci je "
    "za marzec, czerwiec, wrzesień i grudzień, w terminie do 20. dnia miesiąca po kwartale "
    "(art. 25 ust. 1b i 1c ustawy o CIT)."
)

#: Zdanie na każdym miesiącu spółki na ryczałcie od dochodów spółek. Zaliczek z art. 25 tu nie ma, więc zdanie
#: o kwartalnym kalendarzu byłoby nieprawdą także w marcu, a podatek liczy się w rocznej deklaracji.
ZDANIE_CIT_RYCZALT = (
    "Zaliczka CIT — w tym miesiącu zaliczki nie ma: spółka płaci ryczałt od dochodów spółek "
    "(art. 28f i nast. ustawy o CIT), a podatek liczy się w rocznej deklaracji (art. 28r ust. 1)."
)

#: Zdania „nie dotyczy” dla spółki cywilnej. Dochód dzielą wspólnicy według udziałów (art. 8
#: ust. 1 ustawy o PIT), więc PIT i składka to ich zobowiązania, nie spółki.
NIE_DOTYCZY_SPOLKI_CYWILNEJ: tuple[str, ...] = (
    "PIT-36L — nie dotyczy spółki cywilnej: dochód dzielą wspólnicy według udziałów, "
    "a PIT liczy każdy wspólnik osobno (art. 8 ust. 1 ustawy o PIT).",
    "Składka zdrowotna — nie dotyczy spółki cywilnej: art. 66 ust. 1 ustawy o świadczeniach "
    "opieki zdrowotnej finansowanych ze środków publicznych wymienia OSOBY podlegające "
    "ubezpieczeniu; spółka cywilna nie jest taką osobą, a składkę płaci wspólnik z udziału w dochodzie.",
)

#: Zastrzeżenie karty i zobowiązania CIT — bliźniacze do
#: `deklaracja.ZASTRZEZENIE_ZALICZKI_NALEZNE_NIE_ZAPLACONE` toru PIT.
#: `WyliczeniaMiesiaca` pokazuje zastrzeżenie
#: WPROST: kwota jest należna, nie zapłacona, i bez tego zdania karta
#: czytałaby się jak potwierdzenie zapłaty.
ZASTRZEZENIE_ZALICZKI_CIT = (
    "Kwota NALEŻNA, nie zapłacona. Liczona narastająco od początku okresu "
    "obrotowego i pomniejszona o zaliczki FAKTYCZNIE zaewidencjonowane "
    "(`podatki wplata dodaj --rodzaj zaliczka_cit`) — pusty rejestr wpłat znaczy "
    "„nie zapłacono”, bo program nie pobiera stanu mikrorachunku."
)


def _zaliczka_cit_lub_powod(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[podatki_cit.Zaliczka | None, str]:
    """Zaliczka CIT za `okres` raz na blok `jeden_odczyt`, tak jak PIT w `_dane_pit_lub_powod`."""
    return odczyt.raz(
        ("_zaliczka_cit_lub_powod", id(conn), id(cfg), okres),
        lambda: _zaliczka_cit_lub_powod_z_bazy(cfg, conn, okres),
    )


def _zaliczka_cit_lub_powod_z_bazy(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[podatki_cit.Zaliczka | None, str]:
    """`(zaliczka, "")` albo `(None, powód)` — nigdy `(None, "")`.

    Dwa powody, dla których zaliczki CIT nie da się policzyć, i oba są
    ODMOWĄ z nazwanym brakiem, nie zerem: miesiąc poza okresami
    obrotowymi oraz brak kartoteki podatkowej spółki na ten dzień
    (`podatki.profil_cit_nieustalony` — bez niej nie wiadomo, czy
    stawka to 9% czy 19%, a to różnica ponad połowy podatku).

    `podatki.cit_dzien_poza_okresem` łapany jest MIMO wyszukania okresu po dacie:
    `podatki.cit.zaliczka` przycina dzień do `okres.data_do` i sprawdza
    go po swojemu, więc miesiąc przecięty granicą okresów może tam
    jeszcze odpaść. Przepuszczenie tego wyjątku zabrałoby właścicielowi
    cały ekran wyliczeń za pytanie o jeden miesiąc."""
    okres_obrotowy = okres_obrotowy_miesiaca(conn, okres)
    if okres_obrotowy is None:
        return None, (
            f"Miesiąc {okres} nie należy do żadnego okresu obrotowego — nie ma "
            "okresu, za który liczyłaby się zaliczka CIT narastająco "
            "(`ksiegi okres otworz`)."
        )
    try:
        return (
            uslugi_cit.zaliczka(cfg, conn, okres_id=okres_obrotowy.id, miesiac=okres),
            "",
        )
    except (PodatkiError, NieprawidloweDaneError) as blad:
        return None, str(blad)
    except KsiegiError as blad:
        # Odmowa przychodu z księg (konto dwustronne) to odmowa zaliczki, nie błąd kroku:
        # bez tego jej wyjście blokowałoby wysyłkę JPK i zamknięcie miesiąca.
        if blad.kod not in ksiegi_zamkniecie.KODY_ODMOWY_PRZYCHODU_CIT:
            raise
        return None, str(blad)


def _miesiace_zaliczek_lub_powod(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[tuple[str, ...], str]:
    """`(miesiące, "")` albo `(powód)` — za które miesiące okresu
    obrotowego, do którego należy `okres`, spółka płaci zaliczkę CIT.

    Odpowiedź daje `uslugi.cit.miesiace_zaliczek`, czyli `ProfilCit
    .czestotliwosc_zaliczek` z kartoteki podatkowej. Bez tej funkcji krok
    6 stawiał zobowiązanie z tytułu zaliczki CIT w KAŻDYM miesiącu, więc
    spółka na zaliczkach kwartalnych dostawała osiem zobowiązań, których
    nie ma, każde z terminem wziętym wprost z kalendarza.

    Powód jest KRÓTKI, bo trafia do `ZobowiazanieDoZaplaty.nazwa` —
    długie zdanie z podstawą prawną stoi w `_zaliczka_cit_lub_powod`,
    które wypełnia kartę kroku"""
    okres_obrotowy = okres_obrotowy_miesiaca(conn, okres)
    if okres_obrotowy is None:
        return (), "miesiąc poza okresami obrotowymi (`ksiegi okres otworz`)"
    try:
        return uslugi_cit.miesiace_zaliczek(cfg, conn, okres_id=okres_obrotowy.id), ""
    except PodatkiError:
        return (), "brak kartoteki podatkowej spółki (`cit profil ustal`)"


def _spolka_na_ryczalcie(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy kartoteka CIT spółki na ostatni dzień miesiąca `okres` ma formę ryczałtu od dochodów spółek.
    Ryczałt nie ma zaliczek miesięcznych ani kwartalnych, więc zdanie o kwartale go nie dotyczy."""
    karta = uslugi_cit.profil_lub_brak(conn, na_dzien=_granice_miesiaca(okres)[1])
    return karta is not None and karta.status_podatnika == "ryczalt"


def _pozycja_cit(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> PozycjaWyliczenia:
    """Karta „Zaliczka CIT" kroku 4 — kształt `PozycjaWyliczenia`
    współdzielony z PIT-em i VAT-em.

    Slot `odliczenia_tekst` niesie tu ZALICZKI JUŻ ZAPŁACONE za miesiące
    tego okresu: CIT nie ma pola „odliczenia", a to jedyna wielkość, o
    którą podatek narastająco jest pomniejszany. Ten sam zabieg, którym
    karta VAT wkłada w ten slot `p_38_podatek_nalezny` — współdzielony
    jest kształt, nie znaczenie.

    Braku nie zastępuje zero: `_KWOTA_NIEZNANA` we wszystkich trzech
    polach i powód w `zastrzezenie`. Zero jest twierdzeniem („nic nie
    należne"), myślnik jest brakiem wiedzy."""
    zaliczka_cit, powod = _zaliczka_cit_lub_powod(cfg, conn, okres)
    if zaliczka_cit is None:
        return PozycjaWyliczenia(
            nazwa="Zaliczka CIT",
            kwota_tekst=_KWOTA_NIEZNANA,
            podstawa_tekst=_KWOTA_NIEZNANA,
            odliczenia_tekst=_KWOTA_NIEZNANA,
            zastrzezenie=powod,
        )
    return PozycjaWyliczenia(
        nazwa="Zaliczka CIT",
        kwota_tekst=f"{formatuj_kwote(zaliczka_cit.do_zaplaty)} zł",
        podstawa_tekst=f"{formatuj_kwote(zaliczka_cit.podstawa)} zł",
        odliczenia_tekst=f"{formatuj_kwote(zaliczka_cit.zaplacono)} zł",
        zastrzezenie=ZASTRZEZENIE_ZALICZKI_CIT,
        kwota=zaliczka_cit.do_zaplaty,
        podstawa=zaliczka_cit.podstawa,
        odliczenia=zaliczka_cit.zaplacono,
    )


def _kwoty_vat_wg_metody(
    conn: sqlite3.Connection, cfg: Konfiguracja, okres: str
) -> tuple[Decimal | None, Decimal, Decimal, str]:
    """`(kwota do zapłaty, podstawa, należny, zastrzeżenie)` karty VAT wg
    metody podatnika z profilu (`podatki.profil.jpk_kwartalny`), JEDNO
    miejsce dla kroku 4 i kroku 6 obu form prawnych:

    - miesięczna: P_51/P_37/P_38 miesiąca z `jpk.dane.zbierz`, bez
      zastrzeżenia;
    - kwartalna, miesiące 1-2 kwartału: kwota ZNANA zero — wpłata VAT w
      tych miesiącach nie istnieje (art. 103 ust. 2 ustawy o VAT, t.j.
      Dz.U. 2026 poz. 1263), podstawa i należny zostają z rejestru
      miesiąca;
    - kwartalna, miesiąc 3 kwartału: kwota, podstawa i należny z
      DEKLARACJI KWARTALNEJ (`jpk.dane.zbierz_kwartal`) — ta sama
      wielkość, którą plik JPK_V7K wysyła do urzędu, plus zastrzeżenie
      o wpłacie kwartalnej;
    - kwartalna, a próg z załącznika nr 15 przekroczony od miesiąca tego
      okresu: miesiąc rozliczany miesięcznie (kwota z P_51 miesiąca), z
      zastrzeżeniem o progu; przy pozycji bez rodzaju kwota nieznana z powodem;
    - `None` (metody nie wolno wybrać): kwota `None` z powodem, co
      uzupełnić — nigdy miesięczna liczba wpisana kwartalnikowi."""
    utrata = _vat_utracony_w_miesiacu(cfg, conn, okres)
    if podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, cfg.data_rozpoczecia) is False and not utrata:
        return (
            Decimal("0"),
            Decimal("0"),
            Decimal("0"),
            uslugi_ksiegi_dokumenty.tekst_vat_nie_dotyczy(cfg),
        )
    # Po utracie zwolnienia deklaracją miesiąca jest JPK_V7M, więc metoda kwartalna z profilu nie obowiązuje.
    metoda = False if utrata else podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia)
    if metoda is None:
        dane_miesiaca = _dane_jpk_miesiaca(cfg, conn, okres)
        return (
            None,
            dane_miesiaca.p_37_suma_podstaw,
            dane_miesiaca.p_38_podatek_nalezny,
            (
                _brak_metody_za_okres(cfg, conn, okres)
            ),
        )
    # Przekroczenie progu z załącznika nr 15 zamyka kwartalną metodę od miesiąca `od_miesiaca`, więc ten miesiąc
    # rozlicza się miesięcznie, nawet gdy profil mówi „kwartalna”. Pozycja bez rodzaju nie daje pewnej kwoty.
    naruszenie = jpk_v7k.naruszenie_progu_dla_okresu(conn, okres) if metoda else None
    if naruszenie is not None and not naruszenie.pewne:
        dane_miesiaca = _dane_jpk_miesiaca(cfg, conn, okres)
        return (
            None,
            dane_miesiaca.p_37_suma_podstaw,
            dane_miesiaca.p_38_podatek_nalezny,
            jpk_v7k.opis_naruszenia_zal15(naruszenie, okres),
        )
    if metoda and naruszenie is None:
        if int(okres[5:7]) % 3 == 0:
            # Kwartał liczy się tylko w miesiącu 3: miesiące 1 i 2 nie płacą VAT, więc nie czytają całego kwartału.
            kwartal = jpk_dane.zbierz_kwartal(
                conn, okres, cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_kwartalu(cfg, conn, okres)
            )
            # Brak P_39 kwartału to kwota nieznana z powodem (karta VAT pokazuje myślnik), nie zero.
            kwota, powod = jpk_dane.odczyt_lub_powod(
                lambda: jpk_dane.nalezny_vat_po_obnizeniu(conn, okres, kwartal.kwartal_dane.p_51_do_zaplaty)
            )
            zastrzezenie = powod or (
                "Kwota VAT za CAŁY KWARTAŁ — jedyna wpłata, do 25. dnia miesiąca "
                "po kwartale (art. 103 ust. 2 ustawy o VAT, Dz.U. 2026 poz. 1263); "
                "deklaracja kwartalna idzie w pliku JPK_V7K za ten miesiąc."
            )
            return (
                kwota,
                kwartal.kwartal_dane.p_37_suma_podstaw,
                kwartal.kwartal_dane.p_38_podatek_nalezny,
                zastrzezenie,
            )
        dane_miesiaca = _dane_jpk_miesiaca(cfg, conn, okres)
        return (
            Decimal("0"),
            dane_miesiaca.p_37_suma_podstaw,
            dane_miesiaca.p_38_podatek_nalezny,
            (
                "Bez wpłaty VAT w tym miesiącu: podatnik kwartalny płaci VAT raz za "
                "kwartał, do 25. dnia miesiąca następującego po kwartale (art. 103 "
                "ust. 2 ustawy o VAT, Dz.U. 2026 poz. 1263). Kwartał rozliczy plik "
                "za ostatni miesiąc kwartału."
            ),
        )
    dane_miesiaca = _dane_jpk_miesiaca(cfg, conn, okres)
    kwota, powod = jpk_dane.odczyt_lub_powod(
        lambda: jpk_dane.nalezny_vat_po_obnizeniu(conn, okres, dane_miesiaca.p_51_do_zaplaty)
    )
    zdanie_progu = "" if naruszenie is None else jpk_v7k.opis_naruszenia_zal15(naruszenie, okres)
    return (
        kwota,
        dane_miesiaca.p_37_suma_podstaw,
        dane_miesiaca.p_38_podatek_nalezny,
        " ".join(zdanie for zdanie in (zdanie_progu, powod) if zdanie),
    )


def _kwoty_vat_albo_powod(
    conn: sqlite3.Connection, cfg: Konfiguracja, okres: str
) -> tuple[Decimal | None, Decimal | None, Decimal | None, str]:
    """Kwoty VAT za `okres` raz na blok `jeden_odczyt`, tak jak PIT w `_dane_pit_lub_powod`."""
    return odczyt.raz(
        ("_kwoty_vat_albo_powod", id(conn), id(cfg), okres),
        lambda: _kwoty_vat_albo_powod_z_bazy(conn, cfg, okres),
    )


def _kwoty_vat_albo_powod_z_bazy(
    conn: sqlite3.Connection, cfg: Konfiguracja, okres: str
) -> tuple[Decimal | None, Decimal | None, Decimal | None, str]:
    """`_kwoty_vat_wg_metody`, a odmowa ewidencji VAT (`BladProgramuError`: nieaktualne obniżenie, brak
    rejestru importu) zostaje kwotą nieznaną z powodem. Ekran Wyliczenia i Płatności pokazuje wtedy pozycję
    VAT z myślnikiem, a PIT i składka zostają widoczne. Jedno miejsce dla kroku 4 i obu ekranów."""
    try:
        return _kwoty_vat_wg_metody(conn, cfg, okres)
    except BladProgramuError as blad:
        return None, None, None, str(blad)


def _vat_wyliczenie(
    kwoty: tuple[Decimal | None, Decimal | None, Decimal | None, str],
) -> PozycjaWyliczenia:
    """Karta VAT kroku 4 z `_kwoty_vat_albo_powod` — jeden kształt dla obu
    form prawnych. Kwota nieznana dostaje myślnik (`_KWOTA_NIEZNANA`), nie
    „0,00 zł”: brak danych to odmowa, nie wartość zastępcza. Podstawa i należny zostają z rejestru
    miesiąca, chyba że ewidencja odmawia: wtedy są nieznane razem z kwotą."""
    kwota, podstawa, nalezny, zastrzezenie = kwoty
    return PozycjaWyliczenia(
        nazwa="VAT",
        kwota_tekst=(
            f"{formatuj_kwote(kwota)} zł" if kwota is not None else _KWOTA_NIEZNANA
        ),
        podstawa_tekst=(
            f"{formatuj_kwote(podstawa)} zł" if podstawa is not None else _KWOTA_NIEZNANA
        ),
        odliczenia_tekst=(
            f"{formatuj_kwote(nalezny)} zł" if nalezny is not None else _KWOTA_NIEZNANA
        ),
        zastrzezenie=zastrzezenie,
        kwota=kwota,
        podstawa=podstawa,
        odliczenia=nalezny,
    )


def _wyliczenia_miesiaca_ksiegi(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> WyliczeniaMiesiaca:
    """Krok 4 spółki: zaliczka CIT i VAT, plus dwa zdania „nie dotyczy".

    `wersja_regul` idzie przez `rejestr_regul.wersja_regul_cit`, nie
    `wersja_regul`: stempel ma nazywać reguły, którymi TA kwota została
    policzona. Stempel PIT-owy przy kwocie CIT-owej byłby napisem
    poprawnym składniowo i fałszywym co do treści.

    `razem_tekst` jest myślnikiem, gdy zaliczki CIT albo kwoty VAT
    policzyć się nie dało — suma z nieznanym składnikiem nie jest sumą,
    a „VAT + 0" byłoby twierdzeniem, że CIT albo kwartalny VAT wynosi
    zero."""
    zaliczka_cit, _ = _zaliczka_cit_lub_powod(cfg, conn, okres)
    kwoty_vat = _kwoty_vat_albo_powod(conn, cfg, okres)

    vat = _vat_wyliczenie(kwoty_vat)
    kwota_vat = kwoty_vat[0]
    # W miesiącu bez zaliczki kwartalnej karta CIT z kwotą byłaby zobowiązaniem, którego nie ma;
    # ten sam kalendarz, który krok 6 stosuje do wiersza CIT, rozstrzyga o tym.
    miesiace_zaliczek, powod_kalendarza = _miesiace_zaliczek_lub_powod(cfg, conn, okres)
    if not powod_kalendarza and okres not in miesiace_zaliczek:
        zdanie_cit = ZDANIE_CIT_RYCZALT if _spolka_na_ryczalcie(conn, okres) else ZDANIE_CIT_KWARTALNY_POZA_ZALICZKA
        return WyliczeniaMiesiaca(
            okres=okres,
            pozycje=(vat,),
            zrodla_kpir=not _prowadzi_ksiegi(cfg),
            powod_braku_zrodel=_powod_braku_zrodel(cfg),
            nie_dotyczy=NIE_DOTYCZY_SPOLKI + (zdanie_cit,),
            razem_tekst=_KWOTA_NIEZNANA if kwota_vat is None else f"{formatuj_kwote(kwota_vat)} zł",
            razem=kwota_vat,
            wersja_regul=rejestr_regul.wersja_regul_cit(date.fromisoformat(f"{okres}-01")),
            policzono_ts="",
        )

    cit = _pozycja_cit(cfg, conn, okres)
    razem_cit: Decimal | None = None
    if zaliczka_cit is None or kwota_vat is None:
        razem_tekst = _KWOTA_NIEZNANA
    else:
        razem_cit = zaliczka_cit.do_zaplaty + kwota_vat
        razem_tekst = f"{formatuj_kwote(razem_cit)} zł"

    return WyliczeniaMiesiaca(
        okres=okres,
        pozycje=(cit, vat),
        zrodla_kpir=not _prowadzi_ksiegi(cfg),
            powod_braku_zrodel=_powod_braku_zrodel(cfg),
        nie_dotyczy=NIE_DOTYCZY_SPOLKI,
        razem_tekst=razem_tekst,
        razem=razem_cit,
        wersja_regul=rejestr_regul.wersja_regul_cit(
            date.fromisoformat(f"{okres}-01")
        ),
        policzono_ts="",
    )


def _wyliczenia_miesiaca_spolki_cywilnej(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> WyliczeniaMiesiaca:
    """Krok 4 spółki cywilnej: sam VAT i dwa zdania „nie dotyczy”. PIT i składka należą do
    wspólników i nie są w tym podmiocie zobowiązaniami, więc karty ich nie pokazują.
    Tor JDG tej gałęzi nie przechodzi: `dane_zaliczki` odmawia spółce przez `wymagaj_kpir`."""
    kwoty_vat = _kwoty_vat_albo_powod(conn, cfg, okres)
    kwota_vat = kwoty_vat[0]
    razem_tekst = (
        _KWOTA_NIEZNANA if kwota_vat is None else f"{formatuj_kwote(kwota_vat)} zł"
    )
    return WyliczeniaMiesiaca(
        okres=okres,
        pozycje=(_vat_wyliczenie(kwoty_vat),),
        zrodla_kpir=not _prowadzi_ksiegi(cfg),
            powod_braku_zrodel=_powod_braku_zrodel(cfg),
        nie_dotyczy=NIE_DOTYCZY_SPOLKI_CYWILNEJ,
        razem_tekst=razem_tekst,
        wersja_regul=rejestr_regul.wersja_regul(date.fromisoformat(f"{okres}-01")),
        policzono_ts="",
        razem=kwota_vat,
    )


def _pit_kwartalny_wyliczenie(cfg: Konfiguracja, conn: sqlite3.Connection, koniec: date) -> PozycjaWyliczenia:
    """Karta zaliczki PIT miesiąca 3 kwartału po zakończeniu: zaliczka za kwartał, narastająco do miesiąca zakończenia.
    Silnik za miesiąc 3 odmawia, więc dane i nazwę z formy profilu bierze się z `koniec`. Odmowa silnika to karta
    z myślnikiem i powodem."""
    miesiac_konca = koniec.strftime("%Y-%m")
    nazwa, _ = uslugi_podatki.nazwa_i_symbol_zaliczki_pit(cfg, conn, miesiac_konca, sp_cywilna=False)
    dane, powod = _dane_pit_lub_powod(cfg, conn, miesiac_konca)
    if dane is None:
        return PozycjaWyliczenia(
            nazwa=nazwa,
            kwota_tekst=_KWOTA_NIEZNANA,
            podstawa_tekst=_KWOTA_NIEZNANA,
            odliczenia_tekst=_KWOTA_NIEZNANA,
            zastrzezenie=powod,
        )
    kwota = uslugi_podatki.zaliczka_kwartalu_po_zakonczeniu(dane.wynik)
    podstawa = dane.wynik.dochod_narastajaco
    odliczenie = dane.odliczenie_skladki_zdrowotnej
    return PozycjaWyliczenia(
        nazwa=nazwa,
        kwota_tekst=f"{formatuj_kwote(kwota)} zł",
        podstawa_tekst=f"{formatuj_kwote(podstawa)} zł",
        odliczenia_tekst=f"{formatuj_kwote(odliczenie)} zł",
        zastrzezenie=dane.zastrzezenie_zaliczki,
        kwota=kwota,
        podstawa=podstawa,
        odliczenia=odliczenie,
    )


def _ryczalt_kwartalny_wyliczenie(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> PozycjaWyliczenia:
    """Karta zaliczki ryczałtu za kwartał (art. 21 ust. 1a) w miesiącu 3 kwartału po zakończeniu. Kwotę liczy
    `uslugi.ryczalt.zaliczka_kwartalna`, ta sama co Płatności. Odmowa to karta z myślnikiem i powodem."""
    nazwa = "Zaliczka ryczałtu za kwartał (PIT-28)"
    try:
        kwartalna = uslugi_ryczalt.zaliczka_kwartalna(
            cfg, conn, rok=int(okres[:4]), kwartal=int(okres[5:7]) // 3, kurs_euro=None
        )
    except (PodatkiError, NieprawidloweDaneError, KpirError) as blad:
        return PozycjaWyliczenia(
            nazwa=nazwa,
            kwota_tekst=_KWOTA_NIEZNANA,
            podstawa_tekst=_KWOTA_NIEZNANA,
            odliczenia_tekst=_KWOTA_NIEZNANA,
            zastrzezenie=str(blad),
        )
    return PozycjaWyliczenia(
        nazwa=nazwa,
        kwota_tekst=f"{formatuj_kwote(kwartalna.zaliczka)} zł",
        podstawa_tekst=kwartalna.podstawa,
        odliczenia_tekst="—",
        zastrzezenie="",
        kwota=kwartalna.zaliczka,
    )


def _koniec_przed_okresem_albo_brak(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> date | None:
    """`zakonczenie_przed_okresem` dla kroków 4 i 6. Rozjazd daty końca daje tu `None`: PIT i składka idą wtedy do
    `dane_zaliczki`, które odmawia z obiema datami w ich pozycjach, a VAT i pozostałe zobowiązania zostają."""
    try:
        return zakonczenie_przed_okresem(cfg, conn, okres)
    except KpirError:
        return None


def kwartal_ryczaltu_po_zakonczeniu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> date | None:
    """Miesiąc zakończenia, gdy `okres` jest miesiącem 3 kwartału po końcu na ryczałcie z wpłatami kwartalnymi."""
    if zakonczenie_przed_okresem(cfg, conn, okres) is None or not _forma_ryczalt_okresu(cfg, conn, okres):
        return None
    return kwartal_po_zakonczeniu(
        cfg, conn, okres, kwartalne=uslugi_ryczalt.wplaty_kwartalne(conn, miesiac=okres)
    )


def _pozycje_kwartalne_po_zakonczeniu(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[PozycjaWyliczenia, ...]:
    """Karta zaliczki za kwartał w miesiącu 3 kwartału po zakończeniu działalności: zaliczka PIT (skala, liniowy) albo
    zaliczka ryczałtu. Poza tym miesiącem nie ma karty, więc `()`. Ten sam zbiór kart czyta krok 4 i Wyliczenia."""
    koniec = zakonczenie_przed_okresem(cfg, conn, okres)
    if koniec is None:
        return ()
    if uslugi_podatki.pit_kwartal_po_zakonczeniu(cfg, conn, okres) is not None:
        return (_pit_kwartalny_wyliczenie(cfg, conn, koniec),)
    if kwartal_ryczaltu_po_zakonczeniu(cfg, conn, okres) is not None:
        return (_ryczalt_kwartalny_wyliczenie(cfg, conn, okres),)
    return ()


def _razem_wyliczenia(pozycje: tuple[PozycjaWyliczenia, ...]) -> Decimal | None:
    """Suma kart Wyliczenia. Karta z nieznaną kwotą czyni sumę nieznaną: suma z brakującym składnikiem nie jest sumą."""
    razem: Decimal | None = Decimal("0")
    for pozycja in pozycje:
        razem = None if razem is None or pozycja.kwota is None else razem + pozycja.kwota
    return razem


def _wyliczenia_miesiaca_po_zakonczeniu(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, koniec: date
) -> WyliczeniaMiesiaca:
    """Krok 4 JDG za miesiąc po zakończeniu działalności: VAT i zdanie „nie dotyczy” za PIT i składkę, jak u spółki
    cywilnej. Wyjątek to miesiąc 3 kwartału przy zaliczkach kwartalnych: ma kartę zaliczki za kwartał, a składki za ten
    miesiąc nie ma. Odmowa tej zaliczki zostaje w karcie z myślnikiem i powodem, nie wychodzi z ekranu."""
    kwartalne = _pozycje_kwartalne_po_zakonczeniu(cfg, conn, okres)
    pozycje = (*kwartalne, _vat_wyliczenie(_kwoty_vat_albo_powod(conn, cfg, okres)))
    razem = _razem_wyliczenia(pozycje)
    nie_dotyczy = (
        (tekst_skladki_po_zakonczeniu(koniec, okres),) if kwartalne else (tekst_po_zakonczeniu(koniec, okres),)
    )
    return WyliczeniaMiesiaca(
        okres=okres,
        pozycje=pozycje,
        nie_dotyczy=nie_dotyczy,
        razem_tekst=_KWOTA_NIEZNANA if razem is None else f"{formatuj_kwote(razem)} zł",
        wersja_regul=rejestr_regul.wersja_regul(date.fromisoformat(f"{okres}-01")),
        policzono_ts="",
        zrodla_kpir=not _prowadzi_ksiegi(cfg),
            powod_braku_zrodel=_powod_braku_zrodel(cfg),
        razem=razem,
    )


def _stan_kroku_wyliczen_po_zakonczeniu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> tuple[Status, str]:
    """Krok 4 za miesiąc po zakończeniu: VAT, a w miesiącu 3 kwartału także zaliczka za kwartał. Odmowa tej
    zaliczki blokuje krok z powodem, tak jak karta w `_wyliczenia_miesiaca_po_zakonczeniu`."""
    for karta in _pozycje_kwartalne_po_zakonczeniu(cfg, conn, okres):
        if karta.kwota is None:
            return "Zablokowane", karta.zastrzezenie
    return _stan_kroku_wyliczen_vat(cfg, conn, okres)


def wyliczenia_miesiaca(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> WyliczeniaMiesiaca:
    """Karta Wyliczeń w jednym odczycie. Co składa i jak: przy `_wyliczenia_miesiaca_z_bazy`."""
    with odczyt.jeden_odczyt(conn):
        return _wyliczenia_miesiaca_z_bazy(cfg, conn, okres)


def _wyliczenia_miesiaca_z_bazy(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> WyliczeniaMiesiaca:
    """Składa PIT-36L, składkę zdrowotną i VAT w jeden model widoku
    (ekran Wyliczenia).

    PIT-36L i składka idą wprost z `uslugi.podatki.dane_zaliczki`; odmowa tej
    funkcji (`_dane_pit_lub_powod`) to myślnik w obu kartach z powodem w
    `zastrzezenie`, a suma jest nieznana. Funkcja niczego nie liczy od nowa, tylko
    formatuje pola `WynikMiesiaca`/`DaneZaliczki` na napisy kwot, tym samym
    wzorcem co `uslugi/podatki.py` (`f"{formatuj_kwote(x)} zł"`).
    Zastrzeżenia (`zastrzezenie_zaliczki`/`zastrzezenie_skladka_
    zdrowotna`) MUSZĄ być pokazane wprost, bo mówią, że kwoty są
    należne, nie zapłacone.

    Składka nie ma pola „odliczenia” w domenie (nic nie zmniejsza samej
    składki zdrowotnej) — `odliczenia_tekst="—"`, nie `"0,00 zł"`: zero
    tutaj byłoby zmyśloną liczbą, nie prawdziwą wartością z domeny.

    VAT: trzy pola czytają `jpk.dane.zbierz(conn, okres)` —
    `kwota_tekst` to `p_51_do_zaplaty` (ta sama wielkość co pole P_51
    prawdziwej deklaracji — NIE `podatek_nalezny`; ekran sumuje
    wszystkie trzy karty do „Razem do zapłaty”, więc karta VAT musi nieść
    dokładnie tę samą wielkość, którą Płatności każą przelać), `podstawa_
    tekst` to `p_37_suma_podstaw` (podstawa opodatkowania), a slot
    `odliczenia_tekst` niesie tu `p_38_podatek_nalezny` („Podatek
    należny” na karcie — VAT nie ma pola „odliczenia”, ten wiersz
    współdzieli kształt `PozycjaWyliczenia` z PIT/składką, nie jego
    znaczenie). `zastrzezenie` VAT-u: `DaneZaliczki` ma
    gotowe zastrzeżenia dla PIT-u i składki. Dla VAT-u zastrzeżenie niesie
    dziś zdanie z metody podatnika (`_kwoty_vat_wg_metody`): „bez wpłaty”
    w miesiącach 1-2 kwartału, „kwota za CAŁY KWARTAŁ” w miesiącu 3 albo
    „brak profilu — co uzupełnić”; przy metodyce miesięcznej zostaje
    puste.

    Kwoty VAT liczy `_kwoty_vat_wg_metody` (metoda podatnika z profilu:
    miesięczna P_51 miesiąca; kwartalna P_51 deklaracji KWARTALNEJ za
    miesiąc 3 kwartału, miesiące 1-2 kwartału kwota zero z zastrzeżeniem
    „bez wpłaty”; brak profilu obejmującego okres — kwota „—” z powodem,
    co uzupełnić). `zastrzezenie` karty VAT niesie teraz dokładnie to
    zdanie — dla podatnika miesięcznego zostaje puste.

    `wersja_regul` liczony na pierwszy dzień `okres` (wzorem
    `kpir.zamkniecie.zamknij_miesiac`, które tak samo woa `wersja_regul
    (pierwszy_dzien)` przy PRAWDZIWYM zamknięciu) — żeby wyliczenie na
    żądanie pokazywało tę samą regułę, którą dostałoby zamknięcie tego
    miesiąca, gdyby zaszło dziś.

    ## Gałąź spółki

    `uslugi.podatki.dane_zaliczki` odmawia spółce od (brama
    `uslugi.kpir.wymagaj_kpir`) i to jest poprawne: PIT-36L i składka
    zdrowotna przedsiębiorcy nie są zobowiązaniami osoby prawnej. Ta
    funkcja nie liczy ich spółce: karta „Składka zdrowotna — 432,54 zł"
    pokazałaby minimalną składkę z art. 81 ustawy o świadczeniach opieki
    zdrowotnej jako zobowiązanie podmiotu, który jej nie ma w żadnej kwocie
    (reguła twarda 5: policzenie do końca NIE TEGO podatku).

    Spółka dostaje więc dwie karty (zaliczka CIT i VAT) oraz zdania
    `nie_dotyczy` w miejsce dwóch kart, których nie ma."""
    if uslugi_spolka.jest_spolka_cywilna(cfg):
        return _wyliczenia_miesiaca_spolki_cywilnej(cfg, conn, okres)
    if _prowadzi_ksiegi(cfg):
        return _wyliczenia_miesiaca_ksiegi(cfg, conn, okres)
    koniec_dzialalnosci = _koniec_przed_okresem_albo_brak(cfg, conn, okres)
    if koniec_dzialalnosci is not None:
        return _wyliczenia_miesiaca_po_zakonczeniu(cfg, conn, okres, koniec_dzialalnosci)
    if _forma_ryczalt_okresu(cfg, conn, okres):
        return _wyliczenia_miesiaca_ryczaltu(cfg, conn, okres)
    dane, powod_pit = _dane_pit_lub_powod(cfg, conn, okres)
    nazwa_pit, _ = uslugi_podatki.nazwa_i_symbol_zaliczki_pit(cfg, conn, okres, sp_cywilna=False)
    kwoty_vat = _kwoty_vat_albo_powod(conn, cfg, okres)

    if dane is None:
        # Odmowa `dane_zaliczki` zostaje w obu kartach jako myślnik z powodem: karta bez
        # kwoty nie może wyglądać jak karta z zerem ani zniknąć z listy.
        pit = PozycjaWyliczenia(
            nazwa=nazwa_pit,
            kwota_tekst=_KWOTA_NIEZNANA,
            podstawa_tekst=_KWOTA_NIEZNANA,
            odliczenia_tekst=_KWOTA_NIEZNANA,
            zastrzezenie=powod_pit,
        )
        skladka = PozycjaWyliczenia(
            nazwa="Składka zdrowotna",
            kwota_tekst=_KWOTA_NIEZNANA,
            podstawa_tekst=_KWOTA_NIEZNANA,
            odliczenia_tekst="—",
            zastrzezenie=powod_pit,
        )
    else:
        wynik = dane.wynik
        pit = PozycjaWyliczenia(
            nazwa=nazwa_pit,
            kwota_tekst=f"{formatuj_kwote(wynik.zaliczka_biezaca)} zł",
            podstawa_tekst=f"{formatuj_kwote(wynik.dochod_narastajaco)} zł",
            odliczenia_tekst=f"{formatuj_kwote(dane.odliczenie_skladki_zdrowotnej)} zł",
            zastrzezenie=dane.zastrzezenie_zaliczki,
            kwota=wynik.zaliczka_biezaca,
            podstawa=wynik.dochod_narastajaco,
            odliczenia=dane.odliczenie_skladki_zdrowotnej,
        )
        skladka = PozycjaWyliczenia(
            nazwa="Składka zdrowotna",
            kwota_tekst=f"{formatuj_kwote(wynik.skladka_zdrowotna)} zł",
            podstawa_tekst=f"{formatuj_kwote(wynik.dochod_podstawy_skladki)} zł",
            odliczenia_tekst="—",
            zastrzezenie=dane.zastrzezenie_skladka_zdrowotna,
            kwota=wynik.skladka_zdrowotna,
            podstawa=wynik.dochod_podstawy_skladki,
        )
    vat = _vat_wyliczenie(kwoty_vat)

    # Suma z nieznanym składnikiem (PIT, składka albo VAT) nie jest sumą: myślnik.
    razem: Decimal | None = None
    kwota_vat = kwoty_vat[0]
    if dane is not None and kwota_vat is not None:
        razem = dane.wynik.zaliczka_biezaca + dane.wynik.skladka_zdrowotna + kwota_vat
    razem_tekst = _KWOTA_NIEZNANA if razem is None else f"{formatuj_kwote(razem)} zł"
    wersja = rejestr_regul.wersja_regul(date.fromisoformat(f"{okres}-01"))

    return WyliczeniaMiesiaca(
        okres=okres,
        pozycje=(pit, skladka, vat),
        zrodla_kpir=not _prowadzi_ksiegi(cfg),
            powod_braku_zrodel=_powod_braku_zrodel(cfg),
        nie_dotyczy=(),
        razem_tekst=razem_tekst,
        wersja_regul=wersja,
        policzono_ts="",
        razem=razem,
    )


def _wyliczenia_miesiaca_ryczaltu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> WyliczeniaMiesiaca:
    """Karta Wyliczeń ryczałtowca: zaliczka PIT-28, składka zdrowotna i VAT. Kwoty te same co w Płatnościach
    (`_zaliczka_ryczaltu_kroku6`, `_skladka_zdrowotna_jdg`), więc ekrany się nie rozjadą. W miesiącu bez zaliczki
    kwartalnej karta zaliczki nie występuje, a zdanie o niej idzie do `nie_dotyczy`. Odmowa składnika to karta z
    myślnikiem i powodem, a suma jest nieznana."""
    zaliczka = _zaliczka_ryczaltu_kroku6(cfg, conn, okres, termin="", odbiorca="", rachunek="")
    skladka, powod_skladki = _skladka_zdrowotna_jdg(cfg, conn, okres, _dzis(), None, "")
    kwoty_vat = _kwoty_vat_albo_powod(conn, cfg, okres)

    pozycje: list[PozycjaWyliczenia] = []
    razem: Decimal | None = Decimal("0")
    if zaliczka is not None:
        nazwa_zaliczki = "Zaliczka ryczałtu za kwartał (PIT-28)" if zaliczka.kwartalna else "Zaliczka ryczałtu (PIT-28)"
        if zaliczka.kwota is None:
            pozycje.append(
                PozycjaWyliczenia(
                    nazwa=nazwa_zaliczki,
                    kwota_tekst=_KWOTA_NIEZNANA,
                    podstawa_tekst="—",
                    odliczenia_tekst="—",
                    zastrzezenie=zaliczka.powod_braku_kwoty,
                )
            )
            razem = None
        else:
            pozycje.append(
                PozycjaWyliczenia(
                    nazwa=nazwa_zaliczki,
                    kwota_tekst=zaliczka.kwota_tekst,
                    podstawa_tekst="—",
                    odliczenia_tekst="—",
                    zastrzezenie="",
                    kwota=zaliczka.kwota,
                )
            )
            if razem is not None:
                razem = razem + zaliczka.kwota

    if skladka is None:
        pozycje.append(
            PozycjaWyliczenia(
                nazwa="Składka zdrowotna",
                kwota_tekst=_KWOTA_NIEZNANA,
                podstawa_tekst="—",
                odliczenia_tekst="—",
                zastrzezenie=powod_skladki,
            )
        )
        razem = None
    else:
        pozycje.append(
            PozycjaWyliczenia(
                nazwa="Składka zdrowotna",
                kwota_tekst=f"{formatuj_kwote(skladka)} zł",
                podstawa_tekst="—",
                odliczenia_tekst="—",
                zastrzezenie="",
                kwota=skladka,
            )
        )
        if razem is not None:
            razem = razem + skladka

    pozycje.append(_vat_wyliczenie(kwoty_vat))
    kwota_vat = kwoty_vat[0]
    if kwota_vat is None:
        razem = None
    elif razem is not None:
        razem = razem + kwota_vat

    razem_tekst = _KWOTA_NIEZNANA if razem is None else f"{formatuj_kwote(razem)} zł"
    return WyliczeniaMiesiaca(
        okres=okres,
        pozycje=tuple(pozycje),
        zrodla_kpir=False,
        powod_braku_zrodel=POWOD_BRAKU_ZRODEL_RYCZALTU,
        nie_dotyczy=_informacja_ryczaltu_kwartalnej(cfg, conn, okres),
        razem_tekst=razem_tekst,
        wersja_regul=rejestr_regul.wersja_regul(date.fromisoformat(f"{okres}-01")),
        policzono_ts="",
        razem=razem,
    )


@dataclass(frozen=True)
class EtapWysylki:
    nazwa: str
    status: Literal["oczekuje", "w_toku", "zakonczony", "blad"]
    opis: str


@dataclass(frozen=True)
class PozycjaWysylki:
    nazwa: str
    podpis: str
    etapy: tuple[EtapWysylki, ...]
    mozna_wyslac: bool
    powod_odmowy: str
    #: SHA-256 pliku JPK na dysku w chwili liczenia widoku. Wysyłka wiąże się z tym skrótem, a nie z plikiem,
    #: który powstanie później; `None` dla pozycji bez pliku (KSeF, brak wygenerowanego JPK).
    skrot: str | None = None


@dataclass(frozen=True)
class WysylkiMiesiaca:
    """Model widoku ekranu „Rozliczenie miesiąca > Wysyłki” (krok 5).
    `pozycje` ma DWA wiersze — JPK (V7M albo V7K wg metody z profilu) i
    KSeF. „PIT-36L / zaliczka” i
    „ZUS DRA” nie są wysyłkami z tego ekranu (program nie wysyła ich
    sam z procesu miesiąca), a KSeF jest realną wysyłką faktur."""

    okres: str
    pozycje: tuple[PozycjaWysylki, ...]
    zablokowane: bool
    powod_blokady: str
    cele_nawigacji: tuple[str, ...]


def _skrot_do_wysylki(conn: sqlite3.Connection, okres: str, rodzaj: str) -> tuple[str | None, str]:
    """SHA-256 pliku za okres. Gdy plik nie daje się wczytać, zwraca powód zamiast skrótu: pozycja wtedy nie wysyła."""
    try:
        return uslugi_jpk.skrot_wygenerowanego(conn, okres, rodzaj=rodzaj), ""
    except VatJpkError as blad:
        return None, str(blad)


def _otwarta_proba(
    conn: sqlite3.Connection,
    okres: str,
    tabela_proby: uslugi_jpk.TabelaProby,
    srodowisko_domyslne: str,
) -> sqlite3.Row | None:
    """Nierozstrzygnięta próba wysyłki za `okres` na bramkę `prod` albo na bramkę domyślną z konfiguracji
    (`[jpk] srodowisko_domyslne`). Próba `prod` blokuje zawsze, bo jej wynik w urzędzie jest nieznany. Próba na bramce
    innej niż `prod` blokuje tylko wtedy, gdy ta bramka jest domyślna, bo wysyłka poszłaby właśnie tam
    (`uslugi.jpk.wyslij_v7m_i_zapisz` sprawdza próbę per środowisko). Nie zmienia to „złożono w urzędzie” ani blokady
    zamknięcia miesiąca, bo te liczą wyłącznie `prod`."""
    for srodowisko in dict.fromkeys(("prod", srodowisko_domyslne)):
        proba = uslugi_jpk.nierozstrzygnieta_proba(conn, okres, srodowisko, tabela=tabela_proby)
        if proba is not None:
            return proba
    return None


def _korekta_czeka(conn: sqlite3.Connection, okres: str, *, kwartalna: bool) -> bool:
    """Czy za `okres` jest wygenerowana korekta JPK, która jeszcze nie poszła do urzędu.

    Czeka, gdy ostatnia wysyłka prod za okres nie jest odrzucona, XML powstał po jej wysłaniu i nosi sufiks
    `_korekta`. Ręczne złożenie tego samego rodzaju, nieodrzucone i zrobione w dniu wygenerowania korekty albo
    później, oznacza, że korekta jest już złożona poza programem, więc nie czeka. Tabele i rodzaj wg metody podatnika."""
    tabela_deklaracji = "jpk_v7k_deklaracja" if kwartalna else "jpk_v7m_deklaracja"
    tabela_wysylki = "jpk_v7k_wysylka" if kwartalna else "jpk_v7m_wysylka"
    warunek = zlozenia_model.WARUNEK_JPK_V7K if kwartalna else zlozenia_model.WARUNEK_JPK
    # Odrzucona próba nie jest wysyłką przyjętą: porównujemy z ostatnią nieodrzuconą.
    wysylka = conn.execute(
        f"SELECT status, wyslano_ts FROM {tabela_wysylki} WHERE okres = ? AND srodowisko = 'prod' "
        "AND status <> 'odrzucone' ORDER BY id DESC LIMIT 1",
        (okres,),
    ).fetchone()
    if wysylka is None or not wysylka[1]:
        return False
    deklaracja = conn.execute(
        f"SELECT sciezka_xml, wygenerowano_ts FROM {tabela_deklaracji} WHERE okres = ?", (okres,)
    ).fetchone()
    if deklaracja is None or not deklaracja[0] or not deklaracja[1]:
        return False
    if deklaracja[1] <= wysylka[1]:
        return False
    if not uslugi_jpk.sufiks_korekty(Path(deklaracja[0])):
        return False
    zlozone_recznie = conn.execute(
        f"SELECT 1 FROM v_zlozenie WHERE ({warunek}) AND okres = ? AND zrodlo = 'recznie' "
        "AND status <> 'odrzucone' AND date(zlozono) >= date(?, 'localtime') LIMIT 1",
        (okres, deklaracja[1]),
    ).fetchone()
    return zlozone_recznie is None


def _pozycja_jpk_vat(
    conn: sqlite3.Connection, okres: str, *, kwartalna: bool, srodowisko_domyslne: str
) -> PozycjaWysylki:
    """Cztery etapy JPK (V7M albo V7K wg `kwartalna`) z tabeli
    `jpk_v7m_deklaracja` / `jpk_v7k_deklaracja` (czy wygenerowany XML) +
    `proba_wysylki_jpk` / `proba_wysylki_jpk_v7k` (czy jest
    nierozstrzygnięta próba) + `jpk_v7m_wysylka` / `jpk_v7k_wysylka`
    (ostatni potwierdzony wynik). Nazwy tabel idzie wyłącznie z tego
    argumentu-wartości logicznej, nigdy z danych.

    To jest własne odwzorowanie czterech nazwanych etapów na kolumny
    schematu: schemat nie ma gotowej tabeli stan→etap, więc etap wynika
    z tych trzech tabel.

    Podpis dla kwartalnej zależy od miesiąca pliku (art. 99 ust. 2
    ustawy o VAT): „Deklaracja kwartalna” tylko za miesiąc 3 kwartału —
    pliki za miesiące 1 i 2 mają samą ewidencję, więc podpis
    „deklaracja” byłby fałszywy."""
    conn.row_factory = sqlite3.Row
    rodzaj = "JPK_V7K" if kwartalna else "JPK_V7M"
    tabela_deklaracji = "jpk_v7k_deklaracja" if kwartalna else "jpk_v7m_deklaracja"
    tabela_wysylki = "jpk_v7k_wysylka" if kwartalna else "jpk_v7m_wysylka"
    tabela_proby: uslugi_jpk.TabelaProby = (
        "proba_wysylki_jpk_v7k" if kwartalna else "proba_wysylki_jpk"
    )
    deklaracja = conn.execute(
        f"SELECT sciezka_xml, wygenerowano_ts FROM {tabela_deklaracji} WHERE okres = ?", (okres,)
    ).fetchone()
    wygenerowany = deklaracja is not None and deklaracja["sciezka_xml"]
    skrot, blad_skrotu = _skrot_do_wysylki(conn, okres, rodzaj) if wygenerowany else (None, "")

    wiersz = conn.execute(
        f"SELECT status, sciezka_upo, komunikat_bledu, wyslano_ts "
        f"FROM {tabela_wysylki} WHERE okres = ? AND srodowisko = 'prod' "
        "ORDER BY id DESC LIMIT 1",
        (okres,),
    ).fetchone()

    etap_walidacji = EtapWysylki(
        "Walidacja",
        "zakonczony" if wygenerowany else "oczekuje",
        "" if wygenerowany else f"{rodzaj} nie został jeszcze wygenerowany dla tego okresu.",
    )

    proba = _otwarta_proba(conn, okres, tabela_proby, srodowisko_domyslne)
    korekta = _korekta_czeka(conn, okres, kwartalna=kwartalna)
    if wiersz is not None and wiersz["status"] != "odrzucone" and not korekta:
        ma_upo = bool(wiersz["sciezka_upo"])
        etapy: tuple[EtapWysylki, ...] = (
            etap_walidacji,
            EtapWysylki("Zatwierdzenie", "zakonczony", ""),
            EtapWysylki("Wysyłanie", "zakonczony", f"Wysłano {wiersz['wyslano_ts']}."),
            EtapWysylki(
                "UPO / poświadczenie",
                "zakonczony" if ma_upo else "w_toku",
                wiersz["sciezka_upo"] or "Oczekiwanie na UPO z bramki.",
            ),
        )
        mozna_wyslac = False
        powod_odmowy = f"Deklaracja za {okres} została już wysłana."
    elif proba is not None:
        # Otwarta próba jest sprawdzana PRZED odrzuceniem: wisząca wysyłka po odrzuceniu nie może
        # wyglądać jak zwykłe „popraw i wygeneruj”, bo wynik na bramce nie jest znany.
        etapy = (
            etap_walidacji,
            EtapWysylki("Zatwierdzenie", "zakonczony", f"Wysyłka rozpoczęta {proba['rozpoczeto_ts']}."),
            EtapWysylki("Wysyłanie", "w_toku", "Wynik nierozstrzygnięty — bramka nie potwierdziła odpowiedzi."),
            EtapWysylki("UPO / poświadczenie", "oczekuje", ""),
        )
        mozna_wyslac = False
        powod_odmowy = (
            f"Nierozstrzygnięta poprzednia próba wysyłki na bramkę '{proba['srodowisko']}' "
            f"({tabela_proby} id={proba['id']}, {proba['rozpoczeto_ts']}) — nie wolno "
            f"wysłać ponownie. Sprawdź w e-Urzędzie Skarbowym, czy plik za {okres} "
            "jest zarejestrowana; dopóki ten wiersz nie ma `zakonczono_ts`, program nie "
            "wyśle deklaracji drugi raz."
        )
    elif korekta and (wiersz is None or wiersz["status"] != "odrzucone"):
        # Przyjęta wysyłka za okres nie zamyka już sprawy: nowszy XML korekty czeka na własną wysyłkę.
        # Gdy ostatni wiersz jest odrzucony, o wysyłce decyduje gałąź odrzucenia niżej.
        etapy = (
            etap_walidacji,
            EtapWysylki("Zatwierdzenie", "oczekuje", ""),
            EtapWysylki("Wysyłanie", "oczekuje", f"Korekta {rodzaj} wygenerowana, niewysłana."),
            EtapWysylki("UPO / poświadczenie", "oczekuje", ""),
        )
        mozna_wyslac = True
        powod_odmowy = ""
    elif wiersz is not None and wygenerowany and deklaracja["wygenerowano_ts"] > wiersz["wyslano_ts"]:
        # Odrzucenie zostaje w rejestrze, ale XML wygenerowany PO nim można wysłać ponownie: serwis blokuje
        # tylko otwartą próbę (`uslugi.jpk.wyslij_v7m_i_zapisz`), a nie odrzuconą wysyłkę.
        etapy = (
            etap_walidacji,
            EtapWysylki("Zatwierdzenie", "oczekuje", ""),
            EtapWysylki(
                "Wysłanie",
                "oczekuje",
                f"Poprzednia wysyłka odrzucona: {wiersz['komunikat_bledu'] or 'bramka odrzuciła deklarację'}. "
                "Plik wygenerowano ponownie.",
            ),
            EtapWysylki("UPO / poświadczenie", "oczekuje", ""),
        )
        mozna_wyslac = True
        powod_odmowy = ""
    elif wiersz is not None:
        etapy = (
            etap_walidacji,
            EtapWysylki("Zatwierdzenie", "zakonczony", ""),
            EtapWysylki(
                "Wysłanie", "blad", wiersz["komunikat_bledu"] or "Bramka odrzuciła deklarację."
            ),
            EtapWysylki("UPO / poświadczenie", "blad", "Brak UPO — deklaracja odrzucona."),
        )
        mozna_wyslac = False
        powod_odmowy = "Poprzednia wysyłka odrzucona — popraw dane i wygeneruj JPK ponownie."
    else:
        etapy = (
            etap_walidacji,
            EtapWysylki("Zatwierdzenie", "oczekuje", ""),
            EtapWysylki("Wysłanie", "oczekuje", ""),
            EtapWysylki("UPO / poświadczenie", "oczekuje", ""),
        )
        mozna_wyslac = bool(wygenerowany)
        powod_odmowy = "" if wygenerowany else f"Najpierw wygeneruj {rodzaj} (ekran VAT i JPK)."

    if kwartalna:
        # „Deklaracja kwartalna” TYLKO za miesiąc 3 kwartału; pliki za
        # miesiące 1 i 2 mają samą ewidencję (art. 99 ust. 2 ustawy o VAT).
        podpis = (
            "Deklaracja kwartalna"
            if int(okres[5:7]) % 3 == 0
            else "Ewidencja miesiąca kwartału (plik bez deklaracji)"
        )
    else:
        podpis = "Deklaracja podatkowa"
    if mozna_wyslac and skrot is None:
        # Wysyłka porównuje plik ze skrótem z tej pozycji. Bez skrótu nie ma czego potwierdzić.
        mozna_wyslac = False
        powod_odmowy = blad_skrotu or f"Nie da się odczytać pliku {rodzaj} za {okres}. Wygeneruj go ponownie."
    return PozycjaWysylki(
        nazwa=rodzaj,
        podpis=podpis,
        etapy=etapy,
        mozna_wyslac=mozna_wyslac,
        powod_odmowy=powod_odmowy,
        skrot=skrot,
    )


def _pozycja_jpk(
    conn: sqlite3.Connection, cfg: Konfiguracja, okres: str
) -> PozycjaWysylki:
    """Wiersz JPK kroku 5 wg metody podatnika z profilu: kwartalna czyta
    tabele V7K z podpisem zależnym od miesiąca pliku, miesięczna tabele
    V7M, a metody nieustalonej (`None` tri-stanu) nie wolno prezentować
    jako żadnej z nich — wiersz jest odmowny z komunikatem, co uzupełnić
    (reguła twarda 5: nie zgadujemy, że miesięczna)."""
    dotyczy = podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, cfg.data_rozpoczecia)
    metoda = podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia)
    if dotyczy is False:
        utrata = _vat_utracony_w_miesiacu(cfg, conn, okres)
        return PozycjaWysylki(
            nazwa="JPK",
            podpis="VAT należny: utrata zwolnienia" if utrata else "VAT nie dotyczy",
            etapy=(
                EtapWysylki("Walidacja", "oczekuje", ""),
                EtapWysylki("Zatwierdzenie", "oczekuje", ""),
                EtapWysylki("Wysłanie", "oczekuje", ""),
                EtapWysylki("UPO / poświadczenie", "oczekuje", ""),
            ),
            mozna_wyslac=False,
            powod_odmowy=tekst_vat_utrata(cfg) if utrata else uslugi_ksiegi_dokumenty.tekst_vat_nie_dotyczy(cfg),
        )
    if metoda is None:
        return PozycjaWysylki(
            nazwa="JPK",
            podpis="Metoda rozliczenia VAT nieznana",
            etapy=(
                EtapWysylki("Walidacja", "oczekuje", ""),
                EtapWysylki("Zatwierdzenie", "oczekuje", ""),
                EtapWysylki("Wysłanie", "oczekuje", ""),
                EtapWysylki("UPO / poświadczenie", "oczekuje", ""),
            ),
            mozna_wyslac=False,
            powod_odmowy=(
                _brak_metody_za_okres(cfg, conn, okres)
            ),
        )
    return _pozycja_jpk_vat(
        conn, okres, kwartalna=metoda, srodowisko_domyslne=uslugi_jpk.srodowisko_wysylki_jpk(cfg)
    )


def _pozycja_ksef(conn: sqlite3.Connection, okres: str) -> PozycjaWysylki:
    """`uslugi.ksef
    .otwarte_proby` przyjmuje teraz `okres` — ten wiersz pokazuje więc
    próby TEGO miesiąca, nie stan ogólny programu. Filtr idzie po dacie
    WYSTAWIENIA faktury, nie po dacie próby (spóźniona dosyłka
    uruchomiona dziś ma dzisiejszy `rozpoczeto_ts`, ale dotyczy zeszłego
    miesiąca) — ta sama reguła co `_nalezy_do_okresu` w tym pliku,
    świadomie powtórzona w `ksef.proba._faktura_nalezy_do_okresu`, bo
    `ksef` i `rozliczenie` nie mają relacji importu. Faktura bez daty
    wystawienia należy do KAŻDEGO okresu — brak daty to brak wiedzy, nie
    brak przynależności."""
    otwarte = uslugi_ksef.otwarte_proby(conn, okres=okres)
    if otwarte:
        etapy = (
            EtapWysylki("Walidacja", "zakonczony", ""),
            EtapWysylki("Zatwierdzenie", "zakonczony", ""),
            EtapWysylki(
                "Wysłanie", "w_toku", f"{len(otwarte)} nierozstrzygniętych prób wysyłki do KSeF."
            ),
            EtapWysylki("UPO / poświadczenie", "oczekuje", ""),
        )
        mozna_wyslac = False
        powod_odmowy = "Rozstrzygnij otwarte próby wysyłki do KSeF (`ksef rozstrzygnij`) najpierw."
    else:
        # Etapy liczą się ze stanu faktur sprzedaży okresu, nie z samego braku prób: brak prób przy
        # fakturach niewysłanych albo odrzuconych nie znaczy, że KSeF je przyjął.
        statusy = [
            r[0]
            for r in conn.execute(
                "SELECT status FROM faktura_sprzedazy "
                "WHERE data_wystawienia IS NULL OR substr(data_wystawienia, 1, 7) = ?",
                (okres,),
            ).fetchall()
        ]
        niewyslane = sum(1 for s in statusy if s in ("robocza", "offline"))
        odrzucone = sum(1 for s in statusy if s == "odrzucona")
        bez_upo = sum(1 for s in statusy if s == "wyslana")
        if not statusy:
            brak = "Nie dotyczy: w tym okresie nie ma faktur sprzedaży."
            etapy = (
                EtapWysylki("Walidacja", "oczekuje", brak),
                EtapWysylki("Zatwierdzenie", "oczekuje", brak),
                EtapWysylki("Wysłanie", "oczekuje", brak),
                EtapWysylki("UPO / poświadczenie", "oczekuje", brak),
            )
            mozna_wyslac = False
            powod_odmowy = "W tym okresie nie ma faktur sprzedaży, więc nie ma czego wysyłać do KSeF."
        else:
            uwagi = []
            if niewyslane:
                uwagi.append(f"{niewyslane} niewysłanych")
            if odrzucone:
                uwagi.append(f"{odrzucone} odrzuconych przez KSeF")
            if bez_upo:
                uwagi.append(f"{bez_upo} bez UPO")
            opis = ", ".join(uwagi) + "." if uwagi else f"Wszystkie {len(statusy)} faktur przyjęte przez KSeF."
            etapy = (
                EtapWysylki("Walidacja", "oczekuje" if niewyslane else "zakonczony", opis if niewyslane else ""),
                EtapWysylki("Zatwierdzenie", "oczekuje" if niewyslane else "zakonczony", ""),
                EtapWysylki(
                    "Wysłanie",
                    "blad" if odrzucone else "oczekuje" if niewyslane else "w_toku" if bez_upo else "zakonczony",
                    opis,
                ),
                EtapWysylki(
                    "UPO / poświadczenie",
                    "blad" if odrzucone else "oczekuje" if niewyslane or bez_upo else "zakonczony",
                    opis,
                ),
            )
            mozna_wyslac = True
            powod_odmowy = ""

    return PozycjaWysylki(
        nazwa="KSeF",
        podpis="Faktury sprzedaży wysłane do KSeF",
        etapy=etapy,
        mozna_wyslac=mozna_wyslac,
        powod_odmowy=powod_odmowy,
    )


def wysylki_miesiaca(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> WysylkiMiesiaca:
    """Składa dwie realne ścieżki wysyłki (JPK wg metody z profilu —
    V7M albo V7K, i KSeF) w jeden model widoku (ekran Wysyłki, krok 5).

    `zablokowane`/`powod_blokady`/`cele_nawigacji` NIE liczą blokad od
    nowa — czytają gotową `bramka_miesiaca(cfg, conn, okres)`: `krok5`
    już ma `status`/`powod_blokady` policzone z problemów kroków 1–3,
    a `cele_nawigacji` jest zbiorem `Problem
    .cel_nawigacji` z `bramka.problemy` (PŁASKA lista, z której ekran
    buduje odsyłacze „Przejdź do: Bank / Kontrola”) — druga niezależna funkcja
    licząca te same blokady rozjechałaby się z bramką
    `waliduj_gotowosc_wysylki` dokładnie tak samo, jak rozjechałby się
    `blokady_zamkniecia_miesiaca`, gdyby liczył sam."""
    bramka = bramka_miesiaca(cfg, conn, okres)
    krok5 = bramka.krok5

    return WysylkiMiesiaca(
        okres=okres,
        pozycje=(_pozycja_jpk(conn, cfg, okres), _pozycja_ksef(conn, okres)),
        zablokowane=krok5.status == "Zablokowane",
        powod_blokady=krok5.powod_blokady,
        cele_nawigacji=tuple(sorted({p.cel_nawigacji for p in bramka.problemy if p.blokuje_wysylke})),
    )


@dataclass(frozen=True)
class ZobowiazanieDoZaplaty:
    rodzaj: str
    nazwa: str
    kwota_tekst: str
    termin: str
    odbiorca: str
    rachunek: str
    tytul_przelewu: str
    zaplacono_tekst: str
    status: Literal["nieoplacone", "czesciowo", "oplacone"]
    #: Kwoty jako `Decimal` (`kwota=None`, gdy zobowiązania nie umiemy policzyć):
    #: ekran WWW formatuje je sam, a `*_tekst` zostają dla okna i CLI.
    kwota: Decimal | None = None
    zaplacono: Decimal | None = None
    #: Kwota należna za sam miesiąc, bez odjęcia wpłat, tam gdzie `kwota` może nieść też zaległość z wcześniejszych
    #: miesięcy (zaliczka CIT, liczona narastająco). `None` znaczy, że `kwota` już jest należna za sam miesiąc.
    kwota_za_miesiac: Decimal | None = None
    #: Dlaczego kwoty nie ma (`""`, gdy kwota jest znana). Ten sam powód, który stoi w
    #: `nazwa` pozycji, bez prefiksu nazwy, żeby komunikat kodu QR mógł go zacytować
    #: bez powtórzenia nazwy zobowiązania.
    powod_braku_kwoty: str = ""
    #: Dopisek do nieopłaconej pozycji (np. nadpłata PIT-4 z wpłaty sprzed poprawki), `""`, gdy go nie ma.
    uwaga: str = ""
    #: Zaliczka PIT albo CIT przy sposobie kwartalnym, VAT kwartalnika: płatne tylko po końcu kwartału. Prognoza
    #: szacuje je z ostatniego zamkniętego końca kwartału, a w pozostałych miesiącach nie ma wpłaty.
    kwartalna: bool = False

    @property
    def pozostalo(self) -> Decimal | None:
        """Reszta do zapłaty po wpłatach: to, co kolumna „Kwota do zapłaty” i kod QR mają przelać.
        `None`, gdy kwoty nie znamy. Ten sam wynik dla okna, strony i kodu QR, bo liczy go tu."""
        if self.kwota is None:
            return None
        if self.zaplacono is None:
            return None
        return max(self.kwota - self.zaplacono, Decimal("0"))


@dataclass(frozen=True)
class PlatnosciMiesiaca:
    """Model widoku ekranu „Rozliczenie miesiąca > Płatności” (krok 6).

    `razem_tekst`/`pozostalo_tekst` są prawdziwymi sumami pozycji
    (`_kwoty_vat_wg_metody` daje VAT-owi realną kwotę wg metody podatnika,
    a suma bez niego czytałaby się jak pełne „razem”, którym by nie była).

    Podatnik KWARTALNY: miesiące 1-2 kwartału pozycji VAT nie mają
    (`_zobowiazanie_vat` zwraca `None`, art. 103 ust. 2 ustawy o VAT),
    kwartał rozlicza pozycja miesiąca 3; kwota VAT „nieznana” (brak
    profilu obejmującego okres) unieważnia `razem` i `pozostalo` — myślnik
    zamiast liczby ze zgadniętym składnikiem. `zarejestrowano` sumuje
    wszystkie wpłaty niezależnie od metody — migracja 0029 otworzyła
    schemat na `wplata.rodzaj='vat'`, więc wpłata kwartalna zapisuje się
    pod okresem miesiąca 3 kwartału i jest liczona jak pozostałe."""

    okres: str
    pozycje: tuple[ZobowiazanieDoZaplaty, ...]
    razem_tekst: str
    zarejestrowano_tekst: str
    pozostalo_tekst: str
    zablokowane: bool
    powod_blokady: str
    #: `razem_tekst`/`zarejestrowano_tekst`/`pozostalo_tekst` jako `Decimal`
    #: (`None`, gdy suma jest nieznana).
    razem: Decimal | None = None
    zarejestrowano: Decimal | None = None
    pozostalo: Decimal | None = None
    #: Zdania informacyjne, które NIE są zobowiązaniami okresu: wiersz
    #: o wpłacie kwartalnej kwartalnika w miesiącu 1 i 2 kwartału. Nie wchodzą
    #: do `pozycje` ani do sum, a ekrany pokazują je obok, bez statusu.
    informacje: tuple[str, ...] = ()


_RZYMSKIE_MIESIACE = {
    1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI",
    7: "VII", 8: "VIII", 9: "IX", 10: "X", 11: "XI", 12: "XII",
}


_RZYMSKIE_KWARTALY: dict[int, str] = {1: "I", 2: "II", 3: "III", 4: "IV"}

_NAZWY_MIESIECY_PELNE: tuple[str, ...] = (
    "styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec",
    "lipiec", "sierpień", "wrzesień", "październik", "listopad", "grudzień",
)


def _termin_wplaty_vat_kwartalnej(rok: int, koniec_kwartalu: int) -> date:
    """Termin JEDYNEJ wpłaty VAT za kwartał: 25. dnia miesiąca PO kwartale
    (art. 103 ust. 2 ustawy o VAT, t.j. Dz.U. 2026 poz. 1263), przesunięty na
    dzień roboczy. `koniec_kwartalu` to ostatni miesiąc kwartału (3, 6, 9, 12).
    Jedno miejsce dla pozycji miesiąca kończącego kwartał i dla wiersza
    informacyjnego miesięcy 1-2, żeby oba mówiły to samo o terminie."""
    return _termin_kolejnego_miesiaca(rok, koniec_kwartalu, 25)


#: Zdanie o VAT w miesiącu, w którym zwolnienie straciło moc (art. 113 ust. 5 ustawy o VAT): profil
#: nadal może mówić „zwolniony”, ale VAT jest już należny i deklaracją jest JPK_V7M.
TEKST_VAT_UTRATA = (
    "VAT należny: w tym miesiącu zwolnienie z VAT straciło moc (art. 113 ust. 5 ustawy o VAT, "
    "Dz.U. 2026 poz. 1263). Trzeba złożyć VAT-R i uzupełnić profil podatkowy (czynny, metoda "
    "miesięczna), żeby program wygenerował JPK_V7M za ten miesiąc."
)
#: To samo zdanie dla spółki: nie ma profilu podatkowego, a status VAT i metodę trzyma kartoteka statusu VAT spółki.
_TEKST_VAT_UTRATA_SPOLKI = (
    "VAT należny: w tym miesiącu zwolnienie z VAT straciło moc (art. 113 ust. 5 ustawy o VAT, "
    "Dz.U. 2026 poz. 1263). Trzeba złożyć VAT-R i uzupełnić kartotekę statusu VAT spółki na ekranie „VAT i JPK” "
    "(status czynny, metoda miesięczna), żeby program wygenerował JPK_V7M za ten miesiąc."
)


def tekst_vat_utrata(cfg: Konfiguracja) -> str:
    """Zdanie o utracie zwolnienia z VAT: firma wskazuje profil podatkowy, spółka kartotekę statusu VAT."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return _TEKST_VAT_UTRATA_SPOLKI
    return TEKST_VAT_UTRATA


def _uzupelnij_metode(cfg: Konfiguracja) -> str:
    """Miejsce, w którym podmiot uzupełnia metodę JPK, do zdania w tytule przelewu."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return "uzupełnij kartotekę statusu VAT spółki (ekran „VAT i JPK”)"
    return "uzupełnij profil podatkowy (ekran „Profile podatkowe”)"


def _brak_metody_za_okres(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> str:
    """Zdanie odmowy, gdy metody JPK za miesiąc `okres` nie da się ustalić. Spółka dostaje radę z kartoteki statusu
    VAT (`uslugi.vat_spolki.rada_metody_jpk`), firma wskazanie profilu, jak dotychczas."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        pierwszy, ostatni = uslugi_vat_spolki.zakres_jpk(okres, kwartalna=True, od_dzialalnosci=cfg.data_rozpoczecia)
        return (
            f"Kartoteka statusu VAT spółki nie rozstrzyga metody JPK za okres {okres} "
            "(miesięczna albo kwartalna, art. 99 ust. 2 i 3 ustawy o VAT). "
            + uslugi_vat_spolki.rada_metody_jpk(cfg, conn, pierwszy=pierwszy, ostatni=ostatni)
            + " "
            + podatki_profil.ZDANIE_O_ZMIANIE_METODY
        )
    return (
        f"Brak profilu podatkowego obejmującego cały okres {okres} — program "
        "nie może rozstrzygnąć metody (miesięczna albo kwartalna, art. 99 "
        "ust. 2 i 3 ustawy o VAT). Uzupełnij profil w kartotece (ekran "
        "„Profile podatkowe”). " + podatki_profil.ZDANIE_O_ZMIANIE_METODY
    )


def _vat_utracony_w_miesiacu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> bool:
    """`True`, gdy zwolnienie z VAT straciło moc do ostatniego dnia `okres` (status z rejestru sprzedaży,
    nie z profilu). Ten sam odczyt co w `_zobowiazanie_vat`, żeby wiersze Wysyłki, Wyliczenia i Płatności
    nie rozchodziły się z kwotą do zapłaty."""
    rok = int(okres[:4])
    miesiac = int(okres[5:7])
    ostatni = date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])
    return uslugi_zwolnienie_vat.status_vat_na_dzien(cfg, conn, ostatni) == "utrata"


def _informacja_vat(
    conn: sqlite3.Connection, cfg: Konfiguracja, okres: str
) -> tuple[str, ...]:
    """Zdania informacyjne VAT Płatności, które NIE są zobowiązaniem okresu.
    Dla VAT NIE DOTYCZY — zdanie, że wpłaty i deklaracji nie ma (zamiast
    wiersza, który wyglądałby na zaległość). Dla kwartalnika w miesiącu 1 i 2
    kwartału wiersz informacyjny NIE jest zobowiązaniem tego miesiąca (kwoty i
    statusu nie ma, do sum nie wchodzi), tylko mówi, kiedy i z jakim tytułem
    przyjdzie wpłata za cały kwartał.
    Kwota przyjdzie w deklaracji za ostatni miesiąc kwartału, więc ta pozycja
    w miesiącu 3 jest zobowiązaniem, a nie wierszem. Miesięczny płatnik i
    nieustalona metoda nie dostają nic: metoda `None` ma własną pozycję VAT
    z powodem. Ostrzeżenie o 12 miesiącach od rejestracji (art. 99 ust. 3a
    pkt 1 ustawy o VAT) dochodzi dla kwartalnika w każdym jego miesiącu."""
    if podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, cfg.data_rozpoczecia) is False:
        if _vat_utracony_w_miesiacu(cfg, conn, okres):
            return (tekst_vat_utrata(cfg),)
        return (uslugi_ksiegi_dokumenty.tekst_vat_nie_dotyczy(cfg),)
    if podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia) is not True:
        return ()
    rok = int(okres[:4])
    miesiac = int(okres[5:7])
    zdania: list[str] = []
    if miesiac % 3 != 0:
        koniec = (miesiac - 1) // 3 * 3 + 3
        kwartal = koniec // 3
        termin = _termin_wplaty_vat_kwartalnej(rok, koniec)
        zdania.append(
            f"VAT za {_RZYMSKIE_KWARTALY[kwartal]} kwartał {rok}: wpłata do "
            f"{termin:%d.%m.%Y} (JPK-V7K {podatki_mikrorachunek.okres_przelewu_kwartalny(rok, kwartal)}), "
            f"kwota w deklaracji za {_NAZWY_MIESIECY_PELNE[koniec - 1]} {rok}."
        )
    ostrzezenie = jpk_v7k.ostrzezenie_kwartalne(cfg, conn, okres, cfg.data_rozpoczecia)
    if ostrzezenie:
        zdania.append(ostrzezenie)
    return tuple(zdania)


def _termin_kolejnego_miesiaca(rok: int, miesiac: int, dzien: int) -> date:
    """20./25. dnia miesiąca NASTĘPUJĄCEGO po `okres` (reguły cykliczne
    `terminarz.model._REGULY_CYKLICZNE`: „za poprzedni miesiąc”), przesunięte
    na dzień roboczy istniejącą `przesun_na_dzien_roboczy` — nie liczę tego
    algorytmu drugi raz, tylko składam datę i wołam istniejącą funkcję."""
    if miesiac == 12:
        nastepny = date(rok + 1, 1, dzien)
    else:
        nastepny = date(rok, miesiac + 1, dzien)
    return terminarz_model.przesun_na_dzien_roboczy(nastepny)


def _status_zobowiazania(
    nalezna: Decimal, zaplacona: Decimal
) -> Literal["nieoplacone", "czesciowo", "oplacone"]:
    # Zobowiązanie równe zero (nadwyżka VAT naliczonego, zerowa zaliczka) nie ma czego wpłacić: jest wyrównane,
    # a nie „nieopłacone” z plakietką, której nie da się zdjąć.
    if nalezna <= 0:
        return "oplacone"
    if zaplacona <= 0:
        return "nieoplacone"
    if zaplacona >= nalezna:
        return "oplacone"
    return "czesciowo"


def _nalezna_cit_miesiaca(zaliczka_cit: podatki_cit.Zaliczka, wplacono: Decimal) -> Decimal:
    """Zaliczka CIT za miesiąc PRZED wpłatami tego miesiąca.

    `zaliczka_cit.zaplacono` to wpłaty za miesiące do bieżącego włącznie, a `wplacono` to wpłaty za
    sam bieżący miesiąc, liczone tym samym filtrem okresu obrotowego (`suma_zaplacona_za_okresy_do`).
    Różnica to więc wpłaty za miesiące wcześniejsze. Odejmowanie tej kwoty dwa razy (raz tu, raz
    przy sumie kroku 6) zaniżało zaliczkę, której wpłata częściowa jeszcze nie zamknęła."""
    return zaliczka_cit.nalezna_za_miesiac(zaliczka_cit.zaplacono - wplacono)


def _zaliczka_cit_kwartalna(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy zaliczki CIT za `okres` są kwartalne według kartoteki podatkowej (art. 25 ust. 1b ustawy o CIT).
    `False`, gdy okres obrotowy nie obejmuje `okres`. Wołający pyta o to dopiero przy zaliczce, której kalendarz
    już wynika z tej samej kartoteki."""
    okres_obrotowy = okres_obrotowy_miesiaca(conn, okres)
    return (
        okres_obrotowy is not None
        and uslugi_cit.czestotliwosc_zaliczek(conn, okres_id=okres_obrotowy.id) == "kwartalna"
    )


def tytul_zaliczki_cit(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> str:
    """Tytuł przelewu zaliczki CIT za `okres`: jedno miejsce dla kroku 6 spółki i kodu QR. Kartoteka kwartalna
    składa okres `RRKk` (kwartał kalendarzowy, w którym leży miesiąc, art. 25 ust. 1b ustawy o CIT, tak jak
    `uslugi.cit.miesiace_zaliczek`), miesięczna `RRMMM`. Symbol `CIT` to wykaz mikrorachunku, nie `CIT-8`."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    if _zaliczka_cit_kwartalna(conn, okres):
        return podatki_mikrorachunek.tytul_przelewu(
            podatki_mikrorachunek.SYMBOL_ZALICZKA_CIT, rok=rok, kwartal=(miesiac - 1) // 3 + 1, nip=cfg.firma_nip
        )
    return podatki_mikrorachunek.tytul_przelewu(
        podatki_mikrorachunek.SYMBOL_ZALICZKA_CIT, rok=rok, miesiac=miesiac, nip=cfg.firma_nip
    )


def _podatek_poprzedniej_zaliczki_lub_powod(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, okres_id: int, zaliczka_cit: podatki_cit.Zaliczka
) -> tuple[Decimal, str]:
    """`(podatek, "")` albo `(0, powód)`: podatek narastająco do końca poprzedniej zaliczki okresu.

    Odmowa ma tę samą obsługę co w `_zaliczka_cit_lub_powod`, bo to ta sama odmowa przychodu z ksiąg. Wołający
    zeruje wtedy zaliczkę bieżącą, tak jak przy jej własnej odmowie."""
    try:
        return (
            uslugi_cit.podatek_do_poprzedniej_zaliczki(
                cfg, conn, okres_id=okres_id, miesiac=okres, stawka=zaliczka_cit.stawka
            ),
            "",
        )
    except (PodatkiError, NieprawidloweDaneError) as blad:
        return Decimal("0"), str(blad)
    except KsiegiError as blad:
        if blad.kod not in ksiegi_zamkniecie.KODY_ODMOWY_PRZYCHODU_CIT:
            raise
        return Decimal("0"), str(blad)


def _zobowiazanie_cit(
    zaliczka_cit: podatki_cit.Zaliczka | None,
    *,
    tytul: str,
    termin: str,
    odbiorca: str,
    rachunek: str,
    wplacono: Decimal,
    powod: str,
    kwartalna: bool,
    podatek_poprzedni: Decimal,
) -> ZobowiazanieDoZaplaty:
    """Zobowiązanie kroku 6 toru CIT — kształt `ZobowiazanieDoZaplaty`
    współdzielony z PIT-em, VAT-em i składką.

    `rodzaj` to `wplaty.RODZAJ_ZALICZKA_CIT` — pierwszy konsument tej
    stałej i całej pary `RODZAJE_TORU_CIT` (`podatki/wplaty.py:100`),
    która od migracji 0037 stała bez ani jednego wołającego.

    `tytul` składa `tytul_zaliczki_cit` (symbol `CIT`, okres miesięczny albo
    kwartalny z kartoteki). Zaliczka nieznana nie ma tytułu, więc tu zostaje pusty.

    Zaliczka nieznana (brak okresu obrotowego albo brak kartoteki
    podatkowej) daje `_KWOTA_NIEZNANA`, nie zero - z tego samego powodu
    co karta w kroku Status jest wtedy „nieoplacone”: program nie
    twierdzi, że zapłacono coś, czego nie umie policzyć.

    Zaliczka nieznana nie dostaje też ANI TERMINU, ANI TYTUŁU PRZELEWU:
    wołający podaje wtedy `termin=""`, a tytuł zostaje pusty. Data 20.
    dnia następnego miesiąca przy kwocie „—” była datą zapłaty czegoś,
    czego program nie umie policzyć, a tytuł przelewu zapraszał do
    wysłania przelewu na zgadniętą kwotę (reguła twarda
    5). `powod` mówi w NAZWIE pozycji, czego brakuje — to jedyne pole
    tego kształtu, które trafia na ekran i do wydruku CLI bez zmiany po
    stronie okna.

    `kwartalna` idzie do pozycji (`ZobowiazanieDoZaplaty.kwartalna`): prognoza szacuje zaliczkę kwartalną
    z końca kwartału, a nie z miesiąca bez zaliczki. Wołający podaje go jawnie, bo bez kartoteki nie wiadomo.

    `podatek_poprzedni` to podatek narastająco do końca poprzedniej zaliczki okresu, od którego odejmuje się podatek
    bieżący. Wołający liczy go w `_platnosci_miesiaca_ksiegi`; bez zaliczki podaje zero."""
    if zaliczka_cit is None:
        return ZobowiazanieDoZaplaty(
            rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
            nazwa="Zaliczka CIT" + (f" — {powod}" if powod else ""),
            powod_braku_kwoty=powod,
            kwota_tekst=_KWOTA_NIEZNANA,
            termin=termin,
            odbiorca=odbiorca,
            rachunek=rachunek,
            tytul_przelewu="",
            zaplacono_tekst=f"{formatuj_kwote(wplacono)} zł",
            status="nieoplacone",
            zaplacono=wplacono,
            kwartalna=kwartalna,
        )
    nalezna = _nalezna_cit_miesiaca(zaliczka_cit, wplacono)
    return ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
        nazwa="Zaliczka CIT",
        kwota_tekst=f"{formatuj_kwote(nalezna)} zł",
        termin=termin,
        odbiorca=odbiorca,
        rachunek=rachunek,
        tytul_przelewu=tytul,
        zaplacono_tekst=f"{formatuj_kwote(wplacono)} zł",
        status=_status_zobowiazania(nalezna, wplacono),
        kwota=nalezna,
        zaplacono=wplacono,
        kwota_za_miesiac=zaliczka_cit.naleznosc_za_miesiac(podatek_poprzedni),
        kwartalna=kwartalna,
    )


def _tytul_przelewu_vat(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, nip: str
) -> str:
    """Tytuł przelewu VAT — JEDEN dla obu form prawnych, wg metody z profilu.

    Symbol i okres idą za deklaracją, którą program naprawdę składa:
    miesięczna — `JPK-V7M` z okresem `RRmm`, kwartalna — `JPK-V7K`
    z okresem `RRKk` za kwartał miesiąca 3 (wykaz mikrorachunku podatkowego:
    Dz.U. 2025 poz. 1305, od 1.01.2027 Dz.U. 2026 poz. 1510, część IV;
    wzór pól okresu: objaśnienia rozporządzenia Dz.U. 2026 poz. 537).
    Przelew opisany symbolem i okresem INNEJ deklaracji trafia w urzędzie
    na inne zobowiązanie niż to, które program wyliczył — dlatego kwartalnik
    NIE dostaje miesięcznego `JPK-V7M RRmm`. `VAT-7` i `VAT-7K` to symbole
    dawnych deklaracji, nie JPK.

    Gdy metody z profilu wybrać się nie da, tytuł NIE powstaje — w polu
    jest zdanie o tym, co uzupełnić; wymyślenie okresu byłoby zgadywaniem,
    które urząd księguje na niewłaściwym zobowiązaniu."""
    metoda = podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia)
    if metoda is None:
        # Utrata zwolnienia w okresie (art. 113 ust. 5, Dz.U. 2026 poz. 1263):
        # sprzedaż od dnia utraty podlega VAT i obowiązek deklaracji powstaje
        # od tego dnia, więc deklaracją za ten miesiąc jest JPK_V7M — tytuł
        # miesięczny, bez czekania na uzupełnienie profilu.
        rok, miesiac = int(okres[:4]), int(okres[5:7])
        if (
            uslugi_zwolnienie_vat.status_vat_na_dzien(
                cfg, conn, date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])
            )
            == "utrata"
        ):
            return podatki_mikrorachunek.tytul_przelewu(
                podatki_mikrorachunek.SYMBOL_VAT_MIESIECZNY, rok=rok, miesiac=miesiac, nip=nip
            )
        return (
            f"VAT za {okres}: {_uzupelnij_metode(cfg)}, "
            "żeby program mógł złożyć tytuł przelewu — symbol i okres zależą od "
            "metody rozliczenia (JPK-V7M miesięcznie albo JPK-V7K za kwartał)."
        )
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    if metoda:
        return podatki_mikrorachunek.tytul_przelewu(
            podatki_mikrorachunek.SYMBOL_VAT_KWARTALNY,
            rok=rok,
            kwartal=(miesiac - 1) // 3 + 1,
            nip=nip,
        )
    return podatki_mikrorachunek.tytul_przelewu(
        podatki_mikrorachunek.SYMBOL_VAT_MIESIECZNY, rok=rok, miesiac=miesiac, nip=nip
    )


def _dane_jpk_miesiaca(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> jpk_dane.DaneOkresuJPK:
    """Ewidencja miesiąca tak, jak trafi do P_48, P_51 i pliku JPK_V7M: bez zakupów
    wyłączonych z odliczenia przez utratę zwolnienia (art. 86 ust. 1 ustawy o VAT)."""
    return jpk_dane.zbierz(
        conn, okres, cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, okres)
    )


def _zobowiazanie_vat_bez_kwoty(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    okres: str,
    *,
    nip: str,
    termin: str,
    odbiorca: str,
    rachunek: str,
    wplacono: Decimal,
    powod: str,
    kwartalna: bool = False,
) -> ZobowiazanieDoZaplaty:
    """Zobowiązanie VAT, gdy kwoty nie da się policzyć: `_KWOTA_NIEZNANA` z powodem, status `nieoplacone`.
    `powod` to treść odmowy (np. brak P_39), a nie zdanie zastępcze, więc karta mówi, czego brakuje."""
    return ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_VAT,
        nazwa="VAT",
        powod_braku_kwoty=powod,
        kwota_tekst=_KWOTA_NIEZNANA,
        termin=termin,
        odbiorca=odbiorca,
        rachunek=rachunek,
        tytul_przelewu=_tytul_przelewu_vat(cfg, conn, okres, nip),
        zaplacono_tekst=f"{formatuj_kwote(wplacono)} zł",
        status="nieoplacone",
        zaplacono=wplacono,
        kwartalna=kwartalna,
    )


def _zobowiazanie_vat(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    okres: str,
    *,
    nip: str,
    termin: str,
    odbiorca: str,
    rachunek: str,
    wplacono: Decimal,
) -> ZobowiazanieDoZaplaty | None:
    """Zobowiązanie VAT kroku 6 wg metody podatnika (`_kwoty_vat_wg_metody`
    + `_tytul_przelewu_vat`), kształt `ZobowiazanieDoZaplaty` — jeden dla
    obu form prawnych.

    `None` dla VAT NIE DOTYCZY (profil zwolniony albo niezarejestrowany): nie
    ma wiersza ani kwoty, a zdanie o tym niesie `_informacja_vat` Płatności.
    Wyjątek: utrata zwolnienia W OKRESIE (art. 113 ust. 5 ustawy o VAT, Dz.U.
    2026 poz. 1263: „Jeżeli wartość sprzedaży zwolnionej od podatku na
    podstawie ust. 1 przekroczy kwotę, o której mowa w ust. 1, zwolnienie
    traci moc począwszy od czynności, którą przekroczono tę kwotę.") —
    sprzedaż od dnia utraty podlega VAT, więc pozycja zostaje, choć profil
    obejmuje okres samym „zwolniony": status VAT na koniec okresu rozstrzyga
    (`uslugi.zwolnienie_vat.status_vat_na_dzien`), bo czyta rejestr sprzedaży,
    nie sam profil.
    `None` także dla KWARTALNIKA poza miesiącem 3 kwartału: wpłata VAT w
    tych miesiącach NIE istnieje (art. 103 ust. 2 ustawy o VAT, t.j.
    Dz.U. 2026 poz. 1263), więc pozycji nie ma w ogóle — jak zaliczka CIT
    poza miesiącami okresu obrotowego; wiersz z kwotą 0 i statusem
    „nieopłacone" wyglądałby na zaległość, której nie ma. Kwota nieznana
    (metody nie wolno wybrać) dostaje `_KWOTA_NIEZNANA` i tytuł-zdanie o
    tym, co uzupełnić — nigdy miesięczną liczbę ani tytuł „JPK-V7M
    RRmm" sklejony z założenia."""
    if podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, cfg.data_rozpoczecia) is False:
        rok = int(okres[:4])
        miesiac = int(okres[5:7])
        ostatni = date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])
        if uslugi_zwolnienie_vat.status_vat_na_dzien(cfg, conn, ostatni) == "utrata":
            # Utrata w okresie: VAT jest należny mimo profilu „zwolniony".
            # Metody JPK z profilu nie ma (dni są zwolnione), więc kwota idzie
            # prosto z rejestru miesiąca (p_51), jak tor miesięczny.
            dane_miesiaca = _dane_jpk_miesiaca(cfg, conn, okres)
            nalezny, powod_kwoty = jpk_dane.odczyt_lub_powod(
                lambda: jpk_dane.nalezny_vat_po_obnizeniu(conn, okres, dane_miesiaca.p_51_do_zaplaty)
            )
            if nalezny is None:
                return _zobowiazanie_vat_bez_kwoty(
                    conn, cfg, okres, nip=nip, termin=termin, odbiorca=odbiorca,
                    rachunek=rachunek, wplacono=wplacono, powod=powod_kwoty,
                )
            return ZobowiazanieDoZaplaty(
                rodzaj=wplaty.RODZAJ_VAT,
                nazwa="VAT",
                kwota_tekst=f"{formatuj_kwote(nalezny)} zł",
                termin=termin,
                odbiorca=odbiorca,
                rachunek=rachunek,
                tytul_przelewu=_tytul_przelewu_vat(cfg, conn, okres, nip),
                zaplacono_tekst=f"{formatuj_kwote(wplacono)} zł",
                status=_status_zobowiazania(nalezny, wplacono),
                kwota=nalezny,
                zaplacono=wplacono,
            )
        return None
    # Odmowa ewidencji (`BladProgramuError`) zostaje kwotą nieznaną z powodem, a nie wyjątkiem ekranu.
    kwota, _, _, powod_kwoty = _kwoty_vat_albo_powod(conn, cfg, okres)
    metoda = podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia)
    if metoda is True:
        if int(okres[5:7]) % 3 != 0:
            return None
        # Jedyna wpłata kwartalna: termin z helpera kwartalnego, nie z
        # miesięcznego `termin` wołającego (ten liczy 25. po KAŻDYM miesiącu).
        termin = _termin_wplaty_vat_kwartalnej(int(okres[:4]), int(okres[5:7])).isoformat()
    if kwota is None:
        return _zobowiazanie_vat_bez_kwoty(
            conn, cfg, okres, nip=nip, termin=termin, odbiorca=odbiorca,
            rachunek=rachunek, wplacono=wplacono, powod=powod_kwoty, kwartalna=metoda is True,
        )
    return ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_VAT,
        nazwa="VAT",
        kwota_tekst=f"{formatuj_kwote(kwota)} zł",
        termin=termin,
        odbiorca=odbiorca,
        rachunek=rachunek,
        tytul_przelewu=_tytul_przelewu_vat(cfg, conn, okres, nip),
        zaplacono_tekst=f"{formatuj_kwote(wplacono)} zł",
        status=_status_zobowiazania(kwota, wplacono),
        kwota=kwota,
        zaplacono=wplacono,
        kwartalna=metoda is True,
    )


def _platnosci_miesiaca_ksiegi(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    dzisiaj: date | None = None,
) -> PlatnosciMiesiaca:
    """Krok 6 spółki: zaliczka CIT (20. dnia miesiąca następnego, art. 25
    ust. 1a ustawy o CIT) i VAT (25. dnia, art. 103 ust. 1 ustawy o VAT).

    Obie idą na ten sam mikrorachunek podatkowy i do tego samego urzędu
    skarbowego, więc jedno i drugie liczone jest RAZ — dokładnie tak, jak
    w gałęzi PIT-owej wyżej."""
    rok = int(okres[:4])
    miesiac = int(okres[5:7])
    nip = cfg.firma_nip

    try:
        mikrorachunek = podatki_mikrorachunek.numer_z_odstepami(nip)
    except NieprawidloweDaneError:
        mikrorachunek = ""

    dzien_wytworzenia = dzisiaj if dzisiaj is not None else date.today()
    pierwszy_dzien_okresu = podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia)
    ostatni_dzien_okresu = _granice_miesiaca(okres)[1]
    odbiorca_urzedu = uslugi_podatki.odbiorca_urzedu_skarbowego(
        cfg,
        conn,
        pierwszy_dzien_okresu=pierwszy_dzien_okresu,
        ostatni_dzien_okresu=ostatni_dzien_okresu,
        data_wytworzenia=dzien_wytworzenia,
    )

    termin_vat = _termin_kolejnego_miesiaca(rok, miesiac, 25).isoformat()

    # KTÓRE miesiące okresu dostają zobowiązanie z tytułu zaliczki CIT,
    # rozstrzyga kartoteka podatkowa, nie kalendarz.
    miesiace_zaliczek, powod_kalendarza = _miesiace_zaliczek_lub_powod(cfg, conn, okres)
    zaliczka_cit, powod_zaliczki = _zaliczka_cit_lub_powod(cfg, conn, okres)
    # Zapłacono liczy się tylko do okresu, z którego pochodzi zaliczka, tą samą regułą co
    # `suma_zaplacona_za_okresy_do`. Inaczej wpłata wskazana staremu okresowi zamykałaby też
    # płatność nowego okresu w miesiącu granicznym.
    okres_obrotowy_zaliczki = okres_obrotowy_miesiaca(conn, okres)
    wplacono_cit = wplaty.suma_zaplacona_za_okresy_do(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
        rok=rok,
        od_miesiaca=okres,
        do_miesiaca=okres,
        okres_obrotowy_id=None if okres_obrotowy_zaliczki is None else okres_obrotowy_zaliczki.id,
    )
    # Podatek poprzedniej zaliczki liczy się tylko tam, gdzie miesiąc dostaje zobowiązanie. Odmowa zeruje zaliczkę
    # bieżącą, więc tytuł, termin i sumy są nieznane jak przy każdej innej odmowie zaliczki.
    podatek_poprzedni = Decimal("0")
    if (
        not powod_kalendarza
        and okres in miesiace_zaliczek
        and zaliczka_cit is not None
        and okres_obrotowy_zaliczki is not None
    ):
        podatek_poprzedni, powod_poprzedni = _podatek_poprzedniej_zaliczki_lub_powod(
            cfg, conn, okres, okres_obrotowy_zaliczki.id, zaliczka_cit
        )
        if powod_poprzedni:
            zaliczka_cit = None
            powod_zaliczki = powod_poprzedni
    if powod_kalendarza:
        cit = _zobowiazanie_cit(
            None,
            tytul="",
            termin="",
            odbiorca=odbiorca_urzedu,
            rachunek=mikrorachunek,
            wplacono=wplacono_cit,
            powod=powod_kalendarza,
            # Bez kartoteki nie wiadomo, czy zaliczki są kwartalne; pozycja i tak nie ma kwoty ani terminu.
            kwartalna=False,
            podatek_poprzedni=Decimal("0"),
        )
    elif okres in miesiace_zaliczek:
        cit = _zobowiazanie_cit(
            zaliczka_cit,
            tytul=tytul_zaliczki_cit(cfg, conn, okres) if zaliczka_cit is not None else "",
            # Zaliczka nieznana nie ma terminu: data przy nieznanej kwocie to data zapłaty czegoś,
            # czego program nie umie policzyć (patrz `_zobowiazanie_cit`).
            termin=(
                _termin_kolejnego_miesiaca(rok, miesiac, 20).isoformat() if zaliczka_cit is not None else ""
            ),
            odbiorca=odbiorca_urzedu,
            rachunek=mikrorachunek,
            wplacono=wplacono_cit,
            powod=powod_zaliczki,
            kwartalna=_zaliczka_cit_kwartalna(conn, okres),
            podatek_poprzedni=podatek_poprzedni,
        )
    else:
        cit = None

    wplacono_vat = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_VAT, rok=rok
    ).get(okres, Decimal("0"))
    vat = _zobowiazanie_vat(
        conn,
        cfg,
        okres,
        nip=nip,
        termin=termin_vat,
        odbiorca=odbiorca_urzedu,
        rachunek=mikrorachunek,
        wplacono=wplacono_vat,
    )
    # Kwota do sum: `vat=None` (kwartalnik poza miesiącem 3) wnosi do sumy
    # zero, bo zobowiązania nie ma; kwota „nieznana” natomiast unieważnia
    # całą sumę (myślnik), nie tylko swój wiersz.
    kwota_vat = vat.kwota if vat is not None else Decimal("0")

    # Trzy różne stany, trzy różne sumy:
    # * kwota VAT NIEZNANA — suma z nieznanym składnikiem nie jest sumą,
    #   więc myślnik, nie „CIT + 0";
    # * miesiąc BEZ zaliczki (kwartalnik poza kwartałem) — CIT-a nie ma
    #   w ogóle i suma jest sumą samego VAT-u, bez myślnika;
    # * zaliczka NIEPOLICZALNA — suma z nieznanym składnikiem nie jest
    #   sumą, więc myślnik, nie „VAT + 0";
    # * zaliczka policzona — suma obu.
    kwota_cit = (
        None if cit is None or zaliczka_cit is None else _nalezna_cit_miesiaca(zaliczka_cit, wplacono_cit)
    )
    wplacono_cit_w_sumie = wplacono_cit if cit is not None else Decimal("0")
    razem_ksiegi: Decimal | None = None
    pozostalo_ksiegi: Decimal | None = None
    if kwota_vat is None:
        razem_tekst = _KWOTA_NIEZNANA
        pozostalo_tekst = _KWOTA_NIEZNANA
    elif cit is None:
        razem_ksiegi = kwota_vat
        pozostalo_ksiegi = max(kwota_vat - wplacono_vat, Decimal("0"))
        razem_tekst = f"{formatuj_kwote(razem_ksiegi)} zł"
        pozostalo_tekst = f"{formatuj_kwote(pozostalo_ksiegi)} zł"
    elif kwota_cit is None:
        razem_tekst = _KWOTA_NIEZNANA
        pozostalo_tekst = _KWOTA_NIEZNANA
    else:
        razem_ksiegi = kwota_cit + kwota_vat
        pozostalo_ksiegi = max(kwota_cit - wplacono_cit, Decimal("0")) + max(kwota_vat - wplacono_vat, Decimal("0"))
        razem_tekst = f"{formatuj_kwote(razem_ksiegi)} zł"
        pozostalo_tekst = f"{formatuj_kwote(pozostalo_ksiegi)} zł"

    return PlatnosciMiesiaca(
        okres=okres,
        pozycje=tuple(p for p in (cit, vat) if p is not None),
        razem_tekst=razem_tekst,
        zarejestrowano_tekst=f"{formatuj_kwote(wplacono_cit_w_sumie + wplacono_vat)} zł",
        pozostalo_tekst=pozostalo_tekst,
        zablokowane=False,
        powod_blokady="",
        razem=razem_ksiegi,
        zarejestrowano=wplacono_cit_w_sumie + wplacono_vat,
        pozostalo=pozostalo_ksiegi,
        informacje=_informacja_vat(conn, cfg, okres),
    )


def _platnosci_miesiaca_spolki_cywilnej(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    dzisiaj: date | None,
) -> PlatnosciMiesiaca:
    """Krok 6 spółki cywilnej: wyłącznie VAT spółki, z jej NIP-em i mikrorachunkiem.

    PIT-36L i składka zdrowotna należą do wspólników, bo każdy z nich rozlicza PIT od swojego
    udziału (art. 8 ust. 1 ustawy o PIT). Spółka nie ma tych pozycji i ich nie liczy. Zaliczki
    wspólników idą do informacji (`uslugi.spolka_cywilna.zdania_zaliczek_wspolnikow`), bez kodu QR
    i bez sumy, bo płaci je wspólnik na własny mikrorachunek."""
    rok = int(okres[:4])
    miesiac = int(okres[5:7])
    nip = cfg.firma_nip

    try:
        mikrorachunek = podatki_mikrorachunek.numer_z_odstepami(nip)
    except NieprawidloweDaneError:
        mikrorachunek = ""

    dzien_wytworzenia = dzisiaj if dzisiaj is not None else date.today()
    pierwszy_dzien_okresu, ostatni_dzien_okresu = _granice_miesiaca(okres)
    odbiorca_urzedu = uslugi_podatki.odbiorca_urzedu_skarbowego(
        cfg,
        conn,
        pierwszy_dzien_okresu=pierwszy_dzien_okresu,
        ostatni_dzien_okresu=ostatni_dzien_okresu,
        data_wytworzenia=dzien_wytworzenia,
    )

    termin_vat = _termin_kolejnego_miesiaca(rok, miesiac, 25).isoformat()
    wplacono_vat = wplaty.sumy_po_okresach(conn, rodzaj=wplaty.RODZAJ_VAT, rok=rok).get(
        okres, Decimal("0")
    )
    vat = _zobowiazanie_vat(
        conn,
        cfg,
        okres,
        nip=nip,
        termin=termin_vat,
        odbiorca=odbiorca_urzedu,
        rachunek=mikrorachunek,
        wplacono=wplacono_vat,
    )
    # Kwartalnik poza miesiącem 3 kwartału nie ma wpłaty (`vat` = None): zero jest wtedy
    # prawdziwą sumą. Kwota nieznana unieważnia sumę, tak jak w kroku 6 spółki z o.o.
    kwota_vat = vat.kwota if vat is not None else Decimal("0")
    razem: Decimal | None = None
    pozostalo: Decimal | None = None
    if kwota_vat is not None:
        razem = kwota_vat
        pozostalo = max(kwota_vat - wplacono_vat, Decimal("0"))

    return PlatnosciMiesiaca(
        okres=okres,
        pozycje=() if vat is None else (vat,),
        razem_tekst=_KWOTA_NIEZNANA if razem is None else f"{formatuj_kwote(razem)} zł",
        zarejestrowano_tekst=f"{formatuj_kwote(wplacono_vat)} zł",
        pozostalo_tekst=_KWOTA_NIEZNANA if pozostalo is None else f"{formatuj_kwote(pozostalo)} zł",
        zablokowane=False,
        powod_blokady="",
        razem=razem,
        zarejestrowano=wplacono_vat,
        pozostalo=pozostalo,
        informacje=(
            *_informacja_vat(conn, cfg, okres),
            *uslugi_spolka.zdania_zaliczek_wspolnikow(conn, okres),
        ),
    )


#: Zobowiązania płatnika z wypłat: zaliczka PIT-4, zryczałtowany podatek z zleceń (PIT-8AR)
#: i składki ZUS (DRA). Dochodzą do krok 6 w każdej księdze, bo wypłata z zatwierdzonej listy
#: to zaliczka albo podatek pobrany przez płatnika niezależnie od rodzaju księgi (art. 42 ust. 1
#: ustawy o PIT).
RODZAJE_PLATNIKA: tuple[str, ...] = (
    wplaty.RODZAJ_ZALICZKA_PIT4,
    wplaty.RODZAJ_ZALICZKA_PIT8AR,
    wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,
)


def _z_platnikiem(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    dzisiaj: date | None,
    bazowe: PlatnosciMiesiaca,
) -> PlatnosciMiesiaca:
    """Dokłada zobowiązania płatnika do kroku 6 i przelicza sumy z ich udziałem.

    „Do zapłaty razem” i „zostaje” liczą należne, zapłacone i zostało tak samo jak dla
    pozostałych pozycji. Suma bazowa jest `None` tylko wtedy, gdy któryś jej składnik
    jest nieznany, więc nieznana kwota płatnika też daje „—”, nigdy zero."""
    platnik = _zobowiazania_platnika(cfg, conn, okres, dzisiaj)
    if not platnik:
        return bazowe
    razem = bazowe.razem
    pozostalo = bazowe.pozostalo
    for pozycja in platnik:
        if pozycja.kwota is None or pozycja.zaplacono is None:
            razem = None
            pozostalo = None
            break
        if razem is not None:
            razem += pozycja.kwota
        if pozostalo is not None:
            pozostalo += max(pozycja.kwota - pozycja.zaplacono, Decimal("0"))
    # Obie gałęzie zawsze wypełniają `zarejestrowano`; `or` tylko zawęża typ.
    zarejestrowano = (bazowe.zarejestrowano or Decimal("0")) + sum(
        (p.zaplacono or Decimal("0") for p in platnik), Decimal("0")
    )

    def tekst(kwota: Decimal | None) -> str:
        return _KWOTA_NIEZNANA if kwota is None else f"{formatuj_kwote(kwota)} zł"

    return replace(
        bazowe,
        pozycje=(*bazowe.pozycje, *platnik),
        razem_tekst=tekst(razem),
        zarejestrowano_tekst=f"{formatuj_kwote(zarejestrowano)} zł",
        pozostalo_tekst=tekst(pozostalo),
        razem=razem,
        zarejestrowano=zarejestrowano,
        pozostalo=pozostalo,
        # Dopisek o wpłacie sprzed poprawki (nadpłata PIT-4 przy nieopłaconym PIT-8AR) idzie do informacji pod tabelą,
        # bo okno i strona pokazują tam zdania bez statusu. Pole `uwaga` pozycji żaden ekran nie czyta.
        informacje=(*bazowe.informacje, *(p.uwaga for p in platnik if p.uwaga)),
    )


def _zobowiazania_platnika(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, dzisiaj: date | None
) -> tuple[ZobowiazanieDoZaplaty, ...]:
    """Zaliczka PIT-4, zryczałtowany podatek z zleceń (PIT-8AR) i DRA za `okres`. DRA JDG z osobami idzie
    także bez wypłaty (z blokiem właściciela), a DRA spółki wymaga zatwierdzonej listy z wypłatą w `okres`.
    Bez tego nie ma czego płacić w tych pozycjach."""
    # Import leniwy: `uslugi.zus` przez `uslugi.kpir` importuje ten moduł.
    from eliczydlo.uslugi import zus as uslugi_zus

    pozycje: list[ZobowiazanieDoZaplaty] = []
    bez_rodzaju = place_lista.okresy_bez_rodzaju(conn).get(okres)
    if bez_rodzaju is not None:
        # Pozycja bez rodzaju: PIT-4 i PIT-8AR tego miesiąca bez kwoty. Zero albo częściowa suma byłaby zaniżeniem.
        # Wspólny wiersz PIT-4 i PIT-8AR sumuje wpłaty obu rodzajów za miesiąc: bez tego wpłata PIT-8AR znika z zapłaconych.
        zaplacono = sum(
            (
                wplaty.sumy_po_okresach(conn, rodzaj=rodzaj, rok=int(okres[:4])).get(okres, Decimal("0"))
                for rodzaj in (wplaty.RODZAJ_ZALICZKA_PIT4, wplaty.RODZAJ_ZALICZKA_PIT8AR)
            ),
            Decimal("0"),
        )
        pozycje.append(
            _zobowiazanie_bez_kwoty(
                wplaty.RODZAJ_ZALICZKA_PIT4,
                "Zaliczka PIT-4 i PIT-8AR",
                place_lista.komunikat_bez_rodzaju(okres, bez_rodzaju),
                zaplacono,
            )
        )
    else:
        zaliczka = place_lista.zaliczki_pit4_po_miesiacu_wyplaty(conn).get(okres)
        if zaliczka is not None:
            pozycje.append(_zobowiazanie_pit4(cfg, conn, okres, zaliczka, dzisiaj))
        podatek_ryczaltu = uslugi_podatki.podatek_ryczaltu_zlecen_po_miesiacu(conn).get(okres)
        if podatek_ryczaltu is not None:
            pozycje.append(_zobowiazanie_pit8ar(cfg, conn, okres, podatek_ryczaltu, dzisiaj))
    if uslugi_zus.dra_za_okres(cfg, conn, okres):
        pozycje.append(_zobowiazanie_dra(cfg, conn, okres, dzisiaj))
    return tuple(pozycje)


def _zobowiazanie_pit4(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    nalezne: Decimal,
    dzisiaj: date | None,
) -> ZobowiazanieDoZaplaty:
    """Zaliczki PIT płatnika za wypłaty `okres` na mikrorachunek podatkowy (art. 42 ust. 1
    ustawy o PIT). Kwota: suma zaliczek z zatwierdzonych list (`place.lista`). Termin:
    `terminarz.model.termin_pit4`, ten sam co w skrzynce i zaległościach."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    dzien_wytworzenia = dzisiaj if dzisiaj is not None else date.today()
    pierwszy_dzien_okresu = podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia)
    ostatni_dzien_okresu = _granice_miesiaca(okres)[1]
    try:
        rachunek = podatki_mikrorachunek.numer_z_odstepami(cfg.firma_nip)
    except NieprawidloweDaneError:
        # Jak w gałęzi PIT-36L: pusty numer zamiast zepsutego, nigdy odwrotnie.
        rachunek = ""
    zaplacono = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT4, rok=rok
    ).get(okres, Decimal("0"))
    return ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT4,
        nazwa="Zaliczki PIT-4",
        kwota_tekst=f"{formatuj_kwote(nalezne)} zł",
        termin=terminarz_model.termin_pit4(okres).data.isoformat(),
        odbiorca=uslugi_podatki.odbiorca_urzedu_skarbowego(
            cfg,
            conn,
            pierwszy_dzien_okresu=pierwszy_dzien_okresu,
            ostatni_dzien_okresu=ostatni_dzien_okresu,
            data_wytworzenia=dzien_wytworzenia,
        ),
        rachunek=rachunek,
        tytul_przelewu=podatki_mikrorachunek.tytul_przelewu(
            podatki_mikrorachunek.SYMBOL_PIT4R, rok=rok, miesiac=miesiac, nip=cfg.firma_nip
        ),
        zaplacono_tekst=f"{formatuj_kwote(zaplacono)} zł",
        status=_status_zobowiazania(nalezne, zaplacono),
        kwota=nalezne,
        zaplacono=zaplacono,
    )


def _zobowiazanie_pit8ar(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    nalezne: Decimal,
    dzisiaj: date | None,
) -> ZobowiazanieDoZaplaty:
    """Zryczałtowany podatek z zleceń 12 % pobrany przy wypłatach `okres` na mikrorachunek podatkowy
    (art. 42 ust. 1 ustawy o PIT, symbol PIT-8AR). Kwota: wiersz 6 PIT-8AR z tej samej funkcji co deklaracja
    (`uslugi.podatki.podatek_ryczaltu_zlecen_po_miesiacu`). Termin: `terminarz.model.termin_pit8ar_zlecen`,
    ten sam co w skrzynce i zaległościach."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    dzien_wytworzenia = dzisiaj if dzisiaj is not None else date.today()
    pierwszy_dzien_okresu = podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia)
    ostatni_dzien_okresu = _granice_miesiaca(okres)[1]
    try:
        rachunek = podatki_mikrorachunek.numer_z_odstepami(cfg.firma_nip)
    except NieprawidloweDaneError:
        # Jak przy zaliczce PIT-4: pusty numer zamiast zepsutego, nigdy odwrotnie.
        rachunek = ""
    zaplacono = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT8AR, rok=rok
    ).get(okres, Decimal("0"))
    uwaga = uslugi_podatki.uwaga_nadplaty_pit4_przy_pit8ar(conn, okres) if zaplacono < nalezne else ""
    return ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT8AR,
        nazwa="Zryczałtowany podatek z zleceń 12 % (PIT-8AR)",
        uwaga=uwaga,
        kwota_tekst=f"{formatuj_kwote(nalezne)} zł",
        termin=terminarz_model.termin_pit8ar_zlecen(okres).data.isoformat(),
        odbiorca=uslugi_podatki.odbiorca_urzedu_skarbowego(
            cfg,
            conn,
            pierwszy_dzien_okresu=pierwszy_dzien_okresu,
            ostatni_dzien_okresu=ostatni_dzien_okresu,
            data_wytworzenia=dzien_wytworzenia,
        ),
        rachunek=rachunek,
        tytul_przelewu=podatki_mikrorachunek.tytul_przelewu(
            podatki_mikrorachunek.SYMBOL_PIT8AR, rok=rok, miesiac=miesiac, nip=cfg.firma_nip
        ),
        zaplacono_tekst=f"{formatuj_kwote(zaplacono)} zł",
        status=_status_zobowiazania(nalezne, zaplacono),
        kwota=nalezne,
        zaplacono=zaplacono,
    )


def _zobowiazanie_dra(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    dzisiaj: date | None,
) -> ZobowiazanieDoZaplaty:
    """Składki płatnika (DRA) za wypłaty `okres`: należne IX.02 z list bez składki zdrowotnej
    właściciela JDG, która ma własną pozycję (`uslugi.zus.kwota_dra_do_zaplaty`, ta sama kwota co
    wpłata i zaległość), termin z `uslugi.zus.termin_dra`. Gdy listy nie dają się zestawić, kwota jest nieznana, a
    pozycja nie dostaje terminu ani przelewu: zero byłoby twierdzeniem, że nic nie jest
    należne."""
    # Import leniwy: `uslugi.zus` przez `uslugi.kpir` importuje ten moduł.
    from eliczydlo.uslugi import zus as uslugi_zus

    dzien = dzisiaj if dzisiaj is not None else date.today()
    zaplacono = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA, rok=int(okres[:4])
    ).get(okres, Decimal("0"))
    try:
        naleznosc = uslugi_zus.naleznosc_dra(cfg, conn, okres, dzien)
    except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError) as blad:
        return _zobowiazanie_bez_kwoty(
            wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA, "Składki ZUS płatnika (DRA)", str(blad), zaplacono
        )
    nalezne = naleznosc.kwota
    return ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,
        nazwa="Składki ZUS płatnika (DRA)",
        kwota_tekst=f"{formatuj_kwote(nalezne)} zł",
        termin=uslugi_zus.termin_dra(cfg, okres).isoformat(),
        odbiorca=uslugi_podatki.ODBIORCA_ZUS,
        rachunek="",
        tytul_przelewu="",
        zaplacono_tekst=f"{formatuj_kwote(zaplacono)} zł",
        status=_status_zobowiazania(nalezne, zaplacono),
        kwota=nalezne,
        zaplacono=zaplacono,
        uwaga=naleznosc.uwaga,
    )


def _zobowiazanie_skladek_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    dzisiaj: date | None,
) -> ZobowiazanieDoZaplaty | None:
    """Składki ZUS jedynego właściciela z DRA za `okres`, gdy w tym miesiącu jest okres wspólnika. Kwota to IX.02
    minus składka zdrowotna JDG, która ma własną pozycję: w niej są składki z tytułu wybranego przy zbiegu, składki
    FP/FS i zdrowotna wspólnika. Bez okresu wspólnika pozycji nie ma. Odmowa DRA, np. zbieg bez wyboru tytułu,
    idzie do pozycji jako brak kwoty z tym samym powodem co w pliku."""
    # Import leniwy: `uslugi.zus` przez `uslugi.kpir` importuje ten moduł.
    from eliczydlo.uslugi import zus as uslugi_zus

    if not okres_wspolnika_w_miesiacu(conn, okres):
        return None
    # Płatnik z osobami zgłoszonymi: składki właściciela są w DRA płatnika (`_zobowiazania_platnika`). Druga pozycja
    # tej samej wpłaty podwajała „zarejestrowano” i zrywała „Do zapłaty razem”, bo nie miała kwoty.
    if place_kartoteka.czy_platnik_skladek(conn, okres):
        return None
    dzien = dzisiaj if dzisiaj is not None else date.today()
    zaplacono = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA, rok=int(okres[:4])
    ).get(okres, Decimal("0"))
    try:
        naleznosc = uslugi_zus.naleznosc_skladek_wlasciciela(cfg, conn, okres, dzien)
    except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError) as blad:
        return _zobowiazanie_bez_kwoty(
            wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA, "Składki ZUS właściciela (DRA)", str(blad), zaplacono
        )
    nalezne = naleznosc.kwota
    return ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,
        nazwa="Składki ZUS właściciela (DRA)",
        kwota_tekst=f"{formatuj_kwote(nalezne)} zł",
        termin=uslugi_zus.termin_dra(cfg, okres).isoformat(),
        odbiorca=uslugi_podatki.ODBIORCA_ZUS,
        rachunek="",
        tytul_przelewu="",
        zaplacono_tekst=f"{formatuj_kwote(zaplacono)} zł",
        status=_status_zobowiazania(nalezne, zaplacono),
        kwota=nalezne,
        zaplacono=zaplacono,
        uwaga=naleznosc.uwaga,
    )


def okres_wspolnika_w_miesiacu(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy okres wspólnika nachodzi na `okres` (RRRR-MM). Wspólnik to zawsze jedyny właściciel, więc brak
    właściciela albo wiele osób daje `False`, a odmowę niesie DRA."""
    return podatki_wspolnik.okres_nachodzacy_na_miesiac(
        conn, date(int(okres[:4]), int(okres[5:7]), 1)
    ) is not None


#: Okres ekranu płatności: `RRRR-MM` z miesiącem 01-12. `2026-3` nie wchodzi, bo
#: wyliczenie narastające buduje `2026-03` i nie znajduje wpisu o takim kluczu.
_OKRES_PLATNOSCI = re.compile(r"\d{4}-(0[1-9]|1[0-2])")

#: Nazwa pozycji składek społecznych właściciela JDG poza DRA: płatnik na rachunek składkowy ZUS, bez listy płac.
NAZWA_SKLADEK_SPOLECZNYCH_WLASCICIELA = "Składki społeczne właściciela"


def skladki_spoleczne_jdg_poza_dra(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> bool:
    """Czy właściciel JDG płaci za `okres` składki społeczne poza DRA. Tak, gdy działalność jest w formie JDG (nie
    księgi spółki i nie spółka cywilna), za ten miesiąc nie ma DRA płatnika (`uslugi.zus.dra_za_okres`: JDG z osobami
    ma ją także bez wypłaty, z blokiem właściciela) i nie ma okresu wspólnika. Spółka i wspólnik mają te składki
    w DRA, więc tu ich nie ma."""
    # Import leniwy: `uslugi.zus` przez `uslugi.kpir` importuje ten moduł.
    from eliczydlo.uslugi import zus as uslugi_zus

    if uslugi_spolka.jest_spolka_cywilna(cfg) or _prowadzi_ksiegi(cfg):
        return False
    return not okres_wspolnika_w_miesiacu(conn, okres) and not uslugi_zus.dra_za_okres(cfg, conn, okres)


def _zobowiazanie_skladek_spolecznych_jdg(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> ZobowiazanieDoZaplaty | None:
    """Składki społeczne właściciela JDG za `okres` poza DRA (`skladki_spoleczne_jdg_poza_dra`): kwota z trybu składek
    (`uslugi.zus.skladki_spoleczne_jdg_do_zaplaty`), termin jak DRA (20. dnia miesiąca następującego) i wpłata rodzaju
    `skladki_spoleczne_wlasciciela`. Miesiąc bez składek (zbieg, ulga na start) nie ma pozycji: zero nie jest zobowiązaniem.
    Kwoty, której kartoteka nie daje, to pozycja bez kwoty z powodem, a nie zero."""
    # Import leniwy: `uslugi.zus` przez `uslugi.kpir` importuje ten moduł.
    from eliczydlo.uslugi import zus as uslugi_zus

    # Po miesiącu zakończenia tytuł do ubezpieczenia ustał, więc pozycji nie ma także przy otwartym okresie.
    if _koniec_przed_okresem_albo_brak(cfg, conn, okres) is not None:
        return None
    if not skladki_spoleczne_jdg_poza_dra(cfg, conn, okres):
        return None
    zaplacono = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA, rok=int(okres[:4])
    ).get(okres, Decimal("0"))
    try:
        nalezne = uslugi_zus.skladki_spoleczne_jdg_do_zaplaty(cfg, conn, okres)
    except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError) as blad:
        return _zobowiazanie_bez_kwoty(
            wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA, NAZWA_SKLADEK_SPOLECZNYCH_WLASCICIELA, str(blad), zaplacono
        )
    if nalezne == 0 and zaplacono == 0:
        return None
    return ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        nazwa=NAZWA_SKLADEK_SPOLECZNYCH_WLASCICIELA,
        kwota_tekst=f"{formatuj_kwote(nalezne)} zł",
        termin=uslugi_zus.termin_dra(cfg, okres).isoformat(),
        odbiorca=uslugi_podatki.ODBIORCA_ZUS,
        rachunek="",
        tytul_przelewu="",
        zaplacono_tekst=f"{formatuj_kwote(zaplacono)} zł",
        status=_status_zobowiazania(nalezne, zaplacono),
        kwota=nalezne,
        zaplacono=zaplacono,
    )


def platnosci_miesiaca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    dzisiaj: date | None = None,
) -> PlatnosciMiesiaca:
    """Zestawia zobowiązania okresu (PIT-36L, składka zdrowotna, VAT) z
    wpłatami już zarejestrowanymi (ekran Płatności, krok 6).

    `odbiorca` PIT-36L i VAT (oba idą do urzędu skarbowego) liczy
    `uslugi.podatki.odbiorca_urzedu_skarbowego(cfg, conn, ...)` — JEDNA
    funkcja rozstrzygająca, wołana też przez `uslugi.podatki
    .dane_platnosci` (patrz jej docstring dla pełnej, trzypoziomowej
    precedencji: profil z nazwą i adresem -> kod z `config.toml` przez
    `podatki.urzedy.znajdz` -> odmowa, dwa różne komunikaty). Lokalna
    funkcja, która nie sięgałaby do profilu, i `dane_platnosci`, która
    odrzucałaby to, co profil niesie, dawałyby dwie różne odpowiedzi.

    `dzisiaj` (opcjonalny, domyślnie `date.today`) jest `data_
    wytworzenia` dla reguły dwupoziomowej art. 18/18a Ordynacji
    podatkowej (`podatki.profil.obowiazujacy_dla_okresu`) — dzień, w
    którym KTOŚ PATRZY na ten ekran, nie dzień okresu. Parametr jest
    keyword-only i opcjonalny celowo: funkcja miała już wołających w
    testach z trzema pozycyjnymi argumentami (`cfg, conn, okres`) —
    dodanie WYMAGANEGO czwartego złamałoby ich bez potrzeby, skoro
    „dziś” ma naturalną wartość domyślną, której PIT-36L/VAT/`dane_
    platnosci` nie mają (tam `dzisiaj` steruje też statusem „po
    terminie", więc musi być jawny).

    `rachunek` PIT-36L i VAT (oba idą na mikrorachunek podatkowy
    — ten sam numer dla obu,: „VAT […] ten sam
    mikrorachunek co PIT”) liczy od `podatki.mikrorachunek
    .numer_z_odstepami(nip)` — algorytm MF zweryfikowany NA ŻYWO (patrz
    docstring modułu), nie zgadywany. Składka zdrowotna idzie na
    ODRĘBNY rachunek SKŁADKOWY ZUS — nie urząd skarbowy — który ZUS
    przydziela indywidualnie i nie wynika z żadnego publicznego wzoru z
    NIP-u ani z wykazu urzędów skarbowych; `odbiorca` i `rachunek`
    składki zostają więc oba puste (liczenie/nazywanie ich byłoby
    zgadywaniem, którego program nie robi).

    `zablokowane`/`powod_blokady` czytają `bramka_miesiaca(...).krok5` (krok 5,
    Wysyłki) — NIE `kroki[5]` (krok 6, Płatności): `stan_miesiaca` nigdy
    nie ustawia krokowi 6 statusu „Zablokowane” (decyzja docstring
    `stan_miesiaca`: „popłata podatku jest faktem gospodarczym, wolno jej
    dokonać i zarejestrować przed złożeniem deklaracji”), a ekran mimo to
    pokazuje „Zablokowane” — to jest INFORMACYJNE echo blokady
    kroku Wysyłki, nie własna blokada Płatności. Kwoty i `tytul_przelewu`
    zostają zawsze policzone, niezależnie od tej flagi — nic tu nie wolno
    ukryć pod pretekstem blokady, zgodnie z tą samą decyzją.

    ## Gałąź spółki

    Wszystko, co powyżej dotyczy PIT-36L i składki zdrowotnej, jest
    zobowiązaniem OSOBY FIZYCZNEJ. Spółka z o.o. płaci zaliczkę CIT i VAT —
    `_platnosci_miesiaca_ksiegi` niżej. Spółka cywilna nie płaci PIT ani składki
    wspólników, więc zostaje jej VAT — `_platnosci_miesiaca_spolki_cywilnej`. Wspólne zostają trzy rzeczy i to
    nie przypadkiem: mikrorachunek podatkowy (ten sam numer dla CIT, PIT
    i VAT), `uslugi.podatki.odbiorca_urzedu_skarbowego` (ten sam urząd) i
    reguła terminu (`_termin_kolejnego_miesiaca`). Drugi zestaw tych
    trzech dało dwie odpowiedzi na jedno pytanie.

    ## Zobowiązania płatnika

    Zaliczka PIT-4 i składki ZUS płatnika (DRA) dochodzą w obu torach przez
    `_z_platnikiem`, nie przez gałęzie. Firma bez zatwierdzonej listy płac nie dostaje
    zaliczki PIT-4 ani PIT-8AR, a DRA spółki bez takiej listy też nie. Kod QR, podsumowanie, prognoza i zaległości biorą je z
    tej samej funkcji albo z tych samych reguł (`uslugi.zus.dra_za_okres`,
    `terminarz.model.termin_pit4`)."""
    zobowiazania = zobowiazania_miesiaca(cfg, conn, okres, dzisiaj=dzisiaj)
    krok5 = bramka_miesiaca(cfg, conn, okres).krok5
    return replace(
        zobowiazania,
        zablokowane=krok5.status == "Zablokowane",
        powod_blokady=krok5.powod_blokady,
    )


def zobowiazania_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, dzisiaj: date | None = None
) -> PlatnosciMiesiaca:
    """Zobowiązania okresu bez kroku 5 w jednym odczycie. Co liczy i dlaczego: przy `_zobowiazania_miesiaca_z_bazy`."""
    with odczyt.jeden_odczyt(conn):
        return _zobowiazania_miesiaca_z_bazy(cfg, conn, okres, dzisiaj=dzisiaj)


def _zobowiazania_miesiaca_z_bazy(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, dzisiaj: date | None
) -> PlatnosciMiesiaca:
    """Zobowiązania okresu i ich sumy BEZ kroku 5. `zablokowane` i `powod_blokady` zostają puste; ustawia je
    `platnosci_miesiaca` z `bramka_miesiaca`. Ta funkcja nie czyta bramki ani `stan_miesiaca`, bo krok 6 liczy swój
    status z tych pozycji (`_status_kroku_6`), a ekrany, które nie pokazują blokady wysyłki, biorą pozycje stąd.

    Odmowa przed wszystkim: okres inny niż RRRR-MM z miesiącem 01-12 nie dochodzi do żadnego podatku."""
    if _OKRES_PLATNOSCI.fullmatch(okres) is None:
        raise NieprawidloweDaneError(
            f"Okres „{okres}” nie jest okresem RRRR-MM z miesiącem 01-12, np. 2026-03.",
            kod="rozliczenie.okres",
        )
    if uslugi_spolka.jest_spolka_cywilna(cfg):
        bazowe = _platnosci_miesiaca_spolki_cywilnej(cfg, conn, okres, dzisiaj=dzisiaj)
    elif _prowadzi_ksiegi(cfg):
        bazowe = _platnosci_miesiaca_ksiegi(cfg, conn, okres, dzisiaj=dzisiaj)
    else:
        bazowe = _platnosci_miesiaca_jdg(cfg, conn, okres, dzisiaj=dzisiaj)
    return _z_platnikiem(cfg, conn, okres, dzisiaj, bazowe)


def _status_kroku_6(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> Status:
    """Krok 6 „Zakończone” dopiero, gdy każde zobowiązanie okresu jest zapłacone co najmniej w
    należnej kwocie. Wpłata za inny okres, wpłata z innego roku kalendarzowego i wpłata samego
    rodzaju bez kwoty niczego nie zamykają: liczy się `zaplacono` pozycji, czyli to, co ekran Płatności pokazuje jako zapłacone. Pozycja bez
    kwoty (odmowa wyliczenia) daje „Oczekuje”, bo nie wiadomo, ile zapłacić. Brak pozycji, czyli nic
    nie należy w tym miesiącu, to „Zakończone”. Błąd domenowy wyliczenia też daje „Oczekuje” i nie
    przerywa stanu miesiąca, bo stan jest czytany przy zamknięciu i wysyłce."""
    try:
        pozycje = zobowiazania_miesiaca(cfg, conn, okres).pozycje
    except BladProgramuError:
        return "Oczekuje"
    zaplacone = all(
        p.kwota is not None and p.zaplacono is not None and p.zaplacono >= p.kwota for p in pozycje
    )
    return "Zakończone" if zaplacone else "Oczekuje"


def _dane_pit_lub_powod(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[uslugi_podatki.DaneZaliczki | None, str]:
    """Wyliczenie PIT za `okres` raz na blok `jeden_odczyt`: krok 4, krok 6 i karty biorą ten sam wynik."""
    return odczyt.raz(
        ("_dane_pit_lub_powod", id(conn), id(cfg), okres),
        lambda: _dane_pit_lub_powod_z_bazy(cfg, conn, okres),
    )


def _dane_pit_lub_powod_z_bazy(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[uslugi_podatki.DaneZaliczki | None, str]:
    """`(dane, "")` albo `(None, powód)` — wyliczenie PIT-36L i składki zdrowotnej JDG.

    Wyliczenie narastające sięga od początku roku (albo działalności), więc jeden brak
    w kartotece, np. właściciel bez okresu ubezpieczenia od stycznia, odmawia tych dwóch
    pozycji. Odmowy są domenowe i nazwane (`podatki.brak_okresu_ubezpieczenia`,
    `podatki.brak_stawek_dla_roku`, `kpir.rok_niekompletny` i inne), więc powód idzie do
    pozycji, a nie na zewnątrz: wyjątek przepuszczony wyżej zabrałby krok 6 razem z VAT
    i zobowiązaniami płatnika, które liczą się z innych danych."""
    try:
        return uslugi_podatki.dane_zaliczki(cfg, conn, okres), ""
    except (PodatkiError, NieprawidloweDaneError, KpirError) as blad:
        return None, str(blad)


def _zobowiazanie_bez_kwoty(
    rodzaj: str, nazwa: str, powod: str, zaplacono: Decimal, *, kwartalna: bool = False
) -> ZobowiazanieDoZaplaty:
    """Pozycja, której kwoty program nie umie policzyć: kwota „—”, bez terminu, odbiorcy
    i przelewu. Powód idzie do `nazwy` (ekran kroku 6) i do `powod_braku_kwoty` (kod QR).
    Zero byłoby twierdzeniem, że nic nie jest należne."""
    return ZobowiazanieDoZaplaty(
        rodzaj=rodzaj,
        nazwa=f"{nazwa} — {powod}",
        kwota_tekst=_KWOTA_NIEZNANA,
        termin="",
        odbiorca="",
        rachunek="",
        tytul_przelewu="",
        zaplacono_tekst=f"{formatuj_kwote(zaplacono)} zł",
        status="nieoplacone",
        zaplacono=zaplacono,
        powod_braku_kwoty=powod,
        kwartalna=kwartalna,
    )


def _tytul_zaliczki_pit(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, nip: str) -> str:
    """Tytuł zaliczki PIT z tego samego symbolu, co kod QR (`uslugi.podatki
    .symbol_zaliczki_pit`), więc ekran i przelew nie rozjadą się. Bez profilu albo
    z formą spoza wykazu symbolu nie ma: tytuł zostaje pusty, a nie zgadywany, i kod QR
    tej pozycji odmawia tym samym powodem."""
    try:
        return uslugi_podatki.tytul_zaliczki_pit(cfg, conn, okres, nip)
    except PodatkiError:
        return ""


def _forma_ryczalt_okresu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> bool:
    """Czy okres płaci na ryczałcie: forma z profilu obowiązującego pierwszego dnia okresu
    (od startu działalności). Brak profilu daje `False`, więc krok 6 zostaje przy PIT-36L i jego
    odmowie, bez zgadywania formy."""
    dzien = podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia)
    try:
        return podatki_profil.obowiazujacy(conn, dzien).forma_opodatkowania == "ryczalt"
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_profilu":
            raise
        return False


def _wplacono_zaliczke_ryczaltu(conn: sqlite3.Connection, okres: str) -> Decimal:
    """Ile zapłacono zaliczki ryczałtu (rodzaj PPE) za `okres`. Przy wpłatach kwartalnych wpłata to jeden wpis
    na dowolny miesiąc kwartału (`podatki.wplaty`), a zaliczka należy się za cały kwartał, więc suma idzie po
    trzech miesiącach kwartału. Wołać tylko dla okresów na ryczałcie (`wplaty_kwartalne` wymaga formy ryczałtu)."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    sumy = wplaty.sumy_po_okresach(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU, rok=rok)
    if not uslugi_ryczalt.wplaty_kwartalne(conn, miesiac=okres):
        return sumy.get(okres, Decimal("0"))
    pierwszy = (miesiac - 1) // 3 * 3 + 1
    return sum(
        (sumy.get(f"{rok}-{m:02d}", Decimal("0")) for m in range(pierwszy, pierwszy + 3)), Decimal("0")
    )


def _zaliczka_ryczaltu_kroku6(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    termin: str,
    odbiorca: str,
    rachunek: str,
) -> ZobowiazanieDoZaplaty | None:
    """Zaliczka ryczałtu za `okres` w kroku 6 (art. 21 ust. 1, symbol PPE).

    Przy wpłatach miesięcznych to zaliczka miesiąca. Przy wpłatach kwartalnych (art. 21 ust. 1a) zobowiązanie
    ma tylko miesiąc 3 kwartału i niesie kwotę, termin i tytuł całego kwartału. Miesiące 1 i 2 nie mają
    pozycji (`None`), bo wtedy nic nie jest należne. Kwotę liczy ta sama usługa co `ryczalt zaliczka` i
    `ryczalt zaliczka-kwartalna`. Odmowa idzie do pozycji z powodem, a nie zastępuje kwoty zerem."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    zaplacono = _wplacono_zaliczke_ryczaltu(conn, okres)
    if uslugi_ryczalt.wplaty_kwartalne(conn, miesiac=okres):
        if miesiac % 3 != 0:
            return None
        nazwa = "Zaliczka ryczałtu za kwartał (PIT-28)"
        try:
            kwartalna = uslugi_ryczalt.zaliczka_kwartalna(
                cfg, conn, rok=rok, kwartal=miesiac // 3, kurs_euro=None
            )
        except (PodatkiError, NieprawidloweDaneError, KpirError) as blad:
            return _zobowiazanie_bez_kwoty(
                wplaty.RODZAJ_ZALICZKA_RYCZALTU, nazwa, str(blad), zaplacono, kwartalna=True
            )
        return ZobowiazanieDoZaplaty(
            rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU,
            nazwa=nazwa,
            kwota_tekst=f"{formatuj_kwote(kwartalna.zaliczka)} zł",
            termin=kwartalna.termin.isoformat(),
            odbiorca=odbiorca,
            rachunek=rachunek,
            tytul_przelewu=kwartalna.tytul_przelewu,
            zaplacono_tekst=f"{formatuj_kwote(zaplacono)} zł",
            status=_status_zobowiazania(kwartalna.zaliczka, zaplacono),
            kwota=kwartalna.zaliczka,
            zaplacono=zaplacono,
            kwartalna=True,
        )
    nazwa = "Zaliczka ryczałtu (PIT-28)"
    try:
        zaliczka = uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac=okres)
    except (PodatkiError, NieprawidloweDaneError, KpirError) as blad:
        return _zobowiazanie_bez_kwoty(wplaty.RODZAJ_ZALICZKA_RYCZALTU, nazwa, str(blad), zaplacono)
    return ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU,
        nazwa=nazwa,
        kwota_tekst=f"{formatuj_kwote(zaliczka.zaliczka)} zł",
        termin=termin,
        odbiorca=odbiorca,
        rachunek=rachunek,
        tytul_przelewu=podatki_mikrorachunek.tytul_przelewu(
            podatki_mikrorachunek.SYMBOL_ZALICZKA_RYCZALTU, rok=rok, miesiac=miesiac, nip=cfg.firma_nip
        ),
        zaplacono_tekst=f"{formatuj_kwote(zaplacono)} zł",
        status=_status_zobowiazania(zaliczka.zaliczka, zaplacono),
        kwota=zaliczka.zaliczka,
        zaplacono=zaplacono,
    )


def _zaliczka_pit_kwartalu_po_zakonczeniu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    koniec: date,
    *,
    termin: str,
    odbiorca: str,
    rachunek: str,
    wplacono: Decimal,
) -> ZobowiazanieDoZaplaty:
    """Zaliczka PIT (skala albo liniowy) za kwartał w miesiącu 3 kwartału po zakończeniu działalności
    (art. 44 ust. 3g-3h). Kwota to podatek narastająco do miesiąca zakończenia minus zaliczki należne wcześniej, bo
    silnik za miesiąc 3 odmawia. Termin i tytuł zostają jak w miesiącu 3 zwykłego kwartału. Odmowa silnika to
    pozycja bez kwoty z powodem."""
    miesiac_konca = koniec.strftime("%Y-%m")
    nazwa, _ = uslugi_podatki.nazwa_i_symbol_zaliczki_pit(cfg, conn, miesiac_konca, sp_cywilna=False)
    dane, powod = _dane_pit_lub_powod(cfg, conn, miesiac_konca)
    if dane is None:
        return _zobowiazanie_bez_kwoty(wplaty.RODZAJ_ZALICZKA_PIT, nazwa, powod, wplacono, kwartalna=True)
    kwota = uslugi_podatki.zaliczka_kwartalu_po_zakonczeniu(dane.wynik)
    return ZobowiazanieDoZaplaty(
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        nazwa=nazwa,
        kwota_tekst=f"{formatuj_kwote(kwota)} zł",
        termin=termin,
        odbiorca=odbiorca,
        rachunek=rachunek,
        tytul_przelewu=_tytul_zaliczki_pit(cfg, conn, okres, cfg.firma_nip),
        zaplacono_tekst=f"{formatuj_kwote(wplacono)} zł",
        status=_status_zobowiazania(kwota, wplacono),
        kwota=kwota,
        zaplacono=wplacono,
        kwartalna=True,
    )


def _zdanie_po_zakonczeniu(
    okres: str, koniec: date | None, *, kwartal_zaliczki: bool
) -> tuple[str, ...]:
    """Zdanie informacyjne za miesiąc po końcu działalności. Miesiąc 3 kwartału z zaliczką mówi tylko o składce,
    bo zaliczka za kwartał jest w pozycji. Pozostałe miesiące po końcu nie mają ani PIT, ani składki."""
    if koniec is None:
        return ()
    if kwartal_zaliczki:
        return (tekst_skladki_po_zakonczeniu(koniec, okres),)
    return (tekst_po_zakonczeniu(koniec, okres),)


def _skladka_zdrowotna_jdg(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    dzien: date,
    skladka_pit: Decimal | None,
    powod_pit: str,
) -> tuple[Decimal | None, str]:
    """Kwota składki zdrowotnej właściciela JDG w płatnościach i powód, gdy kwoty nie ma.

    Gdy w miesiącu jest DRA płatnika, kwota idzie z DRA: ta sama składka jest odejmowana od
    IX.02 (`uslugi.zus.kwota_dra_do_zaplaty`), więc pozycja i DRA sumują się do IX.02 także przy
    ryczałcie i przy odmowie PIT-36L. Bez DRA na ryczałcie kwota to składka z ewidencji ryczałtu
    (`uslugi.ryczalt.skladka_zdrowotna_miesiaca`, art. 81 ust. 2f), bo ryczałt nie ma PIT-36L. Bez DRA
    na skali i liniowym kwota to wyliczenie PIT, jak dotąd; bez wyliczenia kwoty nie ma, a powód to odmowa PIT."""
    # Import leniwy: `uslugi.zus` przez `uslugi.kpir` importuje ten moduł.
    from eliczydlo.uslugi import zus as uslugi_zus

    if uslugi_zus.dra_za_okres(cfg, conn, okres):
        try:
            return uslugi_zus.skladka_zdrowotna_wlasciciela_w_dra(cfg, conn, okres, dzien), ""
        except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError) as blad:
            return None, str(blad)
    if _forma_ryczalt_okresu(cfg, conn, okres):
        try:
            return uslugi_ryczalt.skladka_zdrowotna_miesiaca(conn, miesiac=okres).skladka, ""
        except (NieprawidloweDaneError, KpirError, PodatkiError) as blad:
            return None, str(blad)
    if skladka_pit is None:
        return None, powod_pit
    return skladka_pit, ""


def _informacja_ryczaltu_kwartalnej(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> tuple[str, ...]:
    """Zdanie informacyjne dla ryczałtu płaconego kwartalnie w miesiącu 1 i 2 kwartału: tego miesiąca nie ma
    zobowiązania, a kwotę, termin i tytuł kwartału pokazuje pozycja miesiąca 3 (art. 21 ust. 1a)."""
    miesiac = int(okres[5:7])
    if miesiac % 3 == 0 or not _forma_ryczalt_okresu(cfg, conn, okres):
        return ()
    if not uslugi_ryczalt.wplaty_kwartalne(conn, miesiac=okres):
        return ()
    koniec = (miesiac - 1) // 3 * 3 + 3
    return (f"Zaliczkę ryczałtu wpłaca się za kwartał: kwotę, termin i tytuł pokazuje pozycja miesiąca {koniec}.",)


def _platnosci_miesiaca_jdg(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    dzisiaj: date | None,
) -> PlatnosciMiesiaca:
    """Krok 6 JDG: PIT-36L, składka zdrowotna, składki społeczne właściciela poza DRA i VAT. Zobowiązania płatnika dokładają
    `_z_platnikiem` w `platnosci_miesiaca`, tu ich nie ma.

    Odmowa wyliczenia PIT (`_dane_pit_lub_powod`) zostaje przy pozycji PIT-36L. Składka zdrowotna
    płatnika bierze kwotę z DRA (`_skladka_zdrowotna_jdg`), więc odmowa PIT jej nie zabiera. VAT liczy się
    z rejestru i profilu, więc nie przepada razem z PIT."""
    rok = int(okres[:4])
    miesiac = int(okres[5:7])
    koniec_dzialalnosci = _koniec_przed_okresem_albo_brak(cfg, conn, okres)
    # Miesiąc 3 kwartału po końcu niesie zaliczkę za kwartał (PIT albo ryczałt), więc nie jest „nie dotyczy”.
    kwartal_pit = (
        uslugi_podatki.pit_kwartal_po_zakonczeniu(cfg, conn, okres) if koniec_dzialalnosci is not None else None
    )
    kwartal_ryczalt = (
        kwartal_ryczaltu_po_zakonczeniu(cfg, conn, okres) if koniec_dzialalnosci is not None else None
    )
    kwartal_zaliczki = kwartal_pit is not None or kwartal_ryczalt is not None
    if koniec_dzialalnosci is None:
        dane, powod_pit = _dane_pit_lub_powod(cfg, conn, okres)
    else:
        # Po końcu działalności PIT nie ma wyliczenia za ten miesiąc, więc nie wołamy silnika. Zaliczkę za kwartał
        # liczy `_zaliczka_pit_kwartalu_po_zakonczeniu` z miesiąca zakończenia.
        dane, powod_pit = None, ""
    wynik = dane.wynik if dane is not None else None
    nip = cfg.firma_nip
    rzymski = _RZYMSKIE_MIESIACE[miesiac]

    try:
        mikrorachunek = podatki_mikrorachunek.numer_z_odstepami(nip)
    except NieprawidloweDaneError:
        # `cfg.firma_nip` powinien być zawsze 10-cyfrowym NIP-em (walidacja
        # przy wczytaniu konfiguracji) — ta gałąź jest obroną w głąb, nie
        # oczekiwanym stanem: pusty `rachunek` zamiast zepsutego numeru,
        # nigdy odwrotnie.
        mikrorachunek = ""

    # Policzony RAZ, nie osobno dla PIT i VAT — ten sam odbiorca dla obu
    # (oba idą do tego samego urzędu skarbowego), dokładnie ta sama
    # zasada co przy `mikrorachunek` wyżej (jeden numer dla obu).
    dzien_wytworzenia = dzisiaj if dzisiaj is not None else date.today()
    pierwszy_dzien_okresu = podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia)
    ostatni_dzien_okresu = date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])
    odbiorca_urzedu = uslugi_podatki.odbiorca_urzedu_skarbowego(
        cfg,
        conn,
        pierwszy_dzien_okresu=pierwszy_dzien_okresu,
        ostatni_dzien_okresu=ostatni_dzien_okresu,
        data_wytworzenia=dzien_wytworzenia,
    )

    termin_pit_zus = _termin_kolejnego_miesiaca(rok, miesiac, 20).isoformat()
    termin_vat = _termin_kolejnego_miesiaca(rok, miesiac, 25).isoformat()

    ryczalt = _forma_ryczalt_okresu(cfg, conn, okres)
    # Wpłaty ryczałtu są rodzaju PPE, nie PIT-36L: suma musi czytać ten rodzaj, inaczej zapłacona
    # zaliczka nie trafia do „Zarejestrowano”.
    wplacono_pit = (
        _wplacono_zaliczke_ryczaltu(conn, okres)
        if ryczalt
        else wplaty.sumy_po_okresach(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, rok=rok).get(okres, Decimal("0"))
    )
    nazwa_pit, _ = uslugi_podatki.nazwa_i_symbol_zaliczki_pit(cfg, conn, okres, sp_cywilna=False)
    kwartalna_pit = (
        zaliczki_sposob.sposob_za_okres(conn, okres, cfg.data_rozpoczecia) == zaliczki_sposob.SPOSOB_KWARTALNE
    )
    pit: ZobowiazanieDoZaplaty | None
    if koniec_dzialalnosci is not None and not kwartal_zaliczki:
        # Po końcu działalności pozycji PIT za ten miesiąc nie ma: suma czyta brak pozycji jako zero,
        # a zdanie „nie dotyczy” idzie do `informacje`.
        pit = None
    elif kwartal_pit is not None and koniec_dzialalnosci is not None:
        pit = _zaliczka_pit_kwartalu_po_zakonczeniu(
            cfg,
            conn,
            okres,
            koniec_dzialalnosci,
            termin=termin_pit_zus,
            odbiorca=odbiorca_urzedu,
            rachunek=mikrorachunek,
            wplacono=wplacono_pit,
        )
    elif ryczalt:
        pit = _zaliczka_ryczaltu_kroku6(
            cfg, conn, okres, termin=termin_pit_zus, odbiorca=odbiorca_urzedu, rachunek=mikrorachunek
        )
    elif wynik is None:
        pit = _zobowiazanie_bez_kwoty(
            wplaty.RODZAJ_ZALICZKA_PIT, nazwa_pit, powod_pit, wplacono_pit, kwartalna=kwartalna_pit
        )
    else:
        pit = ZobowiazanieDoZaplaty(
            rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
            nazwa=nazwa_pit,
            kwota_tekst=f"{formatuj_kwote(wynik.zaliczka_biezaca)} zł",
            termin=termin_pit_zus,
            odbiorca=odbiorca_urzedu,
            rachunek=mikrorachunek,
            tytul_przelewu=_tytul_zaliczki_pit(cfg, conn, okres, nip),
            zaplacono_tekst=f"{formatuj_kwote(wplacono_pit)} zł",
            status=_status_zobowiazania(wynik.zaliczka_biezaca, wplacono_pit),
            kwota=wynik.zaliczka_biezaca,
            zaplacono=wplacono_pit,
            kwartalna=kwartalna_pit,
        )

    wplacono_skladka = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=rok
    ).get(okres, Decimal("0"))
    if koniec_dzialalnosci is None:
        skladka_kwota, powod_skladki = _skladka_zdrowotna_jdg(
            cfg,
            conn,
            okres,
            dzien_wytworzenia,
            wynik.skladka_zdrowotna if wynik is not None else None,
            powod_pit,
        )
    else:
        # Po końcu działalności składki właściciela za ten miesiąc nie ma: zero w sumach, bez pozycji.
        skladka_kwota, powod_skladki = Decimal("0"), ""
    skladka: ZobowiazanieDoZaplaty | None
    if koniec_dzialalnosci is not None:
        skladka = None
    elif skladka_kwota is None:
        skladka = _zobowiazanie_bez_kwoty(
            wplaty.RODZAJ_SKLADKA_ZDROWOTNA, "Składka zdrowotna", powod_skladki, wplacono_skladka
        )
    else:
        skladka = ZobowiazanieDoZaplaty(
            rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
            nazwa="Składka zdrowotna",
            kwota_tekst=f"{formatuj_kwote(skladka_kwota)} zł",
            termin=termin_pit_zus,
            odbiorca="",
            rachunek="",
            tytul_przelewu=f"Składka zdrowotna {rzymski} {rok}, NIP {nip}",
            zaplacono_tekst=f"{formatuj_kwote(wplacono_skladka)} zł",
            status=_status_zobowiazania(skladka_kwota, wplacono_skladka),
            kwota=skladka_kwota,
            zaplacono=wplacono_skladka,
        )

    # VAT: kwota i tytuł wg metody podatnika — te same funkcje, co krok 4
    # i krok 6 spółki (`_zobowiazanie_vat` → `_kwoty_vat_wg_metody` +
    # `_tytul_przelewu_vat`), nie druga niezależna suma. `wplacono_vat` czyta
    # realnie zaewidencjonowane wpłaty rodzaju 'vat' — migracja 0029
    # dopuściła ten rodzaj w schemacie, więc zero już nie jest faktem
    # o bazie, tylko sumą, którą trzeba policzyć jak pozostałe wpłaty.
    wplacono_vat = wplaty.sumy_po_okresach(conn, rodzaj=wplaty.RODZAJ_VAT, rok=rok).get(
        okres, Decimal("0")
    )
    vat = _zobowiazanie_vat(
        conn,
        cfg,
        okres,
        nip=nip,
        termin=termin_vat,
        odbiorca=odbiorca_urzedu,
        rachunek=mikrorachunek,
        wplacono=wplacono_vat,
    )

    # Składki ZUS właściciela z DRA, gdy w miesiącu jest okres wspólnika: ta sama kwota co IX.02 pliku.
    zus = _zobowiazanie_skladek_wspolnika(cfg, conn, okres, dzisiaj)
    kwota_zus = zus.kwota if zus is not None else Decimal("0")
    wplacono_zus = zus.zaplacono if zus is not None and zus.zaplacono is not None else Decimal("0")
    # Składki społeczne właściciela JDG poza DRA: w DRA ich nie ma, więc nie wchodzą tu podwójnie.
    spolecznie = _zobowiazanie_skladek_spolecznych_jdg(cfg, conn, okres)
    kwota_spolecznie = spolecznie.kwota if spolecznie is not None else Decimal("0")
    wplacono_spolecznie = (
        spolecznie.zaplacono if spolecznie is not None and spolecznie.zaplacono is not None else Decimal("0")
    )

    # Sumy: kwartalnik poza miesiącem 3 kwartału wnosi zero (vat=None),
    # kwota VAT nieznana unieważnia sumę i „pozostało” (myślnik), jak w
    # kroku 6 spółki.
    razem: Decimal | None = None
    pozostalo: Decimal | None = None
    kwota_vat = vat.kwota if vat is not None else Decimal("0")
    # Sumy czytają kwotę PIT-u z jego pozycji (PIT-36L albo zaliczka ryczałtu), a nie z wyniku PIT-36L,
    # którego ryczałt nie ma.
    pit_kwota: Decimal | None = pit.kwota if pit is not None else Decimal("0")
    if (
        pit_kwota is None
        or skladka_kwota is None
        or kwota_vat is None
        or kwota_zus is None
        or kwota_spolecznie is None
    ):
        razem_tekst = _KWOTA_NIEZNANA
        pozostalo_tekst = _KWOTA_NIEZNANA
    else:
        razem = pit_kwota + skladka_kwota + kwota_vat + kwota_zus + kwota_spolecznie
        pozostalo = (
            max(pit_kwota - wplacono_pit, Decimal("0"))
            + max(skladka_kwota - wplacono_skladka, Decimal("0"))
            + max(kwota_vat - wplacono_vat, Decimal("0"))
            + max(kwota_zus - wplacono_zus, Decimal("0"))
            + max(kwota_spolecznie - wplacono_spolecznie, Decimal("0"))
        )
        razem_tekst = f"{formatuj_kwote(razem)} zł"
        pozostalo_tekst = f"{formatuj_kwote(pozostalo)} zł"
    zarejestrowano = wplacono_pit + wplacono_skladka + wplacono_vat + wplacono_zus + wplacono_spolecznie

    return PlatnosciMiesiaca(
        okres=okres,
        pozycje=tuple(p for p in (pit, skladka, zus, spolecznie, vat) if p is not None),
        razem_tekst=razem_tekst,
        zarejestrowano_tekst=f"{formatuj_kwote(zarejestrowano)} zł",
        pozostalo_tekst=pozostalo_tekst,
        zablokowane=False,
        powod_blokady="",
        razem=razem,
        zarejestrowano=zarejestrowano,
        pozostalo=pozostalo,
        informacje=(
            _zdanie_po_zakonczeniu(okres, koniec_dzialalnosci, kwartal_zaliczki=kwartal_zaliczki)
            + _informacja_vat(conn, cfg, okres)
            + _informacja_ryczaltu_kwartalnej(cfg, conn, okres)
            # Dopłata roczna, której nie ma w kwocie składek właściciela (ryczałt bez rocznego rozliczenia).
            + ((zus.uwaga,) if zus is not None and zus.uwaga else ())
        ),
    )


# ---: Rozliczenie miesiąca > Zamknięcie (krok 7 z 7) -------
#
# Ostatni z
# pięciu ekranów procesu i drugi mutujący (pierwszy: krok 3, `oznacz_
# kontrole_zakonczona` wyżej). Wszystko poniżej jest CZYSTYM ODCZYTEM —
# mutacja zamknięcia zostaje tam, gdzie była: `uslugi.kpir.zamknij_
# miesiac_i_eksportuj`.


#: Nazwy trzech kwot podsumowania, w kolejności z ekranu Zamknięcie. Muszą się
#: zgadzać z `PozycjaWyliczenia.nazwa`, które produkuje `wyliczenia_
#: miesiaca` — stan 9 podstawia pod te same nazwy „—”, więc bez jednej
#: wspólnej listy dwa stany TEGO SAMEGO ekranu miałyby dwie różne listy
#: nazw i tabela zmieniałaby wiersze przy przełączeniu roku. Pierwsza nazwa to zaliczka PIT z formy profilu za okres
#: (PIT-36L albo PIT-36; bez formy z zaliczką PIT: „Zaliczka PIT”), tak jak w wierszu wyliczenia.
def _nazwy_kwot_zamkniecia(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> tuple[str, ...]:
    nazwa_pit, _ = uslugi_podatki.nazwa_i_symbol_zaliczki_pit(cfg, conn, okres, sp_cywilna=False)
    return (nazwa_pit, "Składka zdrowotna", "VAT")

#: To samo dla toru ksiąg rachunkowych — dwie pozycje, bo spółka nie
#: płaci ani PIT-36L, ani składki zdrowotnej przedsiębiorcy. Trzeci
#: wiersz z myślnikiem udawałby, że kwota istnieje, tylko nie została
#: policzona.
_NAZWY_KWOT_ZAMKNIECIA_KSIEGI: tuple[str, ...] = ("Zaliczka CIT", "VAT")

#: Kwota, której program nie umie policzyć. NIGDY „0,00 zł”: podsumowanie
#: kwot w stanie 9 pokazuje „—”, nigdy zera.
#: Zero jest twierdzeniem („nic nie należne”), myślnik jest brakiem
#: wiedzy, a to są dwie różne odpowiedzi.
_KWOTA_NIEZNANA = "—"


@dataclass(frozen=True)
class Artefakt:
    """Jeden plik, który proces miesiąca po sobie zostawia — wiersz
    panelu „Wygenerowane artefakty” na ekranie Zamknięcie.

    `format` niesie PRAWDZIWY format pliku. Program nie ma generatora
    PDF w żadnej postaci, a
    `kpir.eksport.eksportuj_kpir` pisze CSV. Napis „PDF” przy pliku
    `.csv` byłby drobnym kłamstwem, po którym właściciel szuka na dysku
    pliku, którego nie ma.

    `gotowy` mówi WYŁĄCZNIE, czy plik istnieje na dysku w chwili
    odczytu. Rozmiaru ani daty modyfikacji ten typ nie niesie: data
    pliku nie jest datą czynności księgowej, a napis w rodzaju
    „dziś, 08:45” musiałby być zmyślony."""

    nazwa: str
    format: str
    sciezka: str
    gotowy: bool


@dataclass(frozen=True)
class PodsumowanieZamkniecia:
    """Model widoku ekranu „Rozliczenie miesiąca > Zamknięcie” (krok 7)
    — komplet jednym odczytem, wzorem `WyliczeniaMiesiaca`
    i `PlatnosciMiesiaca` wyżej.

    Pola z opisem stanu kopii zapasowej tu nie ma — patrz `podsumowanie_
    zamkniecia` niżej, akapit `BRAK W PROGRAMIE:`."""

    okres: str
    #: Okres obrotowy, do którego miesiąc należy — `None` i pusty napis w
    #: torze KPiR, gdzie jednostką zamknięcia jest MIESIĄC. Dla spółki
    #: jednostką zamknięcia jest OKRES (ustawa o rachunkowości, art. 12
    #: ust. 2; pieczęć z migracji 0036), a miesiąc domyka się miękko —
    #: Bez tych dwóch pól ekran kroku 7 spółki mówiłby o
    #: „zamknięciu miesiąca", czyli o czynności, której w jej torze nie ma.
    okres_obrotowy_id: int | None
    okres_obrotowy_nazwa: str
    #: Te same siedem pozycji co pasek chevronów — `StanRozliczenia
    #: .kroki` bez zmiany kształtu. Ekran nie liczy statusu sam.
    lista_kontrolna: tuple[StanKroku, ...]
    #: (nazwa, kwota jako napis). W stanie 9 kwotą jest `_KWOTA_NIEZNANA`.
    kwoty: tuple[tuple[str, str], ...]
    razem_tekst: str
    artefakty: tuple[Artefakt, ...]
    #: `zamkniecie_miesiaca.suma_kontrolna_kpir` (napis
    #: `przychod=…;koszty=…`) dla miesiąca ZAMKNIĘTEGO, pusty napis dla
    #: otwartego — miesiąc niezamknięty sumy kontrolnej po prostu nie ma.
    suma_kontrolna: str
    wersja_regul: str
    mozna_zamknac: bool
    #: Puste dokładnie wtedy, gdy `mozna_zamknac`.
    powod_odmowy: str
    zamkniety: bool
    #: `zamkniecie_miesiaca.zamknieto_ts`; pusty dla miesiąca otwartego.
    zamknieto_ts: str
    poza_zakresem_ksiegi: bool
    #: Brak choćby jednego wpisu KPiR w okresie (stan 3, „pusty
    #: pierwotny”). Zamknięcie pustego miesiąca jest technicznie możliwe
    #: — ekran ma o tym powiedzieć, nie odmówić.
    pusty: bool
    #: Pas ostrzegawczy stanu 9; pusty, gdy stawki na rok są zakodowane.
    ostrzezenie_regul: str
    #: Kwoty z `kwoty` i `razem_tekst` jako `Decimal` (ta sama kolejność;
    #: `None` = kwota nieznana, „—”). Ekran WWW formatuje je sam, a gdy
    #: wartości nie ma, zostawia napis usługi — nieznane nie staje się zerem.
    kwoty_dec: tuple[Decimal | None, ...] = ()
    razem: Decimal | None = None
    #: Furtka „Domknij mimo ostrzeżeń”: blokady są, a WSZYSTKIE są obchodzalne. Obliczona tutaj, bo
    #: ekran nie sprawdza obchodzalności sam. `problemy_obchodzalne` to te blokady; pusta, gdy furtki nie ma.
    furtka: bool = False
    problemy_obchodzalne: tuple[Problem, ...] = ()
    #: Zdanie dla pustego miesiąca (stan 3): dla ryczałtu o ewidencji przychodów, dla ksiąg o wpisach KPiR.
    powod_pustego: str = ""


def _katalog_konfiguracji(cfg: Konfiguracja, klucz: str) -> Path | None:
    """Katalog z `[sciezki]` albo `None`, gdy klucza w `config.toml` nie
    ma.

    `Konfiguracja.sciezka` podnosi `KeyError` dla nieznanego klucza (poza
    `xsd`, który ma wartość domyślną) — a brak wpisu `biezace` jest
    brakiem KONFIGURACJI, czyli stanem 9, nie awarią odczytu (stan 5).
    Wyjątek przepuszczony wyżej zabrałby właścicielowi cały ekran razem z
    listą kontrolną, zamiast jednego wiersza tabeli artefaktów."""
    try:
        return cfg.sciezka(klucz)
    except KeyError:
        return None


def _artefakt(nazwa: str, format_pliku: str, sciezka: Path | None) -> Artefakt:
    if sciezka is None:
        return Artefakt(nazwa=nazwa, format=format_pliku, sciezka="", gotowy=False)
    return Artefakt(
        nazwa=nazwa,
        format=format_pliku,
        sciezka=str(sciezka),
        gotowy=sciezka.is_file(),
    )


def _sciezka_jpk(
    conn: sqlite3.Connection,
    okres: str,
    *,
    kwartalna: bool | None,
    rok: int,
    biezace: Path | None,
) -> Path | None:
    """Gdzie leży (albo miałby leżeć) XML deklaracji miesiąca — V7M albo
    V7K wg metody podatnika.

    Pierwszeństwo ma ścieżka Z BAZY: to ona mówi, gdzie plik naprawdę
    powstał, także wtedy, gdy `config.toml` wskazywał wtedy inny katalog.
    Konwencja nazwy jest dopiero drugim strzałem, dla okresu bez wiersza
    deklaracji — i tylko gdy metoda jest ZNANA, bo nazwa pliku zawiera
    rodzaj formularza (`JPK_V7M_...` albo `JPK_V7K_...`); przy metodzie
    nieustalonej konwencja byłaby zgadywaniem, więc nie ma ścieżki.
    Przy metodzie nieustalonej baza i tak odpowie, gdy plik był
    generowany — pytamy wtedy obie tabele (`kwartalna is None` nie
    wybiera, tylko szuka dowodu w obu)."""
    poprzednie_row_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        tabele = (
            ("jpk_v7k_deklaracja",)
            if kwartalna is True
            else ("jpk_v7m_deklaracja",)
            if kwartalna is False
            else ("jpk_v7m_deklaracja", "jpk_v7k_deklaracja")
        )
        wiersz = None
        for tabela in tabele:
            wiersz = conn.execute(
                f"SELECT sciezka_xml FROM {tabela} WHERE okres = ?", (okres,)
            ).fetchone()
            if wiersz is not None and wiersz["sciezka_xml"]:
                return Path(str(wiersz["sciezka_xml"]))
    finally:
        conn.row_factory = poprzednie_row_factory

    if kwartalna is None or biezace is None:
        return None
    rodzaj = "JPK_V7K" if kwartalna else "JPK_V7M"
    return biezace / str(rok) / "jpk" / f"{rodzaj}_{okres}.xml"


def _nazwa_artefaktu_jpk(okres: str, kwartalna: bool | None) -> str:
    """Nazwa wiersza panelu artefaktów kroku 7 wg metody podatnika:
    deklaracja tylko za miesiąc 3 kwartału — pliki za miesiące 1 i 2 mają
    samą ewidencję (art. 99 ust. 2 ustawy o VAT), więc nazwa „Deklaracja”
    byłaby fałszywa."""
    if kwartalna is None:
        return "Plik JPK (metoda rozliczenia VAT nieustalona)"
    if not kwartalna:
        return "Deklaracja JPK_V7M"
    if int(okres[5:7]) % 3 == 0:
        return "Deklaracja JPK_V7K"
    return "Plik JPK_V7K (ewidencja miesiąca kwartału)"


def _sciezka_zestawienia_ksiag(
    conn: sqlite3.Connection, okres: str, *, eksport: Path | None
) -> Path | None:
    """Gdzie leży (albo miałby leżeć) zrzut obrotów i sald okresu
    obrotowego, do którego należy `okres` — `None`, gdy nie ma katalogu
    eksportu albo okresu obrotowego.

    Ścieżkę wylicza `uslugi.eksport.zestawienie_okresu_do_eksportu`,
    czyli DOKŁADNIE ta funkcja, która ten plik zapisuje. Do stała
    tu własna para parametrów (`na_dzien` = koniec miesiąca,
    `syntetycznie=False`), a `nazwa_pliku_zestawienia` niesie oba — więc
    przewidziana nazwa nie trafiała w zapisany plik NIGDY i krok 7
    spółki zawsze mówił „brak pliku".

    Skutkiem uzgodnienia zrzut jest CAŁOOKRESOWY, nie przycięty na
    koniec miesiąca: taki plik program naprawdę pisze po każdej mutacji
    księgi. Panel artefaktów mówi „czy plik jest", a nie „jaki plik
    chcielibyśmy mieć"."""
    if eksport is None:
        return None
    okres_obrotowy = okres_obrotowy_miesiaca(conn, okres)
    if okres_obrotowy is None:
        return None
    _, sciezka = uslugi_eksport.zestawienie_okresu_do_eksportu(
        conn, okres_obrotowy, eksport_dir=eksport
    )
    return sciezka


def artefakty_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[Artefakt, ...]:
    """Trzy pliki, których szuka panel „Wygenerowane artefakty” ekranu
    Zamknięcie, sprawdzone przez ISTNIENIE na dysku — nie przez wpis w
    bazie i nie przez domysł.

    Panel pokazuje XML JPK, eksport KPiR i wydruk zaliczki; każdy ma w
    programie jedno miejsce zapisu:

    - `JPK_V7M_{okres}.xml` — `jpk.v7m.generuj` pisze do
      `cfg.sciezka("biezace") / rok / "jpk"` i UPSERT-uje ścieżkę do
      `jpk_v7m_deklaracja.sciezka_xml`. Pierwszeństwo ma ścieżka Z BAZY:
      to ona mówi, gdzie plik naprawdę powstał, także wtedy, gdy
      `config.toml` wskazywał wtedy inny katalog. Konwencja nazwy jest
      dopiero drugim strzałem, dla okresu bez wiersza deklaracji.
    - `kpir-{rok}.csv` — `kpir.eksport.eksportuj_kpir` przez
      `uslugi.eksport.eksportuj_po_zmianie`, do `cfg.sciezka("eksport")`.
      To jest wiersz „Zapisy księgowe”, i jest CSV.
    - `{okres}-zaliczka.md` — wydruk zaliczki miesięcznej
      (`podatki.deklaracja.generuj_wydruk` zapisany przez
      `gui.polecenia.zapisz_wydruk_zaliczki` i przez CLI `podatki
      zaliczka --miesiac` w to samo miejsce). To jest wiersz „Raport
      rozliczenia”, i jest plikiem tekstowym Markdown.

    BRAK W PROGRAMIE: formatu PDF. W całym `src/eliczydlo/` nie ma
    generatora PDF ani zależności, która by go dawała. Ta funkcja nie
    udaje, że ma — pokazuje `MD` i `CSV`.

    BRAK W PROGRAMIE: rozmiaru i daty artefaktu. `Artefakt` niesie
    wyłącznie `gotowy` — plik, którego nie ma, dostaje `gotowy=False` i
    pustą resztę; wstawienie tu `os.stat` dałoby datę PLIKU, nie datę
    czynności księgowej, a to są dwie różne rzeczy i tylko drugą warto
    pokazywać przy zamknięciu.

    ## Gałąź spółki

    Dwa z trzech wierszy są KPiR-owe i spółce nie odpowiadają: eksport
    `kpir-{rok}.csv` nigdy dla niej nie powstanie (brama `uslugi.kpir
    .wymagaj_kpir`), a wydruku zaliczki CIT program nie wytwarza w żadnej
    postaci — `uslugi.cit` ma wyłącznie eksport ROCZNEJ ewidencji do
    CIT-8. Spółka dostaje więc dwa wiersze: wspólną deklarację JPK_V7M i
    zrzut obrotów i sald (`ksiegi obroty --csv`). Trzeci wiersz z pustą
    ścieżką byłby gorszy niż jego brak: wyglądałby jak plik, który się
    nie wygenerował, a nie jak plik, którego program nie robi.

    Nazwę pliku zestawienia liczy `ksiegi.eksport.nazwa_pliku_
    zestawienia`, a nie własny f-string tutaj. To jest ta sama zasada, co
    przy ścieżce XML wyżej: konwencja nazwy ma JEDNO miejsce, bo dwa
    rozjeżdżają się przy pierwszej zmianie."""
    rok = int(okres[:4])
    biezace = _katalog_konfiguracji(cfg, "biezace")
    eksport = _katalog_konfiguracji(cfg, "eksport")
    metoda = podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia)
    sciezka_xml = _sciezka_jpk(conn, okres, kwartalna=metoda, rok=rok, biezace=biezace)
    nazwa_jpk = _nazwa_artefaktu_jpk(okres, metoda)

    if _prowadzi_ksiegi(cfg):
        return (
            _artefakt(nazwa_jpk, "XML", sciezka_xml),
            _artefakt(
                "Zapisy księgowe (obroty i salda)",
                "CSV",
                _sciezka_zestawienia_ksiag(conn, okres, eksport=eksport),
            ),
        )

    sciezka_kpir = None if eksport is None else eksport / f"kpir-{rok}.csv"
    sciezka_zaliczki = (
        None
        if biezace is None
        else biezace / str(rok) / "deklaracje" / f"{okres}-zaliczka.md"
    )

    return (
        _artefakt("Raport rozliczenia (wydruk zaliczki)", "MD", sciezka_zaliczki),
        _artefakt(nazwa_jpk, "XML", sciezka_xml),
        _artefakt("Zapisy księgowe (KPiR)", "CSV", sciezka_kpir),
    )


def _nazwa_kwoty_zamkniecia(pozycja: PozycjaWyliczenia) -> str:
    """Nazwa wiersza kwot kroku 7. Przy kwocie nieznanej dopisuje powód z karty: wiersz z samym
    myślnikiem nie mówi, czemu kwoty nie ma, a właściciel nie odróżni wtedy „nie policzono”
    od „nie dotyczy”. Pierwszy człon nazwy zostaje ten sam co w `_nazwy_kwot_zamkniecia`."""
    if pozycja.kwota is None and pozycja.zastrzezenie:
        return f"{pozycja.nazwa} — {pozycja.zastrzezenie}"
    return pozycja.nazwa


def _kwoty_zamkniecia(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, poza_zakresem: bool
) -> tuple[
    tuple[tuple[str, str], ...], str, str, tuple[Decimal | None, ...], Decimal | None
]:
    """`(kwoty, razem_tekst, ostrzezenie_regul, kwoty_dec, razem)` — stany 4
    i 9 rozstrzygnięte w jednym miejscu; dwa ostatnie to te same kwoty jako
    `Decimal` (`None` = nieznana).

    Gdy `podatki.stawki.czy_dostepne(rok)` jest fałszem, kwoty są
    myślnikami, a nie zerami, i wraca zdanie ostrzegawcze. `mozna_
    zamknac` tym NIE steruje: zamknięcie miesiąca jest czynnością
    KSIĘGOWĄ, nie podatkową (stan 9; tak samo `kpir.zamkniecie
    .zamknij_miesiac` dopuszcza miesiąc spoza zakresu reguł).

    Brak stawek na rok nie jest tu wyjątkiem: predykat `czy_dostepne` wyłącza
    wyliczenie przed nim (stan 9), a gdyby stawek zabrakło w miesiącu narastającego
    wyliczenia, `_dane_pit_lub_powod` zamienia to na myślnik z powodem w pozycji PIT
    i składki. Ten odczyt nie łapie więc żadnego wyjątku domeny i nie ma czego
    przepuszczać po cichu.

    `poza_zakresem` (stan 4) jest sprawdzany PRZED wyliczeniem i to też
    jest pomiar, nie ostrożność: `podatki.deklaracja.wylicz_narastajaco`
    podnosi dla miesiąca wcześniejszego niż `cfg.data_rozpoczecia`
    `ValueError("Zakres pusty lub odwrócony: 2026-07 > 2026-03")`, bo
    narastające liczenie idzie OD daty rozpoczęcia DO okresu i ten zakres
    wychodzi odwrócony. Miesiąc sprzed księgi nie ma kwot nie dlatego, że
    program ich nie umie policzyć, tylko dlatego, że ich NIE MA — więc
    myślnik jest tu odpowiedzią prawdziwą, a nie zastępczą. Bez tego
    sprawdzenia stan 4 („zamknięcie nie dotyczy tego okresu") pokazywałby
    się jako stan 5 („błąd odczytu"), czyli awaria zamiast wyjaśnienia.
    Zdanie ostrzegawcze zostaje wtedy PUSTE — pas stanu 9 mówi o braku
    stawek, a to jest inny powód i inne działanie naprawcze.

    ## Gałąź spółki

    Zmienia się LISTA NAZW zastępczych i warunek wejścia w wyliczenie.
    Tor ksiąg nie pyta `podatki.stawki.czy_dostepne` — ten predykat
    odpowiada o stawki PIT i składkę zdrowotną, których spółka nie ma;
    stawkę CIT rozstrzyga kartoteka podatkowa, a jej brak `wyliczenia_
    miesiaca` pokazuje już wewnątrz karty (`_pozycja_cit`), myślnikiem z
    powodem zamiast zerem. Podwójne pytanie tutaj dałoby drugi słownik
    warunków na tę samą rzecz."""
    rok = int(okres[:4])
    ksiegi_handlowe = _prowadzi_ksiegi(cfg)
    nazwy_zastepcze = (
        _NAZWY_KWOT_ZAMKNIECIA_KSIEGI if ksiegi_handlowe else _nazwy_kwot_zamkniecia(cfg, conn, okres)
    )
    if poza_zakresem:
        return (
            tuple((nazwa, _KWOTA_NIEZNANA) for nazwa in nazwy_zastepcze),
            _KWOTA_NIEZNANA,
            "",
            tuple(None for _ in nazwy_zastepcze),
            None,
        )
    if ksiegi_handlowe or stawki.czy_dostepne(rok):
        wyliczenia = wyliczenia_miesiaca(cfg, conn, okres)
        return (
            tuple((_nazwa_kwoty_zamkniecia(p), p.kwota_tekst) for p in wyliczenia.pozycje),
            wyliczenia.razem_tekst,
            "",
            tuple(p.kwota for p in wyliczenia.pozycje),
            wyliczenia.razem,
        )
    return (
        tuple((nazwa, _KWOTA_NIEZNANA) for nazwa in nazwy_zastepcze),
        _KWOTA_NIEZNANA,
        f"Zamknięcie zapisze się bez wersji reguł — brak zakodowanych stawek dla {rok}.",
        tuple(None for _ in nazwy_zastepcze),
        None,
    )


def podsumowanie_zamkniecia(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> PodsumowanieZamkniecia:
    """Komplet ekranu kroku 7 w jednym odczycie. Co składa i jak: przy `_podsumowanie_zamkniecia_z_bazy`."""
    with odczyt.jeden_odczyt(conn):
        return _podsumowanie_zamkniecia_z_bazy(cfg, conn, okres)


def _podsumowanie_zamkniecia_z_bazy(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> PodsumowanieZamkniecia:
    """Składa komplet ekranu kroku 7 (Zamknięcie) w jeden model widoku.

    Czysty ODCZYT — jak `stan_miesiaca`, którego jest nadbudową: nie
    otwiera transakcji, nie przyjmuje `Kontekst`, nie pisze do dziennika.
    Mutacją zamknięcia zostaje `uslugi.kpir.zamknij_miesiac_i_eksportuj`.

    ## Który słownik blokad jest prawdziwy

    Ten, który liczy `stan_miesiaca` przez `Problem.blokuje_zamkniecie` —
    i to nie jest wybór stylistyczny. `mozna_zamknac`, `powod_odmowy`,
    `lista_kontrolna`, `zamkniety` i `poza_zakresem_ksiegi` idą tu wprost
    z `stan_miesiaca(cfg, conn, okres)`, bo DOKŁADNIE ten sam warunek
    sprawdza `waliduj_gotowosc_miesiaca` wewnątrz `uslugi.kpir.zamknij_
    miesiac_i_eksportuj`, w tej samej transakcji co pieczęć. Ekran, który
    liczyłby bramkę własnym, drugim słownikiem, prędzej czy później
    pokazałby przycisk aktywny przed operacją, która i tak odmówi — albo
    (gorzej) wyszarzony tam, gdzie CLI przepuszcza. Jeden warunek, jedno
    miejsce.

    Nic tu nie jest liczone od nowa: kwoty pochodzą z `wyliczenia_
    miesiaca` (ta sama trójka PIT-36L / składka / VAT i to samo `razem_
    tekst`, które widzi krok 4), a nie z drugiego przebiegu przez
    `dane_zaliczki`.

    ## Czego ten model NIE niesie i dlaczego

    BRAK W PROGRAMIE: 64-znakowego skrótu treści miesiąca.
    `kpir.zamkniecie_roku.hash_tresci_roku` jest ROCZNY; miesięcznego
    odpowiednika (`hash_tresci_miesiaca`) nie ma, a jego zdefiniowanie —
    które tabele wchodzą do skrótu, jaka kanonizacja, co zrobić z
    remanentami rocznymi i z odpisami amortyzacyjnymi rozłożonymi na
    miesiące — jest decyzją PROJEKTOWĄ, nie mechaniką do dopisania po
    drodze. `suma_kontrolna` niesie więc to, CO PROGRAM MA:
    `zamkniecie_miesiaca.suma_kontrolna_kpir`, czyli napis
    `przychod=…;koszty=…` zapisany przy pieczęci, i pusty napis dla
    miesiąca jeszcze otwartego.

    BRAK W PROGRAMIE: punktu kontrolnego z identyfikatorem i godziną.
    Pojęcie nie istnieje w programie w żadnej postaci — ani tabeli, ani
    kolumny, ani funkcji. Nie jest tu podstawione niczym zastępczym.

    BRAK W PROGRAMIE: stanu kopii zapasowej („zaktualizowana o …”).
    `core.backup.zrob_snapshot` istnieje i robi zrzut, ale
    HISTORII backupów schemat nie trzyma — nie ma tabeli, z której dałoby
    się odczytać „kiedy ostatnio”. Dlatego pola z opisem kopii zapasowej
    `PodsumowanieZamkniecia` nie ma: brak pola na ekranie jest
    uczciwsze niż pole wypełnione datą wziętą z `mtime` pliku bazy,
    która mówi o czym innym.

    BRAK W PROGRAMIE: ponownego uwierzytelnienia („Windows Hello”).
    Uwierzytelnianie użytkownika jest poza zakresem i nie ma w
    `src/eliczydlo/` modułu, na którym mogłoby się oprzeć.

    ## Stan 3 („pusty pierwotny”) nie jest odmową

    `pusty` mówi tylko, że dla ryczałtu ewidencja nie ma przychodu w miesiącu, a dla ksiąg
    `kpir.widok.miesiace_dostepne` nie zna tego
    okresu. Zamknięcie miesiąca BEZ wpisów jest technicznie możliwe i
    bywa prawdziwą czynnością (miesiąc bez zdarzeń też trzeba
    zapieczętować), więc ta flaga NIE wchodzi do `mozna_zamknac` —
    jest zdaniem do pokazania, nie warunkiem."""
    rok = int(okres[:4])
    miesiac = int(okres[5:7])

    stan = stan_miesiaca(cfg, conn, okres)
    kwoty, razem_tekst, ostrzezenie_regul, kwoty_dec, razem = _kwoty_zamkniecia(
        cfg, conn, okres, poza_zakresem=stan.poza_zakresem_ksiegi
    )

    ksiegi_handlowe = _prowadzi_ksiegi(cfg)
    okres_obrotowy = (
        okres_obrotowy_miesiaca(conn, okres) if ksiegi_handlowe else None
    )

    conn.row_factory = sqlite3.Row
    if ksiegi_handlowe:
        # Pieczęć spółki jest pieczęcią OKRESU, nie miesiąca — jej suma
        # kontrolna obejmuje cały okres i przypisanie jej do jednego
        # miesiąca byłoby nieprawdą. `zamknieto_ts` bierze się z tego, co
        # NAPRAWDĘ zaszło: z pieczęci okresu, gdy okres zamknięty, a poza
        # tym ze śladu miękkiego domknięcia w dzienniku.
        pieczec = (
            None
            if okres_obrotowy is None
            else uslugi_ksiegi.pieczec_okresu(conn, okres_obrotowy.id)
        )
        if pieczec is not None:
            zamknieto_ts = str(pieczec["zamknieto_ts"] or "")
            suma_kontrolna = str(pieczec["suma_kontrolna"] or "")
        else:
            zamknieto_ts = _domkniecie_miekkie_ts(conn, okres)
            suma_kontrolna = ""
        pusty = okres_obrotowy is None or not _dekrety_miesiaca(
            conn, okres, okres_obrotowy
        )
        wersja_regul = rejestr_regul.wersja_regul_cit(date(rok, miesiac, 1))
    else:
        wiersz = conn.execute(
            "SELECT zamknieto_ts, suma_kontrolna_kpir FROM zamkniecie_miesiaca "
            "WHERE okres = ?",
            (okres,),
        ).fetchone()
        if wiersz is None:
            zamknieto_ts = ""
            suma_kontrolna = ""
        else:
            zamknieto_ts = str(wiersz["zamknieto_ts"] or "")
            suma_kontrolna = str(wiersz["suma_kontrolna_kpir"] or "")
        if _forma_ryczalt_okresu(cfg, conn, okres):
            miesiace_ewidencji = {
                f"{wiersz.data_uzyskania.year}-{wiersz.data_uzyskania.month:02d}"
                for wiersz in uslugi_ryczalt.ewidencja(conn, rok).wiersze
            }
            pusty = okres not in miesiace_ewidencji
            powod_pustego = f"Brak przychodów w ewidencji ryczałtu za {okres} — nie ma czego zamykać."
        else:
            pusty = okres not in kpir_widok.miesiace_dostepne(conn, rok)
            powod_pustego = f"Brak wpisów KPiR w {okres} — nie ma czego zamykać."
        wersja_regul = rejestr_regul.wersja_regul(date(rok, miesiac, 1))

    blokujace = tuple(p for p in stan.problemy if p.blokuje_zamkniecie)
    furtka = (
        bool(blokujace)
        and not stan.mozna_zamknac
        and not stan.zamkniety
        and not stan.poza_zakresem_ksiegi
        and not _miesiac_trwa(okres)
        and all(p.obchodzalna for p in blokujace)
    )

    return PodsumowanieZamkniecia(
        okres=okres,
        okres_obrotowy_id=None if okres_obrotowy is None else okres_obrotowy.id,
        okres_obrotowy_nazwa="" if okres_obrotowy is None else okres_obrotowy.nazwa,
        lista_kontrolna=stan.kroki,
        kwoty=kwoty,
        razem_tekst=razem_tekst,
        artefakty=artefakty_miesiaca(cfg, conn, okres),
        suma_kontrolna=suma_kontrolna,
        wersja_regul=wersja_regul,
        mozna_zamknac=stan.mozna_zamknac,
        powod_odmowy=stan.powod_odmowy_zamkniecia,
        zamkniety=stan.zamkniety,
        zamknieto_ts=zamknieto_ts,
        poza_zakresem_ksiegi=stan.poza_zakresem_ksiegi,
        pusty=pusty,
        powod_pustego=powod_pustego,
        ostrzezenie_regul=ostrzezenie_regul,
        kwoty_dec=kwoty_dec,
        razem=razem,
        furtka=furtka,
        problemy_obchodzalne=blokujace if furtka else (),
    )


def domknij_miesiac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    mimo_ostrzezen: bool = False,
    uzasadnienie: str | None = None,
) -> tuple[Problem, ...]:
    """Miękkie domknięcie miesiąca spółki — wymaganie.

    Zwraca blokady OBCHODZONE, tak jak `waliduj_gotowosc_miesiaca`, i
    zapisuje je w dzienniku razem z resztą śladu.

    ## Co to jest, a czego NIE JEST

    NIE jest pieczęcią. Twarde zamknięcie ksiąg zostaje tam, gdzie stoi:
    `uslugi.ksiegi.zamknij_okres` z pieczęcią z migracji 0036, i obejmuje
    OKRES OBROTOWY, bo tylko takie zamknięcie zna ustawa o rachunkowości
    (art. 12 ust. 2). Ta funkcja nie zapisuje sumy kontrolnej, nie
    blokuje dopisania dekretu do tego miesiąca i nie odbiera prawa do
    poprawki. Cena jest znana i zapisana w: właściciel może wpisać
    dekret do miesiąca, za który wysłał już JPK_V7M — program pokaże to
    jako problem w kroku 3, ale nie zabroni.

    JEST śladem. Reguła twarda 3 mówi, że dowodem jest wiersz w bazie, a
    nie napis na ekranie; status „domknięty" bez śladu byłby napisem.
    Wpis `rozliczenie_miesiac_domkniety` w `dziennik_zdarzen` niesie
    cztery rzeczy: OKRES, WERSJĘ REGUŁ użytych do sprawdzenia, LISTĘ
    SPEŁNIONYCH WARUNKÓW (statusy kroków 1–6) i — gdy domknięcie poszło
    wbrew ostrzeżeniom — listę „WBREW CZEMU" wraz z uzasadnieniem. Z tego
    wpisu da się odtworzyć, kiedy i na jakiej podstawie miesiąc uznano za
    domknięty; z napisu „domknięto" nie da się nic.

    ## Dlaczego furtka jest ta sama, co przy zamknięciu KPiR

    `waliduj_gotowosc_miesiaca` woła się tu bez zmian — razem z jej
    podziałem na blokady obchodzalne i nie oraz z wymogiem uzasadnienia
    przy obejściu. Druga, własna furtka znaczyłaby drugi słownik
    warunków; ta sama funkcja znaczy, że ekran spółki i ekran
    jednoosobowej działalności wyszarzają przycisk z tego samego powodu.

    Zapis idzie WYŁĄCZNIE do dziennika, w kopercie `operacja` i w
    transakcji — wzorem `oznacz_kontrole_zakonczona` wyżej. Nowej tabeli
    nie dokłada, bo miękkie domknięcie nie ma stanu do przechowania:
    całą jego treścią jest to, że w danej chwili warunki były spełnione."""
    if not _prowadzi_ksiegi(cfg):
        raise KonfiguracjaError(
            "Miękkie domknięcie miesiąca dotyczy wyłącznie ksiąg rachunkowych. "
            "Podatkowa księga przychodów i rozchodów ma zamknięcie miesiąca "
            "PRAWDZIWE — z pieczęcią i sumą kontrolną.\n"
            "CO ZROBIĆ: `python -m eliczydlo kpir zamknij --okres RRRR-MM`.",
            kod="konfiguracja.domkniecie_nie_dotyczy",
        )

    obchodzone, bramka = _sprawdz_gotowosc_miesiaca(
        cfg, conn, okres, mimo_ostrzezen=mimo_ostrzezen, uzasadnienie=uzasadnienie
    )
    stan = _stan_z_bramka(cfg, conn, okres, bramka)
    dane_po: dict[str, object] = {
        "okres": okres,
        "wersja_regul": rejestr_regul.wersja_regul_cit(
            date.fromisoformat(f"{okres}-01")
        ),
        "warunki_spelnione": [
            f"krok {krok.numer} {krok.nazwa}: {krok.status}"
            for krok in stan.kroki[:6]
        ],
        "wbrew_czemu": [
            {
                "kod": problem.kod,
                "numer_dokumentu": problem.numer_dokumentu,
                "opis": problem.opis,
            }
            for problem in obchodzone
        ],
        "uzasadnienie": (uzasadnienie or "").strip(),
    }

    with operacja(conn, kontekst):
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                operacja=ZDARZENIE_DOMKNIECIE_MIESIACA,
                encja="rozliczenie_miesiaca",
                dane_po=dane_po,
            )
    return obchodzone
