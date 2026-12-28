"""Wyliczenie zaliczki PIT-36L i danych do DRA narastająco od początku
roku, czytane WPROST z tabeli `kpir_wpis`: `podatki`
jest czystym konsumentem zamkniętych danych KPIR, niczego nie księguje.

Czyta tabelę SQL bezpośrednio (ten sam wzorzec, jakim `kpir.model` czyta
`faktura_zakupu` bez importu modułu `ksef`) zamiast importować moduł
`kpir`, żeby nie odwrócić zadeklarowanego kierunku zależności
`podatki -> kpir`.

Metoda: zaliczka na PIT liniowy liczy się NARASTAJĄCO od stycznia roku
podatkowego (art. 44 ust. 3f ustawy o PIT; w roku rozpoczęcia
działalności — od miesiąca rozpoczęcia) — więc żeby policzyć zaliczkę
bieżącego miesiąca, program przelicza WSZYSTKIE miesiące roku od
początku co do jednego, przy każdym wywołaniu, wprost z surowej księgi.
Start wcześniejszy niż styczeń roku miesiąca docelowego jest
przycinany do tego stycznia (`wylicz_narastajaco`). Żadnych
zapisanych "zaliczek zapłaconych wcześniej" w osobnej tabeli — to
uniknięcie rozjazdu między stanem zapisanym a księgą (gdyby ktoś
skorygował wcześniejszy miesiąc stornem, przeliczenie narastające i tak
weźmie aktualny stan księgi).

WAŻNE: pętla przechodzi PEŁEN zakres kalendarzowy miesięcy (nie tylko
miesiące z wpisami w KPIR) — składka zdrowotna, MINIMUM (432,54 zł),
należy się co miesiąc działalności niezależnie od tego, czy był
jakikolwiek przychód czy koszt (lipiec
i sierpień 2026 mają zerową sprzedaż, ale minimum zdrowotne i tak
obowiązuje). Pominięcie miesiąca bez wpisów zaniżyłoby składkę
narastająco.

DRUGA RZECZ DO NIEPOMYLENIA, i to jest osobna oś od powyższej: składka
zdrowotna za dany miesiąc liczy się od dochodu miesiąca BEZPOŚREDNIO
POPRZEDZAJĄCEGO (art. 81 ust. 2c ustawy o świadczeniach opieki
zdrowotnej), a zaliczka na PIT — od dochodu narastająco tego samego
miesiąca. Te dwie daniny mają w tym samym wierszu tabeli różne okresy
źródłowe. Wcześniej program liczył składkę od dochodu TEGO SAMEGO
miesiąca; przy zerowej sprzedaży lipca i sierpnia 2026 obie reguły dają
to samo minimum, więc żadna zapłacona kwota nie była z tego powodu zła —
rozjazd zaczynał się od składki za wrzesień. Pierwszy miesiąc
działalności nie ma poprzednika w księdze, więc jego podstawa jest
zerowa i składka wychodzi z minimum — tak samo jak liczy to ZUS."""

from __future__ import annotations

from eliczydlo.bledy import PodatkiError
import sqlite3
import textwrap
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.core.kwoty import formatuj_kwote

from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import remanent_miesieczny as kpir_remanent_miesieczny
from eliczydlo.podatki import kody_tytulu as podatki_kody_tytulu
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import obliczenia, rejestr_regul, straty, stawki, wplaty
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import zaliczki_sposob
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import skladki_spoleczne as podatki_skladki_spoleczne

#: Składka zdrowotna liczona przez ten moduł jest składką NALEŻNĄ za dany
#: miesiąc, ale odliczenie składek społecznych od dochodu idzie z ewidencji
#: wpłat (`podatki wplata`), nie z kwoty należnej. Program nie pobiera salda
#: z PUE, więc wpłatę trzeba wpisać ręcznie.
#:
#: To ma znaczenie w pieniądzach: od podstawy zaliczki na PIT-36L i od
#: podstawy składki zdrowotnej odlicza się WYŁĄCZNIE składkę faktycznie
#: zapłaconą (art. 30c ust. 2 ustawy o PIT; art. 81 ust. 2c pkt 2 i 4 ustawy
#: o świadczeniach). Jeżeli składka nie została zapłacona, a dochód jest
#: dodatni, odliczenie z tego wydruku jest zawyżone, a zaliczka i składka
#: zaniżone.
#:
#: Napis jest wspólny dla wydruku miesięcznego i dla ekranu Podatki
#: (`uslugi.podatki.DaneZaliczki.zastrzezenie_skladka_zdrowotna`), żeby
#: ostrzeżenie nie rozjechało się między powłokami.
ZASTRZEZENIE_SKLADKA_NALEZNA_NIE_ZAPLACONA = (
    "Odliczenie liczone jest z ewidencji wpłat, nie ze "
    "składki należnej — odliczyć wolno wyłącznie składkę faktycznie "
    "zapłaconą (art. 30c ust. 2 ustawy o PIT), a liczy się DZIEŃ obciążenia "
    "rachunku: składka za grudzień zapłacona w styczniu odlicza się dopiero "
    "w roku następnym. Program zna wyłącznie wpłaty wpisane do ewidencji — "
    "nie pobiera salda z PUE ZUS. Wpłata niewpisana zaniża odliczenie i "
    "zawyża zaliczkę do wpłaty; wpisz ją i przelicz ponownie."
)

#: Ta sama zasada dla zaliczek, ale z INNĄ regułą przypisania do roku, i to
#: jest tu rzecz do niepomylenia: zaliczka za grudzień jest płatna do 20
#: stycznia roku następnego i mimo to należy do rozliczenia roku, którego
#: dotyczy. Dlatego zaliczki sumuje się po OKRESIE, a składkę zdrowotną po
#: dniu przelewu (patrz `wplaty.suma_zaplacona_za_okresy_do`).
ZASTRZEZENIE_ZALICZKI_NALEZNE_NIE_ZAPLACONE = (
    "Zaliczki zapłacone pochodzą z tej samej ewidencji, ale przypisywane są "
    "do OKRESU, za który je wpłacono, a nie do dnia przelewu — zaliczka za "
    "grudzień płatna do 20 stycznia należy do rozliczenia roku, którego "
    "dotyczy. Zaległość z wcześniejszych miesięcy jest wykazana osobno i "
    "reguluje się ją osobnym przelewem, wraz z odsetkami liczonymi od jej "
    "własnego terminu — dopłacenie jej razem z bieżącą zaliczką nie cofa "
    "odsetek."
)


@dataclass(frozen=True)
class WynikMiesiaca:
    miesiac: str
    przychod: Decimal
    koszty: Decimal
    dochod: Decimal
    skladka_zdrowotna: Decimal
    przychod_narastajaco: Decimal
    koszty_narastajaco: Decimal
    dochod_narastajaco: Decimal
    #: Dochód narastająco PO odliczeniu straty z lat ubiegłych za ten rok: podstawa zaliczki i próg
    #: skali (art. 27 ust. 1 ustawy o PIT, art. 9 ust. 3). Mniejszy od `dochod_narastajaco`, gdy strata jest odliczona.
    dochod_po_stracie_narastajaco: Decimal
    #: Suma składek NALEŻNYCH od `miesiac_startowy` do `miesiac`, nie
    #: suma wpłat — patrz ZASTRZEZENIE_SKLADKA_NALEZNA_NIE_ZAPLACONA.
    skladka_zdrowotna_narastajaco: Decimal
    zaliczka_narastajaco: Decimal
    zaliczka_biezaca: Decimal
    #: Suma zaliczek NALEŻNYCH za miesiące przed `miesiac` (art. 44 ust. 3f
    #: ustawy o PIT). Każda zaliczka miesięczna jest nieujemna, więc miesiąc
    #: ze stratą nie zmniejsza tej sumy poniżej zera: nadpłata z niego zostaje
    #: w sumie i obniża zaliczki kolejnych miesięcy.
    zaliczki_nalezne_wczesniej: Decimal
    #: Składka zdrowotna FAKTYCZNIE zapłacona (rejestr `podatki.wplaty`),
    #: liczona KASOWO: dzień obciążenia rachunku w tym roku podatkowym, nie
    #: później niż koniec `miesiac`. To ta wielkość — a nie należna —
    #: wchodzi do odliczenia od podstawy zaliczki (art. 30c ust. 2 ustawy
    #: o PIT). Pusty rejestr znaczy 0,00 zł i tak jest liczone.
    skladka_zdrowotna_zaplacona_narastajaco: Decimal
    #: Zaliczki FAKTYCZNIE zapłacone ZA okresy od stycznia do `miesiac`.
    #: Tu — inaczej niż przy składce — liczy się okres, nie dzień przelewu:
    #: zaliczka za grudzień płatna do 20 stycznia należy do rozliczenia
    #: roku, którego dotyczy (patrz `wplaty.suma_zaplacona_za_okresy_do`).
    zaliczki_zaplacone_narastajaco: Decimal
    #: Ile składki zdrowotnej jest już WYMAGALNE i niezapłacone: należna za
    #: okresy do miesiąca poprzedzającego `miesiac` minus zapłacona za te
    #: okresy. Składka za sam `miesiac` jeszcze się nie liczy — termin
    #: przypada 20. dnia miesiąca następnego.
    zaleglosc_skladki_zdrowotnej: Decimal
    #: To samo dla zaliczek na PIT-36L.
    zaleglosc_zaliczek: Decimal
    #: Miesiąc, z którego wzięty jest dochód będący podstawą składki
    #: zdrowotnej za `miesiac` — czyli miesiąc bezpośrednio poprzedzający
    #: (art. 81 ust. 2c). Niesiony jawnie, bo bez niego wydruk pokazuje
    #: kwotę, której czytelnik nie umie odtworzyć z żadnej innej liczby w
    #: tej samej tabeli: dochód `miesiac` do składki NIE wchodzi.
    miesiac_podstawy_skladki: str
    #: Dochód tego miesiąca. Zero dla pierwszego miesiąca działalności —
    #: poprzednika nie ma w księdze, więc składka wychodzi z minimum.
    dochod_podstawy_skladki: Decimal
    #: Składki społeczne z działalności odliczone w dochodzie TEGO
    #: miesiąca — wyliczone z kartoteki ubezpieczeń przez `podatki
    #: .skladki_spoleczne.tryb_skladek_w_miesiacu` (kod tytułu okresu +
    #: rejestr reguł), nie stała z modułu stawek. Odliczenie PIT = suma
    #: emerytalne + rentowe + chorobowe + wypadkowa (art. 26 ust. 1 pkt 2
    #: lit. a ustawy o PIT, t.j. Dz.U. 2026 poz. 592: „zapłaconych
    #: w roku podatkowym bezpośrednio na własne ubezpieczenia emerytalne,
    #: rentowe, chorobowe oraz wypadkowe”).
    skladki_spoleczne_miesiac: Decimal
    #: Kod tytułu ubezpieczenia rozstrzygający tryb składek za `miesiac`
    #: (05 10 / 05 40 / 05 70 / 05 90), w zapisie kanonicznym bazy (sześć cyfr).
    kod_tytulu_skladek: str
    #: Należności za miesiące przed `miesiac`, od najstarszego: (miesiąc, składka należna, zaliczka należna).
    #: Wydruk z nich wydziela część „do zapłaty w terminie” (termin każdego miesiąca jest inny), resztę pokazuje
    #: jako zaległość. Przy końcu działalności ostatnim wpisem jest składka miesiąca zakończenia.
    naleznosci_przed: tuple[tuple[str, Decimal, Decimal], ...] = ()
    #: Kwota za miesiąc wpisana ręcznie (pierwszy niepełny miesiąc, zob.
    #: `skladki_spoleczne.odliczenie_miesiaca`), a nie wyliczona z kartoteki.
    skladki_reczne: bool = False
    #: Wakacje składkowe za `miesiac` (art. 17a): składki z budżetu, odliczenie z działalności to zero.
    skladki_wakacje: bool = False

    @property
    def zaliczki_nalezne_narastajaco(self) -> Decimal:
        """Suma zaliczek należnych od początku roku do `miesiac` włącznie:
        to wielkość, którą zeznanie roczne wpisuje jako należne zaliczki.
        Właściwość, nie pole, żeby GUI nie dodawało dwóch `Decimal` samo
        (GUI podaje/odbiera napisy albo gotowe struktury, nigdy nie liczy)."""
        return self.zaliczki_nalezne_wczesniej + self.zaliczka_biezaca


