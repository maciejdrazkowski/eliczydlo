"""Faktura VAT RR w usłudze: wystawienie, zapłata i księgowanie (KPiR, rejestr VAT, JPK_V7M).

Trzy przypadki z zlecenia i odmowy. Kwoty policzone ręcznie z przepisu: zakup 10 t zboża po 1000 zł
netto (10 000 zł), zwrot 7 % = 700 zł (art. 146ef ust. 1 pkt 3 ustawy o VAT, stawka w rejestrze),
wartość z zwrotem 10 700 zł. Zapłata na rachunek rolnika daje odliczenie w miesiącu zapłaty (art. 116
ust. 6 i 7). Zapłata gotówką odbiera odliczenie. Termin zapłaty nie jest warunkiem w ustawie."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.jpk import v7m
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir.model import KpirError
from eliczydlo.uslugi import vat_rr
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, zasiej_zbieg_tytulow
from tests.test_jpk_v7m import _zapisz_config

RACHUNEK_ROLNIKA = "10203040506070809010111213"
INNY_RACHUNEK = "99203040506070809010111213"


@pytest.fixture
def cfg(tmp_path):
    plik = _zapisz_config(tmp_path)
    # Adres siedziby jest wymagany na wydruku faktury RR; program bez niego odmawia, nie zgaduje.
    tekst = plik.read_text(encoding="utf-8")
    plik.write_text(tekst.replace("[firma]\n", '[firma]\nadres = "ul. Testowa 1, 00-001 Testowo"\n', 1), encoding="utf-8")
    return core_config.wczytaj(sciezka_config=plik)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_podmiot(polaczenie)
    for rok in (2023, 2024, 2026, 2027):
        kpir_model.zapisz_remanent_poczatkowy(
            polaczenie, rok=rok, data_spisu=date(rok, 1, 4), wartosc=Decimal("0")
        )
    yield polaczenie
    polaczenie.close()


def _kontekst() -> Kontekst:
    return Kontekst.nowy(entity_id=NIP_TESTOWY, source="cli", reason="test: faktura VAT RR")


def _rolnik(conn: sqlite3.Connection, *, rachunek: str | None = RACHUNEK_ROLNIKA, wskazany: bool = False) -> int:
    return vat_rr.dodaj_rolnika(
        conn,
        kontekst=_kontekst(),
        nazwa="Jan Kowalski",
        adres="Wieś 1, 00-001 Wieś",
        pesel="44051401458",
        nip=None,
        rachunek=rachunek,
        data_oswiadczenia=date(2027, 1, 2),
        wskazany_w_ksef=wskazany,
    )


def _wystaw(cfg, conn, rolnik_id: int, **zmiany):
    dane = dict(
        rolnik_id=rolnik_id,
        data_nabycia=date(2027, 4, 15),
        data_wystawienia=date(2027, 4, 15),
        produkt="Pszenica konsumpcyjna",
        jednostka="t",
        ilosc="10",
        cena="1000",
        zwiazane_z_dostawa=True,
    )
    dane.update(zmiany)
    return vat_rr.wystaw_fakture(cfg, conn, kontekst=_kontekst(), **dane)


def _zaplac(cfg, conn, faktura_rr_id: int, **zmiany):
    dane = dict(
        faktura_rr_id=faktura_rr_id,
        data_zaplaty=date(2027, 4, 20),
        forma="przelew",
        rachunek=RACHUNEK_ROLNIKA,
    )
    dane.update(zmiany)
    return vat_rr.zaplac_fakture(cfg, conn, kontekst=_kontekst(), **dane)


def _rejestr(conn: sqlite3.Connection, numer: str) -> list[tuple]:
    return [
        tuple(w)
        for w in conn.execute(
            "SELECT r.okres, r.dokument_zakupu, r.prawo_do_odliczenia, r.k_42, r.k_43, r.bfk, r.dowod_zakupu "
            "FROM rejestr_vat_zakup r JOIN faktura_zakupu f ON f.id = r.faktura_zakupu_id WHERE f.numer_faktury = ?",
            (numer,),
        ).fetchall()
    ]


def _kpir_koszt(conn: sqlite3.Connection, miesiac: str) -> Decimal:
    return sum((Decimal(w[0]) for w in conn.execute(
        "SELECT kol12_zakup_towarow FROM kpir_wpis WHERE miesiac = ?", (miesiac,)
    ).fetchall()), Decimal("0"))


def _zakup_wiersze(xml: bytes) -> list[dict[str, str | None]]:
    korzen = etree.fromstring(xml)
    wynik = []
    for wiersz in korzen.iter():
        if etree.QName(wiersz).localname == "ZakupWiersz":
            wynik.append({etree.QName(c).localname: c.text for c in wiersz})
    return wynik


def _jpk(conn, cfg, okres: str) -> bytes:
    return v7m.generuj(conn, cfg, okres, data_wytworzenia=datetime(2027, 5, 25, 8, 0, 0)).xml_bytes


def test_przypadek_1_zaplata_na_rachunek_rolnika_daje_odliczenie_700_zl(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    assert wynik.numer == "RR/2027/0001"
    assert wynik.kwota_zwrotu == Decimal("700.00")
    assert wynik.wartosc_brutto == Decimal("10700.00")

    zaplata = _zaplac(cfg, conn, wynik.id)

    assert zaplata.ma_prawo_odliczenia
    assert zaplata.okres_vat == "2027-04"
    assert zaplata.koszt_kpir == Decimal("10000.00")
    assert _rejestr(conn, "RR/2027/0001") == [("2027-04", "VAT_RR", "pelne", "10000.00", "700.00", 1, "RR/2027/0001")]
    assert _kpir_koszt(conn, "2027-04") == Decimal("10000.00")

    wiersze = [w for w in _zakup_wiersze(_jpk(conn, cfg, "2027-04")) if w.get("DokumentZakupu") == "VAT_RR"]
    assert len(wiersze) == 1
    assert wiersze[0]["K_42"] == "10000.00"
    assert wiersze[0]["K_43"] == "700.00"
    assert wiersze[0]["BFK"] == "1"
    assert wiersze[0]["DowodZakupu"] == "RR/2027/0001"


def test_przypadek_2_zaplata_gotowka_odbiera_odliczenie_z_przepisem(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)

    zaplata = _zaplac(cfg, conn, wynik.id, forma="gotowka", rachunek=None)

    assert not zaplata.ma_prawo_odliczenia
    assert "art. 116 ust. 6 pkt 2" in zaplata.powod
    assert _rejestr(conn, "RR/2027/0001") == [("2027-04", "VAT_RR", "brak", None, None, 1, "RR/2027/0001")]
    # Bez odliczenia zwrot idzie w koszt: KPiR bierze brutto, 10 700 zł.
    assert _kpir_koszt(conn, "2027-04") == Decimal("10700.00")
    # Gotówka nie przechodzi przez wyciąg, więc zapłata jest zapisana osobno.
    kwota = conn.execute(
        "SELECT kwota FROM zaplata_bez_rachunku z JOIN faktura_zakupu f ON f.id = z.faktura_zakupu_id "
        "WHERE f.numer_faktury = ?",
        ("RR/2027/0001",),
    ).fetchone()
    assert Decimal(kwota[0]) == Decimal("10700.00")
    xml = _jpk(conn, cfg, "2027-04")
    wiersze = [w for w in _zakup_wiersze(xml) if w.get("DokumentZakupu") == "VAT_RR"]
    assert all("K_43" not in w for w in wiersze)


def test_przypadek_3_zaplata_po_dluzszym_czasie_nadal_daje_odliczenie(cfg, conn):
    """Ustawa nie wprowadza terminu zapłaty w art. 116 ust. 6, więc 20 dni po wystawieniu nie
    odbiera prawa. Zwrot wchodzi w okresie zapłaty, czyli w maju."""
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)

    zaplata = _zaplac(cfg, conn, wynik.id, data_zaplaty=date(2027, 5, 5))

    assert zaplata.ma_prawo_odliczenia
    assert zaplata.okres_vat == "2027-05"
    assert _rejestr(conn, "RR/2027/0001")[0][:3] == ("2027-05", "VAT_RR", "pelne")
    assert _kpir_koszt(conn, "2027-05") == Decimal("10000.00")


def test_rolnik_wskazany_w_ksef_blokuje_wystawienie_poza_ksef(cfg, conn):
    rolnik_id = _rolnik(conn, wskazany=True)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wystaw(cfg, conn, rolnik_id)
    assert blad.value.kod == "rr.rolnik_wskazany_w_ksef"
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr").fetchone()[0] == 0


def test_wystawienie_po_7_dniu_od_nabycia_jest_odmowa(cfg, conn):
    rolnik_id = _rolnik(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wystaw(cfg, conn, rolnik_id, data_wystawienia=date(2027, 4, 23))
    assert blad.value.kod == "rr.termin_wystawienia"
    # Siódmy dzień (22.04.2027) jeszcze się mieści.
    assert _wystaw(cfg, conn, rolnik_id, data_wystawienia=date(2027, 4, 22)).numer == "RR/2027/0001"


def test_brak_stawki_na_dzien_nabycia_jest_odmowa(cfg, conn):
    """Przed 1.01.2024 w rejestrze nie ma stawki zwrotu, więc program nie zgaduje."""
    rolnik_id = _rolnik(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2023, 5, 10), data_wystawienia=date(2023, 5, 10))
    assert blad.value.kod == "rr.brak_stawki"


def test_zaplata_przed_wystawieniem_jest_odmowa(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zaplac(cfg, conn, wynik.id, data_zaplaty=date(2027, 4, 10))
    assert blad.value.kod == "rr.zaplata_przed_wystawieniem"


def test_zaplata_na_obcy_rachunek_nie_daje_odliczenia(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    zaplata = _zaplac(cfg, conn, wynik.id, rachunek=INNY_RACHUNEK)
    assert not zaplata.ma_prawo_odliczenia
    assert "nie na rachunek bankowy rolnika" in zaplata.powod
    assert _rejestr(conn, "RR/2027/0001")[0][2] == "brak"


def test_rolnik_bez_rachunku_nie_blokuje_wystawienia_ale_odbiera_odliczenie(cfg, conn):
    rolnik_id = _rolnik(conn, rachunek=None)
    wynik = _wystaw(cfg, conn, rolnik_id)
    zaplata = _zaplac(cfg, conn, wynik.id)
    assert not zaplata.ma_prawo_odliczenia


def test_zaplata_w_innym_roku_niz_wystawienie_odmawia_bez_zapisu(cfg, conn):
    """KPiR liczy zakup w roku wystawienia. Zapłata w innym roku odmawia i nic nie zapisuje."""
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2027, 12, 20), data_wystawienia=date(2027, 12, 20))
    with pytest.raises(KpirError) as blad:
        _zaplac(cfg, conn, wynik.id, data_zaplaty=date(2028, 1, 5), rachunek=RACHUNEK_ROLNIKA)
    assert blad.value.kod == "kpir.rok_inny_niz_wystawienia"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert conn.execute("SELECT faktura_zakupu_id FROM faktura_rr WHERE id = ?", (wynik.id,)).fetchone()[0] is None


def test_druga_zaplata_tej_samej_faktury_jest_odmowa(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zaplac(cfg, conn, wynik.id)
    assert blad.value.kod == "rr.juz_zaplacona"


def test_pdf_i_lista_pokazuja_fakture_i_zaplate(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    przed = vat_rr.lista(conn, 2027)
    assert przed[0].ma_prawo_odliczenia is None
    _zaplac(cfg, conn, wynik.id)
    po = vat_rr.lista(conn, 2027)
    assert po[0].ma_prawo_odliczenia is True
    assert po[0].wartosc_brutto == "10700.00"

    sciezka = vat_rr.pdf(cfg, conn, faktura_rr_id=wynik.id)

    assert sciezka.name == "RR_2027_0001.pdf"
    assert sciezka.read_bytes().startswith(b"%PDF")
