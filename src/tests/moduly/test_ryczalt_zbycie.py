"""Zbycie składnika majątku w ewidencji ryczałtu: przykłady B1 do B20 z kroku N02-1-10.

Wartości przepisów są z tekstu DU/1998/930 (t.j. 2025 poz. 843, od 11.04.2024) i z DU/2021/2105 art. 51.
Dane są fikcyjne. Przykład B18 nie podaje daty nabycia, więc przyjęto 1.01.2022 jak w B16. Wynik od niej nie zależy.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ryczalt.dane_skladniki import DaneZbycia, GrupaSkladnika, RodzajSkladnika
from eliczydlo.moduly.ryczalt.reguly_skladniki import ZBYCIE
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc
from eliczydlo.silnik.slad import Obliczenie

_U = "DU/1998/930"
_OKNO = Okno(date(2024, 4, 11), None)

_WARTOSCI: dict[str, Wartosc] = {
    "ryczalt.stawka_7": Wartosc(
        "ryczalt.stawka_7", "Stawka z punktu 7", Decimal("0.03"), Jednostka.ULAMEK, _OKNO,
        (Podstawa(_U, "art. 12 ust. 1 pkt 7"),),
    ),
    "ryczalt.stawka_zbycia_praw": Wartosc(
        "ryczalt.stawka_zbycia_praw", "Stawka od zbycia praw i nieruchomości", Decimal("0.10"), Jednostka.ULAMEK,
        _OKNO, (Podstawa(_U, "art. 12 ust. 10"),),
    ),
    "ryczalt.zbycie_niskocenny_prog": Wartosc(
        "ryczalt.zbycie_niskocenny_prog", "Próg składnika niskocennego", Decimal("1500"), Jednostka.ZL, _OKNO,
        (Podstawa(_U, "art. 12 ust. 1 pkt 7 lit. f"), Podstawa(_U, "art. 12 ust. 10 pkt 2")),
    ),
    "ryczalt.zbycie_wycofanego_lata": Wartosc(
        "ryczalt.zbycie_wycofanego_lata", "Lata od wycofania", Decimal("6"), Jednostka.LATA, _OKNO,
        (Podstawa(_U, "art. 12 ust. 1 pkt 7 lit. f"),),
    ),
    "ryczalt.zbycie_mieszkalnej_lata": Wartosc(
        "ryczalt.zbycie_mieszkalnej_lata", "Lata od nabycia mieszkania", Decimal("5"), Jednostka.LATA, _OKNO,
        (Podstawa(_U, "art. 12 ust. 10a"),),
    ),
}


class PrzepisyZbycia:
    """Odczyt tylko kluczy, których używa zbycie składnika. Inne klucze to błąd testu."""

    stan_prawny = date(2027, 1, 1)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        wartosc = _WARTOSCI[klucz]
        if not wartosc.okno.zawiera(dzien):
            raise Odmowa("przepisy.brak_wartosci", f"Nie znamy wartości {klucz} na {dzien}.", "Sprawdź stan prawny.")
        return wartosc

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez zbycie składnika.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Tabele nie są używane przez zbycie składnika.")

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        raise NotImplementedError("Terminy nie są używane przez zbycie składnika.")

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        raise NotImplementedError("Stosowanie nie jest używane przez zbycie składnika.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Brzmienie nie jest używane przez zbycie składnika.")


EWIDENCJA = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.CZYNNY
)
KPIR = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)


def _dane(
    rodzaj: RodzajSkladnika,
    grupa: GrupaSkladnika,
    przychod: str,
    *,
    wartosc: str | None = None,
    wycofano: date | None = None,
    nabyto: date | None = None,
) -> DaneZbycia:
    return DaneZbycia(
        rodzaj, grupa, Decimal(przychod), None if wartosc is None else Decimal(wartosc), wycofano, nabyto
    )


def _licz(dane: DaneZbycia, dzien: date, cechy: Cechy = EWIDENCJA) -> Obliczenie:
    return policz(ZBYCIE, dane, cechy=cechy, na_dzien=dzien, przepisy=PrzepisyZbycia())


R = RodzajSkladnika
G = GrupaSkladnika


# (dane, dzień zbycia, przychód objęty ryczałtem, sposób, stawka, punkt); None znaczy, że wyniku nie ma.
PRZYKLADY = [
    pytest.param(
        _dane(R.RUCHOMY, G.SRODEK_TRWALY, "40000"), date(2027, 5, 10), "40000", "ryczalt", "0.03", "P7",
        id="B1-ruchomy-srodek-trwaly-3-procent",
    ),
    pytest.param(
        _dane(R.RUCHOMY, G.NISKOCENNY, "1000", wartosc="1501"), date(2027, 5, 10), "1000", "ryczalt", "0.03", "P7",
        id="B2-niskocenny-1501-powyzej-progu",
    ),
    pytest.param(
        _dane(R.RUCHOMY, G.NISKOCENNY, "1000", wartosc="1499"), date(2027, 5, 10), "0", "poza_ryczaltem", None, None,
        id="B2-niskocenny-1499-poza",
    ),
    pytest.param(
        _dane(R.RUCHOMY, G.NISKOCENNY, "1000", wartosc="1500"), date(2027, 5, 10), "0", "poza_ryczaltem", None, None,
        id="B2-niskocenny-1500-poza",
    ),
    pytest.param(
        _dane(R.RUCHOMY, G.SRODEK_TRWALY, "1000", wycofano=date(2021, 1, 15)), date(2027, 1, 31), "1000", "ryczalt",
        "0.03", "P7", id="B3-wycofany-31-01-2027-w-szesciu-latach",
    ),
    pytest.param(
        _dane(R.RUCHOMY, G.SRODEK_TRWALY, "1000", wycofano=date(2021, 1, 15)), date(2027, 2, 1), "1000", "ryczalt",
        "0.03", "P7", id="B3-wycofany-1-02-2027-ostatni-dzien",
    ),
    pytest.param(
        _dane(R.RUCHOMY, G.SRODEK_TRWALY, "1000", wycofano=date(2021, 1, 15)), date(2027, 2, 2), "0",
        "poza_ryczaltem", None, None, id="B3-wycofany-2-02-2027-poza",
    ),
    pytest.param(
        _dane(R.PRAWO_LUB_NIERUCHOMOSC, G.SRODEK_TRWALY, "20000"), date(2027, 5, 10), "20000", "ryczalt", "0.10",
        "ZBYCIE_PRAW", id="B4-znak-towarowy-10-procent",
    ),
    pytest.param(
        _dane(R.MIESZKALNY, G.SRODEK_TRWALY, "150000", nabyto=date(2021, 6, 10)), date(2026, 12, 30), "0",
        "art_30e", None, None, id="B5-mieszkalny-30-12-2026-przed-uplywem",
    ),
    pytest.param(
        _dane(R.MIESZKALNY, G.SRODEK_TRWALY, "150000", nabyto=date(2021, 6, 10)), date(2026, 12, 31), "0",
        "art_30e", None, None, id="B5-mieszkalny-31-12-2026-ostatni-dzien",
    ),
    pytest.param(
        _dane(R.MIESZKALNY, G.SRODEK_TRWALY, "150000", nabyto=date(2021, 6, 10)), date(2027, 1, 1), "0",
        "poza_ryczaltem", None, None, id="B5-mieszkalny-1-01-2027-poza",
    ),
    pytest.param(
        _dane(R.PRAWO_LUB_NIERUCHOMOSC, G.SPOLDZIELCZE_UZYTKOWE, "50000"), date(2027, 5, 10), "50000", "ryczalt",
        "0.10", "ZBYCIE_PRAW", id="B9-spoldzielcze-uzytkowe-prawo-10-procent",
    ),
    pytest.param(
        _dane(R.RUCHOMY, G.KROTKOTRWALY, "500"), date(2027, 5, 10), "500", "ryczalt", "0.03", "P7",
        id="B10-krotkotrwaly-ruchomy-3-procent",
    ),
    pytest.param(
        _dane(R.PRAWO_LUB_NIERUCHOMOSC, G.NISKOCENNY, "1000", wartosc="1500"), date(2027, 5, 10), "0",
        "poza_ryczaltem", None, None, id="B12-prawo-niskocenne-1500-poza",
    ),
    pytest.param(
        _dane(R.PRAWO_LUB_NIERUCHOMOSC, G.NISKOCENNY, "1000", wartosc="1501"), date(2027, 5, 10), "1000", "ryczalt",
        "0.10", "ZBYCIE_PRAW", id="B12-prawo-niskocenne-1501-10-procent",
    ),
    pytest.param(
        _dane(R.PRAWO_LUB_NIERUCHOMOSC, G.SRODEK_TRWALY, "80000"), date(2027, 5, 10), "80000", "ryczalt", "0.10",
        "ZBYCIE_PRAW", id="B13-samodzielny-grunt-10-procent",
    ),
    pytest.param(
        _dane(R.PRAWO_LUB_NIERUCHOMOSC, G.SRODEK_TRWALY, "1000", wycofano=date(2021, 1, 15)), date(2027, 2, 2), "0",
        "poza_ryczaltem", None, None, id="B14-prawo-wycofane-2-02-2027-poza",
    ),
    pytest.param(
        _dane(R.RUCHOMY, G.SRODEK_TRWALY, "40000"), date(2025, 1, 31), "40000", "ryczalt", "0.03", "P7",
        id="B15-najstarszy-okres-31-01-2025",
    ),
    pytest.param(
        _dane(R.RUCHOMY, G.PO_LEASINGU, "40000", nabyto=date(2022, 1, 1)), date(2027, 5, 10), "40000", "ryczalt",
        "0.03", "P7", id="B16-po-leasingu-nabyta-1-01-2022",
    ),
    pytest.param(
        _dane(R.RUCHOMY, G.PO_LEASINGU, "40000", nabyto=date(2021, 12, 31)), date(2027, 5, 10), "0",
        "poza_ryczaltem", None, None, id="B17-po-leasingu-nabyta-31-12-2021-poza",
    ),
    pytest.param(
        _dane(R.RUCHOMY, G.PO_LEASINGU, "1000", nabyto=date(2022, 1, 1), wycofano=date(2022, 3, 15)),
        date(2028, 4, 1), "1000", "ryczalt", "0.03", "P7", id="B18-po-leasingu-wycofana-1-04-2028",
    ),
    pytest.param(
        _dane(R.RUCHOMY, G.PO_LEASINGU, "1000", nabyto=date(2022, 1, 1), wycofano=date(2022, 3, 15)),
        date(2028, 4, 2), "0", "poza_ryczaltem", None, None, id="B18-po-leasingu-wycofana-2-04-2028-poza",
    ),
]


@pytest.mark.parametrize("dane, dzien, przychod, sposob, stawka, punkt", PRZYKLADY)
def test_zbycie_przyklady(
    dane: DaneZbycia, dzien: date, przychod: str, sposob: str, stawka: str | None, punkt: str | None
) -> None:
    obliczenie = _licz(dane, dzien)
    assert obliczenie.kwota("przychod_zbycia").wartosc == Decimal(przychod)
    assert obliczenie.ustalenie("sposob").wartosc == sposob
    if stawka is None:
        assert not any(kwota.klucz == "stawka" for kwota in obliczenie.kwoty)
    else:
        assert obliczenie.kwota("stawka").wartosc == Decimal(stawka)
    if punkt is None:
        assert not any(ustalenie.klucz == "punkt" for ustalenie in obliczenie.ustalenia)
    else:
        assert obliczenie.ustalenie("punkt").wartosc == punkt


def test_b16_po_leasingu_liczy_sie_z_litery_e() -> None:
    # Rzecz po leasingu wymieniona jest w lit. e, więc podstawa punktu 7 to lit. e, a nie lit. f.
    obliczenie = _licz(_dane(R.RUCHOMY, G.PO_LEASINGU, "40000", nabyto=date(2022, 1, 1)), date(2027, 5, 10))
    assert Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 7 lit. e") in obliczenie.ustalenie("punkt").przepisy
    assert Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 7 lit. f") not in obliczenie.ustalenie("punkt").przepisy


def test_b6_niskocenny_bez_wartosci_poczatkowej_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(R.RUCHOMY, G.NISKOCENNY, "1000"), date(2027, 5, 10))
    assert blad.value.kod == "ryczalt.brak_wartosci_poczatkowej"
    assert blad.value.pole == "wartosc_poczatkowa"


def test_b7_mieszkalny_bez_daty_nabycia_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(R.MIESZKALNY, G.SRODEK_TRWALY, "150000"), date(2026, 12, 30))
    assert blad.value.kod == "ryczalt.brak_daty_nabycia"
    assert blad.value.pole == "nabyto"


def test_b8_spoldzielcze_uzytkowe_ruchomy_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(R.RUCHOMY, G.SPOLDZIELCZE_UZYTKOWE, "1000"), date(2027, 5, 10))
    assert blad.value.kod == "ryczalt.zbycie_niespojne"
    assert blad.value.pole == "grupa"


def test_b11_przychod_zero_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(R.RUCHOMY, G.SRODEK_TRWALY, "0"), date(2027, 5, 10))
    assert blad.value.kod == "ryczalt.kwota_niedodatnia"


def test_b19_po_leasingu_bez_daty_nabycia_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(R.RUCHOMY, G.PO_LEASINGU, "40000"), date(2027, 5, 10))
    assert blad.value.kod == "ryczalt.brak_daty_nabycia"


def test_b20_po_leasingu_prawo_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(
            _dane(R.PRAWO_LUB_NIERUCHOMOSC, G.PO_LEASINGU, "40000", nabyto=date(2022, 1, 1)), date(2027, 5, 10)
        )
    assert blad.value.kod == "ryczalt.zbycie_niespojne"


def test_ksiega_inna_niz_ewidencja_ryczaltu_odmawia() -> None:
    # Wiersz `Brak` z wyboru: przychód ze zbycia zapisuje się w księdze firmy, nie w ewidencji ryczałtu.
    with pytest.raises(Odmowa) as blad:
        policz(
            ZBYCIE,
            _dane(R.RUCHOMY, G.SRODEK_TRWALY, "1000"),
            cechy=KPIR,
            na_dzien=date(2027, 5, 10),
            przepisy=PrzepisyZbycia(),
        )
    assert blad.value.kod == "ryczalt.inna_ksiega"
