"""Wiersz poleceń operacji: kody wyjścia, podgląd, odmowy i pola poufne.

Usługi (`przygotuj`, `wykonaj`) są atrapami, więc testy sprawdzają to, co robi CLI:
składnię, kody, wypisywanie i pytania. Reguły rachunku (suma kontrolna IBAN, zwolnienie z VAT)
sprawdzają testy modułów, a stan bazy i blokady sprawdza bieg całej grupy.
"""

from __future__ import annotations

import dataclasses
import io
import subprocess
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from eliczydlo.operacje import cli, zdalne
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    KrokPotwierdzenia,
    Operacja,
    PoleWejscia,
    Skutek,
    StanWykonania,
    WynikKarta,
    WieleDokumentow,
    WynikPlik,
)
from eliczydlo.operacje.rejestr import REJESTR, Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import Przygotowane, PrzygotowaneGrupy, Wykonanie, Zlecenie
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import Zegar

ID = "0123456789abcdef0123456789abcdef"
IBAN = "PL04000000000000000000000000"
IBAN_ZLY = "PL05000000000000000000000000"
SKROT = "a1b2c3d4e5f60718"
SKROT_STARY = "1111222233334444"
OPIS = "Dopisuje własny rachunek do kartoteki."
COFNIECIE = "Na liście rachunków możesz ustawić inny rachunek jako domyślny."


@dataclass(frozen=True, slots=True)
class DodajRachunek:
    nazwa: str
    iban: str
    bank: str | None
    waluta: str
    domyslny: bool


@dataclass(frozen=True, slots=True)
class PodgladRachunku:
    skutki: tuple[str, ...]
    iban: str
    waluta: str
    domyslny: bool


@dataclass(frozen=True, slots=True)
class WynikRachunku:
    iban: str


@dataclass(frozen=True, slots=True)
class RachunekPoufny:
    iban: str
    pin: str | None


@dataclass(frozen=True, slots=True)
class PodgladPoufny:
    skutki: tuple[str, ...]
    iban: str


@dataclass(frozen=True, slots=True)
class Wyciag:
    nazwa: str


RACHUNEK_DODAJ = Operacja(
    klucz="bank.rachunek_dodaj",
    nazwa="Dodaj rachunek",
    skutek=Skutek.ZAPIS,
    opis=OPIS,
    polecenie=DodajRachunek,
    wykonaj=lambda k, d: WynikRachunku(iban=d.iban),
    pola=(
        PoleWejscia("nazwa", "Nazwa właściciela"),
        PoleWejscia("iban", "IBAN", "Program sprawdza sumę kontrolną."),
        PoleWejscia("bank", "Nazwa banku"),
        PoleWejscia("waluta", "Waluta"),
        PoleWejscia("domyslny", "Drukować na fakturach jako domyślny?"),
    ),
    potwierdzenie=KrokPotwierdzenia(
        podglad=lambda k, d: PodgladRachunku(
            skutki=("Dopisanie rachunku do kartoteki",), iban=d.iban, waluta=d.waluta, domyslny=d.domyslny
        ),
        pytanie=lambda p: "Dodać ten rachunek?",
        dane=(KolumnaWyniku("iban", "IBAN"), KolumnaWyniku("waluta", "Waluta")),
        przycisk="Dodaj rachunek",
    ),
    wynik=WynikKarta(lambda w: f"Dodano rachunek {w.iban}."),
    cofniecie=COFNIECIE,
)

RACHUNEK_POUFNY = Operacja(
    klucz="bank.rachunek_poufny",
    nazwa="Dodaj rachunek z kodem",
    skutek=Skutek.ZAPIS,
    opis="Dopisuje rachunek, do którego potrzebny jest kod dostępu.",
    polecenie=RachunekPoufny,
    wykonaj=lambda k, d: WynikRachunku(iban=d.iban),
    pola=(PoleWejscia("iban", "IBAN"), PoleWejscia("pin", "Kod dostępu", poufne=True)),
    potwierdzenie=KrokPotwierdzenia(
        podglad=lambda k, d: PodgladPoufny(skutki=("Dopisanie rachunku",), iban=d.iban),
        pytanie=lambda p: "Dodać ten rachunek?",
        dane=(KolumnaWyniku("iban", "IBAN"),),
        przycisk="Dodaj rachunek",
    ),
    wynik=WynikKarta(lambda w: f"Dodano rachunek {w.iban}."),
    cofniecie="Rachunek usuniesz z kartoteki.",
)

