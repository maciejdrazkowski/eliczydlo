"""Sprawdzenie rachunku w wykazie MF przy zapłacie powyżej 15 000 zł.

Stawka jest realna: zapłata na rachunek spoza wykazu wyklucza wydatek z
kosztów uzyskania przychodu (art. 22p ust. 1 ustawy o PIT), czyli
zamienia się w podatek do dopłaty liczony od pełnej kwoty faktury.
Ratunkiem jest zawiadomienie ZAW-NR w ciągu 7 dni od zlecenia przelewu.

Testy nie dotykają prawdziwego API — `httpx.MockTransport` odgrywa
odpowiedzi Ministerstwa Finansów, w tym te niewygodne: odmowną,
nieznaną i awarię sieci."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kontrahenci.bialalista import sprawdz_rachunek
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

_NIP_DOSTAWCY = "1111111111"
_RACHUNEK = "PL 61 1090 1014 0000 0712 1981 2874"
_RACHUNEK_CYFRY = "61109010140000071219812874"
_REQUEST_ID = "MF-ZAPYTANIE-0001"


def _mock(odpowiedz: str, zapytania: list[httpx.Request] | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if zapytania is not None:
            zapytania.append(request)
        # Cała ścieżka, nie podciąg: same cyfry rachunku są podciągiem numeru z przedrostkiem PL, więc
        # `in` przepuściłoby wysyłkę z NIP-em albo z przedrostkiem.
        assert request.url.path == f"/api/check/nip/{_NIP_DOSTAWCY}/bank-account/{_RACHUNEK_CYFRY}", (
            "numer rachunku ma iść do API bez spacji i bez przedrostka PL, pod NIP dostawcy"
        )
        # Data z parametru zapytania: dzień zlecenia przelewu (27.08.2026), nie `date.today()`.
        assert request.url.params["date"] == "2026-08-27", "wykaz ma być pytany na dzień zlecenia przelewu"
        return httpx.Response(
            200,
            json={
                "result": {
                    "accountAssigned": odpowiedz,
                    "requestId": _REQUEST_ID,
                    "requestDateTime": "27-08-2026 09:15:00",
                }
            },
        )

    return httpx.MockTransport(handler)


def _mock_awaria():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("brak łączności z wykazpodatnikowvat.mf.gov.pl", request=request)

    return httpx.MockTransport(handler)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


def test_prog_to_15000_zlotych():
    """Wartość z ustawy, nie z wyczucia — gdyby ktoś ją kiedyś zmienił
    „na okrągło", ten test o tym powie."""
    assert rejestr_regul.wartosc(rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, date(2026, 12, 15)) == Decimal("15000")


def test_sprawdzenie_rachunku_idzie_na_dzien_wystawienia_w_parametrze_date():
    # Ręcznie: dzień 27.08.2026. Ścieżka to /api/check/nip/<nip>/bank-account/<26 cyfr rachunku> z parametrem
    # date=2026-08-27. Zgubiony albo podmieniony parametr daje błąd w tym teście, nie tylko w ścieżce.
    zapytania: list[httpx.Request] = []
    with httpx.Client(transport=_mock("TAK", zapytania)) as client:
        sprawdz_rachunek(_NIP_DOSTAWCY, _RACHUNEK, date(2026, 8, 27), client=client)
    assert [r.url.path for r in zapytania] == [
        f"/api/check/nip/{_NIP_DOSTAWCY}/bank-account/{_RACHUNEK_CYFRY}"
    ]
    assert zapytania[0].url.params["date"] == "2026-08-27"


def test_rachunek_w_wykazie_pozwala_zaplacic():
    with httpx.Client(transport=_mock("TAK")) as client:
        wynik = sprawdz_rachunek(
            _NIP_DOSTAWCY, _RACHUNEK, date(2026, 8, 27), client=client
        )

    assert wynik.przypisany is True
    assert wynik.wolno_placic is True
    assert wynik.request_id == _REQUEST_ID
    assert "figuruje w wykazie" in wynik.komunikat


