"""Testy `scripts/akty_eli.py zmiany` bez sieci: odpowiedzi ELI podstawia słownik.

Każdy test dostaje własny wykaz `akty.toml` w katalogu tymczasowym i własne odpowiedzi API.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from datetime import date
from pathlib import Path

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import akty_eli  # noqa: E402

OD = date(2026, 12, 15)
DZIS = date(2027, 1, 1)
BAZA = akty_eli.ADRES_API_ELI


class Serwer:
    """Odpowiedzi ELI po adresie. Zapisuje kolejność pauz i zapytań, żeby sprawdzić odstęp."""

    def __init__(self, odpowiedzi: Mapping[str, object]) -> None:
        self.odpowiedzi = dict(odpowiedzi)
        self.zdarzenia: list[str] = []

    def pobierz(self, adres: str) -> object:
        self.zdarzenia.append(adres)
        return self.odpowiedzi[adres]

    def pauza(self, sekundy: float) -> None:
        self.zdarzenia.append(f"pauza {sekundy}")

    def zapytania(self) -> list[str]:
        return [z for z in self.zdarzenia if not z.startswith("pauza")]


def _meta(eli: str, tytul: str, ogloszono: str) -> dict[str, object]:
    pub, rok, poz = eli.split("/")
    return {"publisher": pub, "year": int(rok), "pos": int(poz), "title": tytul, "promulgation": ogloszono}


def _odnosnik(eli: str, ogloszono: str, dzien_api: str | None = None) -> dict[str, object]:
    wpis: dict[str, object] = {"act": _meta(eli, "Akt zmieniający", ogloszono)}
    if dzien_api is not None:
        wpis["date"] = dzien_api
    return wpis


def _akty_toml(tmp_path: Path, eli: list[str]) -> Path:
    linie: list[str] = []
    for e in eli:
        linie += ["[[akt]]", f'eli = "{e}"', ""]
    plik = tmp_path / "akty.toml"
    plik.write_text("\n".join(linie), encoding="utf-8")
    return plik


def _dziennik(pub: str, pozycje: list[dict[str, object]], liczba: int | None = None) -> dict[str, object]:
    return {"count": len(pozycje) if liczba is None else liczba, "items": pozycje}


def _odpowiedzi_aktu(
    eli: str, tytul: str, ogloszono: str, zmieniajace: list[dict[str, object]], dzienniki: dict[str, object]
) -> dict[str, object]:
    baza = f"{BAZA}/{eli}"
    odp: dict[str, object] = {
        baza: _meta(eli, tytul, ogloszono),
        f"{baza}/references": {"Akty zmieniające": zmieniajace},
    }
    odp.update(dzienniki)
    return odp


@pytest.fixture(autouse=True)
def _bez_startowych(monkeypatch: pytest.MonkeyPatch) -> None:
    # Punkty startowe mają własny test; tu każdy bieg dostaje pusty zestaw, żeby odpowiedzi były czytelne.
    monkeypatch.setattr(akty_eli, "PUNKTY_STARTOWE", ())


def _pusty_dziennik() -> dict[str, object]:
    # OD 2026-12-15 i DZIS 2027-01-01: `zmiany` czyta listy roczne 2026 i 2027 obu dzienników.
    return {
        f"{BAZA}/{pub}/{rok}": _dziennik(pub, [])
        for pub in ("DU", "MP")
        for rok in (2026, 2027)
    }


def test_akt_bez_zmieniajacych_po_dniu_jest_bez_zmian(tmp_path: Path) -> None:
    eli = "DU/2020/1"
    serwer = Serwer(
        _odpowiedzi_aktu(eli, "Ustawa testowa", "2019-05-01", [_odnosnik("DU/2026/5", "2026-11-01")], _pusty_dziennik())
    )
    raport = akty_eli.zmiany(
        OD, akty=_akty_toml(tmp_path, [eli]), dzisiaj=DZIS, pobierz=serwer.pobierz, pauza=serwer.pauza
    )
    assert raport.akty[0].wynik == "bez zmian"
    assert raport.akty[0].zmieniajace == ()


def test_zmieniajacy_ogloszony_w_dniu_od_jest_do_odczytu(tmp_path: Path) -> None:
    eli = "DU/2020/1"
    serwer = Serwer(
        _odpowiedzi_aktu(
            eli,
            "Ustawa testowa",
            "2019-05-01",
            [_odnosnik("DU/2026/9", "2026-12-15", "2027-01-02")],
            _pusty_dziennik(),
        )
    )
    raport = akty_eli.zmiany(
        OD, akty=_akty_toml(tmp_path, [eli]), dzisiaj=DZIS, pobierz=serwer.pobierz, pauza=serwer.pauza
    )
    wynik = raport.akty[0]
    assert wynik.wynik == "zmieniony"
    assert [z.akt.eli for z in wynik.zmieniajace] == ["DU/2026/9"]
    # Dzień z API to podpowiedź, nie dzień stosowania z przepisu.
    assert wynik.zmieniajace[0].od_wg_api == date(2027, 1, 2)


def test_zmieniajacy_sprzed_dnia_od_jest_pomijany(tmp_path: Path) -> None:
    eli = "DU/2020/1"
    serwer = Serwer(
        _odpowiedzi_aktu(
            eli,
            "Ustawa testowa",
            "2019-05-01",
            [_odnosnik("DU/2026/8", "2026-12-14")],
            _pusty_dziennik(),
        )
    )
    raport = akty_eli.zmiany(
        OD, akty=_akty_toml(tmp_path, [eli]), dzisiaj=DZIS, pobierz=serwer.pobierz, pauza=serwer.pauza
    )
    assert raport.akty[0].wynik == "bez zmian"


def test_akt_ogloszony_po_dniu_od_jest_do_odczytu_nawet_bez_zmieniajacych(tmp_path: Path) -> None:
    eli = "DU/2026/1695"
    serwer = Serwer(_odpowiedzi_aktu(eli, "Rozporządzenie testowe", "2026-12-15", [], _pusty_dziennik()))
    raport = akty_eli.zmiany(
        OD, akty=_akty_toml(tmp_path, [eli]), dzisiaj=DZIS, pobierz=serwer.pobierz, pauza=serwer.pauza
    )
    assert raport.akty[0].wynik == "zmieniony"


def test_kazde_zapytanie_poprzedza_pauza_dwoch_sekund(tmp_path: Path) -> None:
    eli = "DU/2020/1"
    serwer = Serwer(_odpowiedzi_aktu(eli, "Ustawa testowa", "2019-05-01", [], _pusty_dziennik()))
    akty_eli.zmiany(OD, akty=_akty_toml(tmp_path, [eli]), dzisiaj=DZIS, pobierz=serwer.pobierz, pauza=serwer.pauza)
    # Każde zapytanie stoi bezpośrednio po pauzie, a pauza ma długość z PRZERWA_ZAPYTAN_S.
    for indeks, zdarzenie in enumerate(serwer.zdarzenia):
        if not zdarzenie.startswith("pauza"):
            assert serwer.zdarzenia[indeks - 1] == f"pauza {akty_eli.PRZERWA_ZAPYTAN_S}"
    assert akty_eli.PRZERWA_ZAPYTAN_S == 2.0
    assert len(serwer.zapytania()) == 6  # metadane, odnośniki, dzienniki DU i MP za 2026 i 2027


def test_niepelna_lista_roczna_daje_blad(tmp_path: Path) -> None:
    eli = "DU/2020/1"
    odpowiedzi = _odpowiedzi_aktu(eli, "Ustawa testowa", "2019-05-01", [], _pusty_dziennik())
    odpowiedzi[f"{BAZA}/DU/2026"] = _dziennik("DU", [_meta("DU/2026/3", "Obwieszczenie", "2026-12-20")], liczba=5)
    serwer = Serwer(odpowiedzi)
    with pytest.raises(ValueError, match="DU/2026 nie jest pełna"):
        akty_eli.zmiany(OD, akty=_akty_toml(tmp_path, [eli]), dzisiaj=DZIS, pobierz=serwer.pobierz, pauza=serwer.pauza)


def test_obwieszczenie_z_fraza_bez_wielkosci_liter(tmp_path: Path) -> None:
    eli = "DU/2020/1"
    odpowiedzi = _odpowiedzi_aktu(eli, "Ustawa testowa", "2019-05-01", [], _pusty_dziennik())
    odpowiedzi[f"{BAZA}/DU/2026"] = _dziennik(
        "DU",
        [
            _meta("DU/2026/20", "Obwieszczenie w sprawie STAWKI odsetek za zwłokę", "2026-12-20"),
            _meta("DU/2026/21", "Ustawa o czymś innym", "2026-12-20"),
            _meta("DU/2026/22", "Obwieszczenie w sprawie stawki odsetek", "2026-12-14"),
        ],
    )
    serwer = Serwer(odpowiedzi)
    raport = akty_eli.zmiany(
        OD,
        akty=_akty_toml(tmp_path, [eli]),
        frazy=["stawki odsetek"],
        dzisiaj=DZIS,
        pobierz=serwer.pobierz,
        pauza=serwer.pauza,
    )
    # Pozycja sprzed dnia od nie wchodzi, a tytuł pasuje bez względu na wielkość liter.
    assert [p.eli for p in raport.obwieszczenia] == ["DU/2026/20"]


def test_wiersz_zmiany_ma_osiem_pol_i_daty_iso(tmp_path: Path) -> None:
    eli = "DU/2020/1"
    serwer = Serwer(
        _odpowiedzi_aktu(
            eli,
            "Ustawa testowa",
            "2019-05-01",
            [_odnosnik("DU/2026/9", "2026-12-15", "2027-01-02")],
            _pusty_dziennik(),
        )
    )
    raport = akty_eli.zmiany(
        OD, akty=_akty_toml(tmp_path, [eli]), dzisiaj=DZIS, pobierz=serwer.pobierz, pauza=serwer.pauza
    )
    zmiany = [w for w in akty_eli.wiersze_zmian(raport) if w[0] == "zmiana"]
    assert len(zmiany) == 1
    assert zmiany[0][1:7] == ("DU/2020/1", "Ustawa testowa", "zmieniony", "DU/2026/9", "2026-12-15", "2027-01-02")
    assert all(len(w) == 8 for w in akty_eli.wiersze_zmian(raport))
