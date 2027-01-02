"""Strona Więcej: grupy z ramy, wersja, motyw, zamknięcie programu i droga przez logowanie.

Dane są fikcyjne. Firma powstaje prawdziwym zakładaniem w katalogu tymczasowym, a rejestr operacji to prawdziwy rejestr.
"""

from __future__ import annotations

import shutil
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import cast

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from eliczydlo import __version__
from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.dane import OpodatkowanieNowejFirmy, ZalozFirme
from eliczydlo.moduly.rdzen.operacje import NAZWY_MOTYWU
from eliczydlo.okno_plik import PLIK_OKNA, wczytaj_motyw
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import stara_baza_firmy
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import napraw_znacznik, sciezka_nowej, sciezka_znacznika
from eliczydlo.strona import firmy, wiecej
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.menu import adres_operacji
from eliczydlo.strona.operacje import podlacz_operacje
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.kopia_okna import zapisz_kopie
from tests.atrapy.srodowisko import srodowisko_bez_operacji
from tests.silnik.przepisy_testowe import PrzepisyTestowe

# Poprawna suma kontrolna NIP-u, bo firma wchodzi do rejestru z tym numerem
NIP = "1122004005"
ADRES = "http://127.0.0.1:43127"
KLUCZ_SESJI = "klucz-sesji-wiecej"
CSRF = "csrf-wiecej"
MOTYW = "rdzen.motyw_ustaw"
ADRES_MOTYWU = "/wiecej/motyw"
# Serwer z konfiguracją i kluczami jak w testach logowania, żeby jego straż sesji działała bez skrótów
HOST = "eliczydlo.example"
ORIGIN_SERWERA = f"https://{HOST}"
KLUCZ_TOTP = bytes(range(32))
KLUCZ_SESJI_SERWERA = bytes(range(32, 64))
# Nazwa z rejestru po wartości, jaką pokazuje komunikat po zapisie
NAZWA_MOTYWU = {motyw.value: nazwa for motyw, nazwa in NAZWY_MOTYWU}


def _ustawienia(katalog: Path, tryb: Tryb = Tryb.LOKALNY) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=tryb,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin=ADRES,
        stan=None,
        zegar=Zegar(),
    )


def _zapytanie(ust: UstawieniaStrony, firma_id: str) -> Request:
    aplikacja = FastAPI()
    aplikacja.state.ustawienia = ust
    stan: dict[str, object] = {"tozsamosc": Tozsamosc(osoba="Anna Testowa", firma_id=firma_id, csrf=CSRF)}
    return Request({"type": "http", "app": aplikacja, "state": stan, "session": {}, "query_string": b""})


def _start_firmy_przed_rama(dzis: date) -> date:
    # Domyślny miesiąc ramy to poprzedni miesiąc zegara, więc firma ma zacząć się co najmniej miesiąc wcześniej
    miesiac_ramy = (dzis.replace(day=1) - timedelta(days=1)).replace(day=1)
    return (miesiac_ramy - timedelta(days=1)).replace(day=1)


def _zaloz_firme(
    ust: UstawieniaStrony,
    katalog: Path,
    monkeypatch: pytest.MonkeyPatch,
    data_rozpoczecia: date = date(2027, 1, 1),
) -> WpisFirmy:
    # Produkcyjna lista gotowych modułów jest pusta, więc zakładanie firmy w teście wymaga kompletu
    dom = katalog / NIP
    zalozenie = ZalozFirme(
        nip=NIP,
        nazwa=f"Firma {NIP}",
        forma=Forma.JDG,
        opodatkowanie=OpodatkowanieNowejFirmy.SKALA,
        vat=StatusVat.ZWOLNIONY,
        data_rozpoczecia=data_rozpoczecia,
        katalog=str(dom),
        status_cit=None,
        zaliczki_cit=None,
    )
    program = KontekstProgramu(
        katalog_danych=katalog,
        config=None,
        zegar=Zegar(datetime(2027, 1, 1, 12, 0, tzinfo=UTC)),
        przepisy=PrzepisyTestowe(),
        wykonawca=Wykonawca(osoba="Test", wejscie=Wejscie.CLI),
        id_polecenia=None,
    )
    podmien_gotowe(monkeypatch)
    usluga.firma_zaloz(program, zalozenie)
    wpis = WpisFirmy(id=NIP, nazwa=f"Firma {NIP}", config=(dom / "config.toml").resolve())
    dopisz_firme(ust.rejestr, wpis)
    return wpis


