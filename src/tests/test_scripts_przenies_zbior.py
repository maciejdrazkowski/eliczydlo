"""Testy `scripts/przenies_zbior.py` (FC-7) na fikcyjnych wierszach.

Prawdziwy zbiór leży poza repozytorium, więc testy na nim nie biegną. Wartości z opisu kroku
sprawdzają testy tabeli `tests/dane/przepisy/pokrycie.tsv`, którą generuje skrypt z tego zbioru.
"""

from __future__ import annotations

import csv
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import przenies_zbior as pz  # noqa: E402

POKRYCIE = Path(__file__).resolve().parent / "dane" / "przepisy" / "pokrycie.tsv"
DANE_PRZEPISOW = Path(__file__).resolve().parents[1] / "eliczydlo" / "przepisy" / "dane"
NAGLOWEK_ZBIORU = (
    "id", "tor", "id_58", "forma", "rodzaj", "opis", "wartosc", "akt_eli", "jednostka",
    "eli_plik_linia", "zmiany_2027", "dowod_kod", "stan_autora", "prawo", "kod",
    "stan_po_weryfikacji", "poprawka_prawo", "poprawka_kod", "weryfikator",
)


def wiersz(**zmiany: str) -> pz.WierszZbioru:
    pola: dict[str, str] = {
        "id": "T-001",
        "tor": "P2",
        "rodzaj": "LICZBA",
        "wartosc": "30 dni",
        "akt_eli": "DU/2000/100",
        "jednostka": "art. 2 ust. 1",
        "zmiany_2027": "brak zmian w art. 2 ust. 1",
        "prawo": "potwierdzone",
        "poprawka_prawo": "nd",
    }
    pola.update(zmiany)
    return pz.WierszZbioru(**pola)


def linia_zbioru(**pola: str) -> str:
    return "\t".join(pola.get(kolumna, "") for kolumna in NAGLOWEK_ZBIORU)


def plik_zbioru(tmp_path: Path, linie: list[str]) -> Path:
    plik = tmp_path / "ZBIOR.tsv"
    plik.write_text("\t".join(NAGLOWEK_ZBIORU) + "\n" + "\n".join(linie) + "\n", encoding="utf-8")
    return plik


# Klasy: pierwsza pasująca z A do J.


def test_klasa_a_gdy_akt_nieznany() -> None:
    assert pz.klasa(wiersz(akt_eli="nd"), "Tekst przepisu.") == "A"


def test_klasa_b_gdy_prawo_nie_potwierdzone() -> None:
    assert pz.klasa(wiersz(prawo="czesciowo"), "Tekst przepisu.") == "B"


def test_klasa_b_gdy_jest_poprawka_prawa() -> None:
    assert pz.klasa(wiersz(poprawka_prawo="akt_eli: DU/2001/5"), "Tekst przepisu.") == "B"


def test_klasa_nie_b_gdy_poprawka_prawa_to_nd() -> None:
    assert pz.klasa(wiersz(poprawka_prawo="nd"), "Tekst przepisu.") == "H"


def test_klasa_c_gdy_akt_nie_pasuje_do_wzorca() -> None:
    assert pz.klasa(wiersz(akt_eli="DU/1997/483 (Konstytucja)"), "Tekst przepisu.") == "C"


def test_klasa_d_gdy_jednostka_poza_gramatyka() -> None:
    assert pz.klasa(wiersz(jednostka="art. 5 i 6"), "Tekst przepisu.") == "D"


def test_klasa_e_gdy_zmiany_2027_nie_zaczyna_sie_od_brak() -> None:
    assert pz.klasa(wiersz(zmiany_2027="nd"), "Tekst przepisu.") == "E"


def test_klasa_e_gdy_zmiany_2027_nie_zaczynaja_sie_od_brak() -> None:
    assert pz.klasa(wiersz(zmiany_2027="zmiana art. 2 ust. 1"), "Tekst przepisu.") == "E"


