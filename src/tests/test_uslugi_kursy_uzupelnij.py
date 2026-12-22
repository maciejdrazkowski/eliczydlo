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
from eliczydlo.uslugi import kursy as uslugi_kursy
from eliczydlo.uslugi import skrzynka
from tests.conftest import kontekst_testowy, oznacz_podmiot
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


def test_faktura_w_zlotych_i_z_kursem_nie_przyjmuje_uzupelnienia(conn):
    pln = _faktura_zakupu(conn, nr="PLN-1", waluta="PLN", netto="100.00")
    z_kursem = _faktura_zakupu(conn, nr="EUR-5", waluta="EUR", netto="100.00", kurs_nbp="4,31", tabela_nbp="T")

    with pytest.raises(NieprawidloweDaneError) as blad_pln:
        uslugi_kursy.uzupelnij_kurs_zakupu(None, conn, pln, kontekst=_kontekst(), kurs=Decimal("1"), tabela="T")
    with pytest.raises(NieprawidloweDaneError) as blad_kurs:
        uslugi_kursy.uzupelnij_kurs_zakupu(None, conn, z_kursem, kontekst=_kontekst(), kurs=Decimal("4.5"), tabela="T")

    assert blad_pln.value.kod == "kurs.faktura_pln"
    assert blad_kurs.value.kod == "kurs.juz_jest"


def test_skrzynka_pokazuje_fakture_bez_kursu_do_chwili_uzupelnienia(conn):
    fid = _faktura_zakupu(conn, nr="EUR-6", waluta="EUR", netto="100.00")
    assert [p.identyfikator for p in skrzynka._pozycje_kursow_zakupu(conn)] == [f"kurs:zakup-bez-kursu:{fid}"]

    uslugi_kursy.uzupelnij_kurs_zakupu(None, conn, fid, kontekst=_kontekst(), kurs=Decimal("4.31"), tabela="T")

    assert skrzynka._pozycje_kursow_zakupu(conn) == ()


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
