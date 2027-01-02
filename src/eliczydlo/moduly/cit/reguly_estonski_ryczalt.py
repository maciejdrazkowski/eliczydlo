"""Stawka, ryczałt okresu i rozdysponowany dochód po wyjściu z ryczałtu od dochodów spółek.

Stawka według art. 28o ust. 1, ryczałt od podstawy według art. 28n i 28p, a ryczałt od dochodu rozdysponowanego
po wyjściu według art. 28h ust. 3 i 4. Od 1.01.2027 ust. 4 art. 28h czyta się z DU/2026/1585.
"""

from __future__ import annotations

from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.cit.dane_estonski import (
    DaneRozdysponowania,
    DaneRyczaltu,
    DaneStawki,
    KwotyZagraniczne,
    PodstawaRyczaltu,
    StatusStawki,
)
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    CIT_28H_3,
    CIT_28H_4,
    CIT_28H_4_NOWE,
    CIT_28N_1_1,
    CIT_28N_1_2,
    CIT_28N_1_3,
    CIT_28N_1_4,
    CIT_28N_1_5,
    CIT_28N_4,
    CIT_28N_5,
    CIT_28N_6,
    CIT_28O_1_1,
    CIT_28O_1_2,
    CIT_28P_1,
    CIT_28P_2,
    CIT_28P_3,
    CIT_4A_10,
    OD_ROKU_PODATKOWEGO,
    ORD_63_1,
)
from eliczydlo.moduly.cit.reguly_stawka import WYBOR_MALY_PODATNIK
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("cit.estonski_brak_zysku_roku",)

_OKNO = Okno(OD_ROKU_PODATKOWEGO, None)
_BRAK_KOREKT = KwotyZagraniczne(Decimal(0), Decimal(0), Decimal(0), Decimal(0), Decimal(0))


def _nie_mniej_niz_zero(r: Rachunek, klucz: str, nazwa: str, kwota: Kwota, przepisy: tuple[Podstawa, ...]) -> Kwota:
    # Różnica poniżej zera nie daje ryczałtu, więc zamiast niej bierze się zero w tej samej jednostce.
    zero = r.zero(f"{klucz}.zero", "Zero", "Różnica nie jest dodatnia, więc ryczałtu nie ma.", przepisy)
    return r.wieksza(klucz, nazwa, kwota, zero, przepisy=przepisy)


def stawka_ryczaltu(r: Rachunek, d: DaneStawki) -> Obliczenie:
    """Stawka 10 % dla małego podatnika i rozpoczynającego, 20 % dla pozostałych, art. 28o ust. 1."""
    if d.maly is not None:
        if d.status is StatusStawki.ROZPOCZYNAJACY:
            # Rozpoczynający ma stawkę 10 % z samego statusu, więc kwota małego podatnika do niego nie pasuje.
            raise ValueError("Dla podatnika rozpoczynającego nie podaje się kwot małego podatnika. To błąd programu.")
        maly = r.policz(WYBOR_MALY_PODATNIK, d.maly).ustalenie("maly_podatnik").wartosc is True
        if maly != (d.status is StatusStawki.MALY):
            raise Odmowa(
                kod="cit.status_niezgodny",
                komunikat="Zapisany status małego podatnika nie zgadza się z przychodem poprzedniego roku.",
                co_dalej="Popraw status albo kwotę przychodu z VAT.",
                pole="status",
                przepisy=(CIT_4A_10, CIT_28O_1_1),
            )
        r.ustal(
            "maly", "Przychód z VAT mieści się w limicie małego podatnika", maly,
            "Limit liczy się z przychodu z VAT poprzedniego roku i kursu euro.", (CIT_4A_10,),
        )
    obnizona = d.status is not StatusStawki.POZOSTALY
    przepis = CIT_28O_1_1 if obnizona else CIT_28O_1_2
    r.ustal(
        "obnizona", "Stawka obniżona 10 %", obnizona,
        "Mały podatnik i rozpoczynający płacą 10 %, pozostali 20 %.", (przepis,),
    )
    klucz = "cit.estonski_stawka_obnizona" if obnizona else "cit.estonski_stawka"
    stawka = r.przepis(klucz, jako="stawka")
    return r.wynik(stawka)