def test_klasa_e_gdy_zmiany_2027_nie_sprawdzano_jak_w_c1_068() -> None:
    # C1-068 ma w zbiorze „nie sprawdzano”, więc trafia do E mimo słowa „brak”.
    wartosc = wiersz(
        id="C1-068",
        tor="C1",
        wartosc="2 500 000 euro",
        akt_eli="DU/1994/591",
        jednostka="art. 2 ust. 1 pkt 2",
        zmiany_2027="brak zmian w nagłówku t.j. (nie sprawdzano nagłówka t.j. UoR)",
    )
    assert pz.klasa(wartosc, "Tekst przepisu.") == "E"


def test_klasa_e_gdy_zmiany_2027_wymieniaja_inny_artykul() -> None:
    wartosc = wiersz(zmiany_2027="brak zmian w art. 12 ust. 2", jednostka="art. 2 ust. 1")
    assert pz.klasa(wartosc, "Tekst przepisu.") == "E"


def test_d1_004_z_brak_zmiany_nie_trafia_do_e() -> None:
    # D1-004 z „Brak zmiany” nie trafia do E. Zostaje w klasie liczbowej z jedną miarą.
    wartosc = wiersz(
        id="D1-004",
        tor="D1",
        wartosc="19 %",
        jednostka="art. 19 ust. 1 pkt 1",
        zmiany_2027="Brak zmiany tej jednostki w nagłówku t.j.",
    )
    assert pz.klasa(wartosc, "Tekst przepisu.") == "H"


@pytest.mark.parametrize("cytat", ["", "nd", "Przepis … dalej"])
def test_klasa_f_gdy_cytat_pusty_nd_lub_wielokropek(cytat: str) -> None:
    assert pz.klasa(wiersz(rodzaj="WARUNEK"), cytat) == "F"


@pytest.mark.parametrize("rodzaj", ["WARUNEK", "OBOWIAZEK"])
def test_klasa_g_dla_warunku_i_obowiazku(rodzaj: str) -> None:
    assert pz.klasa(wiersz(rodzaj=rodzaj), "Tekst przepisu.") == "G"


@pytest.mark.parametrize("wartosc", ["30 dni", "20 %", "4939,57 zł", "3000 zł"])
def test_klasa_h_dla_liczby_z_jedna_miara(wartosc: str) -> None:
    assert pz.klasa(wiersz(wartosc=wartosc), "Tekst przepisu.") == "H"


@pytest.mark.parametrize(
    "wartosc", ["30 % kwoty minimalnego wynagrodzenia; 24 miesiące", "1,49 zł od 1 m2 powierzchni"]
)
def test_klasa_i_dla_liczby_z_wieloma_liczbami(wartosc: str) -> None:
    assert pz.klasa(wiersz(wartosc=wartosc), "Tekst przepisu.") == "I"


def test_klasa_j_dla_terminu() -> None:
    assert pz.klasa(wiersz(rodzaj="TERMIN", wartosc="7 dni"), "Tekst przepisu.") == "J"


def test_klasa_pierwsza_pasujaca_ma_pierwszenstwo() -> None:
    # Wiersz spełnia A i B, a pierwsza jest A.
    assert pz.klasa(wiersz(akt_eli="nd", prawo="czesciowo"), "Tekst przepisu.") == "A"


# Wczytanie zbioru i poprawka W1-123, W1-124.


def test_poprawka_w1_123_i_124_zmienia_rok_aktu(tmp_path: Path) -> None:
    plik = plik_zbioru(
        tmp_path,
        [
            linia_zbioru(id="W1-123", tor="W1", rodzaj="LICZBA", wartosc="1000 zł",
                         akt_eli="DU/2003/1255", jednostka="art. 17c ust. 5",
                         zmiany_2027="brak zmian", prawo="potwierdzone", poprawka_prawo="nd"),
            linia_zbioru(id="W1-124", tor="W1", rodzaj="LICZBA", wartosc="1000 zł",
                         akt_eli="DU/2003/1255", jednostka="art. 17c ust. 6",
                         zmiany_2027="brak zmian", prawo="potwierdzone", poprawka_prawo="nd"),
            linia_zbioru(id="W1-125", tor="W1", rodzaj="LICZBA", wartosc="1000 zł",
                         akt_eli="DU/2003/1255", jednostka="art. 17c ust. 7",
                         zmiany_2027="brak zmian", prawo="potwierdzone", poprawka_prawo="nd"),
        ],
    )
    akty = {w.id: w.akt_eli for w in pz.wczytaj_zbior(plik)}
    assert akty == {"W1-123": "DU/2003/2255", "W1-124": "DU/2003/2255", "W1-125": "DU/2003/1255"}


