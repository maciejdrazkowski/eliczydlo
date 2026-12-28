"""Migracja 0358 wiąże wystawienie faktury VAT RR sprzed 0244 z jej wierszem zakupu (`faktura_zakupu_wystawienia_id`).

Test odtwarza stan sprzed 0244: faktura zapłacona z odliczeniem, bez wiązania wystawienia. Potem wykonuje tę samą
instrukcję UPDATE, którą niesie plik migracji, i sprawdza, że cofnięcie zapłaty oraz ponowna zapłata wracają do tego
samego wiersza zakupu. Bez wiązania ponowna zapłata zakładałaby drugi wiersz kosztu o tym samym numerze.

Liczby ręcznie: faktura RR 10 t po 1000 zł, zwrot 700 zł, brutto 10 700 zł, zapłata przelewem z odliczeniem."""

from __future__ import annotations

import pytest
from datetime import UTC, datetime
from eliczydlo.core import db
from eliczydlo.uslugi import vat_rr
from tests.test_vat_rr_uslugi import _kontekst, _rolnik, _wystaw, _zaplac, cfg, conn  # noqa: F401 (fixtury RR)

NUMER = "RR/2027/0001"


@pytest.fixture(autouse=True)
def _zegar_po_zaplatach_2027(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zapłaty RR z 2027 r. są z przyszłości dla zegara CI (2026 r.), więc zegar programu stoi po nich."""
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 12, 31, 10, 0, tzinfo=UTC))


def _wiazanie_wystawienia_z_migracji_0358() -> str:
    """Instrukcja UPDATE z pliku migracji 0358, która wiąże wystawienie z wierszem zakupu (ostatnia w pliku)."""
    tekst = (db.MIGRACJE_DIR / "0358_dokument_zaplaty_rr.sql").read_text(encoding="utf-8")
    poczatek = tekst.index("UPDATE faktura_rr\n   SET faktura_zakupu_wystawienia_id")
    return tekst[poczatek : tekst.index(";", poczatek) + 1]


def _liczba_wierszy_zakupu(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM faktura_zakupu WHERE numer_faktury = ?", (NUMER,)).fetchone()[0]


def test_migracja_0358_wiazanie_pozwala_cofnac_i_ponownie_zaplacic_bez_drugiego_wiersza(cfg, conn):
    rr = _wystaw(cfg, conn, _rolnik(conn))
    _zaplac(cfg, conn, rr.id)
    fz = conn.execute("SELECT faktura_zakupu_wystawienia_id FROM faktura_rr WHERE id = ?", (rr.id,)).fetchone()[0]
    assert _liczba_wierszy_zakupu(conn) == 1

    # Stan sprzed 0244: zapłata wpisała wiersz kosztu, a wystawienie nie jest związane.
    conn.execute("UPDATE faktura_rr SET faktura_zakupu_wystawienia_id = NULL WHERE id = ?", (rr.id,))
    conn.commit()
    conn.execute(_wiazanie_wystawienia_z_migracji_0358())
    conn.commit()
    assert conn.execute("SELECT faktura_zakupu_wystawienia_id FROM faktura_rr WHERE id = ?", (rr.id,)).fetchone()[0] == fz

    vat_rr.cofnij_zaplate(cfg, conn, kontekst=_kontekst(), faktura_rr_id=rr.id)
    assert conn.execute("SELECT faktura_zakupu_id FROM faktura_rr WHERE id = ?", (rr.id,)).fetchone()[0] is None

    _zaplac(cfg, conn, rr.id)

    assert _liczba_wierszy_zakupu(conn) == 1
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup WHERE dowod_zakupu = ?", (NUMER,)).fetchone()[0] == 1
    assert conn.execute("SELECT faktura_zakupu_id FROM faktura_rr WHERE id = ?", (rr.id,)).fetchone()[0] == fz