def _udzial(r: Rachunek, d: DaneRyczaltu, dochod: Kwota) -> Kwota:
    # Poza podziałem cały dochód należy się w całości, a przy podziale liczy się jego część w zysku netto roku.
    if d.podstawa is not PodstawaRyczaltu.PODZIAL:
        return r.dana("udzial", "Udział w zysku, poza podziałem cały", Decimal(1), Jednostka.ULAMEK)
    zysk = d.zysk_netto_roku
    if zysk is None or zysk <= 0:
        raise Odmowa(
            kod="cit.estonski_brak_zysku_roku",
            komunikat="Nie ma zysku netto roku, z którego jest podział.",
            co_dalej="Zamknij księgi roku albo popraw rok zysku.",
            pole="zysk_netto_roku",
            przepisy=(CIT_28N_6,),
        )
    zysk_kwota = r.dana("zysk_netto_roku", "Zysk netto roku", zysk, Jednostka.ZL)
    return r.iloraz("udzial", "Udział dochodu w zysku netto roku", dochod, zysk_kwota, przepisy=(CIT_28N_6,))


def _podstawa_dochodu(rodzaj: PodstawaRyczaltu) -> Podstawa:
    # Każdy rodzaj ma punkt z art. 28n ust. 1, z którego bierze się jego podstawa opodatkowania.
    match rodzaj:
        case PodstawaRyczaltu.PODZIAL | PodstawaRyczaltu.ZALICZKA:
            return CIT_28N_1_1
        case PodstawaRyczaltu.MIESIECZNA:
            return CIT_28N_1_2
        case PodstawaRyczaltu.ZMIANA_WARTOSCI:
            return CIT_28N_1_3
        case PodstawaRyczaltu.ZYSK_NETTO:
            return CIT_28N_1_4
        case PodstawaRyczaltu.NIEUJAWNIONE:
            return CIT_28N_1_5
        case _:
            assert_never(rodzaj)


def _sprawdz_wejscie(d: DaneRyczaltu, korekty: bool) -> None:
    # Pola, których rodzaj podstawy nie używa, są błędem wywołania, a nie danymi do cichego pominięcia.
    if d.podstawa is not PodstawaRyczaltu.PODZIAL and d.dochod_podzielony != 0:
        raise ValueError("Dochód podzielony dotyczy tylko podziału zysku. To błąd programu.")
    if not korekty and (d.ryczalt_od_zaliczki != 0 or d.zagraniczne != _BRAK_KOREKT):
        raise ValueError("Korekty zagraniczne i zaliczka dotyczą tylko podziału i zysku netto. To błąd programu.")


def _podzielony(r: Rachunek, d: DaneRyczaltu, po_zagranicznym: Kwota, dochod: Kwota) -> Kwota:
    # Ryczałt od podzielonego zysku idzie do PIT wspólnika, więc bierze część pozycji podzielonego zysku w dochodzie.
    if dochod.wartosc == 0:
        return r.zero(
            "ryczalt_od_podzielonego_zysku", "Ryczałt od podzielonego zysku",
            "Dochód wynosi zero, więc jego część też wynosi zero.", (CIT_28N_6,),
        )
    czesc = r.dana("dochod_podzielony", "Dochód z pozycji podzielonego zysku", d.dochod_podzielony, Jednostka.ZL)
    return r.proporcja(
        "ryczalt_od_podzielonego_zysku", "Ryczałt od podzielonego zysku", po_zagranicznym, czesc, dochod,
        przepisy=(CIT_28N_6,),
    )