def test_rachunek_spoza_wykazu_prowadzi_przez_zaw_nr():
    """Komunikat musi dawać wykonalny krok. Sama informacja „nie ma go w
    wykazie" zostawia właściciela z fakturą do zapłacenia i bez decyzji."""
    with httpx.Client(transport=_mock("NIE")) as client:
        wynik = sprawdz_rachunek(
            _NIP_DOSTAWCY, _RACHUNEK, date(2026, 8, 27), client=client
        )

    assert wynik.przypisany is False
    assert wynik.wolno_placic is False
    tresc = wynik.komunikat
    assert "ZAW-NR" in tresc
    assert "7 dni" in tresc
    assert "art. 22p" in tresc
    assert _REQUEST_ID in tresc


def test_nieznana_odpowiedz_api_nie_jest_zgoda_na_zaplate():
    """Domyślne „tak" przy nierozpoznanej odpowiedzi kosztowałoby
    podatek. Każda wartość inna niż TAK znaczy: nie płać bez ZAW-NR."""
    with httpx.Client(transport=_mock("NIEZNANE")) as client:
        wynik = sprawdz_rachunek(
            _NIP_DOSTAWCY, _RACHUNEK, date(2026, 8, 27), client=client
        )
    assert wynik.wolno_placic is False


def test_awaria_sieci_to_nie_to_samo_co_odmowa():
    """Trzeci stan istnieje po to, żeby dało się je rozróżnić: awaria
    wymaga ponowienia, odmowa — decyzji o ZAW-NR."""
    with httpx.Client(transport=_mock_awaria()) as client:
        wynik = sprawdz_rachunek(
            _NIP_DOSTAWCY, _RACHUNEK, date(2026, 8, 27), client=client
        )

    assert wynik.przypisany is None
    assert wynik.wolno_placic is False
    assert "NIE UDAŁO SIĘ" in wynik.komunikat
    assert "ZAW-NR" not in wynik.komunikat, (
        "przy awarii sieci ZAW-NR jest przedwczesne — najpierw trzeba "
        "wiedzieć, czy rachunek jest w wykazie"
    )


def test_dowod_sprawdzenia_zostaje_w_bazie(conn, cfg):
    """Za rok jedynym dowodem należytej staranności będzie `request_id`
    z zapisaną datą — nie pamięć właściciela."""
    with httpx.Client(transport=_mock("TAK")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg,
            conn,
            _NIP_DOSTAWCY,
            _RACHUNEK,
            na_dzien=date(2026, 8, 27),
            kwota=Decimal("18450.00"),
            client=client,
            kontekst=kontekst_testowy("kontrahenci sprawdź rachunek"),
        )

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM weryfikacja_rachunku").fetchone()
    assert wiersz["request_id"] == _REQUEST_ID
    assert wiersz["rachunek_znormalizowany"] == _RACHUNEK_CYFRY
    assert wiersz["rachunek"] == _RACHUNEK, "zapisany też numer tak, jak podał człowiek"
    assert wiersz["przypisany"] == 1
    assert wiersz["data_sprawdzenia"] == "2026-08-27"
    assert wiersz["kwota_transakcji"] == "18450.00"


def test_odmowa_i_awaria_tez_zostawiaja_slad(conn, cfg):
    """Historia sprawdzeń ma pokazywać, co program naprawdę wiedział w
    dniu przelewu — także wtedy, gdy wiedział źle albo nic."""
    with httpx.Client(transport=_mock("NIE")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, _NIP_DOSTAWCY, _RACHUNEK,
            na_dzien=date(2026, 8, 27), client=client,
            kontekst=kontekst_testowy("odmowa"),
        )
    with httpx.Client(transport=_mock_awaria()) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, _NIP_DOSTAWCY, _RACHUNEK,
            na_dzien=date(2026, 8, 28), client=client,
            kontekst=kontekst_testowy("awaria"),
        )

    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT przypisany, blad FROM weryfikacja_rachunku ORDER BY id"
    ).fetchall()
    assert [w["przypisany"] for w in wiersze] == [0, None]
    assert wiersze[1]["blad"]