def _zakres_miesiecy(od: str, do: str) -> list[str]:
    """Lista 'YYYY-MM' od `od` do `do` włącznie, chronologicznie."""
    rok_od, mies_od = (int(x) for x in od.split("-"))
    rok_do, mies_do = (int(x) for x in do.split("-"))
    if (rok_od, mies_od) > (rok_do, mies_do):
        raise ValueError(f"Zakres pusty lub odwrócony: {od} > {do}")
    wynik = []
    rok, mies = rok_od, mies_od
    while (rok, mies) <= (rok_do, mies_do):
        wynik.append(f"{rok:04d}-{mies:02d}")
        mies += 1
        if mies > 12:
            mies = 1
            rok += 1
    return wynik


def start_w_roku_docelowym(miesiac_startowy: str, miesiac_docelowy: str) -> str:
    """Początek okna zaliczki: nie wcześniej niż styczeń roku miesiąca
    docelowego. Zaliczka liniowca to różnica między podatkiem od dochodu
    „od początku roku” a sumą należnych zaliczek za poprzednie miesiące
    (art. 44 ust. 3f ustawy o PIT, t.j. Dz.U. 2026 poz. 592), więc dochód
    z lat wcześniejszych nie wchodzi do narastającej podstawy. Porównanie
    napisów 'YYYY-MM' jest chronologiczne."""
    return max(miesiac_startowy, f"{int(miesiac_docelowy[:4]):04d}-01")


def _miesiac_poprzedni(miesiac: str) -> str:
    """'YYYY-MM' miesiąca bezpośrednio poprzedzającego.

    Wyliczane arytmetyką na numerze miesiąca, nie odejmowaniem dni od
    daty — dla stycznia ma wyjść grudzień roku poprzedniego, a nie
    „31 dni wstecz", co przy różnej długości miesięcy trafia raz w ten
    sam miesiąc, raz w przedostatni."""
    rok, mies = (int(x) for x in miesiac.split("-"))
    return f"{rok - 1:04d}-12" if mies == 1 else f"{rok:04d}-{mies - 1:02d}"


def _suma_przychodu_miesiaca(conn: sqlite3.Connection, miesiac: str) -> Decimal:
    rows = conn.execute(
        "SELECT kol11_razem_przychod FROM kpir_wpis WHERE miesiac = ?", (miesiac,)
    ).fetchall()
    return sum((Decimal(r[0]) for r in rows), Decimal("0"))


def _suma_kosztow_miesiaca(conn: sqlite3.Connection, miesiac: str) -> Decimal:
    # Wynagrodzenie w naturze (tabela `wynagrodzenie_natura`) jest już w kol. 12, 13 albo 16, więc
    # koszt do dochodu odejmuje się tu, jak w `kpir.kolumny.koszty_do_dochodu` (objaśnienie 22 pkt 2
    # lit. b). Ten moduł czyta tabele SQL wprost, więc nie importuje `kpir`.
    rows = conn.execute(
        "SELECT k.kol12_zakup_towarow, k.kol13_koszty_uboczne_zakupu, k.kol16_razem_wydatki, "
        "COALESCE(n.kwota, '0') "
        "FROM kpir_wpis k LEFT JOIN wynagrodzenie_natura n ON n.kpir_wpis_id = k.id "
        "WHERE k.miesiac = ?",
        (miesiac,),
    ).fetchall()
    koszty = sum(
        (Decimal(r[0]) + Decimal(r[1]) + Decimal(r[2]) - Decimal(r[3]) for r in rows),
        Decimal("0"),
    )
    # Zmiana kosztu z korekty błędu rachunkowego do zamkniętego miesiąca wchodzi tu, bo zaliczka liczy
    # narastająco koszty miesięcy (migracja 0473).
    return koszty + kpir_model.suma_poprawy_kosztu(conn, miesiac, miesiac)


def dochod_miesiaca(
    conn: sqlite3.Connection, miesiac: str, *, odliczenie_spol_miesiac: Decimal
) -> Decimal:
    """Dochód ZA `miesiac` w definicji zaliczki: przychód kol. 11 minus koszty do dochodu, minus przyrost
    składek społecznych ZAPŁACONYCH w tym miesiącu (`odliczenie_spol_miesiac`), plus korekta remanentowa
    miesiąca (art. 44 ust. 2 ustawy o PIT). Jedyna definicja dochodu miesiąca: silnik zaliczki i oś
    podatków wołają tę funkcję, nie własną kopię."""
    przychod = _suma_przychodu_miesiaca(conn, miesiac)
    koszty = _suma_kosztow_miesiaca(conn, miesiac)
    return obliczenia.dochod(
        przychod, koszty, Decimal("0"), Decimal("0"), odliczenie_spol_miesiac
    ) + kpir_remanent_miesieczny.korekta_remanentowa_miesiaca(conn, miesiac)


def dochod_zamknietych_miesiecy(
    conn: sqlite3.Connection,
    *,
    rok: int,
    zamkniete: tuple[str, ...],
    data_zakonczenia: date | None,
    pamiec: podatki_skladki_spoleczne.PamiecMiesiecy | None = None,
) -> Decimal:
    """Suma `dochod_miesiaca` za `zamkniete` miesiące roku `rok`, liczona jak w `wylicz_narastajaco`.

    Składki zapłacone liczą się narastająco od stycznia i każdy miesiąc bierze ich przyrost, więc
    suma składek zgadza się z silnikiem. Miesiące otwarte między zamkniętymi nie wchodzą do sumy, ale
    ich wpłaty są odjęte w swoim miesiącu. Odmowa trybu składek za zamknięty miesiąc przerywa liczenie,
    tak jak w silniku."""
    if not zamkniete:
        return Decimal("0")
    if pamiec is None:
        pamiec = {}
    zamkniete_zbior = frozenset(zamkniete)
    ostatni = int(max(zamkniete)[5:7])
    suma = Decimal("0")
    zaplacone_poprzednio = Decimal("0")
    for numer in range(1, ostatni + 1):
        miesiac = f"{rok:04d}-{numer:02d}"
        if miesiac in zamkniete_zbior:
            # Tryb składek za zamknięty miesiąc (zakres, brak okresu) odmawia tu jak w silniku; kwota
            # należna nie wchodzi do dochodu, bo dochód odejmuje składkę zapłaconą.
            podatki_skladki_spoleczne.odliczenie_miesiaca(
                conn, miesiac, data_zakonczenia=data_zakonczenia, pamiec=pamiec
            )
        zaplacone = podatki_skladki_spoleczne.odliczenie_zaplacone_do_miesiaca(
            conn, rok=rok, do_miesiaca=miesiac, data_zakonczenia=data_zakonczenia, pamiec=pamiec
        )
        dochod = dochod_miesiaca(
            conn, miesiac, odliczenie_spol_miesiac=zaplacone - zaplacone_poprzednio
        )
        zaplacone_poprzednio = zaplacone
        if miesiac in zamkniete_zbior:
            suma += dochod
    return suma


def sumy_wylaczone_ze_skladki(
    conn: sqlite3.Connection, miesiac: str
) -> tuple[Decimal, Decimal]:
    """Kwoty, które w danym miesiącu NIE wchodzą do podstawy wymiaru
    składki zdrowotnej, choć wchodzą do dochodu podatkowego: `(przychód,
    koszt)`.

    Art. 81 ust. 2zd pkt 3 ustawy o świadczeniach opieki zdrowotnej
    (t.j. Dz.U. 2025 poz. 1461) każe pominąć w podstawie przychody z
    odpłatnego zbycia składników majątku (art. 14 ust. 2 pkt 1 i 19
    ustawy o PIT) oraz odpowiadające im koszty (art. 23 ust. 1 pkt 1
    ustawy o PIT, czyli wartość niezamortyzowaną). W PODATKU te same
    kwoty liczą się normalnie — dlatego to osobne sumowanie, a nie
    poprawka w `_suma_przychodu_miesiaca`.

    Wyłączenie jest obligatoryjne i obowiązuje u podatnika liniowego do
    składek należnych za okresy od 1 lutego 2025 r. (art. 2 ustawy z
    6.12.2024, Dz.U. 2024 poz. 1915). Cała historia księgi tego programu
    jest późniejsza, więc nie ma tu okna czasowego do rozstrzygania.

    Źródłem jest tabela `wylaczenie_ze_skladki` (migracja 0023), nie
    kolumny księgi — dlaczego, tłumaczy komentarz tamtej migracji."""
    rows = conn.execute(
        "SELECT przychod, koszt FROM wylaczenie_ze_skladki WHERE miesiac = ?",
        (miesiac,),
    ).fetchall()
    return (
        sum((Decimal(r[0]) for r in rows), Decimal("0")),
        sum((Decimal(r[1]) for r in rows), Decimal("0")),
    )


def dochod_podstawy_skladki(
    conn: sqlite3.Connection,
    miesiac: str,
    *,
    od_dzialalnosci: date | None = None,
    pamiec: podatki_skladki_spoleczne.PamiecMiesiecy | None = None,
) -> Decimal:
    """Dochód ustalony ZA `miesiac` według art. 81 ust. 2c pkt 1-4 ustawy o świadczeniach
    opieki zdrowotnej. Jedyna funkcja, która go liczy: z niej bierze podstawę składki miesiąca
    następnego (`skladka_za_miesiac`), roczne rozliczenie składki (przez
    `skladka_za_miesiac_wg_profilu`) i DRA.

    Dochód jest narastający od początku roku kalendarzowego albo od rozpoczęcia działalności,
    jeżeli przypada później. Pkt 3 to różnica przychodów i kosztów od początku okresu. Pkt 2 i 4
    odejmują składki społeczne OPŁACONE, a nie należne za miesiąc: w każdym miesiącu odejmuje się
    przyrost wpłat zapisanych do jego końca (`odliczenie_zaplacone_do_miesiaca`), więc składka
    nieopłacona nie zmniejsza podstawy. Pkt 4 odejmuje dochody ustalone za miesiące poprzedzające.
    Miesiąc, którego wynik wychodzi ujemny, wnosi do sumy dochodów 0: strata nie jest odejmowana
    drugi raz, bo już siedzi w sumie narastającej. Przed rozpoczęciem działalności wynik to 0.

    Wynik to kwota w groszach: wydruk i DRA pokazują ją z dwoma miejscami po przecinku, a suma
    kwot z księgi bez kwantyzacji zostawiałaby miejsca dziesiętne zależne od tego, czy składki
    były wpisane."""
    if pamiec is None:
        pamiec = {}
    poczatek = podatki_profil.poczatek_dzialalnosci(conn, od_dzialalnosci)
    start = start_w_roku_docelowym(f"{poczatek.year:04d}-{poczatek.month:02d}", miesiac)
    if start > miesiac:
        return Decimal("0.00")
    narastajaco = Decimal("0")
    suma_dochodow = Decimal("0")
    dochod = Decimal("0")
    zaplacone_poprzednio = Decimal("0")
    for m in _zakres_miesiecy(start, miesiac):
        wylaczony_przychod, wylaczony_koszt = sumy_wylaczone_ze_skladki(conn, m)
        # Odmowa za pierwszy niepełny miesiąc bez ręcznej kwoty zostaje, jak była: sprawdza ją
        # `odliczenie_miesiaca`. Odejmowana kwota to już wpłaty, nie składka należna.
        podatki_skladki_spoleczne.odliczenie_miesiaca(conn, m, pamiec=pamiec)
        zaplacone = podatki_skladki_spoleczne.odliczenie_zaplacone_do_miesiaca(
            conn, rok=int(m[:4]), do_miesiaca=m, pamiec=pamiec
        )
        skladki = zaplacone - zaplacone_poprzednio
        zaplacone_poprzednio = zaplacone
        # Art. 81 ust. 2c pkt 5 ustawy o świadczeniach: do dochodu miesiąca wchodzi przyrost różnicy remanentowej
        # z art. 24 ust. 2 ustawy o PIT, czyli `korekta_remanentowa_miesiaca`. Sumuje się ona do wartości narastającej
        # tylko w miesiącach ze spisem (remanent na koniec miesiąca) i od miesiąca remanentu końcowego roku.
        narastajaco += obliczenia.dochod(
            _suma_przychodu_miesiaca(conn, m) - wylaczony_przychod,
            _suma_kosztow_miesiaca(conn, m) - wylaczony_koszt,
            Decimal("0"),
            Decimal("0"),
            skladki,
        ) + kpir_remanent_miesieczny.korekta_remanentowa_miesiaca(conn, m)
        dochod = max(Decimal("0"), narastajaco - suma_dochodow)
        suma_dochodow += dochod
    return dochod.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _zmiana_formy_od_stycznia(
    conn: sqlite3.Connection, miesiac: str, od_dzialalnosci: date | None
) -> bool:
    """Czy `miesiac` to styczeń pierwszego roku nowej formy opodatkowania: grudzień był na innej.
    Styczeń bez działalności albo bez profilu w grudniu zmianą formy nie jest."""
    if miesiac[5:7] != "01":
        return False
    grudzien = date(int(miesiac[:4]) - 1, 12, 31)
    if grudzien < podatki_profil.poczatek_dzialalnosci(conn, od_dzialalnosci):
        return False
    try:
        dawna = podatki_profil.obowiazujacy(conn, grudzien).forma_opodatkowania
        nowa = podatki_profil.obowiazujacy(conn, date(int(miesiac[:4]), 1, 1)).forma_opodatkowania
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_profilu":
            raise
        return False
    return dawna != nowa


