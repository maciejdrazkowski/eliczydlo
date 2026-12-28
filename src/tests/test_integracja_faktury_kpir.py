"""Test integracyjny: szew między `faktury` i `kpir`, sklejony w
warstwie przypadków użycia (`eliczydlo.uslugi.faktury.
zaksieguj_przychod_z_faktury`):
Wystawiona faktura trafia do księgi, a numer KSeF ląduje w kolumnie 3.

Dwa scenariusze:
1. Tryb online: numer KSeF znany od razu -> kolumna 3 wypełniona w tej
   samej operacji co zaksięgowanie. Dowód: prawdziwy wiersz wyeksportowany
   do CSV (ten sam kod co `dane/eksport/kpir-2026.csv` produkcyjnie).
2. Tryb offline: wpis KPIR powstaje NATYCHMIAST z pustą kolumną 3 (numer
   KSeF jeszcze nieznany) — miesiąc jest ZAMYKANY (symulacja upływu czasu
   do zamknięcia okresu), a mimo to dosłanie później wypełnia kolumnę 3
   przez `kpir.zamkniecie.uzupelnij_nr_ksef` — jedyny dozwolony wyjątek
   od blokady zamkniętego miesiąca z użyty tu wprost (nie nowy
   mechanizm).

Baza i eksport CSV to zawsze `tmp_path` — świadomie NIE prawdziwa
`dane/eliczydlo.db` ani `dane/eksport/`: sfingowana faktura testowa nie
ma prawa wylądować w prawdziwej księdze podatkowej."""

from __future__ import annotations

import csv
import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal

import httpx
import pytest

from eliczydlo.bledy import FakturyError, VatJpkError
from eliczydlo.core import db
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, DaneZaliczki, Podmiot, PozycjaFaktury
from eliczydlo.klienci import polecenia as klienci_polecenia
from eliczydlo.kpir import eksport as kpir_eksport
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.uslugi import faktury as uslugi_faktury
from tests.conftest import (
    kontekst_testowy,
    oznacz_podmiot,
    wstaw_rachunek_wlasny_domyslny,
)
from tests.test_faktury_rachunek_bankowy import _tekst_widoczny_w_pdf

_SESSREF = "INTEGRACJA-SESJA-1"
_UPOREF = "INTEGRACJA-UPO-1"
_KSEF_NUMBER = "1122003017-20260825-A1B2C3D4E5F6-AB"
_BL_REQUEST_ID = "INTEGRACJA-BL-REQUEST-1"

def _mock_handler(request: httpx.Request) -> httpx.Response:
    import base64
    from datetime import datetime, timedelta, timezone

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import Encoding
    from cryptography.x509.oid import NameOID

    path = request.url.path
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()

    if path.endswith("/auth/challenge"):
        return httpx.Response(200, json={"challenge": "MOCK"})
    if path.endswith("/auth/xades-signature"):
        return httpx.Response(
            200, json={"referenceNumber": "AUTHREF", "authenticationToken": {"token": "TOK"}}
        )
    if path.endswith("/auth/token/redeem"):
        return httpx.Response(
            200,
            json={
                "accessToken": {"token": "ACCESS", "validUntil": future},
                "refreshToken": {"token": "REFRESH", "validUntil": future},
            },
        )
    if path.endswith("/auth/AUTHREF"):
        return httpx.Response(200, json={"status": {"code": 200}})
    if path.endswith("/security/public-key-certificates"):
        klucz = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        nazwa = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Mock MF")])
        cert = (
            x509.CertificateBuilder()
            .subject_name(nazwa)
            .issuer_name(nazwa)
            .public_key(klucz.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
            .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
            .sign(klucz, hashes.SHA256())
        )
        return httpx.Response(
            200,
            json=[
                {
                    "usage": ["SymmetricKeyEncryption"],
                    "validFrom": "2026-01-01T00:00:00Z",
                    "certificate": base64.b64encode(cert.public_bytes(Encoding.DER)).decode(),
                }
            ],
        )
    if path.endswith("/sessions/online"):
        return httpx.Response(200, json={"referenceNumber": _SESSREF})
    if path.endswith(f"/sessions/online/{_SESSREF}/invoices"):
        return httpx.Response(200, json={})
    if path.endswith(f"/sessions/online/{_SESSREF}/close"):
        return httpx.Response(200, json={})
    if path.endswith(f"/sessions/{_SESSREF}/invoices"):
        return httpx.Response(200, json={"invoices": [{"ksefNumber": _KSEF_NUMBER}]})
    if path.endswith(f"/sessions/{_SESSREF}"):
        return httpx.Response(
            200,
            json={"status": {"code": 200, "description": "ok"}, "upo": {"pages": [{"referenceNumber": _UPOREF}]}},
        )
    if path.endswith(f"/sessions/{_SESSREF}/upo/{_UPOREF}"):
        return httpx.Response(200, content=b"<UPO xmlns='mock'>ok</UPO>", headers={"Content-Type": "application/xml"})
    if "/api/search/nip/" in path:
        # Biała lista VAT — `faktury.wystaw` woła ją ZAWSZE, niezależnie
        # od trybu (`online`/`offline`), więc ten sam `http=` mock musi ją
        # obsłużyć, inaczej trafia w prawdziwą sieć zablokowaną w testach.
        return httpx.Response(
            200,
            json={
                "result": {
                    "requestId": _BL_REQUEST_ID,
                    "requestDateTime": "2026-08-25T09:00:00",
                    "subject": {
                        "name": "Gmina Testowa",
                        "statusVat": "Czynny",
                        "workingAddress": "ul. Urzędowa 5, 00-002 Testowo",
                        "accountNumbers": [],
                    },
                }
            },
        )
    raise AssertionError(f"Nieoczekiwane zapytanie w mocku: {request.method} {path}")

@pytest.fixture
def conn(tmp_path):
    from eliczydlo.kpir import model as kpir_model

    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    # Remanent początkowy jest wymagany przed jakimkolwiek księgowaniem
    # — dokładnie ten sam wymóg co w produkcji, wartość 0
    # dopuszczalna (firma bez towarów i materiałów na dzień rozpoczęcia).
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()

@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
            },
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )

_SPRZEDAWCA = Podmiot(
    nip="1122003017",
    nazwa="kowalski.example Jan Kowalski",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)

def test_lista_ryczaltu_czyta_profil_i_zamkniecie_raz_na_dzien_i_miesiac(monkeypatch):
    """Ryczałt, 30 faktur z jednym dniem przychodu (25.08.2026). Forma po dniu i zamknięcie po miesiącu są czytane
    raz, a nie na każdy wiersz, i wynik nie zmienia się od tego: faktury ryczzałtowe nie mają braku KPiR."""
    from eliczydlo.podatki import profil as podatki_profil
    from eliczydlo.uslugi import zamkniecie_okresu

    wywolania = {"forma": 0, "zamkniecie": 0}

    def forma(_conn, _dzien):
        wywolania["forma"] += 1
        return True

    def zamkniety(_cfg, _conn, _miesiac):
        wywolania["zamkniecie"] += 1
        return False

    monkeypatch.setattr(podatki_profil, "forma_ryczalt_dnia", forma)
    monkeypatch.setattr(zamkniecie_okresu, "czy_miesiac_zamkniety", zamkniety)

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE w (faktura_id INTEGER, numer TEXT, rok INTEGER, data_wystawienia TEXT, data_sprzedazy TEXT, "
        "usluga_okresowa INTEGER, koryguje_fakture_id INTEGER, typ_korekty INTEGER, status TEXT, nr_ksef TEXT, "
        "netto TEXT, nabywca_nip TEXT, nabywca_nazwa TEXT, nabywca_kod_kraju TEXT, potwierdzono_9a INTEGER, "
        "brak_kpir INTEGER, brak_rejestru_vat INTEGER)"
    )
    conn.executemany(
        "INSERT INTO w VALUES (?, ?, 2026, '2026-08-25', '2026-08-25', 0, NULL, NULL, 'przyjeta', NULL, '100.00', "
        "'1111111111', 'Odbiorca', 'PL', 0, 1, 0)",
        [(numer, f"FV/2026/{numer}") for numer in range(1, 31)],
    )
    wiersze = conn.execute("SELECT * FROM w ORDER BY faktura_id").fetchall()

    wynik = uslugi_faktury._faktury_z_wierszy(None, conn, wiersze)

    assert len(wynik) == 30
    assert wywolania == {"forma": 1, "zamkniecie": 1}
    assert all(not f.brak_kpir and not f.miesiac_zamkniety for f in wynik)


def _zbuduj_dane(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Testowa usługa integracyjna",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1234.56"),
                stawka_vat="zw",
            ),
        ),
    )

def _wiersz_csv(sciezka, numer_faktury: str) -> dict:
    with sciezka.open(encoding="utf-8", newline="") as f:
        for wiersz in csv.DictReader(f):
            if numer_faktury in wiersz["Opis zdarzenia gospodarczego"]:
                return wiersz
    raise AssertionError(f"Brak wiersza dla {numer_faktury} w {sciezka}")

def test_faktura_online_ladowana_do_kpir_z_numerem_ksef_w_kolumnie_3(conn, cfg, tmp_path):
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
        )
    assert wynik.nr_ksef == _KSEF_NUMBER

    dane = _zbuduj_dane(wynik.numer)
    wpis_id = uslugi_faktury.zaksieguj_przychod_z_faktury(cfg, conn, wynik, dane, potwierdzono_9a=False)

    sciezka_csv = tmp_path / "kpir-2026.csv"
    kpir_eksport.eksportuj_kpir(conn, 2026, sciezka_csv)
    wiersz = _wiersz_csv(sciezka_csv, wynik.numer)

    print(f"\n--- WIERSZ kpir-2026.csv dla {wynik.numer} ---\n{wiersz}\n")

    assert wiersz["Numer identyfikujący fakturę wystawioną przy użyciu KSeF"] == _KSEF_NUMBER
    assert wiersz["Wartość sprzedanych towarów i usług"] == "1234.56"
    assert wiersz["Razem przychód"] == "1234.56"
    assert wiersz["Identyfikator podatkowy kontrahenta (z kodem kraju)"] == "PL1111111111"

    conn.row_factory = sqlite3.Row
    kpir_wiersz = conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
    assert kpir_wiersz["zrodlo_typ"] == "faktura_sprzedazy"
    assert kpir_wiersz["zrodlo_id"] == wynik.faktura_id

def test_faktura_offline_ksieguje_sie_natychmiast_z_pusta_kol3_i_dosylka_uzupelnia_ja_mimo_zamknietego_miesiaca(
    conn, cfg, tmp_path
):
    # Tryb offline nie dotyka KSeF, ale `bialalista.sprawdz` jest krokiem
    # 3 orkiestracji NIEZALEŻNIE od trybu (patrz docstring modułu
    # `faktury/wystaw.py`), więc wciąż trzeba podstawić `http`.
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_wystawienia,
        )
    assert wynik.nr_ksef is None
    assert wynik.status == "offline"

    dane = _zbuduj_dane(wynik.numer)
    wpis_id = uslugi_faktury.zaksieguj_przychod_z_faktury(cfg, conn, wynik, dane, potwierdzono_9a=False)

    sciezka_csv = tmp_path / "kpir-2026-v1.csv"
    kpir_eksport.eksportuj_kpir(conn, 2026, sciezka_csv)
    wiersz = _wiersz_csv(sciezka_csv, wynik.numer)
    assert wiersz["Numer identyfikujący fakturę wystawioną przy użyciu KSeF"] == ""

    # Miesiąc zamykany PRZED dosłaniem — przypadek brzegowy:
    # ("kolumna 3 uzupełnia się później").
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-08")
    assert kpir_zamkniecie.czy_zamkniety(conn, "2026-08") is True

    # Dosłanie (symulowane bezpośrednio — mechanizm sieciowy jest już
    # dowiedziony testem `test_ksef_dosylka.py`) odnajduje numer KSeF i
    # woła DOKŁADNIE ten sam wyjątek co uzupełnienie kol. 3 z.
    kpir_zamkniecie.uzupelnij_nr_ksef(conn, wpis_id, "DOSLANY-KSEF-9999")

    sciezka_csv_v2 = tmp_path / "kpir-2026-v2.csv"
    kpir_eksport.eksportuj_kpir(conn, 2026, sciezka_csv_v2)
    wiersz_po = _wiersz_csv(sciezka_csv_v2, wynik.numer)

    print(f"\n--- WIERSZ kpir-2026.csv PRZED dosyłką: kol3='' ---")
    print(f"--- WIERSZ kpir-2026.csv PO dosyłce (miesiąc zamknięty): {wiersz_po} ---\n")

    assert wiersz_po["Numer identyfikujący fakturę wystawioną przy użyciu KSeF"] == "DOSLANY-KSEF-9999"
    # Wszystkie inne kolumny — bez zmian, uzupełnienie dotyczy WYŁĄCZNIE kol. 3.
    assert wiersz_po["Wartość sprzedanych towarów i usług"] == wiersz["Wartość sprzedanych towarów i usług"]

