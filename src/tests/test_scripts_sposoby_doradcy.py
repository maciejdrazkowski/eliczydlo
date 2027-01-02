"""Przyjęcie kroku N15-3-2: przykłady 2.1 do 2.22 na fikcyjnych sposobach.

Prawdziwa nakładka, katalog sposobów i zbiór przepisów się nie zmieniają. Ścieżki wskazuje fixture `ustawienia`.
Sprawdzenie cytatu jest podmienione, bo tekstów aktów nie ma w repozytorium. Nazwy aktów i ELI idą z prawdziwego akty.toml.
"""

from __future__ import annotations

import json
import sys
import tomllib
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

SKRYPTY = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SKRYPTY))

import sposoby_doradcy as sd  # noqa: E402
from cytaty import WynikCytatu  # noqa: E402
from eliczydlo.moduly.doradca.sposoby import bledy_sposobu, wczytaj  # noqa: E402
from eliczydlo.silnik.kwoty import Jednostka  # noqa: E402
from eliczydlo.silnik.odmowa import Podstawa  # noqa: E402
from eliczydlo.silnik.okres import Okno  # noqa: E402
from eliczydlo.silnik.podstawa import Wartosc  # noqa: E402

_WARUNEK_DRUGI = "Drugi próbny warunek jest tu opisany w całości."
_TEZA_PRZECIW = "Nie czytałem tego orzeczenia, ale teza jest taka."


class _Przepisy:
    """Fałszywe przepisy. Znają klucze podane w konstruktorze i zwracają dla nich stałą wartość."""

    stan_prawny = date(2026, 12, 27)

    def __init__(self, klucze: tuple[str, ...] = ("pit.liniowy_stawka", "pit.internet_limit")) -> None:
        self._klucze = klucze

    def klucze(self) -> tuple[str, ...]:
        return self._klucze

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        if klucz not in self._klucze:
            raise KeyError(klucz)
        okno = Okno(od=date(2026, 1, 1), do=date(2026, 12, 31))
        return Wartosc(klucz, "Próbna wartość", Decimal("760"), Jednostka.ZL, okno, ())

    def tabela(self, klucz: str, dzien: date) -> None:
        raise KeyError(klucz)


class _Cytaty:
    """Stan podmienionego sprawdzenia cytatów: jaki skrót zwrócić, który cytat nie stoi w akcie i jakie brzmienia są przyszłe."""

    def __init__(self) -> None:
        self.sha = "sha-1"
        self.nieznalezione: set[str] = set()
        self.przyszle: tuple[date, ...] = ()
        self.dni: list[date] = []


@pytest.fixture(autouse=True)
def cytaty(monkeypatch: pytest.MonkeyPatch) -> _Cytaty:
    stan = _Cytaty()

    def sprawdz_cytat(przepisy: object, teksty: Path, p: Podstawa, dzien: date) -> WynikCytatu:
        stan.dni.append(dzien)
        if p.cytat in stan.nieznalezione:
            return WynikCytatu(znaleziony=False, w_jednostce=False, sha256="")
        return WynikCytatu(znaleziony=True, w_jednostce=True, sha256=stan.sha)

    def przyszle_brzmienia(teksty: Path, p: Podstawa, dzien: date) -> tuple[date, ...]:
        return stan.przyszle

    monkeypatch.setattr(sd, "sprawdz_cytat", sprawdz_cytat)
    monkeypatch.setattr(sd, "przyszle_brzmienia", przyszle_brzmienia)
    return stan


@pytest.fixture
def ustawienia(tmp_path: Path) -> sd.Ustawienia:
    return sd.Ustawienia(
        zrodlo=tmp_path / "zrodlo",
        teksty=tmp_path / "teksty",
        nakladki=tmp_path / "nakladki",
        wyjscie=tmp_path / "sposoby",
        katalog_kart=tmp_path / "karty",
        akty=(("ustawa o PIT", "DU/1991/350"),),
        przepisy=_Przepisy(),
    )


def _podstawa(akt: str, jednostka: str, cytat: str) -> dict[str, object]:
    return {"akt": akt, "jednostka": jednostka, "cytat": cytat, "plik": "probny.txt", "zgodny": True}


