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

#: Punkty art. 12 ust. 1, które ewidencja przyjmuje, z kluczem stawki w rejestrze.
#: Punkt 1 ma dwie reguły pod jednym kluczem (granica 31.12.2026/1.01.2027).
STAWKI_PUNKTOW: dict[str, str] = {
    "1": rr.RYCZALT_STAWKA_PKT_1,
    "2": rr.RYCZALT_STAWKA_PKT_2,
    "2a": rr.RYCZALT_STAWKA_PKT_2A,
    "2b": rr.RYCZALT_STAWKA_PKT_2B,
    "3": rr.RYCZALT_STAWKA_PKT_3,
    "5": rr.RYCZALT_STAWKA_PKT_5,
    "6": rr.RYCZALT_STAWKA_PKT_6,
    "7": rr.RYCZALT_STAWKA_PKT_7,
}

#: Punkty, których program nie przyjmuje w tej wersji. Każda odmowa niesie
#: przepis, żeby użytkownik wiedział, czego szukać w ustawie, a nie tylko że
#: program „nie umie".
ODMOWY_PUNKTOW: dict[str, str] = {
    "1b": (
        "Punkt 1 lit. b art. 12 ust. 1 ustawy o zryczałtowanym podatku "
        "dochodowym (od 1.01.2027 r.: najem, dzierżawa i własność intelektualna "
        "od podmiotu powiązanego, 17%; Dz.U. 2026 poz. 1585 art. 3 pkt 3) nie jest "
        "jeszcze obsługiwany. Wpis nie został zapisany."
    ),
    "4": (
        "Punkt 4 art. 12 ust. 1 ustawy o zryczałtowanym podatku dochodowym "
        "(8,5% do 100 000 zł i 12,5% od nadwyżki; od 1.01.2027 r. 15% od nadwyżki "
        "dla podmiotu powiązanego, Dz.U. 2026 poz. 1585 art. 3 pkt 3) wymaga progu "
        "100 000 zł liczonego narastająco w roku, którego program jeszcze nie "
        "prowadzi. Wpis nie został zapisany."
    ),
    "8": (
        "Punkt 8 art. 12 ust. 1 ustawy o zryczałtowanym podatku dochodowym "
        "(2% przychodów z art. 6 ust. 1d) nie ma wartości w schemacie JPK_EWP(4): "
        "pole K_9 przyjmuje 17, 15, 14, 12.5, 12, 10, 8.5, 5.5 i 3. Wpis nie został "
        "zapisany."
    ),
}


def stawka_punktu(punkt: str, na_dzien: date) -> Decimal:
    """Stawka ułamkowa punktu art. 12 ust. 1 na dzień uzyskania przychodu
    (np. `0.17`). Odmawia `PodatkiError`, gdy punkt jest poza tą wersją albo
    nie istnieje; brak wartości w rejestrze na ten dzień też jest odmową."""
    if punkt in ODMOWY_PUNKTOW:
        raise PodatkiError(ODMOWY_PUNKTOW[punkt], kod=KOD_PUNKT_NIEOBSLUGIWANY)
    klucz = STAWKI_PUNKTOW.get(punkt)
    if klucz is None:
        raise PodatkiError(
            f"Nie ma punktu {punkt!r} w art. 12 ust. 1 ustawy o zryczałtowanym podatku "
            f"dochodowym. Punkty przyjmowane przez program: {', '.join(STAWKI_PUNKTOW)}.",
            kod=KOD_PUNKT_NIEZNANY,
        )
    return rr.wartosc(klucz, na_dzien)


def stawka_procent_tekst(stawka: Decimal) -> str:
    """Stawka jako napis procentu bez zbędnych zer (`17`, `8.5`, `3`, `10`).

    Format `f` zamiast `str`: `Decimal("10")` po `normalize()` daje `1E+1`,
    a schemat JPK_EWP(4) w polu K_9 takiej notacji nie przyjmie."""
    return format((stawka * 100).normalize(), "f")


KOD_BRAK_PRZECIETNEGO_WYNAGRODZENIA = "ryczalt.brak_przecietnego_wynagrodzenia"

#: Przeciętne miesięczne wynagrodzenie w sektorze przedsiębiorstw w IV kwartale
#: roku poprzedniego (art. 5 pkt 31 ustawy o świadczeniach), podstawa składki
#: zdrowotnej ryczałtu za dany rok składki. Kwotę ogłasza Prezes GUS w M.P.
#: Obwieszczenie za IV kwartał roku R wychodzi w styczniu R+1, więc składka za R+1
#: nie może się policzyć wcześniej. Rok bez wpisu odmawia. Kwoty nie ma w
#: rejestrze reguł (`podatki/rejestr_regul.py`): brak na rok oznaczałby brak
#: całego roku dla `podatki/stawki.py`.
PRZECIETNE_WYNAGRODZENIE_IV_KW: dict[int, Decimal] = {
    # Obwieszczenie Prezesa GUS z 22.01.2026, M.P. 2026 poz. 117: 9228,64 zł.
    2026: Decimal("9228.64"),
}

