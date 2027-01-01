"""Ramka okna: okno pywebview, pytanie pierwszego startu, drugie uruchomienie i tryb serwera.

pywebview jest atrapą modułu `webview`, więc test nie otwiera okna. Jedna gałąź sprawdza prawdziwą
bibliotekę, o ile jest zainstalowana. Dane są fikcyjne, a katalogi domowe leżą w katalogu tymczasowym.
"""

from __future__ import annotations

import inspect
import subprocess
import sys
import threading
import types
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, cast

import pytest

from eliczydlo.okno import ramka


class _Zdarzenie:
    def __iadd__(self, _uchwyt: object) -> _Zdarzenie:
        return self


class _Okno:
    def __init__(self) -> None:
        self.events = types.SimpleNamespace(closed=_Zdarzenie(), shown=threading.Event())
        self.zniszczone = False

    def destroy(self) -> None:
        self.zniszczone = True


class _Webview(types.ModuleType):
    """Atrapa pywebview. `start` od razu wywołuje funkcję startową z oknem, jak zrobiłaby to pętla GUI."""

    def __init__(self) -> None:
        super().__init__("webview")
        self.settings: dict[str, object] = {"ALLOW_DOWNLOADS": False}
        self.kwargs_okna: dict[str, object] = {}
        self.kwargs_start: dict[str, object] = {}
        self.okno = _Okno()
        self.FileDialog = types.SimpleNamespace(OPEN=10, FOLDER=20, SAVE=30)

    def create_window(self, _tytul: str, _url: str, **kwargs: object) -> _Okno:
        self.kwargs_okna = kwargs
        return self.okno

    def start(self, func: Callable[[_Okno], None] | None, args: tuple[_Okno], **kwargs: object) -> None:
        self.kwargs_start = kwargs
        # Pywebview ustawia `shown`, gdy okno się pokazało, zanim pętla GUI wywoła funkcję startową.
        for okno in args:
            okno.events.shown.set()
        if func is not None:
            func(*args)


class _Uchwyt:
    """Atrapa procesu strony: kończy się od razu z kodem 0."""

    stdin = None

    def wait(self, timeout: float | None = None) -> int:
        return 0


@pytest.fixture
def dom(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Bilet wchodzi do katalogu domowego, a jego rodzic musi istnieć (`zapisz_bilet` nie tworzy go).
    (tmp_path / "dom").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "dom"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "dom"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "stan"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "stan-win"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "dane"))
    return tmp_path


@pytest.fixture
def webview(monkeypatch: pytest.MonkeyPatch) -> _Webview:
    atrapa = _Webview()
    monkeypatch.setitem(sys.modules, "webview", atrapa)
    return atrapa


