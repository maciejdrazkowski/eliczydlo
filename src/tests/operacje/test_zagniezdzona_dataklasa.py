"""Zagnieżdżona dataklasa w polu operacji: pusta to `None`, pełna wchodzi jako dataklasa, brak pola to odmowa z pełną nazwą.

Przykłady są na fikcyjnych danych. Numer rachunku ma poprawną sumę MOD 97.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_termin import Rezydencja
from eliczydlo.moduly.pit.dane_wspolne import DanePrawa, Dziecko, RodzajDziecka, Sposob
from eliczydlo.moduly.pit.dane_zagranica_opp import OdpowiedziAbolicji
from eliczydlo.moduly.pit.dane_zeznanie_skala import Rozliczenie
from eliczydlo.moduly.pit.dane_zeznanie_wybory import RachunekZwrotu, WyboryZeznania
from eliczydlo.moduly.pit.operacje_zeznanie import OPERACJE_ZEZNANIA_WYBOROW
from eliczydlo.operacje.wejscie_danych import z_tekstow
from eliczydlo.silnik.odmowa import OpisOdmowy

OPERACJA = OPERACJE_ZEZNANIA_WYBOROW[0]
IBAN = "PL61109010140000071219812874"


def _bazowe(**pola: str) -> dict[str, str]:
    # Pola wymagane przez wybory: rok, rezydencja i dzień złożenia, a reszta jest opcjonalna
    return {"rok": "2026", "rezydencja": "POLSKA", "dzien_zeznania": "2027-03-10", **pola}


def _wybory(wynik: object) -> WyboryZeznania:
    assert isinstance(wynik, WyboryZeznania), wynik
    return wynik


def test_puste_zagniezdzone_pola_daja_none() -> None:
    wybory = _wybory(z_tekstow(OPERACJA, _bazowe(), {}))
    assert wybory.prawo is None
    assert wybory.abolicja is None
    assert wybory.rachunek is None


def test_same_puste_teksty_zagniezdzonej_dataklasy_daja_none() -> None:
    teksty = _bazowe(**{"prawo.sposob": "", "prawo.rok": "", "rachunek.iban": " "})
    wybory = _wybory(z_tekstow(OPERACJA, teksty, {}))
    assert wybory.prawo is None
    assert wybory.rachunek is None


def test_pelne_prawo_wchodzi_jako_dataklasa_z_krotka_w_srodku() -> None:
    teksty = _bazowe(
        **{
            "rozliczenie": Rozliczenie.Z_MALZONKIEM.name,
            "prawo.sposob": Sposob.MALZONKOWIE.name,
            "prawo.rok": "2026",
            "prawo.slub": "2010-06-01",
            "prawo.wspolnosc": "tak",
            "prawo.stan_samotny": "nie",
            "prawo.wychowuje_z_drugim_rodzicem": "nie",
            "prawo.dzieci.0.rodzaj": RodzajDziecka.MALOLETNIE.name,
            "prawo.dzieci.0.urodzone": "2015-04-01",
            "prawo.dzieci.0.dochody": "0.00",
            "prawo.liniowy_lub_ryczalt": "nie",
            "prawo.tonazowy_lub_okretowy": "nie",
        }
    )
    wybory = _wybory(z_tekstow(OPERACJA, teksty, {}))
    assert wybory.prawo == DanePrawa(
        sposob=Sposob.MALZONKOWIE,
        rok=2026,
        slub=date(2010, 6, 1),
        wspolnosc=True,
        zgon=None,
        zeznanie=None,
        stan_samotny=False,
        wychowuje_z_drugim_rodzicem=False,
        dzieci=(Dziecko(rodzaj=RodzajDziecka.MALOLETNIE, urodzone=date(2015, 4, 1), dochody=Decimal("0.00")),),
        liniowy_lub_ryczalt=False,
        tonazowy_lub_okretowy=False,
        nierezydent=None,
    )


def test_brak_wymaganego_pola_zagniezdzonej_dataklasy_to_odmowa_z_pelna_nazwa() -> None:
    # Wpisano sposób, więc brak roku to odmowa, a nie `None`
    teksty = _bazowe(
        **{
            "rozliczenie": Rozliczenie.Z_MALZONKIEM.name,
            "prawo.sposob": Sposob.MALZONKOWIE.name,
            "prawo.dzieci.0.rodzaj": RodzajDziecka.MALOLETNIE.name,
            "prawo.dzieci.0.urodzone": "2015-04-01",
            "prawo.dzieci.0.dochody": "0.00",
            "prawo.wspolnosc": "tak",
            "prawo.stan_samotny": "nie",
            "prawo.wychowuje_z_drugim_rodzicem": "nie",
            "prawo.liniowy_lub_ryczalt": "nie",
            "prawo.tonazowy_lub_okretowy": "nie",
        }
    )
    wynik = z_tekstow(OPERACJA, teksty, {})
    assert isinstance(wynik, tuple)
    pola: list[str | None] = [opis.pole for opis in wynik if isinstance(opis, OpisOdmowy)]
    assert "prawo.rok" in pola


def test_rachunek_z_numerem_i_prywatnym_wchodzi_jako_dataklasa() -> None:
    teksty = _bazowe(**{"rachunek.iban": IBAN, "rachunek.prywatny": "tak"})
    wybory = _wybory(z_tekstow(OPERACJA, teksty, {}))
    assert wybory.rachunek == RachunekZwrotu(iban=IBAN, prywatny=True, kraj=None, swift=None, waluta=None)


def test_rachunek_bez_pola_prywatny_to_odmowa_z_pelna_nazwa() -> None:
    wynik = z_tekstow(OPERACJA, _bazowe(**{"rachunek.iban": IBAN}), {})
    assert isinstance(wynik, tuple)
    pola: list[str | None] = [opis.pole for opis in wynik if isinstance(opis, OpisOdmowy)]
    assert "rachunek.prywatny" in pola


def test_odpowiedzi_abolicji_wchodza_jako_dataklasa() -> None:
    teksty = _bazowe(**{"abolicja.zrodlo_objete": "tak", "abolicja.praca_poza_ladem": "nie"})
    wybory = _wybory(z_tekstow(OPERACJA, teksty, {}))
    assert wybory.abolicja == OdpowiedziAbolicji(zrodlo_objete=True, kraj_wylaczony=None, praca_poza_ladem=False)


def test_nieznane_pole_zagniezdzonej_dataklasy_to_odmowa() -> None:
    wynik = z_tekstow(OPERACJA, _bazowe(**{"rachunek.nieznane": "x"}), {})
    assert isinstance(wynik, tuple)
    pola: list[str | None] = [opis.pole for opis in wynik if isinstance(opis, OpisOdmowy)]
    assert "rachunek.nieznane" in pola


def test_rezydencja_bez_zagniezdzenia_dalej_dziala() -> None:
    wybory = _wybory(z_tekstow(OPERACJA, _bazowe(), {}))
    assert wybory.rezydencja is Rezydencja.POLSKA
