"""Zaliczki uproszczone w PIT: podstawa z zeznań, jedna dwunasta podatku i obniżka składką zdrowotną."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja.podstawy import OP_63_1
from eliczydlo.moduly.pit.dane import DanePodatku
from eliczydlo.moduly.pit.dane_uproszczone import DaneUproszczonej, ZlozoneZeznanie
from eliczydlo.moduly.pit.podstawy import (
    PIT_44_3_1,
    PIT_44_6B,
    PIT_44_6E,
    PIT_44_6H,
    PIT_44_6J,
    PIT_44_7A,
    PIT_44_10,
    PIT_44_11,
)
from eliczydlo.moduly.pit.reguly_wspolne import f_osoba
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie, wartosc_tekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

# Zaliczki uproszczone działają od 1 stycznia 2026 r., jak pozostałe reguły podatku tej paczki.
OD = date(2026, 1, 1)

KODY_ODMOW: tuple[str, ...] = (
    "pit.uproszczone_za_wczesnie",
    "pit.uproszczone_brak_dochodu",
    "pit.uproszczone_brak_zeznania",
    "pit.brak_zdrowotnej",
)

_BEZ_ZALICZKI = "cały miesiąc zawieszony albo zwolnienie"


def zaliczka_uproszczona_skala(r: Rachunek, d: DaneUproszczonej) -> Obliczenie:
    return _zaliczka(r, d, liniowy=False)


def zaliczka_uproszczona_liniowa(r: Rachunek, d: DaneUproszczonej) -> Obliczenie:
    return _zaliczka(r, d, liniowy=True)


def _zaliczka(r: Rachunek, d: DaneUproszczonej, *, liniowy: bool) -> Obliczenie:
    if d.bez_zaliczki:
        # Zawieszenie albo zwolnienie wyłącza miesiąc z zaliczki, więc warunków zeznań się nie sprawdza.
        podstawa = r.zero("podstawa", "Podstawa obliczenia zaliczki", _BEZ_ZALICZKI, (PIT_44_10, PIT_44_11, PIT_44_7A))
        zaliczka = r.zero("zaliczka", "Zaliczka uproszczona", _BEZ_ZALICZKI, (PIT_44_10, PIT_44_11, PIT_44_7A))
        return r.wynik(podstawa, zaliczka)
    if d.pierwszy_rok_dzialalnosci >= d.miesiac.od.year - 1:
        raise Odmowa(
            "pit.uproszczone_za_wczesnie",
            "Zaliczek uproszczonych nie można płacić w roku rozpoczęcia działalności ani w roku następnym.",
            "Wybierz zaliczki miesięczne.",
            pole="pierwszy_rok_dzialalnosci",
            przepisy=(PIT_44_6E,),
        )
    r.ustal(
        "nie_za_wczesnie",
        "Zaliczki uproszczone dozwolone pod względem roku działalności",
        True,
        "Działalność nie została rozpoczęta w roku zaliczki ani w roku przed nim.",
        (PIT_44_6E,),
    )
    podstawa = _podstawa(r, d, _prog_obowiazku(r))
    zero = r.zero("zero", "Zero", "zaliczka nie może być ujemna", (PIT_44_6B,))
    if liniowy:
        podatek = _podatek_liniowy(r, podstawa)
        obnizka = _obnizka(r, d, zero)
    else:
        podatek = _podatek_skala(r, podstawa)
        obnizka = r.zero(
            "obnizka", "Obniżka składką zdrowotną", "na skali składki zdrowotnej nie odlicza się od zaliczki", (PIT_44_6J,)
        )
    czesc_roku = r.przepis("pit.uproszczona_czesc_roku")
    jedna_dwunasta = r.iloraz("jedna_dwunasta", "Podatek za jedną dwunastą", podatek, czesc_roku, przepisy=(PIT_44_6B,))
    po_obnizce = r.roznica("po_obnizce", "Podatek za miesiąc po obniżce", jedna_dwunasta, obnizka, przepisy=(PIT_44_6B,))
    zaokraglona = r.zaokraglij(
        "zaliczka_zaokraglona", "Zaliczka zaokrąglona", po_obnizce, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1, PIT_44_6B)
    )
    zaliczka = r.wieksza("zaliczka", "Zaliczka uproszczona", zaokraglona, zero, przepisy=(PIT_44_6B,))
    return r.wynik(podstawa, zaliczka)


def _prog_obowiazku(r: Rachunek) -> Kwota:
    # Próg z pierwszego przedziału skali: kwota zmniejszająca podatek podzielona przez najniższą stawkę.
    wiersz = r.wiersz_tabeli("pit.skala", kod="1")
    return r.iloraz(
        "prog_obowiazku",
        "Próg obowiązku zaliczki",
        wiersz.kwota("zmniejszenie"),
        wiersz.kwota("stawka"),
        przepisy=(PIT_44_3_1,),
    )


def _podstawa(r: Rachunek, d: DaneUproszczonej, prog: Kwota) -> Kwota:
    rok = d.miesiac.od.year
    pierwsze = _ostatnie_przed(d.zlozone_rok_wczesniej, d.miesiac.od)
    if pierwsze is None:
        raise _brak_zeznania(rok - 1, "zlozone_rok_wczesniej")
    dochod_pierwszego = r.dana(
        "dochod_rok_wczesniej", f"Dochód z zeznania złożonego w {rok - 1}", pierwsze.dochod, Jednostka.ZL
    )
    if _ponad_prog(r, "dochod_rok_wczesniej", dochod_pierwszego, prog):
        return r.suma("podstawa", "Podstawa obliczenia zaliczki", dochod_pierwszego, przepisy=(PIT_44_6B,))
    drugie = _ostatnie_przed(d.zlozone_dwa_lata_wczesniej, d.miesiac.od)
    if drugie is None:
        raise _brak_zeznania(rok - 2, "zlozone_dwa_lata_wczesniej")
    dochod_drugiego = r.dana(
        "dochod_dwa_lata_wczesniej", f"Dochód z zeznania złożonego w {rok - 2}", drugie.dochod, Jednostka.ZL
    )
    if _ponad_prog(r, "dochod_dwa_lata_wczesniej", dochod_drugiego, prog):
        return r.suma("podstawa", "Podstawa obliczenia zaliczki", dochod_drugiego, przepisy=(PIT_44_6B,))
    raise Odmowa(
        "pit.uproszczone_brak_dochodu",
        f"W obu zeznaniach dochód z działalności nie przekroczył {wartosc_tekst(prog.wartosc, Jednostka.ZL)}, "
        "więc zaliczek uproszczonych nie można płacić.",
        "Wybierz zaliczki miesięczne.",
        pole="zlozone_rok_wczesniej",
        przepisy=(PIT_44_6B,),
    )


def _ponad_prog(r: Rachunek, klucz: str, dochod: Kwota, prog: Kwota) -> bool:
    # Dochód dokładnie równy progowi nie przekracza go, więc wtedy bierze się drugie zeznanie.
    return r.porownaj(f"{klucz}_ponad_prog", "Dochód ponad próg", dochod, Relacja.WIEKSZE, prog, (PIT_44_6B,))


def _ostatnie_przed(zeznania: tuple[ZlozoneZeznanie, ...], pierwszy_dzien: date) -> ZlozoneZeznanie | None:
    # Liczy się ostatnia wersja złożona przed pierwszym dniem miesiąca, a późniejsze korekty do tego dnia nie wchodzą.
    wczesniej = sorted((z for z in zeznania if z.zlozono < pierwszy_dzien), key=lambda z: z.zlozono)
    return wczesniej[-1] if wczesniej else None


def _brak_zeznania(rok: int, pole: str) -> Odmowa:
    return Odmowa(
        "pit.uproszczone_brak_zeznania",
        f"Brakuje zeznania złożonego w {rok}.",
        "Wpisz dochód i datę złożenia zeznania.",
        pole=pole,
        przepisy=(PIT_44_6B,),
    )


def _podatek_skala(r: Rachunek, podstawa: Kwota) -> Kwota:
    # Import w funkcji, bo `reguly` składa WYBORY z tego modułu i na poziomie modułu dałby cykl importów.
    from eliczydlo.moduly.pit.reguly import PODATEK_ROCZNY

    liczenie = r.policz(PODATEK_ROCZNY, DanePodatku(podstawa.wartosc, Decimal(0), Decimal(0)))
    return r.z_obliczenia("podatek", "Podatek ze skali", liczenie, "podatek")


def _podatek_liniowy(r: Rachunek, podstawa: Kwota) -> Kwota:
    stawka = r.przepis("pit.uproszczona_stawka")
    surowy = r.iloczyn(
        "podatek_przed_zaokragleniem", "Podatek przed zaokrągleniem", podstawa, stawka, przepisy=(PIT_44_6H,)
    )
    return r.zaokraglij("podatek", "Podatek", surowy, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1, PIT_44_6H))


def _obnizka(r: Rachunek, d: DaneUproszczonej, zero: Kwota) -> Kwota:
    if d.zdrowotna_w_miesiacu is None:
        raise _brak_zdrowotnej("zdrowotna_w_miesiacu")
    if d.zdrowotna_wykorzystana is None:
        raise _brak_zdrowotnej("zdrowotna_wykorzystana")
    zaplacona = r.dana(
        "zdrowotna_w_miesiacu", "Składka zdrowotna zapłacona w miesiącu", d.zdrowotna_w_miesiacu, Jednostka.ZL
    )
    wykorzystana = r.dana(
        "zdrowotna_wykorzystana", "Składka zdrowotna wykorzystana wcześniej w roku", d.zdrowotna_wykorzystana, Jednostka.ZL
    )
    limit = r.przepis("pit.zdrowotna_limit_odliczenia")
    pozostaly = r.roznica("limit_pozostaly", "Limit odliczenia pozostały w roku", limit, wykorzystana, przepisy=(PIT_44_6J,))
    do_obnizki = r.mniejsza(
        "zdrowotna_do_obnizki", "Składka zdrowotna do obniżki", zaplacona, pozostaly, przepisy=(PIT_44_6J,)
    )
    nie_ujemna = r.wieksza(
        "zdrowotna_nie_ujemna", "Składka do obniżki, nie mniej niż zero", do_obnizki, zero, przepisy=(PIT_44_6J,)
    )
    stawka = r.przepis("pit.uproszczona_obnizka")
    return r.iloczyn("obnizka", "Obniżka składką zdrowotną", nie_ujemna, stawka, przepisy=(PIT_44_6J,))


def _brak_zdrowotnej(pole: str) -> Odmowa:
    return Odmowa(
        "pit.brak_zdrowotnej",
        "Podaj składkę zdrowotną do odliczenia. Gdy jej nie zapłacono, wpisz 0.",
        "Uzupełnij wpłaty do ZUS.",
        pole=pole,
        przepisy=(PIT_44_6J,),
    )


UPROSZCZONA = Wybor[DaneUproszczonej](
    klucz="pit.zaliczka_uproszczona",
    od=OD,
    wiersze=f_osoba(OD, zaliczka_uproszczona_skala, zaliczka_uproszczona_liniowa, None),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneUproszczonej], ...] = (UPROSZCZONA,)