def _wpis(kod: str = "G901", **zmiany: object) -> dict[str, object]:
    wpis: dict[str, object] = {
        "kod": kod,
        "nazwa": "Próbny sposób",
        "werdykt": "DZIALA_WARUNKOWO",
        "dla_kogo": "Próbna firma na skali podatkowej.",
        "jednym_zdaniem": "Próbny sposób działa pod warunkami.",
        "warunki": ["Firma ma próbny warunek, który trzeba sprawdzić.", _WARUNEK_DRUGI],
        "jak_zrobic": ["Pierwszy próbny krok.", "Drugi próbny krok.", "Trzeci próbny krok."],
        "dowody": ["Próbna faktura"],
        "ile_daje_naprawde": "Próbna kwota bez liczb.",
        "co_moze_pojsc_zle": "Próbny urząd może mieć inne zdanie.",
        "co_mowia_zle": "Próbne źródło mówi inaczej.",
        "na_2027": "BEZ ZMIAN. Próbny sposób.",
        "podstawy": [_podstawa("ustawa o PIT", "art. 26gb ust. 1", "Próbny cytat.")],
        "orzeczenia": [],
        "karta": "B01",
        "gdzie": "JUZ_JEST",
        "co_zmienic_w_karcie": "",
        "plik_werdyktu": "probny",
        "zrodla": [],
        "temat": "PROBNY",
        "za": [{"zrodlo": "Próbne źródło", "teza": "Próbna teza za."}],
        "przeciw": [{"zrodlo": "Próbne źródło 2", "teza": "Próbna teza przeciw."}],
    }
    wpis.update(zmiany)
    return wpis


def _zrodlo(u: sd.Ustawienia, wpisy: list[dict[str, object]]) -> None:
    u.zrodlo.mkdir(parents=True, exist_ok=True)
    (u.zrodlo / "werdykty.json").write_text(json.dumps(wpisy, ensure_ascii=False), encoding="utf-8")
    triki = [{"kod": w["kod"], "nazwa": w["nazwa"], "werdykt": w["werdykt"], "karty": ["B01"]} for w in wpisy]
    (u.zrodlo / "triki-karty.json").write_text(json.dumps(triki, ensure_ascii=False), encoding="utf-8")


def _nakladka(kod: str = "G901", skalary: str = "", tablice: str = "", sprawdzono: str = "2026-12-27") -> str:
    # Pola proste muszą stać przed tabelami, bo TOML wiąże je z ostatnią tabelą.
    return (
        f"[{kod}]\nsprawdzono = {sprawdzono}\n{skalary}"
        f'[[{kod}.dotyczy]]\nopodatkowanie = ["SKALA", "LINIOWY"]\n{tablice}'
    )


def _zapisz_nakladke(u: sd.Ustawienia, tekst: str) -> None:
    u.nakladki.mkdir(parents=True, exist_ok=True)
    (u.nakladki / "G9.toml").write_text(tekst, encoding="utf-8")


def _czytaj(u: sd.Ustawienia) -> dict[str, dict[str, object]]:
    return tomllib.loads((u.wyjscie / "G9.toml").read_text(encoding="utf-8"))


def test_przyklad_2_1_poprawny_sposob_zapisany_bez_zmiany_werdyktu(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis()])
    _zapisz_nakladke(ustawienia, _nakladka())

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    assert _czytaj(ustawienia)["G901"]["werdykt"] == "DZIALA_WARUNKOWO"


def test_przyklad_2_2_brak_wpisu_w_nakladce_to_blad_i_plik_bez_zmian(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis("G901"), _wpis("G902")])
    _zapisz_nakladke(ustawienia, _nakladka("G901"))

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert "G902 nakładka: brak wpisu w nakładce" in raport.bledy
    assert not (ustawienia.wyjscie / "G9.toml").exists()


def test_przyklad_2_3_notatka_w_ile_daje_to_blad_pola_ile_daje(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis(ile_daje_naprawde="Mój rachunek bez liczb.")])
    _zapisz_nakladke(ustawienia, _nakladka())

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == ["G901 ile_daje: notatka robocza zamiast treści dla użytkownika"]
    assert not (ustawienia.wyjscie / "G9.toml").exists()


