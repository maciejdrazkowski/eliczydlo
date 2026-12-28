"""Testy `jpk.bramka` — klient usługi e-Dokumenty MF (JPK).

Cały przepływ biegnie na atrapie transportu (`httpx.MockTransport`) według
kontraktu potwierdzonego swaggerem środowiska testowego MF 5.8.0 i przykładami
integratorów: InitUploadSigned -> Put Blob -> FinishUpload -> Status (kody
w JSON, także przy HTTP 400). Odmowy (środowisko, forma prawna, kwota) stają
PRZED pierwszym żądaniem — atrapa wysadza test, gdyby cokolwiek poleciało.
Kryterium twarde: brak wymaganej konfiguracji NIE przechodzi cicho jako
zero/domyślne, tylko podnosi czytelny `KonfiguracjaError`."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from xml.etree import ElementTree as ET

import httpx
import pytest

from eliczydlo.bledy import KonfiguracjaError, VatJpkError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import bramka, metadane, szyfrowanie
from eliczydlo.uslugi import jpk as uslugi_jpk
from tests.conftest import oznacz_podmiot

_BASE_URL = "https://mock-bramka.test"
_REF = "REF-JPK-0001"
_UPO_XML = b"<UPO>potwierdzenie-testowe</UPO>"

#: Rok składania przypięty w testach. Bez tego `bramka` bierze `date.today()`,
#: a kwota za N-2 wymaga wtedy `kwota_przychodu_{rok-2}` w configu testu.
_ROK_SKLADANIA = 2026
#: Dzień, w którym certyfikat MF (`mf-test.pem`, notAfter 7.07.2027) jest ważny.
#: Bez przypięcia testy przepływu padłyby od 8.07.2027.
_DZIS_TESTU = date(2026, 12, 22)

#: Minimalny plik JPK: nagłówek `KodFormularza` to jedyne, co klient czyta
#: z deklaracji (FormCode metadanych), reszta idzie szyfrogramem.
_XML_JPK = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n'
    b'<JPK><KodFormularza kodSystemowy="JPK_V7M (3)" wersjaSchemy="1-0E">'
    b"JPK_VAT</KodFormularza></JPK>"
)


def _cfg(tmp_path: Path, *, forma_prawna: str = "jdg", jpk: dict | None = None) -> Konfiguracja:
    dane_jpk: dict = {
        "kwota_przychodu_2024": "24500.00",
        "kwota_przychodu_2025": "26000.00",
    }
    if jpk is not None:
        dane_jpk.update(jpk)
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {
                "nip": "1122003017",
                "nazwa": "kowalski.example Jan Kowalski",
                "forma_prawna": forma_prawna,
            },
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Kowalski",
                "data_urodzenia": "1990-01-01",
            },
            "sciezki": {},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety")},
            "jpk": dane_jpk,
        },
    )


def _odpowiedz_init(paczka_md5: str | None = None) -> httpx.Response:
    naglowki = [
        {"Key": "x-ms-blob-type", "Value": "BlockBlob"},
    ]
    if paczka_md5 is not None:
        naglowki.append({"Key": "Content-MD5", "Value": paczka_md5})
    return httpx.Response(
        200,
        json={
            "ReferenceNumber": _REF,
            "RequestId": "REQ-1",
            "RequestToUploadFileList": [
                {
                    "BlobName": f"blob-{_REF}",
                    "FileName": "jpk1.zip",
                    "Url": f"https://magazyn.test/{_REF}/jpk1.zip",
                    "Method": "PUT",
                    "HeaderList": naglowki,
                }
            ],
        },
    )


class AtrapaBramki:
    """Skryptowana bramka: kolejka odpowiedzi Status + stałe odpowiedzi
    pozostałych kroków. Każde żądanie zapisane do `wywolania` (metoda, URL,
    treść, nagłówki); ostatnia odpowiedź Status powtarza się, żeby budżet
    pollingu dało się wyczerpać bez liczenia dokładnej liczby odpowiedzi."""

    def __init__(
        self,
        *,
        init: httpx.Response | None = None,
        put: httpx.Response | None = None,
        finish: httpx.Response | None = None,
        statusy: list[httpx.Response] | None = None,
    ) -> None:
        self.init = init
        self.put = put
        self.finish = finish
        self.statusy: list[httpx.Response] = statusy or []
        # Nagłówki jako `httpx.Headers` (wyszukiwanie bez rozróżnienia
        # wielkości liter — tak czyta je prawdziwy klient).
        self.wywolania: list[tuple[str, str, bytes, httpx.Headers]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.wywolania.append((request.method, str(request.url), request.read(), request.headers))
        sciezka = request.url.path
        if sciezka == "/api/Storage/InitUploadSigned":
            if self.init is not None:
                return self.init
            # Prawdziwa bramka odsyła w HeaderList Content-MD5 części,
            # którą metadane deklarują; atrapa czyta go z żądania, żeby
            # test mógł porównać nagłówek PUT z deklaracją InitUpload.
            from xml.etree import ElementTree as ET

            md5_deklarowany = ET.fromstring(request.read()).findtext(
                ".//{*}FileSignature/{*}HashValue"
            )
            return _odpowiedz_init(paczka_md5=md5_deklarowany)
        if sciezka == f"/{_REF}/jpk1.zip":
            return self.put if self.put is not None else httpx.Response(201)
        if sciezka == "/api/Storage/FinishUpload":
            return self.finish if self.finish is not None else httpx.Response(200, json={})
        if sciezka.startswith("/api/Storage/Status/"):
            if not self.statusy:
                raise AssertionError("atrapa nie ma skryptowanej odpowiedzi Status")
            return self.statusy.pop(0) if len(self.statusy) > 1 else self.statusy[0]
        raise AssertionError(f"nieoczekiwane żądanie: {request.method} {request.url}")

    def klient(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))

    def metody_i_sciezki(self) -> list[tuple[str, str]]:
        return [(metoda, httpx.URL(url).path) for metoda, url, _, _ in self.wywolania]


def _podsluchaj_dane_autoryzujace(monkeypatch) -> list[tuple[int, object]]:
    """Zapisuje `(rok_skladania, dane)` z każdego wywołania bramki. AuthData jest
    szyfrowane kluczem AES, którego test nie zna, więc sprawdzana jest ta sama
    instancja DaneAutoryzujace, z której `init_upload_z_paczki` buduje AuthData."""
    zebrane: list[tuple[int, object]] = []
    oryginalna = metadane.dane_autoryzujace_z_konfiguracji

    def podsluch(cfg, rok_skladania):
        dane = oryginalna(cfg, rok_skladania)
        zebrane.append((rok_skladania, dane))
        return dane

    monkeypatch.setattr(metadane, "dane_autoryzujace_z_konfiguracji", podsluch)
    return zebrane


@pytest.fixture(autouse=True)
def _certyfikat_mf_w_waznosci(monkeypatch):
    """Przypina dzień sprawdzania ważności certyfikatu MF. Wygaśnięcie jest testowane
    osobno w `test_jpk_certyfikat_mf_waznosc.py` z jawną datą."""
    oryginalny = szyfrowanie.certyfikat_mf

    def z_przypietym_dniem(srodowisko, *, dzisiaj=None):
        return oryginalny(srodowisko, dzisiaj=dzisiaj or _DZIS_TESTU)

    monkeypatch.setattr(szyfrowanie, "certyfikat_mf", z_przypietym_dniem)


def _wyslij(tmp_path: Path, atrapa: AtrapaBramki, cfg: Konfiguracja | None = None, **kwargs):
    sciezka = tmp_path / "JPK_V7M_2026-08.xml"
    sciezka.write_bytes(_XML_JPK)
    kwargs.setdefault("rok_skladania", _ROK_SKLADANIA)
    with atrapa.klient() as client:
        return bramka.wyslij(
            _BASE_URL,
            _XML_JPK,
            cfg=cfg or _cfg(tmp_path),
            srodowisko=kwargs.pop("srodowisko", "test"),
            sciezka_xml=sciezka,
            client=client,
            odstep_pollingu_s=0.0,
            **kwargs,
        )


# --- pełny przepływ ----------------------------------------------------------


def test_przeplyw_init_upload_put_finish_status_daje_upo(tmp_path):
    atrapa = AtrapaBramki(
        statusy=[
            httpx.Response(200, json={"Code": 120, "Description": "Weryfikacja", "Details": "", "Upo": ""}),
            httpx.Response(200, json={"Code": 200, "Description": "Przyjęto", "Details": "", "Upo": _UPO_XML.decode()}),
        ]
    )

    wynik = _wyslij(tmp_path, atrapa)

    assert wynik.numer_referencyjny == _REF
    assert wynik.status_kod == 200
    assert wynik.status_opis == "Przyjęto"
    assert wynik.upo_ref is None  # ta usługa nie daje osobnego numeru UPO
    assert wynik.upo_xml == _UPO_XML
    assert wynik.przetworzone is True
    assert atrapa.metody_i_sciezki() == [
        ("POST", "/api/Storage/InitUploadSigned"),
        ("PUT", f"/{_REF}/jpk1.zip"),
        ("POST", "/api/Storage/FinishUpload"),
        ("GET", f"/api/Storage/Status/{_REF}"),
        ("GET", f"/api/Storage/Status/{_REF}"),
    ]


def test_init_upload_wysyla_metadane_z_kontraktu(tmp_path):
    atrapa = AtrapaBramki(
        statusy=[httpx.Response(200, json={"Code": 200, "Description": "", "Details": "", "Upo": _UPO_XML.decode()})]
    )

    _wyslij(tmp_path, atrapa)

    metoda, url, tresc, naglowki = atrapa.wywolania[0]
    from xml.etree import ElementTree as ET

    korzen = ET.fromstring(tresc)
    ns = "{http://e-dokumenty.mf.gov.pl}"
    assert naglowki["Content-Type"] == "application/xml"
    assert korzen.findtext(f"{ns}DocumentList/{ns}Document/{ns}FormCode") == "JPK_VAT"
    form_code = korzen.find(f"{ns}DocumentList/{ns}Document/{ns}FormCode")
    assert form_code.get("systemCode") == "JPK_V7M (3)"
    assert form_code.get("schemaVersion") == "1-0E"
    assert korzen.findtext(f"{ns}AuthData")  # dane autoryzujące idą w AuthData
    klucz_b64 = korzen.findtext(f"{ns}EncryptionKey")
    assert len(klucz_b64) == 344  # 256 bajtów szyfrogramu RSA w Base64


def test_put_blob_wysyla_szyfrogram_z_naglowkami_z_bramki(tmp_path):
    atrapa = AtrapaBramki(
        statusy=[httpx.Response(200, json={"Code": 200, "Description": "", "Details": "", "Upo": _UPO_XML.decode()})]
    )

    _wyslij(tmp_path, atrapa)

    _, _, tresc, naglowki = atrapa.wywolania[1]
    assert len(tresc) % 16 == 0  # zaszyfrowane archiwum, nie sam XML
    assert tresc != _XML_JPK
    assert naglowki["x-ms-blob-type"] == "BlockBlob"
    assert naglowki["Content-MD5"] == szyfrowanie.md5_b64(tresc)


def test_finish_upload_domknac_sesje_numerem_i_nazwa_bloba(tmp_path):
    atrapa = AtrapaBramki(
        statusy=[httpx.Response(200, json={"Code": 200, "Description": "", "Details": "", "Upo": _UPO_XML.decode()})]
    )

    _wyslij(tmp_path, atrapa)

    import json as modul_json

    _, _, tresc, _ = atrapa.wywolania[2]
    dane = modul_json.loads(tresc)
    assert dane == {"ReferenceNumber": _REF, "AzureBlobNameList": [f"blob-{_REF}"]}


def test_status_przetwarzanie_w_toku_potem_przyjecie(tmp_path):
    atrapa = AtrapaBramki(
        statusy=[
            httpx.Response(200, json={"Code": 100, "Description": "Przyjęto do przetwarzania", "Details": "", "Upo": ""}),
            httpx.Response(200, json={"Code": 200, "Description": "Przyjęto", "Details": "", "Upo": _UPO_XML.decode()}),
        ]
    )

    wynik = _wyslij(tmp_path, atrapa, proby_pollingu=5)

    assert wynik.status_kod == 200
    assert len(atrapa.metody_i_sciezki()) == 5  # 3 kroki + 2 odpytania Status


# --- odmowy urzędu po sesji --------------------------------------------------


def test_status_odmowa_urzedu_jest_bramka_jpk_error_z_opisem(tmp_path):
    atrapa = AtrapaBramki(
        statusy=[httpx.Response(200, json={"Code": 400, "Description": "Błąd walidacji", "Details": "P_14", "Upo": ""})]
    )

    with pytest.raises(VatJpkError, match="400") as blad:
        _wyslij(tmp_path, atrapa)

    assert "Błąd walidacji" in str(blad.value)
    assert "P_14" in str(blad.value)
    assert blad.value.kod == "jpk.bramka.odrzucenie"


def test_status_nieznany_numer_300_nie_zamyka_proby(tmp_path):
    """Status 300 (nieprawidłowy numer referencyjny) dotyczy zapytania, nie decyzji o deklaracji
    (specyfikacja MF 5.2.0). Budżet prób, potem `TimeoutError` z numerem, nie `jpk.bramka.odrzucenie`,
    które zamkniełoby próbę. Oczekiwane: 3 kroki sesji + 3 pytania o Status = 6 żądań."""
    atrapa = AtrapaBramki(
        statusy=[httpx.Response(400, json={"Code": 300, "Description": "Nieprawidłowy numer referencyjny", "Details": "", "Upo": ""})]
    )

    with pytest.raises(TimeoutError, match=_REF) as blad:
        _wyslij(tmp_path, atrapa, proby_pollingu=3)

    assert "Status 300" in str(blad.value)
    assert len(atrapa.metody_i_sciezki()) == 6


def test_http_400_bez_kodu_w_json_to_odmowa_ostateczna(tmp_path):
    atrapa = AtrapaBramki(
        statusy=[httpx.Response(400, text="nie-JSON")],
    )

    with pytest.raises(VatJpkError, match="Status"):
        _wyslij(tmp_path, atrapa)
    assert len(atrapa.metody_i_sciezki()) == 4  # bez ponawiania


def test_wyczerpany_budzet_pollingu_to_timeout_z_numerem_referencyjnym(tmp_path):
    """Wynik NIEZNANY, nie odmowa: deklaracja może być wciąż przetwarzana,
    więc wyjątkiem jest `TimeoutError`, nie `VatJpkError` (kod `jpk.bramka`)."""
    atrapa = AtrapaBramki(
        statusy=[httpx.Response(200, json={"Code": 120, "Description": "Weryfikacja", "Details": "", "Upo": ""})]
    )

    with pytest.raises(TimeoutError, match=_REF):
        _wyslij(tmp_path, atrapa, proby_pollingu=3)

    assert not issubclass(TimeoutError, VatJpkError)


def test_odpowiedzi_5xx_z_bramki_trafaja_w_budzet_i_koncza_timeoutem(tmp_path):
    atrapa = AtrapaBramki(statusy=[httpx.Response(503, text="przeciążenie")])

    with pytest.raises(TimeoutError, match="czytelnego statusu"):
        _wyslij(tmp_path, atrapa, proby_pollingu=3)


# --- odmowy poszczególnych kroków --------------------------------------------


def test_init_upload_odrzucony_daje_bramka_jpk_error_z_kodem_i_requestid(tmp_path):
    atrapa = AtrapaBramki(
        init=httpx.Response(
            400,
            json={"Code": 20001, "Message": "Metadane odrzucone", "RequestId": "REQ-77"},
        )
    )

    with pytest.raises(VatJpkError) as blad:
        _wyslij(tmp_path, atrapa)

    komunikat = str(blad.value)
    assert "InitUpload" in komunikat and "Metadane odrzucone" in komunikat and "REQ-77" in komunikat
    assert atrapa.metody_i_sciezki() == [("POST", "/api/Storage/InitUploadSigned")]
    assert blad.value.kod == "jpk.bramka.odrzucenie"


def test_init_upload_bez_numeru_referencyjnego_to_odmowa_kontraktu(tmp_path):
    atrapa = AtrapaBramki(init=httpx.Response(200, json={"ReferenceNumber": "  "}))

    with pytest.raises(VatJpkError, match="ReferenceNumber"):
        _wyslij(tmp_path, atrapa)


def test_init_upload_bez_adresow_uploadu_to_odmowa_kontraktu(tmp_path):
    atrapa = AtrapaBramki(init=httpx.Response(200, json={"ReferenceNumber": _REF, "RequestToUploadFileList": []}))

    with pytest.raises(VatJpkError, match="RequestToUploadFileList"):
        _wyslij(tmp_path, atrapa)


@pytest.mark.parametrize(
    "odpowiedz",
    [httpx.Response(200, text="<html>strona proxy</html>"), httpx.Response(200, json=["nie", "obiekt"])],
)
def test_init_upload_2xx_bez_obiektu_json_to_nie_zgloszono(tmp_path, odpowiedz):
    """2xx bez obiektu JSON to odpowiedź spoza kontraktu: FinishUpload nie doszedł, więc kod to
    `nie_zgloszono`, a nie surowy wyjątek dekodowania ani `AttributeError` na liście."""
    atrapa = AtrapaBramki(init=odpowiedz)

    with pytest.raises(VatJpkError) as blad:
        _wyslij(tmp_path, atrapa)

    assert blad.value.kod == bramka.KOD_NIE_ZGLOSZONO


def test_wiecej_adresow_niz_zadeklarowanych_czesci_to_odmowa(tmp_path):
    odp = _odpowiedz_init()
    import json as modul_json

    dane = modul_json.loads(odp.read())
    dane["RequestToUploadFileList"].append(dict(dane["RequestToUploadFileList"][0], BlobName="blob-2"))
    atrapa = AtrapaBramki(init=httpx.Response(200, json=dane))

    with pytest.raises(VatJpkError, match="2 adresów"):
        _wyslij(tmp_path, atrapa)


def test_odrzucenie_czesci_na_magazynie_to_bramka_jpk_error(tmp_path):
    atrapa = AtrapaBramki(put=httpx.Response(500, text="magazyn padł"))

    with pytest.raises(VatJpkError, match="Put Blob"):
        _wyslij(tmp_path, atrapa)


def test_odrzucenie_finishupload_to_bramka_jpk_error(tmp_path):
    atrapa = AtrapaBramki(
        finish=httpx.Response(400, json={"Code": 30001, "Message": "Sesja zamknięta"})
    )

    with pytest.raises(VatJpkError, match="FinishUpload"):
        _wyslij(tmp_path, atrapa)


# --- odmowy PRZED siecią -----------------------------------------------------


def _atrapa_zakaz_ruchu() -> AtrapaBramki:
    atrapa = AtrapaBramki(statusy=[])
    oryginal = atrapa.handler

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"żądanie NIE powinno wyjść przy odmowie: {request.method} {request.url}")

    atrapa.handler = handler  # type: ignore[method-assign]
    atrapa.wywolania = []
    assert oryginal is not None
    return atrapa


def test_nieznane_srodowisko_odmowione_zanim_cokolwiek_wyjdzie(tmp_path):
    atrapa = _atrapa_zakaz_ruchu()

    with pytest.raises(KonfiguracjaError) as blad:
        _wyslij(tmp_path, atrapa, srodowisko="demo")

    assert "demo" in str(blad.value) and "test, prod" in str(blad.value)
    assert atrapa.wywolania == []


def test_spolka_na_danych_autoryzujacych_odmowiona_przed_siecia(tmp_path):
    """Spółka nie ma danych z PIT-u, a podpis kwalifikowany to planowana
    druga droga — odmowa nazywa formę prawną i drogę wyjścia, nie kwotę."""
    atrapa = _atrapa_zakaz_ruchu()
    cfg = _cfg(tmp_path, forma_prawna="sp_zoo")

    with pytest.raises(KonfiguracjaError) as blad:
        _wyslij(tmp_path, atrapa, cfg=cfg)

    komunikat = str(blad.value)
    assert "sp_zoo" in komunikat
    assert "podpis" in komunikat
    assert "kwota_przychodu" not in komunikat
    assert atrapa.wywolania == []


def test_brak_kwoty_za_rok_skladania_odmawia_przed_siecia(tmp_path):
    atrapa = _atrapa_zakaz_ruchu()
    cfg = _cfg(tmp_path, jpk={"kwota_przychodu_2024": ""})

    with pytest.raises(KonfiguracjaError, match="kwota_przychodu_2024"):
        _wyslij(tmp_path, atrapa, cfg=cfg, rok_skladania=2026)

    assert atrapa.wywolania == []


def test_tryb_autoryzacji_domyslny_to_dane_autoryzujace(tmp_path):
    atrapa = AtrapaBramki(
        statusy=[httpx.Response(200, json={"Code": 200, "Description": "", "Details": "", "Upo": _UPO_XML.decode()})]
    )
    sciezka = tmp_path / "JPK_V7M_2026-08.xml"
    sciezka.write_bytes(_XML_JPK)

    with atrapa.klient() as client:
        wynik = bramka.wyslij(
            _BASE_URL, _XML_JPK, cfg=_cfg(tmp_path), srodowisko="test",
            sciezka_xml=sciezka, client=client, odstep_pollingu_s=0.0,
            rok_skladania=_ROK_SKLADANIA,
        )

    assert wynik.przetworzone is True


def test_rok_skladania_wybiera_kwote_ze_znania_za_rok_minus_dwa(tmp_path, monkeypatch):
    """`rok_skladania` decyduje, z którego zeznania brana jest kwota (N-2).
    Ręcznie: 2027 - 2 = 2025, więc Kwota w AuthData to 26000.00 (kwota_przychodu_2025).
    Config ma też kwota_przychodu_2024 = 24500.00: gdyby bramka zignorowała rok
    i wzięła 2026 - 2 = 2024, asercje poniżej padną."""
    zebrane = _podsluchaj_dane_autoryzujace(monkeypatch)
    atrapa = AtrapaBramki(
        statusy=[httpx.Response(200, json={"Code": 200, "Description": "", "Details": "", "Upo": _UPO_XML.decode()})]
    )
    sciezka = tmp_path / "JPK_V7M_2027-08.xml"
    sciezka.write_bytes(_XML_JPK)

    with atrapa.klient() as client:
        wynik = bramka.wyslij(
            _BASE_URL, _XML_JPK, cfg=_cfg(tmp_path), srodowisko="test",
            sciezka_xml=sciezka, client=client, odstep_pollingu_s=0.0,
            rok_skladania=2027,
        )

    assert [rok for rok, _ in zebrane] == [2027]
    dane = zebrane[0][1]
    assert ET.fromstring(dane.xml()).findtext(".//{*}Kwota") == "26000.00"
    assert wynik.przetworzone is True


# --- pole Upo: dwie formy widziane u MF --------------------------------------


def test_upo_bajty_xml_przechodzi_bez_zmian():
    assert bramka._upo_bajty("<UPO>a</UPO>") == b"<UPO>a</UPO>"


def test_upo_bajty_base64_dekoduje_do_xml():
    import base64 as modul_b64

    zakodowane = modul_b64.b64encode(b"<UPO>a</UPO>").decode()
    assert bramka._upo_bajty(f"  {zakodowane}\n") == b"<UPO>a</UPO>"


# --- duplikat dokumentu i błędy transportu przy odpytywaniu ------------------


def test_duplikat_w_init_upload_nie_jest_odrzuceniem(tmp_path):
    """Kod 170: identyczny dokument jest już przetworzony w urzędzie. To nie jest
    odrzucenie deklaracji, więc błąd nie niesie kodu `jpk.bramka.odrzucenie`."""
    atrapa = AtrapaBramki(
        init=httpx.Response(
            400,
            json={
                "Code": 170,
                "Message": "Przesłano duplikat przetworzonego dokumentu. Numer referencyjny oryginału: ORYG-170",
                "RequestId": "REQ-170",
            },
        )
    )

    with pytest.raises(VatJpkError) as blad:
        _wyslij(tmp_path, atrapa)

    assert blad.value.kod == bramka.KOD_DUPLIKAT
    assert "ORYG-170" in str(blad.value)
    assert atrapa.metody_i_sciezki() == [("POST", "/api/Storage/InitUploadSigned")]


@pytest.mark.parametrize("kod_statusu", [407, 411])
def test_status_duplikatu_nie_jest_odrzuceniem(tmp_path, kod_statusu):
    """Kody 407 (duplikat z numerem oryginału) i 411 (identyczny dokument w systemie)
    w Status znaczą, że plik już jest w urzędzie. Odpytywanie kończy się wtedy
    po pierwszym pytaniu, bez odmowy ostatecznej."""
    atrapa = AtrapaBramki(
        statusy=[
            httpx.Response(
                200,
                json={"Code": kod_statusu, "Description": "Duplikat dokumentu", "Details": "", "Upo": ""},
            )
        ]
    )

    with pytest.raises(VatJpkError) as blad:
        _wyslij(tmp_path, atrapa)

    assert blad.value.kod == bramka.KOD_DUPLIKAT
    assert len(atrapa.metody_i_sciezki()) == 4  # 3 kroki + jedno pytanie o Status


def test_blad_transportu_przy_status_liczy_sie_w_budzet_i_nie_przerywa_pollingu(tmp_path):
    """Zerwane połączenie przy pierwszym Status nie kończy odpytywania: wlicza się
    w budżet prób, a drugie pytanie przynosi przyjęcie z UPO."""
    atrapa = AtrapaBramki(
        statusy=[
            httpx.Response(200, json={"Code": 200, "Description": "Przyjęto", "Details": "", "Upo": _UPO_XML.decode()})
        ]
    )
    obsluga = atrapa.handler
    zerwania: list[httpx.Request] = []

    def zerwij_pierwszy_status(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/api/Storage/Status/") and not zerwania:
            zerwania.append(request)
            raise httpx.ReadTimeout("brak odpowiedzi", request=request)
        return obsluga(request)

    atrapa.handler = zerwij_pierwszy_status

    wynik = _wyslij(tmp_path, atrapa, proby_pollingu=3)

    assert len(zerwania) == 1
    assert wynik.numer_referencyjny == _REF
    assert wynik.przetworzone is True
    # Zerwane pytanie nie trafia do listy atrapy: 3 kroki + udane pytanie o Status.
    assert len(atrapa.metody_i_sciezki()) == 4


def test_samo_zerwanie_pollingu_konczy_sie_timeoutem_z_numerem_oddanym_wczesniej(tmp_path):
    """Trzy zerwane pytania o Status wyczerpują budżet 3 prób: wynik nieznany,
    TimeoutError, a numer już oddany wołającemu zaraz po InitUpload."""
    atrapa = AtrapaBramki(statusy=[httpx.Response(200, json={})])
    obsluga = atrapa.handler
    pytania: list[httpx.Request] = []

    def zrywaj_status(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/api/Storage/Status/"):
            pytania.append(request)
            raise httpx.ConnectError("połączenie zerwane", request=request)
        return obsluga(request)

    atrapa.handler = zrywaj_status
    oddane: list[str] = []

    with pytest.raises(TimeoutError, match="czytelnego statusu"):
        _wyslij(tmp_path, atrapa, proby_pollingu=3, po_init_upload=oddane.append)

    assert len(pytania) == 3
    assert oddane == [_REF]


def test_czekanie_na_status_konczy_sie_limitem_czasu_przed_wyczerpaniem_prob(tmp_path, monkeypatch):
    """Każde pytanie o Status zrywa się po 60 s zegara, a budżet to 10 prób. Łączny limit
    czasu (120 s) przerywa pętlę po drugim pytaniu: najwyżej 3 wywołania GET i ten sam
    TimeoutError co po wyczerpaniu prób. Pytanie o Status ma krótszy limit odpowiedzi (15 s),
    wysyłka pliku zostaje przy 60 s."""
    zegar = [0.0]
    monkeypatch.setattr(bramka.time, "monotonic", lambda: zegar[0])
    atrapa = AtrapaBramki(statusy=[httpx.Response(200, json={})])
    obsluga = atrapa.handler
    pytania: list[httpx.Request] = []

    def zrywaj_status_po_minucie(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/api/Storage/Status/"):
            pytania.append(request)
            zegar[0] += 60.0
            raise httpx.ReadTimeout("brak odpowiedzi", request=request)
        return obsluga(request)

    atrapa.handler = zrywaj_status_po_minucie

    with pytest.raises(TimeoutError, match="czytelnego statusu"):
        _wyslij(tmp_path, atrapa, proby_pollingu=10)

    assert 1 <= len(pytania) <= 3
    assert pytania[0].extensions["timeout"]["read"] == 15.0


def test_numer_referencyjny_oddany_zaraz_po_init_upload(tmp_path):
    """Callback `po_init_upload` dostaje numer przed FinishUpload i przed pollingiem,
    więc wynik nierozstrzygnięty nadal niesie numer do zapisu w wierszu próby."""
    atrapa = AtrapaBramki(
        statusy=[httpx.Response(200, json={"Code": 120, "Description": "Weryfikacja", "Details": "", "Upo": ""})]
    )
    oddane: list[str] = []

    with pytest.raises(TimeoutError, match=_REF):
        _wyslij(tmp_path, atrapa, proby_pollingu=2, po_init_upload=oddane.append)

    assert oddane == [_REF]


def test_duplikat_zostawia_probe_otwarta_bez_wiersza_odrzucone_i_zapisuje_numer(tmp_path):
    """Skutek w bazie: próba zostaje otwarta (bez `zakonczono_ts`, bez wyniku), treść
    urzędu trafia do `szczegoly`, a rejestr złożeń nie dostaje wiersza 'odrzucone'."""
    polaczenie = db.polacz(tmp_path / "k.db")
    try:
        db.migruj(polaczenie)
        oznacz_podmiot(polaczenie)
        polaczenie.execute(
            "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
            "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
            "VALUES ('2026-08', 'JPK_V7M_2026-08.xml', '0', '0', '0', '0', '0', '0')"
        )
        proba_id = polaczenie.execute(
            "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) "
            "VALUES ('2026-08', 'test', 'dane_autoryzujace')"
        ).lastrowid
        polaczenie.commit()

        uslugi_jpk._zapisz_numer_proby(polaczenie, uslugi_jpk._TABELE_V7M, proba_id, _REF)
        blad = VatJpkError("duplikat", kod=bramka.KOD_DUPLIKAT)
        uslugi_jpk._zamknij_probe_po_bledzie(
            polaczenie,
            blad,
            proba_id=proba_id,
            okres="2026-08",
            srodowisko="test",
            tryb_autoryzacji="dane_autoryzujace",
            tabele=uslugi_jpk._TABELE_V7M,
        )

        proba = polaczenie.execute(
            "SELECT numer_referencyjny, wynik, zakonczono_ts, szczegoly FROM proba_wysylki_jpk WHERE id = ?",
            (proba_id,),
        ).fetchone()
        odrzucone = polaczenie.execute(
            "SELECT count(*) FROM jpk_v7m_wysylka WHERE status = 'odrzucone'"
        ).fetchone()[0]
    finally:
        polaczenie.close()

    assert proba[0] == _REF
    assert proba[1] is None and proba[2] is None
    assert "jpk.bramka.duplikat" in proba[3]
    assert odrzucone == 0


def test_status_http_400_z_message_bez_kodu_to_odmowa_ostateczna(tmp_path):
    """Kształt odpowiedzi środowiska testowego MF:
    HTTP 400 z JSON-em bez pola Code, tylko Message. Bramka ODPOWIAŁA,
    więc odmowa jest ostateczna — bez ponawiania."""
    atrapa = AtrapaBramki(
        statusy=[httpx.Response(400, json={"Message": "Nieprawidłowy numer referencyjny"})]
    )

    with pytest.raises(VatJpkError, match="Nieprawidłowy numer referencyjny"):
        _wyslij(tmp_path, atrapa)

    assert len(atrapa.metody_i_sciezki()) == 4
# --- dopytanie o status po numerze referencyjnym (uwaga C033#3) ---


def _klient_statusu(odpowiedz: httpx.Response | None = None, wyjatek: Exception | None = None) -> httpx.Client:
    """Atrapa dla jednego pytania o Status: zwraca zadaną odpowiedź albo rzuca zadany wyjątek."""

    def obsluz(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET", request.method
        assert request.url.path == f"/api/Storage/Status/{_REF}", request.url.path
        if wyjatek is not None:
            raise wyjatek
        assert odpowiedz is not None
        return odpowiedz

    return httpx.Client(transport=httpx.MockTransport(obsluz))


def test_sprawdz_status_przyjecie_niesie_upo():
    klient = _klient_statusu(
        httpx.Response(200, json={"Code": 200, "Description": "", "Details": "", "Upo": _UPO_XML.decode()})
    )

    wynik = bramka.sprawdz_status(_BASE_URL, _REF, client=klient)

    assert wynik.numer_referencyjny == _REF
    assert wynik.status_kod == 200
    assert wynik.przetworzone
    assert wynik.upo_xml == _UPO_XML


@pytest.mark.parametrize(
    ("odpowiedz", "kod"),
    [
        (
            httpx.Response(200, json={"Code": 400, "Description": "Błąd walidacji", "Details": "P_14", "Upo": ""}),
            "jpk.bramka.odrzucenie",
        ),
        (
            httpx.Response(200, json={"Code": 407, "Description": "Duplikat", "Details": "", "Upo": ""}),
            "jpk.bramka.duplikat",
        ),
    ],
)
def test_sprawdz_status_ostateczna_decyzja_to_wyjatek_z_kodem_jak_w_wysylce(odpowiedz, kod):
    with pytest.raises(VatJpkError) as blad:
        bramka.sprawdz_status(_BASE_URL, _REF, client=_klient_statusu(odpowiedz))
    assert blad.value.kod == kod


def test_sprawdz_status_w_toku_to_wynik_nierozstrzygniety():
    klient = _klient_statusu(httpx.Response(200, json={"Code": 120, "Description": "Weryfikacja", "Details": "", "Upo": ""}))

    with pytest.raises(TimeoutError, match="wciąż przetwarza"):
        bramka.sprawdz_status(_BASE_URL, _REF, client=klient)


def test_sprawdz_status_300_to_wynik_nierozstrzygniety():
    klient = _klient_statusu(httpx.Response(400, json={"Code": 300, "Description": "Nieprawidłowy numer referencyjny", "Details": "", "Upo": ""}))

    with pytest.raises(TimeoutError, match="Status 300"):
        bramka.sprawdz_status(_BASE_URL, _REF, client=klient)


def test_sprawdz_status_zerwane_polaczenie_nie_rozstrzyga_wyniku():
    klient = _klient_statusu(wyjatek=httpx.ConnectTimeout("zerwane", request=httpx.Request("GET", _BASE_URL)))

    with pytest.raises(TimeoutError, match="czytelnego statusu"):
        bramka.sprawdz_status(_BASE_URL, _REF, client=klient)
# --- zerwanie przed FinishUpload to nie decyzja (uwaga C033#4) ---


def _klient_sekwencji(obsluz_init, obsluz_put, obsluz_finish) -> httpx.Client:
    def obsluz(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/Storage/InitUploadSigned":
            return obsluz_init(request)
        if request.url.path == "/api/Storage/FinishUpload":
            return obsluz_finish(request)
        return obsluz_put(request)

    return httpx.Client(transport=httpx.MockTransport(obsluz))


def test_zerwanie_polaczenia_przy_initupload_to_nie_zgloszono(tmp_path):
    """Laptop bez sieci: ConnectError już na InitUpload. FinishUpload nie doszedł, więc deklaracja
    nie jest zgłoszona i kod `jpk.bramka.nie_zgloszono` pozwala usłudze zamknąć próbę samej."""

    def zerwane(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    with _klient_sekwencji(zerwane, zerwane, zerwane) as client:
        with pytest.raises(VatJpkError) as blad:
            bramka.wyslij(_BASE_URL, _XML_JPK, cfg=_cfg(tmp_path), srodowisko="test", client=client, odstep_pollingu_s=0.0)

    assert blad.value.kod == bramka.KOD_NIE_ZGLOSZONO


def test_put_blob_5xx_przed_finishupload_to_nie_zgloszono(tmp_path):
    atrapa = AtrapaBramki(put=httpx.Response(500, text="magazyn padł"))

    with atrapa.klient() as client:
        with pytest.raises(VatJpkError) as blad:
            bramka.wyslij(_BASE_URL, _XML_JPK, cfg=_cfg(tmp_path), srodowisko="test", client=client, odstep_pollingu_s=0.0)

    assert blad.value.kod == bramka.KOD_NIE_ZGLOSZONO
    assert "Put Blob" in str(blad.value)


def test_zerwanie_przy_finishupload_zostaje_niepewne(tmp_path):
    """FinishUpload to ostatni krok, po którym deklaracja może już dojść do urzędu: zerwanie tam nie
    jest rozstrzygnięte i wyjątek transportu idzie bez zmiany typu, jak dotąd."""

    def sesja(request: httpx.Request) -> httpx.Response:
        return _odpowiedz_init()

    def zerwane(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection reset", request=request)

    with _klient_sekwencji(sesja, lambda r: httpx.Response(201), zerwane) as client:
        with pytest.raises(httpx.ConnectError):
            bramka.wyslij(_BASE_URL, _XML_JPK, cfg=_cfg(tmp_path), srodowisko="test", client=client, odstep_pollingu_s=0.0)