def test_awaria_ksiegowania_wycofuje_wszystko_ale_zostawia_slad(conn, cfg, monkeypatch, kontekst):
    """Sedno: faktura poszła do KSeF, a księgowanie padło.

    Do były to trzy niezależne commity — awaria po drugim zostawiała
    przychód w KPIR bez wpisu w rejestrze VAT, czyli deklarację niezgodną
    z księgą, bez żadnego sygnału. Teraz księgowanie jest niepodzielne:
    albo całe, albo żadne. Ślad porażki ma jednak PRZEŻYĆ wycofanie, bo
    faktura w KSeF została i ktoś musi się nią zająć.
    """
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        monkeypatch.setattr(
            uslugi_faktury.rv_model,
            "zasilanie_sprzedaz",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("rejestr VAT padł")),
        )
        # Faktura jest już w KSeF: awaria po wysyłce wraca WYNIKIEM z zastrzeżeniem, nie wyjątkiem
        # (AGENTS, reguła 8). Wyjątek nie wychodzi poza usługę, bo mogłby zostać wzięty za nieudaną wysyłkę.
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )

    assert wynik.nie_dokonczono is not None
    assert "rejestr VAT padł" in wynik.nie_dokonczono
    assert _KSEF_NUMBER in wynik.nie_dokonczono
    assert "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE" in wynik.nie_dokonczono
    assert wynik.kpir_wpis_id is None
    assert wynik.rejestr_vat_id is None
    assert wynik.sciezka_pdf is None
    assert wynik.wystawienie.nr_ksef == _KSEF_NUMBER

    conn.row_factory = sqlite3.Row

    # Nic z księgowania nie został — ani wpisu KPiR, ani wiersza rejestru VAT, ani ścieżki PDF.
    # (Jedyny wpis w księdze to remanent początkowy z fikstury.)
    assert (
        conn.execute(
            "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
        ).fetchone()[0]
        == 0
    )
    assert (
        conn.execute(
            "SELECT count(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (wynik.wystawienie.faktura_id,)
        ).fetchone()[0]
        == 0
    )
    faktura = conn.execute("SELECT * FROM faktura_sprzedazy").fetchone()
    assert faktura["sciezka_pdf"] is None

    # Faktura W KSEF ZOSTAŁA — i ślad o tym też.
    assert faktura["nr_ksef"] == _KSEF_NUMBER
    # Ten wpis zapisuje sama operacja przy wycofaniu (`zapisz_probe`), więc przetrwa rollback.
    slad_porazki = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE operacja = 'faktura_zaksiegowanie.nieudana'"
    ).fetchone()
    assert slad_porazki is not None, "nieudane księgowanie faktury z KSeF musi zostawić ślad"
    assert _KSEF_NUMBER in slad_porazki["dane_przed"]
    assert "rejestr VAT padł" in slad_porazki["dane_po"]
    # I wpis, który ma mówić właścicielowi, co zrobić: numer KSeF i stan zapisu.
    slad_zastrzezenia = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE operacja = 'faktura_zaksiegowanie.nie_dokonczono'"
    ).fetchone()
    assert slad_zastrzezenia is not None
    assert _KSEF_NUMBER in slad_zastrzezenia["dane_po"]

def _wystaw_z_awaria_po_wysylce(conn, cfg, monkeypatch, zbuduj=_zbuduj_dane, rok=2026) -> int:
    """Odtwarza tryb awarii nr 2 przez PRAWDZIWĄ awarię, nie przez
    ręczne kasowanie wierszy.

    Faktura idzie do KSeF (wysyłka ma własną transakcję i zostaje
    zatwierdzona), a dopiero zasilenie rejestru VAT wybucha — więc
    transakcja księgująca wycofuje się w całości. Zostaje dokładnie ten
    stan, o który chodzi: faktura w rejestrze krajowym, księgi puste.
    """

    def wybuchnij(*a, **kw):
        raise RuntimeError("symulacja awarii tuż po wysyłce do KSeF")

    monkeypatch.setattr(uslugi_faktury.rv_model, "zasilanie_sprzedaz", wybuchnij)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            zbuduj,
            rok=rok,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst_testowy("wystaw_i_zaksieguj"),
        )

    # Faktura jest już w KSeF: awaria po wysyłce wraca wynikiem z numerem, a nie wyjątkiem (AGENTS, reguła 8).
    assert wynik.nie_dokonczono is not None and "symulacja awarii" in wynik.nie_dokonczono
    assert _KSEF_NUMBER in wynik.nie_dokonczono
    assert wynik.kpir_wpis_id is None and wynik.rejestr_vat_id is None

    monkeypatch.undo()

    conn.row_factory = sqlite3.Row
    faktura = conn.execute("SELECT * FROM faktura_sprzedazy").fetchone()
    assert faktura["nr_ksef"] == _KSEF_NUMBER, "wysyłka miała się zatwierdzić"
    return int(faktura["id"])

