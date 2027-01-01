"""Ramka okna: tryb przeglądarki i zlecenie ksiąg, potem pełne okno.

Strona jest atrapą: zwykły proces Pythona, który drukuje linię JSON. Okno pywebview
zastępuje atrapa modułu `webview`, więc testy nie potrzebują ekranu. Prawdziwe okno
i rejestr Windows nie są tu sprawdzane.
"""

from __future__ import annotations

import http.server
import inspect
import json
import stat
import subprocess
import sys
import threading
import tomllib
import types
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from eliczydlo.okno import ramka


@pytest.fixture
def stan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    katalog = tmp_path / "stan"
    katalog.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "dom"))
    (tmp_path / "dom").mkdir()
    return katalog


@pytest.fixture
def srodowisko(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Katalogi stanu i okno.toml w katalogu tymczasowym, na każdym systemie."""
    dom = tmp_path / "dom"
    dom.mkdir()
    monkeypatch.setenv("HOME", str(dom))
    monkeypatch.setenv("USERPROFILE", str(dom))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "stan"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lokalne"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    return ramka._katalog_stanu()


@pytest.fixture
def karty(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    """Adresy otwartych kart i treść biletów w chwili otwarcia (bilet potem znika)."""
    wynik: dict[str, list[str]] = {"adresy": [], "tresci": []}

    def otworz(adres: str) -> bool:
        wynik["adresy"].append(adres)
        if adres.startswith("file://"):
            sciezka = Path(urllib.request.url2pathname(urllib.parse.urlsplit(adres).path))
            wynik["tresci"].append(sciezka.read_text(encoding="utf-8"))
        return True

    monkeypatch.setattr(ramka.webbrowser, "open", otworz)
    return wynik


@pytest.fixture
def komunikaty(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    wynik: list[tuple[str, str]] = []
    monkeypatch.setattr(
        ramka, "komunikat_systemowy", lambda tytul, tresc: wynik.append((tytul, tresc))
    )
    return wynik


class _Zdarzenie:
    def __init__(self) -> None:
        self.uchwyty: list[Callable[[], None]] = []

    def __iadd__(self, uchwyt: Callable[[], None]) -> _Zdarzenie:
        self.uchwyty.append(uchwyt)
        return self

    def wywolaj(self) -> None:
        for uchwyt in self.uchwyty:
            uchwyt()


class _Okno:
    def __init__(self) -> None:
        self.events = SimpleNamespace(closed=_Zdarzenie(), shown=threading.Event())
        self.zamkniete = False

    def destroy(self) -> None:
        # Jak w pywebview: zamknięcie okna wywołuje zdarzenie `closed`, raz.
        if not self.zamkniete:
            self.zamkniete = True
            self.events.closed.wywolaj()


@pytest.fixture
def okno_atrapa(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Atrapa modułu webview. Po starcie pętli użytkownik zamyka okna."""
    zapis: dict[str, Any] = {"okna": [], "kwargs": {}, "start": {}}

    def create_window(tytul: str, url: str, **kwargs: Any) -> _Okno:
        okno = _Okno()
        zapis["okna"].append(okno)
        zapis["kwargs"] = kwargs
        return okno

    def start(
        func: Callable[..., None] | None = None,
        args: tuple[Any, ...] = (),
        gui: str | None = None,
        **kwargs: Any,
    ) -> None:
        zapis["start"] = kwargs
        if func is not None:
            func(*args)
        for okno in zapis["okna"]:
            okno.destroy()

    modul = types.ModuleType("webview")
    modul.__dict__.update({"settings": {}, "create_window": create_window, "start": start})
    monkeypatch.setitem(sys.modules, "webview", modul)
    return zapis


@pytest.fixture
def serwer_strony() -> Iterator[tuple[str, str]]:
    """Atrapa `POST /bilet`: przyjmuje tylko poprawny nagłówek X-Klucz-Okna."""
    klucz = "klucz-testowy"

    class Obsluga(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            if self.path != "/bilet" or self.headers.get("X-Klucz-Okna") != klucz:
                self.send_response(403)
                self.end_headers()
                return
            cialo = json.dumps({"wejscie": "/start?bilet=nowy"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(cialo)))
            self.end_headers()
            self.wfile.write(cialo)

        def log_message(self, format: str, *args: Any) -> None:
            return

    serwer = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Obsluga)
    watek = threading.Thread(target=serwer.serve_forever, daemon=True)
    watek.start()
    try:
        yield f"http://127.0.0.1:{serwer.server_address[1]}", klucz
    finally:
        serwer.shutdown()
        serwer.server_close()


def _atrapa_strony(tmp_path: Path, tryb: str) -> Path:
    skrypt = tmp_path / "strona_atrapa.py"
    skrypt.write_text(
        "import json, sys, time\n"
        "tryb = sys.argv[1]\n"
        "if tryb == 'milczy':\n"
        "    time.sleep(30)\n"
        "    sys.exit(0)\n"
        "if tryb == 'odmowa':\n"
        "    odmowa = {'kod': 'strona.nie_wstala', 'komunikat': 'Nie wstała.', 'co_dalej': 'Spróbuj ponownie.'}\n"
        "    print(json.dumps({'wersja': 1, 'odmowa': odmowa}), flush=True)\n"
        "    sys.stdin.read()\n"
        "    sys.exit(0)\n"
        "print(json.dumps({'wersja': 1, 'adres': 'http://127.0.0.1:43127', 'wejscie': '/start?bilet=abc'}), flush=True)\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    return skrypt


def _atrapa_z_stanem(tmp_path: Path, stan: Path, adres: str, klucz: str) -> Path:
    """Strona, która jak prawdziwa zapisuje strona.json, zanim poda adres."""
    skrypt = tmp_path / "strona_z_stanem.py"
    skrypt.write_text(
        "import json\n"
        "from pathlib import Path\n"
        f"Path({str(stan / 'strona.json')!r}).write_text(json.dumps("
        f"{{'pid': 1, 'adres': {adres!r}, 'klucz': {klucz!r}}}), encoding='utf-8')\n"
        f"print(json.dumps({{'wersja': 1, 'adres': {adres!r}, 'wejscie': '/start?bilet=abc'}}), flush=True)\n",
        encoding="utf-8",
    )
    return skrypt


def _ustawienia(stan: Path, skrypt: Path, tryb: str) -> ramka.UstawieniaOkna:
    return ramka.UstawieniaOkna(
        tryb="lokalny",
        adres="http://127.0.0.1:43127",
        widok="przegladarka",
        stan=stan,
        program=(sys.executable, str(skrypt)),
        argumenty=(tryb,),
    )


def _zapisz_strone(stan: Path, adres: str, klucz: str) -> None:
    (stan / "strona.json").write_text(
        json.dumps({"pid": 1, "adres": adres, "klucz": klucz}), encoding="utf-8"
    )


def _zapisz_okno_toml(tekst: str) -> None:
    plik = ramka._plik_okna()
    plik.parent.mkdir(parents=True, exist_ok=True)
    plik.write_text(tekst, encoding="utf-8")


def _sciezka_karty(adres: str) -> Path:
    return Path(urllib.request.url2pathname(urllib.parse.urlsplit(adres).path))


# Punkt 5a: `http://ksiegi.example` daje `okno.zly_adres`.
def test_adres_obcy_http_daje_zly_adres() -> None:
    with pytest.raises(ramka.Odmowa) as blad:
        ramka.sprawdz_adres("http://ksiegi.example")
    assert blad.value.kod == "okno.zly_adres"


def test_adres_https_i_petla_zwrotna_przechodza() -> None:
    ramka.sprawdz_adres("https://ksiegi.example")
    ramka.sprawdz_adres("http://127.0.0.1:43127")


def test_adres_http_bez_portu_na_petli_zwrotnej_daje_zly_adres() -> None:
    with pytest.raises(ramka.Odmowa) as blad:
        ramka.sprawdz_adres("http://127.0.0.1")
    assert blad.value.kod == "okno.zly_adres"


# Punkt 5a: strona, która milczy 90 s, daje `okno.strona_nie_odpowiada`. Wartość 90 z opisu kroku.
def test_limit_strony_wynosi_90_sekund() -> None:
    assert inspect.signature(ramka.uruchom_strone).parameters["limit_s"].default == 90


def test_strona_milczaca_daje_strona_nie_odpowiada(tmp_path: Path, stan: Path) -> None:
    skrypt = _atrapa_strony(tmp_path, "milczy")
    with pytest.raises(ramka.Odmowa) as blad:
        ramka.uruchom_strone(_ustawienia(stan, skrypt, "milczy"), limit_s=1)
    assert blad.value.kod == "okno.strona_nie_odpowiada"


def test_odmowa_strony_przechodzi_do_uzytkownika(tmp_path: Path, stan: Path) -> None:
    skrypt = _atrapa_strony(tmp_path, "odmowa")
    with pytest.raises(ramka.Odmowa) as blad:
        ramka.uruchom_strone(_ustawienia(stan, skrypt, "odmowa"), limit_s=10)
    assert blad.value.kod == "strona.nie_wstala"
    assert blad.value.co_dalej == "Spróbuj ponownie."


# Punkt 5a: po awarii stara strona.json nie blokuje startu. Połączenie z martwym portem daje None.
def test_stara_strona_json_nie_blokuje_startu(stan: Path) -> None:
    (stan / "strona.json").write_text(
        json.dumps({"pid": 999999, "adres": "http://127.0.0.1:1", "klucz": "stary"}),
        encoding="utf-8",
    )
    assert ramka.otworz_w_dzialajacej(stan) is None


def test_uszkodzona_strona_json_nie_blokuje_startu(stan: Path) -> None:
    (stan / "strona.json").write_text("{nie json", encoding="utf-8")
    assert ramka.otworz_w_dzialajacej(stan) is None


# Punkt 5a: drugie uruchomienie otwiera nową kartę, a proces strony jest nadal jeden.
def test_drugie_uruchomienie_bierze_bilet_od_dzialajacej_strony(
    stan: Path, serwer_strony: tuple[str, str]
) -> None:
    adres, klucz = serwer_strony
    _zapisz_strone(stan, adres, klucz)
    assert ramka.otworz_w_dzialajacej(stan) == "/start?bilet=nowy"


def test_zly_klucz_okna_nie_otwiera_karty(stan: Path, serwer_strony: tuple[str, str]) -> None:
    adres, _ = serwer_strony
    _zapisz_strone(stan, adres, "zly")
    assert ramka.otworz_w_dzialajacej(stan) is None


def test_drugie_uruchomienie_z_przegladarka_nie_startuje_drugiej_strony(
    srodowisko: Path,
    serwer_strony: tuple[str, str],
    karty: dict[str, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adres, klucz = serwer_strony
    _zapisz_strone(srodowisko, adres, klucz)

    def druga_strona(*args: Any, **kwargs: Any) -> ramka.Proces:
        raise AssertionError("drugie uruchomienie nie może startować strony")

    monkeypatch.setattr(ramka, "uruchom_strone", druga_strona)
    monkeypatch.setattr(ramka, "BILET_ZYCIE_S", 0.01)
    kod = ramka.main(["--przegladarka", "--", sys.executable, "--", "-c", "pass"])
    assert kod == 0
    assert len(karty["adresy"]) == 1
    assert f"{adres}/start?bilet=nowy" in karty["tresci"][0]


def test_drugie_zwykle_uruchomienie_przy_otwartym_oknie_daje_okno_juz_otwarte(
    srodowisko: Path,
    serwer_strony: tuple[str, str],
    karty: dict[str, list[str]],
    komunikaty: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adres, klucz = serwer_strony
    _zapisz_strone(srodowisko, adres, klucz)
    _zapisz_okno_toml('[okno]\ntryb = "lokalny"\nwidok = "okno"\n')

    def druga_strona(*args: Any, **kwargs: Any) -> ramka.Proces:
        raise AssertionError("drugie uruchomienie nie może startować strony")

    monkeypatch.setattr(ramka, "uruchom_strone", druga_strona)
    kod = ramka.main(["--", sys.executable, "--", "-c", "pass"])
    assert kod == 1
    assert karty["adresy"] == []
    assert len(komunikaty) == 1
    assert "--przegladarka" in komunikaty[0][1]


# Punkt 5a: bilet to plik HTML 0600 w nieukrytym katalogu, usuwany po 60 s.
def test_bilet_jest_plikiem_0600_w_nieukrytym_katalogu(stan: Path, karty: dict[str, list[str]]) -> None:
    sciezka = ramka.zapisz_bilet("http://127.0.0.1:43127", "/start?bilet=abc")
    assert sciezka.parent.name == "eLiczydło-wejscie"
    assert not sciezka.parent.name.startswith(".")
    assert stat.S_IMODE(sciezka.stat().st_mode) == 0o600
    tresc = sciezka.read_text(encoding="utf-8")
    assert "url=http://127.0.0.1:43127/start?bilet=abc" in tresc


def test_bilet_znika_po_limicie_czasu(stan: Path, karty: dict[str, list[str]]) -> None:
    assert ramka.BILET_ZYCIE_S == 60
    sciezka = ramka.zapisz_bilet("http://127.0.0.1:43127", "/start?bilet=abc")
    zegar = ramka.usun_bilet_po(sciezka, 0.01)
    zegar.join(timeout=5)
    assert not sciezka.exists()


def test_bilet_otwiera_plik_w_przegladarce(stan: Path, karty: dict[str, list[str]]) -> None:
    ramka.otworz_bilet("http://127.0.0.1:43127", "/start?bilet=abc")
    assert len(karty["adresy"]) == 1
    assert karty["adresy"][0].startswith("file://")


# Punkt 5a: Firefox ze snap wczytuje plik z biletem, a pliku potem nie ma. Tu sprawdzamy,
# że bilet znika, gdy strona kończy pracę. Wczytanie przez Firefoksa sprawdza człowiek.
def test_bilet_znika_gdy_strona_konczy_prace(
    tmp_path: Path, stan: Path, karty: dict[str, list[str]]
) -> None:
    skrypt = _atrapa_strony(tmp_path, "zwykla")
    kod = ramka.tryb_przegladarki(_ustawienia(stan, skrypt, "zwykla"))
    assert kod == 0
    assert len(karty["adresy"]) == 1
    assert not _sciezka_karty(karty["adresy"][0]).exists()


# Punkty 5a: `--przegladarka` działa bez pywebview; zamknięcie strony z kodem 0 kończy program.
def test_przegladarka_dziala_bez_pywebview(
    tmp_path: Path,
    stan: Path,
    karty: dict[str, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "webview", None)
    skrypt = _atrapa_strony(tmp_path, "zwykla")
    kod = ramka.tryb_przegladarki(_ustawienia(stan, skrypt, "zwykla"))
    assert kod == 0
    assert len(karty["adresy"]) == 1


def test_import_ramki_nie_ciagnie_pakietu_eliczydlo(tmp_path: Path) -> None:
    sciezka = Path(ramka.__file__)
    kod = (
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('ramka', r'{sciezka}')\n"
        "modul = importlib.util.module_from_spec(spec)\n"
        # Dataclass z `slots=True` szuka modułu klasy w `sys.modules`, więc moduł trzeba tam wpisać przed wykonaniem.
        "sys.modules['ramka'] = modul\n"
        "spec.loader.exec_module(modul)\n"
        "assert not any(n == 'eliczydlo' or n.startswith('eliczydlo.') for n in sys.modules)\n"
        "assert 'webview' not in sys.modules\n"
    )
    wynik = subprocess.run([sys.executable, "-c", kod], capture_output=True, text=True, check=False)
    assert wynik.returncode == 0, wynik.stderr


# Punkt 5a: zlecenie ksiąg. Sukces zapisuje wynik i usuwa zlecenie; awaria zostawia je na dysku.
def test_zlecenie_sukces_zapisuje_wynik_i_usuwa_zlecenie(tmp_path: Path, stan: Path) -> None:
    zlecenie = stan / "zlecenie-ksiag.json"
    zlecenie.write_text("{}", encoding="utf-8")
    skrypt = tmp_path / "cli.py"
    skrypt.write_text(
        "import sys\n"
        f"assert sys.argv[1:4] == ['zlecenie-ksiag', '--plik', {str(zlecenie)!r}]\n"
        "print('{\"ok\": true}')\n",
        encoding="utf-8",
    )
    kod = ramka.wykonaj_zlecenie((sys.executable, str(skrypt)), zlecenie)
    assert kod == 0
    assert not zlecenie.exists()
    assert json.loads((stan / "wynik-ksiag.json").read_text(encoding="utf-8")) == {"ok": True}


def test_zlecenie_po_awarii_zostaje_na_dysku(tmp_path: Path, stan: Path) -> None:
    zlecenie = stan / "zlecenie-ksiag.json"
    zlecenie.write_text("{}", encoding="utf-8")
    skrypt = tmp_path / "cli_blad.py"
    skrypt.write_text("import sys\nsys.exit(3)\n", encoding="utf-8")
    kod = ramka.wykonaj_zlecenie((sys.executable, str(skrypt)), zlecenie)
    assert kod == 3
    assert zlecenie.exists()
    assert not (stan / "wynik-ksiag.json").exists()


# Punkt 5a: zapis widoku zmienia tylko swoją linię. Komentarze i pozostałe sekcje zostają.
def test_zapisz_widok_zmienia_tylko_linie_widok(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text(
        '# Ustawienia okna na tym komputerze.\n[okno]\ntryb = "serwer"  # zdalnie\n'
        'adres = "https://ksiegi.example"\nwidok = "okno"\n\n[okno.kopia]\nssh = "/usr/bin/ssh"\n',
        encoding="utf-8",
    )
    ramka.zapisz_widok(plik, "przegladarka")
    tekst = plik.read_text(encoding="utf-8")
    dane = tomllib.loads(tekst)
    assert dane["okno"] == {
        "tryb": "serwer",
        "adres": "https://ksiegi.example",
        "widok": "przegladarka",
        "kopia": {"ssh": "/usr/bin/ssh"},
    }
    assert tekst.startswith("# Ustawienia okna na tym komputerze.\n")


def test_zapisz_widok_dopisuje_klucz_w_sekcji_okno(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('[okno]\ntryb = "lokalny"\n', encoding="utf-8")
    ramka.zapisz_widok(plik, "okno")
    assert tomllib.loads(plik.read_text(encoding="utf-8"))["okno"] == {
        "tryb": "lokalny",
        "widok": "okno",
    }


def test_zapisz_widok_tworzy_plik_gdy_go_nie_ma(tmp_path: Path) -> None:
    plik = tmp_path / "eliczydlo" / "okno.toml"
    ramka.zapisz_widok(plik, "przegladarka")
    assert tomllib.loads(plik.read_text(encoding="utf-8")) == {"okno": {"widok": "przegladarka"}}


# Punkty 5b: brak składników daje komunikat, co zainstalować, i otwiera przeglądarkę.
def test_brak_webkit_na_linuksie_nazywa_co_zainstalowac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ramka, "_webkit_jest", lambda: False)
    komunikat = ramka.brak_skladnikow("linux")
    assert komunikat is not None
    assert "WebKitGTK 4.1" in komunikat
    assert "gir1.2-webkit2-4.1" in komunikat


def test_komplet_skladnikow_linuksa_nie_daje_komunikatu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ramka, "_webkit_jest", lambda: True)
    assert ramka.brak_skladnikow("linux") is None


def test_brak_dotnet_i_webview2_na_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ramka, "_dotnet_jest", lambda: False)
    monkeypatch.setattr(ramka, "_webview2_jest", lambda: True)
    assert ".NET" in (ramka.brak_skladnikow("win32") or "")
    monkeypatch.setattr(ramka, "_dotnet_jest", lambda: True)
    monkeypatch.setattr(ramka, "_webview2_jest", lambda: False)
    assert "WebView2" in (ramka.brak_skladnikow("win32") or "")
    monkeypatch.setattr(ramka, "_webview2_jest", lambda: True)
    assert ramka.brak_skladnikow("win32") is None


def test_system_bez_obslugi_daje_blad_programu() -> None:
    with pytest.raises(ValueError):
        ramka.brak_skladnikow("darwin")


def test_brak_skladnika_daje_komunikat_i_otwiera_przegladarke(
    tmp_path: Path,
    srodowisko: Path,
    karty: dict[str, list[str]],
    komunikaty: list[tuple[str, str]],
    okno_atrapa: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ramka, "brak_skladnikow", lambda platforma: "Brak WebKitGTK 4.1.")
    skrypt = _atrapa_strony(tmp_path, "zwykla")
    kod = ramka.main(["--", sys.executable, str(skrypt), "--", "zwykla"])
    assert kod == 0
    assert okno_atrapa["okna"] == []
    assert len(karty["adresy"]) == 1
    assert komunikaty[0][1].startswith("Brak WebKitGTK 4.1.")
    assert "przeglądarce" in komunikaty[0][1]


# Punkty 5b: odpowiedź „Nie” na pytanie pierwszego startu zapisuje `widok = "przegladarka"`
# i od razu otwiera przeglądarkę. `webview.start` dostaje private_mode=True.
def test_pierwszy_start_nie_zapisuje_przegladarke_i_otwiera_karte(
    tmp_path: Path,
    srodowisko: Path,
    serwer_strony: tuple[str, str],
    karty: dict[str, list[str]],
    okno_atrapa: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adres, klucz = serwer_strony
    skrypt = _atrapa_z_stanem(tmp_path, srodowisko, adres, klucz)
    pytania: list[str] = []

    def nie(tytul: str, tresc: str) -> bool:
        pytania.append(tresc)
        return False

    monkeypatch.setattr(ramka, "zapytaj_systemowo", nie)
    monkeypatch.setattr(ramka, "_pytac_o_widok", lambda pierwszy: pierwszy)
    monkeypatch.setattr(ramka, "brak_skladnikow", lambda platforma: None)
    monkeypatch.setattr(ramka, "_pilnuj_strony", lambda *args: None)

    kod = ramka.main(["--", sys.executable, str(skrypt), "--"])
    assert kod == 0
    assert pytania == ["Czy widzisz stronę programu?"]
    assert tomllib.loads(ramka._plik_okna().read_text(encoding="utf-8"))["okno"]["widok"] == (
        "przegladarka"
    )
    assert len(okno_atrapa["okna"]) == 1
    assert okno_atrapa["start"]["private_mode"] is True
    assert len(karty["adresy"]) == 1
    # Bilet dla przeglądarki to nowy bilet strony, bo okno mogło już zużyć pierwszy.
    assert f"{adres}/start?bilet=nowy" in karty["tresci"][0]


# Punkt 5b: odpowiedź „Tak” zostawia okno, zapisuje widok okna i nie otwiera karty.
def test_pierwszy_start_tak_zapisuje_okno_i_nie_otwiera_karty(
    tmp_path: Path,
    srodowisko: Path,
    serwer_strony: tuple[str, str],
    karty: dict[str, list[str]],
    okno_atrapa: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adres, klucz = serwer_strony
    skrypt = _atrapa_z_stanem(tmp_path, srodowisko, adres, klucz)
    monkeypatch.setattr(ramka, "zapytaj_systemowo", lambda tytul, tresc: True)
    monkeypatch.setattr(ramka, "_pytac_o_widok", lambda pierwszy: pierwszy)
    monkeypatch.setattr(ramka, "brak_skladnikow", lambda platforma: None)
    monkeypatch.setattr(ramka, "_pilnuj_strony", lambda *args: None)

    kod = ramka.main(["--", sys.executable, str(skrypt), "--"])
    assert kod == 0
    assert tomllib.loads(ramka._plik_okna().read_text(encoding="utf-8"))["okno"]["widok"] == "okno"
    assert len(okno_atrapa["okna"]) == 1
    assert karty["adresy"] == []


# Punkt 5b: pytanie pierwszego startu zadajemy tylko przy pierwszym starcie. Znany widok
# otwiera okno bez pytania.
def test_znany_widok_okno_nie_pyta(
    tmp_path: Path,
    srodowisko: Path,
    serwer_strony: tuple[str, str],
    okno_atrapa: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adres, klucz = serwer_strony
    skrypt = _atrapa_z_stanem(tmp_path, srodowisko, adres, klucz)
    _zapisz_okno_toml('[okno]\ntryb = "lokalny"\nwidok = "okno"\n')

    def nie_pytaj(tytul: str, tresc: str) -> bool:
        raise AssertionError("znany widok nie pyta o nic")

    monkeypatch.setattr(ramka, "zapytaj_systemowo", nie_pytaj)
    monkeypatch.setattr(ramka, "brak_skladnikow", lambda platforma: None)
    monkeypatch.setattr(ramka, "_pilnuj_strony", lambda *args: None)
    assert ramka.main(["--", sys.executable, str(skrypt), "--"]) == 0
    assert len(okno_atrapa["okna"]) == 1
