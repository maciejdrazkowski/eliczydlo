"""Zakup z KSeF: kurs NBP przy odbiorze (art. 11a ust. 2 PIT), odmowa KPiR bez
kursu, dzień wpływu z numeru KSeF oraz wykonanie
z P_6 albo OkresFa (art. 106na ust. 3, art. 86 ust. 10, 10b pkt 1 i 11 ustawy
o VAT). Odbiór na zmockowanych transportach KSeF i NBP, bez sieci."""

from __future__ import annotations

import base64
import hashlib
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal

import httpx
import pytest

from eliczydlo.bledy import KpirError
from eliczydlo.core import config, db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksef import pull as ksef_pull
from eliczydlo.rejestr_vat import model as rv_model
from tests.stare_fikstury import oznacz_podmiot
from tests.test_rejestr_vat_model import plik_xml_zakupu
from tests.test_ksef_pull import CONFIG_TOML, _auth_handlers, _fa3_xml, _meta

NIP_DOSTAWCY = "1112223344"


@pytest.fixture(autouse=True)
def _staly_zegar_pull(monkeypatch):
    """Jak w test_ksef_pull: okna pobierania nie zależą od daty uruchomienia."""

    class _StalyZegar(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 8, 26, 12, 0, 0, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(ksef_pull, "datetime", _StalyZegar)


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "config.toml").write_text(CONFIG_TOML, encoding="utf-8")
    return config.wczytaj(tmp_path)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


# --- odbiór: kurs NBP i data wykonania ------------------------------------

#: Faktura z 8.09.2026 w EUR; dzień kursu to 7.09.2026 (poniedziałek, tabela
#: ogłoszona tego dnia). Kurs 4,3100 z wartości z realnego zapisu api.nbp.pl.
_TABELA_NBP_7_09 = (
    '[{"table":"A","no":"170/A/NBP/2026","effectiveDate":"2026-09-07",'
    '"rates":[{"currency":"euro","code":"EUR","mid":4.3100}]}]'
)


def _transport_nbp(odpowiedzi: dict[str, str], zapytania: list[str]):
    """Odpowiedzi NBP po dniu w adresie (JSON jak z api.nbp.pl, `mid` zostaje liczbą
    w tekście, żeby parsowanie Decimal było sprawdzane naprawdę). Brak wpisu to 404."""

    def handler(request: httpx.Request) -> httpx.Response:
        zapytania.append(str(request.url))
        dzien = str(request.url).split("/tables/A/")[1].split("/")[0]
        tabela = odpowiedzi.get(dzien)
        if tabela is None:
            return httpx.Response(404, json={"code": 404, "message": "Not Found"})
        return httpx.Response(200, text=tabela)

    return httpx.MockTransport(handler)


def _faktura_eur() -> dict:
    meta = _meta("2222222222-20260908-EUR-A1", "FV/EUR/09/2026", NIP_DOSTAWCY, "2026-09-09T00:00:00+00:00")
    meta.update(
        {
            "issueDate": "2026-09-08",
            "invoicingDate": "2026-09-08T10:00:00+00:00",
            "acquisitionDate": "2026-09-08T10:00:05+00:00",
            "netAmount": 100.0,
            "vatAmount": 0.0,
            "grossAmount": 100.0,
            "currency": "EUR",
        }
    )
    return meta


def _odbierz(cfg, meta: dict, xml_bytes: bytes, nbp_transport: httpx.MockTransport) -> sqlite3.Row:
    """Jeden odbiór z KSeF (jedna faktura) i wiersz zapisany w bazie."""

    def ksef(request: httpx.Request) -> httpx.Response:
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            return httpx.Response(
                200,
                json={
                    "hasMore": False,
                    "isTruncated": False,
                    "permanentStorageHwmDate": "2026-09-09T00:00:00+00:00",
                    "invoices": [meta],
                },
            )
        if request.url.path.endswith(f"/invoices/ksef/{meta['ksefNumber']}"):
            hash_b64 = base64.b64encode(hashlib.sha256(xml_bytes).digest()).decode()
            return httpx.Response(
                200, content=xml_bytes, headers={"content-type": "application/xml", "x-ms-meta-hash": hash_b64}
            )
        raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")

    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        db.migruj(conn)
        ksef_pull.pull(
            cfg,
            conn,
            srodowisko="test",
            client=httpx.Client(transport=httpx.MockTransport(ksef)),
            kursy_client=httpx.Client(transport=nbp_transport),
        )
    finally:
        conn.close()

    conn = db.polacz(cfg.sciezka("baza_danych"))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT * FROM faktura_zakupu WHERE nr_ksef = ?", (meta["ksefNumber"],)
        ).fetchone()
    finally:
        conn.close()