def _zasiej_fakture_zakupu(conn, brutto: str, numer: str = "FZ/1") -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto,
             sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, '2026-08-20',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', 'PLN', ?, '0.00', ?,
                'x.xml', 'hash', 'ok')
        """,
        (
            f"KSEF-{numer}",
            numer,
            _NIP_DOSTAWCY,
            NIP_TESTOWY,
            brutto,
            brutto,
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def test_lista_faktur_do_sprawdzenia_pilnuje_progu(conn):
    duza = _zasiej_fakture_zakupu(conn, "18450.00", "FZ/1")
    _zasiej_fakture_zakupu(conn, "14999.99", "FZ/2")

    do_sprawdzenia = uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn)
    assert [f.faktura_zakupu_id for f in do_sprawdzenia] == [duza]
    assert do_sprawdzenia[0].brutto == Decimal("18450.00")


def test_rowno_prog_nie_wymaga_sprawdzenia(conn):
    """Ustawa mówi o transakcji „przekraczającej 15 000 zł" (art. 22p
    ust. 1 ustawy o PIT, art. 19 Prawa przedsiębiorców): faktura równo na
    15 000 zł progu nie przekracza, więc na listę do sprawdzenia nie
    trafia."""
    _zasiej_fakture_zakupu(conn, "15000.00", "FZ/3")
    assert uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn) == []


def test_pozytywne_sprawdzenie_zdejmuje_fakture_z_listy(conn, cfg):
    faktura_id = _zasiej_fakture_zakupu(conn, "18450.00", "FZ/1")

    with httpx.Client(transport=_mock("TAK")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, _NIP_DOSTAWCY, _RACHUNEK,
            na_dzien=date(2026, 8, 27), faktura_zakupu_id=faktura_id,
            client=client, kontekst=kontekst_testowy("sprawdzenie"),
        )

    assert uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn) == []


def test_pozytywne_sprawdzenie_z_innego_dnia_nie_zdejmuje_faktury_z_do_zaplaty(conn, cfg):
    """Sprawdzenie w 27.08.2026, przelew w 28.08.2026: faktura 18 450 zł zostaje na liście „Do zapłaty”
    i w liście do sprawdzenia rachunku (ponowne sprawdzenie w dniu zlecenia). Faktura 14 999,99 zł też
    jest na liście, bez oznaczenia progu, bo art. 108g ustawy o VAT progu nie ma."""
    duza = _zasiej_fakture_zakupu(conn, "18450.00", "FZ/1")
    mala = _zasiej_fakture_zakupu(conn, "14999.99", "FZ/2")

    with httpx.Client(transport=_mock("TAK")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, _NIP_DOSTAWCY, _RACHUNEK,
            na_dzien=date(2026, 8, 27), faktura_zakupu_id=duza,
            client=client, kontekst=kontekst_testowy("sprawdzenie"),
        )

    pozycje = uslugi_kontrahenci.do_zaplaty(conn, date(2026, 8, 28))
    assert [p.faktura.faktura_zakupu_id for p in pozycje] == [duza, mala]
    assert pozycje[0].powyzej_progu is True
    assert pozycje[0].sprawdzony_dnia == date(2026, 8, 27)
    assert pozycje[1].powyzej_progu is False
    assert pozycje[1].sprawdzony_dnia is None
    assert [
        f.faktura_zakupu_id
        for f in uslugi_kontrahenci.faktury_do_sprawdzenia_rachunku(conn)
    ] == [duza]


def test_rachunek_innego_nip_niz_sprzedawca_nie_zapisuje_dowodu(conn, cfg):
    """Faktura 18 450,00 zł od NIP 1111111111. Sprawdzenie z NIP 2222222222 przy tej fakturze odmawia przed
    zapytaniem do wykazu: zero zapytań, zero wierszy w `weryfikacja_rachunku`, faktura zostaje na liście.
    Bez poprawki wykaz odpowiadałby TAK, a dowód zdejmowałby fakturę z listy (R027#2)."""
    faktura_id = _zasiej_fakture_zakupu(conn, "18450.00", "FZ/1")
    zapytania: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        zapytania.append(request)
        return httpx.Response(
            200,
            json={
                "result": {
                    "accountAssigned": "TAK",
                    "requestId": _REQUEST_ID,
                    "requestDateTime": "27-08-2026 09:15:00",
                }
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
                cfg, conn, "2222222222", _RACHUNEK,
                na_dzien=date(2026, 8, 27), faktura_zakupu_id=faktura_id,
                client=client, kontekst=kontekst_testowy("sprawdzenie"),
            )

    assert blad.value.kod == "rachunek.nip_nie_sprzedawcy"
    assert zapytania == []
    assert conn.execute("SELECT COUNT(*) FROM weryfikacja_rachunku").fetchone()[0] == 0
    assert [
        f.faktura_zakupu_id
        for f in uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn)
    ] == [faktura_id]


def test_odmowa_nie_zdejmuje_faktury_z_listy(conn, cfg):
    """Sprawdzenie zakończone „nie ma go w wykazie" jest powodem, żeby o
    fakturze pamiętać — nie żeby ją odhaczyć."""
    faktura_id = _zasiej_fakture_zakupu(conn, "18450.00", "FZ/1")

    with httpx.Client(transport=_mock("NIE")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, _NIP_DOSTAWCY, _RACHUNEK,
            na_dzien=date(2026, 8, 27), faktura_zakupu_id=faktura_id,
            client=client, kontekst=kontekst_testowy("odmowa"),
        )

    assert [
        f.faktura_zakupu_id
        for f in uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn)
    ] == [faktura_id]


