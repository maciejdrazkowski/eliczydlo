"""JPK_PKPiR spółki cywilnej: podatnik to osoba niefizyczna z NIP-em i pełną nazwą spółki, a nie
osoba fizyczna z danymi wspólnika. Plik musi przejść walidację XSD JPK_PKPiR(3), którą wykonuje
`jpk.pkpir.generuj` przed zwrotem.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import pkpir as jpk_pkpir
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import profil as podatki_profil
from tests.conftest import oznacz_podmiot

NIP_SPOLKI = "1132988884"
NAZWA_SPOLKI = "Spółka Testowa"


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {
                "nip": NIP_SPOLKI,
                "nazwa": NAZWA_SPOLKI,
                "forma_prawna": "sp_cywilna",
                "adres": "ul. Testowa 1, 00-001 Testowo",
            },
            "dzialalnosc": {"data_rozpoczecia": date(2027, 1, 1)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


def test_jpk_pkpir_spolki_ma_osobe_niefizyczna_i_przechodzi_xsd(tmp_path) -> None:
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "spolka.db")
    db.migruj(conn)
    oznacz_podmiot(conn, nip=NIP_SPOLKI, nazwa=NAZWA_SPOLKI)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    kontrahenci_cache.zapisz(
        conn, nip="1111111111", adres="ul. Kontrahencka 2, 00-002 Testowo", nazwa="Kontrahent Testowy"
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2027,
        miesiac="2027-01",
        data_zdarzenia=date(2027, 1, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa",
        kwota_netto=Decimal("20000.00"),
        nip_pracodawcow=[],
    )
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2027-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2027, data_spisu=date(2027, 12, 31), wartosc=Decimal("0")
    )
    try:
        wynik = jpk_pkpir.generuj(
            conn,
            cfg,
            2027,
            data_wytworzenia=datetime(2027, 2, 1, 9, 0, tzinfo=UTC),
            nazwa_spolki=NAZWA_SPOLKI,
        )
    finally:
        conn.close()

    xml = wynik.xml_bytes
    assert b"<OsobaNiefizyczna>" in xml
    assert f"<PelnaNazwa>{NAZWA_SPOLKI}</PelnaNazwa>".encode() in xml
    assert b"OsobaFizyczna" not in xml
