"""Moment obowiązku podatkowego i adnotacje na fakturze (art. 19a i art. 106e ust. 1 ustawy o VAT).

Dzień obowiązku liczy `moment_obowiazku`, a adnotacje na fakturze `adnotacje_faktury`. Dzień, według którego
wybiera się wiersz tabeli reguł, ustala `usluga_moment`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.vat.dane import DaneAdnotacji, DaneMomentu, PodstawaZwolnienia, RodzajSprzedazy
from eliczydlo.moduly.vat.podstawy import (
    ART_19A_1,
    ART_19A_5,
    ART_19A_5_PKT_3_LIT_A,
    ART_19A_7,
    ART_19A_8,
    ART_106E_1_16,
    ART_106E_1_19A,
    ART_106E_1_27,
    OD,
    OD_T,
    VAT_113_1,
    VAT_113_9,
)
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "vat.brak_dnia_wykonania",
    "vat.moment_nieobslugiwany",
    "vat.brak_podstawy_zwolnienia",
    "vat.brak_numeru_ex",
)

# Zwolnienie z art. 113 ust. 1 i 9 ma stały napis, a przepis wpisany przez użytkownika dotyczy tylko zwolnień innych niż ten i rozporządzenia.
PODSTAWA_ART_113 = "art. 113 ust. 1 i 9 ustawy o VAT"


def brak_dnia_wykonania() -> Odmowa:
    return Odmowa(
        kod="vat.brak_dnia_wykonania",
        komunikat="Brakuje dnia sprzedaży.",
        co_dalej="Wpisz dzień dostawy towaru albo wykonania usługi.",
        pole="wykonanie",
        przepisy=(ART_19A_1,),
    )


def zaliczka_przed_wykonaniem(d: DaneMomentu) -> tuple[Decimal, date] | None:
    """Kwota i dzień zaliczki, gdy zaliczka wpłynęła przed wykonaniem albo wykonania jeszcze nie ma.

    Zaliczka wpłacona w dniu wykonania nie jest wcześniejsza, więc obowiązek ma wtedy zwykły dzień.
    """
    if d.zaliczka is None or d.dzien_zaliczki is None:
        return None
    if d.wykonanie is None or d.dzien_zaliczki < d.wykonanie:
        return d.zaliczka, d.dzien_zaliczki
    return None


def _przepisy_zwolnienia(zwolnienie: PodstawaZwolnienia) -> tuple[Podstawa, ...]:
    # Zwolnienie z art. 113 ma stały napis, więc jego ustępy 1 i 9 są w śladzie. Przy pozostałych zwolnieniach przepis podaje użytkownik.
    if zwolnienie is PodstawaZwolnienia.ART_113:
        return (ART_106E_1_19A, VAT_113_1, VAT_113_9)
    return (ART_106E_1_19A,)


def _nieobslugiwany() -> Odmowa:
    return Odmowa(
        kod="vat.moment_nieobslugiwany",
        komunikat="Ta sprzedaż ma osobną zasadę daty podatku VAT.",
        co_dalej="Wpisz dzień powstania obowiązku ręcznie w rejestrze VAT.",
        pole="rodzaj",
        przepisy=(ART_19A_5,),
    )


def _zaliczka(r: Rachunek, kwota: Decimal, dzien: date, *, z_wykonaniem: bool) -> Obliczenie:
    # Obowiązek powstaje w odniesieniu do otrzymanej kwoty, a reszta ceny, gdy usługa jest już wykonana, ma własny dzień.
    r.ustal(
        "dzien_obowiazku", "Dzień powstania obowiązku", dzien,
        "Obowiązek powstaje z otrzymaniem zaliczki, w odniesieniu do jej kwoty.", (ART_19A_8,),
    )
    zaliczka = r.dana("kwota_obowiazku", "Kwota objęta obowiązkiem", kwota, Jednostka.ZL)
    if z_wykonaniem:
        r.ustal(
            "zostaje_reszta", "Reszta ceny ma osobny dzień obowiązku", True,
            "Usługa została wykonana, więc reszta ceny ma osobny dzień obowiązku.", (ART_19A_8,),
        )
    return r.wynik(zaliczka)


def _ogolna(r: Rachunek, wykonanie: date) -> Obliczenie:
    r.ustal(
        "dzien_obowiazku", "Dzień powstania obowiązku", wykonanie,
        "Obowiązek powstaje z dniem wykonania usługi albo dostawy.", (ART_19A_1,),
    )
    return r.wynik()


def _budowlana(r: Rachunek, wykonanie: date, faktura: date | None) -> Obliczenie:
    # Termin liczy się od wykonania, a wersję przepisu wybiera dzień badania. Przesunięcie na dzień roboczy jest w terminie.
    termin = r.termin("vat.faktura_budowlana_dni", wykonanie, wersja_na=r.dzien)
    if faktura is not None and r.porownaj_dni(
        "faktura_w_terminie", "Faktura wystawiona w terminie", faktura, Relacja.NIE_WIEKSZE, termin.dzien,
        (ART_19A_5_PKT_3_LIT_A,),
    ):
        r.ustal(
            "dzien_obowiazku", "Dzień powstania obowiązku", faktura,
            "Faktura wystawiona w terminie wyznacza dzień obowiązku.", (ART_19A_5_PKT_3_LIT_A,),
        )
        return r.wynik()
    r.ustal(
        "dzien_obowiazku", "Dzień powstania obowiązku", termin.dzien,
        "Faktury brak albo jest po terminie, więc obowiązek powstaje w dniu terminu.", (ART_19A_7,),
    )
    return r.wynik()


def _wykonanie(r: Rachunek, d: DaneMomentu, wykonanie: date) -> Obliczenie:
    match d.rodzaj:
        case RodzajSprzedazy.OGOLNA:
            return _ogolna(r, wykonanie)
        case RodzajSprzedazy.BUDOWLANA_DLA_PODATNIKA:
            return _budowlana(r, wykonanie, d.faktura)
        case RodzajSprzedazy.INNY_MOMENT:
            # Ten rodzaj odrzuca `moment_obowiazku` przed zaliczką; gałąź zostaje, bo match obejmuje każdy rodzaj.
            raise _nieobslugiwany()
        case _:
            assert_never(d.rodzaj)


def moment_obowiazku(r: Rachunek, d: DaneMomentu) -> Obliczenie:
    if d.rodzaj is RodzajSprzedazy.INNY_MOMENT:
        raise _nieobslugiwany()
    if d.zaliczka is not None and d.dzien_zaliczki is not None and d.wykonanie is not None:
        # Porównanie zostaje w śladzie, także gdy zaliczka wpłynęła w dniu wykonania i nie wyprzedza go.
        r.porownaj_dni(
            "zaliczka_przed_wykonaniem", "Zaliczka wpłynęła przed wykonaniem", d.dzien_zaliczki, Relacja.MNIEJSZE,
            d.wykonanie, (ART_19A_8,),
        )
    zaliczka = zaliczka_przed_wykonaniem(d)
    if zaliczka is not None:
        kwota, dzien = zaliczka
        return _zaliczka(r, kwota, dzien, z_wykonaniem=d.wykonanie is not None)
    if d.wykonanie is None:
        raise brak_dnia_wykonania()
    return _wykonanie(r, d, d.wykonanie)


def _podstawa_zwolnienia(zwolnienie: PodstawaZwolnienia, przepis: str | None) -> str:
    match zwolnienie:
        case PodstawaZwolnienia.ART_113:
            return PODSTAWA_ART_113
        case PodstawaZwolnienia.ART_43 | PodstawaZwolnienia.ROZPORZADZENIE:
            if przepis is None or not przepis.strip():
                raise Odmowa(
                    kod="vat.brak_podstawy_zwolnienia",
                    komunikat="Faktura zwolniona z VAT nie ma podstawy zwolnienia.",
                    co_dalej="Wpisz przepis, na przykład art. 43 ust. 1 pkt 19 ustawy o VAT.",
                    pole="przepis",
                    przepisy=(ART_106E_1_19A,),
                )
            return przepis
        case _:
            assert_never(zwolnienie)


def _numer_ex(numer: str | None) -> str:
    if numer is None or not numer.strip():
        raise Odmowa(
            kod="vat.brak_numeru_ex",
            komunikat="Brakuje numeru EX nabywcy.",
            co_dalej="Poproś nabywcę o numer i wpisz go.",
            pole="numer_ex",
            przepisy=(ART_106E_1_27,),
        )
    return numer


def adnotacje_faktury(r: Rachunek, d: DaneAdnotacji) -> Obliczenie:
    potrzebna = d.metoda_kasowa or d.zwolnienie is not None or d.nabywca_z_numerem_ex
    r.ustal(
        "sa_adnotacje", "Faktura wymaga adnotacji", potrzebna,
        "Faktura ma adnotację, gdy sprzedaż jest kasowa, zwolniona albo nabywca ma numer EX.",
        (ART_106E_1_16, ART_106E_1_19A, ART_106E_1_27),
    )
    if d.metoda_kasowa:
        r.ustal(
            "metoda_kasowa", "Adnotacja o metodzie kasowej", "metoda kasowa",
            "Sprzedaż rozlicza się metodą kasową.", (ART_106E_1_16,),
        )
    if d.zwolnienie is not None:
        r.ustal(
            "podstawa_zwolnienia", "Podstawa zwolnienia", _podstawa_zwolnienia(d.zwolnienie, d.przepis),
            "Faktura zwolniona z VAT podaje podstawę zwolnienia.", _przepisy_zwolnienia(d.zwolnienie),
        )
    if d.nabywca_z_numerem_ex:
        r.ustal(
            "numer_ex_nabywcy", "Numer EX nabywcy", _numer_ex(d.numer_ex),
            "Nabywca z numerem EX podaje ten numer na fakturze.", (ART_106E_1_27,),
        )
    return r.wynik()


WYBOR_MOMENT = Wybor(
    klucz="vat.moment_obowiazku",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=moment_obowiazku, okno=Okno(OD, None)),),
)

WYBOR_ADNOTACJE = Wybor(
    klucz="vat.adnotacje_faktury",
    od=OD_T,
    wiersze=(Wiersz(gdy=Gdy(), regula=adnotacje_faktury, okno=Okno(OD_T, None)),),
)

WYBORY: tuple[Wybor[DaneMomentu] | Wybor[DaneAdnotacji], ...] = (WYBOR_MOMENT, WYBOR_ADNOTACJE)