def test_przyklad_2_4_nowy_ile_daje_w_nakladce_zapisany(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis(ile_daje_naprawde="Mój rachunek bez liczb.")])
    _zapisz_nakladke(ustawienia, _nakladka(skalary='ile_daje = "Próbna kwota bez liczb."\n'))

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    assert _czytaj(ustawienia)["G901"]["ile_daje"] == "Próbna kwota bez liczb."


def test_przyklad_2_5_cytat_spoza_aktu_zapisany_z_wstrzymaniem(
    ustawienia: sd.Ustawienia, cytaty: _Cytaty
) -> None:
    cytaty.nieznalezione.add("Próbny cytat.")
    _zrodlo(ustawienia, [_wpis()])
    _zapisz_nakladke(ustawienia, _nakladka())

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    assert _czytaj(ustawienia)["G901"]["wstrzymane"] == "Nie potwierdziliśmy przepisu."
    assert "WSTRZYMANE G901: cytat nie stoi w tekście aktu." in raport.wiersze


def test_przyklad_2_6_poczatek_warunku_innego_w_40_znaku_to_blad(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis()])
    _zapisz_nakladke(
        ustawienia,
        _nakladka(tablice='[[G901.warunek]]\nnumer = 2\npoczatek = "Drugi próbny warunek jest tu inaczej opisany."\ntekst = "Nowy."\n'),
    )

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == ["G901 warunek pozycja 2: poczatek nie zgadza się z tekstem pozycji"]


def test_przyklad_2_7_usuniety_warunek_zostawia_pozostale_i_podaje_powod(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis()])
    poczatek = _WARUNEK_DRUGI[:40]
    _zapisz_nakladke(
        ustawienia,
        _nakladka(tablice=f'[[G901.warunek]]\nnumer = 2\npoczatek = "{poczatek}"\nusun = "Ten warunek jest w innym miejscu."\n'),
    )

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    assert _czytaj(ustawienia)["G901"]["warunki"] == ["Firma ma próbny warunek, który trzeba sprawdzić."]
    assert any("POMINIETY G901 warunek 2" in w and "Ten warunek jest w innym miejscu." in w for w in raport.wiersze)


def test_przyklad_2_8_tekst_i_usun_razem_to_blad(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis()])
    poczatek = _WARUNEK_DRUGI[:40]
    _zapisz_nakladke(
        ustawienia,
        _nakladka(
            tablice=(
                f'[[G901.warunek]]\nnumer = 2\npoczatek = "{poczatek}"\n'
                'tekst = "Nowy."\nusun = "Powód."\n'
            )
        ),
    )

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == ["G901 warunek pozycja 2: wpis ma mieć dokładnie jedno z pól tekst albo usun"]


def test_przyklad_2_9_teza_z_notatka_wymaga_wpisu_w_nakladce(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis(przeciw=[{"zrodlo": "Próbne źródło", "teza": _TEZA_PRZECIW}])])
    _zapisz_nakladke(ustawienia, _nakladka())

    raport = sd.uruchom(ustawienia, None, zapisz=True)
    assert raport.bledy == ["G901 przeciw pozycja 1: notatka robocza zamiast treści dla użytkownika"]

    poczatek = _TEZA_PRZECIW[:40]
    _zapisz_nakladke(
        ustawienia,
        _nakladka(tablice=f'[[G901.przeciw]]\nnumer = 1\npoczatek = "{poczatek}"\ntekst = "Próbna teza przeciw."\n'),
    )
    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    assert _czytaj(ustawienia)["G901"]["przeciw"][0]["teza"] == "Próbna teza przeciw."


def test_przyklad_2_10_na_2027_bez_zmian_bez_daty_i_potwierdzenia_to_blad(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis(na_2027="Zasady bez zmian.")])
    _zapisz_nakladke(ustawienia, _nakladka())

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == [
        "G901 na_2027: nie zaczyna się od „BEZ ZMIAN” i nie ma daty ani zmiana_2027_sprawdzona = true"
    ]