def test_awaria_po_odmowie_nie_zdejmuje_ostrzezenia_spoza_wykazu(conn, cfg, tmp_path):
    """Odmowa 27.08.2026, potem awaria 28.08.2026 na ten sam rachunek. Wpis z awarii nie mówi nic o rachunku,
    więc przed przelewem (1.09.2026) ostrzeżenie o rachunku spoza wykazu na fakturę 18 450,00 zł zostaje."""
    faktura_id = _zasiej_fakture_zakupu(conn, "18450.00", "FZ/1")
    xml = tmp_path / "faktura.xml"
    xml.write_text(
        f"<Faktura><Platnosc><RachunekBankowy><NrRB>{_RACHUNEK_CYFRY}</NrRB></RachunekBankowy></Platnosc></Faktura>",
        encoding="utf-8",
    )
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(xml), faktura_id))
    conn.commit()

    with httpx.Client(transport=_mock("NIE")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, _NIP_DOSTAWCY, _RACHUNEK,
            na_dzien=date(2026, 8, 27), faktura_zakupu_id=faktura_id,
            client=client, kontekst=kontekst_testowy("odmowa"),
        )
    with httpx.Client(transport=_mock_awaria()) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, _NIP_DOSTAWCY, _RACHUNEK,
            na_dzien=date(2026, 8, 28), faktura_zakupu_id=faktura_id,
            client=client, kontekst=kontekst_testowy("awaria"),
        )

    ostrzezenia = uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn, date(2026, 9, 1))
    assert [(o.rodzaj, o.faktura_zakupu_id, o.brutto) for o in ostrzezenia] == [
        ("spoza_wykazu", faktura_id, Decimal("18450.00"))
    ]


_RACHUNEK_B_CYFRY = "10249010140000071219812876"


def _zasiej_platnosc_z_wyciagu(conn, faktura_id: int, rachunek: str, data_waluty: str, kwota: str) -> None:
    conn.execute(
        """
        INSERT INTO wyciag_pozycja
            (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
             typ_zrodla, hash_pozycji, kontrahent_rachunek, faktura_zakupu_id,
             pewnosc_dopasowania, data_zlecenia)
        VALUES ('PL00', ?, ?, 'Zapłata FZ', 'wyciag.csv', 'csv', ?, ?, ?, 'pewne', ?)
        """,
        (data_waluty, f"-{kwota}", f"hash-{faktura_id}", rachunek, faktura_id, data_waluty),
    )
    conn.commit()


