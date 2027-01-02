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

from eliczydlo.okno.wybor import NAZWA_ZLECENIA_KSIEG
from eliczydlo.operacje import cli
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.operacje.wykonanie import Zlecenie, wykonaj
from eliczydlo.przeniesienie import zlecenie
from eliczydlo.przeniesienie.operacje import WYKONAJ
from eliczydlo.przeniesienie.przelaczenie import PolecenieWykonaj
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.stan_firmy import StanFirmy, sciezka_starej, stan_firmy
from tests.przeniesienie.test_przelaczenie import (
    _argv_cofnij,
    _argv_wykonaj,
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
            czynnosc="przelacz_inaczej",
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


def _zlecenie_z_pliku(plik: Path) -> zlecenie.ZlecenieKsiag:
    # Zlecenie czyta się tak jak ramka: z pliku w katalogu stanu, bez wołania operacji
    return zlecenie.wczytaj(plik)


def test_odtworz_kopie_zapisuje_pole_kopia_i_wczytuje_je(tmp_path: Path) -> None:
    zlecenie.ZlecenieKsiag(
        czynnosc=zlecenie.CZYNNOSC_ODTWORZ_KOPIE,
        config=str(tmp_path / "config.toml"),
        skrot_raportu="",
        potwierdzam="x" * 16,
        id_polecenia=ID_WYKONANIA,
        kopia="eliczydlo.ksiegi-20270101T000000000000.sqlite",
    ).zapisz(tmp_path)

    plik = tmp_path / NAZWA_ZLECENIA_KSIEG
    dane = json.loads(plik.read_text(encoding="utf-8"))
    assert dane["czynnosc"] == "odtworz_kopie"
    assert dane["kopia"] == "eliczydlo.ksiegi-20270101T000000000000.sqlite"
    assert _zlecenie_z_pliku(plik).kopia == "eliczydlo.ksiegi-20270101T000000000000.sqlite"


def test_przelaczenie_i_cofniecie_nie_zapisuja_pola_kopia(tmp_path: Path) -> None:
    for czynnosc, skrot in ((zlecenie.CZYNNOSC_WYKONAJ, "raport"), (zlecenie.CZYNNOSC_COFNIJ, "")):
        zlecenie.ZlecenieKsiag(
            czynnosc=czynnosc,
            config=str(tmp_path / "config.toml"),
            skrot_raportu=skrot,
            potwierdzam="x" * 16,
            id_polecenia=ID_WYKONANIA,
        ).zapisz(tmp_path)
        dane = json.loads((tmp_path / NAZWA_ZLECENIA_KSIEG).read_text(encoding="utf-8"))
        assert "kopia" not in dane
        assert _zlecenie_z_pliku(tmp_path / NAZWA_ZLECENIA_KSIEG).kopia is None


def test_kopia_przy_przelaczeniu_i_cofnieciu_jest_polem_obcym(tmp_path: Path) -> None:
    for czynnosc, skrot in ((zlecenie.CZYNNOSC_WYKONAJ, "raport"), (zlecenie.CZYNNOSC_COFNIJ, "")):
        plik = tmp_path / NAZWA_ZLECENIA_KSIEG
        plik.write_text(
            json.dumps(
                {
                    "czynnosc": czynnosc,
                    "config": str(tmp_path / "config.toml"),
                    "skrot_raportu": skrot,
                    "potwierdzam": "x" * 16,
                    "id_polecenia": ID_WYKONANIA,
                    "kopia": "eliczydlo.ksiegi-1.sqlite",
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(Odmowa) as blad:
            zlecenie.wczytaj(plik)
        assert blad.value.kod == zlecenie.KOD_ZLE_ZLECENIE
        assert "kopia" in blad.value.komunikat


def test_odtworz_bez_pola_kopia_odmawia(tmp_path: Path) -> None:
    plik = tmp_path / NAZWA_ZLECENIA_KSIEG
    plik.write_text(
        json.dumps(
            {
                "czynnosc": "odtworz_kopie",
                "config": str(tmp_path / "config.toml"),
                "skrot_raportu": "",
                "potwierdzam": "x" * 16,
                "id_polecenia": ID_WYKONANIA,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(Odmowa) as blad:
        zlecenie.wczytaj(plik)
    assert blad.value.kod == zlecenie.KOD_ZLE_ZLECENIE
    assert "kopia" in blad.value.komunikat


def test_odtworz_z_pusta_kopia_odmawia(tmp_path: Path) -> None:
    zlecenie.ZlecenieKsiag(
        czynnosc=zlecenie.CZYNNOSC_ODTWORZ_KOPIE,
        config=str(tmp_path / "config.toml"),
        skrot_raportu="",
        potwierdzam="x" * 16,
        id_polecenia=ID_WYKONANIA,
        kopia="",
    ).zapisz(tmp_path)
    with pytest.raises(Odmowa) as blad:
        zlecenie.wczytaj(tmp_path / NAZWA_ZLECENIA_KSIEG)
    assert blad.value.kod == zlecenie.KOD_ZLE_ZLECENIE


def test_odtworz_przez_zlecenie_podaje_kopie_do_operacji(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Nieistniejąca kopia idzie do operacji `odtworz-kopie`, która sama odmawia przed zmianą plików
    kod, wynik = _uruchom(
        swiat,
        zlecenie.ZlecenieKsiag(
            czynnosc=zlecenie.CZYNNOSC_ODTWORZ_KOPIE,
            config=str(_config(swiat)),
            skrot_raportu="",
            potwierdzam="x" * 16,
            id_polecenia=ID_WYKONANIA,
            kopia="nieistniejaca.sqlite",
        ),
        capsys,
    )

    assert kod == cli.KOD_OK
    assert wynik["stan"] == "odmowa"
    assert _kody(wynik) == ["przeniesienie.kopia_nieznana"]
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

    po = zlecenie.stan_po_zleceniu(swiat)

    assert po.zlecenie_czeka
    assert po.wynik is None
    assert stan_firmy(_stara(swiat)) is StanFirmy.STARA

