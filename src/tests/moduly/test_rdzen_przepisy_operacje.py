"""Operacje przepisów modułu rdzen: wpis w rejestrze i wykonanie przez odczyt na prawdziwej bazie w katalogu tymczasowym.

Przepisy są z repozytorium, a firmę podstawiam, bo tabela firm nie jest tu przedmiotem testu.
Operacje tylko do odczytu idą przez `odczytaj`, bo `wykonaj` odmawia odczytu.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import cast
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.rdzen.przepisy import BrakiRoku, PokazPrzepis, WynikBrakow, WynikPrzepisu
from eliczydlo.operacje import srodowisko
from eliczydlo.operacje.deklaracja import Operacja, WynikKarta
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import Zlecenie, odczytaj, wykonaj
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Okno, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Podstawa
from tests.atrapy.porty import atrapy_portow
from eliczydlo.silnik.zegar import Zegar

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
ID = "a" * 32
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.CLI)
GDZIE_SZUKAC_PLACY = "rozporządzenie Rady Ministrów o minimalnym wynagrodzeniu na dany rok"
PODSTAWA_STAWKI = Podstawa(eli="DU/1991/350", jednostka="art. 30c ust. 1")
FIRMA = Firma(
    id="1",
    nazwa="Firma testowa",
    okresy=(
        OkresCech(
            okno=Okno(od=date(2026, 1, 1), do=None),
            cechy=Cechy(
                forma=Forma.JDG,
                ksiega=Ksiega.KPIR,
                opodatkowanie=Opodatkowanie.SKALA,
                vat=StatusVat.ZWOLNIONY,
            ),
        ),
    ),
)

type _OpPokaz = Operacja[PokazPrzepis, WynikPrzepisu, object, object]
type _OpBraki = Operacja[BrakiRoku, WynikBrakow, object, object]


def _op_pokaz() -> _OpPokaz:
    # Rejestr trzyma wszystkie operacje jako jeden typ, a ta funkcja zwraca już typ tej operacji.
    return cast("_OpPokaz", REJESTR.operacja("rdzen.przepis_pokaz"))


def _op_braki() -> _OpBraki:
    return cast("_OpBraki", REJESTR.operacja("rdzen.przepisy_braki"))


def _pokaz(klucz: str | None, eli: str | None, jednostka: str | None, dzien: date) -> PokazPrzepis:
    return PokazPrzepis(klucz=klucz, eli=eli, jednostka=jednostka, dzien=dzien)


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    plik = tmp_path / "config.toml"
    plik.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    monkeypatch.setattr(srodowisko, "wczytaj_firme", lambda conn: FIRMA)
    conn = otworz(baza_firmy(plik))
    try:
        migruj(conn, teraz=CHWILA)
    finally:
        conn.close()
    return plik


@pytest.fixture
def sr(tmp_path: Path) -> Srodowisko:
    return Srodowisko(
        rejestr=REJESTR,
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: atrapy_portow(),
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )


def test_obie_operacje_przepisow_sa_w_rejestrze() -> None:
    assert REJESTR.operacja("rdzen.przepis_pokaz").klucz == "rdzen.przepis_pokaz"
    assert REJESTR.operacja("rdzen.przepisy_braki").klucz == "rdzen.przepisy_braki"


def test_pokaz_przepisu_wykonuje_sie_przez_odczyt(sr: Srodowisko, config: Path) -> None:
    wynik = odczytaj(sr, config, WYKONAWCA, _op_pokaz(), _pokaz("pit.liniowy_stawka", None, None, date(2026, 12, 31)))
    assert isinstance(wynik, WynikPrzepisu)
    assert wynik.odmowa is None
    assert [wartosc.wartosc for wartosc in wynik.wartosci] == [Decimal("0.19")]
    assert PODSTAWA_STAWKI in wynik.wartosci[0].podstawy


def test_zdanie_pokazu_mowi_wartosc_podstawe_i_stan_prawny(sr: Srodowisko, config: Path) -> None:
    op = _op_pokaz()
    wynik = odczytaj(sr, config, WYKONAWCA, op, _pokaz("pit.liniowy_stawka", None, None, date(2026, 12, 31)))
    assert isinstance(op.wynik, WynikKarta)
    zdanie = op.wynik.zdanie(wynik)
    assert "Wartość 19 % wynika z: art. 30c ust. 1 (DU/1991/350); art. 24 (DU/2003/1956)." in zdanie
    assert f"Stan prawny na {wynik.stan_prawny:%d.%m.%Y}." in zdanie


def test_brzmienie_idzie_do_osobnego_pola_nie_do_zdania(sr: Srodowisko, config: Path) -> None:
    op = _op_pokaz()
    wynik = odczytaj(sr, config, WYKONAWCA, op, _pokaz("pit.liniowy_stawka", None, None, date(2026, 12, 31)))
    assert isinstance(op.wynik, WynikKarta)
    assert [kolumna.nazwa for kolumna in op.wynik.pola] == ["brzmienie"]
    assert "1. Podatek dochodowy" in wynik.brzmienie
    assert "19 %" in wynik.brzmienie
    assert wynik.brzmienie not in op.wynik.zdanie(wynik)


def test_zdanie_odmowy_niesie_ostatnia_znana_podstawe_i_gdzie_szukac(sr: Srodowisko, config: Path) -> None:
    op = _op_pokaz()
    wynik = odczytaj(
        sr, config, WYKONAWCA, op, _pokaz("rdzen.minimalne_wynagrodzenie", None, None, date(2028, 1, 1))
    )
    assert isinstance(op.wynik, WynikKarta)
    zdanie = op.wynik.zdanie(wynik)
    assert wynik.odmowa is not None
    assert "Ostatnia znana podstawa: " in zdanie
    assert f"{wynik.odmowa.co_dalej}" in zdanie


def test_placa_minimalna_na_2028_wykonuje_sie_jako_odmowa_wartosci(sr: Srodowisko, config: Path) -> None:
    wynik = odczytaj(
        sr, config, WYKONAWCA, _op_pokaz(), _pokaz("rdzen.minimalne_wynagrodzenie", None, None, date(2028, 1, 1))
    )
    assert wynik.wartosci == ()
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "przepisy.brak_wartosci"
    assert wynik.odmowa.co_dalej == GDZIE_SZUKAC_PLACY


def test_nieznany_klucz_w_pokazie_to_odmowa_przepis_nieznany(sr: Srodowisko, config: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        odczytaj(sr, config, WYKONAWCA, _op_pokaz(), _pokaz("rdzen.nie_ma_takiego", None, None, date(2026, 12, 31)))
    assert blad.value.kod == "rdzen.przepis_nieznany"


@pytest.mark.parametrize(
    "polecenie",
    [
        _pokaz("pit.liniowy_stawka", "DU/1991/350", "art. 30c ust. 1", date(2026, 12, 31)),
        _pokaz(None, None, None, date(2026, 12, 31)),
    ],
)
def test_zle_wskazanie_w_pokazie_to_odmowa_wejscia(sr: Srodowisko, config: Path, polecenie: PokazPrzepis) -> None:
    with pytest.raises(Odmowa) as blad:
        odczytaj(sr, config, WYKONAWCA, _op_pokaz(), polecenie)
    assert blad.value.kod == "rdzen.przepis_wejscie"


def test_braki_wykonuja_sie_przez_odczyt(sr: Srodowisko, config: Path) -> None:
    wynik = odczytaj(sr, config, WYKONAWCA, _op_braki(), BrakiRoku(rok=2028))
    assert isinstance(wynik, WynikBrakow)
    assert wynik.rok == 2028
    assert [(b.klucz, b.od, b.gdzie_szukac) for b in wynik.braki if b.klucz == "rdzen.minimalne_wynagrodzenie"] == [
        ("rdzen.minimalne_wynagrodzenie", date(2028, 1, 1), GDZIE_SZUKAC_PLACY)
    ]


def test_zdanie_brakow_podaje_gdzie_szukac(sr: Srodowisko, config: Path) -> None:
    op = _op_braki()
    wynik = odczytaj(sr, config, WYKONAWCA, op, BrakiRoku(rok=2028))
    assert isinstance(op.wynik, WynikKarta)
    assert f"Gdzie szukać: {GDZIE_SZUKAC_PLACY}." in op.wynik.zdanie(wynik)


def test_braki_na_2027_nie_zawieraja_placy_minimalnej(sr: Srodowisko, config: Path) -> None:
    wynik = odczytaj(sr, config, WYKONAWCA, _op_braki(), BrakiRoku(rok=2027))
    assert all(b.klucz != "rdzen.minimalne_wynagrodzenie" for b in wynik.braki)


def test_wykonaj_odmawia_odczytu_wiec_odczyt_idzie_przez_odczytaj(sr: Srodowisko, config: Path) -> None:
    op: _OpPokaz = _op_pokaz()
    zlecenie: Zlecenie[PokazPrzepis, WynikPrzepisu, object, object] = Zlecenie(
        config=config,
        wykonawca=WYKONAWCA,
        op=op,
        dane=_pokaz("pit.liniowy_stawka", None, None, date(2026, 12, 31)),
        id_polecenia=ID,
    )
    with pytest.raises(ValueError):
        wykonaj(sr, zlecenie)
