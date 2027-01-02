"""Reguły odliczeń od dochodu: IKZE (limit zależy od działalności) i ulga rehabilitacyjna (limity na rodzaj wydatku)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_odliczenia import (
    DaneIkze,
    DaneOdliczen,
    DaneRehabilitacji,
    DarowiznaRoku,
    RodzajDarowizny,
    RodzajRehabilitacji,
    WydatekRehabilitacyjny,
)
from eliczydlo.moduly.pit.podstawy import (
    DU_2026_1541_ART_5_1,
    DU_2026_1541_ART_5_2,
    PIT_26_1_2B,
    PIT_26_1_2C,
    PIT_26_1_6,
    PIT_26_1_6A,
    PIT_26_1_9C,
    PIT_26_5,
    PIT_26_6B,
    PIT_26_6D,
    PIT_26_6F,
    PIT_26_7A_3A,
    PIT_26_7A_7,
    PIT_26_7A_8,
    PIT_26_7A_12,
    PIT_26_7A_14,
    PIT_26_7B,
    PIT_26_7D,
    PIT_26_7E,
    PIT_30C_2_3,
    RYCZALT_11_1,
    RYCZALT_11_2,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_spolka
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Odliczenie IKZE działa od 1 kwietnia 2026 r., wcześniejsze dni dają odmowę braku reguły.
OD = date(2026, 4, 1)

KODY_ODMOW: tuple[str, ...] = (
    "pit.kwota_ujemna",
    "pit.rehabilitacja_brak_odpowiedzi",
    "pit.leki_brak_miesiaca",
    "pit.dofinansowanie_za_duze",
    "pit.internet_brak_roku",
    "pit.internet_brak_prawa",
    "pit.darowizna_brak_odpowiedzi",
    "pit.darowizna_brak_ilosci",
)


def odliczenie_ikze(r: Rachunek, d: DaneIkze) -> Obliczenie:
    if d.wplaty < 0:
        raise Odmowa(
            "pit.kwota_ujemna",
            "Wpłaty na IKZE nie mogą być ujemne.",
            "Wpisz sumę wpłat w roku bez wypłat transferowych.",
            pole="wplaty",
        )
    podstawa = _podstawa(r.cechy.opodatkowanie)
    wplaty = r.dana("wplaty", "Wpłaty na IKZE w roku", d.wplaty, Jednostka.ZL)
    limit = _limit(r, d)
    # Bez zaokrągleń: limit z obwieszczenia ma grosze i wynik ma je zachować.
    odliczenie = r.mniejsza("odliczenie", "Odliczenie z wpłat na IKZE", wplaty, limit, przepisy=(podstawa,))
    ponad_limit = r.roznica("ponad_limit", "Wpłaty ponad limit", wplaty, odliczenie, przepisy=(podstawa,))
    return r.wynik(odliczenie, ponad_limit)


def _limit(r: Rachunek, d: DaneIkze) -> Kwota:
    # Limit osoby z działalnością przyjmuje się, gdy prowadziła ją choć jeden dzień roku,
    # bo przepis nie dzieli limitu na miesiące.
    if d.prowadzi_dzialalnosc:
        return r.przepis("pit.ikze_limit_dzialalnosc")
    return r.przepis("pit.ikze_limit_ogolny")


def _podstawa(opodatkowanie: Opodatkowanie) -> Podstawa:
    # Ta sama reguła liczy każdą formę, ale powołuje się na przepis tej formy, bo każda ma inny artykuł.
    match opodatkowanie:
        case Opodatkowanie.SKALA:
            return PIT_26_1_2B
        case Opodatkowanie.LINIOWY:
            return PIT_30C_2_3
        case Opodatkowanie.RYCZALT:
            return RYCZALT_11_1
        case _:
            raise ValueError(f"Odliczenie IKZE nie ma podstawy dla opodatkowania {opodatkowanie.name}.")


ODLICZENIE_IKZE = Wybor[DaneIkze](
    klucz="pit.odliczenie_ikze",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), odliczenie_ikze, Okno(OD, None)),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)), odliczenie_ikze, Okno(OD, None)),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)), odliczenie_ikze, Okno(OD, None)),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)


# Przy podatku liniowym odlicza się tylko wpłaty i składki z art. 30c ust. 2, a ulgi rehabilitacyjnej tam nie ma.
def _brak_liniowy(od: date) -> Brak:
    return Brak(
        gdy=Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)),
        stan=Stan.NIE_DOTYCZY,
        kod="pit.odliczenie_nie_dla_liniowego",
        komunikat="Tego odliczenia nie ma przy podatku liniowym.",
        co_dalej="Ulgę rehabilitacyjną rozlicza się na skali albo przy ryczałcie.",
        okno=Okno(od, None),
    )


# Pieluchomajtki, przewodnik, pies i samochód mają wspólny limit na każdy rodzaj, według art. 26 ust. 7a.
_LIMITOWANE: tuple[tuple[RodzajRehabilitacji, str, str, Podstawa], ...] = (
    (RodzajRehabilitacji.PIELUCHOMAJTKI, "pieluchomajtki", "pieluchomajtki i podobne wyroby", PIT_26_7A_3A),
    (RodzajRehabilitacji.PRZEWODNIK, "przewodnik", "przewodnik osoby niewidomej albo niepełnosprawnej", PIT_26_7A_7),
    (RodzajRehabilitacji.PIES_ASYSTUJACY, "pies", "pies asystujący", PIT_26_7A_8),
    (RodzajRehabilitacji.SAMOCHOD, "samochod", "używanie samochodu osobowego", PIT_26_7A_14),
)


def ulga_rehabilitacyjna(r: Rachunek, d: DaneRehabilitacji) -> Obliczenie:
    _sprawdz_odpowiedzi(d)
    pary = tuple((w, _wklad(r, n, w)) for n, w in enumerate(d.wydatki))
    limit = r.przepis("pit.rehabilitacja_limit")
    prog = r.przepis("pit.leki_prog_miesieczny")
    ograniczone: list[Kwota] = []
    for rodzaj, klucz, nazwa, podstawa in _LIMITOWANE:
        suma = r.suma(f"suma.{klucz}", f"Suma wydatków: {nazwa}", *_kwoty(pary, rodzaj), przepisy=(podstawa,))
        ograniczone.append(r.mniejsza(klucz, f"Odliczenie: {nazwa}", suma, limit, przepisy=(podstawa,)))
    nadwyzki = tuple(_leki_miesiaca(r, pary, miesiac, prog) for miesiac in _miesiace_lekow(d.wydatki))
    bez_limitu = r.suma(
        "bez_limitu", "Wydatki bez limitu", *_kwoty(pary, RodzajRehabilitacji.BEZ_LIMITU), przepisy=(PIT_26_1_6,)
    )
    odliczenie = r.suma(
        "odliczenie",
        "Ulga rehabilitacyjna",
        *ograniczone,
        *nadwyzki,
        bez_limitu,
        przepisy=(_podstawa_ulgi(r.cechy.opodatkowanie),),
    )
    return r.wynik(odliczenie)


def _sprawdz_odpowiedzi(d: DaneRehabilitacji) -> None:
    # Każde pytanie ma odpowiedź, bo program nie zakłada „tak” za podatnika.
    for n, w in enumerate(d.wydatki):
        if w.orzeczenie is None:
            raise Odmowa(
                "pit.rehabilitacja_brak_odpowiedzi",
                "Brakuje odpowiedzi o orzeczeniu albo dochodzie osoby z niepełnosprawnością.",
                "Uzupełnij pole.",
                pole=f"wydatki.{n}.orzeczenie",
                przepisy=(PIT_26_7D,),
            )
        if w.dochod_osoby_w_limicie is None:
            raise Odmowa(
                "pit.rehabilitacja_brak_odpowiedzi",
                "Brakuje odpowiedzi o orzeczeniu albo dochodzie osoby z niepełnosprawnością.",
                "Uzupełnij pole.",
                pole=f"wydatki.{n}.dochod_osoby_w_limicie",
                przepisy=(PIT_26_7E,),
            )
        if w.rodzaj is RodzajRehabilitacji.LEKI and w.miesiac is None:
            raise Odmowa(
                "pit.leki_brak_miesiaca",
                "Wydatek na leki nie ma miesiąca.",
                "Podaj miesiąc, bo próg 100 zł liczy się co miesiąc.",
                pole=f"wydatki.{n}.miesiac",
                przepisy=(PIT_26_7A_12,),
            )
        if w.dofinansowanie > w.kwota:
            raise Odmowa(
                "pit.dofinansowanie_za_duze",
                "Dofinansowanie jest większe niż wydatek.",
                "Popraw kwotę.",
                pole=f"wydatki.{n}.dofinansowanie",
                przepisy=(PIT_26_7B,),
            )


def _wklad(r: Rachunek, n: int, w: WydatekRehabilitacyjny) -> Kwota:
    # Prawo bada się osobno dla każdego wydatku: odmowa jednego nie zeruje pozostałych.
    kwota = r.dana(f"wydatki.{n}.kwota", "Wydatek rehabilitacyjny", w.kwota, Jednostka.ZL)
    dofinansowanie = r.dana(f"wydatki.{n}.dofinansowanie", "Dofinansowanie wydatku", w.dofinansowanie, Jednostka.ZL)
    if w.orzeczenie is not True:
        return r.zero(
            f"wydatki.{n}.bez_prawa",
            "Wydatek bez prawa do ulgi",
            "Brak orzeczenia o niepełnosprawności, więc wydatek się nie odlicza.",
            (PIT_26_7D,),
        )
    if w.dochod_osoby_w_limicie is not True:
        return r.zero(
            f"wydatki.{n}.bez_prawa",
            "Wydatek bez prawa do ulgi",
            "Dochód osoby na utrzymaniu przekracza limit, więc wydatek się nie odlicza.",
            (PIT_26_7E,),
        )
    return r.roznica(
        f"wydatki.{n}.netto", "Wydatek po odjęciu dofinansowania", kwota, dofinansowanie, przepisy=(PIT_26_7B,)
    )


def _kwoty(
    pary: tuple[tuple[WydatekRehabilitacyjny, Kwota], ...], rodzaj: RodzajRehabilitacji
) -> tuple[Kwota, ...]:
    return tuple(kwota for w, kwota in pary if w.rodzaj is rodzaj)


def _miesiace_lekow(wydatki: tuple[WydatekRehabilitacyjny, ...]) -> tuple[int, ...]:
    miesiace = {w.miesiac for w in wydatki if w.rodzaj is RodzajRehabilitacji.LEKI and w.miesiac is not None}
    return tuple(sorted(miesiace))


def _leki_miesiaca(
    r: Rachunek, pary: tuple[tuple[WydatekRehabilitacyjny, Kwota], ...], miesiac: int, prog: Kwota
) -> Kwota:
    # Próg 100 zł liczy się z sumy jednego miesiąca, bo przepis odnosi go do wydatków w danym miesiącu.
    mm = f"{miesiac:02d}"
    kwoty = tuple(kwota for w, kwota in pary if w.rodzaj is RodzajRehabilitacji.LEKI and w.miesiac == miesiac)
    suma = r.suma(f"leki.suma.{mm}", f"Leki w miesiącu {mm}", *kwoty, przepisy=(PIT_26_7A_12,))
    ponad = r.porownaj(
        f"leki_ponad_prog.{mm}", f"Leki w miesiącu {mm} ponad próg", suma, Relacja.WIEKSZE, prog,
        przepisy=(PIT_26_7A_12,),
    )
    if ponad:
        return r.roznica(f"leki.{mm}", f"Nadwyżka leków w miesiącu {mm}", suma, prog, przepisy=(PIT_26_7A_12,))
    return r.zero(
        f"leki.{mm}",
        f"Nadwyżka leków w miesiącu {mm}",
        "Wydatki na leki w tym miesiącu nie przekraczają progu.",
        (PIT_26_7A_12,),
    )


def _podstawa_ulgi(opodatkowanie: Opodatkowanie) -> Podstawa:
    # Ryczałt powołuje się na swój przepis, bo jego odliczenie wynika z innej ustawy niż skala.
    match opodatkowanie:
        case Opodatkowanie.SKALA:
            return PIT_26_1_6
        case Opodatkowanie.RYCZALT:
            return RYCZALT_11_1
        case _:
            raise ValueError(f"Ulga rehabilitacyjna nie ma podstawy dla opodatkowania {opodatkowanie.name}.")


ULGA_REHABILITACYJNA = Wybor[DaneRehabilitacji](
    klucz="pit.ulga_rehabilitacyjna",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), ulga_rehabilitacyjna, Okno(OD, None)),
        _brak_liniowy(OD),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)), ulga_rehabilitacyjna, Okno(OD, None)),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

def odliczenia_od_dochodu(r: Rachunek, d: DaneOdliczen) -> Obliczenie:
    zwiazki = _zwiazki(r, d.zwiazki)
    internet = _internet(r, d)
    w_limicie, odrebne = _darowizny(r, d.darowizny)
    dochod = r.dana("dochod", "Dochód z art. 9 przed składkami", d.dochod, Jednostka.ZL)
    limit = _limit_darowizn(r, dochod)
    podstawy = _podstawy(r, RYCZALT_11_2, PIT_26_5)
    suma = r.suma("darowizny.suma", "Darowizny w limicie", *w_limicie, przepisy=podstawy)
    darowizny = r.mniejsza("darowizny", "Darowizny do odliczenia", suma, limit, przepisy=podstawy)
    spoza_limitu = r.suma(
        "darowizny_odrebne",
        "Darowizny spoza limitu",
        *odrebne,
        przepisy=_podstawy(r, RYCZALT_11_2, PIT_26_6B, PIT_26_6D),
    )
    return r.wynik(zwiazki, internet, darowizny, spoza_limitu)


def _podstawy(r: Rachunek, ryczaltowa: Podstawa, *skala: Podstawa) -> tuple[Podstawa, ...]:
    # Ryczałt odlicza te kwoty na mocy swojej ustawy, więc powołuje się na jej przepis zamiast na art. 26.
    if r.cechy.opodatkowanie is Opodatkowanie.RYCZALT:
        return (ryczaltowa,)
    return skala


def _sprawdz_nieujemna(wartosc: Decimal, pole: str) -> None:
    if wartosc < 0:
        raise Odmowa("pit.kwota_ujemna", "Kwota nie może być ujemna.", "Wpisz kwotę z dokumentu.", pole=pole)


def _zwiazki(r: Rachunek, zwiazki: Decimal) -> Kwota:
    _sprawdz_nieujemna(zwiazki, "zwiazki")
    podstawy = _podstawy(r, RYCZALT_11_1, PIT_26_1_2C)
    zaplacone = r.dana("zwiazki.zaplacone", "Składki zapłacone na związki zawodowe", zwiazki, Jednostka.ZL)
    limit = r.przepis("pit.zwiazki_limit", jako="zwiazki.limit")
    return r.mniejsza("zwiazki", "Składki na związki do odliczenia", zaplacone, limit, przepisy=podstawy)


def _internet(r: Rachunek, d: DaneOdliczen) -> Kwota:
    _sprawdz_nieujemna(d.internet, "internet")
    if d.internet == 0:
        return r.zero(
            "internet",
            "Odliczenie za internet",
            "Nie ma wydatków na internet w tym roku.",
            _podstawy(r, RYCZALT_11_1, PIT_26_1_6A),
        )
    if d.internet_pierwszy_rok is None:
        raise Odmowa(
            "pit.internet_brak_roku",
            "Nie podano pierwszego roku ulgi na internet.",
            "Podaj rok, za który odliczono ją pierwszy raz.",
            pole="internet_pierwszy_rok",
        )
    pierwszy = d.internet_pierwszy_rok
    rok = r.dzien.year
    # Od 2027 r. ulgę zachowuje tylko ten, kto zaczął ją w 2026 r. i odlicza ją w 2027 r. (DU/2026/1541 art. 5).
    przejsciowa = r.obowiazuje("pit.internet_bez_ulgi")
    if przejsciowa:
        prawo = (pierwszy, rok) == (2026, 2027)
        limit_na = date(pierwszy, 12, 31)
        podstawy = _podstawy(r, DU_2026_1541_ART_5_2, PIT_26_1_6A, DU_2026_1541_ART_5_1)
    else:
        # Ulga trwa dwa kolejne lata podatkowe, więc zeznanie przypada na rok pierwszy albo na następny.
        prawo = rok in (pierwszy, pierwszy + 1)
        limit_na = r.dzien
        podstawy = _podstawy(r, RYCZALT_11_1, PIT_26_1_6A)
    if not prawo:
        raise Odmowa(
            "pit.internet_brak_prawa",
            "Ulga na internet nie przysługuje w tym roku.",
            "Usuń ten wpis. Ulga trwa dwa kolejne lata, a za 2027 r. zostaje tylko temu, kto zaczął w 2026 r.",
            pole="internet_pierwszy_rok",
        )
    r.ustal(
        "internet_prawo",
        "Prawo do ulgi na internet",
        True,
        "Zeznanie przypada na rok pierwszy albo na kolejny rok ulgi.",
        podstawy,
    )
    wydatki = r.dana("internet.wydatki", "Wydatki na internet w roku", d.internet, Jednostka.ZL)
    limit = r.przepis("pit.internet_limit", limit_na, jako="internet.limit")
    return r.mniejsza("internet", "Odliczenie za internet", wydatki, limit, przepisy=podstawy)


def _darowizny(
    r: Rachunek, darowizny: tuple[DarowiznaRoku, ...]
) -> tuple[tuple[Kwota, ...], tuple[Kwota, ...]]:
    w_limicie: list[Kwota] = []
    odrebne: list[Kwota] = []
    for nr, darowizna in enumerate(darowizny):
        kwota = _darowizna(r, nr, darowizna)
        if darowizna.rodzaj is RodzajDarowizny.ODREBNA:
            odrebne.append(kwota)
        else:
            w_limicie.append(kwota)
    return tuple(w_limicie), tuple(odrebne)


def _darowizna(r: Rachunek, nr: int, darowizna: DarowiznaRoku) -> Kwota:
    klucz = f"darowizna.{nr}"
    if darowizna.rodzaj is RodzajDarowizny.KREW:
        return _krew(r, nr, darowizna.litry)
    if darowizna.kwota is None:
        raise Odmowa(
            "pit.darowizna_brak_ilosci",
            "Brak ilości krwi albo kwoty darowizny.",
            "Uzupełnij pole.",
            pole=f"darowizny.{nr}.kwota",
        )
    _sprawdz_nieujemna(darowizna.kwota, f"darowizny.{nr}.kwota")
    if darowizna.obdarowany_wylaczony is None:
        raise Odmowa(
            "pit.darowizna_brak_odpowiedzi",
            "Nie wiadomo, komu przekazano darowiznę albo czy jest w kosztach.",
            "Uzupełnij wskazane pole przy tej darowiźnie.",
            pole=f"darowizny.{nr}.obdarowany_wylaczony",
        )
    if darowizna.w_kosztach is None:
        raise Odmowa(
            "pit.darowizna_brak_odpowiedzi",
            "Nie wiadomo, komu przekazano darowiznę albo czy jest w kosztach.",
            "Uzupełnij wskazane pole przy tej darowiźnie.",
            pole=f"darowizny.{nr}.w_kosztach",
        )
    if darowizna.obdarowany_wylaczony or darowizna.w_kosztach:
        # Darowizna na osobę fizyczną albo na wyłączony podmiot, a także już zaliczona do kosztów, nie obniża dochodu.
        return r.zero(
            klucz,
            "Darowizna bez odliczenia",
            "Obdarowany jest wyłączony albo darowizna jest kosztem.",
            _podstawy(r, RYCZALT_11_2, PIT_26_5, PIT_26_6F),
        )
    return r.dana(klucz, "Darowizna", darowizna.kwota, Jednostka.ZL)


def _krew(r: Rachunek, nr: int, litry: Decimal | None) -> Kwota:
    if litry is None:
        raise Odmowa(
            "pit.darowizna_brak_ilosci",
            "Brak ilości krwi albo kwoty darowizny.",
            "Uzupełnij pole.",
            pole=f"darowizny.{nr}.litry",
        )
    _sprawdz_nieujemna(litry, f"darowizny.{nr}.litry")
    podstawy = _podstawy(r, RYCZALT_11_1, PIT_26_1_9C)
    # Krew nie ma obdarowanego ani kosztu, więc o nie się nie pyta. Silnik nie zna jednostki litra, a kilogram
    # ma tę samą postać liczby, więc ilość idzie jako kilogramy. Etykieta w śladzie wymaga jednostki litra.
    ilosc = r.dana(f"darowizna.{nr}.litry", "Litry oddanej krwi", litry, Jednostka.KILOGRAMY)
    # Rok oddania krwi jest rokiem zeznania, więc rekompensatę i mnożnik czyta się z dnia zeznania.
    rekompensata = r.przepis("pit.krew_rekompensata", jako=f"darowizna.{nr}.rekompensata")
    mnoznik = r.przepis("pit.krew_mnoznik", jako=f"darowizna.{nr}.mnoznik")
    wartosc = r.iloczyn(
        f"darowizna.{nr}.wartosc", "Rekompensata razy litry razy mnożnik", rekompensata, ilosc, mnoznik,
        przepisy=podstawy,
    )
    return r.zaokraglij(f"darowizna.{nr}", "Darowizna krwi", wartosc, Zaokraglenie.GROSZ_OD_POLOWY, podstawy)


def _limit_darowizn(r: Rachunek, dochod: Kwota) -> Kwota:
    podstawy = _podstawy(r, RYCZALT_11_2, PIT_26_5)
    udzial = r.przepis("pit.darowizny_limit_udzial", jako="darowizny.udzial")
    surowy = r.iloczyn("darowizny.limit_surowy", "Udział procentowy dochodu", dochod, udzial, przepisy=podstawy)
    zaokraglony = r.zaokraglij(
        "darowizny.limit_zaokraglony", "Limit darowizn do groszy", surowy, Zaokraglenie.GROSZ_OD_POLOWY, podstawy,
    )
    # Strata nie daje limitu darowizn, więc dolną granicą limitu jest zero.
    zero = r.zero("darowizny.limit_zero", "Zero jako dolna granica limitu", "Limit darowizn nie jest ujemny.", podstawy)
    return r.wieksza("darowizny.limit", "Limit darowizn", zaokraglony, zero, przepisy=podstawy)


ODLICZENIA_OD_DOCHODU = Wybor[DaneOdliczen](
    klucz="pit.odliczenia_od_dochodu",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), odliczenia_od_dochodu, Okno(OD, None)),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)),
            stan=Stan.NIE_DOTYCZY,
            kod="pit.odliczenie_nie_dla_liniowego",
            komunikat="Tego odliczenia nie ma przy podatku liniowym.",
            co_dalej="Darowiznę na kształcenie zawodowe rozlicza zeznanie PIT-36L.",
            okno=Okno(OD, None),
        ),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)), odliczenia_od_dochodu, Okno(OD, None)),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneIkze] | Wybor[DaneRehabilitacji] | Wybor[DaneOdliczen], ...] = (
    ODLICZENIE_IKZE,
    ULGA_REHABILITACYJNA,
    ODLICZENIA_OD_DOCHODU,
)
