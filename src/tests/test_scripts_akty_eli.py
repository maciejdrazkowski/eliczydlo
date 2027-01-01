"""Testy `scripts/akty_eli.py` na małych fikcyjnych plikach w katalogu tymczasowym.

Nie dotykają prawdziwego katalogu tekstów ani prawdziwych źródeł: każdy test buduje własny świat w `tmp_path`.
"""

from __future__ import annotations

import sys
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import akty_eli  # noqa: E402

ZMIENNA = "ELICZYDLO_AKTY_ELI"

PROXY_1 = "10:46:42 eli: proxy 1/4\n"
PROXY_2 = "10:46:44 eli: proxy 2/4\n"


@dataclass(frozen=True, slots=True)
class Swiat:
    katalog: Path
    korzen: Path
    indeks: Path
    zbior: Path
    oryginaly: Path


def _swiat(tmp_path: Path) -> Swiat:
    katalog = tmp_path / "zrodla"
    (katalog / "research58").mkdir(parents=True)
    (katalog / "research59").mkdir(parents=True)
    oryginaly = tmp_path / "oryginaly"
    oryginaly.mkdir()
    s = Swiat(
        katalog=katalog,
        korzen=tmp_path / "akty-eli",
        indeks=tmp_path / "AKTY-INDEKS.tsv",
        zbior=tmp_path / "ZBIOR.tsv",
        oryginaly=oryginaly,
    )
    _indeks(s.indeks, [])
    _zbior(s.zbior, [])
    return s


def _zapisz(sciezka: Path, tekst: str) -> Path:
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    sciezka.write_bytes(tekst.encode("utf-8"))
    return sciezka


def _naglowek(pub: str, rok: int, poz: int, typ: str, stan: str | None = None) -> str:
    linie = [
        f"# {pub} {rok} poz. {poz} - tekst (test)",
        "",
        f"ELI_TEXT_SOURCE_PDF=https://api.sejm.gov.pl/eli/acts/{pub}/{rok}/{poz}/text/{typ}/x.pdf",
    ]
    if stan is not None:
        linie.append(f"(stan prawny na {stan})")
    return "\n".join(linie) + "\n"


def _indeks(sciezka: Path, wiersze: list[tuple[str, str, str, str]]) -> None:
    linie = ["plik\takt_bazowy\ttekst_jednolity\tstan_prawny_tj"]
    linie += [f"{plik}\t{akt}\t{tekst}\t{stan}" for plik, akt, tekst, stan in wiersze]
    sciezka.write_text("\n".join(linie) + "\n", encoding="utf-8")


def _zbior(sciezka: Path, wiersze: list[tuple[str, str, str]]) -> None:
    linie = ["id\takt_eli\teli_plik_linia"]
    linie += [f"{id_}\t{akt}\t{linia}" for id_, akt, linia in wiersze]
    sciezka.write_text("\n".join(linie) + "\n", encoding="utf-8")


def _bez_ogloszenia(_eli: str) -> date | None:
    return None


def _przyjmij(s: Swiat, ogloszenie: Callable[[str], date | None] = _bez_ogloszenia) -> akty_eli.Raport:
    return akty_eli.przyjmij(
        s.katalog,
        korzen=s.korzen,
        indeks=s.indeks,
        zbior=s.zbior,
        oryginaly=(s.oryginaly,),
        ogloszenie=ogloszenie,
    )


def _tekst_ustawy(s: Swiat) -> Path:
    """Tekst DU 2024 poz. 7 z dwiema liniami postępu proxy na początku; `Art. 1` jest w linii 6."""
    tresc = PROXY_1 + PROXY_2 + _naglowek("DU", 2024, 7, "U") + "Art. 1. Stawka wynosi 0.19.\nArt. 2. Termin.\n"
    return _zapisz(s.katalog / "research58" / "DU-2000-5.tj-2024-7.txt", tresc)