def _skladka_za_miesiac_ze_stawka(
    conn: sqlite3.Connection,
    miesiac: str,
    *,
    klucz_stawki: str,
    od_dzialalnosci: date | None = None,
    pamiec: podatki_skladki_spoleczne.PamiecMiesiecy | None = None,
) -> tuple[str, Decimal, Decimal]:
    """Ciało wspólne `skladka_za_miesiac`/`skladka_za_miesiac_skala` — dwie
    formy opodatkowania liczą składkę zdrowotną tym samym wzorem (dochód
    miesiąca poprzedzającego, art. 81 ust. 2c) i różnią się WYŁĄCZNIE
    stawką (4,9% liniowy / 9% skala, ta sama `SKLADKA_ZDROWOTNA_MINIMUM`
    dla obu — art. 79a ust. 1 pkt 1 ustawy o świadczeniach zdrowotnych (liniowy) i art. 81 ust. 2d w zw. z art. 79 ust. 1 (skala) liczą
    minimum jako 9% płacy minimalnej niezależnie od formy opodatkowania
    podatnika). `klucz_stawki` przyjmowany jako WYMAGANY parametr, bez
    wartości domyślnej — ten sam powód co w `podatki.obliczenia`: domyślny
    klucz odtworzyłby dokładnie ten tryb awarii, przed którym ten plik ma
    teraz chronić."""
    miesiac_podstawy = _miesiac_poprzedni(miesiac)
    if _zmiana_formy_od_stycznia(conn, miesiac, od_dzialalnosci):
        # W grudniu nie było dochodu opodatkowanego nową formą, więc podstawą składki za styczeń jest
        # minimum (ZUS: podstawa wymiaru składki za styczeń przy zmianie formy opodatkowania).
        dochod_podstawy = Decimal("0")
    else:
        dochod_podstawy = dochod_podstawy_skladki(
            conn, miesiac_podstawy, od_dzialalnosci=od_dzialalnosci, pamiec=pamiec
        )
    pierwszy_dzien = date(int(miesiac[:4]), int(miesiac[5:7]), 1)
    skladka = obliczenia.skladka_zdrowotna_miesieczna(
        dochod_podstawy,
        stawka=rejestr_regul.wartosc(klucz_stawki, pierwszy_dzien),
        minimum=rejestr_regul.wartosc(
            rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, pierwszy_dzien
        ),
    )
    return miesiac_podstawy, dochod_podstawy, skladka


def skladka_za_miesiac(
    conn: sqlite3.Connection,
    miesiac: str,
    *,
    od_dzialalnosci: date | None = None,
    pamiec: podatki_skladki_spoleczne.PamiecMiesiecy | None = None,
) -> tuple[str, Decimal, Decimal]:
    """Składka zdrowotna należna ZA `miesiac` dla PODATKU LINIOWEGO
    (stawka 4,9% — `rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA`).

    Zwraca `(miesiac_podstawy, dochod_podstawy, skladka)`.

    Wyciągnięte z pętli `wylicz_narastajaco` na osobną funkcję, bo tę samą
    kwotę musi liczyć rozliczenie ROCZNE składki (`podatki.skladka_roczna`),
    a rok składkowy przechodzi przez granicę roku kalendarzowego i nie da
    się go policzyć jednym przebiegiem `wylicz_narastajaco`. Dwie kopie
    tego rachunku rozjechałyby się przy pierwszej poprawce przepisu — i to
    rozjechały cicho, bo obie dałyby liczby wyglądające sensownie.

    Sygnatura tej funkcji (bez wiedzy o formie opodatkowania) zostaje
    NIETKNIĘTA — ale od `skladka_roczna.py` już jej NIE woła
    bezpośrednio: woła `skladka_za_miesiac_wg_profilu` niżej, która
    rozstrzyga formę i dopiero wtedy wybiera między tą funkcją a
    `skladka_za_miesiac_skala`. Ta funkcja sama nadal nic nie wie o
    formie — to świadome, niezmienione od — zmieniło się tylko to,
    KTO ją woła bez pośrednika.

    Podstawą jest dochód narastający ustalony za miesiąc bezpośrednio poprzedzający (art. 81
    ust. 2c, patrz `dochod_podstawy_skladki`), a stawka i minimum rozstrzygają się na dzień
    miesiąca, ZA który składka jest należna — patrz docstring modułu."""
    return _skladka_za_miesiac_ze_stawka(
        conn,
        miesiac,
        klucz_stawki=rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA,
        od_dzialalnosci=od_dzialalnosci,
        pamiec=pamiec,
    )


def skladka_za_miesiac_skala(
    conn: sqlite3.Connection,
    miesiac: str,
    *,
    od_dzialalnosci: date | None = None,
    pamiec: podatki_skladki_spoleczne.PamiecMiesiecy | None = None,
) -> tuple[str, Decimal, Decimal]:
    """Jak `skladka_za_miesiac`, ale stawką OGÓLNĄ 9%
    (`rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA`, art. 79 ust. 1
    ustawy o świadczeniach opieki zdrowotnej) — obowiązuje na skali
    podatkowej, nie stawką liniowca 4,9%. Osobna funkcja zamiast
    parametru na `skladka_za_miesiac`, żeby nie dopisywać nowego
    argumentu do funkcji, którą nadal wołają bezpośrednio
    `wylicz_narastajaco` (niżej) i `skladka_za_miesiac_wg_profilu`
    (obie same rozstrzygają formę PRZED wywołaniem, patrz ich
    docstringi) — od `skladka_roczna.py` już nie woła jej wprost,
    tylko przez `skladka_za_miesiac_wg_profilu`."""
    return _skladka_za_miesiac_ze_stawka(
        conn,
        miesiac,
        klucz_stawki=rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA,
        od_dzialalnosci=od_dzialalnosci,
        pamiec=pamiec,
    )


def forma_na_dzien(conn: sqlite3.Connection, dzien: date) -> str:
    """Forma opodatkowania obowiązująca `dzien`, z zapisanego profilu.

    Brak profilu na `dzien` podnosi `podatki.brak_profilu` z
    `profil.obowiazujacy`; formy zastępczej nie ma. Ustawa przy braku
    oświadczenia daje skalę (art. 9a ust. 1 ustawy o PIT), ale program jej
    nie wpisuje za podatnika: forma w zaliczce, składce, wydruku i rozliczeniu
    rocznym pochodzi wyłącznie z profilu.

    Jedyne miejsce rozstrzygające formę dla tych wyjść, więc odmowa jest
    identyczna we wszystkich: `wylicz_narastajaco`, `generuj_wydruk`,
    `skladka_za_miesiac_wg_profilu` i rozliczenia PIT-36 oraz PIT-36L."""
    return podatki_profil.obowiazujacy(conn, dzien).forma_opodatkowania


def forma_w_okresie(
    conn: sqlite3.Connection, okres: str, od_dzialalnosci: date | None = None
) -> str:
    """Forma opodatkowania za `okres` ('RRRR-MM'): z profilu obowiązującego dzień
    rozstrzygnięcia okresu (`podatki.profil.dzien_profilu_w_okresie`). W miesiącu
    rozpoczęcia działalności to dzień jej rozpoczęcia, więc dni przed nim nie
    wymagają profilu. `od_dzialalnosci` bierze się z configu; bez niego patrz
    `podatki.profil.poczatek_dzialalnosci`."""
    od = podatki_profil.poczatek_dzialalnosci(conn, od_dzialalnosci)
    return forma_na_dzien(conn, podatki_profil.dzien_profilu_w_okresie(okres, od))


@dataclass(frozen=True)
class SkladkaZaMiesiacWgProfilu:
    """Wynik `skladka_za_miesiac_wg_profilu` niżej — składka miesięczna
    NIESIONA razem z formą i stopą, którymi została policzona, żeby
    wołający nie musiał ich odgadywać ani odczytywać osobno (to
    właśnie ten drugi, osobny odczyt stopy — w `uslugi.podatki
    .dane_skladki_zdrowotnej`, niezależny od tego, jaką stawką faktycznie
    policzono `skladka` — był przyczyną niespójności etykiety i liczby na
    ekranie 14)."""

    forma: str
    miesiac_podstawy: str
    dochod_podstawy: Decimal
    skladka: Decimal
    stopa: Decimal
    #: Klucz `rejestr_regul`, którym FAKTYCZNIE policzono `stopa`
    #: (`SKLADKA_ZDROWOTNA_STAWKA` albo `_OGOLNA`) — niesiony, żeby
    #: wołający, który chce pokazać źródło stawki (link „Pokaż źródła”,
    #: ekran 14), mógł odpytać `rejestr_regul.obowiazujaca(stopa_klucz,
    #: ...)` bez SAMODZIELNEGO rozstrzygania formy po raz kolejny.
    stopa_klucz: str


def _miesiac_zawieszony(conn: sqlite3.Connection, miesiac: str) -> bool:
    """Czy cały `miesiac` leży w zawieszeniu działalności (`okres_zawieszenia`).
    Miesiąc tylko częściowo zawieszony liczy się normalnie: zawieszenie w połowie
    miesiąca nie zwalnia z jego składek i zaliczki."""
    pierwszy, ostatni = podatki_profil.dni_okresu(miesiac, date.min)
    return podatki_profil.zawieszony_caly_okres(conn, pierwszy, ostatni)


def kwartal_zawieszony(conn: sqlite3.Connection, miesiac: str) -> bool:
    """Czy cały kwartał, w którym leży `miesiac`, leży w zawieszeniu działalności. Zaliczka kwartalna
    znika tylko przy zawieszeniu całego kwartału (art. 44 ust. 10 ustawy o PIT), a nie przy jednym miesiącu."""
    rok, nr = int(miesiac[:4]), int(miesiac[5:7])
    pierwszy_nr = (nr - 1) // 3 * 3 + 1
    pierwszy, _ = podatki_profil.dni_okresu(f"{rok:04d}-{pierwszy_nr:02d}", date.min)
    _, ostatni = podatki_profil.dni_okresu(f"{rok:04d}-{pierwszy_nr + 2:02d}", date.min)
    return podatki_profil.zawieszony_caly_okres(conn, pierwszy, ostatni)


