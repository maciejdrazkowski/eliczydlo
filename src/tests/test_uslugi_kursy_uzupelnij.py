"""Uzupełnienie kursu NBP faktury zakupu, którego odbiór z KSeF nie pobrał, bo NBP nie odpowiedział.

Odbiór z brakiem kursu sprawdza test_ksef_zakup_kurs_okres.py. Tu: wpis człowieka i pobranie
z NBP zapisują ten sam kurs, tabelę i netto w złotych, a program odmawia tam, gdzie nie zna wartości.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from decimal import Decimal

import httpx
import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import kursy as uslugi_kursy
from eliczydlo.uslugi import skrzynka
from tests.conftest import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_uslugi_skrzynka import cfg  # noqa: F401 — fikstura konfiguracji
from tests.test_ksef_zakup_kurs_okres import _faktura_zakupu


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


def _nbp(status: int = 200, zapytania: list[str] | None = None) -> httpx.Client:
    """Tabela A z kursem EUR 4,31 dla każdego dnia; `status` 503 to NBP, który nie odpowiada.
    `zapytania` zbiera adresy, o które pyta program. Atrapa oddaje tabelę z 2026-09-07 bez względu na dzień
    w adresie, więc tylko adres pokazuje, za który dzień kurs został pobrany."""

    def odpowiedz(request: httpx.Request) -> httpx.Response:
        if zapytania is not None:
            zapytania.append(str(request.url))
        if status != 200:
            return httpx.Response(status)
        tabela = [{"table": "A", "no": "173/A/NBP/2026", "effectiveDate": "2026-09-07",
                   "rates": [{"code": "EUR", "mid": 4.31}]}]
        return httpx.Response(200, text=json.dumps(tabela))

    return httpx.Client(transport=httpx.MockTransport(odpowiedz))


def _kontekst():
    return kontekst_testowy()


def test_wpis_czlowieka_zapisuje_kurs_tabele_i_netto_pln(conn):
    # 100,00 EUR x 4,3100 = 431,00 zł: ta sama kwota co przy odbiorze z kursem (art. 11a ust. 2 PIT).
    fid = _faktura_zakupu(conn, nr="EUR-1", waluta="EUR", netto="100.00", data_wystawienia="2026-09-08")

    wynik = uslugi_kursy.uzupelnij_kurs_zakupu(
        None, conn, fid, kontekst=_kontekst(), kurs=Decimal("4.31"), tabela="173/A/NBP/2026"
    )

    assert wynik.zrodlo == "reczny"
    assert wynik.netto_pln == Decimal("431.00")
    wiersz = conn.execute("SELECT kurs_nbp, tabela_nbp, netto_pln FROM faktura_zakupu WHERE id = ?", (fid,)).fetchone()
    assert tuple(wiersz) == ("4,31", "173/A/NBP/2026", "431.00")
    zdarzenie = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_zakupu_kurs_uzupelniony' AND encja_id = ?",
        (fid,),
    ).fetchone()[0]
    assert zdarzenie == 1


def test_z_nbp_pobiera_kurs_z_dnia_przed_wystawieniem(conn):
    # Wystawienie 8.09.2026, wykonanie 10.09. Kurs z ostatniego dnia roboczego przed wystawieniem to 7.09.
    # Data wykonania jest inna, żeby pomyłka programu (wykonanie zamiast wystawienia albo dzisiaj) dała inny adres.
    fid = _faktura_zakupu(
        conn, nr="EUR-2", waluta="EUR", netto="100.00", data_wystawienia="2026-09-08", data_wykonania="2026-09-10"
    )
    zapytania: list[str] = []

    wynik = uslugi_kursy.uzupelnij_kurs_zakupu(
        None, conn, fid, kontekst=_kontekst(), z_nbp=True, client=_nbp(zapytania=zapytania)
    )

    # Pierwsze zapytanie to kurs PIT; kurs VAT (jeśli potrzebny) idzie po nim.
    assert zapytania[0].split("/tables/A/")[1].split("/")[0] == "2026-09-07"
    assert wynik.zrodlo == "nbp"
    assert wynik.kurs == Decimal("4.31")
    assert wynik.data_publikacji == date(2026, 9, 7)
    assert wynik.netto_pln == Decimal("431.00")
    assert conn.execute("SELECT tabela_nbp FROM faktura_zakupu WHERE id = ?", (fid,)).fetchone()[0] == "173/A/NBP/2026"


def test_nbp_bez_odpowiedzi_odmawia_i_nic_nie_zapisuje(conn):
    fid = _faktura_zakupu(conn, nr="EUR-3", waluta="EUR", netto="100.00")

    with pytest.raises(NieprawidloweDaneError, match="NIE POBRANO kursu EUR z NBP") as blad:
        uslugi_kursy.uzupelnij_kurs_zakupu(None, conn, fid, kontekst=_kontekst(), z_nbp=True, client=_nbp(503))

    assert blad.value.kod == "kurs.nbp_niedostepny"
    assert conn.execute("SELECT kurs_nbp FROM faktura_zakupu WHERE id = ?", (fid,)).fetchone()[0] is None


@pytest.mark.parametrize(
    "argumenty, kod",
    [
        ({"z_nbp": True, "kurs": Decimal("4.31"), "tabela": "T"}, "kurs.tryb"),
        ({}, "kurs.tryb"),
        ({"kurs": Decimal("0"), "tabela": "T"}, "kurs.zle_dane"),
        ({"kurs": Decimal("4.31"), "tabela": "  "}, "kurs.zle_dane"),
    ],
)
def test_zle_tryby_i_dane_to_odmowa(conn, argumenty, kod):
    fid = _faktura_zakupu(conn, nr="EUR-4", waluta="EUR", netto="100.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kursy.uzupelnij_kurs_zakupu(None, conn, fid, kontekst=_kontekst(), **argumenty)

    assert blad.value.kod == kod


def test_faktura_w_zlotych_nie_przyjmuje_uzupelnienia(conn):
    pln = _faktura_zakupu(conn, nr="PLN-1", waluta="PLN", netto="100.00")

    with pytest.raises(NieprawidloweDaneError) as blad_pln:
        uslugi_kursy.uzupelnij_kurs_zakupu(None, conn, pln, kontekst=_kontekst(), kurs=Decimal("1"), tabela="T")

    assert blad_pln.value.kod == "kurs.faktura_pln"


def test_skrzynka_pokazuje_fakture_bez_kursu_do_chwili_uzupelnienia(conn, cfg):
    fid = _faktura_zakupu(conn, nr="EUR-6", waluta="EUR", netto="100.00")
    assert [p.identyfikator for p in skrzynka._pozycje_kursow_zakupu(cfg, conn)] == [f"kurs:zakup-bez-kursu:{fid}"]

    uslugi_kursy.uzupelnij_kurs_zakupu(None, conn, fid, kontekst=_kontekst(), kurs=Decimal("4.31"), tabela="T")

    assert skrzynka._pozycje_kursow_zakupu(cfg, conn) == ()


def test_rownolegle_uzupelnienie_nie_nadpisuje_kursu_i_nie_pisze_do_dziennika(conn, tmp_path):
    # Sieć NBP trwa poza transakcją. W tym czasie druga ścieżka (okno, kurs ręczny) zapisuje kurs 4,20:
    # 100,00 EUR x 4,20 = 420,00 zł. Pobranie z NBP (4,31 = 431,00 zł) nie może go nadpisać ani
    # zostawić wpisu w dzienniku o kursie, którego w bazie nie ma.
    fid = _faktura_zakupu(conn, nr="EUR-7", waluta="EUR", netto="100.00", data_wystawienia="2026-09-08")

    def drugie_uzupelnienie(request: httpx.Request) -> httpx.Response:
        obcy = sqlite3.connect(tmp_path / "test.db", isolation_level=None)
        try:
            obcy.execute(
                "UPDATE faktura_zakupu SET kurs_nbp = '4,20', tabela_nbp = '172/A/NBP/2026', "
                "netto_pln = '420.00' WHERE id = ?",
                (fid,),
            )
        finally:
            obcy.close()
        tabela = [{"table": "A", "no": "173/A/NBP/2026", "effectiveDate": "2026-09-07",
                   "rates": [{"code": "EUR", "mid": 4.31}]}]
        return httpx.Response(200, text=json.dumps(tabela))

    klient = httpx.Client(transport=httpx.MockTransport(drugie_uzupelnienie))
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kursy.uzupelnij_kurs_zakupu(None, conn, fid, kontekst=_kontekst(), z_nbp=True, client=klient)

    assert blad.value.kod == "kurs.juz_jest"
    wiersz = conn.execute("SELECT kurs_nbp, netto_pln FROM faktura_zakupu WHERE id = ?", (fid,)).fetchone()
    assert tuple(wiersz) == ("4,20", "420.00")
    zdarzenia = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_zakupu_kurs_uzupelniony' AND encja_id = ?",
        (fid,),
    ).fetchone()[0]
    assert zdarzenia == 0


def test_reczny_kurs_vat_z_tabela_b_odblokowuje_zakup_w_walucie_spoza_tabeli_a(conn):
    # Wykonanie 7.09.2026 (poniedziałek) przed wystawieniem 8.09.2026: obowiązek 7.09, więc kurs VAT z tabeli
    # z 4.09 (piątek), a kurs PIT z 7.09. Tabela A tego nie ma dla waluty z tabeli B, więc kurs VAT wpisuje człowiek.
    # Ręcznie: 100,00 EUR x 4,3100 = 431,00 zł netto (kurs PIT), VAT liczy kurs VAT 4,3000 z tabeli B.
    fid = _faktura_zakupu(
        conn, nr="EUR-VAT-B", waluta="EUR", netto="100.00", data_wystawienia="2026-09-08", data_wykonania="2026-09-07"
    )

    wynik = uslugi_kursy.uzupelnij_kurs_zakupu(
        None,
        conn,
        fid,
        kontekst=_kontekst(),
        kurs=Decimal("4.31"),
        tabela="173/A/NBP/2026",
        kurs_vat_reczny=Decimal("4.30"),
        tabela_vat_reczna="173/B/NBP/2026",
    )

    assert wynik.kurs_vat == Decimal("4.30")
    assert wynik.tabela_vat == "173/B/NBP/2026"
    assert wynik.data_publikacji_vat is None
    assert wynik.netto_pln == Decimal("431.00")
    wiersz = conn.execute(
        "SELECT kurs_nbp, netto_pln, kurs_vat, tabela_vat, data_obowiazku FROM faktura_zakupu WHERE id = ?", (fid,)
    ).fetchone()
    assert tuple(wiersz) == ("4,31", "431.00", "4,30", "173/B/NBP/2026", "2026-09-07")

    conn.row_factory = sqlite3.Row
    zapisana = conn.execute("SELECT * FROM faktura_zakupu WHERE id = ?", (fid,)).fetchone()
    assert rv_model.kurs_vat_brakuje(conn, zapisana) is False


def test_reczny_kurs_vat_bez_kursu_pit_w_fakturze_dopisuje_tylko_vat(conn):
    """PIT zapisany wcześniej (4,31), brakuje tylko kursu VAT: ręczny wpis VAT nie rusza kursu PIT ani netto."""
    fid = _faktura_zakupu(
        conn, nr="EUR-VAT-C", waluta="EUR", netto="100.00", kurs_nbp="4,31", tabela_nbp="173/A/NBP/2026",
        netto_pln="431.00", data_wystawienia="2026-09-08", data_wykonania="2026-09-07",
    )

    wynik = uslugi_kursy.uzupelnij_kurs_zakupu(
        None, conn, fid, kontekst=_kontekst(), kurs_vat_reczny=Decimal("4.30"), tabela_vat_reczna="173/B/NBP/2026"
    )

    assert wynik.zrodlo == "zapisany"
    assert wynik.kurs_vat == Decimal("4.30")
    wiersz = conn.execute("SELECT kurs_nbp, netto_pln, kurs_vat FROM faktura_zakupu WHERE id = ?", (fid,)).fetchone()
    assert tuple(wiersz) == ("4,31", "431.00", "4,30")



def test_karta_zostaje_gdy_brakuje_tylko_kursu_vat(conn, cfg):
    """Czynny podatnik, wykonanie 7.09.2026 i wystawienie 8.09.2026, kurs PIT 4,31 zapisany, kursu VAT brak. Dzień tabeli
    VAT (obowiązek 7.09, tabela z 4.09) różni się od dnia tabeli PIT, więc kurs VAT jest potrzebny: 100,00 EUR z VAT
    to osobny kurs. Przed poprawką zapytanie patrzyło tylko na kurs PIT, więc karta znikała. Oczekiwane: karta
    `kurs:zakup-bez-kursu:{id}` z wzmianką o kursie VAT."""
    oznacz_profil_vat(conn)
    fid = _faktura_zakupu(
        conn, nr="EUR-KARTA-VAT", waluta="EUR", netto="100.00", kurs_nbp="4,31", tabela_nbp="173/A/NBP/2026",
        netto_pln="431.00", data_wystawienia="2026-09-08", data_wykonania="2026-09-07",
    )

    pozycje = skrzynka._pozycje_kursow_zakupu(cfg, conn)

    assert [p.identyfikator for p in pozycje] == [f"kurs:zakup-bez-kursu:{fid}"]
    assert "kursu VAT" in pozycje[0].zdanie


def test_zwolniony_z_vat_nie_dostaje_karty_kursu_vat(conn, cfg):
    """Ta sama faktura u podatnika zwolnionego z VAT (art. 113): nie ma podatku naliczonego, więc kurs VAT nie jest
    potrzebny i karta nie powstaje. Przed poprawką też jej nie było (kurs PIT zapisany), i ma tak zostać."""
    oznacz_profil_vat(conn, status_vat="zwolniony")
    _faktura_zakupu(
        conn, nr="EUR-KARTA-ZW", waluta="EUR", netto="100.00", kurs_nbp="4,31", tabela_nbp="173/A/NBP/2026",
        netto_pln="431.00", data_wystawienia="2026-09-08", data_wykonania="2026-09-07",
    )

    assert skrzynka._pozycje_kursow_zakupu(cfg, conn) == ()


def test_reczny_kurs_vat_bez_potrzeby_jest_odmowa_bez_zapisu(conn):
    """Wykonanie i wystawienie tego samego dnia: dzień tabeli VAT to dzień tabeli PIT, więc kurs VAT nie jest
    potrzebny i ręczny wpis go nie dopisuje. Nie zmienia to ręcznego kursu PIT, bo tu go nie podano."""
    fid = _faktura_zakupu(
        conn, nr="EUR-VAT-ZBEDNY", waluta="EUR", netto="100.00", data_wystawienia="2026-09-08", data_wykonania="2026-09-08"
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kursy.uzupelnij_kurs_zakupu(
            None,
            conn,
            fid,
            kontekst=_kontekst(),
            kurs=Decimal("4.31"),
            tabela="173/A/NBP/2026",
            kurs_vat_reczny=Decimal("4.30"),
            tabela_vat_reczna="173/B/NBP/2026",
        )

    assert blad.value.kod == "kurs.vat_niepotrzebny"
    wiersz = conn.execute("SELECT kurs_nbp, kurs_vat FROM faktura_zakupu WHERE id = ?", (fid,)).fetchone()
    assert tuple(wiersz) == (None, None)


def test_reczny_wpis_poprawia_zapisany_kurs_niezaksiegowanej_faktury(conn):
    """Faktura 1000,00 EUR netto, niezaksięgowana. Pierwszy wpis kursu 43,1 daje 1000,00 × 43,1 = 43100,00 zł.
    Poprawka kursem 4,31 daje 1000,00 × 4,31 = 4310,00 zł i zastępuje poprzednią kwotę. Dziennik niesie poprzedni
    kurs i netto w `dane_przed`, żeby poprawka była śladem, a nie cichą zmianą."""
    fid = _faktura_zakupu(conn, nr="EUR-P1", waluta="EUR", netto="1000.00", data_wystawienia="2026-09-08")
    uslugi_kursy.uzupelnij_kurs_zakupu(
        None, conn, fid, kontekst=_kontekst(), kurs=Decimal("43.1"), tabela="173/A/NBP/2026"
    )

    wynik = uslugi_kursy.uzupelnij_kurs_zakupu(
        None, conn, fid, kontekst=_kontekst(), kurs=Decimal("4.31"), tabela="174/A/NBP/2026"
    )

    assert wynik.zrodlo == "reczny"
    assert wynik.netto_pln == Decimal("4310.00")
    wiersz = conn.execute("SELECT kurs_nbp, tabela_nbp, netto_pln FROM faktura_zakupu WHERE id = ?", (fid,)).fetchone()
    assert tuple(wiersz) == ("4,31", "174/A/NBP/2026", "4310.00")
    wpis = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'faktura_zakupu_kurs_uzupelniony' "
        "AND encja_id = ? ORDER BY id DESC LIMIT 1",
        (fid,),
    ).fetchone()
    assert json.loads(wpis[0])["kurs_nbp"] == "43,1"
    assert json.loads(wpis[0])["netto_pln"] == "43100.00"


def test_poprawka_kursu_odmawia_po_zaksiegowaniu_i_nic_nie_zmienia(conn):
    """Po zaksięgowaniu faktury kurs nie wraca do poprawki: 1000,00 × 4,31 = 4310,00 zł zostaje w bazie."""
    fid = _faktura_zakupu(conn, nr="EUR-P2", waluta="EUR", netto="1000.00", data_wystawienia="2026-09-08")
    uslugi_kursy.uzupelnij_kurs_zakupu(
        None, conn, fid, kontekst=_kontekst(), kurs=Decimal("4.31"), tabela="173/A/NBP/2026"
    )
    conn.execute("UPDATE faktura_zakupu SET status_ksiegowania = 'zaksiegowana' WHERE id = ?", (fid,))
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kursy.uzupelnij_kurs_zakupu(
            None, conn, fid, kontekst=_kontekst(), kurs=Decimal("4.5"), tabela="174/A/NBP/2026"
        )

    assert blad.value.kod == "kurs.juz_jest"
    wiersz = conn.execute("SELECT kurs_nbp, netto_pln FROM faktura_zakupu WHERE id = ?", (fid,)).fetchone()
    assert tuple(wiersz) == ("4,31", "4310.00")


def test_poprawka_kursu_odmawia_po_wierszu_rejestru_vat(conn):
    """Zakup ma już wiersz rejestru VAT, więc zmiana kursu zmieniłaby rozliczony VAT. Kurs PIT 4,31 × 1000,00 = 4310,00 zł zostaje."""
    fid = _faktura_zakupu(
        conn, nr="EUR-P3", waluta="EUR", netto="1000.00", data_wystawienia="2026-09-08",
        kurs_nbp="4,31", tabela_nbp="173/A/NBP/2026", netto_pln="4310.00",
    )
    rv_model.zasilanie_zakup(conn, fid)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kursy.uzupelnij_kurs_zakupu(
            None, conn, fid, kontekst=_kontekst(), kurs=Decimal("4.5"), tabela="174/A/NBP/2026"
        )

    assert blad.value.kod == "kurs.juz_jest"
    wiersz = conn.execute("SELECT kurs_nbp, netto_pln FROM faktura_zakupu WHERE id = ?", (fid,)).fetchone()
    assert tuple(wiersz) == ("4,31", "4310.00")


def test_reczny_kurs_vat_poprawia_zapisany_kurs_vat(conn):
    """Wykonanie 7.09.2026 i wystawienie 8.09.2026: dzień tabeli VAT to 4.09, dzień tabeli PIT to 7.09. Wpis VAT 4,30
    i poprawka 4,25 zastępują kurs VAT; kurs PIT 4,31 i netto 100,00 × 4,31 = 431,00 zł zostają."""
    fid = _faktura_zakupu(
        conn, nr="EUR-VAT-P", waluta="EUR", netto="100.00", data_wystawienia="2026-09-08", data_wykonania="2026-09-07"
    )
    uslugi_kursy.uzupelnij_kurs_zakupu(
        None, conn, fid, kontekst=_kontekst(), kurs=Decimal("4.31"), tabela="173/A/NBP/2026",
        kurs_vat_reczny=Decimal("4.30"), tabela_vat_reczna="173/B/NBP/2026",
    )

    wynik = uslugi_kursy.uzupelnij_kurs_zakupu(
        None, conn, fid, kontekst=_kontekst(), kurs_vat_reczny=Decimal("4.25"), tabela_vat_reczna="172/B/NBP/2026"
    )

    assert wynik.kurs_vat == Decimal("4.25")
    assert wynik.tabela_vat == "172/B/NBP/2026"
    wiersz = conn.execute(
        "SELECT kurs_nbp, netto_pln, kurs_vat, tabela_vat FROM faktura_zakupu WHERE id = ?", (fid,)
    ).fetchone()
    assert tuple(wiersz) == ("4,31", "431.00", "4,25", "172/B/NBP/2026")


def test_poprawka_kursu_vat_odmawia_po_zaksiegowaniu(conn):
    """Ten sam zakup co wyżej po zaksięgowaniu: kurs VAT 4,30 zostaje, poprawka 4,25 jest odmową."""
    fid = _faktura_zakupu(
        conn, nr="EUR-VAT-Z", waluta="EUR", netto="100.00", data_wystawienia="2026-09-08", data_wykonania="2026-09-07"
    )
    uslugi_kursy.uzupelnij_kurs_zakupu(
        None, conn, fid, kontekst=_kontekst(), kurs=Decimal("4.31"), tabela="173/A/NBP/2026",
        kurs_vat_reczny=Decimal("4.30"), tabela_vat_reczna="173/B/NBP/2026",
    )
    conn.execute("UPDATE faktura_zakupu SET status_ksiegowania = 'zaksiegowana' WHERE id = ?", (fid,))
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kursy.uzupelnij_kurs_zakupu(
            None, conn, fid, kontekst=_kontekst(), kurs_vat_reczny=Decimal("4.25"), tabela_vat_reczna="172/B/NBP/2026"
        )

    assert blad.value.kod == "kurs.juz_jest"
    wiersz = conn.execute("SELECT kurs_vat FROM faktura_zakupu WHERE id = ?", (fid,)).fetchone()
    assert tuple(wiersz) == ("4,30",)


def test_poprawka_zglasza_poprawiono_a_pierwszy_wpis_nie(conn):
    """Pierwszy wpis kursu 43,1 nie jest poprawką. Drugi wpis 4,31 zastępuje zapisany kurs, więc wynik to `poprawiono`.
    100,00 EUR nie jest tu potrzebne: 1000,00 × 4,31 = 4310,00 zł."""
    fid = _faktura_zakupu(conn, nr="EUR-P4", waluta="EUR", netto="1000.00", data_wystawienia="2026-09-08")

    pierwszy = uslugi_kursy.uzupelnij_kurs_zakupu(
        None, conn, fid, kontekst=_kontekst(), kurs=Decimal("43.1"), tabela="173/A/NBP/2026"
    )
    poprawka = uslugi_kursy.uzupelnij_kurs_zakupu(
        None, conn, fid, kontekst=_kontekst(), kurs=Decimal("4.31"), tabela="174/A/NBP/2026"
    )

    assert pierwszy.poprawiono is False
    assert poprawka.poprawiono is True


def test_blokada_poprawki_sprawdzana_ponownie_w_transakcji(conn, monkeypatch):
    """Między sprawdzeniem przed transakcją a zapisem drugi proces mógł zaksięgować fakturę. Pierwsze sprawdzenie
    przepuszcza poprawkę, drugie, już w transakcji, odmawia. Kurs 4,31 i netto 4310,00 zł zostają, dziennik bez wpisu.
    Stary kod sprawdza raz, przed transakcją, i przepuszcza zapis kursu 4,5. Test padnie wtedy, bo nie będzie wyjątku."""
    fid = _faktura_zakupu(
        conn, nr="EUR-P5", waluta="EUR", netto="1000.00", data_wystawienia="2026-09-08",
        kurs_nbp="4,31", tabela_nbp="173/A/NBP/2026", netto_pln="4310.00",
    )
    odpowiedzi = iter([True, False])
    monkeypatch.setattr(rv_model, "zakup_kurs_mozna_poprawic", lambda conn_, id_: next(odpowiedzi))

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kursy.uzupelnij_kurs_zakupu(
            None, conn, fid, kontekst=_kontekst(), kurs=Decimal("4.5"), tabela="174/A/NBP/2026"
        )

    assert blad.value.kod == "kurs.juz_jest"
    wiersz = conn.execute("SELECT kurs_nbp, netto_pln FROM faktura_zakupu WHERE id = ?", (fid,)).fetchone()
    assert tuple(wiersz) == ("4,31", "4310.00")
    zdarzenia = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_zakupu_kurs_uzupelniony' AND encja_id = ?",
        (fid,),
    ).fetchone()[0]
    assert zdarzenia == 0


def test_nadpisany_kurs_vat_zapisuje_poprzedni_w_dzienniku(conn):
    """Kurs VAT 4,30 z dnia obowiązku 4.09 jest nieaktualny (obowiązek to 7.09), więc wpis ręczny 4,25 go zastępuje.
    `dane_przed` musi nieść 4,30, żeby zmiana była śladem. Przed poprawką tego wpisu nie było: `dane_przed` puste.
    Kurs PIT 4,31 (netto 431,00 zł) nie zmienia się."""
    fid = _faktura_zakupu(
        conn, nr="EUR-VAT-S", waluta="EUR", netto="100.00", data_wystawienia="2026-09-08",
        data_wykonania="2026-09-07", kurs_nbp="4,31", tabela_nbp="173/A/NBP/2026", netto_pln="431.00",
    )
    conn.execute(
        "UPDATE faktura_zakupu SET kurs_vat = '4,30', tabela_vat = '173/B/NBP/2026', data_obowiazku = '2026-09-04' "
        "WHERE id = ?",
        (fid,),
    )
    conn.commit()

    uslugi_kursy.uzupelnij_kurs_zakupu(
        None, conn, fid, kontekst=_kontekst(), kurs_vat_reczny=Decimal("4.25"), tabela_vat_reczna="172/B/NBP/2026"
    )

    wpis = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'faktura_zakupu_kurs_vat_uzupelniony' "
        "AND encja_id = ? ORDER BY id DESC LIMIT 1",
        (fid,),
    ).fetchone()
    assert json.loads(wpis[0])["kurs_vat"] == "4,30"
    wiersz = conn.execute("SELECT kurs_nbp, kurs_vat, tabela_vat FROM faktura_zakupu WHERE id = ?", (fid,)).fetchone()
    assert tuple(wiersz) == ("4,31", "4,25", "172/B/NBP/2026")


def test_nbp_nie_nadpisuje_zapisanego_kursu_gdy_nic_nie_brakuje(conn):
    """Kurs PIT i VAT zapisane, dzień wykonania równy wystawieniu. Tryb z NBP nie pobiera nic i odmawia bez zapytania
    do NBP, a kurs 4,31 i netto 431,00 zł zostają. Test strażnika: stary kod też tak odmawiał."""
    fid = _faktura_zakupu(
        conn, nr="EUR-Z1", waluta="EUR", netto="100.00", data_wystawienia="2026-09-08", data_wykonania="2026-09-08",
        kurs_nbp="4,31", tabela_nbp="173/A/NBP/2026", netto_pln="431.00",
    )
    zapytania: list[str] = []

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kursy.uzupelnij_kurs_zakupu(
            None, conn, fid, kontekst=_kontekst(), z_nbp=True, client=_nbp(zapytania=zapytania)
        )

    assert blad.value.kod == "kurs.juz_jest"
    assert zapytania == []
    assert tuple(conn.execute("SELECT kurs_nbp, netto_pln FROM faktura_zakupu WHERE id = ?", (fid,)).fetchone()) == (
        "4,31",
        "431.00",
    )