def test_odbior_faktury_eur_zapisuje_kurs_z_dnia_poprzedzajacego_i_netto_pln(cfg):
    zapytania: list[str] = []
    nbp = _transport_nbp({"2026-09-07": _TABELA_NBP_7_09}, zapytania)

    row = _odbierz(cfg, _faktura_eur(), _fa3_xml(NIP_DOSTAWCY, "FV/EUR/09/2026"), nbp)

    # Kurs z ostatniego dnia roboczego PRZED wystawieniem (8.09 → 7.09), jedno zapytanie.
    assert [u.split("/tables/A/")[1].split("/")[0] for u in zapytania] == ["2026-09-07"]
    assert row["kurs_nbp"] == "4,3100"
    assert row["tabela_nbp"] == "170/A/NBP/2026"
    assert row["netto"] == "100.00"
    assert row["netto_pln"] == "431.00"


def test_odbior_faktury_eur_bez_kursu_zapisuje_fakture_bez_przeliczenia(cfg):
    zapytania: list[str] = []
    nbp = _transport_nbp({}, zapytania)  # NBP nie ogłasza tabeli w żadnym z 20 dni wstecz

    row = _odbierz(cfg, _faktura_eur(), _fa3_xml(NIP_DOSTAWCY, "FV/EUR/09/2026"), nbp)

    assert row is not None, "faktura z KSeF musi wejść do bazy nawet bez kursu"
    assert row["kurs_nbp"] is None
    assert row["tabela_nbp"] is None
    assert row["netto_pln"] is None
    assert len(zapytania) == 20


def test_odbior_faktury_pln_ma_netto_pln_rowne_netto(cfg):
    meta = _meta("1111111111-20260801-PLN-B1", "FV/PLN/08/2026", NIP_DOSTAWCY, "2026-08-02T00:00:00+00:00")
    zapytania: list[str] = []

    row = _odbierz(cfg, meta, _fa3_xml(NIP_DOSTAWCY, "FV/PLN/08/2026"), _transport_nbp({}, zapytania))

    assert zapytania == [], "faktura w PLN nie pyta NBP o kurs"
    assert row["netto_pln"] == "100.00"
    assert row["kurs_nbp"] is None


@pytest.mark.parametrize(
    ("wstaw", "oczekiwane"),
    [
        ("<P_6>2026-09-03</P_6>", "2026-09-03"),
        (
            "<OkresFa><P_6_Od>2026-08-01</P_6_Od><P_6_Do>2026-08-31</P_6_Do></OkresFa>",
            "2026-08-31",
        ),
        ("", None),
    ],
    ids=["p6", "okres_fa_koniec", "brak_daty_wykonania"],
)
def test_odbior_zapisuje_data_wykonania_z_p6_albo_okresu(cfg, wstaw, oczekiwane):
    meta = _meta("1111111111-20260908-WYK-C1", "FV/WYK/09/2026", NIP_DOSTAWCY, "2026-09-09T00:00:00+00:00")
    meta["issueDate"] = "2026-09-08"
    xml = _fa3_xml(NIP_DOSTAWCY, "FV/WYK/09/2026").replace(b"<P_13_1>", wstaw.encode() + b"<P_13_1>")

    row = _odbierz(cfg, meta, xml, _transport_nbp({}, []))

    assert row["data_wykonania"] == oczekiwane


# --- KPiR: kurs NBP ------------------------------------------------------


