"""Reguły `cit.estonski_pierwszy_rok` i `cit.estonski_kapital`: pierwszy rok ryczałtu i kapitał własny z lat zysku."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.cit.dane_estonski import DaneKapitalu, DanePierwszegoRoku, RokKapitalu
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    CIT_28D_1_2,
    CIT_28D_2,
    CIT_28E_1,
    CIT_28J_5,
    CIT_28J_5_UCHYLONY,
    CIT_28M_1_5,
    CIT_2026_5_1,
    OD_ROKU_PODATKOWEGO,
    WEJSCIE_W_ZYCIE_2027,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "cit.estonski_tylko_od_poczatku_roku",
    "cit.estonski_brak_sprawozdania",
    "cit.estonski_podzial_ponad_zysk",
)

_OKNO = Okno(OD_ROKU_PODATKOWEGO, None)
# Przepis przejściowy o sprawozdaniu dotyczy wyborów przed 1.01.2027, więc termin liczy się od końca 2026 r.
_ZDARZENIE_SPRAWOZDANIA = date(2026, 12, 31)
_PRZEPISY_KAPITALU = (CIT_28D_1_2, CIT_28D_2, CIT_28M_1_5)
_PRZEPISY_W_TRAKCIE_ROKU = (CIT_28J_5, CIT_2026_5_1)
_PRZEPISY_OD_2027 = (CIT_28E_1, CIT_28J_5_UCHYLONY, WEJSCIE_W_ZYCIE_2027)


def _brak_sprawozdania(pole: str) -> Odmowa:
    return Odmowa(
        kod="cit.estonski_brak_sprawozdania",
        komunikat="Wybór ryczałtu w trakcie roku wymaga pierwszego dnia miesiąca, zamknięcia ksiąg i sprawozdania "
        "finansowego.",
        co_dalej="Sprawdź, czy sprawozdanie przekazano Szefowi KAS do 31 stycznia 2027 r. "
        "(gdy to sobota albo dzień wolny, do następnego dnia roboczego).",
        pole=pole,
        przepisy=_PRZEPISY_W_TRAKCIE_ROKU,
    )


def _wynik_roku(r: Rachunek, d: DanePierwszegoRoku, opis: str, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    # Rok podatkowy to rok obrotowy, a wybór w trakcie roku zaczyna go od pierwszego dnia miesiąca.
    r.ustal("rok_od", "Pierwszy dzień roku podatkowego", d.pierwszy_dzien, opis, przepisy)
    r.ustal("rok_do", "Ostatni dzień roku podatkowego", d.koniec_roku_obrotowego, opis, przepisy)
    return r.wynik()


def estonski_pierwszy_rok(r: Rachunek, d: DanePierwszegoRoku) -> Obliczenie:
    """Pierwszy rok ryczałtu: od pierwszego dnia roku obrotowego, a w trakcie roku tylko z księgami i sprawozdaniem."""
    if d.pierwszy_dzien == d.poczatek_roku_obrotowego:
        return _wynik_roku(r, d, "Rok podatkowy to rok obrotowy.", (CIT_28E_1,))
    # Od 1.01.2027 ustawa nie zna wyboru w trakcie roku, więc ten warunek sprawdzamy przed pozostałymi.
    if r.obowiazuje("cit.estonski_nowe_brzmienie", d.pierwszy_dzien, jako="nowe_brzmienie"):
        raise Odmowa(
            kod="cit.estonski_tylko_od_poczatku_roku",
            komunikat="Od 1 stycznia 2027 r. ryczałt zaczyna się tylko z początkiem roku podatkowego.",
            co_dalej="Wybierz pierwszy dzień następnego roku obrotowego albo zmień rok obrotowy.",
            pole="pierwszy_dzien",
            przepisy=_PRZEPISY_OD_2027,
        )
    if d.pierwszy_dzien.day != 1:
        raise _brak_sprawozdania("pierwszy_dzien")
    if not d.ksiegi_zamkniete_dzien_wczesniej:
        raise _brak_sprawozdania("ksiegi_zamkniete_dzien_wczesniej")
    termin = r.termin("cit.estonski_sprawozdanie_przejsciowe", _ZDARZENIE_SPRAWOZDANIA, jako="termin_sprawozdania")
    przekazane = d.sprawozdanie_przekazane_kas is not None and r.porownaj_dni(
        "przekazane_do_terminu",
        "Sprawozdanie przekazane do terminu",
        d.sprawozdanie_przekazane_kas,
        Relacja.NIE_WIEKSZE,
        termin.dzien,
        (CIT_2026_5_1,),
    )
    if not (d.sprawozdanie_sporzadzone or przekazane):
        raise _brak_sprawozdania("sprawozdanie_sporzadzone")
    return _wynik_roku(r, d, "Wybór w trakcie roku zaczyna rok od pierwszego dnia miesiąca.", _PRZEPISY_W_TRAKCIE_ROKU)


@dataclass(frozen=True, slots=True)
class _Rok:
    """Kwoty jednego roku zysku, które składają się w sumy po grupach: lata sprzed ryczałtu i lata ryczałtu."""

    niepodzielony: Kwota
    na_kapitaly: Kwota
    niepokryta: Kwota
    # Dochód z tytułu zysku netto liczy się tylko w latach ryczałtu, więc w latach sprzed ryczałtu go nie ma.
    dochod: Kwota | None


def _rok(r: Rachunek, i: int, rok: RokKapitalu, zero: Kwota) -> _Rok:
    p = f"lata.{i}"
    r.ustal(f"{p}.koniec", "Koniec roku zysku", rok.koniec, "Rok ze stanu kapitału własnego.", _PRZEPISY_KAPITALU)
    wynik = r.dana(f"{p}.wynik_netto", "Wynik netto roku", rok.wynik_netto, Jednostka.ZL)
    wyplacono = r.dana(f"{p}.wyplacono_wspolnikom", "Wypłacono wspólnikom", rok.wyplacono_wspolnikom, Jednostka.ZL)
    pokrycie_sprzed = r.dana(
        f"{p}.pokrycie_strat_sprzed", "Pokryto straty sprzed ryczałtu", rok.pokrycie_strat_sprzed, Jednostka.ZL
    )
    pokrycie_innych = r.dana(
        f"{p}.pokrycie_innych_strat", "Pokryto inne straty", rok.pokrycie_innych_strat, Jednostka.ZL
    )
    na_kapitaly = r.dana(f"{p}.na_kapitaly", "Zysk odniesiony na kapitały", rok.na_kapitaly, Jednostka.ZL)
    strata_pokryta = r.dana(f"{p}.strata_pokryta", "Strata pokryta", rok.strata_pokryta, Jednostka.ZL)

    # Rok daje zysk albo stratę, ale nie oba, więc ta druga kwota wychodzi zerem.
    zysk = r.wieksza(f"{p}.zysk", "Zysk netto roku", wynik, zero, przepisy=_PRZEPISY_KAPITALU)
    wynik_odwrotny = r.roznica(f"{p}.wynik_odwrotny", "Wynik ze znakiem odwrotnym", zero, wynik,
                               przepisy=_PRZEPISY_KAPITALU)
    strata = r.wieksza(f"{p}.strata", "Strata netto roku", wynik_odwrotny, zero, przepisy=_PRZEPISY_KAPITALU)

    rozdzial = r.suma(
        f"{p}.rozdzial",
        "Wypłaty, pokrycia i kapitały roku",
        wyplacono,
        pokrycie_sprzed,
        pokrycie_innych,
        na_kapitaly,
        przepisy=_PRZEPISY_KAPITALU,
    )
    # Rozdział większy niż zysk dałby ujemny zysk niepodzielony, więc to błąd danych, a nie wynik do liczenia.
    if r.porownaj(
        f"{p}.rozdzial_ponad_zysk",
        "Rozdział przekracza zysk roku",
        rozdzial,
        Relacja.WIEKSZE,
        zysk,
        przepisy=_PRZEPISY_KAPITALU,
    ):
        raise Odmowa(
            kod="cit.estonski_podzial_ponad_zysk",
            komunikat="Podział i pokrycie strat przekraczają zysk netto roku.",
            co_dalej="Popraw uchwały albo wynik roku.",
            pole=f"lata.{i}.wyplacono_wspolnikom",
            przepisy=_PRZEPISY_KAPITALU,
        )

    niepodzielony = r.roznica(
        f"{p}.zysk_niepodzielony", "Zysk niepodzielony roku", zysk, rozdzial, przepisy=_PRZEPISY_KAPITALU
    )
    niepokryta = r.roznica(
        f"{p}.strata_niepokryta", "Strata niepokryta", strata, strata_pokryta, przepisy=_PRZEPISY_KAPITALU
    )
    dochod: Kwota | None = None
    if rok.na_ryczalcie:
        dochod = r.roznica(
            f"{p}.dochod_z_zysku",
            "Zysk po wypłatach i pokryciu strat",
            zysk,
            wyplacono,
            pokrycie_sprzed,
            pokrycie_innych,
            przepisy=_PRZEPISY_KAPITALU,
        )
    return _Rok(niepodzielony=niepodzielony, na_kapitaly=na_kapitaly, niepokryta=niepokryta, dochod=dochod)


def estonski_kapital(r: Rachunek, d: DaneKapitalu) -> Obliczenie:
    """Kapitał własny ryczałtu osobno dla lat sprzed ryczałtu i lat ryczałtu, z dochodem z zysku netto."""
    zero = r.zero("zero", "Zero", "Zysk i strata nie schodzą poniżej zera.", _PRZEPISY_KAPITALU)
    sprzed: list[_Rok] = []
    ryczalt: list[_Rok] = []
    for i, rok in enumerate(d.lata):
        (ryczalt if rok.na_ryczalcie else sprzed).append(_rok(r, i, rok, zero))

    zyski_niepodzielone_sprzed = r.suma(
        "zyski_niepodzielone_sprzed",
        "Zyski niepodzielone z lat sprzed ryczałtu",
        *(w.niepodzielony for w in sprzed),
        przepisy=_PRZEPISY_KAPITALU,
    )
    zyski_na_kapitalach_sprzed = r.suma(
        "zyski_na_kapitalach_sprzed",
        "Zyski odniesione na kapitały z lat sprzed ryczałtu",
        *(w.na_kapitaly for w in sprzed),
        przepisy=_PRZEPISY_KAPITALU,
    )
    straty_niepokryte_sprzed = r.suma(
        "straty_niepokryte_sprzed",
        "Straty niepokryte z lat sprzed ryczałtu",
        *(w.niepokryta for w in sprzed),
        przepisy=_PRZEPISY_KAPITALU,
    )

    # Rozdysponowany dochód po ryczałcie zmniejsza tylko zyski niepodzielone z lat ryczałtu, nie niżej niż zero.
    niepodzielone_ryczaltu = r.suma(
        "zyski_niepodzielone_ryczaltu_przed_rozdysponowaniem",
        "Zyski niepodzielone z lat ryczałtu przed rozdysponowaniem",
        *(w.niepodzielony for w in ryczalt),
        przepisy=_PRZEPISY_KAPITALU,
    )
    rozdysponowane = r.dana(
        "rozdysponowane_po_ryczalcie",
        "Rozdysponowane po ryczałcie",
        d.rozdysponowane_po_ryczalcie,
        Jednostka.ZL,
    )
    po_rozdysponowaniu = r.roznica(
        "zyski_niepodzielone_ryczaltu_po_rozdysponowaniu",
        "Zyski niepodzielone po rozdysponowaniu",
        niepodzielone_ryczaltu,
        rozdysponowane,
        przepisy=_PRZEPISY_KAPITALU,
    )
    zyski_niepodzielone_ryczaltu = r.wieksza(
        "zyski_niepodzielone_ryczaltu",
        "Zyski niepodzielone z lat ryczałtu",
        po_rozdysponowaniu,
        zero,
        przepisy=_PRZEPISY_KAPITALU,
    )
    zyski_na_kapitalach_ryczaltu = r.suma(
        "zyski_na_kapitalach_ryczaltu",
        "Zyski odniesione na kapitały z lat ryczałtu",
        *(w.na_kapitaly for w in ryczalt),
        przepisy=_PRZEPISY_KAPITALU,
    )
    straty_niepokryte_ryczaltu = r.suma(
        "straty_niepokryte_ryczaltu",
        "Straty niepokryte z lat ryczałtu",
        *(w.niepokryta for w in ryczalt),
        przepisy=_PRZEPISY_KAPITALU,
    )
    dochod_z_zysku_netto = r.suma(
        "dochod_z_zysku_netto",
        "Dochód z tytułu zysku netto w latach ryczałtu",
        *(w.dochod for w in ryczalt if w.dochod is not None),
        przepisy=_PRZEPISY_KAPITALU,
    )
    return r.wynik(
        zyski_niepodzielone_sprzed,
        zyski_na_kapitalach_sprzed,
        straty_niepokryte_sprzed,
        zyski_niepodzielone_ryczaltu,
        zyski_na_kapitalach_ryczaltu,
        straty_niepokryte_ryczaltu,
        dochod_z_zysku_netto,
    )


WYBOR_ESTONSKI_PIERWSZY_ROK: Wybor[DanePierwszegoRoku] = Wybor(
    klucz="cit.estonski_pierwszy_rok",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=estonski_pierwszy_rok, okno=_OKNO),
        BRAK_FORMA,
    ),
)

WYBOR_ESTONSKI_KAPITAL: Wybor[DaneKapitalu] = Wybor(
    klucz="cit.estonski_kapital",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=estonski_kapital, okno=_OKNO),
        BRAK_FORMA,
    ),
)

WYBORY: tuple[Wybor[DanePierwszegoRoku] | Wybor[DaneKapitalu], ...] = (
    WYBOR_ESTONSKI_PIERWSZY_ROK,
    WYBOR_ESTONSKI_KAPITAL,
)