def test_awaria_po_wysylce_zostawia_fakture_wykrywalna(conn, cfg, monkeypatch):
    faktura_id = _wystaw_z_awaria_po_wysylce(conn, cfg, monkeypatch)

    braki = uslugi_faktury.niezaksiegowane(cfg, conn)
    assert [f.faktura_id for f in braki] == [faktura_id]

    f = braki[0]
    assert f.brak_kpir and f.brak_rejestru_vat
    assert f.nr_ksef == _KSEF_NUMBER
    assert f.netto == Decimal("1234.56")
    assert f.miesiac == "2026-08"
    assert f.miesiac_zamkniety is False
    assert "KPiR" in f.czego_brakuje and "VAT" in f.czego_brakuje

def test_dokonczenie_faktury_bez_zapisanych_oznaczen_odmawia_przed_wpisem_kpir(conn, cfg, monkeypatch, kontekst):
    """Faktura sprzed migracji 0316 (GTU i TP NULL), bez rejestru VAT i bez wpisu KPiR. Bez podanych oznaczeń
    dokończenie odmawia kodem `rejestr_vat.gtu_nieznane` PRZED wpisem KPiR: księgi zostają puste, a faktura
    dalej jest na liście do domknięcia."""
    faktura_id = _wystaw_z_awaria_po_wysylce(conn, cfg, monkeypatch)
    conn.execute("UPDATE faktura_sprzedazy SET gtu = NULL, tp = NULL WHERE id = ?", (faktura_id,))
    conn.commit()

    with pytest.raises(VatJpkError) as blad:
        uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert blad.value.kod == "rejestr_vat.gtu_nieznane"
    assert "--gtu" in str(blad.value) and "--tp" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_sprzedaz").fetchone()[0] == 0
    assert [f.faktura_id for f in uslugi_faktury.niezaksiegowane(cfg, conn)] == [faktura_id]


def test_dokonczenie_z_podanymi_oznaczeniami_zapisuje_je_przy_fakturze_i_zasila_rejestr(
    conn, cfg, monkeypatch, kontekst
):
    """Faktura bez zapisanych oznaczeń dostaje podane: GTU_12 i bez TP. Oznaczenia zostają przy fakturze
    i niesie je rejestr VAT (GTU_12 = 1, TP = 0)."""
    faktura_id = _wystaw_z_awaria_po_wysylce(conn, cfg, monkeypatch)
    conn.execute("UPDATE faktura_sprzedazy SET gtu = NULL, tp = NULL WHERE id = ?", (faktura_id,))
    conn.commit()

    wynik = uslugi_faktury.dokoncz_ksiegowanie(
        cfg, conn, faktura_id, kontekst=kontekst, gtu=frozenset({"12"}), tp=False
    )

    assert wynik.kpir_wpis_id is not None and wynik.rejestr_vat_id is not None
    faktura = conn.execute("SELECT gtu, tp FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    assert (faktura["gtu"], faktura["tp"]) == ("12", 0)
    rejestr = conn.execute(
        "SELECT gtu_12, tp FROM rejestr_vat_sprzedaz WHERE id = ?", (wynik.rejestr_vat_id,)
    ).fetchone()
    assert (rejestr["gtu_12"], rejestr["tp"]) == (1, 0)
    assert uslugi_faktury.niezaksiegowane(cfg, conn) == []


def test_dokonczenie_podane_inne_niz_zapisane_odmawia_bez_zapisu(conn, cfg, monkeypatch, kontekst):
    """Zapisane przy wystawieniu oznaczenia obowiązują: podany GTU_12 przy zapisanym braku GTU to odmowa
    kodem `rejestr_vat.oznaczenia_sprzeczne`, zanim cokolwiek trafi do KPiR albo rejestru VAT."""
    faktura_id = _wystaw_z_awaria_po_wysylce(conn, cfg, monkeypatch)
    conn.execute("UPDATE faktura_sprzedazy SET gtu = '', tp = 0 WHERE id = ?", (faktura_id,))
    conn.commit()

    with pytest.raises(VatJpkError) as blad:
        uslugi_faktury.dokoncz_ksiegowanie(
            cfg, conn, faktura_id, kontekst=kontekst, gtu=frozenset({"12"}), tp=False
        )

    assert blad.value.kod == "rejestr_vat.oznaczenia_sprzeczne"
    assert "GTU zapisane brak, podane 12" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_sprzedaz").fetchone()[0] == 0


def test_dokonczenie_ksiegowania_domyka_oba_braki(conn, cfg, monkeypatch, kontekst):
    faktura_id = _wystaw_z_awaria_po_wysylce(conn, cfg, monkeypatch)

    # Brak argumentu `http` nie jest przeoczeniem: ta ścieżka NIE MOŻE
    # dotknąć KSeF-u, bo faktura już tam jest. Gdyby kiedyś zaczęła,
    # test wywali się na braku klienta, a nie po cichu wyśle duplikat.
    wynik = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert wynik.kpir_wpis_id is not None
    assert wynik.rejestr_vat_id is not None
    assert uslugi_faktury.niezaksiegowane(cfg, conn) == []

    conn.row_factory = sqlite3.Row
    wpis = conn.execute(
        "SELECT * FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
    ).fetchone()
    assert wpis["kol3_nr_ksef"] == _KSEF_NUMBER
    assert wpis["kol11_razem_przychod"] == "1234.56"
    assert wpis["zrodlo_id"] == faktura_id

def _zbuduj_na_przelomie_roku(numer: str) -> DaneFaktury:
    """Sprzedaż 31.12.2026, faktura 5.01.2027. Przychód należy do 2026 (art. 14 ust. 1c PIT)."""
    return replace(_zbuduj_dane(numer), data_sprzedazy=date(2026, 12, 31), data_wystawienia=date(2027, 1, 5))


def test_dokonczenie_sprzedazy_z_grudnia_wystawionej_w_styczniu_ksieguje_rok_przychodu(
    conn, cfg, monkeypatch, kontekst
):
    """Numer faktury jest z 2027 (`--rok 2027`), ale przychód i wpis KPiR są z 2026.

    Domknięcie podawało rok numeracji, więc odmawiało z `kpir.miesiac_inny_rok`
    i zostawiało brak i w KPiR, i w rejestrze VAT. Oczekiwane wartości liczone ręcznie:
    netto 1234,56 zł, miesiąc przychodu 2026-12 (dzień przychodu 31.12.2026).
    """
    faktura_id = _wystaw_z_awaria_po_wysylce(
        conn, cfg, monkeypatch, zbuduj=_zbuduj_na_przelomie_roku, rok=2027
    )

    wynik = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert wynik.kpir_wpis_id is not None
    assert wynik.rejestr_vat_id is not None
    assert uslugi_faktury.niezaksiegowane(cfg, conn) == []

    conn.row_factory = sqlite3.Row
    wpis = conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)).fetchone()
    assert (wpis["rok"], wpis["miesiac"]) == (2026, "2026-12")
    assert Decimal(wpis["kol9_wartosc_sprzedanych_towarow"]) == Decimal("1234.56")
    assert wpis["zrodlo_id"] == faktura_id