def _zepsuj_firme(wpis: WpisFirmy, stan: str) -> None:
    # Stan firmy czyta się z plików: stara baza, nowa baza i znacznik przełączenia
    stara = stara_baza_firmy(wpis.config)
    nowa = sciezka_nowej(stara)
    if stan == "STARA":
        shutil.copyfile(nowa, stara)
        nowa.unlink()
        sciezka_znacznika(stara).unlink(missing_ok=True)
    elif stan == "BRAK":
        nowa.unlink()
        stara.unlink(missing_ok=True)
        sciezka_znacznika(stara).unlink(missing_ok=True)
    elif stan == "ZAGUBIONA":
        napraw_znacznik(stara)
        nowa.unlink()
    elif stan == "USZKODZONA":
        nowa.write_bytes(b"to nie jest baza SQLite")
    else:
        raise ValueError(stan)


def _klient(ust: UstawieniaStrony, firma_id: str) -> TestClient:
    # Prawdziwy rejestr, bo pozycje Więcej i motyw to operacje programu, a nie atrapy tras
    sr = replace(srodowisko_bez_operacji(ust.rejestr.parent), rejestr=REJESTR)
    app = utworz(ust, sr)
    podlacz_operacje(app, ust, sr)
    cast("dict[str, Tozsamosc]", app.state.sesje)[KLUCZ_SESJI] = Tozsamosc(
        osoba="Anna Testowa", firma_id=firma_id, csrf=CSRF
    )
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(ust.tryb), KLUCZ_SESJI, domain="127.0.0.1")
    return klient


def _zapis_motywu(
    klient: TestClient, motyw: str, *, csrf: str = CSRF, id_polecenia: str = "a" * 32
) -> httpx.Response:
    return klient.post(ADRES_MOTYWU, data={"csrf": csrf, "id_polecenia": id_polecenia, "motyw": motyw})


def _tresc_strony(html: str) -> str:
    # Sama treść ekranu, bo to ona ma działać bez skryptu i bez atrybutów hx
    return html[html.index('<main id="tresc"') : html.index("</main>")]


def _migawka(katalog: Path) -> dict[Path, bytes]:
    # Bajty każdego pliku: jakikolwiek zapis zmienia migawkę
    return {plik: plik.read_bytes() for plik in sorted(katalog.rglob("*")) if plik.is_file()}


def _serwer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    poswiadczenia = tmp_path / "poswiadczenia"
    poswiadczenia.mkdir()
    (poswiadczenia / "totp_klucz").write_text(KLUCZ_TOTP.hex(), encoding="ascii")
    (poswiadczenia / "sesja_klucz").write_text(KLUCZ_SESJI_SERWERA.hex(), encoding="ascii")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(poswiadczenia))
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f'[strona]\nbaza_kont = "web.db"\norigin = "{ORIGIN_SERWERA}"\nrp_id = "{HOST}"\n',
        encoding="utf-8",
    )
    ust = UstawieniaStrony(
        tryb=Tryb.SERWER,
        rejestr=tmp_path / "podmioty.toml",
        config=cfg,
        origin=ORIGIN_SERWERA,
        stan=None,
        zegar=Zegar(),
    )
    return utworz(ust, srodowisko_bez_operacji(tmp_path), ekrany=())


def test_wiecej_bez_firmy_ma_wersje_motyw_i_zakoncz(tmp_path: Path) -> None:
    klient = _klient(_ustawienia(tmp_path), "")

    odpowiedz = klient.get("/wiecej")

    assert odpowiedz.status_code == 200
    assert f"Wersja {__version__}" in odpowiedz.text
    assert f'action="{ADRES_MOTYWU}"' in odpowiedz.text
    assert "Zakończ program" in odpowiedz.text


def test_na_serwerze_wiecej_nie_ma_motywu_ani_zakonczenia(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path, Tryb.SERWER)

    tekst = wiecej._wiecej(_zapytanie(ust, "")).body.decode(encoding="utf-8")

    assert f"Wersja {__version__}" in tekst
    assert f'action="{ADRES_MOTYWU}"' not in tekst
    assert "Zmień motyw" not in tekst
    assert "Zakończ program" not in tekst


