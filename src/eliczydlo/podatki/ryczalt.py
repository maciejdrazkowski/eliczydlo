"""Ryczałt od przychodów ewidencjonowanych: które punkty art. 12 ust. 1 program
zapisuje w ewidencji i jaką stawkę im przypisuje.

Stawkę czyta się z rejestru reguł na dzień uzyskania przychodu. Punkty, których
program nie liczy, dostają ODMOWĘ z przepisem, a nie brak wiedzy: rejestr ich
nie zawiera celowo, a odmowa mówi, dlaczego wpisu nie ma. Kod odmowy zostaje
stały, żeby okno i strona rozpoznawały ją bez czytania treści.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import rejestr_regul as rr

KOD_PUNKT_NIEOBSLUGIWANY = "ryczalt.punkt_nieobslugiwany"
KOD_PUNKT_NIEZNANY = "ryczalt.punkt_nieznany"
KOD_FLAGA_NIE_DOTYCZY = "ryczalt.flaga_powiazania_nie_dotyczy"
KOD_1B_BEZ_FLAGI = "ryczalt.pkt_1b_bez_powiazania"
KOD_PUNKT_OD_LAT = "ryczalt.punkt_jeszcze_nieobowiazuje"
KOD_PKT_4_PROG = "ryczalt.pkt_4_przekracza_prog"

#: Punkt 4 ma stawkę zależną od progu narastającego w roku, więc nie ma stałej stawki
#: w `STAWKI_PUNKTOW`; `stawka_wpisu` liczy ją z przychodów punktu 4 wcześniej w roku.
PUNKT_PROGOWY = "4"
#: Punkt 1 lit. b (17 %) dotyczy tylko najmu, dzierżawy i podobnych umów o własność intelektualną od podmiotu
#: powiązanego. Zwykły najem rzeczy lub lokalu idzie w punkcie 4.
PUNKT_1B = "1b"

#: Punkty art. 12 ust. 1 o stałej stawce, które ewidencja przyjmuje, z kluczem stawki
#: w rejestrze. Punkt 1 ma dwie reguły pod jednym kluczem (granica 31.12.2026/1.01.2027).
STAWKI_PUNKTOW: dict[str, str] = {
    "1": rr.RYCZALT_STAWKA_PKT_1,
    "1b": rr.RYCZALT_STAWKA_PKT_1B,
    "2": rr.RYCZALT_STAWKA_PKT_2,
    "2a": rr.RYCZALT_STAWKA_PKT_2A,
    "2b": rr.RYCZALT_STAWKA_PKT_2B,
    "3": rr.RYCZALT_STAWKA_PKT_3,
    "5": rr.RYCZALT_STAWKA_PKT_5,
    "6": rr.RYCZALT_STAWKA_PKT_6,
    "7": rr.RYCZALT_STAWKA_PKT_7,
}

#: Wszystkie punkty, które ewidencja przyjmuje (stałe stawki i punkt 4 z progiem).
PUNKTY_PRZYJMOWANE: tuple[str, ...] = (*STAWKI_PUNKTOW, PUNKT_PROGOWY)

#: Punkty, których program nie przyjmuje w tej wersji. Każda odmowa niesie
#: przepis, żeby użytkownik wiedział, czego szukać w ustawie, a nie tylko że
#: program „nie umie".
ODMOWY_PUNKTOW: dict[str, str] = {
    "8": (
        "Punkt 8 art. 12 ust. 1 ustawy o zryczałtowanym podatku dochodowym "
        "(2% przychodów z art. 6 ust. 1d) nie ma wartości w schemacie JPK_EWP(4): "
        "pole K_9 przyjmuje 17, 15, 14, 12.5, 12, 10, 8.5, 5.5 i 3. Wpis nie został "
        "zapisany."
    ),
}


def termin_oswiadczenia_o_ryczalcie(miesiac: str) -> date:
    """Ustawowy termin oświadczenia o wyborze ryczałtu (art. 9 ust. 1 ustawy o ryczałcie) dla roku,
    w którym przypadał pierwszy przychód (`miesiac`, 'RRRR-MM').

    Przepis: „do 20. dnia miesiąca następującego po miesiącu, w którym podatnik osiągnął pierwszy
    przychód z tego tytułu w roku podatkowym, albo do końca roku podatkowego, jeżeli pierwszy taki
    przychód osiągnął w grudniu roku podatkowego” (t.j. Dz.U. 2025 poz. 843).

    Data jest USTAWOWA; przesunięcie na dzień roboczy robi wołający (art. 12 § 5 Ordynacji)."""
    rok = int(miesiac[:4])
    nr = int(miesiac[5:7])
    if nr == 12:
        return date(rok, 12, 31)
    return date(rok, nr + 1, 20)


def stawka_punktu(punkt: str, na_dzien: date) -> Decimal:
    """Stawka ułamkowa punktu o stałej stawce na dzień uzyskania przychodu
    (np. `0.17`). Odmawia `PodatkiError`, gdy punkt jest poza tą wersją albo
    nie istnieje; brak wartości w rejestrze na ten dzień też jest odmową.
    Punktu 4 tu nie ma: jego stawka zależy od progu, patrz `stawka_wpisu`."""
    if punkt in ODMOWY_PUNKTOW:
        raise PodatkiError(ODMOWY_PUNKTOW[punkt], kod=KOD_PUNKT_NIEOBSLUGIWANY)
    klucz = STAWKI_PUNKTOW.get(punkt)
    if klucz is None:
        raise PodatkiError(
            f"Nie ma punktu {punkt!r} w art. 12 ust. 1 ustawy o zryczałtowanym podatku "
            f"dochodowym. Punkty przyjmowane przez program: {', '.join(PUNKTY_PRZYJMOWANE)}.",
            kod=KOD_PUNKT_NIEZNANY,
        )
    return _stawka_obowiazujaca(
        klucz,
        na_dzien,
        f"Punkt {punkt} art. 12 ust. 1 nie ma stawki na {na_dzien.isoformat()}.",
        KOD_PUNKT_OD_LAT,
    )


def _stawka_obowiazujaca(klucz: str, na_dzien: date, komunikat: str, kod: str) -> Decimal:
    """Wartość reguły na dzień; brak wartości to odmowa z komunikatem tej funkcji, nie z rejestru."""
    try:
        return rr.wartosc(klucz, na_dzien)
    except PodatkiError as blad:
        raise PodatkiError(komunikat, kod=kod) from blad


def stawka_wpisu(
    punkt: str,
    *,
    kwota: Decimal,
    na_dzien: date,
    podmiot_powiazany: bool,
    przychod_pkt_4_przed: Decimal,
) -> Decimal:
    """Stawka wpisu ewidencji (ułamek) dla punktu, kwoty i flagi podmiotu powiązanego.

    `przychod_pkt_4_przed` to suma przychodów punktu 4 w tym roku wpisanych przed tym wpisem
    (chronologicznie). Flaga podmiotu powiązanego dotyczy tylko punktów 1b i 4; punkt 1b bez
    flagi to odmowa, bo ten punkt z definicji dotyczy wyłącznie podmiotu powiązanego."""
    if punkt == PUNKT_PROGOWY:
        return _stawka_pkt_4(
            kwota=kwota,
            na_dzien=na_dzien,
            podmiot_powiazany=podmiot_powiazany,
            przed=przychod_pkt_4_przed,
        )
    if podmiot_powiazany and punkt != PUNKT_1B:
        raise PodatkiError(
            "Flaga podmiotu powiązanego dotyczy tylko punktów 1b i 4 art. 12 ust. 1. "
            f"Punkt {punkt} nie ma tej flagi; zdejmij ją albo zmień punkt.",
            kod=KOD_FLAGA_NIE_DOTYCZY,
        )
    if punkt == PUNKT_1B:
        if not podmiot_powiazany:
            raise PodatkiError(
                "Punkt 1 lit. b (17%) dotyczy tylko najmu, dzierżawy i podobnych umów o własność "
                "intelektualną od podmiotu powiązanego. Jeżeli to taka umowa: Zaznacz flagę "
                "podmiotu powiązanego. Zwykły najem rzeczy lub lokalu wpisz w punkcie 4.",
                kod=KOD_1B_BEZ_FLAGI,
            )
        return _stawka_obowiazujaca(
            rr.RYCZALT_STAWKA_PKT_1B,
            na_dzien,
            "Punkt 1 lit. b art. 12 ust. 1 obowiązuje od 1.01.2027 r. (Dz.U. 2026 poz. 1585 art. 3 pkt 3). "
            "Przychód z wcześniejszego roku nie przyjmuje tego punktu.",
            KOD_PUNKT_OD_LAT,
        )
    return stawka_punktu(punkt, na_dzien)


def prog_pkt_4(na_dzien: date) -> Decimal:
    """Próg punktu 4 w roku (art. 12 ust. 1 pkt 4): przychód, od którego wyżej płaci się stawkę wyższą."""
    return rr.wartosc(rr.RYCZALT_PROG_PKT_4, na_dzien)


def stawka_niska_pkt_4(na_dzien: date) -> Decimal:
    """Stawka punktu 4 do progu w procentach (8,5), w tej samej jednostce co `stawka_procent` wiersza ewidencji,
    więc porównanie z wierszem nie wymaga przeliczenia. Rejestr trzyma ułamek (0,085), zamiana jest tylko tutaj."""
    return rr.wartosc(rr.RYCZALT_STAWKA_PKT_4_NISKA, na_dzien) * 100


def _stawka_pkt_4(*, kwota: Decimal, na_dzien: date, podmiot_powiazany: bool, przed: Decimal) -> Decimal:
    """Punkt 4: 8,5% do progu narastająco w roku, 12,5% od nadwyżki, a od 1.01.2027 15% od nadwyżki
    dla podmiotu powiązanego. Wpis, który przekracza próg, odmawia: stawka pliku JPK_EWP(4) jest
    jedna na wiersz, więc rozbicie kwoty między dwie stawki zrobi człowiek, dzieląc wpis na dwa."""
    prog = rr.wartosc(rr.RYCZALT_PROG_PKT_4, na_dzien)
    if podmiot_powiazany:
        # Flaga przed 2027 jest odmową nawet poniżej progu: 15% to stawka od 1.01.2027.
        _stawka_obowiazujaca(
            rr.RYCZALT_STAWKA_PKT_4_POWIAZANY,
            na_dzien,
            "Flaga podmiotu powiązanego przy punkcie 4 obowiązuje od 1.01.2027 r. "
            "(Dz.U. 2026 poz. 1585 art. 3 pkt 3).",
            KOD_PUNKT_OD_LAT,
        )
    if przed + kwota <= prog:
        return rr.wartosc(rr.RYCZALT_STAWKA_PKT_4_NISKA, na_dzien)
    if przed < prog:
        raise PodatkiError(
            f"Wpis punktu 4 przekracza próg {prog} zł narastająco w roku (przed wpisem "
            f"{przed} zł, wpis {kwota} zł). Stawka 8,5% i 12,5% dzieli się między wiersze, "
            "a plik JPK_EWP(4) ma jedną stawkę na wiersz: wpisz część do progu i resztę "
            "osobnym wpisem o tej samej dacie uzyskania.",
            kod=KOD_PKT_4_PROG,
        )
    if podmiot_powiazany:
        return rr.wartosc(rr.RYCZALT_STAWKA_PKT_4_POWIAZANY, na_dzien)
    return rr.wartosc(rr.RYCZALT_STAWKA_PKT_4_WYSOKA, na_dzien)


def stawka_procent_tekst(stawka: Decimal) -> str:
    """Stawka jako napis procentu bez zbędnych zer (`17`, `8.5`, `3`, `10`).

    Format `f` zamiast `str`: `Decimal("10")` po `normalize()` daje `1E+1`,
    a schemat JPK_EWP(4) w polu K_9 takiej notacji nie przyjmie."""
    return format((stawka * 100).normalize(), "f")


_GROSZ = Decimal("0.01")


#: Przeciętne wynagrodzenie z IV kwartału roku poprzedniego, z którego liczy się podstawa składki
#: zdrowotnej ryczałtu, czyta się z rejestru reguł. Obwieszczenie na rok R ogłasza się w styczniu R, więc
#: rok bez wpisu w rejestrze odmawia `podatki.brak_reguly`, a nie liczy kwotą z innego roku.
def przecietne_wynagrodzenie_iv_kw(rok: int) -> Decimal:
    """Kwota z obwieszczenia GUS dla składki zdrowotnej ryczałtu za `rok`."""
    return rr.wartosc(rr.RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW, date(rok, 1, 1))


def _procent_przecietnego(przychody_narastajaco: Decimal, na_dzien: date) -> Decimal:
    """Procent przeciętnego wynagrodzenia dla przychodów narastająco (art. 81 ust. 2e i 2f):
    do progu niskiego (włącznie) 60 %, powyżej niskiego do wysokiego (włącznie) 100 %,
    powyżej wysokiego 180 %."""
    if przychody_narastajaco <= rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROG_NISKI, na_dzien):
        return rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROCENT_NISKI, na_dzien)
    if przychody_narastajaco <= rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROG_WYSOKI, na_dzien):
        return rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROCENT_SREDNI, na_dzien)
    return rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROCENT_WYSOKI, na_dzien)


def podstawa_zdrowotna_ryczalt_miesieczna(rok: int, przychody_narastajaco: Decimal) -> Decimal:
    """Podstawa wymiaru składki za jeden miesiąc (art. 81 ust. 2f ustawy o świadczeniach): procent
    przeciętnego wynagrodzenia z IV kwartału roku poprzedniego dla przychodów narastająco. Do grosza."""
    na_dzien = date(rok, 1, 1)
    wynagrodzenie = przecietne_wynagrodzenie_iv_kw(rok)
    procent = _procent_przecietnego(przychody_narastajaco, na_dzien)
    return (wynagrodzenie * procent).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def stawka_zdrowotna_ryczalt(rok: int) -> Decimal:
    """Stawka składki zdrowotnej, 9 % (art. 79 ust. 1), z rejestru na 1 stycznia roku."""
    return rr.wartosc(rr.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA, date(rok, 1, 1))


def skladka_zdrowotna_ryczalt_miesieczna(rok: int, przychody_narastajaco: Decimal) -> Decimal:
    """Składka za jeden miesiąc podlegania ubezpieczeniu (art. 81 ust. 2f ustawy o świadczeniach).

    `przychody_narastajaco` to przychody z działalności od 1 stycznia do końca miesiąca, za który
    składka. Przepis mówi „od początku roku kalendarzowego” i nie wskazuje końca okresu; przyjęto
    koniec miesiąca, którego składka dotyczy. Składka to 9 % podstawy z
    `podstawa_zdrowotna_ryczalt_miesieczna` (art. 79 ust. 1). Kwoty do grosza."""
    podstawa = podstawa_zdrowotna_ryczalt_miesieczna(rok, przychody_narastajaco)
    return (podstawa * stawka_zdrowotna_ryczalt(rok)).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def podstawa_roczna_zdrowotna_ryczalt(rok: int, miesiace: int, przychody_roku: Decimal) -> Decimal:
    """Roczna podstawa wymiaru składki zdrowotnej ryczałtu (art. 81 ust. 2e): liczba miesięcy
    podlegania ubezpieczeniu razy kwota z procentem przeciętnego wynagrodzenia dla przychodów roku.
    Zaokrąglenie do grosza po mnożeniu."""
    if not 0 <= miesiace <= 12:
        raise PodatkiError(
            f"Liczba miesięcy podlegania ubezpieczeniu musi być z zakresu 0–12, podano {miesiace}.",
            kod="ryczalt.zdrowotna_miesiace",
        )
    na_dzien = date(rok, 1, 1)
    wynagrodzenie = przecietne_wynagrodzenie_iv_kw(rok)
    procent = _procent_przecietnego(przychody_roku, na_dzien)
    return (wynagrodzenie * procent * miesiace).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def skladka_roczna_zdrowotna_ryczalt(rok: int, miesiace: int, przychody_roku: Decimal) -> Decimal:
    """Roczna składka zdrowotna ryczałtu (art. 81 ust. 2e i 2g): podstawa z
    `podstawa_roczna_zdrowotna_ryczalt` razy stawka 9 %, do grosza. Dopłata to ta kwota
    minus składki zapłacone w roku; odejmuje ją wołający."""
    podstawa = podstawa_roczna_zdrowotna_ryczalt(rok, miesiace, przychody_roku)
    stawka = rr.wartosc(rr.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA, date(rok, 1, 1))
    return (podstawa * stawka).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def odliczenie_zdrowotnej(
    zaplacona_narastajaco: Decimal, odliczona_wczesniej: Decimal, przychod_miesiaca: Decimal, rok: int
) -> Decimal:
    """Odliczenie za miesiąc z art. 11 ust. 1a: udział z rejestru (50 %) składek zdrowotnych zapłaconych
    narastająco w roku, minus to, co odliczono w poprzednich miesiącach. Nie więcej niż
    przychód miesiąca i nie poniżej zera; nadwyżka przechodzi na kolejne miesiące, bo
    odliczenie dotyczy składek zapłaconych w roku, a nie w miesiącu."""
    udzial = rr.wartosc(rr.RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL, date(rok, 1, 1))
    limit_roku = (zaplacona_narastajaco * udzial).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    return max(min(limit_roku - odliczona_wczesniej, przychod_miesiaca), Decimal("0")).quantize(
        _GROSZ, rounding=ROUND_HALF_UP
    )


def odliczenie_zdrowotnej_roku(zaplacona_w_roku: Decimal, przychod_roku: Decimal, rok: int) -> Decimal:
    """Odliczenie w zeznaniu rocznym (poz. 105 PIT-28) z art. 11 ust. 1a: udział z rejestru (50 %) składek zdrowotnych
    zapłaconych w roku, nie więcej niż przychód roku z art. 6 ust. 1. Nadwyżka ponad przychód przepada.
    Zaliczki miesięczne mogą odliczyć mniej, bo miesiąc nie odlicza więcej niż swój przychód; różnicę
    rozlicza zeznanie jako nadpłatę albo dopłatę."""
    udzial = rr.wartosc(rr.RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL, date(rok, 1, 1))
    limit = (zaplacona_w_roku * udzial).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    return max(min(limit, przychod_roku), Decimal("0")).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def podatek_miesiaca(przychody: Sequence[tuple[Decimal, Decimal]], odliczenie: Decimal) -> Decimal:
    """Ryczałt za miesiąc przed obcięciem do zera (art. 21 ust. 1), do grosza. Jest ujemny, gdy korekty
    w miesiącu przewyższają jego przychód. Kwartał (art. 21 ust. 1a) liczy się z tych wartości, więc korekta
    w jednym miesiącu zmniejsza podatek pozostałych miesięcy kwartału.
    `przychody` to pary kwota, stawka ułamkowa. Odliczenie z art. 11 ust. 1a rozkłada się na wiersze
    proporcjonalnie do kwot (art. 11 ust. 3). Gdy suma kwot miesiąca nie jest dodatnia, odliczenie tego
    miesiąca wynosi 0 (`odliczenie_zdrowotnej` tnie je do przychodu miesiąca), więc liczą się same stawki."""
    razem = sum((kwota for kwota, _ in przychody), Decimal("0"))
    if razem > 0:
        podatek = sum(
            ((kwota - odliczenie * kwota / razem) * stawka for kwota, stawka in przychody),
            Decimal("0"),
        )
    else:
        podatek = sum((kwota * stawka for kwota, stawka in przychody), Decimal("0"))
    return podatek.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def zaliczka_miesieczna(przychody: Sequence[tuple[Decimal, Decimal]], odliczenie: Decimal) -> Decimal:
    """Ryczałt do wpłaty za miesiąc (art. 21 ust. 1): `podatek_miesiaca` do grosza, nigdy poniżej zera.
    Miesiąc bez dodatniego przychodu nie daje zwrotu podatku."""
    if sum((kwota for kwota, _ in przychody), Decimal("0")) <= 0:
        return Decimal("0.00")
    return max(podatek_miesiaca(przychody, odliczenie), Decimal("0.00"))