def skladka_za_miesiac_wg_profilu(
    conn: sqlite3.Connection,
    miesiac: str,
    *,
    od_dzialalnosci: date | None = None,
) -> SkladkaZaMiesiacWgProfilu:
    """Składka zdrowotna należna ZA `miesiac`, z formą rozstrzygniętą PER
    MIESIĄC przez `forma_na_dzien` (na pierwszy dzień `miesiac`) — w
    odróżnieniu od `wylicz_narastajaco`, która rozstrzyga formę RAZ na
    cały przebieg narastający (patrz jej docstring). Tu ta różnica
    ziarnistości jest właściwa: każdy wiersz `podatki.skladka_roczna
    .skladki_miesieczne` (i karta/tabela ekranu 14, `uslugi.podatki
    .dane_skladki_zdrowotnej`) jest samodzielny, nie częścią sumy
    narastającej, więc nie ma powodu, żeby jeden odczyt formy miał
    obowiązywać dwanaście niezależnych miesięcy.

    Podnosi `podatki.forma_opodatkowania_nieobslugiwana` dla ryczałtu i każdej
    formy poza 'liniowy'/'skala' — ten sam refuz co `wylicz_narastajaco`,
    z tego samego powodu (stawka ryczałtu zależy od danych, których
    profil dziś nie ma)."""
    pierwszy_dzien = date(int(miesiac[:4]), int(miesiac[5:7]), 1)
    forma = forma_w_okresie(conn, miesiac, od_dzialalnosci)
    if forma == "ryczalt" or forma not in ("liniowy", "skala"):
        raise PodatkiError(
            f"Profil podatkowy wskazuje formę {forma!r}, dla której silnik "
            "nie ma jeszcze wyliczenia składki zdrowotnej. Zaimplementowane: "
            "'liniowy', 'skala'.", kod="podatki.forma_opodatkowania_nieobslugiwana"
        )
    stopa_klucz = (
        rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA
        if forma == "skala"
        else rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA
    )
    if _miesiac_zawieszony(conn, miesiac):
        miesiac_podstawy, dochod_podstawy, skladka = miesiac, Decimal("0"), Decimal("0")
    elif forma == "skala":
        miesiac_podstawy, dochod_podstawy, skladka = skladka_za_miesiac_skala(
            conn, miesiac, od_dzialalnosci=od_dzialalnosci
        )
    else:
        miesiac_podstawy, dochod_podstawy, skladka = skladka_za_miesiac(
            conn, miesiac, od_dzialalnosci=od_dzialalnosci
        )
    stopa = rejestr_regul.wartosc(stopa_klucz, pierwszy_dzien)
    return SkladkaZaMiesiacWgProfilu(
        forma=forma,
        miesiac_podstawy=miesiac_podstawy,
        dochod_podstawy=dochod_podstawy,
        skladka=skladka,
        stopa=stopa,
        stopa_klucz=stopa_klucz,
    )


def _zaokraglij_zl(kwota: Decimal) -> Decimal:
    """Zaliczka wpłacana jest w pełnych złotych, połówki w górę (art. 63 § 1 Ordynacji podatkowej)."""
    return kwota.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def odliczenie_skladki_6j(modul, skladka_zaplacona_narastajaco: Decimal) -> Decimal:
    """Narastające odliczenie 19 % składki zdrowotnej zapłaconej (art. 44 ust. 6j ustawy o PIT
    w związku z art. 30c ust. 2b). Roczny limit ogranicza samą składkę, a nie 19 % z niej."""
    return modul.PIT_LINIOWY_STAWKA * min(
        skladka_zaplacona_narastajaco, modul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY
    )


def _przychod_roku_do_progu(conn: sqlite3.Connection, rok: int) -> Decimal | None:
    """Przychód roku `rok` wchodzący do limitu małego podatnika PIT (art. 5a pkt 20 ustawy o PIT): większa
    z kwot, ewidencja albo potwierdzenie człowieka (`maly-podatnik przychod zapisz`). Bez obu `None`: wołający
    odmawia z tym brakiem, bo program nie zgaduje progu. Ewidencję i odczyt liczy `podatki.maly_podatnik.przychod_roku`."""
    return podatki_maly.przychod_roku(conn, rok).kwota


def sposob_zaliczek_za_okres(conn: sqlite3.Connection, okres: str, od_dzialalnosci: date | None) -> str:
    """Sposób wpłacania zaliczek PIT za `okres` (RRRR-MM) z profilu obowiązującego dzień rozstrzygnięcia okresu.

    To jedyne miejsce, które stosuje bramkę art. 22k ust. 11 dla zaliczek kwartalnych (`kwartalne_dopuszczone`).
    Silnik zaliczek, terminarz, zaległości, skrzynka, tytuł przelewu i zeznania PIT-36 oraz PIT-36L wołają tę
    funkcję, więc żadne z nich nie pokaże kwartalnego terminu ani kwoty bez odpowiedzi o wcześniejszej działalności.
    Odmowa to `PodatkiError` z powodem, a wołający pokazuje ją zamiast terminu. Sposób miesięczny nie wymaga roku
    rozpoczęcia działalności."""
    od = podatki_profil.poczatek_dzialalnosci(conn, od_dzialalnosci)
    dzien = podatki_profil.dzien_profilu_w_okresie(okres, od)
    sposob = zaliczki_sposob.sposob_na_dzien(conn, dzien)
    if sposob == zaliczki_sposob.SPOSOB_MIESIECZNE:
        return sposob
    if od_dzialalnosci is None:
        # Kwartalne i uproszczone zależą od roku rozpoczęcia działalności (art. 44 ust. 3h, 6e).
        # Program nie zgaduje go z przebiegu: brak daty to odmowa, a wołający podaje ją z konfiguracji.
        raise PodatkiError(
            "Zaliczki " + sposob + " wymagają roku rozpoczęcia działalności, a ten przebieg go nie podaje. "
            "Podaj go z konfiguracji podmiotu.",
            kod="podatki.zaliczki_brak_roku_startu",
        )
    if sposob == zaliczki_sposob.SPOSOB_KWARTALNE:
        rok = int(okres[:4])
        wczesniejsza = zaliczki_sposob.wczesniejsza_dzialalnosc_na_dzien(conn, dzien)
        # Nowy przedsiębiorca w roku startu ma kwartalne bez badania limitu, więc brak danych za rok
        # przed startem nie jest dla niego odmową.
        if od_dzialalnosci.year != rok or wczesniejsza is not False:
            zaliczki_sposob.kwartalne_dopuszczone(
                conn,
                rok=rok,
                rok_startu=od_dzialalnosci.year,
                przychod_roku_poprzedniego=_przychod_roku_do_progu(conn, rok - 1),
                wczesniejsza_dzialalnosc=wczesniejsza,
                profil=podatki_profil.na_dzien_albo_brak(conn, dzien),
            )
    return sposob