def test_dokonczenie_eksportuje_rok_wpisu_kpir_i_rok_numeru(conn, cfg, monkeypatch, kontekst):
    """Ten sam przypadek: wpis KPiR w 2026, numer FV/2027/…. Eksport musi objąć oba lata, inaczej plik
    PKPiR za 2026 nie dostaje wpisu z 31.12. Ręcznie: netto 1234,56 zł, lata eksportu {2026, 2027}."""
    faktura_id = _wystaw_z_awaria_po_wysylce(
        conn, cfg, monkeypatch, zbuduj=_zbuduj_na_przelomie_roku, rok=2027
    )
    lata: list[int] = []
    monkeypatch.setattr(uslugi_faktury, "eksportuj_po_zmianie", lambda cfg_, conn_, rok: lata.append(rok) or [])

    uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert sorted(set(lata)) == [2026, 2027]


def test_wystawienie_eksportuje_rok_wpisu_kpir_i_rok_numeru(conn, cfg, monkeypatch, kontekst):
    """Zwykła droga wystawienia tej samej faktury (sprzedaż 31.12.2026, wystawienie 5.01.2027, numer FV/2027/…):
    wpis KPiR 2026-12 z netto 1234,56 zł, eksport obu lat {2026, 2027}."""
    lata: list[int] = []
    monkeypatch.setattr(uslugi_faktury, "eksportuj_po_zmianie", lambda cfg_, conn_, rok: lata.append(rok) or [])
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_na_przelomie_roku,
            rok=2027,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )

    assert wynik.kpir_wpis_id is not None
    assert tuple(conn.execute("SELECT rok, miesiac FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)).fetchone()) == (
        2026,
        "2026-12",
    )
    assert sorted(set(lata)) == [2026, 2027]


def test_dokonczenie_nie_dubluje_tego_co_juz_jest(conn, cfg, monkeypatch, kontekst):
    """Gdy brakuje tylko jednej strony, druga ma zostać nietknięta."""
    faktura_id = _wystaw_z_awaria_po_wysylce(conn, cfg, monkeypatch)
    uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    conn.row_factory = sqlite3.Row
    kpir_przed = conn.execute(
        "SELECT id FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
    ).fetchall()

    # Kasujemy wyłącznie wiersz rejestru VAT — to jest ten wąski wariant
    # trybu 2, w którym księga jest w porządku, a deklaracja nie.
    with transakcja(conn):
        conn.execute(
            "DELETE FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
            (faktura_id,),
        )

    braki = uslugi_faktury.niezaksiegowane(cfg, conn)
    assert len(braki) == 1
    assert braki[0].brak_kpir is False
    assert braki[0].brak_rejestru_vat is True

    wynik = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)
    assert wynik.kpir_wpis_id is None, "wpis KPiR istniał, nie wolno go powielić"
    assert wynik.rejestr_vat_id is not None

    kpir_po = conn.execute(
        "SELECT id FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
    ).fetchall()
    assert [w["id"] for w in kpir_po] == [w["id"] for w in kpir_przed]

def test_nieznana_faktura_nie_udaje_sukcesu(conn, cfg, kontekst):
    with pytest.raises(uslugi_faktury.FakturyError):
        uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, 9999, kontekst=kontekst)

def test_faktura_zaksiegowana_normalnie_nie_trafia_na_liste(conn, cfg, kontekst):
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )

    assert uslugi_faktury.niezaksiegowane(cfg, conn) == []

