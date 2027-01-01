"""Odmowy pierwszego uruchomienia i ustawień okna: odmowa nic nie zapisuje i nie rusza pól drugiej drogi.

Dane są fikcyjne. Pliki leżą w katalogu tymczasowym, a zmiany sprawdza się sumą SHA-256 i wartościami pól w HTML.
"""

from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.datastructures import FormData

from eliczydlo.moduly.rdzen.dane import ZalozFirme
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import odmowy, start
from eliczydlo.strona.start import OknoPliku, podlacz_start, wczytaj_okno, zapisz_okno
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama

NIP = "1234563218"
KATALOG_KOPII = "/home/jan/kopie-serwera"
CONFIG_Z_ZDALNYM = """\
[firma]
nazwa = "Firma Przykładowa"
nip = "1234563218"

[zdalny]
ssh = "/usr/bin/ssh"
host = "eliczydlo-okno"
polecenie = "eliczydlo zdalnie"
katalog_kopii = "kopie"
"""
OKNO_LOKALNE = '[okno]\ntryb = "lokalny"\nwidok = "okno"\nskroty = false\n'
FORMULARZ_SERWER = {
    "droga": "serwer",
    "adres": "https://ksiegi.example",
    "ssh": "/usr/bin/ssh",
    "host": "eliczydlo-okno",
    "polecenie": "eliczydlo zdalnie",
    "katalog_kopii": KATALOG_KOPII,
}
USTAWIENIA_SERWER = {
    "tryb": "serwer",
    "widok": "okno",
    **{klucz: wartosc for klucz, wartosc in FORMULARZ_SERWER.items() if klucz != "droga"},
}


def _sha(plik: Path) -> str:
    return hashlib.sha256(plik.read_bytes()).hexdigest()


def _config(tmp_path: Path) -> Path:
    config = tmp_path / "firma" / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(CONFIG_Z_ZDALNYM, encoding="utf-8")
    return config


def _nowa(katalog: Path, **zmiany: str) -> dict[str, str]:
    dane = {
        "droga": "nowa",
        "nip": NIP,
        "nazwa": "Firma przykładowa",
        "forma": "JDG",
        "opodatkowanie": "SKALA",
        "vat": "ZWOLNIONY",
        "data_rozpoczecia": "2027-01-01",
        "katalog": str(katalog),
    }
    return {**dane, **zmiany}


def _polecenie(katalog: Path, **zmiany: str) -> ZalozFirme:
    return start._polecenie_nowej(FormData(list(_nowa(katalog, **zmiany).items())))


def _znacznik(html: str, nazwa: str) -> str:
    # Nazwa pola kończy się cudzysłowem, więc `katalog` nie łapie `katalog_kopii`
    znaczniki = re.findall(rf'<(?:input|select|textarea)[^<>]*\sname="{nazwa}"[^<>]*>', html)
    assert len(znaczniki) == 1, f"pole {nazwa} wystąpiło {len(znaczniki)} razy"
    return znaczniki[0]


def _wartosc(html: str, nazwa: str) -> str:
    dopasowanie = re.search(r'value="([^"]*)"', _znacznik(html, nazwa))
    assert dopasowanie is not None, f"pole {nazwa} nie ma wartości"
    return dopasowanie.group(1)


def _ustawienia(tmp_path: Path, tryb: Tryb) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=tryb,
        rejestr=tmp_path / "podmioty.toml",
        config=None,
        origin="http://127.0.0.1:43127",
        stan=tmp_path / "stan",
        zegar=Zegar(staly=datetime(2027, 1, 1, 12, 0, tzinfo=WARSZAWA)),
    )


@pytest.fixture
def ust(tmp_path: Path) -> UstawieniaStrony:
    return _ustawienia(tmp_path, Tryb.LOKALNY)


