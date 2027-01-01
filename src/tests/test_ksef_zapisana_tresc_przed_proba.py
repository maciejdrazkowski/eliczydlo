"""Za wysłaną treść bierze się wpis zbudowania sprzed ostatniej próby, a komunikat zajętego szkicu nie zachęca do nowego numeru.

Próba zamknięta jako „nie doszła” zostawia szkic. Gdyby po niej zapisał się wpis `faktura_zbudowana` z nieudanego
wznowienia, ponowienie nie może na jego podstawie uznać tej treści za wysłaną. KSeF jest atrapą, liczy się liczba
żądań wysyłki i bajty.
"""

from __future__ import annotations

import pytest

from eliczydlo.core import dziennik
from eliczydlo.bledy import FakturyError
from eliczydlo.faktury import numeracja
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.uslugi import faktury as uslugi_faktury
from tests.stare_fikstury import kontekst_testowy
from tests.test_ksef_tresc_po_probie import (  # noqa: F401  (fixtury pytest)
    _biala_lista_bez_sieci,
    _proba_niedoszla,
    cfg,
    conn,
    wysylki,
)


def test_wpis_zbudowania_po_probie_nie_zmienia_wyslanej_tresci(cfg, conn, wysylki):
    faktura_id = _proba_niedoszla(cfg, conn)
    wyslana = wysylki[0]

    # Wpis z późniejszego, nieudanego wznowienia: inny skrót, zapisany już po rozpoczęciu próby.
    wpis = dziennik.zapisz(
        conn,
        operacja="faktura_zbudowana",
        encja="faktura_sprzedazy",
        dane_po={
            "faktura_id": faktura_id,
            "plik_wynikowy": {"sha256": "0" * 64, "sciezka": "/nieistniejacy/plik.xml"},
        },
        encja_id=faktura_id,
    )
    # Czas z przyszłości, żeby wpis na pewno leżał po rozpoczęciu próby (zapis trafia w tę samą milisekundę).
    conn.execute("UPDATE dziennik_zdarzen SET ts = '2999-01-01T00:00:00.000Z' WHERE id = ?", (wpis,))
    conn.commit()

    wynik = uslugi_faktury.ponow_wysylke_zapisanej(cfg, conn, faktura_id, kontekst=kontekst_testowy())

    assert wynik.faktura_id == faktura_id
    assert len(wysylki) == 2
    assert wysylki[1] == wyslana, "ponowienie wysyła bajty z pliku, którego skrót zgadza się z wpisem sprzed próby"


def test_zajety_szkic_przy_ponowieniu_mowi_o_innym_procesie_bez_zachety_do_nowego_numeru(cfg, conn, wysylki):
    faktura_id = _proba_niedoszla(cfg, conn)
    numer, = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    # Drugi proces już wysłał tę fakturę: w chwili transakcji szkic nie jest `robocza`.
    conn.execute("UPDATE faktura_sprzedazy SET status = 'wyslana' WHERE id = ?", (faktura_id,))
    conn.commit()
    szkic = numeracja.SzkicFaktury(id=faktura_id, numer=numer, rok=2026, nr_w_roku=1)

    with pytest.raises(FakturyError) as odmowa:
        faktury_wystaw._wymagaj_szkicu(conn, szkic, wysylki[0], ponowienie=True)

    assert odmowa.value.kod == "faktury.ponowienie_zajete"
    assert "NIE wystawiaj nowej faktury" in str(odmowa.value)
    assert "Sprawdź listę faktur i powtórz polecenie" not in str(odmowa.value)
    assert len(wysylki) == 1


def test_komunikat_innej_tresci_podaje_polecenie_wlasciwe_dla_serii():
    """Korekta nie wystawia się `faktury wystaw --zastepuje`: komunikat niesie polecenie przekazane dla jej serii."""
    from eliczydlo.ksef import proba as ksef_proba

    tekst = ksef_proba.komunikat_innej_tresci(
        "FK/2026/1", 7, "faktury koryguj --faktura FV/2026/1 ... (ponowna korekta tej samej faktury)"
    )

    assert "faktury koryguj --faktura FV/2026/1" in tekst
    assert "faktury wystaw ... --zastepuje FK/2026/1" not in tekst
