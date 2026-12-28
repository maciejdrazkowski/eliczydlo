"""Kompozycja danych ekranu Podatki GUI: zaliczka PIT-36L narastająco,
składka zdrowotna, kwota do przelewu, mikrorachunek, dane do DRA.

`gui/**` nie liczy niczego samo i nie wolno mu
importować `eliczydlo.podatki.stawki_*` (test architektury, reguła 3) —
więc wyjaśnienie faktu "składki społeczne = 0,00 zł" (zbieg tytułów z
umową o pracę) musi powstać PO tej stronie
granicy, nie w widgecie. Ten moduł woła WYŁĄCZNIE już istniejące funkcje
domenowe (`podatki.deklaracja.wylicz_narastajaco`, `podatki.obliczenia
.odliczenie_skladki_zdrowotnej`) — nie wprowadza żadnego NOWEGO
wyliczenia.

Kryterium przejścia  ("Zaliczka z GUI zgodna co do
grosza z zaliczką z CLI dla tych samych danych") jest tu spełnione z
DEFINICJI, nie przez zbieżność: `dane_zaliczki` woła
`podatki.deklaracja.wylicz_miesiac_zaliczki` (do miesiąca końca działalności
to dokładnie `wylicz_narastajaco`) z tym samym `miesiac_startowy`
(`cfg.data_rozpoczecia`) co `eliczydlo.__main__._polecenie_podatki_zaliczka`
— jedna ścieżka liczenia dla obu powłok. `wylicz_narastajaco` przycina start do stycznia
roku miesiąca docelowego (art. 44 ust. 3f ustawy o PIT)."""

from __future__ import annotations

import calendar
import hashlib
import json
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.bledy import BladProgramuError, KonfiguracjaError, KpirError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import dziennik
from eliczydlo.core import nip as nip_core
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, formatuj_procent, parsuj_kwote
from eliczydlo.core.plik_wyniku import PlikWynikuError, porzuc_oczekujace, zapisz_wpis_z_plikiem
from eliczydlo.core.pliki import oznacz_plik_nieaktualny
from eliczydlo.uslugi.okres_dzialalnosci import (
    koniec_jdg,
    kwartal_po_zakonczeniu,
    sprawdz_okres_nie_po_zakonczeniu,
    sprawdz_okres_w_zakresie_dzialalnosci,
    tekst_po_zakonczeniu,
    tekst_skladki_po_zakonczeniu,
    zakonczenie_przed_okresem,
)
from eliczydlo.core.transakcja import po_zatwierdzeniu, transakcja
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.dokumenty.model import Dokument
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7k as jpk_v7k
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.kpir import stan as kpir_stan
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.place import lista as place_lista
from eliczydlo.podatki import (

    danina_solidarnosciowa,
    deklaracja,
    korekta,
    obliczenia,
    pit36_dane,
    pit36_roczny,
    pit36_ulgi,
    pit36_xml,
    pit36l_roczny,
    pit36l_xml,
    rejestr_regul,
    skladka_roczna,
    skladki_spoleczne,
    stawki,
    wplaty,
    zaliczki_sposob,
    zeznanie_plik,
)
from eliczydlo.podatki import kody_tytulu as podatki_kody_tytulu
from eliczydlo.podatki import mikrorachunek as podatki_mikrorachunek
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import zaliczki_sposob as podatki_zaliczki_sposob
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wspolnik as podatki_wspolnik
from eliczydlo.podatki import urzedy as podatki_urzedy
from eliczydlo.podatki.deklaracja import WynikMiesiaca
from eliczydlo.podatki.rejestr_regul import Regula
from eliczydlo.podatki.wzory_pit36l import WzorPit36L, wzor_dla_roku
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from eliczydlo.uslugi import zamkniecie_okresu
from eliczydlo.uslugi import zawieszenie as uslugi_zawieszenie
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.zlozenia import model as zlozenia_model



def _termin_okresu(miesiac: str, dzien_ustawowy: int) -> date:
    """`dzien_ustawowy` dzień miesiąca NASTĘPUJĄCEGO po `miesiac`
    ('YYYY-MM'), przesunięty na najbliższy dzień roboczy (art. 12 
    Ordynacji podatkowej) — te same dwie reguły cykliczne, jakie zna
    `terminarz.model` (20. dla ZUS/PIT-36L, 25. dla VAT/JPK_V7), tylko
    liczone dla KONKRETNEGO okresu zamiast „najbliższego od dziś”, bo
    ekrany `14` i `17` pokazują termin danego miesiąca, nie najbliższy
    nadchodzący."""
    rok, mies = (int(x) for x in miesiac.split("-"))
    nastepny_rok, nastepny_mies = (rok, mies + 1) if mies < 12 else (rok + 1, 1)
    return terminarz_model.przesun_na_dzien_roboczy(
        date(nastepny_rok, nastepny_mies, dzien_ustawowy)
    )


def _status_platnosci(nalezna: Decimal, wplacono: Decimal) -> str:
    """Cztery stany z modeli widoku `14`/`17` — `wplacono` porównane z
    `nalezna` z ewidencji `podatki.wplaty`, po OKRESIE (migracja 0013
    dopuszcza wiele wpłat na ten sam (rodzaj, okres), więc „Częściowo
    opłacone” jest normalnym, a nie brzegowym przypadkiem)."""
    if nalezna <= 0:
        return "Nie dotyczy"
    if wplacono <= 0:
        return "Nieopłacone"
    if wplacono >= nalezna:
        return "Opłacone"
    return "Częściowo opłacone"


def _status_z_flaga(status: str, termin: date, dzisiaj: date) -> str:
    """Status płatności z flagą „po terminie od N dni” — jedyne miejsce,
    które składa ten napis; okno i strona go tylko pokazują."""
    dni = _dni_po_terminie(status, termin, dzisiaj)
    return f"{status} — po terminie od {dni} dni" if dni > 0 else status


def _dni_po_terminie(status: str, termin: date, dzisiaj: date) -> int:
    """Ile dni składka jest PO TERMINIE: 0, gdy opłacona (albo nie
    dotyczy) albo termin jeszcze nie minął. Sam status „Nieopłacone” nie
    odróżnia składki, której termin dopiero nadejdzie, od zaległej —
    plan Termin płatny DZIŚ nie jest
    zaległy."""
    if status not in ("Nieopłacone", "Częściowo opłacone"):
        return 0
    return max((dzisiaj - termin).days, 0)


@dataclass(frozen=True)
class DaneZaliczki:
    wynik: WynikMiesiaca
    #: Składki społeczne z działalności PRZYJĘTE do wyliczenia — wartość
    #: `SKLADKI_SPOLECZNE_Z_DZIALALNOSCI` modułu stawek właściwego roku
    #: (0,00 zł na 2026, zbieg tytułów potwierdzony okresem ubezpieczenia
    #: w `deklaracja.wylicz_narastajaco`), rozstrzygniętego przez
    #: `podatki.stawki.pobierz_modul_stawek(rok)` i przekazana jawnie
    #: zamiast każąc widgetowi zgadywać wartość stałej.
    skladki_spoleczne_miesiac: Decimal
    skladki_spoleczne_wyjasnienie: str
    #: Odliczenie składki zdrowotnej OD PODSTAWY zaliczki, w granicach
    #: rocznego limitu (`podatki.obliczenia.odliczenie_skladki_zdrowotnej`)
    #: — ta sama wartość, jaką `zaliczka_narastajaco_calkowita` już
    #: uwzględnia wewnętrznie, wydzielona tutaj do pokazania osobno w
    #: oknie jako odliczenie w granicach rocznego limitu.
    odliczenie_skladki_zdrowotnej: Decimal
    kod_tytulu_ubezpieczenia_dra: str
    #: Ostrzeżenie, że składka zdrowotna w tym zestawieniu jest NALEŻNA, a
    #: nie zapłacona, i co to znaczy dla odliczenia (art. 30c ust. 2 ustawy
    #: o PIT). Napis pochodzi z `podatki.deklaracja`, nie jest tu pisany od
    #: nowa — wydruk CLI i okno mają pokazywać dokładnie to samo zdanie.
    zastrzezenie_skladka_zdrowotna: str
    #: Bliźniacze ostrzeżenie o zaliczkach z wcześniejszych miesięcy —
    #: też należne, nie odczytane z wpłat na mikrorachunek. Osobne pole, a
    #: nie doklejone do poprzedniego, żeby okno mogło postawić każde przy
    #: swojej rubryce, zamiast kazać widgetowi sklejać dwa napisy.
    zastrzezenie_zaliczki: str
    #: NIP firmy — do wygenerowania mikrorachunku na podatki.gov.pl
    #: (program NIE generuje samego numeru — to jest usługa urzędu, nie
    #: dana wyliczalna programem).
    mikrorachunek_nip: str


def _tekst_skladek_zaliczki(wynik: WynikMiesiaca) -> str:
    """Wyjaśnienie składek w oknie i na stronie zaliczki. Kwota z kartoteki
    albo kwota wpisana ręcznie (pierwszy niepełny miesiąc, DRA poza programem)."""
    if wynik.skladki_reczne:
        return (
            "Składki społeczne z działalności odliczone przy dochodzie za "
            f"{wynik.miesiac}: {formatuj_kwote(wynik.skladki_spoleczne_miesiac)} zł, kwota "
            "wpisana ręcznie przez właściciela (suma składek za ten miesiąc, bez "
            "podziału; program jej nie sprawdza). DRA za ten miesiąc złóż w "
            "e-Płatniku albo PUE ZUS."
        )
    if not wynik.kod_tytulu_skladek:
        return _tekst_skladek_bez_tytulu(wynik)
    return (
        "Składki społeczne z działalności odliczone przy dochodzie za "
        f"{wynik.miesiac}: {formatuj_kwote(wynik.skladki_spoleczne_miesiac)} zł, "
        "kwota wyliczona z kartoteki ubezpieczeń według kodu tytułu "
        f"{podatki_kody_tytulu.sformatuj_do_czytania(wynik.kod_tytulu_skladek)}. "
        "Tak samo liczą DRA i rozliczenie roczne składki zdrowotnej."
    )


def _tekst_skladek_karty(wynik: WynikMiesiaca) -> str:
    """Wyjaśnienie składek w rozliczeniu składki zdrowotnej (karta)."""
    if wynik.skladki_reczne:
        return (
            "Składki społeczne z działalności odliczone przy dochodzie za "
            f"{wynik.miesiac}: {formatuj_kwote(wynik.skladki_spoleczne_miesiac)} zł (kwota "
            "wpisana ręcznie przez właściciela, bez podziału; DRA za ten "
            "miesiąc poza programem)."
        )
    if not wynik.kod_tytulu_skladek:
        return _tekst_skladek_bez_tytulu(wynik)
    return (
        "Składki społeczne z działalności odliczone przy dochodzie za "
        f"{wynik.miesiac}: {formatuj_kwote(wynik.skladki_spoleczne_miesiac)} zł "
        f"(kod tytułu {wynik.kod_tytulu_skladek}, rozstrzygnięcie "
        "wspólne dla zaliczki, DRA i tego rozliczenia)."
    )


def _tekst_skladek_bez_tytulu(wynik: WynikMiesiaca) -> str:
    """Miesiąc zawieszony w całości nie ma kodu tytułu: wyjaśnienie mówi to zamiast kodu."""
    return (
        "Składki społeczne z działalności odliczone przy dochodzie za "
        f"{wynik.miesiac}: {formatuj_kwote(wynik.skladki_spoleczne_miesiac)} zł. W tym miesiącu działalność jest zawieszona "
        "w całości, więc nie ma tytułu do składek za siebie (art. 36a ust. 2 ustawy o systemie ubezpieczeń "
        "społecznych)."
    )


def _zdanie_o_zerowych_skladkach(kod_tytulu: str, kwota: Decimal, wakacje: bool) -> str:
    """Powód zerowej składki społecznej, dopisany do wyjaśnienia.

    Zero bez powodu wygląda jak błąd. Opisujemy tylko przypadki, w których zero
    wynika z przepisu: wakacje składkowe (składki z budżetu, odliczenie zero; to
    `wakacje`, z kartoteki, a nie z kodu, bo kod 05 10 bywa też zwykłym zbiegiem),
    zbieg tytułów (05 10/05 12 bez składek społecznych przy etacie) i ulga na start
    (05 40). Przy innym kodzie zero nie jest znane z góry, więc zdania nie dopisujemy.
    """
    if kwota != 0:
        return ""
    if wakacje:
        return (
            " Zero to wakacje składkowe: składki społeczne za ten miesiąc są należne, ale finansuje je "
            "budżet państwa (art. 16 ust. 4a ustawy o systemie ubezpieczeń społecznych), więc "
            "odliczenie z działalności wynosi zero."
        )
    kod = kod_tytulu[:4]
    if kod in skladki_spoleczne.KOD_STANDARADOWE:
        return (
            " Zero to zbieg tytułów: przy zbiegu z etatem składki społeczne z "
            "działalności nie są należne, a w DRA idzie tylko składka zdrowotna."
        )
    if kod == skladki_spoleczne.KOD_ULGA_NA_START:
        return (
            " Zero to ulga na start: w tym miesiącu składki społeczne z "
            "działalności nie są należne, a składka zdrowotna jest płatna normalnie."
        )
    return ""


def _odlicza_zdrowotna_w_zaliczce(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> bool:
    """Czy zaliczka za `okres` odlicza składkę zdrowotną. Odlicza tylko liniowiec (art. 30c ust. 2
    ustawy o PIT). Na skali zaliczka jej nie odlicza, więc limit, kwota i zastrzeżenie o odliczeniu
    nie dotyczą tej formy."""
    return deklaracja.forma_w_okresie(conn, okres, cfg.data_rozpoczecia) == "liniowy"


def dane_zaliczki(cfg: Konfiguracja, conn: sqlite3.Connection, miesiac_docelowy: str) -> DaneZaliczki:
    """Liczy komplet danych ekranu Podatki dla `miesiac_docelowy`
    ('YYYY-MM') — narastająco od `cfg.data_rozpoczecia` albo od stycznia
    roku `miesiac_docelowy`, jeśli ten jest późniejszy, DOKŁADNIE jak
    `eliczydlo.__main__._polecenie_podatki_zaliczka` (patrz docstring
    modułu).

    Stawki są rozstrzygane PRZED jakimkolwiek liczeniem przez
    `podatki.stawki.pobierz_modul_stawek(rok)`, gdzie `rok` to rok
    `miesiac_docelowy` — brak modułu stawek dla tego roku podnosi
    `podatki.brak_stawek_dla_roku` tu, zanim `deklaracja.wylicz_narastajaco`
    (która rozstrzyga ten sam moduł niezależnie, dla tego samego roku)
    zdąży cokolwiek policzyć. Nigdy cichy powrót do stawek innego roku."""
    uslugi_kpir.wymagaj_kpir(cfg)
    rok = int(miesiac_docelowy[:4])
    modul = stawki.pobierz_modul_stawek(rok)
    miesiac_startowy = cfg.data_rozpoczecia.strftime("%Y-%m")
    if miesiac_docelowy < miesiac_startowy:
        # Narastające liczenie idzie od startu do miesiąca docelowego; przed startem zakres jest odwrócony,
        # a działalność nie ma wtedy dochodu, więc odmowa domenowa, a nie wyjątek programu.
        raise PodatkiError(
            f"Miesiąc {miesiac_docelowy} jest przed rozpoczęciem działalności ({miesiac_startowy}), "
            "więc nie ma dla niego wyliczenia.",
            kod="podatki.przed_rozpoczeciem",
        )
    # Po końcu działalności zostaje tylko miesiąc 3 kwartału z zaliczką za kwartał (`wylicz_miesiac_zaliczki`);
    # pozostałe miesiące po końcu to odmowa `podatki.okres_po_zakonczeniu`.
    koniec = koniec_jdg(cfg, conn)
    wynik = deklaracja.wylicz_miesiac_zaliczki(
        conn,
        miesiac_startowy,
        miesiac_docelowy,
        od_dzialalnosci=cfg.data_rozpoczecia,
        koniec_dzialalnosci=koniec,
    )
    po_koncu = koniec is not None and miesiac_docelowy > koniec.strftime("%Y-%m")
    # Odliczeniu podlega składka ZAPŁACONA (art. 30c ust. 2 ustawy o PIT),
    # czyli suma z ewidencji wpłat, nie składka należna z księgi — ta sama
    # wielkość, jaką `deklaracja.wylicz_narastajaco` już wzięła do
    # wyliczenia zaliczki. Gdyby okno liczyło odliczenie z innej podstawy
    # niż silnik, pokazywałoby liczbę niezgodną z kwotą do przelewu.
    liniowiec = _odlicza_zdrowotna_w_zaliczce(cfg, conn, miesiac_docelowy)
    odliczenie = (
        obliczenia.odliczenie_skladki_zdrowotnej(
            wynik.skladka_zdrowotna_zaplacona_narastajaco,
            limit_roczny=modul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
        )
        if liniowiec
        else Decimal("0")
    )

    zdanie_zerowe = _zdanie_o_zerowych_skladkach(
        wynik.kod_tytulu_skladek, wynik.skladki_spoleczne_miesiac, wynik.skladki_wakacje
    )
    zdanie_wspolnika = skladki_spoleczne.zdanie_o_dobrowolnych_skladkach_wspolnika(
        conn, wynik.miesiac, wynik.kod_tytulu_skladek
    )
    # Miesiąc 3 kwartału po końcu nie ma tytułu do ubezpieczenia: bez kodu DRA i bez składek.
    return DaneZaliczki(
        wynik=wynik,
        skladki_spoleczne_miesiac=wynik.skladki_spoleczne_miesiac,
        skladki_spoleczne_wyjasnienie=(
            tekst_skladki_po_zakonczeniu(koniec, miesiac_docelowy)
            if koniec is not None and po_koncu
            else _tekst_skladek_zaliczki(wynik) + zdanie_zerowe + zdanie_wspolnika
        ),
        odliczenie_skladki_zdrowotnej=odliczenie,
        kod_tytulu_ubezpieczenia_dra=(
            "—" if po_koncu else podatki_kody_tytulu.do_czytania_albo_brak(wynik.kod_tytulu_skladek)
        ),
        zastrzezenie_skladka_zdrowotna=(
            deklaracja.ZASTRZEZENIE_SKLADKA_NALEZNA_NIE_ZAPLACONA if liniowiec and not po_koncu else ""
        ),
        zastrzezenie_zaliczki=deklaracja.ZASTRZEZENIE_ZALICZKI_NALEZNE_NIE_ZAPLACONE,
        mikrorachunek_nip=cfg.firma_nip,
    )


def symbol_zaliczki_pit(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> str:
    """Symbol zaliczki PIT za `okres` z formy opodatkowania obowiązującej w tym
    miesiącu: liniowy to `PPL`, skala to `PIT` (wykaz, część II, Lp. 22 i Lp. 1).
    Tym samym symbolem idzie kod QR i tytuł pozycji kroku 6, więc ekran i przelew
    nie mogą się rozjechać. Zaliczka PIT jest podatkiem osoby fizycznej, więc spółka
    dostaje odmowę KPiR, zanim cokolwiek się odczyta.

    Brak profilu to odmowa z `podatki.brak_profilu`, a nie domyślna forma: symbol
    z zgadniętej formy kieruje wpłatę na inne zobowiązanie."""
    uslugi_kpir.wymagaj_kpir(cfg)
    forma = deklaracja.forma_w_okresie(conn, okres, cfg.data_rozpoczecia)
    if forma == "liniowy":
        return podatki_mikrorachunek.SYMBOL_ZALICZKA_PIT_LINIOWY
    if forma == "skala":
        return podatki_mikrorachunek.SYMBOL_ZALICZKA_PIT_SKALA
    raise PodatkiError(
        f"Forma opodatkowania „{forma}” za {okres} nie ma zaliczki PIT w wykazie: "
        "symbol obsługuje podatek liniowy (PPL) i skalę (PIT).",
        kod="podatki.forma_bez_zaliczki_pit",
    )


def tytul_zaliczki_pit(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, nip: str) -> str:
    """Tytuł przelewu zaliczki PIT za `okres`: ten sam symbol co kod QR i krok 6 (`symbol_zaliczki_pit`),
    a przy kwartalnym sposobie wpłacania okres kwartału (`RRKk`) za miesiąc koniący kwartał. Bez tej jednej
    funkcji QR i krok 6 mogłyby złożyć tytuł różnie."""
    symbol = symbol_zaliczki_pit(cfg, conn, okres)
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    # Sposób zaliczek rozstrzyga ten sam dzień co forma (`dzien_profilu_w_okresie`), więc miesiąc startu
    # w połowie miesiąca bierze profil z dnia startu, jak `zaliczka_platna_za_okres` i krok 6. Ta sama funkcja
    # ma bramkę art. 22k ust. 11: kwartalny tytuł bez odpowiedzi o wcześniejszej działalności to odmowa.
    kwartalna = (
        deklaracja.sposob_zaliczek_za_okres(conn, okres, cfg.data_rozpoczecia)
        == podatki_zaliczki_sposob.SPOSOB_KWARTALNE
    )
    return podatki_mikrorachunek.tytul_zaliczki(
        symbol, rok=rok, miesiac=miesiac, kwartalna=kwartalna, nip=nip
    )


@dataclass(frozen=True)
class WierszWplaty:
    """Jeden wiersz ewidencji wpłat, GOTOWY do wstawienia w tabelę okna.

    Wszystko napisami — `gui/**` nie wolno importować `decimal` (test
    architektury, reguła 3), więc kwota przechodzi granicę już
    sformatowana przez `core.kwoty.formatuj_kwote`, a nie jako `Decimal`
    do sformatowania po drugiej stronie."""

    id: int
    data_wplaty: str
    okres: str
    kwota: str
    rodzaj_nazwa: str
    uwagi: str
    #: `kwota` jako `Decimal` — ekran WWW formatuje ją sam; `kwota` (napis) zostaje dla okna.
    kwota_dec: Decimal | None = None
    #: Zaliczka PIT za miesiąc na ryczałcie: można ją przeklasyfikować na zaliczkę ryczałtu
    #: (`przeklasyfikuj_zaliczke_na_ryczalt`). Ten sam predykat co odmowa PIT-28.
    przeklasyfikowalna: bool = False
    #: Okres obrotowy zaliczki CIT za miesiąc dzielący granicę okresów (napis dla ekranu);
    #: pusty, gdy wpis go nie dotyczy.
    okres_obrotowy: str = ""


@dataclass(frozen=True)
class DaneEwidencjiWplat:
    rok: int
    pozycje: tuple[WierszWplaty, ...]
    #: Podsumowanie per rodzaj, gotowy napis. Puste, gdy nic nie wpisano.
    podsumowanie: str
    #: (kod, nazwa) do wypełnienia listy wyboru rodzaju — okno nie ma
    #: powielać słownika kodów technicznych własnym literałem.
    rodzaje: tuple[tuple[str, str], ...]


def _placi_cit(conn: sqlite3.Connection, cfg: Konfiguracja) -> bool:
    """Czy podmiot płaci CIT, czyli prowadzi księgi handlowe. Ten sam napis, co rozgałęzienie w `uslugi.cit`."""
    return cfg.rodzaj_ksiegi == uslugi_cit.RODZAJ_KSIEGI_CIT


def _ryczalt_ma_wpisy(conn: sqlite3.Connection, rok: int) -> bool:
    """Czy `rok` ma przychód w ewidencji ryczałtu. Rok na ryczałcie nie prowadzi KPiR, więc jego przychody
    są tylko tutaj i rok bez KPiR nie jest pusty, dopóki ta ewidencja ma wpis."""
    return (
        conn.execute(
            "SELECT 1 FROM ryczalt_przychod WHERE korygowany_id IS NULL AND data_uzyskania BETWEEN ? AND ? LIMIT 1",
            (date(rok, 1, 1).isoformat(), date(rok, 12, 31).isoformat()),
        ).fetchone()
        is not None
    )


def _ryczalt_w_roku(conn: sqlite3.Connection, rok: int) -> bool:
    """Czy w `rok` obowiązywał profil z formą ryczałtu (choćby część roku)."""
    poczatek, koniec = date(rok, 1, 1), date(rok, 12, 31)
    return any(
        p.forma_opodatkowania == "ryczalt"
        and p.obowiazuje_od <= koniec
        and (p.obowiazuje_do is None or p.obowiazuje_do >= poczatek)
        for p in podatki_profil.lista(conn)
    )


def _miesiac_na_ryczalcie(conn: sqlite3.Connection, okres: str, od_dzialalnosci: date) -> bool:
    """Czy `okres` (RRRR-MM) ma profil ryczałtu w dniu, którym rozstrzyga się forma miesiąca
    (`dzien_profilu_w_okresie`: pierwszy dzień, a w miesiącu startu dzień startu). Ten sam predykat, którym
    PIT-28 odmawia zaliczki PIT za miesiąc na ryczałcie (`ryczalt._zaliczki_pit_na_ryczalcie`)."""
    dzien = podatki_profil.dzien_profilu_w_okresie(okres, od_dzialalnosci)
    profil = podatki_profil.na_dzien_albo_brak(conn, dzien)
    return profil is not None and profil.forma_opodatkowania == "ryczalt"


def dane_ewidencji_wplat(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, rodzaj: str | None = None
) -> DaneEwidencjiWplat:
    """Ewidencja wpłat za `rok` — filtrowana po ROKU PRZELEWU, tak samo jak
    filtruje ją odliczenie, żeby okno pokazywało dokładnie te wiersze,
    które weszły do wyliczenia kasowego.

    `rodzaj`, jeśli podany, zawęża ewidencję do JEDNEGO rodzaju wpłaty —
    obsługa karty „Dowody wpłat” zakładki Składka zdrowotna i ZUS
    która ma
    pokazywać WYŁĄCZNIE wpłaty składki zdrowotnej, nie zaliczek PIT-36L.
    `None` (domyślnie) zachowuje dotychczasowe zachowanie — cała ewidencja
    roku, jak dziś woła `gui.polecenia.pobierz_dane_ewidencji_wplat`."""
    pozycje = wplaty.lista(conn, rok=rok, rodzaj=rodzaj)
    # `RODZAJE_EWIDENCJI_PIT`, a nie `RODZAJE` (komplet) — od w którym
    # doszła `zaliczka_cit`. Ten moduł jest torem PIT osoby fizycznej i
    # jego jedyny czytelnik, ekran „Podatki", też nim jest: lista wyboru
    # z pozycją „zaliczka CIT" oferowałaby przedsiębiorcy zapis wpłaty
    # podatku, którego on nie płaci, a podsumowanie roku dopisywałoby
    # wiersz „zaliczka CIT: 0,00 zł" pod każdą ewidencją jednoosobowej
    # działalności. Sam ZAPIS waliduje się dalej pełnym `RODZAJE` —
    # tabela `wplata` jest jedna dla obu torów i tak ma zostać.
    # Składki społeczne właściciela są w tym zbiorze, a nie w `RODZAJE_TORU_PIT`,
    # bo ten drugi to krok zaliczki miesiąca (patrz `wplaty.RODZAJE_EWIDENCJI_PIT`).
    rodzaje_do_podsumowania: tuple[str, ...]
    if rodzaj is not None:
        rodzaje_do_podsumowania = (rodzaj,)
    elif _ryczalt_w_roku(conn, rok):
        # Zaliczka ryczałtu (PIT-28 poz. 236) jest wpłatą tylko dla roku na ryczałcie; w innym roku
        # lista wyboru jej nie oferuje, żeby przedsiębiorca na skali nie zapisał wpłaty bez znaczenia.
        # Zaliczka ryczałtu idzie NA KOŃCU: dotychczasowe rodzaje zachowują kolejność, a lista nie ma
        # wyboru domyślnego (okno i strona zostawiają pole puste), więc nie ma czego zatwierdzić przez nieuwagę.
        rodzaje_do_podsumowania = (*wplaty.RODZAJE_EWIDENCJI_PIT, wplaty.RODZAJ_ZALICZKA_RYCZALTU)
    else:
        rodzaje_do_podsumowania = wplaty.RODZAJE_EWIDENCJI_PIT

    czesci = []
    for r in rodzaje_do_podsumowania:
        suma = sum((w.kwota for w in pozycje if w.rodzaj == r), Decimal("0"))
        czesci.append(f"{wplaty.NAZWY_RODZAJOW[r]}: {formatuj_kwote(suma)} zł")

    wiersze: list[WierszWplaty] = []
    for w in pozycje:
        okres_opis = _okres_zaliczki_cit_opis(conn, w)
        wiersze.append(
            WierszWplaty(
                id=w.id,
                data_wplaty=w.data_wplaty.isoformat(),
                okres=w.okres,
                kwota=f"{formatuj_kwote(w.kwota)} zł",
                rodzaj_nazwa=w.rodzaj_nazwa,
                uwagi=w.uwagi or "",
                kwota_dec=w.kwota,
                przeklasyfikowalna=(
                    w.rodzaj == wplaty.RODZAJ_ZALICZKA_PIT
                    and _miesiac_na_ryczalcie(conn, w.okres, cfg.data_rozpoczecia)
                ),
                okres_obrotowy=okres_opis,
            )
        )

    return DaneEwidencjiWplat(
        rok=rok,
        pozycje=tuple(wiersze),
        podsumowanie=f"Razem w {rok} r. — " + " · ".join(czesci),
        # Formularz wpłaty przyjmuje też dopłatę z zeznania. Ma okres roczny, więc nie
        # wchodzi do podsumowania miesiąca (wiersz z zerem pod ewidencją byłby mylący).
        # Podatek z zleceń (PIT-8AR) płaci się przy wypłacie listy z ryczałtem, więc jest w formularzu,
        # a nie w podsumowaniu roku, tak jak PIT-4. Okno i strona biorą tę samą listę z tej funkcji.
        # Zaliczka CIT jest w formularzu tylko dla podmiotu, który ją płaci (księgi handlowe, `uslugi.cit`).
        rodzaje=tuple(
            (kod, wplaty.NAZWY_RODZAJOW[kod])
            for kod in (
                *rodzaje_do_podsumowania,
                *((wplaty.RODZAJ_ZALICZKA_CIT,) if rodzaj is None and _placi_cit(conn, cfg) else ()),
                *((wplaty.RODZAJ_ZALICZKA_PIT8AR,) if rodzaj is None else ()),
                wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA,
                wplaty.RODZAJ_ODSETKI_ZALICZEK_PIT,
            )
        ),
    )


def _okres_zaliczki_cit_opis(conn: sqlite3.Connection, w: wplaty.Wplata) -> str:
    """Opis okresu obrotowego zaliczki CIT dla ewidencji.

    Pusty opis znaczy, że wpis nie dotyczy okresów: inny rodzaj albo miesiąc w jednym okresie,
    którego okres ustala program."""
    if w.rodzaj != wplaty.RODZAJ_ZALICZKA_CIT:
        return ""
    okresy = ksiegi_model.okresy_miesiaca(conn, w.okres)
    if len(okresy) < 2:
        return ""
    if w.okres_obrotowy_id is None:
        return "nie wskazano — zaliczka CIT stoi, dopóki nie wskażesz okresu"
    nazwa = next((o.nazwa for o in okresy if o.id == w.okres_obrotowy_id), "")
    return f"nr {w.okres_obrotowy_id}" + (f" („{nazwa}”)" if nazwa else "")


def zapisz_wiersz_wplaty(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    data_wplaty: date,
    okres: str,
    kwota: Decimal,
    uwagi: str | None,
    dokument_id: int | None,
    ponownie_uzyty: bool,
    dekret_id: int | None = None,
    kpir_wpis_id: int | None = None,
    okres_obrotowy_id: int | None = None,
    zlozone_bez_tej_wplaty: bool = False,
) -> int:
    """Jedyna droga zapisu wiersza wpłaty: wiersz `wplata`, wpis `wplata_zapisana`
    w `dziennik_zdarzen` i wiązanie kopii dokumentu. Każda wpłata (zwykła z
    `podatki wplata dodaj`, składki płatnika z CLI, okna i strony) idzie tędy, więc
    wpis ma jeden format. Wołający ma otwartą transakcję i kontekst: wiersz, wpis
    i wiązanie powstają razem albo wcale."""
    okres_oczyszczony = okres.strip()
    uwagi_oczyszczone = (uwagi or "").strip() or None
    id_nowy = wplaty.zapisz(
        conn,
        rodzaj=rodzaj,
        data_wplaty=data_wplaty,
        okres=okres_oczyszczony,
        kwota=kwota,
        uwagi=uwagi_oczyszczone,
        dokument_id=dokument_id,
        dekret_id=dekret_id,
        kpir_wpis_id=kpir_wpis_id,
        okres_obrotowy_id=okres_obrotowy_id,
    )
    dziennik.zapisz(
        conn,
        operacja="wplata_zapisana",
        encja="wplata",
        encja_id=id_nowy,
        dane_po={
            "rodzaj": rodzaj,
            "data_wplaty": data_wplaty.isoformat(),
            "okres": okres_oczyszczony,
            "kwota": str(kwota),
            "uwagi": uwagi_oczyszczone,
            "dokument_id": dokument_id,
            "dokument_ponownie_uzyty": ponownie_uzyty,
            "okres_obrotowy_id": okres_obrotowy_id,
            **({"zlozone_bez_tej_wplaty": True} if zlozone_bez_tej_wplaty else {}),
        },
    )
    # Kopia przypięta do wpłaty nie jest dokumentem leżącym bez księgowania.
    if dokument_id is not None:
        uslugi_dokumenty.powiaz_z_encja(
            conn,
            dokument_id,
            encja_typ="wplata",
            encja_id=id_nowy,
            kontekst=kontekst,
            wiazanie_wpisu=True,
        )
    return id_nowy


#: Symbol formularza dopłaty z zeznania według formy opodatkowania na koniec roku.
_SYMBOL_ZEZNANIA_WG_FORMY = {
    "liniowy": podatki_mikrorachunek.SYMBOL_ZEZNANIE_PIT36L,
    "skala": podatki_mikrorachunek.SYMBOL_ZEZNANIE_PIT36,
    "ryczalt": podatki_mikrorachunek.SYMBOL_ZEZNANIE_PIT28,
}


def tytul_doplaty_z_zeznania(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> str:
    """Tytuł przelewu dopłaty z zeznania za `rok`: symbol formularza zależny od formy
    opodatkowania na koniec roku (liniowy PIT-36L, skala PIT-36, ryczałt PIT-28) i okres
    roczny `RRR`. Brak profilu na koniec roku to odmowa, nie domyślna forma."""
    uslugi_kpir.wymagaj_kpir(cfg)
    profil = podatki_profil.obowiazujacy_na_koniec_roku(conn, rok)
    symbol = _SYMBOL_ZEZNANIA_WG_FORMY.get(profil.forma_opodatkowania)
    if symbol is None:
        raise PodatkiError(
            f"Forma opodatkowania „{profil.forma_opodatkowania}” nie ma formularza "
            "zeznania, którego symbol program wpisuje w tytuł dopłaty.",
            kod="podatki.doplata_forma",
        )
    return podatki_mikrorachunek.tytul_przelewu(symbol, rok=rok, roczny=True, nip=cfg.firma_nip)


@dataclass(frozen=True)
class WynikZapisuWplaty:
    """Wynik `zapisz_wplate`: numer wiersza i to, co właściciel widzi po zapisie.

    Dopłata z zeznania niesie tytuł przelewu, którym płaci się ją w banku. Gdy
    tytułu nie da się ustalić (brak profilu na koniec roku), wpłata i tak zostaje
    zapisana, a `zdanie` mówi dlaczego: wpłata jest faktem, tytuł tylko przelewem.
    `zdanie` to jeden tekst dla konsoli, okna i strony."""

    id: int
    tytul_przelewu: str
    zdanie: str


def zapisz_wplate(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    data_tekst: str,
    okres: str,
    kwota_tekst: str,
    uwagi: str | None = None,
    plik: Path | None = None,
    okres_obrotowy_id: int | None = None,
    zlozone_bez_tej_wplaty: bool = False,
) -> int:
    """Zapisuje wpłatę z napisów wpisanych w oknie albo w wierszu polecenia

    `plik` (opcjonalny) to potwierdzenie przelewu: kopia ląduje w
    `dane/zalaczniki/` (poza gitem, reguła twarda 1) przez rejestr
    dokumentów (`uslugi.dokumenty.zarejestruj_kopie`), a wiersz wpłaty
    wskazuje ją przez `dokument_id`. Kopia i wiersz powstają w jednej
    transakcji; ten sam plik przyjęty drugi raz to
    `DuplikatDokumentuError` i wpłaty nie ma.

    Parsowanie napisów siedzi PO TEJ stronie granicy (`core.kwoty
    .parsuj_kwote`, `wplaty.parsuj_date_wplaty`) — okno podaje to, co
    wpisał człowiek, i dostaje z powrotem albo `id`, albo wyjątek domenowy
    z komunikatem gotowym do pokazania.

    To jest MUTACJA (nowy wiersz w `wplata`), więc zostawia wpis w
    `dziennik_zdarzen` — jak każda inna funkcja `zapisz_*` w tym module.
    Kontrast z trzema funkcjami eksportu (`zapisz_wydruk_*`), które
    świadomie NIE piszą do dziennika: tam odtworzenie pliku z już
    zaksięgowanej tabeli nie jest nowym zdarzeniem księgowym, tu wpłata
    jest właśnie tym zdarzeniem."""
    data_wplaty = wplaty.parsuj_date_wplaty(data_tekst)
    okres_oczyszczony = okres.strip()
    kwota = parsuj_kwote(kwota_tekst)
    uwagi_oczyszczone = (uwagi or "").strip() or None
    with operacja(conn, kontekst), transakcja(conn):
        # Okres sprawdza się przed bramką, bo bramka wyciąga z niego rok. Bramka idzie
        # przed kopią pliku: kopia zostaje na dysku, nawet gdy transakcja się wycofa.
        wplaty.sprawdz_okres(okres_oczyszczony)
        zeznanie = _zeznanie_obejmujace_wplate(
            conn,
            rodzaj=rodzaj,
            data_wplaty=data_wplaty,
            okres=okres_oczyszczony,
            okres_obrotowy_id=okres_obrotowy_id,
        )
        if zeznanie is not None and not zlozone_bez_tej_wplaty:
            nazwa, rok = zeznanie
            raise NieprawidloweDaneError(
                f"Nie zapisano wpłaty z datą {data_wplaty:%d.%m.%Y}: tej wpłaty nie ma w złożonym zeznaniu "
                f"{nazwa} za {rok}.\n"
                "CO ZROBIĆ: wpisz ją z prawdziwą datą po potwierdzeniu (`--zlozone-bez-tej-wplaty` w CLI; pole "
                "potwierdzenia w oknie i na stronie) i złóż korektę; daty nie zmieniaj.",
                kod="podatki.wplata_zlozone_zeznanie",
            )
        dokument_id: int | None = None
        ponownie_uzyty = False
        if plik is not None:
            kopia = uslugi_dokumenty.kopia_dla_wpisu(
                cfg,
                conn,
                plik,
                kontekst=kontekst,
                data_dokumentu=data_wplaty.isoformat(),
            )
            dokument_id = kopia.dokument_id
            ponownie_uzyty = kopia.ponownie_uzyty
        return zapisz_wiersz_wplaty(
            conn,
            kontekst=kontekst,
            rodzaj=rodzaj,
            data_wplaty=data_wplaty,
            okres=okres_oczyszczony,
            kwota=kwota,
            uwagi=uwagi_oczyszczone,
            dokument_id=dokument_id,
            ponownie_uzyty=ponownie_uzyty,
            okres_obrotowy_id=okres_obrotowy_id,
            zlozone_bez_tej_wplaty=zeznanie is not None and zlozone_bez_tej_wplaty,
        )


def zapisz_wplate_i_tytul(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    data_tekst: str,
    okres: str,
    kwota_tekst: str,
    uwagi: str | None = None,
    plik: Path | None = None,
    okres_obrotowy_id: int | None = None,
    zlozone_bez_tej_wplaty: bool = False,
) -> WynikZapisuWplaty:
    """`zapisz_wplate` i zdanie o tytule przelewu dla klientów: okno, strona i CLI
    pokazują to samo po zapisie (`WynikZapisuWplaty.zdanie`). Wpłata zapisuje się tak
    samo; tytuł czyta się dopiero po zatwierdzeniu transakcji, bo to tylko odczyt."""
    id_wplaty = zapisz_wplate(
        cfg,
        conn,
        kontekst=kontekst,
        rodzaj=rodzaj,
        data_tekst=data_tekst,
        okres=okres,
        kwota_tekst=kwota_tekst,
        uwagi=uwagi,
        plik=plik,
        okres_obrotowy_id=okres_obrotowy_id,
        zlozone_bez_tej_wplaty=zlozone_bez_tej_wplaty,
    )
    data_wplaty = wplaty.parsuj_date_wplaty(data_tekst)
    wynik = _wynik_zapisu_wplaty(
        cfg,
        conn,
        id_wplaty,
        rodzaj=rodzaj,
        okres=okres.strip(),
        data_wplaty=data_wplaty,
    )
    dopiski: list[str] = []
    zeznanie = (
        _zeznanie_obejmujace_wplate(
            conn, rodzaj=rodzaj, data_wplaty=data_wplaty, okres=okres.strip(), okres_obrotowy_id=okres_obrotowy_id
        )
        if zlozone_bez_tej_wplaty
        else None
    )
    if zeznanie is not None:
        nazwa, rok = zeznanie
        dopiski.append(
            f"Wpłata wchodzi do złożonego zeznania {nazwa} za {rok}, więc zmienia jego zaliczki: złóż korektę "
            "zeznania poza programem. Tej wpłaty nie da się potem usunąć."
        )
    ostrzezenie = ostrzezenie_powtorki_wplaty(
        conn, id_wplaty=id_wplaty, rodzaj=rodzaj, okres=okres.strip(), kwota=parsuj_kwote(kwota_tekst)
    )
    if ostrzezenie is not None:
        dopiski.append(ostrzezenie)
    if not dopiski:
        return wynik
    return WynikZapisuWplaty(
        id=wynik.id, tytul_przelewu=wynik.tytul_przelewu, zdanie=" ".join((wynik.zdanie, *dopiski))
    )


def ostrzezenie_powtorki_wplaty(
    conn: sqlite3.Connection, *, id_wplaty: int, rodzaj: str, okres: str, kwota: Decimal
) -> str | None:
    """Zdanie po zapisie, gdy ta sama wpłata (rodzaj, okres i kwota) jest już w ewidencji, np. z wyciągu. Wskazuje
    najwcześniejszy wpis i jego datę. Zapisu nie cofa: dwie równe raty są możliwe. `None`, gdy takiej wpłaty nie ma."""
    powtorki = [
        w for w in wplaty.lista(conn, rodzaj=rodzaj) if w.id != id_wplaty and w.okres == okres and w.kwota == kwota
    ]
    if not powtorki:
        return None
    pierwsza = min(powtorki, key=lambda w: w.id)
    return (
        f"Taka sama wpłata jest już wpisana: wpis #{pierwsza.id} z datą {pierwsza.data_wplaty.isoformat()}. "
        "Jeśli to ten sam przelew, usuń jedną z dwóch wpłat; dwie równe raty są możliwe, więc program zapisał obie."
    )


def _wynik_zapisu_wplaty(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    id_wplaty: int,
    *,
    rodzaj: str,
    okres: str,
    data_wplaty: date,
) -> WynikZapisuWplaty:
    """Potwierdzenie z numerem wpisu po każdym zapisie, a przy dopłacie z zeznania tytuł przelewu.
    Ewidencja filtruje wpłaty po roku daty wpłaty (`dane_ewidencji_wplat`), więc zdanie mówi, w którym
    roku wpis jest widoczny. Czyta tylko profil, więc działa po
    zatwierdzeniu transakcji: odmowa tytułu nie cofa wpłaty."""
    potwierdzenie = (
        f"Zapisano wpłatę (wpis #{id_wplaty}). Wpis z datą {data_wplaty.isoformat()} jest w ewidencji "
        f"za rok {data_wplaty.year}."
    )
    if rodzaj != wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA:
        return WynikZapisuWplaty(id=id_wplaty, tytul_przelewu="", zdanie=potwierdzenie)
    rok = int(okres[:4])
    try:
        tytul = tytul_doplaty_z_zeznania(cfg, conn, rok)
    except BladProgramuError as blad:
        return WynikZapisuWplaty(
            id=id_wplaty,
            tytul_przelewu="",
            zdanie=f"{potwierdzenie} Tytułu przelewu dopłaty za {rok} nie da się ustalić: {blad}",
        )
    return WynikZapisuWplaty(
        id=id_wplaty,
        tytul_przelewu=tytul,
        zdanie=f"{potwierdzenie} Tytuł przelewu dopłaty za {rok}: {tytul}.",
    )


@dataclass(frozen=True)
class ZaliczkaCitBezOkresu:
    """Zaliczka CIT za miesiąc dzielący granicę okresów, której okres jeszcze nie wskazano."""

    id: int
    data_wplaty: str
    okres: str
    kwota: str
    okresy: tuple[tuple[int, str], ...]


def zaliczki_cit_bez_okresu(conn: sqlite3.Connection) -> tuple[ZaliczkaCitBezOkresu, ...]:
    """Wpłaty zaliczki CIT, które czekają na wskazanie okresu (`ustal_okres_wplaty_cit`). Wpłata za miesiąc
    w jednym okresie ma okres ustalony przy zapisie, więc tu się nie pojawia."""
    wynik: list[ZaliczkaCitBezOkresu] = []
    for w in wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_CIT):
        if w.okres_obrotowy_id is not None:
            continue
        okresy = ksiegi_model.okresy_miesiaca(conn, w.okres)
        if len(okresy) < 2:
            continue
        wynik.append(
            ZaliczkaCitBezOkresu(
                id=w.id,
                data_wplaty=w.data_wplaty.isoformat(),
                okres=w.okres,
                kwota=formatuj_kwote(w.kwota),
                okresy=tuple(
                    (o.id, f"{o.nazwa} ({o.data_od.isoformat()}–{o.data_do.isoformat()})") for o in okresy
                ),
            )
        )
    return tuple(wynik)


def ustal_okres_wplaty_cit(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    id_wplaty: int,
    okres_obrotowy_id: int,
) -> None:
    """Uzupełnia okres obrotowy zaliczki CIT zapisanej, zanim granica okresów rozdzieli
    jej miesiąc. Ta sama funkcja woła wiersz polecenia, okno i strona.

    Odmowa, gdy wpłata wchodzi do złożonego zeznania roku wskazanego okresu, tak jak przy zapisie.
    Wpis `wplata_okres_ustalony` zostaje w dzienniku zdarzeń."""
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT rodzaj, data_wplaty, okres FROM wplata WHERE id = ?", (id_wplaty,)
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Nie ma wpłaty o numerze {id_wplaty}, więc nie ma czego uzupełnić.", kod="podatki.wplata"
            )
        # Walidacja i zapis najpierw: okres musi być jednym z okresów miesiąca, więc dopiero potem
        # wolno go czytać w zeznaniu. Odmowa zeznania wyrzuca wyjątek i cofa ten zapis.
        wplaty.ustal_okres_zaliczki_cit(
            conn, id_wplaty=id_wplaty, okres_obrotowy_id=okres_obrotowy_id
        )
        zeznanie = _zeznanie_obejmujace_wplate(
            conn,
            rodzaj=str(wiersz[0]),
            data_wplaty=date.fromisoformat(str(wiersz[1])),
            okres=str(wiersz[2]),
            okres_obrotowy_id=okres_obrotowy_id,
            zapisana=True,
        )
        if zeznanie is not None:
            nazwa, rok = zeznanie
            raise NieprawidloweDaneError(
                f"Nie zmieniono okresu wpłaty z datą {date.fromisoformat(str(wiersz[1])):%d.%m.%Y}: nie jest późniejsza niż złożenie zeznania {nazwa} za {rok}.\n"
                "CO ZROBIĆ: zmiana złożonego zeznania wymaga korekty poza programem.",
                kod="podatki.wplata_zlozone_zeznanie",
            )
        dziennik.zapisz(
            conn,
            operacja="wplata_okres_ustalony",
            encja="wplata",
            encja_id=id_wplaty,
            dane_po={"okres_obrotowy_id": okres_obrotowy_id},
        )


def _zeznanie_obejmujace_wplate(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    data_wplaty: date,
    okres: str,
    okres_obrotowy_id: int | None = None,
    zapisana: bool = False,
) -> tuple[str, int] | None:
    """Złożone zeznanie roczne, które obejmuje wpłatę: jego nazwa i rok.

    Nowa wpłata (`zapisana=False`) z datą w dniu złożenia albo później zostaje poza zeznaniem, więc przechodzi.
    Wpłata, która już jest w rejestrze (`zapisana=True`: usunięcie, zmiana rodzaju albo okresu), z datą w dniu
    złożenia mogła wejść do pliku, a program tego nie wie, więc ten dzień też jest blokowany.

    Każdy rodzaj liczy się do innego zeznania, zgodnie z sumami w `podatki/wplaty.py`.
    Składka zdrowotna odlicza się kasowo w roku daty wpłaty, w PIT-36L i w PIT-28 (zeznanie
    skalowe jej nie odlicza). Zaliczka PIT liczy się per okres w roku okresu i wchodzi do
    PIT-36L, PIT-36 albo PIT-28. Zaliczka ryczałtu (poz. 236 PIT-28) liczy się per okres w roku okresu
    i wchodzi tylko do PIT-28. Zaliczka CIT liczy się per okres w roku początku okresu
    obrotowego i wchodzi do CIT-8. VAT i DRA nie wchodzą do żadnego zeznania rocznego.
    `okres` musi być już sprawdzony przez `wplaty.sprawdz_okres`. Zaliczka CIT z podanym
    `okres_obrotowy_id` idzie do roku tego okresu (miesiąc graniczny), a bez niego do roku okresu,
    w którym leży pierwszy dzień miesiąca.
    """
    kandydaci: tuple[tuple[str, str], ...]
    if rodzaj == wplaty.RODZAJ_SKLADKA_ZDROWOTNA:
        rok = data_wplaty.year
        kandydaci = (
            (zlozenia_model.WARUNEK_PIT36L, "PIT-36L"),
            (zlozenia_model.WARUNEK_PIT28, "PIT-28"),
        )
    elif rodzaj == wplaty.RODZAJ_ZALICZKA_PIT:
        rok = int(okres[:4])
        kandydaci = (
            (zlozenia_model.WARUNEK_PIT36L, "PIT-36L"),
            (zlozenia_model.WARUNEK_PIT36, "PIT-36"),
            (zlozenia_model.WARUNEK_PIT28, "PIT-28"),
        )
    elif rodzaj == wplaty.RODZAJ_ZALICZKA_RYCZALTU:
        rok = int(okres[:4])
        kandydaci = ((zlozenia_model.WARUNEK_PIT28, "PIT-28"),)
    elif rodzaj == wplaty.RODZAJ_ZALICZKA_CIT:
        # Zaliczka za miesiąc graniczny idzie do roku okresu, który właściciel wskazał; bez
        # wskazania pierwszy dzień miesiąca, jak dla każdego miesiąca w jednym okresie.
        okres_obrotowy: ksiegi_model.OkresObrotowy | None
        if okres_obrotowy_id is not None:
            okres_obrotowy = ksiegi_model.okres_po_id(conn, okres_obrotowy_id)
        else:
            okres_obrotowy = ksiegi_model.okres_dla_daty(conn, date(int(okres[:4]), int(okres[5:]), 1))
        if okres_obrotowy is None:
            return None
        rok = okres_obrotowy.data_od.year
        kandydaci = ((zlozenia_model.WARUNEK_CIT8, "CIT-8"),)
    elif rodzaj == wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA:
        # Odliczenie kasowe: składka wchodzi do zeznania roku dnia wpłaty, w każdej
        # formie opodatkowania (art. 26 ust. 1 pkt 2 ustawy o PIT, art. 11 ustawy o ryczałcie).
        rok = data_wplaty.year
        kandydaci = (
            (zlozenia_model.WARUNEK_PIT36L, "PIT-36L"),
            (zlozenia_model.WARUNEK_PIT36, "PIT-36"),
            (zlozenia_model.WARUNEK_PIT28, "PIT-28"),
        )
    else:
        return None
    for warunek, nazwa in kandydaci:
        zlozenia = zlozenia_model.daty_zlozen_warunkiem(conn, warunek, str(rok))
        # Wpłata z datą po złożeniu nie zmienia zapisanego pliku zeznania, więc zostaje poza nim. Przy korekcie
        # liczy się ostatnie złożenie, bo korekta mogła już objąć wpłatę zrobioną po pierwszym zeznaniu. Jest to
        # rzeczywista data złożenia: uznanie zeznania za złożone 15 lutego (art. 45 ust. 1 ustawy o PIT)
        # dotyczy terminu zaległości i odsetek, a nie tego, co już weszło do pliku.
        if zlozenia and (data_wplaty < zlozenia[-1] or (zapisana and data_wplaty == zlozenia[-1])):
            return nazwa, rok
    return None


def _sprawdz_usuniecie_wplaty(conn: sqlite3.Connection, wplata: wplaty.Wplata) -> None:
    """Odmawia usunięcia wpłaty wchodzącej do złożonego zeznania rocznego, z wpisem KPiR albo będącej
    ratą okresu, którego inna rata ma wpis KPiR. Potwierdzenie przelewu nie blokuje usunięcia: potwierdzenie
    zostaje w rejestrze dokumentów (`_odepnij_potwierdzenia_wplaty`). Wpłatę z dekretem zapłaty odmowa nie
    obejmuje: jej usunięcie idzie razem z storno dekretu (`_stornuj_dekret_wplaty`).

    Zamknięcie miesiąca KPiR tego nie zmienia: wpłata jest zdarzeniem kasowym, a nie zapisem księgi.
    """
    zeznanie = _zeznanie_obejmujace_wplate(
        conn,
        rodzaj=wplata.rodzaj,
        data_wplaty=wplata.data_wplaty,
        okres=wplata.okres,
        okres_obrotowy_id=wplata.okres_obrotowy_id,
        zapisana=True,
    )
    if zeznanie is not None:
        nazwa, rok = zeznanie
        raise NieprawidloweDaneError(
            f"Wpłata {wplata.id} ({wplata.rodzaj}) z datą {wplata.data_wplaty:%d.%m.%Y} nie jest późniejsza niż złożenie "
            f"zeznania {nazwa} za {rok}. Program nie usuwa ani nie cofa wpłaty, która mogła wejść do złożonego zeznania.\n"
            "CO ZROBIĆ: wpłata zostaje w rejestrze; zmiana podstawy zeznania wymaga korekty zeznania "
            "poza programem.",
            kod="podatki.wplata_zlozone_zeznanie",
        )
    if wplata.kpir_wpis_id is not None:
        # KPiR się dopisuje, nie usuwa: program nie ma storna wpisu KPiR. Bez wpłaty wpis zostałby
        # bez śladu zapłaty, a ponowny zapis księgowałby koszt drugi raz.
        raise NieprawidloweDaneError(
            f"Wpłata {wplata.id} ({wplata.rodzaj}) ma wpis KPiR kol. 15 (#{wplata.kpir_wpis_id}). "
            "Program nie ma storna wpisu KPiR, więc nie usuwa ani nie cofa tej wpłaty.\n"
            "CO ZROBIĆ: wpłata zostaje w rejestrze jako ślad zapłaty. Korektę wpisu KPiR robi się "
            "poza programem.",
            kod="podatki.wplata_wpis_kpir",
        )
    rata = next(
        (
            w
            for w in wplaty.lista(conn)
            if w.id != wplata.id
            and w.rodzaj == wplata.rodzaj
            and w.okres == wplata.okres
            and w.kpir_wpis_id is not None
        ),
        None,
    )
    if rata is not None:
        # Usunięcie raty zostawiłoby w KPiR pełny koszt przy niepełnej zapłacie (art. 22 ust. 6bb PIT).
        raise NieprawidloweDaneError(
            f"Wpłata {wplata.id} ({wplata.rodzaj}) jest ratą okresu {wplata.okres}, a wpłata {rata.id} "
            f"tego okresu ma wpis KPiR kol. 15 (#{rata.kpir_wpis_id}), który liczy całą należność. "
            "Usunięcie raty zostawiłoby pełny koszt w KPiR przy niepełnej zapłacie.\n"
            "CO ZROBIĆ: wpłata zostaje w rejestrze. Wpis KPiR okresu zostaje, więc raty nie usuwa się osobno.",
            kod="podatki.wplata_rata_okresu_z_wpisem",
        )


_ZDANIE_PLIK_ZOSTAJE = (
    "Potwierdzenie przelewu (plik) zostało w rejestrze dokumentów. Przypiąć je można, dołączając ten sam plik "
    "przy wpisywaniu poprawnej wpłaty: `podatki wplata dodaj --plik`."
)


def _odepnij_potwierdzenia_wplaty(conn: sqlite3.Connection, wplata: wplaty.Wplata) -> bool:
    """Zdejmuje powiązanie potwierdzenia przelewu z usuwaną wpłatą. Plik zostaje w rejestrze dokumentów, bo to
    dowód zapłaty, który można przypiąć do poprawnej wpłaty. Zwraca `True`, gdy wpłata miała potwierdzenie."""
    dokumenty = dokumenty_model.po_encji(conn, encja_typ="wplata", encja_id=wplata.id)
    for dokument in dokumenty:
        dokumenty_model.odwiaz(conn, dokument.id)
    return wplata.dokument_id is not None or bool(dokumenty)


def _stornuj_dekret_wplaty(cfg: Konfiguracja, conn: sqlite3.Connection, wplata: wplaty.Wplata) -> None:
    """Storno czerwone dekretu zapłaty wpłaty; wołający robi to w tej samej transakcji co usunięcie
    wiersza. Storno dziedziczy datę operacji po dekrecie, więc zamknięty miesiąc dekretu zamyka
    też storno: wtedy odmowa, a nie wyjątek z bazy. Dekret już stornowany (ręcznie, `ksiegi dekret
    storno`) nie dostaje drugiego storna: księgi są już po korekcie, więc zostaje tylko wiersz wpłaty."""
    dekret_id = wplata.dekret_id
    wiersz = conn.execute(
        "SELECT data_zaksiegowania, status FROM dekret WHERE id = ?", (dekret_id,)
    ).fetchone() if dekret_id is not None else None
    if dekret_id is None or wiersz is None:
        raise NieprawidloweDaneError(
            f"Wpłata {wplata.id} wskazuje dekret, którego nie ma w księgach. Program nie usuwa "
            "wpłaty bez ustalenia, co z nim zrobić.",
            kod="podatki.wplata_dekret_brak",
        )
    if wiersz[1] == "stornowany":
        return
    data = date.fromisoformat(str(wiersz[0]))
    if zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, data.strftime("%Y-%m")):
        raise NieprawidloweDaneError(
            f"Wpłata {wplata.id} jest zaksięgowana dekretem #{dekret_id} z {data:%d.%m.%Y}, a jej "
            "miesiąc jest zamknięty. Storno nie powstaje w zamkniętym okresie.\n"
            "CO ZROBIĆ: wpłata zostaje w rejestrze. Cofnięcie jest możliwe po otwarciu okresu albo "
            "korektą poza programem.",
            kod="podatki.wplata_okres_zamkniety",
        )
    ksiegi_dziennik.stornuj_czerwonym(
        conn,
        dekret_id=dekret_id,
        data_zaksiegowania=data,
        opis=f"Storno wpłaty {wplata.id} (cofnięcie błędnie wpisanej wpłaty)",
    )


def usun_wplate(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    id_wplaty: int,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> str | None:
    """Usuwa wpłatę z rejestru. Usunięcie jest GORSZYM przypadkiem
    niż zapis, nie lżejszym: po zapisie zostaje wiersz, który widać, po
    usunięciu nie zostaje nic — wpłata, która zniknęła bez śladu, jest
    nieodróżnialna od wpłaty, której nigdy nie było. Dlatego `dane_przed`
    niesie PEŁNY stan sprzed usunięcia — to jedyny egzemplarz tej
    informacji, jaki przetrwa (`podatki.wplaty.usun` kasuje wiersz bez
    stornowania, patrz docstring tamtego modułu).

    Nkup zdjęty przez wpłatę w terminie wraca w tej samej transakcji, gdy po usunięciu składki nie są opłacone
    w terminie. Zwraca zdanie o nkup (przywrócony albo co zrobić), a `None`, gdy nie ma czego przywracać. `dzisiaj`
    to dzień przywrócenia, domyślnie dziś."""
    zdanie: str | None = None
    plik_zostaje = False
    with operacja(conn, kontekst), transakcja(conn):
        # Odczyt wewnątrz transakcji: stan, który trafia do `dane_przed`,
        # to stan z chwili usunięcia, nie sprzed `BEGIN IMMEDIATE`.
        istniejaca = next((w for w in wplaty.lista(conn) if w.id == id_wplaty), None)
        # Wpłata wskazana przez decyzję o propozycji bankowej: klucz obcy nie pozwoli
        # jej usunąć, a surowy błąd SQLite nie mówi, co zrobić. Jedyną drogą jest
        # cofnięcie decyzji, które usuwa wpłatę utworzoną albo tylko odpina dowiązaną.
        z_decyzji = conn.execute(
            "SELECT pozycja_id FROM bank_propozycja_wplata WHERE wplata_id = ?", (id_wplaty,)
        ).fetchone()
        if z_decyzji is not None:
            raise NieprawidloweDaneError(
                f"Wpłata {id_wplaty} jest wskazana przez decyzję o propozycji bankowej (pozycja "
                f"wyciągu #{z_decyzji[0]}). Cofnij tę decyzję: python -m eliczydlo bank propozycje "
                f"cofnij --pozycja {z_decyzji[0]}, albo na ekranie Bank w sekcji „Rozstrzygnięte propozycje "
                "wpisów” (przycisk „Cofnij decyzję”).",
                kod="podatki.wplata_z_decyzji_bankowej",
            )
        if istniejaca is not None:
            _sprawdz_usuniecie_wplaty(conn, istniejaca)
            # Import leniwy: `uslugi.zus` przez `uslugi.kpir` i `rozliczenie` wraca do tego modułu.
            from eliczydlo.uslugi import odwrocenie_nkup as uslugi_odwrocenie_nkup

            uslugi_odwrocenie_nkup.cofnij_przy_usunieciu_wplaty(cfg, conn, wplata=istniejaca)
            if istniejaca.dekret_id is not None:
                # Cofnięcie w jednej transakcji: storno dekretu zapłaty, potem usunięcie wiersza
                # wpłaty, czyli zdjęcie powiązania. Odmowa w zamkniętym okresie przerywa całość.
                _stornuj_dekret_wplaty(cfg, conn, istniejaca)
            plik_zostaje = _odepnij_potwierdzenia_wplaty(conn, istniejaca)
        wplaty.usun(conn, id_wplaty)
        dziennik.zapisz(
            conn,
            operacja="wplata_usunieta",
            encja="wplata",
            encja_id=id_wplaty,
            dane_przed=(
                {
                    "rodzaj": istniejaca.rodzaj,
                    "data_wplaty": istniejaca.data_wplaty.isoformat(),
                    "okres": istniejaca.okres,
                    "kwota": str(istniejaca.kwota),
                    "uwagi": istniejaca.uwagi,
                    "dokument_id": istniejaca.dokument_id,
                }
                if istniejaca is not None
                else None
            ),
        )
        if istniejaca is not None:
            # Import leniwy: `uslugi.place` importuje ten moduł.
            from eliczydlo.uslugi import place as uslugi_place

            zdanie = uslugi_place.przywroc_nkup_po_usunieciu_wplaty(
                cfg, conn, kontekst=kontekst, wplata=istniejaca, dzisiaj=dzisiaj or date.today()
            )
    if plik_zostaje:
        zdanie = f"{zdanie} {_ZDANIE_PLIK_ZOSTAJE}" if zdanie else _ZDANIE_PLIK_ZOSTAJE
    return zdanie


@dataclass(frozen=True)
class WynikPrzeklasyfikowania:
    id: int
    #: Zdanie po zmianie, to samo w oknie, na stronie i w CLI.
    zdanie: str


def przeklasyfikuj_zaliczke_na_ryczalt(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    id_wplaty: int,
    *,
    kontekst: Kontekst,
    potwierdzono: bool,
) -> WynikPrzeklasyfikowania:
    """Zmienia rodzaj wpłaty `zaliczka_pit` za miesiąc na ryczałcie na `zaliczka_ryczaltu`.

    Kwota, data wpłaty, okres, potwierdzenie przelewu i powiązanie z wyciągiem zostają. Zmienia się
    rodzaj w wierszu wpłaty i, gdy wpłata jest wskazana przez decyzję bankową, także rodzaj tej decyzji.
    Dziennik dostaje stary i nowy rodzaj. Program nie wie, czy urząd zaksięgował wpłatę na symbol PIT,
    dlatego zmiana wymaga potwierdzenia użytkownika i zdanie po wyniku przypomina o wyjaśnieniu w urzędzie.
    Złożone zeznanie, do którego wpłata wchodzi jako zaliczka PIT, blokuje zmianę (jak usunięcie)."""
    uslugi_kpir.wymagaj_kpir(cfg)
    if not potwierdzono:
        raise NieprawidloweDaneError(
            "Zmiana rodzaju wpłaty wymaga potwierdzenia, że wpłata była zaliczką ryczałtu za ten miesiąc.\n"
            "CO ZROBIĆ: powtórz polecenie z `--potwierdzam` albo potwierdź zmianę w oknie Podatki.",
            kod="podatki.przeklasyfikowanie_bez_potwierdzenia",
        )
    with operacja(conn, kontekst), transakcja(conn):
        wplata = next((w for w in wplaty.lista(conn) if w.id == id_wplaty), None)
        if wplata is None:
            raise NieprawidloweDaneError(
                f"Nie ma wpłaty o numerze {id_wplaty}, więc nie ma czego przeklasyfikować.", kod="podatki.wplata"
            )
        if wplata.rodzaj != wplaty.RODZAJ_ZALICZKA_PIT:
            raise NieprawidloweDaneError(
                f"Wpłata {id_wplaty} ma rodzaj „{wplata.rodzaj}”. Zmienić można tylko zaliczkę PIT na zaliczkę ryczałtu.",
                kod="podatki.przeklasyfikowanie_rodzaju",
            )
        if not _miesiac_na_ryczalcie(conn, wplata.okres, cfg.data_rozpoczecia):
            raise NieprawidloweDaneError(
                f"Wpłata {id_wplaty} jest za {wplata.okres}, a ten miesiąc nie jest na ryczałcie, więc nie jest "
                "zaliczką ryczałtu.",
                kod="podatki.przeklasyfikowanie_nie_ryczalt",
            )
        zeznanie = _zeznanie_obejmujace_wplate(
            conn, rodzaj=wplata.rodzaj, data_wplaty=wplata.data_wplaty, okres=wplata.okres, zapisana=True
        )
        if zeznanie is not None:
            nazwa, rok = zeznanie
            raise NieprawidloweDaneError(
                f"Wpłata {id_wplaty} z datą {wplata.data_wplaty:%d.%m.%Y} nie jest późniejsza niż złożenie zeznania {nazwa} "
                f"za {rok}. Program nie zmienia rodzaju wpłaty, która mogła wejść do złożonego zeznania.\n"
                "CO ZROBIĆ: zmiana podstawy zeznania wymaga korekty zeznania poza programem.",
                kod="podatki.wplata_zlozone_zeznanie",
            )
        wplaty.zmien_rodzaj(conn, id_wplaty, wplaty.RODZAJ_ZALICZKA_RYCZALTU)
        stan_przed = _stan_wplaty_dziennika(wplata)
        stan_po = {**stan_przed, "rodzaj": wplaty.RODZAJ_ZALICZKA_RYCZALTU}
        dziennik.zapisz(
            conn,
            operacja="wplata_przeklasyfikowana",
            encja="wplata",
            encja_id=id_wplaty,
            dane_przed=stan_przed,
            dane_po=stan_po,
        )
    return WynikPrzeklasyfikowania(
        id=id_wplaty,
        zdanie=(
            f"Wpłata {id_wplaty} za {wplata.okres} ({formatuj_kwote(wplata.kwota)} zł) jest zaliczką "
            "ryczałtu, a nie zaliczką PIT. Program nie zmienia tego, co przyjął urząd: jeśli urząd "
            "zaksięgował ją na symbol PIT, wyjaśnij to w urzędzie."
        ),
    )


def _stan_wplaty_dziennika(w: wplaty.Wplata) -> dict[str, str | int | None]:
    return {
        "rodzaj": w.rodzaj,
        "data_wplaty": w.data_wplaty.isoformat(),
        "okres": w.okres,
        "kwota": str(w.kwota),
        "uwagi": w.uwagi,
        "dokument_id": w.dokument_id,
    }


# --- Zakładka "Składka zdrowotna i ZUS" ---


@dataclass(frozen=True)
class RubrykaWyliczenia:
    """Jedna rubryka karty „Jak obliczono składkę?” (zakładka „Składka
    zdrowotna i ZUS”).

    `zrodlo` jest NIEPUSTE dokładnie wtedy, gdy wartość pochodzi z reguły
    przepisowej (`podatki.rejestr_regul`) — to ono steruje pokazaniem
    linku `Pokaż źródła ›` przy rubryce. Wartości policzone wprost z księgi (dochód
    podstawy, miesiąc podstawy, sama składka należna) mają `zrodlo`
    puste — nie są regułą, więc nie mają czego pokazać pod linkiem.

    `klucz` niesie klucz `rejestr_regul`, którym POLICZONO tę
    rubrykę — puste tam, gdzie `zrodlo` jest puste, z tego samego powodu.
    Bez tego pola link `Pokaż źródła ›` nie miałby czym zawołać
    `uslugi.podatki.zrodla_reguly(cfg, conn, klucz, na_dzien)`: klucz
    pierwszej rubryki („Stopa składki”) NIE jest stałą — zależy od
    profilu podatkowego miesiąca (`SkladkaMiesieczna.stopa_klucz`, skala
    kontra liniowy) — więc `gui/**` nie może go odtworzyć sam, nawet
    znając samą etykietę rubryki."""

    etykieta: str
    wartosc: str
    zrodlo: str
    klucz: str
    #: `wartosc` jako `Decimal` tam, gdzie rubryka jest kwotą (nie stopą ani miesiącem).
    wartosc_dec: Decimal | None = None


@dataclass(frozen=True)
class WierszMiesiacaSkladki:
    miesiac: str
    podstawa_wymiaru: str
    stopa: str
    skladka_nalezna: str
    wplacono: str
    do_zaplaty: str
    termin_platnosci: str
    status_platnosci: str
    #: `status_platnosci` z flagą „po terminie od N dni”, gotowy do
    #: pokazania. Osobne pole, a nie dopisek do `status_platnosci`: status
    #: zostaje jednym z czterech stanów zakładek „Składka zdrowotna i ZUS”
    #: i „Płatności”.
    status_z_flaga: str
    #: Kwoty miesiąca jako `Decimal` (ekran WWW); napisy wyżej zostają dla okna.
    podstawa_wymiaru_dec: Decimal | None = None
    skladka_nalezna_dec: Decimal | None = None
    wplacono_dec: Decimal | None = None
    do_zaplaty_dec: Decimal | None = None


@dataclass(frozen=True)
class DaneSkladkiZdrowotnej:
    miesiac: str
    skladka_do_zaplaty: str
    termin_platnosci: str
    status_platnosci: str
    #: `status_platnosci` z flagą „po terminie od N dni”, gotowy do pokazania.
    status_z_flaga: str
    wyliczenie: tuple[RubrykaWyliczenia, ...]
    wyjasnienie_skladek_spolecznych: str
    zastrzezenie_skladka_zdrowotna: str
    kod_tytulu_ubezpieczenia_dra: str
    dra_okres: str
    dra_termin_zlozenia: str
    wplaty: tuple[WierszWplaty, ...]
    miesiace: tuple[WierszMiesiacaSkladki, ...]
    #: `skladka_do_zaplaty` jako `Decimal`: należna za miesiąc minus wpłacona za ten miesiąc, nie mniej niż 0.
    skladka_do_zaplaty_dec: Decimal | None = None


def dane_skladki_zdrowotnej(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    miesiac: str,
    *,
    dzisiaj: date | None = None,
) -> DaneSkladkiZdrowotnej:
    """Komplet danych zakładki „Składka zdrowotna i ZUS” — czysty
    ODCZYT, nic tutaj nie mutuje bazy ani nie zostawia wpisu w dzienniku.

    Reużywa `dane_zaliczki` zamiast liczyć składkę drugi raz — kafel
    „Składka zdrowotna do zapłaty” ma pokazać DOKŁADNIE tę samą kwotę, jaką
    liczy zakładka PIT-36L dla tego samego miesiąca; dwa niezależne
    wywołania `deklaracja.skladka_za_miesiac_wg_profilu` rozjechałyby się
    przy pierwszej poprawce przepisu.

    Stopa składki (karta i tabela niżej,) NIE jest czytana tu drugi
    raz niezależnie — pochodzi z `SkladkaMiesieczna.stopa`/`.stopa_klucz`,
    tych samych, którymi `podatki.skladka_roczna.skladki_miesieczne`
    policzyła `skladka`. Osobny odczyt `rejestr_regul.SKLADKA_ZDROWOTNA
    _STAWKA` (zawsze liniowy, niezależny od kwoty) był dokładnie tym
    defektem, który zamyka: etykieta „Stopa składki” i kwota
    „Składka należna” mogły przez to pokazywać dwie NIEZGODNE ze sobą
    liczby dla podatnika na skali."""
    uslugi_kpir.wymagaj_kpir(cfg)
    sprawdz_okres_w_zakresie_dzialalnosci(cfg, miesiac)
    sprawdz_okres_nie_po_zakonczeniu(cfg, conn, miesiac)
    dzisiaj = dzisiaj or date.today()
    rok = int(miesiac[:4])
    pierwszy_dzien = date(rok, int(miesiac[5:7]), 1)

    dane_zalicz = dane_zaliczki(cfg, conn, miesiac)
    wynik = dane_zalicz.wynik
    liniowiec = _odlicza_zdrowotna_w_zaliczce(cfg, conn, miesiac)

    # Tabela "miesiąc po miesiącu" — miesiące roku składkowego od początku
    # działalności do `miesiac` włącznie, malejąco (najnowszy pierwszy),
    # zgodnie z kolejnością na makiecie ("08.2026 … 05.2026"). Policzona
    # PRZED kartą `wyliczenie` niżej: karta czyta stopę miesiąca
    # `miesiac` z tej samej tabeli, zamiast odczytywać ją osobno.
    rok_skladkowy = skladka_roczna.rok_skladkowy_dla(miesiac)
    wszystkie_miesiace = skladka_roczna.skladki_miesieczne(
        conn,
        rok_skladkowy=rok_skladkowy,
        data_rozpoczecia=cfg.data_rozpoczecia,
        dzis=dzisiaj,
        data_zakonczenia=cfg.data_zakonczenia,
        do_miesiaca=miesiac,
    )
    miesiace_wg_nazwy = {m.miesiac: m for m in wszystkie_miesiace}
    if miesiac not in miesiace_wg_nazwy:
        # Styczeń na ryczałcie wypada z sum roku składkowego (`skladki_miesieczne`), więc tej tabeli nie ma.
        raise PodatkiError(
            f"Składki za {miesiac} program nie liczy w tym widoku: miesiąc jest na ryczałcie i nie wchodzi do "
            "sumy roku składkowego. Jego składkę liczy rozliczenie ryczałtu.",
            kod="podatki.forma_opodatkowania_nieobslugiwana",
        )
    # Odmowy wyżej gwarantują start (`cfg.data_rozpoczecia`) <= miesiac <= koniec (miesiąc
    # `data_zakonczenia`, jeśli jest). `skladki_miesieczne` pomija miesiące po końcu, więc wpis
    # dla `miesiac` tu zawsze jest, a `KeyError` oznaczałby błąd programu, nie stan danych.
    miesiac_biezacy = miesiace_wg_nazwy[miesiac]
    stopa = rejestr_regul.obowiazujaca(miesiac_biezacy.stopa_klucz, pierwszy_dzien)
    minimum = rejestr_regul.obowiazujaca(rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, pierwszy_dzien)
    limit_odliczenia = rejestr_regul.obowiazujaca(
        rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY, pierwszy_dzien
    )

    termin = _termin_okresu(miesiac, 20)
    wplacono_miesiac = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=rok
    ).get(miesiac, Decimal("0"))
    status = _status_platnosci(wynik.skladka_zdrowotna, wplacono_miesiac)
    # Limit odliczenia dotyczy tylko liniowca, więc na skali rubryki nie ma.
    limit_rubryka = (
        (
            RubrykaWyliczenia(
                etykieta="Limit rocznego odliczenia",
                wartosc=f"{formatuj_kwote(limit_odliczenia.wartosc)} zł",
                zrodlo=limit_odliczenia.zrodlo,
                klucz=rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
                wartosc_dec=limit_odliczenia.wartosc,
            ),
        )
        if liniowiec
        else ()
    )

    wyliczenie = (
        RubrykaWyliczenia(
            etykieta="Stopa składki",
            wartosc=formatuj_procent(stopa.wartosc),
            zrodlo=stopa.zrodlo,
            klucz=miesiac_biezacy.stopa_klucz,
        ),
        RubrykaWyliczenia(
            etykieta="Minimalna podstawa/składka",
            wartosc=f"{formatuj_kwote(minimum.wartosc)} zł",
            zrodlo=minimum.zrodlo,
            klucz=rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM,
            wartosc_dec=minimum.wartosc,
        ),
        *limit_rubryka,
        RubrykaWyliczenia(
            etykieta="Miesiąc podstawy naliczenia",
            wartosc=wynik.miesiac_podstawy_skladki,
            zrodlo="",
            klucz="",
        ),
        RubrykaWyliczenia(
            etykieta="Dochód podstawy naliczenia",
            wartosc=f"{formatuj_kwote(wynik.dochod_podstawy_skladki)} zł",
            zrodlo="",
            klucz="",
            wartosc_dec=wynik.dochod_podstawy_skladki,
        ),
        RubrykaWyliczenia(
            etykieta="Składka należna za miesiąc",
            wartosc=f"{formatuj_kwote(wynik.skladka_zdrowotna)} zł",
            zrodlo="",
            klucz="",
            wartosc_dec=wynik.skladka_zdrowotna,
        ),
    )

    wiersze: list[WierszMiesiacaSkladki] = []
    sumy_po_latach: dict[int, dict[str, Decimal]] = {}
    for m in wszystkie_miesiace:
        rok_m = int(m.miesiac[:4])
        if rok_m not in sumy_po_latach:
            sumy_po_latach[rok_m] = wplaty.sumy_po_okresach(
                conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=rok_m
            )
        wplacono_m = sumy_po_latach[rok_m].get(m.miesiac, Decimal("0"))
        wiersze.append(
            WierszMiesiacaSkladki(
                miesiac=m.miesiac,
                podstawa_wymiaru=f"{formatuj_kwote(m.dochod_podstawy)} zł",
                stopa=formatuj_procent(m.stopa),
                skladka_nalezna=f"{formatuj_kwote(m.skladka)} zł",
                wplacono=f"{formatuj_kwote(wplacono_m)} zł",
                do_zaplaty=f"{formatuj_kwote(max(m.skladka - wplacono_m, Decimal('0')))} zł",
                termin_platnosci=_termin_okresu(m.miesiac, 20).isoformat(),
                status_platnosci=_status_platnosci(m.skladka, wplacono_m),
                status_z_flaga=_status_z_flaga(
                    _status_platnosci(m.skladka, wplacono_m),
                    _termin_okresu(m.miesiac, 20),
                    dzisiaj,
                ),
                podstawa_wymiaru_dec=m.dochod_podstawy,
                skladka_nalezna_dec=m.skladka,
                wplacono_dec=wplacono_m,
                do_zaplaty_dec=max(m.skladka - wplacono_m, Decimal("0")),
            )
        )
    wiersze.reverse()

    ewidencja = dane_ewidencji_wplat(cfg, conn, rok, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA)
    # Kafel „do zapłaty” pokazuje to samo, co wiersz tabeli za `miesiac`: należna minus wpłacona.
    do_zaplaty_miesiac = max(wynik.skladka_zdrowotna - wplacono_miesiac, Decimal("0"))

    return DaneSkladkiZdrowotnej(
        miesiac=miesiac,
        skladka_do_zaplaty=f"{formatuj_kwote(do_zaplaty_miesiac)} zł",
        termin_platnosci=termin.isoformat(),
        status_platnosci=status,
        wyliczenie=wyliczenie,
        wyjasnienie_skladek_spolecznych=_tekst_skladek_karty(wynik)
        + _zdanie_o_zerowych_skladkach(
            wynik.kod_tytulu_skladek, wynik.skladki_spoleczne_miesiac, wynik.skladki_wakacje
        )
        + skladki_spoleczne.zdanie_o_dobrowolnych_skladkach_wspolnika(
            conn, wynik.miesiac, wynik.kod_tytulu_skladek
        ),
        zastrzezenie_skladka_zdrowotna=(
            deklaracja.ZASTRZEZENIE_SKLADKA_NALEZNA_NIE_ZAPLACONA if liniowiec else ""
        ),
        kod_tytulu_ubezpieczenia_dra=podatki_kody_tytulu.do_czytania_albo_brak(wynik.kod_tytulu_skladek),
        dra_okres=miesiac,
        dra_termin_zlozenia=termin.isoformat(),
        wplaty=ewidencja.pozycje,
        miesiace=tuple(wiersze),
        skladka_do_zaplaty_dec=do_zaplaty_miesiac,
        status_z_flaga=_status_z_flaga(status, termin, dzisiaj),
    )


def prog_uzasadnienia_korekty(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, na_dzien: date
) -> Decimal:
    """Próg nadpłaty z art. 81 § 2b Ordynacji podatkowej obowiązujący `na_dzien`.

    Okno i strona piszą tę kwotę przy polu uzasadnienia korekty. Odmowę przy zapisie
    (`podatki.korekta.sprawdz`) liczy się z tego samego klucza rejestru, więc napis
    i odmowa nie mogą się rozjechać. Brak reguły na ten dzień to odmowa rejestru,
    a nie wartość zastępcza."""
    return rejestr_regul.wartosc(rejestr_regul.KOREKTA_PROG_UZASADNIENIA, na_dzien)


def zrodla_reguly(
    cfg: Konfiguracja, conn: sqlite3.Connection, klucz: str, na_dzien: date
) -> tuple[Regula, ...]:
    """Opakowanie `podatki.rejestr_regul.obowiazujaca` pod link
    `Pokaż źródła ›` — `gui/**` nie ma importować modułu
    rejestru reguł wprost, tylko wołać ten adapter warstwy usług, tak jak
    już robi to z modułem stawek rocznych.

    Rzuca `podatki.brak_reguly`, gdy dla `klucz` nie ma
    zakodowanej wartości na `na_dzien` — bez cichego podstawienia."""
    return (rejestr_regul.obowiazujaca(klucz, na_dzien),)


def zapisz_wydruk_skladki(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok_skladkowy: int, dzis: date
) -> Path:
    """Zapisuje tabelę „składki miesiąc po miesiącu” roku składkowego
    `rok_skladkowy` do pliku — obsługa przycisku `Drukuj podsumowanie`
    na zakładce „Składka zdrowotna i ZUS”.

    Wyliczenie i tekst pochodzą z `podatki.skladka_roczna.formatuj_podglad`
    — TA sama zakładka NIE robi rocznego rozliczenia składki (dopłata /
    nadpłata to zakładka `Rozliczenie roczne`, `podatki.skladka_roczna
    .wylicz`/`formatuj_wydruk`) — dlatego tu zawsze `formatuj_podglad`,
    nigdy `formatuj_wydruk`.

    Ścieżka i nazwa pliku idą wzorem `gui.polecenia.zapisz_wydruk_zaliczki`
    / `zapisz_wydruk_pit36l`: `cfg.sciezka("biezace") / rok / "deklaracje"` —
    jedno miejsce na dysku, niezależnie od powłoki, która wygenerowała
    plik."""
    uslugi_kpir.wymagaj_kpir(cfg)
    miesiac_startowy = cfg.data_rozpoczecia.strftime("%Y-%m")
    miesiace = skladka_roczna.skladki_miesieczne(
        conn,
        rok_skladkowy=rok_skladkowy,
        data_rozpoczecia=cfg.data_rozpoczecia,
        dzis=dzis,
        data_zakonczenia=cfg.data_zakonczenia,
    )
    if not miesiace:
        raise PodatkiError(
            f"Działalność zaczyna się w {miesiac_startowy}, czyli po końcu roku "
            f"składkowego {rok_skladkowy}/{rok_skladkowy + 1} — nie ma czego "
            "wydrukować.", kod="podatki.rozliczenie_niemozliwe"
        )
    powod = (
        "ten ekran pokazuje wyłącznie składki miesiąc po miesiącu — pełne "
        "rozliczenie roczne (dopłata albo nadpłata) liczy osobno zakładka "
        "„Rozliczenie roczne”."
    )
    tresc = skladka_roczna.formatuj_podglad(miesiace, rok_skladkowy=rok_skladkowy, powod=powod)

    katalog = cfg.sciezka("biezace") / str(rok_skladkowy) / "deklaracje"
    katalog.mkdir(parents=True, exist_ok=True)
    sciezka_pliku = katalog / f"{rok_skladkowy}-skladka-zdrowotna-podglad.md"
    sciezka_pliku.write_text(tresc, encoding="utf-8", newline="\n")
    return sciezka_pliku


def pobierz_dane_pit36_roczny(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int
) -> pit36_roczny.DaneRoczneP36:
    """Rozliczenie roczne PIT-36 (skala) — odpowiednik `gui.polecenia
    .pobierz_dane_pit36l_roczny` dla liniowca, ale w warstwie usług, nie
    w adapterze GUI: PIT-36L trafił do `gui/polecenia.py` z czasów sprzed
    tej warstwy i został tam z przyzwyczajenia, nie z wyboru —
    ten nowy odpowiednik idzie od razu tam, gdzie dziś powinien.

    Bez `kontekst` celowo: `pit36_roczny.wylicz` jest WYŁĄCZNIE odczytem
    (żadnej mutacji bazy), więc nie potrzebuje koperty operacji — ten sam
    kształt co `zrodla_reguly` wyżej. `cfg` przyjmuje WYŁĄCZNIE po to,
    żeby zapytać bramę `uslugi.kpir.wymagaj_kpir`: PIT-36 to
    podatek osoby fizycznej, a odmowa musi paść w usłudze, nie dopiero
    w dyspozytorze CLI. Podnosi odmowy `podatki.brak_stawek_dla_roku`,
    `kpir.rok_niekompletny` i `podatki.rok_o_formie_niejednolitej` bez
    zmiany typu — wołający (CLI/GUI) łapie je i pokazuje pod odbiorcę."""
    uslugi_kpir.wymagaj_kpir(cfg)
    return pit36_roczny.wylicz(
        conn, rok, od_dzialalnosci=cfg.data_rozpoczecia, data_zakonczenia=cfg.data_zakonczenia
    )


def zapisz_wydruk_pit36(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> Path:
    """Zapisuje wydruk PIT-36 (skala) za `rok` — odpowiednik `gui.
    polecenia.zapisz_wydruk_pit36l` dla liniowca. Ta sama ścieżka i ten
    sam wzorzec nazwy pliku (`cfg.sciezka("biezace") / rok / "deklaracje"`,
    patrz `zapisz_wydruk_skladki` wyżej) — jedno miejsce na dysku,
    niezależnie od tego, która forma opodatkowania i która powłoka
    wygenerowała plik."""
    uslugi_kpir.wymagaj_kpir(cfg)
    dane = pobierz_dane_pit36_roczny(cfg, conn, rok)
    tresc = pit36_roczny.formatuj_wydruk(dane)
    katalog = cfg.sciezka("biezace") / str(rok) / "deklaracje"
    katalog.mkdir(parents=True, exist_ok=True)
    sciezka_pliku = katalog / f"{rok}-pit36.md"
    sciezka_pliku.write_text(tresc, encoding="utf-8", newline="\n")
    return sciezka_pliku


def pobierz_dane_danina_solidarnosciowa(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int
) -> danina_solidarnosciowa.DaninaSolidarnosciowa:
    """Danina solidarnościowa za `rok` — ten sam kształt co `pobierz_
    dane_pit36_roczny` wyżej: bez `kontekst` celowo, bo
    `danina_solidarnosciowa.wylicz` jest WYŁĄCZNIE odczytem, a `cfg`
    wyłącznie dla bramy `uslugi.kpir.wymagaj_kpir`. Podnosi odmowy
    `podatki.brak_stawek_dla_roku`, `kpir.rok_niekompletny`,
    `podatki.brak_reguly` i `podatki.rok_o_formie_niejednolitej` bez zmiany typu —
    wołający (CLI/GUI) łapie je i pokazuje pod odbiorcę. Stan „danina nie
    jest należna" NIE jest wyjątkiem — to prawdziwa, częsta odpowiedź
    (`DaninaSolidarnosciowa.czy_nalezna is False`), patrz docstring tamtej
    funkcji."""
    uslugi_kpir.wymagaj_kpir(cfg)
    return danina_solidarnosciowa.wylicz(
        conn, rok, od_dzialalnosci=cfg.data_rozpoczecia, data_zakonczenia=cfg.data_zakonczenia
    )


def zapisz_wydruk_danina_solidarnosciowa(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int
) -> Path:
    """Zapisuje wydruk daniny solidarnościowej za `rok` — ten sam
    wzorzec ścieżki i nazwy co `zapisz_wydruk_pit36` wyżej (`cfg.
    sciezka("biezace") / rok / "deklaracje"`) — jedno miejsce na dysku,
    niezależnie od tego, czy danina wyszła należna, czy nie: wydruk
    powstaje w OBU przypadkach, bo „nie należy się" jest odpowiedzią wartą
    zapisania, nie brakiem wyniku."""
    uslugi_kpir.wymagaj_kpir(cfg)
    dane = pobierz_dane_danina_solidarnosciowa(cfg, conn, rok)
    tresc = danina_solidarnosciowa.formatuj_wydruk(dane)
    katalog = cfg.sciezka("biezace") / str(rok) / "deklaracje"
    katalog.mkdir(parents=True, exist_ok=True)
    sciezka_pliku = katalog / f"{rok}-danina-solidarnosciowa.md"
    sciezka_pliku.write_text(tresc, encoding="utf-8", newline="\n")
    return sciezka_pliku


# --- Zakładka "Płatności" ---

#: Nazwa odbiorcy wpłat składkowych — publiczna, bo kod QR przelewu
#: (`uslugi.przelew_qr`) wpina ją do kodu ZBP 2D dla składki zdrowotnej:
#: jedno źródło nazwy dla ekranu i dla kodu, nie dwa.
ODBIORCA_ZUS = "Zakład Ubezpieczeń Społecznych"

#: Numeru rachunku (mikrorachunek podatkowy, rachunek składkowy ZUS)
#: program świadomie NIE generuje — to usługa urzędu/ZUS, nie dana
# wyliczalna programem („zasada programu: brak
#: danych = odmowa, nie wartość zastępcza”). Stąd instrukcja zamiast
#: numeru rachunku.
_INSTRUKCJA_MIKRORACHUNEK = (
    "Wygeneruj mikrorachunek podatkowy na podatki.gov.pl, podając NIP {nip} — "
    "program NIE generuje samego numeru rachunku, to usługa urzędu."
)
_INSTRUKCJA_RACHUNEK_SKLADKOWY = (
    "Sprawdź numer rachunku składkowego w PUE/eZUS — program NIE generuje "
    "samego numeru rachunku, to usługa ZUS."
)


@dataclass(frozen=True)
class Zobowiazanie:
    rodzaj: str
    nazwa: str
    kwota: str
    wplacono: str
    do_zaplaty: str
    termin_platnosci: str
    status: str
    odbiorca: str
    nip: str
    symbol_formularza: str
    instrukcja_rachunku: str
    #: Kwoty jako `Decimal` (`None`, gdy stawek na rok jeszcze nie ma i napisy to „—”).
    kwota_dec: Decimal | None = None
    wplacono_dec: Decimal | None = None
    do_zaplaty_dec: Decimal | None = None


@dataclass(frozen=True)
class DanePlatnosci:
    okres: str
    do_zaplaty_razem: str
    po_terminie_razem: str
    #: Ile wpłat za okres ma wiązanie z pozycją wyciągu (`wplata.wyciag_pozycja_id`), np. '1 z 2',
    #: albo 'brak wpłat za okres' (`_uzgodnione_w_banku`). `bank.dopasowanie` dopasowuje pozycje
    #: wyciągu do FAKTUR, nie do wpłat podatkowych.
    liczba_uzgodnionych_w_banku: str
    zobowiazania: tuple[Zobowiazanie, ...]
    #: `do_zaplaty_razem` i `po_terminie_razem` jako `Decimal`.
    do_zaplaty_razem_dec: Decimal | None = None
    po_terminie_razem_dec: Decimal | None = None
    #: Zdania informacyjne spółki cywilnej (zaliczki wspólników), nie zobowiązania.
    informacje: tuple[str, ...] = ()


def _pozycja_kwotowa(
    kwota: Decimal | None, wplacono: Decimal, termin: date
) -> tuple[str, str, str, str, str]:
    """`(kwota, wplacono, do_zaplaty, termin, status)` gotowe do wstawienia
    w wiersz `Zobowiazanie`.

    `kwota=None` znaczy „stawek na ten rok jeszcze nie ma”
    (`podatki.brak_stawek_dla_roku`) — wtedy WSZYSTKIE kwoty
    pokazują „—”, nigdy 0,00 zł (pryncypium: brak danych = odmowa, nie
    wartość zastępcza). Termin zostaje policzony normalnie — to fakt
    kalendarzowy, niezależny od tego, czy stawki są znane."""
    if kwota is None:
        return "—", "—", "—", termin.isoformat(), "—"
    do_zaplaty = max(kwota - wplacono, Decimal("0"))
    if kwota <= 0:
        return (
            f"{formatuj_kwote(kwota)} zł",
            f"{formatuj_kwote(wplacono)} zł",
            f"{formatuj_kwote(do_zaplaty)} zł",
            "Nie dotyczy",
            "Nie dotyczy",
        )
    return (
        f"{formatuj_kwote(kwota)} zł",
        f"{formatuj_kwote(wplacono)} zł",
        f"{formatuj_kwote(do_zaplaty)} zł",
        termin.isoformat(),
        _status_platnosci(kwota, wplacono),
    )


def _kwoty_dec(kwota: Decimal | None, wplacono: Decimal) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    """`(kwota, wplacono, do_zaplaty)` jako `Decimal` — te same liczby, które
    `_pozycja_kwotowa` zamienia na napisy; `None` × 3, gdy kwoty nie znamy."""
    if kwota is None:
        return None, None, None
    return kwota, wplacono, max(kwota - wplacono, Decimal("0"))


def rozstrzygnij_odbiorce_urzedu_skarbowego(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    pierwszy_dzien_okresu: date,
    ostatni_dzien_okresu: date,
    data_wytworzenia: date,
) -> tuple[str | None, str]:
    """`(nazwa, komunikat)` urzędu skarbowego właściwego dla okresu, z
    jawną precedencją — warstwa MASZYNOWA rozstrzygnięcia: `nazwa` jest
    `None` dokładnie wtedy, gdy odbiorcy nie da się ustalić, a wtedy
    `komunikat` niesie powód odmowy. Kod QR przelewu (`uslugi.przelew_qr`)
    woła tę warstwę, bo odmowa ma tam ZATRZYMAĆ generowanie pliku; pozycje
    ekranów wołają `odbiorca_urzedu_skarbowego` niżej, która odmowę
    pokazuje jako zdanie. Dwa źródła prawdy o urzędzie dawałyby dwie
    różne odpowiedzi na to samo pytanie, a profil, gdy istnieje, niesie
    prawdziwą nazwę i adres, których żaden XSD nigdy nie da.

    Precedencja, TRZY poziomy:

    1. Profil podatkowy właściwy dla CAŁEGO okresu (`podatki.profil.
       obowiazujacy_dla_okresu` — reguła dwupoziomowa art. 18/18a
       Ordynacji podatkowej, patrz jej docstring dla uzasadnienia).
       Istnieje -> niesie PEŁNE dane wpisane ręcznie przez właściciela:
       `nazwa_urzedu` ORAZ `adres_urzedu` (oba pola NIEPUSTE z
       konstrukcji — `profil._sprawdz_pola` odmawia zapisu profilu bez
       nich), czego żaden wykaz kodowy nie niesie.
    2. Profil nie istnieje dla tego okresu (`podatki.brak_profilu`) -> kod
       spada na `cfg.kod_urzedu_skarbowego` (profil ma pierwszeństwo,
       `config.toml` jest źródłem zapasowym), a nazwę do tego kodu daje
       `podatki.urzedy.znajdz` — WYŁĄCZNIE nazwa, bez adresu (wykaz go
       dziś nie niesie).
    3. Odmowa, DWA różne komunikaty, nie jeden:
       * `cfg.kod_urzedu_skarbowego` sam rzuca `KonfiguracjaError`, gdy
         `config.toml` [jpk] kod_urzedu_skarbowego jest puste — BRAK
         KONFIGURACJI: nic nie wpisano;
       * kod jest ustawiony, ale spoza wykazu `podatki.urzedy` (z katalogu
         `[sciezki] xsd` tej konfiguracji, jak w `podatki.profil
         .kod_urzedu_dla_okresu`) -> `WynikUrzedu.komunikat` mówi to wprost
         ("kod XXXX — brak w wykazie...") — BRAK W WYKAZIE: coś wpisano,
         wykaz tego nie zna.
       To jest właśnie to rozróżnienie; tu
       zostaje JEDNO, nie osobno dla każdego wołającego.

    Jedyne miejsce liczące odbiorcę urzędu skarbowego w programie — wołane
    przez `odbiorca_urzedu_skarbowego` niżej, przez `dane_platnosci` i z
    `uslugi.rozliczenie.platnosci_miesiaca`."""
    try:
        profil = podatki_profil.obowiazujacy_dla_okresu(
            conn, pierwszy_dzien_okresu, ostatni_dzien_okresu, data_wytworzenia
        )
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_profilu":
            raise
    else:
        return f"{profil.nazwa_urzedu}, {profil.adres_urzedu}", ""

    try:
        kod = cfg.kod_urzedu_skarbowego
    except KonfiguracjaError:
        return None, (
            "brak konfiguracji: config.toml [jpk] kod_urzedu_skarbowego "
            "jest puste — wpisz kod właściwego urzędu (podatki.gov.pl/"
            "urzedy-skarbowe/), zanim ktokolwiek wykona ten przelew"
        )
    # `znajdz` BEZ `na_dzien` (domyślnie `date.today`) celowo — pyta o
    # aktualność WYKAZU (od kiedy dany wpis jest prawdziwy w rzeczywistości),
    # nie o `data_wytworzenia` dokumentu. To DWIE różne osie czasu: wpis
    # `WYKAZ` ma własne `obowiazuje_od` zakotwiczone w dniu weryfikacji
    # źródła (`_DATA_WYKAZU`), niezależne od okresu/dokumentu, którego
    # dotyczy TO wywołanie — przekazanie tu `data_wytworzenia` dawało błędne
    # „brak w wykazie” dla każdego `data_wytworzenia` sprzed `_DATA_WYKAZU`,
    # nawet gdy program woła to NA ŻYWO, dziś.
    wynik = podatki_urzedy.znajdz(kod, wykaz=podatki_urzedy.wykaz_dla(cfg))
    if not wynik.znaleziono or wynik.nazwa is None:
        return None, wynik.komunikat
    return wynik.nazwa, ""


def podatek_ryczaltu_zlecen_po_miesiacu(conn: sqlite3.Connection) -> dict[str, Decimal]:
    """Zryczałtowany podatek z list płac za każdy miesiąc wypłaty ('RRRR-MM'), tylko miesiące z dodatnim
    podatkiem: 12 % z zleceń i dzieł (wiersz 6 PIT-8AR) i 20 % nierezydentów (wiersz 1). To suma podatku
    pobranego na listach (`place.lista`), czyli ta sama kwota co PIT-8AR, płatność i zaległość: nie stawka
    od sumy przychodu zaokrąglona raz. Oba wpłaca się do 20. dnia następnego miesiąca (art. 42 ust. 1)."""
    bez_rodzaju = place_lista.okresy_bez_rodzaju(conn)
    sumy = place_lista.podatek_ryczaltu_po_miesiacu_wyplaty(conn)
    for okres, kwota in place_lista.podatek_nierezydentow_po_miesiacu_wyplaty(conn).items():
        if okres in bez_rodzaju:
            # Miesiąc z pozycją bez rodzaju nie ma PIT-8AR wcale: sama część nierezydentów byłaby zaniżeniem.
            continue
        sumy[okres] = sumy.get(okres, Decimal("0")) + kwota
    return sumy


def uwaga_nadplaty_pit4_przy_pit8ar(conn: sqlite3.Connection, okres: str) -> str:
    """Dopisek do PIT-8AR za `okres`, gdy na PIT-4 tego okresu wpłacono więcej niż zaliczki z zatwierdzonych
    list. Wpłata sprzed poprawki mogła zawierać zryczałtowany podatek z zleceń, którego PIT-4 nie wykazuje,
    a ta sama kwota stoi w PIT-8AR jako nieopłacona. Program niczego nie przeksięgowuje, tylko mówi, jak
    poprawić wpisy. Pusty napis, gdy nadpłaty na PIT-4 nie ma."""
    if okres in place_lista.okresy_bez_rodzaju(conn):
        # Zaliczka tego miesiąca nieznana (pozycja bez rodzaju): nadpłaty nie da się policzyć.
        # Komunikat o tej pozycji mówi, co wpisać.
        return ""
    nalezne_pit4 = place_lista.zaliczki_pit4_po_miesiacu_wyplaty(conn).get(okres, Decimal("0"))
    wplacono_pit4 = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT4, rok=int(okres[:4])
    ).get(okres, Decimal("0"))
    nadplata = wplacono_pit4 - nalezne_pit4
    if nadplata <= 0:
        return ""
    return (
        f"Na PIT-4 za {okres} wpłacono {formatuj_kwote(wplacono_pit4)} zł, a zaliczka z list to "
        f"{formatuj_kwote(nalezne_pit4)} zł, więc nadpłata {formatuj_kwote(nadplata)} zł. Jeśli ta wpłata "
        "zawierała zryczałtowany podatek z zleceń zapisany przed poprawką, program jej nie przeksięgowuje "
        "i PIT-8AR jest nieopłacony. Popraw wpisy: usuń wpłatę (`podatki wplata usun --id <numer z ewidencji>`), "
        f"zapisz PIT-4 na {formatuj_kwote(nalezne_pit4)} zł (`podatki wplata dodaj --rodzaj zaliczka_pit4`) "
        "i PIT-8AR na kwotę z tej pozycji (`podatki wplata dodaj --rodzaj zaliczka_pit8ar`). "
        "Wpłata pod symbolem PIT-4 nie zamyka PIT-8AR."
    )


def odbiorca_urzedu_skarbowego(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    pierwszy_dzien_okresu: date,
    ostatni_dzien_okresu: date,
    data_wytworzenia: date,
) -> str:
    """Nazwa (i adres, gdy dostępny) urzędu skarbowego, właściwego dla
    PIT-36L i VAT, do pokazania pod odbiorcę — opakowanie
    `rozstrzygnij_odbiorce_urzedu_skarbowego` wyżej, które odmowę zwraca
    jako czytelny komunikat zamiast wartości `None`: pozycja ekranu ma
    powiedzieć, czemu odbiorcy brak, a nie być pusta. Kody i pliki, które
    odmowa ma zatrzymać (kod QR przelewu), wołają warstwę maszynową."""
    nazwa, komunikat = rozstrzygnij_odbiorce_urzedu_skarbowego(
        cfg,
        conn,
        pierwszy_dzien_okresu=pierwszy_dzien_okresu,
        ostatni_dzien_okresu=ostatni_dzien_okresu,
        data_wytworzenia=data_wytworzenia,
    )
    return nazwa if nazwa is not None else komunikat


def nazwa_i_symbol_zaliczki_pit(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, sp_cywilna: bool
) -> tuple[str, str]:
    """Nazwa i symbol wiersza zaliczki PIT z formy profilu za `okres`: liniowy PIT-36L i PPL, skala PIT-36 i PIT.
    Bez formy z zaliczką PIT (spółka cywilna, ryczałt, brak profilu) symbol to „—”: wiersz nie zgaduje formy,
    bo symbol kieruje przelew na inne zobowiązanie."""
    if sp_cywilna:
        return "Zaliczka PIT", "—"
    try:
        symbol = symbol_zaliczki_pit(cfg, conn, okres)
    except (PodatkiError, KpirError):
        return "Zaliczka PIT", "—"
    if symbol == podatki_mikrorachunek.SYMBOL_ZALICZKA_PIT_LINIOWY:
        return podatki_mikrorachunek.SYMBOL_ZEZNANIE_PIT36L, symbol
    return podatki_mikrorachunek.SYMBOL_ZEZNANIE_PIT36, symbol


def pit_kwartal_po_zakonczeniu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> date | None:
    """Miesiąc zakończenia, gdy `okres` jest miesiącem 3 kwartału po końcu działalności przy kwartalnych zaliczkach
    PIT (skala albo liniowy). Ryczałt ma własne wpłaty w `uslugi.ryczalt`, więc tu nie wchodzi."""
    uslugi_kpir.wymagaj_kpir(cfg)
    if _miesiac_na_ryczalcie(conn, okres, cfg.data_rozpoczecia):
        return None
    dzien = podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia)
    kwartalne = podatki_zaliczki_sposob.sposob_na_dzien(conn, dzien) == podatki_zaliczki_sposob.SPOSOB_KWARTALNE
    return kwartal_po_zakonczeniu(cfg, conn, okres, kwartalne=kwartalne)


def zaliczka_kwartalu_po_zakonczeniu(wynik: WynikMiesiaca) -> Decimal:
    """Zaliczka PIT za kwartał, w którego miesiącu 3 działalność się skończyła: podatek narastająco do miesiąca
    zakończenia minus zaliczki należne wcześniej, jak w `deklaracja.wylicz_miesiac_zaliczki`. `wynik` to dane za
    miesiąc zakończenia albo za ten miesiąc 3: podatek narastająco i należne wcześniej są w obu takie same."""
    return max(wynik.zaliczka_narastajaco - wynik.zaliczki_nalezne_wczesniej, Decimal("0"))


def dane_platnosci(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, dzisiaj: date
) -> DanePlatnosci:
    """Komplet danych zakładki „Płatności” — trzy
    zobowiązania miesiąca (PIT-36L, składka zdrowotna, VAT), złożone z
    trzech już istniejących źródeł (`dane_zaliczki`, `jpk.dane.zbierz`,
    `podatki.wplaty.sumy_po_okresach`). Czysty ODCZYT.

    Program NIE wykonuje przelewów i nie generuje numerów rachunków —
    `Zobowiazanie.instrukcja_rachunku` niesie zdanie zastępujące numer,
    zamiast go zgadywać.

    Wiersz VAT zależy od metody podatnika z profilu
    (`podatki.profil.jpk_kwartalny`): miesięczna — P_51 miesiąca z
    `jpk.dane.zbierz`; kwartalna — miesiące 1 i 2 kwartału kwota 0
    ze zdaniem „bez wpłaty”, a miesiąc 3 kwartału P_51 DEKLARACJI
    KWARTALNEJ z `jpk.dane.zbierz_kwartal` (art. 103 ust. 2 ustawy o VAT);
    brak profilu obejmującego okres — kwota „—” z powodem, co uzupełnić.
    Symbol formularza w wierszu idzie za metodą (JPK_V7M albo JPK_V7K)."""
    sp_cywilna = uslugi_spolka.jest_spolka_cywilna(cfg)
    if sp_cywilna:
        # Spółka cywilna prowadzi KPiR, ale PIT i składkę płacą wspólnicy: brama księgi, nie brama PIT.
        uslugi_kpir.wymagaj_ksiege_podatkowej(cfg)
    else:
        uslugi_kpir.wymagaj_kpir(cfg)
    sprawdz_okres_w_zakresie_dzialalnosci(cfg, okres)
    rok = int(okres[:4])
    nip = cfg.firma_nip

    miesiac = int(okres[5:7])
    pierwszy_dzien_okresu = podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia)
    ostatni_dzien_okresu = date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])
    odbiorca_us = odbiorca_urzedu_skarbowego(
        cfg,
        conn,
        pierwszy_dzien_okresu=pierwszy_dzien_okresu,
        ostatni_dzien_okresu=ostatni_dzien_okresu,
        data_wytworzenia=dzisiaj,
    )

    termin_us = _termin_okresu(okres, 20)
    termin_vat = _termin_okresu(okres, 25)

    # Metoda podatnika rozstrzyga, JAKIE zobowiązanie VAT ma ten miesiąc:
    # miesięczne (art. 103 ust. 1 ustawy o VAT), kwartalne tylko w miesiącu
    # 3 kwartału — jedyna wpłata za kwartał, do 25. dnia miesiąca po
    # kwartale (art. 103 ust. 2, t.j. Dz.U. 2026 poz. 1263; zaliczki
    # miesięczne z ust. 2a-2g uchylone), albo żadne (miesiące 1 i 2
    # kwartału). `None` = metody z profilu wybrać się nie da — kwota
    # zostaje nieznana z powodem (reguła twarda 5), nigdy miesięczną liczbą
    # wpisaną kwartalnikowi.
    dotyczy = podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, cfg.data_rozpoczecia)
    metoda = podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia)
    miesiac_3_kwartalu = metoda is True and int(okres[5:7]) % 3 == 0

    kwota_pit: Decimal | None = None
    kwota_skladka: Decimal | None = None
    #: Powody odmowy PIT i składki (ich kwota zostaje „—”), a po końcu działalności zdanie „nie dotyczy”
    #: w miejscu pozycji, której za ten miesiąc nie ma. Puste, gdy wyliczenie się udało.
    powod_pit = ""
    powod_skladki = ""
    try:
        koniec_dzialalnosci = zakonczenie_przed_okresem(cfg, conn, okres)
    except KpirError:
        # Rozjazd daty końca: `dane_zaliczki` niżej odmówi PIT i składce z obiema datami, a VAT liczy się dalej.
        koniec_dzialalnosci = None
    kwartal_pit = (
        pit_kwartal_po_zakonczeniu(cfg, conn, okres)
        if koniec_dzialalnosci is not None and not sp_cywilna
        else None
    )
    # Ryczałt kwartalny za kwartał zakończenia jest należny w jego miesiącu 3, także po końcu działalności.
    ryczalt_kwartalu = (
        koniec_dzialalnosci is not None
        and not sp_cywilna
        and _miesiac_na_ryczalcie(conn, okres, cfg.data_rozpoczecia)
        and kwartal_po_zakonczeniu(
            cfg, conn, okres, kwartalne=uslugi_ryczalt.wplaty_kwartalne(conn, miesiac=okres)
        )
        is not None
    )
    termin_pit = termin_us
    if ryczalt_kwartalu and koniec_dzialalnosci is not None:
        kwota_skladka = Decimal("0")
        powod_skladki = tekst_skladki_po_zakonczeniu(koniec_dzialalnosci, okres)
        try:
            kwartalna = uslugi_ryczalt.zaliczka_kwartalna(
                cfg, conn, rok=rok, kwartal=miesiac // 3, kurs_euro=None
            )
            kwota_pit, termin_pit = kwartalna.zaliczka, kwartalna.termin
        except (PodatkiError, NieprawidloweDaneError, KpirError) as blad:
            powod_pit = str(blad)
    elif koniec_dzialalnosci is not None and kwartal_pit is None and not sp_cywilna:
        # Po końcu działalności nie ma zaliczki PIT ani składki za ten miesiąc: znane zero, które
        # `_pozycja_kwotowa` pokaże jako „Nie dotyczy”, z tekstem w instrukcji. VAT liczy się dalej.
        kwota_pit = Decimal("0")
        kwota_skladka = Decimal("0")
        powod_pit = powod_skladki = tekst_po_zakonczeniu(koniec_dzialalnosci, okres)
    elif kwartal_pit is not None and koniec_dzialalnosci is not None:
        # Miesiąc 3 kwartału po końcu niesie zaliczkę za kwartał, narastająco do miesiąca zakończenia. Składki
        # za ten miesiąc nie ma. Odmowa silnika za miesiąc zakończenia zostaje powodem w pozycji PIT.
        kwota_skladka = Decimal("0")
        powod_skladki = tekst_skladki_po_zakonczeniu(koniec_dzialalnosci, okres)
        try:
            kwota_pit = zaliczka_kwartalu_po_zakonczeniu(
                dane_zaliczki(cfg, conn, koniec_dzialalnosci.strftime("%Y-%m")).wynik
            )
        except (PodatkiError, NieprawidloweDaneError, KpirError) as blad:
            if isinstance(blad, PodatkiError) and blad.kod == "podatki.brak_profilu":
                raise
            powod_pit = str(blad)
    elif not sp_cywilna:
        try:
            wynik = dane_zaliczki(cfg, conn, okres).wynik
            kwota_pit = wynik.zaliczka_biezaca
            kwota_skladka = wynik.skladka_zdrowotna
        except (PodatkiError, NieprawidloweDaneError, KpirError) as blad:
            # Brak profilu zostaje zatrzymaniem całej zakładki: bez profilu nie wiadomo ani formy,
            # ani urzędu, więc nie ma podstawy do VAT (`test_brak_profilu_dane_platnosci_odmawia_zanim_vat`).
            if isinstance(blad, PodatkiError) and blad.kod == "podatki.brak_profilu":
                raise
            # Każda inna odmowa wyliczenia PIT i składki (brak stawek, ryczałt, niekompletny rok,
            # mieszane formy, brak okresu ubezpieczenia) dotyczy tylko tych dwóch pozycji. VAT liczy
            # się z innych danych, więc nie może przepaść razem z nimi (tak jak w
            # `rozliczenie._dane_pit_lub_powod`).
            powod_pit = powod_skladki = str(blad)

    if ryczalt_kwartalu:
        # Wpłata kwartalna to jeden wpis na dowolny miesiąc kwartału, więc suma idzie po trzech miesiącach.
        sumy_ryczaltu = wplaty.sumy_po_okresach(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU, rok=rok)
        wplacono_pit = sum(
            (sumy_ryczaltu.get(f"{rok}-{m:02d}", Decimal("0")) for m in range(miesiac - 2, miesiac + 1)),
            Decimal("0"),
        )
    else:
        wplacono_pit = wplaty.sumy_po_okresach(
            conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, rok=rok
        ).get(okres, Decimal("0"))
    wplacono_skladka = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=rok
    ).get(okres, Decimal("0"))
    wplacono_vat = wplaty.sumy_po_okresach(
        conn, rodzaj=wplaty.RODZAJ_VAT, rok=rok
    ).get(okres, Decimal("0"))
    kwota_vat: Decimal | None
    symbol_vat: str
    instrukcja_vat: str
    # Próg z załącznika nr 15 zamyka kwartalną metodę od miesiąca przekroczenia: ten miesiąc płaci VAT miesięcznie.
    naruszenie_zal15 = None
    powod_zal15: str | None = None
    if metoda:
        try:
            naruszenie_zal15 = jpk_v7k.naruszenie_progu_dla_okresu(conn, okres)
        except BladProgramuError as blad:
            # Brak kursu faktury w walucie obcej: próg nie da się policzyć, więc kwota VAT jest nieznana z powodem.
            powod_zal15 = str(blad)
    if dotyczy is False:
        # VAT nie dotyczy: kwota ZNANE zero (nie „—”), wiersz niesie zdanie,
        # że wpłaty nie ma. `_pozycja_kwotowa` pokaże status „Nie dotyczy”.
        kwota_vat = Decimal("0")
        symbol_vat = "—"
        instrukcja_vat = uslugi_ksiegi_dokumenty.tekst_vat_nie_dotyczy(cfg)
    elif metoda is None:
        # Metody nie wolno wybrać — kwota zostaje nieznana, wiersz niesie
        # powód i to, co uzupełnić; miesięczna liczba byłaby zgadywaniem.
        kwota_vat = None
        symbol_vat = "—"
        instrukcja_vat = (
            f"Brak profilu podatkowego obejmującego cały okres {okres} — program nie "
            "może rozstrzygnąć metody (miesięczna albo kwartalna, art. 99 ust. 2 i 3 "
            "ustawy o VAT). Uzupełnij profil w kartotece (ekran „Profile podatkowe”)."
        )
    elif powod_zal15 is not None or (naruszenie_zal15 is not None and not naruszenie_zal15.pewne):
        kwota_vat = None
        symbol_vat = "—"
        instrukcja_vat = (
            str(powod_zal15) if naruszenie_zal15 is None else jpk_v7k.opis_naruszenia_zal15(naruszenie_zal15, okres)
        )
    elif metoda and naruszenie_zal15 is None:
        # Kwartalnik: miesiące 1 i 2 kwartału wpłaty NIE mają (art. 103
        # ust. 2 ustawy o VAT), więc kwota jest ZNANĄ zerem, nie „—” — i
        # `_pozycja_kwotowa` pokaże status „Nie dotyczy”. Miesiąc 3 kwartału
        # niesie jedyną wpłatę kwartału: P_51 deklaracji kwartalnej z
        # `zbierz_kwartal` (ta sama wielkość, którą plik JPK_V7K wysyła do
        # urzędu), nie miesięczną P_51 z `zbierz`.
        if not miesiac_3_kwartalu:
            kwota_vat = Decimal("0")
            symbol_vat = podatki_mikrorachunek.SYMBOL_VAT_KWARTALNY
            instrukcja_vat = (
                "Bez wpłaty VAT w tym miesiącu: podatnik kwartalny płaci VAT raz za "
                "kwartał, do 25. dnia miesiąca następującego po kwartale (art. 103 "
                "ust. 2 ustawy o VAT, Dz.U. 2026 poz. 1263). Wpłata pojawi się w "
                "miesiącu 3 kwartału."
            )
        else:
            # Brak P_39 deklaracji kwartalnej to kwota nieznana z powodem w tym wierszu (nie zero).
            kwota_vat, powod_vat = jpk_dane.odczyt_lub_powod(
                lambda: jpk_dane.nalezny_vat_po_obnizeniu(
                    conn,
                    okres,
                    jpk_dane.zbierz_kwartal(
                        conn, okres, cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_kwartalu(cfg, conn, okres)
                    ).kwartal_dane.p_51_do_zaplaty,
                )
            )
            symbol_vat = podatki_mikrorachunek.SYMBOL_VAT_KWARTALNY
            instrukcja_vat = powod_vat or (
                "Jedyna wpłata VAT za kwartał — kwota z pola P_51 deklaracji kwartalnej "
                "JPK_V7K za ostatni miesiąc kwartału, termin do 25. dnia miesiąca "
                "następującego po kwartale (art. 103 ust. 2 ustawy o VAT, Dz.U. 2026 "
                f"poz. 1263). Mikrorachunek: {_INSTRUKCJA_MIKRORACHUNEK.format(nip=nip)}"
            )
    else:
        kwota_vat, powod_vat = jpk_dane.odczyt_lub_powod(
            lambda: jpk_dane.nalezny_vat_po_obnizeniu(
                conn,
                okres,
                jpk_dane.zbierz(
                    conn, okres, cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, okres)
                ).p_51_do_zaplaty,
            )
        )
        symbol_vat = podatki_mikrorachunek.SYMBOL_VAT_MIESIECZNY
        instrukcja_vat = powod_vat or _INSTRUKCJA_MIKRORACHUNEK.format(nip=nip)
        if naruszenie_zal15 is not None:
            instrukcja_vat = f"{jpk_v7k.opis_naruszenia_zal15(naruszenie_zal15, okres)} {instrukcja_vat}"

    nazwa_pit, symbol_pit = nazwa_i_symbol_zaliczki_pit(cfg, conn, okres, sp_cywilna=sp_cywilna)
    kwota_pit_str, wplac_pit_str, do_pit_str, termin_pit_str, status_pit = _pozycja_kwotowa(
        kwota_pit, wplacono_pit, termin_pit
    )
    rodzaj_pit = wplaty.RODZAJ_ZALICZKA_PIT
    if ryczalt_kwartalu:
        rodzaj_pit = wplaty.RODZAJ_ZALICZKA_RYCZALTU
        nazwa_pit = "Zaliczka ryczałtu za kwartał (PIT-28)"
        symbol_pit = podatki_mikrorachunek.SYMBOL_ZALICZKA_RYCZALTU
    kwota_skl_str, wplac_skl_str, do_skl_str, termin_skl_str, status_skl = _pozycja_kwotowa(
        kwota_skladka, wplacono_skladka, termin_us
    )
    kwota_vat_str, wplac_vat_str, do_vat_str, termin_vat_str, status_vat = _pozycja_kwotowa(
        kwota_vat, wplacono_vat, termin_vat
    )

    dec_pit = _kwoty_dec(kwota_pit, wplacono_pit)
    dec_skl = _kwoty_dec(kwota_skladka, wplacono_skladka)
    dec_vat = _kwoty_dec(kwota_vat, wplacono_vat)

    zobowiazania: tuple[Zobowiazanie, ...] = (
        Zobowiazanie(
            rodzaj=rodzaj_pit,
            nazwa=nazwa_pit,
            kwota=kwota_pit_str,
            wplacono=wplac_pit_str,
            do_zaplaty=do_pit_str,
            termin_platnosci=termin_pit_str,
            status=status_pit,
            odbiorca=odbiorca_us,
            nip=nip,
            symbol_formularza=symbol_pit,
            instrukcja_rachunku=powod_pit or _INSTRUKCJA_MIKRORACHUNEK.format(nip=nip),
            kwota_dec=dec_pit[0],
            wplacono_dec=dec_pit[1],
            do_zaplaty_dec=dec_pit[2],
        ),
        Zobowiazanie(
            rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
            nazwa="Składka zdrowotna",
            kwota=kwota_skl_str,
            wplacono=wplac_skl_str,
            do_zaplaty=do_skl_str,
            termin_platnosci=termin_skl_str,
            status=status_skl,
            odbiorca=ODBIORCA_ZUS,
            nip=nip,
            symbol_formularza="DRA",
            instrukcja_rachunku=powod_skladki or _INSTRUKCJA_RACHUNEK_SKLADKOWY,
            kwota_dec=dec_skl[0],
            wplacono_dec=dec_skl[1],
            do_zaplaty_dec=dec_skl[2],
        ),
        Zobowiazanie(
            rodzaj="vat",
            nazwa="VAT",
            kwota=kwota_vat_str,
            wplacono=wplac_vat_str,
            do_zaplaty=do_vat_str,
            termin_platnosci=termin_vat_str,
            status=status_vat,
            odbiorca=odbiorca_us,
            nip=nip,
            symbol_formularza=symbol_vat,
            instrukcja_rachunku=instrukcja_vat,
            kwota_dec=dec_vat[0],
            wplacono_dec=dec_vat[1],
            do_zaplaty_dec=dec_vat[2],
        ),
    )

    if sp_cywilna:
        # PIT-36L i składka zdrowotna to zobowiązania wspólników (art. 8 ust. 1 ustawy o PIT),
        # więc zostaje VAT spółki; zaliczki wspólników idą do `informacje`, bez kodu QR.
        zobowiazania = tuple(z for z in zobowiazania if z.rodzaj == "vat")

    # Suma wlicza tylko zobowiązania tej formy: spółka cywilna płaci sam VAT (PIT i składka są
    # wspólników). Kwota nieznana nie jest zerem, więc gdy którejś brakuje, obie sumy są „—”
    # z nazwą brakującej kwoty, a nie cichą sumą reszty.
    naleznosci: list[tuple[str, Decimal | None, Decimal, date]] = []
    if not sp_cywilna:
        naleznosci.append(("ryczałt" if ryczalt_kwartalu else "PIT", kwota_pit, wplacono_pit, termin_pit))
        naleznosci.append(("składka zdrowotna", kwota_skladka, wplacono_skladka, termin_us))
    naleznosci.append(("VAT", kwota_vat, wplacono_vat, termin_vat))
    nieznane = [nazwa for nazwa, kwota, _wplacono, _termin in naleznosci if kwota is None]

    do_zaplaty_razem = Decimal("0")
    po_terminie_razem = Decimal("0")
    for _nazwa, kwota, wplacono, termin in naleznosci:
        if kwota is None or kwota <= 0:
            continue
        do_zaplaty = max(kwota - wplacono, Decimal("0"))
        do_zaplaty_razem += do_zaplaty
        if do_zaplaty > 0 and termin < dzisiaj:
            po_terminie_razem += do_zaplaty

    napis_razem: str
    napis_po_terminie: str
    dec_razem: Decimal | None
    dec_po_terminie: Decimal | None
    if nieznane:
        powod = "nieznana kwota" if len(nieznane) == 1 else "nieznane kwoty"
        napis_razem = napis_po_terminie = f"— (suma niepełna, {powod}: {', '.join(nieznane)})"
        dec_razem = dec_po_terminie = None
    else:
        napis_razem = f"{formatuj_kwote(do_zaplaty_razem)} zł"
        napis_po_terminie = f"{formatuj_kwote(po_terminie_razem)} zł"
        dec_razem = do_zaplaty_razem
        dec_po_terminie = po_terminie_razem

    return DanePlatnosci(
        okres=okres,
        do_zaplaty_razem=napis_razem,
        po_terminie_razem=napis_po_terminie,
        liczba_uzgodnionych_w_banku=_uzgodnione_w_banku(conn, okres),
        zobowiazania=zobowiazania,
        do_zaplaty_razem_dec=dec_razem,
        po_terminie_razem_dec=dec_po_terminie,
        informacje=uslugi_spolka.zdania_zaliczek_wspolnikow(conn, okres) if sp_cywilna else (),
    )


def _uzgodnione_w_banku(conn: sqlite3.Connection, okres: str) -> str:
    """Ile wpłat za `okres` ma pozycję wyciągu, z całej liczby wpłat za ten okres. Wpłata bez wyciągu
    (wpisana ręcznie) nie jest uzgodniona, więc liczy się do mianownika, a nie do licznika."""
    uzgodnione, wszystkie = conn.execute(
        "SELECT COUNT(wyciag_pozycja_id), COUNT(*) FROM wplata WHERE okres = ?", (okres,)
    ).fetchone()
    if wszystkie == 0:
        return "brak wpłat za okres"
    return f"{uzgodnione} z {wszystkie}"


# --- Kartoteka "Profile podatkowe" ---

#: `podatki.profil` (migracja 0026) trzyma STAN podatnika. Silnik go
# CZYTA od — `podatki/deklaracja.py::forma_na_dzien` (JEDYNE
#: miejsce rozstrzygające formę, patrz jej docstring) i przez nią
#: `wylicz_narastajaco`/`skladka_za_miesiac_wg_profilu` liczą zaliczkę
#: PIT i składkę zdrowotną wzorem WŁAŚCIWYM zapisanej formie, nie zawsze
#: liniowym. Ten napis jest MIMO TO zawsze w wyniku
#: `dane_profili_podatkowych`, z dwóch niezależnych powodów: (a) pokrycie
#: nie jest pełne — patrz treść stałej niżej za to, co realnie zostaje
#: NIEPOKRYTE; (b) zapisanie profilu nie jest potwierdzeniem, że wybrana
#: forma jest w ogóle SKUTECZNIE wybrana (oświadczenie w CEIDG)
# — to decyzja podatnika, której program
#: ani nie próbuje rozstrzygać.
#:
# Treść opisuje tylko to, co dziś naprawdę nie jest pokryte: WYDRUK ZALICZKI
#: MIESIĘCZNEJ jest liniowy-only (roczny PIT-36 dla skali istnieje,
#: `podatki.pit36_roczny.formatuj_wydruk`), a roczne rozliczenie SKŁADKI
#: (`podatki.skladka_roczna.wylicz`) liczy się dla jednej formy w roku
#: (liniowy albo skala); `dane_skladki_zdrowotnej` rozstrzyga formę. Stała zostaje pod tą
#: samą nazwą (test na BEZWARUNKOWOŚĆ jej obecności,
#: `test_ostrzezenie_silnika_zawsze_obecne_takze_gdy_profil_jest_liniowy`,
# nie zmienia się) — zmienia się treść, tak jak zmieniała się przy,
#: bo fałszywe ostrzeżenie jest gorsze niż jego brak: uczy właściciela
#: nie ufać liczbom, które są poprawne.
OSTRZEZENIE_PROFIL_NIE_STERUJE_SILNIKIEM = (
    "Program czyta formę opodatkowania zapisaną w tym profilu — dla "
    "liniowego i dla skali — i tą formą liczy zaliczkę PIT oraz miesięczną "
    "składkę zdrowotną. Dwie rzeczy zostają NIEPOKRYTE: (1) wydruk miesięcznej "
    "zaliczki istnieje wyłącznie dla liniowego — dla skali tę jedną kwotę trzeba na "
    "razie policzyć ręcznie z ekranu (roczne rozliczenie PIT dla skali ma "
    "już osobny, własny wydruk — to inny dokument niż ten, o którym mowa "
    "tutaj); (2) roczne rozliczenie składki zdrowotnej liczy się dla roku w "
    "jednej formie, liniowym albo skali; rok z mieszanką form program "
    "odmawia policzenia, zamiast zrobić to niewłaściwym wzorem. Ryczałt czyta "
    "formę i wpłaty z tego profilu, a liczy go ekran Ryczałt. Zapisanie profilu "
    "nie jest też potwierdzeniem, że wybrana forma jest w ogóle skutecznie "
    "wybrana w urzędzie — to decyzja właściciela, nie ta kartoteka."
)

#: Etykiety BEZ liczby dla form, których `podatki.rejestr_regul` nie zna
#: — rejestr reguł nie ma ŻADNEJ reguły dla skali podatkowej ani ryczałtu
#:, więc doklejenie tu jakiejkolwiek stawki byłoby
#: zgadywaniem.
_ETYKIETY_FORMY_BEZ_STAWKI = {
    "skala": "PIT skala podatkowa",
    "ryczalt": "Ryczałt od przychodów ewidencjonowanych",
}


def _etykieta_formy(forma: str, na_dzien: date) -> str:
    """`'liniowy'` dostaje stawkę z rejestru reguł na dzień początku
    profilu (przepis, nie wybór podatnika); `'skala'`/`'ryczalt'` dostają
    etykietę bez liczby."""
    if forma == "liniowy":
        try:
            stawka = rejestr_regul.wartosc(rejestr_regul.PIT_LINIOWY_STAWKA, na_dzien)
        except PodatkiError:
            return "PIT liniowy"
        return f"PIT liniowy {formatuj_procent(stawka)}"
    return _ETYKIETY_FORMY_BEZ_STAWKI.get(forma, forma)


@dataclass(frozen=True)
class ProfilPodatkowy:
    id: int
    obowiazuje_od: date
    #: `None` = obowiązuje nadal.
    obowiazuje_do: date | None
    forma_opodatkowania: str
    etykieta_formy: str
    status_vat: str
    czestotliwosc_jpk: str
    kod_urzedu_skarbowego: str
    nazwa_urzedu: str
    adres_urzedu: str
    nip_urzedu: str | None
    metoda_kasowa: bool | None
    zaliczki_sposob: str | None
    posrednik_art2pkt25b: bool | None
    wczesniejsza_dzialalnosc: bool | None
    #: Odpowiedź o wyłączenia z art. 113 ust. 13 z profilu: `()` to zapisane „brak”, `None` to brak odpowiedzi.
    wylaczenia_art113: tuple[str, ...] | None
    #: Czy ten profil OBEJMUJE dzień, na który liczono
    #: (`dane_profili_podatkowych(..., na_dzien=...)`) — NIE „czy jest
    #: otwarty". Dla przeszłego `na_dzien` bieżący jest profil ówczesny,
    #: nawet zamknięty dziś kolejnym.
    biezacy: bool
    #: Sposób wpłat ryczałtu (`miesieczna` albo `kwartalna`), z profilu.
    wplaty_ryczaltu: str = "miesieczna"


@dataclass(frozen=True)
class DaneProfiliPodatkowych:
    profile: tuple[ProfilPodatkowy, ...]
    biezacy_id: int | None
    ostrzezenie_silnika: str
    #: Okresy zawieszenia z CEIDG (`uslugi.zawieszenie.lista`), od najwcześniejszego.
    zawieszenia: tuple[uslugi_zawieszenie.Zawieszenie, ...]


def dane_profili_podatkowych(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, na_dzien: date
) -> DaneProfiliPodatkowych:
    """Kartoteka „Profile podatkowe". Czysty ODCZYT — nic
    tutaj nie mutuje bazy ani nie zostawia wpisu w dzienniku."""
    uslugi_kpir.wymagaj_kpir(cfg)
    profile = tuple(
        ProfilPodatkowy(
            id=p.id,
            obowiazuje_od=p.obowiazuje_od,
            obowiazuje_do=p.obowiazuje_do,
            forma_opodatkowania=p.forma_opodatkowania,
            etykieta_formy=_etykieta_formy(p.forma_opodatkowania, p.obowiazuje_od),
            status_vat=p.status_vat,
            czestotliwosc_jpk=p.czestotliwosc_jpk,
            kod_urzedu_skarbowego=p.kod_urzedu_skarbowego,
            nazwa_urzedu=p.nazwa_urzedu,
            adres_urzedu=p.adres_urzedu,
            nip_urzedu=p.nip_urzedu,
            metoda_kasowa=p.metoda_kasowa,
            zaliczki_sposob=p.zaliczki_sposob,
            posrednik_art2pkt25b=p.posrednik_art2pkt25b,
            wczesniejsza_dzialalnosc=p.wczesniejsza_dzialalnosc,
            wylaczenia_art113=p.wylaczenia_art113,
            biezacy=p.obowiazuje(na_dzien),
            wplaty_ryczaltu=p.wplaty_ryczaltu,
        )
        for p in podatki_profil.lista(conn)
    )
    try:
        biezacy_id: int | None = podatki_profil.obowiazujacy(conn, na_dzien).id
    except PodatkiError:
        biezacy_id = None
    return DaneProfiliPodatkowych(
        profile=profile,
        biezacy_id=biezacy_id,
        ostrzezenie_silnika=OSTRZEZENIE_PROFIL_NIE_STERUJE_SILNIKIEM,
        zawieszenia=tuple(uslugi_zawieszenie.lista(conn)),
    )


def _parsuj_date_pola(tekst: str, *, blad: type[Exception], nazwa_pola: str) -> date:
    """Napis z okna/wiersza poleceń na `date`, z komunikatem pod
    odbiorcę — ten sam wzorzec co `podatki.wplaty.parsuj_date_wplaty`,
    tylko z wybieranym typem wyjątku (kartoteki podatkowa i
    ubezpieczeniowa mają własne, nie jedną wspólną klasę błędu)."""
    try:
        return date.fromisoformat(tekst.strip())
    except (ValueError, AttributeError):
        raise blad(
            f"„{tekst}” nie jest poprawną datą dla pola „{nazwa_pola}” — wpisz jako "
            "RRRR-MM-DD, np. 2026-08-20."
        )


@dataclass(frozen=True)
class WynikZapisuProfilu:
    """Wynik `zapisz_profil_podatkowy`/`zaplanuj_zmiane_profilu`.
    Ostrzeżenie o niezgodności nazwy urzędu z wykazem jest częścią WYNIKU
    warstwy usług, nie efektem ubocznym (`print`) — dokładnie to, co
    zamknęliśmy: `print` w warstwie domenowej/usług to komunikat,
    którego wołający (okno, CLI) nigdy nie zobaczy. Wołający MUSI sam
    zdecydować, co zrobić z `ostrzezenia` (wypisać, pokazać w oknie
    dialogowym) — ta klasa niczego nie wypisuje sama."""

    profil_id: int
    ostrzezenia: tuple[str, ...]
    #: Zdania o profilach, które zmiana zapisała (numer, okres, forma przed i po): najpierw istniejące, potem nowy profil.
    #: Wypełnia je `zaplanuj_zmiane_profilu` oraz korekta, gdy forma roku przestawia inne profile. Zwykły zapis i korekta
    #: jednego profilu zostawiają pusto, bo formularz już pokazuje ten profil. Klienci wypisują te zdania bez przerabiania.
    zmiany: tuple[str, ...] = ()


def _ostrzezenia_urzedu_profilu(
    cfg: Konfiguracja, kod_urzedu_skarbowego: str, nazwa_urzedu: str
) -> tuple[str, ...]:
    """: profil pozwala wpisać nazwę/adres urzędu wolnym tekstem
     — i to ZOSTAJE źródłem NADRZĘDNYM, bo
    niesie ADRES, którego `podatki.urzedy` (wykaz z XSD, same kody i
    nazwy) nie ma i mieć nie będzie, a wykaz z XSD może nie znać
    urzędu nowszego niż plik, z którego powstał.

    Ale kod, który program POTRAFI rozwinąć, a wpisana nazwa mu
    przeczy, jest cichym rozjazdem: profil mówi „US w Bolesławcu", kod
    mówi `1435` czyli Warszawa-Śródmieście — płatność pokazałaby jedną
    nazwę, JPK pojechałby do innego urzędu, a program nie miałby o tym
    nic do powiedzenia. Stąd OSTRZEŻENIE, nigdy ODMOWA: wykaz bywa
    nieaktualny (plik XSD ma datę pobrania), właściciel ma prawo znać
    swój urząd lepiej niż program, i odmowa zostawiłaby go bez drogi
    naprzód.

    TRZY stany, nie dwa: kod w wykazie + nazwa niezgodna -> ostrzeżenie;
    kod w wykazie + nazwa zgodna (porównanie `.strip.casefold`, bo
    wykaz trzyma same wielkie litery i różnica w wielkości liter nie
    jest realną niezgodnością) -> brak ostrzeżenia; kod SPOZA wykazu
    (`WynikUrzedu.znaleziono=False`) -> brak ostrzeżenia, bo nie ma z
    czym porównać — to jest „nie było czego sprawdzić", nie „sprawdzone
    i zgodne", i tych dwóch stanów nie wolno pomylić.

    Wpis szuka się w wykazie z konfiguracji, bez filtra po dacie profilu: data pobrania pliku z kodami
    nie jest początkiem istnienia urzędu, więc profil od 1.01.2026 też dostaje ostrzeżenie."""
    wynik = podatki_urzedy.znajdz(kod_urzedu_skarbowego, wykaz=podatki_urzedy.wykaz_dla(cfg))
    if not wynik.znaleziono or wynik.nazwa is None:
        return ()
    if wynik.nazwa.strip().casefold() == nazwa_urzedu.strip().casefold():
        return ()
    return (
        f"Kod urzędu {kod_urzedu_skarbowego} jest w wykazie jako "
        f"„{wynik.nazwa}”, ale profil zapisuje nazwę „{nazwa_urzedu}” — "
        "sprawdź, czy to naprawdę ten sam urząd, zanim wyślesz JPK albo "
        "zapłacisz podatek pod tym adresem.",
    )


def wylaczenia_art113_z_tekstu(tekst: str | None) -> tuple[str, ...] | None:
    """Odpowiedź o wyłączenia z art. 113 ust. 13 z pola tekstowego (CLI, okno, strona).

    Brak tekstu albo same odstępy to brak odpowiedzi (`None`), nie „brak wyłączeń”: program nie
    zgaduje odpowiedzi za podatnika. `brak` to pusta krotka, reszta to kody po przecinku.
    Kodów tu nie sprawdza, robi to `podatki.profil` przy zapisie."""
    if tekst is None or not tekst.strip():
        return None
    if tekst.strip() == "brak":
        return ()
    return tuple(k.strip() for k in tekst.split(",") if k.strip())


def zapisz_profil_podatkowy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    forma_opodatkowania: str,
    status_vat: str,
    czestotliwosc_jpk: str,
    kod_urzedu_skarbowego: str,
    nazwa_urzedu: str,
    adres_urzedu: str,
    nip_urzedu: str | None = None,
    wylaczenia_art113: tuple[str, ...] | None = None,
    metoda_kasowa: bool | None = None,
    wplaty_ryczaltu: str = "miesieczna",
    zaliczki_sposob: str | None = None,
    posrednik_art2pkt25b: bool | None = None,
    wczesniejsza_dzialalnosc: bool | None = None,
) -> WynikZapisuProfilu:
    """`+ Dodaj profil` (kartoteka „Profile podatkowe") — zakłada profil OTWARTY
    (`obowiazuje_do=None`); baza odmówi
    (`podatki.nakladanie_okresow_profilu`), jeżeli już jest
    otwarty profil, bo dwa otwarte okresy zawsze się nakładają.

    Zwraca `WynikZapisuProfilu` — `ostrzezenia` niesie niezgodność
    nazwy urzędu z wykazem `podatki.urzedy`, gdy kod w wykazie jest,
    patrz `_ostrzezenia_urzedu_profilu`."""
    uslugi_kpir.wymagaj_kpir(cfg)
    podatki_profil.wymagaj_odpowiedzi_art113(status_vat, wylaczenia_art113)
    obowiazuje_od = _parsuj_date_pola(
        obowiazuje_od_tekst,
        blad=NieprawidloweDaneError,
        nazwa_pola="Obowiązuje od",
    )
    start = cfg.data_rozpoczecia
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = podatki_profil.zapisz(
            conn,
            obowiazuje_od=obowiazuje_od,
            forma_opodatkowania=forma_opodatkowania,
            status_vat=status_vat,
            czestotliwosc_jpk=czestotliwosc_jpk,
            kod_urzedu_skarbowego=kod_urzedu_skarbowego,
            nazwa_urzedu=nazwa_urzedu,
            adres_urzedu=adres_urzedu,
            nip_urzedu=nip_urzedu,
            wylaczenia_art113=wylaczenia_art113,
            metoda_kasowa=metoda_kasowa,
            wplaty_ryczaltu=wplaty_ryczaltu,
            zaliczki_sposob=zaliczki_sposob,
            posrednik_art2pkt25b=posrednik_art2pkt25b,
            wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
            od_dzialalnosci=start,
        )
        dziennik.zapisz(
            conn,
            operacja="profil_podatkowy_zapisany",
            encja="profil_podatkowy",
            encja_id=id_nowy,
            dane_po={
                "obowiazuje_od": obowiazuje_od.isoformat(),
                "forma_opodatkowania": forma_opodatkowania,
                "status_vat": status_vat,
                "czestotliwosc_jpk": czestotliwosc_jpk,
            },
        )
    ostrzezenia = _ostrzezenia_urzedu_profilu(cfg, kod_urzedu_skarbowego, nazwa_urzedu)
    najwczesniejszy = podatki_profil.lista(conn)[-1]
    if najwczesniejszy.obowiazuje_od > start:
        ostrzezenia = (*ostrzezenia, _ostrzezenie_luki_przed_pierwszym_profilem(start, najwczesniejszy.obowiazuje_od))
    return WynikZapisuProfilu(profil_id=id_nowy, ostrzezenia=ostrzezenia)


def _ostrzezenie_luki_przed_pierwszym_profilem(start: date, pierwszy: date) -> str:
    """Miesiące od dnia rozpoczęcia działalności do pierwszego profilu nie mają profilu. Program nie zakłada go sam:
    mówi, od której daty profil jest, a brakujący okres trzeba uzupełnić profilem od startu."""
    return (
        f"Najwcześniejszy profil zaczyna się {pierwszy.isoformat()}, a działalność od {start.isoformat()}. "
        "Dni między tymi datami nie są objęte profilem; program nie zakłada go sam."
    )




def _ostrzezenie_dra_po_zmianie_formy(miesiace: tuple[str, ...]) -> str:
    """Forma opodatkowania wchodzi do DRA (składka zdrowotna). Złożona DRA za te miesiące nie zna nowej formy,
    a program nie składa korekty sam, więc mówi, za które miesiące ją złożyć."""
    return (
        "Zmieniono formę opodatkowania, a forma wchodzi do DRA (składka zdrowotna). "
        f"DRA za miesiące {', '.join(miesiace)} jest już złożona i nowej formy w niej nie ma: "
        "złóż korektę DRA za te miesiące. Program nie składa korekty sam."
    )


def _ostrzezenie_zaliczki_uproszczone(sprzeczne: tuple[podatki_profil.ProfilPodatkowy, ...]) -> str:
    """Korekta zapisała sposób zaliczek, który nie zgadza się z innymi profilami tego roku. Uproszczona forma
    obowiązuje przez cały rok, więc program nie zmienia tych profili sam, a do ich poprawienia odmawia zaliczek
    i PIT-36L za ten rok."""
    return (
        "Zapisany sposób zaliczek nie zgadza się z innymi profilami tego roku, a uproszczona forma obowiązuje "
        "przez cały rok podatkowy (art. 44 ust. 6c pkt 2 ustawy o PIT): "
        + "; ".join(podatki_profil.opis_profilu(p) for p in sprzeczne)
        + ". Do czasu poprawienia tych profili program odmówi zaliczek i PIT-36L za ten rok. "
        "Program nie zmienia ich sam."
    )


def popraw_profil(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    profil_id: int,
    forma_opodatkowania: str | None,
    status_vat: str | None,
    czestotliwosc_jpk: str | None,
    kod_urzedu_skarbowego: str | None,
    nazwa_urzedu: str | None,
    adres_urzedu: str | None,
    nip_urzedu: str | None = None,
    wyczysc_nip: bool = False,
    wylaczenia_art113: tuple[str, ...] | None = None,
    wyczysc_wylaczenia_art113: bool = False,
    metoda_kasowa: bool | None = None,
    wplaty_ryczaltu: str | None = None,
    zaliczki_sposob: str | None = None,
    posrednik_art2pkt25b: bool | None = None,
    wczesniejsza_dzialalnosc: bool | None = None,
    podstawa_przejscia: str | None = None,
) -> WynikZapisuProfilu:
    """„Popraw profil” — korekta błędnie wpisanego profilu w miejscu (ten sam nr, ten sam okres).
    Nie zakłada nowego okresu i nie zmienia wcześniejszych, zamkniętych miesięcy: to zadanie
    `zaplanuj_zmiane_profilu`. Odmowa, gdy za okres profilu jest już złożony plik (szczegóły w
    `podatki.profil.popraw`). Dziennik zapisuje stan przed i po."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        stan_przed = podatki_profil.stan_profili(conn)
        przed, po = podatki_profil.popraw(
            conn,
            profil_id=profil_id,
            forma_opodatkowania=forma_opodatkowania,
            status_vat=status_vat,
            czestotliwosc_jpk=czestotliwosc_jpk,
            kod_urzedu_skarbowego=kod_urzedu_skarbowego,
            nazwa_urzedu=nazwa_urzedu,
            adres_urzedu=adres_urzedu,
            nip_urzedu=nip_urzedu,
            wyczysc_nip=wyczysc_nip,
            wylaczenia_art113=wylaczenia_art113,
            wyczysc_wylaczenia_art113=wyczysc_wylaczenia_art113,
            metoda_kasowa=metoda_kasowa,
            wplaty_ryczaltu=wplaty_ryczaltu,
            zaliczki_sposob=zaliczki_sposob,
            posrednik_art2pkt25b=posrednik_art2pkt25b,
            wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
            podstawa_przejscia=podstawa_przejscia,
            od_dzialalnosci=cfg.data_rozpoczecia,
        )
        dane_po = dict(podatki_profil.pola_do_dziennika(po))
        if podstawa_przejscia is not None:
            # Podstawa nie jest polem profilu, więc jej jedyny ślad to dziennik.
            dane_po["podstawa_przejscia"] = podstawa_przejscia
        dziennik.zapisz(
            conn,
            operacja="profil_podatkowy_poprawiony",
            encja="profil_podatkowy",
            encja_id=profil_id,
            dane_przed=podatki_profil.pola_do_dziennika(przed),
            dane_po=dane_po,
        )
        # Forma roku z dnia rozpoczęcia działalności przestawia też inne profile tego roku (`popraw` przez
        # `_ustaw_forme_roku_rozpoczecia`). Każdy taki profil ma własny wpis dziennika, jak przy zmianie od 1 stycznia.
        inne = podatki_profil.zmienione_profile(conn, stan_przed, pomijany_id=po.id)
        for przed_inny, po_inny in inne:
            dziennik.zapisz(
                conn,
                operacja="profil_podatkowy_poprawiony",
                encja="profil_podatkowy",
                encja_id=przed_inny.id,
                dane_przed=podatki_profil.pola_do_dziennika(przed_inny),
                dane_po=podatki_profil.pola_do_dziennika(po_inny),
            )
        dra = (
            tuple(
                sorted(
                    {m for profil in (po, *(q for _, q in inne)) for m in podatki_profil.dra_do_korekty(conn, profil)}
                )
            )
            if przed.forma_opodatkowania != po.forma_opodatkowania
            else ()
        )
        sprzeczne = podatki_profil.sprzeczne_z_profilem(conn, po)
        # Korekta w miejscu zaczyna się od początku profilu, więc obowiązkowe przejście liczy się od tego dnia.
        przejscie_v7k = podatki_profil.ostrzezenia_przejscia_v7k(
            conn, dzien=po.obowiazuje_od, podstawa=podstawa_przejscia
        )
    ostrzezenia = _ostrzezenia_urzedu_profilu(cfg, po.kod_urzedu_skarbowego, po.nazwa_urzedu)
    if dra:
        ostrzezenia = (*ostrzezenia, _ostrzezenie_dra_po_zmianie_formy(dra))
    if sprzeczne:
        ostrzezenia = (*ostrzezenia, _ostrzezenie_zaliczki_uproszczone(sprzeczne))
    return WynikZapisuProfilu(
        profil_id=profil_id,
        ostrzezenia=(*ostrzezenia, *przejscie_v7k),
        zmiany=tuple(_zdanie_zmiany_profilu(przed_inny, po_inny) for przed_inny, po_inny in inne),
    )


def ustaw_metode_kasowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    profil_id: int,
    metoda_kasowa: bool,
) -> None:
    """Wpisuje decyzję o metodzie kasowej (art. 21 ust. 1 ustawy o VAT) w profilu.
    Jedyna droga wpisu dla okna, strony i CLI; zmiana trafia do dziennika zdarzeń."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        podatki_profil.ustaw_metode_kasowa(conn, profil_id=profil_id, metoda_kasowa=metoda_kasowa)
        dziennik.zapisz(
            conn,
            operacja="profil_podatkowy_metoda_kasowa",
            encja="profil_podatkowy",
            encja_id=profil_id,
            dane_po={"metoda_kasowa": "tak" if metoda_kasowa else "nie"},
        )


def _okres_profilu_tekst(profil: podatki_profil.ProfilPodatkowy) -> str:
    koniec = "bez końca" if profil.obowiazuje_do is None else f"do {profil.obowiazuje_do.isoformat()}"
    return f"od {profil.obowiazuje_od.isoformat()} {koniec}"


def _forma_przed_i_po(przed: str, po: str) -> str:
    return f"forma {po} bez zmian" if przed == po else f"forma {przed} → {po}"


def _zdanie_zmiany_profilu(przed: podatki_profil.ProfilPodatkowy, po: podatki_profil.ProfilPodatkowy) -> str:
    """Zdanie o istniejącym profilu, który zaplanowanie zmiany ruszyło: numer, okres, forma przed i po. Okres sprzed
    zmiany dopisuje się tylko wtedy, gdy się zmienił (domknięcie)."""
    zdanie = (
        f"profil nr {po.id}, okres {_okres_profilu_tekst(po)}, "
        f"{_forma_przed_i_po(przed.forma_opodatkowania, po.forma_opodatkowania)}"
    )
    if (przed.obowiazuje_od, przed.obowiazuje_do) != (po.obowiazuje_od, po.obowiazuje_do):
        zdanie += f" (wcześniej okres {_okres_profilu_tekst(przed)})"
    return f"{zdanie}."


def _zdanie_nowego_profilu(zmiana: podatki_profil.ZaplanowanaZmiana) -> str:
    po = zmiana.profil
    forma = f"forma {po.forma_opodatkowania}"
    if zmiana.zastapiony is not None:
        forma = _forma_przed_i_po(zmiana.zastapiony.forma_opodatkowania, po.forma_opodatkowania)
    return f"nowy profil nr {po.id}, okres {_okres_profilu_tekst(po)}, {forma}."


def _dra_po_zmianie_zaplanowanej(conn: sqlite3.Connection, zmiana: podatki_profil.ZaplanowanaZmiana) -> tuple[str, ...]:
    """Miesiące DRA do korekty po zaplanowaniu zmiany: bez powtórzeń, posortowane. Składka zdrowotna zależy od
    formy, więc liczą się profile, których forma się zmieniła: istniejące z par oraz nowy, jeśli przejął miesiące
    otwartego profilu o innej formie. To ten sam mechanizm co w `popraw_profil`."""
    zmienione = [po for przed, po in zmiana.pary if przed.forma_opodatkowania != po.forma_opodatkowania]
    if (
        zmiana.nowy
        and zmiana.zastapiony is not None
        and zmiana.zastapiony.forma_opodatkowania != zmiana.profil.forma_opodatkowania
    ):
        zmienione.append(zmiana.profil)
    return tuple(sorted({m for profil in zmienione for m in podatki_profil.dra_do_korekty(conn, profil)}))


def zaplanuj_zmiane_profilu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    forma_opodatkowania: str | None,
    status_vat: str | None,
    czestotliwosc_jpk: str | None,
    kod_urzedu_skarbowego: str | None,
    nazwa_urzedu: str | None,
    adres_urzedu: str | None,
    nip_urzedu: str | None = None,
    wyczysc_nip: bool = False,
    wylaczenia_art113: tuple[str, ...] | None = None,
    wyczysc_wylaczenia_art113: bool = False,
    metoda_kasowa: bool | None = None,
    wplaty_ryczaltu: str | None = None,
    zaliczki_sposob: str | None = None,
    posrednik_art2pkt25b: bool | None = None,
    wczesniejsza_dzialalnosc: bool | None = None,
    podstawa_przejscia: str | None = None,
) -> WynikZapisuProfilu:
    """`Zaplanuj zmianę profilu` — domyka bieżący otwarty
    profil dniem POPRZEDZAJĄCYM `obowiazuje_od_tekst` i zakłada nowy.
    Data wsteczna przelicza od tej daty rozliczenia, także miesiące, za które nie złożono pliku. Złożony plik
    (zeznanie roczne, JPK, DRA) ogranicza zmianę albo wymaga korekty, jak mówi komunikat odmowy albo ostrzeżenie.

    Zwraca `WynikZapisuProfilu` — ten sam kontrakt co
    `zapisz_profil_podatkowy`, patrz jej docstring i
    `_ostrzezenia_urzedu_profilu`. Dodatkowo niesie `zmiany` (każdy zmieniony profil) i ostrzeżenie o korekcie DRA,
    gdy zmiana formy dotyka miesięcy ze złożoną DRA. Wpisy dziennika: po jednym `profil_podatkowy_poprawiony` na parę
    (przed, po) i `profil_podatkowy_zmiana_zaplanowana` dla nowego profilu, wszystko w jednej transakcji."""
    uslugi_kpir.wymagaj_kpir(cfg)
    obowiazuje_od = _parsuj_date_pola(
        obowiazuje_od_tekst,
        blad=NieprawidloweDaneError,
        nazwa_pola="Obowiązuje od",
    )
    with operacja(conn, kontekst), transakcja(conn):
        zmiana = podatki_profil.zaplanuj_zmiane_z_wynikiem(
            conn,
            obowiazuje_od=obowiazuje_od,
            forma_opodatkowania=forma_opodatkowania,
            status_vat=status_vat,
            czestotliwosc_jpk=czestotliwosc_jpk,
            kod_urzedu_skarbowego=kod_urzedu_skarbowego,
            nazwa_urzedu=nazwa_urzedu,
            adres_urzedu=adres_urzedu,
            nip_urzedu=nip_urzedu,
            wyczysc_nip=wyczysc_nip,
            wylaczenia_art113=wylaczenia_art113,
            wyczysc_wylaczenia_art113=wyczysc_wylaczenia_art113,
            metoda_kasowa=metoda_kasowa,
            wplaty_ryczaltu=wplaty_ryczaltu,
            zaliczki_sposob=zaliczki_sposob,
            posrednik_art2pkt25b=posrednik_art2pkt25b,
            wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
            podstawa_przejscia=podstawa_przejscia,
            od_dzialalnosci=cfg.data_rozpoczecia,
        )
        for przed, po in zmiana.pary:
            # Ten sam kształt co w `popraw_profil`: stan przed i po. Zmiana ruszyła istniejący profil (korekta w miejscu,
            # domknięcie, forma roku), więc dziennik ma jego poprzedni stan, a nie tylko nowy wiersz. Podstawa przejścia
            # nie jest polem profilu, więc przy korekcie w miejscu dopisuje się ją do wpisu tego profilu.
            dane_po = dict(podatki_profil.pola_do_dziennika(po))
            if podstawa_przejscia is not None and not zmiana.nowy and po.id == zmiana.profil.id:
                dane_po["podstawa_przejscia"] = podstawa_przejscia
            dziennik.zapisz(
                conn,
                operacja="profil_podatkowy_poprawiony",
                encja="profil_podatkowy",
                encja_id=przed.id,
                dane_przed=podatki_profil.pola_do_dziennika(przed),
                dane_po=dane_po,
            )
        if zmiana.nowy:
            dziennik.zapisz(
                conn,
                operacja="profil_podatkowy_zmiana_zaplanowana",
                encja="profil_podatkowy",
                encja_id=zmiana.profil.id,
                dane_po={
                    "obowiazuje_od": obowiazuje_od.isoformat(),
                    "forma_opodatkowania": zmiana.profil.forma_opodatkowania,
                    "status_vat": zmiana.profil.status_vat,
                    "czestotliwosc_jpk": zmiana.profil.czestotliwosc_jpk,
                    "podstawa_przejscia": podstawa_przejscia,
                },
            )
        dra = _dra_po_zmianie_zaplanowanej(conn, zmiana)
        przejscie_v7k = podatki_profil.ostrzezenia_przejscia_v7k(
            conn, dzien=obowiazuje_od, podstawa=podstawa_przejscia
        )
        # Powrót na kwartalne po obowiązkowym przejściu z dziennika: program ostrzega, bo nie zna daty importu ani stwierdzenia.
        powrot_kwartalny: tuple[str, ...] = ()
        if czestotliwosc_jpk == "kwartalna":
            for przed, _po in zmiana.pary:
                if przed.czestotliwosc_jpk == "miesieczna":
                    powrot_kwartalny = (
                        *powrot_kwartalny,
                        *podatki_profil.ostrzezenia_powrotu_na_kwartalne(conn, profil_miesieczny_id=przed.id),
                    )
        zmiany = tuple(_zdanie_zmiany_profilu(przed, po) for przed, po in zmiana.pary)
        if zmiana.nowy:
            zmiany = (*zmiany, _zdanie_nowego_profilu(zmiana))
    ostrzezenia = _ostrzezenia_urzedu_profilu(cfg, zmiana.profil.kod_urzedu_skarbowego, zmiana.profil.nazwa_urzedu)
    if dra:
        ostrzezenia = (*ostrzezenia, _ostrzezenie_dra_po_zmianie_formy(dra))
    return WynikZapisuProfilu(
        profil_id=zmiana.profil.id, ostrzezenia=(*ostrzezenia, *przejscie_v7k, *powrot_kwartalny), zmiany=zmiany
    )


@dataclass(frozen=True)
class WpisHistorii:
    """Jeden wiersz „Pokaż pełną historię zmian"/„Pokaż pełną historię"
    (kartoteki profili podatkowych i ubezpieczeniowych) — prosto z
    `core.dziennik.wpisy_encji`, bez
    przetwarzania: `dane_przed`/`dane_po` zostają napisami JSON, bo okno
    dziś nie rozstrzyga, jak je porządnie wyrenderować, a zgadnięty
    format byłby gorszy niż surowy napis."""

    id: int
    ts: str
    operacja: str
    dane_przed: str | None
    dane_po: str | None


def pobierz_historie_profili(
    cfg: Konfiguracja, conn: sqlite3.Connection, profil_id: int
) -> tuple[WpisHistorii, ...]:
    """`Pokaż pełną historię zmian` (profile podatkowe) — historia jednego
    profilu z dziennika zdarzeń (`core.dziennik.wpisy_encji`, kolumna
    `encja_id` z migracji 0026)."""
    uslugi_kpir.wymagaj_kpir(cfg)
    wiersze = dziennik.wpisy_encji(conn, encja="profil_podatkowy", encja_id=profil_id)
    return tuple(
        WpisHistorii(
            id=w["id"],
            ts=w["ts"],
            operacja=w["operacja"],
            dane_przed=w["dane_przed"],
            dane_po=w["dane_po"],
        )
        for w in wiersze
    )


# --- Kartoteka "Profile ubezpieczeniowe" ---


@dataclass(frozen=True)
class UlgaSkladkowa:
    #: Numer wpisu w `ulga_skladkowa`: okno i strona usuwają ulgę po nim.
    id: int
    rodzaj: str
    obowiazuje_od: date
    obowiazuje_do: date | None
    podstawa_prawna: str


@dataclass(frozen=True)
class OkresUbezpieczenia:
    id: int
    #: Postać CZYTELNA (`'05 11 00'`) — `podatki.kody_tytulu
    #: .sformatuj_do_czytania` na wejściu do widoku; `gui/**` nie ma
    #: rozbijać kodu na grupy samo.
    kod_tytulu: str
    #: Rozwinięcie słowne z `podatki.kody_tytulu.opis` — pusty napis, gdy
    #: kodu nie ma w (celowo małym) słowniku, nigdy zgadnięty opis.
    kod_tytulu_opis: str
    obowiazuje_od: date
    obowiazuje_do: date | None
    zakres_skladek: tuple[str, ...]
    podstawa_zdrowotnej: str
    #: Zadeklarowana podstawa składek społecznych (art. 18 ust. 8 u.s.u.s.) albo `None`,
    #: gdy nie ma deklaracji. Kwota z bazy (zapis kropkowy) w postaci liczbowej.
    podstawa_deklarowana: Decimal | None
    #: Czy ten okres OBEJMUJE dzień, na który liczono — jak `ProfilPodatkowy
    #: .biezacy`, nie „czy jest otwarty".
    biezacy: bool
    ulgi: tuple[UlgaSkladkowa, ...]

    @property
    def podstawa_deklarowana_tekst(self) -> str:
        """Podstawa do pokazania w oknie i na stronie. Brak deklaracji jest napisany,
        nie pusty: pusta komórka wygląda jak „nie wczytano"."""
        if self.podstawa_deklarowana is None:
            return "bez deklaracji"
        return formatuj_kwote(self.podstawa_deklarowana)


@dataclass(frozen=True)
class PodstawaEtatu:
    """Okno podstawy emerytalnej i rentowej z etatu za miesiące
    `miesiac_od`–`miesiac_do` (RRRR-MM, `None` = trwa). Kwota za miesiąc."""

    id: int
    miesiac_od: str
    miesiac_do: str | None
    kwota: Decimal

    @property
    def kwota_tekst(self) -> str:
        """Kwota do wyświetlenia (okno, strona) w formacie kwot programu."""
        return formatuj_kwote(self.kwota)


@dataclass(frozen=True)
class ProfilUbezpieczonego:
    id: int
    imie: str
    nazwisko: str
    #: NIGDY pełny PESEL — patrz `podatki.ubezpieczenie.maskuj_pesel`.
    pesel_zamaskowany: str
    rola: str
    aktywny: bool
    okresy: tuple[OkresUbezpieczenia, ...]
    #: Kartoteka podstaw z etatu, od najnowszej; niezależna od okresów.
    podstawy_etatu: tuple[PodstawaEtatu, ...]


def _widok_okresu_ubezpieczenia(
    conn: sqlite3.Connection,
    okres: podatki_ubezpieczenie.OkresUbezpieczenia,
    na_dzien: date,
) -> OkresUbezpieczenia:
    return OkresUbezpieczenia(
        id=okres.id,
        kod_tytulu=podatki_kody_tytulu.sformatuj_do_czytania(okres.kod_tytulu),
        kod_tytulu_opis=podatki_kody_tytulu.opis(okres.kod_tytulu) or "",
        obowiazuje_od=okres.obowiazuje_od,
        obowiazuje_do=okres.obowiazuje_do,
        zakres_skladek=okres.zakres_skladek,
        podstawa_zdrowotnej=okres.podstawa_zdrowotnej,
        podstawa_deklarowana=(
            None if okres.podstawa_deklarowana is None else parsuj_kwote(okres.podstawa_deklarowana)
        ),
        biezacy=okres.obowiazuje(na_dzien),
        ulgi=tuple(
            UlgaSkladkowa(
                id=u.id,
                rodzaj=u.rodzaj,
                obowiazuje_od=u.obowiazuje_od,
                obowiazuje_do=u.obowiazuje_do,
                podstawa_prawna=u.podstawa_prawna,
            )
            for u in podatki_ubezpieczenie.ulgi_okresu(conn, okres.id)
        ),
    )


def dane_profili_ubezpieczeniowych(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, na_dzien: date
) -> tuple[ProfilUbezpieczonego, ...]:
    """Kartoteka „Profile ubezpieczeniowe". Czysty ODCZYT —
    zwraca WSZYSTKIE osoby i WSZYSTKIE ich okresy (oś czasu w kartotece
    pokazuje pełną historię naraz, nie stan jednego dnia); `na_dzien`
    rozstrzyga wyłącznie, który okres/profil dostaje `biezacy=True`."""
    uslugi_kpir.wymagaj_kpir(cfg)
    return tuple(
        ProfilUbezpieczonego(
            id=osoba.id,
            imie=osoba.imie,
            nazwisko=osoba.nazwisko,
            pesel_zamaskowany=podatki_ubezpieczenie.maskuj_pesel(osoba.pesel),
            rola=osoba.rola,
            aktywny=osoba.aktywny,
            okresy=tuple(
                _widok_okresu_ubezpieczenia(conn, o, na_dzien)
                for o in podatki_ubezpieczenie.okresy_osoby(conn, osoba.id)
            ),
            podstawy_etatu=tuple(
                _widok_podstawy_etatu(p)
                for p in podatki_ubezpieczenie.lista_podstaw_etatu(conn, osoba.id)
            ),
        )
        for osoba in podatki_ubezpieczenie.lista_ubezpieczonych(conn)
    )


def _widok_podstawy_etatu(p: podatki_ubezpieczenie.PodstawaEtatu) -> PodstawaEtatu:
    return PodstawaEtatu(id=p.id, miesiac_od=p.miesiac_od, miesiac_do=p.miesiac_do, kwota=p.kwota)


def _okno_do_dziennika(p: podatki_ubezpieczenie.PodstawaEtatu) -> dict[str, object]:
    return {
        "id": p.id,
        "miesiac_od": p.miesiac_od,
        "miesiac_do": p.miesiac_do,
        "kwota": f"{p.kwota:.2f}",
    }


def zapisz_profil_ubezpieczonego(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    imie: str,
    nazwisko: str,
    pesel: str,
    rola: str,
) -> int:
    """`+ Dodaj profil ubezpieczonego` — wprowadza dane
    osobowe (PESEL) do bazy; PESEL nigdy nie wraca stąd do GUI (patrz
    `ProfilUbezpieczonego.pesel_zamaskowany`) i nie trafia do dziennika
    zdarzeń — pełny numer w `dane_po` obszedłby maskowanie, które ma
    chronić."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = podatki_ubezpieczenie.zapisz_ubezpieczonego(
            conn, imie=imie, nazwisko=nazwisko, pesel=pesel, rola=rola
        )
        dziennik.zapisz(
            conn,
            operacja="ubezpieczony_zapisany",
            encja="ubezpieczony",
            encja_id=id_nowy,
            dane_po={"imie": imie.strip(), "nazwisko": nazwisko.strip(), "rola": rola},
        )
        return id_nowy


def zapisz_okres_ubezpieczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ubezpieczony_id: int,
    kod_tytulu: str,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    zakres_skladek: tuple[str, ...],
    podstawa_zdrowotnej: str,
    podstawa_deklarowana: str | None = None,
) -> int:
    """`+ Dodaj okres ubezpieczenia` — `kod_tytulu` przyjmuje dowolny
    zapis (`'05 70 00'` albo `'057000'`), normalizacja do postaci
    kanonicznej siedzi w `podatki.ubezpieczenie.zapisz_okres`.
    `podstawa_deklarowana` to kwota składki standardowej/preferencyjnej/
    Małego ZUS Plus (art. 18 ust. 8, 18a, 18c u.s.u.s.) albo `None` —
    tryb jej wymagający odmówi wyliczenia, dopóki jej nie zapisano.
    Podstawę z etatu zapisuje `zapisz_podstawe_etatu`, nie okres.
    Odmawia przy nakładających się okresach tej samej osoby (baza,
    `podatki.nakladanie_okresow_ubezpieczenia`)."""
    uslugi_kpir.wymagaj_kpir(cfg)
    obowiazuje_od = _parsuj_date_pola(
        obowiazuje_od_tekst,
        blad=NieprawidloweDaneError,
        nazwa_pola="Obowiązuje od",
    )
    obowiazuje_do = (
        _parsuj_date_pola(
            obowiazuje_do_tekst,
            blad=NieprawidloweDaneError,
            nazwa_pola="Obowiązuje do",
        )
        if obowiazuje_do_tekst
        else None
    )
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = podatki_ubezpieczenie.zapisz_okres(
            conn,
            ubezpieczony_id=ubezpieczony_id,
            kod_tytulu=kod_tytulu,
            obowiazuje_od=obowiazuje_od,
            obowiazuje_do=obowiazuje_do,
            podstawa_zdrowotnej=podstawa_zdrowotnej,
            podstawa_deklarowana=podstawa_deklarowana,
            zakres_skladek=zakres_skladek,
        )
        dziennik.zapisz(
            conn,
            operacja="okres_ubezpieczenia_zapisany",
            encja="okres_ubezpieczenia",
            encja_id=id_nowy,
            dane_po={
                "ubezpieczony_id": ubezpieczony_id,
                "kod_tytulu": kod_tytulu,
                "obowiazuje_od": obowiazuje_od.isoformat(),
                "podstawa_zdrowotnej": podstawa_zdrowotnej,
                "podstawa_deklarowana": podstawa_deklarowana,
                "zakres_skladek": list(zakres_skladek),
            },
        )
        return id_nowy


def _pokrycie_miesiaca(miesiac: str, okres: tuple[date | None, date | None]) -> tuple[date, date] | None:
    """Dni miesiąca `RRRR-MM` objęte okresem wspólnika `(od, do)` jako przedział `(pierwszy, ostatni)` albo `None`, gdy
    okres miesiąca nie dotyka. `od` równe `None` to pusty zakres. Przedział zmienia się przy każdym przesunięciu
    początku albo końca w obrębie miesiąca, także wtedy, gdy miesiąc pozostaje tylko częściowo objęty."""
    od, do = okres
    if od is None:
        return None
    pierwszy = date.fromisoformat(f"{miesiac}-01")
    ostatni = pierwszy.replace(day=calendar.monthrange(pierwszy.year, pierwszy.month)[1])
    if od > ostatni or (do is not None and do < pierwszy):
        return None
    return (max(od, pierwszy), ostatni if do is None else min(do, ostatni))


def _miesiace_zmiany_pokrycia(
    conn: sqlite3.Connection,
    *,
    stary: tuple[date | None, date | None],
    nowy: tuple[date | None, date | None],
) -> tuple[str, ...]:
    """Rozliczone miesiące, których pokrycie okresem wspólnika się zmienia. Zapis ma pusty stary zakres, zamknięcie
    stary zakres otwarty, usunięcie pusty nowy. Taki miesiąc z wpłatą albo złożoną DRA idzie do korekty."""
    poczatki = [od for od, _ in (stary, nowy) if od is not None]
    if not poczatki:
        return ()
    rozliczone = podatki_ubezpieczenie.miesiace_rozliczone_wspolnika(conn, od=min(poczatki), do=None)
    return tuple(
        miesiac
        for miesiac in rozliczone
        if _pokrycie_miesiaca(miesiac, stary) != _pokrycie_miesiaca(miesiac, nowy)
    )


def _odmowa_bez_korekty_wspolnika(miesiace: tuple[str, ...]) -> NieprawidloweDaneError:
    """Zmiana okresu wspólnika, która przelicza rozliczone miesiące, idzie tylko z potwierdzeniem korekty DRA za nie.
    Treść jak przy składkach właściciela, z zapisem o okresie wspólnika. Bez potwierdzenia nic w bazie się nie zmienia."""
    return NieprawidloweDaneError(
        f"Zmiana okresu wspólnika przelicza rozliczone miesiące {', '.join(miesiace)} (wpłacona składka albo złożona "
        "DRA), więc wymaga potwierdzenia korekty DRA za te miesiące (`--potwierdzam-korekte-dra` w CLI; pole "
        "potwierdzenia w oknie i na stronie). Bez potwierdzenia nic się nie zmienia.",
        kod="podatki.korekta_dra_bez_potwierdzenia",
    )


def _uwagi_zmiany_okresu(cfg: Konfiguracja, conn: sqlite3.Connection, miesiace: tuple[str, ...]) -> tuple[str, ...]:
    """Zdania do zapisu po zmianie okresu wspólnika, już po commicie: korekta DRA za przeliczone miesiące oraz
    ostrzeżenia, gdy DRA niezłożonego miesiąca nie udało się oznaczyć jako nieaktualną. Program korekty nie składa."""
    if not miesiace:
        return ()
    # Import leniwy: `uslugi.zus` przez `uslugi.kpir` i `rozliczenie` wraca do tego modułu.
    from eliczydlo.uslugi import zus as uslugi_zus

    uwagi = [f"Za miesiące {', '.join(miesiace)} trzeba złożyć korektę DRA; program jej nie składa."]
    for miesiac in miesiace:
        if zlozenia_model.czy_zlozono(
            conn, kanal=uslugi_zus.KANAL_ZLOZENIA, rodzaj=uslugi_zus.RODZAJ_ZLOZENIA, okres=miesiac
        ):
            continue
        for sciezka in uslugi_zus.pliki_dra_za_okres(cfg, miesiac):
            if sciezka.is_file():
                uwagi.extend(uslugi_zus.oznacz_plik_dra_nieaktualny(sciezka))
    return tuple(uwagi)


def _okres_wspolnika_o_id(conn: sqlite3.Connection, okres_id: int) -> podatki_wspolnik.OkresWspolnika | None:
    return next((o for o in podatki_wspolnik.okresy(conn) if o.id == okres_id), None)


def zapisz_okres_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    tytul_skladek_tekst: str = "",
    potwierdzam_korekte_dra: bool = False,
) -> tuple[int, tuple[str, ...]]:
    """`podatki wspolnik-okres`, okno i strona: wpis spółki do KRS jedynego wspólnika w kartotece właściciela.
    Data wykreślenia jest pusta, dopóki spółka istnieje. Tytuł składek (`jdg`, `wspolnik`) jest pusty, dopóki
    nie wybrano go przy zbiegu. Odmowa bez JDG w kartotece (`podatki.wspolnik`)."""
    uslugi_kpir.wymagaj_kpir(cfg)
    obowiazuje_od = _parsuj_date_pola(
        obowiazuje_od_tekst, blad=NieprawidloweDaneError, nazwa_pola="Wpis do KRS"
    )
    obowiazuje_do = (
        _parsuj_date_pola(obowiazuje_do_tekst, blad=NieprawidloweDaneError, nazwa_pola="Wykreślenie z KRS")
        if obowiazuje_do_tekst
        else None
    )
    tytul_skladek = tytul_skladek_tekst.strip() or None
    do_korekty = _miesiace_zmiany_pokrycia(conn, stary=(None, None), nowy=(obowiazuje_od, obowiazuje_do))
    if do_korekty and not potwierdzam_korekte_dra:
        raise _odmowa_bez_korekty_wspolnika(do_korekty)
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = podatki_wspolnik.zapisz_okres(
            conn, obowiazuje_od=obowiazuje_od, obowiazuje_do=obowiazuje_do, tytul_skladek=tytul_skladek
        )
        dziennik.zapisz(
            conn,
            operacja="okres_wspolnika_zapisany",
            encja="okres_wspolnika",
            encja_id=id_nowy,
            dane_po={
                "obowiazuje_od": obowiazuje_od.isoformat(),
                "obowiazuje_do": obowiazuje_do.isoformat() if obowiazuje_do is not None else None,
                "tytul_skladek": tytul_skladek,
                "miesiace_do_korekty_dra": list(do_korekty),
            },
        )
    return id_nowy, _uwagi_zmiany_okresu(cfg, conn, do_korekty)


def ustaw_tytul_skladek_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    tytul_skladek_tekst: str,
    dzis: date | None = None,
    od_poczatku: bool = False,
    potwierdzam_korekte_dra: bool = False,
) -> str:
    """`podatki wspolnik-okres --tytul-skladek`, okno i strona: wybór tytułu składek przy zbiegu JDG i wspólnictwa
    w najnowszym okresie wspólnika. Bez wyboru DRA i składka miesiąca w zbiegu odmawiają.
    Zmiana obowiązuje od bieżącego miesiąca (`dzis`, domyślnie dziś), miesiące już liczone zostają przy swoim tytule.
    `od_poczatku` zmienia tytuł od początku okresu. Rozliczone miesiące (wpłata albo złożona DRA) przelicza tylko
    z `potwierdzam_korekte_dra`. Zwraca zdanie dla użytkownika."""
    uslugi_kpir.wymagaj_kpir(cfg)
    tytul_skladek = tytul_skladek_tekst.strip()
    if od_poczatku:
        okres = podatki_wspolnik.okres_do_zgloszenia(conn)
        # DRA idzie przed pytaniem o korektę: złożona DRA odmawia bez względu na potwierdzenie.
        podatki_wspolnik.sprawdz_dra_przed_zmiana_tytulu_od_poczatku(conn, okres)
        # Korekta DRA dotyczy tylko rozliczonych miesięcy, w których tytuł się zmienia: reszta liczy się tak samo.
        rozliczone = _rozliczone_z_inna_zmiana_tytulu(
            conn, okres, tytul_skladek=tytul_skladek, dzis=dzis or date.today()
        )
        if rozliczone and not potwierdzam_korekte_dra:
            raise _odmowa_bez_korekty_tytulu(rozliczone)
    with operacja(conn, kontekst), transakcja(conn):
        id_okresu, od_miesiaca = podatki_wspolnik.ustaw_tytul_skladek(
            conn, tytul_skladek=tytul_skladek, dzis=dzis or date.today(), od_poczatku=od_poczatku
        )
        dziennik.zapisz(
            conn,
            operacja="okres_wspolnika_tytul_skladek",
            encja="okres_wspolnika",
            encja_id=id_okresu,
            dane_po={"tytul_skladek": tytul_skladek, "od_miesiaca": od_miesiaca.isoformat()},
        )
    if od_poczatku:
        # Przy zmianie od początku wszystkie miesiące okresu dostają nowy tytuł, więc zdanie nie mówi o poprzednich.
        tekst = f"Zapisano tytuł składek w okresie wspólnika nr {id_okresu} od początku okresu ({od_miesiaca.strftime('%Y-%m')})."
        uwagi = _oznacz_niezlozone_dra(cfg, conn, rozliczone_do_korekty=rozliczone)
        return _komunikat_korekty(" ".join((tekst, *uwagi)), rozliczone)
    return (
        f"Zapisano tytuł składek w okresie wspólnika nr {id_okresu} od {od_miesiaca.strftime('%Y-%m')}, "
        "wcześniejsze miesiące zostają przy poprzednim."
    )


def _oznacz_niezlozone_dra(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rozliczone_do_korekty: tuple[str, ...]
) -> tuple[str, ...]:
    """Pliki DRA przygotowane, ale niezłożone, za miesiące zmienione przez tytuł od początku okresu, dostają nazwę
    `.nieaktualny`. Złożonej DRA ta funkcja nie rusza: za nią odmawia już `sprawdz_dra_przed_zmiana_tytulu_od_poczatku`.
    Zwraca zdania o ewentualnych błędach zmiany nazwy."""
    from eliczydlo.uslugi import zus as uslugi_zus

    uwagi: list[str] = []
    for miesiac in rozliczone_do_korekty:
        if zlozenia_model.czy_zlozono(
            conn, kanal=uslugi_zus.KANAL_ZLOZENIA, rodzaj=uslugi_zus.RODZAJ_ZLOZENIA, okres=miesiac
        ):
            continue
        for sciezka in uslugi_zus.pliki_dra_za_okres(cfg, miesiac):
            if sciezka.is_file():
                uwagi.extend(uslugi_zus.oznacz_plik_dra_nieaktualny(sciezka))
    return tuple(uwagi)


def _rozliczone_z_inna_zmiana_tytulu(
    conn: sqlite3.Connection, okres: podatki_wspolnik.OkresWspolnika, *, tytul_skladek: str, dzis: date
) -> tuple[str, ...]:
    """Rozliczone miesiące okresu, dla których nowy tytuł różni się od tytułu obowiązującego przed zmianą.
    Tytuł od początku okresu przelicza tylko te miesiące; miesiąc z tym samym tytułem zostaje bez zmiany."""
    rozliczone = podatki_ubezpieczenie.miesiace_rozliczone_wspolnika(
        conn, od=okres.obowiazuje_od, do=okres.obowiazuje_do
    )
    zmienione: list[str] = []
    for miesiac in rozliczone:
        rok, mies = int(miesiac[:4]), int(miesiac[5:7])
        przed = podatki_wspolnik.tytul_skladek_na_miesiac(conn, okres.id, date(rok, mies, 1))
        if przed != tytul_skladek:
            zmienione.append(miesiac)
    return tuple(zmienione)


def _odmowa_bez_korekty_tytulu(miesiace: tuple[str, ...]) -> NieprawidloweDaneError:
    """Zmiana tytułu od początku okresu przelicza rozliczone miesiące, więc idzie tylko z potwierdzeniem korekty DRA."""
    return NieprawidloweDaneError(
        f"Zmiana tytułu składek od początku okresu przelicza rozliczone miesiące {', '.join(miesiace)} (wpłacona "
        "składka albo złożona DRA), więc wymaga potwierdzenia korekty DRA za te miesiące (`--potwierdzam-korekte-dra` "
        "w CLI; pole potwierdzenia w oknie i na stronie). Bez potwierdzenia nic się nie zmienia.",
        kod="podatki.korekta_dra_bez_potwierdzenia",
    )


def ustaw_chorobowa_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    chorobowa_tekst: str,
    od_miesiaca_tekst: str | None = None,
    potwierdzam_korekte_dra: bool = False,
    potwierdzam_date_z_wniosku: bool = False,
    dzisiaj: date | None = None,
) -> str:
    """`podatki wspolnik-okres --chorobowa`, okno i strona: odpowiedź o dobrowolną chorobową (`tak` albo `nie`)
    w najnowszym okresie wspólnika.

    Pierwsza odpowiedź obowiązuje od początku okresu i nie podaje się dla niej dnia. Zmiana odpowiedzi, która
    już działa, obowiązuje od pierwszego dnia miesiąca z wniosku złożonego w ZUS (`od_miesiaca_tekst`, RRRR-MM-DD),
    zgodnie z art. 14 ust. 1 u.s.u.s. Dzień z wniosku może być przed dzisiejszą datą, ale wtedy wymaga
    `potwierdzam_date_z_wniosku`, bo program nie zna dnia złożenia w ZUS, tylko dzień wpisu. Zmiana w środku
    miesiąca jest odmową: program nie liczy chorobowej za część miesiąca. Miesiące przed dniem zmiany zachowują
    składkę, którą liczyła poprzednia odpowiedź. Zmiana przelicza rozliczone miesiące od tego dnia (wpłacona
    składka albo złożona DRA) tylko z `potwierdzam_korekte_dra`; program nie składa korekty DRA, więc zwraca
    miesiące do korekty. Poprawka odpowiedzi bez dnia jest możliwa, dopóki w okresie nie ma zmian z dniem.
    Gdy taka poprawka zmienia składkę rozliczonych miesięcy, wymaga potwierdzenia korekty DRA
    i wypisuje te miesiące."""
    uslugi_kpir.wymagaj_kpir(cfg)
    odpowiedz = chorobowa_tekst.strip().lower()
    if odpowiedz not in ("tak", "nie"):
        raise NieprawidloweDaneError(
            f"Odpowiedź o chorobową {chorobowa_tekst.strip()!r} nie istnieje. Wpisz 'tak' (zgłoszona) "
            "albo 'nie'.",
            kod=podatki_wspolnik.KOD_CHOROBOWA_WARTOSC,
        )
    chorobowa = odpowiedz == "tak"
    dzis = dzisiaj or date.today()
    od: date | None = None
    if od_miesiaca_tekst is not None and od_miesiaca_tekst.strip():
        od = _parsuj_date_pola(od_miesiaca_tekst, blad=NieprawidloweDaneError, nazwa_pola="zmiana obowiązuje od")
    with operacja(conn, kontekst), transakcja(conn):
        okres = podatki_wspolnik.okres_do_zgloszenia(conn)
        if okres.chorobowa is None:
            if od is not None:
                raise NieprawidloweDaneError(
                    "Pierwsza odpowiedź o chorobową obowiązuje od początku okresu wspólnika, więc nie podaje się "
                    "dla niej dnia. Dzień podaje się przy zmianie odpowiedzi, która już działa.",
                    kod=podatki_wspolnik.KOD_CHOROBOWA_OD,
                )
            podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=chorobowa)
            dziennik.zapisz(
                conn,
                operacja="okres_wspolnika_chorobowa",
                encja="okres_wspolnika",
                encja_id=okres.id,
                dane_przed={"chorobowa": None},
                dane_po={"chorobowa": chorobowa},
            )
            return f"Zapisano odpowiedź o chorobową w okresie wspólnika nr {okres.id}: {odpowiedz} od początku okresu."

        zmiany = podatki_wspolnik.zmiany_chorobowej(conn, okres.id)
        poczatek = okres.obowiazuje_od.replace(day=1)
        if od == poczatek:
            # Pierwszy dzień okresu oznacza odpowiedź od początku okresu, nie zmianę, więc idzie tą samą drogą co bez dnia.
            od = None
        if od is None:
            if zmiany:
                raise NieprawidloweDaneError(
                    "Zmiana odpowiedzi o chorobową, która już zaczęła działać, wymaga dnia z wniosku złożonego w ZUS: "
                    "podaj pierwszy dzień miesiąca (RRRR-MM-DD), od którego obowiązuje.",
                    kod=podatki_wspolnik.KOD_CHOROBOWA_OD,
                )
            przed = okres.chorobowa
            if przed == chorobowa:
                return f"Odpowiedź o chorobową bez zmian w okresie wspólnika nr {okres.id}."
            # Poprawka odpowiedzi od początku okresu zmienia składkę każdego rozliczonego miesiąca, w którym odpowiedź
            # wypada inaczej, więc te miesiące idą do korekty DRA i wymagają potwierdzenia.
            rozliczone_okresu = podatki_ubezpieczenie.miesiace_rozliczone_wspolnika(
                conn, od=okres.obowiazuje_od, do=okres.obowiazuje_do
            )
            do_korekty = tuple(
                miesiac
                for miesiac in rozliczone_okresu
                if podatki_wspolnik.chorobowa_po_zmianach(przed, zmiany, _pierwszy_dzien_miesiaca(miesiac))
                != podatki_wspolnik.chorobowa_po_zmianach(chorobowa, zmiany, _pierwszy_dzien_miesiaca(miesiac))
            )
            if do_korekty and not potwierdzam_korekte_dra:
                raise _odmowa_bez_korekty_dra(poczatek, do_korekty)
            podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=chorobowa)
            dziennik.zapisz(
                conn,
                operacja="okres_wspolnika_chorobowa",
                encja="okres_wspolnika",
                encja_id=okres.id,
                dane_przed={"chorobowa": przed, "od": poczatek.isoformat()},
                dane_po={
                    "chorobowa": chorobowa,
                    "od": poczatek.isoformat(),
                    "miesiace_do_korekty_dra": list(do_korekty),
                },
            )
            return _komunikat_korekty(
                f"Poprawiono odpowiedź o chorobową w okresie wspólnika nr {okres.id}: {odpowiedz}.", do_korekty
            )

        if od.day != 1:
            # Art. 18 ust. 9 u.s.u.s. zmniejsza najniższą podstawę za część miesiąca, ale tylko przy objęciu
            # albo ustaniu ubezpieczeń emerytalnego i rentowych. Składki chorobowej za część miesiąca program
            # nie liczy, więc zmiany w środku miesiąca nie przyjmuje.
            raise NieprawidloweDaneError(
                f"Zmiana odpowiedzi o chorobową od {od.isoformat()} wypada w środku miesiąca. Składka chorobowa "
                "wspólnika liczy się za pełny miesiąc, a program nie ma reguły na część miesiąca: art. 18 ust. 9 "
                "u.s.u.s. dotyczy najniższej podstawy emerytalnej i rentowej, nie chorobowej. Podaj pierwszy dzień "
                "miesiąca, od którego zgłoszenie działa; składkę za ten miesiąc rozlicz poza programem.",
                kod=podatki_wspolnik.KOD_CHOROBOWA_OD,
            )
        if od <= okres.obowiazuje_od.replace(day=1):
            raise NieprawidloweDaneError(
                f"Zmiana odpowiedzi o chorobową nie może obowiązywać od pierwszego miesiąca okresu wspólnika "
                f"({okres.obowiazuje_od.strftime('%Y-%m')}); tę odpowiedź ustawia się od początku okresu.",
                kod=podatki_wspolnik.KOD_CHOROBOWA_OD,
            )
        if okres.obowiazuje_do is not None and od > okres.obowiazuje_do:
            raise NieprawidloweDaneError(
                f"Zmiana odpowiedzi o chorobową wypada po końcu okresu wspólnika ({okres.obowiazuje_do.isoformat()}).",
                kod=podatki_wspolnik.KOD_CHOROBOWA_OD,
            )
        if od < dzis and not potwierdzam_date_z_wniosku:
            # Art. 14 ust. 1 u.s.u.s.: objęcie chorobowym działa od dnia wskazanego w zgłoszeniu, nie wcześniej
            # niż od dnia jego złożenia w ZUS. Program tego dnia nie zna, więc data przeszła idzie tylko z potwierdzeniem,
            # że to dzień z wniosku, a nie dzień wpisu do programu.
            raise NieprawidloweDaneError(
                f"Dzień {od.isoformat()} jest przed dzisiejszą datą {dzis.isoformat()}. Data przeszła jest dozwolona "
                "tylko wtedy, gdy to dzień wskazany w zgłoszeniu złożonym w ZUS (art. 14 ust. 1 u.s.u.s.), a nie dzień "
                "wpisu do programu.\n"
                "CO ZROBIĆ: potwierdź, że to dzień z wniosku (`--potwierdzam-date-z-wniosku` w CLI; pole potwierdzenia "
                "w oknie i na stronie).",
                kod=podatki_wspolnik.KOD_CHOROBOWA_DATA_PRZESZLA,
            )

        po_zmianach = tuple(sorted({**dict(zmiany), od: chorobowa}.items()))
        rozliczone = podatki_ubezpieczenie.miesiace_rozliczone_wspolnika(conn, od=od, do=okres.obowiazuje_do)
        do_korekty = tuple(
            miesiac
            for miesiac in rozliczone
            if podatki_wspolnik.chorobowa_po_zmianach(okres.chorobowa, zmiany, _pierwszy_dzien_miesiaca(miesiac))
            != podatki_wspolnik.chorobowa_po_zmianach(okres.chorobowa, po_zmianach, _pierwszy_dzien_miesiaca(miesiac))
        )
        if do_korekty and not potwierdzam_korekte_dra:
            raise _odmowa_bez_korekty_dra(od, do_korekty)
        przed_od = podatki_wspolnik.chorobowa_po_zmianach(okres.chorobowa, zmiany, od)
        podatki_wspolnik.zapisz_zmiane_chorobowej(conn, okres_id=okres.id, od=od, chorobowa=chorobowa)
        dziennik.zapisz(
            conn,
            operacja="okres_wspolnika_chorobowa",
            encja="okres_wspolnika",
            encja_id=okres.id,
            dane_przed={"chorobowa": przed_od, "od": od.isoformat()},
            dane_po={
                "chorobowa": chorobowa,
                "od": od.isoformat(),
                "miesiace_do_korekty_dra": list(do_korekty),
            },
        )
    tekst = f"Zapisano odpowiedź o chorobową w okresie wspólnika nr {okres.id}: {odpowiedz} od {od.isoformat()}."
    return _komunikat_korekty(tekst, do_korekty)


def _pierwszy_dzien_miesiaca(miesiac: str) -> date:
    """Pierwszy dzień miesiąca `RRRR-MM` (napis z rozliczeń)."""
    return date.fromisoformat(f"{miesiac}-01")


def zamknij_okres_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_do_tekst: str,
    potwierdzam_korekte_dra: bool = False,
) -> tuple[int, tuple[str, ...]]:
    """`podatki wspolnik-zamknij`, okno i strona: wykreślenie z KRS w okresie wspólnika, który trwa."""
    uslugi_kpir.wymagaj_kpir(cfg)
    obowiazuje_do = _parsuj_date_pola(
        obowiazuje_do_tekst, blad=NieprawidloweDaneError, nazwa_pola="Wykreślenie z KRS"
    )
    otwarty = next((o for o in podatki_wspolnik.okresy(conn) if o.obowiazuje_do is None), None)
    do_korekty: tuple[str, ...] = ()
    if otwarty is not None and obowiazuje_do >= otwarty.obowiazuje_od:
        do_korekty = _miesiace_zmiany_pokrycia(
            conn, stary=(otwarty.obowiazuje_od, None), nowy=(otwarty.obowiazuje_od, obowiazuje_do)
        )
    if do_korekty and not potwierdzam_korekte_dra:
        raise _odmowa_bez_korekty_wspolnika(do_korekty)
    with operacja(conn, kontekst), transakcja(conn):
        id_okresu = podatki_wspolnik.zamknij_okres(conn, obowiazuje_do=obowiazuje_do)
        dziennik.zapisz(
            conn,
            operacja="okres_wspolnika_zamkniety",
            encja="okres_wspolnika",
            encja_id=id_okresu,
            dane_po={"obowiazuje_do": obowiazuje_do.isoformat(), "miesiace_do_korekty_dra": list(do_korekty)},
        )
    return id_okresu, _uwagi_zmiany_okresu(cfg, conn, do_korekty)


def popraw_okres_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str,
    potwierdzam_korekte_dra: bool = False,
    zgloszenie_niewyslane_albo_skorygowane: bool = False,
) -> tuple[int, tuple[str, ...]]:
    """`podatki wspolnik-popraw`, okno i strona: poprawa dat okresu wspólnika po błędnym wpisie. Odmawia, gdy za ten
    okres przygotowano ZUA/ZZA/ZWUA albo złożono DRA (`podatki_wspolnik.popraw_okres`). Pusta data wykreślenia to okres trwający.
    `zgloszenie_niewyslane_albo_skorygowane` zdejmuje przygotowane ZUA/ZZA/ZWUA z bazy i oznacza ich pliki jako nieaktualne
    (program nie wie, czy plik poszedł do ZUS, więc to decyzja człowieka). Złożona DRA dalej odmawia."""
    uslugi_kpir.wymagaj_kpir(cfg)
    obowiazuje_od = _parsuj_date_pola(
        obowiazuje_od_tekst, blad=NieprawidloweDaneError, nazwa_pola="Wpis do KRS"
    )
    obowiazuje_do = (
        _parsuj_date_pola(obowiazuje_do_tekst, blad=NieprawidloweDaneError, nazwa_pola="Wykreślenie z KRS")
        if obowiazuje_do_tekst.strip()
        else None
    )
    przed = _okres_wspolnika_o_id(conn, okres_id)
    do_korekty: tuple[str, ...] = ()
    if przed is not None:
        do_korekty = _miesiace_zmiany_pokrycia(
            conn, stary=(przed.obowiazuje_od, przed.obowiazuje_do), nowy=(obowiazuje_od, obowiazuje_do)
        )
    if do_korekty and not potwierdzam_korekte_dra:
        raise _odmowa_bez_korekty_wspolnika(do_korekty)
    zgloszenia = _zgloszenia_okresu(conn, okres_id) if zgloszenie_niewyslane_albo_skorygowane else ()
    with operacja(conn, kontekst), transakcja(conn):
        if zgloszenia:
            conn.execute("DELETE FROM wspolnik_zgloszenie WHERE okres_id = ?", (okres_id,))
        id_okresu = podatki_wspolnik.popraw_okres(
            conn,
            okres_id=okres_id,
            obowiazuje_od=obowiazuje_od,
            obowiazuje_do=obowiazuje_do,
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )
        dziennik.zapisz(
            conn,
            operacja="okres_wspolnika_poprawiony",
            encja="okres_wspolnika",
            encja_id=id_okresu,
            dane_przed={"zgloszenia_usuniete": [{"rodzaj": r, "sciezka": s} for r, s in zgloszenia]},
            dane_po={
                "obowiazuje_od": obowiazuje_od.isoformat(),
                "obowiazuje_do": obowiazuje_do.isoformat() if obowiazuje_do is not None else None,
                "miesiace_do_korekty_dra": list(do_korekty),
            },
        )
        for _rodzaj, sciezka in zgloszenia:
            po_zatwierdzeniu(conn, _oznacz_nieaktualny_po_zatwierdzeniu(sciezka))
    return id_okresu, (*_uwagi_zdjetych_zgloszen(zgloszenia), *_uwagi_zmiany_okresu(cfg, conn, do_korekty))


def _uwagi_zdjetych_zgloszen(zgloszenia: tuple[tuple[str, str], ...]) -> tuple[str, ...]:
    """Zdanie o każdym zgłoszeniu zdjętym z bazy przy poprawce z flagą: rodzaj, plik po zmianie nazwy i co dalej."""
    return tuple(
        f"Zdjęto {rodzaj} za ten okres; plik {Path(sciezka).name}.nieaktualny. Przygotuj zgłoszenie ponownie."
        for rodzaj, sciezka in zgloszenia
    )


def _oznacz_nieaktualny_po_zatwierdzeniu(sciezka: str) -> Callable[[], None]:
    """Akcja po udanym zapisie: plik przygotowanego zgłoszenia idzie do nieaktualnych. Zwraca nazwaną funkcję z
    adnotacjami zamiast lambdy, a `sciezka` wiąże się przy wywołaniu fabryki, nie przy pętli."""

    def akcja() -> None:
        oznacz_plik_nieaktualny(Path(sciezka))

    return akcja


def _zgloszenia_okresu(conn: sqlite3.Connection, okres_id: int) -> tuple[tuple[str, str], ...]:
    """Przygotowane ZUA/ZZA/ZWUA okresu wspólnika jako (rodzaj, ścieżka pliku)."""
    return tuple(
        (str(r[0]), str(r[1]))
        for r in conn.execute(
            "SELECT rodzaj, sciezka FROM wspolnik_zgloszenie WHERE okres_id = ? ORDER BY id", (okres_id,)
        ).fetchall()
    )


def usun_okres_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    potwierdzam_korekte_dra: bool = False,
) -> tuple[int, tuple[str, ...]]:
    """`podatki wspolnik-usun`, okno i strona: usunięcie okresu wpisanego przez pomyłkę. Te same odmowy co poprawka.
    Usunięcie kasuje pokrycie rozliczonych miesięcy, więc idzie z tą samą bramką korekty DRA co zapis."""
    uslugi_kpir.wymagaj_kpir(cfg)
    przed = _okres_wspolnika_o_id(conn, okres_id)
    do_korekty: tuple[str, ...] = ()
    if przed is not None:
        do_korekty = _miesiace_zmiany_pokrycia(
            conn, stary=(przed.obowiazuje_od, przed.obowiazuje_do), nowy=(None, None)
        )
    if do_korekty and not potwierdzam_korekte_dra:
        raise _odmowa_bez_korekty_wspolnika(do_korekty)
    with operacja(conn, kontekst), transakcja(conn):
        id_okresu = podatki_wspolnik.usun_okres(conn, okres_id=okres_id, potwierdzam_korekte_dra=potwierdzam_korekte_dra)
        dziennik.zapisz(
            conn,
            operacja="okres_wspolnika_usuniety",
            encja="okres_wspolnika",
            encja_id=id_okresu,
            dane_po={"okres_id": id_okresu, "miesiace_do_korekty_dra": list(do_korekty)},
        )
    return id_okresu, _uwagi_zmiany_okresu(cfg, conn, do_korekty)


def lista_okresow_wspolnika(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[podatki_wspolnik.OkresWspolnika, ...]:
    """`podatki wspolnik-okresy`, okno i strona: okresy wspólnika właściciela z numerami, najnowszy pierwszy.
    Numer z tej listy idzie do poprawki i usunięcia okresu. Czysty odczyt."""
    uslugi_kpir.wymagaj_kpir(cfg)
    return podatki_wspolnik.okresy(conn)


def skladka_zdrowotna_wspolnika(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, miesiac: str
) -> podatki_wspolnik.SkladkaWspolnika | None:
    """Składka zdrowotna wspólnika za miesiąc RRRR-MM, odrębna od składki JDG. `None`, gdy w tym miesiącu
    wspólnik nie podlega. Czysty odczyt."""
    uslugi_kpir.wymagaj_kpir(cfg)
    pierwszy = _parsuj_date_pola(f"{miesiac}-01", blad=NieprawidloweDaneError, nazwa_pola="Miesiąc")
    return podatki_wspolnik.skladka_zdrowotna_za_miesiac(conn, pierwszy)


def opis_skladki_zdrowotnej_wspolnika(wynik: podatki_wspolnik.SkladkaWspolnika) -> str:
    """Jeden wiersz dla konsoli, okna i strony: składka wspólnika za miesiąc z podstawą i przepisem."""
    return (
        f"Składka zdrowotna wspólnika za {wynik.miesiac}: {formatuj_kwote(wynik.skladka)} zł "
        f"(podstawa {formatuj_kwote(wynik.podstawa)} zł: przeciętne wynagrodzenie z IV kwartału "
        f"{int(wynik.miesiac[:4]) - 1} r., art. 81 ust. 2za ustawy o świadczeniach). Odrębnie od składki JDG."
    )


def zapisz_ulge_skladkowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_ubezpieczenia_id: int,
    rodzaj: str,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    podstawa_prawna: str,
    byly_pracodawca: bool | None,
    potwierdzam_korekte_dra: bool = False,
) -> str:
    """Zapisuje ulgę składkową danego okresu. Dla `rodzaj='ulga_na_start'`
    odmawia, gdy okres przekracza sześć miesięcy (art. 18 ust. 1 ustawy —
    Prawo przedsiębiorców) — `podatki.ubezpieczenie.zapisz_ulge`, stan
    7(b) ekranu Profile ubezpieczeniowe. `byly_pracodawca` to odpowiedź
    właściciela dla ulgi na start i składek preferencyjnych (`None` przy
    Małym ZUS Plus). Rozliczone miesiące, które ulga przelicza, idą tylko z
    `potwierdzam_korekte_dra`. Zwraca komunikat z miesiącami do korekty DRA."""
    uslugi_kpir.wymagaj_kpir(cfg)
    obowiazuje_od = _parsuj_date_pola(
        obowiazuje_od_tekst,
        blad=NieprawidloweDaneError,
        nazwa_pola="Obowiązuje od",
    )
    obowiazuje_do = (
        _parsuj_date_pola(
            obowiazuje_do_tekst,
            blad=NieprawidloweDaneError,
            nazwa_pola="Obowiązuje do",
        )
        if obowiazuje_do_tekst
        else None
    )
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = podatki_ubezpieczenie.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=okres_ubezpieczenia_id,
            rodzaj=rodzaj,
            obowiazuje_od=obowiazuje_od,
            obowiazuje_do=obowiazuje_do,
            podstawa_prawna=podstawa_prawna,
            byly_pracodawca=byly_pracodawca,
            data_rozpoczecia=cfg.data_rozpoczecia,
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )
        # Ulga nie zmienia rozliczonych miesięcy (zależą od wpłat i DRA), więc liczenie po zapisie daje ten sam wynik.
        do_korekty = podatki_ubezpieczenie.miesiace_do_korekty_ulgi(
            conn, okres_ubezpieczenia_id=okres_ubezpieczenia_id, od=obowiazuje_od, do=obowiazuje_do
        )
        dziennik.zapisz(
            conn,
            operacja="ulga_skladkowa_zapisana",
            encja="ulga_skladkowa",
            encja_id=id_nowy,
            dane_po={
                "okres_ubezpieczenia_id": okres_ubezpieczenia_id,
                "rodzaj": rodzaj,
                "obowiazuje_od": obowiazuje_od.isoformat(),
                "podstawa_prawna": podstawa_prawna,
                "byly_pracodawca": byly_pracodawca,
                "miesiace_do_korekty_dra": list(do_korekty),
            },
        )
        return _komunikat_korekty(f"Zapisano ulgę składkową nr {id_nowy}.", do_korekty)


def usun_okres_ubezpieczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    potwierdzam_korekte_dra: bool,
) -> str:
    """Usuwa okres ubezpieczenia wpisany przez pomyłkę (CLI `podatki okres-usun`, okno profilu, strona). Okres z ulgami
    odmawia, bo ulgi usuwa się osobno; rozliczone miesiące, które okres obejmuje, idą tylko z
    `potwierdzam_korekte_dra`. Dziennik ma stan sprzed usunięcia i miesiące do korekty DRA."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        do_korekty = podatki_ubezpieczenie.miesiace_rozliczone(
            conn, okres=podatki_ubezpieczenie.okres_o_id(conn, okres_id)
        )
        przed = podatki_ubezpieczenie.usun_okres(
            conn, okres_id=okres_id, potwierdzam_korekte_dra=potwierdzam_korekte_dra
        )
        dziennik.zapisz(
            conn,
            operacja="okres_ubezpieczenia_usuniety",
            encja="okres_ubezpieczenia",
            encja_id=okres_id,
            dane_przed={
                "ubezpieczony_id": przed.ubezpieczony_id,
                "kod_tytulu": przed.kod_tytulu,
                "obowiazuje_od": przed.obowiazuje_od.isoformat(),
                "obowiazuje_do": przed.obowiazuje_do.isoformat() if przed.obowiazuje_do else None,
                "zakres_skladek": list(przed.zakres_skladek),
                "podstawa_deklarowana": str(przed.podstawa_deklarowana) if przed.podstawa_deklarowana is not None else None,
                "podstawa_zdrowotnej": przed.podstawa_zdrowotnej,
            },
            dane_po={"miesiace_do_korekty_dra": list(do_korekty)},
        )
    return _komunikat_korekty(f"Usunięto okres ubezpieczenia nr {okres_id}.", do_korekty)


def usun_ulge_skladkowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ulga_id: int,
    potwierdzam_korekte_dra: bool,
) -> str:
    """Usuwa błędnie zapisaną ulgę składkową (CLI `podatki ulga-usun`, okno profilu, strona). Ulga
    pokrywająca rozliczone miesiące przelicza je tylko z `potwierdzam_korekte_dra`; program nie składa
    korekty DRA. Zwraca komunikat z miesiącami do korekty."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        przed = podatki_ubezpieczenie.ulga_o_id(conn, ulga_id)
        do_korekty = podatki_ubezpieczenie.miesiace_do_korekty_usuniecia(conn, ulga=przed)
        podatki_ubezpieczenie.usun_ulge(
            conn, ulga_id=ulga_id, potwierdzam_korekte_dra=potwierdzam_korekte_dra
        )
        dziennik.zapisz(
            conn,
            operacja="ulga_skladkowa_usunieta",
            encja="ulga_skladkowa",
            encja_id=ulga_id,
            dane_przed={
                "okres_ubezpieczenia_id": przed.okres_ubezpieczenia_id,
                "rodzaj": przed.rodzaj,
                "obowiazuje_od": przed.obowiazuje_od.isoformat(),
                "obowiazuje_do": przed.obowiazuje_do.isoformat() if przed.obowiazuje_do else None,
            },
            dane_po={"miesiace_do_korekty_dra": list(do_korekty)},
        )
    return _komunikat_korekty(f"Usunięto ulgę składkową nr {ulga_id}.", do_korekty)


def zapisz_skladke_reczna(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    miesiac: str,
    kwota_tekst: str,
    potwierdzam_korekte_dra: bool = False,
) -> str:
    """Kwota składek społecznych za pierwszy niepełny miesiąc, wpisana przez
    właściciela (CLI `podatki skladka-reczna`, okno profilu, strona). Zmiana kwoty za miesiąc już rozliczony
    idzie tylko z `potwierdzam_korekte_dra`.
    Odblokowuje zaliczkę PIT i kartę składki zdrowotnej za ten miesiąc; DRA
    za ten miesiąc nie powstaje. Zapis trafia do dziennika zdarzeń."""
    uslugi_kpir.wymagaj_kpir(cfg)
    kwota = parsuj_kwote(kwota_tekst)
    with operacja(conn, kontekst), transakcja(conn):
        id_wpisu, poprzednia, do_korekty = skladki_spoleczne.zapisz_skladke_reczna(
            conn,
            miesiac=miesiac,
            kwota=kwota,
            data_zakonczenia=koniec_jdg(cfg, conn),
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )
        dziennik.zapisz(
            conn,
            operacja="skladka_reczna_zapisana",
            encja="skladka_reczna_miesiaca",
            encja_id=id_wpisu,
            dane_przed=None if poprzednia is None else {"kwota": f"{poprzednia:.2f}"},
            dane_po={"miesiac": miesiac, "kwota": f"{kwota:.2f}", "miesiace_do_korekty_dra": list(do_korekty)},
        )
        return _komunikat_korekty(f"Zapisano składki za {miesiac}: {kwota:.2f} zł (wpis nr {id_wpisu}).", do_korekty)


def _odmowa_bez_korekty_dra(od: date, miesiace: tuple[str, ...]) -> NieprawidloweDaneError:
    """Odmowa zmiany odpowiedzi o chorobową, która zmienia składkę za rozliczone miesiące: program nie składa korekty DRA."""
    return NieprawidloweDaneError(
        f"Zmiana odpowiedzi o chorobową od {od.isoformat()} zmienia składkę za rozliczone miesiące "
        f"{', '.join(miesiace)} (wpłacona składka albo złożona DRA). Program nie składa korekty DRA, "
        "więc bez potwierdzenia nic się nie zmienia.\n"
        "CO ZROBIĆ: potwierdź korektę DRA za te miesiące (`--potwierdzam-korekte-dra` w CLI; pole "
        "potwierdzenia w oknie i na stronie).",
        kod="podatki.korekta_dra_bez_potwierdzenia",
    )


def _komunikat_korekty(tekst: str, miesiace: tuple[str, ...]) -> str:
    """Komunikat zapisu z miesiącami, za które trzeba złożyć korektę DRA. Program jej nie składa."""
    if not miesiace:
        return tekst
    return f"{tekst} Za miesiące {', '.join(miesiace)} trzeba złożyć korektę DRA; program jej nie składa."


def dezaktywuj_osobe_ubezpieczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ubezpieczony_id: int,
) -> str:
    """`Dezaktywuj osobę` (CLI `podatki osoba-dezaktywuj`, okno, strona): zmienia wskazanie „aktywny”. Odmawia, gdy
    cokolwiek w kartotece trwa albo ma rozliczone miesiące (`podatki.ubezpieczenie.dezaktywuj_osobe`). Dziennik ma stan
    przed i po. Komunikat mówi tylko to, co dezaktywacja zmienia: dla właściciela wybór w wyliczeniach, dla innych ról nic więcej."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        przed = podatki_ubezpieczenie.dezaktywuj_osobe(conn, ubezpieczony_id=ubezpieczony_id, dzis=date.today())
        dziennik.zapisz(
            conn,
            operacja="ubezpieczony_dezaktywowany",
            encja="ubezpieczony",
            encja_id=ubezpieczony_id,
            dane_przed={"aktywny": True},
            dane_po={"aktywny": False},
        )
    if przed.rola == "wlasciciel":
        return (
            f"Dezaktywowano osobę nr {ubezpieczony_id} jako właściciela. Zaliczka PIT, DRA, składki i wspólnik nie wybierają "
            "tej osoby; bez innego aktywnego właściciela te wyliczenia odmawiają. Okresy i rozliczenia zostają bez zmian."
        )
    return (
        f"Dezaktywowano osobę nr {ubezpieczony_id}. Zmienia tylko wskazanie „aktywny” w kartotece; "
        "wyliczeń płac i DRA nie zmienia."
    )


def popraw_osobe_ubezpieczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ubezpieczony_id: int,
    imie: str,
    nazwisko: str,
) -> str:
    """Poprawia imię i nazwisko osoby w kartotece (CLI `podatki osoba-popraw`, okno, strona). PESEL i okresy zostają,
    więc żadna składka ani DRA się nie zmienia. Dziennik ma dane sprzed i po. Zwraca komunikat dla użytkownika."""
    with operacja(conn, kontekst), transakcja(conn):
        przed = podatki_ubezpieczenie.popraw_osobe(
            conn, ubezpieczony_id=ubezpieczony_id, imie=imie, nazwisko=nazwisko
        )
        dziennik.zapisz(
            conn,
            operacja="ubezpieczony_poprawiony",
            encja="ubezpieczony",
            encja_id=ubezpieczony_id,
            dane_przed={"imie": przed.imie, "nazwisko": przed.nazwisko},
            dane_po={"imie": imie.strip(), "nazwisko": nazwisko.strip()},
        )
    return f"Poprawiono dane osoby nr {ubezpieczony_id}: {imie.strip()} {nazwisko.strip()}. PESEL i okresy zostają bez zmian."


def przywroc_osobe_ubezpieczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ubezpieczony_id: int,
) -> str:
    """`Przywróć osobę` (CLI `podatki osoba-przywroc`, okno, strona): wraca wskazanie „aktywny” osoby dezaktywowanej.
    Odmawia, gdy osoba jest aktywna albo gdy właściciel miałby obok siebie drugiego aktywnego właściciela
    (`podatki.ubezpieczenie.przywroc_osobę`). Dziennik ma stan przed i po. Zwraca komunikat dla użytkownika."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        przed = podatki_ubezpieczenie.przywroc_osobe(conn, ubezpieczony_id=ubezpieczony_id)
        dziennik.zapisz(
            conn,
            operacja="ubezpieczony_przywrocony",
            encja="ubezpieczony",
            encja_id=ubezpieczony_id,
            dane_przed={"aktywny": False},
            dane_po={"aktywny": True},
        )
    if przed.rola == "wlasciciel":
        return (
            f"Przywrócono osobę nr {ubezpieczony_id} jako właściciela: zaliczka PIT, DRA, składki i wspólnik znowu ją wybierają. "
            "Okresy i rozliczenia zostają bez zmian."
        )
    return (
        f"Przywrócono osobę nr {ubezpieczony_id}: wskazanie „aktywny” wróciło na tak. "
        "Okresy, umowy i rozliczenia zostają bez zmian."
    )


def zamknij_okres_ubezpieczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    obowiazuje_do_tekst: str,
    potwierdzam_korekte_dra: bool,
) -> str:
    """`Zamknij okres` (CLI `podatki okres-zamknij`, okno, strona): ustanie obowiązku od dnia po
    ostatnim dniu okresu, np. przed zawieszeniem albo po wykreśleniu z KRS. Okres, który trwa,
    dostaje datę końca, a okres z już ustawioną datą dostaje ją poprawioną; następny okres pilnuje baza.
    Dziennik ma stan przed i po oraz miesiące do korekty DRA. Zwraca komunikat dla użytkownika."""
    uslugi_kpir.wymagaj_kpir(cfg)
    obowiazuje_do = _parsuj_date_pola(
        obowiazuje_do_tekst, blad=NieprawidloweDaneError, nazwa_pola="Obowiązuje do"
    )
    with operacja(conn, kontekst), transakcja(conn):
        do_korekty = podatki_ubezpieczenie.miesiace_do_korekty_zamkniecia(
            conn, okres_id=okres_id, obowiazuje_do=obowiazuje_do
        )
        przed, po = podatki_ubezpieczenie.zamknij_okres(
            conn,
            okres_id=okres_id,
            obowiazuje_do=obowiazuje_do,
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )
        dziennik.zapisz(
            conn,
            operacja="okres_ubezpieczenia_zamkniety",
            encja="okres_ubezpieczenia",
            encja_id=okres_id,
            dane_przed={"obowiazuje_do": przed.obowiazuje_do.isoformat() if przed.obowiazuje_do else None},
            dane_po={
                "obowiazuje_od": przed.obowiazuje_od.isoformat(),
                "obowiazuje_do": po.obowiazuje_do.isoformat() if po.obowiazuje_do else None,
                "miesiace_do_korekty_dra": list(do_korekty),
            },
        )
    return _komunikat_korekty(
        f"Ustawiono koniec okresu ubezpieczenia nr {okres_id} na dzień {obowiazuje_do.isoformat()}.", do_korekty
    )


def popraw_podstawe_okresu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    podstawa_tekst: str,
    potwierdzam_korekte_dra: bool,
) -> str:
    """`Popraw podstawę okresu` (CLI `podatki okres-podstawa`, okno, strona). Pusta podstawa to brak
    deklaracji i odmowa trybu, tak jak przy zapisie okresu. Dla Małego ZUS Plus odmawia (podstawa na rok).
    Rozliczone miesiące okresu przelicza tylko z `potwierdzam_korekte_dra`; zwraca komunikat."""
    uslugi_kpir.wymagaj_kpir(cfg)
    podstawa = podstawa_tekst.strip() or None
    with operacja(conn, kontekst), transakcja(conn):
        do_korekty = podatki_ubezpieczenie.miesiace_do_korekty_poprawy(conn, okres_id=okres_id)
        przed, po = podatki_ubezpieczenie.popraw_podstawe_okresu(
            conn,
            okres_id=okres_id,
            podstawa_deklarowana=podstawa,
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )
        dziennik.zapisz(
            conn,
            operacja="okres_ubezpieczenia_podstawa",
            encja="okres_ubezpieczenia",
            encja_id=okres_id,
            dane_przed={"podstawa_deklarowana": przed.podstawa_deklarowana},
            dane_po={
                "podstawa_deklarowana": po.podstawa_deklarowana,
                "miesiace_do_korekty_dra": list(do_korekty),
            },
        )
    return _komunikat_korekty(f"Poprawiono podstawę okresu ubezpieczenia nr {okres_id}.", do_korekty)


def zapisz_podstawe_mzp(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ubezpieczony_id: int,
    rok: int,
    kwota_tekst: str,
    potwierdzam_korekte_dra: bool,
) -> str:
    """Podstawa Małego ZUS Plus na rok kalendarzowy (CLI `podatki mzp-zapisz`, okno, strona). Podstawa
    z wyliczenia `podatki mzp-podstawa` jest kwotą do zatwierdzenia, zapisuje ją właściciel tym
    poleceniem. Zapis trafia do dziennika ze stanem przed."""
    uslugi_kpir.wymagaj_kpir(cfg)
    kwota = parsuj_kwote(kwota_tekst)
    with operacja(conn, kontekst), transakcja(conn):
        do_korekty = podatki_ubezpieczenie.miesiace_do_korekty_mzp(
            conn, ubezpieczony_id=ubezpieczony_id, rok=rok, kwota=kwota
        )
        id_wpisu, poprzednia = podatki_ubezpieczenie.zapisz_podstawe_mzp(
            conn,
            ubezpieczony_id=ubezpieczony_id,
            rok=rok,
            kwota=kwota,
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )
        dziennik.zapisz(
            conn,
            operacja="podstawa_mzp_zapisana",
            encja="podstawa_mzp_roku",
            encja_id=id_wpisu,
            dane_przed=None if poprzednia is None else {"kwota": f"{poprzednia:.2f}"},
            dane_po={
                "ubezpieczony_id": ubezpieczony_id,
                "rok": rok,
                "kwota": f"{kwota:.2f}",
                "miesiace_do_korekty_dra": list(do_korekty),
            },
        )
    return _komunikat_korekty(
        f"Zapisano podstawę Małego ZUS Plus na {rok} rok: {kwota:.2f} zł (wpis nr {id_wpisu}).", do_korekty
    )


def zapisz_podstawe_etatu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ubezpieczony_id: int,
    miesiac_od: str,
    miesiac_do: str | None,
    kwota_tekst: str,
    potwierdzam_korekte_dra: bool = False,
) -> str:
    """Podstawa emerytalna i rentowa z etatu za miesiące `miesiac_od`–`miesiac_do`
    (CLI `podatki podstawa-etatu`, okno profilu, strona). Zmiana od miesiąca
    zamyka otwarte okno osoby miesiąc wcześniej; dziennik ma stan przed i po.
    Rozliczone miesiące, które zmiana przelicza, idą tylko z `potwierdzam_korekte_dra`.
    Kartoteka jest o osobie, nie o formie prawnej: zleceniobiorca spółki w zbiegu z etatem
    ma tę samą podstawę co zleceniobiorca JDG, więc bramy KPiR tu nie ma. Zwraca komunikat
    z miesiącami do korekty DRA."""
    kwota = parsuj_kwote(kwota_tekst)
    with operacja(conn, kontekst), transakcja(conn):
        zapis = podatki_ubezpieczenie.zapisz_podstawe_etatu(
            conn,
            ubezpieczony_id=ubezpieczony_id,
            miesiac_od=miesiac_od,
            miesiac_do=miesiac_do,
            kwota=kwota,
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )
        dziennik.zapisz(
            conn,
            operacja="podstawa_etatu_zapisana",
            encja="podstawa_etatu",
            encja_id=zapis.id,
            dane_przed={
                "ubezpieczony_id": ubezpieczony_id,
                "okna": [_okno_do_dziennika(p) for p in zapis.przed],
            },
            dane_po={
                "ubezpieczony_id": ubezpieczony_id,
                "miesiac_od": miesiac_od,
                "miesiac_do": miesiac_do,
                "kwota": f"{kwota:.2f}",
                "okna": [_okno_do_dziennika(p) for p in zapis.po],
                "miesiace_do_korekty_dra": list(zapis.do_korekty),
            },
        )
        # Komunikat podaje zapisany zakres, a nie tylko numer: użytkownik widzi, czy okno trwa.
        okno = next(_widok_podstawy_etatu(p) for p in zapis.po if p.id == zapis.id)
        koniec = okno.miesiac_do or "bez końca"
        return _komunikat_korekty(
            f"Zapisano podstawę z etatu od {okno.miesiac_od} do {koniec} (okno nr {zapis.id}).",
            zapis.do_korekty,
        )


def popraw_podstawe_etatu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okno_id: int,
    miesiac_od: str,
    miesiac_do: str | None,
    kwota_tekst: str,
    potwierdzam_korekte_dra: bool,
) -> str:
    """Poprawia okno podstawy z etatu: miesiące od–do i kwotę (CLI `podatki podstawa-etatu-popraw`, okno, strona).
    Rozliczone miesiące, które przelicza stary albo nowy zakres, idą tylko z `potwierdzam_korekte_dra`. Gdy nic się
    nie zmienia, nie zapisuje nic i nie żąda potwierdzenia. Dziennik ma stan przed i po oraz miesiące do korekty DRA."""
    kwota = parsuj_kwote(kwota_tekst)
    with operacja(conn, kontekst), transakcja(conn):
        zapis = podatki_ubezpieczenie.popraw_podstawe_etatu(
            conn,
            okno_id=okno_id,
            miesiac_od=miesiac_od,
            miesiac_do=miesiac_do,
            kwota=kwota,
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )
        if zapis.przed == zapis.po:
            return f"Bez zmiany: podstawa z etatu nr {okno_id} ma już te wartości."
        przed = next(p for p in zapis.przed if p.id == okno_id)
        po = next(p for p in zapis.po if p.id == okno_id)
        tekst = (
            f"Poprawiono podstawę z etatu nr {okno_id}: od {po.miesiac_od} do {po.miesiac_do or 'nadal'}, "
            f"{formatuj_kwote(po.kwota)} zł."
        )
        if po.miesiac_od != przed.miesiac_od:
            zamkniete = next(
                (
                    w
                    for w in zapis.po
                    if w.id != okno_id and w.miesiac_do == podatki_ubezpieczenie.miesiac_poprzedni(przed.miesiac_od)
                ),
                None,
            )
            if zamkniete is not None:
                tekst += (
                    f" Okno od {zamkniete.miesiac_od} nadal kończy się na {zamkniete.miesiac_do}: "
                    "zmiana początku go nie otwiera."
                )
        dziennik.zapisz(
            conn,
            operacja="podstawa_etatu_poprawiona",
            encja="podstawa_etatu",
            encja_id=okno_id,
            dane_przed={"ubezpieczony_id": przed.ubezpieczony_id, **_okno_do_dziennika(przed)},
            dane_po={
                "ubezpieczony_id": po.ubezpieczony_id,
                **_okno_do_dziennika(po),
                "miesiace_do_korekty_dra": list(zapis.do_korekty),
            },
        )
    return _komunikat_korekty(tekst, zapis.do_korekty)


def usun_podstawe_etatu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okno_id: int,
    potwierdzam_korekte_dra: bool,
) -> str:
    """Usuwa okno podstawy z etatu wpisane przez pomyłkę (CLI `podatki podstawa-etatu-usun`, okno, strona).
    Rozliczone miesiące, które okno obejmuje, zmienia tylko z `potwierdzam_korekte_dra`. Komunikat mówi, które
    poprzednie okno przez to zostaje zamknięte i od którego miesiąca nie ma podstawy z etatu. Dziennik ma stan sprzed."""
    with operacja(conn, kontekst), transakcja(conn):
        przed = podatki_ubezpieczenie.usun_podstawe_etatu(
            conn, okno_id=okno_id, potwierdzam_korekte_dra=potwierdzam_korekte_dra
        )
        do_korekty = podatki_ubezpieczenie.miesiace_do_korekty_okna_etatu(
            conn, okno_id=okno_id, okno=przed
        )
        okna_po = podatki_ubezpieczenie.lista_podstaw_etatu(conn, przed.ubezpieczony_id)
        tekst = (
            f"Usunięto podstawę z etatu nr {okno_id} (od {przed.miesiac_od} do {przed.miesiac_do or 'nadal'})."
        )
        zamkniete = next(
            (
                w
                for w in okna_po
                if w.miesiac_do == podatki_ubezpieczenie.miesiac_poprzedni(przed.miesiac_od)
            ),
            None,
        )
        if zamkniete is not None:
            tekst += f" Okno od {zamkniete.miesiac_od} zostaje zamknięte na {zamkniete.miesiac_do}."
        pokryty = any(
            w.miesiac_od <= przed.miesiac_od and (w.miesiac_do is None or w.miesiac_do >= przed.miesiac_od)
            for w in okna_po
        )
        if not pokryty:
            nastepne = min((w.miesiac_od for w in okna_po if w.miesiac_od > przed.miesiac_od), default=None)
            if nastepne is None:
                tekst += f" Od {przed.miesiac_od} nie ma podstawy z etatu."
            else:
                tekst += (
                    f" Od {przed.miesiac_od} do {podatki_ubezpieczenie.miesiac_poprzedni(nastepne)} "
                    "nie ma podstawy z etatu."
                )
        dziennik.zapisz(
            conn,
            operacja="podstawa_etatu_usunieta",
            encja="podstawa_etatu",
            encja_id=okno_id,
            dane_przed={"ubezpieczony_id": przed.ubezpieczony_id, **_okno_do_dziennika(przed)},
            dane_po={"miesiace_do_korekty_dra": list(do_korekty)},
        )
    return _komunikat_korekty(tekst, do_korekty)


def zamknij_podstawe_etatu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    ubezpieczony_id: int,
    miesiac_do: str,
    potwierdzam_korekte_dra: bool,
) -> str:
    """`Zamknij podstawę z etatu` (CLI `podatki podstawa-etatu-zamknij`, okno, strona): otwarte okno dostaje ostatni
    miesiąc włącznie, bo program nie zgaduje końca. Rozliczone miesiące po tym końcu zmienia tylko z
    `potwierdzam_korekte_dra`. Dziennik ma stan przed i po oraz miesiące do korekty DRA. Zwraca komunikat dla użytkownika."""
    with operacja(conn, kontekst), transakcja(conn):
        do_korekty = podatki_ubezpieczenie.miesiace_do_korekty_zamkniecia_etatu(
            conn, ubezpieczony_id=ubezpieczony_id, miesiac_do=miesiac_do
        )
        okno, do = podatki_ubezpieczenie.zamknij_podstawe_etatu(
            conn,
            ubezpieczony_id=ubezpieczony_id,
            miesiac_do=miesiac_do,
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )
        dziennik.zapisz(
            conn,
            operacja="podstawa_etatu_zamknieta",
            encja="podstawa_etatu",
            encja_id=okno.id,
            dane_przed={"ubezpieczony_id": ubezpieczony_id, "miesiac_od": okno.miesiac_od, "miesiac_do": None},
            dane_po={
                "ubezpieczony_id": ubezpieczony_id,
                "miesiac_od": okno.miesiac_od,
                "miesiac_do": do,
                "miesiace_do_korekty_dra": list(do_korekty),
            },
        )
    return _komunikat_korekty(
        f"Zamknięto podstawę z etatu od {okno.miesiac_od} na miesiącu {do} (okno nr {okno.id}).", do_korekty
    )


def lista_podstaw_etatu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, ubezpieczony_id: int
) -> tuple[PodstawaEtatu, ...]:
    """Okna podstawy z etatu osoby, od najnowszego (CLI `podatki podstawa-etatu --lista`)."""
    return tuple(
        _widok_podstawy_etatu(p)
        for p in podatki_ubezpieczenie.lista_podstaw_etatu(conn, ubezpieczony_id)
    )


def wylicz_podstawe_mzp(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    forma_opodatkowania: str | None = None,
    dochod_roczny: Decimal | None = None,
    przychod_roczny: Decimal | None = None,
    dni: int | None = None,
    skladki_w_kup: Decimal | None = None,
) -> skladki_spoleczne.PodstawyMZP:
    """Wyliczenie podstawy Małego ZUS Plus na rok `rok` (wzór art. 18c
    ust. 3–4 u.s.u.s.) z danych ZA rok `rok - 1`.

    Każde wejście pochodzi od użytkownika albo z danych programu, nigdy
    z domysłu: forma opodatkowania — profil obowiązujący 31 grudnia
    poprzedniego roku, jeśli nie podano; roczny przychód — z zamkniętego
    roku KPiR (`kpir zamknij-rok`, kolumna 11 księgi), a przy ryczałcie i
    karcie podatkowej program nie prowadzi księgi, więc TYLKO od
    użytkownika; roczny dochód — z zapisu zamknięcia roku (kwota
    zapieczętowana sumą kontrolną), tylko skala/liniowy; liczba dni —
    z kartoteki okresów ubezpieczenia. Składki zaliczone w KUP (ust. 4a) dodaje się do dochodu,
    a program nie zna ich kwoty z KPiR (składki właściciela idą pod odliczenie od dochodu, art. 26 ust. 1
    pkt 2 lit. a ustawy o PIT), więc przy skali i liniowym kwota jest wymagana, także 0 zł; bez niej odmowa.
    Rok KPiR nie zamknięty i brak
    kwoty od użytkownika to odmowa (`podatki.zakres_skladek_nieobslugiwany`),
    nie szacowanie. Wynik jest kwotą DO ZATWIERDZENIA: zapisu dokonuje
    właściciel (`podatki okres-ubezpieczenia --podstawa-deklarowana`),
    ta funkcja niczego nie zapisuje."""
    rok_poprzedni = rok - 1
    uslugi_kpir.wymagaj_kpir(cfg)
    if forma_opodatkowania is None:
        forma_opodatkowania = podatki_profil.obowiazujacy(
            conn, date(rok_poprzedni, 12, 31)
        ).forma_opodatkowania
    if forma_opodatkowania not in ("ryczalt", "karta") and skladki_w_kup is None:
        raise PodatkiError(
            "Przy skali i podatku liniowym podaj składki zaliczone w KUP za rok poprzedni, także 0 zł "
            "(`--skladki-w-kup`): art. 18c ust. 4a dodaje je do dochodu, a program nie wie, ile ich "
            "zaliczono w KUP, więc nie zgaduje.",
            kod="podatki.skladki_w_kup_brak",
        )
    if forma_opodatkowania in ("ryczalt", "karta"):
        if przychod_roczny is None:
            raise PodatkiError(
                f"Przy formie {forma_opodatkowania!r} program nie prowadzi "
                "księgi, więc nie zna rocznego przychodu — podaj go "
                "(ust. 1 i 12 art. 18c u.s.u.s.); bez tej kwoty wyliczenie "
                "nie ruszy.", kod="podatki.zakres_skladek_nieobslugiwany"
            )
    else:
        if przychod_roczny is None:
            if not kpir_zamkniecie_roku.czy_rok_zamkniety(conn, rok_poprzedni):
                raise PodatkiError(
                    f"Rok {rok_poprzedni} nie jest zamknięty (`kpir "
                    "zamknij-rok`), więc program nie zna rocznego przychodu "
                    "do limitu art. 18c ust. 1 — zamknij rok albo podaj "
                    "przychód i dochód wprost.", kod="podatki.zakres_skladek_nieobslugiwany"
                )
            przychod_roczny = kpir_zamkniecie_roku.suma_przychodu_rok(
                conn, rok_poprzedni
            )
        if dochod_roczny is None:
            if not kpir_zamkniecie_roku.czy_rok_zamkniety(conn, rok_poprzedni):
                raise PodatkiError(
                    f"Rok {rok_poprzedni} nie jest zamknięty (`kpir "
                    "zamknij-rok`), więc program nie zna rocznego dochodu "
                    "do wzoru art. 18c ust. 3–4 — zamknij rok albo podaj "
                    "przychód i dochód wprost.", kod="podatki.zakres_skladek_nieobslugiwany"
                )
            conn.row_factory = sqlite3.Row
            wiersz = conn.execute(
                "SELECT dochod_roczny FROM zamkniecie_roku WHERE rok = ?",
                (rok_poprzedni,),
            ).fetchone()
            dochod_roczny = Decimal(wiersz["dochod_roczny"])
    if dni is None:
        dni = skladki_spoleczne.dni_dzialalnosci_w_roku(conn, rok_poprzedni)
        if dni <= 0:
            raise PodatkiError(
                f"Kartoteka ubezpieczeń nie obejmuje żadnego dnia roku "
                f"{rok_poprzedni} — bez liczby dni wzór art. 18c ust. 4 "
                "nie ma mianownika. Uzupełnij okresy albo podaj liczbę dni.", kod="podatki.zakres_skladek_nieobslugiwany"
            )
    return skladki_spoleczne.wylicz_podstawe_mzp(
        rok=rok_poprzedni,
        forma_opodatkowania=forma_opodatkowania,
        dochod_roczny=dochod_roczny,
        przychod_roczny=przychod_roczny,
        dni=dni,
        skladki_w_kup=Decimal("0") if skladki_w_kup is None else skladki_w_kup,
        na_dzien=date(rok, 1, 1),
    )


def _wartosc_z_dziennika(wpis: sqlite3.Row, klucz: str) -> object:
    """Pole z `dane_po`, a gdy go tam nie ma, z `dane_przed` (usunięcie niesie stan przed)."""
    for napis in (wpis["dane_po"], wpis["dane_przed"]):
        if napis is None:
            continue
        dane: dict[str, object] = json.loads(napis)
        if klucz in dane:
            return dane[klucz]
    return None


def pobierz_historie_ubezpieczenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, ubezpieczony_id: int
) -> tuple[WpisHistorii, ...]:
    """`Pokaż pełną historię` (profile ubezpieczeniowe) — historia jednej osoby: jej dodanie i dane oraz
    zapisy jej okresów, ulg, podstaw z etatu, podstaw Małego ZUS Plus i składek ręcznych, w porządku czasowym.

    Okres i składka ręczna mają własne `encja_id`, więc idą po identyfikatorach z kartoteki tej osoby.
    Ulga i podstawy niosą numer okresu albo osoby w `dane_po`/`dane_przed`, więc wiąże je dopiero to pole.
    Ulga usunięta nie ma już wiersza, ale jej zapis dalej wskazuje okres, więc zostaje w historii."""
    uslugi_kpir.wymagaj_kpir(cfg)
    wiersze: list[sqlite3.Row] = list(dziennik.wpisy_encji(conn, encja="ubezpieczony", encja_id=ubezpieczony_id))
    okresy = {o.id for o in podatki_ubezpieczenie.okresy_osoby(conn, ubezpieczony_id)}
    # Okres usunięty nie ma już wiersza, ale jego wpisy w dzienniku (dodanie, zamknięcie, usunięcie) zostają.
    # Wiąże je z osobą pole `ubezpieczony_id` w `dane_przed` albo `dane_po`.
    for w in dziennik.wpisy(conn, "okres_ubezpieczenia"):
        if ubezpieczony_id in (_wartosc_z_dziennika(w, "ubezpieczony_id"),):
            okresy.add(w["encja_id"])
    reczne = [
        w["id"]
        for w in conn.execute(
            "SELECT id FROM skladka_reczna_miesiaca WHERE ubezpieczony_id = ?", (ubezpieczony_id,)
        )
    ]
    for encja, ids in (("okres_ubezpieczenia", okresy), ("skladka_reczna_miesiaca", reczne)):
        for id_wpisu in ids:
            wiersze += dziennik.wpisy_encji(conn, encja=encja, encja_id=id_wpisu)
    wiersze += [
        w
        for w in dziennik.wpisy(conn, "ulga_skladkowa")
        if _wartosc_z_dziennika(w, "okres_ubezpieczenia_id") in okresy
    ]
    for encja in ("podstawa_etatu", "podstawa_mzp_roku"):
        wiersze += [
            w for w in dziennik.wpisy(conn, encja) if _wartosc_z_dziennika(w, "ubezpieczony_id") == ubezpieczony_id
        ]
    wiersze.sort(key=lambda w: (w["ts"], w["id"]))
    return tuple(
        WpisHistorii(
            id=w["id"],
            ts=w["ts"],
            operacja=w["operacja"],
            dane_przed=w["dane_przed"],
            dane_po=w["dane_po"],
        )
        for w in wiersze
    )


# ---: Podatki i deklaracje > Rozliczenie roczne ----
#
# Ten ekran nie
# pokazuje ANI JEDNEJ kwoty rozliczenia — jest listą kontrolną GOTOWOŚCI
# („czy wolno przygotować rozliczenie roczne i czego jeszcze brakuje”),
# a nie wynikiem. Kwoty PIT-36L rocznego liczy i pokazuje zbudowany
# `EkranPodatki` (trzynaście rubryk grupy „PIT-36L roczny”); kwoty
# rocznej składki zdrowotnej — `rozliczenie_roczne_skladki` niżej, na
# osobne żądanie.
#
# ## Reguła nadrzędna tej sekcji: nigdy „Gotowe” bez sprawdzenia
#
# Stan 5 ekranu: częściowa lista jest tu NIEDOPUSZCZALNA — pozycja
# pokazana jako ✓Gotowe, gdy jej sprawdzenie padło, jest gorsza niż brak
# listy. Dlatego `dane_rozliczenia_rocznego` łapie WYŁĄCZNIE wyjątki
# domenowe, które NAZYWAJĄ powód (`podatki.rozliczenie_niemozliwe`,
# `kpir.rok_niekompletny`, `podatki.brak_stawek_dla_roku`, `podatki.brak_reguly`,
# `podatki.rok_o_formie_niejednolitej`, `podatki.forma_opodatkowania_nieobslugiwana`)
# i zamienia je na `powod` pozycji. Każdy INNY wyjątek — czyli każdy,
# którego domena nie przewidziała — leci w GÓRĘ nietknięty, a ekran
# pokazuje stan 5 („stan nieznany”) zamiast listy z jedną dziurą
# zamalowaną na zielono.


def _data_rozpoczecia_dzialalnosci(cfg: Konfiguracja) -> date:
    """`cfg.data_rozpoczecia` z czytelną odmową zamiast `KeyError`.

    Stan 9 ekranu („brak reguły albo konfiguracji”) obejmuje dwa
    braki i traktuje je inaczej: brak modułu stawek dla roku odmawia
    POJEDYNCZYM pozycjom listy, a brak `data_rozpoczecia` odmawia CAŁEMU
    ekranowi — bo bez niej nie da się ustalić ani miesiąca startowego
    roku składkowego (`skladka_roczna.wylicz`), ani tego, czy
    działalność w ogóle istniała w wybranym roku (stan 4). `Konfiguracja
    .data_rozpoczecia` podnosi surowy `KeyError` z nazwą klucza TOML —
    tekst nadający się do loga, nie do okna."""
    try:
        return cfg.data_rozpoczecia
    except KeyError as blad:
        raise KonfiguracjaError(
            "config.toml [dzialalnosc] data_rozpoczecia nie jest ustawiona. "
            "Bez niej program nie wie, od kiedy działalność istnieje — nie ma "
            "jak ustalić miesiąca startowego roku składkowego ani rozstrzygnąć, "
            "czy za wybrany rok w ogóle jest co rozliczać. Uzupełnij ją przed "
            "otwarciem rozliczenia rocznego.", kod="konfiguracja.dzialalnosc_data_rozpoczecia"
        ) from blad


def rozliczenie_roczne_skladki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok_skladkowy: int,
    dzis: date,
    wlicz_zbycie_majatku: bool = False,
) -> skladka_roczna.RozliczenieRoczneSkladki:
    """Rozliczenie roczne składki zdrowotnej za rok składkowy
    `rok_skladkowy` (2026 znaczy 01.02.2026 – 31.01.2027) — pośrednik
    warstwy usług nad `podatki.skladka_roczna.wylicz`.

    Odczyt: nic nie mutuje, nie zostawia wpisu w dzienniku i dlatego —
    tak samo jak `zrodla_reguly` i `pobierz_dane_pit36_roczny` wyżej —
    nie przyjmuje `Kontekst`.

    Jedyne, co ta funkcja DODAJE, to `data_rozpoczecia` z
    `cfg.data_rozpoczecia` — ten sam dzień, którym liczą start
    `dane_zaliczki`, `dane_skladki_zdrowotnej` i
    `zapisz_wydruk_skladki` w tym pliku, więc zaliczka, podgląd miesięczny
    i rozliczenie roczne startują z tego samego dnia. Drugi sposób liczenia
    startu byłby dokładnie tą klasą rozjazdu, przed którą broni docstring
    modułu („jedna ścieżka liczenia dla obu powłok”).

    Dlaczego pośrednik, skoro `gui.polecenia.pobierz_dane_pit36l_roczny`
    woła swoją funkcję domenową wprost: `pit36l_roczny.wylicz` bierze
    `(conn, rok)` i nic więcej, a
    `skladka_roczna.wylicz` wymaga `data_rozpoczecia` i `dzis`, których
    adapter GUI nie ma skąd wziąć bez sięgnięcia do `cfg`. Bez tego
    pośrednika reguła „miesiąc startowy = `cfg.data_rozpoczecia`”
    wylądowałaby w `gui/**`, gdzie reguł być nie wolno.

    Wyjątki idą w górę BEZ zmiany typu — `skladka_roczna
    .rozliczenie_niemozliwe` (rok składkowy jeszcze trwa albo rok
    dochodu nie jest domknięty), `deklaracja
    .forma_opodatkowania_nieobslugiwana` (rok obejmuje formę inną niż
    liniowa) i `podatki.brak_stawek_dla_roku`. Każdy z nich NAZYWA
    powód, więc wołający ma co pokazać człowiekowi; zamiana ich tutaj na
    wspólny typ zabrałaby tę informację i niczego nie dała."""
    uslugi_kpir.wymagaj_kpir(cfg)
    return skladka_roczna.wylicz(
        conn,
        rok_skladkowy=rok_skladkowy,
        data_rozpoczecia=_data_rozpoczecia_dzialalnosci(cfg),
        dzis=dzis,
        wlicz_zbycie_majatku=wlicz_zbycie_majatku,
        data_zakonczenia=cfg.data_zakonczenia,
    )


#: Cztery statusy pozycji listy kontrolnej.
#: Napisy, nie `Enum`: przechodzą przez granicę do `gui/**` i lądują
#: wprost w komórce tabeli — `Enum` kazałby widgetowi tłumaczyć wartość
#: na tekst, czyli przenosiłby kawałek reguły na drugą stronę granicy.
STATUS_GOTOWE = "Gotowe"
STATUS_WYMAGA_UZUPELNIENIA = "Wymaga uzupełnienia"
STATUS_DO_WERYFIKACJI = "Do weryfikacji"
STATUS_NIEDOSTEPNE_PRZED_KONCEM_ROKU = "Niedostępne przed końcem roku"

POZYCJA_PIT36L = "PIT-36L"
POZYCJA_PIT36 = "PIT-36"
POZYCJA_PIT28 = "PIT-28"
POZYCJA_SKLADKA_ROCZNA = "Roczna składka zdrowotna"
POZYCJA_REMANENT_KONCOWY = "Remanent końcowy"
POZYCJA_SRODKI_TRWALE = "Środki trwałe"
POZYCJA_ZAPLACONE_ZALICZKI = "Zapłacone zaliczki"
POZYCJA_KOMPLETNOSC_DOKUMENTOW = "Kompletność dokumentów"

#: Sześć pozycji listy kontrolnej roku, w kolejności z ekranu. Publiczna
#: (nie `_`) i eksportowana CELOWO: ekran musi umieć narysować stan 1
#: („ładowanie”) i stan 5 („błąd odczytu”) — w obu nie ma jeszcze ani
#: jednej odpowiedzi z bazy, a lista sześciu wierszy ma być widoczna z
#: nazwami i ze statusem „sprawdzam…”/„—”. Bez tej stałej ekran musiałby
#: mieć własną, drugą kopię tych nazw i przy dopisaniu siódmej pozycji
#: rozjechałby się cicho.
NAZWY_POZYCJI_LISTY_KONTROLNEJ: tuple[str, ...] = (
    POZYCJA_PIT36L,
    POZYCJA_SKLADKA_ROCZNA,
    POZYCJA_REMANENT_KONCOWY,
    POZYCJA_SRODKI_TRWALE,
    POZYCJA_ZAPLACONE_ZALICZKI,
    POZYCJA_KOMPLETNOSC_DOKUMENTOW,
)

#: Jednozdaniowy opis pozycji — STAŁY, niezależny od stanu. Rozdział
#: `opis`/`powod` jest tu rozstrzygnięciem: w tym miejscu bywa
#: raz opis rzeczy („Ewidencja środków trwałych…”), a raz powód odmowy
#: („Nie dodano remanentu końcowego na 31.12.2026.”). Model widoku ma
#: OBA pola, więc opis zostaje opisem (czym ta pozycja jest), a zdanie
#: zmienne idzie do `powod` — inaczej ekran nie miałby jak pokazać
#: jednego bez drugiego.
OPISY_POZYCJI: dict[str, str] = {
    POZYCJA_PIT36L: (
        "Zeznanie roczne na podstawie podatkowej księgi przychodów i rozchodów."
    ),
    POZYCJA_PIT36: (
        "Zeznanie roczne na podstawie podatkowej księgi przychodów i rozchodów, rok w całości na skali."
    ),
    POZYCJA_PIT28: (
        "Zeznanie roczne ryczałtowca z ewidencji przychodów, rok w całości na ryczale."
    ),
    POZYCJA_SKLADKA_ROCZNA: (
        "Podsumowanie i rozliczenie składki zdrowotnej za cały rok."
    ),
    POZYCJA_REMANENT_KONCOWY: (
        "Spis z natury na 31.12 — koryguje dochód roczny (art. 24 ust. 2 "
        "ustawy o PIT)."
    ),
    POZYCJA_SRODKI_TRWALE: (
        "Ewidencja środków trwałych i wartości niematerialnych i prawnych."
    ),
    POZYCJA_ZAPLACONE_ZALICZKI: (
        "Podsumowanie zaliczek na podatek dochodowy zapłaconych za rok."
    ),
    POZYCJA_KOMPLETNOSC_DOKUMENTOW: (
        "Czy wszystkie dokumenty roku są w księdze, a miesiące zamknięte."
    ),
}


@dataclass(frozen=True)
class PozycjaListyKontrolnej:
    """Jeden wiersz karty „Lista kontrolna rozliczenia rocznego”.

    `powod` jest pusty WYŁĄCZNIE przy `STATUS_GOTOWE` — i to jest
    niezmiennik, nie konwencja: status inny niż „Gotowe” bez powodu
    czytałby się jak „program czegoś nie chce, ale nie powie czego”,
    czyli dokładnie ta klasa komunikatu, której program nie pokazuje."""

    nazwa: str
    opis: str
    status: str
    powod: str


@dataclass(frozen=True)
class BrakujacyElement:
    """Jedna pozycja karty „⚠ Brakujące elementy”.

    `etykieta_akcji` jest NAPISEM, nie identyfikatorem ekranu ani
    `Callable` — warstwa usług nazywa czynność, a rozstrzygnięcie „czy
    ta czynność ma tu przycisk, link, czy samo zdanie” należy do ekranu.
    Zaszycie tu identyfikatora ekranu przeniosłoby mapę nawigacji do
    warstwy, która o nawigacji nic nie wie."""

    tytul: str
    opis: str
    etykieta_akcji: str


@dataclass(frozen=True)
class Zalacznik:
    """Jeden wiersz panelu „Załączniki roczne” — wszystko napisami,
    gotowe do wstawienia w komórkę tabeli (`gui/**` nie wolno importować
    `decimal`, a i tak nie miałoby czego z tym zrobić).

    `rozmiar` jest czytany Z DYSKU (`Path.stat`), nie z kolumny
    `dokument.rozmiar_bajtow`, i to jest rozstrzygnięcie: kolumna mówi,
    ile plik ważył W CHWILI REJESTRACJI, a panel odpowiada na pytanie
    „czy ten załącznik nadal jest tam, gdzie rejestr wskazuje”. Pusty
    napis znaczy „pliku nie ma pod `sciezka`” — informacja, której
    kolumna z bazy nigdy nie poda, bo w bazie plik jest zawsze."""

    dokument_id: int
    nazwa: str
    data: str
    format: str
    rozmiar: str
    sciezka: str


@dataclass(frozen=True)
class DaneRozliczeniaRocznego:
    """Komplet ekranu `Rozliczenie roczne` —
    jedno wywołanie, jedna odpowiedź, żadnego liczenia po stronie okna.

    `pusty` i `poza_zakresem` są ROZŁĄCZNE i osobne, bo to dwa różne
    zdania: `pusty` znaczy „rok istnieje, ale księga za niego jest
    pusta” (stan 3 — „nie ma z czego powstać”), `poza_zakresem` znaczy
    „działalność wtedy nie istniała” (stan 4 — „nie ma za ten rok
    rozliczenia”). Jedno pole `brak_danych` kazałoby ekranowi zgadywać,
    które z tych dwóch zdań napisać."""

    rok: int
    #: Sformatowane napisy z „zł”, albo pusty napis, gdy wielkości nie
    #: da się podać (dochód roczny bez obu remanentów) — ekran rysuje
    #: wtedy „—”, czyli „nie wiadomo”, nigdy „0,00 zł”, czyli „zero”.
    przychody: str
    koszty: str
    dochod: str
    pozycje: tuple[PozycjaListyKontrolnej, ...]
    #: Pusty napis znaczy „wolno przygotować rozliczenie roczne”. Napis
    #: niepusty jest ZDANIEM Z POWODEM, gotowym do pokazania przy
    #: wyłączonym przycisku (stan 7 ekranu: wyłączony z podanym powodem,
    #: nigdy ukryty).
    brama: str
    brakujace: tuple[BrakujacyElement, ...]
    zalaczniki: tuple[Zalacznik, ...]
    rok_zamkniety: bool
    #: Pieczęć `zamkniecie_roku.suma_kontrolna` — niepusta wyłącznie gdy
    #: `rok_zamkniety`.
    suma_kontrolna: str
    pusty: bool
    poza_zakresem: bool


def _suma_kontrolna_roku(conn: sqlite3.Connection, rok: int) -> str:
    """Pieczęć zamknięcia roku albo pusty napis, gdy rok niezamknięty.

    Bezpośredni odczyt kolumny `zamkniecie_roku.suma_kontrolna` tym
    samym wzorcem, co `uslugi.kpir.dane_zamkniec` (ekran 13) — żadna
    funkcja w `kpir/**` tej kolumny nie odsłania, a policzenie jej NA
    ŻYWO przez `zamkniecie_roku.hash_tresci_roku` dałoby skrót
    DZISIEJSZEJ treści księgi, nie ten utrwalony w chwili pieczęci.
    Gdyby ktoś zmienił treść po zamknięciu, wersja „na żywo” pokazałaby
    zgodność, której nie ma."""
    wiersz = conn.execute(
        "SELECT suma_kontrolna FROM zamkniecie_roku WHERE rok = ?", (rok,)
    ).fetchone()
    return "" if wiersz is None else str(wiersz[0])


def _rozmiar_pliku(sciezka: Path) -> str:
    """„124 KB” / „1,4 MB” / „512 B”, albo pusty napis, gdy pliku nie ma
    pod tą ścieżką (rejestr wskazuje na dysk — `uslugi.dokumenty
    .zarejestruj_plik` niczego nie kopiuje)."""
    try:
        bajty = sciezka.stat().st_size
    except OSError:
        return ""
    if bajty >= 1024 * 1024:
        return f"{bajty / (1024 * 1024):.1f} MB".replace(".", ",")
    if bajty >= 1024:
        return f"{round(bajty / 1024)} KB"
    return f"{bajty} B"


def _zalacznik_widok(dokument: Dokument) -> Zalacznik:
    sciezka = Path(dokument.sciezka)
    return Zalacznik(
        dokument_id=dokument.id,
        # Numer dokumentu, gdy rejestr go zna; inaczej nazwa pliku z
        # dysku. Nigdy „” — identyfikator wiersza nie jest nazwą
        # niczego, co właściciel widział na oczy.
        nazwa=dokument.numer_dokumentu or sciezka.name,
        data=dokument.data_dokumentu or "",
        format=sciezka.suffix.lstrip(".").upper(),
        rozmiar=_rozmiar_pliku(sciezka),
        sciezka=str(sciezka),
    )


def _powod_braku_stawek(rok: int) -> str:
    """Komunikat stanu 9 ekranu (brak stawek dla roku)."""
    return f"Brak zakodowanych stawek podatkowych dla roku {rok}."


def _pozycja_pit36l(
    conn: sqlite3.Connection,
    rok: int,
    *,
    stawki_dostepne: bool,
    od_dzialalnosci: date,
    data_zakonczenia: date | None = None,
) -> PozycjaListyKontrolnej:
    """`podatki.pit36_roczny.wylicz` albo `podatki.pit36l_roczny.wylicz`, wybrane po formie roku — wołane dla WYNIKU
    logicznego („czy da się policzyć”), nie dla kwot: te pokazuje
    zakładka `PIT-36L`, a ten ekran jest listą gotowości.

    Brak modułu stawek jest sprawdzany PRZED wywołaniem, nie łapany po
    fakcie (stan 9: „Nigdy status ✓Gotowe przy braku reguły”) — tak samo
    jak `dane_zaliczki` rozstrzyga stawki przed jakimkolwiek liczeniem."""
    try:
        formy = pit36_roczny.formy_wystepujace_w_roku(conn, rok, od_dzialalnosci=od_dzialalnosci)
    except (KpirError, PodatkiError) as blad:
        return PozycjaListyKontrolnej(
            nazwa=POZYCJA_PIT36L,
            opis=OPISY_POZYCJI[POZYCJA_PIT36L],
            status=STATUS_WYMAGA_UZUPELNIENIA,
            powod=str(blad),
        )
    # Rok w całości na skali rozlicza PIT-36, a w całości na ryczałcie PIT-28 (jego silnik czyta
    # ewidencję ryczałtu). Pozostałe formy, także mieszane, idą do PIT-36L, którego silnik odmawia
    # z powodem, gdy forma nie jest liniowa: rok mieszany to odmowa, a nie zgadywanie.
    skala = formy == {"skala"}
    ryczalt = formy == {"ryczalt"}
    nazwa = POZYCJA_PIT36 if skala else POZYCJA_PIT28 if ryczalt else POZYCJA_PIT36L
    opis = OPISY_POZYCJI[nazwa]
    if not stawki_dostepne:
        return PozycjaListyKontrolnej(
            nazwa=nazwa,
            opis=opis,
            status=STATUS_WYMAGA_UZUPELNIENIA,
            powod=_powod_braku_stawek(rok),
        )
    try:
        if skala:
            pit36_roczny.wylicz(
                conn, rok, od_dzialalnosci=od_dzialalnosci, data_zakonczenia=data_zakonczenia
            )
        elif ryczalt:
            uslugi_ryczalt.pit28_roczny(conn, rok=rok, data_zakonczenia=data_zakonczenia)
        else:
            pit36l_roczny.wylicz(
                conn, rok, od_dzialalnosci=od_dzialalnosci, data_zakonczenia=data_zakonczenia
            )
    except (KpirError, PodatkiError) as blad:
        return PozycjaListyKontrolnej(
            nazwa=nazwa,
            opis=opis,
            status=STATUS_WYMAGA_UZUPELNIENIA,
            powod=str(blad),
        )
    return PozycjaListyKontrolnej(nazwa=nazwa, opis=opis, status=STATUS_GOTOWE, powod="")


def _pozycja_skladka_roczna(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    dzis: date,
    stawki_dostepne: bool,
) -> PozycjaListyKontrolnej:
    """`rozliczenie_roczne_skladki` — z rokiem SKŁADKOWYM równym `rok`
    (2026 → 01.02.2026–31.01.2027, `skladka_roczna.granice_roku_
    skladkowego`).

    Rozróżnienie „Niedostępne przed końcem roku” od „Wymaga
    uzupełnienia” jest liczone z granic roku składkowego, NIE zgadywane
    z treści komunikatu wyjątku: `podatki.rozliczenie_niemozliwe` niesie oba
    powody („okres jeszcze trwa” i „rok dochodu nie jest domknięty”) i
    czytanie ich przez `in str(blad)` rozsypałoby się przy pierwszej
    poprawce brzmienia. Sam `powod` pochodzi zawsze z wyjątku — domena
    wie o odmowie więcej niż ten moduł."""
    opis = OPISY_POZYCJI[POZYCJA_SKLADKA_ROCZNA]
    if not stawki_dostepne:
        return PozycjaListyKontrolnej(
            nazwa=POZYCJA_SKLADKA_ROCZNA,
            opis=opis,
            status=STATUS_WYMAGA_UZUPELNIENIA,
            powod=_powod_braku_stawek(rok),
        )
    _, ostatni_dzien_roku_skladkowego = skladka_roczna.granice_roku_skladkowego(rok)
    status_odmowy = (
        STATUS_NIEDOSTEPNE_PRZED_KONCEM_ROKU
        if dzis <= ostatni_dzien_roku_skladkowego
        else STATUS_WYMAGA_UZUPELNIENIA
    )
    try:
        rozliczenie_roczne_skladki(cfg, conn, rok_skladkowy=rok, dzis=dzis)
    except PodatkiError as blad:
        return PozycjaListyKontrolnej(
            nazwa=POZYCJA_SKLADKA_ROCZNA,
            opis=opis,
            status=status_odmowy,
            powod=str(blad),
        )
    return PozycjaListyKontrolnej(
        nazwa=POZYCJA_SKLADKA_ROCZNA, opis=opis, status=STATUS_GOTOWE, powod=""
    )


def _pozycja_remanent_koncowy(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int
) -> PozycjaListyKontrolnej:
    """`kpir.zamkniecie_roku.wartosc_remanentu(conn, rok, 'koncowy')` —
    JEDEN odczyt, nie dwa.

    Źródła wyglądają na dwa (`wartosc_remanentu` i `kpir.model
    .czy_remanent_istnieje`), ale to jest ta sama kolumna czytana na
    dwóch poziomach: `zamkniecie_roku.wartosc_remanentu` deleguje do
    `kpir.model.wartosc_remanentu`, a `None` JEST odpowiedzią „nie ma”.
    Zawołanie obu dałoby dwa niezależne odczyty tej samej rzeczy —
    jeden dla istnienia, drugi dla wartości — czyli dokładnie ten
    defekt, który zamknął w `dane_skladki_zdrowotnej`."""
    opis = _opis_remanentu_koncowego(cfg, conn, rok)
    wartosc = kpir_zamkniecie_roku.wartosc_remanentu(conn, rok, "koncowy")
    if wartosc is None:
        return PozycjaListyKontrolnej(
            nazwa=POZYCJA_REMANENT_KONCOWY,
            opis=opis,
            status=STATUS_WYMAGA_UZUPELNIENIA,
            powod=_brak_remanentu_koncowego(cfg, conn, rok),
        )
    return PozycjaListyKontrolnej(
        nazwa=POZYCJA_REMANENT_KONCOWY,
        opis=f"{opis} Wpisany: {formatuj_kwote(wartosc)} zł.",
        status=STATUS_GOTOWE,
        powod="",
    )


def _pozycja_srodki_trwale(conn: sqlite3.Connection) -> PozycjaListyKontrolnej:
    """`kpir.srodki_trwale.wszystkie_srodki_trwale(conn)`.

    Status „Gotowe” znaczy tu dokładnie tyle, ile ten odczyt dowodzi:
    ewidencja czyta się w całości i bez błędu. Pusta kartoteka NIE jest
    brakiem — jednoosobowa działalność bez środków trwałych ma poprawnie
    zero pozycji, a „Wymaga uzupełnienia” kazałoby właścicielowi szukać
    czegoś, czego nie ma. Liczba pozycji idzie do `opis` celowo: gdyby
    jej tam nie było, wynik odczytu nie byłby nigdzie widoczny i status
    „Gotowe” stałby się deklaracją bez pokrycia, dokładnie tego rodzaju,
    przed którym broni stan 5 ekranu."""
    srodki = kpir_srodki_trwale.wszystkie_srodki_trwale(conn)
    return PozycjaListyKontrolnej(
        nazwa=POZYCJA_SRODKI_TRWALE,
        opis=(
            f"{OPISY_POZYCJI[POZYCJA_SRODKI_TRWALE]} "
            f"W kartotece: {len(srodki)}."
        ),
        status=STATUS_GOTOWE,
        powod="",
    )


def _pozycja_zaplacone_zaliczki(
    conn: sqlite3.Connection, rok: int
) -> PozycjaListyKontrolnej:
    """Wpłaty zaliczki PIT za okresy roku `rok` (nie wpłacone w tym roku).

    Status jest ZAWSZE „Do weryfikacji”, nigdy „Gotowe” — i to nie jest
    ostrożność, tylko granica tego, co program wie. Ewidencja wpłat jest
    rejestrem WŁASNYM: właściciel wpisuje do niej to, co przelał.
    Program nie czyta historii mikrorachunku ani nie pyta urzędu, więc
    nie ma jak potwierdzić, że przelew doszedł i został zaksięgowany na
    właściwym okresie. „Gotowe” znaczyłoby „urząd ma te pieniądze”, a to
    jest zdanie, którego program nie ma prawa wypowiedzieć. Dlatego ekran
    pokazuje tu plakietkę 🕐`Do weryfikacji`."""
    # Zaliczka za grudzień zapłacona w styczniu należy do roku okresu (`wplaty.sumy_po_okresach`),
    # więc filtr idzie po okresie, a nie po dacie wpłaty (`wplaty.lista(rok=...)`).
    lista_wplat = [
        wplata
        for wplata in wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)
        if wplata.okres[:4] == f"{rok:04d}"
    ]
    suma = sum((wplata.kwota for wplata in lista_wplat), Decimal("0"))
    return PozycjaListyKontrolnej(
        nazwa=POZYCJA_ZAPLACONE_ZALICZKI,
        opis=OPISY_POZYCJI[POZYCJA_ZAPLACONE_ZALICZKI],
        status=STATUS_DO_WERYFIKACJI,
        powod=(
            f"W ewidencji wpłat jest {len(lista_wplat)} wpłat zaliczki PIT za okresy "
            f"roku {rok}, razem {formatuj_kwote(suma)} zł. Zgodność z historią "
            "mikrorachunku sprawdza właściciel — program nie czyta rachunku "
            "urzędu i nie potwierdzi, że urząd te wpłaty zaksięgował."
        ),
    )


def _pozycja_kompletnosc_dokumentow(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, dzis: date
) -> PozycjaListyKontrolnej:
    """`kpir.stan.stan_ksiegi`, `uslugi.faktury.niezaksiegowane`,
    `uslugi.dokumenty.lezace_bez_ksiegowania`.

    Wybór gałęzi po `cfg.rodzaj_ksiegi`:
    tor ksiąg rachunkowych pyta o aktywny DEKRET zamiast
    wpisu KPiR (`uslugi.ksiegi_dokumenty.niezaksiegowane_w_ksiegach`).
    Reszta tej funkcji (`kpir.stan.stan_ksiegi`, „niezamknięte miesiące")
    zostaje KPiR-owa — to jest lista kontrolna rozliczenia rocznego PIT,
    poza zakresem.

    Dopóki rok trwa (a przy działalności zakończonej w tym roku — dopóki ona się
    nie skończy), status jest „Niedostępne przed końcem roku” —
    grudniowe dokumenty jeszcze nie przyszły, więc każda odpowiedź o
    kompletności byłaby odpowiedzią na pytanie zadane za wcześnie
    (ekran pokazuje w tym miejscu tę plakietkę).

    Oba odczyty zaległości są REJESTREM CAŁYM, nie zawężonym do roku, i
    to jest świadome — `uslugi.faktury.niezaksiegowane` i `uslugi
    .dokumenty.lezace_bez_ksiegowania` nie przyjmują okresu, bo dokument
    bez daty należy do każdego okresu (patrz `polecenia
    .pobierz_dokumenty_lezace`, ta sama decyzja). Zawężenie ich tutaj po
    dacie powtórzyłoby regułę okresu trzeci raz, po swojemu. Skutek jest
    nazwany w `powod`: zaległość z innego roku też trzyma tę pozycję na
    „Wymaga uzupełnienia” — twierdzenie węższe („rejestr nie jest
    czysty”) i prawdziwe, zamiast szerszego i niesprawdzonego."""
    opis = OPISY_POZYCJI[POZYCJA_KOMPLETNOSC_DOKUMENTOW]
    koniec = _koniec_rozliczenia_rocznego(cfg, conn, rok)
    zakonczenie = _dzien_zakonczenia_w_roku(cfg, conn, rok)
    # Ta sama granica co `uslugi.kpir.powod_trwania_roku`: dostępne dopiero PO dniu końca (rok bez zakończenia
    # — po 31.12), także w dniu zakończenia działalności kompletność jeszcze się nie liczy.
    trwa = dzis <= koniec
    if trwa:
        kiedy = (
            f"zakończeniu roku {rok}"
            if zakonczenie is None
            else f"zakończeniu działalności {koniec.isoformat()}"
        )
        return PozycjaListyKontrolnej(
            nazwa=POZYCJA_KOMPLETNOSC_DOKUMENTOW,
            opis=opis,
            status=STATUS_NIEDOSTEPNE_PRZED_KONCEM_ROKU,
            powod=(
                f"Pełna kompletność będzie dostępna po {kiedy} "
                f"(dziś {dzis.isoformat()})."
            ),
        )

    stan_roku = kpir_stan.stan_ksiegi(conn, rok)
    otwarte = [m.miesiac for m in stan_roku.miesiace if not m.zamkniety]
    faktury_bez_wpisu = (
        uslugi_ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn)
        if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
        else uslugi_faktury.niezaksiegowane(cfg, conn)
    )
    # Te same warunki co krok 1 kontroli miesiąca (`uslugi.rozliczenie._problemy_dokumenty`), inaczej pozycji nie da
    # się domknąć. Załącznik roczny (rodzaj `inny`) nie ma wpisu w księdze z definicji, więc nie jest brakiem; liczą
    # się tylko dokumenty, które księga powinna była przyjąć. Kopia rozstrzygnięta jako duplikat zaksięgowanej
    # faktury nie jest dokumentem leżącym.
    dokumenty_lezace = [
        dokument
        for dokument in uslugi_dokumenty.lezace_bez_ksiegowania(conn)
        if dokument.rodzaj in uslugi_dokumenty.RODZAJE_WYMAGAJACE_KSIEGOWANIA
        and not uslugi_dokumenty.kopia_zaksiegowanego_duplikatu(conn, dokument.id)
    ]

    braki: list[str] = []
    if otwarte:
        braki.append(f"niezamknięte miesiące: {', '.join(otwarte)}")
    if faktury_bez_wpisu:
        braki.append(
            f"faktury bez wpisu w księdze: {len(faktury_bez_wpisu)} (cały rejestr)"
        )
    if dokumenty_lezace:
        braki.append(
            f"dokumenty leżące bez zaksięgowania: {len(dokumenty_lezace)} "
            "(cały rejestr)"
        )
    if braki:
        return PozycjaListyKontrolnej(
            nazwa=POZYCJA_KOMPLETNOSC_DOKUMENTOW,
            opis=opis,
            status=STATUS_WYMAGA_UZUPELNIENIA,
            powod="Do uzupełnienia — " + "; ".join(braki) + ".",
        )
    return PozycjaListyKontrolnej(
        nazwa=POZYCJA_KOMPLETNOSC_DOKUMENTOW, opis=opis, status=STATUS_GOTOWE, powod=""
    )


_MIESIACE_PELNE: tuple[str, ...] = (
    "styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec",
    "lipiec", "sierpień", "wrzesień", "październik", "listopad", "grudzień",
)


def _koniec_rozliczenia_rocznego(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> date:
    """Dzień, po którym czeka rozliczenie roczne roku `rok`: ten sam dzień co `uslugi.kpir.powod_trwania_roku`
    (zakończenie działalności z configu albo przekształcenia, a w pozostałych latach 31.12) i miesiąc, którego
    domknięcia `kpir.zamkniecie_roku.waliduj_kompletnosc_roku` żąda. Tabela nazw miesięcy jest własna, bo
    `uslugi.podsumowanie` ciągnie `uslugi.rozliczenie`, a tego importu tu nie chcemy."""
    return uslugi_kpir.koniec_roku_podatkowego(cfg, conn, rok)


def _dzien_zakonczenia_w_roku(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> date | None:
    """Dzień zakończenia działalności, gdy wypada w roku `rok`. Wtedy spis z natury na ten dzień zastępuje
    remanent na 31.12 (`kpir.zamkniecie_roku.odmowa_remanentu_koncowego_na_31_12`), więc brak remanentu wskazuje tę drogę."""
    return uslugi_kpir.koniec_dzialalnosci_w_roku(cfg, conn, rok)


def _brak_remanentu_koncowego(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> str:
    zakonczenie = _dzien_zakonczenia_w_roku(cfg, conn, rok)
    if zakonczenie is None:
        return f"Nie dodano remanentu końcowego na 31.12.{rok}."
    return (
        f"Nie dodano spisu z natury na dzień zakończenia działalności {zakonczenie:%d.%m.%Y} "
        "(`dzialalnosc spis` albo, przy przekształceniu, `przeksztalcenie spis`)."
    )


def _opis_remanentu_koncowego(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> str:
    zakonczenie = _dzien_zakonczenia_w_roku(cfg, conn, rok)
    if zakonczenie is None:
        return OPISY_POZYCJI[POZYCJA_REMANENT_KONCOWY]
    return (
        f"Spis z natury na dzień zakończenia działalności {zakonczenie:%d.%m.%Y} — koryguje dochód roczny "
        "(art. 24 ust. 2 ustawy o PIT)."
    )


def _brama_rozliczenia_rocznego(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    dzis: date,
    rok_zamkniety: bool,
    suma_kontrolna: str,
) -> str:
    """Zdanie z powodem, dla którego NIE wolno dziś przygotować
    rozliczenia rocznego — pusty napis, gdy wolno.

    Kolejność sprawdzeń (brama „po zamknięciu grudnia” i stan 8 ekranu)
    nie jest dowolna: rok już zamknięty wyklucza wszystko inne, rok jeszcze
    trwający wyklucza pytanie o ostatni miesiąc roku, a `waliduj_kompletnosc_roku`
    ma sens dopiero wtedy, gdy ten miesiąc jest domknięty (grudzień albo miesiąc
    zakończenia działalności). Każde sprawdzenie to DOKŁADNIE
    ta bramka, którą i tak zawoła `uslugi.kpir.zamknij_rok_i_eksportuj`
    — ekran pokazuje ją wcześniej, nie wymyśla własnej."""
    if rok_zamkniety:
        return (
            f"Rok {rok} jest już zamknięty — pieczęć księgi (suma kontrolna "
            f"{suma_kontrolna}) została utrwalona i program nie ma funkcji "
            "cofającej zamknięcie roku. Poprawka po zamknięciu wymaga storna, "
            "nie ponownego przygotowania rozliczenia."
        )
    powod = uslugi_kpir.powod_trwania_roku(cfg, conn, rok, dzis)
    if powod:
        return powod
    koniec = _koniec_rozliczenia_rocznego(cfg, conn, rok)
    if not zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, koniec.strftime("%Y-%m")):
        return (
            f"Dostępne po zaksięgowaniu wszystkich dokumentów za {_MIESIACE_PELNE[koniec.month - 1]} {koniec.year} "
            "oraz zamknięciu miesiąca."
        )
    try:
        kpir_zamkniecie_roku.waliduj_kompletnosc_roku(conn, rok)
    except KpirError as blad:
        return str(blad)
    return ""


def _brakujace_elementy(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int
) -> tuple[BrakujacyElement, ...]:
    """Karta „⚠ Brakujące elementy” listy kontrolnej roku — dwa elementy, każdy
    pokazywany wyłącznie wtedy, gdy naprawdę brakuje.

    Lista jest CELOWO krótka i nie powtarza całej listy kontrolnej: to
    nie jest drugie zestawienie stanu, tylko wykaz czynności, które
    właściciel może wykonać SAM, żeby zdjąć blokadę."""
    brakujace: list[BrakujacyElement] = []
    if kpir_zamkniecie_roku.wartosc_remanentu(conn, rok, "koncowy") is None:
        zakonczenie = _dzien_zakonczenia_w_roku(cfg, conn, rok)
        brakujace.append(
            BrakujacyElement(
                tytul=POZYCJA_REMANENT_KONCOWY,
                opis=_brak_remanentu_koncowego(cfg, conn, rok),
                etykieta_akcji=(
                    "Dodaj spis na dzień zakończenia" if zakonczenie is not None else "Dodaj remanent końcowy"
                ),
            )
        )
    koniec = _koniec_rozliczenia_rocznego(cfg, conn, rok)
    nazwa = f"{_MIESIACE_PELNE[koniec.month - 1]} {koniec.year}"
    if not zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, koniec.strftime("%Y-%m")):
        brakujace.append(
            BrakujacyElement(
                tytul=f"Dokumenty za {nazwa}",
                opis=(
                    "Rozliczenie roczne będzie dostępne po zaksięgowaniu "
                    f"wszystkich dokumentów za {nazwa} i zamknięciu "
                    "tego miesiąca."
                ),
                etykieta_akcji="Przejdź do rozliczenia miesiąca",
            )
        )
    return tuple(brakujace)


def dane_rozliczenia_rocznego(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, dzis: date
) -> DaneRozliczeniaRocznego:
    """Komplet ekranu `Podatki i deklaracje > Rozliczenie roczne`
    — czysty ODCZYT, żadnej mutacji, bez
    `Kontekst`.

    ## Co ta funkcja robi, a czego NIE robi

    Składa listę kontrolną sześciu pozycji ze statusem i powodem, bramę
    „wolno / nie wolno przygotować” oraz wykaz brakujących elementów.
    NIE liczy ani jednej kwoty rozliczenia (podatku należnego, dopłaty,
    zwrotu, rocznej składki) — te są na zakładce `PIT-36L` i w
    `rozliczenie_roczne_skladki`. NIE rozstrzyga też wariantu rocznej
    składki zdrowotnej (ustawa vs poradnik ZUS): `skladka_roczna` liczy
    oba i wprost odmawia rozstrzygnięcia, więc ta funkcja pyta ją
    wyłącznie o to, CZY rozliczenie da się policzyć.

    ## Wyjątki: co jest łapane, a co leci w górę

    Łapane są wyłącznie wyjątki domenowe NAZYWAJĄCE powód, i wyłącznie
    w obrębie pozycji, której dotyczą (`_pozycja_*` wyżej). Każdy inny
    wyjątek leci w górę nietknięty — ekran ma wtedy pokazać stan 5
    („stan nieznany”), a nie listę, w której jedno sprawdzenie padło, a
    pozycja i tak świeci się na ✓`Gotowe`. To jest wymóg, nie
    ostrożność: użytkownik patrzący na „Gotowe” przy pozycji, której
    program nie sprawdził, dostaje twierdzenie ODWROTNE od prawdy.

    ## Trzy wyjścia wczesne, w tej kolejności

    1. Brak `cfg.data_rozpoczecia` — odmowa `KonfiguracjaError` dla
       CAŁEGO ekranu (stan 9, druga połowa).
    2. `rok` wcześniejszy niż rok rozpoczęcia działalności —
       `poza_zakresem=True` (stan 4). Nie ma sensu odpytywać sześciu
       źródeł o rok, w którym firma nie istniała.
    3. Rok bez ani jednego wpisu KPiR — `pusty=True` i wszystkie sześć
       pozycji ze statusem „Wymaga uzupełnienia” (stan 3 ekranu).
       Puszczenie ich przez normalne sprawdzenia dałoby
       sześć różnych komunikatów technicznych o tej samej, jednej
       przyczynie."""
    uslugi_kpir.wymagaj_kpir(cfg)
    data_rozpoczecia = _data_rozpoczecia_dzialalnosci(cfg)
    if rok < data_rozpoczecia.year:
        return DaneRozliczeniaRocznego(
            rok=rok,
            przychody="",
            koszty="",
            dochod="",
            pozycje=(),
            brama=(
                f"Działalność nie istniała w {rok} — zaczyna się dopiero "
                f"{data_rozpoczecia.isoformat()}. Nie ma za ten rok "
                "rozliczenia."
            ),
            brakujace=(),
            zalaczniki=(),
            rok_zamkniety=False,
            suma_kontrolna="",
            pusty=False,
            poza_zakresem=True,
        )

    rok_zamkniety = kpir_zamkniecie_roku.czy_rok_zamkniety(conn, rok)
    suma_kontrolna = _suma_kontrolna_roku(conn, rok)
    zalaczniki = tuple(
        _zalacznik_widok(dokument)
        for dokument in uslugi_dokumenty.zalaczniki_roku(conn, rok)
    )

    przychody = (
        f"{formatuj_kwote(kpir_zamkniecie_roku.suma_przychodu_rok(conn, rok))} zł"
    )
    koszty = f"{formatuj_kwote(kpir_zamkniecie_roku.suma_kosztow_rok(conn, rok))} zł"
    try:
        dochod = (
            f"{formatuj_kwote(kpir_zamkniecie_roku.dochod_roczny(conn, rok))} zł"
        )
    except KpirError:
        # Dochód roczny bez OBU remanentów nie jest „przychód minus
        # koszty” — brakuje korekty remanentowej (art. 24 ust. 2 ustawy
        # o PIT). Pusty napis (ekran rysuje „—”) mówi „nie wiadomo”;
        # podstawienie różnicy bez korekty mówiłoby „tyle wynosi”.
        dochod = ""

    pusty = not kpir_stan.stan_ksiegi(conn, rok).miesiace and not _ryczalt_ma_wpisy(conn, rok)
    if pusty:
        powod_pusty = (
            f"Za rok {rok} nie ma jeszcze żadnych wpisów w księdze — "
            "rozliczenie roczne nie ma z czego powstać."
        )
        pozycje = tuple(
            PozycjaListyKontrolnej(
                nazwa=nazwa,
                opis=OPISY_POZYCJI[nazwa],
                status=STATUS_WYMAGA_UZUPELNIENIA,
                powod=powod_pusty,
            )
            for nazwa in NAZWY_POZYCJI_LISTY_KONTROLNEJ
        )
    else:
        stawki_dostepne = stawki.czy_dostepne(rok)
        pozycje = (
            _pozycja_pit36l(
                conn,
                rok,
                stawki_dostepne=stawki_dostepne,
                od_dzialalnosci=cfg.data_rozpoczecia,
                data_zakonczenia=cfg.data_zakonczenia,
            ),
            _pozycja_skladka_roczna(
                cfg, conn, rok, dzis=dzis, stawki_dostepne=stawki_dostepne
            ),
            _pozycja_remanent_koncowy(cfg, conn, rok),
            _pozycja_srodki_trwale(conn),
            _pozycja_zaplacone_zaliczki(conn, rok),
            _pozycja_kompletnosc_dokumentow(cfg, conn, rok, dzis=dzis),
        )

    return DaneRozliczeniaRocznego(
        rok=rok,
        przychody=przychody,
        koszty=koszty,
        dochod=dochod,
        pozycje=pozycje,
        brama=_brama_rozliczenia_rocznego(
            cfg,
            conn,
            rok,
            dzis=dzis,
            rok_zamkniety=rok_zamkniety,
            suma_kontrolna=suma_kontrolna,
        ),
        brakujace=_brakujace_elementy(cfg, conn, rok),
        zalaczniki=zalaczniki,
        rok_zamkniety=rok_zamkniety,
        suma_kontrolna=suma_kontrolna,
        pusty=pusty,
        poza_zakresem=False,
    )


# --- zeznanie PIT-36L w XML ---


@dataclass(frozen=True)
class ZeznaniePit36LXml:
    """Wynik `zeznanie_pit36l_xml`: zapisany plik, jego SHA-256 i dane do
    wydruku kontrolnego — te same pozycje, z których powstał XML."""

    rok: int
    sciezka: Path
    sha256: str
    xml: bytes
    wzor: WzorPit36L
    podatnik: pit36l_xml.DanePodatnika
    adres_zamieszkania: str
    pozycje: pit36l_xml.PozycjeZeznania
    cel_zlozenia: int = 1


def _nazwa_korekty(katalog: Path, nazwa_bazowa: str, zlozone: frozenset[str]) -> str:
    """Nazwa pliku korekty, który nie jest złożonym dokumentem. Pierwsza korekta dostaje `nazwa_bazowa`,
    kolejna z numerem (`…_korekta2.xml`), bo plik o skrócie złożonym poszedł do urzędu: nie wolno go
    nadpisać ani przemianować. Plik roboczy (niezłożony) z tą nazwą jest nadpisywany jak dotąd."""
    stem, _, rozszerzenie = nazwa_bazowa.rpartition(".")
    nazwa = nazwa_bazowa
    numer = 2
    while (katalog / nazwa).is_file() and hashlib.sha256((katalog / nazwa).read_bytes()).hexdigest() in zlozone:
        nazwa = f"{stem}{numer}.{rozszerzenie}"
        numer += 1
    return nazwa


def zeznanie_pit36l_xml(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    dzis: date,
    cel_zlozenia: int = 1,
    uzasadnienie: str | None = None,
) -> ZeznaniePit36LXml:
    """Zeznanie PIT-36L z załącznikiem PIT/B za `rok` jako plik XML wzoru
    z CRD (`podatki.wzory_pit36l`), zwalidowany XSD PRZED zapisem (README,
    reguła twarda 8). Program pliku nie wysyła.

    Kwoty: `pit36l_roczny.wylicz` (jedno źródło) i zaliczki miesięczne z
    silnika zaliczek (`pit36l_xml.zaliczki_miesieczne`). Dane podatnika z
    config.toml: `[firma] nip`, `[podatnik] imie`, `nazwisko`,
    `data_urodzenia`, `adres_zamieszkania`; urząd: `podatki.profil
    .kod_urzedu_dla_okresu` na dzień `dzis` (art. 45 ust. 1b ustawy o PIT
    — urząd według miejsca zamieszkania w dniu składania zeznania), a bez
    profilu `[jpk] kod_urzedu_skarbowego`. Wzór PIT-36L(21) identyfikuje
    podatnika NIP-em; PESEL i adres do pliku nie wchodzą.

    Odmawia bez zapisu pliku: forma prawna bez KPiR (`wymagaj_kpir`), rok
    bez wzoru (`podatki.brak_wzoru_dla_roku`), brak pola konfiguracji
    (`KonfiguracjaError` z nazwą klucza), błędy `pit36l_roczny.wylicz`,
    pozycje nieobsługiwane (`podatki.zeznanie_nieobslugiwane`),
    niezgodność z XSD (`podatki.zeznanie_niezgodne_z_schematem`).

    Plik: `cfg.sciezka("biezace") / rok / "deklaracje" / "{rok}-pit36l.xml"`
    — ten sam katalog co wydruk `podatki pit36l`; kolejne wywołanie
    nadpisuje plik tymi samymi bajtami, jeśli dane się nie zmieniły.
    Plik powstaje dopiero po commicie wpisu dziennika (`zapisz_wpis_z_plikiem`), więc
    przerwany blok transakcji go nie zostawia; gdy zapis na dysk się nie uda, wyjątkiem jest
    `PlikWynikuError` i plik czeka na `eliczydlo plik ponow`. Po KAŻDEJ odmowie, błędzie i przerwaniu
    (też `KeyboardInterrupt`) poprzedni plik z tego roku dostaje nazwę `{rok}-pit36l.xml.nieaktualny` (nadpisuje poprzedni
    o tej nazwie), żeby stare kwoty nie leżały pod nazwą aktualnego
    wyjątek niesie o tym notatkę (`__notes__`).

    `cel_zlozenia` 2 to korekta zeznania, które za `rok` już jest złożone (art. 81 § 1
    OP). Plik korekty idzie obok złożonego, do `{rok}-pit36l_korekta.xml`, żeby nie
    nadpisać dokumentu, który poszedł do urzędu. Przy nadpłacie ponad próg z art. 81
    § 2b OP korekta wymaga `uzasadnienie` (`podatki.korekta`), które zapisuje się w
    bazie przy korekcie."""
    uslugi_kpir.wymagaj_kpir(cfg)
    if cel_zlozenia == 2 and not zlozenia_model.zlozono_warunkiem(
        conn, zlozenia_model.WARUNEK_PIT36L, str(rok)
    ):
        raise PodatkiError(
            f"Korekta zeznania za {rok} wymaga złożonego zeznania PIT-36L (art. 81 § 1 OP). "
            f"Za {rok} nie ma złożenia w dzienniku: odnotuj je poleceniem `zlozenia dodaj` "
            "albo złóż zeznanie pierwotne.",
            kod="podatki.korekta_bez_zlozenia",
        )
    # Po odnotowanym złożeniu plik pierwotny jest dowodem tego, co poszło do urzędu: nie nadpisujemy go.
    if cel_zlozenia == 1 and zlozenia_model.zlozono_warunkiem(
        conn, zlozenia_model.WARUNEK_PIT36L, str(rok)
    ):
        raise PodatkiError(
            f"Zeznanie PIT-36L za {rok} jest odnotowane jako złożone, więc plik pierwotny nie może zostać "
            "nadpisany. Zmianę składa się korektą (`--korekta`), która powstaje obok złożonego pliku.",
            kod="podatki.zeznanie_zlozone",
        )
    katalog = cfg.sciezka("biezace") / str(rok) / "deklaracje"
    zlozone = zlozenia_model.sha256_zlozonych(conn, zlozenia_model.WARUNEK_PIT36L, str(rok))
    nazwa = (
        f"{rok}-pit36l.xml"
        if cel_zlozenia == 1
        else _nazwa_korekty(katalog, f"{rok}-pit36l_korekta.xml", zlozone)
    )
    sciezka_pliku = katalog / nazwa
    try:
        return _zeznanie_pit36l_xml_zapisz(
            cfg, conn, rok, dzis, sciezka_pliku, cel_zlozenia, uzasadnienie
        )
    except BaseException as e:
        # Złożony pierwotny plik zostaje na dysku z bajtami, które poszły do urzędu (jak PIT-28 w `ryczalt`).
        if cel_zlozenia == 1 and zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_PIT36L, str(rok)):
            raise
        if not isinstance(e, PlikWynikuError):
            porzuc_oczekujace(conn, sciezka_pliku)
        try:
            nieaktualny = oznacz_plik_nieaktualny(sciezka_pliku)
        except OSError as blad_nazwy:
            e.add_note(
                f"Nie udało się zmienić nazwy {sciezka_pliku}: {blad_nazwy} — plik ma "
                "stare kwoty, nie składaj go."
            )
        else:
            if nieaktualny is not None:
                e.add_note(
                    f"Poprzedni plik zeznania za {rok} miał dane sprzed tego błędu albo "
                    f"odmowy, więc zmieniono jego nazwę na {nieaktualny} — nie składaj go."
                )
        raise


def _zeznanie_pit36l_xml_zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    dzis: date,
    sciezka_pliku: Path,
    cel_zlozenia: int,
    uzasadnienie: str | None,
) -> ZeznaniePit36LXml:
    wzor = wzor_dla_roku(rok)

    nip = cfg.firma_nip
    imie = cfg.podatnik_imie
    nazwisko = cfg.podatnik_nazwisko
    try:
        data_urodzenia = date.fromisoformat(str(cfg.podatnik_data_urodzenia))
    except ValueError:
        # Bez wartości w komunikacie: to dana osobowa, a komunikat idzie na stronę.
        raise KonfiguracjaError(
            "config.toml [podatnik] data_urodzenia: zły format RRRR-MM-DD.", kod="konfiguracja.podatnik_data_urodzenia_format"
        ) from None
    adres = cfg.podatnik_adres_zamieszkania
    kod_urzedu = podatki_profil.kod_urzedu_dla_okresu(
        cfg,
        conn,
        pierwszy_dzien_okresu=dzis,
        ostatni_dzien_okresu=dzis,
        data_wytworzenia=dzis,
    )

    dane = pit36l_roczny.wylicz(
        conn, rok, od_dzialalnosci=cfg.data_rozpoczecia, data_zakonczenia=cfg.data_zakonczenia
    )
    if pit36l_xml.zbycie_skladnika_w_roku(conn, rok):
        raise PodatkiError(
            f"W {rok} r. zaksięgowano zbycie składnika majątku. PIT/B wymaga wtedy "
            "wydzielenia przychodów i kosztów zbycia (poz. 36 i 37), a roczny "
            "silnik programu ich nie rozdziela — złóż zeznanie ręcznie z wydruku "
            "`podatki pit36l --rok`.", kod="podatki.zeznanie_nieobslugiwane"
        )
    # Nadpłata z korekty to zobowiązanie złożonego pliku minus zobowiązanie tej korekty (art. 81 § 2b OP),
    # a nie kwota do dopłaty: dopłata z zeznania pierwotnego już wpłacona pomniejsza wynik korekty.
    nadplata = (
        zeznanie_plik.nadplata_z_korekty(
            conn, rodzaj="PIT-36L", rok=rok, zobowiazanie_korekty=dane.podatek_nalezny_roczny
        )
        if cel_zlozenia == 2
        else None
    )
    podatki_postepowania.sprawdz_korekty(
        conn,
        deklaracja="PIT-36L",
        okres_od=f"{rok}-01",
        okres_do=f"{rok}-12",
        cel_zlozenia=cel_zlozenia,
        na_dzien=dzis,
    )
    tekst_uzasadnienia = korekta.sprawdz(
        cel_zlozenia=cel_zlozenia,
        nadplata=nadplata,
        uzasadnienie=uzasadnienie,
        na_dzien=dzis,
    )
    zaliczki = pit36l_xml.zaliczki_miesieczne(
        conn, rok, od_dzialalnosci=cfg.data_rozpoczecia, data_zakonczenia=cfg.data_zakonczenia
    )
    pozycje = pit36l_xml.pozycje(
        dane,
        zaliczki,
        stawka_pit=stawki.pobierz_modul_stawek(rok).PIT_LINIOWY_STAWKA,
        sposob_zaliczek=pit36l_xml.sposob_zaliczek_roku(conn, rok, od_dzialalnosci=cfg.data_rozpoczecia),
    )
    podatnik = pit36l_xml.DanePodatnika(
        nip=nip,
        imie=imie,
        nazwisko=nazwisko,
        data_urodzenia=data_urodzenia,
        kod_urzedu=kod_urzedu,
    )
    xml = pit36l_xml.buduj_xml(
        pozycje,
        podatnik,
        wzor,
        katalog_xsd=cfg.sciezka("xsd"),
        cel_zlozenia=cel_zlozenia,
        uzasadnienie=tekst_uzasadnienia,
    )

    sciezka_pliku.parent.mkdir(parents=True, exist_ok=True)
    # Uzasadnienie, wpis dziennika i zeznanie idą w jednej transakcji. Plik zapisuje się po commicie
    # (`zapisz_wpis_z_plikiem`): wiersz bez pliku albo plik bez wiersza byłby dowodem czegoś, czego nie ma.
    with transakcja(conn):
        if cel_zlozenia == 2 and tekst_uzasadnienia is not None:
            korekta.zapisz(
                conn,
                rodzaj="PIT-36L",
                okres=str(rok),
                nadplata=nadplata,
                uzasadnienie=tekst_uzasadnienia,
            )
        zapisz_wpis_z_plikiem(
            conn,
            operacja="zeznanie_pit36l_zapisane",
            encja="zeznanie",
            sciezka=sciezka_pliku,
            bajty=xml,
            dane_po={"rok": rok, "cel_zlozenia": cel_zlozenia},
        )
        zeznanie_plik.zapisz(
            conn,
            rodzaj="PIT-36L",
            rok=rok,
            cel_zlozenia=cel_zlozenia,
            sha256=hashlib.sha256(xml).hexdigest(),
            zobowiazanie=dane.podatek_nalezny_roczny,
            # PIT-36L nie ujmuje PIT-11 ani małżonka (`pit36l_roczny`, `pit36l_xml`), więc żadnych zaliczek poza podatnikiem nie ma.
            zaliczki_nie_przez_podatnika=Decimal("0"),
        )
    return ZeznaniePit36LXml(
        rok=rok,
        sciezka=sciezka_pliku,
        sha256=hashlib.sha256(xml).hexdigest(),
        xml=xml,
        wzor=wzor,
        podatnik=podatnik,
        adres_zamieszkania=adres,
        pozycje=pozycje,
        cel_zlozenia=cel_zlozenia,
    )


@dataclass(frozen=True)
class ZeznaniePit36Xml:
    rok: int
    sciezka: Path
    sposob_rozliczenia: int
    podatek_nalezny: Decimal
    podatek_do_zaplaty: Decimal
    nadplata: Decimal
    dodatkowy_zwrot: Decimal
    zalacznik_pit_o: bool
    sha256: str
    #: 1 to zeznanie pierwotne, 2 to korekta (plik obok złożonego, `{rok}-pit36_korekta.xml`).
    cel_zlozenia: int = 1
    #: Uzasadnienie korekty (art. 81 § 2b OP); schemat PIT-36(32) nie ma załącznika ORD-ZU,
    #: więc trafia do bazy i na wydruk, do dołączenia na piśmie.
    uzasadnienie: str | None = None


def zeznanie_pit36_xml(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    dzis: date,
    cel_zlozenia: int = 1,
    uzasadnienie: str | None = None,
) -> ZeznaniePit36Xml:
    """Zeznanie PIT-36(32) w XML za `rok` (skala podatkowa, PIT/B i PIT/D, wspólne
    rozliczenie z małżonkiem gdy wpisany w `pit36-dane`), zwalidowany XSD wzoru
    PRZED zapisem. Program pliku nie wysyła.

    Dane podatnika z config.toml (`[firma] nip`, `[podatnik]`), adres i małżonek
    z tabeli `zeznanie_pit36_dane` (brak = odmowa), urząd z profilu na dzień
    `dzis` (art. 45 ust. 1b ustawy o PIT). Plik:
    `cfg.sciezka("biezace") / rok / "deklaracje" / "{rok}-pit36.xml"`. Po każdej
    odmowie i błędzie poprzedni plik tego roku dostaje nazwę `.nieaktualny`.

    """
    uslugi_kpir.wymagaj_kpir(cfg)
    if cel_zlozenia not in (1, 2):
        raise ValueError(f"CelZlozenia {cel_zlozenia} nie jest obsługiwany przez zeznanie PIT-36")
    if cel_zlozenia == 2 and not zlozenia_model.zlozono_warunkiem(
        conn, zlozenia_model.WARUNEK_PIT36, str(rok)
    ):
        raise PodatkiError(
            f"Korekta zeznania PIT-36 za {rok} wymaga złożonego zeznania (art. 81 § 1 OP). "
            f"Za {rok} nie ma złożenia w dzienniku: odnotuj je poleceniem `zlozenia dodaj` "
            "albo złóż zeznanie pierwotne.",
            kod="podatki.korekta_bez_zlozenia",
        )
    # Po odnotowanym złożeniu plik pierwotny jest dowodem tego, co poszło do urzędu: nie nadpisujemy go.
    if cel_zlozenia == 1 and zlozenia_model.zlozono_warunkiem(
        conn, zlozenia_model.WARUNEK_PIT36, str(rok)
    ):
        raise PodatkiError(
            f"Zeznanie PIT-36 za {rok} jest odnotowane jako złożone, więc plik pierwotny nie może zostać "
            "nadpisany. Zmianę składa się korektą (`--korekta`), która powstaje obok złożonego pliku.",
            kod="podatki.zeznanie_zlozone",
        )
    katalog = cfg.sciezka("biezace") / str(rok) / "deklaracje"
    nazwa = (
        f"{rok}-pit36.xml"
        if cel_zlozenia == 1
        else _nazwa_korekty(
            katalog,
            f"{rok}-pit36_korekta.xml",
            zlozenia_model.sha256_zlozonych(conn, zlozenia_model.WARUNEK_PIT36, str(rok)),
        )
    )
    sciezka_pliku = katalog / nazwa
    try:
        return _zeznanie_pit36_xml_zapisz(
            cfg, conn, rok, dzis, sciezka_pliku, cel_zlozenia, uzasadnienie
        )
    except BaseException as e:
        # Złożony pierwotny plik zostaje na dysku z bajtami, które poszły do urzędu (jak PIT-28 w `ryczalt`).
        if cel_zlozenia == 1 and zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_PIT36, str(rok)):
            raise
        if not isinstance(e, PlikWynikuError):
            porzuc_oczekujace(conn, sciezka_pliku)
        try:
            nieaktualny = oznacz_plik_nieaktualny(sciezka_pliku)
        except OSError as blad_nazwy:
            e.add_note(
                f"Nie udało się zmienić nazwy {sciezka_pliku}: {blad_nazwy}, plik ma "
                "stare kwoty, nie składaj go."
            )
        else:
            if nieaktualny is not None:
                e.add_note(
                    f"Poprzedni plik zeznania za {rok} miał dane sprzed tego błędu albo "
                    f"odmowy, więc zmieniono jego nazwę na {nieaktualny}, nie składaj go."
                )
        raise


def _zeznanie_pit36_xml_zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    dzis: date,
    sciezka_pliku: Path,
    cel_zlozenia: int,
    uzasadnienie: str | None,
) -> ZeznaniePit36Xml:
    if pit36l_xml.zbycie_skladnika_w_roku(conn, rok):
        raise PodatkiError(
            f"W {rok} r. zaksięgowano zbycie składnika majątku. PIT/B wymaga wtedy "
            "wydzielenia przychodów i kosztów zbycia (poz. 36 i 37 PIT/B), a roczny "
            "silnik programu ich nie rozdziela, złóż zeznanie ręcznie z wydruku "
            "`podatki pit36 --rok`.",
            kod="podatki.zeznanie_nieobslugiwane",
        )
    try:
        data_urodzenia = date.fromisoformat(str(cfg.podatnik_data_urodzenia))
    except ValueError:
        # Bez wartości w komunikacie: to dana osobowa, a komunikat idzie na stronę.
        raise KonfiguracjaError(
            "config.toml [podatnik] data_urodzenia: zły format RRRR-MM-DD.",
            kod="konfiguracja.podatnik_data_urodzenia_format",
        ) from None
    dane_zeznania = pit36_dane.wczytaj(conn, rok)
    kod_urzedu = podatki_profil.kod_urzedu_dla_okresu(
        cfg,
        conn,
        pierwszy_dzien_okresu=dzis,
        ostatni_dzien_okresu=dzis,
        data_wytworzenia=dzis,
    )
    podatnik = pit36_xml.DanePodatnikaP36(
        nip=cfg.firma_nip,
        imie=cfg.podatnik_imie,
        nazwisko=cfg.podatnik_nazwisko,
        data_urodzenia=data_urodzenia,
        adres=dane_zeznania.adres,
        kod_urzedu=kod_urzedu,
    )
    zaliczki = pit36l_xml.zaliczki_miesieczne(
        conn, rok, od_dzialalnosci=cfg.data_rozpoczecia, data_zakonczenia=cfg.data_zakonczenia
    )
    ulgi = pit36_ulgi.wczytaj(conn, rok)
    obl = pit36_xml.wylicz(
        conn,
        rok,
        zaliczki,
        malzonek=dane_zeznania.malzonek,
        ulgi=ulgi,
        od_dzialalnosci=cfg.data_rozpoczecia,
        data_zakonczenia=cfg.data_zakonczenia,
        stan_cywilny=dane_zeznania.stan_cywilny,
        malzonek_osobno=dane_zeznania.malzonek_osobno,
    )
    # Zobowiązanie zeznania to podatek należny (poz. P_306). Nadpłata z korekty liczy się od
    # zobowiązania złożonego pliku, tak jak w PIT-36L i JPK.
    zobowiazanie = obl.poz["P_306"]
    nadplata = (
        zeznanie_plik.nadplata_z_korekty(
            conn, rodzaj="PIT-36", rok=rok, zobowiazanie_korekty=zobowiazanie
        )
        if cel_zlozenia == 2
        else None
    )
    podatki_postepowania.sprawdz_korekty(
        conn,
        deklaracja="PIT-36",
        okres_od=f"{rok}-01",
        okres_do=f"{rok}-12",
        cel_zlozenia=cel_zlozenia,
        na_dzien=dzis,
    )
    tekst_uzasadnienia = korekta.sprawdz(
        cel_zlozenia=cel_zlozenia,
        nadplata=nadplata,
        uzasadnienie=uzasadnienie,
        na_dzien=dzis,
    )
    xml = pit36_xml.buduj_xml(
        obl,
        podatnik,
        dane_zeznania.malzonek,
        rok=rok,
        katalog_xsd=cfg.sciezka("xsd"),
        cel_zlozenia=cel_zlozenia,
    )

    sciezka_pliku.parent.mkdir(parents=True, exist_ok=True)
    # Uzasadnienie, wpis dziennika i skrót zobowiązania idą w jednej transakcji, jak w PIT-36L.
    # Plik zapisuje się po commicie wpisu (`zapisz_wpis_z_plikiem`).
    with transakcja(conn):
        if cel_zlozenia == 2 and tekst_uzasadnienia is not None:
            korekta.zapisz(
                conn,
                rodzaj="PIT-36",
                okres=str(rok),
                nadplata=nadplata,
                uzasadnienie=tekst_uzasadnienia,
            )
        zapisz_wpis_z_plikiem(
            conn,
            operacja="zeznanie_pit36_zapisane",
            encja="zeznanie",
            sciezka=sciezka_pliku,
            bajty=xml,
            dane_po={"rok": rok, "cel_zlozenia": cel_zlozenia},
        )
        zeznanie_plik.zapisz(
            conn,
            rodzaj="PIT-36",
            rok=rok,
            cel_zlozenia=cel_zlozenia,
            sha256=hashlib.sha256(xml).hexdigest(),
            zobowiazanie=zobowiazanie,
            # Zaliczka małżonka (P_200) jest już w `roznica` XML-a. PIT-11 podatnika XML odrzuca, więc w pliku jej nie ma.
            zaliczki_nie_przez_podatnika=obl.poz.get("P_200", Decimal("0")),
        )
    return ZeznaniePit36Xml(
        cel_zlozenia=cel_zlozenia,
        uzasadnienie=tekst_uzasadnienia,
        rok=rok,
        sciezka=sciezka_pliku,
        sposob_rozliczenia=obl.sposob_rozliczenia,
        podatek_nalezny=obl.poz["P_306"],
        podatek_do_zaplaty=obl.podatek_do_zaplaty,
        nadplata=obl.nadplata,
        dodatkowy_zwrot=obl.dodatkowy_zwrot,
        zalacznik_pit_o=obl.pit_o is not None,
        sha256=hashlib.sha256(xml).hexdigest(),
    )


RODZAJE_ULG_PIT36 = ("dziecko", "ikze", "darowizna", "internet")


def pokaz_ulgi_pit36(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> pit36_ulgi.UlgiZeznania:
    """Ulgi wpisane do zeznania PIT-36 za `rok` (migracja 0218), także puste. Bramka JDG jak zeznanie."""
    uslugi_kpir.wymagaj_kpir(cfg)
    return pit36_ulgi.wczytaj(conn, rok)


# Dane osób nie idą do dziennika zdarzeń: imiona, nazwiska, PESEL i dane obdarowanego zostają
# w tabelach ulg. Dziennik ma rodzaj, rok i kwoty, czyli to, co trzeba do odtworzenia zapisu.
# Flagi `samotnie_wychowuje` i `ma_orzeczenie` to dane o rodzinie i niepełnosprawności dziecka, więc też nie idą do dziennika.
_DANE_OSOB_W_ULGACH = frozenset(
    {
        "imie",
        "nazwisko",
        "data_urodzenia",
        "pesel",
        "nazwa_obdarowanego",
        "identyfikator",
        "samotnie_wychowuje",
        "ma_orzeczenie",
    }
)


def _szczegoly_ulgi_do_dziennika(rok: int, rodzaj: str, dane: Mapping[str, object]) -> dict[str, str]:
    # Pole `rodzaj` darowizny to rodzaj darowizny, a nie rodzaj ulgi, więc w dzienniku
    # idzie pod własną nazwą.
    szczegoly = {"rok": str(rok), "rodzaj": rodzaj}
    for klucz, wartosc in dane.items():
        if klucz not in _DANE_OSOB_W_ULGACH:
            szczegoly["rodzaj_darowizny" if klucz == "rodzaj" else klucz] = str(wartosc)
    return szczegoly


def _wpis_ulgi_przed_usunieciem(ulgi: pit36_ulgi.UlgiZeznania, rodzaj: str, id_wpisu: int | None) -> dict[str, str]:
    """Kwoty i liczby wpisu, który zaraz zostanie usunięty, do dziennika."""
    if rodzaj == "dziecko":
        return next(
            ({"miesiace": str(d.miesiace), "odlicza": d.odlicza} for d in ulgi.dzieci if d.id == id_wpisu), {}
        )
    if rodzaj == "ikze":
        return next(
            ({"data_wplaty": w.data_wplaty.isoformat(), "kwota": str(w.kwota)} for w in ulgi.ikze if w.id == id_wpisu),
            {},
        )
    if rodzaj == "darowizna":
        return next(
            (
                {"rodzaj_darowizny": d.rodzaj, "kwota": str(d.kwota)}
                for d in ulgi.darowizny
                if d.id == id_wpisu
            ),
            {},
        )
    if ulgi.internet is not None:
        return {
            "wydatki": str(ulgi.internet.wydatki),
            "rok_pierwszego_odliczenia": str(ulgi.internet.rok_pierwszego_odliczenia),
        }
    return {}


def dodaj_ulge_pit36(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, rodzaj: str, /, *, kontekst: Kontekst, **dane: object
) -> None:
    """Wpisuje jedną ulgę do zeznania za `rok`. `rodzaj` z `RODZAJE_ULG_PIT36`; pola
    zależą od rodzaju (`pit36_ulgi`). Przekroczenie limitu odmawia przed zapisem.
    Wpis trafia do dziennika zdarzeń (`ulga_pit36_dodana`) z rodzajem, rokiem i kwotami."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        if rodzaj == "dziecko":
            pit36_ulgi.dodaj_dziecko(conn, rok, **dane)  # type: ignore[arg-type]
        elif rodzaj == "ikze":
            pit36_ulgi.dodaj_wplate_ikze(conn, rok, **dane)  # type: ignore[arg-type]
        elif rodzaj == "darowizna":
            pit36_ulgi.dodaj_darowizne(conn, rok, **dane)  # type: ignore[arg-type]
        elif rodzaj == "internet":
            pit36_ulgi.ustaw_internet(conn, rok, **dane)  # type: ignore[arg-type]
        else:
            raise PodatkiError(
                f"Nieznany rodzaj ulgi {rodzaj!r}: {', '.join(RODZAJE_ULG_PIT36)}.",
                kod="podatki.pit36_ulgi_dane",
            )
        dziennik.zapisz(
            conn,
            operacja="ulga_pit36_dodana",
            encja="zeznanie_pit36_ulga",
            dane_po=_szczegoly_ulgi_do_dziennika(rok, rodzaj, dane),
        )


def usun_ulge_pit36(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    rodzaj: str,
    id_wpisu: int | None = None,
    *,
    kontekst: Kontekst,
) -> None:
    """Usuwa wpis ulgi za `rok`. Internet ma jeden wiersz za rok, więc bez numeru.
    Dziennik (`ulga_pit36_usunieta`) dostaje to, co zostało skasowane, czytane przed usunięciem."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        przed = _wpis_ulgi_przed_usunieciem(pit36_ulgi.wczytaj(conn, rok), rodzaj, id_wpisu)
        if rodzaj == "dziecko" and id_wpisu is not None:
            pit36_ulgi.usun_dziecko(conn, rok, id_wpisu)
        elif rodzaj == "ikze" and id_wpisu is not None:
            pit36_ulgi.usun_wplate_ikze(conn, rok, id_wpisu)
        elif rodzaj == "darowizna" and id_wpisu is not None:
            pit36_ulgi.usun_darowizne(conn, rok, id_wpisu)
        elif rodzaj == "internet" and id_wpisu is None:
            pit36_ulgi.usun_internet(conn, rok)
        else:
            raise PodatkiError(
                f"Usunięcie ulgi {rodzaj!r} wymaga numeru wpisu z `pokaz` (internet: bez numeru).",
                kod="podatki.pit36_ulgi_dane",
            )
        dziennik.zapisz(
            conn,
            operacja="ulga_pit36_usunieta",
            encja="zeznanie_pit36_ulga",
            encja_id=id_wpisu,
            dane_przed={"rok": str(rok), "rodzaj": rodzaj, **przed},
        )


def _identyfikator_malzonka(tekst: str) -> tuple[str, str]:
    """NIP (10 cyfr) albo PESEL (11 cyfr) małżonka z poprawną sumą kontrolną. Długość wskazuje
    rodzaj, bo oba numery mają inną liczbę cyfr, a suma kontrolna łapie literówkę. Komunikat bez
    wartości: to dana osobowa, a idzie na ekran."""
    if tekst.isascii() and tekst.isdigit():
        if len(tekst) == 11 and _suma_kontrolna_pesel_ok(tekst):
            return tekst, "pesel"
        if len(tekst) == 10 and nip_core.suma_kontrolna_ok(tekst):
            return tekst, "nip"
    raise NieprawidloweDaneError(
        "Identyfikator małżonka: NIP (10 cyfr) albo PESEL (11 cyfr) z poprawną sumą kontrolną.",
        kod="podatki.pit36_malzonek_identyfikator",
    )


def _suma_kontrolna_pesel_ok(pesel: str) -> bool:
    wagi = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)
    kontrolna = (10 - sum(int(c) * w for c, w in zip(pesel, wagi)) % 10) % 10
    return kontrolna == int(pesel[10])


_CYFRY = "0123456789"


def _sprawdz_dane_pit36(adres: pit36_xml.AdresPolski, malzonek: pit36_xml.DaneMalzonkaP36 | None) -> None:
    """Odmowa z nazwą pola przed zapisem. Tabela `zeznanie_pit36_dane` pilnuje tylko kształtu, więc
    zły kod albo ujemna kwota wyszłaby jako surowy `IntegrityError`, a nie jako komunikat dla człowieka.
    Wartości nie wpisuje się do komunikatu: to dane osobowe."""
    kod = adres.kod_pocztowy
    if not (len(kod) == 6 and kod[2] == "-" and all(c in _CYFRY for c in kod[:2] + kod[3:])):
        raise NieprawidloweDaneError(
            "Kod pocztowy wpisz w formacie 00-000, z myślnikiem.", kod="podatki.pit36_kod_pocztowy"
        )
    if malzonek is None:
        return
    kwoty = (
        ("przychodów", malzonek.przychod),
        ("kosztów uzyskania", malzonek.koszty),
        ("zaliczki pobranej", malzonek.zaliczka_pobrana),
        ("składek na ubezpieczenia społeczne", malzonek.skladki_spoleczne),
    )
    for nazwa, kwota in kwoty:
        if kwota is None:
            continue
        if kwota < 0:
            raise NieprawidloweDaneError(
                f"Kwota {nazwa} małżonka nie może być ujemna.", kod="podatki.pit36_malzonek_kwota"
            )
        if kwota != kwota.quantize(Decimal("0.01")):
            raise NieprawidloweDaneError(
                f"Kwota {nazwa} małżonka ma więcej niż dwa miejsca po przecinku.",
                kod="podatki.pit36_malzonek_kwota",
            )
    if malzonek.koszty > malzonek.przychod:
        raise NieprawidloweDaneError(
            "Koszty uzyskania małżonka nie mogą być większe niż jego przychód ze stosunku pracy.",
            kod="podatki.pit36_malzonek_koszty",
        )


def _sprawdz_sposob_malzonka(sposob: str) -> None:
    """Sposób zaliczek małżonka to jedna z form z `zaliczki_sposob`: kwartalne idzie do P_53, uproszczone do
    P_55, miesięczne nie ma pozycji. Inną wartość odmawia tu, przed zapisem, a nie baza przy wstawieniu."""
    if sposob not in zaliczki_sposob.SPOSOBY:
        raise NieprawidloweDaneError(
            "Sposób wpłacania zaliczek małżonka: miesieczne, kwartalne albo uproszczone.",
            kod="podatki.pit36_malzonek_sposob",
        )


def _sprawdz_malzonka_osobno(osobno: pit36_xml.DochodMalzonkaOsobnoP36) -> None:
    """Kwoty małżonka rozliczającego się osobno: nieujemne, z najwyżej dwoma miejscami po przecinku. Strata
    małżonka (składki ponad dochód) to odmowa przy wyliczeniu zeznania, tak jak dla wspólnego rozliczenia."""
    kwoty = (
        ("dochodu", osobno.dochod),
        ("składek na ubezpieczenia społeczne", osobno.skladki_spoleczne),
    )
    for nazwa, kwota in kwoty:
        if kwota < 0:
            raise NieprawidloweDaneError(
                f"Kwota {nazwa} małżonka rozliczającego się osobno nie może być ujemna.",
                kod="podatki.pit36_malzonek_osobno_kwota",
            )
        if kwota != kwota.quantize(Decimal("0.01")):
            raise NieprawidloweDaneError(
                f"Kwota {nazwa} małżonka rozliczającego się osobno ma więcej niż dwa miejsca po przecinku.",
                kod="podatki.pit36_malzonek_osobno_kwota",
            )


def _rozni_sie(tekst: str, zapisana: Decimal | None) -> bool:
    """Pole formularza różni się od zapisanej kwoty. Pusty tekst to bez zmiany, więc się nie różni."""
    if not tekst:
        return False
    return zapisana is None or parsuj_kwote(tekst) != zapisana


def _rozliczenie_z_napisow(
    conn: sqlite3.Connection,
    rok: int,
    *,
    stan_cywilny: str,
    malzonek_osobno_dochod: str,
    malzonek_osobno_skladki_spoleczne: str,
    usun_malzonka_osobno: str,
) -> tuple[str | None, pit36_xml.DochodMalzonkaOsobnoP36 | None]:
    """Stan cywilny i dochód małżonka osobno z napisów formularza. Pusty napis zostawia wartość zapisaną
    za rok (tak jak sposób zaliczek małżonka), a niepusty `usun_malzonka_osobno` kasuje dochód osobno."""
    zapisany_stan, zapisany_osobno = pit36_dane.zapisany_rozliczenie(conn, rok)
    stan_tekst = stan_cywilny.strip()
    if stan_tekst and stan_tekst not in pit36_xml.STANY_CYWILNE:
        raise NieprawidloweDaneError(
            "Stan cywilny: malzenstwo_caly_rok, slub_w_trakcie_roku albo inny.",
            kod="podatki.pit36_stan_cywilny",
        )
    stan = stan_tekst or zapisany_stan
    dochod_tekst = malzonek_osobno_dochod.strip()
    skladki_tekst = malzonek_osobno_skladki_spoleczne.strip()
    if usun_malzonka_osobno.strip():
        # Okno i strona pokazują zapisane kwoty w polach, więc pole równe zapisanej kwocie nie jest nowym wpisem
        # i nie odmawia. Zmieniona kwota razem z usunięciem to sprzeczność: zostaje odmowa.
        dochod_zapisany = None if zapisany_osobno is None else zapisany_osobno.dochod
        skladki_zapisane = None if zapisany_osobno is None else zapisany_osobno.skladki_spoleczne
        if _rozni_sie(dochod_tekst, dochod_zapisany) or _rozni_sie(skladki_tekst, skladki_zapisane):
            raise NieprawidloweDaneError(
                "Dochód małżonka osobno wpisano razem z jego usunięciem, a kwota różni się od zapisanej. Zostaw jedno.",
                kod="podatki.pit36_malzonek_osobno_niepelny",
            )
        return stan, None
    if not dochod_tekst and not skladki_tekst:
        return stan, zapisany_osobno
    if not (dochod_tekst and skladki_tekst):
        raise NieprawidloweDaneError(
            "Dochód i składki małżonka rozliczającego się osobno wpisz razem: oba pola są potrzebne.",
            kod="podatki.pit36_malzonek_osobno_niepelny",
        )
    osobno = pit36_xml.DochodMalzonkaOsobnoP36(
        dochod=parsuj_kwote(dochod_tekst),
        skladki_spoleczne=parsuj_kwote(skladki_tekst),
    )
    _sprawdz_malzonka_osobno(osobno)
    return stan, osobno


#: Pola zeznania PIT-36, których dziennik nie bierze: identyfikator (PESEL albo NIP), imię, nazwisko i datę
#: urodzenia małżonka. Zasada jak w `_DANE_OSOB_W_ULGACH`: dane osób zostają w tabelach, dziennik ma adres i kwoty.
_DANE_OSOB_W_PIT36 = frozenset(
    {"malzonek_nip", "malzonek_imie", "malzonek_nazwisko", "malzonek_data_urodzenia"}
)

#: Pola adresu zamieszkania w zeznaniu PIT-36. Dziennik ich nie bierze: adres zostaje w tabeli zeznania, a ślad mówi
#: tylko, czy się zmienił (`adres_zmieniony`), tak jak przy małżonku.
_POLA_ADRESU_PIT36 = frozenset(
    {"wojewodztwo", "powiat", "gmina", "miejscowosc", "kod_pocztowy", "ulica", "nr_domu", "nr_lokalu"}
)


def _do_dziennika_pit36(pola: dict[str, str]) -> dict[str, str]:
    """Pola zeznania do dziennika: bez danych osób i bez adresu (zob. `_DANE_OSOB_W_PIT36`, `_POLA_ADRESU_PIT36`).
    Znacznik `malzonek` (`jest` albo `brak`) mówi, czy małżonek jest wpisany; pusty stan to pusty wpis."""
    if not pola:
        return {}
    bez_danych = {k: v for k, v in pola.items() if k not in _DANE_OSOB_W_PIT36 | _POLA_ADRESU_PIT36}
    bez_danych["malzonek"] = "jest" if "malzonek_przychod" in pola else "brak"
    return bez_danych


def _zapisz_dziennik_pit36(
    conn: sqlite3.Connection, rok: int, przed: dict[str, str], po: dict[str, str]
) -> None:
    """Ślad zmiany zeznania PIT-36 za `rok`. Wołane po obu zapisach w tej samej transakcji, więc w dzienniku
    jest stan cywilny i kwoty małżonka osobno. `malzonek_zmieniony` (`tak`) w `dane_po` znaczy, że małżonek
    był wpisany przed i po zmianie, a jego dane osobowe (bez wpisu do dziennika) się różnią."""
    obecny = "malzonek_przychod" in przed and "malzonek_przychod" in po
    zmieniony = obecny and any(przed.get(k) != po.get(k) for k in _DANE_OSOB_W_PIT36)
    dane_po = _do_dziennika_pit36(po)
    if zmieniony:
        dane_po["malzonek_zmieniony"] = "tak"
    # Adres jest w zeznaniu, nie w dzienniku: ślad mówi tylko, czy się zmienił. Przy pierwszym zapisie nie ma czego
    # porównywać, więc znacznika nie ma.
    if przed:
        adres_zmieniony = any(przed.get(k) != po.get(k) for k in _POLA_ADRESU_PIT36)
        dane_po["adres_zmieniony"] = "tak" if adres_zmieniony else "nie"
    dziennik.zapisz(
        conn,
        operacja="dane_pit36_zapisane",
        encja="zeznanie_pit36_dane",
        encja_id=rok,
        dane_przed=_do_dziennika_pit36(przed) or None,
        dane_po=dane_po or None,
    )


def zapisz_dane_pit36(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    adres: pit36_xml.AdresPolski,
    malzonek: pit36_xml.DaneMalzonkaP36 | None,
) -> None:
    """Wpisuje adres i małżonka do zeznania za `rok` (migracja 0120). Kwoty
    małżonka w groszach, zaliczka pobrana w pełnych złotych; grosze w zaliczce to
    odmowa, bo pozycja wzoru jest w pełnych złotych. Dane są zeznania osoby fizycznej,
    więc spółka dostaje odmowę przed zapisem (`wymagaj_kpir`). Ślad w dzienniku pisze
    `zapisz_dane_pit36_z_napisow`, bo to ono zapisuje też stan cywilny i kwoty osobno."""
    uslugi_kpir.wymagaj_kpir(cfg)
    _sprawdz_dane_pit36(adres, malzonek)
    if malzonek is not None and malzonek.zaliczka_pobrana != malzonek.zaliczka_pobrana.quantize(Decimal("1")):
        raise PodatkiError(
            f"Zaliczka pobrana przez płatnika małżonka ({malzonek.zaliczka_pobrana} zł) ma grosze, "
            "a pozycja zeznania jest w pełnych złotych. Wpisz kwotę z PIT-11 w pełnych złotach.",
            kod="podatki.zeznanie_nieobslugiwane",
        )
    if malzonek is not None and malzonek.sposob_zaliczek is not None:
        _sprawdz_sposob_malzonka(malzonek.sposob_zaliczek)
    with transakcja(conn):
        pit36_dane.zapisz(conn, rok, pit36_dane.DanePitZeznania(adres=adres, malzonek=malzonek))


def zapisz_dane_pit36_z_napisow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    kontekst: Kontekst,
    wojewodztwo: str,
    powiat: str,
    gmina: str,
    miejscowosc: str,
    kod_pocztowy: str,
    nr_domu: str,
    ulica: str = "",
    nr_lokalu: str = "",
    malzonek_nip: str = "",
    malzonek_imie: str = "",
    malzonek_nazwisko: str = "",
    malzonek_data_urodzenia: str = "",
    malzonek_przychod: str = "",
    malzonek_koszty: str = "",
    malzonek_zaliczka: str = "",
    malzonek_skladki_spoleczne: str = "",
    malzonek_sposob_zaliczek: str = "",
    stan_cywilny: str = "",
    malzonek_osobno_dochod: str = "",
    malzonek_osobno_skladki_spoleczne: str = "",
    usun_malzonka_osobno: str = "",
) -> None:
    """Dane zeznania PIT-36 z napisów formularza: okno, strona i CLI
    `podatki pit36-dane ustaw` wołają tę samą funkcję.

    Adres: pola poza ulicą i numerem lokalu są wymagane, pusty to odmowa z ich
    nazwami. Małżonek: albo wszystkie osiem pól, albo żadne (rozliczenie
    indywidualne). Sposób zaliczek małżonka jest dziewiąty i opcjonalny: pusty zostawia wartość zapisaną
    za rok, a bez danych małżonka podany sposób to odmowa. Część pól to odmowa, bo pozycje wspólnego rozliczenia nie
    mają wtedy pełnych danych. Kwoty przechodzą przez `parsuj_kwote`; grosze
    w zaliczce odrzuca `zapisz_dane_pit36`."""
    adres_wymagany = {
        "województwo": wojewodztwo,
        "powiat": powiat,
        "gmina": gmina,
        "miejscowość": miejscowosc,
        "kod pocztowy": kod_pocztowy,
        "nr domu": nr_domu,
    }
    brak_adresu = [nazwa for nazwa, wartosc in adres_wymagany.items() if not wartosc.strip()]
    if brak_adresu:
        raise NieprawidloweDaneError(
            "Uzupełnij adres zamieszkania: " + ", ".join(brak_adresu) + ".",
            kod="podatki.pit36_adres_niepelny",
        )
    pola_malzonka = (
        malzonek_nip,
        malzonek_imie,
        malzonek_nazwisko,
        malzonek_data_urodzenia,
        malzonek_przychod,
        malzonek_koszty,
        malzonek_zaliczka,
        malzonek_skladki_spoleczne,
    )
    malzonek: pit36_xml.DaneMalzonkaP36 | None = None
    if any(pole.strip() for pole in pola_malzonka):
        if not all(pole.strip() for pole in pola_malzonka):
            raise NieprawidloweDaneError(
                "Dane małżonka są w komplecie (NIP, imię, nazwisko, data urodzenia, przychód, "
                "koszty, zaliczka pobrana, składki społeczne) albo wcale. Brakuje części pól.",
                kod="podatki.pit36_malzonek_niepelny",
            )
        try:
            data_urodzenia = date.fromisoformat(malzonek_data_urodzenia.strip())
        except ValueError:
            # Bez wartości w komunikacie: to dana osobowa.
            raise NieprawidloweDaneError(
                "Data urodzenia małżonka: wpisz datę w formacie RRRR-MM-DD.",
                kod="podatki.pit36_malzonek_data",
            ) from None
        sposob: str | None = malzonek_sposob_zaliczek.strip()
        if sposob:
            _sprawdz_sposob_malzonka(sposob)
        else:
            # Brak wpisu w formularzu nie zmienia zapisanej formy. Gdy żadnej nie ma, zeznanie odmówi przy XML.
            sposob = pit36_dane.zapisany_sposob_malzonka(conn, rok)
        identyfikator, rodzaj_identyfikatora = _identyfikator_malzonka(malzonek_nip.strip())
        malzonek = pit36_xml.DaneMalzonkaP36(
            identyfikator=identyfikator,
            rodzaj_identyfikatora=rodzaj_identyfikatora,
            imie=malzonek_imie.strip(),
            nazwisko=malzonek_nazwisko.strip(),
            data_urodzenia=data_urodzenia,
            przychod=parsuj_kwote(malzonek_przychod),
            koszty=parsuj_kwote(malzonek_koszty),
            zaliczka_pobrana=parsuj_kwote(malzonek_zaliczka),
            skladki_spoleczne=parsuj_kwote(malzonek_skladki_spoleczne),
            sposob_zaliczek=sposob,
        )
    else:
        # Lista sposobu zaliczek pokazuje zapisaną wartość, więc po wyczyszczeniu pól małżonka wraca ona w formularzu.
        # Ta sama wartość to rozliczenie indywidualne (wszystkie pola puste), a inna bez danych małżonka to odmowa.
        sposob_bez_malzonka = malzonek_sposob_zaliczek.strip()
        if sposob_bez_malzonka and sposob_bez_malzonka != pit36_dane.zapisany_sposob_malzonka(conn, rok):
            raise NieprawidloweDaneError(
                "Sposób wpłacania zaliczek małżonka podano bez danych małżonka. Wpisz dane małżonka albo zostaw pole puste.",
                kod="podatki.pit36_malzonek_niepelny",
            )
    adres = pit36_xml.AdresPolski(
        wojewodztwo=wojewodztwo.strip(),
        powiat=powiat.strip(),
        gmina=gmina.strip(),
        miejscowosc=miejscowosc.strip(),
        kod_pocztowy=kod_pocztowy.strip(),
        nr_domu=nr_domu.strip(),
        ulica=ulica.strip() or None,
        nr_lokalu=nr_lokalu.strip() or None,
    )
    uslugi_kpir.wymagaj_kpir(cfg)
    stan, osobno = _rozliczenie_z_napisow(
        conn,
        rok,
        stan_cywilny=stan_cywilny,
        malzonek_osobno_dochod=malzonek_osobno_dochod,
        malzonek_osobno_skladki_spoleczne=malzonek_osobno_skladki_spoleczne,
        usun_malzonka_osobno=usun_malzonka_osobno,
    )
    # Zapis idzie w jednej operacji z kopertą polecenia: wpis w dzienniku dostaje `command_id`, `source` i `reason`,
    # a kontrola zgodności podmiotu działa tak samo jak przy innych zapisach.
    with operacja(conn, kontekst), transakcja(conn):
        przed = _pola_zapisanych_pit36(conn, rok)
        zapisz_dane_pit36(cfg, conn, rok, adres=adres, malzonek=malzonek)
        pit36_dane.zapisz_rozliczenie(conn, rok, stan_cywilny=stan, malzonek_osobno=osobno)
        _zapisz_dziennik_pit36(conn, rok, przed, _pola_zapisanych_pit36(conn, rok))


def opis_dane_pit36(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> str:
    """Adres i małżonek zeznania PIT-36 za `rok` jako tekst. Ten sam tekst wypisuje
    CLI `podatki pit36-dane pokaz`, a okno i strona pokazują go przy formularzu."""
    uslugi_kpir.wymagaj_kpir(cfg)
    dane = pit36_dane.wczytaj(conn, rok)
    a = dane.adres
    linie = [
        f"Adres: {a.wojewodztwo}, pow. {a.powiat}, gm. {a.gmina}, {a.miejscowosc}, "
        f"{a.kod_pocztowy}, ul. {a.ulica or '-'} {a.nr_domu}/{a.nr_lokalu or '-'}"
    ]
    if dane.malzonek is None:
        linie.append("Rozliczenie indywidualne.")
    else:
        m = dane.malzonek
        linie.append(
            f"Małżonek: {'PESEL' if m.rodzaj_identyfikatora == 'pesel' else 'NIP'} {m.identyfikator}, przychód {m.przychod} zł, koszty {m.koszty} zł, "
            f"zaliczka pobrana {m.zaliczka_pobrana} zł, składki społeczne "
            f"{'brak wpisu' if m.skladki_spoleczne is None else str(m.skladki_spoleczne) + ' zł'}, "
            f"sposób zaliczek {m.sposob_zaliczek or 'brak wpisu'}"
        )
    linie.append(f"Stan cywilny: {dane.stan_cywilny or 'brak wpisu'}.")
    if dane.malzonek_osobno is not None:
        linie.append(
            f"Małżonek rozliczający się osobno: dochód {dane.malzonek_osobno.dochod} zł, "
            f"składki społeczne {dane.malzonek_osobno.skladki_spoleczne} zł."
        )
    return "\n".join(linie)


def pola_danych_pit36(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> dict[str, str]:
    """Zapisane dane zeznania za `rok` pod nazwami pól `zapisz_dane_pit36_z_napisow`; bez wiersza pusto.
    Okno i strona otwierają formularz z tych wartości, więc zapis samego adresu nie kasuje małżonka."""
    uslugi_kpir.wymagaj_kpir(cfg)
    return _pola_zapisanych_pit36(conn, rok)


def _pola_zapisanych_pit36(conn: sqlite3.Connection, rok: int) -> dict[str, str]:
    if conn.execute("SELECT 1 FROM zeznanie_pit36_dane WHERE rok = ?", (rok,)).fetchone() is None:
        return {}
    dane = pit36_dane.wczytaj(conn, rok)
    a, m = dane.adres, dane.malzonek
    pola: dict[str, str] = {
        "wojewodztwo": a.wojewodztwo,
        "powiat": a.powiat,
        "gmina": a.gmina,
        "miejscowosc": a.miejscowosc,
        "kod_pocztowy": a.kod_pocztowy,
        "ulica": a.ulica or "",
        "nr_domu": a.nr_domu,
        "nr_lokalu": a.nr_lokalu or "",
    }
    if m is not None:
        pola |= {
            "malzonek_nip": m.identyfikator,
            "malzonek_imie": m.imie,
            "malzonek_nazwisko": m.nazwisko,
            "malzonek_data_urodzenia": m.data_urodzenia.isoformat(),
            "malzonek_przychod": f"{m.przychod:.2f}".replace(".", ","),
            "malzonek_koszty": f"{m.koszty:.2f}".replace(".", ","),
            "malzonek_zaliczka": f"{m.zaliczka_pobrana:.0f}",
            "malzonek_skladki_spoleczne": ""
            if m.skladki_spoleczne is None
            else f"{m.skladki_spoleczne:.2f}".replace(".", ","),
            "malzonek_sposob_zaliczek": m.sposob_zaliczek or "",
        }
    pola["stan_cywilny"] = dane.stan_cywilny or ""
    if dane.malzonek_osobno is not None:
        pola["malzonek_osobno_dochod"] = f"{dane.malzonek_osobno.dochod:.2f}".replace(".", ",")
        pola["malzonek_osobno_skladki_spoleczne"] = (
            f"{dane.malzonek_osobno.skladki_spoleczne:.2f}".replace(".", ",")
        )
    return pola


def wydruk_zeznania_pit36(wynik: ZeznaniePit36Xml) -> str:
    """Jedyny wydruk zapisanego zeznania PIT-36: kwoty z pozycji wzoru, dodatkowy zwrot, uzasadnienie
    korekty, ścieżka i skrót. CLI `podatki pit36-xml` wypisuje go wprost, okno i strona przez
    `klienci.polecenia.wydruk_kontrolny_xml_pit36`, więc wszystkie trzy pokazują ten sam tekst."""
    linie = [
        f"Zeznanie PIT-36(32) za {wynik.rok}, sposób rozliczenia (poz. 6): {wynik.sposob_rozliczenia}",
        f"Podatek należny (poz. 306): {wynik.podatek_nalezny} zł",
        f"Załącznik PIT/O: {'tak (poz. 525)' if wynik.zalacznik_pit_o else 'nie'}",
    ]
    if wynik.cel_zlozenia == 2:
        linie.insert(1, "Korekta zeznania (CelZlozenia 2), plik obok złożonego zeznania pierwotnego.")
    if wynik.dodatkowy_zwrot:
        linie.append(f"Dodatkowy zwrot z ulgi na dzieci (poz. 418): {wynik.dodatkowy_zwrot} zł")
    if wynik.podatek_do_zaplaty:
        linie.append(f"Do zapłaty (poz. 433, 434 po zwrocie): {wynik.podatek_do_zaplaty} zł")
    if wynik.nadplata:
        linie.append(f"Nadpłata (poz. 435): {wynik.nadplata} zł")
    if wynik.uzasadnienie is not None:
        linie.append(
            "Uzasadnienie korekty (art. 81 § 2b OP). Schemat PIT-36 nie ma załącznika ORD-ZU, "
            "więc dołącz je do zeznania na piśmie:"
        )
        linie.append(wynik.uzasadnienie)
    linie.append(f"Plik: {wynik.sciezka}")
    linie.append(f"SHA-256: {wynik.sha256}")
    return "\n".join(linie)