WYCIAG = Operacja(
    klucz="bank.wyciag",
    nazwa="Pobierz wyciąg",
    skutek=Skutek.ODCZYT,
    opis="Oddaje wyciąg jako plik.",
    polecenie=Wyciag,
    wykonaj=lambda k, d: Plik(nazwa=f"{d.nazwa}.csv", typ_mime="text/csv", tresc=b"data;kwota\n"),
    pola=(PoleWejscia("nazwa", "Nazwa wyciągu"),),
    wynik=WynikPlik(limit_bajtow=1024),
)

OPIS_ODMOWY_IBAN = OpisOdmowy(
    kod="bank.iban_suma",
    komunikat="Suma kontrolna IBAN się nie zgadza.",
    co_dalej="Popraw numer rachunku.",
    pole="iban",
    przepisy=(),
)


def _modul() -> types.ModuleType:
    modul = types.ModuleType("bank_probny")
    modul.OPERACJE = (RACHUNEK_DODAJ, RACHUNEK_POUFNY, WYCIAG)
    return modul


def _sr(tmp_path: Path) -> Srodowisko:
    return Srodowisko(
        rejestr=Rejestr(moduly=(_modul(),)),
        zegar=Zegar(),
        porty=lambda config: Porty.zabronione(),
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )


def _argv(iban: str, *dodatkowe: str) -> list[str]:
    return [
        "bank",
        "rachunek-dodaj",
        "--config",
        "firma.toml",
        "--nazwa",
        "Firma Testowa",
        "--iban",
        iban,
        "--waluta",
        "PLN",
        "--domyslny",
        "tak",
        *dodatkowe,
    ]


def _wykonanie(
    stan: StanWykonania,
    *,
    wynik: object = None,
    odmowa: OpisOdmowy | None = None,
) -> Wykonanie[object]:
    return Wykonanie(
        id_polecenia=ID,
        operacja="bank.rachunek_dodaj",
        stan=stan,
        wynik=wynik,
        odmowa=odmowa,
        powtorka=False,
    )


def _podmien_wykonaj(
    monkeypatch: pytest.MonkeyPatch,
    odpowiedz: Callable[[Zlecenie[object, object, object, object]], Wykonanie[object]],
) -> list[Zlecenie[object, object, object, object]]:
    zlecenia: list[Zlecenie[object, object, object, object]] = []

    def wykonaj(sr: Srodowisko, z: Zlecenie[object, object, object, object]) -> Wykonanie[object]:
        zlecenia.append(z)
        return odpowiedz(z)

    monkeypatch.setattr(cli, "wykonaj", wykonaj)
    return zlecenia


@pytest.fixture(autouse=True)
def _bez_terminala(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_terminal", lambda: False)


@pytest.fixture(autouse=True)
def _firma_w_katalogu_testu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Argumenty podają `firma.toml` względem katalogu pracy. Program odmawia, gdy pliku nie ma, więc firma ma config
    # i migrowaną bazę. Odmowę przy braku pliku pilnuje osobny test.
    (tmp_path / "firma.toml").write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)


