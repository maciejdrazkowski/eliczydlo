"""Odmowa instalatora przy starym pliku (FG-18): `packaging/wspolne/sprawdz_firmy.py` i miejsca, które go wołają.

Kody 0, 3 i 4, config z `[zdalny]`, tryb cichy i czysty komputer sprawdzają się na katalogu tymczasowym.
Instalatora Windows i skryptów powłoki nie da się tu uruchomić, więc ich części sprawdza się tekstem.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
MODUL = REPO / "src" / "packaging" / "wspolne" / "sprawdz_firmy.py"
INSTALUJ_LINUX = REPO / "src" / "packaging" / "linux" / "instaluj.sh"
INSTALUJ_SERWER = REPO / "deploy" / "instaluj.sh"
ISS = REPO / "src" / "packaging" / "windows" / "instalator.iss"
WORKFLOW_WINDOWS = REPO / ".github" / "workflows" / "instalator-windows.yml"
CONFIG_CORE = REPO / "src" / "eliczydlo" / "core" / "config.py"

NIP_A = "1000000001"
NIP_B = "1000000002"
NIP_C = "1000000003"


def _wczytaj_modul() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sprawdz_firmy_z_testu", MODUL)
    assert spec is not None and spec.loader is not None
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


SF = _wczytaj_modul()


@pytest.fixture(autouse=True)
def _bez_zmiennej_configu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(SF.ZMIENNA_CONFIG, raising=False)


def _firma(katalog: Path, nazwa: str, nip: str, dopisz: str = "") -> Path:
    """Config fikcyjnej firmy; baza ze starego programu leży obok niego pod `eliczydlo.db`."""
    katalog.mkdir(parents=True, exist_ok=True)
    config = katalog / "config.toml"
    config.write_text(
        f'[firma]\nnip = "{nip}"\nnazwa = "{nazwa}"\n\n[sciezki]\nbaza_danych = "eliczydlo.db"\n{dopisz}',
        encoding="utf-8",
    )
    return config


def _rejestr(plik: Path, *wpisy: tuple[str, str, Path]) -> Path:
    tresc = "".join(
        f'\n[[podmiot]]\nentity_id = "{nip}"\nnazwa = "{nazwa}"\nconfig = "{config.as_posix()}"\n'
        for nip, nazwa, config in wpisy
    )
    plik.write_text(tresc, encoding="utf-8")
    return plik


def _stara_baza(config: Path) -> None:
    (config.parent / "eliczydlo.db").write_bytes(b"stara baza")


def _nowa_baza(config: Path) -> None:
    (config.parent / "eliczydlo.ksiegi.sqlite").write_bytes(b"nowa baza")


def _przelaczona(config: Path) -> None:
    """Firma po `wykonaj`: nowy plik i znacznik `przelaczono`, stary plik zostaje jako dowód."""
    _nowa_baza(config)
    (config.parent / "eliczydlo.ksiegi.znacznik.json").write_text(
        json.dumps({"stan": "przelaczono"}), encoding="utf-8"
    )


def _okno(plik: Path, tryb: str) -> Path:
    plik.write_text(f'[okno]\ntryb = "{tryb}"\n', encoding="utf-8")
    return plik


def _migawka(katalog: Path) -> dict[Path, bytes]:
    return {plik: plik.read_bytes() for plik in katalog.rglob("*") if plik.is_file()}


def _argumenty(rejestr: Path, okno: Path) -> list[str]:
    return ["--rejestr", str(rejestr), "--okno", str(okno)]


def test_kod_0_czysty_komputer_bez_rejestru_i_configu(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rejestr = tmp_path / "brak" / "podmioty.toml"
    okno = tmp_path / "brak" / "okno.toml"
    assert SF.sprawdz(rejestr, None, okno) == ()
    assert SF.main(_argumenty(rejestr, okno)) == SF.KOD_OK == 0
    assert capsys.readouterr().out == ""
    assert not (tmp_path / "brak").exists()


def test_kod_0_firmy_nowa_i_przelaczona_przechodza(tmp_path: Path) -> None:
    cfg_a = _firma(tmp_path / "A", "Firma Alfa", NIP_A)
    _stara_baza(cfg_a)
    _przelaczona(cfg_a)
    cfg_b = _firma(tmp_path / "B", "Firma Beta", NIP_B)
    _nowa_baza(cfg_b)
    cfg_c = _firma(tmp_path / "C", "Firma Gamma", NIP_C)
    rejestr = _rejestr(
        tmp_path / "podmioty.toml",
        (NIP_A, "Firma Alfa", cfg_a),
        (NIP_B, "Firma Beta", cfg_b),
        (NIP_C, "Firma Gamma", cfg_c),
    )
    assert SF.sprawdz(rejestr, None, tmp_path / "okno.toml") == ()


def test_kod_3_jedna_stara_firma_z_nazwa_i_numerem_wydania(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg_a = _firma(tmp_path / "A", "Firma Alfa", NIP_A)
    _stara_baza(cfg_a)
    cfg_b = _firma(tmp_path / "B", "Firma Beta", NIP_B)
    _nowa_baza(cfg_b)
    rejestr = _rejestr(
        tmp_path / "podmioty.toml",
        (NIP_A, "Firma Alfa", cfg_a),
        (NIP_B, "Firma Beta", cfg_b),
    )
    przed = _migawka(tmp_path)

    kod = SF.main(_argumenty(rejestr, tmp_path / "okno.toml"))
    tekst = capsys.readouterr().out

    assert kod == SF.KOD_STARA == 3
    assert "Firma Alfa" in tekst and NIP_A in tekst
    assert "Firma Beta" not in tekst
    assert SF.OSTATNIE_WYDANIE_PRZEJSCIOWE in tekst
    assert "Nic nie zostało zmienione." in tekst
    assert _migawka(tmp_path) == przed


def test_kod_3_aktualizacja_z_021_odmawia_przy_starym_pliku(tmp_path: Path) -> None:
    """Układ wydania 0.2.1: rejestr, config i stary plik bazy, bez nowych ksiąg i bez znacznika."""
    cfg = _firma(tmp_path / "firma", "Firma Alfa", NIP_A)
    _stara_baza(cfg)
    rejestr = _rejestr(tmp_path / "podmioty.toml", (NIP_A, "Firma Alfa", cfg))

    stare = SF.sprawdz(rejestr, None, tmp_path / "okno.toml")

    assert [firma.nazwa for firma in stare] == ["Firma Alfa"]
    assert stare[0].config == cfg


def test_kod_3_tryb_cichy_zapisuje_powod_do_raportu(tmp_path: Path) -> None:
    """Instalator Windows w trybie cichym czyta powód z raportu, bo nie ma okna. Raport jest w cp1250."""
    cfg = _firma(tmp_path / "A", "Firma Zażółć", NIP_A)
    _stara_baza(cfg)
    rejestr = _rejestr(tmp_path / "podmioty.toml", (NIP_A, "Firma Zażółć", cfg))
    raport = tmp_path / "sprawdz-firmy.txt"

    kod = SF.main([*_argumenty(rejestr, tmp_path / "okno.toml"), "--raport", str(raport)])

    assert kod == 3
    tekst = raport.read_bytes().decode("cp1250")
    assert "Firma Zażółć" in tekst
    assert "starym programie" in tekst
    assert "Nic nie zostało zmienione." in tekst


@pytest.mark.parametrize(
    "przypadek",
    ["rejestr_uszkodzony", "config_brak_pliku", "config_bez_sciezki", "zagubiona", "okno_zly_tryb"],
)
def test_kod_4_plik_nieczytelny_brakujacy_lub_zagubiona(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], przypadek: str
) -> None:
    cfg = _firma(tmp_path / "A", "Firma Alfa", NIP_A)
    rejestr = _rejestr(tmp_path / "podmioty.toml", (NIP_A, "Firma Alfa", cfg))
    okno = tmp_path / "okno.toml"
    wskazany: Path = cfg

    if przypadek == "rejestr_uszkodzony":
        rejestr.write_text("to nie jest [[toml\n", encoding="utf-8")
        wskazany = rejestr
    elif przypadek == "config_brak_pliku":
        cfg.unlink()
    elif przypadek == "config_bez_sciezki":
        cfg.write_text('[firma]\nnip = "1000000001"\nnazwa = "Firma Alfa"\n', encoding="utf-8")
    elif przypadek == "zagubiona":
        _przelaczona(cfg)
        (tmp_path / "A" / "eliczydlo.ksiegi.sqlite").unlink()
        wskazany = tmp_path / "A" / "eliczydlo.db"
    else:
        _okno(okno, "zdalny")
        wskazany = okno

    kod = SF.main(_argumenty(rejestr, okno))

    assert kod == SF.KOD_NIEODCZYTANE == 4
    assert str(wskazany) in capsys.readouterr().out


def test_kod_4_config_ze_zmiennej_bez_pliku(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rejestr = _rejestr(tmp_path / "podmioty.toml")
    brakujacy = tmp_path / "nie-ma" / "config.toml"
    monkeypatch.setenv(SF.ZMIENNA_CONFIG, str(brakujacy))

    assert SF.main(_argumenty(rejestr, tmp_path / "okno.toml")) == 4
    assert str(brakujacy) in capsys.readouterr().out


@pytest.mark.parametrize(
    ("tryb", "ma_stara_baze", "oczekiwana_liczba"),
    [("lokalny", False, 1), ("lokalny", True, 1), ("serwer", True, 0), ("serwer", False, 0)],
)
def test_config_zdalny_przechodzi_tylko_z_trybem_serwer(
    tmp_path: Path, tryb: str, ma_stara_baze: bool, oczekiwana_liczba: int
) -> None:
    cfg = _firma(
        tmp_path / "A",
        "Firma Alfa",
        NIP_A,
        dopisz='\n[zdalny]\nadres = "https://ksiegi.example"\n',
    )
    if ma_stara_baze:
        _stara_baza(cfg)
    rejestr = _rejestr(tmp_path / "podmioty.toml", (NIP_A, "Firma Alfa", cfg))
    okno = _okno(tmp_path / "okno.toml", tryb)

    assert len(SF.sprawdz(rejestr, None, okno)) == oczekiwana_liczba


def test_config_ze_zmiennej_spoza_rejestru_jest_sprawdzany(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _firma(tmp_path / "poza", "Firma Gamma", NIP_C)
    _stara_baza(cfg)
    rejestr = _rejestr(tmp_path / "podmioty.toml")
    monkeypatch.setenv(SF.ZMIENNA_CONFIG, str(cfg))

    assert SF.main(_argumenty(rejestr, tmp_path / "okno.toml")) == 3
    assert "Firma Gamma" in capsys.readouterr().out


def test_config_ze_zmiennej_bez_dublowania_wpisu_z_rejestru(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _firma(tmp_path / "A", "Firma Alfa", NIP_A)
    _stara_baza(cfg)
    rejestr = _rejestr(tmp_path / "podmioty.toml", (NIP_A, "Firma Alfa", cfg))
    monkeypatch.setenv(SF.ZMIENNA_CONFIG, str(cfg))

    assert SF.main(_argumenty(rejestr, tmp_path / "okno.toml")) == 3
    assert capsys.readouterr().out.count("Firma Alfa (NIP") == 1


def test_stala_nazwy_zmiennej_zgodna_z_core() -> None:
    assert f'ZMIENNA_SRODOWISKOWA_CONFIG = "{SF.ZMIENNA_CONFIG}"' in CONFIG_CORE.read_text(encoding="utf-8")


def _tresc_funkcji(tekst: str, naglowek: str, koniec: str = "\n}\n") -> str:
    """Treść funkcji od nagłówka do końca: `}` w pierwszej kolumnie w powłoce, `end;` w Pascalu Inno."""
    return tekst.split(naglowek, 1)[1].split(koniec, 1)[0]


def test_linux_kontrola_stoi_przed_budowa_i_przelaczeniem_biezace() -> None:
    tekst = INSTALUJ_LINUX.read_text(encoding="utf-8")
    main = tekst.split("\nmain() {", 1)[1]
    assert "systemctl" not in _tresc_funkcji(tekst, "kontroluj_stare_firmy() {")
    wywolanie = main.index("\n\tkontroluj_stare_firmy\n")
    assert wywolanie < main.index('zbuduj_venv "$PROGRAM/$nazwa" "$sha"')
    assert wywolanie < main.index('przelacz_biezace "$nazwa"')


def test_serwer_kontrola_stoi_przed_zatrzymaniem_uslug_i_zostawia_etapy() -> None:
    tekst = INSTALUJ_SERWER.read_text(encoding="utf-8")
    main = tekst.split("\nmain() {", 1)[1]
    assert "systemctl" not in _tresc_funkcji(tekst, "kontroluj_stare_firmy() {")
    assert main.index('\n\tkontroluj_stare_firmy "$repo"\n') < main.index('\n\tkod "$repo"\n')
    assert "zatrzymaj_aktywne" in _tresc_funkcji(tekst, "\nkod() {")
    # Etap podmiany jednostek i kontrola plików nowej strony zostają w skrypcie.
    assert "podmien-jednostki)" in main
    assert "koło bez plików nowej strony" in tekst


def test_windows_sprawdzenie_firm_przed_strona_i_zmianami() -> None:
    iss = ISS.read_text(encoding="utf-8-sig")
    assert 'Source: "{#KatalogSprawdz}\\sprawdz-firmy.exe"; DestDir: "{tmp}"; Flags: dontcopy' in iss
    assert "#ifndef KatalogSprawdz" in iss
    assert "ExtractTemporaryFile('sprawdz-firmy.exe')" in iss
    prepare = iss.split("function PrepareToInstall(", 1)[1]
    assert prepare.index("SprawdzFirmy()") < prepare.index("strona-lokalna")
    sprawdz = _tresc_funkcji(iss, "function SprawdzFirmy(): String;", "\nend;\n")
    assert "WizardSilent()" in sprawdz and "ExitProcess(Kod)" in sprawdz
    assert "Log('sprawdz-firmy" in sprawdz


def test_workflow_windows_buduje_i_przekazuje_sprawdz_firmy() -> None:
    tekst = WORKFLOW_WINDOWS.read_text(encoding="utf-8")
    assert "--name sprawdz-firmy" in tekst
    assert "packaging/wspolne/sprawdz_firmy.py" in tekst
    assert tekst.index("packaging/wspolne/sprawdz_firmy.py") < tekst.index("/DKatalogSprawdz=")
