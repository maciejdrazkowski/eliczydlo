"""Korekta faktury VAT RR po zapłacie z odliczeniem: korekta bez rejestru, rozliczenie zwrotu albo dopłaty
(art. 116 ust. 6a–6c ustawy o VAT), decyzje o odliczeniu, faktury sprzed migracji 0244, ilość zero w korekcie,
wskazanie nabywcy w KSeF, zapis nazwy i adresu dostawcy na fakturze.

Liczby policzone ręcznie. Faktura RR/2027/0001: 10 t po 1000 zł netto = 10 000 zł, zwrot 7 % = 700 zł. Zapłata
20.04.2027 na rachunek rolnika z tytułem z numerem i datą faktury. Korekta RR/2027/0002 z 25.04.2027.
Bez poprawki (korekta zapisuje rejestr i wymaga daty przepływu) te testy są czerwone."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.faktury import rr_pdf
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksef import widok as ksef_widok
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.rejestr_vat import vat_rr as dom
from eliczydlo.uslugi import vat_rr
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, zasiej_zbieg_tytulow
from tests.test_jpk_v7m import _zapisz_config

RACHUNEK_ROLNIKA = "10203040506070809010111213"
PESEL_ROLNIKA = "44051401458"
ADRES_ROLNIKA = "Wieś 1, 00-001 Wieś"


@pytest.fixture(autouse=True)
def _zegar_po_zaplatach_2027(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zapłaty RR z 2027 r. są z przyszłości dla zegara CI (2026 r.), więc zegar programu stoi po nich."""
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 12, 31, 10, 0, tzinfo=UTC))


@pytest.fixture
def cfg(tmp_path):
    plik = _zapisz_config(tmp_path)
    tekst = plik.read_text(encoding="utf-8")
    tekst = tekst.replace("[firma]\n", '[firma]\nadres = "ul. Testowa 1, 00-001 Testowo"\n', 1)
    tekst = tekst.replace("[dzialalnosc]\n", '[dzialalnosc]\nstatus_vat = "czynny"\n', 1)
    plik.write_text(tekst, encoding="utf-8")
    return core_config.wczytaj(sciezka_config=plik)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_podmiot(polaczenie)
    for rok in (2023, 2024, 2026, 2027):
        kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=rok, data_spisu=date(rok, 1, 4), wartosc=Decimal("0"))
    yield polaczenie
    polaczenie.close()


def _kontekst() -> Kontekst:
    return Kontekst.nowy(entity_id=NIP_TESTOWY, source="cli", reason="test: korekta VAT RR po zapłacie")


def _rolnik(conn: sqlite3.Connection, *, rachunek: str | None = RACHUNEK_ROLNIKA) -> int:
    return vat_rr.dodaj_rolnika(
        conn,
        kontekst=_kontekst(),
        nazwa="Jan Kowalski",
        adres=ADRES_ROLNIKA,
        pesel=PESEL_ROLNIKA,
        nip=None,
        rachunek=rachunek,
        data_oswiadczenia=date(2027, 1, 2),
        wskazany_w_ksef=False,
    )


def _wystaw(cfg, conn, rolnik_id: int, **zmiany):
    dane = dict(
        rolnik_id=rolnik_id,
        data_nabycia=date(2027, 4, 15),
        data_wystawienia=date(2027, 4, 15),
        produkt="Pszenica konsumpcyjna",
        klasa_jakosc="klasa I",
        jednostka="t",
        ilosc="10",
        cena="1000",
        zwiazane_z_dostawa=True,
        dostawa_ciagla=False,
    )
    dane.update(zmiany)
    return vat_rr.wystaw_fakture(cfg, conn, kontekst=_kontekst(), **dane)


def _zaplac(cfg, conn, faktura_rr_id: int, **zmiany):
    dane = dict(
        faktura_rr_id=faktura_rr_id,
        data_zaplaty=date(2027, 4, 20),
        forma="przelew",
        rachunek=RACHUNEK_ROLNIKA,
        tytul_przelewu=dom.tytul_podpowiedz("RR/2027/0001", date(2027, 4, 15)),
    )
    dane.update(zmiany)
    return vat_rr.zaplac_fakture(cfg, conn, kontekst=_kontekst(), **dane)