def test_przyjecie_sprawdz_daje_zero_roznic(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    zrodlo = _tekst_ustawy(s)
    _indeks(s.indeks, [("DU-2000-5.tj-2024-7.txt", "DU/2000/5", "DU/2024/7", "2024-02-01")])
    _zbior(s.zbior, [("R1", "DU/2000/5", f"{zrodlo}:6")])

    raport = _przyjmij(s)
    assert raport.przyjete == ("akty/DU-2000-5/DU-2024-7-U",)
    akty_eli.przepisz_sciezki(s.zbior, korzen=s.korzen)

    assert akty_eli.sprawdz(s.korzen).roznice == ()
    tekst = (s.korzen / "akty/DU-2000-5/DU-2024-7-U/tekst.txt").read_bytes()
    assert b"eli: proxy" not in tekst


def test_przyjecie_zmiana_jednego_bajtu_daje_roznice(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    zrodlo = _tekst_ustawy(s)
    _indeks(s.indeks, [("DU-2000-5.tj-2024-7.txt", "DU/2000/5", "DU/2024/7", "2024-02-01")])
    _zbior(s.zbior, [("R1", "DU/2000/5", f"{zrodlo}:6")])
    _przyjmij(s)
    akty_eli.przepisz_sciezki(s.zbior, korzen=s.korzen)

    tekst = s.korzen / "akty/DU-2000-5/DU-2024-7-U/tekst.txt"
    dane = bytearray(tekst.read_bytes())
    dane[-2] = ord("X")
    tekst.write_bytes(bytes(dane))

    roznice = akty_eli.sprawdz(s.korzen).roznice
    assert any("suma tekst.txt nie zgadza się" in r for r in roznice)


def test_numer_linii_po_usunieciu_postepu(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    zrodlo = _tekst_ustawy(s)
    _indeks(s.indeks, [("DU-2000-5.tj-2024-7.txt", "DU/2000/5", "DU/2024/7", "2024-02-01")])
    _zbior(s.zbior, [("R1", "DU/2000/5", f"{zrodlo}:6")])
    _przyjmij(s)
    akty_eli.przepisz_sciezki(s.zbior, korzen=s.korzen)

    wiersz = next(
        w
        for w in _czytaj_tsv(s.korzen / "zbior-sciezki.tsv")
        if w["id"] == "R1"
    )
    assert wiersz["stara_linia"] == "6"
    assert wiersz["nowa_linia"] == "4"
    assert wiersz["nowy_plik"] == "akty/DU-2000-5/DU-2024-7-U/tekst.txt"


def test_ten_sam_akt_dwa_rodzaje_w_osobnych_katalogach(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    u = _zapisz(s.katalog / "research58" / "DU-2026-9.txt", _naglowek("DU", 2026, 9, "U") + "Art. 1.\n")
    t = _zapisz(s.katalog / "research59" / "DU-2026-9.tekst.txt", _naglowek("DU", 2026, 9, "T") + "Art. 1 inaczej.\n")
    _zbior(s.zbior, [("R1", "DU/2000/5", f"{u}:1"), ("R2", "DU/2000/5", f"{t}:1")])

    raport = _przyjmij(s)
    assert sorted(raport.przyjete) == [
        "akty/DU-2000-5/DU-2026-9-T",
        "akty/DU-2000-5/DU-2026-9-U",
    ]


def test_nie_nadpisuje_tekstu_bez_daty_pobrania(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    u = _zapisz(s.katalog / "research58" / "DU-2026-9.txt", _naglowek("DU", 2026, 9, "U") + "Art. 1.\n")
    t = _zapisz(s.katalog / "research59" / "DU-2026-9.tekst.txt", _naglowek("DU", 2026, 9, "U") + "Art. 1 inaczej.\n")
    _zbior(s.zbior, [("R1", "DU/2000/5", f"{u}:1"), ("R2", "DU/2000/5", f"{t}:1")])

    raport = _przyjmij(s)
    assert len(raport.przyjete) == 1
    assert any(powod == "inna suma tego samego tekstu i brak daty pobrania" for _, powod in raport.pominiete)
    assert (s.korzen / "akty/DU-2000-5/DU-2026-9-U/tekst.txt").read_bytes().endswith(b"Art. 1.\n")


def test_tekst_ogloszony_bez_tekstu_jednolitego_bierze_dzien_ogloszenia(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    _zapisz(s.katalog / "research58" / "DU-2026-9.txt", _naglowek("DU", 2026, 9, "O") + "Art. 1.\n")
    _zbior(s.zbior, [])

    _przyjmij(s, ogloszenie=lambda eli: date(2026, 3, 4) if eli == "DU/2026/9" else None)

    meta = _czytaj_json(s.korzen / "akty/DU-2026-9/DU-2026-9-T/meta.json")
    assert meta["stan_prawny"] == "2026-03-04"
    assert meta["eli"] == "DU/2026/9"
    assert meta["rodzaj"] == "T"


def test_null_tylko_w_trzech_polach_meta(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    zrodlo = _tekst_ustawy(s)
    _indeks(s.indeks, [("DU-2000-5.tj-2024-7.txt", "DU/2000/5", "DU/2024/7", "2024-02-01")])
    _zbior(s.zbior, [("R1", "DU/2000/5", f"{zrodlo}:6")])
    _przyjmij(s)
    akty_eli.przepisz_sciezki(s.zbior, korzen=s.korzen)

    meta_plik = s.korzen / "akty/DU-2000-5/DU-2024-7-U/meta.json"
    meta = _czytaj_json(meta_plik)
    meta["eli"] = None
    meta_plik.write_text(_json(meta), encoding="utf-8")

    assert "akty/DU-2000-5/DU-2024-7-U: pole eli bez wartości" in akty_eli.sprawdz(s.korzen).roznice


def test_wycinek_w_tekscie_i_wycinek_w_wycinkach(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    _tekst_ustawy(s)
    _indeks(s.indeks, [("DU-2000-5.tj-2024-7.txt", "DU/2000/5", "DU/2024/7", "2024-02-01")])
    wycinek_w = _zapisz(s.katalog / "research59" / "DU-2024-7.fragment-art1.txt", PROXY_1 + "Art. 1. Stawka wynosi 0.19.\n")
    wycinek_poza = _zapisz(s.katalog / "research59" / "DU-2024-7.fragment-art99.txt", "Art. 99. Nie ma go.\n")
    _zbior(
        s.zbior,
        [
            ("R1", "DU/2000/5", f"{wycinek_w}:2"),
            ("R2", "DU/2000/5", f"{wycinek_poza}:1"),
        ],
    )
    raport = _przyjmij(s)
    assert raport.wycinki == ("DU-2024-7.fragment-art99.txt",)
    assert raport.wycinki_w_tekstach == ("DU-2024-7.fragment-art1.txt",)
    akty_eli.przepisz_sciezki(s.zbior, korzen=s.korzen)
    wiersz = next(w for w in _czytaj_tsv(s.korzen / "zbior-sciezki.tsv") if w["id"] == "R1")
    assert wiersz["nowy_plik"] == "akty/DU-2000-5/DU-2024-7-U/tekst.txt"
    assert wiersz["nowa_linia"] == "4"
    assert akty_eli.sprawdz(s.korzen).roznice == ()


def test_przepisz_sciezki_nie_zmienia_zbior(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    zrodlo = _tekst_ustawy(s)
    _indeks(s.indeks, [("DU-2000-5.tj-2024-7.txt", "DU/2000/5", "DU/2024/7", "2024-02-01")])
    _zbior(s.zbior, [("R1", "DU/2000/5", f"{zrodlo}:6")])
    _przyjmij(s)
    przed = s.zbior.read_bytes()

    akty_eli.przepisz_sciezki(s.zbior, korzen=s.korzen)

    assert s.zbior.read_bytes() == przed


@pytest.mark.parametrize(
    "argumenty",
    [
        ["sprawdz"],
        ["przepisz_sciezki", "zbior.tsv"],
        ["brzmienia"],
        ["przyjmij", "zrodla", "--indeks", "indeks.tsv", "--zbior", "zbior.tsv"],
    ],
)
def test_bez_zmiennej_katalogu_kod_2_i_komunikat(
    argumenty: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(ZMIENNA, raising=False)

    assert akty_eli.main(argumenty) == 2
    assert ZMIENNA in capsys.readouterr().err


def test_zmiany_bez_katalogu_tekstow_nie_wymaga_zmiennej(monkeypatch: pytest.MonkeyPatch) -> None:
    # `zmiany` czyta tylko akty.toml i API, więc zmienna mu nie jest potrzebna.
    monkeypatch.delenv(ZMIENNA, raising=False)
    wywolania: list[date] = []
    monkeypatch.setattr(akty_eli, "_zmiany", lambda od: wywolania.append(od) or 0)

    assert akty_eli.main(["zmiany", "--od", "2027-01-01"]) == 0
    assert wywolania == [date(2027, 1, 1)]


def test_zmienna_wskazuje_katalog_tekstow_dla_sprawdz(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Pusty katalog nie ma `akty/`, więc `sprawdz` zgłasza brak i kończy się kodem 1.
    monkeypatch.setenv(ZMIENNA, str(tmp_path))

    assert akty_eli.main(["sprawdz"]) == 1
    assert "brak katalogu akty/" in capsys.readouterr().out


def test_przyjmij_bez_indeksu_i_zbioru_to_blad_argumentow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ZMIENNA, str(tmp_path))

    with pytest.raises(SystemExit) as blad:
        akty_eli.main(["przyjmij", str(tmp_path)])
    assert blad.value.code == 2


def test_akty_reczne_maja_pierwszenstwo_przed_sprzecznym_zbior(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    # Tekst DU/2026/1240 jest w tabeli AKTY_RECZNE. ZBIOR podaje dwa różne akty, więc bez tabeli byłby pominięty.
    plik = _zapisz(s.katalog / "research59" / "DU-2026-1240.txt", _naglowek("DU", 2026, 1240, "U") + "Art. 1.\n")
    _zbior(
        s.zbior,
        [("W1-123", "DU/2003/1255", f"{plik}:1"), ("R2-100", "DU/2003/2255", f"{plik}:1")],
    )

    raport = _przyjmij(s)
    assert raport.przyjete == ("akty/DU-2003-2255/DU-2026-1240-U",)


def _czytaj_tsv(sciezka: Path) -> list[dict[str, str]]:
    import csv

    with sciezka.open(encoding="utf-8", newline="") as f:
        return [dict(w) for w in csv.DictReader(f, delimiter="\t")]


def _czytaj_json(sciezka: Path) -> dict[str, object]:
    import json

    dane = json.loads(sciezka.read_text(encoding="utf-8"))
    assert isinstance(dane, dict)
    return {str(k): v for k, v in dane.items()}


def _json(dane: dict[str, object]) -> str:
    import json

    return json.dumps(dane, ensure_ascii=False, indent=2) + "\n"


@pytest.mark.parametrize("wartosc", ["", "ogloszony"])
def test_rodzaj_w_nazwie_katalogu_musi_byc_u_lub_t(tmp_path: Path, wartosc: str) -> None:
    s = _swiat(tmp_path)
    zrodlo = _tekst_ustawy(s)
    _indeks(s.indeks, [("DU-2000-5.tj-2024-7.txt", "DU/2000/5", "DU/2024/7", "2024-02-01")])
    _zbior(s.zbior, [("R1", "DU/2000/5", f"{zrodlo}:6")])
    _przyjmij(s)
    akty_eli.przepisz_sciezki(s.zbior, korzen=s.korzen)
    meta_plik = s.korzen / "akty/DU-2000-5/DU-2024-7-U/meta.json"
    meta = _czytaj_json(meta_plik)
    meta["rodzaj"] = wartosc
    meta_plik.write_text(_json(meta), encoding="utf-8")

    roznice = akty_eli.sprawdz(s.korzen).roznice
    assert any("spoza U i T" in r or "nazwa katalogu" in r for r in roznice)


# --- FC-8: wynik „nie odczytano” bez sieci ---

def _atrapa_api(zepsute: tuple[str, ...]):
    """Dla zepsutych aktów API nie odpowiada, dla reszty daje pusty wynik bez zmieniających."""

    def pobierz(adres: str) -> object:
        for eli in zepsute:
            if adres.startswith(f"{akty_eli.ADRES_API_ELI}/{eli}"):
                raise OSError("brak połączenia z API ELI")
        return {
            "publisher": "DU",
            "year": 1991,
            "pos": 350,
            "title": "Ustawa testowa",
            "promulgation": "1991-01-01",
            "items": [],
            "count": 0,
        }

    return pobierz


def _zmiany_bez_sieci(tmp_path: Path, zepsute: tuple[str, ...]) -> akty_eli.RaportZmian:
    plik = tmp_path / "akty.toml"
    plik.write_text('[[akt]]\neli = "DU/1998/887"\n\n[[akt]]\neli = "DU/1991/350"\n', encoding="utf-8")
    return akty_eli.zmiany(
        date(2026, 12, 15),
        akty=plik,
        frazy=(),
        dzisiaj=date(2027, 1, 1),
        pobierz=_atrapa_api(zepsute),
        pauza=lambda _s: None,
    )


def test_akt_bez_odpowiedzi_api_dostaje_nie_odczytano_a_nie_bez_zmian(tmp_path: Path) -> None:
    raport = _zmiany_bez_sieci(tmp_path, ("DU/1998/887",))
    wyniki = {a.eli: a for a in raport.akty}
    assert wyniki["DU/1998/887"].wynik == "nie odczytano"
    assert wyniki["DU/1998/887"].zmieniajace == ()
    assert "API ELI" in wyniki["DU/1998/887"].powod
    assert wyniki["DU/1991/350"].wynik == "bez zmian"


def test_nie_odczytano_jest_w_wierszach_tsv(tmp_path: Path) -> None:
    wiersze = akty_eli.wiersze_zmian(_zmiany_bez_sieci(tmp_path, ("DU/1998/887",)))
    (wiersz,) = [w for w in wiersze if w[1] == "DU/1998/887"]
    assert wiersz[3] == "nie odczytano"


def test_kod_wyjscia_1_gdy_cos_nie_odczytano(tmp_path: Path) -> None:
    assert akty_eli.kod_wyjscia(_zmiany_bez_sieci(tmp_path, ("DU/1998/887",))) == 1


def test_kod_wyjscia_0_gdy_wszystko_odczytano(tmp_path: Path) -> None:
    assert akty_eli.kod_wyjscia(_zmiany_bez_sieci(tmp_path, ())) == 0


_WYKAZ_DO_SPRAWDZENIA = (
    '[[akt]]\neli = "DU/1998/887"\nsprawdzono = 2026-12-01\n\n'
    '[[akt.tekst]]\neli_tekstu = "DU/1998/887"\nstan_prawny = 2026-06-01\n\n'
    '[[akt]]\neli = "DU/1991/350"\nsprawdzono = 2026-12-01\n'
)


def test_zmiany_nie_odczytano_nie_podnosi_sprawdzono_ani_stan_prawny(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Ścieżka CLI: akt bez odpowiedzi API zachowuje `sprawdzono` i `stan_prawny`, a bez zmian dostaje dzień.
    monkeypatch.setattr(akty_eli, "PRZERWA_ZAPYTAN_S", 0.0)
    plik = tmp_path / "akty.toml"
    plik.write_text(_WYKAZ_DO_SPRAWDZENIA, encoding="utf-8")
    kod = akty_eli._zmiany(
        date(2026, 12, 15), akty=plik, dzisiaj=date(2027, 1, 1), pobierz=_atrapa_api(("DU/1998/887",))
    )
    assert kod == 1
    assert "nie odczytano DU/1998/887" in capsys.readouterr().err
    dane = tomllib.loads(plik.read_text(encoding="utf-8"))
    akt = {a["eli"]: a for a in dane["akt"]}
    assert akt["DU/1998/887"]["sprawdzono"] == date(2026, 12, 1)
    assert akt["DU/1998/887"]["tekst"][0]["stan_prawny"] == date(2026, 6, 1)
    assert akt["DU/1991/350"]["sprawdzono"] == date(2027, 1, 1)


def test_podnies_sprawdzono_tylko_w_gore_i_dopisuje_brakujace(tmp_path: Path) -> None:
    plik = tmp_path / "akty.toml"
    plik.write_text(
        'stan_prawny = 2026-12-15\n\n[[akt]]\neli = "DU/1"\nsprawdzono = 2026-12-01\n\n'
        '[[akt]]\neli = "DU/2"\nsprawdzono = 2027-02-01\n\n'
        '[[akt]]\neli = "DU/3"\n\n[[akt.tekst]]\neli_tekstu = "DU/3"\nstan_prawny = 2026-01-01\n',
        encoding="utf-8",
    )
    zmienione = akty_eli.podnies_sprawdzono(plik, ["DU/1", "DU/2", "DU/3"], date(2027, 1, 1))
    assert zmienione == ("DU/1", "DU/3")
    dane = tomllib.loads(plik.read_text(encoding="utf-8"))
    assert [a.get("sprawdzono") for a in dane["akt"]] == [date(2027, 1, 1), date(2027, 2, 1), date(2027, 1, 1)]
    assert dane["akt"][2]["tekst"][0]["stan_prawny"] == date(2026, 1, 1)
    assert dane["stan_prawny"] == date(2026, 12, 15)


def test_podnies_sprawdzono_bez_dopasowania_nie_zmienia_pliku(tmp_path: Path) -> None:
    plik = tmp_path / "akty.toml"
    tresc = '[[akt]]\neli = "DU/1"\nsprawdzono = 2026-12-01\n'
    plik.write_text(tresc, encoding="utf-8")
    assert akty_eli.podnies_sprawdzono(plik, ["DU/9"], date(2027, 1, 1)) == ()
    assert plik.read_text(encoding="utf-8") == tresc


def test_brzmienie_z_blednej_czcionki_pdf_nie_trafia_do_zapisu(tmp_path: Path) -> None:
    katalog = tmp_path / "akty" / "DU-2002-1692" / "DU-2002-1692-T"
    katalog.mkdir(parents=True)
    (katalog / "tekst.txt").write_text(
        "§ 6. 1. Zdanie.\n2. Warto\u00caci stóp procentowych.\n§ 7. Inny paragraf.\n", encoding="utf-8"
    )
    # Wydanie bez mapy poprawek (DU/2025/1874 nie jest w POPRAWKI_MAGAZYNU): zepsuty znak musi dać sprawę.
    teksty = (akty_eli.TekstWykazu("DU/2025/1874", date(2025, 12, 30), "akty/DU-2002-1692/DU-2002-1692-T/tekst.txt"),)
    wynik = akty_eli._wersje_jednostki("§ 6 ust. 2", teksty, tmp_path)
    assert isinstance(wynik, str)
    assert "błędnego kodowania PDF" in wynik


def test_zapisane_brzmienia_w_repo_nie_maja_artefaktow_pdf() -> None:
    from _jednostki import normalizuj_zrodlo, zepsute_kodowanie

    katalog = Path(__file__).resolve().parents[1] / "eliczydlo" / "przepisy" / "jednostki"
    for plik in sorted(katalog.glob("*.toml")):
        for jednostka, wersje in akty_eli._czytaj_zapis(plik).items():
            for wersja in wersje:
                assert zepsute_kodowanie(wersja.tresc) is None, f"{plik.name} {jednostka}"
                assert normalizuj_zrodlo(wersja.tresc).strip() == wersja.tresc, f"{plik.name} {jednostka}"


def test_blad_kodowania_magazynu_dla_dU_2002_1692_jest_poprawiany() -> None:
    assert akty_eli.popraw_magazyn("DU/2002/1692", "2. WartoÊci stóp") == "2. Wartości stóp"
    assert akty_eli.popraw_magazyn("DU/2025/1874", "2. WartoÊci stóp") == "2. WartoÊci stóp"


def test_jednostka_dodana_nowelizacja_nie_ma_wersji_sprzed_niej(tmp_path: Path) -> None:
    """Starsze wydanie nie ma § 2b, bo nowelizacja go dodała. Wersja zaczyna się od nowszego wydania, nie od sprawy."""
    for nazwa, tekst in [
        ("stary.txt", "Art. 81. § 1. Tekst.\n§ 2. Inny.\nArt. 82. Dalej.\n"),
        ("nowy.txt", "Art. 81. § 1. Tekst.\n§ 2b. Nowy paragraf.\n§ 2. Inny.\nArt. 82. Dalej.\n"),
    ]:
        (tmp_path / nazwa).write_text(tekst, encoding="utf-8")
    teksty = (
        akty_eli.TekstWykazu("DU/1", date(2025, 1, 1), "stary.txt"),
        akty_eli.TekstWykazu("DU/2", date(2026, 4, 21), "nowy.txt"),
    )
    wynik = akty_eli._wersje_jednostki("art. 81 § 2b", teksty, tmp_path)
    assert not isinstance(wynik, str)
    assert [(w.od, w.eli_tekstu) for w in wynik] == [(date(2026, 4, 21), "DU/2")]
    assert wynik[0].tresc == "§ 2b. Nowy paragraf."


def test_jednostka_znikajaca_w_nowszym_wydaniu_to_sprawa(tmp_path: Path) -> None:
    """Jednostka była, a w nowszym wydaniu jej nie ma: nie wolno po cichu zostawić wersji otwartej."""
    (tmp_path / "stary.txt").write_text("Art. 81. § 1. Tekst.\n§ 2b. Był.\nArt. 82. Dalej.\n", encoding="utf-8")
    (tmp_path / "nowy.txt").write_text("Art. 81. § 1. Tekst.\nArt. 82. Dalej.\n", encoding="utf-8")
    teksty = (
        akty_eli.TekstWykazu("DU/1", date(2025, 1, 1), "stary.txt"),
        akty_eli.TekstWykazu("DU/2", date(2026, 4, 21), "nowy.txt"),
    )
    wynik = akty_eli._wersje_jednostki("art. 81 § 2b", teksty, tmp_path)
    assert isinstance(wynik, str)
    assert "jednostki nie wycięto" in wynik


def test_magazyn_2002_1692_z_bledem_kodowania_daje_wersje_po_poprawce(tmp_path: Path) -> None:
    """Droga `popraw_magazyn`: ten sam zepsuty tekst DU/2002/1692 po mapie poprawek daje wersję bez sprawy."""
    katalog = tmp_path / "akty" / "DU-2002-1692" / "DU-2002-1692-T"
    katalog.mkdir(parents=True)
    (katalog / "tekst.txt").write_text(
        "§ 6. 1. Zdanie.\n2. Warto\u00caci stóp procentowych.\n§ 7. Inny paragraf.\n", encoding="utf-8"
    )
    teksty = (akty_eli.TekstWykazu("DU/2002/1692", date(2002, 11, 30), "akty/DU-2002-1692/DU-2002-1692-T/tekst.txt"),)
    wynik = akty_eli._wersje_jednostki("\u00a7 6 ust. 2", teksty, tmp_path)
    assert not isinstance(wynik, str)
    assert wynik[0].tresc == "2. Wartości stóp procentowych."



# Fragment DU/2026/1801: art. 1 pkt 10 uchyla art. 60 ust. 2 i 3, art. 14 pkt 2 daje 1.10.2027 dla pkt 9–13 i 15–20.
NOWELIZACJA = (
    "Art. 1. W ustawie z dnia 1 marca 2018 r. wprowadza się zmiany:\n"
    "9) w art. 59 ust. 1 pkt 2 otrzymuje brzmienie:\n"
    "10) w art. 60 uchyla się ust. 2 i 3;\n"
    "Art. 2. Wykonanie ustawy powierza się ministrowi.\n"
    "Art. 14. Ustawa wchodzi w życie z dniem 1 stycznia 2027 r., z wyjątkiem:\n"
    "1)   art. 1 pkt 21 w zakresie art. 71g ust. 1 pkt 1–5, 8 i 11, pkt 22–25, które wchodzą w życie z dniem 1 kwietnia 2027 r.;\n"
    "2)   art. 1 pkt 9–13, 15–20, 46 i pkt 47 w zakresie art. 180b, art. 3, art. 6, art. 7 oraz art. 13, które wchodzą w życie z dniem\n"
    "     1 października 2027 r.;\n"
    "3)   art. 1 pkt 21 w zakresie art. 71b pkt 2, które wchodzą w życie z dniem 1 stycznia 2028 r.\n"
)


def _art_60_z_uchyleniem(tmp_path: Path, nowelizacja: str = NOWELIZACJA) -> tuple[akty_eli.TekstWykazu, ...]:
    katalog = tmp_path / "akty" / "DU-2018-723" / "DU-2025-644-U"
    katalog.mkdir(parents=True)
    (katalog / "tekst.txt").write_text(
        "Art. 60. 1. Pierwszy ustęp.\n2. Do biegu terminów nie wlicza się sobót.\n3. Trzeci ustęp.\n", encoding="utf-8"
    )
    katalog_nowelizacji = tmp_path / "akty" / "DU-2026-1801" / "DU-2026-1801-T"
    katalog_nowelizacji.mkdir(parents=True)
    (katalog_nowelizacji / "tekst.txt").write_text(nowelizacja, encoding="utf-8")
    return (
        akty_eli.TekstWykazu("DU/2025/644", date(2025, 4, 25), "akty/DU-2018-723/DU-2025-644-U/tekst.txt"),
        akty_eli.TekstWykazu(
            "DU/2026/1801", date(2026, 12, 29), "akty/DU-2026-1801/DU-2026-1801-T/tekst.txt", nowelizacja=True
        ),
    )


def test_uchylenie_z_nowelizacji_konczy_wersje_od_dnia_wejscia(tmp_path: Path) -> None:
    # DU/2026/1801 art. 1 pkt 10 i art. 14 pkt 2: uchylenie art. 60 ust. 2 od 1.10.2027 kończy wersję, nie tworzy nowej.
    wynik = akty_eli._wersje_jednostki("art. 60 ust. 2", _art_60_z_uchyleniem(tmp_path), tmp_path)
    assert not isinstance(wynik, str)
    assert len(wynik) == 1
    assert (wynik[0].od, wynik[0].do, wynik[0].eli_tekstu) == (date(2025, 4, 25), date(2027, 9, 30), "DU/2025/644")
    assert wynik[0].tresc == "2. Do biegu terminów nie wlicza się sobót."


def test_uchylenie_ust_3_z_tego_samego_punktu(tmp_path: Path) -> None:
    assert akty_eli.dzien_uchylenia_z_nowelizacji(NOWELIZACJA, "art. 60 ust. 3") == date(2027, 10, 1)


def test_nieuchylona_jednostka_nie_zmienia_wersji(tmp_path: Path) -> None:
    assert akty_eli.dzien_uchylenia_z_nowelizacji(NOWELIZACJA, "art. 60 ust. 1") is None
    wynik = akty_eli._wersje_jednostki("art. 60 ust. 1", _art_60_z_uchyleniem(tmp_path), tmp_path)
    assert not isinstance(wynik, str)
    assert (len(wynik), wynik[0].do) == (1, None)


def test_uchylenie_bez_daty_w_art_14_to_sprawa(tmp_path: Path) -> None:
    bez_daty = NOWELIZACJA.replace("2)   art. 1 pkt 9–13, 15–20", "2)   art. 1 pkt 30")
    wynik = akty_eli._wersje_jednostki("art. 60 ust. 2", _art_60_z_uchyleniem(tmp_path, bez_daty), tmp_path)
    assert isinstance(wynik, str)
    assert "brak daty wejścia w życie pkt 10" in wynik


def test_wykaz_czyta_flage_nowelizacji(tmp_path: Path) -> None:
    (tmp_path / "akty.toml").write_text(
        "[[akt]]\n"
        'eli = "DU/2018/723"\n'
        "[[akt.tekst]]\n"
        'eli_tekstu = "DU/2026/1801"\n'
        'rodzaj = "T"\n'
        "stan_prawny = 2026-12-29\n"
        'plik = "akty/DU-2026-1801/DU-2026-1801-T/tekst.txt"\n'
        "nowelizacja = true\n",
        encoding="utf-8",
    )
    (tekst,) = akty_eli._wykaz_tekstow(tmp_path / "akty.toml")["DU/2018/723"]
    assert tekst.nowelizacja is True


def test_naglowek_paragrafu_i_lamanie_wiersza_nie_sa_zmiana_tresci() -> None:
    # Zapis trzyma nagłówek `§ 1.` w części wersji, wycięcie z PDF nie. To nie jest zmiana brzmienia.
    zapisana = akty_eli.Wersja(date(2023, 12, 5), None, date(2024, 1, 1), "DU/2024/18", "Jeżeli podwyższenie\nkapitału.")
    odczytana = akty_eli.Wersja(
        date(2023, 12, 5), None, date(2024, 1, 1), "DU/2024/18", "§ 1. Jeżeli podwyższenie kapitału."
    )
    assert akty_eli._ta_sama_wersja((zapisana,), (odczytana,))
    assert not akty_eli._zmieniona_tresc((zapisana,), (odczytana,))


def test_dwie_wersje_zapisane_i_jedna_odczytana_to_nie_ta_sama_wersja() -> None:
    # Duplikat z zapisu (ta sama treść w dwóch wersjach) znika przy zapisie: wersje różnią się liczbą.
    a = akty_eli.Wersja(date(2024, 12, 4), None, date(2024, 12, 4), "DU/2024/1837", "Tekst.")
    b = akty_eli.Wersja(date(2026, 3, 19), None, date(2026, 3, 19), "DU/2026/478", "Tekst.")
    assert not akty_eli._ta_sama_wersja((a, b), (a,))


def test_wiersz_z_pdf_w_zdaniu_nie_tworzy_drugiej_wersji(tmp_path: Path) -> None:
    # Ta sama treść z innym łamaniem wiersza w PDF to jedna wersja, nie zmiana brzmienia.
    for nazwa, tekst in (
        ("1", "Art. 60. 1. Pierwszy.\n2. Do biegu terminów\nnie wlicza się sobót.\n3. Trzeci.\n"),
        ("2", "Art. 60. 1. Pierwszy.\n2. Do biegu terminów nie wlicza się sobót.\n3. Trzeci.\n"),
    ):
        katalog = tmp_path / "akty" / "X" / nazwa
        katalog.mkdir(parents=True)
        (katalog / "tekst.txt").write_text(tekst, encoding="utf-8")
    teksty = (
        akty_eli.TekstWykazu("DU/2019/1", date(2019, 1, 1), "akty/X/1/tekst.txt"),
        akty_eli.TekstWykazu("DU/2020/1", date(2020, 1, 1), "akty/X/2/tekst.txt"),
    )
    wynik = akty_eli._wersje_jednostki("art. 60 ust. 2", teksty, tmp_path)
    assert not isinstance(wynik, str)
    assert len(wynik) == 1
    assert (wynik[0].od, wynik[0].do) == (date(2019, 1, 1), None)
