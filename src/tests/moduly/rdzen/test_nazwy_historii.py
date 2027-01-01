"""Nazwy operacji dla historii: przykłady H1, H2, H3, H5, H19, H20 i pokrycie rejestru oraz dziennika."""

from __future__ import annotations

import ast
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

import pytest

from eliczydlo.moduly import spis
from eliczydlo.moduly.rdzen import nazwy_historii
from eliczydlo.moduly.rdzen.nazwy_historii import (
    PLIK_NAZW,
    OpisOperacji,
    WierszNazwy,
    operacje_do_wyboru,
    opis_operacji,
    wczytaj,
)
from eliczydlo.operacje.rejestr import REJESTR

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import spis_nazw_historii  # noqa: E402

# Liczba wierszy `stara` z pierwszego biegu `--stare` na starym kodzie, policzona z `uslugi/historia.py`.
LICZBA_STARA = 478
POLECENIE = "python3 src/scripts/spis_nazw_historii.py"
NAGLOWEK_TSV = "klucz\tnazwa\tpochodzenie\tnieudana\tzdanie_nieudanej\n"


def _sprawdz_obecnosc(klucze: Iterable[str], wiersze: tuple[WierszNazwy, ...]) -> None:
    """Każdy klucz ma wiersz w pliku. Brak to czerwony test z poleceniem, które uzupełnia operacje z rejestru."""
    znane = {wiersz.klucz for wiersz in wiersze}
    brak = sorted(set(klucze) - znane)
    assert not brak, (
        f"Brak wierszy w {PLIK_NAZW.name} dla: {', '.join(brak)}. "
        f"Operacje z rejestru uzupełnia {POLECENIE}; nazwy wewnętrzne wpisuje krok, który je dodaje."
    )


def _bajty_stara_i_wewnetrzna(dane: bytes) -> list[bytes]:
    return [linia for linia in dane.splitlines(keepends=True) if linia.split(b"\t")[2] in (b"stara", b"wewnetrzna")]


def _operacja_dziennika(wezel: ast.Call) -> ast.expr | None:
    funkcja = wezel.func
    if not (
        isinstance(funkcja, ast.Attribute)
        and funkcja.attr == "zapisz"
        and isinstance(funkcja.value, ast.Name)
        and funkcja.value.id == "dziennik"
    ):
        return None
    if len(wezel.args) > 1:
        return wezel.args[1]
    return next((kw.value for kw in wezel.keywords if kw.arg == "operacja"), None)


def _operacje_zapisywane_do_dziennika() -> set[str]:
    """Literały podane jako operacja do `dziennik.zapisz` w całym `moduly/`."""
    znalezione: set[str] = set()
    for plik in Path(spis.__file__).parent.rglob("*.py"):
        drzewo = ast.parse(plik.read_text(encoding="utf-8"), filename=str(plik))
        for wezel in ast.walk(drzewo):
            if not isinstance(wezel, ast.Call):
                continue
            operacja = _operacja_dziennika(wezel)
            if isinstance(operacja, ast.Constant) and isinstance(operacja.value, str):
                znalezione.add(operacja.value)
    return znalezione