def test_wystaw_i_zaksieguj_przenosi_rachunek_do_pdf_nie_tylko_do_wystaw(conn, cfg, kontekst):
    """`uslugi.faktury.wystaw_i_zaksieguj` woła `zbuduj_dane` PONOWNIE po
    `faktury.wystaw.wystaw` (patrz komentarz przy `replace` w tym
    module) — świeża instancja `DaneFaktury`, o istnieniu rozwiązanego
    rachunku (`wynik.rachunek_iban`) nie wiedząca, bo `zbuduj_dane` nie
    dostaje `wynik`. Bez DRUGIEGO `replace` w tym miejscu PDF (i
    `WynikWystawieniaIZaksiegowania.dane` zwracane wołającemu) dostałyby
    `DaneFaktury` bez rachunku, mimo że `wystaw` już go rozwiązał i
    zapisał do bazy oraz do XML KSeF.

    Zmierzone mutacją: wyłączenie tego DRUGIEGO `replace` (ten w
    `wystaw`, zostaje nietknięty) nie czerwieni ŻADNEGO
    dotychczasowego testu w tym pliku ani w `test_faktury_rachunek_bankowy.py`
    — ten test istnieje właśnie po to, żeby czerwienił."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )

    assert wynik.dane.rachunek_iban == "PL61109010140000071219812874"
    assert wynik.dane.rachunek_bank == "Bank Testowy"

    tresc_pdf = _tekst_widoczny_w_pdf(wynik.sciezka_pdf)
    assert b"PL61 1090 1014 0000 0712 1981 2874" in tresc_pdf  # IBAN w grupach po cztery
    assert b"Bank Testowy" in tresc_pdf

def _zbuduj_zaliczke(numer: str) -> DaneFaktury:
    """Zaliczka na zamówienie 1000,00 zł netto (23%): zapłata 123,00 zł brutto."""
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Projekt instalacji",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="23",
            ),
        ),
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("123.00"), stawka="23", data_otrzymania=date(2026, 8, 25)),
    )


def test_zaliczka_przez_usluge_bez_kpir_z_wierszem_vat_z_kwot_zaliczki(conn, cfg, kontekst):
    """ZAL przez `wystaw_i_zaksieguj(seria="ZAL")`: numer z serii ZAL, brak
    wpisu w KPiR (zaliczka nie jest przychodem, art. 14 ust. 3 pkt 1 ustawy o
    PIT), wiersz rejestru VAT z kwot zaliczki w miesiącu otrzymania (netto 100,00,
    podatek 23,00; K_P = 123,00 × 23 / 123 = 23,00, liczone ręcznie)."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_zaliczke,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
            seria="ZAL",
        )

    assert wynik.dane.numer == "ZAL/2026/1"
    assert wynik.kpir_wpis_id is None
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
    ).fetchone()[0] == 0
    conn.row_factory = sqlite3.Row
    rejestr = conn.execute(
        "SELECT okres, k_19, k_20 FROM rejestr_vat_sprzedaz WHERE id = ?",
        (wynik.rejestr_vat_id,),
    ).fetchone()
    assert (rejestr["okres"], rejestr["k_19"], rejestr["k_20"]) == ("2026-08", "100.00", "23.00")


def test_zaliczka_w_serii_fv_jest_odmowa(conn, cfg, kontekst):
    """Treść zaliczki przy serii FV to błąd: program nie zamienia jej po cichu
    na zwykłą fakturę (`wystaw.py`, sprawdzenie zgodności serii)."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        with pytest.raises(FakturyError, match="serii"):
            uslugi_faktury.wystaw_i_zaksieguj(
                cfg,
                conn,
                _zbuduj_zaliczke,
                rok=2026,
                nabywca_nip="1111111111",
                tryb="online",
                srodowisko="test",
                http=client,
                kontekst=kontekst,
                seria="FV",
            )

    # Odmowa idzie przed rezerwacją numeru i przed wysyłką: nie ma ani faktury, ani próby KSeF.
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_ksef").fetchone()[0] == 0


def _dane_z_przelomem(numer: str) -> DaneFaktury:
    """Usługa wykonana 28.09, faktura wystawiona 20.10 — przypadek
    przewodni wprost z założeń."""
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 10, 20),
        data_sprzedazy=date(2026, 9, 28),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=Podmiot(
            nip="1111111111",
            nazwa="Gmina Testowa",
            adres_l1="ul. Urzędowa 5",
            adres_l2="00-002 Testowo",
        ),
        tryb_vat="zwolniony_113",
        usluga_budowlana=True,
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa budowlana",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1234.56"),
                stawka_vat="zw",
            ),
        ),
    )

def test_przelom_miesiaca_rozdziela_ksiege_i_deklaracje(conn, cfg, kontekst):
    """Jedna faktura, dwa miesiące: przychód PIT za wrzesień (dzień
    wykonania, art. 14 ust. 1c), obowiązek VAT za październik (dzień
    wystawienia przy usłudze budowlanej, art. 19a ust. 5 pkt 3 lit. a).

    Do program robił odwrotnie w obu rejestrach naraz — księgował
    przychód po dacie wystawienia, a rejestr VAT zasilał po dacie
    sprzedaży. Ten test padłby wtedy dwa razy."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _dane_z_przelomem_vat,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )

    conn.row_factory = sqlite3.Row
    wpis = conn.execute(
        "SELECT * FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)
    ).fetchone()
    assert wpis["miesiac"] == "2026-09"
    assert wpis["data_zdarzenia"] == "2026-09-28"

    rejestr = conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE id = ?", (wynik.rejestr_vat_id,)
    ).fetchone()
    assert rejestr["okres"] == "2026-10"

def _dane_z_przelomem_vat(numer: str) -> DaneFaktury:
    """Ta sama usługa budowlana co `_dane_z_przelomem`, ale na rzecz czynnego podatnika VAT (23%).
    Obowiązek wystawienia faktury istnieje tylko tu (art. 106b ust. 1), więc przełom miesiąca jest
    testem znacznika budowlanego."""
    return replace(
        _dane_z_przelomem(numer),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa budowlana",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1234.56"),
                stawka_vat="23",
            ),
        ),
    )


