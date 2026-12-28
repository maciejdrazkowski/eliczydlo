"""`uslugi.dokumenty.porownaj_duplikat`/`oznacz_duplikat`/
`oznacz_nie_duplikat` — uzupełniają `mozliwe_duplikaty_okresu` (wykrywacz
par-kandydatów). Duplikaty dokumentów są
warunkiem blokującym zamknięcie miesiąca (`kpir.zamkniecie.
zamknij_miesiac`), a bez tych trzech funkcji użytkownik nie miałby czym
tej blokady zdjąć.

Nacisk tych testów jest tam, gdzie leży cała trudność:
rozstrzygnięcie jest kluczowane PARĄ dokumentów, nie pojedynczym
dokumentem — bo jeden dokument bywa kandydatem w kilku niezależnych
parach naraz (`itertools.combinations` w `mozliwe_duplikaty_okresu`), i
odrzucenie jednej pary jako fałszywy trop nie ma prawa po cichu zamknąć
innej pary tego samego dokumentu."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.dokumenty import model
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from tests.conftest import kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _plik(tmp_path: Path, nazwa: str, tresc: bytes) -> Path:
    sciezka = tmp_path / nazwa
    sciezka.write_bytes(tresc)
    return sciezka


def _dokument(
    conn,
    tmp_path: Path,
    nazwa_pliku: str,
    *,
    numer_dokumentu: str = "FZ/2026/1",
    kontrahent_nip: str = "1111111111",
    data_dokumentu: str | None = "2026-08-05",
    kwota_brutto: str = "1230.00",
    tresc: bytes | None = None,
) -> int:
    sciezka = _plik(tmp_path, nazwa_pliku, tresc or nazwa_pliku.encode("utf-8"))
    wynik = uslugi_dokumenty.zarejestruj_plik(
        conn,
        sciezka,
        rodzaj="faktura_zakupu",
        kontekst=kontekst_testowy("test-duplikaty"),
        numer_dokumentu=numer_dokumentu,
        kontrahent_nip=kontrahent_nip,
        data_dokumentu=data_dokumentu,
        kwota_brutto=Decimal(kwota_brutto),
    )
    return wynik.dokument_id


# --- porownaj_duplikat ----------------------------------------------------


def test_porownaj_duplikat_pokazuje_zgodne_i_rozne_pola(conn, tmp_path):
    a = _dokument(conn, tmp_path, "a.pdf", data_dokumentu="2026-08-05")
    b = _dokument(conn, tmp_path, "b.xml", data_dokumentu="2026-08-06")

    porownanie = uslugi_dokumenty.porownaj_duplikat(conn, a, b)

    assert porownanie.dokument_a.id == a
    assert porownanie.dokument_b.id == b
    assert "data_dokumentu" in porownanie.roznice
    assert "data_dokumentu" not in porownanie.zgodne_pola
    assert "numer_dokumentu" in porownanie.zgodne_pola
    assert "kontrahent_nip" in porownanie.zgodne_pola
    assert "kwota_brutto" in porownanie.zgodne_pola


def test_porownaj_duplikat_identyczne_pola_wszystkie_zgodne(conn, tmp_path):
    a = _dokument(conn, tmp_path, "a.pdf")
    b = _dokument(conn, tmp_path, "b.xml")

    porownanie = uslugi_dokumenty.porownaj_duplikat(conn, a, b)

    assert porownanie.roznice == ()


def test_porownaj_duplikat_odrzuca_nieistniejacy_dokument(conn, tmp_path):
    a = _dokument(conn, tmp_path, "a.pdf")
    with pytest.raises(ValueError, match="Nie ma dokumentu"):
        uslugi_dokumenty.porownaj_duplikat(conn, a, 999)


# --- oznacz_duplikat: nie kasuje, nie zmienia wierszy `dokument` ----------


def test_oznacz_duplikat_nie_rusza_wierszy_dokument(conn, tmp_path):
    """Sedno wymogu #2 zadania: dowód księgowy, na który powołuje się
    wpis w KPiR, ma zostać nietknięty — rozstrzygnięcie jest osobnym
    faktem o relacji, nie właściwością żadnego z dwóch wierszy."""
    a = _dokument(conn, tmp_path, "a.pdf")
    b = _dokument(conn, tmp_path, "b.xml")
    przed_a = model.po_id(conn, a)
    przed_b = model.po_id(conn, b)

    uslugi_dokumenty.oznacz_duplikat(
        conn, a, b, kontekst=kontekst_testowy("test-duplikaty")
    )

    assert model.po_id(conn, a) == przed_a
    assert model.po_id(conn, b) == przed_b
    assert conn.execute("SELECT COUNT(*) FROM dokument").fetchone()[0] == 2


def test_oznacz_duplikat_zapisuje_dziennik_zdarzen(conn, tmp_path):
    a = _dokument(conn, tmp_path, "a.pdf")
    b = _dokument(conn, tmp_path, "b.xml")

    uslugi_dokumenty.oznacz_duplikat(
        conn, a, b, kontekst=kontekst_testowy("test-duplikaty")
    )

    wpis = conn.execute(
        "SELECT operacja FROM dziennik_zdarzen "
        "WHERE operacja = 'duplikat_dokumentu_oznaczony'"
    ).fetchone()
    assert wpis is not None


def test_oznacz_duplikat_widoczne_przez_rozstrzygniecie_pary(conn, tmp_path):
    a = _dokument(conn, tmp_path, "a.pdf")
    b = _dokument(conn, tmp_path, "b.xml")

    uslugi_dokumenty.oznacz_duplikat(
        conn, a, b, kontekst=kontekst_testowy("test-duplikaty")
    )

    assert uslugi_dokumenty.rozstrzygniecie_pary(conn, a, b) == "duplikat"
    # Kolejność argumentów nie ma znaczenia — para jest znormalizowana.
    assert uslugi_dokumenty.rozstrzygniecie_pary(conn, b, a) == "duplikat"


def test_oznacz_duplikat_kolejnosc_argumentow_trafia_w_te_sama_pare(conn, tmp_path):
    a = _dokument(conn, tmp_path, "a.pdf")
    b = _dokument(conn, tmp_path, "b.xml")

    uslugi_dokumenty.oznacz_duplikat(
        conn, b, a, kontekst=kontekst_testowy("test-duplikaty")
    )  # celowo odwrócona kolejność (duplikat_z_id, dokument_id)

    assert conn.execute("SELECT COUNT(*) FROM rozstrzygniecie_duplikatu").fetchone()[0] == 1
    assert uslugi_dokumenty.rozstrzygniecie_pary(conn, a, b) == "duplikat"


def test_oznacz_duplikat_odrzuca_pare_z_samym_soba(conn, tmp_path):
    a = _dokument(conn, tmp_path, "a.pdf")
    with pytest.raises(ValueError, match="sam ze sobą"):
        uslugi_dokumenty.oznacz_duplikat(
            conn, a, a, kontekst=kontekst_testowy("test-duplikaty")
        )


def test_oznacz_duplikat_odrzuca_nieistniejacy_dokument_i_nic_nie_zapisuje(conn, tmp_path):
    a = _dokument(conn, tmp_path, "a.pdf")
    with pytest.raises(ValueError, match="Nie ma dokumentu"):
        uslugi_dokumenty.oznacz_duplikat(
            conn, a, 999, kontekst=kontekst_testowy("test-duplikaty")
        )
    assert conn.execute("SELECT COUNT(*) FROM rozstrzygniecie_duplikatu").fetchone()[0] == 0


# --- oznacz_nie_duplikat: trwałe, dotyczy PARY nie dokumentu --------------


def test_oznacz_nie_duplikat_jest_trwale(conn, tmp_path):
    a = _dokument(conn, tmp_path, "a.pdf", data_dokumentu="2026-08-05")
    b = _dokument(conn, tmp_path, "b.xml", data_dokumentu="2026-08-06")

    uslugi_dokumenty.oznacz_nie_duplikat(
        conn, a, b, kontekst=kontekst_testowy("test-duplikaty")
    )

    assert uslugi_dokumenty.rozstrzygniecie_pary(conn, a, b) == "nie_duplikat"
    nierozstrzygniete = uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(
        conn, okres="2026-08"
    )
    assert nierozstrzygniete == []


def test_oznacz_nie_duplikat_nie_rusza_wierszy_dokument(conn, tmp_path):
    a = _dokument(conn, tmp_path, "a.pdf")
    b = _dokument(conn, tmp_path, "b.xml")
    przed_a = model.po_id(conn, a)
    przed_b = model.po_id(conn, b)

    uslugi_dokumenty.oznacz_nie_duplikat(
        conn, a, b, kontekst=kontekst_testowy("test-duplikaty")
    )

    assert model.po_id(conn, a) == przed_a
    assert model.po_id(conn, b) == przed_b


def test_oznacz_nie_duplikat_zapisuje_dziennik_zdarzen(conn, tmp_path):
    a = _dokument(conn, tmp_path, "a.pdf")
    b = _dokument(conn, tmp_path, "b.xml")

    uslugi_dokumenty.oznacz_nie_duplikat(
        conn, a, b, kontekst=kontekst_testowy("test-duplikaty")
    )

    wpis = conn.execute(
        "SELECT operacja FROM dziennik_zdarzen "
        "WHERE operacja = 'duplikat_dokumentu_odrzucony'"
    ).fetchone()
    assert wpis is not None


def test_decyzja_da_sie_zmienic_bez_dublowania_wiersza(conn, tmp_path):
    """Pomyłkowe kliknięcie nie ma być bez wyjścia: nowe wywołanie na tej
    samej parze NADPISUJE poprzedni werdykt, jeden wiersz na parę."""
    a = _dokument(conn, tmp_path, "a.pdf")
    b = _dokument(conn, tmp_path, "b.xml")

    uslugi_dokumenty.oznacz_nie_duplikat(
        conn, a, b, kontekst=kontekst_testowy("test-duplikaty")
    )
    assert uslugi_dokumenty.rozstrzygniecie_pary(conn, a, b) == "nie_duplikat"

    uslugi_dokumenty.oznacz_duplikat(
        conn, a, b, kontekst=kontekst_testowy("test-duplikaty")
    )
    assert uslugi_dokumenty.rozstrzygniecie_pary(conn, a, b) == "duplikat"
    assert conn.execute("SELECT COUNT(*) FROM rozstrzygniecie_duplikatu").fetchone()[0] == 1


def test_dziennik_wskazuje_wiersz_rozstrzygniecia_pary_nadpisanej(conn, tmp_path):
    """Decyzja nadpisująca poprzednią na tej samej parze (UPSERT z UPDATE) zapisuje w dzienniku id WŁAŚCIWEGO
    wiersza pary. Przed poprawką `lastrowid` zostawał z ostatniego INSERT-u, czyli z innej pary albo wpisu dziennika,
    i dziennik wskazywał obcy wiersz."""
    a, b, c, d = (_dokument(conn, tmp_path, nazwa) for nazwa in ("a.pdf", "b.xml", "c.pdf", "d.xml"))
    kontekst = kontekst_testowy("test-duplikaty")
    uslugi_dokumenty.oznacz_duplikat(conn, a, b, kontekst=kontekst)
    uslugi_dokumenty.oznacz_duplikat(conn, c, d, kontekst=kontekst)

    uslugi_dokumenty.oznacz_nie_duplikat(conn, a, b, kontekst=kontekst)

    wiersz_pary = conn.execute(
        "SELECT id FROM rozstrzygniecie_duplikatu WHERE dokument_a_id = ? AND dokument_b_id = ?",
        (min(a, b), max(a, b)),
    ).fetchone()[0]
    encja_ostatniego = conn.execute(
        "SELECT encja_id FROM dziennik_zdarzen WHERE encja = 'rozstrzygniecie_duplikatu' ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert encja_ostatniego == wiersz_pary


# --- sedno zadania: rozstrzygnięcie dotyczy PARY, nie dokumentu -----------


def test_dokument_odrzucony_w_jednej_parze_moze_byc_duplikatem_w_innej(conn, tmp_path):
    """Trzy dokumenty o tym samym numerze i kontrahencie dają TRZY pary
    (A,B), (A,C), (B,C) — `itertools.combinations` w
    `mozliwe_duplikaty_okresu`. Odrzucenie pary (A,B) jako fałszywy trop
    NIE MA PRAWA po cichu zamknąć pary (A,C), która wciąż czeka na
    rozstrzygnięcie."""
    a = _dokument(conn, tmp_path, "a.pdf", data_dokumentu="2026-08-05")
    b = _dokument(conn, tmp_path, "b.xml", data_dokumentu="2026-08-05")
    c = _dokument(conn, tmp_path, "c.pdf", data_dokumentu="2026-08-05")

    wszystkie = uslugi_dokumenty.mozliwe_duplikaty_okresu(conn, okres="2026-08")
    pary_id = {frozenset((x.id, y.id)) for x, y in wszystkie}
    assert pary_id == {frozenset((a, b)), frozenset((a, c)), frozenset((b, c))}

    uslugi_dokumenty.oznacz_nie_duplikat(
        conn, a, b, kontekst=kontekst_testowy("test-duplikaty")
    )

    nierozstrzygniete = uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(
        conn, okres="2026-08"
    )
    nierozstrzygniete_id = {frozenset((x.id, y.id)) for x, y in nierozstrzygniete}
    assert nierozstrzygniete_id == {frozenset((a, c)), frozenset((b, c))}
    assert frozenset((a, b)) not in nierozstrzygniete_id


def test_nierozstrzygniete_duplikaty_okresu_filtruje_obie_strony_werdyktu(conn, tmp_path):
    """Dla dokumentów bez wpisu w księdze obie decyzje zamykają sprawę pary: `'duplikat'` i
    `'nie_duplikat'` znikają z `nierozstrzygniete_duplikaty_okresu`. Wyjątek, gdy oba mają wpis
    w księdze i werdykt to `'duplikat'`, pokrywa `test_uslugi_rozliczenie_duplikaty_bramka.py`."""
    a = _dokument(conn, tmp_path, "a.pdf", data_dokumentu="2026-08-05")
    b = _dokument(conn, tmp_path, "b.xml", data_dokumentu="2026-08-05")
    c = _dokument(conn, tmp_path, "c.pdf", data_dokumentu="2026-08-05")

    uslugi_dokumenty.oznacz_duplikat(
        conn, a, b, kontekst=kontekst_testowy("test-duplikaty")
    )
    uslugi_dokumenty.oznacz_nie_duplikat(
        conn, a, c, kontekst=kontekst_testowy("test-duplikaty")
    )

    nierozstrzygniete = uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(
        conn, okres="2026-08"
    )
    nierozstrzygniete_id = {frozenset((x.id, y.id)) for x, y in nierozstrzygniete}
    assert nierozstrzygniete_id == {frozenset((b, c))}


def test_mozliwe_duplikaty_okresu_niezmienione_pokazuje_wszystko_zawsze(conn, tmp_path):
    """`mozliwe_duplikaty_okresu` (ISTNIEJĄCA funkcja) zostaje bez
    zmian — pokazuje WSZYSTKICH kandydatów, także już rozstrzygniętych.
    Tylko nowa `nierozstrzygniete_duplikaty_okresu` filtruje."""
    a = _dokument(conn, tmp_path, "a.pdf", data_dokumentu="2026-08-05")
    b = _dokument(conn, tmp_path, "b.xml", data_dokumentu="2026-08-05")

    uslugi_dokumenty.oznacz_nie_duplikat(
        conn, a, b, kontekst=kontekst_testowy("test-duplikaty")
    )

    wszystkie = uslugi_dokumenty.mozliwe_duplikaty_okresu(conn, okres="2026-08")
    assert len(wszystkie) == 1


def test_rozstrzygniecie_pary_none_gdy_nierozstrzygnieta(conn, tmp_path):
    a = _dokument(conn, tmp_path, "a.pdf")
    b = _dokument(conn, tmp_path, "b.xml")
    assert uslugi_dokumenty.rozstrzygniecie_pary(conn, a, b) is None


# --- okres: RRRR-MM z miesiącem 01-12 --------------------------------------


@pytest.mark.parametrize("okres", ["2026-9", "2026/09", "2026-13", "26-09", ""])
def test_zly_okres_odmawia_zamiast_pustej_listy_duplikatow(conn, tmp_path, okres):
    """Pary są w sierpniu 2026, a zapis `2026-9` (albo `2026/09`) nie trafia w żaden dokument. Bez odmowy
    lista wychodziłaby pusta i wyglądała jak „brak duplikatów”."""
    _dokument(conn, tmp_path, "a.pdf")
    _dokument(conn, tmp_path, "b.xml")

    with pytest.raises(NieprawidloweDaneError, match="RRRR-MM"):
        uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(conn, okres=okres)