def _korekta(cfg, conn, faktura_rr_id: int, *, ilosc: str, cena: str = "1000", data: date = date(2027, 4, 25)):
    return vat_rr.skoryguj_fakture(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_rr_id=faktura_rr_id,
        data_wystawienia_korekty=data,
        ilosc=ilosc,
        cena=cena,
        oczywista_omylka=False,
    )


def _rozlicz(cfg, conn, korekta_id: int, **zmiany):
    dane = dict(
        korekta_id=korekta_id,
        data_przeplywu=date(2027, 5, 3),
        rachunek=None,
        tytul_przelewu=None,
        dokument_zaplaty=None,
        dokument_ma_numer_korekty=False,
        dzisiaj=date(2027, 6, 1),
    )
    dane.update(zmiany)
    return vat_rr.rozlicz_korekte(cfg, conn, kontekst=_kontekst(), **dane)


def _tytul_korekty(numer: str, data: date) -> str:
    return dom.tytul_korekty_podpowiedz(numer, data)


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
    return sum(
        (Decimal(w[0]) for w in conn.execute(
            "SELECT kol12_zakup_towarow FROM kpir_wpis WHERE miesiac = ?", (miesiac,)
        ).fetchall()),
        Decimal("0"),
    )


def _zaplacona_z_odliczeniem(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id)
    return wynik


def test_korekta_po_zaplacie_nie_zapisuje_rejestru_i_czeka_na_rozliczenie(cfg, conn):
    # Netto 10 000 → 6 000 zł, zwrot 700 → 420 zł. KPiR w kwietniu: 10 000 − 4 000 = 6 000 zł. Zwrot nie wchodzi do
    # KPiR, bo zapłata dała odliczenie. Rejestr VAT korekty nie powstaje przy korekcie (brak daty przepływu).
    wynik = _zaplacona_z_odliczeniem(cfg, conn)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="6")

    assert korekta.numer == "RR/2027/0002"
    assert korekta.do_rozliczenia is True
    assert _rejestr(conn, "RR/2027/0002") == []
    assert _rejestr(conn, "RR/2027/0001") == [("2027-04", "VAT_RR", "pelne", "10000.00", "700.00", 1, "RR/2027/0001")]
    assert _kpir_koszt(conn, "2027-04") == Decimal("6000")


def test_zwrot_rolnika_zmniejsza_odliczenie_w_okresie_zwrotu(cfg, conn):
    # Zwrot 280 zł (420 − 700) od rolnika 03.05.2027: odliczenie spada w maju (art. 116 ust. 6a pkt 1).
    wynik = _zaplacona_z_odliczeniem(cfg, conn)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="6")

    rozliczenie = _rozlicz(cfg, conn, korekta.id, tytul_przelewu=_tytul_korekty("RR/2027/0002", date(2027, 4, 25)))

    assert rozliczenie.rodzaj == "zwrot"
    assert rozliczenie.zmiana_zwrotu == Decimal("-280")
    assert rozliczenie.ma_prawo_odliczenia is True
    assert rozliczenie.okres_vat == "2027-05"
    assert rozliczenie.kpir_wpis_id is None
    assert _rejestr(conn, "RR/2027/0002") == [("2027-05", "VAT_RR", "pelne", "-4000.00", "-280.00", 1, "RR/2027/0002")]
    assert _kpir_koszt(conn, "2027-05") == Decimal("0")


def test_doplata_na_rachunek_rolnika_z_numerem_i_data_korekty_daje_odliczenie(cfg, conn):
    # Korekta do 11 000 zł netto, zwrot 770 zł: dopłata 70 zł. Netto 1 000 zł idzie do KPiR w kwietniu (10 000 → 11 000).
    wynik = _zaplacona_z_odliczeniem(cfg, conn)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="11")

    rozliczenie = _rozlicz(
        cfg,
        conn,
        korekta.id,
        rachunek=RACHUNEK_ROLNIKA,
        tytul_przelewu=_tytul_korekty("RR/2027/0002", date(2027, 4, 25)),
    )

    assert rozliczenie.rodzaj == "doplata"
    assert rozliczenie.zmiana_zwrotu == Decimal("70")
    assert rozliczenie.ma_prawo_odliczenia is True
    assert _rejestr(conn, "RR/2027/0002") == [("2027-05", "VAT_RR", "pelne", "1000.00", "70.00", 1, "RR/2027/0002")]
    assert _kpir_koszt(conn, "2027-04") == Decimal("11000")


