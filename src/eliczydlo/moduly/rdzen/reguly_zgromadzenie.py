"""Reguły zgromadzenia wspólników spółki z o.o.: zgody na zawiadomienia, zwołanie, pełnomocnictwo, dokumenty, porządek obrad i strata kapitału."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.dane_uchwaly import RodzajUchwaly
from eliczydlo.moduly.rdzen.dane_zgromadzenie import (
    DaneStraty,
    DaneZadania,
    DaneZgody,
    DanePelnomocnika,
    DanePorzadku,
    DaneZwolania,
    FormaZgody,
    SposobZawiadomienia,
)
from eliczydlo.moduly.rdzen.podstawy import (
    BRAK_ZOO,
    KSH_191_2,
    KSH_231_2,
    KSH_233_1,
    KSH_238_1,
    KSH_243_2,
    KSH_243_3,
    ZMIANA_2026_1440_ART_1_PKT_1,
    ZMIANA_2026_1440_ART_1_PKT_2,
    ZMIANA_2026_1440_ART_3_1,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu KSH: DU/2000/1037 t.j. 2024 poz. 18, od 5.12.2023.
OD = date(2023, 12, 5)
# Ustawa DU/2026/1440 zmienia zgody i pełnomocnictwa od 3.12.2026. Zgody i pełnomocnictwa sprzed tej daty
# ocenia się po dotychczasowemu, więc o wyborze decyduje dzień zgody albo pełnomocnictwa, nie dzień zgromadzenia.
OD_ZMIANY = date(2026, 12, 3)
DO_PRZED_ZMIANA = date(2026, 12, 2)

_TYLKO_ZOO = Gdy(forma=(Forma.SPOLKA_ZOO,))

_BRAK_ZOO = Brak(
    gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
    stan=Stan.NIE_DOTYCZY,
    kod=BRAK_ZOO[0],
    komunikat=BRAK_ZOO[1],
    co_dalej=BRAK_ZOO[2],
    okno=Okno(OD, None),
)

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.zawiadomienie_bez_zgody",
    "rdzen.zawiadomienie_za_pozno",
    "rdzen.pelnomocnictwo_zla_forma",
    "rdzen.pelnomocnik_z_firmy",
)

_ELEKTRONICZNE = (SposobZawiadomienia.E_DORECZENIA, SposobZawiadomienia.EMAIL)

_PODSTAWY_ZGODY: tuple[Podstawa, ...] = (KSH_238_1, ZMIANA_2026_1440_ART_1_PKT_1)
_PODSTAWY_PELNOMOCNICTWA: tuple[Podstawa, ...] = (KSH_243_2, ZMIANA_2026_1440_ART_1_PKT_2)


def _forma_wystarcza(forma: FormaZgody, umowa_wymaga_pisemnej: bool, dokumentowa_wystarcza: bool) -> bool:
    # Pisemna forma zawsze wystarcza. Dokumentowa wystarcza tylko po zmianie i tylko bez wymogu umowy.
    if forma is FormaZgody.PISEMNA:
        return True
    return forma is FormaZgody.DOKUMENTOWA and dokumentowa_wystarcza and not umowa_wymaga_pisemnej


def zgoda_pisemna(r: Rachunek, d: DaneZgody) -> Obliczenie:
    # Przed 3.12.2026 zgoda na zawiadomienie elektroniczne musi być pisemna.
    wazna = _forma_wystarcza(d.forma, d.umowa_wymaga_pisemnej, dokumentowa_wystarcza=False)
    r.ustal(
        "zgoda_wazna",
        "Zgoda na zawiadomienia elektroniczne jest ważna",
        wazna,
        "Przed zmianą zgoda musi być pisemna, a dzień zgody liczy się po dotychczasowemu.",
        (*_PODSTAWY_ZGODY, ZMIANA_2026_1440_ART_3_1),
    )
    return r.wynik()


def zgoda_dokumentowa(r: Rachunek, d: DaneZgody) -> Obliczenie:
    # Od 3.12.2026 wystarcza forma dokumentowa, chyba że umowa wymaga pisemnej.
    wazna = _forma_wystarcza(d.forma, d.umowa_wymaga_pisemnej, dokumentowa_wystarcza=True)
    r.ustal(
        "zgoda_wazna",
        "Zgoda na zawiadomienia elektroniczne jest ważna",
        wazna,
        "Od zmiany wystarcza forma dokumentowa, a umowa z wymogiem pisemnym nadal wymaga pisemnej.",
        _PODSTAWY_ZGODY,
    )
    return r.wynik()


def zwolanie_zgromadzenia(r: Rachunek, d: DaneZwolania) -> Obliczenie:
    termin = r.termin("rdzen.termin_zwolania", r.dzien, jako="wyslac_do")
    for i, zawiadomienie in enumerate(d.zawiadomienia):
        if zawiadomienie.sposob in _ELEKTRONICZNE and not zawiadomienie.zgoda_wazna:
            raise Odmowa(
                "rdzen.zawiadomienie_bez_zgody",
                "Wspólnik nie zgodził się na zawiadomienia elektroniczne.",
                "Wyślij list polecony.",
                pole=f"zawiadomienia.{i}.sposob",
                przepisy=(KSH_238_1, ZMIANA_2026_1440_ART_1_PKT_1),
            )
        if not r.porownaj_dni(
            f"zawiadomienie.{i}.na_czas",
            "Zawiadomienie wysłano nie później niż termin",
            zawiadomienie.wyslano,
            Relacja.NIE_WIEKSZE,
            termin.dzien,
            (KSH_238_1,),
        ):
            raise Odmowa(
                "rdzen.zawiadomienie_za_pozno",
                "Zawiadomienie wysłano za późno.",
                "Przesuń zgromadzenie.",
                pole=f"zawiadomienia.{i}.wyslano",
                przepisy=(KSH_238_1,),
            )
    return r.wynik()


def _pelnomocnictwo(r: Rachunek, d: DanePelnomocnika, dokumentowa_wystarcza: bool) -> Obliczenie:
    if not _forma_wystarcza(d.forma, d.umowa_wymaga_pisemnej, dokumentowa_wystarcza):
        raise Odmowa(
            "rdzen.pelnomocnictwo_zla_forma",
            "To pełnomocnictwo ma złą formę.",
            "Udziel go na piśmie.",
            pole="forma",
            przepisy=_PODSTAWY_PELNOMOCNICTWA,
        )
    if d.czlonek_zarzadu_lub_pracownik:
        raise Odmowa(
            "rdzen.pelnomocnik_z_firmy",
            "Członek zarządu i pracownik nie mogą być pełnomocnikami.",
            "Wybierz inną osobę.",
            pole="czlonek_zarzadu_lub_pracownik",
            przepisy=(KSH_243_3,),
        )
    r.ustal(
        "pelnomocnictwo_wazne",
        "Pełnomocnictwo na zgromadzenie jest ważne",
        True,
        "Forma i osoba pełnomocnika spełniają wymogi.",
        _PODSTAWY_PELNOMOCNICTWA,
    )
    return r.wynik()


def pelnomocnik_pisemny(r: Rachunek, d: DanePelnomocnika) -> Obliczenie:
    return _pelnomocnictwo(r, d, dokumentowa_wystarcza=False)


def pelnomocnik_dokumentowy(r: Rachunek, d: DanePelnomocnika) -> Obliczenie:
    return _pelnomocnictwo(r, d, dokumentowa_wystarcza=True)


def wydanie_dokumentow(r: Rachunek, _d: DaneZadania) -> Obliczenie:
    r.termin("rdzen.termin_wydania_dokumentow", r.dzien, jako="wydac_do")
    return r.wynik()


_WYMAGANE_ZAWSZE: tuple[RodzajUchwaly, ...] = (RodzajUchwaly.ZATWIERDZENIE_SPRAWOZDANIA, RodzajUchwaly.ABSOLUTORIUM)

_NAZWY_UCHWAL: dict[RodzajUchwaly, str] = {
    RodzajUchwaly.ZATWIERDZENIE_SPRAWOZDANIA: "zatwierdzenie sprawozdania",
    RodzajUchwaly.ABSOLUTORIUM: "absolutorium",
    RodzajUchwaly.PODZIAL_ZYSKU: "podział zysku",
    RodzajUchwaly.POKRYCIE_STRATY: "pokrycie straty",
}


def porzadek_zwyczajnego(r: Rachunek, d: DanePorzadku) -> Obliczenie:
    wynik = r.dana("wynik_roku", "Wynik roku", d.wynik_roku, Jednostka.ZL)
    wymagane: list[tuple[RodzajUchwaly, Podstawa]] = [(rodzaj, KSH_231_2) for rodzaj in _WYMAGANE_ZAWSZE]
    # Podział zysku albo pokrycie straty nie trafia do porządku, gdy umowa wyłącza te sprawy spod zgromadzenia.
    if not d.podzial_poza_zgromadzeniem:
        if wynik.wartosc > 0:
            wymagane.append((RodzajUchwaly.PODZIAL_ZYSKU, KSH_231_2))
        elif wynik.wartosc < 0:
            wymagane.append((RodzajUchwaly.POKRYCIE_STRATY, KSH_231_2))
    brakujace = [(rodzaj, podstawa) for rodzaj, podstawa in wymagane if rodzaj not in d.rodzaje]
    for rodzaj, podstawa in brakujace:
        r.ustal(
            f"brakuje.{rodzaj.name.lower()}",
            f"Brakuje uchwały: {_NAZWY_UCHWAL[rodzaj]}",
            True,
            "Ta uchwała ma być w porządku obrad zwyczajnego zgromadzenia.",
            (podstawa, KSH_191_2) if rodzaj in (RodzajUchwaly.PODZIAL_ZYSKU, RodzajUchwaly.POKRYCIE_STRATY) else (podstawa,),
        )
    if not brakujace:
        r.ustal(
            "porzadek_pelny",
            "Porządek obrad ma wszystkie wymagane uchwały",
            True,
            "Żadna wymagana uchwała nie brakuje.",
            (KSH_231_2,),
        )
    return r.wynik(wynik)


def strata_kapitalu(r: Rachunek, d: DaneStraty) -> Obliczenie:
    roku = r.dana("strata_roku", "Strata roku obrotowego", d.strata_roku, Jednostka.ZL)
    ubiegle = r.dana("straty_ubiegle", "Niepokryte straty z lat ubiegłych", d.straty_ubiegle, Jednostka.ZL)
    strata = r.suma("strata", "Strata bilansowa", roku, ubiegle, przepisy=(KSH_233_1,))
    zapasowy = r.dana("kapital_zapasowy", "Kapitał zapasowy", d.kapital_zapasowy, Jednostka.ZL)
    rezerwowe = r.dana("kapitaly_rezerwowe", "Kapitały rezerwowe", d.kapitaly_rezerwowe, Jednostka.ZL)
    kapital = r.dana("kapital_zakladowy", "Kapitał zakładowy", d.kapital_zakladowy, Jednostka.ZL)
    czesc = r.przepis("rdzen.strata_czesc_kapitalu")
    polowa = r.iloczyn("czesc_kapitalu", "Część kapitału zakładowego w progu", kapital, czesc, przepisy=(KSH_233_1,))
    prog = r.suma(
        "prog", "Próg straty: kapitały zapasowy i rezerwowe oraz część kapitału",
        zapasowy, rezerwowe, polowa, przepisy=(KSH_233_1,),
    )
    r.porownaj(
        "zwolac_niezwlocznie",
        "Strata przewyższa próg, zarząd zwołuje zgromadzenie niezwłocznie",
        strata,
        Relacja.WIEKSZE,
        prog,
        (KSH_233_1,),
    )
    return r.wynik(strata)


W_ZGODA: Wybor[DaneZgody] = Wybor(
    klucz="rdzen.zgoda_na_zawiadomienie",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=zgoda_pisemna, okno=Okno(OD, DO_PRZED_ZMIANA)),
        Wiersz(gdy=_TYLKO_ZOO, regula=zgoda_dokumentowa, okno=Okno(OD_ZMIANY, None)),
        _BRAK_ZOO,
    ),
)

W_ZWOLANIE: Wybor[DaneZwolania] = Wybor(
    klucz="rdzen.zwolanie_zgromadzenia",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=zwolanie_zgromadzenia, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)

W_PELNOMOCNIK: Wybor[DanePelnomocnika] = Wybor(
    klucz="rdzen.pelnomocnik_na_zgromadzenie",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=pelnomocnik_pisemny, okno=Okno(OD, DO_PRZED_ZMIANA)),
        Wiersz(gdy=_TYLKO_ZOO, regula=pelnomocnik_dokumentowy, okno=Okno(OD_ZMIANY, None)),
        _BRAK_ZOO,
    ),
)

W_WYDANIE: Wybor[DaneZadania] = Wybor(
    klucz="rdzen.wydanie_dokumentow",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=wydanie_dokumentow, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)

W_PORZADEK: Wybor[DanePorzadku] = Wybor(
    klucz="rdzen.porzadek_zwyczajnego",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=porzadek_zwyczajnego, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)

W_STRATA: Wybor[DaneStraty] = Wybor(
    klucz="rdzen.strata_kapitalu",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=strata_kapitalu, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)
