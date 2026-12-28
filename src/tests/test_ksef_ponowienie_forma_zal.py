"""Ponowienie wysyłki ZAL w księgach spółki wymaga formy zapłaty, bo od niej zależy konto wpłaty.

Sceny: ZAL bez formy odmawia przed wysyłką (zero nowych żądań, szkic bez zmian); z przelewem i z gotówką dekret
wpłaty idzie na właściwe konto (130 i 100); dokończenie bez formy odmawia; CLI przekazuje formę do usługi i wypisuje
polecenie dokończenia z formą. KSeF jest atrapą, tak jak w `test_ksef_ponowienie_ksiegowanie.py`.
"""

from __future__ import annotations

import argparse
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import FakturyError, KolejkaError
from eliczydlo.faktury import fa3 as faktury_fa3
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, DaneZaliczki, Podmiot, PozycjaFaktury
from eliczydlo.klienci import polecenia
from eliczydlo.kontrahenci import bialalista
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.ksef import wyslij as ksef_wyslij
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import kolejka
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import NIP_TESTOWY, kontekst_testowy, wstaw_rachunek_wlasny_domyslny, zegar_fa3
from tests.test_uslugi_ksiegi_dokumenty import _TERMIN, spolka

_NR_KSEF = "1122003017-270320-ABCDEF123456-01"
_ZAPLATA = date(2027, 3, 20)
_NIP_ODBIORCY = "1111111111"


class _ProcesZabityWTrakcieZadania(RuntimeError):
    """Atrapa za zerwane połączenie po zapisie zamiaru wysyłki, przed poznaniem wyniku."""


@pytest.fixture(autouse=True)
def _biala_lista_bez_sieci(monkeypatch: pytest.MonkeyPatch) -> None:
    def _bez_zapytania(nip: str, na_dzien: date, client: object = None):
        return bialalista.WynikWeryfikacji(
            nip=nip,
            data_sprawdzenia=na_dzien,
            znaleziony=False,
            status_vat=None,
            nazwa=None,
            adres=None,
            rachunki=(),
            blad="test offline",
        )

    monkeypatch.setattr(bialalista, "sprawdz", _bez_zapytania)