def test_doplata_bez_rachunku_rolnika_nie_daje_odliczenia_i_idzie_w_koszt(cfg, conn):
    # Dopłata 70 zł bez rachunku rolnika: wiersz rejestru ma `brak` i puste K_42/K_43 (art. 116 ust. 6b). Zwrot 70 zł
    # idzie w koszt KPiR w miesiącu korekty: 10 000 + 1 000 + 70 = 11 070 zł.
    wynik = _zaplacona_z_odliczeniem(cfg, conn)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="11")

    rozliczenie = _rozlicz(
        cfg, conn, korekta.id, rachunek=None, tytul_przelewu=_tytul_korekty("RR/2027/0002", date(2027, 4, 25))
    )

    assert rozliczenie.rodzaj == "doplata"
    assert rozliczenie.ma_prawo_odliczenia is False
    assert "ust. 6b" in rozliczenie.powod
    assert rozliczenie.kpir_wpis_id is not None
    assert _rejestr(conn, "RR/2027/0002") == [("2027-05", "VAT_RR", "brak", None, None, 1, "RR/2027/0002")]
    assert _kpir_koszt(conn, "2027-04") == Decimal("11070")


def test_doplata_z_tytulem_bez_numeru_korekty_nie_daje_odliczenia(cfg, conn):
    # Art. 116 ust. 6c: dokument dopłaty ma nieść numer i datę korekty. Sam tytuł bez nich nie wystarcza.
    wynik = _zaplacona_z_odliczeniem(cfg, conn)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="11")

    rozliczenie = _rozlicz(cfg, conn, korekta.id, rachunek=RACHUNEK_ROLNIKA, tytul_przelewu="Dopłata za zboże")

    assert rozliczenie.ma_prawo_odliczenia is False
    assert "ust. 6c" in rozliczenie.powod


def test_rozliczenie_odmawia_przed_korekta_i_w_przyszlosci(cfg, conn):
    wynik = _zaplacona_z_odliczeniem(cfg, conn)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="6", data=date(2027, 4, 25))
    tytul = _tytul_korekty("RR/2027/0002", date(2027, 4, 25))

    with pytest.raises(NieprawidloweDaneError, match="przed korektą"):
        _rozlicz(cfg, conn, korekta.id, data_przeplywu=date(2027, 4, 20), tytul_przelewu=tytul)
    with pytest.raises(NieprawidloweDaneError, match="w przyszłości"):
        _rozlicz(cfg, conn, korekta.id, data_przeplywu=date(2027, 5, 3), dzisiaj=date(2027, 5, 1), tytul_przelewu=tytul)
    assert _rejestr(conn, "RR/2027/0002") == []


def test_rozliczona_korekta_nie_rozlicza_sie_drugi_raz(cfg, conn):
    wynik = _zaplacona_z_odliczeniem(cfg, conn)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="6")
    tytul = _tytul_korekty("RR/2027/0002", date(2027, 4, 25))
    _rozlicz(cfg, conn, korekta.id, tytul_przelewu=tytul)

    with pytest.raises(NieprawidloweDaneError, match="już rozliczona"):
        _rozlicz(cfg, conn, korekta.id, tytul_przelewu=tytul)
    assert len(_rejestr(conn, "RR/2027/0002")) == 1


def test_faktura_bez_odliczenia_nie_ma_zwrotu_do_rozliczenia(cfg, conn):
    # Zapłata bez tytułu z numerem faktury: zwrot 700 zł w KPiR w kwietniu. Korekta zmienia KPiR od razu.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id, tytul_przelewu=None)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="6")

    assert korekta.do_rozliczenia is False
    # 10 000 + 700 (zwrot w koszcie) − 4 280 (netto i zwrot korekty) = 6 420 zł.
    assert _kpir_koszt(conn, "2027-04") == Decimal("6420")
    with pytest.raises(NieprawidloweDaneError, match="nie ma zwrotu do rozliczenia"):
        _rozlicz(cfg, conn, korekta.id, tytul_przelewu=_tytul_korekty("RR/2027/0002", date(2027, 4, 25)))


