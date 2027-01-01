"""Status osoby: prawo do emerytury lub renty i stopień niepełnosprawności w kodzie tytułu.

Zał. nr 24 cz. I pkt 2 i 3 rozporządzenia o dokumentach rozliczeniowych (DU 2026 poz. 518):
kod tytułu ma sześć znaków; piąty to ustalone prawo do emerytury (0 nie, 1 emerytura, 2 renta),
szósty to stopień niepełnosprawności (0 brak orzeczenia, 1-4 stopnie). Pracownik z umową
011000 i emeryturą z orzeczeniem znacznym (3) ma w DRA kod 011013.

Zakres składek się nie zmienia: u.s.u.s. (t.j. Dz.U. 2026 poz. 1474) w art. 6 ust. 1 i art. 9 nie
wyłącza emerytów ani rencistów z ubezpieczeń, więc status idzie tylko do kodu.
"""

from __future__ import annotations

from datetime import date

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zus as uslugi_zus
from tests.test_zus_kedu_platnika import (
    DZIS,
    PESEL_PRACOWNIK,
    _anna_zatwierdzona,
    _blok_rca,
    _cfg,
    _godziny_zlecenia,
    _lista,
    _lista_z_pozycjami,
    _pole,
    _profil_liniowy,
    _stopa,
    _umowa,
    _wlasciciel_jdg,
)


@pytest.fixture
def conn(tmp_path):
    from tests.stare_fikstury import oznacz_podmiot

    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _ustaw(
    cfg, conn, kontekst, *, prawo="emerytura", stopien="3", pesel=PESEL_PRACOWNIK, od_dnia_tekst="2026-11-01"
) -> None:
    uslugi_place.zapisz_status_osoby(
        cfg,
        conn,
        kontekst=kontekst,
        pesel_tekst=pesel,
        prawo_emerytury_renty=prawo,
        stopien_tekst=stopien,
        od_dnia_tekst=od_dnia_tekst,
    )


def _anna_ze_statusem(cfg, conn, kontekst, *, prawo: str, stopien: str) -> None:
    """Anna jak w `_anna_zatwierdzona`, ale status od 1.11.2026 wpisany przed zatwierdzeniem listy za listopad:
    zatwierdzona lista blokuje zmianę statusu na te miesiące, więc status idzie przed listą."""
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    _ustaw(cfg, conn, kontekst, prawo=prawo, stopien=stopien, od_dnia_tekst="2026-11-01")
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="6000.00",
        godziny_tekst=_godziny_zlecenia(conn, umowa_id, "6000.00"),
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def test_status_emeryta_trafia_do_kodu_w_dra(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="jdg")
    _profil_liniowy(conn)
    _wlasciciel_jdg(conn)
    _anna_ze_statusem(cfg, conn, kontekst, prawo="emerytura", stopien="3")

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    xml = etree.fromstring(wynik.xml)
    anna = _blok_rca(xml, PESEL_PRACOWNIK)
    assert _pole(anna, "k:B/k:p1/k:p1") == "0110"
    assert _pole(anna, "k:B/k:p1/k:p2") == "1"
    assert _pole(anna, "k:B/k:p1/k:p3") == "3"


def test_renta_bez_orzeczenia_daje_dwojke_i_zero(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="jdg")
    _profil_liniowy(conn)
    _wlasciciel_jdg(conn)
    _anna_ze_statusem(cfg, conn, kontekst, prawo="renta", stopien="0")

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    anna = _blok_rca(etree.fromstring(wynik.xml), PESEL_PRACOWNIK)
    assert _pole(anna, "k:B/k:p1/k:p2") == "2"
    assert _pole(anna, "k:B/k:p1/k:p3") == "0"


def test_bez_statusu_kod_jak_dotad(tmp_path, conn, kontekst):
    # Osoba bez wpisu na karcie ma w DRA 011000 jak przed zmianą (domyślne 0 0 z migracji 0148).
    cfg = _cfg(tmp_path, forma="jdg")
    _profil_liniowy(conn)
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    anna = _blok_rca(etree.fromstring(wynik.xml), PESEL_PRACOWNIK)
    assert _pole(anna, "k:B/k:p1/k:p2") == "0"
    assert _pole(anna, "k:B/k:p1/k:p3") == "0"