def test_poprawka_w1_123_zglasza_zbior_juz_poprawiony(tmp_path: Path) -> None:
    plik = plik_zbioru(
        tmp_path,
        [linia_zbioru(id="W1-123", tor="W1", akt_eli="DU/2003/2255", jednostka="art. 17c ust. 5",
                      rodzaj="LICZBA", wartosc="1000 zł", zmiany_2027="brak zmian",
                      prawo="potwierdzone", poprawka_prawo="nd")],
    )
    with pytest.raises(ValueError, match="nieaktualna"):
        pz.wczytaj_zbior(plik)


def test_zbior_z_dwoma_wierszami_o_tym_samym_id_nie_wczytuje_sie(tmp_path: Path) -> None:
    linia = linia_zbioru(id="T-001", tor="P2", akt_eli="DU/2000/100", jednostka="art. 2 ust. 1",
                         rodzaj="LICZBA", wartosc="30 dni", zmiany_2027="brak zmian",
                         prawo="potwierdzone", poprawka_prawo="nd")
    with pytest.raises(ValueError, match="dwa wiersze"):
        pz.wczytaj_zbior(plik_zbioru(tmp_path, [linia, linia]))


# Okno toru, losy i nazwy kluczy.


def test_dzien_z_okna_toru() -> None:
    okno = "t.j. DU/2026/1484 (stan prawny 2026-10-28); w tekście brak daty końca"
    assert pz.dzien_z_okna(okno) == date(2026, 10, 28)


def test_dzien_z_okna_bez_dnia_to_brak() -> None:
    # Brak dnia w oknie to `None`, a dzień szuka się w akty.toml. Brak go i w tym pliku to błąd w `zapisz_kandydatow`.
    assert pz.dzien_z_okna("t.j. DU/2026/1484 bez daty") is None


def test_cel_dopisuje_modul_do_kluczy_bez_przedrostka() -> None:
    assert pz._cel("ryczalt.stawka_1, stawka_1b") == ("ryczalt.stawka_1", "ryczalt.stawka_1b")


def test_cel_pomija_nawiasy_z_etykieta() -> None:
    cel = pz._cel("place.termin_pit11_urzad, place.termin_pit11_podatnik (terminy)")
    assert cel == ("place.termin_pit11_urzad", "place.termin_pit11_podatnik")


def test_cel_odrzuca_klucz_bez_modulu_i_modul_spoza_listy() -> None:
    assert pz._cel("zasilek_macierzynski") is None
    assert pz._cel("xyz.klucz") is None


def test_pokrycie_daje_fakt_z_modulem_z_klucza() -> None:
    wiersze = pz.pokrycie(
        (wiersz(id="P2-001", tor="P2"),),
        {"P2-001": "B"},
        {"P2-001": (pz.WierszLosu("N01-pit", "dane", "pit.skala (tabela)", "N01-1-1", "przykład"),)},
    )
    (w,) = wiersze
    assert (w.los, w.modul, w.cel, w.uwaga) == ("fakt", "pit", "pit.skala", "przykład")


def test_pokrycie_rozbiezne_wiersze_losu_zostaja_czeka() -> None:
    losy = (
        pz.WierszLosu("N01-pit", "regula", "pit.skala", "N01-1-1", ""),
        pz.WierszLosu("N01-pit", "regula", "pit.stawka", "N01-1-2", ""),
    )
    (w,) = pz.pokrycie((wiersz(id="P2-001", tor="P2"),), {"P2-001": "B"}, {"P2-001": losy})
    assert w.los == "czeka"
    assert w.uwaga.startswith("rozbieżne wiersze losów")


