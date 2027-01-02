"""Adaptery ryczałtu po obu stronach: wiersze tabeli z opisu N02-1-19, przykłady S2 i S3 oraz pliki firm F03 i F06.

Wartości z przykładów S2 i S3 (`N02-ryczalt-ulgi-1z4.przyklady.md`) są przepisane ręcznie. Stary program odmawia
wpisu, który przekracza 100 000 zł narastająco, a nowy dzieli go na część po 8,5 % i nadwyżkę po 12,5 %.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

import porownanie
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from porownanie import zdarzenia
from porownanie.adaptery import ryczalt_nowy, ryczalt_stary
from porownanie.model import Chwila, Obserwacja, Pytanie, Rodzaj, Srodowisko, Zdarzenie

SRODOWISKO = Srodowisko(katalog=Path("."), baza=Path("."), config=Path("."), dzien=date(2026, 6, 15))
CECHY = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
FIRMY = Path(porownanie.__file__).resolve().parent / "firmy"
KOD_PROG = "ryczalt.pkt_4_przekracza_prog"
POLA_NOWE = ("przychod_podstawowy", "przychod_nadwyzka", "stawka", "stawka_nadwyzki")


def _pytanie(
    na_dzien: date,
    pola: tuple[str, ...],
    dane: dict[str, str],
    co: str = ryczalt_stary.PYTANIE_STAWKI,
) -> Pytanie:
    return Pytanie(
        nr=1,
        modul="ryczalt",
        na_dzien=na_dzien,
        chwila=Chwila.NA_KONCU,
        co=co,
        dane=tuple(dane.items()),
        pola=pola,
        zalezy_od=(),
    )


def _stawka_p4(na_dzien: date, kwota: str, przed: str, pola: tuple[str, ...] = ("stawka",)) -> Pytanie:
    dane = {"punkt": "4", "kwota": kwota, "podmiot_powiazany": "false", "przychod_pkt_4_przed": przed}
    return _pytanie(na_dzien, pola, dane)


def _stary(q: Pytanie) -> tuple[Obserwacja, ...]:
    return ryczalt_stary.odpowiedz(SRODOWISKO, q)


def _nowy(q: Pytanie) -> tuple[Obserwacja, ...]:
    return ryczalt_nowy.policz_stawke(q, cechy=CECHY, przepisy=zbior.wczytaj())


def _obserwacja(obserwacje: tuple[Obserwacja, ...], pole: str) -> Obserwacja:
    return next(o for o in obserwacje if o.pole == pole)


def _dec(obserwacje: tuple[Obserwacja, ...], pole: str) -> Decimal:
    o = _obserwacja(obserwacje, pole)
    assert o.rodzaj in (Rodzaj.KWOTA, Rodzaj.LICZBA), o
    return Decimal(o.wartosc)


def test_s2_stary_odmawia_wpisu_ponad_limit() -> None:
    # S2: 95 000 wcześniej, 10 000 w czerwcu 2027. Stary program odmawia, bo próg 100 000 zł jest przekroczony.
    wynik = _stary(_stawka_p4(date(2027, 6, 15), "10000.00", "95000.00"))
    assert wynik == (Obserwacja("*", Rodzaj.ODMOWA, KOD_PROG),)


def test_s2_nowy_dzieli_wpis_na_czesc_i_nadwyzke() -> None:
    wynik = _nowy(_stawka_p4(date(2027, 6, 15), "10000.00", "95000.00", POLA_NOWE))
    assert _dec(wynik, "przychod_podstawowy") == Decimal("5000")
    assert _dec(wynik, "przychod_nadwyzka") == Decimal("5000")
    assert _dec(wynik, "stawka") == Decimal("0.085")
    assert _dec(wynik, "stawka_nadwyzki") == Decimal("0.125")


def test_s2_granica_limitu_obie_strony_daja_8_5_procent() -> None:
    # 95 000 + 5 000 = 100 000 to nie przekroczenie, więc stary program liczy 8,5 % bez odmowy.
    stary = _stary(_stawka_p4(date(2027, 6, 15), "5000.00", "95000.00"))
    nowy = _nowy(_stawka_p4(date(2027, 6, 15), "5000.00", "95000.00", ("stawka", "stawka_nadwyzki")))
    assert _dec(stary, "stawka") == Decimal("0.085")
    assert _dec(nowy, "stawka") == Decimal("0.085")
    assert _obserwacja(nowy, "stawka_nadwyzki").rodzaj is Rodzaj.BRAK_POLA


@pytest.mark.parametrize(
    ("kwota", "razem"),
    [("9999.00", "99999"), ("10000.00", "100000")],
)
def test_s3_do_limitu_oba_silniki_daja_8_5_procent(kwota: str, razem: str) -> None:
    # S3: 90 000 wcześniej, przychód 9 999 albo 10 000. Razem nie przekracza 100 000, więc nadwyżka wynosi 0.
    assert Decimal("90000.00") + Decimal(kwota) == Decimal(razem)
    stary = _stary(_stawka_p4(date(2026, 6, 15), kwota, "90000.00"))
    nowy = _nowy(_stawka_p4(date(2026, 6, 15), kwota, "90000.00", ("stawka", "przychod_nadwyzka")))
    assert _dec(stary, "stawka") == Decimal("0.085")
    assert _dec(nowy, "stawka") == Decimal("0.085")
    assert _dec(nowy, "przychod_nadwyzka") == Decimal("0")


def test_s3_ponad_limit_stary_odmawia_nowy_dzieli() -> None:
    # S3: 90 000 + 10 001 = 100 001. Różnica z opisu: stary odmawia, nowy daje 10 000 po 8,5 % i 1 po 12,5 %.
    kwota = "10001.00"
    assert _stary(_stawka_p4(date(2026, 6, 15), kwota, "90000.00")) == (Obserwacja("*", Rodzaj.ODMOWA, KOD_PROG),)
    nowy = _nowy(_stawka_p4(date(2026, 6, 15), kwota, "90000.00", POLA_NOWE))
    assert _dec(nowy, "przychod_podstawowy") == Decimal("10000")
    assert _dec(nowy, "przychod_nadwyzka") == Decimal("1")
    assert _dec(nowy, "stawka") == Decimal("0.085")
    assert _dec(nowy, "stawka_nadwyzki") == Decimal("0.125")


def test_pozostale_reguly_to_brak_funkcji_po_stronie_starej() -> None:
    q = _pytanie(date(2026, 6, 15), ("stawka",), {}, co="ryczalt.stawka_zastepcza")
    assert ryczalt_stary.odpowiedz(SRODOWISKO, q) == (Obserwacja("stawka", Rodzaj.BRAK_FUNKCJI, ""),)


def test_pozostale_reguly_to_brak_funkcji_po_stronie_nowej() -> None:
    q = _pytanie(date(2026, 6, 15), ("stawka",), {}, co="ryczalt.stawka_zastepcza")
    assert ryczalt_nowy.odpowiedz(SRODOWISKO, q) == (Obserwacja("stawka", Rodzaj.BRAK_FUNKCJI, ""),)


def test_przychody_podatnika_to_brak_funkcji_w_starym_programie() -> None:
    q = _pytanie(
        date(2026, 12, 31),
        ("przychod", "podatek"),
        {"okres": "2026-06"},
        co="ryczalt.przychody_podatnika",
    )
    assert ryczalt_stary.odpowiedz(SRODOWISKO, q) == (
        Obserwacja("przychod", Rodzaj.BRAK_FUNKCJI, ""),
        Obserwacja("podatek", Rodzaj.BRAK_FUNKCJI, ""),
    )


def test_stawka_najmu_i_limit_malzonkow_sa_bledem_w_starym_programie() -> None:
    q = _pytanie(
        date(2026, 6, 15),
        ("stawka",),
        {"punkt": "4", "kwota": "1000.00", "podmiot_powiazany": "false", "zrodlo": "najem_prywatny"},
    )
    with pytest.raises(ValueError, match="tylko dla działalności"):
        _stary(q)
    q = _pytanie(
        date(2026, 6, 15),
        ("stawka",),
        {"punkt": "4", "kwota": "1000.00", "podmiot_powiazany": "false", "limit_malzonkow": "true"},
    )
    with pytest.raises(ValueError, match="limitu małżonków"):
        _stary(q)


def test_nieznane_pole_stawki_jest_bledem_w_obu_silnikach() -> None:
    q = _stawka_p4(date(2026, 6, 15), "1000.00", "0", ("stawka_zla",))
    with pytest.raises(ValueError, match="nie ma pola"):
        _stary(q)
    with pytest.raises(ValueError, match="nie ma pola"):
        _nowy(q)


def test_zapis_bez_wymaganego_pola_to_blad_przed_baza() -> None:
    z = Zdarzenie(
        nr=1,
        modul="ryczalt",
        dzien=date(2026, 2, 10),
        operacja=ryczalt_stary.OPERACJA_DODAJ,
        dane=(("punkt", "5"), ("kwota", "1000.00")),
    )
    with pytest.raises(ValueError, match="brak pól"):
        ryczalt_stary.wykonaj(SRODOWISKO, z)
    with pytest.raises(ValueError, match="brak pól"):
        ryczalt_nowy.wykonaj(SRODOWISKO, z)


def test_korekta_bez_wymaganego_pola_to_blad_przed_baza() -> None:
    z = Zdarzenie(
        nr=1,
        modul="ryczalt",
        dzien=date(2026, 4, 12),
        operacja=ryczalt_stary.OPERACJA_ZMNIEJSZ,
        dane=(("kwota", "100.00"),),
    )
    with pytest.raises(ValueError, match="brak pól"):
        ryczalt_stary.wykonaj(SRODOWISKO, z)
    with pytest.raises(ValueError, match="brak pól"):
        ryczalt_nowy.wykonaj(SRODOWISKO, z)


def test_nieznana_operacja_i_pole_ewidencji_sa_bledem() -> None:
    z = Zdarzenie(nr=1, modul="ryczalt", dzien=date(2026, 2, 10), operacja="ryczalt.roznica_dodaj", dane=())
    with pytest.raises(ValueError, match="nie zna operacji"):
        ryczalt_stary.wykonaj(SRODOWISKO, z)
    with pytest.raises(ValueError, match="nie zna operacji"):
        ryczalt_nowy.wykonaj(SRODOWISKO, z)
    q = _pytanie(date(2026, 12, 31), ("suma_najmu",), {"rok": "2026"}, co=ryczalt_stary.PYTANIE_EWIDENCJI)
    with pytest.raises(ValueError, match="ma pole suma"):
        ryczalt_stary.odpowiedz(SRODOWISKO, q)
    with pytest.raises(ValueError, match="ma pole suma"):
        ryczalt_nowy.odpowiedz(SRODOWISKO, q)


def test_zduplikowany_klucz_i_logiczna_spoza_true_false_sa_bledem() -> None:
    with pytest.raises(ValueError, match="dwa razy"):
        ryczalt_stary._slownik((("a", "1"), ("a", "2")), wymagane=frozenset(), opcjonalne=frozenset({"a"}))
    with pytest.raises(ValueError, match="spoza true i false"):
        ryczalt_nowy._bool("True")


def test_firma_f03_ma_zdarzenia_i_pytania_ryczalt() -> None:
    dane = zdarzenia.wczytaj(FIRMY, "F03")
    assert dane.stary_program is True
    ryczaltowe = [z for z in dane.zdarzenia if z.modul == "ryczalt"]
    assert len(ryczaltowe) == 7
    assert sum(z.operacja == "ryczalt.przychod_zmniejsz" for z in ryczaltowe) == 1
    # Zaległy wpis punktu 4 ma datę uzyskania wcześniejszą niż wpis tego punktu z marca.
    zalegly = next(z for z in ryczaltowe if dict(z.dane)["numer_dowodu"] == "FV/4/2026")
    assert dict(zalegly.dane)["data_uzyskania"] == "2026-02-25"
    pytania = [q for q in dane.pytania if q.modul == "ryczalt"]
    assert {q.co for q in pytania} == {"ryczalt.ewidencja", "ryczalt.przychody_podatnika"}


def test_firma_f06_jest_bez_starego_programu_i_ma_dwoch_wspolnikow() -> None:
    dane = zdarzenia.wczytaj(FIRMY, "F06")
    assert dane.stary_program is False
    pytania = [q for q in dane.pytania if q.modul == "ryczalt" and q.co == "ryczalt.przychody_podatnika"]
    assert {dict(q.dane)["wspolnik_id"] for q in pytania} == {"w1", "w2"}