def test_bez_skrotu_podglad_daje_kod_1_i_nic_nie_zapisuje(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def przygotuj(sr: object, config: object, wykonawca: object, op: object, dane: object) -> Przygotowane[object]:
        return Przygotowane(
            podglad=PodgladRachunku(
                skutki=("Dopisanie rachunku do kartoteki",), iban=IBAN, waluta="PLN", domyslny=True
            ),
            skrot=SKROT,
            przepisz="",
        )

    monkeypatch.setattr(cli, "przygotuj", przygotuj)

    def zapis_zabroniony(z: Zlecenie[object, object, object, object]) -> Wykonanie[object]:
        raise AssertionError("bez skrótu nie wolno nic zapisać")

    _podmien_wykonaj(monkeypatch, zapis_zabroniony)

    kod = cli.main(_argv(IBAN), _sr(tmp_path))

    out = capsys.readouterr().out
    assert kod == 1
    assert "Aby wykonać, uruchom:" in out
    assert f"--potwierdzam {SKROT}" in out


def test_z_skrotem_zapisuje_i_wypisuje_zdanie(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    zlecenia = _podmien_wykonaj(
        monkeypatch, lambda z: _wykonanie(StanWykonania.WYKONANE, wynik=WynikRachunku(iban=IBAN))
    )

    kod = cli.main(_argv(IBAN, "--potwierdzam", SKROT), _sr(tmp_path))

    assert kod == 0
    assert capsys.readouterr().out.splitlines() == [f"Dodano rachunek {IBAN}."]
    assert zlecenia[0].skrot == SKROT


def test_zbierz_pola_niesie_teksty_jako_pary(tmp_path: Path) -> None:
    """Teksty z opcji trafiają do `_Podane` jako pary, a bez plików pliki są pustą krotką."""
    sr = _sr(tmp_path)
    ns = cli.zbuduj_parser(sr.rejestr).parse_args(_argv(IBAN))

    podane = cli._zbierz_pola(ns, cli._operacja(ns))

    assert ("iban", IBAN) in podane.teksty
    assert ("nazwa", "Firma Testowa") in podane.teksty
    assert podane.pliki == ()


def test_zla_suma_kontrolna_iban_daje_odmowe_przy_iban(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def przygotuj(sr: object, config: object, wykonawca: object, op: object, dane: object) -> Przygotowane[object]:
        raise Odmowa(
            kod=OPIS_ODMOWY_IBAN.kod,
            komunikat=OPIS_ODMOWY_IBAN.komunikat,
            co_dalej=OPIS_ODMOWY_IBAN.co_dalej,
            pole="iban",
        )

    monkeypatch.setattr(cli, "przygotuj", przygotuj)

    kod = cli.main(_argv(IBAN_ZLY), _sr(tmp_path))

    out = capsys.readouterr().out
    assert kod == 1
    assert "Pole: iban" in out
    assert "Kod: bank.iban_suma" in out


def test_zla_suma_kontrolna_ze_starym_skrotem_daje_kod_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    odmowa = OpisOdmowy(
        kod="potwierdzenie.nieaktualne",
        komunikat="Podgląd się zmienił.",
        co_dalej="Wykonaj polecenie od nowa.",
        pole=None,
        przepisy=(),
    )
    _podmien_wykonaj(monkeypatch, lambda z: _wykonanie(StanWykonania.ODMOWA, odmowa=odmowa))

    kod = cli.main(_argv(IBAN_ZLY, "--potwierdzam", SKROT_STARY), _sr(tmp_path))

    assert kod == 1
    assert "Kod: potwierdzenie.nieaktualne" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("stan", "kod"),
    [
        (StanWykonania.WYKONANE, 0),
        (StanWykonania.ODMOWA, 1),
        (StanWykonania.NIEPEWNE, 3),
        (StanWykonania.W_TOKU, 5),
        (StanWykonania.BLAD, 4),
    ],
)
def test_stan_wykonania_daje_kod_wyjscia(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    stan: StanWykonania,
    kod: int,
) -> None:
    odmowa = OpisOdmowy(
        kod="wysylka.odrzucona",
        komunikat="Urząd odrzucił wysyłkę.",
        co_dalej="Popraw dane i wyślij ponownie.",
        pole=None,
        przepisy=(),
    )

    def odpowiedz(z: Zlecenie[object, object, object, object]) -> Wykonanie[object]:
        if stan is StanWykonania.ODMOWA:
            return _wykonanie(stan, odmowa=odmowa)
        if stan is StanWykonania.WYKONANE:
            return _wykonanie(stan, wynik=WynikRachunku(iban=IBAN))
        return _wykonanie(stan)

    _podmien_wykonaj(monkeypatch, odpowiedz)

    wynik = cli.main(_argv(IBAN, "--potwierdzam", SKROT), _sr(tmp_path))

    assert wynik == kod
    capsys.readouterr()


def test_zajety_wpis_w_toku_daje_kod_5_i_napis_o_toku(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _podmien_wykonaj(monkeypatch, lambda z: _wykonanie(StanWykonania.W_TOKU))

    kod = cli.main(_argv(IBAN, "--potwierdzam", SKROT), _sr(tmp_path))

    assert kod == 5
    assert f"Operacja w toku, id polecenia: {ID}." in capsys.readouterr().out


def test_niepewne_pokazuje_sprawdzenie_po_niepewnym(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _podmien_wykonaj(monkeypatch, lambda z: _wykonanie(StanWykonania.NIEPEWNE))

    kod = cli.main(_argv(IBAN, "--potwierdzam", SKROT), _sr(tmp_path))

    assert kod == 3
    assert f"Wynik nieznany, id polecenia: {ID}." in capsys.readouterr().out


def test_odmowa_pola_nie_dotyczy_daje_kod_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Reguła zwolnienia z VAT należy do modułu faktur, tu sprawdzany jest tylko kod wyjścia
    odmowa = OpisOdmowy(
        kod="operacje.pole_nie_dotyczy",
        komunikat="Odliczenie nie dotyczy firmy zwolnionej z VAT.",
        co_dalej="Usuń pole odliczenia.",
        pole="odliczenie",
        przepisy=(),
    )
    _podmien_wykonaj(monkeypatch, lambda z: _wykonanie(StanWykonania.ODMOWA, odmowa=odmowa))

    kod = cli.main(_argv(IBAN, "--potwierdzam", SKROT), _sr(tmp_path))

    assert kod == 1
    assert "Pole: odliczenie" in capsys.readouterr().out


def test_pole_poufne_w_argumencie_to_odmowa_i_nie_pokazuje_wartosci(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def zapis_zabroniony(z: Zlecenie[object, object, object, object]) -> Wykonanie[object]:
        raise AssertionError("pole poufne w argumencie nie może dojść do wykonania")

    _podmien_wykonaj(monkeypatch, zapis_zabroniony)

    kod = cli.main(
        ["bank", "rachunek-poufny", "--config", "firma.toml", "--iban", IBAN, "--pin", "9876"],
        _sr(tmp_path),
    )

    out = capsys.readouterr().out
    assert kod == 1
    assert "Kod: operacje.pole_poufne_w_argumencie" in out
    assert "9876" not in out


def test_poufne_pytanie_pada_po_zgodzie_przy_wykonaniu(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    kolejnosc: list[str] = []
    podglad_dostal: list[object] = []

    def przygotuj(sr: object, config: object, wykonawca: object, op: object, dane: RachunekPoufny) -> Przygotowane[object]:
        podglad_dostal.append(dane.pin)
        return Przygotowane(podglad=PodgladPoufny(skutki=("Dopisanie rachunku",), iban=dane.iban), skrot=SKROT, przepisz="")

    def pytaj(pytanie: str) -> str:
        kolejnosc.append("zgoda")
        return "TAK"

    def sekret(etykieta: str) -> str:
        kolejnosc.append("kod")
        return "4321"

    monkeypatch.setattr(cli, "przygotuj", przygotuj)
    monkeypatch.setattr(cli, "_terminal", lambda: True)
    monkeypatch.setattr(cli, "_pytaj", pytaj)
    monkeypatch.setattr(cli, "_sekret", sekret)
    zlecenia = _podmien_wykonaj(
        monkeypatch, lambda z: _wykonanie(StanWykonania.WYKONANE, wynik=WynikRachunku(iban=IBAN))
    )

    kod = cli.main(["bank", "rachunek-poufny", "--config", "firma.toml", "--iban", IBAN], _sr(tmp_path))

    assert kod == 0
    assert podglad_dostal == [None]
    assert kolejnosc == ["zgoda", "kod"]
    assert zlecenia[0].dane.pin == "4321"
    capsys.readouterr()


def test_wynik_plik_bez_zapisz_do_to_odmowa(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _podmien_wykonaj(monkeypatch, lambda z: pytest.fail("bez --zapisz-do nie wolno wykonać"))

    kod = cli.main(["bank", "wyciag", "--config", "firma.toml", "--nazwa", "maj"], _sr(tmp_path))

    assert kod == 1
    assert "Kod: operacje.brak_zapisz_do" in capsys.readouterr().out


def test_wynik_plik_zapisuje_bajty_do_wskazanego_pliku(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cel = tmp_path / "wyciag.csv"
    plik = Plik(nazwa="maj.csv", typ_mime="text/csv", tresc=b"data;kwota\n")
    # Odczyt idzie przez `odczytaj`, a nie przez `wykonaj`
    monkeypatch.setattr(cli, "odczytaj", lambda sr, config, wykonawca, op, dane: plik)

    kod = cli.main(
        ["bank", "wyciag", "--config", "firma.toml", "--nazwa", "maj", "--zapisz-do", str(cel)], _sr(tmp_path)
    )

    assert kod == 0
    assert cel.read_bytes() == b"data;kwota\n"
    capsys.readouterr()


def test_help_pokazuje_opis_etykiety_i_cofniecie(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    kod = cli.main(["bank", "rachunek-dodaj", "--help"], _sr(tmp_path))

    out = capsys.readouterr().out
    assert kod == 0
    assert OPIS in out
    assert "Nazwa właściciela" in out
    assert "Nazwa banku" in out
    assert f"Cofnięcie: {COFNIECIE}" in out


def test_config_przed_nazwa_operacji_to_czytelny_blad_kod_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    kod = cli.main(["--config", "firma/config.toml", "bank", "rachunek-dodaj"], _sr(tmp_path))

    err = capsys.readouterr().err
    assert kod == 2
    assert "po nazwie operacji" in err
    assert "invalid choice" not in err


def test_pomoc_wyboru_pisze_nazwy_czlonkow_jak_przyjmuje_program(capsys: pytest.CaptureFixture[str]) -> None:
    # Program przyjmuje nazwę członka Enum (JDG), więc pomoc nie może podawać zapisu z małymi literami.
    parser = cli.zbuduj_parser(REJESTR)
    with pytest.raises(SystemExit):
        parser.parse_args(["rdzen", "firma-zaloz", "--help"])

    out = " ".join(capsys.readouterr().out.split())
    assert "Forma: JDG, SPOLKA_CYWILNA, SPOLKA_ZOO" in out
    assert "jdg" not in out


def test_pomoc_pola_osoby_z_art_4a_wymienia_wyjatki_i_warunek_obywatelstwa(capsys: pytest.CaptureFixture[str]) -> None:
    # Pomoc konsoli pokazuje podpowiedź pola, w której stoją teściowie, zięć i synowa jako „nie” oraz warunek obywatelstwa
    parser = cli.zbuduj_parser(REJESTR)
    with pytest.raises(SystemExit):
        parser.parse_args(["pcc", "czynnosc-zapisz", "--help"])

    out = " ".join(capsys.readouterr().out.split())
    assert "Zięć, synowa i teściowie to „nie”." in out
    assert "obywatelstwo polskie albo państwa UE lub EFTA" in out
    assert "miejsce zamieszkania w Polsce lub w takim państwie" in out


def test_brak_config_to_kod_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    kod = cli.main(["bank", "rachunek-dodaj", "--iban", IBAN], _sr(tmp_path))

    assert kod == 2
    capsys.readouterr()


def test_wartosc_str_o_trzech_wierszach_drukuje_sie_w_trzech_wierszach(
    capsys: pytest.CaptureFixture[str],
) -> None:
    operacja = dataclasses.replace(
        RACHUNEK_DODAJ,
        wynik=WynikKarta(lambda w: "Gotowe", (KolumnaWyniku("iban", "IBAN"),)),
    )

    cli.wypisz(operacja, _wykonanie(StanWykonania.WYKONANE, wynik=WynikRachunku(iban="a\nb\nc")), json=False)

    assert capsys.readouterr().out.splitlines() == ["Gotowe", "IBAN: a", "b", "c"]


def test_zadania_biora_kilka_configow_i_wymagaja_jednego(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    wywolania: list[tuple[Path, ...]] = []

    def uruchom(configi: tuple[Path, ...], sr: object) -> int:
        wywolania.append(configi)
        return 0

    monkeypatch.setattr(cli.zadania, "uruchom", uruchom)

    assert cli.main(["zadania"], _sr(tmp_path)) == 2
    assert cli.main(["zadania", "--config", "a/config.toml", "--config", "b/config.toml"], _sr(tmp_path)) == 0
    assert wywolania == [(Path("a/config.toml"), Path("b/config.toml"))]
    capsys.readouterr()


@pytest.mark.parametrize(
    "argv",
    [
        ["zdalnie", "--config", "c.toml", "--zakres", "zly", "--osoba", "Jan"],
        ["zdalnie", "--config", "c.toml", "--zakres", "odczyt"],
    ],
)
def test_zdalnie_zla_skladnia_daje_kod_2(argv: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(argv, _sr(tmp_path)) == 2
    capsys.readouterr()


@pytest.mark.parametrize(("zakres_tekst", "oczekiwany"), [("odczyt", "ODCZYT"), ("pelny", "PELNY")])
def test_zdalnie_przekazuje_zakres_i_osobe_do_obslugi(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, zakres_tekst: str, oczekiwany: str, capsys: pytest.CaptureFixture[str]
) -> None:
    wywolania: list[tuple[str, str, Path]] = []

    def obsluz(
        wejscie: object, wyjscie: object, *, config: Path, zakres: zdalne.ZakresZdalny, osoba: str, sr: object
    ) -> int:
        wywolania.append((zakres.name, osoba, config))
        return 0

    monkeypatch.setattr(zdalne, "obsluz", obsluz)
    monkeypatch.setattr(cli.sys, "stdin", io.TextIOWrapper(io.BytesIO(b"")))
    config = tmp_path / "config.toml"

    kod = cli.main(["zdalnie", "--config", str(config), "--zakres", zakres_tekst, "--osoba", "Jan"], _sr(tmp_path))

    assert kod == 0
    assert wywolania == [(oczekiwany, "Jan", config)]
    capsys.readouterr()


@dataclass(frozen=True, slots=True)
class FakturaCli:
    numer: int


@dataclass(frozen=True, slots=True)
class PodgladFaktury:
    skutki: tuple[str, ...]
    numer: int


FAKTURY_GRUPA = Operacja(
    klucz="faktury.grupa_wyslij",
    nazwa="Wyślij faktury",
    skutek=Skutek.SIEC,
    opis="Wysyła faktury jedna po drugiej.",
    polecenie=FakturaCli,
    wykonaj=lambda k, d: WynikRachunku(iban=str(d.numer)),
    pola=(PoleWejscia("numer", "Numer faktury"),),
    wynik=WynikKarta(lambda w: f"Wysłano {w.iban}."),
    potwierdzenie=KrokPotwierdzenia(
        podglad=lambda k, d: PodgladFaktury(skutki=(), numer=d.numer),
        pytanie=lambda p: "Wysłać?",
        dane=(),
        przycisk="Wyślij",
        wiele=WieleDokumentow(
            pytanie=lambda n: f"Wysłać {n} faktury?",
            przycisk=lambda n: "Wyślij wszystkie",
            wiersz=lambda p: ("Faktura", str(p.numer)),
        ),
    ),
    stan_wyniku=lambda w: StanWykonania.WYKONANE,
    odczytaj_wynik=lambda k, id_polecenia: None,
)

ARGV_GRUPY = ["faktury", "grupa-wyslij", "--config", "firma.toml", "--numer", "1", "--numer", "2", "--numer", "3"]


def _sr_grupy(tmp_path: Path) -> Srodowisko:
    modul = types.ModuleType("faktury_probny")
    modul.OPERACJE = (FAKTURY_GRUPA,)
    return Srodowisko(
        rejestr=Rejestr(moduly=(modul,)),
        zegar=Zegar(),
        porty=lambda config: Porty.zabronione(),
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )


def _przygotuj_grupe(
    sr: object, config: object, wykonawca: object, op: object, dane: tuple[FakturaCli, ...]
) -> PrzygotowaneGrupy[PodgladFaktury]:
    return PrzygotowaneGrupy(
        dokumenty=tuple(
            Przygotowane(podglad=PodgladFaktury(skutki=(), numer=d.numer), skrot=f"skrot-{d.numer}", przepisz="")
            for d in dane
        ),
        zdania=("Zdanie o trzech fakturach.",),
        skrot=SKROT,
        przepisz="",
    )


def test_grupa_podglad_wypisuje_zdania_nad_lista_dokumentow(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "przygotuj_wiele", _przygotuj_grupe)
    wykonane: list[object] = []
    monkeypatch.setattr(cli, "wykonaj_wiele", lambda sr, z: wykonane.append(z) or ())

    kod = cli.main(ARGV_GRUPY, _sr_grupy(tmp_path))

    wiersze = capsys.readouterr().out.splitlines()
    assert kod == 1
    assert wykonane == []
    assert wiersze[0] == "Zdanie o trzech fakturach."
    assert wiersze.index("Faktura: 1") > 0
    assert [w for w in wiersze if w.startswith("Faktura: ")] == ["Faktura: 1", "Faktura: 2", "Faktura: 3"]
    assert "Wysłać 3 faktury?" in wiersze
    assert f"Skrót podglądu grupy: {SKROT}" in wiersze


def test_grupa_z_skrotem_wykonuje_dokumenty_po_kolei_i_wypisuje_wyniki(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "przygotuj_wiele", _przygotuj_grupe)
    zlecenia: list[object] = []

    def wykonaj_wiele(sr: object, z: object) -> tuple[Wykonanie[WynikRachunku], ...]:
        zlecenia.append(z)
        dane: tuple[FakturaCli, ...] = getattr(z, "dane")
        return tuple(
            Wykonanie(
                id_polecenia=ID,
                operacja="faktury.grupa_wyslij",
                stan=StanWykonania.WYKONANE,
                wynik=WynikRachunku(iban=str(d.numer)),
                odmowa=None,
                powtorka=False,
            )
            for d in dane
        )

    monkeypatch.setattr(cli, "wykonaj_wiele", wykonaj_wiele)

    kod = cli.main([*ARGV_GRUPY, "--potwierdzam", SKROT], _sr_grupy(tmp_path))

    assert kod == 0
    zlecenie = zlecenia[0]
    assert getattr(zlecenie, "dane") == (FakturaCli(numer=1), FakturaCli(numer=2), FakturaCli(numer=3))
    assert getattr(zlecenie, "skrot") == SKROT
    assert capsys.readouterr().out.splitlines() == ["Wysłano 1.", "Wysłano 2.", "Wysłano 3."]


def test_grupa_z_niepewnym_dokumentem_daje_kod_3(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "przygotuj_wiele", _przygotuj_grupe)

    def wykonaj_wiele(sr: object, z: object) -> tuple[Wykonanie[WynikRachunku], ...]:
        return (
            Wykonanie(
                id_polecenia=ID,
                operacja="faktury.grupa_wyslij",
                stan=StanWykonania.WYKONANE,
                wynik=WynikRachunku(iban="1"),
                odmowa=None,
                powtorka=False,
            ),
            Wykonanie(
                id_polecenia=ID,
                operacja="faktury.grupa_wyslij",
                stan=StanWykonania.NIEPEWNE,
                wynik=None,
                odmowa=None,
                powtorka=False,
            ),
        )

    monkeypatch.setattr(cli, "wykonaj_wiele", wykonaj_wiele)

    kod = cli.main([*ARGV_GRUPY, "--potwierdzam", SKROT], _sr_grupy(tmp_path))

    assert kod == 3
    assert "Wynik nieznany" in capsys.readouterr().out


def test_zapisz_do_nie_psuje_poprzedniej_kopii_gdy_zapis_sie_nie_uda(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cel = tmp_path / "kopia.csv"
    cel.write_bytes(b"stara kopia")
    plik = Plik(nazwa="maj.csv", typ_mime="text/csv", tresc=b"nowa kopia")
    monkeypatch.setattr(cli, "odczytaj", lambda sr, config, wykonawca, op, dane: plik)

    def zamiana_przerwana(zrodlo: object, cel_: object) -> None:
        raise OSError("przerwano przed podmianą")

    monkeypatch.setattr(cli.os, "replace", zamiana_przerwana)

    kod = cli.main(
        ["bank", "wyciag", "--config", "firma.toml", "--nazwa", "maj", "--zapisz-do", str(cel)], _sr(tmp_path)
    )

    assert kod == 4
    assert cel.read_bytes() == b"stara kopia"
    assert not (tmp_path / "kopia.csv.tmp").exists()
    capsys.readouterr()


def test_modul_uruchamiany_z_wiersza_polecen_pokazuje_pomoc() -> None:
    # Program uruchamia się tu przez `python -m eliczydlo.operacje.cli`; pomoc nie otwiera żadnej bazy
    wynik = subprocess.run(
        [sys.executable, "-m", "eliczydlo.operacje.cli", "--help"], capture_output=True, text=True, check=False
    )
    assert wynik.returncode == 0
    assert "usage: eliczydlo" in wynik.stdout


def test_brak_pliku_configu_daje_odmowe_z_krokiem_i_nie_tworzy_katalogu(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "brak" / "config.toml"

    kod = cli.main(["bank", "rachunek-dodaj", "--config", str(config), "--iban", IBAN], _sr(tmp_path))

    out = capsys.readouterr().out
    assert kod == 1
    assert "Kod: operacje.brak_configu" in out
    assert "Wskaż istniejący config.toml" in out
    assert not config.parent.exists()