def test_status_zapisuje_karte_i_dziennik(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    _ustaw(cfg, conn, kontekst, prawo="emerytura", stopien="2")

    karta = conn.execute(
        "SELECT prawo_emerytury_renty, stopien_niepelnosprawnosci FROM ubezpieczony WHERE pesel = ?",
        (PESEL_PRACOWNIK,),
    ).fetchone()
    assert tuple(karta) == ("1", "2")
    wpisy = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'status_osoby_zapisany'"
    ).fetchone()[0]
    assert wpisy == 1


@pytest.mark.parametrize(
    ("prawo", "stopien", "komunikat"),
    [
        ("mieszane", "0", "Prawo do emerytury lub renty"),
        ("renta", "5", "Stopień niepełnosprawności"),
    ],
)
def test_zle_dane_statusu_odmawiaja_bez_zmiany_karty(tmp_path, conn, kontekst, prawo, stopien, komunikat):
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match=komunikat) as blad:
        _ustaw(cfg, conn, kontekst, prawo=prawo, stopien=stopien)
    assert blad.value.kod == "place.status"
    karta = conn.execute(
        "SELECT prawo_emerytury_renty, stopien_niepelnosprawnosci FROM ubezpieczony WHERE pesel = ?",
        (PESEL_PRACOWNIK,),
    ).fetchone()
    assert tuple(karta) == ("0", "0")


def test_status_od_srodka_miesiaca_odmawia(tmp_path, conn, kontekst):
    # Kod tytułu w DRA jest jeden na miesiąc: status od 15.11 nie mówi, który kod dostaje listopad. Odmowa bez wpisu.
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _ustaw(cfg, conn, kontekst, od_dnia_tekst="2026-11-15")
    assert blad.value.kod == "place.status"
    assert conn.execute("SELECT COUNT(*) FROM ubezpieczony_status_historia WHERE od_dnia = '2026-11-15'").fetchone() == (0,)


def test_zatwierdzona_lista_blokuje_status_wstecz(tmp_path, conn, kontekst):
    # Lista za listopad zatwierdzona bez statusu. Status od 1.11.2026 nie zmieni tej listy ani jej DRA: odmowa, karta bez zmian.
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _ustaw(cfg, conn, kontekst, prawo="emerytura", stopien="3", od_dnia_tekst="2026-11-01")
    assert blad.value.kod == "place.status"
    karta = conn.execute(
        "SELECT prawo_emerytury_renty, stopien_niepelnosprawnosci FROM ubezpieczony WHERE pesel = ?", (PESEL_PRACOWNIK,)
    ).fetchone()
    assert tuple(karta) == ("0", "0")


def test_status_od_grudnia_nie_zmienia_dra_za_listopadowa_pozycje(tmp_path, conn, kontekst):
    # Pozycja z listopada niesie status obowiązujący w listopadzie, czyli 0 0. Status od 1.12.2026 idzie na pozycje grudnia,
    # więc DRA za grudzień z listopadową pozycją pokazuje kod 011000 jak przed wpisem.
    cfg = _cfg(tmp_path, forma="jdg")
    _profil_liniowy(conn)
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)
    _ustaw(cfg, conn, kontekst, prawo="emerytura", stopien="3", od_dnia_tekst="2026-12-01")

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    anna = _blok_rca(etree.fromstring(wynik.xml), PESEL_PRACOWNIK)
    assert _pole(anna, "k:B/k:p1/k:p2") == "0"
    assert _pole(anna, "k:B/k:p1/k:p3") == "0"


def test_osoba_bez_umowy_odmawia(tmp_path, conn, kontekst):
    # PESEL z poprawną cyfrą kontrolną, którego nie ma w kartotece (1985-12-20, jak w innych testach).
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    with pytest.raises(NieprawidloweDaneError, match="Nie ma takiej osoby") as blad:
        _ustaw(cfg, conn, kontekst, pesel="85122000017")
    assert blad.value.kod == "place.osoba"


