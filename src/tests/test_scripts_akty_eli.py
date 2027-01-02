"""Testy `scripts/akty_eli.py` na małych fikcyjnych plikach w katalogu tymczasowym.

Nie dotykają prawdziwego katalogu tekstów ani prawdziwych źródeł: każdy test buduje własny świat w `tmp_path`.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import akty_eli  # noqa: E402

ZMIENNA = "ELICZYDLO_AKTY_ELI"

PROXY_1 = "10:46:42 eli: proxy 1/4\n"
PROXY_2 = "10:46:44 eli: proxy 2/4\n"


def _zapisz_z_meta(katalog: Path, tresc: str) -> None:
    """Tekst z `meta.json` jak po `przyjmij`: suma w meta zgadza się z `tekst.txt`."""
    katalog.mkdir(parents=True, exist_ok=True)
    dane = tresc.encode("utf-8")
    (katalog / "tekst.txt").write_bytes(dane)
    (katalog / "meta.json").write_text(json.dumps({"sha256_txt": hashlib.sha256(dane).hexdigest()}), encoding="utf-8")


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


# --- wynik „nie odczytano” bez sieci ---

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


# Akt DU/1991/350 ma `sprawdzono` dzień przed `--od`. Dawniej 2026-12-01 przechodziło bez sprawdzenia luki 15 grudnia,
# więc test utrwalał błąd. Teraz 2026-12-14 daje przypadek graniczny: sprawdzono sprzed `--od` o jeden dzień nie zostawia luki.
_WYKAZ_DO_SPRAWDZENIA = (
    '[[akt]]\neli = "DU/1998/887"\nsprawdzono = 2026-12-01\n\n'
    '[[akt.tekst]]\neli_tekstu = "DU/1998/887"\nstan_prawny = 2026-06-01\n\n'
    '[[akt]]\neli = "DU/1991/350"\nsprawdzono = 2026-12-14\n'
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
    _zapisz_z_meta(
        tmp_path / "akty" / "DU-2002-1692" / "DU-2002-1692-T",
        "§ 6. 1. Zdanie.\n2. Warto\u00caci stóp procentowych.\n§ 7. Inny paragraf.\n",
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
    for katalog, tekst in [
        ("stary", "Art. 81. § 1. Tekst.\n§ 2. Inny.\nArt. 82. Dalej.\n"),
        ("nowy", "Art. 81. § 1. Tekst.\n§ 2b. Nowy paragraf.\n§ 2. Inny.\nArt. 82. Dalej.\n"),
    ]:
        _zapisz_z_meta(tmp_path / katalog, tekst)
    teksty = (
        akty_eli.TekstWykazu("DU/1", date(2025, 1, 1), "stary/tekst.txt"),
        akty_eli.TekstWykazu("DU/2", date(2026, 4, 21), "nowy/tekst.txt"),
    )
    wynik = akty_eli._wersje_jednostki("art. 81 § 2b", teksty, tmp_path)
    assert not isinstance(wynik, str)
    assert [(w.od, w.eli_tekstu) for w in wynik] == [(date(2026, 4, 21), "DU/2")]
    assert wynik[0].tresc == "§ 2b. Nowy paragraf."


def test_jednostka_znikajaca_w_nowszym_wydaniu_to_sprawa(tmp_path: Path) -> None:
    """Jednostka była, a w nowszym wydaniu jej nie ma: nie wolno po cichu zostawić wersji otwartej."""
    _zapisz_z_meta(tmp_path / "stary", "Art. 81. § 1. Tekst.\n§ 2b. Był.\nArt. 82. Dalej.\n")
    _zapisz_z_meta(tmp_path / "nowy", "Art. 81. § 1. Tekst.\nArt. 82. Dalej.\n")
    teksty = (
        akty_eli.TekstWykazu("DU/1", date(2025, 1, 1), "stary/tekst.txt"),
        akty_eli.TekstWykazu("DU/2", date(2026, 4, 21), "nowy/tekst.txt"),
    )
    wynik = akty_eli._wersje_jednostki("art. 81 § 2b", teksty, tmp_path)
    assert isinstance(wynik, str)
    assert "jednostki nie wycięto" in wynik


def test_magazyn_2002_1692_z_bledem_kodowania_daje_wersje_po_poprawce(tmp_path: Path) -> None:
    """Droga `popraw_magazyn`: ten sam zepsuty tekst DU/2002/1692 po mapie poprawek daje wersję bez sprawy."""
    _zapisz_z_meta(
        tmp_path / "akty" / "DU-2002-1692" / "DU-2002-1692-T",
        "§ 6. 1. Zdanie.\n2. Warto\u00caci stóp procentowych.\n§ 7. Inny paragraf.\n",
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
    _zapisz_z_meta(katalog, "Art. 60. 1. Pierwszy ustęp.\n2. Do biegu terminów nie wlicza się sobót.\n3. Trzeci ustęp.\n")
    _zapisz_z_meta(tmp_path / "akty" / "DU-2026-1801" / "DU-2026-1801-T", nowelizacja)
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
        _zapisz_z_meta(tmp_path / "akty" / "X" / nazwa, tekst)
    teksty = (
        akty_eli.TekstWykazu("DU/2019/1", date(2019, 1, 1), "akty/X/1/tekst.txt"),
        akty_eli.TekstWykazu("DU/2020/1", date(2020, 1, 1), "akty/X/2/tekst.txt"),
    )
    wynik = akty_eli._wersje_jednostki("art. 60 ust. 2", teksty, tmp_path)
    assert not isinstance(wynik, str)
    assert len(wynik) == 1
    assert (wynik[0].od, wynik[0].do) == (date(2019, 1, 1), None)


# --- `sprawdzono` nie przeskakuje luki i nie idzie z przyszłości ---


def test_zmiany_nie_podnosi_sprawdzono_przez_luke(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Sprawdzono 1 grudnia, a --od 15 grudnia: dni między nimi nie były sprawdzone, więc data nie idzie do dziś.
    monkeypatch.setattr(akty_eli, "PRZERWA_ZAPYTAN_S", 0.0)
    plik = tmp_path / "akty.toml"
    plik.write_text('[[akt]]\neli = "DU/1991/350"\nsprawdzono = 2026-12-01\n', encoding="utf-8")

    kod = akty_eli._zmiany(date(2026, 12, 15), akty=plik, dzisiaj=date(2027, 1, 1), pobierz=_atrapa_api(()))

    assert kod == 1
    assert "zostawia lukę" in capsys.readouterr().err
    assert tomllib.loads(plik.read_text(encoding="utf-8"))["akt"][0]["sprawdzono"] == date(2026, 12, 1)


def _atrapa_bez_api(adres: str) -> object:
    raise AssertionError(f"przy złym --od API nie powinno być pytane: {adres}")


def test_zmiany_odmawia_od_z_przyszlosci(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plik = tmp_path / "akty.toml"
    tresc = '[[akt]]\neli = "DU/1991/350"\nsprawdzono = 2026-12-01\n'
    plik.write_text(tresc, encoding="utf-8")

    kod = akty_eli._zmiany(date(2027, 1, 2), akty=plik, dzisiaj=date(2027, 1, 1), pobierz=_atrapa_bez_api)

    assert kod == 2
    assert "jest po dniu sprawdzenia" in capsys.readouterr().err
    assert plik.read_text(encoding="utf-8") == tresc


def test_zmiany_podnosi_sprawdzono_gdy_od_jest_dniem_po_nim(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(akty_eli, "PRZERWA_ZAPYTAN_S", 0.0)
    plik = tmp_path / "akty.toml"
    plik.write_text('[[akt]]\neli = "DU/1991/350"\nsprawdzono = 2026-12-14\n', encoding="utf-8")

    kod = akty_eli._zmiany(date(2026, 12, 15), akty=plik, dzisiaj=date(2027, 1, 1), pobierz=_atrapa_api(()))

    assert kod == 0
    assert tomllib.loads(plik.read_text(encoding="utf-8"))["akt"][0]["sprawdzono"] == date(2027, 1, 1)


def test_podnies_sprawdzono_czyta_linie_z_komentarzem(tmp_path: Path) -> None:
    # Linia `eli = "..." # uwaga` dawniej nie pasowała, więc akt został po cichu bez podniesienia.
    plik = tmp_path / "akty.toml"
    plik.write_text('[[akt]]\neli = "DU/1" # uwaga o źródle\nsprawdzono = 2026-12-01\n', encoding="utf-8")

    assert akty_eli.podnies_sprawdzono(plik, ["DU/1"], date(2027, 1, 1)) == ("DU/1",)
    assert tomllib.loads(plik.read_text(encoding="utf-8"))["akt"][0]["sprawdzono"] == date(2027, 1, 1)


def test_zmiany_bez_sprawdzono_nie_podnosi_i_daje_kod_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(akty_eli, "PRZERWA_ZAPYTAN_S", 0.0)
    plik = tmp_path / "akty.toml"
    tresc = '[[akt]]\neli = "DU/1991/350"\n'
    plik.write_text(tresc, encoding="utf-8")

    kod = akty_eli._zmiany(date(2026, 12, 15), akty=plik, dzisiaj=date(2027, 1, 1), pobierz=_atrapa_api(()))

    assert kod == 1
    assert "brak sprawdzono w akty.toml" in capsys.readouterr().err
    assert plik.read_text(encoding="utf-8") == tresc


# --- Akty uchylające i brak daty ogłoszenia nie są ciszą ---

_OD_ZMIAN = date(2026, 12, 15)


def _meta_aktu(eli: str, ogloszono: str | None) -> dict[str, object]:
    pub, rok, poz = eli.split("/")
    meta: dict[str, object] = {"publisher": pub, "year": int(rok), "pos": int(poz), "title": "Ustawa testowa"}
    if ogloszono is not None:
        meta["promulgation"] = ogloszono
    return meta


def _odnosnik_aktu(eli: str, ogloszono: str | None, data: str | None = None) -> dict[str, object]:
    wpis: dict[str, object] = {"act": _meta_aktu(eli, ogloszono)}
    if data is not None:
        wpis["date"] = data
    return wpis


def _odpowiedzi_aktu(meta: dict[str, object], odnosniki: dict[str, object]) -> Callable[[str], object]:
    """Odpowiedzi ELI dla jednego aktu: metadane, odnośniki i puste listy roczne dzienników."""

    def pobierz(adres: str) -> object:
        czesci = adres.removeprefix(f"{akty_eli.ADRES_API_ELI}/").split("/")
        if len(czesci) == 2:
            return {"count": 0, "items": []}
        return odnosniki if czesci[-1] == "references" else meta

    return pobierz


def _zmiany_jednego_aktu(
    tmp_path: Path, eli: str, meta: dict[str, object], odnosniki: dict[str, object]
) -> akty_eli.RaportZmian:
    plik = tmp_path / "akty.toml"
    plik.write_text(f'[[akt]]\neli = "{eli}"\n', encoding="utf-8")
    return akty_eli.zmiany(
        _OD_ZMIAN,
        akty=plik,
        frazy=(),
        dzisiaj=date(2027, 1, 1),
        pobierz=_odpowiedzi_aktu(meta, odnosniki),
        pauza=lambda _s: None,
    )


def test_akt_uchylajacy_od_dnia_od_jest_zmiana_i_trafia_do_wierszy(tmp_path: Path) -> None:
    eli = "DU/1998/887"
    raport = _zmiany_jednego_aktu(
        tmp_path, eli, _meta_aktu(eli, "2019-05-01"), {"Akty uchylające": [_odnosnik_aktu("DU/2018/650", "2026-12-20")]}
    )
    wynik = raport.akty[0]
    assert wynik.wynik == "zmieniony"
    assert [(z.akt.eli, z.uchyla) for z in wynik.zmieniajace] == [("DU/2018/650", True)]
    assert [(w[0], w[1], w[4]) for w in akty_eli.wiersze_zmian(raport) if w[0] == "uchylenie"] == [
        ("uchylenie", eli, "DU/2018/650")
    ]


def test_zmieniajacy_bez_promulgation_to_nie_odczytano(tmp_path: Path) -> None:
    eli = "DU/1998/887"
    raport = _zmiany_jednego_aktu(
        tmp_path, eli, _meta_aktu(eli, "2019-05-01"), {"Akty zmieniające": [_odnosnik_aktu("DU/2026/9", None, "2027-01-02")]}
    )
    assert raport.akty[0].wynik == "nie odczytano"
    assert "bez dnia ogłoszenia" in raport.akty[0].powod


def test_akt_bez_promulgation_to_nie_odczytano(tmp_path: Path) -> None:
    eli = "DU/1998/887"
    raport = _zmiany_jednego_aktu(tmp_path, eli, _meta_aktu(eli, None), {})
    assert raport.akty[0].wynik == "nie odczytano"
    assert "promulgation" in raport.akty[0].powod


# --- Uchylenie ustępu, zakresu, artykułu i innej formy; nierozpoznana forma w art. 1 to sprawa ---


def _nowelizacja_z(zmiana: str) -> str:
    """Fragment DU/2026/1801 z punktem 10 artykułu 1 podmienionym na `zmiana`."""
    return NOWELIZACJA.replace("10) w art. 60 uchyla się ust. 2 i 3;", zmiana)


def test_uchylenie_z_kropka_na_koncu_punktu() -> None:
    nowelizacja = _nowelizacja_z("10) w art. 60 uchyla się ust. 2 i 3.")
    assert akty_eli.dzien_uchylenia_z_nowelizacji(nowelizacja, "art. 60 ust. 3") == date(2027, 10, 1)


def test_uchylenie_zakresu_ustepow() -> None:
    nowelizacja = _nowelizacja_z("10) w art. 60 uchyla się ust. 2–3;")
    assert akty_eli.dzien_uchylenia_z_nowelizacji(nowelizacja, "art. 60 ust. 2") == date(2027, 10, 1)
    assert akty_eli.dzien_uchylenia_z_nowelizacji(nowelizacja, "art. 60 ust. 1") is None


def test_zakres_ustepow_odwrocony_to_blad() -> None:
    nowelizacja = _nowelizacja_z("10) w art. 60 uchyla się ust. 3–2;")
    with pytest.raises(ValueError, match="zakres ustępów odwrócony"):
        akty_eli.dzien_uchylenia_z_nowelizacji(nowelizacja, "art. 60 ust. 2")


def test_uchylenie_ustepu_obejmuje_jego_jednostki_podrzedne() -> None:
    assert akty_eli.dzien_uchylenia_z_nowelizacji(NOWELIZACJA, "art. 60 ust. 2 pkt 1") == date(2027, 10, 1)


def test_uchylenie_calego_artykulu_obejmuje_jego_ustepy() -> None:
    nowelizacja = _nowelizacja_z("10) w art. 60 uchyla się;")
    assert akty_eli.dzien_uchylenia_z_nowelizacji(nowelizacja, "art. 60 ust. 1") == date(2027, 10, 1)


def test_stopka_strony_nie_skleja_punktow_nowelizacji() -> None:
    # Stopka wydruku PDF stoi przed kolejnym punktem. Bez jej usunięcia punkt 10 zlewa się z punktem 11,
    # a uchylenie ustępu 1 w punkcie 11 wygląda jak nierozpoznana forma uchylenia art. 60.
    zmiana = (
        "10) w art. 60 uchyla się ust. 2 i 3;\n2026-12-30 ©Kancelaria Sejmu   s. 3/21\f"
        "©Kancelaria Sejmu   s. 4/21\n11) w art. 70: b) uchyla się ust. 3;"
    )
    nowelizacja = _nowelizacja_z(zmiana)
    assert akty_eli.dzien_uchylenia_z_nowelizacji(nowelizacja, "art. 60 ust. 2") == date(2027, 10, 1)
    assert akty_eli.dzien_uchylenia_z_nowelizacji(nowelizacja, "art. 60 ust. 1") is None


@pytest.mark.parametrize(
    "zmiana",
    [
        "10) w art. 60 uchyla się pkt 1;",
        "10) w art. 60 ust. 2 pkt 1 uchyla się;",
        "10) w art. 60 ust. 2 uchyla się pkt 1;",
    ],
)
def test_uchylenie_w_innej_formie_to_sprawa(tmp_path: Path, zmiana: str) -> None:
    wynik = akty_eli._wersje_jednostki("art. 60 ust. 2", _art_60_z_uchyleniem(tmp_path, _nowelizacja_z(zmiana)), tmp_path)
    assert isinstance(wynik, str)
    assert "nierozpoznanej formie" in wynik


def test_uchylenie_artykulu_z_podobnym_numerem_nie_dotyczy_tego() -> None:
    nowelizacja = _nowelizacja_z("10) w art. 60a uchyla się ust. 2;")
    assert akty_eli.dzien_uchylenia_z_nowelizacji(nowelizacja, "art. 60 ust. 2") is None


def test_nowelizacja_z_dwoma_ukladami_zmian_to_sprawa() -> None:
    nowelizacja = NOWELIZACJA.replace("9) w art. 59", "wprowadza się zmiany; 9) w art. 59", 1)
    with pytest.raises(ValueError, match="jednego układu zmian"):
        akty_eli.dzien_uchylenia_z_nowelizacji(nowelizacja, "art. 60 ust. 2")


# --- Zapisany tekst musi zgadzać się z meta.json, zanim z niego się czyta ---


def test_tekst_zmieniony_po_przyjeciu_to_sprawa(tmp_path: Path) -> None:
    katalog = tmp_path / "akty" / "DU-2018-723" / "DU-2025-644-U"
    _zapisz_z_meta(katalog, "Art. 60. 1. Pierwszy ustęp.\n2. Do biegu terminów nie wlicza się sobót.\n3. Trzeci ustęp.\n")
    (katalog / "tekst.txt").write_text("Art. 60. 1. Pierwszy ustęp.\n2. Zmieniony tekst.\n3. Trzeci ustęp.\n", encoding="utf-8")
    teksty = (akty_eli.TekstWykazu("DU/2025/644", date(2025, 4, 25), "akty/DU-2018-723/DU-2025-644-U/tekst.txt"),)

    assert akty_eli._wersje_jednostki("art. 60 ust. 2", teksty, tmp_path) == (
        "suma tekst.txt nie zgadza się z meta.json: DU/2025/644"
    )


def test_tekst_bez_meta_to_sprawa(tmp_path: Path) -> None:
    katalog = tmp_path / "akty" / "DU-2018-723" / "DU-2025-644-U"
    katalog.mkdir(parents=True)
    (katalog / "tekst.txt").write_text("Art. 60. 1. Pierwszy ustęp.\n2. Do biegu.\n", encoding="utf-8")
    teksty = (akty_eli.TekstWykazu("DU/2025/644", date(2025, 4, 25), "akty/DU-2018-723/DU-2025-644-U/tekst.txt"),)

    assert akty_eli._wersje_jednostki("art. 60 ust. 2", teksty, tmp_path) == "brak meta.json obok tekstu: DU/2025/644"


# --- Wycinek z cudzą treścią i zepsute sumy nie są nadpisywane ani liczone od nowa ---


def _wycinek(s: Swiat, nazwa: str, tresc: str) -> Path:
    return _zapisz(s.katalog / "research59" / nazwa, tresc)


def test_wycinek_o_innej_tresci_nie_nadpisuje_zapisu(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    _wycinek(s, "DU-2024-7.fragment-art99.txt", "Art. 99. Pierwotny.\n")
    _przyjmij(s)
    _wycinek(s, "DU-2024-7.fragment-art99.txt", "Art. 99. Inny.\n")

    with pytest.raises(ValueError, match="nie nadpisuje się"):
        _przyjmij(s)
    assert (s.korzen / "wycinki/DU-2024-7.fragment-art99.txt").read_text(encoding="utf-8") == "Art. 99. Pierwotny.\n"


def test_zmieniony_wycinek_na_dysku_blokuje_przyjecie(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    _wycinek(s, "DU-2024-7.fragment-art99.txt", "Art. 99. Pierwotny.\n")
    _przyjmij(s)
    (s.korzen / "wycinki/DU-2024-7.fragment-art99.txt").write_text("Art. 99. Ręcznie zmieniony.\n", encoding="utf-8")

    with pytest.raises(ValueError, match="suma nie zgadza się z SHA256SUMS"):
        _przyjmij(s)


def test_wycinek_bez_sumy_w_katalogu_blokuje_przyjecie(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    _zapisz(s.korzen / "wycinki/obcy.txt", "Art. 1. Obcy.\n")
    _wycinek(s, "DU-2024-7.fragment-art99.txt", "Art. 99. Pierwotny.\n")

    with pytest.raises(ValueError, match="brak sumy w SHA256SUMS"):
        _przyjmij(s)


def test_ponowne_przyjecie_tego_samego_wycinka_nie_zmienia_sum(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    _wycinek(s, "DU-2024-7.fragment-art99.txt", "Art. 99. Pierwotny.\n")
    _przyjmij(s)
    sumy = (s.korzen / "wycinki/SHA256SUMS").read_bytes()

    raport = _przyjmij(s)

    assert raport.wycinki == ("DU-2024-7.fragment-art99.txt",)
    assert (s.korzen / "wycinki/SHA256SUMS").read_bytes() == sumy


def test_utracony_wycinek_z_suma_blokuje_przyjecie(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    _wycinek(s, "DU-2024-7.fragment-art99.txt", "Art. 99. Pierwotny.\n")
    _przyjmij(s)
    sumy = (s.korzen / "wycinki/SHA256SUMS").read_bytes()
    (s.korzen / "wycinki/DU-2024-7.fragment-art99.txt").unlink()

    # Bez tej kontroli przeliczenie sum po cichu zgubiłoby wpis skasowanego wycinka.
    with pytest.raises(ValueError, match="brak pliku"):
        _przyjmij(s)
    assert (s.korzen / "wycinki/SHA256SUMS").read_bytes() == sumy
    assert not (s.korzen / "wycinki/DU-2024-7.fragment-art99.txt").exists()


# --- Pominięcia przy przyjęciu są wypisane z powodem i dają kod 1 ---


def test_przyjecie_wypisuje_pominiete_z_powodem_i_konczy_kodem_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    s = _swiat(tmp_path)
    plik = _zapisz(s.katalog / "research58" / "DU-2026-9.txt", _naglowek("DU", 2026, 9, "U") + "Art. 1.\n")
    _zbior(s.zbior, [("R1", "DU/2000/5", f"{plik}:1"), ("R2", "DU/2001/6", f"{plik}:1")])
    monkeypatch.setenv(ZMIENNA, str(s.korzen))

    kod = akty_eli.main(["przyjmij", str(s.katalog), "--indeks", str(s.indeks), "--zbior", str(s.zbior)])

    assert kod == 1
    assert "pominieto research58/DU-2026-9.txt: sprzeczny akt bazowy w ZBIOR: DU/2000/5, DU/2001/6" in capsys.readouterr().out


def test_przyjecie_duplikatu_nie_daje_kodu_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    s = _swiat(tmp_path)
    tekst = _naglowek("DU", 2026, 9, "U") + "Art. 1.\n"
    u = _zapisz(s.katalog / "research58" / "DU-2026-9.txt", tekst)
    t = _zapisz(s.katalog / "research59" / "DU-2026-9.tekst.txt", tekst)
    _zbior(s.zbior, [("R1", "DU/2000/5", f"{u}:1"), ("R2", "DU/2000/5", f"{t}:1")])
    monkeypatch.setenv(ZMIENNA, str(s.korzen))

    kod = akty_eli.main(["przyjmij", str(s.katalog), "--indeks", str(s.indeks), "--zbior", str(s.zbior)])

    assert kod == 0
    assert "pominieto research59/DU-2026-9.tekst.txt: duplikat: ten sam tekst już przyjęty" in capsys.readouterr().out


# --- Pusty akt bazowy nie tworzy katalogu o poziom płycej ---


def test_pusty_akt_bazowy_w_indeksie_to_powod(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    _zapisz(s.katalog / "research58" / "DU-2026-9.txt", _naglowek("DU", 2026, 9, "U") + "Art. 1.\n")
    _indeks(s.indeks, [("DU-2026-9.txt", "", "DU/2026/9", "2026-03-04")])

    raport = _przyjmij(s)

    assert raport.przyjete == ()
    assert ("research58/DU-2026-9.txt", "indeks podaje pusty akt bazowy") in raport.pominiete
    assert not (s.korzen / "akty").exists()


def test_pusty_akt_eli_w_zbior_to_nieustalony(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    plik = _zapisz(s.katalog / "research58" / "DU-2026-9.txt", _naglowek("DU", 2026, 9, "U") + "Art. 1.\n")
    _zbior(s.zbior, [("R1", "", f"{plik}:1")])

    raport = _przyjmij(s)

    assert raport.przyjete == ()
    assert (
        "research58/DU-2026-9.txt",
        "akt bazowy nieustalony: brak w indeksie, tabeli AKTY_RECZNE i ZBIOR",
    ) in raport.pominiete


def test_sprawdz_zglasza_tekst_o_poziom_za_plytko(tmp_path: Path) -> None:
    korzen = tmp_path / "akty-eli"
    _zapisz_z_meta(korzen / "akty" / "DU-2026-9-U", "Art. 1.\n")

    assert "akty/DU-2026-9-U: tekst poza katalogiem tekstu" in akty_eli.sprawdz(korzen).roznice


def test_sprawdz_zglasza_katalog_tekstu_bez_meta(tmp_path: Path) -> None:
    korzen = tmp_path / "akty-eli"
    katalog = korzen / "akty" / "DU-2000-5" / "DU-2026-9-U"
    katalog.mkdir(parents=True)
    (katalog / "tekst.txt").write_text("Art. 1.\n", encoding="utf-8")

    assert "akty/DU-2000-5/DU-2026-9-U: katalog tekstu bez meta.json" in akty_eli.sprawdz(korzen).roznice


def test_sprawdz_zglasza_plik_poza_katalogiem_aktu(tmp_path: Path) -> None:
    korzen = tmp_path / "akty-eli"
    (korzen / "akty").mkdir(parents=True)
    (korzen / "akty" / "notatka.txt").write_text("fikcyjna notatka\n", encoding="utf-8")

    assert "akty/notatka.txt: plik poza katalogiem aktu" in akty_eli.sprawdz(korzen).roznice


# --- Tekst bez typu adresu dostaje rodzaj T tylko jako HTML samodzielnego aktu z tabeli ---


def test_html_bez_tj_spoza_tabeli_to_odmowa(tmp_path: Path) -> None:
    # DU/2025/111 w AKTY_RECZNE wskazuje inny akt bazowy, więc tekst HTML bez tj nie jest tu samodzielnym aktem.
    s = _swiat(tmp_path)
    _zapisz(s.katalog / "research58" / "DU-2025-111.txt", "# DU 2025 poz. 111 - tekst (z text.html)\n\nArt. 1.\n")

    raport = _przyjmij(s)

    assert raport.przyjete == ()
    assert any(powod.startswith("rodzaj nieustalony") for _, powod in raport.pominiete)


def test_html_samodzielny_z_tabeli_dostaje_rodzaj_t_i_adres_z_api(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    _zapisz(s.katalog / "research58" / "DU-2026-1510.txt", "# DU 2026 poz. 1510 - tekst (z text.html)\n\nArt. 1.\n")

    raport = _przyjmij(s)

    assert raport.przyjete == ("akty/DU-2026-1510/DU-2026-1510-T",)
    meta = _czytaj_json(s.korzen / "akty/DU-2026-1510/DU-2026-1510-T/meta.json")
    assert meta["rodzaj"] == "T"
    assert meta["adres"] == "https://api.sejm.gov.pl/eli/acts/DU/2026/1510/text.html"


# --- Odmowy i kontrole przy przyjmowaniu i sprawdzaniu ---


def test_sprzeczny_akt_bazowy_to_powod(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    plik = _zapisz(s.katalog / "research58" / "DU-2026-9.txt", _naglowek("DU", 2026, 9, "U") + "Art. 1.\n")
    _zbior(s.zbior, [("R1", "DU/2000/5", f"{plik}:1"), ("R2", "DU/2001/6", f"{plik}:1")])

    raport = _przyjmij(s)

    assert ("research58/DU-2026-9.txt", "sprzeczny akt bazowy w ZBIOR: DU/2000/5, DU/2001/6") in raport.pominiete


def test_nieustalony_akt_bazowy_to_powod(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    _zapisz(s.katalog / "research58" / "DU-2026-9.txt", _naglowek("DU", 2026, 9, "U") + "Art. 1.\n")

    raport = _przyjmij(s)

    assert (
        "research58/DU-2026-9.txt",
        "akt bazowy nieustalony: brak w indeksie, tabeli AKTY_RECZNE i ZBIOR",
    ) in raport.pominiete


def test_nieustalony_rodzaj_bez_adresu_i_bez_html(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    _zapisz(s.katalog / "research58" / "DU-2026-1510.txt", "# DU 2026 poz. 1510 - tekst\n\nArt. 1.\n")

    raport = _przyjmij(s)

    assert raport.przyjete == ()
    assert any(powod.startswith("rodzaj nieustalony") for _, powod in raport.pominiete)


def test_zla_nazwa_pliku_to_powod(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    plik = _zapisz(s.katalog / "research58" / "DU-2026-8.txt", _naglowek("DU", 2026, 9, "U") + "Art. 1.\n")
    _zbior(s.zbior, [("R1", "DU/2000/5", f"{plik}:1")])

    raport = _przyjmij(s)

    assert ("research58/DU-2026-8.txt", "nazwa pliku nie zgadza się z nagłówkiem") in raport.pominiete


def _oryginal(s: Swiat, nazwa: str, dzien: date) -> None:
    """Plik oryginału z proxy o dacie modyfikacji `dzien`, czyli dacie pobrania."""
    sciezka = _zapisz(s.oryginaly / nazwa, "oryginal proxy\n")
    godzina = datetime(dzien.year, dzien.month, dzien.day, 12).timestamp()
    os.utime(sciezka, (godzina, godzina))


def test_kolizja_katalogu_tekstu_to_powod(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    pierwszy = _zapisz(s.katalog / "research58" / "DU-2026-9.txt", _naglowek("DU", 2026, 9, "U") + "Art. 1.\n")
    drugi = _zapisz(s.katalog / "research59" / "DU-2026-9.tekst.txt", _naglowek("DU", 2026, 9, "U") + "Art. 1 inaczej.\n")
    trzeci = _zapisz(s.katalog / "research59" / "DU-2026-9.inny.txt", _naglowek("DU", 2026, 9, "U") + "Art. 1 trzeci.\n")
    _oryginal(s, "DU-2026-9.tekst.txt", date(2026, 3, 4))
    _oryginal(s, "DU-2026-9.inny.txt", date(2026, 3, 4))
    _zbior(
        s.zbior,
        [("R1", "DU/2000/5", f"{pierwszy}:1"), ("R2", "DU/2000/5", f"{drugi}:1"), ("R3", "DU/2000/5", f"{trzeci}:1")],
    )

    raport = _przyjmij(s)

    assert ("research59/DU-2026-9.tekst.txt", "kolizja katalogu tekstu") in raport.pominiete


def test_drugi_tekst_z_data_pobrania_dostaje_osobny_katalog(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    pierwszy = _zapisz(s.katalog / "research58" / "DU-2026-9.txt", _naglowek("DU", 2026, 9, "U") + "Art. 1.\n")
    drugi = _zapisz(s.katalog / "research59" / "DU-2026-9.tekst.txt", _naglowek("DU", 2026, 9, "U") + "Art. 1 inaczej.\n")
    _oryginal(s, "DU-2026-9.tekst.txt", date(2026, 3, 4))
    _zbior(s.zbior, [("R1", "DU/2000/5", f"{pierwszy}:1"), ("R2", "DU/2000/5", f"{drugi}:1")])

    raport = _przyjmij(s)

    assert sorted(raport.przyjete) == ["akty/DU-2000-5/DU-2026-9-U", "akty/DU-2000-5/DU-2026-9-U-2026-03-04"]
    assert (s.korzen / "akty/DU-2000-5/DU-2026-9-U-2026-03-04/tekst.txt").read_bytes().endswith(b"Art. 1 inaczej.\n")


def test_sprawdz_zglasza_akt_pdf_bez_sumy_w_meta(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    zrodlo = _tekst_ustawy(s)
    _indeks(s.indeks, [("DU-2000-5.tj-2024-7.txt", "DU/2000/5", "DU/2024/7", "2024-02-01")])
    _zbior(s.zbior, [("R1", "DU/2000/5", f"{zrodlo}:6")])
    _przyjmij(s)
    akty_eli.przepisz_sciezki(s.zbior, korzen=s.korzen)
    (s.korzen / "akty/DU-2000-5/DU-2024-7-U/akt.pdf").write_bytes(b"%PDF fikcyjny")

    assert "akty/DU-2000-5/DU-2024-7-U: akt.pdf nie zgadza się z meta.json" in akty_eli.sprawdz(s.korzen).roznice


def test_sprawdz_zglasza_wycinek_zmieniony_po_przyjeciu(tmp_path: Path) -> None:
    s = _swiat(tmp_path)
    _wycinek(s, "DU-2024-7.fragment-art99.txt", "Art. 99. Pierwotny.\n")
    _przyjmij(s)
    (s.korzen / "wycinki/DU-2024-7.fragment-art99.txt").write_text("Art. 99. Zmieniony.\n", encoding="utf-8")

    assert "wycinki/DU-2024-7.fragment-art99.txt: suma nie zgadza się z SHA256SUMS" in akty_eli.sprawdz(s.korzen).roznice


def test_uchylenie_punktu_ustepu_w_nowelizacji() -> None:
    # Zapis z tekstu DU/2026/1713: punkt nowelizacji uchyla punkt ustępu, a nie cały ustęp.
    assert akty_eli._uchylenie_punktu("2) w art. 11 w ust. 1 uchyla się pkt 4a;") == ("2", ("art. 11 ust. 1 pkt 4a",))
