"""Reguły przeliczenia kwot z walut na złote i momentu WDT (art. 20 i 31a ustawy o VAT)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.vat.dane_przeliczenie import DanePrzeliczenia, DaneWdt, Przeznaczenie, ZrodloKursu
from eliczydlo.moduly.vat.podstawy import OD_PRZELICZEN, VAT_20_1, VAT_31A_1, VAT_106E_11_ZD3
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "vat.kurs_zly_dzien",
    "vat.brak_kursu_ebc_przeliczenia",
    "vat.wdt_faktura_przed_dostawa",
)


def _data(dzien: date) -> str:
    return dzien.strftime("%d.%m.%Y")


def _brak_kursu_ebc(pole: str) -> Odmowa:
    return Odmowa(
        kod="vat.brak_kursu_ebc_przeliczenia",
        komunikat="Nie podano kursu Europejskiego Banku Centralnego.",
        co_dalej="Wpisz kurs i jego dzień albo wybierz NBP.",
        pole=pole,
        przepisy=(VAT_31A_1,),
    )


def _kurs(d: DanePrzeliczenia) -> tuple[Decimal, date]:
    # Kurs NBP daje usługa z rdzenia razem z dniem, więc brak tam to błąd programu. Kurs EBC podaje użytkownik.
    if d.zrodlo is ZrodloKursu.NBP and (d.kurs is None or d.dzien_kursu is None):
        raise ValueError("Kurs NBP z rdzenia przychodzi razem z dniem kursu.")
    if d.kurs is None:
        raise _brak_kursu_ebc("kurs")
    if d.dzien_kursu is None:
        raise _brak_kursu_ebc("dzien_kursu")
    return d.kurs, d.dzien_kursu


def _dzien_kursu(r: Rachunek, d: DanePrzeliczenia, dzien_kursu: date) -> None:
    # Kurs NBP jest z ostatniego dnia roboczego przed dniem obowiązku, a kurs EBC z dnia przed nim (art. 31a ust. 1).
    match d.zrodlo:
        case ZrodloKursu.NBP:
            oczekiwany = r.termin("vat.kurs_nbp_dzien", d.dzien_odniesienia).dzien
        case ZrodloKursu.EBC:
            if d.ostatni_dzien_ebc is None:
                raise ValueError("Kurs EBC wymaga dnia ostatniego kursu EBC, a liczy go usługa.")
            oczekiwany = d.ostatni_dzien_ebc
        case _:
            assert_never(d.zrodlo)
    if dzien_kursu != oczekiwany:
        raise Odmowa(
            kod="vat.kurs_zly_dzien",
            komunikat=f"Kurs ma być z {_data(oczekiwany)}.",
            co_dalej="Wybierz kurs z tego dnia.",
            pole="dzien_kursu",
            przepisy=(VAT_31A_1,),
        )
    r.ustal(
        "dzien_kursu",
        "Dzień kursu",
        dzien_kursu,
        f"Kurs z dnia {_data(dzien_kursu)} to dzień wskazany w przepisie.",
        (VAT_31A_1,),
    )


def przeliczenie_waluty(r: Rachunek, d: DanePrzeliczenia) -> Obliczenie:
    # Kod waluty nie zmienia wyniku, bo kurs jest już wybrany dla tej waluty, także dla euro.
    kwota = r.dana("kwota", "Kwota w walucie", d.kwota, Jednostka.WALUTA)
    wartosc_kursu, dzien_kursu = _kurs(d)
    kurs = r.dana("kurs", "Kurs w złotych za jednostkę waluty", wartosc_kursu, Jednostka.ZL_ZA_WALUTE)
    _dzien_kursu(r, d, dzien_kursu)
    surowa = r.przelicz("kwota_przeliczona", "Kwota w złotych przed zaokrągleniem", kwota, kurs, (VAT_31A_1,))
    match d.przeznaczenie:
        case Przeznaczenie.PODATEK_FAKTURY:
            podstawy: tuple[Podstawa, ...] = (VAT_106E_11_ZD3,)
        case Przeznaczenie.PODSTAWA:
            # Przepis nie nakazuje zaokrąglać podstawy, więc grosz przy podstawie to założenie programu.
            podstawy = ()
        case _:
            assert_never(d.przeznaczenie)
    kwota_zl = r.zaokraglij("kwota_zl", "Kwota w złotych", surowa, Zaokraglenie.GROSZ_OD_POLOWY, podstawy)
    return r.wynik(kwota_zl)


def moment_wdt(r: Rachunek, d: DaneWdt) -> Obliczenie:
    najpozniej = r.termin("vat.wdt_najpozniej", d.dostawa).dzien
    if d.faktura is None:
        r.ustal(
            "dzien_obowiazku",
            "Dzień powstania obowiązku",
            najpozniej,
            "Faktury nie wystawiono, więc obowiązek powstaje najpóźniej w terminie.",
            (VAT_20_1,),
        )
        return r.wynik()
    # Faktura przed dostawą daje dwa możliwe skutki, więc program odmawia i nie wybiera żadnego.
    if r.porownaj_dni(
        "faktura_przed_dostawa", "Faktura wystawiona przed dostawą", d.faktura, Relacja.MNIEJSZE, d.dostawa, (VAT_20_1,)
    ):
        raise Odmowa(
            kod="vat.wdt_faktura_przed_dostawa",
            komunikat="Fakturę wystawiono przed dostawą.",
            co_dalej="Ustal okres z doradcą.",
            pole="faktura",
            przepisy=(VAT_20_1,),
        )
    if r.porownaj_dni(
        "faktura_do_terminu", "Faktura wystawiona do najpóźniejszego dnia", d.faktura, Relacja.NIE_WIEKSZE, najpozniej,
        (VAT_20_1,),
    ):
        dzien = d.faktura
        opis = "Obowiązek powstaje z chwilą wystawienia faktury, bo była wystawiona do najpóźniejszego dnia."
    else:
        dzien = najpozniej
        opis = "Obowiązek powstaje najpóźniej w terminie, bo faktura była wystawiona później."
    r.ustal("dzien_obowiazku", "Dzień powstania obowiązku", dzien, opis, (VAT_20_1,))
    return r.wynik()


# Dostawa wewnątrzwspólnotowa wykazuje się tylko przez czynnego podatnika VAT, zwolniony nie ma tego obowiązku.
BRAK_WDT_ZWOLNIONY = Brak(
    gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
    stan=Stan.NIE_DOTYCZY,
    kod="vat.wdt_tylko_czynny",
    komunikat="Dostawa wewnątrzwspólnotowa dotyczy tylko czynnego podatnika VAT.",
    co_dalej="Sprawdź status VAT firmy na dzień dostawy.",
    okno=Okno(OD_PRZELICZEN, None),
    przepisy=(VAT_20_1,),
)

WYBOR_PRZELICZENIE_WALUTY = Wybor(
    klucz="vat.przeliczenie_waluty",
    od=OD_PRZELICZEN,
    wiersze=(Wiersz(gdy=Gdy(), regula=przeliczenie_waluty, okno=Okno(OD_PRZELICZEN, None)),),
)

WYBOR_MOMENT_WDT = Wybor(
    klucz="vat.moment_wdt",
    od=OD_PRZELICZEN,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=moment_wdt, okno=Okno(OD_PRZELICZEN, None)),
        BRAK_WDT_ZWOLNIONY,
    ),
)

WYBORY: tuple[Wybor[DanePrzeliczenia] | Wybor[DaneWdt], ...] = (WYBOR_PRZELICZENIE_WALUTY, WYBOR_MOMENT_WDT)
