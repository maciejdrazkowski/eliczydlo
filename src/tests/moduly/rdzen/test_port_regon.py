"""Port REGON: protokół BIR1 na fałszywym transporcie, bez sieci. Odpowiedź, MTOM, wybór wpisu, klucz i kody odmów."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

import httpx
import pytest

from eliczydlo.moduly.rdzen.port_regon import PortRegonBir
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import OdpowiedzRegon, SrodowiskoRegon

NS = "http://CIS/BIR/PUBL/2014/07"
NIP_FIRMY = "1122004005"
NIP_KONTRAHENTA = "1234563218"
KLUCZ_FIKCYJNY = "FIKCYJNY-KLUCZ-TESTOWY-0001"
KLUCZ_PROBNY = "abcde12345abcde12345"
SID = "SID-TESTOWY-1"

FIRMA_WIERSZ = {
    "Regon": "123456785",
    "Nazwa": "Alfa Sp. z o.o.",
    "Ulica": "Kwiatowa",
    "NrNieruchomosci": "1",
    "Miejscowosc": "Warszawa",
    "KodPocztowy": "00-001",
}
FIRMA = OdpowiedzRegon(
    znaleziony=True,
    nazwa="Alfa Sp. z o.o.",
    adres="Kwiatowa 1, 00-001 Warszawa",
    regon="123456785",
    zakonczona=None,
)


def _config(tmp_path: Path, *, z_kluczem: bool = True) -> Path:
    if z_kluczem:
        katalog = tmp_path / "sekrety" / NIP_FIRMY
        katalog.mkdir(parents=True)
        (katalog / "klucz-gus.txt").write_text(KLUCZ_FIKCYJNY + "\n", encoding="utf-8")
    config = tmp_path / "config.toml"
    config.write_text(
        f'[firma]\nnip = "{NIP_FIRMY}"\n\n[sekrety]\nzrodlo = "dpapi"\nkatalog = "sekrety"\n',
        encoding="utf-8",
    )
    return config


def _koperta(cialo: str) -> str:
    return f'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body>{cialo}</s:Body></s:Envelope>'


def _zaloguj(sid: str = SID) -> str:
    return _koperta(f'<ZalogujResponse xmlns="{NS}"><ZalogujResult>{sid}</ZalogujResult></ZalogujResponse>')


def _wyloguj() -> str:
    return _koperta(f'<WylogujResponse xmlns="{NS}"><WylogujResult>true</WylogujResult></WylogujResponse>')


def _raport(*wiersze: Mapping[str, str]) -> str:
    dane = "".join(
        "<dane>" + "".join(f"<{pole}>{escape(wartosc)}</{pole}>" for pole, wartosc in wiersz.items()) + "</dane>"
        for wiersz in wiersze
    )
    return f"<root>{dane}</root>"


def _szukaj(raport: str) -> str:
    return _koperta(
        f'<DaneSzukajPodmiotyResponse xmlns="{NS}"><DaneSzukajPodmiotyResult>{escape(raport)}'
        "</DaneSzukajPodmiotyResult></DaneSzukajPodmiotyResponse>"
    )


def _mtom(koperta: str) -> str:
    return (
        "--uuid:1\r\n"
        'Content-Type: application/xop+xml; charset=utf-8; type="application/soap+xml"\r\n\r\n'
        f"{koperta}\r\n--uuid:1--\r\n"
    )


def _ok(tresc: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=tresc.encode("utf-8"), headers={"Content-Type": "application/soap+xml"})


def _udana(raport: str, *, mtom: bool = False) -> dict[str, httpx.Response | Exception]:
    """Trzy odpowiedzi udanego szukania. Z `mtom` każda idzie w kopercie MTOM."""

    def opakuj(koperta: str) -> httpx.Response:
        return _ok(_mtom(koperta) if mtom else koperta)

    return {
        "Zaloguj": opakuj(_zaloguj()),
        "DaneSzukajPodmioty": opakuj(_szukaj(raport)),
        "Wyloguj": opakuj(_wyloguj()),
    }


def _transport(odpowiedzi: dict[str, httpx.Response | Exception], zadania: list[httpx.Request]) -> httpx.MockTransport:
    """Fałszywa usługa BIR1: odpowiada wg `odpowiedzi` i zapamiętuje żądania. Brak akcji w słowniku to błąd testu."""

    def obsluz(zadanie: httpx.Request) -> httpx.Response:
        zadania.append(zadanie)
        gotowa = odpowiedzi[_akcja(zadanie)]
        if isinstance(gotowa, Exception):
            raise gotowa
        return gotowa

    return httpx.MockTransport(obsluz)


def _akcja(zadanie: httpx.Request) -> str:
    dopasowanie = re.search(r"/(Zaloguj|DaneSzukajPodmioty|Wyloguj)</wsa:Action>", zadanie.content.decode("utf-8"))
    assert dopasowanie is not None, "żądanie bez akcji BIR1"
    return dopasowanie.group(1)


def _szukaj_w_porcie(
    config: Path, odpowiedzi: dict[str, httpx.Response | Exception], zadania: list[httpx.Request],
    srodowisko: SrodowiskoRegon = SrodowiskoRegon.PRAWDZIWE,
) -> OdpowiedzRegon:
    return PortRegonBir(config, _transport(odpowiedzi, zadania)).szukaj_po_nip(NIP_KONTRAHENTA, srodowisko)


@pytest.mark.parametrize("mtom", [False, True], ids=["zwykly-xml", "mtom"])
def test_g07_odpowiedz_mtom_i_zwykly_xml_daja_ten_sam_wynik(tmp_path: Path, mtom: bool) -> None:
    zadania: list[httpx.Request] = []
    wynik = _szukaj_w_porcie(_config(tmp_path), _udana(_raport(FIRMA_WIERSZ), mtom=mtom), zadania)
    assert wynik == FIRMA


def test_g08_z_kilku_wpisow_wybrany_pierwszy_bez_daty_zakonczenia(tmp_path: Path) -> None:
    raport = _raport(
        {"Regon": "111111111", "Nazwa": "Stara Sp.", "DataZakonczeniaDzialalnosci": "2020-03-31"},
        {"Regon": "222222222", "Nazwa": "Nowa Sp."},
    )
    zadania: list[httpx.Request] = []
    wynik = _szukaj_w_porcie(_config(tmp_path), _udana(raport), zadania)
    assert wynik == OdpowiedzRegon(
        znaleziony=True, nazwa="Nowa Sp.", adres=None, regon="222222222", zakonczona=None
    )


def test_g08_gdy_wszystkie_zakonczone_wybrany_pierwszy_z_listy(tmp_path: Path) -> None:
    raport = _raport(
        {"Regon": "111111111", "Nazwa": "Pierwsza Sp.", "DataZakonczeniaDzialalnosci": "2020-03-31"},
        {"Regon": "222222222", "Nazwa": "Druga Sp.", "DataZakonczeniaDzialalnosci": "2021-05-31"},
    )
    zadania: list[httpx.Request] = []
    wynik = _szukaj_w_porcie(_config(tmp_path), _udana(raport), zadania)
    assert wynik.nazwa == "Pierwsza Sp."
    assert wynik.zakonczona == date(2020, 3, 31)


@pytest.mark.parametrize(
    "wyloguj",
    [_ok("<blad/>", 500), httpx.ConnectError("brak sieci")],
    ids=["status-500", "brak-polaczenia"],
)
def test_g09_blad_wyloguj_nie_zmienia_wyniku(tmp_path: Path, wyloguj: httpx.Response | Exception) -> None:
    odpowiedzi = _udana(_raport(FIRMA_WIERSZ))
    odpowiedzi["Wyloguj"] = wyloguj
    zadania: list[httpx.Request] = []
    assert _szukaj_w_porcie(_config(tmp_path), odpowiedzi, zadania) == FIRMA
    assert [_akcja(z) for z in zadania] == ["Zaloguj", "DaneSzukajPodmioty", "Wyloguj"]


def test_g05_brak_klucza_nie_laczy_sie_z_siecia(tmp_path: Path) -> None:
    zadania: list[httpx.Request] = []
    with pytest.raises(Odmowa) as blad:
        _szukaj_w_porcie(_config(tmp_path, z_kluczem=False), {}, zadania)
    assert blad.value.kod == "rdzen.gus_brak_klucza"
    assert zadania == []


def test_g05_odrzucony_klucz_gdy_zaloguj_oddaje_pusty_identyfikator(tmp_path: Path) -> None:
    odrzucony = _koperta(f'<ZalogujResponse xmlns="{NS}"><ZalogujResult></ZalogujResult></ZalogujResponse>')
    zadania: list[httpx.Request] = []
    with pytest.raises(Odmowa) as blad:
        _szukaj_w_porcie(_config(tmp_path), {"Zaloguj": _ok(odrzucony)}, zadania)
    assert blad.value.kod == "rdzen.gus_zly_klucz"


@pytest.mark.parametrize(
    "zaloguj",
    [httpx.ConnectError("brak sieci"), _ok("<html>przerwa</html>", 503)],
    ids=["brak-polaczenia", "status-503"],
)
def test_g05_usluga_niedostepna_to_brak_polaczenia(tmp_path: Path, zaloguj: httpx.Response | Exception) -> None:
    zadania: list[httpx.Request] = []
    with pytest.raises(Odmowa) as blad:
        _szukaj_w_porcie(_config(tmp_path), {"Zaloguj": zaloguj}, zadania)
    assert blad.value.kod == "rdzen.gus_brak_polaczenia"


def test_g05_kod_bledu_7_to_zla_odpowiedz(tmp_path: Path) -> None:
    zadania: list[httpx.Request] = []
    with pytest.raises(Odmowa) as blad:
        _szukaj_w_porcie(_config(tmp_path), _udana(_raport({"ErrorCode": "7", "ErrorMessagePl": "Błąd"})), zadania)
    assert blad.value.kod == "rdzen.gus_zla_odpowiedz"


def test_g05_odpowiedz_bez_koperty_to_zla_odpowiedz(tmp_path: Path) -> None:
    zadania: list[httpx.Request] = []
    with pytest.raises(Odmowa) as blad:
        _szukaj_w_porcie(_config(tmp_path), {"Zaloguj": _ok("<html>coś innego</html>")}, zadania)
    assert blad.value.kod == "rdzen.gus_zla_odpowiedz"


@pytest.mark.parametrize(
    "raport",
    ["", _raport({"ErrorCode": "4"})],
    ids=["pusty-wynik", "kod-4"],
)
def test_g05_brak_podmiotu_daje_znaleziony_false(tmp_path: Path, raport: str) -> None:
    zadania: list[httpx.Request] = []
    wynik = _szukaj_w_porcie(_config(tmp_path), _udana(raport), zadania)
    assert wynik == OdpowiedzRegon(znaleziony=False, nazwa=None, adres=None, regon=None, zakonczona=None)


def test_zakonczona_zamienia_date_z_rejestru(tmp_path: Path) -> None:
    raport = _raport({"Regon": "123456785", "Nazwa": "Gamma", "DataZakonczeniaDzialalnosci": "2026-03-31"})
    zadania: list[httpx.Request] = []
    wynik = _szukaj_w_porcie(_config(tmp_path), _udana(raport), zadania)
    assert wynik.zakonczona == date(2026, 3, 31)


def test_protokol_nip_w_elemencie_sid_i_klucz_w_zaloguj(tmp_path: Path) -> None:
    zadania: list[httpx.Request] = []
    _szukaj_w_porcie(_config(tmp_path), _udana(_raport(FIRMA_WIERSZ)), zadania)
    akcje = [_akcja(zadanie) for zadanie in zadania]
    assert akcje == ["Zaloguj", "DaneSzukajPodmioty", "Wyloguj"]
    assert KLUCZ_FIKCYJNY in zadania[0].content.decode("utf-8")
    assert zadania[1].headers["sid"] == SID
    assert f"<dat:Nip>{NIP_KONTRAHENTA}</dat:Nip>" in zadania[1].content.decode("utf-8")
    assert zadania[2].headers["sid"] == SID


def test_probne_bierze_klucz_publiczny_i_nie_czyta_sekretow(tmp_path: Path) -> None:
    zadania: list[httpx.Request] = []
    wynik = _szukaj_w_porcie(
        _config(tmp_path, z_kluczem=False), _udana(_raport(FIRMA_WIERSZ)), zadania, SrodowiskoRegon.PROBNE
    )
    assert wynik == FIRMA
    assert zadania[0].url.host == "wyszukiwarkaregontest.stat.gov.pl"
    assert KLUCZ_PROBNY in zadania[0].content.decode("utf-8")


def test_g10_klucz_nie_trafia_do_logu_ani_do_wyniku(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    zadania: list[httpx.Request] = []
    wynik = _szukaj_w_porcie(_config(tmp_path), _udana(_raport(FIRMA_WIERSZ)), zadania)
    assert KLUCZ_FIKCYJNY not in caplog.text
    assert KLUCZ_FIKCYJNY not in repr(wynik)


def test_g10_klucz_nie_trafia_do_komunikatu_odmowy(tmp_path: Path) -> None:
    zadania: list[httpx.Request] = []
    with pytest.raises(Odmowa) as blad:
        _szukaj_w_porcie(_config(tmp_path), {"Zaloguj": httpx.ConnectError("brak sieci")}, zadania)
    assert KLUCZ_FIKCYJNY not in str(blad.value)
    assert KLUCZ_FIKCYJNY not in blad.value.co_dalej