def wylicz_narastajaco(
    conn: sqlite3.Connection,
    miesiac_startowy: str,
    miesiac_docelowy: str,
    skladki_spoleczne_miesiac: Decimal | None = None,
    *,
    rok: int | None = None,
    od_dzialalnosci: date | None = None,
    koniec_przebiegu: bool = False,
    data_zakonczenia: date | None = None,
    wplaty_do: str | None = None,
) -> WynikMiesiaca:
    """Przelicza narastająco od `miesiac_startowy` (miesiąc rozpoczęcia
    działalności) do `miesiac_docelowy` włącznie i zwraca wynik dla
    miesiąca docelowego.

    Okno liczenia nie wychodzi poza rok miesiąca docelowego: start
    wcześniejszy niż styczeń tego roku jest przycinany do stycznia
    (`start_w_roku_docelowym`), według roku `miesiac_docelowy`, nie
    parametru `rok` — jawne `rok` różne od roku docelowego nie może
    zostawić pętli przez granicę roku ani odwrócić zakresu. Zaległości
    z lat wcześniejszych nie są tu liczone (liczy je `uslugi.zaleglosci`).

    Stawki są rozstrzygane PRZED jakimkolwiek liczeniem przez
    `podatki.stawki.pobierz_modul_stawek(rok)` — `rok`, jeśli nie podany
    jawnie, to rok `miesiac_docelowy` (ten sam wzorzec, jakim CLI i
    `uslugi.podatki` już wyprowadzają rok z miesiąca dla ścieżki pliku
    wydruku). Brak modułu stawek dla tego roku podnosi
    `podatki.brak_stawek_dla_roku` tu, zanim pętla poniżej przeliczy choćby
    jeden miesiąc — nigdy cichy powrót do stawek innego roku.
    `skladki_spoleczne_miesiac`, jeśli podane, dotyczy miesiąca docelowego
    i musi zgadzać się z kwotą wyliczoną z kartoteki ubezpieczeń; dla
    pozostałych miesięcy przebiegu kwota bierze się wyłącznie z kartoteki
    (`podatki.skladki_spoleczne.tryb_skladek_w_miesiacu`).

    Forma opodatkowania jest rozstrzygana RAZ, na pierwszy dzień
    `miesiac_docelowy`, przez `podatki.profil.obowiazujacy` — ten sam
    wzorzec ziarnistości co `modul` wyżej (rozstrzygnięty raz na cały
    przebieg, nie miesiąc po miesiącu). Brak profilu na miesiąc docelowy
    podnosi `podatki.brak_profilu` z `forma_na_dzien`; silnik nie liczy
    wtedy zaliczki żadną formą zastępczą.
    Profil wskazujący ryczałt podnosi `podatki.forma_opodatkowania_nieobslugiwana`
    — stawka ryczałtu zależy od rodzaju działalności, którego profil dziś
    nie przechowuje, więc policzenie czegokolwiek byłoby zgadywaniem.

    `od_dzialalnosci` to data rozpoczęcia działalności z configu. W miesiącu, w którym
    się zaczęła, forma idzie z profilu obowiązującego od tego dnia, a dni przed nim
    nie wymagają profilu. Bez niej startem jest dzień najstarszego profilu w bazie
    (`podatki.profil.poczatek_dzialalnosci`). Luka w profilu po rozpoczęciu
    działalności dalej odmawia.

    `data_zakonczenia` to koniec działalności. Miesiąc po nim nie ma kartoteki ani składki zdrowotnej
    (zero, jak w `sprawdz_okres_nie_po_zakonczeniu`), więc przebieg przez miesiące po końcu nie odmawia.
    Zaliczka za taki miesiąc liczy się jak dotąd; składka i odliczenie składek nie.

    `koniec_przebiegu` ustawiają tylko przebiegi roczne, które kończą się miesiącem remanentu: przy
    zaliczkach kwartalnych zamyka on niepełny kwartał w `miesiac_docelowy`, żeby zaliczka za ten kwartał
    weszła do należnych za rok. Widok i wydruk zaliczki pokazują ją w miesiącu 3 kwartału
    (`wylicz_miesiac_zaliczki`), więc tam flaga zostaje wyłączona.

    NAPRAWIONE: rozstrzyganie formy WYŁĄCZNIE na
    `miesiac_docelowy` (akapit wyżej) samo w sobie nie wykrywało, że
    forma zmieniła się GDZIEŚ W ŚRODKU przebiegu — dla okresu, w którym
    np. styczeń–czerwiec były na 'skala', a lipiec–grudzień na
    'liniowy', ta funkcja policzyłaby WSZYSTKIE miesiące jedną formą
    rozstrzygniętą na grudzień, cicho, włącznie ze styczniem–czerwcem,
    które faktycznie były inną formą. Ujawnione przy karcie 
    jako niezależna
    dziura pod `pit36l_roczny.wylicz` — reachable też wprost przez
    `uslugi.podatki.dane_zaliczki`, bez żadnej bramki po drodze. Teraz
    sprawdzane PRZED pętlą niżej: forma musi być TĄ SAMĄ dla KAŻDEGO
    miesiąca w `_zakres_miesiecy(miesiac_startowy, miesiac_docelowy)`,
    inaczej `podatki.forma_opodatkowania_nieobslugiwana` — ten sam wyjątek,
    który ta funkcja już podnosi kilka linii wyżej dla ryczałtu/formy
    nieznanej, nie nowy typ dla pokrewnego pytania."""
    rok_efektywny = rok if rok is not None else int(miesiac_docelowy[:4])
    miesiac_startowy = start_w_roku_docelowym(miesiac_startowy, miesiac_docelowy)
    modul = stawki.pobierz_modul_stawek(rok_efektywny)

    pierwszy_dzien_docelowy = date(
        int(miesiac_docelowy[:4]), int(miesiac_docelowy[5:7]), 1
    )
    od = podatki_profil.poczatek_dzialalnosci(conn, od_dzialalnosci)
    forma = forma_na_dzien(conn, podatki_profil.dzien_profilu_w_okresie(miesiac_docelowy, od))
    if forma == "ryczalt" or forma not in ("liniowy", "skala"):
        raise PodatkiError(
            f"Profil podatkowy wskazuje formę {forma!r}, dla której silnik "
            "nie ma jeszcze wyliczenia zaliczki. Zaimplementowane: "
            "'liniowy', 'skala'.", kod="podatki.forma_opodatkowania_nieobslugiwana"
        )

    formy_w_zakresie = [
        (m, forma_na_dzien(conn, podatki_profil.dzien_profilu_w_okresie(m, od)))
        for m in _zakres_miesiecy(miesiac_startowy, miesiac_docelowy)
    ]
    if len({f for _, f in formy_w_zakresie}) > 1:
        segmenty: list[str] = []
        forma_segmentu: str | None = None
        poczatek_segmentu = ""
        poprzedni_miesiac = ""
        for m, f in formy_w_zakresie:
            if f != forma_segmentu:
                if forma_segmentu is not None:
                    segmenty.append(
                        f"{poczatek_segmentu} – {poprzedni_miesiac}: {forma_segmentu!r}"
                    )
                forma_segmentu = f
                poczatek_segmentu = m
            poprzedni_miesiac = m
        segmenty.append(f"{poczatek_segmentu} – {poprzedni_miesiac}: {forma_segmentu!r}")
        raise PodatkiError(
            f"Okres {miesiac_startowy} – {miesiac_docelowy} obejmuje więcej niż "
            f"jedną formę opodatkowania: {'; '.join(segmenty)} — ten silnik "
            "liczy narastająco JEDNĄ, niezmienną formą dla całego przebiegu "
            "i nie umie dziś rozdzielić okresu na fragmenty wg formy.", kod="podatki.forma_opodatkowania_nieobslugiwana"
        )

    # Każdy miesiąc przebiegu dostaje składki społeczne z kartoteki
    # ubezpieczeń (`podatki.skladki_spoleczne.tryb_skladek_w_miesiacu` —
    # kod tytułu okresu + rejestr reguł); brak okresu, kod 05 11
    # (współpracujący) albo tytuł poza zakresem generatora przerywa
    # liczenie zamiast cicho liczyć złe odliczenie. Pełny ZUS i Mały ZUS
    # Plus (05 90/05 92, art. 18c u.s.u.s.) liczą się z kartoteki.

    if forma == "skala":
        skala_stawka_i = rejestr_regul.wartosc(
            rejestr_regul.PIT_SKALA_STAWKA_I, pierwszy_dzien_docelowy
        )
        skala_stawka_ii = rejestr_regul.wartosc(
            rejestr_regul.PIT_SKALA_STAWKA_II, pierwszy_dzien_docelowy
        )
        skala_prog = rejestr_regul.wartosc(
            rejestr_regul.PIT_SKALA_PROG, pierwszy_dzien_docelowy
        )
        skala_kwota_zmniejszajaca = rejestr_regul.wartosc(
            rejestr_regul.PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA, pierwszy_dzien_docelowy
        )

    # Sposób zaliczek zmienia wzór w środku przebiegu tak samo jak forma, więc jeden
    # przebieg nie może łączyć miesięcznych i kwartalnych wpłat.
    sposoby_w_zakresie = {
        zaliczki_sposob.sposob_na_dzien(conn, podatki_profil.dzien_profilu_w_okresie(m, od))
        for m in _zakres_miesiecy(miesiac_startowy, miesiac_docelowy)
    }
    if len(sposoby_w_zakresie) > 1:
        raise PodatkiError(
            f"Okres {miesiac_startowy} – {miesiac_docelowy} obejmuje więcej niż jeden sposób "
            f"wpłacania zaliczek ({', '.join(sorted(sposoby_w_zakresie))}). Ten silnik liczy "
            "narastająco jednym sposobem dla całego przebiegu.",
            kod="podatki.sposob_zaliczek_nieobslugiwany",
        )
    # Rok, w którym profile mają sprzeczne sposoby zaliczek, nie ma zaliczek ani za ten przebieg, ani za inne
    # miesiące tego roku: program odmawia, dopóki profile nie będą zgodne (`podatki.profil.wymagaj_zgodnego_sposobu_zaliczek`).
    podatki_profil.wymagaj_zgodnego_sposobu_zaliczek(conn, int(miesiac_docelowy[:4]))
    sposob = sposob_zaliczek_za_okres(conn, miesiac_docelowy, od_dzialalnosci)
    rok_startu = od_dzialalnosci.year if od_dzialalnosci is not None else None
    roczna_uproszczona = Decimal("0")
    if sposob == zaliczki_sposob.SPOSOB_UPROSZCZONE and rok_startu is not None:
        if rok_startu >= rok_efektywny - 1:
            raise PodatkiError(
                f"Zaliczki uproszczone nie przysługują podatnikowi, który podjął działalność w "
                f"{rok_startu} (art. 44 ust. 6e ustawy o PIT). Za rok {rok_efektywny} wybór poprawia "
                "`podatki profil popraw --id N --zaliczki miesieczne` (N z `podatki profil pokaz`). "
                "`podatki profil zaplanuj-zmiane --od RRRR-01-01 --zaliczki miesieczne` dotyczy dopiero następnego roku.",
                kod="podatki.zaliczki_uproszczone_niedozwolone",
            )
        dochod_uproszczony = zaliczki_sposob.dochod_podstawy_uproszczonej(conn, rok_efektywny)
        if forma == "skala":
            roczna_uproszczona = obliczenia.zaliczka_narastajaco_calkowita_skala(
                dochod_uproszczony,
                stawka_i=skala_stawka_i,
                stawka_ii=skala_stawka_ii,
                prog=skala_prog,
                kwota_zmniejszajaca_roczna=skala_kwota_zmniejszajaca,
            )
        else:
            roczna_uproszczona = modul.PIT_LINIOWY_STAWKA * dochod_uproszczony

    # Strata z lat ubiegłych odliczona za ten rok (zestaw sprawdzony przez
    # `straty.suma_odliczen_roku`) pomniejsza dochód narastająco w każdym miesiącu
    # (art. 44 ust. 3f dla liniowego, ust. 3 pkt 2 i 3 dla skali, w związku z art. 26 ust. 1 i art. 30c ust. 2 ustawy o PIT).
    odliczenie_roku = straty.suma_odliczen_roku(conn, rok_efektywny)
    dochod_narastajaco = Decimal("0")
    przychod_narastajaco = Decimal("0")
    koszty_narastajaco = Decimal("0")
    skladka_narastajaco = Decimal("0")
    skladka_narastajaco_poprzednia = Decimal("0")
    suma_naleznych_poprzednich = Decimal("0")
    miesiac_poprzedni: str | None = None
    wynik_docelowy: WynikMiesiaca | None = None
    skladka_zaplacona_poprzednia = Decimal("0")
    odliczenie_spol_poprzednie = Decimal("0")
    naleznosci_poprzednie: list[tuple[str, Decimal, Decimal]] = []

    # Jedna pamięć na przebieg: składki za każdy miesiąc liczą się raz, a nie przy każdym kroku narastania.
    pamiec: podatki_skladki_spoleczne.PamiecMiesiecy = {}
    for miesiac in _zakres_miesiecy(miesiac_startowy, miesiac_docelowy):
        # Tryb składek społecznych rozstrzyga się PER MIESIĄC z kartoteki
        # ubezpieczeń (kod tytułu okresu + rejestr reguł); wołający
        # podaje kwotę tylko dla miesiąca docelowego — reszta przebiegu
        # liczy się z kartoteki, żeby jeden przebieg nie mógł mieszać
        # dwóch rozsądków odliczenia.
        tryb_miesiaca = podatki_skladki_spoleczne.odliczenie_miesiaca(
            conn, miesiac, data_zakonczenia=data_zakonczenia, pamiec=pamiec
        )
        if miesiac == miesiac_docelowy and skladki_spoleczne_miesiac is not None:
            if skladki_spoleczne_miesiac != tryb_miesiaca.odliczenie_pit:
                raise PodatkiError(
                    f"Składki społeczne z działalności podane do wyliczenia "
                    f"({skladki_spoleczne_miesiac} zł) nie zgadzają się z kwotą "
                    f"wyliczoną z kartoteki ubezpieczeń za {miesiac} "
                    f"({tryb_miesiaca.odliczenie_pit} zł, kod tytułu "
                    f"{podatki_kody_tytulu.do_czytania_albo_brak(tryb_miesiaca.kod_tytulu)}). "
                    f"{podatki_ubezpieczenie.ZAKRES_SKLADEK}", kod="podatki.zakres_skladek_nieobslugiwany"
                )
        zawieszony = _miesiac_zawieszony(conn, miesiac)
        przychod = _suma_przychodu_miesiaca(conn, miesiac)
        koszty = _suma_kosztow_miesiaca(conn, miesiac)
        # Składki społeczne odliczane kasowo, jak w zeznaniu rocznym (art. 26 ust. 1 pkt 2 lit. a ustawy o PIT):
        # zaliczka miesiąca odlicza przyrost sumy wpłat zapisanych do jego końca, a nie składkę należną za
        # miesiąc. Składka nieopłacona nie zmniejsza podstawy, a wpłata zmniejsza ją w miesiącu wpłaty.
        # Wpłaty składek w miesiącu docelowym liczą się do `wplaty_do` (miesiąc kwartału po końcu działalności),
        # a poprzednie miesiące tylko do swojego końca, jak dotąd.
        do_wplat = wplaty_do if wplaty_do is not None and miesiac == miesiac_docelowy else miesiac
        odliczenie_spol_narastajaco = podatki_skladki_spoleczne.odliczenie_zaplacone_do_miesiaca(
            conn, rok=rok_efektywny, do_miesiaca=do_wplat, data_zakonczenia=data_zakonczenia, pamiec=pamiec
        )
        odliczenie_spol_miesiac = odliczenie_spol_narastajaco - odliczenie_spol_poprzednie
        # Art. 44 ust. 2 ustawy o PIT: przyrost różnicy remanentowej liczy się od poprzedniego miesiąca.
        # Bez spisu na koniec miesiąca różnica narastająca wynosi zero (chyba że to miesiąc remanentu końcowego
        # roku albo późniejszy), więc spis z poprzedniego miesiąca wychodzi z dochodu jako ujemny przyrost.
        dochod_miesiac = dochod_miesiaca(
            conn, miesiac, odliczenie_spol_miesiac=odliczenie_spol_miesiac
        )
        # Podstawa, stawka i minimum — jedną funkcją wspólną z rozliczeniem
        # rocznym składki, żeby ten sam miesiąc nie mógł mieć w programie
        # dwóch różnych kwot składki. Stawka zdrowotna zależy od formy
        # (4,9% liniowy / 9% skala,) — `skladka_za_miesiac` samo
        # NIE wie nic o formie (patrz jej docstring), więc rozstrzyga to
        # wywołujący, czyli tutaj.
        if zawieszony or podatki_skladki_spoleczne.po_zakonczeniu(miesiac, data_zakonczenia):
            miesiac_podstawy, dochod_podstawy, skladka_miesiac = miesiac, Decimal("0"), Decimal("0")
        elif forma == "skala":
            miesiac_podstawy, dochod_podstawy, skladka_miesiac = skladka_za_miesiac_skala(
                conn, miesiac, od_dzialalnosci=od_dzialalnosci, pamiec=pamiec
            )
        else:
            miesiac_podstawy, dochod_podstawy, skladka_miesiac = skladka_za_miesiac(
                conn, miesiac, od_dzialalnosci=od_dzialalnosci, pamiec=pamiec
            )

        przychod_narastajaco += przychod
        koszty_narastajaco += koszty
        dochod_narastajaco += dochod_miesiac
        skladka_narastajaco += skladka_miesiac

        # Odliczeniu podlega składka ZAPŁACONA, nie należna (art. 30c ust.
        # 2 ustawy o PIT) — `obliczenia.podstawa_zaliczki` nazywa ten
        # parametr `suma_skladki_zdrowotnej_zaplaconej_narastajaco` od
        # początku; wcześniej podawano tu jednak `skladka_narastajaco`,
        # czyli należną, bo program nie miał skąd wziąć wpłat. Ma od
        # migracji 0013.
        # Tylko okresy tej samej formy co miesiąc docelowy: składka za okres na innej formie
        # nie należy do odliczenia tej formy, nawet gdy została zapłacona w roku.
        skladka_zaplacona_narastajaco = wplaty.suma_zaplacona_do_miesiaca(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
            rok=rok_efektywny,
            do_miesiaca=do_wplat,
            forma=forma,
        )

        # Nie więcej niż dochód narastająco do tego miesiąca: odliczenie nie wyprowadza
        # podstawy poniżej zera, a rok z przekroczeniem dochodu odmawia zeznanie roczne.
        odliczenie_narastajaco = min(odliczenie_roku, max(dochod_narastajaco, Decimal("0")))
        dochod_do_zaliczki = dochod_narastajaco - odliczenie_narastajaco
        # Wzór zaliczki zależy od formy: liniowy odlicza składkę
        # zdrowotną zapłaconą w granicach rocznego limitu (art. 30c ust. 2
        # ustawy o PIT), skala nie odlicza jej wcale (Polski Ład, od 2022)
        # i liczy progresywnie z kwotą zmniejszającą podatek — patrz
        # docstring `obliczenia.zaliczka_narastajaco_calkowita_skala`.
        if forma == "skala":
            zaliczka_narastajaco_calk = obliczenia.zaliczka_narastajaco_calkowita_skala(
                dochod_do_zaliczki,
                stawka_i=skala_stawka_i,
                stawka_ii=skala_stawka_ii,
                prog=skala_prog,
                kwota_zmniejszajaca_roczna=skala_kwota_zmniejszajaca,
            )
        else:
            zaliczka_narastajaco_calk = obliczenia.zaliczka_narastajaco_calkowita(
                dochod_do_zaliczki,
                skladka_zaplacona_narastajaco,
                stawka_pit=modul.PIT_LINIOWY_STAWKA,
                limit_odliczenia_roczny=modul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
            )
        # Art. 44 ust. 3f (liniowy) i ust. 3 pkt 3 (skala): zaliczka za miesiąc to różnica między podatkiem
        # narastająco a SUMĄ NALEŻNYCH zaliczek za poprzednie miesiące, nie między
        # dwoma podatkami narastająco. Miesiąc ze stratą daje różnicę ujemną,
        # a zaliczka nie bywa ujemna: wtedy 0, a nadpłata zostaje w sumie.
        # Za okres zawieszenia zaliczki nie ma (art. 44 ust. 10 ustawy o PIT). Podatek
        # narastająco dalej liczy się od początku roku, więc po wznowieniu zaliczka
        # nadrabia to, co zawieszony miesiąc nie wniósł.
        if sposob == zaliczki_sposob.SPOSOB_UPROSZCZONE:
            # Art. 44 ust. 6b: stała część miesięczna z 1/12 podatku od dochodu z zeznania, a nie od
            # dochodu bieżącego. Liniowy odlicza 19 % składki zapłaconej w miesiącu (ust. 6j).
            zaliczka_miesieczna = roczna_uproszczona / 12
            odliczenie_miesiaca = Decimal("0")
            if forma == "liniowy":
                odliczenie_miesiaca = odliczenie_skladki_6j(
                    modul, skladka_zaplacona_narastajaco
                ) - odliczenie_skladki_6j(modul, skladka_zaplacona_poprzednia)
            # Do pełnych złotych zaokrągla się zaliczka po odliczeniu (art. 63 § 1 Ordynacji podatkowej).
            zaliczka_biezaca = _zaokraglij_zl(max(zaliczka_miesieczna - odliczenie_miesiaca, Decimal("0")))
            if zawieszony:
                zaliczka_biezaca = Decimal("0")
            zaliczka_narastajaco_calk = suma_naleznych_poprzednich + zaliczka_biezaca
        else:
            zaliczka_biezaca = max(
                zaliczka_narastajaco_calk - suma_naleznych_poprzednich, Decimal("0")
            )
            if sposob == zaliczki_sposob.SPOSOB_KWARTALNE:
                # Koniec przebiegu rocznego w środku kwartału zamyka kwartał niepełny: jego zaliczka jest należna
                # (art. 44 ust. 3g pkt 2–3 ustawy o PIT, podatek od dochodu od początku roku do zakończenia).
                kwartal_zamkniety = zaliczki_sposob.koniec_kwartalu(miesiac) or (
                    koniec_przebiegu and miesiac == miesiac_docelowy
                )
                if not kwartal_zamkniety:
                    # Zaliczka kwartalna płatna jest po kwartale, nie w każdym miesiącu (art. 44 ust. 6).
                    zaliczka_biezaca = Decimal("0")
                # Zawieszenie zeruje zaliczkę kwartalną tylko, gdy obejmuje cały kwartał (art. 44 ust. 10). Zawieszony
                # sam ostatni miesiąc nie kasuje kwartału: jego zaliczka się należy, a jej zerowanie zostawiłoby kwotę
                # poza sumą należnych, którą zaliczka następnego kwartału doliczyłaby drugi raz.
                if kwartal_zawieszony(conn, miesiac):
                    zaliczka_biezaca = Decimal("0")
                # Skala (art. 44 ust. 3g): obowiązek zaczyna się od kwartału, w którym dochód przekroczył kwotę
                # wolną, a pierwsza zaliczka to podatek od tego dochodu, narastająco od początku roku. Podatek
                # narastająco poniżej tej kwoty jest zerem, więc różnica narastająca daje to samo.
            elif zawieszony:
                zaliczka_biezaca = Decimal("0")

        if miesiac == miesiac_docelowy:
            # Zaległość liczy się do miesiąca POPRZEDNIEGO: składka i
            # zaliczka za `miesiac` mają termin 20. dnia miesiąca
            # następnego, więc w chwili liczenia jeszcze nie są zaległe.
            # Pierwszy miesiąc działalności nie ma poprzednika — zaległość
            # jest wtedy z definicji zerowa, a nie „cała należna".
            if miesiac_poprzedni is None:
                zaleglosc_skladki = Decimal("0")
                zaleglosc_zaliczek = Decimal("0")
            else:
                zaleglosc_skladki = max(
                    skladka_narastajaco_poprzednia
                    - wplaty.suma_zaplacona_za_okresy_do(
                        conn,
                        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
                        rok=rok_efektywny,
                        do_miesiaca=miesiac_poprzedni,
                    ),
                    Decimal("0"),
                )
                zaleglosc_zaliczek = max(
                    suma_naleznych_poprzednich
                    - wplaty.suma_zaplacona_za_okresy_do(
                        conn,
                        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
                        rok=rok_efektywny,
                        do_miesiaca=miesiac_poprzedni,
                    ),
                    Decimal("0"),
                )

            wynik_docelowy = WynikMiesiaca(
                miesiac=miesiac,
                przychod=przychod,
                koszty=koszty,
                dochod=dochod_miesiac,
                skladka_zdrowotna=skladka_miesiac,
                przychod_narastajaco=przychod_narastajaco,
                koszty_narastajaco=koszty_narastajaco,
                dochod_narastajaco=dochod_narastajaco,
                dochod_po_stracie_narastajaco=dochod_do_zaliczki,
                skladka_zdrowotna_narastajaco=skladka_narastajaco,
                zaliczka_narastajaco=zaliczka_narastajaco_calk,
                zaliczka_biezaca=zaliczka_biezaca,
                zaliczki_nalezne_wczesniej=suma_naleznych_poprzednich,
                skladka_zdrowotna_zaplacona_narastajaco=skladka_zaplacona_narastajaco,
                zaliczki_zaplacone_narastajaco=wplaty.suma_zaplacona_za_okresy_do(
                    conn,
                    rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
                    rok=rok_efektywny,
                    do_miesiaca=miesiac,
                ),
                zaleglosc_skladki_zdrowotnej=zaleglosc_skladki,
                zaleglosc_zaliczek=zaleglosc_zaliczek,
                naleznosci_przed=tuple(naleznosci_poprzednie),
                miesiac_podstawy_skladki=miesiac_podstawy,
                dochod_podstawy_skladki=dochod_podstawy,
                skladki_spoleczne_miesiac=tryb_miesiaca.odliczenie_pit,
                kod_tytulu_skladek=tryb_miesiaca.kod_tytulu,
                skladki_reczne=tryb_miesiaca.reczna,
                skladki_wakacje=tryb_miesiaca.wakacje,
            )

        suma_naleznych_poprzednich += zaliczka_biezaca
        skladka_zaplacona_poprzednia = skladka_zaplacona_narastajaco
        odliczenie_spol_poprzednie = odliczenie_spol_narastajaco
        skladka_narastajaco_poprzednia = skladka_narastajaco
        miesiac_poprzedni = miesiac
        naleznosci_poprzednie.append((miesiac, skladka_miesiac, zaliczka_biezaca))

    assert wynik_docelowy is not None  # _zakres_miesiecy zawsze zawiera miesiac_docelowy
    return wynik_docelowy