@pytest.fixture
def zakonczenia(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    # Sesja i rama należą do innych kroków, tu sprawdza się tylko zapis, odmowy i wyjście strony
    for modul in (start, odmowy):
        monkeypatch.setattr(modul, "csrf_tokenu", lambda _request: "token-testowy")
    monkeypatch.setattr(start, "zbuduj_rame", lambda _request, _ust, _k: Rama())
    monkeypatch.setattr(odmowy, "zbuduj_rame", lambda _request, _ust, _k: Rama())
    return []


@pytest.fixture
def klient(ust: UstawieniaStrony, zakonczenia: list[int]) -> TestClient:
    aplikacja = FastAPI()
    # Odmowa całej strony czyta ustawienia z aplikacji, a trasy z `podlacz_start` z argumentu
    aplikacja.state.ustawienia = ust
    podlacz_start(aplikacja, ust, zakonczenia.append)
    return TestClient(aplikacja)


# Księgi z formularza: to, co dopuszcza `DOPUSZCZALNE`, a pole pokazuje się tylko przy więcej niż jednej


@pytest.mark.parametrize(
    ("forma", "opodatkowanie", "ksiegi"),
    [
        ("JDG", "SKALA", ["KPIR", "KSIEGI_RACHUNKOWE"]),
        ("JDG", "LINIOWY", ["KPIR", "KSIEGI_RACHUNKOWE"]),
        ("JDG", "RYCZALT", []),
        ("SPOLKA_CYWILNA", "U_WSPOLNIKOW", ["KPIR", "EWIDENCJA_RYCZALTU", "KSIEGI_RACHUNKOWE"]),
        ("SPOLKA_ZOO", "CIT", []),
        ("SPOLKA_ZOO", "CIT_ESTONSKI", []),
    ],
)
def test_ksiegi_do_wyboru_to_dopuszczalne_ksiegi(forma: str, opodatkowanie: str, ksiegi: list[str]) -> None:
    assert [nazwa for nazwa, _ in start._ksiegi_do_wyboru(forma, opodatkowanie)] == ksiegi


def test_nowy_uklad_z_dopuszczalne_pojawia_sie_w_formularzu(monkeypatch: pytest.MonkeyPatch) -> None:
    # Lista pochodzi z silnika, więc nowa księga w `DOPUSZCZALNE` trafia do formularza bez zmiany strony
    nowy = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.SKALA, StatusVat.CZYNNY)
    monkeypatch.setattr(start, "DOPUSZCZALNE", (*DOPUSZCZALNE, nowy))
    nazwy = [nazwa for nazwa, _ in start._ksiegi_do_wyboru("JDG", "SKALA")]
    assert nazwy == ["KPIR", "EWIDENCJA_RYCZALTU", "KSIEGI_RACHUNKOWE"]


@pytest.mark.parametrize(
    ("forma", "opodatkowanie", "ksiegi"),
    [
        ("JDG", "SKALA", ["KPIR", "KSIEGI_RACHUNKOWE"]),
        ("JDG", "LINIOWY", ["KPIR", "KSIEGI_RACHUNKOWE"]),
        ("SPOLKA_CYWILNA", "U_WSPOLNIKOW", ["KPIR", "EWIDENCJA_RYCZALTU", "KSIEGI_RACHUNKOWE"]),
        ("JDG", "RYCZALT", []),
        ("SPOLKA_ZOO", "CIT", []),
    ],
)
def test_przelicz_pokazuje_ksiegi_dla_formy(
    klient: TestClient, forma: str, opodatkowanie: str, ksiegi: list[str]
) -> None:
    odpowiedz = klient.post(start.PRZELICZ_NOWEJ, data={"forma": forma, "opodatkowanie": opodatkowanie})
    assert odpowiedz.status_code == 200
    if not ksiegi:
        assert 'name="ksiega"' not in odpowiedz.text
        return
    assert 'name="ksiega"' in odpowiedz.text
    for nazwa in ksiegi:
        assert f'value="{nazwa}"' in odpowiedz.text
    for nazwa in Ksiega:
        if nazwa.name not in ksiegi:
            assert f'value="{nazwa.name}"' not in odpowiedz.text


@pytest.mark.parametrize(
    ("forma", "opodatkowanie"),
    [("JDG", "SKALA"), ("JDG", "LINIOWY"), ("SPOLKA_CYWILNA", "U_WSPOLNIKOW")],
)
def test_brak_wyboru_ksiegi_odmawia_przy_polu(
    tmp_path: Path, klient: TestClient, zakonczenia: list[int], forma: str, opodatkowanie: str
) -> None:
    # Gdy formularz pokazuje kilka ksiąg, program nie wybiera za użytkownika.
    # Brak wyboru to odmowa, a nic nie powstaje.
    katalog = tmp_path / "firma"
    odpowiedz = klient.post(
        "/pierwsze-uruchomienie", data=_nowa(katalog, forma=forma, opodatkowanie=opodatkowanie, vat="CZYNNY")
    )
    assert odpowiedz.status_code == 422
    assert "Wybierz księgę." in odpowiedz.text
    assert not katalog.exists()
    assert not (tmp_path / "podmioty.toml").exists()
    assert zakonczenia == []