@pytest.fixture
def komunikaty(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    zebrane: list[str] = []
    monkeypatch.setattr(ramka, "komunikat_systemowy", lambda _tytul, tresc: zebrane.append(tresc))
    return zebrane


# Ramka dostaje opcje, program bazowy i argumenty strony, każde po swoim `--`.
ARGV = ["--", "polecenie-strony", "--", "strona-lokalna"]


def _okno_toml(tmp_path: Path, tresc: str) -> Path:
    plik = tmp_path / "okno.toml"
    plik.write_text(tresc, encoding="utf-8")
    return plik


def _ustaw_plik_okna(monkeypatch: pytest.MonkeyPatch, plik: Path) -> None:
    monkeypatch.setattr(ramka, "_plik_okna", lambda: plik)


def test_okno_wlacza_pobieranie_a_private_mode_idzie_do_start(webview: _Webview) -> None:
    ramka._pokaz_okno("http://127.0.0.1:43127", "/start?bilet=x", None, pytac=False)
    assert webview.settings["ALLOW_DOWNLOADS"] is True
    assert "private_mode" not in webview.kwargs_okna
    assert webview.kwargs_start["private_mode"] is True


def test_pywebview_ma_parametry_uzyte_w_ramce() -> None:
    webview = pytest.importorskip("webview")
    assert "private_mode" in inspect.signature(webview.start).parameters
    assert "private_mode" not in inspect.signature(webview.create_window).parameters
    assert "ALLOW_DOWNLOADS" in webview.settings


def test_nie_na_pytanie_pierwszego_startu_zapisuje_przegladarke_i_zamyka_okno(
    webview: _Webview, monkeypatch: pytest.MonkeyPatch, dom: Path
) -> None:
    plik = _okno_toml(dom, '[okno]\ntryb = "lokalny"\n')
    _ustaw_plik_okna(monkeypatch, plik)
    monkeypatch.setattr(ramka, "zapytaj_systemowo", lambda _tytul, _tresc: False)
    assert ramka._pokaz_okno("http://127.0.0.1:1", "/", None, pytac=True) is True
    assert webview.okno.zniszczone is True
    assert 'widok = "przegladarka"' in plik.read_text(encoding="utf-8")


def test_tak_na_pytanie_pierwszego_startu_zostaje_w_oknie(
    webview: _Webview, monkeypatch: pytest.MonkeyPatch, dom: Path
) -> None:
    plik = _okno_toml(dom, '[okno]\ntryb = "lokalny"\n')
    _ustaw_plik_okna(monkeypatch, plik)
    monkeypatch.setattr(ramka, "zapytaj_systemowo", lambda _tytul, _tresc: True)
    assert ramka._pokaz_okno("http://127.0.0.1:1", "/", None, pytac=True) is False
    assert 'widok = "okno"' in plik.read_text(encoding="utf-8")


def test_nie_na_pytanie_otwiera_przegladarke_z_nowym_biletem(
    webview: _Webview, monkeypatch: pytest.MonkeyPatch, dom: Path
) -> None:
    plik = _okno_toml(dom, '[okno]\ntryb = "lokalny"\n')
    _ustaw_plik_okna(monkeypatch, plik)
    monkeypatch.setattr(ramka, "brak_skladnikow", lambda _platforma: None)
    monkeypatch.setattr(ramka, "_pytac_o_widok", lambda _pierwszy: True)
    monkeypatch.setattr(ramka, "zapytaj_systemowo", lambda _tytul, _tresc: False)
    kolejka: list[str | None] = [None, "/bilet-nowy"]
    monkeypatch.setattr(ramka, "otworz_w_dzialajacej", lambda _stan: kolejka.pop(0))
    proces = ramka.Proces(
        uchwyt=cast("subprocess.Popen[str]", _Uchwyt()),
        adres="http://127.0.0.1:43127",
        wejscie="/start?bilet=stary",
    )
    monkeypatch.setattr(ramka, "uruchom_strone", lambda _u, limit_s=90: proces)
    otwarte: list[str] = []
    monkeypatch.setattr(ramka.webbrowser, "open", lambda adres: otwarte.append(adres) or True)

    assert ramka._uruchom(ARGV) == 0
    assert len(otwarte) == 1
    assert otwarte[0].startswith("file:")
    assert 'widok = "przegladarka"' in plik.read_text(encoding="utf-8")


def test_drugie_zwykle_uruchomienie_daje_juz_otwarte(monkeypatch: pytest.MonkeyPatch, dom: Path) -> None:
    plik = _okno_toml(dom, '[okno]\ntryb = "lokalny"\nwidok = "okno"\n')
    _ustaw_plik_okna(monkeypatch, plik)
    monkeypatch.setattr(ramka, "otworz_w_dzialajacej", lambda _stan: "/zywy-bilet")
    with pytest.raises(ramka.Odmowa) as blad:
        ramka._uruchom(ARGV)
    assert blad.value.kod == "okno.juz_otwarte"


def test_main_zamienia_odmowe_na_komunikat_i_kod_1(
    monkeypatch: pytest.MonkeyPatch, dom: Path, komunikaty: list[str]
) -> None:
    plik = _okno_toml(dom, '[okno]\ntryb = "lokalny"\nwidok = "okno"\n')
    _ustaw_plik_okna(monkeypatch, plik)
    monkeypatch.setattr(ramka, "otworz_w_dzialajacej", lambda _stan: "/zywy-bilet")
    assert ramka.main(ARGV) == 1
    assert komunikaty == ["eLiczydło jest już otwarty. Uruchom go z --przegladarka, aby otworzyć nową kartę."]


def test_brak_skladnikow_pokazuje_co_zainstalowac_i_otwiera_przegladarke(
    monkeypatch: pytest.MonkeyPatch, dom: Path, komunikaty: list[str]
) -> None:
    plik = _okno_toml(dom, '[okno]\ntryb = "lokalny"\nwidok = "okno"\n')
    _ustaw_plik_okna(monkeypatch, plik)
    monkeypatch.setattr(ramka, "brak_skladnikow", lambda _platforma: "Brak WebKitGTK 4.1.")
    monkeypatch.setattr(ramka, "otworz_w_dzialajacej", lambda _stan: None)
    wywolania: list[ramka.UstawieniaOkna] = []
    monkeypatch.setattr(ramka, "tryb_przegladarki", lambda u: wywolania.append(u) or 0)
    assert ramka._uruchom(ARGV) == 0
    assert komunikaty == ["Brak WebKitGTK 4.1. Program otwiera stronę w przeglądarce."]
    assert len(wywolania) == 1


@pytest.mark.parametrize(
    ("kod", "zlecenie_jest", "wykonano"),
    [(20, True, True), (20, False, False), (21, True, False), (22, True, False), (0, True, False)],
)
def test_zlecenie_ksiag_wykonuje_ramka_tylko_po_kodzie_20(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kod: int,
    zlecenie_jest: bool,
    wykonano: bool,
) -> None:
    if zlecenie_jest:
        (tmp_path / "zlecenie-ksiag.json").write_text("{}", encoding="utf-8")
    wykonane: list[Path] = []
    monkeypatch.setattr(ramka, "wykonaj_zlecenie", lambda _program, zlecenie: wykonane.append(zlecenie) or 0)
    u = ramka.UstawieniaOkna(
        tryb="lokalny",
        adres="",
        widok="okno",
        stan=tmp_path,
        program=("python", "-m", "eliczydlo.wejscie_cli"),
        argumenty=("strona-lokalna",),
    )
    assert ramka._po_stronie(u, kod) == kod
    assert len(wykonane) == (1 if wykonano else 0)


def test_tryb_serwera_otwiera_adres_bez_lokalnej_strony(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def nie_uruchamiaj(_u: object, limit_s: int = 90) -> None:
        raise AssertionError("W trybie serwera strona lokalna nie może startować.")

    monkeypatch.setattr(ramka, "uruchom_strone", nie_uruchamiaj)
    u = ramka.UstawieniaOkna(
        tryb="serwer",
        adres="https://ksiegi.example",
        widok="okno",
        stan=tmp_path,
        program=(),
        argumenty=(),
    )
    assert ramka._cel(u) == ("https://ksiegi.example", "/", None)


_OKNO_SERWER_Z_KOPIA = (
    '[okno]\ntryb = "serwer"\nadres = "https://ksiegi.example"\n'
    '[okno.kopia]\nssh = "/usr/bin/ssh"\nhost = "eliczydlo-okno"\npolecenie = "eliczydlo zdalnie"\n'
    'katalog = "/kopie"\n'
)
ADRES_STRONY_LOKALNEJ = "http://127.0.0.1:43127"


def _nie_sprawdzaj_serwera(_adres: str) -> None:
    raise AssertionError("Kopia nie może sprawdzać adresu serwera.")


def _strona_lokalna(monkeypatch: pytest.MonkeyPatch) -> list[ramka.UstawieniaOkna]:
    """Atrapa `uruchom_strone`: zapamiętuje ustawienia i zwraca stronę, która już podała swój adres."""
    uruchomione: list[ramka.UstawieniaOkna] = []

    def uruchom(u: ramka.UstawieniaOkna, limit_s: int = 90) -> ramka.Proces:
        uruchomione.append(u)
        return ramka.Proces(
            uchwyt=cast("subprocess.Popen[str]", _Uchwyt()),
            adres=ADRES_STRONY_LOKALNEJ,
            wejscie="/start?bilet=x",
        )

    monkeypatch.setattr(ramka, "uruchom_strone", uruchom)
    return uruchomione


def test_kopia_przy_serwerze_uruchamia_strone_lokalna(
    monkeypatch: pytest.MonkeyPatch, dom: Path, tmp_path: Path
) -> None:
    # Serwer nie odpowiada, a okno.toml dalej ma tryb serwera i adres. Kopia idzie na stronę lokalną.
    plik = _okno_toml(dom, _OKNO_SERWER_Z_KOPIA)
    monkeypatch.setattr(ramka, "sprawdz_adres", _nie_sprawdzaj_serwera)
    uruchomione = _strona_lokalna(monkeypatch)
    u, _pierwszy = ramka._czytaj_okno(plik, tmp_path, ("P",), ("strona-lokalna", "--kopia"), kopia=True)
    adres, wejscie, proces = ramka._cel(u)
    assert (adres, wejscie) == (ADRES_STRONY_LOKALNEJ, "/start?bilet=x")
    assert proces is not None
    assert uruchomione == [u]


def test_kopia_w_oknie_pokazuje_strone_lokalna(monkeypatch: pytest.MonkeyPatch, dom: Path) -> None:
    _ustaw_plik_okna(monkeypatch, _okno_toml(dom, _OKNO_SERWER_Z_KOPIA))
    monkeypatch.setattr(ramka, "sprawdz_adres", _nie_sprawdzaj_serwera)
    monkeypatch.setattr(ramka, "brak_skladnikow", lambda _platforma: None)
    monkeypatch.setattr(ramka, "otworz_w_dzialajacej", lambda _stan: None)
    uruchomione = _strona_lokalna(monkeypatch)
    pokazane: list[str] = []

    def pokaz(adres: str, _wejscie: str, _proces: ramka.Proces | None, _pytac: bool) -> bool:
        pokazane.append(adres)
        return False

    monkeypatch.setattr(ramka, "_pokaz_okno", pokaz)
    assert ramka.main(["--kopia", "--", "P", "--", "strona-lokalna", "--kopia"]) == 0
    assert pokazane == [ADRES_STRONY_LOKALNEJ]
    assert [u.kopia for u in uruchomione] == [True]


def test_kopia_w_przegladarce_uruchamia_strone_lokalna(monkeypatch: pytest.MonkeyPatch, dom: Path) -> None:
    _ustaw_plik_okna(monkeypatch, _okno_toml(dom, _OKNO_SERWER_Z_KOPIA))
    monkeypatch.setattr(ramka, "sprawdz_adres", _nie_sprawdzaj_serwera)
    monkeypatch.setattr(ramka, "otworz_w_dzialajacej", lambda _stan: None)
    uruchomione = _strona_lokalna(monkeypatch)
    otwarte: list[str] = []

    def w_przegladarce(_u: ramka.UstawieniaOkna, adres: str, _wejscie: str, proces: ramka.Proces | None) -> int:
        if proces is not None:
            otwarte.append(adres)
        return 0

    monkeypatch.setattr(ramka, "_w_przegladarce", w_przegladarce)
    assert ramka.main(["--przegladarka", "--kopia", "--", "P", "--", "strona-lokalna", "--kopia"]) == 0
    assert otwarte == [ADRES_STRONY_LOKALNEJ]
    assert [u.kopia for u in uruchomione] == [True]


def test_serwer_bez_kopii_daje_adres_serwera_mimo_sekcji_kopia(
    monkeypatch: pytest.MonkeyPatch, dom: Path, tmp_path: Path
) -> None:
    # Sama sekcja [okno.kopia] w okno.toml nie przełącza ramki na stronę lokalną. Decyduje opcja z wyboru.
    plik = _okno_toml(dom, _OKNO_SERWER_Z_KOPIA)
    uruchomione = _strona_lokalna(monkeypatch)
    u, _pierwszy = ramka._czytaj_okno(plik, tmp_path, ("P",), ("strona-lokalna",), kopia=False)
    assert ramka._cel(u) == ("https://ksiegi.example", "/", None)
    assert uruchomione == []


def test_serwer_na_http_daje_zly_adres() -> None:
    with pytest.raises(ramka.Odmowa) as blad:
        ramka.sprawdz_adres("http://ksiegi.example")
    assert blad.value.kod == "okno.zly_adres"
    ramka.sprawdz_adres("https://ksiegi.example")


def test_zlecenie_z_odmowa_na_liscie_pokazuje_przyczyne(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    # Odpowiedź budowana przez prawdziwy serializer operacji: odmowa to lista obiektów.
    from eliczydlo.operacje.cli import _koperta, _odmowa

    odpowiedz = _koperta(
        stan="odmowa",
        id_polecenia=None,
        odmowa=(_odmowa("zlecenie.zle", "Zlecenia nie da się wykonać.", "Sprawdź plik zlecenia."),),
    )
    program = tmp_path / "program.py"
    program.write_text(f"import sys\nprint({odpowiedz!r})\nsys.exit(1)\n", encoding="utf-8")
    zlecenie = tmp_path / "zlecenie-ksiag.json"
    zlecenie.write_text("{}", encoding="utf-8")

    assert ramka.wykonaj_zlecenie((sys.executable, str(program)), zlecenie) == 1
    assert komunikaty == ["Zlecenia nie da się wykonać. Sprawdź plik zlecenia."]
    assert zlecenie.exists()


def _program_piszacy(tmp_path: Path, tresc: str, kod: int) -> Path:
    program = tmp_path / "program.py"
    program.write_text(f"import sys\nsys.stdout.write({tresc!r})\nsys.exit({kod})\n", encoding="utf-8")
    return program


def test_program_dostaje_wyjscie_utf8_niezaleznie_od_systemu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    # Na Windows potok ma kodowanie ANSI (cp1252), więc ramka każe programowi pisać UTF-8 przez zmienną środowiska.
    # Sprawdzamy tę zmienną, a wynik z polskimi znakami musi trafić do pliku jako UTF-8.
    wywolania: list[dict[str, str]] = []
    prawdziwe: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run

    def przechwyc(polecenie: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        wywolania.append(dict(kwargs["env"]))
        return prawdziwe(polecenie, **kwargs)

    monkeypatch.setattr(ramka.subprocess, "run", przechwyc)
    wynik = '{"napis": "ęćłśż"}'
    program = _program_piszacy(tmp_path, wynik, 0)
    zlecenie = tmp_path / "zlecenie-ksiag.json"
    zlecenie.write_text("{}", encoding="utf-8")

    assert ramka.wykonaj_zlecenie((sys.executable, str(program)), zlecenie) == 0
    assert wywolania[0]["PYTHONIOENCODING"] == "utf-8"
    assert (tmp_path / "wynik-ksiag.json").read_text(encoding="utf-8") == wynik
    assert not zlecenie.exists()
    assert komunikaty == []


def test_kod_0_bez_json_pokazuje_komunikat_i_zostawia_zlecenie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    # Wyjście, którego ramka nie umie odczytać, nie może zginąć po cichu: użytkownik dostaje znak.
    program = _program_piszacy(tmp_path, "to nie jest json", 0)
    zlecenie = tmp_path / "zlecenie-ksiag.json"
    zlecenie.write_text("{}", encoding="utf-8")

    assert ramka.wykonaj_zlecenie((sys.executable, str(program)), zlecenie) == 1
    assert komunikaty == ["Program nie zwrócił wyniku zlecenia. Szczegóły w okno.log."]
    assert zlecenie.exists()
    assert "nie jest JSON-em" in (tmp_path / "okno.log").read_text(encoding="utf-8")


def test_blad_programu_bez_odmowy_pokazuje_kod(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    program = _program_piszacy(tmp_path, "", 3)
    zlecenie = tmp_path / "zlecenie-ksiag.json"
    zlecenie.write_text("{}", encoding="utf-8")

    assert ramka.wykonaj_zlecenie((sys.executable, str(program)), zlecenie) == 3
    assert komunikaty == ["Zlecenia ksiąg nie udało się wykonać (kod 3)."]
    assert zlecenie.exists()


def test_tryb_pytania_bez_gi_zglasza_kod_na_stderr_i_w_logu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Katalog stanu zależy od systemu (XDG na Linuksie, LOCALAPPDATA na Windows), więc ustawiamy oba
    # i czytamy log z tej samej funkcji co program. Bez tego na Windows zapis trafia do prawdziwego LOCALAPPDATA.
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    # `None` w sys.modules sprawia, że `import gi` zgłasza ImportError, tak jak w środowisku bez PyGObject.
    monkeypatch.setitem(sys.modules, "gi", None)

    assert ramka.main(["--pytanie", "Kopia", "Otworzyć?"]) == ramka.KOD_BRAK_OKNA
    blad = capsys.readouterr().err
    assert "Otworzyć?" in blad
    assert f"(kod {ramka.KOD_BRAK_OKNA})" in blad
    assert "Traceback" not in blad
    assert f"(kod {ramka.KOD_BRAK_OKNA})" in (ramka._katalog_stanu() / "okno.log").read_text(encoding="utf-8")


def test_tryb_pytania_pisze_odpowiedz_na_stdout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(ramka, "_gtk_pytanie", lambda _tytul, _tresc: False)

    assert ramka.main(["--pytanie", "Kopia", "Otworzyć?"]) == 0
    assert capsys.readouterr().out == "nie\n"