def test_doplata_z_odliczeniem_po_zaplacie_bez_odliczenia_liczy_sie_raz(cfg, conn):
    # Ręcznie: netto 10 000, zwrot 700, przelew bez tytułu, więc bez odliczenia (gotówka nie przyjmuje korekty po
    # zapłacie). Korekta w górę na 11 000 i 770, dopłata 1 070 na rachunek rolnika z numerem i datą korekty daje
    # odliczenie i własny wiersz VATRRK 1 000 / 70. Wiersz wystawienia zostaje więc 10 000 / 700, a suma listy to
    # 11 000 / 770. KPiR w kwietniu: 10 000 + 700 + 1 070 − 70 = 11 700 zł.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id, tytul_przelewu=None)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="11")
    rozliczenie = _rozlicz(
        cfg,
        conn,
        korekta.id,
        rachunek=RACHUNEK_ROLNIKA,
        tytul_przelewu=_tytul_korekty("RR/2027/0002", date(2027, 4, 25)),
    )
    assert rozliczenie.ma_prawo_odliczenia is True

    (fz_wystawienia,) = conn.execute(
        "SELECT faktura_zakupu_wystawienia_id FROM faktura_rr WHERE id = ?", (wynik.id,)
    ).fetchone()
    (fz_doplaty,) = conn.execute("SELECT id FROM faktura_zakupu WHERE nr_ksef = 'VATRRK/RR/2027/0002'").fetchone()
    wiersze = {w.id: (w.netto, w.vat) for w in ksef_widok.faktury_zakupu_roku(conn, 2027)}
    assert wiersze == {
        fz_wystawienia: (Decimal("10000"), Decimal("700")),
        fz_doplaty: (Decimal("1000"), Decimal("70")),
    }
    assert rv_model.kwota_wiersza_zakupu(conn, fz_wystawienia) == Decimal("10700")
    assert _kpir_koszt(conn, "2027-04") == Decimal("11700")


def test_druga_korekta_po_zaplacie_nie_czeka_na_rozliczenie_pierwszej(cfg, conn):
    # Każda korekta ma własne rozliczenie, więc druga przechodzi bez rozliczenia pierwszej (brak odmowy).
    wynik = _zaplacona_z_odliczeniem(cfg, conn)
    _korekta(cfg, conn, wynik.id, ilosc="6")
    druga = _korekta(cfg, conn, wynik.id, ilosc="7", data=date(2027, 4, 26))
    assert druga.netto_po == Decimal("7000.00")


def test_korekty_znoszace_sie_nawzajem_zamykaja_sie_bez_wiersza_rejestru(cfg, conn):
    # Ręcznie: zapłata z odliczeniem, netto 10 000 zł, zwrot 700 zł. Korekta do 8 szt. (netto 8 000, zwrot 560) i potem
    # do 10 szt. (netto 10 000, zwrot 700): zmiany −2 000 / −140 i +2 000 / +140 znoszą się. Bez przepływu rejestr
    # zostaje 10 000 / 700. Wspólne rozliczenie drugiej korekty zamyka obie bez wiersza rejestru.
    wynik = _zaplacona_z_odliczeniem(cfg, conn)
    _korekta(cfg, conn, wynik.id, ilosc="8")
    druga = _korekta(cfg, conn, wynik.id, ilosc="10", data=date(2027, 4, 26))
    assert [tuple(w) for w in conn.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE dowod_zakupu = ?", ("RR/2027/0001",)
    ).fetchall()] == [("10000.00", "700.00")]

    rozliczenie = _rozlicz(cfg, conn, druga.id)
    assert rozliczenie.rejestr_zakup_id is None
    assert [tuple(w) for w in conn.execute(
        "SELECT data_przeplywu FROM faktura_rr WHERE korygowana_id = ?", (wynik.id,)
    ).fetchall()] == [("2027-05-03",), ("2027-05-03",)]
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup WHERE dowod_zakupu LIKE 'RR/2027/000%'").fetchone()[0] == 1


