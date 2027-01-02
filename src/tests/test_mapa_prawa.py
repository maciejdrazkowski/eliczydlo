"""Testy `scripts/mapa_prawa.py` na fikcyjnych danych w katalogu tymczasowym.

Każdy test buduje własny pakiet w `tmp_path`: `moduly/`, `przepisy/` i plik `mapa_pominiete.toml`. Karty i sposoby
doradcy podmienia się na puste albo na podane w teście, żeby wynik zależał tylko od tego, co test zapisał.
Jedyny test, który czyta prawdziwy pakiet, to kontrola całego repozytorium.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import mapa_prawa  # noqa: E402
from eliczydlo.moduly.doradca.dane_karty import Pewnosc, PodstawaKarty  # noqa: E402
from eliczydlo.moduly.doradca.dane_sposoby import Werdykt  # noqa: E402
from eliczydlo.silnik.podstawa import Podstawa  # noqa: E402
from mapa_prawa import Miejsce, RodzajMiejsca  # noqa: E402

PIT = "DU/1991/350"
VAT = "DU/2004/535"

AKTY = """
[[akt]]
eli = "DU/1991/350"

[[akt]]
eli = "DU/2004/535"
"""

# Dane fikcyjne. `pit.skala` czyta art. 27 ust. 1, a art. 27b ma osobne miejsce.
FAKTY_PIT = """
[[fakt]]
klucz = "pit.skala"

[[fakt.wersja]]
od = 2026-01-01

[[fakt.wersja.podstawy]]
eli = "DU/1991/350"
jednostka = "art. 27 ust. 1"

[[fakt]]
klucz = "pit.ograniczenie"

[[fakt.wersja]]
od = 2026-01-01

[[fakt.wersja.podstawy]]
eli = "DU/1991/350"
jednostka = "art. 27b ust. 1"
"""

FAKT_LIMIT = """
[[fakt]]
klucz = "pit.ekspansja_limit"

[[fakt.wersja]]
od = 2026-01-01

[[fakt.wersja.podstawy]]
eli = "DU/1991/350"
jednostka = "art. 26gb ust. 1"
"""


def _zapisz(katalog: Path, wzgledna: str, tresc: str) -> None:
    plik = katalog / wzgledna
    plik.parent.mkdir(parents=True, exist_ok=True)
    plik.write_text(tresc, encoding="utf-8")


def _mapa(katalog: Path, tresc: str = "") -> Path:
    plik = katalog / "mapa_pominiete.toml"
    plik.write_text(tresc, encoding="utf-8")
    return plik


def _sprawdz(katalog: Path, mapa: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    kod = mapa_prawa.main(["--sprawdz"], katalog=katalog, pominiete_plik=mapa)
    return kod, capsys.readouterr().out


@pytest.fixture
def swiat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pakiet bez kart i sposobów doradcy: wynik zależy tylko od plików tego testu."""
    _zapisz(tmp_path, "przepisy/akty.toml", AKTY)
    (tmp_path / "przepisy" / "dane").mkdir(parents=True)
    monkeypatch.setattr(mapa_prawa, "karty", SimpleNamespace(katalog=lambda: ()))
    monkeypatch.setattr(mapa_prawa, "sposoby", SimpleNamespace(katalog=lambda: ()))
    return tmp_path


@pytest.mark.parametrize(
    ("jednostka", "numer"),
    [
        ("art. 22 ust. 1", "art. 22"),
        ("§ 18 ust. 1 pkt 1", "§ 18"),
        ("pkt 2", None),
        ("art. 27b ust. 1", "art. 27b"),
    ],
)
def test_numer_jednostki_przykład_8_1(jednostka: str, numer: str | None) -> None:
    assert mapa_prawa.numer_jednostki(jednostka) == numer


def test_art_27_nie_laczy_sie_z_27b_przykład_8_2(swiat: Path) -> None:
    _zapisz(swiat, "przepisy/dane/pit.toml", FAKTY_PIT)
    wszystkie = mapa_prawa.wszystkie_miejsca(swiat)
    assert mapa_prawa.miejsca(PIT, "art. 27", wszystkie) == (
        Miejsce(RodzajMiejsca.WARTOSC, "pit.skala", PIT, "art. 27 ust. 1"),
    )
    assert mapa_prawa.miejsca(PIT, "art. 27b", wszystkie) == (
        Miejsce(RodzajMiejsca.WARTOSC, "pit.ograniczenie", PIT, "art. 27b ust. 1"),
    )


