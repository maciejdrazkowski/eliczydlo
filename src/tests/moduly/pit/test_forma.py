"""Forma opodatkowania: skala, liniowy albo ryczałt z terminów oświadczeń, z wartościami z przykładów 8-01 do 8-18."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import dostepnosc, usluga_forma
from eliczydlo.moduly.pit.dane_forma import DaneFormy, FormaPit, Oswiadczenie, RodzajOswiadczenia, ZrodloDochodu
from eliczydlo.moduly.pit.reguly import KODY_ODMOW
from eliczydlo.moduly.pit.reguly_forma import FORMA_OPODATKOWANIA
from eliczydlo.moduly.pit.usluga_forma import ZapiszOswiadczenieFormy
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

LINIOWY = RodzajOswiadczenia.LINIOWY
REZ_LINIOWEGO = RodzajOswiadczenia.REZYGNACJA_Z_LINIOWEGO
RYCZALT = RodzajOswiadczenia.RYCZALT
REZ_RYCZALTU = RodzajOswiadczenia.REZYGNACJA_Z_RYCZALTU

JDG_KPIR_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
JDG_KPIR_LINIOWY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
SPOLKA_ZOO_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: Przepisy) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "pit_forma.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=przepisy)
    conn.close()


def _firma(cechy: Cechy, od: date = date(2025, 1, 1)) -> Firma:
    return Firma(
        id="firma-forma",
        nazwa="Firma do formy",
        okresy=(OkresCech(okno=Okno(od=od, do=None), cechy=cechy),),
    )


def _dane(
    *,
    rok: int = 2026,
    poprzednia: FormaPit | None = None,
    przychod: date | None = None,
    oswiadczenia: tuple[Oswiadczenie, ...] = (),
    usluga: date | None = None,
    zrodlo: ZrodloDochodu = ZrodloDochodu.DZIALALNOSC,
) -> DaneFormy:
    return DaneFormy(
        rok=rok,
        zrodlo=zrodlo,
        forma_poprzedniego_roku=poprzednia,
        pierwszy_przychod=przychod,
        oswiadczenia=oswiadczenia,
        usluga_dla_pracodawcy=usluga,
    )


def _o(rodzaj: RodzajOswiadczenia, zlozono: date) -> Oswiadczenie:
    return Oswiadczenie(rodzaj=rodzaj, zlozono=zlozono)


def _licz(przepisy: Przepisy, dane: DaneFormy, cechy: Cechy = JDG_KPIR_SKALA) -> Obliczenie:
    return policz(FORMA_OPODATKOWANIA, dane, cechy=cechy, na_dzien=date(dane.rok, 12, 31), przepisy=przepisy)


def _forma(o: Obliczenie) -> str:
    return str(o.ustalenie("forma").wartosc)


def _spoznione(o: Obliczenie) -> bool:
    return o.ustalenie("spoznione").wartosc is True


def _utrata(o: Obliczenie) -> bool:
    return o.ustalenie("utrata_liniowego").wartosc is True


# 8-01: pierwszy rok bez oświadczeń, przychód 15.01 to skala.
def test_przyklad_8_01_pierwszy_rok_bez_oswiadczen(przepisy: Przepisy) -> None:
    o = _licz(przepisy, _dane(przychod=date(2026, 1, 15)))
    assert _forma(o) == "SKALA"
    assert o.ustalenie("termin").wartosc == date(2026, 2, 20)


# 8-16: przychód 15.01, liniowy 19.02 to liniowy.
def test_przyklad_8_16_liniowy_przed_terminem(przepisy: Przepisy) -> None:
    o = _licz(przepisy, _dane(przychod=date(2026, 1, 15), oswiadczenia=(_o(LINIOWY, date(2026, 2, 19)),)))
    assert _forma(o) == "LINIOWY"
    assert not _spoznione(o)


# 8-02: liniowy w dniu terminu 20.02 jest w terminie.
def test_przyklad_8_02_liniowy_w_dniu_terminu(przepisy: Przepisy) -> None:
    o = _licz(przepisy, _dane(przychod=date(2026, 1, 15), oswiadczenia=(_o(LINIOWY, date(2026, 2, 20)),)))
    assert _forma(o) == "LINIOWY"
    assert o.ustalenie("termin.0").wartosc == date(2026, 2, 20)


# 8-03: liniowy 21.02 po terminie 20.02 zostawia skalę i ustalenie spoznione.
def test_przyklad_8_03_liniowy_po_terminie(przepisy: Przepisy) -> None:
    o = _licz(przepisy, _dane(przychod=date(2026, 1, 15), oswiadczenia=(_o(LINIOWY, date(2026, 2, 21)),)))
    assert _forma(o) == "SKALA"
    assert _spoznione(o)


# 8-04: termin 20.06.2026 to sobota, więc przesuwa się na poniedziałek 22.06; liniowy 22.06 jest w terminie.
def test_przyklad_8_04_termin_w_sobote_przesuwa_sie(przepisy: Przepisy) -> None:
    o = _licz(przepisy, _dane(przychod=date(2026, 5, 5), oswiadczenia=(_o(LINIOWY, date(2026, 6, 22)),)))
    assert o.ustalenie("termin").wartosc == date(2026, 6, 22)
    assert _forma(o) == "LINIOWY"


# 8-05: ten sam przychód, liniowy 23.06 jest po terminie, więc skala.
def test_przyklad_8_05_po_przesunietym_terminie(przepisy: Przepisy) -> None:
    o = _licz(przepisy, _dane(przychod=date(2026, 5, 5), oswiadczenia=(_o(LINIOWY, date(2026, 6, 23)),)))
    assert _forma(o) == "SKALA"
    assert _spoznione(o)


# 8-06: pierwszy przychód 10.12 ma termin do końca roku, więc liniowy 31.12 jest w terminie.
def test_przyklad_8_06_grudzien_termin_koniec_roku(przepisy: Przepisy) -> None:
    o = _licz(przepisy, _dane(przychod=date(2026, 12, 10), oswiadczenia=(_o(LINIOWY, date(2026, 12, 31)),)))
    assert o.ustalenie("termin").wartosc == date(2026, 12, 31)
    assert _forma(o) == "LINIOWY"


# 8-07: w 2025 liniowy i bez oświadczeń w 2026 forma dalej jest liniowa.
def test_przyklad_8_07_forma_poprzedniego_roku_bez_oswiadczen(przepisy: Przepisy) -> None:
    assert _forma(_licz(przepisy, _dane(poprzednia=FormaPit.LINIOWY))) == "LINIOWY"


# 8-08: z liniowego w 2025 rezygnacja 20.02 w terminie wraca do skali.
def test_przyklad_8_08_rezygnacja_z_liniowego(przepisy: Przepisy) -> None:
    o = _licz(
        przepisy,
        _dane(poprzednia=FormaPit.LINIOWY, przychod=date(2026, 1, 15), oswiadczenia=(_o(REZ_LINIOWEGO, date(2026, 2, 20)),)),
    )
    assert _forma(o) == "SKALA"


# 8-09: działy specjalne z liniowym 31.12 przy przychodzie 10.12 działają tak samo jak działalność.
def test_przyklad_8_09_dzialy_specjalne_liniowy(przepisy: Przepisy) -> None:
    o = _licz(
        przepisy,
        _dane(
            przychod=date(2026, 12, 10),
            oswiadczenia=(_o(LINIOWY, date(2026, 12, 31)),),
            zrodlo=ZrodloDochodu.DZIALY_SPECJALNE,
        ),
    )
    assert _forma(o) == "LINIOWY"


# 8-10: liniowy w 2025 i przychód od pracodawcy 5.03 daje skalę od 1.01 i utratę liniowego.
def test_przyklad_8_10_utrata_liniowego_od_pracodawcy(przepisy: Przepisy) -> None:
    o = _licz(przepisy, _dane(poprzednia=FormaPit.LINIOWY, przychod=date(2026, 3, 5), usluga=date(2026, 3, 5)))
    assert _forma(o) == "SKALA"
    assert _utrata(o)


# 8-11: ryczałt złożony 20.02 przy przychodzie 15.01 to ryczałt, a termin to ryczalt.oswiadczenie.
def test_przyklad_8_11_ryczalt_w_terminie(przepisy: Przepisy) -> None:
    o = _licz(
        przepisy,
        _dane(przychod=date(2026, 1, 15), oswiadczenia=(_o(RYCZALT, date(2026, 2, 20)),)),
        cechy=JDG_RYCZALT,
    )
    assert _forma(o) == "RYCZALT"
    assert o.ustalenie("termin.0").wartosc == date(2026, 2, 20)


# 8-12: bez przychodu każde oświadczenie jest w terminie, więc liniowy 1.09 działa i nie ma terminu.
def test_przyklad_8_12_bez_przychodu_nie_ma_terminu(przepisy: Przepisy) -> None:
    o = _licz(przepisy, _dane(oswiadczenia=(_o(LINIOWY, date(2026, 9, 1)),)))
    assert _forma(o) == "LINIOWY"
    assert not any(ustalenie.klucz == "termin" for ustalenie in o.ustalenia)


# 8-13: działy specjalne z ryczałtem to odmowa z kodem pit.dzialy_bez_ryczaltu.
def test_przyklad_8_13_dzialy_specjalne_ryczalt_odmowa(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(
            przepisy,
            _dane(
                przychod=date(2026, 1, 15),
                oswiadczenia=(_o(RYCZALT, date(2026, 2, 20)),),
                zrodlo=ZrodloDochodu.DZIALY_SPECJALNE,
            ),
            cechy=JDG_RYCZALT,
        )
    assert blad.value.kod == "pit.dzialy_bez_ryczaltu"
    assert blad.value.pole == "oswiadczenia"
    assert blad.value.co_dalej == "Wybierz skalę albo podatek liniowy."


# 8-15: w 2025 ryczałt, przychód 15.01, rezygnacja z ryczałtu 20.02 to skala.
def test_przyklad_8_15_rezygnacja_z_ryczaltu(przepisy: Przepisy) -> None:
    o = _licz(
        przepisy,
        _dane(
            poprzednia=FormaPit.RYCZALT,
            przychod=date(2026, 1, 15),
            oswiadczenia=(_o(REZ_RYCZALTU, date(2026, 2, 20)),),
        ),
        cechy=JDG_RYCZALT,
    )
    assert _forma(o) == "SKALA"


# Rezygnacja z jednej formy nie kasuje wyboru innej: ryczałt, potem liniowy i rezygnacja z ryczałtu daje liniowy.
def test_rezygnacja_z_ryczaltu_nie_kasuje_liniowego(przepisy: Przepisy) -> None:
    o = _licz(
        przepisy,
        _dane(
            poprzednia=FormaPit.RYCZALT,
            przychod=date(2026, 1, 10),
            oswiadczenia=(_o(RYCZALT, date(2026, 1, 10)), _o(LINIOWY, date(2026, 1, 15)), _o(REZ_RYCZALTU, date(2026, 1, 20))),
        ),
        cechy=JDG_RYCZALT,
    )
    assert _forma(o) == "LINIOWY"


# Rezygnacja z liniowego po ryczałcie nie kasuje ryczałtu.
def test_rezygnacja_z_liniowego_nie_kasuje_ryczaltu(przepisy: Przepisy) -> None:
    o = _licz(
        przepisy,
        _dane(
            poprzednia=FormaPit.LINIOWY,
            przychod=date(2026, 1, 10),
            oswiadczenia=(_o(RYCZALT, date(2026, 1, 10)), _o(REZ_LINIOWEGO, date(2026, 1, 15))),
        ),
        cechy=JDG_RYCZALT,
    )
    assert _forma(o) == "RYCZALT"


# 8-17 (część reguły): przychód 15.01, liniowy 20.02 daje liniowy i termin 20.02.2026.
def test_przyklad_8_17_regula_liniowy_i_termin(przepisy: Przepisy) -> None:
    o = _licz(przepisy, _dane(przychod=date(2026, 1, 15), oswiadczenia=(_o(LINIOWY, date(2026, 2, 20)),)))
    assert _forma(o) == "LINIOWY"
    assert o.ustalenie("termin").wartosc == date(2026, 2, 20)


# 8-18 (część reguły): utrata z 5.03.2026 przy liniowym w 2025 daje skalę i utratę.
def test_przyklad_8_18_regula_utraty(przepisy: Przepisy) -> None:
    o = _licz(przepisy, _dane(poprzednia=FormaPit.LINIOWY, usluga=date(2026, 3, 5)))
    assert _forma(o) == "SKALA"
    assert _utrata(o)


# Pokrycie: wszystkie wartości trzech enumów i oba terminy z przykładów.
def test_wartosci_enumow_formy() -> None:
    assert [m.name for m in ZrodloDochodu] == ["DZIALALNOSC", "DZIALY_SPECJALNE"]
    assert [m.value for m in RodzajOswiadczenia] == ["liniowy", "rezygnacja_z_liniowego", "ryczalt", "rezygnacja_z_ryczaltu"]
    assert [m.name for m in FormaPit] == ["SKALA", "LINIOWY", "RYCZALT"]


def test_kod_odmowy_jest_w_zbiorze_pit() -> None:
    assert "pit.dzialy_bez_ryczaltu" in KODY_ODMOW


# Usługa: zapis oświadczenia i odczyt formy roku z bazy, z przychodem z ksiąg podanym przez test.
def test_usluga_zapis_i_odczyt_liniowego(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    k = replace(k, firma=_firma(JDG_KPIR_LINIOWY, od=date(2026, 1, 1)))
    monkeypatch.setattr(usluga_forma, "_pierwszy_przychod", lambda _k, _rok, _cechy: date(2026, 1, 15))
    wynik = usluga_forma.zapisz_oswiadczenie_formy(
        k, ZapiszOswiadczenieFormy(rok=2026, rodzaj=LINIOWY, zlozono=date(2026, 2, 20), wspolnik_id=None)
    )
    assert wynik.forma == "LINIOWY"
    assert wynik.powod_braku is None
    o = usluga_forma.forma_roku(k, 2026)
    assert _forma(o) == "LINIOWY"
    assert o.ustalenie("termin").wartosc == date(2026, 2, 20)


# Przypadek z uwagi r032: oświadczenie dobre, ale przychodu z ksiąg program jeszcze nie zna.
# Oświadczenie zostaje zapisane, a wynik mówi, że formy nie policzono, z powodem.
def test_zapis_bez_policzenia_formy_zostaje_z_powodem(k: Kontekst) -> None:
    k = replace(k, firma=_firma(JDG_KPIR_LINIOWY, od=date(2026, 1, 1)))
    wynik = usluga_forma.zapisz_oswiadczenie_formy(
        k, ZapiszOswiadczenieFormy(rok=2026, rodzaj=LINIOWY, zlozono=date(2026, 2, 20), wspolnik_id=None)
    )
    assert wynik.forma is None
    assert wynik.powod_braku == "Program nie zna jeszcze pierwszego przychodu z tej księgi według dni."
    assert len(usluga_zapisy.oswiadczenia(k, "pit.forma", Okres.rok(2026))) == 1


# Przypadek z uwagi r032: błędne oświadczenia odmawiają przed zapisem, bo inaczej wpis zapisałby się bez wspólnika albo bez reguły roku.
def test_bledne_oswiadczenie_odmawia_przed_zapisem(k: Kontekst) -> None:
    k_2025 = replace(k, firma=_firma(JDG_KPIR_LINIOWY, od=date(2025, 1, 1)))
    with pytest.raises(Odmowa) as blad:
        usluga_forma.zapisz_oswiadczenie_formy(
            k_2025, ZapiszOswiadczenieFormy(rok=2025, rodzaj=LINIOWY, zlozono=date(2025, 2, 20), wspolnik_id=None)
        )
    assert blad.value.kod == "pit.forma_rok_bez_reguly"
    k_spolka = replace(k, firma=_firma(SPOLKA_CYWILNA, od=date(2026, 1, 1)))
    with pytest.raises(Odmowa) as blad:
        usluga_forma.zapisz_oswiadczenie_formy(
            k_spolka, ZapiszOswiadczenieFormy(rok=2026, rodzaj=LINIOWY, zlozono=date(2026, 1, 15), wspolnik_id=None)
        )
    assert blad.value.kod == "pit.forma_brak_wspolnika"
    assert blad.value.pole == "wspolnik_id"
    assert usluga_zapisy.oswiadczenia(k_spolka, "pit.forma", Okres.rok(2026)) == ()


def test_usluga_utrata_liniowego_z_bazy(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    # Liniowy w 2025 i 2026, a utrata z bazy z 5.03.2026, czyli 8-18 przez zapisane oświadczenie.
    k = replace(k, firma=_firma(JDG_KPIR_LINIOWY))
    monkeypatch.setattr(usluga_forma, "_pierwszy_przychod", lambda _k, _rok, _cechy: date(2026, 1, 15))
    usluga_zapisy.zapisz_oswiadczenie(
        k, "pit.utrata_liniowego", "2026", Okres.rok(2026), "2026-03-05", date(2026, 3, 5), None
    )
    o = usluga_forma.forma_roku(k, 2026)
    assert _forma(o) == "SKALA"
    assert _utrata(o)


# Dostępność: liczy się skala, liniowy i spółka cywilna, reszta ma odmowę z kodem.
def test_dostepnosc_formy_spolka_cywilna_liczy(k: Kontekst) -> None:
    k = replace(k, firma=_firma(SPOLKA_CYWILNA, od=date(2026, 1, 1)))
    assert dostepnosc.dostepnosc_formy(k, date(2026, 12, 31)).stan is Stan.LICZY


def test_dostepnosc_zaliczek_ryczalt_nie_dotyczy(k: Kontekst) -> None:
    k = replace(k, firma=_firma(JDG_RYCZALT, od=date(2026, 1, 1)))
    wynik = dostepnosc.dostepnosc_zaliczek(k, date(2026, 12, 31))
    assert wynik.stan is Stan.NIE_DOTYCZY
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "pit.przy_ryczalcie"


def test_dostepnosc_formy_spolka_zoo_podatnik_nie_osoba(k: Kontekst) -> None:
    k = replace(k, firma=_firma(SPOLKA_ZOO_CIT, od=date(2026, 1, 1)))
    wynik = dostepnosc.dostepnosc_formy(k, date(2026, 12, 31))
    assert wynik.stan is Stan.NIE_DOTYCZY
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "pit.podatnik_nie_osoba"