def test_w_kopii_wiecej_nie_ma_motywu_i_nic_nie_zapisuje(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path, Tryb.KOPIA)
    zapisz_kopie(tmp_path)
    przed = _migawka(tmp_path)

    odpowiedz = wiecej._wiecej(_zapytanie(ust, ""))

    assert f'action="{ADRES_MOTYWU}"' not in odpowiedz.body.decode(encoding="utf-8")
    assert _migawka(tmp_path) == przed


def test_kazda_pozycja_wiecej_ma_dzialajacy_adres(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    # Odmowa 409 za miesiąc sprzed startu firmy jest poprawna, więc firma zaczyna się przed miesiącem ramy z zegara testu
    dzis = srodowisko_bez_operacji(tmp_path).zegar.dzis()
    _zaloz_firme(ust, tmp_path, monkeypatch, data_rozpoczecia=_start_firmy_przed_rama(dzis))
    ramy: list[Rama] = []
    zbuduj = wiecej.zbuduj_rame

    def zapamietaj(request: Request, ustawienia: UstawieniaStrony, k: Kontekst | None) -> Rama:
        rama = zbuduj(request, ustawienia, k)
        ramy.append(rama)
        return rama

    monkeypatch.setattr(wiecej, "zbuduj_rame", zapamietaj)
    klient = _klient(ust, NIP)

    odpowiedz = klient.get("/wiecej")

    assert odpowiedz.status_code == 200
    pozycje = [pozycja for grupa in ramy[-1].wiecej for pozycja in grupa.pozycje]
    assert pozycje, "Więcej bez pozycji nie sprawdza nic"
    for pozycja in pozycje:
        if pozycja.powod:
            # Zablokowana pozycja nie jest odnośnikiem, tylko tekstem z powodem
            assert f'href="{pozycja.adres}"' not in odpowiedz.text
            continue
        assert klient.get(pozycja.adres).status_code == 200, pozycja.adres


def test_wiecej_z_firma_dziala_bez_javascriptu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _zaloz_firme(ust, tmp_path, monkeypatch)
    klient = _klient(ust, NIP)

    tresc = _tresc_strony(klient.get("/wiecej").text)

    assert "hx-" not in tresc and "<script" not in tresc
    assert f'action="{ADRES_MOTYWU}"' in tresc
    assert 'name="id_polecenia"' in tresc


def test_bez_sesji_wiecej_idzie_na_logowanie(tmp_path: Path) -> None:
    app = utworz(_ustawienia(tmp_path), srodowisko_bez_operacji(tmp_path), ekrany=())

    with TestClient(app, base_url=ADRES, follow_redirects=False) as klient:
        odpowiedz = klient.get("/wiecej")

    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/logowanie"


def test_bez_sesji_na_serwerze_wiecej_idzie_na_logowanie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = _serwer(tmp_path, monkeypatch)

    with TestClient(app, base_url=ORIGIN_SERWERA, follow_redirects=False) as klient:
        odpowiedz = klient.get("/wiecej")

    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/logowanie"


@pytest.mark.parametrize("stan", ["STARA", "ZAGUBIONA", "BRAK", "USZKODZONA"])
def test_wiecej_z_firma_bez_otwieralnej_bazy_daje_strone_bez_grup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stan: str
) -> None:
    ust = _ustawienia(tmp_path)
    wpis = _zaloz_firme(ust, tmp_path, monkeypatch)
    _zepsuj_firme(wpis, stan)
    klient = _klient(ust, NIP)

    odpowiedz = klient.get("/wiecej")

    # Bez firmy w ramie strona ma wersję i zamknięcie programu, a nie błąd 500
    assert odpowiedz.status_code == 200, stan
    assert f"Wersja {__version__}" in odpowiedz.text
    assert "Zakończ program" in odpowiedz.text
    assert 'class="rama-firma"' not in odpowiedz.text


def test_wiecej_w_kopii_bez_kopii_daje_strone_bez_grup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path, Tryb.KOPIA)
    _zaloz_firme(ust, tmp_path, monkeypatch)
    klient = _klient(ust, NIP)

    odpowiedz = klient.get("/wiecej")

    assert odpowiedz.status_code == 200
    assert f"Wersja {__version__}" in odpowiedz.text
    assert 'class="rama-firma"' not in odpowiedz.text


