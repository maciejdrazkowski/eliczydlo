"""Przyjęcie kroku N15-1-2: przykłady 2-01 do 2-13 z planu, na fikcyjnych kartach i tekstach aktów.

Prawdziwy zbiór przepisów i prawdziwy katalog kart się nie zmieniają. Ścieżki przekierowuje `monkeypatch`.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tomllib
from collections.abc import Iterable
from datetime import date
from pathlib import Path

import pytest

SKRYPTY = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SKRYPTY))

import cytaty  # noqa: E402
import karty_doradcy  # noqa: E402
from eliczydlo.przepisy import zbior  # noqa: E402
from eliczydlo.przepisy.zbior import AKTY_PLIK  # noqa: E402
from eliczydlo.silnik.odmowa import Odmowa, Podstawa  # noqa: E402
from eliczydlo.silnik.podstawa import Brzmienie  # noqa: E402

BIEG = date(2026, 12, 23)
CYTAT = "Fikcyjny przepis mówi o zapłacie."
NAKLADKA_KRYTYCZNA = "Fikcyjna nakładka bez cytatu."


class _Przepisy:
    """Fałszywy zbiór przepisów: brzmienia jednostek z datą początku. Reszta jednostek nie ma brzmienia."""

    def __init__(self, brzmienia: dict[str, tuple[date, str]]) -> None:
        self._brzmienia = brzmienia

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        wpis = self._brzmienia.get(podstawa.jednostka)
        if wpis is None or dzien < wpis[0]:
            raise Odmowa(kod="przepisy.brak_brzmienia", komunikat="Brak brzmienia.", co_dalej="Sprawdź akt.")
        od, tresc = wpis
        return Brzmienie(
            podstawa=podstawa,
            jednostka=podstawa.jednostka,
            tresc=tresc,
            eli_tekstu=podstawa.eli,
            stan_prawny=od,
            sha256=hashlib.sha256(tresc.encode("utf-8")).hexdigest(),
        )


def _pliki_aktu(eli: str) -> list[str]:
    with AKTY_PLIK.open("rb") as plik:
        dane = tomllib.load(plik)
    for akt in dane["akt"]:
        if akt["eli"] == eli:
            return [t["plik"] for t in akt["tekst"]]
    raise AssertionError(f"brak {eli} w akty.toml")


def _srodowisko(
    tmp_path: Path, przepisy: _Przepisy, teksty_aktow: dict[str, str]
) -> karty_doradcy.Ustawienia:
    u = karty_doradcy.Ustawienia(
        zrodlo=tmp_path / "zrodlo",
        teksty=tmp_path / "teksty",
        katalog_kart=tmp_path / "karty",
        nakladki=tmp_path / "nakladki",
        ostrzezenia=tmp_path / "ostrzezenia",
        akty_kart=karty_doradcy.AKTY_KART,
        jednostki=tmp_path / "karty_jednostki.toml",
        dzien=BIEG,
        przepisy=przepisy,
    )
    for katalog in (u.zrodlo, u.nakladki, u.ostrzezenia, u.katalog_kart, u.teksty):
        katalog.mkdir(parents=True, exist_ok=True)
    for eli, tresc in teksty_aktow.items():
        for plik in _pliki_aktu(eli):
            sciezka = u.teksty / plik
            sciezka.parent.mkdir(parents=True, exist_ok=True)
            sciezka.write_text(tresc, encoding="utf-8")
    return u


def _wariant(nazwa: str, podstawy: Iterable[str], warunki: Iterable[str] = ("Firma zapłaciła podatek.",)) -> dict[str, object]:
    return {
        "nazwa": nazwa,
        "kroki": ["Zapłać podatek."],
        "warunki": list(warunki),
        "do_kiedy": "Jak najszybciej.",
        "co_zamyka": "Fikcyjna kara.",
        "koszt_i_zysk": "Koszt zero.",
        "ryzyko": "",
        "pewnosc": "PRZEPIS_WPROST",
        "wynik_zalezy_od": "NIC ponad to.",
        "ochrona": "",
        "skutek_w_ksiegach": "Brak skutku.",
        "operacja_w_programie": "",
        "dowody": ["Potwierdzenie."],
        "podstawy": list(podstawy),
        "rozstrzygniecia": [],
    }


def _json(kod: str = "T01", warianty: list[dict[str, object]] | None = None, **pola: object) -> dict[str, object]:
    domyslne = [_wariant("Fikcyjna droga", [f"VAT DU/2004/535 | art. 99 ust. 1 | {CYTAT}"])]
    return {
        "kod": kod,
        "tytul": "Fikcyjna karta",
        "sytuacja": "Fikcyjna sytuacja.",
        "okno_czasu": "Fikcyjne okno.",
        "kiedy_do_doradcy": "",
        "gotowa": "TAK",
        "pytania": [],
        "mity": [],
        "poza_skala": [],
        "wyliczenia": [],
        "warianty": warianty if warianty is not None else domyslne,
        **pola,
    }


def _nakladka(najpierw_podstawy: list[str] | None = None, dodatki: str = "") -> str:
    podstawy = [f"VAT DU/2004/535 | art. 99 ust. 1 | {CYTAT}"] if najpierw_podstawy is None else najpierw_podstawy
    linie = [
        "rodzaj = 'PO_TERMINIE'",
        "kogo = 'fikcyjnych firm'",
        "skrot_listy = 'Fikcyjny skrót.'",
        "[najpierw]",
        "tekst = 'Fikcyjny tekst najpierw.'",
        "do_kiedy = 'Fikcyjnie.'",
        "ile = 'Fikcyjna kwota.'",
        "tekst_bez_kwoty = 'Fikcyjny tekst bez kwoty.'",
        "ile_bez_kwoty = 'Fikcyjny brak kwoty.'",
        f"podstawa = {json.dumps(podstawy, ensure_ascii=False)}",
    ]
    return "\n".join(linie) + "\n" + dodatki


def _karta(u: karty_doradcy.Ustawienia, kod: str, json_d: dict[str, object], nakladka: str, ostrzezenia: str | None = None) -> None:
    (u.zrodlo / f"{kod}.json").write_text(json.dumps(json_d, ensure_ascii=False), encoding="utf-8")
    (u.nakladki / f"{kod}.toml").write_text(nakladka, encoding="utf-8")
    if ostrzezenia is not None:
        (u.ostrzezenia / f"{kod}.toml").write_text(ostrzezenia, encoding="utf-8")


def _teksty_z_cytatem() -> dict[str, str]:
    return {"DU/2004/535": f"Art. 1. {CYTAT}\nArt. 2. Inny przepis."}


def _wczytana(u: karty_doradcy.Ustawienia, kod: str) -> dict[str, object]:
    return tomllib.loads((u.katalog_kart / f"{kod}.toml").read_text(encoding="utf-8"))


def _cli(monkeypatch: pytest.MonkeyPatch, u: karty_doradcy.Ustawienia, kody: str) -> int:
    """Uruchamia `main` na katalogach testu. Data biegu to dzisiaj, więc sprawdzenia dat robi się przez `przetworz`."""
    monkeypatch.setattr(karty_doradcy, "KATALOG_KART", u.katalog_kart)
    monkeypatch.setattr(karty_doradcy, "NAKLADKI", u.nakladki)
    monkeypatch.setattr(karty_doradcy, "OSTRZEZENIA", u.ostrzezenia)
    monkeypatch.setattr(karty_doradcy, "JEDNOSTKI_KART", u.jednostki)
    monkeypatch.setattr(zbior, "wczytaj", lambda *_: u.przepisy)
    return karty_doradcy.main(["--zrodlo", str(u.zrodlo), "--teksty", str(u.teksty), "--kody", kody])


_ZAPIS_VAT = "art. 112b ust. 3 pkt 1, część wspólna"
_POPRAWKA_VAT = (
    '[[poprawka]]\neli = "DU/2004/535"\nzapis = "art. 112b ust. 3 pkt 1, część wspólna"\n'
    'jednostka = "art. 112b ust. 3 pkt 1"\npowod = "Fikcyjny powód."\n'
)


def _karta_z_zapisem(u: karty_doradcy.Ustawienia, kod: str) -> None:
    warianty = [_wariant("Fikcyjna droga", [f"VAT DU/2004/535 | {_ZAPIS_VAT} | {CYTAT}"])]
    _karta(u, kod, _json(warianty=warianty), _nakladka())


def test_suma_bez_pozycji_json_powstaje_i_drugi_bieg_nie_rusza_pliku(tmp_path: Path) -> None:
    # Nakładka dodaje SUMA z dwóch pozycji JSON. Drugi bieg na tych samych danych nie zmienia pliku.
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    wyliczenia = [{"co": "Kwota sprawy", "wzor": "", "dane": ""}, {"co": "Odsetki", "wzor": "", "dane": ""}]
    dodatki = (
        "\n[[liczenie]]\nnumer = 1\nnazwa = 'kwota'\nrodzaj = 'KWOTA_SPRAWY'\n"
        "\n[[liczenie]]\nnumer = 2\nnazwa = 'odsetki'\n"
        "\n[[liczenie]]\nnazwa = 'razem'\netykieta = 'Razem'\nrodzaj = 'SUMA'\nparametry = [['skladniki', 'kwota,odsetki']]\n"
    )
    _karta(u, "T01", _json(wyliczenia=wyliczenia), _nakladka(dodatki=dodatki))

    raport = karty_doradcy.przetworz(u, ["T01"])

    assert raport.karty_niezgodne == 0, raport.wiersze
    razem = {"nazwa": "razem", "etykieta": "Razem", "rodzaj": "SUMA", "parametry": [["skladniki", "kwota,odsetki"]], "wzor": "", "dane": ""}
    assert razem in _wczytana(u, "T01")["liczenie"]
    plik = u.katalog_kart / "T01.toml"
    pierwszy = plik.read_bytes()
    znacznik = plik.stat().st_mtime_ns

    raport = karty_doradcy.przetworz(u, ["T01"])

    assert plik.read_bytes() == pierwszy
    assert plik.stat().st_mtime_ns == znacznik
    assert raport.karty_przeniesione == 1


def test_suma_z_nieznana_pozycja_i_pozniejsza_pozycja_to_blad(tmp_path: Path) -> None:
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    wyliczenia = [{"co": "Kwota sprawy", "wzor": "", "dane": ""}]
    kwota = "\n[[liczenie]]\nnumer = 1\nnazwa = 'kwota'\nrodzaj = 'KWOTA_SPRAWY'\n"

    nieznana = kwota + "\n[[liczenie]]\nnazwa = 'razem'\netykieta = 'Razem'\nrodzaj = 'SUMA'\nparametry = [['skladniki', 'kwota,nieistnieje']]\n"
    _karta(u, "T01", _json(wyliczenia=wyliczenia), _nakladka(dodatki=nieznana))
    raport = karty_doradcy.przetworz(u, ["T01"])
    assert "BŁĄD T01: SUMA razem wskazuje pozycję nieistnieje, której nie ma wcześniej na karcie." in raport.wiersze
    assert raport.karty_niezgodne == 1
    assert not (u.katalog_kart / "T01.toml").exists()

    # Suma wskazuje pozycję, która stoi dopiero za nią.
    pozniej = kwota + (
        "\n[[liczenie]]\nnazwa = 'razem'\netykieta = 'Razem'\nrodzaj = 'SUMA'\nparametry = [['skladniki', 'kwota,pozniej']]\n"
        "\n[[liczenie]]\nnazwa = 'pozniej'\netykieta = 'Później'\nrodzaj = 'SUMA'\nparametry = [['skladniki', 'kwota']]\n"
    )
    _karta(u, "T01", _json(wyliczenia=wyliczenia), _nakladka(dodatki=pozniej))
    raport = karty_doradcy.przetworz(u, ["T01"])
    assert "BŁĄD T01: SUMA razem wskazuje pozycję pozniej, której nie ma wcześniej na karcie." in raport.wiersze
    assert raport.karty_niezgodne == 1


def test_liczenie_bez_pozycji_json_to_tylko_suma_z_nazwa_bez_numeru(tmp_path: Path) -> None:
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())

    _karta(u, "T01", _json(), _nakladka(dodatki="\n[[liczenie]]\nnazwa = 'zwrot'\netykieta = 'Zwrot'\nrodzaj = 'KWOTA_SPRAWY'\n"))
    raport = karty_doradcy.przetworz(u, ["T01"])
    assert "BŁĄD T01: liczenie zwrot bez pozycji w JSON może być tylko SUMA, jest KWOTA_SPRAWY." in raport.wiersze
    assert raport.karty_niezgodne == 1

    obca = "\n[[liczenie]]\nnumer = 9\nnazwa = 'obca'\netykieta = 'Obca'\nrodzaj = 'SUMA'\nparametry = [['skladniki', 'x']]\n"
    _karta(u, "T01", _json(), _nakladka(dodatki=obca))
    raport = karty_doradcy.przetworz(u, ["T01"])
    assert "BŁĄD T01: liczenie obca ma numer 9, którego nie ma w JSON." in raport.wiersze
    assert raport.karty_niezgodne == 1


def test_nazwa_liczenia_nie_powtarza_sie(tmp_path: Path) -> None:
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    wyliczenia = [{"co": "Kwota sprawy", "wzor": "", "dane": ""}]
    dodatki = (
        "\n[[liczenie]]\nnumer = 1\nnazwa = 'kwota'\nrodzaj = 'KWOTA_SPRAWY'\n"
        "\n[[liczenie]]\nnazwa = 'kwota'\netykieta = 'Druga'\nrodzaj = 'SUMA'\nparametry = [['skladniki', 'kwota']]\n"
    )
    _karta(u, "T01", _json(wyliczenia=wyliczenia), _nakladka(dodatki=dodatki))

    raport = karty_doradcy.przetworz(u, ["T01"])

    assert "BŁĄD T01: dwa liczenia o nazwie kwota." in raport.wiersze
    assert raport.karty_niezgodne == 1


def test_poprawka_jednostki_dziala_tylko_przy_tym_akcie_i_zapisie(tmp_path: Path) -> None:
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    u.jednostki.write_text(_POPRAWKA_VAT, encoding="utf-8")
    _karta_z_zapisem(u, "T01")

    raport = karty_doradcy.przetworz(u, ["T01"])

    assert raport.karty_niezgodne == 0, raport.wiersze
    assert raport.poprawki_nieuzyte == 0
    podstawy = _wczytana(u, "T01")["wyjscie"][0]["podstawa"]
    assert [p["jednostka"] for p in podstawy] == ["art. 112b ust. 3 pkt 1"]


def test_zapis_bez_poprawki_to_blad_karty(tmp_path: Path) -> None:
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    _karta_z_zapisem(u, "T01")

    raport = karty_doradcy.przetworz(u, ["T01"])

    assert f"BŁĄD T01 w1: zapis jednostki '{_ZAPIS_VAT}' w akcie DU/2004/535 nie pasuje do gramatyki" in raport.wiersze
    assert raport.karty_niezgodne == 1


def test_poprawka_przy_innym_akcie_nie_dziala_i_jest_bledem_biegu(tmp_path: Path) -> None:
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    u.jednostki.write_text(_POPRAWKA_VAT.replace("DU/2004/535", "DU/1992/86"), encoding="utf-8")
    _karta_z_zapisem(u, "T01")

    raport = karty_doradcy.przetworz(u, ["T01"])

    assert raport.karty_niezgodne == 1
    assert raport.poprawki_nieuzyte == 1
    assert any(w.startswith("BŁĄD poprawka jednostki DU/1992/86") for w in raport.wiersze)


def test_poprawka_nieuzyta_daje_kod_wyjscia_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    u.jednostki.write_text(
        '[[poprawka]]\neli = "DU/2004/535"\nzapis = "art. 1 ust. 1"\njednostka = "art. 1 ust. 2"\npowod = "Fikcyjny powód."\n',
        encoding="utf-8",
    )
    _karta(u, "T01", _json(), _nakladka())

    assert _cli(monkeypatch, u, "T01") == 1


def test_poprawka_z_niepoprawna_jednostka_zatrzymuje_bieg(tmp_path: Path) -> None:
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    u.jednostki.write_text(
        '[[poprawka]]\neli = "DU/2004/535"\nzapis = "x"\njednostka = "to nie jest jednostka"\npowod = "Fikcyjny powód."\n',
        encoding="utf-8",
    )
    _karta(u, "T01", _json(), _nakladka())

    with pytest.raises(ValueError, match="poprawna jednostka nie przechodzi gramatyki"):
        karty_doradcy.przetworz(u, ["T01"])


def test_2_01_cytat_liczy_tylko_litery_i_cyfry(tmp_path: Path) -> None:
    # Przykład 2-01: „niepóźniej niż w terminie” wobec „nie później niż w terminie” jest znaleziony.
    przepisy = _Przepisy({"art. 99 ust. 1": (date(2020, 1, 1), "Zapłata nie później niż w terminie.")})
    u = _srodowisko(tmp_path, przepisy, _teksty_z_cytatem())
    p = Podstawa(eli="DU/2004/535", jednostka="art. 99 ust. 1", cytat="niepóźniej niż w terminie")

    wynik = cytaty.sprawdz_cytat(u.przepisy, u.teksty, p, BIEG)

    assert wynik.znaleziony is True
    assert wynik.w_jednostce is True
    assert wynik.sha256 == hashlib.sha256("Zapłata nie później niż w terminie.".encode("utf-8")).hexdigest()


def test_2_02_cytat_w_innym_artykule_daje_puste_sha_i_szescmiesieczna_waznosc(tmp_path: Path) -> None:
    # Przykład 2-02: cytat jest w innym artykule tego aktu, więc sha256 jest puste, a karta żyje 6 miesięcy.
    przepisy = _Przepisy({})
    u = _srodowisko(tmp_path, przepisy, _teksty_z_cytatem())
    p = Podstawa(eli="DU/2004/535", jednostka="art. 99 ust. 1", cytat=CYTAT)

    wynik = cytaty.sprawdz_cytat(u.przepisy, u.teksty, p, BIEG)
    assert wynik == cytaty.WynikCytatu(znaleziony=True, w_jednostce=False, sha256="")

    _karta(u, "T01", _json(), _nakladka())
    raport = karty_doradcy.przetworz(u, ["T01"])
    assert raport.karty_niezgodne == 0
    assert _wczytana(u, "T01")["wazna_do"] == date(2027, 6, 23)


def test_2_03_nieznaleziony_cytat_wstrzymuje_wyjscie_i_karta_powstaje(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Przykład 2-03: cytatu nigdzie nie ma, drugie wyjście jest dobre. Pierwsze wstrzymane, karta powstaje.
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    warianty = [
        _wariant("Droga bez potwierdzenia", [f"VAT DU/2004/535 | art. 99 ust. 1 | Tego zdania w akcie nie ma."]),
        _wariant("Droga z potwierdzeniem", [f"VAT DU/2004/535 | art. 99 ust. 1 | {CYTAT}"]),
    ]
    _karta(u, "T01", _json(warianty=warianty), _nakladka())

    kod_wyjscia = _cli(monkeypatch, u, "T01")

    assert kod_wyjscia == 0
    karta = _wczytana(u, "T01")
    wyjscia = {w["kod"]: w for w in karta["wyjscie"]}
    assert wyjscia["w1"]["wstrzymane"] == "Wstrzymane: nie potwierdziliśmy cytatu z art. 99 ust. 1 w tekście aktu."
    assert wyjscia["w2"]["wstrzymane"] == ""


def test_2_04_wstrzymane_wszystkie_wyjscia_nie_daja_karty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Przykład 2-04: wszystkie wyjścia wstrzymane, plik nie powstaje, kod wyjścia 1.
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    warianty = [
        _wariant("Pierwsza droga", [f"VAT DU/2004/535 | art. 99 ust. 1 | Tego zdania w akcie nie ma."]),
        _wariant("Druga droga", [f"VAT DU/2004/535 | art. 99 ust. 1 | Tego też nie ma."]),
    ]
    _karta(u, "T01", _json(warianty=warianty), _nakladka())

    kod_wyjscia = _cli(monkeypatch, u, "T01")

    assert kod_wyjscia == 1
    assert not (u.katalog_kart / "T01.toml").exists()


def test_2_05_nakladka_bez_najpierw_to_blad_karty(tmp_path: Path) -> None:
    # Przykład 2-05: nakładka bez [najpierw] daje błąd karty z nazwą pola.
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    nakladka_bez_najpierw = "rodzaj = 'PO_TERMINIE'\nskrot_listy = 'Fikcyjny skrót.'\n"
    _karta(u, "B01", _json("B01"), nakladka_bez_najpierw)

    raport = karty_doradcy.przetworz(u, ["B01"])

    assert "BŁĄD B01: nakładka nie ma pola najpierw" in raport.wiersze
    assert raport.karty_niezgodne == 1
    assert not (u.katalog_kart / "B01.toml").exists()


def test_2_06_ostrzezenie_z_innym_poczatkiem_to_blad_a_plik_bez_karty_to_wiersz(tmp_path: Path) -> None:
    # Przykład 2-06: ostrzeżenie z niezgodnym początkiem to błąd karty. Plik dla karty, której nie ma, jest pominięty.
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    json_d = _json(mity=["Korekta załatwia spóźnienie. Nie: to nieprawda."])
    zle_poczatek = "[[wpis]]\npole = 'mity'\nnumer = 1\npoczatek = 'Zupełnie inny początek mitu.'\nbez_przepisu = 'Fikcyjny powód.'\n"
    _karta(u, "T01", json_d, _nakladka(), ostrzezenia=zle_poczatek)

    raport = karty_doradcy.przetworz(u, ["T01"])
    assert any(w.startswith("BŁĄD T01 mity 1: ostrzeżenie opisuje inny tekst.") for w in raport.wiersze)
    assert raport.karty_niezgodne == 1

    (u.ostrzezenia / "ZZ9.toml").write_text("[[wpis]]\npole = 'mity'\nnumer = 1\n", encoding="utf-8")
    raport = karty_doradcy.przetworz(u, [])
    assert any(w.startswith("ZZ9: plik ostrzeżeń pominięty") for w in raport.wiersze)
    assert raport.karty_niezgodne == 0


def test_2_07_krok_i_wyjscie_z_innym_poczatkiem_to_bledy_karty(tmp_path: Path) -> None:
    # Przykład 2-07: [[krok]] i [[wyjscie]] z niezgodnym początkiem to błąd karty.
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    krok_zle = _nakladka(
        dodatki="\n[[krok]]\nwyjscie = 'w1'\nnumer = 1\npoczatek = 'Inny krok.'\ntekst = 'Nowy.'\noperacja = ''\n"
    )
    _karta(u, "T01", _json(), krok_zle)
    raport = karty_doradcy.przetworz(u, ["T01"])
    assert "BŁĄD T01 wyjście w1: nakładka opisuje inny tekst." in raport.wiersze

    wyjscie_zle = _nakladka(
        dodatki="\n[[wyjscie]]\nnumer = 1\npoczatek = 'Inna nazwa wariantu.'\noperacja_w_programie = ''\n"
    )
    _karta(u, "T01", _json(), wyjscie_zle)
    raport = karty_doradcy.przetworz(u, ["T01"])
    assert "BŁĄD T01 wyjście w1: nakładka opisuje inny tekst." in raport.wiersze


def test_2_08_drugi_bieg_na_tych_samych_danych_nie_zmienia_pliku(tmp_path: Path) -> None:
    # Przykład 2-08: drugie uruchomienie bez zmian daje ten sam plik bajt w bajt i nie zapisuje go ponownie.
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    _karta(u, "T01", _json(), _nakladka())

    karty_doradcy.przetworz(u, ["T01"])
    plik = u.katalog_kart / "T01.toml"
    pierwszy = plik.read_bytes()
    znacznik = plik.stat().st_mtime_ns

    raport = karty_doradcy.przetworz(u, ["T01"])

    assert plik.read_bytes() == pierwszy
    assert plik.stat().st_mtime_ns == znacznik
    assert raport.karty_przeniesione == 1


def test_2_09_krok_z_tekstem_w_nakladce_zastepuje_zdanie_z_json(tmp_path: Path) -> None:
    # Przykład 2-09: [[krok]] z tekstem w nakładce: w karcie jest nowe zdanie, zdania z JSON nie ma.
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    nakladka = _nakladka(
        dodatki="\n[[krok]]\nwyjscie = 'w1'\nnumer = 1\npoczatek = 'Zapłać podatek.'\ntekst = 'Nowe zdanie kroku.'\noperacja = ''\n"
    )
    _karta(u, "T01", _json(), nakladka)

    karty_doradcy.przetworz(u, ["T01"])

    kroki = _wczytana(u, "T01")["wyjscie"][0]["krok"]
    assert [k["tekst"] for k in kroki] == ["Nowe zdanie kroku."]


def test_2_10_warunek_opis_idzie_do_do_ustalenia_bez_warunku_i_pytania(tmp_path: Path) -> None:
    # Przykład 2-10: warunek z ocenia = 'OPIS' to zdanie w do_ustalenia, bez warunku i bez pytania.
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    warianty = [_wariant("Fikcyjna droga", [f"VAT DU/2004/535 | art. 99 ust. 1 | {CYTAT}"], warunki=["Zasada z przepisu.", "Firma zapłaciła podatek."])]
    nakladka = _nakladka(
        dodatki="\n[[warunek]]\nwyjscie = 'w1'\nnumer = 1\npoczatek = 'Zasada z przepisu.'\nocenia = 'OPIS'\n"
    )
    _karta(u, "T01", _json(warianty=warianty), nakladka)

    karty_doradcy.przetworz(u, ["T01"])

    karta = _wczytana(u, "T01")
    assert "Zasada z przepisu." in karta["do_ustalenia"]
    warunki = [w["tekst"] for w in karta["wyjscie"][0]["warunek"]]
    assert "Zasada z przepisu." not in warunki
    pytania = [p["tresc"] for p in karta.get("pytanie", [])]
    assert not any("Zasada z przepisu." in t for t in pytania)


def test_2_11_cytat_liczy_sie_w_brzmieniu_od_dnia_obowiazywania(tmp_path: Path) -> None:
    # Przykład 2-11: obowiazuje_od 1.01.2027, bieg 23.12.2026. Cytat stoi tylko w brzmieniu od 1.01.2027.
    przepisy = _Przepisy({"art. 99 ust. 1": (date(2027, 1, 1), CYTAT)})
    u = _srodowisko(tmp_path, przepisy, {"DU/2004/535": "Art. 1. Inny przepis bez cytatu."})
    nakladka = _nakladka(
        najpierw_podstawy=[],
        dodatki="\n[[wyjscie]]\nnumer = 1\npoczatek = 'Fikcyjna droga'\noperacja_w_programie = ''\nobowiazuje_od = 2027-01-01\n",
    )
    _karta(u, "T01", _json(), nakladka)

    raport = karty_doradcy.przetworz(u, ["T01"])

    assert raport.karty_niezgodne == 0
    assert raport.cytaty_przeniesione == 1
    assert _wczytana(u, "T01")["wyjscie"][0]["wstrzymane"] == ""


def test_2_12_brak_pliku_aktu_to_blad_karty_z_nazwa_aktu(tmp_path: Path) -> None:
    # Przykład 2-12: brak pliku aktu w --teksty to błąd karty z nazwą aktu, a nie „cytat nieznaleziony”.
    u = _srodowisko(tmp_path, _Przepisy({}), {})
    _karta(u, "T01", _json(), _nakladka())

    raport = karty_doradcy.przetworz(u, ["T01"])

    assert any(w.startswith("BŁĄD T01") and "DU/2004/535" in w for w in raport.wiersze)
    assert not any("nie potwierdziliśmy" in w for w in raport.wiersze)
    assert raport.karty_niezgodne == 1


def test_2_13_karta_z_katalogu_wlasnego_powstaje_ta_sama_droga(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Przykład 2-13: --zrodlo z katalogiem karty_wlasne i --kody A13 daje kartę tą samą drogą.
    u = _srodowisko(tmp_path, _Przepisy({}), _teksty_z_cytatem())
    _karta(u, "A13", _json("A13"), _nakladka())

    kod_wyjscia = _cli(monkeypatch, u, "A13")

    assert kod_wyjscia == 0
    assert _wczytana(u, "A13")["kod"] == "A13"