def test_przyklad_2_11_na_2027_z_potwierdzeniem_zapisany(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis(na_2027="Zasady bez zmian.")])
    _zapisz_nakladke(ustawienia, _nakladka(skalary="zmiana_2027_sprawdzona = true\n"))

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    assert _czytaj(ustawienia)["G901"]["na_2027"] == "Zasady bez zmian."


def test_przyklad_2_12_sposob_z_prawa_holenderskiego_pominiety(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis("G512")])
    _zapisz_nakladke(ustawienia, _nakladka("G512"))

    raport = sd.uruchom(ustawienia, ["G512"], zapisz=True)

    assert raport.bledy == []
    assert "POMINIETY G512: tylko prawo Holandii." in raport.wiersze
    assert not (ustawienia.wyjscie / "G5.toml").exists()


def test_przyklad_2_13_nazwa_aktu_z_pozycja_i_nieznany_akt(ustawienia: sd.Ustawienia) -> None:
    podstawy = [
        _podstawa("DU 2026 poz. 1585", "art. 1 pkt 12", "Próbny cytat."),
        _podstawa("PIT, DU 2026 poz. 592", "art. 26gb ust. 1", "Próbny cytat."),
    ]
    _zrodlo(ustawienia, [_wpis(podstawy=podstawy)])
    _zapisz_nakladke(ustawienia, _nakladka())

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    elis = [p["eli"] for p in _czytaj(ustawienia)["G901"]["podstawa"]]
    assert elis == ["DU/2026/1585", "DU/1991/350"]


def test_przyklad_2_13_nazwa_bez_pozycji_spoza_karty_akty_to_blad(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis(podstawy=[_podstawa("nowelizacja", "art. 1", "Próbny cytat.")])])
    _zapisz_nakladke(ustawienia, _nakladka())

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert len(raport.bledy) == 1
    assert raport.bledy[0].startswith("G901 podstawa pozycja 1: ")
    assert "nowelizacja" in raport.bledy[0]
    assert "nowelizacja" in raport.akty_brak


def test_przyklad_2_14_przyszle_brzmienie_w_raporcie_a_suma_dopiero_z_wpisem(
    ustawienia: sd.Ustawienia, cytaty: _Cytaty
) -> None:
    cytaty.przyszle = (date(2027, 1, 1),)
    _zrodlo(ustawienia, [_wpis()])
    _zapisz_nakladke(ustawienia, _nakladka())

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert any("PRZYSZLE G901 podstawa 1" in w and "01.01.2027" in w for w in raport.wiersze)
    assert _czytaj(ustawienia)["G901"]["podstawa"][0]["sha256"] == ["sha-1"]

    _zapisz_nakladke(
        ustawienia,
        _nakladka(
            tablice='[[G901.brzmienie]]\nnumer = 1\nsha256 = "sha-2"\npowod = "Ustawa ogłoszona na przyszłość."\n'
        ),
    )
    sd.uruchom(ustawienia, None, zapisz=True)

    assert _czytaj(ustawienia)["G901"]["podstawa"][0]["sha256"] == ["sha-1", "sha-2"]


def test_przyklad_2_15_brak_podstaw_zapisany_z_wstrzymaniem(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis(podstawy=[])])
    _zapisz_nakladke(ustawienia, _nakladka())

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    assert _czytaj(ustawienia)["G901"]["wstrzymane"] == "Nie potwierdziliśmy przepisu."
    assert "WSTRZYMANE G901: brak podstaw." in raport.wiersze


def test_przyklad_2_16_nielegalne_zapisane_bez_krokow_a_kroki_w_raporcie(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis(werdykt="NIELEGALNE")])
    _zapisz_nakladke(ustawienia, _nakladka())

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    assert _czytaj(ustawienia)["G901"]["kroki"] == []
    pominiete = [w for w in raport.wiersze if w.startswith("POMINIETY KROK G901 ")]
    assert len(pominiete) == 3


