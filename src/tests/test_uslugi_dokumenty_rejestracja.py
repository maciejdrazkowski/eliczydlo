"""`uslugi.dokumenty` — rejestracja pliku i wiązanie dokumentu z encją.

Scieżka zapisywana w rejestrze ma być bezwzględna, bo reszta programu (okno, strona, `kopia_dla_wpisu`)
czyta ją z dysku niezależnie od katalogu, z którego wywołano polecenie. Kwota brutto ma być liczbą,
bo kolumna `kwota_brutto` jest tekstowa i zły zapis przeszedłby po cichu do zestawień. Ręczne wiązanie
dokumentu odmawia encji innego rodzaju, zanim zapisze cokolwiek."""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import DokumentyError
from eliczydlo.core import db
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from tests.stare_fikstury import oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _rejestruj(conn: sqlite3.Connection, plik: Path, kontekst, **dane) -> int:
    wynik = uslugi_dokumenty.zarejestruj_plik(
        conn, plik, rodzaj="faktura_zakupu", kontekst=kontekst, **dane
    )
    return wynik.dokument_id


def _pole(conn: sqlite3.Connection, dokument_id: int, kolumna: str):
    return conn.execute(f"SELECT {kolumna} FROM dokument WHERE id = ?", (dokument_id,)).fetchone()[0]


def test_wzgledna_sciezka_zapisuje_sciezke_bezwzgledna(conn, tmp_path, kontekst, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "faktura.pdf").write_bytes(b"tresc-faktury-wzglednej")

    dokument_id = _rejestruj(conn, Path("faktura.pdf"), kontekst)

    assert _pole(conn, dokument_id, "sciezka") == str((tmp_path / "faktura.pdf").resolve())


@pytest.mark.parametrize(
    "wpisana, zapisana",
    [("6000,00", "6000.00"), ("1 234,56", "1234.56"), ("1230.00", "1230.00")],
)
def test_kwota_brutto_zapisuje_sie_jako_liczba(conn, tmp_path, kontekst, wpisana, zapisana):
    plik = tmp_path / "kwota.pdf"
    plik.write_bytes(f"tresc-{wpisana}".encode())

    dokument_id = _rejestruj(conn, plik, kontekst, kwota_brutto=wpisana)

    assert _pole(conn, dokument_id, "kwota_brutto") == zapisana


@pytest.mark.parametrize("zla_kwota", ["abc", "12,5,0", "kwota"])
def test_kwota_brutto_nie_liczba_to_odmowa_bez_wpisu(conn, tmp_path, kontekst, zla_kwota):
    plik = tmp_path / "zla-kwota.pdf"
    plik.write_bytes(b"tresc-zla-kwota")

    with pytest.raises(ValueError):
        _rejestruj(conn, plik, kontekst, kwota_brutto=zla_kwota)

    assert conn.execute("SELECT count(*) FROM dokument").fetchone()[0] == 0


@pytest.mark.parametrize("zla_data", ["09.10.2026", "2026-13-01"])
def test_data_dokumentu_w_zlym_zapisie_to_odmowa_bez_wpisu(conn, tmp_path, kontekst, zla_data):
    plik = tmp_path / "zla-data.pdf"
    plik.write_bytes(b"tresc-zla-data")

    with pytest.raises(ValueError):
        _rejestruj(conn, plik, kontekst, data_dokumentu=zla_data)

    assert conn.execute("SELECT count(*) FROM dokument").fetchone()[0] == 0


def test_dokument_zakupu_nie_wiaze_sie_z_faktura_sprzedazy(conn, tmp_path, kontekst):
    """Dokument typu faktura_zakupu nie zostaje powiązany z fakturą sprzedaży nr 1: odmowa przed zapisem,
    bez wiersza w rejestrze i bez zmiany powiązania dokumentu."""
    plik = tmp_path / "zakup-z-wrzesnia.pdf"
    plik.write_bytes(b"zakup-do-powiazania")
    dokument_id = _rejestruj(conn, plik, kontekst)

    with pytest.raises(DokumentyError) as blad:
        uslugi_dokumenty.powiaz_z_encja(
            conn, dokument_id, encja_typ="faktura_sprzedazy", encja_id=1, kontekst=kontekst
        )

    assert blad.value.kod == "dokumenty.rodzaj_nie_pasuje"
    assert _pole(conn, dokument_id, "encja_typ") is None
    assert _pole(conn, dokument_id, "encja_id") is None


def test_lista_encji_do_powiazania_pokazuje_tylko_rodzaj_pasujacy_do_dokumentu(conn, tmp_path, kontekst):
    """Okno pokazuje do wyboru tylko encje, które `powiaz_z_encja` przyjmie. Dla dokumentu zakupu: faktura zakupu
    z numerem, kontrahentem, datą i kwotą z jej tabeli (1 000,00 + 230,00 = 1 230,00 zł). Faktura sprzedaży na liście nie
    pojawia się nawet wtedy, gdy istnieje. Wybrana z listy encja przechodzi zapis."""
    from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy
    from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu

    plik = tmp_path / "zakup-do-listy.pdf"
    plik.write_bytes(b"zakup-do-listy")
    dokument_id = _rejestruj(conn, plik, kontekst)
    faktura_zakupu = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-09-10")
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))

    zakupy = uslugi_dokumenty.encje_do_powiazania(
        conn, rodzaj_dokumentu="faktura_zakupu", encja_typ="faktura_zakupu"
    )

    assert zakupy.razem == 1
    assert zakupy.ucieta is False
    assert [(e.encja_id, e.numer, e.kontrahent, e.data, e.kwota, e.waluta) for e in zakupy.pozycje] == [
        (faktura_zakupu, "F/1", "Dostawca Sp. z o.o.", "2026-09-10", Decimal("1230.00"), "PLN")
    ]
    assert (
        uslugi_dokumenty.encje_do_powiazania(
            conn, rodzaj_dokumentu="faktura_zakupu", encja_typ="faktura_sprzedazy"
        ).pozycje
        == ()
    )

    uslugi_dokumenty.powiaz_z_encja(
        conn, dokument_id, encja_typ="faktura_zakupu", encja_id=zakupy.pozycje[0].encja_id, kontekst=kontekst
    )
    assert _pole(conn, dokument_id, "encja_id") == faktura_zakupu