def kwartal_platny_po_koncu(
    conn: sqlite3.Connection, miesiac: str, koniec_dzialalnosci: date, *, od_dzialalnosci: date | None
) -> bool:
    """Czy `miesiac` po końcu działalności niesie jeszcze zaliczkę PIT: miesiąc 3 kwartału, w którym działalność
    się skończyła, przy zaliczkach kwartalnych (art. 44 ust. 3g i 3h ustawy o PIT). Jej termin to 20. dzień
    miesiąca po kwartale, jak za pełny kwartał."""
    return (
        miesiac > koniec_dzialalnosci.strftime("%Y-%m")
        and miesiac == zaliczki_sposob.miesiac_3_kwartalu(koniec_dzialalnosci)
        and zaliczki_sposob.sposob_za_okres(conn, miesiac, od_dzialalnosci) == zaliczki_sposob.SPOSOB_KWARTALNE
    )


def wplaty_do_konca_dzialalnosci(
    conn: sqlite3.Connection, koniec_dzialalnosci: date | None, *, od_dzialalnosci: date | None
) -> str | None:
    """Ostatni miesiąc kwartału końca działalności, do którego liczą się wpłaty składek w zaliczce za ten kwartał.
    Dotyczy tylko kwartalnych zaliczek, gdy koniec wypada przed ostatnim miesiącem kwartału (jak w
    `kwartal_platny_po_koncu`, art. 44 ust. 3g i 3h ustawy o PIT). Składka zapłacona w tym kwartale, np. za luty
    w marcu, odlicza się wtedy w zaliczce za kwartał. W innym razie `None`: wpłaty liczą się do końca działalności."""
    if koniec_dzialalnosci is None:
        return None
    ostatni = zaliczki_sposob.miesiac_3_kwartalu(koniec_dzialalnosci)
    if koniec_dzialalnosci.strftime("%Y-%m") >= ostatni:
        return None
    if zaliczki_sposob.sposob_za_okres(conn, ostatni, od_dzialalnosci) != zaliczki_sposob.SPOSOB_KWARTALNE:
        return None
    return ostatni


def zaliczka_kwartalna_po_koncu(
    conn: sqlite3.Connection,
    rok: int,
    *,
    koniec_dzialalnosci: date | None,
    od_dzialalnosci: date | None,
) -> Decimal:
    """Zaliczka za kwartał, którego miesiąc 3 wypada po końcu działalności (art. 44 ust. 3g i 3h ustawy o PIT).
    Przebieg roczny kończy się przy końcu, więc ta zaliczka nie jest w `wynik_grudzien`, a musi być w należnych,
    żeby zgadzała się z zapłaconymi (rozliczenie per okres). Poza tym przypadkiem zero."""
    if koniec_dzialalnosci is None or koniec_dzialalnosci.year != rok:
        return Decimal("0")
    miesiac = zaliczki_sposob.miesiac_3_kwartalu(koniec_dzialalnosci)
    if not kwartal_platny_po_koncu(
        conn, miesiac, koniec_dzialalnosci, od_dzialalnosci=od_dzialalnosci
    ):
        return Decimal("0")
    wynik = wylicz_miesiac_zaliczki(
        conn,
        f"{rok}-01",
        miesiac,
        od_dzialalnosci=od_dzialalnosci,
        koniec_dzialalnosci=koniec_dzialalnosci,
    )
    return wynik.zaliczka_biezaca


