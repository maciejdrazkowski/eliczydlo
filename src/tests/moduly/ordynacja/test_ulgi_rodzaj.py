"""Przykłady 2-01 do 2-16 N11-1-2 (rodzaj stawki odsetek): każdy wiersz ma test z wynikiem z przykładu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ordynacja.dane_ulgi import DaneRodzajuStawki, Ujawnienie
from eliczydlo.moduly.ordynacja.reguly_ulgi import RODZAJ_STAWKI
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from tests.moduly.ordynacja.przepisy_ulgi import PrzepisyUlgi

CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
PRZEPISY = PrzepisyUlgi()
DZIEN_PO_TERMINIE = date(2026, 1, 27)


def _dane(
    *,
    podatek_vat: bool = True,
    ujawnienie: Ujawnienie = Ujawnienie.BEZ_KOREKTY,
    termin_deklaracji: date | None = date(2026, 1, 26),
    korekta: date | None = None,
    zaplata: date = date(2026, 1, 27),
    zanizenie: str | None = None,
    nalezna: str | None = None,
    dzien_po_terminie: date = DZIEN_PO_TERMINIE,
    sankcja_vat: bool = False,
    podatek_akcyzowy: bool = False,
    podzielona_platnosc: bool | None = False,
) -> DaneRodzajuStawki:
    return DaneRodzajuStawki(
        podatek_vat=podatek_vat,
        ujawnienie=ujawnienie,
        termin_deklaracji=termin_deklaracji,
        korekta=korekta,
        zaplata=zaplata,
        zanizenie=None if zanizenie is None else Decimal(zanizenie),
        nalezna=None if nalezna is None else Decimal(nalezna),
        dzien_po_terminie=dzien_po_terminie,
        sankcja_vat=sankcja_vat,
        podatek_akcyzowy=podatek_akcyzowy,
        podzielona_platnosc=podzielona_platnosc,
    )


def _rodzaj(d: DaneRodzajuStawki) -> str:
    o = policz(RODZAJ_STAWKI, d, cechy=CECHY, na_dzien=d.zaplata, przepisy=PRZEPISY)
    wartosc = o.ustalenie("rodzaj").wartosc
    assert isinstance(wartosc, str)
    return wartosc


# Wiersze 2-01 do 2-05: korekta własna w terminie i po nim, PIT po zawiadomieniu, bez korekty.
@pytest.mark.parametrize(
    ("nr", "dane", "wynik"),
    [
        ("2-01", _dane(ujawnienie=Ujawnienie.KOREKTA_WLASNA, korekta=date(2026, 7, 27), zaplata=date(2026, 8, 3),
                       termin_deklaracji=date(2026, 1, 26)), "OBNIZONA"),
        ("2-02", _dane(ujawnienie=Ujawnienie.KOREKTA_WLASNA, korekta=date(2026, 7, 28), zaplata=date(2026, 7, 28),
                       termin_deklaracji=date(2026, 1, 26)), "PODSTAWOWA"),
        ("2-03", _dane(ujawnienie=Ujawnienie.KOREKTA_WLASNA, korekta=date(2026, 7, 27), zaplata=date(2026, 8, 4),
                       termin_deklaracji=date(2026, 1, 26)), "PODSTAWOWA"),
        ("2-04", _dane(podatek_vat=False, ujawnienie=Ujawnienie.KOREKTA_PO_ZAWIADOMIENIU, korekta=date(2026, 4, 1),
                       zaplata=date(2026, 4, 1)), "PODSTAWOWA"),
        ("2-05", _dane(ujawnienie=Ujawnienie.BEZ_KOREKTY), "PODSTAWOWA"),
        ("2-16", _dane(ujawnienie=Ujawnienie.KOREKTA_WLASNA, korekta=date(2025, 1, 10), zaplata=date(2025, 1, 10),
                       termin_deklaracji=date(2024, 11, 25), dzien_po_terminie=date(2024, 11, 26)), "OBNIZONA"),
    ],
    ids=["2-01", "2-02", "2-03", "2-04", "2-05", "2-16"],
)
def test_rodzaj_stawki_przyklady_korekty_i_bez_korekty(nr: str, dane: DaneRodzajuStawki, wynik: str) -> None:
    assert _rodzaj(dane) == wynik


# Wiersze 2-06 do 2-13: ujawnienie przez organ w kontroli idzie podwyższoną stawką bez progu (pkt 1),
# sankcja VAT wyłącza art. 56b (art. 56ba), pkt 3 i korekta po czynnościach z progiem z pkt 2.
@pytest.mark.parametrize(
    ("nr", "dane", "wynik"),
    [
        ("2-06a", _dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="24029.99", nalezna="50000"), "PODWYZSZONA"),
        ("2-06b", _dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="24030", nalezna="50000"), "PODWYZSZONA"),
        ("2-06c", _dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="24030.01", nalezna="50000"), "PODWYZSZONA"),
        ("2-07a", _dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="24999.99", nalezna="100000"), "PODWYZSZONA"),
        ("2-07b", _dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="25000", nalezna="100000"), "PODWYZSZONA"),
        ("2-07c", _dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="25000.01", nalezna="100000"), "PODWYZSZONA"),
        ("2-08", _dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="23500", nalezna="10000",
                       zaplata=date(2025, 12, 30), dzien_po_terminie=date(2025, 12, 30)), "PODWYZSZONA"),
        ("2-09", _dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="23500", nalezna="10000"), "PODWYZSZONA"),
        ("2-10", _dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="24030.01", nalezna="50000",
                       sankcja_vat=True), "PODSTAWOWA"),
        ("2-11", _dane(podatek_vat=False, ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="24030.01",
                       nalezna="50000"), "PODSTAWOWA"),
        ("2-12", _dane(ujawnienie=Ujawnienie.BRAK_DEKLARACJI), "PODWYZSZONA"),
        ("2-13a", _dane(ujawnienie=Ujawnienie.KOREKTA_PO_UPOWAZNIENIU, zanizenie="30000", nalezna="50000"), "PODWYZSZONA"),
        ("2-13b", _dane(ujawnienie=Ujawnienie.KOREKTA_PO_CZYNNOSCIACH, zanizenie="30000", nalezna="50000"), "PODWYZSZONA"),
    ],
    ids=["2-06a", "2-06b", "2-06c", "2-07a", "2-07b", "2-07c", "2-08", "2-09", "2-10", "2-11", "2-12", "2-13a", "2-13b"],
)
def test_rodzaj_stawki_przyklady_podwyzszonej(nr: str, dane: DaneRodzajuStawki, wynik: str) -> None:
    assert _rodzaj(dane) == wynik


# Granice progu z art. 56b pkt 2 przy korekcie po zawiadomieniu: równość nie wystarcza, powyżej wystarcza.
@pytest.mark.parametrize(
    ("nr", "dane", "wynik"),
    [
        ("2-17a", _dane(ujawnienie=Ujawnienie.KOREKTA_PO_ZAWIADOMIENIU, zanizenie="25000", nalezna="100000"), "PODSTAWOWA"),
        ("2-17b", _dane(ujawnienie=Ujawnienie.KOREKTA_PO_ZAWIADOMIENIU, zanizenie="25000.01", nalezna="100000"), "PODWYZSZONA"),
        ("2-17c", _dane(ujawnienie=Ujawnienie.KOREKTA_PO_ZAWIADOMIENIU, zanizenie="24030", nalezna="50000"), "PODSTAWOWA"),
        ("2-17d", _dane(ujawnienie=Ujawnienie.KOREKTA_PO_ZAWIADOMIENIU, zanizenie="24030.01", nalezna="50000"), "PODWYZSZONA"),
        ("2-17e", _dane(ujawnienie=Ujawnienie.KOREKTA_PO_ZAWIADOMIENIU, zanizenie="23500", nalezna="10000"), "PODSTAWOWA"),
    ],
    ids=["2-17a", "2-17b", "2-17c", "2-17d", "2-17e"],
)
def test_rodzaj_stawki_prog_korekty_po_zawiadomieniu(nr: str, dane: DaneRodzajuStawki, wynik: str) -> None:
    assert _rodzaj(dane) == wynik


@pytest.mark.parametrize("ujawnienie", [Ujawnienie.KOREKTA_PO_UPOWAZNIENIU, Ujawnienie.KOREKTA_PO_CZYNNOSCIACH])
def test_rodzaj_stawki_korekta_po_czynnosciach_ponizej_progu_to_podstawowa(ujawnienie: Ujawnienie) -> None:
    assert _rodzaj(_dane(ujawnienie=ujawnienie, zanizenie="23500", nalezna="10000")) == "PODSTAWOWA"


def test_rodzaj_stawki_ujawnione_w_kontroli_ponizej_progu_nadal_podwyzszona() -> None:
    # Art. 56b pkt 1 nie ma progu, więc zaniżenie poniżej 25 % i płacy daje podwyższoną stawkę.
    assert _rodzaj(_dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="1000", nalezna="50000")) == "PODWYZSZONA"


def test_rodzaj_stawki_ujawnione_w_kontroli_bez_platy_minimalnej_nadal_podwyzszona() -> None:
    # Pkt 1 nie czyta progu, więc brak płacy minimalnej na dzień po terminie nie blokuje 150 % przy podanej kwocie należnej.
    dane = _dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="1", nalezna="1",
                 dzien_po_terminie=date(2024, 12, 31))
    assert _rodzaj(dane) == "PODWYZSZONA"


def test_rodzaj_stawki_korekta_po_zawiadomieniu_bez_nalezne_to_brak_danych() -> None:
    with pytest.raises(Odmowa) as blad:
        _rodzaj(_dane(ujawnienie=Ujawnienie.KOREKTA_PO_ZAWIADOMIENIU, zanizenie="1000", nalezna=None))
    assert blad.value.kod == "ordynacja.brak_danych_stawki"
    assert blad.value.pole == "nalezna"


def test_rodzaj_stawki_ujawnione_w_kontroli_bez_nalezne_nie_blokuje() -> None:
    # Art. 56b pkt 1 nie wymaga kwoty należnej, więc jej brak nie zatrzymuje stawki.
    assert _rodzaj(_dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="30000", nalezna=None)) == "PODWYZSZONA"


def test_rodzaj_stawki_akcyza_ujawniona_w_kontroli_podwyzszona_bez_progu() -> None:
    # Zaległość w akcyzie wchodzi w art. 56b, więc pkt 1 daje 150 % bez progu; podstawa jak przy VAT.
    dane = _dane(podatek_vat=False, podatek_akcyzowy=True, ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="30000")
    assert _rodzaj(dane) == "PODWYZSZONA"
    assert _podstawy_rodzaju(dane) == (
        ("DU/1997/926", "art. 56b"),
        ("DU/1997/926", "art. 56b pkt 1"),
    )


def test_rodzaj_stawki_akcyza_sankcja_vat_nie_wylacza_56b() -> None:
    # Art. 56ba dotyczy tylko VAT, więc dodatkowe zobowiązanie z art. 112b albo 112c nie zmienia stawki w akcyzie.
    dane = _dane(podatek_vat=False, podatek_akcyzowy=True, ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="30000",
                 sankcja_vat=True)
    assert _rodzaj(dane) == "PODWYZSZONA"
    assert (("DU/1997/926", "art. 56ba") not in _podstawy_rodzaju(dane))


def test_rodzaj_stawki_akcyza_brak_deklaracji_podwyzszona() -> None:
    assert _rodzaj(_dane(podatek_vat=False, podatek_akcyzowy=True, ujawnienie=Ujawnienie.BRAK_DEKLARACJI)) == "PODWYZSZONA"


# Art. 56b pkt 2 dotyczy także akcyzy: próg z 24030 zł (5 płac minimalnych) jak przy VAT.
@pytest.mark.parametrize(("zanizenie", "wynik"), [("24030", "PODSTAWOWA"), ("24030.01", "PODWYZSZONA")])
def test_rodzaj_stawki_akcyza_korekta_po_zawiadomieniu_z_progiem(zanizenie: str, wynik: str) -> None:
    dane = _dane(podatek_vat=False, podatek_akcyzowy=True, ujawnienie=Ujawnienie.KOREKTA_PO_ZAWIADOMIENIU,
                 zanizenie=zanizenie, nalezna="50000")
    assert _rodzaj(dane) == wynik


def _podstawy_rodzaju(dane: DaneRodzajuStawki) -> tuple[tuple[str, str], ...]:
    o = policz(RODZAJ_STAWKI, dane, cechy=CECHY, na_dzien=dane.zaplata, przepisy=PRZEPISY)
    return tuple((p.eli, p.jednostka) for p in o.ustalenie("rodzaj").przepisy)


def test_rodzaj_stawki_slad_podstawowa_ma_art_56_1() -> None:
    assert _podstawy_rodzaju(_dane()) == (("DU/1997/926", "art. 56 § 1"),)


def test_rodzaj_stawki_slad_podwyzszona_ma_punkt_art_56b() -> None:
    assert _podstawy_rodzaju(_dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="30000", nalezna="50000")) == (
        ("DU/1997/926", "art. 56b"),
        ("DU/1997/926", "art. 56b pkt 1"),
    )
    assert _podstawy_rodzaju(_dane(ujawnienie=Ujawnienie.BRAK_DEKLARACJI)) == (
        ("DU/1997/926", "art. 56b"),
        ("DU/1997/926", "art. 56b pkt 3"),
    )
    assert _podstawy_rodzaju(_dane(ujawnienie=Ujawnienie.KOREKTA_PO_ZAWIADOMIENIU, zanizenie="30000", nalezna="50000")) == (
        ("DU/1997/926", "art. 56b"),
        ("DU/1997/926", "art. 56b pkt 2"),
    )


def test_rodzaj_stawki_slad_wylaczenie_56ba_przy_sankcji_vat() -> None:
    assert _podstawy_rodzaju(_dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="30000", nalezna="50000",
                                   sankcja_vat=True)) == (
        ("DU/1997/926", "art. 56 § 1"),
        ("DU/1997/926", "art. 56ba"),
    )


def test_rodzaj_stawki_2_15_korekta_wlasna_bez_korekty_to_brak_danych() -> None:
    with pytest.raises(Odmowa) as blad:
        _rodzaj(_dane(ujawnienie=Ujawnienie.KOREKTA_WLASNA, korekta=None))
    assert blad.value.kod == "ordynacja.brak_danych_stawki"
    assert blad.value.pole == "korekta"


# Recenzja r028 nr 4: ujawnienie w kontroli, VAT, brak sankcji, 95 % naliczonego z faktur zapłaconych MPP i zaległość
# nie więcej niż dwukrotność naliczonego. Art. 108c ust. 2 VAT wyłącza art. 56b, więc stawka podstawowa, nie 150 %.
def test_rodzaj_stawki_mpp_przy_ujawnieniu_w_kontroli_podstawowa() -> None:
    dane = _dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="10000", nalezna=None,
                 podzielona_platnosc=True)
    assert _rodzaj(dane) == "PODSTAWOWA"
    assert _podstawy_rodzaju(dane) == (
        ("DU/1997/926", "art. 56 § 1"),
        ("DU/2004/535", "art. 108c ust. 2"),
    )


def test_rodzaj_stawki_bez_mpp_przy_ujawnieniu_w_kontroli_podwyzszona() -> None:
    dane = _dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="10000", podzielona_platnosc=False)
    assert _rodzaj(dane) == "PODWYZSZONA"


def test_rodzaj_stawki_mpp_nie_zmienia_brak_deklaracji() -> None:
    # Art. 108c ust. 2 wymaga złożonej deklaracji, więc przy braku deklaracji podzielona płatność nic nie zmienia.
    assert _rodzaj(_dane(ujawnienie=Ujawnienie.BRAK_DEKLARACJI, podzielona_platnosc=True)) == "PODWYZSZONA"


def test_rodzaj_stawki_vat_bez_informacji_o_mpp_to_brak_danych() -> None:
    # Program nie zgaduje, czy 95 % naliczonego pochodzi z faktur MPP: bez odpowiedzi odmawia.
    with pytest.raises(Odmowa) as blad:
        _rodzaj(_dane(ujawnienie=Ujawnienie.UJAWNIONE_W_KONTROLI, zanizenie="10000", podzielona_platnosc=None))
    assert blad.value.kod == "ordynacja.brak_danych_stawki"
    assert blad.value.pole == "podzielona_platnosc"


def test_rodzaj_stawki_dzien_przed_pierwsza_placa_to_brak_wartosci() -> None:
    # Przed 2025 rokiem nie ma płacy minimalnej w zbiorze, więc próg korekty po czynnościach nie da się policzyć.
    with pytest.raises(Odmowa) as blad:
        _rodzaj(_dane(ujawnienie=Ujawnienie.KOREKTA_PO_ZAWIADOMIENIU, zanizenie="1", nalezna="1",
                      dzien_po_terminie=date(2024, 12, 31)))
    assert blad.value.kod == "przepisy.brak_wartosci"