def _faktura_zakupu(
    conn: sqlite3.Connection,
    *,
    nr: str,
    waluta: str = "PLN",
    netto: str = "100.00",
    netto_pln: str | None = None,
    kurs_nbp: str | None = None,
    tabela_nbp: str | None = None,
    data_wystawienia: str = "2026-09-08",
    data_nadania_numeru: str = "2026-09-08T10:00:05+00:00",
    data_przyjecia: str = "2026-09-08T10:00:00+00:00",
    data_wykonania: str | None = None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, zrodlo,
            netto_pln, kurs_nbp, tabela_nbp, data_wykonania, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca Testowy', '1122003017', ?, ?, ?, ?, ?, '0.00', ?,
                  ?, 'zakup.xml', 'ksef', ?, ?, ?, ?, 'ok')
        """,
        (
            nr,
            f"FV/{nr}",
            NIP_DOSTAWCY,
            data_wystawienia,
            data_przyjecia,
            data_nadania_numeru,
            data_nadania_numeru,
            netto,
            netto,
            waluta,
            netto_pln,
            kurs_nbp,
            tabela_nbp,
            data_wykonania,
        ),
    )
    # Zakup z KSeF dostaje realny plik XML: bez niego zasilanie odmawia odliczenia.
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"zakup-{faktura_id}"), faktura_id),
    )
    conn.commit()
    return faktura_id


def _wpisy_zakupu(conn: sqlite3.Connection) -> int:
    """Wpisy KPiR z faktur zakupu; remanent początkowy też jest wpisem, więc nie liczy się w całości."""
    return conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()[0]


def test_kpir_zakup_eur_ksef_ksieguje_netto_pln_z_kursem_w_opisie(conn):
    f = _faktura_zakupu(
        conn, nr="EUR1", waluta="EUR", netto="100.00", netto_pln="431.00",
        kurs_nbp="4,3100", tabela_nbp="170/A/NBP/2026",
    )

    kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2026-09", kolumna_kosztu="15")

    kol15, opis = conn.execute(
        "SELECT kol15_pozostale_wydatki, kol8_opis FROM kpir_wpis "
        "WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (f,),
    ).fetchone()
    assert Decimal(kol15) == Decimal("431.00")
    assert "100.00 EUR × 4,3100 (tabela 170/A/NBP/2026)" in opis


def test_kpir_zakup_eur_ksef_bez_kursu_odmawia_bez_wpisu(conn):
    f = _faktura_zakupu(conn, nr="EUR2", waluta="EUR", netto="100.00")

    with pytest.raises(KpirError) as blad:
        kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2026-09", kolumna_kosztu="15")

    assert blad.value.kod == "kpir.brak_kursu_nbp"
    assert _wpisy_zakupu(conn) == 0


# --- rejestr VAT: dzień wpływu i okres (3.11) -----------------------------


def test_numer_nadany_1_12_daje_okres_grudnia_nie_dzien_przyjecia(conn):
    # Przyjęcie 30.11 (invoicingDate), numer KSeF nadany 1.12: wpływ to 1.12 (art. 106na ust. 3).
    f = _faktura_zakupu(
        conn, nr="W1", netto="100.00",
        data_wystawienia="2026-11-30",
        data_przyjecia="2026-11-30T22:00:00+00:00",
        data_nadania_numeru="2026-12-01T10:00:00+00:00",
    )

    rv_model.zasilanie_zakup(conn, f)

    okres, wplyw = conn.execute(
        "SELECT okres, data_wplywu FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (f,)
    ).fetchone()
    assert (okres, wplyw) == ("2026-12", "2026-12-01")


def test_wplyw_28_11_i_wykonanie_3_12_daje_okres_grudnia(conn):
    f = _faktura_zakupu(
        conn, nr="W2", netto="100.00",
        data_wystawienia="2026-11-27",
        data_nadania_numeru="2026-11-28T09:00:00+00:00",
        data_wykonania="2026-12-03",
    )

    rv_model.zasilanie_zakup(conn, f)

    okres = conn.execute(
        "SELECT okres FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (f,)
    ).fetchone()[0]
    assert okres == "2026-12"


@pytest.mark.parametrize(
    ("wykonanie", "okres"),
    [("2026-11-30", "2026-11"), ("2026-08-03", "2026-08")],
    ids=["wykonanie_trzy_okresy_po_wplywie", "wykonanie_w_miesiacu_wplywu"],
)
def test_okres_to_pozniejszy_z_miesiaca_wplywu_i_wykonania(conn, wykonanie, okres):
    f = _faktura_zakupu(
        conn, nr=f"O-{wykonanie}", netto="100.00",
        data_wystawienia="2026-08-03",
        data_nadania_numeru="2026-08-03T09:00:00+00:00",
        data_wykonania=wykonanie,
    )

    rv_model.zasilanie_zakup(conn, f)

    assert conn.execute(
        "SELECT okres FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (f,)
    ).fetchone()[0] == okres


def test_wykonanie_ponad_trzy_okresy_po_wplywie_wpisuje_w_okresie_wykonania(conn):
    # Wpływ 3.08, wykonanie 3.12: prawo do odliczenia powstaje w grudniu (art. 86 ust. 10 i 10b pkt 1).
    # Art. 86 ust. 11 dotyczy odliczenia spóźnionego, więc wiersz jest, bez odmowy.
    f = _faktura_zakupu(
        conn, nr="O4", netto="100.00",
        data_wystawienia="2026-08-03",
        data_nadania_numeru="2026-08-03T09:00:00+00:00",
        data_wykonania="2026-12-03",
    )

    rv_model.zasilanie_zakup(conn, f)

    wiersz = conn.execute(
        "SELECT okres, data_wplywu, k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (f,)
    ).fetchone()
    assert tuple(wiersz) == ("2026-12", "2026-08-03", "100.00", "0.00")
