"""Fundusze od wypłaty: przykłady F-01 do F-25 z planu N06-place-1-5, wartości przepisane z opisu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.place.dane import Plec
from eliczydlo.moduly.place.dane_fundusze import DaneFunduszy
from eliczydlo.moduly.place.dane_umowa import ZwolnienieFp
from eliczydlo.moduly.place.reguly_fundusze import WYBOR_FUNDUSZY
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa, Tabela, Wartosc, WierszTabeli
from eliczydlo.silnik.slad import Obliczenie

_PODSTAWA = Podstawa("DU/2025/620", "art. 461")

# Wartości z przepisy/dane: rdzen (płaca minimalna 2026, stawki 2026, wiek od 1.06.2025) i place (okresy zwolnień).
_WARTOSCI: dict[str, tuple[tuple[date, date | None, str, Jednostka], ...]] = {
    "rdzen.minimalne_wynagrodzenie": ((date(2026, 1, 1), date(2026, 12, 31), "4806", Jednostka.ZL),),
    "rdzen.fp_stawka": ((date(2026, 1, 1), date(2026, 12, 31), "0.010", Jednostka.ULAMEK),),
    "rdzen.fs_stawka": ((date(2026, 1, 1), date(2026, 12, 31), "0.0145", Jednostka.ULAMEK),),
    "rdzen.fgsp_stawka": ((date(2026, 1, 1), date(2026, 12, 31), "0.001", Jednostka.ULAMEK),),
    "rdzen.fp_wiek_kobiety": ((date(2025, 6, 1), None, "55", Jednostka.LATA),),
    "rdzen.fp_wiek_mezczyzny": ((date(2025, 6, 1), None, "60", Jednostka.LATA),),
}

_ZWOLNIENIA = (("powrot_z_urlopu", "36"), ("bezrobotny_50", "12"), ("bezrobotny_do_30", "12"))


class PrzepisyFunduszy:
    """Protokół `Przepisy` tylko dla funduszy. Brak wartości na dzień to odmowa, jak w prawdziwym odczycie."""

    stan_prawny = date(2027, 1, 2)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        for od, do, wartosc, jednostka in _WARTOSCI[klucz]:
            okno = Okno(od, do)
            if okno.zawiera(dzien):
                return Wartosc(klucz, "Wartość testowa", Decimal(wartosc), jednostka, okno, (_PODSTAWA,))
        raise Odmowa(
            "przepisy.brak_wartosci",
            f"Brak wartości {klucz} na {dzien:%d.%m.%Y}.",
            "Uzupełnij przepis o ten dzień.",
        )

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez reguły funduszy w tym teście.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        if klucz != "place.zwolnienie_fp_okres":
            raise KeyError(f"nieznana tabela {klucz}")
        okno = Okno(date(2025, 6, 1), None)
        wiersze = tuple(
            WierszTabeli(
                kod, kod, None, None, False,
                (Wartosc("miesiace", "Miesiące", Decimal(miesiace), Jednostka.MIESIACE, okno, (_PODSTAWA,)),),
            )
            for kod, miesiace in _ZWOLNIENIA
        )
        return Tabela(klucz, "Okres zwolnienia z Funduszu Pracy według kodu", None, wiersze, okno, (_PODSTAWA,))

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> object:
        raise NotImplementedError("Terminy nie są używane przez reguły funduszy w tym teście.")

    def obowiazuje(self, klucz: str, dzien: date) -> object:
        raise NotImplementedError("Stosowanie nie jest używane przez reguły funduszy w tym teście.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> object:
        raise NotImplementedError("Brzmienie nie jest używane przez reguły funduszy w tym teście.")


PRZEPISY = PrzepisyFunduszy()
CECHY_JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
CECHY_SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)


def _dane(
    podstawa: str = "5000",
    *,
    urodzona: date = date(1990, 1, 1),
    plec: Plec = Plec.KOBIETA,
    obowiazkowe_er: bool = True,
    zatrudnia: bool = True,
    stawka_miesieczna: bool = True,
    dni_tytulu: int | None = None,
    dni_miesiaca: int = 30,
    podstawa_wczesniej: str = "0",
    do_progu_wczesniej: str = "0",
    podstawa_inni: str | None = None,
    zwolnienie: ZwolnienieFp | None = None,
    zwolnienie_data: date | None = None,
    fp_fs_wczesniej: str = "0",
    fgsp_wczesniej: str = "0",
) -> DaneFunduszy:
    return DaneFunduszy(
        podstawa=Decimal(podstawa),
        obowiazkowe_er=obowiazkowe_er,
        zatrudnia_pracownika=zatrudnia,
        stawka_miesieczna=stawka_miesieczna,
        dni_tytulu=dni_tytulu,
        dni_miesiaca=dni_miesiaca,
        podstawa_wczesniej=Decimal(podstawa_wczesniej),
        do_progu_wczesniej=Decimal(do_progu_wczesniej),
        podstawa_inni_platnicy=None if podstawa_inni is None else Decimal(podstawa_inni),
        data_urodzenia=urodzona,
        plec=plec,
        zwolnienie=zwolnienie,
        zwolnienie_data=zwolnienie_data,
        fp_fs_wczesniej=Decimal(fp_fs_wczesniej),
        fgsp_wczesniej=Decimal(fgsp_wczesniej),
    )


def _policz(dzien: date, dane: DaneFunduszy, cechy: Cechy = CECHY_JDG) -> Obliczenie:
    return policz(WYBOR_FUNDUSZY, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _sprawdz(ob: Obliczenie, fp_fs: str, fgsp: str, do_progu: str) -> None:
    assert ob.kwota("fp_fs").wartosc == Decimal(fp_fs), "fp_fs"
    assert ob.kwota("fgsp").wartosc == Decimal(fgsp), "fgsp"
    assert ob.kwota("podstawa_do_progu").wartosc == Decimal(do_progu), "podstawa_do_progu"


def test_f01_podstawa_rowna_progowi_4806() -> None:
    ob = _policz(date(2026, 4, 30), _dane("4806"))
    _sprawdz(ob, fp_fs="117.75", fgsp="4.81", do_progu="4806")


def test_f02_podstawa_ponizej_progu_bez_fp_i_fs() -> None:
    ob = _policz(date(2026, 4, 30), _dane("4805"))
    _sprawdz(ob, fp_fs="0", fgsp="4.81", do_progu="4805")


def test_f03_podstawa_powyzej_progu_zaokragla_fp_i_fs() -> None:
    ob = _policz(date(2026, 4, 30), _dane("4807"))
    _sprawdz(ob, fp_fs="117.77", fgsp="4.81", do_progu="4807")


def test_f04_inni_platnicy_dopelniaja_prog() -> None:
    ob = _policz(date(2026, 4, 30), _dane("2000", podstawa_inni="2806"))
    _sprawdz(ob, fp_fs="49.00", fgsp="2.00", do_progu="2000")


def test_f05_prog_przeliczony_na_dni_tytulu() -> None:
    ob = _policz(date(2026, 4, 30), _dane("2403", dni_tytulu=15))
    _sprawdz(ob, fp_fs="58.87", fgsp="2.40", do_progu="4806")


def test_f06_wczesniejsza_wyplata_miesiaca_odejmowana() -> None:
    ob = _policz(
        date(2026, 4, 30),
        _dane("2000", podstawa_wczesniej="3000", do_progu_wczesniej="3000", fgsp_wczesniej="3.00"),
    )
    _sprawdz(ob, fp_fs="122.50", fgsp="2.00", do_progu="2000")


def test_f07_wiek_55_lat_w_pierwszym_dniu_miesiaca_zwalnia() -> None:
    ob = _policz(date(2026, 4, 30), _dane("5000", urodzona=date(1971, 4, 1)))
    _sprawdz(ob, fp_fs="0", fgsp="0", do_progu="5000")


def test_f08_wiek_55_lat_dzien_pozniej_nie_zwalnia() -> None:
    ob = _policz(date(2026, 4, 30), _dane("5000", urodzona=date(1971, 4, 2)))
    _sprawdz(ob, fp_fs="122.50", fgsp="5.00", do_progu="5000")


def test_f09_wiek_55_lat_dzien_wczesniej_zwalnia() -> None:
    ob = _policz(date(2026, 4, 30), _dane("5000", urodzona=date(1971, 3, 31)))
    _sprawdz(ob, fp_fs="0", fgsp="0", do_progu="5000")


def test_f10_mezczyzna_60_lat_w_pierwszym_dniu_miesiaca_zwalnia() -> None:
    ob = _policz(date(2026, 4, 30), _dane("5000", urodzona=date(1966, 4, 1), plec=Plec.MEZCZYZNA))
    _sprawdz(ob, fp_fs="0", fgsp="0", do_progu="5000")


def test_f11_zwolnienie_po_urlopie_trwa_36_miesiecy() -> None:
    ob = _policz(
        date(2026, 2, 28),
        _dane(
            "5000", dni_miesiaca=28, zwolnienie=ZwolnienieFp.POWROT_Z_URLOPU, zwolnienie_data=date(2023, 2, 10),
        ),
    )
    _sprawdz(ob, fp_fs="0", fgsp="0", do_progu="5000")


def test_f12_zwolnienie_po_urlopie_skonczylo_sie_przed_miesiacem() -> None:
    ob = _policz(
        date(2026, 3, 31),
        _dane(
            "5000", dni_miesiaca=31, zwolnienie=ZwolnienieFp.POWROT_Z_URLOPU, zwolnienie_data=date(2023, 2, 10),
        ),
    )
    _sprawdz(ob, fp_fs="122.50", fgsp="5.00", do_progu="5000")


def test_f13_bezrobotny_50_trwa_12_miesiecy() -> None:
    ob = _policz(
        date(2026, 2, 28),
        _dane(
            "5000", dni_miesiaca=28, zwolnienie=ZwolnienieFp.BEZROBOTNY_50, zwolnienie_data=date(2025, 2, 15),
        ),
    )
    _sprawdz(ob, fp_fs="0", fgsp="0", do_progu="5000")


def test_f14_zwolnienie_zaczyna_sie_nastepnego_miesiaca() -> None:
    ob = _policz(
        date(2026, 4, 30),
        _dane(
            "5000", zwolnienie=ZwolnienieFp.BEZROBOTNY_DO_30, zwolnienie_data=date(2026, 4, 10),
        ),
    )
    _sprawdz(ob, fp_fs="122.50", fgsp="5.00", do_progu="5000")


def test_f15_pierwszy_miesiac_zwolnienia_zeruje_fundusze() -> None:
    ob = _policz(
        date(2026, 5, 31),
        _dane(
            "5000", dni_miesiaca=31, zwolnienie=ZwolnienieFp.BEZROBOTNY_DO_30, zwolnienie_data=date(2026, 4, 10),
        ),
    )
    _sprawdz(ob, fp_fs="0", fgsp="0", do_progu="5000")


def test_f16_bez_obowiazkowych_er_zera_i_zerowy_prog() -> None:
    ob = _policz(date(2026, 4, 30), _dane("5000", obowiazkowe_er=False))
    _sprawdz(ob, fp_fs="0", fgsp="0", do_progu="0")


def test_f17_prog_z_umowy_zwolnionej_plus_podstawa() -> None:
    ob = _policz(date(2026, 4, 30), _dane("2000", do_progu_wczesniej="3000"))
    _sprawdz(ob, fp_fs="49.00", fgsp="2.00", do_progu="2000")


def test_f18_brak_stawki_na_2027_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(date(2027, 1, 31), _dane("5000"))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_f19_zwolnienie_bez_daty_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(
            date(2026, 4, 30), _dane("5000", zwolnienie=ZwolnienieFp.BEZROBOTNY_50, zwolnienie_data=None),
        )
    assert blad.value.kod == "place.zwolnienie_fp_bez_daty"


def test_f20_podstawa_4900_w_grudniu() -> None:
    ob = _policz(date(2026, 12, 31), _dane("4900", dni_miesiaca=31))
    _sprawdz(ob, fp_fs="120.05", fgsp="4.90", do_progu="4900")


def test_f21_jdg_bez_pracownika_bez_fp_i_fs() -> None:
    ob = _policz(date(2026, 4, 30), _dane("5000", zatrudnia=False))
    _sprawdz(ob, fp_fs="0", fgsp="5.00", do_progu="5000")


def test_f22_jdg_z_pracownikiem_liczy_fp_i_fs() -> None:
    ob = _policz(date(2026, 4, 30), _dane("5000", zatrudnia=True))
    _sprawdz(ob, fp_fs="122.50", fgsp="5.00", do_progu="5000")


def test_f23_spolka_zoo_placi_fp_i_fs_bez_pracownika() -> None:
    ob = _policz(date(2026, 4, 30), _dane("5000", zatrudnia=False), cechy=CECHY_SPOLKA_ZOO)
    _sprawdz(ob, fp_fs="122.50", fgsp="5.00", do_progu="5000")


def test_f24_podstawa_przeliczona_ponizej_progu_z_innym_platnikiem() -> None:
    ob = _policz(date(2026, 4, 30), _dane("1200", dni_tytulu=15, podstawa_inni="2000"))
    _sprawdz(ob, fp_fs="0", fgsp="1.20", do_progu="2400")


def test_f25_bez_stawki_miesiecznej_bez_przeliczenia() -> None:
    ob = _policz(date(2026, 4, 30), _dane("2403", dni_tytulu=15, stawka_miesieczna=False))
    _sprawdz(ob, fp_fs="0", fgsp="2.40", do_progu="2403")