def test_lista_encji_ucieta_do_500_podaje_razem_i_zostawia_najnowsze(conn):
    """Lista do wyboru ucina do 500 pozycji, ale nie po cichu: `razem` to 501, `ucieta` jest prawdziwe, a na
    górze są najnowsze (najwyższy id przy równej dacie). Bez `COUNT` okno nie miałoby z czego policzyć różnicy."""
    from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu

    ostatni = 0
    for i in range(501):
        ostatni = _dodaj_fakture_zakupu(
            conn, nr_ksef=f"9999999999-{i:08d}-ABCDEF123456-A1", netto="10.00", vat="2.30", data="2026-09-10"
        )

    lista = uslugi_dokumenty.encje_do_powiazania(
        conn, rodzaj_dokumentu="faktura_zakupu", encja_typ="faktura_zakupu"
    )

    assert lista.razem == 501
    assert lista.ucieta is True
    assert len(lista.pozycje) == 500
    assert lista.pozycje[0].encja_id == ostatni


def test_numer_ze_spacja_na_brzegu_wykrywa_duplikat_z_numerem_bez_spacji(conn, tmp_path, kontekst):
    """Ten sam numer od tego samego kontrahenta: raz z białą spacją na końcu z maila, raz bez, NIP raz z myślnikami.
    Oba zapisy po obcięciu dają „FV 12/2026” i NIP „5250000000”, więc drugi zapis dostaje ostrzeżenie o możliwym
    duplikacie. Przed poprawką „FV 12/2026 ” nie zgadzało się z „FV 12/2026” i ostrzeżenia nie było (0 zamiast 1)."""
    pierwszy = tmp_path / "pierwszy.pdf"
    pierwszy.write_bytes(b"pierwsza-kopia-z-maila")
    drugi = tmp_path / "drugi.pdf"
    drugi.write_bytes(b"druga-kopia-z-ksef")
    _rejestruj(conn, pierwszy, kontekst, numer_dokumentu="FV 12/2026 ", kontrahent_nip="525-000-00-00")

    wynik = uslugi_dokumenty.zarejestruj_plik(
        conn,
        drugi,
        rodzaj="faktura_zakupu",
        kontekst=kontekst,
        numer_dokumentu="FV 12/2026",
        kontrahent_nip="5250000000",
    )

    assert len(wynik.ostrzezenia) == 1
    assert _pole(conn, wynik.dokument_id, "numer_dokumentu") == "FV 12/2026"
    assert _pole(conn, wynik.dokument_id, "kontrahent_nip") == "5250000000"


def test_powiazany_dokument_nie_przepina_sie_po_cichu_na_inna_encje(conn, tmp_path, kontekst):
    """C211#7: dokument zakupu już powiązany z fakturą zakupu A (netto 1000,00 zł + VAT 230,00 zł = brutto 1230,00 zł)
    nie przepina się na fakturę B tego samego rodzaju, bo literówka w `--encja-id` przepięłaby dowód na obcy wiersz.
    Odmowa `dokumenty.juz_powiazany` przed zapisem: powiązanie zostaje na A, kwota dokumentu bez zmian.
    Ponowne wskazanie A przechodzi (to nie przepięcie). Przed poprawką wywołanie na B przechodziło i encja_id == B."""
    from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu

    plik = tmp_path / "przepiecie.pdf"
    plik.write_bytes(b"zakup-przepiecie")
    dokument_id = _rejestruj(conn, plik, kontekst, kwota_brutto="1230.00")
    faktura_a = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-09-10")
    faktura_b = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20260911-ABCDEF123456-B2", netto="1000.00", vat="230.00", data="2026-09-11"
    )
    uslugi_dokumenty.powiaz_z_encja(
        conn, dokument_id, encja_typ="faktura_zakupu", encja_id=faktura_a, kontekst=kontekst
    )

    with pytest.raises(DokumentyError) as blad:
        uslugi_dokumenty.powiaz_z_encja(
            conn, dokument_id, encja_typ="faktura_zakupu", encja_id=faktura_b, kontekst=kontekst
        )

    assert blad.value.kod == "dokumenty.juz_powiazany"
    assert _pole(conn, dokument_id, "encja_typ") == "faktura_zakupu"
    assert _pole(conn, dokument_id, "encja_id") == faktura_a
    assert _pole(conn, dokument_id, "kwota_brutto") == "1230.00"

    uslugi_dokumenty.powiaz_z_encja(
        conn, dokument_id, encja_typ="faktura_zakupu", encja_id=faktura_a, kontekst=kontekst
    )
    assert _pole(conn, dokument_id, "encja_id") == faktura_a
