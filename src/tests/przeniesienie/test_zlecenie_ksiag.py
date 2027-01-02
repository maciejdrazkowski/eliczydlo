"""Zlecenie ksiąg przeciwko prawdziwym operacjom przeniesienia, na bazach w katalogu tymczasowym.

Świat firmy (stara baza, atrapa ładowania nowych ksiąg) jest ten sam co w test_przelaczenie. Tu sprawdzamy to,
co dokłada zlecenie: odmowę bez dotykania firmy, wynik zapisany także przy odmowie i kody operacji dla punktów
Przyjęcia kroku 10b. Dane są fikcyjne.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import cast

import pytest

from eliczydlo.okno.wybor import NAZWA_WYNIKU_KSIEG, NAZWA_ZLECENIA_KSIEG
from eliczydlo.operacje import cli
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.operacje.wykonanie import Zlecenie, wykonaj
from eliczydlo.przeniesienie import przelaczenie, zlecenie
from eliczydlo.przeniesienie.cel import WyborSprawy
from eliczydlo.przeniesienie.operacje import WYKONAJ
from eliczydlo.przeniesienie.przelaczenie import PolecenieWykonaj
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.stan_firmy import StanFirmy, sciezka_starej, stan_firmy
from tests.przeniesienie.test_przelaczenie import (
    USTAWIENIA,
    _argv_cofnij,
    _argv_wykonaj,
    _kontekst,
    _sprawdz_i_zatwierdz,
    _srodowisko_operacji,
    swiat,
)

ID_WYKONANIA = "b" * 32
ID_PONOWNY = "c" * 32
ID_COFNIECIA = "d" * 32
ID_ZABICIA = "e" * 32


def _config(katalog: Path) -> Path:
    return katalog / "config.toml"


def _stara(katalog: Path) -> Path:
    return sciezka_starej(_config(katalog))


def _podglad(argv: list[str], sr: Srodowisko, capsys: pytest.CaptureFixture[str]) -> str:
    # Podgląd bez zgody w terminalu kończy się odmową, ale niesie skrót do potwierdzenia
    capsys.readouterr()
    cli.main([*argv, "--json"], sr)
    skrot = json.loads(capsys.readouterr().out)["skrot"]
    assert isinstance(skrot, str)
    return skrot


def _kody(wynik: dict[str, object]) -> list[str]:
    odmowy = cast("list[dict[str, str]]", wynik["odmowa"])
    return [odmowa["kod"] for odmowa in odmowy]


def _uruchom(
    katalog: Path, z: zlecenie.ZlecenieKsiag, capsys: pytest.CaptureFixture[str]
) -> tuple[int, dict[str, object]]:
    # Ramka okna zapisuje zlecenie w katalogu stanu, a potem uruchamia `zlecenie-ksiag --plik`
    z.zapisz(katalog)
    sr = _srodowisko_operacji(katalog)
    capsys.readouterr()
    kod = zlecenie.main(["--plik", str(katalog / NAZWA_ZLECENIA_KSIEG)], sr)
    wynik: dict[str, object] = json.loads(capsys.readouterr().out)
    return kod, wynik


def _przelacz(katalog: Path, capsys: pytest.CaptureFixture[str]) -> str:
    skrot = _sprawdz_i_zatwierdz(katalog)
    sr = _srodowisko_operacji(katalog)
    podglad = _podglad(_argv_wykonaj(katalog, skrot)[:-2] + ["--id-polecenia", ID_WYKONANIA], sr, capsys)
    kod, wynik = _uruchom(
        katalog,
        zlecenie.ZlecenieKsiag(
            czynnosc="wykonaj",
            config=str(_config(katalog)),
            skrot_raportu=skrot,
            potwierdzam=podglad,
            id_polecenia=ID_WYKONANIA,
        ),
        capsys,
    )
    assert kod == cli.KOD_OK
    assert wynik["stan"] == "wykonane"
    return skrot


def test_zlecenie_bez_pola_odmawia_i_nie_rusza_firmy(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plik = swiat / NAZWA_ZLECENIA_KSIEG
    plik.write_text(
        json.dumps({"czynnosc": "wykonaj", "config": str(_config(swiat)), "skrot_raportu": "r", "potwierdzam": "x"}),
        encoding="utf-8",
    )
    capsys.readouterr()
    kod = zlecenie.main(["--plik", str(plik)], _srodowisko_operacji(swiat))
    wynik = json.loads(capsys.readouterr().out)

    assert kod == cli.KOD_ODMOWA
    assert wynik["stan"] == "odmowa"
    assert wynik["odmowa"][0]["kod"] == zlecenie.KOD_ZLE_ZLECENIE
    assert "id_polecenia" in wynik["odmowa"][0]["komunikat"]
    assert plik.exists()
    assert stan_firmy(_stara(swiat)) is StanFirmy.STARA


def test_nieznana_czynnosc_odmawia_bez_zapisu(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    kod, wynik = _uruchom(
        swiat,
        zlecenie.ZlecenieKsiag(
            czynnosc="odtworz_kopie",
            config=str(_config(swiat)),
            skrot_raportu="",
            potwierdzam="x" * 16,
            id_polecenia=ID_WYKONANIA,
        ),
        capsys,
    )

    assert kod == cli.KOD_ODMOWA
    assert wynik["stan"] == "odmowa"
    assert "Nieznana czynność" in str(cast("list[dict[str, str]]", wynik["odmowa"])[0]["komunikat"])
    assert stan_firmy(_stara(swiat)) is StanFirmy.STARA


def test_przelaczenie_przez_zlecenie_zapisuje_wynik_i_przenosi_firme(
    swiat: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _przelacz(swiat, capsys)

    assert stan_firmy(_stara(swiat)) is StanFirmy.NOWA


def test_wynik_zlecenia_niesie_czynnosc_i_stan_firmy(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    sr = _srodowisko_operacji(swiat)
    podglad = _podglad(_argv_wykonaj(swiat, skrot)[:-2] + ["--id-polecenia", ID_WYKONANIA], sr, capsys)
    _, wynik = _uruchom(
        swiat,
        zlecenie.ZlecenieKsiag(
            czynnosc="wykonaj",
            config=str(_config(swiat)),
            skrot_raportu=skrot,
            potwierdzam=podglad,
            id_polecenia=ID_WYKONANIA,
        ),
        capsys,
    )

    assert wynik["czynnosc"] == "wykonaj"
    assert wynik["id_polecenia"] == ID_WYKONANIA
    assert wynik["wynik"] == {"stan_firmy": "NOWA", "powtorzone": False, "ostrzezenia": []}


def test_drugie_wykonaj_z_innym_id_daje_juz_przelaczona(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    skrot = _przelacz(swiat, capsys)

    kod, wynik = _uruchom(
        swiat,
        zlecenie.ZlecenieKsiag(
            czynnosc="wykonaj",
            config=str(_config(swiat)),
            skrot_raportu=skrot,
            potwierdzam="z" * 16,
            id_polecenia=ID_PONOWNY,
        ),
        capsys,
    )

    # Odmowa operacji to wynik dla użytkownika, więc zlecenie kończy się kodem 0 z odmową w kopercie
    assert kod == cli.KOD_OK
    assert wynik["stan"] == "odmowa"
    assert _kody(wynik) == ["przeniesienie.juz_przelaczona"]
    assert stan_firmy(_stara(swiat)) is StanFirmy.NOWA


def test_cofnij_przez_zlecenie_wraca_do_starego_programu(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _przelacz(swiat, capsys)
    sr = _srodowisko_operacji(swiat)
    podglad = _podglad(_argv_cofnij(swiat, ID_COFNIECIA), sr, capsys)

    kod, wynik = _uruchom(
        swiat,
        zlecenie.ZlecenieKsiag(
            czynnosc="cofnij",
            config=str(_config(swiat)),
            skrot_raportu="",
            potwierdzam=podglad,
            id_polecenia=ID_COFNIECIA,
        ),
        capsys,
    )

    assert kod == cli.KOD_OK
    assert wynik["stan"] == "wykonane"
    assert wynik["czynnosc"] == "cofnij"
    assert "odsunieta" in cast("dict[str, object]", wynik["wynik"])
    assert stan_firmy(_stara(swiat)) is StanFirmy.STARA


def test_otwarta_stara_baza_daje_baza_w_uzyciu(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Program otwarty na tej firmie trzyma bazę. Podgląd i zlecenie idą przed blokadą, jak u użytkownika.
    skrot = _sprawdz_i_zatwierdz(swiat)
    sr = _srodowisko_operacji(swiat)
    podglad = _podglad(_argv_wykonaj(swiat, skrot)[:-2] + ["--id-polecenia", ID_WYKONANIA], sr, capsys)
    blokada = sqlite3.connect(_stara(swiat), isolation_level=None)
    try:
        blokada.execute("BEGIN EXCLUSIVE")
        kod, wynik = _uruchom(
            swiat,
            zlecenie.ZlecenieKsiag(
                czynnosc="wykonaj",
                config=str(_config(swiat)),
                skrot_raportu=skrot,
                potwierdzam=podglad,
                id_polecenia=ID_WYKONANIA,
            ),
            capsys,
        )
    finally:
        blokada.rollback()
        blokada.close()

    assert kod == cli.KOD_OK
    odmowa = cast("list[dict[str, str]]", wynik["odmowa"])[0]
    assert odmowa["kod"] == "przeniesienie.baza_w_uzyciu"
    assert "Zamknij" in odmowa["co_dalej"]
    assert stan_firmy(_stara(swiat)) is StanFirmy.STARA


def test_wpis_w_starej_po_raporcie_daje_raport_nieaktualny(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    sr = _srodowisko_operacji(swiat)
    # Podgląd z zatwierdzonym raportem jest sprzed wpisu, bo tak widzi go użytkownik
    podglad = _podglad(_argv_wykonaj(swiat, skrot)[:-2] + ["--id-polecenia", ID_WYKONANIA], sr, capsys)
    polaczenie = sqlite3.connect(_stara(swiat), isolation_level=None)
    try:
        polaczenie.execute("INSERT INTO kontrahent (id, nazwa, dekret_id) VALUES (99, 'Po raporcie', NULL)")
    finally:
        polaczenie.close()

    kod, wynik = _uruchom(
        swiat,
        zlecenie.ZlecenieKsiag(
            czynnosc="wykonaj",
            config=str(_config(swiat)),
            skrot_raportu=skrot,
            potwierdzam=podglad,
            id_polecenia=ID_WYKONANIA,
        ),
        capsys,
    )

    assert kod == cli.KOD_OK
    assert _kody(wynik) == ["przeniesienie.raport_nieaktualny"]
    assert stan_firmy(_stara(swiat)) is StanFirmy.STARA


def test_wykonanie_przez_strone_daje_osobny_proces(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)

    wynik = wykonaj(
        _srodowisko_operacji(swiat),
        Zlecenie(
            config=_config(swiat),
            wykonawca=Wykonawca(osoba="Osoba Próbna", wejscie=Wejscie.STRONA),
            op=WYKONAJ,
            dane=PolecenieWykonaj(skrot_raportu=skrot),
            id_polecenia=ID_WYKONANIA,
        ),
    )

    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "operacje.osobny_proces"
    assert stan_firmy(_stara(swiat)) is StanFirmy.STARA


def test_zabicie_ramki_po_zapisie_zlecenia_nie_przelacza(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Strona zapisała zlecenie i wyszła kodem 20, a ramka zginęła przed uruchomieniem `zlecenie-ksiag`.
    # Nic nie uruchamia zlecenia ponownie, więc firma zostaje w starym programie, a zlecenie czeka na zgodę.
    skrot = _sprawdz_i_zatwierdz(swiat)
    sr = _srodowisko_operacji(swiat)
    podglad = _podglad(_argv_wykonaj(swiat, skrot)[:-2] + ["--id-polecenia", ID_ZABICIA], sr, capsys)
    zlecenie.ZlecenieKsiag(
        czynnosc="wykonaj",
        config=str(_config(swiat)),
        skrot_raportu=skrot,
        potwierdzam=podglad,
        id_polecenia=ID_ZABICIA,
    ).zapisz(swiat)

    po = zlecenie.stan_po_zleceniu(swiat, _config(swiat))

    assert po.zlecenie_czeka
    assert po.wynik is None
    assert stan_firmy(_stara(swiat)) is StanFirmy.STARA
    # Zlecenie czeka tylko firmie z tym configiem, a inna firma nie widzi cudzego przerwania
    assert not zlecenie.stan_po_zleceniu(swiat, swiat / "inna" / "config.toml").zlecenie_czeka


def test_dwie_rundy_sprawy_i_zgoda_daja_wynik_z_configiem_firmy(
    swiat: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Firma ma dwie sprawy: pierwsza idzie w pierwszej rundzie, druga w drugiej, a zgoda nie niesie odpowiedzi.
    # Wynik ma config firmy, bo stan okna jest wspólny i ekran ma pokazać wynik tylko tej firmie.
    monkeypatch.setitem(USTAWIENIA, "sprawa", True)
    monkeypatch.setitem(USTAWIENIA, "druga_sprawa", True)
    przelaczenie.sprawdz(
        _kontekst(swiat), (WyborSprawy(sprawa="kontrahent:1", wybor="nowa", powod="Nazwa z nowego programu."),)
    )
    runda = przelaczenie.sprawdz(
        _kontekst(swiat), (WyborSprawy(sprawa="kontrahent:2", wybor="stara", powod="Nazwa ze starego programu."),)
    )
    assert runda.sprawy == ()
    przelaczenie.zatwierdz(_kontekst(swiat), runda.skrot, ())
    sr = _srodowisko_operacji(swiat)
    podglad = _podglad(_argv_wykonaj(swiat, runda.skrot)[:-2] + ["--id-polecenia", ID_WYKONANIA], sr, capsys)
    kod, wynik = _uruchom(
        swiat,
        zlecenie.ZlecenieKsiag(
            czynnosc="wykonaj",
            config=str(_config(swiat)),
            skrot_raportu=runda.skrot,
            potwierdzam=podglad,
            id_polecenia=ID_WYKONANIA,
        ),
        capsys,
    )

    assert kod == cli.KOD_OK
    assert wynik["config"] == str(_config(swiat))
    assert cast("dict[str, object]", wynik["wynik"])["stan_firmy"] == "NOWA"
    # Ramka zapisuje tę samą kopertę, a strona czyta ją jako wynik tej firmy
    (swiat / NAZWA_WYNIKU_KSIEG).write_text(json.dumps(wynik), encoding="utf-8")
    assert zlecenie.stan_po_zleceniu(swiat, _config(swiat)).wynik == wynik
    assert zlecenie.stan_po_zleceniu(swiat, swiat / "inna" / "config.toml").wynik is None