def test_inny_rachunek_porownuje_z_rachunkami_wszystkich_oplaconych_faktur(conn, tmp_path):
    """Ostatnia opłacona faktura dostawcy nie ma NrRB w dokumencie, więc wzorzec z dokumentu był pusty, a
    wcześniejsze przelewy poszły na rachunek A z wyciągu. Nowa nieopłacona faktura 2000,00 zł z rachunkiem B
    musi dostać ostrzeżenie `inny_rachunek` z rachunkiem A jako poprzednim."""
    zaplacona_a = _zasiej_fakture_zakupu(conn, "1000.00", "FZ/PLA")
    _zasiej_platnosc_z_wyciagu(conn, zaplacona_a, _RACHUNEK_CYFRY, "2026-08-25", "1000.00")
    ostatnia_bez_nrrb = _zasiej_fakture_zakupu(conn, "300.00", "FZ/BEZ-NRRB")
    _zasiej_platnosc_z_wyciagu(conn, ostatnia_bez_nrrb, _RACHUNEK_CYFRY, "2026-09-02", "300.00")
    nowa = _zasiej_fakture_zakupu(conn, "2000.00", "FZ/NOWA")
    xml = tmp_path / "nowa.xml"
    xml.write_text(
        f"<Faktura><Platnosc><RachunekBankowy><NrRB>{_RACHUNEK_B_CYFRY}</NrRB></RachunekBankowy></Platnosc></Faktura>",
        encoding="utf-8",
    )
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(xml), nowa))
    conn.commit()

    ostrzezenia = uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn, date(2026, 9, 1))
    assert [
        (o.rodzaj, o.faktura_zakupu_id, o.rachunek, o.rachunek_poprzedni, o.brutto) for o in ostrzezenia
    ] == [("inny_rachunek", nowa, _RACHUNEK_B_CYFRY, _RACHUNEK_CYFRY, Decimal("2000.00"))]


def test_rachunek_z_xml_zaplaconej_faktury_nie_uczy_gdy_wyciag_pokazuje_inny(conn, tmp_path):
    """Faktura 1000,00 zł zapłacona z wyciągu na rachunek A, a jej XML podaje rachunek B (podstawiony). Wyciąg mówi,
    gdzie poszły pieniądze, więc XML tej faktury nie uczy programu rachunku B. Nowa faktura 2000,00 zł na B dostaje
    ostrzeżenie `inny_rachunek` z rachunkiem A jako jedynym znanym. Przed poprawką B wchodził do zbioru i ostrzeżenia nie było."""
    zaplacona = _zasiej_fakture_zakupu(conn, "1000.00", "FZ/PODST")
    _zasiej_platnosc_z_wyciagu(conn, zaplacona, _RACHUNEK_CYFRY, "2026-08-25", "1000.00")
    xml_zaplacona = tmp_path / "podstawiona.xml"
    xml_zaplacona.write_text(
        f"<Faktura><Platnosc><RachunekBankowy><NrRB>{_RACHUNEK_B_CYFRY}</NrRB></RachunekBankowy></Platnosc></Faktura>",
        encoding="utf-8",
    )
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(xml_zaplacona), zaplacona))
    nowa = _zasiej_fakture_zakupu(conn, "2000.00", "FZ/NOWA-B")
    xml_nowa = tmp_path / "nowa-b.xml"
    xml_nowa.write_text(
        f"<Faktura><Platnosc><RachunekBankowy><NrRB>{_RACHUNEK_B_CYFRY}</NrRB></RachunekBankowy></Platnosc></Faktura>",
        encoding="utf-8",
    )
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(xml_nowa), nowa))
    conn.commit()

    ostrzezenia = uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn, date(2026, 9, 1))

    assert [
        (o.rodzaj, o.faktura_zakupu_id, o.rachunek, o.rachunek_poprzedni) for o in ostrzezenia
    ] == [("inny_rachunek", nowa, _RACHUNEK_B_CYFRY, _RACHUNEK_CYFRY)]