@pytest.fixture
def plik_testowy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    plik = tmp_path / "nazwy.tsv"
    plik.write_text(
        NAGLOWEK_TSV
        + "zebra\tZebra\tnowa\tnie\t\n"
        + "zolw\tŻółw\tnowa\tnie\t\n"
        + "lyzka\tŁyżka\tnowa\tnie\t\n"
        + "arbuz\tArbuz\tnowa\tnie\t\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(nazwy_historii, "PLIK_NAZW", plik)
    nazwy_historii._tabela.cache_clear()
    yield plik
    nazwy_historii._tabela.cache_clear()


def test_h1_zerowa_sprzedaz_potwierdzona_ma_nazwe_z_pliku() -> None:
    assert opis_operacji("zerowa_sprzedaz_vat_potwierdzona") == OpisOperacji(
        "zerowa_sprzedaz_vat_potwierdzona", "Potwierdzono zerową sprzedaż VAT", "nie"
    )


def test_h2_nieznany_klucz_z_sufiksem_nieudana_zostaje_surowy() -> None:
    assert opis_operacji("abc.nieudana") == OpisOperacji("abc.nieudana", "abc.nieudana", "tak")


def test_h3_edeklaracje_wynik_ma_warunek_przyjete_false() -> None:
    # Ocenę konkretnego wpisu (true i brak pola zostają udane) robi usługa historii, tu sprawdzamy warunek w pliku.
    assert opis_operacji("edeklaracje_wynik").nieudana == "pole:przyjete=false"


def test_h5_operacja_bez_wiersza_daje_czerwony_test_z_nazwa_skryptu() -> None:
    with pytest.raises(AssertionError, match="spis_nazw_historii.py"):
        _sprawdz_obecnosc(("rdzen.operacja_bez_wiersza",), wczytaj(PLIK_NAZW))


def test_h19_nieudana_proba_bez_wlasnego_zdania_dostaje_przedrostek() -> None:
    assert opis_operacji("faktura_szkic_zamkniety.nieudana") == OpisOperacji(
        "faktura_szkic_zamkniety.nieudana", "Nieudana próba: Zamknięto szkic faktury", "tak"
    )


def test_h20_zwykly_bieg_bez_starego_kodu_nie_rusza_stara_ani_wewnetrzna(tmp_path: Path) -> None:
    plik = tmp_path / "nazwy_operacji.tsv"
    plik.write_bytes(PLIK_NAZW.read_bytes())
    przed = _bajty_stara_i_wewnetrzna(plik.read_bytes())
    spis_nazw_historii.przelicz(plik, None)
    assert _bajty_stara_i_wewnetrzna(plik.read_bytes()) == przed


def test_kazda_operacja_rejestru_ma_wiersz_nowa_o_tej_samej_nazwie() -> None:
    wiersze = wczytaj(PLIK_NAZW)
    operacje = REJESTR.wszystkie()
    _sprawdz_obecnosc((op.klucz for op in operacje), wiersze)
    nowe = {wiersz.klucz: wiersz for wiersz in wiersze if wiersz.pochodzenie == "nowa"}
    assert set(nowe) == {op.klucz for op in operacje}
    for op in operacje:
        assert nowe[op.klucz].nazwa == op.nazwa


def test_kazda_operacja_zapisywana_do_dziennika_ma_wiersz() -> None:
    _sprawdz_obecnosc(sorted(_operacje_zapisywane_do_dziennika()), wczytaj(PLIK_NAZW))


def test_liczba_wierszy_stara_z_pierwszego_biegu() -> None:
    assert sum(wiersz.pochodzenie == "stara" for wiersz in wczytaj(PLIK_NAZW)) == LICZBA_STARA


def test_stare_wiersze_biora_nazwe_zdanie_i_sufiks_nieudanej(tmp_path: Path) -> None:
    (tmp_path / "uslugi").mkdir()
    (tmp_path / "uslugi" / "historia.py").write_text(
        'OPISY_OPERACJI: dict[str, str] = {\n'
        '    "abc": "Zrobiono abc",\n'
        '    "kolejka_blad": "Błąd kolejki",\n'
        "}\n"
        'OPISY_NIEUDANYCH: dict[str, str] = {\n'
        '    "abc": "Nie udało się abc",\n'
        "}\n",
        encoding="utf-8",
    )
    plik = tmp_path / "nazwy.tsv"
    spis_nazw_historii.przelicz(plik, tmp_path)
    stara = {wiersz.klucz: wiersz for wiersz in wczytaj(plik) if wiersz.pochodzenie == "stara"}
    assert stara["abc"] == WierszNazwy("abc", "Zrobiono abc", "stara", "nie", "Nie udało się abc")
    assert stara["kolejka_blad"] == WierszNazwy("kolejka_blad", "Błąd kolejki", "stara", "tak", "")


def test_drugi_bieg_z_stare_konczy_sie_bledem(tmp_path: Path) -> None:
    (tmp_path / "uslugi").mkdir()
    (tmp_path / "uslugi" / "historia.py").write_text(
        'OPISY_OPERACJI: dict[str, str] = {\n    "abc": "Zrobiono abc",\n}\nOPISY_NIEUDANYCH: dict[str, str] = {}\n',
        encoding="utf-8",
    )
    plik = tmp_path / "nazwy.tsv"
    spis_nazw_historii.przelicz(plik, tmp_path)
    with pytest.raises(ValueError, match="--stare"):
        spis_nazw_historii.przelicz(plik, tmp_path)


def test_operacje_do_wyboru_sa_po_nazwie_po_polsku(plik_testowy: Path) -> None:
    assert operacje_do_wyboru() == (("arbuz", "Arbuz"), ("lyzka", "Łyżka"), ("zebra", "Zebra"), ("zolw", "Żółw"))