@pytest.fixture(autouse=True)
def _zegar(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zegar stoi w dniu zaplaty zaliczki, żeby wystawienie i dekret nie zależały od dnia uruchomienia."""
    monkeypatch.setattr(faktury_fa3, "datetime", zegar_fa3(datetime(2027, 3, 20, 10, 0, 0, tzinfo=timezone.utc)))


@pytest.fixture
def wysylki(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """Pierwsze żądanie wysyłki pada zerwaniem, kolejne przyjmuje KSeF."""
    zapisane: list[bytes] = []
    monkeypatch.setattr(
        ksef_auth, "uwierzytelnij", lambda *_a, **_k: SimpleNamespace(ostrzezenia_bezpieczenstwa=())
    )

    def _wyslij(_base_url, _sesja, xml_bytes, client=None, conn=None):
        zapisane.append(xml_bytes)
        if len(zapisane) == 1:
            raise _ProcesZabityWTrakcieZadania("połączenie z KSeF zerwane")
        return ksef_wyslij.WynikWysylki(
            session_ref="SESJA-1", nr_ksef=_NR_KSEF, upo_ref=None, upo_xml=None, status_kod=200, status_opis="OK"
        )

    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_wyslij))
    return zapisane


@pytest.fixture
def spolka_z_rachunkiem(spolka):
    """Spółka z domyślnym rachunkiem firmy: bez niego wystawienie odmawia przed numerem (`faktury.brak_domyslnego_rachunku`)."""
    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(conn)
    return cfg, conn


def _zal(numer: str) -> DaneFaktury:
    """Zaliczka 1230,00 zł brutto (1000,00 zł netto, stawka 23%): te same liczby co w `test_zaliczki_spolka.py`."""
    return DaneFaktury(
        jst=False,
        gv=False,
        numer=numer,
        data_wystawienia=_ZAPLATA,
        data_sprzedazy=_ZAPLATA,
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip=NIP_TESTOWY, nazwa="Testowa sp. z o.o.", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        nabywca=Podmiot(nip=_NIP_ODBIORCY, nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(nazwa="Usługa testowa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat="23"),
        ),
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=_ZAPLATA),
    )


def _zal_z_zamknieta_proba(cfg, conn) -> int:
    """Wystawienie ZAL z formą „rachunek” pada przy wysyłce, a człowiek zamyka próbę jako nie doszła. Zwraca id faktury.

    Konta wpłaty idą z tej samej funkcji, co adapter wystawienia, więc scena odpowiada prawdziwemu wystawieniu."""
    konta, schemat = ksiegi_dokumenty.konta_i_schemat_wplaty_zaliczki("rachunek")
    with pytest.raises(_ProcesZabityWTrakcieZadania):
        ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            _zal,
            kontekst=kontekst_testowy("wystawienie ZAL"),
            rok=2027,
            nabywca_nip=_NIP_ODBIORCY,
            termin=None,
            tryb="online",
            srodowisko="test",
            seria="ZAL",
            konta=konta,
            schemat_wplaty=schemat,
        )
    proba_id = conn.execute("SELECT id FROM proba_wysylki_ksef ORDER BY id DESC LIMIT 1").fetchone()[0]
    ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn, proba_id, doszla=False, uzasadnienie="sprawdzono w aplikacji KSeF", potwierdzono=True
    )
    return int(conn.execute("SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()[0])


def _wystaw_fv_spolki(cfg, conn) -> int:
    """Zwykła FV spółki wystawiona w 2027 (bez zaliczki). Zwraca id faktury.

    Atrapa zrywa tylko pierwszą wysyłkę, a tę zużyła zaliczka, więc FV przechodzi."""
    def _dane_fv(numer: str) -> DaneFaktury:
        return DaneFaktury(
            numer=numer,
            data_wystawienia=_ZAPLATA,
            data_sprzedazy=_ZAPLATA,
            miejsce_wystawienia="Warszawa",
            sprzedawca=Podmiot(nip=NIP_TESTOWY, nazwa="Testowa sp. z o.o.", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
            nabywca=Podmiot(nip=_NIP_ODBIORCY, nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
            tryb_vat="zwolniony_113",
            jst=False,
            gv=False,
            pozycje=(PozycjaFaktury(nazwa="Usługa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("500.00"), stawka_vat="zw"),),
        )

    return faktury_wystaw.wystaw(
        cfg, conn, _dane_fv, rok=2027, nabywca_nip=_NIP_ODBIORCY, tryb="online", srodowisko="test"
    ).faktura_id


def _liczba(conn, zapytanie: str, *parametry) -> int:
    return conn.execute(zapytanie, parametry).fetchone()[0]


def _stan_szkicu(conn, faktura_id: int) -> tuple[str, int, int]:
    """Status szkicu, liczba prób i liczba dekretów: to, co odmowa ma zostawić bez zmian."""
    status = conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    return (
        str(status),
        _liczba(conn, "SELECT COUNT(*) FROM proba_wysylki_ksef WHERE faktura_id = ?", faktura_id),
        _liczba(conn, "SELECT COUNT(*) FROM dekret"),
    )


def _obroty(conn: sqlite3.Connection, konto: str) -> tuple[Decimal, Decimal]:
    """(suma Wn, suma Ma) konta w złotych, z tabeli `zapis`, liczone osobno, nie z funkcji testowanej."""
    wn, ma = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN strona = 'Wn' THEN kwota_grosze END), 0), "
        "COALESCE(SUM(CASE WHEN strona = 'Ma' THEN kwota_grosze END), 0) "
        "FROM zapis WHERE konto_numer = ?",
        (konto,),
    ).fetchone()
    return Decimal(wn) / 100, Decimal(ma) / 100


def test_zal_spolki_bez_formy_odmawia_przed_wysylka(spolka_z_rachunkiem, wysylki):
    cfg, conn = spolka_z_rachunkiem
    faktura_id = _zal_z_zamknieta_proba(cfg, conn)
    stan_przed = _stan_szkicu(conn, faktura_id)

    with pytest.raises(FakturyError) as blad:
        uslugi_faktury.ponow_wysylke_zapisanej(cfg, conn, faktura_id, kontekst=kontekst_testowy("ponowienie ZAL"))

    assert blad.value.kod == "faktury.forma_zaplaty_brak"
    assert "--forma-zaplaty" in str(blad.value), "odmowa podaje polecenie, którym forma wchodzi"
    assert len(wysylki) == 1, "bez formy zapłaty żadne nowe żądanie do KSeF nie wychodzi"
    assert _stan_szkicu(conn, faktura_id) == stan_przed, "szkic i dziennik prób zostają bez zmian"


def test_zal_spolki_z_formą_spoza_listy_odmawia_przed_wysylka(spolka_z_rachunkiem, wysylki):
    cfg, conn = spolka_z_rachunkiem
    faktura_id = _zal_z_zamknieta_proba(cfg, conn)

    with pytest.raises(FakturyError) as blad:
        uslugi_faktury.ponow_wysylke_zapisanej(
            cfg, conn, faktura_id, kontekst=kontekst_testowy("ponowienie ZAL"), forma_zaplaty="przelew"
        )

    assert blad.value.kod == "faktury.forma_zaplaty_brak"
    assert len(wysylki) == 1


def test_zal_z_przelewem_po_ponowieniu_ma_wplate_na_koncie_130(spolka_z_rachunkiem, wysylki):
    """Ręcznie: wpłata 1230,00 zł Wn 130 / Ma 201. Zaliczka ZAL: Wn 201 230,00 / Ma 221 230,00."""
    cfg, conn = spolka_z_rachunkiem
    faktura_id = _zal_z_zamknieta_proba(cfg, conn)

    uslugi_faktury.ponow_wysylke_zapisanej(
        cfg, conn, faktura_id, kontekst=kontekst_testowy("ponowienie ZAL"), forma_zaplaty="rachunek"
    )
    assert len(wysylki) == 2 and wysylki[1] == wysylki[0], "ponowienie wysyła ten sam XML"

    domkniecie = ksiegi_dokumenty.dokoncz_dekretacje(
        cfg, conn, faktura_id, kontekst=kontekst_testowy("dokończenie ZAL"), termin=_TERMIN, forma_zaplaty="rachunek"
    )

    assert domkniecie.dekret_id is not None
    assert _obroty(conn, "130") == (Decimal("1230.00"), Decimal("0"))
    assert _obroty(conn, "100") == (Decimal("0"), Decimal("0"))
    assert _obroty(conn, "201") == (Decimal("230.00"), Decimal("1230.00"))
    assert _obroty(conn, "221") == (Decimal("0"), Decimal("230.00"))
    assert ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn) == []
    assert len(wysylki) == 2, "dokończenie nie wysyła faktury ponownie"


def test_zal_z_gotowka_po_ponowieniu_ma_wplate_na_kasie_100(spolka_z_rachunkiem, wysylki):
    cfg, conn = spolka_z_rachunkiem
    faktura_id = _zal_z_zamknieta_proba(cfg, conn)

    uslugi_faktury.ponow_wysylke_zapisanej(
        cfg, conn, faktura_id, kontekst=kontekst_testowy("ponowienie ZAL"), forma_zaplaty="kasa"
    )
    ksiegi_dokumenty.dokoncz_dekretacje(
        cfg, conn, faktura_id, kontekst=kontekst_testowy("dokończenie ZAL"), termin=_TERMIN, forma_zaplaty="kasa"
    )

    assert _obroty(conn, "100") == (Decimal("1230.00"), Decimal("0"))
    assert _obroty(conn, "130") == (Decimal("0"), Decimal("0"))
    assert _obroty(conn, "201") == (Decimal("230.00"), Decimal("1230.00"))
    assert len(wysylki) == 2


def test_dokonczenie_zal_bez_formy_odmawia_bez_dekretu(spolka_z_rachunkiem, wysylki):
    """Po przyjęciu bez formy dokończenie nie zapisuje ani dekretu, ani wiersza rejestru VAT."""
    cfg, conn = spolka_z_rachunkiem
    faktura_id = _zal_z_zamknieta_proba(cfg, conn)
    uslugi_faktury.ponow_wysylke_zapisanej(
        cfg, conn, faktura_id, kontekst=kontekst_testowy("ponowienie ZAL"), forma_zaplaty="rachunek"
    )
    stan_przed = _stan_szkicu(conn, faktura_id)

    with pytest.raises(FakturyError) as blad:
        ksiegi_dokumenty.dokoncz_dekretacje(
            cfg, conn, faktura_id, kontekst=kontekst_testowy("dokończenie ZAL"), termin=_TERMIN
        )

    assert blad.value.kod == "faktury.forma_zaplaty_brak"
    assert _stan_szkicu(conn, faktura_id) == stan_przed
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", faktura_id) == 0
    assert len(wysylki) == 2


def test_cli_ponowienia_przekazuje_forme_i_podaje_dokonczenie_z_forma(monkeypatch, capsys):
    """`faktury ponow-wysylke --forma-zaplaty kasa` oddaje formę usłudze, a wskazówka dokończenia niesie ją dalej."""
    from eliczydlo import __main__ as cli
    from eliczydlo.faktury import odtworz as faktury_odtworz
    from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi

    zapisane: list[str | None] = []
    podsumowanie = SimpleNamespace(
        numer="ZAL/2027/1",
        srodowisko="test",
        data_wystawienia=_ZAPLATA,
        ostrzezenie_daty=None,
        forma_zaplaty_wymagana=True,
    )
    wynik = SimpleNamespace(
        faktura_id=5,
        numer="ZAL/2027/1",
        status="przyjeta",
        nr_ksef=_NR_KSEF,
        srodowisko="test",
        ostrzezenie_pliku_upo=None,
        ostrzezenia_bezpieczenstwa=[],
        plan_do_wznowienia=None,
    )

    def ponow(cfg, conn, faktura_id, *, kontekst, forma_zaplaty=None, http=None):
        zapisane.append(forma_zaplaty)
        return wynik

    monkeypatch.setattr(polecenia, "podsumowanie_ponowienia", lambda cfg, conn, faktura_id, *, kontekst: podsumowanie)
    monkeypatch.setattr(polecenia, "ponow_wysylke_zapisanej", ponow)
    monkeypatch.setattr(uslugi_ksiegi, "prowadzi_ksiegi_handlowe", lambda cfg: True)
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_z_xml", lambda conn, faktura_id: _TERMIN)
    monkeypatch.setattr(cli, "_otworz_baze", lambda args: (SimpleNamespace(), sqlite3.connect(":memory:")))
    monkeypatch.setattr(cli, "_kontekst", lambda cfg, opis: None)

    kod = cli._polecenie_faktury_ponow_wysylke(
        argparse.Namespace(id=5, potwierdzam_srodowisko=False, forma_zaplaty="kasa")
    )

    assert kod == 0
    assert zapisane == ["kasa"]
    assert "--forma-zaplaty kasa" in capsys.readouterr().out


def test_adapter_dokonczenia_zal_z_forma_ksieguje_konto_wybranej_formy(spolka_z_rachunkiem, wysylki):
    """Okno i strona wołają adapter z formą. Dekret ZAL idzie na konto wybranej formy, a nie na inne."""
    cfg, conn = spolka_z_rachunkiem
    faktura_id = _zal_z_zamknieta_proba(cfg, conn)
    uslugi_faktury.ponow_wysylke_zapisanej(
        cfg, conn, faktura_id, kontekst=kontekst_testowy("ponowienie ZAL"), forma_zaplaty="kasa"
    )

    polecenia.dokoncz_ksiegowanie(
        cfg, conn, faktura_id, kontekst=kontekst_testowy("dokończenie ZAL"), termin=_TERMIN, forma_zaplaty="kasa"
    )

    assert _obroty(conn, "100") == (Decimal("1230.00"), Decimal("0")), "wpłata idzie na kasę"
    assert _obroty(conn, "130") == (Decimal("0"), Decimal("0")), "na rachunku nic nie ma"
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", faktura_id) == 1


def test_adapter_dokonczenia_zal_bez_formy_odmawia_przed_zapisem(spolka_z_rachunkiem, wysylki):
    """Odmowa przed zapisem: dekret i wiersz rejestru VAT nie powstają, a szkic zostaje bez zmian."""
    cfg, conn = spolka_z_rachunkiem
    faktura_id = _zal_z_zamknieta_proba(cfg, conn)
    uslugi_faktury.ponow_wysylke_zapisanej(
        cfg, conn, faktura_id, kontekst=kontekst_testowy("ponowienie ZAL"), forma_zaplaty="rachunek"
    )
    stan_przed = _stan_szkicu(conn, faktura_id)
    dekrety_przed = _liczba(conn, "SELECT COUNT(*) FROM dekret")

    with pytest.raises(FakturyError) as blad:
        polecenia.dokoncz_ksiegowanie(
            cfg, conn, faktura_id, kontekst=kontekst_testowy("dokończenie ZAL"), termin=_TERMIN, forma_zaplaty=None
        )

    assert blad.value.kod == "faktury.forma_zaplaty_brak"
    assert _liczba(conn, "SELECT COUNT(*) FROM dekret") == dekrety_przed
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", faktura_id) == 0
    assert _stan_szkicu(conn, faktura_id) == stan_przed


def test_lista_spolki_oznacza_zal_wymagajacy_formy_a_fv_nie(spolka_z_rachunkiem, wysylki):
    """Wiersz listy niesie flagę formy z usługi: ZAL w spółce tak, fakturę FV nie."""
    cfg, conn = spolka_z_rachunkiem
    zal_id = _zal_z_zamknieta_proba(cfg, conn)
    fv_id = _wystaw_fv_spolki(cfg, conn)
    wiersze = {w.id: w for w in ksiegi_dokumenty.wiersze_roku_z_brakami_w_ksiegach(cfg, conn, 2027)}
    assert wiersze[zal_id].forma_zaplaty_wymagana is True
    assert wiersze[fv_id].forma_zaplaty_wymagana is False


def test_kolejka_przyjmuje_forme_jako_pole_ponowienia_i_odrzuca_obce():
    """Zadanie ponowienia niesie formę opcjonalnie; bez niej parametry zostają jak dotąd, a obca nazwa odmawia."""
    assert kolejka.argumenty("ksef_ponow_wysylke", {"faktura_id": 3}) == {"faktura_id": 3}
    assert kolejka.argumenty("ksef_ponow_wysylke", {"faktura_id": 3, "forma_zaplaty": "mpp"}) == {
        "faktura_id": 3,
        "forma_zaplaty": "mpp",
    }
    with pytest.raises(KolejkaError) as blad:
        kolejka.argumenty("ksef_ponow_wysylke", {"faktura_id": 3, "przelew": "tak"})
    assert blad.value.kod == "kolejka.parametry"