def test_pokrycie_znika_daje_poza_z_dowodem() -> None:
    losy = (pz.WierszLosu("N01-pit", "znika", "", "", "Opis starej strony, bez kodu"),)
    (w,) = pz.pokrycie((wiersz(id="P2-001", tor="P2"),), {"P2-001": "B"}, {"P2-001": losy})
    assert (w.los, w.uwaga) == ("poza", "Opis starej strony, bez kodu")


def test_pokrycie_bez_losu_to_blad() -> None:
    with pytest.raises(ValueError, match="brak losu"):
        pz.pokrycie((wiersz(id="P2-001", tor="P2"),), {"P2-001": "B"}, {})


def test_czeka_dostaje_modul_z_numeru_kroku() -> None:
    losy = (pz.WierszLosu("N06-place", "regula", "zasilek_macierzynski", "N06-place-2-5", "poprawka"),)
    (w,) = pz.pokrycie((wiersz(id="W1-124", tor="W1"),), {"W1-124": "B"}, {"W1-124": losy})
    assert (w.los, w.modul) == ("czeka", "place")


def test_czeka_bez_numeru_kroku_bierze_modul_z_paczki() -> None:
    losy = (pz.WierszLosu("N11-ordynacja-terminy", "regula", "odsetki_handlowe", "FC-3, tu test", "powod"),)
    (w,) = pz.pokrycie((wiersz(id="O1-001", tor="O1"),), {"O1-001": "B"}, {"O1-001": losy})
    assert (w.los, w.modul) == ("czeka", "ordynacja")


def test_czeka_bez_modulu_na_zwyklej_sciezce_to_blad() -> None:
    # Krok bez numeru N## i paczka REJESTR nie mają modułu, a wiersz `czeka` bez wpisu RECZNE musi mieć właściciela.
    losy = (pz.WierszLosu("REJESTR", "krok", "", "", "powod"),)
    with pytest.raises(ValueError, match="R2-999 czeka bez modułu"):
        pz.pokrycie((wiersz(id="R2-999", tor="R2"),), {"R2-999": "B"}, {"R2-999": losy})


def test_rozbiezne_wiersze_czeka_bez_modulu_to_blad() -> None:
    losy = (
        pz.WierszLosu("REJESTR", "regula", "pit.skala", "", ""),
        pz.WierszLosu("REJESTR", "regula", "pit.stawka", "", ""),
    )
    with pytest.raises(ValueError, match="R2-998 czeka bez modułu"):
        pz.pokrycie((wiersz(id="R2-998", tor="R2"),), {"R2-998": "B"}, {"R2-998": losy})


def test_recznie_bez_celu_wymaga_modulu_z_listy() -> None:
    with pytest.raises(ValueError, match="bez celu nie ma modułu z listy"):
        pz._wiersz_recznego(wiersz(id="Z1-033", tor="Z1"), "N07-zus-wlasciciela", "E", pz.Recznie("czeka", (), "uwaga"))


def test_recznie_bez_celu_z_modulem_daje_czeka_z_tym_modulem() -> None:
    wynik = pz._wiersz_recznego(
        wiersz(id="Z1-033", tor="Z1"), "N07-zus-wlasciciela", "E", pz.Recznie("czeka", (), "uwaga", "zus")
    )
    assert (wynik.los, wynik.modul, wynik.cel) == ("czeka", "zus", "")


def test_recznie_z_celem_i_modulem_razem_to_blad() -> None:
    with pytest.raises(ValueError, match="ma cel i moduł"):
        pz._wiersz_recznego(
            wiersz(id="X1-002", tor="P2"), "N01-pit", "A", pz.Recznie("fakt", ("pit.x",), "uwaga", "pit")
        )


def test_poprawione_wpisy_recznie_maja_klucze_z_danych() -> None:
    dane = _klucze_danych()
    for id_ in ("W1-131", "R2-109"):
        (klucz,) = pz.RECZNE[id_].cel
        assert klucz in dane, (id_, klucz)
    assert (pz.RECZNE["Z1-033"].los, pz.RECZNE["Z1-033"].modul) == ("czeka", "zus")
    assert (pz.RECZNE["Z1-034"].los, pz.RECZNE["Z1-034"].modul) == ("czeka", "zus")