@pytest.mark.parametrize(
    ("forma", "opodatkowanie", "dopuszczalne"),
    [
        ("JDG", "CIT", "Skala podatkowa, Podatek liniowy, Ryczałt"),
        ("JDG", "CIT_ESTONSKI", "Skala podatkowa, Podatek liniowy, Ryczałt"),
        ("JDG", "U_WSPOLNIKOW", "Skala podatkowa, Podatek liniowy, Ryczałt"),
        ("SPOLKA_CYWILNA", "SKALA", "U wspólników"),
        ("SPOLKA_CYWILNA", "LINIOWY", "U wspólników"),
        ("SPOLKA_CYWILNA", "RYCZALT", "U wspólników"),
        ("SPOLKA_CYWILNA", "CIT", "U wspólników"),
        ("SPOLKA_CYWILNA", "CIT_ESTONSKI", "U wspólników"),
        ("SPOLKA_ZOO", "SKALA", "CIT, CIT estoński"),
        ("SPOLKA_ZOO", "LINIOWY", "CIT, CIT estoński"),
        ("SPOLKA_ZOO", "RYCZALT", "CIT, CIT estoński"),
        ("SPOLKA_ZOO", "U_WSPOLNIKOW", "CIT, CIT estoński"),
    ],
)
def test_opodatkowanie_bez_ukladu_formy_odmawia_na_polu_opodatkowania(
    tmp_path: Path, klient: TestClient, zakonczenia: list[int], forma: str, opodatkowanie: str, dopuszczalne: str
) -> None:
    # Spółka cywilna na skali nie ma pola Księga, więc odmowa musi wskazać Opodatkowanie, a nie księgę.
    katalog = tmp_path / "firma"
    odpowiedz = klient.post(
        "/pierwsze-uruchomienie", data=_nowa(katalog, forma=forma, opodatkowanie=opodatkowanie, vat="CZYNNY")
    )
    assert odpowiedz.status_code == 422
    assert f"Dopuszczalne opodatkowania tej formy: {dopuszczalne}." in odpowiedz.text
    assert "Wybierz księgę." not in odpowiedz.text
    assert not katalog.exists()
    assert not (tmp_path / "podmioty.toml").exists()
    assert zakonczenia == []


@pytest.mark.parametrize("wybor", ["EWIDENCJA_RYCZALTU", "NIEZNANA"])
def test_ksiega_spoza_dopuszczalnych_odmawia_przy_polu(tmp_path: Path, klient: TestClient, wybor: str) -> None:
    # JDG na skali nie dopuszcza ewidencji ryczałtu, a nieznana nazwa to brak wyboru
    katalog = tmp_path / "firma"
    odpowiedz = klient.post("/pierwsze-uruchomienie", data=_nowa(katalog, ksiega=wybor))
    assert odpowiedz.status_code == 422
    assert "Wybierz księgę." in odpowiedz.text
    assert not katalog.exists()


@pytest.mark.parametrize(
    ("forma", "opodatkowanie", "ksiega", "oczekiwana"),
    [
        ("JDG", "SKALA", "KPIR", Ksiega.KPIR),
        ("JDG", "LINIOWY", "KSIEGI_RACHUNKOWE", Ksiega.KSIEGI_RACHUNKOWE),
        ("SPOLKA_CYWILNA", "U_WSPOLNIKOW", "EWIDENCJA_RYCZALTU", Ksiega.EWIDENCJA_RYCZALTU),
        # Przy jednej dopuszczalnej księdze pole się nie pokazuje, więc usługa dostaje brak wyboru
        ("JDG", "RYCZALT", "", None),
        ("SPOLKA_ZOO", "CIT", "", None),
    ],
)
def test_polecenie_przekazuje_wybrana_ksiege(
    tmp_path: Path, forma: str, opodatkowanie: str, ksiega: str, oczekiwana: Ksiega | None
) -> None:
    polecenie = _polecenie(tmp_path / "firma", forma=forma, opodatkowanie=opodatkowanie, vat="CZYNNY", ksiega=ksiega)
    assert polecenie.ksiega is oczekiwana