def test_przyklad_2_17_klucz_bez_przepisu_czeka_i_sposob_nie_wchodzi_do_pliku(
    ustawienia: sd.Ustawienia,
) -> None:
    _zrodlo(ustawienia, [_wpis()])
    tablice = '[[G901.wartosc]]\nnazwa = "limit"\nklucz = "pit.internet_limit"\n'
    _zapisz_nakladke(ustawienia, _nakladka(skalary='zdanie = "Próbny limit {limit}."\n', tablice=tablice))

    bez_klucza = _Przepisy(klucze=("pit.liniowy_stawka",))
    ustawienia_bez = sd.Ustawienia(
        zrodlo=ustawienia.zrodlo,
        teksty=ustawienia.teksty,
        nakladki=ustawienia.nakladki,
        wyjscie=ustawienia.wyjscie,
        katalog_kart=ustawienia.katalog_kart,
        akty=ustawienia.akty,
        przepisy=bez_klucza,
    )
    raport = sd.uruchom(ustawienia_bez, None, zapisz=True)

    assert raport.bledy == []
    assert "G901 czeka na pit.internet_limit" in raport.wiersze
    assert not (ustawienia.wyjscie / "G9.toml").exists()


def test_przyklad_2_17_po_pojawieniu_sie_klucza_sposob_zapisany(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis()])
    tablice = '[[G901.wartosc]]\nnazwa = "limit"\nklucz = "pit.internet_limit"\n'
    _zapisz_nakladke(ustawienia, _nakladka(skalary='zdanie = "Próbny limit {limit}."\n', tablice=tablice))

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    assert _czytaj(ustawienia)["G901"]["wartosc"][0]["klucz"] == "pit.internet_limit"


def test_przyklad_2_18_podstawa_bez_brzmienia_ma_pusta_sume_do_czasu_wpisu(
    ustawienia: sd.Ustawienia, cytaty: _Cytaty
) -> None:
    cytaty.sha = ""
    _zrodlo(ustawienia, [_wpis()])
    _zapisz_nakladke(ustawienia, _nakladka())

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    assert _czytaj(ustawienia)["G901"]["podstawa"][0]["sha256"] == []
    assert any(w.startswith("PUSTY SHA G901 podstawa 1") for w in raport.wiersze)

    cytaty.sha = ""
    _zapisz_nakladke(
        ustawienia,
        _nakladka(tablice='[[G901.brzmienie]]\nnumer = 1\nsha256 = "sha-nowe"\npowod = "Brzmienie z tekstu."\n'),
    )
    sd.uruchom(ustawienia, None, zapisz=True)

    assert _czytaj(ustawienia)["G901"]["podstawa"][0]["sha256"] == ["sha-nowe"]


def test_przyklad_2_19_stan_na_podstawy_decyduje_o_dniu_odczytu_cytatu(
    ustawienia: sd.Ustawienia, cytaty: _Cytaty
) -> None:
    podstawy = [
        _podstawa("ustawa o PIT", "art. 26gb ust. 1", "Próbny cytat."),
        _podstawa("ustawa o PIT", "art. 26gb ust. 2", "Drugi cytat."),
    ]
    _zrodlo(ustawienia, [_wpis(podstawy=podstawy)])
    tablice = '[[G901.podstawa]]\nnumer = 1\nstan_na = 2026-12-31\n'
    _zapisz_nakladke(ustawienia, _nakladka(tablice=tablice, sprawdzono="2027-01-05"))

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    assert date(2026, 12, 31) in cytaty.dni
    pierwsza = _czytaj(ustawienia)["G901"]["podstawa"][0]
    assert pierwsza["stan_na"] == date(2026, 12, 31)
    assert pierwsza["sha256"] == ["sha-1"]


