"""Pierwsze uruchomienie i ustawienia okna: `okno.toml`, config firmy i zapis przez trasy.

Dane są fikcyjne. Pliki leżą w katalogu tymczasowym, a config firmy sprawdza się sumą SHA-256.
"""

from __future__ import annotations

import hashlib
import os
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.datastructures import FormData

from eliczydlo.okno_plik import wczytaj_motyw, wczytaj_skroty
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import start
from eliczydlo.strona.firmy import firmy
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.strona.odmowy import status_formularza, status_odmowy
from eliczydlo.strona.start import KopiaPliku, OknoPliku, kopia_z_configu, podlacz_start, wczytaj_okno, zapisz_okno
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama

NIP = "1234563218"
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
FORMULARZ_SERWER = {
    "droga": "serwer",
    "adres": "https://ksiegi.example",
    "ssh": "/usr/bin/ssh",
    "host": "eliczydlo-okno",
    "polecenie": "eliczydlo zdalnie",
    "katalog_kopii": "/home/jan/kopie-serwera",
}


def _sha(plik: Path) -> str:
    return hashlib.sha256(plik.read_bytes()).hexdigest()


class _PolaSerwera(HTMLParser):
    """Pola sekcji „Praca z serwerem” tak, jak przeglądarka wysłałaby je z formularza."""

    def __init__(self) -> None:
        super().__init__()
        self.pola: dict[str, str] = {}
        self._w_sekcji = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        dane = dict(attrs)
        if tag == "section" and (dane.get("id") == "droga-serwer" or self._w_sekcji):
            self._w_sekcji += 1
        elif tag == "input" and self._w_sekcji:
            nazwa = dane.get("name")
            if nazwa:
                self.pola[nazwa] = dane.get("value") or ""

    def handle_endtag(self, tag: str) -> None:
        if tag == "section" and self._w_sekcji:
            self._w_sekcji -= 1


def _pola_serwera(tekst: str) -> dict[str, str]:
    parser = _PolaSerwera()
    parser.feed(tekst)
    return parser.pola


def _config(tmp_path: Path, tekst: str = CONFIG_Z_ZDALNYM) -> Path:
    config = tmp_path / "firma" / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(tekst, encoding="utf-8")
    return config


def _ustawienia(tmp_path: Path, tryb: Tryb) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=tryb,
        rejestr=tmp_path / "podmioty.toml",
        config=None,
        origin="http://127.0.0.1:43127",
        stan=tmp_path / "stan",
        zegar=Zegar(staly=datetime(2026, 12, 31, 15, 15, tzinfo=WARSZAWA)),
    )


@pytest.fixture
def ust(tmp_path: Path) -> UstawieniaStrony:
    return _ustawienia(tmp_path, Tryb.LOKALNY)