def test_odmowa_nowej_firmy_nie_rusza_katalogu_kopii(
    tmp_path: Path, klient: TestClient, zakonczenia: list[int]
) -> None:
    # Formularz nowej firmy ma pole „katalog”, a kopia ma własne, więc odmowa firmy zostawia wpisany katalog kopii
    katalog = tmp_path / "firma"
    odpowiedz = klient.post(
        "/pierwsze-uruchomienie",
        data=_nowa(katalog, forma="JDG", opodatkowanie="SKALA", katalog_kopii=KATALOG_KOPII),
    )
    assert odpowiedz.status_code == 422
    assert _wartosc(odpowiedz.text, "katalog_kopii") == KATALOG_KOPII
    assert _wartosc(odpowiedz.text, "katalog") == str(katalog)
    assert zakonczenia == []


def test_odmowa_kopii_nie_rusza_katalogu_firmy(tmp_path: Path, klient: TestClient, zakonczenia: list[int]) -> None:
    katalog = str(tmp_path / "firma")
    odpowiedz = klient.post("/pierwsze-uruchomienie", data={**FORMULARZ_SERWER, "host": "", "katalog": katalog})
    assert odpowiedz.status_code == 422
    assert "Kopia wymaga wszystkich czterech pól" in odpowiedz.text
    assert _wartosc(odpowiedz.text, "katalog") == katalog
    assert _wartosc(odpowiedz.text, "katalog_kopii") == KATALOG_KOPII
    assert zakonczenia == []


def test_serwer_z_samym_adresem_nie_bierze_katalogu_firmy(
    tmp_path: Path, klient: TestClient, zakonczenia: list[int]
) -> None:
    # Katalog firmy z formularza nowej firmy nie jest katalogiem kopii, więc bez pól kopii nic nie jest kopiowane
    dane = {"droga": "serwer", "adres": "https://ksiegi.example", "katalog": str(tmp_path / "firma")}
    odpowiedz = klient.post("/pierwsze-uruchomienie", data=dane)
    assert odpowiedz.status_code == 200
    assert wczytaj_okno(tmp_path / "okno.toml").kopia is None
    assert zakonczenia == [21]


def test_config_z_zdalnym_wypelnia_pola_kopii(tmp_path: Path, klient: TestClient) -> None:
    config = _config(tmp_path)
    odpowiedz = klient.get("/pierwsze-uruchomienie", params={"droga": "serwer", "config": str(config)})
    assert odpowiedz.status_code == 200
    assert _wartosc(odpowiedz.text, "host") == "eliczydlo-okno"
    assert _wartosc(odpowiedz.text, "katalog_kopii") == os.path.normpath(config.resolve().parent / "kopie")


