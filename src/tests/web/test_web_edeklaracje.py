"""Bramka TESTOWA e-Deklaracji na stronie, karta
„Roczne” ekranu Podatki.

Strona nie ma sieci, więc wysyłkę i status zleca kolejce, a worker
(`petla.obsluz_jedno`) woła ten sam adapter co okno i `edeklaracje
wyslij|status`. Bramka jest atrapą (`httpx.MockTransport`), nigdy siecią.
Kwota autoryzująca nie ma pola na stronie: worker czyta ją z
`config.toml [jpk] kwota_przychodu_{rok}`,
więc nie ma jej w żądaniu, wierszu kolejki, dzienniku ani odpowiedzi.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime

import httpx
import pytest

from eliczydlo.bledy import KolejkaError
from eliczydlo.edeklaracje import bramka
from eliczydlo.uslugi import kolejka
from eliczydlo.web.podsumowania_zadan import NIE_JEST_ZLOZENIEM
from eliczydlo.web.trasy.podatki import KWOTA_Z_KONFIGURACJI
from eliczydlo.worker import petla
from tests.conftest import NIP_TESTOWY
from tests.test_edeklaracje_bramka import _KWOTA, Atrapa
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.narzedzia_html import tekst_widoczny
from tests.web.pomocnicze_miesiaca import TOKEN, kontekst, wiersze

_REF = "30bf81ef75d875aed1eaef91a00e38ab"
_NS_BRAMKA = "https://bramka.e-deklaracje.mf.gov.pl/xsd"
_UPO = '<?xml version="1.0" encoding="UTF-8"?><Potwierdzenie><Przyjeto>true</Przyjeto></Potwierdzenie>'
_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Deklaracja xmlns="http://crd.gov.pl/wzor/2026/09/17/14379/">'
    f"<Podmiot1><NIP>{NIP_TESTOWY}</NIP></Podmiot1></Deklaracja>"
).encode()


def _odpowiedz_upo(status: int, opis: str, upo: str | None) -> httpx.Response:
    elementy = f"<ns:upo><![CDATA[{upo}]]></ns:upo>" if upo else ""
    elementy += f"<ns:status>{status}</ns:status><ns:statusOpis>{opis}</ns:statusOpis>"
    tresc = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/">'
        f'<soapenv:Body><ns:requestUPOResponse xmlns:ns="{_NS_BRAMKA}">{elementy}'
        "</ns:requestUPOResponse></soapenv:Body></soapenv:Envelope>"
    )
    return httpx.Response(200, content=tresc.encode(), headers={"Content-Type": "text/xml"})


@pytest.fixture
def plik_zeznania(ustawienia):
    katalog = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje"
    katalog.mkdir(parents=True, exist_ok=True)
    plik = katalog / "PIT-36L_2026.xml"
    plik.write_bytes(_XML)
    # Własne wydruki w tym katalogu nie są plikami zeznania do wyboru.
    (katalog / "2026-pit36l.md").write_bytes(b"# wydruk")
    return plik


def _podstaw_bramke(monkeypatch, obsluz) -> None:
    """Worker dostaje atrapę bramki zamiast sieci (klient strony w testach
    to podklasa zdefiniowana wcześniej, więc podmiana jej nie dotyka)."""
    prawdziwy = httpx.Client
    monkeypatch.setattr(bramka.httpx, "Client", lambda **_kw: prawdziwy(transport=httpx.MockTransport(obsluz)))


def _tylko_status(monkeypatch, odpowiedz: httpx.Response) -> list[httpx.Request]:
    zadania: list[httpx.Request] = []

    def obsluz(request: httpx.Request) -> httpx.Response:
        zadania.append(request)
        assert "requestUPO" in request.headers["SOAPAction"]
        return odpowiedz

    _podstaw_bramke(monkeypatch, obsluz)
    return zadania


def _kwota_w_configu(ustawienia, wartosc: str = _KWOTA) -> int:
    """Kwota autoryzująca w config.toml serwera; zwraca rok, którego dotyczy
    (rok składania minus 2, jak liczy adapter)."""
    rok = bramka.rok_kwoty_autoryzujacej(datetime.now().year)
    ustawienia.cfg.dane_surowe.setdefault("jpk", {})[f"kwota_przychodu_{rok}"] = wartosc
    return rok


def _zrzut_bazy(conn) -> str:
    """Wszystkie wiersze wszystkich tabel jednym napisem (do szukania śladów)."""
    tabele = [w[0] for w in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return " ".join(str(w) for t in tabele for w in conn.execute(f'SELECT * FROM "{t}"'))


def _status(klient, csrf, **zmiany):
    dane = {"csrf": csrf, "token_operacji": TOKEN, "rok": "2026", "plik": "PIT-36L_2026.xml", "numer": _REF}
    return klient.post("/podatki/edeklaracje/status", data={**dane, **zmiany})


def _wyslij(klient, csrf, **zmiany):
    dane = {"csrf": csrf, "token_operacji": TOKEN, "rok": "2026", "plik": "PIT-36L_2026.xml"}
    return klient.post("/podatki/edeklaracje/wyslij", data={**dane, **zmiany})


def _token_zadania(odp) -> str:
    return odp.text.split("/zadania/")[1].split('"')[0]


def test_karta_roczne_pokazuje_pliki_i_srodowisko_testowe_bez_pola_kwoty(klient, csrf_sesji, plik_zeznania):
    odp = klient.get("/podatki?karta=roczne&rok=2026")
    assert odp.status_code == 200
    tekst = tekst_widoczny(odp.text)
    assert "Bramka e-Deklaracji: środowisko TESTOWE" in tekst
    assert NIE_JEST_ZLOZENIEM in tekst
    assert "PIT-36L_2026.xml" in tekst and "2026-pit36l.md" not in tekst
    assert 'action="/podatki/edeklaracje/wyslij"' in odp.text
    assert "kwota_przychodu" not in odp.text.replace("[jpk] kwota_przychodu_", "")
    assert 'type="password"' not in odp.text


def test_zdanie_o_kwocie_z_konfiguracji_podaje_rok_z_zegara_strony(klient, csrf_sesji, zegar, plik_zeznania):
    odp = klient.get("/podatki?karta=roczne&rok=2026")
    oczekiwane = KWOTA_Z_KONFIGURACJI.format(rok_kwoty=bramka.rok_kwoty_autoryzujacej(zegar().year))
    assert oczekiwane in tekst_widoczny(odp.text)
    assert _KWOTA not in odp.text


@pokrywa_mutacje("wyslij_zeznanie_testowo_edeklaracje_z_konfiguracji", "wyslij_zeznanie_testowo_edeklaracje")
def test_wysylka_ze_strony_kwota_z_configu_nie_trafia_do_kolejki_dziennika_ani_odpowiedzi(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, web_db, plik_zeznania, monkeypatch, caplog
):
    caplog.set_level(logging.DEBUG)
    _kwota_w_configu(ustawienia)
    odp = _wyslij(klient, csrf_sesji)
    assert odp.status_code == 200
    rodzaj, parametry, stan = wiersze(baza_ksiegowa, "SELECT rodzaj, parametry, stan FROM kolejka_zadan")[0]
    assert (rodzaj, stan) == ("edeklaracje_wyslij_test_z_konfiguracji", "oczekuje")
    assert json.loads(parametry) == {"sciezka_xml": str(plik_zeznania), "okres": "2026"}

    zadania_bramki = Atrapa((301, "w trakcie"), [(200, "pobierz UPO", _UPO)])
    _podstaw_bramke(monkeypatch, zadania_bramki)
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    wyslane = [z for z in zadania_bramki.zadania if "sendUnsignDocument" in z.headers["SOAPAction"]]
    assert len(wyslane) == 1
    wydane = list(plik_zeznania.parent.glob("PIT-36L_2026-UPO-test-*.xml"))
    assert len(wydane) == 1 and wydane[0].read_bytes() == _UPO.encode()
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zlozenie") == [(0,)]

    stan_zadania = klient.get(f"/zadania/{_token_zadania(odp)}").text
    assert "Bramka testowa przyjęła dokument" in tekst_widoczny(stan_zadania)
    assert NIE_JEST_ZLOZENIEM in tekst_widoczny(stan_zadania)
    # Kwota nie ma śladu w bazie księgowej (wszystkie tabele), w `web.db`
    # (sesje, tokeny operacji), w logach serwera, odpowiedziach ani adresach.
    for miejsce in (
        _zrzut_bazy(baza_ksiegowa),
        _zrzut_bazy(web_db),
        caplog.text,
        odp.text,
        stan_zadania,
        str(odp.url),
    ):
        assert _KWOTA not in miejsce
    assert all(_KWOTA not in str(z.url) for z in zadania_bramki.zadania)


def test_worker_wysyla_bajty_o_skrocie_z_parametrow_a_przy_innym_odmawia_bez_polaczenia(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, plik_zeznania, monkeypatch
):
    """FC-1: `sha256` w parametrach zadania to `oczekiwany_sha256` usługi. Plik
    nadpisany po zleceniu nie jest wysyłany: odmowa tym samym zdaniem co 409,
    bez połączenia i bez śladu w dzienniku wysyłki."""
    _kwota_w_configu(ustawienia)
    sha = hashlib.sha256(plik_zeznania.read_bytes()).hexdigest()
    assert _wyslij(klient, csrf_sesji, sha256=sha).status_code == 200
    parametry = wiersze(baza_ksiegowa, "SELECT parametry FROM kolejka_zadan")[0][0]
    assert json.loads(parametry) == {"sciezka_xml": str(plik_zeznania), "okres": "2026", "sha256": sha}

    plik_zeznania.write_bytes(_XML + b"\n")
    atrapa = Atrapa((301, "x"), [(200, "x", _UPO)])
    _podstaw_bramke(monkeypatch, atrapa)
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)

    assert zadanie is not None and zadanie.stan == "blad", zadanie
    assert "zmienił się od wygenerowania" in json.dumps(zadanie.wynik, ensure_ascii=False)
    assert atrapa.zadania == []
    assert wiersze(
        baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja LIKE 'edeklaracje_%'"
    ) == [(0,)]


def test_worker_z_dobrym_skrotem_wysyla_ten_plik(klient, csrf_sesji, ustawienia, baza_ksiegowa, plik_zeznania, monkeypatch):
    _kwota_w_configu(ustawienia)
    sha = hashlib.sha256(plik_zeznania.read_bytes()).hexdigest()
    assert _wyslij(klient, csrf_sesji, sha256=sha).status_code == 200
    atrapa = Atrapa((301, "w trakcie"), [(200, "pobierz UPO", _UPO)])
    _podstaw_bramke(monkeypatch, atrapa)

    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)

    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    assert len([z for z in atrapa.zadania if "sendUnsignDocument" in z.headers["SOAPAction"]]) == 1


def test_brak_klucza_kwoty_w_configu_zatrzymuje_zadanie_z_nazwa_klucza_bez_polaczenia(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, plik_zeznania, monkeypatch
):
    rok = bramka.rok_kwoty_autoryzujacej(datetime.now().year)
    ustawienia.cfg.dane_surowe.setdefault("jpk", {}).pop(f"kwota_przychodu_{rok}", None)
    _wyslij(klient, csrf_sesji)

    atrapa = Atrapa((301, "x"), [(200, "x", _UPO)])
    _podstaw_bramke(monkeypatch, atrapa)
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "blad", zadanie
    assert f"kwota_przychodu_{rok}" in json.dumps(zadanie.wynik, ensure_ascii=False)
    assert atrapa.zadania == []
    assert wiersze(
        baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja LIKE 'edeklaracje_%'"
    ) == [(0,)]


@pokrywa_mutacje("zapisz_plik_zeznania_z_bajtow")
def test_plik_xml_z_przegladarki_laduje_w_katalogu_deklaracji_i_na_liscie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    def wgraj(nazwa: str, tresc: bytes, token: str):
        return klient.post(
            "/podatki/edeklaracje/plik",
            data={"csrf": csrf_sesji, "token_operacji": token, "rok": "2026"},
            files={"plik": (nazwa, tresc, "application/xml")},
        )

    odp = wgraj("Moje-PIT.xml", _XML, TOKEN)
    assert odp.status_code == 200 and "zapisany w katalogu deklaracji 2026" in tekst_widoczny(odp.text)
    katalog = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje"
    assert (katalog / "Moje-PIT.xml").read_bytes() == _XML
    assert "Moje-PIT.xml" in tekst_widoczny(klient.get("/podatki?karta=roczne&rok=2026").text)
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zlozenie") == [(0,)]

    # Inna treść pod zajętą nazwą: odmowa, plik nietknięty.
    inny = wgraj("Moje-PIT.xml", b"<Deklaracja>inna</Deklaracja>", "token-drugi-0123456789abcdef")
    assert "jest już inny plik" in tekst_widoczny(inny.text)
    assert (katalog / "Moje-PIT.xml").read_bytes() == _XML
    # Nie XML i zły typ: odmowa bez pliku.
    nie_xml = wgraj("a.xml", b"MZ binarny", "token-trzeci-0123456789abcdef")
    assert "nie wygląda na plik XML" in tekst_widoczny(nie_xml.text)
    assert wgraj("a.exe", _XML, "token-czwarty-0123456789abcdef").status_code == 415
    assert not (katalog / "a.xml").exists() and not (katalog / "a.exe").exists()
    # Nazwa z katalogami zostaje sprowadzona do samej nazwy w katalogu deklaracji.
    assert wgraj("../../../poza.xml", _XML, "token-piaty-0123456789abcdef").status_code == 200
    assert (katalog / "poza.xml").exists()
    assert not (ustawienia.cfg.sciezka("biezace").parent / "poza.xml").exists()


def test_wgrywanie_pliku_bez_roku_to_400_jak_wysylka_status_i_upo(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = klient.post(
        "/podatki/edeklaracje/plik",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN},
        files={"plik": ("Bez-roku.xml", _XML, "application/xml")},
    )
    assert odp.status_code == 400
    # Nic nie zapisano po cichu w katalogu bieżącego roku.
    assert not list(ustawienia.cfg.sciezka("biezace").glob("*/deklaracje/Bez-roku.xml"))


@pokrywa_mutacje("sprawdz_status_zeznania_testowo_edeklaracje")
def test_status_idzie_przez_kolejke_a_worker_zapisuje_upo_obok_pliku(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, plik_zeznania, monkeypatch
):
    odp = _status(klient, csrf_sesji)
    assert odp.status_code == 200
    zadania = wiersze(baza_ksiegowa, "SELECT rodzaj, parametry, stan FROM kolejka_zadan")
    assert len(zadania) == 1
    rodzaj, parametry, stan = zadania[0]
    assert (rodzaj, stan) == ("edeklaracje_status_test", "oczekuje")
    assert json.loads(parametry) == {"ref_id": _REF, "sciezka_xml": str(plik_zeznania), "okres": "2026"}

    zadania_bramki = _tylko_status(monkeypatch, _odpowiedz_upo(200, "pobierz UPO", _UPO))
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    assert len(zadania_bramki) == 1
    upo = plik_zeznania.with_name(f"PIT-36L_2026-UPO-test-{_REF}.xml")
    assert upo.read_bytes() == _UPO.encode()
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zlozenie") == [(0,)]

    tekst = tekst_widoczny(klient.get(f"/zadania/{_token_zadania(odp)}").text)
    assert f"Bramka testowa przyjęła dokument (numer referencyjny {_REF})" in tekst
    assert NIE_JEST_ZLOZENIEM in tekst

    pobrane = klient.post(
        "/podatki/edeklaracje/upo",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2026", "plik": "PIT-36L_2026.xml"},
    )
    assert pobrane.status_code == 200 and pobrane.content == _UPO.encode()


def test_odrzucenie_przez_bramke_pokazuje_kod_i_opis_bez_upo(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, plik_zeznania, monkeypatch
):
    odp = _status(klient, csrf_sesji)
    _tylko_status(monkeypatch, _odpowiedz_upo(412, "Niezgodność danych autoryzujących", None))
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    assert not list(plik_zeznania.parent.glob("PIT-36L_2026-UPO-*.xml"))
    tekst = tekst_widoczny(klient.get(f"/zadania/{_token_zadania(odp)}").text)
    assert "Bramka testowa ODRZUCIŁA dokument: kod 412 — Niezgodność danych autoryzujących." in tekst
    assert NIE_JEST_ZLOZENIEM in tekst
    pobrane = klient.post(
        "/podatki/edeklaracje/upo",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2026", "plik": "PIT-36L_2026.xml"},
    )
    assert pobrane.status_code == 404


def test_status_zakonczony_oddaje_nowy_token_pola(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, plik_zeznania, monkeypatch
):
    """Kolejka oddaje to samo zadanie dla tego samego tokenu i numeru. Odpowiedź POST zleca zadanie w toku i niesie
    adres odpytania z `odnow=tok-edeklaracje-status` w `hx-get`. Test nie dopisuje tego adresu sam: odpytuje
    dokładnie ten adres z odpowiedzi. Po zakończonym sprawdzeniu odpowiedź z tego adresu oddaje nowy token pola
    formularza, więc kolejne sprawdzenie tego numeru zleca nowe zadanie.
    Bez poprawki odpowiedź POST nie ma `odnow` w `hx-get`, a token zostaje ten sam."""
    odp = _status(klient, csrf_sesji)
    adres = re.search(r'hx-get="(/zadania/[^"]+)"', odp.text)
    assert adres is not None and adres.group(1).endswith("?odnow=tok-edeklaracje-status"), odp.text

    strona = klient.get("/podatki?karta=roczne&rok=2026")
    assert 'id="tok-edeklaracje-status"' in strona.text

    _tylko_status(monkeypatch, _odpowiedz_upo(200, "pobierz UPO", _UPO))
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie

    tekst = klient.get(adres.group(1)).text
    assert 'id="tok-edeklaracje-status"' in tekst
    assert TOKEN not in tekst


def test_dokument_w_toku_podaje_numer_do_ponownego_sprawdzenia(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, plik_zeznania, monkeypatch
):
    odp = _status(klient, csrf_sesji)
    _tylko_status(monkeypatch, _odpowiedz_upo(301, "w trakcie", None))
    petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    tekst = tekst_widoczny(klient.get(f"/zadania/{_token_zadania(odp)}").text)
    assert "Dokument jest jeszcze przetwarzany: kod 301 — w trakcie." in tekst
    assert f"Numer referencyjny: {_REF}." in tekst


_ZLE_WEJSCIE_WSPOLNE = [
    ({"plik": "../../config.toml"}, 404),
    ({"plik": "nie-ma.xml"}, 404),
    ({"plik": "2026-pit36l.md"}, 404),
    ({"rok": ""}, 400),
    ({"token_operacji": ""}, 400),
]


@pytest.mark.parametrize(
    ("zmiany", "kod"),
    [
        *_ZLE_WEJSCIE_WSPOLNE,
        ({"numer": ""}, 400),
        ({"numer": "abc;rm"}, 400),
        # `str.isalnum` przepuszcza litery spoza ASCII; numer ma być [A-Za-z0-9].
        ({"numer": "abcł123"}, 400),
        ({"numer": "ab١٢٣"}, 400),
        ({"numer": "a" * 65}, 400),
    ],
)
def test_zle_wejscie_statusu_odmowa_bez_zadania(klient, csrf_sesji, baza_ksiegowa, plik_zeznania, zmiany, kod):
    assert _status(klient, csrf_sesji, **zmiany).status_code == kod
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan") == [(0,)]


@pytest.mark.parametrize(("zmiany", "kod"), _ZLE_WEJSCIE_WSPOLNE)
def test_zle_wejscie_wysylki_odmowa_bez_zadania(klient, csrf_sesji, baza_ksiegowa, plik_zeznania, zmiany, kod):
    assert _wyslij(klient, csrf_sesji, **zmiany).status_code == kod
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan") == [(0,)]


def test_kolejka_odmawia_wysylki_z_kwota_w_parametrach_przed_zapisem(baza_ksiegowa, plik_zeznania):
    """Rodzaj z kwotą w parametrach jest w kolejce tylko po to, żeby `zlec`
    go odrzucił, zanim cokolwiek zapisze; strona używa rodzaju `..._z_konfiguracji`."""
    przed = wiersze(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    for parametry in (
        {"sciezka_xml": str(plik_zeznania), "okres": "2026"},
        {"sciezka_xml": str(plik_zeznania), "kwota_przychodu": _KWOTA},
    ):
        with pytest.raises(KolejkaError, match="dane autoryzujące"):
            kolejka.zlec(baza_ksiegowa, TOKEN, "edeklaracje_wyslij_test", parametry, kontekst=kontekst())
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan") == [(0,)]
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") == przed
    with pytest.raises(KolejkaError, match="kwota_przychodu"):
        kolejka.zlec(
            baza_ksiegowa,
            TOKEN,
            "edeklaracje_wyslij_test_z_konfiguracji",
            {"sciezka_xml": str(plik_zeznania), "kwota_przychodu": _KWOTA},
            kontekst=kontekst(),
        )


def _nowy_token_z_odpowiedzi(tekst: str, pole: str) -> str:
    """Token z fragmentu `hx-swap-oob`, który odnawia ukryte pole `token_operacji` formularza."""
    znacznik = f'id="{pole}" name="token_operacji" value="'
    assert znacznik in tekst, tekst[-300:]
    return tekst.split(znacznik)[1].split('"')[0]


def test_zakonczony_status_odnawia_token_formularza(klient, csrf_sesji, ustawienia, baza_ksiegowa, plik_zeznania, monkeypatch):
    """Po zakończonym sprawdzeniu drugie sprawdzenie z tym samym tokenem dostaje nowy token w odpowiedzi.
    Bez niego kolejka oddaje stary, zakończony wynik zadania (ten sam token, rodzaj i parametry)."""
    _status(klient, csrf_sesji)
    _tylko_status(monkeypatch, _odpowiedz_upo(301, "w trakcie", None))
    petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)

    odp = _status(klient, csrf_sesji)

    assert odp.status_code == 200
    assert _nowy_token_z_odpowiedzi(odp.text, "tok-edeklaracje-status") != TOKEN


def test_zakonczona_wysylka_odnawia_token_formularza(klient, csrf_sesji, ustawienia, baza_ksiegowa, plik_zeznania, monkeypatch):
    """Po zakończonej wysyłce formularz dostaje nowy token, więc kolejne wysłanie (inny plik) nie trafia
    w konflikt tokenu z poprzednim zadaniem."""
    _kwota_w_configu(ustawienia)
    _podstaw_bramke(monkeypatch, Atrapa((301, "w trakcie"), [(200, "pobierz UPO", _UPO)]))
    _wyslij(klient, csrf_sesji)
    petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)

    odp = _wyslij(klient, csrf_sesji)

    assert odp.status_code == 200
    assert _nowy_token_z_odpowiedzi(odp.text, "tok-wysylka") != TOKEN


@pytest.mark.parametrize(
    ("pola", "fragment"),
    [
        ({"blad_zadania": True, "status": 101, "status_opis": "Błąd serwera"}, "to nie jest odrzucenie dokumentu"),
        ({"upo_niedostepne": True, "status": 200, "status_opis": "bez UPO"}, "UPO jeszcze niedostępne"),
        ({"status": 300, "status_opis": "Wielokrotne wybory"}, "którego program nie obsługuje"),
        ({"przyjete": True, "status": 200, "blad_zapisu_upo": "brak miejsca"}, "pliku UPO nie zapisano: brak miejsca"),
    ],
)
def test_strona_opisuje_stan_bramki_tak_jak_okno_a_nie_dokument_w_toku(pola, fragment):
    from eliczydlo.uslugi.edeklaracje import WynikWyslania
    from eliczydlo.web.podsumowania_zadan import podsumuj

    baza = {
        "srodowisko": "test", "ref_id": _REF, "status": 0, "status_opis": "", "przyjete": False,
        "odrzucone": False, "sciezka_upo": None, "odnotowano_zlozenie": False, **pola,
    }
    wynik = petla._do_json(WynikWyslania(**baza))
    linie = podsumuj("edeklaracje_status_test", {"wynik": wynik})

    assert any(fragment in linia for linia in linie)
    assert not any("jeszcze przetwarzany" in linia for linia in linie)
    assert linie[-1] == NIE_JEST_ZLOZENIEM


def test_po_zakonczonej_wysylce_formularz_dostaje_nowy_token(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, plik_zeznania, monkeypatch
):
    """C231#5: zakończone zlecenie niesie w stanie zadania nowy `tok-wysylka` (hx-swap-oob), więc drugie
    zlecenie z tym formularzem (inny skrót pliku) jest nowym zadaniem. Przed poprawką token zostawał stary i kolejka
    odmawiała 409 z opisem zadania pierwszego. Oczekiwane: nowy token różny od TOKEN, drugi wiersz kolejki, status 200."""
    _kwota_w_configu(ustawienia)
    assert _wyslij(klient, csrf_sesji).status_code == 200
    _podstaw_bramke(monkeypatch, Atrapa((301, "w trakcie"), [(200, "pobierz UPO", _UPO)]))
    assert petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa).stan == "zakonczone"

    stan = klient.get(f"/zadania/{TOKEN}?odnow=tok-wysylka").text
    nowy = stan.split('id="tok-wysylka" name="token_operacji" value="')[1].split('"')[0]
    assert nowy != TOKEN

    sha = hashlib.sha256(plik_zeznania.read_bytes()).hexdigest()
    assert _wyslij(klient, csrf_sesji, token_operacji=nowy, sha256=sha).status_code == 200
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan") == [(2,)]


def test_wgranie_pliku_odnawia_token_i_drugi_plik_sie_zapisuje(klient, csrf_sesji, ustawienia):
    """C231#5: wgranie to operacja lokalna z jednorazowym tokenem. Bez nowego tokenu drugi plik z tym
    formularzem dostaje powtórkę wyniku pierwszego i nie zostaje zapisany. Odpowiedź niesie `tok-wgranie`
    z nowym tokenem, więc drugi plik ma w katalogu deklaracji 2026 swoją nazwę."""

    def wgraj(nazwa: str, token: str):
        return klient.post(
            "/podatki/edeklaracje/plik",
            data={"csrf": csrf_sesji, "token_operacji": token, "rok": "2026"},
            files={"plik": (nazwa, _XML, "application/xml")},
        )

    odp = wgraj("Pierwszy-2026.xml", TOKEN)
    assert odp.status_code == 200
    nowy = odp.text.split('id="tok-wgranie" name="token_operacji" value="')[1].split('"')[0]
    assert nowy != TOKEN
    assert wgraj("Drugi-2026.xml", nowy).status_code == 200
    katalog = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje"
    assert (katalog / "Drugi-2026.xml").read_bytes() == _XML