def test_pusty_powod_daje_jawne_brak_uzasadnienia() -> None:
    losy = (pz.WierszLosu("N01-pit", "regula", "pit.skala", "N01-1-1", ""),)
    (w,) = pz.pokrycie((wiersz(id="P1a-001", tor="P1a"),), {"P1a-001": "B"}, {"P1a-001": losy})
    assert (w.los, w.uwaga) == ("regula", "brak uzasadnienia w pliku losów")


def test_krotki_wiersz_losow_nie_daje_napisu_none(tmp_path: Path) -> None:
    (tmp_path / "N01-pit-1z1.losy.tsv").write_text(
        "id\tlos\tklucz_albo_funkcja\tkrok\tpowod\nP1a-001\tregula\tpit.skala\tN01-1-1\n", encoding="utf-8"
    )
    (wiersz_losu,) = pz.wczytaj_losy(tmp_path)["P1a-001"]
    assert wiersz_losu.powod == ""


# Kandydaci z klas H i J.


def test_kandydaci_tylko_z_klas_h_i_j(tmp_path: Path) -> None:
    zbior = (
        wiersz(id="W1-001", tor="W1", akt_eli="DU/2003/100", jednostka="art. 2 ust. 1",
               wartosc="30 dni"),
        wiersz(id="W1-002", tor="W1", rodzaj="TERMIN", akt_eli="DU/2003/100",
               jednostka="art. 3 ust. 1", wartosc="7 dni"),
        wiersz(id="W1-003", tor="W1", akt_eli="nd", jednostka="art. 4 ust. 1"),
    )
    okno = "t.j. DU/2026/1484 (stan prawny 2026-10-28)"
    tory = {
        "W1-001": pz.WierszToru("Tekst.", "DU/2026/1484", okno),
        "W1-002": pz.WierszToru("Tekst.", "DU/2026/1484", okno),
        "W1-003": pz.WierszToru("Tekst.", "DU/2026/1484", okno),
    }
    klasy = {"W1-001": "H", "W1-002": "J", "W1-003": "A"}
    (plik,) = pz.zapisz_kandydatow(zbior, tory, klasy, tmp_path, {})
    assert plik.name == "N06-place.toml"
    tekst = plik.read_text(encoding="utf-8")
    assert tekst.count("[[kandydat]]") == 2
    assert 'klucz = ""' in tekst
    assert 'modul = ""' in tekst
    assert 'od_rodzaj = "znany_od"' in tekst
    assert "od = 2026-10-28" in tekst
    assert 'odczytano_z = "DU/2026/1484"' in tekst
    assert "W1-003" not in tekst


# Tabela pokrycia wygenerowana z prawdziwego zbioru (plik w repozytorium).


def _pokrycie() -> list[dict[str, str]]:
    with POKRYCIE.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def test_pokrycie_ma_3246_roznych_id() -> None:
    wiersze = _pokrycie()
    assert len(wiersze) == 3246
    assert len({w["id"] for w in wiersze}) == 3246


def test_pokrycie_suma_wedlug_losu_zgadza_sie() -> None:
    licznik = Counter(w["los"] for w in _pokrycie())
    assert set(licznik) <= {"czeka", "fakt", "regula", "operacja", "poza"}
    assert sum(licznik.values()) == 3246


def test_pokrycie_suma_klas_wynosi_3246() -> None:
    klasy = Counter(w["klasa"] for w in _pokrycie())
    assert set(klasy) <= set("ABCDEFGHIJ")
    assert sum(klasy.values()) == 3246


def test_pokrycie_fakt_regula_i_operacja_maja_cel() -> None:
    for w in _pokrycie():
        if w["los"] in ("fakt", "regula", "operacja"):
            assert w["cel"], w["id"]
        if w["los"] == "poza":
            assert w["uwaga"], w["id"]


