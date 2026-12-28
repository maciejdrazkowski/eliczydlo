"""Sprzedaż miesiąca i karta faktury: filtry, stany i czynności liczy usługa. Okno i strona dostają gotowe napisy."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from types import SimpleNamespace

from eliczydlo.bank import rozrachunki
from eliczydlo.bledy import FakturyError
from eliczydlo.core import kwoty
from eliczydlo.faktury.widok import WierszFaktury
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import sprzedaz_widok
from tests.test_uslugi_ksiegi_dokumenty import _wstaw_fakture_sprzedazy, jdg

DZIS = date(2027, 12, 23)


def _bez_zaleglosci() -> rozrachunki.RaportRozrachunkow:
    return rozrachunki.RaportRozrachunkow(dzien_kontrolny=DZIS, nieoplacone_faktury=(), wplaty_bez_faktury=())


def _po_terminie(faktura_id: int, dni: int) -> rozrachunki.RaportRozrachunkow:
    nieoplacona = rozrachunki.FakturaNieoplacona(
        faktura_id=faktura_id,
        numer="FV/2027/1",
        nabywca_nazwa="Gmina Testowa",
        brutto=Decimal("4674.00"),
        do_zaplaty=Decimal("4674.00"),
        waluta="PLN",
        data_wystawienia=date(2027, 11, 30),
        termin_platnosci=date(2027, 11, 30),
        dni_po_terminie=dni,
        powod_bez_terminu=None,
    )
    return rozrachunki.RaportRozrachunkow(
        dzien_kontrolny=DZIS, nieoplacone_faktury=(nieoplacona,), wplaty_bez_faktury=()
    )


def _wiersz(sprzedaz: sprzedaz_widok.SprzedazMiesiaca, faktura_id: int) -> sprzedaz_widok.WierszSprzedazy:
    (wiersz,) = [w for w in sprzedaz.wiersze if w.faktura_id == faktura_id]
    return wiersz


def test_po_terminie_daje_stan_dni_i_czynnosc_wezwania(jdg, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg, conn = jdg
    faktura = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/1", data_wystawienia=date(2027, 11, 30))
    monkeypatch.setattr(rozrachunki, "zbuduj_raport", lambda conn, dzien: _po_terminie(faktura, 23))
    sprzedaz = sprzedaz_widok.sprzedaz_miesiaca(cfg, conn, "2027-11", dzisiaj=DZIS, srodowisko="test")
    wiersz = _wiersz(sprzedaz, faktura)
    assert "po_terminie" in wiersz.filtry
    assert wiersz.stan_tekst == "po terminie 23 dni"
    assert "wezwanie" in wiersz.czynnosci


def test_dzien_terminu_nie_jest_po_terminie_i_nie_ma_wezwania(jdg, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg, conn = jdg
    faktura = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/1", data_wystawienia=date(2027, 11, 30))
    monkeypatch.setattr(rozrachunki, "zbuduj_raport", lambda conn, dzien: _po_terminie(faktura, 0))
    sprzedaz = sprzedaz_widok.sprzedaz_miesiaca(cfg, conn, "2027-11", dzisiaj=DZIS, srodowisko="test")
    wiersz = _wiersz(sprzedaz, faktura)
    assert "po_terminie" not in wiersz.filtry
    assert "wezwanie" not in wiersz.czynnosci


def test_niezaksiegowana_faktura_jest_do_zalatwienia_a_nie_w_innym_miesiacu(
    jdg, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg, conn = jdg
    faktura = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/2", data_wystawienia=date(2027, 12, 10))
    monkeypatch.setattr(rozrachunki, "zbuduj_raport", lambda conn, dzien: _bez_zaleglosci())
    sprzedaz = sprzedaz_widok.sprzedaz_miesiaca(cfg, conn, "2028-01", dzisiaj=DZIS, srodowisko="test")
    wiersz = _wiersz(sprzedaz, faktura)
    assert "do_zalatwienia" in wiersz.filtry
    assert "wszystkie" not in wiersz.filtry
    assert sprzedaz.liczniki.wszystkie == 0
    assert sprzedaz.liczniki.do_zalatwienia >= 1


def test_odrzucona_niezastapiona_jest_do_zalatwienia_a_zastapiona_nie(jdg, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg, conn = jdg
    odrzucona = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/3", data_wystawienia=date(2027, 12, 10))
    conn.execute("UPDATE faktura_sprzedazy SET status = 'odrzucona', powod_odrzucenia = 'test' WHERE id = ?", (odrzucona,))
    conn.commit()
    monkeypatch.setattr(rozrachunki, "zbuduj_raport", lambda conn, dzien: _bez_zaleglosci())

    sprzedaz = sprzedaz_widok.sprzedaz_miesiaca(cfg, conn, "2027-12", dzisiaj=DZIS, srodowisko="test")
    wiersz = _wiersz(sprzedaz, odrzucona)
    assert "do_zalatwienia" in wiersz.filtry
    assert wiersz.stan_tekst == "Odrzucona przez KSeF"
    assert "komplet" not in wiersz.stan_tekst
    assert "wystaw_zastepcza" in wiersz.czynnosci

    zastepca = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/4", data_wystawienia=date(2027, 12, 11))
    conn.execute("UPDATE faktura_sprzedazy SET zastepuje_fakture_id = ? WHERE id = ?", (odrzucona, zastepca))
    conn.commit()
    sprzedaz = sprzedaz_widok.sprzedaz_miesiaca(cfg, conn, "2027-12", dzisiaj=DZIS, srodowisko="test")
    wiersz = _wiersz(sprzedaz, odrzucona)
    assert "do_zalatwienia" not in wiersz.filtry
    assert "wystaw_zastepcza" not in wiersz.czynnosci


@pytest.mark.parametrize(
    "status,stan",
    [("robocza", "Niedokończona"), ("wyslana", "Wysyłka w toku, KSeF jeszcze nie odpowiedział")],
)
def test_stan_szkicu_i_wysylki_w_toku_bez_slowa_komplet(
    jdg, monkeypatch: pytest.MonkeyPatch, status: str, stan: str
) -> None:
    cfg, conn = jdg
    faktura = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/5", data_wystawienia=date(2027, 12, 10))
    conn.execute("UPDATE faktura_sprzedazy SET status = ?, nr_ksef = NULL WHERE id = ?", (status, faktura))
    conn.commit()
    monkeypatch.setattr(rozrachunki, "zbuduj_raport", lambda conn, dzien: _bez_zaleglosci())
    sprzedaz = sprzedaz_widok.sprzedaz_miesiaca(cfg, conn, "2027-12", dzisiaj=DZIS, srodowisko="test")
    wiersz = _wiersz(sprzedaz, faktura)
    assert wiersz.stan_tekst == stan
    assert "komplet" not in wiersz.stan_tekst
    assert "offline" not in wiersz.stan_tekst


def test_dane_zastepczej_z_odrzuconej_faktury_z_adresem_i_data(jdg) -> None:
    _, conn = jdg
    faktura = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/6", data_sprzedazy=date(2027, 11, 10), data_wystawienia=date(2027, 11, 10))
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'odrzucona', powod_odrzucenia = 'test', nabywca_adres = ? WHERE id = ?",
        ("ul. Testowa 1, 00-001 Warszawa", faktura),
    )
    conn.commit()
    dane = sprzedaz_widok.dane_zastepczej(conn, faktura)
    assert (dane.nabywca_adres_l1, dane.nabywca_adres_l2) == ("ul. Testowa 1", "00-001 Warszawa")
    assert dane.data_sprzedazy == "2027-11-10"
    assert dane.zaliczki == ()


def test_dane_zastepczej_odmawia_obcego_id(jdg) -> None:
    _, conn = jdg
    with pytest.raises(FakturyError) as blad:
        sprzedaz_widok.dane_zastepczej(conn, 999_999)
    assert blad.value.kod == "faktury.wystaw_faktury"


def _otwarta_proba(conn: sqlite3.Connection, faktura_id: int, szczegoly: str | None) -> None:
    conn.execute(
        "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko, szczegoly) VALUES (?, 'test', ?)",
        (faktura_id, szczegoly),
    )
    conn.commit()


def test_numer_zajety_tylko_przy_probie_z_odpowiedzia_440(jdg) -> None:
    """Dwie faktury z otwartą próbą: w pierwszej KSeF odpowiedział 440 (numer zajęty), w drugiej nie odpowiedział.
    Klucz `numer_zajety` jest tylko przy pierwszej, a `zapytaj_ksef` przy obu. Bez poprawki klucz stałby przy każdej próbie."""
    cfg, conn = jdg
    z_440 = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/7", data_wystawienia=date(2027, 12, 10))
    bez_odpowiedzi = _wstaw_fakture_sprzedazy(
        conn, numer="FV/2027/8", nabywca_nip="8888888888", data_wystawienia=date(2027, 12, 10)
    )
    conn.execute("UPDATE faktura_sprzedazy SET status = 'wyslana', nr_ksef = NULL WHERE id IN (?, ?)", (z_440, bez_odpowiedzi))
    conn.commit()
    _otwarta_proba(conn, z_440, "ksef.duplikat_w_ksef: numer zajęty przez inny dokument")
    _otwarta_proba(conn, bez_odpowiedzi, None)

    panel_440 = sprzedaz_widok.panel_faktury(cfg, conn, z_440, dzisiaj=DZIS, srodowisko="test")
    panel_brak = sprzedaz_widok.panel_faktury(cfg, conn, bez_odpowiedzi, dzisiaj=DZIS, srodowisko="test")
    assert panel_440 is not None and panel_brak is not None
    assert "numer_zajety" in panel_440.czynnosci
    assert "numer_zajety" not in panel_brak.czynnosci
    assert "zapytaj_ksef" in panel_440.czynnosci and "zapytaj_ksef" in panel_brak.czynnosci


def test_pobierz_kurs_przed_zapisem_kursu_a_po_nim_dopisz_do_ksiag(jdg) -> None:
    """Usługa okresowa w EUR bez kursu KPiR: `pobierz_kurs` jest, a `dopisz_do_ksiag` nie, bo wpis KPiR nie ma kursu.
    Po zapisaniu kursu `pobierz_kurs` znika, a `dopisz_do_ksiag` się pojawia (faktura nie ma wpisu w KPiR)."""
    cfg, conn = jdg
    faktura = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/9", data_wystawienia=date(2027, 12, 10))
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', waluta = 'EUR', usluga_okresowa = 1, "
        "kurs_pit_nbp = NULL WHERE id = ?",
        (faktura,),
    )
    conn.commit()
    przed = sprzedaz_widok.panel_faktury(cfg, conn, faktura, dzisiaj=DZIS, srodowisko="test")
    assert przed is not None
    assert "pobierz_kurs" in przed.czynnosci
    assert "dopisz_do_ksiag" not in przed.czynnosci

    conn.execute("UPDATE faktura_sprzedazy SET kurs_pit_nbp = '4.2000' WHERE id = ?", (faktura,))
    conn.commit()
    po = sprzedaz_widok.panel_faktury(cfg, conn, faktura, dzisiaj=DZIS, srodowisko="test")
    assert po is not None
    assert "pobierz_kurs" not in po.czynnosci
    assert "dopisz_do_ksiag" in po.czynnosci


def test_panel_nieistniejacej_faktury_to_none(jdg) -> None:
    cfg, conn = jdg
    assert sprzedaz_widok.panel_faktury(cfg, conn, 999_999, dzisiaj=DZIS, srodowisko="test") is None


def test_faktury_do_doslania_termin_offline24_i_awarii(jdg) -> None:
    """Faktura offline24 wystawiona 10.03.2027 (środa) ma termin 11.03.2027, następny dzień roboczy.
    Faktura z awarią zakończoną 01.03.2027 (poniedziałek) ma termin siódmego dnia roboczego po zakończeniu:
    wt 2, śr 3, cz 4, pt 5, pn 8, wt 9, śr 10 marca, czyli 10.03.2027. Bez tego liczenia termin byłby pusty."""
    cfg, conn = jdg
    offline24 = _wstaw_fakture_sprzedazy(
        conn, numer="FV/2027/10", data_wystawienia=date(2027, 3, 10), data_sprzedazy=date(2027, 3, 10)
    )
    awaria = _wstaw_fakture_sprzedazy(
        conn,
        numer="FV/2027/11",
        nabywca_nip="9999999999",
        data_wystawienia=date(2027, 3, 10),
        data_sprzedazy=date(2027, 3, 10),
    )
    for faktura, przypadek, zakonczono in ((offline24, None, None), (awaria, "awaria", "2027-03-01")):
        conn.execute(
            "UPDATE faktura_sprzedazy SET status = 'offline', tryb_wystawienia = 'offline', nr_ksef = NULL, "
            "srodowisko_offline = 'test', offline_przypadek = ?, offline_przypadek_zakonczono = ? WHERE id = ?",
            (przypadek, zakonczono, faktura),
        )
    conn.commit()

    lista = {w.faktura_id: w for w in uslugi_ksef.faktury_do_doslania(conn, date(2027, 12, 23))}
    assert lista[offline24].termin == date(2027, 3, 11)
    assert lista[awaria].termin == date(2027, 3, 10)
    assert lista[offline24].po_terminie and lista[awaria].po_terminie
    assert lista[offline24].srodowisko == "test"


def _wiersz(**zmiany) -> WierszFaktury:
    dane = dict(
        id=1, numer="FV/2027/1", data_wystawienia="2027-12-10", nabywca_nazwa="Firma Testowa",
        nabywca_nip="1111111111", brutto=Decimal("4674.00"), status="przyjeta", status_opis="przyjęta",
        nr_ksef="KSEF-TEST-1", sciezka_pdf=None, seria="FV",
    )
    dane.update(zmiany)
    return WierszFaktury(**dane)


def _fakty(wiersz: WierszFaktury, **zmiany) -> sprzedaz_widok._Fakty:
    dane = dict(
        wiersz=wiersz, srodowisko="test", proba=None, odrzucona_niezastapiona=False, przeterminowanie=None,
        uwaga=None, zaliczka_nierozliczona=False, kasowa=False, zaplacono_kasowo=Decimal("0"), reszta=None,
        ma_zal15=False, komunikat=False, handlowe=False,
    )
    dane.update(zmiany)
    return sprzedaz_widok._Fakty(**dane)


def test_nadplata_nie_jest_zaleglascia() -> None:
    """Faktura z nadpłatą (do_zaplaty < 0) ma dni po terminie w raporcie, ale nie jest przeterminowana: bez wezwania.
    Przed poprawką funkcja zwracała 23 i klucz `wezwanie` przechodził do listy."""
    zal = SimpleNamespace(do_zaplaty=Decimal("-70.00"), dni_po_terminie=23, uwaga_pokrycia=None)
    assert sprzedaz_widok.przeterminowanie_dni(zal) is None


def test_zaleglosc_liczy_dni_po_terminie() -> None:
    zal = SimpleNamespace(do_zaplaty=Decimal("1230.00"), dni_po_terminie=23, uwaga_pokrycia=None)
    assert sprzedaz_widok.przeterminowanie_dni(zal) == 23


def test_uwaga_pokrycia_wylacza_przeterminowanie() -> None:
    zal = SimpleNamespace(do_zaplaty=Decimal("1000.00"), dni_po_terminie=5, uwaga_pokrycia="zapłata bez kwoty w EUR")
    assert sprzedaz_widok.przeterminowanie_dni(zal) is None


def test_reszta_nadplaty_mowi_do_zwrotu() -> None:
    zal = SimpleNamespace(do_zaplaty=Decimal("-70.00"), uwaga_pokrycia=None, waluta="PLN")
    assert sprzedaz_widok.reszta_tekst(zal) == "do zwrotu 70,00 zł"


def test_uwaga_pokrycia_idzie_do_reszty() -> None:
    zal = SimpleNamespace(do_zaplaty=Decimal("1000.00"), uwaga_pokrycia="zapłata w PLN bez kwoty w EUR", waluta="EUR")
    assert sprzedaz_widok.reszta_tekst(zal) == "reszta nieznana: zapłata w PLN bez kwoty w EUR"


def test_kwota_niesie_oznaczenie_waluty_faktury() -> None:
    assert kwoty.formatuj_kwote_z_waluta(Decimal("4674.00"), "PLN") == "4\u00a0674,00 zł"
    assert kwoty.formatuj_kwote_z_waluta(Decimal("1000"), "EUR") == "1\u00a0000,00 EUR"
    assert kwoty.formatuj_kwote_z_waluta(Decimal("1000"), "") == "1\u00a0000,00 zł"


def test_gotowka_zostaje_przy_czesciowej_zaplacie() -> None:
    """Metoda kasowa, zapłacone 2000 z 4674: dalsza wpłata gotówką jest możliwa, a cofnięcie też."""
    f = _fakty(_wiersz(), kasowa=True, reszta=Decimal("2674.00"), zaplacono_kasowo=Decimal("2000.00"))
    klucze = sprzedaz_widok._klucze(f)
    assert "gotowka" in klucze and "cofnij_gotowke" in klucze


def test_gotowka_znika_po_pelnej_zaplacie() -> None:
    f = _fakty(_wiersz(), kasowa=True, reszta=Decimal("0.00"), zaplacono_kasowo=Decimal("4674.00"))
    klucze = sprzedaz_widok._klucze(f)
    assert "gotowka" not in klucze and "cofnij_gotowke" in klucze


def test_gotowka_tylko_przy_metodzie_kasowej() -> None:
    f = _fakty(_wiersz(), kasowa=False, reszta=Decimal("4674.00"))
    assert "gotowka" not in sprzedaz_widok._klucze(f)


def test_odrzucona_korekta_fk_mowi_co_zrobic() -> None:
    w = _wiersz(seria="FK", status="odrzucona", status_opis="odrzucona", nr_ksef=None)
    assert sprzedaz_widok._stan(_fakty(w)) == (
        "Odrzucona przez KSeF. Wystaw korektę jeszcze raz z faktury korygowanej."
    )


def test_zaliczka_w_spolce_nie_dostaje_zapisz_przychodu() -> None:
    """W spółce przychód zaliczki idzie przez dekret, a `zapisz_przychod` zawsze odmawia (księgi handlowe)."""
    w = _wiersz(seria="ZAL")
    spolka = _fakty(w, zaliczka_nierozliczona=True, handlowe=True)
    jdg = _fakty(w, zaliczka_nierozliczona=True, handlowe=False)
    assert "zapisz_przychod" not in sprzedaz_widok._klucze(spolka)
    assert "wystaw_rozliczeniowa" in sprzedaz_widok._klucze(spolka)
    assert "zapisz_przychod" in sprzedaz_widok._klucze(jdg)
    assert sprzedaz_widok._stan(spolka) == "Czeka na fakturę rozliczeniową"


def test_offline_z_komunikatem_nie_ma_dosylki() -> None:
    """Przypadek `komunikat` jest stanem końcowym: bez dosyłki, bez klucza `doslij` i bez stanu „Do dosłania”."""
    w = _wiersz(status="offline", status_opis="offline", nr_ksef=None, srodowisko_offline="test")
    f = _fakty(w, komunikat=True)
    klucze = sprzedaz_widok._klucze(f)
    assert "doslij" not in klucze and "powod_awarii" not in klucze
    assert sprzedaz_widok._stan(f) == "Offline, bez dosyłki (przypadek komunikat)"


def test_karta_z_uszkodzonym_xml_podaje_powod(jdg, tmp_path) -> None:
    """Uszkodzony XML daje lxml `XMLSyntaxError`, a nie `BladProgramuError`. Karta ma pokazać powód, nie wyjątek."""
    cfg, conn = jdg
    faktura = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/9")
    uszkodzony = tmp_path / "uciety.xml"
    uszkodzony.write_bytes(b"<Faktura><Fa>")
    conn.execute("UPDATE faktura_sprzedazy SET sciezka_xml = ? WHERE id = ?", (str(uszkodzony), faktura))
    conn.commit()
    pozycje, powod = sprzedaz_widok._pozycje(conn, faktura, "PLN")
    assert pozycje == ()
    assert powod
