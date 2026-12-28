"""Kwoty zakupu w JPK, w liście zakupów, w CSV i w „brutto należne” przy fakturach VAT RR po korektach.

Liczby policzone ręcznie. Faktura VAT RR 10 t po 1000 zł netto: netto 10 000,00 zł, zwrot 7 % = 700,00 zł. Korekta
po zapłacie z odliczeniem zmienia ilość na 1 t po 1000 zł: netto 1 000,00 zł, zwrot 70,00 zł. Różnica to netto
−9 000,00 zł i zwrot −630,00 zł.

Trzy stany:
- korekta przed zapłatą: nie ma osobnej różnicy, zapłata bierze stan po korekcie (1 000 zł i 70 zł);
- korekta po zapłacie, nierozliczona: wiersz wystawienia zostaje 10 000 zł i 700 zł, bo zwrot jeszcze nie zmniejszył
  odliczenia; różnicy nie ma w rejestrze ani w sumie;
- korekta rozliczona zwrotem 10.05.2027: wiersz wystawienia zostaje 10 000 zł i 700 zł, a wiersz VATRRK w maju niesie
  −9 000 zł i −630 zł. Suma daje 1 000 zł i 70 zł, czyli stan bieżący, bez podwójnego liczenia i bez pominięcia.

Brutto należne (`brutto_nalezne_zakupu`, próg) to zawsze stan bieżący po korektach, niezależnie od tego, czy zwrot rozliczono. Bank i prognoza czytają kwotę wiersza (`kwota_wiersza_zakupu`): wiersz wystawienia z kwotą z chwili zapłaty, a rozliczona różnica osobno w VATRRK.

Zakup 500,00 zł netto, VAT 115,00 zł z marca 2026, dopisany do P_48 sierpnia 2026 po decyzji z art. 91 ust. 7d
ustawy o VAT. Korekta zbiorcza K_45 idzie w okresie dopisania.
"""

from __future__ import annotations

import csv
import io
import sqlite3
from datetime import UTC, datetime, date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.ksef import pull as ksef_pull
from eliczydlo.ksef import widok as ksef_widok
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import vat_rr
from tests.test_rejestr_vat_model import plik_xml_zakupu
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, zasiej_zbieg_tytulow
from tests.test_vat_rr_uslugi import _kontekst, _rolnik, _wystaw, _zaplac, cfg, conn  # noqa: F401 (fixtury RR)

OKRES_DOPISANIA = "2026-08"