def _zasiej_zakup_walutowy(conn, *, nip: str | None, brutto: str, numer: str) -> None:
    # `nr_ksef` jest NOT NULL i UNIQUE (migracja 0002), więc zakup bez KSeF dostaje własny identyfikator importu.
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto,
             sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca zagraniczny', ?, '2026-08-20',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', 'EUR', ?, '0.00', ?,
                'x.xml', 'hash', 'ok')
        """,
        (f"IMPORT-{numer}", numer, nip, NIP_TESTOWY, brutto, brutto),
    )
    conn.commit()


def test_zagraniczny_dostawca_bez_nip_nie_wchodzi_na_liste(conn):
    """Faktura z UE na 20 000 EUR bez polskiego NIP. Wykaz MF nie ma jej rachunku, a naprawa
    `sprawdz-rachunek --nip None` nie da się wykonać, więc pozycja wisiałaby na stałe."""
    _zasiej_zakup_walutowy(conn, nip=None, brutto="20000.00", numer="FZ/UE")

    assert uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn) == []


def test_pozycja_bialej_listy_podaje_walute_faktury_nie_zlote(conn):
    """Polski dostawca, 10 000 EUR, bez kursu w bazie: lista nie wie, czy próg przekracza, więc faktura
    zostaje (program nie zgaduje). Tekst pozycji ma kwotę w euro, nie w złotych."""
    from eliczydlo.uslugi import skrzynka

    _zasiej_zakup_walutowy(conn, nip=_NIP_DOSTAWCY, brutto="10000.00", numer="FZ/EUR")

    (faktura,) = uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn)
    assert faktura.waluta == "EUR"
    (pozycja,) = skrzynka._pozycje_bialej_listy(conn)
    assert pozycja.tytul == (
        "Zapłata 10000,00 EUR (brak kursu NBP, kwoty w złotych nie ma) — rachunek dostawcy "
        "niesprawdzony na białej liście"
    )


def _zasiej_zakup_pln(conn, *, numer: str, brutto: str) -> None:
    # Zwykła faktura PLN od polskiego dostawcy: brutto w kolumnie `brutto` i nic więcej do policzenia.
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto,
             sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca Alfa', ?, '2026-08-20',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', 'PLN', ?, '0.00', ?,
                'x.xml', 'hash', 'ok')
        """,
        (f"IMPORT-{numer}", numer, _NIP_DOSTAWCY, NIP_TESTOWY, brutto, brutto),
    )
    conn.commit()


def _zapytania(conn, funkcja) -> int:
    zapytania: list[str] = []
    conn.set_trace_callback(zapytania.append)
    try:
        funkcja()
    finally:
        conn.set_trace_callback(None)
    return len(zapytania)


def test_lista_pln_nie_pyta_bazy_o_brutto_ktore_faktura_ma(conn):
    # Próg w złotych dla faktury PLN to jej brutto, a nie zapytanie o kwotę po korektach. Przy 50 zwykłych fakturach
    # i jednej powyżej progu lista ma jedną pozycję i tyle samo zapytań co przy samej dużej fakturze. Przed poprawką
    # każda faktura PLN kosztowała dwa zapytania.
    _zasiej_zakup_pln(conn, numer="FZ/PLN-DUZA", brutto="18450.00")
    liczba_sama = _zapytania(
        conn, lambda: uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn, prog=Decimal("15000"))
    )
    for i in range(50):
        _zasiej_zakup_pln(conn, numer=f"FZ/PLN-{i}", brutto="1000.00")

    lista: list = []
    liczba_wiele = _zapytania(
        conn,
        lambda: lista.extend(uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn, prog=Decimal("15000"))),
    )

    assert [f.numer_faktury for f in lista] == ["FZ/PLN-DUZA"]
    assert liczba_wiele == liczba_sama


def _karty_bialej_listy(conn, dzisiaj: date) -> list[str]:
    from eliczydlo.uslugi import skrzynka

    return [p.identyfikator for p in skrzynka._pozycje_bialej_listy(conn, dzisiaj)]


