"""Testy `podstaw_regul`, `podstaw_danych` i `brzmienia` na fikcyjnych pakietach w `tmp_path`.

Nie dotykają prawdziwego katalogu tekstów ani prawdziwego wykazu: każdy test buduje własny pakiet i katalog tekstów.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import date
from pathlib import Path

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import akty_eli  # noqa: E402
from _jednostki import podstawy_danych, podstawy_regul  # noqa: E402

from eliczydlo.przepisy.zbior import wczytaj  # noqa: E402
from eliczydlo.silnik.odmowa import Odmowa  # noqa: E402
from eliczydlo.silnik.podstawa import Podstawa  # noqa: E402

ELI = "DU/2004/535"
TEKST = "DU/2026/1263"
PLIK = "akty/DU-2004-535/DU-2026-1263-U/tekst.txt"

# Ustęp 1a jest dodany od dnia z marginesu. Przed tym dniem jednostki nie było.
TEKST_ZMIANY = """Art. 113. 1. Fikcyjny ustęp pierwszy, „cytat” i \\ ukośnik.
<1a. Fikcyjny ustęp dodany od nowego roku.>
[margines: zmiana z dn. 1.01.2027 r.]
Art. 114. Fikcyjny artykuł następny.
"""

DANE_VAT = """
[[fakt]]
klucz = "vat.limit"
nazwa = "Limit zwolnienia"
jednostka = "ZL"
czytaj_na = "dzien_zdarzenia"
odnawiane = "nie"
[[fakt.wersja]]
od = 2027-01-01
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/2004/535", jednostka = "art. 113 ust. 1a" }
wartosc = "240000"
podstawy = [{ eli = "DU/2004/535", jednostka = "art. 113 ust. 1" }]
"""


def _wykaz(eli: str, tekst: str, plik: str, *, rodzaj: str = "U", stan: str = "2026-08-26") -> str:
    return (
        f'[[akt]]\neli = "{eli}"\n\n[[akt.tekst]]\neli_tekstu = "{tekst}"\n'
        f'rodzaj = "{rodzaj}"\nstan_prawny = {stan}\nplik = "{plik}"\n'
    )


def _swiat(
    tmp_path: Path,
    *,
    wykaz: str,
    teksty: dict[str, str],
    dane: str = DANE_VAT,
    regul: dict[str, str] | None = None,
) -> tuple[Path, Path]:
    """Pakiet z `przepisy/akty.toml`, `dane/modul.toml` i opcjonalnymi `moduly/*`, oraz korzeń z tekstami."""
    pakiet = tmp_path / "eliczydlo"
    (pakiet / "przepisy" / "dane").mkdir(parents=True)
    (pakiet / "przepisy" / "dane" / "modul.toml").write_text(dane, encoding="utf-8")
    (pakiet / "przepisy" / "akty.toml").write_text(wykaz, encoding="utf-8")
    for nazwa, tresc in (regul or {}).items():
        plik = pakiet / nazwa
        plik.parent.mkdir(parents=True, exist_ok=True)
        plik.write_text(tresc, encoding="utf-8")
    korzen = tmp_path / "akty-eli"
    for plik, tresc in teksty.items():
        _zapisz_tekst(korzen, plik, tresc)
    return pakiet, korzen


def _zapisz_tekst(korzen: Path, plik: str, tresc: str) -> None:
    """Tekst z `meta.json` jak po `przyjmij`: suma w meta zgadza się z `tekst.txt`. Zmiana tekstu bez meta to sprawa."""
    sciezka = korzen / plik
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    dane = tresc.encode("utf-8")
    sciezka.write_bytes(dane)
    (sciezka.parent / "meta.json").write_text(json.dumps({"sha256_txt": hashlib.sha256(dane).hexdigest()}), encoding="utf-8")


def _plik_jednostek(pakiet: Path, eli: str = ELI) -> Path:
    return pakiet / "przepisy" / "jednostki" / f"{eli.replace('/', '-')}.toml"


def _brzmienie(pakiet: Path, eli: str, jednostka: str, dzien: date) -> str:
    return wczytaj(pakiet / "przepisy" / "dane").brzmienie(Podstawa(eli=eli, jednostka=jednostka), dzien).tresc


def test_podstawy_danych_daja_od_podstawa_i_podstawy_wersji(tmp_path: Path) -> None:
    pakiet, _ = _swiat(tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={})
    assert podstawy_danych(pakiet) == (
        ("vat.limit", Podstawa(eli=ELI, jednostka="art. 113 ust. 1a")),
        ("vat.limit", Podstawa(eli=ELI, jednostka="art. 113 ust. 1")),
    )


def test_podstawy_danych_bez_katalogu_dane_to_blad(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="brak katalogu danych"):
        podstawy_danych(tmp_path)


def test_podstawy_regul_widza_stala_z_reguly_i_z_podstaw(tmp_path: Path) -> None:
    pakiet, _ = _swiat(
        tmp_path,
        wykaz=_wykaz(ELI, TEKST, PLIK),
        teksty={},
        regul={
            "moduly/pit/reguly.py": 'PODSTAWA_STAWKI = Podstawa(eli="DU/2004/535", jednostka="art. 113 ust. 1")\n',
            "moduly/pit/podstawy.py": 'PODSTAWA_LIMITU: Podstawa = Podstawa("DU/2004/535", "art. 113 ust. 1a")\n',
        },
    )
    assert podstawy_regul(pakiet) == (
        ("moduly/pit/podstawy.py:PODSTAWA_LIMITU", Podstawa(eli=ELI, jednostka="art. 113 ust. 1a")),
        ("moduly/pit/reguly.py:PODSTAWA_STAWKI", Podstawa(eli=ELI, jednostka="art. 113 ust. 1")),
    )


def test_argument_podstawy_inny_niz_napis_to_blad(tmp_path: Path) -> None:
    pakiet, _ = _swiat(
        tmp_path,
        wykaz=_wykaz(ELI, TEKST, PLIK),
        teksty={},
        regul={"moduly/pit/reguly.py": 'NAZWA = "x"\nPODSTAWA = Podstawa(eli=NAZWA, jednostka="art. 1")\n'},
    )
    with pytest.raises(ValueError, match="nie jest napisem"):
        podstawy_regul(pakiet)


def test_nowa_jednostka_zapisuje_sie_od_razu_z_dniem_zmiany(tmp_path: Path) -> None:
    pakiet, korzen = _swiat(
        tmp_path,
        wykaz=_wykaz(ELI, TEKST, PLIK),
        teksty={PLIK: TEKST_ZMIANY},
    )
    raport = akty_eli.brzmienia(pakiet, korzen=korzen)

    assert "DU/2004/535#art. 113 ust. 1a" in raport.zapisane
    assert raport.do_przyjecia == ()
    with pytest.raises(Odmowa) as blad:
        _brzmienie(pakiet, ELI, "art. 113 ust. 1a", date(2026, 12, 31))
    assert blad.value.kod == "przepisy.brak_brzmienia"
    assert _brzmienie(pakiet, ELI, "art. 113 ust. 1a", date(2027, 1, 1)) == (
        "1a. Fikcyjny ustęp dodany od nowego roku."
    )
    # Cudzysłów i ukośnik przechodzą przez TOML bez zmiany, a suma sprawdza się przy odczycie.
    assert _brzmienie(pakiet, ELI, "art. 113 ust. 1", date(2026, 12, 31)) == (
        "1. Fikcyjny ustęp pierwszy, „cytat” i \\ ukośnik."
    )


def test_uchylona_jednostka_konczy_wersje_przed_dniem_zmiany(tmp_path: Path) -> None:
    tekst = "Art. 113. [1a. Fikcyjny ustęp uchylony od nowego roku.]\n[margines: zmiana z dn. 1.01.2027 r.]\n"
    pakiet, korzen = _swiat(tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={PLIK: tekst})
    akty_eli.brzmienia(pakiet, korzen=korzen)

    assert _brzmienie(pakiet, ELI, "art. 113 ust. 1a", date(2026, 12, 31)) == (
        "1a. Fikcyjny ustęp uchylony od nowego roku."
    )
    with pytest.raises(Odmowa) as blad:
        _brzmienie(pakiet, ELI, "art. 113 ust. 1a", date(2027, 1, 1))
    assert blad.value.kod == "przepisy.brak_brzmienia"


def test_zmieniona_tresc_bez_zgody_nie_zmienia_pliku(tmp_path: Path) -> None:
    pakiet, korzen = _swiat(tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={PLIK: TEKST_ZMIANY})
    akty_eli.brzmienia(pakiet, korzen=korzen)
    przed = _plik_jednostek(pakiet).read_bytes()

    zmieniony = TEKST_ZMIANY.replace("Fikcyjny ustęp pierwszy", "Fikcyjny ustęp pierwszy zmieniony")
    _zapisz_tekst(korzen, PLIK, zmieniony)
    raport = akty_eli.brzmienia(pakiet, korzen=korzen)

    assert raport.do_przyjecia == ("DU/2004/535#art. 113 ust. 1",)
    assert "DU/2004/535#art. 113 ust. 1" not in raport.zapisane
    assert _plik_jednostek(pakiet).read_bytes() == przed

    raport = akty_eli.brzmienia(pakiet, korzen=korzen, zgody=frozenset({"DU/2004/535#art. 113 ust. 1"}))
    assert raport.do_przyjecia == ()
    assert "DU/2004/535#art. 113 ust. 1" in raport.zapisane
    assert "pierwszy zmieniony" in _brzmienie(pakiet, ELI, "art. 113 ust. 1", date(2026, 12, 31))


def test_klucz_z_literowka_nie_zapisuje_niczego(tmp_path: Path) -> None:
    pakiet, korzen = _swiat(tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={PLIK: TEKST_ZMIANY})

    with pytest.raises(ValueError, match="nie jest podstawą"):
        akty_eli.brzmienia(pakiet, korzen=korzen, zgody=frozenset({"DU/2004/535#art. 113 ust. 2"}))
    assert not _plik_jednostek(pakiet).exists()


def test_podstawa_z_regul_bez_brzmienia_jest_sprawa(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Karty i sposoby doradcy program czyta z własnego kodu, nie z pakietu, więc fikcyjny pakiet liczy tylko swoje podstawy.
    monkeypatch.setattr(akty_eli, "podstawy_doradcy", lambda: ())
    pakiet, korzen = _swiat(
        tmp_path,
        wykaz=_wykaz(ELI, TEKST, PLIK),
        teksty={PLIK: TEKST_ZMIANY},
        regul={"moduly/pit/reguly.py": 'PODSTAWA = Podstawa(eli="DU/2004/535", jednostka="art. 999")\n'},
    )
    raport = akty_eli.brzmienia(pakiet, korzen=korzen)

    assert raport.podstawy == 3
    assert raport.z_brzmieniem == 2
    assert raport.sprawy == ("DU/2004/535#art. 999: jednostki nie wycięto jednoznacznie z DU/2026/1263",)


def test_akt_spoza_wykazu_to_sprawa(tmp_path: Path) -> None:
    dane = DANE_VAT.replace('"DU/2004/535"', '"DU/2099/1"')
    pakiet, korzen = _swiat(tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={PLIK: TEKST_ZMIANY}, dane=dane)
    raport = akty_eli.brzmienia(pakiet, korzen=korzen)

    assert "DU/2099/1#art. 113 ust. 1: akt bez tekstu w akty.toml" in raport.sprawy


def test_tresc_obwieszczenia_dla_punktu_zwraca_caly_tekst(tmp_path: Path) -> None:
    eli = "MP/2026/269"
    plik = "akty/MP-2026-269/MP-2026-269-T/tekst.txt"
    tekst = "Obwieszczenie fikcyjne.\n1) stawka pierwsza wynosi 4 %.\n2) stawka druga wynosi 5,25 %.\n"
    dane = DANE_VAT.replace(ELI, eli).replace("art. 113 ust. 1a", "pkt 2").replace("art. 113 ust. 1", "pkt 2")
    pakiet, korzen = _swiat(
        tmp_path,
        wykaz=_wykaz(eli, eli, plik, rodzaj="T", stan="2026-06-17"),
        teksty={plik: tekst},
        dane=dane,
    )
    akty_eli.brzmienia(pakiet, korzen=korzen)

    assert "5,25 %" in _brzmienie(pakiet, eli, "pkt 2", date(2026, 12, 31))


# Tekst z literą `z)` i tiretem w punkcie 2 ustępu 1. Litery i tiretu nie wycina się same, czyta się je z rodzica.
TEKST_LITER = (
    "Art. 113. 1. Fikcyjny ustęp pierwszy.\n"
    "2) fikcyjny punkt drugi:\n"
    "z) fikcyjna litera zeta;\n"
    "– fikcyjny pierwszy tiret.\n"
    "Art. 114. Fikcyjny artykuł następny.\n"
)


def _dane_z_podstawa(jednostka: str) -> str:
    """Dane VAT z podstawą `jednostka` zamiast `art. 113 ust. 1`."""
    return DANE_VAT.replace('jednostka = "art. 113 ust. 1" }', f'jednostka = "{jednostka}" }}')


@pytest.mark.parametrize(
    ("jednostka", "powod"),
    [
        ("art. 113 ust. 1 pkt 2 lit. z", None),
        ("art. 113 ust. 1 pkt 2 lit. y", "brak litery y w brzmieniu rodzica"),
        ("art. 113 ust. 1 pkt 2 tiret 1", None),
        ("art. 113 ust. 1 pkt 2 tiret 2", "brak tiretu 2 w brzmieniu rodzica"),
    ],
)
def test_litera_i_tiret_z_rodzica_tylko_gdy_rodzic_je_ma(tmp_path: Path, jednostka: str, powod: str | None) -> None:
    pakiet, korzen = _swiat(
        tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={PLIK: TEKST_LITER}, dane=_dane_z_podstawa(jednostka)
    )

    raport = akty_eli.brzmienia(pakiet, korzen=korzen)

    sprawy_jednostki = [s for s in raport.sprawy if s.startswith(f"{ELI}#{jednostka}: ")]
    if powod is None:
        assert sprawy_jednostki == []
        assert f"{ELI}#art. 113 ust. 1 pkt 2" in raport.zapisane
    else:
        assert sprawy_jednostki == [f"{ELI}#{jednostka}: {powod}"]
        assert f"{ELI}#art. 113 ust. 1 pkt 2" not in raport.zapisane


def test_brak_litery_w_rodzicu_nie_przechodzi_nawet_ze_zgoda(tmp_path: Path) -> None:
    pakiet, korzen = _swiat(
        tmp_path,
        wykaz=_wykaz(ELI, TEKST, PLIK),
        teksty={PLIK: TEKST_LITER},
        dane=_dane_z_podstawa("art. 113 ust. 1 pkt 2 lit. y"),
    )

    raport = akty_eli.brzmienia(pakiet, korzen=korzen, zgody=frozenset({f"{ELI}#art. 113 ust. 1 pkt 2"}))

    assert f"{ELI}#art. 113 ust. 1 pkt 2" not in raport.zapisane
    assert not _plik_jednostek(pakiet).exists()


def test_reczna_zmiana_tresci_w_zapisie_to_blad(tmp_path: Path) -> None:
    pakiet, korzen = _swiat(tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={PLIK: TEKST_ZMIANY})
    akty_eli.brzmienia(pakiet, korzen=korzen)
    plik = _plik_jednostek(pakiet)
    zmieniony = plik.read_text(encoding="utf-8").replace("Fikcyjny ustęp pierwszy", "Ręcznie zmieniony")
    plik.write_text(zmieniony, encoding="utf-8")

    with pytest.raises(ValueError, match="suma wersji jednostki art. 113 ust. 1 nie zgadza się z treścią"):
        akty_eli.brzmienia(pakiet, korzen=korzen)
    assert plik.read_text(encoding="utf-8") == zmieniony


def test_tekst_zmieniony_bez_meta_to_sprawa(tmp_path: Path) -> None:
    pakiet, korzen = _swiat(tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={PLIK: TEKST_ZMIANY})
    (korzen / PLIK).write_text(TEKST_ZMIANY.replace("Fikcyjny ustęp pierwszy", "Inny"), encoding="utf-8")

    raport = akty_eli.brzmienia(pakiet, korzen=korzen)

    assert f"{ELI}#art. 113 ust. 1: suma tekst.txt nie zgadza się z meta.json: {TEKST}" in raport.sprawy
    assert not _plik_jednostek(pakiet).exists()


def test_przesuniety_od_zapisanej_wersji_wymaga_zgody(tmp_path: Path) -> None:
    pakiet, korzen = _swiat(tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={PLIK: TEKST_ZMIANY})
    akty_eli.brzmienia(pakiet, korzen=korzen)
    przed = _plik_jednostek(pakiet).read_bytes()
    _zapisz_tekst(korzen, PLIK, TEKST_ZMIANY.replace("z dn. 1.01.2027", "z dn. 1.02.2027"))

    raport = akty_eli.brzmienia(pakiet, korzen=korzen)

    assert raport.do_przyjecia == ("DU/2004/535#art. 113 ust. 1a",)
    assert _plik_jednostek(pakiet).read_bytes() == przed

    raport = akty_eli.brzmienia(pakiet, korzen=korzen, zgody=frozenset({"DU/2004/535#art. 113 ust. 1a"}))
    assert "DU/2004/535#art. 113 ust. 1a" in raport.zapisane
    with pytest.raises(Odmowa):
        _brzmienie(pakiet, ELI, "art. 113 ust. 1a", date(2027, 1, 15))


def test_sprawa_przy_juz_zapisanej_jednostce_jest_zapisem_nieaktualnym(tmp_path: Path) -> None:
    pakiet, korzen = _swiat(tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={PLIK: TEKST_ZMIANY})
    akty_eli.brzmienia(pakiet, korzen=korzen)
    _zapisz_tekst(korzen, PLIK, "Art. 114. Inny przepis.\n")

    raport = akty_eli.brzmienia(pakiet, korzen=korzen)

    sprawa = f"{ELI}#art. 113 ust. 1: jednostki nie wycięto jednoznacznie z {TEKST}"
    assert sprawa in raport.sprawy
    assert sprawa in raport.sprawy_z_zapisem


def _cli_brzmienia(monkeypatch: pytest.MonkeyPatch, pakiet: Path, korzen: Path, *argumenty: str) -> int:
    monkeypatch.setattr(akty_eli, "PAKIET", pakiet)
    monkeypatch.setenv(akty_eli.ZMIENNA_KATALOGU, str(korzen))
    return akty_eli.main(["brzmienia", *argumenty])


def test_cli_brzmienia_kod_0_gdy_wszystko_zapisane(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pakiet, korzen = _swiat(tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={PLIK: TEKST_ZMIANY})

    assert _cli_brzmienia(monkeypatch, pakiet, korzen) == 0
    assert "zapisano DU/2004/535#art. 113 ust. 1a" in capsys.readouterr().out


def test_cli_brzmienia_kod_1_gdy_zmieniona_tresc_bez_zgody(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pakiet, korzen = _swiat(tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={PLIK: TEKST_ZMIANY})
    _cli_brzmienia(monkeypatch, pakiet, korzen)
    capsys.readouterr()
    _zapisz_tekst(korzen, PLIK, TEKST_ZMIANY.replace("Fikcyjny ustęp pierwszy", "Fikcyjny ustęp pierwszy zmieniony"))

    assert _cli_brzmienia(monkeypatch, pakiet, korzen) == 1
    assert "zmieniona treść, nie zapisano bez --przyjmij DU/2004/535#art. 113 ust. 1" in capsys.readouterr().out


def test_cli_brzmienia_zgoda_zapisuje_zmieniona_tresc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pakiet, korzen = _swiat(tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={PLIK: TEKST_ZMIANY})
    _cli_brzmienia(monkeypatch, pakiet, korzen)
    _zapisz_tekst(korzen, PLIK, TEKST_ZMIANY.replace("Fikcyjny ustęp pierwszy", "Fikcyjny ustęp pierwszy zmieniony"))
    capsys.readouterr()

    assert _cli_brzmienia(monkeypatch, pakiet, korzen, "--przyjmij", "DU/2004/535#art. 113 ust. 1") == 0
    assert "zapisano DU/2004/535#art. 113 ust. 1" in capsys.readouterr().out


def test_cli_brzmienia_kod_1_gdy_sprawa_przy_zapisie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pakiet, korzen = _swiat(tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={PLIK: TEKST_ZMIANY})
    _cli_brzmienia(monkeypatch, pakiet, korzen)
    _zapisz_tekst(korzen, PLIK, "Art. 114. Inny przepis.\n")
    capsys.readouterr()

    assert _cli_brzmienia(monkeypatch, pakiet, korzen) == 1
    assert (
        f"sprawa z zapisem, zapis jest nieaktualny: {ELI}#art. 113 ust. 1: jednostki nie wycięto jednoznacznie z {TEKST}"
        in capsys.readouterr().out
    )


def test_cli_brzmienia_kod_2_gdy_zgoda_spoza_podstaw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pakiet, korzen = _swiat(tmp_path, wykaz=_wykaz(ELI, TEKST, PLIK), teksty={PLIK: TEKST_ZMIANY})

    assert _cli_brzmienia(monkeypatch, pakiet, korzen, "--przyjmij", f"{ELI}#art. 113 ust. 2") == 2
    assert "nie jest podstawą przepisów" in capsys.readouterr().err


def test_cli_litera_uchylona_przy_zapisanym_rodzicu_to_kod_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Litera czytana z rodzica: gdy zniknie z tekstu, zapis rodzica jest nieaktualny i polecenie ma to zgłosić kodem 1.
    pakiet, korzen = _swiat(
        tmp_path,
        wykaz=_wykaz(ELI, TEKST, PLIK),
        teksty={PLIK: TEKST_LITER},
        dane=_dane_z_podstawa("art. 113 ust. 1 pkt 2 lit. z"),
    )
    _cli_brzmienia(monkeypatch, pakiet, korzen)
    assert "zapisano DU/2004/535#art. 113 ust. 1 pkt 2" in capsys.readouterr().out

    _zapisz_tekst(korzen, PLIK, TEKST_LITER.replace("z) fikcyjna litera zeta;\n", ""))

    assert _cli_brzmienia(monkeypatch, pakiet, korzen) == 1
    assert (
        f"sprawa z zapisem, zapis jest nieaktualny: {ELI}#art. 113 ust. 1 pkt 2 lit. z: brak litery z w brzmieniu rodzica"
        in capsys.readouterr().out
    )


def test_cli_przepisz_sciezki_wypisuje_plik_wynikowy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    korzen = tmp_path / "akty-eli"
    korzen.mkdir()
    zbior = tmp_path / "ZBIOR.tsv"
    zbior.write_text("id\takt_eli\teli_plik_linia\n", encoding="utf-8")
    monkeypatch.setenv(akty_eli.ZMIENNA_KATALOGU, str(korzen))

    assert akty_eli.main(["przepisz_sciezki", str(zbior)]) == 0
    assert capsys.readouterr().out.strip() == str(korzen / "zbior-sciezki.tsv")
    assert (korzen / "zbior-sciezki.tsv").is_file()
