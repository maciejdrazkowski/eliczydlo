"""Termin i urząd zeznania rocznego PIT: dzień złożenia, wcześniejszy dzień przed wyjazdem i urząd według rezydencji."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.ordynacja.podstawy import OP_12_5
from eliczydlo.moduly.pit.dane_termin import DaneTerminuZeznania, DaneUrzeduZeznania, Rezydencja
from eliczydlo.moduly.pit.podstawy import PIT_45_1, PIT_45_1B, PIT_45_1C, PIT_45_4, PIT_45_7, PIT_45_7A, PIT_45C_1_2
from eliczydlo.moduly.pit.reguly_wspolne import f_osoba
from eliczydlo.przepisy.terminy import Przesuniecie, przesun
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import dzien_przed
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

# Początek terminu z DU/2026/592, od tej daty działają oba zeznania.
OD = date(2026, 4, 1)

KODY_ODMOW: tuple[str, ...] = (
    "pit.zeznanie_brak_urzedu",
    "pit.zeznanie_brak_urzedu_zagranicznego",
)

KLUCZ_SKALA = "pit.zeznanie_skala_termin"
KLUCZ_LINIOWY = "pit.zeznanie_liniowe"


def _termin_skala(r: Rachunek, d: DaneTerminuZeznania) -> Obliczenie:
    return _termin(r, d, KLUCZ_SKALA)


def _termin_liniowy(r: Rachunek, d: DaneTerminuZeznania) -> Obliczenie:
    return _termin(r, d, KLUCZ_LINIOWY)


def _termin(r: Rachunek, d: DaneTerminuZeznania, klucz: str) -> Obliczenie:
    t = r.termin(klucz, date(d.rok, 12, 31), wersja_na=date(d.rok + 1, 4, 30))
    wczesniej = _dzien_przed_wyjazdem(d, t.dzien)
    if wczesniej is None:
        ostatni = t.dzien
        # Zwykły termin przy wyborze z ust. 7a, bo wtedy wcześniejszy termin przed wyjazdem nie działa.
        zwykly = d.rezydencja is Rezydencja.OGRANICZONY and d.wyjazd is not None and d.wyjazd.zwykly_termin_7a
        r.ustal(
            "ostatni_dzien",
            "Ostatni dzień złożenia i zapłaty",
            ostatni,
            "Dzień z ustawy, bo podatnik nie wyjeżdża przed terminem albo wybrał zwykły termin.",
            (PIT_45_1, PIT_45_4, PIT_45_7A) if zwykly else (PIT_45_1, PIT_45_4),
        )
    else:
        ostatni = wczesniej
        r.ustal(
            "ostatni_dzien",
            "Ostatni dzień złożenia i zapłaty",
            ostatni,
            "Dzień przed wyjazdem za granicę, bo osoba z ograniczonym obowiązkiem wyjeżdża przed terminem.",
            (PIT_45_7,),
        )
    _termin_korekty_opp(r, ostatni, t.dzien)
    if d.zlozono is None:
        return r.wynik()
    uznane = d.zlozono
    # Przy wcześniejszym terminie z ust. 7 porównuje się dzień złożenia bez przesunięcia na początek zwykłego terminu.
    if wczesniej is None and t.najwczesniej is not None and d.zlozono < t.najwczesniej:
        # Zeznanie złożone przed początkiem terminu uznaje się za złożone w dniu jego początku.
        uznane = t.najwczesniej
    r.ustal(
        "uznane_za_zlozone",
        "Dzień uznany za dzień złożenia",
        uznane,
        "Zeznanie złożone przed początkiem terminu uznaje się za złożone w jego pierwszym dniu.",
        (PIT_45_1,),
    )
    r.porownaj_dni("w_terminie", "Złożone w terminie", uznane, Relacja.NIE_WIEKSZE, ostatni, (PIT_45_1,))
    return r.wynik()


def _dzien_przed_wyjazdem(d: DaneTerminuZeznania, dzien_terminu: date) -> date | None:
    # Wcześniejszy termin dotyczy tylko osoby z art. 3 ust. 2a, która wyjeżdża przed terminem (ust. 7).
    # Wybór z ust. 7a przywraca zwykły termin, więc wtedy nic się nie przesuwa.
    wyjazd = d.wyjazd
    if d.rezydencja is not Rezydencja.OGRANICZONY or wyjazd is None:
        return None
    if wyjazd.zwykly_termin_7a or wyjazd.dzien >= dzien_terminu:
        return None
    return dzien_przed(wyjazd.dzien)


def _termin_korekty_opp(r: Rachunek, ostatni: date, dzien_terminu: date) -> None:
    # Korekta z 1,5 % ma miesiąc od terminu, a termin na sobotę albo dzień wolny przesuwa się na dzień roboczy.
    # Liczbę miesięcy czyta się z przepisu na zwykły dzień terminu, bo wcześniejszy dzień przed wyjazdem może wypaść przed 1.04.2026.
    miesiac = r.przepis("pit.opp_korekta_miesiace", dzien_terminu, jako="pit.opp_korekta_miesiace")
    po_miesiacu = r.przesun(
        "termin_korekty_opp_po_miesiacu",
        "Ostatni dzień korekty przed przesunięciem na dzień roboczy",
        ostatni,
        miesiac,
        (PIT_45C_1_2,),
    )
    roboczy = przesun_roboczy(po_miesiacu)
    r.ustal(
        "termin_korekty_opp",
        "Ostatni dzień korekty z 1,5 %",
        roboczy,
        "Dzień po miesiącu od terminu, przesunięty na dzień roboczy.",
        (PIT_45C_1_2, OP_12_5),
    )


def przesun_roboczy(dzien: date) -> date:
    # Termin przypadający na sobotę albo dzień wolny kończy się następnego dnia roboczego, jak w Ordynacji podatkowej.
    return przesun(dzien, Przesuniecie.NASTEPNY_ROBOCZY)


def _urzad(r: Rachunek, d: DaneUrzeduZeznania) -> Obliczenie:
    match d.rezydencja:
        case Rezydencja.POLSKA:
            urzad = d.urzad_w_dniu
            przepis = PIT_45_1B
            pole = "urzad_w_dniu"
        case Rezydencja.WYJECHAL:
            urzad = d.urzad_ostatni
            przepis = PIT_45_1B
            pole = "urzad_ostatni"
        case Rezydencja.OGRANICZONY:
            urzad = d.urzad_zagraniczny
            przepis = PIT_45_1C
            pole = "urzad_zagraniczny"
        case _:
            assert_never(d.rezydencja)
    if not urzad:
        if d.rezydencja is Rezydencja.OGRANICZONY:
            raise Odmowa(
                "pit.zeznanie_brak_urzedu_zagranicznego",
                "Osoba mieszkająca za granicą składa zeznanie do urzędu dla osób zagranicznych. Brakuje jego kodu.",
                "Wpisz kod tego urzędu.",
                pole="urzad_zagraniczny",
                przepisy=(przepis,),
            )
        raise Odmowa(
            "pit.zeznanie_brak_urzedu",
            "Nie wiemy, który urząd skarbowy był właściwy tego dnia.",
            "Uzupełnij urząd w danych firmy albo wspólnika.",
            pole=pole,
            przepisy=(przepis,),
        )
    r.ustal(
        "urzad",
        "Urząd skarbowy zeznania",
        urzad,
        "Urząd według rezydencji: miejsca zamieszkania w dniu składania albo ostatniego miejsca w Polsce.",
        (przepis,),
    )
    return r.wynik()


TERMIN_ZEZNANIA = Wybor[DaneTerminuZeznania](
    klucz="pit.termin_zeznania",
    od=OD,
    wiersze=f_osoba(OD, _termin_skala, _termin_liniowy, None),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

URZAD_ZEZNANIA = Wybor[DaneUrzeduZeznania](
    klucz="pit.urzad_zeznania",
    od=OD,
    wiersze=f_osoba(OD, _urzad, _urzad, _urzad),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneTerminuZeznania] | Wybor[DaneUrzeduZeznania], ...] = (TERMIN_ZEZNANIA, URZAD_ZEZNANIA)