def wylicz_miesiac_zaliczki(
    conn: sqlite3.Connection,
    miesiac_startowy: str,
    miesiac_docelowy: str,
    *,
    od_dzialalnosci: date | None,
    koniec_dzialalnosci: date | None,
) -> WynikMiesiaca:
    """Zaliczka PIT miesiąca dla widoku i wydruku. Do miesiąca końca działalności to
    `wylicz_narastajaco`. Po końcu zostaje tylko miesiąc z `kwartal_platny_po_koncu`: zaliczka za kwartał to
    podatek narastająco do miesiąca zakończenia minus zaliczki należne wcześniej, a składki i kwot miesiąca nie
    ma. Każdy inny miesiąc po końcu to odmowa `podatki.okres_po_zakonczeniu`.

    Koniec działalności idzie do silnika: w miesiącu zakończenia okres ubezpieczenia zamknięty w tym dniu obejmuje
    cały czas tytułu, więc wyliczenie nie odmawia, także gdy koniec wypada w środku miesiąca."""
    if koniec_dzialalnosci is None or miesiac_docelowy <= koniec_dzialalnosci.strftime("%Y-%m"):
        return wylicz_narastajaco(
            conn,
            miesiac_startowy,
            miesiac_docelowy,
            od_dzialalnosci=od_dzialalnosci,
            data_zakonczenia=koniec_dzialalnosci,
        )
    if not kwartal_platny_po_koncu(conn, miesiac_docelowy, koniec_dzialalnosci, od_dzialalnosci=od_dzialalnosci):
        raise PodatkiError(
            f"Działalność zakończyła się {koniec_dzialalnosci.isoformat()}, więc {miesiac_docelowy} jest po jej "
            "końcu. Za ten miesiąc nie ma zobowiązań ani składki zdrowotnej.",
            kod="podatki.okres_po_zakonczeniu",
        )
    miesiac_konca = koniec_dzialalnosci.strftime("%Y-%m")
    wynik = wylicz_narastajaco(
        conn,
        miesiac_startowy,
        miesiac_konca,
        od_dzialalnosci=od_dzialalnosci,
        data_zakonczenia=koniec_dzialalnosci,
        wplaty_do=wplaty_do_konca_dzialalnosci(conn, koniec_dzialalnosci, od_dzialalnosci=od_dzialalnosci),
    )
    rok = int(miesiac_docelowy[:4])
    zero = Decimal("0")
    return replace(
        wynik,
        miesiac=miesiac_docelowy,
        przychod=zero,
        koszty=zero,
        dochod=zero,
        skladka_zdrowotna=zero,
        miesiac_podstawy_skladki=miesiac_docelowy,
        dochod_podstawy_skladki=zero,
        skladki_spoleczne_miesiac=zero,
        skladki_reczne=False,
        skladki_wakacje=False,
        naleznosci_przed=wynik.naleznosci_przed + ((miesiac_konca, wynik.skladka_zdrowotna, zero),),
        zaliczka_biezaca=max(wynik.zaliczka_narastajaco - wynik.zaliczki_nalezne_wczesniej, zero),
        zaliczki_zaplacone_narastajaco=wplaty.suma_zaplacona_za_okresy_do(
            conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, rok=rok, do_miesiaca=miesiac_docelowy
        ),
        # Składka za miesiąc zakończenia jest już za okres poprzedni, więc niezapłacona jest zaległością.
        zaleglosc_skladki_zdrowotnej=max(
            wynik.skladka_zdrowotna_narastajaco
            - wplaty.suma_zaplacona_za_okresy_do(
                conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=rok, do_miesiaca=miesiac_konca
            ),
            zero,
        ),
    )


@dataclass(frozen=True)
class _PodzialNaleznosci:
    """Dług podzielony na część, której termin jeszcze nie minął, i resztę zaległą. Części w terminie niosą
    miesiąc, kwotę i termin każdej należności."""

    skladka_w_terminie: tuple[tuple[str, Decimal, date], ...]
    zaliczka_w_terminie: tuple[tuple[str, Decimal, date], ...]
    skladka_zalegla: Decimal
    zaliczka_zalegla: Decimal


def _rozdziel_dlug(
    dlug: Decimal, naleznosci: tuple[tuple[str, Decimal], ...], dzisiaj: date
) -> tuple[tuple[tuple[str, Decimal, date], ...], Decimal]:
    """Wpłaty idą od najstarszych należności, więc nieopłacona część leży w najnowszych miesiącach. Program idzie
    od najnowszego miesiąca wstecz i bierze każdy, którego termin jeszcze nie minął (`dzisiaj` nie jest po terminie).
    Termin rośnie z miesiącem, więc gdy jeden miesiąc jest po terminie, starsze też są. Reszta, której nie pokrywają
    miesiące w terminie, jest zaległością."""
    wiersze: list[tuple[str, Decimal, date]] = []
    pozostalo = dlug
    for miesiac, nalezne in reversed(naleznosci):
        if pozostalo <= 0:
            break
        termin = terminarz_model.termin_zaliczki_za_okres(miesiac).data
        if dzisiaj > termin:
            break
        kwota = min(pozostalo, nalezne)
        if kwota > 0:
            wiersze.append((miesiac, kwota, termin))
            pozostalo -= kwota
    return tuple(reversed(wiersze)), pozostalo


def _podziel_naleznosci(w: WynikMiesiaca, dzisiaj: date) -> _PodzialNaleznosci:
    skladka, skladka_zalegla = _rozdziel_dlug(
        w.zaleglosc_skladki_zdrowotnej,
        tuple((miesiac, skladka) for miesiac, skladka, _ in w.naleznosci_przed),
        dzisiaj,
    )
    zaliczka, zaliczka_zalegla = _rozdziel_dlug(
        w.zaleglosc_zaliczek,
        tuple((miesiac, zaliczka) for miesiac, _, zaliczka in w.naleznosci_przed),
        dzisiaj,
    )
    return _PodzialNaleznosci(skladka, zaliczka, skladka_zalegla, zaliczka_zalegla)


def _sekcja_do_zaplaty_w_terminie(podzial: _PodzialNaleznosci) -> str:
    """Należności, których termin jeszcze nie minął, z terminem każdego miesiąca. PUSTA, gdy takich nie ma,
    więc nagłówek też się nie pojawia."""
    wiersze = [
        f"| Składka zdrowotna za {miesiac}, do zapłaty do {termin.strftime('%d.%m.%Y')} | **{kwota} zł** |"
        for miesiac, kwota, termin in podzial.skladka_w_terminie
    ] + [
        f"| Zaliczka PIT-36L za {miesiac}, do zapłaty do {termin.strftime('%d.%m.%Y')} | **{kwota} zł** |"
        for miesiac, kwota, termin in podzial.zaliczka_w_terminie
    ]
    if not wiersze:
        return ""
    return (
        "## Do zapłaty w terminie\n\n"
        "Te kwoty nie są jeszcze zaległe. Każda ma termin podany w wierszu.\n\n"
        "| Pozycja | Kwota |\n|---|---|\n" + "\n".join(wiersze) + "\n\n"
    )


def _sekcja_zaleglosci(podzial: _PodzialNaleznosci, *, na_dzien: date) -> str:
    """Blok o zaległościach — PUSTY, gdy nie ma czego wykazać.

    Część długu, której termin jeszcze nie minął, idzie do sekcji „Do zapłaty w terminie”
    z terminem każdego miesiąca. Tutaj zostaje reszta, a po terminie cała kwota.

    Nagłówek „Zaległości" wypisywany bezwarunkowo, z dwoma zerami pod
    spodem, uczyłby czytelnika przewijać tę sekcję wzrokiem. Ma się
    pojawiać tylko wtedy, gdy naprawdę coś jest niezapłacone.

    Zaległość jest wykazana ODDZIELNIE od kwoty bieżącej celowo: odsetki
    liczy się od terminu KAŻDEJ zaległości osobno, więc zsumowanie jej z
    bieżącą zaliczką w jedną kwotę „do przelewu" ukryłoby fakt, że część
    tej kwoty jest już po terminie.

    Próg odsetek ZUS przychodzi z rejestru przepisów (1% minimalnego
    wynagrodzenia roku miesiąca docelowego), a nie ze stałej: w ustawie
    stała kwota stała tylko do 17.09.2021 r. i wydruk powtarzał ją jeszcze
    w 2026 r. Próg dla zaległości podatkowych nie jest liczbą z ustawy
    (trzykrotność opłaty operatora pocztowego), więc wydruk podaje przepis
    i każe sprawdzić cennik, zamiast zgadywać kwotę.

    `na_dzien` to 1. dzień miesiąca docelowego wydruku: minimalne
    wynagrodzenie ustala się na rok kalendarzowy, więc próg należy do
    roku tego miesiąca."""
    pozycje = []
    if podzial.skladka_zalegla > 0:
        pozycje.append(
            f"| Składka zdrowotna za okresy wymagalne | "
            f"**{podzial.skladka_zalegla} zł** |"
        )
    if podzial.zaliczka_zalegla > 0:
        pozycje.append(
            f"| Zaliczki PIT-36L za okresy wymagalne | "
            f"**{podzial.zaliczka_zalegla} zł** |"
        )
    if not pozycje:
        return ""

    # Próg czytany dopiero tutaj, nie przed pustą sekcją: wydruk bez
    # zaległości nie ma czego o progu pisać i nie może odmówić z powodu
    # braku minimalnego wynagrodzenia na ten rok.
    prog_odsetek_zus = rejestr_regul.prog_odsetek_zus(na_dzien)
    minimalne_wynagrodzenie = rejestr_regul.wartosc(
        rejestr_regul.MINIMALNE_WYNAGRODZENIE, na_dzien
    )
    rok = na_dzien.year
    wiersze = "\n".join(pozycje)
    return f"""## Zaległości — do zapłaty OSOBNO

Poniższe kwoty według ewidencji wpłat nie zostały opłacone. Nie sumuj ich
z kwotą bieżącą: odsetki za zwłokę liczy się od własnego terminu każdej
zaległości, więc jeden łączny przelew nie cofa odsetek ani nie zmienia dat.

| Pozycja | Kwota |
|---|---|
{wiersze}

ZUS nie nalicza odsetek za zwłokę, gdy ich wysokość nie przekracza 1%
minimalnego wynagrodzenia (art. 23 ust. 1a ustawy o systemie ubezpieczeń
społecznych): w {rok} r. to {formatuj_kwote(prog_odsetek_zus)} zł przy
wynagrodzeniu {formatuj_kwote(minimalne_wynagrodzenie)} zł. Próg liczy
się od kwoty odsetek, nie od samej zaległości. Dla zaległości podatkowych
(zaliczek) obowiązuje inny próg, z Ordynacji podatkowej (art. 54 § 1 pkt
5): trzykrotność opłaty operatora pocztowego za przesyłkę poleconą.
Program nie zna tej opłaty, więc sprawdź aktualny cennik przed wpłatą.

"""


