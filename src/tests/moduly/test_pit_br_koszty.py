"""Przykłady reguły `pit.br_koszty`: koszty kwalifikowane ulgi B+R. Oczekiwane wartości są z ręcznie policzonych przykładów."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_br import KosztBr, KosztyBr, RodzajKosztuBr
from eliczydlo.moduly.pit.reguly_br import KOSZTY_BR
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from tests.moduly.pit_przepisy_br import PrzepisyBr

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.CZYNNY
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY
)
# Cechy wspólnika spółki cywilnej na liniowym, według udziału z dnia kosztu.
WSPOLNIK_LINIOWY = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY
)


def _koszt(
    id_kosztu: int,
    rodzaj: RodzajKosztuBr,
    kwota: str,
    *,
    czesc_br: int = 1,
    calosc: int = 1,
    zwrocono: str = "0",
    w_zwolnieniu: bool = False,
    odliczony_inaczej: bool = False,
    badania_podstawowe: bool = False,
    umowa_z_uczelnia: bool = False,
    w_statusie_cbr: bool = False,
    udzial: tuple[int, int] = (1, 1),
) -> KosztBr:
    return KosztBr(
        id=id_kosztu,
        rodzaj=rodzaj,
        kwota=Decimal(kwota),
        czesc_br=czesc_br,
        calosc=calosc,
        zwrocono=Decimal(zwrocono),
        w_zwolnieniu=w_zwolnieniu,
        odliczony_inaczej=odliczony_inaczej,
        badania_podstawowe=badania_podstawowe,
        umowa_z_uczelnia=umowa_z_uczelnia,
        w_statusie_cbr=w_statusie_cbr,
        udzial_licznik=udzial[0],
        udzial_mianownik=udzial[1],
    )


def _dane(
    *koszty: KosztBr,
    msp: bool | None = None,
    pomoc: bool = False,
    przychod: str = "0",
    zuzyte: str = "0",
) -> KosztyBr:
    return KosztyBr(
        koszty=koszty,
        msp=msp,
        pomoc_wykluczona=pomoc,
        przychod_dzialalnosci=Decimal(przychod),
        limit_cbr_zuzyty=Decimal(zuzyte),
    )


def _licz(dane: KosztyBr, cechy: Cechy = JDG_SKALA, dzien: date = date(2026, 12, 31)) -> Obliczenie:
    return policz(KOSZTY_BR, dane, cechy=cechy, na_dzien=dzien, przepisy=PrzepisyBr())


def test_k1_praca_na_czas_i_materialy_bez_centrum() -> None:
    # PRACA 10 000 przy czasie 80/160 to 5 000, razy 2; MATERIALY 3 000 razy 1.
    obliczenie = _licz(
        _dane(
            _koszt(1, RodzajKosztuBr.PRACA, "10000", czesc_br=80, calosc=160),
            _koszt(2, RodzajKosztuBr.MATERIALY, "3000"),
        )
    )
    assert obliczenie.kwota("przyslugujace").wartosc == Decimal("13000.00")
    assert obliczenie.kwota("dodatkowe").wartosc == Decimal("0.00")


def test_k2_rok_2025_z_patentem_bez_centrum() -> None:
    obliczenie = _licz(
        _dane(
            _koszt(1, RodzajKosztuBr.PRACA, "10000", czesc_br=80, calosc=160),
            _koszt(2, RodzajKosztuBr.MATERIALY, "3000"),
            _koszt(3, RodzajKosztuBr.PATENT, "1000"),
        ),
        dzien=date(2025, 12, 31),
    )
    assert obliczenie.kwota("przyslugujace").wartosc == Decimal("14000.00")


def _dane_centrum_msp(przychod: str, zuzyte: str = "0") -> KosztyBr:
    return _dane(
        _koszt(1, RodzajKosztuBr.MATERIALY, "1000", w_statusie_cbr=True),
        _koszt(2, RodzajKosztuBr.PATENT, "1000", w_statusie_cbr=True),
        _koszt(3, RodzajKosztuBr.USLUGI_CBR, "500", w_statusie_cbr=True),
        msp=True,
        przychod=przychod,
        zuzyte=zuzyte,
    )


def test_k3_centrum_msp_limit_10_procent_i_dodatkowe_2800() -> None:
    # Limit 4 000 × 10 % to 400, przyjęte 400 razy 2 to 800. Zwykłe 1 000 i patent 1 000 w centrum po 2 000.
    obliczenie = _licz(_dane_centrum_msp("4000"))
    assert obliczenie.kwota("przyslugujace").wartosc == Decimal("4800.00")
    assert obliczenie.kwota("cbr_przyjete").wartosc == Decimal("400.00")
    assert obliczenie.kwota("dodatkowe").wartosc == Decimal("2800.00")


@pytest.mark.parametrize(
    ("przychod", "zuzyte", "przyjete", "przyslugujace"),
    [
        pytest.param("5000", "0", "500.00", "5000.00", id="K3a-limit-rowny-kosztom"),
        pytest.param("5010", "0", "500.00", "5000.00", id="K3b-limit-wiekszy-niz-koszt"),
        pytest.param("4990", "0", "499.00", "4998.00", id="K3c-limit-ponizej-kosztu"),
        pytest.param("5000", "450", "50.00", "4100.00", id="K3d-wczesniejsze-zuzycie-limitu"),
    ],
)
def test_k3_limit_centrum_z_przychodu_i_zuzycia(
    przychod: str, zuzyte: str, przyjete: str, przyslugujace: str
) -> None:
    obliczenie = _licz(_dane_centrum_msp(przychod, zuzyte))
    assert obliczenie.kwota("cbr_przyjete").wartosc == Decimal(przyjete)
    assert obliczenie.kwota("przyslugujace").wartosc == Decimal(przyslugujace)


def test_k4_centrum_nie_msp_patent_razy_1() -> None:
    obliczenie = _licz(
        _dane(_koszt(1, RodzajKosztuBr.PATENT, "1000", w_statusie_cbr=True), msp=False),
    )
    assert obliczenie.kwota("przyslugujace").wartosc == Decimal("1000.00")


def test_k5_brak_odpowiedzi_o_msp_blokuje_patent_centrum() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(_koszt(1, RodzajKosztuBr.PATENT, "1000", w_statusie_cbr=True), msp=None))
    assert blad.value.kod == "pit.br_brak_msp"
    assert blad.value.pole == "msp"


def test_k6_budynek_cbr_bez_statusu_centrum_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(_koszt(1, RodzajKosztuBr.BUDYNKI_CBR, "1000")))
    assert blad.value.kod == "pit.br_koszt_tylko_cbr"
    assert blad.value.pole == "koszty.0.rodzaj"


def test_k7_pomoc_wykluczona_bez_dodatkowego_odliczenia() -> None:
    # Pomoc zabiera tylko 100 % dodatkowe, więc materiały w centrum liczą się razy 1.
    obliczenie = _licz(
        _dane(_koszt(1, RodzajKosztuBr.MATERIALY, "1000", w_statusie_cbr=True), msp=True, pomoc=True)
    )
    assert obliczenie.kwota("przyslugujace").wartosc == Decimal("1000.00")
    assert obliczenie.kwota("dodatkowe").wartosc == Decimal("0.00")
    assert obliczenie.ustalenie("pomoc_wykluczona").wartosc is True


def test_k7a_pomoc_wykluczona_bez_msp_i_bez_limitu_centrum() -> None:
    # PRACA 1 000 razy 2, materiały i patent w centrum razy 1, usługi centrum nie wchodzą.
    obliczenie = _licz(
        _dane(
            _koszt(1, RodzajKosztuBr.MATERIALY, "1000", w_statusie_cbr=True),
            _koszt(2, RodzajKosztuBr.PRACA, "1000"),
            _koszt(3, RodzajKosztuBr.PATENT, "1000", w_statusie_cbr=True),
            _koszt(4, RodzajKosztuBr.USLUGI_CBR, "500", w_statusie_cbr=True),
            msp=None,
            pomoc=True,
            przychod="5000",
        )
    )
    assert obliczenie.kwota("przyslugujace").wartosc == Decimal("4000.00")
    assert obliczenie.kwota("cbr_przyjete").wartosc == Decimal("0.00")


def test_k7b_centrum_bez_wykluczenia_materialy_razy_2_i_dodatkowe_1000() -> None:
    obliczenie = _licz(_dane(_koszt(1, RodzajKosztuBr.MATERIALY, "1000", w_statusie_cbr=True), msp=True))
    assert obliczenie.kwota("przyslugujace").wartosc == Decimal("2000.00")
    assert obliczenie.kwota("dodatkowe").wartosc == Decimal("1000.00")


def test_k8_wylaczenia_materialow_i_zwrot() -> None:
    # Kolejno: badania podstawowe bez umowy, z umową, z zwrotem 400, w zwolnieniu, odliczony inaczej.
    obliczenie = _licz(
        _dane(
            _koszt(1, RodzajKosztuBr.MATERIALY, "1000", badania_podstawowe=True),
            _koszt(2, RodzajKosztuBr.MATERIALY, "1000", badania_podstawowe=True, umowa_z_uczelnia=True),
            _koszt(3, RodzajKosztuBr.MATERIALY, "1000", zwrocono="400"),
            _koszt(4, RodzajKosztuBr.MATERIALY, "1000", w_zwolnieniu=True),
            _koszt(5, RodzajKosztuBr.MATERIALY, "1000", odliczony_inaczej=True),
        )
    )
    assert obliczenie.kwota("przyslugujace").wartosc == Decimal("1600.00")
    assert obliczenie.kwota("koszt.1.uznany").wartosc == Decimal("0")
    assert obliczenie.kwota("koszt.3.uznany").wartosc == Decimal("600")


@pytest.mark.parametrize(
    ("kwota", "udzial", "oczekiwane"),
    [
        pytest.param("100", (1, 3), "33.33", id="K9-wspolnik-1-3"),
        pytest.param("0.01", (1, 2), "0.01", id="K9a-pol-grosza-w-gore"),
        pytest.param("0.01", (2, 5), "0.00", id="K9b-ponizej-polowy-grosza"),
    ],
)
def test_k9_wspolnik_zaokragla_udzial_do_groszy(kwota: str, udzial: tuple[int, int], oczekiwane: str) -> None:
    obliczenie = _licz(_dane(_koszt(1, RodzajKosztuBr.MATERIALY, kwota, udzial=udzial)), cechy=WSPOLNIK_LINIOWY)
    assert obliczenie.kwota("przyslugujace").wartosc == Decimal(oczekiwane)


def test_k9c_wspolnik_dwa_udzialy_sumuja_sie() -> None:
    obliczenie = _licz(
        _dane(
            _koszt(1, RodzajKosztuBr.MATERIALY, "100", udzial=(1, 2)),
            _koszt(2, RodzajKosztuBr.MATERIALY, "100", udzial=(1, 4)),
        ),
        cechy=WSPOLNIK_LINIOWY,
    )
    assert obliczenie.kwota("przyslugujace").wartosc == Decimal("75.00")


@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(JDG_RYCZALT, "pit.br_koszty_ryczalt", id="K10-ryczalt"),
        pytest.param(SPOLKA_CYWILNA, "pit.br_koszty_u_wspolnika", id="K10-spolka-cywilna"),
        pytest.param(SPOLKA_ZOO, "pit.br_koszty_spolka", id="K10-spolka-zoo"),
    ],
)
def test_k10_formy_bez_ulgi_dostaja_odmowe_z_kodem(cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(_koszt(1, RodzajKosztuBr.MATERIALY, "100")), cechy=cechy)
    assert blad.value.kod == kod


def test_k11_koszt_w_zwolnieniu_w_2027_zerowany() -> None:
    # PRACA i MATERIALY 3 000 zostają, a MATERIALY 1 000 w dochodzie zwolnionym wypada: tyle samo co w 2026.
    obliczenie = _licz(
        _dane(
            _koszt(1, RodzajKosztuBr.PRACA, "10000", czesc_br=80, calosc=160),
            _koszt(2, RodzajKosztuBr.MATERIALY, "3000"),
            _koszt(3, RodzajKosztuBr.MATERIALY, "1000", w_zwolnieniu=True),
        ),
        dzien=date(2027, 12, 31),
    )
    assert obliczenie.kwota("przyslugujace").wartosc == Decimal("13000.00")


def test_k12_kazdy_pozostaly_rodzaj_po_100() -> None:
    # ZLECENIE razy 2 to 200; SPRZET, EKSPERTYZY, APARATURA, USLUGA_APARATURY, PRACE_ROZWOJOWE, AMORTYZACJA po 100.
    obliczenie = _licz(
        _dane(
            _koszt(1, RodzajKosztuBr.ZLECENIE, "100"),
            _koszt(2, RodzajKosztuBr.SPRZET, "100"),
            _koszt(3, RodzajKosztuBr.EKSPERTYZY, "100"),
            _koszt(4, RodzajKosztuBr.APARATURA, "100"),
            _koszt(5, RodzajKosztuBr.USLUGA_APARATURY, "100"),
            _koszt(6, RodzajKosztuBr.PRACE_ROZWOJOWE, "100"),
            _koszt(7, RodzajKosztuBr.AMORTYZACJA, "100"),
        )
    )
    assert obliczenie.kwota("przyslugujace").wartosc == Decimal("800.00")


def test_k13_brak_kosztow_daje_zero() -> None:
    obliczenie = _licz(_dane())
    assert obliczenie.kwota("przyslugujace").wartosc == Decimal("0.00")
    assert obliczenie.kwota("cbr_przyjete").wartosc == Decimal("0.00")
    assert obliczenie.kwota("dodatkowe").wartosc == Decimal("0.00")