def test_wartosc_i_sposob_w_jednym_artykule_przykład_8_3(
    swiat: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _zapisz(swiat, "przepisy/dane/pit.toml", FAKT_LIMIT)
    sposob = SimpleNamespace(
        kod="G330", podstawy=(PodstawaKarty(podstawa=Podstawa(PIT, "art. 26gb ust. 1"), sha256=()),)
    )
    monkeypatch.setattr(mapa_prawa, "sposoby", SimpleNamespace(katalog=lambda: (sposob,)))
    wszystkie = mapa_prawa.wszystkie_miejsca(swiat)
    assert {m.rodzaj for m in mapa_prawa.miejsca(PIT, "art. 26gb", wszystkie)} == {
        RodzajMiejsca.WARTOSC,
        RodzajMiejsca.SPOSOB,
    }
    assert mapa_prawa.main(["--akt", PIT], katalog=swiat, pominiete_plik=_mapa(swiat)) == 0
    wyjscie = capsys.readouterr().out
    assert "WARTOSC pit.ekspansja_limit" in wyjscie
    assert "SPOSOB G330" in wyjscie


def test_ten_sam_numer_w_innym_akcie_to_brak_wspolnych_miejsc_przykład_8_4(swiat: Path) -> None:
    _zapisz(swiat, "przepisy/dane/pit.toml", FAKT_LIMIT)
    wszystkie = mapa_prawa.wszystkie_miejsca(swiat)
    assert mapa_prawa.miejsca(VAT, "art. 26gb", wszystkie) == ()


def test_ostrzezenie_ma_rodzaj_ostrzezenie_przykład_8_5(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ostrzezenie = SimpleNamespace(podstawy=(PodstawaKarty(podstawa=Podstawa(PIT, "art. 26gb ust. 1"), sha256=()),))
    karta = SimpleNamespace(
        kod="B02",
        najpierw=SimpleNamespace(podstawy=()),
        wyjscia=(),
        poza_skala=(),
        mity=(ostrzezenie,),
    )
    monkeypatch.setattr(mapa_prawa, "karty", SimpleNamespace(katalog=lambda: (karta,)))
    wszystkie = mapa_prawa.wszystkie_miejsca(swiat)
    assert Miejsce(RodzajMiejsca.OSTRZEZENIE, "B02", PIT, "art. 26gb ust. 1") in mapa_prawa.miejsca(
        PIT, "art. 26gb", wszystkie
    )


def test_wzmianka_bez_podstawy_jest_bledem_przykład_8_6(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _zapisz(swiat, "moduly/pit/reguly_x.py", "# Zgodnie z art. 999 kwota jest zerowa.\nX = 1\n")
    kod, wyjscie = _sprawdz(swiat, _mapa(swiat), capsys)
    assert kod == 1
    assert "pit/reguly_x.py:1: art. 999" in wyjscie


def test_pominiete_z_powodem_przepuszcza_wzmianke_przykład_8_7(
    swiat: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _zapisz(swiat, "moduly/pit/reguly_x.py", "# Zgodnie z art. 999 kwota jest zerowa.\nX = 1\n")
    z_powodem = _mapa(
        swiat,
        '[[pominiete]]\nplik = "pit/reguly_x.py"\njednostka = "art. 999"\npowod = "Cytat ze starego przykładu."\n',
    )
    assert _sprawdz(swiat, z_powodem, capsys) == (0, "")
    bez_powodu = _mapa(swiat, '[[pominiete]]\nplik = "pit/reguly_x.py"\njednostka = "art. 999"\npowod = ""\n')
    kod, wyjscie = _sprawdz(swiat, bez_powodu, capsys)
    assert kod == 1
    assert "art. 999 w mapa_pominiete.toml bez powodu" in wyjscie


def test_wykrywa_wpis_wskazujacy_nieistniejaca_jednostke_przykład_8_8(
    swiat: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _zapisz(swiat, "moduly/pit/reguly_x.py", "X = 1\n")
    mapa = _mapa(
        swiat,
        '[[pominiete]]\nplik = "pit/reguly_x.py"\njednostka = "art. 999"\npowod = "Stary przykład."\n'
        '\n[[pominiete]]\nplik = "pit/brak.py"\njednostka = "art. 999"\npowod = "Stary przykład."\n',
    )
    kod, wyjscie = _sprawdz(swiat, mapa, capsys)
    assert kod == 1
    assert "pit/reguly_x.py: art. 999 w mapa_pominiete.toml nie ma już w pliku" in wyjscie
    assert "pit/brak.py: art. 999 w mapa_pominiete.toml nie ma już w pliku" in wyjscie


def test_stala_podstawy_w_tym_samym_module_wystarcza_przykład_8_9(
    swiat: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _zapisz(swiat, "moduly/pit/podstawy.py", 'SKALA = Podstawa("DU/1991/350", "art. 27 ust. 1")\n')
    _zapisz(swiat, "moduly/pit/reguly_x.py", "# Stawka z art. 27 ust. 1.\nX = 1\n")
    assert _sprawdz(swiat, _mapa(swiat), capsys) == (0, "")
    _zapisz(swiat, "moduly/rdzen/reguly_y.py", "# Ta sama stawka z art. 27 ust. 1.\nY = 1\n")
    kod, wyjscie = _sprawdz(swiat, _mapa(swiat), capsys)
    assert kod == 1
    assert "rdzen/reguly_y.py:1: art. 27 nie ma Podstawy w module rdzen" in wyjscie
    assert "pit/reguly_x.py" not in wyjscie


def test_zapis_art_5_i_6_powoluje_tylko_piec_przykład_8_10(
    swiat: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _zapisz(swiat, "moduly/pit/reguly_x.py", "# Zwolnienie z art. 5 i 6 ustawy.\nX = 1\n")
    kod, wyjscie = _sprawdz(swiat, _mapa(swiat), capsys)
    assert kod == 1
    assert "art. 5 nie ma Podstawy" in wyjscie
    assert "art. 6" not in wyjscie


def test_sporne_bez_wyroku_i_z_sygnatura_przykład_8_11(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    karta = SimpleNamespace(
        kod="B01",
        wyjscia=(
            SimpleNamespace(kod="1", pewnosc=Pewnosc.SPORNE, rozstrzygniecia=()),
            SimpleNamespace(kod="2", pewnosc=Pewnosc.PRZEPIS_WPROST, rozstrzygniecia=()),
        ),
    )
    sposoby_probne = (
        SimpleNamespace(kod="C01", werdykt=Werdykt.SPORNE, orzeczenia=(SimpleNamespace(sygnatura="II FSK 12/24"),)),
        SimpleNamespace(kod="C02", werdykt=Werdykt.DZIALA, orzeczenia=()),
        SimpleNamespace(kod="C03", werdykt=Werdykt.SPORNE, orzeczenia=()),
    )
    monkeypatch.setattr(mapa_prawa, "karty", SimpleNamespace(katalog=lambda: (karta,)))
    monkeypatch.setattr(mapa_prawa, "sposoby", SimpleNamespace(katalog=lambda: sposoby_probne))
    assert mapa_prawa.main(["--sporne"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "karta B01, wyjście 1: bez wyroku",
        "sposób C01: II FSK 12/24",
        "sposób C03: bez wyroku",
    ]


def test_cale_repozytorium_przechodzi_kontrole_przykład_8_12() -> None:
    assert mapa_prawa.main(["--sprawdz"]) == 0


def test_sposob_z_pustym_sha256_daje_podstawe_bez_bledu_przykład_8_13(
    swiat: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sposob = SimpleNamespace(
        kod="C09", podstawy=(PodstawaKarty(podstawa=Podstawa(PIT, "art. 26gb ust. 1"), sha256=()),)
    )
    monkeypatch.setattr(mapa_prawa, "sposoby", SimpleNamespace(katalog=lambda: (sposob,)))
    assert ("SPOSOB C09", Podstawa(PIT, "art. 26gb ust. 1")) in mapa_prawa.podstawy_doradcy()
    assert mapa_prawa.bledy_miejsc(mapa_prawa.wszystkie_miejsca(swiat), mapa_prawa.wykaz_eli(swiat)) == ()


def test_pusty_katalog_doradcy_daje_pusta_mape(swiat: Path) -> None:
    assert mapa_prawa.podstawy_doradcy() == ()
    assert mapa_prawa.wszystkie_miejsca(swiat) == ()


def test_wykrywa_wpis_mapy_bez_aktu() -> None:
    wpis = Miejsce(RodzajMiejsca.SPOSOB, "C01", "DU/1999/1", "art. 5")
    problemy = mapa_prawa.bledy_miejsc((wpis,), frozenset({PIT, VAT}))
    assert len(problemy) == 1
    assert "DU/1999/1" in problemy[0]