def test_zwrot_gotowka_zdejmuje_z_kpir_dopłate_gotowka_bez_zmiany_odliczenia(cfg, conn):
    # Ręcznie (N2): zapłata z odliczeniem, netto 10 000, zwrot 700, rejestr 10 000 / 700. Dopłata gotówką do 11 000 zł
    # netto (zwrot 770): +1 000 / +70. Rozliczona bez rachunku, więc bez odliczenia: 70 zł wchodzi w koszt KPiR.
    # Zwrot do 10 000 zł netto (zwrot 700): −1 000 / −70. Nieodliczona część zwrotu (70 zł) schodzi z kosztu KPiR,
    # a rejestr zostaje 10 000 / 700. KPiR w kwietniu: 10 000 + 1 000 + 70 − 1 000 − 70 = 10 000 zł.
    wynik = _zaplacona_z_odliczeniem(cfg, conn)
    doplata = _korekta(cfg, conn, wynik.id, ilosc="11")
    _rozlicz(cfg, conn, doplata.id, data_przeplywu=date(2027, 4, 30))
    zwrot = _korekta(cfg, conn, wynik.id, ilosc="10", data=date(2027, 4, 26))
    _rozlicz(cfg, conn, zwrot.id, data_przeplywu=date(2027, 5, 3))

    assert [tuple(w) for w in conn.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE dowod_zakupu = ?", ("RR/2027/0001",)
    ).fetchall()] == [("10000.00", "700.00")]
    assert _kpir_koszt(conn, "2027-04") == Decimal("10000")


def test_korekta_rolnika_wskazanego_w_ksef_odmawia(cfg, conn):
    # Ta sama odmowa co przy wystawieniu (art. 116 ust. 3i): korekta RR też idzie wyłącznie przez KSeF.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    vat_rr.zmien_rolnika(
        conn,
        kontekst=_kontekst(),
        rolnik_id=rolnik_id,
        adres=ADRES_ROLNIKA,
        rachunek=RACHUNEK_ROLNIKA,
        wskazany_w_ksef=True,
    )

    with pytest.raises(NieprawidloweDaneError, match="KSeF"):
        _korekta(cfg, conn, wynik.id, ilosc="6")
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr WHERE rodzaj = 'korekta'").fetchone()[0] == 0


def test_ilosc_zero_dopuszczona_tylko_w_korekcie(cfg, conn):
    # Zwrot całej dostawy zeruje ilość (art. 116 ust. 5d pkt 2): korekta z zerem przechodzi, a wystawienie odmawia.
    rolnik_id = _rolnik(conn)
    with pytest.raises(NieprawidloweDaneError, match="musi być dodatnie"):
        _wystaw(cfg, conn, rolnik_id, ilosc="0")

    wynik = _wystaw(cfg, conn, rolnik_id)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="0")

    assert korekta.netto_po == Decimal("0")
    assert korekta.zwrot_po == Decimal("0")
    # KPiR w kwietniu: 10 000 − 10 000 = 0 zł (faktura niezapłacona, zwrot nie był w KPiR).
    assert _kpir_koszt(conn, "2027-04") == Decimal("0")


def test_wydruk_korekty_po_zaplacie_mowi_o_zwrocie_i_niesie_dane_z_wystawienia(cfg, conn, monkeypatch):
    # Napis na korekcie: zwrot albo dopłata, tytuł z numerem i datą korekty (art. 116 ust. 6c). Nazwa i adres
    # dostawcy idą z faktury, więc zmiana adresu rolnika nie zmienia wydruku faktury pierwotnej.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="6")
    vat_rr.zmien_rolnika(
        conn,
        kontekst=_kontekst(),
        rolnik_id=rolnik_id,
        adres="Nowa 2, 00-002 Nowe",
        rachunek=RACHUNEK_ROLNIKA,
        wskazany_w_ksef=False,
    )
    zapisane = []
    monkeypatch.setattr(rr_pdf, "zbuduj_pdf", lambda dane, sciezka: zapisane.append(dane) or sciezka)

    vat_rr.pdf(cfg, conn, faktura_rr_id=korekta.id)
    vat_rr.pdf(cfg, conn, faktura_rr_id=wynik.id)

    assert "ust. 6c" in zapisane[0].zaplata
    assert "zwrot" in zapisane[0].zaplata
    assert zapisane[1].dostawca_adres == ADRES_ROLNIKA


