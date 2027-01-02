"""Reguły ulg w ordynacji: rodzaj stawki, opłata prolongacyjna i milczące umorzenie."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.ordynacja.dane_odsetki import RodzajStawki
from eliczydlo.moduly.ordynacja.dane_ulgi import (
    DaneProlongacyjnej,
    DaneRodzajuStawki,
    DaneUmorzenia,
    RodzajUlgi,
    Ujawnienie,
)
from eliczydlo.moduly.ordynacja.podstawy import (
    ART_108C_UST_2_VAT,
    OP_12_5,
    OP_56_1,
    OP_56A_1_PKT_1,
    OP_56A_1_PKT_2,
    OP_56B,
    OP_56B_PKT_1,
    OP_56B_PKT_2,
    OP_56B_PKT_3,
    OP_56BA,
    OP_57_2,
    OP_57_3,
    OP_57_5,
    OP_57_7,
    OP_63_1,
    OP_67A_3,
    OP_67A_4,
    OP_67A_5,
    OP_67A_6,
    OP_67A_7,
    OP_67A_13,
    R_3,
    R_11_1,
    R_11_2,
    R_12_1,
    R_12_2,
)
from eliczydlo.moduly.ordynacja.reguly_odsetki import OD
from eliczydlo.przepisy.terminy import Przesuniecie, przesun
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres, dzien_po
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.brak_danych_stawki",
    "ordynacja.oplata_lokalna",
    "ordynacja.termin_raty_za_wczesny",
    "ordynacja.dni_ujemne",
)

# Art. 56b pkt 2: korekty po czynnościach organu dostają podwyższoną stawkę dopiero po progu.
_KOREKTY_PO_CZYNNOSCIACH = (
    Ujawnienie.KOREKTA_PO_ZAWIADOMIENIU,
    Ujawnienie.KOREKTA_PO_UPOWAZNIENIU,
    Ujawnienie.KOREKTA_PO_CZYNNOSCIACH,
)
# Ujawnienia, na które wchodzi art. 56b: pkt 1 i 3 bez progu, pkt 2 z progiem.
_OBJETE_56B = (Ujawnienie.UJAWNIONE_W_KONTROLI, Ujawnienie.BRAK_DEKLARACJI, *_KOREKTY_PO_CZYNNOSCIACH)


def _brak(pole: str) -> Odmowa:
    return Odmowa(
        "ordynacja.brak_danych_stawki",
        "Bez tej danej nie wiadomo, która stawka odsetek obowiązuje.",
        "Uzupełnij pole.",
        pole=pole,
    )


def _nie(r: Rachunek, powod: str, przepisy: tuple[Podstawa, ...] = ()) -> Obliczenie:
    # Każda odmowa ulgi zapisuje `milczaco` jako fałsz, żeby ślad mówił, dlaczego nie ma załatwienia.
    r.ustal("milczaco", "Załatwienie milcząco", False, powod, przepisy)
    return r.wynik()


def pierwszy_dzien_oplaty(d: DaneProlongacyjnej) -> date:
    """Pierwszy dzień, za który liczy się opłatę prolongacyjną, zależnie od rodzaju ulgi (R § 11)."""
    match d.rodzaj:
        case RodzajUlgi.PODATEK:
            return dzien_po(d.termin_pierwotny)
        case RodzajUlgi.ZALEGLOSC:
            return dzien_po(d.podanie)
        case RodzajUlgi.SKLADKA:
            # Od dnia po wniosku nie nalicza się odsetek, więc opłata zaczyna się od późniejszej z dat.
            return dzien_po(max(d.termin_pierwotny, d.podanie))
        case _:
            assert_never(d.rodzaj)


def _prog_korekty(r: Rachunek, zanizenie_wartosc: Decimal, nalezna_wartosc: Decimal, dzien_po_terminie: date) -> bool:
    """Próg z art. 56b pkt 2: zaniżenie ponad 25 % kwoty należnej i ponad pięciokrotność płacy minimalnej."""
    zanizenie = r.dana("zanizenie", "Zaniżenie zobowiązania", zanizenie_wartosc, Jednostka.ZL)
    nalezna = r.dana("nalezna", "Kwota należna", nalezna_wartosc, Jednostka.ZL)
    udzial = r.przepis("ordynacja.podwyzszona_udzial_kwoty")
    prog_udzialu = r.iloczyn(
        "prog_udzialu", "Próg: 25 % kwoty należnej", nalezna, udzial, przepisy=(OP_56B_PKT_2,),
    )
    placa = r.przepis("rdzen.minimalne_wynagrodzenie", dzien_po_terminie)
    krotnosc = r.przepis("ordynacja.podwyzszona_krotnosc_placy")
    prog_placy = r.iloczyn(
        "prog_placy", "Próg: pięciokrotność płacy minimalnej", placa, krotnosc, przepisy=(OP_56B_PKT_2,),
    )
    ponad_udzialu = r.porownaj(
        "ponad_progu_udzialu", "Zaniżenie większe niż próg udziału", zanizenie, Relacja.WIEKSZE,
        prog_udzialu, (OP_56B_PKT_2,),
    )
    ponad_placy = r.porownaj(
        "ponad_progu_placy", "Zaniżenie większe niż próg płacy", zanizenie, Relacja.WIEKSZE,
        prog_placy, (OP_56B_PKT_2,),
    )
    return ponad_udzialu and ponad_placy


def _rodzaj(r: Rachunek, d: DaneRodzajuStawki) -> tuple[RodzajStawki, tuple[Podstawa, ...]]:
    if (d.podatek_vat or d.podatek_akcyzowy) and d.ujawnienie in _OBJETE_56B:
        # Art. 56ba wyłącza art. 56b tylko dla VAT, więc dodatkowe zobowiązanie z VAT
        # nie zmienia stawki zaległości w akcyzie.
        if d.podatek_vat and d.sankcja_vat:
            return RodzajStawki.PODSTAWOWA, (OP_56_1, OP_56BA)
        # Art. 108c ust. 2 VAT wyłącza art. 56b przy naliczonym z faktur zapłaconych mechanizmem podzielonej płatności,
        # ale tylko gdy deklaracja została złożona. Przy braku deklaracji tego warunku nie ma.
        if d.podatek_vat and d.ujawnienie is not Ujawnienie.BRAK_DEKLARACJI:
            if d.podzielona_platnosc is None:
                raise _brak("podzielona_platnosc")
            if d.podzielona_platnosc:
                return RodzajStawki.PODSTAWOWA, (OP_56_1, ART_108C_UST_2_VAT)
        if d.ujawnienie is Ujawnienie.BRAK_DEKLARACJI:
            return RodzajStawki.PODWYZSZONA, (OP_56B, OP_56B_PKT_3)
        if d.ujawnienie is Ujawnienie.UJAWNIONE_W_KONTROLI:
            # Pkt 1 nie ma progu, więc reguła go nie czyta, nawet gdy podano kwotę należną.
            return RodzajStawki.PODWYZSZONA, (OP_56B, OP_56B_PKT_1)
        if d.zanizenie is None:
            raise _brak("zanizenie")
        if d.nalezna is None:
            raise _brak("nalezna")
        if _prog_korekty(r, d.zanizenie, d.nalezna, d.dzien_po_terminie):
            return RodzajStawki.PODWYZSZONA, (OP_56B, OP_56B_PKT_2)
    if d.ujawnienie is Ujawnienie.KOREKTA_WLASNA:
        if d.korekta is None:
            raise _brak("korekta")
        if d.termin_deklaracji is None:
            raise _brak("termin_deklaracji")
        # Termin z DU/2025/111 obowiązuje w dniu zapłaty, nawet gdy deklaracja miała termin przed początkiem danych.
        korekta_w_terminie = r.porownaj_dni(
            "korekta_w_terminie", "Korekta w 6 miesięcy od terminu deklaracji", d.korekta, Relacja.NIE_WIEKSZE,
            r.termin("ordynacja.obnizona_korekta", d.termin_deklaracji, wersja_na=r.dzien).dzien,
            (OP_56A_1_PKT_1,),
        )
        zaplata_w_terminie = r.porownaj_dni(
            "zaplata_w_terminie", "Zapłata w 7 dni od korekty", d.zaplata, Relacja.NIE_WIEKSZE,
            r.termin("ordynacja.obnizona_zaplata", d.korekta, wersja_na=r.dzien).dzien,
            (OP_56A_1_PKT_2,),
        )
        if korekta_w_terminie and zaplata_w_terminie:
            return RodzajStawki.OBNIZONA, (OP_56A_1_PKT_1, OP_56A_1_PKT_2)
    return RodzajStawki.PODSTAWOWA, (OP_56_1,)


def rodzaj_stawki(r: Rachunek, d: DaneRodzajuStawki) -> Obliczenie:
    rodzaj, przepisy = _rodzaj(r, d)
    r.ustal("rodzaj", "Rodzaj stawki odsetek", rodzaj.name, f"Stawka {rodzaj.name.lower()}.", przepisy)
    return r.wynik()


def oplata_prolongacyjna(r: Rachunek, d: DaneProlongacyjnej) -> Obliczenie:
    if d.kleska_albo_wypadek_losowy:
        oplata = r.zero("oplata", "Opłata prolongacyjna", "klęska żywiołowa albo wypadek losowy", (OP_57_5,))
        return r.wynik(oplata)
    if not d.podatek_panstwowy:
        raise Odmowa(
            "ordynacja.oplata_lokalna",
            "Opłatę od podatku lokalnego ustala uchwała gminy.",
            "Przepisz kwotę z decyzji.",
            pole="podatek_panstwowy",
            przepisy=(OP_57_7,),
        )
    pierwszy = pierwszy_dzien_oplaty(d)
    if d.termin_raty < pierwszy:
        raise Odmowa(
            "ordynacja.termin_raty_za_wczesny",
            "Termin raty jest przed początkiem ulgi.",
            "Popraw termin raty albo dzień wniosku.",
            pole="termin_raty",
            przepisy=(R_11_1, R_11_2),
        )
    kwota = r.dana("kwota", "Należność główna raty", d.kwota, Jednostka.ZL)
    dni = r.dni("dni_oplaty", "Dni od pierwszego dnia do terminu raty", Okres(pierwszy, d.termin_raty), (R_12_2,))
    # Stawka opłaty to obniżona stawka odsetek z dnia decyzji, bo wzór czyta się w dniu wydania decyzji.
    stawka_odsetek = r.przepis("rdzen.stawka_odsetek_zwloki")
    udzial = r.przepis("ordynacja.stawka_obnizona_udzial")
    stawka = r.iloczyn("stawka", "Stawka opłaty prolongacyjnej", stawka_odsetek, udzial, przepisy=(OP_57_2, OP_57_3))
    licznik = r.iloczyn("licznik", "Kwota, dni i stawka", kwota, dni, stawka, przepisy=(R_3, R_12_1))
    dni_roku = r.przepis("rdzen.dni_roku_odsetek")
    surowa = r.iloraz("oplata_surowa", "Opłata przed zaokrągleniem", licznik, dni_roku, przepisy=(R_3,))
    oplata = r.zaokraglij("oplata", "Opłata zaokrąglona do złotych", surowa, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,))
    return r.wynik(oplata)


def milczace_umorzenie(r: Rachunek, d: DaneUmorzenia) -> Obliczenie:
    if d.dni_zawieszenia < 0:
        raise Odmowa(
            "ordynacja.dni_ujemne",
            "Liczba dni nie może być ujemna.",
            "Wpisz 0 albo więcej.",
            pole="dni_zawieszenia",
        )
    if not r.obowiazuje("ordynacja.milczace_okres", d.rok_podatkowy_od, jako="nowe_zasady"):
        return _nie(r, "Rok podatkowy zaczyna się przed wejściem w życie nowych zasad.")
    limit = r.przepis("rdzen.minimalne_wynagrodzenie", d.wniosek)
    kwota = r.dana("kwota_w_roku", "Kwota umorzenia w roku podatkowym", d.kwota_w_roku, Jednostka.ZL)
    if not r.porownaj("w_limicie", "Kwota w roku nie większa niż płaca minimalna", kwota, Relacja.NIE_WIEKSZE, limit, (OP_67A_4,)):
        return _nie(r, "Kwota objęta wnioskami w roku przekracza płacę minimalną.", (OP_67A_4,))
    if d.wezwanie or d.odmowa_zgody or d.stan_nadzwyczajny:
        return _nie(r, "Wezwanie, odmowa zgody albo stan nadzwyczajny wyłącza milczące załatwienie.", (OP_67A_5,))
    zawieszenie = r.dana("dni_zawieszenia", "Dni zawieszenia postępowania", Decimal(d.dni_zawieszenia), Jednostka.DNI)
    poczatek = r.przesun("poczatek_biegu", "Początek biegu terminu", d.wniosek, zawieszenie, (OP_67A_6,))
    koniec = r.termin("ordynacja.milczace_umorzenie", poczatek, jako="koniec", wersja_na=d.wniosek).dzien
    if d.rozstrzygnieto is not None and r.porownaj_dni(
        "rozstrzygnieto", "Decyzja albo postanowienie nie później niż koniec terminu", d.rozstrzygnieto,
        Relacja.NIE_WIEKSZE, koniec, (OP_67A_3,),
    ):
        return _nie(r, "Sprawa została rozstrzygnięta przed końcem terminu.", (OP_67A_3,))
    r.ustal("milczaco", "Załatwienie milcząco", True, "Termin minął bez rozstrzygnięcia.", (OP_67A_3,))
    r.ustal("zalatwiono", "Dzień milczącego załatwienia", dzien_po(koniec), "Dzień po końcu terminu.", (OP_67A_7,))
    skutek = r.przepis("ordynacja.milczace_skutek")
    ustawowe = r.przesun("ostateczne_ustawowe", "Skutek decyzji ostatecznej, 14 dni od końca terminu", koniec, skutek, (OP_67A_13,))
    # Ustawa mówi „w terminie 14 dni”, więc gdy ten dzień przypada na dzień wolny, art. 12 przesuwa go na następny dzień roboczy.
    ostateczne = przesun(ustawowe, Przesuniecie.NASTEPNY_ROBOCZY)
    r.ustal(
        "ostateczne", "Dzień, w którym milczące załatwienie staje się ostateczne", ostateczne,
        "Następny dzień roboczy, gdy 14. dzień przypada na dzień wolny.", (OP_12_5,),
    )
    return r.wynik()


RODZAJ_STAWKI = Wybor(
    klucz="ordynacja.rodzaj_stawki",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=rodzaj_stawki, okno=Okno(OD, None)),),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

OPLATA_PROLONGACYJNA = Wybor(
    klucz="ordynacja.oplata_prolongacyjna",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=oplata_prolongacyjna, okno=Okno(OD, None)),),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

# Milczące umorzenie wchodzi od 1.01.2027 (DU/2026/875 art. 6), więc przed tą datą wybór daje odmowę brak reguły.
MILCZACE_UMORZENIE = Wybor(
    klucz="ordynacja.milczace_umorzenie",
    od=date(2027, 1, 1),
    wiersze=(Wiersz(gdy=Gdy(), regula=milczace_umorzenie, okno=Okno(date(2027, 1, 1), None)),),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY = (RODZAJ_STAWKI, OPLATA_PROLONGACYJNA, MILCZACE_UMORZENIE)
