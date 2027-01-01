"""Blokady skryptu `scripts/przenies_zbior.py`: błędy wejścia, odrzucone klucze, ścieżki i wybór losu.

Wszystko działa na fikcyjnych plikach w katalogu tymczasowym. Prawdziwy zbiór leży poza repozytorium.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import przenies_zbior as pz  # noqa: E402
from eliczydlo.przepisy import zbior  # noqa: E402

NAGLOWEK_ZBIORU = (
    "id", "tor", "id_58", "forma", "rodzaj", "opis", "wartosc", "akt_eli", "jednostka",
    "eli_plik_linia", "zmiany_2027", "dowod_kod", "stan_autora", "prawo", "kod",
    "stan_po_weryfikacji", "poprawka_prawo", "poprawka_kod", "weryfikator",
)
NAGLOWEK_LOSOW = "id\tlos\tklucz_albo_funkcja\tkrok\tpowod"
NAGLOWEK_SCIEZEK = "id\tstary_plik\tstara_linia\tnowy_plik\tnowa_linia"
NAGLOWEK_TORU = "id\tcytat_eli\ttekst_jednolity\tokno"
DOMYSLNE = {
    "id": "P2-001",
    "tor": "P2",
    "rodzaj": "LICZBA",
    "wartosc": "30 dni",
    "akt_eli": "DU/2000/100",
    "jednostka": "art. 2 ust. 1",
    "zmiany_2027": "brak zmian w art. 2 ust. 1",
    "prawo": "potwierdzone",
    "poprawka_prawo": "nd",
}


def linia_zbioru(**pola: str) -> str:
    dane = {**DOMYSLNE, **pola}
    return "\t".join(dane.get(kolumna, "") for kolumna in NAGLOWEK_ZBIORU)


def wiersz(**zmiany: str) -> pz.WierszZbioru:
    return pz.WierszZbioru(**{**DOMYSLNE, **zmiany})


def plik_tsv(katalog: Path, nazwa: str, linie: list[str]) -> Path:
    plik = katalog / nazwa
    plik.write_text("\n".join(linie) + "\n", encoding="utf-8")
    return plik


# Wejście: wiersz o innej liczbie pól to błąd z nazwą pliku i numerem wiersza.


def test_zbior_za_dlugi_wiersz_to_blad_z_plikiem_i_numerem(tmp_path: Path) -> None:
    plik = plik_tsv(tmp_path, "ZBIOR.tsv", ["\t".join(NAGLOWEK_ZBIORU), linia_zbioru() + "\tnadmiar"])
    with pytest.raises(ValueError, match=r"ZBIOR\.tsv, wiersz 2: 20 pól zamiast 19"):
        pz.wczytaj_zbior(plik)


def test_zbior_krotki_wiersz_bez_poprawki_prawa_to_blad(tmp_path: Path) -> None:
    krotki = "\t".join(linia_zbioru().split("\t")[:16])
    plik = plik_tsv(tmp_path, "ZBIOR.tsv", ["\t".join(NAGLOWEK_ZBIORU), krotki])
    with pytest.raises(ValueError, match=r"ZBIOR\.tsv, wiersz 2: 16 pól zamiast 19"):
        pz.wczytaj_zbior(plik)


def test_losy_za_dlugi_wiersz_to_blad(tmp_path: Path) -> None:
    plik_tsv(tmp_path, "N01-pit.losy.tsv", [NAGLOWEK_LOSOW, "P2-001\tdane\tpit.skala\tN01-1-1\tpowod\tnadmiar"])
    with pytest.raises(ValueError, match=r"N01-pit\.losy\.tsv, wiersz 2: 6 pól zamiast 5"):
        pz.wczytaj_losy(tmp_path)


def test_losy_krotki_wiersz_bez_kroku_to_blad(tmp_path: Path) -> None:
    # Brak powodu na końcu wiersza jest dozwolony, brak kroku już nie.
    plik_tsv(tmp_path, "N01-pit.losy.tsv", [NAGLOWEK_LOSOW, "P2-001\tdane\tpit.skala"])
    with pytest.raises(ValueError, match=r"N01-pit\.losy\.tsv, wiersz 2: 3 pól zamiast 5"):
        pz.wczytaj_losy(tmp_path)


def test_wczytaj_tory_bierze_tylko_tory_z_listy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pz, "TOR_NA_PACZKE", {"P2": "N01-pit"})
    plik_tsv(tmp_path, "P2.tsv", [NAGLOWEK_TORU, "P2-001\tTekst przepisu.\tDU/2000/100\tt.j. DU/2000/100"])
    plik_tsv(tmp_path, "PLIK_INNY.tsv", ["to\tjest\tinny\tukład\tkolumn"])
    assert set(pz.wczytaj_tory(tmp_path)) == {"P2-001"}


# Odrzucone klucze: `czeka` zostaje, ale uwaga mówi, który klucz odrzucono i dlaczego.


def test_odrzucony_klucz_trafia_do_uwagi_z_powodem() -> None:
    losy = (pz.WierszLosu("N01-pit", "regula", "pitt.skala", "N01-1-1", ""),)
    (w,) = pz.pokrycie((wiersz(id="P2-001", tor="P2"),), {"P2-001": "B"}, {"P2-001": losy})
    assert w.los == "czeka"
    assert "klucz 'pitt.skala' odrzucony, nie ma modułu z listy" in w.uwaga


def test_pusty_klucz_w_losie_ma_jawny_powod() -> None:
    losy = (pz.WierszLosu("N01-pit", "dane", "", "N01-1-1", "powod"),)
    (w,) = pz.pokrycie((wiersz(id="P2-001", tor="P2"),), {"P2-001": "B"}, {"P2-001": losy})
    assert w.los == "czeka"
    assert "brak klucza w pliku losów" in w.uwaga
    assert "powod" in w.uwaga


# Moduły: lista z zbioru, nie kopia w skrypcie.


def test_moduly_skryptu_to_lista_z_zbioru() -> None:
    assert pz.MODULY is zbior.MODULY


# Ścieżki: każdy przepis ma miejsce w `akty/`, a nie tylko wiersz w zbior-sciezki.tsv.


def test_sciezki_z_plikiem_przechodza(tmp_path: Path) -> None:
    (tmp_path / "x.txt").write_text("tekst\n", encoding="utf-8")
    plik = plik_tsv(tmp_path, "zbior-sciezki.tsv", [NAGLOWEK_SCIEZEK, "P2-001\tstary.txt\t1\tx.txt\t1"])
    assert pz.sprawdz_sciezki({"P2-001"}, plik) is None


def test_sciezki_pusty_nowy_plik_to_brak_tekstu(tmp_path: Path) -> None:
    plik = plik_tsv(tmp_path, "zbior-sciezki.tsv", [NAGLOWEK_SCIEZEK, "P2-001\t\t\t\t"])
    with pytest.raises(ValueError, match="brak pliku tekstu dla 1 wierszy, np. P2-001"):
        pz.sprawdz_sciezki({"P2-001"}, plik)


def test_sciezki_nieistniejacy_plik_tekstu_to_blad(tmp_path: Path) -> None:
    plik = plik_tsv(tmp_path, "zbior-sciezki.tsv", [NAGLOWEK_SCIEZEK, "P2-001\tstary.txt\t1\tbrak.txt\t1"])
    with pytest.raises(ValueError, match="brak pliku tekstu dla 1 wierszy, np. P2-001"):
        pz.sprawdz_sciezki({"P2-001"}, plik)


def test_sciezki_brak_id_to_blad(tmp_path: Path) -> None:
    plik = plik_tsv(tmp_path, "zbior-sciezki.tsv", [NAGLOWEK_SCIEZEK, "P2-002\tstary.txt\t1\tx.txt\t1"])
    with pytest.raises(ValueError, match="brak ścieżki do tekstu dla 1 wierszy, np. P2-001"):
        pz.sprawdz_sciezki({"P2-001"}, plik)


def test_sciezki_bez_pliku_zbior_sciezki_to_blad(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="najpierw zapisz zbior-sciezki.tsv"):
        pz.sprawdz_sciezki({"P2-001"}, tmp_path / "zbior-sciezki.tsv")


# Kandydaci: tekst toru to akt albo dokładnie „bez t.j.”, każda inna wartość zatrzymuje zapis.


@pytest.mark.parametrize("tekst", ["bez t.j ", "Bez t.j.", "DU/2026/1 i zmiany"])
def test_kandydat_z_tekstem_spoza_listy_to_blad(tmp_path: Path, tekst: str) -> None:
    w = wiersz(id="C1-007", tor="C1", akt_eli="DU/2000/100")
    tor = pz.WierszToru(cytat_eli="art. 2", tekst_jednolity=tekst, okno="t.j. DU/2026/1 (stan prawny 2026-03-04)")
    with pytest.raises(ValueError, match=re.escape(f"C1-007 ({tekst!r})")):
        pz.zapisz_kandydatow((w,), {w.id: tor}, {w.id: "H"}, tmp_path / "kandydaci", {})
    assert not (tmp_path / "kandydaci").exists()


# Wybór losu: własna paczka toru przed obcą, obca tylko wtedy, gdy własnej nie ma.


def test_pokrycie_bierze_los_wlasnej_paczki_przed_obcym() -> None:
    losy = (
        pz.WierszLosu("N02-ryczalt-ulgi", "dane", "ryczalt.stawka_1", "N02-1-1", "obcy"),
        pz.WierszLosu("N01-pit", "dane", "pit.skala", "N01-1-1", "własny"),
    )
    (w,) = pz.pokrycie((wiersz(id="P2-001", tor="P2"),), {"P2-001": "B"}, {"P2-001": losy})
    assert (w.cel, w.uwaga) == ("pit.skala", "własny")


def test_pokrycie_bierze_obcy_los_gdy_wlasnego_nie_ma() -> None:
    losy = (pz.WierszLosu("N02-ryczalt-ulgi", "dane", "ryczalt.stawka_1", "N02-1-1", "obcy"),)
    (w,) = pz.pokrycie((wiersz(id="P2-001", tor="P2"),), {"P2-001": "B"}, {"P2-001": losy})
    assert (w.cel, w.uwaga) == ("ryczalt.stawka_1", "obcy")


# Tabela pokrycia i polecenie `pokrycie` na fikcyjnym katalogu.


def test_zapisz_pokrycie_zamienia_znaki_nowej_linii_i_tabulatora_w_uwadze(tmp_path: Path) -> None:
    plik = tmp_path / "pokrycie.tsv"
    wiersz_pokrycia = pz.WierszPokrycia("P2-001", "N01-pit", "H", "pit", "fakt", "pit.skala", "a\tb\nc")
    pz.zapisz_pokrycie((wiersz_pokrycia,), plik)
    assert plik.read_text(encoding="utf-8").splitlines() == [
        "id\tpaczka\tklasa\tmodul\tlos\tcel\tuwaga",
        "P2-001\tN01-pit\tH\tpit\tfakt\tpit.skala\ta b c",
    ]


def _przygotuj(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wiersz_sciezki: str) -> dict[str, Path]:
    # Jeden tor wystarcza: lista torów w skrypcie to wiele plików, a tu chodzi o przebieg polecenia.
    monkeypatch.setattr(pz, "TOR_NA_PACZKE", {"P2": "N01-pit"})
    zbior_plik = plik_tsv(tmp_path, "ZBIOR.tsv", ["\t".join(NAGLOWEK_ZBIORU), linia_zbioru()])
    tory = tmp_path / "tory"
    tory.mkdir()
    plik_tsv(tory, "P2.tsv", [NAGLOWEK_TORU, "P2-001\tTekst przepisu.\tDU/2000/100\tt.j. DU/2000/100 (stan prawny 2026-01-01)"])
    losy = tmp_path / "losy"
    losy.mkdir()
    plik_tsv(losy, "N01-pit.losy.tsv", [NAGLOWEK_LOSOW, "P2-001\tdane\tpit.skala\tN01-1-1\tprzykład"])
    akty = tmp_path / "akty"
    akty.mkdir()
    (akty / "x.txt").write_text("tekst\n", encoding="utf-8")
    plik_tsv(akty, "zbior-sciezki.tsv", [NAGLOWEK_SCIEZEK, wiersz_sciezki])
    return {
        "zbior": zbior_plik,
        "tory": tory,
        "losy": losy,
        "akty": akty,
        "plik": tmp_path / "pokrycie.tsv",
    }


def _argv(wejscie: dict[str, Path]) -> list[str]:
    return [
        "pokrycie",
        "--zbior", str(wejscie["zbior"]),
        "--tory", str(wejscie["tory"]),
        "--losy", str(wejscie["losy"]),
        "--plik", str(wejscie["plik"]),
    ]


def test_main_pokrycie_zapisuje_tabele(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wejscie = _przygotuj(tmp_path, monkeypatch, "P2-001\tstary.txt\t1\tx.txt\t1")
    monkeypatch.setenv(pz.ZMIENNA_KATALOGU, str(wejscie["akty"]))
    assert pz.main(_argv(wejscie)) == 0
    assert wejscie["plik"].read_text(encoding="utf-8").splitlines()[1:] == [
        "P2-001\tN01-pit\tH\tpit\tfakt\tpit.skala\tprzykład",
    ]


def test_main_bez_zmiennej_konczy_sie_kodem_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wejscie = _przygotuj(tmp_path, monkeypatch, "P2-001\tstary.txt\t1\tx.txt\t1")
    monkeypatch.delenv(pz.ZMIENNA_KATALOGU, raising=False)
    assert pz.main(_argv(wejscie)) == 2
    assert "brak ELICZYDLO_AKTY_ELI" in capsys.readouterr().err
    assert not wejscie["plik"].exists()


def test_main_brak_id_w_sciezkach_to_blad(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wejscie = _przygotuj(tmp_path, monkeypatch, "P2-999\tstary.txt\t1\tx.txt\t1")
    monkeypatch.setenv(pz.ZMIENNA_KATALOGU, str(wejscie["akty"]))
    with pytest.raises(ValueError, match="brak ścieżki do tekstu dla 1 wierszy, np. P2-001"):
        pz.main(_argv(wejscie))
    assert not wejscie["plik"].exists()