@pytest.fixture(autouse=True)
def _zegar_po_zaplatach_2027(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zapłaty RR z 2027 r. są z przyszłości dla zegara CI (2026 r.), więc zegar programu stoi po nich."""
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 12, 31, 10, 0, tzinfo=UTC))


def _zakup(conn: sqlite3.Connection, *, numer: str, wplyw: str, netto: str, vat: str) -> int:
    """Faktura zakupu z prawem do odliczenia w pełni, zasilona do rejestru zakupu okresu `wplyw`."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, ?, '1112223344', 'Dostawca Sp. z o.o.', ?, ?, ?, ?, ?, ?, ?, ?, 'PLN', '', 'ok')
        """,
        (
            f"9999999999-{wplyw.replace('-', '')}-{numer.replace('/', '')}-K1",
            numer, NIP_TESTOWY, wplyw, wplyw, wplyw, wplyw, netto, vat,
            str(Decimal(netto) + Decimal(vat)),
        ),
    )
    faktura_id = int(cur.lastrowid or 0)
    # Zakup z KSeF ma plik XML: bez niego zasilanie odmawia odliczenia. P_16 = 2, więc zakup nie jest kasowy.
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"zakup-{numer.replace('/', '_')}"), faktura_id),
    )
    conn.commit()
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    return faktura_id


def test_zakup_dopisany_do_p48_wchodzi_zbiorczo_w_k45_bez_bledu(conn):
    """Przed poprawką `_vat_zakupu_ujety` wołało `_kwoty_zakupu` bez połączenia i JPK padał TypeError.
    Po poprawce VAT 115,00 zł z marca jest w podatku naliczonym okresu sierpnia i w K_45 jako dowód WEW. Wiersz niesie id zakupu z marca (`faktura_zakupu_id`), bo dowód WEW to tylko numer zbiorczy, a VAT pochodzi z tej faktury. P_48 tu nie służy do asercji: liczy się z P_39, a bez nadwyżki P_39 jest nieznane."""
    z0 = _zakup(conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")

    dane = jpk_dane.zbierz(
        conn, OKRES_DOPISANIA, korekty=jpk_dane.KorektyZakupu(dopisane=frozenset({z0})), z_nadwyzka=False
    )

    assert dane.podatek_naliczony_okresu == Decimal("115")
    assert dane.k_45 == Decimal("115")
    korekty = [w for w in dane.zakup if "k_45" in w.kwoty]
    assert len(korekty) == 1
    assert korekty[0].kwoty["k_45"] == Decimal("115")
    assert korekty[0].dokument_zakupu == "WEW"
    assert korekty[0].faktura_zakupu_id == z0


def _rr_zaplacona(cfg, conn) -> int:
    """Faktura VAT RR 2027 zapłacona przelewem z odliczeniem. Zwraca id faktury RR."""
    rr = _wystaw(cfg, conn, _rolnik(conn))
    _zaplac(cfg, conn, rr.id)
    return rr.id


def _fz_wystawienia(conn, faktura_rr_id: int) -> int:
    return int(conn.execute("SELECT faktura_zakupu_wystawienia_id FROM faktura_rr WHERE id = ?", (faktura_rr_id,)).fetchone()[0])


def _korekta_po_zaplacie(cfg, conn, faktura_rr_id: int):
    """Korekta 10 t → 1 t po zapłacie z odliczeniem, bez przepływu: wiersz VATRRK powstaje dopiero przy rozliczeniu."""
    return vat_rr.skoryguj_fakture(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_rr_id=faktura_rr_id,
        data_wystawienia_korekty=date(2027, 5, 5),
        ilosc="1",
        cena="1000",
        oczywista_omylka=False,
    )


def _rozlicz_zwrot(cfg, conn, korekta_id: int) -> None:
    """Rolnik zwraca różnicę zwrotu 10.05.2027: wiersz VATRRK w maju, odliczenie spada (art. 116 ust. 6a pkt 1)."""
    vat_rr.rozlicz_korekte(
        cfg,
        conn,
        kontekst=_kontekst(),
        korekta_id=korekta_id,
        data_przeplywu=date(2027, 5, 10),
        rachunek=None,
        tytul_przelewu=None,
        dokument_zaplaty=None,
        dzisiaj=date(2027, 6, 1),
        dokument_ma_numer_korekty=False,
    )


def _rr_w_jpk(conn, okres: str) -> list[tuple[Decimal, Decimal]]:
    """K_42 i K_43 wierszy VAT RR okresu tak, jak trafiają do JPK: wiersz wystawienia i ewentualny VATRRK."""
    dane = jpk_dane.zbierz(conn, okres, korekty=jpk_dane.KorektyZakupu(), z_nadwyzka=False)
    return [(w.kwoty["k_42"], w.kwoty["k_43"]) for w in dane.zakup if w.dokument_zakupu == "VAT_RR"]


def _csv_zakupow(cfg, conn) -> list[dict[str, str]]:
    bajty = ksef_pull.csv_faktur_zakupu(cfg, conn)
    return list(csv.DictReader(io.StringIO(bajty.decode("utf-8"))))


def test_korekta_po_zaplacie_nierozliczona_nie_zmienia_sumy_listy_csv_ani_jpk(cfg, conn):
    """Stan drugi: korekta po zapłacie z odliczeniem, bez rozliczenia. Zwrot 630 zł jeszcze nie zmniejszył odliczenia,
    więc wiersz wystawienia zostaje 10 000 zł i 700 zł w każdym źródle: lista, CSV i JPK kwietnia. Maj nie ma wiersza.
    Gdyby różnica weszła już teraz, suma wyniosłaby 1 000 zł i 70 zł, a JPK kwietnia byłby zaniżony o zwrot przed
    jego przepływem (art. 116 ust. 6a pkt 1 ustawy o VAT)."""
    rr = _rr_zaplacona(cfg, conn)
    _korekta_po_zaplacie(cfg, conn, rr)

    wiersze = ksef_widok.faktury_zakupu_roku(conn, 2027)
    assert [(w.netto, w.vat) for w in wiersze] == [(Decimal("10000"), Decimal("700"))]
    csv_wiersze = _csv_zakupow(cfg, conn)
    assert [(Decimal(w["netto"]), Decimal(w["vat"])) for w in csv_wiersze] == [(Decimal("10000"), Decimal("700"))]
    assert _rr_w_jpk(conn, "2027-04") == [(Decimal("10000"), Decimal("700"))]
    assert _rr_w_jpk(conn, "2027-05") == []


def test_lista_zakupow_po_rozliczeniu_liczy_korekte_raz(cfg, conn):
    """Stan trzeci: korekta rozliczona zwrotem. Przed poprawką wiersz wystawienia pokazywał stan bieżący (1 000 zł),
    a wiersz VATRRK różnicę (−9 000 zł), więc suma listy wynosiła −8 000 zł. Po poprawce wiersz wystawienia to
    10 000 zł, a suma to 1 000 zł."""
    rr = _rr_zaplacona(cfg, conn)
    korekta = _korekta_po_zaplacie(cfg, conn, rr)
    _rozlicz_zwrot(cfg, conn, korekta.id)

    wiersze = ksef_widok.faktury_zakupu_roku(conn, 2027)

    assert sorted(w.netto for w in wiersze) == [Decimal("-9000"), Decimal("10000")]
    assert sum((w.netto for w in wiersze), Decimal("0")) == Decimal("1000")
    assert sum((w.vat for w in wiersze), Decimal("0")) == Decimal("70")


def test_csv_zakupow_po_rozliczeniu_liczy_korekte_raz(cfg, conn):
    """Ta sama reguła w indeksie CSV faktur zakupu: suma netto i VAT wierszy to stan bieżący, bez podwójnego liczenia."""
    rr = _rr_zaplacona(cfg, conn)
    korekta = _korekta_po_zaplacie(cfg, conn, rr)
    _rozlicz_zwrot(cfg, conn, korekta.id)

    wiersze = _csv_zakupow(cfg, conn)

    assert sum((Decimal(w["netto"]) for w in wiersze), Decimal("0")) == Decimal("1000")
    assert sum((Decimal(w["vat"]) for w in wiersze), Decimal("0")) == Decimal("70")


def test_korekta_przed_zaplata_wchodzi_do_wiersza_wystawienia_raz(cfg, conn):
    """Korekta przed zapłatą nie ma przepływu ani własnego wiersza: zapłata bierze stan po niej (rejestr 1 000 zł
    i 70 zł), a wiersz wystawienia pokazuje ten sam stan. Lista sumuje ją raz."""
    rr = _wystaw(cfg, conn, _rolnik(conn)).id
    vat_rr.skoryguj_fakture(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_rr_id=rr,
        data_wystawienia_korekty=date(2027, 4, 20),
        ilosc="1",
        cena="1000",
        oczywista_omylka=False,
    )
    _zaplac(cfg, conn, rr)

    wiersze = ksef_widok.faktury_zakupu_roku(conn, 2027)
    rejestr = conn.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (_fz_wystawienia(conn, rr),)
    ).fetchone()

    assert (Decimal(rejestr[0]), Decimal(rejestr[1])) == (Decimal("1000"), Decimal("70"))
    assert [w.netto for w in wiersze] == [Decimal("1000")]
    assert [w.vat for w in wiersze] == [Decimal("70")]


def test_brutto_nalezne_po_korekcie_po_zaplacie_to_stan_biezacy_i_nie_zmienia_sie_po_rozliczeniu(cfg, conn):
    """Próg czyta brutto należne (`brutto_nalezne_zakupu`): po korekcie po zapłacie to stan bieżący 1 070 zł, także
    przed rozliczeniem zwrotu. Rozliczenie przenosi różnicę VAT do VATRRK, ale brutto należne się nie zmienia. Bank i
    prognoza nie czytają tej funkcji, tylko `kwota_wiersza_zakupu`, więc różnica nie wchodzi w nie drugi raz. Wiersz `faktura_zakupu.brutto` zostaje z
    wystawienia (10 700 zł), ale nikt go nie czyta."""
    rr = _rr_zaplacona(cfg, conn)
    korekta = _korekta_po_zaplacie(cfg, conn, rr)
    fz = _fz_wystawienia(conn, rr)

    assert rv.kwoty_nalezne_zakupu(conn, fz) == (Decimal("1000"), Decimal("70"), Decimal("1070"))
    assert rv.brutto_nalezne_zakupu(conn, fz) == Decimal("1070")

    _rozlicz_zwrot(cfg, conn, korekta.id)

    assert rv.kwoty_nalezne_zakupu(conn, fz) == (Decimal("1000"), Decimal("70"), Decimal("1070"))
    assert rv.brutto_nalezne_zakupu(conn, fz) == Decimal("1070")
    assert Decimal(str(conn.execute("SELECT brutto FROM faktura_zakupu WHERE id = ?", (fz,)).fetchone()[0])) == Decimal("10700")