def test_zwolniona_usluga_budowlana_nie_przesuwa_vat_na_wystawienie(conn, cfg, kontekst):
    """Sprzedaż zwolniona z art. 113 nie ma obowiązku wystawienia faktury (art. 106b ust. 2), więc znacznik
    usługi budowlanej nie wiąże: art. 19a ust. 5 pkt 3 lit. a odnosi się tylko do art. 106b ust. 1.
    Zasada ogólna (art. 19a ust. 1) każe liczyć obowiązek VAT z dnia wykonania 28.09, czyli za wrzesień."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _dane_z_przelomem,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )

    conn.row_factory = sqlite3.Row
    rejestr = conn.execute(
        "SELECT okres FROM rejestr_vat_sprzedaz WHERE id = ?", (wynik.rejestr_vat_id,)
    ).fetchone()
    assert rejestr["okres"] == "2026-09"


def test_bez_znacznika_budowlanego_vat_idzie_za_wykonaniem(conn, cfg, kontekst):
    """Zasada ogólna (art. 19a ust. 1) — ta sama faktura bez znacznika
    usługi budowlanej trafia do VAT-u za wrzesień, nie za październik.

    Znacznik ma więc realny skutek, a nie jest ozdobą w bazie."""

    def dane(numer: str) -> DaneFaktury:
        return replace(_dane_z_przelomem(numer), usluga_budowlana=False)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )

    conn.row_factory = sqlite3.Row
    rejestr = conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE id = ?", (wynik.rejestr_vat_id,)
    ).fetchone()
    assert rejestr["okres"] == "2026-09"
    assert (
        conn.execute(
            "SELECT miesiac FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)
        ).fetchone()[0]
        == "2026-09"
    )


# --- korekty i rozliczenie zaliczki przez usługę: KSeF w atrapie, KPiR, rejestr VAT, PDF ---

def _wystaw_zaliczke_przez_usluge(conn, cfg, kontekst):
    """ZAL 123,00 zł brutto przy 23% (zamówienie 1000,00 zł netto) przez `wystaw_i_zaksieguj`."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_zaliczke,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
            seria="ZAL",
        )
    return wynik


def _zbuduj_rozliczenie(zaliczki):
    """Rozliczenie zamówienia z zaliczką: pozostało 1107,00 zł brutto (netto 900,00, VAT 207,00)."""

    def zbuduj(numer: str) -> DaneFaktury:
        return replace(_zbuduj_zaliczke(numer), zaliczka=None, rozliczone_zaliczki=zaliczki)

    return zbuduj


def _wystaw_rozliczenie_przez_usluge(conn, cfg, kontekst, zal):
    zaliczki = uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal.wystawienie.faktura_id,))
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_rozliczenie(zaliczki),
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
            seria="ROZ",
            zaliczki_ids=(zal.wystawienie.faktura_id,),
        )
    return wynik


def test_korekta_zaliczki_przez_usluge_bez_kpir_z_roznica_w_rejestrze_i_pdf(conn, cfg, kontekst):
    """KOR_ZAL przez `koryguj_i_zaksieguj`: zaliczka 123,00 zł brutto (netto 100,00, VAT 23,00)
    zmieniona na 369,00 zł (K_P = 369 × 23 / 123 = 69,00, netto 300,00). Różnica netto +200,00,
    VAT +46,00, liczone ręcznie. Zaliczka nie jest przychodem, więc nie ma wpisu w KPiR.
    PDF pokazuje kwotę przed i po korekcie."""
    zal = _wystaw_zaliczke_przez_usluge(conn, cfg, kontekst)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        kor = uslugi_faktury.koryguj_i_zaksieguj(
            cfg,
            conn,
            kontekst=kontekst,
            numer_korygowanej=zal.dane.numer,
            nowa_kwota_zaplaty=Decimal("369.00"),
            przyczyna="Zwiekszenie zaliczki",
            typ_korekty=2,
            data_wystawienia=date(2026, 8, 25),
            dzisiaj=date(2026, 8, 25),
            srodowisko="test",
            http=client,
        )

    assert kor.dane.korekta.rodzaj_korygowanej == "ZAL"
    assert kor.kpir_wpis_id is None
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
    ).fetchone()[0] == 0
    conn.row_factory = sqlite3.Row
    rejestr = conn.execute(
        "SELECT okres, k_19, k_20 FROM rejestr_vat_sprzedaz WHERE id = ?",
        (kor.rejestr_vat_id,),
    ).fetchone()
    assert (rejestr["okres"], rejestr["k_19"], rejestr["k_20"]) == ("2026-08", "200.00", "46.00")
    tresc_pdf = _tekst_widoczny_w_pdf(kor.sciezka_pdf)
    assert b"123,00" in tresc_pdf  # zaliczka przed korektą (P_15ZK)
    assert b"369,00" in tresc_pdf  # zaliczka po korekcie


def test_rozliczenie_przez_usluge_wnosi_do_kpir_pelne_netto_a_do_vat_reszte(conn, cfg, kontekst):
    """ROZ przez `wystaw_i_zaksieguj(seria="ROZ")`: zamówienie 1230,00 zł brutto minus zaliczka
    123,00 zł = 1107,00 zł do zapłaty, czyli netto 900,00 i VAT 207,00 (jedna stawka, proporcja
    oczywista). KPiR wnosi pełne netto zamówienia 1000,00 (art. 14 ust. 3 pkt 1 PIT), rejestr VAT
    resztę 900,00 i 207,00."""
    zal = _wystaw_zaliczke_przez_usluge(conn, cfg, kontekst)
    roz = _wystaw_rozliczenie_przez_usluge(conn, cfg, kontekst, zal)

    assert roz.dane.netto == Decimal("900.00")
    assert roz.dane.vat == Decimal("207.00")
    assert roz.dane.netto_do_przychodu == Decimal("1000.00")
    assert roz.kpir_wpis_id is not None
    conn.row_factory = sqlite3.Row
    wpis = conn.execute(
        "SELECT kol11_razem_przychod FROM kpir_wpis WHERE id = ?", (roz.kpir_wpis_id,)
    ).fetchone()
    assert wpis["kol11_razem_przychod"] == "1000.00"
    rejestr = conn.execute(
        "SELECT okres, k_19, k_20 FROM rejestr_vat_sprzedaz WHERE id = ?",
        (roz.rejestr_vat_id,),
    ).fetchone()
    assert (rejestr["okres"], rejestr["k_19"], rejestr["k_20"]) == ("2026-08", "900.00", "207.00")