def test_zaplacona_gotowka_i_pominieta_faktura_nie_maja_karty_bialej_listy(conn):
    """Ręcznie: dwie faktury po 18 450,00 zł. Pierwsza zapłacona gotówką w całości, druga pominięta w księgach.
    Oczekiwane: brak kart `kontrola:biala-lista`. Stary kod zwraca obie karty, bo bierze całą listę sprawdzeń."""
    zaplacona = _zasiej_fakture_zakupu(conn, "18450.00", "FZ/ZAPL")
    conn.execute(
        "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, ?, ?)",
        (zaplacona, "2026-09-01", "18450.00"),
    )
    pominieta = _zasiej_fakture_zakupu(conn, "18450.00", "FZ/POM")
    conn.execute(
        "INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) VALUES (?, 'zakup prywatny')",
        (pominieta,),
    )
    conn.commit()

    assert [f.faktura_zakupu_id for f in uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn)] == [
        zaplacona,
        pominieta,
    ]
    assert _karty_bialej_listy(conn, date(2026, 9, 2)) == []


def test_zaplata_czesciowa_zostawia_karte(conn):
    """Ręcznie: 18 450,00 zł brutto, zapłacono gotówką 9 000,00 zł, do zapłaty zostaje 9 450,00 zł.
    Oczekiwane: karta zostaje. Filtr zapłaty nie może liczyć częściowej wpłaty jako całej należności."""
    faktura = _zasiej_fakture_zakupu(conn, "18450.00", "FZ/CZESC")
    conn.execute(
        "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, ?, ?)",
        (faktura, "2026-09-01", "9000.00"),
    )
    conn.commit()

    assert _karty_bialej_listy(conn, date(2026, 9, 2)) == [f"kontrola:biala-lista:{faktura}"]


def test_zaplata_przelewem_na_niepotwierdzony_rachunek_bez_zaw_nr_zostawia_karte(conn):
    """Ręcznie: 18 450,00 zł brutto, zapłacona 27.08.2026 przelewem z wyciągu na rachunek, którego wykaz nie potwierdził
    na dzień zlecenia, i bez zawiadomienia ZAW-NR. Zapłata ma skutek w kosztach, więc karta zostaje.
    Oczekiwane: karta `kontrola:biala-lista` jest. Stary kod też ją zwraca, nowy filtr nie może jej zdjąć."""
    faktura = _zasiej_fakture_zakupu(conn, "18450.00", "FZ/PRZELEW")
    conn.execute("UPDATE faktura_zakupu SET data_zaplaty = ? WHERE id = ?", ("2026-08-27", faktura))
    _zasiej_platnosc_z_wyciagu(conn, faktura, _RACHUNEK_CYFRY, "2026-08-27", "18450.00")

    assert _karty_bialej_listy(conn, date(2026, 9, 2)) == [f"kontrola:biala-lista:{faktura}"]


def test_zaw_nr_na_rachunek_zaplaty_zdejmuje_karte(conn):
    """Ręcznie: ta sama faktura co wyżej, a do tego zawiadomienie ZAW-NR na ten NIP i rachunek, złożone 31.08.2026.
    Oczekiwane: brak karty, bo obowiązek ZAW-NR jest spełniony. Stary kod zwraca kartę."""
    faktura = _zasiej_fakture_zakupu(conn, "18450.00", "FZ/ZAW")
    conn.execute("UPDATE faktura_zakupu SET data_zaplaty = ? WHERE id = ?", ("2026-08-27", faktura))
    _zasiej_platnosc_z_wyciagu(conn, faktura, _RACHUNEK_CYFRY, "2026-08-27", "18450.00")
    conn.execute(
        "INSERT INTO zawiadomienie_zaw_nr (nip, rachunek_znormalizowany, data_zlozenia) VALUES (?, ?, ?)",
        (_NIP_DOSTAWCY, _RACHUNEK_CYFRY, "2026-08-31"),
    )
    conn.commit()

    assert _karty_bialej_listy(conn, date(2026, 9, 2)) == []