def test_zapis_motywu_bez_firmy_zapisuje_i_wraca_na_wiecej(tmp_path: Path) -> None:
    klient = _klient(_ustawienia(tmp_path), "")

    odpowiedz = _zapis_motywu(klient, "CIEMNY")

    # Motyw nie zależy od firmy, więc zapis idzie bez otwierania ksiąg i wraca na Więcej, a nie na listę firm
    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/wiecej?motyw=ciemny"
    assert wczytaj_motyw(tmp_path / PLIK_OKNA) == "ciemny"


def test_po_zapisie_motywu_strona_pokazuje_komunikat_i_zaznaczenie(tmp_path: Path) -> None:
    klient = _klient(_ustawienia(tmp_path), "")
    adres = _zapis_motywu(klient, "CIEMNY").headers["location"]

    tekst = klient.get(adres).text

    assert f"Motyw ustawiony: {NAZWA_MOTYWU['ciemny']}." in tekst
    assert 'value="CIEMNY" checked' in tekst
    assert 'value="JASNY" checked' not in tekst


def test_zapis_motywu_przy_firmie_stara_nie_otwiera_firmy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    wpis = _zaloz_firme(ust, tmp_path, monkeypatch)
    _zepsuj_firme(wpis, "STARA")
    klient = _klient(ust, NIP)

    def zakaz(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("zapis motywu nie może otwierać firmy")

    # Żadna z tych funkcji nie może wystartować przy zapisie motywu: firma nie jest potrzebna
    monkeypatch.setattr(wiecej, "dostep", zakaz)
    monkeypatch.setattr(firmy, "dostep", zakaz)
    odpowiedz = _zapis_motywu(klient, "JASNY")

    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/wiecej?motyw=jasny"
    assert wczytaj_motyw(tmp_path / PLIK_OKNA) == "jasny"


def test_zapis_motywu_ze_zlym_csrf_nie_zapisuje(tmp_path: Path) -> None:
    klient = _klient(_ustawienia(tmp_path), "")
    przed = _migawka(tmp_path)

    odpowiedz = _zapis_motywu(klient, "CIEMNY", csrf="zly-token")

    assert odpowiedz.status_code == 403
    assert _migawka(tmp_path) == przed


def test_zapis_motywu_nieznany_motyw_to_422_z_komunikatem(tmp_path: Path) -> None:
    klient = _klient(_ustawienia(tmp_path), "")
    przed = _migawka(tmp_path)

    odpowiedz = _zapis_motywu(klient, "ZIELONY")

    assert odpowiedz.status_code == 422
    assert "nie jest wartością tego pola" in odpowiedz.text
    assert _migawka(tmp_path) == przed


def test_zapis_motywu_bez_poprawnego_id_polecenia_to_409(tmp_path: Path) -> None:
    klient = _klient(_ustawienia(tmp_path), "")
    przed = _migawka(tmp_path)

    odpowiedz = _zapis_motywu(klient, "CIEMNY", id_polecenia="nie-id")

    assert odpowiedz.status_code == 409
    assert _migawka(tmp_path) == przed


def test_na_serwerze_zapis_motywu_nie_ma_trasy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = _serwer(tmp_path, monkeypatch)

    with TestClient(app, base_url=ORIGIN_SERWERA, follow_redirects=False) as klient:
        odpowiedz = klient.post(ADRES_MOTYWU, data={"csrf": CSRF, "id_polecenia": "a" * 32, "motyw": "CIEMNY"})

    assert odpowiedz.status_code == 404


def test_w_kopii_zapis_motywu_nie_ma_trasy(tmp_path: Path) -> None:
    app = utworz(_ustawienia(tmp_path, Tryb.KOPIA), srodowisko_bez_operacji(tmp_path), ekrany=())

    with TestClient(app, base_url=ADRES, follow_redirects=False) as klient:
        odpowiedz = klient.post(ADRES_MOTYWU, data={"csrf": CSRF, "id_polecenia": "a" * 32, "motyw": "CIEMNY"})

    assert odpowiedz.status_code == 404
    assert not (tmp_path / PLIK_OKNA).exists()


def test_logowanie_bez_sesji_nie_pokazuje_odsylacza_wiecej(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Logowanie jest tylko na serwerze, strona lokalna go nie ma
    app = _serwer(tmp_path, monkeypatch)

    with TestClient(app, base_url=ORIGIN_SERWERA, follow_redirects=False) as klient:
        odpowiedz = klient.get("/logowanie")

    assert odpowiedz.status_code == 200
    assert 'class="rama-wiecej"' not in odpowiedz.text