def test_zapis_okna_z_zlym_skroty_odmawia_i_nie_rusza_pliku(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('[okno]\ntryb = "lokalny"\nwidok = "okno"\nskroty = "tak"\n', encoding="utf-8")
    przed = _sha(plik)
    okno = OknoPliku(tryb="lokalny", widok="przegladarka", adres="", ostatnia="", kopia=None)
    with pytest.raises(Odmowa) as blad:
        zapisz_okno(plik, okno)
    assert blad.value.opis().kod == "okno.nieczytelny"
    assert str(plik) in blad.value.opis().komunikat
    assert _sha(plik) == przed
    assert not plik.with_name("okno.toml.tmp").exists()


@pytest.mark.parametrize("skroty", ["true", "false"])
def test_zapis_ustawien_zostawia_skroty(
    tmp_path: Path, klient: TestClient, zakonczenia: list[int], skroty: str
) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text(f'[okno]\ntryb = "lokalny"\nwidok = "okno"\nskroty = {skroty}\n', encoding="utf-8")
    odpowiedz = klient.post("/ustawienia-okna", data={"tryb": "lokalny", "widok": "przegladarka"})
    assert odpowiedz.status_code == 200
    assert f"skroty = {skroty}" in plik.read_text(encoding="utf-8")
    assert wczytaj_okno(plik).widok == "przegladarka"
    assert zakonczenia == [21]


def test_ustawienia_z_zlym_skroty_odmawia_i_nie_rusza_pliku(
    tmp_path: Path, klient: TestClient, zakonczenia: list[int]
) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('[okno]\ntryb = "lokalny"\nwidok = "okno"\nskroty = "tak"\n', encoding="utf-8")
    przed = _sha(plik)
    odpowiedz = klient.post("/ustawienia-okna", data={"tryb": "lokalny", "widok": "przegladarka"})
    assert odpowiedz.status_code == 409
    assert "są nieczytelne" in odpowiedz.text
    assert _sha(plik) == przed
    assert zakonczenia == []


def test_pierwsze_uruchomienie_z_zlym_skroty_odmawia_i_nie_rusza_pliku(
    tmp_path: Path, klient: TestClient, zakonczenia: list[int]
) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('[okno]\ntryb = "lokalny"\nwidok = "okno"\nskroty = "tak"\n', encoding="utf-8")
    przed = _sha(plik)
    odpowiedz = klient.post("/pierwsze-uruchomienie", data=FORMULARZ_SERWER)
    assert odpowiedz.status_code == 409
    assert "są nieczytelne" in odpowiedz.text
    assert _sha(plik) == przed
    assert zakonczenia == []


def test_odczyt_nieczytelnego_okna_daje_500(tmp_path: Path, klient: TestClient) -> None:
    (tmp_path / "okno.toml").write_text("[okno\n", encoding="utf-8")
    odpowiedz = klient.get("/ustawienia-okna")
    assert odpowiedz.status_code == 500
    assert "są nieczytelne" in odpowiedz.text


def test_zapis_ustawien_przy_nieczytelnym_oknie_odmawia(
    tmp_path: Path, klient: TestClient, zakonczenia: list[int]
) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text("[okno\n", encoding="utf-8")
    przed = _sha(plik)
    odpowiedz = klient.post("/ustawienia-okna", data={"tryb": "lokalny", "widok": "okno"})
    assert odpowiedz.status_code == 409
    assert "są nieczytelne" in odpowiedz.text
    assert _sha(plik) == przed
    assert zakonczenia == []


@pytest.mark.parametrize(
    ("zmiana", "tekst", "katalog_kopii"),
    [
        ({"tryb": "chmura"}, "Nie wiadomo, czy program ma pracować", KATALOG_KOPII),
        ({"widok": "ekran"}, "Nie wiadomo, czy okno ma otwierać", KATALOG_KOPII),
        ({"adres": "http://ksiegi.example"}, "Adres serwera musi zaczynać się od https://", KATALOG_KOPII),
        ({"host": ""}, "Kopia wymaga wszystkich czterech pól", KATALOG_KOPII),
        ({"katalog_kopii": "kopie"}, "Katalog kopii musi być ścieżką bezwzględną", "kopie"),
    ],
)
def test_odmowa_ustawien_nie_rusza_pliku_ani_katalogu_kopii(
    tmp_path: Path,
    klient: TestClient,
    zakonczenia: list[int],
    zmiana: dict[str, str],
    tekst: str,
    katalog_kopii: str,
) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text(OKNO_LOKALNE, encoding="utf-8")
    przed = _sha(plik)
    odpowiedz = klient.post("/ustawienia-okna", data={**USTAWIENIA_SERWER, **zmiana})
    assert odpowiedz.status_code == 422
    assert tekst in odpowiedz.text
    assert _sha(plik) == przed
    assert _wartosc(odpowiedz.text, "katalog_kopii") == katalog_kopii
    assert zakonczenia == []


@pytest.mark.parametrize(
    ("zmiana", "tekst"),
    [
        ({"adres": "http://ksiegi.example"}, "Adres serwera musi zaczynać się od https://"),
        ({"host": ""}, "Kopia wymaga wszystkich czterech pól"),
    ],
)
def test_odmowa_pierwszego_uruchomienia_nie_zapisuje_okna(
    tmp_path: Path, klient: TestClient, zakonczenia: list[int], zmiana: dict[str, str], tekst: str
) -> None:
    odpowiedz = klient.post("/pierwsze-uruchomienie", data={**FORMULARZ_SERWER, **zmiana})
    assert odpowiedz.status_code == 422
    assert tekst in odpowiedz.text
    assert not (tmp_path / "okno.toml").exists()
    assert zakonczenia == []
