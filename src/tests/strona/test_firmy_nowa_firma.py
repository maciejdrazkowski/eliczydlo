"""Odnośnik „Nowa firma” na liście firm pokazuje się tylko tam, gdzie trasa pierwszego uruchomienia działa.

Trasę `/pierwsze-uruchomienie` montuje `podlacz_start`, a ten działa tylko w trybie LOKALNY. Odnośnik na liście
w trybie SERWER i KOPIA prowadziłby do 404, więc go tam nie ma. W trybie LOKALNY test sprawdza, że odnośnik
prowadzi na trasę, która odpowiada 200 z sekcją „nowa firma”.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.firmy import _adres_nowej_firmy
from eliczydlo.strona.start import podlacz_start
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.atrapy.srodowisko import srodowisko_bez_operacji

KLUCZ_SESJI = "klucz-nowa-firma"
ADRES_LOKALNY = "http://127.0.0.1:43127"
ADRES_SERWER = "https://ksiegi.example"
ODNOSNIK = 'href="/pierwsze-uruchomienie#droga-nowa"'


def _ustawienia(katalog: Path, tryb: Tryb) -> UstawieniaStrony:
    origin = ADRES_SERWER if tryb is Tryb.SERWER else ADRES_LOKALNY
    return UstawieniaStrony(
        tryb=tryb,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin=origin,
        stan=None,
        zegar=Zegar(),
    )


def _config_serwera(katalog: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Config z sekcją [strona] i poświadczenia logowania. Tryb SERWER bez nich nie buduje aplikacji."""
    config = katalog / "config-serwera.toml"
    config.write_text(
        f'[strona]\norigin = "{ADRES_SERWER}"\nbaza_kont = "konta.db"\nrp_id = "ksiegi.example"\n',
        encoding="utf-8",
    )
    poswiadczenia = katalog / "poswiadczenia"
    poswiadczenia.mkdir()
    (poswiadczenia / "totp_klucz").write_text("ab" * 32, encoding="ascii")
    (poswiadczenia / "sesja_klucz").write_text("cd" * 32, encoding="ascii")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(poswiadczenia))
    return config


def _klient(katalog: Path, tryb: Tryb, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    ust = _ustawienia(katalog, tryb)
    if tryb is Tryb.SERWER:
        ust = replace(ust, config=_config_serwera(katalog, monkeypatch))
    app = utworz(ust, srodowisko_bez_operacji(katalog), ekrany=())
    if tryb is Tryb.LOKALNY:
        # Produkcyjna strona lokalna montuje tę trasę tak samo: `podlacz_start` z funkcją zakończenia
        podlacz_start(app, ust, lambda _kod: None)
    if tryb is Tryb.SERWER:
        # Serwer czyta sesje z bazy kont, więc test podmienia magazyn na słownik jak `test_szkielet_strony`
        app.state.sesje = {}
    sesje = cast("dict[str, Tozsamosc]", app.state.sesje)
    sesje[KLUCZ_SESJI] = Tozsamosc(osoba="Anna Testowa", firma_id="", csrf="token-nowa-firma")
    domena = "ksiegi.example" if tryb is Tryb.SERWER else "127.0.0.1"
    klient = TestClient(app, base_url=ust.origin, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(tryb), KLUCZ_SESJI, domain=domena)
    return klient


@pytest.mark.parametrize(
    ("tryb", "adres"),
    [(Tryb.LOKALNY, "/pierwsze-uruchomienie#droga-nowa"), (Tryb.SERWER, ""), (Tryb.KOPIA, "")],
)
def test_adres_nowej_firmy_zalezy_od_trybu(tmp_path: Path, tryb: Tryb, adres: str) -> None:
    assert _adres_nowej_firmy(_ustawienia(tmp_path, tryb)) == adres


def test_lokalnie_lista_firm_ma_odnosnik_nowa_firma(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    klient = _klient(tmp_path, Tryb.LOKALNY, monkeypatch)
    odpowiedz = klient.get("/firmy")
    assert odpowiedz.status_code == 200
    # Lista jest pusta, więc odnośnik ma być widoczny także wtedy, gdy nie ma żadnej firmy
    assert "Brak firm w rejestrze." in odpowiedz.text
    assert ODNOSNIK in odpowiedz.text
    assert ">Nowa firma</a>" in odpowiedz.text


def test_lokalnie_odnosnik_prowadzi_na_dzialajaca_trase(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    klient = _klient(tmp_path, Tryb.LOKALNY, monkeypatch)
    cel = klient.get("/pierwsze-uruchomienie")
    assert cel.status_code == 200
    assert 'id="droga-nowa"' in cel.text


@pytest.mark.parametrize("tryb", [Tryb.SERWER, Tryb.KOPIA])
def test_poza_lokalnym_lista_firm_bez_odnosnika(tmp_path: Path, tryb: Tryb, monkeypatch: pytest.MonkeyPatch) -> None:
    klient = _klient(tmp_path, tryb, monkeypatch)
    odpowiedz = klient.get("/firmy")
    assert odpowiedz.status_code == 200
    assert "Nowa firma" not in odpowiedz.text
    assert ODNOSNIK not in odpowiedz.text
    # Trasy, na którą odnośnik by prowadził, tu nie ma, więc brak odnośnika jest zgodny z programem
    assert klient.get("/pierwsze-uruchomienie").status_code == 404
