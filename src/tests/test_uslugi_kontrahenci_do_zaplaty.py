"""Lista „Do zapłaty” (`uslugi.kontrahenci.do_zaplaty`): ta sama pozycja z tytułem przelewu i
komunikatem MPP w CLI, oknie i na stronie. Próg 15 000 zł i odmowa MPP bez pliku faktury."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import oznacz_podmiot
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


def test_pozycja_powyzej_progu_niesie_tytul_z_numerem_ksef(conn):
    # Brutto 20 000,00 zł: powyżej 15 000 zł, więc na liście i z tytułem przelewu z numerem KSeF
    # (art. 108g ustawy o VAT). Plik XML nie istnieje w tym teście, więc komunikat MPP mówi, dlaczego go nie ma.
    _faktura_zakupu(conn, nr="KSEF-DUZA", netto="20000.00", data_wystawienia="2026-12-01")
    _faktura_zakupu(conn, nr="KSEF-MALA", netto="100.00", data_wystawienia="2026-12-01")

    pozycje = uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))

    assert [p.faktura.nr_ksef for p in pozycje] == ["KSEF-DUZA"]
    assert "KSEF-DUZA" in pozycje[0].tytul_przelewu
    assert pozycje[0].komunikat_mpp is not None
    assert pozycje[0].komunikat_mpp.startswith("komunikat MPP nie powstaje:")