def ryczalt_okresu(r: Rachunek, d: DaneRyczaltu) -> Obliczenie:
    """Ryczałt od podstawy jednej pozycji: korekty zagraniczne i zaliczka tylko przy podziale i zysku netto."""
    korekty = d.podstawa in (PodstawaRyczaltu.PODZIAL, PodstawaRyczaltu.ZYSK_NETTO)
    _sprawdz_wejscie(d, korekty)
    zagraniczne = d.zagraniczne if korekty else _BRAK_KOREKT
    zaliczka = d.ryczalt_od_zaliczki if korekty else Decimal(0)

    dochod = r.dana("dochod", "Dochód z grupy, z której liczy się ryczałt", d.dochod, Jednostka.ZL)
    udzial = _udzial(r, d, dochod)
    zw = r.dana(
        "zagraniczne_zwolnione", "Przychody zagraniczne wyłączone albo wolne", zagraniczne.zagraniczne_zwolnione,
        Jednostka.ZL,
    )
    koszty_zw = r.dana(
        "koszty_zagranicznych_zwolnionych", "Koszty przychodów zagranicznych wyłączonych",
        zagraniczne.koszty_zagranicznych_zwolnionych, Jednostka.ZL,
    )
    podatek_zw = r.dana(
        "podatek_od_zwolnionych", "Podatek od przychodów zagranicznych wyłączonych",
        zagraniczne.podatek_od_zwolnionych, Jednostka.ZL,
    )
    zagr_pozostale = r.dana(
        "zagraniczne_pozostale", "Pozostałe przychody zagraniczne", zagraniczne.zagraniczne_pozostale, Jednostka.ZL,
    )
    podatek_pozostale = r.dana(
        "podatek_od_pozostalych", "Podatek od pozostałych przychodów zagranicznych",
        zagraniczne.podatek_od_pozostalych, Jednostka.ZL,
    )

    # Obniżenie i podwyższenie z art. 28n ust. 4 i 5, proporcjonalnie do udziału w zysku z ust. 6.
    obnizenie = r.iloczyn("obnizenie", "Obniżenie o przychody zagraniczne wyłączone", zw, udzial, przepisy=(CIT_28N_4,))
    koszty_i_podatki = r.suma(
        "koszty_i_podatek_zwolnionych", "Koszty i podatek od przychodów wyłączonych",
        koszty_zw, podatek_zw, podatek_pozostale, przepisy=(CIT_28N_4, CIT_28N_5),
    )
    podwyzszenie = r.iloczyn(
        "podwyzszenie", "Podwyższenie o koszty i podatek zagraniczny", koszty_i_podatki, udzial,
        przepisy=(CIT_28N_4, CIT_28N_5),
    )
    po_obnizeniu = r.roznica("dochod_po_obnizeniu", "Dochód po obniżeniu", dochod, obnizenie, przepisy=(CIT_28N_4,))
    razem = r.suma(
        "podstawa_przed_zaokragleniem", "Podstawa przed zaokrągleniem", po_obnizeniu, podwyzszenie,
        przepisy=(CIT_28N_4, CIT_28N_5),
    )
    dodatnia = _nie_mniej_niz_zero(r, "podstawa_dodatnia", "Podstawa nie mniej niż zero", razem, (CIT_28N_4,))
    podstawa = r.zaokraglij(
        "podstawa", "Podstawa ryczałtu do pełnych złotych", dodatnia, Zaokraglenie.ZLOTY_OD_50_GR,
        (_podstawa_dochodu(d.podstawa), ORD_63_1),
    )

    stawka_obliczenie = r.policz(WYBOR_ESTONSKI_STAWKA, d.stawka)
    stawka = r.z_obliczenia("stawka", "Stawka ryczałtu", stawka_obliczenie, "stawka")
    przed_surowy = r.iloczyn(
        "ryczalt_przed_zaokragleniem", "Ryczałt przed odliczeniami", podstawa, stawka,
        przepisy=(CIT_28O_1_1, CIT_28O_1_2),
    )
    przed = r.zaokraglij(
        "ryczalt_przed_odliczeniem", "Ryczałt przed odliczeniami do pełnych złotych", przed_surowy,
        Zaokraglenie.ZLOTY_OD_50_GR, (ORD_63_1,),
    )

    # Udział przychodów zagranicznych w podstawie, art. 28p ust. 1 i 2. Przy zerowej podstawie udziału nie ma.
    if podstawa.wartosc == 0:
        udzial_zagraniczny = r.zero(
            "udzial_zagraniczny", "Udział przychodów zagranicznych w podstawie",
            "Podstawa wynosi zero, więc udziału nie liczy się.", (CIT_28P_2,), jednostka=Jednostka.ULAMEK,
        )
    else:
        zagr_z_udzialem = r.iloczyn(
            "zagraniczne_pozostale_z_udzialem", "Pozostałe przychody zagraniczne z udziałem", zagr_pozostale, udzial,
            przepisy=(CIT_28P_2,),
        )
        udzial_zagraniczny = r.iloraz(
            "udzial_zagraniczny", "Udział przychodów zagranicznych w podstawie", zagr_z_udzialem, podstawa,
            przepisy=(CIT_28P_2,),
        )
    limit = r.iloczyn("limit_odliczenia", "Limit odliczenia podatku zagranicznego", przed, udzial_zagraniczny,
                      przepisy=(CIT_28P_1,))
    podatek_przypada = r.iloczyn(
        "podatek_pozostalych_z_udzialem", "Podatek zagraniczny przypadający na udział", podatek_pozostale, udzial,
        przepisy=(CIT_28P_1,),
    )
    mniejsza = r.mniejsza(
        "odliczenie_zagraniczne_surowe", "Mniejsza z podatku zagranicznego i limitu", podatek_przypada, limit,
        przepisy=(CIT_28P_1,),
    )
    odliczenie_zagraniczne = r.zaokraglij(
        "odliczenie_zagraniczne", "Odliczenie podatku zagranicznego do pełnych złotych", mniejsza,
        Zaokraglenie.ZLOTY_OD_50_GR, (CIT_28P_1,),
    )
    po_odliczeniu_zagranicznym_surowy = r.roznica(
        "ryczalt_po_odliczeniu_zagranicznym_surowy", "Ryczałt po odliczeniu podatku zagranicznego", przed,
        odliczenie_zagraniczne, przepisy=(CIT_28P_1,),
    )
    po_zagranicznym = _nie_mniej_niz_zero(
        r, "ryczalt_po_podatku_zagranicznym", "Ryczałt po odliczeniu podatku zagranicznego",
        po_odliczeniu_zagranicznym_surowy, (CIT_28P_1,),
    )

    # Zaliczka odlicza się proporcjonalnie do udziału w zysku, art. 28p ust. 3. Nieodliczona reszta zostaje w śladzie.
    zaliczka_kwota = r.dana("ryczalt_od_zaliczki", "Ryczałt od zaliczki na poczet dywidendy", zaliczka, Jednostka.ZL)
    odliczenie_zaliczki_surowe = r.iloczyn(
        "zaliczka_przypadajaca", "Ryczałt od zaliczki przypadający na udział", zaliczka_kwota, udzial,
        przepisy=(CIT_28P_3,),
    )
    odliczenie_zaliczki = r.zaokraglij(
        "odliczenie_zaliczki", "Odliczenie zaliczki do pełnych złotych", odliczenie_zaliczki_surowe,
        Zaokraglenie.ZLOTY_OD_50_GR, (CIT_28P_3, ORD_63_1),
    )
    r.roznica(
        "zaliczka_do_przeniesienia", "Zaliczka nieodliczona, do przeniesienia", zaliczka_kwota, odliczenie_zaliczki,
        przepisy=(CIT_28P_3,),
    )
    po_zaliczce_surowy = r.roznica(
        "ryczalt_po_zaliczce_surowy", "Ryczałt po odliczeniu zaliczki", po_zagranicznym, odliczenie_zaliczki,
        przepisy=(CIT_28P_3,),
    )
    ryczalt = _nie_mniej_niz_zero(
        r, "ryczalt", "Ryczałt za podstawę pozycji", po_zaliczce_surowy, (CIT_28O_1_1, CIT_28O_1_2),
    )

    ryczalt_podzielony: Kwota
    match d.podstawa:
        case PodstawaRyczaltu.PODZIAL:
            ryczalt_podzielony = _podzielony(r, d, po_zagranicznym, dochod)
        case PodstawaRyczaltu.ZALICZKA:
            # Zaliczka na poczet dywidendy idzie do PIT wspólnika w całości, bez części z podzielonego zysku.
            ryczalt_podzielony = r.suma(
                "ryczalt_od_podzielonego_zysku", "Ryczałt od zaliczki", po_zagranicznym, przepisy=(CIT_28N_1_1,),
            )
        case (
            PodstawaRyczaltu.MIESIECZNA
            | PodstawaRyczaltu.ZMIANA_WARTOSCI
            | PodstawaRyczaltu.NIEUJAWNIONE
            | PodstawaRyczaltu.ZYSK_NETTO
        ):
            ryczalt_podzielony = r.zero(
                "ryczalt_od_podzielonego_zysku", "Ryczałt od podzielonego zysku",
                "Poza podziałem i zaliczką ryczałt od podzielonego zysku nie powstaje.", (CIT_28N_1_1,),
            )
        case _:
            assert_never(d.podstawa)
    return r.wynik(ryczalt, ryczalt_podzielony)


