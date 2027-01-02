"""Dzień i rok kosztu PIT: rok potrącenia, części po latach, odpowiedź o rozliczeniu memoriałowym i jej zapis.

Kwoty i daty są przepisane z opisu kroku N01-3-7 i z ręcznego rachunku: 3650 zł za okres 1.07.2026–30.06.2027
daje 184/365 w 2026 roku, czyli 1840 zł, a reszta 1810 zł. Termin zeznania za 2026 rok to piątek 30.04.2027.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import usluga_koszt
from eliczydlo.moduly.pit.dane_koszt import CzescKosztu, DaneKosztu, RodzajKosztu, ZapiszRozliczenieKosztow
from eliczydlo.moduly.pit.reguly_koszt import DATA_KOSZTU, KOD_BRAK_DANYCH, KOD_NIE_KPIR
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

DZIEN = date(2026, 11, 10)

JDG_KPIR = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_KSIEGI = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY
)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY
)

OKRES_2026_2027 = Okres(date(2026, 7, 1), date(2027, 6, 30))


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: Przepisy) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "koszt_usluga.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=przepisy)
    conn.close()


def _z_cechami(k: Kontekst, cechy: Cechy) -> Kontekst:
    # Firma obowiązuje od 1.01.2026 bez końca, więc każdy test dostaje swoje cechy na cały rok.
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _dane(
    rodzaj: RodzajKosztu = RodzajKosztu.BEZPOSREDNI,
    *,
    kwota: str = "1000",
    rok: int = 2026,
    memorialowe: bool | None = True,
    rok_przychodu: int | None = 2026,
    zamkniecie: date | None = None,
    okres: Okres | None = None,
    zbycie: date | None = None,
    w_celu: bool = True,
) -> DaneKosztu:
    return DaneKosztu(
        rodzaj=rodzaj,
        w_celu_przychodu=w_celu,
        kwota=Decimal(kwota),
        rok=rok,
        rozliczenie_memorialowe=memorialowe,
        rok_przychodu=rok_przychodu,
        data_zamkniecia=zamkniecie,
        okres=okres,
        data_zbycia_inwestycji=zbycie,
    )


def _licz(przepisy: Przepisy, dane: DaneKosztu, dzien: date, cechy: Cechy = JDG_KPIR) -> Obliczenie:
    return policz(DATA_KOSZTU, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


def _koszt(przepisy: Przepisy, dane: DaneKosztu, dzien: date, cechy: Cechy = JDG_KPIR) -> Decimal:
    return _licz(przepisy, dane, dzien, cechy).kwota("koszt_roku").wartosc


# Punkt 4a.1: wydatek bez związku z przychodem nie jest kosztem i nie ma roku potrącenia.
def test_wydatek_bez_zwiazku_nie_jest_kosztem(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, _dane(w_celu=False, kwota="500"), DZIEN)
    assert wynik.ustalenie("jest_kosztem").wartosc is False
    assert wynik.kwota("koszt_roku").wartosc == 0


# Punkt 4a.2 i art. 22 ust. 5e: koszt zaniechanej inwestycji przed zbyciem jest kosztem, ale jeszcze nie w roku.
def test_zaniechana_inwestycja_przed_zbyciem_jest_kosztem_bez_roku(przepisy: Przepisy) -> None:
    dane = _dane(RodzajKosztu.ZANIECHANA_INWESTYCJA, zbycie=None)
    wynik = _licz(przepisy, dane, DZIEN)
    assert wynik.ustalenie("jest_kosztem").wartosc is True
    assert wynik.kwota("koszt_roku").wartosc == 0


# Punkt 4a.2: koszt zaniechanej inwestycji potrąca się w roku zbycia (ust. 5e), a nie w roku poniesienia.
def test_zaniechana_inwestycja_w_roku_zbycia(przepisy: Przepisy) -> None:
    dane = _dane(RodzajKosztu.ZANIECHANA_INWESTYCJA, rok=2028, zbycie=date(2028, 3, 15))
    assert _koszt(przepisy, dane, date(2026, 11, 10)) == Decimal("1000")


# Punkt 4a.3: KPiR bez rozdzielania na lata: cała kwota w roku poniesienia, także przy okresie.
def test_kpir_bez_memoriału_cala_kwota_w_roku_poniesienia(przepisy: Przepisy) -> None:
    dane = _dane(RodzajKosztu.POSREDNI, kwota="800", rok=2026, memorialowe=False, okres=OKRES_2026_2027)
    assert _koszt(przepisy, dane, DZIEN) == Decimal("800")
    assert _koszt(przepisy, replace(dane, rok=2027), DZIEN) == 0


# Punkt 4a.4: koszt bezpośredni poniesiony w roku przychodu potrąca się w tym roku (ust. 5).
def test_bezposredni_poniesiony_w_roku_przychodu(przepisy: Przepisy) -> None:
    dane = _dane(rok_przychodu=2026)
    wynik = _licz(przepisy, dane, date(2026, 12, 20))
    assert wynik.ustalenie("rok_potracenia").wartosc == "2026"
    assert wynik.kwota("koszt_roku").wartosc == Decimal("1000")


# Punkt 4a.4: poniesiony po roku, ale przed terminem zeznania, nadal należy do roku przychodu (ust. 5a).
def test_bezposredni_po_roku_przed_terminem_zeznania(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, _dane(rok_przychodu=2026), date(2027, 3, 1))
    assert wynik.ustalenie("granica").wartosc == date(2027, 4, 30)
    assert wynik.ustalenie("rok_potracenia").wartosc == "2026"


# Punkt 4a.4: koszt poniesiony po terminie zeznania przechodzi na rok następny (ust. 5b).
def test_bezposredni_po_terminie_zeznania_w_roku_nastepnym(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, _dane(rok_przychodu=2026), date(2027, 5, 3))
    assert wynik.ustalenie("rok_potracenia").wartosc == "2027"
    assert _koszt(przepisy, _dane(rok=2027, rok_przychodu=2026), date(2027, 5, 3)) == Decimal("1000")


# Punkt 4a.4: gdy firma zamknęła rok wcześniej niż termin zeznania, granicą jest dzień zamknięcia.
def test_granica_to_wczesniejszy_z_zamkniecia_i_terminu(przepisy: Przepisy) -> None:
    dane = _dane(rok_przychodu=2026, zamkniecie=date(2027, 2, 15))
    wynik = _licz(przepisy, dane, date(2027, 3, 1))
    assert wynik.ustalenie("granica").wartosc == date(2027, 2, 15)
    assert wynik.ustalenie("rok_potracenia").wartosc == "2027"


# Punkt 4a.5: okres przekraczający rok dzieli koszt proporcjonalnie do dni: 184 z 365 dni w 2026 roku.
def test_posredni_podzial_3650_zl_na_2026_i_2027(przepisy: Przepisy) -> None:
    dane = _dane(RodzajKosztu.POSREDNI, kwota="3650", okres=OKRES_2026_2027, rok_przychodu=None)
    dzien = date(2026, 7, 1)
    assert _koszt(przepisy, replace(dane, rok=2026), dzien) == Decimal("1840.00")
    assert _koszt(przepisy, replace(dane, rok=2027), dzien) == Decimal("1810.00")


# Punkt 4a.5: 92 z 365 dni w 2026 roku dla okresu od 1.10.2026: 100 zł daje 25,21 zł, reszta 74,79 zł.
def test_posredni_zaokraglenie_do_grosza_od_polowy(przepisy: Przepisy) -> None:
    okres = Okres(date(2026, 10, 1), date(2027, 9, 30))
    dane = _dane(RodzajKosztu.POSREDNI, kwota="100", okres=okres)
    dzien = date(2026, 10, 1)
    assert _koszt(przepisy, replace(dane, rok=2026), dzien) == Decimal("25.21")
    assert _koszt(przepisy, replace(dane, rok=2027), dzien) == Decimal("74.79")


# Punkt 4a.5 i niejasne 2 z planu: koszt poniesiony w roku, w którym okres się kończy, idzie w całości na ten rok.
def test_posredni_poniesiony_w_roku_konca_okresu_cala_kwota(przepisy: Przepisy) -> None:
    dane = _dane(RodzajKosztu.POSREDNI, kwota="3650", okres=OKRES_2026_2027)
    dzien = date(2027, 1, 10)
    assert _koszt(przepisy, replace(dane, rok=2026), dzien) == 0
    assert _koszt(przepisy, replace(dane, rok=2027), dzien) == Decimal("3650")


# Punkt 4a.5: okres mieszczący się w jednym roku daje całą kwotę w roku poniesienia, bez podziału.
def test_posredni_okres_w_jednym_roku_cala_kwota(przepisy: Przepisy) -> None:
    dane = _dane(RodzajKosztu.POSREDNI, kwota="600", okres=Okres(date(2026, 1, 1), date(2026, 12, 31)))
    assert _koszt(przepisy, dane, date(2026, 5, 5)) == Decimal("600")


# Punkt 4b: części podziału mają daty: dzień poniesienia dla roku poniesienia, 1 stycznia dla roku późniejszego.
def test_czesci_kosztu_podzielonego_maja_dni_wg_lat(k: Kontekst) -> None:
    dane = _dane(RodzajKosztu.POSREDNI, kwota="3650", okres=OKRES_2026_2027)
    czesci = usluga_koszt.czesci_kosztu(k, dane, date(2026, 7, 1))
    assert czesci == (
        CzescKosztu(czesc=1, data=date(2026, 7, 1), kwota=Decimal("1840.00")),
        CzescKosztu(czesc=2, data=date(2027, 1, 1), kwota=Decimal("1810.00")),
    )


# Punkt 4b: koszt bezpośredni poniesiony po roku przychodu, a przed terminem, ma część 31 grudnia roku przychodu.
def test_czesci_kosztu_bezposredniego_w_roku_przychodu_data_31_grudnia(k: Kontekst) -> None:
    czesci = usluga_koszt.czesci_kosztu(k, _dane(rok_przychodu=2026), date(2027, 2, 10))
    assert czesci == (CzescKosztu(czesc=1, data=date(2026, 12, 31), kwota=Decimal("1000")),)


# Punkt 4b: koszt poniesiony po terminie zeznania ma jedną część w roku poniesienia, z datą poniesienia.
def test_czesci_kosztu_bezposredniego_w_roku_nastepnym_data_poniesienia(k: Kontekst) -> None:
    czesci = usluga_koszt.czesci_kosztu(k, _dane(rok_przychodu=2026), date(2027, 5, 3))
    assert czesci == (CzescKosztu(czesc=1, data=date(2027, 5, 3), kwota=Decimal("1000")),)


# Punkt 4b: gdy wydatek nie jest kosztem, usługa zwraca pustą krotkę i niczego nie zapisuje.
def test_czesci_kosztu_pusta_gdy_nie_koszt(k: Kontekst) -> None:
    assert usluga_koszt.czesci_kosztu(k, _dane(w_celu=False), DZIEN) == ()


# Punkt 4b: dla zaniechanej inwestycji część ma datę zbycia, a nie dzień poniesienia.
def test_czesci_kosztu_zaniechanej_data_zbycia(k: Kontekst) -> None:
    dane = _dane(RodzajKosztu.ZANIECHANA_INWESTYCJA, rok=2028, zbycie=date(2028, 3, 15))
    czesci = usluga_koszt.czesci_kosztu(k, dane, DZIEN)
    assert czesci == (CzescKosztu(czesc=1, data=date(2028, 3, 15), kwota=Decimal("1000")),)


def test_czesci_kosztu_zaniechanej_bez_zbycia_puste(k: Kontekst) -> None:
    assert usluga_koszt.czesci_kosztu(k, _dane(RodzajKosztu.ZANIECHANA_INWESTYCJA), DZIEN) == ()


# Punkt 9: koszt bezpośredni memoriałowo bez roku przychodu to odmowa z polem rok_przychodu.
def test_bezposredni_memorialowy_bez_roku_przychodu_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, _dane(rok_przychodu=None), DZIEN)
    assert blad.value.kod == KOD_BRAK_DANYCH
    assert blad.value.pole == "rok_przychodu"


# Punkt 9: ujemna kwota nie jest kosztem; zwrot zapisuje się osobno.
def test_ujemna_kwota_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, _dane(kwota="-1"), DZIEN)
    assert blad.value.kod == "pit.kwota_ujemna"
    assert blad.value.pole == "kwota"


# Punkt 9: KPiR bez odpowiedzi o rozliczeniu i bez wcześniejszych wpisów to odmowa, a nie zero.
def test_kpir_bez_odpowiedzi_odmawia_w_usludze(k: Kontekst) -> None:
    dane = _dane(memorialowe=None)
    with pytest.raises(Odmowa) as blad:
        usluga_koszt.czesci_kosztu(k, dane, DZIEN)
    assert blad.value.kod == KOD_BRAK_DANYCH
    assert blad.value.pole == "rozliczenie_memorialowe"


# Odpowiedź o rozliczeniu: księgi rachunkowe dają True bez wpisu, ryczałt i spółka z o.o. dają False.
def test_rozliczenie_memorialowe_z_cech_ksiegi(k: Kontekst) -> None:
    assert usluga_koszt.rozliczenie_memorialowe(_z_cechami(k, JDG_KSIEGI), 2026) is True
    assert usluga_koszt.rozliczenie_memorialowe(_z_cechami(k, JDG_RYCZALT), 2026) is False
    assert usluga_koszt.rozliczenie_memorialowe(_z_cechami(k, SPOLKA_ZOO), 2026) is False


# Odpowiedź o rozliczeniu w KPiR: bez zapisu na rok odpowiedzi nie ma, więc wynik to None.
def test_rozliczenie_kpir_bez_zapisu_to_brak_odpowiedzi(k: Kontekst) -> None:
    assert usluga_koszt.rozliczenie_memorialowe(k, 2026) is None


# Zapis odpowiedzi jest widoczny w usłudze, a kolejny zapis za ten sam rok zastępuje poprzedni.
def test_zapis_zastepuje_odpowiedz_za_rok(k: Kontekst) -> None:
    usluga_koszt.zapisz_rozliczenie_kosztow(k, ZapiszRozliczenieKosztow(rok=2026, memorialowe=True))
    assert usluga_koszt.rozliczenie_memorialowe(k, 2026) is True
    usluga_koszt.zapisz_rozliczenie_kosztow(k, ZapiszRozliczenieKosztow(rok=2026, memorialowe=False))
    assert usluga_koszt.rozliczenie_memorialowe(k, 2026) is False
    czynne = usluga_zapisy.oswiadczenia(k, "pit.rozliczenie_kosztow", Okres.rok(2026))
    assert len(czynne) == 1


# Odpowiedź za wcześniejszy rok obowiązuje w kolejnym roku, bo stałe prowadzenie KPiR trwa z roku na rok.
def test_odpowiedz_z_poprzedniego_roku_obowiazuje_w_nastepnym(k: Kontekst) -> None:
    usluga_koszt.zapisz_rozliczenie_kosztow(k, ZapiszRozliczenieKosztow(rok=2026, memorialowe=False))
    assert usluga_koszt.rozliczenie_memorialowe(k, 2027) is False


# Przypadek z uwagi: koszt 3650 z 1.07.2026, okres do 30.06.2027. Odpowiedź za rok poniesienia (uproszczone) obowiązuje
# dla całego kosztu, więc odpowiedź za 2027 (memorialowe) nie tworzy drugiej części ani nie zmienia pierwszej.
# Podstawa: art. 22 ust. 4 PIT, koszt potrąca się tylko w roku poniesienia. Ust. 5c dzieli go proporcjonalnie do długości okresu
# tylko przy rozliczeniu memoriałowym, gdy nie da się ustalić, która część dotyczy którego roku.
def test_koszt_okresu_uzywa_odpowiedzi_z_roku_poniesienia(k: Kontekst) -> None:
    usluga_koszt.zapisz_rozliczenie_kosztow(k, ZapiszRozliczenieKosztow(rok=2026, memorialowe=False))
    usluga_koszt.zapisz_rozliczenie_kosztow(k, ZapiszRozliczenieKosztow(rok=2027, memorialowe=True))
    dane = _dane(RodzajKosztu.POSREDNI, kwota="3650", okres=OKRES_2026_2027, memorialowe=None)
    czesci = usluga_koszt.czesci_kosztu(k, dane, date(2026, 7, 1))
    assert czesci == (CzescKosztu(czesc=1, data=date(2026, 7, 1), kwota=Decimal("3650")),)


# Dostępność operacji: w KPiR liczy się, w księgach rachunkowych nie dotyczy.
def test_dostepnosc_tylko_przy_kpir(k: Kontekst) -> None:
    assert usluga_koszt.dostepnosc(k, DZIEN).stan is Stan.LICZY
    wynik = usluga_koszt.dostepnosc(_z_cechami(k, JDG_KSIEGI), DZIEN)
    assert wynik.stan is Stan.NIE_DOTYCZY
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == KOD_NIE_KPIR