def test_przyklad_2_20_podstawa_dodatkowa_dostaje_nastepny_numer(ustawienia: sd.Ustawienia) -> None:
    podstawy = [
        _podstawa("ustawa o PIT", "art. 26gb ust. 1", "Próbny cytat."),
        _podstawa("ustawa o PIT", "art. 26gb ust. 2", "Drugi cytat."),
    ]
    _zrodlo(ustawienia, [_wpis(podstawy=podstawy)])
    tablice = (
        '[[G901.podstawa_dodatkowa]]\neli = "DU/1992/86"\njednostka = "art. 18eb ust. 1"\n'
        'cytat = "Próbny przepis przejściowy."\n'
    )
    _zapisz_nakladke(ustawienia, _nakladka(tablice=tablice))

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    podstawy_zapisane = _czytaj(ustawienia)["G901"]["podstawa"]
    assert len(podstawy_zapisane) == 3
    assert podstawy_zapisane[2]["eli"] == "DU/1992/86"


def test_przyklad_2_21_kody_zmieniaja_tylko_podany_sposob(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis("G901"), _wpis("G902")])
    _zapisz_nakladke(ustawienia, _nakladka("G901") + _nakladka("G902"))
    sd.uruchom(ustawienia, None, zapisz=True)
    przed = _czytaj(ustawienia)

    _zapisz_nakladke(
        ustawienia,
        _nakladka("G901", skalary='zdanie = "Zmieniony próbny sposób."\n') + _nakladka("G902"),
    )
    raport = sd.uruchom(ustawienia, ["G901"], zapisz=True)

    po = _czytaj(ustawienia)
    assert raport.bledy == []
    assert po["G901"]["zdanie"] == "Zmieniony próbny sposób."
    assert po["G902"] == przed["G902"]


def test_przyklad_2_22_na_2027_z_notatka_to_blad_a_z_tekstem_zapisany(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis(na_2027="BEZ ZMIAN (nie znalazłem zmian w przepisach o tych kosztach).")])
    _zapisz_nakladke(ustawienia, _nakladka())

    raport = sd.uruchom(ustawienia, None, zapisz=True)
    assert raport.bledy == ["G901 na_2027: notatka robocza zamiast treści dla użytkownika"]

    _zapisz_nakladke(
        ustawienia,
        _nakladka(skalary="na_2027 = \"Bez zmian w przepisach podanych niżej, sprawdzono 27.12.2026.\"\n"),
    )
    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    assert _czytaj(ustawienia)["G901"]["na_2027"].startswith("Bez zmian")


def test_drugi_przebieg_nie_zmienia_wyniku(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis("G901"), _wpis("G902", ile_daje_naprawde="Próbna kwota bez liczb.")])
    _zapisz_nakladke(ustawienia, _nakladka("G901") + _nakladka("G902"))

    sd.uruchom(ustawienia, None, zapisz=True)
    pierwszy = (ustawienia.wyjscie / "G9.toml").read_bytes()
    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    assert (ustawienia.wyjscie / "G9.toml").read_bytes() == pierwszy


def test_zapisany_sposob_przechodzi_walidator(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis()])
    _zapisz_nakladke(ustawienia, _nakladka())

    sd.uruchom(ustawienia, None, zapisz=True)

    (sposob,) = wczytaj((ustawienia.wyjscie / "G9.toml").read_text(encoding="utf-8"), "G9.toml")
    assert bledy_sposobu(sposob, ustawienia.przepisy) == ()


def test_sprawdz_niczego_nie_zapisuje(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis()])
    _zapisz_nakladke(ustawienia, _nakladka())

    raport = sd.uruchom(ustawienia, None, zapisz=False)

    assert raport.bledy == []
    assert "G901" in raport.dane
    assert not (ustawienia.wyjscie / "G9.toml").exists()


def test_nieznane_pole_nakladki_to_blad(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis()])
    _zapisz_nakladke(ustawienia, _nakladka(skalary='pewnosc = "wysoka"\n'))

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == ["G901 pewnosc: nieznane pole w nakładce"]


def test_kwota_w_zdaniu_bez_nazwy_trafia_do_raportu(ustawienia: sd.Ustawienia) -> None:
    _zrodlo(ustawienia, [_wpis()])
    _zapisz_nakladke(ustawienia, _nakladka(skalary='zdanie = "Zwrot 760 zł rocznie."\n'))

    raport = sd.uruchom(ustawienia, None, zapisz=True)

    assert raport.bledy == []
    assert any(w.startswith("KWOTA G901 zdanie") for w in raport.wiersze)