def rozdysponowanie(r: Rachunek, d: DaneRozdysponowania) -> Obliczenie:
    """Ryczałt od dochodu rozdysponowanego po wyjściu z ryczałtu, art. 28h ust. 3 i 4."""
    nowe = r.obowiazuje("cit.estonski_nowe_brzmienie", d.rok_od, jako="nowe_brzmienie")
    wyplata = r.dana("wyplata", "Wypłata albo dystrybucja zysku", d.wyplata, Jednostka.ZL)
    przepisy: tuple[Podstawa, ...]
    if nowe:
        # Od 1.01.2027 wypłata idzie z lat ryczałtu, chyba że uchwała wskazuje zysk sprzed ryczałtu.
        przepisy = (CIT_28H_4_NOWE,)
        wskazane = r.dana(
            "wskazane_w_uchwale_sprzed", "Zysk z lat sprzed ryczałtu wskazany w uchwale",
            d.wskazane_w_uchwale_sprzed, Jednostka.ZL,
        )
        surowy = r.roznica("z_ryczaltu_surowe", "Wypłata ponad zysk z lat sprzed ryczałtu", wyplata, wskazane,
                           przepisy=przepisy)
    elif d.wykazane_z_ryczaltu is not None:
        # Dowód z okresu ryczałtu rozstrzyga przed domniemaniem z art. 28h ust. 4.
        przepisy = (CIT_28H_4,)
        surowy = r.dana(
            "wykazane_z_ryczaltu", "Część wypłaty wykazana z ryczałtu", d.wykazane_z_ryczaltu, Jednostka.ZL,
        )
    else:
        # Bez dowodu wypłata pochodzi z zysku rozdysponowanego w ostatniej kolejności, czyli po innych zyskach.
        przepisy = (CIT_28H_4,)
        inne = r.dana("inne_zyski_dostepne", "Inne zyski dostępne do wypłaty", d.inne_zyski_dostepne, Jednostka.ZL)
        surowy = r.roznica("z_ryczaltu_surowe", "Wypłata ponad inne zyski", wyplata, inne, przepisy=przepisy)

    dodatni = _nie_mniej_niz_zero(r, "z_ryczaltu_dodatni", "Dochód z ryczałtu nie mniej niż zero", surowy, przepisy)
    pozostaly_dochod = r.dana(
        "dochod_pozostaly", "Dochód rozdysponowany pozostały do opodatkowania", d.dochod_pozostaly, Jednostka.ZL,
    )
    z_ryczaltu = r.mniejsza(
        "z_ryczaltu", "Dochód z ryczałtu nie więcej niż pozostały", dodatni, pozostaly_dochod, przepisy=przepisy,
    )
    podstawa = r.zaokraglij(
        "podstawa", "Podstawa ryczałtu do pełnych złotych", z_ryczaltu, Zaokraglenie.ZLOTY_OD_50_GR, (ORD_63_1,),
    )

    stawka_obliczenie = r.policz(WYBOR_ESTONSKI_STAWKA, d.stawka)
    stawka = r.z_obliczenia("stawka", "Stawka ryczałtu", stawka_obliczenie, "stawka")
    wyplaty_surowy = r.iloczyn(
        "ryczalt_wyplaty_surowy", "Ryczałt od wypłaty przed zaokrągleniem", podstawa, stawka,
        przepisy=(CIT_28O_1_1, CIT_28O_1_2),
    )
    ryczalt_wyplaty = r.zaokraglij(
        "ryczalt_wyplaty", "Ryczałt od wypłaty do pełnych złotych", wyplaty_surowy, Zaokraglenie.ZLOTY_OD_50_GR,
        (ORD_63_1,),
    )
    ryczalt_od_calego = r.dana(
        "ryczalt_od_calego_zysku", "Ryczałt od całego zysku netto", d.ryczalt_od_calego_zysku, Jednostka.ZL,
    )
    dotad = r.dana("ryczalty_dotad", "Ryczałty od rozdysponowanego dochodu dotąd", d.ryczalty_dotad, Jednostka.ZL)
    pozostaly_surowy = r.roznica(
        "pozostaly_ryczalt_surowy", "Ryczałt od całego zysku po dotychczasowych", ryczalt_od_calego, dotad,
        przepisy=(CIT_28H_3,),
    )
    pozostaly = _nie_mniej_niz_zero(
        r, "pozostaly_ryczalt", "Pozostały ryczałt od całego zysku", pozostaly_surowy, (CIT_28H_3,),
    )
    ryczalt = r.mniejsza("ryczalt", "Ryczałt od rozdysponowanego dochodu", ryczalt_wyplaty, pozostaly,
                         przepisy=(CIT_28H_3,))
    return r.wynik(ryczalt, z_ryczaltu)


WYBOR_ESTONSKI_STAWKA: Wybor[DaneStawki] = Wybor(
    klucz="cit.estonski_stawka",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=stawka_ryczaltu, okno=_OKNO),
        BRAK_FORMA,
    ),
)

WYBOR_ESTONSKI_RYCZALT: Wybor[DaneRyczaltu] = Wybor(
    klucz="cit.estonski_ryczalt",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=ryczalt_okresu, okno=_OKNO),
        BRAK_FORMA,
    ),
)

WYBOR_ESTONSKI_ROZDYSPONOWANIE: Wybor[DaneRozdysponowania] = Wybor(
    klucz="cit.estonski_rozdysponowanie",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=rozdysponowanie, okno=_OKNO),
        BRAK_FORMA,
    ),
)

WYBORY: tuple[Wybor[DaneStawki] | Wybor[DaneRyczaltu] | Wybor[DaneRozdysponowania], ...] = (
    WYBOR_ESTONSKI_STAWKA,
    WYBOR_ESTONSKI_RYCZALT,
    WYBOR_ESTONSKI_ROZDYSPONOWANIE,
)