def test_rozliczenie_zwrotu_pojawia_sie_w_wydruku_korekty(cfg, conn, monkeypatch):
    wynik = _zaplacona_z_odliczeniem(cfg, conn)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="6")
    _rozlicz(cfg, conn, korekta.id, tytul_przelewu=_tytul_korekty("RR/2027/0002", date(2027, 4, 25)))
    zapisane = []
    monkeypatch.setattr(rr_pdf, "zbuduj_pdf", lambda dane, sciezka: zapisane.append(dane) or sciezka)

    vat_rr.pdf(cfg, conn, faktura_rr_id=korekta.id)

    assert "Rozliczenie różnicy zwrotu: zwrot -280" in zapisane[0].zaplata
    assert "z odliczeniem" in zapisane[0].zaplata


def test_faktura_sprzed_migracji_0244_nie_konczy_korekty_typeerrorem(cfg, conn):
    # Faktura bez wiersza kosztu z wystawienia (sprzed 0244), niezapłacona. Korekta najpierw wpisuje netto stanu
    # wyjściowego w miesiącu wystawienia (10 000 zł), a potem różnicę (−4 000 zł): w kwietniu zostaje 6 000 zł.
    rolnik_id = _rolnik(conn)
    conn.execute(
        "INSERT INTO faktura_rr (rolnik_id, rok, numer_kolejny, numer, data_nabycia, data_wystawienia, "
        "zwiazane_z_dostawa, produkt, klasa_jakosc, jednostka, ilosc, cena_jednostkowa, wartosc_netto, "
        "stawka_zwrotu, kwota_zwrotu, wartosc_brutto, dostawca_nazwa, dostawca_adres) "
        "VALUES (?, 2027, 1, 'RR/2027/0001', '2027-04-15', '2027-04-15', 1, 'Pszenica konsumpcyjna', 'klasa I', 't', "
        "'10', '1000', '10000.00', '0.07', '700.00', '10700.00', 'Jan Kowalski', ?)",
        (rolnik_id, ADRES_ROLNIKA),
    )
    faktura_id = int(conn.execute("SELECT id FROM faktura_rr WHERE numer = 'RR/2027/0001'").fetchone()[0])

    korekta = _korekta(cfg, conn, faktura_id, ilosc="6")

    assert korekta.netto_po == Decimal("6000.00")
    assert _kpir_koszt(conn, "2027-04") == Decimal("6000")
    wiazanie = conn.execute(
        "SELECT faktura_zakupu_wystawienia_id FROM faktura_rr WHERE id = ?", (faktura_id,)
    ).fetchone()[0]
    assert wiazanie is not None


def _zloz_jpk_za(conn: sqlite3.Connection, okres: str) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', ?, '2027-11-25', 'przyjete', 'recznie')",
        (okres,),
    )


def test_zwrot_w_okresie_ze_zlozonym_jpk_mowi_o_korekcie_ewidencji(cfg, conn):
    # Ręcznie: 1 szt. po 7000 zł netto, zwrot 490 zł, zapłata 20.04.2027 z odliczeniem. Korekta 5.05.2027 do 700 zł:
    # zwrot −441 zł. Przepływ 15.10.2027 pisze wiersz rejestru w październiku, a JPK za październik jest już złożony,
    # więc odpowiedź mówi o korekcie ewidencji (art. 109 ust. 3e ustawy o VAT).
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    _zaplac(cfg, conn, wynik.id)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="1", cena="700", data=date(2027, 5, 5))
    _zloz_jpk_za(conn, "2027-10")

    rozliczenie = _rozlicz(cfg, conn, korekta.id, data_przeplywu=date(2027, 10, 15), dzisiaj=date(2027, 10, 15))

    assert rozliczenie.okres_vat == "2027-10"
    assert rozliczenie.rejestr_zakup_id is not None
    assert rozliczenie.korekta_jpk is not None
    assert "korekt" in rozliczenie.korekta_jpk


def test_zwrot_w_okresie_bez_zlozonego_jpk_nie_ma_zdania_o_korekcie(cfg, conn):
    # Ten sam przebieg co wyżej, bez złożonego JPK za październik: wiersz powstaje, zdania o korekcie nie ma.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    _zaplac(cfg, conn, wynik.id)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="1", cena="700", data=date(2027, 5, 5))

    rozliczenie = _rozlicz(cfg, conn, korekta.id, data_przeplywu=date(2027, 10, 15), dzisiaj=date(2027, 10, 15))

    assert rozliczenie.rejestr_zakup_id is not None
    assert rozliczenie.korekta_jpk is None