def test_korekta_rozliczenia_przez_usluge_zmienia_kpir_i_rejestr_o_roznice_zamowienia(conn, cfg, kontekst):
    """KOR_ROZ przez `koryguj_i_zaksieguj`: zamówienie zmniejszone z 1000,00 do 800,00 zł netto,
    zaliczka bez zmian. Pozostało do zapłaty z 1107,00 do 861,00 zł brutto (netto 700,00, VAT
    161,00), różnica netto −200,00, VAT −46,00. KPiR dostaje różnicę PEŁNEGO netto zamówienia
    (−200,00), a nie różnicę kwoty pozostałej do VAT."""
    zal = _wystaw_zaliczke_przez_usluge(conn, cfg, kontekst)
    roz = _wystaw_rozliczenie_przez_usluge(conn, cfg, kontekst, zal)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        kor = uslugi_faktury.koryguj_i_zaksieguj(
            cfg,
            conn,
            kontekst=kontekst,
            numer_korygowanej=roz.dane.numer,
            nowe_netto={1: Decimal("800.00")},
            przyczyna="Zmniejszenie zamowienia",
            typ_korekty=2,
            data_wystawienia=date(2026, 8, 25),
            dzisiaj=date(2026, 8, 25),
            srodowisko="test",
            http=client,
        )

    assert kor.dane.korekta.rodzaj_korygowanej == "ROZ"
    assert kor.dane.netto == Decimal("-200.00")
    assert kor.dane.vat == Decimal("-46.00")
    assert kor.dane.netto_do_przychodu == Decimal("-200.00")
    conn.row_factory = sqlite3.Row
    wpis = conn.execute(
        "SELECT kol11_razem_przychod FROM kpir_wpis WHERE id = ?", (kor.kpir_wpis_id,)
    ).fetchone()
    assert wpis["kol11_razem_przychod"] == "-200.00"
    rejestr = conn.execute(
        "SELECT okres, k_19, k_20 FROM rejestr_vat_sprzedaz WHERE id = ?",
        (kor.rejestr_vat_id,),
    ).fetchone()
    assert (rejestr["okres"], rejestr["k_19"], rejestr["k_20"]) == ("2026-08", "-200.00", "-46.00")
    tresc_pdf = _tekst_widoczny_w_pdf(kor.sciezka_pdf)
    assert b"107,00" in tresc_pdf  # pozostało przed korektą (P_15ZK)
    assert b"861,00" in tresc_pdf  # pozostało po korekcie


# --- adapter ZAL i ROZ: jedyna droga dla okna, strony i CLI -------------------------


def _zbuduj_zamowienie(numer: str) -> DaneFaktury:
    """Zam\u00f3wienie bez zaliczki: adapter do\u0142\u0105cza kwot\u0119 zaliczki (ZAL) albo list\u0119 zaliczek (ROZ)."""
    return replace(_zbuduj_zaliczke(numer), zaliczka=None)


def test_adapter_wystawia_zal_i_roz_jak_dwa_wywolania_uslugi_w_kpir_jdg(conn, cfg, kontekst):
    """`klienci.polecenia.wystaw_zaliczke_lub_rozliczenie` daje ten sam skutek co `wystaw_i_zaksieguj`:
    ZAL bez wpisu KPiR, ROZ z pe\u0142nym netto zam\u00f3wienia 1000,00 w KPiR i reszt\u0105 900,00 / 207,00 w rejestrze."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        zal = klienci_polecenia.wystaw_zaliczke_lub_rozliczenie(
            cfg,
            conn,
            _zbuduj_zamowienie,
            kontekst=kontekst,
            rodzaj="ZAL",
            rok=2026,
            nabywca_nip="1111111111",
            srodowisko="test",
            zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("123.00"), stawka="23", data_otrzymania=date(2026, 8, 25)),
            http=client,
        )
        roz = klienci_polecenia.wystaw_zaliczke_lub_rozliczenie(
            cfg,
            conn,
            _zbuduj_zamowienie,
            kontekst=kontekst,
            rodzaj="ROZ",
            rok=2026,
            nabywca_nip="1111111111",
            srodowisko="test",
            zaliczki_ids=(zal.wystawienie.faktura_id,),
            http=client,
        )

    assert zal.dane.numer == "ZAL/2026/1"
    assert zal.kpir_wpis_id is None
    assert roz.dane.numer == "ROZ/2026/1"
    assert roz.dane.netto == Decimal("900.00")
    assert roz.dane.vat == Decimal("207.00")
    assert roz.kpir_wpis_id is not None

    conn.row_factory = sqlite3.Row
    wpis = conn.execute("SELECT kol11_razem_przychod FROM kpir_wpis WHERE id = ?", (roz.kpir_wpis_id,)).fetchone()
    assert wpis["kol11_razem_przychod"] == "1000.00"
    rejestr = conn.execute(
        "SELECT okres, k_19, k_20 FROM rejestr_vat_sprzedaz WHERE id = ?", (roz.rejestr_vat_id,)
    ).fetchone()
    assert (rejestr["okres"], rejestr["k_19"], rejestr["k_20"]) == ("2026-08", "900.00", "207.00")


def test_adapter_odmawia_zlego_zestawu_przed_numeracja(conn, cfg, kontekst):
    """ZAL bez kwoty zaliczki i ROZ bez listy zaliczek odmawiaj\u0105 PRZED rezerwacj\u0105 numeru:
    po odmowie w bazie nie ma \u017cadnej faktury sprzeda\u017cy."""
    with pytest.raises(FakturyError, match="kwoty zaliczki"):
        klienci_polecenia.wystaw_zaliczke_lub_rozliczenie(
            cfg,
            conn,
            _zbuduj_zamowienie,
            kontekst=kontekst,
            rodzaj="ZAL",
            rok=2026,
            nabywca_nip="1111111111",
            srodowisko="test",
        )
    with pytest.raises(FakturyError, match="listy zaliczek"):
        klienci_polecenia.wystaw_zaliczke_lub_rozliczenie(
            cfg,
            conn,
            _zbuduj_zamowienie,
            kontekst=kontekst,
            rodzaj="ROZ",
            rok=2026,
            nabywca_nip="1111111111",
            srodowisko="test",
        )
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0