def generuj_wydruk(
    conn: sqlite3.Connection,
    *,
    miesiac_startowy: str,
    miesiac_docelowy: str,
    nip_firmy: str,
    od_dzialalnosci: date | None = None,
    koniec_dzialalnosci: date | None,
    dzisiaj: date,
) -> str:
    """Wydruk czytelny dla człowieka:
    kwota zaliczki, mikrorachunek, dane do ręcznego wpisania w DRA.
    Program NIE wysyła niczego do urzędu — to jest
    fizyczny artefakt do przepisania przez właściciela.

    Ten wydruk jest tekstem PIT-36L, więc dotyczy WYŁĄCZNIE podatku
    liniowego — odmawia dla profilu wskazującego skalę, zamiast
    podpisać poprawnie policzoną (`wylicz_narastajaco` już to umie)
    zaliczkę skali nagłówkiem „PIT-36L (podatek liniowy 19%)". Skala
    rozlicza się na formularzu PIT-36 z inną strukturą.

    UWAGA: to jest wydruk ZALICZKI MIESIĘCZNEJ — dla niego skala
    nadal nie ma swojego tekstu, refuz zostaje. ROZLICZENIE ROCZNE
    (dopłata/zwrot za cały rok) skala już ma — `podatki.pit36_roczny.
    wylicz`/`formatuj_wydruk`. Nie mylić tych dwóch: ta funkcja liczy
    zaliczkę NARASTAJĄCO w trakcie roku, tamta rozlicza rok PO jego
    zamknięciu, dokładnie tak jak `pit36l_roczny` różni się od tej
    funkcji dla liniowca."""
    forma_wydruku = forma_w_okresie(conn, miesiac_docelowy, od_dzialalnosci)
    if forma_wydruku != "liniowy":
        raise PodatkiError(
            f"Profil podatkowy wskazuje formę {forma_wydruku!r} — ten wydruk "
            "istnieje wyłącznie dla podatku liniowego (tekst i wzór "
            "PIT-36L). Wydruk dla tej formy nie jest jeszcze napisany.", kod="podatki.forma_opodatkowania_nieobslugiwana"
        )
    w = wylicz_miesiac_zaliczki(
        conn,
        miesiac_startowy,
        miesiac_docelowy,
        od_dzialalnosci=od_dzialalnosci,
        koniec_dzialalnosci=koniec_dzialalnosci,
    )
    po_koncu = koniec_dzialalnosci is not None and miesiac_docelowy > koniec_dzialalnosci.strftime("%Y-%m")
    modul = stawki.pobierz_modul_stawek(int(miesiac_docelowy[:4]))
    start_okna = start_w_roku_docelowym(miesiac_startowy, miesiac_docelowy)
    # Okno zaliczki zaczyna się w styczniu roku wydruku, więc zaległości z
    # lat wcześniejszych nie wchodzą ani do kwot, ani do sekcji zaległości.
    # Jedno miejsce prawdy o nich to `uslugi.zaleglosci` (AGENTS.md, reguła 4).
    zdanie_o_latach_wczesniejszych = (
        f"Zaległości z lat przed {miesiac_docelowy[:4]} nie są liczone na tym "
        "wydruku — patrz `rozliczenie zaleglosci`.\n\n"
        if start_okna != miesiac_startowy
        else ""
    )

    # Minimum czytane z rejestru na 1. dzień MIESIĄCA DOCELOWEGO, a nie ze
    # stałej modułu stawek. Stała jest odczytem rejestru na środek roku
    # kalendarzowego, więc dla stycznia podaje kwotę nowego roku
    # składkowego: wydruk za 2026-01 twierdził „nie mniej niż 432,54 zł"
    # przy składce policzonej z minimum 314,96 zł. Dwa odczyty tego samego
    # przepisu w jednej tabeli to dokładnie ten defekt, który ten wydruk
    # miał przestać mieć.
    pierwszy_dzien_docelowego = date(int(miesiac_docelowy[:4]), int(miesiac_docelowy[5:7]), 1)
    minimum_miesiaca = rejestr_regul.wartosc(
        rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, pierwszy_dzien_docelowego
    )
    stawka_miesiaca = rejestr_regul.wartosc(
        rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA, pierwszy_dzien_docelowego
    )

    podzial = _podziel_naleznosci(w, dzisiaj)
    sekcja_w_terminie = _sekcja_do_zaplaty_w_terminie(podzial)
    sekcja_zaleglosci = _sekcja_zaleglosci(podzial, na_dzien=pierwszy_dzien_docelowego)

    # Miesiąc podstawy sprzed rozpoczęcia działalności nie jest miesiącem
    # o zerowym dochodzie — jest miesiącem, w którym firmy nie było. ZUS
    # uzasadnia tę składkę wprost brakiem dochodu z miesiąca poprzedniego
    # (art. 81 ust. 2d). Wiersz „0,00 zł" mówiłby o księdze nieprawdę.
    wiersz_podstawy = (
        f"| Dochód za {w.miesiac_podstawy_skladki} (podstawa naliczenia) "
        f"| {w.dochod_podstawy_skladki} zł |"
        if w.miesiac_podstawy_skladki >= miesiac_startowy
        else (
            f"| Podstawa naliczenia | brak — w {w.miesiac_podstawy_skladki} "
            "działalności jeszcze nie było, więc obowiązuje minimum |"
        )
    )

    # Dobrowolne składki wspólnika przy etacie: to samo wyjaśnienie co na ekranie i na stronie zaliczki.
    akapit_wspolnika = ""
    if not po_koncu:
        wyjasnienie_wspolnika = podatki_skladki_spoleczne.zdanie_o_dobrowolnych_skladkach_wspolnika(
            conn, w.miesiac, w.kod_tytulu_skladek
        ).strip()
        akapit_wspolnika = f"{wyjasnienie_wspolnika}\n\n" if wyjasnienie_wspolnika else ""
    if po_koncu:
        skladki_wiersz = f"{w.skladki_spoleczne_miesiac} zł (po zakończeniu działalności nie ma składek)"
        sekcja_dra = f"""## Składka zdrowotna i DRA

Nie dotyczy: działalność zakończyła się {koniec_dzialalnosci}, więc za {w.miesiac} nie ma składki
zdrowotnej ani DRA. Zaliczka wyżej to zaliczka za kwartał, policzona narastająco do miesiąca
zakończenia; termin to 20. dzień miesiąca po kwartale (w dzień wolny najbliższy dzień roboczy).
"""
    elif not w.kod_tytulu_skladek:
        skladki_wiersz = (
            f"{w.skladki_spoleczne_miesiac} zł (w {w.miesiac} działalność jest zawieszona w całości, "
            "nie ma tytułu do składek)"
        )
        sekcja_dra = f"""## Składka zdrowotna i DRA

Nie dotyczy: w {w.miesiac} działalność jest zawieszona w całości, więc za ten miesiąc nie płacisz
składek za siebie i nie składasz za siebie DRA (art. 36a ust. 2 i 3 ustawy o systemie ubezpieczeń
społecznych).
"""
    else:
        # Zdanie o DRA podaje podstawę składki z `dochod_podstawy_skladki`, tę samą, którą liczy składka
        # miesiąca następnego: dochód miesiąca `w.dochod` do niej nie wchodzi (narastanie i odliczenia).
        # W miesiącu zakończenia działalności składki następnego miesiąca nie ma, więc zdania i jego podstawy
        # nie liczy się wcale (`dochod_podstawy_skladki` nie zna końca okresu ubezpieczenia).
        zdanie_o_nastepnej = ""
        if koniec_dzialalnosci is None or w.miesiac != koniec_dzialalnosci.strftime("%Y-%m"):
            dochod_do_skladki = dochod_podstawy_skladki(conn, w.miesiac, od_dzialalnosci=od_dzialalnosci)
            zdanie_o_nastepnej = (
                f" Dochód za {w.miesiac} ({formatuj_kwote(dochod_do_skladki)} zł) wejdzie do składki za\n"
                "miesiąc następny."
            )
        skladki_wiersz = (
            f"{w.skladki_spoleczne_miesiac} zł (odliczenie za {w.miesiac}, kod tytułu "
            f"{podatki_kody_tytulu.do_czytania_albo_brak(w.kod_tytulu_skladek)})"
        )
        sekcja_dra = f"""## Dane do DRA (składka zdrowotna, ePłatnik PUE ZUS)

| Pozycja | Kwota |
|---|---|
{wiersz_podstawy}
| Stawka | {stawka_miesiaca * 100}% dochodu, nie mniej niż {minimum_miesiaca} zł |
| **Składka zdrowotna za {w.miesiac}** | **{w.skladka_zdrowotna} zł** |
| Kod tytułu ubezpieczenia | {podatki_kody_tytulu.do_czytania_albo_brak(w.kod_tytulu_skladek)} (tryb rozstrzyga kartoteka: zbieg — wyłącznie zdrowotne, pełny ZUS albo ulga — wg kodu i zapisów) |

Podstawą jest dochód narastająco od początku roku do miesiąca **poprzedzającego**
ten, za który składka jest należna (art. 81 ust. 2c ustawy o świadczeniach opieki
zdrowotnej) — dlatego w wierszu wyżej stoi {w.miesiac_podstawy_skladki}, a nie
{w.miesiac}.{zdanie_o_nastepnej}

Złożenie DRA: plik KEDU z programu (`zus dra-kedu --okres {w.miesiac}`) i
import w ePłatniku (PUE/eZUS) — import i wysyłkę robi właściciel, program
nie wysyła. Przyjęcie KEDU 5.7 przez ePłatnik nie jest jeszcze sprawdzone. Termin: 20. dzień miesiąca następnego (przesuwany na
najbliższy dzień roboczy, jeśli 20. wypada w dzień wolny).
"""

    return f"""# Zaliczka PIT-36L i dane do DRA — {w.miesiac}

Dokument roboczy wygenerowany programem. Program NIE wysyła niczego do
urzędu ani do ZUS — poniższe kwoty służą do ręcznego przelewu i ręcznego
wypełnienia deklaracji.

## Zaliczka na PIT-36L (podatek liniowy {modul.PIT_LINIOWY_STAWKA * 100}%)

| Pozycja | Kwota |
|---|---|
| Przychód narastająco ({start_okna} – {w.miesiac}) | {w.przychod_narastajaco} zł |
| Koszty uzyskania przychodu narastająco | {w.koszty_narastajaco} zł |
| Składki społeczne z działalności | {skladki_wiersz} |
| Dochód narastająco | {w.dochod_narastajaco} zł |
| Składka zdrowotna należna narastająco | {w.skladka_zdrowotna_narastajaco} zł |
| Składka zdrowotna ZAPŁACONA (ewidencja wpłat, wg dnia przelewu) | {w.skladka_zdrowotna_zaplacona_narastajaco} zł |
| Odliczenie składki zdrowotnej (limit roczny {modul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY} zł) | {obliczenia.odliczenie_skladki_zdrowotnej(w.skladka_zdrowotna_zaplacona_narastajaco, limit_roczny=modul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY)} zł |
| Zaliczka narastająco ({modul.PIT_LINIOWY_STAWKA * 100}%, zaokrąglona do pełnych zł) | {w.zaliczka_narastajaco} zł |
| Zaliczka należna za poprzednie miesiące | {w.zaliczki_nalezne_wczesniej} zł |
| Zaliczki ZAPŁACONE za okresy do {w.miesiac} (ewidencja wpłat) | {w.zaliczki_zaplacone_narastajaco} zł |
| **Zaliczka do zapłaty za {w.miesiac}** | **{w.zaliczka_biezaca} zł** |

{akapit_wspolnika}Wpłata: przelew na **mikrorachunek podatkowy** (generowany na
podatki.gov.pl z NIP {nip_firmy}) — **bez żadnej deklaracji** (PIT-5/PIT-5L
zniesione w 2007 r., zaliczkę się tylko wylicza i wpłaca).

Jeżeli kwota do zapłaty wynosi 0 zł — **nie wpłacasz i nie informujesz
urzędu**.

{sekcja_dra}
{sekcja_w_terminie}{zdanie_o_latach_wczesniejszych}{sekcja_zaleglosci}## Zastrzeżenie

Kwoty policzone z zapisów KPIR zamkniętych i otwartych do dnia
wygenerowania tego pliku. Jeżeli po wygenerowaniu doszły nowe wpisy do
któregoś z miesięcy narastających — wygeneruj wydruk ponownie przed
wpłatą.

{textwrap.fill(ZASTRZEZENIE_SKLADKA_NALEZNA_NIE_ZAPLACONA, width=70)}

{textwrap.fill(ZASTRZEZENIE_ZALICZKI_NALEZNE_NIE_ZAPLACONE, width=70)}
"""