def test_doplata_bez_odliczenia_w_okresie_ze_zlozonym_jpk_nie_ma_zdania_o_korekcie(cfg, conn):
    # Ręcznie: 1 szt. po 700 zł netto, zwrot 49 zł, zapłata 20.04.2027 z odliczeniem. Korekta 5.05.2027 do 7000 zł:
    # dopłata 441 zł. Dopłata bez tytułu z numerem korekty nie daje odliczenia, więc wiersz ma prawo „brak” i nie wchodzi
    # do JPK. Złożony JPK za październik nie ma wtedy czego korygować, więc zdania nie ma.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="700")
    _zaplac(cfg, conn, wynik.id)
    korekta = _korekta(cfg, conn, wynik.id, ilosc="1", cena="7000", data=date(2027, 5, 5))
    _zloz_jpk_za(conn, "2027-10")

    rozliczenie = _rozlicz(cfg, conn, korekta.id, data_przeplywu=date(2027, 10, 15), dzisiaj=date(2027, 10, 15))

    assert rozliczenie.ma_prawo_odliczenia is False
    assert rozliczenie.korekta_jpk is None


def _przygotuj_zaplacona_korekte(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    _zaplac(cfg, conn, wynik.id)
    return _korekta(cfg, conn, wynik.id, ilosc="1", cena="700", data=date(2027, 5, 5))


def test_zwrot_w_kwartale_ze_recznym_wpisem_jpk_v7k_mowi_o_korekcie(cfg, conn):
    # Ręcznie: wpis JPK_V7K za 2027-10 (kanał inny) niesie deklarację za cały kwartał październik-grudzień. Przepływ
    # 15.11.2027 wpisuje się w ten kwartał, więc zdanie o korekcie ewidencji musi być.
    korekta = _przygotuj_zaplacona_korekte(cfg, conn)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7K', '2027-10', '2027-11-20', 'przyjete', 'recznie')"
    )

    rozliczenie = _rozlicz(cfg, conn, korekta.id, data_przeplywu=date(2027, 11, 15), dzisiaj=date(2027, 11, 15))

    assert rozliczenie.okres_vat == "2027-11"
    assert rozliczenie.korekta_jpk is not None
    assert "korekt" in rozliczenie.korekta_jpk


def test_zlozony_jpk_za_pozniejszy_miesiac_nie_daje_zdania_o_korekcie(cfg, conn):
    # Ręcznie: JPK_V7M za listopad 2027 jest złożony, a zwrot wpisuje się w październik. Złożony późniejszy plik nie jest
    # korektą ewidencji października, więc zdania nie ma, a wiersz rejestru powstaje.
    korekta = _przygotuj_zaplacona_korekte(cfg, conn)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2027-11', '2027-12-20', 'przyjete', 'recznie')"
    )

    rozliczenie = _rozlicz(cfg, conn, korekta.id, data_przeplywu=date(2027, 10, 15), dzisiaj=date(2027, 10, 15))

    assert rozliczenie.rejestr_zakup_id is not None
    assert rozliczenie.korekta_jpk is None


def test_wysylka_jpk_bez_wyniku_daje_zdanie_bez_twierdzenia_o_zlozeniu(cfg, conn):
    # Ręcznie: wysyłka JPK za październik na bramkę produkcyjną nie ma zakończenia, więc nie wiadomo, czy urząd ją przyjął.
    # Zdanie o korekcie idzie wtedy warunkowo i nie twierdzi, że JPK jest złożony.
    korekta = _przygotuj_zaplacona_korekte(cfg, conn)
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2027-10', 'v7m.xml', '0', '0', '0', '0', '0', '0')"
    )
    conn.execute("INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) VALUES ('2027-10', 'prod', 'token_eus')")

    rozliczenie = _rozlicz(cfg, conn, korekta.id, data_przeplywu=date(2027, 10, 15), dzisiaj=date(2027, 10, 15))

    assert rozliczenie.korekta_jpk is not None
    assert "nie ma wyniku" in rozliczenie.korekta_jpk
    assert "jest już złożony" not in rozliczenie.korekta_jpk
