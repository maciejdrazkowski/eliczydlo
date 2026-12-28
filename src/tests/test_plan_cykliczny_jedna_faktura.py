"""Plan cykliczny po nieudanej wysyłce i ponowieniu daje dokładnie jedną fakturę.

Plan przechodzi przez prawdziwe przejścia stanów (`oznacz_wystawiana`, powiązanie z numerem przez `zwiaz_plan_z_faktura`,
`wznow_plan_faktury`), a wysyłka do KSeF jest atrapą: pierwsze żądanie pada zerwaniem, drugie przyjmuje faktura.
Liczby sprawdza się w bazie (wiersze `faktura_sprzedazy` i `plan_faktury`) i w atrapie KSeF.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import FakturyError
from eliczydlo.faktury import kartoteka as fak_kartoteka
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.klienci import polecenia
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import kartoteka as uslugi_kartoteka
from tests.conftest import kontekst_testowy
from tests.test_ksef_ponowienie_ksiegowanie import (  # noqa: F401  (fixtury pytest)
    _ProcesZabityWTrakcieZadania,
    _biala_lista_bez_sieci,
    _dane,
    _liczba,
    _zegar,
    cfg,
    conn,
    wysylki,
)


def _plan_cykliczny(conn) -> int:
    szablon_id = fak_kartoteka.dodaj_szablon(
        conn,
        nazwa="Usługa okresowa jedna faktura",
        nabywca_nip="1111111111",
        nabywca_nazwa="Gmina Testowa",
        nabywca_adres_l1="ul. Urzędowa 5",
        nabywca_adres_l2="00-002 Testowo",
        tryb_vat="zwolniony_113",
        miejsce_wystawienia="Warszawa",
        sprzedawca_adres_l1="ul. Testowa 1",
        sprzedawca_adres_l2="00-001 Warszawa",
        termin_platnosci_dni=14,
        pozycje=[{"nazwa": "Usługa", "ilosc": "1", "jm": "szt", "cena_netto": "500.00", "stawka_vat": "zw", "zalacznik_15": False}],
        gtu="",
        tp=False,
        usluga_budowlana=False,
        usluga_art19a_5pkt4=False,
        usluga_okresowa=True,
        co_ile_miesiecy=1,
        dzien_wystawienia=25,
        od=date(2026, 8, 25),
        # Odpowiedzi JST i GV są wymagane: „nie” bez podmiotu to odpowiedź, a brak odpowiedzi to odmowa.
        jst=False,
        jst_nip=None,
        jst_nazwa=None,
        gv=False,
        gv_nip=None,
        gv_nazwa=None,
    )
    return fak_kartoteka.wstaw_plan(
        conn,
        zrodlo="cykliczna",
        szablon_id=szablon_id,
        numer_zrodlowy=None,
        termin=date(2026, 8, 25),
        nabywca_nip="1111111111",
        pola={},
        pozycje=[{"nazwa": "Usługa", "ilosc": "1", "jm": "szt", "cena_netto": "500.00", "stawka_vat": "zw", "zalacznik_15": False}],
        termin_platnosci_dni=14,
        gtu="",
        tp=False,
        usluga_budowlana=False,
    )


def _wystaw_z_planu_do_przerwania(cfg, conn, plan_id: int) -> int:
    """Wystawienie z planu jak w `wystaw_fakture_z_planu`: plan idzie do `wystawiana` przed numerem, a numer wiąże się
    z planem przy budowie treści. Zerwanie po zapisie zamiaru zostawia próbę otwartą; człowiek zamyka ją jako
    „nie doszła”. Zwraca id faktury."""
    uslugi_kartoteka.oznacz_wystawiana(conn, plan_id, kontekst=kontekst_testowy())

    def _zbuduj(numer: str):
        # Próba z numerem zarezerwowanym przez `wystaw` przed budową treści: „FV/2026/0” nie istnieje, więc to
        # brak powiązania, a nie błąd. Tak samo robi adapter (`brak_faktury`).
        try:
            uslugi_kartoteka.zwiaz_plan_z_faktura(conn, plan_id, numer)
        except FakturyError as blad:
            if blad.kod != "kartoteka.brak_faktury":
                raise
        return _dane(numer)

    with pytest.raises(_ProcesZabityWTrakcieZadania):
        faktury_wystaw.wystaw(
            cfg, conn, _zbuduj, rok=2026, nabywca_nip="1111111111", tryb="online", srodowisko="test"
        )
    proba_id = conn.execute("SELECT id FROM proba_wysylki_ksef ORDER BY id DESC LIMIT 1").fetchone()[0]
    ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn, proba_id, doszla=False, uzasadnienie="sprawdzono w aplikacji KSeF", potwierdzono=True
    )
    return int(conn.execute("SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()[0])


def _postarz_plan(conn, plan_id: int) -> None:
    """Zmiana planu sprzed ponad 30 minut: wznowienie czeka na tę karencję, a test nie czeka na zegar."""
    conn.execute(
        "UPDATE plan_faktury SET zaktualizowano_ts = '2026-08-25T07:00:00Z' WHERE id = ?",
        (plan_id,),
    )
    conn.commit()


def test_plan_po_nieudanej_wysylce_i_ponowieniu_daje_jedna_fakture(cfg, conn, wysylki):
    plan_id = _plan_cykliczny(conn)
    faktura_id = _wystaw_z_planu_do_przerwania(cfg, conn, plan_id)
    assert len(wysylki) == 1
    assert tuple(conn.execute("SELECT status, faktura_id FROM plan_faktury WHERE id = ?", (plan_id,)).fetchone()) == (
        "wystawiana",
        faktura_id,
    )

    # Wznowienie po nieudanej wysyłce nie cofa planu do `czeka` i nie odpina faktury.
    _postarz_plan(conn, plan_id)
    wznowienie = polecenia.wznow_plan_faktury(cfg, conn, plan_id, kontekst=kontekst_testowy())
    assert wznowienie.stan == "wystawiana"
    assert tuple(conn.execute("SELECT status, faktura_id FROM plan_faktury WHERE id = ?", (plan_id,)).fetchone()) == (
        "wystawiana",
        faktura_id,
    )
    assert len(wysylki) == 1, "wznowienie planu nie wysyła faktury"

    # Przed ponowieniem drugie zatwierdzenie tego planu odmawia.
    with pytest.raises(FakturyError) as w_trakcie:
        uslugi_kartoteka.oznacz_wystawiana(conn, plan_id, kontekst=kontekst_testowy())
    assert w_trakcie.value.kod == "kartoteka.plan_w_trakcie"

    # Ponowienie wysyła ten sam XML i wskazuje plan do domknięcia.
    ponowienie = uslugi_faktury.ponow_wysylke_zapisanej(cfg, conn, faktura_id, kontekst=kontekst_testowy())
    assert ponowienie.plan_do_wznowienia == plan_id
    assert len(wysylki) == 2 and wysylki[1] == wysylki[0]

    # Wznowienie po ponowieniu domyka plan bez kolejnej wysyłki.
    domkniecie = polecenia.wznow_plan_faktury(cfg, conn, plan_id, kontekst=kontekst_testowy())
    assert domkniecie.stan == "wystawiona"
    assert len(wysylki) == 2

    # Po domknięciu kolejne zatwierdzenie odmawia: druga faktura z tego planu nie powstaje.
    with pytest.raises(FakturyError) as drugie:
        uslugi_kartoteka.oznacz_wystawiana(conn, plan_id, kontekst=kontekst_testowy())
    assert drugie.value.kod == "kartoteka.plan_juz_wystawiony"

    # Dokładnie jeden wiersz faktury, z numerem, który niesie plan, i jedna wysyłka w atrapie KSeF.
    assert _liczba(conn, "SELECT COUNT(*) FROM faktura_sprzedazy") == 1
    assert conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0] == "FV/2026/1"
    assert tuple(conn.execute("SELECT status, numer, faktura_id FROM plan_faktury WHERE id = ?", (plan_id,)).fetchone()) == (
        "wystawiona",
        "FV/2026/1",
        faktura_id,
    )
    assert len(wysylki) == 2


def test_plan_czeka_ze_szkicem_po_probie_odmawia_zatwierdzenia_i_wskazuje_szkic(cfg, conn, wysylki):
    """Plan z dawnego wznowienia: wrócił do `czeka`, a jego faktura zostaje rozpoznana z dziennika powiązań."""
    plan_id = _plan_cykliczny(conn)
    faktura_id = _wystaw_z_planu_do_przerwania(cfg, conn, plan_id)
    _postarz_plan(conn, plan_id)
    conn.execute("UPDATE plan_faktury SET status = 'czeka', faktura_id = NULL, numer = NULL WHERE id = ?", (plan_id,))
    conn.commit()

    with pytest.raises(FakturyError) as odmowa:
        uslugi_kartoteka.oznacz_wystawiana(conn, plan_id, kontekst=kontekst_testowy())
    assert odmowa.value.kod == "kartoteka.szkic_po_probie_planu"
    assert f"--id {faktura_id}" in str(odmowa.value)
    assert "FV/2026/1" in str(odmowa.value)

    assert len(wysylki) == 1, "odmowa zatwierdzenia nie wysyła faktury"
    assert conn.execute("SELECT status FROM plan_faktury WHERE id = ?", (plan_id,)).fetchone()[0] == "czeka"
    assert _liczba(conn, "SELECT COUNT(*) FROM faktura_sprzedazy") == 1


def _plan_po_probie_w_czeka(cfg, conn) -> tuple[int, int]:
    """Plan z szkicem po próbie, cofnięty do `czeka` jak po dawnym wznowieniu. Zwraca (plan_id, faktura_id)."""
    plan_id = _plan_cykliczny(conn)
    faktura_id = _wystaw_z_planu_do_przerwania(cfg, conn, plan_id)
    conn.execute("UPDATE plan_faktury SET status = 'czeka', faktura_id = NULL, numer = NULL WHERE id = ?", (plan_id,))
    conn.commit()
    return plan_id, faktura_id


def test_plan_zatwierdza_sie_ponownie_gdy_faktura_z_planu_odrzucona_przez_ksef(cfg, conn, wysylki):
    """Odrzucona faktura nie jest w obiegu i nie ma numeru w rejestrze, więc plan wolno zatwierdzić ponownie."""
    plan_id, faktura_id = _plan_po_probie_w_czeka(cfg, conn)
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'odrzucona', powod_odrzucenia = ? WHERE id = ?",
        ("KSeF odrzucił (test)", faktura_id),
    )
    conn.commit()

    uslugi_kartoteka.oznacz_wystawiana(conn, plan_id, kontekst=kontekst_testowy())

    assert conn.execute("SELECT status FROM plan_faktury WHERE id = ?", (plan_id,)).fetchone()[0] == "wystawiana"
    assert len(wysylki) == 1, "zatwierdzenie planu nie wysyła faktury"


@pytest.mark.parametrize("status", ["wyslana", "przyjeta", "offline"])
def test_plan_nie_zatwierdza_sie_gdy_faktura_z_planu_jest_w_obiegu(cfg, conn, wysylki, status):
    """Faktura z planu wysłana, przyjęta albo offline jest w obiegu: druga z tego planu by ją zdublowała."""
    plan_id, faktura_id = _plan_po_probie_w_czeka(cfg, conn)
    conn.execute("UPDATE faktura_sprzedazy SET status = ? WHERE id = ?", (status, faktura_id))
    conn.commit()

    with pytest.raises(FakturyError) as odmowa:
        uslugi_kartoteka.oznacz_wystawiana(conn, plan_id, kontekst=kontekst_testowy())

    assert odmowa.value.kod == "kartoteka.szkic_po_probie_planu"
    assert status in str(odmowa.value)
    assert conn.execute("SELECT status FROM plan_faktury WHERE id = ?", (plan_id,)).fetchone()[0] == "czeka"
    assert _liczba(conn, "SELECT COUNT(*) FROM faktura_sprzedazy") == 1
    assert len(wysylki) == 1


def _zamknij_szkic_po_probie(cfg, conn, monkeypatch, faktura_id: int) -> None:
    """Zamknięcie szkicu jak `faktury zamknij-szkic`: KSeF nie zna faktury w oknie, więc zamknięcie idzie.
    Karencja liczy się od próby, więc jej czas jest cofnięty, a nie czekamy na zegar."""
    conn.execute(
        "UPDATE proba_wysylki_ksef SET rozpoczeto_ts = '2026-08-25T10:00:00.000Z' WHERE faktura_id = ?", (faktura_id,)
    )
    conn.commit()
    monkeypatch.setattr(
        ksef_auth, "uwierzytelnij", lambda *_a, **_k: SimpleNamespace(ostrzezenia_bezpieczenstwa=())
    )
    monkeypatch.setattr(ksef_rozstrzygnij, "_zapytaj_o_nasze_faktury", lambda *_a, **_k: [])
    polecenia.zamknij_szkic_nie_do_ponowienia(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        uzasadnienie="sprawdzono w aplikacji KSeF: faktury nie ma",
        potwierdzono=True,
    )


def test_plan_po_zamknieciu_szkicu_zostaje_odrzucona_i_nie_wystawia_drugiej(cfg, conn, wysylki, monkeypatch):
    """Szkic zamknięty po próbie, która nie doszła: wznowienie oznacza plan `odrzucona`, komunikat mówi o zamknięciu
    (nie o odrzuceniu przez KSeF) i pokazuje, jak wystawić zastępczą. Nic nie wysyła i nie zakłada drugiej faktury."""
    plan_id = _plan_cykliczny(conn)
    faktura_id = _wystaw_z_planu_do_przerwania(cfg, conn, plan_id)
    numer = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    _zamknij_szkic_po_probie(cfg, conn, monkeypatch, faktura_id)
    _postarz_plan(conn, plan_id)

    wznowienie = polecenia.wznow_plan_faktury(cfg, conn, plan_id, kontekst=kontekst_testowy())

    assert wznowienie.stan == "odrzucona"
    assert wznowienie.faktura_id == faktura_id
    assert tuple(conn.execute("SELECT status, faktura_id FROM plan_faktury WHERE id = ?", (plan_id,)).fetchone()) == (
        "odrzucona",
        faktura_id,
    )
    assert f"Szkic {numer} zamknięto po próbie wysyłki, która nie doszła" in wznowienie.opis
    assert "KSeF odrzucił" not in wznowienie.opis
    assert f"--zastepuje {numer}" in wznowienie.opis
    assert _liczba(conn, "SELECT COUNT(*) FROM faktura_sprzedazy") == 1, "wznowienie nie zakłada drugiej faktury"
    assert len(wysylki) == 1, "wznowienie nie wysyła faktury"


def test_plan_po_zamknieciu_szkicu_bez_proby_nie_radzi_zastepowania(cfg, conn, wysylki, monkeypatch):
    """Szkic bez próby wysyłki (nie wyszedł do KSeF) zamknięty przy wznowieniu: komunikat mówi o zamknięciu bez wysyłki
    i nie każe wystawiać zastępczej z `--zastepuje` za numer szkicu, bo nic nie było w obiegu."""
    plan_id = _plan_cykliczny(conn)
    faktura_id = _wystaw_z_planu_do_przerwania(cfg, conn, plan_id)
    numer = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    conn.execute("DELETE FROM proba_wysylki_ksef WHERE faktura_id = ?", (faktura_id,))
    conn.commit()
    _zamknij_szkic_po_probie(cfg, conn, monkeypatch, faktura_id)
    _postarz_plan(conn, plan_id)

    wznowienie = polecenia.wznow_plan_faktury(cfg, conn, plan_id, kontekst=kontekst_testowy())

    assert wznowienie.stan == "odrzucona"
    assert f"Szkic {numer} zamknięto bez wysyłki do KSeF" in wznowienie.opis
    assert "po próbie" not in wznowienie.opis
    assert "--zastepuje" not in wznowienie.opis
    assert "wystaw nową fakturę" in wznowienie.opis
    assert len(wysylki) == 1, "wznowienie nie wysyła faktury"


def test_plan_odrzucony_przez_ksef_bez_zapisu_zamkniecia_mowi_o_odrzuceniu(cfg, conn, wysylki):
    """Kontrola rozróżnienia: ten sam status faktury `odrzucona` bez wpisu `faktura_szkic_zamkniety` to odrzucenie
    przez KSeF, więc komunikat mówi o odrzuceniu."""
    plan_id = _plan_cykliczny(conn)
    faktura_id = _wystaw_z_planu_do_przerwania(cfg, conn, plan_id)
    conn.execute("UPDATE faktura_sprzedazy SET status = 'odrzucona' WHERE id = ?", (faktura_id,))
    conn.commit()
    _postarz_plan(conn, plan_id)

    wznowienie = polecenia.wznow_plan_faktury(cfg, conn, plan_id, kontekst=kontekst_testowy())

    assert wznowienie.stan == "odrzucona"
    assert "KSeF odrzucił" in wznowienie.opis
    assert "--zastepuje" not in wznowienie.opis
    assert len(wysylki) == 1
