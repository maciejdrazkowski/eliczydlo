"""Korekta FK w spółce po nieudanej próbie nie ma ponowienia.

Dekretacja spółki nie księguje FK, więc ponowienie wysłałoby korektę do KSeF bez storna. Przycisk znika z listy
(`ponowienie_mozliwe = False`), a usługa odmawia PRZED wysyłką: atrapa KSeF przyjmuje korygowaną i zrywa drugie żądanie, z którego powstaje szkic FK.

Stan korekty tworzy się przez przepisanie serii szkicu po próbie na FK, który wskazuje fakturę przyjętą w księgach
spółki. Ta faktura ma wiersz rejestru VAT zapisany dokończeniem dekretacji, tak jak robi to program, bo jej okres czyta
każda ścieżka korekty. Szkic po zerwanej próbie nie dostaje żadnego nowego żądania do atrapy.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from eliczydlo.bledy import FakturyError
from eliczydlo.faktury import fa3 as faktury_fa3
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.ksef import wyslij as ksef_wyslij
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import kontekst_testowy, wstaw_rachunek_wlasny_domyslny, zegar_fa3
from tests.test_ksef_ponowienie_ksiegowanie import (  # noqa: F401  (fixtury pytest)
    _NR_KSEF,
    _ProcesZabityWTrakcieZadania,
    wysylki,
)
from tests.test_uslugi_ksiegi_dokumenty import _TERMIN, spolka  # noqa: F401  (fixtura pytest)
from tests.test_ksef_tresc_po_probie import _biala_lista_bez_sieci  # noqa: F401  (fixtura autouse)


def _dane_spolka(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False,
        gv=False,
        numer=numer,
        data_wystawienia=date(2027, 3, 1),
        data_sprzedazy=date(2027, 3, 1),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip="1122003017", nazwa="Testowa sp. z o.o.", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        nabywca=Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
        tryb_vat="zwolniony_113",
        pozycje=(PozycjaFaktury(nazwa="Usługa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("500.00"), stawka_vat="zw"),),
    )


@pytest.fixture
def szkic_fk(spolka, monkeypatch, wysylki) -> tuple:
    """Szkic po próbie bez wyniku (zamkniętej jako „nie doszła”), przepisany na serię FK w spółce."""
    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(conn)
    monkeypatch.setattr(faktury_fa3, "datetime", zegar_fa3(datetime(2027, 3, 1, 10, 0, 0, tzinfo=timezone.utc)))

    # Atrapa z `wysylki` zrywa pierwsze żądanie, więc tu pierwsze przyjmuje KSeF (korygowana), a zrywa się drugie,
    # z którego powstaje szkic FK. Odwrotna kolejność oddałaby korygowaną zerwanemu szkicowi: wystawienie wznawia
    # jedyny niedokończony szkic roku i serii, więc korygowana byłaby tym samym szkicem.
    def _wyslij(_base_url, _sesja, xml_bytes, client=None, conn=None):
        wysylki.append(xml_bytes)
        if len(wysylki) == 2:
            raise _ProcesZabityWTrakcieZadania("połączenie z KSeF zerwane")
        return ksef_wyslij.WynikWysylki(
            session_ref="SESJA-1", nr_ksef=_NR_KSEF, upo_ref=None, upo_xml=None, status_kod=200, status_opis="OK"
        )

    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_wyslij))
    korygowana_id = faktury_wystaw.wystaw(
        cfg, conn, _dane_spolka, rok=2027, nabywca_nip="1111111111", tryb="online", srodowisko="test"
    ).faktura_id
    # Dokończenie dekretacji zapisuje wiersz rejestru VAT korygowanej, czyli to samo, co zrobiłby program po wysyłce.
    ksiegi_dokumenty.dokoncz_dekretacje(
        cfg, conn, korygowana_id, kontekst=kontekst_testowy("księgowanie korygowanej"), termin=_TERMIN
    )
    with pytest.raises(_ProcesZabityWTrakcieZadania):
        faktury_wystaw.wystaw(cfg, conn, _dane_spolka, rok=2027, nabywca_nip="1111111111", tryb="online", srodowisko="test")
    proba_id = conn.execute("SELECT id FROM proba_wysylki_ksef ORDER BY id DESC LIMIT 1").fetchone()[0]
    ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn, proba_id, doszla=False, uzasadnienie="sprawdzono w aplikacji KSeF", potwierdzono=True
    )
    faktura_id = int(conn.execute("SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()[0])
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = 'FK', koryguje_fakture_id = ?, typ_korekty = 1 WHERE id = ?",
        (korygowana_id, faktura_id),
    )
    conn.commit()
    return cfg, conn, faktura_id


def test_lista_spolki_nie_pokazuje_ponowienia_dla_fk(szkic_fk):
    cfg, conn, faktura_id = szkic_fk

    wiersze = ksiegi_dokumenty.wiersze_roku_z_brakami_w_ksiegach(cfg, conn, 2027)

    wiersz = next(w for w in wiersze if w.id == faktura_id)
    assert wiersz.seria == "FK"
    assert wiersz.ponowienie_mozliwe is False


def test_ponowienie_fk_w_spolce_odmawia_przed_wysylka(szkic_fk, wysylki):
    cfg, conn, faktura_id = szkic_fk
    liczba_zadan_przed = len(wysylki)

    with pytest.raises(FakturyError) as odmowa:
        uslugi_faktury.ponow_wysylke_zapisanej(cfg, conn, faktura_id, kontekst=kontekst_testowy())

    assert odmowa.value.kod == "faktury.ponow_fk_w_spolce"
    assert "faktury koryguj" in str(odmowa.value)
    assert len(wysylki) == liczba_zadan_przed, "odmowa stoi przed wysyłką: żadne nowe żądanie do atrapy KSeF"
    assert conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0] == "robocza"