def _kody_tabeli(klucz: str) -> set[str]:
    import tomllib

    dane = tomllib.loads((DANE_PRZEPISOW / "ryczalt.toml").read_text(encoding="utf-8"))
    (tabela,) = [t for t in dane["tabela"] if t["klucz"] == klucz]
    return {w["kod"] for wersja in tabela["wersja"] for w in wersja["wiersze"]}


def test_pokrycie_r2_130_ma_wszystkie_punkty_ryczaltu() -> None:
    # Ustawa wiąże: art. 12 ust. 1 pkt 1-8 DU/1998/930 w tekście DU/2025/843 (linie 199-389 w akty-eli),
    # pkt 1 lit. b od 1.01.2027 z DU/2026/1585 art. 3 pkt 3 lit. a (linie 189-197). Pkt 4 i 8 dodano do celu.
    (w,) = [w for w in _pokrycie() if w["id"] == "R2-130"]
    assert w["cel"].split(";") == [
        "ryczalt.stawka_1",
        "ryczalt.stawka_1b",
        "ryczalt.stawka_2",
        "ryczalt.stawki_przychodow",
        "ryczalt.stawka_5",
        "ryczalt.stawka_7",
        "ryczalt.stawka_8",
    ]
    assert {"2a", "2b", "3", "4_niska", "4_wysoka", "4_powiazany", "6"} <= _kody_tabeli("ryczalt.stawki_przychodow")


def _klucze_danych() -> set[str]:
    import re

    tekst = "\n".join(f.read_text(encoding="utf-8") for f in DANE_PRZEPISOW.glob("*.toml"))
    return set(re.findall(r'^klucz\s*=\s*"([^"]+)"', tekst, re.M))


def test_pokrycie_kazde_odwolanie_ma_slad_w_danych_lub_planie() -> None:
    # Ślad to klucz w dane/*.toml albo nazwa w planie (opisy kroków i losy). Plan leży poza repo,
    # więc test biegnie tylko z ELICZYDLO_PLAN wskazującym na katalog planu.
    import os
    import re

    import pytest

    plan_dir = os.environ.get("ELICZYDLO_PLAN")
    if not plan_dir:
        pytest.skip("brak ELICZYDLO_PLAN: ślad w planie nie jest sprawdzany")
    korzen = Path(plan_dir)
    plan = "".join(
        f.read_text(encoding="utf-8", errors="ignore")
        for f in korzen.rglob("*")
        if f.is_file() and f.suffix in (".md", ".tsv") and "akty" not in f.parts
    )
    dane = _klucze_danych()
    bez_sladu = []
    for w in _pokrycie():
        if w["los"] not in ("fakt", "regula", "operacja"):
            continue
        for klucz in (k.strip() for k in w["cel"].split(";") if k.strip()):
            # Reguła to funkcja modułu (`modul.funkcja`), więc w planie szukamy samej nazwy funkcji.
            nazwa = klucz.split(".", 1)[1] if w["los"] == "regula" else klucz
            if klucz in dane or re.search(re.escape(nazwa) + r"(?![a-z_])", plan):
                continue
            bez_sladu.append((w["id"], klucz))
    assert not bez_sladu, bez_sladu[:10]


def test_pokrycie_kazdy_czeka_ma_modul_z_planu() -> None:
    czeka = [w for w in _pokrycie() if w["los"] == "czeka"]
    assert czeka
    zle = [w["id"] for w in czeka if w["modul"] not in pz.MODULY]
    assert not zle, zle[:5]


def test_pokrycie_bez_slowa_none_i_z_uzasadnieniem() -> None:
    for w in _pokrycie():
        assert "None" not in w.values(), w["id"]
        assert w["uwaga"], w["id"]


def test_pokrycie_o2_057_ma_dwa_terminy() -> None:
    (w,) = [w for w in _pokrycie() if w["id"] == "O2-057"]
    assert len(w["cel"].split(";")) == 2


def test_pokrycie_c1_068_trafia_do_e() -> None:
    (w,) = [w for w in _pokrycie() if w["id"] == "C1-068"]
    assert w["klasa"] == "E"