@pytest.fixture
def zakonczenia(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    # Sesja i rama należą do innych kroków, tu sprawdza się tylko zapis i wyjście strony
    monkeypatch.setattr(start, "csrf_tokenu", lambda _request: "token-testowy")
    monkeypatch.setattr(start, "zbuduj_rame", lambda _request, _ust, _k: Rama())
    return []


@pytest.fixture
def klient(ust: UstawieniaStrony, zakonczenia: list[int]) -> TestClient:
    aplikacja = FastAPI()
    podlacz_start(aplikacja, ust, zakonczenia.append)
    return TestClient(aplikacja)


def test_brak_okna_daje_ustawienia_lokalne(tmp_path: Path) -> None:
    assert wczytaj_okno(tmp_path / "okno.toml") == OknoPliku(
        tryb="lokalny", widok="okno", adres="", ostatnia="", kopia=None
    )


def test_zapis_i_odczyt_okna_z_kopia(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    okno = OknoPliku(
        tryb="serwer",
        widok="przegladarka",
        adres="https://ksiegi.example",
        ostatnia=NIP,
        kopia=KopiaPliku(
            ssh="/usr/bin/ssh",
            host="eliczydlo-okno",
            polecenie="eliczydlo zdalnie",
            katalog="/home/jan/kopie-serwera",
        ),
    )
    zapisz_okno(plik, okno)
    assert wczytaj_okno(plik) == okno
    assert 'ostatnia = "1234563218"' in plik.read_text(encoding="utf-8")
    assert not plik.with_name("okno.toml.tmp").exists()


def test_zly_tryb_w_okno_toml_daje_odmowe(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('[okno]\ntryb = "chmura"\n', encoding="utf-8")
    with pytest.raises(Odmowa) as blad:
        wczytaj_okno(plik)
    assert blad.value.kod == "okno.nieczytelny"


def test_nieczytelny_okno_toml_daje_odmowe(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text("[okno\n", encoding="utf-8")
    with pytest.raises(Odmowa) as blad:
        wczytaj_okno(plik)
    assert blad.value.kod == "okno.nieczytelny"


def test_katalog_kopii_z_zdalnego_staje_sie_bezwzgledny(tmp_path: Path) -> None:
    config = _config(tmp_path)
    assert kopia_z_configu(config) == KopiaPliku(
        ssh="/usr/bin/ssh",
        host="eliczydlo-okno",
        polecenie="eliczydlo zdalnie",
        katalog=os.path.normpath(config.resolve().parent / "kopie"),
    )


def test_config_bez_zdalnego_nie_daje_kopii(tmp_path: Path) -> None:
    assert kopia_z_configu(_config(tmp_path, '[firma]\nnip = "1234563218"\n')) is None


def test_zapis_pracy_z_serwerem_nie_zmienia_sha256_configu(
    klient: TestClient, tmp_path: Path, zakonczenia: list[int]
) -> None:
    config = _config(tmp_path)
    przed = _sha(config)
    odpowiedz = klient.post("/pierwsze-uruchomienie", data=FORMULARZ_SERWER)
    assert odpowiedz.status_code == 200
    assert _sha(config) == przed
    assert wczytaj_okno(tmp_path / "okno.toml").tryb == "serwer"


def test_zapis_pracy_z_serwerem_konczy_strone_kodem_21(
    klient: TestClient, tmp_path: Path, zakonczenia: list[int]
) -> None:
    klient.post("/pierwsze-uruchomienie", data=FORMULARZ_SERWER)
    assert zakonczenia == [21]


def test_ustawienia_okna_zapisuja_sie_i_koncza_strone_kodem_21(
    klient: TestClient, tmp_path: Path, zakonczenia: list[int]
) -> None:
    odpowiedz = klient.post(
        "/ustawienia-okna",
        data={"tryb": "lokalny", "widok": "przegladarka", "adres": "", "ssh": "", "host": "", "polecenie": "", "katalog_kopii": ""},
    )
    assert odpowiedz.status_code == 200
    assert odpowiedz.headers["HX-Push-Url"] == "false"
    assert wczytaj_okno(tmp_path / "okno.toml").widok == "przegladarka"
    assert zakonczenia == [21]


def test_zapis_okna_zachowuje_motyw_ciemny_i_skroty(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('[okno]\nmotyw = "ciemny"\nskroty = false\n', encoding="utf-8")
    zapisz_okno(plik, OknoPliku(tryb="lokalny", widok="przegladarka", adres="", ostatnia="", kopia=None))
    assert wczytaj_motyw(plik) == "ciemny"
    assert wczytaj_skroty(plik) is False


def test_zapis_okna_bez_motywu_nie_dopisuje_klucza(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    zapisz_okno(plik, OknoPliku(tryb="lokalny", widok="okno", adres="", ostatnia="", kopia=None))
    assert "motyw" not in plik.read_text(encoding="utf-8")
    assert wczytaj_motyw(plik) == "systemowy"


def test_zapis_okna_przy_nieznanym_motywie_daje_odmowe_i_plik_bez_zmian(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('[okno]\nmotyw = "zielony"\n', encoding="utf-8")
    with pytest.raises(Odmowa) as blad:
        zapisz_okno(plik, OknoPliku(tryb="lokalny", widok="okno", adres="", ostatnia="", kopia=None))
    assert blad.value.kod == "okno.nieczytelny"
    assert plik.read_text(encoding="utf-8") == '[okno]\nmotyw = "zielony"\n'


def test_formularz_ustawien_zapisuje_okno_i_zachowuje_ciemny(
    klient: TestClient, tmp_path: Path, zakonczenia: list[int]
) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('[okno]\nmotyw = "ciemny"\n', encoding="utf-8")
    odpowiedz = klient.post(
        "/ustawienia-okna",
        data={"tryb": "lokalny", "widok": "przegladarka", "adres": "", "ssh": "", "host": "", "polecenie": "", "katalog": ""},
    )
    assert odpowiedz.status_code == 200
    assert wczytaj_motyw(plik) == "ciemny"
    assert zakonczenia == [21]


def test_formularz_ustawien_bez_klucza_motywu_nie_dopisuje_go(
    klient: TestClient, tmp_path: Path, zakonczenia: list[int]
) -> None:
    klient.post(
        "/ustawienia-okna",
        data={"tryb": "lokalny", "widok": "okno", "adres": "", "ssh": "", "host": "", "polecenie": "", "katalog": ""},
    )
    assert "motyw" not in (tmp_path / "okno.toml").read_text(encoding="utf-8")
    assert wczytaj_motyw(tmp_path / "okno.toml") == "systemowy"


@pytest.mark.parametrize(
    "tresc",
    ['[okno]\nmotyw = "zielony"\n', '[okno]\nskroty = "tak"\n', "[okno\nmotyw = "],
)
def test_formularz_ustawien_przy_zlym_pliku_daje_odmowe_i_plik_bez_zmian(
    klient: TestClient, tmp_path: Path, zakonczenia: list[int], tresc: str
) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text(tresc, encoding="utf-8")
    odpowiedz = klient.post(
        "/ustawienia-okna",
        data={"tryb": "lokalny", "widok": "okno", "adres": "", "ssh": "", "host": "", "polecenie": "", "katalog": ""},
    )
    assert odpowiedz.status_code == 409
    assert "nieczytelne" in odpowiedz.text
    assert plik.read_text(encoding="utf-8") == tresc
    assert zakonczenia == []


@pytest.mark.parametrize("wpisany", ["https://ksiegi.example/", "https://ksiegi.example/logowanie?dalej=1"])
def test_adres_skopiowany_z_przegladarki_zapisuje_sie_bez_sciezki(klient: TestClient, tmp_path: Path, wpisany: str) -> None:
    odpowiedz = klient.post("/pierwsze-uruchomienie", data={**FORMULARZ_SERWER, "adres": wpisany})
    assert odpowiedz.status_code == 200
    assert wczytaj_okno(tmp_path / "okno.toml").adres == "https://ksiegi.example"


def test_adres_bez_https_daje_422_i_nie_zapisuje_okna(
    klient: TestClient, tmp_path: Path, zakonczenia: list[int]
) -> None:
    dane = {**FORMULARZ_SERWER, "adres": "http://ksiegi.example"}
    odpowiedz = klient.post("/pierwsze-uruchomienie", data=dane)
    assert odpowiedz.status_code == 422
    assert not (tmp_path / "okno.toml").exists()
    assert zakonczenia == []


def test_kopia_bez_hosta_daje_422_i_nie_zapisuje_okna(
    klient: TestClient, tmp_path: Path, zakonczenia: list[int]
) -> None:
    dane = {**FORMULARZ_SERWER, "host": ""}
    odpowiedz = klient.post("/ustawienia-okna", data={"tryb": "serwer", "widok": "okno", **dane})
    assert odpowiedz.status_code == 422
    assert not (tmp_path / "okno.toml").exists()
    assert zakonczenia == []


def test_katalog_kopii_wzgledny_daje_422(klient: TestClient, tmp_path: Path) -> None:
    dane = {**FORMULARZ_SERWER, "katalog_kopii": "kopie"}
    odpowiedz = klient.post("/pierwsze-uruchomienie", data=dane)
    assert odpowiedz.status_code == 422
    assert not (tmp_path / "okno.toml").exists()
    with pytest.raises(Odmowa) as blad:
        start._kopia_z_formularza(FormData(list(dane.items())))
    assert (blad.value.kod, blad.value.pole) == ("okno.kopia_katalog", "kopia-katalog")


def test_nieznana_droga_daje_422(klient: TestClient) -> None:
    assert klient.post("/pierwsze-uruchomienie", data={"droga": "chmura"}).status_code == 422


def test_istniejacy_config_dopisuje_firme_do_rejestru(
    klient: TestClient, ust: UstawieniaStrony, tmp_path: Path
) -> None:
    config = _config(tmp_path)
    odpowiedz = klient.post(
        "/pierwsze-uruchomienie", data={"droga": "istniejacy", "config": str(config)}, follow_redirects=False
    )
    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/firmy"
    assert firmy(ust) == (WpisFirmy(id=NIP, nazwa="Firma Przykładowa", config=config.resolve()),)


def test_firma_juz_w_rejestrze_daje_422_i_rejestr_bez_zmian(
    klient: TestClient, ust: UstawieniaStrony, tmp_path: Path
) -> None:
    config = _config(tmp_path)
    dopisz_firme(ust.rejestr, WpisFirmy(id=NIP, nazwa="Firma Przykładowa", config=config.resolve()))
    odpowiedz = klient.post("/pierwsze-uruchomienie", data={"droga": "istniejacy", "config": str(config)})
    assert odpowiedz.status_code == 422
    assert len(firmy(ust)) == 1


def test_config_bez_sekcji_firma_daje_422_i_nie_dopisuje(
    klient: TestClient, ust: UstawieniaStrony, tmp_path: Path
) -> None:
    config = _config(tmp_path, '[zdalny]\nssh = "/usr/bin/ssh"\n')
    odpowiedz = klient.post("/pierwsze-uruchomienie", data={"droga": "istniejacy", "config": str(config)})
    assert odpowiedz.status_code == 422
    assert firmy(ust) == ()


def test_config_wzgledny_albo_brakujacy_daje_422(klient: TestClient, ust: UstawieniaStrony, tmp_path: Path) -> None:
    odpowiedz = klient.post(
        "/pierwsze-uruchomienie", data={"droga": "istniejacy", "config": str(tmp_path / "nie-ma.toml")}
    )
    assert odpowiedz.status_code == 422
    assert firmy(ust) == ()


def test_na_serwerze_trasy_startu_nie_istnieja(tmp_path: Path, zakonczenia: list[int]) -> None:
    aplikacja = FastAPI()
    podlacz_start(aplikacja, _ustawienia(tmp_path, Tryb.SERWER), zakonczenia.append)
    klient = TestClient(aplikacja)
    assert klient.get("/pierwsze-uruchomienie").status_code == 404
    assert klient.get("/ustawienia-okna").status_code == 404


def test_pierwsze_uruchomienie_renderuje_obie_drogi(klient: TestClient) -> None:
    odpowiedz = klient.get("/pierwsze-uruchomienie")
    assert odpowiedz.status_code == 200
    assert 'name="droga" value="istniejacy"' in odpowiedz.text
    assert 'name="droga" value="serwer"' in odpowiedz.text
    assert 'name="adres"' in odpowiedz.text


def test_wypelnienie_kopii_z_configu_idzie_z_formularza_i_zapisuje_dopiero_zatwierdzenie(
    klient: TestClient, tmp_path: Path, zakonczenia: list[int]
) -> None:
    config = _config(tmp_path)
    przed = _sha(config)
    strona = klient.get("/pierwsze-uruchomienie")
    assert f'formaction="{start.PO_KONFIGU_SERWERA}"' in strona.text
    formularz = _pola_serwera(strona.text)
    assert formularz["config_kopii"] == ""

    wypelnione = klient.post(
        start.PO_KONFIGU_SERWERA, data={**formularz, "adres": "https://ksiegi.example", "config_kopii": str(config)}
    )
    assert wypelnione.status_code == 200
    assert "Pola kopii wypełniono z configu. Nic nie zapisano." in wypelnione.text
    assert not (tmp_path / "okno.toml").exists()
    assert zakonczenia == []
    assert _sha(config) == przed

    pola = _pola_serwera(wypelnione.text)
    katalog = os.path.normpath(config.resolve().parent / "kopie")
    assert (pola["ssh"], pola["host"], pola["polecenie"], pola["katalog_kopii"]) == (
        "/usr/bin/ssh",
        "eliczydlo-okno",
        "eliczydlo zdalnie",
        katalog,
    )
    assert pola["adres"] == "https://ksiegi.example"

    zapis = klient.post("/pierwsze-uruchomienie", data=pola)
    assert zapis.status_code == 200
    assert zakonczenia == [21]
    assert wczytaj_okno(tmp_path / "okno.toml").kopia == KopiaPliku(
        ssh="/usr/bin/ssh", host="eliczydlo-okno", polecenie="eliczydlo zdalnie", katalog=katalog
    )


@pytest.mark.parametrize(
    ("tekst", "komunikat"),
    [
        ('[firma]\nnip = "1234563218"\n', "nie ma sekcji [zdalny]"),
        ('[zdalny]\nssh = "/usr/bin/ssh"\n', "nie ma pól: host, polecenie, katalog_kopii"),
        ("[zdalny\n", "nie jest poprawnym config.toml"),
    ],
)
def test_zly_config_kopii_daje_422_przy_polu_i_nie_wypelnia_pol(
    klient: TestClient, tmp_path: Path, tekst: str, komunikat: str
) -> None:
    config = _config(tmp_path, tekst)
    dane = {"droga": "serwer", "adres": "https://ksiegi.example", "config_kopii": str(config)}
    odpowiedz = klient.post(start.PO_KONFIGU_SERWERA, data=dane)
    assert odpowiedz.status_code == 422
    assert komunikat in odpowiedz.text
    # Błąd pola ma id z przedrostkiem pola, a pole ścieżki wskazuje go w aria-describedby
    assert 'id="p-config-kopii-blad"' in odpowiedz.text
    assert 'aria-describedby="p-config-kopii-podpowiedz p-config-kopii-blad"' in odpowiedz.text
    assert 'value="eliczydlo-okno"' not in odpowiedz.text
    assert 'value="/usr/bin/ssh"' not in odpowiedz.text
    assert not (tmp_path / "okno.toml").exists()


@pytest.mark.parametrize(
    ("nazwa_pliku", "komunikat"),
    [
        (None, "Nie wpisano ścieżki"),
        ("nie-ma.toml", "Nie ma pliku config.toml pod ścieżką"),
    ],
)
def test_brak_sciezki_albo_pliku_configu_daje_422_przy_polu(
    klient: TestClient, tmp_path: Path, nazwa_pliku: str | None, komunikat: str
) -> None:
    sciezka = str(tmp_path / nazwa_pliku) if nazwa_pliku else ""
    dane = {"droga": "serwer", "adres": "https://ksiegi.example", "config_kopii": sciezka}
    odpowiedz = klient.post(start.PO_KONFIGU_SERWERA, data=dane)
    assert odpowiedz.status_code == 422
    assert komunikat in odpowiedz.text
    # Błąd pola ma id z przedrostkiem pola, a pole ścieżki wskazuje go w aria-describedby
    assert 'id="p-config-kopii-blad"' in odpowiedz.text
    assert 'aria-describedby="p-config-kopii-podpowiedz p-config-kopii-blad"' in odpowiedz.text
    assert 'value="eliczydlo-okno"' not in odpowiedz.text
    assert not (tmp_path / "okno.toml").exists()


def test_blad_na_pierwszym_uruchomieniu_zostawia_wpisany_adres(klient: TestClient) -> None:
    odpowiedz = klient.post("/pierwsze-uruchomienie", data={**FORMULARZ_SERWER, "adres": "http://ksiegi.example"})
    assert odpowiedz.status_code == 422
    assert 'value="http://ksiegi.example"' in odpowiedz.text


def test_ustawienia_okna_renderuja_zapisany_wybor(klient: TestClient, tmp_path: Path) -> None:
    zapisz_okno(
        tmp_path / "okno.toml",
        OknoPliku(tryb="serwer", widok="przegladarka", adres="https://ksiegi.example", ostatnia="", kopia=None),
    )
    odpowiedz = klient.get("/ustawienia-okna")
    assert odpowiedz.status_code == 200
    assert 'value="serwer" checked' in odpowiedz.text
    assert 'value="przegladarka" checked' in odpowiedz.text
    assert 'value="https://ksiegi.example"' in odpowiedz.text


def test_odmowa_bez_pola_daje_409_a_z_polem_422() -> None:
    # Jedna reguła dla odmów z formularza: bez pola 409 (komunikat, pola zostają), z polem 422 (podmiana #ekran)
    bez_pola = Odmowa(kod="operacje.test", komunikat="Nic nie pasuje.", co_dalej="Zmień wejście.")
    z_polem = Odmowa(kod="operacje.test", komunikat="Zła data.", co_dalej="Popraw.", pole="dzien")

    assert status_formularza((bez_pola.opis(),)) == 409
    assert status_formularza((bez_pola.opis(), z_polem.opis())) == 422
    assert status_odmowy(bez_pola.opis()) == 409
    assert status_odmowy(z_polem.opis()) == 422


def test_pierwsze_uruchomienie_ma_trzy_drogi_w_jednym_arkuszu(klient: TestClient) -> None:
    odpowiedz = klient.get("/pierwsze-uruchomienie")
    assert odpowiedz.status_code == 200
    html = odpowiedz.text
    assert html.count('class="karta-auth"') == 1
    # Każda droga to osobna część, a jej kotwica i nazwa nie zmieniły się przy przebudowie wyglądu
    assert html.count('class="droga"') == 3
    for kotwica in ("droga-istniejacy", "droga-serwer", "droga-nowa"):
        assert html.count(f'id="{kotwica}"') == 1
    # Żadna z trzech równorzędnych dróg nie jest wyróżniona, więc ekran nie ma głównego przycisku
    assert "przycisk-glowny" not in html


def test_ustawienia_okna_maja_jeden_glowny_przycisk_i_stare_pola(klient: TestClient) -> None:
    odpowiedz = klient.get("/ustawienia-okna")
    assert odpowiedz.status_code == 200
    html = odpowiedz.text
    assert html.count("przycisk-glowny") == 1
    assert 'action="/ustawienia-okna"' in html
    for nazwa in ("tryb", "widok", "adres"):
        assert f'name="{nazwa}"' in html