def test_status_od_czerwca_2026_idzie_do_rca_od_tego_miesiaca(tmp_path, conn, kontekst):
    # Anna z umową 011000 i statusem 0 0. Lista za marzec 2026 (wypłata 10.04.2026) zatwierdzona przed zmianą.
    # Emerytura ze stopniem 3 obowiązuje od 1.06.2026, więc marzec zostaje przy 011000, a czerwiec (wypłata 10.07.2026)
    # dostaje 011013: piąty znak 1 (emerytura), szósty 3 (znaczny). Okres DRA to miesiąc wypłaty, kody są w RCA.
    # Rok 2026, bo stawki FP, FS i FGŚP są w rejestrze reguł; na 2027 program odmawia DRA z należnym FP do ogłoszenia
    # ustawy budżetowej, a ten test sprawdza status, nie stawki.
    cfg = _cfg(tmp_path, forma="jdg")
    _profil_liniowy(conn)
    _wlasciciel_jdg(conn)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-03", wyplata="2026-04-10", numer="03/2026",
        pozycje=((umowa_id, "6000.00"),),
    )
    _ustaw(cfg, conn, kontekst, prawo="emerytura", stopien="3", od_dnia_tekst="2026-06-01")
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-06", wyplata="2026-07-10", numer="06/2026",
        pozycje=((umowa_id, "6000.00"),),
    )

    marzec = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-04", dzis=date(2026, 4, 10))
    anna_marzec = _blok_rca(etree.fromstring(marzec.xml), PESEL_PRACOWNIK)
    assert _pole(anna_marzec, "k:B/k:p1/k:p1") == "0110"
    assert _pole(anna_marzec, "k:B/k:p1/k:p2") == "0"
    assert _pole(anna_marzec, "k:B/k:p1/k:p3") == "0"

    czerwiec = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-07", dzis=date(2026, 7, 10))
    anna_czerwiec = _blok_rca(etree.fromstring(czerwiec.xml), PESEL_PRACOWNIK)
    assert _pole(anna_czerwiec, "k:B/k:p1/k:p1") == "0110"
    assert _pole(anna_czerwiec, "k:B/k:p1/k:p2") == "1"
    assert _pole(anna_czerwiec, "k:B/k:p1/k:p3") == "3"


def test_osoba_bez_wpisow_historii_ma_status_z_karty(tmp_path, conn, kontekst):
    # Osoba bez żadnego wiersza historii ma status z karty, jak przed migracją 0302: karta 1 i 2 daje 011012.
    cfg = _cfg(tmp_path, forma="jdg")
    _profil_liniowy(conn)
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)
    conn.execute("DELETE FROM ubezpieczony_status_historia")
    conn.execute(
        "UPDATE ubezpieczony SET prawo_emerytury_renty = '1', stopien_niepelnosprawnosci = '2' WHERE pesel = ?",
        (PESEL_PRACOWNIK,),
    )

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    anna = _blok_rca(etree.fromstring(wynik.xml), PESEL_PRACOWNIK)
    assert _pole(anna, "k:B/k:p1/k:p2") == "1"
    assert _pole(anna, "k:B/k:p1/k:p3") == "2"


def test_wpisy_historii_pozniejsze_niz_miesiac_odmawiaja(tmp_path, conn, kontekst):
    # Jedyny wpis od 1.06.2027: status za grudzień 2026 nie jest znany. Program nie zgaduje go z późniejszego wpisu.
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    uid = place_kartoteka.znajdz_osobe(conn, PESEL_PRACOWNIK)[0]
    conn.execute("DELETE FROM ubezpieczony_status_historia WHERE ubezpieczony_id = ?", (uid,))
    place_kartoteka.ustaw_status_osoby(conn, uid, prawo="1", stopien="3", od_dnia=date(2027, 6, 1))

    with pytest.raises(NieprawidloweDaneError, match="nie jest znany") as blad:
        place_kartoteka.kod_tytulu_dla_osoby(conn, uid, "011000", "2026-12")
    assert blad.value.kod == "place.status"


def test_zmiana_statusu_bez_daty_odmawia_bez_zapisu(tmp_path, conn, kontekst):
    # Brak daty od to odmowa z komunikatem, nie data domyślna: karta, historia i dziennik zostają bez zmian.
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")

    with pytest.raises(NieprawidloweDaneError, match="Podaj datę") as blad:
        _ustaw(cfg, conn, kontekst, prawo="emerytura", stopien="3", od_dnia_tekst="   ")
    assert blad.value.kod == "place.status"
    karta = conn.execute(
        "SELECT prawo_emerytury_renty, stopien_niepelnosprawnosci FROM ubezpieczony WHERE pesel = ?",
        (PESEL_PRACOWNIK,),
    ).fetchone()
    assert tuple(karta) == ("0", "0")
    uid = place_kartoteka.znajdz_osobe(conn, PESEL_PRACOWNIK)[0]
    assert conn.execute(
        "SELECT COUNT(*) FROM ubezpieczony_status_historia WHERE ubezpieczony_id = ?", (uid,)
    ).fetchone() == (1,)
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'status_osoby_zapisany'"
    ).fetchone() == (0,)