def test_pokrycie_d1_004_nie_trafia_do_e() -> None:
    (w,) = [w for w in _pokrycie() if w["id"] == "D1-004"]
    assert w["klasa"] != "E"


# --- kandydaci (FC-8 zależność): dzień z okna toru, potem stan_prawny z akty.toml ---

def _kandydat(id_: str, tekst: str, okno: str, akt: str = "DU/2000/100") -> tuple[pz.WierszZbioru, pz.WierszToru]:
    w = wiersz(id=id_, tor="C1", akt_eli=akt, rodzaj="LICZBA")
    return w, pz.WierszToru(cytat_eli="art. 2", tekst_jednolity=tekst, okno=okno)


def _zapisz(tmp_path: Path, pary: list[tuple[pz.WierszZbioru, pz.WierszToru]], stany: dict[str, date]) -> tuple[Path, ...]:
    zbior = tuple(w for w, _ in pary)
    tory = {w.id: t for w, t in pary}
    klasy = {w.id: "H" for w in zbior}
    return pz.zapisz_kandydatow(zbior, tory, klasy, tmp_path / "kandydaci", stany)


def test_kandydat_bierze_dzien_z_okna_toru(tmp_path: Path) -> None:
    pary = [_kandydat("C1-001", "DU/2026/592", "t.j. DU/2026/592 (stan prawny 2026-03-04)")]
    (plik,) = _zapisz(tmp_path, pary, {"DU/2026/592": date(2027, 1, 1)})
    assert 'od = 2026-03-04' in plik.read_text(encoding="utf-8")


def test_kandydat_bez_dnia_w_oknie_bierze_stan_z_akty_toml(tmp_path: Path) -> None:
    pary = [_kandydat("C1-002", "DU/2026/592", "obowiązuje w t.j.")]
    (plik,) = _zapisz(tmp_path, pary, {"DU/2026/592": date(2026, 9, 30)})
    assert "od = 2026-09-30" in plik.read_text(encoding="utf-8")


def test_kandydat_bez_t_j_to_sam_akt_i_jego_stan(tmp_path: Path) -> None:
    pary = [_kandydat("C1-003", "bez t.j.", "od 1.02.2026", akt="DU/2025/1815")]
    (plik,) = _zapisz(tmp_path, pary, {"DU/2025/1815": date(2025, 12, 18)})
    tekst = plik.read_text(encoding="utf-8")
    assert "od = 2025-12-18" in tekst
    assert 'odczytano_z = "DU/2025/1815"' in tekst


def test_kandydat_bez_dnia_w_zadnym_zrodle_daje_jeden_blad_z_lista_id(tmp_path: Path) -> None:
    pary = [
        _kandydat("C1-004", "DU/2013/167", "obowiązuje w t.j."),
        _kandydat("C1-005", "DU/2026/592", "bez daty"),
        _kandydat("C1-006", "DU/2026/592", "t.j. DU/2026/592 (stan prawny 2026-03-04)"),
    ]
    with pytest.raises(ValueError) as blad:
        _zapisz(tmp_path, pary, {"DU/2026/592": date(2026, 9, 30)})
    assert "C1-004" in str(blad.value)
    assert "C1-005" not in str(blad.value)
    assert not (tmp_path / "kandydaci").exists()


def test_wykaz_stanow_pomija_tekst_bez_stan_prawny(tmp_path: Path) -> None:
    plik = tmp_path / "akty.toml"
    plik.write_text(
        '[[akt]]\neli = "DU/2013/167"\n[[akt.tekst]]\neli_tekstu = "DU/2023/2190"\nrodzaj = "U"\n'
        'plik = "akty/x.txt"\nuwzglednione = []\n\n'
        '[[akt]]\neli = "DU/2026/592"\n[[akt.tekst]]\neli_tekstu = "DU/2026/592"\nrodzaj = "U"\n'
        'stan_prawny = 2026-03-04\nplik = "akty/y.txt"\nuwzglednione = []\n',
        encoding="utf-8",
    )
    assert pz.wykaz_stanow(plik) == {"DU/2026/592": date(2026, 3, 4)}
