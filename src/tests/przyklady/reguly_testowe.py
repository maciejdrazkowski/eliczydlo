"""Trzy reguły testowe dla przykładów: ZUS, próg zaliczki i termin. Sprawdzają silnik, nie są regułami programu."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

ART_18_1 = Podstawa("DU/2018/646", "art. 18 ust. 1")
ART_18_2 = Podstawa("DU/2018/646", "art. 18 ust. 2")
ART_18_3 = Podstawa("DU/2018/646", "art. 18 ust. 3")
ART_8_6A = Podstawa("DU/1998/887", "art. 8 ust. 6a")
ART_6_1_PKT_5 = Podstawa("DU/1998/887", "art. 6 ust. 1 pkt 5")
ART_13_PKT_4 = Podstawa("DU/1998/887", "art. 13 pkt 4")
ART_18AA_1 = Podstawa("DU/1998/887", "art. 18aa ust. 1")
ART_18AA_2 = Podstawa("DU/1998/887", "art. 18aa ust. 2")
ART_18A_1 = Podstawa("DU/1998/887", "art. 18a ust. 1")
ART_18A_2_PKT_1 = Podstawa("DU/1998/887", "art. 18a ust. 2 pkt 1")
ART_18A_2_PKT_2 = Podstawa("DU/1998/887", "art. 18a ust. 2 pkt 2")
ART_44_3_1 = Podstawa("DU/1991/350", "art. 44 ust. 3 pkt 1")
ART_27_1 = Podstawa("DU/1991/350", "art. 27 ust. 1")


def _wymagane[T](wartosc: T | None, pole: str) -> T:
    if wartosc is None:
        raise ValueError(f"Reguła wymaga pola {pole}, a przykład go nie podaje.")
    return wartosc


@dataclass(frozen=True, slots=True)
class DaneZus:
    poczatek_dzialalnosci: date | None
    dzialalnosc_w_ostatnich_60_miesiacach: bool | None
    praca_dla_bylego_pracodawcy: bool | None
    ubezpieczenie_rolnicze_art_5a: bool | None
    inny_tytul_do_ubezpieczen: bool | None
    rezygnacja_z_ulgi_na_start: bool | None
    dzien_zgloszenia_do_ubezpieczen: date | None
    objecie_ubezpieczeniami_od: date | None
    podstawa_zadeklarowana: Decimal | None


def zus_podstawa_regula(
    *,
    relacja: Relacja = Relacja.MNIEJSZE,
    uwzglednij_ulge: bool = True,
    udzial: Decimal | None = None,
) -> Callable[[Rachunek, DaneZus], Obliczenie]:
    """Reguła podstawy preferencyjnej. Parametry są tylko do wariantów błędnych w testach."""

    def podstawa_preferencyjna(r: Rachunek, d: DaneZus) -> Obliczenie:
        praca = d.praca_dla_bylego_pracodawcy
        if praca is None:
            raise Odmowa(
                kod="zus.brak_odpowiedzi",
                komunikat="Nie wiadomo, czy działalność jest wykonywana na rzecz byłego pracodawcy.",
                co_dalej="Odpowiedz na pytanie o byłego pracodawcę.",
                pole="praca_dla_bylego_pracodawcy",
                przepisy=(ART_18A_2_PKT_2,),
            )
        dzialalnosc = _wymagane(d.dzialalnosc_w_ostatnich_60_miesiacach, "dzialalnosc_w_ostatnich_60_miesiacach")
        rolnicze = _wymagane(d.ubezpieczenie_rolnicze_art_5a, "ubezpieczenie_rolnicze_art_5a")
        rezygnacja = _wymagane(d.rezygnacja_z_ulgi_na_start, "rezygnacja_z_ulgi_na_start")
        inny = _wymagane(d.inny_tytul_do_ubezpieczen, "inny_tytul_do_ubezpieczen")
        poczatek = _wymagane(d.poczatek_dzialalnosci, "poczatek_dzialalnosci")
        prawo = not (dzialalnosc or praca or rolnicze)
        r.ustal(
            "prawo_do_ulgi", "Prawo do ulgi na start", prawo,
            "Brak przeszkód z art. 18 ust. 3 i art. 18a ust. 2 pkt 1.", (ART_18_1, ART_18_3),
        )

        if uwzglednij_ulge and prawo and not rezygnacja:
            # Ulga trwa od początku działalności, więc objęcie ubezpieczeniami nie jest tu potrzebne.
            ulga = r.przepis("zus.ulga_na_start_okres")
            po_ulge = r.przesun("po_uldze", "Koniec ulgi na start", poczatek, ulga, (ART_18_1,))
            w_ulge = r.porownaj_dni(
                "w_uldze", "Dzień w ulgi na start", r.dzien, Relacja.MNIEJSZE, po_ulge, (ART_18_1,),
            )
            obowiazek = inny or not w_ulge
            r.ustal(
                "obowiazek_spoleczny", "Obowiązek ubezpieczeń społecznych", obowiazek,
                "Ulga trwa, a inny tytuł nie zachodzi.", (ART_18_1, ART_8_6A),
            )
            return r.wynik()

        zgloszenie = _wymagane(d.dzien_zgloszenia_do_ubezpieczen, "dzien_zgloszenia_do_ubezpieczen")
        objecie = _wymagane(d.objecie_ubezpieczeniami_od, "objecie_ubezpieczeniami_od")
        objecie_po_zgloszeniu = r.porownaj_dni(
            "objecie_po_zgloszeniu", "Objęcie nie wcześniej niż zgłoszenie",
            objecie, Relacja.NIE_MNIEJSZE, zgloszenie, (ART_18AA_2,),
        )
        objecie_po_rozpoczeciu = r.porownaj_dni(
            "objecie_po_rozpoczeciu", "Objęcie nie wcześniej niż rozpoczęcie działalności",
            objecie, Relacja.NIE_MNIEJSZE, poczatek, (ART_13_PKT_4,),
        )
        obowiazek = inny or not prawo or (rezygnacja and objecie_po_zgloszeniu and objecie_po_rozpoczeciu)
        r.ustal(
            "obowiazek_spoleczny", "Obowiązek ubezpieczeń społecznych", obowiazek,
            "Rezygnacja z ulgi albo brak prawa do niej.", (ART_18_2, ART_6_1_PKT_5),
        )

        miesiace = r.przepis("zus.preferencyjna_okres")
        po_okresie = r.przesun(
            "po_okresie_preferencji", "Koniec okresu preferencji", objecie, miesiace, (ART_18AA_1, ART_18A_1),
        )
        w_okresie = r.porownaj_dni(
            "w_okresie_preferencji", "Dzień w okresie preferencji",
            r.dzien, Relacja.MNIEJSZE, po_okresie, (ART_18AA_1,),
        )
        preferencja = w_okresie and not dzialalnosc and not praca
        r.ustal(
            "preferencja", "Okres preferencji", preferencja,
            "Dzień w okresie i brak działalności z art. 18a ust. 2.",
            (ART_18A_1, ART_18A_2_PKT_1, ART_18A_2_PKT_2),
        )
        if not preferencja:
            return r.wynik()

        minimalne = r.przepis("rdzen.minimalne_wynagrodzenie")
        if udzial is None:
            udzial_kwota = r.przepis("zus.preferencyjna_podstawa_udzial")
        else:
            udzial_kwota = r.dana("zus.preferencyjna_podstawa_udzial", "Udział w minimum", udzial, Jednostka.ULAMEK)
        minimum = r.iloczyn(
            "minimum", "Najniższa podstawa", minimalne, udzial_kwota,
            przepisy=(ART_18A_1, *minimalne.przepisy),
        )
        zadeklarowana = r.dana(
            "zadeklarowana", "Zadeklarowana podstawa",
            _wymagane(d.podstawa_zadeklarowana, "podstawa_zadeklarowana"), Jednostka.ZL,
        )
        za_niska = r.porownaj(
            "za_niska", "Zadeklarowana podstawa poniżej najniższej", zadeklarowana, relacja, minimum,
            (ART_18A_1,),
        )
        r.roznica("brakuje", "Brakująca kwota", minimum, zadeklarowana, przepisy=(ART_18A_1, *minimalne.przepisy))
        if za_niska:
            raise Odmowa(
                kod="zus.podstawa_ponizej_minimum",
                komunikat="Zadeklarowana podstawa jest niższa od najniższej dozwolonej.",
                co_dalej="Podnieś podstawę do najniższej dozwolonej albo zmień zadeklarowaną kwotę.",
                pole="podstawa_zadeklarowana",
                przepisy=(ART_18A_1,),
            )
        podstawa = r.suma("podstawa", "Podstawa wymiaru składek", zadeklarowana, przepisy=(ART_18A_1,))
        return r.wynik(minimum, podstawa)

    return podstawa_preferencyjna


ZUS_PODSTAWA: Wybor[DaneZus] = Wybor(
    klucz="zus.podstawa_preferencyjna",
    od=date(2026, 1, 1),
    wiersze=(
        Wiersz(gdy=Gdy(), regula=zus_podstawa_regula(), okno=Okno(od=date(2026, 1, 1), do=None)),
    ),
)


@dataclass(frozen=True, slots=True)
class DaneProg:
    dochod_od_poczatku_roku: Decimal


def prog_zaliczki(r: Rachunek, d: DaneProg) -> Obliczenie:
    wiersz = r.wiersz_tabeli("pit.skala", kod="1")
    prog = r.iloraz(
        "prog", "Próg obowiązku zaliczki", wiersz.kwota("zmniejszenie"), wiersz.kwota("stawka"),
        przepisy=(ART_44_3_1, ART_27_1),
    )
    dochod = r.dana("dochod", "Dochód od początku roku", d.dochod_od_poczatku_roku, Jednostka.ZL)
    r.porownaj("prog_przekroczony", "Dochód przekracza próg", dochod, Relacja.WIEKSZE, prog, (ART_44_3_1,))
    return r.wynik(prog)


PROG_ZALICZKI: Wybor[DaneProg] = Wybor(
    klucz="pit.prog_zaliczki",
    od=date(2026, 4, 1),
    wiersze=(
        Wiersz(gdy=Gdy(), regula=prog_zaliczki, okno=Okno(od=date(2026, 4, 1), do=None)),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)


@dataclass(frozen=True, slots=True)
class DaneTermin:
    """Termin nie ma danych wejściowych, bo daty bierze z przepisów i dnia zdarzenia."""


def termin_zaliczki(r: Rachunek, d: DaneTermin) -> Obliczenie:
    r.termin("pit.zaliczka_dzien", r.dzien, jako="termin")
    return r.wynik()


TERMIN_ZALICZKI: Wybor[DaneTermin] = Wybor(
    klucz="pit.termin_zaliczki_miesiecznej",
    od=date(2026, 4, 1),
    wiersze=(
        Wiersz(gdy=Gdy(), regula=termin_zaliczki, okno=Okno(od=date(2026, 4, 1), do=None)),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