_GROSZ = Decimal("0.01")


def przecietne_wynagrodzenie_iv_kw(rok: int) -> Decimal:
    """Kwota z obwieszczenia GUS dla składki zdrowotnej ryczałtu za `rok`. Rok bez wpisu odmawia."""
    wartosc_roku = PRZECIETNE_WYNAGRODZENIE_IV_KW.get(rok)
    if wartosc_roku is None:
        raise PodatkiError(
            f"Składka zdrowotna ryczałtu za {rok} r. liczy się od przeciętnego wynagrodzenia "
            f"w IV kwartale {rok - 1} r. (obwieszczenie Prezesa GUS w Monitorze Polskim, art. 5 pkt 31 "
            f"ustawy o świadczeniach). Program nie ma tej kwoty. Obwieszczenie ogłasza się w styczniu "
            f"{rok} r.; po publikacji kwotę dopisuje się do PRZECIETNE_WYNAGRODZENIE_IV_KW. "
            "Nie liczy się kwotą z innego roku.",
            kod=KOD_BRAK_PRZECIETNEGO_WYNAGRODZENIA,
        )
    return wartosc_roku


def _procent_przecietnego(przychody_narastajaco: Decimal, na_dzien: date) -> Decimal:
    """Procent przeciętnego wynagrodzenia dla przychodów narastająco (art. 81 ust. 2e i 2f):
    do progu niskiego (włącznie) 60 %, powyżej niskiego do wysokiego (włącznie) 100 %,
    powyżej wysokiego 180 %."""
    if przychody_narastajaco <= rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROG_NISKI, na_dzien):
        return rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROCENT_NISKI, na_dzien)
    if przychody_narastajaco <= rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROG_WYSOKI, na_dzien):
        return rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROCENT_SREDNI, na_dzien)
    return rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROCENT_WYSOKI, na_dzien)


def skladka_zdrowotna_ryczalt_miesieczna(rok: int, przychody_narastajaco: Decimal) -> Decimal:
    """Składka za jeden miesiąc podlegania ubezpieczeniu (art. 81 ust. 2f ustawy o świadczeniach).

    `przychody_narastajaco` to przychody z działalności od 1 stycznia do końca miesiąca, za który
    składka. Przepis mówi „od początku roku kalendarzowego” i nie wskazuje końca okresu; przyjęto
    koniec miesiąca, którego składka dotyczy. Podstawa to procent przeciętnego wynagrodzenia
    z IV kwartału roku poprzedniego, składka to 9 % podstawy (art. 79 ust. 1). Kwoty do grosza."""
    na_dzien = date(rok, 1, 1)
    wynagrodzenie = przecietne_wynagrodzenie_iv_kw(rok)
    procent = _procent_przecietnego(przychody_narastajaco, na_dzien)
    podstawa = (wynagrodzenie * procent).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    stawka = rr.wartosc(rr.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA, na_dzien)
    return (podstawa * stawka).quantize(_GROSZ, rounding=ROUND_HALF_UP)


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
    zaplacona_narastajaco: Decimal, odliczona_wczesniej: Decimal, przychod_miesiaca: Decimal
) -> Decimal:
    """Odliczenie za miesiąc z art. 11 ust. 1a: 50 % składek zdrowotnych zapłaconych
    narastająco w roku, minus to, co odliczono w poprzednich miesiącach. Nie więcej niż
    przychód miesiąca i nie poniżej zera; nadwyżka przechodzi na kolejne miesiące, bo
    odliczenie dotyczy składek zapłaconych w roku, a nie w miesiącu."""
    limit_roku = (zaplacona_narastajaco * Decimal("0.5")).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    return max(min(limit_roku - odliczona_wczesniej, przychod_miesiaca), Decimal("0")).quantize(
        _GROSZ, rounding=ROUND_HALF_UP
    )


def zaliczka_miesieczna(przychody: Sequence[tuple[Decimal, Decimal]], odliczenie: Decimal) -> Decimal:
    """Ryczałt za miesiąc (art. 21 ust. 1): kwota każdego wiersza ewidencji razy jego stawka
    (`przychody` to pary kwota, stawka ułamkowa). Odliczenie z art. 11 ust. 1a rozkłada się
    na wiersze proporcjonalnie do kwot (art. 11 ust. 3). Wynik do grosza, nigdy poniżej zera:
    miesiąc bez dodatniego przychodu nie daje zwrotu podatku."""
    razem = sum((kwota for kwota, _ in przychody), Decimal("0"))
    if razem <= 0:
        return Decimal("0.00")
    podatek = sum(
        ((kwota - odliczenie * kwota / razem) * stawka for kwota, stawka in przychody),
        Decimal("0"),
    )
    return max(podatek, Decimal("0")).quantize(_GROSZ, rounding=ROUND_HALF_UP)
