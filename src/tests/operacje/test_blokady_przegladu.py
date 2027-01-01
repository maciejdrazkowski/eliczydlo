"""Blokady przeglądu: deklaracja, kontrola pliku wejścia, błąd programu i pusta lista w CLI. Dane fikcyjne."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.operacje import cli
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    KrokPotwierdzenia,
    Operacja,
    PoleWejscia,
    Skutek,
    StanWykonania,
    WieleDokumentow,
    WynikKarta,
    WynikLista,
    WynikPlik,
    Zakres,
    sprawdz_plik,
)
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import Przygotowane, Wykonanie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import Zegar

ID = "0123456789abcdef0123456789abcdef"
SKROT = "a1b2c3d4e5f60718"


@dataclass(frozen=True, slots=True)
class Zapisano:
    tekst: str


@dataclass(frozen=True, slots=True)
class PodgladWpisu:
    skutki: tuple[str, ...]
    nazwa: str


@dataclass(frozen=True, slots=True)
class Odczyt:
    nazwa: str


@dataclass(frozen=True, slots=True)
class Wpis:
    nazwa: str
    plik: Plik


@dataclass(frozen=True, slots=True)
class Logowanie:
    nazwa: str
    pin: str | None


@dataclass(frozen=True, slots=True)
class Numer:
    numer: int


@dataclass(frozen=True, slots=True)
class Pozycja:
    stawka: str


@dataclass(frozen=True, slots=True)
class Rozliczenie:
    pozycje: tuple[Pozycja, ...]


@dataclass(frozen=True, slots=True)
class Wiersz:
    nazwa: str


@dataclass(frozen=True, slots=True)
class WynikListy:
    wiersze: tuple[Wiersz, ...] | list[Wiersz]
    uwagi: tuple[str, ...] | list[str]


ODCZYT = Operacja(
    klucz="kpir.odczyt",
    nazwa="Odczyt",
    opis="Dane wyłącznie testowe.",
    skutek=Skutek.ODCZYT,
    polecenie=Odczyt,
    wykonaj=lambda k, d: Zapisano(tekst=d.nazwa),
    pola=(PoleWejscia("nazwa", "Nazwa"),),
    wynik=WynikKarta(lambda w: f"Odczytano {w.tekst}."),
)

WPIS = Operacja(
    klucz="kpir.wpis",
    nazwa="Wpis",
    opis="Dane wyłącznie testowe.",
    skutek=Skutek.ZAPIS,
    polecenie=Wpis,
    wykonaj=lambda k, d: Zapisano(tekst=d.nazwa),
    pola=(PoleWejscia("nazwa", "Nazwa"), PoleWejscia("plik", "Plik", limit_bajtow=10, rozszerzenia=(".csv",))),
    wynik=WynikKarta(lambda w: f"Zapisano {w.tekst}."),
    cofniecie="Wpis usuniesz z dziennika.",
    potwierdzenie=KrokPotwierdzenia(
        podglad=lambda k, d: PodgladWpisu(skutki=("Dopisanie wpisu",), nazwa=d.nazwa),
        pytanie=lambda p: "Zapisać wpis?",
        dane=(KolumnaWyniku("nazwa", "Nazwa"),),
        przycisk="Zapisz",
    ),
)

POUFNE = Operacja(
    klucz="kpir.logowanie",
    nazwa="Logowanie",
    opis="Dane wyłącznie testowe.",
    skutek=Skutek.ZAPIS,
    polecenie=Logowanie,
    wykonaj=lambda k, d: Zapisano(tekst=d.nazwa),
    pola=(PoleWejscia("nazwa", "Nazwa"), PoleWejscia("pin", "Kod", poufne=True)),
    wynik=WynikKarta(lambda w: f"Zapisano {w.tekst}."),
    cofniecie="Wpis usuniesz z dziennika.",
    potwierdzenie=KrokPotwierdzenia(
        podglad=lambda k, d: PodgladWpisu(skutki=("Logowanie",), nazwa=d.nazwa),
        pytanie=lambda p: "Zapisać logowanie?",
        dane=(KolumnaWyniku("nazwa", "Nazwa"),),
        przycisk="Zapisz",
    ),
)

NUMERY = Operacja(
    klucz="kpir.wyslij_numery",
    nazwa="Wyślij numery",
    opis="Dane wyłącznie testowe.",
    skutek=Skutek.SIEC,
    polecenie=Numer,
    wykonaj=lambda k, d: Zapisano(tekst=str(d.numer)),
    pola=(PoleWejscia("numer", "Numer"),),
    wynik=WynikKarta(lambda w: f"Wysłano {w.tekst}."),
    potwierdzenie=KrokPotwierdzenia(
        podglad=lambda k, d: PodgladWpisu(skutki=("Wysłanie",), nazwa=str(d.numer)),
        pytanie=lambda p: "Wysłać?",
        dane=(),
        przycisk="Wyślij",
        wiele=WieleDokumentow(
            pytanie=lambda n: f"Wysłać {n} dokumenty?",
            przycisk=lambda n: "Wyślij wszystkie",
            wiersz=lambda p: ("Numer", p.nazwa),
        ),
    ),
    stan_wyniku=lambda w: StanWykonania.WYKONANE,
    odczytaj_wynik=lambda k, id_polecenia: None,
)

LISTA = WynikLista(kolumny=(KolumnaWyniku("nazwa", "Nazwa"),), pusto="Nie ma jeszcze wpisów.")

WPIS_POLE_PLIK = PoleWejscia("plik", "Plik", limit_bajtow=10, rozszerzenia=(".csv",))


def _modul(*operacje: object) -> types.ModuleType:
    modul = types.ModuleType("kpir_probny")
    modul.OPERACJE = operacje
    return modul


def _sr(tmp_path: Path, *operacje: object) -> Srodowisko:
    return Srodowisko(
        rejestr=Rejestr(moduly=(_modul(*operacje),)),
        zegar=Zegar(),
        porty=lambda config: Porty.zabronione(),
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )


def _przygotowane(*_: object) -> Przygotowane[PodgladWpisu]:
    return Przygotowane(podglad=PodgladWpisu(skutki=("Dopisanie wpisu",), nazwa="Maj"), skrot=SKROT, przepisz="")


def _wykonanie(*_: object) -> Wykonanie[Zapisano]:
    return Wykonanie(ID, "kpir.wpis", StanWykonania.WYKONANE, Zapisano(tekst="Maj"), None, powtorka=False)


def _podmien(monkeypatch: pytest.MonkeyPatch, nazwa: str, zamiennik: Callable[..., object]) -> list[str]:
    # Zapisuje, które wywołania doszły do funkcji, bo błąd w atrapie `main` zamienia na kod 4
    wywolania: list[str] = []

    def obejscie(*args: object, **kwargs: object) -> object:
        wywolania.append(nazwa)
        return zamiennik(*args, **kwargs)

    monkeypatch.setattr(cli, nazwa, obejscie)
    return wywolania


@pytest.fixture(autouse=True)
def _firma_w_katalogu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "firma.toml").write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_terminal", lambda: False)


def _plik(tmp_path: Path, nazwa: str, tresc: bytes) -> str:
    (tmp_path / nazwa).write_bytes(tresc)
    return nazwa


def _argv_wpis(*dodatkowe: str) -> list[str]:
    return ["kpir", "wpis", "--config", "firma.toml", "--nazwa", "Maj", *dodatkowe]


def _sledz_odczyty(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    # Zapisuje nazwy plików czytanych przez `Path.read_bytes`, żeby test widział każdy odczyt
    czytane: list[str] = []
    oryginal = Path.read_bytes

    def czytaj(self: Path) -> bytes:
        czytane.append(self.name)
        return oryginal(self)

    monkeypatch.setattr(Path, "read_bytes", czytaj)
    return czytane


# Błąd programu zamiast odmowy


def test_blad_programu_w_odczycie_daje_kod_4_bez_sladu_na_ekranie(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def odczytaj(*_: object) -> Zapisano:
        raise RuntimeError("wewnętrzny ślad")

    monkeypatch.setattr(cli, "odczytaj", odczytaj)

    kod = cli.main(["kpir", "odczyt", "--config", "firma.toml", "--nazwa", "Maj"], _sr(tmp_path, ODCZYT))

    out = capsys.readouterr().out
    assert kod == cli.KOD_BLAD
    assert cli.KOD_BLAD_PROGRAMU in out
    assert "Kod: " not in out
    assert "wewnętrzny ślad" not in out


def test_blad_programu_w_odczycie_w_json_daje_koperte_ze_stanem_blad(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def odczytaj(*_: object) -> Zapisano:
        raise RuntimeError("wewnętrzny ślad")

    monkeypatch.setattr(cli, "odczytaj", odczytaj)

    kod = cli.main(["kpir", "odczyt", "--config", "firma.toml", "--nazwa", "Maj", "--json"], _sr(tmp_path, ODCZYT))

    koperta = json.loads(capsys.readouterr().out)
    assert kod == cli.KOD_BLAD
    assert koperta["stan"] == "blad"
    assert koperta["odmowa"] == []


# Osobny proces, bo pytest podpina własne handlery i ślad na stderr nie zostałby zmierzony tak jak w wierszu poleceń.
SKRYPT_BLEDU = '''
import sys
import types
from dataclasses import dataclass
from pathlib import Path

from eliczydlo.operacje import cli
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import Zegar


@dataclass(frozen=True, slots=True)
class Odczyt:
    nazwa: str


def _odczyt(k, d):
    raise RuntimeError("wewnetrzny slad")


OPERACJA = Operacja(
    klucz="kpir.odczyt",
    nazwa="Odczyt",
    opis="Dane wylacznie testowe.",
    skutek=Skutek.ODCZYT,
    polecenie=Odczyt,
    wykonaj=_odczyt,
    pola=(PoleWejscia("nazwa", "Nazwa"),),
    wynik=WynikKarta(lambda w: "x"),
)
MODUL = types.ModuleType("kpir_probny")
MODUL.OPERACJE = (OPERACJA,)
SR = Srodowisko(
    rejestr=Rejestr(moduly=(MODUL,)),
    zegar=Zegar(),
    porty=lambda config: Porty.zabronione(),
    nowe_id=lambda: "0123456789abcdef0123456789abcdef",
    katalog_danych=Path(sys.argv[1]),
    baza=baza_firmy,
)
cli.odczytaj = lambda sr, config, wykonawca, op, dane: _odczyt(None, None)
sys.exit(cli.main(sys.argv[2:], SR))
'''


def _uruchom_blad(tmp_path: Path, *dodatkowe: str) -> subprocess.CompletedProcess[str]:
    (tmp_path / "firma.toml").write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    return subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            SKRYPT_BLEDU,
            str(tmp_path),
            "kpir",
            "odczyt",
            "--config",
            str(tmp_path / "firma.toml"),
            "--nazwa",
            "Maj",
            *dodatkowe,
        ],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def test_blad_programu_w_procesie_zapisuje_slad_na_stderr_a_stdout_mowi_prawde(tmp_path: Path) -> None:
    wynik = _uruchom_blad(tmp_path)

    assert wynik.returncode == cli.KOD_BLAD
    assert "RuntimeError: wewnetrzny slad" in wynik.stderr
    assert "Traceback" in wynik.stderr
    assert "Traceback" not in wynik.stdout
    assert "Opis błędu jest na stderr." in wynik.stdout
    assert "logu" not in wynik.stdout


def test_blad_programu_w_procesie_w_json_daje_koperte_a_slad_zostaje_na_stderr(tmp_path: Path) -> None:
    wynik = _uruchom_blad(tmp_path, "--json")

    koperta = json.loads(wynik.stdout)
    assert wynik.returncode == cli.KOD_BLAD
    assert koperta["stan"] == "blad"
    assert "RuntimeError: wewnetrzny slad" in wynik.stderr
    assert "wewnetrzny slad" not in wynik.stdout


def test_blad_programu_w_podgladzie_daje_kod_4(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def przygotuj(*_: object) -> Przygotowane[PodgladWpisu]:
        raise RuntimeError("wewnętrzny ślad")

    monkeypatch.setattr(cli, "przygotuj", przygotuj)
    _plik(tmp_path, "wyciag.csv", b"abc")

    kod = cli.main(_argv_wpis("--plik", "wyciag.csv"), _sr(tmp_path, WPIS))

    assert kod == cli.KOD_BLAD
    assert cli.KOD_BLAD_PROGRAMU in capsys.readouterr().out


# Podgląd bez skutków


@pytest.mark.parametrize(
    ("skutki", "dodatkowe"),
    [
        pytest.param((), (), id="pusta-lista-tekst"),
        pytest.param((), ("--json",), id="pusta-lista-json"),
        pytest.param((5, "Dopisanie"), (), id="zly-typ-w-liscie"),
    ],
)
def test_podglad_bez_skutkow_zatrzymuje_sie_bledem_i_nie_pyta_o_tak(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    skutki: tuple[object, ...],
    dodatkowe: tuple[str, ...],
) -> None:
    def przygotuj(*_: object) -> Przygotowane[object]:
        podglad = PodgladWpisu(skutki=skutki, nazwa="Maj")  # type: ignore[arg-type]
        return Przygotowane(podglad=podglad, skrot=SKROT, przepisz="")

    monkeypatch.setattr(cli, "_terminal", lambda: True)
    pytania = _podmien(monkeypatch, "_pytaj", lambda pytanie: "TAK")
    zapisy = _podmien(monkeypatch, "wykonaj", _wykonanie)
    monkeypatch.setattr(cli, "przygotuj", przygotuj)
    _plik(tmp_path, "wyciag.csv", b"abc")

    kod = cli.main(_argv_wpis("--plik", "wyciag.csv", *dodatkowe), _sr(tmp_path, WPIS))

    assert kod == cli.KOD_BLAD
    assert pytania == []
    assert zapisy == []
    capsys.readouterr()


# Zgoda w terminalu


@pytest.mark.parametrize(("odpowiedz", "kod"), [("nie", cli.KOD_ODMOWA), ("TAK", cli.KOD_OK)])
def test_zgoda_w_terminalu_zapisuje_tylko_po_tak(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    odpowiedz: str,
    kod: int,
) -> None:
    monkeypatch.setattr(cli, "_terminal", lambda: True)
    monkeypatch.setattr(cli, "przygotuj", _przygotowane)
    _podmien(monkeypatch, "_pytaj", lambda pytanie: odpowiedz)
    zapisy = _podmien(monkeypatch, "wykonaj", _wykonanie)
    _plik(tmp_path, "wyciag.csv", b"abc")

    wynik = cli.main(_argv_wpis("--plik", "wyciag.csv"), _sr(tmp_path, WPIS))

    assert wynik == kod
    assert zapisy == (["wykonaj"] if kod == cli.KOD_OK else [])
    if kod == cli.KOD_ODMOWA:
        assert "Anulowano, nic nie zapisano." in capsys.readouterr().out
    else:
        capsys.readouterr()


# Tekstowe wyjście listy


def test_pusta_lista_przez_filtr_mowi_o_filtrze_a_nie_o_braku_wpisow(capsys: pytest.CaptureFixture[str]) -> None:
    cli._wypisz_liste(LISTA, WynikListy(wiersze=(), uwagi=("Żaden wpis nie pasuje do filtra.",)))

    out = capsys.readouterr().out
    assert out == "Uwaga: Żaden wpis nie pasuje do filtra.\n"
    assert "Nie ma jeszcze wpisów" not in out


def test_pusta_lista_bez_uwagi_pokazuje_pusto(capsys: pytest.CaptureFixture[str]) -> None:
    cli._wypisz_liste(LISTA, WynikListy(wiersze=(), uwagi=()))

    assert capsys.readouterr().out == "Nie ma jeszcze wpisów.\n"


def test_niepusta_lista_drukuje_wiersze_i_uwagi(capsys: pytest.CaptureFixture[str]) -> None:
    cli._wypisz_liste(LISTA, WynikListy(wiersze=(Wiersz(nazwa="Maj"),), uwagi=("Jeden wpis odpadł.",)))

    assert capsys.readouterr().out.splitlines() == ["Nazwa", "Maj", "Uwaga: Jeden wpis odpadł."]


@pytest.mark.parametrize(
    "wynik",
    [
        pytest.param(WynikListy(wiersze=[Wiersz(nazwa="Maj")], uwagi=()), id="wiersze-lista"),
        pytest.param(WynikListy(wiersze=(), uwagi=[1]), id="uwagi-zly-typ"),
    ],
)
def test_zly_typ_wyniku_listy_to_blad_programu(wynik: WynikListy) -> None:
    with pytest.raises(TypeError):
        cli._wypisz_liste(LISTA, wynik)


def test_okres_pokazuje_caly_miesiac_jako_miesiac_a_zakres_jako_daty() -> None:
    assert cli._okres_tekst(Okres.miesiac(2026, 3)) == "2026-03"
    assert cli._okres_tekst(Okres(od=date(2026, 3, 5), do=date(2026, 3, 20))) == "2026-03-05 do 2026-03-20"


# Dane z pliku i z opcji


def test_dane_z_polem_poufnym_daja_odmowe_skladni_i_nic_nie_zapisuja(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "dane.json").write_text(json.dumps({"nazwa": "Maj", "pin": "1234"}), encoding="utf-8")
    zapisy = _podmien(monkeypatch, "wykonaj", _wykonanie)
    przygotowania = _podmien(monkeypatch, "przygotuj", _przygotowane)

    kod = cli.main(
        ["kpir", "logowanie", "--config", "firma.toml", "--dane", "dane.json"], _sr(tmp_path, POUFNE)
    )

    assert kod == cli.KOD_SKLADNIA
    assert zapisy == []
    assert przygotowania == []
    assert "pin" in capsys.readouterr().err


def test_dane_z_polem_wielokrotnym_daja_odmowe_skladni(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "dane.json").write_text(json.dumps({"numer": "1"}), encoding="utf-8")
    zapisy = _podmien(monkeypatch, "wykonaj_wiele", lambda sr, z: ())
    przygotowania = _podmien(monkeypatch, "przygotuj_wiele", lambda *_: None)

    kod = cli.main(
        ["kpir", "wyslij-numery", "--config", "firma.toml", "--dane", "dane.json"], _sr(tmp_path, NUMERY)
    )

    assert kod == cli.KOD_SKLADNIA
    assert zapisy == []
    assert przygotowania == []
    capsys.readouterr()


def test_dane_i_opcja_tego_samego_pola_daja_odmowe_skladni(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "dane.json").write_text(json.dumps({"nazwa": "Maj"}), encoding="utf-8")
    przygotowania = _podmien(monkeypatch, "przygotuj", _przygotowane)

    kod = cli.main(
        ["kpir", "wpis", "--config", "firma.toml", "--dane", "dane.json", "--nazwa", "Czerwiec"], _sr(tmp_path, WPIS)
    )

    assert kod == cli.KOD_SKLADNIA
    assert przygotowania == []
    assert "nazwa" in capsys.readouterr().err


def test_zly_id_polecenia_daje_kod_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    kod = cli.main(_argv_wpis("--id-polecenia", "zle"), _sr(tmp_path, WPIS))

    assert kod == cli.KOD_SKLADNIA
    assert "--id-polecenia" in capsys.readouterr().err


# Pole pliku: rozszerzenie i limit


def test_zle_rozszerzenie_odmawia_przed_podgladem(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _plik(tmp_path, "wyciag.txt", b"abc")
    przygotowania = _podmien(monkeypatch, "przygotuj", _przygotowane)
    czytane = _sledz_odczyty(monkeypatch)

    kod = cli.main(_argv_wpis("--plik", "wyciag.txt"), _sr(tmp_path, WPIS))

    out = capsys.readouterr().out
    assert kod == cli.KOD_ODMOWA
    assert "Kod: operacje.zle_rozszerzenie" in out
    assert przygotowania == []
    # Rozszerzenie sprawdza się przed odczytem, więc bajty pliku nie trafiają do pamięci
    assert "wyciag.txt" not in czytane


def test_za_duzy_plik_odmawia_przed_podgladem(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _plik(tmp_path, "wyciag.csv", b"0123456789A")
    przygotowania = _podmien(monkeypatch, "przygotuj", _przygotowane)
    czytane = _sledz_odczyty(monkeypatch)

    kod = cli.main(_argv_wpis("--plik", "wyciag.csv"), _sr(tmp_path, WPIS))

    out = capsys.readouterr().out
    assert kod == cli.KOD_ODMOWA
    assert "Kod: operacje.plik_za_duzy" in out
    assert przygotowania == []
    # Rozmiar sprawdza się przed odczytem, więc za duży plik nie trafia do pamięci
    assert "wyciag.csv" not in czytane


def test_plik_o_rozmiarze_rownym_limitowi_idzie_do_podgladu(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _plik(tmp_path, "wyciag.csv", b"0123456789")
    przygotowania = _podmien(monkeypatch, "przygotuj", _przygotowane)

    kod = cli.main(_argv_wpis("--plik", "wyciag.csv"), _sr(tmp_path, WPIS))

    assert kod == cli.KOD_ODMOWA
    assert przygotowania == ["przygotuj"]
    assert "Aby wykonać, uruchom:" in capsys.readouterr().out


@pytest.mark.parametrize("nazwa", ["wyciag.txt", "wyciag", "wyciag.csv.bak"])
def test_sprawdz_plik_odrzuca_rozszerzenie_spoza_deklaracji(nazwa: str) -> None:
    with pytest.raises(Odmowa) as blad:
        sprawdz_plik(WPIS_POLE_PLIK, nazwa, 1)

    assert blad.value.kod == "operacje.zle_rozszerzenie"
    assert blad.value.pole == "plik"


@pytest.mark.parametrize("nazwa", ["wyciag.csv", "WYCIAG.CSV"])
def test_sprawdz_plik_przepuszcza_rozszerzenie_bez_wzgledu_na_wielkosc_liter(nazwa: str) -> None:
    sprawdz_plik(WPIS_POLE_PLIK, nazwa, 10)


def test_sprawdz_plik_odrzuca_rozmiar_ponad_limit() -> None:
    with pytest.raises(Odmowa) as blad:
        sprawdz_plik(WPIS_POLE_PLIK, "wyciag.csv", 11)

    assert blad.value.kod == "operacje.plik_za_duzy"


# Deklaracja odrzuca błędy przy budowie


def _operacja(pola: tuple[PoleWejscia, ...], polecenie: type = Odczyt, **zmiany: object) -> Operacja:
    parametry: dict[str, object] = {
        "klucz": "kpir.probna",
        "nazwa": "Próbna",
        "opis": "Dane wyłącznie testowe.",
        "skutek": Skutek.ODCZYT,
        "polecenie": polecenie,
        "wykonaj": lambda k, d: Zapisano(tekst=d.nazwa),
        "pola": pola,
        "wynik": WynikKarta(lambda w: w.tekst),
    }
    parametry.update(zmiany)
    return Operacja(**parametry)


def test_pole_bez_pola_w_dataklasie_nie_przechodzi_budowy() -> None:
    with pytest.raises(ValueError, match="nieistnieje"):
        _operacja((PoleWejscia("nazwa", "Nazwa"), PoleWejscia("nieistnieje", "Zbędne")))


def test_pozycja_bez_pola_w_dataklasie_nie_przechodzi_budowy() -> None:
    elementy = (PoleWejscia("stawka", "Stawka"), PoleWejscia("zbedne", "Zbędne"))
    pozycje = PoleWejscia("pozycje", "Pozycje", pozycje=elementy)
    with pytest.raises(ValueError, match="zbedne"):
        _operacja((pozycje,), polecenie=Rozliczenie)


def test_osobny_proces_poza_programem_nie_przechodzi_budowy() -> None:
    with pytest.raises(ValueError, match="osobny_proces"):
        _operacja((PoleWejscia("nazwa", "Nazwa"),), osobny_proces=True)


def test_osobny_proces_przy_zakresie_programu_przechodzi_budowe() -> None:
    op = _operacja((PoleWejscia("nazwa", "Nazwa"),), osobny_proces=True, zakres=Zakres.PROGRAM)
    assert op.osobny_proces


def test_wynik_plik_poza_odczytem_nie_przechodzi_budowy() -> None:
    with pytest.raises(ValueError, match="ODCZYT"):
        _operacja((PoleWejscia("nazwa", "Nazwa"),), skutek=Skutek.ZAPIS, wynik=WynikPlik(limit_bajtow=10))


def test_plik_bez_limitu_nie_przechodzi_budowy() -> None:
    with pytest.raises(ValueError, match="limit_bajtow"):
        _operacja((PoleWejscia("nazwa", "Nazwa"), PoleWejscia("plik", "Plik")), polecenie=Wpis)


@pytest.mark.parametrize("rozszerzenie", ["CSV", ".CSV", "csv", ".tar.gz", ""])
def test_zly_zapis_rozszerzenia_nie_przechodzi_budowy(rozszerzenie: str) -> None:
    pole = PoleWejscia("plik", "Plik", limit_bajtow=10, rozszerzenia=(rozszerzenie,))
    with pytest.raises(ValueError, match="kropką i małymi literami"):
        _operacja((PoleWejscia("nazwa", "Nazwa"), pole), polecenie=Wpis)


def test_rozszerzenie_z_kropka_i_malymi_literami_przechodzi_budowe() -> None:
    pole = PoleWejscia("plik", "Plik", limit_bajtow=10, rozszerzenia=(".csv", ".pdf"))
    assert _operacja((PoleWejscia("nazwa", "Nazwa"), pole), polecenie=Wpis).pola[1].rozszerzenia == (".csv", ".pdf")


@pytest.mark.parametrize("nazwa", ["wyciag.CSV", "WYCIAG.Csv"])
def test_sprawdz_plik_porownuje_rozszerzenie_bez_wzgledu_na_wielkosc_liter(nazwa: str) -> None:
    sprawdz_plik(WPIS_POLE_PLIK, nazwa, 10)


def test_limit_przy_polu_tekstowym_nie_przechodzi_budowy() -> None:
    with pytest.raises(ValueError, match="tylko przy polu pliku"):
        _operacja((PoleWejscia("nazwa", "Nazwa", limit_bajtow=10),))
